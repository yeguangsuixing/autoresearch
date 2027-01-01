"""数据库运维：空间统计、增长趋势、清理策略、VACUUM。

覆盖：table_stats 返回结构、growth_trend、cleanup dry_run/实跑（保留 top 与父本）、
vacuum 权限与返回。
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.models import Experiment, Goal, KnowledgeEntry, OpsEvent
from app.db.base import utcnow
from tests.conftest import create_goal, create_project
from app.services import db_admin, storage


def test_table_stats_basic_structure(client, h_platform):
    # 直接调服务（也可走 API）
    from fastapi.testclient import TestClient
    r = client.get("/api/v1/ops/database/stats", headers=h_platform)
    assert r.status_code == 200, r.text
    data = r.json()
    assert "dialect" in data and "tables" in data and "groups" in data
    assert data["table_count"] > 0
    assert isinstance(data["groups"], list)
    # tables 是 Top 30（按占用），小库中至少包含 experiments 表（每次测试都有）
    assert any(t["table"] in ("experiments", "projects", "users", "firms") for t in data["tables"])
    # 每组有 group/bytes/rows/tables
    if data["groups"]:
        g = data["groups"][0]
        assert set(g.keys()) >= {"group", "bytes", "rows", "tables"}


def test_db_admin_endpoints_require_admin(client, h_member1):
    # 普通成员不能访问数据库运维接口
    assert client.get("/api/v1/ops/database/stats", headers=h_member1).status_code == 403
    assert client.post("/api/v1/ops/database/cleanup", headers=h_member1, json={"days": 30}).status_code == 403
    assert client.post("/api/v1/ops/database/vacuum", headers=h_member1).status_code == 403


def test_cleanup_dry_run_and_run_keeps_top_and_parents(client, h_admin1, app):
    # 构造：一个项目 + 一个目标，目标 top=1（当前最佳）
    p = create_project(client, h_admin1, name="清理测试项目")
    g = create_goal(client, h_admin1, p["id"], name="清理测试目标", target=[96, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        old_time = utcnow() - timedelta(days=60)
        # 3 个终态实验：serial 1=top，serial 2 被 3 parent 引用，serial 3 无引用 → 只应删 serial 3
        e1 = Experiment(firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, parent=0, refs_list=[], slot=1, device="CPU", dataset=goal.dataset, tests=goal.tests, prompt_snapshot="", warm=False, state="completed", t=0, length=1, metrics=[96.5, 90.0, 10.0], result="刷新最佳", finished_at=old_time)
        e2 = Experiment(firm_id=goal.firm_id, goal_id=goal.id, serial=2, kind=0, parent=0, refs_list=[], slot=1, device="CPU", dataset=goal.dataset, tests=goal.tests, prompt_snapshot="", warm=False, state="completed", t=0, length=1, metrics=[92.0, 90.0, 10.0], result="未超越", finished_at=old_time)
        e3 = Experiment(firm_id=goal.firm_id, goal_id=goal.id, serial=3, kind=0, parent=2, refs_list=[], slot=1, device="CPU", dataset=goal.dataset, tests=goal.tests, prompt_snapshot="", warm=False, state="completed", t=0, length=1, metrics=[91.0, 90.0, 10.0], result="未超越", finished_at=old_time)
        db.add_all([e1, e2, e3])
        db.flush()
        db.add_all([KnowledgeEntry(firm_id=goal.firm_id, goal_id=goal.id, experiment_id=e3.id, code="K-test-3", kind="负向 / 边界经验", content="x", credibility="低")])
        goal.top = 1
        db.commit()
        e3_id = e3.id
        e2_id = e2.id
        e1_id = e1.id

    # dry_run 只统计
    rs = db_admin.cleanup(db_ := None) if False else None
    # 直接用 API 验证
    r = client.post("/api/v1/ops/database/cleanup", headers=h_admin1, json={"days": 30, "dry_run": True})
    assert r.status_code == 200, r.text
    dry = r.json()
    assert dry["dry_run"] is True
    assert dry["results"]["experiments"] <= 1  # 只有 e3 可删

    # 实跑：e3 被删，e1(top) 与 e2(parent 引用) 保留
    r = client.post("/api/v1/ops/database/cleanup", headers=h_admin1, json={"days": 30})
    assert r.status_code == 200, r.text
    assert r.json()["results"]["experiments"] >= 1
    with app.state.session_factory() as db:
        assert db.get(Experiment, e3_id) is None
        assert db.get(Experiment, e1_id) is not None
        assert db.get(Experiment, e2_id) is not None


def test_cleanup_deletes_old_ops_events(client, h_admin1, app):
    with app.state.session_factory() as db:
        old = utcnow() - timedelta(days=100)
        db.add(OpsEvent(firm_id=1, category="system", action="old.event", actor="system", status="ok", summary="old", detail={}, created_at=old))
        db.commit()
    r = client.post("/api/v1/ops/database/cleanup", headers=h_admin1, json={"days": 30})
    assert r.status_code == 200, r.text
    assert r.json()["results"]["ops_events"] >= 1
    with app.state.session_factory() as db:
        assert db.scalar(select(OpsEvent).where(OpsEvent.action == "old.event")) is None


def test_vacuum_returns_sizes(client, h_platform):
    r = client.post("/api/v1/ops/database/vacuum", headers=h_platform)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is True
    assert data["before_mb"] is not None and data["after_mb"] is not None
    assert data["freed_mb"] is not None and data["freed_mb"] >= 0


def test_growth_trend(client, h_platform):
    r = client.get("/api/v1/ops/database/growth?days=7", headers=h_platform)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["days"] == 7
    assert "experiments" in data["series"] and "ops_events" in data["series"]
