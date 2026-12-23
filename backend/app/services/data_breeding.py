"""数据繁衍服务：项目级配置、远端繁衍任务调度、自动登记与隔离样本清理。

设计约定（通用繁衍工具）：
- 繁衍命令完全由项目配置（Project.breeding_config），平台只负责调度与约定：
  输入目录 -> 输出目录，命令模板占位符 ``{input}`` ``{output}`` ``{work_dir}`` ``{config}``
  ``{blacklist}`` ``{quarantine}`` 全部以 ``shlex.quote`` 替换；
- 任务在项目绑定的繁衍环境（Project.breed_env_ids，独立于训练环境 / 测试环境）上执行，
  同一项目可绑定多台繁衍环境：请求可指定 env_id，未指定时自动选择当前 running/pending
  繁衍任务最少的一台（并列按项目绑定顺序），不把数据拉回后端本机；
- 远端任务工作目录 ``<env.remote_root>/p<project_id>/breed/<task_id>`` 内写入
  config.json / blacklist.json / blacklist.txt / run.sh / manifest.json；
- 轮询仅使用 remote_ssh 的 run / read_file / read_range / write_file，便于测试 monkeypatch；
- 成功且输出目录非空时自动生成新的 ProjectConfigVersion（数据版本 D{n+1}）并追加数据源行；
- 黑名单与保留期均为项目级配置；隔离目录只允许清理 work_dir 下的 quarantine 目录。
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
from app.models import AuditLog, DataBreedingTask, Project, ProjectConfigVersion, TrainingEnv, User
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


def _active_counts(db: Session, env_ids) -> dict[int, int]:
    """统计各环境当前 pending/running 繁衍任务数（跨项目、跨用户，仅按 env_id 聚合）。"""
    ids = [int(i) for i in (env_ids or []) if i]
    if not ids:
        return {}
    rows = db.execute(
        select(DataBreedingTask.env_id, func.count(DataBreedingTask.id))
        .where(
            DataBreedingTask.env_id.in_(ids),
            DataBreedingTask.status.in_(("pending", "running")),
        )
        .group_by(DataBreedingTask.env_id)
    ).all()
    return {int(env_id): int(count) for env_id, count in rows}


def _env_name_map(db: Session, env_ids) -> dict[int, str]:
    ids = {int(i) for i in (env_ids or []) if i}
    if not ids:
        return {}
    envs = db.scalars(select(TrainingEnv).where(TrainingEnv.id.in_(ids))).all()
    return {e.id: e.name for e in envs}


# ---------------------------------------------------------------- DTO
def task_dto(task: DataBreedingTask, env_name: str = "") -> dict:
    return {
        "id": task.id,
        "project_id": task.project_id,
        "name": task.name,
        "status": task.status,
        "source_path": task.source_path,
        "output_dir": task.output_dir,
        "work_dir": task.work_dir,
        "env_id": task.env_id,
        "env_name": env_name or "",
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


def task_dto_for(db: Session, task: DataBreedingTask) -> dict:
    env = db.get(TrainingEnv, task.env_id) if task.env_id else None
    return task_dto(task, env.name if env is not None else "")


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
    names = _env_name_map(db, [t.env_id for t in tasks])
    return {
        "config": cfg,
        "tasks": [task_dto(t, names.get(t.env_id, "")) for t in tasks],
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


# ---------------------------------------------------------------- 远端脚本与文件
def render_command(template: str, mapping: dict[str, str]) -> str:
    """替换命令模板占位符；所有值用 shlex.quote 包裹，避免注入。"""

    def repl(match: re.Match) -> str:
        return shlex.quote(str(mapping.get(match.group(1), "")))

    return _PLACEHOLDER_RE.sub(repl, template)


def _blacklist_text(entries: list[str], paths: list[str]) -> str:
    lines = [*entries, *paths]
    return ("\n".join(lines) + "\n") if lines else ""


def _files_for_task(task: DataBreedingTask, project: Project, cfg: dict, *, env_activate: str = "") -> dict[str, str]:
    """构建写入远端工作目录的文本文件（键为远端绝对路径）。"""
    work_dir = task.work_dir
    entries = cfg["blacklist"]["entries"]
    paths = cfg["blacklist"]["paths"]
    config_payload = {
        "task_id": task.id,
        "task_name": task.name,
        "project_id": project.id,
        "project_name": project.name,
        "input_dir": task.source_path,
        "source_path": task.source_path,
        "output_dir": task.output_dir,
        "work_dir": work_dir,
        "quarantine_dir": task.quarantine_dir,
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
    manifest_payload = _manifest_payload(task, project, cfg, status="running", result=None)
    script = build_run_script(task, cfg, env_activate=env_activate)
    return {
        f"{work_dir}/config.json": json.dumps(config_payload, ensure_ascii=False, indent=2),
        f"{work_dir}/blacklist.json": json.dumps(blacklist_payload, ensure_ascii=False, indent=2),
        f"{work_dir}/blacklist.txt": _blacklist_text(entries, paths),
        f"{work_dir}/manifest.json": json.dumps(manifest_payload, ensure_ascii=False, indent=2),
        f"{work_dir}/run.sh": script,
    }


def build_run_script(task: DataBreedingTask, cfg: dict, *, env_activate: str | None = None) -> str:
    work_dir = task.work_dir
    mapping = {
        "input": task.source_path,
        "output": task.output_dir,
        "work_dir": work_dir,
        "config": f"{work_dir}/config.json",
        "blacklist": f"{work_dir}/blacklist.txt",
        "quarantine": task.quarantine_dir,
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


def _manifest_payload(task: DataBreedingTask, project: Project, cfg: dict, *, status: str, result) -> dict:
    entries = cfg["blacklist"]["entries"]
    paths = cfg["blacklist"]["paths"]
    return {
        "task_id": task.id,
        "project_id": project.id,
        "project_name": project.name,
        "task_name": task.name,
        "env_id": task.env_id,
        "status": status,
        "input_dir": task.source_path,
        "source_path": task.source_path,
        "output_dir": task.output_dir,
        "work_dir": task.work_dir,
        "quarantine_dir": task.quarantine_dir,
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
        "blacklist_file": f"{task.work_dir}/blacklist.txt",
        "blacklist_json": f"{task.work_dir}/blacklist.json",
        "created_at": _iso(task.created_at),
        "started_at": _iso(task.started_at),
        "finished_at": _iso(task.finished_at),
        "updated_at": _iso(utcnow()),
        "result": result,
        "error": task.error or "",
        "log_tail": task.log_tail or "",
        "is_registered": bool(task.is_registered),
        "dataset_version": task.dataset_version,
    }


def _write_manifest_safe(target, task: DataBreedingTask, project: Project, cfg: dict) -> None:
    if not task.work_dir:
        return
    try:
        payload = _manifest_payload(task, project, cfg, status=task.status, result=task.summary)
        remote_ssh.write_file(
            target, f"{task.work_dir}/manifest.json", json.dumps(payload, ensure_ascii=False, indent=2),
        )
    except Exception as exc:  # noqa: BLE001 manifest 回写失败不影响任务状态
        log.warning("写回繁衍任务 #%s manifest 失败：%s", task.id, exc)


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


def start_task(
    db: Session, user: User, project_id: int, payload: dict, *, settings=None,
) -> dict:
    project = proj_svc.get_owned_project(db, user, project_id)
    payload = payload or {}

    # 1) 繁衍环境（独立于训练环境 / 测试环境）：必须已绑定；可指定 env_id，否则按活跃任务数最少自动选择
    envs = breeding_envs(db, project)
    if not envs:
        raise HTTPException(
            status_code=409,
            detail="项目未绑定繁衍环境，请先在项目页绑定繁衍环境后再启动数据繁衍",
        )
    raw_env_id = payload.get("env_id")
    if raw_env_id is not None:
        if isinstance(raw_env_id, bool) or not isinstance(raw_env_id, int):
            raise HTTPException(status_code=422, detail="所选繁衍环境未绑定到该项目或不可用")
        by_id = {e.id: e for e in envs}
        env = by_id.get(raw_env_id)
        if env is None:
            raise HTTPException(status_code=422, detail="所选繁衍环境未绑定到该项目或不可用")
    else:
        counts = _active_counts(db, [e.id for e in envs])
        # min 在并列时返回迭代顺序中的第一个，即项目绑定顺序
        env = min(envs, key=lambda e: counts.get(e.id, 0))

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
    task = DataBreedingTask(
        firm_id=project.firm_id,
        project_id=project.id,
        config_version_id=prev.id,
        user_id=user.id,
        env_id=env.id,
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
    remote_root = (env.remote_root or "").strip() or "/tmp/orbit"
    task.work_dir = f"{remote_root.rstrip('/')}/p{project.id}/breed/{task.id}"
    task.output_dir = f"{task.work_dir}/output"
    task.quarantine_dir = f"{task.work_dir}/quarantine"

    activate = (getattr(env, "activate_cmd", None) or "").strip()
    files = _files_for_task(task, project, cfg, env_activate=activate)

    launch_error = ""
    try:
        target = training_env_svc.target_for(env, secret=_secret(settings or get_settings()))
        for path, content in files.items():
            remote_ssh.write_file(target, path, content)
        launch = build_launch_command(env, task.work_dir)
        result = remote_ssh.run(target, launch, timeout=_command_timeout(settings or get_settings()))
        if result.exit_code != 0 or "launched" not in (result.stdout or ""):
            detail = (result.stderr or result.stdout or "").strip()[:300]
            launch_error = f"启动远端繁衍任务失败（退出码 {result.exit_code}）" + (f"：{detail}" if detail else "")
    except Exception as exc:  # noqa: BLE001 远端写入 / 执行失败
        launch_error = f"启动远端繁衍任务失败：{str(exc).strip() or exc.__class__.__name__}"

    if launch_error:
        task.status = "failed"
        task.error = launch_error[:1000]
        task.finished_at = utcnow()
    else:
        task.status = "running"
        task.started_at = utcnow()
        task.error = ""
        task.log_tail = ""

    db.add(AuditLog(
        firm_id=project.firm_id,
        user_id=user.id,
        action="project.breeding.start",
        detail={
            "project_id": project.id,
            "task_id": task.id,
            "name": task.name,
            "source_path": task.source_path,
            "env_id": env.id,
            "env_name": env.name,
            "status": task.status,
        },
    ))
    db.commit()
    db.refresh(task)
    return task_dto(task, env.name)


# ---------------------------------------------------------------- 轮询
def _build_poll_script(task: DataBreedingTask) -> str:
    work = shlex.quote(task.work_dir)
    output = shlex.quote(task.output_dir)
    log_path = shlex.quote(f"{task.work_dir}/breed.log")
    result_path = shlex.quote(f"{task.output_dir}/result.json")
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


def _collect_tail(target, task: DataBreedingTask, logsize: int) -> str:
    if not logsize or logsize <= 0:
        return ""
    offset = max(0, int(logsize) - LOG_TAIL_CHARS)
    try:
        data = remote_ssh.read_range(
            target, f"{task.work_dir}/breed.log", offset=offset, max_bytes=LOG_TAIL_CHARS,
        )
    except Exception as exc:  # noqa: BLE001 日志读取失败沿用已有 tail
        log.warning("读取繁衍任务 #%s 日志失败：%s", task.id, exc)
        return task.log_tail or ""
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


def _read_result_json(target, task: DataBreedingTask) -> dict | None:
    try:
        raw = remote_ssh.read_file(target, f"{task.output_dir}/result.json", max_bytes=RESULT_JSON_LIMIT)
    except Exception as exc:  # noqa: BLE001 无 result.json / 读取失败
        log.debug("读取繁衍任务 #%s result.json 失败：%s", task.id, exc)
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


def _register_output(db: Session, task: DataBreedingTask, project: Project) -> str:
    """把繁衍输出目录登记为项目新的训练数据源并生成 D{n+1}；幂等。返回 registered|existing|skipped。"""
    prev = proj_svc.current_version(db, project)
    ds = copy.deepcopy(prev.dataset) if isinstance(prev.dataset, dict) else {"ver": 1, "rows": []}
    rows = list(ds.get("rows") or [])
    ds_ver = int(ds.get("ver") or prev.version or 1)
    out_path = _norm_path(task.output_dir)
    if any(
        isinstance(r, (list, tuple)) and len(r) >= 3 and _norm_path(r[2]) == out_path for r in rows
    ):
        # 同路径已登记：不重复追加，仍算成功
        task.is_registered = True
        task.dataset_version = ds_ver
        if task.registered_at is None:
            task.registered_at = utcnow()
        db.add(AuditLog(
            firm_id=project.firm_id,
            user_id=task.user_id or project.owner_id,
            action="project.breeding.register",
            detail={
                "project_id": project.id,
                "task_id": task.id,
                "dataset_version": ds_ver,
                "path": out_path,
                "existing": True,
            },
        ))
        return "existing"
    test_paths = {_norm_path(test_parts(t)[1]) for t in (prev.tests or []) if test_parts(t)[1]}
    if out_path in test_paths:
        log.warning("繁衍任务 #%s 输出目录与测试集目录相同，跳过自动登记", task.id)
        return "skipped"

    base_name = _truncate(task.name or f"繁衍-{task.id}", 200)
    used = {str(r[0]).strip() for r in rows if isinstance(r, (list, tuple)) and len(r) >= 1}
    name = base_name
    if name in used:
        suffix = f" #{task.id}"
        name = (base_name[: max(1, 200 - len(suffix))] + suffix).strip()
        seq = 2
        while name in used:
            suffix = f" #{task.id}-{seq}"
            name = (base_name[: max(1, 200 - len(suffix))] + suffix).strip()
            seq += 1
    category = _truncate(task.category or "音频", CATEGORY_MAX_LEN) or "音频"
    weight = float(task.weight if task.weight is not None else 1.0)
    note = _truncate(f"繁衍生成 · 任务 #{task.id} · 源 {task.source_path}", 500)
    rows.append([name, category, out_path, weight, 1, note])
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
    task.is_registered = True
    task.dataset_version = ds["ver"]
    task.registered_at = utcnow()
    db.add(AuditLog(
        firm_id=project.firm_id,
        user_id=task.user_id or project.owner_id,
        action="project.breeding.register",
        detail={
            "project_id": project.id,
            "task_id": task.id,
            "dataset_version": ds["ver"],
            "config_version": ver.version,
            "name": name,
            "path": out_path,
        },
    ))
    return "registered"


def _kill_script(task: DataBreedingTask, marker: str) -> str:
    fallback = str(int(task.remote_pid)) if task.remote_pid else ""
    return (
        f"cd {shlex.quote(task.work_dir)} && "
        "{ pid=''; if [ -f orbit.pid ]; then pid=$(cat orbit.pid 2>/dev/null | tr -dc '0-9'); fi; "
        f"if [ -z \"$pid\" ]; then pid={shlex.quote(fallback)}; fi; "
        "if [ -n \"$pid\" ]; then kill -TERM -- -$pid 2>/dev/null || kill -TERM $pid 2>/dev/null || true; "
        "sleep 1; kill -KILL -- -$pid 2>/dev/null || kill -KILL $pid 2>/dev/null || true; fi; "
        f"touch {shlex.quote(marker)}; }}"
    )


def _poll_one(db: Session, settings, task: DataBreedingTask, now) -> bool:
    project = db.get(Project, task.project_id)
    if project is None:
        task.status = "failed"
        task.error = "项目不存在"
        task.finished_at = now
        return True

    if task.status == "pending":
        started = task.started_at or task.created_at
        elapsed = (now - started).total_seconds() if started is not None else 0.0
        if task.started_at is None and elapsed > PENDING_GRACE_SECONDS:
            task.status = "failed"
            task.error = "繁衍任务未能成功启动"
            task.finished_at = now
            return True
        return False

    cfg = normalize_config(project.breeding_config)
    env = db.get(TrainingEnv, task.env_id) if task.env_id else None
    if env is None:
        task.status = "failed"
        task.error = "繁衍环境不存在或已删除"
        task.finished_at = now
        return True
    if not task.work_dir:
        task.status = "failed"
        task.error = "繁衍任务工作目录缺失"
        task.finished_at = now
        return True

    try:
        target = training_env_svc.target_for(env, secret=_secret(settings))
        result = remote_ssh.run(target, _build_poll_script(task), timeout=_command_timeout(settings))
    except Exception as exc:  # noqa: BLE001 SSH 暂不可用：保持 running，下次重试
        log.warning("轮询繁衍任务 #%s 失败：%s", task.id, exc)
        return False
    poll = parse_poll_output(result.stdout, task.id)
    if poll is None:
        if result.exit_code != 0:
            log.warning(
                "轮询繁衍任务 #%s 返回退出码 %s：%s",
                task.id, result.exit_code, (result.stderr or result.stdout or "").strip()[:200],
            )
        return False

    changed = False
    if poll.get("pid") and task.remote_pid != poll["pid"]:
        task.remote_pid = int(poll["pid"])
        changed = True

    started = task.started_at or task.created_at
    elapsed = (now - started).total_seconds() if started is not None else 0.0
    exit_code = poll.get("exit")

    # 1) 已写出退出码：按结果处理（即使略超时也以真实结果为准）
    if exit_code is not None:
        logsize = int(poll.get("logsize") or 0)
        tail = _collect_tail(target, task, logsize)
        task.log_tail = tail
        task.exit_code = int(exit_code)
        task.finished_at = now
        if int(exit_code) != 0:
            last = _last_line(tail)
            task.status = "failed"
            task.error = f"繁衍任务失败，退出码 {int(exit_code)}" + (f"；日志末尾：{last}" if last else "")
            _write_manifest_safe(target, task, project, cfg)
            return True
        out_count = int(poll.get("outcount") or 0)
        if out_count <= 0:
            task.status = "failed"
            task.error = "繁衍任务完成但输出目录为空"
            _write_manifest_safe(target, task, project, cfg)
            return True
        result_obj = _read_result_json(target, task) if poll.get("result") else None
        summary = _build_summary(result_obj, out_count, task.quarantine_dir)
        task.summary = summary
        task.status = "succeeded"
        task.error = ""
        _register_output(db, task, project)
        _write_manifest_safe(target, task, project, cfg)
        return True

    # 2) 超时：终止远端进程组并标记失败
    if elapsed > float(cfg["timeout_seconds"]):
        try:
            remote_ssh.run(
                target, _kill_script(task, "orbit.timeout"),
                timeout=max(_command_timeout(settings), POLL_TIMEOUT_FLOOR),
            )
        except Exception as exc:  # noqa: BLE001 终止失败也按超时收尾
            log.warning("终止超时繁衍任务 #%s 失败：%s", task.id, exc)
        tail = _collect_tail(target, task, int(poll.get("logsize") or 0))
        task.log_tail = tail
        task.status = "failed"
        task.error = "繁衍任务超时"
        task.finished_at = now
        _write_manifest_safe(target, task, project, cfg)
        return True

    # 3) 进程存活：继续等待
    if poll.get("alive"):
        return changed

    # 4) 无退出码且进程不存在：宽限期后按异常消失失败
    if elapsed <= VANISH_GRACE_SECONDS:
        return changed
    tail = _collect_tail(target, task, int(poll.get("logsize") or 0))
    task.log_tail = tail
    last = _last_line(tail)
    task.status = "failed"
    task.error = "远端繁衍进程已消失（未写入 orbit.exit）" + (f"；日志末尾：{last}" if last else "")
    task.finished_at = now
    _write_manifest_safe(target, task, project, cfg)
    return True


def poll_tasks(db: Session, settings=None) -> bool:
    """扫描 pending/running 任务并推进状态；同时执行到期的隔离样本清理。返回是否有变化。"""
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
    """清理超过保留期的隔离样本目录；仅删除 work_dir 下的 quarantine 目录，0 天表示永久保留。"""
    settings = settings if settings is not None else get_settings()
    now = utcnow()
    tasks = db.scalars(
        select(DataBreedingTask).where(
            DataBreedingTask.status.in_(("succeeded", "failed", "cancelled")),
            DataBreedingTask.quarantine_pruned_at.is_(None),
            DataBreedingTask.quarantine_dir.is_not(None),
            DataBreedingTask.finished_at.is_not(None),
        )
    ).all()
    pruned = 0
    for task in tasks:
        project = db.get(Project, task.project_id)
        cfg = normalize_config(project.breeding_config if project is not None else None)
        days = int(cfg["quarantine_retention_days"])
        if days <= 0:
            continue  # 永久保留
        if task.finished_at is None or (now - task.finished_at) < timedelta(days=days):
            continue
        q = _norm_path(task.quarantine_dir)
        w = _norm_path(task.work_dir)
        if not q or not w or q == w or not q.startswith(w + "/") or posixpath.basename(q) != "quarantine":
            continue  # 安全保护：只清理任务工作目录内的 quarantine 目录
        env = db.get(TrainingEnv, task.env_id) if task.env_id else None
        if env is None:
            continue
        try:
            target = training_env_svc.target_for(env, secret=_secret(settings))
            script = f"if [ -d {shlex.quote(q)} ]; then rm -rf -- {shlex.quote(q)}; fi"
            result = remote_ssh.run(target, script, timeout=_command_timeout(settings))
            if result.exit_code == 0:
                task.quarantine_pruned_at = now
                db.flush()
                pruned += 1
        except Exception as exc:  # noqa: BLE001 清理失败留待下次
            log.warning("清理繁衍任务 #%s 隔离目录失败：%s", task.id, exc)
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
    now = utcnow()
    note = ""
    if task.status == "running" and task.work_dir:
        env = db.get(TrainingEnv, task.env_id) if task.env_id else None
        if env is not None:
            try:
                target = training_env_svc.target_for(env, secret=_secret(settings or get_settings()))
                remote_ssh.run(
                    target, _kill_script(task, "orbit.cancelled"),
                    timeout=max(_command_timeout(settings or get_settings()), POLL_TIMEOUT_FLOOR),
                )
            except Exception as exc:  # noqa: BLE001 远端终止失败仍按用户意图取消
                note = f"取消时远端终止失败：{str(exc).strip()[:200]}"
                log.warning("取消繁衍任务 #%s 时远端终止失败：%s", task.id, exc)
    task.status = "cancelled"
    task.finished_at = now
    task.error = note
    db.add(AuditLog(
        firm_id=project.firm_id,
        user_id=user.id,
        action="project.breeding.cancel",
        detail={"project_id": project.id, "task_id": task.id},
    ))
    db.commit()
    db.refresh(task)
    return task_dto_for(db, task)


# ---------------------------------------------------------------- Agent / 协调者概览
def tool_overview(db: Session, project: Project) -> dict:
    cfg = normalize_config(project.breeding_config)
    tasks = db.scalars(
        select(DataBreedingTask)
        .where(DataBreedingTask.project_id == project.id)
        .order_by(DataBreedingTask.id.desc())
        .limit(10)
    ).all()
    envs = breeding_envs(db, project)
    names = _env_name_map(db, [t.env_id for t in tasks])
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
        "tasks": [
            {
                "id": t.id,
                "name": t.name,
                "status": t.status,
                "source_path": t.source_path,
                "env_id": t.env_id,
                "env_name": names.get(t.env_id, ""),
                "is_registered": bool(t.is_registered),
                "dataset_version": t.dataset_version,
                "summary": t.summary,
                "error": t.error or "",
                "created_at": _iso(t.created_at),
            }
            for t in tasks
        ],
    }
