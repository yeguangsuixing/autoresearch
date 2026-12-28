"""GPU 目标槽位增减（PATCH /goals/{id}/concurrency）：选卡、末尾移除、上限与状态校验，附带 CPU 并发不回归。"""

from __future__ import annotations

from sqlalchemy import select

from app.models import CoordinatorNotice, Experiment, Goal, Project, TrainingEnv
from tests.conftest import configure_agent, create_goal, create_project

GPU_PROBE = {
    "gpus": [
        "GPU 0: NVIDIA A100-SXM4-80GB (UUID: GPU-aaa)",
        "GPU 1: NVIDIA H100 PCIe (UUID: GPU-bbb)",
    ],
    "cpu_count": 16,
}

GPU3_PROBE = {
    "gpus": [
        "GPU 0: NVIDIA A100-SXM4-80GB (UUID: GPU-aaa)",
        "GPU 1: NVIDIA H100 PCIe (UUID: GPU-bbb)",
        "GPU 2: NVIDIA L40S (UUID: GPU-ccc)",
    ],
    "cpu_count": 16,
}


def _patch(client, headers, goal_id, body):
    return client.patch(f"/api/v1/goals/{goal_id}/concurrency", headers=headers, json=body)


def _detail(client, headers, goal_id):
    r = client.get(f"/api/v1/goals/{goal_id}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _make_env(client, headers, app, *, max_parallel=None, probe=None):
    payload = {
        "name": "A100 训练机", "host": "10.0.0.5", "port": 22, "username": "trainer",
        "auth_type": "password", "password": "pw", "remote_root": "/data/orbit",
        "reference_dir": "/data/ref", "max_parallel": max_parallel,
    }
    r = client.post("/api/v1/training-envs", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    env_id = r.json()["id"]
    if probe is not None:
        with app.state.session_factory() as db:
            env = db.get(TrainingEnv, env_id)
            env.last_probe = probe
            env.last_status = "ok"
            db.commit()
    return env_id


def _gpu_project(client, headers, app, *, slots, max_parallel=6, probe=GPU_PROBE, name="GPU 槽位项目"):
    """建一个绑定已探测 GPU 训练环境的项目，并创建一个（待开始）GPU 目标。"""
    project = create_project(client, headers, name=name)
    env_id = _make_env(client, headers, app, max_parallel=max_parallel, probe=probe)
    r = client.put(f"/api/v1/projects/{project['id']}/training-env", headers=headers, json={"env_id": env_id})
    assert r.status_code == 200, r.text
    goal = create_goal(client, headers, project["id"], name=name + "目标", slots=slots)
    return project, goal


def _set_state(app, goal_id, state):
    with app.state.session_factory() as db:
        db.get(Goal, goal_id).state = state
        db.commit()


def _set_env_max_parallel(app, project_id, value):
    """把项目绑定训练环境的 max_parallel 改成 value（模拟上限被下调）。"""
    with app.state.session_factory() as db:
        project = db.get(Project, project_id)
        env = db.get(TrainingEnv, project.env_id)
        env.max_parallel = value
        db.commit()


# ---------------------------------------------------------------- CPU：行为不回归
def test_cpu_concurrency_adjust_keeps_legacy_behaviour(client, h_admin1):
    p = create_project(client, h_admin1, name="CPU 并发项目")
    g = create_goal(client, h_admin1, p["id"], name="CPU 目标", concurrency=2)
    assert g["slots"] is None and g["n"] == 2

    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 3 and body["slots"] is None
    assert body["log"][0] == "调整并发 2 → 3"

    r = _patch(client, h_admin1, g["id"], {"n": 1})
    assert r.status_code == 200 and r.json()["n"] == 1
    assert r.json()["log"][0] == "调整并发 3 → 1"

    # 钳制到 1：无变化时不写日志
    r = _patch(client, h_admin1, g["id"], {"delta": -5})
    assert r.status_code == 200
    assert r.json()["n"] == 1 and r.json()["log"][0] == "调整并发 3 → 1"

    # 钳制到 50
    r = _patch(client, h_admin1, g["id"], {"n": 99})
    assert r.status_code == 200 and r.json()["n"] == 50


# ---------------------------------------------------------------- GPU：增加槽位
def test_gpu_add_prefers_unused_probed_gpu_then_least_used(client, h_admin1, app):
    _, g = _gpu_project(client, h_admin1, app, slots=["GPU 0"])
    assert g["n"] == 1 and g["slots"] == ["GPU 0"]
    assert g["max_concurrency"] == 12  # 统一槽位模型总上限 = cpu_max + slot_max（6 + 6）

    # 优先用已探测但未出现的 GPU 1
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["slots"] == ["GPU 0", "GPU 1"] and body["n"] == 2
    assert body["n"] == len(body["slots"])
    assert body["log"][0] == "调整槽位 1 → 2（新增 GPU 1）"

    # 探测到的 GPU 都出现过 → 补当前最少的卡（同次数按 slots 首次出现顺序）
    body = _patch(client, h_admin1, g["id"], {"delta": 1}).json()
    assert body["slots"] == ["GPU 0", "GPU 1", "GPU 0"] and body["n"] == 3
    assert body["log"][0] == "调整槽位 2 → 3（新增 GPU 0）"

    body = _patch(client, h_admin1, g["id"], {"n": 4}).json()
    assert body["slots"] == ["GPU 0", "GPU 1", "GPU 0", "GPU 1"] and body["n"] == 4
    assert body["log"][0] == "调整槽位 3 → 4（新增 GPU 1）"

    # 每卡槽位保持平衡
    usage = [d for d in body["device_usage"] if d["device"].startswith("GPU")]
    assert usage == [
        {"device": "GPU 0", "slots": 2, "running": 0},
        {"device": "GPU 1", "slots": 2, "running": 0},
    ]


# ---------------------------------------------------------------- GPU：减少槽位
def test_gpu_remove_last_slot_keeps_device_mapping(client, h_admin1, app):
    _, g = _gpu_project(client, h_admin1, app, slots=["GPU 0", "GPU 1", "GPU 1"])

    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["slots"] == ["GPU 0", "GPU 1"] and body["n"] == 2
    assert body["log"][0] == "调整槽位 3 → 2（移除 GPU 1）"

    # 已有槽位的设备与序号不变
    body = _patch(client, h_admin1, g["id"], {"n": 1}).json()
    assert body["slots"] == ["GPU 0"] and body["n"] == 1
    assert body["log"][0] == "调整槽位 2 → 1（移除 GPU 1）"

    # 至少保留 1 个槽位
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 422
    assert "至少保留 1 个槽位" in r.json()["detail"]
    d = _detail(client, h_admin1, g["id"])
    assert d["slots"] == ["GPU 0"] and d["n"] == 1


def test_gpu_sim_mode_repeats_device_label(client, h_admin1):
    """未绑定训练环境（模拟模式）时允许重复已有设备标签，不报「不能调整」。"""
    p = create_project(client, h_admin1, name="模拟 GPU 项目")
    g = create_goal(client, h_admin1, p["id"], name="模拟 GPU 目标", slots=["GPU 0"])
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["slots"] == ["GPU 0", "GPU 0"] and body["n"] == 2
    assert body["log"][0] == "调整槽位 1 → 2（新增 GPU 0）"
    assert body["max_concurrency"] == 100  # 模拟模式 cpu_max 50 + slot_max 50
    # 非法变化量仍是 422
    r = _patch(client, h_admin1, g["id"], {"delta": "x"})
    assert r.status_code == 422


# ---------------------------------------------------------------- GPU：拒绝路径
def test_gpu_remove_blocked_by_running_experiment(client, h_admin1):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="GPU 在途项目")
    g = create_goal(client, h_admin1, p["id"], name="GPU 在途目标", slots=["GPU 0", "GPU 1"])
    r = client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert [x["slot"] for x in r.json()["live"]] == [1, 2]

    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 409
    assert "槽位 2 上有运行中的实验" in r.json()["detail"]
    d = _detail(client, h_admin1, g["id"])
    assert d["slots"] == ["GPU 0", "GPU 1"] and d["n"] == 2 and len(d["live"]) == 2


def test_gpu_adjust_blocked_by_held_slot(client, h_admin1, app):
    """有冻结槽位时：增加允许（冻结不变）；减少移除编号最大的未冻结槽位，冻结槽位保留并重编号。"""
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="GPU 冻结项目")
    g = create_goal(client, h_admin1, p["id"], name="GPU 冻结目标", slots=["GPU 0", "GPU 1"])
    assert client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1).status_code == 200
    d = _detail(client, h_admin1, g["id"])
    victim = next(x for x in d["live"] if x["slot"] == 2)
    r = client.post(
        f"/api/v1/goals/{g['id']}/interventions", headers=h_admin1,
        json={"action": "halt_selected", "experiment_ids": [victim["id"]]},
    )
    assert r.status_code == 200 and r.json()["held"] == [2]

    # 末尾槽位 2 冻结后，最大未冻结槽位是 1（上面有运行中实验）→ 仍拒绝
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "槽位 1 上有运行中的实验，请先停止后再减少槽位"

    # 增加允许：新槽位追加在末尾，冻结槽位保持原序号不变
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 3 and len(body["slots"]) == 3 and body["slots"][:2] == ["GPU 0", "GPU 1"]
    assert body["held"] == [2]

    # 减少非冻结的末尾槽位 3 成功，冻结槽位 2 保留
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 2 and body["slots"] == ["GPU 0", "GPU 1"] and body["held"] == [2]

    # 停止槽位 1 的运行中实验后，再减少会移除最大未冻结槽位 1（GPU 0），剩余槽位压缩、冻结槽位重编号为 1
    with app.state.session_factory() as db:
        for exp in db.scalars(select(Experiment).where(Experiment.goal_id == g["id"])).all():
            exp.state = "interrupted"
        db.commit()
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 1 and body["slots"] == ["GPU 1"] and body["held"] == [1]
    assert body["log"][0] == "调整槽位 2 → 1（移除 GPU 0）"

    # 到达下界：仍先返回至少保留提示
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 422, r.text
    assert "至少保留 1 个槽位" in r.json()["detail"]


def test_held_slot_allows_adjust_non_frozen_part(client, h_admin1, app):
    """有冻结槽位时减少：移除编号最大的未冻结槽位，压缩剩余槽位并重编号冻结槽位。"""
    p = create_project(client, h_admin1, name="冻结非冻结部分项目")
    g = create_goal(client, h_admin1, p["id"], name="冻结非冻结部分目标", slots=["GPU 0", "GPU 1", "GPU 0", "GPU 1"])
    with app.state.session_factory() as db:
        db.get(Goal, g["id"]).held = [2]
        db.commit()

    # n=4, held=[2]：先移除槽位 4（GPU 1），再移除槽位 3（GPU 0），held 不变
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 3 and body["slots"] == ["GPU 0", "GPU 1", "GPU 0"] and body["held"] == [2]
    assert body["log"][0] == "调整槽位 4 → 3（移除 GPU 1）"
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 2 and body["slots"] == ["GPU 0", "GPU 1"] and body["held"] == [2]
    # 再减少：移除最大未冻结槽位 1（GPU 0），剩余旧槽位 2 压缩为 1，冻结槽位重编号 [1]
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 1 and body["slots"] == ["GPU 1"] and body["held"] == [1]
    assert body["log"][0] == "调整槽位 2 → 1（移除 GPU 0）"

    # 重建 n=4, held=[2,4]：减到 3 移除槽位 3，剩余 [1,2,4]，held 重编号 [2,3]
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.slots = ["GPU 0", "GPU 1", "GPU 0", "GPU 1"]
        goal.n = 4
        goal.held = [2, 4]
        db.commit()
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 3 and body["slots"] == ["GPU 0", "GPU 1", "GPU 1"] and body["held"] == [2, 3]
    assert body["log"][0] == "调整槽位 4 → 3（移除 GPU 0）"

    # n=4, held=[2,4]：一次减到 n=2 依次移除 3、1，剩余旧 [2,4]，held 重编号 [1,2]
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.slots = ["GPU 0", "GPU 1", "GPU 0", "GPU 1"]
        goal.n = 4
        goal.held = [2, 4]
        db.commit()
    r = _patch(client, h_admin1, g["id"], {"n": 2})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 2 and body["slots"] == ["GPU 1", "GPU 1"] and body["held"] == [1, 2]
    assert body["log"][0] == "调整槽位 4 → 2（移除 GPU 0、GPU 0）"

    # 增加不受影响：held 保持
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    assert r.json()["n"] == 3 and r.json()["held"] == [1, 2]


def test_held_slot_all_frozen_and_insufficient_removal_409(client, h_admin1, app):
    """全部冻结或可移除的非冻结槽位不足时返回 409 中文提示；下界校验优先返回 422。"""
    p = create_project(client, h_admin1, name="全部冻结项目")
    g = create_goal(client, h_admin1, p["id"], name="全部冻结目标", slots=["GPU 0", "GPU 1"])
    with app.state.session_factory() as db:
        db.get(Goal, g["id"]).held = [1, 2]
        db.commit()
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "没有可减少的非冻结槽位：当前所有槽位均已冻结，请先解冻后再减少"
    d = _detail(client, h_admin1, g["id"])
    assert d["n"] == 2 and d["held"] == [1, 2]

    # 一次减少数量超过非冻结槽位数：n=4, held=[1,2,3] 只有槽位 4 可移除，最多减少到 3
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.slots = ["GPU 0", "GPU 1", "GPU 0", "GPU 1"]
        goal.n = 4
        goal.held = [1, 2, 3]
        db.commit()
    r = _patch(client, h_admin1, g["id"], {"n": 2})
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "没有足够的非冻结槽位可减少（当前冻结 3 个，最多可减少到 3 个）"
    assert _detail(client, h_admin1, g["id"])["n"] == 4

    # new < min_slots 时仍先返回原有 422 提示（即使全部冻结）
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.n = 1
        goal.slots = ["GPU 0"]
        goal.held = [1]
        db.commit()
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 422, r.text
    assert "至少保留 1 个槽位" in r.json()["detail"]


def test_held_slot_removal_guard_running_and_remap(client, h_admin1, app):
    """被移除槽位有运行中实验 → 409 且不变；压缩导致保留槽位序号变化时同步重编号运行中实验。"""
    p = create_project(client, h_admin1, name="冻结运行项目")
    g = create_goal(client, h_admin1, p["id"], name="冻结运行目标", slots=["GPU 0", "GPU 1", "GPU 0", "GPU 1"])
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.held = [4]
        # 槽位 3 是非冻结槽位中的最大者，其上有运行中实验 → 拒绝
        db.add(Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=goal.serial + 1, kind=0,
            slot=3, device="GPU 0", state="running", remote_status="运行中",
        ))
        db.commit()
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "槽位 3 上有运行中的实验，请先停止后再减少槽位"
    d = _detail(client, h_admin1, g["id"])
    assert d["n"] == 4 and d["slots"] == ["GPU 0", "GPU 1", "GPU 0", "GPU 1"] and d["held"] == [4]

    # 数据异常：冻结槽位 4 上仍有运行中实验；移除槽位 3 后槽位 4 压缩为 3，实验引用同步重编号
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.held = [4]
        for exp in db.scalars(select(Experiment).where(Experiment.goal_id == goal.id)).all():
            exp.state = "interrupted"
        db.add(Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=goal.serial + 2, kind=0,
            slot=4, device="GPU 1", slot_indices=[4], devices=["GPU 1"],
            state="running", remote_status="运行中",
        ))
        db.commit()
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 3 and body["slots"] == ["GPU 0", "GPU 1", "GPU 1"] and body["held"] == [3]
    assert body["log"][0] == "调整槽位 4 → 3（移除 GPU 0）"
    with app.state.session_factory() as db:
        running = db.scalars(select(Experiment).where(
            Experiment.goal_id == g["id"], Experiment.state == "running"
        )).all()
        assert len(running) == 1
        assert running[0].slot == 3 and running[0].slot_indices == [3]
        assert running[0].devices == ["GPU 1"]
        # 已结束的历史实验 slot 记录保持原样
        old = db.scalars(select(Experiment).where(
            Experiment.goal_id == g["id"], Experiment.state == "interrupted"
        )).all()
        assert [e.slot for e in old] == [3]


def test_cpu_legacy_held_slot_allows_adjust_non_frozen_part(client, h_admin1, app):
    """纯 CPU 旧目标（slots=None）有冻结槽位时同样移除最大未冻结槽位并重编号冻结槽位。"""
    p = create_project(client, h_admin1, name="CPU 冻结项目")
    g = create_goal(client, h_admin1, p["id"], name="CPU 冻结目标", concurrency=4)
    with app.state.session_factory() as db:
        db.get(Goal, g["id"]).held = [2]
        db.commit()

    # 增加允许，held 不变
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 5 and body["slots"] is None and body["held"] == [2]
    # 减少非冻结槽位：5 → 3 移除 5、4，held 不变
    r = _patch(client, h_admin1, g["id"], {"n": 3})
    assert r.status_code == 200, r.text
    assert r.json()["n"] == 3 and r.json()["held"] == [2]
    # 3 → 2 移除槽位 3，held 不变
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    assert r.json()["n"] == 2 and r.json()["held"] == [2]
    # 2 → 1 移除最大未冻结槽位 1，冻结槽位 2 压缩重编号为 1
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 1 and body["slots"] is None and body["held"] == [1]
    assert body["log"][0] == "调整并发 2 → 1"
    # 到达下界：沿用 1–50 钳制（无变化不写日志）
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    assert r.json()["n"] == 1 and r.json()["held"] == [1]
    assert r.json()["log"][0] == "调整并发 2 → 1"

    # 全部冻结：n=2, held=[1,2] 减少 → 409
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.n = 2
        goal.held = [1, 2]
        db.commit()
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "没有可减少的非冻结槽位：当前所有槽位均已冻结，请先解冻后再减少"
    assert _detail(client, h_admin1, g["id"])["n"] == 2


def test_gpu_add_rejected_beyond_slot_max(client, h_admin1, app):
    _, g = _gpu_project(client, h_admin1, app, slots=["GPU 0", "GPU 1"], max_parallel=2)
    # 指定 GPU：GPU 槽位总数已到 slot_max，直接 409
    r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 0"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "GPU 槽位数不能超过运行环境上限 2（当前 2 个，最多可加到 2 个）"
    # 不指定设备：GPU 到上限后剩余自动加到 CPU（cpu_max=2）
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["slots"] == ["GPU 0", "GPU 1", "CPU"] and body["n"] == 3
    assert body["log"][0] == "调整槽位 2 → 3（新增 CPU）"
    body = _patch(client, h_admin1, g["id"], {"n": 4}).json()
    assert body["slots"] == ["GPU 0", "GPU 1", "CPU", "CPU"] and body["n"] == 4
    # CPU 到上限：指定 CPU 409
    r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "CPU"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "CPU 槽位数不能超过上限 2（当前 2 个）"
    # 自动增加：GPU 与 CPU 都到上限 → 409
    r = _patch(client, h_admin1, g["id"], {"n": 5})
    assert r.status_code == 409, r.text
    assert "槽位数已达上限" in r.json()["detail"]
    assert "CPU 槽位数不能超过上限 2（当前 2 个）" in r.json()["detail"]
    assert "GPU 槽位数不能超过运行环境上限 2（当前 2 个，最多可加到 2 个）" in r.json()["detail"]
    d = _detail(client, h_admin1, g["id"])
    assert d["slots"] == ["GPU 0", "GPU 1", "CPU", "CPU"] and d["n"] == 4


def test_gpu_adjust_allowed_after_goal_finished(client, h_admin1, app):
    """已结束的历史目标（已终止 / 已达成 / 已修订）仍允许所有者增减槽位；归档后只读拒绝。"""
    from app.models import CoordinatorNotice

    p = create_project(client, h_admin1, name="GPU 收尾项目")
    g = create_goal(client, h_admin1, p["id"], name="GPU 收尾目标", slots=["GPU 0", "GPU 1"])
    for state in ("已终止", "已达成", "已修订"):
        _set_state(app, g["id"], state)
        r = _patch(client, h_admin1, g["id"], {"delta": 1})
        assert r.status_code == 200, r.text
        assert r.json()["n"] == 3
        r = _patch(client, h_admin1, g["id"], {"delta": -1})
        assert r.status_code == 200, r.text
        assert r.json()["n"] == 2
    d = _detail(client, h_admin1, g["id"])
    assert d["slots"] == ["GPU 0", "GPU 1"] and d["n"] == 2
    with app.state.session_factory() as db:
        notices = list(db.scalars(
            select(CoordinatorNotice).where(CoordinatorNotice.goal_id == g["id"])
            .order_by(CoordinatorNotice.id)
        ).all())
    slot_notices = [n for n in notices if "【槽位调整】" in n.text]
    assert slot_notices and all(n.state == "仅记录" for n in slot_notices)

    # 归档后只读：拒绝调整
    r = client.post(f"/api/v1/goals/{g['id']}/archive", headers=h_admin1)
    assert r.status_code == 200, r.text
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 409, r.text
    assert "已归档" in r.json()["detail"]


# ---------------------------------------------------------------- 研究中扩容：不补位派发，只通知协调者
def test_gpu_add_in_research_only_notifies_coordinator(client, h_admin1, app):
    """请求内不跑 fill_goal：新槽位先空闲并写一条【槽位调整】排队通知，由协调者决定是否派发。"""
    from sqlalchemy import select

    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="GPU 扩容项目")
    g = create_goal(client, h_admin1, p["id"], name="GPU 扩容目标", slots=["GPU 0", "GPU 2"])
    assert client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1).status_code == 200

    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["slots"] == ["GPU 0", "GPU 2", "GPU 0"] and body["n"] == 3
    assert body["log"][0] == "调整槽位 2 → 3（新增 GPU 0）"
    # 研究中进行中：不补派实验，新槽位（GPU 0）仍为空闲，已有槽位设备映射不变
    assert body["state"] == "研究中" and body["live_count"] == 2
    assert len([x for x in body["live"] if x["device"] == "GPU 0"]) == 1
    assert max(x["serial"] for x in body["live"]) == 2
    for x in body["live"]:
        assert x["device"] == ["GPU 0", "GPU 2"][x["slot"] - 1]
    with app.state.session_factory() as db:
        rows = db.scalars(
            select(CoordinatorNotice).where(CoordinatorNotice.goal_id == g["id"]).order_by(CoordinatorNotice.id)
        ).all()
    slot_rows = [n for n in rows if n.text.startswith("【槽位调整】")]
    assert len(slot_rows) == 1 and slot_rows[0].state == "排队中"
    assert slot_rows[0].text == (
        "【槽位调整】所有者新增槽位：共 3 个槽位（GPU 0×2、GPU 2×1），2 → 3；新增 GPU 0。"
        "如需利用新槽位请按方向派发实验"
    )
    # 同一变化不再补写通用的「目标状态 …，并发 …」通知
    assert [n.text for n in rows if n.text.startswith("目标状态 研究中，并发 3")] == []


def test_gpu_remove_allowed_when_env_slot_max_lowered(client, h_admin1, app):
    """运行环境上限被下调到低于当前槽位数时仍可逐步减少；只有增加才受 slot_max 限制。"""
    slots = ["GPU 0", "GPU 1", "GPU 0", "GPU 1", "GPU 0", "GPU 1"]
    project, g = _gpu_project(client, h_admin1, app, slots=slots, max_parallel=6)
    assert g["n"] == 6 and g["max_concurrency"] == 12

    # 环境上限后来被下调到 4：当前槽位数（6）已超过上限；max_concurrency 仍不小于当前槽位数
    _set_env_max_parallel(app, project["id"], 4)
    d = _detail(client, h_admin1, g["id"])
    assert d["n"] == 6 and d["max_concurrency"] == 8

    # 6 → 5 → 4 可逐步完成：减少只看 ≥1 与被移除槽位是否空闲（不校验上限）
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 5 and body["slots"] == slots[:5]
    assert body["log"][0] == "调整槽位 6 → 5（移除 GPU 1）"

    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    assert r.json()["n"] == 4 and r.json()["slots"] == slots[:4]

    # 降到 GPU 上限（4）后：自动增加先加 CPU（GPU 到上限则剩余加到 CPU），直到 CPU 也到上限
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 5 and body["slots"] == slots[:4] + ["CPU"]
    assert body["log"][0] == "调整槽位 4 → 5（新增 CPU）"
    for expected_n in (6, 7, 8):
        r = _patch(client, h_admin1, g["id"], {"delta": 1})
        assert r.status_code == 200, r.text
        assert r.json()["n"] == expected_n and r.json()["slots"].count("CPU") == expected_n - 4
    # GPU 与 CPU 都到上限 4 后：自动增加 409，指定设备也各自 409
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 409, r.text
    assert "槽位数已达上限" in r.json()["detail"]
    r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 0"})
    assert r.status_code == 409 and "GPU 槽位数不能超过运行环境上限 4" in r.json()["detail"]
    r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "CPU"})
    assert r.status_code == 409 and "CPU 槽位数不能超过上限 4（当前 4 个）" == r.json()["detail"]
    d = _detail(client, h_admin1, g["id"])
    assert d["n"] == 8 and d["slots"] == slots[:4] + ["CPU"] * 4


# ---------------------------------------------------------------- 详情：槽位选卡菜单
def test_goal_detail_slot_options_lists_all_probed_gpus(client, h_admin1, app):
    _, g = _gpu_project(client, h_admin1, app, slots=["GPU 0", "GPU 0", "GPU 1"], probe=GPU3_PROBE)

    d = _detail(client, h_admin1, g["id"])
    assert d["slot_options"] == [
        {"device": "CPU", "index": None, "name": "", "label": "CPU", "slots": 0, "kind": "cpu"},
        {
            "device": "GPU 0", "index": 0, "name": "NVIDIA A100-SXM4-80GB",
            "label": "GPU 0 · NVIDIA A100-SXM4-80GB", "slots": 2, "kind": "gpu",
        },
        {
            "device": "GPU 1", "index": 1, "name": "NVIDIA H100 PCIe",
            "label": "GPU 1 · NVIDIA H100 PCIe", "slots": 1, "kind": "gpu",
        },
        {
            "device": "GPU 2", "index": 2, "name": "NVIDIA L40S",
            "label": "GPU 2 · NVIDIA L40S", "slots": 0, "kind": "gpu",
        },
    ]
    assert d["max_concurrency"] == 12


def test_goal_detail_slot_options_sim_falls_back_to_existing_slots(client, h_admin1):
    p = create_project(client, h_admin1, name="模拟槽位菜单项目")
    g = create_goal(client, h_admin1, p["id"], name="模拟槽位菜单目标", slots=["GPU 0", "GPU 2", "GPU 0"])

    d = _detail(client, h_admin1, g["id"])
    assert d["slot_options"] == [
        {"device": "CPU", "index": None, "name": "", "label": "CPU", "slots": 0, "kind": "cpu"},
        {"device": "GPU 0", "index": 0, "name": "", "label": "GPU 0", "slots": 2, "kind": "gpu"},
        {"device": "GPU 2", "index": 2, "name": "", "label": "GPU 2", "slots": 1, "kind": "gpu"},
    ]


def test_goal_detail_slot_options_cpu_goal_lists_cpu(client, h_admin1):
    p = create_project(client, h_admin1, name="CPU 槽位菜单项目")
    g = create_goal(client, h_admin1, p["id"], name="CPU 槽位菜单目标", concurrency=2)

    d = _detail(client, h_admin1, g["id"])
    assert d["slot_options"] == [
        {"device": "CPU", "index": None, "name": "", "label": "CPU", "slots": 2, "kind": "cpu"},
    ]


# ---------------------------------------------------------------- 加槽位：指定 GPU
def test_gpu_add_selected_device_overrides_auto_pick(client, h_admin1, app):
    _, g = _gpu_project(client, h_admin1, app, slots=["GPU 0"], probe=GPU3_PROBE)

    r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 2"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["slots"] == ["GPU 0", "GPU 2"] and body["n"] == 2
    assert body["log"][0] == "调整槽位 1 → 2（新增 GPU 2）"


def test_gpu_add_selected_device_with_n(client, h_admin1, app):
    _, g = _gpu_project(client, h_admin1, app, slots=["GPU 0", "GPU 0"], probe=GPU3_PROBE)

    body = _patch(client, h_admin1, g["id"], {"n": 3, "device": "GPU 1"}).json()
    assert body["slots"] == ["GPU 0", "GPU 0", "GPU 1"] and body["n"] == 3
    assert body["log"][0] == "调整槽位 2 → 3（新增 GPU 1）"


def test_gpu_selected_device_invalid_format(client, h_admin1, app):
    _, g = _gpu_project(client, h_admin1, app, slots=["GPU 0"], probe=GPU3_PROBE)

    for device in ("gpu 1", "GPU", "GPU -1", "GPU x", ""):
        r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": device})
        assert r.status_code == 422, r.text
        assert "GPU 设备格式不正确" in r.json()["detail"]
    assert _detail(client, h_admin1, g["id"])["slots"] == ["GPU 0"]


def test_gpu_selected_device_not_probed_rejected(client, h_admin1, app):
    _, g = _gpu_project(client, h_admin1, app, slots=["GPU 0"], probe=GPU3_PROBE)

    r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 9"})
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "所选 GPU 不在运行环境可用 GPU 范围内"
    assert _detail(client, h_admin1, g["id"])["slots"] == ["GPU 0"]


def test_cpu_target_sim_selected_device_rules(client, h_admin1):
    p = create_project(client, h_admin1, name="CPU 选卡项目")
    g = create_goal(client, h_admin1, p["id"], name="CPU 选卡目标", concurrency=2)

    # 模拟模式（无探测 GPU）指定 GPU：沿用规则只能选目标已有设备，纯 CPU 目标没有 GPU → 422
    r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 0"})
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "模拟模式下只能选择目标已有的 GPU 设备"
    d = _detail(client, h_admin1, g["id"])
    assert d["n"] == 2 and d["slots"] is None

    # 指定 CPU（大小写不敏感）可用：纯 CPU 旧目标转为显式槽位列表
    r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": " cpu "})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["slots"] == ["CPU", "CPU", "CPU"] and body["n"] == 3
    assert body["log"][0] == "调整槽位 2 → 3（新增 CPU）"


def test_gpu_selected_device_requires_single_increase(client, h_admin1, app):
    _, g = _gpu_project(client, h_admin1, app, slots=["GPU 0", "GPU 1"], probe=GPU3_PROBE)

    for body in (
        {"delta": -1, "device": "GPU 2"},
        {"delta": 2, "device": "GPU 2"},
        {"n": 4, "device": "GPU 2"},
        {"n": 2, "device": "GPU 2"},
    ):
        r = _patch(client, h_admin1, g["id"], body)
        assert r.status_code == 422, r.text
        assert r.json()["detail"] == "指定设备时一次只能增加一个槽位"
    d = _detail(client, h_admin1, g["id"])
    assert d["slots"] == ["GPU 0", "GPU 1"] and d["n"] == 2


def test_gpu_sim_mode_selected_device_only_existing(client, h_admin1):
    p = create_project(client, h_admin1, name="模拟选卡项目")
    g = create_goal(client, h_admin1, p["id"], name="模拟选卡目标", slots=["GPU 0", "GPU 2"])

    body = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 2"}).json()
    assert body["slots"] == ["GPU 0", "GPU 2", "GPU 2"] and body["n"] == 3
    assert body["log"][0] == "调整槽位 2 → 3（新增 GPU 2）"

    r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 1"})
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "模拟模式下只能选择目标已有的 GPU 设备"
    assert _detail(client, h_admin1, g["id"])["slots"] == ["GPU 0", "GPU 2", "GPU 2"]

# ---------------------------------------------------------------- 统一槽位模型：CPU 加 GPU / 混合增删 / 多槽位
def test_cpu_legacy_goal_add_gpu_probed_env_makes_mixed(client, h_admin1, app):
    project = create_project(client, h_admin1, name="CPU 加卡项目")
    env_id = _make_env(client, h_admin1, app, max_parallel=6, probe=GPU_PROBE)
    r = client.put(f"/api/v1/projects/{project['id']}/training-env", headers=h_admin1, json={"env_id": env_id})
    assert r.status_code == 200, r.text
    g = create_goal(client, h_admin1, project["id"], name="CPU 加卡目标", concurrency=2)
    assert g["slots"] is None and g["n"] == 2

    r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 0"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["slots"] == ["CPU", "CPU", "GPU 0"] and body["n"] == 3
    assert body["log"][0] == "调整槽位 2 → 3（新增 GPU 0）"
    usage = {d["device"]: d for d in body["device_usage"]}
    assert usage["CPU"]["slots"] == 2 and usage["GPU 0"]["slots"] == 1

    # 后续不指定设备自动增加：探测到 GPU 时优先未占用 GPU 1
    body = _patch(client, h_admin1, g["id"], {"delta": 1}).json()
    assert body["slots"] == ["CPU", "CPU", "GPU 0", "GPU 1"] and body["n"] == 4
    assert body["log"][0] == "调整槽位 3 → 4（新增 GPU 1）"


def test_mixed_slots_add_selected_cpu_gpu_and_remove_tail(client, h_admin1, app):
    _, g = _gpu_project(
        client, h_admin1, app, slots=["CPU", "GPU 0", "GPU 0"], probe=GPU3_PROBE, max_parallel=6,
    )
    assert g["n"] == 3 and g["slots"] == ["CPU", "GPU 0", "GPU 0"]

    body = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 1"}).json()
    assert body["slots"] == ["CPU", "GPU 0", "GPU 0", "GPU 1"] and body["n"] == 4
    assert body["log"][0] == "调整槽位 3 → 4（新增 GPU 1）"

    body = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "cpu"}).json()
    assert body["slots"] == ["CPU", "GPU 0", "GPU 0", "GPU 1", "CPU"] and body["n"] == 5
    assert body["log"][0] == "调整槽位 4 → 5（新增 CPU）"

    # 同一张 GPU 可追加多个槽位
    body = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 0"}).json()
    assert body["slots"] == ["CPU", "GPU 0", "GPU 0", "GPU 1", "CPU", "GPU 0"] and body["n"] == 6
    assert body["log"][0] == "调整槽位 5 → 6（新增 GPU 0）"

    # 移除末尾 GPU 0
    body = _patch(client, h_admin1, g["id"], {"delta": -1}).json()
    assert body["slots"] == ["CPU", "GPU 0", "GPU 0", "GPU 1", "CPU"] and body["n"] == 5
    assert body["log"][0] == "调整槽位 6 → 5（移除 GPU 0）"

    # 移除末尾 CPU：前序 GPU 槽位与序号保留
    body = _patch(client, h_admin1, g["id"], {"delta": -1}).json()
    assert body["slots"] == ["CPU", "GPU 0", "GPU 0", "GPU 1"] and body["n"] == 4
    assert body["log"][0] == "调整槽位 5 → 4（移除 CPU）"

    # 自动选卡：未占用的探测 GPU 2 优先
    body = _patch(client, h_admin1, g["id"], {"delta": 1}).json()
    assert body["slots"] == ["CPU", "GPU 0", "GPU 0", "GPU 1", "GPU 2"] and body["n"] == 5
    assert body["log"][0] == "调整槽位 4 → 5（新增 GPU 2）"


def test_mixed_slots_limits_cpu_and_gpu_409(client, h_admin1, app):
    _, g = _gpu_project(client, h_admin1, app, slots=["CPU", "GPU 0"], max_parallel=2, probe=GPU_PROBE)
    body = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "CPU"}).json()
    assert body["slots"] == ["CPU", "GPU 0", "CPU"] and body["n"] == 3

    r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "CPU"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "CPU 槽位数不能超过上限 2（当前 2 个）"

    # 同一张 GPU 可多槽位，但 GPU 总数受 slot_max 限制
    body = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 0"}).json()
    assert body["slots"] == ["CPU", "GPU 0", "CPU", "GPU 0"] and body["n"] == 4
    r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 1"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "GPU 槽位数不能超过运行环境上限 2（当前 2 个，最多可加到 2 个）"

    # CPU 与 GPU 都到上限后，自动增加 409
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 409, r.text
    assert "槽位数已达上限" in r.json()["detail"]
    d = _detail(client, h_admin1, g["id"])
    assert d["slots"] == ["CPU", "GPU 0", "CPU", "GPU 0"] and d["n"] == 4

def test_mixed_remove_tail_guard_running_and_held(client, h_admin1, app):
    p = create_project(client, h_admin1, name="混合槽位保护项目")
    g = create_goal(client, h_admin1, p["id"], name="混合槽位保护目标", slots=["GPU 0", "CPU"])
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        db.add(Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=goal.serial + 1, kind=0,
            slot=2, device="CPU", state="running", remote_status="运行中",
        ))
        db.commit()

    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "槽位 2 上有运行中的实验，请先停止后再减少槽位"
    assert _detail(client, h_admin1, g["id"])["slots"] == ["GPU 0", "CPU"]

    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.held = [2]
        db.commit()
    # 槽位 2 冻结：移除最大未冻结槽位 1，槽位 2 压缩为 1
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["slots"] == ["CPU"] and body["n"] == 1 and body["held"] == [1]


def test_mixed_slots_dispatch_uses_slot_devices(client, h_admin1):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="混合派发项目")
    slots = ["CPU", "GPU 0", "CPU", "GPU 0"]
    g = create_goal(client, h_admin1, p["id"], name="混合派发目标", slots=slots)
    r = client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    live = sorted(body["live"], key=lambda x: x["slot"])
    assert [x["slot"] for x in live] == [1, 2, 3, 4]
    assert [x["device"] for x in live] == slots
    assert body["n"] == 4


# ---------------------------------------------------------------- 统一槽位模型：create_goal 混合 slots
def test_create_goal_mixed_slots_allows_cpu_and_repeated_gpu(client, h_admin1, app):
    project = create_project(client, h_admin1, name="混合创建项目")
    env_id = _make_env(client, h_admin1, app, max_parallel=6, probe=GPU3_PROBE)
    r = client.put(f"/api/v1/projects/{project['id']}/training-env", headers=h_admin1, json={"env_id": env_id})
    assert r.status_code == 200, r.text

    g = create_goal(
        client, h_admin1, project["id"], name="混合创建目标",
        slots=["CPU", "GPU 0", "GPU 0", "cpu", "GPU 2"],
    )
    assert g["n"] == 5 and g["slots"] == ["CPU", "GPU 0", "GPU 0", "CPU", "GPU 2"]
    assert g["n"] == len(g["slots"])
    assert g["max_concurrency"] == 12

    opts = _detail(client, h_admin1, g["id"])["slot_options"]
    assert opts == [
        {"device": "CPU", "index": None, "name": "", "label": "CPU", "slots": 2, "kind": "cpu"},
        {
            "device": "GPU 0", "index": 0, "name": "NVIDIA A100-SXM4-80GB",
            "label": "GPU 0 · NVIDIA A100-SXM4-80GB", "slots": 2, "kind": "gpu",
        },
        {
            "device": "GPU 1", "index": 1, "name": "NVIDIA H100 PCIe",
            "label": "GPU 1 · NVIDIA H100 PCIe", "slots": 0, "kind": "gpu",
        },
        {
            "device": "GPU 2", "index": 2, "name": "NVIDIA L40S",
            "label": "GPU 2 · NVIDIA L40S", "slots": 1, "kind": "gpu",
        },
    ]


def test_create_goal_mixed_slots_validates_limits_and_probe_range(client, h_admin1, app):
    project = create_project(client, h_admin1, name="混合校验项目")
    env_id = _make_env(client, h_admin1, app, max_parallel=2, probe=GPU_PROBE)
    r = client.put(f"/api/v1/projects/{project['id']}/training-env", headers=h_admin1, json={"env_id": env_id})
    assert r.status_code == 200, r.text

    def post_slots(slots, project_id=None):
        return client.post("/api/v1/goals", headers=h_admin1, json={
            "project_id": project_id or project["id"], "name": "混合校验目标",
            "target": [96, None, None], "tests": [["基准测试集", "/data/test"]],
            "concurrency": 2, "slots": slots,
        })

    r = post_slots(["GPU 2"])
    assert r.status_code == 422 and r.json()["detail"] == "所选 GPU 不在运行环境可用 GPU 范围内"
    r = post_slots(["CPU", "CPU", "CPU"])
    assert r.status_code == 422 and r.json()["detail"] == "CPU 槽位数不能超过运行环境上限 2"
    r = post_slots(["GPU 0", "GPU 1", "GPU 0"])
    assert r.status_code == 422 and r.json()["detail"] == "GPU 并发槽位不能超过运行环境上限 2"
    r = post_slots(["CPU", "TPU 0"])
    assert r.status_code == 422 and r.json()["detail"] == "设备槽位格式应为 CPU 或 GPU 编号"

    r = post_slots(["CPU", "GPU 0", "GPU 0"])
    assert r.status_code == 200, r.text
    assert r.json()["slots"] == ["CPU", "GPU 0", "GPU 0"] and r.json()["n"] == 3
    r = post_slots(["CPU", "GPU 0", "GPU 1"])
    assert r.status_code == 200, r.text
    assert r.json()["slots"] == ["CPU", "GPU 0", "GPU 1"] and r.json()["max_concurrency"] == 4

    # 未绑定环境：不虚构探测范围，但总数不超过 50；允许 CPU 与重复 GPU 混合
    p2 = create_project(client, h_admin1, name="混合未绑定项目")
    r = post_slots(["CPU"] * 51, p2["id"])
    assert r.status_code == 422 and r.json()["detail"] == "槽位总数不能超过 50"
    r = post_slots(["CPU", "GPU 0", "GPU 0", "CPU"], p2["id"])
    assert r.status_code == 200, r.text
    assert r.json()["slots"] == ["CPU", "GPU 0", "GPU 0", "CPU"] and r.json()["n"] == 4
