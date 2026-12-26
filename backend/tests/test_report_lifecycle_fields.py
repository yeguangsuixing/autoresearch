# -*- coding: utf-8 -*-
"""实验报告 DTO 暴露 launch_state / workspace，供报告页生命周期进度图定位阶段。"""

from __future__ import annotations

from app.models import Experiment, Goal
from tests.conftest import create_goal, create_project


def _add_exp(app, goal_id, **fields):
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=fields.pop("serial", 1), kind=0, slot=1,
            device="CPU", dataset={}, tests=[], prompt_snapshot="", **fields,
        )
        db.add(exp)
        db.commit()
        return exp.id


def test_report_exposes_launch_state_for_preparing_and_completed(client, h_admin1, app):
    p = create_project(client, h_admin1, name="生命周期报告项目")
    g = create_goal(client, h_admin1, p["id"], name="生命周期报告目标", target=[99.9, None, None], concurrency=1)

    preparing_id = _add_exp(
        app, g["id"], serial=1, state="running", t=0, length=100,
        launch_state="preparing", workspace="/ws/exp-1",
    )
    rep = client.get(f"/api/v1/experiments/{preparing_id}/report", headers=h_admin1)
    assert rep.status_code == 200, rep.text
    body = rep.json()
    assert body["experiment"]["launch_state"] == "preparing"
    assert body["experiment"]["workspace"] == "/ws/exp-1"
    assert body["header"]["live"] is True

    done_id = _add_exp(
        app, g["id"], serial=2, state="completed", result="刷新最佳", t=100, length=100,
        launch_state="sim", workspace="/ws/exp-2", metrics=[0.9, 0.5, 10.0],
    )
    rep2 = client.get(f"/api/v1/experiments/{done_id}/report", headers=h_admin1)
    assert rep2.status_code == 200, rep2.text
    body2 = rep2.json()
    assert body2["experiment"]["launch_state"] == "sim"
    assert body2["header"]["live"] is False
    assert body2["experiment"]["metrics"] == [0.9, 0.5, 10.0]
