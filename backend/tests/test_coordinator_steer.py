"""协调者对话插队（steer）测试：用户新消息立即打断协调者当前生成 / 工具轮并开新一轮。

覆盖：
- TurnRuntime / hub 级：request_steer / steer_requested / clear_steer 与 stop 独立；stop 优先由循环检查点保证；
  无活跃回合 / 已结束回合 request_steer 返回 False；
- API 级：POST /goals/{id}/coordinator/messages/steer 未登录 401、跨 firm 404、非 owner 403、空文本 422、
  会话不存在 404、无活跃回合 409（不写消息）、运行中 200 返回 {ok, steered, active, message_id, session_id,
  queued} 且 DB 新增 queued 的 GoalChatMessage、按 session_id 会话隔离；
- 协调者循环级（打桩 LLMClient.chat_stream）：
  * 流式生成中途插队 → 当前生成立即中断（不再产出后续分片），部分正文保留在事件与落库消息 segments 中；
    SSE 出现 steered 事件、无 stopped 事件；自动发起第二轮 LLM 请求且 messages 带新用户消息；
    回合正常 done（Turn.status=done）、插队消息 queued → sent；
  * 对照：普通 /messages/queue 不打断，第一轮流式完整输出后才在下一轮带上排队消息；
  * 工具轮中插队（两个工具调用，执行第一个后插队）→ 第二个不执行并补「未执行」占位 tool 结果，
    下一轮 messages 合法（无悬空 tool_call）且带新用户消息；
  * 插队消息在流式结束后（模型已输出 done / 工具调用）到达 → 不执行任何工具，开新一轮；
  * stop + steer 同时 → 走停止流程（stopped 事件、Turn.status=stopped、无 steered 事件、不再发起第二轮）；
  * 插队消息被撤回（取消排队）→ 检查点清掉标记、不打断，正常完成；
  * 运行前残留的插队标记不影响新回合。
"""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager

from sqlalchemy import select

from app.models import ChatTurn, GoalChatMessage
from app.providers.llm import LLMClient
from app.services import chat_runtime, coordinator_tools
from tests.conftest import configure_agent, create_goal, create_project


# ---------------------------------------------------------------- 辅助
def _wait_idle(timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not chat_runtime.hub.active_keys():
            return
        time.sleep(0.02)
    raise AssertionError(f"background turns still active: {chat_runtime.hub.active_keys()}")


@contextmanager
def _agents_enabled(app):
    app.state.settings.llm_agents_enabled = True
    try:
        yield
    finally:
        _wait_idle()
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


def _me(client, headers):
    r = client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _goal(client, headers, name):
    p = create_project(client, headers, name=name)
    g = create_goal(client, headers, p["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    return p, g["id"]


def _default_sid(client, headers, gid):
    r = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


def _register_rt(key) -> chat_runtime.TurnRuntime:
    rt = chat_runtime.TurnRuntime(key)
    with chat_runtime.hub._lock:
        chat_runtime.hub._active[key] = rt
    return rt


def _drop_rt(key) -> None:
    with chat_runtime.hub._lock:
        chat_runtime.hub._active.pop(key, None)


def _start_turn(app, client, headers, gid, sid, text):
    ctx = {
        "app_state": app.state, "user_id": _me(client, headers)["id"], "goal_id": gid,
        "session_id": sid,
        "settings": app.state.settings, "transport": getattr(app.state, "llm_transport", None),
    }
    return chat_runtime.hub.submit_or_enqueue(
        ("coordinator", gid, sid), chat_runtime.coordinator_turn, ctx,
        lambda: chat_runtime.coordinator_initial_params(gid, text, sid),
        enqueue_text=text,
    )


def _steer_url(gid, sid=None):
    url = f"/api/v1/goals/{gid}/coordinator/messages/steer"
    return f"{url}?session_id={sid}" if sid is not None else url


def _wait_messages(client, headers, gid, sid, count, timeout=8.0):
    deadline = time.time() + timeout
    msgs = []
    while time.time() < deadline:
        r = client.get(f"/api/v1/goals/{gid}/coordinator/messages?session_id={sid}", headers=headers)
        assert r.status_code == 200, r.text
        msgs = r.json()["messages"]
        if len(msgs) == count and all(m.get("id") for m in msgs):
            return msgs
        time.sleep(0.03)
    raise AssertionError(f"coordinator messages not saved (count={count}): {msgs}")


def _done(content, reasoning="", tool_calls=None):
    return ("done", {
        "content": content, "reasoning": reasoning, "tool_calls": tool_calls or [],
        "model": "fake", "finish_reason": "tool_calls" if tool_calls else "stop",
    })


def _tc(call_id, name, args):
    return {"id": call_id, "name": name, "arguments": json.dumps(args, ensure_ascii=False)}


def _fake_stream(monkeypatch, factory):
    """把 LLMClient.chat_stream 替换成 factory(call_index, messages) 返回 (kind, payload) 生成器的生成器。"""
    lock = threading.Lock()
    counter = {"n": 0}

    def stream(self, messages, **kwargs):
        with lock:
            idx = counter["n"]
            counter["n"] += 1
        return factory(idx, messages)

    monkeypatch.setattr(LLMClient, "chat_stream", stream)
    return counter


def _has_user(msgs, text):
    return any(m.get("role") == "user" and str(m.get("content") or "") == text for m in msgs)


def _valid_tool_sequence(msgs) -> None:
    """断言 messages 里每个 assistant.tool_calls 后都紧跟对应顺序的 tool 结果（无悬空 / 无孤立 tool）。"""
    i = 0
    while i < len(msgs):
        m = msgs[i]
        if m.get("role") == "assistant" and m.get("tool_calls"):
            ids = [tc["id"] for tc in m["tool_calls"]]
            following = []
            j = i + 1
            while j < len(msgs) and msgs[j].get("role") == "tool":
                following.append(msgs[j]["tool_call_id"])
                j += 1
            assert following == ids, f"tool 结果与 tool_calls 不匹配：{following} vs {ids}"
            i = j
            continue
        assert m.get("role") != "tool", f"出现孤立 tool 消息：{m}"
        i += 1


def _types(events):
    return [e.get("type") for e in events]


def _dumped(events):
    return json.dumps(events, ensure_ascii=False)


# ================================================================ 1) TurnRuntime / hub 级
def test_turn_runtime_steer_signal_set_check_clear_and_independent_of_stop():
    rt = chat_runtime.TurnRuntime(("coordinator", 1, 1))
    assert rt.steer_requested() is False
    assert rt.request_steer() is True
    assert rt.steer_requested() is True
    # 插队标记与停止标记互相独立
    assert rt.stop_requested() is False and rt.stop_info() == {}
    rt.request_stop({"reason_code": "manual", "reason_label": "手动停止", "note": "先停"})
    assert rt.stop_requested() is True and rt.stop_info()["note"] == "先停"
    assert rt.steer_requested() is True
    # 清插队不影响停止
    rt.clear_steer()
    assert rt.steer_requested() is False
    assert rt.stop_requested() is True
    # 另一个运行时互不影响
    other = chat_runtime.TurnRuntime(("coordinator", 1, 2))
    assert other.steer_requested() is False
    assert other.request_steer() is True and other.steer_requested() is True
    assert rt.steer_requested() is False
    # 已结束（closed）的回合拒绝登记插队
    rt.finish()
    assert rt.request_steer() is False
    assert rt.steer_requested() is False


def test_hub_request_steer_inactive_active_and_closed():
    key = ("coordinator", 987654, 1001)
    assert chat_runtime.hub.request_steer(key) is False
    rt = _register_rt(key)
    try:
        assert chat_runtime.hub.request_steer(key) is True
        assert rt.steer_requested() is True
        rt.clear_steer()
        assert rt.steer_requested() is False
        # 已关闭（收尾中）的回合：hub 视为未在运行
        rt.finish()
        assert chat_runtime.hub.is_active(key) is False
        assert chat_runtime.hub.request_steer(key) is False
    finally:
        _drop_rt(key)
    assert chat_runtime.hub.request_steer(key) is False


# ================================================================ 2) API 级
def test_steer_api_requires_login_and_owner(client, h_admin1, h_member1, h_admin2):
    configure_agent(client, h_admin1)
    p, gid = _goal(client, h_admin1, "协调插队权限项目")
    url = _steer_url(gid)
    # 未登录 → 401
    assert client.post(url, json={"text": "插队"}).status_code == 401
    # 其他 firm → 404（不泄露目标是否存在）
    assert client.post(url, headers=h_admin2, json={"text": "插队"}).status_code == 404
    # 同 firm 非 owner（分享项目后仍仅可读）→ 403
    assert client.patch(
        f"/api/v1/projects/{p['id']}/share", headers=h_admin1, json={"share": True},
    ).status_code == 200
    r = client.post(url, headers=h_member1, json={"text": "插队"})
    assert r.status_code == 403, r.text
    # 均未写入消息、未置插队标记
    with client.app.state.session_factory() as db:
        assert db.scalar(
            select(GoalChatMessage).where(GoalChatMessage.goal_id == gid, GoalChatMessage.content == "插队")
        ) is None


def test_steer_api_validation_empty_text_and_missing_session(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _p, gid = _goal(client, h_admin1, "协调插队校验项目")
    url = _steer_url(gid)
    for payload in ({"text": ""}, {"text": "   "}):
        r = client.post(url, headers=h_admin1, json=payload)
        assert r.status_code == 422, r.text
        assert r.json()["detail"] == "消息不能为空"
    # 缺少 text 字段 → FastAPI 422
    assert client.post(url, headers=h_admin1, json={}).status_code == 422
    # 会话不存在 → 404
    r = client.post(_steer_url(gid, 999999), headers=h_admin1, json={"text": "插队"})
    assert r.status_code == 404, r.text
    assert r.json()["detail"] == "会话不存在"
    with app.state.session_factory() as db:
        assert db.scalar(
            select(GoalChatMessage).where(GoalChatMessage.goal_id == gid, GoalChatMessage.content == "插队")
        ) is None


def test_steer_api_no_active_turn_returns_409_without_writing_message(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _p, gid = _goal(client, h_admin1, "协调插队空闲项目")
    url = _steer_url(gid)
    # 没有活跃回合 → 409，不写消息
    r = client.post(url, headers=h_admin1, json={"text": "插队消息"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "协调者当前未在运行，无法插队发送"
    with app.state.session_factory() as db:
        assert db.scalar(
            select(GoalChatMessage).where(GoalChatMessage.goal_id == gid, GoalChatMessage.content == "插队消息")
        ) is None
    # 回合已收尾关闭（closed）→ 同样 409，不写消息
    sid = _default_sid(client, h_admin1, gid)
    key = ("coordinator", gid, sid)
    rt = _register_rt(key)
    rt.finish()
    try:
        r = client.post(url, headers=h_admin1, json={"text": "收尾插队"})
        assert r.status_code == 409, r.text
        assert r.json()["detail"] == "协调者当前未在运行，无法插队发送"
        assert rt.pending_snapshot() == [] and rt.steer_requested() is False
        with app.state.session_factory() as db:
            assert db.scalar(
                select(GoalChatMessage).where(GoalChatMessage.goal_id == gid, GoalChatMessage.content == "收尾插队")
            ) is None
    finally:
        _drop_rt(key)


def test_steer_api_active_turn_queues_message_and_isolates_sessions(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _p, gid = _goal(client, h_admin1, "协调插队接口项目")
    sid1 = _default_sid(client, h_admin1, gid)
    r = client.post(f"/api/v1/goals/{gid}/coordinator/sessions", headers=h_admin1, json={"title": "会话二"})
    assert r.status_code == 200, r.text
    sid2 = r.json()["session"]["id"]
    rt1 = _register_rt(("coordinator", gid, sid1))
    rt2 = _register_rt(("coordinator", gid, sid2))
    try:
        # 指定会话 2 插队：只影响会话 2
        r = client.post(
            _steer_url(gid, sid2), headers=h_admin1, json={"text": "  改用 cosine 学习率  "},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is True and body["steered"] is True and body["active"] is True
        assert body["queued"] is True and body["session_id"] == sid2
        assert isinstance(body["message_id"], int)
        assert rt2.steer_requested() is True
        assert rt2.pending_snapshot() == ["改用 cosine 学习率"]
        assert rt1.steer_requested() is False and rt1.pending_snapshot() == []
        with app.state.session_factory() as db:
            msg = db.get(GoalChatMessage, body["message_id"])
            assert msg is not None
            assert msg.goal_id == gid and msg.session_id == sid2 and msg.role == "user"
            assert msg.content == "改用 cosine 学习率" and msg.status == "queued"
            assert msg.user_id == _me(client, h_admin1)["id"]
        # 不带 session_id：只影响默认会话
        r = client.post(_steer_url(gid), headers=h_admin1, json={"text": "默认会话插队"})
        assert r.status_code == 200, r.text
        assert r.json()["session_id"] == sid1
        assert rt1.steer_requested() is True and rt1.pending_snapshot() == ["默认会话插队"]
        assert rt2.pending_snapshot() == ["改用 cosine 学习率"]
    finally:
        _drop_rt(("coordinator", gid, sid1))
        _drop_rt(("coordinator", gid, sid2))
        rt1.finish()
        rt2.finish()


# ================================================================ 3) 协调者循环级
def test_steer_mid_stream_interrupts_generation_and_starts_new_round(
    client, h_admin1, app, monkeypatch,
):
    configure_agent(client, h_admin1)
    _p, gid = _goal(client, h_admin1, "协调插队流式中途项目")
    sid = _default_sid(client, h_admin1, gid)
    seen: list[list[dict]] = []
    first_chunk_seen = threading.Event()
    release_first = threading.Event()

    def factory(idx, messages):
        seen.append([dict(m) for m in messages])
        if idx == 0:
            def first():
                yield "text", "第一轮开头"
                first_chunk_seen.set()
                assert release_first.wait(8), "test did not release first stream"
                # 若未被插队打断，会继续输出并正常结束
                yield "text", "第一轮剩余内容应当被丢弃"
                yield _done("第一轮开头第一轮剩余内容应当被丢弃")
            return first()

        def second():
            yield "text", "已按新消息处理"
            yield _done("已按新消息处理")
        return second()

    _fake_stream(monkeypatch, factory)
    with _agents_enabled(app):
        rt, action = _start_turn(app, client, h_admin1, gid, sid, "原始问题")
        assert action == "created"
        assert first_chunk_seen.wait(8), "coordinator did not start streaming"
        try:
            r = client.post(_steer_url(gid, sid), headers=h_admin1, json={"text": "换成 cosine"})
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["ok"] is True and body["steered"] is True and body["active"] is True
            assert body["queued"] is True and body["session_id"] == sid
            assert rt.steer_requested() is True
            release_first.set()
            assert rt.worker_done.wait(10), "coordinator turn did not finish after steer"
        finally:
            release_first.set()

    events = list(rt.events)
    types = _types(events)
    assert "steered" in types and types[-1] == "done", events
    assert "stopped" not in types
    steered_ev = next(e for e in events if e["type"] == "steered")
    assert steered_ev["content"] == "用户新消息打断当前生成，开始新一轮"
    assert steered_ev["round"] == 1
    assert steered_ev["executed_calls"] == 0 and steered_ev["unexecuted_calls"] == 0
    assert steered_ev.get("created_at")
    # 第一轮只产出插队前的部分正文，后续分片被丢弃
    assert any(e["type"] == "text" and e["text"] == "第一轮开头" for e in events)
    assert "应当被丢弃" not in _dumped(events)
    # steered 事件之后才注入新用户消息
    user_events = [e for e in events if e["type"] == "user_message"]
    assert [e["content"] for e in user_events] == ["换成 cosine"]
    assert types.index("user_message") > types.index("steered")
    assert events[-1]["message"]["content"] == "已按新消息处理"
    assert rt.steer_requested() is False

    # 自动发起第二轮 LLM 请求，其 messages 含新用户消息与保留的部分正文
    assert len(seen) == 2
    assert not _has_user(seen[0], "换成 cosine")
    assert _has_user(seen[1], "换成 cosine")
    assistant_idx = max(i for i, m in enumerate(seen[1]) if m.get("role") == "assistant")
    assert seen[1][assistant_idx]["content"] == "第一轮开头"
    assert seen[1][assistant_idx + 1] == {"role": "user", "content": "换成 cosine"}

    # 回合正常 done（不是 stopped）；插队消息 queued → sent
    with app.state.session_factory() as db:
        turn = db.scalar(
            select(ChatTurn).where(
                ChatTurn.kind == "coordinator", ChatTurn.target_id == gid, ChatTurn.session_id == sid,
            ).order_by(ChatTurn.id.desc())
        )
        assert turn is not None and turn.status == "done"
        row = db.scalar(select(GoalChatMessage).where(GoalChatMessage.id == body["message_id"]))
        assert row is not None and row.status == "sent"

    msgs = _wait_messages(client, h_admin1, gid, sid, 3)
    assert [m["role"] for m in msgs] == ["user", "user", "assistant"]
    assert [m["content"] for m in msgs[:2]] == ["原始问题", "换成 cosine"]
    assistant = msgs[-1]
    assert assistant["content"] == "已按新消息处理"
    # 已生成的部分正文保留在同一助手消息的有序片段里，且不含被打断的后续内容
    text_segments = "".join(s["text"] for s in assistant["segments"] if s.get("type") == "text")
    assert text_segments == "第一轮开头已按新消息处理"
    assert "应当被丢弃" not in _dumped(msgs)


def test_plain_queue_does_not_interrupt_stream(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    _p, gid = _goal(client, h_admin1, "协调普通排队不打断项目")
    sid = _default_sid(client, h_admin1, gid)
    seen: list[list[dict]] = []
    first_chunk_seen = threading.Event()
    release_first = threading.Event()

    def factory(idx, messages):
        seen.append([dict(m) for m in messages])
        if idx == 0:
            def first():
                yield "text", "第一段"
                first_chunk_seen.set()
                assert release_first.wait(8), "test did not release first stream"
                yield "text", "第二段"
                yield _done("第一段第二段")
            return first()

        def second():
            yield "text", "已处理补充消息"
            yield _done("已处理补充消息")
        return second()

    _fake_stream(monkeypatch, factory)
    with _agents_enabled(app):
        rt, action = _start_turn(app, client, h_admin1, gid, sid, "原始问题")
        assert action == "created"
        assert first_chunk_seen.wait(8)
        try:
            r = client.post(
                f"/api/v1/goals/{gid}/coordinator/messages/queue?session_id={sid}",
                headers=h_admin1, json={"text": "普通排队"},
            )
            assert r.status_code == 200, r.text
            assert r.json() == {"ok": True, "active": True, "queued": 1}
            assert rt.steer_requested() is False
            release_first.set()
            assert rt.worker_done.wait(10)
        finally:
            release_first.set()

    events = list(rt.events)
    assert "steered" not in _types(events)
    # 第一轮流式完整输出（两段都在 user_message 之前）
    text_events = [(i, e["text"]) for i, e in enumerate(events) if e["type"] == "text"]
    user_idx = next(i for i, e in enumerate(events) if e["type"] == "user_message")
    assert [t for i, t in text_events if i < user_idx] == ["第一段", "第二段"]
    assert [e["content"] for e in events if e["type"] == "user_message"] == ["普通排队"]
    # 第二轮才带上普通排队消息
    assert len(seen) == 2
    assert not _has_user(seen[0], "普通排队")
    assert _has_user(seen[1], "普通排队")
    assert seen[1][-1] == {"role": "user", "content": "普通排队"}
    with app.state.session_factory() as db:
        turn = db.scalar(
            select(ChatTurn).where(
                ChatTurn.kind == "coordinator", ChatTurn.target_id == gid, ChatTurn.session_id == sid,
            ).order_by(ChatTurn.id.desc())
        )
        assert turn is not None and turn.status == "done"
        row = db.scalar(select(GoalChatMessage).where(
            GoalChatMessage.goal_id == gid, GoalChatMessage.content == "普通排队",
        ))
        assert row is not None and row.status == "sent"


def test_steer_during_tool_round_skips_remaining_tools(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    _p, gid = _goal(client, h_admin1, "协调插队工具轮项目")
    sid = _default_sid(client, h_admin1, gid)
    seen: list[list[dict]] = []
    executed: list[dict] = []
    first_tool_started = threading.Event()
    release_tool = threading.Event()

    def fake_execute(db, user, goal_id, name, args, **kwargs):
        executed.append({"name": name, "args": dict(args or {})})
        if len(executed) == 1:
            first_tool_started.set()
            assert release_tool.wait(8), "test did not release first tool"
            return True, "第一条结果", ""
        return True, "第二条结果", ""

    monkeypatch.setattr(coordinator_tools, "execute", fake_execute)

    def factory(idx, messages):
        seen.append([dict(m) for m in messages])
        if idx == 0:
            def first():
                yield "text", "先跑两个工具"
                yield _done("先跑两个工具", tool_calls=[
                    _tc("tc-1", "read_project_config", {"purpose": "第一条"}),
                    _tc("tc-2", "read_project_config", {"purpose": "第二条"}),
                ])
            return first()

        def second():
            yield "text", "已改为执行新指令"
            yield _done("已改为执行新指令")
        return second()

    _fake_stream(monkeypatch, factory)
    with _agents_enabled(app):
        rt, action = _start_turn(app, client, h_admin1, gid, sid, "先检查项目")
        assert action == "created"
        assert first_tool_started.wait(8), "first tool did not start"
        try:
            r = client.post(_steer_url(gid, sid), headers=h_admin1, json={"text": "别跑第二个命令"})
            assert r.status_code == 200, r.text
            steer_message_id = r.json()["message_id"]
            release_tool.set()
            assert rt.worker_done.wait(10), "coordinator turn did not finish after tool steer"
        finally:
            release_tool.set()

    # 只执行了第一个工具
    assert len(executed) == 1 and executed[0]["args"].get("purpose") == "第一条"
    events = list(rt.events)
    types = _types(events)
    assert "steered" in types and "stopped" not in types and types[-1] == "done"
    tool_calls = [e for e in events if e["type"] == "tool_call"]
    assert [e["id"] for e in tool_calls] == ["tc-1"]
    tool_results = [e for e in events if e["type"] == "tool_result"]
    assert [e["id"] for e in tool_results] == ["tc-1", "tc-2"]
    assert tool_results[0]["ok"] is True and "第一条结果" in tool_results[0]["summary"]
    assert tool_results[1]["ok"] is False and tool_results[1].get("skipped") is True
    assert "已被用户新消息打断，未执行" in tool_results[1]["output"]
    steered_ev = next(e for e in events if e["type"] == "steered")
    assert steered_ev["executed_calls"] == 1 and steered_ev["unexecuted_calls"] == 1
    assert steered_ev["round"] == 1
    assert "本轮 2 个工具调用已完成 1 个，其余未执行" in steered_ev["content"]
    assert [e["content"] for e in events if e["type"] == "user_message"] == ["别跑第二个命令"]

    # 下一轮请求 messages 合法（无悬空 tool_call）且带新用户消息与占位 tool 结果
    assert len(seen) == 2
    next_msgs = seen[1]
    _valid_tool_sequence(next_msgs)
    assistant_calls = next(m for m in next_msgs if m.get("role") == "assistant" and m.get("tool_calls"))
    assert [tc["id"] for tc in assistant_calls["tool_calls"]] == ["tc-1", "tc-2"]
    tool_msgs = [m for m in next_msgs if m.get("role") == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["tc-1", "tc-2"]
    assert "第一条结果" in tool_msgs[0]["content"]
    assert "已被用户新消息打断，未执行" in tool_msgs[1]["content"]
    assert _has_user(next_msgs, "别跑第二个命令")

    with app.state.session_factory() as db:
        turn = db.scalar(
            select(ChatTurn).where(
                ChatTurn.kind == "coordinator", ChatTurn.target_id == gid, ChatTurn.session_id == sid,
            ).order_by(ChatTurn.id.desc())
        )
        assert turn is not None and turn.status == "done"
        row = db.get(GoalChatMessage, steer_message_id)
        assert row is not None and row.status == "sent" and row.content == "别跑第二个命令"

    msgs = _wait_messages(client, h_admin1, gid, sid, 3)
    assert msgs[-1]["content"] == "已改为执行新指令"
    assert "应当被丢弃" not in _dumped(msgs)
    tool_segments = {s["id"]: s for s in msgs[-1]["segments"] if s.get("type") == "tool"}
    assert tool_segments["tc-1"]["ok"] is True
    assert tool_segments["tc-2"]["ok"] is False
    assert "已被用户新消息打断，未执行" in tool_segments["tc-2"]["summary"]


def test_steer_after_stream_done_skips_all_tools_and_continues(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    _p, gid = _goal(client, h_admin1, "协调插队流式结束后项目")
    sid = _default_sid(client, h_admin1, gid)
    seen: list[list[dict]] = []
    executed: list[dict] = []
    holder: dict = {}

    def fake_execute(db, user, goal_id, name, args, **kwargs):  # pragma: no cover - 不应被调用
        executed.append(name)
        return True, "不应执行", ""

    monkeypatch.setattr(coordinator_tools, "execute", fake_execute)

    def factory(idx, messages):
        seen.append([dict(m) for m in messages])
        if idx == 0:
            def first():
                yield "text", "准备执行工具"
                yield _done("准备执行工具", tool_calls=[
                    _tc("tc-a", "read_project_config", {"purpose": "不该执行"}),
                ])
                # 生成器在 done 之后、迭代结束前入队并置插队标记：模拟收尾瞬间到达的插队
                holder["rt"].enqueue("先别跑工具")
                holder["rt"].request_steer()
            return first()

        def second():
            yield "text", "收到新消息，直接回答"
            yield _done("收到新消息，直接回答")
        return second()

    _fake_stream(monkeypatch, factory)
    with _agents_enabled(app):
        rt, action = _start_turn(app, client, h_admin1, gid, sid, "跑个工具")
        assert action == "created"
        holder["rt"] = rt
        assert rt.worker_done.wait(10), "coordinator turn did not finish"

    assert executed == []
    events = list(rt.events)
    types = _types(events)
    assert "steered" in types and "stopped" not in types and types[-1] == "done"
    assert not any(e["type"] == "tool_call" for e in events)
    assert not any(e["type"] == "tool_result" for e in events)
    assert [e["content"] for e in events if e["type"] == "user_message"] == ["先别跑工具"]
    assert len(seen) == 2
    assert _has_user(seen[1], "先别跑工具")
    _valid_tool_sequence(seen[1])
    # 第一轮 assistant 未写入 tool_calls，无需占位结果
    assert not any(m.get("role") == "assistant" and m.get("tool_calls") for m in seen[1][-4:])
    with app.state.session_factory() as db:
        turn = db.scalar(
            select(ChatTurn).where(
                ChatTurn.kind == "coordinator", ChatTurn.target_id == gid, ChatTurn.session_id == sid,
            ).order_by(ChatTurn.id.desc())
        )
        assert turn is not None and turn.status == "done"


def test_stop_takes_priority_over_steer(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    _p, gid = _goal(client, h_admin1, "协调停止优先项目")
    sid = _default_sid(client, h_admin1, gid)
    seen: list[list[dict]] = []
    first_chunk_seen = threading.Event()
    release_first = threading.Event()

    def factory(idx, messages):
        seen.append([dict(m) for m in messages])

        def first():
            yield "text", "生成中的内容"
            first_chunk_seen.set()
            assert release_first.wait(8)
            yield "text", "后续"
            yield _done("生成中的内容后续")
        return first()

    _fake_stream(monkeypatch, factory)
    with _agents_enabled(app):
        rt, action = _start_turn(app, client, h_admin1, gid, sid, "开始生成")
        assert action == "created"
        assert first_chunk_seen.wait(8)
        try:
            # 同一轮里先插队再停止：停止优先
            r = client.post(_steer_url(gid, sid), headers=h_admin1, json={"text": "插队消息"})
            assert r.status_code == 200 and r.json()["steered"] is True
            r = client.post(
                f"/api/v1/goals/{gid}/coordinator/stop?session_id={sid}", headers=h_admin1,
                json={"reason_code": "manual", "reason_label": "手动停止", "note": "先停下"},
            )
            assert r.status_code == 200, r.text
            assert r.json()["active"] is True
            assert rt.stop_requested() is True
            release_first.set()
            assert rt.worker_done.wait(10)
        finally:
            release_first.set()

    events = list(rt.events)
    types = _types(events)
    assert "stopped" in types and "steered" not in types
    assert types[-1] == "done"
    stopped_ev = next(e for e in events if e["type"] == "stopped")
    assert stopped_ev["reason_code"] == "manual" and stopped_ev["reason_label"] == "手动停止"
    assert "生成中的内容" in events[-1]["message"]["content"]
    assert "本轮已停止" in events[-1]["message"]["content"]
    # 不再发起第二轮模型请求
    assert len(seen) == 1
    with app.state.session_factory() as db:
        turn = db.scalar(
            select(ChatTurn).where(
                ChatTurn.kind == "coordinator", ChatTurn.target_id == gid, ChatTurn.session_id == sid,
            ).order_by(ChatTurn.id.desc())
        )
        assert turn is not None and turn.status == "stopped"
        row = db.scalar(select(GoalChatMessage).where(
            GoalChatMessage.goal_id == gid, GoalChatMessage.content == "插队消息",
        ))
        # 停止时按现有行为取走并保留排队消息（作为用户消息保留，不再自动继续）
        assert row is not None and row.status == "sent"


def test_cancelled_steer_message_does_not_interrupt(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    _p, gid = _goal(client, h_admin1, "协调插队撤回项目")
    sid = _default_sid(client, h_admin1, gid)
    seen: list[list[dict]] = []
    first_chunk_seen = threading.Event()
    release_first = threading.Event()

    def factory(idx, messages):
        seen.append([dict(m) for m in messages])

        def first():
            yield "text", "第一段"
            first_chunk_seen.set()
            assert release_first.wait(8)
            yield "text", "第二段"
            yield _done("第一段第二段")
        return first()

    _fake_stream(monkeypatch, factory)
    with _agents_enabled(app):
        rt, action = _start_turn(app, client, h_admin1, gid, sid, "原始问题")
        assert action == "created"
        assert first_chunk_seen.wait(8)
        try:
            r = client.post(_steer_url(gid, sid), headers=h_admin1, json={"text": "要撤回的插队"})
            assert r.status_code == 200, r.text
            msg_id = r.json()["message_id"]
            assert rt.steer_requested() is True and rt.pending_snapshot() == ["要撤回的插队"]
            r = client.delete(
                f"/api/v1/goals/{gid}/coordinator/messages/{msg_id}/queue?session_id={sid}",
                headers=h_admin1,
            )
            assert r.status_code == 200, r.text
            assert r.json()["cancelled"] is True
            assert rt.pending_snapshot() == []
            release_first.set()
            assert rt.worker_done.wait(10)
        finally:
            release_first.set()

    events = list(rt.events)
    assert "steered" not in _types(events)
    assert "stopped" not in _types(events)
    # 未被打断：第一轮完整输出并正常结束，没有第二轮请求
    assert [e["text"] for e in events if e["type"] == "text"] == ["第一段", "第二段"]
    assert len(seen) == 1
    assert events[-1]["type"] == "done"
    assert events[-1]["message"]["content"] == "第一段第二段"
    assert rt.steer_requested() is False
    with app.state.session_factory() as db:
        assert db.get(GoalChatMessage, msg_id).status == "cancelled"
        turn = db.scalar(
            select(ChatTurn).where(
                ChatTurn.kind == "coordinator", ChatTurn.target_id == gid, ChatTurn.session_id == sid,
            ).order_by(ChatTurn.id.desc())
        )
        assert turn is not None and turn.status == "done"


def test_leftover_steer_flag_does_not_affect_new_turn(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    _p, gid = _goal(client, h_admin1, "协调残留插队标记项目")
    sid = _default_sid(client, h_admin1, gid)
    seen: list[list[dict]] = []

    def factory(idx, messages):
        seen.append([dict(m) for m in messages])

        def first():
            yield "text", "正常完成"
            yield _done("正常完成")
        return first()

    _fake_stream(monkeypatch, factory)
    with _agents_enabled(app):
        rt, action = _start_turn(app, client, h_admin1, gid, sid, "你好")
        assert action == "created"
        # 运行前残留的插队标记（无排队消息）：轮首清掉，不影响本回合
        rt.request_steer()
        assert rt.worker_done.wait(10)
    events = list(rt.events)
    assert "steered" not in _types(events)
    assert len(seen) == 1
    assert events[-1]["type"] == "done"
    assert events[-1]["message"]["content"] == "正常完成"
    assert rt.steer_requested() is False
