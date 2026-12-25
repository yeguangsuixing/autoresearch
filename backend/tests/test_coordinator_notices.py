from sqlalchemy import select, update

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


def _prepare_goal(client, headers, name):
    project = create_project(client, headers, name=name)
    goal = create_goal(client, headers, project["id"], name=name, target=[99.9, None, None], slots=["GPU 0"])
    return goal["id"]


def _insert_pending_notices(client, gid, count):
    with client.app.state.session_factory() as db:
        g = db.get(Goal, gid)
        db.execute(update(Goal).where(Goal.id == gid).values(state="研究中"))
        for serial in range(1, count + 1):
            db.add(CoordinatorNotice(
                goal_id=gid, firm_id=g.firm_id,
                text=f"实验 #{serial} · 已完成 · 远端状态 正常", state="排队中",
            ))
        db.commit()


def test_messages_return_notices_and_agent_ready(client, h_admin1, monkeypatch):
    gid = _prepare_goal(client, h_admin1, "通知接口")
    with client.app.state.session_factory() as db:
        g = db.get(Goal, gid)
        db.add(CoordinatorNotice(goal_id=gid, firm_id=g.firm_id,
                                 text="实验 #1 · 已完成 · 远端状态 正常", state="排队中"))
        db.add(CoordinatorNotice(goal_id=gid, firm_id=g.firm_id,
                                 text="实验 #2 · 运行中 · 远端状态 运行中", state="处理中"))
        db.commit()
    url = f"/api/v1/goals/{gid}/coordinator/messages"
    data = client.get(url, headers=h_admin1).json()
    assert [n["state"] for n in data["notices"]] == ["排队中", "处理中"]
    assert all(n["id"] and n["text"] and n["created_at"] for n in data["notices"])
    assert data["notice_pending"] == 1
    assert data["notice_processing"] == 1
    assert data["agent_ready"] is False
    for key in ("messages", "system_prompt", "available_tools"):
        assert key in data
    monkeypatch.setattr(agent, "sim_agent_ready", lambda *a: True)
    assert client.get(url, headers=h_admin1).json()["agent_ready"] is True


def test_deliver_merges_backlog_over_limit(client, h_admin1, monkeypatch):
    gid = _prepare_goal(client, h_admin1, "合并积压")
    _insert_pending_notices(client, gid, 20)
    state = client.app.state
    jobs = []
    captured = {}

    def fake_initial_params(goal_id, text, *args, **kwargs):
        captured["goal_id"], captured["text"] = goal_id, text
        return {"text": text, "tokens": []}

    def fake_submit(key, fn, ctx, init):
        jobs.append((key, ctx, init()))
        return None, "created"

    monkeypatch.setattr(agent, "sim_agent_ready", lambda *a: True)
    monkeypatch.setattr(chat_runtime, "coordinator_initial_params", fake_initial_params)
    monkeypatch.setattr(chat_runtime.hub, "submit_or_enqueue", fake_submit)
    notices.deliver(state)

    assert len(jobs) == 1
    key, ctx, params = jobs[0]
    assert key[0] == "coordinator" and key[1] == gid and len(key) == 3
    with state.session_factory() as db:
        rows = db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid)
                          .order_by(CoordinatorNotice.id)).all()
        assert [r.state for r in rows[:8]] == ["已合并"] * 8
        assert [r.state for r in rows[8:]] == ["处理中"] * 12
        assert ctx["notice_ids"] == [r.id for r in rows[8:]]
    text = params["text"]
    assert text.startswith("此前有 8 条较早实验事件已合并（实验 #1–#8 等），不再逐条重放\n")
    assert text.count("· 已完成") == 12
    assert "实验 #9 ·" in text and "实验 #20 ·" in text
    assert captured["goal_id"] == gid

    notices.deliver(state)
    assert len(jobs) == 1
    with state.session_factory() as db:
        rows = db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid)
                          .order_by(CoordinatorNotice.id)).all()
        assert [r.state for r in rows[:8]] == ["已合并"] * 8
        assert [r.state for r in rows[8:]] == ["处理中"] * 12


def test_deliver_small_batch_without_merge(client, h_admin1, monkeypatch):
    gid = _prepare_goal(client, h_admin1, "小批量")
    _insert_pending_notices(client, gid, 5)
    state = client.app.state
    jobs = []
    monkeypatch.setattr(agent, "sim_agent_ready", lambda *a: True)
    monkeypatch.setattr(chat_runtime, "coordinator_initial_params",
                        lambda goal_id, text, *a, **k: {"text": text, "tokens": []})
    monkeypatch.setattr(chat_runtime.hub, "submit_or_enqueue",
                        lambda key, fn, ctx, init: (jobs.append((key, ctx, init())), "created"))
    notices.deliver(state)

    assert len(jobs) == 1
    _, ctx, params = jobs[0]
    assert len(ctx["notice_ids"]) == 5
    assert "已合并" not in params["text"]
    assert params["text"].count("· 已完成") == 5
    with state.session_factory() as db:
        rows = db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid)).all()
        assert [r.state for r in rows] == ["处理中"] * 5
