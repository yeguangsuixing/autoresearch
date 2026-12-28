import copy

from tests.conftest import DEFAULT_ROWS, configure_agent, create_goal, create_project


def _start(client, headers, goal_id):
    return client.post(f"/api/v1/goals/{goal_id}/start", headers=headers)


def _tick(client, headers):
    r = client.post("/api/v1/sim/tick", headers=headers)
    assert r.status_code == 200, r.text


def _detail(client, headers, goal_id):
    r = client.get(f"/api/v1/goals/{goal_id}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _wait_state(client, headers, goal_id, state, timeout=8.0):
    """暂停 / 恢复 / 终止在后台执行：轮询直到到达最终状态。"""
    import time

    deadline = time.time() + timeout
    d = _detail(client, headers, goal_id)
    while d["state"] != state and time.time() < deadline:
        time.sleep(0.05)
        d = _detail(client, headers, goal_id)
    assert d["state"] == state, f"state={d['state']} expected {state}"
    return d


def test_goal_validation_and_start_requires_agent(client, h_admin1):
    p = create_project(client, h_admin1, name="校验项目")
    pid = p["id"]
    r = client.post("/api/v1/goals", headers=h_admin1, json={"project_id": pid, "name": "g", "target": [99.9, None, None], "tests": [], "concurrency": 2})
    assert r.status_code == 422
    r = client.post("/api/v1/goals", headers=h_admin1, json={"project_id": pid, "name": "g", "target": [None, None, None], "tests": [["基准测试集", "/data/test"]], "concurrency": 2})
    assert r.status_code == 422
    r = client.post("/api/v1/goals", headers=h_admin1, json={"project_id": pid, "name": "g", "target": [99.9, None, None], "tests": [["不存在", "/x"]], "concurrency": 2})
    assert r.status_code == 422
    r = client.post("/api/v1/goals", headers=h_admin1, json={"project_id": pid, "name": "g", "target": [99.9, None, None], "tests": [["基准测试集", "/data/test"]], "slots": ["TPU 0"]})
    assert r.status_code == 422
    p2 = create_project(client, h_admin1, name="指标项目", task="CNN 图像分类")
    g = create_goal(client, h_admin1, p2["id"], name="g1", target=[99.9, None, None], concurrency=2)
    r = _start(client, h_admin1, g["id"])
    assert r.status_code == 409 and "AGENT_NOT_CONFIGURED" in r.json()["detail"]
    assert client.post(f"/api/v1/goals/{g['id']}/pause", headers=h_admin1).status_code == 409
    assert client.post(f"/api/v1/goals/{g['id']}/resume", headers=h_admin1).status_code == 409
    configure_agent(client, h_admin1, templates=["A0", "A1", "派发模板-自定义", "对话模板-自定义"])
    r = _start(client, h_admin1, g["id"])
    assert r.status_code == 200
    body = r.json()
    assert body["state"] == "研究中" and len(body["live"]) == 2
    assert body["name"] == "g1"
    assert all("派发模板-自定义" in x["prompt_snapshot"] for x in body["live"])
    assert "【协调者 → 执行者 Agent】" in body["live"][0]["prompt_snapshot"]
    assert _start(client, h_admin1, g["id"]).status_code == 409


def test_gpu_slots_dispatch_and_refill_keep_devices(client, h_admin1):
    from collections import Counter

    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="GPU项目")
    slots = ["GPU 0", "GPU 0", "GPU 2", "GPU 2", "GPU 2"]
    g = create_goal(client, h_admin1, p["id"], name="GPU目标", target=[99.9, None, None], slots=slots)
    assert g["n"] == 5 and g["slots"] == slots
    r = _start(client, h_admin1, g["id"])
    assert r.status_code == 200
    body = r.json()
    live = body["live"]
    assert len(live) == 5
    assert sorted(x["device"] for x in live) == sorted(slots)
    assert [x["slot"] for x in live] == [1, 2, 3, 4, 5]
    assert [x["device"] for x in live] == slots
    assert "GPU 2" in live[4]["prompt_snapshot"]
    slot_device_before = {x["serial"]: (x["slot"], x["device"]) for x in live}
    first_serial = live[0]["serial"]
    replaced = None
    for _ in range(120):
        _tick(client, h_admin1)
        d = _detail(client, h_admin1, g["id"])
        new_live = d["live"]
        if len(new_live) == 5 and all(x["serial"] != first_serial for x in new_live):
            replaced = d
            break
        if any(x["serial"] > max(slot_device_before) for x in new_live):
            replaced = d
            break
    assert replaced is not None
    assert replaced["state"] == "研究中"
    assert len(replaced["live"]) == 5
    assert Counter(x["device"] for x in replaced["live"]) == Counter({"GPU 0": 2, "GPU 2": 3})
    for x in replaced["live"]:
        assert slots[x["slot"] - 1] == x["device"]
    # GPU 目标也支持增减槽位：模拟模式（未绑定环境）补当前最少的卡（GPU 0 用了 2 次、GPU 2 用了 3 次）
    r = client.patch(f"/api/v1/goals/{g['id']}/concurrency", headers=h_admin1, json={"delta": 1})
    assert r.status_code == 200, r.text
    grown = r.json()
    assert grown["n"] == 6 and grown["slots"] == slots + ["GPU 0"]
    assert "调整槽位 5 → 6（新增 GPU 0）" in grown["log"]
    r = client.post(f"/api/v1/goals/{g['id']}/terminate", headers=h_admin1)
    assert r.status_code == 200 and r.json()["state"] in ("终止中", "已终止")
    assert _wait_state(client, h_admin1, g["id"], "已终止")["live"] == []
    listr = client.get(f"/api/v1/goals/{g['id']}/experiments?page_size=100", headers=h_admin1).json()
    assert any(x["result"] == "中断" for x in listr["items"])


def test_cpu_concurrency_pause_resume_and_terminate(client, h_admin1):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="CPU项目")
    g = create_goal(client, h_admin1, p["id"], name="并发目标", target=[99.9, None, None], concurrency=2)
    assert g["n"] == 2
    assert client.patch(f"/api/v1/goals/{g['id']}/concurrency", headers=h_admin1, json={"delta": 1}).json()["n"] == 3
    r = _start(client, h_admin1, g["id"])
    assert len(r.json()["live"]) == 3
    r = client.patch(f"/api/v1/goals/{g['id']}/concurrency", headers=h_admin1, json={"n": 2})
    assert r.status_code == 200 and r.json()["n"] == 2 and len(r.json()["live"]) == 3
    r = client.post(f"/api/v1/goals/{g['id']}/pause", headers=h_admin1)
    assert r.status_code == 200 and r.json()["state"] in ("暂停中", "已暂停")
    assert _wait_state(client, h_admin1, g["id"], "已暂停")["state"] == "已暂停"
    for _ in range(100):
        _tick(client, h_admin1)
        d = _detail(client, h_admin1, g["id"])
        if d["hist_count"] >= 1:
            break
    assert d["state"] == "已暂停" and d["live_count"] <= 2
    for _ in range(200):
        _tick(client, h_admin1)
        d = _detail(client, h_admin1, g["id"])
        if d["live_count"] == 0:
            break
    assert d["live_count"] == 0 and d["state"] == "已暂停"
    r = client.post(f"/api/v1/goals/{g['id']}/resume", headers=h_admin1)
    assert r.status_code == 200 and r.json()["state"] in ("恢复中", "研究中")
    d = _wait_state(client, h_admin1, g["id"], "研究中")
    assert d["live_count"] == 2
    r = client.post(f"/api/v1/goals/{g['id']}/terminate", headers=h_admin1)
    assert r.status_code == 200 and r.json()["state"] in ("终止中", "已终止")
    d = _wait_state(client, h_admin1, g["id"], "已终止")
    assert d["live_count"] == 0
    assert client.post(f"/api/v1/goals/{g['id']}/resume", headers=h_admin1).status_code == 409
    # 已终止的历史目标仍允许所有者增减槽位 / 并发（不重新派发实验）
    r = client.patch(f"/api/v1/goals/{g['id']}/concurrency", headers=h_admin1, json={"delta": 1})
    assert r.status_code == 200, r.text
    assert r.json()["n"] == 3 and r.json()["state"] == "已终止" and r.json()["live_count"] == 0


def test_partial_halt_freeze_slot_and_resume_with_new_dataset(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="干预项目")
    g = create_goal(client, h_admin1, p["id"], name="干预目标", target=[99.9, None, None], concurrency=3)
    _start(client, h_admin1, g["id"])
    d = _detail(client, h_admin1, g["id"])
    assert len(d["live"]) == 3
    r = client.post(f"/api/v1/goals/{g['id']}/interventions", headers=h_admin1, json={"action": "guidance", "guide": "优先验证新增数据"})
    assert r.status_code == 200 and r.json()["guide"] == "优先验证新增数据" and len(r.json()["live"]) == 3
    victim = d["live"][1]
    r = client.post(f"/api/v1/goals/{g['id']}/interventions", headers=h_admin1, json={"action": "halt_selected", "experiment_ids": [victim["id"]]})
    assert r.status_code == 200
    body = r.json()
    assert body["held"] == [victim["slot"]]
    assert body["state"] == "研究中"
    assert len(body["live"]) == 2 and all(x["slot"] != victim["slot"] for x in body["live"])
    exps = client.get(f"/api/v1/goals/{g['id']}/experiments?page_size=100", headers=h_admin1).json()["items"]
    stopped = next(x for x in exps if x["id"] == victim["id"])
    assert stopped["result"] == "中断" and "人工干预" in stopped["note"]
    r = client.post(f"/api/v1/goals/{g['id']}/interventions", headers=h_admin1, json={"action": "halt_selected", "experiment_ids": [victim["id"]]})
    assert r.status_code == 409
    assert client.patch(f"/api/v1/goals/{g['id']}/concurrency", headers=h_admin1, json={"delta": 1}).status_code == 409
    # 停止实验会进入 10 分钟兜底窗口（dispatch_hold_until）；本用例只验证解冻后的补位，先手动解除
    with app.state.session_factory() as db:
        from app.models import Goal

        db.get(Goal, g["id"]).dispatch_hold_until = None
        db.commit()
    for _ in range(120):
        _tick(client, h_admin1)
        d = _detail(client, h_admin1, g["id"])
        if len(d["live"]) == 2 and any(x["serial"] > body["serial"] for x in d["live"]):
            break
    assert d["held"] == [victim["slot"]]
    assert len(d["live"]) == 2 and all(x["slot"] != victim["slot"] for x in d["live"])
    fresh = [x for x in d["live"] if x["serial"] > body["serial"]]
    assert fresh and all("优先验证新增数据" in x["prompt_snapshot"] for x in fresh)
    r = client.post(f"/api/v1/goals/{g['id']}/interventions", headers=h_admin1, json={"action": "halt_all"})
    assert r.status_code == 200
    locked = r.json()
    assert locked["state"] == "干预中" and sorted(locked["held"]) == [1, 2, 3] and locked["live"] == []
    rows2 = copy.deepcopy(DEFAULT_ROWS)
    rows2.append(["人工新增", "本地", "/data/human", 4, 0, ""])
    r = client.put(f"/api/v1/projects/{p['id']}/datasets", headers=h_admin1, json={"rows": rows2})
    assert r.status_code == 200 and r.json()["dataset_version"] == 2
    r = client.post(f"/api/v1/goals/{g['id']}/interventions", headers=h_admin1, json={"action": "resume"})
    assert r.status_code == 200
    assert r.json()["state"] in ("恢复中", "研究中")
    resumed = _wait_state(client, h_admin1, g["id"], "研究中")
    assert resumed["held"] == [] and resumed["live_count"] == 3
    assert len(resumed["live"]) == 3
    assert all(x["dataset"]["ver"] == 2 for x in resumed["live"])
    assert all("优先验证新增数据" in x["prompt_snapshot"] for x in resumed["live"])
    with app.state.session_factory() as db:
        from app.models import Goal

        goal = db.get(Goal, g["id"])
        assert goal.dataset["ver"] == 2


def test_revise_goal_and_intervention_state(client, h_admin1):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="修订项目")
    g = create_goal(client, h_admin1, p["id"], name="原目标", target=[99.9, None, None], concurrency=2)
    _start(client, h_admin1, g["id"])
    payload = {"name": "修订目标", "target": [98, 97, 10], "tests": [["基准测试集", "/data/test"]], "concurrency": 3}
    r = client.post(f"/api/v1/goals/{g['id']}/revise", headers=h_admin1, json=payload)
    assert r.status_code == 409
    r = client.post(f"/api/v1/goals/{g['id']}/interventions", headers=h_admin1, json={"action": "halt_all", "guide": "保留指导"})
    assert r.status_code == 200 and r.json()["state"] == "干预中"
    r = client.post(f"/api/v1/goals/{g['id']}/revise", headers=h_admin1, json=payload)
    assert r.status_code == 200
    new_goal = r.json()
    assert new_goal["state"] == "待开始" and new_goal["from_goal_id"] == g["id"]
    assert new_goal["guide"] == "保留指导" and new_goal["n"] == 3 and new_goal["target"] == [98, 97, 10]
    assert new_goal["version"] == g["version"] + 1
    old = _detail(client, h_admin1, g["id"])
    assert old["state"] == "已修订"
    assert "已创建修订目标" in old["log"][0]
    r = _start(client, h_admin1, new_goal["id"])
    assert r.status_code == 200 and len(r.json()["live"]) == 3
    other = client.post(f"/api/v1/goals/{g['id']}/revise", headers=client.get("/api/v1/auth/me").headers, json=payload)
    assert other.status_code == 401


def test_tick_and_halt_all_do_not_interleave(client, h_admin1, app):
    import threading
    import time

    from app.services.goals import run_tick

    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="并发锁项目")
    g = create_goal(client, h_admin1, p["id"], name="并发锁目标", target=[99.9, None, None], concurrency=3)
    assert _start(client, h_admin1, g["id"]).status_code == 200
    stop = threading.Event()

    def ticker():
        while not stop.is_set():
            with app.state.session_factory() as db:
                run_tick(db)
            time.sleep(0.001)

    t = threading.Thread(target=ticker)
    t.start()
    time.sleep(0.05)
    r = client.post(f"/api/v1/goals/{g['id']}/interventions", headers=h_admin1, json={"action": "halt_all"})
    assert r.status_code == 200
    time.sleep(0.08)
    stop.set()
    t.join(timeout=5)
    body = _detail(client, h_admin1, g["id"])
    assert body["state"] == "干预中"
    assert body["live"] == []
    assert sorted(body["held"]) == [1, 2, 3]
    exps = client.get(f"/api/v1/goals/{g['id']}/experiments?page_size=100", headers=h_admin1).json()
    assert all(x["result"] == "中断" for x in exps["items"])


def test_start_commits_state_before_dispatch_and_reverts_on_failure(client, app, h_admin1, monkeypatch):
    """「开始研究」先提交状态再派发：模型失败时目标退回待开始并记录失败，不残留「研究中」。"""
    from app.models import Goal

    p = create_project(client, h_admin1, name="开始失败项目")
    g = create_goal(client, h_admin1, p["id"], name="开始失败目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    configure_agent(client, h_admin1)
    monkeypatch.setattr(app.state.settings, "llm_agents_enabled", True)

    from app.services import agent as agent_svc

    # 协调者派发时模型调用失败
    monkeypatch.setattr(agent_svc, "coordinator_dispatch", lambda *a, **k: (None, type("R", (), {
        "status": "error", "model": "demo", "error": "coordinator down",
    })()))

    r = client.post(f"/api/v1/goals/{gid}/start", headers=h_admin1)
    assert r.status_code == 502, r.text
    assert "coordinator down" in r.json()["detail"]

    detail = _detail(client, h_admin1, gid)
    assert detail["state"] == "待开始"
    assert detail["live"] == []
    assert any("开始研究失败" in line for line in detail["log"])
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        assert goal.state == "待开始"
        assert goal.serial == 0


def test_resume_dispatch_failure_returns_to_paused(client, app, h_admin1, monkeypatch):
    """恢复研究先提交「研究中」再派发：派发失败时退回「已暂停」并记录「恢复派发失败」。"""
    from app.models import Goal
    from app.services import agent as agent_svc

    p = create_project(client, h_admin1, name="恢复失败项目")
    g = create_goal(client, h_admin1, p["id"], name="恢复失败目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    with app.state.session_factory() as db:
        row = db.get(Goal, gid)
        row.state = "已暂停"
        db.commit()
    configure_agent(client, h_admin1)
    monkeypatch.setattr(app.state.settings, "llm_agents_enabled", True)
    monkeypatch.setattr(agent_svc, "coordinator_dispatch", lambda *a, **k: (None, type("R", (), {
        "status": "error", "model": "demo", "error": "coordinator down",
    })()))

    r = client.post(f"/api/v1/goals/{gid}/resume", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert r.json()["state"] in ("恢复中", "已暂停")
    d = _wait_state(client, h_admin1, gid, "已暂停")
    assert d["live"] == []
    assert any("恢复派发失败" in line for line in d["log"])
    with app.state.session_factory() as db:
        assert db.get(Goal, gid).state == "已暂停"
