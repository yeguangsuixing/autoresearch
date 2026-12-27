# -*- coding: utf-8 -*-
"""实验进度详情图（GET /experiments/{id}/progress-diagram）：阶段状态、当前阶段、实时刷新与权限。"""

from __future__ import annotations

import json

from sqlalchemy import select

from app.db.base import utcnow
from app.models import (
    Checkpoint,
    Experiment,
    ExperimentAgentEvent,
    ExperimentAgentSession,
    Goal,
    KnowledgeEntry,
)
from app.services import experiment_trace, sim
from tests.conftest import configure_agent, create_project
from tests.test_executor_supervision import (
    _bind_env,
    _create_exp,
    _create_goal,
    _done,
    _fake_stream,
    _tc,
)


def _get(client, headers, exp_id: int):
    r = client.get(f"/api/v1/experiments/{exp_id}/progress-diagram", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _stage_map(dto: dict) -> dict[str, dict]:
    return {s["key"]: s for s in dto["stages"]}


def _lane_items(dto: dict, stage_key: str) -> list[dict]:
    return list(_stage_map(dto)[stage_key]["items"])


def test_progress_diagram_realtime_training_stage(client, h_admin1, app, monkeypatch):
    """真实训练运行中（executor 监督）：训练阶段为当前阶段，实时刷新反映阶段与进度变化。"""
    goal_id, exp_id, remote_dir = _create_exp(app, client, h_admin1, name="进度图训练项目")
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        metric = sim.metric_names(goal)[0]
        exp = db.get(Experiment, exp_id)
        exp.remote_status = "running"
        exp.remote_metrics = {
            "latest": {metric: 90.5},
            "points": [{"name": metric, "value": 90.5, "epoch": 3, "total_epochs": 10}],
            "progress": {"unit": "epoch", "value": 3, "total": 10, "percent": 30},
        }
        db.add(ExperimentAgentEvent(
            experiment_id=exp_id, seq=1, type="assistant",
            data={"content": "开始监督", "partial": False}, created_at=utcnow(),
        ))
        db.add(ExperimentAgentSession(
            firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp_id,
            status="running", model="mock-model", context={"percent": 12.5, "used": 4000, "total": 32000},
            summary="", error="", started_at=utcnow(),
            runtime={"phase": "supervise", "supervise": True, "supervise_wait": True,
                     "supervise_done": False, "supervise_ran": True},
        ))
        db.commit()

    dto = _get(client, h_admin1, exp_id)
    assert dto["experiment"]["serial"] == 1
    assert dto["experiment"]["live"] is True and dto["experiment"]["mode"] == "real"
    assert dto["experiment"]["execution_mode"] == "executor"
    assert dto["experiment"]["progress"]["label"] == "epoch 3/10（30%）"
    assert dto["outcome"] == "running"
    assert dto["current_stage"]["key"] == "training"
    assert dto["current_stage"]["label"] == "训练运行（进行中）"
    stages = _stage_map(dto)
    assert stages["dispatch"]["status"] == "done"
    assert stages["workspace"]["status"] == "done"
    assert stages["agent"]["status"] == "done"
    assert stages["submit"]["status"] == "done"
    assert stages["training"]["status"] == "current"
    assert stages["metrics"]["status"] == "pending"
    assert stages["summary"]["status"] == "pending"
    # 当前阶段有「进行中」标注；泳道角色齐全；训练阶段含监督与轮询消息
    assert stages["training"]["status_label"] == "进行中"
    lanes = [lane["key"] for lane in dto["lanes"]]
    assert lanes == ["user", "coordinator", "platform", "executor", "remote", "test"]
    train_items = _lane_items(dto, "training")
    assert any(i["lane"] == "executor" and "监督训练" in i["title"] for i in train_items)
    assert any(i["lane"] == "platform" and "平台轮询" in i["title"] for i in train_items)
    assert any(i["lane"] == "remote" and "epoch 3/10" in i["text"] for i in train_items)
    assert dto["experiment"]["agent_session"]["supervise_wait"] is True
    assert dto["experiment"]["agent_session"]["rounds"] == 1

    # 实时更新：训练退出后再次请求，当前阶段应立即切到「指标评测」
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        exp.remote_exit = 0
        exp.remote_status = "exited"
        exp.remote_finished_at = utcnow()
        db.commit()
    dto2 = _get(client, h_admin1, exp_id)
    assert dto2["current_stage"]["key"] == "metrics"
    assert dto2["current_stage"]["label"] == "指标评测（进行中）"
    assert _stage_map(dto2)["training"]["status"] == "done"
    assert _stage_map(dto2)["metrics"]["status"] == "current"
    assert _stage_map(dto2)["metrics"]["status_label"] == "进行中"


def test_progress_diagram_completed_success(client, h_admin1, app):
    goal_id, exp_id, remote_dir = _create_exp(
        app, client, h_admin1, name="进度图完成项目", launch_state="submitted",
    )
    configure_agent(client, h_admin1, context_tokens=32000)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        names = sim.metric_names(goal)
        exp = db.get(Experiment, exp_id)
        exp.state = "completed"
        exp.remote_status = "exited"
        exp.remote_exit = 0
        exp.finished_at = utcnow()
        exp.metrics = [93.0 + i for i in range(len(names))]
        exp.result = "刷新最佳"
        exp.note = "刷新最佳 · 主指标提升"
        db.add(Checkpoint(
            firm_id=goal.firm_id, experiment_id=exp_id, path=f"{remote_dir}/epoch-2.pt",
            size_mb=0.2, protected=True, epoch=2, loss=0.3,
            metrics={n: 93.0 + i for i, n in enumerate(names)}, role="metric_best", evaluated_at=utcnow(),
        ))
        db.add(KnowledgeEntry(
            firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp_id,
            code="K-01-01", kind="正向经验", content="学习率降低后泛化更好", credibility="中（单次实验，待复验）",
        ))
        db.add(ExperimentAgentSession(
            firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp_id,
            status="done", model="mock-model", context={}, summary="", error="",
            started_at=utcnow(), finished_at=utcnow(),
            runtime={"phase": "none", "supervise": False, "supervise_done": True},
        ))
        db.commit()
    dto = _get(client, h_admin1, exp_id)
    assert dto["outcome"] == "success"
    assert dto["current_stage"]["key"] == "summary"
    assert dto["current_stage"]["status"] == "done"
    assert dto["outcome_label"] == "已完成 · 总结沉淀"
    stages = _stage_map(dto)
    assert [s["status"] for s in dto["stages"]] == ["done"] * 7
    assert "刷新最佳" in stages["summary"]["summary"]
    assert dto["experiment"]["best_checkpoint"] == "epoch-2.pt"
    summary_items = _lane_items(dto, "summary")
    assert any(i["lane"] == "platform" and "实验回报与知识库" in i["title"] for i in summary_items)
    assert any(i["lane"] == "coordinator" and "平台事件" in i["title"] for i in summary_items)
    assert any(i["lane"] == "user" and "experiment" in i["text"] for i in summary_items)
    metrics_items = _lane_items(dto, "metrics")
    assert any(i["lane"] == "test" and "orbit_eval --split dev" in i["title"] for i in metrics_items)


def test_progress_diagram_failed_missing_metrics(client, h_admin1, app):
    goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="进度图缺少指标项目")
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        exp.state = "completed"
        exp.result = "失败"
        exp.remote_status = "exited"
        exp.remote_exit = 0
        exp.finished_at = utcnow()
        exp.note = "远端训练退出码 0，但缺少指标：准确率 %"
        db.commit()
    dto = _get(client, h_admin1, exp_id)
    assert dto["outcome"] == "failed"
    assert dto["current_stage"]["key"] == "metrics"
    assert dto["current_stage"]["status"] == "failed"
    assert dto["current_stage"]["label"] == "失败 · 停在「指标评测」"
    stages = _stage_map(dto)
    assert stages["training"]["status"] == "done"
    assert stages["metrics"]["status"] == "failed"
    assert stages["summary"]["status"] == "done"


def test_progress_diagram_prep_aborted_at_agent(client, h_admin1, app):
    goal_id, exp_id, _ = _create_exp(
        app, client, h_admin1, name="进度图准备失败项目", launch_state="preparing",
        remote_status=None, remote_started_at=None,
    )
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        exp.state = "interrupted"
        exp.result = "中断"
        exp.launch_state = "aborted"
        exp.finished_at = utcnow()
        exp.note = "准备阶段放弃：依赖缺失，无法验证"
        db.commit()
    dto = _get(client, h_admin1, exp_id)
    assert dto["outcome"] == "interrupted"
    assert dto["current_stage"]["key"] == "agent"
    assert dto["current_stage"]["status"] == "failed"
    assert dto["current_stage"]["label"] == "已中断 · 停在「执行者准备改动」"
    stages = _stage_map(dto)
    assert stages["dispatch"]["status"] == "done"
    assert stages["workspace"]["status"] == "done"
    assert stages["agent"]["status"] == "failed"
    assert stages["submit"]["status"] == "skipped"
    assert stages["training"]["status"] == "skipped"
    assert stages["metrics"]["status"] == "skipped"
    assert stages["summary"]["status"] == "skipped"


def test_progress_diagram_workspace_failed_and_unstarted(client, h_admin1, app):
    _goal_id, exp_id, _ = _create_exp(
        app, client, h_admin1, name="进度图工作区失败项目", launch_state="preparing",
        remote_status=None, remote_started_at=None,
    )
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        exp.state = "interrupted"
        exp.result = "中断"
        exp.launch_state = "aborted"
        exp.workspace = None
        exp.remote_dir = None
        exp.finished_at = utcnow()
        exp.note = "准备阶段放弃：实验工作目录创建失败：连接超时"
        db.commit()
    dto = _get(client, h_admin1, exp_id)
    stages = _stage_map(dto)
    assert dto["current_stage"]["key"] == "workspace"
    assert stages["workspace"]["status"] == "failed"
    assert stages["agent"]["status"] == "skipped"

    _goal2, exp2, _ = _create_exp(
        app, client, h_admin1, name="进度图未启动项目", launch_state="submitted",
    )
    with app.state.session_factory() as db:
        e2 = db.get(Experiment, exp2)
        e2.state = "interrupted"
        e2.result = "中断"
        e2.finished_at = utcnow()
        e2.note = "服务重启后未发现远端训练进程，本次实验未启动；可在实验报告里重派"
        db.commit()
    dto2 = _get(client, h_admin1, exp2)
    assert dto2["current_stage"]["key"] == "training"
    assert _stage_map(dto2)["training"]["status"] == "failed"
    assert dto2["experiment"]["unstarted"] is True


def test_progress_diagram_messages_and_permissions(client, h_admin1, h_admin2, app):
    goal_id, exp_id, remote_dir = _create_exp(
        app, client, h_admin1, name="进度图消息项目", launch_state="preparing",
        remote_status=None, remote_started_at=None,
    )
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        db.add(ExperimentAgentSession(
            firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp_id,
            status="running", model="mock-model", context={"percent": 20.0, "used": 6400, "total": 32000},
            summary="", error="", started_at=utcnow(), runtime={"phase": "preparing"},
        ))
        db.commit()
    # 协调者消息 + 执行者提问
    with app.state.session_factory() as db:
        experiment_trace.post_message(
            db, exp_id, "请先检查学习率配置", sender="coordinator",
        )
        experiment_trace.post_executor_coordinator_message(db, db.get(Goal, goal_id), db.get(Experiment, exp_id), "question", "是否保留 warmup？")
    dto = _get(client, h_admin1, exp_id)
    agent_items = _lane_items(dto, "agent")
    assert any(i["lane"] == "coordinator" and "协调者纠偏 1 条" in i["title"] for i in agent_items)
    assert any(i["lane"] == "executor" and "提问" in i["title"] for i in agent_items)
    assert dto["experiment"]["agent_session"]["coordinator_messages"] == 1
    assert dto["experiment"]["agent_session"]["executor_messages"] == 1

    # 权限：其他用户访问返回 404
    r = client.get(f"/api/v1/experiments/{exp_id}/progress-diagram", headers=h_admin2)
    assert r.status_code == 404
    # 未登录 401
    r = client.get(f"/api/v1/experiments/{exp_id}/progress-diagram")
    assert r.status_code == 401

def test_progress_diagram_sim_legacy_and_live(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=32000)
    project = create_project(client, h_admin1, name="进度图模拟项目")
    goal_dto = _create_goal(client, h_admin1, project["id"], name="进度图模拟目标", execution_mode=None)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        names = sim.metric_names(goal)
        goal.state = "研究中"
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书", state="running",
            launch_state=None, execution_mode="platform", t=10, length=20,
        )
        db.add(exp)
        db.commit()
        goal_id, exp_id = goal.id, exp.id
    dto = _get(client, h_admin1, exp_id)
    assert dto["outcome"] == "running"
    assert dto["experiment"]["mode"] == "sim"
    assert dto["current_stage"]["key"] == "training"
    assert _stage_map(dto)["training"]["status"] == "current"

    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        exp.state = "completed"
        exp.result = "刷新最佳"
        exp.metrics = [90.0 + i for i in range(len(names))]
        exp.note = "模拟完成"
        exp.finished_at = utcnow()
        exp.t = exp.length
        db.commit()
    dto2 = _get(client, h_admin1, exp_id)
    assert dto2["outcome"] == "success"
    assert dto2["current_stage"]["key"] == "summary"
    stages2 = _stage_map(dto2)
    for key in ("dispatch", "submit", "training", "metrics", "summary"):
        assert stages2[key]["status"] == "done", key
    # 历史模拟实验未记录执行者会话与工作区：对应阶段如实标记跳过
    assert stages2["agent"]["status"] == "skipped"
    assert stages2["metrics"]["summary"].startswith("模拟结果指标已生成")

