"""协调者提问超时自动继续：ask_user 提出后超过设定时间无人回答，自动告知协调者按自己的思路继续。

判定完全基于数据库（Goal.pending_question 的 created_at）与活跃会话标记，不依赖进程内计时状态，
服务重启后调度器恢复运行即可继续生效。

仅用于协调者（以及今后接入 ask_user 的执行者 Agent）的 Question Tool；
项目草稿对话等其他提问仍需人工回答，不走本机制。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select

from app.db.base import DISPLAY_TZ, utcnow
from app.models import CoordinatorNotice, Goal, Project
from app.services import agent, chat_runtime
from app.services import coordinator as coordinator_svc

log = logging.getLogger(__name__)

ASK_TIMEOUT_DEFAULT_MINUTES = 10
ASK_TIMEOUT_MAX_MINUTES = 1440
ASK_TIMEOUT_PREFIX = "【提问超时】"


def effective_minutes(goal: Goal) -> int:
    """目标生效的提问超时分钟数：NULL 用默认 10，0 表示关闭。"""
    raw = getattr(goal, "ask_timeout_minutes", None)
    if raw is None:
        return ASK_TIMEOUT_DEFAULT_MINUTES
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return ASK_TIMEOUT_DEFAULT_MINUTES
    return max(0, min(ASK_TIMEOUT_MAX_MINUTES, value))


def _pending_timestamp(pending: dict, goal: Goal) -> float | None:
    raw = pending.get("created_at") if isinstance(pending, dict) else None
    if isinstance(raw, datetime):
        local = raw if raw.tzinfo else raw.replace(tzinfo=DISPLAY_TZ)
        return local.timestamp()
    if isinstance(raw, str) and raw.strip():
        text = raw.strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(text, fmt).replace(tzinfo=DISPLAY_TZ).timestamp()
            except ValueError:
                continue
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            parsed = None
        if parsed is not None:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=DISPLAY_TZ)
            return parsed.timestamp()
    fallback = getattr(goal, "updated_at", None) or getattr(goal, "created_at", None)
    if isinstance(fallback, datetime):
        # 数据库时间列是 naive UTC
        if fallback.tzinfo is None:
            fallback = fallback.replace(tzinfo=timezone.utc)
        return fallback.timestamp()
    return None


def _question_brief(pending: dict) -> str:
    questions = pending.get("questions") if isinstance(pending, dict) else None
    if not isinstance(questions, list):
        return ""
    lines = [str(q.get("question") or "").strip() for q in questions if isinstance(q, dict)]
    lines = [x for x in lines if x]
    if not lines:
        return ""
    text = "；".join(lines[:3])
    return text[:200] + ("…" if len(text) > 200 else "")


def timeout_text(elapsed_minutes: int, pending: dict) -> str:
    """超时后发给协调者的提示（作为用户消息进入对话）。"""
    brief = _question_brief(pending)
    head = f"{ASK_TIMEOUT_PREFIX}你此前提出的问题已等待约 {elapsed_minutes} 分钟，用户没有答复（提问超时）。"
    quoted = f"原问题：{brief}。\n" if brief else ""
    return (
        head + "\n" + quoted
        + "请不要继续等待，也不要重复提问：按你自己的判断和思路自助安排并继续推进。"
        "结合目标上下文、历史实验与当前状态做出合理假设，必要时在回复中说明你替用户做了哪些默认选择；"
        "随后照常执行工具、派发或调整实验、汇报进展。"
        "如果某个决定影响较大且确实无法自行判断，选择最保守、可回退的方案继续，并在回复里说明后续如何调整。"
    )


SAMPLE_PENDING = {
    "questions": [{"id": "q1", "question": "是否继续派发第 10 个实验？", "options": []}],
    "purpose": "确认下一步",
}


def preview_text(minutes: int) -> str:
    """给页面预览用：按设定分钟数展示超时后会发给协调者的 Prompt（示例问题）。"""
    elapsed = max(1, int(minutes or 0))
    return timeout_text(elapsed, SAMPLE_PENDING)


def _is_terminal(state: str | None) -> bool:
    from app.services.pending_questions import is_terminal_goal_state

    return is_terminal_goal_state(state)


def scan(app_state, *, now=None) -> int:
    """扫描存在待答提问且已超时的目标，清空待答并登记「提问超时」通知，返回处理个数。"""
    if isinstance(now, datetime):
        # 约定传入 naive UTC（与 utcnow 一致）；带时区的直接取时间戳
        now_ts = now.timestamp() if now.tzinfo is not None else now.replace(tzinfo=timezone.utc).timestamp()
    else:
        now_ts = utcnow().replace(tzinfo=timezone.utc).timestamp()
    handled = 0
    with app_state.session_factory() as db:
        rows = db.execute(
            select(Goal, Project.owner_id)
            .join(Project, Goal.project_id == Project.id)
            .where(Goal.pending_question.is_not(None), Goal.archived_at.is_(None))
            .order_by(Goal.id)
        ).all()
        for goal, owner_id in rows:
            if _is_terminal(goal.state):
                continue
            pending = goal.pending_question if isinstance(goal.pending_question, dict) else None
            if not pending:
                continue
            minutes = effective_minutes(goal)
            if minutes <= 0:
                continue
            gid = goal.id
            default_session = coordinator_svc.ensure_default_session(db, goal.id, goal.firm_id)
            if chat_runtime.hub.is_active(coordinator_svc._hub_key(gid, default_session.id)):
                continue
            if coordinator_svc._pending_list(gid):
                continue
            if not agent.sim_agent_ready(app_state.settings, db, owner_id):
                continue
            started = _pending_timestamp(pending, goal)
            if started is None:
                continue
            elapsed = now_ts - started
            if elapsed < minutes * 60:
                continue
            exists = db.scalar(
                select(CoordinatorNotice.id)
                .where(
                    CoordinatorNotice.goal_id == gid,
                    CoordinatorNotice.text.startswith(ASK_TIMEOUT_PREFIX),
                    CoordinatorNotice.state.in_(("排队中", "处理中")),
                )
                .limit(1)
            )
            if exists is not None:
                continue
            elapsed_minutes = max(1, int(elapsed // 60))
            db.add(CoordinatorNotice(
                goal_id=gid, firm_id=goal.firm_id,
                text=timeout_text(elapsed_minutes, pending), state="排队中",
            ))
            coordinator_svc.expire_pending_question(db, gid, reason="timeout", commit=False)
            handled += 1
        if handled:
            db.commit()
    return handled
