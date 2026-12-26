"""内网站点（内网网页 / Wiki）搜索与抓取测试。

覆盖：内网站点 CRUD（加密脱敏 / 编辑契约 / 校验）、鉴权头构造、``intranet_search``（MediaWiki API、SearXNG 形态、
HTML 搜索页）、``web_fetch`` 白名单内网站点（自动带鉴权 / 重定向逐跳校验 / 未白名单内网仍拒绝）、四类 Agent
工具清单与分发、``GET /me/web-tools`` 返回。

全部使用 ``httpx.MockTransport`` 模拟内网站点与 LLM，不访问真实网络。
"""

from __future__ import annotations

import base64
import json
import time
from contextlib import contextmanager

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.models import AuditLog, ConversationDraft, Experiment, Goal, IntranetSite, User
from app.services import agent as agent_svc
from app.services import chat_runtime, coordinator, research_director_chat, web_search
from app.services.agent import draft_agent_turn, experiment_workspace_agent
from tests.conftest import configure_agent, create_goal, create_project


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'intranet.db'}",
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
        search_provider="",
        search_api_key="",
        search_base_url="",
        search_timeout_seconds=5.0,
        web_fetch_allow_private=False,
        intranet_fetch_timeout_seconds=5.0,
    )


@pytest.fixture(autouse=True)
def _clean_intranet_state():
    web_search.clear_cache()
    web_search._transport_override = None
    # 内网测试域名多为 *.corp.local / *.invalid，不做真实 DNS 解析（DNS 解析用例单独开启）
    web_search._resolve_hostnames = False
    yield
    web_search.clear_cache()
    web_search._transport_override = None
    web_search._resolve_hostnames = True


# ---------------------------------------------------------------- helpers
def _tool_names(tools: list[dict]) -> list[str]:
    return [(t.get("function") or {}).get("name") for t in tools]


def _tool_result_contents(body: dict) -> list[str]:
    return [str(m.get("content") or "") for m in (body.get("messages") or []) if m.get("role") == "tool"]


def _user_id(app, email="admin1@test.local") -> int:
    with app.state.session_factory() as db:
        return db.scalar(select(User.id).where(User.email == email))


def _searxng(base: Settings) -> Settings:
    return base.model_copy(update={"search_provider": "searxng", "search_base_url": "https://searx.example.invalid"})


def _site_row(app, *, email="admin1@test.local", name="Corp Wiki", base_url="http://wiki.corp.local",
              kind="mediawiki", auth_type="none", headers=None, enabled=True) -> int:
    """直接写库插一条内网站点（headers 按部署 Fernet 密钥加密），返回 id。"""
    settings = app.state.settings
    with app.state.session_factory() as db:
        uid = db.scalar(select(User.id).where(User.email == email))
        row = IntranetSite(
            user_id=uid, name=name, base_url=base_url, kind=kind, auth_type=auth_type,
            headers_enc=web_search.encrypt_site_headers(headers or [], settings.fernet_secret),
            enabled=enabled,
        )
        db.add(row)
        db.commit()
        return int(row.id)


def _dispatch(app, tool, args, handler, *, email="admin1@test.local", settings=None):
    cfg = settings or app.state.settings
    with app.state.session_factory() as db:
        uid = db.scalar(select(User.id).where(User.email == email))
        return web_search.dispatch(
            tool, args, cfg, db=db, user_id=uid, secret=cfg.fernet_secret,
            transport=httpx.MockTransport(handler),
        )


@contextmanager
def _web_transport(handler):
    old = web_search._transport_override
    web_search._transport_override = httpx.MockTransport(handler)
    try:
        yield
    finally:
        web_search._transport_override = old


def _parse_intranet_results(content: str) -> list[dict]:
    assert content.startswith("（内网数据）"), content[:80]
    body = content.split("\n\n", 1)[1]
    if "\n\n（部分站点检索失败：" in body:
        body = body.split("\n\n（部分站点检索失败：", 1)[0]
    return json.loads(body)


def _basic(user: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")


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


def _wait_idle(timeout=8.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not chat_runtime.hub.active_keys():
            return
        time.sleep(0.02)
    raise AssertionError(f"background turns still active: {chat_runtime.hub.active_keys()}")


@contextmanager
def _roles_on(app, llm_handler, web_handler=None):
    """打开真实 Agent 角色，安装假 LLM / 假网络 transport（与 test_web_search 一致）。"""
    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(llm_handler)
    old = web_search._transport_override
    if web_handler is not None:
        web_search._transport_override = httpx.MockTransport(web_handler)
    try:
        yield
    finally:
        _wait_idle()
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None
        web_search._transport_override = old


# ================================================================ 1) URL 匹配 / 鉴权头 / 工具定义
def test_site_url_matching_normalization():
    m = web_search.site_matches_url
    assert m("http://wiki.corp.local", "http://wiki.corp.local/any/path")
    assert m("http://wiki.corp.local/wiki", "http://wiki.corp.local/wiki")
    assert m("http://wiki.corp.local/wiki", "http://wiki.corp.local/wiki/Page")
    assert not m("http://wiki.corp.local/wiki", "http://wiki.corp.local/wikix")
    assert not m("http://wiki.corp.local/wiki", "http://wiki.corp.local/other")
    assert not m("http://wiki.corp.local", "http://wiki.corp.local.evil.com/x")
    # 默认端口按 scheme 归一化：http↔https 默认端口视为同一 host:port；显式非默认端口必须一致
    assert m("https://wiki.corp.local/wiki", "http://wiki.corp.local/wiki/A")
    assert m("https://wiki.corp.local", "https://WIKI.CORP.LOCAL:443/a")
    assert not m("http://wiki.corp.local:8080", "http://wiki.corp.local/wiki")
    assert m("http://wiki.corp.local:8080", "http://wiki.corp.local:8080/wiki/a")
    assert not m("http://wiki.corp.local:8080", "http://wiki.corp.local:8081/wiki/a")
    assert not m("http://127.0.0.1:8000/wiki", "http://127.0.0.1:8001/wiki")
    assert not m("ftp://wiki.corp.local", "ftp://wiki.corp.local/x")
    assert not m("http://wiki.corp.local/wiki", "not a url")
    # 路径跳转（含百分号编码的 ..）不能绕过 path 前缀白名单
    assert not m("http://wiki.corp.local/wiki", "http://wiki.corp.local/wiki/../admin")
    assert not m("http://wiki.corp.local/wiki", "http://wiki.corp.local/wiki/%2e%2e/admin")
    assert not m("http://wiki.corp.local/wiki", "http://wiki.corp.local/wiki/./../other")
    assert not m("http://wiki.corp.local/wiki", "http://wiki.corp.local/wiki/%2e%2e%2fadmin")
    # 站点按主机配置（path 为空）时命中整个主机（含其它 path）
    assert m("http://10.1.2.3", "http://10.1.2.3/wiki/page")
    # 多个命中取最具体（base_url 最长）
    s1 = IntranetSite(id=1, name="Root", base_url="http://wiki.corp.local", kind="web", auth_type="none", enabled=True)
    s2 = IntranetSite(id=2, name="Section", base_url="http://wiki.corp.local/wiki", kind="mediawiki",
                      auth_type="none", enabled=True)
    assert web_search.find_matching_site([s1, s2], "http://wiki.corp.local/wiki/A").name == "Section"
    assert web_search.find_matching_site([s1, s2], "http://wiki.corp.local/other").name == "Root"


def test_auth_headers_by_auth_type_and_summary(settings):
    secret = settings.fernet_secret

    def make(auth_type, headers):
        return IntranetSite(
            id=1, name="Wiki", base_url="http://wiki.corp.local", kind="mediawiki", auth_type=auth_type,
            headers_enc=web_search.encrypt_site_headers(headers, secret), enabled=True,
        )

    header_site = make("header", [{"name": "Authorization", "value": "Bearer abc"},
                                  {"name": "X-Api-Key", "value": "k-123"}])
    assert web_search.site_auth_headers(header_site, secret) == {"Authorization": "Bearer abc", "X-Api-Key": "k-123"}
    assert web_search.auth_summary_of(header_site, secret) == "Header: Authorization, X-Api-Key"
    dto = web_search.site_dto(header_site, secret)
    assert dto["header_names"] == ["Authorization", "X-Api-Key"]
    assert "abc" not in json.dumps(dto, ensure_ascii=False) and "k-123" not in json.dumps(dto, ensure_ascii=False)

    none_site = make("none", [{"name": "Authorization", "value": "Bearer should-not-be-sent"}])
    assert web_search.site_auth_headers(none_site, secret) == {}
    assert web_search.auth_summary_of(none_site, secret) == "无鉴权"

    cookie_site = make("cookie", [{"name": "Cookie", "value": "sid=s1; lang=zh"}])
    assert web_search.site_auth_headers(cookie_site, secret) == {"Cookie": "sid=s1; lang=zh"}
    assert web_search.auth_summary_of(cookie_site, secret) == "Cookie"
    cookie_pairs = make("cookie", [{"name": "sid", "value": "1"}, {"name": "lang", "value": "zh"}])
    assert web_search.site_auth_headers(cookie_pairs, secret) == {"Cookie": "sid=1; lang=zh"}
    assert web_search.auth_summary_of(make("cookie", []), secret) == "Cookie（未配置）"

    basic_pair = make("basic", [{"name": "user", "value": "alice"}, {"name": "password", "value": "s3cret-pw"}])
    assert web_search.site_auth_headers(basic_pair, secret) == {"Authorization": _basic("alice", "s3cret-pw")}
    assert web_search.auth_summary_of(basic_pair, secret) == "Basic（Authorization）"
    basic_direct = make("basic", [{"name": "Authorization", "value": _basic("bob", "pw")}])
    assert web_search.site_auth_headers(basic_direct, secret) == {"Authorization": _basic("bob", "pw")}
    assert web_search.site_auth_headers(make("basic", []), secret) == {}

    # 凭据只存密文：headers_enc 里不含明文
    assert "Bearer abc" not in header_site.headers_enc and "Authorization" not in header_site.headers_enc
    assert web_search.decrypt_site_headers(header_site.headers_enc, secret) == [
        {"name": "Authorization", "value": "Bearer abc"}, {"name": "X-Api-Key", "value": "k-123"},
    ]
    assert web_search.decrypt_site_headers("not-a-valid-token", secret) == []


def test_intranet_tools_for_only_intranet_sites(settings):
    site = IntranetSite(id=1, name="Wiki", base_url="http://wiki.corp.local", kind="mediawiki",
                        auth_type="none", enabled=True)
    tools = web_search.web_tools_for(settings, sites=[site])
    assert _tool_names(tools) == ["intranet_search", "web_fetch"]
    fn = tools[0]["function"]
    assert "内网数据" in fn["description"] and "外部数据" in fn["description"]
    params = fn["parameters"]
    assert params["required"] == ["query"]
    assert params["properties"]["query"]["maxLength"] == 300
    assert params["properties"]["max_results"]["maximum"] == 10
    assert params["properties"]["max_results"]["default"] == 5
    assert params["properties"]["site"]["type"] == "string"
    assert params["additionalProperties"] is False
    fetch_fn = tools[1]["function"]
    assert "外部数据" in fetch_fn["description"] and "白名单" in fetch_fn["description"]
    assert fetch_fn["parameters"]["required"] == ["url"]
    assert web_search.is_web_tool("intranet_search") and web_search.tool_label("intranet_search") == "内网搜索"
    assert web_search.WEB_TOOL_LABELS["intranet_search"] == "内网搜索"

    # 公网 provider + 内网站点：三个工具都在（顺序 web_search / intranet_search / web_fetch）
    both = web_search.web_tools_for(_searxng(settings), sites=[site])
    assert _tool_names(both) == ["web_search", "intranet_search", "web_fetch"]
    # 都没有 → 空（不注入）
    assert web_search.web_tools_for(settings, sites=[]) == []
    # 只有 provider 时保持旧行为
    assert _tool_names(web_search.web_tools_for(_searxng(settings))) == ["web_search", "web_fetch"]


def test_web_tools_config_with_intranet_only_and_both(settings):
    site = IntranetSite(
        id=3, name="Wiki", base_url="http://wiki.corp.local", kind="mediawiki", auth_type="header",
        headers_enc=web_search.encrypt_site_headers([{"name": "Authorization", "value": "Bearer cfg-secret-1"}],
                                                    settings.fernet_secret),
        enabled=True,
    )
    cfg = web_search.get_web_tools_config(settings, [site], settings.fernet_secret)
    assert cfg["enabled"] is True and cfg["provider"] == ""
    assert cfg["tools"] == ["intranet_search", "web_fetch"]
    assert "内网搜索" in cfg["message"] and "1 个启用站点" in cfg["message"]
    assert len(cfg["intranet_sites"]) == 1
    item = cfg["intranet_sites"][0]
    assert item["name"] == "Wiki" and item["kind"] == "mediawiki" and item["base_url"] == "http://wiki.corp.local"
    assert item["auth_summary"] == "Header: Authorization"
    assert "cfg-secret-1" not in json.dumps(cfg, ensure_ascii=False)

    both = web_search.get_web_tools_config(_searxng(settings), [site], settings.fernet_secret)
    assert both["enabled"] is True and both["provider"] == "searxng"
    assert both["tools"] == ["web_search", "intranet_search", "web_fetch"]
    assert "SearXNG" in both["message"] and "内网搜索" in both["message"]

    plain = web_search.get_web_tools_config(settings)
    assert plain["enabled"] is False and plain["tools"] == [] and plain["intranet_sites"] == []
    assert "未配置" in plain["message"]


# ================================================================ 2) 内网站点 CRUD
def test_intranet_sites_crud_encrypted_redacted_contract(client, h_admin1, app):
    secret = app.state.settings.fernet_secret
    r = client.post(
        "/api/v1/me/intranet-sites", headers=h_admin1,
        json={
            "name": "Corp Wiki", "base_url": "https://wiki.corp.local/wiki/", "kind": "mediawiki",
            "auth_type": "header",
            "headers": [
                {"name": "Authorization", "value": "Bearer top-secret-token"},
                {"name": "X-Api-Key", "value": "key-123"},
            ],
        },
    )
    assert r.status_code == 200, r.text
    created = r.json()
    assert "top-secret-token" not in r.text and "key-123" not in r.text
    assert created["name"] == "Corp Wiki"
    assert created["base_url"] == "https://wiki.corp.local/wiki"  # 去掉末尾斜杠归一化
    assert created["kind"] == "mediawiki" and created["auth_type"] == "header" and created["enabled"] is True
    assert created["header_names"] == ["Authorization", "X-Api-Key"]
    assert created["auth_summary"] == "Header: Authorization, X-Api-Key"
    assert "headers" not in created and "headers_enc" not in created
    sid = created["id"]

    # DB 只存密文
    with app.state.session_factory() as db:
        row = db.get(IntranetSite, sid)
        assert row is not None and row.headers_enc
        assert "top-secret-token" not in row.headers_enc and "Authorization" not in row.headers_enc
        assert web_search.decrypt_site_headers(row.headers_enc, secret) == [
            {"name": "Authorization", "value": "Bearer top-secret-token"},
            {"name": "X-Api-Key", "value": "key-123"},
        ]

    # 列表脱敏
    r = client.get("/api/v1/me/intranet-sites", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert "top-secret-token" not in r.text and "key-123" not in r.text
    sites = r.json()["sites"]
    assert len(sites) == 1 and sites[0]["header_names"] == ["Authorization", "X-Api-Key"]
    assert "headers" not in sites[0]

    # 更新时省略 headers → 保留原值
    r = client.put(f"/api/v1/me/intranet-sites/{sid}", headers=h_admin1, json={"name": "Corp Wiki 2"})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Corp Wiki 2" and r.json()["header_names"] == ["Authorization", "X-Api-Key"]
    with app.state.session_factory() as db:
        row = db.get(IntranetSite, sid)
        assert {h["name"]: h["value"] for h in web_search.decrypt_site_headers(row.headers_enc, secret)} == {
            "Authorization": "Bearer top-secret-token", "X-Api-Key": "key-123",
        }

    # 编辑契约：同名空值保留旧值，新项追加；大小写不敏感匹配同名
    r = client.put(
        f"/api/v1/me/intranet-sites/{sid}", headers=h_admin1,
        json={"headers": [
            {"name": "authorization", "value": ""},
            {"name": "X-Api-Key", "value": ""},
            {"name": "X-New", "value": "v2"},
        ]},
    )
    assert r.status_code == 200, r.text
    assert r.json()["header_names"] == ["authorization", "X-Api-Key", "X-New"]
    assert "v2" not in r.text and "top-secret-token" not in r.text
    with app.state.session_factory() as db:
        row = db.get(IntranetSite, sid)
        decrypted = {h["name"].lower(): h["value"] for h in web_search.decrypt_site_headers(row.headers_enc, secret)}
        assert decrypted == {"authorization": "Bearer top-secret-token", "x-api-key": "key-123", "x-new": "v2"}

    # 新数组 → 替换
    r = client.put(f"/api/v1/me/intranet-sites/{sid}", headers=h_admin1,
                   json={"headers": [{"name": "X-Only", "value": "only-val"}]})
    assert r.status_code == 200 and r.json()["header_names"] == ["X-Only"]
    assert "only-val" not in r.text

    # [] → 清空
    r = client.put(f"/api/v1/me/intranet-sites/{sid}", headers=h_admin1, json={"headers": []})
    assert r.status_code == 200 and r.json()["header_names"] == []
    with app.state.session_factory() as db:
        assert db.get(IntranetSite, sid).headers_enc is None

    # 切换 kind / auth_type / enabled
    r = client.put(f"/api/v1/me/intranet-sites/{sid}", headers=h_admin1,
                   json={"kind": "web", "auth_type": "basic", "enabled": False,
                         "headers": [{"name": "user", "value": "alice"}, {"name": "password", "value": "pw-999"}]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == "web" and body["auth_type"] == "basic" and body["enabled"] is False
    assert body["header_names"] == ["user", "password"] and body["auth_summary"] == "Basic（Authorization）"
    assert "pw-999" not in r.text and "alice" not in r.text

    # 删除
    r = client.delete(f"/api/v1/me/intranet-sites/{sid}", headers=h_admin1)
    assert r.status_code == 200 and r.json()["ok"] is True
    assert client.get("/api/v1/me/intranet-sites", headers=h_admin1).json()["sites"] == []

    # 审计只记录名称 / 地址 / 凭据名称，不记录凭据值
    with app.state.session_factory() as db:
        logs = db.scalars(select(AuditLog).where(AuditLog.action.like("intranet_site.%"))).all()
        assert len(logs) >= 4
        dumped = json.dumps([row.detail for row in logs], ensure_ascii=False, default=str)
        assert "top-secret-token" not in dumped and "key-123" not in dumped and "pw-999" not in dumped


@pytest.mark.parametrize("payload,needle", [
    ({"name": "", "base_url": "http://wiki.corp.local"}, "名称"),
    ({"name": "a" * 121, "base_url": "http://wiki.corp.local"}, "名称"),
    ({"name": "x", "base_url": ""}, "地址"),
    ({"name": "x", "base_url": "ftp://wiki.corp.local"}, "http"),
    ({"name": "x", "base_url": "not-a-url"}, "http"),
    ({"name": "x", "base_url": "http://user:pass@wiki.corp.local"}, "用户名"),
    ({"name": "x", "base_url": "http://wiki.corp.local/wiki?x=1"}, "查询串"),
    ({"name": "x", "base_url": "http://wiki.corp.local", "kind": "doku"}, "kind"),
    ({"name": "x", "base_url": "http://wiki.corp.local", "auth_type": "oauth"}, "auth_type"),
    ({"name": "x", "base_url": "http://wiki.corp.local", "headers": [{"name": "Bad Header", "value": "1"}]}, "不合法"),
    ({"name": "x", "base_url": "http://wiki.corp.local", "headers": [{"name": "", "value": "1"}]}, "名称"),
    ({"name": "x", "base_url": "http://wiki.corp.local", "headers": [{"name": "X-A", "value": "a\nb"}]}, "换行"),
    ({"name": "x", "base_url": "http://wiki.corp.local", "headers": [{"name": "X-A", "value": "1"},
                                                                    {"name": "x-a", "value": "2"}]}, "重复"),
    ({"name": "x", "base_url": "http://wiki.corp.local",
      "headers": [{"name": f"X-H{i}", "value": "v"} for i in range(31)]}, "最多"),
])
def test_intranet_sites_create_validation(client, h_admin1, payload, needle):
    r = client.post("/api/v1/me/intranet-sites", headers=h_admin1, json=payload)
    assert r.status_code == 422, r.text
    assert needle in r.json()["detail"]


def test_intranet_sites_update_ownership_and_validation(client, h_admin1, h_member1):
    r = client.post("/api/v1/me/intranet-sites", headers=h_admin1, json={
        "name": "Wiki", "base_url": "http://wiki.corp.local", "kind": "mediawiki", "auth_type": "none",
    })
    assert r.status_code == 200, r.text
    server = r.json()
    sid = server["id"]

    for bad in (
        {"base_url": "ftp://bad"},
        {"base_url": ""},
        {"name": ""},
        {"kind": "bad"},
        {"auth_type": "bad"},
        {"headers": [{"name": "Bad Name", "value": "1"}]},
    ):
        r = client.put(f"/api/v1/me/intranet-sites/{sid}", headers=h_admin1, json=bad)
        assert r.status_code == 422, (bad, r.text)
    listed = client.get("/api/v1/me/intranet-sites", headers=h_admin1).json()["sites"][0]
    assert listed["name"] == "Wiki" and listed["base_url"] == "http://wiki.corp.local"
    assert listed["kind"] == "mediawiki" and listed["auth_type"] == "none"

    # 其它用户看不到 / 改不了 / 测不了
    assert client.get("/api/v1/me/intranet-sites", headers=h_member1).json()["sites"] == []
    assert client.put(f"/api/v1/me/intranet-sites/{sid}", headers=h_member1, json={"name": "x"}).status_code == 404
    assert client.delete(f"/api/v1/me/intranet-sites/{sid}", headers=h_member1).status_code == 404
    assert client.post(f"/api/v1/me/intranet-sites/{sid}/test", headers=h_member1).status_code == 404
    assert client.post("/api/v1/me/intranet-sites/probe", headers=h_member1,
                       json={"site_id": sid, "base_url": "http://wiki.corp.local"}).status_code == 404
    assert client.delete("/api/v1/me/intranet-sites/99999", headers=h_admin1).status_code == 404


def test_intranet_sites_test_and_probe_endpoints(client, h_admin1, app):
    secret_value = "Bearer probe-secret-xyz"
    r = client.post("/api/v1/me/intranet-sites", headers=h_admin1, json={
        "name": "Corp Wiki", "base_url": "http://wiki.corp.local", "kind": "mediawiki", "auth_type": "header",
        "headers": [{"name": "Authorization", "value": secret_value}],
    })
    assert r.status_code == 200, r.text
    sid = r.json()["id"]

    seen: list[httpx.Request] = []

    def wiki_handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.headers.get("authorization") != secret_value:
            return httpx.Response(401, json={"error": "unauthorized"})
        if request.url.path == "/api.php":
            return httpx.Response(200, json={"query": {"general": {"sitename": "Corp Wiki"}}})
        return httpx.Response(404, text="not found", headers={"content-type": "text/html"})

    with _web_transport(wiki_handler):
        r = client.post(f"/api/v1/me/intranet-sites/{sid}/test", headers=h_admin1)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["ok"] is True and "MediaWiki" in data["message"] and "Corp Wiki" in data["message"]
        assert secret_value not in r.text
        assert seen and seen[-1].url.path == "/api.php"
        assert seen[-1].url.params.get("action") == "query" and seen[-1].url.params.get("meta") == "siteinfo"

        # probe：不带鉴权头 → 401 → ok=False，且不回显凭据
        r = client.post("/api/v1/me/intranet-sites/probe", headers=h_admin1, json={
            "name": "Corp Wiki", "base_url": "http://wiki.corp.local", "kind": "mediawiki", "auth_type": "none",
        })
        assert r.status_code == 200
        assert r.json()["ok"] is False and "401" in r.json()["message"] and "鉴权" in r.json()["message"]
        assert secret_value not in r.text

        # probe：带上正确 header → ok=True
        r = client.post("/api/v1/me/intranet-sites/probe", headers=h_admin1, json={
            "name": "Corp Wiki", "base_url": "http://wiki.corp.local", "kind": "mediawiki", "auth_type": "header",
            "headers": [{"name": "Authorization", "value": secret_value}],
        })
        assert r.status_code == 200 and r.json()["ok"] is True
        assert secret_value not in r.text

        # probe：site_id + headers 同名空值 → 沿用已保存凭据
        r = client.post("/api/v1/me/intranet-sites/probe", headers=h_admin1, json={
            "site_id": sid, "headers": [{"name": "Authorization", "value": ""}],
        })
        assert r.status_code == 200 and r.json()["ok"] is True
        assert seen[-1].headers.get("authorization") == secret_value
        assert secret_value not in r.text

        # probe：site_id 且 headers 省略 / [] → 沿用已保存凭据（前端编辑"测试连接"会带上 [] 表示清空，但不应丢已保存凭据）
        for extra in ({}, {"headers": []}):
            r = client.post("/api/v1/me/intranet-sites/probe", headers=h_admin1, json={"site_id": sid, **extra})
            assert r.status_code == 200 and r.json()["ok"] is True, (extra, r.text)
            assert seen[-1].headers.get("authorization") == secret_value
            assert secret_value not in r.text

    # probe 校验失败：200 + ok=False + 配置不合法
    r = client.post("/api/v1/me/intranet-sites/probe", headers=h_admin1, json={"name": "x", "base_url": "ftp://bad"})
    assert r.status_code == 200
    assert r.json()["ok"] is False and "配置不合法" in r.json()["message"]

    # mediawiki base 以 /wiki 结尾：/wiki/api.php 404 → 回落 /api.php
    def wiki_wiki_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api.php":
            return httpx.Response(200, json={"query": {"general": {"sitename": "Slash Wiki"}}})
        return httpx.Response(404, text="nf", headers={"content-type": "text/html"})

    with _web_transport(wiki_wiki_handler):
        r = client.post("/api/v1/me/intranet-sites/probe", headers=h_admin1, json={
            "name": "Slash Wiki", "base_url": "http://wiki.corp.local/wiki", "kind": "mediawiki", "auth_type": "none",
        })
        assert r.status_code == 200 and r.json()["ok"] is True and "Slash Wiki" in r.json()["message"]

    # web 站点：SearXNG JSON 形态
    def searx_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": [{"title": "t", "url": "http://x/y", "content": "c"}]})

    with _web_transport(searx_handler):
        r = client.post("/api/v1/me/intranet-sites/probe", headers=h_admin1, json={
            "name": "SearX", "base_url": "http://searx.corp.local", "kind": "web", "auth_type": "none",
        })
        assert r.status_code == 200 and r.json()["ok"] is True and "SearXNG" in r.json()["message"]

    # web 站点：JSON 404 → HTML 搜索页
    def html_handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("format"):
            return httpx.Response(404, text="nf", headers={"content-type": "text/plain"})
        return httpx.Response(200, text="<html><body>ok</body></html>", headers={"content-type": "text/html"})

    with _web_transport(html_handler):
        r = client.post("/api/v1/me/intranet-sites/probe", headers=h_admin1, json={
            "name": "Docs", "base_url": "http://docs.corp.local", "kind": "web", "auth_type": "none",
        })
        assert r.status_code == 200 and r.json()["ok"] is True and "HTML" in r.json()["message"]

    # 网络异常：ok=False，凭据不出现在消息里
    def boom(request: httpx.Request) -> httpx.Response:
        raise ValueError(f"bad request header {secret_value}")

    with _web_transport(boom):
        r = client.post(f"/api/v1/me/intranet-sites/{sid}/test", headers=h_admin1)
        assert r.status_code == 200
        data = r.json()
        assert data["ok"] is False and "连接失败" in data["message"]
        assert secret_value not in r.text and "***" in data["message"]


# ================================================================ 3) intranet_search
def test_intranet_search_mediawiki_with_auth_and_wiki_base_fallback(client, h_admin1, app):
    _site_row(
        app, name="Corp Wiki", base_url="http://wiki.corp.local/wiki", kind="mediawiki", auth_type="header",
        headers=[{"name": "Authorization", "value": "Bearer wiki-secret-token"},
                 {"name": "X-Trace", "value": "t-1"}],
    )
    requests_seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        # 鉴权头在 API 端点上必须带上
        assert request.headers.get("authorization") == "Bearer wiki-secret-token"
        assert request.headers.get("x-trace") == "t-1"
        if request.url.path == "/wiki/api.php":
            return httpx.Response(404, text="nf", headers={"content-type": "text/html"})
        assert request.url.path == "/api.php"
        assert request.url.params.get("action") == "query"
        assert request.url.params.get("list") == "search"
        assert request.url.params.get("srsearch") == "部署 指南"
        assert request.url.params.get("format") == "json"
        assert request.url.params.get("srlimit") == "3"
        return httpx.Response(200, json={"query": {"search": [
            {"title": "部署指南", "snippet": "<span class=\"searchmatch\">部署</span> 步骤"},
            {"title": "常见问题", "snippet": "FAQ 内容"},
            {"title": "第三篇", "snippet": "x"},
            {"title": "第四篇", "snippet": "y"},
        ]}})

    ok, summary, content = _dispatch(app, "intranet_search", {"query": "部署 指南", "max_results": 3}, handler)
    assert ok is True, content
    assert "得到 3 条结果" in summary
    assert "内网数据" in content and "外部数据" in content
    assert "wiki-secret-token" not in content and "wiki-secret-token" not in summary
    results = _parse_intranet_results(content)
    assert len(results) == 3
    assert results[0] == {
        "title": "部署指南",
        "url": "http://wiki.corp.local/wiki/%E9%83%A8%E7%BD%B2%E6%8C%87%E5%8D%97",
        "snippet": "部署 步骤",
        "site": "Corp Wiki",
    }
    assert results[1]["url"] == "http://wiki.corp.local/wiki/%E5%B8%B8%E8%A7%81%E9%97%AE%E9%A2%98"
    assert [str(r.url) for r in requests_seen] == [
        "http://wiki.corp.local/wiki/api.php?action=query&list=search&srsearch=%E9%83%A8%E7%BD%B2+%E6%8C%87%E5%8D%97&format=json&srlimit=3",
        "http://wiki.corp.local/api.php?action=query&list=search&srsearch=%E9%83%A8%E7%BD%B2+%E6%8C%87%E5%8D%97&format=json&srlimit=3",
    ]


def test_intranet_search_mediawiki_w_base_and_url_building(client, h_admin1, app):
    _site_row(app, name="W Wiki", base_url="http://wiki.corp.local/w", kind="mediawiki")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.url.path == "/w/api.php"
        assert "authorization" not in request.headers
        return httpx.Response(200, json={"query": {"search": [
            {"title": "Home Page", "snippet": "welcome"},
            {"title": "中文 标题", "snippet": "内容"},
        ]}})

    ok, _summary, content = _dispatch(app, "intranet_search", {"query": "home"}, handler)
    assert ok is True, content
    results = _parse_intranet_results(content)
    assert [r["url"] for r in results] == [
        "http://wiki.corp.local/wiki/Home_Page",
        "http://wiki.corp.local/wiki/%E4%B8%AD%E6%96%87_%E6%A0%87%E9%A2%98",
    ]
    assert len(seen) == 1 and seen[0].url.params.get("srlimit") == "5"
    # 常见 base 形态：``{base}/wiki`` → ``{base}/api.php``；``{base}/w`` 或 ``/wiki/index.php`` → 直接 ``/api.php``
    assert web_search._mediawiki_api_candidates("https://wiki.corp.local/wiki") == [
        "https://wiki.corp.local/wiki/api.php", "https://wiki.corp.local/api.php",
    ]
    assert web_search._mediawiki_api_candidates("https://wiki.corp.local/w") == ["https://wiki.corp.local/w/api.php"]
    assert web_search._mediawiki_api_candidates("https://wiki.corp.local/w/index.php") == [
        "https://wiki.corp.local/w/api.php",
    ]
    assert web_search._mediawiki_api_candidates("https://wiki.corp.local/wiki/index.php") == [
        "https://wiki.corp.local/wiki/api.php", "https://wiki.corp.local/api.php",
    ]
    assert web_search._mediawiki_page_url("https://wiki.corp.local/w/index.php", "Main Page") == (
        "https://wiki.corp.local/w/index.php?title=Main_Page"
    )


def test_intranet_search_web_site_searxng_and_html(client, h_admin1, app):
    _site_row(
        app, name="内网搜索", base_url="http://searx.corp.local", kind="web", auth_type="basic",
        headers=[{"name": "user", "value": "alice"}, {"name": "password", "value": "s3cret-pw"}],
    )
    docs_id = _site_row(
        app, name="Docs", base_url="http://docs.corp.local", kind="web", auth_type="cookie",
        headers=[{"name": "Cookie", "value": "sid=cookie-secret-1"}],
    )
    html_page = (
        "<html><body>"
        "<nav><a href='/home'>首页</a></nav>"
        "<form><a href='/search?q=x'>重新搜索</a></form>"
        "<a href='/search?q=%E5%86%85%E7%BD%91'>搜索自链接</a>"
        "<a href='/docs/runbook' title='Runbook 运维 手册'>Runbook 运维</a>"
        "<a href='http://docs.corp.local/docs/faq'>FAQ 常见问题</a>"
        "<a rel='next' href='/docs/more'>下一页</a>"
        "<a href='javascript:void(0)'>bad</a>"
        "</body></html>"
    )
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "searx.corp.local":
            assert request.headers.get("authorization") == _basic("alice", "s3cret-pw")
            assert request.url.path == "/search"
            assert request.url.params.get("q") == "内网 部署"
            if request.url.params.get("format") == "json":
                return httpx.Response(200, json={"results": [
                    {"title": "SearX 结果1", "url": "http://searx.corp.local/r/1", "content": "内部 摘要1"},
                    {"title": "SearX 结果2", "url": "http://searx.corp.local/r/2", "content": "内部 摘要2"},
                ]})
            return httpx.Response(404)
        if request.url.host == "docs.corp.local":
            assert request.headers.get("cookie") == "sid=cookie-secret-1"
            if request.url.path != "/search":
                return httpx.Response(404)
            if request.url.params.get("format") == "json":
                return httpx.Response(404, text="no json", headers={"content-type": "text/plain"})
            return httpx.Response(200, text=html_page, headers={"content-type": "text/html; charset=utf-8"})
        return httpx.Response(500)

    # 按名称选 SearXNG 站点
    ok, summary, content = _dispatch(app, "intranet_search",
                                     {"query": "内网 部署", "site": "内网搜索", "max_results": 5}, handler)
    assert ok is True, content
    assert "内网数据" in content and "s3cret-pw" not in content and "s3cret-pw" not in summary
    results = _parse_intranet_results(content)
    assert results == [
        {"title": "SearX 结果1", "url": "http://searx.corp.local/r/1", "snippet": "内部 摘要1", "site": "内网搜索"},
        {"title": "SearX 结果2", "url": "http://searx.corp.local/r/2", "snippet": "内部 摘要2", "site": "内网搜索"},
    ]

    # 按 id 选 HTML 搜索页站点（format=json 404 → 退回 HTML）
    ok, _summary, content = _dispatch(app, "intranet_search",
                                      {"query": "内网 部署", "site": str(docs_id), "max_results": 5}, handler)
    assert ok is True, content
    assert "cookie-secret-1" not in content
    results = _parse_intranet_results(content)
    assert results == [
        {"title": "Runbook 运维", "url": "http://docs.corp.local/docs/runbook", "snippet": "Runbook 运维 手册",
         "site": "Docs"},
        {"title": "FAQ 常见问题", "url": "http://docs.corp.local/docs/faq", "snippet": "", "site": "Docs"},
    ]
    docs_requests = [r for r in seen if r.url.host == "docs.corp.local"]
    assert len(docs_requests) == 2 and docs_requests[0].url.params.get("format") == "json"

    # 不填 site：搜索全部启用站点，按站点顺序合并并截断到 max_results
    seen.clear()
    ok, _summary, content = _dispatch(app, "intranet_search", {"query": "内网 部署", "max_results": 4}, handler)
    assert ok is True, content
    results = _parse_intranet_results(content)
    assert len(results) == 4
    assert [r["site"] for r in results] == ["内网搜索", "内网搜索", "Docs", "Docs"]
    assert "s3cret-pw" not in content and "cookie-secret-1" not in content

    # max_results=2：第一个站点先填满（SearX 返回 2 条），不再请求第二个站点
    seen.clear()
    ok, _summary, content = _dispatch(app, "intranet_search", {"query": "内网 部署", "max_results": 2}, handler)
    assert ok is True, content
    assert [r["site"] for r in _parse_intranet_results(content)] == ["内网搜索", "内网搜索"]
    assert all(r.url.host == "searx.corp.local" for r in seen)


def test_intranet_search_web_html_fallback_base_query(client, h_admin1, app):
    _site_row(app, name="Search Hub", base_url="http://search.corp.local", kind="web", auth_type="none")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/search":
            return httpx.Response(404, text="nf", headers={"content-type": "text/plain"})
        if request.url.params.get("format"):
            return httpx.Response(404, text="nf", headers={"content-type": "text/plain"})
        return httpx.Response(
            200,
            text="<html><body><a href='/doc/alpha'>Alpha 文档</a><a href='/doc/beta'>Beta 文档</a></body></html>",
            headers={"content-type": "text/html"},
        )

    ok, _summary, content = _dispatch(app, "intranet_search", {"query": "alpha", "max_results": 5}, handler)
    assert ok is True, content
    results = _parse_intranet_results(content)
    assert [r["url"] for r in results] == ["http://search.corp.local/doc/alpha", "http://search.corp.local/doc/beta"]
    assert results[0]["title"] == "Alpha 文档" and results[0]["site"] == "Search Hub"


def test_intranet_search_selection_errors_and_partial_failures(client, h_admin1, h_member1, app):
    good_id = _site_row(app, name="Good Wiki", base_url="http://good.corp.local", kind="mediawiki")
    bad_id = _site_row(app, name="Bad Wiki", base_url="http://bad.corp.local", kind="mediawiki")
    auth_id = _site_row(
        app, name="Auth Wiki", base_url="http://auth.corp.local", kind="mediawiki", auth_type="header",
        headers=[{"name": "Authorization", "value": "Bearer never-leak-this"}],
    )
    _site_row(app, name="Off Wiki", base_url="http://off.corp.local", kind="mediawiki", enabled=False)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "good.corp.local":
            return httpx.Response(200, json={"query": {"search": [{"title": "Good Page", "snippet": "ok"}]}})
        if request.url.host == "bad.corp.local":
            return httpx.Response(500, text="boom")
        if request.url.host == "auth.corp.local":
            return httpx.Response(401, json={"error": "denied"})
        if request.url.host == "off.corp.local":
            raise AssertionError("disabled site must not be queried")
        return httpx.Response(404)

    # 部分失败：ok=True，返回成功站点结果 + 失败说明，不含凭据
    ok, summary, content = _dispatch(app, "intranet_search", {"query": "hello", "max_results": 5}, handler)
    assert ok is True, content
    results = _parse_intranet_results(content)
    assert [r["title"] for r in results] == ["Good Page"]
    assert "部分站点检索失败" in content and "Bad Wiki" in content and "Auth Wiki" in content
    assert "鉴权失败（HTTP 401）" in content
    assert "never-leak-this" not in content and "never-leak-this" not in summary

    # 全部失败：ok=False，仍不泄露凭据
    ok, summary, content = _dispatch(app, "intranet_search", {"query": "hello", "site": "Auth Wiki"}, handler)
    assert ok is False and "内网搜索失败" in summary
    assert "鉴权失败（HTTP 401）" in content and "never-leak-this" not in content

    ok, summary, content = _dispatch(app, "intranet_search", {"query": "hello", "site": "Bad Wiki"}, handler)
    assert ok is False and "HTTP 500" in content

    # 不存在的站点：列出可用站点（不含禁用的 Off Wiki）
    ok, summary, content = _dispatch(app, "intranet_search", {"query": "hello", "site": "No Such"}, handler)
    assert ok is False and "未找到站点" in content
    assert "Good Wiki" in content and "Off Wiki" not in content

    # 按 id 精确选择
    ok, _summary, content = _dispatch(app, "intranet_search", {"query": "hello", "site": str(good_id)}, handler)
    assert ok is True and len(_parse_intranet_results(content)) == 1

    # 参数校验
    ok, summary, content = _dispatch(app, "intranet_search", {"query": ""}, handler)
    assert ok is False and "query 必填" in content
    ok, summary, content = _dispatch(app, "intranet_search", {"query": "x" * 301}, handler)
    assert ok is False and "过长" in summary

    # 其它用户没有站点：未配置
    ok, summary, content = _dispatch(app, "intranet_search", {"query": "hello"}, handler, email="member1@test.local")
    assert ok is False and "未配置可用的内网站点" in content

    # 禁用全部站点后同样不可用
    with app.state.session_factory() as db:
        for row in db.scalars(select(IntranetSite)).all():
            row.enabled = False
        db.commit()
    ok, summary, content = _dispatch(app, "intranet_search", {"query": "hello"}, handler)
    assert ok is False and "未配置可用的内网站点" in content

    # dispatch 无 db / user_id 时视为未配置（不会误用别处站点）
    ok, _summary, content = web_search.dispatch(
        "intranet_search", {"query": "x"}, app.state.settings, transport=httpx.MockTransport(handler),
    )
    assert ok is False and "未配置可用的内网站点" in content
    assert good_id and bad_id and auth_id


# ================================================================ 4) web_fetch 白名单
def test_web_fetch_whitelisted_intranet_site_with_auth(client, h_admin1, app):
    assert app.state.settings.web_fetch_allow_private is False
    _site_row(
        app, name="Corp Wiki", base_url="http://wiki.corp.local/wiki", kind="mediawiki", auth_type="header",
        headers=[{"name": "Authorization", "value": "Bearer fetch-secret-1"},
                 {"name": "X-Api-Key", "value": "key-fetch-2"}],
    )
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.headers.get("authorization") == "Bearer fetch-secret-1"
        assert request.headers.get("x-api-key") == "key-fetch-2"
        return httpx.Response(
            200,
            text="<html><body><h1>运维手册</h1><script>alert(1)</script><p>步骤一</p></body></html>",
            headers={"content-type": "text/html"},
        )

    ok, summary, content = _dispatch(app, "web_fetch", {"url": "http://wiki.corp.local/wiki/Runbook"}, handler)
    assert ok is True, content
    assert "已抓取" in summary and "Corp Wiki" in summary
    assert "内网数据" in content and "外部数据" in content
    assert "运维手册" in content and "步骤一" in content and "alert(1)" not in content
    assert "fetch-secret-1" not in content and "fetch-secret-1" not in summary
    assert "key-fetch-2" not in content
    assert str(seen[0].url) == "http://wiki.corp.local/wiki/Runbook"

    # 主机名大小写 / 默认端口归一化后仍命中
    ok, _summary, content = _dispatch(app, "web_fetch", {"url": "http://WIKI.corp.local:80/wiki/Another"}, handler)
    assert ok is True and "运维手册" in content
    assert len(seen) == 2

    # 401 时给出鉴权配置提示且不回显凭据
    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="login required")

    ok, _summary, content = _dispatch(app, "web_fetch", {"url": "http://wiki.corp.local/wiki/Private"}, unauthorized)
    assert ok is False and "401" in content and "鉴权配置" in content and "Header: Authorization" in content
    assert "fetch-secret-1" not in content


def test_web_fetch_redirects_revalidated_and_auth_not_forwarded(client, h_admin1, app):
    _site_row(
        app, name="Corp Wiki", base_url="http://wiki.corp.local/wiki", kind="mediawiki", auth_type="header",
        headers=[{"name": "Authorization", "value": "Bearer redirect-secret"}],
    )
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("authorization")))
        if request.url.host == "wiki.corp.local":
            path = request.url.path
            if path.endswith("/to-loopback"):
                return httpx.Response(302, headers={"location": "http://127.0.0.1:8080/admin"})
            if path.endswith("/to-outside"):
                return httpx.Response(302, headers={"location": "http://10.1.2.3/other/page"})
            if path.endswith("/to-wiki"):
                return httpx.Response(302, headers={"location": "/wiki/Final"})
            if path.endswith("/to-public"):
                return httpx.Response(302, headers={"location": "http://public.example.invalid/page"})
            if path.endswith("/to-tls"):
                return httpx.Response(301, headers={"location": "https://wiki.corp.local/wiki/secure"})
            if path.endswith("/Final") or path.endswith("/secure"):
                return httpx.Response(200, text="wiki final text", headers={"content-type": "text/plain"})
        if request.url.host == "public.example.invalid":
            return httpx.Response(200, text="public final text", headers={"content-type": "text/plain"})
        return httpx.Response(500)

    # 重定向到非白名单内网地址：拒绝，且第二跳不会发出请求
    seen.clear()
    ok, _summary, content = _dispatch(app, "web_fetch", {"url": "http://wiki.corp.local/wiki/to-loopback"}, handler)
    assert ok is False and "127.0.0.1" in content
    assert [u for u, _h in seen] == ["http://wiki.corp.local/wiki/to-loopback"]

    # 重定向到未在白名单内的内网地址（即使同主机其它 path 也不是白名单）：拒绝，且第二跳不会发出请求
    seen.clear()
    ok, _summary, content = _dispatch(app, "web_fetch", {"url": "http://wiki.corp.local/wiki/to-outside"}, handler)
    assert ok is False and "10.1.2.3" in content and "拒绝" in content
    assert [u for u, _h in seen] == ["http://wiki.corp.local/wiki/to-outside"]

    # 重定向到同站点内另一路径：带鉴权继续抓
    seen.clear()
    ok, _summary, content = _dispatch(app, "web_fetch", {"url": "http://wiki.corp.local/wiki/to-wiki"}, handler)
    assert ok is True and "wiki final text" in content and "内网数据" in content
    assert seen == [
        ("http://wiki.corp.local/wiki/to-wiki", "Bearer redirect-secret"),
        ("http://wiki.corp.local/wiki/Final", "Bearer redirect-secret"),
    ]

    # 重定向到公网：不带内网鉴权头（防凭据外泄）
    seen.clear()
    ok, _summary, content = _dispatch(app, "web_fetch", {"url": "http://wiki.corp.local/wiki/to-public"}, handler)
    assert ok is True and "public final text" in content
    assert seen == [
        ("http://wiki.corp.local/wiki/to-public", "Bearer redirect-secret"),
        ("http://public.example.invalid/page", None),
    ]
    assert "redirect-secret" not in content

    # http → https 同主机（默认端口）仍命中白名单并带鉴权
    seen.clear()
    ok, _summary, content = _dispatch(app, "web_fetch", {"url": "http://wiki.corp.local/wiki/to-tls"}, handler)
    assert ok is True and "wiki final text" in content
    assert seen[-1] == ("https://wiki.corp.local/wiki/secure", "Bearer redirect-secret")


def test_web_fetch_unlisted_intranet_still_rejected(client, h_admin1, app):
    _site_row(
        app, name="Wiki", base_url="http://10.1.2.3/wiki", kind="mediawiki", auth_type="header",
        headers=[{"name": "Authorization", "value": "Bearer site-secret"}],
    )
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, text="ok", headers={"content-type": "text/plain"})

    # 未命中白名单的内网地址：默认拒绝，不发请求
    for url in ("http://127.0.0.1:8080/x", "http://10.1.2.3/admin", "http://10.9.9.9/wiki/x",
                "http://localhost/wiki/x", "http://169.254.169.254/latest/meta-data/",
                # 路径跳转（含编码的点段）不能逃出站点 path 前缀，白名单判定与真实请求路径一致 → 内网地址被拒绝
                "http://10.1.2.3/wiki/../admin", "http://10.1.2.3/wiki/%2e%2e/admin"):
        ok, _summary, content = _dispatch(app, "web_fetch", {"url": url}, handler)
        assert ok is False, (url, content)
        assert "拒绝" in content, (url, content)
    assert calls == []

    # 其它用户（未配置该站点）访问白名单地址同样被拒绝
    ok, _summary, content = _dispatch(app, "web_fetch", {"url": "http://10.1.2.3/wiki/page"}, handler,
                                      email="member1@test.local")
    assert ok is False and "拒绝" in content and calls == []

    # 站点停用后不再放行
    with app.state.session_factory() as db:
        for row in db.scalars(select(IntranetSite)).all():
            row.enabled = False
        db.commit()
    ok, _summary, content = _dispatch(app, "web_fetch", {"url": "http://10.1.2.3/wiki/page"}, handler)
    assert ok is False and "拒绝" in content and calls == []

    # 重新启用后命中：带鉴权抓取
    with app.state.session_factory() as db:
        for row in db.scalars(select(IntranetSite)).all():
            row.enabled = True
        db.commit()
    ok, _summary, content = _dispatch(app, "web_fetch", {"url": "http://10.1.2.3/wiki/page"}, handler)
    assert ok is True and "内网数据" in content
    assert len(calls) == 1 and calls[0].headers.get("authorization") == "Bearer site-secret"


# ================================================================ 5) 四类 Agent 与 /me/web-tools
def test_four_tools_lists_include_intranet_tools_without_provider(client, h_admin1, app):
    _site_row(app, name="Wiki A", base_url="http://wiki.corp.local", kind="mediawiki")
    _site_row(app, name="Disabled", base_url="http://off.corp.local", kind="web", enabled=False)
    cfg = app.state.settings
    assert cfg.search_provider == ""
    with app.state.session_factory() as db:
        uid = _user_id(app, "admin1@test.local")
        member_id = _user_id(app, "member1@test.local")
        for fn, base, marker in (
            (agent_svc._draft_tools_for, agent_svc.DRAFT_TOOLS, "update_profile"),
            (agent_svc._workspace_tools_for, agent_svc.WORKSPACE_TOOLS, "submit_training"),
            (coordinator._chat_tools_for, coordinator.CHAT_TOOLS, "read_project_config"),
            (research_director_chat._director_tools, research_director_chat.TOOLS, "read_strategy"),
        ):
            tools = fn(db, uid, cfg.fernet_secret, settings=cfg)
            names = _tool_names(tools)
            assert "intranet_search" in names and "web_fetch" in names, names
            assert "web_search" not in names
            assert marker in names
            # 动态清单只是在静态内置工具末尾追加
            assert _tool_names(tools[: len(base)]) == _tool_names(base)
            # 其它用户没有内网站点 → 不注入
            other = _tool_names(fn(db, member_id, cfg.fernet_secret, settings=cfg))
            assert "intranet_search" not in other and "web_fetch" not in other
        # 没有 db（拿不到用户站点）时不注入内网工具（公网 provider 也未配置）
        for fn in (agent_svc._draft_tools_for, agent_svc._workspace_tools_for,
                   coordinator._chat_tools_for, research_director_chat._director_tools):
            names = _tool_names(fn(None, uid, settings=cfg))
            assert "intranet_search" not in names and "web_fetch" not in names

    # 同时配置公网 provider：三个工具都注入
    cfg2 = _searxng(cfg)
    with app.state.session_factory() as db:
        tools = agent_svc._draft_tools_for(db, uid, cfg2.fernet_secret, settings=cfg2)
        names = _tool_names(tools)
        assert "web_search" in names and "intranet_search" in names and "web_fetch" in names


def test_draft_agent_dispatches_intranet_search(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=32000)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    r = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1)
    assert r.status_code == 200
    assert "intranet_search" not in [t["name"] for t in r.json()["available_tools"]]

    _site_row(
        app, name="Corp Wiki", base_url="http://wiki.corp.local", kind="mediawiki", auth_type="header",
        headers=[{"name": "Authorization", "value": "Bearer agent-wiki-secret"}],
    )
    # 草稿 available_tools 动态包含内网工具
    r = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1)
    names = [t["name"] for t in r.json()["available_tools"]]
    assert "intranet_search" in names and "web_fetch" in names and "web_search" not in names

    calls: list[dict] = []
    web_calls: list[httpx.Request] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            return _sse_response(*_sse_tool("intranet_search", {"query": "权限申请"}))
        return _sse_response(*_sse_text("已查到内网流程。"))

    def web_handler(request: httpx.Request) -> httpx.Response:
        web_calls.append(request)
        assert request.headers.get("authorization") == "Bearer agent-wiki-secret"
        assert request.url.path == "/api.php"
        return httpx.Response(200, json={"query": {"search": [
            {"title": "权限申请流程", "snippet": "提交工单后审批"},
        ]}})

    with _roles_on(app, llm_handler, web_handler):
        with app.state.session_factory() as db:
            user = db.scalar(select(User).where(User.email == "admin1@test.local"))
            draft = db.get(ConversationDraft, d["id"])
            events = list(draft_agent_turn(
                db, user, draft, text="查一下内网 wiki", settings=app.state.settings,
                transport=app.state.llm_transport,
            ))
            db.commit()
    assert events[-1]["type"] == "done"
    assert "intranet_search" in _tool_names(calls[0]["tools"])
    tool_call = next(e for e in events if e["type"] == "tool_call")
    tool_result = next(e for e in events if e["type"] == "tool_result")
    assert tool_call["name"] == "intranet_search" and tool_result["ok"] is True
    assert "得到 1 条结果" in tool_result["summary"]
    assert len(web_calls) == 1 and web_calls[0].url.host == "wiki.corp.local"
    content = _tool_result_contents(calls[1])[-1]
    assert "权限申请流程" in content and "内网数据" in content
    assert "agent-wiki-secret" not in content
    assert "agent-wiki-secret" not in json.dumps(events, ensure_ascii=False, default=str)


def test_coordinator_and_director_dispatch_intranet_search(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=32000)
    p = create_project(client, h_admin1, name="内网协调项目")
    g = create_goal(client, h_admin1, p["id"], name="内网协调目标", target=[99.9, None, None], concurrency=1)
    assert client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1).status_code == 200
    _site_row(app, name="Corp Wiki", base_url="http://wiki.corp.local", kind="mediawiki")

    calls: list[dict] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            return _sse_response(*_sse_tool("intranet_search", {"query": "评测规范"}))
        return _sse_response(*_sse_text("已查阅内网规范。"))

    def web_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"query": {"search": [{"title": "评测规范", "snippet": "统一评测口径"}]}})

    with _roles_on(app, llm_handler, web_handler):
        with app.state.session_factory() as db:
            user = db.scalar(select(User).where(User.email == "admin1@test.local"))
            events = list(coordinator.stream_chat(
                db, user, g["id"], "查下内网规范", settings=app.state.settings,
                transport=app.state.llm_transport, save_user_messages=True,
            ))
            db.commit()
    assert events[-1]["type"] == "done"
    first_names = _tool_names(calls[0]["tools"])
    assert "intranet_search" in first_names and "web_fetch" in first_names and "read_project_config" in first_names
    assert "web_search" not in first_names
    tool_result = next(e for e in events if e["type"] == "tool_result")
    assert tool_result["name"] == "intranet_search" and tool_result["ok"] is True
    assert "http://wiki.corp.local/wiki/" in tool_result["output"]
    app.state.settings.llm_agents_enabled = True
    r = client.get(f"/api/v1/goals/{g['id']}/coordinator/messages", headers=h_admin1)
    assert r.status_code == 200, r.text
    names = [t["name"] for t in r.json().get("available_tools") or []]
    assert "intranet_search" in names and "web_fetch" in names

    # 模型训练专家
    calls.clear()

    def director_llm(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            return _sse_response(*_sse_tool("intranet_search", {"query": "模型选择", "site": "Corp Wiki"}))
        return _sse_response(*_sse_text("已根据内网文档给出建议。"))

    with _roles_on(app, director_llm, web_handler):
        with app.state.session_factory() as db:
            user = db.scalar(select(User).where(User.email == "admin1@test.local"))
            events = list(research_director_chat.stream_chat(
                db, user, p["id"], "查一下模型选择", settings=app.state.settings,
                transport=app.state.llm_transport, save_user_messages=True,
            ))
            db.commit()
    assert events[-1]["type"] == "done"
    first_names = _tool_names(calls[0]["tools"])
    assert "intranet_search" in first_names and "web_fetch" in first_names and "read_strategy" in first_names
    assert "web_search" not in first_names
    tool_result = next(e for e in events if e["type"] == "tool_result")
    assert tool_result["name"] == "intranet_search" and tool_result["ok"] is True
    assert "评测规范" in tool_result["output"] and "内网数据" in tool_result["output"]
    app.state.settings.llm_agents_enabled = True
    r = client.get(f"/api/v1/projects/{p['id']}/director/messages", headers=h_admin1)
    assert r.status_code == 200, r.text
    names = [t["name"] for t in r.json().get("available_tools") or []]
    assert "intranet_search" in names and "web_fetch" in names


def test_workspace_agent_dispatches_intranet_web_fetch(client, h_admin1, app, tmp_path):
    configure_agent(client, h_admin1, context_tokens=32000)
    p = create_project(client, h_admin1, name="内网工作区项目")
    g = create_goal(client, h_admin1, p["id"], name="内网工作区目标", target=[99.9, None, None], concurrency=1)
    ws = tmp_path / f"ws-{g['id']}"
    ws.mkdir(parents=True, exist_ok=True)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书：测试内网实验", state="running", workspace=str(ws),
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id
    _site_row(
        app, name="Corp Wiki", base_url="http://wiki.corp.local", kind="mediawiki", auth_type="header",
        headers=[{"name": "X-Api-Key", "value": "workspace-key-1"}],
    )
    calls: list[dict] = []
    web_calls: list[httpx.Request] = []

    def llm_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            return _sse_response(*_sse_tool("web_fetch", {"url": "http://wiki.corp.local/wiki/Runbook"}))
        return _sse_response(*_sse_text("已完成内网查阅。"))

    def web_handler(request: httpx.Request) -> httpx.Response:
        web_calls.append(request)
        assert request.headers.get("x-api-key") == "workspace-key-1"
        return httpx.Response(
            200,
            text="<html><body><h1>Runbook</h1><p>Workspace wiki 内容</p></body></html>",
            headers={"content-type": "text/html"},
        )

    with _roles_on(app, llm_handler, web_handler):
        with app.state.session_factory() as db:
            goal = db.get(Goal, g["id"])
            exp = db.get(Experiment, exp_id)
            result, _run = experiment_workspace_agent(
                db, goal, exp, idea=None, settings=app.state.settings,
                transport=app.state.llm_transport,
            )
            db.commit()
    assert result and result["summary"] == "已完成内网查阅。"
    first_names = _tool_names(calls[0]["tools"])
    assert "intranet_search" in first_names and "web_fetch" in first_names and "submit_training" in first_names
    assert "web_search" not in first_names
    content = _tool_result_contents(calls[1])[-1]
    assert "Workspace wiki 内容" in content and "内网数据" in content and "workspace-key-1" not in content
    assert len(web_calls) == 1
    r = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert "intranet_search" in [t["name"] for t in data.get("tools") or []]
    results = [e for e in data["events"] if e["type"] == "tool_result" and e["name"] == "web_fetch"]
    assert results and results[0]["ok"] is True and "Workspace wiki 内容" in results[0]["output"]


def test_me_web_tools_includes_intranet_sites_and_tools(client, h_admin1, h_member1, app):
    r = client.post("/api/v1/me/intranet-sites", headers=h_admin1, json={
        "name": "Corp Wiki", "base_url": "http://wiki.corp.local", "kind": "mediawiki", "auth_type": "header",
        "headers": [{"name": "Authorization", "value": "Bearer webtools-secret-9"}],
    })
    assert r.status_code == 200, r.text
    sid = r.json()["id"]

    r = client.get("/api/v1/me/web-tools", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["enabled"] is True and data["provider"] == ""
    assert data["tools"] == ["intranet_search", "web_fetch"]
    assert "内网搜索" in data["message"]
    assert len(data["intranet_sites"]) == 1
    site = data["intranet_sites"][0]
    assert site["name"] == "Corp Wiki" and site["kind"] == "mediawiki" and site["base_url"] == "http://wiki.corp.local"
    assert site["auth_summary"] == "Header: Authorization" and site["header_names"] == ["Authorization"]
    assert "webtools-secret-9" not in r.text

    # 其它用户看不到别人的站点，也不会因此启用内网工具
    r = client.get("/api/v1/me/web-tools", headers=h_member1)
    assert r.status_code == 200
    other = r.json()
    assert other["enabled"] is False and other["tools"] == [] and other["intranet_sites"] == []
    assert "未配置" in other["message"]

    # 同时配置公网 provider
    app.state.settings.search_provider = "searxng"
    app.state.settings.search_base_url = "https://searx.example.invalid"
    try:
        r = client.get("/api/v1/me/web-tools", headers=h_admin1)
        data = r.json()
        assert data["enabled"] is True and data["provider"] == "searxng"
        assert data["tools"] == ["web_search", "intranet_search", "web_fetch"]
        assert "SearXNG" in data["message"] and "内网搜索" in data["message"]
        assert "webtools-secret-9" not in r.text
    finally:
        app.state.settings.search_provider = ""
        app.state.settings.search_base_url = ""

    # 停用站点后不再包含
    r = client.put(f"/api/v1/me/intranet-sites/{sid}", headers=h_admin1, json={"enabled": False})
    assert r.status_code == 200 and r.json()["enabled"] is False
    r = client.get("/api/v1/me/web-tools", headers=h_admin1)
    data = r.json()
    assert data["enabled"] is False and data["tools"] == [] and data["intranet_sites"] == []
