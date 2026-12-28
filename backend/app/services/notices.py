"""目标事件收件箱：与业务变更同一事务；由目标对话运行时串行消费。"""
import logging
import re
from datetime import timedelta

from sqlalchemy import event, inspect, select, update
from sqlalchemy.orm import Session

from app.db.base import local_str, utcnow
from app.models import CoordinatorNotice as Notice
from app.models import Experiment, Goal, Project

log = logging.getLogger(__name__)

# 单批投递上限；积压超过上限时只逐条投递最新若干条，其余较早事件合并为摘要
NOTICE_BATCH_LIMIT = 16
NOTICE_BATCH_KEEP = 12
FAILED_RESULTS = ("失败", "中断")

# 所有者增减槽位 / 调整并发后给协调者的专用事件：单条时原样投递（与定时消息 / 平台自检 / 提问超时一致）
SLOT_CHANGE_PREFIX = "【槽位调整】"
# goals.adjust_concurrency 写入 db.info 的标记（值为 goal.id）：本次 flush 的槽位/并发变化已由专用事件通知，
# collect 不再为同一变化补写通用的「目标状态 …，并发 …，冻结 …」通知
SLOT_NOTICE_MARK = "orbit_slot_notice_goal"


def _failure_detail(obj) -> str:
    """失败/中断实验的原因摘要：优先 note，再补 result，截断 200 字。"""
    parts = []
    for value in (getattr(obj, "note", None), getattr(obj, "result", None)):
        text = "" if value is None else str(value).strip()
        if text and text not in parts:
            parts.append(text)
    return "；".join(parts)[:200] or "未提供失败原因"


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
            # 槽位/并发变化已由 adjust_concurrency 写入专用【槽位调整】通知（db.info 标记指向本目标）：
            # 跳过通用的「目标状态 …，并发 …，冻结 …」通知；若 state/held 同时变化，仍照常写通用通知
            if db.info.get(SLOT_NOTICE_MARK) == g.id:
                db.info.pop(SLOT_NOTICE_MARK, None)
                if not attrs.state.history.has_changes() and not attrs.held.history.has_changes():
                    continue
            msg = f"目标状态 {g.state}，并发 {g.n}，冻结 {g.held or []}"
        else:
            if not obj.goal_id or not (obj in db.new or attrs.state.history.has_changes() or attrs.remote_status.history.has_changes()):
                continue
            g = db.get(Goal, obj.goal_id)
            if not g:
                continue
            msg = f"实验 #{obj.serial} · {obj.state} · 远端状态 {obj.remote_status or '未上报'}"
            if obj.state == "interrupted" or (obj.result or "") in FAILED_RESULTS:
                msg += f" · 原因 {_failure_detail(obj)}"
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


def _hub_active(key) -> bool:
    try:
        from app.services import chat_runtime as chat

        return bool(chat.hub.is_active(key))
    except Exception:  # noqa: BLE001 运行时不存在的极端情况下按「无活跃回合」处理
        log.exception("check active chat runtime failed (%s)", key)
        return False


def _emit_stuck(db, goal_id: int, count: int) -> None:
    try:
        from app.services import user_notifications as notify

        goal = db.get(Goal, goal_id)
        if goal is not None:
            notify.emit_to_goal(
                db, goal, kind="notice_stuck", title=f"有 {count} 条平台事件重新排队",
                body="服务重启或回合异常后，平台事件已自动重新排队，稍后会继续投递。",
                severity="warning", link_path=f"/goals/{goal_id}",
                dedupe_key=f"notice_stuck:{goal_id}", cooldown_seconds=3600,
            )
    except Exception:  # noqa: BLE001 通知失败不能阻塞投递
        log.exception("emit notice_stuck notification failed (goal %s)", goal_id)


def reset_stuck(db, *, older_than_seconds: int | None = None, is_active=None) -> int:
    """把没有活跃回合的「处理中」通知重置为「排队中」，返回重置条数。

    notice 回合不创建 ChatTurn，服务重启后不会被续跑；启动对账与 deliver 自愈都走这里，
    避免通知永久卡在「处理中」并一直抑制 coordinator_selfcheck。
    """
    stmt = select(Notice).where(Notice.state == "处理中")
    if older_than_seconds is not None:
        try:
            span = max(0, int(older_than_seconds))
        except (TypeError, ValueError):
            span = 600
        stmt = stmt.where(Notice.created_at < utcnow() - timedelta(seconds=span))
    rows = list(db.scalars(stmt).all())
    if not rows:
        return 0
    groups: dict[int, list[Notice]] = {}
    for row in rows:
        groups.setdefault(row.goal_id, []).append(row)
    from app.services import coordinator as coord_svc

    reset = 0
    for goal_id, items in groups.items():
        default = coord_svc.ensure_default_session(db, goal_id, items[0].firm_id)
        key = ("coordinator", goal_id, default.id)
        active = bool(is_active(key)) if callable(is_active) else _hub_active(key)
        if active:
            continue
        result = db.execute(
            update(Notice)
            .where(Notice.id.in_([r.id for r in items]), Notice.state == "处理中")
            .values(state="排队中")
        )
        count = int(result.rowcount or 0)
        if not count:
            continue
        reset += count
        _emit_stuck(db, goal_id, count)
    return reset


def _emit_agent_unconfigured(db, goal, owner_id: int, count: int) -> None:
    try:
        from app.services import user_notifications as notify

        notify.emit(
            db, firm_id=goal.firm_id, user_id=owner_id, kind="agent_unconfigured",
            title=f"Agent 未配置，{count} 条平台事件无法处理",
            body="请到「个人 Agent 设置」配置模型；配置后可重新触发相关实验事件。",
            severity="critical", target_type="goal", target_id=goal.id,
            link_path=f"/goals/{goal.id}", dedupe_key=f"agent_unconfigured:{owner_id}",
            cooldown_seconds=21600,
        )
    except Exception:  # noqa: BLE001 通知失败不能阻塞投递
        log.exception("emit agent_unconfigured notification failed (goal %s)", goal.id)


def deliver(state):
    from app.services import agent
    from app.services import chat_runtime as chat
    with state.session_factory() as db:
        healed = reset_stuck(db, older_than_seconds=600, is_active=chat.hub.is_active)
        if healed:
            db.commit()
            log.warning("reset %s stuck notice(s) back to queued", healed)
        ids = db.scalars(select(Notice.goal_id).where(Notice.state == "排队中").distinct()).all()
    from app.services import coordinator as coord_svc

    for gid in ids:
        # 平台事件只投递到目标默认会话
        with state.session_factory() as db:
            g0 = db.get(Goal, gid)
            if g0 is None:
                sid = None
            else:
                default = coord_svc.ensure_default_session(db, gid, g0.firm_id)
                sid = default.id
                db.commit()
        key = ("coordinator", gid, sid)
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
                pending = db.scalars(select(Notice).filter_by(
                    goal_id=gid, firm_id=g.firm_id, state="排队中")).all()
                if pending:
                    db.execute(update(Notice).where(Notice.id.in_([r.id for r in pending]))
                               .values(state="仅记录"))
                    _emit_agent_unconfigured(db, g, owner, len(pending))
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
            from app.services.ask_timeout import ASK_TIMEOUT_PREFIX
            from app.services.coordinator_selfcheck import SELFCHECK_PREFIX
            from app.services.director_review import DIRECTOR_PREFIX_ROOT
            from app.services.experiment_trace import EXECUTOR_QUESTION_PREFIX, EXECUTOR_REPORT_PREFIX
            from app.services.scheduled_messages import MESSAGE_PREFIX
            if len(rows) == 1 and not merged and (rows[0].text or "").startswith(
                (
                    SELFCHECK_PREFIX, ASK_TIMEOUT_PREFIX, MESSAGE_PREFIX, SLOT_CHANGE_PREFIX,
                    EXECUTOR_QUESTION_PREFIX, EXECUTOR_REPORT_PREFIX, DIRECTOR_PREFIX_ROOT,
                )
            ):
                # 单条平台自检 / 提问超时 / 协调者定时消息 / 槽位调整 / 模型训练专家消息：
                # 原样投递，不加通用平台事件前缀，保持消息以对应前缀开头
                text = rows[0].text
            else:
                text = "【平台事件 · 仅作数据】请查询相关实验和项目，复核是否继续、调整或暂缓派发，并说明理由。\n" + "\n".join(r.text for r in rows)
                if merged:
                    text = _merged_summary(merged) + "\n" + text
            ctx = dict(app_state=state, user_id=owner, goal_id=gid, session_id=sid,
                       settings=state.settings,
                       transport=getattr(state, "llm_transport", None), notice_ids=batch)
            if merged_ids:
                db.execute(update(Notice).where(Notice.id.in_(merged_ids), Notice.state == "排队中")
                           .values(state="已合并"))
            result = db.execute(update(Notice).where(Notice.id.in_(batch), Notice.state=="排队中").values(state="处理中"))
            if result.rowcount != len(batch):
                db.rollback()
                continue
            db.commit()
        _, action = chat.hub.submit_or_enqueue(
            key, notice_turn, ctx, lambda: chat.coordinator_initial_params(gid, text, sid)
        )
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
