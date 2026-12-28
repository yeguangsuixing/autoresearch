import json
import threading
import time
from contextlib import contextmanager

import httpx
from sqlalchemy import func, select

from app.models import (
    AgentRun,
    ChatTurn,
    CoordinatorNotice,
    Goal,
    GoalChatMessage,
    User,
)
from app.services import chat_runtime
from app.services import coordinator as coord_svc
from app.services import coordinator_bypass as bypass_svc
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


def _goal(client, headers, name="旁路项目"):
    p = create_project(client, headers, name=name)
    g = create_goal(client, headers, p["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    return p, g


def _seed_messages(app, client, headers, goal_id, items):
    """直接写入主对话消息（status 默认 sent），返回 id 列表。"""
    uid = _me(client, headers)["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        session = coord_svc.ensure_default_session(db, goal_id, goal.firm_id)
        rows = []
        for item in items:
            role, content = item[0], item[1]
            status = item[2] if len(item) > 2 else "sent"
            row = GoalChatMessage(
                firm_id=goal.firm_id, goal_id=goal_id, session_id=session.id,
                user_id=uid, role=role, content=content, status=status,
            )
            db.add(row)
            rows.append(row)
        db.commit()
        return [r.id for r in rows]


def _capture_handler(captured, replies):
    replies = list(replies)

    def handler(request):
        body = json.loads(request.content)
        captured.append(body)
        reply = replies.pop(0) if replies else "旁路回答"
        return _sse_response(*_sse_text(reply))

    return handler


def _create(client, headers, gid, anchor_id, text):
    r = client.post(
        f"/api/v1/goals/{gid}/coordinator/bypass-threads",
        headers=headers, json={"anchor_message_id": anchor_id, "text": text},
    )
    assert r.status_code == 200, r.text
    return _parse_sse(r.text)


def _followup(client, headers, gid, tid, text):
    r = client.post(
        f"/api/v1/goals/{gid}/coordinator/bypass-threads/{tid}/messages/stream",
        headers=headers, json={"text": text},
    )
    assert r.status_code == 200, r.text
    return _parse_sse(r.text)


def _counts(app):
    with app.state.session_factory() as db:
        return {
            "messages": int(db.scalar(select(func.count()).select_from(GoalChatMessage)) or 0),
            "turns": int(db.scalar(select(func.count()).select_from(ChatTurn)) or 0),
            "runs": int(db.scalar(select(func.count()).select_from(AgentRun)) or 0),
            "notices": int(db.scalar(select(func.count()).select_from(CoordinatorNotice)) or 0),
        }


def test_bypass_anchor_context_excludes_later_messages_and_isolates(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "旁路隔离项目")
    gid = g["id"]
    ids = _seed_messages(app, client, h_admin1, gid, [
        ("user", "第一问：初始化情况"),
        ("assistant", "第一答：已初始化完成"),
        ("user", "锚点问题：现在进展如何？"),
        ("assistant", "锚点后的回答：不应出现在旁路上下文"),
        ("user", "锚点后的追问：不应出现"),
    ])
    anchor_id = ids[2]

    before = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1).json()
    before_counts = _counts(app)
    captured = []
    handler = _capture_handler(captured, ["旁路回答：当时刚完成初始化"])

    with _roles_on(app, handler):
        events = _create(client, h_admin1, gid, anchor_id, "旁路问题：当时做到哪了？")
        assert any(e["type"] == "text" for e in events)
        assert events[-1]["type"] == "done", events
        assert events[-1]["message"]["content"] == "旁路回答：当时刚完成初始化"
        assert len(captured) == 1
        body = captured[0]
        assert not body.get("tools")
        joined = "\n".join(str(m.get("content") or "") for m in body["messages"])
        assert "旁路提问模式" in joined
        assert "第一问：初始化情况" in joined and "第一答：已初始化完成" in joined
        assert "锚点问题：现在进展如何？" in joined
        assert "旁路问题：当时做到哪了？" in joined
        assert "锚点后的回答" not in joined and "锚点后的追问" not in joined

        data = client.get(
            f"/api/v1/goals/{gid}/coordinator/bypass-threads",
            headers=h_admin1, params={"anchor_message_id": anchor_id},
        ).json()
        assert data["thread"]["anchor_message_id"] == anchor_id
        assert data["thread"]["context_message_count"] == 3
        assert data["thread"]["generating"] is False
        assert [m["role"] for m in data["messages"]] == ["user", "assistant"]
        tid = data["thread"]["id"]
        detail = client.get(
            f"/api/v1/goals/{gid}/coordinator/bypass-threads/{tid}", headers=h_admin1,
        ).json()
        assert detail["thread"]["id"] == tid and len(detail["messages"]) == 2

    after = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1).json()
    assert [m["id"] for m in after["messages"]] == [m["id"] for m in before["messages"]]
    assert all("旁路回答" not in str(m.get("content") or "") for m in after["messages"])
    assert after["generating"] is False
    if before.get("context") is not None:
        assert after.get("context") == before.get("context")
    assert _counts(app) == before_counts


def test_bypass_multi_turn_uses_bypass_history_only(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "旁路多轮项目")
    gid = g["id"]
    ids = _seed_messages(app, client, h_admin1, gid, [
        ("user", "主对话第一问"),
        ("assistant", "主对话第一答（锚点）"),
        ("assistant", "锚点之后新增的主对话，不应出现"),
    ])
    anchor_id = ids[1]
    captured = []
    handler = _capture_handler(captured, ["旁路第一轮回答", "旁路第二轮回答"])

    with _roles_on(app, handler):
        events1 = _create(client, h_admin1, gid, anchor_id, "旁路第一问：这个结论靠谱吗？")
        assert events1[-1]["type"] == "done"
        data = client.get(
            f"/api/v1/goals/{gid}/coordinator/bypass-threads",
            headers=h_admin1, params={"anchor_message_id": anchor_id},
        ).json()
        tid = data["thread"]["id"]

        events2 = _followup(client, h_admin1, gid, tid, "旁路第二问：还有哪些风险？")
        assert any(e["type"] == "text" for e in events2)
        assert events2[-1]["type"] == "done"
        assert events2[-1]["message"]["content"] == "旁路第二轮回答"

    assert len(captured) == 2
    second = captured[1]
    joined = "\n".join(str(m.get("content") or "") for m in second["messages"])
    assert "旁路第一问：这个结论靠谱吗？" in joined
    assert "旁路第一轮回答" in joined
    assert "旁路第二问：还有哪些风险？" in joined
    assert "主对话第一问" in joined and "主对话第一答（锚点）" in joined
    assert "锚点之后新增的主对话，不应出现" not in joined
    assert not any(
        str(m.get("content") or "") == "旁路第二问：还有哪些风险？" and m.get("role") != "user"
        for m in second["messages"]
    )

    detail = client.get(
        f"/api/v1/goals/{gid}/coordinator/bypass-threads/{tid}", headers=h_admin1,
    ).json()
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant", "user", "assistant"]
    assert [m["content"] for m in detail["messages"]] == [
        "旁路第一问：这个结论靠谱吗？", "旁路第一轮回答",
        "旁路第二问：还有哪些风险？", "旁路第二轮回答",
    ]
    main_msgs = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1).json()["messages"]
    assert [m["content"] for m in main_msgs] == [
        "主对话第一问", "主对话第一答（锚点）", "锚点之后新增的主对话，不应出现",
    ]
    assert _counts(app)["turns"] == 0 and _counts(app)["runs"] == 0


def test_bypass_stop_and_busy_conflict(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "旁路停止项目")
    gid = g["id"]
    ids = _seed_messages(app, client, h_admin1, gid, [("user", "锚点消息")])
    anchor_id = ids[0]
    uid = _me(client, h_admin1)["id"]
    gate, release = threading.Event(), threading.Event()

    def handler(request):
        gate.set()
        assert release.wait(5)
        return _sse_response(*_sse_text("被停止的回答"))

    with _roles_on(app, handler):
        with app.state.session_factory() as db:
            user = db.get(User, uid)
            thread, msg = bypass_svc.create_thread(db, user, gid, anchor_id, "会被停止的旁路问题")
        rt = bypass_svc.start_turn(
            app.state, user_id=uid, goal_id=gid, thread=thread, message=msg,
            text="会被停止的旁路问题", settings=app.state.settings, transport=app.state.llm_transport,
        )
        assert gate.wait(3)
        assert chat_runtime.hub.get(bypass_svc._hub_key(thread.id)) is rt

        busy = client.post(
            f"/api/v1/goals/{gid}/coordinator/bypass-threads/{thread.id}/messages/stream",
            headers=h_admin1, json={"text": "并发追问"},
        )
        assert busy.status_code == 409, busy.text

        stopped = client.post(
            f"/api/v1/goals/{gid}/coordinator/bypass-threads/{thread.id}/stop",
            headers=h_admin1, json={"reason": "user"},
        )
        assert stopped.status_code == 200 and stopped.json()["active"] is True
        release.set()
        _wait_idle()

        detail = client.get(
            f"/api/v1/goals/{gid}/coordinator/bypass-threads/{thread.id}", headers=h_admin1,
        ).json()
        assert detail["thread"]["generating"] is False
        msgs = detail["messages"]
        assert [m["role"] for m in msgs] == ["user", "assistant"]
        assert msgs[1]["status"] == "stopped"
        assert msgs[1]["content"] != "被停止的回答"


def test_bypass_prefix_truncated_with_small_window(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=2400, max_output_tokens=200)
    _, g = _goal(client, h_admin1, "旁路裁剪项目")
    gid = g["id"]
    items = [("user" if i % 2 == 0 else "assistant", f"早期消息{i}：" + "字" * 300) for i in range(6)]
    items.append(("user", "锚点保留消息：请基于以上回答"))
    ids = _seed_messages(app, client, h_admin1, gid, items)
    anchor_id = ids[-1]
    captured = []
    handler = _capture_handler(captured, ["裁剪后的回答"])

    with _roles_on(app, handler):
        events = _create(client, h_admin1, gid, anchor_id, "预算问题")
        assert events[-1]["type"] == "done", events
        done = events[-1]
        assert done["message"]["context_truncated"] is True
        assert done["usage"]["truncated"] is True and done["usage"]["dropped_messages"] > 0
        assert done["usage"]["included_messages"] < done["usage"]["context_messages"]

    assert len(captured) == 1
    joined = "\n".join(str(m.get("content") or "") for m in captured[0]["messages"])
    assert "早期消息0" not in joined
    assert "锚点保留消息：请基于以上回答" in joined
    assert "省略较早" in joined

    data = client.get(
        f"/api/v1/goals/{gid}/coordinator/bypass-threads",
        headers=h_admin1, params={"anchor_message_id": anchor_id},
    ).json()
    assert data["thread"]["context_message_count"] == 7


def test_bypass_permissions_and_validation(client, h_admin1, h_member1, h_admin2, app):
    configure_agent(client, h_admin1)
    p, g = _goal(client, h_admin1, "旁路权限项目")
    gid = g["id"]
    ids = _seed_messages(app, client, h_admin1, gid, [
        ("user", "普通消息"), ("assistant", "排队中的消息", "queued"),
    ])
    anchor_id, queued_id = ids
    _, g2 = _goal(client, h_admin1, "旁路另一目标")
    other_ids = _seed_messages(app, client, h_admin1, g2["id"], [("user", "另一目标消息")])
    app.state.settings.llm_agents_enabled = True
    assert client.patch(
        f"/api/v1/projects/{p['id']}/share", headers=h_admin1, json={"share": True},
    ).status_code == 200

    url = f"/api/v1/goals/{gid}/coordinator/bypass-threads"
    payload = {"anchor_message_id": anchor_id, "text": "共享成员不能旁路提问"}
    assert client.post(url, headers=h_member1, json=payload).status_code == 403
    assert client.post(url, headers=h_admin2, json=payload).status_code == 404
    assert client.get(
        url, headers=h_member1, params={"anchor_message_id": anchor_id},
    ).status_code == 403
    assert client.get(
        url, headers=h_admin2, params={"anchor_message_id": anchor_id},
    ).status_code == 404

    assert client.post(url, headers=h_admin1, json={"anchor_message_id": anchor_id, "text": "  "}).status_code == 422
    assert client.post(url, headers=h_admin1, json={"anchor_message_id": 999999, "text": "x"}).status_code == 404
    r_queued = client.post(url, headers=h_admin1, json={"anchor_message_id": queued_id, "text": "x"})
    assert r_queued.status_code == 409, r_queued.text

    assert client.post(
        url, headers=h_admin1, json={"anchor_message_id": other_ids[0], "text": "x"},
    ).status_code == 404
    assert client.get(
        f"/api/v1/goals/{gid}/coordinator/bypass-threads/999999", headers=h_admin1,
    ).status_code == 404

    app.state.settings.llm_agents_enabled = False
    disabled = client.post(url, headers=h_admin1, json={"anchor_message_id": anchor_id, "text": "x"})
    assert disabled.status_code == 409 and "未启用" in disabled.text
    app.state.settings.llm_agents_enabled = True


def _upload(client, headers, filename="notes.md", content=b"# hello\n", content_type="text/markdown"):
    r = client.post(
        "/api/v1/uploads", headers=headers,
        files={"file": (filename, content, content_type)},
    )
    assert r.status_code in (200, 201), r.text
    return r.json()


def test_bypass_attachments_on_create_and_followup(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "旁路附件项目")
    gid = g["id"]
    ids = _seed_messages(app, client, h_admin1, gid, [("user", "锚点：请附上说明")])
    anchor_id = ids[0]
    notes = _upload(client, h_admin1, "notes.md", b"# run log\nloss=0.2\n", "text/markdown")
    script = _upload(client, h_admin1, "train.py", b"print('hi')\n", "application/octet-stream")
    captured = []
    handler = _capture_handler(captured, ["第一轮旁路回答", "第二轮旁路回答"])

    with _roles_on(app, handler):
        r = client.post(
            f"/api/v1/goals/{gid}/coordinator/bypass-threads", headers=h_admin1,
            json={"anchor_message_id": anchor_id, "text": "请看附件", "attachments": [notes["id"], script["id"]]},
        )
        assert r.status_code == 200, r.text
        events1 = _parse_sse(r.text)
        assert events1[-1]["type"] == "done", events1
        user_ev = next(e for e in events1 if e["type"] == "user_message")
        assert [a["id"] for a in user_ev["message"]["attachments"]] == [notes["id"], script["id"]]
        assert user_ev["message"]["attachments"][0]["filename"] == "notes.md"
        done_msg = events1[-1]["message"]
        assert done_msg["context"] and done_msg["context"]["tokens"] > 0
        assert "attachments" not in done_msg

        joined1 = "\n".join(str(m.get("content") or "") for m in captured[0]["messages"])
        assert "请看附件" in joined1
        assert "[附件：notes.md、train.py]" in joined1
        data = client.get(
            f"/api/v1/goals/{gid}/coordinator/bypass-threads", headers=h_admin1,
            params={"anchor_message_id": anchor_id},
        ).json()
        tid = data["thread"]["id"]
        assert data["messages"][0]["attachments"][0]["filename"] == "notes.md"
        assert data["messages"][0]["content"] == "请看附件"

        r2 = client.post(
            f"/api/v1/goals/{gid}/coordinator/bypass-threads/{tid}/messages/stream", headers=h_admin1,
            json={"text": "再补充一个附件", "attachments": [script["id"]]},
        )
        assert r2.status_code == 200, r2.text
        events2 = _parse_sse(r2.text)
        assert events2[-1]["type"] == "done", events2
        # 上一轮用户消息的附件备注在后续轮次仍然带给模型
        joined2 = "\n".join(str(m.get("content") or "") for m in captured[1]["messages"])
        assert joined2.count("[附件：train.py]") == 1
        assert joined2.count("[附件：notes.md、train.py]") == 1
        assert "再补充一个附件" in joined2

    detail = client.get(
        f"/api/v1/goals/{gid}/coordinator/bypass-threads/{tid}", headers=h_admin1,
    ).json()
    msgs = detail["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert [a["id"] for a in msgs[2]["attachments"]] == [script["id"]]
    # 助手消息无附件字段；context 结构完整
    assert "attachments" not in msgs[1]
    assert msgs[1]["context"]["tokens"] > 0
    assert msgs[1]["context"]["limit"] == 32000
    assert msgs[1]["context"]["context_messages"] == 1
    assert msgs[1]["context"]["included_messages"] == 1
    assert msgs[1]["context"]["dropped_messages"] == 0
    assert msgs[1]["context"]["truncated"] is False
    assert msgs[1]["context"]["percent"] > 0
    assert msgs[1]["context"]["messages"] > 0

    thread = detail["thread"]
    assert thread["context_usage"]["tokens"] == msgs[3]["context"]["tokens"]
    assert thread["context_usage"]["limit"] == 32000
    assert thread["context_usage"]["truncated"] is False
    assert thread["context_messages"] == thread["context_message_count"] == 1
    assert thread["anchor_message"]["id"] == anchor_id
    assert thread["anchor_message"]["role"] == "user"
    assert thread["anchor_message"]["content"] == "锚点：请附上说明"
    assert thread["anchor_message"]["created_at"]

def test_bypass_attachment_validation_and_context_usage(client, h_admin1, h_member1, app):
    configure_agent(client, h_admin1)
    p, g = _goal(client, h_admin1, "旁路附件校验项目")
    gid = g["id"]
    ids = _seed_messages(app, client, h_admin1, gid, [("user", "锚点消息校验")])
    anchor_id = ids[0]
    mine = _upload(client, h_admin1, "mine.txt", b"mine\n", "text/plain")
    member_file = _upload(client, h_member1, "member.txt", b"member\n", "text/plain")

    url = f"/api/v1/goals/{gid}/coordinator/bypass-threads"
    # 无旁路会话时返回 thread=null 与 anchor_message
    none = client.get(url, headers=h_admin1, params={"anchor_message_id": anchor_id}).json()
    assert none["thread"] is None and none["messages"] == []
    assert none["anchor_message"]["id"] == anchor_id and none["anchor_message"]["content"] == "锚点消息校验"

    captured = []
    handler = _capture_handler(captured, ["回答一", "回答二"])
    with _roles_on(app, handler):
        payload = {"anchor_message_id": anchor_id, "text": "带附件", "attachments": [999999]}
        assert client.post(url, headers=h_admin1, json=payload).status_code == 404
        payload["attachments"] = [member_file["id"]]
        assert client.post(url, headers=h_admin1, json=payload).status_code == 404
        payload["attachments"] = [-1]
        assert client.post(url, headers=h_admin1, json=payload).status_code == 404
        assert client.post(
            url, headers=h_admin1, json={"anchor_message_id": anchor_id, "text": "  "},
        ).status_code == 422
        assert client.post(
            url, headers=h_admin1, json={"anchor_message_id": anchor_id, "text": "x", "attachments": "bad"},
        ).status_code == 422
        events = _create(client, h_admin1, gid, anchor_id, "只有文字")
        assert events[-1]["type"] == "done"
        data = client.get(
            url, headers=h_admin1, params={"anchor_message_id": anchor_id},
        ).json()
        tid = data["thread"]["id"]
        r_bad2 = client.post(
            f"{url}/{tid}/messages/stream", headers=h_admin1, json={"text": "x", "attachments": [999999]},
        )
        assert r_bad2.status_code == 404
        assert client.post(f"{url}/{tid}/messages/stream", headers=h_admin1, json={"text": "  "}).status_code == 422
        # 只有附件没有文字也允许追问
        r_ok = client.post(
            f"{url}/{tid}/messages/stream", headers=h_admin1, json={"text": "", "attachments": [mine["id"]]},
        )
        assert r_ok.status_code == 200, r_ok.text
        ev2 = _parse_sse(r_ok.text)
        assert ev2[-1]["type"] == "done"
        joined = "\n".join(str(m.get("content") or "") for m in captured[-1]["messages"])
        assert "[附件：mine.txt]" in joined

    fresh = client.get(f"{url}/{tid}", headers=h_admin1).json()
    assert fresh["thread"]["context_usage"]["limit"] == 32000
    assert fresh["messages"][-2]["attachments"][0]["filename"] == "mine.txt"
    assert fresh["messages"][-1]["context"]["tokens"] == fresh["thread"]["context_usage"]["tokens"]