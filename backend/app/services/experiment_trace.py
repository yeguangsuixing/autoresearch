"""实验工作区 Agent 执行过程可观测：会话 / 事件持久化、运行中消息队列与 trace 查询。

所有写操作都用**独立 Session + 短事务逐条 commit**，避免与 ``fill_goal`` 外层事务或
目标锁冲突，并保证前端轮询 ``GET /experiments/{exp_id}/agent-trace`` 能实时看到新事件。
"""

from __future__ import annotations

import time

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import ExperimentAgentEvent, ExperimentAgentSession, Project

EVENT_TYPES = ("user", "assistant", "tool_call", "tool_result", "compaction", "error", "status")


def _independent(db: Session) -> Session:
    """基于外层 Session 的 engine 创建独立 Session（不共享外层事务）。"""
    bind = db.get_bind()
    engine = getattr(bind, "engine", bind)
    return Session(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def _with_retry(work, attempts: int = 8, delay: float = 0.05):
    """SQLite 并发写入（seq 冲突 / database is locked）时短暂重试。"""
    for i in range(attempts):
        try:
            return work()
        except IntegrityError:
            if i == attempts - 1:
                raise
            time.sleep(delay)
        except OperationalError as exc:
            if "locked" not in str(exc).lower() or i == attempts - 1:
                raise
            time.sleep(delay)
    return None


def _next_seq(s: Session, experiment_id: int) -> int:
    cur = s.scalar(
        select(func.max(ExperimentAgentEvent.seq)).where(ExperimentAgentEvent.experiment_id == experiment_id)
    )
    return int(cur or 0) + 1


def append_event(db: Session, experiment_id: int, type_: str, **fields) -> int:
    """追加一条事件（独立短事务），返回分配的 seq。"""
    data = {k: v for k, v in fields.items() if v is not None}

    def work() -> int:
        with _independent(db) as s:
            seq = _next_seq(s, experiment_id)
            ev = ExperimentAgentEvent(
                experiment_id=experiment_id, seq=seq, type=type_, data=data, created_at=utcnow()
            )
            s.add(ev)
            s.commit()
            return seq

    return int(_with_retry(work))


def start_session(
    db: Session,
    *,
    firm_id: int,
    goal_id: int,
    experiment_id: int,
    model: str,
    context: dict,
) -> None:
    """创建 / 重置该实验的 Agent 会话（status=running）。"""

    def work() -> None:
        with _independent(db) as s:
            row = s.scalar(
                select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
            )
            if row is None:
                row = ExperimentAgentSession(experiment_id=experiment_id, firm_id=firm_id, goal_id=goal_id)
                s.add(row)
            row.firm_id = firm_id
            row.goal_id = goal_id
            row.status = "running"
            row.model = model or ""
            row.context = dict(context or {})
            row.summary = ""
            row.error = ""
            row.started_at = utcnow()
            row.finished_at = None
            s.commit()

    _with_retry(work)


def update_session(db: Session, experiment_id: int, **fields) -> None:
    """更新会话字段（独立短事务）；只更新给定字段，未给出的保持原值。"""
    allowed = {"status", "model", "context", "summary", "error", "finished_at"}

    def work() -> None:
        with _independent(db) as s:
            row = s.scalar(
                select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
            )
            if row is None:
                return
            for key, value in fields.items():
                if key in allowed:
                    setattr(row, key, value)
            s.commit()

    _with_retry(work)


def finish_session(
    db: Session,
    experiment_id: int,
    *,
    status: str,
    summary: str = "",
    error: str = "",
    context: dict | None = None,
) -> None:
    fields = {
        "status": status,
        "summary": summary or "",
        "error": error or "",
        "finished_at": utcnow(),
    }
    if context is not None:
        fields["context"] = context
    update_session(db, experiment_id, **fields)


def queue_user_message(db: Session, experiment_id: int, text: str) -> int | None:
    """运行中 Agent 的消息入队：插入 type=user、status=queued 事件。未在运行返回 None。"""

    def work() -> int | None:
        with _independent(db) as s:
            row = s.scalar(
                select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
            )
            if row is None or row.status != "running":
                return None
            seq = _next_seq(s, experiment_id)
            s.add(
                ExperimentAgentEvent(
                    experiment_id=experiment_id,
                    seq=seq,
                    type="user",
                    data={"content": text, "status": "queued"},
                    created_at=utcnow(),
                )
            )
            s.commit()
            return seq

    return _with_retry(work)


def claim_queued_messages(db: Session, experiment_id: int) -> list[tuple[int, str]]:
    """取走尚未注入的 queued 用户消息（按 seq 升序），并把事件 status 更新为 sent。"""

    def work() -> list[tuple[int, str]]:
        with _independent(db) as s:
            rows = s.scalars(
                select(ExperimentAgentEvent)
                .where(ExperimentAgentEvent.experiment_id == experiment_id, ExperimentAgentEvent.type == "user")
                .order_by(ExperimentAgentEvent.seq)
            ).all()
            out: list[tuple[int, str]] = []
            for r in rows:
                data = dict(r.data or {})
                if str(data.get("status") or "") == "queued":
                    text = str(data.get("content") or "")
                    data["status"] = "sent"
                    r.data = data
                    out.append((int(r.seq), text))
            if out:
                s.commit()
            return out

    return list(_with_retry(work) or [])


def _event_dto(ev: ExperimentAgentEvent) -> dict:
    data = ev.data if isinstance(ev.data, dict) else {}
    args = data.get("args")
    meta = data.get("meta")
    return {
        "seq": int(ev.seq),
        "type": str(ev.type or ""),
        "ts": ev.created_at.isoformat() if ev.created_at else "",
        "content": str(data.get("content") or ""),
        "call_id": str(data.get("call_id") or ""),
        "name": str(data.get("name") or ""),
        "args": args if isinstance(args, dict) else {},
        "ok": bool(data.get("ok", False)),
        "output": str(data.get("output") or ""),
        "status": str(data.get("status") or ""),
        "meta": meta if isinstance(meta, dict) else {},
    }


def _default_context(db: Session, goal, settings) -> dict:
    from app.services.agent import _cfg, context_budget, resolve_options

    owner_id = None
    try:
        project = db.get(Project, goal.project_id) if goal.project_id else None
        owner_id = project.owner_id if project is not None else None
    except Exception:  # noqa: BLE001
        owner_id = None
    cfg = _cfg(db, owner_id) if owner_id else None
    opts = resolve_options(cfg, settings)
    total = int(opts.get("context_tokens") or 0)
    if total < 0:
        total = 0
    ratio = float(opts.get("compact_ratio") or 0)
    max_out = int(opts.get("max_output_tokens") or 0)
    budget = context_budget(total, 900 + max_out) if total > 0 else 0
    return {
        "total": total,
        "used": 0,
        "percent": 0.0,
        "compact_ratio": ratio,
        "compact_trigger": int(budget * ratio) if total > 0 else 0,
        "compactions": 0,
    }


def trace_dto(db: Session, goal, exp, settings=None) -> dict:
    """组装 GET /experiments/{exp_id}/agent-trace 的返回体（字段契约固定，键始终存在）。"""
    defaults = _default_context(db, goal, settings)
    row = db.scalar(select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp.id))
    events = db.scalars(
        select(ExperimentAgentEvent)
        .where(ExperimentAgentEvent.experiment_id == exp.id)
        .order_by(ExperimentAgentEvent.seq)
    ).all()
    if row is None:
        return {
            "experiment_id": exp.id,
            "serial": exp.serial,
            "status": "none",
            "active": False,
            "model": "",
            "started_at": None,
            "finished_at": None,
            "summary": "",
            "error": "",
            "context": defaults,
            "events": [],
        }
    ctx = dict(defaults)
    if isinstance(row.context, dict):
        ctx.update({k: v for k, v in row.context.items() if k in defaults})
    status = str(row.status or "none")
    return {
        "experiment_id": exp.id,
        "serial": exp.serial,
        "status": status,
        "active": status == "running",
        "model": str(row.model or ""),
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
        "summary": str(row.summary or ""),
        "error": str(row.error or ""),
        "context": ctx,
        "events": [_event_dto(ev) for ev in events],
    }


def post_message(db: Session, experiment_id: int, text: str) -> dict:
    seq = queue_user_message(db, experiment_id, text)
    if seq is None:
        raise HTTPException(status_code=409, detail="实验 Agent 当前未在运行，无法发送消息")
    return {"ok": True, "queued": True, "seq": seq}
