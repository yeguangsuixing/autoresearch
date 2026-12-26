"""目标协调者多会话：会话 CRUD、消息/上下文隔离、并发回合、平台事件归属、旧数据兼容、按会话摘要。"""

import json
import threading
import time
from contextlib import contextmanager

import httpx
from sqlalchemy import select

from app.db.base import local_str, utcnow
from app.models import (
    ChatHistorySummary,
    ChatTurn,
    ChatTurnEvent,
    CoordinatorNotice,
    Goal,
    GoalChatMessage,
)
from app.services import agent, chat_runtime, chat_turns, coordinator, history_compaction, notices
from tests.conftest import configure_agent, create_goal, create_project, template_summary
from tests.test_agent_llm import _parse_sse, _sse_response, _sse_text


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


def _me(client, headers):
    r = client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _goal(client, headers, name):
    p = create_project(client, headers, name=name)
    g = create_goal(client, headers, p["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    assert client.post(f"/api/v1/goals/{g['id']}/start", headers=headers).status_code == 200
    return g["id"]


def _sessions(client, headers, gid):
    r = client.get(f"/api/v1/goals/{gid}/coordinator/sessions", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _default_sid(client, headers, gid):
    sessions = _sessions(client, headers, gid)["sessions"]
    return next(s["id"] for s in sessions if s["is_default"])


def _create_session(client, headers, gid, title=None):
    r = client.post(f"/api/v1/goals/{gid}/coordinator/sessions", headers=headers, json={"title": title or ""})
    assert r.status_code == 200, r.text
    return r.json()["session"]


def _post_stream(client, headers, gid, text, session_id=None):
    url = f"/api/v1/goals/{gid}/coordinator/messages/stream"
    if session_id is not None:
        url += f"?session_id={session_id}"
    r = client.post(url, headers=headers, json={"text": text})
    assert r.status_code == 200, r.text
    return _parse_sse(r.text)


def _messages(client, headers, gid, session_id=None):
    url = f"/api/v1/goals/{gid}/coordinator/messages"
    if session_id is not None:
        url += f"?session_id={session_id}"
    r = client.get(url, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _wait_messages(client, headers, gid, session_id, count, timeout=8.0):
    deadline = time.time() + timeout
    msgs = []
    while time.time() < deadline:
        msgs = _messages(client, headers, gid, session_id)["messages"]
        if len(msgs) == count and all(m.get("id") for m in msgs):
            return msgs
        time.sleep(0.03)
    raise AssertionError(f"messages not saved (session={session_id}): {msgs}")


def _sse_chat(text):
    body = {
        "id": "c", "object": "chat.completion", "model": "m",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
    }
    return httpx.Response(200, json=body)


def _history_rows(app, gid, session_id):
    with app.state.session_factory() as db:
        return list(db.scalars(
            select(GoalChatMessage).where(
                GoalChatMessage.goal_id == gid, GoalChatMessage.session_id == session_id
            ).order_by(GoalChatMessage.id)
        ).all())


# ---------- 会话 CRUD ----------
def test_sessions_crud_list_sort_and_fields(client, h_admin1, h_admin2):
    configure_agent(client, h_admin1)
    gid = _goal(client, h_admin1, "会话CRUD")
    data = _sessions(client, h_admin1, gid)
    assert len(data["sessions"]) == 1
    default = data["sessions"][0]
    assert default["is_default"] is True and default["title"] == "主会话"
    assert default["message_count"] == 0 and default["last_message_preview"] == ""
    assert default["generating"] is False and default["created_at"] and default["updated_at"] and default["last_message_at"]
    assert data["active"] == {str(default["id"]): False}

    s2 = _create_session(client, h_admin1, gid)
    assert s2["title"] == "会话 2" and s2["is_default"] is False
    s3 = _create_session(client, h_admin1, gid, "  实验方向  ")
    assert s3["title"] == "实验方向"
    s4 = _create_session(client, h_admin1, gid, "   ")
    assert s4["title"] == "会话 4"

    # 改名：去首尾空白；空标题 422；过长 422；不存在/越权 404
    r = client.patch(f"/api/v1/goals/{gid}/coordinator/sessions/{s2['id']}", headers=h_admin1, json={"title": " 改名 "})
    assert r.status_code == 200, r.text
    assert r.json()["session"]["title"] == "改名"
    assert client.patch(
        f"/api/v1/goals/{gid}/coordinator/sessions/{s2['id']}", headers=h_admin1, json={"title": "   "}
    ).status_code == 422
    assert client.patch(
        f"/api/v1/goals/{gid}/coordinator/sessions/{s2['id']}", headers=h_admin1, json={"title": "字" * 121}
    ).status_code == 422
    assert client.patch(
        f"/api/v1/goals/{gid}/coordinator/sessions/999999", headers=h_admin1, json={"title": "x"}
    ).status_code == 404
    assert client.patch(
        f"/api/v1/goals/{gid}/coordinator/sessions/{s2['id']}", headers=h_admin2, json={"title": "x"}
    ).status_code in (403, 404)

    # 排序：默认会话在前，其余按 updated_at desc, id desc
    with client.app.state.session_factory() as db:
        from app.models import GoalChatSession

        rows = {row.id: row for row in db.scalars(select(GoalChatSession).where(GoalChatSession.goal_id == gid)).all()}
        rows[s2["id"]].updated_at = utcnow()
        rows[s3["id"]].updated_at = rows[s2["id"]].updated_at.replace(year=2020)
        rows[s4["id"]].updated_at = rows[s2["id"]].updated_at.replace(year=2021)
        db.commit()
    ordered = [s["id"] for s in _sessions(client, h_admin1, gid)["sessions"]]
    assert ordered[0] == default["id"]
    assert ordered[1:] == [s2["id"], s4["id"], s3["id"]]

    # 删除：默认会话 409；非默认会话删除并级联清理本会话消息/轮次/摘要
    with client.app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        db.add(GoalChatMessage(firm_id=goal.firm_id, goal_id=gid, user_id=goal.project.owner_id,
                               role="user", content="B 的消息", session_id=s2["id"]))
        db.add(GoalChatMessage(firm_id=goal.firm_id, goal_id=gid, user_id=goal.project.owner_id,
                               role="user", content="默认的消息"))
        turn = ChatTurn(firm_id=goal.firm_id, kind="coordinator", target_id=gid, session_id=s2["id"],
                        status="done", user_text="B", user_message_id=None)
        db.add(turn)
        db.flush()
        db.add(ChatTurnEvent(turn_id=turn.id, seq=1, type="done", data={}))
        db.add(ChatHistorySummary(firm_id=goal.firm_id, scope_type=f"coordinator:{s2['id']}",
                                  scope_id=gid, summary="B 摘要", covered_id=1))
        db.commit()
        turn_id = turn.id
    assert client.delete(
        f"/api/v1/goals/{gid}/coordinator/sessions/{default['id']}", headers=h_admin1
    ).status_code == 409
    r = client.delete(f"/api/v1/goals/{gid}/coordinator/sessions/{s2['id']}", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "cascade": True}
    assert s2["id"] not in [s["id"] for s in _sessions(client, h_admin1, gid)["sessions"]]
    with client.app.state.session_factory() as db:
        assert db.get(ChatTurn, turn_id) is None
        assert db.scalar(select(ChatTurnEvent).where(ChatTurnEvent.turn_id == turn_id)) is None
        assert db.scalar(select(ChatHistorySummary).where(
            ChatHistorySummary.scope_type == f"coordinator:{s2['id']}")) is None
        assert db.scalar(select(GoalChatMessage).where(GoalChatMessage.session_id == s2["id"])) is None
        assert db.scalar(select(GoalChatMessage).where(GoalChatMessage.goal_id == gid,
                                                      GoalChatMessage.content == "默认的消息")) is not None
    assert client.delete(
        f"/api/v1/goals/{gid}/coordinator/sessions/{s2['id']}", headers=h_admin1
    ).status_code == 404


# ---------- 消息与上下文隔离 ----------
def test_sessions_messages_and_context_isolated(client, h_admin1, app):
    configure_agent(client, h_admin1)
    gid = _goal(client, h_admin1, "会话隔离")
    sid_a = _default_sid(client, h_admin1, gid)
    sid_b = _create_session(client, h_admin1, gid, "B 会话")["id"]
    calls = []

    def handler(request):
        body = json.loads(request.content)
        last = next(m["content"] for m in reversed(body["messages"]) if m["role"] == "user")
        calls.append((last, body))
        return _sse_response(*_sse_text("答复:" + last))

    with _roles_on(app, handler):
        _post_stream(client, h_admin1, gid, "A专属问题", sid_a)
        _wait_messages(client, h_admin1, gid, sid_a, 2)
        _post_stream(client, h_admin1, gid, "B专属问题", sid_b)
        _wait_messages(client, h_admin1, gid, sid_b, 2)
        _post_stream(client, h_admin1, gid, "A后续问题", sid_a)
        _wait_messages(client, h_admin1, gid, sid_a, 4)

    ma = _messages(client, h_admin1, gid, sid_a)["messages"]
    mb = _messages(client, h_admin1, gid, sid_b)["messages"]
    assert [m["content"] for m in ma] == ["A专属问题", "答复:A专属问题", "A后续问题", "答复:A后续问题"]
    assert [m["content"] for m in mb] == ["B专属问题", "答复:B专属问题"]
    assert _messages(client, h_admin1, gid)["messages"] == ma  # 缺省 = 默认会话
    assert ma[0]["id"] and mb[0]["id"]

    by_text = dict(calls)
    b_prompt = json.dumps(by_text["B专属问题"], ensure_ascii=False)
    assert "A专属问题" not in b_prompt and "答复:A专属问题" not in b_prompt
    a2_prompt = json.dumps(by_text["A后续问题"], ensure_ascii=False)
    assert "A专属问题" in a2_prompt and "答复:A专属问题" in a2_prompt
    assert "B专属问题" not in a2_prompt and "答复:B专属问题" not in a2_prompt

    # 会话 DTO 字段：消息数、最后消息预览、生成状态
    sessions = {s["id"]: s for s in _sessions(client, h_admin1, gid)["sessions"]}
    assert sessions[sid_a]["message_count"] == 4
    assert sessions[sid_a]["last_message_preview"] == "答复:A后续问题"
    assert sessions[sid_b]["message_count"] == 2
    assert sessions[sid_b]["last_message_preview"] == "答复:B专属问题"


def test_legacy_null_messages_belong_to_default_session(client, h_admin1, app):
    configure_agent(client, h_admin1)
    gid = _goal(client, h_admin1, "旧数据归属")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        db.add_all([
            GoalChatMessage(firm_id=goal.firm_id, goal_id=gid, user_id=goal.project.owner_id,
                            role="user", content="旧数据问题"),
            GoalChatMessage(firm_id=goal.firm_id, goal_id=gid, user_id=goal.project.owner_id,
                            role="assistant", content="旧数据回答"),
        ])
        db.commit()
    sid_default = _default_sid(client, h_admin1, gid)
    sid_b = _create_session(client, h_admin1, gid, "B")["id"]
    assert [m["content"] for m in _messages(client, h_admin1, gid)["messages"]] == ["旧数据问题", "旧数据回答"]
    assert [m["content"] for m in _messages(client, h_admin1, gid, sid_default)["messages"]] == [
        "旧数据问题", "旧数据回答",
    ]
    assert _messages(client, h_admin1, gid, sid_b)["messages"] == []
    assert _messages(client, h_admin1, gid, sid_b)["notices"] == []

    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        return _sse_response(*_sse_text("好的"))

    with _roles_on(app, handler):
        _post_stream(client, h_admin1, gid, "B新问题", sid_b)
        _wait_messages(client, h_admin1, gid, sid_b, 2)
    b_prompt = json.dumps(calls[0], ensure_ascii=False)
    assert "旧数据问题" not in b_prompt and "旧数据回答" not in b_prompt
    with app.state.session_factory() as db:
        new_msg = db.scalar(select(GoalChatMessage).where(GoalChatMessage.goal_id == gid,
                                                          GoalChatMessage.content == "B新问题"))
        assert new_msg.session_id == sid_b  # 新消息一律写具体 session_id


# ---------- 并发 / 停止 / 删除运行中 ----------
def test_two_sessions_run_concurrently_and_delete_running_409(client, h_admin1, app):
    configure_agent(client, h_admin1)
    gid = _goal(client, h_admin1, "并发会话")
    sid_a = _default_sid(client, h_admin1, gid)
    sid_b = _create_session(client, h_admin1, gid, "B")["id"]
    gate_a, release_a = threading.Event(), threading.Event()
    gate_b, release_b = threading.Event(), threading.Event()

    def handler(request):
        body = json.loads(request.content)
        last = next(m["content"] for m in reversed(body["messages"]) if m["role"] == "user")
        if last == "阻塞A":
            gate_a.set()
            assert release_a.wait(5)
        elif last == "阻塞B":
            gate_b.set()
            assert release_b.wait(5)
        return _sse_response(*_sse_text("答复:" + last))

    out = {}
    with _roles_on(app, handler):
        def send(key, text, sid):
            out[key] = _post_stream(client, h_admin1, gid, text, sid)

        ta = threading.Thread(target=send, args=("a", "阻塞A", sid_a))
        tb = threading.Thread(target=send, args=("b", "阻塞B", sid_b))
        ta.start()
        assert gate_a.wait(4)
        tb.start()
        assert gate_b.wait(4)
        assert chat_runtime.hub.is_active(("coordinator", gid, sid_a))
        assert chat_runtime.hub.is_active(("coordinator", gid, sid_b))
        keys = set(chat_runtime.hub.active_keys())
        assert ("coordinator", gid, sid_a) in keys and ("coordinator", gid, sid_b) in keys
        gen = {s["id"]: s["generating"] for s in _sessions(client, h_admin1, gid)["sessions"]}
        assert gen[sid_a] is True and gen[sid_b] is True
        assert _messages(client, h_admin1, gid, sid_a)["generating"] is True
        assert _messages(client, h_admin1, gid, sid_b)["generating"] is True
        assert client.delete(
            f"/api/v1/goals/{gid}/coordinator/sessions/{sid_b}", headers=h_admin1
        ).status_code == 409
        assert client.delete(
            f"/api/v1/goals/{gid}/coordinator/sessions/{sid_a}", headers=h_admin1
        ).status_code == 409
        release_a.set()
        release_b.set()
        ta.join(8)
        tb.join(8)
        assert out["a"][-1]["type"] == "done" and out["b"][-1]["type"] == "done"
    assert [m["content"] for m in _wait_messages(client, h_admin1, gid, sid_a, 2)] == ["阻塞A", "答复:阻塞A"]
    assert [m["content"] for m in _wait_messages(client, h_admin1, gid, sid_b, 2)] == ["阻塞B", "答复:阻塞B"]
    assert _messages(client, h_admin1, gid, sid_a)["generating"] is False
    assert _sessions(client, h_admin1, gid)["active"] == {str(sid_a): False, str(sid_b): False}


def test_stop_is_per_session(client, h_admin1, app):
    configure_agent(client, h_admin1)
    gid = _goal(client, h_admin1, "按会话停止")
    sid_a = _default_sid(client, h_admin1, gid)
    sid_b = _create_session(client, h_admin1, gid, "B")["id"]
    gate, release = threading.Event(), threading.Event()

    def handler(request):
        gate.set()
        assert release.wait(5)
        return _sse_response(*_sse_text("前半段"))

    out = {}
    with _roles_on(app, handler):
        def send():
            out["events"] = _post_stream(client, h_admin1, gid, "开始", sid_a)

        t = threading.Thread(target=send)
        t.start()
        assert gate.wait(4)
        r = client.post(f"/api/v1/goals/{gid}/coordinator/stop?session_id={sid_b}",
                        headers=h_admin1, json={"reason_code": "manual", "reason_label": "B无回合"})
        assert r.status_code == 200 and r.json()["active"] is False
        r = client.post(f"/api/v1/goals/{gid}/coordinator/stop?session_id={sid_a}",
                        headers=h_admin1, json={"reason_code": "manual", "reason_label": "只停A", "note": "核对日志"})
        assert r.status_code == 200 and r.json()["active"] is True
        release.set()
        t.join(8)
    assert out["events"][-1]["type"] == "done"
    msgs_a = _wait_messages(client, h_admin1, gid, sid_a, 2)
    assert msgs_a[-1]["role"] == "assistant" and "本轮已停止：只停A" in msgs_a[-1]["content"]
    assert _messages(client, h_admin1, gid, sid_b)["messages"] == []


# ---------- 平台事件只投递默认会话 ----------
def test_platform_notice_only_delivered_to_default_session(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    gid = _goal(client, h_admin1, "事件默认会话")
    sid_default = _default_sid(client, h_admin1, gid)
    sid_b = _create_session(client, h_admin1, gid, "B")["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        db.execute(Goal.__table__.update().where(Goal.id == gid).values(state="研究中"))
        db.add(CoordinatorNotice(goal_id=gid, firm_id=goal.firm_id,
                                 text="实验 #1 · 已完成 · 远端状态 正常", state="排队中"))
        db.commit()
    jobs = []
    monkeypatch.setattr(agent, "sim_agent_ready", lambda *a: True)
    monkeypatch.setattr(chat_runtime, "coordinator_initial_params",
                        lambda goal_id, text, *a, **k: {"text": text, "tokens": []})
    monkeypatch.setattr(
        chat_runtime.hub, "submit_or_enqueue",
        lambda key, fn, ctx, init: (jobs.append((key, ctx, init())), "created"),
    )
    notices.deliver(app.state)
    assert len(jobs) == 1
    key, ctx, params = jobs[0]
    assert key == ("coordinator", gid, sid_default)
    assert ctx["session_id"] == sid_default
    assert "实验 #1 · 已完成" in params["text"]
    # 默认会话能看到事件收件箱；其它会话不展示
    default_data = _messages(client, h_admin1, gid)
    assert any(n["text"].startswith("实验 #1 · 已完成") for n in default_data["notices"])
    b_data = _messages(client, h_admin1, gid, sid_b)
    assert b_data["notices"] == [] and b_data["notice_pending"] == 0 and b_data["notice_processing"] == 0


# ---------- 摘要按会话独立 ----------
def _seed_coord(app, gid, items, session_id=None):
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        for role, content in items:
            db.add(GoalChatMessage(
                firm_id=goal.firm_id, goal_id=gid, user_id=goal.project.owner_id,
                role=role, content=content, tools=[], session_id=session_id,
            ))
        db.commit()


def _long_pairs(n, tag):
    items = []
    for i in range(n):
        items.append(("user", f"{tag}{i}轮：" + "甲乙丙丁" * 20))
        items.append(("assistant", f"{tag}{i}回复：" + "戊己庚辛" * 20))
    return items


def test_summary_and_compact_isolated_per_session(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512, compact_keep_messages=4)
    gid = _goal(client, h_admin1, "摘要隔离")
    sid_default = _default_sid(client, h_admin1, gid)
    sid_b = _create_session(client, h_admin1, gid, "B")["id"]
    _seed_coord(app, gid, _long_pairs(16, "默认标记"), session_id=None)  # 旧数据归默认会话
    _seed_coord(app, gid, _long_pairs(16, "B标记"), session_id=sid_b)
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        prompt = json.dumps(body, ensure_ascii=False)
        body_text = "摘要-默认" if "默认标记" in prompt else ("摘要-B" if "B标记" in prompt else "摘要-未知")
        return _sse_chat(template_summary(body_text))

    app.state.llm_transport = httpx.MockTransport(handler)
    app.state.settings.llm_agents_enabled = True
    try:
        r = client.post(f"/api/v1/goals/{gid}/coordinator/compact", headers=h_admin1, json={})
        assert r.status_code == 200, r.text
        assert "摘要-默认" in r.json()["compression"]["summary"]
        r = client.post(f"/api/v1/goals/{gid}/coordinator/compact?session_id={sid_b}", headers=h_admin1, json={})
        assert r.status_code == 200, r.text
        assert "摘要-B" in r.json()["compression"]["summary"]
        assert len(calls) == 2
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None

    s_default = client.get(f"/api/v1/goals/{gid}/coordinator/summary", headers=h_admin1).json()
    s_default2 = client.get(
        f"/api/v1/goals/{gid}/coordinator/summary?session_id={sid_default}", headers=h_admin1
    ).json()
    s_b = client.get(
        f"/api/v1/goals/{gid}/coordinator/summary?session_id={sid_b}", headers=h_admin1
    ).json()
    assert s_default["has_summary"] is True and "摘要-默认" in s_default["summary"]
    assert "摘要-B" not in s_default["summary"]
    assert s_default2["summary"] == s_default["summary"]
    assert s_b["has_summary"] is True and "摘要-B" in s_b["summary"]
    assert "摘要-默认" not in s_b["summary"]

    with app.state.session_factory() as db:
        rows = list(db.scalars(select(ChatHistorySummary).where(ChatHistorySummary.scope_id == gid)).all())
        scopes = {row.scope_type: row for row in rows}
        assert "coordinator" in scopes and "摘要-默认" in scopes["coordinator"].summary
        assert f"coordinator:{sid_b}" in scopes and "摘要-B" in scopes[f"coordinator:{sid_b}"].summary

    # 旧摘要（scope_type=coordinator, scope_id=goal_id）仍归默认会话命中，其它会话为空
    gid2 = _goal(client, h_admin1, "旧摘要归属")
    with app.state.session_factory() as db:
        goal2 = db.get(Goal, gid2)
        db.add(ChatHistorySummary(firm_id=goal2.firm_id, scope_type="coordinator", scope_id=gid2,
                                  summary="旧版摘要", covered_id=1))
        db.commit()
    sid_b2 = _create_session(client, h_admin1, gid2, "B2")["id"]
    legacy = client.get(f"/api/v1/goals/{gid2}/coordinator/summary", headers=h_admin1).json()
    assert legacy["has_summary"] is True and legacy["summary"] == "旧版摘要"
    assert client.get(
        f"/api/v1/goals/{gid2}/coordinator/summary?session_id={sid_b2}", headers=h_admin1
    ).json()["has_summary"] is False


# ---------- edit-resend / export 按会话 ----------
def test_edit_resend_and_export_scoped_by_session(client, h_admin1, app):
    configure_agent(client, h_admin1)
    gid = _goal(client, h_admin1, "编辑导出会话")
    sid_a = _default_sid(client, h_admin1, gid)
    sid_b = _create_session(client, h_admin1, gid, "B")["id"]

    def handler(request):
        body = json.loads(request.content)
        last = next(m["content"] for m in reversed(body["messages"]) if m["role"] == "user")
        return _sse_response(*_sse_text("答复:" + last))

    with _roles_on(app, handler):
        _post_stream(client, h_admin1, gid, "A机密问题", sid_a)
        _wait_messages(client, h_admin1, gid, sid_a, 2)
        _post_stream(client, h_admin1, gid, "B机密问题", sid_b)
        _wait_messages(client, h_admin1, gid, sid_b, 2)

    a_msgs = _messages(client, h_admin1, gid, sid_a)["messages"]
    a_user_id = a_msgs[0]["id"]
    # 消息不属于指定会话 → 404
    r = client.post(
        f"/api/v1/goals/{gid}/coordinator/messages/{a_user_id}/edit-resend?session_id={sid_b}",
        headers=h_admin1, json={"text": "错会话编辑"},
    )
    assert r.status_code == 404
    # 本会话编辑重发只影响本会话
    with _roles_on(app, handler):
        r = client.post(
            f"/api/v1/goals/{gid}/coordinator/messages/{a_user_id}/edit-resend",
            headers=h_admin1, json={"text": "A修改后问题"},
        )
        assert r.status_code == 200, r.text
        assert _parse_sse(r.text)[-1]["type"] == "done"
        _wait_messages(client, h_admin1, gid, sid_a, 2)
    assert [m["content"] for m in _messages(client, h_admin1, gid, sid_a)["messages"]] == [
        "A修改后问题", "答复:A修改后问题",
    ]
    assert [m["content"] for m in _messages(client, h_admin1, gid, sid_b)["messages"]] == [
        "B机密问题", "答复:B机密问题",
    ]

    exp_a = client.get(f"/api/v1/goals/{gid}/coordinator/export", headers=h_admin1).json()
    exp_b = client.get(
        f"/api/v1/goals/{gid}/coordinator/export?session_id={sid_b}", headers=h_admin1
    ).json()
    assert "A修改后问题" in exp_a["content"] and "B机密问题" not in exp_a["content"]
    assert "B机密问题" in exp_b["content"] and "A修改后问题" not in exp_b["content"]
    assert exp_a["message_count"] == 2 and exp_b["message_count"] == 2
    assert "- 会话：" not in exp_a["content"] and "- 会话：B" in exp_b["content"]


# ---------- 重启续跑按会话 ----------
def test_resume_uses_turn_session_and_legacy_turn_goes_default(client, h_admin1, app):
    configure_agent(client, h_admin1)
    gid = _goal(client, h_admin1, "续跑会话")
    sid_default = _default_sid(client, h_admin1, gid)
    sid_b = _create_session(client, h_admin1, gid, "B")["id"]
    user_id = _me(client, h_admin1)["id"]
    with app.state.session_factory() as db:
        # 旧数据轮次（session_id=NULL）→ 默认会话
        legacy_turn = chat_turns.start_turn(app.state.session_factory, "coordinator", gid, user_id, "旧轮次续跑")
        chat_turns.append_event(app.state.session_factory, legacy_turn.id, {
            "type": "text", "text": "旧轮次片段", "created_at": local_str(utcnow()),
        })
        # B 会话轮次
        b_turn = chat_turns.start_turn(
            app.state.session_factory, "coordinator", gid, user_id, "B会话续跑", session_id=sid_b,
        )
        chat_turns.append_event(app.state.session_factory, b_turn.id, {
            "type": "text", "text": "B会话片段", "created_at": local_str(utcnow()),
        })
    chat_turns.reconcile_on_startup(app.state.session_factory)
    calls = []

    def handler(request):
        body = json.loads(request.content)
        last_user = next(
            m["content"] for m in reversed(body["messages"])
            if m["role"] == "user" and "服务重启" not in m["content"]
        )
        calls.append((last_user, body))
        return _sse_response(*_sse_text("续跑完成:" + last_user))

    with _roles_on(app, handler):
        resumed = chat_runtime.resume_interrupted(app.state)
        assert resumed == 2
    assert {text for text, _ in calls} == {"旧轮次续跑", "B会话续跑"}
    for text, body in calls:
        prompt = json.dumps(body, ensure_ascii=False)
        if text == "B会话续跑":
            assert "旧轮次续跑" not in prompt and "旧轮次片段" not in prompt
        else:
            assert "B会话续跑" not in prompt and "B会话片段" not in prompt

    default_msgs = _wait_messages(client, h_admin1, gid, sid_default, 2)
    b_msgs = _wait_messages(client, h_admin1, gid, sid_b, 2)
    assert [m["content"] for m in default_msgs] == ["旧轮次续跑", "续跑完成:旧轮次续跑"]
    assert [m["content"] for m in b_msgs] == ["B会话续跑", "续跑完成:B会话续跑"]
    with app.state.session_factory() as db:
        legacy = db.get(ChatTurn, legacy_turn.id)
        bturn = db.get(ChatTurn, b_turn.id)
        assert legacy.status == "done" and legacy.session_id is None
        assert bturn.status == "done" and bturn.session_id == sid_b


# ---------- 会话缺省与旧接口兼容（补充） ----------
def test_default_session_auto_created_and_history_fields(client, h_admin1, app):
    configure_agent(client, h_admin1)
    gid = _goal(client, h_admin1, "默认会话字段")
    # 不调用 sessions 接口，直接看 messages 是否返回默认会话 id 与会话列表
    data = _messages(client, h_admin1, gid)
    assert data["session_id"] and data["sessions"] and data["sessions"][0]["id"] == data["session_id"]
    assert data["sessions"][0]["is_default"] is True

    def handler(request):
        return _sse_response(*_sse_text("默认答复"))

    with _roles_on(app, handler):
        _post_stream(client, h_admin1, gid, "默认问题")
        msgs = _wait_messages(client, h_admin1, gid, data["session_id"], 2)
    assert [m["content"] for m in msgs] == ["默认问题", "默认答复"]
    assert all(_history_rows(app, gid, data["session_id"])[i].session_id == data["session_id"] for i in range(2))
    # load_summary/summary_view 对未压缩会话返回空形状
    assert history_compaction.summary_view(None, "coordinator", gid) == history_compaction.empty_summary_view()
    assert coordinator._hub_key(gid, data["session_id"]) == ("coordinator", gid, data["session_id"])
