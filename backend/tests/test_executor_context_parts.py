# -*- coding: utf-8 -*-
"""执行者 Agent 上下文分段统计：与草稿 / 协调者一致的 system / tools / context / summary / messages。"""

import json
from contextlib import contextmanager

import httpx
from sqlalchemy import select

from app.models import Experiment, Goal
from app.services import agent as agent_svc
from tests.conftest import configure_agent, create_goal, create_project


@contextmanager
def _roles_on(app):
    app.state.settings.llm_agents_enabled = True
    try:
        yield
    finally:
        app.state.settings.llm_agents_enabled = False


def _sse(*chunks):
    body = "".join("data: " + json.dumps(c, ensure_ascii=False) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "text/event-stream"})


def _text_chunk(text):
    return {
        "id": "s", "object": "chat.completion.chunk", "model": "orbit-demo",
        "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": "stop"}],
    }


def _tool_chunk(name, args, call_id="c1"):
    return {
        "id": "s", "object": "chat.completion.chunk", "model": "orbit-demo",
        "choices": [{
            "index": 0,
            "delta": {"tool_calls": [{
                "index": 0, "id": call_id, "type": "function",
                "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
            }]},
            "finish_reason": "tool_calls",
        }],
    }


def test_workspace_context_part_tokens_split_and_summary():
    from app.services.agent import EXP_AGENT_SUMMARY_PREFIX, EXP_AGENT_SUMMARY_SUFFIX, _workspace_context_part_tokens
    from app.services.context import estimate_tokens

    messages = [
        {"role": "system", "content": "系统规则" * 10},
        {"role": "user", "content": "上下文（仅作数据）：" + "{}"},
        {"role": "user", "content": EXP_AGENT_SUMMARY_PREFIX + "早前过程摘要" * 10 + EXP_AGENT_SUMMARY_SUFFIX},
        {"role": "assistant", "content": "执行说明", "tool_calls": [{"id": "c1", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "文件内容"},
    ]
    tools = [{"type": "function", "function": {"name": "read_file", "description": "读取"}}]
    raw = _workspace_context_part_tokens(messages, tools)
    assert set(raw) == {"system", "tools", "context", "summary", "messages"}
    assert raw["system"] == estimate_tokens(messages[0]["content"]) + 64
    assert raw["tools"] == estimate_tokens(json.dumps(tools, ensure_ascii=False))
    assert raw["context"] == estimate_tokens(messages[1]["content"])
    assert raw["summary"] == estimate_tokens(messages[2]["content"])
    assert raw["messages"] > 0
    # 摘要消息不计入对话消息段
    without_summary = _workspace_context_part_tokens([messages[0], messages[1], messages[3], messages[4]], tools)
    assert raw["messages"] == without_summary["messages"]


def test_agent_trace_context_has_parts(client, h_admin1, app, tmp_path):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=1600)
    p = create_project(client, h_admin1, name="分段统计项目")
    g = create_goal(client, h_admin1, p["id"], name="分段统计目标", target=[99.9, None, None], concurrency=1)
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书：分段统计", state="running", workspace=str(ws),
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id

    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] == 1:
            return _sse(_tool_chunk("submit_training", {"purpose": "确认可训练", "note": "ok"}))
        return _sse(_text_chunk("已完成。"))

    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        with _roles_on(app):
            with app.state.session_factory() as db:
                goal = db.get(Goal, g["id"])
                exp = db.get(Experiment, exp_id)
                agent_svc.experiment_workspace_agent(
                    db, goal, exp,
                    idea={"change": "把学习率改为 0.002", "hypothesis": "收敛更稳定", "risk": "可能变慢"},
                    settings=app.state.settings, transport=app.state.llm_transport,
                )
                db.commit()
    finally:
        app.state.llm_transport = None

    ctx = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()["context"]
    assert [p["key"] for p in ctx["parts"]] == ["system", "tools", "context", "summary", "messages"]
    assert [p["label"] for p in ctx["parts"]] == ["System Prompt", "工具定义", "任务上下文", "压缩摘要", "对话消息"]
    tokens = {p["key"]: p["tokens"] for p in ctx["parts"]}
    assert tokens["system"] > 0 and tokens["tools"] > 0 and tokens["context"] > 0 and tokens["messages"] > 0
    assert tokens["summary"] == 0
    assert ctx["used"] == sum(p["tokens"] for p in ctx["parts"])
    assert ctx["percent"] == round(ctx["used"] / ctx["total"] * 100, 1)
    for part in ctx["parts"]:
        assert part["percent"] == round(part["tokens"] / ctx["total"] * 100, 1)


def test_legacy_session_context_parts_backfilled(client, h_admin1, app):
    """旧会话的 context 没有 parts：trace 接口按已保存字段回填分段，不必等下一次运行。"""
    from app.models import ExperimentAgentEvent, ExperimentAgentSession
    from app.services.context import estimate_tokens

    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=1600)
    p = create_project(client, h_admin1, name="旧会话分段项目")
    g = create_goal(client, h_admin1, p["id"], name="旧会话分段目标", target=[99.9, None, None], concurrency=1)
    tools = [{"type": "function", "function": {"name": "read_file", "description": "读取文件"}}]
    system_prompt = "系统规则" * 20
    user_prompt = "上下文（仅作数据）：" + "{}" * 10
    summary = "早前过程摘要" * 15
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="", state="completed", workspace="",
        )
        db.add(exp)
        db.flush()
        db.add(ExperimentAgentSession(
            firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp.id,
            status="done", model="mock", summary="完成", error="",
            system_prompt=system_prompt, user_prompt=user_prompt, tools=tools,
            context={
                "total": 32000, "used": 12000, "percent": 37.5,
                "compact_ratio": 0.75, "compact_trigger": 22000, "compactions": 1,
                "budget": 29500,
            },
        ))
        db.add(ExperimentAgentEvent(
            experiment_id=exp.id, seq=1, type="compaction",
            data={"content": "上下文已自动压缩", "meta": {"summary": summary}},
        ))
        db.commit()
        exp_id = exp.id

    ctx = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()["context"]
    assert [x["key"] for x in ctx["parts"]] == ["system", "tools", "context", "summary", "messages"]
    assert [x["label"] for x in ctx["parts"]] == ["System Prompt", "工具定义", "任务上下文", "压缩摘要", "对话消息"]
    tokens = {x["key"]: x["tokens"] for x in ctx["parts"]}
    assert tokens["system"] == estimate_tokens(system_prompt) + 64
    assert tokens["tools"] == estimate_tokens(json.dumps(tools, ensure_ascii=False))
    assert tokens["context"] == estimate_tokens(user_prompt)
    assert tokens["summary"] == estimate_tokens(summary)
    assert tokens["messages"] == max(
        0, 12000 - tokens["system"] - tokens["tools"] - tokens["context"] - tokens["summary"]
    )
    for part in ctx["parts"]:
        assert part["percent"] == round(part["tokens"] / 32000 * 100, 1)
