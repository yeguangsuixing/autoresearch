"""协调者总结窗口与实验派发控制：hold、冻结槽位、立即派发。"""
import json
from datetime import timedelta

from app.db.base import utcnow
from app.models import Goal, ProjectStrategy, User
from app.services import notices, sim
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

        for text in ("", "不要冻结槽位 2", "冻结槽位 1", "为什么冻结槽位 2？"):
            assert not freeze(text)[0]
        ok, msg, _ = freeze("把槽位 2 冻结一下，先别派发")
        assert ok and "已冻结" in msg
        db.refresh(goal)
        assert goal.held == [2]
        ok, msg, _ = freeze("冻结槽位 2")
        assert not ok and "已经冻结" in msg


def test_start_experiment_tool_bypasses_hold(client, h_admin1, app):
    g = _goal(client, h_admin1, "立即派发项目")
    _researching(app, g["id"])
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.dispatch_hold_until = utcnow() + timedelta(seconds=120)
        db.commit()
        user = db.get(User, _me(client, h_admin1)["id"])
        ok, msg, body = execute(db, user, g["id"], "start_experiment", {"reason": "总结完成"}, settings=app.state.settings)
        assert ok and "已派发" in msg
        assert json.loads(body)["added"] == 1
        db.refresh(goal)
        assert goal.serial == 1


def test_start_tool_reports_specific_blockers(client, h_admin1, app):
    goal = _goal(client, h_admin1, "派发阻塞项目", n=2)
    _researching(app, goal["id"])
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        g.held = [1, 2]
        db.commit()
        user = db.get(User, _me(client, h_admin1)["id"])
        ok, msg, body = execute(
            db, user, goal["id"], "start_experiment", {"reason": "补派"}, settings=app.state.settings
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
        monkeypatch.setattr(
            agent_svc, "coordinator_dispatch",
            lambda db, goal, **kwargs: ({"action": "wait", "reason": "先观察"}, None),
        )
        ok, msg, body = execute(
            db, user, goal["id"], "start_experiment", {"reason": "补派"}, settings=app.state.settings
        )
        assert ok and "已派发" in msg, msg
        db.refresh(g)
        assert g.serial == 1
        assert json.loads(body)["added"] == 1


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
            firm_id=g.firm_id, project_id=g.project_id, user_id=uid, version=1, status="ok",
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
            firm_id=g.firm_id, project_id=g.project_id, user_id=uid, version=1, status="ok",
            provider="test", base_url="https://api.example.invalid/v1", model="orbit-demo",
            result={"summary": "本目标无候选", "goals": [{"goal_id": g.id, "ideas": []}]},
            prompt="{}", response="{}", latency_ms=1,
        ))
        db.commit()
        blockers = sim.dispatch_blockers(db, g, app.state.settings)
        assert any("没有可用候选思路" in b for b in blockers), blockers
