"""停止实验兜底：停止 10 分钟内无新派发且槽位/目标状态未变时提醒协调者。"""
import time
from datetime import timedelta

from sqlalchemy import select

from app.core.config import Settings
from app.db.base import utcnow
from app.models import CoordinatorNotice, Experiment, Goal, User
from app.services import goals, sim
from tests.conftest import configure_agent, create_goal, create_project

FALLBACK_MARK = "【兜底提醒】"


def _uid(client, headers):
    r = client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _started_goal(client, headers, name, *, n=2):
    configure_agent(client, headers)
    project = create_project(client, headers, name=name)
    goal = create_goal(client, headers, project["id"], name=name + "目标", target=[99.9, None, None], concurrency=n)
    r = client.post(f"/api/v1/goals/{goal['id']}/start", headers=headers)
    assert r.status_code == 200, r.text
    detail = client.get(f"/api/v1/goals/{goal['id']}", headers=headers).json()
    assert len(detail["live"]) == n
    return goal["id"], detail["live"]


def _stop_one(client, headers, app, gid, exp, *, freeze=False):
    """走协调者停止路径（freeze=False）或界面停止路径（freeze=True）。"""
    with app.state.session_factory() as db:
        user = db.get(User, _uid(client, headers))
        goals.intervene(
            db, user, gid,
            {"action": "halt_selected", "experiment_ids": [exp["id"]], "reason": "测试停止", "freeze": freeze},
            settings=app.state.settings,
        )


def _expire(app, gid):
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        assert goal.stop_fallback_until is not None
        goal.stop_fallback_until = utcnow() - timedelta(seconds=1)
        db.commit()


def _fallback_notices(app, gid):
    with app.state.session_factory() as db:
        rows = db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid)).all()
        return [r.text for r in rows if (r.text or "").startswith(FALLBACK_MARK)]


def _wait_state(client, headers, gid, want, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        detail = client.get(f"/api/v1/goals/{gid}", headers=headers).json()
        if detail["state"] == want:
            return detail
        time.sleep(0.05)
    assert False, f"goal {gid} state={detail['state']} expected {want}"


def test_stop_fallback_config_default():
    assert Settings.model_fields["stop_fallback_seconds"].default == 600.0


def test_stop_registers_fallback_snapshot(client, h_admin1, app, monkeypatch):
    gid, live = _started_goal(client, h_admin1, "兜底登记项目")
    victim = live[0]
    before = utcnow()
    _stop_one(client, h_admin1, app, gid, victim)
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        assert goal.state == "研究中"
        assert goal.stop_fallback_until is not None
        delta = (goal.stop_fallback_until - before).total_seconds()
        assert 590 <= delta <= 610
        assert goal.dispatch_hold_until is not None
        assert goal.dispatch_hold_until >= goal.stop_fallback_until
        snap = goal.stop_fallback_state
        assert snap["serials"] == [victim["serial"]]
        assert snap["free_slots"] == [victim["slot"]]
        assert snap["live_count"] == 1
        assert snap["held"] == []
        assert snap["goal_state"] == "研究中"
        # 协调者总结窗口（arm_dispatch_hold）不能把 10 分钟兜底缩短回 120 秒
        from app.services import agent as agent_svc

        monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a, **k: True)
        hold = goal.dispatch_hold_until
        sim.arm_dispatch_hold(db, goal, app.state.settings)
        assert goal.dispatch_hold_until == hold


def test_due_fallback_sends_notice_once(client, h_admin1, app):
    gid, live = _started_goal(client, h_admin1, "兜底到期项目")
    victim = live[0]
    _stop_one(client, h_admin1, app, gid, victim)
    _expire(app, gid)
    with app.state.session_factory() as db:
        assert goals.check_stop_fallbacks(db, app.state.settings) == 1
        db.commit()
    texts = _fallback_notices(app, gid)
    assert len(texts) == 1
    text = texts[0]
    assert "已等待 10 分钟" in text
    assert "没有新实验派发" in text
    assert f"#{victim['serial']}" in text
    assert f"槽位 {victim['slot']} 仍可用" in text
    assert "start_experiment" in text
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        assert goal.stop_fallback_until is None
        assert goal.stop_fallback_state is None
        # 兜底检查不清理总结窗口：交给通知回合结束时的 notices.clear_hold
        assert goal.dispatch_hold_until is not None
    with app.state.session_factory() as db:
        assert goals.check_stop_fallbacks(db, app.state.settings) == 0
        db.commit()
    assert len(_fallback_notices(app, gid)) == 1


def test_changed_live_state_clears_without_notice(client, h_admin1, app):
    gid, live = _started_goal(client, h_admin1, "兜底变化项目")
    victim = live[0]
    _stop_one(client, h_admin1, app, gid, victim)
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        db.add(Experiment(
            firm_id=goal.firm_id, goal_id=gid, serial=goal.serial + 1,
            kind=1, slot=victim["slot"], state="running",
        ))
        db.commit()
    _expire(app, gid)
    with app.state.session_factory() as db:
        assert goals.check_stop_fallbacks(db, app.state.settings) == 0
        db.commit()
        goal = db.get(Goal, gid)
        assert goal.stop_fallback_until is None and goal.stop_fallback_state is None
    assert _fallback_notices(app, gid) == []


def test_freeze_slot_clears_fallback(client, h_admin1, app):
    gid, live = _started_goal(client, h_admin1, "兜底冻结项目")
    victim = live[0]
    _stop_one(client, h_admin1, app, gid, victim)
    r = client.post(f"/api/v1/goals/{gid}/slots/{victim['slot']}/freeze", headers=h_admin1, json={"reason": "维护"})
    assert r.status_code == 200, r.text
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        assert goal.stop_fallback_until is None and goal.stop_fallback_state is None


def test_unfreeze_slot_clears_fallback(client, h_admin1, app):
    gid, live = _started_goal(client, h_admin1, "兜底解冻项目")
    frozen_slot = live[1]["slot"]
    r = client.post(f"/api/v1/goals/{gid}/slots/{frozen_slot}/freeze", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    _stop_one(client, h_admin1, app, gid, live[0])
    with app.state.session_factory() as db:
        assert db.get(Goal, gid).stop_fallback_until is not None
    r = client.post(f"/api/v1/goals/{gid}/slots/{frozen_slot}/unfreeze", headers=h_admin1)
    assert r.status_code == 200, r.text
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        assert goal.stop_fallback_until is None and goal.stop_fallback_state is None


def test_pause_clears_fallback(client, h_admin1, app):
    gid, live = _started_goal(client, h_admin1, "兜底暂停项目")
    _stop_one(client, h_admin1, app, gid, live[0])
    assert client.post(f"/api/v1/goals/{gid}/pause", headers=h_admin1).status_code == 200
    _wait_state(client, h_admin1, gid, "已暂停")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        assert goal.stop_fallback_until is None and goal.stop_fallback_state is None


def test_terminate_clears_fallback(client, h_admin1, app):
    gid, live = _started_goal(client, h_admin1, "兜底终止项目")
    _stop_one(client, h_admin1, app, gid, live[0])
    assert client.post(f"/api/v1/goals/{gid}/terminate", headers=h_admin1).status_code == 200
    _wait_state(client, h_admin1, gid, "已终止")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        assert goal.stop_fallback_until is None and goal.stop_fallback_state is None


def test_halt_all_does_not_register_fallback(client, h_admin1, app):
    gid, _ = _started_goal(client, h_admin1, "兜底全停项目")
    r = client.post(f"/api/v1/goals/{gid}/interventions", headers=h_admin1, json={"action": "halt_all"})
    assert r.status_code == 200 and r.json()["state"] == "干预中"
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        assert goal.stop_fallback_until is None and goal.stop_fallback_state is None


def test_fill_goal_clears_fallback(client, h_admin1, app):
    gid, live = _started_goal(client, h_admin1, "兜底补位项目")
    _stop_one(client, h_admin1, app, gid, live[0])
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        assert sim.fill_goal(db, goal, settings=app.state.settings, respect_hold=False) == 1
        assert goal.stop_fallback_until is None and goal.stop_fallback_state is None
        db.commit()


def test_notice_worker_runs_fallback_before_sim_autostart_return(client, h_admin1, app):
    assert app.state.settings.sim_autostart is False
    gid, live = _started_goal(client, h_admin1, "兜底定时项目")
    _stop_one(client, h_admin1, app, gid, live[0])
    _expire(app, gid)
    from app import main as main_svc

    main_svc._notice_worker_once(app)
    assert len(_fallback_notices(app, gid)) == 1