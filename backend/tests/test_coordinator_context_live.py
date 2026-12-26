"""协调者对话流式推送实时上下文占用：工具调用与工具结果计入 messages 占用。"""

import time
from contextlib import contextmanager

import httpx

from app.services import chat_runtime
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


def _post_coord_stream(client, headers, goal_id, payload):
    r = client.post(f"/api/v1/goals/{goal_id}/coordinator/messages/stream", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return _parse_sse(r.text)


def _wait_messages(client, headers, goal_id, count, timeout=8.0):
    deadline = time.time() + timeout
    msgs = []
    while time.time() < deadline:
        msgs = client.get(f"/api/v1/goals/{goal_id}/coordinator/messages", headers=headers).json()["messages"]
        if len(msgs) == count and all(m["id"] for m in msgs):
            return msgs
        time.sleep(0.03)
    raise AssertionError(f"coordinator messages not saved: {msgs}")


def test_coordinator_stream_emits_live_context_growth(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="实时上下文项目")
    g = create_goal(client, h_admin1, p["id"], name="实时上下文目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    assert client.post(f"/api/v1/goals/{gid}/start", headers=h_admin1).status_code == 200
    with app.state.session_factory() as db:
        from app.models import Goal

        goal = db.get(Goal, gid)
        goal.guide = "只做卷积核与学习率调整，不改数据。" * 80
        db.commit()

    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return _sse_response(*_sse_tool(
                "read_guidance", {"purpose": "读取人工指导"}, call_id="g1",
            ))
        return _sse_response(*_sse_text("已读取人工指导。"))

    with _roles_on(app, handler):
        events = _post_coord_stream(client, h_admin1, gid, {"text": "看看人工指导"})
        assert events[-1]["type"] == "done"
        _wait_messages(client, h_admin1, gid, 2)

    assert len(calls) == 2
    context_events = [e for e in events if e.get("type") == "context"]
    assert len(context_events) >= 2, [e.get("type") for e in events]
    for ev in context_events:
        usage = ev["context"]
        assert usage["configured"] is True
        assert usage["used"] == sum(p["tokens"] for p in usage["parts"])
        assert usage["percent"] == round(usage["used"] / usage["total"] * 100, 1)
        keys = [p["key"] for p in usage["parts"]]
        assert keys == ["system", "tools", "context", "summary", "messages"]

    first, last = context_events[0]["context"], context_events[-1]["context"]
    assert last["used"] > first["used"]
    first_parts = {p["key"]: p["tokens"] for p in first["parts"]}
    last_parts = {p["key"]: p["tokens"] for p in last["parts"]}
    assert last_parts["messages"] > first_parts["messages"]

    # 初始上下文事件在第一次 tool_call 之前；工具结果之后立即推送更新后的占用
    types = [e.get("type") for e in events]
    assert types.index("context") < types.index("tool_call")
    tool_result_idx = types.index("tool_result")
    assert types[tool_result_idx + 1] == "context"
