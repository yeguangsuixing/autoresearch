"""草稿 Agent「删除测试集」工具测试。

覆盖：delete_test_set 的 schema/提示词、草稿成功删除并标记 test_changed、
被目标（含已归档）引用时拒绝且草稿不变、名称不存在时失败、新建项目草稿可直接删除。

全部走真实 FastAPI 路由 + 假 LLM（httpx.MockTransport），参考 tests/test_agent_test_desc.py。
"""

from __future__ import annotations

import json
from contextlib import contextmanager

import httpx
import pytest

from app.core.config import Settings
from app.db.base import utcnow
from app.models import ConversationDraft, Goal
from app.services.agent import DRAFT_TOOL_RULE, DRAFT_TOOLS
from tests.conftest import configure_agent, create_goal, create_project

DELETE_ERROR = "该测试集已被目标引用，不能删除；如需删除请先修订相关目标"


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'agent.db'}",
        sim_autostart=False,
        seed_demo=False,
        jwt_secret="test-secret-key-for-jwt-signing-0123456789",
        fernet_secret="test-fernet-secret-0123456789",
        frontend_dist=str(tmp_path / "no-dist"),
        workspace_dir=str(tmp_path / "workspaces"),
        llm_timeout_seconds=5.0,
        llm_max_retries=0,
        llm_retry_backoff_seconds=0.0,
        llm_agents_enabled=False,
    )


@pytest.fixture
def install_llm(app):
    def install(handler):
        app.state.llm_transport = httpx.MockTransport(handler)
        return app.state.llm_transport

    yield install
    app.state.llm_transport = None


@contextmanager
def _roles_on(app):
    app.state.settings.llm_agents_enabled = True
    try:
        yield
    finally:
        app.state.settings.llm_agents_enabled = False


def _sse_response(*chunks: dict, model: str = "orbit-demo") -> httpx.Response:
    body = "".join("data: " + json.dumps(c, ensure_ascii=False) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "text/event-stream"})


def _sse_text(text: str, model: str = "orbit-demo", pieces: int = 2) -> list[dict]:
    size = max(1, (len(text) + pieces - 1) // pieces)
    return [
        {
            "id": "s", "object": "chat.completion.chunk", "model": model,
            "choices": [{"index": 0, "delta": {"content": text[i:i + size]}, "finish_reason": None}],
        }
        for i in range(0, len(text), size)
    ]


def _sse_tool(name: str, args: dict, call_id: str = "call_1", model: str = "orbit-demo") -> list[dict]:
    raw = json.dumps(args, ensure_ascii=False)
    half = len(raw) // 2
    return [
        {
            "id": "s", "object": "chat.completion.chunk", "model": model,
            "choices": [{
                "index": 0,
                "delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {"name": name, "arguments": raw[:half]}}]},
                "finish_reason": None,
            }],
        },
        {
            "id": "s", "object": "chat.completion.chunk", "model": model,
            "choices": [{
                "index": 0,
                "delta": {"tool_calls": [{"index": 0, "function": {"arguments": raw[half:]}}]},
                "finish_reason": "tool_calls",
            }],
        },
    ]


def _parse_sse(text: str) -> list[dict]:
    events = []
    for block in text.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                raw = line[5:].strip()
                if raw and raw != "[DONE]":
                    events.append(json.loads(raw))
    return events


def _post_stream(client, headers, draft_id, payload: dict) -> list[dict]:
    r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/messages/stream", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return _parse_sse(r.text)


def _delete_tool() -> dict:
    return next(t for t in DRAFT_TOOLS if t["function"]["name"] == "delete_test_set")


# ---------------------------------------------------------------- schema / prompt
def test_delete_test_set_schema_and_prompt():
    tool = _delete_tool()["function"]
    props = tool["parameters"]["properties"]
    assert props["purpose"]["type"] == "string"
    assert props["name"]["type"] == "string"
    assert props["path"]["type"] == "string"
    assert "purpose" in tool["parameters"]["required"]
    assert "name" in tool["parameters"]["required"]
    assert "path" not in tool["parameters"]["required"]
    assert "delete_test_set" in DRAFT_TOOL_RULE
    assert "不能删除" in DRAFT_TOOL_RULE and "确认修改" in DRAFT_TOOL_RULE


# ---------------------------------------------------------------- 成功删除（新建草稿）
def test_delete_test_set_removes_draft_item_and_marks_changed(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1)
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    kept_two = ["基准测试集", "/data/test"]
    kept_four = ["唤醒集", "/data/wake", "", "wake"]
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft["id"])
        d.tests = [kept_two, ["噪声场景", "/data/test_noise", "噪声场景，仅用于最终验收"], kept_four]
        db.commit()

    seen: list[dict] = []
    state = {"called": False}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        last = body["messages"][-1]
        if last.get("role") == "tool":
            seen.append(json.loads(last["content"]))
            return _sse_response(*_sse_text("已从草稿删除。"))
        assert not state["called"]
        state["called"] = True
        return _sse_response(*_sse_tool(
            "delete_test_set",
            {"purpose": "删除用户指定的噪声测试集", "name": "噪声场景"},
            call_id="dt1",
        ))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, draft["id"], {"text": "把噪声场景测试集删掉"})

    result = next(e for e in events if e["type"] == "tool_result")
    assert result["ok"] is True
    assert result["summary"] == "已从草稿删除测试集「噪声场景」（确认修改后生效）"
    assert seen == [{"ok": True, "deleted": "噪声场景", "message": result["summary"]}]

    done = events[-1]
    assert done["type"] == "done", done
    assert done["draft"]["tests"] == [kept_two, kept_four]
    assert done["draft"]["test_changed"] is True
    tool_msg = next(m for m in done["draft"]["messages"] if m.get("role") == "tool" and m.get("name") == "delete_test_set")
    assert tool_msg["ui"] == {
        "name": "delete_test_set", "label": "删除测试集", "ok": True,
        "summary": result["summary"], "purpose": "删除用户指定的噪声测试集",
    }

    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft["id"])
        assert d.tests == [kept_two, kept_four]
        assert d.test_changed is True


# ---------------------------------------------------------------- 被目标引用
def test_delete_test_set_blocked_by_goal_reference_and_draft_unchanged(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1)
    project = create_project(
        client, h_admin1, name="含测试集引用的项目", tests=[("噪声场景", "/data/test_noise")],
    )
    pid = project["id"]
    goal = create_goal(client, h_admin1, pid, name="引用噪声测试集", tests=[["噪声场景", "/data/test_noise"]])
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        g.state = "已归档"
        g.archived_at = utcnow()
        db.commit()

    draft = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1).json()
    before = draft["tests"]
    assert ["噪声场景", "/data/test_noise", "", ""] in before or ["噪声场景", "/data/test_noise", ""] in before

    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        last = body["messages"][-1]
        if last.get("role") == "tool":
            seen.append(json.loads(last["content"]))
            return _sse_response(*_sse_text("该测试集仍被目标引用。"))
        return _sse_response(*_sse_tool(
            "delete_test_set",
            {"purpose": "删除噪声场景测试集", "name": "噪声场景", "path": "/data/test_noise"},
            call_id="dt2",
        ))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, draft["id"], {"text": "删除噪声场景测试集"})

    result = next(e for e in events if e["type"] == "tool_result")
    assert result["ok"] is False
    assert result["summary"] == DELETE_ERROR
    assert seen == [{"ok": False, "error": DELETE_ERROR}]

    done = events[-1]
    assert done["type"] == "done", done
    assert done["draft"]["tests"] == before
    assert done["draft"]["test_changed"] is False
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft["id"])
        assert d.tests == before
        assert d.test_changed is False


# ---------------------------------------------------------------- 名称不存在
def test_delete_test_set_missing_name_returns_failure(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1)
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft["id"])
        d.tests = [["基准测试集", "/data/test"]]
        db.commit()

    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        last = body["messages"][-1]
        if last.get("role") == "tool":
            seen.append(json.loads(last["content"]))
            return _sse_response(*_sse_text("草稿中没有这个测试集。"))
        return _sse_response(*_sse_tool(
            "delete_test_set",
            {"purpose": "删除不存在的测试集", "name": "不存在"},
            call_id="dt3",
        ))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, draft["id"], {"text": "删除不存在测试集"})

    result = next(e for e in events if e["type"] == "tool_result")
    assert result["ok"] is False
    assert result["summary"] == "草稿中不存在名为「不存在」的测试集"
    assert seen == [{"ok": False, "error": "草稿中不存在名为「不存在」的测试集"}]

    done = events[-1]
    assert done["type"] == "done", done
    assert done["draft"]["tests"] == [["基准测试集", "/data/test"]]
    assert done["draft"]["test_changed"] is False