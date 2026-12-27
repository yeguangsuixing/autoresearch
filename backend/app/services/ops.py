"""运维平台服务：后台动作审计事件（OpsEvent）的记录、查询与运维总览。

事件写入不主动提交事务：调用方在自己的事务中提交，保证与业务动作原子落库；
后台线程没有可用会话时使用 ``record_event_standalone`` 独立提交。
"""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db.base import local_str, utcnow
from app.models import DataBreedingTask, Experiment, Goal, OpsEvent, Project

log = logging.getLogger("orbit")

# 进程启动时间（Unix 时间戳）：用于运维总览展示运行时长
PROCESS_STARTED_AT = time.time()

EVENT_CATEGORIES = [
    {"key": "strategy", "label": "战略与规划"},
    {"key": "dispatch", "label": "派发与调度"},
    {"key": "experiment", "label": "实验执行"},
    {"key": "evaluation", "label": "评估与总结"},
    {"key": "breeding", "label": "数据繁衍"},
    {"key": "chat", "label": "对话与待办"},
    {"key": "system", "label": "系统与存储"},
]
EVENT_STATUSES = [
    {"key": "ok", "label": "成功"},
    {"key": "error", "label": "失败"},
    {"key": "info", "label": "信息"},
]
ACTOR_LABELS = {
    "system": "系统",
    "scheduler": "调度器",
    "coordinator": "协调者",
    "model_expert": "模型训练专家",
    "user": "用户",
}

_CATEGORY_LABELS = {item["key"]: item["label"] for item in EVENT_CATEGORIES}
_STATUS_LABELS = {item["key"]: item["label"] for item in EVENT_STATUSES}
_MAX_SUMMARY = 500
_MAX_ACTION = 80


def _json_safe(value):
    """把任意值转换为可 JSON 序列化的结构；非基本类型回退为 str。"""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return str(value)
        return value
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    return str(value)


def _clean_detail(detail) -> dict:
    if detail is None:
        return {}
    if isinstance(detail, dict):
        return _json_safe(detail)
    return {"value": _json_safe(detail)}


def record_event(
    db: Session,
    *,
    category: str,
    action: str,
    summary: str,
    status: str = "ok",
    actor: str = "system",
    firm_id: int | None = None,
    project_id: int | None = None,
    goal_id: int | None = None,
    detail: dict | None = None,
) -> OpsEvent | None:
    """向当前会话追加一条运维事件（不提交）；任何异常只记日志，不影响主流程。"""
    try:
        cat = str(category or "").strip()
        if cat not in _CATEGORY_LABELS:
            cat = "system"
        st = str(status or "").strip()
        if st not in _STATUS_LABELS:
            st = "ok"
        act = str(actor or "").strip()
        if act not in ACTOR_LABELS:
            act = "system"
        act_name = str(action or "")[:_MAX_ACTION]
        text = str(summary or "")[:_MAX_SUMMARY]
        # 尽量补全企业 / 项目归属，便于按租户过滤；失败时保持原值
        try:
            if goal_id is not None and (firm_id is None or project_id is None):
                goal = db.get(Goal, goal_id)
                if goal is not None:
                    if firm_id is None:
                        firm_id = goal.firm_id
                    if project_id is None:
                        project_id = goal.project_id
            if project_id is not None and firm_id is None:
                project = db.get(Project, project_id)
                if project is not None:
                    firm_id = project.firm_id
        except Exception:  # noqa: BLE001 归属推断失败不影响事件写入
            pass
        event = OpsEvent(
            firm_id=firm_id,
            project_id=project_id,
            goal_id=goal_id,
            category=cat,
            action=act_name,
            actor=act,
            status=st,
            summary=text,
            detail=_clean_detail(detail),
        )
        db.add(event)
        return event
    except Exception:  # noqa: BLE001 运维事件失败不能阻断业务
        log.warning("record ops event failed: %s/%s", category, action, exc_info=True)
        return None


def record_event_standalone(session_factory, **kwargs) -> None:
    """在独立会话中记录并提交一条事件（用于没有可用 db 的后台线程）；异常只记日志。"""
    try:
        with session_factory() as db:
            record_event(db, **kwargs)
            db.commit()
    except Exception:  # noqa: BLE001
        log.warning("record standalone ops event failed: %s", kwargs.get("action"), exc_info=True)


def record_event_detached(db: Session, **kwargs) -> None:
    """在当前会话之外用独立会话提交事件（当前会话随后可能回滚时使用）；异常只记日志。"""
    try:
        bind = db.get_bind()
        with Session(bind=bind, autoflush=False, expire_on_commit=False) as db2:
            record_event(db2, **kwargs)
            db2.commit()
    except Exception:  # noqa: BLE001
        log.warning("record detached ops event failed: %s", kwargs.get("action"), exc_info=True)


def _is_platform_admin(user) -> bool:
    return getattr(user, "role", None) == "platform_admin"


def require_ops_admin(user) -> None:
    """运维平台仅允许平台管理员与企业管理员访问。"""
    if getattr(user, "role", None) in ("platform_admin", "firm_admin"):
        return
    if getattr(user, "is_platform_admin", False) or getattr(user, "is_admin", False):
        return
    raise HTTPException(status_code=403, detail="需要管理员权限")


def _scope_condition(model, user):
    """平台管理员可查看全部；企业管理员仅可查看本企业数据。"""
    if _is_platform_admin(user):
        return None
    return model.firm_id == getattr(user, "firm_id", None)


def _filter_value(value, allowed: dict, label: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
    key = str(value)
    if key not in allowed:
        raise HTTPException(status_code=422, detail=f"未知{label}")
    return key


def _name_maps(db: Session, rows) -> tuple[dict[int, str], dict[int, str]]:
    project_ids = sorted({r.project_id for r in rows if r.project_id is not None})
    goal_ids = sorted({r.goal_id for r in rows if r.goal_id is not None})
    project_names: dict[int, str] = {}
    goal_names: dict[int, str] = {}
    try:
        if project_ids:
            project_names = {
                pid: name for pid, name in db.execute(
                    select(Project.id, Project.name).where(Project.id.in_(project_ids))
                ).all()
            }
        if goal_ids:
            goal_names = {
                gid: name for gid, name in db.execute(
                    select(Goal.id, Goal.name).where(Goal.id.in_(goal_ids))
                ).all()
            }
    except Exception:  # noqa: BLE001 名称查询失败不影响事件列表
        log.warning("ops event name lookup failed", exc_info=True)
    return project_names, goal_names


def _event_item(row: OpsEvent, project_names: dict[int, str], goal_names: dict[int, str]) -> dict:
    detail = row.detail if isinstance(row.detail, dict) else {}
    return {
        "id": row.id,
        "firm_id": row.firm_id,
        "project_id": row.project_id,
        "goal_id": row.goal_id,
        "project_name": project_names.get(row.project_id, "") if row.project_id is not None else "",
        "goal_name": goal_names.get(row.goal_id, "") if row.goal_id is not None else "",
        "category": row.category,
        "category_label": _CATEGORY_LABELS.get(row.category, row.category),
        "action": row.action,
        "actor": row.actor,
        "actor_label": ACTOR_LABELS.get(row.actor, row.actor),
        "status": row.status,
        "status_label": _STATUS_LABELS.get(row.status, row.status),
        "summary": row.summary,
        "detail": detail,
        "created_at": local_str(row.created_at),
    }


def _event_items(db: Session, rows: list[OpsEvent]) -> list[dict]:
    project_names, goal_names = _name_maps(db, rows)
    return [_event_item(row, project_names, goal_names) for row in rows]


def list_events(
    db: Session,
    user,
    *,
    category: str | None = None,
    status: str | None = None,
    project_id: int | None = None,
    goal_id: int | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """运维事件列表：按租户隔离，支持类别 / 状态 / 项目 / 目标 / 关键字过滤与分页。"""
    category = _filter_value(category, _CATEGORY_LABELS, "类别")
    status = _filter_value(status, _STATUS_LABELS, "状态")
    conds = []
    scope = _scope_condition(OpsEvent, user)
    if scope is not None:
        conds.append(scope)
    if category:
        conds.append(OpsEvent.category == category)
    if status:
        conds.append(OpsEvent.status == status)
    if project_id is not None:
        conds.append(OpsEvent.project_id == project_id)
    if goal_id is not None:
        conds.append(OpsEvent.goal_id == goal_id)
    keyword = (q or "").strip() if isinstance(q, str) else ""
    if keyword:
        pattern = f"%{keyword[:200]}%"
        conds.append(or_(OpsEvent.summary.ilike(pattern), OpsEvent.action.ilike(pattern)))
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 50
    try:
        offset = int(offset)
    except (TypeError, ValueError):
        offset = 0
    limit = max(1, min(200, limit))
    offset = max(0, offset)
    total = int(db.scalar(select(func.count()).select_from(OpsEvent).where(*conds)) or 0)
    rows = list(
        db.scalars(
            select(OpsEvent).where(*conds).order_by(OpsEvent.id.desc()).limit(limit).offset(offset)
        ).all()
    )
    items = _event_items(db, rows)
    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "categories": EVENT_CATEGORIES,
        "statuses": EVENT_STATUSES,
    }


def _active_chat_jobs(db: Session) -> list[dict]:
    """当前内存中正在执行的后台对话回合（尽力而为，内部结构变化时不失败）。"""
    jobs: list[dict] = []
    try:
        from app.services import chat_runtime

        keys = list(chat_runtime.hub.active_keys())
    except Exception:  # noqa: BLE001
        return []
    for key in keys:
        try:
            kind_raw, ident = key[0], key[1]
            if kind_raw == "director":
                kind = "director"
                label = f"项目 #{ident} 模型训练专家"
                try:
                    project = db.get(Project, ident)
                    if project is not None:
                        label = f"项目「{project.name}」模型训练专家"
                except Exception:  # noqa: BLE001
                    pass
            elif kind_raw == "coordinator":
                kind = "goal_chat"
                label = f"目标 #{ident} 协调者"
                try:
                    goal = db.get(Goal, ident)
                    if goal is not None:
                        label = f"目标「{goal.name}」协调者"
                except Exception:  # noqa: BLE001
                    pass
            else:
                kind = str(kind_raw)
                label = f"{kind_raw} #{ident}"
            jobs.append({"kind": kind, "key": str(key), "label": label})
        except Exception:  # noqa: BLE001
            continue
    return jobs


def _strategy_jobs(db: Session, user) -> list[dict]:
    """研究战略后台任务状态（读取 research_director._strategy_jobs，尽力而为）。"""
    jobs: list[dict] = []
    try:
        from app.services import research_director

        lock = getattr(research_director, "_strategy_jobs_lock", None)
        store = getattr(research_director, "_strategy_jobs", None)
        if store is None:
            return []
        if lock is not None:
            with lock:
                items = [(k, dict(v)) for k, v in store.items()]
        else:
            items = [(k, dict(v)) for k, v in list(store.items())]
        now_ts = time.time()
        firm_scoped = not _is_platform_admin(user)
        firm_id = getattr(user, "firm_id", None)
        for key, job in items:
            try:
                pid, gid = key
            except (TypeError, ValueError):
                continue
            if firm_scoped:
                try:
                    project = db.get(Project, pid)
                    if project is None or project.firm_id != firm_id:
                        continue
                except Exception:  # noqa: BLE001
                    continue
            running = not job.get("done")
            started = float(job.get("started_at") or 0.0)
            seconds = (now_ts - started) if running else float(job.get("duration") or 0.0)
            jobs.append({
                "kind": "strategy",
                "project_id": pid,
                "goal_id": gid,
                "running": running,
                "elapsed_seconds": int(max(0.0, seconds)),
            })
    except Exception:  # noqa: BLE001
        return []
    return jobs


def _scheduler_items(scheduler) -> list[dict]:
    """统一后台调度的任务状态快照（尽力而为：调度未装配或异常时返回空列表）。"""
    if scheduler is None:
        return []
    try:
        return [dict(item) for item in scheduler.status()]
    except Exception:  # noqa: BLE001
        return []


def ops_overview(db: Session, user, settings=None, scheduler=None) -> dict:
    """运维平台总览：运行中任务计数、24 小时事件统计、最近事件 / 错误、服务与后台任务状态。"""
    now = utcnow()
    cutoff = now - timedelta(hours=24)

    def _count(model, *where) -> int:
        conds = list(where)
        scope = _scope_condition(model, user)
        if scope is not None:
            conds.append(scope)
        return int(db.scalar(select(func.count()).select_from(model).where(*conds)) or 0)

    running_experiments = _count(Experiment, Experiment.state == "running")
    active_goals = _count(Goal, Goal.state.in_(("研究中", "干预中", "已暂停")))
    running_breeding = _count(DataBreedingTask, DataBreedingTask.status.in_(("pending", "running")))

    event_conds = [OpsEvent.created_at >= cutoff]
    scope = _scope_condition(OpsEvent, user)
    if scope is not None:
        event_conds.append(scope)
    events_24h = int(db.scalar(select(func.count()).select_from(OpsEvent).where(*event_conds)) or 0)
    status_rows = db.execute(
        select(OpsEvent.status, func.count()).where(*event_conds).group_by(OpsEvent.status)
    ).all()
    status_counts = {str(st): int(cnt) for st, cnt in status_rows}
    category_rows = db.execute(
        select(OpsEvent.category, OpsEvent.status, func.count())
        .where(*event_conds)
        .group_by(OpsEvent.category, OpsEvent.status)
    ).all()
    cat_counts: dict[str, dict[str, int]] = {}
    for cat, st, cnt in category_rows:
        item = cat_counts.setdefault(cat, {"count_24h": 0, "error_count_24h": 0})
        item["count_24h"] += int(cnt)
        if st == "error":
            item["error_count_24h"] += int(cnt)
    categories = [
        {
            **item,
            "count_24h": cat_counts.get(item["key"], {}).get("count_24h", 0),
            "error_count_24h": cat_counts.get(item["key"], {}).get("error_count_24h", 0),
        }
        for item in EVENT_CATEGORIES
    ]

    def _recent(status: str | None, limit: int = 10) -> list[OpsEvent]:
        conds = []
        sc = _scope_condition(OpsEvent, user)
        if sc is not None:
            conds.append(sc)
        if status:
            conds.append(OpsEvent.status == status)
        return list(
            db.scalars(select(OpsEvent).where(*conds).order_by(OpsEvent.id.desc()).limit(limit)).all()
        )

    recent_errors = _event_items(db, _recent("error", 10))
    recent_events = _event_items(db, _recent(None, 10))

    chat_jobs = _active_chat_jobs(db)
    background_jobs = chat_jobs + _strategy_jobs(db, user)

    started_local = local_str(datetime.fromtimestamp(PROCESS_STARTED_AT, timezone.utc).replace(tzinfo=None))
    server = {
        "started_at": started_local,
        "uptime_seconds": int(max(0.0, time.time() - PROCESS_STARTED_AT)),
        "generated_at": local_str(now),
        "tick_seconds": float(settings.sim_tick_seconds) if settings is not None else None,
        "sim_autostart": bool(settings.sim_autostart) if settings is not None else None,
    }

    return {
        "counts": {
            "running_experiments": running_experiments,
            "active_goals": active_goals,
            "running_breeding": running_breeding,
            "events_24h": events_24h,
            "errors_24h": status_counts.get("error", 0),
            "ok_24h": status_counts.get("ok", 0),
            "info_24h": status_counts.get("info", 0),
        },
        "categories": categories,
        "recent_errors": recent_errors,
        "recent_events": recent_events,
        "server": server,
        "scheduler": _scheduler_items(scheduler),
        "background_jobs": background_jobs,
        "active_jobs": chat_jobs,
        "statuses": EVENT_STATUSES,
        "actors": ACTOR_LABELS,
    }
