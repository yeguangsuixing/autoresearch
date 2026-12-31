import contextlib
import copy
import logging
import math
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, load_only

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
from app.services import controls, training_env
from app.services import projects as proj
from app.services.contract import project_contract_blocker
from app.services.locks import goal_lock, with_goal_lock
from app.services.metric_schema import (
    CONDITION_SCOPES,
    MAX_CONDITIONS,
    evaluate_conditions,
    goal_metric_defs,
    goal_task_type,
    safe_conditions,
    task_type_label,
    version_metric_defs,
    version_task_type,
)
from app.services.sim import (
    IDEAS,
    coordinator_events,
    desc,
    direction_name,
    experiment_devices,
    experiment_slot_indices,
    experiment_to_dto,
    fill_goal,
    goal_effective_concurrency,
    goal_gpu_count,
    goal_target_met,
    is_unstarted,
    metric_names,
    occupied_slots,
    pause_for_contract,
    tick_goal_fill_and_finish,
    tick_goal_local,
    tick_goal_remote,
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


# 目标详情 / 图谱 / 实验列表只读场景的轻量列集合：跳过 prompt_snapshot（数 MB）、dataset、tests、
# idea 等无需整行解码的大 JSON 列，避免 5000+ 条实验每次请求都解析全部 13 个 JSON 列。
_GOAL_DETAIL_EXP_COLS = (
    Experiment.id, Experiment.goal_id, Experiment.serial, Experiment.slot, Experiment.device,
    Experiment.slot_indices, Experiment.devices, Experiment.created_at, Experiment.finished_at,
    Experiment.state, Experiment.result, Experiment.metrics, Experiment.test_metrics,
    Experiment.env_id, Experiment.remote_started_at,
)
_GRAPH_EXP_COLS = (
    Experiment.id, Experiment.serial, Experiment.kind, Experiment.parent, Experiment.refs_list,
    Experiment.state, Experiment.t, Experiment.length, Experiment.warm, Experiment.metrics,
    Experiment.test_metrics, Experiment.result,
)
_EXPS_LIST_COLS = (
    Experiment.id, Experiment.goal_id, Experiment.serial, Experiment.kind, Experiment.parent,
    Experiment.state, Experiment.result, Experiment.note, Experiment.metrics, Experiment.test_metrics,
    Experiment.env_id,
)


def _exps_light(db: Session, goal: Goal, cols: tuple) -> list[Experiment]:
    """按需加载实验列（load_only）；仅用于确认不会访问未加载列内部只读路径。"""
    return db.scalars(
        select(Experiment)
        .options(load_only(*cols))
        .where(Experiment.goal_id == goal.id)
        .order_by(Experiment.serial)
    ).all()


def _load_full_exps(db: Session, exps: list[Experiment]) -> None:
    """把轻量加载的实验对象原地补全为整行（仅用于运行中 / 当前页等少量实验的 DTO 构造）。"""
    ids = [e.id for e in exps if e.id is not None]
    if not ids:
        return
    db.scalars(
        select(Experiment).where(Experiment.id.in_(ids)).execution_options(populate_existing=True)
    ).all()


def _log(goal: Goal, text: str) -> None:
    log = list(goal.log or [])
    log.insert(0, text)
    goal.log = log


def _expire_terminal_pending(db: Session, goal: Goal) -> None:
    """目标进入终态 / 归档：作废仍挂着的待答问题（reason=terminal）；失败不影响状态变更。"""
    if not isinstance(getattr(goal, "pending_question", None), dict):
        return
    try:
        from app.services import coordinator as coord_svc

        coord_svc.expire_pending_question(db, goal.id, reason="terminal", commit=False, goal=goal)
    except Exception:  # noqa: BLE001
        log.warning("expire pending question for terminal goal %s failed", getattr(goal, "id", None), exc_info=True)


def _publish(firm_id: int, kind: str, goal_id: int, extra: dict | None = None) -> None:
    bus.publish(firm_id, {"type": kind, "goal_id": goal_id, **(extra or {})})


def _clear_stop_fallback(goal: Goal) -> None:
    """清空停止实验兜底：出现新派发或槽位/目标状态变化后条件不再成立。"""
    goal.stop_fallback_until = None
    goal.stop_fallback_state = None


def _notify_executor_supervision(db: Session, exp: Experiment, settings=None) -> None:
    """停止 / 中断实验前通知执行者监督会话（协作式退出，不等远端 kill 完成）。"""
    if str(getattr(exp, "execution_mode", "") or "") != "executor" or exp.id is None:
        return
    try:
        from app.services import agent as agent_svc

        agent_svc.supervision_control(db, exp.id, "terminate", reason="实验被停止或终止", settings=settings)
    except Exception:  # noqa: BLE001 通知监督会话失败不影响停止流程
        log.exception("notify executor supervision stop %s failed", getattr(exp, "id", None))


def _kill_remote_experiment(db: Session, goal: Goal, exp: Experiment, settings=None) -> None:
    """终止 / 中断远端真实实验时，尽力 kill 远端进程组（模拟实验无操作，不抛异常）。"""
    _notify_executor_supervision(db, exp, settings)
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


def _parse_continue_optimizing(raw, *, default: bool = False) -> bool:
    """解析「目标持续优化」开关：缺省用 default（修订目标沿用原目标设置），只接受布尔值。"""
    if raw is None:
        return bool(default)
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)) and raw in (0, 1):
        return bool(raw)
    raise HTTPException(status_code=422, detail="continue_optimizing 必须是布尔值")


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
    raw_gpus_per = payload.get("gpus_per_experiment")
    if raw_gpus_per is None or raw_gpus_per == "":
        gpus_per_experiment = 1
    else:
        if isinstance(raw_gpus_per, bool):
            raise HTTPException(status_code=422, detail="每实验 GPU 数必须是整数")
        try:
            gpus_per_experiment = int(raw_gpus_per)
        except Exception:
            raise HTTPException(status_code=422, detail="每实验 GPU 数必须是整数")
    if gpus_per_experiment < 1 or gpus_per_experiment > 16:
        raise HTTPException(status_code=422, detail="每实验 GPU 数需在 1–16 之间")
    raw_slots = payload.get("slots")
    if raw_slots:
        if not isinstance(raw_slots, list):
            raise HTTPException(status_code=422, detail="槽位配置错误")
        slots = [_normalize_create_slot_spec(d) for d in raw_slots]
        gpu_labels = [d for d in slots if not _is_cpu_device(d)]
        cpu_count = len(slots) - len(gpu_labels)
        gpu_count = len(gpu_labels)
        if env is not None:
            if gpu_count:
                if not opts["probed"] or not opts["has_gpu"]:
                    raise HTTPException(status_code=422, detail="运行环境尚未探测到可用 GPU，请先在运行环境页测试连接或改用 CPU 并发")
                probed_count = len(opts["gpus"])
                for d in gpu_labels:
                    if (_gpu_slot_index(d) or 0) >= probed_count:
                        raise HTTPException(status_code=422, detail="所选 GPU 不在运行环境可用 GPU 范围内")
                slot_cap = _gpu_slot_cap(opts, gpus_per_experiment)
                if gpu_count > slot_cap:
                    raise HTTPException(status_code=422, detail=f"GPU 并发槽位不能超过运行环境上限 {slot_cap}")
            if cpu_count > opts["cpu_max"]:
                raise HTTPException(status_code=422, detail=f"CPU 槽位数不能超过运行环境上限 {opts['cpu_max']}")
        elif len(slots) > 50:
            detail = "GPU 槽位配置错误" if cpu_count == 0 else "槽位总数不能超过 50"
            raise HTTPException(status_code=422, detail=detail)
        n = len(slots)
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
    if gpus_per_experiment > 1:
        if not slots:
            raise HTTPException(status_code=422, detail="每实验使用多个 GPU 时必须配置 GPU 槽位")
        if any(_is_cpu_device(s) for s in slots):
            raise HTTPException(status_code=422, detail="每实验使用多个 GPU 时槽位只能包含 GPU")
        if len(slots) < gpus_per_experiment:
            raise HTTPException(status_code=422, detail=f"槽位数量至少为每实验 GPU 数 {gpus_per_experiment}")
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
    raw_mode = payload.get("execution_mode")
    if raw_mode is None or raw_mode == "":
        raw_mode = getattr(previous, "execution_mode", None) if previous is not None else None
    mode_value = str(raw_mode or "").strip().lower()
    if mode_value not in ("", "platform", "executor"):
        raise HTTPException(status_code=422, detail="执行方式只支持 platform（平台托管）或 executor（执行者 Agent 监督）")
    execution_mode = "executor" if mode_value == "executor" else "platform"
    continue_optimizing = _parse_continue_optimizing(payload.get("continue_optimizing"), default=bool(previous and previous.continue_optimizing))
    goal = Goal(
        firm_id=project.firm_id, project_id=project.id, config_version_id=ver.id, repeats=repeats,
        version=(previous.version + 1 if previous else 1), name=name, target=target, n=n, slots=slots,
        gpus_per_experiment=gpus_per_experiment,
        execution_mode=execution_mode,
        continue_optimizing=continue_optimizing,
        conditions=conditions or None,
        tests=copy.deepcopy(tests), dataset=copy.deepcopy(ver.dataset), state="待开始",
        best=initial_best, top=0, serial=0, log=[], guide=(previous.guide if previous else ""),
        held=[], from_goal_id=(previous.id if previous else None),
    )
    db.add(goal)
    db.flush()
    if previous:
        previous.state = "已修订"
        _expire_terminal_pending(db, previous)
        _log(previous, "已创建修订目标")
        goal.version = previous.version + 1
    _log(goal, "创建目标（待开始）")
    db.add(AuditLog(firm_id=project.firm_id, user_id=user.id, action="goal.create" if not previous else "goal.revise",
                    detail={"goal_id": goal.id, "project_id": project.id, "target": target, "conditions": conditions,
                "slots": slots, "gpus_per_experiment": gpus_per_experiment,
                "execution_mode": execution_mode, "continue_optimizing": continue_optimizing,
                "from": from_goal_id}))
    db.commit()
    db.refresh(goal)
    _publish(project.firm_id, "goal.updated", goal.id)
    return goal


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
    # 先把「研究中」状态落库并提交，释放写锁；随后的派发要调用协调者模型与远端 SSH，
    # 不能把这些慢操作包在同一个 SQLite 写事务里。
    db.commit()
    try:
        add_file = fill_goal(
            db, goal, settings=settings, transport=transport, raise_on_agent_error=True, respect_hold=False,
            commit_before_model=True,
        )
    except HTTPException as exc:
        # 派发失败：回滚未提交的实验，把目标退回「待开始」并记录失败原因（与原先整事务回滚语义一致）
        db.rollback()
        goal = get_owned_goal(db, user, goal_id)
        goal.state = "待开始"
        _log(goal, f"开始研究失败：{exc.detail}")
        db.add(AuditLog(
            firm_id=goal.firm_id, user_id=user.id, action="goal.start.failed",
            detail={"goal_id": goal.id, "error": str(exc.detail)[:300]},
        ))
        db.commit()
        _publish(goal.firm_id, "goal.updated", goal.id)
        raise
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
                        # 先把「研究中」状态与通知提交，释放写锁；随后的派发要调协调者模型与远端 SSH，
                        # 不能把这些慢操作包在同一个 SQLite 写事务里。
                        try:
                            g.state = "研究中"
                            _clear_stop_fallback(g)
                            try:
                                from app.services import user_notifications

                                user_notifications.emit_goal_state(db2, g, "研究中")
                            except Exception:  # noqa: BLE001 通知失败不影响恢复
                                log.warning("goal %s 恢复通知写入失败", gid, exc_info=True)
                            db2.commit()
                        except Exception:
                            db2.rollback()
                            raise
                        try:
                            fill_goal(
                                db2, g, settings=settings, transport=transport, raise_on_agent_error=True,
                                respect_hold=False, commit_before_model=True,
                            )
                            _log(g, "恢复派发")
                            db2.commit()
                        except HTTPException as exc:
                            # 派发失败：回滚未提交的实验，把目标退回「已暂停」并记录失败原因
                            db2.rollback()
                            g = db2.get(Goal, gid)
                            if g is not None:
                                g.state = "已暂停"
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
    # 结束只读事务再派发：fill_goal 会调协调者模型与远端 SSH，不能把这些慢操作包在同一个事务里
    db.commit()
    with goal_lock:
        added = fill_goal(
            db, goal, settings=settings, transport=transport,
            respect_hold=False, ignore_wait=True, raise_on_agent_error=True,
            commit_before_model=True,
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
                        _expire_terminal_pending(db2, g)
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


def _gpu_slot_index(label) -> int | None:
    """槽位设备标签（形如「GPU 0」）里的 GPU 序号；非法标签返回 None。"""
    text = str(label or "").strip()
    if not text.startswith("GPU "):
        return None
    rest = text[4:].strip()
    return int(rest) if rest.isdigit() else None


def _is_cpu_device(label) -> bool:
    """槽位设备标签是否为 CPU（大小写不敏感）。"""
    return str(label or "").strip().upper() == "CPU"


def _goal_slots(goal: Goal) -> list[str]:
    """目标槽位列表：显式 slots 优先（归一化 CPU 大小写），旧数据 slots=None 按 n 展开为纯 CPU 槽位。"""
    raw = goal.slots if goal.slots else ["CPU"] * max(int(goal.n or 0), 0)
    return ["CPU" if _is_cpu_device(s) else str(s) for s in raw]


def _cpu_slot_count(slots) -> int:
    return sum(1 for s in slots or [] if _is_cpu_device(s))


def _gpu_slot_count(slots) -> int:
    return sum(1 for s in slots or [] if not _is_cpu_device(s))


def _cpu_slot_max(opts: dict) -> int:
    return int(opts.get("cpu_max") or 50)


def _gpu_slot_max(opts: dict) -> int:
    return int(opts.get("slot_max") or 50)


def _gpu_slot_cap(opts: dict, gpu_per: int = 1) -> int:
    """GPU 槽位数量上限：单卡时等于 slot_max；多卡时为 slot_max 组 × 每实验 GPU 数（总槽位不超过 50）。"""
    return min(50, max(1, _gpu_slot_max(opts)) * max(1, int(gpu_per or 1)))


def _probed_gpu_indexes(opts: dict) -> list[int]:
    return [
        g["index"] for g in (opts.get("gpus") or [])
        if isinstance(g, dict) and isinstance(g.get("index"), int)
    ]


def _normalize_device(value) -> str:
    """规范化指定设备：CPU（大小写不敏感）或 GPU <序号>；非法返回 422。"""
    if not isinstance(value, str):
        raise HTTPException(status_code=422, detail="设备必须是字符串，形如「CPU」或「GPU 0」")
    text = value.strip()
    if text.upper() == "CPU":
        return "CPU"
    return _normalize_gpu_device(value)


def _normalize_create_slot_spec(value) -> str:
    """新建目标时校验并规范化槽位条目：允许 CPU（大小写不敏感）与「GPU <序号>」。"""
    if not isinstance(value, str):
        raise HTTPException(status_code=422, detail="设备槽位格式应为 CPU 或 GPU 编号")
    text = value.strip()
    if _is_cpu_device(text):
        return "CPU"
    if not text.startswith("GPU "):
        raise HTTPException(status_code=422, detail="设备槽位格式应为 CPU 或 GPU 编号")
    rest = text[4:].strip()
    if not rest.isdigit():
        raise HTTPException(status_code=422, detail="设备槽位格式应为 CPU 或 GPU 编号")
    return f"GPU {int(rest)}"


def _gpu_resource_options(db: Session, goal: Goal) -> dict:
    """目标所属项目绑定的训练环境资源选项；未绑定或环境已删除时按模拟模式（slot_max=50）。"""
    project = goal.project
    env = None
    if project is not None and project.env_id:
        env = db.get(TrainingEnv, project.env_id)
        if env is not None and env.owner_id != project.owner_id:
            env = None
    return training_env.resource_options(env)


def _slot_options(goal: Goal, opts: dict) -> list[dict]:
    """目标详情页加槽位菜单：始终含 CPU（可多次追加），其后为探测到的 GPU 全量（含未使用）；
    无探测数据（模拟模式 / 未探测）时回退到当前 slots 去重后的非 CPU 设备。"""
    slots = _goal_slots(goal)
    counts: dict[str, int] = {}
    for label in slots:
        counts[label] = counts.get(label, 0) + 1
    multi_gpu = goal_gpu_count(goal) > 1
    out: list[dict] = [] if multi_gpu else [{
        "device": "CPU", "index": None, "name": "", "label": "CPU",
        "slots": counts.get("CPU", 0), "kind": "cpu",
    }]
    probed = [
        g for g in (opts.get("gpus") or [])
        if isinstance(g, dict) and isinstance(g.get("index"), int)
    ]
    if probed:
        for g in probed:
            key = f"GPU {g['index']}"
            out.append({
                "device": key,
                "index": g["index"],
                "name": str(g.get("name") or ""),
                "label": str(g.get("label") or key),
                "slots": counts.get(key, 0),
                "kind": "gpu",
            })
        return out
    seen: set[str] = {"CPU"}
    for label in slots:
        if label in seen:
            continue
        seen.add(label)
        out.append({
            "device": label,
            "index": _gpu_slot_index(label),
            "name": "",
            "label": label,
            "slots": counts.get(label, 0),
            "kind": "gpu",
        })
    return out


def _gpu_append_device(slots: list[str], opts: dict) -> str:
    """追加槽位时选卡：优先未占用的已探测 GPU（index 升序），其次补最少使用的已有 GPU。"""
    used = [i for i in (_gpu_slot_index(s) for s in slots) if i is not None]
    probed = _probed_gpu_indexes(opts)
    unused = [i for i in probed if i not in used]
    if unused:
        return f"GPU {unused[0]}"
    counts: dict[int, int] = {}
    order: list[int] = []
    for i in used:
        if i not in counts:
            counts[i] = 0
            order.append(i)
        counts[i] += 1
    if not order:
        return "GPU 0"
    # 没有环境 / 未探测到 GPU（模拟模式）时允许重复已有设备标签；同次数按 slots 首次出现顺序
    candidates = [i for i in order if i in probed] or order
    return f"GPU {min(candidates, key=lambda i: counts[i])}"


def _auto_append_slots(slots: list[str], opts: dict, count: int, *, gpu_only: bool = False,
                       gpu_slot_cap: int | None = None) -> list[str]:
    """无 device 时自动追加 count 个槽位：有 GPU 可加优先 GPU（受 slot_max 限制），到上限后剩余加到 CPU（受 cpu_max 限制）。

    gpu_only=True（多 GPU 目标）时只允许追加 GPU，不能落到 CPU 槽位。
    """
    probed = _probed_gpu_indexes(opts)
    slot_max = _gpu_slot_cap(opts) if gpu_slot_cap is None else int(gpu_slot_cap)
    cpu_max = _cpu_slot_max(opts)
    added: list[str] = []
    for _ in range(count):
        gpu_count = _gpu_slot_count(slots)
        cpu_count = _cpu_slot_count(slots)
        gpu_capable = bool(probed) or gpu_count > 0
        if gpu_capable and gpu_count < slot_max:
            picked = _gpu_append_device(slots, opts)
            slots.append(picked)
            added.append(picked)
            continue
        if gpu_only:
            raise HTTPException(
                status_code=409,
                detail=f"每实验需要多张 GPU，槽位只能增加 GPU；GPU 槽位数已达运行环境上限 {slot_max}（当前 {gpu_count} 个）",
            )
        if cpu_count < cpu_max:
            slots.append("CPU")
            added.append("CPU")
            continue
        if gpu_capable:
            if gpu_count >= slot_max and cpu_count >= cpu_max:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"槽位数已达上限：CPU 槽位数不能超过上限 {cpu_max}（当前 {cpu_count} 个），"
                        f"GPU 槽位数不能超过运行环境上限 {slot_max}（当前 {gpu_count} 个，最多可加到 {slot_max} 个）"
                    ),
                )
            raise HTTPException(
                status_code=409,
                detail=(
                    f"GPU 槽位数不能超过运行环境上限 {slot_max}（当前 {gpu_count} 个，最多可加到 {slot_max} 个）；"
                    f"CPU 槽位数不能超过上限 {cpu_max}（当前 {cpu_count} 个）"
                ),
            )
        raise HTTPException(
            status_code=409,
            detail=f"CPU 槽位数不能超过上限 {cpu_max}（当前 {cpu_count} 个）",
        )
    return added


def _valid_held(goal: Goal, cur: int) -> set[int]:
    return {
        s for s in (goal.held or [])
        if isinstance(s, int) and not isinstance(s, bool) and 1 <= s <= cur
    }


def _plan_removed_slots(goal: Goal, cur: int, new_n: int, *, ignore_held: bool = False) -> tuple[list[int], list[int]]:
    """计算减少槽位要移除的旧槽位序号（按移除顺序：从编号最大的未冻结槽位起逐个移除）与重编号后的冻结槽位。

    非历史目标：冻结槽位保留，移除编号最大的未冻结槽位，剩余槽位压缩保留原顺序，
    冻结槽位重编号为压缩后的新序号（旧序号减去排在它前面被移除的槽位数）。
    历史目标（ignore_held=True）：冻结遗留不阻止也不重编号，沿用从末尾裁剪。
    """
    k = cur - new_n
    if ignore_held:
        return list(range(cur, new_n, -1)), list(goal.held or [])
    held = _valid_held(goal, cur)
    removable = [s for s in range(cur, 0, -1) if s not in held]
    if k > len(removable):
        if not removable:
            raise HTTPException(
                status_code=409,
                detail="没有可减少的非冻结槽位：当前所有槽位均已冻结，请先解冻后再减少",
            )
        raise HTTPException(
            status_code=409,
            detail=(
                f"没有足够的非冻结槽位可减少（当前冻结 {len(held)} 个，"
                f"最多可减少到 {cur - len(removable)} 个）"
            ),
        )
    removed = removable[:k]
    new_held = sorted(h - sum(1 for r in removed if r < h) for h in held)
    return removed, new_held


def _removed_slots_running_guard(db: Session, goal: Goal, removed: list[int]) -> None:
    """减少槽位前校验：被移除的槽位（旧序号）上不能还有运行中的实验。"""
    removed_set = set(removed)
    busy = sorted({
        s for e in _exps(db, goal)
        if e.state == "running"
        for s in experiment_slot_indices(e)
        if s in removed_set
    })
    if busy:
        raise HTTPException(
            status_code=409,
            detail=f"槽位 {'、'.join(str(s) for s in busy)} 上有运行中的实验，请先停止后再减少槽位",
        )


def _remap_running_slot_refs(db: Session, goal: Goal, removed: list[int]) -> None:
    """压缩槽位后，把仍保留槽位上的运行中实验的 slot/slot_indices 同步重编号，避免悬空引用。

    devices 与槽位顺序对齐，压缩只删除槽位而不改变保留槽位的设备标签，故 devices 不变。
    已结束的历史实验 slot 记录保持原样不改写。
    """
    if not removed:
        return
    removed_set = set(removed)
    for e in _exps(db, goal):
        if e.state != "running":
            continue
        old = experiment_slot_indices(e)
        if any(s in removed_set for s in old):
            continue  # 由 _removed_slots_running_guard 拒绝
        mapped = [s - sum(1 for r in removed if r < s) for s in old]
        if mapped == old:
            continue
        e.slot = mapped[0]
        if isinstance(e.slot_indices, list) and e.slot_indices:
            e.slot_indices = mapped


def _normalize_gpu_device(value) -> str:
    """校验指定 GPU：必须是字符串且 strip 后形如「GPU <非负整数>」；返回规范化标签。"""
    if not isinstance(value, str):
        raise HTTPException(status_code=422, detail="GPU 设备必须是字符串，形如「GPU 0」")
    text = value.strip()
    index = _gpu_slot_index(text)
    if index is None:
        raise HTTPException(status_code=422, detail="GPU 设备格式不正确，应为「GPU <序号>」")
    return f"GPU {index}"


def _ensure_gpu_device_available(slots: list[str], opts: dict, device: str) -> None:
    """校验指定 GPU 在可选范围内：已探测时须在探测列表内，模拟模式须是目标已有设备。"""
    probed = [
        g["index"] for g in (opts.get("gpus") or [])
        if isinstance(g, dict) and isinstance(g.get("index"), int)
    ]
    if probed:
        if _gpu_slot_index(device) not in probed:
            raise HTTPException(status_code=422, detail="所选 GPU 不在运行环境可用 GPU 范围内")
    elif device not in slots:
        raise HTTPException(status_code=422, detail="模拟模式下只能选择目标已有的 GPU 设备")


def _adjust_slots(db: Session, goal: Goal, payload: dict, opts: dict, *, ignore_held: bool = False) -> dict | None:
    """统一槽位增减（n = len(slots)，槽位序号 1..n 对应 slots[序号 - 1]）；无变化返回 None。

    纯 CPU 旧目标（slots=None）且未指定 device、也没有 GPU 可加时保持旧语义（n 按 1–50 钳制，
    日志「调整并发」且不改写 slots）；其余情况按统一槽位模型：增加可指定 CPU / GPU（一次一个），
    或自动选卡（GPU 优先，到 slot_max 后剩余加 CPU，受 cpu_max 约束）；减少时非历史目标移除编号最大的
    未冻结槽位（压缩剩余槽位并重编号冻结槽位），历史目标（ignore_held）从末尾裁剪且不改冻结遗留。
    返回值带 "held"（调整后的冻结槽位列表）。
    不在此处改写 goal，由调用方先登记【槽位调整】通知再落库。
    """
    slots_explicit = bool(goal.slots)
    device_present = payload.get("device") is not None
    slots = _goal_slots(goal)
    cur = len(slots)
    has_gpu_option = bool(_probed_gpu_indexes(opts)) or _gpu_slot_count(slots) > 0
    if not slots_explicit and not device_present and not has_gpu_option:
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
            return None
        if new < cur:
            removed_idx, new_held = _plan_removed_slots(goal, cur, new, ignore_held=ignore_held)
            if not ignore_held:
                _remap_running_slot_refs(db, goal, removed_idx)
            added = []
            removed = ["CPU"] * len(removed_idx)
        else:
            new_held = list(goal.held or [])
            added = ["CPU"] * (new - cur)
            removed = []
        _log(goal, f"调整并发 {cur} → {new}")
        return {
            "old": cur, "new": new, "slots": None, "slot_mode": False,
            "added": added, "removed": removed, "held": new_held,
        }
    if "n" in payload:
        try:
            new = int(payload["n"])
        except Exception:
            raise HTTPException(status_code=422, detail="槽位数必须是整数")
    else:
        try:
            new = cur + int(payload.get("delta", 0))
        except Exception:
            raise HTTPException(status_code=422, detail="槽位变化量必须是整数")
    device = None
    gpu_per = goal_gpu_count(goal)
    if device_present:
        device = _normalize_device(payload["device"])
        if new != cur + 1:
            raise HTTPException(status_code=422, detail="指定设备时一次只能增加一个槽位")
        if gpu_per > 1 and _is_cpu_device(device):
            raise HTTPException(status_code=422, detail=f"本目标每实验需要 {gpu_per} 张 GPU，槽位只能添加 GPU")
    if new == cur:
        return None
    min_slots = gpu_per if gpu_per > 1 else 1
    if new < min_slots:
        raise HTTPException(
            status_code=422,
            detail=f"每实验需要 {gpu_per} 张 GPU，至少保留 {min_slots} 个槽位" if gpu_per > 1 else "至少保留 1 个槽位",
        )
    if new > cur:
        # 上限只约束「增加」：环境上限被下调到低于当前槽位数时，仍允许逐步减少
        if device is not None:
            if _is_cpu_device(device):
                cpu_max = _cpu_slot_max(opts)
                cpu_count = _cpu_slot_count(slots)
                if cpu_count + 1 > cpu_max:
                    raise HTTPException(
                        status_code=409,
                        detail=f"CPU 槽位数不能超过上限 {cpu_max}（当前 {cpu_count} 个）",
                    )
                slots.append("CPU")
            else:
                slot_max = _gpu_slot_cap(opts, gpu_per)
                gpu_count = _gpu_slot_count(slots)
                if gpu_count + 1 > slot_max:
                    raise HTTPException(
                        status_code=409,
                        detail=f"GPU 槽位数不能超过运行环境上限 {slot_max}（当前 {gpu_count} 个，最多可加到 {slot_max} 个）",
                    )
                _ensure_gpu_device_available(slots, opts, device)
                slots.append(device)
            added = [device]
        else:
            added = _auto_append_slots(
                slots, opts, new - cur, gpu_only=gpu_per > 1, gpu_slot_cap=_gpu_slot_cap(opts, gpu_per),
            )
        _log(goal, f"调整槽位 {cur} → {new}（新增 {'、'.join(added)}）")
        return {
            "old": cur, "new": new, "slots": slots, "slot_mode": True,
            "added": added, "removed": [], "held": list(goal.held or []),
        }
    removed_idx, new_held = _plan_removed_slots(goal, cur, new, ignore_held=ignore_held)
    _removed_slots_running_guard(db, goal, removed_idx)
    if not ignore_held:
        _remap_running_slot_refs(db, goal, removed_idx)
    removed_set = set(removed_idx)
    removed = [slots[i - 1] for i in removed_idx]
    new_slots = [s for i, s in enumerate(slots, 1) if i not in removed_set]
    _log(goal, f"调整槽位 {cur} → {new}（移除 {'、'.join(removed)}）")
    return {
        "old": cur, "new": new, "slots": new_slots, "slot_mode": True,
        "added": [], "removed": removed, "held": new_held,
    }


def _slot_devices_summary(slots) -> str:
    """按 slots 计数展示设备占用：CPU×2、GPU 0×1（顺序按首次出现）。"""
    counts: dict[str, int] = {}
    for label in slots or []:
        key = "CPU" if _is_cpu_device(label) else str(label)
        counts[key] = counts.get(key, 0) + 1
    return "、".join(f"{k}×{v}" for k, v in counts.items()) or "无"


def _slot_change_text(slot_mode: bool, old: int, new: int, slots: list, added: list, removed: list) -> str:
    """所有者增减槽位 / 调整并发后发给协调者对话的【槽位调整】事件正文。"""
    from app.services.notices import SLOT_CHANGE_PREFIX

    if slot_mode:
        detail = _slot_devices_summary(slots)
        if new > old:
            return (f"{SLOT_CHANGE_PREFIX}所有者新增槽位：共 {new} 个槽位（{detail}），"
                    f"{old} → {new}；新增 {'、'.join(added) or '无'}。"
                    "如需利用新槽位请按方向派发实验")
        return (f"{SLOT_CHANGE_PREFIX}所有者减少槽位：共 {new} 个槽位（{detail}），"
                f"{old} → {new}；已移除 {'、'.join(removed) or '无'}；"
                "被移除槽位上的运行中实验已停止或本来空闲")
    verb = "增加" if new > old else "减少"
    return f"{SLOT_CHANGE_PREFIX}所有者{verb}并发：{old} → {new}（当前共 {new} 个并发槽位）"


def _slot_change_event(old: int, new: int, slots: list, added: list, removed: list, held: list | None = None) -> dict:
    """goal.slots.changed 事件载荷：delta、新槽位数、本次变动的设备、调整后设备汇总与冻结槽位。"""
    return {
        "delta": new - old,
        "n": new,
        "old_n": old,
        "device": added[-1] if added else (removed[-1] if removed else "CPU"),
        "added": list(added),
        "removed": list(removed),
        "devices": _slot_devices_summary(slots),
        "slots": list(slots),
        "held": list(held or []),
    }


def adjust_concurrency(db: Session, user: User, goal_id: int, payload: dict, *, settings=None, transport=None) -> Goal:
    """调整并发 / 槽位：统一槽位模型下 n = len(slots)，末位增删，已有设备顺序不变。

    纯 CPU 旧目标（slots=None 且无 GPU 可加、未指定 device）保持 1–50 并发语义；
    其他目标可给同一目标混合追加 CPU 与多个 GPU 槽位（每卡可多槽位）。
    请求路径只做短事务写入：不获取全局 goal_lock，也不调用 fill_goal（请求内与后台都不补位派发，
    不调用协调者模型 / SSH）；真正发生变化时给协调者写一条【槽位调整】事件
    （研究中「排队中」，否则「仅记录」），由协调者按新并发与方向自行决定是否派发实验，
    并发布 goal.updated / goal.slots.changed 供前端刷新；notices.collect 不再为同一变化补通用通知。

    并发权衡：去掉 goal_lock 后本接口与调度 tick 之间可能存在极小的派发窗口（tick 已读到旧
    n/slots 时本接口提交）；SQLite 写事务串行保证不丢更新，tick 下一轮会按最新 n/slots 校正。
    保留 settings / transport 参数仅为兼容现有路由调用，本接口不再使用它们。
    """
    # 重新读取最新 goal 后再校验并写入短事务，避免在旧快照上改动槽位 / 并发
    db.expire_all()
    goal = get_owned_goal(db, user, goal_id)
    _ensure_no_pending(goal)
    if goal.archived_at is not None:
        raise HTTPException(status_code=409, detail="已归档目标只读保留，不能调整槽位或并发")
    # 已结束的历史目标（已终止 / 已达成 / 已修订）仍允许所有者增减槽位（例如修订后以更多槽位重新开始）：
    # 这类目标不再派发实验，冻结槽位只是研究中人工干预的遗留，不阻止调整；仅写「仅记录」通知。
    # 非历史目标存在冻结槽位时也可调整非冻结部分：增加总是允许（新槽位追加在末尾）；
    # 减少移除编号最大的未冻结槽位（压缩剩余槽位并重编号冻结槽位），无可用非冻结槽位时拒绝。
    finished = goal.state in FINISHED_GOAL_STATES
    if not finished:
        if goal.state not in ("待开始", "研究中", "已暂停"):
            raise _transition_error(goal, "调整槽位" if goal.slots else "调整并发")
    from app.services import notices as notices_svc

    opts = _gpu_resource_options(db, goal)
    changes = _adjust_slots(db, goal, payload, opts, ignore_held=finished)
    if changes is None:
        return goal
    old, new = changes["old"], changes["new"]
    slot_mode = changes["slot_mode"]
    new_slots = changes["slots"]
    added = list(changes["added"])
    removed = list(changes["removed"])
    new_held = changes.get("held")
    logical_slots = new_slots if new_slots is not None else ["CPU"] * new
    # 先登记【槽位调整】通知，再改写 goal.slots / goal.n / goal.held：notices.collect 依据 db.info 标记跳过
    # 同一目标的通用「目标状态…并发…冻结…」通知（冻结槽位重编号已随专用事件说明）；若 state 同时变化，collect 仍照常写通用通知
    notice_text = _slot_change_text(slot_mode, old, new, logical_slots, added, removed)
    k = goal_gpu_count(goal)
    if k > 1:
        notice_text += f"；每实验占用 {k} GPU，最多可并发 {goal_effective_concurrency(goal)} 组实验"
    db.add(CoordinatorNotice(
        goal_id=goal.id,
        firm_id=goal.firm_id,
        state="排队中" if goal.state == "研究中" else "仅记录",
        text=notice_text,
    ))
    db.info[notices_svc.SLOT_NOTICE_MARK] = goal.id
    try:
        goal.slots = new_slots if slot_mode else None
        goal.n = new
        if new_held is not None:
            goal.held = new_held
        db.commit()
    finally:
        db.info.pop(notices_svc.SLOT_NOTICE_MARK, None)
    _publish(goal.firm_id, "goal.updated", goal.id)
    _publish(goal.firm_id, "goal.slots.changed", goal.id,
             _slot_change_event(old, new, logical_slots, added, removed, new_held))
    return goal


@with_goal_lock
def set_gpus_per_experiment(db: Session, user: User, goal_id: int, raw_value) -> Goal:
    """修改目标「每实验 GPU 数」；多卡要求槽位全部为 GPU 且数量足够，运行中实验存在时禁止改动。"""
    db.expire_all()
    goal = get_owned_goal(db, user, goal_id)
    _ensure_no_pending(goal)
    if goal.state not in ("待开始", "研究中", "已暂停"):
        raise _transition_error(goal, "修改每实验 GPU 数")
    if isinstance(raw_value, bool):
        raise HTTPException(status_code=422, detail="每实验 GPU 数必须是整数")
    try:
        new_k = int(raw_value)
    except Exception:
        raise HTTPException(status_code=422, detail="每实验 GPU 数必须是整数")
    if new_k < 1 or new_k > 16:
        raise HTTPException(status_code=422, detail="每实验 GPU 数需在 1–16 之间")
    old_k = goal_gpu_count(goal)
    if new_k == old_k:
        return goal
    slots = _goal_slots(goal)
    if new_k > 1:
        if not goal.slots:
            raise HTTPException(status_code=422, detail="每实验使用多个 GPU 时必须配置 GPU 槽位")
        if any(_is_cpu_device(s) for s in slots):
            raise HTTPException(status_code=422, detail="每实验使用多个 GPU 时槽位只能包含 GPU")
        if len(slots) < new_k:
            raise HTTPException(status_code=422, detail=f"槽位数量至少为每实验 GPU 数 {new_k}")
    if any(e.state == "running" for e in _exps(db, goal)):
        raise HTTPException(status_code=409, detail="有运行中的实验时不能修改每实验 GPU 数，请先等待实验结束或暂停/停止后再改")
    goal.gpus_per_experiment = new_k
    effective = goal_effective_concurrency(goal)
    _log(goal, f"调整每实验 GPU 数 {old_k} → {new_k}（当前共 {len(slots)} 个槽位，最多可并发 {effective} 组实验）")
    db.add(CoordinatorNotice(
        goal_id=goal.id,
        firm_id=goal.firm_id,
        state="排队中" if goal.state == "研究中" else "仅记录",
        text=(
            f"【槽位调整】所有者将每实验 GPU 数调整为 {new_k} 张（当前共 {len(slots)} 个槽位，"
            f"最多可并发 {effective} 组实验）；请按新的资源规格派发实验"
        ),
    ))
    db.add(AuditLog(
        firm_id=goal.firm_id, user_id=user.id, action="goal.gpus_per_experiment",
        detail={"goal_id": goal.id, "old": old_k, "new": new_k},
    ))
    db.commit()
    db.refresh(goal)
    _publish(goal.firm_id, "goal.updated", goal.id)
    _publish(goal.firm_id, "goal.slots.changed", goal.id, {
        "gpus_per_experiment": new_k,
        "effective_concurrency": effective,
        "slots": list(goal.slots or []),
        "n": goal.n,
    })
    return goal


def set_execution_mode(db: Session, user: User, goal_id: int, raw_value) -> Goal:
    """修改目标「执行方式」：platform=平台托管，executor=执行者 Agent 监督（对之后派发的实验生效）。"""
    db.expire_all()
    goal = get_owned_goal(db, user, goal_id)
    _ensure_no_pending(goal)
    if goal.state not in ("待开始", "研究中", "已暂停"):
        raise _transition_error(goal, "修改执行方式")
    value = str(raw_value or "").strip().lower()
    if value not in ("platform", "executor"):
        raise HTTPException(status_code=422, detail="执行方式只支持 platform（平台托管）或 executor（执行者 Agent 监督）")
    old = "executor" if str(getattr(goal, "execution_mode", "") or "") == "executor" else "platform"
    if value == old:
        return goal
    label = {"platform": "平台托管", "executor": "执行者 Agent 监督"}
    goal.execution_mode = value
    _log(goal, f"调整执行方式 {label[old]} → {label[value]}（对之后派发的实验生效）")
    db.add(CoordinatorNotice(
        goal_id=goal.id,
        firm_id=goal.firm_id,
        state="排队中" if goal.state == "研究中" else "仅记录",
        text=(
            f"【执行方式调整】所有者将实验执行方式调整为「{label[value]}」；"
            + (
                "后续实验在训练期间执行者会话保持在线，训练结束后由执行者 Agent 检查状态、"
                "评估 checkpoint 并决定收口（平台继续轮询指标/日志并保留兜底收口）。"
                if value == "executor"
                else "后续实验由平台轮询并在训练结束后自动评估收口。"
            )
        ),
    ))
    db.add(AuditLog(
        firm_id=goal.firm_id, user_id=user.id, action="goal.execution_mode",
        detail={"goal_id": goal.id, "old": old, "new": value},
    ))
    db.commit()
    db.refresh(goal)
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


GUIDE_MAX_LEN = 2000


def _set_guidance(db: Session, user: User, goal_id: int, payload: dict) -> Goal:
    """快速保存约束限制：不获取 goal_lock，避免被调度线程的模型调用阻塞。

    guide 允许留空表示「不设置约束限制」：空串或纯空白按清除处理，写入空串而不是报错，
    这样清除后协调者 / 执行者 Agent 的 system prompt 不再带【约束限制（硬约束）】块。
    """
    goal = get_owned_goal(db, user, goal_id)
    if goal.state in ("已终止", "已修订", "已达成"):
        raise _transition_error(goal, "人工干预")
    guide = str(payload.get("guide", "") or "").strip()
    if len(guide) > GUIDE_MAX_LEN:
        raise HTTPException(status_code=422, detail=f"约束限制不能超过 {GUIDE_MAX_LEN} 字")
    if guide:
        goal.guide = guide
        _log(goal, f"人工干预 · 更新约束限制 · {guide}")
    else:
        goal.guide = ""
        _log(goal, "人工干预 · 清除约束限制")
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
            if freeze:
                for s_idx in experiment_slot_indices(e):
                    if s_idx not in held:
                        held.append(s_idx)
        goal.held = sorted(held)
        if freeze and len(goal.held) >= goal.n:
            goal.state = "干预中"
        released_slots = sorted({s_idx for e in targets for s_idx in experiment_slot_indices(e)})
        slots_text = f"冻结槽位 {goal.held}" if freeze else "释放槽位 " + str(released_slots)
        _log(goal, f"人工干预 · 停止 {'、'.join('#%d' % e.serial for e in targets)} · {slots_text}" + (f" · 原因：{reason}" if reason else "") + (f" · 指导：{guide}" if guide else ""))
        if payload.get("refill", False):
            fill_goal(db, goal, settings=settings, transport=transport, raise_on_agent_error=True, respect_hold=False)
        if settings is not None:
            seconds = float(getattr(settings, "stop_fallback_seconds", 600.0) or 0)
            if seconds > 0:
                # 停止后兜底：10 分钟内协调者从未派发新实验且槽位/目标状态未变时提醒它总结。
                live = [e for e in exps if e.state == "running"]
                used_slots = occupied_slots(live, goal.held)
                free_slots = [s for s in range(1, max(goal.n, 0) + 1) if s not in used_slots]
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
            for s_idx in experiment_slot_indices(e):
                if s_idx not in held:
                    held.append(s_idx)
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
        held = sorted(goal.held or [])
        used_slots = occupied_slots(live, held)
        free_slots = [s for s in range(1, max(goal.n, 0) + 1) if s not in used_slots]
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


TICK_ACTIVE_STATES = ("研究中", "已暂停", "干预中", "达标收尾")


def run_tick(db: Session, firm_id: int | None = None, *, settings=None, transport=None) -> list[int]:
    """调度主循环：本地短阶段持 goal_lock；远端 SSH 轮询在锁外执行；补位/收尾再持短锁。

    目标锁只保护数据库状态变更，不再覆盖 SSH 轮询期间，避免「登记假设」等无关写工具
    被某一轮远端轮询长时间阻塞。
    """
    changed: list[int] = []
    q = select(Goal).where(Goal.state.in_(list(TICK_ACTIVE_STATES)))
    if firm_id is not None:
        q = q.where(Goal.firm_id == firm_id)
    goal_ids = [g.id for g in db.scalars(q).all()]
    db.commit()  # 结束读取事务，避免在锁外阶段持有旧快照
    for gid in goal_ids:
        if controls.pending_action(gid):
            # 有暂停 / 恢复 / 终止操作排队时让出目标锁，优先执行用户操作
            continue
        local_changed = False
        env_ids: list[int] = []
        with goal_lock:
            db.expire_all()
            goal = db.get(Goal, gid)
            if goal is None or goal.state not in TICK_ACTIVE_STATES or controls.pending_action(gid):
                continue
            local_changed, env_ids = tick_goal_local(db, goal, settings=settings, transport=transport)
            db.commit()  # 锁内短事务：释放 SQLite 写锁后再进入远端 I/O
        if local_changed:
            changed.append(gid)
        if env_ids:
            # 远端 SSH 轮询在锁外执行；poll_goal 在 SSH 返回后会结束事务并刷新状态再应用结果
            db.expire_all()
            goal = db.get(Goal, gid)
            if goal is not None and goal.state in TICK_ACTIVE_STATES:
                if tick_goal_remote(db, goal, env_ids, settings=settings, transport=transport):
                    changed.append(gid)
                db.commit()
        with goal_lock:
            db.expire_all()
            goal = db.get(Goal, gid)
            if goal is None or goal.state not in TICK_ACTIVE_STATES or controls.pending_action(gid):
                continue
            if tick_goal_fill_and_finish(
                db, goal, settings=settings, transport=transport, commit_before_model=True,
            ):
                changed.append(gid)
            db.commit()
    for gid in dict.fromkeys(changed):
        g = db.get(Goal, gid)
        if g is not None:
            _publish(g.firm_id, "goal.updated", g.id)
    return list(dict.fromkeys(changed))


def goal_detail(db: Session, user: User, goal_id: int) -> dict:
    pending = controls.pending_action(goal_id)  # 先读待执行动作，再读数据库状态，避免二者交错造成旧状态
    goal = get_goal_or_404(db, user, goal_id)
    project = goal.project
    exps = _exps_light(db, goal, _GOAL_DETAIL_EXP_COLS)
    live = [e for e in exps if e.state == "running"]
    _load_full_exps(db, live)  # experiment_to_dto 需要整行字段；运行中实验数量很少
    hist = [e for e in exps if e.state != "running"]
    by_serial = {e.serial: e for e in exps}
    a = project.domain
    owner = project.owner_id == user.id
    devices: dict[str, dict] = {}
    slot_list = _goal_slots(goal)
    for d in slot_list:
        devices.setdefault(d, {"device": d, "slots": 0, "running": 0})
        devices[d]["slots"] += 1
    for e in live:
        for dev in experiment_devices(e):
            devices.setdefault(dev, {"device": dev, "slots": 0, "running": 0})
            devices[dev]["running"] += 1
    trend = [
        {"serial": e.serial, "metrics": e.metrics, "result": e.result, "test_metrics": e.test_metrics,
         "mode": "real" if e.env_id else "sim", "env_id": e.env_id}
        for e in hist if e.metrics
    ]
    cur_ver = proj.current_version(db, project)
    goal_ver = goal.config_version if goal.config_version is not None else cur_ver
    tt = goal_task_type(goal)
    defs = goal_metric_defs(goal)
    top_exp = by_serial.get(goal.top) if goal.top else None
    tm_top = top_exp.test_metrics if top_exp is not None else None
    conditions = safe_conditions(goal.conditions)
    condition_results = evaluate_conditions(conditions, tm_top) if conditions else []
    env = db.get(TrainingEnv, project.env_id) if project.env_id else None
    if env is not None and env.owner_id != project.owner_id:
        env = None
    opts = training_env.resource_options(env)
    if goal.slots:
        # 统一槽位模型：总上限 = CPU 上限 + GPU 槽位上限，且不小于当前槽位数
        max_concurrency = max(opts["cpu_max"] + opts["slot_max"], len(slot_list))
    else:
        max_concurrency = max(opts["cpu_max"], len(slot_list))
    slot_options = _slot_options(goal, opts)
    from app.services.agent import latest_ok_plan, plan_version_of, recent_runs, run_dto
    from app.services.notices import timeline

    runs = recent_runs(db, goal.id, 5)
    agent_runs = [run_dto(r, owner) for r in runs]
    plan_run = latest_ok_plan(db, goal.id)
    latest_plan = run_dto(plan_run, owner) if plan_run is not None else None
    if latest_plan is not None:
        latest_plan["plan_version"] = plan_version_of(db, plan_run)
    state = controls.apply_pending(goal.state, pending)
    # 脏数据防御：goal.dataset 理论上始终是 {"ver", "rows"}，旧库/手工改库可能写成其它类型
    dataset_ver = goal.dataset.get("ver", 1) if isinstance(goal.dataset, dict) else 1
    return {
        "id": goal.id, "name": goal.name, "project_id": project.id, "project_name": project.name, "domain": a,
        "metric_names": metric_names(goal), "labels": metric_names(goal), "target": goal.target, "desc": desc(goal),
        "archived": goal.archived_at is not None,
        "archived_at": local_str(goal.archived_at),
        "task_type": tt, "task_type_label": task_type_label(tt), "metric_defs": defs,
        "conditions": conditions, "condition_results": condition_results, "best_test_metrics": tm_top,
        "state": state, "n": goal.n, "slots": goal.slots,
        "gpus_per_experiment": goal_gpu_count(goal),
        "execution_mode": "executor" if str(getattr(goal, "execution_mode", "") or "") == "executor" else "platform",
        "effective_concurrency": goal_effective_concurrency(goal),
        "tests": goal.tests,
        "repeats": int(goal.repeats or 1),
        "dataset": copy.deepcopy(goal.dataset) if owner else {"ver": dataset_ver, "rows": [["（共享项目隐藏目录）", "", "", "", 0, ""]]},
        "dataset_version": dataset_ver,
        "best": goal.best, "top": goal.top, "top_exp_id": goal.top and by_serial[goal.top].id if goal.top in by_serial else None,
        "serial": goal.serial, "guide": goal.guide or "", "held": goal.held or [],
        "from_goal_id": goal.from_goal_id,
        "selfcheck_enabled": goal.selfcheck_enabled is not False,
        "continue_optimizing": goal.continue_optimizing is True,
        "continue_optimizing_active": (goal.continue_optimizing is True and state == "研究中"),
        "target_met": goal_target_met(goal, goal.best, tm_top),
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
        "max_concurrency": max_concurrency, "slot_options": slot_options,
        "device_usage": list(devices.values()),
        "live": [experiment_to_dto(goal, e, by_serial) for e in sorted(live, key=lambda e: e.slot)],
        "coordinator_events": (timeline(db, goal) if owner else []) + coordinator_events(exps),
        "slot_history": [
            {"id": e.id, "serial": e.serial, "slot": e.slot,
             "device": " + ".join(devs) or "CPU",
             "slot_indices": experiment_slot_indices(e), "devices": devs,
             "start": local_str(e.created_at), "end": local_str(e.finished_at),
             "state": e.state, "result": e.result}
            for e in exps
            for devs in (experiment_devices(e),)
        ],
        "trend": trend, "log": (goal.log or [])[:100],

        "can_revise": owner and state == "干预中",
        "project_tests": cur_ver.tests,
        "project_dataset_version": cur_ver.dataset.get("ver", 1),
        "project_metric_keys": cur_ver.metric_keys,
        "goal_metric_keys": list(goal_ver.metric_keys or []) if goal_ver is not None else list(cur_ver.metric_keys or []),
        "agent_runs": agent_runs,
        "latest_plan": latest_plan,
    }


def graph_data(db: Session, user: User, goal_id: int, mode: str) -> dict:
    from app.services.reports import build_graph

    goal = get_goal_or_404(db, user, goal_id)
    return build_graph(goal, _exps_light(db, goal, _GRAPH_EXP_COLS), mode)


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
    # 关键字检索要对真实实验逐条解析 direction_name（需 prompt_snapshot），退回整行加载；
    # 常规列表只加载过滤/排序/父实验引用所需列，再对当前页与运行中实验补全整行。
    exps = _exps(db, goal) if q else _exps_light(db, goal, _EXPS_LIST_COLS)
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
    live = sorted([x for x in exps if x.state == "running"], key=lambda e: e.slot)
    if not q:
        _load_full_exps(db, page_items + live)
    return {
        "total": total, "page": page, "page_size": page_size,
        "items": [experiment_to_dto(goal, e, by_serial) for e in page_items],
        "live": [experiment_to_dto(goal, e, by_serial) for e in live],
    }


def delete_goal(db: Session, user: User, goal_id: int) -> dict:
    """删除尚未开始研究、且没有任何实验的目标。"""
    goal = get_owned_goal(db, user, goal_id)
    if goal.state != "待开始":
        raise HTTPException(status_code=409, detail="只有尚未开始研究的目标可以删除；已开始的请使用归档")
    if db.scalar(select(Experiment.id).where(Experiment.goal_id == goal.id).limit(1)) is not None:
        raise HTTPException(status_code=409, detail="该目标已产生实验，不能删除；请改为归档")
    from app.db.base import utcnow
    from app.models import GoalChatMessage, GoalChatSession
    db.query(GoalChatMessage).filter(GoalChatMessage.goal_id == goal.id).delete()
    db.query(GoalChatSession).filter(GoalChatSession.goal_id == goal.id).delete()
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
    _expire_terminal_pending(db, goal)
    _log(goal, "目标已归档：实验、报告与知识库只读保留")
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="goal.archive",
                    detail={"goal_id": goal.id, "name": goal.name, "at": str(goal.archived_at)}))
    db.commit()
    db.refresh(goal)
    return goal_detail(db, user, goal.id)



GOAL_EDITABLE_STATES = ("待开始", "研究中", "已暂停")
# 已结束的历史目标：只读，但所有者仍可增减槽位 / 并发（修订后重新开始时生效）
FINISHED_GOAL_STATES = ("已终止", "已达成", "已修订")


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
        allowed_keys = list(ver.metric_keys or [])
        if any(t is not None and i not in allowed_keys for i, t in enumerate(target)):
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
    # 通知协调者：研究中立即排队触发一轮复核；其它状态仅留记录（恢复研究后不补发旧通知）
    db.add(CoordinatorNotice(
        goal_id=goal.id,
        firm_id=goal.firm_id,
        state="排队中" if goal.state == "研究中" else "仅记录",
        text=_goal_edit_notice_text(goal, changed),
    ))
    db.commit()
    _publish(project.firm_id, "goal.updated", goal.id)
    return goal_detail(db, user, goal.id)


def _goal_edit_notice_text(goal: Goal, changed: list[str]) -> str:
    """所有者修改目标名称 / 指标目标值 / 目标条件后发给协调者的通知正文。"""
    parts: list[str] = []
    if "名称" in changed:
        parts.append(f"新名称「{goal.name}」")
    if "指标值" in changed or "目标条件" in changed:
        requirement = desc(goal) or "（未设置）"
        parts.append(f"当前目标要求：{requirement}")
    return (
        "所有者修改了目标（" + "、".join(changed) + "）：" + "；".join(parts) + "。"
        "请按最新目标要求复核当前计划与后续派发；与在途实验或约束冲突时及时调整并在后续回复中说明。"
    )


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


def set_continue_optimizing(db: Session, user: User, goal_id: int, enabled: bool) -> dict:
    """开启/关闭目标持续优化：仅「研究中」状态生效；待开始 / 研究中 / 已暂停的目标可切换该开关。"""
    goal = get_owned_goal(db, user, goal_id)
    if goal.archived_at is not None:
        raise HTTPException(status_code=409, detail="已归档目标不可修改")
    if goal.state not in GOAL_EDITABLE_STATES:
        raise HTTPException(
            status_code=409,
            detail=f"目标当前状态为「{goal.state}」，不可修改；仅待开始 / 研究中 / 已暂停的目标可修改",
        )
    value = bool(enabled)
    if (goal.continue_optimizing is True) != value:
        goal.continue_optimizing = value
        _log(goal, "已开启目标持续优化：达到预设指标后继续优化" if value else "已关闭目标持续优化：达到预设指标后停止")
        db.add(AuditLog(
            firm_id=goal.firm_id, user_id=user.id, action="goal.continue_optimizing",
            detail={"goal_id": goal.id, "enabled": value},
        ))
        db.add(CoordinatorNotice(
            goal_id=goal.id,
            firm_id=goal.firm_id,
            state="排队中" if goal.state == "研究中" else "仅记录",
            text=(
                "所有者开启了「目标持续优化」：目标处于研究中时，达到预设指标后不要进入达标收尾，继续派发实验寻找比预设更好的结果，"
                "直到所有者手动终止或关闭该选项；目标不在研究中时该设置不生效。"
                if value else
                "所有者关闭了「目标持续优化」：目标处于研究中时，达到预设指标后将按原规则进入达标收尾并结束研究。"
            ),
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
