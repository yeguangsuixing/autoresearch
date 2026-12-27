"""后台调度（sim_agent）超时可配置：接口回显/校验与调用超时解析。"""

import pytest

from app.core.config import Settings
from app.models import AgentConfig
from app.services import agent, llm_config


def _payload(**overrides):
    payload = {
        "base_url": "https://api.example.invalid/v1",
        "model": "orbit-demo",
        "api_key": "demo-only",
        "system_prompt": "你是测试公共规则。",
        "context_tokens": 32000,
    }
    payload.update(overrides)
    return payload


def test_agent_config_sim_timeout_roundtrip(client, h_admin1):
    r = client.put("/api/v1/me/agent-config", headers=h_admin1, json=_payload(sim_timeout_seconds=120))
    assert r.status_code == 200, r.text
    assert r.json()["sim_timeout_seconds"] == 120.0
    data = client.get("/api/v1/me/agent-config", headers=h_admin1).json()
    assert data["sim_timeout_seconds"] == 120.0


def test_agent_config_sim_timeout_rejects_out_of_range(client, h_admin1):
    r = client.put("/api/v1/me/agent-config", headers=h_admin1, json=_payload(sim_timeout_seconds=700))
    assert r.status_code == 422
    assert "后台调度调用超时" in r.json()["detail"]
    r = client.put("/api/v1/me/agent-config", headers=h_admin1, json=_payload(sim_timeout_seconds=1))
    assert r.status_code == 422


def test_agent_config_sim_timeout_defaults_to_platform_value(client, h_member1):
    data = client.get("/api/v1/me/agent-config", headers=h_member1).json()
    assert data["sim_timeout_seconds"] == 20.0


@pytest.fixture
def sim_settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'sim_timeout.db'}",
        seed_demo=False,
        sim_autostart=False,
        jwt_secret="test-secret-key-for-jwt-signing-0123456789",
        fernet_secret="test-fernet-secret-0123456789",
        frontend_dist=str(tmp_path / "no-dist"),
        workspace_dir=str(tmp_path / "workspaces"),
        llm_agents_enabled=True,
        llm_timeout_seconds=45.0,
        llm_sim_timeout_seconds=20.0,
    )


def _sim_cfg(**overrides):
    values = {
        "user_id": 1,
        "base_url": "https://api.example.invalid/v1",
        "model": "orbit-demo",
        "api_key_enc": "encrypted-key",
        "system_prompt": "规则",
        "context_tokens": 32000,
        "timeout_seconds": 180.0,
    }
    values.update(overrides)
    return AgentConfig(**values)


def _capture_sim_client(monkeypatch, cfg):
    captured = {}

    monkeypatch.setattr(llm_config, "_cfg", lambda db, user_id: cfg)

    def fake_build(settings, cfg, opts, transport=None, *, timeout=None, max_retries=None, role=None):
        captured["timeout"] = timeout
        captured["max_retries"] = max_retries
        return object()

    monkeypatch.setattr(llm_config, "_build_client", fake_build)
    return captured


def test_sim_agent_uses_configured_sim_timeout(monkeypatch, sim_settings):
    captured = _capture_sim_client(monkeypatch, _sim_cfg(sim_timeout_seconds=120.0))
    client, _, opts = agent.sim_agent(sim_settings, None, 1)
    assert client is not None
    assert opts["sim_timeout_seconds"] == 120.0
    assert captured == {"timeout": 120.0, "max_retries": 0}


def test_sim_agent_falls_back_to_platform_default(monkeypatch, sim_settings):
    captured = _capture_sim_client(monkeypatch, _sim_cfg(sim_timeout_seconds=None))
    agent.sim_agent(sim_settings, None, 1)
    assert captured["timeout"] == 20.0


def test_sim_agent_honors_single_request_timeout_when_lower(monkeypatch, sim_settings):
    captured = _capture_sim_client(monkeypatch, _sim_cfg(timeout_seconds=30.0, sim_timeout_seconds=60.0))
    agent.sim_agent(sim_settings, None, 1)
    assert captured["timeout"] == 30.0


def test_sim_agent_clamps_sim_timeout_to_600(monkeypatch, sim_settings):
    captured = _capture_sim_client(monkeypatch, _sim_cfg(timeout_seconds=900.0, sim_timeout_seconds=900.0))
    agent.sim_agent(sim_settings, None, 1)
    assert captured["timeout"] == 600.0