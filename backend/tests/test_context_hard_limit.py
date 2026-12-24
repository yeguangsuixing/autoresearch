"""上下文硬校验：预算不足显式报错、请求前估算超窗即拒发、压缩请求不超窗且关闭思考。"""

from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import select

from app.models import ConversationDraft, Experiment, Goal, User
from app.providers.llm import LLMError
from app.services.agent import (
    COMPACT_SYSTEM,
    DRAFT_TOOLS,
    _api_history,
    _cfg,
    _compact_draft_history,
    _compact_workspace_messages,
    _draft_rough_tokens,
    _draft_system_text,
    context_budget,
    experiment_workspace_agent,
    get_agent_client,
    resolve_options,
)
from app.services.context import (
    PROTOCOL_OVERHEAD,
    context_overflow_message,
    estimate_tokens,
    input_tokens_estimate,
)
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import _sse_response, _sse_text
from tests.test_chat_runtime import _post_coord_stream
from tests.test_experiment_agent_trace import DISPATCH_IDEA
from tests.test_research_director_chat import _post_director_stream

OVERFLOW = "上下文仍超出窗口"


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


def _parse_sse(text: str) -> list[dict]:
    events = []
    for block in text.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                raw = line[5:].strip()
                if raw and raw != "[DONE]":
                    events.append(json.loads(raw))
    return events


def _user_id(app, email: str = "admin1@test.local") -> int:
    with app.state.session_factory() as db:
        return db.scalar(select(User).where(User.email == email)).id


def _set_messages(app, draft_id: int, messages: list[dict]) -> None:
    with app.state.session_factory() as db:
        row = db.get(ConversationDraft, draft_id)
        row.messages = messages
        db.commit()


# ---------------------------------------------------------------- 1) 预算函数
def test_context_budget_raises_readable_error_when_window_too_small():
    assert context_budget(32000, PROTOCOL_OVERHEAD + 1600) == 32000 - PROTOCOL_OVERHEAD - 1600
    with pytest.raises(LLMError) as exc:
        context_budget(1024, PROTOCOL_OVERHEAD + 1600)
    msg = exc.value.message
    assert "1024" in msg and "不足 512" in msg and "调大上下文窗口" in msg


# ---------------------------------------------------------------- 2) 估算与文案
def test_input_tokens_estimate_counts_tools_and_tool_calls():
    tools = [{
        "type": "function",
        "function": {
            "name": "read_file", "description": "读取文件",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
        },
    }]
    tool_calls = [{
        "id": "c1", "type": "function",
        "function": {"name": "read_file", "arguments": "{\"path\": \"a.txt\"}"},
    }]
    messages = [
        {"role": "system", "content": "你是助手。"},
        {"role": "assistant", "content": "", "tool_calls": tool_calls},
        {"role": "tool", "tool_call_id": "c1", "content": "ok"},
    ]
    tools_tokens = estimate_tokens(json.dumps(tools, ensure_ascii=False))
    base = input_tokens_estimate(messages)
    assert input_tokens_estimate(messages, tools) - base == tools_tokens
    assert base == (
        estimate_tokens("你是助手。") + estimate_tokens("[]") + 8
        + estimate_tokens("") + estimate_tokens(json.dumps(tool_calls, ensure_ascii=False)) + 8
        + estimate_tokens("ok") + estimate_tokens("[]") + 8
    )
    assert input_tokens_estimate([], None) == 0


def test_context_overflow_message_boundary_and_text():
    assert context_overflow_message(0, 10**6, 10**5) == ""
    limit = 5000 - PROTOCOL_OVERHEAD - 1600
    assert context_overflow_message(5000, limit, 1600) == ""
    msg = context_overflow_message(5000, limit + 1, 1600)
    assert msg.startswith(OVERFLOW)
    for part in ("估算输入", "协议开销 900", "输出预留 1600", "窗口 5000", "调大上下文窗口"):
        assert part in msg


# ---------------------------------------------------------------- 3) 四个入口不发请求
def test_draft_request_blocked_when_tools_and_overhead_exceed_window(
    client, h_admin1, app, install_llm, enable_roles,
):
    # 窗口 8000 小于工具定义（约 6600 tokens）+ 协议开销：必须直接报错，不发起请求
    configure_agent(client, h_admin1, context_tokens=8000, max_output_tokens=512)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return _sse_response(*_sse_text("不应被调用"))

    install_llm(handler)
    r = client.post(
        f"/api/v1/projects/chat-drafts/{d['id']}/messages/stream", headers=h_admin1,
        json={"text": "名称：超窗项目"},
    )
    assert r.status_code == 200, r.text
    events = _parse_sse(r.text)
    errors = [e for e in events if e["type"] == "error"]
    assert errors and OVERFLOW in errors[-1]["error"]
    assert calls == []


def test_coordinator_request_blocked_when_estimate_exceeds_window(
    client, h_admin1, app, install_llm,
):
    configure_agent(client, h_admin1, model="coord-model", context_tokens=8000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="超窗协调项目")
    g = create_goal(client, h_admin1, p["id"], name="超窗协调目标", target=[99.9, None, None], concurrency=1)
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return _sse_response(*_sse_text("不应被调用"))

    install_llm(handler)
    app.state.settings.llm_agents_enabled = True
    try:
        events = _post_coord_stream(
            client, h_admin1, g["id"], {"text": "背景资料：" + "字" * 9000},
        )
    finally:
        app.state.settings.llm_agents_enabled = False
    errors = [e for e in events if e["type"] == "error"]
    assert errors and OVERFLOW in errors[-1]["error"]
    assert calls == []


def test_director_request_blocked_when_estimate_exceeds_window(
    client, h_admin1, app, install_llm,
):
    configure_agent(client, h_admin1, model="director-model", context_tokens=8000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="超窗专家项目")
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return _sse_response(*_sse_text("不应被调用"))

    install_llm(handler)
    app.state.settings.llm_agents_enabled = True
    try:
        events = _post_director_stream(
            client, h_admin1, p["id"], {"text": "背景资料：" + "字" * 9000},
        )
    finally:
        app.state.settings.llm_agents_enabled = False
    errors = [e for e in events if e["type"] == "error"]
    assert errors and OVERFLOW in errors[-1]["error"]
    assert calls == []


def test_experiment_agent_blocked_when_prompt_exceeds_window(
    client, h_admin1, app, install_llm, tmp_path,
):
    configure_agent(client, h_admin1, context_tokens=4000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="超窗实验项目")
    g = create_goal(client, h_admin1, p["id"], name="超窗实验目标", target=[99.9, None, None], concurrency=1)
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return _sse_response(*_sse_text("不应被调用"))

    install_llm(handler)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        ws = tmp_path / "ws"
        ws.mkdir(parents=True, exist_ok=True)
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书：超窗测试", state="running",
            workspace=str(ws),
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id

    app.state.settings.llm_agents_enabled = True
    try:
        with app.state.session_factory() as db:
            goal = db.get(Goal, g["id"])
            exp = db.get(Experiment, exp_id)
            result, run = experiment_workspace_agent(
                db, goal, exp, idea=DISPATCH_IDEA, settings=app.state.settings,
                transport=app.state.llm_transport,
            )
            db.commit()
    finally:
        app.state.settings.llm_agents_enabled = False
    assert result is None
    assert run is not None and run.status == "error" and OVERFLOW in run.error
    assert calls == []


# ---------------------------------------------------------------- 4) 草稿粗估包含工具/档案
def test_draft_rough_tokens_counts_tools_and_context(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=1600)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    _set_messages(app, d["id"], [
        {"role": "assistant", "content": "已记录项目名称。"},
        {"role": "user", "content": "名称：粗估测试项目，指标为准确率。"},
    ])
    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, d["id"])
        opts = resolve_options(_cfg(db, draft.user_id), app.state.settings)
        rough = _draft_rough_tokens(db, draft.user_id, draft, opts)
        history = _api_history(draft)
        base = estimate_tokens(_draft_system_text(db, draft.user_id, draft)) + 64 + sum(
            estimate_tokens(str(m.get("content") or ""))
            + estimate_tokens(json.dumps(m.get("tool_calls") or [], ensure_ascii=False))
            + 8
            for m in history
        )
    tools_tokens = estimate_tokens(json.dumps(DRAFT_TOOLS, ensure_ascii=False))
    assert rough > base  # 只算 system + 历史会低估
    assert rough >= base + tools_tokens


# ---------------------------------------------------------------- 5) 压缩请求不超窗且关闭思考
def test_draft_compaction_prompt_clipped_and_thinking_disabled(
    client, h_admin1, app, install_llm, enable_roles,
):
    configure_agent(client, h_admin1, context_tokens=8000, max_output_tokens=1600)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    history = []
    for i in range(60):
        history.append({"role": "user", "content": f"第{i}轮：" + "较早的对话背景与约束。" * 12})
        history.append({"role": "assistant", "content": f"已记录第{i}轮信息。"})
    _set_messages(app, d["id"], history)
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(200, json=chat_body("摘要：压缩后的对话摘要。"))

    install_llm(handler)
    max_summary = 700
    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, d["id"])
        user = db.get(User, draft.user_id)
        summary = _compact_draft_history(
            db, user, draft, app.state.settings, app.state.llm_transport,
            keep_recent=2, max_summary_tokens=max_summary,
        )
        db.commit()
    assert summary == "摘要：压缩后的对话摘要。"
    assert len(captured) == 1
    body = captured[0]
    assert body["messages"][0]["content"] == COMPACT_SYSTEM
    assert body.get("enable_thinking") is False  # 压缩一律关闭思考
    prompt = body["messages"][1]["content"]
    available = 8000 - PROTOCOL_OVERHEAD - max_summary
    assert estimate_tokens(prompt) <= available
    assert "【需要压缩的对话】" in prompt and "截断" in prompt


def test_workspace_compaction_prompt_clipped_and_thinking_disabled(
    client, h_admin1, app, install_llm, enable_roles,
):
    configure_agent(client, h_admin1, context_tokens=8000, max_output_tokens=1600)
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(200, json=chat_body("摘要：实验执行过程摘要。"))

    install_llm(handler)
    user_id = _user_id(app)
    messages: list[dict] = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "TASK"},
    ]
    for i in range(30):
        messages.append({"role": "assistant", "content": f"第{i}步：" + "读取并修改了训练脚本。" * 15})
        messages.append({"role": "tool", "content": f"第{i}步输出：" + "命令输出内容。" * 20})
    max_summary = 700
    with app.state.session_factory() as db:
        found = get_agent_client(db, user_id, app.state.settings, app.state.llm_transport)
        assert found is not None
        llm, _cfg_row, opts = found
        folded = _compact_workspace_messages(
            llm, opts, messages, keep_recent=2, max_summary_tokens=max_summary,
        )
    assert folded is not None
    assert len(captured) == 1
    body = captured[0]
    assert body["messages"][0]["content"] == COMPACT_SYSTEM
    assert body.get("enable_thinking") is False
    prompt = body["messages"][1]["content"]
    available = 8000 - PROTOCOL_OVERHEAD - max_summary
    assert estimate_tokens(prompt) <= available
    assert "【需要压缩的执行过程】" in prompt
