"""历史目标（已终止 / 已达成 / 已修订）增减槽位：所有者可调、仅记录通知、冻结遗留不阻止、归档只读、权限不变。"""

from __future__ import annotations

from sqlalchemy import select

from app.models import CoordinatorNotice, Experiment, Goal, TrainingEnv
from tests.conftest import create_goal, create_project

GPU_PROBE = {
    "gpus": [
        "GPU 0: NVIDIA A100-SXM4-80GB (UUID: GPU-aaa)",
        "GPU 1: NVIDIA H100 PCIe (UUID: GPU-bbb)",
    ],
    "cpu_count": 16,
}


def _patch(client, headers, goal_id, body):
    return client.patch(f"/api/v1/goals/{goal_id}/concurrency", headers=headers, json=body)


def _detail(client, headers, goal_id):
    r = client.get(f"/api/v1/goals/{goal_id}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _make_env(client, headers, app, *, max_parallel=6, probe=GPU_PROBE):
    payload = {
        "name": "A100 训练机", "host": "10.0.0.5", "port": 22, "username": "trainer",
        "auth_type": "password", "password": "pw", "remote_root": "/data/orbit",
        "reference_dir": "/data/ref", "max_parallel": max_parallel,
    }
    r = client.post("/api/v1/training-envs", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    env_id = r.json()["id"]
    with app.state.session_factory() as db:
        env = db.get(TrainingEnv, env_id)
        env.last_probe = probe
        env.last_status = "ok"
        db.commit()
    return env_id


def _set_state(app, goal_id, state):
    with app.state.session_factory() as db:
        db.get(Goal, goal_id).state = state
        db.commit()


def _slot_notices(app, goal_id):
    with app.state.session_factory() as db:
        rows = list(db.scalars(
            select(CoordinatorNotice).where(CoordinatorNotice.goal_id == goal_id)
            .order_by(CoordinatorNotice.id)
        ).all())
    return [n for n in rows if "【槽位调整】" in (n.text or "")]


def test_history_goal_owner_can_add_named_device_and_remove_slot(client, h_admin1, app):
    project = create_project(client, h_admin1, name="历史槽位项目")
    env_id = _make_env(client, h_admin1, app)
    r = client.put(f"/api/v1/projects/{project['id']}/training-env", headers=h_admin1, json={"env_id": env_id})
    assert r.status_code == 200, r.text
    g = create_goal(client, h_admin1, project["id"], name="历史槽位目标", slots=["GPU 0"])
    for state in ("已终止", "已达成", "已修订"):
        _set_state(app, g["id"], state)
        r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 1"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["state"] == state and body["slots"] == ["GPU 0", "GPU 1"] and body["n"] == 2
        assert body["live_count"] == 0
        r = _patch(client, h_admin1, g["id"], {"delta": -1})
        assert r.status_code == 200, r.text
        assert r.json()["slots"] == ["GPU 0"] and r.json()["n"] == 1
    # 每次变化都写【槽位调整】通知，历史目标一律「仅记录」（不排队、不触发协调者派发）
    slot_notices = _slot_notices(app, g["id"])
    assert len(slot_notices) == 6
    assert all(n.state == "仅记录" for n in slot_notices)
    # slot_options 仍返回 CPU + 已探测 GPU，供前端下拉选择
    d = _detail(client, h_admin1, g["id"])
    assert [o["device"] for o in d["slot_options"]] == ["CPU", "GPU 0", "GPU 1"]
    assert d["state"] == "已修订" and d["slots"] == ["GPU 0"]


def test_history_goal_frozen_slots_leftover_allowed(client, h_admin1, app):
    p = create_project(client, h_admin1, name="历史冻结项目")
    g = create_goal(client, h_admin1, p["id"], name="历史冻结目标", slots=["GPU 0", "GPU 1"])
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.state = "已终止"
        goal.held = [2]
        db.commit()
    # 历史目标：冻结遗留不阻止减少（可移除末尾的冻结槽位）
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    assert r.json()["slots"] == ["GPU 0"] and r.json()["n"] == 1
    # 仍可增加
    r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 0"})
    assert r.status_code == 200, r.text
    assert r.json()["slots"] == ["GPU 0", "GPU 0"] and r.json()["n"] == 2
    # 研究中目标有冻结槽位时：可增加 / 减少非冻结末尾槽位，冻结槽位保留
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.state = "研究中"
        goal.held = [1]
        db.commit()
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    assert r.json()["n"] == 3 and r.json()["held"] == [1]
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    assert r.json()["n"] == 2 and r.json()["held"] == [1]
    # 研究中目标末尾槽位 2 被冻结时，减少仍可移除最大未冻结槽位 1，冻结槽位压缩重编号
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.held = [2]
        db.commit()
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    assert r.json()["n"] == 1 and r.json()["slots"] == ["GPU 0"] and r.json()["held"] == [1]

    # 历史目标（已终止）带冻结遗留：从末尾裁剪，不因冻结拒绝，held 遗留不改写
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.state = "已终止"
        goal.slots = ["GPU 0", "GPU 1"]
        goal.n = 2
        goal.held = [2]
        db.commit()
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 1 and body["slots"] == ["GPU 0"] and body["held"] == [2]


def test_history_goal_live_experiment_still_blocks_removal(client, h_admin1, app):
    p = create_project(client, h_admin1, name="历史在途项目")
    g = create_goal(client, h_admin1, p["id"], name="历史在途目标", slots=["GPU 0", "CPU"])
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.state = "已终止"
        db.add(Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=goal.serial + 1, kind=0,
            slot=2, device="CPU", state="running", remote_status="运行中",
        ))
        db.commit()
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 409, r.text
    assert "槽位 2 上有运行中的实验" in r.json()["detail"]


def test_history_goal_permissions_shared_member_and_other_user_rejected(client, h_admin1, h_admin2, h_member1, app):
    p = create_project(client, h_admin1, name="历史权限项目")
    g = create_goal(client, h_admin1, p["id"], name="历史权限目标", concurrency=2)
    _set_state(app, g["id"], "已终止")
    # 同企业未共享 → 404；其他企业 → 404
    assert _patch(client, h_admin2, g["id"], {"delta": 1}).status_code == 404
    assert _patch(client, h_member1, g["id"], {"delta": 1}).status_code == 404
    # 共享后同企业成员可见但非所有者 → 403；其他企业用户仍 404
    r = client.patch(f"/api/v1/projects/{p['id']}/share", headers=h_admin1, json={"share": True})
    assert r.status_code == 200, r.text
    r = _patch(client, h_member1, g["id"], {"delta": 1})
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "仅项目创建者可执行此操作"
    assert _patch(client, h_admin2, g["id"], {"delta": 1}).status_code == 404
    assert _detail(client, h_admin1, g["id"])["n"] == 2
    assert _slot_notices(app, g["id"]) == []


def test_history_goal_cpu_only_concurrency_plain(client, h_admin1, app):
    p = create_project(client, h_admin1, name="历史 CPU 项目")
    g = create_goal(client, h_admin1, p["id"], name="历史 CPU 目标", concurrency=2)
    _set_state(app, g["id"], "已达成")
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    assert r.json()["n"] == 3 and r.json()["slots"] is None and r.json()["state"] == "已达成"
    notices = _slot_notices(app, g["id"])
    assert notices and notices[-1].state == "仅记录"


def test_history_goal_archived_readonly(client, h_admin1, app):
    p = create_project(client, h_admin1, name="历史归档项目")
    g = create_goal(client, h_admin1, p["id"], name="历史归档目标", slots=["GPU 0"])
    _set_state(app, g["id"], "已终止")
    r = client.post(f"/api/v1/goals/{g['id']}/archive", headers=h_admin1)
    assert r.status_code == 200, r.text and r.json()["archived"] is True
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "已归档目标只读保留，不能调整槽位或并发"
    assert _detail(client, h_admin1, g["id"])["n"] == 1
