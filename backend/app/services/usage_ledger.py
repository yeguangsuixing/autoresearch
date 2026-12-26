"""LLM token 用量账本：从请求日志链路提取 token 用量、按定价表折算成本、写入账本并提供多维聚合。

- ``extract_usage(response)``：从上游响应（JSON 或流式 done 载荷）提取 usage；缺失时可用
  ``estimate_usage`` 由消息文本本地估算（estimated=1）。
- ``record_usage`` / ``record_usage_from_ev``：写入 ``token_usage_records``，失败只记日志，
  绝不影响对话主流程。
- ``pricing_for(model)``：按定价表（完全匹配 → 后缀匹配 → 默认价）返回每百万 token 的
  输入/输出单价；``PRICING_VERSION`` 随定价表更新而更新，账本行记录所用的定价版本。
- ``aggregate_usage``：按 firm/user/scope_type/kind/model/provider/goal/project/tool_name/
  时间段/状态等维度做 SUM/COUNT 分组聚合，支持任意维度组合与时间过滤。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime

from sqlalchemy import case, func
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import LLMRequestLog, TokenUsageRecord
from app.services.context import estimate_tokens

log = logging.getLogger("orbit")

# 定价表：USD / 百万 token（input, output）。key 匹配规则：先小写完全匹配，
# 再按 "/" 后的模型名匹配，再按 key 作为模型名后缀匹配；都不中用 "default"。
# 价格为公开牌价的近似值，PRICING_VERSION 用于标识定价快照版本。
PRICING_VERSION = "2026-12-25a"

_PRICING: dict[str, tuple[float, float]] = {
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4.1": (2.00, 8.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4-turbo": (10.00, 30.00),
    "o3": (2.00, 8.00),
    "o4-mini": (1.10, 4.40),
    "claude-opus-4": (15.00, 75.00),
    "claude-sonnet-4": (3.00, 15.00),
    "claude-haiku-4": (0.80, 4.00),
    "claude-3-5-sonnet": (3.00, 15.00),
    "claude-3-5-haiku": (0.80, 4.00),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.5-flash": (0.30, 2.50),
    "deepseek-chat": (0.27, 1.10),
    "deepseek-reasoner": (0.55, 2.19),
    "qwen-max": (1.60, 6.40),
    "qwen-plus": (0.40, 1.20),
    "qwen-turbo": (0.05, 0.20),
    "glm-4-plus": (6.90, 6.90),
    "glm-4-flash": (0.10, 0.10),
    "llama-3": (0.60, 0.80),
    "mistral-large": (2.00, 6.00),
    "default": (0.50, 1.50),
}

# 每次请求消息序列的固定开销估算（角色包装、模板等）
_ESTIMATE_OVERHEAD_TOKENS = 24


def _model_keys(model: str) -> list[str]:
    """为给定模型名生成候选定价 key：原名小写、去厂商前缀、各路径段。"""
    raw = str(model or "").strip().lower()
    if not raw:
        return ["default"]
    keys = [raw]
    # 去掉 "vendor/model" 的厂商前缀
    if "/" in raw:
        short = raw.rsplit("/", 1)[-1]
        keys.append(short)
        # 形如 "vendor/sub/model-tag" 时也加入各段
        keys.extend(part for part in raw.split("/") if part)
    # 去掉常见版本后缀尝试更宽匹配（如 "-20241119"、":free"）
    trimmed = re.sub(r"[-:]\d{4,8}$", "", keys[-1])
    if trimmed != keys[-1]:
        keys.append(trimmed)
    keys.append("default")
    # 去重保序
    seen: set[str] = set()
    ordered = []
    for k in keys:
        if k not in seen:
            seen.add(k)
            ordered.append(k)
    return ordered


def pricing_for(model: str) -> tuple[float, float, str]:
    """返回 (每百万输入 token 单价, 每百万输出 token 单价,所用定价 key)。"""
    for key in _model_keys(model):
        if key in _PRICING:
            return _PRICING[key][0], _PRICING[key][1], key
    d = _PRICING["default"]
    return d[0], d[1], "default"


def compute_cost(model: str, prompt_tokens: int, completion_tokens: int) -> tuple[float, float, float, str]:
    """按定价表折算成本（USD），返回 (input_cost, output_cost, total_cost, pricing_key)。"""
    pin, pout, key = pricing_for(model)
    input_cost = prompt_tokens / 1_000_000 * pin
    output_cost = completion_tokens / 1_000_000 * pout
    return round(input_cost, 6), round(output_cost, 6), round(input_cost + output_cost, 6), key


def extract_usage(response) -> dict:
    """从模型响应（chat 的返回 dict 或流式 done 载荷）提取 usage。

    兼容 OpenAI 标准（prompt_tokens/completion_tokens/total_tokens）与
    DeepSeek 风格（completion_tokens_details.reasoning_tokens）。
    未找到 usage 时返回空 dict。
    """
    if not isinstance(response, dict):
        return {}
    usage = response.get("usage")
    if not isinstance(usage, dict):
        return {}
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    total = usage.get("total_tokens")
    reasoning = 0
    details = usage.get("completion_tokens_details")
    if isinstance(details, dict):
        rt = details.get("reasoning_tokens")
        if isinstance(rt, int):
            reasoning = rt
    result: dict = {}
    if isinstance(prompt, int):
        result["prompt_tokens"] = prompt
    if isinstance(completion, int):
        result["completion_tokens"] = completion
        if reasoning:
            result["reasoning_tokens"] = reasoning
    if isinstance(total, int):
        result["total_tokens"] = total
    elif "prompt_tokens" in result and "completion_tokens" in result:
        result["total_tokens"] = result["prompt_tokens"] + result["completion_tokens"]
    return result


def estimate_usage(messages: list[dict], response_text: str = "") -> dict:
    """上游未返回 usage 时的本地估算（estimated=1）。"""
    from app.services.context import messages_tokens

    prompt = messages_tokens(messages) + _ESTIMATE_OVERHEAD_TOKENS
    completion = estimate_tokens(response_text) if response_text else 0
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
        "estimated": 1,
    }


def record_usage(
    db: Session | None,
    session_factory=None,
    *,
    firm_id: int | None,
    user_id: int | None,
    scope_type: str,
    scope_id: int | None,
    kind: str = "chat",
    model: str = "",
    provider: str = "",
    base_url: str = "",
    tool_name: str | None = None,
    message_id: int | None = None,
    turn_id: int | None = None,
    attempt_no: int = 1,
    status: str = "success",
    usage: dict,
    duration_ms: int = 0,
) -> int | None:
    """写一条用量账本（不 commit，由调用方决定事务；内部带重试与静默失败）。"""
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    reasoning = int(usage.get("reasoning_tokens") or 0)
    total = int(usage.get("total_tokens") or (prompt + completion))
    estimated = int(usage.get("estimated") or 0)
    input_cost, output_cost, total_cost, pkey = compute_cost(model, prompt, completion)

    def _write(session: Session) -> int:
        row = TokenUsageRecord(
            firm_id=firm_id,
            user_id=user_id,
            scope_type=str(scope_type)[:30],
            scope_id=scope_id,
            kind=str(kind)[:30],
            goal_id=None,  # 由调用方按需补充或聚合时 JOIN
            project_id=None,
            model=str(model)[:160],
            provider=str(provider)[:60],
            base_url=str(base_url)[:300],
            tool_name=(str(tool_name)[:120] if tool_name else None),
            message_id=message_id,
            turn_id=turn_id,
            attempt_no=attempt_no,
            status=str(status)[:20],
            prompt_tokens=prompt,
            completion_tokens=completion,
            reasoning_tokens=reasoning,
            total_tokens=total,
            estimated=estimated,
            input_cost=input_cost,
            output_cost=output_cost,
            total_cost=total_cost,
            pricing_version=pkey,
            duration_ms=int(duration_ms or 0),
            created_at=utcnow(),
        )
        session.add(row)
        session.flush()
        return row.id

    for attempt in range(3):
        try:
            if session_factory is not None:
                with session_factory() as session:
                    return _write(session)
            if db is not None:
                return _write(db)
            return None
        except OperationalError:
            if attempt >= 2:
                log.warning("token usage record write failed (scope %s:%s)", scope_type, scope_id, exc_info=True)
                return None
        except Exception:  # noqa: BLE001
            log.warning("token usage record write failed (scope %s:%s)", scope_type, scope_id, exc_info=True)
            return None
    return None


def record_usage_from_log(app_state, log_row: LLMRequestLog, *, user_id: int | None = None,
                          goal_id: int | None = None, project_id: int | None = None,
                          tool_name: str | None = None) -> int | None:
    """从已有的 LLMRequestLog 行提取 usage 并落账本（独立短事务）。"""
    response = log_row.response_body if isinstance(log_row.response_body, dict) else {}
    usage = extract_usage(response)
    if not usage:
        # 从请求体消息估算
        body = log_row.request_body if isinstance(log_row.request_body, dict) else {}
        msgs = body.get("messages") or []
        text = ""
        if isinstance(response, dict):
            text = str(response.get("content") or "")
        if msgs or text:
            usage = estimate_usage(msgs, text)
        else:
            return None
    try:
        with app_state.session_factory() as db:
            row = TokenUsageRecord(
                firm_id=log_row.firm_id,
                user_id=user_id,
                scope_type=str(log_row.scope_type)[:30],
                scope_id=log_row.scope_id,
                kind=str(log_row.kind)[:30],
                goal_id=goal_id,
                project_id=project_id,
                model=str(log_row.model or "")[:160],
                provider=str(log_row.provider or "")[:60],
                base_url=str(log_row.base_url or "")[:300],
                tool_name=(str(tool_name)[:120] if tool_name else None),
                message_id=log_row.message_id,
                turn_id=log_row.turn_id,
                attempt_no=int(log_row.attempt_no or 1),
                status=str(log_row.status or "success")[:20],
                prompt_tokens=int(usage.get("prompt_tokens") or 0),
                completion_tokens=int(usage.get("completion_tokens") or 0),
                reasoning_tokens=int(usage.get("reasoning_tokens") or 0),
                total_tokens=int(usage.get("total_tokens")
                                 or (usage.get("prompt_tokens") or 0) + (usage.get("completion_tokens") or 0)),
                estimated=int(usage.get("estimated") or 0),
                duration_ms=int(log_row.duration_ms or 0),
                created_at=log_row.created_at or utcnow(),
            )
            ic, oc, tc, pkey = compute_cost(row.model, row.prompt_tokens, row.completion_tokens)
            row.input_cost, row.output_cost, row.total_cost, row.pricing_version = ic, oc, tc, pkey
            db.add(row)
            db.commit()
            return row.id
    except Exception:  # noqa: BLE001
        log.warning("token usage record from log failed", exc_info=True)
        return None


# ---------- 多维聚合 ----------

_ALLOWED_DIMENSIONS = {
    "firm_id", "user_id", "scope_type", "scope_id", "kind", "model", "provider",
    "tool_name", "goal_id", "project_id", "status",
}
_TIME_BUCKETS = {"hour", "day", "week", "month"}


def aggregate_usage(
    db: Session,
    *,
    firm_id: int | None = None,
    user_id: int | None = None,
    scope_type: str | None = None,
    scope_id: int | None = None,
    kind: str | None = None,
    model: str | None = None,
    goal_id: int | None = None,
    project_id: int | None = None,
    tool_name: str | None = None,
    status: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    group_by: list[str] | None = None,
    time_bucket: str | None = None,
) -> dict:
    """多维 token 用量与成本聚合。

    group_by 可任选维度：firm_id/user_id/scope_type/scope_id/kind/model/provider/
    tool_name/goal_id/project_id/status；time_bucket ∈ hour/day/week/month 时额外按
    created_at 的时间桶分组。过滤条件全部可选。返回 {totals: {...}, groups: [...]}。
    """
    conds = []
    if firm_id is not None:
        conds.append(TokenUsageRecord.firm_id == firm_id)
    if user_id is not None:
        conds.append(TokenUsageRecord.user_id == user_id)
    if scope_type:
        conds.append(TokenUsageRecord.scope_type == scope_type)
    if scope_id is not None:
        conds.append(TokenUsageRecord.scope_id == scope_id)
    if kind:
        conds.append(TokenUsageRecord.kind == kind)
    if model:
        conds.append(TokenUsageRecord.model == model)
    if goal_id is not None:
        conds.append(TokenUsageRecord.goal_id == goal_id)
    if project_id is not None:
        conds.append(TokenUsageRecord.project_id == project_id)
    if tool_name:
        conds.append(TokenUsageRecord.tool_name == tool_name)
    if status:
        conds.append(TokenUsageRecord.status == status)
    if since is not None:
        conds.append(TokenUsageRecord.created_at >= since)
    if until is not None:
        conds.append(TokenUsageRecord.created_at <= until)

    total_q = db.query(
        func.count(TokenUsageRecord.id).label("requests"),
        func.coalesce(func.sum(TokenUsageRecord.prompt_tokens), 0).label("prompt_tokens"),
        func.coalesce(func.sum(TokenUsageRecord.completion_tokens), 0).label("completion_tokens"),
        func.coalesce(func.sum(TokenUsageRecord.reasoning_tokens), 0).label("reasoning_tokens"),
        func.coalesce(func.sum(TokenUsageRecord.total_tokens), 0).label("total_tokens"),
        func.coalesce(func.sum(TokenUsageRecord.input_cost), 0.0).label("input_cost"),
        func.coalesce(func.sum(TokenUsageRecord.output_cost), 0.0).label("output_cost"),
        func.coalesce(func.sum(TokenUsageRecord.total_cost), 0.0).label("total_cost"),
        func.sum(case((TokenUsageRecord.estimated == 1, 1), else_=0)).label("estimated_requests"),
    ).filter(*conds)
    totals_row = total_q.one()
    totals = {
        "requests": int(totals_row.requests or 0),
        "prompt_tokens": int(totals_row.prompt_tokens or 0),
        "completion_tokens": int(totals_row.completion_tokens or 0),
        "reasoning_tokens": int(totals_row.reasoning_tokens or 0),
        "total_tokens": int(totals_row.total_tokens or 0),
        "input_cost": round(float(totals_row.input_cost or 0.0), 6),
        "output_cost": round(float(totals_row.output_cost or 0.0), 6),
        "total_cost": round(float(totals_row.total_cost or 0.0), 6),
        "estimated_requests": int(totals_row.estimated_requests or 0),
    }

    groups: list[dict] = []
    dims = [d for d in (group_by or []) if d in _ALLOWED_DIMENSIONS]
    if time_bucket in _TIME_BUCKETS:
        fmt = {"hour": "%Y-%m-%d %H:00", "day": "%Y-%m-%d",
               "week": "%Y-%W", "month": "%Y-%m"}[time_bucket]
        bucket = func.strftime(fmt, TokenUsageRecord.created_at).label("time_bucket")
        dims_with_bucket = dims + [bucket]
    else:
        dims_with_bucket = list(dims)

    if dims_with_bucket:
        cols = [getattr(TokenUsageRecord, d) for d in dims]
        if time_bucket in _TIME_BUCKETS:
            cols = cols + [bucket]
        agg_cols = [
            func.count(TokenUsageRecord.id).label("requests"),
            func.coalesce(func.sum(TokenUsageRecord.prompt_tokens), 0).label("prompt_tokens"),
            func.coalesce(func.sum(TokenUsageRecord.completion_tokens), 0).label("completion_tokens"),
            func.coalesce(func.sum(TokenUsageRecord.reasoning_tokens), 0).label("reasoning_tokens"),
            func.coalesce(func.sum(TokenUsageRecord.total_tokens), 0).label("total_tokens"),
            func.coalesce(func.sum(TokenUsageRecord.input_cost), 0.0).label("input_cost"),
            func.coalesce(func.sum(TokenUsageRecord.output_cost), 0.0).label("output_cost"),
            func.coalesce(func.sum(TokenUsageRecord.total_cost), 0.0).label("total_cost"),
            func.sum(case((TokenUsageRecord.estimated == 1, 1), else_=0)).label("estimated_requests"),
        ]
        q = db.query(*cols, *agg_cols).filter(*conds)
        if cols:
            q = q.group_by(*cols)
        if time_bucket in _TIME_BUCKETS:
            q = q.group_by(bucket)
            q = q.order_by(bucket)
        rows = q.all()
        for r in rows:
            item = {}
            for d in dims:
                item[d] = getattr(r, d)
            if time_bucket in _TIME_BUCKETS:
                item["time_bucket"] = getattr(r, "time_bucket")
            item.update({
                "requests": int(r.requests or 0),
                "prompt_tokens": int(r.prompt_tokens or 0),
                "completion_tokens": int(r.completion_tokens or 0),
                "reasoning_tokens": int(r.reasoning_tokens or 0),
                "total_tokens": int(r.total_tokens or 0),
                "input_cost": round(float(r.input_cost or 0.0), 6),
                "output_cost": round(float(r.output_cost or 0.0), 6),
                "total_cost": round(float(r.total_cost or 0.0), 6),
                "estimated_requests": int(r.estimated_requests or 0),
            })
            groups.append(item)

    return {"pricing_version": PRICING_VERSION, "totals": totals, "groups": groups}
