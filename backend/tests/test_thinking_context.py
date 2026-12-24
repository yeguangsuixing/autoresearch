"""思考 token 单列展示与压缩输出预留测试。

确认：思考（reasoning）不进入上下文占用的 used / parts / percent，只作为独立字段
thinking_tokens 返回，并抬高压缩的输出预留 output_reserve = max(max_out, thinking)。
"""

from __future__ import annotations

import json

import httpx

from app.models import (
    ConversationDraft,
    Experiment,
    Goal,
    GoalChatMessage,
    Project,
    ProjectDirectorMessage,
)
from app.services import coordinator, research_director_chat
from app.services.agent import context_budget, experiment_workspace_agent
from app.services.context import estimate_tokens, output_reserve, thinking_tokens_of
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import _sse_response, _sse_text
from tests.test_experiment_agent_trace import DISPATCH_IDEA


def _reasoning_chunk(field: str, value) -> dict:
    return {
        "id": "s", "object": "chat.completion.chunk", "model": "orbit-demo",
        "choices": [{"index": 0, "delta": {field: value}, "finish_reason": None}],
    }


def _parts(ctx: dict) -> dict:
    return {p["key"]: p for p in ctx["parts"]}


# ---------------------------------------------------------------- 1) 估算工具
def test_thinking_tokens_of_picks_latest_assistant_reasoning():
    history = [
        {"role": "assistant", "content": "a", "reasoning": "早期思考"},
        {"role": "user", "content": "u"},
        {"role": "assistant", "content": "b"},
        {"role": "assistant", "content": "c", "reasoning": "最近一次思考"},
        {"role": "user", "content": "tail"},
    ]
    assert thinking_tokens_of(history) == estimate_tokens("最近一次思考")
    assert thinking_tokens_of([]) == 0
    assert thinking_tokens_of([{"role": "user", "content": "u"}]) == 0
    assert thinking_tokens_of([{"role": "assistant", "content": "无思考", "reasoning": ""}]) == 0
    # 输出预留取回答与思考的较大值；思考为 0 时保持原值
    assert output_reserve(1600) == 1600
    assert output_reserve(1600, 0) == 1600
    assert output_reserve(1600, 400) == 1600
    assert output_reserve(1600, 2400) == 2400


# ---------------------------------------------------------------- 2) 草稿
def _set_draft_messages(app, draft_id: int, messages: list[dict]) -> None:
    with app.state.session_factory() as db:
        row = db.get(ConversationDraft, draft_id)
        row.messages = messages
        db.commit()


def test_draft_context_usage_thinking_outside_used(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=1600)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    plain = [
        {"role": "assistant", "content": "已记录项目名称。"},
        {"role": "user", "content": "名称：思考预留项目"},
    ]
    _set_draft_messages(app, d["id"], plain)
    base = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()["context"]
    assert base["thinking_tokens"] == 0
    assert base["budget"] == 32000 - 900 - 1600

    reasoning = "先确认项目名称，再记录指标与研究方向。" * 4
    _set_draft_messages(app, d["id"], [
        {"role": "assistant", "content": "已记录项目名称。", "reasoning": reasoning},
        {"role": "user", "content": "名称：思考预留项目"},
    ])
    ctx = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()["context"]
    assert ctx["thinking_tokens"] == estimate_tokens(reasoning)
    # 思考不进入占用：used / parts / percent 与无思考时完全一致
    assert ctx["used"] == base["used"]
    assert ctx["parts"] == base["parts"]
    assert ctx["percent"] == base["percent"]
    assert ctx["free"] == base["free"]
    # 思考小于输出上限时预留不变
    assert ctx["budget"] == base["budget"] == 32000 - 900 - 1600
    assert ctx["compact_trigger"] == base["compact_trigger"]


def test_draft_long_thinking_shrinks_budget_and_triggers_earlier(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=1600)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    history = [
        {"role": "assistant", "content": "已记录项目名称。"},
        {"role": "user", "content": "名称：思考预留项目"},
    ]
    _set_draft_messages(app, d["id"], history)
    base = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()["context"]

    long_reasoning = "思" * 2600
    thinking = estimate_tokens(long_reasoning)
    assert thinking > 1600
    _set_draft_messages(app, d["id"], [
        {"role": "assistant", "content": "已记录项目名称。", "reasoning": long_reasoning},
        {"role": "user", "content": "名称：思考预留项目"},
    ])
    ctx = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()["context"]
    assert ctx["thinking_tokens"] == thinking
    assert ctx["used"] == base["used"]
    # 输出预留取较大值 → 输入预算与触发阈值同步变小
    assert ctx["budget"] == 32000 - 900 - thinking
    assert ctx["budget"] < base["budget"]
    assert ctx["compact_trigger"] == int(ctx["budget"] * 0.75)
    assert ctx["compact_trigger"] < base["compact_trigger"]
    # 占用 used 不变，只有预算 / 触发点随思考前移
# ---------------------------------------------------------------- 3) 协调者
def test_coordinator_context_usage_thinking_field():
    kwargs = dict(
        total=32000, budget=30000, ratio=0.75, system_text="系统提示", context_text="目标上下文",
        message_tokens=1200, summary_text="压缩摘要",
    )
    base = coordinator._context_usage(**kwargs)
    with_thinking = coordinator._context_usage(**kwargs, thinking_tokens=900)
    assert base["thinking_tokens"] == 0
    assert with_thinking["thinking_tokens"] == 900
    assert base["used"] == sum(p["tokens"] for p in base["parts"])
    assert with_thinking["used"] == base["used"]
    assert with_thinking["parts"] == base["parts"]
    assert with_thinking["percent"] == base["percent"]
    assert with_thinking["free"] == base["free"]


def test_coordinator_messages_report_latest_thinking(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=1600)
    p = create_project(client, h_admin1, name="思考单列协调项目")
    g = create_goal(client, h_admin1, p["id"], name="思考单列目标", target=[99.9, None, None], concurrency=1)
    reasoning = "判断当前进展：实验在运行中，暂无新结果。" * 5
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        db.add(GoalChatMessage(
            firm_id=goal.firm_id, goal_id=goal.id, user_id=goal.project.owner_id,
            role="user", content="现在进展如何？",
        ))
        db.add(GoalChatMessage(
            firm_id=goal.firm_id, goal_id=goal.id, user_id=goal.project.owner_id,
            role="assistant", content="目前实验在运行中。", reasoning=reasoning, tools=[],
        ))
        db.commit()
    app.state.settings.llm_agents_enabled = True
    try:
        ctx = client.get(f"/api/v1/goals/{g['id']}/coordinator/messages", headers=h_admin1).json()["context"]
    finally:
        app.state.settings.llm_agents_enabled = False
    assert ctx["configured"] is True and ctx["total"] == 32000
    assert ctx["thinking_tokens"] == estimate_tokens(reasoning)
    assert ctx["used"] == sum(x["tokens"] for x in ctx["parts"])
    assert _parts(ctx)["messages"]["tokens"] > 0
    # 思考小于输出上限：预算与触发阈值保持原口径
    assert ctx["budget"] == 32000 - 900 - 1600
    assert ctx["compact_trigger"] == int(ctx["budget"] * 0.75)


# ---------------------------------------------------------------- 4) 模型训练专家
def test_director_messages_and_snapshot_report_thinking(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=1600)
    p = create_project(client, h_admin1, name="思考单列专家项目")
    reasoning = "对比两个目标的结果后再给出建议，并说明依据。" * 5
    with app.state.session_factory() as db:
        project = db.get(Project, p["id"])
        db.add(ProjectDirectorMessage(
            firm_id=project.firm_id, project_id=project.id, user_id=project.owner_id,
            role="user", content="现在该做什么？",
        ))
        db.add(ProjectDirectorMessage(
            firm_id=project.firm_id, project_id=project.id, user_id=project.owner_id,
            role="assistant", content="建议先复验目标 A。", reasoning=reasoning, tools=[],
        ))
        db.commit()
    ctx = client.get(f"/api/v1/projects/{p['id']}/director/messages", headers=h_admin1).json()["context"]
    assert ctx["thinking_tokens"] == estimate_tokens(reasoning)
    assert ctx["used"] == sum(x["tokens"] for x in ctx["parts"])
    assert ctx["budget"] == 32000 - 900 - 1600

    history = [
        {"role": "user", "content": "现在该做什么？"},
        {"role": "assistant", "content": "建议先复验目标 A。", "reasoning": reasoning},
    ]
    with app.state.session_factory() as db:
        project = db.get(Project, p["id"])
        on = research_director_chat.context_snapshot(db, project, history, settings=app.state.settings)
        off = research_director_chat.context_snapshot(
            db, project, history, settings=app.state.settings, thinking_tokens=0,
        )
    assert on["context"]["thinking_tokens"] == estimate_tokens(reasoning)
    assert off["context"]["thinking_tokens"] == 0
    assert on["context"]["used"] == off["context"]["used"]
    assert on["context"]["parts"] == off["context"]["parts"]


# ---------------------------------------------------------------- 5) 实验 Agent
def _run_workspace_agent(app, goal_id: int, exp_id: int, reasoning: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        prompt = "\n".join(str(m.get("content") or "") for m in body.get("messages", []))
        assert body.get("tools") and "你在实验工作目录中工作" in prompt
        chunks = [_reasoning_chunk("reasoning_content", reasoning)] if reasoning else []
        return _sse_response(*chunks, *_sse_text("已完成改动。"))

    app.state.llm_transport = httpx.MockTransport(handler)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = db.get(Experiment, exp_id)
        result, _run = experiment_workspace_agent(
            db, goal, exp, idea=DISPATCH_IDEA, settings=app.state.settings,
            transport=app.state.llm_transport,
        )
        db.commit()
        assert result and result["summary"] == "已完成改动。"


def test_experiment_agent_trace_thinking_tokens_outside_used(client, h_admin1, app, tmp_path):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=1600)
    p = create_project(client, h_admin1, name="思考单列实验项目")
    g = create_goal(client, h_admin1, p["id"], name="思考单列实验目标", target=[99.9, None, None], concurrency=1)
    exp_ids = []
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        for serial in (1, 2):
            ws = tmp_path / f"ws-{serial}"
            ws.mkdir(parents=True, exist_ok=True)
            exp = Experiment(
                firm_id=goal.firm_id, goal_id=goal.id, serial=serial, kind=0, slot=1, device="CPU",
                dataset={}, tests=[], prompt_snapshot="任务书：思考预留测试", state="running",
                workspace=str(ws),
            )
            db.add(exp)
            db.commit()
            exp_ids.append(exp.id)

    reasoning = "思" * 2200
    app.state.settings.llm_agents_enabled = True
    try:
        _run_workspace_agent(app, g["id"], exp_ids[0], reasoning)
        _run_workspace_agent(app, g["id"], exp_ids[1], "")
    finally:
        app.state.llm_agents_enabled = False
        app.state.llm_transport = None

    plain_ctx = client.get(f"/api/v1/experiments/{exp_ids[1]}/agent-trace", headers=h_admin1).json()["context"]
    with_ctx = client.get(f"/api/v1/experiments/{exp_ids[0]}/agent-trace", headers=h_admin1).json()["context"]
    assert plain_ctx["thinking_tokens"] == 0
    assert with_ctx["thinking_tokens"] == estimate_tokens(reasoning)
    # 思考只做展示：used / percent 与无思考时一致
    assert with_ctx["used"] == plain_ctx["used"]
    assert with_ctx["percent"] == plain_ctx["percent"]
    # 输出预留变大 → 压缩触发阈值降低
    assert plain_ctx["compact_trigger"] == int(context_budget(32000, 900 + 1600) * 0.75)
    assert with_ctx["compact_trigger"] == int(context_budget(32000, 900 + estimate_tokens(reasoning)) * 0.75)
    assert with_ctx["compact_trigger"] < plain_ctx["compact_trigger"]