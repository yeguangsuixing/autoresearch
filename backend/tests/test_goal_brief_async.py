"""目标简报后台生成：建目标不阻塞、状态轮询、失败重试与关闭模型时的模板行为。"""

import time

import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.models import AgentRun, Goal
from app.providers.llm import LLMError
from app.services import agent as agent_svc
from app.services import goals as goal_svc
from tests.conftest import configure_agent, create_project

BRIEF = "可验收目标：准确率 ≥ 96%。\n缺失信息：无。"


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'brief.db'}",
        sim_autostart=False,
        seed_demo=False,
        jwt_secret="test-secret-key-for-jwt-signing-0123456789",
        fernet_secret="test-fernet-secret-0123456789",
        frontend_dist=str(tmp_path / "no-dist"),
        workspace_dir=str(tmp_path / "workspaces"),
        llm_timeout_seconds=5.0,
        llm_max_retries=0,
        llm_retry_backoff_seconds=0.0,
        # 默认关闭模型角色；需要后台生成路径的用例显式打开（并用 monkeypatch 替换模型调用）
        llm_agents_enabled=False,
    )


@pytest.fixture(autouse=True)
def _isolate_brief_jobs():
    """后台任务表是模块级状态，按用例清空避免 goal_id 复用时串状态。"""
    with goal_svc._goal_brief_jobs_lock:
        goal_svc._goal_brief_jobs.clear()
    yield
    with goal_svc._goal_brief_jobs_lock:
        goal_svc._goal_brief_jobs.clear()


def _payload(project_id: int, name: str = "异步简报目标") -> dict:
    return {
        "project_id": project_id,
        "name": name,
        "target": [96, None, None],
        "tests": [["基准测试集", "/data/test"]],
        "concurrency": 1,
    }


def _run_fields(text: str) -> dict:
    return {
        "kind": "goal_brief", "provider": "mock", "base_url": "https://api.example.invalid/v1",
        "model": "orbit-demo", "status": "ok", "prompt": "prompt", "response": text,
        "result": {"brief": text}, "error": "", "latency_ms": 1,
    }


def _wait_done(client, headers, goal_id: int, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    status: dict = {}
    while time.time() < deadline:
        status = client.get(f"/api/v1/goals/{goal_id}/brief/status", headers=headers).json()
        if not status["running"]:
            return status
        time.sleep(0.05)
    raise AssertionError(f"目标简报生成超时：{status}")


def test_create_goal_returns_immediately_and_brief_arrives_later(client, h_admin1, h_member1, app, monkeypatch):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="异步简报项目")
    calls: list[int] = []

    def slow_brief(db, user, ctx, *, settings, transport=None):
        calls.append(1)
        time.sleep(1.5)
        return BRIEF, _run_fields(BRIEF)

    monkeypatch.setattr(agent_svc, "generate_goal_brief", slow_brief)
    app.state.settings.llm_agents_enabled = True
    try:
        started = time.perf_counter()
        r = client.post("/api/v1/goals", headers=h_admin1, json=_payload(p["id"]))
        elapsed = time.perf_counter() - started
        assert r.status_code == 200, r.text
        g = r.json()
        assert g["brief_generating"] is True
        assert elapsed < 1.0, f"建目标被模型阻塞了 {elapsed:.2f}s"
        # 立即返回的是模板简报，模型简报稍后覆盖
        assert g["brief"] and BRIEF not in g["brief"]
        # 目标行马上可见
        assert client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()["id"] == g["id"]
        # 简报状态只对属主开放（同企业未共享项目时按不可见处理）
        assert client.get(f"/api/v1/goals/{g['id']}/brief/status", headers=h_member1).status_code in (403, 404)
        st = client.get(f"/api/v1/goals/{g['id']}/brief/status", headers=h_admin1).json()
        assert st["running"] is True and st["started_at"] and st["error"] == ""
        # 同一目标已有任务在跑 → 复用，不再调用模型
        again = client.post(f"/api/v1/goals/{g['id']}/brief/generate", headers=h_admin1).json()
        assert again["running"] is True and again["already"] is True

        done = _wait_done(client, h_admin1, g["id"])
        assert done["running"] is False and done["error"] == "" and done["brief"] == BRIEF
        assert len(calls) == 1
        assert client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()["brief"] == BRIEF
        with app.state.session_factory() as db:
            runs = db.scalars(
                select(AgentRun).where(AgentRun.goal_id == g["id"], AgentRun.kind == "goal_brief")
            ).all()
            assert len(runs) == 1 and runs[0].result["brief"] == BRIEF
    finally:
        app.state.settings.llm_agents_enabled = False


def test_brief_failure_writes_status_error_and_goal_log(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="简报失败项目")

    def failing_brief(db, user, ctx, *, settings, transport=None):
        raise LLMError("上游 500：boom")

    monkeypatch.setattr(agent_svc, "generate_goal_brief", failing_brief)
    app.state.settings.llm_agents_enabled = True
    try:
        g = client.post("/api/v1/goals", headers=h_admin1, json=_payload(p["id"], "失败简报目标")).json()
        assert g["brief_generating"] is True
        done = _wait_done(client, h_admin1, g["id"])
        assert done["running"] is False
        assert "boom" in done["error"]
        detail = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
        assert any(line.startswith("目标简报生成失败") and "boom" in line for line in detail["log"])
        assert detail["brief"] == g["brief"]  # 失败时保留模板简报
    finally:
        app.state.settings.llm_agents_enabled = False


def test_retry_generate_clears_error_and_regenerates(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="简报重试项目")

    def failing_brief(db, user, ctx, *, settings, transport=None):
        raise LLMError("上游超时")

    monkeypatch.setattr(agent_svc, "generate_goal_brief", failing_brief)
    app.state.settings.llm_agents_enabled = True
    try:
        g = client.post("/api/v1/goals", headers=h_admin1, json=_payload(p["id"], "重试简报目标")).json()
        assert _wait_done(client, h_admin1, g["id"])["error"]

        retried_text = "重试后的简报"

        def ok_brief(db, user, ctx, *, settings, transport=None):
            return retried_text, _run_fields(retried_text)

        monkeypatch.setattr(agent_svc, "generate_goal_brief", ok_brief)
        r = client.post(f"/api/v1/goals/{g['id']}/brief/generate", headers=h_admin1)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["running"] is True and body["error"] == ""
        done = _wait_done(client, h_admin1, g["id"])
        assert done["error"] == "" and done["brief"] == retried_text
        detail = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
        assert detail["brief"] == retried_text
        assert "目标简报已生成" in detail["log"]

        # 已不是「待开始」→ 重试返回 409
        with app.state.session_factory() as db:
            goal = db.get(Goal, g["id"])
            goal.state = "研究中"
            db.commit()
        r2 = client.post(f"/api/v1/goals/{g['id']}/brief/generate", headers=h_admin1)
        assert r2.status_code == 409
        assert "不能生成目标简报" in r2.json()["detail"]
    finally:
        app.state.settings.llm_agents_enabled = False


def test_llm_disabled_uses_template_and_generate_is_409(client, h_admin1, app):
    p = create_project(client, h_admin1, name="模板简报项目")
    r = client.post("/api/v1/goals", headers=h_admin1, json=_payload(p["id"], "模板简报目标"))
    assert r.status_code == 200, r.text
    g = r.json()
    assert g["brief_generating"] is False
    assert g["brief"]  # 关闭模型时同步生成模板简报
    st = client.get(f"/api/v1/goals/{g['id']}/brief/status", headers=h_admin1).json()
    assert st["running"] is False and st["started_at"] is None
    assert st["elapsed_seconds"] == 0 and st["error"] == ""
    assert st["brief"] == g["brief"]
    r2 = client.post(f"/api/v1/goals/{g['id']}/brief/generate", headers=h_admin1)
    assert r2.status_code == 409
    assert "未启用" in r2.json()["detail"]
