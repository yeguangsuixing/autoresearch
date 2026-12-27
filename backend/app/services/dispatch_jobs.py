"""实验异步准备：start_experiment 只创建「准备中」实验并立即返回，工作区 / 执行者 Agent / 提交在后台完成。

状态机（Experiment.launch_state）：
- preparing：已创建，后台准备中（state=running，占住槽位，不会被重复派发）
- submitted：真实模式已提交远端训练
- sim：模拟模式已开始推进
- aborted：准备放弃 / 失败（state=interrupted、result=中断），训练未提交

平台默认：执行者 Agent 崩溃、未给出决定或超过轮次 → 不提交训练，按准备失败收口并通知协调者。
每个步骤都用独立短事务，不长时间持有 goal_lock 或数据库事务，也不在锁内跑模型 / SSH。
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

from sqlalchemy import select

from app.models import CoordinatorNotice, Experiment, ExperimentAgentSession, Goal, TrainingEnv
from app.services import agent as agent_svc
from app.services import goals as goals_svc
from app.services import ops as ops_svc
from app.services import experiment_trace, remote_exec, sim, workspace
from app.services.prompts import build_task_prompt

log = logging.getLogger("orbit")

PREPARE_ACTION = "experiment.prepare"
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="dispatch-prep")
_LOCK = threading.Lock()
_FUTURES: dict[int, Future] = {}


def start_preparation(app_state, session_factory, experiment_id: int, idea, settings, *,
                      transport=None) -> bool:
    """把后台准备提交到线程池并立即返回；同一实验重复提交会被忽略。"""
    factory = session_factory or getattr(app_state, "session_factory", None)
    if factory is None:
        raise RuntimeError("缺少数据库会话工厂，无法后台准备实验")
    exp_id = int(experiment_id)
    with _LOCK:
        running = _FUTURES.get(exp_id)
        if running is not None and not running.done():
            return False
        future = _POOL.submit(_prepare, factory, exp_id, dict(idea or {}), settings, transport)
        _FUTURES[exp_id] = future
    future.add_done_callback(lambda _f, key=exp_id: _forget(key))
    return True


def _forget(experiment_id: int) -> None:
    with _LOCK:
        future = _FUTURES.get(experiment_id)
        if future is not None and future.done():
            _FUTURES.pop(experiment_id, None)


def pending_ids() -> list[int]:
    """仍在准备的实验 id（可观测 / 测试用）。"""
    with _LOCK:
        return sorted(k for k, f in _FUTURES.items() if not f.done())


def wait_for_idle(timeout: float = 30.0) -> bool:
    """等待所有在途准备结束（测试与优雅退出用）；返回是否已全部结束。"""
    deadline = time.monotonic() + max(0.0, float(timeout))
    while time.monotonic() < deadline:
        if not pending_ids():
            return True
        time.sleep(0.02)
    return not pending_ids()


def _guard(session_factory, experiment_id: int) -> tuple[str, str]:
    """返回 (状态, 原因)：ok=继续；gone=已被别处收口，静默结束；abort=收口为准备失败。"""
    with session_factory() as db:
        exp = db.get(Experiment, int(experiment_id))
        if exp is None:
            return "gone", "实验已不存在"
        goal = db.get(Goal, exp.goal_id)
        if goal is None:
            return "gone", "目标已不存在"
        if exp.state != "running" or (exp.launch_state or "") != "preparing":
            return "gone", "实验已不在准备中"
        if goal.state != "研究中":
            return "abort", f"目标已{goal.state}，本次准备取消"
        return "ok", ""


def _abort(session_factory, experiment_id: int, reason: str, *, stage: str = "prepare") -> None:
    """准备失败 / 放弃：不提交训练，实验收口为中断并通知协调者。"""
    firm_id = goal_id = 0
    serial = 0
    with session_factory() as db:
        exp = db.get(Experiment, int(experiment_id))
        if exp is None:
            return
        goal = db.get(Goal, exp.goal_id)
        if goal is None:
            return
        if exp.state != "running" or (exp.launch_state or "") != "preparing":
            return  # 已被用户停止 / 终止 / 收口，不覆盖既有结论
        reason = str(reason or "").strip()[:200] or "准备阶段未完成"
        sim.abort_preparation(db, goal, exp, reason)
        firm_id, goal_id, serial = goal.firm_id, goal.id, exp.serial
        db.add(CoordinatorNotice(
            goal_id=goal.id, firm_id=goal.firm_id, state="排队中",
            text=(
                f"【准备失败】实验 #{exp.serial} 未提交训练：{reason}。"
                "本次实验已按中断收口、槽位已释放；确认原因后可用 start_experiment 重新派发。"
            ),
        ))
        ops_svc.record_event(
            db, category="dispatch", action=PREPARE_ACTION, status="abort", actor="system",
            firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
            summary=f"实验 #{exp.serial} 准备失败：{reason}",
            detail={"goal_id": goal.id, "experiment_id": exp.id, "serial": exp.serial,
                    "stage": stage, "reason": reason, "submitted": False},
        )
        sim._notify_goal(
            db, goal, kind="dispatch_failed", title=f"实验 #{exp.serial} 准备失败",
            body=f"{reason}；本次未提交训练，可重新派发。", severity="critical",
            dedupe_key=f"prepare_failed:{goal.id}:{exp.serial}", cooldown_seconds=0,
        )
        db.commit()
    if firm_id:
        goals_svc._publish(firm_id, "goal.updated", goal_id)
    log.info("实验 #%s 准备失败：%s", serial, reason)

def _after_submit(session_factory, experiment_id: int, *, real: bool, note: str = "") -> None:
    """准备成功：写事件、通知协调者并发布目标更新。"""
    firm_id = goal_id = 0
    with session_factory() as db:
        exp = db.get(Experiment, int(experiment_id))
        if exp is None:
            return
        goal = db.get(Goal, exp.goal_id)
        if goal is None:
            return
        firm_id, goal_id = goal.firm_id, goal.id
        if real:
            where = exp.remote_dir or exp.workspace or ""
            text = f"【准备完成】实验 #{exp.serial} 已提交远端训练" + (f"：{where}" if where else "")
        else:
            text = f"【准备完成】实验 #{exp.serial} 已开始模拟推进（准备阶段改动已落地）"
        if note:
            text += f"。执行者 Agent 备注：{note[:160]}"
        db.add(CoordinatorNotice(goal_id=goal.id, firm_id=goal.firm_id, state="排队中", text=text))
        ops_svc.record_event(
            db, category="dispatch", action=PREPARE_ACTION, status="success", actor="system",
            firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
            summary=f"实验 #{exp.serial} 准备完成（{'已提交远端训练' if real else '模拟推进'}）",
            detail={"goal_id": goal.id, "experiment_id": exp.id, "serial": exp.serial,
                    "real": bool(real), "launch_state": exp.launch_state, "note": note[:300]},
        )
        db.commit()
    if firm_id:
        goals_svc._publish(firm_id, "goal.updated", goal_id)


def finish_preparation(session_factory, experiment_id: int, idea: dict | None, *, note: str = "",
                        settings=None, transport=None) -> bool:
    """工作区改动完成后提交训练：真实模式提交远端后台训练，模拟模式直接开始推进。

    供后台准备线程（_prepare）与重启续跑 worker 共用：生成任务书 → 提交/推进 → 通知协调者。
    失败或已被取消时按准备失败收口并返回 False；成功返回 True。
    """
    exp_id = int(experiment_id)
    status, guard_reason = _guard(session_factory, exp_id)
    if status == "gone":
        return False
    if status == "abort":
        _abort(session_factory, exp_id, guard_reason)
        return False
    try:
        idea = dict(idea or {})
        real = False
        with session_factory() as db:
            exp = db.get(Experiment, exp_id)
            goal = db.get(Goal, exp.goal_id)
            project = goal.project
            env = db.get(TrainingEnv, exp.env_id) if exp.env_id else None
            real = bool(exp.env_id) and env is not None
            try:
                ctx = sim.task_prompt_context(
                    goal, exp.serial, exp.slot, exp.kind, exp.device, exp.dataset, bool(exp.warm),
                    agent_idea=idea, real=real, settings=settings, transport=transport,
                    devices=sim.experiment_devices(exp),
                )
                if exp.workspace:
                    ctx["实验工作目录"] = exp.workspace
                exp.prompt_snapshot = build_task_prompt(db, project.owner_id, project, goal, ctx)
                db.commit()
            except Exception as exc:  # noqa: BLE001 任务书生成失败不提交
                db.rollback()
                _abort(session_factory, exp_id,
                       f"任务书生成失败：{str(exc)[:200] or '未知错误'}", stage="prompt")
                return False
            if real:
                launched = False
                submit_error = ""
                try:
                    launched = remote_exec.submit_remote_job(db, settings, project, goal, exp, env)
                except Exception as exc:  # noqa: BLE001 提交异常按失败处理
                    exp.remote_status = "error"
                    submit_error = str(exc)[:200]
                    log.warning("实验 #%s 远端训练提交异常：%s", exp.serial, exc)
                if not launched:
                    detail = submit_error or exp.remote_status or "error"
                    db.rollback()
                    _abort(session_factory, exp_id,
                           f"远端训练提交失败（{detail}）", stage="submit")
                    return False
                sim._goal_log_insert(
                    goal, f"远端训练已提交 #{exp.serial} → {exp.remote_dir or exp.workspace}"
                )
            else:
                sim._goal_log_insert(goal, f"模拟实验已开始推进 #{exp.serial}")
            exp.launch_state = "submitted" if real else "sim"
            db.commit()

        _after_submit(session_factory, exp_id, real=real, note=note)
        if real:
            _wake_executor_supervision(session_factory, exp_id, settings, transport)
        return True
    except Exception as exc:  # noqa: BLE001 提交阶段任何未预期异常都收口，避免实验卡在 preparing
        log.exception("实验 #%s 提交训练异常", exp_id)
        try:
            _abort(session_factory, exp_id, f"后台准备异常：{str(exc)[:200] or '未知错误'}")
        except Exception:  # noqa: BLE001
            log.exception("实验 #%s 准备失败收口也失败", exp_id)
        return False


def _wake_executor_supervision(session_factory, experiment_id: int, settings, transport) -> None:
    """执行者监督模式（execution_mode=executor）：训练提交并开始运行后唤醒执行者监督会话。

    训练期间会话保持：平台写入「训练已提交」状态事件；准备阶段结束时会话仍处于开启状态，
    此处立即投递监督线程（按监督规则重建上下文），不再等待调度 tick，避免训练时长较短时
    监督尚未启动就被平台轮询抢先收口。调度 tick 的 executor_supervisor.ensure_supervision 继续兜底。
    """
    try:
        with session_factory() as db:
            exp = db.get(Experiment, int(experiment_id))
            if exp is None or str(getattr(exp, "execution_mode", "") or "") != "executor":
                return
            goal = db.get(Goal, exp.goal_id)
            if goal is None:
                return
            from app.services import agent as agent_svc
            from app.services import executor_supervisor

            exp_id = int(experiment_id)
            agent_svc.supervision_control(db, exp_id, "wake", settings=settings)
            if executor_supervisor.is_active(exp_id):
                return
            row = db.scalar(
                select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp_id)
            )
            if row is None or str(row.status or "") not in experiment_trace.SESSION_OPEN_STATUSES:
                return
            runtime = row.runtime if isinstance(row.runtime, dict) else {}
            if runtime.get("supervise_done") is True:
                return
            executor_supervisor.start_supervision(
                session_factory, exp_id, settings=settings, transport=transport, resume=False,
            )
    except Exception:  # noqa: BLE001 唤醒失败由调度 tick 兜底启动监督
        log.exception("实验 #%s 唤醒执行者监督会话失败", experiment_id)


def _prepare(session_factory, experiment_id: int, idea: dict, settings, transport) -> None:
    exp_id = int(experiment_id)
    try:
        status, reason = _guard(session_factory, exp_id)
        if status == "gone":
            return
        if status == "abort":
            _abort(session_factory, exp_id, reason)
            return

        # 1) 实验工作目录：真实模式在远端训练环境创建，模拟模式在本地工作区创建
        try:
            with session_factory() as db:
                exp = db.get(Experiment, exp_id)
                goal = db.get(Goal, exp.goal_id)
                project = goal.project
                env = db.get(TrainingEnv, exp.env_id) if exp.env_id else None
                _, stats = workspace.create_experiment_workspace(
                    db, settings, project=project, goal=goal, exp=exp, idea=idea, env=env,
                )
                exp.workspace_stats = dict(stats or {})
                serial = int(exp.serial)
                db.commit()
        except Exception as exc:  # noqa: BLE001 本地 OSError 与远端 SSH 失败统一按准备失败收口
            log.warning("实验 #%s 工作目录创建失败：%s", exp_id, exc)
            _abort(session_factory, exp_id, f"实验工作目录创建失败：{str(exc)[:200] or '未知错误'}",
                   stage="workspace")
            return

        # 2) 执行者 Agent 在实验工作目录里改代码，并决定提交 / 放弃
        decision = "submit"
        note = ""
        reason = ""
        with session_factory() as db:
            exp = db.get(Experiment, exp_id)
            goal = db.get(Goal, exp.goal_id)
            project = goal.project
            try:
                ready = settings is not None and agent_svc.sim_agent_ready(settings, db, project.owner_id)
            except Exception:  # noqa: BLE001 配置判断失败按未启用处理
                ready = False
            if not ready:
                # 未启用执行者 Agent：保持原行为，按协调者方向直接提交（没有可决策的 Agent）
                db.rollback()
                sim._goal_log_insert(goal, f"#{serial} 执行者 Agent 未启用，按协调者方向直接提交")
                db.commit()
            else:
                try:
                    ws_result, ws_run = agent_svc.experiment_workspace_agent(
                        db, goal, exp, idea=idea, settings=settings, transport=transport,
                    )
                except Exception as exc:  # noqa: BLE001 Agent 崩溃不提交训练
                    db.rollback()
                    _abort(session_factory, exp_id,
                           f"执行者 Agent 执行失败：{str(exc)[:200] or '未知错误'}", stage="agent")
                    return
                if ws_run is not None and ws_run.status == "error":
                    err = (ws_run.error or "未知错误")[:200]
                    db.rollback()
                    _abort(session_factory, exp_id, f"执行者 Agent 执行失败：{err}", stage="agent")
                    return
                if not isinstance(ws_result, dict):
                    db.rollback()
                    _abort(session_factory, exp_id,
                           "执行者 Agent 未返回结果（平台默认不提交训练）", stage="agent")
                    return
                decision = str(ws_result.get("decision") or "")
                note = str(ws_result.get("note") or "").strip()[:600]
                reason = str(ws_result.get("reason") or "").strip()[:600]
                summary = str(ws_result.get("summary") or "").strip()
                if summary:
                    exp.workspace_note = summary
                db.commit()
        if decision == "abort":
            _abort(session_factory, exp_id, reason or "执行者 Agent 决定放弃本次准备", stage="agent")
            return
        if decision != "submit":
            _abort(session_factory, exp_id,
                   "执行者 Agent 未给出提交或放弃的决定（平台默认不提交训练）", stage="agent")
            return

        # 3) 生成任务书并提交：真实模式提交远端后台训练，模拟模式直接开始推进
        finish_preparation(
            session_factory, exp_id, idea, note=note, settings=settings, transport=transport,
        )
    except Exception as exc:  # noqa: BLE001 后台线程任何未预期异常都收口，避免实验卡在 preparing
        log.exception("实验 #%s 后台准备异常", exp_id)
        try:
            _abort(session_factory, exp_id, f"后台准备异常：{str(exc)[:200] or '未知错误'}")
        except Exception:  # noqa: BLE001
            log.exception("实验 #%s 准备失败收口也失败", exp_id)