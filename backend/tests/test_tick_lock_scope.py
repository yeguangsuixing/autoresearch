"""调度 tick 锁范围：慢 SSH/模型不在 goal_lock 内，假设账本写入不等待调度锁。"""
import json
import threading
import time

from app.db.base import utcnow
from app.models import Experiment, Goal, User
from app.services import coordinator_tools, remote_exec
from app.services.goals import run_tick
from app.services.locks import goal_lock
from tests.conftest import create_goal, create_project
from tests.test_coordinator_stop import _me


def test_add_hypothesis_does_not_wait_for_goal_lock(client, h_admin1, app):
    project = create_project(client, h_admin1, name="假设不等锁项目")
    goal = create_goal(client, h_admin1, project["id"], name="假设不等锁目标", target=[99.9, None, None], concurrency=1)
    gid = goal["id"]
    with app.state.session_factory() as db:
        user_id = db.get(User, _me(client, h_admin1)["id"]).id

    acquired = threading.Event()
    release = threading.Event()

    def holder():
        with goal_lock:
            acquired.set()
            release.wait(5)

    t = threading.Thread(target=holder, daemon=True)
    t.start()
    assert acquired.wait(2)
    try:
        with app.state.session_factory() as db:
            user = db.get(User, user_id)
            started = time.monotonic()
            ok, msg, body = coordinator_tools.execute(
                db, user, gid, "add_hypothesis",
                {"purpose": "登记假设", "statement": "登记假设不应等待调度锁", "rationale": "并发验证"},
            )
            elapsed = time.monotonic() - started
        assert ok, msg
        assert json.loads(body)["code"] == "H1"
        assert elapsed < 0.25, f"登记假设等待了 goal_lock：{elapsed:.3f}s"
    finally:
        release.set()
        t.join(2)


def test_run_tick_releases_goal_lock_during_remote_poll(client, h_admin1, app, monkeypatch):
    project = create_project(client, h_admin1, name="轮询锁范围项目")
    goal = create_goal(client, h_admin1, project["id"], name="轮询锁范围目标", target=[99.9, None, None], concurrency=1)
    gid = goal["id"]
    r = client.post("/api/v1/training-envs", headers=h_admin1, json={
        "name": "训练机", "host": "10.0.0.5", "port": 22, "username": "trainer",
        "auth_type": "password", "password": "pw", "remote_root": "/data/orbit",
        "reference_dir": "/data/ref",
    })
    assert r.status_code == 200, r.text
    env_id = r.json()["id"]
    with app.state.session_factory() as db:
        g = db.get(Goal, gid)
        g.state = "已暂停"  # 暂停也会轮询在途真实实验，但不会补派
        exp = Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=1, kind=0, parent=0, refs_list=[], slot=1,
            device="CPU", dataset=json.loads(json.dumps(g.dataset)), tests=json.loads(json.dumps(g.tests)),
            prompt_snapshot="", warm=False, state="running", t=0, length=100, env_id=env_id,
            remote_dir=f"/data/orbit/p{project['id']}/g{gid}/exp-000001",
            remote_status="running", remote_started_at=utcnow(), launch_state="submitted",
        )
        db.add(exp)
        g.serial = 1
        db.commit()

    poll_started = threading.Event()
    release_poll = threading.Event()

    def fake_poll_goal(*args, **kwargs):
        poll_started.set()
        release_poll.wait(3)
        return False

    monkeypatch.setattr(remote_exec, "poll_goal", fake_poll_goal)
    errors = []

    def tick_worker():
        try:
            with app.state.session_factory() as db:
                run_tick(db, settings=app.state.settings, transport=None)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    t = threading.Thread(target=tick_worker, daemon=True)
    t.start()
    try:
        assert poll_started.wait(2), "tick 未进入远端轮询"
        started = time.monotonic()
        acquired = goal_lock.acquire(timeout=0.5)
        elapsed = time.monotonic() - started
        if acquired:
            goal_lock.release()
        assert acquired, "远端轮询期间 goal_lock 一直被占用"
        assert elapsed < 0.2, f"轮询期间获取 goal_lock 耗时 {elapsed:.3f}s"
    finally:
        release_poll.set()
        t.join(3)
    assert not errors, errors
