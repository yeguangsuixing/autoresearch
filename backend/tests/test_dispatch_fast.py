"""协调者显式派发提速：直接携带方向、绕过 5 秒退避、超时自动加长重试一次。"""
import json
import time

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models import Experiment, Goal, User
from app.providers.llm import LLMError
from app.services import agent as agent_svc
from app.services import dispatch_jobs, sim
from app.services.coordinator_tools import execute
from tests.conftest import configure_agent
from tests.test_coordinator_stop import _me
from tests.test_dispatch_control import (
    _clear_dispatch_state,
    _enable_coordinator,
    _goal,
    _researching,
)


def _direction(**overrides):
    idea = {
        "title": "余弦退火",
        "change": "把固定学习率换成分段余弦退火",
        "hypothesis": "后期收敛更稳，验证集波动变小",
        "rationale": "最近两次实验都在后期震荡",
        "risk": "前期下降可能略慢",
    }
    idea.update(overrides)
    return idea


def test_seed_direction_truncates_and_requires_title_and_change():
    from app.services.coordinator_tools import _seed_direction

    idea = _seed_direction({"title": "方" * 200, "change": "改" * 3000, "hypothesis": "假" * 900,
                            "rationale": "由" * 900, "risk": "险" * 900})
    assert len(idea["title"]) == 120
    assert len(idea["change"]) == 2000
    assert len(idea["hypothesis"]) == 600
    assert len(idea["rationale"]) == 600
    assert len(idea["risk"]) == 400
    assert _seed_direction(None) is None
    with pytest.raises(ValueError):
        _seed_direction({"title": "只有标题"})
    with pytest.raises(ValueError):
        _seed_direction({"change": "只有改动"})
    with pytest.raises(ValueError):
        _seed_direction("余弦退火")


def test_start_experiment_with_direction_skips_model(client, h_admin1, app, monkeypatch):
    goal = _goal(client, h_admin1, "直带方向项目")
    _researching(app, goal["id"])
    _enable_coordinator(client, h_admin1, app)
    calls: list[dict] = []

    def fail_if_called(*args, **kwargs):
        calls.append(kwargs)
        raise AssertionError("协调者已带 direction，不应再调用模型生成方向")

    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a, **k: True)
    monkeypatch.setattr(agent_svc, "coordinator_dispatch", fail_if_called)
    monkeypatch.setattr(
        agent_svc, "experiment_workspace_agent",
        lambda *a, **k: ({"summary": "按方向改动", "decision": "submit"}, None),
    )
    try:
        with app.state.session_factory() as db:
            user = db.get(User, _me(client, h_admin1)["id"])
            ok, msg, body = execute(
                db, user, goal["id"], "start_experiment",
                {"reason": "总结完成，按计划开下一个", "direction": _direction()},
                settings=app.state.settings,
            )
        assert ok and "已开始准备实验" in msg and "准备中" in msg, msg
        payload = json.loads(body)
        assert payload["added"] == 1 and payload["state"] == "preparing" and payload["serials"] == [1]
        assert calls == []
        assert goal["id"] not in sim._DISPATCH_BACKOFF
        assert dispatch_jobs.wait_for_idle(15)
        with app.state.session_factory() as db:
            exp = db.scalar(select(Experiment).where(Experiment.goal_id == goal["id"]))
            assert exp is not None
            assert exp.launch_state == "sim"
            assert exp.idea["title"] == "余弦退火"
            assert exp.idea["change"] == "把固定学习率换成分段余弦退火"
            assert exp.idea["hypothesis"] == "后期收敛更稳，验证集波动变小"
            assert exp.idea["rationale"] == "最近两次实验都在后期震荡"
            assert exp.idea["risk"] == "前期下降可能略慢"
            assert exp.idea["action"] == "dispatch"
            assert exp.idea["kind"] == "model"
    finally:
        app.state.settings.llm_agents_enabled = False
        _clear_dispatch_state(goal["id"])


def test_start_experiment_direction_without_change_errors_without_model_call(client, h_admin1, app, monkeypatch):
    goal = _goal(client, h_admin1, "方向缺字段项目")
    _researching(app, goal["id"])
    _enable_coordinator(client, h_admin1, app)
    calls: list[dict] = []

    def fail_if_called(*args, **kwargs):
        calls.append(kwargs)
        raise AssertionError("direction 不完整时应直接报错，不应回退到模型调用")

    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a, **k: True)
    monkeypatch.setattr(agent_svc, "coordinator_dispatch", fail_if_called)
    try:
        with app.state.session_factory() as db:
            user = db.get(User, _me(client, h_admin1)["id"])
            ok, msg, body = execute(
                db, user, goal["id"], "start_experiment",
                {"reason": "派发", "direction": {"title": "只给了标题"}},
                settings=app.state.settings,
            )
            assert not ok and body == ""
            assert "title 与 change" in msg
            assert db.scalar(select(Experiment).where(Experiment.goal_id == goal["id"])) is None
        assert calls == []
    finally:
        app.state.settings.llm_agents_enabled = False
        _clear_dispatch_state(goal["id"])


def test_explicit_dispatch_retries_in_backoff_background_still_blocked(client, h_admin1, app, monkeypatch):
    goal = _goal(client, h_admin1, "退避内重试项目")
    _researching(app, goal["id"])
    _enable_coordinator(client, h_admin1, app)
    seen: list[bool] = []

    def fake_dispatch(db, g, **kwargs):
        seen.append(bool(kwargs.get("force_dispatch")))
        return {"title": "退避后立即派发", "change": "把学习率减半"}, None

    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a, **k: True)
    monkeypatch.setattr(agent_svc, "coordinator_dispatch", fake_dispatch)
    monkeypatch.setattr(agent_svc, "experiment_workspace_agent", lambda *a, **k: (None, None))
    try:
        with app.state.session_factory() as db:
            g = db.get(Goal, goal["id"])
            sim._DISPATCH_BACKOFF[g.id] = time.monotonic() + 4.0
            sim._record_dispatch_failure(g.id, serial=7, model="orbit-demo", error="请求超时（60s）")
            # 后台自动派发：退避期内不调用模型
            assert sim.fill_goal(db, g, settings=app.state.settings) == 0
            db.commit()
        assert seen == []

        with app.state.session_factory() as db:
            g = db.get(Goal, goal["id"])
            # 显式派发（start_experiment 路径）：退避期内仍立即重试一次
            assert sim.fill_goal(
                db, g, settings=app.state.settings, respect_hold=False, ignore_wait=True,
                raise_on_agent_error=True,
            ) == 1
            db.commit()
        assert seen == [True]
        assert goal["id"] not in sim._DISPATCH_BACKOFF
        assert goal["id"] not in sim._DISPATCH_FAILURE
    finally:
        app.state.settings.llm_agents_enabled = False
        _clear_dispatch_state(goal["id"])


def _timeout_dispatch(monkeypatch, replies: list):
    """假 _call_json：按顺序返回 replies，遇到 LLMError 实例就抛出。"""
    calls: list[int] = []

    def fake_call(client, build_messages, context_tokens, *, temperature, max_tokens):
        calls.append(len(calls) + 1)
        messages = build_messages(max(384, 1200))
        data = replies[min(len(calls) - 1, len(replies) - 1)]
        if isinstance(data, Exception):
            raise data
        return data, {"content": json.dumps(data, ensure_ascii=False)}, messages

    # _call_json 由 agent.py 重新导出，coordinator_dispatch 内的裸名调用解析的是 agent 模块命名空间
    monkeypatch.setattr(agent_svc, "_call_json", fake_call)
    return calls


def _capture_build_timeouts(monkeypatch) -> list[float | None]:
    timeouts: list[float | None] = []
    from app.services import llm_config

    real_build = llm_config._build_client

    def fake_build(settings, cfg, opts, transport=None, *, timeout=None, max_retries=None, role=None):
        timeouts.append(timeout)
        return real_build(
            settings, cfg, opts, transport, timeout=timeout, max_retries=max_retries, role=role,
        )

    # sim_agent（llm_config 模块内）与 coordinator_dispatch 的重试分支（agent 模块内）各自解析本模块命名空间
    monkeypatch.setattr(llm_config, "_build_client", fake_build)
    monkeypatch.setattr(agent_svc, "_build_client", fake_build)
    return timeouts


def test_explicit_dispatch_timeout_retries_with_doubled_timeout(client, h_admin1, app, monkeypatch):
    """显式派发（fill_goal 路径）超时后自动加长超时重试一次。"""
    goal = _goal(client, h_admin1, "超时加长重试项目")
    _researching(app, goal["id"])
    configure_agent(client, h_admin1, timeout_seconds=300, sim_timeout_seconds=60)
    app.state.settings.llm_agents_enabled = True
    calls = _timeout_dispatch(monkeypatch, [
        LLMError("请求超时（60s）：上游未在超时内返回", retryable=True),
        {"title": "超时重试方向", "change": "把批量大小减半"},
    ])
    timeouts = _capture_build_timeouts(monkeypatch)
    monkeypatch.setattr(agent_svc, "experiment_workspace_agent", lambda *a, **k: (None, None))
    try:
        with app.state.session_factory() as db:
            g = db.get(Goal, goal["id"])
            assert sim.fill_goal(
                db, g, settings=app.state.settings, respect_hold=False, ignore_wait=True,
                raise_on_agent_error=True,
            ) == 1
            db.commit()
        assert len(calls) == 2
        assert timeouts == [60.0, 120.0]
        assert goal["id"] not in sim._DISPATCH_BACKOFF
        with app.state.session_factory() as db:
            exp = db.scalar(select(Experiment).where(Experiment.goal_id == goal["id"]))
            assert exp is not None and exp.idea["title"] == "超时重试方向"
    finally:
        app.state.settings.llm_agents_enabled = False
        _clear_dispatch_state(goal["id"])


def test_explicit_dispatch_timeout_twice_reports_actionable_error(client, h_admin1, app, monkeypatch):
    """显式派发两次超时：返回可执行的错误提示并进入退避。"""
    goal = _goal(client, h_admin1, "两次超时项目")
    _researching(app, goal["id"])
    configure_agent(client, h_admin1, timeout_seconds=300, sim_timeout_seconds=60)
    app.state.settings.llm_agents_enabled = True
    calls = _timeout_dispatch(monkeypatch, [LLMError("请求超时（60s）：上游未在超时内返回", retryable=True)])
    timeouts = _capture_build_timeouts(monkeypatch)
    try:
        with app.state.session_factory() as db:
            g = db.get(Goal, goal["id"])
            with pytest.raises(HTTPException) as excinfo:
                sim.fill_goal(
                    db, g, settings=app.state.settings, respect_hold=False, ignore_wait=True,
                    raise_on_agent_error=True,
                )
            db.rollback()
        detail = str(excinfo.value.detail)
        assert "调大「后台调度超时」" in detail
        assert "60s" in detail and "120s 重试仍失败" in detail
        assert len(calls) == 2
        assert timeouts == [60.0, 120.0]
        remaining = sim._DISPATCH_BACKOFF[goal["id"]] - time.monotonic()
        assert 0 < remaining <= 5.0
        failure = sim._DISPATCH_FAILURE[goal["id"]]
        assert failure["serial"] == 1
        assert "请求超时" in failure["error"]
        state = sim.dispatch_backoff_state(goal["id"])
        assert state and state["retry_in_seconds"] <= 5
    finally:
        app.state.settings.llm_agents_enabled = False
        _clear_dispatch_state(goal["id"])
