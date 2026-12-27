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
    SubagentSession,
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


# ---------------------------------------------------------------- 协调者子 Agent（按目标维度）
def test_progress_diagram_subagents_appear_in_sequence(client, h_admin1, app):
    """协调者派出的子代理（等待结果 / 后台通知 / 失败 / 停止）在时序图中体现：角色列、派发、返回或完成通知。"""
    from datetime import timedelta

    goal_id, exp_id, _ = _create_exp(
        app, client, h_admin1, name="进度图子代理项目", launch_state="submitted",
    )
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = db.get(Experiment, exp_id)
        # 把训练开始时间放到子代理之后，让子代理事件落在「执行者准备改动」阶段内
        exp.remote_started_at = exp.created_at + timedelta(seconds=60)
        exp.finished_at = exp.created_at + timedelta(seconds=120)
        base = exp.created_at + timedelta(seconds=1)
        db.add_all([
            SubagentSession(
                goal_id=goal_id, project_id=goal.project_id, title="调研基线指标",
                objective="查看最近 5 个实验的准确率与经验", mode="wait", writable=False,
                status="done", summary="准确率缓慢提升，建议聚焦数据增强",
                created_at=base, started_at=base, finished_at=base + timedelta(seconds=3),
            ),
            SubagentSession(
                goal_id=goal_id, project_id=goal.project_id, title="后台核对训练日志",
                objective="只读查看训练日志中的异常", mode="background", writable=False,
                status="done", summary="无异常",
                created_at=base + timedelta(seconds=1), started_at=base + timedelta(seconds=1),
                finished_at=base + timedelta(seconds=4),
            ),
            SubagentSession(
                goal_id=goal_id, project_id=goal.project_id, title="失败任务",
                objective="读取不存在的文件", mode="wait", writable=False,
                status="failed", error="文件不存在",
                created_at=base + timedelta(seconds=2), started_at=base + timedelta(seconds=2),
                finished_at=base + timedelta(seconds=2),
            ),
            SubagentSession(
                goal_id=goal_id, project_id=goal.project_id, title="被停止任务",
                objective="长时间检索", mode="wait", writable=False,
                status="stopped",
                created_at=base + timedelta(seconds=2), started_at=base + timedelta(seconds=2),
                finished_at=base + timedelta(seconds=3),
            ),
            # 生命周期之外：不应出现在该实验的时序图里
            SubagentSession(
                goal_id=goal_id, project_id=goal.project_id, title="更早的子代理",
                objective="历史任务", mode="wait", writable=False,
                status="done", summary="旧任务",
                created_at=base - timedelta(minutes=30), started_at=base - timedelta(minutes=30),
                finished_at=base - timedelta(minutes=29),
            ),
        ])
        db.commit()
        rows = db.scalars(select(SubagentSession).where(SubagentSession.goal_id == goal_id).order_by(SubagentSession.id)).all()
        sid_wait, sid_bg, sid_fail, sid_stop, sid_old = [r.id for r in rows]

    dto = _get(client, h_admin1, exp_id)
    seq = dto["sequence"]
    actor_keys = [a["key"] for a in seq["actors"]]
    # 默认 6 个角色保持不变，子代理列插在协调者之后
    assert actor_keys[:2] == ["user", "coordinator"]
    assert actor_keys[2] == f"subagent-{sid_wait}" and actor_keys[3] == f"subagent-{sid_bg}"
    assert actor_keys[-4:] == ["platform", "executor", "remote", "test"]
    assert f"subagent-{sid_old}" not in actor_keys
    by_label = {a["key"]: a for a in seq["actors"]}
    assert by_label[f"subagent-{sid_wait}"]["label"] == f"子代理#{sid_wait}"

    events = seq["events"]
    msgs = [e["msg"] for e in events]
    froms = {(e["from"], e["to"], e["kind"]) for e in events}
    # 派发（协调者 → 子代理）
    assert any(f"spawn_subagent #{sid_wait}" in m and "等待结果 · 只读" in m for m in msgs)
    assert any(f"spawn_subagent #{sid_bg}" in m and "后台运行" in m for m in msgs)
    assert ("coordinator", f"subagent-{sid_wait}", "request") in froms
    # 子代理自身动作卡片
    assert (f"subagent-{sid_wait}", f"subagent-{sid_wait}", "internal") in froms
    # 等待结果：虚线返回摘要；后台：平台事件【子 Agent 完成】
    assert (f"subagent-{sid_wait}", "coordinator", "reply") in froms
    # 后台子代理完成同样从子代理出发指向协调者（消息里注明平台事件【子 Agent 完成】）
    assert (f"subagent-{sid_bg}", "coordinator", "reply") in froms
    assert any("子 Agent 完成" in m and f"#{sid_bg}" in m for m in msgs)
    # 失败 / 停止
    assert (f"subagent-{sid_fail}", "coordinator", "abort") in froms
    assert ("coordinator", f"subagent-{sid_stop}", "abort") in froms
    # 生命周期外的子代理不出现
    assert not any(f"#{sid_old}" in m for m in msgs)
    # 子代理事件按时间归入对应阶段（子代理发生在训练开始前、工作区已建之后 → agent 阶段）
    sub_events = [e for e in events if str(e["from"]).startswith("subagent-") or str(e["to"]).startswith("subagent-")]
    assert sub_events and all(e["stage"] == "agent" for e in sub_events)


# ---------------------------------------------------------------- 时序图数据（sequence）
def test_progress_diagram_sequence_real_training(client, h_admin1, app, monkeypatch):
    """真实训练运行中（executor 监督）：顶部角色顺序固定，事件按阶段/时间排列，含实时箭头。"""
    goal_id, exp_id, remote_dir = _create_exp(app, client, h_admin1, name="时序图训练项目")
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
    seq = dto["sequence"]
    assert [a["key"] for a in seq["actors"]] == ["user", "coordinator", "platform", "executor", "remote", "test"]
    events = seq["events"]
    pairs = [(e["from"], e["to"]) for e in events]
    assert ("coordinator", "platform") in pairs  # start_experiment 派发
    assert ("platform", "executor") in pairs  # 执行者准备 / 监督唤醒
    assert ("platform", "remote") in pairs  # 提交训练 + 轮询
    assert ("executor", "platform") in pairs  # 监督会话回执
    # 所有角色 key 合法
    valid = {a["key"] for a in seq["actors"]}
    for e in events:
        assert e["from"] in valid and e["to"] in valid, e
        assert e["msg"]
    # 阶段顺序：派发在前、训练在后；实时箭头排在最后并带阶段
    stages = [e.get("stage") for e in events]
    first_training = stages.index("training")
    assert stages.index("dispatch") < first_training
    live = [e for e in events if e.get("live")]
    assert live and events[-1].get("live") is True
    assert any(e["from"] == "platform" and e["to"] == "remote" and "实时" in e["msg"] for e in live)
    assert all(e.get("stage") == "training" for e in live)
    assert seq["live_count"] == len(live)

    # 训练退出后：实时箭头变为「指标评测」阶段（平台评估），退出事件出现
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        exp.remote_exit = 0
        exp.remote_status = "exited"
        exp.remote_finished_at = utcnow()
        db.commit()
    dto2 = _get(client, h_admin1, exp_id)
    ev2 = dto2["sequence"]["events"]
    assert any(e["from"] == "remote" and e["to"] == "platform" and "训练进程结束" in e["msg"] for e in ev2)
    live2 = [e for e in ev2 if e.get("live")]
    assert live2 and all(e.get("stage") == "metrics" for e in live2)


def test_progress_diagram_sequence_completed_and_messages(client, h_admin1, app):
    goal_id, exp_id, remote_dir = _create_exp(
        app, client, h_admin1, name="时序图完成项目", launch_state="submitted",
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
    # 协调者纠偏消息：直接写入 queued 用户事件（sender=coordinator），会话已结束也能记录
    with app.state.session_factory() as db:
        seq_no = db.scalar(select(ExperimentAgentEvent.seq).where(ExperimentAgentEvent.experiment_id == exp_id))
        next_no = int(seq_no or 0) + 1
        db.add(ExperimentAgentEvent(
            experiment_id=exp_id, seq=next_no, type="user", created_at=utcnow(),
            data={"content": "请先检查学习率配置", "status": "delivered", "sender": "coordinator"},
        ))
        db.commit()
    dto = _get(client, h_admin1, exp_id)
    seq = dto["sequence"]
    events = seq["events"]
    assert not any(e.get("live") for e in events)  # 已结束：没有实时箭头
    pairs = [(e["from"], e["to"]) for e in events]
    assert ("coordinator", "executor") in pairs  # 协调者纠偏消息
    # executor 模式：执行者调用 run_eval，测试环境返回 dev 指标
    assert ("executor", "test") in pairs or ("platform", "test") in pairs
    assert ("test", "executor") in pairs or ("test", "platform") in pairs
    assert ("platform", "coordinator") in pairs  # 平台事件 → 协调者
    assert ("platform", "user") in pairs  # 用户通知
    # 时间顺序：按阶段排序后 dispatch 在最前、summary 在最后
    assert events[0]["stage"] == "dispatch"
    assert events[-1]["stage"] == "summary"
    # 所有事件 id 唯一且递增
    ids = [e["id"] for e in events]
    assert len(ids) == len(set(ids))
    assert ids == sorted(ids, key=lambda x: int(x.split("-")[1]))


def test_progress_diagram_sequence_interrupted(client, h_admin1, app):
    _goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="时序图中断项目", launch_state="submitted")
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        exp.state = "interrupted"
        exp.result = "中断"
        exp.finished_at = utcnow()
        exp.note = "人工干预 · 停于 40% · 不计入最佳"
        db.commit()
    dto = _get(client, h_admin1, exp_id)
    events = dto["sequence"]["events"]
    assert any(e["from"] == "user" and e["to"] == "platform" and "停止" in e["msg"] for e in events)
    assert any(e["from"] == "platform" and e["to"] == "remote" and "kill_remote_experiment" in e["msg"] for e in events)
    assert any(e["from"] == "platform" and e["to"] == "user" for e in events)
    assert not any(e.get("live") for e in events)
