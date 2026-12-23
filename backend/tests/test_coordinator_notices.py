from sqlalchemy import select

from app.models import CoordinatorNotice, Goal, User
from app.services import agent, chat_runtime, coordinator_tools, notices
from tests.conftest import create_goal, create_project


def test_busy_cross_goal(client, h_admin1, monkeypatch):
    p = create_project(client, h_admin1, name="shared")
    ids = [create_goal(client, h_admin1, p["id"], name=n, target=[99.9, None, None], slots=["GPU 0"])["id"] for n in ("a","b")]
    state = client.app.state
    with state.session_factory() as db:
        for gid in ids:
            db.get(Goal, gid).state = "研究中"
        db.commit()
        owner = db.get(User, db.get(Goal, ids[0]).project.owner_id)
        import json
        ok, msg, data = coordinator_tools.execute(db, owner, ids[0], "read_project_config", {})
        assert ok, msg
        record = json.loads(data)
        record["profile"][0] = "renamed"
        ok, msg, _ = coordinator_tools.execute(db, owner, ids[0], "update_project_config",
            {"operation":"profile", "version":record["version"], "payload":json.dumps(record["profile"])})
        assert ok, msg
        rows = db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.text.contains("修改项目"))).all()
        assert {r.goal_id for r in rows} == {ids[1]}
    jobs = []
    monkeypatch.setattr(agent, "sim_agent_ready", lambda *a: True)
    monkeypatch.setattr(chat_runtime.hub, "is_active", lambda key: True)
    monkeypatch.setattr(chat_runtime.hub, "submit_or_enqueue", lambda key,fn,ctx,init: (jobs.append((key,ctx)), "created"))
    notices.deliver(state)
    assert not jobs
    monkeypatch.setattr(chat_runtime.hub, "is_active", lambda key: False)
    notices.deliver(state)
    notices.deliver(state)
    assert len([j for j in jobs if j[0][1] == ids[1]]) == 1


def test_project_notice_scope_and_rollback(client, h_admin1):
    factory = client.app.state.session_factory
    ids = []
    for index in range(3):
        project = create_project(client, h_admin1, name=f"scope-{index}")
        ids.append(create_goal(client, h_admin1, project["id"], name="scope",
                               target=[99.9, None, None], slots=["GPU 0"])["id"])
    with factory() as db:
        active, other, paused = [db.get(Goal, gid) for gid in ids]
        active.state = other.state = "研究中"
        paused.project_id = active.project_id
        paused.state = "已暂停"
        db.commit()
        query = select(CoordinatorNotice.goal_id).where(
            CoordinatorNotice.text.contains("修改项目"), CoordinatorNotice.goal_id.in_(ids))
        active.project.name = "rollback"
        db.flush()
        assert db.scalars(query).all() == [active.id]
        db.rollback()
        assert not db.scalars(query).all()
        active.project.name = "committed"
        db.commit()
        assert db.scalars(query).all() == [active.id]


def test_failed_turn_is_not_reported_as_success(monkeypatch):
    states = []
    monkeypatch.setattr(notices, "mark", lambda ctx, status: states.append(status))
    monkeypatch.setattr(chat_runtime, "coordinator_turn", lambda *args: iter([{"type": "error"}]))
    list(notices.notice_turn(None, {}, {}))
    assert states == ["未完成"]
