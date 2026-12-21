from collections.abc import Generator

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.security import decode_access_token
from app.models import User

bearer = HTTPBearer(auto_error=False)


def get_db(request: Request) -> Generator[Session, None, None]:
    db = request.app.state.session_factory()
    try:
        yield db
    finally:
        db.close()


def user_from_token(request: Request, token: str) -> User | None:
    uid = decode_access_token(token, request.app.state.settings.jwt_secret)
    if uid is None:
        return None
    with request.app.state.session_factory() as db:
        user = db.get(User, uid)
        if user is None or not user.is_active:
            return None
        db.expunge(user)
        return user


def get_current_user(
    request: Request,
    cred: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    if cred is None or not cred.credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="未登录或令牌缺失")
    uid = decode_access_token(cred.credentials, request.app.state.settings.jwt_secret)
    user = db.get(User, uid) if uid else None
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="令牌无效或用户已停用")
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
