# -*- coding: utf-8 -*-
"""执行者 Agent 监督模式（execution_mode=executor）测试。

覆盖：目标执行方式配置（创建/修改/DTO/实验快照）、准备阶段提交后会话保持、
监督会话（状态查询 / checkpoint 列表 / dev 评估 / 收口）与平台收口、
训练退出时监督活跃则暂不收口（结束后兜底）、监督唤醒与终止控制、重启续跑判断。
LLM 用打桩流式接口，远端用内存假实现，不访问外网。
"""

from __future__ import annotations

import json
import threading
import time

import pytest
from sqlalchemy import select

from app.db.base import utcnow
from app.models import Checkpoint, Experiment, ExperimentAgentEvent, ExperimentAgentSession, Goal, TrainingEnv
from app.providers.llm import LLMClient
from app.services import agent as agent_svc
from app.services import executor_supervisor, experiment_trace, remote_exec, remote_ssh, sim
from app.services.agent import experiment_supervisor_agent, experiment_workspace_agent
from tests.conftest import configure_agent, create_project
from tests.test_experiment_agent_trace import DISPATCH_IDEA, FakeRemote

ENV_PAYLOAD = {
    "name": "supervise 训练机",
    "host": "10.0.0.9",
    "port": 22,
    "username": "trainer",
    "auth_type": "password",
    "password": "s3cret-pw",
    "remote_root": "/data/orbit",
    "reference_dir": "/data/ref-project",
}


class SuperFakeRemote(FakeRemote):
    """在 FakeRemote 基础上补充监督用到的轮询输出与 read_range。"""

    def __init__(self) -> None:
        super().__init__()
        self.poll_line = "exit=missing\npid=4321\nalive=1\nlogsize=12\nmetrics=1\neval=1\n"
        self.train_log = b"epoch 1 loss 0.5\n"

    def run(self, target, command, *, timeout=20.0, max_output=200_000):
        self.calls.append(("run", command))
        if "@@EXP" in command:
            return remote_ssh.RemoteResult(0, f"@@EXP 1\n{self.poll_line}", "", "SHA256:FP-TRACE")
        return super().run(target, command, timeout=timeout, max_output=max_output)

    def read_range(self, target, path, *, offset=0, max_bytes=65536):
        self.calls.append(("read_range", path))
        if path.endswith("/train.log"):
            return self.train_log[-max_bytes:]
        return b""


@pytest.fixture
def fake_remote(monkeypatch):
    fake = SuperFakeRemote()
    for name in ("probe", "listdir", "stat", "read_file", "write_file", "run", "read_range"):
        monkeypatch.setattr(remote_ssh, name, getattr(fake, name))
    return fake


def _bind_env(client, headers, project_id: int) -> dict:
    r = client.post("/api/v1/training-envs", headers=headers, json=dict(ENV_PAYLOAD))
    assert r.status_code == 200, r.text
    env = r.json()
    r = client.put(f"/api/v1/projects/{project_id}/training-env", headers=headers, json={"env_id": env["id"]})
    assert r.status_code == 200, r.text
    return env


def _create_goal(client, headers, project_id: int, *, name: str, execution_mode: str | None = "executor") -> dict:
    payload = {
        "project_id": project_id, "name": name, "target": [99.9, None, None],
        "tests": [["基准测试集", "/data/test"]], "concurrency": 1,
    }
    if execution_mode is not None:
        payload["execution_mode"] = execution_mode
    r = client.post("/api/v1/goals", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return r.json()


def _create_exp(app, client, headers, *, name: str = "监督项目", launch_state: str = "submitted",
                execution_mode: str = "executor", state: str = "running", **fields):
    """建项目 / 绑定运行环境 / executor 目标 / 直接插入一个实验行，返回 (goal_id, exp_id, remote_dir)。"""
    configure_agent(client, headers, context_tokens=32000)
    project = create_project(client, headers, name=name)
    env = _bind_env(client, headers, project["id"])
    goal_dto = _create_goal(client, headers, project["id"], name=name + "目标", execution_mode=execution_mode)
    remote_dir = f"/data/orbit/p{project['id']}/g{goal_dto['id']}/exp-000001"
    kwargs = {
        "remote_status": "running" if launch_state == "submitted" else None,
        "remote_started_at": utcnow() if launch_state == "submitted" else None,
    }
    kwargs.update(fields)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书：测试实验", state=state,
            env_id=env["id"], remote_dir=remote_dir, workspace=remote_dir,
            launch_state=launch_state, execution_mode=execution_mode,
            **kwargs,
        )
        goal.state = "研究中"
        db.add(exp)
        db.commit()
        return goal.id, exp.id, remote_dir
        goal.state = "研究中"
        db.add(exp)
        db.commit()
        return goal.id, exp.id, remote_dir


def _session(app, exp_id: int):
    with app.state.session_factory() as db:
        return db.scalar(select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp_id))


def _events(app, exp_id: int) -> list[ExperimentAgentEvent]:
    with app.state.session_factory() as db:
        return list(db.scalars(
            select(ExperimentAgentEvent)
            .where(ExperimentAgentEvent.experiment_id == exp_id)
            .order_by(ExperimentAgentEvent.seq)
        ))


def _done(content: str, reasoning: str = "", tool_calls=None) -> tuple[str, dict]:
    return ("done", {
        "content": content, "reasoning": reasoning, "tool_calls": tool_calls or [],
        "model": "fake", "finish_reason": "tool_calls" if tool_calls else "stop",
    })


def _tc(call_id: str, name: str, args: dict) -> dict:
    return {"id": call_id, "name": name, "arguments": json.dumps(args, ensure_ascii=False)}


def _fake_stream(monkeypatch, factory):
    lock = threading.Lock()
    counter = {"n": 0}

    def stream(self, messages, *, tools=None, temperature=0.4, max_tokens=1200, on_empty_retry=None, observer=None):
        with lock:
            idx = counter["n"]
            counter["n"] += 1
        return factory(idx, messages)

    monkeypatch.setattr(LLMClient, "chat_stream", stream)
    return counter


def _metric_name(app, goal_id: int) -> str:
    with app.state.session_factory() as db:
        return sim.metric_names(db.get(Goal, goal_id))[0]


# ---------------------------------------------------------------- 1) 执行方式配置
def test_goal_execution_mode_api_and_experiment_snapshot(client, h_admin1, app):
    project = create_project(client, h_admin1, name="execution-mode 项目")
    goal = _create_goal(client, h_admin1, project["id"], name="执行者监督目标", execution_mode="executor")
    assert goal["execution_mode"] == "executor"
    default_goal = _create_goal(client, h_admin1, project["id"], name="默认目标", execution_mode=None)
    assert default_goal["execution_mode"] == "platform"
    detail = client.get(f"/api/v1/goals/{goal['id']}", headers=h_admin1).json()
    assert detail["execution_mode"] == "executor"

    # 非法值被拒绝
    bad = client.post("/api/v1/goals", headers=h_admin1, json={
        "project_id": project["id"], "name": "bad", "target": [99.9, None, None],
        "tests": [["基准测试集", "/data/test"]], "concurrency": 1, "execution_mode": "bogus",
    })
    assert bad.status_code == 422

    # 修改执行方式（对之后派发的实验生效）
    r = client.put(f"/api/v1/goals/{goal['id']}/execution-mode", headers=h_admin1, json={"execution_mode": "platform"})
    assert r.status_code == 200, r.text
    assert r.json()["execution_mode"] == "platform"
    r = client.put(f"/api/v1/goals/{goal['id']}/execution-mode", headers=h_admin1, json={"execution_mode": "executor"})
    assert r.status_code == 200 and r.json()["execution_mode"] == "executor"

    # 实验行快照执行方式并进入 DTO
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        exp = sim.create_experiment_row(db, g, idea={"change": "调参"}, slot=1, real=False)
        db.commit()
        assert exp.execution_mode == "executor" and exp.launch_state == "preparing"
        dto = sim.experiment_to_dto(g, exp)
        assert dto["execution_mode"] == "executor"
        g2 = db.get(Goal, default_goal["id"])
        exp2 = sim.create_experiment_row(db, g2, idea={"change": "调参"}, slot=1, real=False)
        assert exp2.execution_mode == "platform"


# ---------------------------------------------------------------- 2) 准备阶段提交后会话保持
def test_prep_submit_keeps_executor_session_open(client, h_admin1, app, fake_remote, monkeypatch):
    goal_id, exp_id, _ = _create_exp(
        app, client, h_admin1, name="提交保持项目", launch_state="preparing",
        remote_status=None, remote_started_at=None,
    )
    fake_remote.dirs.add("/data/ref-project")

    def handler(idx, messages):
        if idx == 0:
            yield _done("", tool_calls=[_tc("c1", "submit_training", {"note": "准备完毕"})])
            return
        yield _done("不应再请求")

    _fake_stream(monkeypatch, handler)
    app.state.settings.llm_agents_enabled = True
    try:
        with app.state.session_factory() as db:
            goal = db.get(Goal, goal_id)
            exp = db.get(Experiment, exp_id)
            result, run = experiment_workspace_agent(
                db, goal, exp, idea=DISPATCH_IDEA, settings=app.state.settings, transport=None,
            )
            db.commit()
    finally:
        app.state.settings.llm_agents_enabled = False
    assert result is not None and run is not None and run.status == "ok"
    assert result["decision"] == "submit" and result["keep_open"] is True
    sess = _session(app, exp_id)
    assert sess.status == "running" and sess.finished_at is None


# ---------------------------------------------------------------- 3) 监督会话：查状态 / 列 checkpoint / 评估 / 收口
def test_supervisor_tools_and_finalize(client, h_admin1, app, fake_remote, monkeypatch):
    configure_agent(client, h_admin1, context_tokens=32000)
    project = create_project(client, h_admin1, name="监督收口项目")
    env = _bind_env(client, h_admin1, project["id"])
    goal_dto = _create_goal(client, h_admin1, project["id"], name="监督收口目标", execution_mode="executor")
    remote_dir = f"/data/orbit/p{project['id']}/g{goal_dto['id']}/exp-000001"
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        names = sim.metric_names(goal)
        latest = {name: 93.5 + i for i, name in enumerate(names)}
        goal.state = "研究中"
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书", state="running",
            env_id=env["id"], remote_dir=remote_dir, workspace=remote_dir,
            launch_state="submitted", execution_mode="executor",
            remote_status="exited", remote_exit=0, remote_started_at=utcnow(),
            remote_metrics={
                "latest": latest,
                "points": [{"name": names[0], "value": latest[names[0]], "epoch": 2, "total_epochs": 2}],
                "progress": {"unit": "epoch", "value": 2, "total": 2, "percent": 100},
            },
            remote_log="epoch 1 loss 0.8\nepoch 2 loss 0.5\n",
        )
        db.add(exp)
        db.commit()
        goal_id, exp_id = goal.id, exp.id
    fake_remote.poll_line = "exit=0\npid=4321\nalive=0\nlogsize=12\nmetrics=1\neval=1\n"
    checkpoint_path = f"{remote_dir}/epoch-2.pt"
    fake_remote.files[checkpoint_path] = b"ckpt"
    with app.state.session_factory() as db:
        goal_names = sim.metric_names(db.get(Goal, goal_id))

    monkeypatch.setattr(remote_exec, "_list_checkpoints", lambda target, d: [("epoch-2.pt", 2048)])
    monkeypatch.setattr(
        remote_exec, "_training_checkpoint_meta",
        lambda target, d: {"epoch-2.pt": {"epoch": 2, "step": None, "loss": 0.5}},
    )
    seen_eval: dict = {}

    def fake_eval(target, env_, d, name):
        seen_eval["name"] = name
        return ({n: 94.25 + i for i, n in enumerate(goal_names)}, 2, 0.5, None, True)

    monkeypatch.setattr(remote_exec, "_eval_checkpoint", fake_eval)
    monkeypatch.setattr(remote_exec, "_sync_checkpoints", lambda *a, **k: False)
    monkeypatch.setattr(agent_svc, "experiment_agent_report", lambda *a, **k: ({"report": "ok", "lesson": "ok"}, None))

    def handler(idx, messages):
        yield _done("", tool_calls=[
            _tc("t1", "get_training_status", {"log_lines": 5}),
            _tc("t2", "list_checkpoints", {}),
            _tc("t3", "run_eval", {"checkpoint": "epoch-2.pt", "split": "dev"}),
            _tc("t4", "get_training_status", {"log_lines": 5}),
            _tc("t5", "finish_experiment", {"note": "最佳 checkpoint epoch-2，指标 94.25"}),
        ])

    _fake_stream(monkeypatch, handler)
    app.state.settings.llm_agents_enabled = True
    try:
        with app.state.session_factory() as db:
            exp = db.get(Experiment, exp_id)
            goal = db.get(Goal, goal_id)
            result, run = experiment_supervisor_agent(
                db, goal, exp, settings=app.state.settings, transport=None, resume=False,
            )
            db.commit()
    finally:
        app.state.settings.llm_agents_enabled = False
    assert result is not None and run is not None and run.status == "ok"
    assert result["decision"] == "finish" and "epoch-2" in result["note"]
    assert seen_eval.get("name") == "epoch-2.pt"
    events = _events(app, exp_id)
    by_name = {e.data.get("name"): e for e in events if e.type == "tool_result"}
    for n in ("get_training_status", "list_checkpoints", "run_eval", "finish_experiment"):
        assert by_name[n].data.get("ok") is True, by_name[n].data
    list_body = json.loads(by_name["list_checkpoints"].data["output"].split("\n\n", 1)[-1])
    assert [c["name"] for c in list_body["checkpoints"]] == ["epoch-2.pt"]

    with app.state.session_factory() as db:
        rows = db.scalars(select(Checkpoint).where(Checkpoint.experiment_id == exp_id)).all()
        assert len(rows) == 1 and rows[0].metrics and list(rows[0].metrics.values())[0] == 94.25
        assert set(rows[0].metrics.keys()) == set(goal_names)

    # 平台按执行者决定兜底收口：写入指标 / 最佳 / 完成
    executor_supervisor._finalize_fallback(
        app.state.session_factory, exp_id, app.state.settings, None, result,
    )
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        assert exp.state == "completed" and exp.result == "刷新最佳"
        assert exp.metrics and exp.metrics[0] == 94.25
        assert "执行者监督备注" in (exp.note or "") and "epoch-2" in (exp.note or "")
        rows = db.scalars(select(Checkpoint).where(Checkpoint.experiment_id == exp_id)).all()
        assert any(r.role == "metric_best" and r.protected for r in rows)


# ---------------------------------------------------------------- 4) 轮询：监督活跃时暂不收口，结束后兜底
def test_poll_goal_defers_to_supervision_and_falls_back(client, h_admin1, app, fake_remote, monkeypatch):
    goal_id, exp_id, remote_dir = _create_exp(app, client, h_admin1, name="轮询兜底项目")
    fake_remote.poll_line = "exit=0\npid=4321\nalive=0\nlogsize=0\nmetrics=0\neval=0\n"

    monkeypatch.setattr(remote_exec, "_sync_checkpoints", lambda *a, **k: False)
    monkeypatch.setattr(agent_svc, "experiment_agent_report", lambda *a, **k: ({"report": "ok", "lesson": "ok"}, None))
    monkeypatch.setattr(executor_supervisor, "is_active", lambda eid: True)

    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = db.get(Experiment, exp_id)
        env = db.get(TrainingEnv, exp.env_id)
        remote_exec.reset_poll_state()
        changed = remote_exec.poll_goal(db, app.state.settings, goal, [exp], goal.project, env, transport=None)
        db.commit()
        assert changed is True
        assert exp.state == "running" and exp.remote_exit == 0 and exp.remote_status == "exited"

    # 监督线程已结束（非活跃）：平台下次轮询按默认规则兜底收口
    monkeypatch.setattr(executor_supervisor, "is_active", lambda eid: False)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = db.get(Experiment, exp_id)
        env = db.get(TrainingEnv, exp.env_id)
        remote_exec.reset_poll_state()
        remote_exec.poll_goal(db, app.state.settings, goal, [exp], goal.project, env, transport=None)
        db.commit()
        assert exp.state == "completed"
        assert "缺少指标" in (exp.note or "")


# ---------------------------------------------------------------- 5) 平台唤醒与终止控制
def test_supervision_control_wake_dedupe_and_terminate(client, h_admin1, app, monkeypatch):
    goal_id, exp_id, remote_dir = _create_exp(app, client, h_admin1, name="监督控制项目")
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = db.get(Experiment, exp_id)
        exp.remote_exit = 0
        exp.remote_status = "exited"
        db.add(ExperimentAgentSession(
            firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp_id, status="running",
            model="mock", context={}, summary="", error="",
            runtime={"phase": "supervise", "supervise": True, "supervise_done": False},
        ))
        db.commit()

    started: list[tuple] = []
    monkeypatch.setattr(
        executor_supervisor, "start_supervision",
        lambda factory, eid, settings=None, transport=None, resume=False: started.append((eid, resume)) or True,
    )
    with app.state.session_factory() as db:
        res1 = agent_svc.supervision_control(db, exp_id, "wake", settings=app.state.settings)
        res2 = agent_svc.supervision_control(db, exp_id, "wake", settings=app.state.settings)
    assert res1["delivered"] and res1["event_seq"] > 0 and res1["restarted"] is True
    assert res2["event_seq"] == res1["event_seq"]  # 已有未领取的同类事件时复用
    assert len(started) == 2  # 无活跃监督线程时每次 wake 尝试重投（is_active 由真实 registry 判断）
    events = _events(app, exp_id)
    exits = [
        e for e in events
        if e.type == "status" and ((e.data or {}).get("meta") or {}).get("kind") == "supervise_exited"
    ]
    assert len(exits) == 1 and (exits[0].data or {}).get("status") == "queued"

    with app.state.session_factory() as db:
        agent_svc.supervision_control(db, exp_id, "terminate", reason="人工停止")
    assert experiment_trace.stop_requested(exp_id) is True
    experiment_trace.clear_stop_signal(exp_id)


# ---------------------------------------------------------------- 6) 重启续跑判断
def test_resume_verdict_resumes_executor_supervision(client, h_admin1, app, monkeypatch):
    goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="监督续跑项目")
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        row = ExperimentAgentSession(
            firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp_id, status="running",
            model="mock", context={}, summary="", error="",
            runtime={"phase": "supervise", "supervise": True, "supervise_done": False},
        )
        db.add(row)
        db.commit()
        action, status, note = experiment_trace._resume_verdict(db, row)
        assert action == "resume" and status == "resuming"
        row.status = "resuming"  # resume_interrupted_sessions 投递前的条件更新
        db.commit()

    started: list[tuple] = []
    monkeypatch.setattr(
        executor_supervisor, "start_supervision",
        lambda factory, eid, settings=None, transport=None, resume=False: started.append((eid, resume)) or True,
    )
    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a: True)
    called = {"workspace": 0}
    monkeypatch.setattr(
        agent_svc, "experiment_workspace_agent",
        lambda *a, **k: called.__setitem__("workspace", called["workspace"] + 1) or (None, None),
    )
    experiment_trace._resume_worker(app.state.session_factory, exp_id, app.state.settings, None)
    assert started == [(exp_id, True)]
    assert called["workspace"] == 0


# ---------------------------------------------------------------- 7) 监督等待由平台事件 / 新消息唤醒
def test_supervisor_wait_wakes_on_user_message(client, h_admin1, app, fake_remote, monkeypatch):
    goal_id, exp_id, remote_dir = _create_exp(app, client, h_admin1, name="监督等待项目")
    monkeypatch.setattr(executor_supervisor, "start_supervision", lambda *a, **k: False)

    def handler(idx, messages):
        if idx == 0:
            yield _done("训练进行中，等待退出提醒。")
            return
        if idx == 1:
            yield _done("", tool_calls=[_tc("w1", "finish_experiment", {"note": "收到消息后收口"})])
            return
        yield _done("不应再请求")

    _fake_stream(monkeypatch, handler)
    app.state.settings.llm_agents_enabled = True
    posted = threading.Event()

    def poster():
        deadline = time.time() + 8
        while time.time() < deadline:
            with app.state.session_factory() as db:
                if experiment_trace._session_open(db, exp_id):
                    try:
                        experiment_trace.queue_user_message(db, exp_id, "训练还好吗？", sender="user")
                    except Exception:
                        time.sleep(0.05)
                        continue
                    posted.set()
                    return
            time.sleep(0.05)

    thread = threading.Thread(target=poster, daemon=True)
    thread.start()
    try:
        with app.state.session_factory() as db:
            goal = db.get(Goal, goal_id)
            exp = db.get(Experiment, exp_id)
            t0 = time.time()
            result, run = experiment_supervisor_agent(
                db, goal, exp, settings=app.state.settings, transport=None, resume=False,
            )
            db.commit()
            elapsed = time.time() - t0
    finally:
        app.state.settings.llm_agents_enabled = False
    assert posted.is_set()
    assert result is not None and result["decision"] == "finish"
    assert elapsed < 10
    events = _events(app, exp_id)
    kinds = [((e.data or {}).get("meta") or {}).get("kind") for e in events if e.type == "status"]
    assert "supervise_wait" in kinds
    users = [e for e in events if e.type == "user"]
    assert any((e.data or {}).get("content") == "训练还好吗？" for e in users)
    sess = _session(app, exp_id)
    assert sess.status == "done"
    assert sess.runtime.get("supervise_done") is True
    # 未收口前没有平台兜底收口（实验仍 running，等待 supervisor runner 收口）
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        assert exp.state == "running"
