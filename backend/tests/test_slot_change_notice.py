"""目标增减槽位 / 调整并发后给协调者对话写【槽位调整】事件：文案、状态、去重、发布事件与原样投递。"""
import asyncio

from sqlalchemy import select, update

from app.core.events import bus
from app.models import CoordinatorNotice, Experiment, Goal, Project, TrainingEnv
from app.services import agent, chat_runtime, coordinator, notices
from tests.conftest import create_goal, create_project, mark_contract_ok

SLOT_PREFIX = notices.SLOT_CHANGE_PREFIX
GPU_PROBE = {
    "gpus": [
        "GPU 0: NVIDIA A100-SXM4-80GB (UUID: GPU-aaa)",
        "GPU 1: NVIDIA H100 PCIe (UUID: GPU-bbb)",
        "GPU 2: NVIDIA L40S (UUID: GPU-ccc)",
    ],
    "cpu_count": 16,
}


def _patch(client, headers, goal_id, body):
    return client.patch(f"/api/v1/goals/{goal_id}/concurrency", headers=headers, json=body)


def _notices(app, gid):
    with app.state.session_factory() as db:
        return db.scalars(
            select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid).order_by(CoordinatorNotice.id)
        ).all()


def _slot_notices(app, gid):
    return [n for n in _notices(app, gid) if n.text.startswith(SLOT_PREFIX)]


def _max_id(app, gid):
    return max([n.id for n in _notices(app, gid)] or [0])


def _state_notices(app, gid, after_id=0):
    """通用「目标状态 …，并发 …，冻结 …」通知（collect 自动写入）；after_id 只取该 id 之后新增的。"""
    return [n for n in _notices(app, gid) if n.id > after_id and n.text.startswith("目标状态")]



def _make_env(client, headers, app, *, max_parallel=6, probe=GPU_PROBE):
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


def _gpu_goal(client, headers, app, *, slots, name="槽位事件目标", max_parallel=6, contract_ok=False):
    project = create_project(client, headers, name=name)
    env_id = _make_env(client, headers, app, max_parallel=max_parallel)
    r = client.put(f"/api/v1/projects/{project['id']}/training-env", headers=headers, json={"env_id": env_id})
    assert r.status_code == 200, r.text
    if contract_ok:
        # 真实环境默认会因训练契约未校验自动暂停；研究会话里的槽位调整测试先标记契约通过
        with app.state.session_factory() as db:
            mark_contract_ok(db.get(Project, project["id"]), env_id)
            db.commit()
    return project, create_goal(client, headers, project["id"], name=name, slots=slots)


def _set_state(app, gid, state):
    with app.state.session_factory() as db:
        db.get(Goal, gid).state = state
        db.commit()


def test_gpu_add_auto_writes_one_slot_notice_without_generic(client, h_admin1, app):
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0", "GPU 1"], contract_ok=True)
    _set_state(app, g["id"], "研究中")
    mark = _max_id(app, g["id"])

    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["slots"] == ["GPU 0", "GPU 1", "GPU 2"] and body["n"] == 3
    rows = _slot_notices(app, g["id"])
    assert len(rows) == 1, [n.text for n in _notices(app, g["id"])]
    row = rows[0]
    assert row.text.startswith(SLOT_PREFIX)
    assert row.state == "排队中"
    assert row.text == (
        "【槽位调整】所有者新增槽位：共 3 个槽位（GPU 0×1、GPU 1×1、GPU 2×1），2 → 3；新增 GPU 2。"
        "如需利用新槽位请按方向派发实验"
    )
    assert "请查询相关实验" not in row.text
    assert not _state_notices(app, g["id"], mark)


def test_gpu_add_selected_device_mentions_device_and_counts(client, h_admin1, app):
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 2"])
    _set_state(app, g["id"], "待开始")
    mark = _max_id(app, g["id"])

    # 指定设备重复占用同一卡，且不处于研究中：写「仅记录」不排队
    r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 2"})
    assert r.status_code == 200, r.text
    rows = _slot_notices(app, g["id"])
    assert len(rows) == 1
    assert rows[0].state == "仅记录"
    assert rows[0].text.startswith("【槽位调整】所有者新增槽位：共 2 个槽位（GPU 2×2），1 → 2；新增 GPU 2。")
    assert not _state_notices(app, g["id"], mark)


def test_gpu_remove_writes_notice_with_removed_device(client, h_admin1, app):
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0", "GPU 1", "GPU 0"], max_parallel=6, contract_ok=True)
    _set_state(app, g["id"], "研究中")
    mark = _max_id(app, g["id"])

    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    rows = _slot_notices(app, g["id"])
    assert len(rows) == 1, [n.text for n in _notices(app, g["id"])]
    row = rows[0]
    assert row.state == "排队中"
    assert row.text == (
        "【槽位调整】所有者减少槽位：共 2 个槽位（GPU 0×1、GPU 1×1），3 → 2；已移除 GPU 0；"
        "被移除槽位上的运行中实验已停止或本来空闲"
    )
    assert not _state_notices(app, g["id"], mark)


def test_gpu_remove_rejected_when_running_slot_writes_no_notice(client, h_admin1, app):
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0", "GPU 1"])
    _set_state(app, g["id"], "研究中")
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        db.add(Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=goal.serial + 1, kind=0,
            slot=2, device="GPU 1", state="running", remote_status="运行中",
        ))
        db.commit()
    before = [n.id for n in _notices(app, g["id"])]

    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 409, r.text
    assert [n.id for n in _notices(app, g["id"])] == before
    assert _slot_notices(app, g["id"]) == []


def test_cpu_concurrency_change_writes_notice(client, h_admin1, app):
    p = create_project(client, h_admin1, name="CPU 事件项目")
    g = create_goal(client, h_admin1, p["id"], name="CPU 事件目标", concurrency=2)
    _set_state(app, g["id"], "已暂停")
    mark = _max_id(app, g["id"])

    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    rows = _slot_notices(app, g["id"])
    assert len(rows) == 1
    assert rows[0].text == "【槽位调整】所有者增加并发：2 → 3（当前共 3 个并发槽位）"
    assert rows[0].state == "仅记录"

    r = _patch(client, h_admin1, g["id"], {"n": 1})
    assert r.status_code == 200, r.text
    rows = _slot_notices(app, g["id"])
    assert len(rows) == 2
    assert rows[1].text == "【槽位调整】所有者减少并发：3 → 1（当前共 1 个并发槽位）"
    assert rows[1].state == "仅记录"
    assert not _state_notices(app, g["id"], mark)


def test_paused_goal_slot_change_record_only_and_no_queue(client, h_admin1, app):
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0"])
    _set_state(app, g["id"], "已暂停")
    mark = _max_id(app, g["id"])

    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    rows = _slot_notices(app, g["id"])
    assert len(rows) == 1 and rows[0].state == "仅记录"
    assert "共 2 个槽位（GPU 0×1、GPU 1×1）" in rows[0].text
    assert not _state_notices(app, g["id"], mark)
    assert not [n for n in _notices(app, g["id"]) if n.state == "排队中"]


def test_no_change_writes_no_notice(client, h_admin1, app):
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0", "GPU 1"])
    _set_state(app, g["id"], "研究中")
    mark = _max_id(app, g["id"])
    for body in ({"delta": 0}, {"n": 2}):
        r = _patch(client, h_admin1, g["id"], body)
        assert r.status_code == 200, r.text
    assert _max_id(app, g["id"]) == mark
    assert _slot_notices(app, g["id"]) == []
    assert not _state_notices(app, g["id"], mark)

    p = create_project(client, h_admin1, name="无变化 CPU 项目")
    cg = create_goal(client, h_admin1, p["id"], name="无变化 CPU 目标", concurrency=1)
    r = _patch(client, h_admin1, cg["id"], {"delta": -3})
    assert r.status_code == 200 and r.json()["n"] == 1
    assert _notices(app, cg["id"]) == []


def test_deliver_single_slot_notice_verbatim(client, h_admin1, app, monkeypatch):
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0"], contract_ok=True)
    _set_state(app, g["id"], "研究中")
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    slot_row = _slot_notices(app, g["id"])[0]
    expected = slot_row.text
    assert expected.startswith("【槽位调整】所有者新增槽位：共 2 个槽位（GPU 0×1、GPU 1×1）")
    # 只保留单条槽位调整通知排队（fill_goal 可能同时派发新实验并写实验通知）
    with app.state.session_factory() as db:
        db.execute(update(CoordinatorNotice).where(
            CoordinatorNotice.goal_id == g["id"],
            CoordinatorNotice.id != slot_row.id,
            CoordinatorNotice.state == "排队中",
        ).values(state="仅记录"))
        db.commit()

    jobs = []
    monkeypatch.setattr(agent, "sim_agent_ready", lambda *a: True)
    monkeypatch.setattr(chat_runtime, "coordinator_initial_params",
                        lambda goal_id, text, session_id=None: {"text": text, "tokens": [], "session_id": session_id})
    monkeypatch.setattr(chat_runtime.hub, "submit_or_enqueue",
                        lambda key, fn, ctx, init: (jobs.append((key, ctx, init())), "created"))
    notices.deliver(app.state)
    assert len(jobs) == 1
    key, _ctx, params = jobs[0]
    # 多会话：平台事件投递到默认会话（键带 session_id）
    assert key[0] == "coordinator" and key[1] == g["id"] and len(key) == 3
    assert params["text"] == expected
    assert "【平台事件" not in params["text"]


def test_slot_change_publishes_sse_event(client, h_admin1, app):
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0"])
    _set_state(app, g["id"], "待开始")
    with app.state.session_factory() as db:
        firm_id = db.get(Goal, g["id"]).firm_id

    async def run_and_wait():
        q = bus.subscribe(firm_id)
        try:
            r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 0"})
            assert r.status_code == 200, r.text
            events = []
            while not any(e.get("type") == "goal.slots.changed" for e in events):
                events.append(await asyncio.wait_for(q.get(), timeout=1))
            return events
        finally:
            bus.unsubscribe(firm_id, q)

    events = asyncio.run(run_and_wait())
    types = [e["type"] for e in events]
    assert "goal.updated" in types and "goal.slots.changed" in types
    ev = next(e for e in events if e["type"] == "goal.slots.changed")
    assert ev["goal_id"] == g["id"]
    assert ev["delta"] == 1 and ev["n"] == 2 and ev["old_n"] == 1
    assert ev["device"] == "GPU 0" and ev["added"] == ["GPU 0"] and ev["removed"] == []
    assert ev["devices"] == "GPU 0×2" and ev["slots"] == ["GPU 0", "GPU 0"]
    assert ev["held"] == []


def test_other_paths_keep_generic_notice(client, h_admin1, app):
    """冻结槽位 / 状态变化等其他路径仍写通用通知（不回归）。"""
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0", "GPU 1"])
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.held = [2]
        db.commit()
    rows = _notices(app, g["id"])
    assert len(rows) == 1
    assert rows[0].text == "目标状态 待开始，并发 2，冻结 [2]"
    assert rows[0].state == "仅记录"

    # 解冻并进入研究中：仍逐次产生通用通知
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.held = []
        goal.state = "研究中"
        db.commit()
    rows = _notices(app, g["id"])
    assert rows[1].state == "排队中" and rows[1].text.startswith("目标状态 研究中，并发 2，冻结 ")
    assert _slot_notices(app, g["id"]) == []


def test_coordinator_rule_mentions_slot_change_event():
    rule = coordinator.COORDINATOR_TOOL_RULE
    assert "【槽位调整】" in rule
    assert "start_experiment" in rule and "direction" in rule

def test_mixed_cpu_goal_add_gpu_notice_and_legacy_concurrency_notice(client, h_admin1, app):
    p = create_project(client, h_admin1, name="CPU 加卡事件项目")
    env_id = _make_env(client, h_admin1, app, max_parallel=6)
    r = client.put(f"/api/v1/projects/{p['id']}/training-env", headers=h_admin1, json={"env_id": env_id})
    assert r.status_code == 200, r.text
    g = create_goal(client, h_admin1, p["id"], name="CPU 加卡事件目标", concurrency=2)
    _set_state(app, g["id"], "已暂停")
    mark = _max_id(app, g["id"])
    legacy = _notices(app, g["id"])
    assert len(legacy) == 1
    assert legacy[0].text == "目标状态 已暂停，并发 2，冻结 []"
    assert legacy[0].state == "仅记录"

    r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 0"})
    assert r.status_code == 200, r.text
    assert r.json()["slots"] == ["CPU", "CPU", "GPU 0"] and r.json()["n"] == 3
    rows = _slot_notices(app, g["id"])
    assert len(rows) == 1, [n.text for n in _notices(app, g["id"])]
    assert rows[0].text == (
        "【槽位调整】所有者新增槽位：共 3 个槽位（CPU×2、GPU 0×1），2 → 3；新增 GPU 0。"
        "如需利用新槽位请按方向派发实验"
    )
    assert rows[0].state == "仅记录"
    assert not _state_notices(app, g["id"], mark)

    # 减少末尾 GPU：文案含已移除设备与当前设备汇总
    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    rows = _slot_notices(app, g["id"])
    assert len(rows) == 2
    assert rows[1].text == (
        "【槽位调整】所有者减少槽位：共 2 个槽位（CPU×2），3 → 2；已移除 GPU 0；"
        "被移除槽位上的运行中实验已停止或本来空闲"
    )
    assert rows[1].state == "仅记录"
    assert not _state_notices(app, g["id"], mark)


def test_mixed_slots_notice_remove_cpu_and_sse_payload(client, h_admin1, app):
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0"], name="混合事件目标", contract_ok=True)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        # 混合列表：CPU、GPU 0、GPU 0、GPU 1、CPU（直接改库模拟已存在的混合槽位）
        goal.slots = ["CPU", "GPU 0", "GPU 0", "GPU 1", "CPU"]
        goal.n = 5
        goal.state = "研究中"
        db.commit()
    mark = _max_id(app, g["id"])

    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["slots"] == ["CPU", "GPU 0", "GPU 0", "GPU 1"] and body["n"] == 4
    rows = _slot_notices(app, g["id"])
    assert len(rows) == 1, [n.text for n in _notices(app, g["id"])]
    assert rows[0].state == "排队中"
    assert rows[0].text == (
        "【槽位调整】所有者减少槽位：共 4 个槽位（CPU×1、GPU 0×2、GPU 1×1），5 → 4；已移除 CPU；"
        "被移除槽位上的运行中实验已停止或本来空闲"
    )
    assert not _state_notices(app, g["id"], mark)
    assert body["device_usage"] == [
        {"device": "CPU", "slots": 1, "running": 0},
        {"device": "GPU 0", "slots": 2, "running": 0},
        {"device": "GPU 1", "slots": 1, "running": 0},
    ]

    with app.state.session_factory() as db:
        firm_id = db.get(Goal, g["id"]).firm_id

    async def run_and_wait():
        q = bus.subscribe(firm_id)
        try:
            r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "CPU"})
            assert r.status_code == 200, r.text
            events = []
            while not any(e.get("type") == "goal.slots.changed" for e in events):
                events.append(await asyncio.wait_for(q.get(), timeout=1))
            return events
        finally:
            bus.unsubscribe(firm_id, q)

    events = asyncio.run(run_and_wait())
    ev = next(e for e in events if e["type"] == "goal.slots.changed")
    assert ev["goal_id"] == g["id"]
    assert ev["delta"] == 1 and ev["n"] == 5 and ev["old_n"] == 4
    assert ev["device"] == "CPU" and ev["added"] == ["CPU"] and ev["removed"] == []
    assert ev["devices"] == "CPU×2、GPU 0×2、GPU 1×1"
    assert ev["slots"] == ["CPU", "GPU 0", "GPU 0", "GPU 1", "CPU"]
