"""实验启动前的训练契约门禁：判定规则、各派发入口与协调者转告。

真实模式只 monkeypatch 工作目录创建与远端提交，不访问真实训练机。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from sqlalchemy import select

from app.models import AgentRun, Experiment, Goal, Project, TrainingEnv, User
from app.services import dispatch_jobs, goals, remote_exec, sim, workspace
from app.services.contract import project_contract_blocker
from app.services.coordinator_tools import execute
from tests.conftest import configure_agent, create_goal, create_project

OWNER_EMAIL = "admin1@test.local"
GOOD_CONTRACT = {
    "ok": True, "checked_at": "2026-12-24 12:00:00", "env_id": 3, "env_name": "契约训练机",
    "test_env_id": None, "test_env_name": "", "checks": [], "error": "",
}


def _project(env_id=3, test_env_id=None, contract=None):
    """门禁只读取这几个属性，用轻量对象即可覆盖判定规则。"""
    return SimpleNamespace(env_id=env_id, test_env_id=test_env_id, contract=contract)


# ---------------------------------------------------------------- 判定规则
def test_blocker_sim_project_needs_no_contract():
    assert project_contract_blocker(None) == ""
    assert project_contract_blocker(_project(env_id=None)) == ""
    assert project_contract_blocker(_project(env_id=None, contract=None)) == ""


def test_blocker_missing_contract():
    text = project_contract_blocker(_project(contract=None))
    assert "尚未校验" in text and "项目编辑页" in text and "训练契约" in text
    assert project_contract_blocker(_project(contract={})) == text
    assert project_contract_blocker(_project(contract="oops")) == text


def test_blocker_env_mismatch():
    contract = {**GOOD_CONTRACT, "env_id": 9, "env_name": "旧训练机"}
    text = project_contract_blocker(_project(env_id=3, contract=contract))
    assert "旧训练机" in text and "不一致" in text and "项目编辑页" in text
    # 旧契约没有 env_id：不视为不一致
    assert project_contract_blocker(_project(contract={**GOOD_CONTRACT, "env_id": None})) == ""


def test_blocker_test_env_mismatch():
    contract = {**GOOD_CONTRACT, "test_env_id": 8, "test_env_name": "旧测试机"}
    text = project_contract_blocker(_project(env_id=3, test_env_id=7, contract=contract))
    assert "测试环境" in text and "项目编辑页" in text
    # 旧契约没有 test_env_id：不视为不一致
    assert project_contract_blocker(_project(env_id=3, test_env_id=7, contract=dict(GOOD_CONTRACT))) == ""


def test_blocker_failed_checks_lists_labels():
    contract = {
        "ok": False, "env_id": 3, "test_env_id": None, "error": "",
        "checks": [
            {"name": "orbit_metrics", "label": "orbit_metrics.py", "ok": False, "detail": "缺少文件"},
            {"name": "train_entry", "label": "训练入口（逐 epoch checkpoint）", "ok": False, "detail": "未找到"},
            {"name": "training_env", "label": "训练环境", "ok": True, "detail": "已绑定"},
        ],
    }
    text = project_contract_blocker(_project(contract=contract))
    assert "未通过" in text and "orbit_metrics.py" in text and "训练入口" in text
    assert "训练环境" not in text  # 通过项不进汇总
    assert "项目编辑页" in text and "重新校验" in text


def test_blocker_failed_without_labels():
    with_error = {"ok": False, "env_id": 3, "checks": [], "error": "远端检查失败：连接超时"}
    assert "连接超时" in project_contract_blocker(_project(contract=with_error))
    empty = {"ok": False, "env_id": 3, "checks": [], "error": ""}
    assert "存在未通过项" in project_contract_blocker(_project(contract=empty))


def test_blocker_ok_passes():
    assert project_contract_blocker(_project(contract=dict(GOOD_CONTRACT))) == ""


# ---------------------------------------------------------------- 真实项目夹具
def _owner_id(app) -> int:
    with app.state.session_factory() as db:
        return db.scalar(select(User.id).where(User.email == OWNER_EMAIL))


def _add_env(app, *, name="契约训练机") -> int:
    with app.state.session_factory() as db:
        env = TrainingEnv(
            owner_id=_owner_id(app), name=name, host="10.9.9.9", port=22, username="tester",
            auth_type="password", password_enc="x", remote_root="/data/orbit", reference_dir="/data/ref",
        )
        db.add(env)
        db.commit()
        return env.id


def _bind_env(client, headers, project_id: int, env_id: int) -> None:
    r = client.put(f"/api/v1/projects/{project_id}/training-env", headers=headers, json={"env_id": env_id})
    assert r.status_code == 200, r.text


def _real_project(client, headers, app, *, name: str, contract_ok: bool = False):
    project = create_project(client, headers, name=name)
    env_id = _add_env(app)
    _bind_env(client, headers, project["id"], env_id)
    if contract_ok:
        with app.state.session_factory() as db:
            p = db.get(Project, project["id"])
            p.contract = {**GOOD_CONTRACT, "env_id": env_id, "env_name": "契约训练机"}
            db.commit()
    return project, env_id


def _set_goal_state(app, goal_id: int, state: str) -> None:
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        goal.state = state
        db.commit()


def _seed_plan(app, goal_id: int, title: str = "真实方向甲") -> None:
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        db.add(AgentRun(
            firm_id=goal.firm_id, goal_id=goal.id, user_id=goal.project.owner_id, kind="plan", status="ok",
            result={"ideas": [{"title": title, "direction": "", "kind": None, "change": "调整训练参数"}]},
        ))
        db.commit()


def _experiment_count(app, goal_id: int) -> int:
    with app.state.session_factory() as db:
        return db.query(Experiment).filter(Experiment.goal_id == goal_id).count()


# ---------------------------------------------------------------- 协调者 start_experiment
def test_start_experiment_blocked_by_missing_contract(client, h_admin1, app):
    configure_agent(client, h_admin1)
    project, _env = _real_project(client, h_admin1, app, name="无契约项目")
    goal = create_goal(client, h_admin1, project["id"], name="无契约目标", concurrency=1)
    _set_goal_state(app, goal["id"], "研究中")
    with app.state.session_factory() as db:
        user = db.get(User, _owner_id(app))
        ok, msg, data = execute(db, user, goal["id"], "start_experiment", {"purpose": "确认契约门禁"})
        payload = json.loads(data)
        assert ok is True
        assert msg.startswith("未派发：") and "训练契约" in msg and "项目编辑页" in msg
        assert "自动暂停" in msg and "恢复派发" in msg
        assert payload["added"] == 0 and payload["blockers"] and payload["paused"] is True
        assert "项目编辑页" in payload["blockers"][0]
        g = db.get(Goal, goal["id"])
        assert g.serial == 0 and g.state == "已暂停"
    assert _experiment_count(app, goal["id"]) == 0


def test_start_experiment_dispatches_after_contract_ok(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    project, _env = _real_project(client, h_admin1, app, name="已校验项目", contract_ok=True)
    goal = create_goal(client, h_admin1, project["id"], name="已校验目标", concurrency=1)
    _set_goal_state(app, goal["id"], "研究中")
    monkeypatch.setattr(workspace, "create_experiment_workspace", lambda *a, **k: (None, {}))
    monkeypatch.setattr(remote_exec, "submit_remote_job", lambda *a, **k: True)
    with app.state.session_factory() as db:
        user = db.get(User, _owner_id(app))
        ok, msg, data = execute(
            db, user, goal["id"], "start_experiment",
            {"purpose": "契约通过后派发",
             "direction": {"title": "真实小步", "change": "把学习率减半"}},
            settings=app.state.settings,
        )
        assert ok is True and msg.startswith("已开始准备实验"), msg
        assert json.loads(data)["added"] == 1 and json.loads(data)["state"] == "preparing"
        assert db.get(Goal, goal["id"]).serial == 1
    assert dispatch_jobs.wait_for_idle(15)
    assert _experiment_count(app, goal["id"]) == 1
    with app.state.session_factory() as db:
        exp = db.query(Experiment).filter(Experiment.goal_id == goal["id"]).one()
        assert exp.state == "running" and exp.launch_state == "submitted"


# ---------------------------------------------------------------- 后台 tick / fill_goal
def test_fill_goal_pauses_on_contract_blocker(client, h_admin1, app):
    configure_agent(client, h_admin1)
    project, _env = _real_project(client, h_admin1, app, name="后台门禁项目")
    goal = create_goal(client, h_admin1, project["id"], name="后台门禁目标", concurrency=1)
    _set_goal_state(app, goal["id"], "研究中")
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        assert sim.fill_goal(db, g, settings=app.state.settings) == 0
        db.commit()
        logs = list(g.log or [])
        assert g.state == "已暂停" and g.dispatch_hold_until is None
    assert any("训练契约" in line and "自动暂停" in line and "恢复派发" in line for line in logs)
    assert _experiment_count(app, goal["id"]) == 0


def test_fill_goal_pause_keeps_running_experiment(client, h_admin1, app):
    configure_agent(client, h_admin1)
    project, env_id = _real_project(client, h_admin1, app, name="在途门禁项目")
    goal = create_goal(client, h_admin1, project["id"], name="在途门禁目标", concurrency=1)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        g.state = "研究中"
        exp = Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="", state="running",
            launch_state="running", env_id=env_id,
        )
        db.add(exp)
        db.commit()
        assert sim.fill_goal(db, g, settings=app.state.settings) == 0
        db.commit()
        assert db.get(Goal, goal["id"]).state == "已暂停"
        # 在途真实实验不被暂停打断，仍由远端轮询推进
        assert db.get(Experiment, exp.id).state == "running"


def test_dispatch_blockers_puts_contract_first(client, h_admin1, app):
    project, _env = _real_project(client, h_admin1, app, name="阻塞原因项目")
    goal = create_goal(client, h_admin1, project["id"], name="阻塞原因目标", concurrency=1)
    _set_goal_state(app, goal["id"], "研究中")
    with app.state.session_factory() as db:
        blockers = sim.dispatch_blockers(db, db.get(Goal, goal["id"]), app.state.settings)
    assert blockers and "训练契约" in blockers[0]


# ---------------------------------------------------------------- 界面开始 / 恢复 / 重派
def test_start_goal_blocked_without_contract(client, h_admin1, app):
    configure_agent(client, h_admin1)
    project, _env = _real_project(client, h_admin1, app, name="开始门禁项目")
    goal = create_goal(client, h_admin1, project["id"], name="开始门禁目标", concurrency=1)
    r = client.post(f"/api/v1/goals/{goal['id']}/start", headers=h_admin1)
    assert r.status_code == 409, r.text
    assert "项目编辑页" in r.json()["detail"]
    with app.state.session_factory() as db:
        # 目标不能被切成研究中再失败
        assert db.get(Goal, goal["id"]).state == "待开始"
    assert _experiment_count(app, goal["id"]) == 0


def test_resume_goal_blocked_without_contract(client, h_admin1, app):
    configure_agent(client, h_admin1)
    project, _env = _real_project(client, h_admin1, app, name="恢复门禁项目")
    goal = create_goal(client, h_admin1, project["id"], name="恢复门禁目标", concurrency=1)
    _set_goal_state(app, goal["id"], "已暂停")
    r = client.post(f"/api/v1/goals/{goal['id']}/resume", headers=h_admin1)
    assert r.status_code == 409, r.text
    assert "项目编辑页" in r.json()["detail"]
    with app.state.session_factory() as db:
        assert db.get(Goal, goal["id"]).state == "已暂停"


def test_resume_after_contract_fixed_dispatches(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    project, _env = _real_project(client, h_admin1, app, name="恢复通过项目", contract_ok=True)
    goal = create_goal(client, h_admin1, project["id"], name="恢复通过目标", concurrency=1)
    _set_goal_state(app, goal["id"], "已暂停")
    _seed_plan(app, goal["id"])
    monkeypatch.setattr(workspace, "create_experiment_workspace", lambda *a, **k: (None, {}))
    monkeypatch.setattr(remote_exec, "submit_remote_job", lambda *a, **k: True)
    with app.state.session_factory() as db:
        user = db.get(User, _owner_id(app))
        # 无运行时直接走服务层同步执行恢复与派发
        goals.resume_goal(db, user, goal["id"], settings=app.state.settings)
        g = db.get(Goal, goal["id"])
        assert g.state == "研究中" and g.serial == 1
    assert _experiment_count(app, goal["id"]) == 1


def test_redispatch_blocked_without_contract(client, h_admin1, app):
    configure_agent(client, h_admin1)
    project, env_id = _real_project(client, h_admin1, app, name="重派门禁项目")
    goal = create_goal(client, h_admin1, project["id"], name="重派门禁目标", concurrency=1)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        g.state = "研究中"
        exp = Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="", state="interrupted",
            note="服务重启，实验未启动", launch_state="preparing", env_id=env_id,
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id
    r = client.post(f"/api/v1/experiments/{exp_id}/redispatch", headers=h_admin1)
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail.startswith("未派发：") and "项目编辑页" in detail
    assert "自动暂停" in detail and "恢复派发" in detail
    with app.state.session_factory() as db:
        assert db.get(Goal, goal["id"]).state == "已暂停"
    assert _experiment_count(app, goal["id"]) == 1


# ---------------------------------------------------------------- 模拟模式不受影响
def test_sim_project_dispatches_without_contract(client, h_admin1, app):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="模拟无契约项目")
    goal = create_goal(client, h_admin1, project["id"], name="模拟无契约目标", concurrency=1)
    with app.state.session_factory() as db:
        assert db.get(Project, project["id"]).contract in (None, {})
    r = client.post(f"/api/v1/goals/{goal['id']}/start", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert r.json()["live_count"] == 1