import json
import threading
import time
from contextlib import contextmanager

import httpx
import pytest

from app.core.config import Settings
from app.models import Goal, Project
from app.services import chat_runtime
from app.services import coordinator as coord_svc
from tests.conftest import configure_agent, create_goal, create_project, mark_contract_ok
from tests.test_agent_llm import _parse_sse, _sse_response, _sse_text, _sse_tool


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'chat_runtime.db'}",
        sim_autostart=False,
        seed_demo=False,
        jwt_secret="test-secret-key-for-jwt-signing-0123456789",
        fernet_secret="test-fernet-secret-0123456789",
        frontend_dist=str(tmp_path / "no-dist"),
        workspace_dir=str(tmp_path / "workspaces"),
        llm_timeout_seconds=5.0,
        llm_max_retries=0,
        llm_retry_backoff_seconds=0.0,
        llm_agents_enabled=False,
    )


def _wait_idle(timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not chat_runtime.hub.active_keys():
            return
        time.sleep(0.02)
    raise AssertionError(f"background turns still active: {chat_runtime.hub.active_keys()}")


@pytest.fixture
def install_llm(app):
    def install(handler):
        app.state.llm_transport = httpx.MockTransport(handler)
        return app.state.llm_transport

    yield install
    _wait_idle()
    app.state.llm_transport = None


@pytest.fixture
def enable_roles(app):
    app.state.settings.llm_agents_enabled = True
    yield
    _wait_idle()
    app.state.settings.llm_agents_enabled = False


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


def _start_draft_turn(app, client, headers, draft_id, text, *, answer=None, question_id=None):
    ctx = {
        "app_state": app.state, "user_id": _me(client, headers)["id"], "draft_id": draft_id,
        "settings": app.state.settings, "transport": getattr(app.state, "llm_transport", None),
    }
    return chat_runtime.hub.submit_or_enqueue(
        ("draft", draft_id), chat_runtime.draft_turn, ctx,
        lambda: {"text": text, "answer": answer, "question_id": question_id},
    )


def _default_sid(app, goal_id):
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        sid = coord_svc.ensure_default_session(db, goal_id, goal.firm_id).id
        db.commit()
        return sid


def _start_coordinator_turn(app, client, headers, goal_id, text):
    sid = _default_sid(app, goal_id)
    ctx = {
        "app_state": app.state, "user_id": _me(client, headers)["id"], "goal_id": goal_id,
        "session_id": sid,
        "settings": app.state.settings, "transport": getattr(app.state, "llm_transport", None),
    }
    return chat_runtime.hub.submit_or_enqueue(
        ("coordinator", goal_id, sid), chat_runtime.coordinator_turn, ctx,
        lambda: chat_runtime.coordinator_initial_params(goal_id, text, sid), enqueue_text=text,
    )


def _new_draft(client, headers):
    r = client.post("/api/v1/projects/chat-drafts", headers=headers, json={"kind": "new"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _goal(client, headers, name):
    p = create_project(client, headers, name=name)
    g = create_goal(client, headers, p["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    assert client.post(f"/api/v1/goals/{g['id']}/start", headers=headers).status_code == 200
    return p, g


def _post_draft_stream(client, headers, draft_id, payload):
    r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/messages/stream", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return _parse_sse(r.text)


def _post_coord_stream(client, headers, goal_id, payload):
    r = client.post(f"/api/v1/goals/{goal_id}/coordinator/messages/stream", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return _parse_sse(r.text)


def _wait_coord_messages(client, headers, goal_id, count, timeout=6.0):
    deadline = time.time() + timeout
    msgs = []
    while time.time() < deadline:
        data = client.get(f"/api/v1/goals/{goal_id}/coordinator/messages", headers=headers).json()
        msgs = data["messages"]
        if len(msgs) == count and all(m["id"] for m in msgs):
            return msgs
        time.sleep(0.03)
    raise AssertionError(f"coordinator messages not saved: {msgs}")


# ---------- 草稿对话：不降级 ----------
def test_draft_stream_without_real_model_reports_error(client, h_admin1):
    did = _new_draft(client, h_admin1)
    events = _post_draft_stream(client, h_admin1, did, {"text": "你好"})
    assert events and events[-1]["type"] == "error"
    err = events[-1]["error"]
    assert "未启用真实模型" in err
    assert "不会降级为规则模板" in err and "Agent 设置" in err
    assert not any(e["type"] == "done" for e in events)
    # 不能把规则模板的答复写进草稿
    detail = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    assert not any(m.get("role") == "assistant" and "你好" in str(m.get("content") or "") for m in detail["messages"][1:])


def test_draft_stream_enabled_but_unconfigured_returns_409(client, h_admin1, enable_roles):
    did = _new_draft(client, h_admin1)
    r = client.post(f"/api/v1/projects/chat-drafts/{did}/messages/stream", headers=h_admin1, json={"text": "你好"})
    assert r.status_code == 409, r.text
    assert "AGENT_NOT_CONFIGURED" in r.text and "Agent 设置" in r.text


# ---------- 草稿对话：排队消息 ----------
def test_draft_queued_message_during_tool_round(client, h_admin1, app, install_llm, enable_roles):
    configure_agent(client, h_admin1)
    did = _new_draft(client, h_admin1)
    calls = []
    queued = {}

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            queued["res"] = chat_runtime.hub.enqueue(("draft", did), "环境改成 CPU 8 核")
            return _sse_response(*_sse_tool("read_profile", {"purpose": "核对当前档案"}, call_id="rp1"))
        msgs = body["messages"]
        idx = next(i for i, m in enumerate(msgs) if m["role"] == "tool")
        assert msgs[idx]["tool_call_id"] == "rp1"
        assert msgs[idx + 1] == {"role": "user", "content": "环境改成 CPU 8 核"}
        return _sse_response(*_sse_text("已核对并记录补充要求。"))

    install_llm(handler)
    events = _post_draft_stream(client, h_admin1, did, {"text": "现在档案是什么？"})
    assert queued["res"] == (True, 1)
    assert len(calls) == 2
    types = [e["type"] for e in events]
    assert "tool_result" in types and "user_message" in types and types[-1] == "done"
    um = next(e for e in events if e["type"] == "user_message")
    assert um["content"] == "环境改成 CPU 8 核"
    i_res = types.index("tool_result")
    i_um = types.index("user_message")
    i_text = max(i for i, t in enumerate(types) if t == "text")
    assert i_res < i_um < i_text
    done = events[-1]
    msgs = done["draft"]["messages"]
    assert [m["role"] for m in msgs[-3:]] == ["tool", "user", "assistant"]
    assert msgs[-2] == {"role": "user", "content": "环境改成 CPU 8 核"}
    assert "已核对" in msgs[-1]["content"]
    reloaded = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    assert reloaded["generating"] is False
    assert reloaded["messages"] == msgs
    assert chat_runtime.hub.get(("draft", did)) is None


def test_draft_queued_message_during_final_answer_continues(client, h_admin1, app, install_llm, enable_roles):
    configure_agent(client, h_admin1)
    did = _new_draft(client, h_admin1)
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            chat_runtime.hub.enqueue(("draft", did), "还有补充要求")
            return _sse_response(*_sse_text("第一段"))
        msgs = body["messages"]
        assert msgs[-2] == {"role": "assistant", "content": "第一段"}
        assert msgs[-1] == {"role": "user", "content": "还有补充要求"}
        return _sse_response(*_sse_text("第二段"))

    install_llm(handler)
    events = _post_draft_stream(client, h_admin1, did, {"text": "开始"})
    assert len(calls) == 2
    um = [e for e in events if e["type"] == "user_message"]
    assert [e["content"] for e in um] == ["还有补充要求"]
    i_um = next(i for i, e in enumerate(events) if e["type"] == "user_message")
    before = "".join(e["delta"] for e in events[:i_um] if e["type"] == "text")
    after = "".join(e["delta"] for e in events[i_um:] if e["type"] == "text")
    assert before == "第一段" and after == "第二段"
    done = events[-1]
    assert done["type"] == "done"
    msgs = done["draft"]["messages"]
    assert [(m["role"], m.get("content")) for m in msgs[1:]] == [
        ("user", "开始"), ("assistant", "第一段"), ("user", "还有补充要求"), ("assistant", "第二段"),
    ]


def test_draft_queued_message_skips_ask_user(client, h_admin1, app, install_llm, enable_roles):
    configure_agent(client, h_admin1)
    did = _new_draft(client, h_admin1)
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            chat_runtime.hub.enqueue(("draft", did), "直接告诉你：语音降噪项目")
            return _sse_response(*_sse_tool("ask_user", {
                "questions": [{"question": "什么任务？"}], "purpose": "确认任务",
            }, call_id="ask_skip"))
        msgs = body["messages"]
        idx = next(i for i, m in enumerate(msgs) if m["role"] == "assistant" and m.get("tool_calls"))
        assert msgs[idx + 1]["role"] == "tool" and msgs[idx + 1]["tool_call_id"] == "ask_skip"
        assert "未回答" in msgs[idx + 1]["content"]
        assert msgs[idx + 2] == {"role": "user", "content": "直接告诉你：语音降噪项目"}
        return _sse_response(*_sse_text("明白了。"))

    install_llm(handler)
    events = _post_draft_stream(client, h_admin1, did, {"text": "帮我建个项目"})
    types = [e["type"] for e in events]
    assert "question" not in types
    assert any(e["type"] == "tool_result" and e["name"] == "ask_user" and e["ok"] is False for e in events)
    um = [e for e in events if e["type"] == "user_message"]
    assert [e["content"] for e in um] == ["直接告诉你：语音降噪项目"]
    done = events[-1]
    assert done["type"] == "done" and done["pending_question"] is None
    msgs = done["draft"]["messages"]
    assert msgs[-2] == {"role": "user", "content": "直接告诉你：语音降噪项目"}
    assert msgs[-1]["role"] == "assistant" and msgs[-1]["content"] == "明白了。"
    assert done["draft"]["pending_question"] is None
    assert len(calls) == 2


def test_draft_error_persists_user_and_drained_queued(client, h_admin1, app, install_llm, enable_roles):
    configure_agent(client, h_admin1)
    did = _new_draft(client, h_admin1)
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        chat_runtime.hub.enqueue(("draft", did), "出错时排队")
        return httpx.Response(500, json={"error": {"message": "upstream down"}})

    install_llm(handler)
    events = _post_draft_stream(client, h_admin1, did, {"text": "原始消息"})
    assert len(calls) == 1
    um = [e for e in events if e["type"] == "user_message"]
    assert [e["content"] for e in um] == ["出错时排队"]
    assert events[-1]["type"] == "error" and "HTTP 500" in events[-1]["error"]
    assert not any(e["type"] == "done" for e in events)
    draft = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    assert draft["generating"] is False
    users = [m["content"] for m in draft["messages"] if m["role"] == "user"]
    assert users == ["原始消息", "出错时排队"]
    assert not any(m["role"] == "assistant" and m.get("agent") for m in draft["messages"])
    assert chat_runtime.hub.get(("draft", did)) is None


# ---------- 草稿对话：后台执行、重连与排队接口 ----------
def test_draft_background_turn_survives_disconnect_and_reconnect(client, h_admin1, app, install_llm, enable_roles):
    configure_agent(client, h_admin1)
    did = _new_draft(client, h_admin1)
    gate1, release1 = threading.Event(), threading.Event()
    gate2, release2 = threading.Event(), threading.Event()
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            gate1.set()
            assert release1.wait(5)
            return _sse_response(*_sse_tool("read_profile", {"purpose": "核对档案"}, call_id="rp1"))
        gate2.set()
        assert release2.wait(5)
        return _sse_response(*_sse_text("后台完成的回复"))

    install_llm(handler)
    rt, action = _start_draft_turn(app, client, h_admin1, did, "刷新后还要继续")
    assert action == "created"
    assert gate1.wait(3)
    draft = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    assert draft["generating"] is True
    assert draft["messages"][-1] == {"role": "user", "content": "刷新后还要继续"}

    release1.set()
    assert gate2.wait(3)
    # 模拟断开：读取事件后关闭生成器，不影响后台回合
    gen = chat_runtime.sse_events(rt)
    gen.close()
    draft = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    assert draft["generating"] is True and any(m["role"] == "tool" for m in draft["messages"])

    # 回合进行中回答提问 → 409
    r = client.post(
        f"/api/v1/projects/chat-drafts/{did}/messages/stream", headers=h_admin1,
        json={"answer": "好的", "question_id": "q1"},
    )
    assert r.status_code == 409 and "正在生成中" in r.json()["detail"]

    out = {}

    def consume():
        resp = client.get(f"/api/v1/projects/chat-drafts/{did}/stream", headers=h_admin1)
        out["status"] = resp.status_code
        out["events"] = _parse_sse(resp.text)

    t = threading.Thread(target=consume)
    t.start()
    time.sleep(0.1)
    assert chat_runtime.hub.is_active(("draft", did))
    release2.set()
    t.join(10)
    assert out["status"] == 200
    events = out["events"]
    types = [e["type"] for e in events]
    assert "tool_call" in types and "tool_result" in types and "text" in types and types[-1] == "done"
    done = events[-1]
    assert done["draft"]["messages"][-1]["role"] == "assistant"
    assert done["draft"]["messages"][-1]["content"] == "后台完成的回复"

    final = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    assert final["generating"] is False
    assert final["messages"][-1]["content"] == "后台完成的回复"
    assert chat_runtime.hub.get(("draft", did)) is None
    idle = client.get(f"/api/v1/projects/chat-drafts/{did}/stream", headers=h_admin1)
    assert idle.status_code == 200
    assert _parse_sse(idle.text) == [{"type": "idle"}]


def test_draft_queue_endpoint_states_permissions_and_http_queue(client, h_admin1, h_member1, h_admin2, app, install_llm, enable_roles):
    configure_agent(client, h_admin1)
    did = _new_draft(client, h_admin1)
    url = f"/api/v1/projects/chat-drafts/{did}/messages/queue"
    r = client.post(url, headers=h_admin1, json={"text": "空闲消息"})
    assert r.status_code == 200 and r.json() == {"ok": True, "active": False, "queued": 0}
    assert client.post(url, headers=h_admin1, json={"text": "   "}).status_code == 422
    assert client.post(url, headers=h_member1, json={"text": "hi"}).status_code == 404
    assert client.post(url, headers=h_admin2, json={"text": "hi"}).status_code == 404
    assert client.get(f"/api/v1/projects/chat-drafts/{did}/stream", headers=h_member1).status_code == 404
    idle = client.get(f"/api/v1/projects/chat-drafts/{did}/stream", headers=h_admin1)
    assert idle.status_code == 200 and _parse_sse(idle.text) == [{"type": "idle"}]
    assert client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()["generating"] is False

    gate, release = threading.Event(), threading.Event()
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            gate.set()
            assert release.wait(5)
            return _sse_response(*_sse_text("第一轮"))
        return _sse_response(*_sse_text("第二轮"))

    install_llm(handler)
    rt, action = _start_draft_turn(app, client, h_admin1, did, "开始")
    assert action == "created" and gate.wait(3)
    r = client.post(url, headers=h_admin1, json={"text": "排队一"})
    assert r.json() == {"ok": True, "active": True, "queued": 1}
    r = client.post(url, headers=h_admin1, json={"text": "排队二"})
    assert r.json() == {"ok": True, "active": True, "queued": 2}
    draft = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    assert [m["content"] for m in draft["messages"] if m["role"] == "user"] == ["开始"]
    release.set()
    assert rt.worker_done.wait(6)
    assert len(calls) == 2
    last_msgs = calls[1]["messages"]
    assert last_msgs[-3] == {"role": "assistant", "content": "第一轮"}
    assert last_msgs[-2] == {"role": "user", "content": "排队一"}
    assert last_msgs[-1] == {"role": "user", "content": "排队二"}
    events = [json.loads(chat_runtime.sse_format(ev).strip()[len("data: "):]) for ev in rt.events]
    assert [e["content"] for e in events if e["type"] == "user_message"] == ["排队一", "排队二"]
    done = events[-1]
    assert done["type"] == "done"
    assert [(m["role"], m.get("content")) for m in done["draft"]["messages"][1:]] == [
        ("user", "开始"), ("assistant", "第一轮"),
        ("user", "排队一"), ("user", "排队二"), ("assistant", "第二轮"),
    ]
    assert chat_runtime.hub.is_active(("draft", did)) is False
    r = client.post(url, headers=h_admin1, json={"text": "收尾"})
    assert r.json() == {"ok": True, "active": False, "queued": 0}


def test_draft_post_stream_while_active_enqueues(client, h_admin1, app, install_llm, enable_roles):
    configure_agent(client, h_admin1)
    did = _new_draft(client, h_admin1)
    gate, release = threading.Event(), threading.Event()
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            gate.set()
            assert release.wait(5)
            return _sse_response(*_sse_text("第一轮"))
        return _sse_response(*_sse_text("第二轮"))

    install_llm(handler)
    rt, action = _start_draft_turn(app, client, h_admin1, did, "开始")
    assert action == "created" and gate.wait(3)
    out = {}

    def post_again():
        resp = client.post(
            f"/api/v1/projects/chat-drafts/{did}/messages/stream", headers=h_admin1, json={"text": "中途补充"},
        )
        out["status"] = resp.status_code
        out["events"] = _parse_sse(resp.text)

    t = threading.Thread(target=post_again)
    t.start()
    deadline = time.time() + 3
    while time.time() < deadline and not rt.pending_snapshot():
        time.sleep(0.01)
    assert rt.pending_snapshot() == ["中途补充"]
    release.set()
    t.join(10)
    assert out["status"] == 200
    types = [e["type"] for e in out["events"]]
    assert "user_message" in types and types[-1] == "done"
    assert [e["content"] for e in out["events"] if e["type"] == "user_message"] == ["中途补充"]
    assert len(calls) == 2
    assert calls[1]["messages"][-2] == {"role": "assistant", "content": "第一轮"}
    assert calls[1]["messages"][-1] == {"role": "user", "content": "中途补充"}
    draft = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    assert draft["generating"] is False
    assert [(m["role"], m.get("content")) for m in draft["messages"][1:]] == [
        ("user", "开始"), ("assistant", "第一轮"), ("user", "中途补充"), ("assistant", "第二轮"),
    ]


# ---------- 协调者对话：排队消息 ----------
def test_coordinator_queued_message_during_tool_round(client, h_admin1, app, monkeypatch):
    from app.services import remote_ssh

    monkeypatch.setattr(remote_ssh, "stat", lambda target, path: {"is_dir": True, "size": 0, "mtime": 1.0})
    monkeypatch.setattr(remote_ssh, "listdir", lambda target, path: [])
    monkeypatch.setattr(
        remote_ssh, "run",
        lambda target, command, *, timeout=20.0, max_output=200_000: remote_ssh.RemoteResult(
            0, "hello-queue\n", "", "SHA256:FP"
        ),
    )
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="协调排队工具项目")
    r = client.post("/api/v1/training-envs", headers=h_admin1, json={
        "name": "A100 训练机", "host": "10.0.0.5", "port": 2222, "username": "trainer",
        "auth_type": "password", "password": "s3cret-pw!", "remote_root": "/data/orbit",
        "reference_dir": "/data/ref-project", "max_parallel": 2,
    })
    assert r.status_code == 200, r.text
    r = client.put(f"/api/v1/projects/{p['id']}/training-env", headers=h_admin1, json={"env_id": r.json()["id"]})
    assert r.status_code == 200, r.text
    # 真实派发要求训练契约已校验通过；门禁本身由 test_contract_gate.py 覆盖
    with client.app.state.session_factory() as db:
        mark_contract_ok(db.get(Project, p["id"]), r.json()["env_id"])
        db.commit()
    g = create_goal(client, h_admin1, p["id"], name="协调排队工具项目目标", target=[99.9, None, None], concurrency=1)
    assert client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1).status_code == 200
    gid = g["id"]
    sid = _default_sid(app, gid)
    calls = []
    queued = {}

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            queued["res"] = chat_runtime.hub.enqueue(("coordinator", gid, sid), "顺便看看磁盘空间")
            return _sse_response(*_sse_tool("run_bash", {"command": "echo hello-queue", "purpose": "查看输出"}, call_id="c1"))
        msgs = body["messages"]
        idx = next(i for i, m in enumerate(msgs) if m["role"] == "tool" and m.get("tool_call_id") == "c1")
        assert "hello-queue" in msgs[idx]["content"]
        assert msgs[idx + 1] == {"role": "user", "content": "顺便看看磁盘空间"}
        return _sse_response(*_sse_text("已经核实完毕。"))

    with _roles_on(app, handler):
        events = _post_coord_stream(client, h_admin1, gid, {"text": "看看训练目录"})
        assert queued["res"] == (True, 1)
        assert len(calls) == 2
        types = [e["type"] for e in events]
        assert "tool_result" in types and "user_message" in types and types[-1] == "done"
        um = [e for e in events if e["type"] == "user_message"]
        assert [e["content"] for e in um] == ["顺便看看磁盘空间"]
        assert types.index("tool_result") < types.index("user_message") < max(i for i, t in enumerate(types) if t == "text")
        done = events[-1]
        assert done["message"]["content"] == "已经核实完毕。"
        msgs = _wait_coord_messages(client, h_admin1, gid, 3)
        assert [m["role"] for m in msgs] == ["user", "user", "assistant"]
        assert [m["content"] for m in msgs[:2]] == ["看看训练目录", "顺便看看磁盘空间"]
        assert msgs[2]["tools"] and msgs[2]["tools"][0]["name"] == "run_bash" and msgs[2]["tools"][0]["ok"] is True
        tool = msgs[2]["tools"][0]
        assert tool.get("args", {}).get("command") == "echo hello-queue"
        assert "hello-queue" in (tool.get("output") or "")
        tool_result = next(e for e in events if e["type"] == "tool_result")
        assert tool_result.get("args", {}).get("command") == "echo hello-queue"
        assert "hello-queue" in (tool_result.get("output") or "")
        data = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1).json()
        assert data["generating"] is False
        assert chat_runtime.hub.get(("coordinator", gid, sid)) is None


def test_coordinator_queued_message_during_final_answer_continues(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "协调排队续写项目")
    gid = g["id"]
    sid = _default_sid(app, gid)
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            chat_runtime.hub.enqueue(("coordinator", gid, sid), "继续补充")
            return _sse_response(*_sse_text("第一段"))
        msgs = body["messages"]
        assert msgs[-2] == {"role": "assistant", "content": "第一段"}
        assert msgs[-1] == {"role": "user", "content": "继续补充"}
        return _sse_response(*_sse_text("第二段"))

    with _roles_on(app, handler):
        events = _post_coord_stream(client, h_admin1, gid, {"text": "开始"})
        assert len(calls) == 2
        um = [e for e in events if e["type"] == "user_message"]
        assert [e["content"] for e in um] == ["继续补充"]
        i_um = next(i for i, e in enumerate(events) if e["type"] == "user_message")
        before = "".join(e["text"] for e in events[:i_um] if e["type"] == "text")
        after = "".join(e["text"] for e in events[i_um:] if e["type"] == "text")
        assert before == "第一段" and after == "第二段"
        done = events[-1]
        assert done["type"] == "done" and done["message"]["content"] == "第二段"
        msgs = _wait_coord_messages(client, h_admin1, gid, 3)
        assert [m["role"] for m in msgs] == ["user", "user", "assistant"]
        assert [m["content"] for m in msgs] == ["开始", "继续补充", "第二段"]
        assert msgs[2]["tools"] == []


def test_coordinator_error_persists_user_messages_including_queued(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "协调错误项目")
    gid = g["id"]
    sid = _default_sid(app, gid)
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        chat_runtime.hub.enqueue(("coordinator", gid, sid), "出错时排队的补充")
        return httpx.Response(500, json={"error": {"message": "upstream down"}})

    with _roles_on(app, handler):
        events = _post_coord_stream(client, h_admin1, gid, {"text": "第一问"})
        assert len(calls) == 1
        um = [e for e in events if e["type"] == "user_message"]
        assert [e["content"] for e in um] == ["出错时排队的补充"]
        assert events[-1]["type"] == "error" and "HTTP 500" in events[-1]["error"]
        assert not any(e["type"] == "done" for e in events)
        msgs = _wait_coord_messages(client, h_admin1, gid, 2)
        assert [m["role"] for m in msgs] == ["user", "user"]
        assert [m["content"] for m in msgs] == ["第一问", "出错时排队的补充"]
        data = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1).json()
        assert data["generating"] is False
        assert chat_runtime.hub.get(("coordinator", gid, sid)) is None


# ---------- 协调者对话：后台执行、重连、权限与单飞 ----------
def test_coordinator_background_survives_disconnect_and_reconnect(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "协调后台项目")
    gid = g["id"]
    sid = _default_sid(app, gid)
    gate1, release1 = threading.Event(), threading.Event()
    gate2, release2 = threading.Event(), threading.Event()
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            gate1.set()
            assert release1.wait(5)
            return _sse_response(*_sse_tool("run_bash", {"command": "echo coord-bg", "purpose": "查看输出"}, call_id="c1"))
        gate2.set()
        assert release2.wait(5)
        return _sse_response(*_sse_text("后台完成的协调回复"))

    with _roles_on(app, handler):
        rt, action = _start_coordinator_turn(app, client, h_admin1, gid, "刷新后继续")
        assert action == "created" and gate1.wait(3)
        data = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1).json()
        assert data["generating"] is True
        assert data["messages"][0]["role"] == "user" and data["messages"][0]["content"] == "刷新后继续"

        gen = chat_runtime.sse_events(rt)
        gen.close()
        release1.set()
        assert gate2.wait(3)
        data = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1).json()
        assert data["generating"] is True
        assert data["messages"][0]["content"] == "刷新后继续"

        out = {}

        def consume():
            resp = client.get(f"/api/v1/goals/{gid}/coordinator/stream", headers=h_admin1)
            out["status"] = resp.status_code
            out["events"] = _parse_sse(resp.text)

        t = threading.Thread(target=consume)
        t.start()
        time.sleep(0.1)
        assert chat_runtime.hub.is_active(("coordinator", gid, sid))
        release2.set()
        t.join(10)
        assert out["status"] == 200
        events = out["events"]
        types = [e["type"] for e in events]
        assert "tool_call" in types and "tool_result" in types and "text" in types and types[-1] == "done"
        done = events[-1]
        assert done["message"]["content"] == "后台完成的协调回复"

        msgs = _wait_coord_messages(client, h_admin1, gid, 2)
        assert [m["role"] for m in msgs] == ["user", "assistant"]
        assert msgs[0]["content"] == "刷新后继续"
        assert msgs[1]["content"] == "后台完成的协调回复"
        assert msgs[1]["tools"] and msgs[1]["tools"][0]["name"] == "run_bash"
        final = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1).json()
        assert final["generating"] is False
        assert chat_runtime.hub.get(("coordinator", gid, sid)) is None
        idle = client.get(f"/api/v1/goals/{gid}/coordinator/stream", headers=h_admin1)
        assert idle.status_code == 200 and _parse_sse(idle.text) == [{"type": "idle"}]


def test_coordinator_queue_endpoint_permissions(client, h_admin1, h_member1, h_admin2, app):
    configure_agent(client, h_admin1)
    p, g = _goal(client, h_admin1, "协调权限项目")
    gid = g["id"]
    url = f"/api/v1/goals/{gid}/coordinator/messages/queue"
    r = client.post(url, headers=h_admin1, json={"text": "hi"})
    assert r.status_code == 200 and r.json() == {"ok": True, "active": False, "queued": 0}
    assert client.post(url, headers=h_admin1, json={"text": "  "}).status_code == 422
    assert client.post(url, headers=h_admin2, json={"text": "hi"}).status_code == 404
    idle = client.get(f"/api/v1/goals/{gid}/coordinator/stream", headers=h_admin1)
    assert idle.status_code == 200 and _parse_sse(idle.text) == [{"type": "idle"}]
    data = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1).json()
    assert data["messages"] == [] and data["generating"] is False

    assert client.patch(f"/api/v1/projects/{p['id']}/share", headers=h_admin1, json={"share": True}).status_code == 200
    assert client.post(url, headers=h_member1, json={"text": "hi"}).status_code == 403
    assert client.get(f"/api/v1/goals/{gid}/coordinator/stream", headers=h_member1).status_code == 403
    shared = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_member1)
    assert shared.status_code == 200 and shared.json()["generating"] is False


def test_coordinator_post_stream_while_active_enqueues(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "协调单飞项目")
    gid = g["id"]
    gate, release = threading.Event(), threading.Event()
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            gate.set()
            assert release.wait(5)
            return _sse_response(*_sse_text("第一段"))
        return _sse_response(*_sse_text("第二段"))

    with _roles_on(app, handler):
        rt, action = _start_coordinator_turn(app, client, h_admin1, gid, "原始")
        assert action == "created" and gate.wait(3)
        out = {}

        def send_again():
            resp = client.post(
                f"/api/v1/goals/{gid}/coordinator/messages/stream", headers=h_admin1, json={"text": "中途补充"},
            )
            out["status"] = resp.status_code
            out["events"] = _parse_sse(resp.text)

        t = threading.Thread(target=send_again)
        t.start()
        deadline = time.time() + 3
        while time.time() < deadline and not rt.pending_snapshot():
            time.sleep(0.01)
        assert rt.pending_snapshot() == ["中途补充"]
        release.set()
        t.join(10)
        assert out["status"] == 200
        types = [e["type"] for e in out["events"]]
        assert "user_message" in types and types[-1] == "done"
        assert [e["content"] for e in out["events"] if e["type"] == "user_message"] == ["中途补充"]
        assert len(calls) == 2
        assert calls[1]["messages"][-1] == {"role": "user", "content": "中途补充"}
        msgs = _wait_coord_messages(client, h_admin1, gid, 3)
        assert [m["role"] for m in msgs] == ["user", "user", "assistant"]
        assert [m["content"] for m in msgs] == ["原始", "中途补充", "第二段"]


# ---------- SQLite 写锁：busy_timeout 与可读错误 ----------
def test_sqlite_engine_sets_long_busy_timeout(tmp_path):
    from sqlalchemy import text

    from app.db.session import make_engine

    engine = make_engine(f"sqlite:///{tmp_path / 'lock.db'}")
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA busy_timeout")).scalar() == 30000
        assert str(conn.execute(text("PRAGMA journal_mode")).scalar()).lower() == "wal"
    engine.dispose()


def test_locked_error_message_is_actionable():
    from app.services import chat_runtime

    exc = Exception("(sqlite3.OperationalError) database is locked [SQL: UPDATE chat_turns SET last_seq = last_seq WHERE id = -1]")
    msg = chat_runtime._turn_error_text(exc)
    assert "数据库繁忙" in msg and "稍后重试" in msg and "PostgreSQL" in msg
    assert "内部错误" not in msg
    assert chat_runtime._turn_error_text(Exception("boom")).startswith("内部错误：boom")


def test_coordinator_loop_guard_blocks_repeated_calls_and_stops(client, h_admin1, app, monkeypatch, tmp_path):
    """协调者连续重复同一工具调用（purpose 变化不影响签名）时，第 3 次阻止、第 5 次中止。"""
    monkeypatch.setenv("ORBIT_LLM_INCIDENT_DIR", str(tmp_path / "coord_loop_incidents"))
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "协调循环守卫项目")
    gid = g["id"]
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        n = len(calls)
        return _sse_response(*_sse_tool(
            "read_project_config", {"purpose": f"查看档案 {n}"}, call_id=f"c{n}",
        ))

    with _roles_on(app, handler):
        events = _post_coord_stream(client, h_admin1, gid, {"text": "查看项目档案"})
    assert events[-1]["type"] == "error"
    assert "工具调用循环" in events[-1]["error"]
    assert "现场日志：" in events[-1]["error"]
    assert len(calls) == 5
    tool_results = [e for e in events if e["type"] == "tool_result"]
    assert len(tool_results) == 4
    assert any("Loop Guard" in str(e.get("summary") or e.get("output") or "") for e in tool_results)
    # 第 1 轮正常、第 2 轮带警告、第 3/4 轮被阻止；第 5 轮中止，没有生成 done
    assert not any(e["type"] == "done" for e in events)

