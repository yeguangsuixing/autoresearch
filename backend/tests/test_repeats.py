"""重复实验组：派发分组与中位数判定。"""
from sqlalchemy import select

from app.models import Experiment, Goal, KnowledgeEntry
from app.services import sim
from tests.conftest import create_goal, create_project


def _project_goal(client, h_admin1, *, repeats: int, concurrency: int = 1):
    project = create_project(client, h_admin1, name="重复实验项目")
    goal = create_goal(client, h_admin1, project["id"], name="重复实验目标", concurrency=concurrency, repeats=repeats)
    return project, goal


def test_repeat_total_clamps_to_range(app):
    goal = Goal(firm_id=1, name="x", target=[], repeats=None)
    assert sim.repeat_total(goal) == 1
    goal.repeats = 0
    assert sim.repeat_total(goal) == 1
    goal.repeats = 9
    assert sim.repeat_total(goal) == 5
    goal.repeats = 3
    assert sim.repeat_total(goal) == 3


def test_dispatch_creates_group_of_repeats(client, h_admin1, app):
    project, goal_dto = _project_goal(client, h_admin1, repeats=3, concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        goal.state = "研究中"
        db.commit()
        for _ in range(3):
            sim.fill_goal(db, goal, settings=None)
            db.commit()
            # 重复组按槽位串行派发：上一次结束后才派下一次（这里直接标记完成以推进）
            running = db.scalars(
                select(Experiment).where(Experiment.goal_id == goal.id, Experiment.state == "running")
            ).all()
            for e in running:
                e.state = "completed"
            db.commit()
        exps = db.scalars(
            select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)
        ).all()
        assert len(exps) == 3
        groups = {e.group_serial for e in exps}
        assert len(groups) == 1 and None not in groups
        assert [e.repeat_index for e in exps] == [0, 1, 2]


def test_single_repeat_keeps_legacy_behaviour(client, h_admin1, app):
    project, goal_dto = _project_goal(client, h_admin1, repeats=1, concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        goal.state = "研究中"
        db.commit()
        sim.fill_goal(db, goal, settings=None)
        db.commit()
        exp = db.scalar(select(Experiment).where(Experiment.goal_id == goal.id))
        assert exp.group_serial is None and exp.repeat_index is None


def _seed_group(db, goal: Goal, metrics_list, states=None, serialize=100):
    """构造一组同组实验（已完成），返回成员列表。"""
    members = []
    for i, metrics in enumerate(metrics_list):
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=serialize + i, kind=0, parent=0,
            refs_list=[], slot=1, device="CPU", dataset={}, tests=[], prompt_snapshot="",
            state=(states[i] if states else "completed"), t=10, length=10,
            group_serial=serialize, repeat_index=i, metrics=metrics, result="未超越",
        )
        db.add(exp)
        members.append(exp)
    db.flush()
    return members


def test_median_verdict_promotes_group(client, h_admin1, app):
    project, goal_dto = _project_goal(client, h_admin1, repeats=3, concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        goal.best = [90.0, 80.0, 100.0]
        goal.top = 0
        goal.serial = 102  # 组内 3 次均已派发
        members = _seed_group(db, goal, [[92.0, 81.0, 50.0], [96.0, 85.0, 40.0], [94.0, 83.0, 45.0]])
        db.commit()

        assert sim.settle_repeat_group(db, goal, 100) is True
        db.commit()
        for m in members:
            db.refresh(m)
            assert m.result == "刷新最佳（中位）"
        # 中位数：准确率 94 / F1 83 / 延迟 45
        assert goal.best[0] == 94.0 and goal.best[1] == 83.0 and goal.best[2] == 45.0
        assert goal.top == 100
        entries = db.scalars(select(KnowledgeEntry).where(KnowledgeEntry.goal_id == goal.id)).all()
        assert len(entries) == 1 and "中位数" in entries[0].content
        # 幂等：再次结算不重复判定
        assert sim.settle_repeat_group(db, goal, 100) is False


def test_partial_group_does_not_promote(client, h_admin1, app):
    project, goal_dto = _project_goal(client, h_admin1, repeats=3, concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        goal.best = [90.0, 80.0, 100.0]
        goal.top = 0
        goal.serial = 202
        members = _seed_group(
            db, goal, [[99.0, 90.0, 30.0], None, [98.0, 89.0, 31.0]],
            states=["completed", "failed", "completed"], serialize=200,
        )
        db.commit()

        assert sim.settle_repeat_group(db, goal, 200) is True
        db.commit()
        ok = [m for m in members if m.metrics]
        for m in ok:
            db.refresh(m)
            assert "部分完成（2/3）" in m.result
        assert goal.best[0] == 90.0  # 未刷新最佳


def test_group_not_settled_before_all_repeats_dispatched(client, h_admin1, app):
    """串行派发下，第一次完成时后两次还没派发，不能按「部分完成」提前结算。"""
    project, goal_dto = _project_goal(client, h_admin1, repeats=3, concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        goal.state = "研究中"
        goal.serial = 1  # 只派发了第 1 次
        members = _seed_group(db, goal, [[92.0, 81.0, 50.0]], serialize=1)
        db.commit()
        assert sim.settle_repeat_group(db, goal, 1) is False
        for m in members:
            db.refresh(m)
            assert m.result == "未超越"  # 保持原值，未被提前改写
