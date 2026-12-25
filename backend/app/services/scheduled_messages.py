"""协调者定时消息：到点把协调者自己写下的提醒投递回本目标协调者对话。

用于需要隔一段时间再回来决策的场景（观察训练进展、避开冷却期），
避免协调者在同一轮里空转轮询。新表由 create_all 自动创建，不需要 alembic。
"""
import logging
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import CoordinatorNotice, CoordinatorScheduledMessage, Goal

log = logging.getLogger(__name__)

MESSAGE_PREFIX = "【定时消息】"
PENDING_STATE = "待触发"
FIRED_STATE = "已触发"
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
