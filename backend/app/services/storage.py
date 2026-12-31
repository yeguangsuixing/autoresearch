import logging
import os
import shutil
import time
from datetime import timedelta
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.db.base import local_str, utcnow
from app.models import (
    AuditLog,
    Checkpoint,
    Experiment,
    Firm,
    Goal,
    Project,
    StorageAccount,
    StorageSample,
    TrainingEnv,
    User,
    UserNotification,
)
from app.services import user_notifications

log = logging.getLogger("orbit")

# 真实磁盘采集口径：
# - capacity_gb / used_gb / free_gb：WORKSPACE_DIR 所在分区的真实容量与占用（本机磁盘）；
# - firm_used_gb：该企业所有项目工作目录（workspaces/p<项目>）的实际占用；
# - protected_gb：数据库中真实 Checkpoint（env_id 非空）中标记 protected 的体积；
# - reclaimable_gb：企业工作目录里未被保护的过期中间文件（checkpoints/models/runs 或权重后缀，
#   修改时间早于 RETENTION_DAYS 天），手动清理会真实删除这些文件。
RETENTION_DAYS = 7
SCAN_MAX_FILES = 20000
SCAN_BUDGET_SECONDS = 2.0
RECLAIM_DIR_NAMES = {"checkpoints", "models", "runs"}
RECLAIM_SUFFIXES = (".pt", ".pth", ".ckpt", ".bin", ".safetensors", ".h5", ".onnx")

DISK_SOURCE_NOTE = (
    "容量与占用来自 WORKSPACE_DIR 所在磁盘的实时统计；受保护量与可回收量按企业工作目录与 "
    "Checkpoint 记录实算（含 env_id 非空的真实实验）。"
)


ENV_CACHE_SECONDS = 60
ENV_SSH_TIMEOUT = 6.0
_ENV_DISK_CACHE: dict[int, tuple[float, dict]] = {}


def _parse_df(output: str) -> dict:
    """解析 ``df -Pk`` 的末行：1024 块 -> GB。"""
    for line in reversed((output or "").strip().splitlines()):
        parts = line.split()
        if len(parts) >= 4 and parts[1].isdigit() and parts[2].isdigit() and parts[3].isdigit():
            gb = 1024 ** 2  # 1024-blocks -> GB
            return {
                "capacity_gb": round(int(parts[1]) / gb, 1),
                "used_gb": round(int(parts[2]) / gb, 1),
                "free_gb": round(int(parts[3]) / gb, 1),
            }
    return {}


def _parse_du_kb(output: str) -> int | None:
    """解析 ``du -sk`` 输出（KB）。"""
    for line in (output or "").strip().splitlines():
        parts = line.split()
        if parts and parts[0].isdigit():
            return int(parts[0]) * 1024
    return None


def _remote_disk(env: TrainingEnv, settings) -> dict:
    """通过 SSH 采集远端磁盘容量与 remote_root 占用（带 60 秒缓存，失败返回 unreachable）。"""
    now = time.monotonic()
    cached = _ENV_DISK_CACHE.get(env.id)
    if cached and now - cached[0] < ENV_CACHE_SECONDS:
        return dict(cached[1])
    result = {"status": "unreachable", "capacity_gb": None, "used_gb": None, "free_gb": None,
              "orbit_used_gb": None, "error": ""}
    try:
        from app.services import remote_ssh, training_env

        target = training_env.target_for(env, secret=getattr(settings, "fernet_secret", None))
        root = str(env.remote_root or "/tmp/orbit").rstrip("/") or "/"
        quoted = "'" + root.replace("'", "'\\''") + "'"
        res = remote_ssh.run(
            target,
            f"df -Pk {quoted} | tail -n 1; echo __DU__; du -sk {quoted} 2>/dev/null | tail -n 1",
            timeout=ENV_SSH_TIMEOUT,
            max_output=4000,
        )
        if res.exit_code != 0:
            result["error"] = (res.stderr or "").strip()[:200] or f"退出码 {res.exit_code}"
            _ENV_DISK_CACHE[env.id] = (now, dict(result))
            return result
        head, _, tail = (res.stdout or "").partition("__DU__")
        disk = _parse_df(head)
        used_bytes = _parse_du_kb(tail)
        result.update(disk)
        result["status"] = "ok" if disk else "unreachable"
        if used_bytes is not None:
            result["orbit_used_gb"] = round(used_bytes / 1024 ** 3, 3)
    except Exception as exc:  # noqa: BLE001 远端不可达不阻断页面
        result["error"] = str(exc)[:200]
    _ENV_DISK_CACHE[env.id] = (now, dict(result))
    return result


def _protected_for_env(db: Session, firm_id: int, env_id: int | None) -> dict:
    """按运行环境统计受保护 Checkpoint（env_id 为 None 表示本地/模拟）。"""
    # 两步查询：先取本企业受保护 Checkpoint（表很小），再按 id 取实验，避免和大表做大 join
    cps = db.scalars(
        select(Checkpoint).where(Checkpoint.firm_id == firm_id, Checkpoint.protected.is_(True))
    ).all()
    if not cps:
        return {"protected_checkpoints": 0, "protected_gb": 0.0}
    exp_ids = {cp.experiment_id for cp in cps}
    exps = {e.id: e for e in db.scalars(select(Experiment).where(Experiment.id.in_(exp_ids))).all()}
    matched = []
    for cp in cps:
        exp = exps.get(cp.experiment_id)
        if exp is None:
            continue
        if env_id is None:
            if exp.env_id is None:
                matched.append(cp)
        elif exp.env_id == env_id:
            matched.append(cp)
    gb = sum(float(cp.size_mb or 0) for cp in matched) / 1024.0
    return {"protected_checkpoints": len(matched), "protected_gb": round(gb, 3)}


def _firm_envs(db: Session, firm_id: int) -> list[TrainingEnv]:
    return db.scalars(
        select(TrainingEnv).join(User, TrainingEnv.owner_id == User.id).where(User.firm_id == firm_id)
    ).all()


def _workspace_root(settings) -> Path | None:
    raw = str(getattr(settings, "workspace_dir", "") or "./workspaces").strip() or "./workspaces"
    try:
        return Path(os.path.expanduser(raw)).resolve()
    except Exception:  # noqa: BLE001 路径非法时不阻断页面
        return None


def _disk_info(settings) -> dict:
    """WORKSPACE_DIR 所在分区的真实容量（GB）。"""
    root = _workspace_root(settings)
    if root is None:
        return {}
    probe = root if root.exists() else root.parent
    try:
        usage = shutil.disk_usage(str(probe))
    except OSError:
        return {}
    gb = 1024 ** 3
    return {
        "capacity_gb": round(usage.total / gb, 1),
        "used_gb": round(usage.used / gb, 1),
        "free_gb": round(usage.free / gb, 1),
        "disk_path": str(probe),
    }


def _dir_usage(path: Path) -> tuple[int, int]:
    """递归统计目录字节数与文件数（带文件数上限与时间预算，避免大目录拖慢请求）。"""
    total = 0
    files = 0
    started = time.monotonic()
    for current, _dirs, names in os.walk(path):
        if time.monotonic() - started > SCAN_BUDGET_SECONDS or files >= SCAN_MAX_FILES:
            break
        for name in names:
            try:
                stat = os.stat(os.path.join(current, name))
            except OSError:
                continue
            total += stat.st_size
            files += 1
            if files >= SCAN_MAX_FILES:
                break
    return total, files


def _firm_roots(db: Session, firm_id: int, root: Path | None) -> list[Path]:
    if root is None:
        return []
    projects = db.scalars(select(Project).where(Project.firm_id == firm_id)).all()
    return [root / f"p{proj.id}" for proj in projects if (root / f"p{proj.id}").is_dir()]


def _protected_paths(db: Session, firm_id: int) -> list[str]:
    rows = db.execute(
        select(Checkpoint.path)
        .join(Experiment, Checkpoint.experiment_id == Experiment.id)
        .where(Checkpoint.firm_id == firm_id, Checkpoint.protected.is_(True), Experiment.env_id.isnot(None))
    ).all()
    out = []
    for (raw,) in rows:
        text = str(raw or "").strip()
        if not text:
            continue
        try:
            out.append(os.path.normcase(os.path.realpath(text)))
        except OSError:
            out.append(os.path.normcase(text))
    return out


def _reclaimable_files(db: Session, firm_id: int, root: Path | None) -> tuple[int, list[Path]]:
    """列出可回收的过期中间文件：未被保护的权重/checkpoint，且修改时间早于保留期。"""
    if root is None:
        return 0, []
    protected = _protected_paths(db, firm_id)
    cutoff = time.time() - RETENTION_DAYS * 86400
    total = 0
    targets: list[Path] = []
    checked = 0
    started = time.monotonic()
    for base in _firm_roots(db, firm_id, root):
        for current, dirs, names in os.walk(base):
            if time.monotonic() - started > SCAN_BUDGET_SECONDS or checked >= SCAN_MAX_FILES:
                break
            dirs[:] = [d for d in dirs if d not in (".git", "node_modules", ".venv")]
            in_reclaim_dir = bool(RECLAIM_DIR_NAMES & set(Path(current).parts))
            for name in names:
                checked += 1
                path = Path(current) / name
                if not (in_reclaim_dir or name.lower().endswith(RECLAIM_SUFFIXES)):
                    continue
                try:
                    real = os.path.normcase(os.path.realpath(path))
                    stat = path.stat()
                except OSError:
                    continue
                if any(real == prot or real.startswith(prot + os.sep) for prot in protected):
                    continue
                if stat.st_mtime > cutoff:
                    continue
                targets.append(path)
                total += stat.st_size
    return total, targets


_FIRM_SCAN_CACHE: dict[int, tuple[float, dict]] = {}
FIRM_SCAN_SECONDS = 60


def _firm_scan(db: Session, firm_id: int, root: Path | None) -> dict:
    """企业工作目录扫描结果（占用/可回收），60 秒缓存，避免每次打开存储页都扫全盘。"""
    now = time.monotonic()
    cached = _FIRM_SCAN_CACHE.get(firm_id)
    if cached and now - cached[0] < FIRM_SCAN_SECONDS:
        return dict(cached[1])
    firm_bytes, firm_files = _firm_footprint(db, firm_id, root)
    reclaim_bytes, targets = _reclaimable_files(db, firm_id, root)
    result = {
        "firm_bytes": firm_bytes,
        "firm_files": firm_files,
        "reclaim_bytes": reclaim_bytes,
        "reclaim_files": len(targets),
        "targets": targets,
    }
    _FIRM_SCAN_CACHE[firm_id] = (now, dict(result))
    return result


def invalidate_firm_cache(firm_id: int | None = None) -> None:
    """清理后让缓存立即失效（供测试与手动清理调用）。"""
    if firm_id is None:
        _FIRM_SCAN_CACHE.clear()
    else:
        _FIRM_SCAN_CACHE.pop(firm_id, None)


def _firm_footprint(db: Session, firm_id: int, root: Path | None) -> tuple[int, int]:
    total = 0
    files = 0
    for base in _firm_roots(db, firm_id, root):
        size, count = _dir_usage(base)
        total += size
        files += count
    return total, files


def _account(db: Session, firm_id: int) -> StorageAccount:
    acc = db.get(StorageAccount, firm_id)
    if acc is None:
        acc = StorageAccount(firm_id=firm_id, used_gb=0.0, auto=False, locked=False, events=[])
        db.add(acc)
        db.flush()
    return acc


def _now() -> str:
    return time.strftime("%H:%M:%S")


def _append(acc: StorageAccount, text: str) -> None:
    events = list(acc.events or [])
    events.insert(0, f"{_now()} {text}")
    acc.events = events[:100]


def _real_protection(db: Session, firm_id: int) -> dict:
    """统计企业真实 Checkpoint 保护量：仅统计 env_id 非空的实验，排除模拟实验。"""
    goals = db.scalars(select(Goal).where(Goal.firm_id == firm_id)).all()
    protection = []
    total_ck = 0
    total_gb = 0.0
    total_sources = 0
    total_reuse = 0
    for g in goals:
        ck_rows = db.execute(
            select(Checkpoint, Experiment)
            .join(Experiment, Checkpoint.experiment_id == Experiment.id)
            .where(
                Experiment.goal_id == g.id,
                Experiment.env_id.isnot(None),
                Checkpoint.protected.is_(True),
            )
        ).all()
        real_warm = db.scalars(
            select(Experiment).where(
                Experiment.goal_id == g.id,
                Experiment.env_id.isnot(None),
                Experiment.warm.is_(True),
            )
        ).all()
        if not ck_rows and not real_warm:
            continue
        ck_count = len(ck_rows)
        ck_gb = sum(float(cp.size_mb or 0) for cp, _exp in ck_rows) / 1024.0
        sources = len({exp.id for _cp, exp in ck_rows})
        total_ck += ck_count
        total_gb += ck_gb
        total_sources += sources
        total_reuse += len(real_warm)
        protection.append({
            "goal_id": g.id, "goal_name": g.name,
            "project_name": g.project.name if g.project else "",
            "protected_sources": sources, "reuse_count": len(real_warm),
            "protected_checkpoints": ck_count, "protected_gb": round(ck_gb, 3),
        })
    return {
        "protected_checkpoints": total_ck,
        "protected_gb": round(total_gb, 3),
        "protected_sources": total_sources,
        "reuse_count": total_reuse,
        "protection": protection,
    }


def _sample_rows(db: Session, firm_id: int, settings) -> list[dict]:
    """采集一次该企业全部运行环境的存储数据（本地 + 各 SSH 训练机）。"""
    root = _workspace_root(settings)
    disk = _disk_info(settings)
    scan = _firm_scan(db, firm_id, root)
    rows: list[dict] = [{
        "env_id": 0,
        "capacity_gb": disk.get("capacity_gb"),
        "used_gb": disk.get("used_gb"),
        "free_gb": disk.get("free_gb"),
        "orbit_used_gb": round(scan["firm_bytes"] / 1024 ** 3, 3),
        "protected_gb": 0.0,
        "reclaimable_gb": round(scan["reclaim_bytes"] / 1024 ** 3, 3),
    }]
    for env in _firm_envs(db, firm_id):
        remote = _remote_disk(env, settings)
        prot = _protected_for_env(db, firm_id, env.id)
        rows.append({
            "env_id": env.id,
            "capacity_gb": remote["capacity_gb"],
            "used_gb": remote["used_gb"],
            "free_gb": remote["free_gb"],
            "orbit_used_gb": remote["orbit_used_gb"],
            "protected_gb": prot["protected_gb"],
            "reclaimable_gb": None,
        })
    return rows


def collect_samples(db: Session, settings=None) -> int:
    """为所有企业落一条采样（后台任务每 storage_sample_seconds 调用一次）。

    先完成只读采集并显式结束只读事务，再用纯写事务落库：避免「先读后写」在 SQLite 上
    与对话事件的高频写入互相等待（写锁升级死锁）。
    """
    firms = db.scalars(select(Firm)).all()
    firm_ids = [f.id for f in firms]
    rows_by_firm: list[tuple[int, list[dict]]] = []
    for firm_id in firm_ids:
        rows_by_firm.append((firm_id, _sample_rows(db, firm_id, settings)))
    # 结束只读事务：后续 INSERT 作为写事务的第一条语句，直接获取写锁
    db.rollback()
    created = 0
    now = utcnow()
    for firm_id, rows in rows_by_firm:
        for row in rows:
            db.add(StorageSample(firm_id=firm_id, sampled_at=now, **row))
            created += 1
    db.commit()
    return created


def prune_samples(db: Session, settings=None) -> int:
    days = int(getattr(settings, "storage_sample_days", 30) or 30)
    cutoff = utcnow() - timedelta(days=days)
    # 直接用 DELETE 作为事务的第一条语句（写优先），避免先 SELECT 再逐行删除的写锁升级
    result = db.execute(delete(StorageSample).where(StorageSample.sampled_at < cutoff))
    db.commit()
    return int(result.rowcount or 0)


# ---------- 磁盘水位告警 ----------
# 采样时判定：本机工作区磁盘或任一远端训练环境的 remote_root 所在磁盘已用 ≥85%（或剩余 ≤15%）
# 发 disk_low；回落到 ≤70% 已用发 disk_recovered。按环境维度去重（dedupe_key=disk_low:{env_id|local}），
# 冷却一天；只发通知、不改业务状态，异常只记日志，绝不影响采样。
DISK_LOW_PERCENT = 85.0
DISK_RECOVER_PERCENT = 70.0
DISK_ALERT_COOLDOWN_SECONDS = 86400
DISK_RECOVER_LOOKBACK_DAYS = 7
# 进程内最近一次水位状态（low / ok）：重启后仍以库里的 disk_low 通知为准
_DISK_ALERT_STATE: dict[str, str] = {}


def _disk_percent(part, total) -> float | None:
    """部分量占总量百分比；数据缺失或总量为 0 时返回 None。"""
    try:
        total = float(total or 0)
        part = float(part or 0)
    except (TypeError, ValueError):
        return None
    if total <= 0:
        return None
    return round(max(0.0, min(100.0, part / total * 100.0)), 1)


def _gb_text(value) -> str:
    try:
        return f"{float(value):.1f} GB"
    except (TypeError, ValueError):
        return "-"


def _pct_text(value) -> str:
    return f"{int(round(float(value)))}%"


def _project_uses_env(project: Project, env_id: int) -> bool:
    if project.env_id == env_id or project.test_env_id == env_id:
        return True
    breed = project.breed_env_ids if isinstance(project.breed_env_ids, list) else []
    for item in breed:
        try:
            if int(item) == env_id:
                return True
        except (TypeError, ValueError):
            continue
    return False


def _firm_admin_ids(db: Session, firm_id: int) -> list[int]:
    rows = db.scalars(
        select(User.id).where(User.firm_id == firm_id, User.role == "firm_admin", User.is_active.is_(True))
    ).all()
    return [int(uid) for uid in rows]


def _local_alert_targets(db: Session) -> list[tuple[int, int]]:
    """本机磁盘告警对象：企业管理员 + 所有项目属主（本机工作区由所有企业共享）。"""
    pairs: set[tuple[int, int]] = set()
    for uid, firm_id in db.execute(
        select(User.id, User.firm_id).where(User.role == "firm_admin", User.is_active.is_(True))
    ).all():
        if firm_id:
            pairs.add((int(firm_id), int(uid)))
    for owner_id, firm_id in db.execute(select(Project.owner_id, Project.firm_id).distinct()).all():
        if owner_id and firm_id:
            pairs.add((int(firm_id), int(owner_id)))
    return sorted(pairs)


def _env_alert_targets(db: Session, env: TrainingEnv) -> list[tuple[int, int]]:
    """训练环境告警对象：绑定该环境的项目属主 + 相关企业的管理员。"""
    pairs: set[tuple[int, int]] = set()
    firms: set[int] = set()
    for project in db.scalars(select(Project)).all():
        if not _project_uses_env(project, env.id):
            continue
        firms.add(int(project.firm_id))
        if project.owner_id:
            pairs.add((int(project.firm_id), int(project.owner_id)))
    owner = db.get(User, env.owner_id) if env.owner_id else None
    if owner is not None and owner.firm_id:
        firms.add(int(owner.firm_id))
    for firm_id in firms:
        for uid in _firm_admin_ids(db, firm_id):
            pairs.add((firm_id, uid))
    if not pairs and owner is not None and owner.firm_id:
        pairs.add((int(owner.firm_id), int(owner.id)))
    return sorted(pairs)


def _disk_low_title(name: str, free_percent: float) -> str:
    return f"{name}磁盘余量不足（剩余 {_pct_text(free_percent)}）"


def _disk_recovered_title(name: str, used_percent: float) -> str:
    return f"{name}磁盘余量已恢复（已用 {_pct_text(used_percent)}）"


def _disk_body(name: str, root: str, info: dict, used_percent: float, free_percent: float) -> str:
    return "\n".join([
        f"环境：{name}",
        f"路径：{root or '-'}",
        f"已用 {_gb_text(info.get('used_gb'))} / 共 {_gb_text(info.get('capacity_gb'))}"
        f"（{_pct_text(used_percent)}），剩余 {_pct_text(free_percent)}",
        "建议：清理过期的 checkpoints / models 与实验工作目录，或把数据迁移到更大的磁盘。",
    ])


def _disk_recovered_body(name: str, root: str, info: dict, used_percent: float) -> str:
    return "\n".join([
        f"环境：{name}",
        f"路径：{root or '-'}",
        f"当前已用 {_gb_text(info.get('used_gb'))} / 共 {_gb_text(info.get('capacity_gb'))}"
        f"（{_pct_text(used_percent)}），已低于 {_pct_text(DISK_RECOVER_PERCENT)} 告警线。",
    ])


def _recent_disk_low(db: Session, dedupe_key: str) -> bool:
    """该环境最近是否发过未忽略的 disk_low（重启后也能据此补发恢复通知）。"""
    since = utcnow() - timedelta(days=DISK_RECOVER_LOOKBACK_DAYS)
    found = db.scalar(
        select(UserNotification.id)
        .where(
            UserNotification.kind == "disk_low",
            UserNotification.dedupe_key == dedupe_key,
            UserNotification.state != "dismissed",
            UserNotification.created_at >= since,
        )
        .limit(1)
    )
    return found is not None


def _emit_disk_notice(
    db: Session,
    *,
    kind: str,
    dedupe_key: str,
    severity: str,
    title: str,
    body: str,
    recipients: list[tuple[int, int]],
) -> int:
    """给一批收件人写同一类磁盘通知；单条失败只记日志，返回实际写入条数。"""
    sent = 0
    for firm_id, user_id in recipients:
        try:
            nid = user_notifications.emit(
                db,
                firm_id=firm_id,
                user_id=user_id,
                kind=kind,
                title=title,
                body=body,
                severity=severity,
                target_type="system",
                link_path="/storage",
                dedupe_key=dedupe_key,
                cooldown_seconds=DISK_ALERT_COOLDOWN_SECONDS,
            )
        except Exception:  # noqa: BLE001 单条通知失败不影响其余收件人与采样
            log.exception("emit %s notification failed (firm=%s user=%s)", kind, firm_id, user_id)
            continue
        if nid:
            sent += 1
    if sent:
        try:
            db.commit()
        except Exception:  # noqa: BLE001 提交失败只回滚本批通知，不影响采样结果
            log.exception("commit %s notifications failed", kind)
            db.rollback()
            return 0
    return sent


def check_disk_alerts(db: Session, settings=None) -> dict:
    """采样后判定磁盘水位并发通知（由 storage sampler 调用），返回本次判定摘要。

    远端磁盘复用 ``_remote_disk`` 的 60 秒缓存，不额外 SSH；只在采样循环里执行，不加快采集频率。
    任何异常都只记日志，绝不阻断采样。
    """
    summary = {"checked": 0, "low": [], "recovered": [], "notified": 0}
    # SQLite：先用一条无副作用的写语句开启事务，避免「先读环境列表、后写通知」的写锁升级
    try:
        if db.get_bind().dialect.name == "sqlite":
            db.execute(text("UPDATE user_notifications SET id = id WHERE id = -1"))
    except Exception:  # noqa: BLE001 开写事务失败时继续，后续写入会走既有异常处理
        log.debug("disk alert write guard failed", exc_info=True)
    targets: list[tuple[str, TrainingEnv | None, dict, str, str]] = []
    try:
        info = _disk_info(settings)
        root = _workspace_root(settings)
        targets.append(("local", None, info, "本机工作区", str(root or info.get("disk_path") or "")))
    except Exception:  # noqa: BLE001 本机磁盘探测失败只跳过本机
        log.exception("local disk probe for alerts failed")
    try:
        envs = db.scalars(select(TrainingEnv)).all()
    except Exception:  # noqa: BLE001 环境列表读取失败不阻断本机告警
        log.exception("list training environments for disk alerts failed")
        envs = []
    for env in envs:
        try:
            targets.append((
                str(env.id),
                env,
                _remote_disk(env, settings),
                env.name or f"训练环境 #{env.id}",
                str(env.remote_root or ""),
            ))
        except Exception:  # noqa: BLE001 单个远端不可达只跳过该环境
            log.exception("remote disk probe for alerts failed (env=%s)", env.id)
    for key, env, info, name, root in targets:
        try:
            summary["checked"] += 1
            used_percent = _disk_percent(info.get("used_gb"), info.get("capacity_gb"))
            if used_percent is None:
                continue
            free_percent = _disk_percent(info.get("free_gb"), info.get("capacity_gb"))
            if free_percent is None:
                free_percent = round(100.0 - used_percent, 1)
            low_key = f"disk_low:{key}"
            if used_percent >= DISK_LOW_PERCENT or free_percent <= 100.0 - DISK_LOW_PERCENT:
                summary["low"].append({"key": key, "name": name, "used_percent": used_percent})
                _DISK_ALERT_STATE[key] = "low"
                recipients = _local_alert_targets(db) if env is None else _env_alert_targets(db, env)
                summary["notified"] += _emit_disk_notice(
                    db,
                    kind="disk_low",
                    dedupe_key=low_key,
                    severity="warning",
                    title=_disk_low_title(name, free_percent),
                    body=_disk_body(name, root, info, used_percent, free_percent),
                    recipients=recipients,
                )
            elif used_percent <= DISK_RECOVER_PERCENT:
                if _DISK_ALERT_STATE.get(key) != "low" and not _recent_disk_low(db, low_key):
                    continue
                summary["recovered"].append({"key": key, "name": name, "used_percent": used_percent})
                _DISK_ALERT_STATE[key] = "ok"
                recipients = _local_alert_targets(db) if env is None else _env_alert_targets(db, env)
                summary["notified"] += _emit_disk_notice(
                    db,
                    kind="disk_recovered",
                    dedupe_key=f"disk_recovered:{key}",
                    severity="info",
                    title=_disk_recovered_title(name, used_percent),
                    body=_disk_recovered_body(name, root, info, used_percent),
                    recipients=recipients,
                )
        except Exception:  # noqa: BLE001 单个环境判定失败不影响其余环境与采样
            log.exception("disk alert check failed (key=%s)", key)
    return summary


def storage_history(db: Session, user: User, env_id: int = 0, hours: int = 24) -> dict:
    """返回指定运行环境最近 N 小时的采样点（按时间升序）。"""
    if user.firm_id is None:
        raise HTTPException(status_code=403, detail="平台管理员无企业存储")
    hours = max(1, min(int(hours or 24), 24 * 30))
    since = utcnow() - timedelta(hours=hours)
    rows = db.scalars(
        select(StorageSample)
        .where(
            StorageSample.firm_id == user.firm_id,
            StorageSample.env_id == int(env_id),
            StorageSample.sampled_at >= since,
        )
        .order_by(StorageSample.sampled_at)
    ).all()
    return {
        "env_id": int(env_id),
        "hours": hours,
        "points": [{
            "at": row.sampled_at.isoformat() if row.sampled_at else "",
            "capacity_gb": row.capacity_gb,
            "used_gb": row.used_gb,
            "free_gb": row.free_gb,
            "orbit_used_gb": row.orbit_used_gb,
            "protected_gb": row.protected_gb,
            "reclaimable_gb": row.reclaimable_gb,
        } for row in rows],
    }


def storage_view(db: Session, user: User, settings=None) -> dict:
    if user.firm_id is None:
        raise HTTPException(status_code=403, detail="平台管理员无企业存储")
    acc = _account(db, user.firm_id)
    stats = _real_protection(db, user.firm_id)
    root = _workspace_root(settings)
    disk = _disk_info(settings)
    scan = _firm_scan(db, user.firm_id, root)
    firm_bytes, firm_files = scan["firm_bytes"], scan["firm_files"]
    reclaim_bytes, targets = scan["reclaim_bytes"], scan["targets"]
    actions = ["toggle_lock", "toggle_auto"]
    if reclaim_bytes > 0:
        actions.append("cleanup")

    # 按运行环境分别统计：本地（模拟）算一个，每台 SSH 训练机各算一个
    # 本地（模拟）环境的 Checkpoint 属于模拟产物，按既定口径不计入受保护量
    local_prot = {"protected_gb": 0.0, "protected_checkpoints": 0}
    environments: list[dict] = [{
        "id": 0,
        "kind": "local",
        "name": "本地（模拟）",
        "host": "本机",
        "root": str(root) if root else "",
        "status": "ok" if disk else "unknown",
        "capacity_gb": disk.get("capacity_gb"),
        "used_gb": disk.get("used_gb"),
        "free_gb": disk.get("free_gb"),
        "orbit_used_gb": round(firm_bytes / 1024 ** 3, 3),
        "protected_gb": local_prot["protected_gb"],
        "protected_checkpoints": local_prot["protected_checkpoints"],
        "reclaimable_gb": round(reclaim_bytes / 1024 ** 3, 3),
        "reclaimable_files": len(targets),
        "note": "",
    }]
    for env in _firm_envs(db, user.firm_id):
        remote = _remote_disk(env, settings)
        prot = _protected_for_env(db, user.firm_id, env.id)
        environments.append({
            "id": env.id,
            "kind": "remote",
            "name": env.name,
            "host": f"{env.username}@{env.host}:{env.port}",
            "root": env.remote_root or "",
            "status": remote["status"],
            "capacity_gb": remote["capacity_gb"],
            "used_gb": remote["used_gb"],
            "free_gb": remote["free_gb"],
            "orbit_used_gb": remote["orbit_used_gb"],
            "protected_gb": prot["protected_gb"],
            "protected_checkpoints": prot["protected_checkpoints"],
            "reclaimable_gb": None,
            "reclaimable_files": None,
            "note": "" if remote["status"] == "ok" else (remote["error"] or "远端不可达"),
        })

    def _sum(key: str) -> float | None:
        vals = [e[key] for e in environments if isinstance(e.get(key), (int, float))]
        return round(sum(vals), 1) if vals else None

    return {
        "firm_id": user.firm_id,
        "environments": environments,
        "capacity_gb": _sum("capacity_gb"),
        "used_gb": _sum("used_gb"),
        "free_gb": _sum("free_gb"),
        "disk_path": disk.get("disk_path", ""),
        "firm_used_gb": round(firm_bytes / 1024 ** 3, 3),
        "firm_used_bytes": firm_bytes,
        "firm_used_files": firm_files,
        "reclaimable_gb": round(reclaim_bytes / 1024 ** 3, 3),
        "reclaimable_bytes": reclaim_bytes,
        "reclaimable_files": len(targets),
        "retention_days": RETENTION_DAYS,
        "protected_gb": stats["protected_gb"],
        "auto": bool(acc.auto), "locked": bool(acc.locked), "events": list(acc.events or []),
        "can_manage": user.role == "firm_admin",
        "protected_checkpoints": stats["protected_checkpoints"],
        "protected_sources": stats["protected_sources"],
        "reuse_count": stats["reuse_count"],
        "protection": stats["protection"],
        "policy": {
            "trigger_percent": 85, "target_percent": 70,
            "capacity_gb": disk.get("capacity_gb"),
        },
        "available_actions": actions,
        "simulated": False,
        "note": DISK_SOURCE_NOTE,
    }


def _delete_file(path: Path, root: Path) -> bool:
    """删除单个可回收文件，严格限制在工作目录内。"""
    try:
        real = Path(os.path.realpath(path))
        if root not in real.parents and real != root:
            return False
        real.unlink()
        return True
    except OSError:
        return False


def _prune_empty_dirs(base: Path, root: Path) -> None:
    for current, _dirs, _names in os.walk(base, topdown=False):
        path = Path(current)
        if path == base or root not in path.parents:
            continue
        try:
            if not any(path.iterdir()):
                path.rmdir()
        except OSError:
            continue


def perform_action(db: Session, user: User, action: str, settings=None) -> dict:
    from app.services import ops as ops_svc

    if user.firm_id is None or user.role != "firm_admin":
        raise HTTPException(status_code=403, detail="需要企业管理员权限")

    def _fail(summary: str, status_code: int, detail: str):
        ops_svc.record_event_detached(
            db, category="system", action=f"storage.{action}", status="error", actor="user",
            firm_id=user.firm_id, summary=summary, detail={"action": action, "error": detail},
        )
        raise HTTPException(status_code=status_code, detail=detail)

    acc = _account(db, user.firm_id)
    result_summary = ""
    if action == "toggle_lock":
        acc.locked = not acc.locked
        text = "已锁定中间文件" if acc.locked else "已解除中间文件锁定"
        _append(acc, text)
        result_summary = f"存储操作：{text}"
    elif action == "toggle_auto":
        acc.auto = not acc.auto
        text = "启用自动清理" if acc.auto else "关闭自动清理"
        _append(acc, text)
        result_summary = f"存储操作：{text}"
    elif action == "cleanup":
        if acc.locked:
            _fail("存储清理失败：中间文件已锁定", 409, "中间文件已锁定，请先解除锁定")
        root = _workspace_root(settings)
        size, targets = _reclaimable_files(db, user.firm_id, root)
        if not targets:
            _fail("存储清理失败：没有可回收的过期中间文件", 409, "没有可回收的过期中间文件")
        removed = 0
        for path in targets:
            if _delete_file(path, root):
                removed += 1
        for base in _firm_roots(db, user.firm_id, root):
            _prune_empty_dirs(base, root)
        gb = round(size / 1024 ** 3, 3)
        invalidate_firm_cache(user.firm_id)
        _append(acc, f"手动清理完成：删除 {removed} 个过期中间文件，释放约 {gb} GB")
        result_summary = f"存储清理完成：删除 {removed} 个过期中间文件，释放约 {gb} GB"
        db.add(AuditLog(
            firm_id=user.firm_id, user_id=user.id, action="storage.cleanup",
            detail={"files": removed, "gb": gb},
        ))
    elif action == "grow":
        _fail(
            "存储扩容失败：本机磁盘不支持在线扩容",
            409,
            "本机磁盘不支持在线扩容：请扩容宿主机磁盘，或迁移 WORKSPACE_DIR 到更大的分区",
        )
    else:
        _fail("存储操作失败：未知存储操作", 422, "未知存储操作")
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action=f"storage.{action}", detail={"auto": acc.auto, "locked": acc.locked}))
    ops_svc.record_event(
        db, category="system", action=f"storage.{action}", status="ok", actor="user",
        firm_id=user.firm_id, summary=result_summary,
        detail={"action": action, "auto": acc.auto, "locked": acc.locked},
    )
    db.commit()
    db.refresh(acc)
    return storage_view(db, user, settings)


def list_firms(db: Session, user: User, settings=None) -> list[dict]:
    if user.role != "platform_admin":
        raise HTTPException(status_code=403, detail="需要平台管理员权限")
    firms = db.scalars(select(Firm).order_by(Firm.id)).all()
    out = []
    for f in firms:
        users = db.scalars(select(User).where(User.firm_id == f.id)).all()
        projects = db.scalars(select(Project).where(Project.firm_id == f.id)).all()
        acc = _account(db, f.id)
        stats = _real_protection(db, f.id)
        root = _workspace_root(settings)
        disk = _disk_info(settings)
        firm_bytes, _files = _firm_footprint(db, f.id, root)
        admin = next((u for u in users if u.role == "firm_admin"), None)
        out.append({
            "id": f.id, "name": f.name, "member_count": len(users), "project_count": len(projects),
            "admin_name": admin.name if admin else "", "admin_email": admin.email if admin else "",
            "used_gb": round(firm_bytes / 1024 ** 3, 3),
            "capacity_gb": disk.get("capacity_gb"),
            "protected_gb": stats["protected_gb"], "protected_checkpoints": stats["protected_checkpoints"],
            "auto": acc.auto, "locked": acc.locked,
            "simulated": False, "note": DISK_SOURCE_NOTE,
        })
    return out


def create_firm(db: Session, user: User, payload: dict) -> dict:
    if user.role != "platform_admin":
        raise HTTPException(status_code=403, detail="需要平台管理员权限")
    name = str(payload.get("name", "")).strip()
    admin_name = str(payload.get("admin_name", "")).strip()
    admin_email = str(payload.get("admin_email", "")).strip().lower()
    password = str(payload.get("password", "orbit123"))
    if not name or not admin_name or not admin_email:
        raise HTTPException(status_code=422, detail="企业名称、管理员姓名和邮箱不能为空")
    if db.scalar(select(User).where(User.email == admin_email)):
        raise HTTPException(status_code=409, detail="管理员邮箱已存在")
    from app.core.security import hash_password

    firm = Firm(name=name)
    db.add(firm)
    db.flush()
    admin = User(firm_id=firm.id, name=admin_name, email=admin_email, password_hash=hash_password(password), role="firm_admin")
    db.add(admin)
    db.add(StorageAccount(firm_id=firm.id, used_gb=0.0, auto=False, locked=False, events=[]))
    db.add(AuditLog(firm_id=None, user_id=user.id, action="firm.create", detail={"firm_id": firm.id, "name": name}))
    db.commit()
    return {"id": firm.id, "name": firm.name, "admin_name": admin.name, "admin_email": admin.email}


def list_users(db: Session, user: User) -> list[dict]:
    if user.role == "platform_admin":
        users = db.scalars(select(User).order_by(User.id)).all()
    elif user.role == "firm_admin":
        users = db.scalars(select(User).where(User.firm_id == user.firm_id).order_by(User.id)).all()
    else:
        raise HTTPException(status_code=403, detail="需要管理员权限")
    firms = {f.id: f.name for f in db.scalars(select(Firm)).all()}
    now = utcnow()
    return [{
        "id": u.id, "name": u.name, "email": u.email, "role": u.role,
        "firm_id": u.firm_id, "firm_name": firms.get(u.firm_id, "平台"),
        "is_active": u.is_active, "is_admin": u.role in ("firm_admin", "platform_admin"),
        "must_change_password": bool(getattr(u, "must_change_password", False)),
        "locked": bool(getattr(u, "locked_until", None) and u.locked_until > now),
        "locked_until": local_str(u.locked_until) if getattr(u, "locked_until", None) and u.locked_until > now else None,
        "failed_login_count": int(getattr(u, "failed_login_count", 0) or 0),
        "last_login_at": local_str(u.last_login_at) if getattr(u, "last_login_at", None) else None,
    } for u in users]


def _password_error(password: str) -> str:
    from app.services.login_security import password_policy_error

    return password_policy_error(password)


def change_own_password(db: Session, user: User, old_password: str, new_password: str) -> None:
    """登录用户修改自己的密码：必须验证原密码。"""
    from app.core.security import hash_password, verify_password

    if not verify_password(str(old_password or ""), user.password_hash):
        raise HTTPException(status_code=422, detail="原密码不正确")
    err = _password_error(str(new_password or ""))
    if err:
        raise HTTPException(status_code=422, detail=err)
    if verify_password(str(new_password), user.password_hash):
        raise HTTPException(status_code=422, detail="新密码不能与原密码相同")
    user.password_hash = hash_password(str(new_password))
    # 递增令牌版本：修改密码后其他设备/旧令牌立即失效（当前设备由修改接口返回新令牌）
    user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
    # 改密完成即解除「首次登录强制改密」标记
    user.must_change_password = False
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="user.change_password",
                    detail={"user_id": user.id}))
    db.commit()


def _get_manageable_user(db: Session, actor: User, target_id: int) -> User:
    target = db.get(User, int(target_id))
    if target is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if actor.role == "platform_admin":
        return target
    if actor.role == "firm_admin":
        if target.firm_id != actor.firm_id:
            raise HTTPException(status_code=403, detail="只能管理本企业成员")
        if target.role != "member":
            raise HTTPException(status_code=403, detail="企业管理员只能管理成员账号")
        return target
    raise HTTPException(status_code=403, detail="需要管理员权限")


def _active_platform_admins(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.role == "platform_admin", User.is_active.is_(True))).all())


def reset_user_password(db: Session, actor: User, target_id: int, password: str | None = None) -> dict:
    """管理员重置成员密码；不传新密码时生成一次性临时密码并返回。重置后要求首次登录改密。"""
    from app.core.security import hash_password

    if actor.role not in ("platform_admin", "firm_admin"):
        raise HTTPException(status_code=403, detail="需要管理员权限")
    if int(target_id) == actor.id:
        raise HTTPException(status_code=422, detail="请使用「修改密码」修改自己的密码")
    target = _get_manageable_user(db, actor, target_id)
    generated = not (password or "").strip()
    from app.services.login_security import generate_temp_password

    new_password = (password or "").strip() or generate_temp_password()
    err = _password_error(new_password)
    if err:
        raise HTTPException(status_code=422, detail=err)
    target.password_hash = hash_password(new_password)
    # 管理员重置密码后旧令牌立即失效
    target.token_version = int(getattr(target, "token_version", 0) or 0) + 1
    # 管理员重置的密码（含自动生成）视为临时凭据：用户下次登录必须先改密
    target.must_change_password = True
    # 重置同时清除登录失败锁定，避免管理员无法为被锁定的账号解锁
    target.failed_login_count = 0
    target.locked_until = None
    db.add(AuditLog(
        firm_id=target.firm_id, user_id=actor.id, action="user.reset_password",
        detail={"user_id": target.id, "generated": generated},
    ))
    db.commit()
    return {"user_id": target.id, "password": new_password, "generated": generated}


def admin_update_user(db: Session, actor: User, target_id: int, payload: dict) -> dict:
    """管理员调整成员姓名 / 角色 / 启用状态。"""
    if actor.role not in ("platform_admin", "firm_admin"):
        raise HTTPException(status_code=403, detail="需要管理员权限")
    if int(target_id) == actor.id and (payload.get("role") is not None or payload.get("is_active") is not None):
        raise HTTPException(status_code=422, detail="不能修改自己的角色或启用状态")
    target = _get_manageable_user(db, actor, target_id)
    role = payload.get("role")
    if role is not None:
        if actor.role != "platform_admin":
            raise HTTPException(status_code=403, detail="只有平台管理员可以调整角色")
        if role not in ("member", "firm_admin"):
            raise HTTPException(status_code=422, detail="角色不合法")
        if target.role == "platform_admin":
            raise HTTPException(status_code=422, detail="平台管理员角色不可在此调整")
        target.role = role
    is_active = payload.get("is_active")
    if is_active is not None:
        if target.role == "platform_admin" and not is_active:
            others = [u for u in _active_platform_admins(db) if u.id != target.id]
            if not others:
                raise HTTPException(status_code=422, detail="至少保留一个启用的平台管理员")
        if not is_active and target.is_active:
            # 停用账号时递增令牌版本，防止重新启用后旧令牌复活
            target.token_version = int(getattr(target, "token_version", 0) or 0) + 1
        target.is_active = bool(is_active)
    name = payload.get("name")
    if name is not None:
        name = str(name).strip()
        if not name:
            raise HTTPException(status_code=422, detail="姓名不能为空")
        target.name = name
    db.add(AuditLog(
        firm_id=target.firm_id, user_id=actor.id, action="user.update",
        detail={k: payload[k] for k in ("role", "is_active", "name") if k in payload},
    ))
    db.commit()
    return {"id": target.id, "name": target.name, "email": target.email, "role": target.role,
            "firm_id": target.firm_id, "is_active": target.is_active}


def create_user(db: Session, user: User, payload: dict) -> dict:
    if user.role not in ("platform_admin", "firm_admin"):
        raise HTTPException(status_code=403, detail="需要管理员权限")
    name = str(payload.get("name", "")).strip()
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", "orbit123"))
    if not name or not email:
        raise HTTPException(status_code=422, detail="姓名和邮箱不能为空")
    if "@" not in email:
        raise HTTPException(status_code=422, detail="邮箱格式错误")
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=409, detail="邮箱已存在")
    if user.role == "platform_admin":
        firm_id = payload.get("firm_id")
        if firm_id is None:
            raise HTTPException(status_code=422, detail="请选择所属企业")
        if not db.get(Firm, int(firm_id)):
            raise HTTPException(status_code=404, detail="企业不存在")
        role = payload.get("role", "member")
        if role not in ("member", "firm_admin"):
            raise HTTPException(status_code=422, detail="角色不合法")
    else:
        firm_id = user.firm_id
        role = "member"
    from app.core.security import hash_password

    err = _password_error(password)
    if err:
        raise HTTPException(status_code=422, detail=err)
    new_user = User(firm_id=int(firm_id), name=name, email=email, password_hash=hash_password(password), role=role,
                    # 管理员代设密码（含默认 orbit123）：首次登录强制改密
                    must_change_password=True)
    db.add(new_user)
    db.flush()
    db.add(AuditLog(firm_id=int(firm_id), user_id=user.id, action="user.create", detail={"user_id": new_user.id, "role": role}))
    db.commit()
    return {"id": new_user.id, "name": new_user.name, "email": new_user.email, "role": new_user.role, "firm_id": new_user.firm_id}


def _reassign_user_data(db: Session, target: User, receiver: User) -> dict:
    """把离职账号名下的数据归属转给接收人；返回各表转移计数。"""
    from sqlalchemy import update

    from app.models import (
        Benchmark,
        ConversationDraft,
        DataBreedingTask,
        EvalSet,
        IntranetSite,
        MCPServer,
        Project,
        ProjectDirectorMessage,
        ProjectStrategy,
        UploadedFile,
    )

    counts: dict[str, int] = {}
    for model, col in (
        (Project, "owner_id"),
        (EvalSet, "owner_id"),
        (Benchmark, "owner_id"),
        (ProjectStrategy, "user_id"),
        (ProjectDirectorMessage, "user_id"),
        (MCPServer, "user_id"),
        (IntranetSite, "user_id"),
        (UploadedFile, "user_id"),
        (ConversationDraft, "user_id"),
        (DataBreedingTask, "user_id"),
    ):
        field = getattr(model, col)
        res = db.execute(update(model).where(field == target.id).values({field: receiver.id}))
        if res.rowcount:
            counts[model.__tablename__] = res.rowcount
    return counts


def delete_user(db: Session, actor: User, target_id: int, receiver_id: int | None = None) -> dict:
    """删除账号：把其项目/环境等业务数据转给接收人（若提供），并删除私人数据。

    - 不允许删自己；不允许删平台管理员（需先降级）；至少保留一个企业管理员；
    - 提供 receiver_id 时必须同企业、且不是被删者本人；
    - 未提供接收人时：若该账号名下仍有 Project/训练环境 等业务数据则 409 拒绝（避免孤儿数据），
      无业务数据的纯成员账号可直接删除；
    - 私人数据（Agent 配置、提示词模板、站内通知、草稿、会话）直接删除。
    """
    from sqlalchemy import delete as sqla_delete

    from app.models import (
        AgentConfig,
        ConversationDraft,
        Project,
        PromptTemplate,
        TrainingEnv,
        UserNotification,
    )

    if actor.role not in ("platform_admin", "firm_admin"):
        raise HTTPException(status_code=403, detail="需要管理员权限")
    if int(target_id) == actor.id:
        raise HTTPException(status_code=422, detail="不能删除自己的账号")
    target = _get_manageable_user(db, actor, target_id)
    if target.role == "platform_admin":
        raise HTTPException(status_code=422, detail="平台管理员账号不可删除")

    # 需要转移的业务数据是否存在
    has_projects = bool(db.scalar(select(Project.id).where(Project.owner_id == target.id).limit(1)))
    has_envs = bool(db.scalar(select(TrainingEnv.id).where(TrainingEnv.owner_id == target.id).limit(1)))
    has_business = has_projects or has_envs

    receiver = None
    if receiver_id is not None:
        receiver = db.get(User, int(receiver_id))
        if receiver is None or not receiver.is_active:
            raise HTTPException(status_code=422, detail="接收人不存在或已停用")
        if receiver.id == target.id:
            raise HTTPException(status_code=422, detail="接收人不能是被删除的账号")
        if receiver.firm_id != target.firm_id:
            raise HTTPException(status_code=422, detail="接收人必须与被删除账号属于同一企业")
    elif has_business:
        raise HTTPException(status_code=409, detail="该账号名下仍有项目或运行环境，请指定数据接收人后再删除")

    counts: dict[str, int] = {}
    if receiver is not None:
        counts = _reassign_user_data(db, target, receiver)
        # 训练环境与评测集/基准：环境归属转移（先统计后统一走上面已有的 owner 字段）
        from sqlalchemy import update

        res = db.execute(update(TrainingEnv).where(TrainingEnv.owner_id == target.id).values(owner_id=receiver.id))
        if res.rowcount:
            counts["training_envs"] = res.rowcount

    # 私人数据删除
    for model in (UserNotification, AgentConfig, PromptTemplate, ConversationDraft):
        field = getattr(model, "user_id", None)
        if field is not None:
            db.execute(sqla_delete(model).where(field == target.id))

    db.add(AuditLog(
        firm_id=target.firm_id, user_id=actor.id, action="user.delete",
        detail={"user_id": target.id, "email": target.email, "receiver_id": receiver.id if receiver else None,
                "reassigned": counts},
    ))
    db.delete(target)
    db.commit()
    return {"deleted": True, "user_id": int(target_id), "reassigned": counts}


# ---------------------------------------------------------------- 忘记密码自助重置码
RESET_CODE_TTL_MINUTES = 30


def issue_password_reset_code(db: Session, actor: User, target_id: int) -> dict:
    """管理员生成一次性密码重置码（30 分钟有效，只返回一次明文）；用户凭码在登录页自助改密。

    - 仅本企业成员（企业管理员）；平台管理员可对任意非平台管理员账号生成；
    - 不允许给自己生成（请用修改密码）；
    - 生成后旧码失效；重置码只存哈希，审计不记明文。
    """
    import hashlib

    from app.services.login_security import generate_temp_password

    if actor.role not in ("platform_admin", "firm_admin"):
        raise HTTPException(status_code=403, detail="需要管理员权限")
    if int(target_id) == actor.id:
        raise HTTPException(status_code=422, detail="请使用「修改密码」修改自己的密码")
    target = _get_manageable_user(db, actor, target_id)
    code = generate_temp_password()[:8].upper()
    target.password_reset_code_hash = hashlib.sha256(code.encode()).hexdigest()
    target.password_reset_expires_at = utcnow() + timedelta(minutes=RESET_CODE_TTL_MINUTES)
    db.add(AuditLog(
        firm_id=target.firm_id, user_id=actor.id, action="user.reset_code_issue",
        detail={"user_id": target.id, "ttl_minutes": RESET_CODE_TTL_MINUTES},
    ))
    db.commit()
    return {"user_id": target.id, "code": code, "expires_minutes": RESET_CODE_TTL_MINUTES}


def redeem_password_reset_code(db: Session, email: str, code: str, new_password: str) -> None:
    """用户凭重置码自助设置新密码（公开接口，不需要登录）。码一次性、限时。"""
    import hashlib

    from app.core.security import hash_password

    email_norm = str(email or "").strip().lower()
    user = db.scalar(select(User).where(User.email == email_norm))
    if user is None or not user.is_active:
        raise HTTPException(status_code=422, detail="邮箱或重置码不正确")
    stored = getattr(user, "password_reset_code_hash", None)
    expires = getattr(user, "password_reset_expires_at", None)
    if not stored or not expires or utcnow() > expires:
        raise HTTPException(status_code=422, detail="重置码已过期或不存在，请重新申请")
    if hashlib.sha256(str(code or "").strip().upper().encode()).hexdigest() != stored:
        raise HTTPException(status_code=422, detail="邮箱或重置码不正确")
    err = _password_error(new_password)
    if err:
        raise HTTPException(status_code=422, detail=err)
    user.password_hash = hash_password(new_password)
    user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
    user.must_change_password = False
    user.password_reset_code_hash = None
    user.password_reset_expires_at = None
    # 解锁账号（忘记密码常伴随多次输错被锁）
    user.failed_login_count = 0
    user.locked_until = None
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="user.reset_code_redeem",
                    detail={"user_id": user.id}))
    db.commit()


# ---------------------------------------------------------------- 企业与会话
def update_firm(db: Session, actor: User, firm_id: int, payload: dict) -> dict:
    """平台管理员修改企业名称。"""
    if actor.role != "platform_admin":
        raise HTTPException(status_code=403, detail="需要平台管理员权限")
    firm = db.get(Firm, int(firm_id))
    if firm is None:
        raise HTTPException(status_code=404, detail="企业不存在")
    name = str(payload.get("name", "")).strip()
    if not name:
        raise HTTPException(status_code=422, detail="企业名称不能为空")
    old = firm.name
    firm.name = name
    db.add(AuditLog(firm_id=firm.id, user_id=actor.id, action="firm.update",
                    detail={"firm_id": firm.id, "old_name": old, "new_name": name}))
    db.commit()
    return {"id": firm.id, "name": firm.name}


def revoke_user_sessions(db: Session, actor: User, target_id: int) -> dict:
    """吊销目标账号的所有登录会话：递增 token_version，旧令牌立即失效。"""
    if actor.role not in ("platform_admin", "firm_admin"):
        raise HTTPException(status_code=403, detail="需要管理员权限")
    target = _get_manageable_user(db, actor, target_id)
    target.token_version = int(getattr(target, "token_version", 0) or 0) + 1
    db.add(AuditLog(firm_id=target.firm_id, user_id=actor.id, action="user.revoke_sessions",
                    detail={"user_id": target.id}))
    db.commit()
    return {"user_id": target.id, "revoked": True}
