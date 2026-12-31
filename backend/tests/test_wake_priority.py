"""语音唤醒目标优化优先级：误唤醒硬约束优先于唤醒率，以及上下文优化策略提示。"""

from __future__ import annotations

from app.models import Experiment, Goal
from app.services import agent as agent_svc
from app.services import coordinator, sim
from app.services.metric_schema import WAKE_OPTIMIZATION_HINT, optimization_hint
from tests.conftest import create_goal, create_project

C_WAKE = {"metric": "wake_rate", "scope": "single", "tests": ["唤醒测试集A"], "op": "ge", "value": 95}
C_WAKE98 = {"metric": "wake_rate", "scope": "single", "tests": ["唤醒测试集A"], "op": "ge", "value": 98}
C_FW = {"metric": "false_wake_count", "scope": "single", "tests": ["误唤醒测试集B"], "op": "le", "value": 5}


def _wake_project(client, headers, *, name="唤醒优先级项目"):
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


def _wake_goal(client, headers, pid, target, conditions, *, name="唤醒优先级目标"):
    payload = {
        "project_id": pid, "name": name, "target": target, "conditions": conditions,
        "tests": [["普通测试集C", "/data/test_c"]], "concurrency": 1,
    }
    r = client.post("/api/v1/goals", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    g = r.json()
    # 本文件验证“已有数值基线”的排序语义：把项目/目标基线设为旧版模板基线 86/16，
    # 等价于方案 A 之前已存在的历史项目（新建项目基线已置空）。
    with client.app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.best = [86.0, 16.0]
        goal.project.base_metrics = [86.0, 16.0]
        db.commit()
        g["best"] = [86.0, 16.0]
    return g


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


# ---------------------------------------------------------------- 评分排序
def test_false_wake_failing_high_wake_does_not_beat_false_wake_passing(client, h_admin1, app):
    p = _wake_project(client, h_admin1)
    g = _wake_goal(client, h_admin1, p["id"], [95, 5], [C_FW])
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        exps: list = []
        # 误唤醒达标（3 ≤ 5），唤醒率 93 稍低于目标
        ok = _finish(db, goal, exps, 1, [93.0, 3.0], {"误唤醒测试集B": {"false_wake_count": 3}})
        assert ok.result == "刷新最佳" and goal.top == 1 and goal.best == [93.0, 3.0]
        # 误唤醒未达标（9 > 5）但唤醒率更高（99）→ 不能压过误唤醒达标者
        bad = _finish(db, goal, exps, 2, [99.0, 9.0], {"误唤醒测试集B": {"false_wake_count": 9}})
        assert bad.result == "未超越"
        assert goal.top == 1 and goal.best == [93.0, 3.0]
        assert sim.rank_key(goal, [99.0, 9.0], bad.test_metrics) > sim.rank_key(goal, [93.0, 3.0], ok.test_metrics)
        db.rollback()


def test_both_false_wake_passing_higher_wake_rate_wins(client, h_admin1, app):
    p = _wake_project(client, h_admin1)
    g = _wake_goal(client, h_admin1, p["id"], [95, 5], [C_FW])
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        exps: list = []
        first = _finish(db, goal, exps, 1, [94.0, 3.0], {"误唤醒测试集B": {"false_wake_count": 3}})
        assert first.result == "刷新最佳"
        second = _finish(db, goal, exps, 2, [96.0, 4.0], {"误唤醒测试集B": {"false_wake_count": 4}})
        assert second.result == "刷新最佳"
        assert goal.top == 2 and goal.best == [96.0, 4.0]
        assert sim.rank_key(goal, [96.0, 4.0], second.test_metrics) < sim.rank_key(goal, [94.0, 3.0], first.test_metrics)
        db.rollback()


def test_degenerate_zero_wake_zero_false_wake_does_not_beat_baseline(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="退化解项目")
    # 仅整体目标：基线约束差距 1.0（误唤醒目标差距），退化解地板项为 1.0 + 86/86 = 2.0，再按唤醒率目标落败
    g = _wake_goal(client, h_admin1, p["id"], [95, 5], [], name="仅目标")
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        assert goal.best == [86.0, 16.0] and goal.top == 0
        degenerate_key = sim.rank_key(goal, [0.0, 0.0])
        baseline_key = sim.rank_key(goal, goal.best, baseline=True)
        assert degenerate_key == (2.0, 95.0 / 9.0)
        assert baseline_key == (1.0, 1.0)
        assert degenerate_key > baseline_key
        exps: list = []
        exp = _finish(db, goal, exps, 1, [0.0, 0.0], None)
        assert exp.result == "未超越"
        assert goal.top == 0 and goal.best == [86.0, 16.0]

    # 含误唤醒条件但退化解缺测试集数据：条件缺数据 2.0 与地板 2.0 叠加，仍落败
    p2 = _wake_project(client, h_admin1, name="退化解条件项目")
    g2 = _wake_goal(client, h_admin1, p2["id"], [95, 5], [C_FW], name="条件目标")
    with app.state.session_factory() as db:
        goal2 = db.get(Goal, g2["id"])
        assert sim.rank_key(goal2, [0.0, 0.0]) > sim.rank_key(goal2, goal2.best, baseline=True)
        exps2: list = []
        exp2 = _finish(db, goal2, exps2, 1, [0.0, 0.0], None)
        assert exp2.result == "未超越"
        assert goal2.top == 0 and goal2.best == [86.0, 16.0]
        db.rollback()


def test_baseline_ignores_condition_missing_data_for_wake_goal(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="基线条件项目")
    g = _wake_goal(client, h_admin1, p["id"], [95, 5], [C_FW], name="条件目标")
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        assert goal.best == [86.0, 16.0] and goal.top == 0
        # 基线不带测试集实测数据：忽略误唤醒条件（否则会按缺数据 +2.0）
        assert sim.rank_key(goal, goal.best, None, baseline=True) == (1.0, 1.0)
        # 退化解唤醒率 0、误唤醒 0 且误唤醒条件满足：地板项 1.0 + 86/86 = 2.0 > 基线约束差距 1.0
        tm = {"误唤醒测试集B": {"false_wake_count": 0}}
        assert sim.rank_key(goal, [0.0, 0.0], tm) == (2.0, 95.0 / 9.0)
        assert sim.rank_key(goal, [0.0, 0.0], tm) > sim.rank_key(goal, goal.best, baseline=True)
        exps: list = []
        exp = _finish(db, goal, exps, 1, [0.0, 0.0], tm)
        assert exp.result == "未超越"
        assert goal.top == 0 and goal.best == [86.0, 16.0]

    # 纯条件目标（无整体目标）下条件本身就是目标：基线仍按缺数据 2.0 计，避免不可被超越
    g3 = _wake_goal(client, h_admin1, p["id"], [None, None], [C_FW], name="纯条件目标")
    with app.state.session_factory() as db:
        goal3 = db.get(Goal, g3["id"])
        assert sim.rank_key(goal3, goal3.best, None, baseline=True) == (2.0, 0.0)
        db.rollback()


def test_wake_rate_below_baseline_cannot_beat_baseline_even_if_false_wake_passes(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="唤醒率地板项目")
    g = _wake_goal(client, h_admin1, p["id"], [95, 5], [C_FW], name="地板目标")
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        assert goal.best == [86.0, 16.0] and goal.top == 0
        tm = {"误唤醒测试集B": {"false_wake_count": 3}}
        # 唤醒率 85 低于基线 86：地板项 1.0 + 1/86，约束差距严格大于基线的 1.0，即使误唤醒达标也不刷新
        low = sim.rank_key(goal, [85.0, 4.0], tm)
        assert low[0] == 1.0 + 1.0 / 86.0
        assert low > sim.rank_key(goal, goal.best, baseline=True)
        exps: list = []
        exp = _finish(db, goal, exps, 1, [85.0, 4.0], tm)
        assert exp.result == "未超越"
        assert goal.top == 0 and goal.best == [86.0, 16.0]
        # 唤醒率等于基线 86 且误唤醒达标：地板项为 0，约束差距 0 < 基线 1.0 → 刷新最佳
        eq = _finish(db, goal, exps, 2, [86.0, 4.0], tm)
        assert eq.result == "刷新最佳"
        assert goal.top == 2 and goal.best == [86.0, 4.0]
        # 唤醒率高于基线 92 且误唤醒达标 → 刷新最佳
        high = _finish(db, goal, exps, 3, [92.0, 4.0], tm)
        assert high.result == "刷新最佳"
        assert goal.top == 3 and goal.best == [92.0, 4.0]
        db.rollback()


def test_false_wake_condition_blocks_and_wake_condition_breaks_ties(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="条件优先级项目")
    g = _wake_goal(client, h_admin1, p["id"], [95, 5], [C_FW, C_WAKE98])
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        exps: list = []
        # 整体目标与误唤醒条件满足；唤醒率 96 未满足唤醒测试集条件 98 → 目标差距 0、条件差距 2/98
        first = _finish(db, goal, exps, 1, [95.0, 3.0], {
            "误唤醒测试集B": {"false_wake_count": 3}, "唤醒测试集A": {"wake_rate": 96.0},
        })
        assert first.result == "刷新最佳"
        k1 = sim.rank_key(goal, [95.0, 3.0], first.test_metrics)
        assert k1[0] == 0.0 and k1[1] > 0.0
        # 唤醒率更高（99）但误唤醒测试集条件未满足（8 > 5）→ 约束差距 0.6，不能压过条件满足者
        blocked = _finish(db, goal, exps, 2, [99.0, 3.0], {
            "误唤醒测试集B": {"false_wake_count": 8}, "唤醒测试集A": {"wake_rate": 99.0},
        })
        assert blocked.result == "未超越"
        assert sim.rank_key(goal, [99.0, 3.0], blocked.test_metrics)[0] == 0.6
        # 误唤醒达标后，唤醒率条件满足（99 ≥ 98）→ 刷新最佳
        better = _finish(db, goal, exps, 3, [95.0, 3.0], {
            "误唤醒测试集B": {"false_wake_count": 3}, "唤醒测试集A": {"wake_rate": 99.0},
        })
        assert better.result == "刷新最佳"
        assert goal.top == 3
        # 同为误唤醒达标，唤醒率 97 未满足唤醒条件 98 → 未超越
        worse_cond = _finish(db, goal, exps, 4, [95.0, 3.0], {
            "误唤醒测试集B": {"false_wake_count": 3}, "唤醒测试集A": {"wake_rate": 97.0},
        })
        assert worse_cond.result == "未超越"
        assert goal.top == 3
        db.rollback()


def test_fits_requires_all_targets_and_conditions_and_finishes_goal(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="达标收尾项目")
    g = _wake_goal(client, h_admin1, p["id"], [95, 5], [C_WAKE, C_FW])
    tm_ok = {"唤醒测试集A": {"wake_rate": 96.0}, "误唤醒测试集B": {"false_wake_count": 3}}
    tm_bad_fw = {"唤醒测试集A": {"wake_rate": 96.0}, "误唤醒测试集B": {"false_wake_count": 9}}
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        assert sim.fits(goal, [96.0, 3.0], tm_ok) is True
        assert sim.fits(goal, [99.0, 3.0], tm_bad_fw) is False
        assert sim.fits(goal, [90.0, 3.0], tm_ok) is False
        exps: list = []
        exp = _finish(db, goal, exps, 1, [96.0, 3.0], tm_ok)
        assert exp.result == "刷新最佳"
        assert goal.state == "达标收尾"
        db.rollback()


def test_non_wake_rank_key_and_refresh_unchanged(client, h_admin1, app):
    legacy = create_project(client, h_admin1, name="旧指标项目")
    lg = create_goal(client, h_admin1, legacy["id"], name="旧目标", target=[96, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, lg["id"])
        v1 = [97.0, 90.0, 14.0]
        assert sim.rank_key(goal, v1) == (sim.score(goal, v1),)
        assert sim.rank_key(goal, v1, baseline=True) == (sim.score(goal, v1),)
        exps: list = []
        first = _finish(db, goal, exps, 1, v1, None)
        assert first.result == "刷新最佳"
        worse = _finish(db, goal, exps, 2, [92.0, 90.0, 14.0], None)
        assert worse.result == "未超越"
        same = _finish(db, goal, exps, 3, v1, None)
        assert same.result == "持平"
        assert goal.top == 1 and goal.best == v1

    asr = create_project(client, h_admin1, name="ASR 项目", task="ASR 语音识别", tests=[])
    ag = create_goal(client, h_admin1, asr["id"], name="ASR 目标", target=[10, None, None, None, None, None], tests=[["基准测试集", "/data/test"]], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, ag["id"])
        v = [8.0, 5.0, 0.5, 6.0, 0.1, 3.0]
        assert sim.rank_key(goal, v) == (sim.score(goal, v),)
        assert sim.rank_key(goal, v, baseline=True) == (sim.score(goal, v),)
        assert optimization_hint(goal) is None


# ---------------------------------------------------------------- 上下文优化策略
def test_optimization_hint_in_contexts_only_for_wake(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="提示项目")
    g = _wake_goal(client, h_admin1, p["id"], [95, 5], [C_WAKE, C_FW])
    legacy = create_project(client, h_admin1, name="提示旧项目")
    lg = create_goal(client, h_admin1, legacy["id"], name="旧目标", target=[96, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        assert optimization_hint(goal) == WAKE_OPTIMIZATION_HINT
        ctx = sim.task_prompt_context(goal, 1, 1, 0, "CPU", goal.dataset, False)
        assert ctx["优化策略"] == WAKE_OPTIMIZATION_HINT
        plan_ctx = agent_svc._plan_context(db, goal)
        assert plan_ctx["优化策略"] == WAKE_OPTIMIZATION_HINT
        cctx, _scope = coordinator._build_context(db, goal, goal.project.owner_id)
        assert cctx["目标"]["优化策略"] == WAKE_OPTIMIZATION_HINT
        summary = coordinator._offline_summary(cctx)
        assert "优化策略：" + WAKE_OPTIMIZATION_HINT in summary

        legacy_goal = db.get(Goal, lg["id"])
        assert optimization_hint(legacy_goal) is None
        lctx = sim.task_prompt_context(legacy_goal, 1, 1, 0, "CPU", legacy_goal.dataset, False)
        assert "优化策略" not in lctx
        lplan = agent_svc._plan_context(db, legacy_goal)
        assert "优化策略" not in lplan
        lcctx, _lscope = coordinator._build_context(db, legacy_goal, legacy_goal.project.owner_id)
        assert "优化策略" not in lcctx["目标"]
        assert "优化策略：" not in coordinator._offline_summary(lcctx)
