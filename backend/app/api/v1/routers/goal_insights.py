"""目标审计、图谱、假设、Agent 计划与运行记录（/goals/{goal_id}/audit、/graph、/experience、/experiments、/logs、/hypotheses*、/agent-plan*、/agent-runs）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    User,
)
from app.services import goals as goal_svc
from app.services import ops

router = APIRouter()


# ---------- sessions CRUD ----------


@router.get("/goals/{goal_id}/audit")
def goal_audit(
    goal_id: int,
    category: str | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = 20,
    offset: int = 0,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """目标级后台活动审计：仅目标所有者可查看，返回该目标的后台事件（派发、契约、对话回合等）。"""
    goal = goal_svc.get_owned_goal(db, user, goal_id)
    return ops.list_events(
        db, user, goal_id=goal.id, category=category, status=status, q=q, limit=limit, offset=offset,
    )


@router.get("/goals/{goal_id}/graph")
def graph(goal_id: int, mode: str = "focus", user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if mode not in ("focus", "best", "recent"):
        raise HTTPException(status_code=422, detail="图谱模式不合法")
    return goal_svc.graph_data(db, user, goal_id, mode)


@router.get("/goals/{goal_id}/experience")
def experience(goal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return goal_svc.experience_data(db, user, goal_id)


@router.get("/goals/{goal_id}/experiments")
def experiments(goal_id: int, status: str | None = None, q: str | None = None, page: int = 1, page_size: int = 20,
                user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return goal_svc.experiments_list(db, user, goal_id, status, q, page, page_size)


@router.get("/goals/{goal_id}/logs")
def goal_logs(goal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    g = goal_svc.get_goal_or_404(db, user, goal_id)
    return {"logs": (g.log or [])[:200]}


class HypothesisConcludeBody(BaseModel):
    """人工裁断假设：status 为 supported / refuted / inconclusive / dropped，conclusion 必填。"""

    status: str
    conclusion: str = ""


@router.get("/goals/{goal_id}/hypotheses")
def goal_hypotheses(
    goal_id: int,
    status: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """目标研究假设账本列表（含关联实验与顶层 counts）；仅目标所有者可读写。"""
    from app.services import coordinator_tools

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    if status is not None and status not in coordinator_tools.HYPOTHESIS_STATUSES:
        raise HTTPException(
            status_code=422,
            detail="status 仅支持 open/testing/supported/refuted/inconclusive/dropped",
        )
    try:
        data = coordinator_tools.hypotheses_overview(db, goal, status=status)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    db.commit()
    return {"hypotheses": data["hypotheses"], "counts": data["counts"]}


@router.post("/goals/{goal_id}/hypotheses/{hypothesis_id}/conclude")
def goal_hypothesis_conclude(
    goal_id: int,
    hypothesis_id: int,
    body: HypothesisConcludeBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """人工裁断一条假设（写 AuditLog goal.hypothesis.conclude 与 goal.log，concluded_by=user:<id>）。"""
    from app.models import Hypothesis
    from app.services import coordinator_tools

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    exists = db.scalar(
        select(Hypothesis.id).where(Hypothesis.id == hypothesis_id, Hypothesis.goal_id == goal.id)
    )
    if exists is None:
        raise HTTPException(status_code=404, detail="假设不存在")
    try:
        hyp, evidence_warning = coordinator_tools.conclude_hypothesis_by_user(
            db, goal, hypothesis_id, body.status, body.conclusion, user,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    db.commit()
    goal_svc._publish(goal.firm_id, "goal.updated", goal.id)
    linked = coordinator_tools._hypothesis_experiment_rows(db, goal, [hyp.id]).get(hyp.id, [])
    dto = coordinator_tools._hypothesis_dto(hyp, linked)
    # 人工裁断不受证据门槛限制；证据不足时给前端 evidence_warning 提示
    dto["evidence_warning"] = evidence_warning
    return dto


@router.post("/goals/{goal_id}/agent-plan")
def goal_agent_plan(goal_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import agent as agent_svc

    return agent_svc.generate_plan(
        db,
        user,
        goal_id,
        request.app.state.settings,
        transport=getattr(request.app.state, "llm_transport", None),
    )


@router.post("/goals/{goal_id}/agent-plan/async")
def goal_agent_plan_async(goal_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """异步版 Agent 规划：立刻返回任务状态，前端轮询 /agent-plan/status。"""
    from app.services import agent as agent_svc

    return agent_svc.start_plan_async(
        request.app.state,
        user,
        goal_id,
        request.app.state.settings,
        transport=getattr(request.app.state, "llm_transport", None),
    )


@router.get("/goals/{goal_id}/agent-plan/status")
def goal_agent_plan_status(goal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import agent as agent_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    return agent_svc.plan_job_status(goal.id)


@router.get("/goals/{goal_id}/agent-runs")
def goal_agent_runs(goal_id: int, limit: int = 10, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import agent as agent_svc

    return agent_svc.list_runs(db, user, goal_id, limit)


@router.get("/goals/{goal_id}/plans")
def goal_plan_versions(goal_id: int, limit: int = 50, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """目标计划版本历史（仅成功写入的版本，最新在前；含版本号、摘要、候选方向、下一步）。"""
    from app.services import agent as agent_svc

    return agent_svc.list_plan_versions(db, user, goal_id, limit)
