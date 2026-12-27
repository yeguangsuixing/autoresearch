"""运维「系统设置 → 搜索配置」测试：SystemSetting 覆盖环境变量、运维 API 脱敏 / 保留 / 清空 api_key、
DELETE 回退环境变量、test 端点、source 字段、运维权限、内网站点只读摘要、/me/web-tools 使用系统配置。

全部搜索请求使用 ``httpx.MockTransport`` 模拟，不访问真实网络。
"""

from __future__ import annotations

import json
from contextlib import contextmanager

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.models import AuditLog, SystemSetting, User
from app.services import agent as agent_svc
from app.services import coordinator, research_director_chat, web_search


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'search_config.db'}",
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
def _clean_state():
    web_search.clear_cache()
    web_search._transport_override = None
    web_search._resolve_hostnames = False
    yield
    web_search.clear_cache()
    web_search._transport_override = None
    web_search._resolve_hostnames = True


def _mock(handler) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


def _searx_payload(n: int = 4) -> dict:
    return {"results": [
        {"title": f"结果 {i}", "url": f"https://site{i}.example.invalid/page", "content": f"摘要 {i}"}
        for i in range(n)
    ]}


def _uid(app, email="admin1@test.local") -> int:
    with app.state.session_factory() as db:
        return db.scalar(select(User.id).where(User.email == email))


def _set(app, key, value) -> None:
    """直接写一条 SystemSetting（模拟运维保存后的库状态）；与接口一致，用部署 Settings 的 Fernet 密钥。"""
    secret = app.state.settings.fernet_secret
    with app.state.session_factory() as db:
        web_search.set_system_setting(db, key, value, user_id=_uid(app), secret=secret)
        db.commit()


def _tool_names(tools: list[dict]) -> list[str]:
    return [(t.get("function") or {}).get("name") for t in tools]


@pytest.fixture(autouse=True)
def _reset_app_env(app):
    """app.state.settings 是共享 fixture 的实例：每个用例后还原搜索相关环境变量，避免相互影响。"""
    s = app.state.settings
    snapshot = {
        "search_provider": s.search_provider, "search_api_key": s.search_api_key,
        "search_base_url": s.search_base_url, "search_timeout_seconds": s.search_timeout_seconds,
        "web_fetch_allow_private": s.web_fetch_allow_private,
    }
    yield
    for k, v in snapshot.items():
        setattr(s, k, v)
    web_search.clear_cache()


# ================================================================ 1) SystemSetting 覆盖环境变量
def test_system_setting_overrides_env_and_falls_back(client, h_admin1, app):
    s = app.state.settings
    s.search_provider = "searxng"
    s.search_base_url = "https://env-searx.example.invalid"
    with app.state.session_factory() as db:
        cfg = web_search.effective_config(db, s, s.fernet_secret)
        assert cfg["provider"] == "searxng" and cfg["base_url"] == "https://env-searx.example.invalid"
        assert cfg["source"]["provider"] == "env" and cfg["source"]["base_url"] == "env"
        assert cfg["source"]["api_key"] == "none" and cfg["source"]["timeout_seconds"] == "env"
        assert cfg["public_ready"] is True

    # 系统设置覆盖 provider / api_key（未设置的键仍回退环境变量）
    _set(app, web_search.KEY_SEARCH_PROVIDER, "tavily")
    _set(app, web_search.KEY_SEARCH_API_KEY, "tvly-system-key-123456")
    with app.state.session_factory() as db:
        cfg = web_search.effective_config(db, s, s.fernet_secret)
        assert cfg["provider"] == "tavily" and cfg["api_key"] == "tvly-system-key-123456"
        assert cfg["base_url"] == "https://env-searx.example.invalid"  # 未覆盖 → 回退 env
        assert cfg["source"]["provider"] == "system" and cfg["source"]["api_key"] == "system"
        assert cfg["source"]["base_url"] == "env"
        assert cfg["public_ready"] is True
        assert web_search.provider_of(s, db, s.fernet_secret) == "tavily"
        # 工具清单使用系统配置：web_search 注入
        assert _tool_names(web_search.web_tools_for(s, db=db)) == ["web_search", "web_fetch"]
        tools = agent_svc._draft_tools_for(db, _uid(app), s.fernet_secret, settings=s)
        assert "web_search" in _tool_names(tools)

    # 搜索走系统配置（tavily，api_key 来自系统设置）
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_searx_payload(2))

    with app.state.session_factory() as db:
        ok, summary, content = web_search.dispatch(
            "web_search", {"query": "system cfg"}, s, db=db, secret=s.fernet_secret, transport=_mock(handler),
        )
    assert ok is True, content
    assert str(seen[0].url) == "https://api.tavily.com/search"
    assert json.loads(seen[0].content)["api_key"] == "tvly-system-key-123456"
    assert "tvly-system-key-123456" not in content

    # 系统设置关闭 provider（""）覆盖环境变量 → 不生效（即使 env 有 searxng）
    _set(app, web_search.KEY_SEARCH_PROVIDER, "")
    with app.state.session_factory() as db:
        cfg = web_search.effective_config(db, s, s.fernet_secret)
        assert cfg["provider"] == "" and cfg["source"]["provider"] == "system"
        assert cfg["public_ready"] is False
        # 系统设置关闭 provider 且无内网站点：不注入任何网络工具
        assert web_search.web_tools_for(s, db=db, secret=s.fernet_secret) == []

    # 清除系统覆盖 → 回退环境变量
    with app.state.session_factory() as db:
        web_search.clear_system_search_config(db)
        db.commit()
        cfg = web_search.effective_config(db, s, s.fernet_secret)
        assert cfg["provider"] == "searxng" and cfg["source"]["provider"] == "env"
        assert cfg["api_key"] == "" and cfg["source"]["api_key"] == "none"


def test_allow_private_and_timeout_from_system_setting(client, h_admin1, app):
    s = app.state.settings
    assert s.web_fetch_allow_private is False

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="intranet ok", headers={"content-type": "text/plain"})

    # 默认（无系统设置、env=false）：内网地址被拒绝
    with app.state.session_factory() as db:
        ok, _summary, content = web_search.dispatch(
            "web_fetch", {"url": "http://127.0.0.1:8080/health"}, s, db=db, secret=s.fernet_secret,
            transport=_mock(handler),
        )
    assert ok is False and "拒绝" in content

    # SystemSetting web_fetch.allow_private=true 覆盖 env=false → 允许抓取内网
    _set(app, web_search.KEY_ALLOW_PRIVATE, True)
    with app.state.session_factory() as db:
        ok, _summary, content = web_search.dispatch(
            "web_fetch", {"url": "http://127.0.0.1:8080/health"}, s, db=db, secret=s.fernet_secret,
            transport=_mock(handler),
        )
        assert ok is True and "intranet ok" in content
        cfg = web_search.effective_config(db, s, s.fernet_secret)
        assert cfg["allow_private"] is True and cfg["source"]["allow_private"] == "system"

    # 清掉系统设置 → 回退 env=false
    _set(app, web_search.KEY_ALLOW_PRIVATE, False)
    with app.state.session_factory() as db:
        ok, _summary, content = web_search.dispatch(
            "web_fetch", {"url": "http://127.0.0.1:8080/health"}, s, db=db, secret=s.fernet_secret,
            transport=_mock(handler),
        )
    assert ok is False and "拒绝" in content

    # 超时来自系统设置（4 秒）：超时报错里的秒数反映生效配置
    _set(app, web_search.KEY_SEARCH_PROVIDER, "searxng")
    _set(app, web_search.KEY_SEARCH_BASE_URL, "https://searx.example.invalid")
    _set(app, web_search.KEY_SEARCH_TIMEOUT, 4)

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    with app.state.session_factory() as db:
        ok, summary, content = web_search.dispatch(
            "web_search", {"query": "slow"}, s, db=db, secret=s.fernet_secret, transport=_mock(slow),
        )
        cfg = web_search.effective_config(db, s, s.fernet_secret)
    assert ok is False and "超时" in summary and "4 秒" in content
    assert cfg["timeout_seconds"] == 4.0 and cfg["source"]["timeout_seconds"] == "system"


# ================================================================ 2) 运维 API：GET / PUT / DELETE
def test_ops_search_config_put_get_redaction_and_key_contract(client, h_admin1, app):
    # 初始：环境变量未配置
    r = client.get("/api/v1/ops/search-config", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data == {
        "provider": "", "base_url": "", "timeout_seconds": 5.0, "allow_private": False,
        "api_key_set": False, "api_key_hint": "", "enabled": False, "tools": [],
        "source": {"provider": "none", "base_url": "none", "api_key": "none",
                   "timeout_seconds": "env", "allow_private": "env"},
        "intranet_sites_count": 0,
    }

    # 保存 tavily + api_key
    secret_key = "tvly-ops-secret-key-987654"
    r = client.put("/api/v1/ops/search-config", headers=h_admin1, json={
        "provider": "tavily", "api_key": secret_key, "timeout_seconds": 20, "allow_private": True,
    })
    assert r.status_code == 200, r.text
    data = r.json()
    assert secret_key not in r.text
    assert data["provider"] == "tavily" and data["enabled"] is True
    assert data["tools"] == ["web_search", "web_fetch"]
    assert data["timeout_seconds"] == 20.0 and data["allow_private"] is True
    assert data["api_key_set"] is True and data["api_key_hint"].startswith("••••") and data["api_key_hint"].endswith("7654")
    assert "api_key" not in data
    assert data["source"] == {"provider": "system", "base_url": "none", "api_key": "system",
                              "timeout_seconds": "system", "allow_private": "system"}

    # 落库为整条 Fernet 密文，不含明文（含键名）
    with app.state.session_factory() as db:
        row = db.get(SystemSetting, web_search.KEY_SEARCH_API_KEY)
        assert row is not None and row.value_enc
        assert secret_key not in row.value_enc and "api_key" not in row.value_enc
        assert web_search.decrypt_setting_value(row.value_enc, app.state.settings.fernet_secret) == secret_key
        assert row.updated_by == _uid(app)
        row_p = db.get(SystemSetting, web_search.KEY_SEARCH_PROVIDER)
        assert row_p is not None and "tavily" not in row_p.value_enc
        # 审计：不含密钥，只记录字段摘要
        logs = db.scalars(select(AuditLog).where(AuditLog.action == "ops.search_config.update")).all()
        assert len(logs) == 1
        dumped = json.dumps(logs[0].detail, ensure_ascii=False, default=str)
        assert secret_key not in dumped and "7654" not in dumped
        assert logs[0].detail["provider"] == "tavily" and logs[0].detail["api_key_changed"] is True

    # 省略 / 空 api_key 保留原值
    for body in ({"provider": "tavily", "timeout_seconds": 30}, {"api_key": "", "provider": "tavily", "base_url": ""}):
        r = client.put("/api/v1/ops/search-config", headers=h_admin1, json=body)
        assert r.status_code == 200, r.text
        assert r.json()["api_key_set"] is True and secret_key not in r.text
        with app.state.session_factory() as db:
            row = db.get(SystemSetting, web_search.KEY_SEARCH_API_KEY)
            assert web_search.decrypt_setting_value(row.value_enc, app.state.settings.fernet_secret) == secret_key
        if "timeout_seconds" in body:
            assert r.json()["timeout_seconds"] == 30.0
        else:
            assert r.json()["timeout_seconds"] == 30.0  # 上一次保存的 30 秒保留

    # 新 api_key 替换旧值
    r = client.put("/api/v1/ops/search-config", headers=h_admin1, json={"api_key": "tvly-new-key-000000111"})
    assert r.status_code == 200 and r.json()["api_key_hint"].endswith("0111")
    assert "tvly-new-key-000000111" not in r.text

    # clear_api_key=true 清空（覆盖为 ""，即使环境变量有 api_key 也不再回退）
    app.state.settings.search_api_key = "env-should-not-fallback-key"
    r = client.put("/api/v1/ops/search-config", headers=h_admin1, json={"clear_api_key": True})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["api_key_set"] is False and data["api_key_hint"] == ""
    assert data["source"]["api_key"] == "system"
    assert data["enabled"] is False and data["tools"] == []
    assert "env-should-not-fallback-key" not in r.text
    with app.state.session_factory() as db:
        row = db.get(SystemSetting, web_search.KEY_SEARCH_API_KEY)
        assert web_search.decrypt_setting_value(row.value_enc, app.state.settings.fernet_secret) == ""
        last = db.scalars(select(AuditLog).where(AuditLog.action == "ops.search_config.update")
                          .order_by(AuditLog.id.desc())).first()
        assert last.detail["api_key_cleared"] is True and "env-should-not-fallback-key" not in json.dumps(last.detail)

    # searxng + base_url
    r = client.put("/api/v1/ops/search-config", headers=h_admin1, json={
        "provider": "searxng", "base_url": "https://searx.corp.example",
    })
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["provider"] == "searxng" and data["base_url"] == "https://searx.corp.example"
    assert data["enabled"] is True and data["tools"] == ["web_search", "web_fetch"]
    assert data["source"]["provider"] == "system" and data["source"]["base_url"] == "system"

    # 无请求体字段的空 PUT 不改变任何配置
    r = client.put("/api/v1/ops/search-config", headers=h_admin1, json={})
    assert r.status_code == 200 and r.json()["provider"] == "searxng"


@pytest.mark.parametrize("env_overrides,body,needle", [
    ({}, {"provider": "google"}, "provider"),
    ({}, {"provider": "searxng"}, "base_url"),  # searxng 需合法 base_url
    ({}, {"provider": "searxng", "base_url": "ftp://searx.example"}, "base_url"),
    ({}, {"provider": "searxng", "base_url": "not-a-url"}, "base_url"),
    ({}, {"base_url": "http://user:pass@searx.example"}, "用户名"),
    ({}, {"timeout_seconds": 0.5}, "timeout_seconds"),
    ({}, {"timeout_seconds": 121}, "timeout_seconds"),
    ({}, {"provider": "tavily", "api_key": "k-123", "clear_api_key": True}, "不能同时"),
    # 未提交 provider，但环境变量里是 searxng 且没有 base_url → 生效校验失败
    ({"search_provider": "searxng", "search_base_url": ""}, {"timeout_seconds": 10}, "base_url"),
])
def test_ops_search_config_put_validation(client, h_admin1, app, env_overrides, body, needle):
    for k, v in env_overrides.items():
        setattr(app.state.settings, k, v)
    before = client.get("/api/v1/ops/search-config", headers=h_admin1).json()
    r = client.put("/api/v1/ops/search-config", headers=h_admin1, json=body)
    assert r.status_code == 422, r.text
    assert needle in r.json()["detail"]
    with app.state.session_factory() as db:
        assert db.scalars(select(SystemSetting)).all() == []
    after = client.get("/api/v1/ops/search-config", headers=h_admin1).json()
    assert after == before


def test_ops_search_config_delete_falls_back_to_env(client, h_admin1, app):
    s = app.state.settings
    s.search_provider = "brave"
    s.search_api_key = "BSA-env-brave-key-123456"
    r = client.put("/api/v1/ops/search-config", headers=h_admin1, json={
        "provider": "tavily", "api_key": "tvly-ops-key-654321", "allow_private": True,
    })
    assert r.status_code == 200
    data = r.json()
    assert data["provider"] == "tavily" and data["source"]["provider"] == "system"
    assert data["source"]["api_key"] == "system" and data["source"]["allow_private"] == "system"

    # 清空搜索缓存后，再次搜索应走系统配置（tavily）
    web_search.clear_cache()
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json=_searx_payload(1))

    with app.state.session_factory() as db:
        ok, _summary, _content = web_search.dispatch(
            "web_search", {"query": "which provider"}, s, db=db, secret=s.fernet_secret,
            transport=_mock(handler),
        )
    assert ok is True and seen[-1] == "https://api.tavily.com/search"

    # DELETE：清除系统覆盖，回退环境变量（brave）
    r = client.delete("/api/v1/ops/search-config", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["provider"] == "brave" and data["base_url"] == ""
    assert data["api_key_set"] is True and data["api_key_hint"].endswith("3456")
    assert data["allow_private"] is False
    assert data["source"] == {"provider": "env", "base_url": "none", "api_key": "env",
                              "timeout_seconds": "env", "allow_private": "env"}
    assert "BSA-env-brave-key-123456" not in r.text and "tvly-ops-key-654321" not in r.text
    with app.state.session_factory() as db:
        assert db.scalars(select(SystemSetting)).all() == []
        logs = db.scalars(select(AuditLog).where(AuditLog.action == "ops.search_config.reset")).all()
        assert len(logs) == 1 and set(logs[0].detail["cleared"]) == {
            web_search.KEY_SEARCH_PROVIDER, web_search.KEY_SEARCH_API_KEY, web_search.KEY_ALLOW_PRIVATE,
        }

    # 删除后缓存清空 → 同样的查询走环境变量（brave）
    with app.state.session_factory() as db:
        ok, _summary, _content = web_search.dispatch(
            "web_search", {"query": "which provider"}, s, db=db, secret=s.fernet_secret,
            transport=_mock(handler),
        )
    assert ok is True and seen[-1].startswith("https://api.search.brave.com/res/v1/web/search")


# ================================================================ 3) 运维 API：测试搜索
def test_ops_search_config_test_endpoint(client, h_admin1, app):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_searx_payload(5))

    with _web_transport(handler):
        # 未配置任何 provider → ok=False
        r = client.post("/api/v1/ops/search-config/test", headers=h_admin1, json={})
        assert r.status_code == 200
        assert r.json()["ok"] is False and r.json()["sample"] == [] and "未配置" in r.json()["message"]
        assert seen == []

        # 保存 searxng 配置，然后测试（省略字段 → 用已保存配置）
        r = client.put("/api/v1/ops/search-config", headers=h_admin1, json={
            "provider": "searxng", "base_url": "https://searx-ops.example.invalid",
        })
        assert r.status_code == 200
        r = client.post("/api/v1/ops/search-config/test", headers=h_admin1, json={"query": "内网 配置"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is True and "SearXNG" in body["message"] and "5 条" in body["message"]
        assert len(body["sample"]) == 3
        assert body["sample"][0] == {"title": "结果 0", "url": "https://site0.example.invalid/page"}
        assert seen[-1].url.host == "searx-ops.example.invalid"
        assert dict(seen[-1].url.params) == {"q": "内网 配置", "format": "json"}

        # 无请求体也走已保存配置（默认 query）
        seen.clear()
        r = client.post("/api/v1/ops/search-config/test", headers=h_admin1)
        assert r.status_code == 200 and r.json()["ok"] is True and seen[-1].url.params["q"] == "orbit"

        # 临时填写的配置不落库：tavily + 临时 api_key
        r = client.post("/api/v1/ops/search-config/test", headers=h_admin1, json={
            "provider": "tavily", "api_key": "tvly-temp-key-777777", "query": "temp",
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is True and "Tavily" in body["message"] and "tvly-temp-key-777777" not in r.text
        assert str(seen[-1].url) == "https://api.tavily.com/search"
        assert json.loads(seen[-1].content)["api_key"] == "tvly-temp-key-777777"
        with app.state.session_factory() as db:
            assert db.get(SystemSetting, web_search.KEY_SEARCH_API_KEY) is None
            assert web_search.decrypt_setting_value(
                db.get(SystemSetting, web_search.KEY_SEARCH_PROVIDER).value_enc, app.state.settings.fernet_secret,
            ) == "searxng"
        # 测试不写结果缓存：再测一次同样会发请求
        before = len(seen)
        r = client.post("/api/v1/ops/search-config/test", headers=h_admin1, json={"query": "temp"})
        assert r.status_code == 200 and r.json()["ok"] is True and len(seen) == before + 1

        # 临时只换 provider（tavily）→ 已保存的 api_key 为空 → 配置不完整；api_key 为空串同样用已保存的
        r = client.post("/api/v1/ops/search-config/test", headers=h_admin1, json={"provider": "tavily", "api_key": ""})
        assert r.status_code == 200 and r.json()["ok"] is False and "api_key" in r.json()["message"]
        client.put("/api/v1/ops/search-config", headers=h_admin1, json={"provider": "brave", "api_key": "BSA-saved-key-55555"})
        seen.clear()
        r = client.post("/api/v1/ops/search-config/test", headers=h_admin1, json={"api_key": "", "query": "brave q"})
        assert r.status_code == 200 and r.json()["ok"] is True
        assert seen[-1].url.host == "api.search.brave.com"
        assert seen[-1].headers["X-Subscription-Token"] == "BSA-saved-key-55555"
        assert "BSA-saved-key-55555" not in r.text

    # 上游错误：ok=False，不含密钥
    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "bad key BSA-saved-key-55555"})

    with _web_transport(unauthorized):
        r = client.post("/api/v1/ops/search-config/test", headers=h_admin1, json={})
    assert r.status_code == 200 and r.json()["ok"] is False and "401" in r.json()["message"]
    assert "BSA-saved-key-55555" not in r.text

    def boom(request: httpx.Request) -> httpx.Response:
        raise ValueError("network boom BSA-saved-key-55555")

    with _web_transport(boom):
        r = client.post("/api/v1/ops/search-config/test", headers=h_admin1, json={})
    assert r.status_code == 200 and r.json()["ok"] is False and "BSA-saved-key-55555" not in r.text

    # base_url 不合法 → ok=False
    r = client.post("/api/v1/ops/search-config/test", headers=h_admin1, json={"provider": "searxng", "base_url": "ftp://x"})
    assert r.status_code == 200 and r.json()["ok"] is False and "base_url" in r.json()["message"]


@contextmanager
def _web_transport(handler):
    old = web_search._transport_override
    web_search._transport_override = httpx.MockTransport(handler)
    try:
        yield
    finally:
        web_search._transport_override = old


# ================================================================ 4) 运维权限
def test_ops_search_config_requires_ops_admin(client, h_member1, h_admin1, h_admin2, h_platform):
    calls = [
        ("get", "/api/v1/ops/search-config", None),
        ("put", "/api/v1/ops/search-config", {"provider": "tavily", "api_key": "tvly-x-123456"}),
        ("delete", "/api/v1/ops/search-config", None),
        ("post", "/api/v1/ops/search-config/test", {}),
        ("get", "/api/v1/ops/search-config/intranet-sites", None),
    ]
    for method, url, body in calls:
        r = getattr(client, method)(url, headers=h_member1, **({"json": body} if body is not None else {}))
        assert r.status_code == 403, (method, url, r.status_code, r.text)
    # 普通成员的非法请求同样是 403（先鉴权）
    assert client.put("/api/v1/ops/search-config", headers=h_member1, json={"provider": "bad"}).status_code == 403
    assert client.get("/api/v1/ops/search-config/intranet-sites", headers=h_member1).status_code == 403

    # 企业管理员 / 平台管理员可访问（ops.require_ops_admin）
    for h in (h_admin1, h_admin2, h_platform):
        assert client.get("/api/v1/ops/search-config", headers=h).status_code == 200
        assert client.get("/api/v1/ops/search-config/intranet-sites", headers=h).status_code == 200
    # 未登录 401
    assert client.get("/api/v1/ops/search-config").status_code == 401


# ================================================================ 5) 内网站点只读摘要（跨用户、脱敏）
def test_ops_intranet_sites_listing_is_readonly_and_redacted(client, h_admin1, h_member1, h_admin2, h_platform, app):
    r = client.post("/api/v1/me/intranet-sites", headers=h_admin1, json={
        "name": "Corp Wiki", "base_url": "http://wiki.corp.local", "kind": "mediawiki", "auth_type": "header",
        "headers": [{"name": "Authorization", "value": "Bearer admin1-secret-token"}],
    })
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/me/intranet-sites", headers=h_member1, json={
        "name": "Member Docs", "base_url": "http://docs.corp.local", "kind": "web", "auth_type": "basic",
        "headers": [{"name": "user", "value": "alice"}, {"name": "password", "value": "alice-pw-secret"}],
    })
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/me/intranet-sites", headers=h_admin2, json={
        "name": "Firm2 Open", "base_url": "http://open.corp.local", "kind": "web", "auth_type": "none",
        "enabled": False,
    })
    assert r.status_code == 200, r.text

    r = client.get("/api/v1/ops/search-config/intranet-sites", headers=h_platform)
    assert r.status_code == 200, r.text
    for secret_value in ("admin1-secret-token", "alice-pw-secret", "alice"):
        assert secret_value not in r.text
    sites = r.json()["sites"]
    assert len(sites) == 3
    by_name = {s["name"]: s for s in sites}
    wiki = by_name["Corp Wiki"]
    assert set(wiki) == {
        "id", "name", "base_url", "kind", "auth_type", "auth_summary", "header_names", "enabled",
        "owner_id", "owner_name", "owner_email", "created_at",
    }
    assert wiki["kind"] == "mediawiki" and wiki["auth_type"] == "header" and wiki["enabled"] is True
    assert wiki["auth_summary"] == "Header: Authorization" and wiki["header_names"] == ["Authorization"]
    assert wiki["owner_email"] == "admin1@test.local" and wiki["owner_name"] == "林澈"
    docs = by_name["Member Docs"]
    assert docs["owner_email"] == "member1@test.local" and docs["header_names"] == ["user", "password"]
    assert docs["auth_summary"] == "Basic（Authorization）"
    firm2 = by_name["Firm2 Open"]
    assert firm2["owner_email"] == "admin2@test.local" and firm2["enabled"] is False
    assert firm2["auth_summary"] == "无鉴权" and firm2["header_names"] == []
    assert "headers" not in wiki and "headers_enc" not in wiki

    # 企业管理员也是只读全量视图（与 ops 平台其他接口的租户视角一致，但只含摘要）
    r2 = client.get("/api/v1/ops/search-config/intranet-sites", headers=h_admin1)
    assert r2.status_code == 200 and len(r2.json()["sites"]) == 3
    assert "admin1-secret-token" not in r2.text

    # 只读：不提供增删改（其他方法不匹配 / 405）
    for method in ("post", "put", "delete"):
        r = getattr(client, method)("/api/v1/ops/search-config/intranet-sites", headers=h_admin1)
        assert r.status_code in (404, 405), (method, r.status_code)
    assert client.post(f"/api/v1/ops/search-config/intranet-sites/{wiki['id']}", headers=h_admin1).status_code in (404, 405)

    # 删除用户站点后从列表消失
    assert client.delete(f"/api/v1/me/intranet-sites/{wiki['id']}", headers=h_admin1).status_code == 200
    r = client.get("/api/v1/ops/search-config/intranet-sites", headers=h_platform)
    assert len(r.json()["sites"]) == 2


# ================================================================ 6) /me/web-tools 与四类 Agent 使用系统配置
def test_me_web_tools_and_agent_tools_use_system_config(client, h_admin1, h_member1, app):
    s = app.state.settings
    # 初始：环境变量未配置、无站点 → 关闭
    r = client.get("/api/v1/me/web-tools", headers=h_member1)
    assert r.status_code == 200
    data = r.json()
    assert data["enabled"] is False and data["provider"] == "" and data["tools"] == []
    assert data["source"]["provider"] == "none" and data["source"]["timeout_seconds"] == "env"

    # 运维保存系统配置（环境变量仍为空）→ 普通成员的 /me/web-tools 立即反映
    r = client.put("/api/v1/ops/search-config", headers=h_admin1, json={
        "provider": "searxng", "base_url": "https://searx-ops.example.invalid", "timeout_seconds": 9,
    })
    assert r.status_code == 200, r.text
    r = client.get("/api/v1/me/web-tools", headers=h_member1)
    data = r.json()
    assert data["enabled"] is True and data["provider"] == "searxng"
    assert data["tools"] == ["web_search", "web_fetch"]
    assert data["source"] == {"provider": "system", "base_url": "system", "api_key": "none",
                              "timeout_seconds": "system", "allow_private": "env"}
    assert "SearXNG" in data["message"]
    assert "api_key" not in data

    # 内网站点（含 1 个禁用）→ intranet_sites 只列启用的，ops 计数含全部
    r = client.post("/api/v1/me/intranet-sites", headers=h_member1, json={
        "name": "Member Wiki", "base_url": "http://wiki.member.local", "kind": "mediawiki",
    })
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/me/intranet-sites", headers=h_member1, json={
        "name": "Member Off", "base_url": "http://off.member.local", "kind": "web", "enabled": False,
    })
    assert r.status_code == 200, r.text
    data = client.get("/api/v1/me/web-tools", headers=h_member1).json()
    assert data["tools"] == ["web_search", "intranet_search", "web_fetch"]
    assert [x["name"] for x in data["intranet_sites"]] == ["Member Wiki"]
    ops = client.get("/api/v1/ops/search-config", headers=h_admin1).json()
    assert ops["intranet_sites_count"] == 2
    assert ops["source"]["provider"] == "system" and ops["provider"] == "searxng"

    # 四类 Agent 的工具组装带 db → 使用系统配置的 web_search + 内网工具
    member_id = _uid(app, "member1@test.local")
    with app.state.session_factory() as db:
        for fn, marker in (
            (agent_svc._draft_tools_for, "update_profile"),
            (agent_svc._workspace_tools_for, "submit_training"),
            (coordinator._chat_tools_for, "read_project_config"),
            (research_director_chat._director_tools, "read_strategy"),
        ):
            names = _tool_names(fn(db, member_id, s.fernet_secret, settings=s))
            assert "web_search" in names and "intranet_search" in names, names
            assert "web_fetch" in names and marker in names
        # 不传 db（拿不到系统设置与站点）→ 按环境变量（未配置）→ 不注入 web 工具（仅始终可用的平台 Wiki 工具）
        assert _tool_names(agent_svc._draft_tools_for(None, member_id, settings=s)) == [
            *_tool_names(agent_svc.DRAFT_TOOLS), "wiki_search", "wiki_read",
        ]
        # web_tools_for 直接传 db 也生效
        assert _tool_names(web_search.web_tools_for(s, db=db, secret=s.fernet_secret)) == ["web_search", "web_fetch"]
        assert web_search.web_tools_for(s) == []
        assert web_search.get_web_tools_config(s)["source"]["provider"] == "none"
        cfg = web_search.get_web_tools_config(s, db=db, secret=s.fernet_secret)
        assert cfg["provider"] == "searxng" and cfg["source"]["provider"] == "system"

    # 清除系统覆盖 → 回退环境变量（未配置）：只剩内网工具
    r = client.delete("/api/v1/ops/search-config", headers=h_admin1)
    assert r.status_code == 200
    data = client.get("/api/v1/me/web-tools", headers=h_member1).json()
    assert data["enabled"] is True and data["provider"] == ""
    assert data["tools"] == ["intranet_search", "web_fetch"]
    assert data["source"]["provider"] == "none"

    # 删除启用站点后彻底关闭
    for site in client.get("/api/v1/me/intranet-sites", headers=h_member1).json()["sites"]:
        assert client.delete(f"/api/v1/me/intranet-sites/{site['id']}", headers=h_member1).status_code == 200
    data = client.get("/api/v1/me/web-tools", headers=h_member1).json()
    assert data["enabled"] is False and data["tools"] == []


def test_positional_db_and_unpassed_secret_fallback(client, h_admin1, app):
    """web_tools_for(settings, db) / get_web_tools_config(settings, db) 位置参数写法兼容；不传 secret 时用 settings.fernet_secret 解密 SystemSetting。"""
    s = app.state.settings
    r = client.put("/api/v1/ops/search-config", headers=h_admin1, json={
        "provider": "tavily", "api_key": "tvly-positional-key-1234",
    })
    assert r.status_code == 200
    with app.state.session_factory() as db:
        # 位置参数 db（旧签名第二参数是 sites）也能识别为会话
        assert _tool_names(web_search.web_tools_for(s, db)) == ["web_search", "web_fetch"]
        cfg = web_search.get_web_tools_config(s, db)
        assert cfg["provider"] == "tavily" and cfg["source"]["provider"] == "system"
        eff = web_search.effective_config(db, s)
        assert eff["api_key"] == "tvly-positional-key-1234" and eff["source"]["api_key"] == "system"
        # 列表不是 Session：仍按 sites 处理（不传 db → 按环境变量，未配置 → 空）
        assert web_search.web_tools_for(s, []) == []


def test_saving_or_deleting_system_config_clears_search_cache_immediately(client, h_admin1, app):
    s = app.state.settings
    r = client.put("/api/v1/ops/search-config", headers=h_admin1, json={
        "provider": "searxng", "base_url": "https://searx-one.example.invalid",
    })
    assert r.status_code == 200
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, json={"results": [
            {"title": "t", "url": f"https://site.example.invalid/{len(calls)}", "content": "c"},
        ]})

    def run_search() -> str:
        with app.state.session_factory() as db:
            ok, _summary, content = web_search.dispatch(
                "web_search", {"query": "cache invalidation"}, s,
                db=db, secret=s.fernet_secret, transport=_mock(handler),
            )
        assert ok is True, content
        return json.loads(content)[0]["url"]

    assert run_search().endswith("/1") and len(calls) == 1
    # 同样配置再次搜索：命中进程内缓存，不重复请求
    assert run_search().endswith("/1") and len(calls) == 1

    # PUT 保存系统配置后 clear_cache：同一查询重新请求（切到新 base_url）
    r = client.put("/api/v1/ops/search-config", headers=h_admin1, json={
        "provider": "searxng", "base_url": "https://searx-two.example.invalid",
    })
    assert r.status_code == 200
    assert run_search().endswith("/2") and len(calls) == 2
    assert calls[-1].startswith("https://searx-two.example.invalid/search?")

    # 再次缓存命中后 DELETE → 回退环境变量（未配置）→ 未配置错误（不再返回旧缓存）
    assert run_search().endswith("/2") and len(calls) == 2
    assert client.delete("/api/v1/ops/search-config", headers=h_admin1).status_code == 200
    with app.state.session_factory() as db:
        ok, _summary, content = web_search.dispatch(
            "web_search", {"query": "cache invalidation"}, s,
            db=db, secret=s.fernet_secret, transport=_mock(handler),
        )
    assert ok is False and "未配置" in content and len(calls) == 2
