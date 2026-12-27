"""执行者 Agent 监督（execution_mode=executor）的运行管理。

训练/评估阶段交给执行者 Agent 接管：
- 调度 tick 发现处于训练阶段（launch_state=submitted）的 executor 模式实验且没有活跃监督线程时，
  调用 ``start_supervision`` 在独立线程池里运行监督会话（agent.experiment_supervisor_agent）；
- 平台轮询（remote_exec.poll_goal）继续采集日志 / 指标 / checkpoint 作为事实源，但训练结束时
  若监督线程仍在运行则暂不收口，由监督会话评估并调用收口；
- 监督线程结束或异常退出后，若训练已退出 / 消失且实验仍 running，则按平台默认规则兜底收口；
- 服务重启时由 experiment_trace 的续跑流程重新投递监督会话。
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

from sqlalchemy import select

from app.db.base import utcnow
from app.models import Experiment, ExperimentAgentSession, Goal, TrainingEnv

log = logging.getLogger("orbit")

_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="executor-supervise")
_LOCK = threading.Lock()
_FUTURES: dict[int, Future] = {}
# 执行者 Agent 未启用 / 未配置模型的实验：本进程内不再重复尝试启动监督（平台轮询兜底）
_SKIPPED: set[int] = set()


def is_active(experiment_id: int) -> bool:
    with _LOCK:
        fut = _FUTURES.get(int(experiment_id))
        return fut is not None and not fut.done()


def pending_ids() -> list[int]:
    with _LOCK:
        return sorted(k for k, f in _FUTURES.items() if not f.done())


def wait_for_idle(timeout: float = 30.0) -> bool:
    """等待所有在途监督线程结束（测试与优雅退出用）。"""
    deadline = time.monotonic() + max(0.0, float(timeout))
    while time.monotonic() < deadline:
        if not pending_ids():
            return True
        time.sleep(0.02)
    return not pending_ids()


def reset_state() -> None:
    """清空进程内状态（测试用）。"""
    with _LOCK:
        _SKIPPED.clear()


def _forget(experiment_id: int) -> None:
    with _LOCK:
        fut = _FUTURES.get(experiment_id)
        if fut is not None and fut.done():
            _FUTURES.pop(experiment_id, None)


def start_supervision(session_factory, experiment_id: int, settings=None, transport=None, *,
                      resume: bool = False) -> bool:
    """提交一次执行者监督会话；同一实验已有在途监督时忽略。"""
    if session_factory is None:
        return False
    exp_id = int(experiment_id)
    with _LOCK:
        running = _FUTURES.get(exp_id)
        if running is not None and not running.done():
            return False
        _SKIPPED.discard(exp_id)
        future = _POOL.submit(_run, session_factory, exp_id, settings, transport, resume)
        _FUTURES[exp_id] = future
    future.add_done_callback(lambda _f, key=exp_id: _forget(key))
    return True


def ensure_supervision(db, goal: Goal, exps: list[Experiment], *, session_factory,
                       settings=None, transport=None) -> list[int]:
    """调度 tick 兜底：为训练阶段、尚无活跃监督线程的 executor 模式实验启动监督。

    以下情况跳过：实验不在运行 / 非 executor / 未提交远端 / 已有活跃监督线程 / 会话正在续跑（resuming）/
    已进入过监督阶段（phase=supervise，监督会话已结束则由平台轮询兜底收口）/ 本进程已判定 Agent 不可用。
    """
    started: list[int] = []
    if session_factory is None:
        return started
    for exp in exps:
        if exp.state != "running" or exp.id is None:
            continue
        if str(getattr(exp, "execution_mode", "") or "") != "executor":
            continue
        if str(getattr(exp, "launch_state", "") or "") != "submitted" or not getattr(exp, "env_id", None):
            continue
        exp_id = int(exp.id)
        if is_active(exp_id):
            continue
        with _LOCK:
            if exp_id in _SKIPPED:
                continue
        row = db.scalar(
            select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp_id)
        )
        if row is not None:
            status = str(row.status or "")
            runtime = row.runtime if isinstance(row.runtime, dict) else {}
            if status == "resuming" or runtime.get("supervise_done") is True:
                continue
        if start_supervision(session_factory, exp_id, settings=settings, transport=transport, resume=False):
            started.append(exp_id)
    return started


def _close_session_if_open(session_factory, experiment_id: int, *, status: str, summary: str, error: str = "") -> None:
    try:
        from app.services import experiment_trace

        with session_factory() as db:
            row = db.scalar(
                select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == experiment_id)
            )
            if row is None or str(row.status or "") not in experiment_trace.SESSION_OPEN_STATUSES:
                return
            experiment_trace.finish_session(
                db, experiment_id, status=status, summary=summary, error=error,
            )
            experiment_trace.append_event(
                db, experiment_id, "status", content=(error or summary), status=status,
                meta={"kind": "supervise_closed"},
            )
    except Exception:  # noqa: BLE001 收尾失败只记日志
        log.exception("close supervise session failed #%s", experiment_id)


def _run(session_factory, experiment_id: int, settings, transport, resume: bool) -> None:
    result = None
    agent_available = True
    try:
        with session_factory() as db:
            exp = db.get(Experiment, experiment_id)
            goal = db.get(Goal, exp.goal_id) if exp is not None else None
            if (
                exp is None or goal is None
                or exp.state != "running"
                or str(getattr(exp, "execution_mode", "") or "") != "executor"
            ):
                db.rollback()
                return
            from app.services import agent as agent_svc

            # 结束只读事务，避免监督会话执行期间长时间持有旧快照
            db.rollback()
            exp = db.get(Experiment, experiment_id)
            goal = db.get(Goal, exp.goal_id)
            try:
                result, run = agent_svc.experiment_supervisor_agent(
                    db, goal, exp, settings=settings, transport=transport, resume=resume,
                )
            except Exception:  # noqa: BLE001 监督 Agent 异常：收尾会话后按兜底处理
                log.exception("执行者监督 Agent 执行异常 #%s", experiment_id)
                try:
                    db.rollback()
                except Exception:  # noqa: BLE001
                    pass
                result, run = None, None
                _close_session_if_open(
                    session_factory, experiment_id, status="error",
                    summary="执行者监督会话执行失败，后续由平台兜底收口",
                    error="执行者监督 Agent 执行异常",
                )
            else:
                if result is None and run is None:
                    agent_available = False
    except Exception:  # noqa: BLE001 线程任何异常都不能影响调度
        log.exception("执行者监督线程异常 #%s", experiment_id)
        result = None
        agent_available = False
    if not agent_available:
        with _LOCK:
            _SKIPPED.add(int(experiment_id))
        return
    _finalize_fallback(session_factory, experiment_id, settings, transport, result)


def _finalize_fallback(session_factory, experiment_id: int, settings, transport, result: dict | None) -> None:
    """监督会话结束后的平台收口 / 兜底：

    - 执行者决定 finish：训练已退出 / 消失时按默认规则收口，并采用执行者选定的 checkpoint 与回报；
      训练仍在进行（异常结束会话）时由平台轮询继续，退出后兜底收口；
    - 执行者决定 abort：终止远端进程并按失败收口（无有效指标、不计入最佳）；
    - 未给出决定：训练已退出 / 消失时按平台默认规则兜底收口。
    """
    try:
        with session_factory() as db:
            exp = db.get(Experiment, experiment_id)
            if exp is None or exp.state != "running":
                return
            goal = db.get(Goal, exp.goal_id)
            if goal is None:
                return
            res = result if isinstance(result, dict) else {}
            decision = str(res.get("decision") or "")
            env = db.get(TrainingEnv, exp.env_id) if exp.env_id else None
            from app.services import remote_exec

            if decision == "abort":
                if env is not None:
                    remote_exec.kill_remote_experiment(exp, env, settings=settings)
                if exp.remote_finished_at is None:
                    exp.remote_finished_at = utcnow()
                reason = str(res.get("reason") or "").strip()[:500] or "训练异常"
                from app.services import sim as sim_svc

                exps = db.scalars(
                    select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)
                ).all()
                text = f"执行者监督决定终止并放弃本实验：{reason}"
                extra = str(res.get("note") or "").strip()[:300]
                if extra:
                    text += f"（监督备注：{extra}）"
                sim_svc.finish_experiment(
                    db, goal, exp, exps, settings=settings, transport=transport,
                    metrics=None, real=True, note=text,
                )
                db.commit()
                try:
                    from app.services import goals as goals_svc

                    goals_svc._publish(goal.firm_id, "goal.updated", goal.id)
                except Exception:  # noqa: BLE001
                    pass
                return
            vanished = str(getattr(exp, "remote_status", "") or "") == "vanished"
            if getattr(exp, "remote_exit", None) is None and not vanished:
                # 训练仍在进行：监督会话已结束（或未启动），继续由平台轮询，退出后自动收口
                return
            note = str(res.get("note") or "").strip()[:600]
            chosen_checkpoint = str(res.get("checkpoint") or "").strip() or None
            report_payload = None
            if decision == "finish":
                candidate = {k: str(res.get(k) or "") for k in ("report", "lesson", "next_step", "implementation_summary")}
                if candidate.get("report") or candidate.get("lesson"):
                    report_payload = candidate
            remote_exec.finalize_remote_experiment(
                db, settings, goal, exp, goal.project, env,
                transport=transport, note=note, vanished=vanished,
                chosen_checkpoint=chosen_checkpoint, report_payload=report_payload,
            )
            db.commit()
            try:
                from app.services import goals as goals_svc

                goals_svc._publish(goal.firm_id, "goal.updated", goal.id)
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        log.exception("执行者监督兜底收口失败 #%s", experiment_id)
