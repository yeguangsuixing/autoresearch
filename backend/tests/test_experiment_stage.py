# -*- coding: utf-8 -*-
"""实验阶段（stage）推导：真实实验按远端真实执行状态，模拟实验保持 t/length 阈值。

真实实验（env_id 非空）阶段边界：
- 未提交远端（launch_state=preparing，或 remote_status 为空/submitted 且 remote_started_at 为空）→ 准备；
- 远端训练进程已退出 / 消失 / 被取消（remote_exit 非空或 remote_status in exited/vanished/cancelled）
  且实验仍 running（正在评估 checkpoint、写指标并收口）→ 评估中；
- 其余运行中 → 训练中（与 t/length 百分比无关，99% 仍为训练中）；
- 非 running（completed / interrupted，含失败、中断）→ None。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.db.base import utcnow
from app.models import Experiment, Goal
from app.services import coordinator, desktop_monitor, experiment_ops, progress, reports, sim
from tests.conftest import create_goal, create_project


def _exp(**kw) -> Experiment:
    """内存中的 Experiment 行（不落库），只设置阶段推导依赖的标量字段。"""
    base = dict(
        state="running", env_id=1, t=0, length=100, launch_state="submitted",
        remote_status="submitted", remote_exit=None, remote_started_at=datetime(2026, 12, 28, 10, 0, 0),
    )
    base.update(kw)
    return Experiment(**base)


# ---------------------------------------------------------------- 共享函数：真实实验
def test_real_stage_preparing_and_unsubmitted_are_prepare():
    # 准备阶段：工作区 / 执行者准备中，尚未提交远端
    assert progress.experiment_stage(_exp(launch_state="preparing", remote_status=None, remote_started_at=None)) == "准备"
    # 历史数据：launch_state 缺失且未提交（remote_status 为空 / submitted，无 remote_started_at）
    assert progress.experiment_stage(_exp(launch_state=None, remote_status=None, remote_started_at=None)) == "准备"
    assert progress.experiment_stage(_exp(launch_state=None, remote_status="submitted", remote_started_at=None)) == "准备"
    # 已提交到远端（有 remote_started_at）——即使 remote_status 仍是 submitted，也已进入训练
    assert progress.experiment_stage(
        _exp(launch_state="submitted", remote_status="submitted", remote_started_at=utcnow())
    ) == "训练中"


def test_real_stage_training_regardless_of_progress():
    # 远端进程运行中 / 刚提交尚未轮询到：无论 t/length 多高都只是训练中
    for t in (0, 10, 50, 81, 90, 98, 99, 100):
        exp = _exp(state="running", t=t, length=100, remote_status="running")
        assert progress.experiment_stage(exp) == "训练中", t
    # 提交后首次轮询前（remote_status="submitted"，remote_started_at 已写入）
    assert progress.experiment_stage(_exp(remote_status="submitted", remote_started_at=utcnow(), t=95)) == "训练中"
    # 远端报回 supervising 等待（执行者监督）/ 训练中已有 checkpoint 评估：训练未结束仍是训练中
    exp = _exp(
        remote_status="running", t=99, length=100,
        remote_metrics={"phase": "supervise", "supervision": {"waiting": True},
                        "progress": {"unit": "epoch", "value": 99, "total": 100}},
    )
    assert progress.real_stage(exp) == "训练中"


def test_real_stage_exited_but_running_is_evaluating():
    # 训练进程退出（正常退出码 0 或非 0），实验仍 running：平台 / 执行者正在评估 checkpoint 与收口
    for status in ("exited", "vanished", "cancelled"):
        exp = _exp(remote_status=status, remote_exit=(0 if status == "exited" else None), t=100)
        assert progress.experiment_stage(exp) == "评估中", status
    # remote_exit 已写入但 remote_status 尚未翻成 exited 的中间轮询
    assert progress.experiment_stage(_exp(remote_status="running", remote_exit=1, t=100)) == "评估中"


def test_real_stage_terminal_experiments_have_no_stage():
    for state in ("completed", "interrupted"):
        assert progress.live_stage(_exp(state=state, remote_status="exited", remote_exit=0)) is None, state
    # 失败 / 中断终态
    assert progress.live_stage(_exp(state="completed", result="失败", remote_status="exited", remote_exit=1)) is None
    assert progress.live_stage(_exp(state="interrupted", result="中断", launch_state="aborted")) is None


# ---------------------------------------------------------------- 共享函数：模拟实验（保持不变）
def test_sim_stage_thresholds_unchanged():
    # 无 env_id → 模拟实验，沿用 t/length 阈值：准备(<3) / 训练中 / 评估中(>80%) / 总结中(>=length-2)
    assert progress.experiment_stage(_exp(env_id=None, t=0, length=20, launch_state="sim")) == "准备"
    assert progress.experiment_stage(_exp(env_id=None, t=2, length=20, launch_state="sim")) == "准备"
    assert progress.experiment_stage(_exp(env_id=None, t=10, length=20, launch_state="sim")) == "训练中"
    assert progress.experiment_stage(_exp(env_id=None, t=16, length=20, launch_state="sim")) == "训练中"
    assert progress.experiment_stage(_exp(env_id=None, t=17, length=20, launch_state="sim")) == "评估中"
    assert progress.experiment_stage(_exp(env_id=None, t=18, length=20, launch_state="sim")) == "总结中"
    assert progress.live_stage(_exp(env_id=None, t=19, length=20, state="running")) == "总结中"
    # 终态仍不返回阶段
    assert progress.live_stage(_exp(env_id=None, t=20, length=20, state="completed")) is None
    # 模拟实验即便字段恰好像真实实验（remote_status=running）也不会被当成真实推导
    assert progress.experiment_stage(
        _exp(env_id=None, t=10, length=20, remote_status="running")
    ) == "训练中"


# ---------------------------------------------------------------- 各展示处共用同一口径（真实实验）
def test_dto_real_stage_uses_real_state(client, h_admin1, app):
    project = create_project(client, h_admin1, name="阶段DTO项目")
    goal = create_goal(client, h_admin1, project["id"], name="阶段DTO目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        exp = Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=1, kind=0, parent=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="", state="running", t=99, length=100,
            env_id=1, launch_state="preparing", remote_status=None, remote_started_at=None,
        )
        db.add(exp)
        db.flush()
        assert sim.experiment_to_dto(g, exp)["stage"] == "准备"
        # 已提交远端、进程运行中：99% 仍是训练中（旧逻辑会显示评估中 / 总结中）
        exp.launch_state = "submitted"
        exp.remote_status = "running"
        exp.remote_started_at = utcnow()
        db.commit()
        dto = sim.experiment_to_dto(g, exp)
        assert dto["stage"] == "训练中" and dto["live"] is True
        # 进程退出、实验仍 running（评估收口中）
        exp.remote_status = "exited"
        exp.remote_exit = 0
        exp.remote_finished_at = utcnow()
        db.commit()
        assert sim.experiment_to_dto(g, exp)["stage"] == "评估中"
        # 收口完成：终态不返回阶段
        exp.state = "completed"
        exp.result = "刷新最佳"
        db.commit()
        assert sim.experiment_to_dto(g, exp)["stage"] is None


def test_desktop_monitor_stage_real_and_sim(client, h_admin1, app):
    project = create_project(client, h_admin1, name="阶段监控项目")
    goal = create_goal(client, h_admin1, project["id"], name="阶段监控目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        g.state = "研究中"
        g.slots = ["GPU 0", "GPU 1", "GPU 2"]
        exps = [
            Experiment(
                firm_id=g.firm_id, goal_id=g.id, serial=1, kind=0, parent=0, slot=1, device="GPU 0",
                state="running", t=0, length=100, env_id=1, launch_state="preparing", remote_status=None,
            ),
            Experiment(
                firm_id=g.firm_id, goal_id=g.id, serial=2, kind=0, parent=0, slot=2, device="GPU 1",
                state="running", t=99, length=100, env_id=1, launch_state="submitted",
                remote_status="running", remote_started_at=utcnow(),
            ),
            Experiment(
                firm_id=g.firm_id, goal_id=g.id, serial=3, kind=0, parent=0, slot=3, device="GPU 2",
                state="running", t=100, length=100, env_id=1, launch_state="submitted",
                remote_status="exited", remote_exit=0, remote_started_at=utcnow() - timedelta(minutes=5),
            ),
            Experiment(
                firm_id=g.firm_id, goal_id=g.id, serial=4, kind=0, parent=0, slot=4, device="GPU 3",
                state="running", t=19, length=20, env_id=None, launch_state="sim",
            ),
        ]
        db.add_all(exps)
        db.commit()
        summary = {e.serial: desktop_monitor._exp_summary(g, e, {}, utcnow()) for e in exps}
    assert summary[1]["stage"] == "准备"
    assert summary[2]["stage"] == "训练中" and summary[2]["progress"] == 99
    assert summary[3]["stage"] == "评估中"
    # 模拟实验：t=19/20 → 总结中（原逻辑不变）
    assert summary[4]["stage"] == "总结中"


def test_coordinator_and_ops_share_real_stage(client, h_admin1, app):
    project = create_project(client, h_admin1, name="阶段协调项目")
    goal = create_goal(client, h_admin1, project["id"], name="阶段协调目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        g.state = "研究中"
        live_real = Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=1, kind=0, parent=0, slot=1, device="GPU 0",
            state="running", t=95, length=100, env_id=1, launch_state="submitted",
            remote_status="running", remote_started_at=utcnow(),
        )
        live_sim = Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=2, kind=0, parent=0, slot=2, device="GPU 1",
            state="running", t=10, length=20, launch_state="sim",
        )
        db.add_all([live_real, live_sim])
        db.commit()
        ctx, _scope = coordinator._build_context(db, g, g.project.owner_id, settings=app.state.settings)
        by_serial = {it["实验"]: it["阶段"] for it in ctx["在途实验"]}
        assert by_serial["#1"] == "训练中" and by_serial["#2"] == "训练中"
        ops = experiment_ops.ops_dto(db, g, live_real, settings=None)
        assert ops["experiment"]["stage"] == "训练中" and ops["current_stage"] == "训练中"
        # 进程退出后：同一口径的评估中
        live_real.remote_status = "exited"
        live_real.remote_exit = 0
        db.commit()
        ops2 = experiment_ops.ops_dto(db, g, live_real, settings=None)
        assert ops2["experiment"]["stage"] == "评估中" and ops2["current_stage"] == "评估中"


def test_build_graph_stage_text_real_and_sim(client, h_admin1, app):
    project = create_project(client, h_admin1, name="阶段报告图项目")
    goal = create_goal(client, h_admin1, project["id"], name="阶段报告图目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        real_exp = Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=1, kind=0, parent=0, slot=1, device="GPU 0",
            state="running", t=99, length=100, env_id=1, launch_state="submitted",
            remote_status="running", remote_started_at=utcnow(),
        )
        sim_exp = Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=2, kind=0, parent=0, slot=2, device="GPU 1",
            state="running", t=19, length=20, launch_state="sim",
        )
        db.add_all([real_exp, sim_exp])
        db.commit()
        graph = reports.build_graph(g, [real_exp, sim_exp], "all")
        nodes = {n["serial"]: n for n in graph["nodes"] if n["type"] == "exp"}
        # 真实实验 99% 仍显示训练中（旧逻辑会显示评估中 / 总结中）
        assert nodes[1]["status_text"] == "训练中 99%"
        # 模拟实验保持原阈值：19/20 → 总结中 95%
        assert nodes[2]["status_text"] == "总结中 95%"
