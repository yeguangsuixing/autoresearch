"""项目模型训练专家（研究总监）对话（/projects/{project_id}/director*、/director-chat/*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StrictInt
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    AuditLog,
    ChatTurn,
    DirectorReview,
    Goal,
    LLMRequestLog,
    ProjectDirectorMessage,
    User,
)
from app.services import chat_runtime
from app.services import projects as proj_svc

from ._common import _resolve_attachments, _stop_info
from ._models import MessageBody, StopBody

router = APIRouter()


class DirectorReviewBody(BaseModel):
    """手动触发模型训练专家复盘：可选目标与 force（手动触发本身不受间隔节流限制）。"""

    goal_id: int | None = None
    force: bool = False


class DirectorReviewSettingsBody(BaseModel):
    """项目级模型训练专家定时复盘间隔（分钟）：0 表示关闭定时复盘。"""

    interval_minutes: StrictInt


# ---------- projects & drafts ----------


@router.get("/projects/{project_id}/director/messages")
def director_messages(
    project_id: int, request: Request, goal_id: int | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """项目级模型训练专家对话记录与状态；共享项目成员可读，仅所有者可发送。"""
    from app.services import research_director_chat as director_chat

    res = director_chat.list_messages(
        db, user, project_id, settings=request.app.state.settings, goal_id=goal_id,
    )
    res["generating"] = chat_runtime.hub.is_active(("director", project_id))
    return res


@router.get("/projects/{project_id}/director-chat/export")
def director_chat_export(
    project_id: int, format: str = "markdown",
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """导出项目模型训练专家对话为 Markdown（仅项目所有者可导出）。"""
    from app.services import chat_export

    return chat_export.export_director_chat(db, user, project_id, export_format=format)


@router.post("/projects/{project_id}/director-chat/compact")
def director_compact(project_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """手动压缩模型训练专家对话：强制折叠最近保留条数之外的较早消息并持久化滚动摘要。"""
    from app.providers.llm import LLMError
    from app.services import research_director_chat as director_chat

    project = proj_svc.get_owned_project(db, user, project_id)
    try:
        compression = director_chat.compact_chat(
            db, user, project.id, request.app.state.settings,
            getattr(request.app.state, "llm_transport", None),
        )
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=f"对话压缩失败：{exc.message}") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if compression.get("compacted"):
        db.add(AuditLog(
            firm_id=project.firm_id, user_id=user.id, action="project.director_chat.compact",
            detail={
                "project_id": project.id, "dropped_messages": compression.get("dropped_messages"),
                "kept_messages": compression.get("kept_messages"), "covered_id": compression.get("covered_id"),
                "mode": compression.get("mode"),
            },
        ))
        db.commit()
    return {"compression": compression}


@router.get("/projects/{project_id}/director-chat/summary")
def director_chat_summary(
    project_id: int,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """查看项目模型训练专家对话当前持久化的滚动摘要（仅项目所有者可查看）。"""
    from app.services import history_compaction

    project = proj_svc.get_owned_project(db, user, project_id)
    return history_compaction.summary_view(db, "director", project.id)


@router.post("/projects/{project_id}/director/messages/queue")
def director_message_queue(project_id: int, body: MessageBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """回合进行中排队一条用户消息；没有进行中的回合时不排队并返回 active=false。"""
    project = proj_svc.get_owned_project(db, user, project_id)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    rt = chat_runtime.hub.get(("director", project.id))
    if rt is None or rt.is_closed():
        return {"ok": True, "active": False, "queued": 0}
    msg = ProjectDirectorMessage(
        firm_id=project.firm_id, project_id=project.id, user_id=user.id,
        role="user", content=text, status="queued", attachments=attachments or None,
    )
    db.add(msg)
    db.commit()
    active, queued = rt.enqueue(text, msg.id, attachments=attachments or None)
    if not active:
        msg.status = ""
        db.commit()
    return {"ok": True, "active": active, "queued": queued}


@router.post("/projects/{project_id}/director-chat/stop")
def director_chat_stop(
    project_id: int, request: Request, body: StopBody | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """停止进行中的项目级模型训练专家回合（幂等：无进行中回合返回 200 + active=false）。"""
    project = proj_svc.get_owned_project(db, user, project_id)
    db.commit()
    info = _stop_info(body)
    active = chat_runtime.hub.request_stop(("director", project.id), info)
    if active:
        db.add(AuditLog(
            firm_id=project.firm_id, user_id=user.id, action="project.director_chat.stop",
            detail={"project_id": project.id, **info},
        ))
        try:
            from app.services import quality as quality_svc
            quality_svc.record_event(
                db, kind="stop", firm_id=project.firm_id, user_id=user.id,
                project_id=project.id, target_type="director", target_id=project.id,
                detail={"surface": "director", **info},
            )
        except Exception:  # noqa: BLE001
            pass
        db.commit()
    return {"ok": True, "active": bool(active), "stopping": bool(active), **info}


@router.delete("/projects/{project_id}/director/messages/{message_id}/queue")
def director_message_queue_cancel(
    project_id: int, message_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """撤回尚在内存队列里的模型训练专家对话排队消息（仅 status=queued 且未被取用的消息可撤回）。"""
    project = proj_svc.get_owned_project(db, user, project_id)
    msg = db.get(ProjectDirectorMessage, message_id)
    if msg is None or msg.project_id != project.id:
        raise HTTPException(status_code=404, detail="消息不存在")
    if msg.role != "user":
        raise HTTPException(status_code=422, detail="仅支持撤回用户消息")
    current = str(msg.status or "")
    if current != "queued":
        status = f"（当前状态：{current}）" if current else ""
        raise HTTPException(status_code=409, detail=f"消息已进入本轮请求，无法撤回{status}")
    rt = chat_runtime.hub.get(("director", project.id))
    if rt is None or rt.is_closed() or not rt.cancel_queued(msg_id=msg.id):
        raise HTTPException(status_code=409, detail="消息已进入本轮请求，无法撤回")
    msg.status = "cancelled"
    db.commit()
    return {"ok": True, "cancelled": True, "id": msg.id, "status": "cancelled"}


@router.get("/projects/{project_id}/director/stream")
def director_stream_reconnect(project_id: int, request: Request, user: User = Depends(get_current_user),
                              db: Session = Depends(get_db)):
    """重新连接模型训练专家回合：进程重启后回放数据库事件并接续；空闲时返回 idle。"""
    project = proj_svc.get_owned_project(db, user, project_id)
    return chat_runtime.reconnect_response(request.app.state, "director", project.id)


@router.post("/projects/{project_id}/director/messages/stream")
def director_message_stream(project_id: int, body: MessageBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """与项目级模型训练专家对话：SSE 逐段推送 text / tool_call / tool_result / user_message / done / error。
    生成在后台线程中执行（刷新/断开后继续），回合进行中再发送的消息会排队并在下一次模型请求前带上。"""
    from app.services import agent as agent_svc

    project = proj_svc.get_owned_project(db, user, project_id)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if not agent_svc.agent_roles_enabled(settings):
        raise HTTPException(status_code=409, detail="AGENT_NOT_CONFIGURED: 未启用 Agent 模型")
    cfg = agent_svc._cfg(db, project.owner_id)
    missing = agent_svc.missing_config_detail(cfg, agent_svc.resolve_options(cfg, settings))
    if missing:
        raise HTTPException(status_code=409, detail=missing)
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    ctx = {
        "app_state": request.app.state, "user_id": user.id, "project_id": project.id,
        "goal_id": body.goal_id, "settings": settings, "transport": transport,
    }
    active_rt = chat_runtime.hub.get(("director", project.id))
    if active_rt is not None and not active_rt.is_closed():
        msg = ProjectDirectorMessage(
            firm_id=project.firm_id, project_id=project.id, user_id=user.id,
            role="user", content=text, status="queued", attachments=attachments or None,
        )
        db.add(msg)
        db.commit()
        ok, _queued = active_rt.enqueue(text, msg.id, attachments=attachments or None)
        if ok:
            return chat_runtime.sse_response(active_rt)
    rt, _action = chat_runtime.hub.submit_or_enqueue(
        ("director", project.id), chat_runtime.director_turn, ctx,
        lambda: chat_runtime.director_initial_params(project.id, text, body.goal_id, attachments=attachments or None),
        enqueue_text=text,
    )
    return chat_runtime.sse_response(rt)


@router.post("/projects/{project_id}/director/messages/{message_id}/edit-resend")
def director_message_edit_resend(
    project_id: int, message_id: int, body: MessageBody, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """编辑最后一条用户消息并重新生成：更新内容、删除其后的助手回复与旧请求日志，再启动新一轮。

    项目级对话中的消息不按目标归属（goal_id 只表示当前查看目标），因此「最后一条用户消息」
    在整个项目范围内判断；body.goal_id 仅作为新一轮的当前查看目标传入。
    """
    from app.services import agent as agent_svc

    project = proj_svc.get_owned_project(db, user, project_id)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    msg = db.get(ProjectDirectorMessage, message_id)
    if msg is None or msg.project_id != project.id:
        raise HTTPException(status_code=404, detail="消息不存在")
    if msg.role != "user":
        raise HTTPException(status_code=422, detail="仅支持编辑用户消息")
    active_rt = chat_runtime.hub.get(("director", project.id))
    if active_rt is not None and not active_rt.is_closed():
        raise HTTPException(status_code=409, detail="正在生成中，无法编辑")
    later_user = db.scalar(
        select(ProjectDirectorMessage.id).where(
            ProjectDirectorMessage.project_id == project.id, ProjectDirectorMessage.role == "user",
            ProjectDirectorMessage.id > msg.id,
        ).limit(1)
    )
    if later_user is not None:
        raise HTTPException(status_code=409, detail="仅支持编辑最后一条用户消息")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if not agent_svc.agent_roles_enabled(settings):
        raise HTTPException(status_code=409, detail="AGENT_NOT_CONFIGURED: 未启用 Agent 模型")
    cfg = agent_svc._cfg(db, project.owner_id)
    missing = agent_svc.missing_config_detail(cfg, agent_svc.resolve_options(cfg, settings))
    if missing:
        raise HTTPException(status_code=409, detail=missing)
    edit_attachments = _resolve_attachments(db, user, body.attachments) if body.attachments is not None else None
    msg.content = text
    msg.status = "running"
    if edit_attachments is not None:
        msg.attachments = edit_attachments or None
    effective_attachments = list(msg.attachments or []) or None
    db.execute(
        delete(ProjectDirectorMessage).where(
            ProjectDirectorMessage.project_id == project.id, ProjectDirectorMessage.id > msg.id,
            ProjectDirectorMessage.role != "user",
        )
    )
    turn_ids = list(db.scalars(
        select(ChatTurn.id).where(
            ChatTurn.kind == "director", ChatTurn.target_id == project.id,
            ChatTurn.user_message_id == msg.id,
        )
    ).all())
    log_filters = [LLMRequestLog.message_id == msg.id]
    if turn_ids:
        log_filters.append(LLMRequestLog.turn_id.in_(turn_ids))
    db.execute(
        delete(LLMRequestLog).where(
            LLMRequestLog.scope_type == "director", LLMRequestLog.scope_id == project.id,
            or_(*log_filters),
        )
    )
    try:
        from app.services import quality as quality_svc
        quality_svc.record_event(
            db, kind="edit_resend", firm_id=project.firm_id, user_id=user.id,
            project_id=project.id, target_type="director_message", target_id=msg.id,
            detail={"surface": "director"},
        )
    except Exception:  # noqa: BLE001 质量信号失败不影响对话
        pass
    db.commit()
    ctx = {
        "app_state": request.app.state, "user_id": user.id, "project_id": project.id,
        "goal_id": body.goal_id, "settings": settings, "transport": transport,
    }
    rt, _action = chat_runtime.hub.submit_or_enqueue(
        ("director", project.id), chat_runtime.director_turn, ctx,
        lambda: {
            "text": text, "tokens": [], "edit_message_id": msg.id, "goal_id": body.goal_id,
            "attachments": effective_attachments,
        },
    )
    return chat_runtime.sse_response(rt)


@router.get("/projects/{project_id}/director/llm-requests")
def director_llm_requests(
    project_id: int,
    message_id: int | None = None,
    latest: int = 0,
    kind: str | None = None,
    goal_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """查询项目模型训练专家对话的 LLM 请求日志（提示词出处、请求体、响应、重试与耗时）。

    项目级对话的消息与请求日志不按目标归属：``goal_id`` 仅为与前端调用保持参数兼容而接受，
    不参与过滤（当前查看目标只影响该轮提示词上下文，不改变日志归属）。

    - kind 指定时（如 chat / compaction）按类型返回该项目的全部日志。
    - message_id 指定时：用户消息按其 id（或所属轮次）取日志；助手消息按其 turn_id（或上一条
      用户消息所属轮次）取日志。
    - 否则返回最新一轮对话（latest / 默认）的请求日志。
    """
    from app.services import llm_trace

    project = proj_svc.get_owned_project(db, user, project_id)
    hub_active = chat_runtime.hub.is_active(("director", project.id))
    if kind:
        requests = llm_trace.list_requests(db, scope_type="director", scope_id=project.id, kind=kind)
        return {"requests": requests, "turn_id": None, "message_id": None, "active": False}
    if message_id is not None:
        msg = db.get(ProjectDirectorMessage, message_id)
        if msg is None or msg.project_id != project.id:
            raise HTTPException(status_code=404, detail="消息不存在")
        turn_id = None
        requests: list[dict] = []
        if msg.role == "user":
            requests = llm_trace.list_requests(
                db, scope_type="director", scope_id=project.id, kind="chat", message_id=msg.id,
            )
            if requests:
                turn_id = next((r.get("turn_id") for r in requests if r.get("turn_id")), None)
            else:
                turn = db.scalar(
                    select(ChatTurn).where(
                        ChatTurn.kind == "director", ChatTurn.target_id == project.id,
                        ChatTurn.user_message_id == msg.id,
                    ).order_by(ChatTurn.id.desc()).limit(1)
                )
                if turn is not None:
                    turn_id = turn.id
                    requests = llm_trace.list_requests(
                        db, scope_type="director", scope_id=project.id, kind="chat", turn_id=turn.id,
                    )
        else:
            turn_id = msg.turn_id
            if turn_id is None:
                prev_user_id = db.scalar(
                    select(func.max(ProjectDirectorMessage.id)).where(
                        ProjectDirectorMessage.project_id == project.id,
                        ProjectDirectorMessage.role == "user", ProjectDirectorMessage.id < msg.id,
                    )
                )
                if prev_user_id is not None:
                    turn = db.scalar(
                        select(ChatTurn).where(
                            ChatTurn.kind == "director", ChatTurn.target_id == project.id,
                            ChatTurn.user_message_id == prev_user_id,
                        ).order_by(ChatTurn.id.desc()).limit(1)
                    )
                    turn_id = turn.id if turn is not None else None
            if turn_id is not None:
                requests = llm_trace.list_requests(
                    db, scope_type="director", scope_id=project.id, kind="chat", turn_id=turn_id,
                )
        active = hub_active or any(r.get("status") == "running" for r in requests)
        return {"requests": requests, "turn_id": turn_id, "message_id": msg.id, "active": active}
    data = llm_trace.latest_turn_requests(db, scope_type="director", scope_id=project.id, kind="chat")
    requests = data.get("requests") or []
    active = hub_active or any(r.get("status") == "running" for r in requests)
    return {
        "requests": requests, "turn_id": data.get("turn_id"),
        "message_id": data.get("message_id"), "active": active,
    }


# ---------- 模型训练专家复盘（研究总监定期/手动复盘并给协调者发消息） ----------
@router.post("/projects/{project_id}/director/review")
def director_review_trigger(
    project_id: int, request: Request, body: DirectorReviewBody | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """手动触发模型训练专家对目标协调者近期表现的复盘（仅项目所有者）。

    未指定 goal_id 时取该项目第一个「研究中」目标；已有 running 复盘时返回
    started=false 与已有 review；未配置可用模型或无可用目标返回 409。
    """
    from app.services import agent as agent_svc
    from app.services import director_review as review_svc

    project = proj_svc.get_owned_project(db, user, project_id)
    body = body or DirectorReviewBody()
    if body.goal_id is not None:
        goal = db.scalar(select(Goal).where(Goal.id == body.goal_id, Goal.project_id == project.id))
        if goal is None:
            raise HTTPException(status_code=404, detail="目标不存在")
    else:
        goal = db.scalar(
            select(Goal).where(Goal.project_id == project.id, Goal.state == "研究中").order_by(Goal.id)
        )
        if goal is None:
            raise HTTPException(status_code=409, detail="项目中暂无「研究中」的目标，无法复盘")
    settings = request.app.state.settings
    if not agent_svc.agent_roles_enabled(settings):
        raise HTTPException(status_code=409, detail="AGENT_NOT_CONFIGURED: 未启用 Agent 模型")
    cfg = agent_svc._cfg(db, project.owner_id)
    missing = agent_svc.missing_config_detail(cfg, agent_svc.resolve_options(cfg, settings))
    if missing:
        raise HTTPException(status_code=409, detail=missing)
    # 复盘以「对话事件 + 模型训练专家 Agent 答复」方式运行：把复盘事件推入专家对话，
    # Agent 回复中调用 send_coordinator_message 时记录通知，轮次结束时回填复盘行
    result = review_svc.trigger_review_via_chat(
        db, project, goal, trigger="manual", settings=settings,
        transport=getattr(request.app.state, "llm_transport", None), app_state=request.app.state,
    )
    reason = result.get("reason") or ""
    if reason == "agent_not_configured":
        raise HTTPException(
            status_code=409,
            detail=result.get("error") or missing or "AGENT_NOT_CONFIGURED: 请先完成个人 Agent 设置",
        )
    if reason == "goal_not_found":
        raise HTTPException(status_code=404, detail="目标不存在")
    if reason == "no_active_goal":
        raise HTTPException(status_code=409, detail="项目中暂无「研究中」的目标，无法复盘")
    if result.get("started"):
        return {"started": True, "review": result.get("review")}
    if reason == "running":
        return {"started": False, "reason": "running", "review": result.get("review")}
    if reason == "submit_failed" and result.get("review"):
        raise HTTPException(status_code=503, detail="启动复盘失败，请稍后重试")
    raise HTTPException(status_code=500, detail="启动复盘失败，请稍后重试")


@router.get("/projects/{project_id}/director/review-settings")
def director_review_settings_get(
    project_id: int,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """项目级模型训练专家定时复盘设置（共享项目成员可读）：{"interval_minutes": N}，0 表示关闭。"""
    from app.services import director_review as review_svc

    project = proj_svc.get_project_or_404(db, user, project_id)
    return review_svc.review_settings_dto(project)


@router.put("/projects/{project_id}/director/review-settings")
def director_review_settings_put(
    project_id: int, body: DirectorReviewSettingsBody,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """保存项目级模型训练专家定时复盘设置（仅项目所有者）：{"ok": true, "interval_minutes": N}。
    interval_minutes=0 关闭定时复盘；范围 0..10080（7 天），越界返回 422。"""
    from app.services import director_review as review_svc

    project = proj_svc.get_owned_project(db, user, project_id)
    try:
        return review_svc.update_review_settings(db, project, body.interval_minutes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/projects/{project_id}/director/reviews")
def director_reviews(
    project_id: int, goal_id: int | None = None, limit: int = 20,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """模型训练专家复盘记录（共享项目成员可读）；按 id 倒序，可按目标过滤。"""
    from app.services import director_review as review_svc

    project = proj_svc.get_project_or_404(db, user, project_id)
    try:
        lim = max(1, min(int(limit or 20), 100))
    except (TypeError, ValueError):
        lim = 20
    stmt = select(DirectorReview).where(DirectorReview.project_id == project.id)
    if goal_id is not None:
        stmt = stmt.where(DirectorReview.goal_id == goal_id)
    rows = db.scalars(stmt.order_by(DirectorReview.id.desc()).limit(lim)).all()
    return {"reviews": [review_svc.director_review_dto(r) for r in rows]}
