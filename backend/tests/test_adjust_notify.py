"""PATCH /goals/{id}/concurrency 新语义：请求内不补位派发、无后台补位、不抢全局 goal_lock，
只做短事务保存槽位/并发变化并给协调者写一条【槽位调整】事件（单条原样投递，不补通用通知）。"""

from __future__ import annotations

import threading
import time

from sqlalchemy import select, update

from app.models import CoordinatorNotice, Experiment, Goal, Project, TrainingEnv
from app.services import agent, chat_runtime, coordinator, notices, sim
from tests.conftest import configure_agent, create_goal, create_project, mark_contract_ok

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
    """通用「目标状态 …，并发 …，冻结 …」通知（collect 自动写入）；after_id 只取之后新增的。"""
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
        # 真实环境默认会因训练契约未校验自动暂停；研究中直接改状态前先标记契约通过
        with app.state.session_factory() as db:
            mark_contract_ok(db.get(Project, project["id"]), env_id)
            db.commit()
    return project, create_goal(client, headers, project["id"], name=name, slots=slots)


def _set_state(app, gid, state):
    with app.state.session_factory() as db:
        db.get(Goal, gid).state = state
        db.commit()


# ---------------------------------------------------------------- 不抢全局 goal_lock
def test_patch_not_blocked_by_goal_lock_held_by_other_thread(client, h_admin1, app):
    """tick / fill_goal 持 goal_lock 跑模型或 SSH 时，PATCH 并发不等锁、短事务返回。"""
    from app.services.locks import goal_lock

    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0"], contract_ok=True)
    _set_state(app, g["id"], "研究中")
    hold = 0.6
    held_from, held_to = [], []

    def hold_lock():
        with goal_lock:
            held_from.append(time.monotonic())
            time.sleep(hold)
            held_to.append(time.monotonic())

    t = threading.Thread(target=hold_lock)
    t.start()
    try:
        deadline = time.monotonic() + 2.0
        while not held_from and time.monotonic() < deadline:
            time.sleep(0.005)
        assert held_from, "另一线程未能拿到 goal_lock"
        started = time.monotonic()
        r = _patch(client, h_admin1, g["id"], {"delta": 1})
        elapsed = time.monotonic() - started
        lock_still_held = not held_to
    finally:
        t.join()
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 2 and body["slots"] == ["GPU 0", "GPU 1"]
    assert body["log"][0] == "调整槽位 1 → 2（新增 GPU 1）"
    # 返回时持锁线程仍在 sleep：说明 PATCH 没有排队等 goal_lock；耗时显著短于 sleep
    assert lock_still_held
    assert elapsed < hold * 0.6, f"PATCH 等待了 {elapsed:.3f}s（持锁线程 sleep {hold}s）"


# ---------------------------------------------------------------- 不调用 fill_goal / 模型 / 不补派
def test_adjust_never_calls_fill_goal_nor_dispatches(client, h_admin1, app, monkeypatch):
    """同步与异步路径都不调用 fill_goal：不补派实验、不调用协调者模型。"""
    calls: list[int] = []

    def fake_fill_goal(*args, **kwargs):
        calls.append(1)
        raise AssertionError("adjust_concurrency 不应调用 fill_goal")

    monkeypatch.setattr(sim, "fill_goal", fake_fill_goal)
    configure_agent(client, h_admin1)
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0"], contract_ok=True)
    _set_state(app, g["id"], "研究中")

    before_threads = {t.ident for t in threading.enumerate()}
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 2 and body["slots"] == ["GPU 0", "GPU 1"]
    assert body["live_count"] == 0 and body["live"] == []
    # 等一小段时间确认没有延后的后台补位任务（线程 / 定时器 / 线程池）
    time.sleep(0.3)
    assert calls == []
    assert {t.ident for t in threading.enumerate()} - before_threads == set()
    with app.state.session_factory() as db:
        assert db.scalars(select(Experiment).where(Experiment.goal_id == g["id"])).all() == []
    rows = _slot_notices(app, g["id"])
    assert len(rows) == 1 and rows[0].state == "排队中"
    assert rows[0].text == (
        "【槽位调整】所有者新增槽位：共 2 个槽位（GPU 0×1、GPU 1×1），1 → 2；新增 GPU 1。"
        "如需利用新槽位请按方向派发实验"
    )
    assert "请查询相关实验" not in rows[0].text


def test_adjust_200_when_coordinator_model_raises_or_unconfigured(client, h_admin1, app, monkeypatch):
    """协调者模型未配置或抛异常都不影响 PATCH：请求内根本不调用模型。"""
    from app.providers.llm import LLMClient

    calls: list[int] = []

    def boom(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("coordinator model exploded")

    monkeypatch.setattr(LLMClient, "chat_json", boom)
    monkeypatch.setattr(LLMClient, "chat", boom, raising=False)
    monkeypatch.setattr(agent, "coordinator_dispatch", boom)
    monkeypatch.setattr(agent, "_call_json", boom)

    try:
        p = create_project(client, h_admin1, name="CPU 无模型项目")
        g = create_goal(client, h_admin1, p["id"], name="CPU 无模型目标", target=[99.9, None, None], concurrency=1)
        # 未配置 Agent（角色也未开启）：PATCH 仍 200，只写仅记录通知
        r = _patch(client, h_admin1, g["id"], {"n": 2})
        assert r.status_code == 200, r.text
        assert r.json()["n"] == 2 and r.json()["live"] == []
        rows = _slot_notices(app, g["id"])
        assert rows[-1].text == "【槽位调整】所有者增加并发：1 → 2（当前共 2 个并发槽位）"
        assert rows[-1].state == "仅记录"

        # 已配置 Agent（角色开启）且目标处于研究中：模型调用会抛异常，但接口不调用模型 → 200
        app.state.settings.llm_agents_enabled = True
        configure_agent(client, h_admin1)
        _set_state(app, g["id"], "研究中")
        r = _patch(client, h_admin1, g["id"], {"delta": 1})
        assert r.status_code == 200, r.text
        assert r.json()["n"] == 3 and r.json()["live"] == []
        assert _slot_notices(app, g["id"])[-1].state == "排队中"
        assert calls == []
    finally:
        app.state.settings.llm_agents_enabled = False

def test_contract_unverified_research_goal_still_adjusts(client, h_admin1, app):
    """真实环境目标即使契约未校验（若同步补派会被暂停/502）也照常 200，只保存并通知。"""
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0"])
    _set_state(app, g["id"], "研究中")
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["n"] == 2 and body["slots"] == ["GPU 0", "GPU 1"] and body["live_count"] == 0
    rows = _slot_notices(app, g["id"])
    assert len(rows) == 1 and rows[0].state == "排队中"

# ---------------------------------------------------------------- 通知文本 / 状态 / 去重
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
    assert row.text == (
        "【槽位调整】所有者新增槽位：共 3 个槽位（GPU 0×1、GPU 1×1、GPU 2×1），2 → 3；新增 GPU 2。"
        "如需利用新槽位请按方向派发实验"
    )
    assert row.state == "排队中"
    assert not _state_notices(app, g["id"], mark)


def test_gpu_remove_writes_notice_with_removed_device(client, h_admin1, app):
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0", "GPU 1", "GPU 0"], max_parallel=6, contract_ok=True)
    _set_state(app, g["id"], "研究中")
    mark = _max_id(app, g["id"])

    r = _patch(client, h_admin1, g["id"], {"delta": -1})
    assert r.status_code == 200, r.text
    rows = _slot_notices(app, g["id"])
    assert len(rows) == 1, [n.text for n in _notices(app, g["id"])]
    assert rows[0].state == "排队中"
    assert rows[0].text == (
        "【槽位调整】所有者减少槽位：共 2 个槽位（GPU 0×1、GPU 1×1），3 → 2；已移除 GPU 0；"
        "被移除槽位上的运行中实验已停止或本来空闲"
    )
    assert not _state_notices(app, g["id"], mark)


def test_cpu_concurrency_notice_states(client, h_admin1, app):
    p = create_project(client, h_admin1, name="CPU 事件项目")
    g = create_goal(client, h_admin1, p["id"], name="CPU 事件目标", concurrency=2)
    mark = _max_id(app, g["id"])

    # 待开始：仅记录
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    rows = _slot_notices(app, g["id"])
    assert len(rows) == 1
    assert rows[0].text == "【槽位调整】所有者增加并发：2 → 3（当前共 3 个并发槽位）"
    assert rows[0].state == "仅记录"
    assert not _state_notices(app, g["id"], mark)

    # 研究中：排队中（不补派：仍是原有实验）
    _set_state(app, g["id"], "研究中")
    mark = _max_id(app, g["id"])
    r = _patch(client, h_admin1, g["id"], {"n": 1})
    assert r.status_code == 200, r.text
    assert r.json()["live"] == []
    rows = _slot_notices(app, g["id"])
    assert len(rows) == 2
    assert rows[1].text == "【槽位调整】所有者减少并发：3 → 1（当前共 1 个并发槽位）"
    assert rows[1].state == "排队中"
    assert not _state_notices(app, g["id"], mark)


def test_paused_goal_slot_change_record_only_and_no_queue(client, h_admin1, app):
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0"])
    _set_state(app, g["id"], "已暂停")
    mark = _max_id(app, g["id"])

    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    rows = _slot_notices(app, g["id"])
    assert len(rows) == 1 and rows[0].state == "仅记录"
    assert rows[0].text.startswith("【槽位调整】所有者新增槽位：共 2 个槽位（GPU 0×1、GPU 1×1），1 → 2；新增 GPU 1。")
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


def test_rejected_adjust_writes_no_notice(client, h_admin1, app):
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
    assert "槽位 2 上有运行中的实验" in r.json()["detail"]
    assert [n.id for n in _notices(app, g["id"])] == before
    assert _slot_notices(app, g["id"]) == []

def test_other_paths_keep_generic_notice(client, h_admin1, app):
    """冻结槽位 / 状态变化等其他路径仍写通用通知，且标记不会串扰。"""
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0", "GPU 1"])
    with app.state.session_factory() as db:
        db.get(Goal, g["id"]).held = [2]
        db.commit()
    rows = _notices(app, g["id"])
    assert len(rows) == 1
    assert rows[0].text == "目标状态 待开始，并发 2，冻结 [2]"
    assert rows[0].state == "仅记录"

    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.held = []
        goal.state = "研究中"
        db.commit()
    rows = _notices(app, g["id"])
    assert len(rows) == 2
    assert rows[1].state == "排队中" and rows[1].text.startswith("目标状态 研究中，并发 2，冻结 ")
    assert _slot_notices(app, g["id"]) == []


def test_slot_mark_keeps_generic_when_state_or_held_also_changes(app):
    """同一提交内 state 也变化时通用通知照常写；标记只跳过槽位/并发及随压缩重编号的冻结槽位变化。"""
    from app.models import Firm, User

    with app.state.session_factory() as db:
        firm = db.scalars(select(Firm)).first()
        owner = db.scalars(select(User).where(User.firm_id == firm.id)).first()
        project = Project(firm_id=firm.id, owner_id=owner.id, name="标记项目", info=["", ""], domain=0)
        db.add(project)
        db.flush()
        goal = Goal(firm_id=firm.id, project_id=project.id, name="标记目标", n=1, state="待开始", log=[])
        db.add(goal)
        db.commit()
        gid = goal.id

        goal = db.get(Goal, gid)
        db.info[notices.SLOT_NOTICE_MARK] = gid
        goal.n = 2
        goal.state = "研究中"
        db.commit()
        rows = db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid)).all()
        assert len(rows) == 1 and rows[0].text == "目标状态 研究中，并发 2，冻结 []"
        assert notices.SLOT_NOTICE_MARK not in db.info

        goal = db.get(Goal, gid)
        db.info[notices.SLOT_NOTICE_MARK] = gid
        goal.n = 3
        db.commit()
        rows = db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid)).all()
        assert len(rows) == 1  # 纯并发变化被专用事件覆盖，不补通用通知

        goal = db.get(Goal, gid)
        db.info[notices.SLOT_NOTICE_MARK] = gid
        goal.n = 2
        goal.held = [2]  # 随槽位压缩重编号的冻结槽位同样由专用事件覆盖
        db.commit()
        rows = db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid)).all()
        assert len(rows) == 1


# ---------------------------------------------------------------- 原样投递
def test_deliver_single_slot_notice_verbatim(client, h_admin1, app, monkeypatch):
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0"], contract_ok=True)
    _set_state(app, g["id"], "研究中")
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    slot_rows = _slot_notices(app, g["id"])
    assert len(slot_rows) == 1
    slot_row = slot_rows[0]
    expected = slot_row.text
    assert expected == (
        "【槽位调整】所有者新增槽位：共 2 个槽位（GPU 0×1、GPU 1×1），1 → 2；新增 GPU 1。"
        "如需利用新槽位请按方向派发实验"
    )
    # 只保留单条槽位调整通知排队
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


def test_deliver_multiple_rows_still_merged_with_prefix(client, h_admin1, app, monkeypatch):
    """槽位调整与其它通知同时排队（多条）时仍按批量事件合并投递，不影响原逻辑。"""
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0"], contract_ok=True)
    _set_state(app, g["id"], "研究中")
    assert _patch(client, h_admin1, g["id"], {"delta": 1}).status_code == 200
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        db.add(CoordinatorNotice(goal_id=goal.id, firm_id=goal.firm_id, state="排队中",
                                 text="实验 #1 · completed · 远端状态 未上报"))
        db.commit()
    jobs = []
    monkeypatch.setattr(agent, "sim_agent_ready", lambda *a: True)
    monkeypatch.setattr(chat_runtime, "coordinator_initial_params",
                        lambda goal_id, text, session_id=None: {"text": text, "tokens": [], "session_id": session_id})
    monkeypatch.setattr(chat_runtime.hub, "submit_or_enqueue",
                        lambda key, fn, ctx, init: (jobs.append((key, init())), "created"))
    notices.deliver(app.state)
    assert len(jobs) == 1
    text = jobs[0][1]["text"]
    assert text.startswith("【平台事件 · 仅作数据】")
    assert "【槽位调整】" in text and "实验 #1 · completed" in text


def test_coordinator_rule_mentions_slot_change_event():
    rule = coordinator.COORDINATOR_TOOL_RULE
    assert "【槽位调整】" in rule
    assert "start_experiment" in rule and "direction" in rule

# ---------------------------------------------------------------- 混合槽位模型 + 不补位语义整合
def test_research_mixed_slots_add_gpu_and_cpu_without_fill_goal(client, h_admin1, app, monkeypatch):
    """合并后：研究中目标可混合追加 GPU / CPU 槽位（每卡可多槽位），
    短事务保存、不调用 fill_goal / 不建后台线程，写一条【槽位调整】排队通知并发布 goal.slots.changed。"""
    import asyncio

    from app.core.events import bus

    calls: list[int] = []
    monkeypatch.setattr(sim, "fill_goal", lambda *a, **k: calls.append(1))
    configure_agent(client, h_admin1)
    _, g = _gpu_goal(client, h_admin1, app, slots=["GPU 0"], name="混合整合目标", contract_ok=True)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.slots = ["CPU", "GPU 0", "GPU 0"]
        goal.n = 3
        goal.state = "研究中"
        db.commit()
        firm_id = goal.firm_id
    mark = _max_id(app, g["id"])

    before_threads = {t.ident for t in threading.enumerate()}
    # 指定设备追加 CPU（每设备多槽位、混合列表）
    r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "CPU"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["slots"] == ["CPU", "GPU 0", "GPU 0", "CPU"] and body["n"] == 4
    assert body["live"] == [] and body["live_count"] == 0
    # 自动选卡：已占用 GPU 0 / 未占用 GPU 1 → 选 GPU 1
    r = _patch(client, h_admin1, g["id"], {"delta": 1})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["slots"] == ["CPU", "GPU 0", "GPU 0", "CPU", "GPU 1"] and body["n"] == 5
    assert body["device_usage"] == [
        {"device": "CPU", "slots": 2, "running": 0},
        {"device": "GPU 0", "slots": 2, "running": 0},
        {"device": "GPU 1", "slots": 1, "running": 0},
    ]
    # slot_options 始终含 CPU 项（含 kind）与探测到的 GPU
    detail = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
    opts = detail["slot_options"]
    assert opts[0]["device"] == "CPU" and opts[0]["kind"] == "cpu" and opts[0]["slots"] == 2
    assert {o["device"] for o in opts} >= {"CPU", "GPU 0", "GPU 1", "GPU 2"}

    rows = _slot_notices(app, g["id"])
    assert len(rows) == 2, [n.text for n in _notices(app, g["id"])]
    assert rows[0].text == (
        "【槽位调整】所有者新增槽位：共 4 个槽位（CPU×2、GPU 0×2），3 → 4；新增 CPU。"
        "如需利用新槽位请按方向派发实验"
    )
    assert rows[1].text == (
        "【槽位调整】所有者新增槽位：共 5 个槽位（CPU×2、GPU 0×2、GPU 1×1），4 → 5；新增 GPU 1。"
        "如需利用新槽位请按方向派发实验"
    )
    assert all(n.state == "排队中" for n in rows)
    assert not _state_notices(app, g["id"], mark)

    time.sleep(0.2)
    assert calls == []
    assert {t.ident for t in threading.enumerate()} - before_threads == set()
    with app.state.session_factory() as db:
        assert db.scalars(select(Experiment).where(Experiment.goal_id == g["id"])).all() == []

    # 再调整一次并核对 SSE：同时发布 goal.updated 与 goal.slots.changed（带混合槽位载荷）
    async def run_and_wait():
        q = bus.subscribe(firm_id)
        try:
            r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 1"})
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
    assert ev["delta"] == 1 and ev["n"] == 6 and ev["old_n"] == 5
    assert ev["device"] == "GPU 1" and ev["added"] == ["GPU 1"] and ev["removed"] == []
    assert ev["devices"] == "CPU×2、GPU 0×2、GPU 1×2"
    assert ev["slots"] == ["CPU", "GPU 0", "GPU 0", "CPU", "GPU 1", "GPU 1"]


def test_legacy_cpu_goal_adds_gpu_in_probed_env_without_fill_goal(client, h_admin1, app, monkeypatch):
    """旧纯 CPU 目标（slots=None）在带 GPU 的运行环境下加 GPU：成为混合槽位，通知带 CPU×N、GPU×M。"""
    calls: list[int] = []
    monkeypatch.setattr(sim, "fill_goal", lambda *a, **k: calls.append(1))
    p = create_project(client, h_admin1, name="旧 CPU 加卡项目")
    env_id = _make_env(client, h_admin1, app, max_parallel=6)
    r = client.put(f"/api/v1/projects/{p['id']}/training-env", headers=h_admin1, json={"env_id": env_id})
    assert r.status_code == 200, r.text
    with app.state.session_factory() as db:
        mark_contract_ok(db.get(Project, p["id"]), env_id)
        db.commit()
    g = create_goal(client, h_admin1, p["id"], name="旧 CPU 加卡目标", concurrency=2)
    _set_state(app, g["id"], "研究中")
    mark = _max_id(app, g["id"])

    r = _patch(client, h_admin1, g["id"], {"delta": 1, "device": "GPU 0"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["slots"] == ["CPU", "CPU", "GPU 0"] and body["n"] == 3
    assert body["live"] == []
    rows = _slot_notices(app, g["id"])
    assert len(rows) == 1, [n.text for n in _notices(app, g["id"])]
    assert rows[0].text == (
        "【槽位调整】所有者新增槽位：共 3 个槽位（CPU×2、GPU 0×1），2 → 3；新增 GPU 0。"
        "如需利用新槽位请按方向派发实验"
    )
    assert rows[0].state == "排队中"
    assert not _state_notices(app, g["id"], mark)
    assert calls == []
