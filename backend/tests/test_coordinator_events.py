from tests.conftest import configure_agent, create_goal, create_project
from tests.test_goals_sim import _detail, _start, _wait_state


def test_dispatch_events(client, h_admin1, monkeypatch):
    from app.services import agent

    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="事件测试")
    goal = create_goal(client, h_admin1, project["id"], name="事件", target=[99.9, None, None], slots=["GPU 0", "GPU 0"])
    gid = goal["id"]
    guides = []
    monkeypatch.setattr(agent, "sim_agent_ready", lambda *args: True)

    def capture(db, goal, **kwargs):
        guides.append(goal.guide)
        return {"kind": 1, "title": "test"}, None

    monkeypatch.setattr(agent, "coordinator_dispatch", capture)
    body = _start(client, h_admin1, gid).json()
    events = body["coordinator_events"]
    assert "#1 派发" in guides[1]
    assert "协调者事件" not in body["guide"]
    assert events == _detail(client, h_admin1, gid)["coordinator_events"]
    assert len({e["id"] for e in events}) == len(events)
    assert all(e["created_at"] for e in events)
    client.post(f"/api/v1/goals/{gid}/terminate", headers=h_admin1)
    final = _wait_state(client, h_admin1, gid, "已终止")["coordinator_events"]
    assert sum("中止" in e["text"] for e in final) == 2
    assert sum("释放" in e["text"] for e in final) == 2


def test_wait_skips_backfill_until_state_changes(client, h_admin1, monkeypatch):
    from app.services import agent

    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="等待测试")
    gid = create_goal(client, h_admin1, p["id"], name="等待", target=[99.9, None, None], slots=["GPU 0", "GPU 1"])["id"]
    calls = []
    monkeypatch.setattr(agent, "sim_agent_ready", lambda *args: True)

    def decide(db, goal, **kwargs):
        calls.append(goal.guide)
        if len(calls) == 2:
            return {"action": "wait", "reason": "先观察首个实验"}, None
        return {"kind": 1, "title": "test"}, None

    monkeypatch.setattr(agent, "coordinator_dispatch", decide)
    body = _start(client, h_admin1, gid).json()
    assert len(body["live"]) == 1
    assert "目标状态：研究中" in calls[0]
    assert any("先观察首个实验" in line for line in body["log"])
    client.post("/api/v1/sim/tick", headers=h_admin1)
    assert len(calls) == 2
