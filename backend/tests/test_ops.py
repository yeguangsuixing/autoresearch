"""运维平台后端测试：事件记录、查询过滤与租户隔离、总览统计及后台动作埋点。"""

import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app.db.base import utcnow
from app.models import DataBreedingTask, Experiment, Firm, Goal, OpsEvent, Project, User
from app.services import ops, remote_ssh, sim
from app.services import research_director as rd
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import chat_body
from tests.test_data_breeding import FakeRemote, _poll, _ready_project, _start, _task
from tests.test_research_director import _wait_status, strategy_json


@pytest.fixture
def install_llm(app):
    def install(handler):
        app.state.llm_transport = httpx.MockTransport(handler)
        return app.state.llm_transport

    yield install
    app.state.llm_transport = None


@pytest.fixture
def fake(monkeypatch):
    remote = FakeRemote()
    for name in ("write_file", "read_file", "read_range", "run"):
        monkeypatch.setattr(remote_ssh, name, getattr(remote, name))
    return remote


def _firm_id(app, name="星河智能") -> int:
    with app.state.session_factory() as db:
        fid = db.scalar(select(Firm.id).where(Firm.name == name))
        assert fid is not None
        return fid


def _add_event(app, **kwargs) -> int:
    with app.state.session_factory() as db:
        event = ops.record_event(db, **kwargs)
        db.commit()
        assert event is not None
        return event.id


def _events(app, **where) -> list[OpsEvent]:
    with app.state.session_factory() as db:
        stmt = select(OpsEvent)
        for key, value in where.items():
            stmt = stmt.where(getattr(OpsEvent, key) == value)
        return list(db.scalars(stmt.order_by(OpsEvent.id)).all())


# ---------------------------------------------------------------- 1. 访问控制与租户隔离
def test_ops_access_control_and_tenant_scope(client, app, h_member1, h_admin1, h_admin2, h_platform):
    f1 = _firm_id(app, "星河智能")
    f2 = _firm_id(app, "云川声学")
    _add_event(app, category="system", action="test.f1", summary="企业一事件", firm_id=f1)
    _add_event(app, category="system", action="test.f2", summary="企业二事件", firm_id=f2)
    _add_event(app, category="system", action="test.none", summary="无企业事件", firm_id=None)

    # 普通成员不可访问
    assert client.get("/api/v1/ops/events", headers=h_member1).status_code == 403
    assert client.get("/api/v1/ops/overview", headers=h_member1).status_code == 403

    # 企业管理员仅见本企业事件
    r1 = client.get("/api/v1/ops/events", headers=h_admin1)
    assert r1.status_code == 200, r1.text
    actions1 = [i["action"] for i in r1.json()["items"]]
    assert actions1 == ["test.f1"]
    assert r1.json()["total"] == 1

    r2 = client.get("/api/v1/ops/events", headers=h_admin2)
    assert r2.status_code == 200, r2.text
    assert [i["action"] for i in r2.json()["items"]] == ["test.f2"]

    # 平台管理员可见全部
    rp = client.get("/api/v1/ops/events", headers=h_platform)
    assert rp.status_code == 200, rp.text
    actions_p = {i["action"] for i in rp.json()["items"]}
    assert {"test.f1", "test.f2", "test.none"} <= actions_p


# ---------------------------------------------------------------- 2. 列表过滤与分页
def test_list_events_filters_order_and_pagination(client, app, h_admin1, h_admin2):
    p = create_project(client, h_admin1, name="运维过滤项目")
    g = create_goal(client, h_admin1, p["id"], name="运维过滤目标", concurrency=1)
    pid, gid = p["id"], g["id"]
    other = create_project(client, h_admin1, name="另一个项目")
    f1 = _firm_id(app)

    ids = [
        _add_event(app, category="strategy", action="strategy.generate", summary="独特关键词 Needle 一",
                   firm_id=f1, project_id=pid, goal_id=gid),
        _add_event(app, category="dispatch", action="experiment.dispatch", summary="派发实验",
                   firm_id=f1, project_id=pid, goal_id=gid),
        _add_event(app, category="strategy", action="strategy.generate", summary="策略失败",
                   status="error", firm_id=f1, project_id=pid, goal_id=gid),
        _add_event(app, category="system", action="storage.cleanup", summary="其他项目事件",
                   firm_id=f1, project_id=other["id"]),
    ]

    base = "/api/v1/ops/events"
    body = client.get(base, headers=h_admin1).json()
    assert body["total"] == 4
    assert [i["id"] for i in body["items"]] == sorted(ids, reverse=True)  # id 倒序
    assert body["categories"] and body["statuses"]
    item = next(i for i in body["items"] if i["id"] == ids[0])
    assert item["category_label"] == "战略与规划" and item["status_label"] == "成功"
    assert item["actor_label"] == "系统"
    assert item["project_name"] == "运维过滤项目" and item["goal_name"] == "运维过滤目标"
    assert isinstance(item["detail"], dict) and item["created_at"]

    # category / status / project_id / goal_id
    r = client.get(base, headers=h_admin1, params={"category": "strategy"})
    assert [i["id"] for i in r.json()["items"]] == [ids[2], ids[0]]
    r = client.get(base, headers=h_admin1, params={"status": "error"})
    assert [i["id"] for i in r.json()["items"]] == [ids[2]]
    r = client.get(base, headers=h_admin1, params={"project_id": other["id"]})
    assert [i["id"] for i in r.json()["items"]] == [ids[3]]
    r = client.get(base, headers=h_admin1, params={"goal_id": gid, "category": "dispatch"})
    assert [i["id"] for i in r.json()["items"]] == [ids[1]]

    # q 对 summary / action 做大小写不敏感匹配
    r = client.get(base, headers=h_admin1, params={"q": "needle"})
    assert r.json()["total"] == 1 and r.json()["items"][0]["id"] == ids[0]
    r = client.get(base, headers=h_admin1, params={"q": "STORAGE"})
    assert r.json()["total"] == 1 and r.json()["items"][0]["id"] == ids[3]

    # 分页
    page = client.get(base, headers=h_admin1, params={"limit": 2, "offset": 0}).json()
    assert page["total"] == 4 and page["limit"] == 2 and page["offset"] == 0
    assert [i["id"] for i in page["items"]] == [ids[3], ids[2]]
    page2 = client.get(base, headers=h_admin1, params={"limit": 2, "offset": 2}).json()
    assert [i["id"] for i in page2["items"]] == [ids[1], ids[0]]
    # limit 钳制到 1..200
    assert client.get(base, headers=h_admin1, params={"limit": 0}).json()["limit"] == 1
    assert client.get(base, headers=h_admin1, params={"limit": 999}).json()["limit"] == 200

    # 空值忽略、未知类别 / 状态 422
    assert client.get(base, headers=h_admin1, params={"category": ""}).json()["total"] == 4
    r = client.get(base, headers=h_admin1, params={"category": "unknown"})
    assert r.status_code == 422 and "未知类别" in r.json()["detail"]
    r = client.get(base, headers=h_admin1, params={"status": "unknown"})
    assert r.status_code == 422 and "未知状态" in r.json()["detail"]

    # 跨企业管理员查不到本企业事件
    assert client.get(base, headers=h_admin2).json()["total"] == 0


# ---------------------------------------------------------------- 3. record_event 行为
def test_record_event_infers_firm_and_serializes_detail(app, client, h_admin1):
    p = create_project(client, h_admin1, name="归属项目")
    g = create_goal(client, h_admin1, p["id"], name="归属目标", concurrency=1)
    f1 = _firm_id(app)

    class Odd:
        def __str__(self):
            return "odd-value"

    with app.state.session_factory() as db:
        by_goal = ops.record_event(
            db, category="experiment", action="x" * 120, summary="长摘要" * 200,
            goal_id=g["id"], detail={"obj": Odd(), "set": {1, 2}, "nan": float("nan"), "nested": {"ok": True}},
        )
        by_project = ops.record_event(db, category="unknown", action="a.b", summary="s", status="weird",
                                      actor="someone", project_id=p["id"])
        db.commit()
        assert by_goal.firm_id == f1 and by_goal.project_id == p["id"] and by_goal.goal_id == g["id"]
        assert len(by_goal.action) == 80 and len(by_goal.summary) == 500
        assert by_goal.category == "experiment"
        json.dumps(by_goal.detail)  # 可 JSON 序列化
        assert by_goal.detail["obj"] == "odd-value"
        assert by_goal.detail["nested"] == {"ok": True}
        assert isinstance(by_goal.detail["nan"], str)
        assert by_project.firm_id == f1
        assert by_project.category == "system" and by_project.status == "ok" and by_project.actor == "system"


# ---------------------------------------------------------------- 4. 总览
def test_ops_overview_counts_and_recent(client, app, h_admin1, h_admin2):
    p = create_project(client, h_admin1, name="总览项目")
    g = create_goal(client, h_admin1, p["id"], name="总览目标", concurrency=1)
    f1 = _firm_id(app)

    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.state = "研究中"
        db.add(Experiment(firm_id=f1, goal_id=g["id"], serial=1, kind=0, slot=1, state="running"))
        db.add(DataBreedingTask(firm_id=f1, project_id=p["id"], name="繁衍任务", status="pending",
                                source_path="/data/train"))
        db.add(OpsEvent(firm_id=f1, category="system", action="old.event", summary="两天前",
                        created_at=utcnow() - timedelta(days=2)))
        db.commit()

    _add_event(app, category="dispatch", action="experiment.dispatch", status="ok", summary="派发成功",
               firm_id=f1, project_id=p["id"], goal_id=g["id"])
    _add_event(app, category="experiment", action="experiment.finish", status="error", summary="实验失败",
               firm_id=f1, project_id=p["id"], goal_id=g["id"])
    _add_event(app, category="system", action="experiment.reconcile", status="info", summary="启动对账",
               firm_id=f1)

    r = client.get("/api/v1/ops/overview", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    counts = body["counts"]
    assert counts["running_experiments"] == 1
    assert counts["active_goals"] == 1
    assert counts["running_breeding"] == 1
    assert counts["events_24h"] == 3  # 两天前的事件不计入
    assert counts["errors_24h"] == 1 and counts["ok_24h"] == 1 and counts["info_24h"] == 1

    cats = {c["key"]: c for c in body["categories"]}
    assert cats["dispatch"]["label"] == "派发与调度"
    assert cats["dispatch"]["count_24h"] == 1 and cats["dispatch"]["error_count_24h"] == 0
    assert cats["experiment"]["error_count_24h"] == 1
    assert cats["system"]["count_24h"] == 1
    assert cats["breeding"]["count_24h"] == 0

    assert [e["action"] for e in body["recent_errors"]] == ["experiment.finish"]
    assert len(body["recent_events"]) == 4  # 最近 10 条不限于 24 小时
    assert body["recent_events"][0]["action"] == "experiment.reconcile"
    assert body["recent_events"][-1]["action"] == "old.event"
    assert isinstance(body["background_jobs"], list)
    assert body["statuses"] and body["actors"]["model_expert"] == "模型训练专家"
    assert body["server"]["uptime_seconds"] >= 0
    assert body["server"]["started_at"] and body["server"]["generated_at"]
    assert body["server"]["tick_seconds"] is not None
    assert isinstance(body["server"]["sim_autostart"], bool)
    # 统一后台调度状态：每个注册任务带运行状态字段
    scheduler_items = {item["name"]: item for item in body["scheduler"]}
    assert {
        "tick", "scheduler_guard", "selfcheck", "ask_timeout", "breeding_poll",
        "storage_sampler", "notice_webhook", "stop_fallback", "scheduled_messages", "daily_digest",
    } <= set(scheduler_items)
    tick_item = scheduler_items["tick"]
    assert {"name", "interval", "enabled", "last_run_at", "last_error", "runs", "errors", "last_duration_ms"} <= set(tick_item)

    # 其他企业看不到上述数据
    other = client.get("/api/v1/ops/overview", headers=h_admin2).json()
    assert other["counts"]["running_experiments"] == 0
    assert other["counts"]["active_goals"] == 0
    assert other["counts"]["running_breeding"] == 0
    assert other["counts"]["events_24h"] == 0
    assert other["recent_events"] == []


# ---------------------------------------------------------------- 5. 后台动作埋点
def test_strategy_generation_records_ops_event(app, client, h_admin1, install_llm):
    p = create_project(client, h_admin1, name="运维战略项目")
    g = create_goal(client, h_admin1, p["id"], name="运维战略目标", target=[99.9, None, None], concurrency=1)
    pid, gid = p["id"], g["id"]
    configure_agent(client, h_admin1, model="director-model", context_tokens=32000)
    install_llm(lambda request: httpx.Response(200, json=chat_body(strategy_json(gid), model="director-model")))

    r = client.post(f"/api/v1/projects/{pid}/strategy/generate", headers=h_admin1, json={"goal_id": gid})
    assert r.status_code == 200, r.text
    st = _wait_status(client, h_admin1, pid, goal_id=gid)
    assert st["finished"] and st["error"] == ""
    rd._strategy_jobs.pop((pid, gid), None)  # 清理模块级任务状态，避免影响后续用例

    events = _events(app, action="strategy.generate")
    assert len(events) == 1
    ev = events[0]
    assert ev.category == "strategy" and ev.status == "ok" and ev.actor == "model_expert"
    assert ev.goal_id == gid and ev.project_id == pid and ev.firm_id == _firm_id(app)
    assert "目标「运维战略目标」" in ev.summary and "v1" in ev.summary
    assert ev.detail["version"] == 1 and ev.detail["model"] == "director-model"

    # 模型失败也记录一条 error 事件（仍写入 error 行并抛 502）
    with app.state.session_factory() as db:
        user = db.get(User, client.get("/api/v1/auth/me", headers=h_admin1).json()["id"])
        install_llm(lambda request: httpx.Response(500, json={"error": {"message": "director exploded"}}))
        with pytest.raises(Exception) as ei:
            rd.generate_strategy(db, user, pid, app.state.settings, goal_id=gid,
                                 transport=app.state.llm_transport)
        assert getattr(ei.value, "status_code", None) == 502
    events = _events(app, action="strategy.generate")
    assert len(events) == 2
    assert events[-1].status == "error" and "director exploded" in events[-1].summary


def test_experiment_dispatch_and_finish_record_events(app, client, h_admin1):
    p = create_project(client, h_admin1, name="运维派发项目")
    g = create_goal(client, h_admin1, p["id"], name="运维派发目标", target=[99.9, None, None], concurrency=1)
    f1 = _firm_id(app)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        project = db.get(Project, p["id"])
        goal.state = "研究中"
        added = sim.fill_goal(db, goal, project, settings=app.state.settings)
        db.commit()
        assert added == 1
        dispatch = db.scalar(
            select(OpsEvent).where(OpsEvent.action == "experiment.dispatch").order_by(OpsEvent.id.desc())
        )
        assert dispatch is not None
        assert dispatch.category == "dispatch" and dispatch.status == "ok"
        assert dispatch.goal_id == g["id"] and dispatch.project_id == p["id"] and dispatch.firm_id == f1
        assert "#1" in dispatch.summary

        exp = db.scalar(select(Experiment).where(Experiment.goal_id == g["id"], Experiment.state == "running"))
        assert exp is not None
        sim.finish_experiment(db, goal, exp, settings=None)
        db.commit()
        finish = db.scalar(
            select(OpsEvent).where(OpsEvent.action == "experiment.finish").order_by(OpsEvent.id.desc())
        )
        assert finish is not None
        assert finish.category == "experiment" and finish.goal_id == g["id"]
        assert finish.detail["serial"] == 1 and finish.detail["result"] == exp.result
        assert "#1" in finish.summary


def test_breeding_start_finish_register_and_cancel_record_events(app, client, fake, h_admin1):
    project, _env = _ready_project(client, h_admin1, name="运维繁衍项目")
    pid = project["id"]
    task = _start(client, h_admin1, pid).json()
    tid = task["id"]
    work, out = task["work_dir"], task["output_dir"]

    started = _events(app, action="breeding.start")
    assert len(started) == 1 and started[0].category == "breeding" and started[0].status == "ok"
    assert started[0].actor == "user" and f"#{tid}" in started[0].summary
    assert started[0].detail["run_count"] == 1

    fake.set_status(work, exit=0, alive=False)
    fake.put_file(f"{out}/s1.wav", b"RIFF1")
    fake.put_file(f"{out}/result.json", json.dumps({"kept": 1, "rejected": 0, "total": 1}))
    _poll(app)
    assert _task(app, tid)["status"] == "succeeded"

    finished = _events(app, action="breeding.finish")
    assert len(finished) == 1 and finished[0].status == "ok"
    assert "保留 1" in finished[0].summary
    registered = _events(app, action="breeding.register")
    assert len(registered) == 1 and registered[0].category == "breeding"
    assert "D2" in registered[0].summary

    # 取消任务记录 breeding.cancel（不重复记 breeding.finish）
    task2 = _start(client, h_admin1, pid, source_path="/data/aug").json()
    r = client.post(f"/api/v1/projects/{pid}/breeding/tasks/{task2['id']}/cancel", headers=h_admin1)
    assert r.status_code == 200, r.text
    cancels = _events(app, action="breeding.cancel")
    assert len(cancels) == 1 and cancels[0].actor == "user"
    assert f"#{task2['id']}" in cancels[0].summary
    assert _events(app, action="breeding.start")[1].status == "ok"
