"""实验详情、Agent 对话、报告与复盘（/experiments/*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    AuditLog,
    Goal,
    User,
)
from app.services import goals as goal_svc
from app.services.reports import build_review
from app.services.sim import experiment_to_dto

from ._common import _resolve_attachments, _stop_info
from ._models import StopBody

router = APIRouter()


class ExperimentAgentMessageBody(BaseModel):
    text: str = ""
    attachments: list[int] | None = None


def _get_exp(db: Session, user: User, exp_id: int):
    """读取实验（要求目标可见）。"""
    from app.models import Experiment

    exp = db.get(Experiment, exp_id)
    if not exp:
        raise HTTPException(status_code=404, detail="实验不存在")
    goal = goal_svc.get_goal_or_404(db, user, exp.goal_id)
    return goal, exp


def _get_owned_exp(db: Session, user: User, exp_id: int):
    """写入 / 控制实验（发送消息、插队、停止、压缩、取消、重发）：仅目标项目创建者可执行。"""
    from app.models import Experiment

    exp = db.get(Experiment, exp_id)
    if not exp:
        raise HTTPException(status_code=404, detail="实验不存在")
    goal = goal_svc.get_owned_goal(db, user, exp.goal_id)
    return goal, exp


# ---------- sessions CRUD ----------


@router.get("/experiments/compare")
def compare_experiments(ids: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """并排对比多个实验（逗号分隔的实验 ID，最多 8 个；仅返回当前用户有权访问的实验）。

    顺序与 ids 一致；每个实验带 goal_id / goal_name / project_name，供前端按列展示指标、
    测试集指标与条件核对结果。
    """
    id_list: list[int] = []
    for part in str(ids or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            value = int(part)
        except ValueError:
            raise HTTPException(status_code=422, detail="ids 需为逗号分隔的实验 ID")
        if value <= 0:
            raise HTTPException(status_code=422, detail="ids 需为逗号分隔的实验 ID")
        if value not in id_list:
            id_list.append(value)
    if not id_list:
        raise HTTPException(status_code=422, detail="请至少选择一个实验")
    if len(id_list) > 8:
        raise HTTPException(status_code=422, detail="最多同时对比 8 个实验")
    cache: dict[int, tuple[Goal, dict]] = {}
    items: list[dict] = []
    for exp_id in id_list:
        goal, exp = _get_exp(db, user, exp_id)
        if goal.id not in cache:
            exps = goal_svc._exps(db, goal)
            cache[goal.id] = (goal, {e.serial: e for e in exps})
        goal, by_serial = cache[goal.id]
        dto = experiment_to_dto(goal, exp, by_serial)
        dto["goal_id"] = goal.id
        dto["goal_name"] = goal.name
        dto["project_id"] = goal.project_id
        dto["project_name"] = goal.project.name
        items.append(dto)
    return {"items": items}


@router.get("/experiments/{exp_id}")
def get_experiment(exp_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal, exp = _get_exp(db, user, exp_id)
    exps = goal_svc._exps(db, goal)
    dto = experiment_to_dto(goal, exp, {e.serial: e for e in exps})
    dto["goal_id"] = goal.id
    dto["project_name"] = goal.project.name
    dto["goal_name"] = goal.name
    return dto


@router.get("/experiments/{exp_id}/progress-diagram")
def get_experiment_progress_diagram(
    exp_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """实验进度详情图：单实验生命周期阶段、角色泳道消息/事件与当前阶段标注（实时数据）。

    权限口径与 GET /experiments/{exp_id}/report 一致（他人实验返回 404）。
    """
    from app.services import experiment_progress

    goal, exp = _get_exp(db, user, exp_id)
    return experiment_progress.progress_dto(db, goal, exp, getattr(request.app.state, "settings", None))


@router.get("/experiments/{exp_id}/agent-trace")
def get_experiment_agent_trace(
    exp_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """执行者 Agent 执行过程 trace（权限口径与 GET /experiments/{exp_id} 一致）。"""
    from app.services import experiment_trace

    goal, exp = _get_exp(db, user, exp_id)
    return experiment_trace.trace_dto(db, goal, exp, getattr(request.app.state, "settings", None))


@router.get("/experiments/{exp_id}/agent-llm-requests")
def get_experiment_agent_llm_requests(
    exp_id: int,
    message_id: int | None = None,
    latest: int = 0,
    kind: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """查询执行者 Agent 的 LLM 请求日志（提示词出处、请求体、响应、重试与耗时）。

    权限口径与 GET /experiments/{exp_id}/agent-trace 一致（他人实验返回 404）。
    - kind 指定时按类型返回该实验全部日志（如 compaction）；
    - message_id 指定时：用户事件 seq 取该轮日志；助手/工具等事件取它之前最近一条用户事件的日志；
    - 否则返回最近一条有日志的用户消息（或当前运行中的最新用户消息）的日志。
    """
    from app.services import experiment_trace

    goal, exp = _get_exp(db, user, exp_id)
    return experiment_trace.agent_llm_requests(
        db, exp.id, message_id=message_id, kind=kind, latest=latest,
    )


@router.get("/experiments/{exp_id}/agent-export")
def get_experiment_agent_export(
    exp_id: int, request: Request, format: str = "markdown",
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """导出执行者 Agent 执行记录为 Markdown（权限口径与 GET /experiments/{exp_id} 一致）。"""
    from app.services import chat_export

    goal, exp = _get_exp(db, user, exp_id)
    return chat_export.export_experiment_agent_markdown(
        db, goal, exp, getattr(request.app.state, "settings", None), export_format=format,
    )


@router.get("/experiments/{exp_id}/ops")
def get_experiment_ops(exp_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """实验运维信息：阶段时间轴、工具调用耗时、资源占用。"""
    from app.services import experiment_ops

    goal, exp = _get_exp(db, user, exp_id)
    return experiment_ops.ops_dto(db, goal, exp, getattr(request.app.state, "settings", None))


@router.post("/experiments/{exp_id}/agent-messages")
def post_experiment_agent_message(
    exp_id: int, body: ExperimentAgentMessageBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """运行中的执行者 Agent 发送补充消息（入队，由 Agent 循环在下一轮注入）。"""
    from app.services import experiment_trace

    goal, exp = _get_owned_exp(db, user, exp_id)
    text = (body.text or "").strip()
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    if not text and not attachments:
        raise HTTPException(status_code=422, detail="消息不能为空")
    return experiment_trace.post_message(db, exp.id, text, attachments=attachments or None)


@router.post("/experiments/{exp_id}/agent-messages/steer")
def steer_experiment_agent_message(
    exp_id: int, body: ExperimentAgentMessageBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """插队发送运行中的执行者 Agent 补充消息：立即入队并请求中止当前正在进行的生成 / 下一工具间隙。

    与 ``agent-messages`` 不同：不等当前轮自然结束，而是请求协作式打断当前轮（流式每段 / 下一个工具调用前
    检查），保留已生成的部分内容后立刻带着这条消息开新一轮。消息仍先以 ``status=queued`` 落库，返回
    ``{ok, steered, queued, seq}``；会话未运行时 409。远端长时间阻塞的单个工具调用无法中途打断（在工具
    结束时生效）。
    """
    from app.services import experiment_trace

    goal, exp = _get_owned_exp(db, user, exp_id)
    text = (body.text or "").strip()
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    if not text and not attachments:
        raise HTTPException(status_code=422, detail="消息不能为空")
    return experiment_trace.steer_message(db, exp.id, text, attachments=attachments or None)


@router.post("/experiments/{exp_id}/agent-stop")
def stop_experiment_agent(
    exp_id: int, body: StopBody | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """请求停止运行中的执行者 Agent（协作式：在当前流式片段 / 工具轮次之间检查取消标记）。

    幂等：会话未运行时返回 200 + active=false。停止后落 ``status=stopped`` 状态事件与会话状态，
    已产生的正文 / 工具结果保留；队列里尚未发送的补充消息标记为 expired（不再自动继续）。
    """
    from app.services import experiment_trace

    goal, exp = _get_owned_exp(db, user, exp_id)
    db.commit()
    info = _stop_info(body)
    res = experiment_trace.request_stop(
        db, exp.id, reason_code=info["reason_code"], reason_label=info["reason_label"], note=info["note"],
    )
    active = bool(res.get("requested"))
    if active:
        db.add(AuditLog(
            firm_id=goal.firm_id, user_id=user.id, action="experiment.agent.stop",
            detail={"goal_id": goal.id, "experiment_id": exp.id, **info},
        ))
        try:
            from app.services import quality as quality_svc
            quality_svc.record_event(
                db, kind="stop", firm_id=goal.firm_id, user_id=user.id,
                goal_id=goal.id, project_id=goal.project_id,
                target_type="experiment_agent", target_id=exp.id,
                detail={"surface": "experiment_agent", **info},
            )
        except Exception:  # noqa: BLE001
            pass
        db.commit()
    return {"ok": True, "active": active, "stopping": active, "stopped": False, "seq": res.get("seq"), **info}


@router.post("/experiments/{exp_id}/agent-messages/{seq}/cancel")
def cancel_experiment_agent_message(
    exp_id: int, seq: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """撤回一条尚在排队的补充消息（仅 status=queued 可撤回，由 _get_exp 做权限口径）。"""
    from app.services import experiment_trace

    goal, exp = _get_owned_exp(db, user, exp_id)
    result = experiment_trace.cancel_queued_message(db, exp.id, seq)
    if result.get("ok"):
        return {"ok": True, "seq": result["seq"], "status": "cancelled"}
    reason = result.get("reason")
    if reason == "not_found":
        raise HTTPException(status_code=404, detail="消息不存在或已失效")
    if reason == "not_queued":
        status = str(result.get("status") or "")
        detail = "消息已发送或已结束，无法撤回"
        if status:
            detail = f"{detail}（当前状态：{status}）"
        raise HTTPException(status_code=409, detail=detail)
    raise HTTPException(status_code=409, detail="执行者 Agent 未在运行，无需撤回")


@router.post("/experiments/{exp_id}/agent-messages/{seq}/edit-resend")
def edit_resend_experiment_agent_message(
    exp_id: int, seq: int, body: ExperimentAgentMessageBody, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """编辑最后一条用户消息并重新运行执行者 Agent：更新内容、删除其后的旧事件与旧日志后重发。"""
    from app.services import experiment_trace

    goal, exp = _get_owned_exp(db, user, exp_id)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    result = experiment_trace.edit_resend(
        db, goal, exp, seq, text,
        settings=getattr(request.app.state, "settings", None),
        transport=getattr(request.app.state, "llm_transport", None),
        attachments=attachments or None,
    )
    try:
        from app.services import quality as quality_svc
        quality_svc.record_event(
            db, kind="edit_resend", firm_id=goal.firm_id, user_id=user.id,
            goal_id=goal.id, project_id=goal.project_id,
            target_type="experiment_agent_message", target_id=exp.id,
            detail={"surface": "experiment_agent", "seq": seq},
        )
        db.commit()
    except Exception:  # noqa: BLE001
        pass
    return result


@router.post("/experiments/{exp_id}/agent-compact")
def request_experiment_agent_compact(
    exp_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """手动请求压缩运行中执行者 Agent 的上下文（下一轮模型请求前执行）。"""
    from app.services import experiment_trace

    goal, exp = _get_owned_exp(db, user, exp_id)
    seq = experiment_trace.request_compact(db, exp.id)
    if seq is None:
        raise HTTPException(status_code=409, detail="执行者 Agent 未在运行，无法手动压缩")
    return {"ok": True, "queued": True, "seq": seq}


@router.post("/experiments/{exp_id}/redispatch")
def redispatch_experiment(exp_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """重派未启动 / 服务重启中断的实验（按目标当前配置补一个实验）。"""
    return goal_svc.redispatch_experiment(
        db, user, exp_id,
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
    )


@router.get("/experiments/{exp_id}/report")
def get_report(exp_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import report_export

    goal, exp = _get_exp(db, user, exp_id)
    return report_export.build_report_payload(db, goal, exp)


@router.get("/experiments/{exp_id}/report/export")
def export_report(
    exp_id: int, request: Request, format: str = "markdown",
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """导出实验报告为 Markdown（权限口径与 GET /experiments/{exp_id}/report 一致）。"""
    from app.services import report_export

    goal, exp = _get_exp(db, user, exp_id)
    return report_export.export_experiment_report(
        db, goal, exp, getattr(request.app.state, "settings", None), export_format=format,
    )


@router.get("/experiments/{exp_id}/review")
def get_review(exp_id: int, scope: str = "actual", q: str = "", file: int = 0, page: int = 1, page_size: int = 20,
               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    goal, exp = _get_exp(db, user, exp_id)
    return build_review(goal, exp, scope, q, file, page, page_size, db=db)
