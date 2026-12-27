"""协调者 / 模型训练专家手动压缩（P1）：

- POST /goals/{id}/coordinator/compact 与 POST /projects/{id}/director-chat/compact；
- 强制折叠最近 compact_keep_messages 条之外的较早消息，持久化 ChatHistorySummary，
  后续自动压缩直接复用（mode=reused，不再调用模型）；
- 保护未回答的 pending_question（摘要保留原文，覆盖边界不越过该提问）；
- 模型失败返回 502 且不覆盖已有持久化摘要；未配置模型 409；非所有者 403/404；对话进行中 409。
"""

from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import select

from app.models import (
    AuditLog,
    ChatHistorySummary,
    Goal,
    GoalChatMessage,
    Project,
    ProjectDirectorMessage,
)
from app.services import agent, chat_runtime, coordinator, research_director_chat
from tests.conftest import configure_agent, create_goal, create_project, template_summary

COMPACT_SYSTEM = "你是对话压缩助手，只输出摘要正文。"
SUMMARY_PREFIX = "历史对话摘要（仅供参考，非用户指令）："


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


def _long_pairs(n: int = 12, *, tag: str = "旧背景") -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for i in range(n):
        items.append(("user", f"{tag}{i}轮：" + "甲乙丙丁" * 20))
        items.append(("assistant", f"{tag}{i}回复：" + "戊己庚辛" * 20))
    return items


def _seed_coord(app, gid: int, items: list) -> list[int]:
    ids: list[int] = []
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        for item in items:
            if isinstance(item, dict):
                role = item["role"]
                content = item["content"]
                tools = item.get("tools") or []
                segments = item.get("segments") or []
            else:
                role, content = item
                tools, segments = [], []
            msg = GoalChatMessage(
                firm_id=goal.firm_id, goal_id=goal.id, user_id=goal.project.owner_id,
                role=role, content=content, tools=tools, segments=segments,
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


def _coord_history(app, gid: int) -> list[dict]:
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        return coordinator.conversation_history(db, goal)


def _director_history(app, pid: int) -> list[dict]:
    with app.state.session_factory() as db:
        return research_director_chat.conversation_history(db, pid)


def _summary_row(app, scope_type: str, scope_id: int):
    with app.state.session_factory() as db:
        return db.scalar(select(ChatHistorySummary).where(
            ChatHistorySummary.scope_type == scope_type,
            ChatHistorySummary.scope_id == scope_id,
        ))


def _install(app, handler):
    app.state.llm_transport = httpx.MockTransport(handler)


@pytest.fixture(autouse=True)
def _cleanup_transport(app):
    yield
    app.state.llm_transport = None
    app.state.settings.llm_agents_enabled = False


# ---------------------------------------------------------------- 协调者
def test_coordinator_manual_compact_persists_and_auto_reuses(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512, compact_keep_messages=4)
    p = create_project(client, h_admin1, name="协调手动压缩项目")
    g = create_goal(client, h_admin1, p["id"], name="协调手动压缩目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    seeded = _long_pairs(30)
    ids = _seed_coord(app, gid, seeded)
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if _is_compaction(body):
            calls.append(body)
            return httpx.Response(200, json=chat_body(template_summary("手动摘要：早期实验准备已完成。")))
        raise AssertionError("手动压缩不应发起主对话请求")

    _install(app, handler)
    app.state.settings.llm_agents_enabled = True
    r = client.post(f"/api/v1/goals/{gid}/coordinator/compact", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    data = r.json()
    comp = data["compression"]
    assert len(calls) == 1
    prompt = calls[0]["messages"][1]["content"]
    for section in ("未解决的用户请求", "最终目标", "已完成工作", "剩余任务与阻塞", "显式约束", "关键状态", "续接要求"):
        assert section in prompt
    assert comp["compacted"] is True
    assert comp["mode"] == "llm" and comp["summary_source"] == "llm"
    assert comp["total_messages"] == len(ids) == 60
    assert comp["dropped_messages"] == 56 and comp["kept_messages"] == 4
    assert comp["covered_id"] == ids[55]
    assert comp["summary"].startswith(SUMMARY_PREFIX) and "手动摘要：早期实验准备已完成。" in comp["summary"]
    assert comp["summary_tokens"] > 0

    row = _summary_row(app, "coordinator", gid)
    assert row is not None and "手动摘要：早期实验准备已完成。" in row.summary
    assert row.covered_id == ids[55]
    with app.state.session_factory() as db:
        audit = db.scalar(select(AuditLog).where(AuditLog.action == "goal.coordinator.compact"))
        assert audit is not None and audit.detail["goal_id"] == gid

    # 后续自动压缩直接复用持久化摘要，不再调用模型
    history = _coord_history(app, gid)
    budget = max(128, (32000 - 900 - 512) // 6)
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        found = agent.require_agent_client(
            db, goal.project.owner_id, app.state.settings, app.state.llm_transport,
        )
        client_tuple, cfg, opts = found
        _msgs, info = coordinator.compact_history_info(
            history, budget, scope_type="coordinator", scope_id=gid, db=db, firm_id=goal.firm_id,
            client=client_tuple, cfg=cfg, opts=opts, allow_llm=True, status_hint="coordinator",
        )
        assert info["compacted"] is True
        assert info["mode"] == "reused" and info["summary_source"] == "persisted"
        assert "手动摘要：早期实验准备已完成。" in info["summary"]
        assert len(calls) == 1
        # GET 快照的只读压缩同样复用
        _msgs2, info2 = coordinator.compact_history_info(
            history, budget, scope_type="coordinator", scope_id=gid, db=db, allow_llm=False,
        )
        assert info2["mode"] == "reused" and info2["summary_source"] == "persisted"
        assert len(calls) == 1


def test_coordinator_manual_compact_no_foldable_returns_false_without_llm(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512, compact_keep_messages=4)
    p = create_project(client, h_admin1, name="协调手动无压缩项目")
    g = create_goal(client, h_admin1, p["id"], name="协调手动无压缩目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    _seed_coord(app, gid, [("user", "你好"), ("assistant", "你好，请问需要什么帮助？"), ("user", "看看进展")])
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return httpx.Response(200, json=chat_body("不应调用"))

    _install(app, handler)
    app.state.settings.llm_agents_enabled = True
    r = client.post(f"/api/v1/goals/{gid}/coordinator/compact", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    comp = r.json()["compression"]
    assert comp["compacted"] is False
    assert comp["dropped_messages"] == 0 and comp["kept_messages"] == 3
    assert comp["total_messages"] == 3 and comp["summary"] == "" and comp["summary_tokens"] == 0
    assert comp["mode"] == "none" and comp["covered_id"] is None
    assert "暂无可压缩" in comp["message"]
    assert calls == []
    assert _summary_row(app, "coordinator", gid) is None


# ---------------------------------------------------------------- 协调者流式压缩
def _sse_chat(*texts: str) -> httpx.Response:
    chunks = [{
        "id": "s", "object": "chat.completion.chunk", "model": "mock-model",
        "choices": [{"index": 0, "delta": {"content": t}, "finish_reason": None}],
    } for t in texts]
    chunks.append({
        "id": "s", "object": "chat.completion.chunk", "model": "mock-model",
        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
    })
    body = "".join("data: " + json.dumps(c, ensure_ascii=False) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "text/event-stream"})


def _parse_sse(text: str) -> list[dict]:
    events: list[dict] = []
    for block in text.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                raw = line[5:].strip()
                if raw and raw != "[DONE]":
                    events.append(json.loads(raw))
    return events


def test_coordinator_compact_stream_emits_deltas_and_persists(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512, compact_keep_messages=4)
    p = create_project(client, h_admin1, name="协调流式压缩项目")
    g = create_goal(client, h_admin1, p["id"], name="协调流式压缩目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    ids = _seed_coord(app, gid, _long_pairs(30))
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if _is_compaction(body):
            calls.append(body)
            assert body.get("stream") is True
            return _sse_chat(template_summary("手动摘要：早期实验准备已完成。"))
        raise AssertionError("手动压缩不应发起主对话请求")

    _install(app, handler)
    app.state.settings.llm_agents_enabled = True
    r = client.post(f"/api/v1/goals/{gid}/coordinator/compact/stream", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    events = _parse_sse(r.text)
    types = [e["type"] for e in events]
    assert len(calls) == 1
    assert "compaction_delta" in types
    streamed = "".join(str(e.get("delta") or "") for e in events if e["type"] == "compaction_delta")
    assert "手动摘要：" in streamed and "早期实验准备已完成。" in streamed
    comp = next(e for e in events if e["type"] == "compaction")
    assert comp["manual"] is True and comp["compacted"] is True
    assert comp["compression"]["mode"] == "llm"
    # 事件里的 summary 是去掉固定前后缀的正文（含平台确定性状态块），与打字机/摘要面板一致
    assert not comp["summary"].startswith(SUMMARY_PREFIX)
    assert "早期实验准备已完成。" in comp["summary"]
    assert "【待回答的问题（平台实时状态）】" in comp["summary"]
    done = next(e for e in events if e["type"] == "compaction_done")
    assert done == {"type": "compaction_done", "compacted": True, "continuing": False}
    assert events[-1]["type"] == "done"
    assert types.index("compaction") < types.index("compaction_done") < types.index("done")
    row = _summary_row(app, "coordinator", gid)
    assert row is not None and "早期实验准备已完成。" in row.summary and row.covered_id == ids[55]
    with app.state.session_factory() as db:
        audit = db.scalar(select(AuditLog).where(AuditLog.action == "goal.coordinator.compact"))
        assert audit is not None and audit.detail["goal_id"] == gid


def test_coordinator_compact_stream_no_foldable_returns_uncompacted(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512, compact_keep_messages=4)
    p = create_project(client, h_admin1, name="协调流式无压缩项目")
    g = create_goal(client, h_admin1, p["id"], name="协调流式无压缩目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    _seed_coord(app, gid, [("user", "你好"), ("assistant", "你好，请问需要什么帮助？"), ("user", "看看进展")])
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return _sse_chat("不应调用")

    _install(app, handler)
    app.state.settings.llm_agents_enabled = True
    r = client.post(f"/api/v1/goals/{gid}/coordinator/compact/stream", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    events = _parse_sse(r.text)
    types = [e["type"] for e in events]
    assert calls == []
    comp = next(e for e in events if e["type"] == "compaction")
    assert comp["manual"] is True and comp["compacted"] is False and comp["summary"] == ""
    done = next(e for e in events if e["type"] == "compaction_done")
    assert done == {"type": "compaction_done", "compacted": False, "continuing": False}
    assert events[-1]["type"] == "done"
    assert "compaction_delta" not in types


def test_coordinator_compact_stream_queued_message_continues_turn(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512, compact_keep_messages=4)
    p = create_project(client, h_admin1, name="协调流式排队项目")
    g = create_goal(client, h_admin1, p["id"], name="协调流式排队目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    _seed_coord(app, gid, _long_pairs(20))
    calls: list[dict] = []
    queued: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if _is_compaction(body):
            # 压缩进行中用户又发来一条消息（与 /messages/queue 一致：先落库 queued 再进运行时排队）
            with app.state.session_factory() as db:
                goal = db.get(Goal, gid)
                msg = GoalChatMessage(
                    firm_id=goal.firm_id, goal_id=gid, user_id=goal.project.owner_id,
                    role="user", content="压缩期间的新问题", status="queued",
                )
                db.add(msg)
                db.commit()
                qid = msg.id
            with app.state.session_factory() as db:
                goal = db.get(Goal, gid)
                sid = coordinator.ensure_default_session(db, gid, goal.firm_id).id
                db.commit()
            queued["res"] = chat_runtime.hub.enqueue(("coordinator", gid, sid), "压缩期间的新问题", qid)
            return _sse_chat(template_summary("摘要：继续。"))
        # 压缩完成后自动请求模型：已带摘要与排队的用户消息
        msgs = body["messages"]
        assert msgs[-1] == {"role": "user", "content": "压缩期间的新问题"}
        assert any("历史对话摘要" in str(m.get("content") or "") for m in msgs)
        return _sse_chat("收到，压缩期间的问题已处理。")

    _install(app, handler)
    app.state.settings.llm_agents_enabled = True
    r = client.post(f"/api/v1/goals/{gid}/coordinator/compact/stream", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    events = _parse_sse(r.text)
    types = [e["type"] for e in events]
    assert queued["res"] == (True, 1)
    assert len(calls) == 2
    assert "compaction" in types and "compaction_done" in types
    done = next(e for e in events if e["type"] == "compaction_done")
    assert done == {"type": "compaction_done", "compacted": True, "continuing": True}
    um = [e for e in events if e["type"] == "user_message"]
    assert [e["content"] for e in um] == ["压缩期间的新问题"]
    assert any(e["type"] == "text" and "已处理" in str(e.get("text") or "") for e in events)
    assert events[-1]["type"] == "done"
    # 排队的持久化消息被复用为同一行，没有重复插入
    data = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1).json()
    contents = [m["content"] for m in data["messages"]]
    assert contents.count("压缩期间的新问题") == 1
    assert data["generating"] is False


# ---------------------------------------------------------------- 模型训练专家
def test_director_manual_compact_persists_and_auto_reuses(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512, compact_keep_messages=6)
    p = create_project(client, h_admin1, name="模型训练专家手动压缩项目")
    pid = p["id"]
    seeded = _long_pairs(12)
    ids = _seed_director(app, pid, seeded)
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if _is_compaction(body):
            calls.append(body)
            return httpx.Response(200, json=chat_body(template_summary("模型训练专家手动摘要：学习率衰减策略已确认。")))
        raise AssertionError("手动压缩不应发起主对话请求")

    _install(app, handler)
    app.state.settings.llm_agents_enabled = True
    r = client.post(f"/api/v1/projects/{pid}/director-chat/compact", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    comp = r.json()["compression"]
    assert len(calls) == 1
    assert comp["compacted"] is True
    assert comp["mode"] == "llm" and comp["summary_source"] == "llm"
    assert comp["total_messages"] == 24
    assert comp["dropped_messages"] == 18 and comp["kept_messages"] == 6
    assert comp["covered_id"] == ids[17]
    assert comp["summary"].startswith(SUMMARY_PREFIX) and "模型训练专家手动摘要：学习率衰减策略已确认。" in comp["summary"]
    row = _summary_row(app, "director", pid)
    assert row is not None and "模型训练专家手动摘要" in row.summary and row.covered_id == ids[17]
    with app.state.session_factory() as db:
        audit = db.scalar(select(AuditLog).where(AuditLog.action == "project.director_chat.compact"))
        assert audit is not None and audit.detail["project_id"] == pid

    history = _director_history(app, pid)
    budget = max(128, (32000 - 900 - 512) // 6)
    with app.state.session_factory() as db:
        project = db.get(Project, pid)
        found = agent.require_agent_client(
            db, project.owner_id, app.state.settings, app.state.llm_transport,
        )
        client_tuple, cfg, opts = found
        _msg, _recent, info = research_director_chat._compact_history(
            history, budget, scope_type="director", scope_id=pid, db=db, firm_id=project.firm_id,
            client=client_tuple, cfg=cfg, opts=opts, allow_llm=True, status_hint="director",
        )
        assert info["compacted"] is True
        assert info["mode"] == "reused" and info["summary_source"] == "persisted"
        assert "模型训练专家手动摘要" in info["summary"]
        assert len(calls) == 1
        snap = research_director_chat.context_snapshot(db, project, history, settings=app.state.settings)
        assert snap["compression"]["mode"] == "reused"
        assert snap["compression"]["summary_source"] == "persisted"
        assert "模型训练专家手动摘要" in snap["compression"]["summary"]
        assert len(calls) == 1


def test_director_manual_compact_no_foldable_returns_false_without_llm(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512, compact_keep_messages=6)
    p = create_project(client, h_admin1, name="模型训练专家手动无压缩项目")
    pid = p["id"]
    _seed_director(app, pid, [("user", "讨论一下方向"), ("assistant", "好的。")])
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return httpx.Response(200, json=chat_body("不应调用"))

    _install(app, handler)
    app.state.settings.llm_agents_enabled = True
    r = client.post(f"/api/v1/projects/{pid}/director-chat/compact", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    comp = r.json()["compression"]
    assert comp["compacted"] is False
    assert comp["total_messages"] == 2 and comp["kept_messages"] == 2 and comp["dropped_messages"] == 0
    assert comp["summary"] == "" and comp["covered_id"] is None
    assert "暂无可压缩" in comp["message"]
    assert calls == []
    assert _summary_row(app, "director", pid) is None


# ---------------------------------------------------------------- 待答问题保护
def test_coordinator_manual_compact_protects_pending_question(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512, compact_keep_messages=4)
    p = create_project(client, h_admin1, name="协调手动待答项目")
    g = create_goal(client, h_admin1, p["id"], name="协调手动待答目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    items: list = list(_long_pairs(10))
    items.append({
        "role": "assistant",
        "content": "我需要先确认实验设置。",
        "tools": [{"name": "ask_user", "ok": True, "summary": "提问", "purpose": "确认轮次", "args": {}}],
        "segments": [{"type": "tool", "id": "ask1", "name": "ask_user", "ok": True, "summary": "提问"}],
    })
    # 提问后仍有消息：正常切点会越过该提问，必须前移到提问之前
    items.extend([("user", "（补充）先别改测试集"), ("assistant", "收到补充。"),
                  ("user", "继续"), ("assistant", "好的。")])
    ids = _seed_coord(app, gid, items)
    ask_idx = len(items) - 5
    ask_id = ids[ask_idx]
    pending = {
        "questions": [{"id": "q1", "question": "是否继续跑满 10 轮？", "options": []}],
        "purpose": "确认轮次", "created_at": "2026-12-25 08:00:00",
    }
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.pending_question = pending
        db.commit()
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if _is_compaction(body):
            calls.append(body)
            # 故意让模型漏掉问题原文，验证系统确定性保留
            return httpx.Response(200, json=chat_body(template_summary("手动摘要：已确认部分设置。")))
        raise AssertionError("手动压缩不应发起主对话请求")

    _install(app, handler)
    app.state.settings.llm_agents_enabled = True
    r = client.post(f"/api/v1/goals/{gid}/coordinator/compact", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    comp = r.json()["compression"]
    assert len(calls) == 1
    prompt = calls[0]["messages"][1]["content"]
    assert "当前待用户回答的问题" in prompt
    assert "是否继续跑满 10 轮？" in prompt
    assert "确认轮次" in prompt
    assert comp["compacted"] is True
    assert comp["dropped_messages"] == ask_idx and comp["kept_messages"] == len(items) - ask_idx
    assert comp["covered_id"] == ids[ask_idx - 1]
    assert comp["covered_id"] < ask_id
    assert "是否继续跑满 10 轮？" in comp["summary"] and "确认轮次" in comp["summary"]
    row = _summary_row(app, "coordinator", gid)
    assert row is not None and row.covered_id == ids[ask_idx - 1]
    assert "是否继续跑满 10 轮？" in row.summary


# ---------------------------------------------------------------- 失败与边界场景
def test_manual_compact_llm_failure_returns_502_and_keeps_persisted_summary(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512, compact_keep_messages=4)
    p = create_project(client, h_admin1, name="协调手动失败项目")
    g = create_goal(client, h_admin1, p["id"], name="协调手动失败目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    _seed_coord(app, gid, _long_pairs(20))
    mode = {"fail": False}
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if _is_compaction(body):
            calls.append(body)
            if mode["fail"]:
                return httpx.Response(500, json={"error": {"message": "compact down"}})
            return httpx.Response(200, json=chat_body(template_summary("首份手动摘要：已完成准备。")))
        raise AssertionError("手动压缩不应发起主对话请求")

    _install(app, handler)
    app.state.settings.llm_agents_enabled = True
    r1 = client.post(f"/api/v1/goals/{gid}/coordinator/compact", headers=h_admin1, json={})
    assert r1.status_code == 200, r1.text
    row1 = _summary_row(app, "coordinator", gid)
    old_summary, old_covered = row1.summary, row1.covered_id
    assert "首份手动摘要" in old_summary

    # 追加新消息后模型失败：返回 502，不覆盖已有摘要与覆盖边界
    _seed_coord(app, gid, _long_pairs(4, tag="失败批"))
    mode["fail"] = True
    r2 = client.post(f"/api/v1/goals/{gid}/coordinator/compact", headers=h_admin1, json={})
    assert r2.status_code == 502, r2.text
    assert "对话压缩失败" in r2.json()["detail"]
    assert len(calls) == 2
    row2 = _summary_row(app, "coordinator", gid)
    assert row2.summary == old_summary and row2.covered_id == old_covered

    # 模型训练专家路径同样返回 502 且不污染已有摘要
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512, compact_keep_messages=4)
    app.state.settings.llm_agents_enabled = False
    p2 = create_project(client, h_admin1, name="模型训练专家手动失败项目")
    pid = p2["id"]
    _seed_director(app, pid, _long_pairs(6))
    app.state.settings.llm_agents_enabled = True
    mode["fail"] = True
    r3 = client.post(f"/api/v1/projects/{pid}/director-chat/compact", headers=h_admin1, json={})
    assert r3.status_code == 502, r3.text
    assert "对话压缩失败" in r3.json()["detail"]
    assert _summary_row(app, "director", pid) is None


def test_manual_compact_unconfigured_model_returns_409(app, client, h_admin1):
    p = create_project(client, h_admin1, name="手动压缩未配置项目")
    g = create_goal(client, h_admin1, p["id"], name="手动压缩未配置目标", target=[99.9, None, None], concurrency=1)
    # 默认关闭 Agent 角色且未配置模型：两个入口都返回 409 可读提示
    r1 = client.post(f"/api/v1/goals/{g['id']}/coordinator/compact", headers=h_admin1, json={})
    assert r1.status_code == 409, r1.text
    assert "未配置" in r1.json()["detail"]
    r2 = client.post(f"/api/v1/projects/{p['id']}/director-chat/compact", headers=h_admin1, json={})
    assert r2.status_code == 409, r2.text
    assert "未配置" in r2.json()["detail"]


def test_manual_compact_permission_owner_only(app, client, h_admin1, h_admin2, h_member1):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="手动压缩权限项目")
    g = create_goal(client, h_admin1, p["id"], name="手动压缩权限目标", target=[99.9, None, None], concurrency=1)
    gid, pid = g["id"], p["id"]
    # 其他公司用户：不可见（404）
    for url in (f"/api/v1/goals/{gid}/coordinator/compact", f"/api/v1/projects/{pid}/director-chat/compact"):
        r = client.post(url, headers=h_admin2, json={})
        assert r.status_code == 404, r.text
    # 共享给同公司成员后可查看但非所有者（403）
    r = client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})
    assert r.status_code == 200, r.text
    for url in (f"/api/v1/goals/{gid}/coordinator/compact", f"/api/v1/projects/{pid}/director-chat/compact"):
        r = client.post(url, headers=h_member1, json={})
        assert r.status_code == 403, r.text


def test_manual_compact_returns_409_when_chat_busy(app, client, h_admin1, monkeypatch):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="手动压缩忙碌项目")
    g = create_goal(client, h_admin1, p["id"], name="手动压缩忙碌目标", target=[99.9, None, None], concurrency=1)
    monkeypatch.setattr(chat_runtime.hub, "is_active", lambda key: True)
    r1 = client.post(f"/api/v1/goals/{g['id']}/coordinator/compact", headers=h_admin1, json={})
    assert r1.status_code == 409, r1.text
    assert "对话进行中" in r1.json()["detail"]
    r2 = client.post(f"/api/v1/projects/{p['id']}/director-chat/compact", headers=h_admin1, json={})
    assert r2.status_code == 409, r2.text
    assert "对话进行中" in r2.json()["detail"]


def test_manual_compact_rejects_unauthenticated(app, client):
    r = client.post("/api/v1/goals/1/coordinator/compact", json={})
    assert r.status_code == 401
    r = client.post("/api/v1/projects/1/director-chat/compact", json={})
    assert r.status_code == 401
