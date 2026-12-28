"""执行者 Agent 执行过程可观测：会话 / 事件持久化、运行中消息队列与 trace 查询。

所有写操作都用**独立 Session + 短事务逐条 commit**，避免与 ``fill_goal`` 外层事务或
目标锁冲突，并保证前端轮询 ``GET /experiments/{exp_id}/agent-trace`` 能实时看到新事件。
"""

from __future__ import annotations

import json
import logging
import threading
import time

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.db.base import local_str, utcnow
from app.models import (
    CoordinatorNotice,
    Experiment,
    ExperimentAgentEvent,
    ExperimentAgentSession,
    Goal,
    LLMRequestLog,
    Project,
)

EVENT_TYPES = ("user", "assistant", "reasoning", "tool_call", "tool_result", "compaction", "error", "status")

log = logging.getLogger("orbit")

# 目标仍活跃时实验才可能继续跟踪
ACTIVE_GOAL_STATES = ("待开始", "研究中", "已暂停", "干预中", "达标收尾")
# 重启后需要接管的会话状态：running 是崩溃时状态；resuming 是续跑过程中再次崩溃留下的
SESSION_OPEN_STATUSES = ("running", "resuming")
COORDINATOR_MESSAGE_LIMIT = 5
COORDINATOR_SENDER = "coordinator"
EXECUTOR_REPORT_PREFIX = "【执行者 Agent 回执】"
EXECUTOR_QUESTION_PREFIX = "【执行者 Agent 提问】"
SUPERVISE_SKIP_EVENT = "supervise_skip"
_SUPERVISE_LOCK = threading.Lock()
_SUPERVISING: set[int] = set()

# 进程内续跑占用：同一实验已有续跑在执行时直接跳过（数据库侧另有 running→resuming 条件更新兜底）
_RESUME_SLOTS: set[int] = set()
_RESUME_SLOTS_LOCK = threading.Lock()

# 执行者 Agent 协作式停止标记（进程内，按实验 id）：请求停止置位，Agent 循环在每段流式输出 /
# 工具轮次之间检查；同时持久化一条 queued 的 stop_request 状态事件供跨进程 / 重启续跑判定。
_STOP_FLAGS: dict[int, threading.Event] = {}
_STOP_INFO: dict[int, dict] = {}
_STOP_LOCK = threading.Lock()

# 执行者 Agent 插队打断标记（进程内，按实验 id）：用户插队发消息时置位，Agent 循环在流式每段输出 /
# 工具轮次之间检查并中止当前轮、立刻带着新消息开新一轮。只存在内存中，不落持久化事件（无需重启续跑语义）。
_STEER_FLAGS: dict[int, threading.Event] = {}
_STEER_LOCK = threading.Lock()


def mark_supervising(experiment_id: int) -> None:
    """登记本进程内正在运行执行者监督循环的实验（停止 / 中断实验时据此唤醒监督等待）。"""
    with _SUPERVISE_LOCK:
        _SUPERVISING.add(int(experiment_id))


def unmark_supervising(experiment_id: int) -> None:
    with _SUPERVISE_LOCK:
        _SUPERVISING.discard(int(experiment_id))


def is_supervising(experiment_id: int) -> bool:
    with _SUPERVISE_LOCK:
        return int(experiment_id) in _SUPERVISING


def _steer_event(experiment_id: int) -> threading.Event:
    exp_id = int(experiment_id)
    with _STEER_LOCK:
        event = _STEER_FLAGS.get(exp_id)
        if event is None:
            event = threading.Event()
            _STEER_FLAGS[exp_id] = event
        return event


def request_steer(experiment_id: int) -> None:
    """请求插队打断当前这一轮生成 / 工具执行（协作式，仅进程内内存标记）。"""
    _steer_event(experiment_id).set()


def steer_requested(experiment_id: int) -> bool:
    """检查是否有插队打断请求（仅查进程内标记，开销极小，可在流式回调中高频调用）。"""
    with _STEER_LOCK:
        event = _STEER_FLAGS.get(int(experiment_id))
        return bool(event is not None and event.is_set())


def clear_steer_signal(experiment_id: int) -> None:
    """清除进程内插队打断标记（新一轮已注入消息 / 会话结束时调用）。"""
    exp_id = int(experiment_id)
    with _STEER_LOCK:
        event = _STEER_FLAGS.get(exp_id)
        if event is not None:
            event.clear()


def _stop_event(experiment_id: int) -> threading.Event:
    exp_id = int(experiment_id)
    with _STOP_LOCK:
        event = _STOP_FLAGS.get(exp_id)
        if event is None:
            event = threading.Event()
            _STOP_FLAGS[exp_id] = event
        return event


def clear_stop_signal(experiment_id: int) -> None:
    """清除进程内停止标记（新一轮开始 / 停止已处理完成时调用）。"""
    exp_id = int(experiment_id)
    with _STOP_LOCK:
        event = _STOP_FLAGS.get(exp_id)
        if event is not None:
            event.clear()
        _STOP_INFO.pop(exp_id, None)


def stop_requested(experiment_id: int) -> bool:
    """协作式停止检查（仅查进程内标记，开销极小，可在流式回调中高频调用）。"""
    with _STOP_LOCK:
        event = _STOP_FLAGS.get(int(experiment_id))
        return bool(event is not None and event.is_set())


def stop_info(experiment_id: int) -> dict:
    with _STOP_LOCK:
        return dict(_STOP_INFO.get(int(experiment_id)) or {})


def _has_queued_stop_request(s: Session, experiment_id: int) -> bool:
    rows = s.scalars(
        select(ExperimentAgentEvent)
        .where(ExperimentAgentEvent.experiment_id == experiment_id, ExperimentAgentEvent.type == "status")
        .order_by(ExperimentAgentEvent.seq)
    ).all()
    for r in rows:
        data = dict(r.data or {})
        meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
        if str(meta.get("kind") or "") == "stop_request" and str(data.get("status") or "") == "queued":
            return True
    return False


def request_stop(db: Session, experiment_id: int, *, reason_code: str = "other",
                 reason_label: str = "用户主动停止", note: str = "") -> dict:
    """请求停止正在运行的执行者 Agent（协作式）：置进程内停止标记并落一条 queued 的 stop_request 事件。

    返回 ``{"requested": bool, "active": bool}``：会话未在运行时 requested=False（200 幂等）。
    """

    def work() -> dict:
        with _independent(db) as s:
            row = s.scalar(
                select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
            )
            running = row is not None and str(row.status or "") in SESSION_OPEN_STATUSES
            existing_seq: int | None = None
            for ev in s.scalars(
                select(ExperimentAgentEvent)
                .where(ExperimentAgentEvent.experiment_id == experiment_id, ExperimentAgentEvent.type == "status")
                .order_by(ExperimentAgentEvent.seq)
            ).all():
                data = dict(ev.data or {})
                meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
                if str(meta.get("kind") or "") == "stop_request" and str(data.get("status") or "") == "queued":
                    existing_seq = int(ev.seq)
                    break
            if not running:
                return {"requested": False, "active": False, "seq": existing_seq}
            if existing_seq is None:
                seq = _next_seq(s, experiment_id)
                s.add(
                    ExperimentAgentEvent(
                        experiment_id=experiment_id,
                        seq=seq,
                        type="status",
                        data={
                            "content": f"已请求停止执行者 Agent：{reason_label}",
                            "status": "queued",
                            "meta": {
                                "kind": "stop_request",
                                "reason_code": reason_code,
                                "reason_label": reason_label,
                                "note": note,
                            },
                        },
                        created_at=utcnow(),
                    )
                )
                s.commit()
                existing_seq = seq
        with _STOP_LOCK:
            _STOP_INFO[int(experiment_id)] = {
                "reason_code": reason_code, "reason_label": reason_label, "note": note,
            }
        _stop_event(experiment_id).set()
        return {"requested": True, "active": True, "seq": existing_seq}

    return dict(_with_retry(work) or {"requested": False, "active": False, "seq": None})


def mark_stop_request_handled(db: Session, experiment_id: int, status: str = "stopped") -> None:
    """把已处理的 stop_request 事件置为已处理状态（stopped / expired）。"""
    def work() -> None:
        with _independent(db) as s:
            changed = False
            for ev in s.scalars(
                select(ExperimentAgentEvent)
                .where(ExperimentAgentEvent.experiment_id == experiment_id, ExperimentAgentEvent.type == "status")
                .order_by(ExperimentAgentEvent.seq)
            ).all():
                data = dict(ev.data or {})
                meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
                if str(meta.get("kind") or "") == "stop_request" and str(data.get("status") or "") == "queued":
                    data["status"] = status
                    ev.data = data
                    changed = True
            if changed:
                s.commit()

    try:
        _with_retry(work)
    except Exception:  # noqa: BLE001 标记失败不影响停止收尾
        log.exception("mark stop request handled failed #%s", experiment_id)


def _claim_resume_slot(experiment_id: int) -> bool:
    with _RESUME_SLOTS_LOCK:
        if experiment_id in _RESUME_SLOTS:
            return False
        _RESUME_SLOTS.add(experiment_id)
        return True


def _release_resume_slot(experiment_id: int) -> None:
    with _RESUME_SLOTS_LOCK:
        _RESUME_SLOTS.discard(experiment_id)


def _independent(db: Session) -> Session:
    """基于外层 Session 的 engine 创建独立 Session（不共享外层事务）。"""
    bind = db.get_bind()
    engine = getattr(bind, "engine", bind)
    return Session(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def _with_retry(work, attempts: int = 8, delay: float = 0.05):
    """SQLite / PostgreSQL 并发写入（seq 唯一冲突 / database is locked）时短暂重试。"""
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


def update_event(db: Session, experiment_id: int, seq: int, **fields) -> bool:
    """更新已存在事件的 data 字段（独立短事务）。

    用于流式增量：推理 / 正文先以 ``partial=True`` 落一条事件并原地增长，整轮结束时再用同一
    事件补全（``partial=False``），避免重启后丢失且不重复展示。
    """
    data = {k: v for k, v in fields.items() if v is not None}

    def work() -> bool:
        with _independent(db) as s:
            ev = s.scalar(
                select(ExperimentAgentEvent).where(
                    ExperimentAgentEvent.experiment_id == experiment_id,
                    ExperimentAgentEvent.seq == int(seq),
                )
            )
            if ev is None:
                return False
            payload = dict(ev.data or {})
            payload.update(data)
            ev.data = payload
            s.commit()
            return True

    return bool(_with_retry(work))


def start_session(
    db: Session,
    *,
    firm_id: int,
    goal_id: int,
    experiment_id: int,
    model: str,
    context: dict,
    system_prompt: str = "",
    user_prompt: str = "",
    tools: list | None = None,
    params: dict | None = None,
    runtime: dict | None = None,
) -> None:
    """创建 / 重置该实验的 Agent 会话（status=running），并记录本次运行的可观测信息。"""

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
            row.system_prompt = str(system_prompt or "")
            row.user_prompt = str(user_prompt or "")
            row.tools = list(tools or [])
            row.params = dict(params or {})
            row.runtime = dict(runtime or {})
            s.commit()

    _with_retry(work)
    # 新一轮开始：清除上一轮遗留的停止信号与未处理的 stop_request 事件
    clear_stop_signal(experiment_id)
    clear_steer_signal(experiment_id)
    mark_stop_request_handled(db, experiment_id, status="expired")


def update_session(db: Session, experiment_id: int, **fields) -> None:
    """更新会话字段（独立短事务）；只更新给定字段，未给出的保持原值。"""
    allowed = {
        "status", "model", "context", "summary", "error", "finished_at",
        "system_prompt", "user_prompt", "tools", "params", "runtime",
    }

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


def _resume_verdict(db: Session, row: ExperimentAgentSession) -> tuple[str, str, str]:
    """判断重启后被中断的会话应如何处理：(动作, 目标状态, 说明)。

    动作取 ``resume``（重新投递续跑）/ ``done``（Agent 阶段已结束，平台继续跟踪）/
    ``interrupted``（实验已结束或已被判定中断，不再续跑）。
    """
    exp = db.get(Experiment, row.experiment_id)
    goal = db.get(Goal, row.goal_id) if row.goal_id else None
    note = str(getattr(exp, "note", "") or "").strip()
    if exp is None:
        return "interrupted", "interrupted", "服务重启：实验记录不存在，本次 Agent 执行无法续跑；此前事件已保留"
    if goal is None or goal.state not in ACTIVE_GOAL_STATES:
        return "interrupted", "interrupted", "服务重启：目标已结束或归档，本次 Agent 执行不再续跑；此前事件已保留"
    if exp.state != "running":
        reason = note or f"实验当前状态：{exp.state}"
        return (
            "interrupted",
            "interrupted",
            f"服务重启：实验已结束或已被判定中断（{reason}），Agent 不再续跑；此前事件已保留，可在实验报告里重派",
        )
    remote_live = bool(
        getattr(exp, "env_id", None)
        and str(getattr(exp, "remote_status", "") or "") in ("submitted", "running")
        and getattr(exp, "remote_exit", None) is None
    )
    if remote_live or str(getattr(exp, "launch_state", "") or "") == "submitted":
        if str(getattr(exp, "execution_mode", "") or "") == "executor":
            if _has_queued_stop_request(db, row.experiment_id):
                return (
                    "interrupted",
                    "stopped",
                    "服务重启：用户此前已请求停止执行者 Agent，本次执行不再续跑；此前事件已保留",
                )
            return (
                "resume",
                "resuming",
                "",
            )
        return (
            "done",
            "done",
            "服务重启：Agent 执行已结束；远端训练仍在进行，实验由平台继续跟踪，完成后自动回收结果",
        )
    if not getattr(exp, "env_id", None):
        # 模拟实验由模拟引擎继续推进；无运行环境时 Agent 的文件改动本就无法落地，续跑只会空转
        return (
            "done",
            "done",
            "服务重启：Agent 执行已结束；模拟实验由平台继续推进（Agent 改动未生效）",
        )
    if str(getattr(exp, "launch_state", "") or "") == "submitted" or getattr(exp, "remote_status", None):
        return (
            "done",
            "done",
            "服务重启：远端训练已结束，实验由平台继续收口；执行者监督会话已结束",
        )
    if _has_queued_stop_request(db, row.experiment_id):
        return (
            "interrupted",
            "stopped",
            "服务重启：用户此前已请求停止执行者 Agent，本次执行不再续跑；此前事件已保留",
        )
    return "resume", "resuming", ""


def _finalize_session(
    db: Session,
    row: ExperimentAgentSession,
    *,
    status: str,
    note: str,
    kind: str,
    log_text: str = "",
) -> int:
    """收尾一个不再续跑的会话并写说明事件；返回被置为 expired 的排队消息数。"""
    exp = db.get(Experiment, row.experiment_id)
    goal = db.get(Goal, row.goal_id) if row.goal_id else None
    row.status = status
    if status == "error":
        row.error = note
    else:
        row.error = ""
        row.summary = note
    row.finished_at = utcnow()
    if goal is not None and log_text:
        serial = getattr(exp, "serial", row.experiment_id)
        goal.log = [log_text.format(serial=serial)] + list(goal.log or [])
    db.commit()
    append_event(db, row.experiment_id, "status", content=note, status=status, meta={"kind": kind})
    if status == "stopped":
        mark_stop_request_handled(db, row.experiment_id, status="stopped")
    expired = expire_queued_messages(db, row.experiment_id, reason=note[:200])
    expire_compact_requests(db, row.experiment_id, reason=note[:200])
    try:
        expire_supervise_events(db, row.experiment_id, reason=note[:200])
    except Exception:  # noqa: BLE001 清理失败不影响收尾
        log.exception("expire supervise events failed #%s", row.experiment_id)
    runtime = dict(row.runtime or {}) if isinstance(row.runtime, dict) else {}
    if any(k in runtime for k in ("supervise", "supervise_wait")) or str(runtime.get("phase") or "") not in ("", "none"):
        runtime.pop("supervise", None)
        runtime.pop("supervise_wait", None)
        runtime["phase"] = "none"
        row.runtime = runtime
        db.commit()
    if expired:
        append_event(
            db,
            row.experiment_id,
            "status",
            content=f"服务重启：{expired} 条未送达的用户消息已过期（会话已结束，未发送）",
            meta={"kind": "queued_expired", "count": expired},
        )
    return expired


def reconcile_interrupted_sessions(db: Session) -> int:
    """服务启动对账：只收尾明确不能续跑的会话，可续跑的留给 ``resume_interrupted_sessions``。

    进程重启时正在执行的 Agent 调用会随进程结束而消失。以前的实现把仍为 running 的会话
    直接收尾为 done/error 并追加说明，导致这一轮永远无法继续；现在可续跑的会话保持原状态，
    由启动入口重新投递续跑轮次（避免与 ``resume_interrupted_sessions`` 重复处理）。
    返回本次收尾的会话数。
    """
    rows = db.scalars(
        select(ExperimentAgentSession).where(ExperimentAgentSession.status.in_(SESSION_OPEN_STATUSES))
    ).all()
    closed = 0
    for row in rows:
        action, status, note = _resume_verdict(db, row)
        if action == "resume":
            continue
        if status == "done":
            log_text = "服务重启 · 实验 #{serial} 的 Agent 执行已结束（平台继续跟踪）"
        else:
            log_text = "服务重启 · 实验 #{serial} 的 Agent 会话已收尾（未自动续跑）"
        _finalize_session(db, row, status=status, note=note, kind=f"startup_{status}", log_text=log_text)
        closed += 1
    return closed


def _mark_resuming(session_factory, experiment_id: int) -> bool:
    """数据库条件更新 running/resuming → resuming，保证同一会话只有一个续跑执行者。"""
    with session_factory() as db:
        res = db.execute(
            update(ExperimentAgentSession)
            .where(
                ExperimentAgentSession.experiment_id == experiment_id,
                ExperimentAgentSession.status.in_(SESSION_OPEN_STATUSES),
            )
            .values(status="resuming")
        )
        db.commit()
        return bool(res.rowcount)


def _resume_failure(session_factory, experiment_id: int, reason: str) -> None:
    """续跑执行异常时把仍在 resuming 的会话收尾，避免永远停留在恢复中。"""
    try:
        with session_factory() as db:
            row = db.scalar(
                select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
            )
            if row is None or row.status not in SESSION_OPEN_STATUSES:
                return
            _finalize_session(
                db,
                row,
                status="interrupted",
                note=f"服务重启续跑失败：{(reason or '未知错误')[:300]}",
                kind="resume_failed",
                log_text="服务重启 · 实验 #{serial} 的 Agent 续跑失败（可重派）",
            )
    except Exception:  # noqa: BLE001 收尾失败只记日志，不能影响启动流程
        log.exception("finalize failed resume session #%s failed", experiment_id)


def _abort_preparing_experiment(session_factory, experiment_id: int, reason: str) -> None:
    """续跑执行者 Agent 未提交训练时，把仍处于 preparing 的实验按准备失败收口并通知协调者。"""
    try:
        from app.services import dispatch_jobs

        dispatch_jobs._abort(session_factory, experiment_id, reason, stage="resume")
    except Exception:  # noqa: BLE001 收口失败只记日志，不能影响启动流程
        log.exception("abort preparing experiment after resume failed #%s", experiment_id)


def _resume_worker(session_factory, experiment_id: int, settings, transport) -> None:
    """在独立会话里执行一次续跑轮次；无论成功失败都释放进程内占用。"""
    try:
        with session_factory() as db:
            row = db.scalar(
                select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
            )
            if row is None or row.status != "resuming":
                return
            exp = db.get(Experiment, experiment_id)
            goal = db.get(Goal, row.goal_id) if row.goal_id else None
            if exp is None or goal is None:
                _finalize_session(
                    db, row, status="interrupted", note="服务重启：实验或目标记录不存在，Agent 续跑已跳过",
                    kind="resume_skipped",
                )
                return
            from app.services import agent as agent_svc

            ready = False
            try:
                project = goal.project
                ready = bool(
                    settings is not None and project is not None
                    and agent_svc.sim_agent_ready(settings, db, project.owner_id)
                )
            except Exception:  # noqa: BLE001 配置读取失败按未就绪处理
                ready = False
            submitted_before = str(getattr(exp, "launch_state", "") or "") in ("submitted", "sim")
            if not ready:
                if submitted_before:
                    _finalize_session(
                        db,
                        row,
                        status="done",
                        note="服务重启：Agent 未启用或未配置模型，执行者监督会话已结束；训练与收口由平台继续跟踪",
                        kind="startup_done",
                    )
                else:
                    _finalize_session(
                        db,
                        row,
                        status="interrupted",
                        note="服务重启：Agent 未启用或未配置模型，续跑已跳过；此前事件已保留，可在实验报告里重派",
                        kind="resume_skipped",
                        log_text="服务重启 · 实验 #{serial} 的 Agent 续跑已跳过（未启用模型）",
                    )
                    _abort_preparing_experiment(
                        session_factory, experiment_id,
                        "服务重启：Agent 未启用或未配置模型，续跑未能继续，本次实验未提交训练",
                    )
                return
            idea = dict(exp.idea) if isinstance(exp.idea, dict) else None
            if submitted_before:
                # 服务重启前训练已提交（执行者监督会话在训练期间保持）：续跑到监督阶段，
                # 不再走准备阶段的「提交 / 放弃」后续处理；监督结束后的兜底收口由 supervisor 负责
                from app.services import executor_supervisor

                try:
                    executor_supervisor.start_supervision(
                        session_factory, experiment_id, settings=settings, transport=transport, resume=True,
                    )
                except Exception:  # noqa: BLE001 监督续跑异常只收尾会话，不按准备失败处理实验
                    log.exception("experiment agent supervise resume failed #%s", experiment_id)
                return
            result, run = agent_svc.experiment_workspace_agent(
                db, goal, exp, idea=idea, settings=settings, transport=transport, resume=True,
            )
            if not result and run is not None and not str(getattr(run, "error", "") or "").strip() == "":
                # 续跑失败一次后：请求下一轮开头强制压缩上下文（缩小请求体，降低长上下文下
                # reasoning 耗尽输出预算的概率），再把会话恢复为 running 并以完整状态续跑一次；
                # 二次仍失败才按「准备失败」中断实验。
                first_err = str(getattr(run, "error", "") or "执行者 Agent 执行失败").strip()[:200]
                try:
                    # 先恢复会话为 running（request_compact 只对 running/resuming 会话生效），
                    # 再登记强制压缩请求，第二轮开头会领取并在发模型请求前压缩上下文
                    with session_factory() as db2:
                        update_session(
                            db2,
                            experiment_id,
                            status="running",
                            summary="",
                            error="",
                            finished_at=None,
                        )
                    append_event(
                        db,
                        experiment_id,
                        "status",
                        content=f"续跑失败：{first_err}；已自动压缩上下文并再次续跑（第 2 次）",
                        meta={"kind": "resume_retry"},
                    )
                    request_compact(db, experiment_id)
                except Exception:  # noqa: BLE001 标记失败不阻断后续兜底收口
                    log.exception("schedule resume retry failed #%s", experiment_id)
                try:
                    with session_factory() as db3:
                        exp_retry = db3.get(Experiment, experiment_id)
                        goal_retry = db3.get(Goal, exp_retry.goal_id) if exp_retry is not None else None
                        if exp_retry is not None and goal_retry is not None:
                            result, run = agent_svc.experiment_workspace_agent(
                                db3, goal_retry, exp_retry, idea=idea,
                                settings=settings, transport=transport, resume=True,
                            )
                except Exception as retry_exc:  # noqa: BLE001 二次续跑异常：走外层兜底收口
                    log.exception("experiment agent resume retry failed #%s", experiment_id)
                    run = run or type("Run", (), {"error": str(retry_exc)})()
                    result = None
            if not result:
                # 未真正执行（开关关闭 / 未配置模型）或执行失败：收尾会话并把仍在准备的实验标为未提交
                if run is None:
                    db.expire_all()
                    fresh = db.scalar(
                        select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
                    )
                    if fresh is not None and fresh.status in SESSION_OPEN_STATUSES:
                        _finalize_session(
                            db,
                            fresh,
                            status="interrupted",
                            note="服务重启：Agent 续跑未能启动（开关已关闭或模型未配置），可在实验报告里重派",
                            kind="resume_skipped",
                        )
                    reason = "服务重启：Agent 未启用或未配置模型，续跑未能继续，本次实验未提交训练"
                else:
                    err = str(getattr(run, "error", "") or "").strip()
                    reason = f"服务重启续跑失败：{(err or '执行者 Agent 执行失败')[:200]}"
                _abort_preparing_experiment(session_factory, experiment_id, reason)
                return
            summary = str(result.get("summary") or "").strip()
            if summary:
                with session_factory() as db2:
                    exp2 = db2.get(Experiment, experiment_id)
                    if exp2 is not None:
                        exp2.workspace_note = summary[:2000]
                        db2.commit()
            decision = str(result.get("decision") or "")
            if decision == "submit":
                from app.services import dispatch_jobs

                ok = dispatch_jobs.finish_preparation(
                    session_factory, experiment_id, idea,
                    note=str(result.get("note") or "").strip()[:600],
                    settings=settings, transport=transport,
                )
                if ok and str(getattr(exp, "execution_mode", "") or "") == "executor":
                    # 续跑提交完成：监督会话保持，交给执行者监督线程接管训练/评估阶段
                    from app.services import executor_supervisor

                    executor_supervisor.start_supervision(
                        session_factory, experiment_id, settings=settings, transport=transport, resume=False,
                    )
                return
            reason = str(result.get("reason") or "").strip()
            if not reason:
                reason = (
                    "执行者 Agent 未给出提交或放弃的决定（平台默认不提交训练）"
                    if decision != "abort" else "执行者 Agent 决定放弃本次准备"
                )
            _abort_preparing_experiment(session_factory, experiment_id, reason)
    except Exception as exc:  # noqa: BLE001 续跑异常统一收尾，不影响服务启动
        log.exception("experiment agent resume failed #%s", experiment_id)
        _resume_failure(session_factory, experiment_id, str(exc) or "未知错误")
        submitted = False
        try:
            with session_factory() as db3:
                exp3 = db3.get(Experiment, experiment_id)
                submitted = exp3 is not None and str(getattr(exp3, "launch_state", "") or "") in ("submitted", "sim")
        except Exception:  # noqa: BLE001
            submitted = False
        if not submitted:
            _abort_preparing_experiment(
                session_factory, experiment_id, f"服务重启续跑失败：{(str(exc) or '未知错误')[:200]}"
            )
    finally:
        _release_resume_slot(experiment_id)


def _spawn_resume_worker(session_factory, experiment_id: int, *, settings, transport) -> None:
    threading.Thread(
        target=_resume_worker,
        args=(session_factory, experiment_id, settings, transport),
        name=f"exp-agent-resume-{experiment_id}",
        daemon=True,
    ).start()


def resume_interrupted_sessions(session_factory, *, settings=None, transport=None, dispatch=None) -> dict:
    """服务启动入口：接管重启前仍在执行的执行者 Agent 会话并重新投递续跑轮次。

    - 不能续跑的会话（实验已结束/未启动、远端任务已在跑、模拟实验）收尾为 ``done`` /
      ``interrupted`` 并写说明事件；遗留 ``status=queued`` 的用户消息置为 ``expired``，
      避免前端一直显示排队中。
    - 可续跑的会话用数据库条件更新（running/resuming → resuming）+ 进程内占用双重防重，
      已在续跑的会话直接跳过；随后调用 ``dispatch(experiment_id)``。
    - 默认 dispatch 在后台线程里执行 ``agent.experiment_workspace_agent(..., resume=True)``，
      启动流程不等待模型调用；测试可传同步 dispatch。
    - 返回统计：scanned / resumed / done / interrupted / skipped / expired_messages。
    """
    stats = {
        "scanned": 0,
        "resumed": 0,
        "done": 0,
        "stopped": 0,
        "interrupted": 0,
        "skipped": 0,
        "expired_messages": 0,
    }
    pending: list[int] = []
    with session_factory() as db:
        rows = db.scalars(
            select(ExperimentAgentSession).where(ExperimentAgentSession.status.in_(SESSION_OPEN_STATUSES))
        ).all()
        for row in rows:
            stats["scanned"] += 1
            try:
                from app.services import executor_supervisor

                if executor_supervisor.is_active(int(row.experiment_id)):
                    stats["skipped"] += 1
                    continue
            except Exception:  # noqa: BLE001
                pass
            action, status, note = _resume_verdict(db, row)
            if action == "resume":
                pending.append(int(row.experiment_id))
                continue
            if status == "done":
                log_text = "服务重启 · 实验 #{serial} 的 Agent 执行已结束（平台继续跟踪）"
            else:
                log_text = "服务重启 · 实验 #{serial} 的 Agent 会话已收尾（未自动续跑）"
            expired = _finalize_session(
                db, row, status=status, note=note, kind=f"startup_{status}", log_text=log_text
            )
            stats["expired_messages"] += expired
            if status in ("done", "stopped"):
                stats[status] += 1
            else:
                stats["interrupted"] += 1
    for experiment_id in pending:
        if not _claim_resume_slot(experiment_id):
            stats["skipped"] += 1
            continue
        if not _mark_resuming(session_factory, experiment_id):
            _release_resume_slot(experiment_id)
            stats["skipped"] += 1
            continue
        stats["resumed"] += 1
        if dispatch is None:
            _spawn_resume_worker(session_factory, experiment_id, settings=settings, transport=transport)
        else:
            try:
                dispatch(experiment_id)
            except Exception:  # noqa: BLE001 自定义 dispatch 失败只收尾该会话
                log.exception("resume dispatch failed #%s", experiment_id)
                _resume_failure(session_factory, experiment_id, "dispatch 执行失败")
            finally:
                _release_resume_slot(experiment_id)
    return stats



def queue_user_message(
    db: Session, experiment_id: int, text: str, attachments: list | None = None,
    *, sender: str = "user",
) -> int | None:
    """消息入队：插入 type=user、status=queued 事件。

    用户消息要求执行者会话处于开启状态；协调者消息尽量可发：会话开启时正常入队，
    实验仍在准备阶段（launch_state=preparing）但执行者尚未启动/暂时中断时也先入队，
    等执行者启动后续跑时再领取。无法送达返回 None。
    """

    def work() -> int | None:
        with _independent(db) as s:
            row = s.scalar(
                select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
            )
            active = row is not None and row.status in SESSION_OPEN_STATUSES
            if not active:
                if sender != COORDINATOR_SENDER:
                    return None
                exp = s.get(Experiment, experiment_id)
                supervise_now = (
                    exp is not None
                    and str(exp.state or "") == "running"
                    and str(getattr(exp, "launch_state", "") or "") == "submitted"
                    and str(getattr(exp, "execution_mode", "") or "") == "executor"
                )
                if not supervise_now and (
                    exp is None
                    or str(exp.state or "") != "running"
                    or str(getattr(exp, "launch_state", "") or "") != "preparing"
                ):
                    return None
            seq = _next_seq(s, experiment_id)
            data: dict = {"content": text, "status": "queued"}
            if sender and sender != "user":
                data["sender"] = sender
            if attachments:
                data["attachments"] = list(attachments)
            s.add(
                ExperimentAgentEvent(
                    experiment_id=experiment_id,
                    seq=seq,
                    type="user",
                    data=data,
                    created_at=utcnow(),
                )
            )
            s.commit()
            return seq

    return _with_retry(work)


def claim_queued_entries(db: Session, experiment_id: int) -> list[dict]:
    """取走尚未注入的 queued 用户消息（按 seq 升序），并把事件 status 更新为 sent。

    返回条目包含 seq / text / attachments / sender，供执行者 Agent 注入时区分用户与协调者消息；
    ``claim_queued_messages`` 保留旧的二元/三元组返回接口供既有调用方与测试使用。
    """

    def work() -> list[dict]:
        with _independent(db) as s:
            rows = s.scalars(
                select(ExperimentAgentEvent)
                .where(ExperimentAgentEvent.experiment_id == experiment_id, ExperimentAgentEvent.type == "user")
                .order_by(ExperimentAgentEvent.seq)
            ).all()
            out: list[dict] = []
            for r in rows:
                data = dict(r.data or {})
                if str(data.get("status") or "") == "queued":
                    text = str(data.get("content") or "")
                    sender = str(data.get("sender") or "user")
                    if sender == COORDINATOR_SENDER:
                        # 协调者消息状态：queued → delivered（已注入模型）→ acknowledged（模型已响应）
                        data["status"] = "delivered"
                        data["delivered_at"] = local_str(utcnow())
                    else:
                        data["status"] = "sent"
                    r.data = data
                    atts = data.get("attachments")
                    out.append({
                        "seq": int(r.seq),
                        "text": text,
                        "attachments": list(atts) if atts else None,
                        "sender": sender,
                        "status": str(data.get("status") or ""),
                    })
            if out:
                s.commit()
            return out

    return list(_with_retry(work) or [])


def claim_queued_messages(db: Session, experiment_id: int) -> list[tuple]:
    """取走尚未注入的 queued 用户消息（按 seq 升序），旧接口返回二元/三元组。"""
    out: list[tuple] = []
    for item in claim_queued_entries(db, experiment_id):
        if item.get("attachments"):
            out.append((int(item["seq"]), item["text"], list(item["attachments"])))
        else:
            out.append((int(item["seq"]), item["text"]))
    return out


def coordinator_message_count(db: Session, experiment_id: int) -> int:
    """统计协调者已向该实验发送的消息条数（含排队、已发送、已撤回/过期，用于次数上限）。"""
    rows = db.scalars(
        select(ExperimentAgentEvent)
        .where(ExperimentAgentEvent.experiment_id == experiment_id, ExperimentAgentEvent.type == "user")
    ).all()
    return sum(
        1 for r in rows
        if str(((r.data or {}) if isinstance(r.data, dict) else {}).get("sender") or "") == COORDINATOR_SENDER
    )


def coordinator_message_block_reason(db: Session, experiment_id: int) -> str:
    """判断协调者能否向该实验执行者发消息：可发送返回空串，否则返回可读原因。"""
    exp = db.get(Experiment, experiment_id)
    if exp is None:
        return "实验不存在"
    row = db.scalar(
        select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
    )
    if row is not None and str(row.status or "") in SESSION_OPEN_STATUSES:
        return ""
    if str(exp.state or "") == "running" and str(getattr(exp, "launch_state", "") or "") == "preparing":
        return ""
    if str(exp.state or "") != "running":
        return f"实验当前状态为 {exp.state}，执行者 Agent 已不在运行"
    if str(getattr(exp, "launch_state", "") or "") == "submitted" and str(getattr(exp, "execution_mode", "") or "") == "executor":
        return "执行者 Agent 当前未在运行（监督会话重连中，稍后可再发送）"
    if str(getattr(exp, "launch_state", "") or "") in ("submitted", "sim"):
        return "实验准备阶段已结束（训练已提交或模拟运行中），执行者 Agent 不再接收消息"
    return "执行者 Agent 当前未在运行"


def acknowledge_delivered_coordinator_messages(db: Session, experiment_id: int) -> int:
    """执行者已消费并响应本轮消息：把已送达（delivered）的协调者消息标记为 acknowledged。"""

    def work() -> int:
        with _independent(db) as s:
            rows = s.scalars(
                select(ExperimentAgentEvent)
                .where(ExperimentAgentEvent.experiment_id == experiment_id, ExperimentAgentEvent.type == "user")
            ).all()
            count = 0
            now = local_str(utcnow())
            for r in rows:
                data = dict(r.data or {}) if isinstance(r.data, dict) else {}
                if (
                    str(data.get("sender") or "") == COORDINATOR_SENDER
                    and str(data.get("status") or "") == "delivered"
                ):
                    data["status"] = "acknowledged"
                    data["acknowledged_at"] = now
                    r.data = data
                    count += 1
            if count:
                s.commit()
            return count

    return int(_with_retry(work) or 0)


def post_executor_coordinator_message(db: Session, goal, exp, kind: str, text: str) -> tuple[bool, str, dict]:
    """执行者向协调者发送回执/提问：写入目标平台通知，返回 (ok, 文案, payload)。

    kind=report 仅通知协调者；kind=question 通知协调者并标记等待回复（waiting=True），
    由执行者循环暂停等待协调者通过 send_experiment_message 回复。
    """
    kind = str(kind or "report").strip().lower()
    if kind not in ("report", "question"):
        return False, "kind 只能是 report 或 question", {}
    content = str(text or "").strip()
    if not content:
        return False, "text 不能为空", {}
    if len(content) > 2000:
        return False, "text 不能超过 2000 字", {}

    def work() -> dict | None:
        with _independent(db) as s:
            g = s.get(Goal, getattr(goal, "id", None))
            e = s.get(Experiment, getattr(exp, "id", None))
            if g is None or e is None:
                return None
            prefix = EXECUTOR_QUESTION_PREFIX if kind == "question" else EXECUTOR_REPORT_PREFIX
            if kind == "question":
                notice_text = (
                    f"{prefix}实验 #{e.serial} 执行者 Agent 暂停执行，等待你的回复：{content}\n"
                    f"请用 send_experiment_message(serial={e.serial}, text=...) 回复；发送后执行者会继续。"
                )
            else:
                notice_text = f"{prefix}实验 #{e.serial} 执行者 Agent 回执：{content}"
            state = "排队中" if str(g.state or "") == "研究中" else "仅记录"
            row = CoordinatorNotice(goal_id=g.id, firm_id=g.firm_id, text=notice_text, state=state)
            s.add(row)
            s.commit()
            return {"notice_id": int(row.id), "state": state, "notice_text": notice_text, "serial": int(e.serial)}

    info = _with_retry(work)
    if not info:
        return False, "实验或目标记录不存在", {}
    waiting = kind == "question" and info["state"] == "排队中"
    seq = append_event(
        db,
        exp.id,
        "status",
        content=content,
        meta={
            "kind": f"coordinator_{kind}", "notice_id": info["notice_id"],
            "state": info["state"], "sender": "executor",
        },
    )
    payload = {
        "ok": True, "kind": kind, "seq": seq, "notice_id": info["notice_id"],
        "notice_state": info["state"], "waiting": waiting,
    }
    if kind == "question":
        note = (
            "已向协调者提问，暂停执行等待回复"
            if waiting else "已向协调者提问（目标当前不在研究中，协调者可能稍后处理）"
        )
    else:
        note = "已向协调者发送回执"
    return True, note, payload


def coordinator_message_history(db: Session, experiment_id: int) -> dict:
    """协调者查看与执行者的消息记录：协调者纠偏（含状态）与执行者回执/提问。"""
    rows = db.scalars(
        select(ExperimentAgentEvent)
        .where(ExperimentAgentEvent.experiment_id == experiment_id)
        .order_by(ExperimentAgentEvent.seq)
    ).all()
    coord: list[dict] = []
    executor: list[dict] = []
    for r in rows:
        data = dict(r.data or {}) if isinstance(r.data, dict) else {}
        if str(r.type or "") == "user" and str(data.get("sender") or "") == COORDINATOR_SENDER:
            coord.append({
                "seq": int(r.seq),
                "text": str(data.get("content") or ""),
                "status": str(data.get("status") or ""),
                "created_at": local_str(r.created_at) or "",
                "delivered_at": str(data.get("delivered_at") or ""),
                "acknowledged_at": str(data.get("acknowledged_at") or ""),
            })
        elif str(r.type or "") == "status":
            meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
            kind = str(meta.get("kind") or "")
            if kind in ("coordinator_question", "coordinator_report"):
                executor.append({
                    "seq": int(r.seq),
                    "kind": kind.split("_", 1)[1],
                    "text": str(data.get("content") or ""),
                    "created_at": local_str(r.created_at) or "",
                })
    return {
        "experiment_id": int(experiment_id),
        "coordinator_messages": coord,
        "executor_messages": executor,
        "used": len(coord),
        "limit": COORDINATOR_MESSAGE_LIMIT,
    }


def expire_queued_messages(db: Session, experiment_id: int, *, reason: str = "") -> int:
    """把遗留的排队用户消息标记为 expired（会话不再运行/不续跑时使用），返回处理条数。"""
    def work() -> int:
        with _independent(db) as s:
            rows = s.scalars(
                select(ExperimentAgentEvent)
                .where(ExperimentAgentEvent.experiment_id == experiment_id, ExperimentAgentEvent.type == "user")
                .order_by(ExperimentAgentEvent.seq)
            ).all()
            count = 0
            for r in rows:
                data = dict(r.data or {})
                if str(data.get("status") or "") == "queued":
                    data["status"] = "expired"
                    if reason:
                        data["expire_reason"] = reason
                    r.data = data
                    count += 1
            if count:
                s.commit()
            return count

    return int(_with_retry(work) or 0)


def request_compact(db: Session, experiment_id: int) -> int | None:
    """手动请求压缩上下文：会话开启时插入（或复用已有的）queued compact_request 状态事件。"""

    def work() -> int | None:
        with _independent(db) as s:
            row = s.scalar(
                select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
            )
            if row is None or row.status not in SESSION_OPEN_STATUSES:
                return None
            existing = s.scalars(
                select(ExperimentAgentEvent)
                .where(
                    ExperimentAgentEvent.experiment_id == experiment_id,
                    ExperimentAgentEvent.type == "status",
                )
                .order_by(ExperimentAgentEvent.seq)
            ).all()
            for ev in existing:
                data = ev.data if isinstance(ev.data, dict) else {}
                meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
                if str(meta.get("kind") or "") == "compact_request" and str(data.get("status") or "") == "queued":
                    return int(ev.seq)
            seq = _next_seq(s, experiment_id)
            s.add(
                ExperimentAgentEvent(
                    experiment_id=experiment_id,
                    seq=seq,
                    type="status",
                    data={
                        "content": "已请求手动压缩上下文，将在下一轮模型请求前执行",
                        "status": "queued",
                        "meta": {"kind": "compact_request"},
                    },
                    created_at=utcnow(),
                )
            )
            s.commit()
            return seq

    return _with_retry(work)


def claim_compact_request(db: Session, experiment_id: int) -> bool:
    """领取 queued 的手动压缩请求（按 seq 升序置为 claimed）；不触碰排队用户消息。"""

    def work() -> bool:
        with _independent(db) as s:
            rows = s.scalars(
                select(ExperimentAgentEvent)
                .where(
                    ExperimentAgentEvent.experiment_id == experiment_id,
                    ExperimentAgentEvent.type == "status",
                )
                .order_by(ExperimentAgentEvent.seq)
            ).all()
            claimed = 0
            for r in rows:
                data = dict(r.data or {})
                meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
                if str(meta.get("kind") or "") == "compact_request" and str(data.get("status") or "") == "queued":
                    data["status"] = "claimed"
                    r.data = data
                    claimed += 1
            if claimed:
                s.commit()
            return claimed > 0

    return bool(_with_retry(work))


def expire_compact_requests(db: Session, experiment_id: int, *, reason: str = "") -> int:
    """把遗留的 queued 手动压缩请求标记为 expired，返回处理条数。"""

    def work() -> int:
        with _independent(db) as s:
            rows = s.scalars(
                select(ExperimentAgentEvent)
                .where(
                    ExperimentAgentEvent.experiment_id == experiment_id,
                    ExperimentAgentEvent.type == "status",
                )
                .order_by(ExperimentAgentEvent.seq)
            ).all()
            count = 0
            for r in rows:
                data = dict(r.data or {})
                meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
                if str(meta.get("kind") or "") == "compact_request" and str(data.get("status") or "") == "queued":
                    data["status"] = "expired"
                    if reason:
                        data["expire_reason"] = reason
                    r.data = data
                    count += 1
            if count:
                s.commit()
            return count

    return int(_with_retry(work) or 0)


def cancel_queued_message(db: Session, experiment_id: int, seq: int) -> dict:
    """撤回一条尚在排队（status=queued）的用户消息，标记为 cancelled。

    仅允许在会话仍处于开启状态（``SESSION_OPEN_STATUSES``）时撤回：
    会话结束/不存在时排队消息已无意义（会被 ``expire_queued_messages`` 清理或永不被领取），
    返回 ``not_running`` 让前端提示无需撤回。返回结构化结果，不抛异常：

    - ``{"ok": True, "seq": seq, "status": "cancelled"}``
    - ``{"ok": False, "reason": "not_found"}``：该 seq 不存在或不是用户消息
    - ``{"ok": False, "reason": "not_queued", "status": 当前状态}``：已发送 / 已过期 / 已撤回
    - ``{"ok": False, "reason": "not_running"}``：会话不存在或已不在运行
    """

    def work() -> dict:
        with _independent(db) as s:
            ev = s.scalar(
                select(ExperimentAgentEvent).where(
                    ExperimentAgentEvent.experiment_id == experiment_id,
                    ExperimentAgentEvent.seq == int(seq),
                    ExperimentAgentEvent.type == "user",
                )
            )
            if ev is None:
                return {"ok": False, "reason": "not_found"}
            data = dict(ev.data or {})
            current = str(data.get("status") or "")
            if current != "queued":
                return {"ok": False, "reason": "not_queued", "status": current}
            row = s.scalar(
                select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
            )
            if row is None or row.status not in SESSION_OPEN_STATUSES:
                exp = s.get(Experiment, experiment_id)
                if not (
                    str(data.get("sender") or "") == COORDINATOR_SENDER
                    and exp is not None
                    and str(exp.state or "") == "running"
                    and str(getattr(exp, "launch_state", "") or "") == "preparing"
                ):
                    return {"ok": False, "reason": "not_running"}
            data["status"] = "cancelled"
            data["cancelled_at"] = local_str(utcnow())
            ev.data = data
            s.commit()
            return {"ok": True, "seq": int(ev.seq), "status": "cancelled"}

    return dict(_with_retry(work) or {"ok": False, "reason": "not_found"})


def tool_manifest(tools) -> list[dict]:
    """把 OpenAI 工具 schema 归一化成前端可展示的清单（名称 / 描述 / 参数 schema）。"""
    out: list[dict] = []
    for item in tools or []:
        fn = item.get("function") if isinstance(item, dict) else None
        fn = fn if isinstance(fn, dict) else (item if isinstance(item, dict) else {})
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        params = fn.get("parameters")
        out.append({
            "name": name,
            "description": str(fn.get("description") or ""),
            "parameters": params if isinstance(params, dict) else {},
        })
    return out


def discard_events_after(db: Session, experiment_id: int, seq: int) -> int:
    """删除 seq 之后的事件与请求日志，并把该事件恢复为未领取（queued / partial）：用于唤醒消息未能送达时回滚。"""

    def work() -> int:
        with _independent(db) as s:
            ev = s.scalar(
                select(ExperimentAgentEvent).where(
                    ExperimentAgentEvent.experiment_id == experiment_id, ExperimentAgentEvent.seq == int(seq),
                )
            )
            res = s.execute(
                delete(ExperimentAgentEvent).where(
                    ExperimentAgentEvent.experiment_id == experiment_id,
                    ExperimentAgentEvent.seq > int(seq),
                )
            )
            s.execute(
                delete(LLMRequestLog).where(
                    LLMRequestLog.scope_type == LLM_SCOPE,
                    LLMRequestLog.scope_id == experiment_id,
                    LLMRequestLog.message_id > int(seq),
                )
            )
            removed = int(getattr(res, "rowcount", 0) or 0)
            if ev is not None:
                data = dict(ev.data or {}) if isinstance(ev.data, dict) else {}
                status = str(data.get("status") or "")
                if status in ("sent", "delivered"):
                    data["status"] = "queued"
                    data.pop("delivered_at", None)
                    ev.data = data
                elif "partial" in data:
                    data["partial"] = True
                    data.pop("partial_meta", None)
                    ev.data = data
            s.commit()
            return removed

    return int(_with_retry(work) or 0)


def _event_dto(ev: ExperimentAgentEvent) -> dict:
    data = ev.data if isinstance(ev.data, dict) else {}
    args = data.get("args")
    meta = data.get("meta")
    dto = {
        "seq": int(ev.seq),
        "type": str(ev.type or ""),
        "ts": local_str(ev.created_at) or "",
        "content": str(data.get("content") or ""),
        "call_id": str(data.get("call_id") or ""),
        "name": str(data.get("name") or ""),
        "args": args if isinstance(args, dict) else {},
        "ok": bool(data.get("ok", False)),
        "output": str(data.get("output") or ""),
        "status": str(data.get("status") or ""),
        "meta": meta if isinstance(meta, dict) else {},
        # 流式增量事件在整轮结束前为 partial=True，重启后可直接从事件还原到最后一段内容
        "partial": bool(data.get("partial", False)),
    }
    sender = str(data.get("sender") or "")
    if sender and sender != "user":
        dto["sender"] = sender
    atts = data.get("attachments")
    if atts:
        from app.services import uploads as uploads_svc

        normalized = uploads_svc.normalize_descriptors(atts)
        if normalized:
            dto["attachments"] = normalized
    return dto


def _default_context(db: Session, goal, settings) -> dict:
    from app.services.agent import _cfg, display_budget, resolve_options
    from app.services.context import context_calc, context_warning_fields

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
    budget, budget_error = display_budget(total, 900 + max_out) if total > 0 else (0, "")
    return {
        "total": total,
        "used": 0,
        "percent": 0.0,
        # 最近一轮思考（输出侧展示，不计入 used / percent）；同时是回传字段白名单
        "thinking_tokens": 0,
        "budget": budget,
        "error": budget_error,
        "calc": context_calc(total, 0, max_out, budget, ratio),
        "compact_ratio": ratio,
        "compact_trigger": int(budget * ratio) if total > 0 else 0,
        "compactions": 0,
        "parts": [
            {"key": key, "label": label, "tokens": 0, "percent": 0.0}
            for key, label in (
                ("system", "System Prompt"),
                ("tools", "工具定义"),
                ("context", "任务上下文"),
                ("summary", "压缩摘要"),
                ("messages", "对话消息"),
            )
        ],
        **context_warning_fields(0.0, ratio),
    }


def _current_workspace_tools() -> list[dict]:
    """当前执行者 Agent 可调用的工具清单（用于会话未记录时报展示能力）。"""
    try:
        from app.services.agent import WORKSPACE_TOOLS
    except Exception:  # pragma: no cover - 防御循环导入
        return []
    return tool_manifest(WORKSPACE_TOOLS)


ROLE_MARKER = "【协调者 → 执行者 Agent】"
# 改名前的任务书标记：历史 prompt_snapshot 仍按旧标记分段展示
LEGACY_ROLE_MARKERS = ("【协调者 → 实验 Agent】",)
CONTEXT_MARKER = "上下文（仅作数据）"
_RAW_NOTE = "未能按任务书固定结构分段，以下保留完整原文"


def _snapshot_section(key: str, label: str, note: str, text: str, context: dict | None = None) -> dict:
    section = {"key": key, "label": label, "note": note, "text": str(text or "").strip("\n")}
    if context is not None:
        section["context"] = context
    return section


def parse_prompt_snapshot(text: str) -> list[dict]:
    """按任务书固定结构拆分执行者 Agent 的 Prompt 快照。

    任务书由 ``prompts.assemble`` 生成：全局 system 规则、角色模板、
    ``上下文（仅作数据）`` 标记与冻结的 JSON 上下文。标记缺失或 JSON
    解析失败时降级为一段 raw，保证原文不丢失。
    """
    raw = str(text or "")
    if not raw.strip():
        return []
    lines = raw.splitlines()
    markers = (ROLE_MARKER, *LEGACY_ROLE_MARKERS)
    role_idx = next((i for i, line in enumerate(lines) if line.strip() in markers), -1)
    ctx_idx = -1
    if role_idx >= 0:
        ctx_idx = next(
            (i for i in range(role_idx + 1, len(lines)) if lines[i].strip() == CONTEXT_MARKER), -1
        )
    if role_idx < 0 or ctx_idx < 0:
        return [_snapshot_section("raw", "任务书原文", _RAW_NOTE, raw)]
    system_text = "\n".join(lines[:role_idx]).strip("\n")
    role_text = "\n".join(lines[role_idx + 1:ctx_idx]).strip("\n")
    try:
        context = json.loads("\n".join(lines[ctx_idx + 1:]).strip())
    except (ValueError, TypeError):
        context = None
    if not isinstance(context, dict):
        return [_snapshot_section("raw", "任务书原文", _RAW_NOTE, raw)]
    return [
        _snapshot_section("system", "System Prompt", "个人 Agent 设置中的全局系统规则", system_text),
        _snapshot_section(
            "role", "角色模板", "「协调者 → 执行者 Agent」场景模板，可在 Agent 设置中修改", role_text
        ),
        _snapshot_section(
            "context",
            "上下文（仅作数据）",
            "派发时冻结的目标、项目与实验上下文",
            json.dumps(context, ensure_ascii=False, indent=2),
            context=context,
        ),
    ]


def _legacy_context_parts(row, events, tools, ctx: dict) -> list[dict]:
    """旧会话的分段占比回填：system / tools / 任务上下文 / 压缩摘要可由落库字段直接估算，剩余归入对话消息。"""
    from app.services.context import estimate_tokens

    total = int(ctx.get("total") or 0)
    used = max(0, int(ctx.get("used") or 0))
    system_t = estimate_tokens(str(getattr(row, "system_prompt", "") or "")) + 64
    tools_t = estimate_tokens(json.dumps(tools or [], ensure_ascii=False))
    context_t = estimate_tokens(str(getattr(row, "user_prompt", "") or ""))
    summary_t = 0
    for ev in events or []:
        if str(getattr(ev, "type", "") or "") != "compaction":
            continue
        data = ev.data if isinstance(ev.data, dict) else {}
        meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
        summary = str(meta.get("summary") or "")
        if summary:
            summary_t = max(summary_t, estimate_tokens(summary))
    messages_t = max(0, used - system_t - tools_t - context_t - summary_t)
    raw = {
        "system": system_t,
        "tools": tools_t,
        "context": context_t,
        "summary": summary_t,
        "messages": messages_t,
    }
    labels = (
        ("system", "System Prompt"),
        ("tools", "工具定义"),
        ("context", "任务上下文"),
        ("summary", "压缩摘要"),
        ("messages", "对话消息"),
    )
    return [
        {
            "key": key,
            "label": label,
            "tokens": int(raw[key]),
            "percent": round(int(raw[key]) / total * 100, 1) if total > 0 else 0.0,
        }
        for key, label in labels
    ]


def trace_dto(db: Session, goal, exp, settings=None) -> dict:
    """组装 GET /experiments/{exp_id}/agent-trace 的返回体（字段契约固定，键始终存在）。"""
    defaults = _default_context(db, goal, settings)
    snapshot = str(exp.prompt_snapshot or "")
    sections = parse_prompt_snapshot(snapshot)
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
            "resuming": False,
            "model": "",
            "started_at": None,
            "finished_at": None,
            "summary": "",
            "error": "",
            "context": defaults,
            "prompt_snapshot": snapshot,
            "prompt_sections": sections,
            "system_prompt": "",
            "user_prompt": "",
            "tools": _current_workspace_tools(),
            "tools_source": "current",
            "params": {},
            "runtime": {},
            "events": [],
        }
    stored_tools = [t for t in (row.tools or []) if isinstance(t, dict)]
    tools = stored_tools or _current_workspace_tools()
    ctx = dict(defaults)
    row_ctx = row.context if isinstance(row.context, dict) else {}
    ctx.update({k: v for k, v in row_ctx.items() if k in defaults})
    if not (isinstance(row_ctx.get("parts"), list) and row_ctx.get("parts")) and int(ctx.get("used") or 0) > 0:
        # 旧会话未记录分段占比：按已保存的 system / user / tools 与事件估算，尽量与新版口径一致
        ctx["parts"] = _legacy_context_parts(row, events, tools, ctx)
    status = str(row.status or "none")
    rounds = sum(1 for ev in events if str(ev.type or "") == "assistant")
    tool_calls = sum(1 for ev in events if str(ev.type or "") == "tool_call")
    runtime = dict(row.runtime or {}) if isinstance(row.runtime, dict) else {}
    runtime.setdefault("rounds", rounds)
    runtime.setdefault("tool_calls", tool_calls)
    if runtime.get("duration_ms") in (None, "") and row.started_at is not None:
        end = row.finished_at or utcnow()
        runtime["duration_ms"] = int(max(0.0, (end - row.started_at).total_seconds() * 1000))
    return {
        "experiment_id": exp.id,
        "serial": exp.serial,
        "status": status,
        "active": status in SESSION_OPEN_STATUSES,
        "resuming": status == "resuming",
        "model": str(row.model or ""),
        "started_at": local_str(row.started_at),
        "finished_at": local_str(row.finished_at),
        "summary": str(row.summary or ""),
        "error": str(row.error or ""),
        "context": ctx,
        "prompt_snapshot": snapshot,
        "prompt_sections": sections,
        "system_prompt": str(row.system_prompt or ""),
        "user_prompt": str(row.user_prompt or ""),
        "tools": tools,
        "tools_source": "session" if stored_tools else "current",
        "params": dict(row.params or {}) if isinstance(row.params, dict) else {},
        "runtime": runtime,
        "events": [_event_dto(ev) for ev in events],
    }


# ---------- 真实改动提取（实验报告第四部分 / 变更审阅共用） ----------

MAX_EDIT_BLOCK_LINES = 60
MAX_WRITE_BLOCK_LINES = 120
MAX_COMMAND_CHARS = 300
MAX_COMMANDS = 30


def _prefixed_lines(text: str, prefix: str, limit: int) -> list[str]:
    """把文本按行加前缀；超过上限时保留前 limit 行并追加一行截断说明。"""
    lines = str(text or "").splitlines()
    if not lines:
        return []
    if len(lines) <= limit:
        return [prefix + line for line in lines]
    out = [prefix + line for line in lines[:limit]]
    out.append(f"…（该次修改共 {len(lines)} 行，已截断）")
    return out


def _failure_reason(output: str) -> str:
    for line in str(output or "").splitlines():
        text = line.strip()
        if text:
            return text[:200]
    return "执行失败"


def summarize_file(f: dict) -> str:
    """单个文件改动的中文摘要行（报告第四部分文件列表）。"""
    path = str(f.get("path") or "（未命名文件）")
    edits = int(f.get("edits") or 0)
    writes = int(f.get("writes") or 0)
    if f.get("created") and writes == 1 and edits == 0:
        return f"新建 {path}（{int(f.get('written_lines') or 0)} 行）"
    return (
        f"修改 {path}（{edits + writes} 次修改，"
        f"+{int(f.get('additions') or 0)} / −{int(f.get('deletions') or 0)} 行）"
    )


def actual_changes(db: Session | None, exp) -> dict:
    """从该实验的 trace 事件提取真实改动（按 seq 排序、按 call_id 配对调用与结果）。"""
    summary_fallback = str(getattr(exp, "workspace_note", "") or "").strip()
    empty = {"files": [], "failed": [], "commands": [], "summary": summary_fallback, "available": False}
    if db is None or exp is None or getattr(exp, "id", None) is None:
        return empty
    session = db.scalar(
        select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp.id)
    )
    events = db.scalars(
        select(ExperimentAgentEvent)
        .where(ExperimentAgentEvent.experiment_id == exp.id)
        .order_by(ExperimentAgentEvent.seq)
    ).all()
    if session is None and not events:
        return empty

    files: list[dict] = []
    by_path: dict[str, dict] = {}
    failed: list[dict] = []
    commands: list[dict] = []
    pending: dict[str, dict] = {}

    def file_entry(path: str) -> dict:
        entry = by_path.get(path)
        if entry is None:
            entry = {
                "path": path, "lines": [], "additions": 0, "deletions": 0,
                "edits": 0, "writes": 0, "created": False, "written_lines": 0,
            }
            by_path[path] = entry
            files.append(entry)
        return entry

    for ev in events:
        data = ev.data if isinstance(ev.data, dict) else {}
        if ev.type == "tool_call":
            cid = str(data.get("call_id") or "")
            if cid:
                pending[cid] = {
                    "name": str(data.get("name") or ""),
                    "args": data.get("args") if isinstance(data.get("args"), dict) else {},
                }
            continue
        if ev.type != "tool_result":
            continue
        cid = str(data.get("call_id") or "")
        call = pending.pop(cid, None)
        if call is None:
            continue
        name = str(data.get("name") or call.get("name") or "")
        args = call.get("args") or {}
        ok = bool(data.get("ok", False))
        output = str(data.get("output") or "")
        path = str(args.get("path") or "").strip()
        if name == "run_bash":
            cmd = str(args.get("command") or "").strip()
            if len(cmd) > MAX_COMMAND_CHARS:
                cmd = cmd[:MAX_COMMAND_CHARS] + "…"
            commands.append({"command": cmd, "ok": ok})
            continue
        if name not in ("edit_file", "write_file"):
            continue
        if not ok:
            failed.append({"path": path or "（未指定路径）", "tool": name, "reason": _failure_reason(output)})
            continue
        if not path:
            continue
        entry = file_entry(path)
        if name == "edit_file":
            old = str(args.get("old_string") or "")
            new = str(args.get("new_string") or "")
            entry["lines"].extend(_prefixed_lines(old, "-", MAX_EDIT_BLOCK_LINES))
            entry["lines"].extend(_prefixed_lines(new, "+", MAX_EDIT_BLOCK_LINES))
            entry["deletions"] += len(old.splitlines())
            entry["additions"] += len(new.splitlines())
            entry["edits"] += 1
        else:
            content = str(args.get("content") or "")
            content_lines = content.splitlines()
            entry["lines"].extend(_prefixed_lines(content, "+", MAX_WRITE_BLOCK_LINES))
            entry["additions"] += len(content_lines)
            entry["writes"] += 1
            entry["written_lines"] = len(content_lines)
            if output.lstrip().startswith("新建"):
                entry["created"] = True

    session_summary = str(session.summary or "").strip() if session is not None else ""
    return {
        "files": files,
        "failed": failed,
        "commands": commands[-MAX_COMMANDS:],
        "summary": session_summary or summary_fallback,
        "available": True,
    }


def post_message(
    db: Session, experiment_id: int, text: str, attachments: list | None = None,
    *, sender: str = "user",
) -> dict:
    seq = queue_user_message(db, experiment_id, text, attachments=attachments, sender=sender)
    if seq is None:
        raise HTTPException(status_code=409, detail="执行者 Agent 当前未在运行，无法发送消息")
    return {"ok": True, "queued": True, "seq": seq}


def steer_message(
    db: Session, experiment_id: int, text: str, attachments: list | None = None,
    *, sender: str = "user",
) -> dict:
    """插队发送运行中 Agent 的补充消息：先落 queued 用户事件，再置进程内插队打断标记。

    Agent 循环会在流式每段输出 / 下一个工具调用之前检查该标记，中止当前轮并立刻带着这条消息开
    新一轮（消息本身与普通排队消息一样由 ``claim_queued_messages`` 注入）。会话未运行返回 409；
    协调者消息在实验准备阶段（执行者尚未启动）可先入队，启动后第一轮即处理（steered=False）。
    """
    seq = queue_user_message(db, experiment_id, text, attachments=attachments, sender=sender)
    if seq is None:
        raise HTTPException(status_code=409, detail="执行者 Agent 当前未在运行，无法插队发送")
    active = _session_open(db, experiment_id)
    result = {"ok": True, "steered": bool(active), "queued": True, "seq": seq}
    if active:
        request_steer(experiment_id)
    elif sender == COORDINATOR_SENDER:
        result["waiting_start"] = True
    return result


# ---------- LLM 请求日志查询 / 编辑重发 ----------
LLM_SCOPE = "experiment_agent"


def _session_open(db: Session, experiment_id: int) -> bool:
    row = db.scalar(
        select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
    )
    return row is not None and str(row.status or "") in SESSION_OPEN_STATUSES


def set_running_flag(db: Session, experiment_id: int, flag: str, value: bool = True) -> None:
    """读写 / 清除会话 runtime 中的进程内运行标记（supervise / supervise_wait）。"""

    def work() -> None:
        with _independent(db) as s:
            row = s.scalar(
                select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
            )
            if row is None:
                return
            runtime = dict(row.runtime or {}) if isinstance(row.runtime, dict) else {}
            if value:
                runtime[flag] = True
            else:
                runtime.pop(flag, None)
            row.runtime = runtime
            s.commit()

    _with_retry(work)


def clear_runtime_flags(db: Session, experiment_id: int, *flags: str) -> None:
    """会话收尾时清除运行标记，并复位执行阶段（phase=none）。"""

    def work() -> None:
        with _independent(db) as s:
            row = s.scalar(
                select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
            )
            if row is None:
                return
            runtime = dict(row.runtime or {}) if isinstance(row.runtime, dict) else {}
            changed = False
            for flag in flags:
                if flag in runtime:
                    runtime.pop(flag, None)
                    changed = True
            if str(runtime.get("phase") or "") != "none":
                runtime["phase"] = "none"
                runtime["phase_update_seq"] = int(row_seq(s, experiment_id) or 0) + 1
                changed = True
            if changed:
                row.runtime = runtime
                s.commit()

    _with_retry(work)


def post_supervise_event(db: Session, experiment_id: int, kind: str, content: str,
                         meta: dict | None = None, *, status: str = "") -> int:
    """执行者监督期间由平台写入状态事件（queued），供监督等待循环轮询领取后转换为用户消息。

    kind 取值：supervise_start（训练已提交，进入监督）、
    supervise_terminated / supervise_exited（训练结束，由监督会话检查状态并决定收口）。
    """
    payload: dict = {"content": str(content or ""), "status": "queued", "meta": {"kind": kind, **(meta or {})}}
    if status:
        payload["status"] = status

    def work() -> int:
        with _independent(db) as s:
            row_seq = _next_seq(s, experiment_id)
            s.add(
                ExperimentAgentEvent(
                    experiment_id=experiment_id,
                    seq=row_seq,
                    type="status",
                    data=payload,
                    created_at=utcnow(),
                )
            )
            s.commit()
            return int(row_seq)

    return int(_with_retry(work) or 0)


def claim_supervise_events(db: Session, experiment_id: int, kinds: tuple[str, ...]) -> list[dict]:
    """领取指定类型的 queued 监督状态事件（按 seq 升序置为 delivered），返回 [{seq, kind, content, meta}]。"""

    def work() -> list[dict]:
        with _independent(db) as s:
            rows = s.scalars(
                select(ExperimentAgentEvent)
                .where(ExperimentAgentEvent.experiment_id == experiment_id, ExperimentAgentEvent.type == "status")
                .order_by(ExperimentAgentEvent.seq)
            ).all()
            out: list[dict] = []
            for r in rows:
                data = dict(r.data or {}) if isinstance(r.data, dict) else {}
                meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
                kind = str(meta.get("kind") or "")
                if kind in kinds and str(data.get("status") or "") == "queued":
                    data["status"] = "delivered"
                    data["delivered_at"] = local_str(utcnow())
                    r.data = data
                    out.append({
                        "seq": int(r.seq),
                        "kind": kind,
                        "content": str(data.get("content") or ""),
                        "meta": dict(meta),
                    })
            if out:
                s.commit()
            return out

    return list(_with_retry(work) or [])


def expire_supervise_events(db: Session, experiment_id: int, *, reason: str = "") -> int:
    """把遗留 queued 的监督状态事件标记为 expired（会话收尾时调用）。"""

    def work() -> int:
        with _independent(db) as s:
            rows = s.scalars(
                select(ExperimentAgentEvent)
                .where(ExperimentAgentEvent.experiment_id == experiment_id, ExperimentAgentEvent.type == "status")
                .order_by(ExperimentAgentEvent.seq)
            ).all()
            count = 0
            for r in rows:
                data = dict(r.data or {}) if isinstance(r.data, dict) else {}
                meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
                if str(meta.get("kind") or "") in ("supervise_start", "supervise_terminated", "supervise_exited") \
                        and str(data.get("status") or "") == "queued":
                    data["status"] = "expired"
                    if reason:
                        data["expire_reason"] = reason[:200]
                    r.data = data
                    count += 1
            if count:
                s.commit()
            return count

    return int(_with_retry(work) or 0)


def row_seq(s: Session, experiment_id: int) -> int | None:
    return s.scalar(
        select(func.max(ExperimentAgentEvent.seq)).where(ExperimentAgentEvent.experiment_id == experiment_id)
    )


def update_session_runtime(db: Session, experiment_id: int, updates: dict, *, phase: str | None = None) -> None:
    """合并更新会话 runtime 字段；给出 phase 时同步记录 phase_updated_at。"""
    now_text = local_str(utcnow()) or ""

    def work() -> None:
        with _independent(db) as s:
            row = s.scalar(
                select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
            )
            if row is None:
                return
            runtime = dict(row.runtime or {}) if isinstance(row.runtime, dict) else {}
            runtime.update(dict(updates or {}))
            if phase is not None:
                runtime["phase"] = phase
                runtime["phase_updated_at"] = now_text
            row.runtime = runtime
            s.commit()

    _with_retry(work)


def set_phase(db: Session, experiment_id: int, phase: str) -> None:
    """更新会话 runtime.phase（preparing / training / evaluate / done / none）与阶段更新时间。"""
    update_session_runtime(db, experiment_id, {}, phase=phase)


def _latest_user_seq(db: Session, experiment_id: int, *, before_seq: int | None = None) -> int | None:
    stmt = select(ExperimentAgentEvent.seq).where(
        ExperimentAgentEvent.experiment_id == experiment_id, ExperimentAgentEvent.type == "user",
    )
    if before_seq is not None:
        stmt = stmt.where(ExperimentAgentEvent.seq < int(before_seq))
    value = db.scalar(stmt.order_by(ExperimentAgentEvent.seq.desc()).limit(1))
    return int(value) if value is not None else None


def agent_llm_requests(
    db: Session, experiment_id: int, *, message_id: int | None = None, kind: str | None = None, latest: int = 0,
) -> dict:
    """查询执行者 Agent 的 LLM 请求日志。

    - ``kind`` 指定时按类型返回该实验全部日志（如 compaction），active 仅看这些日志里是否有 running；
    - ``message_id`` 指定时（事件 seq）：用户事件取 message_id == seq 的日志；其他事件（助手 /
      工具 / 状态等）取它之前最近一条用户事件的日志；
    - 否则返回最近一条有日志的用户消息（或当前运行中的最新用户消息）的日志。
    返回 ``{"requests": [...], "message_id": <用户事件 seq 或 None>, "active": bool}``。
    """
    from app.services import llm_trace

    session_active = _session_open(db, experiment_id)
    if kind:
        requests = llm_trace.list_requests(
            db, scope_type=LLM_SCOPE, scope_id=experiment_id, kind=kind,
        )
        return {
            "requests": requests,
            "message_id": None,
            "active": any(r.get("status") == "running" for r in requests),
        }
    if message_id is not None:
        ev = db.scalar(
            select(ExperimentAgentEvent).where(
                ExperimentAgentEvent.experiment_id == experiment_id,
                ExperimentAgentEvent.seq == int(message_id),
            )
        )
        if ev is None:
            raise HTTPException(status_code=404, detail="消息不存在")
        if str(ev.type or "") == "user":
            user_seq: int | None = int(ev.seq)
        else:
            user_seq = _latest_user_seq(db, experiment_id, before_seq=int(ev.seq))
        if user_seq is None:
            return {"requests": [], "message_id": None, "active": session_active}
        requests = llm_trace.list_requests(
            db, scope_type=LLM_SCOPE, scope_id=experiment_id, message_id=user_seq,
        )
        active = session_active or any(r.get("status") == "running" for r in requests)
        return {"requests": requests, "message_id": user_seq, "active": active}

    target_seq: int | None = None
    if session_active:
        target_seq = _latest_user_seq(db, experiment_id)
    if target_seq is None:
        latest_log_msg = db.scalar(
            select(LLMRequestLog.message_id)
            .where(
                LLMRequestLog.scope_type == LLM_SCOPE,
                LLMRequestLog.scope_id == experiment_id,
                LLMRequestLog.message_id.isnot(None),
            )
            .order_by(LLMRequestLog.id.desc())
            .limit(1)
        )
        if latest_log_msg is not None:
            target_seq = int(latest_log_msg)
    if target_seq is None:
        return {"requests": [], "message_id": None, "active": session_active}
    requests = llm_trace.list_requests(
        db, scope_type=LLM_SCOPE, scope_id=experiment_id, message_id=target_seq,
    )
    active = session_active or any(r.get("status") == "running" for r in requests)
    return {"requests": requests, "message_id": int(target_seq), "active": active}


def edit_resend_message(
    db: Session, experiment_id: int, seq: int, text: str, *,
    firm_id: int | None = None, goal_id: int | None = None,
    attachments: list | None = None,
) -> dict:
    """重写最后一条用户消息：更新内容、删除其后的旧事件与旧请求日志，并把会话标回 running。

    返回结构化结果，不抛业务异常：
    - ``{"ok": True, "seq": seq}``
    - ``{"ok": False, "reason": "not_found"}``：seq 不存在
    - ``{"ok": False, "reason": "not_user"}``：不是用户消息
    - ``{"ok": False, "reason": "running"}``：Agent 正在运行
    - ``{"ok": False, "reason": "not_last"}``：后面还有更新的用户消息
    """

    def work() -> dict:
        with _independent(db) as s:
            ev = s.scalar(
                select(ExperimentAgentEvent).where(
                    ExperimentAgentEvent.experiment_id == experiment_id,
                    ExperimentAgentEvent.seq == int(seq),
                )
            )
            if ev is None:
                return {"ok": False, "reason": "not_found"}
            if str(ev.type or "") != "user":
                return {"ok": False, "reason": "not_user"}
            if str(((ev.data or {}) if isinstance(ev.data, dict) else {}).get("sender") or "") == COORDINATOR_SENDER:
                return {"ok": False, "reason": "not_user"}
            row = s.scalar(
                select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
            )
            if row is not None and str(row.status or "") in SESSION_OPEN_STATUSES:
                return {"ok": False, "reason": "running"}
            later = s.scalar(
                select(ExperimentAgentEvent.seq).where(
                    ExperimentAgentEvent.experiment_id == experiment_id,
                    ExperimentAgentEvent.type == "user",
                    ExperimentAgentEvent.seq > int(seq),
                ).limit(1)
            )
            if later is not None:
                return {"ok": False, "reason": "not_last"}
            first_user_seq = s.scalar(
                select(ExperimentAgentEvent.seq).where(
                    ExperimentAgentEvent.experiment_id == experiment_id,
                    ExperimentAgentEvent.type == "user",
                ).order_by(ExperimentAgentEvent.seq).limit(1)
            )
            s.execute(
                delete(LLMRequestLog).where(
                    LLMRequestLog.scope_type == LLM_SCOPE,
                    LLMRequestLog.scope_id == experiment_id,
                    LLMRequestLog.message_id == int(seq),
                )
            )
            if first_user_seq is not None and int(first_user_seq) == int(seq):
                # 首条用户消息的轮次同时清理无 message_id 的遗留日志（kickoff 等）
                s.execute(
                    delete(LLMRequestLog).where(
                        LLMRequestLog.scope_type == LLM_SCOPE,
                        LLMRequestLog.scope_id == experiment_id,
                        LLMRequestLog.message_id.is_(None),
                    )
                )
            s.execute(
                delete(ExperimentAgentEvent).where(
                    ExperimentAgentEvent.experiment_id == experiment_id,
                    ExperimentAgentEvent.seq > int(seq),
                )
            )
            data = dict(ev.data or {})
            data["content"] = text
            data["status"] = "sent"
            if attachments is not None:
                if attachments:
                    data["attachments"] = list(attachments)
                else:
                    data.pop("attachments", None)
            ev.data = data
            if row is None and firm_id is not None and goal_id is not None:
                row = ExperimentAgentSession(
                    experiment_id=experiment_id, firm_id=firm_id, goal_id=goal_id,
                    status="running", model="", context={}, summary="", error="",
                    started_at=utcnow(),
                )
                s.add(row)
            elif row is not None:
                row.status = "running"
                row.finished_at = None
                row.error = ""
            s.commit()
            return {"ok": True, "seq": int(seq)}

    return dict(_with_retry(work) or {"ok": False, "reason": "not_found"})


def _edit_resend_worker(session_factory, experiment_id: int, seq: int, settings, transport) -> None:
    """在独立会话里按已编辑的用户消息重新执行执行者 Agent 一轮。"""
    try:
        with session_factory() as db:
            row = db.scalar(
                select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
            )
            exp = db.get(Experiment, experiment_id)
            goal_id = exp.goal_id if exp is not None else (row.goal_id if row is not None else None)
            goal = db.get(Goal, goal_id) if goal_id else None
            if exp is None or goal is None:
                if row is not None:
                    _finalize_session(
                        db, row, status="error", note="编辑重发失败：实验或目标记录不存在",
                        kind="edit_resend_failed",
                    )
                return
            from app.services import agent as agent_svc

            idea = dict(exp.idea) if isinstance(exp.idea, dict) else None
            agent_svc.experiment_workspace_agent(
                db, goal, exp, idea=idea, settings=settings, transport=transport,
                replay_from_seq=int(seq),
            )
    except Exception as exc:  # noqa: BLE001 重发异常统一收尾，不影响服务
        log.exception("experiment agent edit-resend failed #%s", experiment_id)
        try:
            with session_factory() as db:
                row = db.scalar(
                    select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
                )
                if row is not None and str(row.status or "") in SESSION_OPEN_STATUSES:
                    _finalize_session(
                        db, row, status="error",
                        note=f"编辑重发执行失败：{(str(exc) or '未知错误')[:300]}",
                        kind="edit_resend_failed",
                    )
        except Exception:  # noqa: BLE001
            log.exception("finalize edit-resend session #%s failed", experiment_id)


def edit_resend(
    db: Session, goal, exp, seq: int, text: str, *, settings, transport=None, attachments: list | None = None,
) -> dict:
    """编辑最后一条用户消息并重新运行执行者 Agent（后台线程执行，返回与 agent-messages 相同的键）。"""
    from app.services import agent as agent_svc
    from app.services import llm_trace

    if not agent_svc.agent_roles_enabled(settings):
        raise HTTPException(status_code=409, detail="执行者 Agent 未启用")
    owner_id = goal.project.owner_id if goal.project is not None else None
    cfg = agent_svc._cfg(db, owner_id) if owner_id else None
    missing = agent_svc.missing_config_detail(cfg, agent_svc.resolve_options(cfg, settings))
    if missing:
        raise HTTPException(status_code=409, detail=missing)
    result = edit_resend_message(
        db, exp.id, int(seq), text, firm_id=getattr(goal, "firm_id", None), goal_id=getattr(goal, "id", None),
        attachments=attachments,
    )
    if not result.get("ok"):
        reason = result.get("reason")
        if reason == "not_found":
            raise HTTPException(status_code=404, detail="消息不存在")
        if reason == "not_user":
            raise HTTPException(status_code=422, detail="仅支持编辑用户消息")
        if reason == "running":
            raise HTTPException(status_code=409, detail="执行者 Agent 正在运行中，无法编辑")
        if reason == "not_last":
            raise HTTPException(status_code=409, detail="仅支持编辑最后一条用户消息")
        raise HTTPException(status_code=409, detail="消息无法编辑")
    session_factory = llm_trace.session_factory_for(db)
    if session_factory is None:
        # 极端兜底：无法构造独立会话工厂时同步执行
        agent_svc.experiment_workspace_agent(
            db, goal, exp, idea=dict(exp.idea) if isinstance(exp.idea, dict) else None,
            settings=settings, transport=transport, replay_from_seq=int(seq),
        )
    else:
        threading.Thread(
            target=_edit_resend_worker,
            args=(session_factory, exp.id, int(seq), settings, transport),
            name=f"exp-agent-edit-{exp.id}",
            daemon=True,
        ).start()
    return {"ok": True, "queued": False, "seq": int(seq)}
