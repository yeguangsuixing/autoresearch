"""协调者提问（ask_user / pending_question）身份、过期与回答绑定测试。

覆盖：
- pending 结构带 id（唯一）与 status="pending"；store_pending_question 覆盖旧 pending 记 replaced；
- 用户作答（带匹配 question_id）→ answered；不带 question_id → user_message；
- 带不匹配 / 过期 question_id 的 stream / queue / steer → 409，且不写消息、不启动回合；
- 平台事件回合（user_message=False）结束且未重新提问 → new_event；事件回合重新提问 → 旧 replaced、新生效；
- 事件回合中排队 / 插队注入用户消息 → user_message（匹配 question_id 时为 answered）；
- 终态（已终止 / 归档 / 已达成）与超时 → terminal / timeout；/pending-questions 过滤终态且 question_id 为 pending.id；
- 旧数据（pending 无 id）读取不崩；带 question_id 视为不匹配 409，不带则兼容。
"""

from __future__ import annotations

import json
import time
from datetime import timedelta

import httpx
from sqlalchemy import select

from app.db.base import local_str, utcnow
from app.models import CoordinatorNotice, Goal, GoalChatMessage, User
from app.services import ask_timeout, chat_runtime, coordinator, sim
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import _parse_sse, _sse_response, _sse_text
from tests.test_coordinator_question import ASK_ARGS, _sse_tools

STALE = coordinator.QUESTION_EXPIRED_DETAIL


def _wait_idle(timeout=8.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not chat_runtime.hub.active_keys():
            return
        time.sleep(0.02)
    raise AssertionError(f"background turns still active: {chat_runtime.hub.active_keys()}")


def _new_goal(client, headers, name="提问过期项目"):
    p = create_project(client, headers, name=name)
    g = create_goal(client, headers, p["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    return g["id"]


def _pending(qid="q_test", question="是否继续？", purpose="确认下一步", created_at=None, status="pending"):
    out = {
        "questions": [{"id": "q1", "question": question, "options": []}],
        "purpose": purpose,
        "created_at": created_at or local_str(utcnow()),
    }
    if qid is not None:
        out["id"] = qid
    if status is not None:
        out["status"] = status
    return out


def _set_pending(app, gid, pending) -> None:
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.pending_question = pending
        db.commit()


def _goal_row(app, gid) -> Goal:
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        db.expunge(goal)
        return goal


def _messages(client, headers, gid, session_id=None) -> dict:
    url = f"/api/v1/goals/{gid}/coordinator/messages"
    if session_id is not None:
        url += f"?session_id={session_id}"
    r = client.get(url, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _stream_service(app, gid, text="进展如何？", *, transport=None, drain=None, **kwargs):
    events = []
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        user = db.get(User, goal.project.owner_id)
        for ev in coordinator.stream_chat(
            db, user, gid, text, settings=app.state.settings,
            transport=transport or app.state.llm_transport,
            drain=drain or (lambda: []), claim_done=lambda: [], **kwargs,
        ):
            events.append(ev)
    return events


def _reset_agents(app):
    _wait_idle()
    app.state.settings.llm_agents_enabled = False
    app.state.llm_transport = None


def _with_agents(app, handler):
    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    return _reset_agents


# ================================================================ 1) pending 身份与覆盖
def test_ask_question_pending_has_unique_id_and_pending_status():
    p1 = coordinator.ask_question_pending(json.dumps(ASK_ARGS, ensure_ascii=False), "确认评估口径")
    p2 = coordinator.ask_question_pending(json.dumps(ASK_ARGS, ensure_ascii=False), "确认评估口径")
    assert p1 is not None and p2 is not None
    assert p1["id"].startswith("q_") and len(p1["id"]) > 4
    assert p2["id"].startswith("q_") and p1["id"] != p2["id"]
    assert p1["status"] == "pending"
    assert p1["purpose"] == "确认评估口径"
    assert [q["question"] for q in p1["questions"]] == ["本轮以哪个测试集为准？", "最多跑几轮？"]
    assert p1["created_at"]


def test_store_pending_question_overwrite_marks_old_as_replaced(app, client, h_admin1):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "覆盖待答项目")
    with app.state.session_factory() as db:
        coordinator.store_pending_question(db, gid, _pending("q_old", "旧问题"))
        coordinator.store_pending_question(db, gid, _pending("q_new", "新问题"))
        goal = db.get(Goal, gid)
        assert goal.pending_question["id"] == "q_new" and goal.pending_question["status"] == "pending"
        last = goal.last_expired_question
        assert last["id"] == "q_old" and last["expired_reason"] == "replaced"
        assert last["status"] == "expired" and last["expired_at"]
        assert last["questions"][0]["question"] == "旧问题"
        assert any("q_old" in str(line) for line in (goal.log or []))


def test_store_pending_question_same_id_does_not_expire(app, client, h_admin1):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "同 id 待答项目")
    with app.state.session_factory() as db:
        p = _pending("q_same")
        coordinator.store_pending_question(db, gid, p)
        coordinator.store_pending_question(db, gid, dict(p))
        goal = db.get(Goal, gid)
        assert goal.pending_question["id"] == "q_same"
        assert goal.last_expired_question is None


# ================================================================ 2) 回答 / 普通新消息
def test_stream_with_matching_question_id_expires_as_answered(app, client, h_admin1):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "回答绑定项目")
    _set_pending(app, gid, _pending("q_ans"))
    _with_agents(app, lambda request: _sse_response(*_sse_text("好的，按基准测试集来")))
    try:
        events = _stream_service(app, gid, text="基准测试集", question_id="q_ans")
        assert events[-1]["type"] == "done", events[-1]
        goal = _goal_row(app, gid)
        assert goal.pending_question is None
        last = goal.last_expired_question
        assert last["id"] == "q_ans" and last["expired_reason"] == "answered"
        assert last["status"] == "answered" and last["expired_at"]
        body = _messages(client, h_admin1, gid)
        assert body["pending_question"] is None
        state = body["question_state"]
        assert state["pending"] is None and state["answered"] is True
        assert state["last_expired"]["id"] == "q_ans"
        assert state["last_expired"]["reason"] == "answered"
        assert state["last_expired"]["status"] == "answered"
        assert state["last_expired"]["questions"][0]["question"] == "是否继续？"
        assert state["last_expired"]["purpose"] == "确认下一步"
        assert state["last_expired"]["expired_at"]
    finally:
        _reset_agents(app)


def test_stream_without_question_id_expires_as_user_message(app, client, h_admin1):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "不带身份新消息项目")
    _set_pending(app, gid, _pending("q_u"))
    _with_agents(app, lambda request: _sse_response(*_sse_text("收到新消息")))
    try:
        events = _stream_service(app, gid, text="先别管问题了，直接跑")
        assert events[-1]["type"] == "done", events[-1]
        goal = _goal_row(app, gid)
        assert goal.pending_question is None
        assert goal.last_expired_question["id"] == "q_u"
        assert goal.last_expired_question["expired_reason"] == "user_message"
        state = _messages(client, h_admin1, gid)["question_state"]
        assert state["pending"] is None and state["answered"] is False
        assert state["last_expired"]["reason"] == "user_message"
        assert state["last_expired"]["status"] == "expired"
    finally:
        _reset_agents(app)


def test_question_state_pending_shape_and_question_id_in_pending_questions(app, client, h_admin1):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "待答状态项目")
    _set_pending(app, gid, _pending("q_live", "本轮选哪个测试集？"))
    body = _messages(client, h_admin1, gid)
    assert body["pending_question"]["id"] == "q_live"
    assert body["pending_question"]["status"] == "pending"
    state = body["question_state"]
    assert state["pending"] == {
        "id": "q_live",
        "questions": [{"id": "q1", "question": "本轮选哪个测试集？", "options": []}],
        "purpose": "确认下一步",
        "created_at": body["pending_question"]["created_at"],
    }
    assert state["last_expired"] is None and state["answered"] is False

    r = client.get("/api/v1/pending-questions", headers=h_admin1)
    assert r.status_code == 200, r.text
    items = [i for i in r.json()["items"] if i["kind"] == "goal" and i["target_id"] == gid]
    assert len(items) == 1 and items[0]["question_id"] == "q_live"


# ================================================================ 3) question_id 校验 409
def test_mismatched_question_id_returns_409_for_stream_queue_steer(client, app, h_admin1):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "409校验项目")
    _set_pending(app, gid, _pending("q_ok"))
    _with_agents(app, lambda request: _sse_response(*_sse_text("正常回答")))
    try:
        base = f"/api/v1/goals/{gid}/coordinator/messages"
        r = client.post(f"{base}/stream", headers=h_admin1, json={"text": "我的回答", "question_id": "q_wrong"})
        assert r.status_code == 409 and r.json()["detail"] == STALE, r.text
        r = client.post(f"{base}/queue", headers=h_admin1, json={"text": "队列回答", "question_id": "q_wrong"})
        assert r.status_code == 409 and r.json()["detail"] == STALE, r.text
        r = client.post(f"{base}/steer", headers=h_admin1, json={"text": "插队回答", "question_id": "q_wrong"})
        assert r.status_code == 409 and r.json()["detail"] == STALE, r.text
        assert chat_runtime.hub.active_keys() == []
        with app.state.session_factory() as db:
            texts = list(db.scalars(
                select(GoalChatMessage.content).where(GoalChatMessage.goal_id == gid)
            ).all())
        assert not any(t in ("我的回答", "队列回答", "插队回答") for t in texts)
        assert _goal_row(app, gid).pending_question["id"] == "q_ok"

        # 匹配 question_id：正常启动回合并过期 answered
        r = client.post(f"{base}/stream", headers=h_admin1, json={"text": "基准测试集", "question_id": "q_ok"})
        assert r.status_code == 200, r.text
        events = _parse_sse(r.text)
        assert events[-1]["type"] == "done", events[-1]
        goal = _goal_row(app, gid)
        assert goal.pending_question is None
        assert goal.last_expired_question["expired_reason"] == "answered"
    finally:
        _reset_agents(app)


def test_question_id_on_missing_or_expired_pending_returns_409(client, app, h_admin1):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "无待答校验项目")
    base = f"/api/v1/goals/{gid}/coordinator/messages"
    # pending 为空时带 question_id：一律 409，不写消息
    for suffix in ("stream", "queue", "steer"):
        r = client.post(f"{base}/{suffix}", headers=h_admin1, json={"text": "回答", "question_id": "q_any"})
        assert r.status_code == 409 and r.json()["detail"] == STALE, r.text
    with app.state.session_factory() as db:
        assert db.scalar(
            select(GoalChatMessage.id).where(GoalChatMessage.goal_id == gid, GoalChatMessage.content == "回答")
        ) is None
    assert chat_runtime.hub.active_keys() == []


def test_queue_and_steer_with_matching_question_id_pass_through(client, app, h_admin1):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "排队匹配项目")
    _set_pending(app, gid, _pending("q_match"))
    sid = _messages(client, h_admin1, gid)["session_id"]
    key = ("coordinator", gid, sid)
    rt = chat_runtime.TurnRuntime(key)
    with chat_runtime.hub._lock:
        chat_runtime.hub._active[key] = rt
    try:
        base = f"/api/v1/goals/{gid}/coordinator/messages"
        r = client.post(f"{base}/queue", headers=h_admin1, json={"text": "排队回答", "question_id": "q_match"})
        assert r.status_code == 200, r.text
        snap = rt.pending_entries_snapshot()
        assert snap and snap[0]["text"] == "排队回答" and snap[0]["question_id"] == "q_match"
        # 撤回后重新插队：同样携带 question_id
        assert rt.cancel_queued(text="排队回答") is True
        r = client.post(f"{base}/steer", headers=h_admin1, json={"text": "插队回答", "question_id": "q_match"})
        assert r.status_code == 200, r.text
        assert rt.steer_requested() is True
        snap = rt.pending_entries_snapshot()
        assert snap and snap[0]["text"] == "插队回答" and snap[0]["question_id"] == "q_match"
    finally:
        with chat_runtime.hub._lock:
            chat_runtime.hub._active.pop(key, None)
        rt.finish()
    # 非默认会话不校验 question_id（忽略），保持兼容
    r = client.post(f"/api/v1/goals/{gid}/coordinator/sessions", headers=h_admin1, json={"title": "旁路"})
    assert r.status_code == 200, r.text
    other_sid = r.json()["session"]["id"]
    _with_agents(app, lambda request: _sse_response(*_sse_text("旁路回复")))
    try:
        r = client.post(
            f"/api/v1/goals/{gid}/coordinator/messages/stream?session_id={other_sid}",
            headers=h_admin1, json={"text": "旁路消息", "question_id": "q_not_matching"},
        )
        assert r.status_code == 200, r.text
        events = _parse_sse(r.text)
        assert events[-1]["type"] == "done", events[-1]
    finally:
        _reset_agents(app)


# ================================================================ 4) 事件回合
def test_notice_turn_without_reask_expires_pending_as_new_event(app, client, h_admin1):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "事件回合过期项目")
    _set_pending(app, gid, _pending("q_event", "旧事件前的问题"))
    _with_agents(app, lambda request: _sse_response(*_sse_text("实验运行正常")))
    try:
        events = _stream_service(app, gid, text="【平台自检】检查实验", user_message=False)
        assert events[-1]["type"] == "done", events[-1]
        goal = _goal_row(app, gid)
        assert goal.pending_question is None
        assert goal.last_expired_question["id"] == "q_event"
        assert goal.last_expired_question["expired_reason"] == "new_event"
        assert goal.last_expired_question["status"] == "expired"
        state = _messages(client, h_admin1, gid)["question_state"]
        assert state["pending"] is None and state["answered"] is False
        assert state["last_expired"]["reason"] == "new_event"
        assert any("q_event" in str(line) for line in (goal.log or []))
    finally:
        _reset_agents(app)


def test_notice_turn_reask_replaces_old_and_keeps_new_pending(app, client, h_admin1):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "事件回合重问项目")
    _set_pending(app, gid, _pending("q_old_event", "旧问题"))
    _with_agents(app, lambda request: _sse_response(*_sse_tools(("call_1", "ask_user", ASK_ARGS))))
    try:
        events = _stream_service(app, gid, text="【平台自检】检查实验", user_message=False)
        assert events[-1]["type"] == "done", events[-1]
        done_pending = events[-1]["pending_question"]
        assert done_pending["id"].startswith("q_") and done_pending["id"] != "q_old_event"
        assert done_pending["status"] == "pending"
        question_ev = next(e for e in events if e["type"] == "question")
        assert question_ev["id"] == done_pending["id"] and question_ev["status"] == "pending"
        goal = _goal_row(app, gid)
        assert goal.pending_question["id"] == done_pending["id"]
        assert goal.pending_question["status"] == "pending"
        assert goal.last_expired_question["id"] == "q_old_event"
        assert goal.last_expired_question["expired_reason"] == "replaced"
        state = _messages(client, h_admin1, gid)["question_state"]
        assert state["pending"]["id"] == done_pending["id"]
        assert state["last_expired"]["reason"] == "replaced"
        assert state["answered"] is False
    finally:
        _reset_agents(app)


def test_notice_turn_injected_user_message_expires_pending(app, client, h_admin1):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "事件回合注入项目")
    _set_pending(app, gid, _pending("q_inj"))
    _with_agents(app, lambda request: _sse_response(*_sse_text("好的，用户补充已处理")))
    try:
        events = _stream_service(
            app, gid, text="【平台自检】检查实验", user_message=False,
            drain=lambda: [{"text": "用户补充：改用 cosine"}],
        )
        assert any(e["type"] == "user_message" and e["content"] == "用户补充：改用 cosine" for e in events)
        assert events[-1]["type"] == "done", events[-1]
        goal = _goal_row(app, gid)
        assert goal.pending_question is None
        assert goal.last_expired_question["id"] == "q_inj"
        assert goal.last_expired_question["expired_reason"] == "user_message"
    finally:
        _reset_agents(app)


def test_notice_turn_injected_answer_with_question_id_expires_as_answered(app, client, h_admin1):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "事件回合注入回答项目")
    _set_pending(app, gid, _pending("q_inj_ans"))
    _with_agents(app, lambda request: _sse_response(*_sse_text("已按回答处理")))
    try:
        events = _stream_service(
            app, gid, text="【平台自检】检查实验", user_message=False,
            drain=lambda: [{"text": "基准测试集", "question_id": "q_inj_ans"}],
        )
        assert events[-1]["type"] == "done", events[-1]
        goal = _goal_row(app, gid)
        assert goal.pending_question is None
        assert goal.last_expired_question["id"] == "q_inj_ans"
        assert goal.last_expired_question["expired_reason"] == "answered"
        assert goal.last_expired_question["status"] == "answered"
    finally:
        _reset_agents(app)


# ================================================================ 5) 终态 / 超时
def test_terminal_goal_expires_pending_and_hides_from_pending_questions(client, app, h_admin1):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "终态清理项目")
    _set_pending(app, gid, _pending("q_term"))
    # 另一个已处于终态但仍带旧 pending 的目标（模拟旧数据）：列表应过滤
    stale_gid = _new_goal(client, h_admin1, "终态旧数据项目")
    with app.state.session_factory() as db:
        stale = db.get(Goal, stale_gid)
        stale.state = "已终止"
        stale.pending_question = _pending("q_stale")
        db.commit()
    r = client.post(f"/api/v1/goals/{gid}/terminate", headers=h_admin1)
    assert r.status_code == 200, r.text
    deadline = time.time() + 8.0
    state = None
    while time.time() < deadline:
        state = _goal_row(app, gid).state
        if state == "已终止":
            break
        time.sleep(0.05)
    assert state == "已终止"
    goal = _goal_row(app, gid)
    assert goal.pending_question is None
    assert goal.last_expired_question["id"] == "q_term"
    assert goal.last_expired_question["expired_reason"] == "terminal"
    assert goal.last_expired_question["status"] == "expired"
    listed = client.get("/api/v1/pending-questions", headers=h_admin1).json()
    listed_ids = {i["target_id"] for i in listed["items"] if i["kind"] == "goal"}
    assert gid not in listed_ids and stale_gid not in listed_ids


def test_archive_goal_expires_pending_as_terminal(client, app, h_admin1):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "归档清理项目")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.state = "已暂停"
        goal.pending_question = _pending("q_arch")
        db.commit()
    r = client.post(f"/api/v1/goals/{gid}/archive", headers=h_admin1)
    assert r.status_code == 200, r.text
    goal = _goal_row(app, gid)
    assert goal.archived_at is not None
    assert goal.pending_question is None
    assert goal.last_expired_question["id"] == "q_arch"
    assert goal.last_expired_question["expired_reason"] == "terminal"


def test_goal_achieved_expires_pending_as_terminal(client, app, h_admin1, monkeypatch):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "达成清理项目")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.state = "达标收尾"
        goal.pending_question = _pending("q_done")
        db.commit()
    # 达标收尾且无在途实验 → tick_goal 置「已达成」并作废待答
    monkeypatch.setattr(sim, "fill_goal", lambda *a, **k: 0)
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        assert sim.tick_goal(db, goal, settings=app.state.settings) is True
        db.commit()
    goal = _goal_row(app, gid)
    assert goal.state == "已达成"
    assert goal.pending_question is None
    assert goal.last_expired_question["id"] == "q_done"
    assert goal.last_expired_question["expired_reason"] == "terminal"


def test_ask_timeout_expires_pending_as_timeout(client, app, h_admin1, monkeypatch):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "超时清理项目")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.state = "研究中"
        goal.pending_question = _pending(
            "q_timeout", created_at=local_str(utcnow() - timedelta(minutes=15)),
        )
        goal.ask_timeout_minutes = 600  # 先调大避免后台扫描抢先处理
        db.commit()
    monkeypatch.setattr(app.state.settings, "llm_agents_enabled", True)
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.ask_timeout_minutes = None  # 恢复默认 10 分钟：15 分钟前的提问已超时
        db.commit()
    assert ask_timeout.scan(app.state) == 1
    goal = _goal_row(app, gid)
    assert goal.pending_question is None
    assert goal.last_expired_question["id"] == "q_timeout"
    assert goal.last_expired_question["expired_reason"] == "timeout"
    assert goal.last_expired_question["status"] == "expired"
    with app.state.session_factory() as db:
        notices = list(db.scalars(select(CoordinatorNotice).where(
            CoordinatorNotice.goal_id == gid,
            CoordinatorNotice.text.startswith(ask_timeout.ASK_TIMEOUT_PREFIX),
        )).all())
    assert len(notices) == 1
    state = _messages(client, h_admin1, gid)["question_state"]
    assert state["last_expired"]["reason"] == "timeout" and state["answered"] is False


# ================================================================ 6) 旧数据兼容
def test_legacy_pending_without_id_read_and_validation(client, app, h_admin1):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "旧数据兼容项目")
    legacy = _pending(qid=None, status=None, question="旧版问题")
    _set_pending(app, gid, legacy)
    body = _messages(client, h_admin1, gid)
    assert body["pending_question"]["questions"][0]["question"] == "旧版问题"
    assert body["pending_question"]["id"] == ""
    assert body["pending_question"]["status"] == "pending"
    assert body["question_state"]["pending"]["id"] == ""
    # 旧 pending 无 id：携带 question_id 视为不匹配 409
    r = client.post(
        f"/api/v1/goals/{gid}/coordinator/messages/stream",
        headers=h_admin1, json={"text": "回答", "question_id": "q_anything"},
    )
    assert r.status_code == 409 and r.json()["detail"] == STALE, r.text
    # 不带 question_id 兼容：按普通新消息处理并作废旧 pending
    _with_agents(app, lambda request: _sse_response(*_sse_text("已处理新消息")))
    try:
        r = client.post(f"/api/v1/goals/{gid}/coordinator/messages/stream", headers=h_admin1, json={"text": "新消息"})
        assert r.status_code == 200, r.text
        events = _parse_sse(r.text)
        assert events[-1]["type"] == "done", events[-1]
        goal = _goal_row(app, gid)
        assert goal.pending_question is None
        assert goal.last_expired_question["expired_reason"] == "user_message"
        assert goal.last_expired_question["id"] == ""
    finally:
        _reset_agents(app)


def test_question_state_non_default_session_is_empty(client, app, h_admin1):
    configure_agent(client, h_admin1)
    gid = _new_goal(client, h_admin1, "非默认会话状态项目")
    _set_pending(app, gid, _pending("q_default_only"))
    r = client.post(f"/api/v1/goals/{gid}/coordinator/sessions", headers=h_admin1, json={"title": "二号会话"})
    assert r.status_code == 200, r.text
    sid = r.json()["session"]["id"]
    body = _messages(client, h_admin1, gid, sid)
    assert body["question_state"] == {"pending": None, "last_expired": None, "answered": False}
