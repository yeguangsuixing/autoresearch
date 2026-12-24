"""对话回合的后台运行时：单飞（每个草稿 / 目标同时只跑一个回合）、排队用户消息与事件回放。

生成在独立的后台守护线程里执行，与 HTTP 连接解耦：浏览器刷新或关闭页面后回合继续运行并在结束时落库；
重新连接时从事件日志开头回放并继续推送实时事件。回合收尾时原子地关闭并取走排队消息
（``claim_done``），若仍有剩余则由后台线程带着这些消息继续下一轮，保证不丢失用户消息。
"""

import json
import logging
import threading
import time
from collections import deque

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from app.models import ConversationDraft, User
from app.providers.llm import LLMError

log = logging.getLogger("orbit")

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


class TurnRuntime:
    """一次后台对话回合的状态：事件日志（带顺序）、排队中的用户消息、结束标记与条件变量。"""

    def __init__(self, key: tuple[str, int]):
        self.key = key
        self.cond = threading.Condition()
        self.events: list[dict] = []
        self.pending: deque[str] = deque()
        self.closed = False
        self.finished = False
        self.worker_done = threading.Event()
        self.stop = threading.Event()
        self._stop_info: dict = {}

    # ----- 事件 -----
    def publish(self, ev: dict) -> None:
        with self.cond:
            self.events.append(ev)
            self.cond.notify_all()

    # ----- 排队用户消息 -----
    def is_closed(self) -> bool:
        return self.closed

    def enqueue(self, text: str) -> tuple[bool, int]:
        with self.cond:
            if self.closed:
                return False, 0
            self.pending.append(text)
            return True, len(self.pending)

    def drain(self) -> list[str]:
        """取走当前排队的全部用户消息（回合继续，仍可继续排队）。"""
        with self.cond:
            items = list(self.pending)
            self.pending.clear()
            return items

    def claim_done(self) -> list[str]:
        """回合将要结束：有排队消息则取出（回合继续），否则关闭以拒绝新的排队消息。"""
        with self.cond:
            if self.stop.is_set():
                self.pending.clear()
                self.closed = True
                return []
            if self.pending:
                items = list(self.pending)
                self.pending.clear()
                return items
            self.closed = True
            return []

    def prepend(self, items: list[str]) -> None:
        with self.cond:
            self.pending.extendleft(reversed(items))

    def pending_snapshot(self) -> list[str]:
        with self.cond:
            return list(self.pending)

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

    def enqueue(self, key: tuple[str, int], text: str) -> tuple[bool, int]:
        """排队一条用户消息；没有进行中的回合时返回 (False, 0) 且不排队。"""
        rt = self.get(key)
        if rt is None:
            return False, 0
        return rt.enqueue(text)

    def submit_or_enqueue(self, key: tuple[str, int], make_turn, ctx: dict, make_initial_params,
                          *, enqueue_text: str | None = None) -> tuple[TurnRuntime, str]:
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
                    self._active[key] = rt
                    spawn = True
                else:
                    spawn = False
            if spawn:
                self._spawn(rt, make_turn, ctx, params)
                return rt, "created"
            if not rt.is_closed():
                if enqueue_text:
                    ok, _n = rt.enqueue(enqueue_text)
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

        threading.Thread(target=run, daemon=True, name=f"chat-{rt.key[0]}-{rt.key[1]}").start()

    def _work(self, rt: TurnRuntime, make_turn, ctx: dict, params: dict) -> None:
        while True:
            try:
                for ev in make_turn(rt, ctx, params):
                    rt.publish(ev)
            except Exception as exc:  # noqa: BLE001
                log.exception("chat turn %s failed", rt.key)
                rt.publish({"type": "error", "error": f"内部错误：{exc}"})
            leftovers = rt.claim_done()
            if not leftovers:
                return
            params = {"text": leftovers[0], "answer": None, "question_id": None}
            if leftovers[1:]:
                rt.prepend(leftovers[1:])


hub = ChatRuntimeHub()


# ---------- SSE ----------
def sse_format(ev: dict) -> str:
    return "data: " + json.dumps(ev, ensure_ascii=False) + "\n\n"


def sse_events(rt: TurnRuntime):
    """从事件日志开头回放，然后等待实时事件直到回合结束。客户端断开只会停止读取，不影响后台回合。"""
    idx = 0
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


# ---------- 回合生成器（后台线程内执行，自建并关闭数据库会话） ----------
def draft_turn(rt: TurnRuntime, ctx: dict, params: dict):
    from app.services import projects as proj_svc

    app_state = ctx["app_state"]
    with app_state.session_factory() as db2:
        u = db2.get(User, ctx["user_id"])
        d2 = db2.get(ConversationDraft, ctx["draft_id"])
        try:
            for ev in proj_svc.stream_draft_turn(
                db2, u, d2, text=(params.get("text") or ""), answer=params.get("answer"),
                question_id=params.get("question_id"), settings=ctx.get("settings"), transport=ctx.get("transport"),
                drain=rt.drain, claim_done=rt.claim_done, persist=db2.commit,
            ):
                yield ev
        except HTTPException as exc:
            db2.rollback()
            yield {"type": "error", "error": str(exc.detail)}
            return
        except Exception as exc:  # noqa: BLE001
            db2.rollback()
            yield {"type": "error", "error": f"内部错误：{exc}"}
            return
        db2.commit()


def coordinator_initial_params(goal_id: int, text: str) -> dict:
    """新回合的初始参数：用户消息先在待写列表中登记，刷新后立即可见。"""
    from app.services import coordinator as coord_svc

    return {"text": text, "tokens": [coord_svc._pending_add(goal_id, "user", text)]}


def coordinator_turn(rt: TurnRuntime, ctx: dict, params: dict):
    from app.services import coordinator as coord_svc

    app_state = ctx["app_state"]
    goal_id = ctx["goal_id"]
    text = (params.get("text") or "").strip()
    tokens: list[int] = list(params.get("tokens") or [])
    if text and not tokens:
        tokens.append(coord_svc._pending_add(goal_id, "user", text))

    def drain() -> list[str]:
        items = rt.drain()
        for t in items:
            tokens.append(coord_svc._pending_add(goal_id, "user", t))
        return items

    with app_state.session_factory() as db2:
        u = db2.get(User, ctx["user_id"])
        try:
            for ev in coord_svc.stream_chat(
                db2, u, goal_id, text, settings=ctx.get("settings"), transport=ctx.get("transport"),
                session_factory=app_state.session_factory, drain=drain, claim_done=rt.claim_done,
                stop_requested=rt.stop_requested, stop_info=rt.stop_info,
                pending_tokens=tokens, pending_snapshot=rt.pending_snapshot,
                # 平台事件/自检触发的无人在场回合不清空用户待回答的问题
                user_message=not ctx.get("notice_ids"),
            ):
                yield ev
        except HTTPException as exc:
            db2.rollback()
            coord_svc._pending_remove(goal_id, tokens)
            yield {"type": "error", "error": str(exc.detail)}
            return
        except LLMError as exc:
            # 上下文预算硬校验等可读错误：直接反馈给前端，不包装成「内部错误」
            db2.rollback()
            coord_svc._pending_remove(goal_id, tokens)
            yield {"type": "error", "error": f"Agent 调用失败：{exc.message}"}
            return
        except Exception as exc:  # noqa: BLE001
            db2.rollback()
            coord_svc._pending_remove(goal_id, tokens)
            yield {"type": "error", "error": f"内部错误：{exc}"}
            return


def director_initial_params(project_id: int, text: str, goal_id: int | None = None) -> dict:
    """项目级模型训练专家新回合的初始参数：用户消息先在待写列表中登记，刷新后立即可见。"""
    from app.services import research_director_chat as director_chat

    return {
        "text": text,
        "tokens": [director_chat._pending_add(project_id, "user", text)],
        "goal_id": goal_id,
    }


def director_turn(rt: TurnRuntime, ctx: dict, params: dict):
    from app.services import research_director_chat as director_chat

    app_state = ctx["app_state"]
    project_id = ctx["project_id"]
    goal_id = params.get("goal_id") if params.get("goal_id") is not None else ctx.get("goal_id")
    text = (params.get("text") or "").strip()
    tokens: list[int] = list(params.get("tokens") or [])
    if text and not tokens:
        tokens.append(director_chat._pending_add(project_id, "user", text))

    def drain() -> list[str]:
        items = rt.drain()
        for t in items:
            tokens.append(director_chat._pending_add(project_id, "user", t))
        return items

    with app_state.session_factory() as db2:
        u = db2.get(User, ctx["user_id"])
        try:
            for ev in director_chat.stream_chat(
                db2, u, project_id, text, settings=ctx.get("settings"), transport=ctx.get("transport"),
                session_factory=app_state.session_factory, drain=drain, claim_done=rt.claim_done,
                pending_tokens=tokens, pending_snapshot=rt.pending_snapshot,
                current_goal_id=goal_id,
            ):
                yield ev
        except HTTPException as exc:
            db2.rollback()
            director_chat._pending_remove(project_id, tokens)
            yield {"type": "error", "error": str(exc.detail)}
            return
        except LLMError as exc:
            # 上下文预算硬校验等可读错误：直接反馈给前端，不包装成「内部错误」
            db2.rollback()
            director_chat._pending_remove(project_id, tokens)
            yield {"type": "error", "error": f"Agent 调用失败：{exc.message}"}
            return
        except Exception as exc:  # noqa: BLE001
            db2.rollback()
            director_chat._pending_remove(project_id, tokens)
            yield {"type": "error", "error": f"内部错误：{exc}"}
            return
