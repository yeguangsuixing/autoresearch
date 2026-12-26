"""实验生命周期：服务重启对账、未启动收口与重派。"""
from datetime import timedelta

from sqlalchemy import select

from app.db.base import utcnow
from app.models import Experiment, ExperimentAgentEvent, ExperimentAgentSession, Goal
from app.services import experiment_trace, sim
from tests.conftest import create_goal, create_project


def _goal(client, headers, name, *, concurrency=1):
    project = create_project(client, headers, name=name)
    goal = create_goal(client, headers, project["id"], name=name + "目标", target=[99.9, None, None], concurrency=concurrency)
    return project, goal


def _set_goal_state(app, goal_id, state, *, serial=None):
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        goal.state = state
        if serial is not None:
            goal.serial = serial
        db.commit()


def _add_exp(app, goal_id, *, serial=1, **fields):
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=serial, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="", **fields,
        )
        db.add(exp)
        db.commit()
        return exp.id


def _add_running_session(app, goal_id, exp_id):
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        db.add(ExperimentAgentSession(
            firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp_id,
            status="running", model="mock", context={}, summary="", error="",
        ))
        db.commit()


def test_startup_keeps_sim_and_closes_agent_session(client, h_admin1, app):
    _, goal = _goal(client, h_admin1, "模拟重启项目")
    _set_goal_state(app, goal["id"], "研究中")
    exp_id = _add_exp(
        app, goal["id"], state="running", t=0, length=10, launch_state="preparing",
    )
    _add_running_session(app, goal["id"], exp_id)

    with app.state.session_factory() as db:
        stats = sim.reconcile_experiments_on_startup(db, settings=app.state.settings)
        assert stats == {"sim_continue": 1, "unstarted": 0, "untracked": 0}
        exp = db.get(Experiment, exp_id)
        assert exp.state == "running" and exp.launch_state == "sim"
        assert "服务重启" in (exp.workspace_note or "")
        assert "模拟" in (exp.workspace_note or "")

        assert experiment_trace.reconcile_interrupted_sessions(db) == 1
        row = db.scalar(select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp_id))
        assert row.status == "done" and "模拟" in row.summary and row.finished_at is not None


def test_startup_marks_unsubmitted_real_experiment_unstarted(client, h_admin1, app):
    _, goal = _goal(client, h_admin1, "真训重启项目")
    _set_goal_state(app, goal["id"], "研究中")
    exp_id = _add_exp(app, goal["id"], state="running", t=0, length=100, env_id=1, launch_state="preparing")

    with app.state.session_factory() as db:
        stats = sim.reconcile_experiments_on_startup(db, settings=app.state.settings)
        assert stats["unstarted"] == 1
        exp = db.get(Experiment, exp_id)
        assert exp.state == "interrupted" and exp.result == "中断"
        assert "未启动" in (exp.note or "")
        assert exp.metrics is None and exp.test_metrics is None and exp.finished_at is not None


def test_startup_keeps_real_preparing_experiment_with_resumable_agent_session(client, h_admin1, app):
    """执行者 Agent 仍在准备且会话可续跑时，启动对账不提前把实验标成未启动。"""
    _, goal = _goal(client, h_admin1, "真训续跑项目")
    _set_goal_state(app, goal["id"], "研究中")
    exp_id = _add_exp(app, goal["id"], state="running", t=0, length=100, env_id=1, launch_state="preparing")
    _add_running_session(app, goal["id"], exp_id)

    with app.state.session_factory() as db:
        stats = sim.reconcile_experiments_on_startup(db, settings=app.state.settings)
        assert stats["unstarted"] == 0
        exp = db.get(Experiment, exp_id)
        assert exp.state == "running" and exp.launch_state == "preparing"
        assert experiment_trace.reconcile_interrupted_sessions(db) == 0
        row = db.scalar(select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp_id))
        assert row.status == "running"

    dispatched: list[int] = []
    stats = experiment_trace.resume_interrupted_sessions(
        app.state.session_factory, settings=app.state.settings, dispatch=dispatched.append,
    )
    assert stats["resumed"] == 1 and dispatched == [exp_id]
    with app.state.session_factory() as db2:
        row = db2.scalar(select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp_id))
        assert row.status == "resuming"


def test_startup_keeps_remote_live_experiment(client, h_admin1, app):
    _, goal = _goal(client, h_admin1, "远端在跑项目")
    _set_goal_state(app, goal["id"], "研究中")
    exp_id = _add_exp(
        app, goal["id"], state="running", t=0, length=100, env_id=1,
        launch_state="submitted", remote_status="running", remote_exit=None,
    )
    _add_running_session(app, goal["id"], exp_id)

    with app.state.session_factory() as db:
        stats = sim.reconcile_experiments_on_startup(db, settings=app.state.settings)
        assert stats == {"sim_continue": 0, "unstarted": 0, "untracked": 0}
        assert db.get(Experiment, exp_id).state == "running"

        assert experiment_trace.reconcile_interrupted_sessions(db) == 1
        row = db.scalar(select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp_id))
        assert row.status == "done" and "远端训练" in row.summary


def test_startup_interrupts_experiments_of_untracked_goal(client, h_admin1, app):
    _, goal = _goal(client, h_admin1, "已终止项目")
    _set_goal_state(app, goal["id"], "已终止")
    exp_id = _add_exp(app, goal["id"], state="running", t=0, length=10)

    with app.state.session_factory() as db:
        stats = sim.reconcile_experiments_on_startup(db, settings=app.state.settings)
        assert stats["untracked"] == 1
        exp = db.get(Experiment, exp_id)
        assert exp.state == "interrupted" and "目标已结束或归档" in (exp.note or "")


def test_startup_handles_legacy_unsubmitted_rows_by_age(client, h_admin1, app):
    _, goal = _goal(client, h_admin1, "历史孤儿项目")
    _set_goal_state(app, goal["id"], "研究中")
    old_id = _add_exp(
        app, goal["id"], serial=1, state="running", t=0, length=100, env_id=1,
        created_at=utcnow() - timedelta(hours=1),
    )
    fresh_id = _add_exp(
        app, goal["id"], serial=2, state="running", t=0, length=100, env_id=1,
    )

    with app.state.session_factory() as db:
        stats = sim.reconcile_experiments_on_startup(db, settings=app.state.settings)
        assert stats["unstarted"] == 1
        old = db.get(Experiment, old_id)
        fresh = db.get(Experiment, fresh_id)
        assert old.state == "interrupted" and "未发现远端提交记录" in (old.note or "")
        assert fresh.state == "running"


def test_redispatch_unstarted_experiment(client, h_admin1, app):
    _, goal = _goal(client, h_admin1, "重派项目")
    _set_goal_state(app, goal["id"], "研究中", serial=1)
    exp_id = _add_exp(
        app, goal["id"], serial=1, state="interrupted", result="中断",
        note="服务重启：实验尚未提交（Agent 正在准备工作区），本次实验未启动；可在实验报告里重派",
        launch_state="preparing",
    )

    rep = client.get(f"/api/v1/experiments/{exp_id}/report", headers=h_admin1)
    assert rep.status_code == 200, rep.text
    assert rep.json()["header"]["unstarted"] is True

    r = client.post(f"/api/v1/experiments/{exp_id}/redispatch", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["added"] == 1
    with app.state.session_factory() as db:
        exps = db.scalars(select(Experiment).where(Experiment.goal_id == goal["id"]).order_by(Experiment.serial)).all()
        assert [e.serial for e in exps] == [1, 2]
        assert exps[0].state == "interrupted"
        assert exps[1].state == "running" and exps[1].launch_state == "sim"


def test_redispatch_rejects_when_goal_not_researching(client, h_admin1, app):
    _, goal = _goal(client, h_admin1, "重派暂停项目")
    _set_goal_state(app, goal["id"], "已暂停", serial=1)
    exp_id = _add_exp(
        app, goal["id"], serial=1, state="interrupted", result="中断",
        note="服务重启：实验尚未提交，本次实验未启动", launch_state="preparing",
    )
    r = client.post(f"/api/v1/experiments/{exp_id}/redispatch", headers=h_admin1)
    assert r.status_code == 409
    assert "研究中" in r.json()["detail"]


def test_redispatch_rejects_non_unstarted_experiment(client, h_admin1, app):
    _, goal = _goal(client, h_admin1, "重派普通中断项目")
    _set_goal_state(app, goal["id"], "研究中", serial=1)
    exp_id = _add_exp(
        app, goal["id"], serial=1, state="interrupted", result="中断",
        note="用户终止，结果不完整，不计入最佳",
    )
    r = client.post(f"/api/v1/experiments/{exp_id}/redispatch", headers=h_admin1)
    assert r.status_code == 409
    assert "未启动" in r.json()["detail"]


def test_redispatch_rejects_other_firm(client, h_admin1, h_admin2, app):
    _, goal = _goal(client, h_admin1, "重派越权项目")
    _set_goal_state(app, goal["id"], "研究中", serial=1)
    exp_id = _add_exp(
        app, goal["id"], serial=1, state="interrupted", result="中断",
        note="服务重启：本次实验未启动", launch_state="preparing",
    )
    r = client.post(f"/api/v1/experiments/{exp_id}/redispatch", headers=h_admin2)
    assert r.status_code in (403, 404)


def test_redispatch_reports_specific_blockers(client, h_admin1, app):
    _, goal = _goal(client, h_admin1, "重派阻塞项目")
    _set_goal_state(app, goal["id"], "研究中", serial=1)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        g.held = [1]
        db.commit()
    exp_id = _add_exp(
        app, goal["id"], serial=1, state="interrupted", result="中断",
        note="服务重启：实验尚未提交，本次实验未启动", launch_state="preparing",
    )
    r = client.post(f"/api/v1/experiments/{exp_id}/redispatch", headers=h_admin1)
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail.startswith("未派发：")
    assert "没有可用槽位" in detail and "冻结" in detail
