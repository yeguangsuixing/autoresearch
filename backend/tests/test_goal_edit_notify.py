# -*- coding: utf-8 -*-
"""修改目标（名称/指标值/目标条件）后通知协调者：研究中排队触发回合，其它状态仅记录；无变更不通知。"""

from sqlalchemy import select, update

from app.models import CoordinatorNotice, Goal
from app.services import agent, chat_runtime, notices
from tests.conftest import create_goal, create_project


def _set_state(app, goal_id, state):
    # 直接走 SQL 更新状态，避免触发 notices.collect 的通用「目标状态…」通知干扰断言
    with app.state.session_factory() as db:
        db.execute(update(Goal).where(Goal.id == goal_id).values(state=state))
        db.commit()


def _notices(app, goal_id):
    with app.state.session_factory() as db:
        return db.scalars(
            select(CoordinatorNotice)
            .where(CoordinatorNotice.goal_id == goal_id)
            .order_by(CoordinatorNotice.id)
        ).all()


def test_edit_goal_notifies_coordinator_when_researching(client, h_admin1, app):
    p = create_project(client, h_admin1, name="调整通知项目")
    g = create_goal(client, h_admin1, p["id"], name="调整通知目标", target=[90, None, None], concurrency=1)
    _set_state(app, g["id"], "研究中")

    r = client.patch(f"/api/v1/goals/{g['id']}", headers=h_admin1,
                     json={"name": "调整通知目标 v2", "target": [95, 20, None]})
    assert r.status_code == 200, r.text
    rows = _notices(app, g["id"])
    assert len(rows) == 1
    n = rows[0]
    assert n.state == "排队中"
    assert "修改了目标" in n.text and "名称" in n.text and "指标值" in n.text
    assert "调整通知目标 v2" in n.text
    assert "95" in n.text and "20" in n.text

    # 没有实际变化的 PATCH 不重复通知
    r = client.patch(f"/api/v1/goals/{g['id']}", headers=h_admin1,
                     json={"name": "调整通知目标 v2", "target": [95, 20, None]})
    assert r.status_code == 200, r.text
    assert len(_notices(app, g["id"])) == 1


def test_edit_goal_notice_not_queued_outside_researching(client, h_admin1, app):
    p = create_project(client, h_admin1, name="待开始通知项目")
    g = create_goal(client, h_admin1, p["id"], name="待开始目标", target=[90, None, None], concurrency=1)
    r = client.patch(f"/api/v1/goals/{g['id']}", headers=h_admin1, json={"target": [92, None, None]})
    assert r.status_code == 200, r.text
    rows = _notices(app, g["id"])
    assert len(rows) == 1 and rows[0].state == "仅记录"
    assert "指标值" in rows[0].text and "92" in rows[0].text


def test_edit_goal_notice_triggers_coordinator_turn(client, h_admin1, app, monkeypatch):
    p = create_project(client, h_admin1, name="通知触发项目")
    g = create_goal(client, h_admin1, p["id"], name="通知触发目标", target=[90, None, None], concurrency=1)
    _set_state(app, g["id"], "研究中")
    r = client.patch(f"/api/v1/goals/{g['id']}", headers=h_admin1, json={"target": [93, None, None]})
    assert r.status_code == 200, r.text

    jobs = []
    monkeypatch.setattr(agent, "sim_agent_ready", lambda *a: True)
    monkeypatch.setattr(chat_runtime.hub, "is_active", lambda key: False)
    monkeypatch.setattr(
        chat_runtime.hub, "submit_or_enqueue",
        lambda key, fn, ctx, init: (jobs.append((key, ctx)), "created"),
    )
    notices.deliver(app.state)
    assert len(jobs) == 1
    key, ctx = jobs[0]
    assert key[1] == g["id"]
    assert ctx["goal_id"] == g["id"]
    assert ctx["notice_ids"]
    with app.state.session_factory() as db:
        row = db.get(CoordinatorNotice, ctx["notice_ids"][0])
        assert row is not None and row.state == "处理中"
        assert "93" in row.text
