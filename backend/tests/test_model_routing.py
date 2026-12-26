"""多模型路由（按 Agent 角色配置模型 / 成本最优选择）。"""

from types import SimpleNamespace

from sqlalchemy import select

from app.models import AgentConfig, User
from app.services import agent as agent_svc
from tests.conftest import configure_agent


def _cfg(**overrides):
    base = dict(
        base_url="https://api.example.invalid/v1", model="primary-model", api_key_enc="", context_tokens=32000,
        compact_model=None, compact_ratio=None, compact_keep_messages=None, temperature=None,
        max_output_tokens=None, timeout_seconds=None, sim_timeout_seconds=None, max_retries=None,
        max_tool_rounds=None, fallback_models=None, routing_mode=None, role_models=None,
        enable_thinking=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _opts(**overrides):
    base = {
        "timeout_seconds": 45.0, "max_retries": 1, "fallback_models": [], "routing_mode": "single",
        "role_models": {}, "compact_model": None,
    }
    base.update(overrides)
    return base


def test_normalize_role_models_keeps_known_roles_only():
    assert agent_svc.normalize_role_models(None) == {}
    assert agent_svc.normalize_role_models("") == {}
    assert agent_svc.normalize_role_models('{"director": "deepseek-chat"}') == {"director": "deepseek-chat"}
    assert agent_svc.normalize_role_models({
        "director": "  deepseek-chat ", "unknown": "x", "draft": "", "coordinator": None,
    }) == {"director": "deepseek-chat"}
    assert agent_svc.normalize_role_models("not-json") == {}
    assert agent_svc.normalize_role_models(["x"]) == {}


def test_normalize_routing_mode():
    assert agent_svc.normalize_routing_mode(None) == "single"
    assert agent_svc.normalize_routing_mode("BY_ROLE") == "by_role"
    assert agent_svc.normalize_routing_mode("cost_first") == "cost_first"
    assert agent_svc.normalize_routing_mode("bogus") == "single"


def test_resolve_role_model_single_and_by_role():
    cfg = _cfg()
    role_models = {"director": "deepseek-chat", "coordinator": "qwen-plus"}
    opts = _opts(routing_mode="single", role_models=role_models)
    assert agent_svc.resolve_role_model(cfg, opts, "director") == "primary-model"

    opts = _opts(routing_mode="by_role", role_models=role_models)
    assert agent_svc.resolve_role_model(cfg, opts, "director") == "deepseek-chat"
    assert agent_svc.resolve_role_model(cfg, opts, "coordinator") == "qwen-plus"
    # 未配置的角色回退主模型
    assert agent_svc.resolve_role_model(cfg, opts, "draft") == "primary-model"
    assert agent_svc.resolve_role_model(cfg, opts, None) == "primary-model"


def test_resolve_role_model_cost_first_picks_cheapest_candidate():
    cfg = _cfg(model="claude-opus-4")  # 15 + 75 = 90
    opts = _opts(
        routing_mode="cost_first",
        fallback_models=["deepseek-chat"],  # 0.27 + 1.10 = 1.37
        role_models={"draft": "qwen-turbo", "director": "gpt-4o"},  # qwen-turbo 0.25；gpt-4o 12.5
    )
    assert agent_svc.model_candidates_for(cfg, opts) == [
        "claude-opus-4", "deepseek-chat", "qwen-turbo", "gpt-4o",
    ]
    assert agent_svc.resolve_role_model(cfg, opts, "director") == "qwen-turbo"
    assert agent_svc.resolve_role_model(cfg, opts, None) == "qwen-turbo"

    # 只有主模型时选主模型
    cfg2 = _cfg(model="qwen-plus")
    assert agent_svc.resolve_role_model(cfg2, _opts(routing_mode="cost_first"), "draft") == "qwen-plus"

    # 未知模型按 default 定价（2.0），不会比已知的便宜模型更优
    cfg3 = _cfg(model="my-private-model")
    opts3 = _opts(routing_mode="cost_first", fallback_models=["glm-4-flash"])  # 0.2
    assert agent_svc.resolve_role_model(cfg3, opts3) == "glm-4-flash"


def test_build_client_uses_role_model_and_fallback():
    settings = SimpleNamespace(
        fernet_secret="k", llm_retry_backoff_seconds=0.0, llm_timeout_seconds=45.0, llm_max_retries=1,
    )
    cfg = _cfg(model="primary-model", routing_mode="by_role", role_models={"director": "deepseek-chat"})
    opts = _opts(routing_mode="by_role", role_models={"director": "deepseek-chat"})
    client = agent_svc._build_client(settings, cfg, opts, role="director")
    assert client.model == "deepseek-chat"
    assert client.model_candidates() == ["deepseek-chat", "primary-model"]

    client2 = agent_svc._build_client(settings, cfg, opts, role="coordinator")
    assert client2.model == "primary-model"
    assert client2.fallback_models == ["primary-model"]


def test_agent_config_api_roundtrip_routing(client, h_admin1, app):
    data = configure_agent(
        client, h_admin1, model="orbit-demo",
        routing_mode="by_role",
        role_models={"director": "deepseek-chat", "coordinator": "qwen-plus"},
    )
    assert data["routing_mode"] == "by_role"
    assert data["role_models"] == {"director": "deepseek-chat", "coordinator": "qwen-plus"}

    got = client.get("/api/v1/me/agent-config", headers=h_admin1).json()
    assert got["routing_mode"] == "by_role"
    assert got["role_models"]["director"] == "deepseek-chat"

    # 不传路由字段时保持原值
    data2 = configure_agent(client, h_admin1, model="orbit-demo")
    assert data2["routing_mode"] == "by_role"
    assert data2["role_models"] == {"director": "deepseek-chat", "coordinator": "qwen-plus"}

    # 切换到 cost_first 并清空角色模型
    data3 = configure_agent(client, h_admin1, model="orbit-demo", routing_mode="cost_first", role_models={})
    assert data3["routing_mode"] == "cost_first"
    assert data3["role_models"] == {}

    # 非法取值
    r = client.put("/api/v1/me/agent-config", headers=h_admin1, json={
        "base_url": "https://api.example.invalid/v1", "model": "orbit-demo", "system_prompt": "x",
        "context_tokens": 32000, "routing_mode": "bogus",
    })
    assert r.status_code == 422
    r = client.put("/api/v1/me/agent-config", headers=h_admin1, json={
        "base_url": "https://api.example.invalid/v1", "model": "orbit-demo", "system_prompt": "x",
        "context_tokens": 32000, "role_models": {"not-a-role": "m"},
    })
    assert r.status_code == 422
    r = client.put("/api/v1/me/agent-config", headers=h_admin1, json={
        "base_url": "https://api.example.invalid/v1", "model": "orbit-demo", "system_prompt": "x",
        "context_tokens": 32000, "role_models": {"director": "m" * 161},
    })
    assert r.status_code == 422


def test_build_client_from_saved_config_uses_role_and_cost(client, h_admin1, app):
    configure_agent(
        client, h_admin1, model="claude-opus-4", routing_mode="cost_first",
        fallback_models="deepseek-chat", role_models={"draft": "qwen-turbo"},
    )
    with app.state.session_factory() as db:
        user = db.scalar(select(User).where(User.email == "admin1@test.local"))
        cfg = db.scalar(select(AgentConfig).where(AgentConfig.user_id == user.id))
        opts = agent_svc.resolve_options(cfg, app.state.settings)
        assert opts["routing_mode"] == "cost_first"
        assert opts["role_models"] == {"draft": "qwen-turbo"}
        built = agent_svc._build_client(app.state.settings, cfg, opts, role="coordinator")
        assert built.model == "qwen-turbo"  # 候选池中最便宜
        assert "claude-opus-4" in built.fallback_models
