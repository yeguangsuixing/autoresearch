"""目标研究战略（/projects/{project_id}/strategy*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    User,
)
from app.services import projects as proj_svc

router = APIRouter()


class StrategyGenerateBody(BaseModel):
    goal_id: int


# ---------- projects & drafts ----------


@router.get("/projects/{project_id}/strategy")
def get_project_strategy(
    project_id: int, goal_id: int,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """目标研究战略总览（最新战略、历史与该目标停滞统计）；共享项目成员可读。goal_id 必填。"""
    from app.services import research_director

    return research_director.project_strategy_overview(db, user, project_id, goal_id=goal_id)


@router.post("/projects/{project_id}/strategy/generate")
def generate_project_strategy(
    project_id: int, request: Request, body: StrategyGenerateBody,
    user: User = Depends(get_current_user),
):
    """异步生成目标研究战略：立即返回任务状态，前端轮询 /strategy/status。请求体需提供 goal_id。"""
    from app.services import research_director

    return research_director.start_strategy_async(
        request.app.state,
        user,
        project_id,
        request.app.state.settings,
        goal_id=body.goal_id,
        transport=getattr(request.app.state, "llm_transport", None),
    )


@router.get("/projects/{project_id}/strategy/status")
def project_strategy_status(
    project_id: int, goal_id: int,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    from app.services import research_director

    project = proj_svc.get_project_or_404(db, user, project_id)
    research_director.get_project_goal_or_404(db, project, goal_id)
    return research_director.strategy_job_status(project_id, goal_id)
