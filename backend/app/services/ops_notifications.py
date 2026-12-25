"""运维类用户通知：训练环境可达性、研究调度器心跳。

约定与 ``user_notifications`` 一致：``emit`` 只写库不提交，由调用方随业务事务提交；
本模块所有对外函数都自行吞掉异常，通知失败绝不影响训练环境探测 / 调度主流程。

模块级字典只用来记录「连续失败次数 /最后一次成功时间」等瞬时状态，不新增数据表；
进程重启后退化为重新计数，真正的去重仍由 ``UserNotification.dedupe_key + 冷却窗口`` 兜底。
"""

from __future__ import annotations

import logging
import time
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import local_str, utcnow
from app.models import Project, TrainingEnv, User, UserNotification
from app.services import user_notifications

log = logging.getLogger("orbit")

# 连续失败多少次判定训练环境不可达
ENV_FAIL_THRESHOLD = 3
ENV_UNREACHABLE_COOLDOWN = 6 * 3600
ENV_RECOVERED_COOLDOWN = 6 * 3600
# 调度器超过该秒数没有成功 tick 判定为停摆
SCHEDULER_STALL_SECONDS = 300.0
SCHEDULER_COOLDOWN = 3600

# env_id -> 连续失败次数 / 最后一次成功探测时间
_ENV_FAIL_STREAK: dict[int, int] = {}
_ENV_LAST_OK: dict[int, object] = {}

# 调度器心跳：monotonic 用于判停摆，wall clock 用于通知正文
_SCHEDULER: dict[str, object] = {
    "started_mono": None,
    "last_mono": None,
    "last_ok_at": None,
    "last_error": "",
    "stalled": False,
}


def _emit_many(
    db: Session,
    recipients: list[tuple[int, int]],
    *,
    kind: str,
    title: str,
    body: str,
    severity: str,
    link_path: str,
    dedupe_key: str,
    cooldown_seconds: int,
) -> int:
    """给一批 (firm_id, user_id) 写同一类通知；单条失败只记日志，返回实际写入条数。"""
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
                link_path=link_path,
                dedupe_key=dedupe_key,
                cooldown_seconds=cooldown_seconds,
            )
        except Exception:  # noqa: BLE001 单条通知失败不影响其余收件人与主流程
            log.warning("emit %s notification failed (firm=%s user=%s)", kind, firm_id, user_id, exc_info=True)
            continue
        if nid:
            sent += 1
    return sent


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
        select(User.id).where(
            User.firm_id == firm_id,
            User.role == "firm_admin",
            User.is_active.is_(True),
        )
    ).all()
    return [int(uid) for uid in rows]


def env_alert_targets(db: Session, env: TrainingEnv) -> list[tuple[int, int]]:
    """训练环境告警收件人：绑定该环境的项目属主 + 相关企业管理员。"""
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


def _recent_notice(db: Session, *, kind: str, dedupe_key: str, cooldown_seconds: int) -> bool:
    """冷却窗口内是否已有同类未忽略通知（用于进程重启后补发恢复通知）。"""
    since = utcnow() - timedelta(seconds=max(1, int(cooldown_seconds)))
    found = db.scalar(
        select(UserNotification.id)
        .where(
            UserNotification.kind == kind,
            UserNotification.dedupe_key == dedupe_key,
            UserNotification.state != "dismissed",
            UserNotification.created_at >= since,
        )
        .limit(1)
    )
    return found is not None


def _env_label(env: TrainingEnv) -> str:
    return env.name or f"训练环境 #{env.id}"


def _env_unreachable_body(env: TrainingEnv, error: str, last_ok) -> str:
    lines = [f"环境：{_env_label(env)}"]
    if error:
        lines.append(f"错误：{str(error).strip()[:200]}")
    lines.append(f"最后成功：{local_str(last_ok) or '未知'}")
    lines.append(f"连续失败已达 {ENV_FAIL_THRESHOLD} 次，请检查主机、网络与 SSH 凭据。")
    return "\n".join(lines)


def _note_env_failure(db: Session, env: TrainingEnv, error, now=None) -> int:
    if env is None or env.id is None:
        return 0
    streak = int(_ENV_FAIL_STREAK.get(env.id, 0)) + 1
    _ENV_FAIL_STREAK[env.id] = streak
    if streak < ENV_FAIL_THRESHOLD:
        return 0
    recipients = env_alert_targets(db, env)
    if not recipients:
        return 0
    return _emit_many(
        db,
        recipients,
        kind="env_unreachable",
        title=f"训练环境不可达：{_env_label(env)}",
        body=_env_unreachable_body(env, str(error or ""), _ENV_LAST_OK.get(env.id)),
        severity="critical",
        link_path="/ops",
        dedupe_key=f"env_unreachable:{env.id}",
        cooldown_seconds=ENV_UNREACHABLE_COOLDOWN,
    )


def _note_env_success(db: Session, env: TrainingEnv, now=None) -> int:
    if env is None or env.id is None:
        return 0
    streak = int(_ENV_FAIL_STREAK.pop(env.id, 0))
    _ENV_LAST_OK[env.id] = now or utcnow()
    key = f"env_unreachable:{env.id}"
    previously_broken = streak >= ENV_FAIL_THRESHOLD or getattr(env, "last_status", None) == "error"
    if not previously_broken and not _recent_notice(
        db, kind="env_unreachable", dedupe_key=key, cooldown_seconds=ENV_UNREACHABLE_COOLDOWN
    ):
        return 0
    recipients = env_alert_targets(db, env)
    if not recipients:
        return 0
    body = "\n".join([
        f"环境：{_env_label(env)}",
        f"最后成功：{local_str(_ENV_LAST_OK.get(env.id)) or '刚刚'}",
        "SSH 连接已恢复，可继续派发实验。",
    ])
    return _emit_many(
        db,
        recipients,
        kind="env_recovered",
        title=f"训练环境已恢复：{_env_label(env)}",
        body=body,
        severity="info",
        link_path="/ops",
        dedupe_key=f"env_recovered:{env.id}",
        cooldown_seconds=ENV_RECOVERED_COOLDOWN,
    )


def note_env_failure(db: Session, env: TrainingEnv, error, *, now=None) -> int:
    """记录一次探测 / 轮询失败；连续 3 次时通知环境绑定项目属主与企业管理员。"""
    try:
        return _note_env_failure(db, env, error, now)
    except Exception:  # noqa: BLE001 通知失败不影响连接测试 / 轮询
        log.warning("env unreachable notification failed (env=%s)", getattr(env, "id", None), exc_info=True)
        return 0


def note_env_failure_by_id(db: Session, env_id: int, error, *, now=None) -> int:
    """按环境 id 记录一次失败（轮询路径只拿得到 env_id）。"""
    try:
        env = db.get(TrainingEnv, env_id) if env_id else None
        return _note_env_failure(db, env, error, now)
    except Exception:  # noqa: BLE001
        log.warning("env unreachable notification failed (env=%s)", env_id, exc_info=True)
        return 0


def note_env_success(db: Session, env: TrainingEnv, *, now=None) -> int:
    """记录一次成功探测；此前不可达（或重启前发过告警）时补发恢复通知。"""
    try:
        return _note_env_success(db, env, now)
    except Exception:  # noqa: BLE001
        log.warning("env recovered notification failed (env=%s)", getattr(env, "id", None), exc_info=True)
        return 0


def note_env_success_by_id(db: Session, env_id: int, *, now=None) -> int:
    try:
        env = db.get(TrainingEnv, env_id) if env_id else None
        return _note_env_success(db, env, now)
    except Exception:  # noqa: BLE001
        log.warning("env recovered notification failed (env=%s)", env_id, exc_info=True)
        return 0


# ---------------------------------------------------------------- 调度器心跳
def note_scheduler_start(*, mono: float | None = None) -> None:
    """调度协程启动：重置心跳基准，避免把进程启动前的空档算成停摆。"""
    _SCHEDULER.update({
        "started_mono": time.monotonic() if mono is None else float(mono),
        "last_mono": None,
        "last_ok_at": None,
        "last_error": "",
        "stalled": False,
    })


def note_scheduler_error(error) -> None:
    """记录最近一次 tick 异常摘要，供停摆通知正文使用。"""
    _SCHEDULER["last_error"] = str(error or "").strip()[:300]


def _scheduler_targets(db: Session) -> list[tuple[int, int]]:
    """调度器告警收件人：企业管理员；一个都没有时退化为全部项目属主。"""
    pairs: set[tuple[int, int]] = set()
    for uid, firm_id in db.execute(
        select(User.id, User.firm_id).where(User.role == "firm_admin", User.is_active.is_(True))
    ).all():
        if firm_id:
            pairs.add((int(firm_id), int(uid)))
    if pairs:
        return sorted(pairs)
    for owner_id, firm_id in db.execute(select(Project.owner_id, Project.firm_id).distinct()).all():
        if owner_id and firm_id:
            pairs.add((int(firm_id), int(owner_id)))
    return sorted(pairs)


def note_scheduler_tick(db: Session, *, mono: float | None = None, now=None) -> int:
    """记录一次成功 tick；若此前判定停摆则补发恢复通知（含一次提交）。"""
    mono = time.monotonic() if mono is None else float(mono)
    was_stalled = bool(_SCHEDULER.get("stalled"))
    _SCHEDULER["last_mono"] = mono
    _SCHEDULER["last_ok_at"] = now or utcnow()
    _SCHEDULER["last_error"] = ""
    _SCHEDULER["stalled"] = False
    if not was_stalled:
        return 0
    sent = 0
    try:
        recipients = _scheduler_targets(db)
        if recipients:
            body = "\n".join([
                "研究调度器已恢复推进。",
                f"最后成功：{local_str(_SCHEDULER.get('last_ok_at')) or '刚刚'}",
            ])
            sent = _emit_many(
                db,
                recipients,
                kind="scheduler_recovered",
                title="研究调度器已恢复",
                body=body,
                severity="info",
                link_path="/ops",
                dedupe_key="scheduler_recovered",
                cooldown_seconds=SCHEDULER_COOLDOWN,
            )
        if sent:
            db.commit()
    except Exception:  # noqa: BLE001 通知 / 提交失败不影响 tick
        log.warning("scheduler recovered notification failed", exc_info=True)
        try:
            db.rollback()
        except Exception:
            pass
        return 0
    return sent


def check_scheduler_stall(db: Session, *, mono: float | None = None, now=None) -> bool:
    """超过 5 分钟没有成功 tick 时通知管理员；同一停摆周期只发一次。"""
    try:
        if bool(_SCHEDULER.get("stalled")):
            return False
        mono = time.monotonic() if mono is None else float(mono)
        base = _SCHEDULER.get("last_mono") or _SCHEDULER.get("started_mono")
        if base is None:
            _SCHEDULER["started_mono"] = mono
            return False
        if (mono - float(base)) < SCHEDULER_STALL_SECONDS:
            return False
        _SCHEDULER["stalled"] = True
        recipients = _scheduler_targets(db)
        if not recipients:
            return False
        lines = [
            f"研究调度器已超过 {int(SCHEDULER_STALL_SECONDS // 60)} 分钟没有成功推进。",
            f"最后成功：{local_str(_SCHEDULER.get('last_ok_at')) or '启动后从未成功'}",
        ]
        last_error = str(_SCHEDULER.get("last_error") or "").strip()
        if last_error:
            lines.append(f"最近异常：{last_error}")
        lines.append("请检查后端进程、数据库连接与远端训练环境。")
        sent = _emit_many(
            db,
            recipients,
            kind="scheduler_stalled",
            title="研究调度器已停止推进",
            body="\n".join(lines),
            severity="critical",
            link_path="/ops",
            dedupe_key="scheduler_stalled",
            cooldown_seconds=SCHEDULER_COOLDOWN,
        )
        if sent:
            db.commit()
        return bool(sent)
    except Exception:  # noqa: BLE001 心跳检查失败绝不影响调度
        log.warning("scheduler stall check failed", exc_info=True)
        try:
            db.rollback()
        except Exception:
            pass
        return False
