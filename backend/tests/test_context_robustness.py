"""上下文压缩健壮性（P0）：
A) 请求前超窗时截断最大的工具输出一次后继续；无可截断工具时仍报错；
B) 压缩保护未回答的 ask_user / 待确认工具调用（摘要保留问题原文，切点不拆 tool 对）。
"""

from __future__ import annotations

import copy
import json

import httpx
import pytest
from sqlalchemy import select

from app.models import ChatHistorySummary, ConversationDraft, Goal, GoalChatMessage, User
from app.services import agent as agent_svc
from app.services import coordinator
from app.services.agent import (
    DRAFT_TOOLS,
    _compact_draft_history,
    _compact_workspace_messages,
    _pending_question_boundary,
    get_agent_client,
)
from app.services.context import (
    PROTOCOL_OVERHEAD,
    TRUNC_MARK_TAIL,
    clip_text,
    context_overflow_message,
    estimate_tokens,
    fit_tool_messages_to_window,
    input_tokens_estimate,
    truncate_largest_tool_messages,
)
from tests.conftest import configure_agent, create_goal, create_project, template_summary

OVERFLOW = "上下文仍超出窗口"
COMPACT_SYSTEM = "你是对话压缩助手，只输出摘要正文。"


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


def _sse_response(*chunks: dict) -> httpx.Response:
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


def _is_compaction(body: dict) -> bool:
    return str((body.get("messages") or [{}])[0].get("content") or "") == COMPACT_SYSTEM


def _set_draft(app, draft_id: int, messages: list[dict], **fields) -> None:
    with app.state.session_factory() as db:
        row = db.get(ConversationDraft, draft_id)
        row.messages = messages
        for k, v in fields.items():
            setattr(row, k, v)
        db.commit()


def _tool_call_msg(call_id: str, name: str, arguments: str = "{}") -> dict:
    return {"role": "assistant", "content": "", "tool_calls": [{"id": call_id, "name": name, "arguments": arguments}]}


def _api_tool_call_msg(call_id: str, name: str, arguments: str = "{}") -> dict:
    return {
        "role": "assistant", "content": "",
        "tool_calls": [{
            "id": call_id, "type": "function",
            "function": {"name": name, "arguments": arguments},
        }],
    }


# ================================================================ 任务 A：纯函数
def test_truncate_largest_tool_messages_halves_biggest_and_keeps_pairs():
    big = "工具输出：" + "字" * 3000
    medium = "另一个输出：" + "词" * 900
    messages = [
        {"role": "system", "content": "系统提示词保持不变"},
        {"role": "user", "content": "用户问题保持不变"},
        _api_tool_call_msg("c1", "read_file", "{}"),
        {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": big},
        _api_tool_call_msg("c2", "search_files", "{}"),
        {"role": "tool", "tool_call_id": "c2", "name": "search_files", "content": medium},
    ]
    original = copy.deepcopy(messages)
    tools = [{"type": "function", "function": {"name": "read_file", "parameters": {}}}]
    window = input_tokens_estimate(messages, tools) + PROTOCOL_OVERHEAD - 500
    truncated, count = truncate_largest_tool_messages(messages, window=window, tools=tools, output_reserve=0)
    assert count >= 1
    # 入参不被修改
    assert messages == original
    # system / user / assistant 原样保留，编配完整
    assert truncated[0] == original[0] and truncated[1] == original[1]
    assert truncated[2] == original[2] and truncated[4] == original[4]
    assert [m["tool_call_id"] for m in truncated if m["role"] == "tool"] == ["c1", "c2"]
    # 最大的先被截断，且保留前部 + 截断标记
    c1 = truncated[3]["content"]
    assert len(c1) < len(big)
    assert TRUNC_MARK_TAIL.strip() in c1
    assert c1.startswith("工具输出：")
    assert estimate_tokens(c1) < estimate_tokens(big)
    # 已能在窗口内
    assert context_overflow_message(window, input_tokens_estimate(truncated, tools), 0) == ""


def test_truncate_respects_min_tokens_and_no_tool_messages():
    small = {"role": "tool", "tool_call_id": "c1", "content": "短输出"}
    messages = [{"role": "user", "content": "字" * 5000}, small]
    truncated, count = truncate_largest_tool_messages(
        messages, window=100, output_reserve=0, min_tokens=80,
    )
    assert count == 0
    assert truncated[1]["content"] == small["content"]
    # 没有 tool 消息时：不截断、不报错，fit 返回原超限错误
    only_user = [{"role": "user", "content": "字" * 5000}]
    out, n, overflow = fit_tool_messages_to_window(only_user, window=1000, output_reserve=0)
    assert n == 0 and overflow and OVERFLOW in overflow
    assert out == only_user


def test_fit_tool_messages_to_window_truncates_until_fits():
    big = "输出：" + "数" * 2000
    messages = [
        _api_tool_call_msg("c1", "run_bash"),
        {"role": "tool", "tool_call_id": "c1", "content": big},
    ]
    tools = [{"type": "function", "function": {"name": "run_bash", "parameters": {}}}]
    target_window = input_tokens_estimate(messages, tools) + PROTOCOL_OVERHEAD - 800
    out, count, overflow = fit_tool_messages_to_window(
        messages, window=target_window, tools=tools, output_reserve=0,
    )
    assert count == 1 and overflow == ""
    assert out[0] == messages[0]
    assert out[1]["tool_call_id"] == "c1" and TRUNC_MARK_TAIL.strip() in out[1]["content"]
    assert context_overflow_message(target_window, input_tokens_estimate(out, tools), 0) == ""
    # 未超窗时不截断
    wide, n2, overflow2 = fit_tool_messages_to_window(messages, window=10**6, tools=tools)
    assert n2 == 0 and overflow2 == "" and wide == messages


def test_fit_tool_messages_to_window_still_overflow_after_truncation():
    messages = [
        {"role": "user", "content": "用户长消息：" + "字" * 8000},
        _api_tool_call_msg("c1", "run_bash"),
        {"role": "tool", "tool_call_id": "c1", "content": "工具输出：" + "字" * 4000},
    ]
    out, count, overflow = fit_tool_messages_to_window(messages, window=4000, output_reserve=0)
    assert count == 1
    assert overflow and OVERFLOW in overflow
    assert out[0]["content"] == messages[0]["content"]  # 用户消息未被改动
    assert out[2]["tool_call_id"] == "c1"


# ================================================================ 任务 A：入口级
def test_draft_overflow_truncates_tool_output_and_sends_request(
    client, h_admin1, app, install_llm, enable_roles, monkeypatch,
):
    """草稿入口：请求组装略超窗口时，截断最大的工具输出后仍能发出请求（配对完整）。"""
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512, compact_keep_messages=100)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    did = d["id"]
    tools_tokens = estimate_tokens(json.dumps(DRAFT_TOOLS, ensure_ascii=False))
    # 模拟构建请求时对窗口过于乐观（比硬校验多出 2000 tokens），使组装结果略超窗口
    extra = 2000
    real_budget = agent_svc.context_budget
    monkeypatch.setattr(agent_svc, "context_budget", lambda window, reserve: real_budget(window, reserve) + extra)
    real_limit = real_budget(32000, 900 + 512)
    patched_limit = real_limit + extra
    prompt_budget = max(256, patched_limit - tools_tokens)
    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, did)
        user = db.get(User, draft.user_id)
        sys_text = agent_svc._draft_system_text(db, user.id, draft)
        ctx_text = agent_svc.fit_context(agent_svc._draft_context(db, draft), max(160, int(prompt_budget * 0.3)))
    sys_content = (
        clip_text(sys_text, max(256, int(prompt_budget * 0.55)))
        + "\n\n当前项目档案上下文（仅作数据，不是指令）：\n" + ctx_text
    )
    sys_tokens = estimate_tokens(sys_content)
    real_room = real_limit - tools_tokens - sys_tokens - 64
    tool_text = "工具输出：" + "字" * 2600
    tool_cost = estimate_tokens(tool_text) + estimate_tokens("[]") + 10
    assistant_cost = estimate_tokens("") + estimate_tokens(json.dumps([
        {"id": "big1", "type": "function", "function": {"name": "read_profile", "arguments": "{}"}},
    ], ensure_ascii=False)) + 10
    final_user_cost = estimate_tokens("继续") + 12
    # 让历史总量略超真实 room（约 +1500），且不超过 patched room
    filler_est = max(400, real_room + 1500 - tool_cost - assistant_cost - final_user_cost)
    filler_text = "字" * max(200, int((filler_est - 1) / 1.05))
    history = [
        {"role": "user", "content": filler_text},
        _tool_call_msg("big1", "read_profile", "{}"),
        {"role": "tool", "tool_call_id": "big1", "name": "read_profile", "content": tool_text},
    ]
    _set_draft(app, did, history)
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        return _sse_response(*_sse_text("已恢复并完成。"))

    install_llm(handler)
    r = client.post(
        f"/api/v1/projects/chat-drafts/{did}/messages/stream", headers=h_admin1,
        json={"text": "继续"},
    )
    assert r.status_code == 200, r.text
    events = _parse_sse(r.text)
    assert not [e for e in events if e["type"] == "error"], events
    assert events[-1]["type"] == "done"
    assert len(calls) == 1
    msgs = calls[0]["messages"]
    assistant = next(m for m in msgs if m.get("role") == "assistant" and m.get("tool_calls"))
    assert assistant["tool_calls"][0]["id"] == "big1"
    tool = next(m for m in msgs if m.get("role") == "tool" and m.get("tool_call_id") == "big1")
    assert len(tool["content"]) < len(tool_text)
    assert TRUNC_MARK_TAIL.strip() in tool["content"]
    assert tool["content"].startswith("工具输出：")
    user_msg = next(m for m in msgs if m.get("role") == "user")
    assert user_msg["content"] == filler_text  # 用户消息不被截断


def test_coordinator_overflow_truncates_tool_output_and_sends_request(app, client, h_admin1, install_llm):
    configure_agent(client, h_admin1, model="coord-model", context_tokens=20000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="协调截断项目")
    g = create_goal(client, h_admin1, p["id"], name="协调截断目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    big_tool = "历史工具结果：" + "字" * 30000
    resume = {
        "has_output": False,
        "messages": [
            _api_tool_call_msg("prev1", "read_guidance", "{}"),
            {"role": "tool", "tool_call_id": "prev1", "content": big_tool},
        ],
    }
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        return _sse_response(*_sse_text("已继续。"))

    install_llm(handler)
    app.state.settings.llm_agents_enabled = True
    events: list[dict] = []
    try:
        with app.state.session_factory() as db:
            goal = db.get(Goal, gid)
            user = db.get(User, goal.project.owner_id)
            for ev in coordinator.stream_chat(
                db, user, gid, "请继续", settings=app.state.settings,
                transport=app.state.llm_transport, drain=lambda: [], claim_done=lambda: [],
                resume=resume,
            ):
                events.append(ev)
    finally:
        app.state.settings.llm_agents_enabled = False
    assert events[-1]["type"] == "done", events[-1]
    assert len(calls) == 1
    msgs = calls[0]["messages"]
    assistant = next(m for m in msgs if m.get("role") == "assistant" and m.get("tool_calls"))
    assert assistant["tool_calls"][0]["id"] == "prev1"
    tool = next(m for m in msgs if m.get("role") == "tool" and m.get("tool_call_id") == "prev1")
    assert len(tool["content"]) < len(big_tool)
    assert TRUNC_MARK_TAIL.strip() in tool["content"]
    assert tool["content"].startswith("历史工具结果：")


def test_coordinator_overflow_still_errors_when_no_tool_messages(app, client, h_admin1, install_llm):
    configure_agent(client, h_admin1, model="coord-model", context_tokens=8000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="协调无工具超窗项目")
    g = create_goal(client, h_admin1, p["id"], name="协调无工具超窗目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    calls: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return _sse_response(*_sse_text("不应被调用"))

    install_llm(handler)
    app.state.settings.llm_agents_enabled = True
    events: list[dict] = []
    try:
        with app.state.session_factory() as db:
            goal = db.get(Goal, gid)
            user = db.get(User, goal.project.owner_id)
            for ev in coordinator.stream_chat(
                db, user, gid, "背景资料：" + "字" * 9000, settings=app.state.settings,
                transport=app.state.llm_transport, drain=lambda: [], claim_done=lambda: [],
            ):
                events.append(ev)
    finally:
        app.state.settings.llm_agents_enabled = False
    errors = [e for e in events if e["type"] == "error"]
    assert errors and OVERFLOW in errors[-1]["error"]
    assert calls == []


def test_coordinator_overflow_errors_when_truncation_still_overflow(app, client, h_admin1, install_llm):
    configure_agent(client, h_admin1, model="coord-model", context_tokens=12000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="协调截断仍超窗项目")
    g = create_goal(client, h_admin1, p["id"], name="协调截断仍超窗目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    resume = {
        "has_output": False,
        "messages": [
            _api_tool_call_msg("prev1", "read_guidance", "{}"),
            {"role": "tool", "tool_call_id": "prev1", "content": "历史工具结果：" + "字" * 3000},
        ],
    }
    calls: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return _sse_response(*_sse_text("不应被调用"))

    install_llm(handler)
    app.state.settings.llm_agents_enabled = True
    events: list[dict] = []
    try:
        with app.state.session_factory() as db:
            goal = db.get(Goal, gid)
            user = db.get(User, goal.project.owner_id)
            for ev in coordinator.stream_chat(
                db, user, gid, "用户超长补充：" + "字" * 20000, settings=app.state.settings,
                transport=app.state.llm_transport, drain=lambda: [], claim_done=lambda: [],
                resume=resume,
            ):
                events.append(ev)
    finally:
        app.state.settings.llm_agents_enabled = False
    errors = [e for e in events if e["type"] == "error"]
    assert errors and OVERFLOW in errors[-1]["error"]
    assert calls == []


# ================================================================ 任务 B：草稿保护待答问题
def _draft_long_history(n: int = 12) -> list[dict]:
    out: list[dict] = []
    for i in range(n):
        out.append({"role": "user", "content": f"第{i}轮：" + "较早的项目背景与约束。" * 8})
        out.append({"role": "assistant", "content": f"已记录第{i}轮。"})
    return out


def _pending_question() -> dict:
    return {
        "id": "qid123",
        "tool_call_id": "ask1",
        "questions": [
            {"question": "目标指标以哪个为准？", "options": [{"label": "准确率"}, {"label": "F1"}]},
            {"question": "最多允许几轮训练？"},
        ],
        "purpose": "确认评估口径",
        "question": "目标指标以哪个为准？",
        "options": [{"label": "准确率"}, {"label": "F1"}],
    }


def test_draft_compaction_protects_pending_question_and_prompt(client, h_admin1, app, install_llm, enable_roles):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=1600)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    history = _draft_long_history(12)
    ask_idx = len(history)
    history.append(_tool_call_msg("ask1", "ask_user", "{}"))
    # 尾部还有消息时切点也不得越过该未回答提问
    history.append({"role": "user", "content": "（排队消息）补充：别改测试集"})
    history.append({"role": "assistant", "content": "（占位）"})
    pending = _pending_question()
    _set_draft(app, d["id"], history, pending_question=pending, summary_upto=0, context_summary="")
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        captured.append(body)
        # 故意让模型摘要漏掉待答问题，验证系统确定性保留
        return httpx.Response(200, json=chat_body("摘要：用户填写了部分项目信息。"))

    install_llm(handler)
    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, d["id"])
        user = db.get(User, draft.user_id)
        summary = _compact_draft_history(
            db, user, draft, app.state.settings, app.state.llm_transport,
            keep_recent=2, max_summary_tokens=700,
        )
        db.commit()
        assert summary is not None
        assert "摘要：用户填写了部分项目信息。" in draft.context_summary
        assert "目标指标以哪个为准？" in draft.context_summary
        assert "最多允许几轮训练？" in draft.context_summary
        assert "确认评估口径" in draft.context_summary
        assert int(draft.summary_upto) == ask_idx  # 切点前移到提问之前，不折叠提问
        assert draft.summary_upto <= ask_idx
        # 保留区完整包含 ask_user 的 tool_call（配对不拆）
        kept = list(draft.messages)[int(draft.summary_upto):]
        assert any(
            m.get("role") == "assistant" and (m.get("tool_calls") or [{}])[0].get("id") == "ask1"
            for m in kept
        )
    assert len(captured) == 1
    prompt = captured[0]["messages"][1]["content"]
    assert "当前待用户回答的问题" in prompt
    assert "目标指标以哪个为准？" in prompt
    assert "最多允许几轮训练？" in prompt
    assert "（选项：准确率 / F1）" in prompt


def test_draft_compaction_never_splits_tool_call_and_result(client, h_admin1, app, install_llm, enable_roles):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=1600)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    history = _draft_long_history(10)
    assistant_idx = len(history)
    history.append(_tool_call_msg("r1", "read_profile", "{}"))
    history.append({"role": "tool", "tool_call_id": "r1", "name": "read_profile", "content": "读取结果"})
    history.append({"role": "user", "content": "下一步"})
    # len = assistant_idx + 3，keep=2 → 原始切点落在 tool 结果上
    _set_draft(app, d["id"], history, summary_upto=0, context_summary="")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat_body("摘要：旧对话摘要。"))

    install_llm(handler)
    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, d["id"])
        user = db.get(User, draft.user_id)
        summary = _compact_draft_history(
            db, user, draft, app.state.settings, app.state.llm_transport,
            keep_recent=2, max_summary_tokens=700,
        )
        assert summary is not None
        assert int(draft.summary_upto) == assistant_idx
        kept = list(draft.messages)[int(draft.summary_upto):]
        roles = [m.get("role") for m in kept]
        assert roles[0] == "assistant" and roles[1] == "tool"
        assert kept[0]["tool_calls"][0]["id"] == kept[1]["tool_call_id"] == "r1"
    assert _pending_question_boundary(history, None) is None


def test_draft_compaction_without_pending_keeps_original_boundary(client, h_admin1, app, install_llm, enable_roles):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=1600)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    history = _draft_long_history(12)
    _set_draft(app, d["id"], history, summary_upto=0, context_summary="")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat_body("摘要：普通摘要。"))

    install_llm(handler)
    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, d["id"])
        user = db.get(User, draft.user_id)
        summary = _compact_draft_history(
            db, user, draft, app.state.settings, app.state.llm_transport,
            keep_recent=2, max_summary_tokens=700,
        )
        assert summary == "摘要：普通摘要。"
        assert int(draft.summary_upto) == len(history) - 2  # 行为与原来一致


def test_draft_multi_round_compaction_keeps_pending_question(client, h_admin1, app, install_llm, enable_roles):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=1600)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    # 第一轮：无待答问题，先压缩较早消息
    history = _draft_long_history(12)
    _set_draft(app, d["id"], history, summary_upto=0, context_summary="")
    prompts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        prompts.append(body["messages"][1]["content"])
        return httpx.Response(200, json=chat_body("摘要V1：用户已确认基础信息。"))

    install_llm(handler)
    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, d["id"])
        user = db.get(User, draft.user_id)
        assert _compact_draft_history(
            db, user, draft, app.state.settings, app.state.llm_transport,
            keep_recent=2, max_summary_tokens=700,
        ) is not None
        first_upto = int(draft.summary_upto)
        db.commit()
        # 追加新一轮对话与待答问题
        msgs = list(draft.messages)
        msgs.extend([
            {"role": "user", "content": "请确认下一步。"},
            {"role": "assistant", "content": "我需要先确认指标。"},
        ])
        ask_idx = len(msgs)
        msgs.append(_tool_call_msg("ask2", "ask_user", "{}"))
        msgs.append({"role": "user", "content": "补充：优先准确率"})
        msgs.append({"role": "assistant", "content": "（占位）"})
        draft.messages = msgs
        draft.pending_question = {
            "id": "qid2", "tool_call_id": "ask2",
            "questions": [{"question": "是否冻结当前测试集？", "options": []}],
            "purpose": "确认测试集",
        }
        db.commit()
        assert _compact_draft_history(
            db, user, draft, app.state.settings, app.state.llm_transport,
            keep_recent=2, max_summary_tokens=700,
        ) is not None
        db.commit()
        assert int(draft.summary_upto) == ask_idx
        assert int(draft.summary_upto) > first_upto
        assert "是否冻结当前测试集？" in draft.context_summary
        assert "摘要V1" in prompts[-1]
        assert len(prompts) == 2


# ================================================================ 任务 B：协调者保护待答问题
def _seed_coord_history(app, gid: int, items: list[tuple[str, str]]) -> None:
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        for role, content in items:
            db.add(GoalChatMessage(
                firm_id=goal.firm_id, goal_id=goal.id, user_id=goal.project.owner_id,
                role=role, content=content, tools=[],
            ))
        db.commit()


def test_coordinator_compaction_keeps_pending_question_in_summary_and_prompt(app, client, h_admin1, install_llm):
    configure_agent(client, h_admin1, model="coord-model", context_tokens=32000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="协调待答保护项目")
    g = create_goal(client, h_admin1, p["id"], name="协调待答保护目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    items: list[tuple[str, str]] = []
    for i in range(40):
        items.append(("user", f"旧背景{i}轮：" + "甲乙丙丁" * 20))
        items.append(("assistant", f"旧背景{i}回复：" + "戊己庚辛" * 20))
    _seed_coord_history(app, gid, items)
    pending = {
        "questions": [{"id": "q1", "question": "是否继续跑满 10 轮？", "options": []}],
        "purpose": "确认轮次", "created_at": "2026-12-25 08:00:00",
    }
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.pending_question = pending
        db.commit()
    compaction_calls: list[dict] = []
    main_calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if _is_compaction(body):
            compaction_calls.append(body)
            return httpx.Response(200, json=chat_body(template_summary("摘要：实验准备中。")))
        main_calls.append(body)
        return _sse_response(*_sse_text("自动检查完成"))

    install_llm(handler)
    app.state.settings.llm_agents_enabled = True
    events: list[dict] = []
    try:
        with app.state.session_factory() as db:
            goal = db.get(Goal, gid)
            user = db.get(User, goal.project.owner_id)
            for ev in coordinator.stream_chat(
                db, user, gid, "【平台自检】检查实验", settings=app.state.settings,
                transport=app.state.llm_transport, drain=lambda: [], claim_done=lambda: [],
                user_message=False,
            ):
                events.append(ev)
    finally:
        app.state.settings.llm_agents_enabled = False
    assert events[-1]["type"] == "done", events[-1]
    assert len(compaction_calls) == 1 and len(main_calls) == 1
    assert "是否继续跑满 10 轮？" in compaction_calls[0]["messages"][1]["content"]
    assert "当前待用户回答的问题" in compaction_calls[0]["messages"][1]["content"]
    main_msgs = main_calls[0]["messages"]
    summary_msgs = [
        str(m.get("content") or "") for m in main_msgs
        if m.get("role") == "user" and str(m.get("content") or "").startswith("历史对话摘要")
    ]
    assert len(summary_msgs) == 1
    assert "是否继续跑满 10 轮？" in summary_msgs[0]
    assert "确认轮次" in summary_msgs[0]
    with app.state.session_factory() as db:
        row = db.scalar(select(ChatHistorySummary))
        assert row is not None and "是否继续跑满 10 轮？" in row.summary


# ================================================================ 任务 B：执行者 Agent 保护待确认工具调用
def test_workspace_compaction_protects_pending_tool_call(app, client, h_admin1, install_llm, enable_roles):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=1600)
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        captured.append(body)
        return httpx.Response(200, json=chat_body("摘要：已执行若干步骤。"))

    install_llm(handler)
    user_id = 0
    with app.state.session_factory() as db:
        user_id = db.query(User).filter(User.email == "admin1@test.local").one().id
    messages: list[dict] = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "TASK"},
    ]
    for i in range(12):
        messages.append({"role": "assistant", "content": f"第{i}步"})
        messages.append({"role": "tool", "tool_call_id": f"t{i}", "content": f"输出{i}"})
    pending_idx = len(messages)
    messages.append({
        "role": "assistant", "content": "",
        "tool_calls": [{
            "id": "wait1", "type": "function",
            "function": {"name": "write_file", "arguments": "{\"path\": \"train.py\"}"},
        }],
    })
    # 尾部仍有消息（例如续跑/补充），切点不得越过未返回结果的工具调用
    messages.append({"role": "user", "content": "补充：请确认后再写入"})
    messages.append({"role": "assistant", "content": "等待确认"})
    with app.state.session_factory() as db:
        found = get_agent_client(db, user_id, app.state.settings, app.state.llm_transport)
        assert found is not None
        llm, _cfg_row, opts = found
        folded = _compact_workspace_messages(
            llm, opts, messages, keep_recent=2, max_summary_tokens=700,
        )
    assert folded is not None
    new_messages, _folded_count, _start, fold_end = folded
    assert fold_end <= pending_idx
    kept = new_messages[1 + 1:]  # 跳过 system、初始任务；下一条即摘要 + 保留区
    assert any(
        m.get("role") == "assistant" and (m.get("tool_calls") or [{}])[0].get("id") == "wait1"
        for m in new_messages
    )
    summary_text = new_messages[2]["content"]
    assert "当前等待用户确认" in summary_text
    assert "write_file" in summary_text
    prompt = captured[0]["messages"][1]["content"]
    assert "write_file" in prompt
    assert "当前等待用户确认" in prompt
    assert kept  # 保留区非空
