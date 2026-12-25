"""协调者定时消息：到点把协调者自己写下的提醒投递回本目标协调者对话。

用于需要隔一段时间再回来决策的场景（观察训练进展、避开冷却期），
避免协调者在同一轮里空转轮询。新表由 create_all 自动创建，不需要 alembic。
"""
import logging
import re
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import local_str, utcnow
from app.models import CoordinatorNotice, CoordinatorScheduledMessage, Goal

log = logging.getLogger(__name__)

MESSAGE_PREFIX = "【定时消息】"
PENDING_STATE = "待触发"
FIRED_STATE = "已触发"
CANCELLED_STATE = "已取消"
RECORD_ONLY_STATE = "仅记录"
ACTIVE_GOAL_STATE = "研究中"


def schedule(db: Session, goal: Goal, message: str, delay_seconds: int) -> CoordinatorScheduledMessage:
    """登记一条定时消息（不 commit，由调用方提交）。"""
    row = CoordinatorScheduledMessage(
        goal_id=goal.id,
        firm_id=goal.firm_id,
        message=message,
        due_at=utcnow() + timedelta(seconds=int(delay_seconds)),
        state=PENDING_STATE,
    )
    db.add(row)
    db.flush()
    return row


def fire_due(db: Session, now=None) -> int:
    """把到期的定时消息转成协调者通知，返回本次触发条数。

    目标仍在「研究中」时通知进入「排队中」，由 notices.deliver 正常投递并开启一轮协调者对话；
    目标已结束（或不存在）时只登记「仅记录」通知，时间线留痕但不触发回合。
    置为「已触发」后不会再次处理，因此重复调用幂等。
    """
    now = now or utcnow()
    rows = db.scalars(
        select(CoordinatorScheduledMessage)
        .where(
            CoordinatorScheduledMessage.state == PENDING_STATE,
            CoordinatorScheduledMessage.due_at <= now,
        )
        .order_by(CoordinatorScheduledMessage.id)
    ).all()
    fired = 0
    for row in rows:
        # 同一事务里已处理过（autoflush 关闭时查询可能再次命中）时不重复触发
        if row.state != PENDING_STATE:
            continue
        row.state = FIRED_STATE
        row.fired_at = now
        goal = db.get(Goal, row.goal_id)
        firm_id = row.firm_id if row.firm_id is not None else getattr(goal, "firm_id", None)
        text = MESSAGE_PREFIX + (row.message or "")
        state = "排队中" if goal is not None and goal.state == ACTIVE_GOAL_STATE else RECORD_ONLY_STATE
        notice = CoordinatorNotice(goal_id=row.goal_id, firm_id=firm_id, text=text, state=state)
        db.add(notice)
        db.flush()
        row.notice_id = notice.id
        fired += 1
    return fired


DONE_STATES = (FIRED_STATE, CANCELLED_STATE)
LIST_MESSAGE_PREVIEW_CHARS = 300
LIST_DONE_LIMIT = 10


def pending_reminders(db: Session, goal_id: int, *, limit: int = 6) -> list[dict]:
    """本目标「待触发」定时提醒的 compact 清单（编号 + 剩余秒数 + 内容）。

    供压缩状态块注入（coordinator.state_note_for）使用；查询失败返回空列表不影响压缩。
    """
    try:
        rows = db.scalars(
            select(CoordinatorScheduledMessage)
            .where(
                CoordinatorScheduledMessage.goal_id == goal_id,
                CoordinatorScheduledMessage.state == PENDING_STATE,
            )
            .order_by(CoordinatorScheduledMessage.due_at, CoordinatorScheduledMessage.id)
            .limit(max(1, int(limit)))
        ).all()
    except Exception:  # noqa: BLE001 查询失败不阻塞压缩
        return []
    now = utcnow()
    items: list[dict] = []
    for row in rows:
        text = re.sub(r"\s+", " ", str(row.message or "")).strip()
        if len(text) > LIST_MESSAGE_PREVIEW_CHARS:
            text = text[:LIST_MESSAGE_PREVIEW_CHARS] + "…"
        seconds = 0
        if row.due_at is not None:
            seconds = max(0, int((row.due_at - now).total_seconds()))
        items.append({
            "id": int(row.id),
            "in_seconds": seconds,
            "message": text,
        })
    return items


def _list_item(row: CoordinatorScheduledMessage, now) -> dict:
    """列表项：内容截断到 300 字，剩余秒数不小于 0。"""
    text = row.message or ""
    if len(text) > LIST_MESSAGE_PREVIEW_CHARS:
        text = text[:LIST_MESSAGE_PREVIEW_CHARS] + "…"
    seconds = 0
    if row.due_at is not None:
        seconds = max(0, int((row.due_at - now).total_seconds()))
    return {
        "id": row.id,
        "due_at": local_str(row.due_at) or "",
        "in_seconds": seconds,
        "message": text,
        "state": row.state,
    }


def list_messages(db: Session, goal_id: int, include_done: bool = False) -> dict:
    """本目标的定时消息：待触发按到点时间升序；include_done 时附带最近 10 条已触发/已取消。"""
    now = utcnow()
    pending_rows = db.scalars(
        select(CoordinatorScheduledMessage)
        .where(
            CoordinatorScheduledMessage.goal_id == goal_id,
            CoordinatorScheduledMessage.state == PENDING_STATE,
        )
        .order_by(CoordinatorScheduledMessage.due_at, CoordinatorScheduledMessage.id)
    ).all()
    data = {
        "now": local_str(now) or "",
        "pending_count": len(pending_rows),
        "pending": [_list_item(row, now) for row in pending_rows],
    }
    if include_done:
        done_rows = db.scalars(
            select(CoordinatorScheduledMessage)
            .where(
                CoordinatorScheduledMessage.goal_id == goal_id,
                CoordinatorScheduledMessage.state.in_(DONE_STATES),
            )
            .order_by(CoordinatorScheduledMessage.due_at.desc(), CoordinatorScheduledMessage.id.desc())
            .limit(LIST_DONE_LIMIT)
        ).all()
        data["done"] = [{**_list_item(row, now), "notice_id": row.notice_id} for row in done_rows]
    return data


def cancel(db: Session, goal_id: int, message_id: int) -> CoordinatorScheduledMessage:
    """取消本目标一条「待触发」的定时消息（不 commit，由调用方提交）。

    已触发/已取消的不能再次取消；不属于本目标或不存在时按未找到处理。
    """
    row = db.get(CoordinatorScheduledMessage, message_id)
    if row is None or row.goal_id != goal_id:
        raise ValueError(f"未找到该目标的定时消息 #{message_id}")
    if row.state != PENDING_STATE:
        raise ValueError(f"定时消息 #{message_id} 当前状态为「{row.state}」，不能再取消")
    row.state = CANCELLED_STATE
    return row
