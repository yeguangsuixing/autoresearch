"""思考过程（reasoning）解析、流式推送与持久化测试。

覆盖：
- LLM 流式 / 非流式解析 reasoning_content、reasoning、thinking（字符串、list、dict）
- reasoning 不混入正文与工具调用；done 携带完整 reasoning；已输出 reasoning 后不重试
- 项目草稿（draft_agent_turn）SSE reasoning 事件、落库与历史请求不带 reasoning 字段
- 协调者（coordinator.stream_chat）与模型训练专家（research_director_chat.stream_chat）同理
- 执行者 Agent trace 的 reasoning 事件写入、查询与轮次统计
- 旧库自动补 reasoning 列
"""

from __future__ import annotations

import json

import httpx
import pytest

from app.db.session import init_schema
from app.providers.llm import EmptyContentError, LLMClient, LLMError, reasoning_text
from app.services import experiment_trace
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import _post_stream, _sse_response, _sse_text
from tests.test_chat_runtime import _post_coord_stream, _wait_coord_messages
from tests.test_research_director_chat import (
    _post_director_stream,
    _roles_on,
    _wait_director_messages,
)


# ---------------------------------------------------------------- helpers
def _chunk(delta: dict, *, finish: str | None = None, model: str = "orbit-demo") -> dict:
    return {
        "id": "s", "object": "chat.completion.chunk", "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }


def _reasoning_chunk(field: str, value) -> dict:
    return _chunk({field: value})


def _sse_tool_call(name: str, args: dict, call_id: str = "call_1") -> list[dict]:
    raw = json.dumps(args, ensure_ascii=False)
    return [
        _chunk({"tool_calls": [{"index": 0, "id": call_id, "type": "function",
                                "function": {"name": name, "arguments": raw}}]}),
        _chunk({}, finish="tool_calls"),
    ]


def _llm(handler, **kw) -> LLMClient:
    return LLMClient(
        "https://x.example/v1", "k", "m", max_retries=kw.pop("max_retries", 0),
        backoff_seconds=0, transport=httpx.MockTransport(handler), **kw,
    )


# ---------------------------------------------------------------- 1) LLM 解析
def test_reasoning_text_extracts_string_list_and_dict():
    assert reasoning_text("思考") == "思考"
    assert reasoning_text([{"type": "text", "text": "甲"}, "乙"]) == "甲乙"
    assert reasoning_text({"text": "丙"}) == "丙"
    assert reasoning_text({"content": [{"text": "丁"}]}) == "丁"
    assert reasoning_text({"unknown": 1}) == ""
    assert reasoning_text(None) == "" and reasoning_text(123) == ""


def test_llm_stream_parses_reasoning_fields_without_mixing_content():
    def handler(request: httpx.Request) -> httpx.Response:
        return _sse_response(
            _reasoning_chunk("reasoning_content", "思考一"),
            _reasoning_chunk("reasoning_content", [{"type": "text", "text": "思考二"}]),
            _reasoning_chunk("reasoning", "思考三"),
            _reasoning_chunk("thinking", {"text": "思考四"}),
            _chunk({"reasoning": "思考五", "content": "正文"}),
            _chunk({"content": "结束"}, finish="stop"),
        )

    events = list(_llm(handler).chat_stream([{"role": "user", "content": "x"}]))
    reasoning_events = [data for kind, data in events if kind == "reasoning"]
    assert reasoning_events == ["思考一", "思考二", "思考三", "思考四", "思考五"]
    texts = [data for kind, data in events if kind == "text"]
    assert "".join(texts) == "正文结束"
    assert all("思考" not in t for t in texts)
    # 同一分片内 reasoning 在正文之前发出
    kinds = [kind for kind, _ in events]
    idx_last_reasoning = max(i for i, k in enumerate(kinds) if k == "reasoning")
    idx_first_text = kinds.index("text")
    assert idx_last_reasoning < idx_first_text
    done = next(data for kind, data in events if kind == "done")
    assert done["reasoning"] == "思考一思考二思考三思考四思考五"
    assert done["content"] == "正文结束" and done["tool_calls"] == []


def test_llm_stream_reasoning_does_not_break_tool_calls():
    def handler(request: httpx.Request) -> httpx.Response:
        return _sse_response(
            _reasoning_chunk("reasoning_content", "先调用工具"),
            *_sse_tool_call("update_profile", {"名称": "项目"}),
        )

    events = list(_llm(handler).chat_stream([{"role": "user", "content": "x"}]))
    assert [d for k, d in events if k == "reasoning"] == ["先调用工具"]
    assert [d for k, d in events if k == "text"] == []
    done = next(d for k, d in events if k == "done")
    assert done["reasoning"] == "先调用工具"
    assert done["tool_calls"][0]["name"] == "update_profile"
    assert json.loads(done["tool_calls"][0]["arguments"]) == {"名称": "项目"}


def test_llm_non_stream_returns_reasoning_and_keeps_empty_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "model": "m",
            "choices": [{"message": {"role": "assistant", "content": "答案",
                                     "reasoning_content": "思路"}, "finish_reason": "stop"}],
        })

    res = _llm(handler).chat([{"role": "user", "content": "x"}])
    assert res["content"] == "答案" and res["reasoning"] == "思路"

    def only_reasoning(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "", "reasoning_content": "只有思考"},
                         "finish_reason": "stop"}],
        })

    with pytest.raises(EmptyContentError):
        _llm(only_reasoning).chat([{"role": "user", "content": "x"}])


def test_llm_stream_json_fallback_includes_reasoning():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "model": "m",
            "choices": [{"message": {"role": "assistant", "content": "答案", "thinking": "思路"},
                         "finish_reason": "stop"}],
        })

    events = list(_llm(handler).chat_stream([{"role": "user", "content": "x"}]))
    assert [d for k, d in events if k == "reasoning"] == ["思路"]
    assert [d for k, d in events if k == "text"] == ["答案"]
    done = next(d for k, d in events if k == "done")
    assert done["reasoning"] == "思路" and done["content"] == "答案"


def test_llm_stream_reasoning_only_does_not_retry():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return _sse_response(
            _reasoning_chunk("reasoning_content", "只有思考"),
            _chunk({}, finish="stop"),
        )

    client = _llm(handler, max_retries=2)
    got = []
    with pytest.raises(EmptyContentError):
        for kind, data in client.chat_stream([{"role": "user", "content": "x"}]):
            got.append((kind, data))
    assert got == [("reasoning", "只有思考")]
    assert calls["n"] == 1


def test_llm_stream_does_not_retry_after_reasoning_emitted(monkeypatch):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return _sse_response(_chunk({}, finish="stop"))

    def fake_consume(self, resp, model=None):
        yield "reasoning", "先想一步"
        raise LLMError("上游临时失败", retryable=True)

    monkeypatch.setattr(LLMClient, "_consume_stream", fake_consume)
    client = _llm(handler, max_retries=2)
    got = []
    with pytest.raises(LLMError):
        for kind, data in client.chat_stream([{"role": "user", "content": "x"}]):
            got.append((kind, data))
    assert got == [("reasoning", "先想一步")]
    assert calls["n"] == 1  # 已推送 reasoning，不再重试（避免重复推送思考内容）


# ---------------------------------------------------------------- 2) 项目草稿
def test_draft_streams_and_persists_reasoning(client, h_admin1, app):
    configure_agent(client, h_admin1)
    calls: list[dict] = []
    full_reasoning = "先确认项目名称，再询问研究任务。"

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return _sse_response(
            _reasoning_chunk("reasoning_content", "先确认项目名称，"),
            _reasoning_chunk("reasoning", "再询问研究任务。"),
            *_sse_text("好的，请问研究任务是什么？"),
        )

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
        events = _post_stream(client, h_admin1, d["id"], {"text": "名称：声学实验项目 A"})
        reasoning_events = [e for e in events if e["type"] == "reasoning"]
        assert "".join(e["delta"] for e in reasoning_events) == full_reasoning
        kinds = [e["type"] for e in events]
        assert kinds.index("reasoning") < kinds.index("text") and kinds[-1] == "done"
        texts = [e["delta"] for e in events if e["type"] == "text"]
        assert "".join(texts) == "好的，请问研究任务是什么？"
        assert all("先确认" not in t for t in texts)
        done = events[-1]
        last = done["draft"]["messages"][-1]
        assert last["role"] == "assistant" and last["reasoning"] == full_reasoning
        assert last["content"] == "好的，请问研究任务是什么？"
        # GET 草稿同样返回持久化的 reasoning
        draft = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()
        assert draft["messages"][-1]["reasoning"] == full_reasoning

        # 第二轮：历史请求中不能携带 reasoning 字段
        events2 = _post_stream(client, h_admin1, d["id"], {"text": "做文本分类"})
        assert any(e["type"] == "reasoning" for e in events2)
        assert len(calls) == 2
        for body in calls:
            for m in body["messages"]:
                assert "reasoning" not in m
        assistant_history = [m for m in calls[1]["messages"] if m["role"] == "assistant"][-1]
        assert assistant_history["content"] == "好的，请问研究任务是什么？"
        assert "reasoning" not in assistant_history
    finally:
        app.state.llm_agents_enabled = False
        app.state.llm_transport = None


def test_draft_tool_round_persists_reasoning_without_leaking_to_model(client, h_admin1, app):
    configure_agent(client, h_admin1)
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if body["messages"][-1].get("role") == "tool":
            return _sse_response(
                _reasoning_chunk("reasoning_content", "已记录名称，回复用户。"),
                *_sse_text("已记录项目名称。"),
            )
        return _sse_response(
            _reasoning_chunk("reasoning_content", "调用 update_profile 记录名称。"),
            *_sse_tool_call("update_profile", {"名称": "声学实验项目 B", "purpose": "记录名称"}),
        )

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
        events = _post_stream(client, h_admin1, d["id"], {"text": "名称：声学实验项目 B"})
        done = events[-1]
        assert done["type"] == "done"
        msgs = done["draft"]["messages"]
        tool_assistant = next(m for m in msgs if m["role"] == "assistant" and m.get("tool_calls"))
        assert tool_assistant["reasoning"] == "调用 update_profile 记录名称。"
        final_assistant = msgs[-1]
        assert final_assistant["reasoning"] == "已记录名称，回复用户。"
        reasoning_stream = "".join(e["delta"] for e in events if e["type"] == "reasoning")
        assert reasoning_stream == "调用 update_profile 记录名称。已记录名称，回复用户。"
        # 第二轮请求带上了 tool_calls 的 assistant 消息，但不带 reasoning 字段
        assert len(calls) == 2
        for body in calls:
            for m in body["messages"]:
                assert "reasoning" not in m
        tc_msg = next(m for m in calls[1]["messages"] if m["role"] == "assistant" and m.get("tool_calls"))
        assert tc_msg["tool_calls"][0]["function"]["name"] == "update_profile"
    finally:
        app.state.llm_agents_enabled = False
        app.state.llm_transport = None


# ---------------------------------------------------------------- 3) 协调者
def test_coordinator_streams_and_persists_reasoning(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="思考过程协调项目")
    g = create_goal(client, h_admin1, p["id"], name="思考过程目标", target=[99.9, None, None], concurrency=2)
    assert client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1).status_code == 200
    calls: list[dict] = []
    full_reasoning = "判断当前进展：实验在运行中。"

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return _sse_response(
            _reasoning_chunk("reasoning_content", "判断当前进展："),
            _reasoning_chunk("thinking", {"text": "实验在运行中。"}),
            *_sse_text("目前实验在运行中，尚无新结果。"),
        )

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        events = _post_coord_stream(client, h_admin1, g["id"], {"text": "现在进展如何？"})
        reasoning_events = [e for e in events if e["type"] == "reasoning"]
        assert "".join(e["delta"] for e in reasoning_events) == full_reasoning
        kinds = [e["type"] for e in events]
        assert kinds.index("reasoning") < kinds.index("text") and kinds[-1] == "done"
        texts = "".join(e.get("text", "") for e in events if e["type"] == "text")
        assert texts.startswith("目前实验在运行中")
        done = events[-1]
        assert done["message"]["reasoning"] == full_reasoning
        assert done["message"]["content"].startswith("目前实验在运行中")
        msgs = _wait_coord_messages(client, h_admin1, g["id"], 2)
        assert [m["role"] for m in msgs] == ["user", "assistant"]
        assert msgs[1]["reasoning"] == full_reasoning
        assert msgs[0]["reasoning"] == ""

        # 第二轮：历史消息请求不包含 reasoning
        events2 = _post_coord_stream(client, h_admin1, g["id"], {"text": "接下来做什么？"})
        assert any(e["type"] == "reasoning" for e in events2)
        _wait_coord_messages(client, h_admin1, g["id"], 4)
        assert len(calls) == 2
        for body in calls:
            for m in body["messages"]:
                assert "reasoning" not in m
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


def test_coordinator_save_items_accepts_legacy_three_tuples():
    from app.services.coordinator import _item_fields

    assert _item_fields(("user", "你好", [])) == ("user", "你好", [], "")
    assert _item_fields(("assistant", "回复", [{"name": "x"}], "思考")) == (
        "assistant", "回复", [{"name": "x"}], "思考"
    )


# ---------------------------------------------------------------- 4) 模型训练专家
def test_director_streams_and_persists_reasoning(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="思考过程专家项目")
    pid = p["id"]
    calls: list[dict] = []
    full_reasoning = "对比目标战略与研究现状。"

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return _sse_response(
            _reasoning_chunk("reasoning_content", "对比目标战略"),
            _reasoning_chunk("reasoning", [{"text": "与研究现状。"}]),
            *_sse_text("建议先验证学习率衰减方向。"),
        )

    with _roles_on(app, handler):
        events = _post_director_stream(client, h_admin1, pid, {"text": "当前方向合理吗？"})
        reasoning_events = [e for e in events if e["type"] == "reasoning"]
        assert "".join(e["delta"] for e in reasoning_events) == full_reasoning
        kinds = [e["type"] for e in events]
        assert kinds.index("reasoning") < kinds.index("text") and kinds[-1] == "done"
        assert "".join(e.get("text", "") for e in events if e["type"] == "text") == "建议先验证学习率衰减方向。"
        done = events[-1]
        assert done["message"]["reasoning"] == full_reasoning
        msgs = _wait_director_messages(client, h_admin1, pid, 2)
        assert [m["role"] for m in msgs] == ["user", "assistant"]
        assert msgs[1]["reasoning"] == full_reasoning
        assert msgs[1]["content"] == "建议先验证学习率衰减方向。"
        assert msgs[0]["reasoning"] == ""

        # 第二轮：历史请求不包含 reasoning 字段
        events2 = _post_director_stream(client, h_admin1, pid, {"text": "还有别的建议吗？"})
        assert any(e["type"] == "reasoning" for e in events2)
        _wait_director_messages(client, h_admin1, pid, 4)
        assert len(calls) == 2
        for body in calls:
            for m in body["messages"]:
                assert "reasoning" not in m


# ---------------------------------------------------------------- 5) 执行者 Agent trace
def test_experiment_trace_records_reasoning_per_round(client, h_admin1, app, tmp_path):
    from app.models import Experiment, Goal
    from app.services.agent import experiment_workspace_agent
    from tests.test_experiment_agent_trace import DISPATCH_IDEA

    configure_agent(client, h_admin1, context_tokens=32000)
    p = create_project(client, h_admin1, name="思考过程 trace 项目")
    g = create_goal(client, h_admin1, p["id"], name="思考过程 trace 目标", target=[99.9, None, None], concurrency=1)
    ws = tmp_path / f"ws-{g['id']}"
    ws.mkdir(parents=True, exist_ok=True)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书：测试实验", state="running", workspace=str(ws),
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id

    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        prompt = "\n".join(str(m.get("content") or "") for m in body.get("messages", []))
        assert body.get("tools") and "你在实验工作目录中工作" in prompt
        state["n"] += 1
        if state["n"] == 1:
            return _sse_response(
                _reasoning_chunk("reasoning_content", "第一步：写入 hello.txt。"),
                _chunk({"content": "先写入 hello.txt"}),
                *_sse_tool_call("write_file", {"path": "hello.txt", "content": "hi\n", "purpose": "新建文件"}, call_id="tc-1"),
            )
        return _sse_response(
            _reasoning_chunk("reasoning_content", "第二步：总结改动。"),
            *_sse_text("已完成 hello.txt 修改。"),
        )

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        with app.state.session_factory() as db:
            goal = db.get(Goal, g["id"])
            exp = db.get(Experiment, exp_id)
            result, _run = experiment_workspace_agent(
                db, goal, exp, idea=DISPATCH_IDEA, settings=app.state.settings,
                transport=app.state.llm_transport,
            )
            db.commit()
            assert result and result["summary"] == "已完成 hello.txt 修改。"
        r = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1)
        assert r.status_code == 200, r.text
        data = r.json()
        events = data["events"]
        reasoning_events = [e for e in events if e["type"] == "reasoning"]
        assert [e["content"] for e in reasoning_events] == ["第一步：写入 hello.txt。", "第二步：总结改动。"]
        idx = [i for i, e in enumerate(events) if e["type"] == "reasoning"]
        assistant_idx = [i for i, e in enumerate(events) if e["type"] == "assistant"]
        assert len(assistant_idx) == 2
        # 每轮 reasoning 都排在当轮 assistant 事件之前
        assert idx[0] < assistant_idx[0] < idx[1] < assistant_idx[1]
        # 轮次与工具统计只数 assistant / tool_call，不受新事件影响
        assert data["runtime"]["rounds"] == 2 and data["runtime"]["tool_calls"] == 1
        assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
        assert "reasoning" in experiment_trace.EVENT_TYPES
    finally:
        app.state.llm_agents_enabled = False
        app.state.llm_transport = None


# ---------------------------------------------------------------- 6) 旧库补列
def test_init_schema_adds_reasoning_columns_to_existing_tables(tmp_path):
    from sqlalchemy import create_engine, inspect, text

    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE goal_chat_messages (id INTEGER PRIMARY KEY, firm_id INTEGER NOT NULL, "
            "goal_id INTEGER NOT NULL, user_id INTEGER NOT NULL, role VARCHAR(20) NOT NULL, "
            "content TEXT NOT NULL, tools JSON NOT NULL, created_at DATETIME)"
        ))
        conn.execute(text(
            "CREATE TABLE project_director_messages (id INTEGER PRIMARY KEY, firm_id INTEGER NOT NULL, "
            "project_id INTEGER NOT NULL, user_id INTEGER, role VARCHAR(20) NOT NULL, "
            "content TEXT NOT NULL, tools JSON NOT NULL, created_at DATETIME)"
        ))
        conn.execute(text(
            "INSERT INTO goal_chat_messages (id, firm_id, goal_id, user_id, role, content, tools) "
            "VALUES (1, 1, 1, 1, 'assistant', '你好', '[]')"
        ))
    init_schema(engine)
    for table in ("goal_chat_messages", "project_director_messages"):
        cols = {c["name"] for c in inspect(engine).get_columns(table)}
        assert "reasoning" in cols, table
    with engine.connect() as conn:
        row = conn.execute(text("SELECT reasoning FROM goal_chat_messages WHERE id = 1")).one()
    assert row[0] == ""
    init_schema(engine)  # 幂等
