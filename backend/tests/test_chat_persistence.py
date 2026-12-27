"""对话持久化与重启续跑测试：事件日志、崩溃对账、自动续跑、排队状态。"""

import json
import time
from contextlib import contextmanager

import httpx
from sqlalchemy import select

from app.db.base import local_str, utcnow
from app.models import (
    ChatTurn,
    ChatTurnEvent,
    ConversationDraft,
    Goal,
    GoalChatMessage,
    LLMRequestLog,
    ProjectDirectorMessage,
)
from app.services import chat_runtime, chat_turns
from app.services import coordinator as coord_svc
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import _parse_sse, _sse_response, _sse_text, _sse_tool


def _wait_idle(timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not chat_runtime.hub.active_keys():
            return
        time.sleep(0.02)
    raise AssertionError(f"background turns still active: {chat_runtime.hub.active_keys()}")


@contextmanager
def _roles_on(app, handler):
    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        yield
    finally:
        _wait_idle()
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


def _chunk(delta: dict, finish: str | None = None) -> dict:
    return {
        "id": "s", "object": "chat.completion.chunk", "model": "orbit-demo",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }


def _sse_reasoning(text: str) -> dict:
    return _chunk({"reasoning_content": text})


def _me(client, headers):
    r = client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _goal(client, headers, name):
    p = create_project(client, headers, name=name)
    g = create_goal(client, headers, p["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    assert client.post(f"/api/v1/goals/{g['id']}/start", headers=headers).status_code == 200
    return p, g


def _start_coordinator(app, client, headers, goal_id, text):
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        sid = coord_svc.ensure_default_session(db, goal_id, goal.firm_id).id
        db.commit()
    ctx = {
        "app_state": app.state, "user_id": _me(client, headers)["id"], "goal_id": goal_id,
        "session_id": sid,
        "settings": app.state.settings, "transport": getattr(app.state, "llm_transport", None),
    }
    return chat_runtime.hub.submit_or_enqueue(
        ("coordinator", goal_id, sid), chat_runtime.coordinator_turn, ctx,
        lambda: chat_runtime.coordinator_initial_params(goal_id, text, sid), enqueue_text=text,
    )


def _post_coord_stream(client, headers, goal_id, payload):
    r = client.post(f"/api/v1/goals/{goal_id}/coordinator/messages/stream", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return _parse_sse(r.text)


def _latest_turn(app, kind, target_id):
    with app.state.session_factory() as db:
        turn = db.scalar(
            select(ChatTurn).where(ChatTurn.kind == kind, ChatTurn.target_id == target_id)
            .order_by(ChatTurn.id.desc()).limit(1)
        )
        events = [] if turn is None else list(db.scalars(
            select(ChatTurnEvent).where(ChatTurnEvent.turn_id == turn.id).order_by(ChatTurnEvent.seq)
        ).all())
        return turn, events


def _wait_scalars(app, stmt_factory, predicate, timeout=8.0):
    """等待后台异步落库线程把消息写入数据库。"""
    deadline = time.time() + timeout
    rows = []
    while time.time() < deadline:
        with app.state.session_factory() as db:
            rows = list(db.scalars(stmt_factory()).all())
        if predicate(rows):
            return rows
        time.sleep(0.03)
    return rows


def _wait_messages(client, headers, url, count, timeout=8.0):
    deadline = time.time() + timeout
    msgs = []
    while time.time() < deadline:
        msgs = client.get(url, headers=headers).json()["messages"]
        if len(msgs) == count and all(m["id"] for m in msgs):
            return msgs
        time.sleep(0.03)
    raise AssertionError(f"messages not saved: {msgs}")


# ---------- 事件落库 ----------
def test_coordinator_turn_events_replay_reasoning_text_tool_order(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "事件顺序项目")
    gid = g["id"]
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            return _sse_response(
                _sse_reasoning("先读指导。"),
                *_sse_text("正在查看。", pieces=1),
                *_sse_tool("read_plan", {"purpose": "读取人工指导"}, call_id="ev1"),
            )
        return _sse_response(*_sse_text("查看完成。"))

    with _roles_on(app, handler):
        events = _post_coord_stream(client, h_admin1, gid, {"text": "看看指导"})
        assert events[-1]["type"] == "done"

    turn, rows = _latest_turn(app, "coordinator", gid)
    assert turn is not None and turn.status == "done"
    types = [row.type for row in rows]
    assert types.index("reasoning") < types.index("text") < types.index("tool_call") < types.index("tool_result")
    assert types[-1] == "done"
    assert all(row.created_at is not None for row in rows)

    replayed = chat_turns.events_for_sse(chat_turns.load_events(app.state.session_factory, turn.id))
    replayed_types = [e["type"] for e in replayed]
    assert replayed_types.index("reasoning") < replayed_types.index("tool_call") < replayed_types.index("tool_result")
    reasoning = next(e for e in replayed if e["type"] == "reasoning")
    assert reasoning["delta"] == "先读指导。"
    tool_call = next(e for e in replayed if e["type"] == "tool_call")
    assert tool_call["name"] == "read_plan" and tool_call["id"] == "ev1"
    tool_result = next(e for e in replayed if e["type"] == "tool_result")
    assert tool_result["ok"] is True


def test_crash_turn_reconcile_keeps_user_message_and_events(app, client, h_admin1):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "崩溃对账项目")
    gid = g["id"]
    user_id = _me(client, h_admin1)["id"]
    with app.state.session_factory() as db:
        turn = chat_turns.start_turn(app.state.session_factory, "coordinator", gid, user_id, "崩溃前的消息")
        chat_turns.append_event(app.state.session_factory, turn.id, {
            "type": "text", "text": "已经想了一半", "created_at": local_str(utcnow()),
        })
        chat_turns.append_event(app.state.session_factory, turn.id, {
            "type": "tool_call", "id": "crash1", "name": "read_plan",
            "arguments": {"purpose": "读取"}, "created_at": local_str(utcnow()),
        })
    interrupted = chat_turns.reconcile_on_startup(app.state.session_factory)
    assert [t["id"] for t in interrupted] == [turn.id]
    with app.state.session_factory() as db:
        saved = db.get(ChatTurn, turn.id)
        assert saved.status == "interrupted"
        msg = db.get(GoalChatMessage, saved.user_message_id)
        assert msg.content == "崩溃前的消息" and msg.status == "sent"
        assert len(chat_turns.load_events(app.state.session_factory, turn.id)) == 2
    data = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1).json()
    assert data["messages"][0]["content"] == "崩溃前的消息"
    assert any(m["role"] == "assistant" and m.get("interrupted") for m in data["messages"])
    assert "已经想了一半" in "".join(
        s.get("text", "") for m in data["messages"] if m["role"] == "assistant" for s in (m.get("segments") or [])
    )


# ---------- 重启续跑 ----------
def test_coordinator_resume_injects_tool_history_without_reexecution(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "协调续跑项目")
    gid = g["id"]
    user_id = _me(client, h_admin1)["id"]
    with app.state.session_factory() as db:
        turn = chat_turns.start_turn(app.state.session_factory, "coordinator", gid, user_id, "继续完成分析")
        chat_turns.append_event(app.state.session_factory, turn.id, {
            "type": "reasoning", "text": "先看指导", "created_at": local_str(utcnow()),
        })
        chat_turns.append_event(app.state.session_factory, turn.id, {
            "type": "tool_call", "id": "prev1", "name": "read_plan",
            "arguments": {"purpose": "读取人工指导"}, "created_at": local_str(utcnow()),
        })
        chat_turns.append_event(app.state.session_factory, turn.id, {
            "type": "tool_result", "id": "prev1", "name": "read_plan", "ok": True,
            "summary": "已读取指导", "purpose": "读取人工指导", "args": {"purpose": "读取人工指导"},
            "output": "人工指导内容", "created_at": local_str(utcnow()),
        })
    chat_turns.reconcile_on_startup(app.state.session_factory)
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        msgs = body["messages"]
        assistant = next(m for m in msgs if m.get("role") == "assistant" and m.get("tool_calls"))
        assert assistant["tool_calls"][0]["id"] == "prev1"
        assert assistant["tool_calls"][0]["function"]["name"] == "read_plan"
        tool = next(m for m in msgs if m.get("role") == "tool" and m.get("tool_call_id") == "prev1")
        assert "人工指导内容" in tool["content"]
        assert sum(1 for m in msgs if m.get("role") == "user" and m.get("content") == "继续完成分析") == 1
        assert "服务重启导致上一轮中断" in (msgs[-1].get("content") or "")
        return _sse_response(*_sse_text("续跑完成。"))

    with _roles_on(app, handler):
        assert chat_runtime.resume_interrupted(app.state) == 1
        _wait_idle()
    assert len(calls) == 1
    assistants = _wait_scalars(
        app,
        lambda: select(GoalChatMessage).where(GoalChatMessage.goal_id == gid, GoalChatMessage.role == "assistant"),
        lambda rows: len(rows) == 1,
    )
    with app.state.session_factory() as db:
        saved = db.get(ChatTurn, turn.id)
        assert saved.status == "done"
        users = list(db.scalars(
            select(GoalChatMessage).where(GoalChatMessage.goal_id == gid, GoalChatMessage.role == "user")
        ).all())
        assert [m.content for m in users] == ["继续完成分析"]
        assert [m.content for m in assistants] == ["续跑完成。"]
        assert assistants[0].tools and assistants[0].tools[0]["name"] == "read_plan"


def test_reconnect_after_restart_replays_resumed_and_events(client, h_admin1, app):
    configure_agent(client, h_admin1)
    r = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"})
    assert r.status_code == 200, r.text
    did = r.json()["id"]
    user_id = _me(client, h_admin1)["id"]
    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, did)
        draft.messages = [{"role": "user", "content": "重启前的问题"}]
        db.commit()
        turn = chat_turns.start_turn(app.state.session_factory, "draft", did, user_id, "重启前的问题")
        chat_turns.append_event(app.state.session_factory, turn.id, {
            "type": "text", "text": "重启前已生成的内容", "created_at": local_str(utcnow()),
        })
    # 模拟进程刚重启：轮次仍是 running，但 hub 里没有对应运行时
    resp = client.get(f"/api/v1/projects/chat-drafts/{did}/stream", headers=h_admin1)
    assert resp.status_code == 200, resp.text
    events = _parse_sse(resp.text)
    assert events[0]["type"] == "resumed" and "自动继续" in events[0]["text"]
    assert any(e["type"] == "text" and "重启前已生成的内容" in e["delta"] for e in events)
    assert events[-1]["type"] == "idle"


def test_draft_turn_events_and_resume(client, h_admin1, app):
    configure_agent(client, h_admin1)
    r = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"})
    assert r.status_code == 200, r.text
    did = r.json()["id"]
    user_id = _me(client, h_admin1)["id"]
    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, did)
        draft.messages = [{"role": "user", "content": "先看档案"}]
        db.commit()
        turn = chat_turns.start_turn(app.state.session_factory, "draft", did, user_id, "先看档案")
        chat_turns.append_event(app.state.session_factory, turn.id, {
            "type": "tool_call", "id": "d1", "name": "read_profile",
            "arguments": {"purpose": "读取档案"}, "created_at": local_str(utcnow()),
        })
        chat_turns.append_event(app.state.session_factory, turn.id, {
            "type": "tool_result", "id": "d1", "name": "read_profile", "ok": True,
            "summary": "已读取 1/6 项", "purpose": "读取档案", "args": {"purpose": "读取档案"},
            "output": "档案内容", "created_at": local_str(utcnow()),
        })
    chat_turns.reconcile_on_startup(app.state.session_factory)
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        msgs = body["messages"]
        assistant = next(m for m in msgs if m.get("role") == "assistant" and m.get("tool_calls"))
        assert assistant["tool_calls"][0]["id"] == "d1"
        tool = next(m for m in msgs if m.get("role") == "tool" and m.get("tool_call_id") == "d1")
        assert "档案内容" in tool["content"]
        assert "服务重启导致上一轮中断" in (msgs[-1].get("content") or "")
        return _sse_response(*_sse_text("草稿续跑完成。"))

    with _roles_on(app, handler):
        assert chat_runtime.resume_interrupted(app.state) == 1
        _wait_idle()
    assert len(calls) == 1
    draft = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    assert draft["messages"][-1]["role"] == "assistant"
    assert draft["messages"][-1]["content"] == "草稿续跑完成。"
    assert draft["messages"][-2]["role"] == "tool" and draft["messages"][-2]["tool_call_id"] == "d1"


# ---------- 排队消息落库 ----------
def test_director_resume_continues_without_duplicate_user_message(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="专家续跑项目")
    pid = p["id"]
    user_id = _me(client, h_admin1)["id"]
    with app.state.session_factory() as db:
        turn = chat_turns.start_turn(app.state.session_factory, "director", pid, user_id, "继续专家分析")
        chat_turns.append_event(app.state.session_factory, turn.id, {
            "type": "text", "text": "重启前专家的部分回复", "created_at": local_str(utcnow()),
        })
    chat_turns.reconcile_on_startup(app.state.session_factory)
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        msgs = body["messages"]
        assert any(m.get("role") == "assistant" and "重启前专家的部分回复" in (m.get("content") or "") for m in msgs)
        assert sum(1 for m in msgs if m.get("role") == "user" and m.get("content") == "继续专家分析") == 1
        assert "服务重启导致上一轮中断" in (msgs[-1].get("content") or "")
        return _sse_response(*_sse_text("专家续跑完成。"))

    with _roles_on(app, handler):
        assert chat_runtime.resume_interrupted(app.state) == 1
        _wait_idle()
    assert len(calls) == 1
    assistants = _wait_scalars(
        app,
        lambda: select(ProjectDirectorMessage).where(
            ProjectDirectorMessage.project_id == pid, ProjectDirectorMessage.role == "assistant"
        ),
        lambda rows: len(rows) == 1,
    )
    with app.state.session_factory() as db:
        saved = db.get(ChatTurn, turn.id)
        assert saved.status == "done"
        users = list(db.scalars(
            select(ProjectDirectorMessage).where(
                ProjectDirectorMessage.project_id == pid, ProjectDirectorMessage.role == "user"
            )
        ).all())
        assert [m.content for m in users] == ["继续专家分析"]
        assert [m.content for m in assistants] == ["专家续跑完成。"]


def test_coordinator_queued_message_persisted_and_marked_sent(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "协调排队落库项目")
    gid = g["id"]

    import threading

    gate_ev, release_ev = threading.Event(), threading.Event()
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            gate_ev.set()
            release_ev.wait(5)
            return _sse_response(*_sse_text("第一段"))
        assert body["messages"][-1] == {"role": "user", "content": "排队落库"}
        return _sse_response(*_sse_text("第二段"))

    with _roles_on(app, handler):
        rt, action = _start_coordinator(app, client, h_admin1, gid, "开始")
        assert action == "created" and gate_ev.wait(3)
        # 等待初始用户消息落库
        deadline = time.time() + 3
        while time.time() < deadline:
            with app.state.session_factory() as db:
                if db.scalar(select(GoalChatMessage).where(GoalChatMessage.goal_id == gid)):
                    break
            time.sleep(0.02)
        r = client.post(f"/api/v1/goals/{gid}/coordinator/messages/queue", headers=h_admin1, json={"text": "排队落库"})
        assert r.json() == {"ok": True, "active": True, "queued": 1}
        with app.state.session_factory() as db:
            queued = db.scalar(
                select(GoalChatMessage).where(
                    GoalChatMessage.goal_id == gid, GoalChatMessage.content == "排队落库"
                )
            )
            assert queued is not None and queued.status == "queued"
        data = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1).json()
        assert any(m["content"] == "排队落库" and m.get("status") == "queued" for m in data["messages"])
        release_ev.set()
        assert rt.worker_done.wait(8)
        _wait_idle()
        with app.state.session_factory() as db:
            queued = db.get(GoalChatMessage, queued.id)
            assert queued.status == "sent"
    msgs = _wait_messages(client, h_admin1, f"/api/v1/goals/{gid}/coordinator/messages", 3)
    assert [m["role"] for m in msgs] == ["user", "user", "assistant"]


def test_director_queued_message_persisted(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="专家排队落库项目")
    pid = p["id"]
    import threading

    gate_ev, release_ev = threading.Event(), threading.Event()
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            gate_ev.set()
            release_ev.wait(5)
            return _sse_response(*_sse_text("专家第一段"))
        return _sse_response(*_sse_text("专家第二段"))

    ctx = {
        "app_state": app.state, "user_id": _me(client, h_admin1)["id"], "project_id": pid,
        "settings": app.state.settings, "transport": httpx.MockTransport(handler),
    }
    with _roles_on(app, handler):
        rt, action = chat_runtime.hub.submit_or_enqueue(
            ("director", pid), chat_runtime.director_turn, ctx,
            lambda: chat_runtime.director_initial_params(pid, "开始"), enqueue_text="开始",
        )
        assert action == "created" and gate_ev.wait(3)
        deadline = time.time() + 3
        while time.time() < deadline:
            with app.state.session_factory() as db:
                if db.scalar(select(ProjectDirectorMessage).where(ProjectDirectorMessage.project_id == pid)):
                    break
            time.sleep(0.02)
        r = client.post(f"/api/v1/projects/{pid}/director/messages/queue", headers=h_admin1, json={"text": "专家排队"})
        assert r.json() == {"ok": True, "active": True, "queued": 1}
        with app.state.session_factory() as db:
            queued = db.scalar(
                select(ProjectDirectorMessage).where(
                    ProjectDirectorMessage.project_id == pid, ProjectDirectorMessage.content == "专家排队"
                )
            )
            assert queued is not None and queued.status == "queued"
        release_ev.set()
        assert rt.worker_done.wait(8)
    with app.state.session_factory() as db:
        queued = db.get(ProjectDirectorMessage, queued.id)
        assert queued.status == "sent"
    msgs = _wait_messages(client, h_admin1, f"/api/v1/projects/{pid}/director/messages", 3)
    assert [m["role"] for m in msgs] == ["user", "user", "assistant"]


def test_coordinator_resume_always_injects_restart_notice_with_precautions(client, h_admin1, app):
    """重启中断后即使没有已落盘输出，也先向协调者注入平台恢复通知与注意事项。"""
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "重启通知项目")
    gid = g["id"]
    user_id = _me(client, h_admin1)["id"]
    with app.state.session_factory() as db:
        turn = chat_turns.start_turn(app.state.session_factory, "coordinator", gid, user_id, "继续完成目标分析")
    chat_turns.reconcile_on_startup(app.state.session_factory)
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        msgs = body["messages"]
        notices = [
            m["content"] for m in msgs
            if m.get("role") == "user" and "【平台通知 · 重启恢复会话】" in str(m.get("content") or "")
        ]
        assert len(notices) == 1
        notice = notices[0]
        assert notice == coord_svc.COORDINATOR_RESTART_NOTICE
        for phrase in (
            "服务重启导致上一轮中断", "不是用户新发来的消息", "不要重复执行",
            "start_experiment", "get_experiments", "重新读取最新状态", "不要编造",
        ):
            assert phrase in notice
        assert any(m.get("role") == "user" and m.get("content") == "继续完成目标分析" for m in msgs)
        assert msgs[-1]["role"] == "user" and msgs[-1]["content"] == notice
        return _sse_response(*_sse_text("续跑完成。"))

    with _roles_on(app, handler):
        assert chat_runtime.resume_interrupted(app.state) == 1
        _wait_idle()
    assert len(calls) == 1
    with app.state.session_factory() as db:
        saved = db.get(ChatTurn, turn.id)
        assert saved.status == "done"
        row = db.scalar(
            select(LLMRequestLog).where(
                LLMRequestLog.scope_type == "coordinator", LLMRequestLog.scope_id == gid,
            ).order_by(LLMRequestLog.id)
        )
        assert row is not None
        segs = {seg["key"]: seg for seg in row.prompt_segments}
        assert segs["resume_hint"]["empty"] is False
        assert "【平台通知 · 重启恢复会话】" in segs["resume_hint"]["text"]
        assert segs["resume_hint"]["message_index"] == len(calls[0]["messages"]) - 1
        assert segs["user_message"]["text"] == "继续完成目标分析"
