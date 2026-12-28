"""模型训练专家复盘（对话事件流程）：定时/手动复盘把事件推入专家对话，专家 Agent 调用
send_coordinator_message 发送指导并回填复盘记录；定时设置接口、due_goals 与 API 权限。"""

import json
from contextlib import contextmanager
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select, update

from app.db.base import utcnow
from app.main import _director_review_scan_once
from app.models import (
    CoordinatorNotice,
    DirectorReview,
    Goal,
    OpsEvent,
    Project,
    ProjectDirectorMessage,
    User,
)
from app.services import director_review
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import _sse_response, _sse_text, _sse_tool


def _wait_idle(timeout=6.0):
    import time

    from app.services import chat_runtime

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


def _make_goal(client, headers, *, name="复盘目标", state="研究中"):
    project = create_project(client, headers, name=name + "项目")
    goal = create_goal(client, headers, project["id"], name=name, target=[99.9, None, None], concurrency=1)
    with client.app.state.session_factory() as db:
        # Core UPDATE 绕过 notices.collect，避免生成额外平台事件干扰用例
        db.execute(update(Goal).where(Goal.id == goal["id"]).values(state=state))
        db.commit()
    return project["id"], goal["id"]


def _set_state(client, gid, state):
    with client.app.state.session_factory() as db:
        db.execute(update(Goal).where(Goal.id == gid).values(state=state))
        db.commit()


def _user_id(client, email="admin1@test.local"):
    with client.app.state.session_factory() as db:
        return db.scalar(select(User.id).where(User.email == email))


def _review_handler(final_text: str, message: str = "请核实实验 #1 并补一个控制变量实验。", *,
                    send_goal_id=None, captured=None):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if captured is not None:
            captured.append(body)
        msgs = body.get("messages") or []
        if any(m.get("role") == "tool" for m in msgs):
            return _sse_response(*_sse_text(final_text))
        args = {"purpose": "向协调者发送复盘建议", "message": message}
        if send_goal_id is not None:
            args["goal_id"] = send_goal_id
        return _sse_response(*_sse_tool("send_coordinator_message", args, call_id="rv1"))

    return handler


def _text_handler(text: str):
    def handler(request: httpx.Request) -> httpx.Response:
        return _sse_response(*_sse_text(text))

    return handler

# ---------------------------------------------------------------- 定时复盘：对话事件 + Agent 答复
def test_scheduled_review_pushes_event_into_director_chat_and_sends_notice(client, h_admin1, app):
    pid, gid = _make_goal(client, h_admin1, name="定时复盘事件")
    configure_agent(client, h_admin1, model="deepseek-ai/DeepSeek-V3")
    captured = []
    handler = _review_handler("已复盘：协调者近期实验方向重复，建议补控制变量实验。", captured=captured)

    with _roles_on(app, handler):
        with app.state.session_factory() as db:
            project = db.get(Project, pid)
            goal = db.get(Goal, gid)
            res = director_review.trigger_review_via_chat(
                db, project, goal, trigger="scheduled", settings=app.state.settings,
                transport=app.state.llm_transport, app_state=app.state,
            )
        assert res["started"] is True and res["reason"] == ""
        review_dto = res["review"]
        assert review_dto["status"] == "running" and review_dto["trigger"] == "scheduled"
        assert review_dto["goal_id"] == gid and review_dto["project_id"] == pid
        assert review_dto["window_minutes"] == 60
        _wait_idle()

        data = client.get(f"/api/v1/projects/{pid}/director/messages", headers=h_admin1).json()
        msgs = data["messages"]
        assert [m["role"] for m in msgs] == ["user", "assistant"]
        event = msgs[0]
        assert event["is_platform"] is True and event["user_id"] is None
        assert msgs[1]["is_platform"] is False
        assert event["content"].startswith("【定时复盘事件】")
        assert f"目标 #{gid}" in event["content"] and "定时复盘事件" in event["content"]
        assert "send_coordinator_message" in event["content"]
        assert str(gid) in event["content"]
        assert msgs[1]["content"].startswith("已复盘：")
        assert [t["name"] for t in msgs[1]["tools"]] == ["send_coordinator_message"]
        assert msgs[1]["tools"][0]["ok"] is True
        # 复盘事件消息是平台推送（user_id=None），轮次已落到专家对话表
        with app.state.session_factory() as db:
            row_msg = db.get(ProjectDirectorMessage, event["id"])
            assert row_msg.user_id is None
            asst_msg = db.get(ProjectDirectorMessage, msgs[1]["id"])
            assert asst_msg.turn_id is not None

        reviews = client.get(f"/api/v1/projects/{pid}/director/reviews", headers=h_admin1).json()["reviews"]
        assert len(reviews) == 1
        review = reviews[0]
        assert review["id"] == review_dto["id"]
        assert review["status"] == "done" and review["trigger"] == "scheduled"
        assert review["summary"].startswith("已复盘：")
        assert review["sent"] is True and review["notice_id"] is not None
        assert review["coordinator_message"] == "请核实实验 #1 并补一个控制变量实验。"
        assert review["details"]["reply"].startswith("已复盘：")
        assert review["details"]["coordinator_message"] == review["coordinator_message"]
        assert review["model"] == "deepseek-ai/DeepSeek-V3"
        assert review["turn_id"] == asst_msg.turn_id
        assert review["finished_at"] and review["error"] == ""

    # 模型收到的第一条用户消息就是复盘事件（事件以 user 角色进入专家对话）
    assert captured
    event_contents = [
        str(m.get("content") or "") for m in captured[0]["messages"]
        if m.get("role") == "user" and str(m.get("content") or "").startswith("【定时复盘事件】")
    ]
    assert len(event_contents) == 1

    with app.state.session_factory() as db:
        notices = [
            r for r in db.scalars(
                select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid).order_by(CoordinatorNotice.id)
            ).all()
            if (r.text or "").startswith("【模型训练专家复盘】")
        ]
        assert len(notices) == 1
        assert notices[0].id == review["notice_id"]
        assert notices[0].text == "【模型训练专家复盘】请核实实验 #1 并补一个控制变量实验。"
        assert notices[0].state == "排队中"
        row = db.get(DirectorReview, review["id"])
        assert row.status == "done" and row.sent is True and row.notice_id == notices[0].id
        events = db.scalars(
            select(OpsEvent).where(OpsEvent.category == "strategy", OpsEvent.action == "director.review")
        ).all()
        assert any(e.actor == "model_expert" and e.status == "ok" for e in events)


def test_review_without_send_coordinator_message_marks_done_not_sent(client, h_admin1, app):
    pid, gid = _make_goal(client, h_admin1, name="无需干预")
    configure_agent(client, h_admin1)
    reply = "协调者表现良好，实验方向清晰，无需干预。"

    with _roles_on(app, _text_handler(reply)):
        with app.state.session_factory() as db:
            res = director_review.trigger_review_via_chat(
                db, db.get(Project, pid), db.get(Goal, gid), trigger="scheduled",
                settings=app.state.settings, transport=app.state.llm_transport, app_state=app.state,
            )
        assert res["started"] is True
        _wait_idle()

    with app.state.session_factory() as db:
        row = db.get(DirectorReview, res["review"]["id"])
        assert row.status == "done" and row.sent is False and row.notice_id is None
        assert row.coordinator_message == ""
        assert row.summary == reply
        assert row.details["reply"] == reply
        assert row.details["coordinator_message"] == ""
        assert db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid)).all() == []


def test_review_manual_via_api_triggers_chat_turn(client, h_admin1, app):
    pid, gid = _make_goal(client, h_admin1, name="手动接口复盘")
    configure_agent(client, h_admin1)

    with _roles_on(app, _review_handler("手动复盘结论：实验 #2 需归因。", message="请归因实验 #2。")):
        r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_admin1, json={})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["started"] is True
        assert body["review"]["status"] == "running" and body["review"]["trigger"] == "manual"
        assert body["review"]["goal_id"] == gid
        _wait_idle()

    msgs = client.get(f"/api/v1/projects/{pid}/director/messages", headers=h_admin1).json()["messages"]
    assert msgs[0]["content"].startswith("【手动复盘事件】")
    assert msgs[0]["is_platform"] is True and msgs[0]["user_id"] is None
    reviews = client.get(f"/api/v1/projects/{pid}/director/reviews", headers=h_admin1).json()["reviews"]
    assert len(reviews) == 1 and reviews[0]["status"] == "done"
    assert reviews[0]["trigger"] == "manual" and reviews[0]["sent"] is True
    assert reviews[0]["coordinator_message"] == "请归因实验 #2。"
    assert reviews[0]["summary"].startswith("手动复盘结论")
    with app.state.session_factory() as db:
        notice = db.get(CoordinatorNotice, reviews[0]["notice_id"])
        assert notice.text == "【模型训练专家复盘】请归因实验 #2。"


def test_review_event_enqueued_while_director_turn_busy(client, h_admin1, app):
    """专家对话正忙时复盘事件排队进入当前回合，回合结束时仍回填复盘行。"""
    import threading

    from app.services import chat_runtime

    pid, gid = _make_goal(client, h_admin1, name="忙碌时的复盘")
    configure_agent(client, h_admin1)
    gate, release = threading.Event(), threading.Event()
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls["n"] += 1
        if calls["n"] == 1:
            gate.set()
            assert release.wait(5)
            return _sse_response(*_sse_text("普通对话答复"))
        if any(m.get("role") == "tool" for m in body["messages"]):
            return _sse_response(*_sse_text("已处理排队事件"))
        return _sse_response(*_sse_tool(
            "send_coordinator_message", {"purpose": "排队复盘", "message": "排队期间的复盘建议"}, call_id="q1",
        ))

    with _roles_on(app, handler):
        with app.state.session_factory() as db:
            project = db.get(Project, pid)
        ctx = {
            "app_state": app.state, "user_id": project.owner_id, "project_id": pid,
            "settings": app.state.settings, "transport": app.state.llm_transport,
        }
        chat_runtime.hub.submit_or_enqueue(
            ("director", pid), chat_runtime.director_turn, ctx,
            lambda: chat_runtime.director_initial_params(pid, "先聊一下项目战略"),
        )
        assert gate.wait(3)
        with app.state.session_factory() as db:
            res = director_review.trigger_review_via_chat(
                db, db.get(Project, pid), db.get(Goal, gid), trigger="scheduled",
                settings=app.state.settings, transport=app.state.llm_transport, app_state=app.state,
            )
        assert res["started"] is True
        release.set()
        _wait_idle()

    with app.state.session_factory() as db:
        row = db.get(DirectorReview, res["review"]["id"])
        assert row.status == "done", row.error
        assert row.sent is True and row.coordinator_message == "排队期间的复盘建议"
        assert row.summary == "已处理排队事件"
        notice = db.get(CoordinatorNotice, row.notice_id)
        assert notice.text == "【模型训练专家复盘】排队期间的复盘建议"
        # 复盘事件消息已落库（user_id=None）并标记为 sent，会话历史可见
        qmsg = db.scalar(
            select(ProjectDirectorMessage).where(
                ProjectDirectorMessage.project_id == pid,
                ProjectDirectorMessage.content.startswith("【定时复盘事件】"),
            )
        )
        assert qmsg is not None and qmsg.user_id is None and qmsg.status == "sent"

def test_review_llm_failure_marks_failed_without_raise(client, h_admin1, app):
    pid, gid = _make_goal(client, h_admin1, name="失败复盘")
    configure_agent(client, h_admin1)

    def failing(request):
        return httpx.Response(500, json={"error": {"message": "upstream down"}})

    with _roles_on(app, failing):
        with app.state.session_factory() as db:
            res = director_review.trigger_review_via_chat(
                db, db.get(Project, pid), db.get(Goal, gid), trigger="manual",
                settings=app.state.settings, transport=app.state.llm_transport, app_state=app.state,
            )
        assert res["started"] is True
        _wait_idle()

    with app.state.session_factory() as db:
        row = db.get(DirectorReview, res["review"]["id"])
        assert row.status == "failed" and row.error and row.finished_at is not None
        assert "upstream" in row.error.lower()
        assert row.sent is False
        assert db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid)).all() == []
        events = db.scalars(
            select(OpsEvent).where(OpsEvent.category == "strategy", OpsEvent.action == "director.review")
        ).all()
        assert any(e.status == "error" and e.detail.get("review_id") == row.id for e in events)


def test_review_skips_when_running_and_cleans_stale(client, h_admin1, app):
    pid, gid = _make_goal(client, h_admin1, name="并发复盘")
    configure_agent(client, h_admin1)
    now = utcnow()
    with app.state.session_factory() as db:
        existing = DirectorReview(
            firm_id=db.get(Goal, gid).firm_id, project_id=pid, goal_id=gid,
            trigger="manual", status="running", window_minutes=60, created_at=now - timedelta(minutes=1),
        )
        db.add(existing)
        db.commit()
        existing_id = existing.id
    called = {"n": 0}

    def handler(request):
        called["n"] += 1
        return _sse_response(*_sse_text("不应被调用"))

    with _roles_on(app, handler):
        with app.state.session_factory() as db:
            res = director_review.trigger_review_via_chat(
                db, db.get(Project, pid), db.get(Goal, gid), trigger="manual",
                settings=app.state.settings, transport=app.state.llm_transport, app_state=app.state,
            )
        assert res["started"] is False and res["reason"] == "running"
        assert res["review"]["id"] == existing_id
        assert called["n"] == 0
        with app.state.session_factory() as db:
            assert len(db.scalars(select(DirectorReview).where(DirectorReview.goal_id == gid)).all()) == 1

        # 超过 15 分钟的 running 会被清理为 failed，随后可以正常启动新一轮
        with app.state.session_factory() as db:
            db.execute(update(DirectorReview).where(DirectorReview.id == existing_id)
                       .values(created_at=now - timedelta(minutes=30)))
            db.commit()
        with app.state.session_factory() as db:
            res2 = director_review.trigger_review_via_chat(
                db, db.get(Project, pid), db.get(Goal, gid), trigger="manual",
                settings=app.state.settings, transport=app.state.llm_transport, app_state=app.state,
            )
        assert res2["started"] is True
        _wait_idle()
        assert called["n"] == 1
        with app.state.session_factory() as db:
            old = db.get(DirectorReview, existing_id)
            assert old.status == "failed" and "超时" in old.error
            new_row = db.get(DirectorReview, res2["review"]["id"])
            assert new_row.status == "done"


def test_review_tool_message_with_other_goal_does_not_mark_review_sent(client, h_admin1, app):
    """专家在复盘回合中给另一个目标发消息：不记为本复盘已发送，也不加复盘前缀。"""
    pid, gid = _make_goal(client, h_admin1, name="复盘目标A")
    other = create_goal(client, h_admin1, pid, name="其他目标B", target=[99.9, None, None], concurrency=1)
    other_id = other["id"]
    configure_agent(client, h_admin1)
    state = {"n": 0}

    def handler(request):
        state["n"] += 1
        if state["n"] == 1:
            return _sse_response(*_sse_tool(
                "send_coordinator_message",
                {"purpose": "别的目标", "goal_id": other_id, "message": "给其他目标的建议"},
                call_id="o1",
            ))
        return _sse_response(*_sse_text("本次无需向目标A发送建议。"))

    with _roles_on(app, handler):
        with app.state.session_factory() as db:
            res = director_review.trigger_review_via_chat(
                db, db.get(Project, pid), db.get(Goal, gid), trigger="scheduled",
                settings=app.state.settings, transport=app.state.llm_transport, app_state=app.state,
            )
        assert res["started"] is True
        _wait_idle()

    with app.state.session_factory() as db:
        row = db.get(DirectorReview, res["review"]["id"])
        assert row.status == "done" and row.sent is False and row.notice_id is None
        assert row.summary == "本次无需向目标A发送建议。"
        notices = [r for r in db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == other_id)).all()]
        assert any(r.text == "【模型训练专家】给其他目标的建议" for r in notices)


def test_review_manual_without_agent_config(client, h_admin1, app):
    # 默认 llm_agents_enabled=False：手动触发写 failed 行并说明，定时触发直接跳过不写噪音行
    pid, gid = _make_goal(client, h_admin1, name="未配置")
    with app.state.session_factory() as db:
        res = director_review.trigger_review_via_chat(
            db, db.get(Project, pid), db.get(Goal, gid), trigger="manual", settings=app.state.settings,
        )
    assert res["started"] is False and res["reason"] == "agent_not_configured"
    assert res["review"]["status"] == "failed" and "AGENT_NOT_CONFIGURED" in res["review"]["error"]
    with app.state.session_factory() as db:
        rows = db.scalars(select(DirectorReview).where(DirectorReview.goal_id == gid)).all()
        assert len(rows) == 1 and rows[0].status == "failed"
        res2 = director_review.trigger_review_via_chat(
            db, db.get(Project, pid), db.get(Goal, gid), trigger="scheduled", settings=app.state.settings,
        )
        assert res2["started"] is False and res2["reason"] == "agent_not_configured"
        assert len(db.scalars(select(DirectorReview).where(DirectorReview.goal_id == gid)).all()) == 1

# ---------------------------------------------------------------- 定时设置：GET/PUT review-settings
def test_review_settings_api_default_put_and_permissions(client, h_admin1, h_member1, h_admin2, app):
    pid, _gid = _make_goal(client, h_admin1, name="设置项目")
    # 项目 DTO 带 director_review_interval_minutes（默认 60）
    r = client.get(f"/api/v1/projects/{pid}", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert r.json()["director_review_interval_minutes"] == 60

    r = client.get(f"/api/v1/projects/{pid}/director/review-settings", headers=h_admin1)
    assert r.status_code == 200 and r.json() == {"interval_minutes": 60}

    r = client.put(f"/api/v1/projects/{pid}/director/review-settings", headers=h_admin1, json={"interval_minutes": 120})
    assert r.status_code == 200 and r.json() == {"ok": True, "interval_minutes": 120}
    assert client.get(f"/api/v1/projects/{pid}/director/review-settings", headers=h_admin1).json() == {"interval_minutes": 120}
    assert client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()["director_review_interval_minutes"] == 120

    # 0 = 关闭定时复盘
    r = client.put(f"/api/v1/projects/{pid}/director/review-settings", headers=h_admin1, json={"interval_minutes": 0})
    assert r.status_code == 200 and r.json() == {"ok": True, "interval_minutes": 0}
    assert client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()["director_review_interval_minutes"] == 0

    # 边界：7 天允许；负值 / 超过 7 天 / 非整数 422
    assert client.put(f"/api/v1/projects/{pid}/director/review-settings", headers=h_admin1,
                      json={"interval_minutes": 24 * 60 * 7}).status_code == 200
    for bad in (-1, 24 * 60 * 7 + 1, "abc", 1.5, True, None):
        r = client.put(f"/api/v1/projects/{pid}/director/review-settings", headers=h_admin1, json={"interval_minutes": bad})
        assert r.status_code == 422, (bad, r.text)
    assert client.put(f"/api/v1/projects/{pid}/director/review-settings", headers=h_admin1, json={}).status_code == 422

    # 权限：共享前成员 404；共享后成员可读不可改（403）；其他企业 404
    assert client.get(f"/api/v1/projects/{pid}/director/review-settings", headers=h_member1).status_code == 404
    assert client.put(f"/api/v1/projects/{pid}/director/review-settings", headers=h_member1,
                      json={"interval_minutes": 60}).status_code == 404
    with app.state.session_factory() as db:
        db.execute(update(Project).where(Project.id == pid).values(share=True))
        db.commit()
    r = client.get(f"/api/v1/projects/{pid}/director/review-settings", headers=h_member1)
    assert r.status_code == 200 and r.json()["interval_minutes"] == 24 * 60 * 7
    assert client.put(f"/api/v1/projects/{pid}/director/review-settings", headers=h_member1,
                      json={"interval_minutes": 60}).status_code == 403
    assert client.get(f"/api/v1/projects/{pid}/director/review-settings", headers=h_admin2).status_code == 404
    assert client.put(f"/api/v1/projects/{pid}/director/review-settings", headers=h_admin2,
                      json={"interval_minutes": 60}).status_code == 404

# ---------------------------------------------------------------- HTTP API
def test_api_post_review_requires_owner_and_config(client, h_admin1, h_member1, h_admin2, app, monkeypatch):
    pid, gid = _make_goal(client, h_admin1, name="接口触发")
    configure_agent(client, h_admin1)
    app.state.settings.llm_agents_enabled = True
    # 非所有者不能触发（未共享项目不可见 -> 404；共享后非所有者 -> 403）
    r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_member1, json={})
    assert r.status_code == 404
    with app.state.session_factory() as db:
        db.execute(update(Project).where(Project.id == pid).values(share=True))
        db.commit()
    r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_member1, json={})
    assert r.status_code == 403
    r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_admin2, json={})
    assert r.status_code == 404

    calls = []

    def fake_trigger(db, project, goal, **kwargs):
        calls.append({"project_id": project.id, "goal_id": goal.id, **kwargs})
        return {"started": True, "reason": "", "review": {"id": 7, "project_id": pid, "goal_id": gid, "status": "running"}}

    monkeypatch.setattr(director_review, "trigger_review_via_chat", fake_trigger)
    try:
        r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_admin1, json={"goal_id": gid, "force": True})
        assert r.status_code == 200, r.text
        assert r.json() == {"started": True, "review": {"id": 7, "project_id": pid, "goal_id": gid, "status": "running"}}
        assert calls and calls[0]["trigger"] == "manual" and calls[0]["goal_id"] == gid and calls[0]["project_id"] == pid

        # 未传 goal_id 时自动选「研究中」目标
        r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_admin1)
        assert r.status_code == 200, r.text
        assert calls[-1]["goal_id"] == gid

        # 已有 running：返回 started=false + 已有 review
        existing = {"id": 9, "project_id": pid, "goal_id": gid, "status": "running"}
        monkeypatch.setattr(director_review, "trigger_review_via_chat",
                            lambda *a, **k: {"started": False, "reason": "running", "review": existing})
        r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_admin1, json={})
        assert r.status_code == 200 and r.json() == {"started": False, "reason": "running", "review": existing}

        # 指定不属于该项目的目标 -> 404
        r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_admin1, json={"goal_id": 999999})
        assert r.status_code == 404
    finally:
        monkeypatch.undo()

    # 未配置模型 -> 409
    app.state.settings.llm_agents_enabled = False
    r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_admin1, json={})
    assert r.status_code == 409 and "AGENT_NOT_CONFIGURED" in r.json()["detail"]


def test_api_post_review_no_active_goal_409(client, h_admin1, app):
    pid, gid = _make_goal(client, h_admin1, name="无研究中接口", state="已暂停")
    configure_agent(client, h_admin1)
    app.state.settings.llm_agents_enabled = True
    r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_admin1, json={})
    assert r.status_code == 409 and "研究中" in r.json()["detail"]
    app.state.settings.llm_agents_enabled = False


def test_api_get_reviews_filter_permission_and_order(client, h_admin1, h_member1, h_admin2, app):
    pid, gid1 = _make_goal(client, h_admin1, name="列表目标一")
    goal2 = create_goal(client, h_admin1, pid, name="列表目标二", target=[99.9, None, None], concurrency=1)
    gid2 = goal2["id"]
    now = utcnow()
    with app.state.session_factory() as db:
        firm_id = db.get(Project, pid).firm_id
        db.add_all([
            DirectorReview(firm_id=firm_id, project_id=pid, goal_id=gid1, trigger="manual", status="done",
                           window_minutes=60, summary="r1", details={"reply": "r1", "coordinator_message": "m1"},
                           coordinator_message="m1", sent=True, notice_id=1, model="m",
                           created_at=now - timedelta(minutes=3), finished_at=now - timedelta(minutes=2)),
            DirectorReview(firm_id=firm_id, project_id=pid, goal_id=gid2, trigger="scheduled", status="failed",
                           window_minutes=30, summary="", details={}, coordinator_message="", sent=False,
                           model="m", error="boom", created_at=now - timedelta(minutes=2), finished_at=now - timedelta(minutes=1)),
            DirectorReview(firm_id=firm_id, project_id=pid, goal_id=gid1, trigger="scheduled", status="done",
                           window_minutes=60, summary="r3", details={}, coordinator_message="", sent=False,
                           model="m", created_at=now - timedelta(minutes=1), finished_at=now),
        ])
        db.commit()

    r = client.get(f"/api/v1/projects/{pid}/director/reviews", headers=h_admin1)
    assert r.status_code == 200, r.text
    reviews = r.json()["reviews"]
    assert [x["summary"] for x in reviews] == ["r3", "", "r1"]
    assert reviews[0]["created_at"] and reviews[0]["finished_at"]
    assert set(reviews[0].keys()) >= {
        "id", "project_id", "goal_id", "trigger", "status", "window_minutes", "summary", "details",
        "coordinator_message", "sent", "notice_id", "model", "error", "turn_id", "created_at", "finished_at",
    }
    assert reviews[1]["error"] == "boom"

    r = client.get(f"/api/v1/projects/{pid}/director/reviews?goal_id={gid2}", headers=h_admin1)
    assert [x["goal_id"] for x in r.json()["reviews"]] == [gid2]
    r = client.get(f"/api/v1/projects/{pid}/director/reviews?limit=1", headers=h_admin1)
    assert len(r.json()["reviews"]) == 1

    # 权限：未共享时成员不可读；共享后成员可读，其他企业仍不可读
    r = client.get(f"/api/v1/projects/{pid}/director/reviews", headers=h_member1)
    assert r.status_code == 404
    with app.state.session_factory() as db:
        db.execute(update(Project).where(Project.id == pid).values(share=True))
        db.commit()
    r = client.get(f"/api/v1/projects/{pid}/director/reviews", headers=h_member1)
    assert r.status_code == 200
    r = client.get(f"/api/v1/projects/{pid}/director/reviews", headers=h_admin2)
    assert r.status_code == 404

# ---------------------------------------------------------------- due_goals 定时扫描
def _set_interval(app, project_id, minutes):
    with app.state.session_factory() as db:
        db.execute(update(Project).where(Project.id == project_id).values(director_review_interval_minutes=minutes))
        db.commit()


def test_due_goals_interval_running_agent_and_state(client, h_admin1, app):
    pid, gid = _make_goal(client, h_admin1, name="定时扫描")
    configure_agent(client, h_admin1)
    app.state.settings.llm_agents_enabled = True
    try:
        now = utcnow()
        with app.state.session_factory() as db:
            assert (pid, gid) in director_review.due_goals(
                db, interval_seconds=3600, settings=app.state.settings, now=now,
            )
            goal = db.get(Goal, gid)
            # 近期 running 复盘：跳过
            row = DirectorReview(
                firm_id=goal.firm_id, project_id=pid, goal_id=gid, trigger="scheduled",
                status="running", window_minutes=60, created_at=now - timedelta(minutes=1),
            )
            db.add(row)
            db.commit()
            assert (pid, gid) not in director_review.due_goals(
                db, interval_seconds=0, settings=app.state.settings, now=now,
            )
            # 已完成（或失败）的最近复盘在间隔内节流；超过间隔后重新到期
            row.status = "failed"
            row.error = "boom"
            row.created_at = now - timedelta(minutes=20)
            db.commit()
            assert (pid, gid) not in director_review.due_goals(
                db, interval_seconds=3600, settings=app.state.settings, now=now,
            )
            later = now + timedelta(minutes=50)
            assert (pid, gid) in director_review.due_goals(
                db, interval_seconds=3600, settings=app.state.settings, now=later,
            )

        # 项目级间隔生效：间隔 180 分钟 → 30 分钟后仍不到期，50 分钟后也不到；181 分钟后到期
        _set_interval(app, pid, 180)
        with app.state.session_factory() as db:
            row = db.scalar(select(DirectorReview).where(DirectorReview.goal_id == gid))
            row.created_at = now - timedelta(minutes=30)
            db.commit()
            assert (pid, gid) not in director_review.due_goals(
                db, interval_seconds=3600, settings=app.state.settings, now=now,
            )
            assert (pid, gid) in director_review.due_goals(
                db, interval_seconds=3600, settings=app.state.settings, now=now + timedelta(minutes=151),
            )

        # 0 = 关闭定时复盘：due_goals 跳过，扫描也不启动
        _set_interval(app, pid, 0)
        with app.state.session_factory() as db:
            assert (pid, gid) not in director_review.due_goals(
                db, interval_seconds=0, settings=app.state.settings, now=now + timedelta(days=10),
            )
        assert _director_review_scan_once(app) == 0
        # NULL 回退系统设置 interval_seconds
        _set_interval(app, pid, None)
        with app.state.session_factory() as db:
            row = db.scalar(select(DirectorReview).where(DirectorReview.goal_id == gid))
            row.created_at = now - timedelta(minutes=50)
            db.commit()
            assert (pid, gid) not in director_review.due_goals(
                db, interval_seconds=3600, settings=app.state.settings, now=now,
            )
            assert (pid, gid) in director_review.due_goals(
                db, interval_seconds=600, settings=app.state.settings, now=now,
            )

        # 属主未配置可用模型：跳过
        with app.state.session_factory() as db:
            settings = app.state.settings
            settings.llm_agents_enabled = False
            try:
                assert (pid, gid) not in director_review.due_goals(
                    db, interval_seconds=0, settings=settings, now=now,
                )
            finally:
                settings.llm_agents_enabled = True

        # 非「研究中」目标：跳过
        _set_state(client, gid, "已暂停")
        with app.state.session_factory() as db:
            assert (pid, gid) not in director_review.due_goals(
                db, interval_seconds=0, settings=app.state.settings, now=now,
            )
    finally:
        app.state.settings.llm_agents_enabled = False


def test_due_goals_skips_stale_running(client, h_admin1, app):
    pid, gid = _make_goal(client, h_admin1, name="超时running")
    configure_agent(client, h_admin1)
    app.state.settings.llm_agents_enabled = True
    try:
        now = utcnow()
        with app.state.session_factory() as db:
            goal = db.get(Goal, gid)
            db.add(DirectorReview(
                firm_id=goal.firm_id, project_id=pid, goal_id=gid, trigger="scheduled",
                status="running", window_minutes=60, created_at=now - timedelta(minutes=30),
            ))
            db.commit()
            # 超过 15 分钟的 running 不算阻塞，由启动时兜底标 failed
            assert (pid, gid) in director_review.due_goals(
                db, interval_seconds=0, settings=app.state.settings, now=now,
            )
    finally:
        app.state.settings.llm_agents_enabled = False


def test_main_scan_once_pushes_scheduled_review_event(client, h_admin1, app):
    pid, gid = _make_goal(client, h_admin1, name="调度扫描事件")
    configure_agent(client, h_admin1)
    called = []

    def handler(request):
        called.append(json.loads(request.content.decode("utf-8")))
        if any(m.get("role") == "tool" for m in called[-1]["messages"]):
            return _sse_response(*_sse_text("扫描复盘完成"))
        return _sse_response(*_sse_tool(
            "send_coordinator_message", {"purpose": "调度复盘", "message": "扫描触发的建议"}, call_id="s1",
        ))

    app.state.settings.director_review_interval_seconds = 3600
    with _roles_on(app, handler):
        # 最近有 20 分钟前的复盘 → 项目默认 60 分钟内不重复；改成 15 分钟间隔后到期
        with app.state.session_factory() as db:
            goal = db.get(Goal, gid)
            db.add(DirectorReview(
                firm_id=goal.firm_id, project_id=pid, goal_id=gid, trigger="scheduled",
                status="done", window_minutes=60, summary="旧复盘", created_at=utcnow() - timedelta(minutes=20),
                finished_at=utcnow() - timedelta(minutes=19),
            ))
            db.commit()
        assert _director_review_scan_once(app) == 0
        _set_interval(app, pid, 15)
        assert _director_review_scan_once(app) == 1
        _wait_idle()

    with app.state.session_factory() as db:
        rows = db.scalars(
            select(DirectorReview).where(DirectorReview.goal_id == gid).order_by(DirectorReview.id)
        ).all()
        assert len(rows) == 2
        latest = rows[-1]
        assert latest.trigger == "scheduled" and latest.status == "done" and latest.sent is True
        assert latest.summary == "扫描复盘完成"
        notice = db.get(CoordinatorNotice, latest.notice_id)
        assert notice.text == "【模型训练专家复盘】扫描触发的建议"
        event_msg = db.scalar(
            select(ProjectDirectorMessage).where(
                ProjectDirectorMessage.project_id == pid, ProjectDirectorMessage.role == "user",
            ).order_by(ProjectDirectorMessage.id.desc()).limit(1)
        )
        assert event_msg.content.startswith("【定时复盘事件】") and event_msg.user_id is None
    assert called

    # 关闭定时复盘后扫描不启动
    _set_interval(app, pid, 0)
    assert _director_review_scan_once(app) == 0


# ---------------------------------------------------------------- 通知原样投递
@pytest.mark.parametrize("prefix", [director_review.REVIEW_PREFIX, director_review.DIRECTOR_PREFIX])
def test_deliver_director_notice_verbatim(client, h_admin1, app, monkeypatch, prefix):
    from app.services import agent, chat_runtime, notices

    pid, gid = _make_goal(client, h_admin1, name="原样投递")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        db.add(CoordinatorNotice(goal_id=gid, firm_id=goal.firm_id,
                                 text=prefix + "请先核实实验 #1 再决定方向", state="排队中"))
        db.commit()
    jobs = []
    monkeypatch.setattr(agent, "sim_agent_ready", lambda *a: True)
    monkeypatch.setattr(chat_runtime, "coordinator_initial_params",
                        lambda goal_id, text, *a, **k: {"text": text, "tokens": []})
    monkeypatch.setattr(chat_runtime.hub, "submit_or_enqueue",
                        lambda key, fn, ctx, init: (jobs.append((key, ctx, init())), "created"))
    notices.deliver(app.state)
    assert len(jobs) == 1
    key, _ctx, params = jobs[0]
    assert key[0] == "coordinator" and key[1] == gid
    assert params["text"] == prefix + "请先核实实验 #1 再决定方向"
    assert "【平台事件" not in params["text"]


# ---------------------------------------------------------------- 工具与设置辅助
def test_send_to_coordinator_state_prefix_and_no_commit(client, h_admin1, app):
    pid, gid = _make_goal(client, h_admin1, name="发送中")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        notice = director_review.send_to_coordinator(db, goal, "  请核实实验 #1 的指标。  ")
        assert notice.id is not None
        assert notice.goal_id == gid and notice.firm_id == goal.firm_id
        assert notice.text == director_review.REVIEW_PREFIX + "请核实实验 #1 的指标。"
        assert notice.state == "排队中"
        # 未 commit：另一个会话/连接看不到该通知
        with app.state.session_factory() as db2:
            assert db2.scalar(select(CoordinatorNotice).where(CoordinatorNotice.id == notice.id)) is None
        db.commit()
    with app.state.session_factory() as db:
        assert db.get(CoordinatorNotice, notice.id) is not None

    _set_state(client, gid, "已暂停")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        n2 = director_review.send_to_coordinator(db, goal, "目标已暂停时的消息", prefix=director_review.DIRECTOR_PREFIX)
        assert n2.state == "仅记录"
        assert n2.text == director_review.DIRECTOR_PREFIX + "目标已暂停时的消息"
        with pytest.raises(ValueError):
            director_review.send_to_coordinator(db, goal, "   ")
        n3 = director_review.send_to_coordinator(db, goal, "长" * 5000)
        assert len(n3.text) <= len(director_review.REVIEW_PREFIX) + director_review.MAX_MESSAGE_CHARS
        assert "已截断" in n3.text


def test_director_initial_params_default_goal_and_review_link(client, h_admin1, app):
    """专家对话带当前查看目标（goal_id）时：默认发送目标 = 该目标，且自动关联该目标 running 的复盘行。"""
    import threading

    from app.services import chat_runtime
    from app.services import research_director_chat as director_chat

    pid, gid = _make_goal(client, h_admin1, name="默认目标复盘")
    configure_agent(client, h_admin1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        row = DirectorReview(
            firm_id=goal.firm_id, project_id=pid, goal_id=gid, trigger="manual", status="running",
            window_minutes=60,
        )
        db.add(row)
        db.commit()
        review_id = row.id
        # 无 goal_id：普通对话，不关联复盘
        plain = chat_runtime.director_initial_params(pid, "聊聊战略")
        assert "review_id" not in plain and "default_goal_id" not in plain
        params = chat_runtime.director_initial_params(pid, "复盘事件文本", gid)
        assert params["goal_id"] == gid and params["default_goal_id"] == gid
        assert params["review_id"] == review_id
        director_chat._pending_remove(pid, plain["tokens"] + params["tokens"])
        db.delete(row)
        db.commit()

    # 未传 goal_id 的专家对话正在运行：复盘事件排队进入当前回合，
    # send_coordinator_message 默认发给该复盘目标并回填 sent / notice_id
    gate, release = threading.Event(), threading.Event()
    calls = {"n": 0}

    def handler(request):
        body = json.loads(request.content.decode("utf-8"))
        calls["n"] += 1
        if calls["n"] == 1:
            gate.set()
            assert release.wait(5)
            return _sse_response(*_sse_text("先正常回答用户"))
        if any(m.get("role") == "tool" for m in body["messages"]):
            return _sse_response(*_sse_text("默认目标复盘完成"))
        return _sse_response(*_sse_tool(
            "send_coordinator_message", {"purpose": "默认目标", "message": "默认目标建议"}, call_id="d1",
        ))

    with _roles_on(app, handler):
        with app.state.session_factory() as db:
            project = db.get(Project, pid)
        ctx = {
            "app_state": app.state, "user_id": project.owner_id, "project_id": pid,
            "settings": app.state.settings, "transport": app.state.llm_transport,
        }
        chat_runtime.hub.submit_or_enqueue(
            ("director", pid), chat_runtime.director_turn, ctx,
            lambda: chat_runtime.director_initial_params(pid, "先聊项目战略"),
        )
        assert gate.wait(3)
        with app.state.session_factory() as db:
            res = director_review.trigger_review_via_chat(
                db, db.get(Project, pid), db.get(Goal, gid), trigger="scheduled",
                settings=app.state.settings, transport=app.state.llm_transport, app_state=app.state,
            )
        assert res["started"] is True and res.get("queued") is True
        review_id = res["review"]["id"]
        release.set()
        _wait_idle()
    with app.state.session_factory() as db:
        row = db.get(DirectorReview, review_id)
        assert row.status == "done", row.error
        assert row.sent is True and row.coordinator_message == "默认目标建议"
        assert row.summary == "默认目标复盘完成"
        notice = db.get(CoordinatorNotice, row.notice_id)
        assert notice.goal_id == gid
        assert notice.text == "【模型训练专家复盘】默认目标建议"
