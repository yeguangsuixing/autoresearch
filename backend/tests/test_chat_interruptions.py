"""对话停止 / 撤回排队消息测试。

覆盖：草稿 / 模型训练专家 / 执行者 Agent 的停止（空闲幂等、进行中停止、ChatTurn=stopped / SSE stopped 事件、
非 owner 拒绝），草稿 / 协调者 / 模型训练专家 / 执行者 Agent 的排队消息撤回（成功、已消费 409、不存在 404、
撤回后不再出现在后续 drain / 上下文中），以及执行者 Agent 既有 agent-messages/{seq}/cancel 回归。
"""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager

import httpx
from sqlalchemy import select

from app.models import (
    AuditLog,
    ChatTurn,
    Experiment,
    ExperimentAgentEvent,
    ExperimentAgentSession,
    Goal,
    GoalChatMessage,
    ProjectDirectorMessage,
)
from app.providers.llm import LLMClient
from app.services import chat_runtime, experiment_trace
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import _parse_sse, _sse_response, _sse_text


def _wait_idle(timeout=5.0):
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


def _new_draft(client, headers):
    r = client.post("/api/v1/projects/chat-drafts", headers=headers, json={"kind": "new"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _register_rt(key) -> chat_runtime.TurnRuntime:
    rt = chat_runtime.TurnRuntime(key)
    with chat_runtime.hub._lock:
        chat_runtime.hub._active[key] = rt
    return rt


def _drop_rt(key) -> None:
    with chat_runtime.hub._lock:
        chat_runtime.hub._active.pop(key, None)


def _post_draft_stream(client, headers, draft_id, payload):
    r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/messages/stream", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return _parse_sse(r.text)


def _events_of(rt) -> list[dict]:
    return [json.loads(chat_runtime.sse_format(ev).strip()[len("data: "):]) for ev in rt.events]


# ---------------------------------------------------------------- 1) 草稿停止：空闲幂等
def test_draft_stop_without_active_turn_is_idempotent(client, h_admin1):
    configure_agent(client, h_admin1)
    did = _new_draft(client, h_admin1)
    r = client.post(f"/api/v1/projects/chat-drafts/{did}/stop", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["active"] is False and body["stopping"] is False
    # 带可选原因也可调用（不会 422）
    r = client.post(
        f"/api/v1/projects/chat-drafts/{did}/stop", headers=h_admin1, json={"reason": "先停下"},
    )
    assert r.status_code == 200 and r.json()["stopping"] is False


def test_draft_stop_permissions(client, h_admin1, h_member1, h_admin2):
    configure_agent(client, h_admin1)
    did = _new_draft(client, h_admin1)
    url = f"/api/v1/projects/chat-drafts/{did}/stop"
    assert client.post(url, headers=h_member1, json={}).status_code == 404
    assert client.post(url, headers=h_admin2, json={}).status_code == 404
    assert client.post(url, json={}).status_code == 401


# ---------------------------------------------------------------- 2) 草稿停止：进行中回合 → stopped
def test_draft_stop_active_turn_records_stopped_and_events(client, h_admin1, app):
    configure_agent(client, h_admin1)
    did = _new_draft(client, h_admin1)
    gate, release = threading.Event(), threading.Event()

    def handler(request):
        gate.set()
        assert release.wait(5)
        return _sse_response(*_sse_text("已生成的正文", pieces=4))

    with _roles_on(app, handler):
        ctx = {
            "app_state": app.state, "user_id": _me(client, h_admin1)["id"], "draft_id": did,
            "settings": app.state.settings, "transport": app.state.llm_transport,
        }
        rt, action = chat_runtime.hub.submit_or_enqueue(
            ("draft", did), chat_runtime.draft_turn, ctx,
            lambda: {"text": "帮我写个项目", "answer": None, "question_id": None},
        )
        assert action == "created" and gate.wait(3)
        r = client.post(
            f"/api/v1/projects/chat-drafts/{did}/stop", headers=h_admin1,
            json={"reason_code": "manual", "reason_label": "手动停止", "note": "先核对日志", "reason": "先核对日志"},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["active"] is True and body["stopping"] is True
        assert body["reason_code"] == "manual" and body["reason_label"] == "手动停止"
        assert body["note"] == "先核对日志"
        assert rt.stop_requested() is True
        assert rt.stop_info()["note"] == "先核对日志"

        release.set()
        assert rt.worker_done.wait(8)

    events = _events_of(rt)
    types = [e["type"] for e in events]
    assert "stopped" in types and types[-1] == "done", events
    stopped = next(e for e in events if e["type"] == "stopped")
    assert stopped["reason_code"] == "manual" and stopped["reason_label"] == "手动停止"
    done = events[-1]
    assert done["stopped"] is True

    with app.state.session_factory() as db:
        turn = db.scalar(
            select(ChatTurn).where(ChatTurn.kind == "draft", ChatTurn.target_id == did).order_by(ChatTurn.id.desc())
        )
        assert turn is not None and turn.status == "stopped"
        audit = db.scalar(
            select(AuditLog).where(AuditLog.action == "draft.chat.stop").order_by(AuditLog.id.desc())
        )
        assert audit is not None and audit.detail.get("draft_id") == did
        assert audit.detail.get("reason_code") == "manual"

    draft = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    assert draft["generating"] is False
    assistant = [m for m in draft["messages"] if m["role"] == "assistant" and m.get("agent")]
    assert assistant and "本轮已停止：手动停止" in assistant[-1]["content"]
    assert "先核对日志" in assistant[-1]["content"]


def test_draft_stop_preserves_queued_message_without_continuing(client, h_admin1, app):
    configure_agent(client, h_admin1)
    did = _new_draft(client, h_admin1)
    gate, release = threading.Event(), threading.Event()
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        gate.set()
        assert release.wait(5)
        return _sse_response(*_sse_text("第一轮"))

    with _roles_on(app, handler):
        ctx = {
            "app_state": app.state, "user_id": _me(client, h_admin1)["id"], "draft_id": did,
            "settings": app.state.settings, "transport": app.state.llm_transport,
        }
        rt, action = chat_runtime.hub.submit_or_enqueue(
            ("draft", did), chat_runtime.draft_turn, ctx,
            lambda: {"text": "开始", "answer": None, "question_id": None},
        )
        assert action == "created" and gate.wait(3)
        r = client.post(
            f"/api/v1/projects/chat-drafts/{did}/messages/queue", headers=h_admin1, json={"text": "排队补充"},
        )
        assert r.status_code == 200 and r.json()["active"] is True and r.json()["queued"] == 1
        assert client.post(f"/api/v1/projects/chat-drafts/{did}/stop", headers=h_admin1, json={}).status_code == 200
        release.set()
        assert rt.worker_done.wait(8)

    # 排队消息保留为草稿中的用户消息，且没有发起第二轮模型请求
    assert len(calls) == 1
    draft = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    users = [m["content"] for m in draft["messages"] if m["role"] == "user"]
    assert users == ["开始", "排队补充"]
    assert not any(e.get("type") == "user_message" and e.get("content") == "排队补充" for e in _events_of(rt))


# ---------------------------------------------------------------- 3) 模型训练专家停止
def test_director_stop_idle_and_permissions(client, h_admin1, h_member1, h_admin2, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="模型训练专家停止项目")
    pid = p["id"]
    url = f"/api/v1/projects/{pid}/director-chat/stop"
    assert client.post(url, headers=h_admin1, json={}).json()["active"] is False

    assert client.post(url, headers=h_admin2, json={}).status_code == 404
    assert client.post(url, json={}).status_code == 401
    assert client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True}).status_code == 200
    assert client.post(url, headers=h_member1, json={}).status_code == 403


def test_director_stop_active_turn_marks_stopped(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="模型训练专家停止进行中项目")
    pid = p["id"]
    gate, release = threading.Event(), threading.Event()

    def handler(request):
        gate.set()
        assert release.wait(5)
        return _sse_response(*_sse_text("模型训练专家已生成", pieces=4))

    with _roles_on(app, handler):
        ctx = {
            "app_state": app.state, "user_id": _me(client, h_admin1)["id"], "project_id": pid,
            "goal_id": None, "settings": app.state.settings, "transport": app.state.llm_transport,
        }
        rt, action = chat_runtime.hub.submit_or_enqueue(
            ("director", pid), chat_runtime.director_turn, ctx,
            lambda: chat_runtime.director_initial_params(pid, "分析一下当前策略"),
        )
        assert action == "created" and gate.wait(3)
        r = client.post(
            f"/api/v1/projects/{pid}/director-chat/stop", headers=h_admin1,
            json={"reason": "方向要调整", "reason_code": "direction", "reason_label": "方向调整"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["active"] is True and r.json()["stopping"] is True
        assert rt.stop_requested() is True
        release.set()
        assert rt.worker_done.wait(8)

    events = _events_of(rt)
    types = [e["type"] for e in events]
    assert "stopped" in types and types[-1] == "done"
    stopped = next(e for e in events if e["type"] == "stopped")
    assert stopped["reason_code"] == "direction" and stopped["note"] == "方向要调整"
    assert events[-1]["stopped"] is True

    with app.state.session_factory() as db:
        turn = db.scalar(
            select(ChatTurn).where(ChatTurn.kind == "director", ChatTurn.target_id == pid).order_by(ChatTurn.id.desc())
        )
        assert turn is not None and turn.status == "stopped"
        audit = db.scalar(
            select(AuditLog).where(AuditLog.action == "project.director_chat.stop").order_by(AuditLog.id.desc())
        )
        assert audit is not None and audit.detail.get("project_id") == pid

    deadline = time.time() + 5
    msgs = []
    while time.time() < deadline:
        msgs = client.get(f"/api/v1/projects/{pid}/director/messages", headers=h_admin1).json()["messages"]
        if any(m["role"] == "assistant" for m in msgs):
            break
        time.sleep(0.03)
    assistant = [m for m in msgs if m["role"] == "assistant"]
    assert assistant and "本轮已停止：方向调整" in assistant[-1]["content"]
    assert "方向要调整" in assistant[-1]["content"]


# ---------------------------------------------------------------- 4) 执行者 Agent 停止
def _create_exp(app, client, headers, *, name="停止实验项目", session_status="running"):
    configure_agent(client, headers, context_tokens=32000)
    project = create_project(client, headers, name=name)
    goal_dto = create_goal(client, headers, project["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书：测试实验", state="running",
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id
        if session_status is not None:
            db.add(ExperimentAgentSession(
                firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp_id,
                status=session_status, model="mock", context={}, summary="", error="",
            ))
            db.commit()
        return goal_dto["id"], exp_id


def test_experiment_agent_stop_idle_returns_inactive(client, h_admin1, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1, name="实验空闲停止", session_status="done")
    r = client.post(f"/api/v1/experiments/{exp_id}/agent-stop", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["active"] is False and body["stopping"] is False


def test_experiment_agent_stop_cooperative_mid_stream(client, h_admin1, app, monkeypatch):
    _goal_id, exp_id = _create_exp(app, client, h_admin1, name="实验协作停止")
    app.state.settings.llm_agents_enabled = True
    gate, release = threading.Event(), threading.Event()

    def stream(self, messages, *, tools=None, temperature=0.4, max_tokens=1200, on_empty_retry=None, observer=None):
        yield "text", "先检查工作目录"
        gate.set()
        assert release.wait(8)
        yield "text", "，继续修改"
        yield "done", {
            "content": "先检查工作目录，继续修改", "reasoning": "", "tool_calls": [],
            "model": "fake", "finish_reason": "stop",
        }

    monkeypatch.setattr(LLMClient, "chat_stream", stream)
    result_box = {}

    def run_agent():
        try:
            from app.services.agent import experiment_workspace_agent

            with app.state.session_factory() as db:
                goal = db.get(Goal, db.get(Experiment, exp_id).goal_id)
                exp = db.get(Experiment, exp_id)
                result_box["out"] = experiment_workspace_agent(
                    db, goal, exp, idea=None, settings=app.state.settings, transport=None,
                )
                db.commit()
        except Exception as exc:  # noqa: BLE001
            result_box["err"] = exc

    thread = threading.Thread(target=run_agent, daemon=True)
    thread.start()
    try:
        assert gate.wait(5), "agent did not start streaming"
        r = client.post(
            f"/api/v1/experiments/{exp_id}/agent-stop", headers=h_admin1,
            json={"reason_code": "manual", "reason_label": "手动停止", "reason": "不需要了"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["active"] is True and r.json()["stopping"] is True
        assert experiment_trace.stop_requested(exp_id) is True
        release.set()
        thread.join(15)
        assert not thread.is_alive()
    finally:
        release.set()
        app.state.settings.llm_agents_enabled = False

    assert "err" not in result_box, result_box.get("err")
    result, run = result_box["out"]
    assert result is not None and result.get("stopped") is True
    assert result.get("decision") == "abort"
    assert run is not None and run.status == "stopped"

    with app.state.session_factory() as db:
        row = db.scalar(select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp_id))
        assert row is not None and row.status == "stopped"
        events = db.scalars(
            select(ExperimentAgentEvent)
            .where(ExperimentAgentEvent.experiment_id == exp_id)
            .order_by(ExperimentAgentEvent.seq)
        ).all()
        status_events = [e for e in events if e.type == "status" and (e.data or {}).get("meta", {}).get("kind") == "stopped"]
        assert status_events and status_events[-1].data.get("status") == "stopped"
        assistant = [e for e in events if e.type == "assistant"]
        assert assistant and "先检查工作目录" in (assistant[-1].data or {}).get("content", "")
        assert assistant[-1].data.get("partial") is False


def test_experiment_agent_stop_before_loop_exits_without_calling_model(client, h_admin1, app, monkeypatch):
    _goal_id, exp_id = _create_exp(app, client, h_admin1, name="实验预停止")
    app.state.settings.llm_agents_enabled = True
    calls = []

    def stream(self, messages, **kwargs):  # pragma: no cover - 不应被调用
        calls.append(messages)
        yield "done", {"content": "x", "tool_calls": [], "model": "fake", "finish_reason": "stop"}

    monkeypatch.setattr(LLMClient, "chat_stream", stream)
    with app.state.session_factory() as db:
        res = experiment_trace.request_stop(db, exp_id, reason_code="manual", reason_label="手动停止")
        db.commit()
    assert res["requested"] is True
    try:
        with app.state.session_factory() as db:
            goal = db.get(Goal, db.get(Experiment, exp_id).goal_id)
            exp = db.get(Experiment, exp_id)
            from app.services.agent import experiment_workspace_agent

            result, run = experiment_workspace_agent(
                db, goal, exp, idea=None, settings=app.state.settings, transport=None,
            )
            db.commit()
    finally:
        app.state.settings.llm_agents_enabled = False
    assert calls == []
    assert result is not None and result.get("stopped") is True
    assert run is not None and run.status == "stopped"
    with app.state.session_factory() as db:
        row = db.scalar(select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp_id))
        assert row is not None and row.status == "stopped"


# ---------------------------------------------------------------- 5) 排队消息撤回：草稿
def test_draft_queue_cancel_removes_message_and_409_404(client, h_admin1, app):
    configure_agent(client, h_admin1)
    did = _new_draft(client, h_admin1)
    key = ("draft", did)
    rt = _register_rt(key)
    try:
        r = client.post(
            f"/api/v1/projects/chat-drafts/{did}/messages/queue", headers=h_admin1,
            json={"text": "排队消息一"},
        )
        assert r.status_code == 200 and r.json() == {"ok": True, "active": True, "queued": 1}
        draft = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
        queued = draft["queued_messages"]
        assert len(queued) == 1 and queued[0]["content"] == "排队消息一"
        index = queued[0]["index"]
        assert rt.pending_snapshot() == ["排队消息一"]

        r = client.delete(
            f"/api/v1/projects/chat-drafts/{did}/messages/{index}/queue", headers=h_admin1,
        )
        assert r.status_code == 200, r.text
        assert r.json()["cancelled"] is True
        # 从内存队列移除，后续 drain 不会再带出
        assert rt.pending_snapshot() == []
        assert rt.drain() == []
        with app.state.session_factory() as db:
            from app.models import ConversationDraft

            row = db.get(ConversationDraft, did)
            assert not any(isinstance(m, dict) and m.get("status") == "queued" for m in row.messages)

        # 再次撤回同一位置 → 404（消息已不在）
        assert client.delete(
            f"/api/v1/projects/chat-drafts/{did}/messages/{index}/queue", headers=h_admin1,
        ).status_code == 404

        # 已发送消息（非 queued）→ 409
        r = client.post(
            f"/api/v1/projects/chat-drafts/{did}/messages/queue", headers=h_admin1,
            json={"text": "排队消息二"},
        )
        assert r.status_code == 200
        index2 = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()["queued_messages"][0]["index"]
        # 模拟已被 drain 进本轮请求：消息出队且占位变成普通用户消息
        rt.drain()
        with app.state.session_factory() as db:
            from app.models import ConversationDraft

            row = db.get(ConversationDraft, did)
            msgs = list(row.messages or [])
            msgs[index2] = {"role": "user", "content": "排队消息二"}
            row.messages = msgs
            db.commit()
        r = client.delete(f"/api/v1/projects/chat-drafts/{did}/messages/{index2}/queue", headers=h_admin1)
        assert r.status_code == 409 and "无法撤回" in r.json()["detail"]
        assert client.delete(f"/api/v1/projects/chat-drafts/{did}/messages/9999/queue", headers=h_admin1).status_code == 404
    finally:
        _drop_rt(key)
        rt.finish()


# ---------------------------------------------------------------- 6) 排队消息撤回：协调者
def test_coordinator_queue_cancel_removes_from_queue_and_context(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="协调撤回项目")
    g = create_goal(client, h_admin1, p["id"], name="协调撤回目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    data = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1).json()
    sid = data["session_id"]
    key = ("coordinator", gid, sid)
    rt = _register_rt(key)
    try:
        r = client.post(
            f"/api/v1/goals/{gid}/coordinator/messages/queue", headers=h_admin1, json={"text": "先别派新实验"},
        )
        assert r.status_code == 200 and r.json() == {"ok": True, "active": True, "queued": 1}
        with app.state.session_factory() as db:
            msg = db.scalar(
                select(GoalChatMessage).where(
                    GoalChatMessage.goal_id == gid, GoalChatMessage.content == "先别派新实验"
                )
            )
            assert msg is not None and msg.status == "queued"
            msg_id = msg.id
        assert rt.pending_snapshot() == ["先别派新实验"]

        r = client.delete(f"/api/v1/goals/{gid}/coordinator/messages/{msg_id}/queue", headers=h_admin1)
        assert r.status_code == 200, r.text
        assert r.json()["cancelled"] is True
        assert rt.pending_snapshot() == [] and rt.drain_entries() == []
        with app.state.session_factory() as db:
            assert db.get(GoalChatMessage, msg_id).status == "cancelled"

        # 已撤回再撤 → 409
        r = client.delete(
            f"/api/v1/goals/{gid}/coordinator/messages/{msg_id}/queue?session_id={sid}", headers=h_admin1,
        )
        assert r.status_code == 409 and "无法撤回" in r.json()["detail"]
        # 不存在 → 404
        assert client.delete(
            f"/api/v1/goals/{gid}/coordinator/messages/999999/queue", headers=h_admin1,
        ).status_code == 404

        # 已发送（非 queued）消息 → 409
        with app.state.session_factory() as db:
            goal_row = db.get(Goal, gid)
            sent = GoalChatMessage(
                firm_id=goal_row.firm_id, goal_id=gid, user_id=goal_row.project.owner_id, role="user",
                content="已发送消息", status="sent", session_id=sid,
            )
            db.add(sent)
            db.commit()
            sent_id = sent.id
        r = client.delete(f"/api/v1/goals/{gid}/coordinator/messages/{sent_id}/queue", headers=h_admin1)
        assert r.status_code == 409 and "已进入本轮请求" in r.json()["detail"]
    finally:
        _drop_rt(key)
        rt.finish()


# ---------------------------------------------------------------- 7) 排队消息撤回：模型训练专家
def test_director_queue_cancel_removes_message_and_409_404(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="模型训练专家撤回项目")
    pid = p["id"]
    key = ("director", pid)
    rt = _register_rt(key)
    try:
        r = client.post(
            f"/api/v1/projects/{pid}/director/messages/queue", headers=h_admin1, json={"text": "先看看方案"},
        )
        assert r.status_code == 200 and r.json() == {"ok": True, "active": True, "queued": 1}
        with app.state.session_factory() as db:
            msg = db.scalar(
                select(ProjectDirectorMessage).where(
                    ProjectDirectorMessage.project_id == pid, ProjectDirectorMessage.content == "先看看方案"
                )
            )
            assert msg is not None and msg.status == "queued"
            msg_id = msg.id
        assert rt.pending_snapshot() == ["先看看方案"]

        r = client.delete(f"/api/v1/projects/{pid}/director/messages/{msg_id}/queue", headers=h_admin1)
        assert r.status_code == 200, r.text
        assert r.json()["cancelled"] is True
        assert rt.pending_snapshot() == [] and rt.drain() == []
        with app.state.session_factory() as db:
            assert db.get(ProjectDirectorMessage, msg_id).status == "cancelled"

        r = client.delete(f"/api/v1/projects/{pid}/director/messages/{msg_id}/queue", headers=h_admin1)
        assert r.status_code == 409 and "无法撤回" in r.json()["detail"]
        assert client.delete(
            f"/api/v1/projects/{pid}/director/messages/999999/queue", headers=h_admin1,
        ).status_code == 404
    finally:
        _drop_rt(key)
        rt.finish()


# ---------------------------------------------------------------- 8) 执行者 Agent 排队撤回回归
def test_experiment_agent_cancel_endpoint_regression(client, h_admin1, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1, name="实验撤回回归")
    r = client.post(
        f"/api/v1/experiments/{exp_id}/agent-messages", headers=h_admin1, json={"text": "调整 batch"},
    )
    assert r.status_code == 200, r.text
    seq = r.json()["seq"]
    r = client.post(f"/api/v1/experiments/{exp_id}/agent-messages/{seq}/cancel", headers=h_admin1)
    assert r.status_code == 200 and r.json() == {"ok": True, "seq": seq, "status": "cancelled"}
    with app.state.session_factory() as db:
        ev = db.scalar(
            select(ExperimentAgentEvent).where(
                ExperimentAgentEvent.experiment_id == exp_id, ExperimentAgentEvent.seq == seq,
            )
        )
        assert ev is not None and (ev.data or {}).get("status") == "cancelled"
        assert experiment_trace.claim_queued_messages(db, exp_id) == []
    # 重复撤回 409；不存在 404
    assert client.post(f"/api/v1/experiments/{exp_id}/agent-messages/{seq}/cancel", headers=h_admin1).status_code == 409
    assert client.post(f"/api/v1/experiments/{exp_id}/agent-messages/999/cancel", headers=h_admin1).status_code == 404
