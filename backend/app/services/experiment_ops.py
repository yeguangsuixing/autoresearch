"""实验运维信息：阶段时间轴、工具调用耗时、资源占用（不依赖模型）。"""
from __future__ import annotations

import os
import shutil
import time
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import local_str
from app.models import Checkpoint, Experiment, ExperimentAgentEvent, ExperimentAgentSession


def _iso(value) -> str | None:
    return local_str(value)


def _ms(start, end) -> int | None:
    if not isinstance(start, datetime) or not isinstance(end, datetime):
        return None
    return max(0, int((end - start).total_seconds() * 1000))


def _dir_stats(path: str | None, *, max_files: int = 2000, budget: float = 1.0) -> dict:
    if not path or not os.path.isdir(path):
        return {"bytes": 0, "files": 0, "truncated": False}
    total = 0
    files = 0
    truncated = False
    deadline = time.monotonic() + budget
    try:
        for root, _dirs, names in os.walk(path):
            for name in names:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                except OSError:
                    pass
                files += 1
                if files >= max_files or time.monotonic() > deadline:
                    truncated = True
                    break
            if truncated:
                break
    except OSError:
        return {"bytes": total, "files": files, "truncated": truncated}
    return {"bytes": total, "files": files, "truncated": truncated}


def _stage(key: str, label: str, start, end, *, status: str, note: str = "") -> dict:
    return {
        "key": key,
        "label": label,
        "at": _iso(start),
        "end_at": _iso(end),
        "duration_ms": _ms(start, end),
        "status": status,
        "note": note,
    }


def _sim_stage(exp: Experiment) -> str | None:
    if exp.state != "running":
        return None
    total = max(1, int(exp.length or 1))
    t = int(exp.t or 0)
    if exp.remote_status in (None, "submitted") and t <= 0:
        return "准备"
    if t >= total - 2:
        return "总结中"
    if t > total * 0.8:
        return "评估中"
    return "训练中"


def _tool_calls(events: list[ExperimentAgentEvent]) -> list[dict]:
    pending: dict[str, dict] = {}
    tools: list[dict] = []
    for ev in events:
        data = ev.data if isinstance(ev.data, dict) else {}
        call_id = str(data.get("call_id") or "")
        if ev.type == "tool_call":
            meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
            args = data.get("args") if isinstance(data.get("args"), dict) else {}
            item = {
                "name": str(data.get("name") or ""),
                "purpose": str(meta.get("purpose") or args.get("purpose") or args.get("description") or ""),
                "started_at": _iso(ev.created_at),
                "finished_at": None,
                "duration_ms": None,
                "ok": None,
            }
            if call_id:
                pending[call_id] = (item, ev.created_at)
            tools.append(item)
        elif ev.type == "tool_result" and call_id in pending:
            item, started_at = pending.pop(call_id)
            item["finished_at"] = _iso(ev.created_at)
            item["duration_ms"] = _ms(started_at, ev.created_at)
            item["ok"] = bool(data.get("ok", False))
    return tools


def ops_dto(db: Session, goal, exp: Experiment) -> dict:
    session = db.scalar(
        select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp.id)
    )
    events = list(
        db.scalars(
            select(ExperimentAgentEvent)
            .where(ExperimentAgentEvent.experiment_id == exp.id)
            .order_by(ExperimentAgentEvent.seq)
        )
    )
    tools = _tool_calls(events)

    stages: list[dict] = []
    stages.append(_stage("created", "实验创建", exp.created_at, exp.remote_started_at or session.started_at if session else exp.created_at, status="done"))
    if session is not None and session.started_at:
        stages.append(
            _stage(
                "agent",
                "实验 Agent 执行",
                session.started_at,
                session.finished_at,
                status="done" if session.finished_at else "running",
            )
        )
    else:
        stages.append(_stage("agent", "实验 Agent 执行", None, None, status="unknown", note="无 Agent 会话记录"))

    if exp.remote_started_at:
        stages.append(
            _stage(
                "train",
                "远端训练",
                exp.remote_started_at,
                exp.remote_finished_at,
                status="done" if exp.remote_finished_at else "running",
            )
        )
        stages.append(
            _stage("collect", "指标采集", exp.remote_finished_at, exp.finished_at, status="done" if exp.finished_at else "unknown")
        )
        derived = "real"
    elif exp.finished_at:
        stages.append(
            _stage("train", "训练执行（模拟）", exp.created_at, exp.finished_at, status="done", note="模拟实验，仅记录整体时间")
        )
        derived = "sim"
    else:
        stages.append(_stage("train", "训练执行", None, None, status="unknown", note="尚无结束时间"))
        derived = "unknown"

    stages.append(_stage("finish", "总结与归档", exp.finished_at, exp.finished_at, status="done" if exp.finished_at else "unknown"))

    stats = exp.workspace_stats if isinstance(exp.workspace_stats, dict) else {}
    dir_stats = _dir_stats(exp.workspace)
    raw_cps = list(db.scalars(select(Checkpoint).where(Checkpoint.experiment_id == exp.id)))
    has_evaluated = any(isinstance(cp.metrics, dict) and cp.metrics for cp in raw_cps)
    cps = [
        cp for cp in raw_cps
        if not (
            has_evaluated
            and os.path.basename(cp.path or "") in ("best.pt", "loss-best.pt")
            and not cp.metrics
        )
    ]
    try:
        anchor = os.path.splitdrive(exp.workspace or "")[0] + os.sep if exp.workspace else (os.getcwd()[:3])
        disk_free = shutil.disk_usage(anchor).free
    except OSError:
        disk_free = None

    context = session.context if session is not None and isinstance(session.context, dict) else {}
    return {
        "experiment": {
            "id": exp.id,
            "serial": exp.serial,
            "state": exp.state,
            "stage": _sim_stage(exp),
            "progress": 100 if exp.state != "running" else min(100, round(100 * int(exp.t or 0) / max(1, int(exp.length or 1)))),
            "device": exp.device,
            "slot": exp.slot,
            "created_at": _iso(exp.created_at),
            "finished_at": _iso(exp.finished_at),
            "workspace": exp.workspace,
            "remote_dir": exp.remote_dir,
            "remote_status": exp.remote_status,
            "remote_exit": exp.remote_exit,
        },
        "workspace": {
            "mode": stats.get("mode") or "unknown",
            "requested": stats.get("requested") or "",
            "source": stats.get("source") or "",
            "copied": stats.get("copied"),
            "bytes": stats.get("bytes"),
            "base_commit": stats.get("base_commit") or "",
            "path": exp.workspace or exp.remote_dir or "",
            "recorded": bool(stats),
        },
        "stages": stages,
        "current_stage": _sim_stage(exp),
        "tools": tools,
        "test_env_eval": (exp.remote_metrics or {}).get("test_env")
        if isinstance(exp.remote_metrics, dict) else None,
        "checkpoints": [
            {
                "path": cp.path,
                "name": os.path.basename(cp.path or ""),
                "size_mb": cp.size_mb,
                "epoch": cp.epoch,
                "loss": cp.loss,
                "role": cp.role,
                "protected": bool(cp.protected),
                "metrics": cp.metrics or {},
                "evaluated_at": _iso(cp.evaluated_at),
            }
            for cp in cps
        ],
        "resources": {
            "workspace_bytes": dir_stats["bytes"],
            "workspace_files": dir_stats["files"],
            "workspace_truncated": dir_stats["truncated"],
            "checkpoints_bytes": int(sum(float(cp.size_mb or 0) for cp in cps) * 1024 * 1024),
            "checkpoint_count": len(cps),
            "log_bytes": len(exp.remote_log.encode("utf-8")) if exp.remote_log else 0,
            "remote_log_bytes": exp.remote_log_bytes,
            "disk_free_bytes": disk_free,
        },
        "agent": {
            "model": session.model if session is not None else "",
            "status": session.status if session is not None else "",
            "started_at": _iso(session.started_at) if session is not None else None,
            "finished_at": _iso(session.finished_at) if session is not None else None,
            "events": len(events),
            "context": context,
            "summary": session.summary if session is not None else "",
            "error": session.error if session is not None else "",
        },
        "derived_from": derived,
    }
