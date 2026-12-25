"""协调者总结窗口与实验派发控制：hold、冻结槽位、立即派发。"""
import json
import time
from datetime import timedelta

import pytest
from fastapi import HTTPException

from app.db.base import utcnow
from app.models import Goal, ProjectStrategy, User
from app.services import dispatch_jobs, notices, sim
from app.services.coordinator_tools import execute
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_coordinator_stop import _me


def _goal(client, headers, name, *, n=1):
    project = create_project(client, headers, name=name)
    goal = create_goal(client, headers, project["id"], name=name + "目标", target=[99.9, None, None], concurrency=n)
    return goal


def _researching(app, gid):
    with app.state.session_factory() as db:
        g = db.get(Goal, gid)
        g.state = "研究中"
        db.commit()


def test_fill_goal_respects_dispatch_hold(client, h_admin1, app):
    g = _goal(client, h_admin1, "总结窗口项目")
    _researching(app, g["id"])
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.dispatch_hold_until = utcnow() + timedelta(seconds=60)
        db.commit()
        assert sim.fill_goal(db, goal, settings=app.state.settings) == 0
        assert sim.fill_goal(db, goal, settings=app.state.settings, respect_hold=False) == 1
        db.refresh(goal)
        assert goal.serial == 1


def test_arm_hold_only_when_coordinator_agent_ready(client, h_admin1, app):
    g = _goal(client, h_admin1, "总结窗口代理项目")
    _researching(app, g["id"])
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        sim.arm_dispatch_hold(db, goal, app.state.settings)
        assert goal.dispatch_hold_until is None

    configure_agent(client, h_admin1)
    app.state.settings.llm_agents_enabled = True
    try:
        with app.state.session_factory() as db:
            goal = db.get(Goal, g["id"])
            sim.arm_dispatch_hold(db, goal, app.state.settings)
            assert goal.dispatch_hold_until is not None
            assert goal.dispatch_hold_until > utcnow()
    finally:
        app.state.settings.llm_agents_enabled = False


def test_notice_clear_hold(client, h_admin1, app):
    g = _goal(client, h_admin1, "总结窗口清理项目")
    _researching(app, g["id"])
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.dispatch_hold_until = utcnow() + timedelta(seconds=60)
        db.commit()
    notices.clear_hold(app.state, g["id"])
    with app.state.session_factory() as db:
        assert db.get(Goal, g["id"]).dispatch_hold_until is None


def test_freeze_slot_endpoints(client, h_admin1, h_admin2, app):
    g = _goal(client, h_admin1, "冻结槽位项目", n=2)
    _researching(app, g["id"])

    r = client.post(f"/api/v1/goals/{g['id']}/slots/2/freeze", headers=h_admin1, json={"reason": "GPU 维护"})
    assert r.status_code == 200, r.text
    assert r.json()["held"] == [2]
    assert r.json()["state"] == "研究中"

    # 重复冻结 → 409
    assert client.post(f"/api/v1/goals/{g['id']}/slots/2/freeze", headers=h_admin1, json={}).status_code == 409
    # 越界 → 422
    assert client.post(f"/api/v1/goals/{g['id']}/slots/9/freeze", headers=h_admin1, json={}).status_code == 422
    # 非所有者 → 403/404
    assert client.post(f"/api/v1/goals/{g['id']}/slots/1/freeze", headers=h_admin2, json={}).status_code in (403, 404)

    # 冻结全部槽位 → 干预中
    r = client.post(f"/api/v1/goals/{g['id']}/slots/1/freeze", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    assert r.json()["held"] == [1, 2] and r.json()["state"] == "干预中"

    # 解冻回研究中
    r = client.post(f"/api/v1/goals/{g['id']}/slots/2/unfreeze", headers=h_admin1)
    assert r.status_code == 200
    r = client.post(f"/api/v1/goals/{g['id']}/slots/1/unfreeze", headers=h_admin1)
    assert r.status_code == 200 and r.json()["state"] == "研究中"


def test_freeze_tool_guards(client, h_admin1, app):
    g = _goal(client, h_admin1, "冻结工具项目", n=2)
    _researching(app, g["id"])
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, h_admin1)["id"])
        goal = db.get(Goal, g["id"])

        def freeze(text, slot=2):
            return execute(db, user, g["id"], "freeze_slot", {"slot": slot, "reason": "维护"}, instruction=text)

        # 协调者可自主冻结，不再要求用户消息表达意图
        ok, msg, _ = freeze("")
        assert ok and "已冻结" in msg
        db.refresh(goal)
        assert goal.held == [2]
        # 重复冻结同一槽位 → 明确提示已冻结
        ok, msg, _ = freeze("")
        assert not ok and "已经冻结" in msg


def test_start_experiment_tool_bypasses_hold(client, h_admin1, app):
    g = _goal(client, h_admin1, "立即派发项目")
    _researching(app, g["id"])
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.dispatch_hold_until = utcnow() + timedelta(seconds=120)
        db.commit()
        user = db.get(User, _me(client, h_admin1)["id"])
        ok, msg, body = execute(
            db, user, g["id"], "start_experiment",
            {"reason": "总结完成", "direction": {"title": "小步改动", "change": "把学习率减半"}},
            settings=app.state.settings,
        )
        assert ok and "已开始准备实验" in msg and "准备中" in msg, msg
        assert json.loads(body)["added"] == 1
        db.refresh(goal)
        assert goal.serial == 1
    assert dispatch_jobs.wait_for_idle(15)


def test_start_tool_reports_specific_blockers(client, h_admin1, app):
    goal = _goal(client, h_admin1, "派发阻塞项目", n=2)
    _researching(app, goal["id"])
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        g.held = [1, 2]
        db.commit()
        user = db.get(User, _me(client, h_admin1)["id"])
        ok, msg, body = execute(
            db, user, goal["id"], "start_experiment",
            {"reason": "补派", "direction": {"title": "小步改动", "change": "把学习率减半"}},
            settings=app.state.settings,
        )
        assert ok
        assert "没有可用槽位" in msg and "冻结" in msg
        blockers = json.loads(body)["blockers"]
        assert any("没有可用槽位" in b for b in blockers)


def test_start_tool_ignores_wait_decision(client, h_admin1, app, monkeypatch):
    from app.models import AgentRun
    from app.services import agent as agent_svc

    goal = _goal(client, h_admin1, "显式派发绕过等待项目")
    _researching(app, goal["id"])
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        db.add(AgentRun(
            firm_id=g.firm_id, goal_id=g.id, user_id=1, kind="plan", status="ok", provider="test",
            result={"summary": "wait bypass", "ideas": [{"title": "继续", "change": "保持小步"}]}, response="{}",
        ))
        db.commit()
        user = db.get(User, _me(client, h_admin1)["id"])
        monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *args, **kwargs: True)
        calls: list[dict] = []

        def fake_dispatch(db, goal, **kwargs):
            calls.append(kwargs)
            return {"action": "wait", "reason": "先观察"}, None

        monkeypatch.setattr(agent_svc, "coordinator_dispatch", fake_dispatch)
        ok, msg, body = execute(
            db, user, goal["id"], "start_experiment",
            {"reason": "补派", "direction": {"title": "忽略暂缓", "change": "把学习率减半"}},
            settings=app.state.settings,
        )
        # 显式派发只执行协调者给的方向：不再调用协调者模型，也不受“暂不派发”决策影响
        assert ok and "已开始准备实验" in msg, msg
        assert calls == []
        db.refresh(g)
        assert g.serial == 1
        assert json.loads(body)["added"] == 1
    assert dispatch_jobs.wait_for_idle(15)


def test_dispatch_blockers_hint_when_no_direction(client, h_admin1, app):
    goal = _goal(client, h_admin1, "无方向提示项目")
    _researching(app, goal["id"])
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        blockers = sim.dispatch_blockers(db, g, app.state.settings)
        assert any("Agent 设置" in b for b in blockers), blockers


def _enable_coordinator(client, headers, app):
    configure_agent(client, headers)
    app.state.settings.llm_agents_enabled = True


def test_dispatch_blockers_hint_when_project_has_no_strategy(client, h_admin1, app):
    goal = _goal(client, h_admin1, "无战略提示项目")
    _researching(app, goal["id"])
    _enable_coordinator(client, h_admin1, app)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        blockers = sim.dispatch_blockers(db, g, app.state.settings)
        assert any("还没有研究战略" in b for b in blockers), blockers


def test_dispatch_blockers_hint_when_strategy_misses_goal(client, h_admin1, app):
    goal = _goal(client, h_admin1, "战略漏目标提示项目")
    _researching(app, goal["id"])
    _enable_coordinator(client, h_admin1, app)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        uid = _me(client, h_admin1)["id"]
        db.add(ProjectStrategy(
            firm_id=g.firm_id, project_id=g.project_id, goal_id=g.id, user_id=uid, version=1, status="ok",
            provider="test", base_url="https://api.example.invalid/v1", model="orbit-demo",
            result={"summary": "仅覆盖其他目标", "goals": [{"goal_id": g.id + 100, "ideas": [{"title": "别的目标", "change": "x"}]}]},
            prompt="{}", response="{}", latency_ms=1,
        ))
        db.commit()
        blockers = sim.dispatch_blockers(db, g, app.state.settings)
        assert any("v1" in b and "没有本目标的条目" in b for b in blockers), blockers


def test_dispatch_blockers_hint_when_goal_entry_has_no_ideas(client, h_admin1, app):
    goal = _goal(client, h_admin1, "本目标无候选提示项目")
    _researching(app, goal["id"])
    _enable_coordinator(client, h_admin1, app)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        uid = _me(client, h_admin1)["id"]
        db.add(ProjectStrategy(
            firm_id=g.firm_id, project_id=g.project_id, goal_id=g.id, user_id=uid, version=1, status="ok",
            provider="test", base_url="https://api.example.invalid/v1", model="orbit-demo",
            result={"summary": "本目标无候选", "goals": [{"goal_id": g.id, "ideas": []}]},
            prompt="{}", response="{}", latency_ms=1,
        ))
        db.commit()
        blockers = sim.dispatch_blockers(db, g, app.state.settings)
        assert any("没有可用候选思路" in b for b in blockers), blockers


# ---------- 显式派发：协调者必须现场给出方向（不以战略/计划为前提） ----------
def _fake_dispatch_calls(monkeypatch, replies):
    """monkeypatch agent._call_json：按顺序返回 replies，并记录每次发出的提示词。"""
    from app.services import agent as agent_svc

    calls: list[str] = []

    def fake(client, build_messages, context_tokens, *, temperature, max_tokens):
        messages = build_messages(max(384, 1200))
        calls.append("\n".join(str(m.get("content") or "") for m in messages))
        data = replies[min(len(calls) - 1, len(replies) - 1)]
        return data, {"content": json.dumps(data, ensure_ascii=False)}, messages

    monkeypatch.setattr(agent_svc, "_call_json", fake)
    return calls


def test_coordinator_dispatch_force_prompt_and_retry_after_wait(client, h_admin1, app, monkeypatch):
    from app.services import agent as agent_svc

    goal = _goal(client, h_admin1, "强制派发项目")
    configure_agent(client, h_admin1)
    app.state.settings.llm_agents_enabled = True
    try:
        calls = _fake_dispatch_calls(monkeypatch, [
            {"action": "wait", "reason": "还没有研究战略"},
            {
                "title": "学习率衰减", "direction": "学习率衰减", "change": "加入余弦退火",
                "hypothesis": "收敛更稳", "risk": "变慢",
            },
        ])
        with app.state.session_factory() as db:
            g = db.get(Goal, goal["id"])
            idea, run = agent_svc.coordinator_dispatch(
                db, g, serial=1, slot=1, device="CPU", warm_flag=False,
                settings=app.state.settings, force_dispatch=True,
            )
        assert len(calls) == 2
        assert "不允许返回" in calls[0] and "必须返回一个具体、可执行的下一步方案" in calls[0]
        assert "即使研究战略或本目标计划为空" in calls[0]
        assert "你上一轮返回了暂缓" in calls[1] and "还没有研究战略" in calls[1]
        assert idea is not None and idea["title"] == "学习率衰减" and idea["change"] == "加入余弦退火"
        assert run is not None and run.status == "ok" and run.error == ""
        assert run.result["idea"]["title"] == "学习率衰减"
    finally:
        app.state.settings.llm_agents_enabled = False


def test_coordinator_dispatch_force_records_error_when_waits_twice(client, h_admin1, app, monkeypatch):
    from app.services import agent as agent_svc

    goal = _goal(client, h_admin1, "两次暂缓项目")
    configure_agent(client, h_admin1)
    app.state.settings.llm_agents_enabled = True
    try:
        calls = _fake_dispatch_calls(monkeypatch, [
            {"action": "wait", "reason": "缺战略"},
            {"action": "wait", "reason": "仍然缺战略"},
        ])
        with app.state.session_factory() as db:
            g = db.get(Goal, goal["id"])
            idea, run = agent_svc.coordinator_dispatch(
                db, g, serial=1, slot=1, device="CPU", warm_flag=False,
                settings=app.state.settings, force_dispatch=True,
            )
        assert len(calls) == 2
        assert idea is None
        assert run is not None and run.status == "error"
        assert "显式派发" in run.error and "仍然缺战略" in run.error
        assert "idea" not in (run.result or {})
    finally:
        app.state.settings.llm_agents_enabled = False


def test_coordinator_dispatch_without_force_respects_wait(client, h_admin1, app, monkeypatch):
    from app.services import agent as agent_svc

    goal = _goal(client, h_admin1, "后台暂缓项目")
    configure_agent(client, h_admin1)
    app.state.settings.llm_agents_enabled = True
    try:
        calls = _fake_dispatch_calls(monkeypatch, [{"action": "wait", "reason": "先观察 #1"}])
        with app.state.session_factory() as db:
            g = db.get(Goal, goal["id"])
            idea, run = agent_svc.coordinator_dispatch(
                db, g, serial=1, slot=1, device="CPU", warm_flag=False,
                settings=app.state.settings,
            )
        assert len(calls) == 1
        assert "研究战略为空不是暂缓理由" in calls[0]
        assert "不允许返回" not in calls[0]
        assert idea == {"action": "wait", "reason": "先观察 #1"}
        assert run is not None and run.status == "ok"
    finally:
        app.state.settings.llm_agents_enabled = False


def test_fill_goal_forces_dispatch_only_for_explicit(client, h_admin1, app, monkeypatch):
    from app.services import agent as agent_svc

    # 目标先建好，再配置 Agent 并打开角色开关：创建项目会走模型，避免误发真实请求
    explicit = _goal(client, h_admin1, "显式派发参数项目")
    _researching(app, explicit["id"])
    background = _goal(client, h_admin1, "后台派发参数项目")
    _researching(app, background["id"])
    configure_agent(client, h_admin1)
    app.state.settings.llm_agents_enabled = True
    seen: list[bool] = []

    def fake_dispatch(db, g, **kwargs):
        seen.append(kwargs.get("force_dispatch"))
        return {"title": "在线方向", "change": "把批量大小翻倍"}, None

    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *args, **kwargs: True)
    monkeypatch.setattr(agent_svc, "coordinator_dispatch", fake_dispatch)
    try:
        with app.state.session_factory() as db:
            g = db.get(Goal, explicit["id"])
            assert sim.fill_goal(db, g, settings=app.state.settings, respect_hold=False, ignore_wait=True) == 1
            db.commit()
        assert seen == [True]

        with app.state.session_factory() as db:
            g = db.get(Goal, background["id"])
            assert sim.fill_goal(db, g, settings=app.state.settings) == 1
            db.commit()
        assert seen == [True, False]
    finally:
        app.state.settings.llm_agents_enabled = False


def test_start_tool_dispatches_without_plan_or_strategy(client, h_admin1, app, monkeypatch):
    from app.services import agent as agent_svc
    from app.services import research_director

    goal = _goal(client, h_admin1, "无计划派发项目")
    _researching(app, goal["id"])
    configure_agent(client, h_admin1)
    app.state.settings.llm_agents_enabled = True
    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *args, **kwargs: True)
    calls: list[dict] = []

    def fake_dispatch(db, g, **kwargs):
        calls.append(kwargs)
        return {"title": "在线方向", "change": "把批量大小翻倍"}, None

    monkeypatch.setattr(agent_svc, "coordinator_dispatch", fake_dispatch)
    try:
        with app.state.session_factory() as db:
            user = db.get(User, _me(client, h_admin1)["id"])
            g = db.get(Goal, goal["id"])
            assert agent_svc.latest_ok_plan(db, g.id) is None
            assert research_director.strategy_for_goal(db, g.id) is None
            ok, msg, body = execute(
                db, user, goal["id"], "start_experiment",
                {"reason": "立即开始", "direction": {"title": "无计划方向", "change": "把批量大小翻倍"}},
                settings=app.state.settings,
            )
        assert ok and "已开始准备实验" in msg, msg
        assert calls == []
        assert json.loads(body)["added"] == 1
    finally:
        app.state.settings.llm_agents_enabled = False
    assert dispatch_jobs.wait_for_idle(15)


def test_start_tool_surfaces_dispatch_model_error(client, h_admin1, app, monkeypatch):
    from app.models import AgentRun
    from app.services import agent as agent_svc

    goal = _goal(client, h_admin1, "派发真实错误项目")
    _researching(app, goal["id"])
    configure_agent(client, h_admin1)
    app.state.settings.llm_agents_enabled = True

    def fake_dispatch(db, g, **kwargs):
        run = AgentRun(
            firm_id=g.firm_id, goal_id=g.id, user_id=1, kind="dispatch", status="error",
            provider="test", model="orbit-demo",
            error="显式派发时协调者仍未给出可执行方向（模型建议暂缓：先等 #1）",
            result={"serial": 1},
        )
        return None, run

    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *args, **kwargs: True)
    monkeypatch.setattr(agent_svc, "coordinator_dispatch", fake_dispatch)
    try:
        with app.state.session_factory() as db:
            g = db.get(Goal, goal["id"])
            # 显式派发不再生成方向；协调者模型失败的真实原因只在 fill_goal 显式路径上返回
            with pytest.raises(HTTPException) as excinfo:
                sim.fill_goal(
                    db, g, settings=app.state.settings, respect_hold=False, ignore_wait=True,
                    raise_on_agent_error=True,
                )
            db.rollback()
    finally:
        app.state.settings.llm_agents_enabled = False
        sim._DISPATCH_BACKOFF.pop(goal["id"], None)
    detail = str(excinfo.value.detail)
    assert "Agent 调用失败" in detail and "显式派发时协调者仍未给出可执行方向" in detail
    assert "没有战略" not in detail and "研究战略" not in detail


def _clear_dispatch_state(gid):
    sim._DISPATCH_BACKOFF.pop(gid, None)
    sim._DISPATCH_FAILURE.pop(gid, None)


def test_dispatch_blockers_include_last_failure_detail(client, h_admin1, app):
    goal = _goal(client, h_admin1, "派发失败详情项目")
    _researching(app, goal["id"])
    try:
        with app.state.session_factory() as db:
            g = db.get(Goal, goal["id"])
            sim._DISPATCH_BACKOFF[g.id] = time.monotonic() + 4.0
            sim._record_dispatch_failure(g.id, serial=16, model="orbit-demo", error="请求超时（20s）")
            blockers = sim.dispatch_blockers(db, g, None)
            text = "；".join(blockers)
            assert "协调者派发失败退避中" in text and "秒后重试" in text
            assert "#16" in text and "orbit-demo" in text and "请求超时（20s）" in text
            assert "退避结束后下一轮调度会自动重试" in text
    finally:
        _clear_dispatch_state(goal["id"])


def test_dispatch_blockers_backoff_without_failure_keeps_original_text(client, h_admin1, app):
    goal = _goal(client, h_admin1, "派发失败无详情项目")
    _researching(app, goal["id"])
    try:
        with app.state.session_factory() as db:
            g = db.get(Goal, goal["id"])
            sim._DISPATCH_BACKOFF[g.id] = time.monotonic() + 4.0
            sim._DISPATCH_FAILURE.pop(g.id, None)
            blockers = sim.dispatch_blockers(db, g, None)
            text = "；".join(blockers)
            assert "协调者派发失败退避中" in text and "秒后重试" in text
            assert "上次派发失败" not in text and "退避结束后" not in text
            assert "（）" not in text
    finally:
        _clear_dispatch_state(goal["id"])


def test_background_in_backoff_reports_last_failure_without_model_call(client, h_admin1, app, monkeypatch):
    from app.services import agent as agent_svc

    goal = _goal(client, h_admin1, "退避期内派发项目")
    _researching(app, goal["id"])
    configure_agent(client, h_admin1)
    app.state.settings.llm_agents_enabled = True
    calls: list[int] = []

    def fail_if_called(db, g, **kwargs):
        calls.append(g.id)
        raise AssertionError("后台自动派发在退避期内不应再次调用协调者模型")

    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *args, **kwargs: True)
    monkeypatch.setattr(agent_svc, "coordinator_dispatch", fail_if_called)
    try:
        with app.state.session_factory() as db:
            g = db.get(Goal, goal["id"])
            sim._DISPATCH_BACKOFF[goal["id"]] = time.monotonic() + 4.0
            sim._record_dispatch_failure(
                goal["id"], serial=16, model="orbit-demo", error="上游网关超时（20s）"
            )
            assert sim.fill_goal(db, g, settings=app.state.settings) == 0
            blockers = sim.dispatch_blockers(db, g, app.state.settings)
            state = sim.dispatch_backoff_state(goal["id"])
        assert any(
            "#16" in b and "orbit-demo" in b and "上游网关超时（20s）" in b and "退避结束后下一轮调度会自动重试" in b
            for b in blockers
        ), blockers
        # 退避原因补上可操作提示；显式派发会立即重试，见 tests/test_dispatch_fast.py
        assert any("显式 start_experiment 可立即重试" in b for b in blockers), blockers
        assert state["last_failure"] == {
            "serial": 16, "model": "orbit-demo", "error": "上游网关超时（20s）"
        }
        assert isinstance(state["retry_in_seconds"], int) and 1 <= state["retry_in_seconds"] <= 5
        assert calls == []
    finally:
        app.state.settings.llm_agents_enabled = False
        _clear_dispatch_state(goal["id"])


def test_successful_dispatch_clears_last_failure(client, h_admin1, app, monkeypatch):
    from app.services import agent as agent_svc

    goal = _goal(client, h_admin1, "派发成功清理失败项目")
    _researching(app, goal["id"])
    configure_agent(client, h_admin1)
    app.state.settings.llm_agents_enabled = True
    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        agent_svc, "coordinator_dispatch",
        lambda db, g, **kwargs: (
            {"title": "在线方向", "change": "把批量大小翻倍", "hypothesis": "更快收敛", "risk": "显存不足"},
            None,
        ),
    )
    try:
        with app.state.session_factory() as db:
            g = db.get(Goal, goal["id"])
            sim._record_dispatch_failure(g.id, serial=16, model="orbit-demo", error="请求超时（20s）")
            assert sim.fill_goal(db, g, settings=app.state.settings) == 1
            db.commit()
        assert goal["id"] not in sim._DISPATCH_BACKOFF
        assert goal["id"] not in sim._DISPATCH_FAILURE
    finally:
        app.state.settings.llm_agents_enabled = False
        _clear_dispatch_state(goal["id"])
