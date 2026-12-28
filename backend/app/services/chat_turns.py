"""对话轮次与事件持久化。

每条链路（草稿 / 目标协调者 / 项目模型训练专家）的一轮对话在后台线程开始时创建
``ChatTurn``，用户消息立即落库；生成过程中的思考、正文、工具调用与工具结果按 ``seq``
追加到 ``ChatTurnEvent``。进程重启后 ``reconcile_on_startup`` 把仍在 running 的轮次
标记为 interrupted，主程序再据此重新投递到后台续跑。

流式正文/思考按片段落库：每个 reasoning/text 片段对应一条事件，事件里的 ``text`` 是该
片段截至目前的最新快照，写入节流为约 0.8 秒或累计 200 字符一次，避免每个 token 写库。
"""

import json
import logging
import threading
import time
from datetime import timedelta

from sqlalchemy import or_, select, text, update
from sqlalchemy.exc import IntegrityError, OperationalError

from app.db.base import local_str, utcnow
from app.models import (
    ChatTurn,
    ChatTurnEvent,
    ConversationDraft,
    Goal,
    GoalChatMessage,
    Project,
    ProjectDirectorMessage,
)

log = logging.getLogger("orbit")

KINDS = ("draft", "coordinator", "director")
TERMINAL_STATUSES = ("done", "error", "stopped")
STREAM_FLUSH_SECONDS = 0.8
STREAM_FLUSH_CHARS = 200
DISPATCH_TOOLS = frozenset({"start_experiment"})
INTERRUPTED_TOOL_OUTPUT = "（服务重启导致该工具执行中断，未得到结果；如仍需要请重新调用）"
DISPATCH_INTERRUPTED_TOOL_OUTPUT = (
    "（服务重启导致该工具执行中断，平台无法确认是否已经派发；"
    "请先调用 get_experiments 核实当前在途实验与序号，确认没有派发后再重试 start_experiment，"
    "不要盲目重复派发）"
)
RESUME_HINT = (
    "服务重启导致上一轮中断，请基于已完成的工具结果继续完成任务，不要重复已执行的操作。"
    "若中断的是派发类工具（如 start_experiment），平台无法确认是否已经派发，"
    "请先核实（例如调用 get_experiments）再决定是否重试，不要盲目重复派发。"
)

_seq_lock = threading.RLock()


# ---------- 基础工具 ----------
def _jsonable(value):
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return {}


def _is_locked(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def _is_unique_violation(exc: IntegrityError) -> bool:
    """判断是否为唯一约束冲突（SQLite UNIQUE / PostgreSQL 23505）。"""
    orig = getattr(exc, "orig", None)
    code = getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
    if code == "23505":
        return True
    msg = str(exc).lower()
    return "unique constraint" in msg or "duplicate key" in msg


def _with_retry(fn, *, attempts: int = 12):
    """SQLite 写锁 / PostgreSQL seq 唯一冲突时短暂重试。

    每次失败后由调用方的 Session 上下文回滚并关闭连接，重试会重新读取最新 last_seq。
    """
    delay = 0.05
    for index in range(attempts):
        try:
            return fn()
        except IntegrityError as exc:
            if not _is_unique_violation(exc) or index == attempts - 1:
                raise
            time.sleep(delay)
            delay = min(0.5, delay * 1.5)
        except OperationalError as exc:
            if not _is_locked(exc) or index == attempts - 1:
                raise
            time.sleep(delay)
            delay = min(0.5, delay * 1.5)


def _event_data(ev: dict) -> dict:
    data = {k: v for k, v in (ev or {}).items() if k != "type"}
    # 草稿的 done 事件携带完整草稿 DTO（可能是几十 KB），重连时由 GET 草稿接口恢复
    data.pop("draft", None)
    return _jsonable(data)


def _begin_write(db) -> None:
    """先用写语句开启事务，避免「先读后写」在 SQLite 上与其它写线程互相等待。

    SQLite 的延迟事务如果先拿读锁、再升级写锁，而另一个连接已持有写锁并等待读锁释放，
    两边会一直等到 busy timeout。这里第一条语句就是 UPDATE（命中 0 行也会取得写锁），
    不再需要缩短 busy timeout：沿用连接级 30 秒等待 + 外层重试，避免高频写入时过早失败。
    """
    db.execute(text("UPDATE chat_turns SET last_seq = last_seq WHERE id = -1"))


# ---------- 轮次 ----------
def _user_message_target(db, kind: str, target_id: int):
    if kind == "coordinator":
        goal = db.get(Goal, target_id)
        return (goal.firm_id if goal is not None else None), goal
    if kind == "director":
        project = db.get(Project, target_id)
        return (project.firm_id if project is not None else None), project
    if kind == "draft":
        draft = db.get(ConversationDraft, target_id)
        return (draft.firm_id if draft is not None else None), draft
    return None, None


def start_turn(session_factory, kind: str, target_id: int, user_id: int | None, text: str, *,
               resume_turn_id: int | None = None, edit_message_id: int | None = None,
               session_id: int | None = None, review_id: int | None = None) -> ChatTurn:
    """开始（或恢复）一个轮次，并立即把本轮用户消息落库。

    同一目标只允许一个 running 轮次：发现遗留的 running 轮次先标记为 interrupted，
    避免进程崩溃后旧状态永久阻塞新消息。

    edit_message_id（coordinator / director / draft）：编辑最后一条用户消息并重跑——不插入新用户消息，
    复用该消息并以它的 id 作为本轮 user_message_id。
    - coordinator：GoalChatMessage 主键 id，更新内容与状态；
    - director：ProjectDirectorMessage 主键 id，更新内容与状态；
    - draft：``ConversationDraft.messages`` JSON 列表中的 0 基下标（仅 role=user 的消息可编辑），
      更新该消息的 content 并去掉旧的 status 标记。普通（非编辑）草稿回合不在此插入消息，
      user_message_id 由 draft_agent_turn 追加用户消息后回填（``set_turn_message_id``）。
    """
    if kind not in KINDS:
        raise ValueError(f"unknown chat turn kind: {kind}")

    def work():
        with session_factory() as db:
            _begin_write(db)
            if resume_turn_id is not None:
                turn = db.get(ChatTurn, resume_turn_id)
                if turn is None:
                    raise ValueError(f"chat turn {resume_turn_id} not found")
                turn.status = "running"
                if turn.started_at is None:
                    turn.started_at = utcnow()
                db.commit()
                return turn
            stale_q = select(ChatTurn).where(
                ChatTurn.kind == kind, ChatTurn.target_id == target_id, ChatTurn.status == "running"
            )
            if kind == "coordinator":
                # 协调者按会话单飞：同目标其它会话（或旧数据）的运行中轮次不受影响；
                # 旧数据（NULL）与默认会话（session_id 缺省）属于同一会话范围
                if session_id is not None:
                    stale_q = stale_q.where(or_(ChatTurn.session_id == session_id, ChatTurn.session_id.is_(None)))
                else:
                    stale_q = stale_q.where(ChatTurn.session_id.is_(None))
            stale = db.scalars(stale_q).all()
            for old in stale:
                old.status = "interrupted"
                old.finished_at = utcnow()
                _mark_message_sent(db, old)
            firm_id, target = _user_message_target(db, kind, target_id)
            if target is None:
                raise ValueError(f"chat target {kind}:{target_id} not found")
            message_id = None
            turn_text = text or ""
            if kind == "coordinator":
                if edit_message_id is not None:
                    msg = db.get(GoalChatMessage, edit_message_id)
                    if msg is None or msg.goal_id != target_id or msg.role != "user":
                        raise ValueError(f"chat message {edit_message_id} not editable")
                    if text:
                        msg.content = text
                    else:
                        turn_text = msg.content or ""
                    msg.status = "running"
                    if session_id is not None and msg.session_id is None:
                        msg.session_id = session_id
                    message_id = msg.id
                else:
                    msg = GoalChatMessage(
                        firm_id=firm_id, goal_id=target_id, user_id=user_id or target.project.owner_id,
                        role="user", content=text or "", status="running", session_id=session_id,
                    )
                    db.add(msg)
                    db.flush()
                    message_id = msg.id
            elif kind == "director":
                if edit_message_id is not None:
                    msg = db.get(ProjectDirectorMessage, edit_message_id)
                    if msg is None or msg.project_id != target_id or msg.role != "user":
                        raise ValueError(f"chat message {edit_message_id} not editable")
                    if text:
                        msg.content = text
                    else:
                        turn_text = msg.content or ""
                    msg.status = "running"
                    message_id = msg.id
                else:
                    msg = ProjectDirectorMessage(
                        # 平台复盘事件消息（review_id 非空）不属于任何用户：user_id=None；普通消息记发起人
                        firm_id=firm_id, project_id=target_id,
                        user_id=None if review_id is not None else (user_id or target.owner_id),
                        role="user", content=text or "", status="running",
                    )
                    db.add(msg)
                    db.flush()
                    message_id = msg.id
            elif kind == "draft":
                if edit_message_id is not None:
                    msgs = list(target.messages or [])
                    if (
                        not isinstance(edit_message_id, int) or edit_message_id < 0
                        or edit_message_id >= len(msgs) or not isinstance(msgs[edit_message_id], dict)
                        or str(msgs[edit_message_id].get("role") or "") != "user"
                    ):
                        raise ValueError(f"chat message {edit_message_id} not editable")
                    msg_dict = dict(msgs[edit_message_id])
                    if text:
                        msg_dict["content"] = text
                        msg_dict.pop("status", None)
                        msgs[edit_message_id] = msg_dict
                        target.messages = msgs
                    turn_text = text or str(msg_dict.get("content") or "")
                    message_id = int(edit_message_id)
            turn = ChatTurn(
                firm_id=firm_id, kind=kind, target_id=target_id,
                user_id=None if (kind == "director" and review_id is not None) else user_id,
                status="running", user_text=turn_text, user_message_id=message_id,
                started_at=utcnow(), last_seq=0,
                session_id=session_id if kind == "coordinator" else None,
            )
            db.add(turn)
            db.commit()
            return turn

    return _with_retry(work)


def _message_model(kind: str):
    return {"coordinator": GoalChatMessage, "director": ProjectDirectorMessage}.get(kind)


def _mark_message_sent(db, turn: ChatTurn) -> None:
    model = _message_model(turn.kind)
    if model is None or not turn.user_message_id:
        return
    msg = db.get(model, turn.user_message_id)
    if msg is not None and (msg.status or "") in ("", "running", "queued"):
        msg.status = "sent"


def _close_turn(db, turn: ChatTurn, status: str, error: str = "") -> None:
    turn.status = status
    turn.finished_at = utcnow()
    if error:
        turn.error = error[:4000]
    _mark_message_sent(db, turn)


def end_turn(session_factory, turn_id: int, status: str, error: str = "") -> None:
    if status not in ("done", "error", "stopped", "interrupted"):
        status = "done"

    def work():
        with session_factory() as db:
            _begin_write(db)
            turn = db.get(ChatTurn, turn_id)
            if turn is None:
                return None
            _close_turn(db, turn, status, error)
            db.flush()
            if status == "error":
                try:
                    from app.services import quality as quality_svc
                    quality_svc.record_event(
                        db, kind="turn_error", firm_id=turn.firm_id, user_id=turn.user_id,
                        goal_id=turn.target_id if turn.kind == "coordinator" else None,
                        target_type=turn.kind, target_id=turn.target_id,
                        detail={"surface": turn.kind, "turn_id": turn.id,
                                "error": (error or "")[:500]},
                    )
                except Exception:  # noqa: BLE001 质量信号失败不影响轮次收尾
                    pass
            if status in ("error", "interrupted"):
                try:
                    expire_stale_queued(db)
                except Exception:  # noqa: BLE001 过期清理失败不应影响轮次收尾
                    log.exception("expire stale queued messages failed")
            db.commit()
            return None

    try:
        _with_retry(work)
    except Exception:  # noqa: BLE001 收尾失败不应影响已回答内容
        log.exception("finish chat turn %s failed", turn_id)


def _emit_queued_expired(db, kind: str, row) -> None:
    try:
        from app.services import user_notifications as notify

        text = str(row.content or "")[:80]
        if kind == "coordinator":
            goal = db.get(Goal, row.goal_id)
            if goal is None:
                return
            notify.emit_to_goal(
                db, goal, kind="queued_expired", title="排队消息已过期",
                body=f"回合异常结束或服务重启，排队消息未能处理，已丢弃：{text}",
                severity="warning", link_path=f"/goals/{goal.id}",
                dedupe_key=f"queued_expired:coordinator:{row.id}", cooldown_seconds=3600,
            )
        else:
            project = db.get(Project, row.project_id)
            if project is None:
                return
            notify.emit_to_project(
                db, project, kind="queued_expired", title="排队消息已过期",
                body=f"回合异常结束或服务重启，排队消息未能处理，已丢弃：{text}",
                severity="warning", link_path=f"/projects/{project.id}",
                dedupe_key=f"queued_expired:director:{row.id}", cooldown_seconds=3600,
            )
    except Exception:  # noqa: BLE001 通知失败不能阻塞过期清理
        log.exception("emit queued_expired notification failed (%s %s)", kind, getattr(row, "id", None))


def expire_stale_queued(db, older_than_seconds: int = 600) -> int:
    """把无活跃回合且创建超过阈值的「排队中」用户消息改为 expired，并通知属主。"""
    try:
        span = max(0, int(older_than_seconds))
    except (TypeError, ValueError):
        span = 600
    cutoff = utcnow() - timedelta(seconds=span)
    total = 0
    for kind, model, target_attr in (
        ("coordinator", GoalChatMessage, "goal_id"),
        ("director", ProjectDirectorMessage, "project_id"),
    ):
        stmt = select(model).where(model.status == "queued", model.created_at < cutoff)
        if kind == "coordinator":
            # 协调者按会话判断是否有活跃轮次：其它会话在跑不代表本会话的排队消息仍有效
            active_scopes = set(db.execute(
                select(ChatTurn.target_id, ChatTurn.session_id).where(
                    ChatTurn.kind == kind, ChatTurn.status == "running"
                )
            ).all())
            active_goal_ids = {g for g, sid in active_scopes if sid is None}
            active_pairs = {(g, sid) for g, sid in active_scopes if sid is not None}
            for row in db.scalars(stmt).all():
                if row.goal_id in active_goal_ids:
                    continue
                if row.session_id is not None and (row.goal_id, row.session_id) in active_pairs:
                    continue
                if row.session_id is None and (row.goal_id, None) in active_pairs:
                    continue
                row.status = "expired"
                total += 1
                _emit_queued_expired(db, kind, row)
            continue
        active_targets = set(db.scalars(
            select(ChatTurn.target_id).where(
                ChatTurn.kind == kind, ChatTurn.status == "running"
            )
        ).all())
        if active_targets:
            stmt = stmt.where(getattr(model, target_attr).notin_(active_targets))
        for row in db.scalars(stmt).all():
            row.status = "expired"
            total += 1
            _emit_queued_expired(db, kind, row)
    return total


def set_message_status(session_factory, kind: str, message_id: int | None, status: str) -> None:
    model = _message_model(kind)
    if model is None:
        return

    def work():
        with session_factory() as db:
            if message_id is not None:
                db.execute(
                    update(model).where(model.id == message_id).values(status=status)
                )
            db.commit()
            return None

    try:
        _with_retry(work)
    except Exception:  # noqa: BLE001
        log.exception("update chat message status failed (%s %s)", kind, message_id)


def set_turn_message_id(session_factory, turn_id: int | None, message_id: int | None) -> None:
    """回填轮次关联的用户消息 id / 下标（草稿对话的消息保存在 draft.messages JSON 中，
    追加用户消息后由 draft_agent_turn 回填；会话中途注入排队消息时更新为最新一条用户消息）。"""
    if session_factory is None or turn_id is None or message_id is None:
        return
    try:
        msg_idx = int(message_id)
    except (TypeError, ValueError):
        return

    def work():
        with session_factory() as db:
            _begin_write(db)
            db.execute(
                update(ChatTurn).where(ChatTurn.id == int(turn_id)).values(user_message_id=msg_idx)
            )
            db.commit()
            return None

    try:
        _with_retry(work)
    except Exception:  # noqa: BLE001 回填失败不应影响对话主流程
        log.exception("update chat turn message id failed (%s %s)", turn_id, message_id)


def mark_queued_sent(session_factory, kind: str, target_id: int, user_id: int | None, text: str,
                     message_id: int | None = None, *, session_id: int | None = None) -> int:
    """把 worker 取用的排队消息标记为 sent；没有对应行时补插一行。"""
    model = _message_model(kind)
    if model is None:
        return 0

    def work():
        with session_factory() as db:
            _begin_write(db)
            if message_id is not None:
                msg = db.get(model, message_id)
                if msg is not None:
                    msg.status = "sent"
                    db.commit()
                    return msg.id
            firm_id, target = _user_message_target(db, kind, target_id)
            if target is None:
                return 0
            if kind == "coordinator":
                msg = GoalChatMessage(
                    firm_id=firm_id, goal_id=target_id, user_id=user_id or target.project.owner_id,
                    role="user", content=text or "", status="sent", session_id=session_id,
                )
            else:
                msg = ProjectDirectorMessage(
                    firm_id=firm_id, project_id=target_id, user_id=user_id or target.owner_id,
                    role="user", content=text or "", status="sent",
                )
            db.add(msg)
            db.commit()
            return msg.id

    try:
        return int(_with_retry(work) or 0)
    except Exception:  # noqa: BLE001
        log.exception("persist queued chat message failed (%s %s)", kind, target_id)
        return 0


def latest_turn(session_factory, kind: str, target_id: int, *, session_id: int | None = None,
                all_sessions: bool = False):
    """最近一轮对话。协调者多会话：默认只取缺省会话（旧数据 session_id IS NULL）；
    指定 session_id 时取该会话（旧数据 NULL 归入默认会话）；all_sessions=True 时取目标全部会话。"""

    def work():
        with session_factory() as db:
            stmt = select(ChatTurn).where(ChatTurn.kind == kind, ChatTurn.target_id == target_id)
            if kind == "coordinator" and not all_sessions:
                if session_id is not None:
                    stmt = stmt.where(or_(ChatTurn.session_id == session_id, ChatTurn.session_id.is_(None)))
                else:
                    stmt = stmt.where(ChatTurn.session_id.is_(None))
            return db.scalar(stmt.order_by(ChatTurn.id.desc()).limit(1))

    try:
        return _with_retry(work)
    except Exception:  # noqa: BLE001
        log.exception("load latest chat turn failed (%s %s)", kind, target_id)
        return None


def queue_message(session_factory, kind: str, target_id: int, text: str,
                  attachments: list | None = None) -> int:
    """把尚未取用的排队消息写入当前 running 轮次的事件日志（草稿用）。"""
    turn = latest_turn(session_factory, kind, target_id)
    if turn is None or turn.status != "running":
        return 0
    try:
        data = {"type": "user_queue", "text": text}
        if attachments:
            data["attachments"] = attachments
        append_event(session_factory, turn.id, data)
        return turn.id
    except Exception:  # noqa: BLE001
        log.exception("persist queued chat event failed (%s %s)", kind, target_id)
        return 0


def cancel_queued_event(session_factory, kind: str, target_id: int, text: str) -> bool:
    """草稿内存队列无消息主键：按文本在事件日志里登记撤回（供重启续跑时不再恢复）。"""
    turn = latest_turn(session_factory, kind, target_id)
    if turn is None or turn.status != "running":
        return False
    try:
        append_event(session_factory, turn.id, {"type": "user_queue_cancel", "text": text})
        return True
    except Exception:  # noqa: BLE001
        log.exception("persist queued cancel event failed (%s %s)", kind, target_id)
        return False


def _queued_event_entries(events: list[dict]) -> list[dict]:
    entries: list[dict] = []
    for row in events:
        kind = str(row.get("type") or "")
        data = row.get("data") or {}
        text = str(data.get("text") or "")
        if kind == "user_queue":
            entries.append({"text": text, "attachments": data.get("attachments") or None})
        elif kind == "user_queue_cancel":
            for i in range(len(entries) - 1, -1, -1):
                if str(entries[i].get("text") or "").strip() == text.strip():
                    entries.pop(i)
                    break
    return entries


def queued_events(session_factory, turn_id: int) -> list[str]:
    return [str(e.get("text") or "") for e in queued_event_entries(session_factory, turn_id)]


def queued_event_entries(session_factory, turn_id: int) -> list[dict]:
    """尚未被取用的排队消息（含附件描述）；已撤回的不再返回。"""
    return _queued_event_entries(load_events(session_factory, turn_id))


def get_turn(session_factory, turn_id: int):
    def work():
        with session_factory() as db:
            return db.get(ChatTurn, turn_id)

    return _with_retry(work)


def interrupted_turns(session_factory) -> list[ChatTurn]:
    def work():
        with session_factory() as db:
            return list(db.scalars(
                select(ChatTurn).where(ChatTurn.status == "interrupted").order_by(ChatTurn.id)
            ).all())

    return _with_retry(work)


# ---------- 事件 ----------
def append_event(session_factory, turn_id: int, ev: dict) -> int:
    data = _event_data(ev)

    def work():
        with _seq_lock, session_factory() as db:
            _begin_write(db)
            turn = db.get(ChatTurn, turn_id)
            if turn is None:
                raise ValueError(f"chat turn {turn_id} not found")
            seq = int(turn.last_seq or 0) + 1
            db.add(ChatTurnEvent(turn_id=turn_id, seq=seq, type=str(ev.get("type") or "")[:30], data=data))
            turn.last_seq = seq
            db.commit()
            return seq

    return int(_with_retry(work))


def update_event(session_factory, event_id: int, data: dict) -> None:
    def work():
        with _seq_lock, session_factory() as db:
            db.execute(
                update(ChatTurnEvent).where(ChatTurnEvent.id == event_id).values(data=_jsonable(data))
            )
            db.commit()
            return None

    _with_retry(work)


def load_events(session_factory, turn_id: int) -> list[dict]:
    def work():
        with session_factory() as db:
            rows = db.scalars(
                select(ChatTurnEvent).where(ChatTurnEvent.turn_id == turn_id).order_by(ChatTurnEvent.seq)
            ).all()
            return [
                {
                    "id": row.id, "turn_id": row.turn_id, "seq": int(row.seq or 0),
                    "type": row.type, "data": dict(row.data or {}),
                    "created_at": local_str(row.created_at) or "",
                }
                for row in rows
            ]

    try:
        return _with_retry(work)
    except Exception:  # noqa: BLE001
        log.exception("load chat turn events failed (%s)", turn_id)
        return []


def events_for_sse(events: list[dict]) -> list[dict]:
    """把已落库事件转换成与在线 SSE 兼容的事件（文本片段用完整快照回放）。"""
    out: list[dict] = []
    for row in events:
        kind = str(row.get("type") or "")
        data = dict(row.get("data") or {})
        if kind in ("reasoning", "text"):
            text = str(data.get("text") or data.get("delta") or "")
            if not text:
                continue
            out.append({
                "type": kind,
                "delta": text,
                "text": text,
                "created_at": data.get("created_at") or row.get("created_at") or "",
                "replay": True,
            })
            continue
        if kind in ("resumed", "idle", "interrupted"):
            continue
        ev = {"type": kind, **data, "seq": int(row.get("seq") or 0), "replay": True}
        ev.setdefault("created_at", row.get("created_at") or "")
        out.append(ev)
    return out


# ---------- 流式事件记录器 ----------
class TurnRecorder:
    """把一条链路产出的 SSE 事件追加到轮次日志；正文/思考按片段节流合并。"""

    def __init__(self, session_factory, turn_id: int):
        self.session_factory = session_factory
        self.turn_id = turn_id
        self.seg_type: str | None = None
        self.seg_text = ""
        self.seg_created_at = ""
        self.seg_event_id: int | None = None
        self.seg_dirty = False
        self.seg_pending_chars = 0
        self.last_flush = 0.0
        self.terminal: str | None = None
        self.error = ""
        self.saw_stopped = False

    def record(self, ev: dict) -> None:
        try:
            self._record(ev)
        except Exception:  # noqa: BLE001 落库失败不能让正在进行的回合中断
            log.exception("record chat turn event failed (turn=%s type=%s)", self.turn_id, (ev or {}).get("type"))

    def _record(self, ev: dict) -> None:
        kind = str((ev or {}).get("type") or "")
        if kind in ("reasoning", "text"):
            payload = ev.get("delta")
            if payload is None and kind == "text":
                payload = ev.get("text")
            payload = str(payload or "")
            if not payload:
                return
            if self.seg_type != kind:
                self._flush()
                self.seg_type = kind
                self.seg_text = ""
                self.seg_created_at = str(ev.get("created_at") or local_str(utcnow()) or "")
                self.seg_event_id = None
            self.seg_text += payload
            self.seg_dirty = True
            self.seg_pending_chars += len(payload)
            now = time.monotonic()
            if self.seg_event_id is None or now - self.last_flush >= STREAM_FLUSH_SECONDS \
                    or self.seg_pending_chars >= STREAM_FLUSH_CHARS:
                self._flush()
            return
        if kind in ("idle",):
            return
        self._flush()
        self._append(ev)
        if kind in ("done", "error", "stopped"):
            if kind == "stopped":
                # 用户主动停止：即使随后还有 done（收尾事件），轮次最终状态也应为 stopped
                self.saw_stopped = True
                self.terminal = "stopped"
            elif kind == "done" and self.saw_stopped:
                self.terminal = "stopped"
            else:
                self.terminal = kind
            if kind == "error":
                self.error = str(ev.get("error") or "")
        # 工具/终端事件是片段边界：之后的正文或思考另起一条事件，保证回放顺序
        self.seg_type = None
        self.seg_text = ""
        self.seg_event_id = None
        self.seg_dirty = False
        self.seg_pending_chars = 0

    def _payload(self) -> dict:
        return {"text": self.seg_text, "created_at": self.seg_created_at}

    def _append(self, ev: dict) -> None:
        seq = append_event(self.session_factory, self.turn_id, ev)
        return seq

    def _flush(self) -> None:
        if not self.seg_dirty or not self.seg_type:
            return
        payload = self._payload()
        if self.seg_event_id is None:
            ev = {"type": self.seg_type, **payload}
            seq = append_event(self.session_factory, self.turn_id, ev)

            def find_id():
                with self.session_factory() as db:
                    row = db.scalar(
                        select(ChatTurnEvent).where(
                            ChatTurnEvent.turn_id == self.turn_id, ChatTurnEvent.seq == seq
                        )
                    )
                    return row.id if row is not None else None

            self.seg_event_id = _with_retry(find_id)
        else:
            update_event(self.session_factory, self.seg_event_id, payload)
        self.seg_dirty = False
        self.seg_pending_chars = 0
        self.last_flush = time.monotonic()

    def finish(self, status: str | None = None) -> None:
        try:
            self._flush()
        except Exception:  # noqa: BLE001
            log.exception("flush chat turn stream failed (turn=%s)", self.turn_id)
        if status is None:
            if self.terminal == "error":
                status = "error"
            elif self.terminal == "stopped":
                status = "stopped"
            elif self.terminal == "done":
                status = "done"
            else:
                status = "done"
        end_turn(self.session_factory, self.turn_id, status, self.error if status == "error" else "")


# ---------- 启动对账 / 重连 ----------
def reconcile_on_startup(session_factory) -> list[dict]:
    """把所有 running 轮次改为 interrupted，返回待恢复轮次（按开始顺序）。"""

    def work():
        with session_factory() as db:
            _begin_write(db)
            rows = db.scalars(
                select(ChatTurn).where(ChatTurn.status == "running").order_by(ChatTurn.id)
            ).all()
            for turn in rows:
                _close_turn(db, turn, "interrupted", "服务重启导致本轮中断")
            db.commit()
            return [
                {
                    "id": t.id, "firm_id": t.firm_id, "kind": t.kind, "target_id": t.target_id,
                    "user_id": t.user_id, "user_text": t.user_text or "",
                    "user_message_id": t.user_message_id, "session_id": t.session_id,
                }
                for t in rows
            ]

    try:
        interrupted = _with_retry(work) or []
    except Exception:  # noqa: BLE001 对账失败不能阻止服务启动
        log.exception("reconcile chat turns on startup failed")
        return []
    if interrupted:
        log.info("reconciled %s interrupted chat turn(s)", len(interrupted))
    return interrupted


# ---------- 续跑上下文 ----------
def _resume_blocks(events: list[dict]) -> tuple[list[dict], list[dict]]:
    """还原助手消息块与有序片段。

    返回 (blocks, segments)。blocks 里每项是
    ``{"content": 正文, "calls": [{id,name,arguments}], "results": {id: data}}``；
    没有工具调用的纯文本块 calls 为空。
    """
    segments: list[dict] = []
    blocks: list[dict] = []
    text_buf = ""

    def add_text_segment(text: str, created_at: str) -> None:
        if not text:
            return
        if segments and segments[-1].get("type") == "text":
            segments[-1]["text"] = str(segments[-1].get("text") or "") + text
            return
        segments.append({"type": "text", "text": text, "created_at": created_at})

    def close_block() -> None:
        # 有工具调用的助手消息在下一段正文/思考开始前结束
        if blocks:
            blocks[-1]["open"] = False

    def flush_text() -> None:
        nonlocal text_buf
        if text_buf:
            blocks.append({"content": text_buf, "calls": [], "results": {}, "open": False})
            text_buf = ""

    for row in events:
        kind = str(row.get("type") or "")
        data = dict(row.get("data") or {})
        created_at = str(data.get("created_at") or row.get("created_at") or "")
        if kind == "reasoning":
            text = str(data.get("text") or data.get("delta") or "")
            if text:
                if segments and segments[-1].get("type") == "reasoning":
                    segments[-1]["text"] = str(segments[-1].get("text") or "") + text
                else:
                    segments.append({"type": "reasoning", "text": text, "created_at": created_at})
            if blocks and blocks[-1].get("open"):
                close_block()
            continue
        if kind == "text":
            if blocks and blocks[-1].get("open"):
                close_block()
            text = str(data.get("text") or data.get("delta") or "")
            add_text_segment(text, created_at)
            text_buf += text
            continue
        if kind == "tool_call":
            call_id = str(data.get("id") or "")
            name = str(data.get("name") or "")
            if not call_id or not name:
                continue
            if not blocks or not blocks[-1].get("open"):
                blocks.append({"content": text_buf, "calls": [], "results": {}, "open": True})
                text_buf = ""
            blocks[-1]["calls"].append({
                "id": call_id, "name": name,
                "arguments": json.dumps(data.get("arguments") or {}, ensure_ascii=False),
            })
            segments.append({
                "type": "tool", "id": call_id, "name": name, "ok": None,
                "summary": "", "purpose": str(data.get("purpose") or ""),
                "args": data.get("arguments") or {}, "output": "", "created_at": created_at,
            })
            continue
        if kind == "tool_result":
            call_id = str(data.get("id") or "")
            if not call_id:
                continue
            if blocks and blocks[-1].get("open"):
                blocks[-1]["results"][call_id] = data
            for seg in reversed(segments):
                if seg.get("type") == "tool" and seg.get("id") == call_id:
                    seg["ok"] = bool(data.get("ok"))
                    seg["summary"] = str(data.get("summary") or "")[:160]
                    seg["output"] = str(data.get("output") or "")
                    break
            continue
    if blocks and blocks[-1].get("open"):
        close_block()
    flush_text()
    return blocks, segments


def _tool_output(block: dict, call: dict) -> str:
    result = (block.get("results") or {}).get(call["id"])
    if result is None:
        if call.get("name") in DISPATCH_TOOLS:
            return DISPATCH_INTERRUPTED_TOOL_OUTPUT
        return INTERRUPTED_TOOL_OUTPUT
    output = str(result.get("output") or "")
    summary = str(result.get("summary") or "")
    return (summary + "\n\n" + output) if output else (summary or "（工具没有返回内容）")


def build_resume(events: list[dict], *, style: str = "openai") -> dict:
    blocks, segments = _resume_blocks(events)
    messages: list[dict] = []
    for block in blocks:
        calls = list(block.get("calls") or [])
        content = str(block.get("content") or "")
        if not calls:
            if content:
                messages.append({"role": "assistant", "content": content})
            continue
        if style == "draft":
            messages.append({
                "role": "assistant",
                "content": content,
                "tool_calls": [
                    {"id": c["id"], "name": c["name"], "arguments": c["arguments"]} for c in calls
                ],
                "agent": {"resumed": True},
            })
        else:
            messages.append({
                "role": "assistant",
                "content": content,
                "tool_calls": [
                    {
                        "id": c["id"], "type": "function",
                        "function": {"name": c["name"], "arguments": c["arguments"]},
                    }
                    for c in calls
                ],
            })
        for call in calls:
            result = (block.get("results") or {}).get(call["id"])
            output = _tool_output(block, call)
            if style == "draft":
                messages.append({
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "name": call["name"],
                    "content": output,
                    "ui": {
                        "name": call["name"], "label": "恢复的工具结果",
                        "ok": bool(result.get("ok")) if result else False,
                        "summary": ("（中断，未完成）" if result is None else str(result.get("summary") or "")[:160]),
                        "purpose": str((result or {}).get("purpose") or ""),
                    },
                })
            else:
                messages.append({
                    "role": "tool", "tool_call_id": call["id"], "name": call["name"],
                    "content": output,
                })
    text = "".join(str(s.get("text") or "") for s in segments if s.get("type") == "text")
    reasoning = "".join(str(s.get("text") or "") for s in segments if s.get("type") == "reasoning")
    tools = [dict(s) for s in segments if s.get("type") == "tool" and s.get("ok") is not None]
    return {
        "messages": messages,
        "segments": segments,
        "tools": tools,
        "text": text,
        "reasoning": reasoning,
        "has_output": bool(messages),
    }


def resume_payload(session_factory, turn_id: int, *, style: str = "openai") -> dict:
    return build_resume(load_events(session_factory, turn_id), style=style)


def partial_assistant(db, kind: str, target_id: int, *, session_id: int | None = None) -> dict | None:
    """重启后从事件日志还原最后一个已落库的助手片段（仅 interrupted 轮次）。

    协调者按会话取最近轮次：session_id 缺省时只看旧数据（NULL）；给出 session_id 时同时匹配旧数据（归入默认会话）。
    """
    stmt = select(ChatTurn).where(ChatTurn.kind == kind, ChatTurn.target_id == target_id)
    if kind == "coordinator":
        if session_id is not None:
            stmt = stmt.where(or_(ChatTurn.session_id == session_id, ChatTurn.session_id.is_(None)))
        else:
            stmt = stmt.where(ChatTurn.session_id.is_(None))
    turn = db.scalar(stmt.order_by(ChatTurn.id.desc()).limit(1))
    if turn is None or turn.status != "interrupted":
        return None
    if turn.user_message_id:
        model = _message_model(kind)
        if model is not None:
            exists_where = [model.id > turn.user_message_id, model.role == "assistant"]
            if kind == "coordinator":
                exists_where.append(model.goal_id == target_id)
                if session_id is not None:
                    exists_where.append(or_(model.session_id == session_id, model.session_id.is_(None)))
                else:
                    exists_where.append(model.session_id.is_(None))
            else:
                exists_where.append(model.project_id == target_id)
            exists = db.scalar(select(model.id).where(*exists_where).limit(1))
            if exists:
                return None
    rows = db.scalars(
        select(ChatTurnEvent).where(ChatTurnEvent.turn_id == turn.id).order_by(ChatTurnEvent.seq)
    ).all()
    events = [{"type": r.type, "data": dict(r.data or {}), "seq": r.seq} for r in rows]
    payload = build_resume(events, style="openai")
    if not payload["segments"]:
        return None
    return {
        "id": None, "role": "assistant", "content": payload["text"],
        "reasoning": payload["reasoning"], "tools": payload["tools"],
        "segments": payload["segments"], "created_at": local_str(utcnow()) or "",
        "pending": True, "interrupted": True,
    }
