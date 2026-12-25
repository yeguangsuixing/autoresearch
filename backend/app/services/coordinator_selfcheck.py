"""协调者定时自检：目标对话长时间无消息时，向协调者登记一条自检通知。

判定完全基于数据库（Goal / GoalChatMessage / CoordinatorNotice）与内存中的
活跃会话标记，不依赖进程内计时状态，因此服务重启后调度器恢复运行即可继续生效。
"""
import logging
from datetime import timezone

from sqlalchemy import func, select

from app.db.base import utcnow
from app.models import CoordinatorNotice, Goal, GoalChatMessage, Project
from app.services import agent, chat_runtime
from app.services import coordinator as coordinator_svc

log = logging.getLogger(__name__)

SELFCHECK_IDLE_SECONDS = 1800
SELFCHECK_PREFIX = "【平台自检】"
SELFCHECK_TEXT = (
    "【平台自检】距上一条消息已超过 30 分钟。请检查最近的实验是否正常进行，"
    "判断是否需要停止异常或无效的实验，以及是否需要新派实验；必要时调用工具处理并简要说明理由。"
)


def _naive_utc(value):
    if value is not None and value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _last_activity(db, goal: Goal):
    """目标对话的最后活动时间（naive UTC）：最近一条消息，否则回退到目标创建时间。"""
    last = db.scalar(
        select(func.max(GoalChatMessage.created_at)).where(GoalChatMessage.goal_id == goal.id)
    )
    if last is None:
        last = goal.created_at or goal.updated_at
    return _naive_utc(last)


def scan(app_state, *, now=None, idle_seconds=SELFCHECK_IDLE_SECONDS) -> int:
    """扫描「研究中」的目标，为超过 idle_seconds 无消息的目标登记自检通知，返回新登记个数。"""
    now = _naive_utc(now or utcnow())
    created = 0
    with app_state.session_factory() as db:
        rows = db.execute(
            select(Goal, Project.owner_id)
            .join(Project, Goal.project_id == Project.id)
            .where(Goal.state == "研究中")
            .order_by(Goal.id)
        ).all()
        for goal, owner_id in rows:
            if goal.selfcheck_enabled is False:
                continue
            gid = goal.id
            # 平台自检走默认会话：只看默认会话是否在生成；任何会话有未落库待写消息同样视为活跃
            default_id = coordinator_svc.ensure_default_session(db, goal.id, goal.firm_id).id
            if chat_runtime.hub.is_active(coordinator_svc._hub_key(gid, default_id)):
                continue
            if not agent.sim_agent_ready(app_state.settings, db, owner_id):
                continue
            # 有尚未落库的待写消息，视为刚刚活跃
            if coordinator_svc.has_pending(goal):
                continue
            last = _last_activity(db, goal)
            if last is None:
                continue
            if (now - last).total_seconds() < idle_seconds:
                continue
            exists = db.scalar(
                select(CoordinatorNotice.id)
                .where(
                    CoordinatorNotice.goal_id == gid,
                    CoordinatorNotice.text.startswith(SELFCHECK_PREFIX),
                    CoordinatorNotice.state.in_(("排队中", "处理中")),
                )
                .limit(1)
            )
            if exists is not None:
                continue
            db.add(CoordinatorNotice(goal_id=gid, firm_id=goal.firm_id, text=SELFCHECK_TEXT, state="排队中"))
            created += 1
        if created:
            db.commit()
    return created
