"""派发 / 训练 / 契约失败接入用户通知（顶栏铃铛）的回归测试。

覆盖：协调者派发失败进入退避后的通知与去重、远端工作目录 / 任务提交失败 critical、
契约未通过自动暂停 contract_blocked（不重复）、真实训练失败按 serial 去重、
连续派发失败升级，以及通知写入异常不影响派发主流程。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db.base import utcnow
from app.models import AgentRun, Experiment, Goal, Project, TrainingEnv, User, UserNotification
from app.services import agent as agent_svc
from app.services import remote_exec, sim, user_notifications, workspace
from tests.conftest import configure_agent, create_goal, create_project

OWNER_EMAIL = "admin1@test.local"
GOOD_CONTRACT = {
    "ok": True, "checked_at": "2026-12-24 12:00:00", "env_id": 3, "env_name": "通知训练机",
    "test_env_id": None, "test_env_name": "", "checks": [], "error": "",
}


@pytest.fixture(autouse=True)
def _reset_failure_streak():
    """隔离模块级连续失败统计，避免测试间 goal id 复用互相污染。"""
    sim._DISPATCH_FAIL_TIMES.clear()
    yield
    sim._DISPATCH_FAIL_TIMES.clear()


def _owner_id(app) -> int:
    with app.state.session_factory() as db:
        return db.scalar(select(User.id).where(User.email == OWNER_EMAIL))


def _add_env(app) -> int:
    with app.state.session_factory() as db:
        env = TrainingEnv(
            owner_id=_owner_id(app), name="通知训练机", host="10.9.9.9", port=22, username="tester",
            auth_type="password", password_enc="x", remote_root="/data/orbit", reference_dir="/data/ref",
        )
        db.add(env)
        db.commit()
        return env.id


def _real_project(client, headers, app, *, name: str, contract_ok: bool = True):
    project = create_project(client, headers, name=name)
    env_id = _add_env(app)
    r = client.put(f"/api/v1/projects/{project['id']}/training-env", headers=headers, json={"env_id": env_id})
    assert r.status_code == 200, r.text
    if contract_ok:
        with app.state.session_factory() as db:
            p = db.get(Project, project["id"])
            p.contract = {**GOOD_CONTRACT, "env_id": env_id, "env_name": "通知训练机"}
            db.commit()
    return project, env_id


def _set_state(app, goal_id: int, state: str) -> None:
    with app.state.session_factory() as db:
        db.get(Goal, goal_id).state = state
        db.commit()


def _seed_plan(app, goal_id: int, title: str = "真实方向甲") -> None:
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        db.add(AgentRun(
            firm_id=goal.firm_id, goal_id=goal.id, user_id=goal.project.owner_id, kind="plan", status="ok",
            result={"ideas": [{"title": title, "direction": "", "kind": None, "change": "调整训练参数"}]},
        ))
        db.commit()


def _notes(app, kind: str | None = None) -> list[UserNotification]:
    with app.state.session_factory() as db:
        stmt = select(UserNotification).order_by(UserNotification.id)
        if kind:
            stmt = stmt.where(UserNotification.kind == kind)
        return list(db.scalars(stmt).all())


def _goal(client, headers, name: str) -> dict:
    project = create_project(client, headers, name=name)
    return create_goal(client, headers, project["id"], name=name + "目标", concurrency=1)


def _coordinator_error(monkeypatch, *, error: str = "协调者模型超时"):
    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        agent_svc, "coordinator_dispatch",
        lambda db, goal, **kwargs: (None, SimpleNamespace(status="error", error=error, model="test-model")),
    )


def test_dispatch_failure_backoff_notifies_and_dedupes(client, h_admin1, app, monkeypatch):
    goal = _goal(client, h_admin1, "派发通知项目")
    _set_state(app, goal["id"], "研究中")
    configure_agent(client, h_admin1)
    _coordinator_error(monkeypatch)
    app.state.settings.llm_agents_enabled = True
    try:
        with app.state.session_factory() as db:
            g = db.get(Goal, goal["id"])
            assert sim.fill_goal(db, g, settings=app.state.settings) == 0
            db.commit()
            assert g.id in sim._DISPATCH_BACKOFF

        rows = _notes(app, "dispatch_failed")
        assert len(rows) == 1
        row = rows[0]
        assert row.severity == "warning"
        assert row.title == "目标派发失败，已进入退避"
        assert "协调者模型超时" in row.body and "秒后自动重试" in row.body
        assert row.link_path == f"/goals/{goal['id']}"
        assert row.target_type == "goal" and row.target_id == goal["id"]
        assert row.dedupe_key == f"dispatch_failed:{goal['id']}"

        # 退避到期后再次失败：同 key 冷却合并，不重复发通知
        sim._DISPATCH_BACKOFF.pop(goal["id"], None)
        with app.state.session_factory() as db:
            g = db.get(Goal, goal["id"])
            assert sim.fill_goal(db, g, settings=app.state.settings) == 0
            db.commit()
        assert len(_notes(app, "dispatch_failed")) == 1
    finally:
        app.state.settings.llm_agents_enabled = False


def test_remote_submit_failure_notifies_critical(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    project, env_id = _real_project(client, h_admin1, app, name="提交失败项目")
    goal = create_goal(client, h_admin1, project["id"], name="提交失败目标", concurrency=1)
    _set_state(app, goal["id"], "研究中")
    _seed_plan(app, goal["id"])
    monkeypatch.setattr(workspace, "create_experiment_workspace", lambda *a, **k: (None, {}))
    monkeypatch.setattr(remote_exec, "submit_remote_job", lambda *a, **k: False)

    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        assert sim.fill_goal(db, g, settings=app.state.settings) == 1
        db.commit()
        assert g.id in sim._REMOTE_DISPATCH_BACKOFF

    rows = _notes(app, "dispatch_failed")
    assert len(rows) == 1
    row = rows[0]
    assert row.severity == "critical"
    assert row.title == "远端训练任务提交失败，已进入退避"
    assert "实验 #1" in row.body
    assert row.link_path == f"/goals/{goal['id']}"
    assert row.dedupe_key == f"dispatch_failed:{goal['id']}:env{env_id}:submit"


def test_remote_workspace_failure_notifies_critical(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    project, env_id = _real_project(client, h_admin1, app, name="工作目录失败项目")
    goal = create_goal(client, h_admin1, project["id"], name="工作目录失败目标", concurrency=1)
    _set_state(app, goal["id"], "研究中")
    _seed_plan(app, goal["id"])

    def boom(*args, **kwargs):
        raise RuntimeError("ssh: connect to host 10.9.9.9 port 22: Connection timed out")

    monkeypatch.setattr(workspace, "create_experiment_workspace", boom)

    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        assert sim.fill_goal(db, g, settings=app.state.settings) == 1
        db.commit()

    rows = _notes(app, "dispatch_failed")
    assert len(rows) == 1
    row = rows[0]
    assert row.severity == "critical"
    assert row.title == "远端工作目录创建失败，已进入退避"
    assert "Connection timed out" in row.body and "实验 #1" in row.body
    assert row.dedupe_key == f"dispatch_failed:{goal['id']}:env{env_id}:workspace"


def test_contract_pause_notifies_project_and_goal_owner_once(client, h_admin1, app):
    configure_agent(client, h_admin1)
    project, _env = _real_project(client, h_admin1, app, name="契约通知项目", contract_ok=False)
    goal = create_goal(client, h_admin1, project["id"], name="契约通知目标", concurrency=1)
    _set_state(app, goal["id"], "研究中")

    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        assert sim.fill_goal(db, g, settings=app.state.settings) == 0
        db.commit()
        assert g.state == "已暂停"

    rows = _notes(app, "contract_blocked")
    assert len(rows) == 1
    row = rows[0]
    assert row.severity == "critical"
    assert row.title == "训练契约未通过，目标已暂停派发"
    assert "训练契约" in row.body and "恢复派发" in row.body
    assert row.link_path == f"/goals/{goal['id']}"
    assert row.dedupe_key.startswith(f"contract_blocked:{goal['id']}:")

    # 恢复研究后同一 blocker 再次命中：同 dedupe_key 冷却，不重复通知
    _set_state(app, goal["id"], "研究中")
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        assert sim.fill_goal(db, g, settings=app.state.settings) == 0
        db.commit()
        assert g.state == "已暂停"
    assert len(_notes(app, "contract_blocked")) == 1


def test_train_failure_notifies_and_dedupes_by_serial(client, h_admin1, app):
    configure_agent(client, h_admin1)
    project, env_id = _real_project(client, h_admin1, app, name="训练失败项目")
    goal = create_goal(client, h_admin1, project["id"], name="训练失败目标", concurrency=1)

    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        exp = Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=3, kind=0, slot=1, device="GPU0",
            dataset={}, tests=[], prompt_snapshot="", state="running", launch_state="running",
            env_id=env_id, remote_started_at=utcnow(), remote_status="exited", remote_exit=1,
            remote_log="epoch 3/10\nTraceback (most recent call last):\nCUDA out of memory",
        )
        db.add(exp)
        db.commit()

        sim.finish_experiment(db, g, exp, settings=None, metrics=None, real=True,
                              note="远端训练失败，退出码 1")
        db.commit()
        sim.finish_experiment(db, g, exp, settings=None, metrics=None, real=True,
                              note="远端训练失败，退出码 1")
        db.commit()

    rows = _notes(app, "train_failed")
    assert len(rows) == 1
    row = rows[0]
    assert row.severity == "critical"
    assert row.title == "实验 #3 训练失败"
    assert "退出码 1" in row.body and "CUDA out of memory" in row.body
    assert len(row.body) <= 300
    assert row.link_path == f"/goals/{goal['id']}"
    assert row.dedupe_key == f"train_failed:{goal['id']}:3"


def test_consecutive_dispatch_failures_escalate(client, h_admin1, app, monkeypatch):
    goal = _goal(client, h_admin1, "连续失败项目")
    _set_state(app, goal["id"], "研究中")
    configure_agent(client, h_admin1)
    _coordinator_error(monkeypatch)
    app.state.settings.llm_agents_enabled = True
    try:
        for _ in range(3):
            sim._DISPATCH_BACKOFF.pop(goal["id"], None)
            with app.state.session_factory() as db:
                g = db.get(Goal, goal["id"])
                assert sim.fill_goal(db, g, settings=app.state.settings) == 0
                db.commit()
    finally:
        app.state.settings.llm_agents_enabled = False

    rows = _notes(app, "dispatch_failed")
    escalated = [r for r in rows if r.title == "派发连续失败，请检查训练环境"]
    assert len(escalated) == 1
    assert escalated[0].severity == "critical"
    assert escalated[0].dedupe_key.startswith(f"dispatch_failed_streak:{goal['id']}:")
    # 单次失败通知仍按冷却合并为一条
    assert len([r for r in rows if r.title == "目标派发失败，已进入退避"]) == 1


def test_notification_error_does_not_break_dispatch(client, h_admin1, app, monkeypatch):
    goal = _goal(client, h_admin1, "通知异常项目")
    _set_state(app, goal["id"], "研究中")
    configure_agent(client, h_admin1)
    _coordinator_error(monkeypatch, error="通知炸了也不影响派发")

    def boom(*args, **kwargs):
        raise RuntimeError("notification backend down")

    monkeypatch.setattr(user_notifications, "emit_to_goal", boom)
    monkeypatch.setattr(user_notifications, "emit_to_project", boom)
    app.state.settings.llm_agents_enabled = True
    try:
        with app.state.session_factory() as db:
            g = db.get(Goal, goal["id"])
            assert sim.fill_goal(db, g, settings=app.state.settings) == 0
            db.commit()
            assert g.id in sim._DISPATCH_BACKOFF
            assert g.state == "研究中"
    finally:
        app.state.settings.llm_agents_enabled = False
    assert _notes(app, "dispatch_failed") == []
