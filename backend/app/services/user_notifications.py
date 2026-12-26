"""用户通知中心：面向用户的站内通知收件箱（与目标级 CoordinatorNotice 分离）。

约定：
- ``emit`` 只 add/flush，不 commit；与业务变更处于同一事务，由调用方提交。
- 去重：``dedupe_key`` 非空时，同一用户 ``cooldown_seconds`` 内已有同 key 且未被忽略
  （``state != "dismissed"``）的通知则直接跳过（返回 None）；不刷新旧通知的时间戳，
  保留事件首次发生时间，列表顺序稳定。冷却窗口按通知 ``created_at`` 判断。
- ``emit_to_project`` / ``emit_to_goal`` 自动从业务对象取 ``firm_id`` 与属主；
  直接调用 ``emit`` 时由调用方保证 firm 与 user 一致。
- 本模块只提供基础设施；``purge_old`` 不自动调度，由调用方（启动或定时任务）按需调用。
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.db.base import local_str, utcnow
from app.models import Goal, Project, User, UserNotification

DEFAULT_LIMIT = 50
MAX_LIMIT = 100

SEVERITIES = ("info", "warning", "critical")
TARGET_TYPES = ("project", "goal", "experiment", "chat", "system")


def _clip(value, limit: int) -> str:
    text = "" if value is None else str(value)
    return text[:limit]


def _clean_severity(value) -> str:
    text = (value or "").strip()
    return text if text in SEVERITIES else "info"


def _clean_target_type(value) -> str:
    text = (value or "").strip()
    return text if text in TARGET_TYPES else "system"


def _page_limit(limit) -> int:
    try:
        size = int(limit)
    except (TypeError, ValueError):
        return DEFAULT_LIMIT
    return max(1, min(size, MAX_LIMIT))


def _dto(row: UserNotification) -> dict:
    return {
        "id": row.id,
        "kind": row.kind,
        "severity": row.severity,
        "title": row.title,
        "body": row.body,
        "target_type": row.target_type,
        "target_id": row.target_id,
        "link_path": row.link_path,
        "state": row.state,
        "created_at": local_str(row.created_at),
        "read_at": local_str(row.read_at),
    }


def emit(
    db: Session,
    *,
    firm_id: int,
    user_id: int,
    kind: str,
    title: str,
    body: str = "",
    severity: str = "info",
    target_type: str = "system",
    target_id: int | None = None,
    link_path: str = "",
    dedupe_key: str = "",
    cooldown_seconds: int = 3600,
) -> int | None:
    """写入一条用户通知（不 commit）；命中冷却窗口内的相同 dedupe_key 时返回 None。"""
    if not firm_id or not user_id:
        return None
    key = _clip(dedupe_key, 200)
    if key:
        try:
            cooldown = int(cooldown_seconds)
        except (TypeError, ValueError):
            cooldown = 0
        if cooldown > 0:
            since = utcnow() - timedelta(seconds=cooldown)
            existing = db.scalar(
                select(UserNotification.id)
                .where(
                    UserNotification.firm_id == firm_id,
                    UserNotification.user_id == user_id,
                    UserNotification.dedupe_key == key,
                    UserNotification.state != "dismissed",
                    UserNotification.created_at >= since,
                )
                .limit(1)
            )
            if existing is not None:
                return None
    row = UserNotification(
        firm_id=firm_id,
        user_id=user_id,
        kind=_clip(kind, 32),
        severity=_clean_severity(severity),
        title=_clip(title, 200),
        body="" if body is None else str(body),
        target_type=_clean_target_type(target_type),
        target_id=target_id,
        link_path=_clip(link_path, 300),
        dedupe_key=key,
        state="unread",
    )
    db.add(row)
    db.flush()
    # 事务提交后经 SSE 推送通知事件，桌面端/网页端无需等下一轮 30 秒轮询
    _queue_notify_event(db, row)
    try:
        from app.services import notification_webhook

        notification_webhook.enqueue(row.id, severity=row.severity)
    except Exception:  # noqa: BLE001 Webhook 入队失败不能影响业务通知事务
        pass
    return row.id


_outbox_hooked = False


def _ensure_outbox_hook() -> None:
    """在 SQLAlchemy Session 上注册一次 after_commit 钩子，把本次事务内 emit 的通知广播到企业事件流。

    用 after_commit 而不是 emit 当场 publish：emit 只 flush 不提交，若事务回滚或尚未提交，
    提前推送会让客户端拉到尚未可见的通知。多线程/多进程下每个进程各自注册一次即可。
    """
    global _outbox_hooked
    if _outbox_hooked:
        return
    try:
        from sqlalchemy import event
        from sqlalchemy.orm import Session

        @event.listens_for(Session, "after_commit")
        def _flush_notify_outbox(session) -> None:  # noqa: ANN001
            items = session.info.pop("_orbit_notify_outbox", None) or []
            if not items:
                return
            try:
                from app.core.events import bus

                for item in items:
                    payload = dict(item)
                    firm_id = payload.pop("firm_id", None)
                    if firm_id:
                        bus.publish(firm_id, {"type": "notification", **payload})
            except Exception:  # noqa: BLE001 SSE 广播失败不影响业务
                pass

        @event.listens_for(Session, "after_rollback")
        def _drop_notify_outbox(session) -> None:  # noqa: ANN001
            session.info.pop("_orbit_notify_outbox", None)

        _outbox_hooked = True
    except Exception:  # noqa: BLE001 注册失败只影响实时推送，仍有轮询兜底
        _outbox_hooked = True


def _queue_notify_event(db: Session, row: UserNotification) -> None:
    try:
        _ensure_outbox_hook()
        db.info.setdefault("_orbit_notify_outbox", []).append({
            "firm_id": row.firm_id,
            "user_id": row.user_id,
            "id": row.id,
            "kind": row.kind,
            "severity": row.severity,
            "title": row.title,
            "body": row.body,
            "target_type": row.target_type,
            "target_id": row.target_id,
            "link_path": row.link_path,
        })
    except Exception:  # noqa: BLE001 队列写入失败不影响主流程
        pass


def _project_of(db: Session, project) -> Project | None:
    if isinstance(project, Project):
        return project
    return db.get(Project, project) if project is not None else None


def emit_to_project(db: Session, project, **kwargs) -> int | None:
    """向项目属主发通知；target_type/target_id 未显式给出时默认指向该项目。"""
    row = _project_of(db, project)
    if row is None or not row.owner_id:
        return None
    kwargs.setdefault("target_type", "project")
    if kwargs.get("target_id") is None:
        kwargs["target_id"] = row.id
    return emit(db, firm_id=row.firm_id, user_id=row.owner_id, **kwargs)


def emit_to_goal(db: Session, goal, **kwargs) -> int | None:
    """向目标所属项目的属主发通知；target_type/target_id 未显式给出时默认指向该目标。"""
    row = goal if isinstance(goal, Goal) else (db.get(Goal, goal) if goal is not None else None)
    if row is None:
        return None
    project = row.project or _project_of(db, row.project_id)
    if project is None or not project.owner_id:
        return None
    kwargs.setdefault("target_type", "goal")
    if kwargs.get("target_id") is None:
        kwargs["target_id"] = row.id
    return emit(db, firm_id=row.firm_id, user_id=project.owner_id, **kwargs)


GOAL_STATE_META = {
    "已暂停": ("warning", "目标已暂停派发"),
    "干预中": ("warning", "目标已暂停派发"),
    "已终止": ("critical", "目标已终止"),
    "研究中": ("info", "目标已恢复研究"),
}

GOAL_STATE_DEFAULT_BODY = {
    "已暂停": "目标已暂停派发新实验，在途实验会继续完成；可在目标页点击「恢复派发」继续研究。",
    "干预中": "目标已冻结全部槽位，暂停派发新实验；在途实验会继续完成，解冻后自动恢复研究。",
    "已终止": "目标已终止，在途实验已中断并保存记录；该操作不可撤销。",
    "研究中": "目标已恢复研究，将按并发继续派发新实验。",
}


def _goal_stop_reason(goal) -> str:
    label = str(getattr(goal, "last_stop_label", "") or "").strip()
    note = str(getattr(goal, "last_stop_note", "") or "").strip()
    if label and note:
        return f"{label}：{note}"
    return label or note


def emit_goal_state(db: Session, goal, state: str, *, reason: str = "",
                    cooldown_seconds: int = 600) -> int | None:
    """目标状态变化通知（暂停 / 终止 / 恢复）：给目标属主，同目标同状态冷却窗口内不重复。

    覆盖 ``已暂停`` / ``干预中``（视为暂停派发）/ ``已终止`` / ``研究中``；调用方负责与业务变更
    处于同一事务并提交（本函数只 add/flush，不 commit）。
    """
    state = str(state or "").strip()
    meta = GOAL_STATE_META.get(state)
    if meta is None:
        return None
    severity, title = meta
    parts = [GOAL_STATE_DEFAULT_BODY[state]]
    reason_text = str(reason or "").strip()
    stop_text = _goal_stop_reason(goal)
    if reason_text:
        parts.append(f"原因：{reason_text[:200]}")
    if stop_text and stop_text not in reason_text:
        parts.append(f"最近停止原因：{stop_text[:200]}")
    return emit_to_goal(
        db,
        goal,
        kind="goal_state",
        title=title,
        body="\n".join(parts),
        severity=severity,
        link_path=f"/goals/{goal.id}",
        dedupe_key=f"goal_state:{goal.id}:{state}",
        cooldown_seconds=cooldown_seconds,
    )


def unread_count(db: Session, user: User) -> int:
    """当前用户未读通知数。"""
    stmt = select(UserNotification.id).where(
        UserNotification.user_id == user.id,
        UserNotification.state == "unread",
    )
    if user.firm_id is not None:
        stmt = stmt.where(UserNotification.firm_id == user.firm_id)
    return len(db.scalars(stmt).all())


def list_for_user(
    db: Session,
    user: User,
    *,
    limit: int = DEFAULT_LIMIT,
    before_id: int | None = None,
    unread_only: bool = False,
) -> list[dict]:
    """当前用户的通知 DTO 列表，按 id 倒序；before_id 用于翻页，unread_only 只看未读。"""
    stmt = select(UserNotification).where(UserNotification.user_id == user.id)
    if user.firm_id is not None:
        stmt = stmt.where(UserNotification.firm_id == user.firm_id)
    if unread_only:
        stmt = stmt.where(UserNotification.state == "unread")
    if before_id is not None:
        stmt = stmt.where(UserNotification.id < before_id)
    rows = db.scalars(
        stmt.order_by(UserNotification.id.desc()).limit(_page_limit(limit))
    ).all()
    return [_dto(row) for row in rows]


def mark_read(db: Session, user: User, *, ids=None, all_: bool = False) -> int:
    """把当前用户自己的未读通知标记为已读；只统计实际由未读转为已读的条数。"""
    stmt = update(UserNotification).where(
        UserNotification.user_id == user.id,
        UserNotification.state == "unread",
    )
    if user.firm_id is not None:
        stmt = stmt.where(UserNotification.firm_id == user.firm_id)
    if all_:
        pass
    elif ids:
        wanted = {int(item) for item in ids}
        if not wanted:
            return 0
        stmt = stmt.where(UserNotification.id.in_(wanted))
    else:
        return 0
    result = db.execute(stmt.values(state="read", read_at=utcnow()))
    return int(result.rowcount or 0)


def dismiss(db: Session, user: User, notification_id: int) -> bool:
    """忽略自己的某条通知；不存在或不属于当前用户时返回 False。"""
    stmt = update(UserNotification).where(
        UserNotification.id == notification_id,
        UserNotification.user_id == user.id,
    )
    if user.firm_id is not None:
        stmt = stmt.where(UserNotification.firm_id == user.firm_id)
    result = db.execute(stmt.values(state="dismissed"))
    return bool(result.rowcount)


def purge_old(db: Session, days: int = 30) -> int:
    """删除超过 N 天的已读/已忽略通知（不 commit）；调用方负责调度与提交。"""
    try:
        span = max(1, int(days))
    except (TypeError, ValueError):
        span = 30
    cutoff = utcnow() - timedelta(days=span)
    result = db.execute(
        delete(UserNotification).where(
            UserNotification.state.in_(("read", "dismissed")),
            UserNotification.created_at < cutoff,
        )
    )
    return int(result.rowcount or 0)
