"""多平台多模型配置（模型管理 / 模型用途 / 多模型路由）与跨平台降级测试。"""

import json

import httpx
from sqlalchemy import select

from app.core.security import decrypt_secret
from app.models import AgentConfig, User
from app.providers.llm import LLMClient
from app.services import agent as agent_svc
from app.services import model_catalog as mc
from tests.conftest import configure_agent, login


def _providers_payload(a_key="sk-a-123456", b_key="sk-b-987654"):
    return [
        {
            "id": "prv_a", "name": "平台 A", "preset_id": "siliconflow",
            "base_url": "https://api-a.example.invalid/v1", "api_key": a_key,
            "models": [
                {"id": "mdl_a1", "model": "model-a-big", "context_tokens": 128000},
                {"id": "mdl_a2", "model": "model-a-cheap", "context_tokens": 32000},
            ],
        },
        {
            "id": "prv_b", "name": "平台 B", "preset_id": "deepseek",
            "base_url": "https://api-b.example.invalid/v1", "api_key": b_key,
            "models": [
                {"id": "mdl_b1", "model": "model-b", "context_tokens": 64000},
            ],
        },
    ]


def _put_multi(client, headers, *, providers=None, purposes=None, routing=None, **extra):
    payload = {
        "base_url": "https://api-a.example.invalid/v1",
        "model": "model-a-big",
        "system_prompt": "规则",
        "context_tokens": 128000,
        "providers": providers if providers is not None else _providers_payload(),
    }
    if purposes is not None:
        payload["purposes"] = purposes
    if routing is not None:
        payload["routing"] = routing
    payload.update(extra)
    return client.put("/api/v1/me/agent-config", headers=headers, json=payload)


def test_multi_provider_config_roundtrip_and_key_masking(client, h_admin1, app):
    r = _put_multi(
        client, h_admin1,
        purposes={"default_model_id": "mdl_a1", "compact_model_id": "mdl_a2", "fallback_model_ids": ["mdl_b1"]},
        routing={"routing_mode": "by_role", "routes": {"coordinator": "mdl_b1", "director": "mdl_a2"}},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert [p["id"] for p in data["providers"]] == ["prv_a", "prv_b"]
    assert [m["model"] for p in data["providers"] for m in p["models"]] == ["model-a-big", "model-a-cheap", "model-b"]
    assert data["providers"][0]["has_api_key"] is True and data["providers"][0]["api_key_masked"]
    assert "sk-a-123456" not in json.dumps(data) and "sk-b-987654" not in json.dumps(data)
    assert data["purposes"] == {
        "default_model_id": "mdl_a1", "compact_model_id": "mdl_a2", "fallback_model_ids": ["mdl_b1"],
    }
    assert data["routing"] == {"routing_mode": "by_role", "routes": {"coordinator": "mdl_b1", "director": "mdl_a2"}}
    assert data["model"] == "model-a-big" and data["base_url"] == "https://api-a.example.invalid/v1"
    assert data["context_tokens"] == 128000
    assert data["compact_model"] == "model-a-cheap"
    assert data["fallback_models"] == "model-b"
    assert data["routing_mode"] == "by_role"
    assert data["role_models"] == {"coordinator": "model-b", "director": "model-a-cheap"}
    assert data["usage_ready"] is True and data["context_ready"] is True

    with app.state.session_factory() as db:
        user = db.scalar(select(User).where(User.email == "admin1@test.local"))
        cfg = db.scalar(select(AgentConfig).where(AgentConfig.user_id == user.id))
        blob = json.dumps(cfg.model_providers)
        assert "sk-a-123456" not in blob and "sk-b-987654" not in blob
        assert cfg.model_providers[0]["api_key_enc"] and cfg.model_routing["default_model_id"] == "mdl_a1"
        assert decrypt_secret(cfg.model_providers[1]["api_key_enc"], app.state.settings.fernet_secret) == "sk-b-987654"


def test_multi_provider_validation_errors(client, h_admin1, app):
    payload = _providers_payload(a_key="", b_key="")
    r = _put_multi(client, h_admin1, providers=payload)
    assert r.status_code == 422 and "API Key" in r.json()["detail"]
    payload = _providers_payload()
    payload[0]["models"] = []
    r = _put_multi(client, h_admin1, providers=payload)
    assert r.status_code == 422 and "至少添加一个模型" in r.json()["detail"]
    payload = _providers_payload()
    payload[0]["models"][0]["context_tokens"] = None
    r = _put_multi(client, h_admin1, providers=payload)
    assert r.status_code == 422 and "上下文窗口" in r.json()["detail"]
    payload = _providers_payload()
    payload[0]["models"].append({"id": "dup", "model": "model-a-big", "context_tokens": 32000})
    r = _put_multi(client, h_admin1, providers=payload)
    assert r.status_code == 422 and "模型重复" in r.json()["detail"]
    r = _put_multi(client, h_admin1, providers=_providers_payload(), purposes={"default_model_id": "mdl_unknown"})
    assert r.status_code == 422 and "默认模型" in r.json()["detail"]
    r = _put_multi(client, h_admin1, providers=_providers_payload(),
                   routing={"routing_mode": "by_role", "routes": {"nope": "mdl_a1"}})
    assert r.status_code == 422 and "未知的 Agent 角色" in r.json()["detail"]
    r = _put_multi(client, h_admin1, providers=_providers_payload(),
                   routing={"routing_mode": "by_role", "routes": {"director": "mdl_unknown"}})
    assert r.status_code == 422 and "不存在" in r.json()["detail"]

    r = _put_multi(client, h_admin1, providers=_providers_payload())
    assert r.status_code == 200
    payload = _providers_payload(a_key="", b_key="")
    payload[0]["name"] = "平台 A 改名"
    r = _put_multi(client, h_admin1, providers=payload)
    assert r.status_code == 200, r.text
    assert r.json()["providers"][0]["has_api_key"] is True and r.json()["providers"][1]["has_api_key"] is True
    assert "sk-a-123456" not in json.dumps(r.json())
    payload.append({"id": "prv_c", "name": "平台 C", "base_url": "https://api-c.example.invalid/v1", "api_key": "",
                    "models": [{"id": "mdl_c1", "model": "model-c", "context_tokens": 8000}]})
    r = _put_multi(client, h_admin1, providers=payload)
    assert r.status_code == 422 and "平台 C" in r.json()["detail"]


def test_multi_provider_legacy_config_synthesized_in_dto(client, h_admin1, app):
    configure_agent(
        client, h_admin1, model="primary-model", compact_model="sum-model",
        fallback_models="backup-model", routing_mode="by_role", role_models={"director": "dir-model"},
    )
    data = client.get("/api/v1/me/agent-config", headers=h_admin1).json()
    providers = data["providers"]
    assert len(providers) == 1 and providers[0]["id"] == "legacy-primary"
    assert providers[0]["has_api_key"] is True and providers[0]["api_key_masked"]
    names = [m["model"] for m in providers[0]["models"]]
    assert names == ["primary-model", "sum-model", "backup-model", "dir-model"]
    assert data["purposes"]["default_model_id"] == "legacy-model-primary"
    assert data["purposes"]["compact_model_id"] == "legacy-model-2"
    assert data["routing"]["routes"] == {"director": "legacy-model-4"}
    assert data["compact_model"] == "sum-model"


def test_multi_provider_runtime_targets_cross_platform_fallback(client, h_admin1, app):
    r = _put_multi(
        client, h_admin1,
        purposes={"default_model_id": "mdl_a1", "compact_model_id": "mdl_b1", "fallback_model_ids": ["mdl_b1", "mdl_a2"]},
        routing={"routing_mode": "by_role", "routes": {"director": "mdl_a2", "coordinator": "mdl_a1"}},
    )
    assert r.status_code == 200, r.text
    settings = app.state.settings
    with app.state.session_factory() as db:
        user = db.scalar(select(User).where(User.email == "admin1@test.local"))
        cfg = db.scalar(select(AgentConfig).where(AgentConfig.user_id == user.id))
        opts = agent_svc.resolve_options(cfg, settings, role="director")
        assert opts["resolved_model"] == "model-a-cheap"
        assert opts["context_tokens"] == 32000
        assert opts["compact_model"] == "mdl_b1" and opts["compact_model_id"] == "mdl_b1"
        assert opts["routes"] == {"director": "mdl_a2", "coordinator": "mdl_a1"}
        client_director = agent_svc._build_client(settings, cfg, opts, transport=None, role="director")
        assert client_director.base_url == "https://api-a.example.invalid/v1"
        assert client_director.model == "model-a-cheap" and client_director.api_key == "sk-a-123456"
        assert client_director.model_candidates() == ["model-a-cheap", "model-a-big", "model-b"]
        assert [t["base_url"] for t in client_director._candidate_specs] == [
            "https://api-a.example.invalid/v1", "https://api-a.example.invalid/v1", "https://api-b.example.invalid/v1",
        ]
        opts_c = agent_svc.resolve_options(cfg, settings, role="coordinator")
        c2 = agent_svc._build_client(settings, cfg, opts_c, role="coordinator")
        assert c2.model == "model-a-big" and c2.model_candidates() == ["model-a-big", "model-b", "model-a-cheap"]
        opts_cost = dict(opts, routing_mode="cost_first")
        target = mc.resolve_role_target(opts_cost, "director")
        assert target is not None and target["id"] in {"mdl_a1", "mdl_a2", "mdl_b1"}


def test_multi_provider_cross_platform_fallback_chat_and_stream():
    seen: list[tuple[str, str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read())
        host = request.url.host
        auth = request.headers.get("authorization", "")
        seen.append((host, body["model"], auth))
        if host == "api-a.example.invalid":
            return httpx.Response(503, json={"error": {"message": "down"}})
        return httpx.Response(200, json={
            "id": "chatcmpl-test", "object": "chat.completion", "model": body["model"],
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "from-b"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })

    client = LLMClient(
        "https://api-a.example.invalid/v1", "sk-a", "model-a",
        max_retries=0, backoff_seconds=0.0,
        fallback_targets=[{"model": "model-b", "base_url": "https://api-b.example.invalid/v1", "api_key": "sk-b"}],
        transport=httpx.MockTransport(handler),
    )
    res = client.chat([{"role": "user", "content": "x"}])
    assert res["content"] == "from-b"
    assert seen == [
        ("api-a.example.invalid", "model-a", "Bearer sk-a"),
        ("api-b.example.invalid", "model-b", "Bearer sk-b"),
    ]

    seen.clear()
    events = []

    def stream_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read())
        host = request.url.host
        seen.append((host, body["model"], request.headers.get("authorization", "")))
        if host == "api-a.example.invalid":
            return httpx.Response(500, json={"error": {"message": "down"}})
        lines = [
            f'data: {{"model": "{body["model"]}", "choices": [{{"delta": {{"content": "hi"}}, "finish_reason": null}}]}}',
            f'data: {{"model": "{body["model"]}", "choices": [{{"delta": {{}}, "finish_reason": "stop"}}]}}',
            "data: [DONE]",
        ]
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              content=("\n\n".join(lines) + "\n\n").encode())

    client2 = LLMClient(
        "https://api-a.example.invalid/v1", "sk-a", "model-a",
        max_retries=0, backoff_seconds=0.0,
        fallback_targets=[{"model": "model-b", "base_url": "https://api-b.example.invalid/v1", "api_key": "sk-b"}],
        transport=httpx.MockTransport(stream_handler),
    )
    for kind, data in client2.chat_stream([{"role": "user", "content": "x"}]):
        events.append((kind, data))
    assert any(k == "text" and d == "hi" for k, d in events)
    assert seen == [
        ("api-a.example.invalid", "model-a", "Bearer sk-a"),
        ("api-b.example.invalid", "model-b", "Bearer sk-b"),
    ]


def test_multi_provider_compaction_client_uses_model_target_platform(app):
    from app.services.draft_agent import _compaction_client

    target = {"model": "model-b", "base_url": "https://api-b.example.invalid/v1", "api_key": "sk-b",
              "context_tokens": 64000}
    llm = LLMClient(
        "https://api-a.example.invalid/v1", "sk-a", "model-a",
        model_targets={"mdl_b1": target},
        fallback_targets=[{"model": "model-b", "base_url": "https://api-b.example.invalid/v1", "api_key": "sk-b"}],
        extra_body={"enable_thinking": True},
    )
    same = _compaction_client(llm, None)
    assert same.model == "model-a" and same.base_url == llm.base_url
    assert same.model_candidates() == ["model-a", "model-b"]
    cheap = _compaction_client(llm, "mdl_b1")
    assert cheap.model == "model-b" and cheap.base_url == "https://api-b.example.invalid/v1"
    assert cheap.api_key == "sk-b"
    assert cheap.model_candidates() == ["model-b", "model-a"]
    assert cheap.extra_body.get("enable_thinking") is False
    assert cheap._candidate_specs[1]["base_url"] == llm.base_url
    legacy = LLMClient("https://api-a.example.invalid/v1", "sk-a", "model-a", fallback_models=["model-b"])
    legacy_cheap = _compaction_client(legacy, "cheap-model")
    assert legacy_cheap.model == "cheap-model" and legacy_cheap.base_url == legacy.base_url
    assert legacy_cheap.model_candidates() == ["cheap-model", "model-a", "model-b"]


def test_multi_provider_config_upgrade_and_default_switch(client, h_admin1, app):
    configure_agent(client, h_admin1, model="legacy-model")
    data = client.get("/api/v1/me/agent-config", headers=h_admin1).json()
    assert data["usage_ready"] is True and data["providers"][0]["has_api_key"] is True

    r = _put_multi(client, h_admin1, providers=_providers_payload())
    assert r.status_code == 200, r.text
    data = r.json()
    assert [p["id"] for p in data["providers"]] == ["prv_a", "prv_b"]
    assert data["usage_ready"] is True
    payload = _providers_payload()
    payload.append({"id": "prv_c", "name": "平台 C", "base_url": "https://api-c.example.invalid/v1", "api_key": "sk-c-000",
                    "models": [{"id": "mdl_c1", "model": "model-c", "context_tokens": 8000}]})
    r = _put_multi(client, h_admin1, providers=payload, purposes={"default_model_id": "mdl_c1"})
    assert r.status_code == 200, r.text
    assert r.json()["model"] == "model-c" and r.json()["base_url"] == "https://api-c.example.invalid/v1"
    assert r.json()["context_tokens"] == 8000
    # 不传 base_url/model/context_tokens 也能用平台默认模型通过旧必填 schema
    r = client.put("/api/v1/me/agent-config", headers=h_admin1, json={
        "base_url": "https://api-c.example.invalid/v1", "model": "model-c", "system_prompt": "规则",
        "providers": payload, "purposes": {"default_model_id": "mdl_c1"},
    })
    assert r.status_code == 200, r.text


def test_multi_provider_connection_test_uses_saved_provider(client, h_admin1, app, monkeypatch):
    r = _put_multi(client, h_admin1, providers=_providers_payload())
    assert r.status_code == 200, r.text
    seen: list[tuple[str, str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read())
        seen.append((request.url.host, body["model"], request.headers.get("authorization", "")))
        return httpx.Response(200, json={
            "id": "chatcmpl-test", "object": "chat.completion", "model": body["model"],
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "OK"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })

    monkeypatch.setattr(app.state, "llm_transport", httpx.MockTransport(handler), raising=False)
    res = client.post(
        "/api/v1/me/agent-config/test", headers=h_admin1,
        json={"provider_id": "prv_b", "model": "model-b"},
    )
    assert res.status_code == 200 and res.json()["ok"] is True
    assert seen == [("api-b.example.invalid", "model-b", "Bearer sk-b-987654")]
    h_member1 = login(client, "member1@test.local")
    configure_agent(client, h_member1, model="demo-only-model")
    seen.clear()
    res = client.post(
        "/api/v1/me/agent-config/test", headers=h_member1,
        json={"provider_id": "legacy-primary", "model": "demo-only-model"},
    )
    assert res.status_code == 200 and res.json()["ok"] is True
    assert seen == [("api.example.invalid", "demo-only-model", "Bearer demo-only")]
