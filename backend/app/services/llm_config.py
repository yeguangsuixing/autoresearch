"""LLM 客户端、配置、模型路由与上下文预算层（从 agent.py 拆出）。

集中放置个人 Agent 配置解析（凭据 / 路由 / 选项 / 预算）、LLMClient 构建、
上下文预算校验，以及文本 / JSON 调用的公共封装与连通性测试。
``agent.py`` 重新导出本模块的全部名称，保持 ``agent._cfg`` 等既有访问方式兼容。
"""

import ipaddress
import json
import re
import time
from urllib.parse import urlparse

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import decrypt_secret
from app.models import AgentConfig, AuditLog, User
from app.providers.llm import (
    LLMClient,
    LLMError,
    content_text,
    disable_thinking_body,
    is_context_length_error,
    thinking_extra,
)

# 内网主机名后缀：允许对这些主机使用 http://（局域网部署、Docker 网络等）
PRIVATE_HOST_SUFFIXES = (".local", ".lan", ".internal", ".home", ".localdomain", ".intranet", ".corp")


def _is_local_or_private_host(host: str) -> bool:
    """判断主机是否属于本机 / 局域网 / 保留网段（这些地址允许用 http://）。

    - IP：回环、私有网段（10/8、172.16/12、192.168/16 等）、链路本地及任何非公网保留地址
    - 主机名：localhost、单标签名（Docker 服务名如 ollama、host.docker.internal）或内网后缀
    """
    host = (host or "").strip("[]").lower()
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "." not in host or host.endswith(PRIVATE_HOST_SUFFIXES)
    return ip.is_loopback or ip.is_private or ip.is_link_local or not ip.is_global


def validate_base_url(base_url: str) -> str:
    base_url = (base_url or "").strip()
    try:
        u = urlparse(base_url)
        host = (u.hostname or "").lower()
    except Exception:
        u, host = None, ""
    if u is None or u.scheme not in ("http", "https") or not host:
        raise HTTPException(
            status_code=422,
            detail="API 端点格式不正确，请填写完整地址，例如 https://api.siliconflow.cn/v1 或 http://192.168.1.10:11434/v1",
        )
    if u.username or u.password:
        raise HTTPException(status_code=422, detail="API 端点不能包含用户名或密码，凭据请填到 API Key 一栏")
    if u.query or u.fragment:
        raise HTTPException(status_code=422, detail="API 端点不能包含 ? 参数或 # 片段，请只填写到 /v1 这类版本路径为止")
    if u.scheme == "http" and not _is_local_or_private_host(host):
        raise HTTPException(
            status_code=422,
            detail="公网地址请使用 https://；http:// 仅允许本机或局域网地址（如 127.0.0.1、192.168.x.x、10.x.x.x、主机名）",
        )
    return base_url


def provider_name(base_url: str) -> str:
    try:
        return urlparse(base_url).hostname or ""
    except Exception:
        return ""


def _cfg(db: Session, user_id: int) -> AgentConfig | None:
    return db.scalar(select(AgentConfig).where(AgentConfig.user_id == user_id))


def resolve_credentials(db: Session, user: User, settings, *, base_url=None, model=None, api_key=None) -> tuple[str, str, str]:
    cfg = _cfg(db, user.id)
    url = (base_url or (cfg.base_url if cfg else "")).strip()
    mdl = (model or (cfg.model if cfg else "")).strip()
    key = (api_key or "").strip()
    if not key and cfg and cfg.api_key_enc:
        key = decrypt_secret(cfg.api_key_enc, settings.fernet_secret)
    if not url or not mdl or not key:
        raise HTTPException(status_code=422, detail="请先填写 API 端点、模型名称与 API Key")
    return validate_base_url(url), mdl, key


def make_client(
    settings,
    base_url: str,
    api_key: str,
    model: str,
    transport=None,
    *,
    timeout: float | None = None,
    max_retries: int | None = None,
    fallback_models: list[str] | None = None,
) -> LLMClient:
    return LLMClient(
        base_url,
        api_key,
        model,
        timeout=settings.llm_timeout_seconds if timeout is None else timeout,
        max_retries=settings.llm_max_retries if max_retries is None else max_retries,
        backoff_seconds=settings.llm_retry_backoff_seconds,
        transport=transport,
        fallback_models=fallback_models or None,
    )


# Agent 角色（多模型路由按角色选模型）；key 与用量账本的 scope_type 对齐
AGENT_ROUTING_ROLES = (
    ("coordinator", "协调者"),
    ("director", "模型训练专家"),
    ("draft", "项目对话"),
    ("experiment_agent", "执行者"),
    ("subagent", "子 Agent"),
    ("compaction", "上下文压缩"),
    ("dispatch", "派发 / 规划"),
)
AGENT_ROLE_KEYS = tuple(k for k, _ in AGENT_ROUTING_ROLES)
ROUTING_MODES = ("single", "by_role", "cost_first")


def normalize_role_models(value) -> dict[str, str]:
    """归一化按角色配置的模型：只保留已知角色，值为非空模型名（≤160 字符）。"""
    if value is None:
        return {}
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return {}
        try:
            value = json.loads(text)
        except Exception:  # noqa: BLE001
            return {}
    if not isinstance(value, dict):
        return {}
    out: dict[str, str] = {}
    for key, raw in value.items():
        role = str(key or "").strip()
        model = str(raw or "").strip()
        if role in AGENT_ROLE_KEYS and model:
            out[role] = model[:160]
    return out


def normalize_routing_mode(value) -> str:
    mode = str(value or "single").strip().lower() or "single"
    return mode if mode in ROUTING_MODES else "single"


def model_price_summary(model: str) -> dict:
    """按定价表给出模型综合单价（每百万 token 输入+输出），用于成本最优选择。"""
    from app.services import usage_ledger

    pin, pout, key = usage_ledger.pricing_for(model)
    return {
        "model": model, "input_price": pin, "output_price": pout,
        "total_price": round(pin + pout, 6), "pricing_key": key,
    }


def model_candidates_for(cfg, opts: dict) -> list[str]:
    """成本最优路由的候选模型池：主模型 + 备用模型 + 各角色模型（去重保序）。"""
    out: list[str] = []
    items = [getattr(cfg, "model", "") or ""]
    items.extend(opts.get("fallback_models") or [])
    items.extend((opts.get("role_models") or {}).values())
    for item in items:
        name = str(item or "").strip()
        if name and name not in out:
            out.append(name)
    return out


def resolve_role_model(cfg, opts: dict, role: str | None = None) -> str:
    """按路由模式解析某角色实际使用的模型名。

    - single：统一使用主模型；
    - by_role：优先该角色配置的模型，未配置时回退主模型；
    - cost_first：在主模型 + 备用模型 + 角色模型组成的候选池中，按定价表选综合单价最低者
      （同价时优先靠前的候选，主模型排第一）。
    """
    primary = str(getattr(cfg, "model", "") or "").strip()
    catalog = opts.get("model_providers") or []
    if catalog:
        from app.services import model_catalog as mc

        target = mc.resolve_role_target(opts, role)
        if target:
            name = str(target.get("model") or "").strip()
            if name:
                return name
    mode = normalize_routing_mode(opts.get("routing_mode"))
    if mode == "by_role" and role:
        role_model = str((opts.get("role_models") or {}).get(role) or "").strip()
        if role_model:
            return role_model
    if mode == "cost_first":
        candidates = model_candidates_for(cfg, opts)
        if candidates:
            priced = [(model_price_summary(m)["total_price"], idx, m) for idx, m in enumerate(candidates)]
            return min(priced)[2]
    return primary


DEFAULT_OPTIONS = {
    # 摘要/压缩专用模型：None 表示沿用主模型
    "compact_model": None,
    # 备用模型列表：主模型重试耗尽后按顺序降级，空列表表示不降级
    "fallback_models": [],
    # 多模型路由：single / by_role / cost_first
    "routing_mode": "single",
    # 按角色配置的模型：{role: model}
    "role_models": {},
    "compact_ratio": 0.8,
    "compact_keep_messages": 8,
    "temperature": 0.4,
    "max_output_tokens": 1600,
    "timeout_seconds": 45.0,
    "sim_timeout_seconds": 20.0,
    "max_retries": 1,
    # 工具调用轮次上限：0 表示不限制
    "max_tool_rounds": 0,
}


def agent_roles_enabled(settings) -> bool:
    """配置开关：关闭后四处 Agent 角色只走内置模板/模拟（ORBIT_LLM_AGENTS_ENABLED=false）。"""
    return bool(settings is not None and getattr(settings, "llm_agents_enabled", True))


def parse_fallback_models(value, *, primary: str | None = None, limit: int = 5) -> list[str]:
    """解析备用模型列表（逗号 / 中文逗号 / 分号 / 换行分隔），去重并排除主模型，最多 limit 个。"""
    if isinstance(value, (list, tuple)):
        parts = [str(v or "") for v in value]
    else:
        parts = re.split(r"[,，;；\n]+", str(value or ""))
    out: list[str] = []
    primary_name = str(primary or "").strip()
    for part in parts:
        name = part.strip()
        if not name or name == primary_name or name in out:
            continue
        out.append(name[:160])
        if len(out) >= limit:
            break
    return out


def option_defaults(settings) -> dict:
    return {
        "context_tokens": None,
        "compact_model": DEFAULT_OPTIONS["compact_model"],
        "fallback_models": list(DEFAULT_OPTIONS["fallback_models"]),
        "routing_mode": DEFAULT_OPTIONS["routing_mode"],
        "role_models": {},
        "compact_ratio": DEFAULT_OPTIONS["compact_ratio"],
        "compact_keep_messages": DEFAULT_OPTIONS["compact_keep_messages"],
        "temperature": DEFAULT_OPTIONS["temperature"],
        "max_output_tokens": DEFAULT_OPTIONS["max_output_tokens"],
        "timeout_seconds": float(getattr(settings, "llm_timeout_seconds", 45.0) or 45.0),
        "sim_timeout_seconds": float(getattr(settings, "llm_sim_timeout_seconds", 20.0) or 20.0),
        "max_retries": int(getattr(settings, "llm_max_retries", 1) or 0),
        "max_tool_rounds": DEFAULT_OPTIONS["max_tool_rounds"],
    }


def resolve_options(cfg: AgentConfig | None, settings, role: str | None = None) -> dict:
    """把用户 Agent 配置解析为调用参数：高级项未填时取默认值，上下文窗口必须由用户填写。"""
    opts = option_defaults(settings)
    if cfg is None:
        return opts
    if cfg.context_tokens:
        opts["context_tokens"] = int(cfg.context_tokens)
    compact_model = str(getattr(cfg, "compact_model", "") or "").strip()
    opts["compact_model"] = compact_model or None
    opts["fallback_models"] = parse_fallback_models(
        getattr(cfg, "fallback_models", None), primary=str(getattr(cfg, "model", "") or ""),
    )
    opts["routing_mode"] = normalize_routing_mode(getattr(cfg, "routing_mode", None))
    opts["role_models"] = normalize_role_models(getattr(cfg, "role_models", None))
    if cfg.compact_ratio is not None:
        opts["compact_ratio"] = float(cfg.compact_ratio)
    if cfg.compact_keep_messages is not None:
        opts["compact_keep_messages"] = int(cfg.compact_keep_messages)
    if cfg.temperature is not None:
        opts["temperature"] = float(cfg.temperature)
    if cfg.max_output_tokens:
        opts["max_output_tokens"] = int(cfg.max_output_tokens)
    if cfg.timeout_seconds:
        opts["timeout_seconds"] = float(cfg.timeout_seconds)
    if getattr(cfg, "sim_timeout_seconds", None):
        opts["sim_timeout_seconds"] = float(cfg.sim_timeout_seconds)
    if cfg.max_retries is not None:
        opts["max_retries"] = int(cfg.max_retries)
    if getattr(cfg, "max_tool_rounds", None) is not None:
        opts["max_tool_rounds"] = int(cfg.max_tool_rounds)
    try:
        from app.services import model_catalog as mc

        if mc.has_multi_models(cfg):
            mc.apply_options(cfg, opts, role=role)
    except Exception:  # noqa: BLE001 旧配置/损坏数据回退原有解析
        pass
    return opts


def missing_config_detail(cfg: AgentConfig | None, opts: dict) -> str:
    """配置不完整时返回 409 错误文案（AGENT_NOT_CONFIGURED: ...），完整时返回空串。"""
    if not cfg:
        return "AGENT_NOT_CONFIGURED: 请先完成个人 Agent 设置"
    opts = opts or {}
    catalog = opts.get("model_providers") or []
    if catalog:
        from app.services import model_catalog as mc

        stored = mc.normalize_persisted_providers(getattr(cfg, "model_providers", None))
        stored_by_id = {p["id"]: p for p in stored}
        default_id = opts.get("default_model_id")
        default_provider_id = None
        for p in catalog:
            for m in p.get("models") or []:
                if m.get("id") == default_id:
                    default_provider_id = p.get("id")
        if default_provider_id is None:
            return "AGENT_NOT_CONFIGURED: 请在 Agent 设置中配置并选择默认模型"
        if not stored_by_id.get(default_provider_id, {}).get("api_key_enc"):
            return "AGENT_NOT_CONFIGURED: 请先在个人 Agent 设置中填写 API Key"
        if not opts.get("context_tokens") or int(opts["context_tokens"]) < 1024:
            return "AGENT_NOT_CONFIGURED: 请在 Agent 设置中填写模型上下文窗口（tokens）并保存"
        return ""
    if not cfg.base_url or not cfg.model:
        return "AGENT_NOT_CONFIGURED: 请先完成个人 Agent 设置"
    if not cfg.api_key_enc:
        return "AGENT_NOT_CONFIGURED: 请先在个人 Agent 设置中填写 API Key"
    if not opts.get("context_tokens") or int(opts["context_tokens"]) < 1024:
        return "AGENT_NOT_CONFIGURED: 请在 Agent 设置中填写模型上下文窗口（tokens）并保存"
    return ""


def thinking_mode_of(cfg: AgentConfig | None) -> str:
    """深度思考模式：default（不传参数）/ on / off。"""
    val = getattr(cfg, "enable_thinking", None) if cfg is not None else None
    if val is None:
        return "default"
    return "on" if val else "off"


def _thinking_extra(cfg: AgentConfig | None) -> dict | None:
    """兼容入口：Agent 配置的 enable_thinking → 请求体扩展（实现集中在 providers.llm.thinking_extra）。"""
    return thinking_extra(cfg)


def _disable_thinking_body(extra_body: dict | None) -> dict:
    """兼容入口：关闭深度思考的请求体扩展（实现集中在 providers.llm.disable_thinking_body）。"""
    return disable_thinking_body(extra_body)


def _build_client(settings, cfg: AgentConfig, opts: dict, transport=None, *, timeout: float | None = None, max_retries: int | None = None, role: str | None = None) -> LLMClient:
    ctx = {k: v for k, v in (opts or {}).items()
           if k in ("model_providers", "default_model_id", "compact_model_id", "fallback_model_ids", "routes")}
    try:
        from app.services import model_catalog as mc

        targets = mc.build_runtime_targets(cfg, settings, opts, role=role) if mc.has_multi_models(cfg) else None
    except Exception:  # noqa: BLE001
        targets = None
    if targets:
        primary = targets["primary"]
        return LLMClient(
            primary["base_url"],
            primary["api_key"],
            primary["model"],
            timeout=opts["timeout_seconds"] if timeout is None else timeout,
            max_retries=opts["max_retries"] if max_retries is None else max_retries,
            backoff_seconds=settings.llm_retry_backoff_seconds,
            extra_body=thinking_extra(cfg),
            transport=transport,
            fallback_targets=targets.get("fallback_targets") or None,
            model_targets=targets.get("model_targets") or None,
            routing_context=ctx or None,
            verify_tls=not bool(primary.get("skip_tls_verify")),
        )
    api_key = decrypt_secret(cfg.api_key_enc, settings.fernet_secret) if cfg.api_key_enc else ""
    model = resolve_role_model(cfg, opts, role)
    fallback = [cfg.model, *(opts.get("fallback_models") or [])]
    return LLMClient(
        cfg.base_url,
        api_key,
        model,
        timeout=opts["timeout_seconds"] if timeout is None else timeout,
        max_retries=opts["max_retries"] if max_retries is None else max_retries,
        backoff_seconds=settings.llm_retry_backoff_seconds,
        extra_body=thinking_extra(cfg),
        transport=transport,
        fallback_models=[m for m in fallback if m and m != model] or None,
        routing_context=ctx or None,
    )


def require_agent_client(db: Session, user_id: int, settings, transport=None, *, timeout: float | None = None, max_retries: int | None = None, role: str | None = None):
    """交互式路径：开关关闭返回 None；开启但未配置完整（含上下文窗口）抛 409 AGENT_NOT_CONFIGURED。"""
    if not agent_roles_enabled(settings):
        return None
    cfg = _cfg(db, user_id)
    opts = resolve_options(cfg, settings, role=role)
    missing = missing_config_detail(cfg, opts)
    if missing:
        raise HTTPException(status_code=409, detail=missing)
    client = _build_client(settings, cfg, opts, transport, timeout=timeout, max_retries=max_retries, role=role)
    return client, cfg, opts


def get_agent_client(db: Session, user_id: int, settings, transport=None, *, timeout: float | None = None, max_retries: int | None = None, role: str | None = None):
    """完整配置时返回 (LLMClient, AgentConfig, opts)，否则 None（不抛异常，供后台/压缩等辅助路径使用）。"""
    if not agent_roles_enabled(settings):
        return None
    cfg = _cfg(db, user_id)
    if cfg is None:
        return None
    opts = resolve_options(cfg, settings, role=role)
    if missing_config_detail(cfg, opts):
        return None
    client = _build_client(settings, cfg, opts, transport, timeout=timeout, max_retries=max_retries, role=role)
    return client, cfg, opts


def sim_agent(settings, db: Session, user_id: int, transport=None, role: str | None = None):
    """模拟线程内的调用：已完整配置返回 (client, cfg, opts)；未配置 / 开关关闭返回 None；短超时、不重试。"""
    if not agent_roles_enabled(settings):
        return None
    cfg = _cfg(db, user_id)
    if cfg is None:
        return None
    opts = resolve_options(cfg, settings, role=role)
    if missing_config_detail(cfg, opts):
        return None
    cap = float(opts.get("sim_timeout_seconds") or getattr(settings, "llm_sim_timeout_seconds", 20.0) or 20.0)
    cap = max(1.0, min(600.0, cap))
    timeout = max(1.0, min(opts["timeout_seconds"], cap))
    client = _build_client(settings, cfg, opts, transport, timeout=timeout, max_retries=0, role=role)
    return client, cfg, opts


def sim_agent_ready(settings, db: Session, user_id: int) -> bool:
    """模拟线程里是否应当调用模型（开关开启且配置完整）。"""
    if not agent_roles_enabled(settings):
        return False
    cfg = _cfg(db, user_id)
    opts = resolve_options(cfg, settings)
    return not missing_config_detail(cfg, opts)


def context_budget(context_tokens: int, reserve: int) -> int:
    """可用于输入提示的 token 预算 = 用户配置的上下文窗口 − 输出与协议开销预留。

    配置过小（预算不足 512 tokens）时抛 LLMError：宁可显式报错，也不再静默压到 512，
    避免把实际会超出窗口的请求发给上游。
    """
    window = int(context_tokens or 0)
    if window <= 0:
        raise LLMError("未配置模型上下文窗口（tokens）")
    budget = window - int(reserve)
    if budget < 512:
        raise LLMError(
            f"上下文窗口 {window} tokens 过小：扣除输出预留 {reserve} 后不足 512 tokens。"
            "请调大上下文窗口，或调小最大输出 tokens。"
        )
    return budget


def display_budget(context_tokens: int, reserve: int) -> tuple[int, str]:
    """展示口径的输入预算：配置过小时不抛错，返回 (0, 可读错误) 供界面提示。

    真实请求一律走 context_budget 硬校验，绝不会带着错误的预算发出去。
    """
    try:
        return context_budget(context_tokens, reserve), ""
    except LLMError as exc:
        return 0, exc.message


def _prompt_text(messages: list[dict]) -> str:
    parts = []
    for m in messages:
        text = content_text(m.get("content"))
        tcs = m.get("tool_calls") or []
        if tcs:
            calls = []
            for tc in tcs:
                fn = tc.get("function") or {}
                calls.append(f"{fn.get('name', '')}({fn.get('arguments', '')})")
            text = (text + "\n" if text else "") + "工具调用：" + "；".join(calls)
        parts.append(text)
    return "\n\n".join(parts)


def _call_text(client: LLMClient, build_messages, context_tokens: int, *, temperature: float, max_tokens: int,
               observer=None):
    """普通文本调用；上游报上下文超限时把预算减半重建提示后再试一次。"""
    limit = context_budget(context_tokens, 800 + max_tokens)
    messages = build_messages(limit)
    chat_kwargs = {"temperature": temperature, "max_tokens": max_tokens}
    if observer is not None:
        chat_kwargs["observer"] = observer
    try:
        return client.chat(messages, **chat_kwargs), messages
    except LLMError as exc:
        if not is_context_length_error(exc):
            raise
    messages = build_messages(max(384, limit // 2))
    return client.chat(messages, **chat_kwargs), messages


def _call_json(client: LLMClient, build_messages, context_tokens: int, *, temperature: float, max_tokens: int):
    """JSON 调用；上游报上下文超限时把预算减半重建提示后再试一次。"""
    limit = context_budget(context_tokens, 1200 + max_tokens)
    messages = build_messages(limit)
    try:
        data, res = client.chat_json(messages, temperature=temperature, max_tokens=max_tokens)
        return data, res, messages
    except LLMError as exc:
        if not is_context_length_error(exc):
            raise
    messages = build_messages(max(384, limit // 2))
    data, res = client.chat_json(messages, temperature=temperature, max_tokens=max_tokens)
    return data, res, messages


def test_connection(
    db: Session,
    user: User,
    settings,
    *,
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    thinking_mode: str | None = None,
    transport=None,
    provider_id: str | None = None,
    skip_tls_verify: bool | None = None,
) -> dict:
    cfg = _cfg(db, user.id)
    from app.services import model_catalog as mc

    resolved = mc.resolve_provider_test_options(
        cfg, settings, base_url=base_url, model=model, api_key=api_key, provider_id=provider_id,
    ) if cfg is not None else None
    if resolved:
        url, mdl, key = resolved["base_url"], resolved["model"], resolved["api_key"]
        skip_tls = bool(resolved["skip_tls_verify"]) if skip_tls_verify is None else bool(skip_tls_verify)
    else:
        url, mdl, key = resolve_credentials(db, user, settings, base_url=base_url, model=model, api_key=api_key)
        skip_tls = bool(skip_tls_verify)
    opts = resolve_options(cfg, settings) if cfg else option_defaults(settings)
    mode = thinking_mode if thinking_mode is not None else thinking_mode_of(cfg)
    extra_body = thinking_extra(mode)
    client = LLMClient(
        url, key, mdl,
        timeout=opts["timeout_seconds"], max_retries=opts["max_retries"],
        backoff_seconds=settings.llm_retry_backoff_seconds, extra_body=extra_body, transport=transport,
        verify_tls=not skip_tls,
    )
    messages = [
        {"role": "system", "content": "你是连通性测试助手，回答必须简短。"},
        {"role": "user", "content": "请只回复两个字符：OK"},
    ]
    started = time.perf_counter()
    try:
        res = client.chat(messages, temperature=0, max_tokens=64)
        latency_ms = int((time.perf_counter() - started) * 1000)
        out = {"ok": True, "latency_ms": latency_ms, "model": res["model"], "reply": res["content"].strip()[:80], "error": ""}
    except LLMError as exc:
        latency_ms = int((time.perf_counter() - started) * 1000)
        out = {"ok": False, "latency_ms": latency_ms, "model": mdl, "reply": "", "error": exc.message[:300]}
    db.add(
        AuditLog(
            firm_id=user.firm_id,
            user_id=user.id,
            action="agent.test",
            detail={"ok": out["ok"], "model": mdl, "base_url": url, "latency_ms": latency_ms},
        )
    )
    db.commit()
    return out
