"""实验运维信息：阶段时间轴、工具调用耗时、资源占用（不依赖模型）。"""
from __future__ import annotations

import os
import shlex
import shutil
import time
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import local_str
from app.models import Checkpoint, Experiment, ExperimentAgentEvent, ExperimentAgentSession, TrainingEnv
from app.services.progress import progress_info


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


def _measure_remote_workspace(env, workspace: str | None, mode: str | None, settings) -> tuple[int | None, str]:
    """远端工作目录的真实占用。

    overlay 模式下 workspace 指向 merged 合并视图；`du merged` 会把只读下层（参考工程）算进来，
    因此只统计可写层 upper + work。其它模式统计整个工作目录。
    返回 (字节数 | None, scope)，scope 为 "upper" 或 "full"。
    """
    if env is None or not workspace or settings is None:
        return None, "full"
    from app.services import remote_ssh
    from app.services import training_env as env_svc

    try:
        target = env_svc.target_for(env, secret=getattr(settings, "fernet_secret", None))
    except Exception:  # noqa: BLE001 凭据解密失败时不阻塞运维信息
        return None, "full"
    path = workspace.rstrip("/")
    scope = "full"
    if path.endswith("/merged") and (mode in ("overlay", "", None) or mode == "auto"):
        root = path[: -len("/merged")]
        cmd = (
            f"du -sk {shlex.quote(root + '/upper')} {shlex.quote(root + '/work')} "
            "2>/dev/null | awk '{s+=$1} END {print s+0}'"
        )
        scope = "upper"
    else:
        cmd = f"du -sk {shlex.quote(path)} 2>/dev/null | awk '{{print $1+0}}'"
    try:
        res = remote_ssh.run(target, cmd, timeout=6)
    except Exception:  # noqa: BLE001 远端不可达时回退本地统计
        return None, scope
    if getattr(res, "exit_code", 1) != 0:
        return None, scope
    try:
        kb = int(str(getattr(res, "stdout", "") or "0").strip().splitlines()[-1] or 0)
    except (TypeError, ValueError, IndexError):
        return None, scope
    return max(0, kb) * 1024, scope


def ops_dto(db: Session, goal, exp: Experiment, settings=None) -> dict:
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
    # 创建是一次瞬时事件：只展示创建时刻，不再把「创建后到 Agent 启动前」的耗时算进创建阶段
    stages.append(_stage("created", "实验创建", exp.created_at, None, status="done"))
    agent_start = session.started_at if session is not None and session.started_at else None
    prep_end = agent_start or exp.remote_started_at
    if isinstance(exp.created_at, datetime) and isinstance(prep_end, datetime) and prep_end > exp.created_at:
        # 实验行创建后到执行者 Agent 启动前的准备耗时（建工作目录、构建上下文、等待调度）
        stages.append(_stage("prepare", "准备工作区", exp.created_at, prep_end, status="done"))
    if session is not None and session.started_at:
        stages.append(
            _stage(
                "agent",
                "执行者 Agent 执行",
                session.started_at,
                session.finished_at,
                status="done" if session.finished_at else "running",
            )
        )
    else:
        stages.append(_stage("agent", "执行者 Agent 执行", None, None, status="unknown", note="无 Agent 会话记录"))

    aborted_before_train = str(exp.launch_state or "") == "aborted" and not exp.remote_started_at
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
    elif aborted_before_train:
        # 准备阶段就中断/放弃：未提交训练，不能把创建→结束整段算成训练耗时
        stages.append(
            _stage("train", "训练执行", None, None, status="unknown", note="准备阶段中断，未进入训练")
        )
        derived = "real" if exp.env_id else "sim"
    elif exp.finished_at:
        # 模拟训练从执行者 Agent 结束（改动落地并提交）后开始；缺会话结束时间时才退回创建时间
        train_start = (session.finished_at if session is not None and session.finished_at else None) or exp.created_at
        if isinstance(train_start, datetime) and isinstance(exp.finished_at, datetime) and train_start > exp.finished_at:
            train_start = exp.finished_at
        stages.append(
            _stage(
                "train",
                "训练执行（模拟）",
                train_start,
                exp.finished_at,
                status="done",
                note="模拟实验；从执行者 Agent 结束后开始计时",
            )
        )
        derived = "sim"
    else:
        if str(exp.launch_state or "") == "sim" and session is not None and session.finished_at:
            stages.append(
                _stage("train", "训练执行（模拟）", session.finished_at, None, status="running", note="模拟实验进行中")
            )
            derived = "sim"
        else:
            stages.append(_stage("train", "训练执行", None, None, status="unknown", note="尚无结束时间"))
            derived = "unknown"

    stages.append(_stage("finish", "总结与归档", exp.finished_at, exp.finished_at, status="done" if exp.finished_at else "unknown"))

    stats = exp.workspace_stats if isinstance(exp.workspace_stats, dict) else {}
    dir_stats = _dir_stats(exp.workspace)
    env = db.get(TrainingEnv, exp.env_id) if exp.env_id else None
    workspace_mode = str(stats.get("mode") or "")
    remote_bytes, workspace_scope = _measure_remote_workspace(env, exp.workspace, workspace_mode, settings)
    workspace_bytes = remote_bytes if remote_bytes is not None else dir_stats["bytes"]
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
    pinfo = progress_info(exp)
    return {
        "experiment": {
            "id": exp.id,
            "serial": exp.serial,
            "state": exp.state,
            "stage": _sim_stage(exp),
            "progress": 100 if exp.state != "running" else min(100, round(100 * int(exp.t or 0) / max(1, int(exp.length or 1)))),
            "progress_unit": pinfo["unit"],
            "progress_label": pinfo["label"],
            "device": exp.device,
            "slot": exp.slot,
            "slot_indices": getattr(exp, "slot_indices", None) or [exp.slot],
            "devices": getattr(exp, "devices", None) or [exp.device],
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
                "step": cp.step,
                "loss": cp.loss,
                "role": cp.role,
                "protected": bool(cp.protected),
                "metrics": cp.metrics or {},
                "evaluated_at": _iso(cp.evaluated_at),
            }
            for cp in cps
        ],
        "resources": {
            "workspace_bytes": workspace_bytes,
            "workspace_measured_remote": remote_bytes is not None,
            "workspace_scope": workspace_scope,
            "workspace_mode": workspace_mode,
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
