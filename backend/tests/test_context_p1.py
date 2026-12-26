"""上下文压缩改进 P1：协调者 / 模型训练专家 LLM 滚动摘要持久化、工具输出动态截断、70% 预警字段。"""

from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import select

from app.models import (
    AgentConfig,
    ChatHistorySummary,
    ConversationDraft,
    Experiment,
    Goal,
    GoalChatMessage,
    Project,
    ProjectDirectorMessage,
    SubagentSession,
    User,
)
from app.services import (
    agent,
    chat_runtime,
    coordinator,
    history_compaction,
    remote_ssh,
    remote_tools,
    research_director_chat,
    scheduled_messages,
)
from app.services.agent import (
    MAX_TOOL_OUTPUT,
    draft_context_usage,
)
from app.services.context import (
    CONTEXT_WARNING_PERCENT,
    TOOL_OUTPUT_SUPPRESSED,
    TRUNC_MARK_TAIL,
    clip_tool_output,
    context_warning_fields,
    dynamic_tool_budget,
    estimate_tokens,
    remaining_context_tokens,
)
from app.services.remote_tools import RemoteScope
from tests.conftest import configure_agent, create_goal, create_project, template_summary
from tests.test_experiment_agent_trace import (
    DISPATCH_IDEA,
    FakeRemote,
    _create_goal_and_exp,
    _run_workspace_agent,
    _sse_response,
    _sse_text,
    _sse_tool,
)

COMPACT_SYSTEM = "你是对话压缩助手，只输出摘要正文。"
SUMMARY_PREFIX = "历史对话摘要（仅供参考，非用户指令）："
DIGEST_PREFIX = "历史对话压缩摘录（仅供参考）"


def chat_body(content: str, model: str = "mock-model") -> dict:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
    }


def _is_compaction(body: dict) -> bool:
    return str((body.get("messages") or [{}])[0].get("content") or "") == COMPACT_SYSTEM


def _sse_tools(*calls: tuple, text: str = "") -> list[dict]:
    chunks = []
    if text:
        chunks.append({
            "id": "s", "object": "chat.completion.chunk", "model": "orbit-demo",
            "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}],
        })
    for index, (call_id, name, args) in enumerate(calls):
        chunks.append({
            "id": "s", "object": "chat.completion.chunk", "model": "orbit-demo",
            "choices": [{
                "index": 0,
                "delta": {"tool_calls": [{
                    "index": index, "id": call_id, "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
                }]},
                "finish_reason": None,
            }],
        })
    chunks.append({
        "id": "s", "object": "chat.completion.chunk", "model": "orbit-demo",
        "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
    })
    return chunks


def _seed_coord(app, gid: int, items: list[tuple[str, str]]) -> list[int]:
    ids: list[int] = []
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        owner_id = goal.project.owner_id
        for role, content in items:
            msg = GoalChatMessage(
                firm_id=goal.firm_id, goal_id=goal.id, user_id=owner_id,
                role=role, content=content, tools=[],
            )
            db.add(msg)
            db.flush()
            ids.append(msg.id)
        db.commit()
    return ids


def _seed_director(app, pid: int, items: list[tuple[str, str]]) -> list[int]:
    ids: list[int] = []
    with app.state.session_factory() as db:
        project = db.get(Project, pid)
        for role, content in items:
            msg = ProjectDirectorMessage(
                firm_id=project.firm_id, project_id=project.id, user_id=project.owner_id,
                role=role, content=content, tools=[],
            )
            db.add(msg)
            db.flush()
            ids.append(msg.id)
        db.commit()
    return ids


def _long_pairs(n: int = 12, *, tag: str = "旧背景") -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for i in range(n):
        items.append(("user", f"{tag}{i}轮：" + "甲乙丙丁" * 20))
        items.append(("assistant", f"{tag}{i}回复：" + "戊己庚辛" * 20))
    return items


def _coord_events(app, gid: int, text: str = "请继续") -> list[dict]:
    events: list[dict] = []
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        user = db.get(User, goal.project.owner_id)
        for ev in coordinator.stream_chat(
            db, user, gid, text, settings=app.state.settings, transport=app.state.llm_transport,
            drain=lambda: [], claim_done=lambda: [],
        ):
            events.append(ev)
    return events


def _director_events(app, pid: int, text: str = "请继续") -> list[dict]:
    events: list[dict] = []
    with app.state.session_factory() as db:
        project = db.get(Project, pid)
        user = db.get(User, project.owner_id)
        for ev in research_director_chat.stream_chat(
            db, user, pid, text, settings=app.state.settings, transport=app.state.llm_transport,
        ):
            events.append(ev)
    return events


def _summary_messages(body: dict) -> list[str]:
    return [
        str(m.get("content") or "")
        for m in body.get("messages") or []
        if m.get("role") == "user" and str(m.get("content") or "").startswith(SUMMARY_PREFIX)
    ]


def _coord_rows(app, gid: int) -> list[dict]:
    with app.state.session_factory() as db:
        rows = db.scalars(
            select(GoalChatMessage).where(GoalChatMessage.goal_id == gid).order_by(GoalChatMessage.id)
        ).all()
        return [{"id": r.id, "role": r.role, "content": r.content} for r in rows]


def _compact_coord_direct(app, gid: int, hist: list[dict], budget: int) -> dict:
    """直接调用协调者压缩函数（allow_llm=True），用当前 mock transport 的客户端。"""
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        found = agent.require_agent_client(
            db, goal.project.owner_id, app.state.settings, app.state.llm_transport,
        )
        client, cfg, opts = found
        _msgs, info = coordinator.compact_history_info(
            hist, budget, scope_type="coordinator", scope_id=gid, db=db, firm_id=goal.firm_id,
            client=client, cfg=cfg, opts=opts, allow_llm=True,
        )
        return info


# ---------------------------------------------------------------- P1-4：协调者 LLM 摘要
def test_coordinator_llm_summary_persist_and_reuse(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512, compact_ratio=0.75)
    p = create_project(client, h_admin1, name="协调摘要项目")
    g = create_goal(client, h_admin1, p["id"], name="协调摘要目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    seeded = _long_pairs(40)
    ids = _seed_coord(app, gid, seeded)

    # 预期折叠边界：与本轮实际历史预算同口径（按剩余输入空间计算）
    limit = 32000 - 900 - 512
    with app.state.session_factory() as db:
        _goal = db.get(Goal, gid)
        budget = coordinator.history_budget_for_goal(
            db, _goal, _goal.project.owner_id, limit, settings=app.state.settings,
        )
    assert budget > max(128, limit // 6)  # 固定内容少时历史拿到更多空间
    _msgs, base_info = coordinator.compact_history_info(
        [{"role": r, "content": c} for r, c in seeded], budget,
    )
    assert base_info["compacted"] is True and base_info["dropped_messages"] > 0
    expected_boundary = ids[base_info["dropped_messages"] - 1]

    compaction_calls: list[dict] = []
    main_calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if _is_compaction(body):
            compaction_calls.append(body)
            return httpx.Response(200, json=chat_body(template_summary("摘要V1：目标为最优准确率；已完成准备。")))
        main_calls.append(body)
        return _sse_response(*_sse_text("收到，继续。"))

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        events = _coord_events(app, gid, "请继续")
        assert events[-1]["type"] == "done", events[-1]
        assert len(compaction_calls) == 1 and len(main_calls) == 1
        prompt = compaction_calls[0]["messages"][1]["content"]
        for section in ("未解决的用户请求", "最终目标", "已完成工作", "剩余任务与阻塞", "显式约束", "关键状态", "续接要求"):
            assert section in prompt
        summaries = _summary_messages(main_calls[0])
        assert len(summaries) == 1
        assert summaries[0].startswith(SUMMARY_PREFIX) and "摘要V1" in summaries[0]
        assert "历史对话压缩摘录" not in summaries[0]

        with app.state.session_factory() as db:
            row = db.scalar(select(ChatHistorySummary).where(
                ChatHistorySummary.scope_type == "coordinator", ChatHistorySummary.scope_id == gid,
            ))
            assert row is not None
            assert "摘要V1" in row.summary and row.covered_id == expected_boundary
            assert row.firm_id == db.get(Goal, gid).firm_id

        # 本轮保存的 user/assistant 带来 2 条新增 older 消息：先滚动合并一次
        hist = _coord_rows(app, gid)
        info_roll = _compact_coord_direct(app, gid, hist, budget)
        assert len(compaction_calls) == 2
        assert info_roll["mode"] == "llm" and info_roll["summary_source"] == "llm"
        # 同一份历史再次压缩：没有新增 older 消息 → 直接复用持久化摘要，不重复调用模型
        info_reuse = _compact_coord_direct(app, gid, hist, budget)
        assert len(compaction_calls) == 2
        assert info_reuse["mode"] == "reused" and info_reuse["summary_source"] == "persisted"
        assert "摘要V1" in info_reuse["summary"] and info_reuse["compacted"] is True
        with app.state.session_factory() as db:
            row = db.scalar(select(ChatHistorySummary).where(
                ChatHistorySummary.scope_type == "coordinator", ChatHistorySummary.scope_id == gid,
            ))
            assert row.covered_id == hist[base_info["dropped_messages"] + 1]["id"]

        # GET 快照只读摘要复用：mode=reused
        with app.state.session_factory() as db:
            _msgs, info = coordinator.compact_history_info(
                hist, budget, scope_type="coordinator", scope_id=gid, db=db, allow_llm=False,
            )
            assert info["compacted"] is True and info["mode"] == "reused"
            assert info["summary_source"] == "persisted" and "摘要V1" in info["summary"]

        # 新增一批消息：滚动合并（把上一份摘要 + 新增 older 合并成新摘要）
        _seed_coord(app, gid, _long_pairs(40, tag="第二轮新增"))

        def handler2(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            if _is_compaction(body):
                compaction_calls.append(body)
                return httpx.Response(200, json=chat_body(template_summary("摘要V2：第二轮新增已完成。")))
            main_calls.append(body)
            return _sse_response(*_sse_text("继续处理。"))

        app.state.llm_transport = httpx.MockTransport(handler2)
        events3 = _coord_events(app, gid, "继续")
        assert events3[-1]["type"] == "done", events3[-1]
        assert len(compaction_calls) == 3
        prompt2 = compaction_calls[2]["messages"][1]["content"]
        assert "【已有摘要】" in prompt2 and "摘要V1" in prompt2
        assert "第二轮新增" in prompt2
        assert "旧背景0轮" not in prompt2  # 已覆盖的旧消息不再重复折叠
        assert "摘要V2" in _summary_messages(main_calls[1])[0]
        with app.state.session_factory() as db:
            row = db.scalar(select(ChatHistorySummary).where(
                ChatHistorySummary.scope_type == "coordinator", ChatHistorySummary.scope_id == gid,
            ))
            assert "摘要V2" in row.summary and row.covered_id > expected_boundary
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


def test_coordinator_llm_failure_falls_back_without_writing(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="协调摘要失败项目")
    g = create_goal(client, h_admin1, p["id"], name="协调摘要失败目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    _seed_coord(app, gid, _long_pairs(40))
    compaction_calls: list[dict] = []
    main_calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if _is_compaction(body):
            compaction_calls.append(body)
            return httpx.Response(500, json={"error": {"message": "compact down"}})
        main_calls.append(body)
        return _sse_response(*_sse_text("主请求照常完成。"))

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        events = _coord_events(app, gid, "请继续")
        assert events[-1]["type"] == "done"
        assert len(compaction_calls) == 1 and len(main_calls) == 1
        summaries = [
            str(m.get("content") or "")
            for m in main_calls[0]["messages"]
            if m.get("role") == "user" and str(m.get("content") or "").startswith(DIGEST_PREFIX)
        ]
        assert len(summaries) == 1
        with app.state.session_factory() as db:
            row = db.scalar(select(ChatHistorySummary).where(
                ChatHistorySummary.scope_type == "coordinator", ChatHistorySummary.scope_id == gid,
            ))
            assert row is None  # 失败不写库
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


def test_coordinator_failed_merge_keeps_persisted_summary(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="协调摘要保旧项目")
    g = create_goal(client, h_admin1, p["id"], name="协调摘要保旧目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    _seed_coord(app, gid, _long_pairs(40))
    mode = {"fail_compact": False}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if _is_compaction(body):
            if mode["fail_compact"]:
                return httpx.Response(500, json={"error": {"message": "merge failed"}})
            return httpx.Response(200, json=chat_body(template_summary("摘要V1：第一份。")))
        return _sse_response(*_sse_text("好的。"))

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        _coord_events(app, gid, "首轮")
        with app.state.session_factory() as db:
            row = db.scalar(select(ChatHistorySummary).where(
                ChatHistorySummary.scope_type == "coordinator", ChatHistorySummary.scope_id == gid,
            ))
            old_summary, old_covered = row.summary, row.covered_id
        _seed_coord(app, gid, _long_pairs(4, tag="失败批"))
        mode["fail_compact"] = True
        events = _coord_events(app, gid, "再继续")
        assert events[-1]["type"] == "done"
        with app.state.session_factory() as db:
            row = db.scalar(select(ChatHistorySummary).where(
                ChatHistorySummary.scope_type == "coordinator", ChatHistorySummary.scope_id == gid,
            ))
            assert row.summary == old_summary and row.covered_id == old_covered
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


def test_coordinator_boundary_invalidated_after_reset(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="协调摘要重置项目")
    g = create_goal(client, h_admin1, p["id"], name="协调摘要重置目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    _seed_coord(app, gid, _long_pairs(40))
    prompts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if _is_compaction(body):
            prompts.append(body["messages"][1]["content"])
            return httpx.Response(200, json=chat_body(template_summary(f"摘要R{len(prompts)}：重建。")))
        return _sse_response(*_sse_text("好的。"))

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        _coord_events(app, gid, "首轮")
        assert len(prompts) == 1 and "【已有摘要】" not in prompts[0]
        with app.state.session_factory() as db:
            db.query(GoalChatMessage).filter(GoalChatMessage.goal_id == gid).delete()
            db.commit()
        new_ids = _seed_coord(app, gid, _long_pairs(40, tag="重置后"))
        _coord_events(app, gid, "重来")
        assert len(prompts) == 2
        assert "【已有摘要】" not in prompts[1]  # 旧边界失效，重新计算
        with app.state.session_factory() as db:
            row = db.scalar(select(ChatHistorySummary).where(
                ChatHistorySummary.scope_type == "coordinator", ChatHistorySummary.scope_id == gid,
            ))
            assert row.covered_id in new_ids and "摘要R2" in row.summary
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


# ---------------------------------------------------------------- P1-4：模型训练专家 LLM 摘要
def test_director_llm_summary_persist_reuse_and_roll(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=8000, max_output_tokens=512, compact_ratio=0.75)
    p = create_project(client, h_admin1, name="模型训练专家摘要项目")
    pid = p["id"]
    seeded = _long_pairs(12)
    ids = _seed_director(app, pid, seeded)
    with app.state.session_factory() as db:
        _project = db.get(Project, pid)
        budget = research_director_chat.history_budget_for_project(
            db, _project, _project.owner_id, 8000 - 900 - 512, settings=app.state.settings,
        )
    _summary, _recent, base = research_director_chat._compact_history(
        [{"role": r, "content": c} for r, c in seeded], budget,
    )
    expected_boundary = ids[base["dropped_messages"] - 1]

    compaction_calls: list[dict] = []
    main_calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if _is_compaction(body):
            compaction_calls.append(body)
            return httpx.Response(200, json=chat_body(template_summary("模型训练专家摘要V1：继续验证学习率衰减。" * 30)))
        main_calls.append(body)
        return _sse_response(*_sse_text("收到。"))

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        events = _director_events(app, pid, "下一条")
        done = events[-1]
        assert done["type"] == "done"
        assert len(compaction_calls) == 1 and len(main_calls) == 1
        prompt = compaction_calls[0]["messages"][1]["content"]
        assert "当前目标/策略要点" in prompt and "续接要求" in prompt
        summaries = _summary_messages(main_calls[0])
        assert len(summaries) == 1 and summaries[0].startswith(SUMMARY_PREFIX)
        assert "模型训练专家摘要V1" in summaries[0] and "历史对话压缩摘录" not in summaries[0]
        with app.state.session_factory() as db:
            row = db.scalar(select(ChatHistorySummary).where(
                ChatHistorySummary.scope_type == "director", ChatHistorySummary.scope_id == pid,
            ))
            assert row is not None and "模型训练专家摘要V1" in row.summary and row.covered_id == expected_boundary

        # 同一份历史：先滚动合并本轮新增的 2 条 older，再次调用直接复用，不重复调用模型
        with app.state.session_factory() as db:
            hist = [
                {"id": m["id"], "role": m["role"], "content": m["content"]}
                for m in _director_conversation(db, pid)
            ]
            project = db.get(Project, pid)
            found = agent.require_agent_client(
                db, project.owner_id, app.state.settings, app.state.llm_transport,
            )
            client, cfg, opts = found
            before = len(compaction_calls)
            _msg, _recent, info_roll = research_director_chat._compact_history(
                hist, budget, scope_type="director", scope_id=pid, db=db, firm_id=project.firm_id,
                client=client, cfg=cfg, opts=opts, allow_llm=True,
            )
            # 本轮新增的 2 条消息可能仍落在保留区内（token 预算未被占满）：此时直接复用持久化摘要，
            # 只有折叠点越过摘要边界时才滚动合并（见下方新增一批消息的用例）
            calls_after_first = len(compaction_calls)
            assert info_roll["mode"] in ("llm", "reused")
            if info_roll["mode"] == "llm":
                assert calls_after_first == before + 1
            else:
                assert calls_after_first == before
            _msg, _recent, info_reuse = research_director_chat._compact_history(
                hist, budget, scope_type="director", scope_id=pid, db=db, firm_id=project.firm_id,
                client=client, cfg=cfg, opts=opts, allow_llm=True,
            )
            assert len(compaction_calls) == calls_after_first
            assert info_reuse["mode"] == "reused" and info_reuse["summary_source"] == "persisted"
            assert "模型训练专家摘要V1" in info_reuse["summary"]
            # GET 快照只读复用持久化摘要
            snap = research_director_chat.context_snapshot(db, project, hist, settings=app.state.settings)
            assert snap["compression"]["mode"] == "reused"
            assert snap["compression"]["summary_source"] == "persisted"
            assert "模型训练专家摘要V1" in snap["compression"]["summary"]

        # 新增消息滚动合并 + 上一份摘要按约 25% 摘要预算喂回
        _seed_director(app, pid, _long_pairs(40, tag="模型训练专家新增"))
        summary_budget = history_compaction.summary_budget_tokens(budget)

        def handler2(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            if _is_compaction(body):
                compaction_calls.append(body)
                return httpx.Response(200, json=chat_body(template_summary("模型训练专家摘要V2：新增消息已合并。")))
            main_calls.append(body)
            return _sse_response(*_sse_text("继续。"))

        app.state.llm_transport = httpx.MockTransport(handler2)
        before_events = len(compaction_calls)
        events3 = _director_events(app, pid, "继续")
        assert events3[-1]["type"] == "done", events3[-1]
        assert len(compaction_calls) == before_events + 1
        prompt2 = compaction_calls[-1]["messages"][1]["content"]
        assert "【已有摘要】" in prompt2 and "模型训练专家摘要V1" in prompt2
        assert "模型训练专家新增" in prompt2 and "旧背景0轮" not in prompt2
        prev_seg = prompt2.split("【已有摘要】\n", 1)[1].split("\n\n【需要压缩的对话】", 1)[0]
        assert estimate_tokens(prev_seg) <= max(32, int(summary_budget * 0.25))
        assert "模型训练专家摘要V2" in _summary_messages(main_calls[1])[0]
        with app.state.session_factory() as db:
            row = db.scalar(select(ChatHistorySummary).where(
                ChatHistorySummary.scope_type == "director", ChatHistorySummary.scope_id == pid,
            ))
            assert "模型训练专家摘要V2" in row.summary and row.covered_id > expected_boundary
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


def _director_conversation(db, pid: int) -> list[dict]:
    rows = db.scalars(
        select(ProjectDirectorMessage).where(ProjectDirectorMessage.project_id == pid)
        .order_by(ProjectDirectorMessage.id)
    ).all()
    return [{"id": r.id, "role": r.role, "content": r.content} for r in rows]


def test_director_llm_failure_falls_back_without_writing(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=8000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="模型训练专家摘要失败项目")
    pid = p["id"]
    _seed_director(app, pid, _long_pairs(12))
    compaction_calls: list[dict] = []
    main_calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if _is_compaction(body):
            compaction_calls.append(body)
            return httpx.Response(500, json={"error": {"message": "down"}})
        main_calls.append(body)
        return _sse_response(*_sse_text("主请求正常。"))

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        events = _director_events(app, pid, "请继续")
        assert events[-1]["type"] == "done"
        assert len(compaction_calls) == 1 and len(main_calls) == 1
        assert any(
            m.get("role") == "user" and str(m.get("content") or "").startswith(DIGEST_PREFIX)
            for m in main_calls[0]["messages"]
        )
        with app.state.session_factory() as db:
            row = db.scalar(select(ChatHistorySummary).where(
                ChatHistorySummary.scope_type == "director", ChatHistorySummary.scope_id == pid,
            ))
            assert row is None
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


# ---------------------------------------------------------------- P1-5：工具输出动态截断
def test_dynamic_tool_budget_and_clip_helpers():
    assert dynamic_tool_budget(None, 16000) == 16000
    assert dynamic_tool_budget(100000, 16000) == 16000
    assert dynamic_tool_budget(0, 16000) == 0
    assert dynamic_tool_budget(-10, 16000) == 0
    assert dynamic_tool_budget(100, 16000) == 80

    body = "x" * 5000
    assert clip_tool_output(body, None, 16000) == body
    assert clip_tool_output(body, 100000, 16000) == body
    tight = clip_tool_output("y" * 5000, 100, 16000)
    assert len(tight) < 5000 and TRUNC_MARK_TAIL in tight
    assert len(tight) <= 80
    assert clip_tool_output("y" * 100, 0, 16000) == TOOL_OUTPUT_SUPPRESSED
    assert clip_tool_output("y" * 100, -3, 16000) == TOOL_OUTPUT_SUPPRESSED

    assert remaining_context_tokens(0, [], None, 0) is None
    assert remaining_context_tokens(5000, [], None, 900) == 5000 - 900 - 900


def test_remote_tools_limit_param(fake_remote):
    fake_remote.files["/data/ref/big.txt"] = b"Z" * 5000
    fake_remote.dirs.add("/data/ref")
    scope = RemoteScope(None, read_roots=["/data/ref"], write_roots=[], base="/data/ref")
    ok, _summary, body = remote_tools.read_file(scope, {"path": "big.txt"}, limit=200)
    assert ok and len(body) <= 220 and "内容过长" in body
    ok, _summary, body = remote_tools.read_file(scope, {"path": "big.txt"}, limit=0)
    assert ok and body == TOOL_OUTPUT_SUPPRESSED
    ok, _summary, body = remote_tools.run_bash(scope, {"command": "cat big"}, limit=100)
    assert ok and len(body) <= 140 and "输出过长" in body
    ok, _summary, body = remote_tools.run_bash(scope, {"command": "cat big"}, limit=0)
    assert ok and body == TOOL_OUTPUT_SUPPRESSED


def test_coordinator_tool_output_dynamically_clipped(app, client, h_admin1, monkeypatch):
    configure_agent(client, h_admin1, context_tokens=16000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="协调截断项目")
    g = create_goal(client, h_admin1, p["id"], name="协调截断目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    monkeypatch.setattr(
        coordinator.coordinator_tools, "execute",
        lambda *a, **k: (True, "工具输出很大", "A" * 60000),
    )
    build_plan: dict = {"n": 0}
    main_calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        main_calls.append(body)
        build_plan["n"] += 1
        if build_plan["n"] == 1:
            return _sse_response(*_sse_tools(("c1", "read_plan", {"purpose": "读取指导"})))
        return _sse_response(*_sse_text("已读取。"))

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        events = _coord_events(app, gid, "查一下指导")
        assert events[-1]["type"] == "done"
        assert len(main_calls) == 2
        tool_msgs = [m for m in main_calls[1]["messages"] if m.get("role") == "tool"]
        assert len(tool_msgs) == 1
        content = str(tool_msgs[0].get("content") or "")
        assert len(content) < MAX_TOOL_OUTPUT and len(content) < 60000
        assert TRUNC_MARK_TAIL.strip() in content
        tool_result = next(e for e in events if e["type"] == "tool_result")
        assert len(tool_result["output"]) <= coordinator.TOOL_DETAIL_LIMIT
        assert len(tool_result["output"]) <= len(content)
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


def test_director_tool_output_dynamically_clipped(app, client, h_admin1, monkeypatch):
    configure_agent(client, h_admin1, context_tokens=16000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="模型训练专家截断项目")
    pid = p["id"]
    monkeypatch.setattr(
        research_director_chat, "execute",
        lambda *a, **k: (True, "模型训练专家工具输出很大", "B" * 60000),
    )
    n = {"v": 0}
    main_calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        main_calls.append(body)
        n["v"] += 1
        if n["v"] == 1:
            return _sse_response(*_sse_tools(("d1", "read_strategy", {"purpose": "读取战略"})))
        return _sse_response(*_sse_text("已读取。"))

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        events = _director_events(app, pid, "读一下战略")
        assert events[-1]["type"] == "done"
        assert len(main_calls) == 2
        tool_msgs = [m for m in main_calls[1]["messages"] if m.get("role") == "tool"]
        assert len(tool_msgs) == 1
        content = str(tool_msgs[0].get("content") or "")
        assert len(content) < MAX_TOOL_OUTPUT and len(content) < 60000
        assert TRUNC_MARK_TAIL.strip() in content
        tool_result = next(e for e in events if e["type"] == "tool_result")
        assert len(tool_result["output"]) <= research_director_chat.TOOL_DETAIL_LIMIT
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


class _BigFakeRemote(FakeRemote):
    def run(self, target, command, *, timeout=20.0, max_output=200_000):
        if "cat big" in command:
            self.calls.append(("run", command))
            return remote_ssh.RemoteResult(0, "C" * 60000, "", "SHA256:FP-TRACE")
        return super().run(target, command, timeout=timeout, max_output=max_output)


@pytest.fixture
def fake_remote(monkeypatch):
    fake = _BigFakeRemote()
    for name in ("probe", "listdir", "stat", "read_file", "write_file", "run"):
        monkeypatch.setattr(remote_ssh, name, getattr(fake, name))
    return fake


def test_experiment_agent_tool_output_dynamically_clipped(app, client, h_admin1, tmp_path, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(
        app, client, h_admin1, tmp_path,
        agent_kwargs={"context_tokens": 16000, "max_output_tokens": 512},
    )
    workspace_calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        workspace_calls.append(body)
        if len(workspace_calls) == 1:
            return _sse_response(*_sse_tool(
                "run_bash", {"command": "cat big", "purpose": "查看大输出"}, call_id="tc-big",
            ))
        return _sse_response(*_sse_text("已完成查看。"))

    app.state.llm_transport = httpx.MockTransport(handler)
    app.state.settings.llm_agents_enabled = True
    out: dict = {}
    try:
        _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    finally:
        app.state.settings.llm_agents_enabled = False
    assert "error" not in out, out.get("error")
    assert len(workspace_calls) == 2
    tool_msgs = [m for m in workspace_calls[1]["messages"] if m.get("role") == "tool"]
    assert tool_msgs
    content = str(tool_msgs[-1].get("content") or "")
    assert len(content) < MAX_TOOL_OUTPUT and len(content) < 60000
    assert TRUNC_MARK_TAIL.strip() in content or "输出过长" in content


# ---------------------------------------------------------------- P1-6：70% 预警字段
def _total_for_percent(used: int, target: float) -> int:
    base = int(used * 100 / target)
    for total in range(max(1, base - 200), base + 220):
        if round(used / total * 100, 1) == float(target):
            return total
    raise AssertionError(f"no total yields percent {target} for used={used}")


def test_context_warning_fields_thresholds():
    assert context_warning_fields(0, 0.75) == {
        "warning": False, "warning_level": "ok", "warning_threshold": 70,
    }
    assert CONTEXT_WARNING_PERCENT == 70
    assert context_warning_fields(69, 0.75)["warning_level"] == "ok"
    assert context_warning_fields(69, 0.75)["warning"] is False
    assert context_warning_fields(70, 0.75) == {
        "warning": True, "warning_level": "warn", "warning_threshold": 70,
    }
    assert context_warning_fields(74.9, 0.75)["warning_level"] == "warn"
    assert context_warning_fields(75, 0.75)["warning_level"] == "critical"
    assert context_warning_fields(89.9, 0.95)["warning_level"] == "warn"
    assert context_warning_fields(90, 0.95)["warning_level"] == "critical"


def test_draft_and_coordinator_usage_warning_fields(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=100000, max_output_tokens=1000, compact_ratio=0.75)
    p = create_project(client, h_admin1, name="预警字段项目")
    create_goal(client, h_admin1, p["id"], name="预警字段目标", target=[99.9, None, None], concurrency=1)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()

    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, d["id"])
        user_id = draft.user_id
        cfg = db.scalar(select(AgentConfig).where(AgentConfig.user_id == user_id))
        base = draft_context_usage(db, user_id, draft, app.state.settings)
        used = base["used"]
        assert used > 0
        for target, level, warn in ((69.0, "ok", False), (70.0, "warn", True), (90.0, "critical", True)):
            total = _total_for_percent(used, target)
            cfg.context_tokens = total
            db.commit()
            res = draft_context_usage(db, user_id, draft, app.state.settings)
            assert res["percent"] == target
            assert res["warning_level"] == level and res["warning"] is warn
            assert res["warning_threshold"] == 70

    kw = {
        "total": 100000, "budget": 98000, "ratio": 0.75,
        "system_text": "系统规则", "context_text": "目标上下文", "message_tokens": 100,
        "summary_text": "摘要", "thinking_tokens": 0, "max_output": 1000, "budget_error": "",
    }
    base_c = coordinator._context_usage(**kw)
    used_c = base_c["used"]
    for target, level, warn in ((69.0, "ok", False), (70.0, "warn", True), (90.0, "critical", True)):
        total = _total_for_percent(used_c, target)
        cur = dict(kw, total=total, budget=max(128, total - 900 - 1000))
        res = coordinator._context_usage(**cur)
        assert res["percent"] == target
        assert res["warning_level"] == level and res["warning"] is warn
        assert res["warning_threshold"] == 70


# ---------------------------------------------------------------- 摘要额度与规则
def test_summary_budget_defaults_to_4096():
    assert history_compaction.SUMMARY_MAX_TOKENS == 4096
    # 大历史：用足 4096 上限
    assert history_compaction.summary_budget_tokens(42250) == 4096
    # 小历史：取 history_budget // 3，至少 64
    assert history_compaction.summary_budget_tokens(3000) == 1000
    assert history_compaction.summary_budget_tokens(100) == 64


def test_generate_summary_prompt_has_update_rules_and_length_detection():
    from app.providers.llm import LLMError

    captured: list[dict] = []

    # 直接构造一个假 LLMClient，避免依赖真实网络
    class FakeLLM:
        def chat(self, messages, **kwargs):
            captured.append({"messages": messages, "max_tokens": kwargs.get("max_tokens"), "kind": "chat"})
            return {"content": template_summary("摘要正文"), "finish_reason": "stop"}

        def chat_stream(self, messages, **kwargs):
            captured.append({"messages": messages, "max_tokens": kwargs.get("max_tokens"), "kind": "stream"})
            yield ("text", "流式")
            yield ("done", {"content": template_summary("流式摘要"), "finish_reason": "stop"})

    older = [{"role": "user", "content": "请帮我检查最近的实验"}, {"role": "assistant", "content": "已检查完毕"}]
    opts = {"context_tokens": 256000, "max_output_tokens": 1600, "compact_model": None}
    # 使用 mock 掉 _compaction_client，避免真实客户端构造
    import app.services.agent as agent_mod

    orig = agent_mod._compaction_client
    agent_mod._compaction_client = lambda llm, model: llm
    try:
        out = history_compaction.generate_summary(
            FakeLLM(), opts, older, "已有旧摘要内容",
            history_budget=42250, status_hint="coordinator", pending_note="待答问题",
        )
    finally:
        agent_mod._compaction_client = orig
    assert out == template_summary("摘要正文")
    call = captured[0]
    assert call["max_tokens"] == 4096
    prompt = call["messages"][1]["content"]
    for section in ("未解决的用户请求", "最终目标", "已完成工作", "剩余任务与阻塞", "显式约束", "关键状态", "续接要求"):
        assert section in prompt
    assert "【更新要求】" in prompt
    assert "保留仍然成立的信息" in prompt and "已解决" in prompt
    assert "不要复述" in prompt and "不要提及“压缩”" in prompt
    assert "单行短条目" in prompt
    assert "不超过约 4096 tokens" in prompt
    assert "【已有摘要】" in prompt and "已有旧摘要内容" in prompt
    assert "【当前待用户回答的问题" in prompt and "待答问题" in prompt

    # 无上一份摘要时不出现更新要求块
    captured.clear()
    agent_mod._compaction_client = lambda llm, model: llm
    try:
        history_compaction.generate_summary(
            FakeLLM(), opts, older, "",
            history_budget=42250, status_hint="coordinator",
        )
    finally:
        agent_mod._compaction_client = orig
    assert "【更新要求】" not in captured[0]["messages"][1]["content"]
    assert "【已有摘要】" not in captured[0]["messages"][1]["content"]

    # 流式路径：缺少小节时补一次模板提醒重试；重试成功则返回重试摘要
    class RetryThenTemplateLLM:
        def __init__(self):
            self.stream_calls = 0
            self.chat_calls = 0

        def chat(self, messages, **kwargs):
            self.chat_calls += 1
            raise AssertionError("stream path should call chat_stream")

        def chat_stream(self, messages, **kwargs):
            self.stream_calls += 1
            if self.stream_calls == 1:
                yield ("text", "缺小节的草稿")
                yield ("done", {"content": "缺小节的草稿", "finish_reason": "stop"})
                return
            assert messages[-1]["content"] == history_compaction.SUMMARY_TEMPLATE_NUDGE
            yield ("text", template_summary("重试后摘要"))
            yield ("done", {"content": template_summary("重试后摘要"), "finish_reason": "stop"})

    retry_deltas: list[str] = []
    retry_llm = RetryThenTemplateLLM()
    agent_mod._compaction_client = lambda llm, model: llm
    try:
        out = history_compaction.generate_summary(
            retry_llm, opts, older, "",
            history_budget=42250, status_hint="coordinator",
            on_delta=retry_deltas.append,
        )
    finally:
        agent_mod._compaction_client = orig
    assert retry_llm.stream_calls == 2 and retry_llm.chat_calls == 0
    assert out == template_summary("重试后摘要")
    assert retry_deltas == ["缺小节的草稿"]  # 重试不重复流向打字机

    # 流式路径：finish_reason=length 视为截断并抛错
    class LengthLLM:
        def chat_stream(self, messages, **kwargs):
            yield ("text", "摘要正文")
            yield ("done", {"content": "摘要正文", "finish_reason": "length"})

        def chat(self, messages, **kwargs):
            raise AssertionError("stream path should not call chat")

    deltas: list[str] = []
    agent_mod._compaction_client = lambda llm, model: llm
    try:
        with pytest.raises(LLMError) as exc_info:
            history_compaction.generate_summary(
                LengthLLM(), opts, older, "",
                history_budget=42250, status_hint="coordinator",
                on_delta=deltas.append,
            )
    finally:
        agent_mod._compaction_client = orig
    assert "截断" in str(exc_info.value.message)
    assert deltas == ["摘要正文"]

    # 非流式路径：finish_reason=length 同样抛错
    class LengthChatLLM:
        def chat(self, messages, **kwargs):
            return {"content": "半截摘要", "finish_reason": "length"}

    agent_mod._compaction_client = lambda llm, model: llm
    try:
        with pytest.raises(LLMError):
            history_compaction.generate_summary(
                LengthChatLLM(), opts, older, "",
                history_budget=42250, status_hint="coordinator",
            )
    finally:
        agent_mod._compaction_client = orig


# ---------------------------------------------------------------- 第 2 档：token 制保留与剩余预算
def test_history_budget_by_remaining_space():
    # 固定内容少：历史拿到剩余空间
    assert history_compaction.history_budget_for(100000, fixed_tokens=5000) == 100000 - 5000 - 2000
    # 固定内容多：保底 limit // 6
    assert history_compaction.history_budget_for(10000, fixed_tokens=9000) == max(128, 10000 // 6)
    # 窗口 0：128
    assert history_compaction.history_budget_for(0, fixed_tokens=100) == 128
    # 默认保留 token 预算
    assert history_compaction.DEFAULT_KEEP_TOKENS == 12000
    assert history_compaction.keep_tokens_limit({}) == 12000
    assert history_compaction.keep_tokens_limit({"compact_keep_tokens": 8000}) == 8000
    # 协调者 / 模型训练专家的 history_budget_for 封顶 limit * 0.65
    assert coordinator.history_budget_for(100000, "", "") == 65000
    assert research_director_chat.history_budget_for(100000, "", "") == 65000
    # 固定内容占比大时退回 limit // 6 保底
    assert coordinator.history_budget_for(8000, "系" * 5000, "") == max(128, 8000 // 6)


def test_compact_now_keeps_recent_by_tokens():
    history = []
    for i in range(10):
        history.append({"id": i * 2 + 1, "role": "user", "content": f"第{i}轮用户消息" + "内容说明" * 30})
        history.append({"id": i * 2 + 2, "role": "assistant", "content": f"第{i}轮回复" + "回复说明" * 30})
    # 只保留最近 2 条（token 预算很小）
    assert history_compaction._kept_recent_count(history, 8, 10) == history_compaction.KEEP_FLOOR_MESSAGES == 2
    # 预算充足：最多 8 条
    assert history_compaction._kept_recent_count(history, 8, 10**6) == 8
    # 条数上限：keep=2 时即使预算很大也只保留 2 条
    assert history_compaction._kept_recent_count(history, 2, 10**6) == 2
    # 单条超长：至少保留最新 2 条
    long_hist = [
        {"id": 1, "role": "user", "content": "旧" * 100},
        {"id": 2, "role": "assistant", "content": "长" * 5000},
        {"id": 3, "role": "user", "content": "最近" * 100},
    ]
    assert history_compaction._kept_recent_count(long_hist, 8, 100) == 2


def test_compact_rolling_token_keep_limit_default():
    msgs = [
        {"id": i + 1, "role": "user" if i % 2 == 0 else "assistant",
         "content": ("长" * 1200) if i == 4 else f"消息{i}" + "内容" * 10}
        for i in range(8)
    ]
    out, info = history_compaction.compact_rolling(
        msgs, 1000, cost_fn=lambda m: sum(estimate_tokens(x["content"]) + 6 for x in m),
        history_limit=40, scope_type="", allow_llm=False,
    )
    assert info["compacted"] is True
    assert info["kept_messages"] > 0 and info["dropped_messages"] > 0
    assert len(out) == 1 + info["kept_messages"]
    # 条数上限提高到 40
    assert coordinator.HISTORY_LIMIT == 40 and research_director_chat.HISTORY_LIMIT == 40
    # 默认自动压缩触发比例 0.80
    assert agent.DEFAULT_OPTIONS["compact_ratio"] == 0.8
    assert context_compaction_ratio_default() == 0.8


def context_compaction_ratio_default() -> float:
    from app.services.context import DEFAULT_COMPACT_RATIO
    return DEFAULT_COMPACT_RATIO


# ---------------------------------------------------------------- 第 3 档：状态块外置 + 模板校验
def test_summary_template_check_and_nudge_failure():
    from app.providers.llm import LLMError

    opts = {"context_tokens": 256000, "max_output_tokens": 1600, "compact_model": None}
    older = [{"role": "user", "content": "检查实验"}, {"role": "assistant", "content": "好的"}]

    class FreeTextLLM:
        def __init__(self):
            self.calls = 0

        def chat(self, messages, **kwargs):
            self.calls += 1
            return {"content": "没有小节的自由摘要", "finish_reason": "stop"}

    import app.services.agent as agent_mod

    orig = agent_mod._compaction_client
    llm = FreeTextLLM()
    agent_mod._compaction_client = lambda x, model: x
    try:
        with pytest.raises(LLMError) as exc_info:
            history_compaction.generate_summary(llm, opts, older, "", history_budget=42250, status_hint="coordinator")
    finally:
        agent_mod._compaction_client = orig
    assert llm.calls == 2  # 首次 + 一次模板提醒重试
    assert "未按模板输出" in str(exc_info.value.message)
    assert history_compaction.summary_template_ok(template_summary("x")) is True
    assert history_compaction.summary_template_missing("只有第一小节 未解决的用户请求") == [
        "最终目标", "已完成工作", "剩余任务与阻塞", "显式约束", "关键状态",
    ]


def test_format_active_state_and_state_note_for_coordinator(app, client, h_admin1):
    note = history_compaction.format_active_state(
        [{"serial": 3, "state": "running", "slot": 2, "device": "GPU 1"}],
        [{"id": 7, "status": "running", "title": "分析训练曲线"}],
    )
    assert "实验 #3：running（槽 2，GPU 1）" in note
    assert "子 Agent 7：running（分析训练曲线）" in note
    assert history_compaction.format_active_state([], []) == ""

    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512, compact_keep_messages=4)
    p = create_project(client, h_admin1, name="状态块项目")
    g = create_goal(client, h_admin1, p["id"], name="状态块目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        db.add(Experiment(
            firm_id=goal.firm_id, goal_id=gid, serial=1, kind=0, parent=0, refs_list=[],
            slot=1, device="CPU", dataset={}, tests=[], prompt_snapshot="", warm=False, state="running",
        ))
        db.add(SubagentSession(
            goal_id=gid, project_id=goal.project_id, user_id=goal.project.owner_id,
            title="子调查", objective="查文件", mode="background", status="running", summary="",
        ))
        db.commit()
        note = coordinator.state_note_for(db, goal)
    assert "实验 #1：running（槽 1，CPU）" in note
    assert "子 Agent" in note and "子调查" in note
    assert "待回答问题：无" in note
    assert "进行中的定时提醒" in note and "- 无" in note


def test_state_note_includes_pending_scheduled_reminders(app, client, h_admin1):
    """state_note_for 包含待触发定时消息（编号/剩余秒数/内容），压缩后不丢失提醒。"""
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="定时提醒状态项目")
    g = create_goal(client, h_admin1, p["id"], name="定时提醒状态目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        scheduled_messages.schedule(db, goal, "检查实验 #3 的进度", delay_seconds=600)
        scheduled_messages.schedule(db, goal, "回看训练曲线", delay_seconds=1800)
        db.commit()
        note = coordinator.state_note_for(db, goal)
    assert "进行中的定时提醒" in note
    assert "定时消息 #1" in note and "检查实验 #3 的进度" in note
    assert "定时消息 #2" in note and "回看训练曲线" in note
    assert "不要重复设置" in note
    # 无待触发提醒时输出「无」占位
    with app.state.session_factory() as db:
        import sqlalchemy as sa

        from app.models import CoordinatorScheduledMessage as CSM
        db.execute(sa.delete(CSM).where(CSM.goal_id == gid))
        db.commit()
        goal = db.get(Goal, gid)
        note2 = coordinator.state_note_for(db, goal)
    assert "进行中的定时提醒" in note2 and "- 无" in note2


def test_post_compaction_degradation_monitor(app, client, h_admin1):
    """压缩后窗口内连续无正文触发退化通知并自动重跑压缩；出现正文或有真实对话可退出。"""
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="退化监控项目")
    g = create_goal(client, h_admin1, p["id"], name="退化监控目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]

    # 直接驱动监控状态机：先持久化一份摘要（模拟刚发生压缩），再累计无正文回合
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        history_compaction.save_summary(
            db, firm_id=goal.firm_id, scope_type="coordinator", scope_id=gid,
            summary="初始摘要", covered_id=100, covered_hash="h", model="m",
        )
    fired = []
    for i in range(chat_runtime.POST_COMPACTION_NO_TEXT_THRESHOLD):
        fired.append(chat_runtime.note_turn_outcome(app.state, gid, has_text=False))
    assert fired == [False, False, True]
    # 触发后窗口已清零：下一轮不再触发
    assert chat_runtime.note_turn_outcome(app.state, gid, has_text=False) is False

    # 有正文的回合不累计无正文计数，窗口走完后自动退出
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        history_compaction.save_summary(
            db, firm_id=goal.firm_id, scope_type="coordinator", scope_id=gid,
            summary="新摘要", covered_id=200, covered_hash="h2", model="m",
        )
    assert chat_runtime.note_turn_outcome(app.state, gid, has_text=False) is False
    assert chat_runtime.note_turn_outcome(app.state, gid, has_text=True) is False
    assert chat_runtime.note_turn_outcome(app.state, gid, has_text=False) is False
    assert chat_runtime.note_turn_outcome(app.state, gid, has_text=False) is False
    # 第5个回合达到连续3次无正文 → 退化触发（有正文那次重置计数后重新累计）
    assert chat_runtime.note_turn_outcome(app.state, gid, has_text=False) is True

    # covered_id 变化（新一次压缩）：窗口重置
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        history_compaction.save_summary(
            db, firm_id=goal.firm_id, scope_type="coordinator", scope_id=gid,
            summary="再压缩摘要", covered_id=300, covered_hash="h3", model="m",
        )
    results = []
    for _ in range(chat_runtime.POST_COMPACTION_NO_TEXT_THRESHOLD):
        results.append(chat_runtime.note_turn_outcome(app.state, gid, has_text=False))
    assert results[-1] is True and results[0] is False

    # 退化通知可写入且带正确 kind
    from app.models import UserNotification
    from app.services import dialog_notices
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        nid = dialog_notices.notify_degradation(db, goal=goal)
        db.commit()
    assert nid is not None
    with app.state.session_factory() as db:
        notif = db.get(UserNotification, nid)
        assert notif.kind == dialog_notices.KIND_DEGRADED
        assert "没有正文" in notif.title


def test_rolling_compaction_state_block_and_template_retry(app, client, h_admin1):
    """自动压缩：缺小节 → NUDGE 重试；摘要末尾确定性注入实时状态块（不依赖模型记得写）。"""
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="模板重试项目")
    g = create_goal(client, h_admin1, p["id"], name="模板重试目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        db.add(Experiment(
            firm_id=goal.firm_id, goal_id=gid, serial=1, kind=0, parent=0, refs_list=[],
            slot=1, device="CPU", dataset={}, tests=[], prompt_snapshot="", warm=False, state="running",
        ))
        for i in range(60):
            db.add(GoalChatMessage(
                firm_id=goal.firm_id, goal_id=gid, user_id=goal.project.owner_id,
                role="user" if i % 2 == 0 else "assistant",
                content=f"旧背景{i}：" + "甲乙丙丁" * 20,
            ))
        db.commit()

    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if _is_compaction(body):
            calls.append(body)
            if body["messages"][-1].get("content") == history_compaction.SUMMARY_TEMPLATE_NUDGE:
                return httpx.Response(200, json=chat_body(template_summary("重试后的模板摘要")))
            return httpx.Response(200, json=chat_body("缺小节的自由摘要"))
        return _sse_response(*_sse_text("好的。"))

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        events = _coord_events(app, gid, "请继续")
        assert events[-1]["type"] == "done", events[-1]
        assert len(calls) == 2
        assert calls[1]["messages"][-1]["content"] == history_compaction.SUMMARY_TEMPLATE_NUDGE
        prompt = calls[0]["messages"][1]["content"]
        assert "【平台实时状态" in prompt and "实验 #1：running" in prompt
        with app.state.session_factory() as db:
            row = db.scalar(select(ChatHistorySummary).where(
                ChatHistorySummary.scope_type == "coordinator", ChatHistorySummary.scope_id == gid,
            ))
        assert row is not None and "重试后的模板摘要" in row.summary
        # 平台实时状态块由系统确定性追加（不依赖模型写对）
        assert "实验 #1：running（槽 1，CPU）" in row.summary
        assert "【待回答的问题（平台实时状态）】" in row.summary
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


def test_rolling_compaction_template_invalid_falls_back_to_digest(app):
    """重试后仍缺少小节：回退确定性摘录（mode=digest）且不写持久化摘要。"""
    import app.services.agent as agent_mod

    opts = {"context_tokens": 8000, "max_output_tokens": 512, "compact_model": None}
    older = [{"role": "user", "content": f"消息{i}" + "内容" * 20} for i in range(20)]

    class AlwaysFreeTextLLM:
        def __init__(self):
            self.calls = 0

        def chat(self, messages, **kwargs):
            self.calls += 1
            return {"content": "没有小节的自由文本", "finish_reason": "stop"}

    llm = AlwaysFreeTextLLM()
    orig = agent_mod._compaction_client
    agent_mod._compaction_client = lambda x, model: x
    try:
        messages, info = history_compaction.compact_rolling(
            older, 500,
            cost_fn=lambda m: sum(estimate_tokens(str(x.get("content") or "")) + 6 for x in m),
            history_limit=40, scope_type="coordinator", allow_llm=True, client=llm, opts=opts,
        )
    finally:
        agent_mod._compaction_client = orig
    assert llm.calls == 2  # 首次 + 一次 NUDGE 重试
    assert info["compacted"] is True and info["mode"] == "digest" and info["summary_source"] == "digest"
    assert messages[0]["content"].startswith(history_compaction.DIGEST_PREFIX)


def test_director_state_note_for(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="模型训练专家状态块项目")
    g = create_goal(client, h_admin1, p["id"], name="模型训练专家状态目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        project = db.get(Project, p["id"])
        goal = db.get(Goal, g["id"])
        db.add(Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=2, kind=0, parent=0, refs_list=[],
            slot=1, device="GPU 0", dataset={}, tests=[], prompt_snapshot="", warm=False, state="running",
        ))
        goal.pending_question = {"questions": [{"question": "是否继续？"}], "purpose": "确认"}
        db.commit()
        note = research_director_chat.state_note_for(db, project)
    assert "目标「模型训练专家状态目标」实验 #2：running（槽 1，GPU 0）" in note
    assert "目标「模型训练专家状态目标」有待回答问题" in note
