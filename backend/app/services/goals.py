import copy

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.events import bus
from app.models import AgentConfig, AgentRun, AuditLog, Experiment, Goal, Project, ProjectConfigVersion, User
from app.services import projects as proj
from app.services import prompts
from app.services.locks import with_goal_lock
from app.services.sim import IDEAS, desc, experiment_to_dto, fill_goal, metric_names, tick_goal


def get_goal_or_404(db: Session, user: User, goal_id: int) -> Goal:
    goal = db.get(Goal, goal_id)
    if not goal:
        raise HTTPException(status_code=404, detail="目标不存在")
    project = db.get(Project, goal.project_id)
    if not project or not proj.can_view(user, project):
        raise HTTPException(status_code=404, detail="目标不存在或不可见")
    return goal


def get_owned_goal(db: Session, user: User, goal_id: int) -> Goal:
    goal = get_goal_or_404(db, user, goal_id)
    if goal.project.owner_id != user.id:
        raise HTTPException(status_code=403, detail="仅项目创建者可执行此操作")
    return goal


def _exps(db: Session, goal: Goal) -> list[Experiment]:
    return db.scalars(select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)).all()


def _log(goal: Goal, text: str) -> None:
    log = list(goal.log or [])
    log.insert(0, text)
    goal.log = log


def _publish(firm_id: int, kind: str, goal_id: int, extra: dict | None = None) -> None:
    bus.publish(firm_id, {"type": kind, "goal_id": goal_id, **(extra or {})})


@with_goal_lock
def create_goal(db: Session, user: User, payload: dict, from_goal_id: int | None = None, *, settings=None, transport=None) -> Goal:
    if user.firm_id is None:
        raise HTTPException(status_code=403, detail="平台管理员不能创建目标")
    previous = None
    if from_goal_id is not None:
        previous = get_owned_goal(db, user, from_goal_id)
        if previous.state != "干预中":
            raise HTTPException(status_code=409, detail="请先全部停止并锁定实验后再修订目标")
        project = previous.project
    else:
        project = proj.get_owned_project(db, user, int(payload.get("project_id", 0)))
    ver = proj.current_version(db, project)
    name = str(payload.get("name", "")).strip()
    if not name:
        raise HTTPException(status_code=422, detail="目标名称不能为空")
    raw_target = payload.get("target")
    if not isinstance(raw_target, (list, tuple)) or len(raw_target) != 3:
        raise HTTPException(status_code=422, detail="目标指标格式错误")
    target: list = []
    for i, t in enumerate(raw_target):
        if t is None or t == "":
            target.append(None)
        else:
            try:
                val = float(t)
            except Exception:
                raise HTTPException(status_code=422, detail="目标值必须是数字")
            if val < 0:
                raise HTTPException(status_code=422, detail="目标值不能为负")
            target.append(val)
    if all(t is None for t in target):
        raise HTTPException(status_code=422, detail="请至少选择一个目标指标")
    if any(t is not None and i not in project.metric_keys for i, t in enumerate(target)):
        raise HTTPException(status_code=422, detail="目标指标必须在项目已定义指标中")
    selected_tests = payload.get("tests")
    if not isinstance(selected_tests, list) or not selected_tests:
        raise HTTPException(status_code=422, detail="请至少选择一个独立测试集")
    tests = []
    for st in selected_tests:
        if isinstance(st, str):
            found = next((t for t in ver.tests if t[0] == st), None)
        elif isinstance(st, (list, tuple)) and len(st) >= 1:
            found = next((t for t in ver.tests if t[0] == st[0] and (len(st) < 2 or t[1] == st[1])), None)
        else:
            found = None
        if not found:
            raise HTTPException(status_code=422, detail="所选测试集不在项目当前版本中")
        tests.append(copy.deepcopy(found))
    slots = payload.get("slots")
    if slots:
        if not isinstance(slots, list) or len(slots) > 50:
            raise HTTPException(status_code=422, detail="GPU 槽位配置错误")
        for d in slots:
            if not isinstance(d, str) or not d.startswith("GPU ") or not d[4:].isdigit():
                raise HTTPException(status_code=422, detail="设备槽位格式应为 GPU 编号")
        n = len(slots)
        slots = list(slots)
    else:
        slots = None
        try:
            n = int(payload.get("concurrency", 4))
        except Exception:
            raise HTTPException(status_code=422, detail="并发数必须是整数")
        if n < 1 or n > 50:
            raise HTTPException(status_code=422, detail="并发数需在 1–50 之间")
    ctx = {
        "项目": project.name, "项目档案": ver.info, "目标": name, "指标": metric_names(project), "阈值": target,
        "当前基线": project.base_metrics, "测试": tests, "并发": n, "设备": slots, "数据版本": f"D{ver.dataset.get('ver', 1)}",
    }
    fallback_brief = prompts.build_prompt(db, user.id, 2, ctx)
    brief, brief_run = "", None
    use_model = settings is not None and agent_svc_roles_enabled(settings)
    if use_model:
        from app.providers.llm import LLMError
        from app.services import agent as agent_svc

        # 目标定义助手（真实模型）在写库前生成简报，避免模型调用期间占用数据库写事务；
        # 调用失败直接报错（502 + 具体原因），不再降级为模板文本
        try:
            brief, brief_run = agent_svc.generate_goal_brief(db, user, ctx, settings=settings, transport=transport)
        except LLMError as exc:
            raise HTTPException(status_code=502, detail=f"Agent 调用失败（目标简报）：{exc.message}")
    final_brief = brief if use_model else fallback_brief
    goal = Goal(
        firm_id=project.firm_id, project_id=project.id, config_version_id=ver.id,
        version=(previous.version + 1 if previous else 1), name=name, target=target, n=n, slots=slots,
        tests=copy.deepcopy(tests), dataset=copy.deepcopy(ver.dataset), state="待开始",
        best=list(project.base_metrics), top=0, serial=0, log=[], guide=(previous.guide if previous else ""),
        held=[], from_goal_id=(previous.id if previous else None), brief=final_brief,
    )
    db.add(goal)
    db.flush()
    if brief_run is not None:
        db.add(AgentRun(firm_id=goal.firm_id, goal_id=goal.id, user_id=user.id, **brief_run))
    if previous:
        previous.state = "已修订"
        _log(previous, "已创建修订目标")
        goal.version = previous.version + 1
    _log(goal, "创建目标（待开始）")
    db.add(AuditLog(firm_id=project.firm_id, user_id=user.id, action="goal.create" if not previous else "goal.revise",
                    detail={"goal_id": goal.id, "project_id": project.id, "target": target, "slots": slots, "from": from_goal_id}))
    db.commit()
    db.refresh(goal)
    _publish(project.firm_id, "goal.updated", goal.id)
    return goal


def agent_svc_roles_enabled(settings) -> bool:
    from app.services import agent as agent_svc

    return agent_svc.agent_roles_enabled(settings)


def _transition_error(goal: Goal, action: str) -> HTTPException:
    return HTTPException(status_code=409, detail=f"目标当前状态为「{goal.state}」，不能执行「{action}」")


@with_goal_lock
def start_goal(db: Session, user: User, goal_id: int, *, settings=None, transport=None) -> Goal:
    goal = get_owned_goal(db, user, goal_id)
    if goal.state != "待开始":
        raise _transition_error(goal, "开始研究")
    if not db.scalar(select(AgentConfig).where(AgentConfig.user_id == user.id)):
        raise HTTPException(status_code=409, detail="AGENT_NOT_CONFIGURED: 请先完成个人 Agent 设置")
    goal.state = "研究中"
    _log(goal, "开始研究")
    add_file = fill_goal(db, goal, settings=settings, transport=transport, raise_on_agent_error=True)
    db.add(AuditLog(firm_id=goal.firm_id, user_id=user.id, action="goal.start", detail={"goal_id": goal.id, "dispatched": add_file}))
    db.commit()
    db.refresh(goal)
    _publish(goal.firm_id, "goal.updated", goal.id)
    return goal


@with_goal_lock
def pause_goal(db: Session, user: User, goal_id: int) -> Goal:
    goal = get_owned_goal(db, user, goal_id)
    if goal.state != "研究中":
        raise _transition_error(goal, "暂停派发")
    goal.state = "已暂停"
    _log(goal, "暂停派发新实验（在途实验继续完成）")
    db.commit()
    _publish(goal.firm_id, "goal.updated", goal.id)
    return goal


@with_goal_lock
def resume_goal(db: Session, user: User, goal_id: int, *, settings=None, transport=None) -> Goal:
    goal = get_owned_goal(db, user, goal_id)
    if goal.state != "已暂停":
        raise _transition_error(goal, "恢复研究")
    if goal.held:
        raise HTTPException(status_code=409, detail="存在冻结槽位，请使用人工干预的恢复派发")
    goal.state = "研究中"
    fill_goal(db, goal, settings=settings, transport=transport, raise_on_agent_error=True)
    _log(goal, "恢复派发")
    db.commit()
    _publish(goal.firm_id, "goal.updated", goal.id)
    return goal


@with_goal_lock
def terminate_goal(db: Session, user: User, goal_id: int) -> Goal:
    from app.db.base import utcnow

    goal = get_owned_goal(db, user, goal_id)
    if goal.state not in ("待开始", "研究中", "已暂停", "干预中"):
        raise _transition_error(goal, "终止")
    exps = _exps(db, goal)
    stopped = 0
    for e in exps:
        if e.state == "running":
            e.state = "interrupted"
            e.result = "中断"
            e.note = "用户终止，结果不完整，不计入最佳"
            e.finished_at = utcnow()
            stopped += 1
    goal.state = "已终止"
    _log(goal, f"用户终止研究并保存中断记录（{stopped} 个在途实验）")
    db.add(AuditLog(firm_id=goal.firm_id, user_id=user.id, action="goal.terminate", detail={"goal_id": goal.id, "stopped": stopped}))
    db.commit()
    _publish(goal.firm_id, "goal.updated", goal.id)
    return goal


@with_goal_lock
def adjust_concurrency(db: Session, user: User, goal_id: int, payload: dict, *, settings=None, transport=None) -> Goal:
    goal = get_owned_goal(db, user, goal_id)
    if goal.held:
        raise HTTPException(status_code=409, detail="冻结槽位存在时不能调整并发，请先处理人工干预")
    if goal.slots:
        raise HTTPException(status_code=409, detail="GPU 目标的并发由每卡槽位固定，不能直接调整")
    if goal.state not in ("待开始", "研究中", "已暂停"):
        raise _transition_error(goal, "调整并发")
    cur = goal.n
    if "n" in payload:
        try:
            new = int(payload["n"])
        except Exception:
            raise HTTPException(status_code=422, detail="并发数必须是整数")
    else:
        try:
            new = cur + int(payload.get("delta", 0))
        except Exception:
            raise HTTPException(status_code=422, detail="并发变化量必须是整数")
    new = max(1, min(50, new))
    if new == cur:
        return goal
    goal.n = new
    _log(goal, f"调整并发 {cur} → {new}")
    if goal.state == "研究中":
        fill_goal(db, goal, settings=settings, transport=transport, raise_on_agent_error=True)
    db.commit()
    _publish(goal.firm_id, "goal.updated", goal.id)
    return goal


@with_goal_lock
def intervene(db: Session, user: User, goal_id: int, payload: dict, *, settings=None, transport=None) -> Goal:
    from app.db.base import utcnow

    goal = get_owned_goal(db, user, goal_id)
    action = payload.get("action")
    if action not in ("guidance", "halt_selected", "halt_all", "resume"):
        raise HTTPException(status_code=422, detail="未知的人工干预动作")
    if goal.state in ("已终止", "已修订", "已达成"):
        raise _transition_error(goal, "人工干预")
    exps = _exps(db, goal)
    running = [e for e in exps if e.state == "running"]
    if action == "guidance":
        guide = str(payload.get("guide", "") or "").strip()
        if not guide:
            raise HTTPException(status_code=422, detail="请填写方向指导")
        goal.guide = guide
        _log(goal, f"人工干预 · 更新指导 · {guide}")
    elif action == "halt_selected":
        ids = payload.get("experiment_ids") or []
        if not isinstance(ids, list):
            raise HTTPException(status_code=422, detail="experiment_ids 格式错误")
        id_set = {int(i) for i in ids}
        targets = [e for e in running if e.id in id_set]
        if not id_set or len(targets) != len(id_set):
            raise HTTPException(status_code=409, detail="请选择仍在执行的实验，如已完成请刷新")
        guide = str(payload.get("guide", "") or "").strip()
        if guide:
            goal.guide = guide
        held = list(goal.held or [])
        for e in targets:
            pct = int(e.t / e.length * 100)
            e.state = "interrupted"
            e.result = "中断"
            e.note = f"人工干预 · 停于 {pct}% · 不计入最佳"
            e.finished_at = utcnow()
            if e.slot not in held:
                held.append(e.slot)
        goal.held = sorted(held)
        if len(goal.held) >= goal.n:
            goal.state = "干预中"
        _log(goal, f"人工干预 · 停止 {'、'.join('#%d' % e.serial for e in targets)} · 冻结槽位 {goal.held}" + (f" · 指导：{guide}" if guide else ""))
        fill_goal(db, goal, settings=settings, transport=transport, raise_on_agent_error=True)
    elif action == "halt_all":
        guide = str(payload.get("guide", "") or "").strip()
        if guide:
            goal.guide = guide
        held = list(goal.held or [])
        for e in running:
            pct = int(e.t / e.length * 100)
            e.state = "interrupted"
            e.result = "中断"
            e.note = f"人工干预 · 停于 {pct}% · 不计入最佳"
            e.finished_at = utcnow()
            if e.slot not in held:
                held.append(e.slot)
        goal.held = sorted(held)
        goal.state = "干预中"
        _log(goal, f"人工干预 · 全部停止并锁定 {len(running)} 个实验 · 冻结槽位 {goal.held}" + (f" · 指导：{guide}" if guide else ""))
    else:  # resume
        if not goal.held:
            raise HTTPException(status_code=409, detail="当前没有冻结槽位")
        project = goal.project
        ver = proj.current_version(db, project)
        goal.dataset = copy.deepcopy(ver.dataset)
        goal.held = []
        goal.state = "研究中"
        _log(goal, f"按当前数据 D{ver.dataset['ver']} 和最新指导释放全部冻结槽位，派发新实验")
        fill_goal(db, goal, settings=settings, transport=transport, raise_on_agent_error=True)
    db.add(AuditLog(firm_id=goal.firm_id, user_id=user.id, action=f"goal.intervene.{action}", detail={"goal_id": goal.id, "held": goal.held, "guide": goal.guide}))
    db.commit()
    db.refresh(goal)
    _publish(goal.firm_id, "goal.updated", goal.id)
    return goal


@with_goal_lock
def run_tick(db: Session, firm_id: int | None = None, *, settings=None, transport=None) -> list[int]:
    changed: list[int] = []
    q = select(Goal).where(Goal.state.in_(["研究中", "已暂停", "干预中", "达标收尾"]))
    if firm_id is not None:
        q = q.where(Goal.firm_id == firm_id)
    goals = db.scalars(q).all()
    for goal in goals:
        if tick_goal(db, goal, settings=settings, transport=transport):
            changed.append(goal.id)
    db.commit()
    for gid in changed:
        g = db.get(Goal, gid)
        _publish(g.firm_id, "goal.updated", g.id)
    return changed


def goal_detail(db: Session, user: User, goal_id: int) -> dict:
    goal = get_goal_or_404(db, user, goal_id)
    project = goal.project
    exps = _exps(db, goal)
    live = [e for e in exps if e.state == "running"]
    hist = [e for e in exps if e.state != "running"]
    by_serial = {e.serial: e for e in exps}
    a = project.domain
    owner = project.owner_id == user.id
    devices: dict[str, dict] = {}
    if goal.slots:
        for d in goal.slots:
            devices.setdefault(d, {"device": d, "slots": 0, "running": 0})
            devices[d]["slots"] += 1
    else:
        devices["CPU"] = {"device": "CPU", "slots": goal.n, "running": 0}
    for e in live:
        devices.setdefault(e.device, {"device": e.device, "slots": 0, "running": 0})
        devices[e.device]["running"] += 1
    trend = [{"serial": e.serial, "metrics": e.metrics, "result": e.result} for e in hist if e.metrics]
    cur_ver = proj.current_version(db, project)
    from app.services.agent import recent_runs, run_dto

    runs = recent_runs(db, goal.id, 5)
    agent_runs = [run_dto(r, owner) for r in runs]
    latest_plan = next((run_dto(r, owner) for r in runs if r.status == "ok"), None)
    return {
        "id": goal.id, "name": goal.name, "project_id": project.id, "project_name": project.name, "domain": a,
        "metric_names": metric_names(project), "labels": metric_names(project), "target": goal.target, "desc": desc(goal),
        "state": goal.state, "n": goal.n, "slots": goal.slots, "tests": goal.tests,
        "dataset": copy.deepcopy(goal.dataset) if owner else {"ver": goal.dataset.get("ver", 1), "rows": [["（共享项目隐藏目录）", "", "", "", 0, ""]]},
        "dataset_version": goal.dataset.get("ver", 1),
        "best": goal.best, "top": goal.top, "top_exp_id": goal.top and by_serial[goal.top].id if goal.top in by_serial else None,
        "serial": goal.serial, "guide": goal.guide or "", "held": goal.held or [],
        "from_goal_id": goal.from_goal_id, "brief": goal.brief if owner else "",
        "version": goal.version,
        "config_version": (db.get(ProjectConfigVersion, goal.config_version_id).version if goal.config_version_id and db.get(ProjectConfigVersion, goal.config_version_id) else 1),
        "config_version_id": goal.config_version_id,
        "owner_name": project.owner.name if project.owner else "", "mine": owner, "share": project.share,
        "live_count": len(live), "hist_count": len(hist), "refresh_count": len([e for e in hist if e.result == "刷新最佳"]),
        "max_concurrency": 50, "device_usage": list(devices.values()),
        "live": [experiment_to_dto(goal, e, by_serial) for e in sorted(live, key=lambda e: e.slot)],
        "trend": trend, "log": (goal.log or [])[:100],
        "can_intervene": owner and goal.state in ("研究中", "已暂停", "干预中"),
        "can_revise": owner and goal.state == "干预中",
        "prompt_snapshot": goal.brief if owner else "",
        "project_tests": cur_ver.tests,
        "project_dataset_version": cur_ver.dataset.get("ver", 1),
        "project_metric_keys": cur_ver.metric_keys,
        "agent_runs": agent_runs,
        "latest_plan": latest_plan,
    }


def graph_data(db: Session, user: User, goal_id: int, mode: str) -> dict:
    from app.services.reports import build_graph

    goal = get_goal_or_404(db, user, goal_id)
    return build_graph(goal, _exps(db, goal), mode)


def experience_data(db: Session, user: User, goal_id: int) -> dict:
    from app.models import KnowledgeEntry

    goal = get_goal_or_404(db, user, goal_id)
    project = goal.project
    a = project.domain
    rows = db.scalars(select(KnowledgeEntry).where(KnowledgeEntry.goal_id == goal.id).order_by(KnowledgeEntry.id.desc()).limit(300)).all()
    exps = _exps(db, goal)
    by_id = {e.id: e for e in exps}
    directions = []
    for k, name in enumerate(IDEAS[a]):
        items = [r for r in rows if r.experiment_id in by_id and by_id[r.experiment_id].kind == k]
        directions.append({
            "kind": k, "name": name, "total": len(items),
            "refresh": len([r for r in items if r.kind == "正向经验"]),
            "failed": len([r for r in items if r.kind == "工程 / 资源经验"]),
            "items": [{"id": r.id, "code": r.code, "kind": r.kind, "content": r.content, "credibility": r.credibility,
                       "exp_id": r.experiment_id, "serial": by_id[r.experiment_id].serial, "result": by_id[r.experiment_id].result,
                       "exp_kind_name": IDEAS[a][by_id[r.experiment_id].kind]} for r in items[:30]],
        })
    protection = []
    for e in exps:
        if e.metrics and e.state != "running":
            children = [c for c in exps if c.parent == e.serial and c.warm]
            if children:
                protection.append({"parent_serial": e.serial, "parent_id": e.id, "used_count": len(children), "protected": True,
                                   "users": [{"id": c.id, "serial": c.serial, "kind_name": IDEAS[a][c.kind]} for c in children[:12]]})
    protection.sort(key=lambda x: -x["used_count"])
    return {
        "directions": directions,
        "entries": [{"id": r.id, "code": r.code, "kind": r.kind, "content": r.content, "credibility": r.credibility,
                     "exp_id": r.experiment_id, "serial": by_id[r.experiment_id].serial,
                     "direction": IDEAS[a][by_id[r.experiment_id].kind]} for r in rows if r.experiment_id in by_id],
        "checkpoint_reuse": protection,
    }


def experiments_list(db: Session, user: User, goal_id: int, status: str | None = None, q: str | None = None, page: int = 1, page_size: int = 20) -> dict:
    goal = get_goal_or_404(db, user, goal_id)
    exps = _exps(db, goal)
    by_serial = {e.serial: e for e in exps}
    items = [e for e in exps if e.state != "running"]
    if status:
        items = [e for e in items if (e.result or "") == status]
    if q:
        ql = q.lower()
        items = [e for e in items if ql in str(e.serial) or ql in (e.note or "").lower() or ql in IDEAS[goal.project.domain][e.kind].lower()]
    items.sort(key=lambda e: e.serial, reverse=True)
    total = len(items)
    page = max(1, page)
    page_size = max(1, min(100, page_size))
    page_items = items[(page - 1) * page_size: page * page_size]
    return {
        "total": total, "page": page, "page_size": page_size,
        "items": [experiment_to_dto(goal, e, by_serial) for e in page_items],
        "live": [experiment_to_dto(goal, e, by_serial) for e in sorted([x for x in exps if x.state == "running"], key=lambda e: e.slot)],
    }
