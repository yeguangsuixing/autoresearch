"""目标持续优化：达到预设指标后不进入达标收尾，继续按超额提升排序并派发。"""

from __future__ import annotations

from app.models import Experiment, Goal
from app.services import coordinator, sim
from app.services.metric_schema import CONTINUE_OPTIMIZING_HINT, WAKE_OPTIMIZATION_HINT, optimization_hint
from tests.conftest import create_goal, create_project

C_WAKE = {"metric": "wake_rate", "scope": "single", "tests": ["唤醒测试集A"], "op": "ge", "value": 95}
C_FW = {"metric": "false_wake_count", "scope": "single", "tests": ["误唤醒测试集B"], "op": "le", "value": 5}


def _wake_project(client, headers, *, name="持续优化唤醒项目"):
    p = create_project(client, headers, name=name, task="语音唤醒", tests=[])
    pid = p["id"]
    for name, path, kind in (
        ("唤醒测试集A", "/data/test_wake", "wake"),
        ("误唤醒测试集B", "/data/test_fw", "false_wake"),
        ("普通测试集C", "/data/test_c", ""),
    ):
        r = client.post(f"/api/v1/projects/{pid}/tests", headers=headers, json={"name": name, "path": path, "kind": kind})
        assert r.status_code == 200, r.text
    return client.get(f"/api/v1/projects/{pid}", headers=headers).json()


def _new_goal(client, headers, pid, target, conditions, *, name="持续优化目标", continue_optimizing=None):
    payload = {
        "project_id": pid, "name": name, "target": target, "conditions": conditions,
        "tests": [["普通测试集C", "/data/test_c"]], "concurrency": 1,
    }
    if continue_optimizing is not None:
        payload["continue_optimizing"] = continue_optimizing
    r = client.post("/api/v1/goals", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return r.json()


def _set_baseline(client, gid, base, *, state="研究中"):
    with client.app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.state = state
        goal.best = list(base)
        goal.project.base_metrics = list(base)
        db.commit()


def _exp(goal: Goal, serial: int) -> Experiment:
    return Experiment(
        firm_id=goal.firm_id, goal_id=goal.id, serial=serial, kind=0, parent=0, refs_list=[],
        slot=1, device="CPU", dataset=goal.dataset, tests=goal.tests, prompt_snapshot="",
        warm=False, state="running", t=0, length=100,
    )


def _finish(db, goal: Goal, exps: list, serial: int, metrics, tm) -> Experiment:
    exp = _exp(goal, serial)
    db.add(exp)
    db.flush()
    sim.finish_experiment(db, goal, exp, list(exps), metrics=metrics, test_metrics=tm, real=True)
    exps.append(exp)
    return exp


# ---------------------------------------------------------------- 创建 / 接口
def test_create_goal_continue_optimizing_persisted_and_defaults_false(client, h_admin1):
    p = _wake_project(client, h_admin1)
    g = _new_goal(client, h_admin1, p["id"], [95, 5], [C_WAKE, C_FW], continue_optimizing=True)
    assert g["continue_optimizing"] is True
    assert g["target_met"] is False
    detail = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
    assert detail["continue_optimizing"] is True

    plain = _new_goal(client, h_admin1, p["id"], [95, 5], [C_WAKE, C_FW], name="未开启")
    assert plain["continue_optimizing"] is False

    bad = client.post("/api/v1/goals", headers=h_admin1, json={
        "project_id": p["id"], "name": "坏参数", "target": [95, 5], "conditions": [C_WAKE, C_FW],
        "tests": [["普通测试集C", "/data/test_c"]], "concurrency": 1, "continue_optimizing": {"x": 1},
    })
    assert bad.status_code == 422


def test_set_continue_optimizing_route_logs_and_notifies(client, h_admin1, h_member1, app):
    p = _wake_project(client, h_admin1)
    g = _new_goal(client, h_admin1, p["id"], [95, 5], [C_WAKE, C_FW])
    gid = g["id"]
    url = f"/api/v1/goals/{gid}/continue-optimizing"

    r = client.put(url, headers=h_admin1, json={"enabled": True})
    assert r.status_code == 200, r.text
    assert r.json()["continue_optimizing"] is True
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        assert goal.continue_optimizing is True
        assert any("持续优化" in line for line in (goal.log or []))
        from app.models import CoordinatorNotice

        notices = [n for n in db.query(CoordinatorNotice).filter_by(goal_id=gid).all() if "持续优化" in n.text]
        assert notices and notices[-1].state == "仅记录"  # 待开始状态不触发协调者回合

    # 同一值重复保存不重复写日志
    before = len(goal.log or [])
    r = client.put(url, headers=h_admin1, json={"enabled": True})
    assert r.status_code == 200
    with app.state.session_factory() as db:
        assert len(db.get(Goal, gid).log or []) == before

    r = client.put(url, headers=h_admin1, json={"enabled": False})
    assert r.status_code == 200 and r.json()["continue_optimizing"] is False

    # 非属主 / 无效目标
    assert client.put(url, headers=h_member1, json={"enabled": True}).status_code == 404
    assert client.put("/api/v1/goals/999999/continue-optimizing", headers=h_admin1, json={"enabled": True}).status_code == 404


def test_set_continue_optimizing_rejects_finished_state(client, h_admin1):
    p = _wake_project(client, h_admin1)
    g = _new_goal(client, h_admin1, p["id"], [95, 5], [C_WAKE, C_FW])
    with client.app.state.session_factory() as db:
        db.get(Goal, g["id"]).state = "已达成"
        db.commit()
    r = client.put(f"/api/v1/goals/{g['id']}/continue-optimizing", headers=h_admin1, json={"enabled": True})
    assert r.status_code == 409
    assert "不可修改" in r.json()["detail"]


def test_revise_inherits_continue_optimizing_when_omitted(client, h_admin1):
    p = _wake_project(client, h_admin1)
    g = _new_goal(client, h_admin1, p["id"], [95, 5], [C_WAKE, C_FW], continue_optimizing=True)
    with client.app.state.session_factory() as db:
        db.get(Goal, g["id"]).state = "干预中"
        db.commit()
    r = client.post(f"/api/v1/goals/{g['id']}/revise", headers=h_admin1, json={
        "name": "修订目标", "target": [95, 5], "conditions": [C_WAKE, C_FW],
        "tests": [["普通测试集C", "/data/test_c"]], "concurrency": 1,
    })
    assert r.status_code == 200, r.text
    assert r.json()["continue_optimizing"] is True


# ---------------------------------------------------------------- 达标不结束、继续优化排序
def test_continue_optimizing_does_not_enter_achieving_finish(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="持续优化达标项目")
    g = _new_goal(client, h_admin1, p["id"], [95, 5], [C_WAKE, C_FW], continue_optimizing=True)
    _set_baseline(client, g["id"], [86.0, 16.0])
    tm_ok = {"唤醒测试集A": {"wake_rate": 96.0}, "误唤醒测试集B": {"false_wake_count": 3}}
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        exps: list = []
        first = _finish(db, goal, exps, 1, [96.0, 3.0], tm_ok)
        assert first.result == "刷新最佳"
        # 已满足目标与全部条件，但持续优化开启 → 保持「研究中」，不进入达标收尾
        assert sim.fits(goal, [96.0, 3.0], tm_ok) is True
        assert goal.state == "研究中"
        assert any("持续优化" in line for line in (goal.log or []))
        # 继续派发更优结果：唤醒率更高、误唤醒更低 → 刷新最佳
        second = _finish(db, goal, exps, 2, [97.0, 2.0], tm_ok)
        assert second.result == "刷新最佳"
        assert goal.top == 2 and goal.best == [97.0, 2.0]
        assert goal.state == "研究中"
        # 比当前最佳更差（唤醒率更低）→ 未超越
        third = _finish(db, goal, exps, 3, [96.5, 3.0], tm_ok)
        assert third.result == "未超越"
        assert goal.top == 2
        db.rollback()


def test_without_continue_optimizing_goal_finishes_as_before(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="正常达标项目")
    g = _new_goal(client, h_admin1, p["id"], [95, 5], [C_WAKE, C_FW])
    _set_baseline(client, g["id"], [86.0, 16.0])
    tm_ok = {"唤醒测试集A": {"wake_rate": 96.0}, "误唤醒测试集B": {"false_wake_count": 3}}
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        exps: list = []
        _finish(db, goal, exps, 1, [96.0, 3.0], tm_ok)
        assert goal.state == "达标收尾"
        db.rollback()


def test_target_met_flag_tracks_best(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="达标标记项目")
    g = _new_goal(client, h_admin1, p["id"], [95, 5], [C_WAKE, C_FW], continue_optimizing=True)
    _set_baseline(client, g["id"], [86.0, 16.0])
    assert client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()["target_met"] is False
    tm_partial = {"唤醒测试集A": {"wake_rate": 92.0}, "误唤醒测试集B": {"false_wake_count": 3}}
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        exps: list = []
        _finish(db, goal, exps, 1, [92.0, 3.0], tm_partial)
        db.commit()
        assert sim.goal_target_met(goal, goal.best, tm_partial) is False
        _finish(db, goal, exps, 2, [96.0, 3.0], {"唤醒测试集A": {"wake_rate": 96.0}, "误唤醒测试集B": {"false_wake_count": 3}})
        db.commit()
    detail = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
    assert detail["target_met"] is True and detail["continue_optimizing"] is True


def test_legacy_score_exceeded_keeps_improving_after_target(client, h_admin1, app):
    legacy = create_project(client, h_admin1, name="旧指标持续优化")
    lg = create_goal(client, h_admin1, legacy["id"], name="旧目标持续优化", target=[96, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, lg["id"])
        goal.continue_optimizing = True
        goal.state = "研究中"
        goal.best = [90.0, 70.0, 14.0]
        goal.project.base_metrics = [80.0, 70.0, 14.0]
        db.commit()
    with app.state.session_factory() as db:
        goal = db.get(Goal, lg["id"])
        exps: list = []
        met = _finish(db, goal, exps, 1, [96.5, 70.0, 14.0], None)
        assert met.result == "刷新最佳"
        assert goal.state == "研究中"  # 达标后不进入达标收尾
        better = _finish(db, goal, exps, 2, [98.0, 70.0, 14.0], None)
        assert better.result == "刷新最佳"
        assert goal.best[0] == 98.0 and goal.top == 2
        worse = _finish(db, goal, exps, 3, [97.0, 70.0, 14.0], None)
        assert worse.result == "未超越"
        db.rollback()


def test_continue_optimizing_off_closes_after_achieved(client, h_admin1, app):
    """持续优化中途关闭：下一次达标（已达标后的实验仍刷新最佳）即收尾。"""
    p = _wake_project(client, h_admin1, name="关闭后收尾项目")
    g = _new_goal(client, h_admin1, p["id"], [95, 5], [C_WAKE, C_FW], continue_optimizing=True)
    _set_baseline(client, g["id"], [86.0, 16.0])
    tm_ok = {"唤醒测试集A": {"wake_rate": 96.0}, "误唤醒测试集B": {"false_wake_count": 3}}
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        exps: list = []
        _finish(db, goal, exps, 1, [96.0, 3.0], tm_ok)
        assert goal.state == "研究中"
        goal.continue_optimizing = False
        db.commit()
        _finish(db, goal, exps, 2, [97.0, 3.0], tm_ok)
        assert goal.state == "达标收尾"
        db.rollback()


def test_optimization_hint_contains_continue_optimizing(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="持续优化提示项目")
    g = _new_goal(client, h_admin1, p["id"], [95, 5], [C_WAKE, C_FW], continue_optimizing=True)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        # 待开始：开关开启但未到研究中，不追加持续优化提示
        assert optimization_hint(goal) == WAKE_OPTIMIZATION_HINT
        goal.state = "研究中"
        assert CONTINUE_OPTIMIZING_HINT in (optimization_hint(goal) or "")
        # 已暂停 / 已达成 / 已终止：同样不追加
        for st in ("已暂停", "已达成", "已终止", "干预中", "达标收尾"):
            goal.state = st
            assert optimization_hint(goal) == WAKE_OPTIMIZATION_HINT, st
        db.rollback()

    # 修订目标不继承状态：重新用研究中目标验证 研究中 + 开关 的组合
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.state = "研究中"
        db.commit()
        hint = optimization_hint(goal)
        assert hint is not None
        assert WAKE_OPTIMIZATION_HINT in hint and CONTINUE_OPTIMIZING_HINT in hint

    p2 = _wake_project(client, h_admin1, name="持续优化提示项目2")
    g2 = _new_goal(client, h_admin1, p2["id"], [95, 5], [C_WAKE, C_FW], continue_optimizing=False)
    with app.state.session_factory() as db:
        goal2 = db.get(Goal, g2["id"])
        goal2.state = "研究中"
        assert optimization_hint(goal2) == WAKE_OPTIMIZATION_HINT


def test_continue_optimizing_only_effective_in_researching_state(client, h_admin1, app):
    """非「研究中」状态不持续优化：已暂停 / 待开始 / 干预中 即使开关开启，达标仍进入达标收尾。"""
    for state in ("待开始", "已暂停", "干预中"):
        p = _wake_project(client, h_admin1, name=f"非研究中-{state}")
        g = _new_goal(client, h_admin1, p["id"], [95, 5], [C_WAKE, C_FW], continue_optimizing=True)
        _set_baseline(client, g["id"], [86.0, 16.0], state=state)
        tm_ok = {"唤醒测试集A": {"wake_rate": 96.0}, "误唤醒测试集B": {"false_wake_count": 3}}
        with app.state.session_factory() as db:
            goal = db.get(Goal, g["id"])
            assert sim.continue_optimizing(goal) is False
            exps: list = []
            _finish(db, goal, exps, 1, [96.0, 3.0], tm_ok)
            assert goal.state == "达标收尾", state
            db.rollback()


def test_state_change_toggles_continue_optimizing_effect(client, h_admin1, app):
    """同一目标：研究中生效保持研究中；暂停后不生效（下一次实验完成仍会达标收尾）。"""
    p = _wake_project(client, h_admin1, name="状态切换项目")
    g = _new_goal(client, h_admin1, p["id"], [95, 5], [C_WAKE, C_FW], continue_optimizing=True)
    _set_baseline(client, g["id"], [86.0, 16.0], state="研究中")
    tm_ok = {"唤醒测试集A": {"wake_rate": 96.0}, "误唤醒测试集B": {"false_wake_count": 3}}
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        assert sim.continue_optimizing(goal) is True
        exps: list = []
        _finish(db, goal, exps, 1, [96.0, 3.0], tm_ok)
        assert goal.state == "研究中"
        # 暂停目标（非研究中）：持续优化不生效
        goal.state = "已暂停"
        db.flush()
        assert sim.continue_optimizing(goal) is False
        _finish(db, goal, exps, 2, [97.0, 3.0], tm_ok)
        assert goal.state == "达标收尾"
        db.rollback()


def test_goal_detail_exposes_continue_optimizing_active(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="生效标记项目")
    g = _new_goal(client, h_admin1, p["id"], [95, 5], [C_WAKE, C_FW], continue_optimizing=True)
    gid = g["id"]
    # 待开始：开关开启但未生效
    d = client.get(f"/api/v1/goals/{gid}", headers=h_admin1).json()
    assert d["continue_optimizing"] is True
    assert d["continue_optimizing_active"] is False
    for state, active in (("研究中", True), ("已暂停", False), ("已达成", False), ("已终止", False), ("干预中", False)):
        with app.state.session_factory() as db:
            db.get(Goal, gid).state = state
            db.commit()
        d = client.get(f"/api/v1/goals/{gid}", headers=h_admin1).json()
        assert d["continue_optimizing_active"] is active, state


def test_goal_detail_continue_optimizing_active_false_when_switch_off(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="关闭标记项目")
    g = _new_goal(client, h_admin1, p["id"], [95, 5], [C_WAKE, C_FW], continue_optimizing=False)
    with app.state.session_factory() as db:
        db.get(Goal, g["id"]).state = "研究中"
        db.commit()
    d = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
    assert d["continue_optimizing"] is False
    assert d["continue_optimizing_active"] is False
