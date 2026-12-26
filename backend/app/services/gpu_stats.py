"""GPU 实时利用率与 GPU·小时统计。

- ``live_usage``：通过 SSH 在训练环境上执行 ``nvidia-smi --query-gpu=...`` 获取每张 GPU 的
  实时利用率与显存占用（结果按 env_id 缓存 10 秒，避免频繁 SSH）。
- ``gpu_hours_stats``：按实验实际占用 GPU 数与运行时长（与时间窗口重叠部分）统计 GPU·小时，
  可按天 / 项目 / 目标 / 环境分组。
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import Experiment, Goal, Project, TrainingEnv, User
from app.services import remote_ssh, training_env as training_env_svc

log = logging.getLogger("orbit")

GPU_LIVE_COMMAND = (
    "nvidia-smi --query-gpu=index,name,utilization.gpu,memory.used,memory.total "
    "--format=csv,noheader,nounits"
)
LIVE_CACHE_TTL = 10.0
LIVE_TIMEOUT_SECONDS = 8.0
GROUP_BY_CHOICES = ("day", "project", "goal", "env")

_cache_lock = threading.Lock()
_live_cache: dict[int, tuple[float, dict]] = {}


def clear_cache() -> None:
    """清空实时 GPU 利用率缓存（测试或手动刷新时使用）。"""
    with _cache_lock:
        _live_cache.clear()


def _num(value):
    text = str(value or "").strip()
    if not text or text.upper() in ("N/A", "[N/A]", "NA", "[NOT SUPPORTED]", "[N/A]"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_smi_rows(text: str) -> list[dict]:
    """解析 ``nvidia-smi --query-gpu=... --format=csv,noheader,nounits`` 输出。"""
    gpus: list[dict] = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 5:
            continue
        name = ", ".join(parts[1:-3]).strip()
        util = _num(parts[-3])
        mem_used = _num(parts[-2])
        mem_total = _num(parts[-1])
        try:
            index = int(parts[0])
        except ValueError:
            index = len(gpus)
        mem_pct = None
        if mem_used is not None and mem_total:
            mem_pct = round(mem_used / mem_total * 100.0, 1)
        gpus.append({
            "index": index,
            "name": name,
            "utilization_gpu": round(util, 1) if util is not None else None,
            "memory_used_mb": round(mem_used, 1) if mem_used is not None else None,
            "memory_total_mb": round(mem_total, 1) if mem_total is not None else None,
            "memory_used_pct": mem_pct,
        })
    return gpus


def _summarize(gpus: list[dict]) -> dict:
    utils = [g["utilization_gpu"] for g in gpus if g.get("utilization_gpu") is not None]
    mem_used = sum(g.get("memory_used_mb") or 0.0 for g in gpus)
    mem_total = sum(g.get("memory_total_mb") or 0.0 for g in gpus)
    return {
        "count": len(gpus),
        "avg_utilization": round(sum(utils) / len(utils), 1) if utils else None,
        "max_utilization": round(max(utils), 1) if utils else None,
        "memory_used_mb": round(mem_used, 1) if gpus else None,
        "memory_total_mb": round(mem_total, 1) if gpus else None,
        "memory_used_pct": round(mem_used / mem_total * 100.0, 1) if mem_total else None,
    }


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _empty_result(env_id, env_name, *, ok: bool, error: str = "") -> dict:
    return {
        "env_id": env_id,
        "env_name": env_name or "",
        "ok": bool(ok),
        "error": error,
        "checked_at": _now_iso(),
        "gpus": [],
        "summary": _summarize([]),
    }


def _query_live(env, *, secret: str | None, timeout: float) -> dict:
    env_id = getattr(env, "id", None)
    env_name = getattr(env, "name", "") or ""
    try:
        target = training_env_svc.target_for(env, secret=secret)
        res = remote_ssh.run(target, GPU_LIVE_COMMAND, timeout=timeout)
    except remote_ssh.RemoteTimeoutError:
        return _empty_result(env_id, env_name, ok=False, error=f"查询超时（{timeout:.0f}s）")
    except remote_ssh.RemoteError as exc:
        return _empty_result(env_id, env_name, ok=False, error=str(exc)[:300])
    except Exception as exc:  # noqa: BLE001
        log.warning("gpu live query failed (env %s)", env_id, exc_info=True)
        return _empty_result(env_id, env_name, ok=False, error=f"查询失败：{exc}"[:300])
    if res.exit_code != 0:
        detail = (res.stderr or res.stdout or "").strip()[:300]
        return _empty_result(env_id, env_name, ok=False, error=detail or f"nvidia-smi 退出码 {res.exit_code}")
    gpus = parse_smi_rows(res.stdout)
    if not gpus:
        return _empty_result(env_id, env_name, ok=False, error="未检测到 GPU（nvidia-smi 无输出）")
    out = _empty_result(env_id, env_name, ok=True)
    out["gpus"] = gpus
    out["summary"] = _summarize(gpus)
    return out


def live_usage(env, *, secret: str | None = None, use_cache: bool = True,
               timeout: float = LIVE_TIMEOUT_SECONDS) -> dict:
    """查询单个训练环境的实时 GPU 利用率与显存占用（按 env_id 缓存 10 秒）。"""
    env_id = getattr(env, "id", None)
    if use_cache and env_id is not None:
        with _cache_lock:
            hit = _live_cache.get(env_id)
        if hit and time.monotonic() - hit[0] < LIVE_CACHE_TTL:
            return hit[1]
    result = _query_live(env, secret=secret, timeout=timeout)
    if env_id is not None:
        with _cache_lock:
            _live_cache[env_id] = (time.monotonic(), result)
    return result


def live_usage_for_firm(db: Session, *, firm_id: int | None = None, secret: str | None = None) -> list[dict]:
    """并发查询某企业（firm_id 为空表示全部）所有训练环境的实时 GPU 利用率。"""
    stmt = select(TrainingEnv)
    if firm_id is not None:
        stmt = stmt.where(TrainingEnv.owner_id.in_(select(User.id).where(User.firm_id == firm_id)))
    envs = list(db.scalars(stmt).all())
    if not envs:
        return []

    def one(env: TrainingEnv) -> dict:
        out = live_usage(env, secret=secret)
        out["owner_id"] = env.owner_id
        return out

    with ThreadPoolExecutor(max_workers=min(4, len(envs))) as pool:
        results = list(pool.map(one, envs))
    results.sort(key=lambda r: (r.get("env_id") or 0))
    return results


# ---------- GPU·小时统计 ----------

def _naive_utc(value: datetime | None) -> datetime | None:
    """把时间统一成数据库里使用的 naive UTC。"""
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _exp_gpu_count(exp: Experiment) -> int:
    from app.services import sim as sim_svc

    devices = sim_svc.experiment_devices(exp)
    if devices and not any(str(d).upper().startswith("GPU") for d in devices):
        return 0
    return sim_svc.experiment_gpu_count(exp)


def gpu_hours_stats(
    db: Session,
    *,
    firm_id: int | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    group_by: str = "day",
    project_id: int | None = None,
    goal_id: int | None = None,
    env_id: int | None = None,
    user_id: int | None = None,
) -> dict:
    """按实验占用 GPU 数与运行时长统计 GPU·小时。

    只统计 GPU 实验（设备含 GPU 标签）；运行中的实验按当前时间截断；与 since/until 窗口
    相交的部分按重叠时长计入，并按实验开始时间归属到分组（天 / 项目 / 目标 / 环境）。
    """
    group_by = group_by if group_by in GROUP_BY_CHOICES else "day"
    since_n = _naive_utc(since)
    until_n = _naive_utc(until)
    now = utcnow()

    stmt = select(Experiment, Goal.project_id).join(Goal, Goal.id == Experiment.goal_id)
    conds = []
    if firm_id is not None:
        conds.append(Experiment.firm_id == firm_id)
    if project_id is not None:
        conds.append(Goal.project_id == project_id)
    if goal_id is not None:
        conds.append(Experiment.goal_id == goal_id)
    if env_id is not None:
        conds.append(Experiment.env_id == env_id)
    if user_id is not None:
        stmt = stmt.join(Project, Project.id == Goal.project_id)
        conds.append(Project.owner_id == user_id)
    start_expr = func.coalesce(Experiment.remote_started_at, Experiment.created_at)
    end_expr = func.coalesce(Experiment.remote_finished_at, Experiment.finished_at)
    if since_n is not None:
        conds.append(or_(Experiment.state == "running", end_expr >= since_n))
    if until_n is not None:
        conds.append(start_expr <= until_n)
    if conds:
        stmt = stmt.where(*conds)
    rows = db.execute(stmt).all()

    total_hours = 0.0
    total_experiments = 0
    total_gpus = 0
    running_experiments = 0
    running_gpus = 0
    groups: dict[str, dict] = {}
    project_ids: set[int] = set()
    goal_ids: set[int] = set()
    env_ids: set[int] = set()

    for exp, pid in rows:
        gpus = _exp_gpu_count(exp)
        if gpus <= 0:
            continue
        start = _naive_utc(exp.remote_started_at or exp.created_at)
        if start is None:
            continue
        end = _naive_utc(exp.remote_finished_at or exp.finished_at)
        is_running = exp.state == "running" and end is None
        if end is None:
            end = now if is_running else start
        if end < start:
            end = start
        lo = max(start, since_n) if since_n is not None else start
        hi = min(end, until_n) if until_n is not None else min(end, now)
        if hi <= lo:
            continue
        hours = gpus * (hi - lo).total_seconds() / 3600.0
        total_hours += hours
        total_experiments += 1
        total_gpus += gpus
        if is_running:
            running_experiments += 1
            running_gpus += gpus
        if group_by == "day":
            key = lo.strftime("%Y-%m-%d")
        elif group_by == "project":
            key = str(pid) if pid is not None else ""
            if pid is not None:
                project_ids.add(pid)
        elif group_by == "goal":
            key = str(exp.goal_id)
            goal_ids.add(exp.goal_id)
        else:
            key = str(exp.env_id) if exp.env_id is not None else ""
            if exp.env_id is not None:
                env_ids.add(exp.env_id)
        g = groups.setdefault(key, {"bucket": key, "gpu_hours": 0.0, "experiments": 0, "gpus": 0})
        g["gpu_hours"] += hours
        g["experiments"] += 1
        g["gpus"] += gpus

    project_names = (
        dict(db.execute(select(Project.id, Project.name).where(Project.id.in_(project_ids))).all())
        if project_ids else {}
    )
    goal_names = (
        dict(db.execute(select(Goal.id, Goal.name).where(Goal.id.in_(goal_ids))).all())
        if goal_ids else {}
    )
    env_names = (
        dict(db.execute(select(TrainingEnv.id, TrainingEnv.name).where(TrainingEnv.id.in_(env_ids))).all())
        if env_ids else {}
    )

    out_groups: list[dict] = []
    for key, g in groups.items():
        if group_by == "project":
            label = project_names.get(int(key), key) if key else "未绑定项目"
        elif group_by == "goal":
            label = goal_names.get(int(key), key)
        elif group_by == "env":
            label = env_names.get(int(key), key) if key else "本地 / 模拟"
        else:
            label = key
        out_groups.append({
            "bucket": key,
            "label": label,
            "gpu_hours": round(g["gpu_hours"], 3),
            "experiments": g["experiments"],
            "gpus": g["gpus"],
        })
    if group_by == "day":
        out_groups.sort(key=lambda x: x["bucket"])
    else:
        out_groups.sort(key=lambda x: (-x["gpu_hours"], x["label"]))

    return {
        "group_by": group_by,
        "since": since.isoformat() if since else None,
        "until": until.isoformat() if until else None,
        "totals": {
            "gpu_hours": round(total_hours, 3),
            "experiments": total_experiments,
            "gpus": total_gpus,
            "running_experiments": running_experiments,
            "running_gpus": running_gpus,
        },
        "groups": out_groups,
    }
