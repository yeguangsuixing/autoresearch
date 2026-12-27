"""平台质量观测与自进化提案（/quality/*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    User,
)
from app.services import ops

router = APIRouter()


# ---------- quality（平台质量观测 / RSI Phase 0） ----------


@router.get("/quality/overview")
def quality_overview(
    hours: int = 24,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """平台质量健康度总览：指标卡 + 趋势 + 分目标问题明细（管理员可见）。"""
    from app.services import quality as quality_svc

    ops.require_ops_admin(user)
    return quality_svc.overview(db, user, hours=hours)


@router.get("/quality/events")
def quality_events(
    kind: str | None = None, goal_id: int | None = None, limit: int = 50,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """质量信号明细（编辑重发 / 停止 / 轮次失败 / 派发失败），按租户隔离。"""
    from app.services import quality as quality_svc

    ops.require_ops_admin(user)
    return quality_svc.events(db, user, kind=kind, goal_id=goal_id, limit=limit)


class ProposalCreateBody(BaseModel):
    layer: str = "code"
    target: str = ""
    title: str = ""
    hypothesis: str = ""
    patch: str = ""
    evidence: dict | None = None


class ProposalDecideBody(BaseModel):
    action: str


# ---------- evolution proposals（RSI P1/P2/P3：自进化提案与补丁验证） ----------


@router.get("/quality/proposals")
def quality_proposals(
    layer: str | None = None, status: str | None = None, limit: int = 100,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """自进化提案列表（提示词 / 工具 / 工作流 / 代码补丁），按租户隔离。"""
    from app.services import improvement as imp_svc

    ops.require_ops_admin(user)
    return imp_svc.list_proposals(db, user, layer=layer, status=status, limit=limit)


@router.post("/quality/proposals", status_code=201)
def quality_proposal_create(
    body: ProposalCreateBody,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """人工/Agent 提交一条候选提案（P1/P2 由生成器写入，P3 代码补丁也可由外部提交）。"""
    from app.services import improvement as imp_svc

    ops.require_ops_admin(user)
    if body.layer not in imp_svc.LAYER_LABELS:
        raise HTTPException(status_code=422, detail="未知提案层级")
    if not body.title.strip() or not body.patch.strip():
        raise HTTPException(status_code=422, detail="title 与 patch 不能为空")
    row = imp_svc.create_proposal(
        db, firm_id=getattr(user, "firm_id", None), user_id=user.id, layer=body.layer,
        target=body.target, title=body.title, hypothesis=body.hypothesis, patch=body.patch,
        evidence=body.evidence or {}, source="manual",
    )
    db.commit()
    return imp_svc.proposal_dto(row)


@router.post("/quality/proposals/generate")
def quality_proposals_generate(
    request: Request, layer: str = "prompt", hours: int = 168,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """从质量信号生成提案：layer=prompt 走 P1 提示词优化（LLM 优先，启发式兜底）；tool/workflow 走 P2。"""
    from app.services import improvement as imp_svc

    ops.require_ops_admin(user)
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if layer == "prompt":
        return imp_svc.generate_prompt_proposals(db, user, settings, transport=transport, hours=hours)
    if layer in ("tool", "workflow"):
        return imp_svc.generate_tool_proposals(db, user, settings=settings, transport=transport, hours=hours)
    raise HTTPException(status_code=422, detail="layer 只能是 prompt / tool / workflow")


@router.post("/quality/proposals/{proposal_id}/replay")
def quality_proposal_replay(
    proposal_id: int, request: Request, limit: int | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """P1：把提案补丁拼进历史真实请求做离线回放，与原始响应对比后写回提案 eval。"""
    from app.services import improvement as imp_svc

    ops.require_ops_admin(user)
    return imp_svc.replay_proposal(
        db, user, proposal_id, request.app.state.settings,
        transport=getattr(request.app.state, "llm_transport", None), limit=limit,
    )


@router.post("/quality/proposals/{proposal_id}/decide")
def quality_proposal_decide(
    proposal_id: int, body: ProposalDecideBody,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """人工审批门：accept / reject。"""
    from app.services import improvement as imp_svc

    ops.require_ops_admin(user)
    return imp_svc.decide_proposal(db, user, proposal_id, body.action)


@router.post("/quality/proposals/{proposal_id}/apply")
def quality_proposal_apply(
    proposal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """应用提示词提案：把补充规则追加到当前用户的个人 Agent 系统提示词（幂等）。"""
    from app.services import improvement as imp_svc

    ops.require_ops_admin(user)
    return imp_svc.apply_proposal(db, user, proposal_id)


@router.post("/quality/proposals/{proposal_id}/self-improve")
def quality_proposal_self_improve(
    proposal_id: int, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """P3：在隔离 worktree 中应用补丁、跑测试并提交到独立分支（不 push / 不合并）。"""
    from app.services import self_improve as si_svc

    ops.require_ops_admin(user)
    return si_svc.run_self_improve(db, user, proposal_id, request.app.state.settings)


@router.get("/quality/self-improve/jobs")
def quality_self_improve_jobs(
    limit: int = 50,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """P3：自改进补丁验证任务列表。"""
    from app.services import self_improve as si_svc

    ops.require_ops_admin(user)
    return si_svc.list_jobs(db, user, limit=limit)
