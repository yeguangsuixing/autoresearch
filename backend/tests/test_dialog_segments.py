"""对话有序片段（segments）与事件时间戳测试。

覆盖协调者与模型训练专家：
- 流式一轮内 reasoning → text → tool → reasoning → text 时，SSE 事件带 created_at；
- done message 与持久化后 list_messages DTO 的 segments 顺序、内容、created_at 一致；
- 旧消息无 segments 列值时 DTO 返回 []。
"""

from __future__ import annotations

import json
import re

import httpx

from app.models import Goal, GoalChatMessage, Project, ProjectDirectorMessage
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import _sse_response
from tests.test_chat_runtime import _post_coord_stream, _wait_coord_messages
from tests.test_reasoning import _chunk, _reasoning_chunk, _sse_tool_call
from tests.test_research_director_chat import (
    _post_director_stream,
    _roles_on,
    _wait_director_messages,
)

_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


def _sse_text_pieces(*pieces: str) -> list[dict]:
    out = []
    for i, piece in enumerate(pieces):
        finish = "stop" if i == len(pieces) - 1 else None
        out.append(_chunk({"content": piece}, finish=finish))
    return out


def _assert_segment_shape(seg: dict) -> None:
    assert _TS_RE.match(seg["created_at"]), seg
    if seg["type"] in ("reasoning", "text"):
        assert set(seg) == {"type", "text", "created_at"}
    elif seg["type"] == "tool":
        assert {"type", "id", "name", "ok", "summary", "purpose", "args", "output", "created_at"} <= set(seg)
    else:
        raise AssertionError(seg)


def _assert_event_timestamps(events: list[dict]) -> None:
    kinds = ("reasoning", "text", "tool_call", "tool_result")
    relevant = [e for e in events if e["type"] in kinds]
    assert relevant
    for e in relevant:
        assert _TS_RE.match(e["created_at"]), e


def test_coordinator_segments_stream_and_persist(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="片段协调项目")
    g = create_goal(client, h_admin1, p["id"], name="片段目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    assert client.post(f"/api/v1/goals/{gid}/start", headers=h_admin1).status_code == 200
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls["n"] += 1
        if body["messages"][-1].get("role") == "tool":
            return _sse_response(
                _reasoning_chunk("reasoning_content", "计划为空，"),
                _reasoning_chunk("reasoning_content", "直接回复。"),
                *_sse_text_pieces("当前还没有", "研究计划。"),
            )
        return _sse_response(
            _reasoning_chunk("reasoning_content", "先读取"),
            _reasoning_chunk("reasoning_content", "计划。"),
            *_sse_text_pieces("我先查一下计划。"),
            *_sse_tool_call("read_plan", {"purpose": "查看计划"}, call_id="call_plan_1"),
        )

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        events = _post_coord_stream(client, h_admin1, gid, {"text": "有研究计划吗？"})
        assert calls["n"] == 2
        _assert_event_timestamps(events)
        tool_call = next(e for e in events if e["type"] == "tool_call")
        tool_result = next(e for e in events if e["type"] == "tool_result")
        assert tool_call["id"] == "call_plan_1" and tool_call["name"] == "read_plan"
        assert tool_result["id"] == "call_plan_1" and tool_result["ok"] is True

        done = events[-1]
        assert done["type"] == "done"
        segments = done["message"]["segments"]
        assert [s["type"] for s in segments] == ["reasoning", "text", "tool", "reasoning", "text"]
        assert segments[0]["text"] == "先读取计划。"
        assert segments[1]["text"] == "我先查一下计划。"
        tool_seg = segments[2]
        assert tool_seg["id"] == "call_plan_1" and tool_seg["name"] == "read_plan"
        assert tool_seg["ok"] is True and tool_seg["purpose"] == "查看计划"
        assert tool_seg["args"] == {"purpose": "查看计划"}
        assert tool_seg["summary"] and isinstance(tool_seg["output"], str)
        assert tool_seg["created_at"] == tool_call["created_at"]
        assert segments[3]["text"] == "计划为空，直接回复。"
        assert segments[4]["text"] == "当前还没有研究计划。"
        for seg in segments:
            _assert_segment_shape(seg)
        # 片段起点时间与 SSE 事件时间一致
        assert segments[0]["created_at"] == next(e["created_at"] for e in events if e["type"] == "reasoning")
        assert segments[1]["created_at"] == next(e["created_at"] for e in events if e["type"] == "text")
        assert segments[4]["created_at"] == [e["created_at"] for e in events if e["type"] == "text"][-1]
        # 兼容字段：tools 每个工具带 created_at
        assert done["message"]["tools"][0]["created_at"] == tool_call["created_at"]
        assert done["message"]["reasoning"] == "计划为空，直接回复。"

        msgs = _wait_coord_messages(client, h_admin1, gid, 2)
        saved = msgs[1]["segments"]
        assert saved == segments
        assert [s["type"] for s in saved] == ["reasoning", "text", "tool", "reasoning", "text"]
        assert msgs[0]["segments"] == []
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


def test_director_segments_stream_and_persist(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="片段专家项目")
    pid = p["id"]
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls["n"] += 1
        if body["messages"][-1].get("role") == "tool":
            return _sse_response(
                _reasoning_chunk("reasoning_content", "已拿到目标列表，"),
                _reasoning_chunk("reasoning_content", "可以回答。"),
                *_sse_text_pieces("项目目前", "只有 1 个目标。"),
            )
        return _sse_response(
            _reasoning_chunk("reasoning_content", "先列出"),
            _reasoning_chunk("reasoning_content", "目标。"),
            *_sse_text_pieces("我先列出项目目标。"),
            *_sse_tool_call("list_goals", {"purpose": "列出目标"}, call_id="call_goals_1"),
        )

    with _roles_on(app, handler):
        events = _post_director_stream(client, h_admin1, pid, {"text": "项目有哪些目标？"})
        assert calls["n"] == 2
        _assert_event_timestamps(events)
        tool_call = next(e for e in events if e["type"] == "tool_call")
        tool_result = next(e for e in events if e["type"] == "tool_result")
        assert tool_call["id"] == "call_goals_1" and tool_call["name"] == "list_goals"
        assert tool_result["id"] == "call_goals_1" and tool_result["ok"] is True

        done = events[-1]
        assert done["type"] == "done"
        segments = done["message"]["segments"]
        assert [s["type"] for s in segments] == ["reasoning", "text", "tool", "reasoning", "text"]
        assert segments[0]["text"] == "先列出目标。"
        assert segments[1]["text"] == "我先列出项目目标。"
        tool_seg = segments[2]
        assert tool_seg["id"] == "call_goals_1" and tool_seg["name"] == "list_goals"
        assert tool_seg["ok"] is True and tool_seg["purpose"] == "列出目标"
        assert tool_seg["args"] == {"purpose": "列出目标"}
        assert tool_seg["summary"] and isinstance(tool_seg["output"], str)
        assert tool_seg["created_at"] == tool_call["created_at"]
        assert segments[3]["text"] == "已拿到目标列表，可以回答。"
        assert segments[4]["text"] == "项目目前只有 1 个目标。"
        for seg in segments:
            _assert_segment_shape(seg)
        assert done["message"]["tools"][0]["created_at"] == tool_call["created_at"]

        msgs = _wait_director_messages(client, h_admin1, pid, 2)
        saved = msgs[1]["segments"]
        assert saved == segments
        assert [s["type"] for s in saved] == ["reasoning", "text", "tool", "reasoning", "text"]
        assert msgs[0]["segments"] == []


def test_legacy_messages_without_segments_return_empty_list(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="旧片段项目")
    g = create_goal(client, h_admin1, p["id"], name="旧片段目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        project = db.get(Project, p["id"])
        db.add(GoalChatMessage(
            firm_id=goal.firm_id, goal_id=goal.id, user_id=project.owner_id, role="assistant",
            content="旧回复", reasoning="旧思考", tools=[], segments=None,
        ))
        db.add(ProjectDirectorMessage(
            firm_id=project.firm_id, project_id=project.id, user_id=project.owner_id,
            role="assistant", content="旧专家回复", reasoning="旧专家思考", tools=[], segments=None,
        ))
        db.commit()

    coord = client.get(f"/api/v1/goals/{g['id']}/coordinator/messages", headers=h_admin1).json()
    old_coord = next(m for m in coord["messages"] if m["content"] == "旧回复")
    assert old_coord["segments"] == []
    assert old_coord["tools"] == [] and old_coord["reasoning"] == "旧思考"

    director = client.get(f"/api/v1/projects/{p['id']}/director/messages", headers=h_admin1).json()
    old_director = next(m for m in director["messages"] if m["content"] == "旧专家回复")
    assert old_director["segments"] == []
    assert old_director["tools"] == [] and old_director["reasoning"] == "旧专家思考"
