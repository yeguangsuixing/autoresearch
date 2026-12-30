import time
from collections.abc import Generator

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.security import create_access_token, decode_access_token_payload
from app.models import User

bearer = HTTPBearer(auto_error=False)


def get_db(request: Request) -> Generator[Session, None, None]:
    db = request.app.state.session_factory()
    try:
        yield db
    finally:
        db.close()


def _token_user(request: Request, token: str, db: Session | None = None) -> tuple[User | None, dict | None]:
    """解析令牌并校验用户状态与令牌版本；返回 (user, payload)。会话可由调用方传入或临时打开。"""
    payload = decode_access_token_payload(token, request.app.state.settings.jwt_secret)
    if not payload:
        return None, None
    try:
        uid = int(payload.get("sub"))
    except Exception:
        return None, payload
    if db is not None:
        user = db.get(User, uid)
    else:
        with request.app.state.session_factory() as own:
            user = own.get(User, uid)
            if user is not None:
                own.expunge(user)
    if user is None or not user.is_active:
        return None, payload
    # 令牌版本校验：密码修改/重置或账号停用后旧令牌立即失效（老令牌无 ver 视为 0）
    if int(payload.get("ver") or 0) != int(getattr(user, "token_version", 0) or 0):
        return None, payload
    return user, payload


def maybe_renew_token(request: Request, user: User, payload: dict | None) -> None:
    """滑动续期：令牌剩余有效期不足一半时签发新令牌，暂存 request.state.renewed_token，
    由应用级中间件写入响应头 X-Access-Token 供前端替换保存。"""
    settings = request.app.state.settings
    minutes = int(getattr(settings, "access_token_minutes", 0) or 0)
    remember_minutes = int(getattr(settings, "remember_token_minutes", 0) or 0)
    if minutes <= 0 or not payload:
        return
    try:
        exp_ts = float(payload.get("exp"))
        iat_ts = float(payload.get("iat"))
    except (TypeError, ValueError):
        return
    lifetime = exp_ts - iat_ts
    if lifetime <= 0:
        return
    remaining = exp_ts - time.time()
    # 只在已经用掉一半以上有效期后续期，避免每个请求都刷新令牌
    if remaining >= lifetime / 2:
        return
    # 续期保持原令牌的寿命类型：“记住登录”的长效令牌续期后仍为长效令牌，
    # 普通令牌续期后仍为普通有效期，不会被悄悄升/降级。
    cap = max(minutes, remember_minutes)
    keep_minutes = max(1, min(cap, int(round(lifetime / 60))))
    request.state.renewed_token = create_access_token(
        user.id, settings.jwt_secret, keep_minutes, int(getattr(user, "token_version", 0) or 0),
    )


def user_from_token(request: Request, token: str) -> User | None:
    user, _payload = _token_user(request, token)
    return user


def get_current_user(
    request: Request,
    cred: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    if cred is None or not cred.credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="未登录或令牌缺失")
    user, payload = _token_user(request, cred.credentials, db=db)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="令牌无效或用户已停用")
    maybe_renew_token(request, user, payload)
    return user


def require_firm_user(user: User = Depends(get_current_user)) -> User:
    if user.firm_id is None:
        raise HTTPException(status_code=403, detail="平台管理员需切换到企业账号执行此操作")
    return user


def require_firm_admin(user: User = Depends(get_current_user)) -> User:
    if user.role not in ("firm_admin",) or user.firm_id is None:
        raise HTTPException(status_code=403, detail="需要企业管理员权限")
    return user


def require_platform_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "platform_admin":
        raise HTTPException(status_code=403, detail="需要平台管理员权限")
    return user
