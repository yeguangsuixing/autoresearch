"""目标计划版本化：write_plan / Agent 规划分配版本号、版本历史接口、旧库回填。"""
import json

import httpx
import pytest
from sqlalchemy import select

from app.db.session import _backfill_plan_versions
from app.models import AgentRun, Goal, User
from app.services import agent as agent_svc
from app.services.coordinator_tools import execute
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import chat_body, plan_json
from tests.test_coordinator_stop import _goal, _me


@pytest.fixture
def install_llm(app):
    def install(handler):
        app.state.llm_transport = httpx.MockTransport(handler)
        return app.state.llm_transport

    yield install
    app.state.llm_transport = None


def _write_plan(app, client, headers, gid, summary, idea_title="几何增强"):
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, headers)["id"])
        ok, msg, data = execute(db, user, gid, "write_plan", {
            "purpose": "记录计划",
            "summary": summary,
            "ideas": [{"title": idea_title, "change": "加入随机裁剪"}],
        })
        assert ok, msg
        return msg, json.loads(data)


def test_write_plan_versions_and_history(app, client, h_admin1, h_member1):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="计划版本项目")
    g = create_goal(client, h_admin1, p["id"], name="计划版本目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    client.post(f"/api/v1/goals/{gid}/start", headers=h_admin1)

    msg1, data1 = _write_plan(app, client, h_admin1, gid, "第一版计划")
    assert "v1" in msg1 and data1["version"] == 1
    msg2, data2 = _write_plan(app, client, h_admin1, gid, "第二版计划", "学习率衰减")
    assert "v2" in msg2 and data2["version"] == 2

    # read_plan 返回当前版本号
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, h_admin1)["id"])
        ok, _msg, body = execute(db, user, gid, "read_plan", {})
        assert ok
        plan = json.loads(body)
        assert plan["exists"] is True and plan["version"] == 2 and plan["summary"] == "第二版计划"

    # 目标详情 latest_plan 带版本号
    detail = client.get(f"/api/v1/goals/{gid}", headers=h_admin1).json()
    assert detail["latest_plan"]["plan_version"] == 2
    assert detail["latest_plan"]["result"]["summary"] == "第二版计划"

    # 版本历史接口：最新在前，包含两版摘要
    hist = client.get(f"/api/v1/goals/{gid}/plans", headers=h_admin1)
    assert hist.status_code == 200, hist.text
    body = hist.json()
    assert body["total"] == 2 and body["latest_version"] == 2 and body["owner"] is True
    assert [it["plan_version"] for it in body["items"]] == [2, 1]
    assert [it["result"]["summary"] for it in body["items"]] == ["第二版计划", "第一版计划"]
    assert body["items"][0]["prompt"]

    # agent-runs 同样带 plan_version
    runs = client.get(f"/api/v1/goals/{gid}/agent-runs", headers=h_admin1).json()["runs"]
    assert [r["plan_version"] for r in runs] == [2, 1]

    # 同企业共享成员可查看版本历史，但看不到 Prompt / 响应原文；未共享时 404
    assert client.get(f"/api/v1/goals/{gid}/plans", headers=h_member1).status_code == 404
    client.patch(f"/api/v1/projects/{p['id']}/share", headers=h_admin1, json={"share": True})
    shared = client.get(f"/api/v1/goals/{gid}/plans", headers=h_member1)
    assert shared.status_code == 200
    sbody = shared.json()
    assert sbody["owner"] is False and sbody["total"] == 2
    assert sbody["items"][0]["plan_version"] == 2 and sbody["items"][0]["prompt"] == ""
    assert sbody["items"][0]["response"] == ""


def test_agent_plan_uses_next_version_and_failure_keeps_version(app, client, h_admin1, install_llm):
    configure_agent(client, h_admin1, model="deepseek-chat")
    p = create_project(client, h_admin1, name="计划版本项目2")
    g = create_goal(client, h_admin1, p["id"], name="计划版本目标2", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    client.post(f"/api/v1/goals/{gid}/start", headers=h_admin1)

    _write_plan(app, client, h_admin1, gid, "协调者计划")
    install_llm(lambda request: httpx.Response(200, json=chat_body(plan_json(), model="deepseek-chat")))
    r = client.post(f"/api/v1/goals/{gid}/agent-plan", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert r.json()["run"]["plan_version"] == 2

    # 失败的 Agent 规划不占用版本号，也不出现在版本历史中
    install_llm(lambda request: httpx.Response(500, json={"error": {"message": "upstream exploded"}}))
    r = client.post(f"/api/v1/goals/{gid}/agent-plan", headers=h_admin1)
    assert r.status_code == 502
    hist = client.get(f"/api/v1/goals/{gid}/plans", headers=h_admin1).json()
    assert hist["total"] == 2 and hist["latest_version"] == 2
    runs = client.get(f"/api/v1/goals/{gid}/agent-runs", headers=h_admin1).json()["runs"]
    assert runs[0]["status"] == "error" and runs[0]["plan_version"] is None

    # 再次成功的 Agent 规划使用 v3
    install_llm(lambda request: httpx.Response(200, json=chat_body(plan_json(), model="deepseek-chat")))
    r = client.post(f"/api/v1/goals/{gid}/agent-plan", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert r.json()["run"]["plan_version"] == 3
    hist = client.get(f"/api/v1/goals/{gid}/plans", headers=h_admin1).json()
    assert [it["plan_version"] for it in hist["items"]] == [3, 2, 1]


def test_init_schema_backfills_legacy_plan_versions(tmp_path):
    """旧库（agent_runs 没有 plan_version 列）启动时自动补列并按 id 顺序回填版本号。"""
    import sqlite3

    from app.db.session import init_schema, make_engine

    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE agent_runs ("
        "id INTEGER PRIMARY KEY, firm_id INTEGER NOT NULL, goal_id INTEGER NOT NULL, user_id INTEGER NOT NULL, "
        "kind VARCHAR(20) NOT NULL, provider VARCHAR(160) NOT NULL, base_url VARCHAR(500) NOT NULL, "
        "model VARCHAR(160) NOT NULL, status VARCHAR(20) NOT NULL, prompt TEXT NOT NULL, response TEXT NOT NULL, "
        "result JSON NOT NULL, error TEXT NOT NULL, latency_ms INTEGER NOT NULL, created_at DATETIME)"
    )
    rows = [
        (1, 1, 7, 1, "plan", "p", "", "m", "ok", "", "", "{}", "", 0, "2026-01-01 00:00:00"),
        (2, 1, 7, 1, "plan", "p", "", "m", "error", "", "", "{}", "boom", 0, "2026-01-02 00:00:00"),
        (3, 1, 7, 1, "plan", "p", "", "m", "ok", "", "", "{}", "", 0, "2026-01-03 00:00:00"),
        (4, 1, 8, 1, "plan", "p", "", "m", "ok", "", "", "{}", "", 0, "2026-01-04 00:00:00"),
    ]
    conn.executemany(
        "INSERT INTO agent_runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows
    )
    conn.commit()
    conn.close()

    engine = make_engine(f"sqlite:///{db_path.as_posix()}")
    init_schema(engine)
    with engine.connect() as c:
        got = c.exec_driver_sql(
            "SELECT id, kind, status, plan_version FROM agent_runs ORDER BY id"
        ).all()
    assert [(r[0], r[3]) for r in got] == [(1, 1), (2, None), (3, 2), (4, 1)]
    engine.dispose()


def test_legacy_plan_versions_are_backfilled(app, client, h_admin1):
    configure_agent(client, h_admin1)
    p, g = _goal(client, h_admin1, "旧计划回填")
    gid = g["id"]
    me = _me(client, h_admin1)
    with app.state.session_factory() as db:
        user_id = me["id"]
        goal_row = db.get(Goal, gid)
        firm_id = goal_row.firm_id
        baseline = db.scalar(select(AgentRun).where(AgentRun.goal_id == gid).limit(1))
        assert baseline is None
        # 模拟旧库：成功计划没有 plan_version；失败计划与其它 kind 的 run 不参与编号
        db.add_all([
            AgentRun(firm_id=firm_id, goal_id=gid, user_id=user_id, kind="plan", status="ok",
                     result={"summary": "旧计划一", "ideas": [{"title": "A", "change": "a"}], "next_steps": []}),
            AgentRun(firm_id=firm_id, goal_id=gid, user_id=user_id, kind="plan", status="error",
                     result={}, error="fail"),
            AgentRun(firm_id=firm_id, goal_id=gid, user_id=user_id, kind="plan", status="ok",
                     result={"summary": "旧计划二", "ideas": [{"title": "B", "change": "b"}], "next_steps": []}),
            AgentRun(firm_id=firm_id, goal_id=gid, user_id=user_id, kind="dispatch", status="ok",
                     result={}),
        ])
        db.commit()

        # 回填前：运行期兜底仍能推导版本号
        runs = db.scalars(select(AgentRun).where(AgentRun.goal_id == gid).order_by(AgentRun.id)).all()
        ok_runs = [r for r in runs if r.kind == "plan" and r.status == "ok"]
        assert [agent_svc.plan_version_of(db, r) for r in ok_runs] == [1, 2]
        assert agent_svc.next_plan_version(db, gid) == 1  # 尚未落库，下一次写入视为 v1 前的最大值为 0

        _backfill_plan_versions(app.state.engine)
        db.expire_all()
        runs = db.scalars(select(AgentRun).where(AgentRun.goal_id == gid).order_by(AgentRun.id)).all()
        ok_runs = [r for r in runs if r.kind == "plan" and r.status == "ok"]
        assert [r.plan_version for r in ok_runs] == [1, 2]
        assert [r.plan_version for r in runs if r.status == "error"] == [None]
        assert [r.plan_version for r in runs if r.kind == "dispatch"] == [None]
        assert agent_svc.next_plan_version(db, gid) == 3
