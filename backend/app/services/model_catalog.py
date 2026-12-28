"""多平台多模型配置：平台/模型目录、用途与路由解析、保存校验与运行时目标构建。

存储结构（AgentConfig.model_providers）::

    [{
      "id": "prv_xxx", "name": "硅基流动", "preset_id": "siliconflow",
      "base_url": "https://api.siliconflow.cn/v1", "api_key_enc": "<fernet>",
      "models": [{"id": "mdl_xxx", "model": "deepseek-ai/DeepSeek-V3", "context_tokens": 64000}]
    }]

（AgentConfig.model_routing）::

    {"default_model_id": "mdl_xxx", "compact_model_id": null,
     "fallback_model_ids": ["mdl_yyy"], "routes": {"coordinator": "mdl_zzz"}}

API Key 仅以 Fernet 密文入库，DTO 只返回是否已保存与脱敏值；运行时解密只存在于内存。
旧配置（model_providers 为空）继续走原有单端点字段，并在 DTO 中合成一个「旧配置平台」供界面展示。
"""

import json
import uuid

from app.core.security import decrypt_secret, encrypt_secret, mask_secret
from app.providers.presets import PRESETS

MAX_PROVIDERS = 20
MAX_MODELS_PER_PROVIDER = 50
MAX_TOTAL_MODELS = 100
MAX_FALLBACK_MODELS = 5


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _clean_text(value, limit: int = 500) -> str:
    return str(value or "").strip()[:limit]


def _norm_context(value):
    try:
        n = int(value)
    except Exception:  # noqa: BLE001
        return None
    return n if 1024 <= n <= 10_000_000 else None


def _preset_name_for_url(base_url: str) -> str:
    url = _clean_text(base_url)
    for preset in PRESETS:
        if preset.get("base_url") == url:
            return str(preset.get("name") or preset.get("id") or "")
    try:
        from urllib.parse import urlparse

        return urlparse(url).hostname or "模型平台"
    except Exception:  # noqa: BLE001
        return "模型平台"


def _load_raw(value):
    if value is None:
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception:  # noqa: BLE001
            return []
    if isinstance(value, dict):
        value = value.get("providers") if isinstance(value.get("providers"), list) else []
    return value if isinstance(value, list) else []


def normalize_persisted_providers(value) -> list[dict]:
    """把库里已保存的 model_providers 归一化为平台列表（保留密文，不校验 Key）。"""
    out: list[dict] = []
    seen_provider_ids: set[str] = set()
    seen_model_ids: set[str] = set()
    for raw in _load_raw(value):
        if not isinstance(raw, dict):
            continue
        base_url = _clean_text(raw.get("base_url"))
        if not base_url:
            continue
        pid = _clean_text(raw.get("id"), 64) or _new_id("prv")
        if pid in seen_provider_ids:
            pid = _new_id("prv")
        seen_provider_ids.add(pid)
        models: list[dict] = []
        for m in raw.get("models") or []:
            if not isinstance(m, dict):
                continue
            name = _clean_text(m.get("model"), 160)
            if not name:
                continue
            mid = _clean_text(m.get("id"), 64) or _new_id("mdl")
            if mid in seen_model_ids:
                mid = _new_id("mdl")
            seen_model_ids.add(mid)
            models.append({"id": mid, "model": name, "context_tokens": _norm_context(m.get("context_tokens"))})
        out.append({
            "id": pid,
            "name": _clean_text(raw.get("name"), 80) or _preset_name_for_url(base_url),
            "preset_id": _clean_text(raw.get("preset_id"), 40) or None,
            "base_url": base_url,
            "api_key_enc": str(raw.get("api_key_enc") or ""),
            "skip_tls_verify": bool(raw.get("skip_tls_verify")),
            "models": models,
        })
        if len(out) >= MAX_PROVIDERS:
            break
    return out


def has_multi_models(cfg) -> bool:
    """旧配置没有 model_providers 时保持原有单端点运行逻辑。"""
    return bool(normalize_persisted_providers(getattr(cfg, "model_providers", None))) if cfg is not None else False


def catalog_from_providers(providers: list[dict]) -> list[dict]:
    """由已保存平台列表构造界面/解析用目录（不含任何 Key 信息）。"""
    out = []
    for p in providers or []:
        if not isinstance(p, dict):
            continue
        models = []
        for m in p.get("models") or []:
            if not isinstance(m, dict):
                continue
            name = _clean_text(m.get("model"), 160)
            if not name:
                continue
            models.append({
                "id": _clean_text(m.get("id"), 64) or _new_id("mdl"),
                "model": name,
                "context_tokens": _norm_context(m.get("context_tokens")),
            })
        out.append({
            "id": _clean_text(p.get("id"), 64),
            "name": _clean_text(p.get("name"), 80) or _preset_name_for_url(str(p.get("base_url") or "")),
            "preset_id": _clean_text(p.get("preset_id"), 40) or None,
            "base_url": _clean_text(p.get("base_url")),
            "skip_tls_verify": bool(p.get("skip_tls_verify")),
            "models": models,
        })
    return out


def catalog_from_cfg(cfg, *, synthesize_legacy: bool = True) -> list[dict]:
    """配置对应的平台/模型目录；旧配置可合成单平台的模型列表（供界面与旧字段兼容）。"""
    if cfg is None:
        return []
    stored = normalize_persisted_providers(getattr(cfg, "model_providers", None))
    if stored:
        return catalog_from_providers(stored)
    if not synthesize_legacy:
        return []
    base_url = _clean_text(getattr(cfg, "base_url", ""))
    if not base_url and not _clean_text(getattr(cfg, "model", "")):
        return []
    names: list[str] = []
    primary = _clean_text(getattr(cfg, "model", ""), 160)
    if primary:
        names.append(primary)
    compact = _clean_text(getattr(cfg, "compact_model", ""), 200)
    if compact:
        names.append(compact)
    from app.services.llm_config import normalize_role_models, parse_fallback_models

    for name in parse_fallback_models(getattr(cfg, "fallback_models", None), primary=primary):
        names.append(name)
    for value in normalize_role_models(getattr(cfg, "role_models", None)).values():
        if value not in names:
            names.append(value)
    deduped: list[str] = []
    for name in names:
        if name and name not in deduped:
            deduped.append(name)
    ctx = _norm_context(getattr(cfg, "context_tokens", None))
    models = []
    for idx, name in enumerate(deduped):
        mid = "legacy-model-primary" if idx == 0 else f"legacy-model-{idx + 1}"
        models.append({"id": mid, "model": name, "context_tokens": ctx})
    if not models:
        models.append({"id": "legacy-model-primary", "model": primary or "未配置模型", "context_tokens": ctx})
    return [{
        "id": "legacy-primary",
        "name": _preset_name_for_url(base_url),
        "preset_id": None,
        "base_url": base_url,
        "skip_tls_verify": False,
        "models": models,
    }]


def _find_model(catalog: list[dict], model_id: str | None) -> dict | None:
    if not model_id:
        return None
    for provider in catalog or []:
        for m in provider.get("models") or []:
            if m.get("id") == model_id:
                return {
                    "id": m["id"], "provider_id": provider.get("id") or "",
                    "provider_name": provider.get("name") or "",
                    "base_url": provider.get("base_url") or "",
                    "skip_tls_verify": bool(provider.get("skip_tls_verify")),
                    "model": m.get("model") or "",
                    "context_tokens": m.get("context_tokens"),
                }
    return None


def _model_id_by_name(catalog: list[dict], name: str) -> str | None:
    target = _clean_text(name, 160)
    if not target:
        return None
    for provider in catalog or []:
        for m in provider.get("models") or []:
            if m.get("model") == target:
                return m.get("id")
    return None


def routing_from_cfg(cfg, catalog: list[dict] | None = None) -> dict:
    """解析用途/路由（兼容旧 compact_model / fallback_models / role_models 字段）。"""
    from app.services.llm_config import (
        AGENT_ROLE_KEYS,
        normalize_role_models,
        normalize_routing_mode,
        parse_fallback_models,
    )

    cat = catalog if catalog is not None else catalog_from_cfg(cfg)
    valid_ids = {m["id"] for p in cat for m in (p.get("models") or [])}
    all_models = [m for p in cat for m in (p.get("models") or [])]
    raw = getattr(cfg, "model_routing", None)
    if not isinstance(raw, dict):
        raw = {}

    default_id = raw.get("default_model_id")
    if default_id not in valid_ids:
        default_id = _model_id_by_name(cat, _clean_text(getattr(cfg, "model", ""), 160)) or (
            all_models[0]["id"] if all_models else None
        )

    compact_id = raw.get("compact_model_id")
    if compact_id not in valid_ids:
        compact_id = _model_id_by_name(cat, _clean_text(getattr(cfg, "compact_model", ""), 200))

    raw_fallbacks = raw.get("fallback_model_ids")
    if not isinstance(raw_fallbacks, list):
        raw_fallbacks = []
    fallback_ids: list[str] = []
    if raw_fallbacks:
        for mid in raw_fallbacks:
            if mid in valid_ids and mid != default_id and mid not in fallback_ids:
                fallback_ids.append(mid)
    else:
        for name in parse_fallback_models(
            getattr(cfg, "fallback_models", None), primary=_clean_text(getattr(cfg, "model", ""), 160)
        ):
            mid = _model_id_by_name(cat, name)
            if mid and mid != default_id and mid not in fallback_ids:
                fallback_ids.append(mid)
    fallback_ids = fallback_ids[:MAX_FALLBACK_MODELS]

    raw_routes = raw.get("routes")
    routes: dict[str, str] = {}
    if isinstance(raw_routes, dict):
        for role, mid in raw_routes.items():
            key = str(role or "").strip()
            if key in AGENT_ROLE_KEYS and mid in valid_ids:
                routes[key] = mid
    if not routes:
        legacy_roles = normalize_role_models(getattr(cfg, "role_models", None))
        for role, name in legacy_roles.items():
            mid = _model_id_by_name(cat, name)
            if mid:
                routes[role] = mid

    mode_raw = raw.get("routing_mode") or getattr(cfg, "routing_mode", None)
    return {
        "routing_mode": normalize_routing_mode(mode_raw),
        "default_model_id": default_id,
        "compact_model_id": compact_id,
        "fallback_model_ids": fallback_ids,
        "routes": routes,
    }


def providers_dto(cfg, settings) -> dict:
    """界面 DTO：providers（脱敏 Key）、purposes、routing；无配置时返回空结构。"""
    catalog = catalog_from_cfg(cfg)
    stored = normalize_persisted_providers(getattr(cfg, "model_providers", None)) if cfg is not None else []
    stored_by_id = {p["id"]: p for p in stored}
    legacy_key_enc = str(getattr(cfg, "api_key_enc", "") or "") if cfg is not None else ""
    providers = []
    for p in catalog:
        enc = stored_by_id.get(p["id"], {}).get("api_key_enc", "") if stored else legacy_key_enc
        if not stored and p.get("id") == "legacy-primary":
            enc = legacy_key_enc
        key = ""
        if enc:
            try:
                key = decrypt_secret(enc, settings.fernet_secret)
            except Exception:  # noqa: BLE001
                key = ""
        providers.append({
            "id": p["id"], "name": p["name"], "preset_id": p.get("preset_id"),
            "base_url": p["base_url"],
            "skip_tls_verify": bool(p.get("skip_tls_verify")),
            "has_api_key": bool(enc),
            "api_key_masked": mask_secret(key) if key else "",
            "models": [
                {"id": m["id"], "model": m["model"], "context_tokens": m.get("context_tokens")}
                for m in p.get("models") or []
            ],
        })
    if cfg is not None and catalog:
        routing = routing_from_cfg(cfg, catalog)
    else:
        routing = {
            "routing_mode": "single", "default_model_id": None, "compact_model_id": None,
            "fallback_model_ids": [], "routes": {},
        }
    return {
        "providers": providers,
        "purposes": {
            "default_model_id": routing.get("default_model_id"),
            "compact_model_id": routing.get("compact_model_id"),
            "fallback_model_ids": list(routing.get("fallback_model_ids") or []),
        },
        "routing": {
            "routing_mode": routing.get("routing_mode") or "single",
            "routes": dict(routing.get("routes") or {}),
        },
    }


def compact_model_display(cfg, opts: dict) -> str | None:
    """摘要模型展示名（新配置从用途 ID 解析；旧配置沿用 compact_model 字段）。"""
    if has_multi_models(cfg):
        cat = catalog_from_providers(normalize_persisted_providers(getattr(cfg, "model_providers", None)))
        target = _find_model(cat, (opts or {}).get("compact_model_id"))
        return target["model"] if target else None
    val = (opts or {}).get("compact_model")
    return str(val).strip() if val else None


def prepare_providers_for_save(raw_providers, cfg, settings) -> list[dict]:
    """校验 PUT 请求中的平台/模型列表并生成入库结构（Key 加密）。失败抛 ValueError。"""
    from app.services.llm_config import validate_base_url

    if not isinstance(raw_providers, list):
        raise ValueError("providers 需为平台列表")
    if not raw_providers:
        raise ValueError("请至少添加一个模型平台与模型")
    if len(raw_providers) > MAX_PROVIDERS:
        raise ValueError(f"最多配置 {MAX_PROVIDERS} 个模型平台")
    existing_by_id: dict[str, dict] = {}
    for p in normalize_persisted_providers(getattr(cfg, "model_providers", None)):
        existing_by_id[p["id"]] = p
    legacy_key_enc = str(getattr(cfg, "api_key_enc", "") or "")
    legacy_base_url = _clean_text(getattr(cfg, "base_url", ""))
    legacy_model = _clean_text(getattr(cfg, "model", ""), 160)
    legacy_ctx = _norm_context(getattr(cfg, "context_tokens", None))
    legacy_models = []
    if legacy_model:
        legacy_models.append({
            "id": "legacy-model-primary", "model": legacy_model, "context_tokens": legacy_ctx or 32000,
        })
    existing_by_id.setdefault("legacy-primary", {
        "id": "legacy-primary", "name": _preset_name_for_url(legacy_base_url),
        "base_url": legacy_base_url, "api_key_enc": legacy_key_enc, "skip_tls_verify": False,
        "models": legacy_models,
    })

    out: list[dict] = []
    seen_pids: set[str] = set()
    seen_mids: set[str] = set()
    total_models = 0
    for idx, raw in enumerate(raw_providers):
        if not isinstance(raw, dict):
            raise ValueError(f"第 {idx + 1} 个平台格式不正确")
        base_url = validate_base_url(str(raw.get("base_url") or ""))
        pid = _clean_text(raw.get("id"), 64)
        if pid and not all(ch.isalnum() or ch in "_-" for ch in pid):
            raise ValueError("平台 ID 仅允许字母、数字、下划线和连字符")
        if not pid:
            pid = _new_id("prv")
        if pid in seen_pids:
            raise ValueError(f"平台 ID 重复：{pid}")
        seen_pids.add(pid)
        name = _clean_text(raw.get("name"), 80) or _preset_name_for_url(base_url)
        api_key = str(raw.get("api_key") or "").strip()
        existing = existing_by_id.get(pid)
        if api_key:
            key_enc = encrypt_secret(api_key, settings.fernet_secret)
        elif existing and existing.get("api_key_enc"):
            key_enc = str(existing["api_key_enc"])
        else:
            raise ValueError(f"平台「{name}」尚未填写 API Key")
        raw_models = raw.get("models")
        if not isinstance(raw_models, list) or not raw_models:
            raise ValueError(f"平台「{name}」至少添加一个模型")
        if len(raw_models) > MAX_MODELS_PER_PROVIDER:
            raise ValueError(f"平台「{name}」最多添加 {MAX_MODELS_PER_PROVIDER} 个模型")
        models: list[dict] = []
        seen_names: set[str] = set()
        for m in raw_models:
            if not isinstance(m, dict):
                raise ValueError(f"平台「{name}」的模型格式不正确")
            model_name = _clean_text(m.get("model"), 161)
            if not model_name:
                raise ValueError(f"平台「{name}」存在未填写模型名称的条目")
            if len(model_name) > 160:
                raise ValueError("模型名称不能超过 160 个字符")
            if model_name in seen_names:
                raise ValueError(f"平台「{name}」中模型重复：{model_name}")
            seen_names.add(model_name)
            ctx = _norm_context(m.get("context_tokens"))
            if ctx is None:
                raise ValueError(f"模型「{model_name}」需要填写上下文窗口（1024–10000000 tokens）")
            mid = _clean_text(m.get("id"), 64)
            if mid and not all(ch.isalnum() or ch in "_-" for ch in mid):
                raise ValueError("模型 ID 仅允许字母、数字、下划线和连字符")
            if not mid:
                mid = _new_id("mdl")
            if mid in seen_mids:
                raise ValueError(f"模型 ID 重复：{mid}")
            seen_mids.add(mid)
            models.append({"id": mid, "model": model_name, "context_tokens": ctx})
            total_models += 1
            if total_models > MAX_TOTAL_MODELS:
                raise ValueError(f"最多配置 {MAX_TOTAL_MODELS} 个模型")
        out.append({
            "id": pid,
            "name": name,
            "preset_id": _clean_text(raw.get("preset_id"), 40) or None,
            "base_url": base_url,
            "api_key_enc": key_enc,
            "skip_tls_verify": (
                bool(raw.get("skip_tls_verify")) if "skip_tls_verify" in raw
                else bool((existing or {}).get("skip_tls_verify"))
            ),
            "models": models,
        })
    return out


def normalize_purposes(raw_purposes, providers: list[dict]) -> dict:
    """校验模型用途（默认/摘要/备用）。未提供时默认取第一个模型。失败抛 ValueError。"""
    cat = catalog_from_providers(providers)
    all_models = [m for p in cat for m in (p.get("models") or [])]
    valid_ids = {m["id"] for m in all_models}
    if not all_models:
        raise ValueError("请至少配置一个模型")
    raw = raw_purposes if isinstance(raw_purposes, dict) else {}
    default_id = raw.get("default_model_id")
    if default_id in (None, ""):
        default_id = all_models[0]["id"]
    elif default_id not in valid_ids:
        raise ValueError("默认模型不存在于已配置的模型列表中")
    compact_id = raw.get("compact_model_id")
    if compact_id in (None, ""):
        compact_id = None
    elif compact_id not in valid_ids:
        raise ValueError("摘要/压缩模型不存在于已配置的模型列表中")
    fallbacks_raw = raw.get("fallback_model_ids")
    fallback_ids: list[str] = []
    if fallbacks_raw not in (None, ""):
        if not isinstance(fallbacks_raw, list):
            raise ValueError("备用模型需为模型 ID 列表")
        for mid in fallbacks_raw:
            if mid in (None, ""):
                continue
            if mid not in valid_ids:
                raise ValueError("备用模型不存在于已配置的模型列表中")
            if mid == default_id or mid in fallback_ids:
                continue
            fallback_ids.append(mid)
        if len(fallback_ids) > MAX_FALLBACK_MODELS:
            raise ValueError(f"备用模型最多 {MAX_FALLBACK_MODELS} 个")
    return {"default_model_id": default_id, "compact_model_id": compact_id, "fallback_model_ids": fallback_ids}


def normalize_routing(raw_routing, providers: list[dict], *, legacy_mode=None, legacy_role_models=None) -> dict:
    """校验多模型路由：模式 + 每个场景选用的模型 ID。失败抛 ValueError。"""
    from app.services.llm_config import AGENT_ROLE_KEYS, normalize_role_models, normalize_routing_mode

    cat = catalog_from_providers(providers)
    valid_ids = {m["id"] for p in cat for m in (p.get("models") or [])}
    raw = raw_routing if isinstance(raw_routing, dict) else {}
    mode = normalize_routing_mode(raw.get("routing_mode") or legacy_mode)
    routes: dict[str, str] = {}
    raw_routes = raw.get("routes")
    if isinstance(raw_routes, dict):
        for role, mid in raw_routes.items():
            key = str(role or "").strip()
            if key not in AGENT_ROLE_KEYS:
                raise ValueError(f"未知的 Agent 角色：{key}")
            if mid in (None, ""):
                continue
            if mid not in valid_ids:
                raise ValueError(f"场景「{key}」选择的模型不存在于已配置的模型列表中")
            routes[key] = mid
    else:
        for role, name in normalize_role_models(legacy_role_models).items():
            mid = _model_id_by_name(cat, name)
            if mid:
                routes[role] = mid
    return {"routing_mode": mode, "routes": routes}


def apply_legacy_sync(cfg, providers: list[dict], purposes: dict, routing: dict) -> None:
    """把多平台配置同步到 AgentConfig 旧字段，兼容旧调用方/旧客户端。"""
    cat = catalog_from_providers(providers)
    target = _find_model(cat, purposes.get("default_model_id"))
    by_id = {p["id"]: p for p in providers}
    if target:
        prov = by_id.get(target["provider_id"])
        cfg.base_url = target["base_url"]
        cfg.model = target["model"]
        cfg.context_tokens = target["context_tokens"] or cfg.context_tokens
        if prov:
            cfg.api_key_enc = prov.get("api_key_enc") or cfg.api_key_enc
    compact = _find_model(cat, purposes.get("compact_model_id"))
    cfg.compact_model = compact["model"] if compact else None
    fallback_models = []
    for mid in purposes.get("fallback_model_ids") or []:
        t = _find_model(cat, mid)
        if t and t["model"] != (target["model"] if target else ""):
            fallback_models.append(t["model"])
    cfg.fallback_models = ", ".join(fallback_models) or None
    cfg.routing_mode = routing.get("routing_mode") or "single"
    role_models = {}
    for role, mid in (routing.get("routes") or {}).items():
        t = _find_model(cat, mid)
        if t:
            role_models[role] = t["model"]
    cfg.role_models = role_models or None
    cfg.model_providers = providers
    cfg.model_routing = {
        "default_model_id": purposes.get("default_model_id"),
        "compact_model_id": purposes.get("compact_model_id"),
        "fallback_model_ids": list(purposes.get("fallback_model_ids") or []),
        "routes": dict(routing.get("routes") or {}),
    }


def apply_options(cfg, opts: dict, role: str | None = None) -> dict:
    """多平台配置进入运行时 opts（不含明文/密文 Key，仅元数据）。"""
    catalog = catalog_from_providers(normalize_persisted_providers(getattr(cfg, "model_providers", None)))
    routing = routing_from_cfg(cfg, catalog)
    opts["model_providers"] = catalog
    opts["default_model_id"] = routing.get("default_model_id")
    opts["compact_model_id"] = routing.get("compact_model_id")
    opts["fallback_model_ids"] = list(routing.get("fallback_model_ids") or [])
    opts["routes"] = dict(routing.get("routes") or {})
    opts["routing_mode"] = routing.get("routing_mode") or "single"
    opts["compact_model"] = routing.get("compact_model_id")
    names = {m["id"]: m["model"] for p in catalog for m in (p.get("models") or [])}
    default_id = routing.get("default_model_id")
    opts["fallback_models"] = [names[mid] for mid in routing.get("fallback_model_ids") or []
                               if mid != default_id and mid in names]
    opts["role_models"] = {r: names[mid] for r, mid in (routing.get("routes") or {}).items() if mid in names}
    if role:
        target = resolve_role_target(opts, role)
        if target:
            if target.get("context_tokens"):
                opts["context_tokens"] = int(target["context_tokens"])
            opts["resolved_model"] = target.get("model")
            opts["resolved_model_id"] = target.get("id")
    return opts


def _target_in_catalog(catalog: list[dict], model_id: str | None) -> dict | None:
    if not catalog:
        return None
    if model_id:
        found = _find_model(catalog, model_id)
        if found:
            return found
    first = catalog[0].get("models") or []
    return _find_model(catalog, first[0].get("id")) if first else None


def resolve_role_target(opts: dict, role: str | None = None) -> dict | None:
    """按多模型路由解析某场景的模型目标（无 Key）。"""
    catalog = (opts or {}).get("model_providers") or []
    if not catalog:
        return None
    from app.services.llm_config import model_price_summary, normalize_routing_mode

    mode = normalize_routing_mode((opts or {}).get("routing_mode"))
    routes = (opts or {}).get("routes") or {}
    if mode == "by_role" and role and routes.get(role):
        target = _target_in_catalog(catalog, routes.get(role))
        if target:
            return target
    if mode == "cost_first":
        candidate_ids: list[str] = []
        route_values = routes.values() if isinstance(routes, dict) else []
        for mid in [opts.get("default_model_id"), *(opts.get("fallback_model_ids") or []), *route_values]:
            if mid and mid not in candidate_ids:
                candidate_ids.append(mid)
        targets = [t for t in (_target_in_catalog(catalog, mid) for mid in candidate_ids) if t]
        if targets:
            priced = [(model_price_summary(t["model"])["total_price"], idx, t) for idx, t in enumerate(targets)]
            return min(priced, key=lambda x: (x[0], x[1]))[2]
    return _target_in_catalog(catalog, (opts or {}).get("default_model_id"))


def build_runtime_targets(cfg, settings, opts: dict, role: str | None = None) -> dict | None:
    """为 _build_client 构造运行时目标（含解密后的 Key，仅驻留内存）。"""
    providers = normalize_persisted_providers(getattr(cfg, "model_providers", None))
    if not providers:
        return None
    catalog = catalog_from_providers(providers)
    keys: dict[str, str] = {}
    skip_tls: dict[str, bool] = {}
    for p in providers:
        enc = p.get("api_key_enc") or ""
        key = ""
        if enc:
            try:
                key = decrypt_secret(enc, settings.fernet_secret)
            except Exception:  # noqa: BLE001
                key = ""
        keys[p["id"]] = key
        skip_tls[p["id"]] = bool(p.get("skip_tls_verify"))

    def _with_key(target: dict) -> dict:
        out = dict(target)
        pid = target.get("provider_id") or ""
        out["api_key"] = keys.get(pid, "")
        out["skip_tls_verify"] = skip_tls.get(pid, bool(target.get("skip_tls_verify")))
        return out

    primary_target = resolve_role_target(opts, role) or _target_in_catalog(catalog, None)
    if not primary_target:
        return None
    primary = _with_key(primary_target)
    model_targets: dict[str, dict] = {}
    for p in catalog:
        for m in p.get("models") or []:
            model_targets[m["id"]] = {
                "id": m["id"], "provider_id": p["id"], "provider_name": p.get("name") or "",
                "base_url": p.get("base_url") or "", "model": m.get("model") or "",
                "context_tokens": m.get("context_tokens"), "api_key": keys.get(p["id"], ""),
                "skip_tls_verify": skip_tls.get(p["id"], False),
            }
    fallback_targets: list[dict] = []
    seen = {(primary["base_url"], primary["model"])}

    def _add(target: dict):
        if not target:
            return
        full = _with_key(target)
        sig = (full["base_url"], full["model"])
        if sig in seen:
            return
        seen.add(sig)
        fallback_targets.append({
            "model": full["model"], "base_url": full["base_url"], "api_key": full["api_key"],
            "verify_tls": not bool(full.get("skip_tls_verify")),
        })

    if primary.get("id") != opts.get("default_model_id"):
        _add(_target_in_catalog(catalog, opts.get("default_model_id")))
    for mid in opts.get("fallback_model_ids") or []:
        _add(_target_in_catalog(catalog, mid))
    return {"primary": primary, "fallback_targets": fallback_targets, "model_targets": model_targets}


def resolve_provider_test_options(
    cfg, user_settings, *, base_url=None, model=None, api_key=None, provider_id=None
) -> dict | None:
    """连通性测试时按 provider_id 使用已保存平台的端点/Key/模型/TLS 选项（脱敏仍不返回）。"""
    pid = str(provider_id or "").strip()
    if not pid or cfg is None:
        return None
    providers = normalize_persisted_providers(getattr(cfg, "model_providers", None))
    hit = next((p for p in providers if p["id"] == pid), None)
    if hit is None and pid == "legacy-primary":
        key = ""
        enc = getattr(cfg, "api_key_enc", "") or ""
        if enc:
            try:
                key = decrypt_secret(enc, user_settings.fernet_secret)
            except Exception:  # noqa: BLE001
                key = ""
        mdl = (model or getattr(cfg, "model", "") or "").strip()
        url = (base_url or getattr(cfg, "base_url", "") or "").strip()
        final_key = (api_key or key).strip()
        if not url or not mdl or not final_key:
            return None
        return {"base_url": url, "model": mdl, "api_key": final_key, "skip_tls_verify": False}
    if hit is None:
        return None
    key = str(api_key or "").strip()
    if not key and hit.get("api_key_enc"):
        try:
            key = decrypt_secret(hit["api_key_enc"], user_settings.fernet_secret)
        except Exception:  # noqa: BLE001
            key = ""
    mdl = str(model or "").strip() or ((hit.get("models") or [{}])[0].get("model") or "")
    url = str(base_url or hit.get("base_url") or "").strip()
    if not url or not mdl or not key:
        return None
    return {
        "base_url": url, "model": mdl, "api_key": key,
        "skip_tls_verify": bool(hit.get("skip_tls_verify")),
    }


def resolve_provider_test_target(
    cfg, user_settings, *, base_url=None, model=None, api_key=None, provider_id=None
) -> tuple[str, str, str] | None:
    """兼容入口：仅返回 (base_url, model, api_key)。"""
    opts = resolve_provider_test_options(
        cfg, user_settings, base_url=base_url, model=model, api_key=api_key, provider_id=provider_id,
    )
    if not opts:
        return None
    return opts["base_url"], opts["model"], opts["api_key"]
