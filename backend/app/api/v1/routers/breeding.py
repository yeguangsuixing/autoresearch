"""数据繁衍（/projects/{project_id}/breeding*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    User,
)
from app.services import data_breeding as breeding_svc
from app.services import projects as proj_svc

router = APIRouter()


class BreedingConfigBody(BaseModel):
    command: str | None = None
    command_cwd: str | None = None
    blacklist: dict | None = None
    quarantine_retention_days: int | None = None
    timeout_seconds: int | None = None


class BreedingTaskBody(BaseModel):
    source_path: str | None = None
    name: str | None = None
    weight: float | None = None
    category: str | None = None
    params: dict | None = None
    # 可选：指定一个或多个已绑定的繁衍环境 id；用 Any 接收，由服务层严格校验
    # （env_ids 必须为非空 list，元素为非 bool 正整数；同时传 env_id 时以 env_ids 为准）
    env_id: Any = None
    env_ids: Any = None


# ---------- data breeding（数据繁衍） ----------


@router.get("/projects/{project_id}/breeding")
def get_breeding(project_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    project = proj_svc.get_project_or_404(db, user, project_id)
    return breeding_svc.breeding_view(db, project, user)


@router.put("/projects/{project_id}/breeding/config")
def put_breeding_config(
    project_id: int, body: BreedingConfigBody,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    cfg = breeding_svc.save_config(db, user, project_id, body.model_dump(exclude_unset=True))
    return {"config": cfg}


@router.post("/projects/{project_id}/breeding/tasks", status_code=201)
def start_breeding_task(
    project_id: int, body: BreedingTaskBody, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    payload = body.model_dump(exclude_unset=True)
    return breeding_svc.start_task(
        db, user, project_id, payload, settings=getattr(request.app.state, "settings", None),
    )


@router.get("/projects/{project_id}/breeding/tasks/{task_id}")
def get_breeding_task(project_id: int, task_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    task = breeding_svc.get_task(db, user, project_id, task_id)
    return breeding_svc.task_dto_for(db, task)


@router.post("/projects/{project_id}/breeding/tasks/{task_id}/cancel")
def cancel_breeding_task(
    project_id: int, task_id: int, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    return breeding_svc.cancel_task(
        db, user, project_id, task_id, settings=getattr(request.app.state, "settings", None),
    )
