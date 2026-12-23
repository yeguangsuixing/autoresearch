import asyncio

import pytest
from sqlalchemy import select

from app.core.events import EventBus


@pytest.fixture(autouse=True)
def _clear_storage_scan_cache():
    """存储扫描有 60 秒缓存；用例间造文件后必须失效，否则读到上一例的结果。"""
    from app.services.storage import invalidate_firm_cache

    invalidate_firm_cache()
    yield
    invalidate_firm_cache()


def test_storage_permissions_and_no_fake_capacity(client, h_admin1, h_member1, h_admin2):
    r = client.get("/api/v1/storage", headers=h_admin1)
    assert r.status_code == 200
    d = r.json()
    # 真实磁盘采集：容量/占用来自 WORKSPACE_DIR 所在分区，不再返回写死的模拟值
    assert isinstance(d["capacity_gb"], (int, float)) and d["capacity_gb"] > 0
    assert isinstance(d["used_gb"], (int, float)) and d["used_gb"] >= 0
    assert d["reclaimable_gb"] == 0.0 and d["reclaimable_files"] == 0
    assert d["protected_gb"] == 0.0 and d["protected_checkpoints"] == 0
    assert d["simulated"] is False and "WORKSPACE_DIR" in d["note"]
    assert d["auto"] is False and d["can_manage"] is True
    assert "cleanup" not in d["available_actions"]
    d2 = client.get("/api/v1/storage", headers=h_admin2).json()
    assert isinstance(d2["capacity_gb"], (int, float)) and d2["firm_id"] != d["firm_id"]
    m = client.get("/api/v1/storage", headers=h_member1).json()
    assert m["can_manage"] is False
    assert client.post("/api/v1/storage/actions", headers=h_member1, json={"action": "grow"}).status_code == 403
    assert client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "unknown"}).status_code == 422
    d = client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "toggle_lock"}).json()
    assert d["locked"] is True
    d = client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "toggle_auto"}).json()
    assert d["auto"] is True and isinstance(d["used_gb"], (int, float))
    # 本机磁盘不支持在线扩容
    grow = client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "grow"})
    assert grow.status_code == 409 and "扩容" in grow.json()["detail"]
    # 解锁后没有可回收文件也应给出明确提示
    client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "toggle_lock"})
    cleanup = client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "cleanup"})
    assert cleanup.status_code == 409 and "没有可回收" in cleanup.json()["detail"]
    d = client.get("/api/v1/storage", headers=h_admin1).json()
    assert isinstance(d["used_gb"], (int, float)) and d["locked"] is False and d["auto"] is True


def test_storage_protection_only_counts_real_checkpoints(client, h_admin1, h_member1, h_admin2, app):
    from app.models import Checkpoint, Experiment, Goal
    from tests.conftest import create_goal, create_project

    project = create_project(client, h_admin1, name="存储真实统计项目")
    goal_dto = create_goal(client, h_admin1, project["id"], name="存储真实统计目标", concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        sim_exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, parent=0, refs_list=[], slot=1,
            device="CPU", dataset={}, tests=[], prompt_snapshot="", warm=False, state="completed",
            t=10, length=10, env_id=None,
        )
        real_exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=2, kind=0, parent=1, refs_list=[], slot=1,
            device="CPU", dataset={}, tests=[], prompt_snapshot="", warm=False, state="completed",
            t=10, length=10, env_id=999999,
        )
        real_warm = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=3, kind=0, parent=2, refs_list=[], slot=1,
            device="CPU", dataset={}, tests=[], prompt_snapshot="", warm=True, state="completed",
            t=10, length=10, env_id=999999,
        )
        db.add_all([sim_exp, real_exp, real_warm])
        db.flush()
        # 模拟实验的假 Checkpoint 不计入；真实实验的受保护 Checkpoint 计入；未受保护不计入
        db.add_all([
            Checkpoint(firm_id=goal.firm_id, experiment_id=sim_exp.id, path="/runs/sim/best.pt", size_mb=512.0, protected=True),
            Checkpoint(firm_id=goal.firm_id, experiment_id=real_exp.id, path="/remote/exp-2/best.pt", size_mb=256.0, protected=True),
            Checkpoint(firm_id=goal.firm_id, experiment_id=real_exp.id, path="/remote/exp-2/last.pt", size_mb=1024.0, protected=False),
        ])
        db.commit()
    d = client.get("/api/v1/storage", headers=h_admin1).json()
    assert d["protected_checkpoints"] == 1
    assert d["protected_gb"] == 0.25
    assert d["protected_sources"] == 1 and d["reuse_count"] == 1
    row = next(p for p in d["protection"] if p["goal_id"] == goal_dto["id"])
    assert row["protected_sources"] == 1 and row["reuse_count"] == 1
    assert row["protected_checkpoints"] == 1 and row["protected_gb"] == 0.25
    # 其他企业看不到该企业的受保护 Checkpoint
    d2 = client.get("/api/v1/storage", headers=h_admin2).json()
    assert d2["protected_checkpoints"] == 0 and d2["protected_gb"] == 0.0
    m = client.get("/api/v1/storage", headers=h_member1).json()
    assert m["protected_checkpoints"] == 1 and m["can_manage"] is False


def test_admin_firm_and_user_management(client, h_admin1, h_member1, h_admin2, h_platform, app):
    assert client.get("/api/v1/admin/firms", headers=h_admin1).status_code == 403
    assert client.get("/api/v1/admin/users", headers=h_member1).status_code == 403
    assert client.post("/api/v1/admin/users", headers=h_member1, json={"name": "非法", "email": "x@test.local"}).status_code == 403
    firms = client.get("/api/v1/admin/firms", headers=h_platform).json()["firms"]
    assert len(firms) == 2 and {f["name"] for f in firms} == {"星河智能", "云川声学"}
    # 平台视角也走真实采集：容量为数字、占用为各企业工作区实算
    assert all(isinstance(f["capacity_gb"], (int, float)) and f["capacity_gb"] > 0 for f in firms)
    assert all(isinstance(f["used_gb"], (int, float)) for f in firms)
    r = client.post("/api/v1/admin/firms", headers=h_platform, json={"name": "未来声学", "admin_name": "王五", "admin_email": "wang@future.test"})
    assert r.status_code == 200
    assert r.json()["name"] == "未来声学"
    assert client.post("/api/v1/admin/firms", headers=h_platform, json={"name": "重复", "admin_name": "x", "admin_email": "wang@future.test"}).status_code == 409
    assert client.post("/api/v1/admin/firms", headers=h_platform, json={"name": "", "admin_name": "", "admin_email": ""}).status_code == 422
    new_admin = client.post("/api/v1/auth/login", json={"email": "wang@future.test", "password": "orbit123"}).json()["token"]
    nh = {"Authorization": "Bearer " + new_admin}
    assert client.get("/api/v1/auth/me", headers=nh).json()["firm_name"] == "未来声学"
    assert isinstance(client.get("/api/v1/storage", headers=nh).json()["used_gb"], (int, float))
    users = client.get("/api/v1/admin/users", headers=h_admin1).json()["users"]
    assert len(users) == 2 and all(u["firm_id"] == 1 for u in users)
    r = client.post("/api/v1/admin/users", headers=h_admin1, json={"name": "新成员", "email": "new@xinghe.test"})
    assert r.status_code == 200 and r.json()["role"] == "member" and r.json()["firm_id"] == 1
    assert client.post("/api/v1/admin/users", headers=h_admin1, json={"name": "重复", "email": "new@xinghe.test"}).status_code == 409
    assert client.post("/api/v1/admin/users", headers=h_admin1, json={"name": "", "email": "bad"}).status_code == 422
    login_new = client.post("/api/v1/auth/login", json={"email": "new@xinghe.test", "password": "orbit123"})
    assert login_new.status_code == 200
    assert client.get("/api/v1/projects", headers={"Authorization": "Bearer " + login_new.json()["token"]}).json()["projects"] == []
    users_all = client.get("/api/v1/admin/users", headers=h_platform).json()["users"]
    assert len(users_all) >= 6
    assert client.post("/api/v1/admin/users", headers=h_platform, json={"name": "平台添加", "email": "p@future.test"}).status_code == 422
    r = client.post("/api/v1/admin/users", headers=h_platform, json={"name": "平台添加", "email": "p@future.test", "firm_id": 3, "role": "firm_admin"})
    assert r.status_code == 200 and r.json()["role"] == "firm_admin"
    logs = client.get("/api/v1/admin/audit", headers=h_admin1)
    assert logs.status_code == 200
    actions = {x["action"] for x in logs.json()["logs"]}
    assert "user.create" in actions or "storage.toggle_auto" in actions
    assert client.get("/api/v1/admin/audit", headers=h_member1).status_code == 403


def test_sse_requires_valid_token(client, h_admin1):
    assert client.get("/api/v1/events/stream").status_code == 422
    assert client.get("/api/v1/events/stream?token=bad").status_code == 401


def test_event_bus_publish_subscribe():
    async def run():
        bus = EventBus()
        q1 = bus.subscribe(1)
        q2 = bus.subscribe(2)
        assert bus.subscriber_count(1) == 1
        bus.publish(1, {"type": "goal.updated", "goal_id": 3})
        ev = await asyncio.wait_for(q1.get(), timeout=1)
        assert ev["goal_id"] == 3
        assert q2.empty()
        bus.unsubscribe(1, q1)
        assert bus.subscriber_count(1) == 0
        bus.publish(1, {"type": "noop"})

    asyncio.run(run())


def test_models_health_and_persistence(client, h_admin1):
    p = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    assert p["kind"] == "new"
    assert client.get(f"/api/v1/projects/chat-drafts/{p['id']}", headers=h_admin1).status_code == 200
    assert client.get("/api/v1/goals/99999", headers=h_admin1).status_code == 404


def test_storage_reclaim_and_cleanup_deletes_old_checkpoints(client, h_admin1, app):
    """真实接入：过期且未被保护的权重文件计入可回收量，手动清理会真正删除。"""
    import os
    import time
    from pathlib import Path

    from tests.conftest import create_project

    project = create_project(client, h_admin1, name="可回收项目")
    ws = Path(app.state.settings.workspace_dir) / f"p{project['id']}" / "g1" / "exp-000001" / "models"
    ws.mkdir(parents=True, exist_ok=True)
    target = ws / "old.pt"
    target.write_bytes(b"x" * 2048)
    old = time.time() - 30 * 86400
    os.utime(target, (old, old))

    d = client.get("/api/v1/storage", headers=h_admin1).json()
    assert d["reclaimable_files"] == 1 and d["reclaimable_bytes"] >= 2048
    assert "cleanup" in d["available_actions"]

    if d["locked"]:
        client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "toggle_lock"})

    res = client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "cleanup"})
    assert res.status_code == 200
    assert not target.exists()
    out = res.json()
    assert out["reclaimable_files"] == 0
    assert any("手动清理" in str(e) for e in out["events"])


def _seed_workspace_file(app, project_id: int, name: str, age_days: float, size: int = 4096):
    """在工作目录里造一个文件并设置修改时间（用于可回收量测试）。"""
    import os
    import time
    from pathlib import Path

    path = Path(app.state.settings.workspace_dir) / f"p{project_id}" / "g1" / "exp-000001" / "models" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    ts = time.time() - age_days * 86400
    os.utime(path, (ts, ts))
    return path


def test_storage_protected_checkpoint_not_reclaimable(client, h_admin1, app):
    """登记为受保护的真实 Checkpoint 即使过期也不能进入可回收量。"""
    from app.models import Checkpoint, Experiment, Goal
    from tests.conftest import create_goal, create_project

    project = create_project(client, h_admin1, name="受保护项目")
    goal_dto = create_goal(client, h_admin1, project["id"], name="受保护目标", concurrency=1)
    keep = _seed_workspace_file(app, project["id"], "keep.pt", age_days=30)

    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, parent=0, refs_list=[], slot=1,
            device="CPU", dataset={}, tests=[], prompt_snapshot="", warm=False, state="completed",
            t=10, length=10, env_id=1,
        )
        db.add(exp)
        db.flush()
        db.add(Checkpoint(
            firm_id=goal.firm_id, experiment_id=exp.id, path=str(keep), size_mb=4.0, protected=True,
        ))
        db.commit()

    d = client.get("/api/v1/storage", headers=h_admin1).json()
    assert d["protected_checkpoints"] == 1
    assert d["reclaimable_files"] == 0 and "cleanup" not in d["available_actions"]
    assert keep.exists()


def test_storage_recent_files_not_reclaimable(client, h_admin1, app):
    """未超过保留期（7 天）的中间文件不进入可回收量。"""
    from tests.conftest import create_project

    project = create_project(client, h_admin1, name="近期文件项目")
    fresh = _seed_workspace_file(app, project["id"], "fresh.pt", age_days=1)
    d = client.get("/api/v1/storage", headers=h_admin1).json()
    assert d["reclaimable_files"] == 0
    assert fresh.exists()


def test_storage_cleanup_refused_when_locked(client, h_admin1, app):
    """锁定中间文件时拒绝清理，文件保持原样。"""
    from tests.conftest import create_project

    project = create_project(client, h_admin1, name="锁定项目")
    stale = _seed_workspace_file(app, project["id"], "stale.pt", age_days=30)

    d = client.get("/api/v1/storage", headers=h_admin1).json()
    if not d["locked"]:
        client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "toggle_lock"})
    res = client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "cleanup"})
    assert res.status_code == 409 and "锁定" in res.json()["detail"]
    assert stale.exists()


def test_storage_delete_guard_blocks_paths_outside_workspace(app):
    """删除守卫：工作目录之外的文件一律拒绝删除。"""
    import tempfile
    from pathlib import Path

    from app.services.storage import _delete_file

    root = Path(app.state.settings.workspace_dir)
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(delete=False) as fh:
        outside = Path(fh.name)
    try:
        assert _delete_file(outside, root) is False
        assert outside.exists()
    finally:
        outside.unlink(missing_ok=True)


def test_storage_environments_split_local_and_remote(client, h_admin1, app):
    """存储按运行环境统计：本地一条，每个训练环境各一条；远端不可达时给出状态而不是报错。"""
    from app.models import TrainingEnv, User

    d = client.get("/api/v1/storage", headers=h_admin1).json()
    assert isinstance(d["environments"], list) and d["environments"]
    local = d["environments"][0]
    assert local["kind"] == "local" and local["status"] == "ok"
    assert isinstance(local["capacity_gb"], (int, float)) and local["capacity_gb"] > 0
    assert local["orbit_used_gb"] is not None and local["reclaimable_gb"] is not None

    with app.state.session_factory() as db:
        owner = db.scalar(select(User).where(User.email == "admin1@test.local"))
        env = TrainingEnv(
            owner_id=owner.id, name="离线训练机", host="127.0.0.1", port=1,
            username="root", remote_root="/data/orbit", reference_dir="/data/ref",
        )
        db.add(env)
        db.commit()
        env_id = env.id

    try:
        d2 = client.get("/api/v1/storage", headers=h_admin1).json()
        ids = [e["id"] for e in d2["environments"]]
        assert 0 in ids and env_id in ids
        remote = next(e for e in d2["environments"] if e["id"] == env_id)
        assert remote["kind"] == "remote" and remote["name"] == "离线训练机"
        # 连接被拒：状态标为不可达，容量为 None，不影响页面其它数据
        assert remote["status"] == "unreachable" and remote["capacity_gb"] is None
    finally:
        with app.state.session_factory() as db:
            row = db.get(TrainingEnv, env_id)
            if row is not None:
                db.delete(row)
                db.commit()


def test_storage_sampling_and_history(client, h_admin1, h_admin2, app):
    """每 15 分钟的采样落库，历史接口按环境返回趋势点，过期样本被清理。"""
    from datetime import timedelta

    from app.models import StorageSample
    from app.services import storage as storage_svc

    with app.state.session_factory() as db:
        created = storage_svc.collect_samples(db, app.state.settings)
        assert created >= 1
        rows = db.scalars(select(StorageSample).where(StorageSample.firm_id == 1)).all()
        assert rows and any(r.env_id == 0 for r in rows)

        # 造一条 40 天前的旧样本，prune 后应被删除
        stale = StorageSample(
            firm_id=1, env_id=0, capacity_gb=1.0, used_gb=0.5, free_gb=0.5,
            orbit_used_gb=0.0, protected_gb=0.0, reclaimable_gb=0.0,
            sampled_at=storage_svc.utcnow() - timedelta(days=40),
        ) if hasattr(storage_svc, "utcnow") else None
        if stale is None:
            from app.db.base import utcnow
            stale = StorageSample(
                firm_id=1, env_id=0, capacity_gb=1.0, used_gb=0.5, free_gb=0.5,
                orbit_used_gb=0.0, protected_gb=0.0, reclaimable_gb=0.0,
                sampled_at=utcnow() - timedelta(days=40),
            )
        db.add(stale)
        db.commit()
        assert storage_svc.prune_samples(db, app.state.settings) >= 1

    res = client.get("/api/v1/storage/history?env_id=0&hours=24", headers=h_admin1)
    assert res.status_code == 200
    body = res.json()
    assert body["env_id"] == 0 and body["hours"] == 24
    assert isinstance(body["points"], list) and body["points"]
    point = body["points"][0]
    assert set(point) >= {"at", "capacity_gb", "used_gb", "orbit_used_gb", "reclaimable_gb"}
    assert isinstance(point["capacity_gb"], (int, float))
    # 其他企业看不到本企业样本：清掉企业 2 自己的采样后再查
    with app.state.session_factory() as db:
        for row in db.scalars(select(StorageSample).where(StorageSample.firm_id == 2)).all():
            db.delete(row)
        db.commit()
    other = client.get("/api/v1/storage/history?env_id=0&hours=24", headers=h_admin2)
    assert other.status_code == 200 and other.json()["points"] == []
