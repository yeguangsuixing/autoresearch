"""协调者旁路提问：锚定主对话某条消息，基于截至该条的对话快照开独立多轮对话。

隔离约束：
- 仅读取 GoalChatMessage 生成创建时的前缀快照，不修改主对话任何消息；
- 不写 GoalChatMessage / GoalChatTurn / AgentRun / CoordinatorNotice，不推送主 SSE 事件流；
- 旁路会话自己的消息保存在 coordinator_bypass_threads / coordinator_bypass_messages；
- 不调用平台工具，无平台副作用；不参与主对话压缩、导出、续跑与上下文统计。
"""

from __future__ import annotations

import logging
import threading

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.db.base import local_str, utcnow
from app.models import (
    CoordinatorBypassMessage,
    CoordinatorBypassThread,
    GoalChatMessage,
    User,
)
from app.providers.llm import LLMError
from app.services import agent as agent_svc
from app.services import agent_loop_guard, chat_runtime, context, prompts, uploads
from app.services import goals as goal_svc

log = logging.getLogger(__name__)

BYPASS_RULE = """【旁路提问模式】
当前不是目标主对话，而是用户从主对话某条消息处发起的“旁路提问”。你只能看到截至锚点消息（含）的主对话历史，以及这个旁路提问自己的历史。
- 只依据提供的历史回答；不要假设锚点之后发生过任何事，也不要编造历史中没有的进展、数据或结论。
- 这是独立的一次旁路会话：不调用任何工具，不修改平台状态，不推进主任务，不延续主对话里的待办或提问。
- 如果提供的历史不足以回答，直接说明缺少哪些信息；回答尽量简洁、明确。"""

NOTICE_MARKER = "【以上是截至锚点消息的主对话历史快照；以下是旁路提问自身的对话，与主对话互不影响。】"
EMPTY_MARKER = "【锚点之前没有可用的主对话消息；以下是用户的旁路提问。】"
MAX_MESSAGE_CHARS = 20000
MAX_CONTEXT_MESSAGE_CHARS = 60000

_submit_lock = threading.Lock()


def _hub_key(thread_id: int) -> tuple[str, int]:
    return ("coordinator_bypass", int(thread_id))


def _text_preview(text: str, limit: int = 200) -> str:
    clean = " ".join(str(text or "").split())
    return clean if len(clean) <= limit else clean[:limit] + "…"


def _message_dto(m: CoordinatorBypassMessage) -> dict:
    dto = {
        "id": m.id,
        "role": m.role,
        "content": m.content or "",
        "reasoning": m.reasoning or "",
        "segments": [dict(s) for s in (m.segments or []) if isinstance(s, dict)],
        "status": m.status or "",
        "pending": (m.status or "") in ("queued", "running"),
        "error": m.error or "",
        "context_tokens": m.context_tokens,
        "context_truncated": bool(m.context_truncated),
        "created_at": local_str(m.created_at) or "",
        "finished_at": local_str(m.finished_at) or "",
    }
    atts = uploads.normalize_descriptors(getattr(m, "attachments", None))
    if atts:
        dto["attachments"] = atts
    ctx = getattr(m, "context", None)
    dto["context"] = dict(ctx) if isinstance(ctx, dict) and ctx else None
    return dto


def _thread_dto(db: Session, t: CoordinatorBypassThread, *, count: int | None = None) -> dict:
    if count is None:
        count = int(db.scalar(
            select(func.count()).select_from(CoordinatorBypassMessage).where(
                CoordinatorBypassMessage.thread_id == t.id
            )
        ) or 0)
    # 最近一轮的上下文占用：优先新字段 context（含 limit），旧数据回退 context_tokens/context_truncated
    latest_ctx = db.scalar(
        select(CoordinatorBypassMessage)
        .where(
            CoordinatorBypassMessage.thread_id == t.id,
            CoordinatorBypassMessage.role == "assistant",
            CoordinatorBypassMessage.context.isnot(None),
        )
        .order_by(CoordinatorBypassMessage.id.desc()).limit(1)
    )
    context_usage = None
    if latest_ctx is not None and isinstance(latest_ctx.context, dict) and latest_ctx.context:
        context_usage = dict(latest_ctx.context)
    else:
        legacy = db.scalar(
            select(CoordinatorBypassMessage)
            .where(
                CoordinatorBypassMessage.thread_id == t.id,
                CoordinatorBypassMessage.role == "assistant",
                CoordinatorBypassMessage.context_tokens.isnot(None),
            )
            .order_by(CoordinatorBypassMessage.id.desc()).limit(1)
        )
        if legacy is not None:
            context_usage = {
                "tokens": int(legacy.context_tokens or 0),
                "context_tokens": int(legacy.context_tokens or 0),
                "truncated": bool(legacy.context_truncated),
            }
    anchor = db.get(GoalChatMessage, t.anchor_message_id)
    anchor_message = {
        "id": int(t.anchor_message_id),
        "role": (anchor.role if anchor is not None else (t.anchor_role or "")),
        "content": ((anchor.content or "") if anchor is not None else (t.anchor_preview or "")),
        "created_at": local_str(anchor.created_at if anchor is not None else t.anchor_created_at) or "",
    }
    return {
        "id": t.id,
        "goal_id": t.goal_id,
        "session_id": t.session_id,
        "anchor_message_id": t.anchor_message_id,
        "anchor_message": anchor_message,
        "anchor_preview": t.anchor_preview or "",
        "anchor_role": t.anchor_role or "",
        "anchor_created_at": local_str(t.anchor_created_at) or "",
        "context_message_count": int(t.context_message_count or 0),
        "context_messages": int(t.context_message_count or 0),
        "context_usage": context_usage,
        "message_count": count,
        "generating": chat_runtime.hub.is_active(_hub_key(t.id)),
        "created_at": local_str(t.created_at) or "",
        "updated_at": local_str(t.updated_at) or "",
    }


def _owned_goal(db: Session, user: User, goal_id: int):
    goal = goal_svc.get_owned_goal(db, user, goal_id)
    if goal.project.owner_id != user.id:
        raise HTTPException(status_code=403, detail="仅项目创建者可以使用协调者旁路提问")
    return goal


def _get_thread(db: Session, user: User, goal_id: int, thread_id: int):
    goal = _owned_goal(db, user, goal_id)
    thread = db.get(CoordinatorBypassThread, int(thread_id))
    if thread is None or thread.goal_id != goal.id or thread.user_id != user.id:
        raise HTTPException(status_code=404, detail="旁路提问会话不存在")
    return goal, thread


def _snapshot_item(r: GoalChatMessage) -> dict:
    content = r.content or ""
    if r.role == "developer":
        content = "开发者反馈：" + content
    atts = getattr(r, "attachments", None) or []
    names = [
        str(a.get("filename") or a.get("name") or "附件")
        for a in atts
        if isinstance(a, dict)
    ]
    if names:
        content += "\n[附件：" + "、".join(names) + "]"
    role = "assistant" if r.role == "assistant" else "user"
    return {
        "id": r.id,
        "role": role,
        "content": content,
        "created_at": local_str(r.created_at) or "",
    }


def _reconcile_stale(db: Session, thread: CoordinatorBypassThread) -> bool:
    """服务重启后无活动回合却残留 queued/running 的旁路消息：标记为已中断。"""
    if chat_runtime.hub.is_active(_hub_key(thread.id)):
        return False
    rows = db.scalars(
        select(CoordinatorBypassMessage).where(
            CoordinatorBypassMessage.thread_id == thread.id,
            CoordinatorBypassMessage.status.in_(("queued", "running")),
        )
    ).all()
    if not rows:
        return False
    now = utcnow()
    for r in rows:
        r.status = "stopped"
        r.error = "生成已中断"
        if r.role == "assistant":
            r.finished_at = now
    db.commit()
    return True


def _thread_messages(db: Session, thread: CoordinatorBypassThread) -> list[dict]:
    rows = db.scalars(
        select(CoordinatorBypassMessage).where(
            CoordinatorBypassMessage.thread_id == thread.id
        ).order_by(CoordinatorBypassMessage.id.asc())
    ).all()
    return [_message_dto(r) for r in rows]


def _resolve_bypass_attachments(db: Session, user: User, attachments) -> list[dict]:
    """把请求里的 attachments（上传文件 id 列表）解析为持久化描述；与主对话同一套校验（未知/越权 404）。"""
    if attachments is None:
        return []
    if not isinstance(attachments, (list, tuple)):
        raise HTTPException(status_code=422, detail="attachments 必须是附件 id 数组")
    if not attachments:
        return []
    return uploads.resolve_attachment_descriptors(db, user, list(attachments))


def create_thread(db: Session, user: User, goal_id: int, anchor_message_id: int, text: str,
                  attachments=None) -> tuple[CoordinatorBypassThread, CoordinatorBypassMessage]:
    """创建旁路会话并固化锚点前缀快照；首条用户消息以 running 状态落库。"""
    from app.services import coordinator as coord_svc

    goal = _owned_goal(db, user, goal_id)
    text = str(text or "").strip()
    atts = _resolve_bypass_attachments(db, user, attachments)
    if not text and not atts:
        raise HTTPException(status_code=422, detail="消息不能为空")
    if len(text) > MAX_MESSAGE_CHARS:
        raise HTTPException(status_code=422, detail="消息过长")
    anchor = db.get(GoalChatMessage, int(anchor_message_id))
    if anchor is None or anchor.goal_id != goal.id:
        raise HTTPException(status_code=404, detail="锚点消息不存在")
    if anchor.role not in ("user", "assistant", "developer"):
        raise HTTPException(status_code=422, detail="只能以用户或协调者消息作为锚点")
    if (anchor.status or "") in ("queued", "running"):
        raise HTTPException(status_code=409, detail="该消息尚未完成，暂不能作为锚点")
    default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
    sid = int(anchor.session_id) if anchor.session_id is not None else int(default.id)
    session = coord_svc.get_session_or_404(db, goal, sid)
    rows = db.scalars(
        select(GoalChatMessage).where(
            *coord_svc._session_messages_where(goal.id, session.id, default.id),
            GoalChatMessage.id <= anchor.id,
            GoalChatMessage.role.in_(("user", "assistant", "developer")),
            GoalChatMessage.status.notin_(("queued", "running", "cancelled")),
        ).order_by(GoalChatMessage.id.asc())
    ).all()
    snapshot = [_snapshot_item(r) for r in rows if (r.content or "").strip()]
    if not any(int(item["id"]) == anchor.id for item in snapshot):
        snapshot.append(_snapshot_item(anchor))
    thread = CoordinatorBypassThread(
        firm_id=goal.firm_id,
        goal_id=goal.id,
        session_id=session.id,
        anchor_message_id=anchor.id,
        user_id=user.id,
        prefix_snapshot=snapshot,
        anchor_preview=_text_preview(anchor.content or ""),
        anchor_role=anchor.role,
        anchor_created_at=anchor.created_at,
        context_message_count=len(snapshot),
    )
    db.add(thread)
    db.flush()
    msg = CoordinatorBypassMessage(
        thread_id=thread.id, role="user", content=text, status="running",
        attachments=atts or None,
    )
    db.add(msg)
    db.commit()
    db.refresh(thread)
    db.refresh(msg)
    return thread, msg


def get_anchor_thread(db: Session, user: User, goal_id: int, anchor_message_id: int,
                      session_id: int | None = None) -> dict:
    """查询某条锚点消息最新的旁路会话（没有则 thread=None）。"""
    from app.services import coordinator as coord_svc

    goal = _owned_goal(db, user, goal_id)
    anchor = db.get(GoalChatMessage, int(anchor_message_id))
    if anchor is None or anchor.goal_id != goal.id:
        raise HTTPException(status_code=404, detail="锚点消息不存在")
    default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
    sid = int(anchor.session_id) if anchor.session_id is not None else int(default.id)
    if session_id is not None and int(session_id) != sid:
        raise HTTPException(status_code=404, detail="锚点消息不属于该会话")
    session = coord_svc.get_session_or_404(db, goal, sid)
    thread = db.scalar(
        select(CoordinatorBypassThread).where(
            CoordinatorBypassThread.goal_id == goal.id,
            CoordinatorBypassThread.session_id == session.id,
            CoordinatorBypassThread.anchor_message_id == anchor.id,
            CoordinatorBypassThread.user_id == user.id,
        ).order_by(CoordinatorBypassThread.id.desc())
    )
    if thread is None:
        return {
            "thread": None,
            "messages": [],
            "session_id": session.id,
            "anchor_message": {
                "id": anchor.id, "role": anchor.role or "", "content": anchor.content or "",
                "created_at": local_str(anchor.created_at) or "",
            },
        }
    _reconcile_stale(db, thread)
    return {"thread": _thread_dto(db, thread), "messages": _thread_messages(db, thread), "session_id": session.id}


def get_thread(db: Session, user: User, goal_id: int, thread_id: int) -> dict:
    _goal, thread = _get_thread(db, user, goal_id, thread_id)
    _reconcile_stale(db, thread)
    return {"thread": _thread_dto(db, thread), "messages": _thread_messages(db, thread)}


def start_turn(app_state, *, user_id: int, goal_id: int, thread: CoordinatorBypassThread,
               message: CoordinatorBypassMessage, text: str, settings, transport=None,
               attachments=None):
    """为已落库的 user 消息启动后台旁路生成；同一旁路会话同时只允许一个回合。"""
    key = _hub_key(thread.id)
    ctx = {
        "app_state": app_state,
        "user_id": user_id,
        "goal_id": goal_id,
        "thread_id": thread.id,
        "settings": settings,
        "transport": transport,
    }
    with _submit_lock:
        rt = chat_runtime.hub.get(key)
        if rt is not None and not rt.is_closed():
            raise HTTPException(status_code=409, detail="旁路提问正在生成中，请等待本轮结束")
        atts = attachments if attachments is not None else getattr(message, "attachments", None)
        initial = lambda: {"text": text, "message_id": message.id, "attachments": atts or None}  # noqa: E731
        rt, action = chat_runtime.hub.submit_or_enqueue(key, bypass_turn, ctx, initial)
        if action != "created":
            raise HTTPException(status_code=409, detail="旁路提问正在生成中，请等待本轮结束")
    return rt


def submit_message(db: Session, user: User, goal_id: int, thread_id: int, text: str,
                   *, app_state, settings, transport=None, attachments=None):
    """向已有旁路会话追加一轮用户消息并启动生成，返回 TurnRuntime。"""
    _goal, thread = _get_thread(db, user, goal_id, thread_id)
    text = str(text or "").strip()
    atts = _resolve_bypass_attachments(db, user, attachments)
    if not text and not atts:
        raise HTTPException(status_code=422, detail="消息不能为空")
    if len(text) > MAX_MESSAGE_CHARS:
        raise HTTPException(status_code=422, detail="消息过长")
    _reconcile_stale(db, thread)
    key = _hub_key(thread.id)
    with _submit_lock:
        rt = chat_runtime.hub.get(key)
        if rt is not None and not rt.is_closed():
            raise HTTPException(status_code=409, detail="旁路提问正在生成中，请等待本轮结束")
        msg = CoordinatorBypassMessage(
            thread_id=thread.id, role="user", content=text, status="running",
            attachments=atts or None,
        )
        db.add(msg)
        thread.updated_at = utcnow()
        db.commit()
        db.refresh(msg)
        msg_id = msg.id
    try:
        return start_turn(
            app_state, user_id=user.id, goal_id=goal_id, thread=thread,
            message=msg, text=text, settings=settings, transport=transport, attachments=atts,
        )
    except HTTPException:
        with app_state.session_factory() as db2:
            row = db2.get(CoordinatorBypassMessage, msg_id)
            if row is not None and row.status == "running":
                row.status = "cancelled"
                row.error = "并发提交已取消"
                db2.commit()
        raise


def stop_thread(db: Session, user: User, goal_id: int, thread_id: int, info: dict | None = None) -> dict:
    _goal, thread = _get_thread(db, user, goal_id, thread_id)
    active = chat_runtime.hub.request_stop(_hub_key(thread.id), info or {"reason": "user"})
    return {"ok": True, "active": bool(active)}


def delete_thread(db: Session, user: User, goal_id: int, thread_id: int) -> dict:
    _goal, thread = _get_thread(db, user, goal_id, thread_id)
    if chat_runtime.hub.is_active(_hub_key(thread.id)):
        raise HTTPException(status_code=409, detail="旁路提问正在生成中，无法删除")
    db.execute(delete(CoordinatorBypassMessage).where(CoordinatorBypassMessage.thread_id == thread.id))
    db.delete(thread)
    db.commit()
    return {"ok": True, "deleted": True, "id": int(thread_id)}


def _build_model_messages(db: Session, thread: CoordinatorBypassThread, current_message_id: int,
                          opts: dict) -> tuple[list[dict], dict]:
    """组装送入模型的消息：system + 截至锚点的前缀快照（按预算保留最近部分）+ 旁路历史。"""
    owner_id = thread.user_id
    base_rule = (prompts.system_rule(db, owner_id) or "").strip()
    full_system = (base_rule + "\n\n" if base_rule else "") + BYPASS_RULE

    snapshot = thread.prefix_snapshot if isinstance(thread.prefix_snapshot, list) else []
    bypass_rows = db.scalars(
        select(CoordinatorBypassMessage).where(
            CoordinatorBypassMessage.thread_id == thread.id,
            CoordinatorBypassMessage.id <= int(current_message_id),
        ).order_by(CoordinatorBypassMessage.id.asc())
    ).all()
    def _user_content_with_attachments(r) -> str:
        """旁路用户消息送模型文本：正文 + 附件文件名备注（图片不内联，避免破坏纯文本预算估算）。"""
        body = str(r.content or "")
        atts = uploads.normalize_descriptors(getattr(r, "attachments", None))
        if not atts:
            return body
        names = "、".join(str(a.get("filename") or f"附件#{a['id']}") for a in atts)
        note = f"[附件：{names}]"
        return (body.rstrip() + "\n" + note) if body.strip() else note

    bypass_items: list[dict] = []
    for r in bypass_rows:
        if r.role == "user":
            if (r.status or "") in ("queued", "cancelled"):
                continue
            content_text = _user_content_with_attachments(r)
            if content_text.strip():
                bypass_items.append({"role": "user", "content": content_text})
        elif r.role == "assistant":
            if (r.status or "") in ("done", "stopped") and (r.content or "").strip():
                bypass_items.append({"role": "assistant", "content": r.content})
    if not bypass_items or bypass_items[-1]["role"] != "user":
        # 理论上当前用户消息总是最后一条；兜底确保模型收到当前问题
        last_user = next(
            (
                r for r in reversed(bypass_rows)
                if r.role == "user" and _user_content_with_attachments(r).strip()
            ), None
        )
        if last_user is not None:
            bypass_items.append({"role": "user", "content": _user_content_with_attachments(last_user)})

    window = int(opts.get("context_tokens") or 0)
    max_out = int(opts.get("max_output_tokens") or 1200)
    if window > 0:
        budget = window - max_out - context.PROTOCOL_OVERHEAD - 200
        budget = max(200, budget)
    else:
        budget = 8000

    # 先保证 system + 旁路自身历史不超预算（极端情况下裁剪较早旁路轮次，再截断当前问题）
    def _base_msgs() -> list[dict]:
        return [{"role": "system", "content": full_system}] + bypass_items

    while len(bypass_items) > 1 and context.input_tokens_estimate(_base_msgs()) > budget:
        bypass_items.pop(0)
    if context.input_tokens_estimate(_base_msgs()) > budget:
        room_for_user = max(200, budget - context.input_tokens_estimate(
            [{"role": "system", "content": full_system}] + bypass_items[:-1]
        ) - 16)
        last = dict(bypass_items[-1])
        last["content"] = context.clip_text(str(last.get("content") or ""), room_for_user)
        bypass_items[-1] = last

    remaining = budget - context.input_tokens_estimate(_base_msgs()) - 64
    kept: list[dict] = []
    dropped = 0
    for i in range(len(snapshot) - 1, -1, -1):
        item = snapshot[i]
        if not isinstance(item, dict):
            dropped = i + 1
            break
        content = str(item.get("content") or "")
        if not content.strip():
            continue
        role = "assistant" if item.get("role") == "assistant" else "user"
        cost = context.estimate_tokens(content) + 8
        if cost <= remaining:
            kept.append({"role": role, "content": content})
            remaining -= cost
            continue
        dropped = i + 1
        break
    kept.reverse()

    marker_parts = [NOTICE_MARKER if kept else EMPTY_MARKER]
    marker_parts.append(
        f"（锚点消息 #{thread.anchor_message_id}，时间 {local_str(thread.anchor_created_at) or '未知'}；"
        f"前缀共 {len(snapshot)} 条，本次送入 {len(kept)} 条"
        + (f"，因上下文预算省略较早 {dropped} 条" if dropped else "")
        + "）"
    )
    messages = (
        [{"role": "system", "content": full_system}]
        + kept
        + [{"role": "system", "content": "\n".join(marker_parts)}]
        + bypass_items
    )
    meta = {
        "tokens": context.input_tokens_estimate(messages),
        "limit": window,
        "messages": len(messages),
        "context_messages": len(snapshot),
        "included_messages": len(kept),
        "dropped_messages": dropped,
        "truncated": dropped > 0,
    }
    return messages, meta


def _context_info(meta: dict) -> dict:
    """把本次回合的上下文元信息规整为前端 ContextMeter 使用的 usage/context 结构。"""
    tokens = int(meta.get("tokens") or 0)
    limit = int(meta.get("limit") or 0)
    return {
        "tokens": tokens,
        "context_tokens": tokens,
        "limit": limit,
        "window": limit,
        "percent": round(tokens / limit * 100, 1) if limit > 0 else 0.0,
        "messages": int(meta.get("messages") or 0),
        "context_messages": int(meta.get("context_messages") or 0),
        "included_messages": int(meta.get("included_messages") or 0),
        "dropped_messages": int(meta.get("dropped_messages") or 0),
        "truncated": bool(meta.get("truncated")),
    }


def _append_segment(segments: list[dict], kind: str, delta: str) -> None:
    if segments and segments[-1].get("type") == kind:
        segments[-1]["text"] = str(segments[-1].get("text") or "") + delta
        return
    segments.append({"type": kind, "text": delta, "created_at": local_str(utcnow()) or ""})


def _error_text(exc: Exception) -> str:
    if isinstance(exc, HTTPException):
        return str(exc.detail)
    if isinstance(exc, LLMError):
        return f"Agent 调用失败：{exc.message}"
    return f"内部错误：{exc}"


def bypass_turn(rt: chat_runtime.TurnRuntime, ctx: dict, params: dict):
    """后台旁路回合生成器：独立流式回答，不调用工具、不写主对话任何表。"""
    app_state = ctx["app_state"]
    thread_id = int(ctx["thread_id"])
    user_id = int(ctx["user_id"])
    text = str(params.get("text") or "").strip()
    message_id = params.get("message_id") or params.get("reuse_message_id")
    settings = ctx.get("settings")
    transport = ctx.get("transport")

    with app_state.session_factory() as db:
        thread = db.get(CoordinatorBypassThread, thread_id)
        user = db.get(User, user_id)
        if thread is None or user is None:
            yield {"type": "error", "error": "旁路提问会话不存在"}
            return
        msg = db.get(CoordinatorBypassMessage, int(message_id)) if message_id else None
        if msg is None or msg.thread_id != thread_id or msg.role != "user":
            msg = CoordinatorBypassMessage(
                thread_id=thread_id, role="user", content=text, status="running",
                attachments=uploads.normalize_descriptors(params.get("attachments")) or None,
            )
            db.add(msg)
            db.flush()
        msg.status = "sent"
        db.commit()
        current_message_id = msg.id
        yield {"type": "user_message", "message": _message_dto(msg)}
        try:
            found = agent_svc.require_agent_client(
                db, thread.user_id, settings, transport, role="coordinator",
            )
            if found is None:
                raise RuntimeError("Agent 未启用")
            client, _cfg, opts = found
            messages, meta = _build_model_messages(db, thread, current_message_id, opts)
            max_out = int(opts.get("max_output_tokens") or 1200)
            temperature = float(opts.get("temperature") or 0.4)
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            err = _error_text(exc)
            assistant = CoordinatorBypassMessage(
                thread_id=thread_id, role="assistant", content="", status="error",
                error=err, finished_at=utcnow(),
            )
            db.add(assistant)
            db.commit()
            yield {"type": "error", "error": err, "message": _message_dto(assistant)}
            return
        # 释放只读事务，模型调用期间不占数据库快照
        db.commit()

    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    segments: list[dict] = []
    final_payload: dict = {}
    stopped = False
    stop_reason = ""
    error = ""
    guard = agent_loop_guard.StreamRepetitionGuard()

    def _check_repetition(channel: str, delta: str) -> str:
        info = guard.feed(channel, delta)
        if not info:
            return ""
        decision = agent_loop_guard.stream_stop_decision(channel, info)
        return decision.message

    try:
        stream = client.chat_stream(
            messages, tools=None, temperature=temperature, max_tokens=max_out,
        )
        for kind, payload in stream:
            if rt.stop_requested():
                stopped = True
                break
            if kind == "reasoning":
                delta = str(payload or "")
                if not delta:
                    continue
                reasoning_parts.append(delta)
                _append_segment(segments, "reasoning", delta)
                yield {"type": "reasoning", "text": delta, "message_id": current_message_id}
                rep = _check_repetition("reasoning", delta)
                if rep:
                    stopped = True
                    stop_reason = rep
                    break
            elif kind == "text":
                delta = str(payload or "")
                if not delta:
                    continue
                content_parts.append(delta)
                _append_segment(segments, "text", delta)
                yield {"type": "text", "text": delta, "message_id": current_message_id}
                rep = _check_repetition("text", delta)
                if rep:
                    stopped = True
                    stop_reason = rep
                    break
            elif kind == "done":
                final_payload = payload if isinstance(payload, dict) else {}
        if not stopped and not error:
            if rt.stop_requested():
                stopped = True
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, LLMError):
            error = _error_text(exc)
        else:
            log.exception("coordinator bypass turn failed thread=%s", thread_id)
            error = _error_text(exc)

    content = "".join(content_parts)
    reasoning = "".join(reasoning_parts)
    if not content and final_payload.get("content"):
        content = str(final_payload.get("content") or "")
        if content and not content_parts:
            _append_segment(segments, "text", content)
    status = "error" if error else ("stopped" if stopped else "done")
    context_info = _context_info(meta)
    with app_state.session_factory() as db2:
        assistant = CoordinatorBypassMessage(
            thread_id=thread_id,
            role="assistant",
            content=content,
            reasoning=reasoning,
            segments=segments,
            status=status,
            error=error or (stop_reason if stopped and stop_reason else ""),
            context_tokens=int(meta.get("tokens") or 0),
            context_truncated=bool(meta.get("truncated")),
            context=context_info,
            finished_at=utcnow(),
        )
        db2.add(assistant)
        row = db2.get(CoordinatorBypassThread, thread_id)
        if row is not None:
            row.updated_at = utcnow()
        db2.commit()
        db2.refresh(assistant)
        dto = _message_dto(assistant)

    usage = dict(context_info)
    if error:
        yield {"type": "error", "error": error, "message": dto, "usage": usage}
    elif stopped:
        ev = {"type": "stopped", "message": dto, "usage": usage}
        if stop_reason:
            ev["reason"] = stop_reason
        yield ev
    else:
        yield {"type": "done", "message": dto, "usage": usage}
