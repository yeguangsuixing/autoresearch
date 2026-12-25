"""数据繁衍服务：项目级配置、远端繁衍任务调度、自动登记与隔离样本清理。

设计约定（通用繁衍工具）：
- 繁衍命令完全由项目配置（Project.breeding_config），平台只负责调度与约定：
  输入目录 -> 输出目录，命令模板占位符 ``{input}`` ``{output}`` ``{work_dir}`` ``{config}``
  ``{blacklist}`` ``{quarantine}`` 全部以 ``shlex.quote`` 替换；
- 任务在项目绑定的繁衍环境（Project.breed_env_ids，独立于训练环境 / 测试环境）上执行：
  一次任务可选择多个已绑定的繁衍环境（env_ids / 兼容单个 env_id），每个环境对应一条
  ``DataBreedingRun`` 子执行并行运行、各自产出独立输出目录；未指定时自动选择当前
  pending/running 繁衍 run 最少的一台（并列按项目绑定顺序），不把数据拉回后端本机；
- 每个 run 的远端工作目录 ``<env.remote_root>/p<project_id>/breed/<task_id>/env-<env_id>``
  内写入 config.json / blacklist.json / blacklist.txt / run.sh / manifest.json；
- 轮询仅使用 remote_ssh 的 run / read_file / read_range / write_file，便于测试 monkeypatch；
- 任务全部 run 进入终态后汇总状态（含 partial 部分成功）；至少一个 run 成功时，为所有成功
  输出一次性生成一个新的 ProjectConfigVersion（数据版本 D{n+1}）并各追加一行数据源；
- 黑名单与保留期均为项目级配置；隔离目录只允许清理 run.work_dir 下的 quarantine 目录。
- 旧任务（无 runs）在轮询/清理时按旧字段延迟补建一条 run，DTO 读取时也能合成 run。
"""

from __future__ import annotations

import copy
import json
import logging
import math
import posixpath
import re
import shlex
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import to_local, utcnow
from app.models import (
    AuditLog,
    DataBreedingRun,
    DataBreedingTask,
    Project,
    ProjectConfigVersion,
    TrainingEnv,
    User,
)
from app.services import projects as proj_svc
from app.services import remote_ssh
from app.services import training_env as training_env_svc
from app.services.metric_schema import version_task_type
from app.services.test_sets import test_parts

log = logging.getLogger("orbit")

DEFAULT_CONFIG = {
    "command": "",
    "command_cwd": "",
    "blacklist": {"entries": [], "paths": []},
    "quarantine_retention_days": 7,
    "timeout_seconds": 86400,
}
RETENTION_DAYS_MIN, RETENTION_DAYS_MAX = 0, 365
TIMEOUT_SECONDS_MIN, TIMEOUT_SECONDS_MAX = 60, 604800
COMMAND_MAX_LEN = 8000
COMMAND_CWD_MAX_LEN = 500
BLACKLIST_MAX_ITEMS = 5000
BLACKLIST_ENTRY_MAX_LEN = 1000
BLACKLIST_PATH_MAX_LEN = 600
PARAMS_MAX_CHARS = 100_000
NAME_MAX_LEN = 120
CATEGORY_MAX_LEN = 100
SOURCE_PATH_MAX_LEN = 500
TASK_LIST_LIMIT = 30
LOG_TAIL_CHARS = 4000
RESULT_JSON_LIMIT = 200 * 1024  # result.json 最多读取 200KB
VANISH_GRACE_SECONDS = 20.0  # 启动后多少秒内既无退出码也无存活进程仍视为启动中
PENDING_GRACE_SECONDS = 300.0  # pending 超过该秒数仍未启动视为失败
POLL_TIMEOUT_FLOOR = 10.0

RUN_TERMINAL = ("succeeded", "failed", "cancelled")
TASK_TERMINAL = ("succeeded", "partial", "failed", "cancelled")

_PLACEHOLDER_RE = re.compile(r"\{(input|output|work_dir|config|blacklist|quarantine)\}")


# ---------------------------------------------------------------- 配置
def _secret(settings) -> str | None:
    if settings is None:
        return None
    return getattr(settings, "fernet_secret", None) or None


def _command_timeout(settings) -> float:
    raw = getattr(settings, "ssh_command_timeout_seconds", 20.0) if settings is not None else 20.0
    try:
        value = float(raw) if raw is not None else 20.0
    except (TypeError, ValueError):
        value = 20.0
    return value if value > 0 else 20.0


def _norm_path(value) -> str:
    text = str(value or "").strip().replace("\\", "/")
    if len(text) > 1:
        text = text.rstrip("/")
    return text


def _iso(value) -> str | None:
    if value is None:
        return None
    local = to_local(value)
    if local is None:
        return None
    return local.isoformat()


def _clean_str_list(value, label: str, *, max_items: int, max_len: int) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise HTTPException(status_code=422, detail=f"{label}必须是字符串列表")
    out: list[str] = []
    seen: set[str] = set()
    for item in value:
        if item is None:
            continue
        if not isinstance(item, str):
            raise HTTPException(status_code=422, detail=f"{label}必须是字符串列表")
        text = item.strip()
        if not text:
            continue
        if len(text) > max_len:
            raise HTTPException(status_code=422, detail=f"{label}单条不能超过 {max_len} 个字符")
        if text in seen:
            continue
        seen.add(text)
        out.append(text)
        if len(out) > max_items:
            raise HTTPException(status_code=422, detail=f"{label}最多 {max_items} 条")
    return out


def _stored_str_list(value, *, max_len: int) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            continue
        text = item.strip()[:max_len]
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return value if lo <= value <= hi else default


def normalize_config(raw) -> dict:
    """把 None / 缺字段 / 历史脏数据补齐为完整配置（读取永远安全，不抛异常）。"""
    raw = raw if isinstance(raw, dict) else {}
    command = raw.get("command")
    command = command.strip() if isinstance(command, str) else ""
    cwd = raw.get("command_cwd")
    cwd = cwd.strip() if isinstance(cwd, str) else ""
    bl = raw.get("blacklist") if isinstance(raw.get("blacklist"), dict) else {}
    return {
        "command": command,
        "command_cwd": cwd,
        "blacklist": {
            "entries": _stored_str_list(bl.get("entries"), max_len=BLACKLIST_ENTRY_MAX_LEN),
            "paths": _stored_str_list(bl.get("paths"), max_len=BLACKLIST_PATH_MAX_LEN),
        },
        "quarantine_retention_days": _coerce_int(
            raw.get("quarantine_retention_days"), DEFAULT_CONFIG["quarantine_retention_days"],
            RETENTION_DAYS_MIN, RETENTION_DAYS_MAX,
        ),
        "timeout_seconds": _coerce_int(
            raw.get("timeout_seconds"), DEFAULT_CONFIG["timeout_seconds"],
            TIMEOUT_SECONDS_MIN, TIMEOUT_SECONDS_MAX,
        ),
    }


def _validate_config_update(current: dict, payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="配置格式错误")
    cfg = normalize_config(current)
    if "command" in payload:
        value = payload.get("command")
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise HTTPException(status_code=422, detail="繁衍命令必须是字符串")
        command = value.strip()
        if len(command) > COMMAND_MAX_LEN:
            raise HTTPException(status_code=422, detail=f"繁衍命令不能超过 {COMMAND_MAX_LEN} 个字符")
        cfg["command"] = command
    if "command_cwd" in payload:
        value = payload.get("command_cwd")
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise HTTPException(status_code=422, detail="执行目录必须是字符串")
        cwd = value.strip()
        if len(cwd) > COMMAND_CWD_MAX_LEN:
            raise HTTPException(status_code=422, detail=f"执行目录不能超过 {COMMAND_CWD_MAX_LEN} 个字符")
        cfg["command_cwd"] = cwd
    if "blacklist" in payload:
        bl = payload.get("blacklist")
        if bl is None:
            bl = {}
        if not isinstance(bl, dict):
            raise HTTPException(status_code=422, detail="黑名单必须是包含 entries 与 paths 的对象")
        if "entries" in bl:
            cfg["blacklist"]["entries"] = _clean_str_list(
                bl.get("entries"), "黑名单条目", max_items=BLACKLIST_MAX_ITEMS, max_len=BLACKLIST_ENTRY_MAX_LEN,
            )
        if "paths" in bl:
            cfg["blacklist"]["paths"] = _clean_str_list(
                bl.get("paths"), "黑名单路径", max_items=BLACKLIST_MAX_ITEMS, max_len=BLACKLIST_PATH_MAX_LEN,
            )
    if "quarantine_retention_days" in payload:
        value = payload.get("quarantine_retention_days")
        if isinstance(value, bool) or not isinstance(value, int):
            raise HTTPException(status_code=422, detail="隔离保留天数必须是整数")
        if not RETENTION_DAYS_MIN <= value <= RETENTION_DAYS_MAX:
            raise HTTPException(
                status_code=422,
                detail=f"隔离保留天数必须在 {RETENTION_DAYS_MIN}-{RETENTION_DAYS_MAX} 之间（0 表示永久保留）",
            )
        cfg["quarantine_retention_days"] = value
    if "timeout_seconds" in payload:
        value = payload.get("timeout_seconds")
        if isinstance(value, bool) or not isinstance(value, int):
            raise HTTPException(status_code=422, detail="超时时间必须是整数秒")
        if not TIMEOUT_SECONDS_MIN <= value <= TIMEOUT_SECONDS_MAX:
            raise HTTPException(
                status_code=422,
                detail=f"超时时间必须在 {TIMEOUT_SECONDS_MIN}-{TIMEOUT_SECONDS_MAX} 秒之间",
            )
        cfg["timeout_seconds"] = value
    return cfg


def save_config(db: Session, user: User, project_id: int, payload: dict) -> dict:
    project = proj_svc.get_owned_project(db, user, project_id)
    current = normalize_config(project.breeding_config)
    cfg = _validate_config_update(current, payload or {})
    project.breeding_config = cfg
    db.add(AuditLog(
        firm_id=project.firm_id,
        user_id=user.id,
        action="project.breeding_config",
        detail={
            "project_id": project.id,
            "has_command": bool(cfg["command"]),
            "command_cwd": cfg["command_cwd"],
            "blacklist_entries": len(cfg["blacklist"]["entries"]),
            "blacklist_paths": len(cfg["blacklist"]["paths"]),
            "quarantine_retention_days": cfg["quarantine_retention_days"],
            "timeout_seconds": cfg["timeout_seconds"],
        },
    ))
    db.commit()
    db.refresh(project)
    return cfg


# ---------------------------------------------------------------- 繁衍环境
def breeding_envs(db: Session, project: Project) -> list[TrainingEnv]:
    """项目绑定的有效繁衍环境（存在且属于项目属主），按 project.breed_env_ids 绑定顺序返回。"""
    return training_env_svc.valid_envs_for_owner(db, project.owner_id, project.breed_env_ids)


def _no_runs_clause():
    return ~select(DataBreedingRun.id).where(DataBreedingRun.task_id == DataBreedingTask.id).exists()


def _active_counts(db: Session, env_ids) -> dict[int, int]:
    """统计各环境当前 pending/running 的繁衍 run 数（跨项目、跨用户，仅按 env_id 聚合）。

    同时兼容没有 runs 的旧任务：旧任务按 task.env_id 计入一次。
    """
    ids = [int(i) for i in (env_ids or []) if i]
    if not ids:
        return {}
    counts: dict[int, int] = {}
    rows = db.execute(
        select(DataBreedingRun.env_id, func.count(DataBreedingRun.id))
        .where(
            DataBreedingRun.env_id.in_(ids),
            DataBreedingRun.status.in_(("pending", "running")),
        )
        .group_by(DataBreedingRun.env_id)
    ).all()
    for env_id, count in rows:
        if env_id is not None:
            counts[int(env_id)] = counts.get(int(env_id), 0) + int(count)
    legacy = db.execute(
        select(DataBreedingTask.env_id, func.count(DataBreedingTask.id))
        .where(
            DataBreedingTask.env_id.in_(ids),
            DataBreedingTask.status.in_(("pending", "running")),
            _no_runs_clause(),
        )
        .group_by(DataBreedingTask.env_id)
    ).all()
    for env_id, count in legacy:
        if env_id is not None:
            counts[int(env_id)] = counts.get(int(env_id), 0) + int(count)
    return counts


def _env_name_map(db: Session, env_ids) -> dict[int, str]:
    ids = {int(i) for i in (env_ids or []) if isinstance(i, int) and not isinstance(i, bool) and i}
    if not ids:
        return {}
    envs = db.scalars(select(TrainingEnv).where(TrainingEnv.id.in_(ids))).all()
    return {e.id: e.name for e in envs}


def _run_env_ids(task: DataBreedingTask, runs) -> list[int]:
    """任务选中的繁衍环境 id 列表（以 task.env_ids 为准，旧任务从 runs/env_id 推导）。"""
    if isinstance(task.env_ids, list) and task.env_ids:
        out: list[int] = []
        for item in task.env_ids:
            if isinstance(item, int) and not isinstance(item, bool) and item not in out:
                out.append(item)
        if out:
            return out
    out = []
    for run in runs:
        if isinstance(run.env_id, int) and run.env_id not in out:
            out.append(run.env_id)
    if not out and isinstance(task.env_id, int):
        out = [task.env_id]
    return out


# ---------------------------------------------------------------- DTO
def run_dto(run: DataBreedingRun, env_name: str = "") -> dict:
    return {
        "id": run.id,
        "task_id": run.task_id,
        "env_id": run.env_id,
        "env_name": env_name or "",
        "status": run.status,
        "work_dir": run.work_dir,
        "output_dir": run.output_dir,
        "quarantine_dir": run.quarantine_dir,
        "remote_pid": run.remote_pid,
        "exit_code": run.exit_code,
        "summary": run.summary,
        "error": run.error or "",
        "log_tail": run.log_tail or "",
        "is_registered": bool(run.is_registered),
        "dataset_version": run.dataset_version,
        "created_at": _iso(run.created_at),
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
    }


def _legacy_run_dto(task: DataBreedingTask, env_name: str = "") -> dict:
    """旧任务没有 runs 时，按任务原字段合成一条只读 run 供 DTO 展示。"""
    return {
        "id": 0,
        "task_id": task.id,
        "env_id": task.env_id,
        "env_name": env_name or "",
        "status": task.status,
        "work_dir": task.work_dir,
        "output_dir": task.output_dir,
        "quarantine_dir": task.quarantine_dir,
        "remote_pid": task.remote_pid,
        "exit_code": task.exit_code,
        "summary": task.summary,
        "error": task.error or "",
        "log_tail": task.log_tail or "",
        "is_registered": bool(task.is_registered),
        "dataset_version": task.dataset_version,
        "created_at": _iso(task.created_at),
        "started_at": _iso(task.started_at),
        "finished_at": _iso(task.finished_at),
    }


def task_dto(task: DataBreedingTask, env_name: str = "", *, runs=None, names: dict[int, str] | None = None) -> dict:
    names = names or {}
    if runs is None:
        runs = list(task.runs or [])
    run_dicts: list[dict] = []
    if runs:
        for run in runs:
            run_dicts.append(run_dto(run, names.get(run.env_id, "") if run.env_id else ""))
    elif task.env_id is not None or task.work_dir:
        run_dicts.append(_legacy_run_dto(task, env_name))
    env_ids = _run_env_ids(task, runs)
    env_names = [names.get(eid, "") for eid in env_ids]
    if tasks_first := (task.env_id if task.env_id is not None else (env_ids[0] if env_ids else None)):
        first_env_name = names.get(tasks_first, "") or (env_name if env_name else "")
    else:
        first_env_name = env_name or ""
    joined_names = "、".join(n for n in env_names if n)
    output_dirs = [
        r.output_dir for r in runs
        if r.status == "succeeded" and isinstance(r.output_dir, str) and r.output_dir
    ]
    legacy_output = task.output_dir
    legacy_work = task.work_dir
    legacy_env_id = task.env_id
    if runs:
        legacy_env_id = runs[0].env_id
        legacy_work = runs[0].work_dir
        legacy_output = runs[0].output_dir
    return {
        "id": task.id,
        "project_id": task.project_id,
        "name": task.name,
        "status": task.status,
        "source_path": task.source_path,
        "output_dir": legacy_output,
        "work_dir": legacy_work,
        "env_id": legacy_env_id,
        "env_name": joined_names or first_env_name,
        "env_ids": env_ids,
        "env_names": env_names,
        "runs": run_dicts,
        "output_dirs": output_dirs,
        "category": task.category,
        "weight": float(task.weight) if task.weight is not None else 1.0,
        "params": task.params if isinstance(task.params, dict) else {},
        "is_registered": bool(task.is_registered),
        "dataset_version": task.dataset_version,
        "summary": task.summary,
        "error": task.error or "",
        "log_tail": task.log_tail or "",
        "exit_code": task.exit_code,
        "created_at": _iso(task.created_at),
        "started_at": _iso(task.started_at),
        "finished_at": _iso(task.finished_at),
    }


def task_dto_for(db: Session, task: DataBreedingTask, *, runs=None) -> dict:
    if runs is None:
        runs = list(task.runs or [])
    env_ids = _run_env_ids(task, runs)
    if task.env_id is not None and task.env_id not in env_ids:
        env_ids = [*env_ids, task.env_id]
    names = _env_name_map(db, env_ids)
    env_name = names.get(task.env_id, "") if task.env_id is not None else ""
    if not env_name and env_ids:
        env_name = names.get(env_ids[0], "")
    return task_dto(task, env_name, runs=runs, names=names)


def _runs_by_task(db: Session, task_ids) -> dict[int, list[DataBreedingRun]]:
    ids = [int(i) for i in (task_ids or []) if i]
    if not ids:
        return {}
    grouped: dict[int, list[DataBreedingRun]] = {i: [] for i in ids}
    rows = db.scalars(
        select(DataBreedingRun)
        .where(DataBreedingRun.task_id.in_(ids))
        .order_by(DataBreedingRun.id)
    ).all()
    for run in rows:
        grouped.setdefault(run.task_id, []).append(run)
    return grouped


def breeding_view(db: Session, project: Project, user: User) -> dict:
    owner = project.owner_id == user.id
    cfg = normalize_config(project.breeding_config) if owner else normalize_config(None)
    tasks = db.scalars(
        select(DataBreedingTask)
        .where(DataBreedingTask.project_id == project.id)
        .order_by(DataBreedingTask.id.desc())
        .limit(TASK_LIST_LIMIT)
    ).all()
    envs = breeding_envs(db, project)
    counts = _active_counts(db, [e.id for e in envs]) if owner else {}
    env_items: list[dict] = []
    if owner:
        for e in envs:
            env_items.append({
                "id": e.id,
                "name": e.name,
                "host": e.host,
                "username": e.username,
                "port": e.port,
                "remote_root": e.remote_root,
                "running": counts.get(e.id, 0),
            })
    grouped = _runs_by_task(db, [t.id for t in tasks])
    env_ids: set[int] = set()
    for t in tasks:
        if isinstance(t.env_ids, list):
            env_ids.update(i for i in t.env_ids if isinstance(i, int) and not isinstance(i, bool))
        if isinstance(t.env_id, int):
            env_ids.add(t.env_id)
        for r in grouped.get(t.id, []):
            if isinstance(r.env_id, int):
                env_ids.add(r.env_id)
    names = _env_name_map(db, env_ids)
    return {
        "config": cfg,
        "tasks": [task_dto(t, names.get(t.env_id, ""), runs=grouped.get(t.id, []), names=names) for t in tasks],
        "can_manage": owner,
        "env_bound": bool(envs),
        "envs": env_items,
        # 兼容旧字段：第一台繁衍环境的摘要（前端改用 envs）
        "env": env_items[0] if env_items else None,
    }


def get_task(db: Session, user: User, project_id: int, task_id: int) -> DataBreedingTask:
    project = proj_svc.get_project_or_404(db, user, project_id)
    task = db.get(DataBreedingTask, task_id)
    if task is None or task.project_id != project.id:
        raise HTTPException(status_code=404, detail="繁衍任务不存在")
    return task


# ---------------------------------------------------------------- 旧任务兼容
def _ensure_runs(db: Session, task: DataBreedingTask) -> list[DataBreedingRun]:
    """旧任务没有 runs 时按任务原字段补建一条 run（仅在轮询/取消/清理等写路径调用）。"""
    runs = list(task.runs or [])
    if runs:
        return runs
    if task.env_id is None and not task.work_dir:
        return []
    status = task.status if task.status in ("pending", "running", *RUN_TERMINAL) else (
        "succeeded" if task.status == "partial" else "failed"
    )
    run = DataBreedingRun(
        task_id=task.id,
        project_id=task.project_id,
        env_id=task.env_id,
        status=status,
        work_dir=task.work_dir,
        output_dir=task.output_dir or (f"{task.work_dir}/output" if task.work_dir else None),
        quarantine_dir=task.quarantine_dir or (f"{task.work_dir}/quarantine" if task.work_dir else None),
        remote_pid=task.remote_pid,
        exit_code=task.exit_code,
        summary=task.summary,
        error=task.error or "",
        log_tail=task.log_tail or "",
        is_registered=bool(task.is_registered),
        dataset_version=task.dataset_version,
        registered_at=task.registered_at,
        quarantine_pruned_at=task.quarantine_pruned_at,
        created_at=task.created_at or utcnow(),
        started_at=task.started_at,
        finished_at=task.finished_at,
    )
    task.runs.append(run)
    if not (isinstance(task.env_ids, list) and task.env_ids) and task.env_id is not None:
        task.env_ids = [task.env_id]
    db.flush()
    return list(task.runs)


# ---------------------------------------------------------------- 远端脚本与文件
def render_command(template: str, mapping: dict[str, str]) -> str:
    """替换命令模板占位符；所有值用 shlex.quote 包裹，避免注入。"""

    def repl(match: re.Match) -> str:
        return shlex.quote(str(mapping.get(match.group(1), "")))

    return _PLACEHOLDER_RE.sub(repl, template)


def _blacklist_text(entries: list[str], paths: list[str]) -> str:
    lines = [*entries, *paths]
    return ("\n".join(lines) + "\n") if lines else ""


def _run_dirs(task: DataBreedingTask, run: DataBreedingRun | None) -> tuple[str, str, str]:
    if run is not None:
        work = run.work_dir or ""
        output = run.output_dir or (f"{work}/output" if work else "")
        quarantine = run.quarantine_dir or (f"{work}/quarantine" if work else "")
        return work, output, quarantine
    work = task.work_dir or ""
    output = task.output_dir or (f"{work}/output" if work else "")
    quarantine = task.quarantine_dir or (f"{work}/quarantine" if work else "")
    return work, output, quarantine


def _files_for_run(
    task: DataBreedingTask,
    run: DataBreedingRun,
    project: Project,
    cfg: dict,
    env_name: str = "",
    *,
    env_activate: str = "",
) -> dict[str, str]:
    """构建写入某个 run 远端工作目录的文本文件（键为远端绝对路径）。"""
    work_dir, output_dir, quarantine_dir = _run_dirs(task, run)
    entries = cfg["blacklist"]["entries"]
    paths = cfg["blacklist"]["paths"]
    config_payload = {
        "task_id": task.id,
        "run_id": run.id,
        "task_name": task.name,
        "project_id": project.id,
        "project_name": project.name,
        "env_id": run.env_id,
        "env_name": env_name,
        "input_dir": task.source_path,
        "source_path": task.source_path,
        "output_dir": output_dir,
        "work_dir": work_dir,
        "quarantine_dir": quarantine_dir,
        "blacklist": {"entries": entries, "paths": paths},
        "blacklist_file": f"{work_dir}/blacklist.txt",
        "blacklist_json": f"{work_dir}/blacklist.json",
        "params": task.params if isinstance(task.params, dict) else {},
        "weight": float(task.weight if task.weight is not None else 1.0),
        "category": task.category,
        "command": cfg["command"],
        "command_cwd": cfg["command_cwd"],
        "timeout_seconds": cfg["timeout_seconds"],
        "created_at": _iso(task.created_at),
    }
    blacklist_payload = {"entries": entries, "paths": paths}
    manifest_payload = _manifest_payload(
        task, project, cfg, run=run, env_name=env_name, status=run.status, result=run.summary,
    )
    script = build_run_script(task, cfg, run=run, env_activate=env_activate)
    return {
        f"{work_dir}/config.json": json.dumps(config_payload, ensure_ascii=False, indent=2),
        f"{work_dir}/blacklist.json": json.dumps(blacklist_payload, ensure_ascii=False, indent=2),
        f"{work_dir}/blacklist.txt": _blacklist_text(entries, paths),
        f"{work_dir}/manifest.json": json.dumps(manifest_payload, ensure_ascii=False, indent=2),
        f"{work_dir}/run.sh": script,
    }


def build_run_script(
    task: DataBreedingTask, cfg: dict, *, run: DataBreedingRun | None = None, env_activate: str | None = None,
) -> str:
    work_dir, output_dir, quarantine_dir = _run_dirs(task, run)
    mapping = {
        "input": task.source_path,
        "output": output_dir,
        "work_dir": work_dir,
        "config": f"{work_dir}/config.json",
        "blacklist": f"{work_dir}/blacklist.txt",
        "quarantine": quarantine_dir,
    }
    command = render_command(cfg["command"], mapping)
    cwd = (cfg.get("command_cwd") or "").strip() or work_dir
    lines = [
        "#!/usr/bin/env bash",
        'WORKDIR="$(cd "$(dirname "$0")" && pwd)"',
        'echo $$ > "$WORKDIR/orbit.pid"',
        "trap 'rc=$?; if [ ! -f \"$WORKDIR/orbit.exit\" ]; then echo \"$rc\" > \"$WORKDIR/orbit.exit\"; fi' EXIT",
        'mkdir -p "$WORKDIR/output" "$WORKDIR/quarantine"',
    ]
    activate = (env_activate or "").strip()
    if activate:
        lines.append(activate)
    lines.append(
        f"cd {shlex.quote(cwd)} || {{ echo \"无法进入工作目录：{cwd}\" > \"$WORKDIR/breed.log\"; "
        "echo 127 > \"$WORKDIR/orbit.exit\"; exit 127; }"
    )
    lines.extend([
        "set +e",
        f"{command} > \"$WORKDIR/breed.log\" 2>&1",
        "code=$?",
        'echo "$code" > "$WORKDIR/orbit.exit"',
        'exit "$code"',
    ])
    return "\n".join(lines) + "\n"


def build_launch_command(env: TrainingEnv, work_dir: str) -> str:
    activate = (getattr(env, "activate_cmd", None) or "").strip()
    prefix = f"{activate} ; " if activate else ""
    return (
        f"{prefix}cd {shlex.quote(work_dir)} && rm -f orbit.exit orbit.pid breed.log && "
        "( if command -v setsid >/dev/null 2>&1; "
        "then setsid nohup bash run.sh </dev/null >/dev/null 2>&1 & "
        "else nohup bash run.sh </dev/null >/dev/null 2>&1 & fi ) ; echo launched"
    )


def _manifest_payload(
    task: DataBreedingTask,
    project: Project,
    cfg: dict,
    *,
    run: DataBreedingRun | None = None,
    env_name: str = "",
    status: str | None = None,
    result,
) -> dict:
    work_dir, output_dir, quarantine_dir = _run_dirs(task, run)
    env_id = run.env_id if run is not None else task.env_id
    entries = cfg["blacklist"]["entries"]
    paths = cfg["blacklist"]["paths"]
    return {
        "task_id": task.id,
        "run_id": run.id if run is not None else None,
        "project_id": project.id,
        "project_name": project.name,
        "task_name": task.name,
        "env_id": env_id,
        "env_name": env_name,
        "status": status if status is not None else (run.status if run is not None else task.status),
        "input_dir": task.source_path,
        "source_path": task.source_path,
        "output_dir": output_dir,
        "work_dir": work_dir,
        "quarantine_dir": quarantine_dir,
        "category": task.category,
        "weight": float(task.weight if task.weight is not None else 1.0),
        "params": task.params if isinstance(task.params, dict) else {},
        "command": cfg["command"],
        "command_cwd": cfg["command_cwd"],
        "blacklist": {
            "entries_count": len(entries),
            "paths_count": len(paths),
            "paths": list(paths),
            "entries_preview": list(entries[:20]),
        },
        "blacklist_file": f"{work_dir}/blacklist.txt",
        "blacklist_json": f"{work_dir}/blacklist.json",
        "created_at": _iso(task.created_at),
        "started_at": _iso(run.started_at if run is not None else task.started_at),
        "finished_at": _iso(run.finished_at if run is not None else task.finished_at),
        "updated_at": _iso(utcnow()),
        "result": result,
        "error": (run.error or "") if run is not None else (task.error or ""),
        "log_tail": (run.log_tail or "") if run is not None else (task.log_tail or ""),
        "is_registered": bool(run.is_registered if run is not None else task.is_registered),
        "dataset_version": run.dataset_version if run is not None else task.dataset_version,
    }


def _write_manifest_safe(
    target, task: DataBreedingTask, run: DataBreedingRun,
    project: Project, cfg: dict, env_name: str = "",
) -> bool:
    work_dir, _, _ = _run_dirs(task, run)
    if not work_dir:
        return True
    try:
        payload = _manifest_payload(
            task, project, cfg, run=run, env_name=env_name, status=run.status, result=run.summary,
        )
        remote_ssh.write_file(
            target, f"{work_dir}/manifest.json", json.dumps(payload, ensure_ascii=False, indent=2),
        )
    except Exception as exc:  # noqa: BLE001 manifest 回写失败不影响任务状态
        log.warning("写回繁衍 run #%s（任务 #%s）manifest 失败：%s", run.id, task.id, exc)
        return False
    return True


# ---------------------------------------------------------------- 启动任务
def _truncate(text: str, limit: int) -> str:
    text = str(text or "").strip()
    if limit <= 0:
        return ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _validate_weight(value) -> float:
    if value is None:
        return 1.0
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise HTTPException(status_code=422, detail="采样权重必须是数字")
    weight = float(value)
    if not math.isfinite(weight) or weight < 0:
        raise HTTPException(status_code=422, detail="采样权重必须是非负有限数字")
    return weight


def _resolve_source_row(prev: ProjectConfigVersion, source_path: str):
    dataset = prev.dataset if isinstance(prev.dataset, dict) else {}
    for row in dataset.get("rows") or []:
        if isinstance(row, (list, tuple)) and len(row) >= 3 and _norm_path(row[2]) == source_path:
            return copy.deepcopy(list(row))
    return None


def _select_envs(db: Session, project: Project, envs: list[TrainingEnv], payload: dict) -> list[TrainingEnv]:
    """解析请求选择的一个或多个繁衍环境。

    规则：
    - env_ids 非 None 时以 env_ids 为准（同时传 env_id 也忽略 env_id）；
      必须为非空 list，元素为非 bool 正整数，去重保持提交顺序，且全部已绑定到项目；
    - 仅 env_id：等价 env_ids=[env_id]；
    - 两者都未传：从已绑定环境中自动选择当前全局 pending/running run 最少的一台（并列按绑定顺序）。
    """
    by_id = {e.id: e for e in envs}
    unbound_detail = "所选繁衍环境未绑定到该项目或不可用"
    raw_env_ids = payload.get("env_ids")
    if raw_env_ids is not None:
        if not isinstance(raw_env_ids, list):
            raise HTTPException(status_code=422, detail=unbound_detail)
        if not raw_env_ids:
            raise HTTPException(status_code=422, detail="请至少选择一个繁衍环境")
        selected_ids: list[int] = []
        for item in raw_env_ids:
            if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
                raise HTTPException(status_code=422, detail=unbound_detail)
            if item in selected_ids:
                continue
            if item not in by_id:
                raise HTTPException(status_code=422, detail=unbound_detail)
            selected_ids.append(item)
        return [by_id[i] for i in selected_ids]

    raw_env_id = payload.get("env_id")
    if raw_env_id is not None:
        if isinstance(raw_env_id, bool) or not isinstance(raw_env_id, int) or raw_env_id <= 0:
            raise HTTPException(status_code=422, detail=unbound_detail)
        env = by_id.get(raw_env_id)
        if env is None:
            raise HTTPException(status_code=422, detail=unbound_detail)
        return [env]

    counts = _active_counts(db, [e.id for e in envs])
    # min 在并列时返回迭代顺序中的第一个，即项目绑定顺序
    return [min(envs, key=lambda e: counts.get(e.id, 0))]


def _launch_run(
    settings, env: TrainingEnv, task: DataBreedingTask, run: DataBreedingRun,
    project: Project, cfg: dict, env_name: str,
) -> str:
    """写入某个 run 的远端文件并启动；成功返回空串，失败返回错误描述。"""
    activate = (getattr(env, "activate_cmd", None) or "").strip()
    files = _files_for_run(task, run, project, cfg, env_name, env_activate=activate)
    try:
        target = training_env_svc.target_for(env, secret=_secret(settings))
        for path, content in files.items():
            remote_ssh.write_file(target, path, content)
        launch = build_launch_command(env, run.work_dir or "")
        result = remote_ssh.run(target, launch, timeout=_command_timeout(settings))
        if result.exit_code != 0 or "launched" not in (result.stdout or ""):
            detail = (result.stderr or result.stdout or "").strip()[:300]
            return (
                f"启动远端繁衍任务失败（退出码 {result.exit_code}）"
                + (f"：{detail}" if detail else "")
            )
        return ""
    except Exception as exc:  # noqa: BLE001 远端写入 / 执行失败
        return f"启动远端繁衍任务失败：{str(exc).strip() or exc.__class__.__name__}"


def start_task(
    db: Session, user: User, project_id: int, payload: dict, *, settings=None,
) -> dict:
    project = proj_svc.get_owned_project(db, user, project_id)
    payload = payload or {}
    settings_obj = settings or get_settings()

    # 1) 繁衍环境（独立于训练环境 / 测试环境）：必须已绑定；可选择多台
    envs = breeding_envs(db, project)
    if not envs:
        raise HTTPException(
            status_code=409,
            detail="项目未绑定繁衍环境，请先在项目页绑定繁衍环境后再启动数据繁衍",
        )
    selected = _select_envs(db, project, envs, payload)
    env_map = {e.id: e for e in selected}

    # 2) 繁衍命令配置
    cfg = normalize_config(project.breeding_config)
    if not cfg["command"].strip():
        raise HTTPException(status_code=409, detail="请先在项目页配置数据繁衍命令")

    # 3) 源目录
    raw_source = payload.get("source_path")
    if not isinstance(raw_source, str) or not raw_source.strip():
        raise HTTPException(status_code=422, detail="请填写繁衍源目录")
    source_path = _norm_path(raw_source)
    if not source_path:
        raise HTTPException(status_code=422, detail="请填写繁衍源目录")
    if len(source_path) > SOURCE_PATH_MAX_LEN:
        raise HTTPException(status_code=422, detail=f"繁衍源目录不能超过 {SOURCE_PATH_MAX_LEN} 个字符")

    prev = proj_svc.current_version(db, project)
    test_paths = {_norm_path(test_parts(t)[1]) for t in (prev.tests or []) if test_parts(t)[1]}
    if source_path in test_paths:
        raise HTTPException(status_code=422, detail="繁衍源目录不能是独立测试集目录")

    # 4) 名称 / 类别 / 权重 / 参数
    source_row = _resolve_source_row(prev, source_path)
    raw_name = payload.get("name")
    if raw_name is not None and not isinstance(raw_name, str):
        raise HTTPException(status_code=422, detail="任务名称必须是字符串")
    name = (raw_name or "").strip()
    if not name:
        base = posixpath.basename(source_path.rstrip("/")) or "数据"
        name = f"繁衍-{base}"
    name = _truncate(name, NAME_MAX_LEN)

    raw_category = payload.get("category")
    if raw_category is not None and not isinstance(raw_category, str):
        raise HTTPException(status_code=422, detail="类别必须是字符串")
    category = (raw_category or "").strip()
    if not category and isinstance(source_row, list) and len(source_row) > 1:
        category = str(source_row[1] or "").strip()
    if not category:
        category = "音频"
    category = _truncate(category, CATEGORY_MAX_LEN)

    weight = _validate_weight(payload.get("weight"))
    params = payload.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise HTTPException(status_code=422, detail="params 必须是对象")
    try:
        encoded = json.dumps(params, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="params 必须是可序列化为 JSON 的对象") from exc
    if len(encoded) > PARAMS_MAX_CHARS:
        raise HTTPException(status_code=422, detail="params 过大")

    now = utcnow()
    env_ids = [e.id for e in selected]
    first_env = selected[0]
    task = DataBreedingTask(
        firm_id=project.firm_id,
        project_id=project.id,
        config_version_id=prev.id,
        user_id=user.id,
        env_id=first_env.id,
        env_ids=env_ids,
        name=name,
        status="pending",
        source_path=source_path,
        source_row=source_row,
        category=category,
        weight=weight,
        params=params,
        error="",
        log_tail="",
        is_registered=False,
        created_at=now,
        updated_at=now,
    )
    db.add(task)
    db.flush()

    runs: list[DataBreedingRun] = []
    for env in selected:
        remote_root = (env.remote_root or "").strip() or "/tmp/orbit"
        work_dir = f"{remote_root.rstrip('/')}/p{project.id}/breed/{task.id}/env-{env.id}"
        run = DataBreedingRun(
            task_id=task.id,
            project_id=project.id,
            env_id=env.id,
            status="pending",
            work_dir=work_dir,
            output_dir=f"{work_dir}/output",
            quarantine_dir=f"{work_dir}/quarantine",
            error="",
            log_tail="",
            is_registered=False,
            created_at=now,
            updated_at=now,
        )
        db.add(run)
        runs.append(run)
    db.flush()

    for run in runs:
        env = env_map[run.env_id]
        env_name = env.name or ""
        launch_error = _launch_run(settings_obj, env, task, run, project, cfg, env_name)
        stamp = utcnow()
        if launch_error:
            run.status = "failed"
            run.error = launch_error[:1000]
            run.finished_at = stamp
        else:
            run.status = "running"
            run.started_at = stamp
            run.error = ""
            run.log_tail = ""
        run.updated_at = stamp

    _aggregate_task(db, task, project, runs, utcnow(), register=True, settings=settings_obj, emit_events=False)
    from app.services import ops as ops_svc

    start_status = "error" if task.status == "failed" else "ok"
    start_summary = (
        f"启动数据繁衍任务 #{task.id}「{task.name}」（{len(selected)} 个繁衍环境）"
    )
    if start_status == "error":
        start_summary += f"：{(task.error or '启动失败')[:160]}"
    ops_svc.record_event(
        db, category="breeding", action="breeding.start", status=start_status, actor="user",
        firm_id=project.firm_id, project_id=project.id,
        summary=start_summary,
        detail={"task_id": task.id, "name": task.name, "env_ids": env_ids,
                "run_count": len(runs), "status": task.status, "source_path": task.source_path},
    )

    db.add(AuditLog(
        firm_id=project.firm_id,
        user_id=user.id,
        action="project.breeding.start",
        detail={
            "project_id": project.id,
            "task_id": task.id,
            "name": task.name,
            "source_path": task.source_path,
            "env_id": task.env_id,
            "env_name": (env_map.get(task.env_id).name if task.env_id in env_map else ""),
            "env_ids": env_ids,
            "env_names": [(env_map.get(i).name if i in env_map else "") for i in env_ids],
            "run_count": len(runs),
            "runs": [
                {
                    "id": r.id,
                    "env_id": r.env_id,
                    "env_name": (env_map.get(r.env_id).name if r.env_id in env_map else ""),
                    "status": r.status,
                }
                for r in runs
            ],
            "status": task.status,
        },
    ))
    db.commit()
    db.refresh(task)
    return task_dto_for(db, task)


# ---------------------------------------------------------------- 轮询
def _build_poll_script(task: DataBreedingTask, run: DataBreedingRun | None = None) -> str:
    work_dir, output_dir, _ = _run_dirs(task, run)
    work = shlex.quote(work_dir)
    output = shlex.quote(output_dir)
    log_path = shlex.quote(f"{work_dir}/breed.log")
    result_path = shlex.quote(f"{output_dir}/result.json")
    lines = [
        f"d={work}",
        f"printf '@@BREED {int(task.id)}\\n'",
        "if [ -f \"$d/orbit.exit\" ]; then printf 'exit=%s\\n' "
        "\"$(tr -d '[:space:]' < \"$d/orbit.exit\" 2>/dev/null)\"; else printf 'exit=missing\\n'; fi",
        "if [ -f \"$d/orbit.pid\" ]; then p=$(tr -dc '0-9' < \"$d/orbit.pid\" 2>/dev/null); "
        "if [ -n \"$p\" ]; then printf 'pid=%s\\n' \"$p\"; "
        "if kill -0 \"$p\" 2>/dev/null; then printf 'alive=1\\n'; else printf 'alive=0\\n'; fi; "
        "else printf 'pid=missing\\nalive=0\\n'; fi; else printf 'pid=missing\\nalive=0\\n'; fi",
        f"if [ -f {log_path} ]; then printf 'logsize=%s\\n' "
        f"\"$(wc -c < {log_path} 2>/dev/null | tr -d '[:space:]')\"; else printf 'logsize=0\\n'; fi",
        f"if [ -d {output} ]; then printf 'outcount=%s\\n' \"$(find {output} -type f 2>/dev/null | wc -l | tr -d '[:space:]')\"; "
        "else printf 'outcount=0\\n'; fi",
        f"if [ -f {result_path} ]; then printf 'result=1\\n'; else printf 'result=0\\n'; fi",
    ]
    return "\n".join(lines) + "\n"


def parse_poll_output(stdout: str, task_id: int | None = None) -> dict | None:
    current: dict | None = None
    found: dict | None = None
    header = f"@@BREED {int(task_id)}" if task_id is not None else None
    for raw in (stdout or "").splitlines():
        line = raw.strip()
        if line.startswith("@@BREED"):
            current = {"exit": None, "pid": None, "alive": False, "logsize": 0, "outcount": 0, "result": False}
            found = current
            if header and line != header:
                current = None  # 其它任务的输出段跳过
            continue
        if current is None or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if key == "exit":
            if value and value != "missing":
                try:
                    current["exit"] = int(value)
                except ValueError:
                    current["exit"] = -1
        elif key == "pid":
            if value and value != "missing":
                try:
                    current["pid"] = int(value)
                except ValueError:
                    current["pid"] = None
        elif key == "alive":
            current["alive"] = value == "1"
        elif key == "logsize":
            try:
                current["logsize"] = max(0, int(value))
            except ValueError:
                current["logsize"] = 0
        elif key == "outcount":
            try:
                current["outcount"] = max(0, int(value))
            except ValueError:
                current["outcount"] = 0
        elif key == "result":
            current["result"] = value == "1"
    return found


def _collect_tail(target, task: DataBreedingTask, run: DataBreedingRun, logsize: int) -> str:
    if not logsize or logsize <= 0:
        return run.log_tail or ""
    work_dir, _, _ = _run_dirs(task, run)
    offset = max(0, int(logsize) - LOG_TAIL_CHARS)
    try:
        data = remote_ssh.read_range(
            target, f"{work_dir}/breed.log", offset=offset, max_bytes=LOG_TAIL_CHARS,
        )
    except Exception as exc:  # noqa: BLE001 日志读取失败沿用已有 tail
        log.warning("读取繁衍 run #%s（任务 #%s）日志失败：%s", run.id, task.id, exc)
        return run.log_tail or ""
    text = (data or b"").decode("utf-8", errors="replace")
    return text[-LOG_TAIL_CHARS:]


def _last_line(text: str, limit: int = 200) -> str:
    for line in reversed((text or "").splitlines()):
        stripped = line.strip()
        if stripped:
            return stripped if len(stripped) <= limit else stripped[: limit - 1] + "…"
    return ""


def _nonneg_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float) and math.isfinite(value) and value >= 0 and float(value).is_integer():
        return int(value)
    return None


def _read_result_json(target, task: DataBreedingTask, run: DataBreedingRun) -> dict | None:
    _, output_dir, _ = _run_dirs(task, run)
    try:
        raw = remote_ssh.read_file(target, f"{output_dir}/result.json", max_bytes=RESULT_JSON_LIMIT)
    except Exception as exc:  # noqa: BLE001 无 result.json / 读取失败
        log.debug("读取繁衍 run #%s（任务 #%s）result.json 失败：%s", run.id, task.id, exc)
        return None
    if not raw:
        return None
    try:
        obj = json.loads(raw.decode("utf-8", errors="replace"))
    except Exception:  # noqa: BLE001 非法 / 截断 JSON
        return None
    return obj if isinstance(obj, dict) else None


def _build_summary(result_obj: dict | None, out_count: int, quarantine_dir: str | None) -> dict:
    obj = result_obj or {}
    kept = _nonneg_int(obj.get("kept"))
    rejected = _nonneg_int(obj.get("rejected"))
    total = _nonneg_int(obj.get("total"))
    if kept is None:
        kept = int(out_count)
    if rejected is None:
        rejected = 0
    if total is None or total < kept + rejected:
        total = kept + rejected
    stats = obj.get("stats") if isinstance(obj.get("stats"), dict) else {}
    qdir = obj.get("quarantine_dir")
    qdir = str(qdir).strip() if isinstance(qdir, str) and str(qdir).strip() else (quarantine_dir or "")
    return {
        "kept": kept,
        "rejected": rejected,
        "total": total,
        "quarantine_dir": qdir,
        "stats": stats,
        "output_files": int(out_count),
        "exit_code": 0,
    }


# ---------------------------------------------------------------- 自动登记
def _register_outputs(
    db: Session, task: DataBreedingTask, project: Project, runs: list[DataBreedingRun],
) -> str:
    """把任务下所有成功 run 的输出目录登记为项目新的训练数据源，只生成一个新 D 版本；幂等。

    返回 registered（新增了 D 版本）/ existing（输出均已登记或已存在）/ skipped（无可登记输出）。
    """
    succeeded = [
        r for r in runs
        if r.status == "succeeded" and isinstance(r.output_dir, str) and r.output_dir.strip()
    ]
    if not succeeded:
        return "skipped"
    if task.is_registered and all(r.is_registered for r in succeeded):
        return "existing"

    prev = proj_svc.current_version(db, project)
    ds = copy.deepcopy(prev.dataset) if isinstance(prev.dataset, dict) else {"ver": 1, "rows": []}
    rows = list(ds.get("rows") or [])
    ds_ver = int(ds.get("ver") or prev.version or 1)
    existing_paths = {
        _norm_path(r[2]) for r in rows
        if isinstance(r, (list, tuple)) and len(r) >= 3
    }
    test_paths = {_norm_path(test_parts(t)[1]) for t in (prev.tests or []) if test_parts(t)[1]}
    used_names = {
        str(r[0]).strip() for r in rows
        if isinstance(r, (list, tuple)) and len(r) >= 1
    }
    env_names = _env_name_map(db, [r.env_id for r in succeeded])
    multi = len(succeeded) > 1
    base_task_name = _truncate(task.name or f"繁衍-{task.id}", 200)
    category = _truncate(task.category or "音频", CATEGORY_MAX_LEN) or "音频"
    weight = float(task.weight if task.weight is not None else 1.0)

    appended: list[tuple[DataBreedingRun, str, str]] = []
    handled: list[tuple[DataBreedingRun, str, str, bool]] = []
    skipped = 0
    for run in succeeded:
        out_path = _norm_path(run.output_dir)
        if not out_path:
            skipped += 1
            continue
        env_name = env_names.get(run.env_id, "") if run.env_id else ""
        if out_path in existing_paths:
            handled.append((run, out_path, "", True))
            continue
        if out_path in test_paths:
            log.warning("繁衍任务 #%s 输出目录与测试集目录相同，跳过自动登记：%s", task.id, out_path)
            skipped += 1
            continue
        base_name = base_task_name
        if multi:
            label = env_name or (f"环境 {run.env_id}" if run.env_id else f"运行 {run.id}")
            base_name = _truncate(f"{base_task_name} · {label}", 200)
        name = base_name
        if name in used_names:
            suffix = f" #{task.id}"
            name = (base_name[: max(1, 200 - len(suffix))] + suffix).strip()
            seq = 2
            while name in used_names:
                suffix = f" #{task.id}-{seq}"
                name = (base_name[: max(1, 200 - len(suffix))] + suffix).strip()
                seq += 1
        used_names.add(name)
        existing_paths.add(out_path)
        note_parts = [f"繁衍生成 · 任务 #{task.id}"]
        if env_name:
            note_parts.append(f"环境 {env_name}")
        elif run.env_id:
            note_parts.append(f"环境 #{run.env_id}")
        note_parts.append(f"源 {task.source_path}")
        note = _truncate(" · ".join(note_parts), 500)
        rows.append([name, category, out_path, weight, 1, note])
        appended.append((run, out_path, name))
        handled.append((run, out_path, name, False))

    now = utcnow()
    ver = None
    if appended:
        ds["ver"] = ds_ver + 1
        ds["rows"] = rows
        ver = ProjectConfigVersion(
            project_id=project.id,
            version=int(prev.version or 0) + 1,
            info=list(prev.info),
            metric_keys=list(prev.metric_keys),
            metric_names=list(prev.metric_names) if prev.metric_names else None,
            task_type=version_task_type(prev, project),
            base_metrics=list(prev.base_metrics or []),
            dataset=ds,
            tests=copy.deepcopy(prev.tests),
            brief=prev.brief,
        )
        db.add(ver)
        db.flush()
        project.current_version_id = ver.id
        target_ver = ds["ver"]
    else:
        target_ver = ds_ver

    if not handled:
        return "skipped"

    for run, _path, _name, _is_existing in handled:
        run.is_registered = True
        run.dataset_version = target_ver
        if run.registered_at is None:
            run.registered_at = now
    task.is_registered = True
    task.dataset_version = target_ver
    if task.registered_at is None:
        task.registered_at = now

    detail = {
        "project_id": project.id,
        "task_id": task.id,
        "dataset_version": target_ver,
        "outputs": [
            {
                "env_id": run.env_id,
                "path": path,
                "name": name,
                "existing": is_existing,
            }
            for run, path, name, is_existing in handled
        ],
    }
    if ver is not None:
        detail["config_version"] = ver.version
    else:
        detail["existing"] = True
    db.add(AuditLog(
        firm_id=project.firm_id,
        user_id=task.user_id or project.owner_id,
        action="project.breeding.register",
        detail=detail,
    ))
    try:
        from app.services import ops as ops_svc

        ops_svc.record_event(
            db, category="breeding", action="breeding.register", status="ok", actor="scheduler",
            firm_id=project.firm_id, project_id=project.id,
            summary=(
                f"数据繁衍任务 #{task.id}「{task.name}」登记 {len(handled)} 个训练数据源"
                f"（D{target_ver}）"
            ),
            detail=detail,
        )
    except Exception:  # noqa: BLE001 事件失败不影响登记
        pass
    return "registered" if appended else "existing"


def _register_output(db: Session, task: DataBreedingTask, project: Project) -> str:
    """兼容旧调用：登记任务当前成功输出（以 runs 为准；无 runs 的旧任务按任务字段合成）。"""
    runs = list(task.runs or [])
    if not runs:
        if task.env_id is None and not task.work_dir:
            return "skipped"
        runs = [DataBreedingRun(
            id=0,
            task_id=task.id,
            project_id=task.project_id,
            env_id=task.env_id,
            status=task.status if task.status in RUN_TERMINAL else ("succeeded" if task.status == "partial" else "failed"),
            work_dir=task.work_dir,
            output_dir=task.output_dir,
            quarantine_dir=task.quarantine_dir,
            summary=task.summary,
            error=task.error or "",
            log_tail=task.log_tail or "",
            is_registered=bool(task.is_registered),
            dataset_version=task.dataset_version,
            registered_at=task.registered_at,
        )]
    return _register_outputs(db, task, project, runs)


# ---------------------------------------------------------------- 状态汇总
def _problem_message(run: DataBreedingRun) -> str:
    msg = (run.error or "").strip()
    if msg:
        return msg
    return "已取消" if run.status == "cancelled" else "繁衍任务失败"


def _notify_project(
    db: Session,
    project: Project,
    *,
    kind: str,
    title: str,
    body: str,
    severity: str,
    dedupe_key: str,
    cooldown_seconds: int = 86400,
) -> None:
    """向项目属主写一条繁衍通知；任何异常只记日志，绝不影响繁衍主流程。"""
    try:
        from app.services import user_notifications

        user_notifications.emit_to_project(
            db,
            project,
            kind=kind,
            title=title,
            body=body,
            severity=severity,
            target_type="project",
            target_id=project.id,
            link_path=f"/projects/{project.id}",
            dedupe_key=dedupe_key,
            cooldown_seconds=cooldown_seconds,
        )
    except Exception:  # noqa: BLE001 通知失败不影响繁衍状态汇总
        log.warning("繁衍任务通知写入失败（%s project=%s）", kind, getattr(project, "id", None), exc_info=True)


def _breeding_registered_body(task: DataBreedingTask, runs: list[DataBreedingRun]) -> str:
    summary = task.summary if isinstance(task.summary, dict) else {}
    kept = int(summary.get("kept") or 0)
    total = int(summary.get("total") or 0)
    outputs = len([r for r in runs if r.status == "succeeded" and r.output_dir])
    return "\n".join([
        f"任务：#{task.id}「{task.name}」",
        f"产物：{outputs} 个输出目录（保留 {kept} / 总数 {total}）",
        f"数据版本：D{task.dataset_version}",
    ])


def _notify_breeding_result(
    db: Session,
    project: Project,
    task: DataBreedingTask,
    runs: list[DataBreedingRun],
) -> None:
    """繁衍任务终态通知：失败 / 取消 critical，部分成功 warning；全部成功由登记通知负责。"""
    if task.status == "succeeded":
        return
    success = len([r for r in runs if r.status == "succeeded"])
    problems = len([r for r in runs if r.status in ("failed", "cancelled")])
    if task.status == "partial":
        severity, title = "warning", "数据繁衍任务部分成功"
    elif task.status == "cancelled":
        severity, title = "critical", "数据繁衍任务已取消"
    else:
        severity, title = "critical", "数据繁衍任务失败"
    body = "\n".join([
        f"任务：#{task.id}「{task.name}」",
        f"成功 {success} / 失败或取消 {problems}",
        f"错误：{(task.error or '未知原因')[:200]}",
    ])
    _notify_project(
        db, project,
        kind="breeding_failed", title=title, body=body, severity=severity,
        dedupe_key=f"breeding_failed:{task.id}",
    )


def _aggregate_task(
    db: Session,
    task: DataBreedingTask,
    project: Project,
    runs: list[DataBreedingRun],
    now,
    *,
    register: bool = True,
    settings=None,
    emit_events: bool = True,
) -> bool:
    """根据 runs 汇总任务 status / summary / error / log_tail / 旧列，并在终态时自动登记。"""
    runs = list(runs or [])
    if not runs:
        return False
    old_status = task.status
    statuses = [r.status for r in runs]
    active = any(s in ("pending", "running") for s in statuses)
    env_ids = _run_env_ids(task, runs)
    if not (isinstance(task.env_ids, list) and task.env_ids) and env_ids:
        task.env_ids = env_ids
    env_names = _env_name_map(db, env_ids)
    now = now or utcnow()

    if active:
        task.status = "pending" if all(s == "pending" for s in statuses) else "running"
        started = [r.started_at for r in runs if r.started_at is not None]
        if started:
            task.started_at = min(started)
        task.finished_at = None
    else:
        status_set = set(statuses)
        if status_set == {"succeeded"}:
            new_status = "succeeded"
        elif "succeeded" in status_set:
            new_status = "partial"
        elif status_set == {"cancelled"}:
            new_status = "cancelled"
        else:
            new_status = "failed"
        task.status = new_status
        finished = [r.finished_at for r in runs if r.finished_at is not None]
        task.finished_at = max(finished) if finished else now
        if task.started_at is None:
            started = [r.started_at for r in runs if r.started_at is not None]
            if started:
                task.started_at = min(started)

    # 旧列兼容：记录第一条 run 的值
    first = runs[0]
    task.env_id = first.env_id if first.env_id is not None else task.env_id
    if first.work_dir:
        task.work_dir = first.work_dir
    if first.output_dir:
        task.output_dir = first.output_dir
    if first.quarantine_dir:
        task.quarantine_dir = first.quarantine_dir
    task.remote_pid = first.remote_pid
    task.exit_code = first.exit_code
    if first.quarantine_pruned_at is not None:
        task.quarantine_pruned_at = first.quarantine_pruned_at

    # 汇总成功 run 的 summary
    succeeded = [r for r in runs if r.status == "succeeded"]
    if succeeded:
        kept = rejected = total = out_files = 0
        dirs: list[dict] = []
        stats_by_env: list[dict] = []
        for run in succeeded:
            sm = run.summary if isinstance(run.summary, dict) else {}
            kept += int(sm.get("kept") or 0)
            rejected += int(sm.get("rejected") or 0)
            total += int(sm.get("total") or 0)
            out_files += int(sm.get("output_files") or 0)
            env_name = env_names.get(run.env_id, "") if run.env_id else ""
            dirs.append({
                "env_id": run.env_id,
                "env_name": env_name,
                "output_dir": run.output_dir,
                "summary": run.summary,
            })
            stats_by_env.append({
                "env_id": run.env_id,
                "env_name": env_name,
                "stats": sm.get("stats") if isinstance(sm.get("stats"), dict) else {},
            })
        if len(succeeded) == 1:
            summary = dict(succeeded[0].summary or {})
            summary.update({
                "kept": kept,
                "rejected": rejected,
                "total": total,
                "output_files": out_files,
            })
            summary["dirs"] = dirs
            summary["outputs"] = dirs
        else:
            summary = {
                "kept": kept,
                "rejected": rejected,
                "total": total,
                "output_files": out_files,
                "quarantine_dir": succeeded[0].quarantine_dir or "",
                "stats": {"by_env": stats_by_env},
                "exit_code": 0,
                "dirs": dirs,
                "outputs": dirs,
            }
        task.summary = summary
    else:
        task.summary = None

    # 汇总错误信息
    problems = [r for r in runs if r.status in ("failed", "cancelled")]
    if problems:
        if len(runs) == 1:
            task.error = (problems[0].error or "")[:1000]
        else:
            parts = []
            for run in problems:
                label = env_names.get(run.env_id, "") if run.env_id else ""
                label = label or (f"环境 #{run.env_id}" if run.env_id else f"运行 #{run.id}")
                parts.append(f"{label}：{_problem_message(run)}")
            task.error = _truncate("；".join(parts), 1000)
    else:
        task.error = ""

    # 汇总日志尾部
    if len(runs) == 1:
        task.log_tail = runs[0].log_tail or ""
    else:
        parts = []
        for run in runs:
            tail = (run.log_tail or "").strip()
            if tail:
                label = env_names.get(run.env_id, "") if run.env_id else ""
                label = label or (f"环境 #{run.env_id}" if run.env_id else f"运行 #{run.id}")
                parts.append(f"[{label}]\n{tail}")
        task.log_tail = "\n".join(parts)[-LOG_TAIL_CHARS:]

    if not active and register and succeeded and not task.is_registered:
        outcome = ""
        register_error = ""
        try:
            outcome = _register_outputs(db, task, project, runs)
        except Exception as exc:  # noqa: BLE001 登记异常只记日志并通知，不影响任务终态
            log.warning("登记繁衍任务 #%s 输出失败：%s", task.id, exc)
            register_error = f"登记输出失败：{str(exc).strip()[:200]}"
        if outcome in ("registered", "existing"):
            # 登记后回写成功 run 的 manifest（包含 is_registered / dataset_version）
            cfg = normalize_config(project.breeding_config)
            manifest_errors: list[str] = []
            for run in succeeded:
                env = db.get(TrainingEnv, run.env_id) if run.env_id else None
                if env is None:
                    continue
                try:
                    target = training_env_svc.target_for(env, secret=_secret(settings or get_settings()))
                    if _write_manifest_safe(target, task, run, project, cfg, env.name or "") is False:
                        manifest_errors.append(f"run #{run.id}")
                except Exception as exc:  # noqa: BLE001 manifest 回写失败不影响登记结果
                    log.warning("登记后回写繁衍 run #%s manifest 失败：%s", run.id, exc)
                    manifest_errors.append(f"run #{run.id}")
            if manifest_errors:
                register_error = "manifest 回写失败：" + "、".join(manifest_errors)
        if outcome == "registered":
            _notify_project(
                db, project,
                kind="breeding_registered",
                title=f"繁衍完成，已登记 D{task.dataset_version}",
                body=_breeding_registered_body(task, succeeded),
                severity="info",
                dedupe_key=f"breeding_registered:{task.id}",
            )
        if register_error:
            _notify_project(
                db, project,
                kind="breeding_register_failed",
                title="数据繁衍登记失败",
                body=(
                    f"任务：#{task.id}「{task.name}」\n"
                    f"错误：{register_error[:200]}\n"
                    "任务输出已保留，可稍后在项目数据版本中重新登记。"
                ),
                severity="warning",
                dedupe_key=f"breeding_register_failed:{task.id}",
            )
    if (
        emit_events
        and old_status != task.status
        and not active
        and task.status in ("succeeded", "partial", "failed", "cancelled")
    ):
        try:
            from app.services import ops as ops_svc

            summary = task.summary if isinstance(task.summary, dict) else {}
            kept = int(summary.get("kept") or 0)
            total = int(summary.get("total") or 0)
            if task.status == "succeeded":
                finish_status = "ok"
                finish_summary = f"数据繁衍任务 #{task.id}「{task.name}」完成：保留 {kept} / 总数 {total}"
            elif task.status == "partial":
                finish_status = "ok"
                finish_summary = (
                    f"数据繁衍任务 #{task.id}「{task.name}」部分成功：保留 {kept} / 总数 {total}"
                    + (f" · {(task.error or '')[:120]}" if task.error else "")
                )
            elif task.status == "cancelled":
                finish_status = "error"
                finish_summary = f"数据繁衍任务 #{task.id}「{task.name}」已取消"
            else:
                finish_status = "error"
                finish_summary = (
                    f"数据繁衍任务 #{task.id}「{task.name}」失败：{(task.error or '未知原因')[:160]}"
                )
            ops_svc.record_event(
                db, category="breeding", action="breeding.finish", status=finish_status, actor="scheduler",
                firm_id=task.firm_id, project_id=task.project_id,
                summary=finish_summary,
                detail={"task_id": task.id, "name": task.name, "status": task.status,
                        "kept": kept, "total": total, "error": (task.error or "")[:300]},
            )
        except Exception:  # noqa: BLE001 事件失败不影响任务状态
            pass
    if old_status != task.status and not active and task.status in TASK_TERMINAL:
        _notify_breeding_result(db, project, task, runs)
    return old_status != task.status


# ---------------------------------------------------------------- 单 run 轮询
def _run_elapsed_base(task: DataBreedingTask, run: DataBreedingRun):
    candidates = [
        run.started_at, run.created_at,
        task.started_at, task.created_at,
    ]
    present = [value for value in candidates if value is not None]
    return min(present) if present else None


def _kill_script(target_obj, marker: str) -> str:
    fallback = str(int(target_obj.remote_pid)) if getattr(target_obj, "remote_pid", None) else ""
    work_dir = getattr(target_obj, "work_dir", "") or ""
    return (
        f"cd {shlex.quote(work_dir)} && "
        "{ pid=''; if [ -f orbit.pid ]; then pid=$(cat orbit.pid 2>/dev/null | tr -dc '0-9'); fi; "
        f"if [ -z \"$pid\" ]; then pid={shlex.quote(fallback)}; fi; "
        "if [ -n \"$pid\" ]; then kill -TERM -- -$pid 2>/dev/null || kill -TERM $pid 2>/dev/null || true; "
        "sleep 1; kill -KILL -- -$pid 2>/dev/null || kill -KILL $pid 2>/dev/null || true; fi; "
        f"touch {shlex.quote(marker)}; }}"
    )


def _fail_run(run: DataBreedingRun, message: str, now) -> None:
    run.status = "failed"
    run.error = message[:1000]
    run.finished_at = now


def _poll_run(
    db: Session,
    settings,
    task: DataBreedingTask,
    project: Project,
    cfg: dict,
    run: DataBreedingRun,
    env: TrainingEnv | None,
    env_name: str,
    now,
) -> bool:
    """轮询单个 run；返回该 run 是否有状态变化。"""
    if run.status not in ("pending", "running"):
        return False

    base = _run_elapsed_base(task, run)
    elapsed = (now - base).total_seconds() if base is not None else 0.0

    if run.status == "pending":
        if run.started_at is None and elapsed > PENDING_GRACE_SECONDS:
            _fail_run(run, "繁衍任务未能成功启动", now)
            return True
        return False

    if env is None:
        _fail_run(run, "繁衍环境不存在或已删除", now)
        return True
    if not run.work_dir:
        _fail_run(run, "繁衍任务工作目录缺失", now)
        return True

    try:
        target = training_env_svc.target_for(env, secret=_secret(settings))
        result = remote_ssh.run(target, _build_poll_script(task, run), timeout=_command_timeout(settings))
    except Exception as exc:  # noqa: BLE001 SSH 暂不可用：保持 running，下次重试
        log.warning("轮询繁衍 run #%s（任务 #%s）失败：%s", run.id, task.id, exc)
        return False
    poll = parse_poll_output(result.stdout, task.id)
    if poll is None:
        if result.exit_code != 0:
            log.warning(
                "轮询繁衍 run #%s（任务 #%s）返回退出码 %s：%s",
                run.id, task.id, result.exit_code, (result.stderr or result.stdout or "").strip()[:200],
            )
        return False

    changed = False
    if poll.get("pid") and run.remote_pid != poll["pid"]:
        run.remote_pid = int(poll["pid"])
        changed = True

    exit_code = poll.get("exit")

    # 1) 已写出退出码：按结果处理（即使略超时也以真实结果为准）
    if exit_code is not None:
        logsize = int(poll.get("logsize") or 0)
        tail = _collect_tail(target, task, run, logsize)
        run.log_tail = tail
        run.exit_code = int(exit_code)
        run.finished_at = now
        if int(exit_code) != 0:
            last = _last_line(tail)
            run.status = "failed"
            run.error = f"繁衍任务失败，退出码 {int(exit_code)}" + (f"；日志末尾：{last}" if last else "")
            _write_manifest_safe(target, task, run, project, cfg, env_name)
            return True
        out_count = int(poll.get("outcount") or 0)
        if out_count <= 0:
            run.status = "failed"
            run.error = "繁衍任务完成但输出目录为空"
            _write_manifest_safe(target, task, run, project, cfg, env_name)
            return True
        result_obj = _read_result_json(target, task, run) if poll.get("result") else None
        summary = _build_summary(result_obj, out_count, run.quarantine_dir)
        run.summary = summary
        run.status = "succeeded"
        run.error = ""
        _write_manifest_safe(target, task, run, project, cfg, env_name)
        return True

    # 2) 超时：终止远端进程组并标记失败
    if elapsed > float(cfg["timeout_seconds"]):
        try:
            remote_ssh.run(
                target, _kill_script(run, "orbit.timeout"),
                timeout=max(_command_timeout(settings), POLL_TIMEOUT_FLOOR),
            )
        except Exception as exc:  # noqa: BLE001 终止失败也按超时收尾
            log.warning("终止超时繁衍 run #%s（任务 #%s）失败：%s", run.id, task.id, exc)
        tail = _collect_tail(target, task, run, int(poll.get("logsize") or 0))
        run.log_tail = tail
        run.status = "failed"
        run.error = "繁衍任务超时"
        run.finished_at = now
        _write_manifest_safe(target, task, run, project, cfg, env_name)
        return True

    # 3) 进程存活：继续等待
    if poll.get("alive"):
        return changed

    # 4) 无退出码且进程不存在：宽限期后按异常消失失败
    if elapsed <= VANISH_GRACE_SECONDS:
        return changed
    tail = _collect_tail(target, task, run, int(poll.get("logsize") or 0))
    run.log_tail = tail
    last = _last_line(tail)
    run.status = "failed"
    run.error = "远端繁衍进程已消失（未写入 orbit.exit）" + (f"；日志末尾：{last}" if last else "")
    run.finished_at = now
    _write_manifest_safe(target, task, run, project, cfg, env_name)
    return True


def _poll_one(db: Session, settings, task: DataBreedingTask, now) -> bool:
    project = db.get(Project, task.project_id)
    runs = _ensure_runs(db, task)
    if project is None:
        if runs:
            for run in runs:
                if run.status in ("pending", "running"):
                    _fail_run(run, "项目不存在", now)
            task.status = "failed"
            task.error = "项目不存在"
            task.finished_at = now
        else:
            task.status = "failed"
            task.error = "项目不存在"
            task.finished_at = now
        return True
    if not runs:
        if task.status == "pending":
            started = task.started_at or task.created_at
            elapsed = (now - started).total_seconds() if started is not None else 0.0
            if task.started_at is None and elapsed > PENDING_GRACE_SECONDS:
                task.status = "failed"
                task.error = "繁衍任务未能成功启动"
                task.finished_at = now
                return True
            return False
        task.status = "failed"
        task.error = "繁衍任务工作目录缺失"
        task.finished_at = now
        return True

    cfg = normalize_config(project.breeding_config)
    env_ids = {r.env_id for r in runs if r.env_id is not None}
    envs = {
        e.id: e for e in db.scalars(select(TrainingEnv).where(TrainingEnv.id.in_(env_ids))).all()
    } if env_ids else {}
    changed = False
    for run in runs:
        if run.status not in ("pending", "running"):
            continue
        try:
            env = envs.get(run.env_id) if run.env_id is not None else None
            env_name = env.name if env is not None else ""
            did = _poll_run(db, settings, task, project, cfg, run, env, env_name, now)
        except Exception as exc:  # noqa: BLE001 单个 run 异常不影响其它 run
            log.exception("处理繁衍 run #%s（任务 #%s）失败：%s", run.id, task.id, exc)
            did = False
        if did:
            changed = True
    status_changed = _aggregate_task(db, task, project, runs, now, settings=settings)
    return bool(changed or status_changed)


def poll_tasks(db: Session, settings=None) -> bool:
    """扫描 pending/running 任务并推进各 run 状态；同时执行到期的隔离样本清理。返回是否有变化。"""
    settings = settings if settings is not None else get_settings()
    now = utcnow()
    changed = False
    tasks = db.scalars(
        select(DataBreedingTask)
        .where(DataBreedingTask.status.in_(("pending", "running")))
        .order_by(DataBreedingTask.id)
    ).all()
    for task in tasks:
        try:
            did = _poll_one(db, settings, task, now)
        except Exception as exc:  # noqa: BLE001 单个任务异常不影响其它任务
            log.exception("处理繁衍任务 #%s 失败：%s", task.id, exc)
            db.rollback()
            continue
        if did:
            try:
                db.commit()
            except Exception as exc:  # noqa: BLE001
                log.exception("保存繁衍任务 #%s 状态失败：%s", task.id, exc)
                db.rollback()
                continue
            changed = True
    try:
        pruned = prune_quarantines(db, settings)
    except Exception as exc:  # noqa: BLE001
        log.exception("清理繁衍隔离目录失败：%s", exc)
        db.rollback()
        pruned = 0
    return bool(changed or pruned > 0)


def prune_quarantines(db: Session, settings=None) -> int:
    """按 run 清理超过保留期的隔离样本目录；仅删除 run.work_dir 下的 quarantine 目录，0 天永久保留。"""
    settings = settings if settings is not None else get_settings()
    now = utcnow()
    # 旧任务无 runs：先按旧字段补建一条 run，保持旧库可清理
    legacy_tasks = db.scalars(
        select(DataBreedingTask).where(
            DataBreedingTask.status.in_(TASK_TERMINAL),
            DataBreedingTask.quarantine_pruned_at.is_(None),
            DataBreedingTask.quarantine_dir.is_not(None),
            DataBreedingTask.finished_at.is_not(None),
            _no_runs_clause(),
        )
    ).all()
    for task in legacy_tasks:
        try:
            _ensure_runs(db, task)
        except Exception as exc:  # noqa: BLE001
            log.warning("补建旧繁衍任务 #%s run 失败：%s", task.id, exc)
    if legacy_tasks:
        db.flush()
    runs = db.scalars(
        select(DataBreedingRun).where(
            DataBreedingRun.status.in_(RUN_TERMINAL),
            DataBreedingRun.quarantine_pruned_at.is_(None),
            DataBreedingRun.quarantine_dir.is_not(None),
            DataBreedingRun.finished_at.is_not(None),
        ).order_by(DataBreedingRun.id)
    ).all()
    pruned = 0
    for run in runs:
        project = db.get(Project, run.project_id)
        cfg = normalize_config(project.breeding_config if project is not None else None)
        days = int(cfg["quarantine_retention_days"])
        if days <= 0:
            continue  # 永久保留
        if run.finished_at is None or (now - run.finished_at) < timedelta(days=days):
            continue
        q = _norm_path(run.quarantine_dir)
        w = _norm_path(run.work_dir)
        if not q or not w or q == w or not q.startswith(w + "/") or posixpath.basename(q) != "quarantine":
            continue  # 安全保护：只清理 run 工作目录内的 quarantine 目录
        env = db.get(TrainingEnv, run.env_id) if run.env_id else None
        if env is None:
            continue
        try:
            target = training_env_svc.target_for(env, secret=_secret(settings))
            script = f"if [ -d {shlex.quote(q)} ]; then rm -rf -- {shlex.quote(q)}; fi"
            result = remote_ssh.run(target, script, timeout=_command_timeout(settings))
            if result.exit_code == 0:
                run.quarantine_pruned_at = now
                db.flush()
                task = db.get(DataBreedingTask, run.task_id)
                if task is not None and task.quarantine_pruned_at is None:
                    first_run = task.runs[0] if task.runs else None
                    if first_run is not None and first_run.quarantine_pruned_at is not None:
                        task.quarantine_pruned_at = first_run.quarantine_pruned_at
                    elif first_run is None or first_run.id == run.id:
                        task.quarantine_pruned_at = now
                pruned += 1
        except Exception as exc:  # noqa: BLE001 清理失败留待下次
            log.warning("清理繁衍 run #%s（任务 #%s）隔离目录失败：%s", run.id, run.task_id, exc)
    if pruned:
        db.commit()
    return pruned


# ---------------------------------------------------------------- 取消
def cancel_task(db: Session, user: User, project_id: int, task_id: int, *, settings=None) -> dict:
    project = proj_svc.get_owned_project(db, user, project_id)
    task = db.get(DataBreedingTask, task_id)
    if task is None or task.project_id != project.id:
        raise HTTPException(status_code=404, detail="繁衍任务不存在")
    if task.status not in ("pending", "running"):
        raise HTTPException(status_code=409, detail=f"任务已结束（{task.status}），无法取消")
    settings_obj = settings or get_settings()
    now = utcnow()
    runs = _ensure_runs(db, task)
    env_ids = _run_env_ids(task, runs)
    env_names = _env_name_map(db, env_ids)
    cancelled_ids: list[int] = []
    for run in runs:
        if run.status not in ("pending", "running"):
            continue  # 已成功 / 已失败的 run 保持原状态
        if run.status == "running" and run.work_dir:
            env = db.get(TrainingEnv, run.env_id) if run.env_id else None
            if env is not None:
                try:
                    target = training_env_svc.target_for(env, secret=_secret(settings_obj))
                    remote_ssh.run(
                        target, _kill_script(run, "orbit.cancelled"),
                        timeout=max(_command_timeout(settings_obj), POLL_TIMEOUT_FLOOR),
                    )
                except Exception as exc:  # noqa: BLE001 远端终止失败仍按用户意图取消
                    run.error = f"取消时远端终止失败：{str(exc).strip()[:200]}"
                    log.warning("取消繁衍 run #%s（任务 #%s）时远端终止失败：%s", run.id, task.id, exc)
        run.status = "cancelled"
        run.finished_at = now
        run.updated_at = now
        cancelled_ids.append(run.id)
    _aggregate_task(db, task, project, runs, now, register=True, settings=settings_obj, emit_events=False)
    from app.services import ops as ops_svc

    ops_svc.record_event(
        db, category="breeding", action="breeding.cancel", status="ok", actor="user",
        firm_id=project.firm_id, project_id=project.id,
        summary=f"取消数据繁衍任务 #{task.id}「{task.name}」（{len(cancelled_ids)} 个环境）",
        detail={"task_id": task.id, "name": task.name, "run_ids": cancelled_ids, "status": task.status},
    )
    db.add(AuditLog(
        firm_id=project.firm_id,
        user_id=user.id,
        action="project.breeding.cancel",
        detail={
            "project_id": project.id,
            "task_id": task.id,
            "env_ids": env_ids,
            "env_names": [env_names.get(i, "") for i in env_ids],
            "run_ids": cancelled_ids,
            "status": task.status,
        },
    ))
    db.commit()
    db.refresh(task)
    return task_dto_for(db, task)


# ---------------------------------------------------------------- Agent / 协调者概览
def _compact_runs(task: DataBreedingTask, runs: list[DataBreedingRun], names: dict[int, str]) -> list[dict]:
    if not runs:
        return []
    return [
        {
            "id": r.id,
            "task_id": r.task_id,
            "env_id": r.env_id,
            "env_name": names.get(r.env_id, "") if r.env_id else "",
            "status": r.status,
            "output_dir": r.output_dir,
            "is_registered": bool(r.is_registered),
            "dataset_version": r.dataset_version,
            "summary": r.summary,
            "error": r.error or "",
        }
        for r in runs
    ]


def tool_overview(db: Session, project: Project) -> dict:
    cfg = normalize_config(project.breeding_config)
    tasks = db.scalars(
        select(DataBreedingTask)
        .where(DataBreedingTask.project_id == project.id)
        .order_by(DataBreedingTask.id.desc())
        .limit(10)
    ).all()
    envs = breeding_envs(db, project)
    grouped = _runs_by_task(db, [t.id for t in tasks])
    env_ids: set[int] = set()
    for t in tasks:
        if isinstance(t.env_ids, list):
            env_ids.update(i for i in t.env_ids if isinstance(i, int) and not isinstance(i, bool))
        if isinstance(t.env_id, int):
            env_ids.add(t.env_id)
        for r in grouped.get(t.id, []):
            if isinstance(r.env_id, int):
                env_ids.add(r.env_id)
    names = _env_name_map(db, env_ids)
    task_items: list[dict] = []
    for t in tasks:
        runs = grouped.get(t.id, [])
        dto = task_dto(t, names.get(t.env_id, ""), runs=runs, names=names)
        task_items.append({
            "id": t.id,
            "name": t.name,
            "status": t.status,
            "source_path": t.source_path,
            "env_id": dto["env_id"],
            "env_name": dto["env_name"],
            "env_ids": dto["env_ids"],
            "env_names": dto["env_names"],
            "runs": _compact_runs(t, runs, names),
            "output_dirs": dto["output_dirs"],
            "is_registered": bool(t.is_registered),
            "dataset_version": t.dataset_version,
            "summary": t.summary,
            "error": t.error or "",
            "log_tail": t.log_tail or "",
            "created_at": _iso(t.created_at),
            "started_at": _iso(t.started_at),
            "finished_at": _iso(t.finished_at),
        })
    return {
        "configured": bool(cfg["command"]),
        "command_configured": bool(cfg["command"]),
        "command_cwd": cfg["command_cwd"],
        "blacklist_entries": len(cfg["blacklist"]["entries"]),
        "blacklist_paths": len(cfg["blacklist"]["paths"]),
        "quarantine_retention_days": cfg["quarantine_retention_days"],
        "timeout_seconds": cfg["timeout_seconds"],
        "env_bound": bool(envs),
        "envs": [{"id": e.id, "name": e.name} for e in envs],
        "tasks": task_items,
    }
