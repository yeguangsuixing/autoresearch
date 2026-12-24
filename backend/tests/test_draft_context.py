"""上下文占用估算（draft.context）与手动压缩接口（POST /projects/chat-drafts/{id}/compact）测试。"""

import json

import httpx
import pytest

from app.models import ConversationDraft
from app.services import chat_runtime
from app.services.context import estimate_tokens
from tests.conftest import configure_agent


@pytest.fixture
def install_llm(app):
    def install(handler):
        app.state.llm_transport = httpx.MockTransport(handler)
        return app.state.llm_transport

    yield install
    app.state.llm_transport = None


@pytest.fixture
def enable_roles(app):
    app.state.settings.llm_agents_enabled = True
    yield
    app.state.settings.llm_agents_enabled = False


def chat_body(content: str, model: str = "mock-model") -> dict:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
    }


def _sse_response(*chunks: dict, model: str = "orbit-demo") -> httpx.Response:
    body = "".join("data: " + json.dumps(c, ensure_ascii=False) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "text/event-stream"})


def _sse_text(text: str, model: str = "orbit-demo") -> list[dict]:
    return [{
        "id": "s", "object": "chat.completion.chunk", "model": model,
        "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}],
    }]


def _parse_sse(text: str) -> list[dict]:
    events = []
    for block in text.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                raw = line[5:].strip()
                if raw and raw != "[DONE]":
                    events.append(json.loads(raw))
    return events


def _parts(ctx: dict) -> dict:
    return {p["key"]: p for p in ctx["parts"]}


def _create_draft(client, headers) -> dict:
    r = client.post("/api/v1/projects/chat-drafts", headers=headers, json={"kind": "new"})
    assert r.status_code == 200, r.text
    return r.json()


def _set_messages(app, draft_id: int, messages: list[dict], **fields):
    with app.state.session_factory() as db:
        row = db.get(ConversationDraft, draft_id)
        row.messages = messages
        for k, v in fields.items():
            setattr(row, k, v)
        db.commit()


def _long_history(n: int = 10) -> list[dict]:
    history = [{"role": "assistant", "content": "### 你好，我是 Orbit\n请告诉我项目名称。"}]
    for i in range(n):
        history.append({"role": "user", "content": f"第 {i} 轮补充：" + "这是较早的对话内容，包含一些背景信息。" * 5})
        history.append({"role": "assistant", "content": f"已收到第 {i} 轮信息。"})
    return history


# ---------- 上下文占用估算 ----------
def test_draft_context_usage_unconfigured_and_configured(client, h_admin1):
    r = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"})
    assert r.status_code == 200, r.text
    d = r.json()
    # 运行信息：系统提示词、可调用工具与压缩情况
    assert d["system_prompt"] and "项目" in d["system_prompt"]
    tool_names = {t["name"] for t in d["available_tools"]}
    assert {"update_profile", "read_profile", "ask_user", "run_bash"} <= tool_names
    assert all(t["description"] for t in d["available_tools"])
    comp = d["compression"]
    assert comp["compacted"] is False and comp["dropped_messages"] == 0
    assert comp["kept_messages"] == comp["total_messages"]
    assert comp["summary"] == "" and comp["summary_tokens"] == 0

    ctx = d["context"]
    assert ctx["configured"] is False and ctx["total"] == 0
    assert ctx["percent"] == 0.0 and ctx["used"] == sum(p["tokens"] for p in ctx["parts"])
    assert [p["key"] for p in ctx["parts"]] == ["system", "tools", "context", "summary", "messages"]
    assert [p["label"] for p in ctx["parts"]] == ["System Prompt", "工具定义", "项目档案上下文", "压缩摘要", "对话消息"]
    assert all(p["percent"] == 0.0 for p in ctx["parts"])
    assert _parts(ctx)["system"]["tokens"] > 0 and _parts(ctx)["tools"]["tokens"] > 0
    assert _parts(ctx)["context"]["tokens"] > 0 and _parts(ctx)["messages"]["tokens"] > 0
    assert _parts(ctx)["summary"]["tokens"] == 0
    assert ctx["free"] == 0 and ctx["over"] is False

    # 草稿 GET 与创建响应同构
    detail = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()
    assert detail["context"] == ctx

    configure_agent(client, h_admin1, context_tokens=32000, compact_ratio=0.75, max_output_tokens=1600)
    detail = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()
    ctx = detail["context"]
    assert ctx["configured"] is True and ctx["total"] == 32000
    assert ctx["used"] == sum(p["tokens"] for p in ctx["parts"])
    assert ctx["percent"] == round(ctx["used"] / 32000 * 100, 1)
    for p in ctx["parts"]:
        assert p["percent"] == round(p["tokens"] / 32000 * 100, 1)
    assert ctx["budget"] == 32000 - 900 - 1600
    assert ctx["compact_ratio"] == 0.75
    assert ctx["compact_trigger"] == int(ctx["budget"] * 0.75)
    assert ctx["free"] == 32000 - ctx["used"] and ctx["over"] is False


def test_draft_context_usage_messages_grow_and_summary_splits(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=32000)
    d = _create_draft(client, h_admin1)
    before = _parts(d["context"])["messages"]["tokens"]

    r = client.post(
        f"/api/v1/projects/chat-drafts/{d['id']}/messages", headers=h_admin1,
        json={"text": "名称：上下文测试项目" + "说明文字" * 30},
    )
    assert r.status_code == 200, r.text
    after = _parts(client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()["context"])["messages"]["tokens"]
    assert after > before

    # 构造压缩摘要与 summary_upto：summary 计入压缩摘要，messages 只统计 summary_upto 之后
    history = _long_history(8)
    _set_messages(app, d["id"], history, context_summary="用户已确认项目名称为上下文测试项目，指标为准确率。", summary_upto=5)
    ctx = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()["context"]
    parts = _parts(ctx)
    assert parts["summary"]["tokens"] > 0
    assert parts["summary"]["tokens"] == estimate_tokens("用户已确认项目名称为上下文测试项目，指标为准确率。")
    expected_tail = sum(estimate_tokens(str(m.get("content") or "")) + estimate_tokens("[]") + 8 for m in history[5:])
    assert parts["messages"]["tokens"] == expected_tail
    _set_messages(app, d["id"], history, context_summary="用户已确认项目名称为上下文测试项目，指标为准确率。", summary_upto=0)
    ctx0 = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()["context"]
    parts0 = _parts(ctx0)
    assert parts0["summary"]["tokens"] == 0
    assert parts0["messages"]["tokens"] > parts["messages"]["tokens"]


def test_draft_context_usage_over_window(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=1024)
    d = _create_draft(client, h_admin1)
    _set_messages(app, d["id"], _long_history(12))
    ctx = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()["context"]
    assert ctx["configured"] is True and ctx["used"] > ctx["total"]
    assert ctx["over"] is True and ctx["free"] == 0
    assert ctx["percent"] == round(ctx["used"] / ctx["total"] * 100, 1) and ctx["percent"] > 100


def test_sse_done_snapshot_includes_context(client, h_admin1, app, install_llm, enable_roles):
    configure_agent(client, h_admin1, context_tokens=32000)
    install_llm(lambda request: _sse_response(*_sse_text("你好，已收到。")))
    d = _create_draft(client, h_admin1)
    r = client.post(
        f"/api/v1/projects/chat-drafts/{d['id']}/messages/stream", headers=h_admin1,
        json={"text": "名称：SSE 上下文项目"},
    )
    assert r.status_code == 200, r.text
    events = _parse_sse(r.text)
    assert events[-1]["type"] == "done"
    ctx = events[-1]["draft"]["context"]
    assert ctx["configured"] is True and ctx["total"] == 32000
    assert ctx["used"] == sum(p["tokens"] for p in ctx["parts"])
    assert [p["key"] for p in ctx["parts"]] == ["system", "tools", "context", "summary", "messages"]
    assert _parts(ctx)["messages"]["tokens"] > 0


# ---------- 手动压缩 ----------
def test_manual_compact_success(client, h_admin1, app, install_llm, enable_roles):
    # 开启深度思考也必须在压缩时强制关闭，否则思考内容会挤占摘要输出
    configure_agent(client, h_admin1, context_tokens=32000, compact_keep_messages=2, thinking_mode="on")
    assert client.get("/api/v1/me/agent-config", headers=h_admin1).json()["thinking_mode"] == "on"
    history = _long_history(10)
    d = _create_draft(client, h_admin1)
    _set_messages(app, d["id"], history)
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        assert "对话压缩助手" in body["messages"][0]["content"]
        return httpx.Response(200, json=chat_body("摘要：用户已确认项目名称为声学实验项目 A。"))

    install_llm(handler)
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/compact", headers=h_admin1)
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["compacted"] is True
    assert res["context_summary"] == "摘要：用户已确认项目名称为声学实验项目 A。"
    assert res["summary_upto"] == len(history) - 2
    # 原始消息不丢失
    assert len(res["messages"]) == len(history)
    assert {k: v for k, v in res["messages"][0].items() if k != "segments"} == history[0]
    assert {k: v for k, v in res["messages"][-1].items() if k != "segments"} == history[-1]
    assert res["messages"][0]["segments"] == [] and res["messages"][-1]["segments"] == []
    ctx = res["context"]
    assert _parts(ctx)["summary"]["tokens"] > 0
    assert ctx["used"] == sum(p["tokens"] for p in ctx["parts"])
    assert len(seen) == 1
    assert seen[0].get("enable_thinking") is False


def test_manual_compact_too_few_messages(client, h_admin1, app, install_llm, enable_roles):
    configure_agent(client, h_admin1, context_tokens=32000, compact_keep_messages=2)
    d = _create_draft(client, h_admin1)
    install_llm(lambda request: httpx.Response(200, json=chat_body("不应被调用")))
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/compact", headers=h_admin1)
    assert r.status_code == 409, r.text
    assert "没有可压缩的较早消息" in r.json()["detail"] and "2" in r.json()["detail"]


def test_manual_compact_unconfigured_and_roles_disabled(client, h_admin1, app):
    d = _create_draft(client, h_admin1)
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/compact", headers=h_admin1)
    assert r.status_code == 409, r.text
    assert "未配置可用的模型" in r.json()["detail"]

    # 配置完整但角色开关关闭（ORBIT_LLM_AGENTS_ENABLED=false）同样不可压缩
    configure_agent(client, h_admin1, context_tokens=32000)
    _set_messages(app, d["id"], _long_history(4))
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/compact", headers=h_admin1)
    assert r.status_code == 409, r.text
    assert "未配置可用的模型" in r.json()["detail"]


def test_manual_compact_not_owner_and_closed_draft(client, h_admin1, h_admin2, app):
    configure_agent(client, h_admin1, context_tokens=32000)
    d = _create_draft(client, h_admin1)
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/compact", headers=h_admin2)
    assert r.status_code == 404, r.text

    with app.state.session_factory() as db:
        row = db.get(ConversationDraft, d["id"])
        row.status = "confirmed"
        db.commit()
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/compact", headers=h_admin1)
    assert r.status_code == 409, r.text
    assert "草稿已确认或关闭" in r.json()["detail"]


def test_manual_compact_rejects_while_generating(client, h_admin1, monkeypatch):
    d = _create_draft(client, h_admin1)
    monkeypatch.setattr(chat_runtime.hub, "is_active", lambda key: True)
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/compact", headers=h_admin1)
    assert r.status_code == 409, r.text
    assert "正在生成中" in r.json()["detail"]


def test_manual_compact_llm_failure_returns_non_500(client, h_admin1, app, install_llm, enable_roles):
    configure_agent(client, h_admin1, context_tokens=32000, compact_keep_messages=2)
    history = _long_history(6)
    d = _create_draft(client, h_admin1)
    _set_messages(app, d["id"], history)
    install_llm(lambda request: httpx.Response(500, json={"error": {"message": "upstream down"}}))
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/compact", headers=h_admin1)
    assert r.status_code == 502, r.text
    detail = r.json()["detail"]
    assert "对话压缩失败" in detail and "HTTP 500" in detail and "upstream down" in detail
    # 失败不修改草稿
    after = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()
    assert after["summary_upto"] == 0 and after["context_summary"] == ""
    assert len(after["messages"]) == len(history)
