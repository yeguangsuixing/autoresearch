"""对话式项目草稿（/projects/chat-drafts/*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    AuditLog,
    ChatTurn,
    LLMRequestLog,
    User,
)
from app.services import chat_runtime, chat_turns, prompts
from app.services import projects as proj_svc

from ._common import _draft_response, _resolve_attachments, _stop_info
from ._models import MessageBody, RowsBody, StopBody, TestBody

router = APIRouter()


class DraftCreateBody(BaseModel):
    kind: str = "new"
    project_id: int | None = None


class StreamMessageBody(BaseModel):
    text: str | None = None
    answer: str | None = None
    question_id: str | None = None
    attachments: list[int] | None = None


class ConfirmBody(BaseModel):
    brief: str | None = None


def _get_draft(db: Session, user: User, draft_id: int):
    return proj_svc.get_draft_for_user(db, user, draft_id)


# ---------- projects & drafts ----------


@router.post("/projects/chat-drafts")
def create_draft(body: DraftCreateBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    d = proj_svc.create_draft(db, user, body.kind, body.project_id)
    db.commit()
    return _draft_response(db, user, d, request.app.state.settings)


@router.get("/projects/chat-drafts/{draft_id}")
def get_draft(draft_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    d = _get_draft(db, user, draft_id)
    return _draft_response(db, user, d, request.app.state.settings)


@router.get("/projects/chat-drafts/{draft_id}/export")
def draft_chat_export(
    draft_id: int, format: str = "markdown",
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """导出项目草稿对话为 Markdown（仅草稿所有者可导出）。"""
    from app.services import chat_export

    return chat_export.export_draft_chat(db, user, draft_id, export_format=format)


@router.get("/projects/chat-drafts/{draft_id}/llm-requests")
def draft_llm_requests(
    draft_id: int,
    message_id: int | None = None,
    latest: int = 0,
    kind: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """查询项目草稿对话（对话式项目草稿 / 配置对话）的 LLM 请求日志（提示词出处、请求体、响应、重试与耗时）。

    草稿消息保存在 ConversationDraft.messages JSON 列表中（没有数据库主键），
    message_id 即该列表中消息的 0 基下标（与 GET 草稿返回的 messages 数组下标一致）。
    仅草稿所有者可查询，他人草稿或越界下标返回 404。

    - kind 指定时（如 compaction）按类型返回该草稿全部日志；
    - message_id 指定时：用户消息（role=user，或用户对 ask_user 的回答 tool 消息）按其下标取
      message_id 等于该下标的日志；助手 / 其他消息按它之前最近一条用户输入所属轮次
      （ChatTurn.user_message_id == 前一条用户输入下标的最新草稿轮次）取日志；
    - 否则返回最新一轮草稿对话（latest / 默认）的请求日志。
    """
    from app.services import llm_trace

    d = _get_draft(db, user, draft_id)
    hub_active = chat_runtime.hub.is_active(("draft", d.id))
    if kind:
        requests = llm_trace.list_requests(db, scope_type="draft", scope_id=d.id, kind=kind)
        active = hub_active or any(r.get("status") == "running" for r in requests)
        return {"requests": requests, "turn_id": None, "message_id": None, "active": active}
    msgs = d.messages if isinstance(d.messages, list) else []
    if message_id is not None:
        if message_id < 0 or message_id >= len(msgs) or not isinstance(msgs[message_id], dict):
            raise HTTPException(status_code=404, detail="消息不存在")
        msg = msgs[message_id]
        requests: list[dict] = []
        turn_id = None
        if llm_trace.draft_is_user_input(msg):
            requests = llm_trace.list_requests(
                db, scope_type="draft", scope_id=d.id, kind="chat", message_id=message_id,
            )
            turn_id = next((r.get("turn_id") for r in requests if r.get("turn_id") is not None), None)
            if turn_id is None:
                turn = db.scalar(
                    select(ChatTurn).where(
                        ChatTurn.kind == "draft", ChatTurn.target_id == d.id,
                        ChatTurn.user_message_id == message_id,
                    ).order_by(ChatTurn.id.desc()).limit(1)
                )
                if turn is not None:
                    turn_id = turn.id
                    requests = llm_trace.list_requests(
                        db, scope_type="draft", scope_id=d.id, kind="chat", turn_id=turn.id,
                    )
        else:
            prev_idx = llm_trace.draft_last_user_input_index(msgs, before=message_id)
            if prev_idx is not None:
                turn = db.scalar(
                    select(ChatTurn).where(
                        ChatTurn.kind == "draft", ChatTurn.target_id == d.id,
                        ChatTurn.user_message_id == prev_idx,
                    ).order_by(ChatTurn.id.desc()).limit(1)
                )
                if turn is not None:
                    turn_id = turn.id
                    requests = llm_trace.list_requests(
                        db, scope_type="draft", scope_id=d.id, kind="chat", turn_id=turn.id,
                    )
                else:
                    requests = llm_trace.list_requests(
                        db, scope_type="draft", scope_id=d.id, kind="chat", message_id=prev_idx,
                    )
                    turn_id = next((r.get("turn_id") for r in requests if r.get("turn_id") is not None), None)
        active = hub_active or any(r.get("status") == "running" for r in requests)
        return {"requests": requests, "turn_id": turn_id, "message_id": message_id, "active": active}
    data = llm_trace.latest_turn_requests(db, scope_type="draft", scope_id=d.id, kind="chat")
    requests = data.get("requests") or []
    active = hub_active or any(r.get("status") == "running" for r in requests)
    return {
        "requests": requests, "turn_id": data.get("turn_id"),
        "message_id": data.get("message_id"), "active": active,
    }


@router.post("/projects/chat-drafts/{draft_id}/contract/validate")
def validate_draft_contract(draft_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """按草稿绑定的训练 / 测试环境校验训练契约，结果落库到 draft.contract 并返回逐项结果。"""
    from app.services import agent as agent_svc

    d = _get_draft(db, user, draft_id)
    if d.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    _ok, _summary, payload = agent_svc.validate_draft_contract(db, d, request.app.state.settings)
    d.contract = payload
    db.add(AuditLog(
        firm_id=user.firm_id, user_id=user.id, action="draft.contract.validate",
        detail={"draft_id": d.id, "ok": payload.get("ok"), "env_id": d.env_id, "test_env_id": d.test_env_id},
    ))
    db.commit()
    return payload


@router.post("/projects/chat-drafts/{draft_id}/compact")
def compact_draft(draft_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """手动压缩较早的对话消息：把 summary_upto 之前的消息折叠进 context_summary，原文仍保留在 draft.messages。"""
    from app.providers.llm import LLMError
    from app.services import agent as agent_svc

    d = _get_draft(db, user, draft_id)
    if d.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    if chat_runtime.hub.is_active(("draft", d.id)):
        raise HTTPException(status_code=409, detail="正在生成中，请稍后压缩")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    client = agent_svc.get_agent_client(db, user.id, settings, transport, timeout=20.0, max_retries=0, role="compaction")
    if not client:
        raise HTTPException(status_code=409, detail="未配置可用的模型，无法压缩对话上下文")
    _llm, _cfg, opts = client
    keep = max(2, int(opts["compact_keep_messages"]))
    from app.services import llm_trace

    log_session_factory = llm_trace.session_factory_for(db)

    def _compact_observer(compaction_llm, prompt, folded_lines, prev_summary, pending_lines):
        segs = llm_trace.build_draft_compaction_segments(
            prompt=prompt, system_text=agent_svc.COMPACT_SYSTEM, prev_summary=prev_summary,
            pending_lines=pending_lines, folded_lines=folded_lines, draft_kind=str(d.kind or ""),
        )
        c_base = str(getattr(compaction_llm, "base_url", "") or getattr(_cfg, "base_url", "") or "")
        rec = llm_trace.RequestRecorder(
            log_session_factory, None, firm_id=d.firm_id, scope_type=llm_trace.DRAFT_SCOPE,
            scope_id=d.id, kind="compaction", message_id=None, turn_id=None, round_no=1,
            prompt_segments=segs, user_id=user.id,
            model=str(getattr(compaction_llm, "model", "") or getattr(_cfg, "model", "") or ""),
            provider=agent_svc.provider_name(c_base), base_url=c_base,
        )
        return rec.observer

    try:
        summary = agent_svc._compact_draft_history(
            db, user, d, settings, transport,
            keep_recent=keep,
            client=client,
            max_summary_tokens=min(700, max(200, int(opts["max_output_tokens"]) // 2)),
            observer_factory=_compact_observer,
        )
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=f"对话压缩失败：{exc.message}") from exc
    if summary is None:
        raise HTTPException(status_code=409, detail=f"没有可压缩的较早消息（至少保留最近 {keep} 条）")
    db.add(AuditLog(
        firm_id=user.firm_id, user_id=user.id, action="draft.compact",
        detail={"draft_id": d.id, "summary_upto": int(d.summary_upto or 0)},
    ))
    db.commit()
    res = _draft_response(db, user, d, settings)
    res["compacted"] = True
    return res


@router.post("/projects/chat-drafts/{draft_id}/messages")
def draft_message(draft_id: int, body: MessageBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    d = _get_draft(db, user, draft_id)
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    res = proj_svc.send_message(
        db, user, d.id, body.text,
        settings=request.app.state.settings, transport=getattr(request.app.state, "llm_transport", None),
        attachments=attachments,
    )
    db.commit()
    return res


@router.post("/projects/chat-drafts/{draft_id}/messages/stream")
def draft_message_stream(draft_id: int, body: StreamMessageBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """流式对话：SSE 逐段推送 text / tool_call / tool_result / compaction / user_message / question / done / error。
    生成在后台线程中执行，与 HTTP 连接解耦（刷新/断开后继续并落库）；回合进行中再发送文本消息会排队，
    在下一次模型请求前作为用户消息带上。"""
    from app.services import agent as agent_svc

    d = _get_draft(db, user, draft_id)
    if d.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    text = (body.text or "").strip()
    answer = body.answer
    question_id = body.question_id
    initial_pending = d.kind == "modify" and proj_svc.contract_fix_pending(d)
    if answer is None and not text and not (initial_pending and body.text is None):
        # 契约修复 / 初始指令草稿：预置的用户指令已写入 draft.messages，后台首轮对话自动消费，允许空正文触发
        raise HTTPException(status_code=422, detail="消息不能为空")
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    if attachments and answer is not None:
        raise HTTPException(status_code=422, detail="回答提问时不能附带附件")
    key = ("draft", d.id)
    existing = chat_runtime.hub.get(key)
    if existing is not None and not existing.is_closed():
        if text:
            try:
                # 先在草稿消息里登记「排队中」占位（刷新后可见，可撤回），再放入内存队列
                msgs = list(d.messages or [])
                placeholder: dict = {"role": "user", "content": text, "status": "queued"}
                if attachments:
                    placeholder["attachments"] = attachments
                msgs.append(placeholder)
                d.messages = msgs
                db.commit()
            except Exception:  # noqa: BLE001 占位登记失败不阻断排队，内存队列仍生效
                db.rollback()
            chat_turns.queue_message(
                request.app.state.session_factory, "draft", d.id, text, attachments=attachments or None,
            )
            ok, _queued = existing.enqueue(text, attachments=attachments or None)
            if ok:
                return chat_runtime.sse_response(existing)
        else:
            raise HTTPException(status_code=409, detail="正在生成中，请稍候再回答")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if agent_svc.agent_roles_enabled(settings):
        # 流式响应开始前先校验配置，未配置时直接返回 409 JSON 而不是 SSE 错误
        cfg = agent_svc._cfg(db, user.id)
        missing = agent_svc.missing_config_detail(cfg, agent_svc.resolve_options(cfg, settings))
        if missing:
            raise HTTPException(status_code=409, detail=missing)
    ctx = {
        "app_state": request.app.state, "user_id": user.id, "draft_id": d.id,
        "settings": settings, "transport": transport,
    }
    rt, action = chat_runtime.hub.submit_or_enqueue(
        key, chat_runtime.draft_turn, ctx,
        lambda: {"text": text, "answer": answer, "question_id": question_id,
                 "attachments": attachments or None},
        enqueue_text=text if text else None,
    )
    if action == "busy":
        raise HTTPException(status_code=409, detail="正在生成中，请稍候再回答")
    return chat_runtime.sse_response(rt)


@router.post("/projects/chat-drafts/{draft_id}/stop")
def draft_stop(
    draft_id: int, request: Request, body: StopBody | None = None,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """停止进行中的草稿对话回合（幂等：无进行中回合返回 200 + active=false）。

    与协调者 stop 同构：记录停止原因并写审计；回合收尾时落 ``ChatTurn.status=stopped``、
    SSE 发 ``stopped`` 事件。停止时队列里尚未取用的消息被保留（不自动继续，用户可撤回或重新发送）。
    """
    d = _get_draft(db, user, draft_id)
    db.commit()
    info = _stop_info(body)
    active = chat_runtime.hub.request_stop(("draft", d.id), info)
    if active:
        db.add(AuditLog(
            firm_id=user.firm_id, user_id=user.id, action="draft.chat.stop",
            detail={"draft_id": d.id, **info},
        ))
        try:
            from app.services import quality as quality_svc
            quality_svc.record_event(
                db, kind="stop", firm_id=user.firm_id, user_id=user.id,
                target_type="draft", target_id=d.id,
                detail={"surface": "draft", **info},
            )
        except Exception:  # noqa: BLE001
            pass
        db.commit()
    return {"ok": True, "active": bool(active), "stopping": bool(active), **info}


@router.delete("/projects/chat-drafts/{draft_id}/messages/{message_id}/queue")
def draft_message_queue_cancel(
    draft_id: int, message_id: int, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """撤回尚在内存队列里的草稿排队消息。message_id 为草稿消息下标（0 基）。

    仅当该消息仍在队列中（未被 drain 进当前 LLM 请求）时可撤回：从队列与 draft.messages 移除并返回
    ``{"cancelled": true}``；已被消费返回 409，消息不存在返回 404。
    """
    d = _get_draft(db, user, draft_id)
    rt = chat_runtime.hub.get(("draft", d.id))
    msgs = d.messages if isinstance(d.messages, list) else []
    if message_id < 0 or message_id >= len(msgs) or not isinstance(msgs[message_id], dict):
        raise HTTPException(status_code=404, detail="消息不存在")
    msg = msgs[message_id]
    if str(msg.get("role") or "") != "user":
        raise HTTPException(status_code=422, detail="仅支持撤回用户消息")
    text = str(msg.get("content") or "")
    if rt is None or rt.is_closed():
        raise HTTPException(status_code=409, detail="消息已进入本轮请求，无法撤回")
    if not rt.cancel_queued(text=text):
        # 再确认一次该消息是否仍在内存队列里（已 drain 进当前请求 / 已发送）
        if any(str(e.get("text") or "").strip() == text.strip() for e in rt.pending_entries_snapshot()):
            raise HTTPException(status_code=409, detail="消息已进入本轮请求，无法撤回")
        raise HTTPException(status_code=409, detail="消息已进入本轮请求，无法撤回")
    # 落库状态置为 cancelled（保留记录便于前端回显「已撤回」），并从 draft.messages 移除未发送占位
    msgs = list(msgs)
    msgs.pop(message_id)
    d.messages = msgs
    chat_turns.cancel_queued_event(request.app.state.session_factory, "draft", d.id, text)
    db.commit()
    return {"ok": True, "cancelled": True, "id": message_id, "status": "cancelled"}


@router.post("/projects/chat-drafts/{draft_id}/messages/{message_id}/edit-resend")
def draft_message_edit_resend(
    draft_id: int, message_id: int, body: MessageBody, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """编辑最后一条用户消息并重新生成：更新内容、删除其后的消息与旧请求日志，再启动新一轮草稿回合。

    message_id 为 draft.messages 的 0 基下标；仅 role=user 且之后没有更新用户消息时可编辑。
    新轮次复用该消息（不重复插入用户消息），返回与 messages/stream 相同格式的 SSE。
    """
    from app.services import agent as agent_svc

    d = _get_draft(db, user, draft_id)
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    if d.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    msgs = list(d.messages or [])
    if message_id < 0 or message_id >= len(msgs) or not isinstance(msgs[message_id], dict):
        raise HTTPException(status_code=404, detail="消息不存在")
    msg = msgs[message_id]
    if str(msg.get("role") or "") != "user":
        raise HTTPException(status_code=422, detail="仅支持编辑用户消息")
    active_rt = chat_runtime.hub.get(("draft", d.id))
    if active_rt is not None and not active_rt.is_closed():
        raise HTTPException(status_code=409, detail="正在生成中，无法编辑")
    # 契约修复 / 初始指令预置的用户消息（尚未被 Agent 消费）：允许由草稿加载自动触发，即使其后已有历史消息
    is_initial_pending = proj_svc.contract_fix_pending(d) and int(d.contract_fix_upto) == message_id
    if not is_initial_pending and any(isinstance(m, dict) and m.get("role") == "user" for m in msgs[message_id + 1:]):
        raise HTTPException(status_code=409, detail="仅支持编辑最后一条用户消息")
    settings = request.app.state.settings
    transport = getattr(request.app.state, "llm_transport", None)
    if agent_svc.agent_roles_enabled(settings):
        cfg = agent_svc._cfg(db, user.id)
        missing = agent_svc.missing_config_detail(cfg, agent_svc.resolve_options(cfg, settings))
        if missing:
            raise HTTPException(status_code=409, detail=missing)
    edit_attachments = _resolve_attachments(db, user, body.attachments) if body.attachments is not None else None
    edited = dict(msg)
    edited["content"] = text
    edited.pop("status", None)
    if edit_attachments is not None:
        if edit_attachments:
            edited["attachments"] = edit_attachments
        else:
            edited.pop("attachments", None)
    # 更新该用户消息内容，删除其后的助手回复 / 工具调用与结果，并清掉基于旧回复的待回答问题
    d.messages = [dict(m) if isinstance(m, dict) else m for m in msgs[:message_id]] + [edited]
    d.pending_question = None
    turn_ids = list(db.scalars(
        select(ChatTurn.id).where(
            ChatTurn.kind == "draft", ChatTurn.target_id == d.id,
            ChatTurn.user_message_id == message_id,
        )
    ).all())
    log_filters = [LLMRequestLog.message_id == message_id]
    if turn_ids:
        log_filters.append(LLMRequestLog.turn_id.in_(turn_ids))
    db.execute(
        delete(LLMRequestLog).where(
            LLMRequestLog.scope_type == "draft", LLMRequestLog.scope_id == d.id,
            or_(*log_filters),
        )
    )
    try:
        from app.services import quality as quality_svc
        quality_svc.record_event(
            db, kind="edit_resend", firm_id=d.firm_id, user_id=user.id,
            project_id=d.project_id, target_type="draft_message", target_id=message_id,
            detail={"surface": "draft"},
        )
    except Exception:  # noqa: BLE001 质量信号失败不影响对话
        pass
    db.commit()
    ctx = {
        "app_state": request.app.state, "user_id": user.id, "draft_id": d.id,
        "settings": settings, "transport": transport,
    }
    rt, action = chat_runtime.hub.submit_or_enqueue(
        ("draft", d.id), chat_runtime.draft_turn, ctx,
        lambda: {
            "text": text, "answer": None, "question_id": None, "edit_message_id": message_id,
            "edit_attachments": edit_attachments,
        },
    )
    if action == "busy":
        raise HTTPException(status_code=409, detail="正在生成中，请稍候再回答")
    return chat_runtime.sse_response(rt)


@router.post("/projects/chat-drafts/{draft_id}/messages/queue")
def draft_message_queue(draft_id: int, body: MessageBody, request: Request,
                        user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """回合进行中排队一条用户消息；没有进行中的回合时不排队并返回 active=false（前端回退到普通流式请求）。"""
    d = _get_draft(db, user, draft_id)
    if d.status != "draft":
        raise HTTPException(status_code=409, detail="草稿已确认或关闭")
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="消息不能为空")
    attachments = _resolve_attachments(db, user, body.attachments) if body.attachments else None
    rt = chat_runtime.hub.get(("draft", d.id))
    if rt is None or rt.is_closed():
        return {"ok": True, "active": False, "queued": 0}
    # 先在草稿消息里登记「排队中」占位（刷新后可见，可撤回），再放入内存队列
    msgs = list(d.messages or [])
    placeholder: dict = {"role": "user", "content": text, "status": "queued"}
    if attachments:
        placeholder["attachments"] = attachments
    msgs.append(placeholder)
    d.messages = msgs
    db.commit()
    index = len(msgs) - 1
    chat_turns.queue_message(
        request.app.state.session_factory, "draft", d.id, text, attachments=attachments or None,
    )
    active, queued = rt.enqueue(text, attachments=attachments or None)
    if not active:
        # 回合刚好结束：撤掉未发送占位；排队事件保留为中断轮次的可恢复排队消息
        msgs = list(d.messages or [])
        if index < len(msgs) and isinstance(msgs[index], dict) and msgs[index].get("status") == "queued":
            msgs.pop(index)
            d.messages = msgs
            db.commit()
    return {"ok": True, "active": active, "queued": queued}


@router.get("/projects/chat-drafts/{draft_id}/stream")
def draft_stream_reconnect(draft_id: int, request: Request, user: User = Depends(get_current_user),
                           db: Session = Depends(get_db)):
    """重新连接后台回合：进程重启后回放数据库事件并接续；空闲时返回单个 idle 事件。"""
    d = _get_draft(db, user, draft_id)
    return chat_runtime.reconnect_response(request.app.state, "draft", d.id)


@router.delete("/projects/chat-drafts/{draft_id}")
def delete_draft(draft_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    res = proj_svc.delete_draft(db, user, draft_id)
    db.commit()
    return res


@router.put("/projects/chat-drafts/{draft_id}/rows")
def draft_rows(draft_id: int, body: RowsBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    res = proj_svc.update_draft_rows(db, user, draft_id, body.rows)
    db.commit()
    return res


@router.post("/projects/chat-drafts/{draft_id}/tests")
def draft_tests(draft_id: int, body: TestBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    res = proj_svc.add_draft_test(db, user, draft_id, body.name, body.path, body.description, body.kind)
    db.commit()
    return res


@router.post("/projects/chat-drafts/{draft_id}/confirm")
def draft_confirm(
    draft_id: int, body: ConfirmBody, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    d = _get_draft(db, user, draft_id)
    if d.status == "confirmed":
        return {"status": "confirmed", "draft_id": draft_id, "confirm_project_id": d.project_id}
    if not all(d.values):
        raise HTTPException(status_code=422, detail="项目档案尚未补齐")
    ctx = {"档案": d.values, "目录": d.rows, "测试": d.tests, "消息": "确认创建/修改项目"}
    brief = body.brief or prompts.build_prompt(db, user.id, 1 if d.kind == "modify" else 0, ctx)
    return proj_svc.start_confirm_draft(
        request.app.state, user, draft_id, brief=brief, settings=request.app.state.settings,
    )
