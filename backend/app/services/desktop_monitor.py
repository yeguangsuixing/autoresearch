"""桌面端实验监控：活跃目标、运行中实验、槽位占用与近期失败实验的轻量汇总。

供桌面端置顶监控小窗、托盘与快捷面板轮询（`GET /api/v1/monitor/active`），只返回当前用户可见项目内的数据：
- goals：有运行中实验，或状态为「研究中 / 干预中 / 已暂停」的未归档目标；
- experiments：该目标下 state == running 的实验摘要（进度、阶段、指标、设备/槽位、已运行时长）；
- recent_failures：近 24 小时内失败/中断的实验（最多 5 条）；
- stats：运行中实验数、活跃目标数、槽位占用、待回答问题目标数等。
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import local_str, to_local, utcnow
from app.models import Experiment, Goal, Project, TrainingEnv, User
from app.services import controls
from app.services import projects as proj_svc
from app.services.sim import metric_names

ACTIVE_GOAL_STATES = ("研究中", "干预中", "已暂停")
RECENT_FAILURES_LIMIT = 5
FAILURE_WINDOW_HOURS = 24


def _elapsed_seconds(start, now) -> int:
    if start is None:
        return 0
    try:
        a = to_local(start)
        b = to_local(now)
        if a is None or b is None:
            return 0
        return max(0, int((b - a).total_seconds()))
    except Exception:  # noqa: BLE001 时间异常不影响监控输出
        return 0


def _stage_of(exp: Experiment, progress: int) -> str:
    if exp.env_id:
        if exp.remote_started_at is None:
            return "准备"
        return "评估中" if progress >= 80 else "训练中"
    if int(exp.t or 0) < 3:
        return "准备"
    return "评估中" if progress >= 80 else "训练中"


def _exp_summary(goal: Goal, exp: Experiment, env_names: dict[int, str], now) -> dict:
    live = exp.state == "running"
    length = max(1, int(exp.length or 1))
    progress = min(100, round(100 * int(exp.t or 0) / length)) if live else 100
    started = exp.remote_started_at or exp.created_at
    finished = exp.remote_finished_at or exp.finished_at
    return {
        "id": exp.id,
        "goal_id": goal.id,
        "serial": exp.serial,
        "slot": exp.slot,
        "device": exp.device or "",
        "state": exp.state,
        "result": exp.result or "",
        "mode": "real" if exp.env_id else "sim",
        "env_id": exp.env_id,
        "env_name": env_names.get(exp.env_id, "") if exp.env_id else "",
        "stage": _stage_of(exp, progress) if live else "",
        "progress": progress,
        "metrics": exp.metrics if isinstance(exp.metrics, dict) else None,
        "started_at": local_str(started),
        "finished_at": local_str(finished),
        "elapsed_seconds": _elapsed_seconds(started, now if live else (finished or now)),
        "note": str(exp.note or "")[:160],
    }


def _metric_primary(goal: Goal, values) -> dict | None:
    """取第一个指标名与数值，便于桌面端小窗直接显示（如 wer 3.2）。"""
    try:
        names = metric_names(goal) or []
        if not names or not isinstance(values, (list, tuple)) or not values:
            return None
        first = values[0]
        if isinstance(first, (int, float)):
            return {"name": str(names[0]), "value": first}
    except Exception:  # noqa: BLE001
        return None
    return None


def active_monitor(db: Session, user: User) -> dict:
    """返回当前用户的实验监控汇总（只读，不触发任何远端调用）。"""
    now = utcnow()
    empty = {
        "generated_at": local_str(now),
        "stats": {
            "running_experiments": 0,
            "active_goals": 0,
            "slots_total": 0,
            "slots_used": 0,
            "pending_questions": 0,
            "failed_recent": 0,
        },
        "goals": [],
        "recent_failures": [],
    }
    if user.firm_id is None:
        return empty
    projects = proj_svc.visible_projects(db, user)
    if not projects:
        return empty
    project_map: dict[int, Project] = {p.id: p for p in projects}
    project_ids = list(project_map.keys())

    goals = list(db.scalars(
        select(Goal)
        .where(Goal.project_id.in_(project_ids), Goal.archived_at.is_(None))
        .order_by(Goal.id)
    ).all())
    if not goals:
        return empty
    goal_ids = [g.id for g in goals]

    live_rows = list(db.scalars(
        select(Experiment)
        .where(Experiment.goal_id.in_(goal_ids), Experiment.state == "running")
        .order_by(Experiment.goal_id, Experiment.slot, Experiment.serial)
    ).all())
    live_by_goal: dict[int, list[Experiment]] = {}
    used_slots_by_goal: dict[int, set[int]] = {}
    for e in live_rows:
        live_by_goal.setdefault(e.goal_id, []).append(e)
        used_slots_by_goal.setdefault(e.goal_id, set()).add(int(e.slot or 0))

    env_ids = {e.env_id for e in live_rows if e.env_id}
    env_names: dict[int, str] = {}
    if env_ids:
        for env in db.scalars(select(TrainingEnv).where(TrainingEnv.id.in_(env_ids))).all():
            env_names[env.id] = env.name or ""

    out_goals: list[dict] = []
    slots_total = 0
    slots_used = 0
    pending_questions = 0
    for g in goals:
        live = live_by_goal.get(g.id, [])
        state = controls.effective_state(g.id, g.state or "")
        if state not in ACTIVE_GOAL_STATES and not live:
            continue
        project = project_map.get(g.project_id)
        slots = list(g.slots or [])
        used_slots = used_slots_by_goal.get(g.id, set())
        slots_total += len(slots)
        slots_used += len(used_slots)
        pending = bool(isinstance(g.pending_question, dict) and g.pending_question.get("questions"))
        if pending:
            pending_questions += 1
        exps = [_exp_summary(g, e, env_names, now) for e in sorted(live, key=lambda e: (e.slot, e.serial))]
        out_goals.append({
            "id": g.id,
            "name": g.name or f"目标 #{g.id}",
            "state": state,
            "project_id": g.project_id,
            "project_name": project.name if project else "",
            "metric_names": metric_names(g),
            "best": _metric_primary(g, g.best),
            "target": g.target,
            "slots_total": len(slots),
            "slots_used": len(used_slots),
            "live_count": len(exps),
            "pending_question": pending,
            "mine": bool(project is not None and project.owner_id == user.id),
            "held_slots": len(g.held or []),
            "experiments": exps,
        })

    failures: list[dict] = []
    fail_since = now - timedelta(hours=FAILURE_WINDOW_HOURS)
    failed_rows = list(db.scalars(
        select(Experiment)
        .where(
            Experiment.goal_id.in_(goal_ids),
            Experiment.state != "running",
            Experiment.result.like("%失败%"),
            Experiment.finished_at.is_not(None),
            Experiment.finished_at >= fail_since,
        )
        .order_by(Experiment.finished_at.desc())
        .limit(RECENT_FAILURES_LIMIT)
    ).all())
    goal_by_id = {g.id: g for g in goals}
    for e in failed_rows:
        g = goal_by_id.get(e.goal_id)
        if g is None:
            continue
        item = _exp_summary(g, e, env_names, now)
        item["goal_name"] = g.name or ""
        failures.append(item)

    stats = {
        "running_experiments": len(live_rows),
        "active_goals": len(out_goals),
        "slots_total": slots_total,
        "slots_used": slots_used,
        "pending_questions": pending_questions,
        "failed_recent": len(failures),
    }
    return {
        "generated_at": local_str(now),
        "stats": stats,
        "goals": out_goals,
        "recent_failures": failures,
    }