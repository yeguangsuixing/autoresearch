"""每日研究摘要：按用户汇总过去 24 小时的研究进展，生成一条站内通知。

统计口径：
- 只统计用户自己拥有的项目下的目标与实验；
- 实验完成 = 窗口内收尾且结论不是「失败」；失败 / 中断 = 结果为「失败」或状态为 interrupted；
- 刷新最佳次数按实验结论「刷新最佳 / 刷新最佳（中位）」统计；最近一次变化取该实验
  ``prev`` → ``metrics`` 的首个可比主指标；
- 待回答提问来自目标的 ``pending_question``（协调者 ask_user）与用户自己的草稿 ``pending_question``；
- 未读告警只统计 critical / warning。

约定：
- ``build_digest`` 只读不写；``emit_daily_digest`` 每个用户每天最多一条
  （``dedupe_key`` 带本地日期，冷却 24 小时），窗口内没有任何数据时不发；
- ``run_daily_maintenance`` 同时清理 30 天前的已读 / 已忽略通知；
- 所有对外函数自带异常保护，失败只记日志，不影响调度器与业务事务；不新增数据表。
"""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.db.base import DISPLAY_TZ, local_str, to_local, utcnow
from app.models import ConversationDraft, Experiment, Goal, Project, User, UserNotification
from app.services import user_notifications
from app.services.metric_schema import fmt_metric_value, goal_metric_defs

log = logging.getLogger("orbit")

KIND = "daily_digest"
TITLE_PREFIX = "昨日研究摘要"
LINK_PATH = "/overview"
COOLDOWN_SECONDS = 86400
WINDOW_HOURS = 24
MAX_TARGETS = 5
PURGE_DAYS = 30
ALERT_SEVERITIES = ("critical", "warning")
BEST_RESULTS = ("刷新最佳", "刷新最佳（中位）")


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _question_count(value) -> int:
    """一条 pending_question 里待回答的提问数；空值不算。"""
    if not value:
        return 0
    if isinstance(value, dict):
        questions = value.get("questions")
        if isinstance(questions, list) and questions:
            return len(questions)
        return 1
    if isinstance(value, list):
        return max(1, len(value))
    return 1


def _best_change(exp: Experiment, goal: Goal) -> str:
    """最近一次刷新最佳的指标变化：首个两边都有数值的主指标 A → B。"""
    try:
        defs = goal_metric_defs(goal)
    except Exception:  # noqa: BLE001 指标定义缺失时退回空文本
        return ""
    prev = list(exp.prev or [])
    cur = list(exp.metrics or [])
    for i in range(min(len(prev), len(cur), len(defs))):
        if _finite(prev[i]) and _finite(cur[i]):
            name = defs[i].get("name") or f"指标 {i + 1}"
            return f"{name} {fmt_metric_value(defs[i], prev[i])} → {fmt_metric_value(defs[i], cur[i])}"
    return ""


def _project_ids(db: Session, user_id: int) -> list[int]:
    return [
        int(pid)
        for pid in db.scalars(select(Project.id).where(Project.owner_id == user_id)).all()
        if pid is not None
    ]


def _window_experiments(db: Session, project_ids: list[int], since: datetime):
    """窗口内在用户项目下收尾的实验（完成 / 失败 / 中断）。"""
    return db.execute(
        select(Experiment, Goal)
        .join(Goal, Experiment.goal_id == Goal.id)
        .where(
            Goal.project_id.in_(project_ids),
            or_(
                Experiment.finished_at >= since,
                and_(Experiment.state == "interrupted", Experiment.created_at >= since),
            ),
        )
    ).all()


def _unread_alerts(db: Session, user_id: int) -> dict:
    rows = db.execute(
        select(UserNotification.severity, func.count(UserNotification.id))
        .where(
            UserNotification.user_id == user_id,
            UserNotification.state == "unread",
            UserNotification.severity.in_(ALERT_SEVERITIES),
        )
        .group_by(UserNotification.severity)
    ).all()
    counts = {"critical": 0, "warning": 0}
    for severity, count in rows:
        counts[str(severity)] = int(count or 0)
    return counts


def _pending_questions(db: Session, *, user_id: int, project_ids: list[int]) -> tuple[int, list[int]]:
    """待回答提问总数与相关目标 id。"""
    total = 0
    goal_ids: list[int] = []
    goals = db.scalars(
        select(Goal).where(
            Goal.project_id.in_(project_ids),
            Goal.pending_question.is_not(None),
        )
    ).all()
    for goal in goals:
        count = _question_count(goal.pending_question)
        if count:
            total += count
            goal_ids.append(goal.id)
    drafts = db.scalars(
        select(ConversationDraft).where(
            ConversationDraft.user_id == user_id,
            ConversationDraft.pending_question.is_not(None),
        )
    ).all()
    for draft in drafts:
        total += _question_count(draft.pending_question)
    return total, goal_ids


def _affected_goals(db: Session, exp_rows, pending_goal_ids: list[int]) -> list[dict]:
    """窗口内有活动（实验收尾 / 待回答提问）的目标，按最近活动倒序，最多 MAX_TARGETS 个。"""
    marks: dict[int, tuple] = {}
    for exp, goal in exp_rows:
        stamp = exp.finished_at or exp.created_at or utcnow()
        prev = marks.get(goal.id)
        if prev is None or stamp > prev[0]:
            marks[goal.id] = (stamp, goal)
    if pending_goal_ids:
        rows = db.scalars(select(Goal).where(Goal.id.in_(pending_goal_ids))).all()
        for goal in rows:
            stamp = goal.updated_at or goal.created_at or utcnow()
            prev = marks.get(goal.id)
            if prev is None or stamp > prev[0]:
                marks[goal.id] = (stamp, goal)
    ordered = sorted(marks.values(), key=lambda item: item[0], reverse=True)[:MAX_TARGETS]
    return [{"id": goal.id, "name": goal.name, "path": f"/goals/{goal.id}"} for _, goal in ordered]


def build_digest(db: Session, *, user_id: int, since: datetime | None = None) -> dict:
    """汇总用户过去 24 小时的研究进展；只读，返回可直接用于通知的统计字典。"""
    since = since or (utcnow() - timedelta(hours=WINDOW_HOURS))
    digest = {
        "user_id": int(user_id),
        "since": since.isoformat() if isinstance(since, datetime) else str(since),
        "completed": 0,
        "failed": 0,
        "best_refreshes": 0,
        "best_change": "",
        "pending_questions": 0,
        "unread_critical": 0,
        "unread_warning": 0,
        "unread_alerts": 0,
        "goals": [],
        "has_data": False,
    }
    project_ids = _project_ids(db, user_id)
    if not project_ids:
        return digest

    exp_rows = _window_experiments(db, project_ids, since)
    latest_best = None
    for exp, goal in exp_rows:
        if exp.state == "interrupted":
            digest["failed"] += 1
        elif exp.state == "completed":
            if exp.result == "失败":
                digest["failed"] += 1
            else:
                digest["completed"] += 1
            if exp.result in BEST_RESULTS:
                digest["best_refreshes"] += 1
                stamp = exp.finished_at or exp.created_at or datetime.min
                if latest_best is None or stamp > latest_best[0]:
                    latest_best = (stamp, exp, goal)
    if latest_best is not None:
        digest["best_change"] = _best_change(latest_best[1], latest_best[2])

    pending, pending_goal_ids = _pending_questions(db, user_id=user_id, project_ids=project_ids)
    digest["pending_questions"] = pending

    alerts = _unread_alerts(db, user_id)
    digest["unread_critical"] = alerts["critical"]
    digest["unread_warning"] = alerts["warning"]
    digest["unread_alerts"] = alerts["critical"] + alerts["warning"]

    digest["goals"] = _affected_goals(db, exp_rows, pending_goal_ids)
    digest["has_data"] = bool(
        digest["completed"]
        or digest["failed"]
        or digest["best_refreshes"]
        or digest["pending_questions"]
        or digest["unread_alerts"]
    )
    return digest


def digest_title(digest: dict) -> str:
    parts = []
    if digest.get("completed"):
        parts.append(f"{digest['completed']} 个实验完成")
    if digest.get("failed"):
        parts.append(f"{digest['failed']} 个失败 / 中断")
    if digest.get("best_refreshes"):
        parts.append(f"{digest['best_refreshes']} 次刷新最佳")
    if digest.get("pending_questions"):
        parts.append(f"{digest['pending_questions']} 个待回答提问")
    if digest.get("unread_alerts"):
        parts.append(f"{digest['unread_alerts']} 条告警待读")
    return f"{TITLE_PREFIX}：" + "，".join(parts) if parts else TITLE_PREFIX


def digest_body(digest: dict) -> str:
    since = datetime.fromisoformat(digest["since"]) if digest.get("since") else None
    lines = [
        f"统计窗口：过去 {WINDOW_HOURS} 小时（自 {local_str(since) or '—'} 起）。",
        f"实验：完成 {digest.get('completed', 0)} 个，失败 / 中断 {digest.get('failed', 0)} 个。",
    ]
    best = f"刷新最佳：{digest.get('best_refreshes', 0)} 次"
    if digest.get("best_change"):
        best += f"；最近一次 {digest['best_change']}"
    lines.append(best + "。")
    lines.append(f"待回答提问：{digest.get('pending_questions', 0)} 个。")
    lines.append(
        "未读告警：critical {critical} 条 / warning {warning} 条。".format(
            critical=digest.get("unread_critical", 0),
            warning=digest.get("unread_warning", 0),
        )
    )
    goals = digest.get("goals") or []
    if goals:
        lines.append("")
        lines.append("受影响目标：")
        for item in goals[:MAX_TARGETS]:
            lines.append(f"· 目标「{item['name']}」（{item['path']}）")
    lines.append("")
    lines.append("详情见总览。")
    return "\n".join(lines)


def _day_start_utc(now: datetime) -> datetime:
    """本地日期 00:00 对应的 UTC naive 时间（与库里时间口径一致）。"""
    local_day = to_local(now).date()
    start = datetime.combine(local_day, time.min, tzinfo=DISPLAY_TZ)
    return start.astimezone(timezone.utc).replace(tzinfo=None)


def emit_daily_digest(session_factory, *, now: datetime | None = None) -> int:
    """为每个拥有项目的活跃用户生成当天的一条 daily_digest，返回实际写入条数。"""
    try:
        return _emit_daily(session_factory, now or utcnow())
    except Exception:  # noqa: BLE001 摘要失败不能影响调度器
        log.exception("daily digest notification failed")
        return 0


def _emit_daily(session_factory, now: datetime) -> int:
    since = now - timedelta(hours=WINDOW_HOURS)
    day = to_local(now).date().isoformat()
    day_start = _day_start_utc(now)
    sent = 0
    with session_factory() as db:
        users = db.scalars(
            select(User)
            .join(Project, Project.owner_id == User.id)
            .where(User.is_active.is_not(False))
            .distinct()
            .order_by(User.id)
        ).all()
        for user in users:
            if not user.firm_id:
                continue
            key = f"{KIND}:{user.id}:{day}"
            # 当天已发过（无论已读 / 已忽略）就不再重复；冷却窗口由 dedupe_key 的日期兜底
            exists = db.scalar(
                select(UserNotification.id)
                .where(
                    UserNotification.user_id == user.id,
                    UserNotification.dedupe_key == key,
                    UserNotification.created_at >= day_start,
                )
                .limit(1)
            )
            if exists is not None:
                continue
            digest = build_digest(db, user_id=user.id, since=since)
            if not digest["has_data"]:
                continue
            nid = user_notifications.emit(
                db,
                firm_id=user.firm_id,
                user_id=user.id,
                kind=KIND,
                title=digest_title(digest),
                body=digest_body(digest),
                severity="info",
                target_type="system",
                link_path=LINK_PATH,
                dedupe_key=key,
                cooldown_seconds=COOLDOWN_SECONDS,
            )
            if nid:
                sent += 1
        if sent:
            db.commit()
        else:
            db.rollback()
    if sent:
        log.info("daily digest sent to %s user(s)", sent)
    return sent


def run_daily_maintenance(session_factory, *, now: datetime | None = None) -> dict:
    """每日维护：发摘要 + 清理 30 天前的已读 / 已忽略通知；返回统计，异常只记日志。"""
    digest_sent = emit_daily_digest(session_factory, now=now)
    purged = 0
    try:
        with session_factory() as db:
            purged = user_notifications.purge_old(db, days=PURGE_DAYS)
            db.commit()
        if purged:
            log.info("purged %s stale user notification(s)", purged)
    except Exception:  # noqa: BLE001 清理失败不影响摘要与调度
        log.exception("purge stale user notifications failed")
    return {"digest_sent": digest_sent, "purged": purged}
