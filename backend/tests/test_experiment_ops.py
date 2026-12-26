from datetime import datetime, timedelta

from app.models import Checkpoint, Experiment, ExperimentAgentEvent, ExperimentAgentSession
from tests.conftest import create_goal, create_project


def _seed_exp(app, goal_id, workspace):
    with app.state.session_factory() as db:
        start = datetime(2026, 12, 23, 15, 0, 0)
        exp = Experiment(
            firm_id=1, goal_id=goal_id, serial=1, kind=0, slot=1, device="CPU",
            state="completed", t=30, length=30, metrics=[1.0, 2.0, 3.0],
            workspace=str(workspace), created_at=start, finished_at=start + timedelta(minutes=10),
        )
        db.add(exp)
        db.flush()
        db.add(ExperimentAgentSession(
            firm_id=1, goal_id=goal_id, experiment_id=exp.id, status="done", model="test-model",
            context={"used": 1200, "total": 32000}, summary="done",
            started_at=start + timedelta(seconds=5), finished_at=start + timedelta(minutes=2),
        ))
        seq = 1
        for typ, data, offset in [
            ("tool_call", {"call_id": "c1", "name": "run_bash", "args": {"purpose": "检查环境"}}, 30),
            ("tool_result", {"call_id": "c1", "ok": True, "output": "ok"}, 45),
        ]:
            db.add(ExperimentAgentEvent(
                experiment_id=exp.id, seq=seq, type=typ, data=data,
                created_at=start + timedelta(seconds=offset),
            ))
            seq += 1
        db.add(Checkpoint(firm_id=1, experiment_id=exp.id, path="best.pt", size_mb=2.5, protected=True))
        db.commit()
        return exp.id


def test_experiment_ops_payload(client, h_admin1, app, tmp_path):
    p = create_project(client, h_admin1, name="运维项目")
    g = create_goal(client, h_admin1, p["id"], name="运维目标", target=[95, 90, 15], concurrency=1)
    gid = g["id"]
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "train.py").write_text("print(1)", encoding="utf-8")
    exp_id = _seed_exp(app, gid, ws)

    r = client.get(f"/api/v1/experiments/{exp_id}/ops", headers=h_admin1)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["derived_from"] == "sim"
    keys = [s["key"] for s in d["stages"]]
    assert keys[:3] == ["created", "prepare", "agent"] and "train" in keys
    by_key = {s["key"]: s for s in d["stages"]}
    # 创建是瞬时点（不再把等待/准备时间算进去）；准备阶段单独一段；模拟训练从 Agent 结束后开始
    assert by_key["created"]["duration_ms"] is None and by_key["created"]["end_at"] is None
    assert by_key["prepare"]["duration_ms"] == 5000
    assert by_key["agent"]["duration_ms"] == 115000
    assert by_key["train"]["at"] == by_key["agent"]["end_at"]
    assert by_key["train"]["duration_ms"] == 480000
    tool = d["tools"][0]
    assert tool["name"] == "run_bash" and tool["purpose"] == "检查环境" and tool["ok"] is True
    assert tool["duration_ms"] == 15000
    assert d["resources"]["workspace_files"] == 1 and d["resources"]["workspace_bytes"] >= 8
    assert d["resources"]["checkpoint_count"] == 1
    assert d["agent"]["model"] == "test-model"


def test_experiment_ops_unknown_stages(client, h_admin1, app, tmp_path):
    p = create_project(client, h_admin1, name="运维项目2")
    g = create_goal(client, h_admin1, p["id"], name="运维目标2", target=[95, 90, 15], concurrency=1)
    gid = g["id"]
    with app.state.session_factory() as db:
        exp = Experiment(firm_id=1, goal_id=gid, serial=1, kind=0, slot=1, device="CPU", state="running", t=5, length=100)
        db.add(exp)
        db.commit()
        exp_id = exp.id
    r = client.get(f"/api/v1/experiments/{exp_id}/ops", headers=h_admin1)
    assert r.status_code == 200, r.text
    d = r.json()
    agent_stage = next(s for s in d["stages"] if s["key"] == "agent")
    assert agent_stage["status"] == "unknown"
    assert d["current_stage"] == "训练中"


def test_experiment_ops_aborted_before_training_has_no_fake_train_duration(client, h_admin1, app, tmp_path):
    """准备阶段中断/放弃的实验：时间轴不把创建到收尾整段算成训练耗时，也不显示模拟训练段。"""
    p = create_project(client, h_admin1, name="运维中断项目")
    g = create_goal(client, h_admin1, p["id"], name="运维中断目标", target=[95, 90, 15], concurrency=1)
    with app.state.session_factory() as db:
        start = datetime(2026, 12, 23, 15, 0, 0)
        exp = Experiment(
            firm_id=1, goal_id=g["id"], serial=1, kind=0, slot=1, device="CPU",
            state="interrupted", result="中断", launch_state="aborted",
            note="准备阶段放弃：运行环境未配置/未绑定", t=0, length=100,
            workspace=str(tmp_path / "ws"), created_at=start, finished_at=start + timedelta(seconds=40),
        )
        db.add(exp)
        db.flush()
        db.add(ExperimentAgentSession(
            firm_id=1, goal_id=g["id"], experiment_id=exp.id, status="done", model="test-model",
            context={}, summary="放弃本次准备", error="",
            started_at=start + timedelta(milliseconds=30), finished_at=start + timedelta(seconds=39),
        ))
        db.commit()
        exp_id = exp.id

    r = client.get(f"/api/v1/experiments/{exp_id}/ops", headers=h_admin1)
    assert r.status_code == 200, r.text
    by_key = {s["key"]: s for s in r.json()["stages"]}
    assert by_key["created"]["end_at"] is None
    assert by_key["prepare"]["duration_ms"] == 30
    assert by_key["agent"]["duration_ms"] == 38970
    assert by_key["train"]["status"] == "unknown"
    assert "未进入训练" in by_key["train"]["note"]
    assert by_key["train"]["duration_ms"] is None
