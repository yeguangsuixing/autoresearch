"""测试集可选「描述」在草稿 Agent 中的读写测试（3 元 [name, path, description] 与旧 2 元 [name, path] 兼容）。

覆盖：TEST_ITEM_SCHEMA / 工具描述文案、_draft_context 与 read_profile 的 {名称,路径,描述}、
update_profile 写入描述（新增带描述、更新缺省保留原描述）以及个人设置文案不再要求去 Agent 设置填训练工程目录。
"""

from __future__ import annotations

import json
from contextlib import contextmanager

import httpx
import pytest

from app.core.config import Settings
from app.models import ConversationDraft, User
from app.services.agent import (
    DRAFT_TOOL_RULE,
    TEST_ITEM_SCHEMA,
    UPDATE_PROFILE_TOOL,
    _draft_context,
    _draft_system_text,
)
from tests.conftest import configure_agent

DESC = "噪声场景，仅用于最终验收"


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'agent.db'}",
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


@pytest.fixture
def install_llm(app):
    def install(handler):
        app.state.llm_transport = httpx.MockTransport(handler)
        return app.state.llm_transport

    yield install
    app.state.llm_transport = None


@contextmanager
def _roles_on(app):
    app.state.settings.llm_agents_enabled = True
    try:
        yield
    finally:
        app.state.settings.llm_agents_enabled = False


def _sse_response(*chunks: dict, model: str = "orbit-demo") -> httpx.Response:
    body = "".join("data: " + json.dumps(c, ensure_ascii=False) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "text/event-stream"})


def _sse_text(text: str, model: str = "orbit-demo", pieces: int = 2) -> list[dict]:
    size = max(1, (len(text) + pieces - 1) // pieces)
    return [
        {
            "id": "s", "object": "chat.completion.chunk", "model": model,
            "choices": [{"index": 0, "delta": {"content": text[i:i + size]}, "finish_reason": None}],
        }
        for i in range(0, len(text), size)
    ]


def _sse_tool(name: str, args: dict, call_id: str = "call_1", model: str = "orbit-demo") -> list[dict]:
    raw = json.dumps(args, ensure_ascii=False)
    half = len(raw) // 2
    return [
        {
            "id": "s", "object": "chat.completion.chunk", "model": model,
            "choices": [{
                "index": 0,
                "delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {"name": name, "arguments": raw[:half]}}]},
                "finish_reason": None,
            }],
        },
        {
            "id": "s", "object": "chat.completion.chunk", "model": model,
            "choices": [{
                "index": 0,
                "delta": {"tool_calls": [{"index": 0, "function": {"arguments": raw[half:]}}]},
                "finish_reason": "tool_calls",
            }],
        },
    ]


def _parse_sse(text: str) -> list[dict]:
    events = []
    for block in text.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                raw = line[5:].strip()
                if raw and raw != "[DONE]":
                    events.append(json.loads(raw))
    return events


def _post_stream(client, headers, draft_id, payload: dict) -> list[dict]:
    r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/messages/stream", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return _parse_sse(r.text)


# ---------------------------------------------------------------- schema / 文案
def test_test_item_schema_and_tool_text_include_optional_description():
    props = TEST_ITEM_SCHEMA["properties"]
    assert props["描述"]["type"] == "string"
    assert "可选" in props["描述"]["description"]
    assert TEST_ITEM_SCHEMA["required"] == ["名称", "路径"]
    assert TEST_ITEM_SCHEMA["additionalProperties"] is False

    update_props = UPDATE_PROFILE_TOOL["function"]["parameters"]["properties"]
    for key in ("测试集", "追加测试集"):
        item = update_props[key]["items"]
        assert item["properties"]["描述"]["type"] == "string"
        assert item["required"] == ["名称", "路径"]
        assert "描述" in update_props[key]["description"]
    assert "描述" in UPDATE_PROFILE_TOOL["function"]["description"]
    assert "描述" in DRAFT_TOOL_RULE


# ---------------------------------------------------------------- _draft_context / read_profile
def test_draft_context_and_read_profile_return_description_for_3_and_2_tuple(
    client, h_admin1, app, install_llm,
):
    configure_agent(client, h_admin1)
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    expected = [
        {"名称": "基准测试集", "路径": "/data/test", "描述": "", "类型": "普通测试集", "kind": ""},
        {"名称": "噪声场景", "路径": "/data/test_noise", "描述": DESC, "类型": "普通测试集", "kind": ""},
    ]
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft["id"])
        # 混用旧 2 元与 3 元格式
        d.tests = [["基准测试集", "/data/test"], ["噪声场景", "/data/test_noise", DESC]]
        db.commit()
        ctx = _draft_context(db, d)
    assert ctx["测试集"] == expected

    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        last = body["messages"][-1]
        if last.get("role") == "tool":
            seen.append(json.loads(last["content"]))
            return _sse_response(*_sse_text("已核对测试集。"))
        return _sse_response(*_sse_tool("read_profile", {"purpose": "核对测试集"}, call_id="rp1"))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, draft["id"], {"text": "现在有哪些测试集？"})
    result_ev = next(e for e in events if e["type"] == "tool_result")
    assert result_ev["ok"] is True
    assert result_ev["summary"] == "已填 0/6 项 · 0 个训练目录 · 2 个测试集"
    assert seen and seen[0]["测试集"] == expected


def test_draft_context_tolerates_legacy_two_tuple_only(client, h_admin1, app):
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft["id"])
        d.tests = [["旧测试集", "/data/legacy_test"]]
        db.commit()
        ctx = _draft_context(db, d)
    assert ctx["测试集"] == [{"名称": "旧测试集", "路径": "/data/legacy_test", "描述": "", "类型": "普通测试集", "kind": ""}]


# ---------------------------------------------------------------- update_profile 描述读写
def test_update_profile_writes_description_and_preserves_when_omitted(
    client, h_admin1, app, install_llm,
):
    configure_agent(client, h_admin1)
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    rows = [
        {"名称": "主训练集", "类别": "图像", "路径": "/data/train", "权重": 1, "来源": "本地目录"},
    ]
    steps = [
        {
            "purpose": "登记训练集与带描述的测试集",
            "训练集": rows,
            "测试集": [{"名称": "噪声场景", "路径": "/data/test_noise", "描述": DESC}],
        },
        {
            "purpose": "只改路径不改描述",
            "测试集": [{"名称": "噪声场景", "路径": "/data/test_noise_v2"}],
        },
        {"purpose": "读取当前档案"},
    ]
    state = {"step": 0}
    schema_seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        for t in body.get("tools", []):
            if t["function"]["name"] == "update_profile":
                schema_seen.append(t["function"]["parameters"]["properties"])
        last = body["messages"][-1]
        if last.get("role") != "tool":
            if state["step"] == 0:
                state["step"] = 1
                return _sse_response(*_sse_tool("update_profile", steps[0], call_id="u0"))
            if state["step"] == 1:
                state["step"] = 2
                return _sse_response(*_sse_tool("update_profile", steps[1], call_id="u1"))
            state["step"] = 3
            return _sse_response(*_sse_tool("read_profile", steps[2], call_id="rp_end"))
        payload = json.loads(last["content"])
        if state["step"] == 1:
            assert "测试集" in payload["applied"] and not payload["rejected"]
            state["step"] = 2
            return _sse_response(*_sse_tool("update_profile", steps[1], call_id="u1"))
        if state["step"] == 2:
            assert "测试集" in payload["applied"] and not payload["rejected"]
            state["step"] = 3
            return _sse_response(*_sse_tool("read_profile", steps[2], call_id="rp_end"))
        assert payload["测试集"] == [
            {"名称": "噪声场景", "路径": "/data/test_noise_v2", "描述": DESC, "类型": "普通测试集", "kind": ""},
        ]
        return _sse_response(*_sse_text("已核对。"))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, draft["id"], {"text": "登记测试集并改路径"})

    # 工具 schema：测试集每项含可选 描述，required 仍只有 名称/路径
    props = schema_seen[0]
    for key in ("测试集", "追加测试集"):
        assert "描述" in props[key]["items"]["properties"]
        assert props[key]["items"]["required"] == ["名称", "路径"]

    done = events[-1]
    assert done["type"] == "done", done.get("error") or done.get("message") or done
    assert done["draft"]["tests"] == [
        ["噪声场景", "/data/test_noise_v2", DESC],
    ]
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft["id"])
        assert d.tests == [
            ["噪声场景", "/data/test_noise_v2", DESC],
        ]


# ---------------------------------------------------------------- 提示文案
def test_draft_system_text_no_longer_points_to_agent_settings_workspace_root(client, h_admin1, app, tmp_path):
    configure_agent(client, h_admin1, workspace_root=str(tmp_path))
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft["id"])
        user = db.get(User, d.user_id)
        text = _draft_system_text(db, user.id, d)
    assert "Agent 设置" not in text
    assert "填写训练工程目录" not in text
    assert "configure_training_env" in text
    assert "Agent 设置" not in DRAFT_TOOL_RULE
    # 不再把平台本机 workspace_root 路径拼进草稿 prompt，也不再声称可以访问用户本地路径
    assert str(tmp_path) not in text
    assert "可以访问用户在本对话消息中明确给出的本地路径" not in text
    assert "训练环境" in text and "测试环境" in text
    assert "SSH" in text and "env" in text
    assert "平台本机" in text or "本地磁盘" in text
    # 未绑定运行环境：提示先配置并绑定环境，文件工具不可用
    assert "尚未配置运行环境" in text and "bind_training_env" in text


def test_local_file_tool_error_message_no_longer_points_to_agent_settings(
    client, h_admin1, app, install_llm, tmp_path,
):
    configure_agent(client, h_admin1)
    outside = tmp_path / "secret.txt"
    outside.write_text("top-secret", encoding="utf-8")
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    tool_contents: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        last = body["messages"][-1]
        if last.get("role") == "tool":
            tool_contents.append(str(last.get("content") or ""))
            return _sse_response(*_sse_text("无法读取该文件。"))
        return _sse_response(*_sse_tool("read_file", {"path": str(outside), "purpose": "读取文件"}, call_id="rf1"))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, draft["id"], {"text": "读一下这个文件"})
    res = next(e for e in events if e["type"] == "tool_result")
    assert res["ok"] is False
    assert "尚未配置运行环境" in res["summary"]
    assert "configure_training_env" in res["summary"] and "bind_training_env" in res["summary"]
    assert "Agent 设置" not in res["summary"]
    assert tool_contents and "Agent 设置" not in tool_contents[0]
    assert "top-secret" not in tool_contents[0]


def test_remote_scope_path_error_messages_do_not_mention_agent_settings():
    """远端文件工具的路径越界 / 未配置提示不再指向「Agent 设置」里的本机训练工程目录。"""
    from app.services import remote_ssh
    from app.services.remote_tools import RemoteScope, _resolve_path

    target = remote_ssh.RemoteTarget(
        host="10.0.0.5", port=22, username="trainer", auth_type="password", password="pw",
    )
    scope = RemoteScope(target, read_roots=["/data/ref"], base="/data/ref")
    with pytest.raises(ValueError) as ei:
        _resolve_path(scope, "/etc/outside.txt")
    assert "路径超出允许范围" in str(ei.value) and "Agent 设置" not in str(ei.value)
    empty = RemoteScope(target)
    with pytest.raises(ValueError) as ei2:
        _resolve_path(empty, "rel/path.txt")
    assert "未配置训练工程目录" in str(ei2.value) and "Agent 设置" not in str(ei2.value)
