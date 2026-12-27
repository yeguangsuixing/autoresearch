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


@router.get("/admin/audit")
def admin_audit(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.role not in ("platform_admin", "firm_admin"):
        raise HTTPException(status_code=403, detail="需要管理员权限")
    q = select(AuditLog).order_by(AuditLog.id.desc()).limit(100)
    if user.role != "platform_admin":
        q = q.where(AuditLog.firm_id == user.firm_id)
    rows = db.scalars(q).all()
    return {"logs": [{"id": r.id, "action": r.action, "detail": r.detail, "created_at": local_str(r.created_at)} for r in rows]}
