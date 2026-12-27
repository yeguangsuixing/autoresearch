"""并发竞态：多线程同时写计划版本必须单调唯一；同目标并发控制操作不产生重复/乱序状态。"""
import threading

from sqlalchemy import select

from app.models import AgentRun, User
from app.services.coordinator_tools import execute
from tests.conftest import configure_agent, create_goal, create_project


def _me(client, headers):
    return client.get("/api/v1/auth/me", headers=headers).json()["id"]


def test_concurrent_write_plan_versions_are_unique_and_monotonic(client, app, h_admin1):
    """4 个线程同时 write_plan：版本号必须唯一且连续（回归：并发下全写成 v1）。"""
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="并发计划项目")
    goal = create_goal(client, h_admin1, project["id"], name="并发计划目标", target=[99.9, None, None], concurrency=1)
    gid = goal["id"]
    uid = _me(client, h_admin1)
    results: list[tuple] = []
    barrier = threading.Barrier(4)

    def worker(i: int) -> None:
        with app.state.session_factory() as db:
            user = db.get(User, uid)
            barrier.wait()
            ok, msg, data = execute(db, user, gid, "write_plan", {
                "purpose": f"并发写计划 {i}", "summary": f"并发计划 {i}",
                "ideas": [{"title": f"方向 {i}", "change": "x"}],
            })
            results.append((i, ok, msg))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(results) == 4 and all(ok for _, ok, _ in results), results
    with app.state.session_factory() as db:
        rows = db.scalars(select(AgentRun).where(AgentRun.goal_id == gid).order_by(AgentRun.id)).all()
        versions = [r.plan_version for r in rows]
    assert versions == [1, 2, 3, 4], versions
    hist = client.get(f"/api/v1/goals/{gid}/plans", headers=h_admin1).json()
    assert hist["total"] == 4 and hist["latest_version"] == 4
    assert sorted(it["plan_version"] for it in hist["items"]) == [1, 2, 3, 4]


def test_concurrent_concurrency_patch_keeps_slots_consistent(client, app, h_admin1):
    """并发 PATCH 并发数：最终 n 与 slots 一致，不出现丢更新导致的不一致。"""
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="并发槽位项目")
    goal = create_goal(client, h_admin1, project["id"], name="并发槽位目标", target=[99.9, None, None], concurrency=2)
    gid = goal["id"]
    barrier = threading.Barrier(4)
    codes: list[int] = []

    def worker(n: int) -> None:
        barrier.wait()
        r = client.patch(f"/api/v1/goals/{gid}/concurrency", headers=h_admin1, json={"n": n})
        codes.append(r.status_code)

    threads = [threading.Thread(target=worker, args=(n,)) for n in (1, 2, 3, 4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(c == 200 for c in codes), codes
    detail = client.get(f"/api/v1/goals/{gid}", headers=h_admin1).json()
    assert detail["n"] in (1, 2, 3, 4)
    if detail["slots"] is not None:
        assert len(detail["slots"]) == detail["n"]
