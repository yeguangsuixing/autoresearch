"""对话回合的后台运行时：单飞（每个草稿 / 目标同时只跑一个回合）、排队用户消息与事件回放。

生成在独立的后台守护线程里执行，与 HTTP 连接解耦：浏览器刷新或关闭页面后回合继续运行。
每个 SSE 事件同时写入 ``ChatTurnEvent`` 事件日志（``chat_turns`` 服务），进程重启后由
``resume_interrupted`` 依据事件日志重建上下文并继续执行，已完成工具不会重复调用。
重新连接时优先回放当前轮次的事件；进程刚重启、hub 尚未恢复时先回放数据库中的事件。
"""

import json
import logging
import threading
import time
from collections import deque

from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import or_, select
from sqlalchemy.exc import OperationalError

from app.db.base import local_str, utcnow
from app.models import (
    AuditLog,
    ConversationDraft,
    Goal,
    GoalChatMessage,
    GoalChatSession,
    Project,
    ProjectDirectorMessage,
    User,
)
from app.providers.llm import LLMError
from app.services import chat_turns, dialog_notices, history_compaction

log = logging.getLogger("orbit")

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
RESUMED_TEXT = "服务重启后已自动继续上一轮"
INTERRUPTED_TEXT = "服务重启，本轮已中断"


class TurnRuntime:
    """一次后台对话回合的状态：事件日志（带顺序）、排队中的用户消息、结束标记与条件变量。"""

    def __init__(self, key: tuple[str, int]):
        self.key = key
        self.cond = threading.Condition()
        self.events: list[dict] = []
        self.pending: deque[str] = deque()
        self.pending_ids: deque[int | None] = deque()
        self.pending_atts: deque[list | None] = deque()
        # 对应的提问 id（用户回答某条 ask_user 时携带，用于过期原因判定）
        self.pending_qids: deque[str | None] = deque()
        self.closed = False
        self.finished = False
        self.worker_done = threading.Event()
        self.stop = threading.Event()
        self._stop_info: dict = {}
        # 插队打断标记：用户发新消息要求立刻中止当前生成/工具轮并带着新消息开新一轮（与 stop 独立，stop 优先）
        self.steer = threading.Event()
        self.persist_queued = None  # (pairs) -> None，由具体链路注册，用于排队消息落库

    # ----- 事件 -----
    def publish(self, ev: dict) -> None:
        with self.cond:
            self.events.append(ev)
            self.cond.notify_all()

    def seed_events(self, events: list[dict]) -> None:
        with self.cond:
            self.events = list(events) + self.events

    # ----- 排队用户消息 -----
    def is_closed(self) -> bool:
        return self.closed

    def enqueue(self, text: str, msg_id: int | None = None,
                attachments: list | None = None, question_id: str | None = None) -> tuple[bool, int]:
        with self.cond:
            if self.closed:
                return False, 0
            self.pending.append(text)
            self.pending_ids.append(msg_id)
            self.pending_atts.append(list(attachments) if attachments else None)
            self.pending_qids.append(str(question_id or "").strip() or None)
            return True, len(self.pending)

    def _take_locked(self) -> list[dict]:
        entries = [
            {"msg_id": mid, "text": text, "attachments": atts, "question_id": qid}
            for mid, text, atts, qid in zip(self.pending_ids, self.pending, self.pending_atts, self.pending_qids)
        ]
        self.pending.clear()
        self.pending_ids.clear()
        self.pending_atts.clear()
        self.pending_qids.clear()
        return entries

    def drain(self) -> list[str]:
        """取走当前排队的全部用户消息（回合继续，仍可继续排队）。"""
        return [text for _msg_id, text in self.drain_with_ids()]

    def drain_with_ids(self) -> list[tuple[int | None, str]]:
        return [(e["msg_id"], e["text"]) for e in self.drain_entries()]

    def drain_entries(self) -> list[dict]:
        """取走当前排队的全部条目：``[{"msg_id", "text", "attachments"}]``。"""
        with self.cond:
            return self._take_locked()

    def claim_done(self) -> list[str]:
        """回合将要结束：有排队消息则取出（回合继续），否则关闭以拒绝新的排队消息。"""
        return [text for _msg_id, text in self.claim_done_with_ids()]

    def claim_done_with_ids(self) -> list[tuple[int | None, str]]:
        return [(e["msg_id"], e["text"]) for e in self.claim_done_entries()]

    def claim_done_entries(self) -> list[dict]:
        with self.cond:
            if self.stop.is_set():
                self.pending.clear()
                self.pending_ids.clear()
                self.pending_atts.clear()
                self.pending_qids.clear()
                self.closed = True
                return []
            if self.pending:
                return self._take_locked()
            self.closed = True
            return []

    def prepend(self, items: list[str]) -> None:
        with self.cond:
            self.pending.extendleft(reversed(items))
            self.pending_ids.extendleft([None] * len(items))
            self.pending_atts.extendleft([None] * len(items))
            self.pending_qids.extendleft([None] * len(items))

    def prepend_entries(self, entries: list[dict]) -> None:
        with self.cond:
            for entry in reversed(entries or []):
                self.pending.appendleft(str(entry.get("text") or ""))
                self.pending_ids.appendleft(entry.get("msg_id"))
                atts = entry.get("attachments")
                self.pending_atts.appendleft(list(atts) if atts else None)
                self.pending_qids.appendleft(str(entry.get("question_id") or "").strip() or None)

    def cancel_queued(self, msg_id: int | None = None, *, text: str | None = None) -> bool:
        """撤回仍在内存队列里、尚未被取走的用户消息（按 msg_id，缺省按文本匹配最新一条）。

        返回 True 表示已移除；已被 drain 进当前 LLM 请求或不存在时返回 False。
        """
        with self.cond:
            texts = list(self.pending)
            ids = list(self.pending_ids)
            atts = list(self.pending_atts)
            qids = list(self.pending_qids)
            idx = -1
            if msg_id is not None:
                for i, value in enumerate(ids):
                    if value == msg_id:
                        idx = i
                        break
            elif text is not None:
                for i in range(len(texts) - 1, -1, -1):
                    if str(texts[i]).strip() == str(text).strip():
                        idx = i
                        break
            if idx < 0:
                return False
            texts.pop(idx)
            ids.pop(idx)
            atts.pop(idx)
            qids.pop(idx)
            self.pending = deque(texts)
            self.pending_ids = deque(ids)
            self.pending_atts = deque(atts)
            self.pending_qids = deque(qids)
            return True

    def pending_snapshot(self) -> list[str]:
        with self.cond:
            return list(self.pending)

    def pending_entries_snapshot(self) -> list[dict]:
        with self.cond:
            return [
                {"msg_id": mid, "text": text, "attachments": atts, "question_id": qid}
                for mid, text, atts, qid in zip(self.pending_ids, self.pending, self.pending_atts, self.pending_qids)
            ]

    def request_stop(self, info: dict | None = None) -> bool:
        """登记停止请求与原因；回合已结束时返回 False。"""
        with self.cond:
            if self.closed:
                return False
            self._stop_info = dict(info or {})
            self.stop.set()
            return True

    def stop_requested(self) -> bool:
        return self.stop.is_set()

    def stop_info(self) -> dict:
        with self.cond:
            return dict(self._stop_info)

    def request_steer(self) -> bool:
        """登记插队打断请求；回合已结束（收尾关闭）时返回 False。"""
        with self.cond:
            if self.closed:
                return False
            self.steer.set()
            return True

    def steer_requested(self) -> bool:
        return self.steer.is_set()

    def clear_steer(self) -> None:
        """清除插队打断标记（新一轮开头已取走排队消息 / 插队已处理时调用）。"""
        self.steer.clear()

    def finish(self) -> None:
        with self.cond:
            self.closed = True
            self.finished = True
            self.cond.notify_all()


class ChatRuntimeHub:
    """按 (kind, id) 维护进行中的后台回合；一个目标同时只允许一个回合。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: dict[tuple[str, int], TurnRuntime] = {}

    def get(self, key: tuple[str, int]) -> TurnRuntime | None:
        with self._lock:
            return self._active.get(key)

    def active_keys(self) -> list[tuple[str, int]]:
        with self._lock:
            return list(self._active.keys())

    def is_active(self, key: tuple[str, int]) -> bool:
        rt = self.get(key)
        return rt is not None and not rt.is_closed()

    def request_stop(self, key: tuple[str, int], info: dict | None = None) -> bool:
        """请求停止进行中的回合；没有进行中的回合时返回 False。"""
        rt = self.get(key)
        if rt is None:
            return False
        return rt.request_stop(info)

    def request_steer(self, key: tuple[str, int]) -> bool:
        """请求插队打断进行中的回合；没有进行中的回合或回合已结束时返回 False。"""
        rt = self.get(key)
        if rt is None:
            return False
        return rt.request_steer()

    def enqueue(self, key: tuple[str, int], text: str, msg_id: int | None = None,
                attachments: list | None = None, question_id: str | None = None) -> tuple[bool, int]:
        """排队一条用户消息；没有进行中的回合时返回 (False, 0) 且不排队。"""
        rt = self.get(key)
        if rt is None:
            return False, 0
        return rt.enqueue(text, msg_id, attachments, question_id)

    def submit_or_enqueue(self, key: tuple[str, int], make_turn, ctx: dict, make_initial_params,
                          *, enqueue_text: str | None = None, seed_events: list[dict] | None = None,
                          enqueue_question_id: str | None = None
                          ) -> tuple[TurnRuntime, str]:
        """没有回合则创建并启动后台回合（"created"）；已有回合时：
        有 enqueue_text 则排入该回合并复用（"enqueued"），否则返回 ("busy")。
        若已有回合正处在收尾提交阶段，先等它彻底结束再创建新回合。
        """
        deadline = time.monotonic() + 15.0
        while True:
            with self._lock:
                rt = self._active.get(key)
                if rt is None:
                    params = make_initial_params()
                    rt = TurnRuntime(key)
                    if seed_events:
                        rt.events = list(seed_events)
                    self._active[key] = rt
                    spawn = True
                else:
                    spawn = False
            if spawn:
                self._spawn(rt, make_turn, ctx, params)
                return rt, "created"
            if not rt.is_closed():
                if enqueue_text:
                    ok, _n = rt.enqueue(enqueue_text, question_id=enqueue_question_id)
                    if ok:
                        return rt, "enqueued"
                    continue
                return rt, "busy"
            rt.worker_done.wait(timeout=0.05)
            if time.monotonic() > deadline:
                log.warning("chat turn %s did not finish in time; replacing runtime", key)
                with self._lock:
                    if self._active.get(key) is rt:
                        self._active.pop(key, None)

    def _spawn(self, rt: TurnRuntime, make_turn, ctx: dict, params: dict) -> None:
        def run() -> None:
            try:
                self._work(rt, make_turn, ctx, params)
            finally:
                rt.finish()
                with self._lock:
                    if self._active.get(rt.key) is rt:
                        self._active.pop(rt.key, None)
                rt.worker_done.set()

        tag = "-".join(str(part) for part in rt.key[1:])
        threading.Thread(target=run, daemon=True, name=f"chat-{rt.key[0]}-{tag}").start()

    def _work(self, rt: TurnRuntime, make_turn, ctx: dict, params: dict) -> None:
        while True:
            try:
                for ev in make_turn(rt, ctx, params):
                    rt.publish(ev)
            except Exception as exc:  # noqa: BLE001
                log.exception("chat turn %s failed", rt.key)
                rt.publish({"type": "error", "error": _turn_error_text(exc)})
            leftovers = rt.claim_done_entries()
            if not leftovers:
                return
            if rt.persist_queued is not None:
                try:
                    rt.persist_queued([(e["msg_id"], e["text"]) for e in leftovers])
                except Exception:  # noqa: BLE001
                    log.exception("persist leftover queued messages failed")
            params = {
                "text": leftovers[0]["text"], "answer": None, "question_id": leftovers[0].get("question_id"),
                "attachments": leftovers[0].get("attachments"),
                "reuse_message_id": leftovers[0].get("msg_id"),
            }
            if leftovers[1:]:
                rt.prepend_entries(leftovers[1:])


hub = ChatRuntimeHub()


def _notify_dialog_issue(app_state, chain: str, *, kind: str | None = None, error: str = "",
                         goal_id=None, project_id=None, draft_id=None) -> None:
    """对话异常（截断 / 上下文超限 / 工具轮次上限）写入用户通知。

    通知单独开会话提交，与对话业务事务解耦：写入失败（含 SQLite 短暂锁冲突）只记日志，
    绝不影响本轮对话返回。普通报错由 ``classify_dialog_error`` 过滤，不刷通知。
    """
    try:
        kind = kind or dialog_notices.classify_dialog_error(error)
        if not kind:
            return
        for attempt in range(3):
            try:
                with app_state.session_factory() as db:
                    goal = db.get(Goal, goal_id) if goal_id else None
                    project = db.get(Project, project_id) if project_id else None
                    if project is None and goal is not None:
                        project = goal.project or db.get(Project, goal.project_id)
                    if project is None and draft_id:
                        draft = db.get(ConversationDraft, draft_id)
                        if draft is not None and not draft.project_id:
                            dialog_notices.notify_dialog_issue(
                                db, kind=kind, chain=chain,
                                user_id=draft.user_id, firm_id=draft.firm_id, detail=error,
                            )
                            db.commit()
                            return
                        if draft is not None:
                            project = db.get(Project, draft.project_id)
                    dialog_notices.notify_dialog_issue(
                        db, kind=kind, chain=chain, goal=goal, project=project, detail=error,
                    )
                    db.commit()
                    return
            except OperationalError:
                if attempt >= 2:
                    raise
                time.sleep(0.05 * (attempt + 1))
    except Exception:  # noqa: BLE001 通知失败不影响对话主流程
        log.warning("对话异常通知写入失败（%s）", kind, exc_info=True)


def _note_turn_event(app_state, chain: str, ev, *, goal_id=None, project_id=None, draft_id=None) -> None:
    """从流式事件识别对话异常与待回答问题。

    - error 事件按文案分类发通知；
    - done 事件带 truncated 标记时补发截断通知；
    - question 事件（Agent 调用 ask_user 结束本轮）广播 chat.question，让前端/桌面端立即刷新待回答提醒。
    """
    if not isinstance(ev, dict):
        return
    if ev.get("type") == "question":
        try:
            from app.core.events import bus

            firm_id = None
            try:
                if goal_id is not None:
                    from app.models import Goal

                    with app_state.session_factory() as db:
                        goal = db.get(Goal, goal_id)
                        firm_id = goal.firm_id if goal is not None else None
                elif draft_id is not None:
                    from app.models import ConversationDraft

                    with app_state.session_factory() as db:
                        draft = db.get(ConversationDraft, draft_id)
                        firm_id = draft.firm_id if draft is not None else None
            except Exception:  # noqa: BLE001 查不到企业就不广播
                firm_id = None
            if firm_id is not None:
                bus.publish(firm_id, {
                    "type": "chat.question", "kind": chain,
                    "goal_id": goal_id, "draft_id": draft_id,
                    "questions": len(ev.get("questions") or []),
                })
        except Exception:  # noqa: BLE001 广播失败不影响对话主流程
            pass
        return
    if ev.get("type") == "error":
        _notify_dialog_issue(
            app_state, chain, error=str(ev.get("error") or ""),
            goal_id=goal_id, project_id=project_id, draft_id=draft_id,
        )
    elif ev.get("type") == "done" and ev.get("truncated"):
        _notify_dialog_issue(
            app_state, chain, kind=dialog_notices.KIND_TRUNCATED,
            goal_id=goal_id, project_id=project_id, draft_id=draft_id,
        )


# ---------- 压缩后退化监控 ----------
# 参考 oh-my-opencode preemptive-compaction-degradation-monitor：
# 压缩后连续多个助手回合没有输出正文（只调工具/只给提问），说明摘要丢关键信息或模型被
# 截短的上下文搞糊涂了；达到阈值时发通知并自动重跑一次手动压缩恢复。
POST_COMPACTION_MONITOR_TURNS = 5
POST_COMPACTION_NO_TEXT_THRESHOLD = 3

_degradation_lock = threading.Lock()
# goal_id -> {"covered_id": int|None, "turns": int, "no_text": int}
_degradation_state: dict[int, dict] = {}


def note_turn_outcome(app_state, goal_id: int, *, has_text: bool) -> bool:
    """记录一个助手回合的产出情况，返回 True 表示检测到压缩后退化需要恢复。

    以持久化摘要的 covered_id 变化识别"刚发生过压缩"：covered_id 变化时重置监控窗口；
    窗口内（最近 ``POST_COMPACTION_MONITOR_TURNS`` 回合）无正文连续达到
    ``POST_COMPACTION_NO_TEXT_THRESHOLD`` 次即触发。窗口走完或出现正常正文均退出监控。
    """
    if goal_id is None:
        return False
    covered_id = None
    try:
        with app_state.session_factory() as db:
            persisted = history_compaction.load_summary(db, "coordinator", goal_id)
            if persisted:
                covered_id = persisted.get("covered_id")
    except Exception:  # noqa: BLE001 摘要读取失败不阻塞监控
        return False
    goal_key = int(goal_id)
    with _degradation_lock:
        state = _degradation_state.get(goal_key)
        if state is not None and state.get("covered_id") != covered_id:
            # 摘要边界变化：刚发生过压缩，重置窗口
            state = None
        if state is None and covered_id is None:
            # 从未有持久化摘要：无从谈起"压缩后"，不监控
            return False
        if state is None:
            if covered_id is None:
                return False
            # 首次观察到持久化摘要：进入监控窗口
            state = {"covered_id": covered_id, "turns": 0, "no_text": 0}
            _degradation_state[goal_key] = state
        state["turns"] = int(state.get("turns", 0)) + 1
        if has_text:
            state["no_text"] = 0
        else:
            state["no_text"] = int(state.get("no_text", 0)) + 1
        if (
            state["no_text"] >= POST_COMPACTION_NO_TEXT_THRESHOLD
            and state["turns"] <= POST_COMPACTION_MONITOR_TURNS
        ):
            _degradation_state.pop(goal_key, None)
            return True
        if state["turns"] > POST_COMPACTION_MONITOR_TURNS:
            _degradation_state.pop(goal_key, None)
    return False


def notify_degradation(app_state, goal_id: int) -> None:
    """压缩后退化通知：单独开会话写用户通知，失败只记日志。"""
    try:
        for attempt in range(3):
            try:
                with app_state.session_factory() as db:
                    goal = db.get(Goal, goal_id) if goal_id else None
                    dialog_notices.notify_degradation(
                        db, goal=goal, user_id=None, firm_id=None,
                    )
                    db.commit()
                    return
            except OperationalError:
                if attempt >= 2:
                    raise
                time.sleep(0.05 * (attempt + 1))
    except Exception:  # noqa: BLE001 通知失败不影响对话主流程
        log.warning("压缩后退化通知写入失败", exc_info=True)




# ---------- SSE ----------
def _turn_error_text(exc: Exception) -> str:
    """把回合内异常转成给用户看的文案：SQLite 写锁超时给出可操作提示，其余保持「内部错误：…」。"""
    msg = str(exc)
    low = msg.lower()
    if "database is locked" in low or "database is busy" in low:
        return (
            "数据库繁忙（SQLite 写锁等待超时），本次操作未完成，请稍后重试；"
            "如果多人同时使用或写入频繁，建议改用 PostgreSQL（设置 ORBIT_DATABASE_URL）。"
        )
    return f"内部错误：{msg}"


def sse_format(ev: dict) -> str:
    return "data: " + json.dumps(ev, ensure_ascii=False) + "\n\n"


def sse_events(rt: TurnRuntime, start: int = 0):
    """从事件日志指定位置回放，然后等待实时事件直到回合结束。"""
    idx = start
    while True:
        with rt.cond:
            while idx >= len(rt.events) and not rt.finished:
                rt.cond.wait(0.25)
            batch = rt.events[idx:]
            ended = rt.finished
        if batch:
            idx += len(batch)
            for ev in batch:
                yield sse_format(ev)
            continue
        if ended:
            return


def sse_response(rt: TurnRuntime) -> StreamingResponse:
    return StreamingResponse(sse_events(rt), media_type="text/event-stream", headers=SSE_HEADERS)


def idle_response() -> StreamingResponse:
    return StreamingResponse(iter([sse_format({"type": "idle"})]), media_type="text/event-stream", headers=SSE_HEADERS)


def _resumed_event() -> dict:
    return {"type": "resumed", "text": RESUMED_TEXT, "created_at": local_str(utcnow()) or ""}


def _interrupted_event() -> dict:
    return {"type": "interrupted", "text": INTERRUPTED_TEXT, "created_at": local_str(utcnow()) or ""}


def _replay_events(app_state, turn_id: int) -> list[dict]:
    return chat_turns.events_for_sse(chat_turns.load_events(app_state.session_factory, turn_id))


def _resumed_stream(rt: TurnRuntime | None, replay: list[dict]):
    yield sse_format(_resumed_event())
    for ev in replay:
        yield sse_format(ev)
    if rt is None:
        yield sse_format({"type": "idle"})
        return
    # 恢复时 hub 的事件日志已用同一批持久化事件播种，从这里继续接实时事件
    yield from sse_events(rt, start=len(replay))


def reconnect_response(app_state, kind: str, target_id: int, *, session_id: int | None = None) -> StreamingResponse:
    """GET stream: replay DB state or return idle when hub has no active turn.

    Coordinator multi-session: hub lookup and latest turn use
    (coordinator, goal_id, session_id) for the given session.
    """
    if kind == "coordinator":
        if session_id is None:
            from app.services import coordinator as coord_svc

            try:
                with app_state.session_factory() as db:
                    goal = db.get(Goal, target_id)
                    if goal is not None:
                        session_id = coord_svc.ensure_default_session(db, goal.id, goal.firm_id).id
                        db.commit()
            except Exception:  # noqa: BLE001
                log.exception("resolve default coordinator session failed (%s)", target_id)
        if session_id is None:
            return idle_response()
        key: tuple = ("coordinator", target_id, session_id)
    else:
        key = (kind, target_id)
    rt = hub.get(key)
    if rt is not None and not rt.is_closed():
        return sse_response(rt)
    turn = chat_turns.latest_turn(app_state.session_factory, kind, target_id, session_id=session_id)
    if turn is None or turn.status in ("done", "error", "stopped"):
        return idle_response()
    if turn.status == "interrupted":
        rt = resume_turn(app_state, turn.id)
        if rt is None:
            return StreamingResponse(
                iter([sse_format(_interrupted_event())]), media_type="text/event-stream", headers=SSE_HEADERS
            )
        replay = _replay_events(app_state, turn.id)
        return StreamingResponse(_resumed_stream(rt, replay), media_type="text/event-stream", headers=SSE_HEADERS)
    # running 但 hub 尚未注册：稍等启动流程投递
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        rt = hub.get(key)
        if rt is not None and not rt.is_closed():
            break
        time.sleep(0.05)
    replay = _replay_events(app_state, turn.id)
    if rt is None:
        return StreamingResponse(_resumed_stream(None, replay), media_type="text/event-stream", headers=SSE_HEADERS)
    return StreamingResponse(_resumed_stream(rt, replay), media_type="text/event-stream", headers=SSE_HEADERS)


# ---------- 回合生成器（后台线程内执行，自建并关闭数据库会话） ----------
def draft_turn(rt: TurnRuntime, ctx: dict, params: dict):
    from app.services import projects as proj_svc

    app_state = ctx["app_state"]
    text = (params.get("text") or "") or (params.get("answer") or "")
    attachments = params.get("attachments") or None
    edit_message_id = params.get("edit_message_id")
    # 先开轮次（草稿编辑重发在这里更新 draft.messages 并校验可编辑），再加载草稿
    # 确保 db2 中的 draft 看到的是 start_turn 提交后的最新消息列表
    try:
        turn = chat_turns.start_turn(
            app_state.session_factory, "draft", ctx["draft_id"], ctx["user_id"], text,
            resume_turn_id=params.get("resume_turn_id"),
            edit_message_id=edit_message_id,
        )
    except Exception as exc:  # noqa: BLE001
        yield {"type": "error", "error": _turn_error_text(exc)}
        return
    with app_state.session_factory() as db2:
        u = db2.get(User, ctx["user_id"])
        d2 = db2.get(ConversationDraft, ctx["draft_id"])
        rec = chat_turns.TurnRecorder(app_state.session_factory, turn.id)
        resume = (
            chat_turns.resume_payload(app_state.session_factory, turn.id, style="draft")
            if params.get("resume_turn_id") else None
        )
        for entry in params.get("queued") or []:
            # 兼容旧格式 (msg_id, text) 与新格式 {"msg_id", "text", "attachments"}
            if isinstance(entry, dict):
                rt.enqueue(str(entry.get("text") or ""), entry.get("msg_id"), entry.get("attachments"))
            else:
                rt.enqueue(str(entry[1] if isinstance(entry, (list, tuple)) else entry))
        try:
            for ev in proj_svc.stream_draft_turn(
                db2, u, d2, text=(params.get("text") or ""), answer=params.get("answer"),
                question_id=params.get("question_id"), settings=ctx.get("settings"), transport=ctx.get("transport"),
                drain=rt.drain_entries, claim_done=rt.claim_done_entries, persist=db2.commit, resume=resume,
                stop_requested=rt.stop_requested, stop_info=rt.stop_info,
                attachments=attachments, app_state=app_state,
                session_factory=app_state.session_factory, turn_id=turn.id,
                message_id=turn.user_message_id, edit_message_id=edit_message_id,
                edit_attachments=params.get("edit_attachments"),
            ):
                # 先提交本轮会话中尚未落库的改动：事件记录使用独立会话，
                # 若本会话仍持有未提交写事务，SQLite 下会与事件写入互相等待（自锁）。
                db2.commit()
                rec.record(ev)
                _note_turn_event(app_state, "draft", ev, draft_id=ctx["draft_id"])
                yield ev
        except HTTPException as exc:
            db2.rollback()
            rec.record({"type": "error", "error": str(exc.detail)})
            rec.finish("error")
            yield {"type": "error", "error": str(exc.detail)}
            return
        except Exception as exc:  # noqa: BLE001
            _notify_dialog_issue(app_state, "draft", error=str(exc), draft_id=ctx["draft_id"])
            db2.rollback()
            rec.record({"type": "error", "error": _turn_error_text(exc)})
            rec.finish("error")
            yield {"type": "error", "error": _turn_error_text(exc)}
            return
        db2.commit()
        rec.finish()


def coordinator_initial_params(goal_id: int, text: str, session_id: int | None = None,
                               attachments: list | None = None, question_id: str | None = None) -> dict:
    """新回合的初始参数：用户消息先在待写列表中登记（按会话），刷新后立即可见。"""
    from app.services import coordinator as coord_svc

    return {
        "text": text,
        "tokens": [coord_svc._pending_add(goal_id, "user", text, session_id=session_id, attachments=attachments)],
        "attachments": attachments or None,
        "question_id": question_id or None,
    }


def _maybe_schedule_precompute(app_state, db, goal_id: int, user, ctx: dict) -> None:
    """回合前判断是否需要后台预生成摘要：历史接近条数阈值且尚无有效摘要时启动。"""
    settings = ctx.get("settings")
    if settings is None or not bool(getattr(settings, "compact_precompute", False)):
        return
    from app.services import coordinator as coord_svc
    from app.services import goals as goal_svc

    try:
        goal = goal_svc.get_owned_goal(db, user, goal_id)
        found = coord_svc.require_agent_client(db, goal.project.owner_id, settings, ctx.get("transport"), role="coordinator")
        if found is None:
            return
        opts = found[2]
        limit = coord_svc.context_budget(
            int(opts["context_tokens"]),
            900 + coord_svc.output_reserve(int(opts.get("max_output_tokens") or 0), 0),
        )
        session_id = ctx.get("session_id")
        default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
        sid = default.id if session_id is None else int(session_id)
        scope_type, scope_id = coord_svc._coordinator_summary_scope(goal.id, sid, default.id)
        history = coord_svc.conversation_history(db, goal, session_id=sid)
        # 只在接近条数上限但还没超时预生成；超限/超预算时本轮压缩会实时处理
        if len(history) < max(12, coord_svc.HISTORY_LIMIT - 8) or len(history) > coord_svc.HISTORY_LIMIT:
            return
        budget = coord_svc.history_budget_for_goal(db, goal, goal.project.owner_id, limit, settings=settings)
        if coord_svc.messages_tokens(history) > budget:
            return
        persisted = history_compaction.load_summary(db, scope_type, scope_id)
        if persisted:
            valid_kind, boundary_idx = history_compaction.resolve_boundary(
                history, persisted.get("covered_id"), str(persisted.get("covered_hash") or ""),
            )
            # 已有有效摘要（预生成或手动压缩）时不再重复预生成
            if valid_kind == "covered" and boundary_idx >= 0:
                return
        coordinator_precompute(app_state, goal.id, {
            "user_id": user.id, "goal_id": goal.id, "session_id": sid,
            "settings": settings, "transport": ctx.get("transport"),
        })
    except Exception:  # noqa: BLE001 预生成判定失败不影响本轮
        return


def coordinator_turn(rt: TurnRuntime, ctx: dict, params: dict):
    from app.services import coordinator as coord_svc

    app_state = ctx["app_state"]
    goal_id = ctx["goal_id"]
    session_id = ctx.get("session_id")
    text = (params.get("text") or "").strip()
    tokens: list[int] = list(params.get("tokens") or [])
    # reuse_message_id：hub 收尾时从排队的持久化消息中取出的首条，复用它而不是再插一条用户消息
    edit_message_id = params.get("edit_message_id") or params.get("reuse_message_id")

    with app_state.session_factory() as db2:
        u = db2.get(User, ctx["user_id"])
        try:
            turn = chat_turns.start_turn(
                app_state.session_factory, "coordinator", goal_id, u.id, text,
                resume_turn_id=params.get("resume_turn_id"),
                edit_message_id=edit_message_id, session_id=session_id,
            )
        except Exception as exc:  # noqa: BLE001
            coord_svc._pending_remove(goal_id, tokens, session_id=session_id)
            yield {"type": "error", "error": _turn_error_text(exc)}
            return
        if tokens:
            coord_svc._pending_remove(goal_id, tokens, session_id=session_id)
            tokens.clear()
        rec = chat_turns.TurnRecorder(app_state.session_factory, turn.id)
        resume = (
            chat_turns.resume_payload(app_state.session_factory, turn.id, style="openai")
            if params.get("resume_turn_id") else None
        )
        for entry in params.get("queued") or []:
            if isinstance(entry, dict):
                rt.enqueue(
                    str(entry.get("text") or ""), entry.get("msg_id"), entry.get("attachments"),
                    entry.get("question_id"),
                )
            elif isinstance(entry, (list, tuple)) and len(entry) == 2:
                msg_id, item = entry
                rt.enqueue(str(item), msg_id if isinstance(msg_id, int) else None)
            else:
                rt.enqueue(str(entry))

        def persist_pairs(pairs) -> None:
            for msg_id, item in pairs:
                chat_turns.mark_queued_sent(
                    app_state.session_factory, "coordinator", goal_id, u.id, item, msg_id,
                    session_id=session_id,
                )

        rt.persist_queued = persist_pairs
        _maybe_schedule_precompute(app_state, db2, goal_id, u, ctx)

        def drain() -> list[str]:
            pairs = rt.drain_with_ids()
            persist_pairs(pairs)
            return [item for _msg_id, item in pairs]

        def claim() -> list[str]:
            pairs = rt.claim_done_with_ids()
            persist_pairs(pairs)
            return [item for _msg_id, item in pairs]

        def drain_entries() -> list[dict]:
            entries = rt.drain_entries()
            persist_pairs([(e["msg_id"], e["text"]) for e in entries])
            return entries

        def claim_entries() -> list[dict]:
            entries = rt.claim_done_entries()
            persist_pairs([(e["msg_id"], e["text"]) for e in entries])
            return entries

        try:
            turn_had_text = False
            for ev in coord_svc.stream_chat(
                db2, u, goal_id, text, settings=ctx.get("settings"), transport=ctx.get("transport"),
                session_factory=app_state.session_factory, drain=drain, claim_done=claim,
                drain_entries=drain_entries, claim_done_entries=claim_entries,
                stop_requested=rt.stop_requested, stop_info=rt.stop_info,
                steer_requested=rt.steer_requested, clear_steer=rt.clear_steer,
                pending_tokens=tokens, pending_snapshot=rt.pending_snapshot,
                # 平台事件/自检触发的无人在场回合不清空用户待回答的问题
                user_message=not ctx.get("notice_ids"),
                save_user_messages=False,
                exclude_message_ids=[turn.user_message_id] if turn.user_message_id else [],
                resume=resume,
                turn_id=turn.id, message_id=turn.user_message_id, session_id=session_id,
                attachments=params.get("attachments") or None, app_state=app_state,
                question_id=params.get("question_id") or None,
            ):
                # 事件用独立会话写入；先提交本会话未落库的改动，避免 SQLite 写事务自锁
                db2.commit()
                rec.record(ev)
                if ev.get("type") == "text" and str(ev.get("text") or "").strip():
                    turn_had_text = True
                _note_turn_event(app_state, "coordinator", ev, goal_id=goal_id)
                yield ev
        except HTTPException as exc:
            db2.rollback()
            coord_svc._pending_remove(goal_id, tokens, session_id=session_id)
            rec.record({"type": "error", "error": str(exc.detail)})
            rec.finish("error")
            yield {"type": "error", "error": str(exc.detail)}
            return
        except LLMError as exc:
            # 上下文预算硬校验等可读错误：直接反馈给前端，不包装成「内部错误」
            _notify_dialog_issue(app_state, "coordinator", error=exc.message, goal_id=goal_id)
            db2.rollback()
            coord_svc._pending_remove(goal_id, tokens, session_id=session_id)
            rec.record({"type": "error", "error": f"Agent 调用失败：{exc.message}"})
            rec.finish("error")
            yield {"type": "error", "error": f"Agent 调用失败：{exc.message}"}
            return
        except Exception as exc:  # noqa: BLE001
            _notify_dialog_issue(app_state, "coordinator", error=str(exc), goal_id=goal_id)
            db2.rollback()
            coord_svc._pending_remove(goal_id, tokens, session_id=session_id)
            rec.record({"type": "error", "error": _turn_error_text(exc)})
            rec.finish("error")
            yield {"type": "error", "error": _turn_error_text(exc)}
            return
        rec.finish()
        # 压缩后退化监控：压缩后窗口内连续多轮无正文时通知并自动重跑一次压缩恢复
        try:
            if note_turn_outcome(app_state, goal_id, has_text=turn_had_text):
                notify_degradation(app_state, goal_id)
                with app_state.session_factory() as rdb:
                    rg = rdb.get(Goal, goal_id)
                    ru = rdb.get(User, ctx["user_id"])
                    if rg is not None and ru is not None:
                        coord_svc.compact_chat(
                            rdb, ru, goal_id, ctx.get("settings"), ctx.get("transport"), from_hub=True,
                        )
                        rdb.commit()
        except Exception:  # noqa: BLE001 恢复失败不影响本轮结果
            log.debug("post-compaction degradation recovery failed", exc_info=True)


_precompute_lock = threading.Lock()
_precompute_running: set[str] = set()


def _coordinator_precompute_try(goal_id: int, session_id: int | None = None) -> bool:
    """后台预生成摘要的并发去重（同一目标/会话同时只跑一个）。"""
    key = f"precompute:coordinator:{goal_id}"
    sub_key = f"{key}:{session_id}" if session_id is not None else key
    with _precompute_lock:
        if key in _precompute_running or sub_key in _precompute_running:
            return False
        _precompute_running.add(key)
        if sub_key != key:
            _precompute_running.add(sub_key)
        return True


def _coordinator_precompute_release(goal_id: int, session_id: int | None = None) -> None:
    key = f"precompute:coordinator:{goal_id}"
    sub_key = f"{key}:{session_id}" if session_id is not None else key
    with _precompute_lock:
        _precompute_running.discard(key)
        _precompute_running.discard(sub_key)


def coordinator_precompute(app_state, goal_id: int, ctx: dict) -> bool:
    """启动协调者后台预生成摘要（独立守护线程，不占用正常对话的 hub，不阻塞本轮）。

    同一目标/会话已有预生成在跑时返回 False；失败静默（下次自动压缩照常实时生成）。
    """
    session_id = ctx.get("session_id")
    if not _coordinator_precompute_try(goal_id, session_id):
        return False

    def run() -> None:
        try:
            _coordinator_precompute(app_state, goal_id, ctx)
        except Exception:  # noqa: BLE001 预生成失败不影响对话
            log.debug("coordinator summary precompute failed", exc_info=True)
        finally:
            _coordinator_precompute_release(goal_id, session_id)

    threading.Thread(
        target=run, daemon=True, name=f"precompute-coordinator-{goal_id}-{session_id}",
    ).start()
    return True


def _coordinator_precompute(app_state, goal_id: int, ctx: dict) -> None:
    """后台预生成协调者滚动摘要：不推送用户可见事件；失败静默（下次压缩照常实时生成）。"""
    from app.services import coordinator as coord_svc
    from app.services import goals as goal_svc

    with app_state.session_factory() as db2:
        u = db2.get(User, ctx["user_id"])
        goal = goal_svc.get_owned_goal(db2, u, goal_id)
        session_id = ctx.get("session_id")
        history = coord_svc.conversation_history(db2, goal, session_id=session_id)
        # 只预生成较老消息的摘要（保留最近 8 条原文）；太短的历史无需预生成
        if len(history) < 16:
            return
        older = history[:-8]
        if len(older) < 4:
            return
        coord_svc.compact_chat(
            db2, u, goal.id, ctx.get("settings"), ctx.get("transport"),
            session_id=session_id, from_hub=True, precompute_older=older,
        )


def coordinator_compact_then_turn(rt: TurnRuntime, ctx: dict, params: dict):
    """协调者手动压缩回合：流式推送摘要，压缩完成后处理压缩期间排队的消息。

    ``compact`` 模式下在 hub 占位，SSE 推送 compaction_delta / compaction /
    compaction_done；压缩期间用户新发的消息进入 rt 排队，压缩完成后取第一条
    作为新的协调者回合（其余重新排队），由 coordinator_turn 在请求模型前带上。
    压缩结束后才排队的消息由 hub 以普通 params 再次调用本函数，转交 coordinator_turn。
    """
    if not params.get("compact"):
        yield from coordinator_turn(rt, ctx, params)
        return
    from app.services import coordinator as coord_svc
    from app.services import goals as goal_svc

    app_state = ctx["app_state"]
    goal_id = ctx["goal_id"]
    event: dict = {}
    with app_state.session_factory() as db2:
        u = db2.get(User, ctx["user_id"])
        try:
            goal = goal_svc.get_owned_goal(db2, u, goal_id)
            session_id = ctx.get("session_id")
            info = coord_svc.compact_chat(
                db2, u, goal.id, ctx.get("settings"), ctx.get("transport"),
                session_id=session_id,
                on_delta=lambda delta: rt.publish({"type": "compaction_delta", "delta": delta}),
                from_hub=True,
            )
            if info.get("compacted"):
                db2.add(AuditLog(
                    firm_id=goal.firm_id, user_id=u.id, action="goal.coordinator.compact",
                    detail={
                        "goal_id": goal.id, "session_id": session_id,
                        "dropped_messages": info.get("dropped_messages"),
                        "kept_messages": info.get("kept_messages"), "covered_id": info.get("covered_id"),
                        "mode": info.get("mode"),
                    },
                ))
                db2.commit()
                event = {
                    "type": "compaction", "manual": True, "compacted": True,
                    # 正文去掉「历史对话摘要（仅供参考…）」固定前后缀：打字机与摘要面板展示一致
                    "summary": history_compaction.summary_body_of(str(info.get("summary") or "")),
                    "compression": info,
                }
            else:
                event = {
                    "type": "compaction", "manual": True, "compacted": False, "summary": "",
                    "message": info.get("message") or "没有可压缩的较早对话", "compression": info,
                }
        except HTTPException as exc:
            db2.rollback()
            yield {"type": "error", "error": str(exc.detail)}
            return
        except LLMError as exc:
            db2.rollback()
            yield {"type": "error", "error": f"对话压缩失败：{exc.message}"}
            return
        except Exception as exc:  # noqa: BLE001
            db2.rollback()
            yield {"type": "error", "error": _turn_error_text(exc)}
            return
    yield event
    if not event.get("compacted"):
        yield {"type": "compaction_done", "compacted": False, "continuing": False}
        yield {"type": "done", "compacted": False, "compression": event.get("compression")}
        return
    pairs = rt.drain_with_ids()
    pending = [(mid, str(text).strip()) for mid, text in pairs if str(text).strip()]
    if not pending:
        yield {"type": "compaction_done", "compacted": True, "continuing": False}
        yield {"type": "done", "compacted": True, "compression": event.get("compression")}
        return
    first_id, first_text = pending[0]
    yield {"type": "compaction_done", "compacted": True, "continuing": True}
    yield {"type": "user_message", "content": first_text}
    yield from coordinator_turn(rt, ctx, {
        "text": first_text,
        "edit_message_id": first_id if isinstance(first_id, int) else None,
        "queued": pending[1:],
        "tokens": [],
    })


def director_initial_params(project_id: int, text: str, goal_id: int | None = None,
                            attachments: list | None = None) -> dict:
    """项目级模型训练专家新回合的初始参数：用户消息先在待写列表中登记，刷新后立即可见。"""
    from app.db.session import get_latest_session_factory
    from app.services import director_review as review_svc
    from app.services import research_director_chat as director_chat

    params = {
        "text": text,
        "tokens": [director_chat._pending_add(project_id, "user", text, attachments=attachments)],
        "goal_id": goal_id,
        "attachments": attachments or None,
    }
    if goal_id is not None:
        # goal_id 指向某个目标（用户指定当前目标 / 平台复盘事件）：本轮 send_coordinator_message
        # 未传 goal_id 时默认发给该目标（包括排队后在 _work 中续跑的后继参数）
        params["default_goal_id"] = goal_id
    # 平台复盘事件：属于复盘目标的正在 running 的复盘行随之回填结果
    sf = get_latest_session_factory() if goal_id is not None else None
    if sf is not None:
        try:
            with sf() as rdb:
                review = review_svc.active_review_for_goal(rdb, project_id, goal_id)
            if review is not None:
                params["review_id"] = review.id
        except Exception:  # noqa: BLE001
            pass
    return params


def director_turn(rt: TurnRuntime, ctx: dict, params: dict):
    from app.models import DirectorReview
    from app.services import director_review
    from app.services import research_director_chat as director_chat

    app_state = ctx["app_state"]
    project_id = ctx["project_id"]
    goal_id = params.get("goal_id") if params.get("goal_id") is not None else ctx.get("goal_id")
    text = (params.get("text") or "").strip()
    tokens: list[int] = list(params.get("tokens") or [])
    review_id = params.get("review_id")
    final_text = ""
    turn_error = ""
    turn_model = ""
    turn_started_at = None

    def _finish_review(turn_id=None, started_at=None) -> None:
        if review_id is None and turn_id is None:
            return
        try:
            director_review.finalize_turn_review(
                app_state.session_factory, project_id=project_id,
                turn_id=turn_id if turn_id is not None else 0, review_id=review_id,
                final_text=final_text, error=turn_error, model=turn_model,
                turn_started_at=started_at or turn_started_at,
            )
        except Exception:  # noqa: BLE001 复盘回填失败不影响对话收尾
            log.exception("finalize director review failed (project %s)", project_id)

    with app_state.session_factory() as db2:
        u = db2.get(User, ctx["user_id"])
        try:
            turn = chat_turns.start_turn(
                app_state.session_factory, "director", project_id, u.id, text,
                resume_turn_id=params.get("resume_turn_id"),
                edit_message_id=params.get("edit_message_id"),
                review_id=int(review_id) if review_id is not None else None,
            )
        except Exception as exc:  # noqa: BLE001
            director_chat._pending_remove(project_id, tokens)
            turn_error = _turn_error_text(exc)
            _finish_review()
            yield {"type": "error", "error": turn_error}
            return
        turn_started_at = turn.started_at or turn.created_at
        if review_id is not None:
            try:
                rrow = db2.get(DirectorReview, int(review_id))
                if rrow is not None and rrow.turn_id is None:
                    rrow.turn_id = turn.id
                    db2.commit()
            except Exception:  # noqa: BLE001
                db2.rollback()
        if tokens:
            director_chat._pending_remove(project_id, tokens)
            tokens.clear()
        rec = chat_turns.TurnRecorder(app_state.session_factory, turn.id)
        resume = (
            chat_turns.resume_payload(app_state.session_factory, turn.id, style="openai")
            if params.get("resume_turn_id") else None
        )
        for entry in params.get("queued") or []:
            if isinstance(entry, dict):
                rt.enqueue(str(entry.get("text") or ""), entry.get("msg_id"), entry.get("attachments"))
            elif isinstance(entry, (list, tuple)) and len(entry) == 2:
                msg_id, item = entry
                rt.enqueue(str(item), msg_id if isinstance(msg_id, int) else None)
            else:
                rt.enqueue(str(entry))

        def persist_pairs(pairs) -> None:
            for msg_id, item in pairs:
                chat_turns.mark_queued_sent(
                    app_state.session_factory, "director", project_id, u.id, item, msg_id,
                )

        rt.persist_queued = persist_pairs

        def drain() -> list[str]:
            pairs = rt.drain_with_ids()
            persist_pairs(pairs)
            return [item for _msg_id, item in pairs]

        def claim() -> list[str]:
            pairs = rt.claim_done_with_ids()
            persist_pairs(pairs)
            return [item for _msg_id, item in pairs]

        def drain_entries() -> list[dict]:
            entries = rt.drain_entries()
            persist_pairs([(e["msg_id"], e["text"]) for e in entries])
            return entries

        def claim_entries() -> list[dict]:
            entries = rt.claim_done_entries()
            persist_pairs([(e["msg_id"], e["text"]) for e in entries])
            return entries

        try:
            for ev in director_chat.stream_chat(
                db2, u, project_id, text, settings=ctx.get("settings"), transport=ctx.get("transport"),
                session_factory=app_state.session_factory, drain=drain, claim_done=claim,
                drain_entries=drain_entries, claim_done_entries=claim_entries,
                stop_requested=rt.stop_requested, stop_info=rt.stop_info,
                pending_tokens=tokens, pending_snapshot=rt.pending_snapshot,
                current_goal_id=goal_id,
                save_user_messages=False,
                exclude_message_ids=[turn.user_message_id] if turn.user_message_id else [],
                resume=resume,
                turn_id=turn.id, message_id=turn.user_message_id,
                attachments=params.get("attachments") or None, app_state=app_state,
                review_id=int(review_id) if review_id is not None else None,
            ):
                # 同上：先结束写事务再记录事件，避免与事件写入互相等待
                db2.commit()
                rec.record(ev)
                _note_turn_event(app_state, "director", ev, project_id=project_id)
                ev_type = str((ev or {}).get("type") or "")
                if ev_type == "done":
                    msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
                    final_text = str(msg.get("content") or final_text or "")
                    if ev.get("stopped"):
                        turn_error = turn_error or "模型训练专家对话已停止"
                elif ev_type == "error":
                    turn_error = str(ev.get("error") or "模型训练专家复盘失败")
                elif ev_type == "stopped":
                    turn_error = turn_error or "模型训练专家对话已停止"
                    msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
                    if not final_text:
                        final_text = str(msg.get("content") or "")
                yield ev
        except HTTPException as exc:
            db2.rollback()
            director_chat._pending_remove(project_id, tokens)
            turn_error = str(exc.detail)
            _finish_review(turn.id, turn_started_at)
            rec.record({"type": "error", "error": str(exc.detail)})
            rec.finish("error")
            yield {"type": "error", "error": str(exc.detail)}
            return
        except LLMError as exc:
            # 上下文预算硬校验等可读错误：直接反馈给前端，不包装成「内部错误」
            _notify_dialog_issue(app_state, "director", error=exc.message, project_id=project_id)
            db2.rollback()
            director_chat._pending_remove(project_id, tokens)
            turn_error = f"Agent 调用失败：{exc.message}"
            _finish_review(turn.id, turn_started_at)
            rec.record({"type": "error", "error": f"Agent 调用失败：{exc.message}"})
            rec.finish("error")
            yield {"type": "error", "error": f"Agent 调用失败：{exc.message}"}
            return
        except Exception as exc:  # noqa: BLE001
            _notify_dialog_issue(app_state, "director", error=str(exc), project_id=project_id)
            db2.rollback()
            director_chat._pending_remove(project_id, tokens)
            turn_error = _turn_error_text(exc)
            _finish_review(turn.id, turn_started_at)
            rec.record({"type": "error", "error": _turn_error_text(exc)})
            rec.finish("error")
            yield {"type": "error", "error": _turn_error_text(exc)}
            return
        _finish_review(turn.id, turn_started_at)
        rec.finish()


# ---------- 重启续跑 ----------
_resume_lock = threading.Lock()


def _default_session(db, goal_id: int, firm_id: int) -> GoalChatSession:
    row = db.scalar(
        select(GoalChatSession).where(
            GoalChatSession.goal_id == goal_id, GoalChatSession.is_default.is_(True)
        ).order_by(GoalChatSession.id).limit(1)
    )
    if row is not None:
        return row
    row = GoalChatSession(firm_id=firm_id, goal_id=goal_id, title="主会话", is_default=True)
    db.add(row)
    db.flush()
    return row


def _resume_ctx(app_state, turn) -> tuple[tuple[str, int], dict, dict] | None:
    """按轮次类型重建投递参数；目标已删除/不再可续跑时返回 None。"""
    with app_state.session_factory() as db:
        if turn.kind == "coordinator":
            goal = db.get(Goal, turn.target_id)
            if goal is None or not (turn.user_text or "").strip():
                return None
            # 重启续跑按轮次的 session_id 恢复会话；旧轮次 session_id=NULL → 默认会话（惰性创建）
            session = None
            if turn.session_id is not None:
                session = db.get(GoalChatSession, turn.session_id)
            if session is None or session.goal_id != goal.id:
                session = _default_session(db, goal.id, goal.firm_id)
            sid = session.id
            db.commit()
            ctx = {
                "app_state": app_state, "user_id": turn.user_id or goal.project.owner_id,
                "goal_id": goal.id, "session_id": sid, "settings": app_state.settings,
                "transport": getattr(app_state, "llm_transport", None),
            }
            params = {
                "text": turn.user_text, "tokens": [], "resume_turn_id": turn.id,
                "queued": [
                    {"msg_id": row.id, "text": row.content or "", "attachments": row.attachments or None}
                    for row in db.scalars(
                        select(GoalChatMessage).where(
                            GoalChatMessage.goal_id == goal.id, GoalChatMessage.status == "queued",
                            or_(GoalChatMessage.session_id == sid, GoalChatMessage.session_id.is_(None)),
                        ).order_by(GoalChatMessage.id)
                    ).all()
                ],
            }
            return ("coordinator", goal.id, sid), ctx, params
        if turn.kind == "director":
            project = db.get(Project, turn.target_id)
            if project is None or not (turn.user_text or "").strip():
                return None
            from app.models import DirectorReview

            # 平台复盘事件轮次（重启续跑）：恢复目标与复盘行，轮次结束时继续回填复盘结果
            review = db.scalar(
                select(DirectorReview).where(
                    DirectorReview.turn_id == turn.id, DirectorReview.status == "running",
                ).order_by(DirectorReview.id.desc()).limit(1)
            )
            resume_goal_id = review.goal_id if review is not None else None
            ctx = {
                "app_state": app_state, "user_id": turn.user_id or project.owner_id,
                "project_id": project.id, "goal_id": resume_goal_id, "settings": app_state.settings,
                "transport": getattr(app_state, "llm_transport", None),
            }
            params = {
                "text": turn.user_text, "tokens": [], "resume_turn_id": turn.id,
                "goal_id": resume_goal_id,
                "review_id": review.id if review is not None else None,
                "queued": [
                    {"msg_id": row.id, "text": row.content or "", "attachments": row.attachments or None}
                    for row in db.scalars(
                        select(ProjectDirectorMessage).where(
                            ProjectDirectorMessage.project_id == project.id,
                            ProjectDirectorMessage.status == "queued",
                        ).order_by(ProjectDirectorMessage.id)
                    ).all()
                ],
            }
            return ("director", project.id), ctx, params
        if turn.kind == "draft":
            draft = db.get(ConversationDraft, turn.target_id)
            if draft is None or draft.status != "draft" or not (turn.user_text or "").strip():
                return None
            ctx = {
                "app_state": app_state, "user_id": turn.user_id or draft.user_id,
                "draft_id": draft.id, "settings": app_state.settings,
                "transport": getattr(app_state, "llm_transport", None),
            }
            params = {
                "text": turn.user_text, "tokens": [], "resume_turn_id": turn.id,
                "queued": [
                    {"msg_id": None, "text": e["text"], "attachments": e.get("attachments")}
                    for e in chat_turns.queued_event_entries(app_state.session_factory, turn.id)
                    if (e.get("text") or "").strip()
                ],
            }
            return ("draft", draft.id), ctx, params
    return None


def resume_turn(app_state, turn_id: int) -> TurnRuntime | None:
    """把一个 interrupted 轮次重新投递到后台；已恢复/不可恢复时返回 None。"""
    with _resume_lock:
        key = None
        try:
            turn = chat_turns.get_turn(app_state.session_factory, turn_id)
        except Exception:  # noqa: BLE001
            log.exception("load interrupted chat turn %s failed", turn_id)
            return None
        if turn is None or turn.status != "interrupted":
            return None
        target = _resume_ctx(app_state, turn)
        if target is None:
            log.info("chat turn %s cannot be resumed (target unavailable)", turn_id)
            return None
        key, ctx, params = target
        rt = hub.get(key)
        if rt is not None and not rt.is_closed():
            return rt
        make_turn = {
            "coordinator": coordinator_turn, "director": director_turn, "draft": draft_turn,
        }[turn.kind]
        try:
            chat_turns.start_turn(
                app_state.session_factory, turn.kind, turn.target_id, turn.user_id or 0, turn.user_text,
                resume_turn_id=turn.id,
                session_id=ctx.get("session_id") if turn.kind == "coordinator" else None,
            )
        except Exception:  # noqa: BLE001
            log.exception("mark chat turn %s running failed", turn_id)
            return None
        seed = _replay_events(app_state, turn.id)
        try:
            rt, action = hub.submit_or_enqueue(key, make_turn, ctx, lambda: params, seed_events=seed)
        except Exception:  # noqa: BLE001
            log.exception("resume chat turn %s failed", turn_id)
            chat_turns.end_turn(app_state.session_factory, turn_id, "interrupted", "续跑投递失败")
            return None
        log.info("resumed chat turn %s (%s %s, %s)", turn_id, turn.kind, turn.target_id, action)
        return rt


def resume_interrupted(app_state) -> int:
    """启动时把所有 interrupted 轮次重新投递到后台，返回成功投递数量。"""
    count = 0
    try:
        turns = chat_turns.interrupted_turns(app_state.session_factory)
    except Exception:  # noqa: BLE001
        log.exception("list interrupted chat turns failed")
        return 0
    for turn in turns:
        try:
            if resume_turn(app_state, turn.id) is not None:
                count += 1
        except Exception:  # noqa: BLE001
            log.exception("resume interrupted chat turn %s failed", turn.id)
    if count:
        log.info("resumed %s interrupted chat turn(s)", count)
    return count
