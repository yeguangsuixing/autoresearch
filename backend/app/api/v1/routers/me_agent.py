"""个人 Agent 配置、提示词模板、网页工具与用量（/me/agent-config、/me/prompts*、/me/web-tools、/me/usage）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.core.security import (
    decrypt_secret,
    encrypt_secret,
    mask_secret,
)
from app.models import (
    AgentConfig,
    AuditLog,
    User,
)
from app.services import prompts

router = APIRouter()


class AgentConfigBody(BaseModel):
    base_url: str
    model: str
    api_key: str | None = None
    system_prompt: str
    # 深度思考开关：default / on / off（不填保持原值）
    thinking_mode: str | None = None
    # 训练工程目录（只读参考；不填保持原值，空字符串表示清空）
    workspace_root: str | None = None
    # 模型上下文窗口（tokens）必须由用户填写，不使用隐藏默认值
    context_tokens: int | None = None
    # 摘要/压缩专用模型（不填保持原值；空字符串表示清空，回退主模型）
    compact_model: str | None = None
    # 备用模型（逗号分隔；不填保持原值；空字符串表示清空，不降级）
    fallback_models: str | None = None
    # 多模型路由：single / by_role / cost_first（不填保持原值）
    routing_mode: str | None = None
    # 按 Agent 角色配置的模型：{role: model}（不填保持原值；空对象表示清空）
    role_models: Any = None
    # 多平台多模型：平台列表（含各平台下的模型与可选 API Key），首次保存后以它为准
    providers: list[dict[str, Any]] | None = None
    # 模型用途：default_model_id / compact_model_id / fallback_model_ids
    purposes: dict[str, Any] | None = None
    # 多模型路由：routing_mode + routes（role -> 模型 ID）
    routing: dict[str, Any] | None = None
    # 可选调用参数（不填时用默认值，保存后回显）
    compact_ratio: float | None = None
    compact_keep_messages: int | None = None
    temperature: float | None = None
    max_output_tokens: int | None = None
    timeout_seconds: float | None = None
    sim_timeout_seconds: float | None = None
    max_retries: int | None = None
    max_tool_rounds: int | None = None


AGENT_OPTION_RANGES = {
    "compact_ratio": ("自动压缩触发比例", 0.3, 0.95),
    "compact_keep_messages": ("压缩后保留最近消息条数", 2, 100),
    "temperature": ("温度 temperature", 0.0, 2.0),
    "max_output_tokens": ("最大输出 tokens", 128, 65536),
    "timeout_seconds": ("单次请求超时（秒）", 5.0, 600.0),
    "sim_timeout_seconds": ("后台调度调用超时（秒）", 5.0, 600.0),
    "max_retries": ("失败重试次数", 0, 5),
    "max_tool_rounds": ("工具调用轮次上限（0 表示不限制）", 0, 200),
}


class AgentTestBody(BaseModel):
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    thinking_mode: str | None = None
    # 使用已保存平台的端点/Key 测试该平台下的某个模型（Key 留空时按平台 ID 取已保存密钥）
    provider_id: str | None = None
    # 跳过该次连接测试的 HTTPS 证书校验（仅用于用户信任的自签名/内网平台）
    skip_tls_verify: bool | None = None


class PromptsBody(BaseModel):
    templates: list[str] | None = None
    role: int | None = None
    content: str | None = None


class PreviewBody(BaseModel):
    role: int = 0
    template: str | None = None
    system_prompt: str | None = None


# ---------- personal agent config & prompts ----------


@router.get("/me/agent-config")
def get_agent_config(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import agent as agent_svc

    cfg = db.scalar(select(AgentConfig).where(AgentConfig.user_id == user.id))
    templates = prompts.get_templates(db, user.id)
    db.commit()
    from app.services import model_catalog as mc

    opts = agent_svc.resolve_options(cfg, request.app.state.settings)
    if cfg is not None and mc.has_multi_models(cfg):
        compact_display = mc.compact_model_display(cfg, opts)
    else:
        compact_display = opts.get("compact_model")
    option_fields = {
        "compact_model": compact_display,
        "fallback_models": ", ".join(opts.get("fallback_models") or []),
        "routing_mode": opts.get("routing_mode") or "single",
        "role_models": opts.get("role_models") or {},
        "compact_ratio": opts["compact_ratio"],
        "compact_keep_messages": opts["compact_keep_messages"],
        "temperature": opts["temperature"],
        "max_output_tokens": opts["max_output_tokens"],
        "timeout_seconds": opts["timeout_seconds"],
        "sim_timeout_seconds": opts["sim_timeout_seconds"],
        "max_retries": opts["max_retries"],
        "max_tool_rounds": opts["max_tool_rounds"],
    }
    if not cfg:
        return {
            "configured": False, "base_url": "", "model": "", "has_api_key": False, "api_key_masked": "",
            "system_prompt": prompts.SHARED_RULE, "roles": prompts.ROLES, "templates": templates,
            "defaults": prompts.DEFAULTS, "shared_rule": prompts.SHARED_RULE,
            "thinking_mode": "default", "workspace_root": "",
            "context_tokens": None, "context_ready": False, "usage_ready": False,
            "providers": [], "purposes": {"default_model_id": None, "compact_model_id": None, "fallback_model_ids": []},
            "routing": {"routing_mode": "single", "routes": {}},
            **option_fields,
        }
    key = decrypt_secret(cfg.api_key_enc, request.app.state.settings.fernet_secret) if cfg.api_key_enc else ""
    has_key = bool(cfg.api_key_enc)
    missing = agent_svc.missing_config_detail(cfg, opts)
    model_dto = mc.providers_dto(cfg, request.app.state.settings)
    return {
        "configured": True, "base_url": cfg.base_url, "model": cfg.model,
        "has_api_key": has_key, "api_key_masked": mask_secret(key) if key else "",
        "system_prompt": prompts.system_rule(db, user.id),
        "roles": prompts.ROLES, "templates": templates, "defaults": prompts.DEFAULTS, "shared_rule": prompts.SHARED_RULE,
        "thinking_mode": agent_svc.thinking_mode_of(cfg),
        "workspace_root": cfg.workspace_root or "",
        "context_tokens": cfg.context_tokens,
        "context_ready": bool(cfg.context_tokens and cfg.context_tokens >= 1024),
        "usage_ready": not missing, **option_fields, **model_dto,
    }


@router.get("/me/web-tools")
def get_web_tools(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """当前用户的网络搜索 / 内网搜索 / 网页抓取工具状态（不返回任何 API Key 或内网站点凭据值）。

    公网 provider 由部署环境变量配置；内网站点按当前用户启用（enabled）的 IntranetSite 动态包含 intranet_search / web_fetch。
    """
    from app.services import web_search as web_search_svc

    settings = request.app.state.settings
    sites = web_search_svc.intranet_sites_for_user(db, user.id)
    return web_search_svc.get_web_tools_config(
        settings, sites, getattr(settings, "fernet_secret", None), db=db,
    )


@router.put("/me/agent-config")
def put_agent_config(body: AgentConfigBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import agent as agent_svc

    settings = request.app.state.settings
    base_url = agent_svc.validate_base_url(body.base_url)
    if not body.model.strip() or not body.system_prompt.strip():
        raise HTTPException(status_code=422, detail="模型名称与公共 System Prompt 不能为空")
    if body.thinking_mode is not None and body.thinking_mode not in ("default", "on", "off"):
        raise HTTPException(status_code=422, detail="思考模式取值应为 default / on / off")
    workspace_root: str | None = None
    if body.workspace_root is not None:
        try:
            workspace_root = agent_svc.normalize_workspace_root(body.workspace_root)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    compact_model: str | None = None
    if body.compact_model is not None:
        compact_model = body.compact_model.strip()
        if len(compact_model) > 200:
            raise HTTPException(status_code=422, detail="摘要模型名称不能超过 200 个字符")
        compact_model = compact_model or None
    fallback_raw: str | None = None
    if body.fallback_models is not None:
        fallback_raw = body.fallback_models
        for part in str(fallback_raw).replace("，", ",").replace(";", ",").replace("；", ",").replace("\n", ",").split(","):
            if len(part.strip()) > 160:
                raise HTTPException(status_code=422, detail="备用模型名称不能超过 160 个字符")
    routing_mode: str | None = None
    if body.routing_mode is not None:
        routing_mode = str(body.routing_mode).strip().lower() or "single"
        if routing_mode not in agent_svc.ROUTING_MODES:
            raise HTTPException(status_code=422, detail="模型路由模式取值应为 single / by_role / cost_first")
    role_models: dict | None = None
    if body.role_models is not None:
        raw_roles = body.role_models
        if isinstance(raw_roles, str):
            try:
                raw_roles = json.loads(raw_roles) if raw_roles.strip() else {}
            except Exception:  # noqa: BLE001
                raise HTTPException(status_code=422, detail="按角色模型需为对象")
        if not isinstance(raw_roles, dict):
            raise HTTPException(status_code=422, detail="按角色模型需为对象")
        unknown_roles = [str(k) for k in raw_roles if str(k) not in agent_svc.AGENT_ROLE_KEYS]
        if unknown_roles:
            raise HTTPException(status_code=422, detail="未知的 Agent 角色：" + "、".join(unknown_roles))
        for value in raw_roles.values():
            if value is not None and len(str(value).strip()) > 160:
                raise HTTPException(status_code=422, detail="角色模型名称不能超过 160 个字符")
        role_models = agent_svc.normalize_role_models(raw_roles)
    cfg = db.scalar(select(AgentConfig).where(AgentConfig.user_id == user.id))
    key_value = (body.api_key or "").strip()
    if cfg is None and not key_value and body.providers is None:
        raise HTTPException(status_code=422, detail="首次配置需要提供 API Key（离线演示可用 demo-only）")
    context_tokens = body.context_tokens if body.context_tokens is not None else (cfg.context_tokens if cfg is not None else None)
    if context_tokens is None and body.providers is not None:
        default_id = body.purposes.get("default_model_id") if isinstance(body.purposes, dict) else None
        picked = None
        for prov in body.providers or []:
            if not isinstance(prov, dict):
                continue
            for item in prov.get("models") or []:
                if isinstance(item, dict) and (default_id is None or item.get("id") == default_id):
                    picked = item.get("context_tokens")
                    break
            if picked is not None:
                break
        if picked is not None:
            context_tokens = picked
    if context_tokens is None:
        raise HTTPException(status_code=422, detail="请填写模型上下文窗口（tokens），例如 32000 / 64000 / 128000")
    if context_tokens < 1024 or context_tokens > 10_000_000:
        raise HTTPException(status_code=422, detail="模型上下文窗口需在 1024–10000000 tokens 之间")
    defaults = agent_svc.option_defaults(settings)
    resolved: dict = {}
    for field, (label, lo, hi) in AGENT_OPTION_RANGES.items():
        val = getattr(body, field)
        if val is None and cfg is not None:
            val = getattr(cfg, field)
        if val is None:
            val = defaults[field]
        val = int(val) if field in ("compact_keep_messages", "max_retries", "max_tool_rounds") else float(val)
        if val < lo or val > hi:
            raise HTTPException(status_code=422, detail=f"{label}需在 {lo}–{hi} 之间")
        resolved[field] = val
    if cfg is None:
        cfg = AgentConfig(user_id=user.id, base_url=base_url, model=body.model.strip(), api_key_enc="", system_prompt=body.system_prompt.strip())
        db.add(cfg)
    else:
        cfg.base_url = base_url
        cfg.model = body.model.strip()
        cfg.system_prompt = body.system_prompt.strip()
    cfg.context_tokens = int(context_tokens)
    for field, val in resolved.items():
        setattr(cfg, field, val)
    if body.thinking_mode is not None:
        cfg.enable_thinking = None if body.thinking_mode == "default" else body.thinking_mode == "on"
    if workspace_root is not None:
        cfg.workspace_root = workspace_root
    if body.compact_model is not None:
        cfg.compact_model = compact_model
    if body.fallback_models is not None:
        parsed_fallbacks = agent_svc.parse_fallback_models(fallback_raw, primary=cfg.model)
        cfg.fallback_models = ", ".join(parsed_fallbacks) or None
    if routing_mode is not None:
        cfg.routing_mode = routing_mode
    if body.role_models is not None:
        cfg.role_models = role_models or None
    if key_value:
        cfg.api_key_enc = encrypt_secret(key_value, settings.fernet_secret)
    if body.providers is not None:
        from app.services import model_catalog as mc

        try:
            providers_norm = mc.prepare_providers_for_save(body.providers, cfg, settings)
            purposes_norm = mc.normalize_purposes(body.purposes, providers_norm)
            routing_norm = mc.normalize_routing(
                body.routing, providers_norm,
                legacy_mode=routing_mode or cfg.routing_mode,
                legacy_role_models=role_models if body.role_models is not None else cfg.role_models,
            )
            mc.apply_legacy_sync(cfg, providers_norm, purposes_norm, routing_norm)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    prompts.get_templates(db, user.id)
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="agent.config.save", detail={"model": cfg.model, "base_url": cfg.base_url, "context_tokens": cfg.context_tokens}))
    db.commit()
    return get_agent_config(request, user, db)


@router.get("/me/agent-presets")
def agent_presets(user: User = Depends(get_current_user)):
    from app.providers.presets import PRESETS

    return {"presets": PRESETS}


@router.post("/me/agent-config/test")
def test_agent_config(
    request: Request,
    body: AgentTestBody | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.services import agent as agent_svc

    payload = body or AgentTestBody()
    if payload.thinking_mode is not None and payload.thinking_mode not in ("default", "on", "off"):
        raise HTTPException(status_code=422, detail="思考模式取值应为 default / on / off")
    return agent_svc.test_connection(
        db,
        user,
        request.app.state.settings,
        base_url=payload.base_url,
        model=payload.model,
        api_key=payload.api_key,
        thinking_mode=payload.thinking_mode,
        transport=getattr(request.app.state, "llm_transport", None),
        provider_id=payload.provider_id,
        skip_tls_verify=payload.skip_tls_verify,
    )


@router.get("/me/prompts")
def get_prompts(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    templates = prompts.get_templates(db, user.id)
    db.commit()
    return {"roles": prompts.ROLES, "templates": templates, "defaults": prompts.DEFAULTS, "shared_rule": prompts.SHARED_RULE}


@router.put("/me/prompts")
def put_prompts(body: PromptsBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    templates = prompts.get_templates(db, user.id)
    if body.role is not None:
        if body.role < 0 or body.role >= len(prompts.ROLES) or body.content is None:
            raise HTTPException(status_code=422, detail="场景编号或内容不合法")
        templates[body.role] = body.content
        new_templates = templates
    elif body.templates is not None:
        new_templates = body.templates
    else:
        raise HTTPException(status_code=422, detail="需提供 templates 或 role/content")
    try:
        saved = prompts.save_templates(db, user.id, new_templates)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    db.commit()
    return {"roles": prompts.ROLES, "templates": saved, "defaults": prompts.DEFAULTS}


@router.post("/me/prompts/{role}/reset")
def reset_prompt(role: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if role < 0 or role >= len(prompts.ROLES):
        raise HTTPException(status_code=422, detail="场景编号不合法")
    saved = prompts.reset_role(db, user.id, role)
    db.commit()
    return {"roles": prompts.ROLES, "templates": saved, "defaults": prompts.DEFAULTS}


@router.post("/me/prompts/preview")
def preview_prompt(body: PreviewBody, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if body.role < 0 or body.role >= len(prompts.ROLES):
        raise HTTPException(status_code=422, detail="场景编号不合法")
    return prompts.preview_prompt(db, user.id, body.role, body.system_prompt, body.template)


# ---------- evolution proposals（RSI P1/P2/P3：自进化提案与补丁验证） ----------


@router.get("/me/usage")
def me_usage_stats(
    scope_type: str | None = None,
    scope_id: int | None = None,
    kind: str | None = None,
    model: str | None = None,
    goal_id: int | None = None,
    project_id: int | None = None,
    since: str | None = None,
    until: str | None = None,
    group_by: str | None = None,
    time_bucket: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """当前用户自己的 LLM token 用量与成本统计（多维度过滤与分组）。"""
    from datetime import datetime as dt

    from app.services import usage_ledger

    since_dt = dt.fromisoformat(since) if since else None
    until_dt = dt.fromisoformat(until) if until else None
    group_dims = [g.strip() for g in (group_by or "").split(",") if g.strip()]
    return usage_ledger.aggregate_usage(
        db, user_id=user.id, scope_type=scope_type, scope_id=scope_id,
        kind=kind, model=model, goal_id=goal_id, project_id=project_id,
        since=since_dt, until=until_dt, group_by=group_dims, time_bucket=time_bucket,
    )
