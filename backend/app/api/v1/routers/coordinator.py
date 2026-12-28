"""目标协调者对话与控制（/goals/{goal_id}/coordinator/*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    AuditLog,
    ChatTurn,
    GoalChatMessage,
    LLMRequestLog,
    User,
)
from app.services import chat_runtime
from app.services import goals as goal_svc
from app.services import subagents as subagent_svc

from ._common import _resolve_attachments, _stop_info
from ._models import MessageBody, StopBody

router = APIRouter()


class SessionBody(BaseModel):
    title: str | None = None


class SessionTitleBody(BaseModel):
    title: str | None = None


# ---------- goals & research ----------


@router.post("/goals/{goal_id}/coordinator/compact/stream")
def coordinator_compact_stream(goal_id: int, request: Request, session_id: int | None = None,
                               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """手动压缩协调者对话（流式）：SSE 推送 compaction_delta / compaction / compaction_done。

    压缩在后台回合运行时执行；压缩期间新发的消息进入排队，压缩完成后自动请求模型。按会话。
    """
    from app.services import agent as agent_svc
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    session = coord_svc.get_session_or_404(db, goal, session_id)
    sid = session.id
    db.commit()
    if chat_runtime.hub.is_active(coord_svc.get_hub_key(goal.id, session)):
        raise HTTPException(status_code=409, detail="协调者对话正在生成中，请稍后再试")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    found = agent_svc.get_agent_client(
        db, goal.project.owner_id, settings, transport, timeout=20.0, max_retries=0, role="compaction",
    )
    if not found:
        raise HTTPException(status_code=409, detail="未配置可用的模型，无法压缩对话上下文")
    ctx = {
        "app_state": request.app.state, "user_id": user.id, "goal_id": goal.id, "session_id": sid,
        "settings": settings, "transport": transport,
    }
    rt, action = chat_runtime.hub.submit_or_enqueue(
        coord_svc.get_hub_key(goal.id, session), chat_runtime.coordinator_compact_then_turn, ctx,
        lambda: {"compact": True},
    )
    if action == "busy":
        raise HTTPException(status_code=409, detail="协调者对话正在生成中，请稍后再试")
    return chat_runtime.sse_response(rt)


@router.post("/goals/{goal_id}/coordinator/compact")
def coordinator_compact(goal_id: int, request: Request, session_id: int | None = None,
                        user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """手动压缩协调者对话：强制折叠最近保留条数之外的较早消息并持久化滚动摘要。"""
    from app.providers.llm import LLMError
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    try:
        compression = coord_svc.compact_chat(
            db, user, goal.id, request.app.state.settings,
            getattr(request.app.state, "llm_transport", None), session_id=session_id,
        )
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=f"对话压缩失败：{exc.message}") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if compression.get("compacted"):
        db.add(AuditLog(
            firm_id=goal.firm_id, user_id=user.id, action="goal.coordinator.compact",
            detail={
                "goal_id": goal.id, "session_id": session_id,
                "dropped_messages": compression.get("dropped_messages"),
                "kept_messages": compression.get("kept_messages"), "covered_id": compression.get("covered_id"),
                "mode": compression.get("mode"),
            },
        ))
        db.commit()
    return {"compression": compression}


@router.get("/goals/{goal_id}/coordinator/summary")
def coordinator_summary(
    goal_id: int, session_id: int | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """查看目标协调者对话当前持久化的滚动摘要（仅项目所有者可查看；按会话，缺省默认会话）。"""
    from app.services import coordinator as coord_svc
    from app.services import history_compaction

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
    db.commit()
    session = coord_svc.get_session_or_404(db, goal, session_id)
    scope_type, scope_id = coord_svc._coordinator_summary_scope(goal.id, session.id, default.id)
    return history_compaction.summary_view(db, scope_type, scope_id)


@router.get("/goals/{goal_id}/coordinator/todos")
def coordinator_todos(
    goal_id: int,
    status: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """目标协调者维护的待办清单（默认仅 pending；status 过滤/all 返回全部）；需登录且目标可见。"""
    from sqlalchemy import func as sa_func

    from app.db.base import local_str
    from app.models import CoordinatorTodo

    goal = goal_svc.get_goal_or_404(db, user, goal_id)
    if status is not None and status not in ("pending", "done", "cancelled", "all"):
        raise HTTPException(status_code=422, detail="status 仅支持 pending/done/cancelled/all")
    query = select(CoordinatorTodo).where(CoordinatorTodo.goal_id == goal.id)
    # 缺省仅返回 pending（与旧行为一致）；status=all 返回全部状态的待办
    if status != "all":
        query = query.where(CoordinatorTodo.status == (status or "pending"))
    rows = db.scalars(query.order_by(CoordinatorTodo.sort_id, CoordinatorTodo.id)).all()
    todos = [
        {
            "id": t.id,
            "content": t.content,
            "status": t.status,
            "created_at": local_str(t.created_at) or "",
            "updated_at": local_str(t.updated_at) or "",
        }
        for t in rows
    ]
    pending_count = db.scalar(
        select(sa_func.count()).select_from(CoordinatorTodo).where(
            CoordinatorTodo.goal_id == goal.id, CoordinatorTodo.status == "pending"
        )
    ) or 0
    done_count = db.scalar(
        select(sa_func.count()).select_from(CoordinatorTodo).where(
            CoordinatorTodo.goal_id == goal.id, CoordinatorTodo.status == "done"
        )
    ) or 0
    db.commit()
    return {"todos": todos, "pending_count": int(pending_count), "done_count": int(done_count)}


# ---------- sessions CRUD ----------


@router.get("/goals/{goal_id}/coordinator/sessions")
def coordinator_sessions(goal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """目标协调者对话的全部会话（默认会话在前，其余按更新时间倒序）。"""
    from app.services import coordinator as coord_svc

    return coord_svc.list_sessions(db, user, goal_id)


@router.post("/goals/{goal_id}/coordinator/sessions")
def coordinator_session_create(goal_id: int, body: SessionBody | None = None,
                               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """新建会话；标题为空时由服务端生成（如「会话 2」）。"""
    from app.services import coordinator as coord_svc

    return coord_svc.create_session(db, user, goal_id, body.title if body is not None else None)


@router.patch("/goals/{goal_id}/coordinator/sessions/{session_id}")
def coordinator_session_update(goal_id: int, session_id: int, body: SessionTitleBody,
                               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """重命名会话（去首尾空白，空标题 422，长度 ≤120）。"""
    from app.services import coordinator as coord_svc

    return coord_svc.update_session(db, user, goal_id, session_id, body.title)


@router.delete("/goals/{goal_id}/coordinator/sessions/{session_id}")
def coordinator_session_delete(goal_id: int, session_id: int,
                               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """删除非默认会话（连同其消息、轮次与摘要）；默认会话或生成中返回 409。"""
    from app.services import coordinator as coord_svc

    return coord_svc.delete_session(db, user, goal_id, session_id)


@router.get("/goals/{goal_id}/coordinator/llm-requests")
def coordinator_llm_requests(
    goal_id: int,
    message_id: int | None = None,
    latest: int = 0,
    kind: str | None = None,
    session_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """查询协调者对话的 LLM 请求日志（提示词出处、请求体、响应、重试与耗时）。

    - kind 指定时按类型返回该目标全部日志。
    - message_id 指定时：用户消息按其 id（或所属轮次）取日志；助手消息按其 turn_id（或上一条
      用户消息所属轮次）取日志。
    - 否则返回最新一轮对话（latest / 默认）的请求日志。
    """
    from app.services import coordinator as coord_svc
    from app.services import llm_trace

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
    db.commit()
    session = coord_svc.get_session_or_404(db, goal, session_id)
    sid = session.id
    hub_active = chat_runtime.hub.is_active(coord_svc._hub_key(goal.id, sid))
    if kind and message_id is None:
        requests = llm_trace.list_requests(db, scope_type="coordinator", scope_id=goal.id, kind=kind)
        return {"requests": requests, "turn_id": None, "message_id": None, "active": False, "session_id": sid}
    turn_where = [ChatTurn.kind == "coordinator", ChatTurn.target_id == goal.id]
    if sid == default.id:
        turn_where.append(or_(ChatTurn.session_id == sid, ChatTurn.session_id.is_(None)))
    else:
        turn_where.append(ChatTurn.session_id == sid)
    if message_id is not None:
        msg = db.get(GoalChatMessage, message_id)
        if msg is None or msg.goal_id != goal.id:
            raise HTTPException(status_code=404, detail="消息不存在")
        msg_null_ok = sid == default.id and msg.session_id is None
        if msg.session_id != sid and not msg_null_ok:
            raise HTTPException(status_code=404, detail="消息不存在")
        turn_id = None
        requests: list[dict] = []
        if msg.role == "user":
            requests = llm_trace.list_requests(
                db, scope_type="coordinator", scope_id=goal.id, kind="chat", message_id=msg.id,
            )
            if requests:
                turn_id = next((r.get("turn_id") for r in requests if r.get("turn_id")), None)
            else:
                turn = db.scalar(
                    select(ChatTurn).where(*turn_where, ChatTurn.user_message_id == msg.id)
                    .order_by(ChatTurn.id.desc()).limit(1)
                )
                if turn is not None:
                    turn_id = turn.id
                    requests = llm_trace.list_requests(
                        db, scope_type="coordinator", scope_id=goal.id, kind="chat", turn_id=turn.id,
                    )
        else:
            turn_id = msg.turn_id
            if turn_id is None:
                prev_user_id = db.scalar(
                    select(func.max(GoalChatMessage.id)).where(
                        *coord_svc.session_messages_where(goal.id, sid, default.id),
                        GoalChatMessage.role == "user", GoalChatMessage.id < msg.id,
                    )
                )
                if prev_user_id is not None:
                    turn = db.scalar(
                        select(ChatTurn).where(*turn_where, ChatTurn.user_message_id == prev_user_id)
                        .order_by(ChatTurn.id.desc()).limit(1)
                    )
                    turn_id = turn.id if turn is not None else None
            if turn_id is not None:
                requests = llm_trace.list_requests(
                    db, scope_type="coordinator", scope_id=goal.id, kind="chat", turn_id=turn_id,
                )
        active = hub_active or any(r.get("status") == "running" for r in requests)
        return {"requests": requests, "turn_id": turn_id, "message_id": msg.id, "active": active}
    data = llm_trace.latest_turn_requests(db, scope_type="coordinator", scope_id=goal.id, kind="chat")
    requests = data.get("requests") or []
    active = hub_active or any(r.get("status") == "running" for r in requests)
    return {
        "requests": requests, "turn_id": data.get("turn_id"),
        "message_id": data.get("message_id"), "active": active,
    }


@router.get("/goals/{goal_id}/coordinator/messages")
def coordinator_messages(goal_id: int, request: Request, session_id: int | None = None,
                         user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import coordinator as coord_svc

    res = coord_svc.list_messages(db, user, goal_id, settings=request.app.state.settings, session_id=session_id)
    sid = res["session_id"]
    if sid is not None:
        res["generating"] = chat_runtime.hub.is_active(coord_svc._hub_key(goal_id, sid))
    res["sessions"] = coord_svc.list_sessions(db, user, goal_id)["sessions"]
    return res


@router.get("/goals/{goal_id}/coordinator/export")
def coordinator_export(
    goal_id: int, format: str = "markdown", session_id: int | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """导出目标协调者对话为 Markdown（仅项目所有者可导出；按会话）。"""
    from app.services import chat_export

    return chat_export.export_coordinator_chat(db, user, goal_id, export_format=format, session_id=session_id)


@router.post("/goals/{goal_id}/coordinator/messages/queue")
def coordinator_message_queue(goal_id: int, body: MessageBody, session_id: int | None = None,
                              user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """回合进行中排队一条用户消息；没有进行中的回合时不排队并返回 active=false。按会话隔离。"""
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
    session = coord_svc.get_session_or_404(db, goal, session_id)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    # 携带 question_id 回答提问：与默认会话当前待答不匹配 → 409（不写消息、不入队）
    coord_svc.validate_question_id_for_answer(goal, session.id == default.id, body.question_id)
    question_id = (body.question_id or "").strip() or None
    # 先结束请求事务：后续可能启动后台回合或由其它连接写库
    db.commit()
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    rt = chat_runtime.hub.get(coord_svc.get_hub_key(goal.id, session))
    if rt is None or rt.is_closed():
        return {"ok": True, "active": False, "queued": 0}
    msg = GoalChatMessage(
        firm_id=goal.firm_id, goal_id=goal.id, user_id=user.id,
        role="user", content=text, status="queued", session_id=session.id, attachments=attachments or None,
    )
    db.add(msg)
    db.commit()
    active, queued = rt.enqueue(text, msg.id, attachments=attachments or None, question_id=question_id)
    if not active:
        msg.status = ""
        db.commit()
    return {"ok": True, "active": active, "queued": queued}


@router.post("/goals/{goal_id}/coordinator/messages/steer")
def coordinator_message_steer(goal_id: int, body: MessageBody, session_id: int | None = None,
                              user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """插队发送运行中协调者的新消息：落库为 queued 并入队，同时置插队打断标记。

    协调者循环在流式每段 / 下一个工具调用前 / 每轮开始前检查该标记（stop 优先）：立即中止当前
    生成或剩余工具，保留已生成的部分正文，不发 stopped、不结束回合、不级联停子 Agent，清标记后
    立刻带着这条新消息开新一轮（轮首 drain 取走排队消息）。会话未在运行返回 409（不写消息）。
    返回 ``{ok, steered, active, message_id, session_id, queued}``。
    """
    from app.services import chat_runtime
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
    session = coord_svc.get_session_or_404(db, goal, session_id)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    # 携带 question_id 回答提问：与默认会话当前待答不匹配 → 409（不写消息、不入队、不打断）
    coord_svc.validate_question_id_for_answer(goal, session.id == default.id, body.question_id)
    question_id = (body.question_id or "").strip() or None
    # 先结束请求事务：后续由其它连接写库 / 后台线程读取，避免 SQLite 写锁互等
    db.commit()
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    rt = chat_runtime.hub.get(coord_svc.get_hub_key(goal.id, session))
    if rt is None or rt.is_closed():
        raise HTTPException(status_code=409, detail="协调者当前未在运行，无法插队发送")
    msg = GoalChatMessage(
        firm_id=goal.firm_id, goal_id=goal.id, user_id=user.id,
        role="user", content=text, status="queued", session_id=session.id, attachments=attachments or None,
    )
    db.add(msg)
    db.commit()
    # 先入队再置插队标记：保证标记置位时队列里已有这条消息（队列为空=已被撤回，检查点不误打断）
    ok, _queued = rt.enqueue(text, msg.id, attachments=attachments or None, question_id=question_id)
    if not ok or not rt.request_steer():
        msg.status = ""
        db.commit()
        raise HTTPException(status_code=409, detail="协调者当前未在运行，无法插队发送")
    return {
        "ok": True, "steered": True, "active": True, "message_id": msg.id,
        "session_id": session.id, "queued": True,
    }


@router.delete("/goals/{goal_id}/coordinator/messages/{message_id}/queue")
def coordinator_message_queue_cancel(
    goal_id: int, message_id: int, session_id: int | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """撤回尚在内存队列里的协调者排队消息（仅 status=queued 且未被取用的消息可撤回）。"""
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
    session = coord_svc.get_session_or_404(db, goal, session_id)
    msg = db.get(GoalChatMessage, message_id)
    if msg is None or msg.goal_id != goal.id:
        raise HTTPException(status_code=404, detail="消息不存在")
    null_ok = session.id == default.id and msg.session_id is None
    if msg.session_id != session.id and not null_ok:
        raise HTTPException(status_code=404, detail="消息不存在")
    if msg.role != "user":
        raise HTTPException(status_code=422, detail="仅支持撤回用户消息")
    current = str(msg.status or "")
    if current != "queued":
        status = f"（当前状态：{current}）" if current else ""
        raise HTTPException(status_code=409, detail=f"消息已进入本轮请求，无法撤回{status}")
    rt = chat_runtime.hub.get(coord_svc.get_hub_key(goal.id, session))
    if rt is None or rt.is_closed() or not rt.cancel_queued(msg_id=msg.id):
        raise HTTPException(status_code=409, detail="消息已进入本轮请求，无法撤回")
    msg.status = "cancelled"
    db.commit()
    return {"ok": True, "cancelled": True, "id": msg.id, "status": "cancelled"}


@router.post("/goals/{goal_id}/coordinator/stop")
def coordinator_stop(goal_id: int, body: StopBody | None = None, session_id: int | None = None,
                     user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """停止进行中的协调者回合，并记录原因（供下一轮判断是否需要重新派活）。

    active 按会话判断（只停止指定/默认会话的回合）；子 Agent 属于目标级资源，级联停止保持不变（跨会话影响）。
    """
    from app.services import chat_runtime
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    session = coord_svc.get_session_or_404(db, goal, session_id)
    # 先结束请求事务：子 Agent 级联停止会经独立连接写库，不能与本次 flush 的写锁互等
    db.commit()
    info = _stop_info(body)
    active = chat_runtime.hub.request_stop(coord_svc.get_hub_key(goal.id, session), info)
    if active:
        db.add(AuditLog(firm_id=goal.firm_id, user_id=user.id, action="goal.coordinator.stop",
                        detail={"goal_id": goal.id, "session_id": session.id, **info}))
        try:
            from app.services import quality as quality_svc
            quality_svc.record_event(
                db, kind="stop", firm_id=goal.firm_id, user_id=user.id,
                goal_id=goal.id, project_id=goal.project_id,
                target_type="coordinator", target_id=session.id,
                detail={"surface": "coordinator", "session_id": session.id, **info},
            )
        except Exception:  # noqa: BLE001
            pass
        db.commit()
    # 用户停止协调者/父对话：级联停止该目标下所有 running/interrupted 子 Agent（停止后不发完成通知）
    stopped_subagents = subagent_svc.stop_goal_subagents(db, goal.id, reason="用户停止协调者")
    return {"ok": True, "active": active, "stopped_subagents": stopped_subagents, **info}


@router.get("/goals/{goal_id}/coordinator/stream")
def coordinator_stream_reconnect(goal_id: int, request: Request, session_id: int | None = None,
                                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """重新连接协调者回合：进程重启后回放数据库事件并接续；空闲时返回 idle。按会话。"""
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    session = coord_svc.get_session_or_404(db, goal, session_id)
    db.commit()
    return chat_runtime.reconnect_response(request.app.state, "coordinator", goal.id, session_id=session.id)


@router.post("/goals/{goal_id}/coordinator/messages/stream")
def coordinator_message_stream(goal_id: int, body: MessageBody, request: Request, session_id: int | None = None,
                               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """与目标协调者对话：SSE 逐段推送 text / reasoning / tool_call / tool_result / user_message /
    steered / stopped / done / error。生成在后台线程中执行（刷新/断开后继续），回合进行中再发送的
    消息会排队并在下一次模型请求前带上；``/messages/steer`` 则立即插队打断当前生成开新一轮。按会话。"""
    from app.services import agent as agent_svc
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
    session = coord_svc.get_session_or_404(db, goal, session_id)
    sid = session.id
    key = coord_svc.get_hub_key(goal.id, session)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    # 携带 question_id 回答提问：与默认会话当前待答不匹配 → 409（不写消息、不启动回合）
    coord_svc.validate_question_id_for_answer(goal, sid == default.id, body.question_id)
    question_id = (body.question_id or "").strip() or None
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if agent_svc.agent_roles_enabled(settings):
        # 流式响应开始前先校验配置，未配置时直接返回 409 JSON 而不是 SSE 错误
        cfg = agent_svc._cfg(db, user.id)
        missing = agent_svc.missing_config_detail(cfg, agent_svc.resolve_options(cfg, settings))
        if missing:
            raise HTTPException(status_code=409, detail=missing)
    # 先结束请求事务（释放 SQLite 读锁），后台线程的写入才不会被本请求阻塞
    db.commit()
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    db.commit()
    ctx = {
        "app_state": request.app.state, "user_id": user.id, "goal_id": goal.id, "session_id": sid,
        "settings": settings, "transport": transport,
    }
    active_rt = chat_runtime.hub.get(key)
    if active_rt is not None and not active_rt.is_closed():
        msg = GoalChatMessage(
            firm_id=goal.firm_id, goal_id=goal.id, user_id=user.id,
            role="user", content=text, status="queued", session_id=sid, attachments=attachments or None,
        )
        db.add(msg)
        db.commit()
        ok, _queued = active_rt.enqueue(text, msg.id, attachments=attachments or None, question_id=question_id)
        if ok:
            return chat_runtime.sse_response(active_rt)
    initial_params = lambda: chat_runtime.coordinator_initial_params(  # noqa: E731
        goal.id, text, sid, attachments=attachments or None, question_id=question_id,
    )
    rt, _action = chat_runtime.hub.submit_or_enqueue(
        key, chat_runtime.coordinator_turn, ctx, initial_params,
        enqueue_text=text, enqueue_question_id=question_id,
    )
    return chat_runtime.sse_response(rt)


class BypassThreadBody(BaseModel):
    anchor_message_id: int
    text: str = ""
    session_id: int | None = None
    attachments: list[int] | None = None


class BypassMessageBody(BaseModel):
    text: str = ""
    attachments: list[int] | None = None


@router.get("/goals/{goal_id}/coordinator/bypass-threads")
def coordinator_bypass_anchor_thread(goal_id: int, anchor_message_id: int, session_id: int | None = None,
                                     user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """查询某条主对话消息锚点下最新的旁路会话（含旁路自身消息）；没有则为 thread=null。"""
    from app.services import coordinator_bypass as bypass_svc

    return bypass_svc.get_anchor_thread(db, user, goal_id, anchor_message_id, session_id=session_id)


@router.post("/goals/{goal_id}/coordinator/bypass-threads")
def coordinator_bypass_thread_create(goal_id: int, body: BypassThreadBody, request: Request,
                                     user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """基于截至锚点消息的主对话快照创建旁路会话并流式回答首轮（SSE）。"""
    from app.services import agent as agent_svc
    from app.services import coordinator_bypass as bypass_svc

    goal = bypass_svc._owned_goal(db, user, goal_id)
    text = (body.text or "").strip()
    attachments = body.attachments or None
    if not text and not attachments:
        raise HTTPException(status_code=422, detail="消息不能为空")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if agent_svc.require_agent_client(db, goal.project.owner_id, settings, transport, role="coordinator") is None:
        raise HTTPException(status_code=409, detail="Agent 未启用")
    thread, msg = bypass_svc.create_thread(
        db, user, goal_id, body.anchor_message_id, text, attachments=attachments,
    )
    rt = bypass_svc.start_turn(
        request.app.state, user_id=user.id, goal_id=goal.id, thread=thread,
        message=msg, text=text, settings=settings, transport=transport,
        attachments=msg.attachments,
    )
    return chat_runtime.sse_response(rt)


@router.get("/goals/{goal_id}/coordinator/bypass-threads/{thread_id}")
def coordinator_bypass_thread_get(goal_id: int, thread_id: int,
                                  user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import coordinator_bypass as bypass_svc

    return bypass_svc.get_thread(db, user, goal_id, thread_id)


@router.post("/goals/{goal_id}/coordinator/bypass-threads/{thread_id}/messages/stream")
def coordinator_bypass_message_stream(goal_id: int, thread_id: int, body: BypassMessageBody, request: Request,
                                      user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """向旁路会话追问（多轮）：SSE 逐段推送 reasoning / text / done / stopped / error。"""
    from app.services import agent as agent_svc
    from app.services import coordinator_bypass as bypass_svc

    goal = bypass_svc._owned_goal(db, user, goal_id)
    text = (body.text or "").strip()
    attachments = body.attachments or None
    if not text and not attachments:
        raise HTTPException(status_code=422, detail="消息不能为空")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if agent_svc.require_agent_client(db, goal.project.owner_id, settings, transport, role="coordinator") is None:
        raise HTTPException(status_code=409, detail="Agent 未启用")
    rt = bypass_svc.submit_message(
        db, user, goal_id, thread_id, text,
        app_state=request.app.state, settings=settings, transport=transport,
        attachments=attachments,
    )
    return chat_runtime.sse_response(rt)


@router.post("/goals/{goal_id}/coordinator/bypass-threads/{thread_id}/stop")
def coordinator_bypass_thread_stop(goal_id: int, thread_id: int, body: StopBody | None = None,
                                   user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import coordinator_bypass as bypass_svc

    info = {"reason": (body.reason if body is not None and body.reason else "user")}
    return bypass_svc.stop_thread(db, user, goal_id, thread_id, info)


@router.delete("/goals/{goal_id}/coordinator/bypass-threads/{thread_id}")
def coordinator_bypass_thread_delete(goal_id: int, thread_id: int,
                                     user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import coordinator_bypass as bypass_svc

    return bypass_svc.delete_thread(db, user, goal_id, thread_id)


@router.post("/goals/{goal_id}/coordinator/messages/{message_id}/edit-resend")
def coordinator_message_edit_resend(
    goal_id: int, message_id: int, body: MessageBody, request: Request, session_id: int | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """编辑最后一条用户消息并重新生成：更新内容、删除其后的助手回复与旧请求日志，再启动新一轮。按会话。"""
    from app.services import agent as agent_svc
    from app.services import coordinator as coord_svc

    goal = goal_svc.get_owned_goal(db, user, goal_id)
    default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
    db.commit()
    session = coord_svc.get_session_or_404(db, goal, session_id)
    sid = session.id
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    msg = db.get(GoalChatMessage, message_id)
    if msg is None or msg.goal_id != goal.id:
        raise HTTPException(status_code=404, detail="消息不存在")
    null_ok = sid == default.id and msg.session_id is None
    if msg.session_id != sid and not null_ok:
        raise HTTPException(status_code=404, detail="消息不存在")
    if msg.role != "user":
        raise HTTPException(status_code=422, detail="仅支持编辑用户消息")
    active_rt = chat_runtime.hub.get(coord_svc.get_hub_key(goal.id, session))
    if active_rt is not None and not active_rt.is_closed():
        raise HTTPException(status_code=409, detail="正在生成中，无法编辑")
    scope_where = coord_svc.session_messages_where(goal.id, sid, default.id)
    later_user = db.scalar(
        select(GoalChatMessage.id).where(
            *scope_where, GoalChatMessage.role == "user",
            GoalChatMessage.id > msg.id,
        ).limit(1)
    )
    if later_user is not None:
        raise HTTPException(status_code=409, detail="仅支持编辑最后一条用户消息")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if agent_svc.agent_roles_enabled(settings):
        cfg = agent_svc._cfg(db, user.id)
        missing = agent_svc.missing_config_detail(cfg, agent_svc.resolve_options(cfg, settings))
        if missing:
            raise HTTPException(status_code=409, detail=missing)
    edit_attachments = _resolve_attachments(db, user, body.attachments) if body.attachments is not None else None
    msg.content = text
    msg.status = "running"
    if edit_attachments is not None:
        msg.attachments = edit_attachments or None
    effective_attachments = list(msg.attachments or []) or None
    if msg.session_id is None:
        msg.session_id = sid
    db.execute(
        delete(GoalChatMessage).where(
            *scope_where, GoalChatMessage.id > msg.id,
            GoalChatMessage.role != "user",
        )
    )
    turn_ids = list(db.scalars(
        select(ChatTurn.id).where(
            ChatTurn.kind == "coordinator", ChatTurn.target_id == goal.id,
            ChatTurn.user_message_id == msg.id,
        )
    ).all())
    log_filters = [LLMRequestLog.message_id == msg.id]
    if turn_ids:
        log_filters.append(LLMRequestLog.turn_id.in_(turn_ids))
    db.execute(
        delete(LLMRequestLog).where(
            LLMRequestLog.scope_type == "coordinator", LLMRequestLog.scope_id == goal.id,
            LLMRequestLog.kind == "chat", or_(*log_filters),
        )
    )
    key = coord_svc.get_hub_key(goal.id, session)
    try:
        from app.services import quality as quality_svc
        quality_svc.record_event(
            db, kind="edit_resend", firm_id=goal.firm_id, user_id=user.id,
            goal_id=goal.id, project_id=goal.project_id,
            target_type="coordinator_message", target_id=msg.id,
            detail={"surface": "coordinator", "session_id": sid},
        )
    except Exception:  # noqa: BLE001 质量信号失败不影响对话
        pass
    db.commit()
    ctx = {
        "app_state": request.app.state, "user_id": user.id, "goal_id": goal.id, "session_id": sid,
        "settings": settings, "transport": transport,
    }
    rt, _action = chat_runtime.hub.submit_or_enqueue(
        key, chat_runtime.coordinator_turn, ctx,
        lambda: {"text": text, "tokens": [], "edit_message_id": msg.id, "attachments": effective_attachments},
    )
    return chat_runtime.sse_response(rt)
