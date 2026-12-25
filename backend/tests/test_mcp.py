"""MCP 接入测试：数据模型/加密脱敏、CRUD API、Streamable HTTP 客户端协议、四类 Agent 集成。

全部使用 httpx.MockTransport 模拟 LLM 与 MCP 服务器，不访问外网。
"""

from __future__ import annotations

import json
import logging
import time
from contextlib import contextmanager

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.models import (
    ConversationDraft,
    Experiment,
    Goal,
    MCPServer,
    User,
)
from app.services import agent as agent_svc
from app.services import chat_runtime, coordinator, mcp, research_director_chat
from app.services.agent import _draft_rough_tokens, draft_agent_turn, experiment_workspace_agent
from tests.conftest import configure_agent, create_goal, create_project


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'mcp.db'}",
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


@pytest.fixture(autouse=True)
def _clear_mcp_cache():
    mcp.invalidate()
    yield
    mcp.invalidate()


# ---------------------------------------------------------------- fake MCP server
TOOLS = [
    {
        "name": "search_docs",
        "description": "搜索内部文档",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
    {
        "name": "create_issue",
        "description": "创建 issue",
        "inputSchema": None,
    },
]


class FakeMCPServer:
    """最小 Streamable HTTP MCP 服务端（支持 JSON 与 SSE 两种响应编码、分页、session id）。"""

    def __init__(self, *, sse: bool = False, session_id: str | None = "sess-1", page_size: int = 0,
                 expect_header: tuple[str, str] | None = None, fail_list: bool = False,
                 tool_result: dict | None = None):
        self.sse = sse
        self.session_id = session_id
        self.page_size = page_size
        self.expect_header = expect_header
        self.fail_list = fail_list
        self.tool_result = tool_result or {
            "content": [{"type": "text", "text": "找到 2 篇文档"}], "isError": False,
        }
        self.requests: list[dict] = []
        self.headers_seen: list[httpx.Headers] = []
        self.tool_calls: list[dict] = []
        self.notifications: list[dict] = []

    def _reply(self, obj: dict, headers: dict | None = None) -> httpx.Response:
        hdrs = dict(headers or {})
        if self.sse:
            hdrs["content-type"] = "text/event-stream"
            # 夹带一条无关通知事件 + 一行注释，验证按 id 匹配 JSON-RPC 响应
            body = (
                ": keepalive\n\n"
                "event: message\n"
                'data: {"jsonrpc":"2.0","method":"notifications/message","params":{"level":"info"}}\n\n'
                "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"
            )
            return httpx.Response(200, content=body.encode("utf-8"), headers=hdrs)
        hdrs["content-type"] = "application/json"
        return httpx.Response(200, content=json.dumps(obj, ensure_ascii=False).encode("utf-8"), headers=hdrs)

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        self.requests.append(body)
        self.headers_seen.append(request.headers)
        method = body.get("method")
        if self.session_id and method != "initialize":
            assert request.headers.get("mcp-session-id") == self.session_id, "session id 未透传"
        if self.expect_header:
            assert request.headers.get(self.expect_header[0]) == self.expect_header[1]
        if method == "initialize":
            hdrs = {"Mcp-Session-Id": self.session_id} if self.session_id else {}
            return self._reply({
                "jsonrpc": "2.0", "id": body["id"],
                "result": {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}},
                           "serverInfo": {"name": "fake", "version": "1.0"}},
            }, hdrs)
        if method == "notifications/initialized":
            self.notifications.append(body)
            return httpx.Response(202, content=b"")
        if method == "tools/list":
            if self.fail_list:
                return self._reply({"jsonrpc": "2.0", "id": body["id"], "error": {"code": -32000, "message": "list boom"}})
            cursor = (body.get("params") or {}).get("cursor")
            start = int(cursor) if cursor else 0
            if self.page_size:
                page = TOOLS[start:start + self.page_size]
                result: dict = {"tools": page}
                if start + self.page_size < len(TOOLS):
                    result["nextCursor"] = str(start + self.page_size)
            else:
                result = {"tools": TOOLS}
            return self._reply({"jsonrpc": "2.0", "id": body["id"], "result": result})
        if method == "tools/call":
            params = body.get("params") or {}
            self.tool_calls.append(params)
            if params.get("name") == "missing_tool":
                return self._reply({"jsonrpc": "2.0", "id": body["id"],
                                    "error": {"code": -32602, "message": "unknown tool"}})
            return self._reply({"jsonrpc": "2.0", "id": body["id"], "result": self.tool_result})
        if "id" not in body:
            return httpx.Response(202, content=b"")
        return self._reply({"jsonrpc": "2.0", "id": body["id"],
                            "error": {"code": -32601, "message": "method not found"}})


class BrokenMCPServer:
    """每次请求都抛网络异常（模拟服务器不可达 / 超时）。"""

    def __init__(self, exc: Exception | None = None):
        self.exc = exc
        self.calls = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        raise self.exc or httpx.ConnectError("connection refused", request=request)


# ---------------------------------------------------------------- llm helpers
def _sse_response(*chunks: dict, model: str = "orbit-demo") -> httpx.Response:
    body = "".join("data: " + json.dumps(c, ensure_ascii=False) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "text/event-stream"})


def _sse_text(text: str, model: str = "orbit-demo") -> list[dict]:
    return [{
        "id": "s", "object": "chat.completion.chunk", "model": model,
        "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": "stop"}],
    }]


def _sse_tool(name: str, args: dict, call_id: str = "call_1", model: str = "orbit-demo") -> list[dict]:
    raw = json.dumps(args, ensure_ascii=False)
    return [{
        "id": "s", "object": "chat.completion.chunk", "model": model,
        "choices": [{
            "index": 0,
            "delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function",
                                      "function": {"name": name, "arguments": raw}}]},
            "finish_reason": "tool_calls",
        }],
    }]


def _sse_raw_tool(name: str, raw_args: str, call_id: str = "call_1", model: str = "orbit-demo") -> list[dict]:
    half = max(1, len(raw_args) // 2)
    return [
        {"id": "s", "object": "chat.completion.chunk", "model": model,
         "choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function",
                                                             "function": {"name": name, "arguments": raw_args[:half]}}]},
                      "finish_reason": None}]},
        {"id": "s", "object": "chat.completion.chunk", "model": model,
         "choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": raw_args[half:]}}]},
                      "finish_reason": "tool_calls"}]},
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


@contextmanager
def _roles_on(app, handler, mcp_handler=None):
    """打开真实 Agent 角色并安装假 LLM / 假 MCP transport。"""
    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    old_mcp_transport = mcp._transport_override
    if mcp_handler is not None:
        app.state.mcp_transport = httpx.MockTransport(mcp_handler)
        mcp._transport_override = httpx.MockTransport(mcp_handler)
    try:
        yield
    finally:
        _wait_idle()
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None
        app.state.mcp_transport = None
        mcp._transport_override = old_mcp_transport


def _wait_idle(timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not chat_runtime.hub.active_keys():
            return
        time.sleep(0.02)
    raise AssertionError(f"background turns still active: {chat_runtime.hub.active_keys()}")


def _user_id(app, email="admin1@test.local") -> int:
    with app.state.session_factory() as db:
        return db.scalar(select(User.id).where(User.email == email))


def _add_server_via_api(client, h, *, name="Docs MCP", url="https://mcp.example.invalid/mcp", **extra) -> dict:
    payload = {"name": name, "url": url}
    payload.update(extra)
    r = client.post("/api/v1/me/mcp-servers", headers=h, json=payload)
    assert r.status_code == 200, r.text
    return r.json()


def _tool_names(tools: list[dict]) -> list[str]:
    return [t["function"]["name"] for t in tools]

@contextmanager
def _mcp_on(handler):
    """给 mcp 模块注入假 HTTP transport（Agent 循环内部不接收 transport 参数）。"""
    old = mcp._transport_override
    mcp._transport_override = httpx.MockTransport(handler)
    try:
        yield
    finally:
        mcp._transport_override = old


def _mcp_names_in(body: dict) -> list[str]:
    names = [str((t.get("function") or {}).get("name") or "") for t in (body.get("tools") or [])]
    return [n for n in names if n.startswith(mcp.MCP_PREFIX)]


# ================================================================ 1) 加密 / 脱敏 / CRUD
def test_mcp_update_blank_header_value_keeps_existing(client, h_admin1, app):
    r = client.post(
        "/api/v1/me/mcp-servers", headers=h_admin1,
        json={"name": "KeepHeader", "url": "https://mcp.example.com/mcp",
              "headers": [{"name": "Authorization", "value": "Bearer secret-token"}]},
    )
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    # 编辑时前端把未改动的旧 header 以空值回传，并新增一个 header
    r = client.put(
        f"/api/v1/me/mcp-servers/{sid}", headers=h_admin1,
        json={"name": "KeepHeader", "headers": [
            {"name": "Authorization", "value": ""},
            {"name": "X-New", "value": "v2"},
        ]},
    )
    assert r.status_code == 200, r.text
    assert set(r.json()["header_names"]) == {"Authorization", "X-New"}
    with app.state.session_factory() as db:
        row = db.get(__import__("app.models", fromlist=["MCPServer"]).MCPServer, sid)
        decrypted = {h["name"]: h["value"] for h in mcp.decrypt_headers(row.headers_enc, app.state.settings.fernet_secret)}
        assert decrypted == {"Authorization": "Bearer secret-token", "X-New": "v2"}
    # 空数组清空
    r = client.put(f"/api/v1/me/mcp-servers/{sid}", headers=h_admin1, json={"headers": []})
    assert r.status_code == 200 and r.json()["header_names"] == []

def test_mcp_server_headers_encrypted_and_redacted(client, h_admin1, app):
    r = client.post(
        "/api/v1/me/mcp-servers", headers=h_admin1,
        json={
            "name": "GitHub 工具", "url": "https://mcp.example.invalid/mcp",
            "headers": [
                {"name": "Authorization", "value": "Bearer top-secret-token"},
                {"name": "X-Api-Key", "value": "key-123"},
            ],
        },
    )
    assert r.status_code == 200, r.text
    created = r.json()
    assert "top-secret-token" not in r.text and "key-123" not in r.text
    assert created["header_names"] == ["Authorization", "X-Api-Key"]
    assert created["timeout_seconds"] == 30.0 and created["enabled"] is True
    assert created["transport"] == "http"
    sid = created["id"]

    # DB 只存密文，不存明文
    with app.state.session_factory() as db:
        row = db.get(MCPServer, sid)
        assert row is not None and row.headers_enc
        assert "top-secret-token" not in row.headers_enc and "Authorization" not in row.headers_enc
        decrypted = mcp.decrypt_headers(row.headers_enc, app.state.settings.fernet_secret)
        assert decrypted == [
            {"name": "Authorization", "value": "Bearer top-secret-token"},
            {"name": "X-Api-Key", "value": "key-123"},
        ]

    # 列表只返回 header_names，不含 value
    r = client.get("/api/v1/me/mcp-servers", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert "top-secret-token" not in r.text and "key-123" not in r.text
    servers = r.json()["servers"]
    assert len(servers) == 1
    assert servers[0]["header_names"] == ["Authorization", "X-Api-Key"]
    assert "headers" not in servers[0]

    # 更新省略 headers → 保留原值
    r = client.put(f"/api/v1/me/mcp-servers/{sid}", headers=h_admin1, json={"name": "GitHub 工具2"})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "GitHub 工具2"
    assert r.json()["header_names"] == ["Authorization", "X-Api-Key"]
    with app.state.session_factory() as db:
        row = db.get(MCPServer, sid)
        assert mcp.decrypt_headers(row.headers_enc, app.state.settings.fernet_secret)[0]["value"] == "Bearer top-secret-token"

    # headers 传新数组 → 替换
    r = client.put(f"/api/v1/me/mcp-servers/{sid}", headers=h_admin1,
                   json={"headers": [{"name": "X-New", "value": "new-val"}]})
    assert r.status_code == 200 and r.json()["header_names"] == ["X-New"]
    assert "new-val" not in r.text

    # headers 传 [] → 清空
    r = client.put(f"/api/v1/me/mcp-servers/{sid}", headers=h_admin1, json={"headers": []})
    assert r.status_code == 200 and r.json()["header_names"] == []
    with app.state.session_factory() as db:
        assert db.get(MCPServer, sid).headers_enc is None

    # 切换 enabled / 删除
    r = client.put(f"/api/v1/me/mcp-servers/{sid}", headers=h_admin1, json={"enabled": False, "timeout_seconds": 45})
    assert r.status_code == 200 and r.json()["enabled"] is False and r.json()["timeout_seconds"] == 45.0
    r = client.delete(f"/api/v1/me/mcp-servers/{sid}", headers=h_admin1)
    assert r.status_code == 200 and r.json()["ok"] is True
    assert client.get("/api/v1/me/mcp-servers", headers=h_admin1).json()["servers"] == []


@pytest.mark.parametrize("payload,needle", [
    ({"name": "", "url": "https://x.example/mcp"}, "名称"),
    ({"name": "a" * 81, "url": "https://x.example/mcp"}, "名称"),
    ({"name": "x", "url": "ftp://x.example/mcp"}, "http"),
    ({"name": "x", "url": "not-a-url"}, "http"),
    ({"name": "x", "url": "https://x.example/mcp", "timeout_seconds": 4}, "超时"),
    ({"name": "x", "url": "https://x.example/mcp", "timeout_seconds": 121}, "超时"),
    ({"name": "x", "url": "https://x.example/mcp", "transport": "stdio"}, "transport"),
    ({"name": "x", "url": "https://x.example/mcp", "headers": [{"name": "Bad Header", "value": "1"}]}, "header"),
    ({"name": "x", "url": "https://x.example/mcp", "headers": [{"name": "", "value": "1"}]}, "header"),
    ({"name": "x", "url": "https://x.example/mcp", "headers": [{"name": "X-A", "value": "a\nb"}]}, "换行"),
])
def test_mcp_server_create_validation(client, h_admin1, payload, needle):
    r = client.post("/api/v1/me/mcp-servers", headers=h_admin1, json=payload)
    assert r.status_code == 422, r.text
    assert needle in r.json()["detail"]


def test_mcp_server_update_and_ownership_validation(client, h_admin1, h_member1):
    server = _add_server_via_api(client, h_admin1)
    sid = server["id"]
    r = client.put(f"/api/v1/me/mcp-servers/{sid}", headers=h_admin1, json={"url": "ftp://bad"})
    assert r.status_code == 422
    r = client.put(f"/api/v1/me/mcp-servers/{sid}", headers=h_admin1, json={"timeout_seconds": 1})
    assert r.status_code == 422
    r = client.put(f"/api/v1/me/mcp-servers/{sid}", headers=h_admin1, json={"name": ""})
    assert r.status_code == 422
    assert client.get("/api/v1/me/mcp-servers", headers=h_admin1).json()["servers"][0]["url"] == server["url"]
    assert client.put(f"/api/v1/me/mcp-servers/{sid}", headers=h_member1, json={"name": "x"}).status_code == 404
    assert client.delete(f"/api/v1/me/mcp-servers/{sid}", headers=h_member1).status_code == 404
    assert client.post(f"/api/v1/me/mcp-servers/{sid}/test", headers=h_member1).status_code == 404
    assert client.get("/api/v1/me/mcp-servers", headers=h_member1).json()["servers"] == []
    assert client.delete("/api/v1/me/mcp-servers/99999", headers=h_admin1).status_code == 404

# ================================================================ 2) Streamable HTTP 客户端协议
def _client(fake: FakeMCPServer, *, headers=None, timeout=10.0) -> mcp.MCPClient:
    return mcp.MCPClient("https://mcp.example.invalid/mcp", headers, timeout=timeout,
                         transport=httpx.MockTransport(fake.handler))


def test_mcp_client_initialize_list_and_call_json():
    fake = FakeMCPServer(sse=False)
    with _client(fake, headers=[{"name": "Authorization", "value": "Bearer abc"}]) as c:
        init = c.initialize()
        assert init["serverInfo"]["name"] == "fake"
        assert c.session_id == "sess-1"
        tools = c.list_tools()
        assert [t["name"] for t in tools] == ["search_docs", "create_issue"]
        assert tools[0]["inputSchema"]["required"] == ["query"]
        assert tools[1]["inputSchema"] == {"type": "object", "properties": {}, "required": []}
        ok, text = c.call_tool("search_docs", {"query": "orbit"})
        assert ok is True and text == "找到 2 篇文档"
    assert [r["method"] for r in fake.requests] == [
        "initialize", "notifications/initialized", "tools/list", "tools/call",
    ]
    assert fake.notifications == [{"jsonrpc": "2.0", "method": "notifications/initialized"}]
    assert "id" not in fake.notifications[0]
    assert fake.tool_calls == [{"name": "search_docs", "arguments": {"query": "orbit"}}]
    first = fake.headers_seen[0]
    assert first["content-type"] == "application/json"
    assert "application/json" in first["accept"] and "text/event-stream" in first["accept"]
    assert first["authorization"] == "Bearer abc"
    assert all(h.get("mcp-session-id") == "sess-1" for h in fake.headers_seen[1:])


def test_mcp_client_sse_response_encoding():
    fake = FakeMCPServer(sse=True)
    with _client(fake) as c:
        c.initialize()
        tools = c.list_tools()
        ok, text = c.call_tool("search_docs", {"query": "sse"})
    assert [t["name"] for t in tools] == ["search_docs", "create_issue"]
    assert ok is True and text == "找到 2 篇文档"
    # SSE 里夹带的 notifications/message 不影响按 id 匹配响应
    assert [r["method"] for r in fake.requests] == [
        "initialize", "notifications/initialized", "tools/list", "tools/call",
    ]


def test_mcp_client_pagination_and_session_absent():
    fake = FakeMCPServer(page_size=1, session_id=None)
    with _client(fake) as c:
        c.initialize()
        tools = c.list_tools()
    assert [t["name"] for t in tools] == ["search_docs", "create_issue"]
    list_reqs = [r for r in fake.requests if r.get("method") == "tools/list"]
    assert list_reqs[0].get("params") == {} and list_reqs[1].get("params") == {"cursor": "1"}
    assert all("mcp-session-id" not in h for h in fake.headers_seen)


def test_mcp_client_structured_content_and_is_error():
    fake = FakeMCPServer(tool_result={
        "content": [
            {"type": "text", "text": "第一行"}, {"type": "image", "data": "xx"}, {"type": "text", "text": "第二行"},
        ],
        "structuredContent": {"count": 2, "items": ["a"]},
    })
    with _client(fake) as c:
        c.initialize()
        ok, text = c.call_tool("search_docs", {})
    assert ok is True
    assert text.startswith("第一行\n第二行\n\n")
    assert json.loads(text.split("\n\n", 1)[1]) == {"count": 2, "items": ["a"]}

    err_fake = FakeMCPServer(tool_result={"content": [{"type": "text", "text": "权限不足"}], "isError": True})
    with _client(err_fake) as c:
        c.initialize()
        ok, text = c.call_tool("search_docs", {})
    assert ok is False and text == "权限不足"


def test_mcp_client_jsonrpc_error_and_timeout():
    fake = FakeMCPServer()
    with _client(fake) as c:
        c.initialize()
        with pytest.raises(mcp.MCPError) as ei:
            c.call_tool("missing_tool", {})
        assert "unknown tool" in str(ei.value)

    bad_list = FakeMCPServer(fail_list=True)
    with _client(bad_list) as c:
        c.initialize()
        with pytest.raises(mcp.MCPError) as ei:
            c.list_tools()
        assert "list boom" in str(ei.value)

    slow = BrokenMCPServer(httpx.ReadTimeout("timed out"))
    with _client(slow) as c:
        with pytest.raises(mcp.MCPError) as ei:
            c.initialize()
        assert "超时" in str(ei.value)

    down = BrokenMCPServer(httpx.ConnectError("refused"))
    with _client(down) as c:
        with pytest.raises(mcp.MCPError) as ei:
            c.initialize()
        assert "不可达" in str(ei.value)


def test_mcp_tool_naming_slug_and_legal_chars():
    assert mcp.slugify("My GitHub Tools!") == "my_github_tools"
    assert mcp.slugify("中文 名字") == "server"
    assert mcp.slugify("A__B--C") == "a_b_c"
    name = mcp.public_tool_name(7, "Docs MCP", "get issue.v2/full")
    assert name.startswith("mcp__docs_mcp__") and name.endswith("_7")
    assert mcp.re.match(r"^[a-zA-Z0-9_-]+$", name)
    assert mcp.parse_public_tool_name(name) == ("docs_mcp", "get_issue_v2_full", 7)
    long_name = mcp.public_tool_name(123456, "a" * 100, "b" * 200)
    assert len(long_name) == 64 and mcp.parse_public_tool_name(long_name)[2] == 123456
    assert mcp.is_mcp_tool(long_name) and mcp.is_mcp_tool("mcp__x")
    assert not mcp.is_mcp_tool("read_profile") and not mcp.is_mcp_tool(None)
    assert mcp.parse_public_tool_name("mcp__onlyslug") is None

def test_mcp_test_server_and_probe(client, h_admin1, app):
    server = _add_server_via_api(client, h_admin1, name="Docs MCP",
                                 headers=[{"name": "Authorization", "value": "Bearer probe"}])
    fake = FakeMCPServer(expect_header=("Authorization", "Bearer probe"))
    with _mcp_on(fake.handler):
        r = client.post(f"/api/v1/me/mcp-servers/{server['id']}/test", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is True and "2 个工具" in data["message"]
    assert [t["name"] for t in data["tools"]] == ["search_docs", "create_issue"]
    assert all(len(t["description"]) <= 200 for t in data["tools"])
    assert "Bearer probe" not in r.text

    # 连接失败返回 200 + ok=False + message
    with _mcp_on(BrokenMCPServer().handler):
        r = client.post(f"/api/v1/me/mcp-servers/{server['id']}/test", headers=h_admin1)
    assert r.status_code == 200 and r.json()["ok"] is False and "连接失败" in r.json()["message"]

    # probe：临时配置，不落库；描述截断到 200 字
    long_desc = "说明" * 200
    probe_fake = FakeMCPServer()
    probe_fake_desc = [{"name": "long_tool", "description": long_desc, "inputSchema": {}}]
    probe_fake.tool_result = {"content": [{"type": "text", "text": "ok"}]}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body.get("method") == "tools/list":
            return probe_fake._reply({"jsonrpc": "2.0", "id": body["id"], "result": {"tools": probe_fake_desc}})
        return probe_fake.handler(request)

    with _mcp_on(handler):
        r = client.post("/api/v1/me/mcp-servers/probe", headers=h_admin1,
                        json={"name": "临时", "url": "https://probe.example.invalid/mcp", "timeout_seconds": 12})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is True
    assert data["tools"] == [{"name": "long_tool", "description": ("说明" * 200)[:200]}]
    # probe 不保存
    assert client.get("/api/v1/me/mcp-servers", headers=h_admin1).json()["servers"][0]["id"] == server["id"]
    assert len(client.get("/api/v1/me/mcp-servers", headers=h_admin1).json()["servers"]) == 1
    # probe 非法 URL 返回 ok=False
    r = client.post("/api/v1/me/mcp-servers/probe", headers=h_admin1, json={"name": "x", "url": "ftp://bad"})
    assert r.status_code == 200 and r.json()["ok"] is False


# ================================================================ 3) 工具清单 / dispatch / 缓存 / 不可用
def test_mcp_tools_for_user_injects_and_caches(client, h_admin1, app):
    server = _add_server_via_api(client, h_admin1, name="Docs MCP",
                                 headers=[{"name": "Authorization", "value": "Bearer list-secret"}])
    uid = _user_id(app)
    fake = FakeMCPServer(expect_header=("Authorization", "Bearer list-secret"))
    transport = httpx.MockTransport(fake.handler)
    with app.state.session_factory() as db:
        tools = mcp.mcp_tools_for_user(db, uid, transport=transport, secret=app.state.settings.fernet_secret)
        names = _tool_names(tools)
        assert names == [
            f"mcp__docs_mcp__search_docs_{server['id']}",
            f"mcp__docs_mcp__create_issue_{server['id']}",
        ]
        for tool in tools:
            fn = tool["function"]
            assert fn["description"].startswith("[MCP:Docs MCP] ")
            assert mcp.EXTERNAL_DATA_HINT in fn["description"]
            params = fn["parameters"]
            assert params["type"] == "object" and isinstance(params["properties"], dict)
            assert isinstance(params["required"], list)
        assert tools[0]["function"]["parameters"]["required"] == ["query"]
        assert tools[1]["function"]["parameters"] == {"type": "object", "properties": {}, "required": []}

        # 缓存命中：第二次不再请求 tools/list（TTL 60 秒）
        mcp.mcp_tools_for_user(db, uid, transport=transport, secret=app.state.settings.fernet_secret)
        list_calls = len([r for r in fake.requests if r.get("method") == "tools/list"])
        assert list_calls == 1
        mcp.invalidate(server_id=server["id"])
        mcp.mcp_tools_for_user(db, uid, transport=transport, secret=app.state.settings.fernet_secret)
        assert len([r for r in fake.requests if r.get("method") == "tools/list"]) == 2

    # 停用后不返回
    client.put(f"/api/v1/me/mcp-servers/{server['id']}", headers=h_admin1, json={"enabled": False})
    with app.state.session_factory() as db:
        assert mcp.mcp_tools_for_user(db, uid, transport=transport, secret=app.state.settings.fernet_secret) == []


def test_mcp_tools_for_user_skips_unavailable_server(client, h_admin1, app, caplog):
    _add_server_via_api(client, h_admin1, name="坏服务器", url="https://bad.example.invalid/mcp")
    good = _add_server_via_api(client, h_admin1, name="好服务器", url="https://good.example.invalid/mcp")
    uid = _user_id(app)
    broken = BrokenMCPServer()
    fake = FakeMCPServer()

    def handler(request: httpx.Request) -> httpx.Response:
        if "bad.example.invalid" in str(request.url):
            return broken.handler(request)
        return fake.handler(request)

    with caplog.at_level(logging.WARNING, logger="orbit.mcp"):
        with app.state.session_factory() as db:
            tools = mcp.mcp_tools_for_user(db, uid, transport=httpx.MockTransport(handler),
                                           secret=app.state.settings.fernet_secret)
    assert [t["function"]["name"] for t in tools] == [
        f"mcp__server__search_docs_{good['id']}", f"mcp__server__create_issue_{good['id']}",
    ]
    assert any("不可用，已跳过" in r.message for r in caplog.records)
    assert broken.calls >= 1

    client.delete(f"/api/v1/me/mcp-servers/{good['id']}", headers=h_admin1)
    with app.state.session_factory() as db:
        assert mcp.mcp_tools_for_user(db, uid, transport=httpx.MockTransport(handler),
                                      secret=app.state.settings.fernet_secret) == []

def test_mcp_dispatch_success_errors_and_truncation(client, h_admin1, app):
    server = _add_server_via_api(client, h_admin1, name="Docs MCP",
                                 headers=[{"name": "Authorization", "value": "Bearer d"}])
    uid = _user_id(app)
    fake = FakeMCPServer(tool_result={"content": [{"type": "text", "text": "x" * 10000}], "isError": False})
    sid = server["id"]
    tool = f"mcp__docs_mcp__search_docs_{sid}"
    with _mcp_on(fake.handler):
        with app.state.session_factory() as db:
            ok, summary, content = mcp.dispatch(db, uid, tool, {"query": "orbit"},
                                                secret=app.state.settings.fernet_secret)
            assert ok is True and "调用成功" in summary
            assert len(content) < 8200 and content.endswith("已截断）")
            assert fake.tool_calls[-1] == {"name": "search_docs", "arguments": {"query": "orbit"}}

            # 工具不存在 → JSON-RPC error 转成 ok=False + 错误文本（不抛异常）
            missing = f"mcp__docs_mcp__missing_tool_{sid}"
            ok, summary, content = mcp.dispatch(db, uid, missing, {})
            assert ok is False and summary == "MCP 工具调用失败" and "unknown tool" in content

            # 未知工具名 / 非 MCP 工具 / 未知服务器
            ok, summary, content = mcp.dispatch(db, uid, "mcp__nothing", {})
            assert ok is False and summary == "MCP 工具调用失败"
            ok, summary, content = mcp.dispatch(db, uid, "read_profile", {})
            assert ok is False and summary == "MCP 工具调用失败"
            ok, summary, content = mcp.dispatch(db, uid, f"mcp__docs_mcp__search_docs_{sid + 99}", {})
            assert ok is False and "未找到" in content

            # 其他用户不能调用
            other_uid = _user_id(app, "member1@test.local")
            ok, _summary, content = mcp.dispatch(db, other_uid, tool, {})
            assert ok is False and "未找到" in content

    # 服务器不可达错误被吞掉；停用后直接拒绝
    broken = BrokenMCPServer()
    with _mcp_on(broken.handler):
        with app.state.session_factory() as db:
            ok, summary, content = mcp.dispatch(db, uid, tool, {})
            assert ok is False and summary == "MCP 工具调用失败" and "不可达" in content
    client.put(f"/api/v1/me/mcp-servers/{sid}", headers=h_admin1, json={"enabled": False})
    with app.state.session_factory() as db:
        ok, summary, content = mcp.dispatch(db, uid, tool, {})
        assert ok is False and "停用" in content

# ================================================================ 4) 四类 Agent 集成（工具注入 + 调用回传）
def _first_mcp_name(names: list[str], needle: str) -> str:
    for name in names:
        if needle in name and name.startswith("mcp__"):
            return name
    raise AssertionError(f"工具清单中未找到包含 {needle} 的 MCP 工具：{names}")


def _tool_result_contents(body: dict) -> list[str]:
    return [str(m.get("content") or "") for m in (body.get("messages") or []) if m.get("role") == "tool"]


def test_draft_agent_injects_and_dispatches_mcp_tool(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=32000)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    server = _add_server_via_api(client, h_admin1, name="Docs MCP",
                                 headers=[{"name": "Authorization", "value": "Bearer draft-secret"}])
    fake = FakeMCPServer(expect_header=("Authorization", "Bearer draft-secret"))
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            target = _first_mcp_name(_mcp_names_in(body), "search_docs")
            return _sse_response(*_sse_raw_tool(target, json.dumps({"query": "orbit"})))
        return _sse_response(*_sse_text("已查询文档。"))

    with _roles_on(app, handler, fake.handler):
        with app.state.session_factory() as db:
            user = db.scalar(select(User).where(User.email == "admin1@test.local"))
            draft = db.get(ConversationDraft, d["id"])
            events = list(draft_agent_turn(
                db, user, draft, text="查一下文档", settings=app.state.settings,
                transport=app.state.llm_transport,
            ))
            db.commit()
    assert events[-1]["type"] == "done"
    tool_call = next(e for e in events if e["type"] == "tool_call")
    tool_result = next(e for e in events if e["type"] == "tool_result")
    expected = f"mcp__docs_mcp__search_docs_{server['id']}"
    assert tool_call["name"] == expected
    assert tool_result["ok"] is True and "调用成功" in tool_result["summary"]
    assert _mcp_names_in(calls[0]) == [
        f"mcp__docs_mcp__search_docs_{server['id']}",
        f"mcp__docs_mcp__create_issue_{server['id']}",
    ]
    first_names = [(t.get("function") or {}).get("name") for t in calls[0]["tools"]]
    assert "update_profile" in first_names and expected in first_names
    assert "找到 2 篇文档" in _tool_result_contents(calls[1])[-1]
    assert fake.tool_calls[-1] == {"name": "search_docs", "arguments": {"query": "orbit"}}
    assert fake.headers_seen[0]["authorization"] == "Bearer draft-secret"


def test_coordinator_injects_and_dispatches_mcp_tool(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=32000)
    p = create_project(client, h_admin1, name="MCP 协调项目")
    g = create_goal(client, h_admin1, p["id"], name="MCP 协调目标", target=[99.9, None, None], concurrency=1)
    r = client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1)
    assert r.status_code == 200, r.text
    server = _add_server_via_api(client, h_admin1, name="Docs MCP")
    fake = FakeMCPServer()
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            target = _first_mcp_name(_mcp_names_in(body), "search_docs")
            return _sse_response(*_sse_raw_tool(target, json.dumps({"query": "coord"})))
        return _sse_response(*_sse_text("已查询并汇报。"))

    with _roles_on(app, handler, fake.handler):
        with app.state.session_factory() as db:
            user = db.scalar(select(User).where(User.email == "admin1@test.local"))
            events = list(coordinator.stream_chat(
                db, user, g["id"], "查一下文档", settings=app.state.settings,
                transport=app.state.llm_transport, save_user_messages=True,
            ))
            db.commit()
    assert events[-1]["type"] == "done"
    expected = f"mcp__docs_mcp__search_docs_{server['id']}"
    first_names = [(t.get("function") or {}).get("name") for t in calls[0]["tools"]]
    assert expected in first_names and "read_project_config" in first_names
    tool_result = next(e for e in events if e["type"] == "tool_result")
    assert tool_result["name"] == expected and tool_result["ok"] is True
    assert "找到 2 篇文档" in tool_result["output"] and "调用成功" in tool_result["summary"]
    assert "找到 2 篇文档" in _tool_result_contents(calls[1])[-1]
    assert fake.tool_calls[-1] == {"name": "search_docs", "arguments": {"query": "coord"}}

def test_director_injects_and_dispatches_mcp_tool(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=32000)
    p = create_project(client, h_admin1, name="MCP 专家项目")
    server = _add_server_via_api(client, h_admin1, name="Docs MCP")
    fake = FakeMCPServer()
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            target = _first_mcp_name(_mcp_names_in(body), "search_docs")
            return _sse_response(*_sse_raw_tool(target, json.dumps({"query": "director"})))
        return _sse_response(*_sse_text("已根据文档给出建议。"))

    with _roles_on(app, handler, fake.handler):
        with app.state.session_factory() as db:
            user = db.scalar(select(User).where(User.email == "admin1@test.local"))
            events = list(research_director_chat.stream_chat(
                db, user, p["id"], "查一下文档", settings=app.state.settings,
                transport=app.state.llm_transport, save_user_messages=True,
            ))
            db.commit()
    assert events[-1]["type"] == "done"
    expected = f"mcp__docs_mcp__search_docs_{server['id']}"
    first_tools = [(t.get("function") or {}).get("name") for t in calls[0]["tools"]]
    assert expected in first_tools and "read_strategy" in first_tools
    tool_result = next(e for e in events if e["type"] == "tool_result")
    assert tool_result["name"] == expected and tool_result["ok"] is True
    assert "找到 2 篇文档" in tool_result["output"]
    assert "找到 2 篇文档" in _tool_result_contents(calls[1])[-1]
    assert fake.tool_calls[-1] == {"name": "search_docs", "arguments": {"query": "director"}}


def test_workspace_agent_injects_and_dispatches_mcp_tool(client, h_admin1, app, tmp_path):
    configure_agent(client, h_admin1, context_tokens=32000)
    p = create_project(client, h_admin1, name="MCP 工作区项目")
    g = create_goal(client, h_admin1, p["id"], name="MCP 工作区目标", target=[99.9, None, None], concurrency=1)
    ws = tmp_path / f"ws-{g['id']}"
    ws.mkdir(parents=True, exist_ok=True)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书：测试实验", state="running", workspace=str(ws),
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id
    server = _add_server_via_api(client, h_admin1, name="Docs MCP")
    fake = FakeMCPServer()
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            target = _first_mcp_name(_mcp_names_in(body), "search_docs")
            return _sse_response(*_sse_raw_tool(target, json.dumps({"query": "workspace"})))
        return _sse_response(*_sse_text("已完成查询。"))

    with _roles_on(app, handler, fake.handler):
        with app.state.session_factory() as db:
            goal = db.get(Goal, g["id"])
            exp = db.get(Experiment, exp_id)
            result, _run = experiment_workspace_agent(
                db, goal, exp, idea=None, settings=app.state.settings,
                transport=app.state.llm_transport,
            )
            db.commit()
    assert result and result["summary"] == "已完成查询。"
    expected = f"mcp__docs_mcp__search_docs_{server['id']}"
    first_tools = [(t.get("function") or {}).get("name") for t in calls[0]["tools"]]
    assert expected in first_tools and "submit_training" in first_tools
    assert "找到 2 篇文档" in _tool_result_contents(calls[1])[-1]
    assert fake.tool_calls[-1] == {"name": "search_docs", "arguments": {"query": "workspace"}}

    # trace 里记录 MCP 工具调用与结果（tool_manifest 也包含 MCP 工具）
    r = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    manifest_names = [t["name"] for t in data.get("tools") or []]
    assert expected in manifest_names
    results = [e for e in data["events"] if e["type"] == "tool_result" and e["name"] == expected]
    assert results and results[0]["ok"] is True and "找到 2 篇文档" in results[0]["output"]

def test_mcp_tool_failure_is_swallowed_in_loop(client, h_admin1, app):
    """协调者循环里 MCP 服务器不可达：不抛异常，tool_result ok=False，模型照常继续。"""
    configure_agent(client, h_admin1, context_tokens=32000)
    p = create_project(client, h_admin1, name="MCP 失败项目")
    g = create_goal(client, h_admin1, p["id"], name="MCP 失败目标", target=[99.9, None, None], concurrency=1)
    assert client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1).status_code == 200
    _add_server_via_api(client, h_admin1, name="Docs MCP")
    fake = FakeMCPServer()
    broken = BrokenMCPServer()
    calls: list[dict] = []
    state = {"down": False}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            target = _first_mcp_name(_mcp_names_in(body), "search_docs")
            state["down"] = True
            return _sse_response(*_sse_raw_tool(target, json.dumps({"query": "x"})))
        return _sse_response(*_sse_text("MCP 不可用，改用内置工具。"))

    def mcp_handler(request: httpx.Request) -> httpx.Response:
        return broken.handler(request) if state["down"] else fake.handler(request)

    with _roles_on(app, handler, mcp_handler):
        with app.state.session_factory() as db:
            user = db.scalar(select(User).where(User.email == "admin1@test.local"))
            events = list(coordinator.stream_chat(
                db, user, g["id"], "查一下", settings=app.state.settings,
                transport=app.state.llm_transport, save_user_messages=True,
            ))
            db.commit()
    assert events[-1]["type"] == "done"
    tool_result = next(e for e in events if e["type"] == "tool_result")
    assert tool_result["ok"] is False and tool_result["summary"] == "MCP 工具调用失败"
    assert "不可达" in tool_result["output"]
    assert "不可达" in _tool_result_contents(calls[1])[-1]


def test_mcp_in_agent_loops_skips_broken_server_and_keeps_builtin(client, h_admin1, app, caplog):
    """草稿 / 协调者 / 研究总监循环中坏 MCP 服务器被跳过，内置工具照常出现在 tools 里。"""
    configure_agent(client, h_admin1, context_tokens=32000)
    _add_server_via_api(client, h_admin1, name="坏服务器", url="https://bad.example.invalid/mcp")
    broken = BrokenMCPServer()
    p = create_project(client, h_admin1, name="MCP 降级项目")
    g = create_goal(client, h_admin1, p["id"], name="MCP 降级目标", target=[99.9, None, None], concurrency=1)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return _sse_response(*_sse_text("好的。"))

    with caplog.at_level(logging.WARNING, logger="orbit.mcp"):
        with _roles_on(app, handler, broken.handler):
            with app.state.session_factory() as db:
                user = db.scalar(select(User).where(User.email == "admin1@test.local"))
                draft = db.get(ConversationDraft, d["id"])
                events = list(draft_agent_turn(
                    db, user, draft, text="你好", settings=app.state.settings,
                    transport=app.state.llm_transport,
                ))
                db.commit()
            with app.state.session_factory() as db:
                user = db.scalar(select(User).where(User.email == "admin1@test.local"))
                events2 = list(coordinator.stream_chat(
                    db, user, g["id"], "你好", settings=app.state.settings,
                    transport=app.state.llm_transport, save_user_messages=True,
                ))
                db.commit()
            with app.state.session_factory() as db:
                user = db.scalar(select(User).where(User.email == "admin1@test.local"))
                events3 = list(research_director_chat.stream_chat(
                    db, user, p["id"], "你好", settings=app.state.settings,
                    transport=app.state.llm_transport, save_user_messages=True,
                ))
                db.commit()
    assert events[-1]["type"] == "done" and events2[-1]["type"] == "done" and events3[-1]["type"] == "done"
    assert len(calls) == 3
    names = [[(t.get("function") or {}).get("name") for t in body["tools"]] for body in calls]
    assert "update_profile" in names[0] and "read_project_config" in names[1] and "read_strategy" in names[2]
    assert all(not n.startswith(mcp.MCP_PREFIX) for group in names for n in group)
    assert sum("不可用，已跳过" in r.message for r in caplog.records) >= 3


def test_mcp_disabled_users_get_only_builtin_tools(client, h_admin1, app):
    """没有配置 MCP 的用户工具清单与内置工具完全一致（不依赖网络）。"""
    _add_server_via_api(client, h_admin1, name="Docs MCP")
    member_id = _user_id(app, "member1@test.local")
    with app.state.session_factory() as db:
        assert mcp.mcp_tools_for_user(db, member_id) == []
    assert agent_svc._draft_tools_for(None, member_id) is agent_svc.DRAFT_TOOLS
    assert agent_svc._workspace_tools_for(None, member_id) is agent_svc.WORKSPACE_TOOLS
    assert coordinator._chat_tools_for(None, member_id) is coordinator.CHAT_TOOLS
    assert research_director_chat._director_tools(None, member_id) is research_director_chat.TOOLS


def test_mcp_token_estimates_include_mcp_tools(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=32000)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    uid = _user_id(app)
    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, d["id"])
        opts = agent_svc.resolve_options(agent_svc._cfg(db, uid), app.state.settings)
        base_usage = agent_svc.draft_context_usage(db, uid, draft, app.state.settings)
        base_rough = _draft_rough_tokens(db, uid, draft, opts, app.state.settings)
    _add_server_via_api(client, h_admin1, name="Docs MCP")
    fake = FakeMCPServer()
    with _mcp_on(fake.handler):
        with app.state.session_factory() as db:
            draft = db.get(ConversationDraft, d["id"])
            usage = agent_svc.draft_context_usage(db, uid, draft, app.state.settings)
            rough = _draft_rough_tokens(db, uid, draft, opts, app.state.settings)
    tools_part = {p["key"]: p["tokens"] for p in usage["parts"]}["tools"]
    base_tools_part = {p["key"]: p["tokens"] for p in base_usage["parts"]}["tools"]
    assert tools_part > base_tools_part and rough > base_rough