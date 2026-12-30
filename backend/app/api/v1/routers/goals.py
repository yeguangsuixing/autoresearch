"""目标 CRUD、生命周期与运行设置（/goals、/goals/{goal_id}/*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    User,
)
from app.services import goals as goal_svc

router = APIRouter()


class GoalBody(BaseModel):
    project_id: int | None = None
    name: str
    target: list = []
    conditions: list = []
    tests: list = []
    slots: list[str] | None = None
    concurrency: int | None = 4
    gpus_per_experiment: int | None = None  # 每实验 GPU 数（默认 1）
    execution_mode: str | None = None  # platform=平台托管（默认）| executor=执行者 Agent 监督
    repeats: int | None = None  # 同一改动的重复次数（1..5），默认 1
    continue_optimizing: bool | None = None  # 目标持续优化：达标后继续优化


class GoalUpdateBody(BaseModel):
    """修改目标：名称 / 指标值 / 条件；tests 与 project_id 仅用于检测测试集冲突。"""
    name: str | None = None
    repeats: int | None = None
    target: list | None = None
    conditions: list | None = None
    tests: list | None = None
    project_id: int | None = None


class ConcurrencyBody(BaseModel):
    n: int | None = None
    delta: int | None = None
    device: str | None = None


class GpusPerExperimentBody(BaseModel):
    gpus_per_experiment: int


class ExecutionModeBody(BaseModel):
    execution_mode: str


class SelfcheckBody(BaseModel):
    enabled: bool


class ContinueOptimizingBody(BaseModel):
    enabled: bool


class InterventionBody(BaseModel):
    action: str
    experiment_ids: list[int] | None = None
    guide: str | None = None


def _goal_json(data: dict) -> Response:
    """目标详情等大 dict 直接 json.dumps 返回 Response，跳过 FastAPI 对无 response_model 端点
    逐元素递归 jsonable_encoder（上万条记录时占用大部分耗时）；返回内容与默认序列化语义一致。"""
    body = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return Response(content=body.encode("utf-8"), media_type="application/json")


def _goal_create_response(db: Session, user: User, goal) -> Response:
    """建目标 / 修订的响应：返回目标详情。"""
    return _goal_json(goal_svc.goal_detail(db, user, goal.id))


# ---------- goals & research ----------


@router.post("/goals")
def create_goal(body: GoalBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal = goal_svc.create_goal(
        db, user, body.model_dump(),
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
    )
    return _goal_create_response(db, user, goal)


@router.post("/goals/{goal_id}/revise")
def revise_goal(goal_id: int, body: GoalBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal = goal_svc.create_goal(
        db, user, body.model_dump(), from_goal_id=goal_id,
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
    )
    return _goal_create_response(db, user, goal)


@router.get("/goals/{goal_id}")
def get_goal(goal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    # 目标详情是纯 dict/JSON 结构（slot_history / trend 全量返回，大目标 1.7MB+），走 _goal_json 旁路。
    return _goal_json(goal_svc.goal_detail(db, user, goal_id))


@router.patch("/goals/{goal_id}")
def update_goal(goal_id: int, body: GoalUpdateBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """修改目标名称 / 指标值 / 条件；测试集选择锁定，与现状不一致时 422。"""
    return _goal_json(goal_svc.update_goal_meta(db, user, goal_id, body.model_dump(exclude_unset=True)))


@router.post("/goals/{goal_id}/start")
def start_goal(goal_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal_svc.start_goal(
        db, user, goal_id,
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
    )
    return _goal_json(goal_svc.goal_detail(db, user, goal_id))


def _fresh_goal_detail(db: Session, user: User, goal_id: int) -> dict:
    """异步控制操作登记后返回详情：结束只读事务并重新读取，避免返回旧快照。"""
    db.rollback()
    db.expire_all()
    return goal_svc.goal_detail(db, user, goal_id)


@router.post("/goals/{goal_id}/pause")
def pause_goal(goal_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal_svc.pause_goal(
        db, user, goal_id,
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
        runtime=request.app.state,
    )
    return _goal_json(_fresh_goal_detail(db, user, goal_id))


@router.post("/goals/{goal_id}/resume")
def resume_goal(goal_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal_svc.resume_goal(
        db, user, goal_id,
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
        runtime=request.app.state,
    )
    return _goal_json(_fresh_goal_detail(db, user, goal_id))


@router.post("/goals/{goal_id}/terminate")
def terminate_goal(goal_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal_svc.terminate_goal(db, user, goal_id, runtime=request.app.state)
    return _goal_json(_fresh_goal_detail(db, user, goal_id))


@router.delete("/goals/{goal_id}")
def delete_goal(goal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return goal_svc.delete_goal(db, user, goal_id)


@router.post("/goals/{goal_id}/archive")
def archive_goal(goal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _goal_json(goal_svc.archive_goal(db, user, goal_id))


class AskTimeoutBody(BaseModel):
    minutes: int | None = None


@router.put("/goals/{goal_id}/selfcheck")
def set_goal_selfcheck(goal_id: int, body: SelfcheckBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """开启/关闭目标的协调者 30 分钟自动自检。"""
    return _goal_json(goal_svc.set_selfcheck(db, user, goal_id, body.enabled))


@router.put("/goals/{goal_id}/continue-optimizing")
def set_goal_continue_optimizing(goal_id: int, body: ContinueOptimizingBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """开启/关闭目标持续优化：达到预设指标后继续优化。"""
    return _goal_json(goal_svc.set_continue_optimizing(db, user, goal_id, body.enabled))


@router.get("/goals/{goal_id}/ask-timeout/preview")
def preview_goal_ask_timeout(goal_id: int, minutes: int | None = None, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """预览提问超时后发给协调者的 Prompt（示例问题；不传 minutes 用目标当前生效值）。"""
    from app.services import ask_timeout

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    m = ask_timeout.effective_minutes(goal) if minutes is None else max(0, min(ask_timeout.ASK_TIMEOUT_MAX_MINUTES, int(minutes)))
    return {
        "minutes": m,
        "enabled": m > 0,
        "text": ask_timeout.preview_text(m) if m > 0 else "",
    }


@router.put("/goals/{goal_id}/ask-timeout")
def set_goal_ask_timeout(goal_id: int, body: AskTimeoutBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """设置协调者提问（ask_user）超时自动继续的分钟数：0 关闭，null 恢复默认 10。"""
    return _goal_json(goal_svc.set_ask_timeout(db, user, goal_id, body.minutes))


@router.patch("/goals/{goal_id}/concurrency")
def concurrency(goal_id: int, body: ConcurrencyBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    payload = {}
    if body.n is not None:
        payload["n"] = body.n
    elif body.delta is not None:
        payload["delta"] = body.delta
    else:
        raise HTTPException(status_code=422, detail="需提供 n 或 delta")
    if body.device is not None:
        payload["device"] = body.device
    goal_svc.adjust_concurrency(
        db, user, goal_id, payload,
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
    )
    return _goal_json(goal_svc.goal_detail(db, user, goal_id))


@router.put("/goals/{goal_id}/gpus-per-experiment")
def set_gpus_per_experiment(goal_id: int, body: GpusPerExperimentBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal_svc.set_gpus_per_experiment(db, user, goal_id, body.gpus_per_experiment)
    return _goal_json(goal_svc.goal_detail(db, user, goal_id))


@router.put("/goals/{goal_id}/execution-mode")
def set_execution_mode(goal_id: int, body: ExecutionModeBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal_svc.set_execution_mode(db, user, goal_id, body.execution_mode)
    return _goal_json(goal_svc.goal_detail(db, user, goal_id))


@router.post("/goals/{goal_id}/interventions")
def intervention(goal_id: int, body: InterventionBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal_svc.intervene(
        db, user, goal_id, body.model_dump(),
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
        runtime=request.app.state,
    )
    return _goal_json(_fresh_goal_detail(db, user, goal_id))


class FreezeSlotBody(BaseModel):
    reason: str = ""


@router.post("/goals/{goal_id}/slots/{slot}/freeze")
def freeze_slot(goal_id: int, slot: int, body: FreezeSlotBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """手动冻结单个槽位（只停止后续派发，不停止正在运行的实验）。"""
    goal_svc.freeze_slot(db, user, goal_id, slot, reason=body.reason)
    return _goal_json(_fresh_goal_detail(db, user, goal_id))


@router.post("/goals/{goal_id}/slots/{slot}/unfreeze")
def unfreeze_slot(goal_id: int, slot: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """手动解冻单个槽位（只释放冻结，不停止实验）。"""
    goal_svc.unfreeze_slot(db, user, goal_id, slot)
    return _goal_json(_fresh_goal_detail(db, user, goal_id))
