"""Prompt budget helpers shared by the real-agent integrations.

Rough token estimation (CJK chars ≈ 1 token, other chars ≈ 1/3.6 token) keeps
prompts inside the model context window without pulling in a tokenizer
dependency. ``fit_context`` / ``clip_text`` shrink oversized payloads first so
that providers are not asked to reject them in the first place.
"""

from __future__ import annotations

import json
import re

_CJK = re.compile(r"[\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")
TRUNC_MARK_TAIL = "\n…（内容过长，已截断）…"
TRUNC_MARK_HEAD = "…（内容过长，已截断）…\n"


def estimate_tokens(text: str) -> int:
    text = text or ""
    if not text:
        return 0
    cjk = len(_CJK.findall(text))
    other = len(text) - cjk
    return int(cjk * 1.05 + other / 3.6) + 1


def messages_tokens(messages: list[dict]) -> int:
    return sum(estimate_tokens(str(m.get("content", ""))) + 6 for m in messages)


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
