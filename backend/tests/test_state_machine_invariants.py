"""状态机不变量：随机操作序列（并发调整 / 冻结 / 指导 / tick 推进）后状态始终自洽。"""
import random

from sqlalchemy import select

from app.models import Experiment, Goal
from app.services.goals import run_tick
from tests.conftest import configure_agent, create_goal, create_project


def _invariants(app, gid: int) -> list[str]:
    problems: list[str] = []
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        exps = db.scalars(
            select(Experiment).where(Experiment.goal_id == gid).order_by(Experiment.serial)
        ).all()
        serials = [e.serial for e in exps]
        if len(serials) != len(set(serials)):
            problems.append(f"serial 重复: {serials}")
        if serials and sorted(serials) != list(range(1, len(serials) + 1)):
            problems.append(f"serial 不连续: {serials[:10]}")
        if goal.serial != len(exps):
            problems.append(f"goal.serial={goal.serial} 与实验数 {len(exps)} 不一致")
        running = [e for e in exps if e.state == "running"]
        # 设计口径：缩减并发不打断已运行实验，所以运行中实验数可能暂时超过新并发；只约束槽位占用本身
        slots = [e.slot for e in running if e.slot is not None]
        if len(slots) != len(set(slots)):
            problems.append(f"运行中实验重复占用槽位: {slots}")
        if any((e.slot or 0) < 1 for e in running):
            problems.append(f"运行中实验槽位越界: {[(e.serial, e.slot) for e in running]}")
        if goal.slots and any((e.slot or 0) > len(goal.slots) for e in running):
            problems.append(f"运行中实验槽位超出已有槽位: {[(e.serial, e.slot) for e in running]} (slots={goal.slots})")
        if goal.top:
            top = next((e for e in exps if e.serial == goal.top), None)
            if top is None:
                problems.append(f"goal.top={goal.top} 指向不存在的实验")
            elif top.state != "completed":
                problems.append(f"goal.top={goal.top} 实验 state={top.state}")
            elif goal.best and top.metrics and [float(x) for x in goal.best if x is not None] != [float(x) for x in top.metrics if x is not None]:
                # goal.best 可能因取整与实验指标存在细微差异，只对明显不等报警
                if abs(float(goal.best[0]) - float(top.metrics[0])) > 1e-6:
                    problems.append(f"goal.best[0]={goal.best[0]} 与 top 实验指标 {top.metrics[0]} 不一致")
    return problems


def test_random_goal_operations_keep_invariants(client, app, h_admin1):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="随机状态项目")
    goal = create_goal(client, h_admin1, project["id"], name="随机状态目标", target=[99.9, None, None], concurrency=2)
    gid = goal["id"]
    assert client.post(f"/api/v1/goals/{gid}/start", headers=h_admin1).status_code == 200
    rng = random.Random(20261228)
    for step in range(24):
        with app.state.session_factory() as db:
            run_tick(db, settings=app.state.settings, transport=None)
            db.commit()
        op = rng.choice(["tick", "concurrency", "freeze", "unfreeze", "guidance", "intervene_resume"])
        if op == "concurrency":
            with app.state.session_factory() as db:
                g = db.get(Goal, gid)
                n_slots = len(g.slots) if g.slots else int(g.n or 1)
            target_n = max(1, min(4, n_slots + rng.choice([-1, 1])))
            r = client.patch(f"/api/v1/goals/{gid}/concurrency", headers=h_admin1, json={"n": target_n})
            assert r.status_code in (200, 409, 422), r.text
        elif op in ("freeze", "unfreeze"):
            with app.state.session_factory() as db:
                g = db.get(Goal, gid)
                n_slots = len(g.slots) if g.slots else int(g.n or 1)
            slot = rng.randint(1, max(n_slots, 1))
            r = client.post(f"/api/v1/goals/{gid}/slots/{slot}/{op}", headers=h_admin1, json={"reason": "随机冻结"})
            assert r.status_code in (200, 409), r.text
        elif op == "guidance":
            r = client.post(f"/api/v1/goals/{gid}/interventions", headers=h_admin1,
                            json={"action": "guidance", "guide": f"第 {step} 步人工指导"})
            assert r.status_code in (200, 409), r.text
        problems = _invariants(app, gid)
        assert not problems, f"第 {step} 步（{op}）后不变量被破坏：\n" + "\n".join(problems)
