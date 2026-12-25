"""Prompt budget helpers shared by the real-agent integrations.

Rough token estimation (CJK chars ≈ 1 token, other chars ≈ 1/3.6 token) keeps
prompts inside the model context window without pulling in a tokenizer
dependency. ``fit_context`` / ``clip_text`` shrink oversized payloads first so
that providers are not asked to reject them in the first place.
"""

from __future__ import annotations

import json
import re

from app.providers.llm import content_text

_CJK = re.compile(r"[\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")
TRUNC_MARK_TAIL = "\n…（内容过长，已截断）…"
TRUNC_MARK_HEAD = "…（内容过长，已截断）…\n"
# 每次请求的协议 / 传输额外开销估算（角色包装、工具调用格式、服务端模板等），与消息条数无关
PROTOCOL_OVERHEAD = 900
# 单条工具输出默认字符上限（与 agent.MAX_TOOL_OUTPUT 一致，避免循环导入）
DEFAULT_TOOL_MAX_CHARS = 16000
# 剩余窗口已耗尽时，工具输出进入上下文前替换为该明确标记
TOOL_OUTPUT_SUPPRESSED = "[输出因上下文窗口不足已抑制]"
# 上下文用量预警阈值（百分比）
CONTEXT_WARNING_PERCENT = 70
CONTEXT_CRITICAL_PERCENT = 90
DEFAULT_COMPACT_RATIO = 0.75


def estimate_tokens(text: str) -> int:
    text = text or ""
    if not text:
        return 0
    cjk = len(_CJK.findall(text))
    other = len(text) - cjk
    return int(cjk * 1.05 + other / 3.6) + 1


def messages_tokens(messages: list[dict]) -> int:
    return sum(estimate_tokens(content_text(m.get("content", ""))) + 6 for m in messages)


def thinking_tokens_of(messages: list[dict]) -> int:
    """最近一条带思考过程的助手消息的思考 token 估算。

    四个对话框（草稿 / 协调者 / 专家 / 实验 Agent）都不会把 reasoning 发回上游，
    因此思考不计入上下文占用的 used / parts，只作独立展示与输出预留使用。
    """
    for msg in reversed(messages or []):
        if not isinstance(msg, dict) or (msg.get("role") or "") != "assistant":
            continue
        text = msg.get("reasoning")
        if isinstance(text, str) and text.strip():
            return estimate_tokens(text)
    return 0


def output_reserve(max_output_tokens: int, thinking_tokens: int = 0) -> int:
    """输出预留：回答与思考共享同一份输出预算，取两者较大值（思考为 0 时即原值）。"""
    return max(int(max_output_tokens or 0), int(thinking_tokens or 0))


def input_tokens_estimate(messages: list[dict], tools: list[dict] | None = None) -> int:
    """估算一次请求的输入 token：工具定义 JSON + 每条消息 content / tool_calls（+8）。"""
    total = estimate_tokens(json.dumps(tools, ensure_ascii=False)) if tools else 0
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        total += estimate_tokens(content_text(msg.get("content")))
        total += estimate_tokens(json.dumps(msg.get("tool_calls") or [], ensure_ascii=False))
        total += 8
    return total


def context_overflow_message(window: int, input_tokens: int, output_reserve: int) -> str:
    """输入 + 协议开销 + 输出预留超过窗口时返回可读错误，否则返回空串。"""
    window = int(window or 0)
    if window <= 0:
        return ""
    if int(input_tokens) + PROTOCOL_OVERHEAD + int(output_reserve) <= window:
        return ""
    return (
        f"上下文仍超出窗口：估算输入 {int(input_tokens)} + 协议开销 {PROTOCOL_OVERHEAD} + "
        f"输出预留 {int(output_reserve)} > 窗口 {window}。"
        "请调大上下文窗口、调小最大输出，或清理历史。"
    )


# 超窗恢复时单条工具输出可被截断到的最小 token 数（下限，避免截成空壳）
TRUNCATED_TOOL_MIN_TOKENS = 80


def truncate_largest_tool_messages(
    messages: list[dict],
    *,
    window: int,
    tools: list[dict] | None = None,
    output_reserve: int = 0,
    min_tokens: int = TRUNCATED_TOOL_MIN_TOKENS,
) -> tuple[list[dict], int]:
    """请求即将超窗时的兜底恢复：反复把最大的 role=tool 消息 content 截半（保留前部+截断标记）。

    只改 role=tool 消息的 content（不改 system / user / assistant，不删消息、不破坏
    assistant tool_calls 与 tool 结果的配对）；不改动入参列表本身。
    满足 input_tokens_estimate(messages, tools) + PROTOCOL_OVERHEAD + output_reserve <= window
    或没有可截断的 tool 消息（单条已 <= min_tokens 或截断不再减小估算）时停止。
    返回 (新消息列表, 被截断的消息条数)。
    """
    window = int(window or 0)
    if window <= 0:
        return list(messages or []), 0
    result = [dict(m) if isinstance(m, dict) else m for m in (messages or [])]
    min_tokens = max(1, int(min_tokens or TRUNCATED_TOOL_MIN_TOKENS))
    truncated_indices: set[int] = set()
    exhausted: set[int] = set()
    reserve = int(output_reserve or 0)

    def _over() -> bool:
        total = input_tokens_estimate(result, tools) + PROTOCOL_OVERHEAD + reserve
        return total > window

    # 每次最多截断一条消息，条数上限防止异常输入导致死循环
    for _ in range(500):
        if not _over():
            break
        best_idx = -1
        best_tokens = 0
        for i, msg in enumerate(result):
            if not isinstance(msg, dict) or (msg.get("role") or "") != "tool" or i in exhausted:
                continue
            cur = estimate_tokens(str(msg.get("content") or ""))
            if cur > best_tokens:
                best_tokens, best_idx = cur, i
        if best_idx < 0 or best_tokens <= min_tokens:
            break
        msg = result[best_idx]
        old_text = str(msg.get("content") or "")
        half = max(min_tokens, best_tokens // 2)
        new_text = clip_text(old_text, half)
        if not new_text or new_text == old_text or estimate_tokens(new_text) >= best_tokens:
            exhausted.add(best_idx)
            continue
        updated = dict(msg)
        updated["content"] = new_text
        result[best_idx] = updated
        truncated_indices.add(best_idx)
    return result, len(truncated_indices)


def fit_tool_messages_to_window(
    messages: list[dict],
    *,
    window: int,
    tools: list[dict] | None = None,
    output_reserve: int = 0,
    min_tokens: int = TRUNCATED_TOOL_MIN_TOKENS,
) -> tuple[list[dict], int, str]:
    """一次性的超窗恢复：调用 truncate_largest_tool_messages 后重算硬校验。

    返回 (消息列表, 截断条数, context_overflow_message 结果)。未超窗时不截断、原样返回。
    调用方只在 overflow 分支调用一次即可（内部循环只做消息截断，不重复发起请求）。
    """
    overflow = context_overflow_message(window, input_tokens_estimate(messages, tools), output_reserve)
    if not overflow:
        return list(messages or []), 0, ""
    truncated, count = truncate_largest_tool_messages(
        messages, window=window, tools=tools, output_reserve=output_reserve, min_tokens=min_tokens,
    )
    overflow = context_overflow_message(window, input_tokens_estimate(truncated, tools), output_reserve)
    return (truncated if count else list(messages or [])), count, overflow


def context_calc(
    window: int, thinking: int, max_output: int, budget: int, ratio: float,
) -> dict | None:
    """界面「计算方式」说明：窗口 − 协议开销 − 输出预留 = 输入预算；无有效预算时返回 None。"""
    window = int(window or 0)
    budget = int(budget or 0)
    if window <= 0 or budget <= 0:
        return None
    max_output = int(max_output or 0)
    thinking = int(thinking or 0)
    return {
        "window": window,
        "protocol": PROTOCOL_OVERHEAD,
        "max_output": max_output,
        "thinking": thinking,
        "output_reserve": output_reserve(max_output, thinking),
        "input_budget": budget,
        "compact_ratio": float(ratio or 0),
    }


def remaining_context_tokens(
    window: int,
    messages: list[dict],
    tools: list[dict] | None = None,
    reserve: int = 0,
) -> int | None:
    """当前请求还剩多少输入 token 可用（窗口 − 协议开销 − 输出预留 − 已用输入）。

    窗口未知（<= 0）时返回 None，调用方据此保持原有行为。
    """
    window = int(window or 0)
    if window <= 0:
        return None
    return window - PROTOCOL_OVERHEAD - int(reserve or 0) - input_tokens_estimate(messages, tools)


def dynamic_tool_budget(remaining_tokens: int | None, max_chars: int = DEFAULT_TOOL_MAX_CHARS) -> int:
    """按当前剩余上下文窗口收紧单条工具输出的字符上限。

    - 窗口未知（None）：保持原上限；
    - 剩余窗口充裕：保持原上限（不改变原输出）；
    - 剩余窗口紧张：按剩余 token 收紧（CJK 最坏约 1 token/字符，再留 20% 余量）；
    - 剩余 <= 0：返回 0，表示应抑制该输出。
    """
    max_chars = max(0, int(max_chars or 0))
    if remaining_tokens is None:
        return max_chars
    remaining = int(remaining_tokens)
    if remaining <= 0:
        return 0
    allowance = int(remaining * 0.8)
    return max(0, min(max_chars, allowance))


def clip_tool_output(
    text: str,
    remaining_tokens: int | None,
    max_chars: int = DEFAULT_TOOL_MAX_CHARS,
) -> str:
    """把即将进入上下文的工具输出按剩余窗口动态截断，保留现有截断标记。"""
    text = text or ""
    if remaining_tokens is not None and int(remaining_tokens) <= 0:
        return TOOL_OUTPUT_SUPPRESSED
    budget = dynamic_tool_budget(remaining_tokens, max_chars)
    if len(text) <= budget:
        return text
    if budget <= 0:
        return TOOL_OUTPUT_SUPPRESSED
    if budget <= len(TRUNC_MARK_TAIL):
        return text[:budget]
    return text[: budget - len(TRUNC_MARK_TAIL)] + TRUNC_MARK_TAIL


def context_warning_fields(percent: float, compact_ratio: float = DEFAULT_COMPACT_RATIO) -> dict:
    """上下文用量统一预警字段（70% 提示；达到压缩触发比例或 90% 为严重）。"""
    pct = float(percent or 0)
    ratio = float(compact_ratio or 0)
    if ratio <= 0:
        ratio = DEFAULT_COMPACT_RATIO
    if pct >= ratio * 100 or pct >= CONTEXT_CRITICAL_PERCENT:
        level = "critical"
    elif pct >= CONTEXT_WARNING_PERCENT:
        level = "warn"
    else:
        level = "ok"
    return {
        "warning": level != "ok",
        "warning_level": level,
        "warning_threshold": CONTEXT_WARNING_PERCENT,
    }


def clip_text(text: str, max_tokens: int, *, keep_tail: bool = False) -> str:
    """Shorten ``text`` to roughly ``max_tokens`` and leave an explicit truncation marker."""
    text = text or ""
    if estimate_tokens(text) <= max_tokens:
        return text
    mark = TRUNC_MARK_HEAD if keep_tail else TRUNC_MARK_TAIL
    budget = max(8, max_tokens - estimate_tokens(mark))
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        seg = text[-mid:] if keep_tail else text[:mid]
        if estimate_tokens(seg) <= budget:
            lo = mid
        else:
            hi = mid - 1
    if lo == 0:
        return mark.strip()
    return (mark + text[-lo:]) if keep_tail else (text[:lo] + mark)


def _largest_list(obj):
    """Return ``(parent, key, items)`` for the list with the largest JSON serialization."""
    best = None
    best_size = 0

    def walk(node):
        nonlocal best, best_size
        if isinstance(node, dict):
            for k, v in node.items():
                if isinstance(v, list) and len(v) > 1:
                    size = len(json.dumps(v, ensure_ascii=False, default=str))
                    if size > best_size:
                        best, best_size = (node, k, v), size
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(obj)
    return best


def fit_context(ctx: dict, max_tokens: int) -> str:
    """Serialize ``ctx`` to JSON, shrinking its biggest lists until it fits ``max_tokens``."""
    data = json.loads(json.dumps(ctx, ensure_ascii=False, default=str))
    text = json.dumps(data, ensure_ascii=False, indent=1)
    while estimate_tokens(text) > max_tokens:
        target = _largest_list(data)
        if target is None:
            break
        parent, key, items = target
        parent[key] = items[: max(1, len(items) // 2)]
        text = json.dumps(data, ensure_ascii=False, indent=1)
    if estimate_tokens(text) > max_tokens:
        text = clip_text(text, max_tokens)
    return text
