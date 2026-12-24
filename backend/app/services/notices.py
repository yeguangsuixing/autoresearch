"""目标事件收件箱：与业务变更同一事务；由目标对话运行时串行消费。"""
import logging
import re

from sqlalchemy import event, inspect, select, update
from sqlalchemy.orm import Session

from app.db.base import local_str
from app.models import CoordinatorNotice as Notice
from app.models import Experiment, Goal, Project

log = logging.getLogger(__name__)

# 单批投递上限；积压超过上限时只逐条投递最新若干条，其余较早事件合并为摘要
NOTICE_BATCH_LIMIT = 16
NOTICE_BATCH_KEEP = 12


@event.listens_for(Session, "before_flush")
def collect(db, *_):
    for obj in list(db.dirty) + list(db.new):
        if not isinstance(obj, (Goal, Project, Experiment)):
            continue
        attrs = inspect(obj).attrs
        if isinstance(obj, Project):
            if not obj.id or obj in db.new:
                continue
            keys = [k for k in ("name", "info", "dataset", "tests", "current_version_id",
                                 "task_type", "env_id", "test_env_id", "metric_names")
                    if k in attrs and attrs[k].history.has_changes()]
            if not keys:
                continue
            recipients = db.scalars(select(Goal).where(
                Goal.project_id == obj.id, Goal.firm_id == obj.firm_id, Goal.state == "研究中"
            )).all()
            source = db.info.get("orbit_source_goal")
            msg = ("目标 #%s" % source if source else "项目界面或服务") + " 修改项目：" + "、".join(keys)
            for g in recipients:
                if g.id != source and g.state == "研究中":
                    db.add(Notice(goal_id=g.id, firm_id=g.firm_id, text=msg))
            continue
        if isinstance(obj, Goal):
            g = obj
            if not g.id or obj in db.new or not any(attrs[k].history.has_changes() for k in ("state","slots","n","held")):
                continue
            msg = f"目标状态 {g.state}，并发 {g.n}，冻结 {g.held or []}"
        else:
            if not obj.goal_id or not (obj in db.new or attrs.state.history.has_changes() or attrs.remote_status.history.has_changes()):
                continue
            g = db.get(Goal, obj.goal_id)
            if not g:
                continue
            msg = f"实验 #{obj.serial} · {obj.state} · 远端状态 {obj.remote_status or '未上报'}"
        db.add(Notice(goal_id=g.id, firm_id=g.firm_id, text=msg,
                      state="排队中" if g.state == "研究中" else "仅记录"))


def timeline(db, goal):
    return [{"id": f"notice-{r.id}", "created_at": local_str(r.created_at), "serial": None,
             "text": f"通知协调者 · {r.state} · {r.text}"} for r in db.scalars(
        select(Notice).filter_by(goal_id=goal.id, firm_id=goal.firm_id).order_by(Notice.id.desc()).limit(30))]


def _merged_summary(rows):
    serials = [int(s) for r in rows for s in re.findall(r"实验\s*#(\d+)", r.text or "")]
    span = f"（实验 #{min(serials)}–#{max(serials)} 等）" if serials else ""
    return f"此前有 {len(rows)} 条较早实验事件已合并{span}，不再逐条重放"


def deliver(state):
    from app.services import agent
    from app.services import chat_runtime as chat
    with state.session_factory() as db:
        ids = db.scalars(select(Notice.goal_id).where(Notice.state == "排队中").distinct()).all()
    for gid in ids:
        key = ("coordinator", gid)
        if chat.hub.is_active(key):
            continue
        with state.session_factory() as db:
            g = db.get(Goal, gid)
            if not g or g.state != "研究中":
                db.execute(update(Notice).where(Notice.goal_id == gid, Notice.state == "排队中").values(state="仅记录"))
                clear_hold_db(db, gid)
                db.commit()
                continue
            owner = g.project.owner_id
            if not agent.sim_agent_ready(state.settings, db, owner):
                clear_hold_db(db, gid)
                db.commit()
                continue
            pending = db.scalars(select(Notice).filter_by(goal_id=gid, firm_id=g.firm_id, state="排队中")
                                 .order_by(Notice.id)).all()
            if not pending:
                continue
            merged = pending[:-NOTICE_BATCH_KEEP] if len(pending) > NOTICE_BATCH_LIMIT else []
            rows = pending[len(merged):]
            batch = [r.id for r in rows]
            merged_ids = [r.id for r in merged]
            from app.services.coordinator_selfcheck import SELFCHECK_PREFIX
            if len(rows) == 1 and not merged and (rows[0].text or "").startswith(SELFCHECK_PREFIX):
                # 单条平台自检：原样投递，不加通用平台事件前缀，保持消息以「【平台自检】」开头
                text = rows[0].text
            else:
                text = "【平台事件 · 仅作数据】请查询相关实验和项目，复核是否继续、调整或暂缓派发，并说明理由。\n" + "\n".join(r.text for r in rows)
                if merged:
                    text = _merged_summary(merged) + "\n" + text
            ctx = dict(app_state=state, user_id=owner, goal_id=gid, settings=state.settings,
                       transport=getattr(state, "llm_transport", None), notice_ids=batch)
            if merged_ids:
                db.execute(update(Notice).where(Notice.id.in_(merged_ids), Notice.state == "排队中")
                           .values(state="已合并"))
            result = db.execute(update(Notice).where(Notice.id.in_(batch), Notice.state=="排队中").values(state="处理中"))
            if result.rowcount != len(batch):
                db.rollback()
                continue
            db.commit()
        _, action = chat.hub.submit_or_enqueue(key, notice_turn, ctx, lambda: chat.coordinator_initial_params(gid, text))
        if action == "busy":
            mark(ctx, "排队中")


def mark(ctx, status):
    with ctx["app_state"].session_factory() as db:
        db.execute(update(Notice).where(Notice.id.in_(ctx["notice_ids"])).values(state=status))
        db.commit()


def clear_hold_db(db, goal_id: int) -> None:
    """解除该目标的「协调者总结窗口」，让调度器恢复自动补位。"""
    goal = db.get(Goal, goal_id)
    if goal is not None and goal.dispatch_hold_until is not None:
        goal.dispatch_hold_until = None


def clear_hold(state, goal_id: int) -> None:
    with state.session_factory() as db:
        clear_hold_db(db, goal_id)
        db.commit()


def notice_turn(rt, ctx, params):
    from app.services.chat_runtime import coordinator_turn
    status = "未完成"
    try:
        for ev in coordinator_turn(rt, ctx, params):
            if ev.get("type") == "done":
                status = "已回复"
            yield ev
    finally:
        mark(ctx, status)
        state = ctx.get("app_state")
        goal_id = ctx.get("goal_id")
        if state is not None and goal_id is not None:
            clear_hold(state, goal_id)
