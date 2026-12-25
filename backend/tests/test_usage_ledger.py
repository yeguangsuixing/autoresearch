"""Token 用量账本（usage_ledger）测试：提取、成本折算、落账与多维聚合。"""

from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import select

from app.models import Goal, GoalChatMessage, TokenUsageRecord
from app.services import (
    usage_ledger,
)
from tests.conftest import configure_agent, create_goal, create_project, template_summary
from tests.test_context_p1 import (
    COMPACT_SYSTEM,
    _coord_events,
    _sse_text,
    _sse_tools,
)


def chat_body(content: str, model: str = "mock-model", usage: dict | None = None) -> dict:
    body = {
        "id": "chatcmpl-test", "object": "chat.completion", "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
    }
    if usage is not None:
        body["usage"] = usage
    else:
        body["usage"] = {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20}
    return body


def _goal(client, h_admin1, name):
    p = create_project(client, h_admin1, name=name)
    g = create_goal(client, h_admin1, p["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    return p, g


# ---------------------------------------------------------------- 提取与估算
def test_extract_usage_openai_and_deepseek():
    openai = {"usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}}
    assert usage_ledger.extract_usage(openai) == {
        "prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150,
    }
    ds = {"usage": {
        "prompt_tokens": 100, "completion_tokens": 80, "total_tokens": 180,
        "completion_tokens_details": {"reasoning_tokens": 30},
    }}
    extracted = usage_ledger.extract_usage(ds)
    assert extracted["reasoning_tokens"] == 30
    assert extracted["total_tokens"] == 180
    assert usage_ledger.extract_usage({}) == {}
    assert usage_ledger.extract_usage(None) == {}
    # total 缺失时由 prompt+completion 推得
    partial = usage_ledger.extract_usage({"usage": {"prompt_tokens": 10, "completion_tokens": 5}})
    assert partial["total_tokens"] == 15


def test_estimate_usage_flagged():
    messages = [{"role": "user", "content": "甲乙丙丁" * 50}]
    usage = usage_ledger.estimate_usage(messages, "回复内容")
    assert usage["estimated"] == 1
    assert usage["prompt_tokens"] > 0
    assert usage["completion_tokens"] > 0
    assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]


# ---------------------------------------------------------------- 成本折算
def test_compute_cost_known_model():
    ic, oc, tc, key = usage_ledger.compute_cost("gpt-4o", 1_000_000, 1_000_000)
    assert (ic, oc, tc) == (2.5, 10.0, 12.5)
    assert key == "gpt-4o"


def test_compute_cost_vendor_prefix_matching():
    ic, _oc, _tc, key = usage_ledger.compute_cost("openai/gpt-4o-mini", 1_000_000, 0)
    assert key == "gpt-4o-mini"
    assert ic == pytest.approx(0.15)


def test_compute_cost_unknown_model_uses_default():
    ic, oc, tc, key = usage_ledger.compute_cost("totally-unknown-model", 1_000_000, 1_000_000)
    assert key == "default"
    assert (ic, oc) == (0.5, 1.5)


# ---------------------------------------------------------------- 落账
def test_record_usage_persists_with_costs(app, client, h_admin1):
    _p, g = _goal(client, h_admin1, "用量账本项目")
    gid = g["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        row_id = usage_ledger.record_usage(
            db, None, firm_id=goal.firm_id, user_id=goal.project.owner_id,
            scope_type="coordinator", scope_id=gid, kind="chat",
            model="gpt-4o", provider="openai", base_url="https://api.example/v1",
            usage={"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500},
            duration_ms=1200,
        )
        db.commit()
        row = db.get(TokenUsageRecord, row_id)
    assert row is not None
    assert row.prompt_tokens == 1000 and row.completion_tokens == 500 and row.total_tokens == 1500
    assert row.input_cost == pytest.approx(0.0025)
    assert row.output_cost == pytest.approx(0.005)
    assert row.total_cost == pytest.approx(0.0075)
    assert row.pricing_version == "gpt-4o"
    assert row.estimated == 0
    assert row.scope_type == "coordinator"


def test_request_observer_writes_usage_record(app, client, h_admin1):
    """协调者对话请求完成后，RequestRecorder 应将 usage 写入账本。"""
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512)
    _p, g = _goal(client, h_admin1, "观察者落账项目")
    gid = g["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        db.add(GoalChatMessage(
            firm_id=goal.firm_id, goal_id=gid, user_id=goal.project.owner_id,
            role="user", content="你好",
        ))
        db.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        obj = {
            "id": "chatcmpl-test", "object": "chat.completion", "model": "mock-model",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "已收到。"},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 500, "completion_tokens": 100, "total_tokens": 600},
        }
        if body.get("stream"):
            chunks = [
                {"choices": [{"index": 0, "delta": {"role": "assistant", "content": "已收到。"}, "finish_reason": None}]},
                {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                {"usage": {"prompt_tokens": 500, "completion_tokens": 100, "total_tokens": 600}},
            ]
            raw = "".join("data: " + json.dumps(c, ensure_ascii=False) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=raw.encode("utf-8"))
        return httpx.Response(200, json=obj)

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        from tests.test_context_p1 import _coord_events

        events = _coord_events(app, gid, "你好")
        assert events, "应产生事件"
        last = events[-1]
        assert last["type"] == "done", f"最后事件非 done：{last}"
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None

    with app.state.session_factory() as db:
        rows = db.scalars(select(TokenUsageRecord).where(
            TokenUsageRecord.scope_type == "coordinator", TokenUsageRecord.scope_id == gid,
        )).all()
    assert rows, "应至少写入一条用量账本"
    total_tokens = sum(r.total_tokens for r in rows)
    assert total_tokens >= 600
    assert all(r.model for r in rows)


# ---------------------------------------------------------------- 聚合
def test_aggregate_usage_by_model_and_scope(app, client, h_admin1):
    _p, g = _goal(client, h_admin1, "多维聚合项目")
    gid = g["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        uid = goal.project.owner_id
        fid = goal.firm_id
        usage_ledger.record_usage(
            db, None, firm_id=fid, user_id=uid, scope_type="coordinator", scope_id=gid,
            kind="chat", model="gpt-4o",
            usage={"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500},
        )
        usage_ledger.record_usage(
            db, None, firm_id=fid, user_id=uid, scope_type="coordinator", scope_id=gid,
            kind="chat", model="gpt-4o",
            usage={"prompt_tokens": 2000, "completion_tokens": 1000, "total_tokens": 3000},
        )
        usage_ledger.record_usage(
            db, None, firm_id=fid, user_id=uid, scope_type="experiment_agent", scope_id=99,
            kind="workspace", model="deepseek-chat",
            usage={"prompt_tokens": 300, "completion_tokens": 100, "total_tokens": 400},
        )
        db.commit()

    # 按模型聚合
    result = usage_ledger.aggregate_usage(db, group_by=["model"])
    assert result["totals"]["requests"] == 3
    assert result["totals"]["total_tokens"] == 4900
    by_model = {g_["model"]: g_ for g_ in result["groups"]}
    assert by_model["gpt-4o"]["requests"] == 2
    assert by_model["gpt-4o"]["total_tokens"] == 4500
    assert by_model["deepseek-chat"]["total_tokens"] == 400
    # 成本按不同模型单价分别折算
    assert by_model["gpt-4o"]["total_cost"] == pytest.approx(0.0225)
    assert by_model["deepseek-chat"]["total_cost"] == pytest.approx(
        300 / 1e6 * 0.27 + 100 / 1e6 * 1.10, rel=1e-4,
    )

    # 按链路聚合 + 过滤
    result2 = usage_ledger.aggregate_usage(db, scope_type="coordinator", group_by=["scope_type"])
    assert result2["totals"]["total_tokens"] == 4500
    assert len(result2["groups"]) == 1

    # 按用户聚合
    result3 = usage_ledger.aggregate_usage(db, user_id=uid, group_by=["user_id"])
    assert result3["totals"]["requests"] == 3
    assert result3["groups"][0]["user_id"] == uid


def test_aggregate_usage_time_bucket(app, client, h_admin1):
    _p, g = _goal(client, h_admin1, "时间桶聚合项目")
    gid = g["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        usage_ledger.record_usage(
            db, None, firm_id=goal.firm_id, user_id=goal.project.owner_id,
            scope_type="coordinator", scope_id=gid, kind="chat", model="gpt-4o",
            usage={"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
        )
        db.commit()
    result = usage_ledger.aggregate_usage(db, time_bucket="day")
    assert result["totals"]["requests"] == 1
    assert len(result["groups"]) == 1
    assert "time_bucket" in result["groups"][0]
    assert result["groups"][0]["total_tokens"] == 150


def test_aggregate_usage_empty(app):
    with app.state.session_factory() as db:
        result = usage_ledger.aggregate_usage(db, group_by=["model"])
    assert result["totals"]["requests"] == 0
    assert result["totals"]["total_tokens"] == 0
    assert result["groups"] == []


# ---------------------------------------------------------------- 工具归因
def test_tool_attribution_in_usage_ledger(app, client, h_admin1):
    """工具触发的模型请求，账本行 tool_name 归因到该工具；用户发起的请求 tool_name 为空。"""
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512)
    _p, g = _goal(client, h_admin1, "工具归因项目")
    gid = g["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        db.add(GoalChatMessage(
            firm_id=goal.firm_id, goal_id=gid, user_id=goal.project.owner_id,
            role="user", content="请查看实验进展",
        ))
        db.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if str((body.get("messages") or [{}])[0].get("content") or "") == COMPACT_SYSTEM:
            return httpx.Response(200, json=chat_body(template_summary("摘要")))
        if body.get("stream"):
            # 第1次请求（用户触发）：调用 get_experiments；第2次请求（工具结果触发）：正文答复
            has_tool_result = any(m.get("role") == "tool" for m in body["messages"])
            chunks = _sse_tools(("c1", "get_experiments", {})) if not has_tool_result else _sse_text("实验进展良好。")
            raw = "".join("data: " + json.dumps(c, ensure_ascii=False) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=raw.encode("utf-8"))
        return httpx.Response(200, json=chat_body(template_summary("摘要")))

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        events = _coord_events(app, gid, "请查看实验进展")
        assert events, "应产生事件"
        assert events[-1]["type"] == "done", f"最后事件非 done：{str(events[-1])[:200]}"
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None

    with app.state.session_factory() as db:
        rows = db.scalars(select(TokenUsageRecord).where(
            TokenUsageRecord.scope_type == "coordinator", TokenUsageRecord.scope_id == gid,
        ).order_by(TokenUsageRecord.id)).all()
    assert len(rows) >= 2, "应至少有两次模型请求的账本行"
    assert rows[0].tool_name is None, "用户触发的首次请求不应带 tool_name"
    assert any(r.tool_name == "get_experiments" for r in rows[1:]), (
        "工具结果触发的后续请求应归因到该工具：" + str([(r.model, r.tool_name) for r in rows])
    )
