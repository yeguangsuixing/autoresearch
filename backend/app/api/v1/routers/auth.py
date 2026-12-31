"""认证、健康检查、数据库信息与修改密码（/healthz、/auth/*、/system/database）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.core.security import (
    create_access_token,
    verify_password,
)
from app.db.seed import DEMO_PASSWORD, DEMO_USER_BY_EMAIL
from app.models import (
    Firm,
    User,
)
from app.services import login_security, storage

router = APIRouter()


class LoginBody(BaseModel):
    email: str
    password: str
    # 记住登录：勾选时签发长效令牌（默认 30 天），由前端持久保存；未勾选时仅签发普通令牌
    remember_me: bool = False


class ChangePasswordBody(BaseModel):
    old_password: str
    new_password: str


def _user_dto(db: Session, user: User) -> dict:
    firm = db.get(Firm, user.firm_id) if user.firm_id else None
    return {
        "id": user.id, "name": user.name, "email": user.email, "role": user.role,
        "firm_id": user.firm_id, "firm_name": firm.name if firm else ("平台" if user.role == "platform_admin" else ""),
        "is_admin": user.role == "firm_admin", "is_platform_admin": user.role == "platform_admin",
        # 首次登录强制改密：前端据此弹改密对话框
        "must_change_password": bool(getattr(user, "must_change_password", False)),
    }


# ---------- auth ----------


@router.get("/healthz")
def healthz():
    return {"ok": True, "service": "orbit-backend"}


@router.get("/auth/demo-accounts")
def demo_accounts(request: Request, db: Session = Depends(get_db)):
    """仅返回显式演示账号（严格白名单）。

    开关：``seed_demo`` 或 ``demo_login_enabled`` 任一开启即可；后者不会写入演示数据。
    只返回密码仍为演示密码的账号，避免把改过密码的真实账号当成快捷登录入口。
    """
    settings = getattr(request.app.state, "settings", None)
    if settings is None:
        return []
    if not (getattr(settings, "seed_demo", False) or getattr(settings, "demo_login_enabled", False)):
        return []
    users = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.id)).all()
    firms = {f.id: f.name for f in db.scalars(select(Firm)).all()}
    out = []
    for u in users:
        meta = DEMO_USER_BY_EMAIL.get(u.email)
        if meta is None:
            continue
        if meta["firm"] is None:
            if u.firm_id is not None or u.role != "platform_admin":
                continue
            firm_name = "平台"
        else:
            if u.role != meta["role"] or firms.get(u.firm_id) != meta["firm"]:
                continue
            firm_name = firms.get(u.firm_id, "")
        from app.core.security import verify_password as _verify

        if not _verify(DEMO_PASSWORD, u.password_hash):
            continue
        out.append({
            "id": u.id, "name": u.name, "email": u.email, "role": u.role,
            "firm_id": u.firm_id, "firm_name": firm_name,
            "role_name": "平台管理员" if u.role == "platform_admin" else ("企业管理员" if u.role == "firm_admin" else "成员"),
            "demo_password": DEMO_PASSWORD,
            "is_demo": True,
        })
    return out


@router.post("/auth/login")
def login(body: LoginBody, request: Request, db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    if user is not None:
        # 登录失败锁定：锁定期内直接拒绝（不校验密码，避免继续消耗哈希计算与被试探）
        try:
            login_security.ensure_not_locked(user)
        except HTTPException:
            db.commit()  # 锁定已过期时 ensure_not_locked 会清零计数，这里落库
            raise
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        if user is not None:
            login_security.record_failed_login(db, user)
        raise HTTPException(status_code=401, detail="邮箱或密码错误")
    # 登录成功：清零失败计数并记录最后登录时间
    login_security.record_successful_login(db, user)
    settings = request.app.state.settings
    minutes = (
        int(getattr(settings, "remember_token_minutes", 0) or settings.access_token_minutes)
        if body.remember_me
        else settings.access_token_minutes
    )
    token = create_access_token(
        user.id, settings.jwt_secret, minutes,
        int(getattr(user, "token_version", 0) or 0),
    )
    return {"token": token, "user": _user_dto(db, user),
            "must_change_password": bool(getattr(user, "must_change_password", False))}


@router.get("/auth/me")
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _user_dto(db, user)


# ---------- system ----------


@router.get("/system/database")
def system_database(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """接入文档：当前后端数据库类型、驱动、版本与库名（登录用户均可读取）。"""
    bind = db.get_bind()
    engine = getattr(bind, "engine", bind)
    dialect = bind.dialect.name
    database = engine.url.database or ""
    if dialect == "sqlite":
        # SQLite 的 database 是文件路径，只返回文件名（内存库保留 :memory:）
        database = database.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    version = None
    try:
        if dialect == "postgresql":
            version = db.execute(text("SELECT version()")).scalar()
        elif dialect == "sqlite":
            version = db.execute(text("SELECT sqlite_version()")).scalar()
    except Exception:  # noqa: BLE001  版本查询失败不阻断接口，返回 null
        version = None
    return {
        "dialect": dialect,
        "driver": bind.dialect.driver,
        "version": version,
        "database": database,
    }


@router.put("/auth/password")
def change_password(body: ChangePasswordBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """登录用户修改自己的密码（需验证原密码）。修改后旧令牌立即失效，返回新令牌供当前设备继续使用。"""
    storage.change_own_password(db, user, body.old_password, body.new_password)
    # 不通过中间件再下发基于旧令牌版本的续期令牌；新令牌只在响应体返回
    request.state.renewed_token = None
    db.refresh(user)
    token = create_access_token(
        user.id, request.app.state.settings.jwt_secret, request.app.state.settings.access_token_minutes,
        int(getattr(user, "token_version", 0) or 0),
    )
    return {"ok": True, "token": token}


class ForgotPasswordBody(BaseModel):
    email: str
    code: str
    new_password: str


@router.post("/auth/forgot-password")
def forgot_password(body: ForgotPasswordBody, db: Session = Depends(get_db)):
    """忘记密码：用户凭管理员生成的一次性重置码（30 分钟有效）在登录页自助设置新密码。

    公开接口（无需登录）。重置码校验失败统一返回 422，不区分邮箱不存在/码错误/过期。
    """
    storage.redeem_password_reset_code(db, body.email, body.code, body.new_password)
    return {"ok": True}
