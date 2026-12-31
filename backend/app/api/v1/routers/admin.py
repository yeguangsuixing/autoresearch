"""平台 / 企业管理员接口（/admin/*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db, require_platform_admin
from app.db.base import local_str
from app.models import (
    AuditLog,
    User,
)
from app.services import storage

router = APIRouter()


class FirmBody(BaseModel):
    name: str
    admin_name: str
    admin_email: str
    password: str = "orbit123"


class UserBody(BaseModel):
    name: str
    email: str
    password: str = "orbit123"
    firm_id: int | None = None
    role: str = "member"


class ResetPasswordBody(BaseModel):
    password: str | None = None


class AdminUserPatchBody(BaseModel):
    name: str | None = None
    role: str | None = None
    is_active: bool | None = None


# ---------- evolution proposals（RSI P1/P2/P3：自进化提案与补丁验证） ----------


@router.get("/admin/firms")
def admin_firms(user: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    return {"firms": storage.list_firms(db, user)}


@router.post("/admin/firms")
def admin_create_firm(body: FirmBody, user: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    return storage.create_firm(db, user, body.model_dump())


@router.get("/admin/users")
def admin_users(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.role not in ("platform_admin", "firm_admin"):
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return {"users": storage.list_users(db, user)}


@router.post("/admin/users")
def admin_create_user(body: UserBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return storage.create_user(db, user, body.model_dump())


@router.patch("/admin/users/{user_id}")
def admin_update_user(user_id: int, body: AdminUserPatchBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """调整成员姓名 / 角色 / 启用状态（平台管理员可调角色；企业管理员仅本企业成员）。"""
    return storage.admin_update_user(db, user, user_id, body.model_dump(exclude_unset=True))


@router.post("/admin/users/{user_id}/reset-password")
def admin_reset_password(user_id: int, body: ResetPasswordBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """管理员重置成员密码；不传密码时生成临时密码并在响应中返回一次。"""
    return storage.reset_user_password(db, user, user_id, body.password)


@router.delete("/admin/users/{user_id}")
def admin_delete_user(
    user_id: int, receiver_id: int | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """删除账号（可带数据接收人 receiver_id）：项目/环境等业务数据转给接收人，私人数据一并删除。"""
    return storage.delete_user(db, user, user_id, receiver_id)


@router.post("/admin/users/{user_id}/reset-code")
def admin_issue_reset_code(user_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """生成一次性密码重置码（30 分钟有效）：用户可在登录页「忘记密码」凭码自助设置新密码。"""
    return storage.issue_password_reset_code(db, user, user_id)


@router.post("/admin/users/{user_id}/revoke-sessions")
def admin_revoke_sessions(user_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """吊销目标账号的所有登录会话（旧令牌立即失效，需重新登录）。"""
    return storage.revoke_user_sessions(db, user, user_id)


class FirmPatchBody(BaseModel):
    name: str


@router.patch("/admin/firms/{firm_id}")
def admin_update_firm(firm_id: int, body: FirmPatchBody, user: User = Depends(require_platform_admin), db: Session = Depends(get_db)):
    """修改企业名称（平台管理员）。"""
    return storage.update_firm(db, user, firm_id, body.model_dump())


class AuditQueryBody(BaseModel):
    # 审计查询过滤：action 前缀匹配、user_id、start/end（ISO 字符串，含端点）、分页
    action: str | None = None
    user_id: int | None = None
    start: str | None = None
    end: str | None = None
    page: int = 1
    page_size: int = 50


@router.get("/admin/audit")
def admin_audit(
    action: str | None = None, user_id: int | None = None,
    start: str | None = None, end: str | None = None,
    page: int = 1, page_size: int = 50,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """最近操作审计：支持 action 前缀 / user_id / 时间范围过滤与分页（page_size 上限 200）。"""
    if user.role not in ("platform_admin", "firm_admin"):
        raise HTTPException(status_code=403, detail="需要管理员权限")

    from datetime import datetime, timezone

    from sqlalchemy import func as sqla_func

    q = select(AuditLog)
    if user.role != "platform_admin":
        q = q.where(AuditLog.firm_id == user.firm_id)
    if action:
        q = q.where(AuditLog.action.like(f"{action}%"))
    if user_id is not None:
        q = q.where(AuditLog.user_id == int(user_id))
    if start:
        try:
            dt = datetime.fromisoformat(start)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            q = q.where(AuditLog.created_at >= dt.astimezone(timezone.utc).replace(tzinfo=None))
        except ValueError:
            raise HTTPException(status_code=422, detail="start 需为 ISO 时间字符串")
    if end:
        try:
            dt = datetime.fromisoformat(end)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            q = q.where(AuditLog.created_at <= dt.astimezone(timezone.utc).replace(tzinfo=None))
        except ValueError:
            raise HTTPException(status_code=422, detail="end 需为 ISO 时间字符串")

    page = max(1, int(page or 1))
    page_size = max(1, min(200, int(page_size or 50)))
    total = db.scalar(q.with_only_columns(sqla_func.count(AuditLog.id)).order_by(None)) or 0
    rows = db.scalars(q.order_by(AuditLog.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return {
        "logs": [{"id": r.id, "action": r.action, "detail": r.detail, "created_at": local_str(r.created_at)} for r in rows],
        "total": int(total), "page": page, "page_size": page_size,
    }
