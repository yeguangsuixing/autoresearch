import contextlib
import copy
import inspect
import logging
import math
import threading
import time
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.events import bus
from app.db.base import local_str
from app.models import (
    AgentConfig,
    AgentRun,
    AuditLog,
    Checkpoint,
    CoordinatorNotice,
    Experiment,
    Goal,
    Project,
    ProjectConfigVersion,
    SubagentSession,
    TrainingEnv,
    User,
)
from app.services import controls, prompts, training_env
from app.services import projects as proj
from app.services.contract import project_contract_blocker
from app.services.locks import goal_lock, with_goal_lock
from app.services.metric_schema import (
    CONDITION_SCOPES,
    MAX_CONDITIONS,
    condition_text,
    evaluate_conditions,
    goal_metric_defs,
    goal_task_type,
    task_type_label,
    test_kind_label,
    version_metric_defs,
    version_task_type,
)
from app.services.sim import (
    IDEAS,
    coordinator_events,
    desc,
    direction_name,
    experiment_to_dto,
    fill_goal,
    is_unstarted,
    metric_names,
    metric_names_for_version,
    pause_for_contract,
    tick_goal,
)
from app.services.test_sets import test_kind, test_parts

log = logging.getLogger("orbit")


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


def _clear_stop_fallback(goal: Goal) -> None:
    """清空停止实验兜底：出现新派发或槽位/目标状态变化后条件不再成立。"""
    goal.stop_fallback_until = None
    goal.stop_fallback_state = None


def _kill_remote_experiment(db: Session, goal: Goal, exp: Experiment, settings=None) -> None:
    """终止 / 中断远端真实实验时，尽力 kill 远端进程组（模拟实验无操作，不抛异常）。"""
    if not getattr(exp, "env_id", None) and not getattr(exp, "remote_dir", None):
        return
    from app.models import TrainingEnv
    from app.services import remote_exec

    try:
        env_id = exp.env_id or (goal.project.env_id if goal.project is not None else None)
        env = db.get(TrainingEnv, env_id) if env_id else None
        if env is None:
            return
        remote_exec.kill_remote_experiment(exp, env, settings=settings)
    except Exception:  # noqa: BLE001 取消失败不影响中断 / 终止流程
        log.exception("kill remote experiment %s failed", getattr(exp, "id", None))


def _normalize_conditions(raw_conditions, project: Project, ver: ProjectConfigVersion, defs: list[dict], task_type: str) -> list[dict]:
    """规范化目标条件（按测试集设定阈值），返回 [{id,metric,metric_label,scope,tests,op,value,unit}]。"""
    if raw_conditions is None:
        raw_conditions = []
    if not isinstance(raw_conditions, list):
        raise HTTPException(status_code=422, detail="目标条件格式错误")
    if not raw_conditions:
        return []
    if task_type not in ("wake_word", "asr"):
        raise HTTPException(status_code=422, detail="当前项目类型不支持按测试集设定目标条件")
    if len(raw_conditions) > MAX_CONDITIONS:
        raise HTTPException(status_code=422, detail=f"目标条件不能超过 {MAX_CONDITIONS} 条")
    by_key = {d["key"]: d for d in defs}
    tests_by_name: dict[str, str] = {}
    for t in (ver.tests or []):
        tests_by_name[test_parts(t)[0]] = test_kind(t)
    out: list[dict] = []
    for idx, item in enumerate(raw_conditions, start=1):
        if not isinstance(item, dict):
            raise HTTPException(status_code=422, detail="目标条件格式错误")
        metric = str(item.get("metric") or "").strip()
        defn = by_key.get(metric)
        if defn is None:
            raise HTTPException(status_code=422, detail="目标条件指标不在项目已定义指标中")
        scope = str(item.get("scope") or "single").strip()
        if scope not in CONDITION_SCOPES:
            raise HTTPException(status_code=422, detail="目标条件统计方式不合法")
        op = str(item.get("op") or defn["direction"]).strip()
        if op != defn["direction"]:
            raise HTTPException(status_code=422, detail="目标条件比较方向与指标方向不一致")
        if scope == "sum" and not defn.get("summable"):
            raise HTTPException(status_code=422, detail="该指标不支持按测试集汇总条件")
        raw_tests = item.get("tests")
        if isinstance(raw_tests, str):
            raw_tests = [raw_tests]
        if not isinstance(raw_tests, list):
            raise HTTPException(status_code=422, detail="目标条件需选择测试集")
        names: list[str] = []
        for name in raw_tests:
            text = str(name or "").strip()
            if text and text not in names:
                names.append(text)
        if scope == "single" and len(names) != 1:
            raise HTTPException(status_code=422, detail="单测试集条件需且仅需选择一个测试集")
        if not names:
            raise HTTPException(status_code=422, detail="目标条件至少需要一个测试集")
        for name in names:
            if name not in tests_by_name:
                raise HTTPException(status_code=422, detail="目标条件引用的测试集不在项目当前版本中")
            if tests_by_name[name] != defn.get("test_kind", ""):
                raise HTTPException(status_code=422, detail="目标条件引用的测试集类型与指标不匹配")
        raw_value = item.get("value")
        if isinstance(raw_value, bool) or raw_value is None or raw_value == "":
            raise HTTPException(status_code=422, detail="目标条件值必须是数字")
        try:
            value = float(raw_value)
        except Exception:
            raise HTTPException(status_code=422, detail="目标条件值必须是数字")
        if not math.isfinite(value):
            raise HTTPException(status_code=422, detail="目标条件值必须是数字")
        if value < 0:
            raise HTTPException(status_code=422, detail="目标条件值不能为负")
        if defn.get("format") == "integer" and not float(value).is_integer():
            raise HTTPException(status_code=422, detail="整数指标的目标条件值必须为整数")
        out.append({
            "id": f"c{idx}", "metric": metric, "metric_label": defn["name"], "scope": scope,
            "tests": names, "op": op, "value": value, "unit": defn.get("unit", ""),
        })
    return out


def _goal_ctx(project: Project, ver: ProjectConfigVersion, *, name: str, target: list, tests: list,
              n: int, slots, conditions: list, task_type: str, base_metrics: list) -> dict:
    """构造目标简报上下文：建档与后台重新生成共用同一套字段，保证两次提示词一致。"""
    baseline = [
        v if isinstance(v, (int, float)) and not isinstance(v, bool) else "未测量（待首个实验）"
        for v in (base_metrics or [])
    ]
    return {
        "项目": project.name, "项目档案": ver.info, "目标": name, "指标": metric_names_for_version(ver, project), "阈值": target,
        "当前基线": baseline, "测试": tests, "并发": n, "设备": slots, "数据版本": f"D{ver.dataset.get('ver', 1)}",
        "项目类型": task_type_label(task_type),
        "目标条件": [condition_text(c) for c in conditions],
        "测试集类型": [{"名称": test_parts(t)[0], "类型": test_kind_label(test_kind(t))} for t in tests],
    }


def _goal_brief_ctx(db: Session, goal: Goal) -> dict:
    """用目标落库时所属的项目版本重建简报上下文（后台线程里调用）。"""
    project = goal.project
    ver = db.get(ProjectConfigVersion, goal.config_version_id) if goal.config_version_id else None
    if ver is None:
        ver = proj.current_version(db, project)
    return _goal_ctx(
        project, ver, name=goal.name, target=list(goal.target or []), tests=list(goal.tests or []),
        n=goal.n, slots=goal.slots, conditions=list(goal.conditions or []),
        task_type=goal_task_type(goal), base_metrics=list(goal.best or project.base_metrics or []),
    )


def goal_brief_async_enabled(settings, transport=None, goal: Goal | None = None) -> bool:
    """是否走「后台生成目标简报」。

    模型关闭（离线 / E2E）一律同步用模板；测试显式注入 MockTransport 时保留原来的
    同步模型调用（便于断言 502 等既有行为）；真实部署 transport 为 None，走异步。
    """
    if settings is None or transport is not None:
        return False
    if goal is not None and goal.state != "待开始":
        return False
    return agent_svc_roles_enabled(settings)


@with_goal_lock
def create_goal(db: Session, user: User, payload: dict, from_goal_id: int | None = None, *, settings=None, transport=None) -> Goal:
    if user.firm_id is None:
        raise HTTPException(status_code=403, detail="平台管理员不能创建目标")
    previous = None
    if from_goal_id is not None:
        previous = get_owned_goal(db, user, from_goal_id)
        _ensure_no_pending(previous)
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
    task_type = version_task_type(ver, project)
    defs = version_metric_defs(ver, project)
    if not isinstance(raw_target, (list, tuple)) or len(raw_target) != len(defs):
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
            if not math.isfinite(val):
                raise HTTPException(status_code=422, detail="目标值必须是数字")
            if val < 0:
                raise HTTPException(status_code=422, detail="目标值不能为负")
            target.append(val)
    conditions = _normalize_conditions(payload.get("conditions"), project, ver, defs, task_type)
    if all(t is None for t in target) and not conditions:
        raise HTTPException(status_code=422, detail="请至少选择一个目标指标或添加目标条件")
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
    # 条件引用的测试集自动并入目标测试集（追加去重，保持项目版本顺序）
    cond_names = {n for c in conditions for n in c["tests"]}
    if cond_names:
        selected_names = {test_parts(t)[0] for t in tests}
        for t in ver.tests:
            tname = test_parts(t)[0]
            if tname in cond_names and tname not in selected_names:
                tests.append(copy.deepcopy(t))
                selected_names.add(tname)
    env = db.get(TrainingEnv, project.env_id) if project.env_id else None
    if env is not None and env.owner_id != project.owner_id:
        env = None
    opts = training_env.resource_options(env)
    slots = payload.get("slots")
    if slots:
        if not isinstance(slots, list):
            raise HTTPException(status_code=422, detail="GPU 槽位配置错误")
        for d in slots:
            if not isinstance(d, str) or not d.startswith("GPU ") or not d[4:].isdigit():
                raise HTTPException(status_code=422, detail="设备槽位格式应为 GPU 编号")
        if env is not None:
            if not opts["probed"] or not opts["has_gpu"]:
                raise HTTPException(status_code=422, detail="运行环境尚未探测到可用 GPU，请先在运行环境页测试连接或改用 CPU 并发")
            gpu_count = len(opts["gpus"])
            for d in slots:
                if int(d[4:]) >= gpu_count:
                    raise HTTPException(status_code=422, detail="所选 GPU 不在运行环境可用 GPU 范围内")
            if len(slots) > opts["slot_max"]:
                raise HTTPException(status_code=422, detail=f"GPU 并发槽位不能超过运行环境上限 {opts['slot_max']}")
        elif len(slots) > 50:
            raise HTTPException(status_code=422, detail="GPU 槽位配置错误")
        n = len(slots)
        slots = list(slots)
    else:
        slots = None
        try:
            n = int(payload.get("concurrency", 4))
        except Exception:
            raise HTTPException(status_code=422, detail="并发数必须是整数")
        if env is not None:
            if n < 1:
                raise HTTPException(status_code=422, detail="并发数需在 1–50 之间")
            if n > opts["cpu_max"]:
                raise HTTPException(status_code=422, detail=f"并发数不能超过运行环境上限 {opts['cpu_max']}")
        elif n < 1 or n > 50:
            raise HTTPException(status_code=422, detail="并发数需在 1–50 之间")
    ctx = _goal_ctx(
        project, ver, name=name, target=target, tests=tests, n=n, slots=slots,
        conditions=conditions, task_type=task_type, base_metrics=project.base_metrics,
    )
    fallback_brief = prompts.build_prompt(db, user.id, 2, ctx)
    brief, brief_run = "", None
    use_model = settings is not None and agent_svc_roles_enabled(settings)
    async_brief = goal_brief_async_enabled(settings, transport)
    if use_model and not async_brief:
        from app.providers.llm import LLMError
        from app.services import agent as agent_svc

        # 目标定义助手（真实模型）在写库前生成简报，避免模型调用期间占用数据库写事务；
        # 调用失败直接报错（502 + 具体原因），不再降级为模板文本。
        # 只有测试注入 transport（MockTransport）或离线模式才走这条同步路径；
        # 真实部署由 generate_goal_brief_async 在后台生成，建目标立即返回。
        try:
            brief, brief_run = agent_svc.generate_goal_brief(db, user, ctx, settings=settings, transport=transport)
        except LLMError as exc:
            raise HTTPException(status_code=502, detail=f"Agent 调用失败（目标简报）：{exc.message}")
    final_brief = brief if (use_model and not async_brief) else fallback_brief
    # 新项目基线为与指标数量等长的 None 列表（未测量）；此处原样继承，保持 best 含 null。
    initial_best = list(project.base_metrics or [])
    if len(initial_best) != len(defs):
        initial_best = (initial_best + [None] * len(defs))[: len(defs)]
    try:
        repeats = int(payload.get("repeats") or 1)
    except Exception:
        raise HTTPException(status_code=422, detail="重复次数必须是整数")
    if repeats < 1 or repeats > 5:
        raise HTTPException(status_code=422, detail="重复次数需在 1–5 之间")
    goal = Goal(
        firm_id=project.firm_id, project_id=project.id, config_version_id=ver.id, repeats=repeats,
        version=(previous.version + 1 if previous else 1), name=name, target=target, n=n, slots=slots,
        conditions=conditions or None,
        tests=copy.deepcopy(tests), dataset=copy.deepcopy(ver.dataset), state="待开始",
        best=initial_best, top=0, serial=0, log=[], guide=(previous.guide if previous else ""),
        held=[], from_goal_id=(previous.id if previous else None), brief=final_brief,
    )
    trace = None
    if isinstance(brief_run, dict):
        brief_run = dict(brief_run)
        trace = brief_run.pop("_llm_trace", None)
    db.add(goal)
    db.flush()
    if trace:
        from app.services import llm_trace as llm_trace_svc

        # 目标行已落库（flush 得到 goal.id）：把同步简报的 LLM 请求事件写入 llm_request_logs
        llm_trace_svc.replay_memory_trace(
            trace, db=db, firm_id=goal.firm_id, scope_type="coordinator", scope_id=goal.id,
            kind="goal_brief", commit=False,
        )
    if brief_run is not None:
        db.add(AgentRun(firm_id=goal.firm_id, goal_id=goal.id, user_id=user.id, **brief_run))
    if previous:
        previous.state = "已修订"
        _log(previous, "已创建修订目标")
        goal.version = previous.version + 1
    _log(goal, "创建目标（待开始）")
    if async_brief:
        _log(goal, "目标简报后台生成中")
    db.add(AuditLog(firm_id=project.firm_id, user_id=user.id, action="goal.create" if not previous else "goal.revise",
                    detail={"goal_id": goal.id, "project_id": project.id, "target": target, "conditions": conditions, "slots": slots, "from": from_goal_id}))
    db.commit()
    db.refresh(goal)
    _publish(project.firm_id, "goal.updated", goal.id)
    return goal


_goal_brief_jobs: dict[int, dict] = {}
_goal_brief_jobs_lock = threading.Lock()
GOAL_BRIEF_JOB_KEEP_SECONDS = 900.0


def goal_brief_status(goal_id: int, db: Session | None = None) -> dict:
    """目标简报后台任务状态；传入 db 时 brief 取目标当前落库内容（服务重启后也能读到）。"""
    with _goal_brief_jobs_lock:
        job = dict(_goal_brief_jobs.get(goal_id) or {})
    brief = ""
    if db is not None:
        goal = db.get(Goal, goal_id)
        if goal is not None:
            brief = goal.brief or ""
    if not job:
        return {"running": False, "started_at": None, "elapsed_seconds": 0, "error": "", "brief": brief, "finished": False}
    running = not job.get("done")
    started = float(job.get("started_at") or 0.0)
    seconds = (time.time() - started) if running else float(job.get("duration") or 0.0)
    return {
        "running": running,
        "started_at": started or None,
        "elapsed_seconds": int(max(0.0, seconds)),
        "error": job.get("error") or "",
        # 任务刚完成时请求会话可能读到提交前快照，优先用任务记录的简报避免一次轮询返回旧值
        "brief": (job.get("brief") or "") or brief,
        "finished": bool(job.get("done")),
    }


def _call_generate_goal_brief(fn, db, author, ctx, *, settings, transport, firm_id: int, goal_id: int):
    """调用 generate_goal_brief；测试替身若仍是旧签名（不接受 firm_id/goal_id）则按旧参数调用。"""
    kwargs = {"settings": settings, "transport": transport}
    try:
        params = inspect.signature(fn).parameters
        accepts = bool(params) and (
            "firm_id" in params or "goal_id" in params
            or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        )
    except (TypeError, ValueError):
        accepts = False
    if accepts:
        kwargs["firm_id"] = firm_id
        kwargs["goal_id"] = goal_id
    return fn(db, author, ctx, **kwargs)


def generate_goal_brief_async(app_state, user: User, goal_id: int, settings, transport=None) -> dict:
    """后台线程生成目标简报：先同步校验并立即返回状态，前端轮询 goal_brief_status。

    仅「待开始」的目标可生成；同一目标已有任务在跑时复用，不并发调用模型。
    失败不抛给请求线程：错误写进 goal.log 并反映在状态里，可用 /brief/generate 重试。
    """
    from app.services import agent as agent_svc

    if not agent_svc.agent_roles_enabled(settings):
        raise HTTPException(status_code=409, detail="未启用模型 Agent，目标简报由内置模板生成")
    with app_state.session_factory() as db:
        goal = get_owned_goal(db, user, goal_id)
        if goal.state != "待开始":
            state = controls.effective_state(goal.id, goal.state)
            raise HTTPException(status_code=409, detail=f"目标当前状态为「{state}」，不能生成目标简报")
        firm_id = goal.firm_id
        user_id = user.id
        current_brief = goal.brief or ""

    with _goal_brief_jobs_lock:
        job = _goal_brief_jobs.get(goal_id)
        if job and not job.get("done"):
            started = float(job.get("started_at") or 0.0)
            return {
                "running": True, "already": True, "started_at": started,
                "elapsed_seconds": int(max(0.0, time.time() - started)),
                "error": job.get("error") or "", "brief": current_brief or (job.get("brief") or ""),
                "finished": False,
            }
        job = {"started_at": time.time(), "done": False, "error": "", "duration": 0.0, "brief": current_brief}
        _goal_brief_jobs[goal_id] = job

    def worker() -> None:
        from app.providers.llm import LLMError

        started = time.time()
        error = ""
        brief = current_brief
        try:
            with app_state.session_factory() as db2:
                goal = db2.get(Goal, goal_id)
                if goal is None:
                    raise HTTPException(status_code=404, detail="目标不存在")
                author = db2.get(User, user_id)
                ctx = _goal_brief_ctx(db2, goal)
                try:
                    brief, run_fields = _call_generate_goal_brief(
                        agent_svc.generate_goal_brief, db2, author, ctx, settings=settings,
                        transport=transport, firm_id=goal.firm_id, goal_id=goal.id,
                    )
                except LLMError as exc:
                    error = str(exc.message or exc)
                    _log(goal, f"目标简报生成失败：{error}")
                except Exception as exc:  # noqa: BLE001 后台任务不把异常抛回请求线程
                    error = f"内部错误：{exc}"
                    _log(goal, f"目标简报生成失败：{error}")
                else:
                    if not brief:
                        error = "模型返回了空的目标简报"
                        _log(goal, f"目标简报生成失败：{error}")
                    else:
                        goal.brief = brief
                        _log(goal, "目标简报已生成")
                        if run_fields:
                            db2.add(AgentRun(firm_id=goal.firm_id, goal_id=goal.id, user_id=user_id, **run_fields))
                from app.services import ops

                if error:
                    try:
                        from app.services import user_notifications

                        user_notifications.emit_to_goal(
                            db2, goal,
                            kind="brief_failed",
                            title="目标简报生成失败",
                            body=f"目标简报生成失败：{error[:200]}；可在目标页点击「重新生成简报」重试。",
                            severity="warning",
                            link_path=f"/goals/{goal.id}",
                            dedupe_key=f"brief_failed:{goal.id}",
                            cooldown_seconds=3600,
                        )
                    except Exception:  # noqa: BLE001 通知失败不影响简报生成主流程
                        log.warning("goal %s 简报失败通知写入失败", goal.id, exc_info=True)
                    ops.record_event(
                        db2, category="strategy", action="goal.brief", status="error", actor="model_expert",
                        firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
                        summary=f"为目标「{goal.name}」生成目标简报失败：{error[:200]}",
                        detail={"goal_id": goal.id, "error": error[:300]},
                    )
                else:
                    ops.record_event(
                        db2, category="strategy", action="goal.brief", status="ok", actor="model_expert",
                        firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
                        summary=f"为目标「{goal.name}」生成目标简报",
                        detail={"goal_id": goal.id, "brief_chars": len(brief or "")},
                    )
                db2.commit()
        except Exception as exc:  # noqa: BLE001
            error = error or f"内部错误：{exc}"
        finally:
            with _goal_brief_jobs_lock:
                job["done"] = True
                job["error"] = error[:400]
                job["brief"] = brief
                job["duration"] = time.time() - started
                cutoff = time.time() - GOAL_BRIEF_JOB_KEEP_SECONDS
                for gid, item in list(_goal_brief_jobs.items()):
                    if item.get("done") and float(item.get("started_at") or 0.0) < cutoff:
                        _goal_brief_jobs.pop(gid, None)
            bus.publish(firm_id, {"type": "goal.updated", "goal_id": goal_id})

    threading.Thread(target=worker, name=f"orbit-goal-brief-{goal_id}", daemon=True).start()
    return {"running": True, "already": False, **goal_brief_status(goal_id)}


def agent_svc_roles_enabled(settings) -> bool:
    from app.services import agent as agent_svc

    return agent_svc.agent_roles_enabled(settings)


def _transition_error(goal: Goal, action: str) -> HTTPException:
    state = controls.effective_state(goal.id, goal.state)
    return HTTPException(status_code=409, detail=f"目标当前状态为「{state}」，不能执行「{action}」")


def _ensure_no_pending(goal: Goal) -> None:
    action = controls.pending_action(goal.id)
    if action:
        state = controls.effective_state(goal.id, goal.state)
        label = controls.ACTION_LABELS.get(action, action)
        raise HTTPException(status_code=409, detail=f"目标当前状态为「{state}」，正在{label}，请等待操作完成")


@contextlib.contextmanager
def _session_scope(runtime, db: Session):
    """后台任务使用独立 Session；直接调用服务层（无运行时）时复用传入的 Session。"""
    factory = getattr(runtime, "session_factory", None) if runtime is not None else None
    if factory is None:
        yield db
    else:
        with factory() as db2:
            yield db2


@with_goal_lock
def start_goal(db: Session, user: User, goal_id: int, *, settings=None, transport=None) -> Goal:
    goal = get_owned_goal(db, user, goal_id)
    _ensure_no_pending(goal)
    if goal.state != "待开始":
        raise _transition_error(goal, "开始研究")
    if not db.scalar(select(AgentConfig).where(AgentConfig.user_id == user.id)):
        raise HTTPException(status_code=409, detail="AGENT_NOT_CONFIGURED: 请先完成个人 Agent 设置")
    blocker = project_contract_blocker(goal.project)
    if blocker:
        # 契约未就绪直接 409：不把目标切成研究中再派发失败
        raise HTTPException(status_code=409, detail=blocker)
    goal.state = "研究中"
    _log(goal, "开始研究")
    add_file = fill_goal(db, goal, settings=settings, transport=transport, raise_on_agent_error=True, respect_hold=False)
    db.add(AuditLog(firm_id=goal.firm_id, user_id=user.id, action="goal.start", detail={"goal_id": goal.id, "dispatched": add_file}))
    db.commit()
    db.refresh(goal)
    _publish(goal.firm_id, "goal.updated", goal.id)
    return goal


def pause_goal(db: Session, user: User, goal_id: int, *, settings=None, transport=None, runtime=None) -> Goal:
    """暂停派发：只做只读校验并登记待执行动作，立即返回「暂停中」；写库在后台等目标锁后完成。"""
    goal = get_owned_goal(db, user, goal_id)
    _ensure_no_pending(goal)
    if goal.state != "研究中":
        raise _transition_error(goal, "暂停派发")
    controls.set_pending(goal.id, "pause")
    gid, firm_id = goal.id, goal.firm_id

    def work():
        error = ""
        try:
            with _session_scope(runtime, db) as db2:
                with goal_lock:
                    g = db2.get(Goal, gid)
                    if g is not None and g.state == "研究中":
                        g.state = "已暂停"
                        _clear_stop_fallback(g)
                        _log(g, "暂停派发新实验（在途实验继续完成）")
                        try:
                            from app.services import user_notifications

                            user_notifications.emit_goal_state(
                                db2, g, "已暂停", reason="已按用户操作暂停派发",
                            )
                        except Exception:  # noqa: BLE001 通知失败不影响暂停
                            log.warning("goal %s 暂停通知写入失败", gid, exc_info=True)
                        db2.commit()
        except Exception as exc:  # noqa: BLE001
            log.exception("pause goal %s failed", gid)
            error = f"暂停失败：{exc}"
        finally:
            controls.clear_pending(gid, "pause")
        if error:
            _publish(firm_id, "goal.error", gid, {"detail": error})
        else:
            _publish(firm_id, "goal.updated", gid)

    controls.schedule(runtime, work)
    return goal


def resume_goal(db: Session, user: User, goal_id: int, *, settings=None, transport=None, runtime=None) -> Goal:
    """恢复研究：登记「恢复中」后立即返回；后台在目标锁内派发新实验，失败则回退为已暂停并推送错误。"""
    goal = get_owned_goal(db, user, goal_id)
    _ensure_no_pending(goal)
    if goal.state != "已暂停":
        raise _transition_error(goal, "恢复研究")
    if goal.held:
        raise HTTPException(status_code=409, detail="存在冻结槽位，请使用人工干预的恢复派发")
    blocker = project_contract_blocker(goal.project)
    if blocker:
        # 契约未就绪直接 409：不登记恢复动作，目标保持已暂停
        raise HTTPException(status_code=409, detail=blocker)
    controls.set_pending(goal.id, "resume")
    gid, firm_id = goal.id, goal.firm_id

    def work():
        error = ""
        try:
            with _session_scope(runtime, db) as db2:
                with goal_lock:
                    g = db2.get(Goal, gid)
                    if g is not None and g.state == "已暂停":
                        try:
                            g.state = "研究中"
                            _clear_stop_fallback(g)
                            fill_goal(db2, g, settings=settings, transport=transport, raise_on_agent_error=True, respect_hold=False)
                            _log(g, "恢复派发")
                            try:
                                from app.services import user_notifications

                                user_notifications.emit_goal_state(db2, g, "研究中")
                            except Exception:  # noqa: BLE001 通知失败不影响恢复
                                log.warning("goal %s 恢复通知写入失败", gid, exc_info=True)
                            db2.commit()
                        except HTTPException as exc:
                            db2.rollback()
                            g = db2.get(Goal, gid)
                            _log(g, f"恢复派发失败：{exc.detail}")
                            db2.commit()
                            error = str(exc.detail)
        except Exception as exc:  # noqa: BLE001
            log.exception("resume goal %s failed", gid)
            error = f"恢复失败：{exc}"
        finally:
            controls.clear_pending(gid, "resume")
        if error:
            _publish(firm_id, "goal.error", gid, {"detail": error})
        else:
            _publish(firm_id, "goal.updated", gid)

    controls.schedule(runtime, work)
    return goal


def redispatch_experiment(db: Session, user: User, experiment_id: int, *, settings=None, transport=None) -> dict:
    """重派一个「未启动 / 服务重启中断」的实验：按目标当前配置补一个实验。"""
    exp = db.get(Experiment, experiment_id)
    if exp is None:
        raise HTTPException(status_code=404, detail="实验不存在")
    goal = get_owned_goal(db, user, exp.goal_id)
    if not is_unstarted(exp):
        raise HTTPException(status_code=409, detail="只有未启动 / 服务重启中断的实验可以重派")
    if goal.state != "研究中":
        raise HTTPException(status_code=409, detail="目标当前不是研究中，请先恢复研究再重派")
    if controls.pending_action(goal.id):
        raise HTTPException(status_code=409, detail="目标有排队操作，请稍后再试")
    blocker = project_contract_blocker(goal.project)
    if blocker:
        pause_for_contract(db, goal, blocker)
        db.commit()
        raise HTTPException(
            status_code=409,
            detail="未派发：" + blocker + "；目标已自动暂停，修复并重新校验训练契约后点击「恢复派发」",
        )
    with goal_lock:
        added = fill_goal(
            db, goal, settings=settings, transport=transport,
            respect_hold=False, ignore_wait=True, raise_on_agent_error=True,
        )
    if added <= 0:
        from app.services.sim import dispatch_blockers

        blockers = dispatch_blockers(db, goal, settings)
        if not blockers:
            blockers = ["未获取到可用的实验方向（请重试重派，显式派发会强制协调者给出方向）"]
        raise HTTPException(status_code=409, detail="未派发：" + "；".join(blockers))
    db.add(AuditLog(
        firm_id=goal.firm_id, user_id=user.id, action="experiment.redispatch",
        detail={"experiment_id": exp.id, "goal_id": goal.id, "added": added},
    ))
    db.commit()
    _publish(goal.firm_id, "goal.updated", goal.id)
    return {"ok": True, "added": added, "goal_id": goal.id}


@with_goal_lock
def unfreeze_slot(db: Session, user: User, goal_id: int, slot: int, *, settings=None, transport=None) -> Goal:
    """手动解冻单个槽位：只释放冻结，不停止正在运行的实验。"""
    goal = get_owned_goal(db, user, goal_id)
    if goal.state in ("已终止", "已修订", "已达成"):
        raise _transition_error(goal, "解冻槽位")
    if not isinstance(slot, int) or slot < 1 or slot > max(goal.n, 0):
        raise HTTPException(status_code=422, detail="槽位序号不合法")
    held = list(goal.held or [])
    if slot not in held:
        raise HTTPException(status_code=409, detail="该槽位当前未被冻结")
    held.remove(slot)
    goal.held = sorted(held)
    resumed = not goal.held and goal.state == "干预中"
    if resumed:
        goal.state = "研究中"
    _log(goal, f"人工干预 · 解冻槽位 {slot}" + (" · 冻结已全部解除" if not goal.held else ""))
    _clear_stop_fallback(goal)
    db.add(AuditLog(
        firm_id=goal.firm_id, user_id=user.id, action="goal.slot.unfreeze",
        detail={"goal_id": goal.id, "slot": slot, "held": goal.held},
    ))
    if resumed:
        try:
            from app.services import user_notifications

            user_notifications.emit_goal_state(db, goal, "研究中", reason="冻结槽位已全部解除")
        except Exception:  # noqa: BLE001 通知失败不影响解冻
            log.warning("goal %s 解冻恢复通知写入失败", goal.id, exc_info=True)
    db.commit()
    db.refresh(goal)
    _publish(goal.firm_id, "goal.updated", goal.id)
    return goal


@with_goal_lock
def freeze_slot(db: Session, user: User, goal_id: int, slot: int, *, reason: str = "", settings=None, transport=None) -> Goal:
    """手动冻结单个槽位：只停止该槽位后续派发，不停止正在运行的实验。"""
    goal = get_owned_goal(db, user, goal_id)
    if goal.state in ("已终止", "已修订", "已达成"):
        raise _transition_error(goal, "冻结槽位")
    if not isinstance(slot, int) or slot < 1 or slot > max(goal.n, 0):
        raise HTTPException(status_code=422, detail="槽位序号不合法")
    held = list(goal.held or [])
    if slot in held:
        raise HTTPException(status_code=409, detail="该槽位已经冻结")
    held.append(slot)
    goal.held = sorted(held)
    became_intervening = len(goal.held) >= goal.n and goal.state == "研究中"
    if became_intervening:
        goal.state = "干预中"
    reason = str(reason or "").strip()[:200]
    _log(goal, f"人工干预 · 冻结槽位 {slot}" + (f" · 原因：{reason}" if reason else ""))
    _clear_stop_fallback(goal)
    db.add(AuditLog(
        firm_id=goal.firm_id, user_id=user.id, action="goal.slot.freeze",
        detail={"goal_id": goal.id, "slot": slot, "held": goal.held, "reason": reason},
    ))
    if became_intervening:
        try:
            from app.services import user_notifications

            user_notifications.emit_goal_state(
                db, goal, "干预中", reason=f"已冻结全部 {goal.n} 个槽位" + (f"：{reason}" if reason else ""),
            )
        except Exception:  # noqa: BLE001 通知失败不影响冻结
            log.warning("goal %s 干预暂停通知写入失败", goal.id, exc_info=True)
    db.commit()
    db.refresh(goal)
    _publish(goal.firm_id, "goal.updated", goal.id)
    return goal


def terminate_goal(db: Session, user: User, goal_id: int, *, runtime=None) -> Goal:
    """终止研究：登记「终止中」后立即返回；后台在目标锁内中断在途实验并保存记录。"""
    from app.db.base import utcnow

    goal = get_owned_goal(db, user, goal_id)
    _ensure_no_pending(goal)
    if goal.state not in ("待开始", "研究中", "已暂停", "干预中", "达标收尾"):
        raise _transition_error(goal, "终止")
    controls.set_pending(goal.id, "terminate")
    gid, firm_id, uid = goal.id, goal.firm_id, user.id
    settings = getattr(runtime, "settings", None) if runtime is not None else None

    def work():
        error = ""
        try:
            with _session_scope(runtime, db) as db2:
                with goal_lock:
                    g = db2.get(Goal, gid)
                    if g is not None and g.state in ("待开始", "研究中", "已暂停", "干预中", "达标收尾"):
                        exps = _exps(db2, g)
                        stopped = 0
                        for e in exps:
                            if e.state == "running":
                                _kill_remote_experiment(db2, g, e, settings)
                                e.state = "interrupted"
                                e.result = "中断"
                                e.note = "用户终止，结果不完整，不计入最佳"
                                e.finished_at = utcnow()
                                stopped += 1
                        g.state = "已终止"
                        _clear_stop_fallback(g)
                        _log(g, f"用户终止研究并保存中断记录（{stopped} 个在途实验）")
                        db2.add(AuditLog(firm_id=g.firm_id, user_id=uid, action="goal.terminate",
                                         detail={"goal_id": gid, "stopped": stopped}))
                        try:
                            from app.services import user_notifications

                            user_notifications.emit_goal_state(
                                db2, g, "已终止",
                                reason=f"用户终止研究，{stopped} 个在途实验已中断",
                            )
                        except Exception:  # noqa: BLE001 通知失败不影响终止
                            log.warning("goal %s 终止通知写入失败", gid, exc_info=True)
                        db2.commit()
                        try:
                            from app.services import subagents

                            subagents.stop_goal_subagents(db2, gid, reason="目标已终止")
                        except Exception:  # noqa: BLE001 级联停止失败不影响终止
                            log.exception("cascade stop subagents for terminated goal %s failed", gid)
        except Exception as exc:  # noqa: BLE001
            log.exception("terminate goal %s failed", gid)
            error = f"终止失败：{exc}"
        finally:
            controls.clear_pending(gid, "terminate")
        if error:
            _publish(firm_id, "goal.error", gid, {"detail": error})
        else:
            _publish(firm_id, "goal.updated", gid)

    controls.schedule(runtime, work)
    return goal


@with_goal_lock
def adjust_concurrency(db: Session, user: User, goal_id: int, payload: dict, *, settings=None, transport=None) -> Goal:
    goal = get_owned_goal(db, user, goal_id)
    _ensure_no_pending(goal)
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
        fill_goal(db, goal, settings=settings, transport=transport, raise_on_agent_error=True, respect_hold=False)
    db.commit()
    _publish(goal.firm_id, "goal.updated", goal.id)
    return goal


def intervene(db: Session, user: User, goal_id: int, payload: dict, *, settings=None, transport=None, runtime=None) -> Goal:
    """人工干预：指导 / 停止实验同步生效；释放冻结槽位（resume）在后台执行并显示「恢复中」。"""
    goal = get_owned_goal(db, user, goal_id)
    action = payload.get("action")
    if action not in ("guidance", "halt_selected", "halt_all", "resume"):
        raise HTTPException(status_code=422, detail="未知的人工干预动作")
    if goal.state in ("已终止", "已修订", "已达成"):
        raise _transition_error(goal, "人工干预")
    _ensure_no_pending(goal)
    if action == "resume":
        return _intervene_resume(db, user, goal, settings=settings, transport=transport, runtime=runtime)
    if action == "guidance":
        # 约束保存不需要与调度 tick 串行：tick 可能正持有 goal_lock 调用模型，
        # 这里只做短事务写入并发布事件，避免用户等待一次派发模型调用结束。
        return _set_guidance(db, user, goal_id, payload)
    return _intervene_sync(db, user, goal_id, payload, settings=settings, transport=transport)


def _intervene_resume(db: Session, user: User, goal: Goal, *, settings=None, transport=None, runtime=None) -> Goal:
    if not goal.held:
        raise HTTPException(status_code=409, detail="当前没有冻结槽位")
    controls.set_pending(goal.id, "resume")
    gid, firm_id, uid = goal.id, goal.firm_id, user.id

    def work():
        error = ""
        try:
            with _session_scope(runtime, db) as db2:
                with goal_lock:
                    g = db2.get(Goal, gid)
                    if g is not None and g.state in ("干预中", "已暂停", "研究中") and g.held:
                        try:
                            project = g.project
                            ver = proj.current_version(db2, project)
                            g.dataset = copy.deepcopy(ver.dataset)
                            g.held = []
                            g.state = "研究中"
                            _clear_stop_fallback(g)
                            _log(g, f"按当前数据 D{ver.dataset['ver']} 和最新指导释放全部冻结槽位，派发新实验")
                            try:
                                from app.services import user_notifications

                                user_notifications.emit_goal_state(db2, g, "研究中", reason="人工干预后恢复派发")
                            except Exception:  # noqa: BLE001 通知失败不影响恢复
                                log.warning("goal %s 干预恢复通知写入失败", gid, exc_info=True)
                            fill_goal(db2, g, settings=settings, transport=transport, raise_on_agent_error=True, respect_hold=False)
                            db2.add(AuditLog(firm_id=g.firm_id, user_id=uid, action="goal.intervene.resume",
                                             detail={"goal_id": gid, "held": g.held, "guide": g.guide}))
                            db2.commit()
                        except HTTPException as exc:
                            db2.rollback()
                            g = db2.get(Goal, gid)
                            _log(g, f"恢复派发失败：{exc.detail}")
                            db2.commit()
                            error = str(exc.detail)
        except Exception as exc:  # noqa: BLE001
            log.exception("intervene resume %s failed", gid)
            error = f"恢复失败：{exc}"
        finally:
            controls.clear_pending(gid, "resume")
        if error:
            _publish(firm_id, "goal.error", gid, {"detail": error})
        else:
            _publish(firm_id, "goal.updated", gid)

    controls.schedule(runtime, work)
    return goal


def _set_guidance(db: Session, user: User, goal_id: int, payload: dict) -> Goal:
    """快速保存约束限制：不获取 goal_lock，避免被调度线程的模型调用阻塞。"""
    goal = get_owned_goal(db, user, goal_id)
    if goal.state in ("已终止", "已修订", "已达成"):
        raise _transition_error(goal, "人工干预")
    guide = str(payload.get("guide", "") or "").strip()
    if not guide:
        raise HTTPException(status_code=422, detail="请填写约束限制")
    goal.guide = guide
    _log(goal, f"人工干预 · 更新约束限制 · {guide}")
    db.add(AuditLog(
        firm_id=goal.firm_id, user_id=user.id, action="goal.intervene.guidance",
        detail={"goal_id": goal.id, "guide": goal.guide},
    ))
    db.commit()
    db.refresh(goal)
    _publish(goal.firm_id, "goal.updated", goal.id)
    return goal


@with_goal_lock
def _intervene_sync(db: Session, user: User, goal_id: int, payload: dict, *, settings=None, transport=None) -> Goal:
    from app.db.base import utcnow

    goal = get_owned_goal(db, user, goal_id)
    action = payload.get("action")
    if goal.state in ("已终止", "已修订", "已达成"):
        raise _transition_error(goal, "人工干预")
    exps = _exps(db, goal)
    running = [e for e in exps if e.state == "running"]

    if action == "halt_selected":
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
        reason = str(payload.get("reason") or "").strip()[:500]
        freeze = bool(payload.get("freeze", True))
        for e in targets:
            _kill_remote_experiment(db, goal, e, settings)
            pct = int(e.t / e.length * 100)
            e.state = "interrupted"
            e.result = "中断"
            e.note = f"人工干预 · 停于 {pct}% · 不计入最佳" + (f" · 原因：{reason}" if reason else "")
            e.finished_at = utcnow()
            if freeze and e.slot not in held:
                held.append(e.slot)
        goal.held = sorted(held)
        if freeze and len(goal.held) >= goal.n:
            goal.state = "干预中"
        slots_text = f"冻结槽位 {goal.held}" if freeze else "释放槽位 " + str(sorted({e.slot for e in targets}))
        _log(goal, f"人工干预 · 停止 {'、'.join('#%d' % e.serial for e in targets)} · {slots_text}" + (f" · 原因：{reason}" if reason else "") + (f" · 指导：{guide}" if guide else ""))
        if payload.get("refill", False):
            fill_goal(db, goal, settings=settings, transport=transport, raise_on_agent_error=True, respect_hold=False)
        if settings is not None:
            seconds = float(getattr(settings, "stop_fallback_seconds", 600.0) or 0)
            if seconds > 0:
                # 停止后兜底：10 分钟内协调者从未派发新实验且槽位/目标状态未变时提醒它总结。
                live = [e for e in exps if e.state == "running"]
                live_slots = {e.slot for e in live}
                held = set(goal.held or [])
                free_slots = [s for s in range(1, max(goal.n, 0) + 1) if s not in live_slots and s not in held]
                now = utcnow()
                goal.stop_fallback_until = now + timedelta(seconds=seconds)
                goal.stop_fallback_state = {
                    "serials": sorted({e.serial for e in targets}),
                    "free_slots": free_slots,
                    "live_count": len(live),
                    "held": list(goal.held or []),
                    "goal_state": goal.state,
                }
                base = goal.dispatch_hold_until if goal.dispatch_hold_until and goal.dispatch_hold_until > now else now
                goal.dispatch_hold_until = max(base, goal.stop_fallback_until)
    else:  # halt_all
        guide = str(payload.get("guide", "") or "").strip()
        if guide:
            goal.guide = guide
        held = list(goal.held or [])
        for e in running:
            _kill_remote_experiment(db, goal, e, settings)
            pct = int(e.t / e.length * 100)
            e.state = "interrupted"
            e.result = "中断"
            e.note = f"人工干预 · 停于 {pct}% · 不计入最佳"
            e.finished_at = utcnow()
            if e.slot not in held:
                held.append(e.slot)
        goal.held = sorted(held)
        goal.state = "干预中"
        _clear_stop_fallback(goal)
        _log(goal, f"人工干预 · 全部停止并锁定 {len(running)} 个实验 · 冻结槽位 {goal.held}" + (f" · 指导：{guide}" if guide else ""))
    if settings is not None and goal.state == "研究中":
        # 停止实验也进入协调者总结窗口：先禁止自动补位，等协调者处理中断通知、总结完再恢复。
        try:
            from app.services import sim as sim_svc
            sim_svc.arm_dispatch_hold(db, goal, settings)
        except Exception:  # noqa: BLE001 总结窗口失败不能影响停止本身
            log.warning("arm dispatch hold after intervene %s failed", action, exc_info=True)
    db.add(AuditLog(firm_id=goal.firm_id, user_id=user.id, action=f"goal.intervene.{action}", detail={"goal_id": goal.id, "held": goal.held, "guide": goal.guide}))
    db.commit()
    if action == "halt_all":
        try:
            from app.services import subagents

            subagents.stop_goal_subagents(db, goal.id, reason="用户全部停止")
        except Exception:  # noqa: BLE001 级联停止失败不影响人工干预
            log.exception("cascade stop subagents for halt_all goal %s failed", goal.id)
    db.refresh(goal)
    _publish(goal.firm_id, "goal.updated", goal.id)
    return goal


def check_stop_fallbacks(db: Session, settings) -> int:
    """检查到期的停止兜底：状态未变则给协调者投递一条“时间到”通知，返回发送条数。"""
    from app.db.base import utcnow as _utcnow

    now = _utcnow()
    rows = db.scalars(select(Goal).where(
        Goal.stop_fallback_until.is_not(None),
        Goal.stop_fallback_until <= now,
    )).all()
    if not rows:
        return 0
    try:
        minutes = max(1, int(round(float(getattr(settings, "stop_fallback_seconds", 600.0) or 600.0) / 60)))
    except (TypeError, ValueError):
        minutes = 10
    sent = 0
    for goal in rows:
        state = goal.stop_fallback_state if isinstance(goal.stop_fallback_state, dict) else {}
        serials = list(state.get("serials") or [])
        live = db.scalars(select(Experiment).where(
            Experiment.goal_id == goal.id, Experiment.state == "running")).all()
        live_slots = {e.slot for e in live}
        held = sorted(goal.held or [])
        free_slots = [s for s in range(1, max(goal.n, 0) + 1) if s not in live_slots and s not in set(held)]
        current = {
            "serials": serials,
            "free_slots": free_slots,
            "live_count": len(live),
            "held": held,
            "goal_state": goal.state,
        }
        unchanged = all(
            current.get(k) == state.get(k)
            for k in ("serials", "free_slots", "live_count", "held", "goal_state")
        )
        if goal.state != "研究中" or not unchanged:
            _clear_stop_fallback(goal)
            continue
        serial_text = "、".join(f"#{s}" for s in serials) or "（未知）"
        slot_text = f"槽位 {'、'.join(str(s) for s in free_slots)} 仍可用" if free_slots else "当前没有空闲槽位"
        db.add(CoordinatorNotice(
            goal_id=goal.id,
            firm_id=goal.firm_id,
            state="排队中",
            text=(
                f"【兜底提醒】停止实验 {serial_text} 已等待 {minutes} 分钟：期间没有新实验派发，{slot_text}。"
                "请先总结本次实验并决定下一步；需要继续时调用 start_experiment。"
            ),
        ))
        _clear_stop_fallback(goal)
        sent += 1
    return sent


@with_goal_lock
def run_tick(db: Session, firm_id: int | None = None, *, settings=None, transport=None) -> list[int]:
    changed: list[int] = []
    q = select(Goal).where(Goal.state.in_(["研究中", "已暂停", "干预中", "达标收尾"]))
    if firm_id is not None:
        q = q.where(Goal.firm_id == firm_id)
    goals = db.scalars(q).all()
    for goal in goals:
        if controls.pending_action(goal.id):
            # 有暂停 / 恢复 / 终止操作排队时让出目标锁，优先执行用户操作
            continue
        if tick_goal(db, goal, settings=settings, transport=transport):
            changed.append(goal.id)
    db.commit()
    for gid in changed:
        g = db.get(Goal, gid)
        _publish(g.firm_id, "goal.updated", g.id)
    return changed


def goal_detail(db: Session, user: User, goal_id: int) -> dict:
    pending = controls.pending_action(goal_id)  # 先读待执行动作，再读数据库状态，避免二者交错造成旧状态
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
    trend = [
        {"serial": e.serial, "metrics": e.metrics, "result": e.result, "test_metrics": e.test_metrics,
         "mode": "real" if e.env_id else "sim", "env_id": e.env_id}
        for e in hist if e.metrics
    ]
    cur_ver = proj.current_version(db, project)
    tt = goal_task_type(goal)
    defs = goal_metric_defs(goal)
    top_exp = by_serial.get(goal.top) if goal.top else None
    tm_top = top_exp.test_metrics if top_exp is not None else None
    conditions = goal.conditions or []
    condition_results = evaluate_conditions(conditions, tm_top) if conditions else []
    env = db.get(TrainingEnv, project.env_id) if project.env_id else None
    if env is not None and env.owner_id != project.owner_id:
        env = None
    opts = training_env.resource_options(env)
    max_concurrency = opts["slot_max"] if goal.slots else opts["cpu_max"]
    from app.services.agent import latest_ok_plan, recent_runs, run_dto
    from app.services.notices import timeline

    runs = recent_runs(db, goal.id, 5)
    agent_runs = [run_dto(r, owner) for r in runs]
    plan_run = latest_ok_plan(db, goal.id)
    latest_plan = run_dto(plan_run, owner) if plan_run is not None else None
    state = controls.apply_pending(goal.state, pending)
    return {
        "id": goal.id, "name": goal.name, "project_id": project.id, "project_name": project.name, "domain": a,
        "metric_names": metric_names(goal), "labels": metric_names(goal), "target": goal.target, "desc": desc(goal),
        "archived": goal.archived_at is not None,
        "archived_at": local_str(goal.archived_at),
        "task_type": tt, "task_type_label": task_type_label(tt), "metric_defs": defs,
        "conditions": conditions, "condition_results": condition_results, "best_test_metrics": tm_top,
        "state": state, "n": goal.n, "slots": goal.slots, "tests": goal.tests,
        "repeats": int(goal.repeats or 1),
        "dataset": copy.deepcopy(goal.dataset) if owner else {"ver": goal.dataset.get("ver", 1), "rows": [["（共享项目隐藏目录）", "", "", "", 0, ""]]},
        "dataset_version": goal.dataset.get("ver", 1),
        "best": goal.best, "top": goal.top, "top_exp_id": goal.top and by_serial[goal.top].id if goal.top in by_serial else None,
        "serial": goal.serial, "guide": goal.guide or "", "held": goal.held or [],
        "from_goal_id": goal.from_goal_id, "brief": goal.brief if owner else "",
        "selfcheck_enabled": goal.selfcheck_enabled is not False,
        "ask_timeout_minutes": _ask_timeout_effective(goal),
        "subagent_max_parallel": (
            int(goal.subagent_max_parallel)
            if goal.subagent_max_parallel is not None else 3
        ),
        "running_subagents": int(db.scalar(
            select(func.count()).select_from(SubagentSession).where(
                SubagentSession.goal_id == goal.id,
                SubagentSession.status.in_(("running", "interrupted")),
            )
        ) or 0),
        "version": goal.version,
        "config_version": (db.get(ProjectConfigVersion, goal.config_version_id).version if goal.config_version_id and db.get(ProjectConfigVersion, goal.config_version_id) else 1),
        "config_version_id": goal.config_version_id,
        "owner_name": project.owner.name if project.owner else "", "mine": owner, "share": project.share,
        "live_count": len(live), "hist_count": len(hist), "refresh_count": len([e for e in hist if e.result == "刷新最佳"]),
        "max_concurrency": max_concurrency, "device_usage": list(devices.values()),
        "live": [experiment_to_dto(goal, e, by_serial) for e in sorted(live, key=lambda e: e.slot)],
        "coordinator_events": (timeline(db, goal) if owner else []) + coordinator_events(exps),
        "slot_history": [
            {"id": e.id, "serial": e.serial, "slot": e.slot, "device": e.device,
             "start": local_str(e.created_at), "end": local_str(e.finished_at),
             "state": e.state, "result": e.result}
            for e in exps
        ],
        "trend": trend, "log": (goal.log or [])[:100],

        "can_revise": owner and state == "干预中",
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

    def _dir_of(exp) -> str:
        return direction_name(goal, exp, db)

    def _item(r) -> dict:
        e = by_id[r.experiment_id]
        return {"id": r.id, "code": r.code, "kind": r.kind, "content": r.content, "credibility": r.credibility,
                "exp_id": r.experiment_id, "serial": e.serial, "result": e.result,
                "exp_kind_name": _dir_of(e)}

    def _summary(items: list) -> dict:
        return {
            "total": len(items),
            "refresh": len([r for r in items if r.kind == "正向经验"]),
            "failed": len([r for r in items if r.kind == "工程 / 资源经验"]),
            "items": [_item(r) for r in items[:30]],
        }

    # 模拟实验按领域方向表汇总（保留原公式分组）；真实实验按真实 dispatch idea / 任务书方向汇总
    directions = []
    for k, name in enumerate(IDEAS[a]):
        items = [r for r in rows if r.experiment_id in by_id and not by_id[r.experiment_id].env_id
                 and by_id[r.experiment_id].kind == k]
        directions.append({"kind": k, "name": name, **_summary(items)})
    real_groups: dict[str, list] = {}
    for r in rows:
        e = by_id.get(r.experiment_id)
        if e is None or not e.env_id:
            continue
        real_groups.setdefault(_dir_of(e), []).append(r)
    for label, items in real_groups.items():
        sample = by_id[items[0].experiment_id]
        directions.append({"kind": sample.kind, "name": label, "mode": "real", **_summary(items)})

    # checkpoint_reuse：真实模式只认真实 Checkpoint 记录 + 真实 exp.warm；模拟分支保留原统计
    real_cp_ids = set()
    if exps:
        real_cp_ids = set(db.scalars(
            select(Checkpoint.experiment_id).where(Checkpoint.experiment_id.in_([e.id for e in exps]))
        ).all())
    protection = []
    for e in exps:
        if not (e.metrics and e.state != "running"):
            continue
        if e.env_id:
            if e.id not in real_cp_ids:
                continue
            children = [c for c in exps if c.parent == e.serial and c.warm and c.env_id]
        else:
            children = [c for c in exps if c.parent == e.serial and c.warm]
        if children:
            protection.append({"parent_serial": e.serial, "parent_id": e.id, "used_count": len(children), "protected": True,
                               "users": [{"id": c.id, "serial": c.serial, "kind_name": _dir_of(c)} for c in children[:12]]})
    protection.sort(key=lambda x: -x["used_count"])
    return {
        "directions": directions,
        "entries": [{"id": r.id, "code": r.code, "kind": r.kind, "content": r.content, "credibility": r.credibility,
                     "exp_id": r.experiment_id, "serial": by_id[r.experiment_id].serial,
                     "direction": _dir_of(by_id[r.experiment_id])} for r in rows if r.experiment_id in by_id],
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
        items = [e for e in items if ql in str(e.serial) or ql in (e.note or "").lower()
                 or ql in direction_name(goal, e, db).lower()]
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


def delete_goal(db: Session, user: User, goal_id: int) -> dict:
    """删除尚未开始研究、且没有任何实验的目标。"""
    goal = get_owned_goal(db, user, goal_id)
    if goal.state != "待开始":
        raise HTTPException(status_code=409, detail="只有尚未开始研究的目标可以删除；已开始的请使用归档")
    if db.scalar(select(Experiment.id).where(Experiment.goal_id == goal.id).limit(1)) is not None:
        raise HTTPException(status_code=409, detail="该目标已产生实验，不能删除；请改为归档")
    from app.db.base import utcnow
    from app.models import GoalChatMessage
    db.query(GoalChatMessage).filter(GoalChatMessage.goal_id == goal.id).delete()
    db.query(AgentRun).filter(AgentRun.goal_id == goal.id).delete()
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="goal.delete",
                    detail={"goal_id": goal.id, "name": goal.name, "at": str(utcnow())}))
    db.delete(goal)
    db.commit()
    return {"ok": True, "id": goal_id}


def archive_goal(db: Session, user: User, goal_id: int) -> dict:
    """归档已结束的目标：保留实验、报告与知识库，列表默认隐藏，详情只读。"""
    goal = get_owned_goal(db, user, goal_id)
    if goal.archived_at is not None:
        return goal_detail(db, user, goal.id)
    if goal.state == "待开始":
        raise HTTPException(status_code=409, detail="尚未开始研究的目标请直接删除")
    if goal.state in ("研究中", "初始化中", "验证中"):
        raise HTTPException(status_code=409, detail="目标仍在研究中，请先终止研究后再归档")
    from app.db.base import utcnow
    goal.archived_at = utcnow()
    _log(goal, "目标已归档：实验、报告与知识库只读保留")
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="goal.archive",
                    detail={"goal_id": goal.id, "name": goal.name, "at": str(goal.archived_at)}))
    db.commit()
    db.refresh(goal)
    return goal_detail(db, user, goal.id)



GOAL_EDITABLE_STATES = ("待开始", "研究中", "已暂停")


def _test_selection_names(raw_tests) -> list[str]:
    """把请求里的测试集选择归一化为名称列表（仅用于与目标现有选择比对）。"""
    names: list[str] = []
    for item in raw_tests:
        if isinstance(item, str):
            name = item.strip()
        elif isinstance(item, dict):
            name = str(item.get("name") or item.get("名称") or "").strip()
        elif isinstance(item, (list, tuple)) and item:
            name = str(item[0] or "").strip()
        else:
            name = ""
        names.append(name)
    return names


@with_goal_lock
def update_goal_meta(db: Session, user: User, goal_id: int, payload: dict) -> dict:
    """开始研究前或研究进行中修改目标名称 / 指标值 / 条件；测试集选择锁定不可改。"""
    goal = get_owned_goal(db, user, goal_id)
    if goal.archived_at is not None:
        raise HTTPException(status_code=409, detail="已归档目标不可修改")
    if goal.state not in GOAL_EDITABLE_STATES:
        raise HTTPException(
            status_code=409,
            detail=f"目标当前状态为「{goal.state}」，不可修改；仅待开始 / 研究中 / 已暂停的目标可修改",
        )
    project = goal.project
    ver = db.get(ProjectConfigVersion, goal.config_version_id) if goal.config_version_id else None
    if ver is None:
        ver = proj.current_version(db, project)
    if ver is None:
        raise HTTPException(status_code=422, detail="目标所属项目版本不存在，无法修改")
    defs = version_metric_defs(ver, project)
    task_type = version_task_type(ver, project)
    goal_test_names = [test_parts(t)[0] for t in (goal.tests or [])]

    if payload.get("repeats") is not None:
        try:
            repeats = int(payload["repeats"])
        except Exception:
            raise HTTPException(status_code=422, detail="重复次数必须是整数")
        if repeats < 1 or repeats > 5:
            raise HTTPException(status_code=422, detail="重复次数需在 1–5 之间")
        goal.repeats = repeats

    # tests / project_id 只用于冲突检测：测试集选择在创建目标时已锁定，不能通过本接口修改。
    raw_tests = payload.get("tests")
    if raw_tests is not None:
        if not isinstance(raw_tests, (list, tuple)):
            raise HTTPException(status_code=422, detail="测试集选择不可修改")
        names = _test_selection_names(raw_tests)
        if not (names == goal_test_names or sorted(set(names)) == sorted(set(goal_test_names))):
            raise HTTPException(status_code=422, detail="测试集选择不可修改")
    if payload.get("project_id") is not None:
        try:
            same_project = int(payload["project_id"]) == goal.project_id
        except (TypeError, ValueError):
            same_project = False
        if not same_project:
            raise HTTPException(status_code=422, detail="测试集选择不可修改")

    changed: list[str] = []
    raw_name = payload.get("name")
    if raw_name is not None:
        name = str(raw_name).strip()
        if not name:
            raise HTTPException(status_code=422, detail="目标名称不能为空")
        if len(name) > 200:
            raise HTTPException(status_code=422, detail="目标名称不能超过 200 个字符")
        if name != goal.name:
            goal.name = name
            changed.append("名称")

    raw_target = payload.get("target")
    if raw_target is not None:
        if not isinstance(raw_target, (list, tuple)) or len(raw_target) != len(defs):
            raise HTTPException(status_code=422, detail="目标指标格式错误")
        target: list = []
        for item in raw_target:
            if item is None or item == "":
                target.append(None)
                continue
            if isinstance(item, bool):
                raise HTTPException(status_code=422, detail="目标值必须是数字")
            try:
                value = float(item)
            except (TypeError, ValueError):
                raise HTTPException(status_code=422, detail="目标值必须是数字")
            if not math.isfinite(value):
                raise HTTPException(status_code=422, detail="目标值必须是数字")
            if value < 0:
                raise HTTPException(status_code=422, detail="目标值不能为负")
            target.append(value)
        if any(t is not None and i not in project.metric_keys for i, t in enumerate(target)):
            raise HTTPException(status_code=422, detail="目标指标必须在项目已定义指标中")
        if target != list(goal.target or []):
            goal.target = target
            changed.append("指标值")

    raw_conditions = payload.get("conditions")
    if raw_conditions is not None:
        conditions = _normalize_conditions(raw_conditions, project, ver, defs, task_type)
        selected = set(goal_test_names)
        if any(name not in selected for c in conditions for name in c.get("tests", [])):
            raise HTTPException(status_code=422, detail="条件引用了目标未选择的测试集")
        if conditions != list(goal.conditions or []):
            goal.conditions = conditions or None
            changed.append("目标条件")

    if raw_target is not None or raw_conditions is not None:
        if all(t is None for t in (goal.target or [])) and not (goal.conditions or []):
            raise HTTPException(status_code=422, detail="请至少选择一个目标指标或添加目标条件")

    if not changed:
        return goal_detail(db, user, goal.id)

    from app.db.base import utcnow

    _log(goal, "修改目标：" + "、".join(changed))
    db.add(AuditLog(
        firm_id=goal.firm_id, user_id=user.id, action="goal.update",
        detail={"goal_id": goal.id, "fields": changed, "name": goal.name,
                "target": list(goal.target or []), "conditions": list(goal.conditions or []),
                "at": str(utcnow())},
    ))
    db.commit()
    _publish(project.firm_id, "goal.updated", goal.id)
    return goal_detail(db, user, goal.id)


def set_selfcheck(db: Session, user: User, goal_id: int, enabled: bool) -> dict:
    """开启/关闭目标的协调者 30 分钟自动自检；关闭时把排队中的自检通知置为「仅记录」。"""
    goal = get_owned_goal(db, user, goal_id)
    goal.selfcheck_enabled = bool(enabled)
    if not enabled:
        from app.services.coordinator_selfcheck import SELFCHECK_PREFIX

        db.execute(
            update(CoordinatorNotice)
            .where(
                CoordinatorNotice.goal_id == goal.id,
                CoordinatorNotice.state == "排队中",
                CoordinatorNotice.text.startswith(SELFCHECK_PREFIX),
            )
            .values(state="仅记录")
        )
    db.add(AuditLog(
        firm_id=goal.firm_id, user_id=user.id, action="goal.selfcheck",
        detail={"goal_id": goal.id, "enabled": bool(enabled)},
    ))
    db.commit()
    _publish(goal.firm_id, "goal.updated", goal.id)
    return goal_detail(db, user, goal.id)


def _ask_timeout_effective(goal: Goal) -> int:
    """目标生效的提问超时分钟数（NULL → 默认 10，0 表示关闭）。"""
    from app.services.ask_timeout import effective_minutes

    return effective_minutes(goal)


def set_ask_timeout(db: Session, user: User, goal_id: int, minutes) -> dict:
    """设置协调者提问（ask_user）超时自动继续的分钟数：0 关闭，null 恢复默认 10。"""
    from app.services.ask_timeout import (
        ASK_TIMEOUT_DEFAULT_MINUTES,
        ASK_TIMEOUT_MAX_MINUTES,
        ASK_TIMEOUT_PREFIX,
    )

    goal = get_owned_goal(db, user, goal_id)
    value = None
    if minutes is not None:
        try:
            value = int(minutes)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="超时时间必须是整数分钟")
        if value < 0 or value > ASK_TIMEOUT_MAX_MINUTES:
            raise HTTPException(status_code=422, detail=f"超时时间需在 0–{ASK_TIMEOUT_MAX_MINUTES} 分钟之间（0 表示关闭）")
    goal.ask_timeout_minutes = value
    if value == 0:
        db.execute(
            update(CoordinatorNotice)
            .where(
                CoordinatorNotice.goal_id == goal.id,
                CoordinatorNotice.state == "排队中",
                CoordinatorNotice.text.startswith(ASK_TIMEOUT_PREFIX),
            )
            .values(state="仅记录")
        )
    db.add(AuditLog(
        firm_id=goal.firm_id, user_id=user.id, action="goal.ask_timeout",
        detail={"goal_id": goal.id, "minutes": value if value is not None else ASK_TIMEOUT_DEFAULT_MINUTES},
    ))
    db.commit()
    _publish(goal.firm_id, "goal.updated", goal.id)
    return goal_detail(db, user, goal.id)


def set_subagent_settings(db: Session, user: User, goal_id: int, max_parallel) -> dict:
    """设置目标子 Agent 并发上限（1–10 或 null 使用默认 3）。"""
    from app.services import subagents

    return subagents.set_settings(db, user, goal_id, max_parallel)


set_subagent_max_parallel = set_subagent_settings
