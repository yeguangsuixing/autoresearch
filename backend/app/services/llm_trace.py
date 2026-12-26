"""显式 LLM 请求日志：记录每次模型 HTTP 尝试的请求体、响应、耗时与提示词出处。

- ``RequestRecorder``：作为 ``LLMClient.chat / chat_stream`` 的 ``observer`` 回调，把
  attempt_start / attempt_end / attempt_error 事件写入 ``llm_request_logs``。每次写入
  使用独立短事务（优先 ``session_factory()``，否则复用传入的 ``db`` 并提交），遇到
  SQLite 锁冲突最多重试 3 次；任何异常只记日志，绝不影响模型请求与对话主流程。
- ``MemoryRecorder``：用于写库前目标行尚不存在的场景，把事件缓存在
  内存，待目标落库后由 ``replay_memory_trace`` 一次写入。
- ``list_requests`` / ``latest_turn_requests``：按作用域 / 消息 / 轮次读取日志。
- prompt segment 构造器：解释送入模型的每一部分提示词来自哪里。
"""

from __future__ import annotations

import json
import logging
import threading
import time

from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db.base import local_str, utcnow
from app.models import ChatTurn, LLMRequestLog
from app.providers.llm import content_text, redact_headers, sanitize_payload_for_log  # noqa: F401  对外导出，便于测试与调用方脱敏

log = logging.getLogger("orbit")

SEGMENT_TEXT_LIMIT = 4000
EMPTY_SEGMENT_TEXT = "（空）"
EMPTY_SEGMENT = "（空）"

_SCOPE_TO_TURN_KIND = {"coordinator": "coordinator", "director": "director", "draft": "draft"}
EXPERIMENT_AGENT_SCOPE = "experiment_agent"
DRAFT_SCOPE = "draft"
SUBAGENT_SCOPE = "subagent"


def session_factory_for(db):
    """基于现有 Session 的 engine 构造独立 Session 工厂（请求日志用独立短事务写入）。"""
    if db is None:
        return None
    try:
        bind = db.get_bind()
        engine = getattr(bind, "engine", bind)
        return lambda: Session(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    except Exception:  # noqa: BLE001
        return None


def _jsonable(value):
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return {}


def _clip_text(text: str, limit: int = SEGMENT_TEXT_LIMIT) -> str:
    text = str(text or "")
    if len(text) <= limit:
        return text
    return text[:limit] + "\n…（已截断）"


def _is_empty_value(value) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) == 0
    return False


def _pretty_json(value) -> str:
    if _is_empty_value(value):
        return EMPTY_SEGMENT_TEXT
    if isinstance(value, str):
        return value
    try:
        text = json.dumps(value, ensure_ascii=False, indent=2, default=str)
    except Exception:  # noqa: BLE001
        text = str(value)
    return _clip_text(text)


def _segment(key: str, label: str, source: str, message_index, text: str, empty: bool, note: str) -> dict:
    return {
        "key": key,
        "label": label,
        "source": source,
        "message_index": message_index,
        "text": text,
        "empty": bool(empty),
        "note": note,
    }


# ---------- 请求记录器 ----------
class RequestRecorder:
    """把 LLMClient 的 observer 事件写成 ``LLMRequestLog`` 行。"""

    def __init__(
        self, session_factory=None, db=None, *, firm_id=None, scope_type: str, scope_id: int | None,
        kind: str = "chat", message_id: int | None = None, turn_id: int | None = None,
        round_no: int = 1, prompt_segments=None, model: str = "", provider: str = "",
        base_url: str = "", commit: bool = True, attempt_base: int = 0, user_id: int | None = None,
        tool_name: str | None = None,
    ):
        self.session_factory = session_factory
        self.db = db
        self.firm_id = firm_id
        self.user_id = user_id
        self.tool_name = (str(tool_name)[:120] if tool_name else None)
        self.scope_type = str(scope_type or "")
        self.scope_id = scope_id
        self.kind = str(kind or "chat")
        self.message_id = message_id
        self.turn_id = turn_id
        self.round_no = int(round_no or 1)
        self.prompt_segments = _jsonable(prompt_segments or [])
        self.model = str(model or "")[:120]
        self.provider = str(provider or "")[:60]
        self.base_url = str(base_url or "")[:300]
        self.commit = bool(commit)
        # attempt_base：同一轮内多次独立调用（如草稿对话上下文超限后的重建重试）时，
        # 后续调用的 attempt_no 从 base+1 开始编号，保证 (round_no, attempt_no) 连续不重复。
        self.attempt_base = max(0, int(attempt_base or 0))
        self._rows: dict[int, int] = {}
        self._last_payload: dict = {}
        self._lock = threading.Lock()

    # ----- 写入 -----
    def _write(self, fn):
        if self.session_factory is None and self.db is None:
            return None
        for attempt in range(3):
            try:
                if self.session_factory is not None:
                    with self.session_factory() as db:
                        result = fn(db)
                        if self.commit:
                            db.commit()
                        else:
                            db.flush()
                        return result
                result = fn(self.db)
                if self.commit:
                    self.db.commit()
                else:
                    self.db.flush()
                return result
            except OperationalError as exc:
                msg = str(exc).lower()
                self._safe_rollback()
                if attempt < 2 and ("locked" in msg or "busy" in msg):
                    time.sleep(0.05 * (attempt + 1))
                    continue
                log.warning("write llm request log failed (scope %s:%s)", self.scope_type, self.scope_id, exc_info=True)
                return None
            except Exception:  # noqa: BLE001 日志写入失败绝不影响主流程
                self._safe_rollback()
                log.warning("write llm request log failed (scope %s:%s)", self.scope_type, self.scope_id, exc_info=True)
                return None
        return None

    def _safe_rollback(self) -> None:
        if self.session_factory is not None or self.db is None:
            return
        try:
            self.db.rollback()
        except Exception:  # noqa: BLE001
            pass

    def _on_start(self, data: dict) -> None:
        if self.scope_id is None:
            return
        raw_attempt = int(data.get("attempt") or 1)
        attempt = raw_attempt + self.attempt_base
        payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
        headers = data.get("headers") if isinstance(data.get("headers"), dict) else {}
        now = utcnow()
        with self._lock:
            self._last_payload = payload

        def write(db):
            row = LLMRequestLog(
                firm_id=self.firm_id,
                scope_type=self.scope_type[:30],
                scope_id=int(self.scope_id),
                kind=self.kind[:30],
                message_id=self.message_id,
                turn_id=self.turn_id,
                round_no=self.round_no,
                attempt_no=attempt,
                status="running",
                model=str(data.get("model") or self.model)[:120],
                provider=self.provider,
                base_url=self.base_url,
                request_url=str(data.get("url") or "")[:500],
                request_headers=redact_headers(_jsonable(headers)),
                request_body=_jsonable(sanitize_payload_for_log(payload)),
                prompt_segments=self.prompt_segments,
                response_body=None,
                error="",
                duration_ms=0,
                created_at=now,
                updated_at=now,
            )
            db.add(row)
            db.flush()
            return row.id

        row_id = self._write(write)
        if row_id is not None:
            with self._lock:
                self._rows[raw_attempt] = int(row_id)

    def _row_id(self, data: dict) -> int | None:
        attempt = int(data.get("attempt") or 1)
        with self._lock:
            return self._rows.get(attempt)

    def _on_end(self, data: dict) -> None:
        row_id = self._row_id(data)
        if row_id is None:
            return
        response = data.get("response") if data.get("response") is not None else {}
        duration = int(data.get("duration_ms") or 0)

        # token 用量账本：从响应提取 usage，上游未返回时基于请求体本地估算
        from app.services import usage_ledger

        usage = usage_ledger.extract_usage(response)
        try:
            if not usage and self._session_factory_for_estimate() is not None:
                body = data.get("payload")
                body = body if isinstance(body, dict) else self._last_payload
                msgs = (body or {}).get("messages") or []
                text = str(response.get("content") or "") if isinstance(response, dict) else ""
                usage = usage_ledger.estimate_usage(msgs, text)
        except Exception:  # noqa: BLE001 估算失败不影响日志
            usage = {}

        def write(db):
            row = db.get(LLMRequestLog, row_id)
            if row is None:
                return None
            row.status = "success"
            row.response_body = _jsonable(response)
            row.duration_ms = duration
            row.error = ""
            row.updated_at = utcnow()
            return row

        self._write(write)
        # 用量账本写入：独立事务，失败只记日志（在 row 写入成功后执行以获得 message/turn 上下文）
        if usage:
            try:
                if self.session_factory is not None:
                    with self.session_factory() as udb:
                        usage_ledger.record_usage(
                            udb, None,
                            firm_id=self.firm_id, user_id=self.user_id,
                            scope_type=self.scope_type, scope_id=self.scope_id,
                            kind=self.kind, model=(response.get("model") if isinstance(response, dict) else "") or data.get("model") or self.model,
                            provider=self.provider, base_url=self.base_url,
                            tool_name=self.tool_name,
                            message_id=self.message_id, turn_id=self.turn_id,
                            attempt_no=int(data.get("attempt") or 1) + self.attempt_base,
                            status="success", usage=usage, duration_ms=duration,
                        )
                        udb.commit()
                elif self.db is not None:
                    usage_ledger.record_usage(
                        self.db, None,
                        firm_id=self.firm_id, user_id=self.user_id,
                        scope_type=self.scope_type, scope_id=self.scope_id,
                        kind=self.kind, model=(response.get("model") if isinstance(response, dict) else "") or data.get("model") or self.model,
                        provider=self.provider, base_url=self.base_url,
                        tool_name=self.tool_name,
                        message_id=self.message_id, turn_id=self.turn_id,
                        attempt_no=int(data.get("attempt") or 1) + self.attempt_base,
                        status="success", usage=usage, duration_ms=duration,
                    )
                    self.db.commit()
            except Exception:  # noqa: BLE001
                log.warning("token usage ledger write failed", exc_info=True)

    def _session_factory_for_estimate(self):
        return self.session_factory or (self.db and session_factory_for(self.db)) or None

    def _on_error(self, data: dict) -> None:
        row_id = self._row_id(data)
        if row_id is None:
            return
        duration = int(data.get("duration_ms") or 0)
        error_text = str(data.get("error") or "")[:4000]
        response = {"partial": bool(data.get("partial", False)), "status": data.get("status")}

        def write(db):
            row = db.get(LLMRequestLog, row_id)
            if row is None:
                return None
            row.status = "error"
            row.error = error_text
            row.response_body = _jsonable(response)
            row.duration_ms = duration
            row.updated_at = utcnow()
            return True

        self._write(write)

    def set_prompt_segments(self, prompt_segments) -> None:
        """在请求真正发出前补充/更新提示词分段（如压缩请求在构造摘要提示词后才可知）。"""
        try:
            self.prompt_segments = _jsonable(prompt_segments or [])
        except Exception:  # noqa: BLE001
            pass

    def set_message_id(self, message_id: int | None) -> None:
        """把本记录器归属的消息 id 绑定到 ``message_id`` 并回写已写入的行。

        用于子 Agent：事件在模型响应之后才追加，回合对应的「请求目标事件」seq 只有在
        追加事件时才知道。之后再发起的 HTTP 尝试会直接带上新 message_id；此前已写入的
        running / success / error 行按本记录器的行 id 原地 UPDATE。异常只记日志。
        """
        try:
            value = int(message_id) if message_id is not None else None
        except (TypeError, ValueError):
            return
        self.message_id = value
        if value is None:
            return
        with self._lock:
            row_ids = [int(i) for i in self._rows.values() if i is not None]
        if not row_ids:
            return

        def write(db):
            db.execute(
                update(LLMRequestLog)
                .where(LLMRequestLog.id.in_(row_ids))
                .values(message_id=value, updated_at=utcnow())
            )
            return True

        self._write(write)

    def observer(self, event: str, data: dict) -> None:
        """LLMClient 观测回调入口；内部任何异常都不外抛。"""
        try:
            if not isinstance(data, dict):
                return
            if event == "attempt_start":
                self._on_start(data)
            elif event == "attempt_end":
                self._on_end(data)
            elif event == "attempt_error":
                self._on_error(data)
        except Exception:  # noqa: BLE001
            log.warning("llm trace observer failed (%s)", event, exc_info=True)


class MemoryRecorder:
    """内存缓冲版观测器：目标尚未落库时暂存事件，稍后由 replay_memory_trace 写入。"""

    def __init__(self, *, prompt_segments=None, model: str = "", provider: str = "", base_url: str = ""):
        self.prompt_segments = _jsonable(prompt_segments or [])
        self.model = str(model or "")
        self.provider = str(provider or "")
        self.base_url = str(base_url or "")
        self.events: list[dict] = []
        self._lock = threading.Lock()

    def observer(self, event: str, data: dict) -> None:
        try:
            item = {"event": str(event), "data": _jsonable(data if isinstance(data, dict) else {})}
            with self._lock:
                self.events.append(item)
        except Exception:  # noqa: BLE001
            pass

    def as_trace(self) -> dict:
        with self._lock:
            events = [dict(e) for e in self.events]
        return {
            "events": events,
            "prompt_segments": list(self.prompt_segments or []),
            "model": self.model,
            "provider": self.provider,
            "base_url": self.base_url,
        }


def replay_memory_trace(
    trace: dict | None, *, session_factory=None, db=None, firm_id=None, scope_type: str,
    scope_id: int | None, kind: str = "chat", message_id: int | None = None,
    turn_id: int | None = None, round_no: int = 1, commit: bool = True,
) -> int:
    """把 MemoryRecorder 缓存的事件按原顺序写入 ``llm_request_logs``，返回写入的请求数。"""
    if not isinstance(trace, dict) or not scope_id:
        return 0
    rec = RequestRecorder(
        session_factory, db, firm_id=firm_id, scope_type=scope_type, scope_id=scope_id, kind=kind,
        message_id=message_id, turn_id=turn_id, round_no=round_no,
        prompt_segments=trace.get("prompt_segments") or [], model=trace.get("model") or "",
        provider=trace.get("provider") or "", base_url=trace.get("base_url") or "", commit=commit,
    )
    for item in trace.get("events") or []:
        if isinstance(item, dict):
            rec.observer(str(item.get("event") or ""), item.get("data") or {})
    return len(rec._rows)


# ---------- 查询 ----------
def _dto(row: LLMRequestLog) -> dict:
    return {
        "id": row.id,
        "kind": row.kind or "",
        "message_id": row.message_id,
        "turn_id": row.turn_id,
        "round_no": int(row.round_no or 1),
        "attempt_no": int(row.attempt_no or 1),
        "status": row.status or "",
        "model": row.model or "",
        "provider": row.provider or "",
        "base_url": row.base_url or "",
        "request_url": row.request_url or "",
        "request_headers": row.request_headers if row.request_headers is not None else {},
        "request_body": row.request_body if row.request_body is not None else {},
        "prompt_segments": row.prompt_segments if row.prompt_segments is not None else [],
        "response_body": row.response_body if row.response_body is not None else {},
        "error": row.error or "",
        "duration_ms": int(row.duration_ms or 0),
        "created_at": local_str(row.created_at) or "",
    }


def list_requests(
    db, *, scope_type: str, scope_id: int, kind: str | None = None,
    message_id: int | None = None, turn_id: int | None = None,
) -> list[dict]:
    """查询某作用域下的请求日志，按 (round_no, attempt_no, id) 排序。"""
    if db is None or not scope_type or scope_id is None:
        return []
    try:
        stmt = select(LLMRequestLog).where(
            LLMRequestLog.scope_type == str(scope_type), LLMRequestLog.scope_id == int(scope_id),
        )
        if kind:
            stmt = stmt.where(LLMRequestLog.kind == str(kind))
        if message_id is not None:
            stmt = stmt.where(LLMRequestLog.message_id == int(message_id))
        if turn_id is not None:
            stmt = stmt.where(LLMRequestLog.turn_id == int(turn_id))
        stmt = stmt.order_by(LLMRequestLog.round_no, LLMRequestLog.attempt_no, LLMRequestLog.id)
        rows = db.scalars(stmt).all()
        return [_dto(r) for r in rows]
    except Exception:  # noqa: BLE001 日志读取失败按空结果处理
        log.warning("list llm request logs failed (%s %s)", scope_type, scope_id, exc_info=True)
        return []


def latest_turn_requests(db, *, scope_type: str, scope_id: int, kind: str = "chat") -> dict:
    """最新一轮对话的请求日志：先找最新 ChatTurn，再按其 turn_id 取日志；不存在时回退到最新日志。"""
    if db is None or not scope_type or scope_id is None:
        return {"turn_id": None, "message_id": None, "requests": []}
    turn_kind = _SCOPE_TO_TURN_KIND.get(str(scope_type))
    turn = None
    try:
        if turn_kind:
            turn = db.scalar(
                select(ChatTurn)
                .where(ChatTurn.kind == turn_kind, ChatTurn.target_id == int(scope_id))
                .order_by(ChatTurn.id.desc())
                .limit(1)
            )
    except Exception:  # noqa: BLE001
        turn = None
    if turn is not None:
        requests = list_requests(db, scope_type=scope_type, scope_id=scope_id, kind=kind, turn_id=turn.id)
        return {"turn_id": turn.id, "message_id": turn.user_message_id, "requests": requests}
    fallback_turn_id = None
    try:
        fallback_turn_id = db.scalar(
            select(LLMRequestLog.turn_id)
            .where(
                LLMRequestLog.scope_type == str(scope_type),
                LLMRequestLog.scope_id == int(scope_id),
                LLMRequestLog.kind == str(kind),
                LLMRequestLog.turn_id.isnot(None),
            )
            .order_by(LLMRequestLog.id.desc())
            .limit(1)
        )
    except Exception:  # noqa: BLE001
        fallback_turn_id = None
    if fallback_turn_id is not None:
        requests = list_requests(db, scope_type=scope_type, scope_id=scope_id, kind=kind, turn_id=fallback_turn_id)
        return {"turn_id": fallback_turn_id, "message_id": None, "requests": requests}
    return {"turn_id": None, "message_id": None, "requests": []}


# ---------- 提示词分段出处 ----------
COORDINATOR_CONTEXT_SECTIONS = [
    ("goal", "目标信息", "目标", "来自目标的最新状态信息"),
    ("guidance", "约束限制", None, "来自目标的约束限制"),
    ("strategy", "研究战略（模型训练专家，只读）", "模型训练专家战略", "项目级模型训练专家生成的研究战略（只读）"),
    ("plan", "本目标计划（协调者维护）", "本目标计划", "协调者维护的本目标计划"),
    ("in_progress", "在途实验", "在途实验", "当前正在运行的实验"),
    ("recent", "最近完成实验", "最近完成", "最近完成实验的明细"),
    ("history_summary", "全部历史实验总结", "全部历史实验总结", "全部已完成实验的经验总结"),
    ("knowledge", "知识库（最新）", "知识库（最新）", "最新知识条目"),
    ("logs", "最新日志", "最新日志", "目标最新日志"),
    ("environment", "运行环境", "环境", "训练环境与测试环境信息"),
    ("last_stop", "最近一次用户停止", "最近一次用户停止", "用户最近一次停止本轮的原因"),
]
_COORDINATOR_HANDLED_KEYS = {src for _key, _label, src, _note in COORDINATOR_CONTEXT_SECTIONS if src}


def _tool_summary_lines(tools) -> list[str]:
    lines: list[str] = []
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        fn = tool.get("function") if isinstance(tool.get("function"), dict) else tool
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        desc = str(fn.get("description") or "").strip().replace("\n", " ")
        if len(desc) > 300:
            desc = desc[:300] + "…"
        lines.append(f"- {name}: {desc}" if desc else f"- {name}")
    return lines


def build_coordinator_prompt_segments(
    *, messages: list[dict], system_text: str, ctx: dict | None, tools=None, history=None,
    compaction_summary: str = "", initial_count: int | None = None, resume_hint: str = "",
) -> list[dict]:
    """构造协调者本轮提示词各部分的来源说明（与请求体中的实际内容对应）。"""
    ctx = ctx if isinstance(ctx, dict) else {}
    segments: list[dict] = []
    msg_list = [m for m in (messages or []) if isinstance(m, dict)]
    system_text = str(system_text or "")
    segments.append(_segment(
        "system_prompt", "System Prompt（系统提示词）", "system_prompt", 0, system_text,
        not system_text.strip(), "来自个人 Agent 设置的系统规则与场景模板",
    ))

    goal_ctx = ctx.get("目标") if isinstance(ctx.get("目标"), dict) else {}
    for key, label, src_key, note in COORDINATOR_CONTEXT_SECTIONS:
        if key == "guidance":
            value = goal_ctx.get("人工指导") if isinstance(goal_ctx, dict) else ""
            text = str(value or "").strip()
            segments.append(_segment(
                "guidance", label, "context", 1, text if text else EMPTY_SEGMENT_TEXT,
                not text, note,
            ))
            continue
        if src_key is None:
            continue
        if key == "last_stop" and src_key not in ctx:
            continue
        value = ctx.get(src_key)
        empty = _is_empty_value(value)
        segments.append(_segment(key, label, "context", 1, _pretty_json(value), empty, note))

    remaining = {k: v for k, v in ctx.items() if k not in _COORDINATOR_HANDLED_KEYS}
    if remaining:
        segments.append(_segment(
            "context_other", "其他上下文", "context", 1, _pretty_json(remaining),
            _is_empty_value(remaining), "上下文中未归类的其余字段",
        ))

    summary_text = str(compaction_summary or "").strip()
    segments.append(_segment(
        "compaction_summary", "历史对话压缩摘要", "compaction", None,
        summary_text if summary_text else EMPTY_SEGMENT_TEXT, not summary_text,
        "较早消息已被压缩为摘要",
    ))

    history_list = [m for m in (history or []) if isinstance(m, dict)]
    history_lines: list[str] = []
    for msg in history_list:
        role = str(msg.get("role") or "user")
        content = content_text(msg.get("content")).replace("\n", " ").strip()
        if len(content) > 500:
            content = content[:500] + "…"
        history_lines.append(f"{role}: {content}")
    history_text = _clip_text("\n".join(history_lines)) if history_lines else EMPTY_SEGMENT_TEXT
    segments.append(_segment(
        "history", "历史对话", "history", None, history_text, not history_lines,
        f"共 {len(history_list)} 条历史消息，见请求体 messages",
    ))

    hint_text = str(resume_hint or "").strip()
    hint_index = None
    if hint_text:
        for idx in range(len(msg_list) - 1, -1, -1):
            if (
                str(msg_list[idx].get("role") or "") == "user"
                and content_text(msg_list[idx].get("content")) == hint_text
            ):
                hint_index = idx
                break
    segments.append(_segment(
        "resume_hint", "续跑提示（平台通知）", "user", hint_index,
        _clip_text(hint_text) if hint_text else EMPTY_SEGMENT_TEXT, not hint_text,
        "服务重启后续跑注入的平台通知：说明这是重启恢复会话并列出注意事项（正常执行为空）",
    ))

    user_index = None
    user_text = ""
    for idx in range(len(msg_list) - 1, -1, -1):
        if str(msg_list[idx].get("role") or "") != "user":
            continue
        if hint_index is not None and idx == hint_index:
            continue
        user_index = idx
        user_text = content_text(msg_list[idx].get("content"))
        break
    segments.append(_segment(
        "user_message", "本轮用户消息", "user", user_index, user_text,
        not user_text.strip(), "用户在界面输入的本轮消息",
    ))

    tool_lines = _tool_summary_lines(tools)
    tool_count = len(tool_lines)
    segments.append(_segment(
        "tools", "Tool 定义", "tools", None,
        _clip_text("\n".join(tool_lines)) if tool_lines else EMPTY_SEGMENT_TEXT,
        not tool_lines, f"共 {tool_count} 个工具，完整 JSON Schema 见请求体 tools",
    ))

    if initial_count is not None and len(msg_list) > int(initial_count):
        appended = [
            m for m in msg_list[int(initial_count):]
            if str(m.get("role") or "") == "tool"
        ]
        if appended:
            result_lines: list[str] = []
            for msg in appended:
                name = str(msg.get("name") or "tool")
                content = content_text(msg.get("content")).replace("\n", " ").strip()
                if len(content) > 600:
                    content = content[:600] + "…"
                result_lines.append(f"- {name}: {content}")
            segments.append(_segment(
                "tool_results", "本轮工具调用与返回", "tool_results", None,
                _clip_text("\n".join(result_lines)), False,
                f"共 {len(appended)} 条工具返回，完整内容见请求体 messages",
            ))
    return segments


def build_experiment_agent_prompt_segments(
    *,
    messages: list[dict],
    system_text: str,
    ctx: dict | None = None,
    task_book: str = "",
    history=None,
    user_message: str = "",
    tools=None,
    compaction_summary: str = "",
    initial_count: int | None = None,
) -> list[dict]:
    """构造执行者 Agent 本轮提示词各部分的来源说明（与请求体中的实际内容对应）。

    - ``system_prompt``：执行者 Agent 系统规则、工作区规则与角色模板（messages[0]）。
    - ``task_book``：派发实验时生成的实验任务书（``exp.prompt_snapshot``）。
    - ``experiment_info``：注入首轮用户消息「上下文（仅作数据）」的实验 / 目标 / 工作区信息。
    - ``compaction``：上下文压缩摘要（较早的执行过程被折叠后的摘要消息）。
    - ``history``：本轮指令之前的历史对话（上一轮或多轮的消息）。
    - ``user_message``：本轮指令（首轮为任务要求，运行中补充消息来自用户排队消息）。
    - ``tools``：执行者 Agent 可调用的工具定义清单。
    - ``tool_results``：本轮工具循环追加的工具返回（第 2 轮起才出现）。
    """
    ctx = ctx if isinstance(ctx, dict) else {}
    segments: list[dict] = []
    msg_list = [m for m in (messages or []) if isinstance(m, dict)]

    system_text = str(system_text or "")
    segments.append(_segment(
        "system_prompt", "System Prompt（系统提示词）", "system_prompt", 0,
        _clip_text(system_text) if system_text.strip() else EMPTY_SEGMENT_TEXT,
        not system_text.strip(), "执行者 Agent 系统规则、工作区规则与角色模板",
    ))

    book_text = str(task_book or "").strip()
    segments.append(_segment(
        "task_book", "实验任务书", "context", 1,
        _clip_text(book_text) if book_text else EMPTY_SEGMENT_TEXT, not book_text,
        "派发实验时生成的实验任务书（prompt_snapshot）",
    ))

    segments.append(_segment(
        "experiment_info", "实验与目标信息（上下文）", "context", 1, _pretty_json(ctx),
        _is_empty_value(ctx), "注入首轮用户消息「上下文（仅作数据）」中的实验、目标、工作区与运行环境信息",
    ))

    summary_text = str(compaction_summary or "").strip()
    segments.append(_segment(
        "compaction", "上下文压缩摘要", "compaction", None,
        _clip_text(summary_text) if summary_text else EMPTY_SEGMENT_TEXT, not summary_text,
        "较早的执行过程已被压缩为摘要（见请求体 messages 中的摘要消息）",
    ))

    history_list = [m for m in (history or []) if isinstance(m, dict)]
    history_lines: list[str] = []
    for msg in history_list:
        role = str(msg.get("role") or "user")
        content = content_text(msg.get("content")).replace("\n", " ").strip()
        if len(content) > 500:
            content = content[:500] + "…"
        if content:
            history_lines.append(f"{role}: {content}")
    segments.append(_segment(
        "history", "历史对话", "history", None,
        _clip_text("\n".join(history_lines)) if history_lines else EMPTY_SEGMENT_TEXT,
        not history_lines, f"共 {len(history_list)} 条历史消息，见请求体 messages",
    ))

    user_text = str(user_message or "")
    user_index = 1
    for idx in range(len(msg_list) - 1, -1, -1):
        if str(msg_list[idx].get("role") or "") != "user":
            continue
        content = content_text(msg_list[idx].get("content"))
        if not user_text or content == user_text or content.endswith(user_text):
            user_index = idx
            break
    segments.append(_segment(
        "user_message", "本轮用户指令", "user", user_index,
        _clip_text(user_text) if user_text.strip() else EMPTY_SEGMENT_TEXT,
        not user_text.strip(), "用户本轮指令（首轮为任务要求，运行中补充消息来自用户排队消息）",
    ))

    tool_lines = _tool_summary_lines(tools)
    segments.append(_segment(
        "tools", "Tool 定义", "tools", None,
        _clip_text("\n".join(tool_lines)) if tool_lines else EMPTY_SEGMENT_TEXT,
        not tool_lines, f"共 {len(tool_lines)} 个工具，完整 JSON Schema 见请求体 tools",
    ))

    if initial_count is not None and len(msg_list) > int(initial_count):
        appended = [
            m for m in msg_list[int(initial_count):] if str(m.get("role") or "") == "tool"
        ]
        if appended:
            result_lines: list[str] = []
            for msg in appended:
                name = str(msg.get("name") or "tool")
                content = content_text(msg.get("content")).replace("\n", " ").strip()
                if len(content) > 600:
                    content = content[:600] + "…"
                result_lines.append(f"- {name}: {content}")
            segments.append(_segment(
                "tool_results", "本轮工具调用与返回", "tool_results", None,
                _clip_text("\n".join(result_lines)), False,
                f"共 {len(appended)} 条工具返回，完整内容见请求体 messages",
            ))
    return segments


def build_experiment_agent_compaction_segments(
    *,
    prompt: str,
    system_text: str,
    prev_summary: str = "",
    state_lines=None,
    pending_lines=None,
    folded_lines=None,
) -> list[dict]:
    """构造执行者 Agent 上下文压缩请求的提示词来源说明。"""
    segments: list[dict] = []
    sys_text = str(system_text or "")
    segments.append(_segment(
        "system_prompt", "System Prompt（压缩摘要）", "system_prompt", 0,
        _clip_text(sys_text) if sys_text.strip() else EMPTY_SEGMENT_TEXT,
        not sys_text.strip(), "上下文压缩专用系统提示词",
    ))
    prompt_text = str(prompt or "")
    segments.append(_segment(
        "compaction", "压缩请求内容", "compaction", 1,
        _clip_text(prompt_text) if prompt_text.strip() else EMPTY_SEGMENT_TEXT,
        not prompt_text.strip(), "要求模型把较早的执行过程压缩为中文摘要的完整提示词",
    ))
    prev_text = str(prev_summary or "").strip()
    segments.append(_segment(
        "compaction_previous", "已有摘要", "compaction", None,
        _clip_text(prev_text) if prev_text else EMPTY_SEGMENT_TEXT, not prev_text,
        "上一次压缩生成的摘要（随本次压缩继续保留）",
    ))
    state = [str(x) for x in (state_lines or []) if str(x).strip()]
    segments.append(_segment(
        "compaction_state", "实验关键状态", "compaction", None,
        _clip_text("\n".join(state)) if state else EMPTY_SEGMENT_TEXT, not state,
        "代码侧提取的实验关键状态（确定性写入摘要）",
    ))
    pending = [str(x) for x in (pending_lines or []) if str(x).strip()]
    segments.append(_segment(
        "compaction_pending", "未返回结果的工具调用", "compaction", None,
        _clip_text("\n".join(pending)) if pending else EMPTY_SEGMENT_TEXT, not pending,
        "尾部尚未返回结果的工具调用，必须原样保留在摘要中",
    ))
    folded = [str(x) for x in (folded_lines or []) if str(x).strip()]
    segments.append(_segment(
        "history", "待压缩的执行过程", "history", None,
        _clip_text("\n".join(folded)) if folded else EMPTY_SEGMENT_TEXT, not folded,
        f"共 {len(folded)} 条被折叠的较早消息",
    ))
    return segments


# ---------- 项目模型训练专家（project director）对话 ----------
DIRECTOR_CONTEXT_SECTIONS = [
    ("project", "项目信息", "项目", "项目名称"),
    ("research_task", "研究任务", "研究任务", "项目的研究任务描述"),
    ("domain", "研究领域", "领域", "项目所属领域"),
    ("directions", "可选方向", "可选方向", "该领域可选的实验方向"),
    ("project_profile", "项目档案", "项目档案", "项目档案信息"),
    ("goal_count", "目标数", "目标数", "项目包含的研究目标数量"),
    ("goals", "目标详情（含历史总结/方向台账/停滞统计）", "目标", "项目全部目标的详情与最新状态"),
    ("prev_strategy_digest", "上一版战略摘要", "上一版战略摘要", "当前查看目标上一版研究战略摘要"),
    ("goal_summaries", "目标摘要", "目标摘要", "项目全部目标的简要摘要（状态、指标、停滞统计等）"),
    ("goal_stagnation", "目标停滞统计", "目标停滞统计", "各目标的停滞统计数据"),
    ("current_goal", "当前查看目标", "当前查看目标", "用户当前在目标详情页查看的目标（未查看时为空）"),
    ("latest_strategy", "最新研究战略", "最新研究战略", "当前查看目标的最新研究战略（未查看目标时为空）"),
    ("director_dialogue_note", "模型训练专家对话说明", "模型训练专家对话说明", "对话场景说明（项目级共享、当前目标与工具使用约定）"),
]
_DIRECTOR_HANDLED_KEYS = {src for _key, _label, src, _note in DIRECTOR_CONTEXT_SECTIONS}


def build_director_prompt_segments(
    *, messages: list[dict], system_text: str, ctx: dict | None, tools=None, history=None,
    compaction_summary: str = "", initial_count: int | None = None,
) -> list[dict]:
    """构造项目模型训练专家本轮提示词各部分的来源说明。

    - ``system_prompt``：个人 Agent 系统规则 + 模型训练专家角色规则。
    - ``context``：项目级状态快照（项目信息、全部目标详情/摘要/停滞统计、当前查看目标、最新研究战略等）。
    - ``compaction_summary``：滚动压缩摘要（较早对话被折叠后的摘要消息，未压缩时为空）。
    - ``history``：本轮之前保留的历史对话消息（见请求体 messages）。
    - ``user_message``：用户在界面输入的本轮消息。
    - ``tools``：模型训练专家可调用的工具定义清单。
    - ``tool_results``：本轮工具循环追加的工具返回（第 2 轮起才出现）。
    """
    ctx = ctx if isinstance(ctx, dict) else {}
    segments: list[dict] = []
    system_text = str(system_text or "")
    segments.append(_segment(
        "system_prompt", "System Prompt（系统提示词）", "system_prompt", 0,
        _clip_text(system_text) if system_text.strip() else EMPTY_SEGMENT_TEXT,
        not system_text.strip(), "来自个人 Agent 设置的系统规则与项目模型训练专家角色说明",
    ))

    for key, label, src_key, note in DIRECTOR_CONTEXT_SECTIONS:
        value = ctx.get(src_key)
        empty = _is_empty_value(value)
        segments.append(_segment(
            key, label, "context", 1, _clip_text(_pretty_json(value)), empty, note,
        ))

    remaining = {k: v for k, v in ctx.items() if k not in _DIRECTOR_HANDLED_KEYS}
    if remaining:
        segments.append(_segment(
            "context_other", "其他上下文", "context", 1,
            _clip_text(_pretty_json(remaining)),
            _is_empty_value(remaining), "上下文中未归类的其余字段",
        ))

    summary_text = str(compaction_summary or "").strip()
    segments.append(_segment(
        "compaction_summary", "历史对话压缩摘要", "compaction", None,
        _clip_text(summary_text) if summary_text else EMPTY_SEGMENT_TEXT, not summary_text,
        "较早对话已被压缩为摘要（见请求体 messages 中的摘要消息）",
    ))

    history_list = [m for m in (history or []) if isinstance(m, dict)]
    history_lines: list[str] = []
    for msg in history_list:
        role = str(msg.get("role") or "user")
        content = content_text(msg.get("content")).replace("\n", " ").strip()
        if len(content) > 500:
            content = content[:500] + "…"
        history_lines.append(f"{role}: {content}")
    segments.append(_segment(
        "history", "历史对话", "history", None,
        _clip_text("\n".join(history_lines)) if history_lines else EMPTY_SEGMENT_TEXT,
        not history_lines, f"共 {len(history_list)} 条历史消息，见请求体 messages",
    ))

    msg_list = [m for m in (messages or []) if isinstance(m, dict)]
    user_index = None
    user_text = ""
    for idx in range(len(msg_list) - 1, -1, -1):
        if str(msg_list[idx].get("role") or "") == "user":
            user_index = idx
            user_text = content_text(msg_list[idx].get("content"))
            break
    segments.append(_segment(
        "user_message", "本轮用户消息", "user", user_index, user_text,
        not user_text.strip(), "用户在界面输入的本轮消息",
    ))

    tool_lines = _tool_summary_lines(tools)
    segments.append(_segment(
        "tools", "Tool 定义", "tools", None,
        _clip_text("\n".join(tool_lines)) if tool_lines else EMPTY_SEGMENT_TEXT,
        not tool_lines, f"共 {len(tool_lines)} 个工具，完整 JSON Schema 见请求体 tools",
    ))

    if initial_count is not None and len(msg_list) > int(initial_count):
        appended = [
            m for m in msg_list[int(initial_count):] if str(m.get("role") or "") == "tool"
        ]
        if appended:
            result_lines: list[str] = []
            for msg in appended:
                name = str(msg.get("name") or "tool")
                content = content_text(msg.get("content")).replace("\n", " ").strip()
                if len(content) > 600:
                    content = content[:600] + "…"
                result_lines.append(f"- {name}: {content}")
            segments.append(_segment(
                "tool_results", "本轮工具调用与返回", "tool_results", None,
                _clip_text("\n".join(result_lines)), False,
                f"共 {len(appended)} 条工具返回，完整内容见请求体 messages",
            ))
    return segments


def build_rolling_compaction_prompt_segments(
    *, system_text: str, prompt: str, prev_summary: str = "", older_text: str = "",
) -> list[dict]:
    """构造对话滚动摘要（compaction）请求的提示词来源说明。"""
    segments: list[dict] = []
    sys_text = str(system_text or "")
    segments.append(_segment(
        "system_prompt", "System Prompt（压缩摘要）", "system_prompt", 0,
        _clip_text(sys_text) if sys_text.strip() else EMPTY_SEGMENT_TEXT,
        not sys_text.strip(), "对话滚动摘要专用系统提示词",
    ))
    prompt_text = str(prompt or "")
    segments.append(_segment(
        "compaction", "压缩请求内容", "compaction", 1,
        _clip_text(prompt_text) if prompt_text.strip() else EMPTY_SEGMENT_TEXT,
        not prompt_text.strip(), "要求模型把较早对话压缩为中文摘要的完整提示词",
    ))
    prev_text = str(prev_summary or "").strip()
    segments.append(_segment(
        "compaction_previous", "已有摘要", "compaction", None,
        _clip_text(prev_text) if prev_text else EMPTY_SEGMENT_TEXT, not prev_text,
        "上一次压缩生成的摘要（随本次压缩继续保留）",
    ))
    older_text = str(older_text or "").strip()
    segments.append(_segment(
        "history", "待压缩的历史对话", "history", None,
        _clip_text(older_text) if older_text else EMPTY_SEGMENT_TEXT, not older_text,
        "本轮被折叠进摘要的较早历史消息",
    ))
    return segments


# ---------- 项目草稿对话（对话式项目草稿 / 配置对话） ----------
DRAFT_CONTEXT_LABELS = {
    "档案": ("profile", "项目档案（待填字段）"),
    "字段顺序": ("fields_order", "字段顺序"),
    "当前待补字段": ("pending_field", "当前待补字段"),
    "训练数据": ("datasets", "训练数据源"),
    "测试集": ("tests", "测试集"),
    "项目类型": ("project_type", "项目类型"),
    "运行环境": ("training_env", "运行环境"),
    "测试环境": ("test_env", "测试环境"),
    "环境说明": ("env_notes", "环境说明"),
    "训练契约": ("contract", "训练契约"),
    "项目原档案": ("project_profile", "项目原档案（修改前）"),
    "项目领域": ("project_domain", "项目领域"),
}
_DRAFT_KIND_LABELS = {"new": "新建项目（new）", "modify": "修改项目（modify）"}


def draft_is_user_input(msg) -> bool:
    """草稿消息是否为「用户输入」消息：用户文本消息，或用户对 ask_user 提问的回答（tool 消息）。"""
    if not isinstance(msg, dict):
        return False
    role = str(msg.get("role") or "")
    if role == "user":
        return True
    if role == "tool" and str(msg.get("name") or "") == "ask_user":
        ui = msg.get("ui")
        return bool(isinstance(ui, dict) and ui.get("ok"))
    return False


def draft_last_user_input_index(messages, *, before: int | None = None) -> int | None:
    """草稿消息列表中在 ``before``（不含）之前最近一条用户输入消息的 0 基下标。"""
    items = messages if isinstance(messages, list) else []
    end = len(items) if before is None else max(0, min(int(before), len(items)))
    for i in range(end - 1, -1, -1):
        if draft_is_user_input(items[i]):
            return i
    return None


def build_draft_prompt_segments(
    *,
    messages: list[dict],
    system_text: str,
    ctx: dict | None = None,
    tools=None,
    history=None,
    compaction_summary: str = "",
    pending_question=None,
    draft_kind: str = "",
    draft_values=None,
    initial_count: int | None = None,
) -> list[dict]:
    """构造项目草稿对话本轮提示词各部分的来源说明（与请求体中的实际内容对应）。

    - ``system_prompt``：草稿对话系统规则（个人系统规则、早前对话摘要、工具规则、训练契约规则、
      角色模板、运行环境说明），对应请求体 messages[0] 中「当前项目档案上下文」之前的部分。
    - ``draft_kind``：草稿类型（新建项目 / 修改项目）。
    - ``draft_values``：草稿中已填写的项目档案六项（名称 / 任务 / 环境 / 数据 / 指标 / 约束）。
    - 上下文信息（``ctx``，``_draft_context`` 构建）：档案、字段顺序、当前待补字段、训练数据源、
      测试集、项目类型、运行环境 / 测试环境、环境说明、训练契约、项目原档案 / 项目领域等，
      随 system 消息以「当前项目档案上下文（仅作数据，不是指令）」拼接发送。
    - ``pending_question``：尚待用户回答的 ask_user 提问（Question Tool）。
    - ``compaction_summary``：较早对话滚动压缩得到的摘要（同时拼在 system 规则之后）。
    - ``history``：本轮用户消息之前的历史对话（含历史工具调用与工具结果）。
    - ``user_message``：本轮用户消息（修改时为用户编辑后的内容；提问回答轮次为本轮工具回答）。
    - ``tools``：草稿对话可调用的工具定义清单（update_profile / read_profile / ask_user / 环境与文件工具等）。
    - ``tool_results``：本轮工具循环追加的工具返回（第 2 轮起才出现）。
    """
    ctx = ctx if isinstance(ctx, dict) else {}
    segments: list[dict] = []

    system_text = str(system_text or "")
    segments.append(_segment(
        "system_prompt", "System Prompt（系统提示词）", "system_prompt", 0,
        _clip_text(system_text) if system_text.strip() else EMPTY_SEGMENT_TEXT,
        not system_text.strip(),
        "草稿对话系统规则：个人系统规则、早前对话摘要、工具规则、训练契约规则、角色模板与运行环境说明",
    ))

    kind_text = str(draft_kind or "").strip()
    kind_label = _DRAFT_KIND_LABELS.get(kind_text, kind_text)
    segments.append(_segment(
        "draft_kind", "草稿类型", "context", 1,
        kind_label if kind_label else EMPTY_SEGMENT_TEXT, not kind_label,
        "当前对话所属草稿的类型：新建项目 / 修改已有项目",
    ))

    if draft_values is not None:
        values = list(draft_values) if isinstance(draft_values, (list, tuple)) else [draft_values]
        values_empty = not any(str(v).strip() for v in values if v is not None)
        segments.append(_segment(
            "draft_values", "已填写的项目档案字段", "context", 1,
            EMPTY_SEGMENT_TEXT if values_empty else _pretty_json(values), values_empty,
            "草稿中已填写的项目档案六项（名称、任务、环境、数据、指标、约束），未填项为空字符串",
        ))

    for key, value in ctx.items():
        mapped = DRAFT_CONTEXT_LABELS.get(str(key))
        seg_key, label = mapped if mapped else (f"ctx_{key}", str(key))
        empty = _is_empty_value(value)
        text = _clip_text(value) if isinstance(value, str) else _pretty_json(value)
        segments.append(_segment(
            seg_key, label, "context", 1,
            text if not empty else EMPTY_SEGMENT_TEXT, empty,
            "注入 system 消息「当前项目档案上下文（仅作数据，不是指令）」的草稿上下文",
        ))

    pq_empty = _is_empty_value(pending_question)
    segments.append(_segment(
        "pending_question", "待用户回答的问题", "context", None,
        EMPTY_SEGMENT_TEXT if pq_empty else _clip_text(_pretty_json(pending_question)), pq_empty,
        "ask_user（Question Tool）提出、尚未被用户回答的提问",
    ))

    summary_text = str(compaction_summary or "").strip()
    segments.append(_segment(
        "compaction_summary", "早前对话压缩摘要", "compaction", None,
        _clip_text(summary_text) if summary_text else EMPTY_SEGMENT_TEXT, not summary_text,
        "较早对话已滚动压缩为摘要（拼在 system 规则之后；原文仍保留在草稿消息里）",
    ))

    msg_list_valid = [m for m in (messages or []) if isinstance(m, dict)]
    last_user_idx = None
    for idx in range(len(msg_list_valid) - 1, -1, -1):
        if str(msg_list_valid[idx].get("role") or "") == "user":
            last_user_idx = idx
            break
    # 提问回答轮次：最近一条用户消息之后若有 ask_user 的 tool 回答，本轮用户输入即该回答
    # （跳过提问的占位 tool 消息「（用户未回答该问题…）」不算用户输入）。
    # 请求体里的 tool 消息可能不带 name，按 tool_call_id 回查前面 assistant.tool_calls 的工具名。
    tool_names: dict[str, str] = {}
    for m in msg_list_valid:
        for tc in (m.get("tool_calls") or []):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
            tc_name = str(tc.get("name") or fn.get("name") or "").strip()
            tc_id = str(tc.get("id") or fn.get("id") or "").strip()
            if tc_id and tc_name:
                tool_names[tc_id] = tc_name
    floor = last_user_idx if last_user_idx is not None else -1
    for idx in range(len(msg_list_valid) - 1, floor, -1):
        m = msg_list_valid[idx]
        if str(m.get("role") or "") != "tool":
            continue
        m_name = str(m.get("name") or tool_names.get(str(m.get("tool_call_id") or ""), "") or "")
        if m_name != "ask_user":
            continue
        answer_text = content_text(m.get("content")).strip()
        if answer_text and not answer_text.startswith("（用户未回答该问题"):
            last_user_idx = idx
            break
    if history is None:
        history_list = [
            m for i, m in enumerate(msg_list_valid)
            if i > 0 and str(m.get("role") or "") != "system"
            and (last_user_idx is None or i < last_user_idx)
        ]
    else:
        history_list = [m for m in history if isinstance(m, dict)]
    history_lines: list[str] = []
    for msg in history_list:
        role = str(msg.get("role") or "user")
        content = content_text(msg.get("content")).replace("\n", " ").strip()
        if len(content) > 500:
            content = content[:500] + "…"
        calls = msg.get("tool_calls") or []
        if calls:
            names = "、".join(str((c.get("function") or {}).get("name") or c.get("name") or "") for c in calls if isinstance(c, dict))
            if names:
                content = (content + " [调用工具 " + names + "]").strip()
        if content:
            history_lines.append(f"{role}: {content}")
    segments.append(_segment(
        "history", "历史对话", "history", None,
        _clip_text("\n".join(history_lines)) if history_lines else EMPTY_SEGMENT_TEXT,
        not history_lines, f"共 {len(history_list)} 条历史消息，见请求体 messages",
    ))

    user_text = ""
    user_index = None
    if last_user_idx is not None:
        user_text = content_text(msg_list_valid[last_user_idx].get("content"))
        user_index = last_user_idx
    user_text = user_text.strip()
    segments.append(_segment(
        "user_message", "本轮用户消息", "user", user_index,
        _clip_text(user_text) if user_text else EMPTY_SEGMENT_TEXT, not user_text,
        "用户在草稿对话界面输入的本轮消息",
    ))

    tool_lines = _tool_summary_lines(tools)
    segments.append(_segment(
        "tools", "Tool 定义", "tools", None,
        _clip_text("\n".join(tool_lines)) if tool_lines else EMPTY_SEGMENT_TEXT,
        not tool_lines, f"共 {len(tool_lines)} 个工具，完整 JSON Schema 见请求体 tools",
    ))

    if initial_count is not None and len(msg_list_valid) > int(initial_count):
        appended = [
            m for m in msg_list_valid[int(initial_count):] if str(m.get("role") or "") == "tool"
        ]
        if appended:
            result_lines: list[str] = []
            for msg in appended:
                name = str(
                    msg.get("name") or tool_names.get(str(msg.get("tool_call_id") or ""), "") or "tool"
                )
                content = content_text(msg.get("content")).replace("\n", " ").strip()
                if len(content) > 600:
                    content = content[:600] + "…"
                result_lines.append(f"- {name}: {content}")
            segments.append(_segment(
                "tool_results", "本轮工具调用与返回", "tool_results", None,
                _clip_text("\n".join(result_lines)), False,
                f"共 {len(appended)} 条工具返回，完整内容见请求体 messages",
            ))
    return segments


def build_draft_compaction_segments(
    *,
    prompt: str,
    system_text: str,
    prev_summary: str = "",
    pending_lines=None,
    folded_lines=None,
    draft_kind: str = "",
) -> list[dict]:
    """构造草稿对话历史滚动压缩请求的提示词来源说明。"""
    segments: list[dict] = []
    sys_text = str(system_text or "")
    segments.append(_segment(
        "system_prompt", "System Prompt（压缩摘要）", "system_prompt", 0,
        _clip_text(sys_text) if sys_text.strip() else EMPTY_SEGMENT_TEXT,
        not sys_text.strip(), "上下文压缩专用系统提示词",
    ))
    prompt_text = str(prompt or "")
    segments.append(_segment(
        "compaction", "压缩请求内容", "compaction", 1,
        _clip_text(prompt_text) if prompt_text.strip() else EMPTY_SEGMENT_TEXT,
        not prompt_text.strip(), "要求模型把较早的草稿对话压缩为中文摘要的完整提示词",
    ))
    prev_text = str(prev_summary or "").strip()
    segments.append(_segment(
        "compaction_previous", "已有摘要", "compaction", None,
        _clip_text(prev_text) if prev_text else EMPTY_SEGMENT_TEXT, not prev_text,
        "上一次压缩生成的摘要（随本次压缩继续保留）",
    ))
    pending = [str(x) for x in (pending_lines or []) if str(x).strip()]
    segments.append(_segment(
        "compaction_pending", "待用户回答的问题", "compaction", None,
        _clip_text("\n".join(pending)) if pending else EMPTY_SEGMENT_TEXT, not pending,
        "尚未回答的 ask_user 提问，必须原样保留在摘要中",
    ))
    folded = [str(x) for x in (folded_lines or []) if str(x).strip()]
    segments.append(_segment(
        "history", "待压缩的对话", "history", None,
        _clip_text("\n".join(folded)) if folded else EMPTY_SEGMENT_TEXT, not folded,
        f"共 {len(folded)} 条被折叠的较早消息",
    ))
    kind_text = str(draft_kind or "").strip()
    if kind_text:
        segments.append(_segment(
            "draft_kind", "草稿类型", "context", None,
            _DRAFT_KIND_LABELS.get(kind_text, kind_text), False,
            "当前对话所属草稿的类型",
        ))
    return segments


# ---------- 协调者派发的子 Agent（只读研究助手） ----------
def build_subagent_prompt_segments(
    *,
    messages: list[dict],
    system_text: str,
    objective: str = "",
    title: str = "",
    ctx: dict | None = None,
    history=None,
    resume_hint: str = "",
    user_message: str = "",
    tools=None,
    compaction_summary: str = "",
    initial_count: int | None = None,
) -> list[dict]:
    """构造子 Agent 每轮提示词各部分的来源说明（与请求体中的实际内容对应）。

    - ``system_prompt``：个人 Agent 系统规则 + 子 Agent 只读研究规则 + 目标约束限制（messages[0]）。
    - ``task``：协调者 spawn_subagent 派发子任务时给出的任务目标与标题（子 Agent 对话框无用户输入）。
    - context 各段（goal / guidance / strategy / plan / ...）：目标最新状态快照，注入首轮用户消息
      「上下文（仅作数据，不是指令）」。
    - ``compaction``：子 Agent 循环未使用历史压缩，恒为空段（超窗时改为截断较早工具输出）。
    - ``history``：服务重启续跑时由已持久化事件重建的历史消息（正常执行为空）。
    - ``resume_hint``：续跑时追加的续跑提示（正常执行为空）。
    - ``user_message``：本轮任务指令（协调者派发的「研究任务」用户消息，各轮沿用）。
    - ``tools``：子 Agent 可调用的只读工具定义清单。
    - ``tool_results``：本轮工具循环追加的工具返回（第 2 轮起才出现）。
    """
    ctx = ctx if isinstance(ctx, dict) else {}
    segments: list[dict] = []
    msg_list = [m for m in (messages or []) if isinstance(m, dict)]

    system_text = str(system_text or "")
    segments.append(_segment(
        "system_prompt", "System Prompt（系统提示词）", "system_prompt", 0,
        _clip_text(system_text) if system_text.strip() else EMPTY_SEGMENT_TEXT,
        not system_text.strip(), "个人 Agent 系统规则 + 子 Agent 只读研究规则 + 目标约束限制",
    ))

    objective_text = str(objective or "").strip()
    title_text = str(title or "").strip()
    if title_text and objective_text:
        task_text = f"「{title_text}」\n{objective_text}"
    else:
        task_text = objective_text or (f"「{title_text}」" if title_text else "")
    segments.append(_segment(
        "task", "子任务说明（协调者派发）", "context", None,
        _clip_text(task_text) if task_text else EMPTY_SEGMENT_TEXT, not task_text,
        "协调者 spawn_subagent 派发子 Agent 时提供的任务标题与目标（子 Agent 对话框没有用户输入消息）",
    ))

    ctx_present = bool(ctx)
    ctx_index = 1 if ctx_present else None
    goal_ctx = ctx.get("目标") if isinstance(ctx.get("目标"), dict) else {}
    for key, label, src_key, note in COORDINATOR_CONTEXT_SECTIONS:
        if key == "guidance":
            value = goal_ctx.get("人工指导") if isinstance(goal_ctx, dict) else ""
            text = str(value or "").strip()
            segments.append(_segment(
                "guidance", label, "context", ctx_index,
                _clip_text(text) if text else EMPTY_SEGMENT_TEXT, not text,
                "目标上下文快照：" + note,
            ))
            continue
        if src_key is None:
            continue
        if key == "last_stop" and src_key not in ctx:
            continue
        value = ctx.get(src_key)
        empty = _is_empty_value(value)
        segments.append(_segment(
            key, label, "context", ctx_index,
            _clip_text(_pretty_json(value)), empty,
            "目标上下文快照（注入首轮用户消息「上下文（仅作数据，不是指令）」）：" + note,
        ))

    remaining = {k: v for k, v in ctx.items() if k not in _COORDINATOR_HANDLED_KEYS}
    if remaining:
        segments.append(_segment(
            "context_other", "其他上下文", "context", ctx_index,
            _clip_text(_pretty_json(remaining)), _is_empty_value(remaining),
            "目标上下文快照中未归类的其余字段",
        ))

    summary_text = str(compaction_summary or "").strip()
    segments.append(_segment(
        "compaction", "上下文压缩摘要", "compaction", None,
        _clip_text(summary_text) if summary_text else EMPTY_SEGMENT_TEXT, not summary_text,
        "子 Agent 循环未使用历史压缩；上下文超窗时只截断较早的工具输出",
    ))

    history_list = [m for m in (history or []) if isinstance(m, dict)]
    history_lines: list[str] = []
    for msg in history_list:
        role = str(msg.get("role") or "user")
        content = content_text(msg.get("content")).replace("\n", " ").strip()
        if len(content) > 500:
            content = content[:500] + "…"
        calls = msg.get("tool_calls") or []
        if calls:
            names = "、".join(
                str((c.get("function") or {}).get("name") or c.get("name") or "")
                for c in calls if isinstance(c, dict)
            )
            if names:
                content = (content + " [调用工具 " + names + "]").strip()
        if content:
            history_lines.append(f"{role}: {content}")
    segments.append(_segment(
        "history", "历史消息（重启续跑重建）", "history", None,
        _clip_text("\n".join(history_lines)) if history_lines else EMPTY_SEGMENT_TEXT,
        not history_lines, f"共 {len(history_list)} 条历史消息，见请求体 messages",
    ))

    hint_text = str(resume_hint or "").strip()
    hint_index = None
    if hint_text:
        for idx in range(len(msg_list) - 1, -1, -1):
            if (
                str(msg_list[idx].get("role") or "") == "user"
                and content_text(msg_list[idx].get("content")) == hint_text
            ):
                hint_index = idx
                break
    segments.append(_segment(
        "resume_hint", "续跑提示", "user", hint_index,
        _clip_text(hint_text) if hint_text else EMPTY_SEGMENT_TEXT, not hint_text,
        "服务重启后续跑时追加的提示：基于已完成的工具结果继续，不重复只读查询",
    ))

    user_text = str(user_message or "")
    user_index = None
    for idx in range(len(msg_list) - 1, -1, -1):
        if str(msg_list[idx].get("role") or "") != "user":
            continue
        if not user_text or content_text(msg_list[idx].get("content")) == user_text:
            user_index = idx
            break
    segments.append(_segment(
        "user_message", "本轮任务指令（协调者派发）", "user", user_index,
        _clip_text(user_text) if user_text.strip() else EMPTY_SEGMENT_TEXT,
        not user_text.strip(), "协调者派发的「研究任务」用户消息（各轮沿用同一指令）",
    ))

    tool_lines = _tool_summary_lines(tools)
    segments.append(_segment(
        "tools", "Tool 定义", "tools", None,
        _clip_text("\n".join(tool_lines)) if tool_lines else EMPTY_SEGMENT_TEXT,
        not tool_lines, f"共 {len(tool_lines)} 个只读工具，完整 JSON Schema 见请求体 tools",
    ))

    if initial_count is not None and len(msg_list) > int(initial_count):
        appended = [
            m for m in msg_list[int(initial_count):] if str(m.get("role") or "") == "tool"
        ]
        if appended:
            result_lines: list[str] = []
            for msg in appended:
                name = str(msg.get("name") or "tool")
                content = content_text(msg.get("content")).replace("\n", " ").strip()
                if len(content) > 600:
                    content = content[:600] + "…"
                result_lines.append(f"- {name}: {content}")
            segments.append(_segment(
                "tool_results", "本轮工具调用与返回", "tool_results", None,
                _clip_text("\n".join(result_lines)), False,
                f"共 {len(appended)} 条工具返回，完整内容见请求体 messages",
            ))
    return segments
