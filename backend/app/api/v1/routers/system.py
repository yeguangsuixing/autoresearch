"""构建信息、模拟 tick、监控与总览（/meta/build、/sim/tick、/monitor/*、/overview）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    Goal,
    OpsEvent,
    User,
)
from app.services import projects as proj_svc
from app.services.metric_schema import goal_task_type, task_type_label
from app.services.sim import desc, experiment_to_dto, goal_effective_concurrency, goal_gpu_count, metric_names

router = APIRouter()


# ---------- sessions CRUD ----------


@router.get("/meta/build", include_in_schema=False)
def meta_build(request: Request):
    """前端构建标识 + 桌面端版本策略。

    前端每 30 秒比对 build，变化时提示刷新（不自动打断页面）；
    桌面端比对内置界面 build 与自身版本，决定回退服务器界面或提示升级。
    """
    from app.services.build_info import meta_payload

    settings = getattr(request.app.state, "settings", None)
    dist = getattr(settings, "frontend_dist", "") or None
    return meta_payload(dist, settings, base_url=str(request.base_url))


@router.post("/sim/tick")
def sim_tick(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.firm_id is None:
        return {"changed": []}
    from app.services.goals import run_tick

    changed = run_tick(
        db,
        user.firm_id,
        settings=request.app.state.settings,
        transport=getattr(request.app.state, "llm_transport", None),
    )
    return {"changed": changed}


@router.get("/monitor/health")
def monitor_health():
    """桌面端连接诊断用（无需登录）：服务可达性、版本与服务器时间。"""
    from app.db.base import local_str, utcnow
    from app.services.build_info import API_VERSION

    return {
        "ok": True,
        "service": "orbit-backend",
        "api_version": API_VERSION,
        "time": local_str(utcnow()),
        "server_time_utc": utcnow().isoformat() + "Z",
    }


@router.get("/monitor/active")
def monitor_active(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """桌面端实验监控小窗/托盘轮询：活跃目标、运行中实验、槽位占用与近期失败实验。"""
    from app.services import desktop_monitor

    return desktop_monitor.active_monitor(db, user)


@router.get("/overview")
def overview(scope: str = "all", user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.models import Experiment
    from app.services import controls

    if user.firm_id is None:
        return {"stats": {"live_experiments": 0, "goals": 0, "hist_experiments": 0, "achieved": 0}, "goals": []}
    projects = proj_svc.visible_projects(db, user)
    if scope == "mine":
        projects = [p for p in projects if p.owner_id == user.id]
    elif scope == "shared":
        projects = [p for p in projects if p.share]
    out = []
    totals = {"live_experiments": 0, "goals": 0, "hist_experiments": 0, "achieved": 0}

    def _chunks(items: list, size: int = 500):
        for i in range(0, len(items), size):
            yield items[i:i + size]

    # Batch-load goals and experiments to avoid N+1 queries; keep project order
    # (visible_projects order) and within each project Goal.id order.
    goals_by_project: dict[int, list[Goal]] = {}
    all_goals: list[Goal] = []
    for chunk in _chunks([p.id for p in projects]):
        for g in db.scalars(select(Goal).where(Goal.project_id.in_(chunk)).order_by(Goal.id)).all():
            goals_by_project.setdefault(g.project_id, []).append(g)
            all_goals.append(g)

    exps_by_goal: dict[int, list[Experiment]] = {}
    for chunk in _chunks([g.id for g in all_goals]):
        for e in db.scalars(
            select(Experiment).where(Experiment.goal_id.in_(chunk)).order_by(Experiment.goal_id, Experiment.serial)
        ).all():
            exps_by_goal.setdefault(e.goal_id, []).append(e)

    for p in projects:
        goals = goals_by_project.get(p.id, [])
        for g in goals:
            exps = exps_by_goal.get(g.id, [])
            by_serial = {e.serial: e for e in exps}
            live = [e for e in exps if e.state == "running"]
            hist = [e for e in exps if e.state != "running"]
            totals["live_experiments"] += len(live)
            totals["goals"] += 1
            totals["hist_experiments"] += len(hist)
            totals["achieved"] += 1 if g.state == "已达成" else 0
            out.append({
                "id": g.id, "name": g.name, "state": controls.effective_state(g.id, g.state), "project_id": p.id, "project_name": p.name,
                "domain": p.domain, "metric_names": metric_names(g), "target": g.target, "desc": desc(g),
                "conditions": g.conditions or [],
                "task_type": goal_task_type(g), "task_type_label": task_type_label(goal_task_type(g)),
                "best": g.best, "top": g.top, "version": g.version, "n": g.n, "slots": g.slots,
                "gpus_per_experiment": goal_gpu_count(g),
                "execution_mode": "executor" if str(getattr(g, "execution_mode", "") or "") == "executor" else "platform",
                "effective_concurrency": goal_effective_concurrency(g),
                "tests": g.tests, "guide": g.guide or "", "held": g.held or [], "from_goal_id": g.from_goal_id,
                "owner_id": p.owner_id, "owner_name": p.owner.name if p.owner else "", "mine": p.owner_id == user.id,
                "share": p.share, "firm_id": p.firm_id, "hist_count": len(hist), "live_count": len(live),
                "refresh_count": len([e for e in hist if e.result == "刷新最佳"]),
                "live": [experiment_to_dto(g, e, by_serial) for e in sorted(live, key=lambda e: e.slot)],
                "trend": [{
                    "serial": e.serial, "metrics": e.metrics, "test_metrics": e.test_metrics,
                    "mode": "real" if e.env_id else "sim", "env_id": e.env_id,
                } for e in hist if e.metrics][-60:],
            })
    return {"stats": totals, "goals": out}


class ClientErrorBody(BaseModel):
    """前端运行时错误上报（窗口 unhandledrejection / error 或接口 5xx）：只记运维事件，便于错误热点聚合。"""

    message: str = ""
    source: str = ""
    path: str = ""
    stack: str = ""
    status: int | None = None
    url: str = ""


@router.post("/client-errors")
def report_client_error(body: ClientErrorBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """记录一条前端运行时错误到运维事件（category=system, action=client.error）；同窗口内同错误去重节流。"""
    from app.services import ops as ops_svc

    message = str(body.message or "").strip()[:300] or "未知前端错误"
    source = str(body.source or "").strip()[:40] or "error"
    path = str(body.path or "").strip()[:200]
    url = str(body.url or "").strip()[:300]
    stack = str(body.stack or "").strip()[:1000]
    recent = db.scalar(
        select(OpsEvent.id)
        .where(
            OpsEvent.firm_id == user.firm_id,
            OpsEvent.category == "system",
            OpsEvent.action == "client.error",
            OpsEvent.summary.like(f"%{message[:80]}%"),
        )
        .order_by(OpsEvent.id.desc())
        .limit(1)
    )
    recorded = False
    if recent is None:
        recorded = ops_svc.record_event(
            db, category="system", action="client.error", actor="user",
            status="error", firm_id=user.firm_id,
            summary=f"前端错误 · {source} · {path or '/'} · {message[:120]}",
            detail={"message": message, "source": source, "path": path, "status": body.status,
                    "url": url, "stack": stack, "user_id": user.id},
        ) is not None
        db.commit()
    return {"ok": True, "recorded": recorded}
