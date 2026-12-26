"""实验异步准备：方向必填、准备中快速返回、后台状态机、执行者 Agent 决策工具。

派发工具只创建「准备中」实验并立即返回；工作区 / 执行者 Agent / 提交都在后台线程完成，
本文件用假工作区与假 Agent（不访问 SSH 与外网）覆盖各条分支。
"""
from __future__ import annotations

import json
import time

import httpx
import pytest

from app.models import CoordinatorNotice, Experiment, Goal, User
from app.services import agent as agent_svc
from app.services import dispatch_jobs, remote_exec, workspace
from app.services.agent import experiment_workspace_agent
from app.services.coordinator_tools import execute
from app.services.locks import goal_lock
from tests.conftest import configure_agent, create_goal
from tests.test_contract_gate import _real_project, _set_goal_state
from tests.test_coordinator_stop import _me
from tests.test_dispatch_control import _goal, _researching

DIRECTION = {"title": "余弦退火", "change": "把固定学习率换成分段余弦退火"}


def _start(client, app, headers, goal_id, payload=None):
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, headers)["id"])
        return execute(
            db, user, goal_id, "start_experiment",
            {"purpose": "派发实验", **(payload or {})}, settings=app.state.settings,
        )


def _exps(app, goal_id):
    with app.state.session_factory() as db:
        rows = (
            db.query(Experiment).filter(Experiment.goal_id == goal_id).order_by(Experiment.serial).all()
        )
        return [
            {
                "id": e.id, "serial": e.serial, "state": e.state, "result": e.result, "note": e.note,
                "launch_state": e.launch_state, "prompt_snapshot": e.prompt_snapshot,
                "workspace": e.workspace, "idea": e.idea, "workspace_note": e.workspace_note,
            }
            for e in rows
        ]


def _notices(app, goal_id):
    with app.state.session_factory() as db:
        rows = (
            db.query(CoordinatorNotice)
            .filter(CoordinatorNotice.goal_id == goal_id)
            .order_by(CoordinatorNotice.id)
            .all()
        )
        return [n.text for n in rows]


def _real_goal(client, app, headers, *, name, contract_ok=True):
    project, env_id = _real_project(client, headers, app, name=name, contract_ok=contract_ok)
    goal = create_goal(client, headers, project["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    _set_goal_state(app, goal["id"], "研究中")
    return goal, env_id


def _fake_workspace(monkeypatch, *, error=None, delay=0.0, calls=None):
    def fake(db, settings, *, project, goal, exp, idea=None, env=None):
        if calls is not None:
            calls.append(("workspace", time.monotonic()))
        if delay:
            time.sleep(delay)
        if error is not None:
            raise RuntimeError(error)
        return None, {}

    monkeypatch.setattr(workspace, "create_experiment_workspace", fake)
    return fake


def _fake_agent(monkeypatch, result=None, error=None, calls=None):
    def fake(db, goal, exp, *, idea, settings, transport=None, **kwargs):
        if calls is not None:
            calls.append(("agent", time.monotonic()))
        if error is not None:
            raise RuntimeError(error)
        return result, None

    monkeypatch.setattr(agent_svc, "experiment_workspace_agent", fake)
    return fake


def _fake_submit(monkeypatch, *, ok=True):
    submitted = []

    def fake(db, settings, project, goal, exp, env):
        submitted.append(exp.serial)
        if ok:
            exp.launch_state = "submitted"
        return ok

    monkeypatch.setattr(remote_exec, "submit_remote_job", fake)
    return submitted

# ---------------------------------------------------------------- 方向必填
@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"direction": {}},
        {"direction": {"title": "只有标题"}},
        {"direction": {"change": "只有改动"}},
        {"direction": "余弦退火"},
    ],
)
def test_start_experiment_requires_direction(client, h_admin1, app, monkeypatch, payload):
    goal = _goal(client, h_admin1, "方向必填项目")
    _researching(app, goal["id"])
    configure_agent(client, h_admin1)
    app.state.settings.llm_agents_enabled = True
    calls = []

    def fake_dispatch(*args, **kwargs):
        calls.append(kwargs)
        raise AssertionError("start_experiment 不再调用方向模型")

    monkeypatch.setattr(agent_svc, "coordinator_dispatch", fake_dispatch)
    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a, **k: True)
    try:
        ok, msg, body = _start(client, app, h_admin1, goal["id"], payload)
    finally:
        app.state.settings.llm_agents_enabled = False
    assert not ok and body == ""
    assert "start_experiment 需要 direction" in msg and "title 与 change 必填" in msg
    assert calls == []
    assert _exps(app, goal["id"]) == []


def test_start_experiment_returns_preparing_immediately(client, h_admin1, app, monkeypatch):
    goal = _goal(client, h_admin1, "准备中返回项目")
    _researching(app, goal["id"])
    _fake_workspace(monkeypatch, delay=0.6)
    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a, **k: False)
    started = time.monotonic()
    ok, msg, body = _start(client, app, h_admin1, goal["id"], {"direction": DIRECTION})
    elapsed = time.monotonic() - started
    assert ok and msg == "已开始准备实验 #1（准备中）", msg
    assert json.loads(body) == {"added": 1, "serials": [1], "state": "preparing"}
    assert elapsed < 0.5, f"start_experiment 应立即返回，实际耗时 {elapsed:.2f}s"
    rows = _exps(app, goal["id"])
    assert len(rows) == 1 and rows[0]["state"] == "running" and rows[0]["launch_state"] == "preparing"
    assert rows[0]["prompt_snapshot"] == "" and rows[0]["idea"]["title"] == "余弦退火"
    assert dispatch_jobs.wait_for_idle(15)
    assert _exps(app, goal["id"])[0]["launch_state"] == "sim"


def test_start_experiment_does_not_hold_goal_lock_while_preparing(client, h_admin1, app, monkeypatch):
    goal, _env = _real_goal(client, app, h_admin1, name="锁内不跑准备项目")
    calls = []
    _fake_workspace(monkeypatch, error="boom", delay=0.6, calls=calls)
    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a, **k: False)
    ok, msg, _body = _start(client, app, h_admin1, goal["id"], {"direction": DIRECTION})
    assert ok and "准备中" in msg
    # 返回时后台仍在准备（工作区尚未完成）：此时其他目标操作必须能立即拿到 goal_lock
    assert dispatch_jobs.pending_ids()
    t0 = time.monotonic()
    with goal_lock:
        pass
    assert time.monotonic() - t0 < 0.2
    assert dispatch_jobs.wait_for_idle(15)
    assert calls and calls[0][0] == "workspace"


# ---------------------------------------------------------------- 后台准备状态机
def test_background_workspace_failure_aborts_without_submit(client, h_admin1, app, monkeypatch):
    goal, _env = _real_goal(client, app, h_admin1, name="工作区失败项目")
    _fake_workspace(monkeypatch, error="远端目录不可写")
    submitted = _fake_submit(monkeypatch)
    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a, **k: True)
    _fake_agent(monkeypatch, result={"summary": "不该执行", "decision": "submit"})
    ok, _msg, _body = _start(client, app, h_admin1, goal["id"], {"direction": DIRECTION})
    assert ok
    assert dispatch_jobs.wait_for_idle(15)
    exp = _exps(app, goal["id"])[0]
    assert exp["state"] == "interrupted" and exp["result"] == "中断"
    assert exp["launch_state"] == "aborted" and "工作目录创建失败" in exp["note"]
    assert submitted == []
    texts = _notices(app, goal["id"])
    assert any("#1" in t and "未提交训练" in t for t in texts), texts


def test_background_agent_submit_publishes_training(client, h_admin1, app, monkeypatch):
    goal, _env = _real_goal(client, app, h_admin1, name="Agent 提交项目")
    _fake_workspace(monkeypatch)
    submitted = _fake_submit(monkeypatch)
    calls = []
    _fake_agent(monkeypatch, result={"summary": "按方向改好了", "decision": "submit", "note": "只改了学习率"}, calls=calls)
    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a, **k: True)
    ok, _msg, _body = _start(client, app, h_admin1, goal["id"], {"direction": DIRECTION})
    assert ok
    assert dispatch_jobs.wait_for_idle(15)
    exp = _exps(app, goal["id"])[0]
    assert calls and calls[0][0] == "agent"
    assert submitted == [1]
    assert exp["launch_state"] == "submitted" and exp["state"] == "running"
    assert exp["prompt_snapshot"].strip()
    assert "按方向改好了" in (exp["workspace_note"] or "")
    texts = _notices(app, goal["id"])
    assert any("准备完成" in t and "#1" in t for t in texts), texts


def test_background_agent_abort_skips_training(client, h_admin1, app, monkeypatch):
    goal, _env = _real_goal(client, app, h_admin1, name="Agent 放弃项目")
    _fake_workspace(monkeypatch)
    submitted = _fake_submit(monkeypatch)
    _fake_agent(
        monkeypatch,
        result={"summary": "改动未完成", "decision": "abort", "reason": "关键依赖缺失无法验证"},
    )
    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a, **k: True)
    ok, _msg, _body = _start(client, app, h_admin1, goal["id"], {"direction": DIRECTION})
    assert ok
    assert dispatch_jobs.wait_for_idle(15)
    exp = _exps(app, goal["id"])[0]
    assert submitted == []
    assert exp["state"] == "interrupted" and exp["result"] == "中断" and exp["launch_state"] == "aborted"
    assert "关键依赖缺失无法验证" in exp["note"]
    texts = _notices(app, goal["id"])
    assert any("关键依赖缺失无法验证" in t for t in texts), texts


def test_background_agent_crash_aborts_without_submit(client, h_admin1, app, monkeypatch):
    goal, _env = _real_goal(client, app, h_admin1, name="Agent 崩溃项目")
    _fake_workspace(monkeypatch)
    submitted = _fake_submit(monkeypatch)
    _fake_agent(monkeypatch, error="模型连接中断")
    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a, **k: True)
    ok, _msg, _body = _start(client, app, h_admin1, goal["id"], {"direction": DIRECTION})
    assert ok
    assert dispatch_jobs.wait_for_idle(15)
    exp = _exps(app, goal["id"])[0]
    assert submitted == []
    assert exp["state"] == "interrupted" and exp["launch_state"] == "aborted"
    assert "模型连接中断" in exp["note"]
    assert any("准备失败" in t for t in _notices(app, goal["id"]))


def test_background_agent_without_decision_defaults_to_abort(client, h_admin1, app, monkeypatch):
    goal, _env = _real_goal(client, app, h_admin1, name="Agent 未决定项目")
    _fake_workspace(monkeypatch)
    submitted = _fake_submit(monkeypatch)
    _fake_agent(monkeypatch, result={"summary": "改了一些文件"})
    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a, **k: True)
    ok, _msg, _body = _start(client, app, h_admin1, goal["id"], {"direction": DIRECTION})
    assert ok
    assert dispatch_jobs.wait_for_idle(15)
    exp = _exps(app, goal["id"])[0]
    assert submitted == []
    assert exp["state"] == "interrupted" and exp["launch_state"] == "aborted"
    assert "未给出提交或放弃的决定" in exp["note"]


def test_background_sim_mode_starts_simulation(client, h_admin1, app, monkeypatch):
    goal = _goal(client, h_admin1, "模拟准备项目")
    _researching(app, goal["id"])
    _fake_workspace(monkeypatch)
    submitted = _fake_submit(monkeypatch)
    _fake_agent(monkeypatch, result={"summary": "模拟改动完成", "decision": "submit"})
    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a, **k: True)
    ok, _msg, _body = _start(client, app, h_admin1, goal["id"], {"direction": DIRECTION})
    assert ok
    assert dispatch_jobs.wait_for_idle(15)
    exp = _exps(app, goal["id"])[0]
    assert exp["launch_state"] == "sim" and exp["state"] == "running"
    assert submitted == []
    assert any("模拟" in t for t in _notices(app, goal["id"]))

# ---------------------------------------------------------------- 执行者 Agent 决策工具
@pytest.fixture
def install_llm(app):
    def install(handler):
        app.state.llm_transport = httpx.MockTransport(handler)
        return app.state.llm_transport

    yield install
    app.state.llm_transport = None


def _sse(*chunks):
    body = "".join("data: " + json.dumps(c, ensure_ascii=False) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "text/event-stream"})


def _tool_chunk(name, args, call_id="c1"):
    return {
        "id": "s", "object": "chat.completion.chunk", "model": "orbit-demo",
        "choices": [{
            "index": 0,
            "delta": {"tool_calls": [{
                "index": 0, "id": call_id, "type": "function",
                "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
            }]},
            "finish_reason": "tool_calls",
        }],
    }


def _text_chunk(text):
    return {
        "id": "s", "object": "chat.completion.chunk", "model": "orbit-demo",
        "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": "stop"}],
    }


def _make_exp(app, goal_id, *, serial=1):
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=serial, kind=0, slot=1, device="CPU",
            dataset=dict(goal.dataset or {}), tests=list(goal.tests or []), prompt_snapshot="",
            state="running",
        )
        db.add(exp)
        db.commit()
        return exp.id


def _run_agent(app, goal_id, exp_id):
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = db.get(Experiment, exp_id)
        result, run = experiment_workspace_agent(
            db, goal, exp, idea=DIRECTION, settings=app.state.settings,
            transport=app.state.llm_transport,
        )
        db.commit()
        return result, run


def _agent_goal(client, h_admin1, app, name):
    goal = _goal(client, h_admin1, name)
    _researching(app, goal["id"])
    configure_agent(client, h_admin1)
    app.state.settings.llm_agents_enabled = True
    return goal


def test_submit_training_records_decision_and_ends_round(client, h_admin1, app, install_llm):
    goal = _agent_goal(client, h_admin1, app, "决策提交项目")
    exp_id = _make_exp(app, goal["id"])
    seen = []

    def handler(request):
        seen.append(json.loads(request.content.decode("utf-8")))
        return _sse(_tool_chunk("submit_training", {"purpose": "确认可训练", "note": "只改了学习率"}))

    install_llm(handler)
    try:
        result, run = _run_agent(app, goal["id"], exp_id)
    finally:
        app.state.settings.llm_agents_enabled = False
    assert result is not None and run is not None and run.status == "ok"
    assert result["decision"] == "submit" and result["note"] == "只改了学习率"
    assert len(seen) == 1, "给出提交决定后应立即结束本轮，不再请求模型"
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        assert exp.launch_state is None  # 工具本身不提交训练


def test_abort_preparation_records_reason(client, h_admin1, app, install_llm):
    goal = _agent_goal(client, h_admin1, app, "决策放弃项目")
    exp_id = _make_exp(app, goal["id"])
    seen = []

    def handler(request):
        seen.append(json.loads(request.content.decode("utf-8")))
        return _sse(_tool_chunk("abort_preparation", {"purpose": "放弃准备", "reason": "依赖缺失无法验证"}))

    install_llm(handler)
    try:
        result, _run = _run_agent(app, goal["id"], exp_id)
    finally:
        app.state.settings.llm_agents_enabled = False
    assert result["decision"] == "abort" and result["reason"] == "依赖缺失无法验证"
    assert len(seen) == 1
    assert "放弃本次准备" in result["summary"]


def test_abort_preparation_without_reason_is_rejected(client, h_admin1, app, install_llm):
    goal = _agent_goal(client, h_admin1, app, "放弃缺原因项目")
    exp_id = _make_exp(app, goal["id"])
    seen = []

    def handler(request):
        seen.append(json.loads(request.content.decode("utf-8")))
        if len(seen) == 1:
            return _sse(_tool_chunk("abort_preparation", {"purpose": "放弃准备"}))
        return _sse(_text_chunk("无法继续，先说明现状。"))

    install_llm(handler)
    try:
        result, _run = _run_agent(app, goal["id"], exp_id)
    finally:
        app.state.settings.llm_agents_enabled = False
    # 缺 reason 被拒绝：不设决策，Agent 继续下一轮后自然结束 → 没有决定
    assert result["decision"] == ""
    assert len(seen) == 2


def test_workspace_tools_include_decision_tools():
    from app.services.agent import WORKSPACE_TOOLS

    names = {tool["function"]["name"] for tool in WORKSPACE_TOOLS}
    assert {"submit_training", "abort_preparation"} <= names
    abort_tool = next(t for t in WORKSPACE_TOOLS if t["function"]["name"] == "abort_preparation")
    assert abort_tool["function"]["parameters"]["required"] == ["reason"]