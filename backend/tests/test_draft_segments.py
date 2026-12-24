"""草稿对话有序片段 segments 与事件时间戳测试。

覆盖：
- 流式 reasoning→text→tool→reasoning→text 时 SSE 事件带 created_at，同段 delta 共用首段时间
- done 草稿 DTO 最新助手消息 segments 顺序正确、各段有时间、工具字段完整，且兼容旧字段
- 重新读取草稿（GET）后 segments 仍持久化保留
- 旧草稿助手消息没有 segments 时 DTO 返回 []
"""

from __future__ import annotations

import json
import re

import httpx

from app.models import ConversationDraft
from tests.conftest import configure_agent
from tests.test_agent_llm import _post_stream, _sse_response, _sse_text

TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


def _chunk(delta: dict, *, finish: str | None = None) -> dict:
    return {
        "id": "s", "object": "chat.completion.chunk", "model": "orbit-demo",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }


def _reasoning_chunk(value: str) -> dict:
    return _chunk({"reasoning_content": value})


def _tool_chunk(name: str, args: dict, call_id: str = "call_1") -> list[dict]:
    raw = json.dumps(args, ensure_ascii=False)
    return [
        _chunk({"tool_calls": [{"index": 0, "id": call_id, "type": "function",
                                "function": {"name": name, "arguments": raw}}]}),
        _chunk({}, finish="tool_calls"),
    ]


def test_draft_stream_segments_order_and_timestamps(client, h_admin1, app):
    configure_agent(client, h_admin1)

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["messages"][-1].get("role") == "tool":
            return _sse_response(
                _reasoning_chunk("再总结："),
                _reasoning_chunk("名称已记录。"),
                *_sse_text("已记录项目名称。", pieces=3),
            )
        return _sse_response(
            _reasoning_chunk("先看"),
            _reasoning_chunk("需求。"),
            *_sse_text("我来查一下。", pieces=2),
            *_tool_chunk("update_profile", {"名称": "片段顺序项目", "purpose": "记录名称"}),
        )

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
        events = _post_stream(client, h_admin1, d["id"], {"text": "名称：片段顺序项目"})
        done = events[-1]
        assert done["type"] == "done"

        for kind in ("reasoning", "text", "tool_call", "tool_result"):
            evs = [e for e in events if e["type"] == kind]
            assert evs, f"缺少 {kind} 事件"
            for ev in evs:
                assert TIME_RE.match(str(ev.get("created_at") or "")), (kind, ev)

        # 同一段连续 delta 使用该段首个 delta 的时间
        for kind in ("reasoning", "text"):
            evs = [e for e in events if e["type"] == kind]
            first_t = evs[0]["created_at"]
            assert all(e["created_at"] == first_t for e in evs)

        msgs = done["draft"]["messages"]
        last = msgs[-1]
        assert last["role"] == "assistant"
        segs = last["segments"]
        assert [s["type"] for s in segs] == ["reasoning", "text", "tool", "reasoning", "text"]
        for s in segs:
            assert TIME_RE.match(s["created_at"])
        assert segs[0]["text"] == "先看需求。"
        assert segs[1]["text"] == "我来查一下。"
        tool_seg = segs[2]
        assert tool_seg["name"] == "update_profile"
        assert tool_seg["ok"] is True
        assert tool_seg["purpose"] == "记录名称"
        assert tool_seg["args"]["名称"] == "片段顺序项目"
        assert tool_seg["summary"]
        assert tool_seg["output"]
        assert segs[3]["text"] == "再总结：名称已记录。"
        assert segs[4]["text"] == "已记录项目名称。"
        # 旧字段兼容
        assert last["reasoning"] == "再总结：名称已记录。"
        assert last["content"] == "已记录项目名称。"
        assert [t["name"] for t in last["tools"]] == ["update_profile"]
        assert TIME_RE.match(last["tools"][0]["created_at"])

        # 持久化后重新读取仍带 segments
        got = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()
        got_last = got["messages"][-1]
        assert [s["type"] for s in got_last["segments"]] == ["reasoning", "text", "tool", "reasoning", "text"]
        assert got_last["segments"][2]["created_at"] == tool_seg["created_at"]
    finally:
        app.state.llm_agents_enabled = False
        app.state.llm_transport = None


def test_draft_legacy_messages_without_segments_return_empty_list(client, h_admin1, app):
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, d["id"])
        draft.messages = [
            {"role": "user", "content": "旧消息"},
            {"role": "assistant", "content": "旧回复", "reasoning": "旧思考"},
        ]
        db.commit()
    got = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()
    assert got["messages"][0]["role"] == "user"
    last = got["messages"][-1]
    assert last["content"] == "旧回复" and last["reasoning"] == "旧思考"
    assert last["segments"] == []
