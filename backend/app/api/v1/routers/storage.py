"""存储观测与清理动作（/storage*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    User,
)
from app.services import storage

router = APIRouter()


class StorageActionBody(BaseModel):
    action: str


# ---------- storage & admin ----------


@router.get("/storage")
def get_storage(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return storage.storage_view(db, user, getattr(request.app.state, "settings", None))


@router.get("/storage/history")
def storage_history(env_id: int = 0, hours: int = 24, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """存储历史趋势：默认本机（env_id=0）最近 24 小时。"""
    return storage.storage_history(db, user, env_id=env_id, hours=hours)


@router.post("/storage/actions")
def storage_action(body: StorageActionBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return storage.perform_action(db, user, body.action, getattr(request.app.state, "settings", None))
