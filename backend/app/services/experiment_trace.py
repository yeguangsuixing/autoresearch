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

from app.db.base import local_str, utcnow
from app.models import Experiment, ExperimentAgentEvent, ExperimentAgentSession, Goal, Project

EVENT_TYPES = ("user", "assistant", "reasoning", "tool_call", "tool_result", "compaction", "error", "status")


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


def reconcile_interrupted_sessions(db: Session) -> int:
    """服务启动对账：把仍标记为 running 的会话按实验真实状态收尾，避免误判。

    进程重启时正在执行的 Agent 调用会随进程结束而消失；实验本身可能仍在远端训练、
    模拟仍在推进，也可能从未启动。这里按实验状态给出不同结论。
    """
    rows = db.scalars(
        select(ExperimentAgentSession).where(ExperimentAgentSession.status == "running")
    ).all()
    if not rows:
        return 0
    for row in rows:
        exp = db.get(Experiment, row.experiment_id)
        note = str(getattr(exp, "note", "") or "")
        remote_live = bool(
            exp is not None
            and getattr(exp, "env_id", None)
            and str(getattr(exp, "remote_status", "") or "") in ("submitted", "running")
            and getattr(exp, "remote_exit", None) is None
        )
        sim_running = bool(exp is not None and exp.state == "running" and not getattr(exp, "env_id", None))
        unstarted = bool(
            exp is not None
            and exp.state == "interrupted"
            and ("未启动" in note or "服务重启" in note)
        )
        if unstarted:
            row.status = "error"
            row.error = "服务重启：本次实验未启动（Agent 执行中断），已标记为未启动，可在实验报告里重派"
            event_type = "error"
            event_text = row.error
            log_line = "服务重启 · 实验 #{serial} 未启动（Agent 执行中断，可重派）"
        elif remote_live:
            row.status = "done"
            row.summary = "服务重启：Agent 执行已结束；远端训练仍在进行，结果将自动回收"
            row.error = ""
            event_type = "status"
            event_text = "服务重启：Agent 执行已结束；远端训练仍在进行，实验由平台继续跟踪，完成后自动回收结果"
            log_line = "服务重启 · 实验 #{serial} 的 Agent 执行已结束（远端训练继续）"
        elif sim_running:
            row.status = "done"
            row.summary = "服务重启：Agent 执行已结束；模拟实验由平台继续推进（Agent 改动未生效）"
            row.error = ""
            event_type = "status"
            event_text = row.summary
            log_line = "服务重启 · 实验 #{serial} 的 Agent 执行已结束（模拟继续，改动未生效）"
        else:
            row.status = "error"
            row.error = "服务重启，本次 Agent 执行已中断（此前的事件与输出已保留）"
            event_type = "error"
            event_text = row.error
            log_line = "服务重启 · 实验 #{serial} 的 Agent 执行已中断"
        row.finished_at = utcnow()
        seq = _next_seq(db, row.experiment_id)
        db.add(ExperimentAgentEvent(
            experiment_id=row.experiment_id,
            seq=seq,
            type=event_type,
            data={"content": event_text},
            created_at=utcnow(),
        ))
        goal = db.get(Goal, row.goal_id)
        if goal is not None:
            serial = exp.serial if exp is not None else row.experiment_id
            goal.log = [log_line.format(serial=serial)] + list(goal.log or [])
    db.commit()
    return len(rows)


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


def _event_dto(ev: ExperimentAgentEvent) -> dict:
    data = ev.data if isinstance(ev.data, dict) else {}
    args = data.get("args")
    meta = data.get("meta")
    return {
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
    }


def _default_context(db: Session, goal, settings) -> dict:
    from app.services.agent import _cfg, display_budget, resolve_options
    from app.services.context import context_calc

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
    }


def _current_workspace_tools() -> list[dict]:
    """当前实验 Agent 可调用的工具清单（用于会话未记录时报展示能力）。"""
    try:
        from app.services.agent import WORKSPACE_TOOLS
    except Exception:  # pragma: no cover - 防御循环导入
        return []
    return tool_manifest(WORKSPACE_TOOLS)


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
            "system_prompt": "",
            "user_prompt": "",
            "tools": _current_workspace_tools(),
            "tools_source": "current",
            "params": {},
            "runtime": {},
            "events": [],
        }
    ctx = dict(defaults)
    if isinstance(row.context, dict):
        ctx.update({k: v for k, v in row.context.items() if k in defaults})
    status = str(row.status or "none")
    rounds = sum(1 for ev in events if str(ev.type or "") == "assistant")
    tool_calls = sum(1 for ev in events if str(ev.type or "") == "tool_call")
    runtime = dict(row.runtime or {}) if isinstance(row.runtime, dict) else {}
    runtime.setdefault("rounds", rounds)
    runtime.setdefault("tool_calls", tool_calls)
    if runtime.get("duration_ms") in (None, "") and row.started_at is not None:
        end = row.finished_at or utcnow()
        runtime["duration_ms"] = int(max(0.0, (end - row.started_at).total_seconds() * 1000))
    stored_tools = [t for t in (row.tools or []) if isinstance(t, dict)]
    tools = stored_tools or _current_workspace_tools()
    return {
        "experiment_id": exp.id,
        "serial": exp.serial,
        "status": status,
        "active": status == "running",
        "model": str(row.model or ""),
        "started_at": local_str(row.started_at),
        "finished_at": local_str(row.finished_at),
        "summary": str(row.summary or ""),
        "error": str(row.error or ""),
        "context": ctx,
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


def post_message(db: Session, experiment_id: int, text: str) -> dict:
    seq = queue_user_message(db, experiment_id, text)
    if seq is None:
        raise HTTPException(status_code=409, detail="实验 Agent 当前未在运行，无法发送消息")
    return {"ok": True, "queued": True, "seq": seq}
