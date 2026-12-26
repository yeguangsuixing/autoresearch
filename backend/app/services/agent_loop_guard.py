"""Agent 工具调用/流式输出循环守卫（Loop Guard）。

检测并处理：
- 相同工具 + 相同参数连续/窗口内重复调用（忽略 purpose 等元信息字段）；
- period 2–4 的 A-B-A-B 循环（如 A,B,A,B,A,B）；
- 相同调用连续返回相同结果；
- 单次响应内 reasoning/text 尾部段落重复。

处理梯度：observe/warn → block（不执行重复工具，返回错误型 tool result）→ stop（中止本回合）。
无状态全局变量：每条 Agent 回合创建一个 LoopGuard / StreamRepetitionGuard。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import deque
from dataclasses import dataclass, field

# 工具参数中的纯说明/元信息字段：模型每次改写它们不代表换了实际操作
METADATA_FIELDS = frozenset({"purpose"})


@dataclass
class LoopGuardDecision:
    action: str = "allow"  # allow | warn | block | stop
    pattern: str = ""
    message: str = ""
    signature: str = ""
    tool_name: str = ""
    count: int = 0
    details: dict = field(default_factory=dict)

    @property
    def blocked(self) -> bool:
        return self.action in ("block", "stop")


class LoopGuardStop(Exception):
    """Loop Guard 判定必须中止当前回合。"""

    def __init__(self, decision: LoopGuardDecision):
        self.decision = decision
        super().__init__(decision.message or "检测到重复循环，已中止本轮")


def _clean_value(value, *, key: str = ""):
    if key in METADATA_FIELDS:
        return None
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if str(k) in METADATA_FIELDS:
                continue
            out[str(k)] = _clean_value(v, key=str(k))
        return out
    if isinstance(value, (list, tuple)):
        return [_clean_value(v) for v in value]
    if isinstance(value, str):
        return value.strip()
    return value


def _normalize_tool_args(tool_name: str, args) -> dict:
    if not isinstance(args, dict):
        return {"__raw__": str(args or "").strip()}
    cleaned = _clean_value(args)
    if not isinstance(cleaned, dict):
        cleaned = {"__raw__": str(cleaned)}
    name = str(tool_name or "").strip()
    # 工具级参数归一化：去空白/大小写无关的搜索词、规范化路径尾部斜杠等
    for key in ("query",):
        if isinstance(cleaned.get(key), str):
            cleaned[key] = re.sub(r"\s+", " ", cleaned[key]).strip()
    for key in ("path", "cwd", "dir"):
        if isinstance(cleaned.get(key), str) and len(cleaned[key]) > 1:
            val = cleaned[key].strip()
            if val.endswith("/") and val != "/":
                val = val.rstrip("/")
            cleaned[key] = val
    if name in ("run_bash", "bash") and isinstance(cleaned.get("command"), str):
        cleaned["command"] = cleaned["command"].strip()
    return cleaned


def tool_call_signature(tool_name: str, args) -> str:
    """工具调用身份：工具名 + 去除元信息后的 canonical JSON。"""
    name = str(tool_name or "").strip()
    normalized = _normalize_tool_args(name, args)
    body = json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return f"{name}::{body}"


def _result_hash(ok: bool, content: str) -> str:
    text = re.sub(r"\s+", " ", str(content or "")).strip()
    return hashlib.sha256(f"{bool(ok)}|{text}".encode("utf-8", "replace")).hexdigest()


_ACTION_RANK = {"allow": 0, "warn": 1, "block": 2, "stop": 3}


class LoopGuard:
    """工具调用循环检测器；每回合一个实例。"""

    def __init__(
        self,
        *,
        surface: str = "",
        enabled: bool = True,
        warn_threshold: int = 2,
        block_threshold: int = 3,
        stop_threshold: int = 5,
        window: int = 16,
        window_warn: int = 3,
        window_block: int = 4,
        window_stop: int = 6,
        cycle_warn: int = 2,
        cycle_block: int = 3,
        cycle_stop: int = 5,
        same_result_warn: int = 2,
        same_result_block: int = 3,
        same_result_stop: int = 5,
        exempt_tools: set[str] | None = None,
    ):
        self.surface = surface
        self.enabled = bool(enabled)
        self.warn_threshold = max(2, int(warn_threshold))
        self.block_threshold = max(self.warn_threshold, int(block_threshold))
        self.stop_threshold = max(self.block_threshold, int(stop_threshold))
        self.window = max(4, int(window))
        self.window_warn = max(2, int(window_warn))
        self.window_block = max(self.window_warn, int(window_block))
        self.window_stop = max(self.window_block, int(window_stop))
        self.cycle_warn = max(2, int(cycle_warn))
        self.cycle_block = max(self.cycle_warn, int(cycle_block))
        self.cycle_stop = max(self.cycle_block, int(cycle_stop))
        self.same_result_warn = max(2, int(same_result_warn))
        self.same_result_block = max(self.same_result_warn, int(same_result_block))
        self.same_result_stop = max(self.same_result_block, int(same_result_stop))
        self.exempt_tools = {str(t).strip() for t in (exempt_tools or set()) if str(t).strip()}
        self._calls: deque[str] = deque(maxlen=self.window)
        self._last_sig = ""
        self._consecutive = 0
        self._result_state: dict[str, tuple[str, int]] = {}

    def reset(self) -> None:
        self._calls.clear()
        self._last_sig = ""
        self._consecutive = 0
        self._result_state.clear()

    def _level(self, count: int, warn: int, block: int, stop: int) -> str:
        if count >= stop:
            return "stop"
        if count >= block:
            return "block"
        if count >= warn:
            return "warn"
        return "allow"

    def _tail_cycle_count(self, sig: str) -> tuple[int, int]:
        seq = list(self._calls)
        best_cycles = 0
        best_period = 0
        for period in range(2, 5):
            if len(seq) < period * 2:
                continue
            pattern = seq[-period:]
            if len(set(pattern)) == 1 or pattern[-1] != sig:
                continue
            cycles = 1
            idx = len(seq) - period
            while idx - period >= 0 and seq[idx - period:idx] == pattern:
                cycles += 1
                idx -= period
            if cycles > best_cycles:
                best_cycles = cycles
                best_period = period
        return best_cycles, best_period

    def _message(self, action: str, pattern: str, tool: str, count: int, extra: str = "") -> str:
        if action == "stop":
            return (
                f"检测到工具调用循环（{pattern}）：工具 {tool} 已重复 {count} 次且无实质进展，"
                "平台已中止本轮。请调整策略后重新发起。"
            )
        if action == "block":
            return (
                f"[Loop Guard] 已阻止重复工具调用（{pattern}）：{tool} 已重复 {count} 次相同调用。"
                "请不要再次以相同参数调用该工具；改用其他工具/参数，或直接基于已知信息给出结论。"
            )
        return (
            f"[Loop Guard] 你已重复调用工具 {tool} {count} 次（{pattern}）。"
            "请检查是否陷入循环；下一轮请换方法或直接给出结论。"
        )

    def observe_tool_call(self, tool_name: str, args) -> LoopGuardDecision:
        """在真正执行工具前调用；返回 allow / warn / block / stop。"""
        name = str(tool_name or "").strip()
        if not self.enabled or not name or name in self.exempt_tools:
            return LoopGuardDecision(action="allow", tool_name=name)
        sig = tool_call_signature(name, args)
        self._calls.append(sig)
        if sig == self._last_sig:
            self._consecutive += 1
        else:
            self._consecutive = 1
            self._last_sig = sig
        window_count = sum(1 for item in self._calls if item == sig)
        cycles, period = self._tail_cycle_count(sig)
        prev_result_count = 0
        prev_state = self._result_state.get(sig)
        if prev_state is not None:
            prev_result_count = int(prev_state[1])

        candidates: list[tuple[int, int, str, str]] = []
        # (rank, count, pattern, extra)
        level = self._level(self._consecutive, self.warn_threshold, self.block_threshold, self.stop_threshold)
        if level != "allow":
            candidates.append((_ACTION_RANK[level], self._consecutive, f"相同调用连续 {self._consecutive} 次", ""))
        level = self._level(window_count, self.window_warn, self.window_block, self.window_stop)
        if level != "allow":
            candidates.append((_ACTION_RANK[level], window_count, f"最近 {self.window} 次调用中相同调用 {window_count} 次", ""))
        level = self._level(cycles, self.cycle_warn, self.cycle_block, self.cycle_stop)
        if level != "allow" and period:
            candidates.append((_ACTION_RANK[level], cycles, f"周期 {period} 的循环重复 {cycles} 轮", ""))
        level = self._level(prev_result_count, self.same_result_warn, self.same_result_block, self.same_result_stop)
        if level != "allow":
            candidates.append((_ACTION_RANK[level], prev_result_count, f"相同调用连续返回相同结果 {prev_result_count} 次", ""))
        if not candidates:
            return LoopGuardDecision(action="allow", tool_name=name, signature=sig, count=self._consecutive)
        rank, count, pattern, extra = max(candidates, key=lambda item: (item[0], item[1]))
        action = {1: "warn", 2: "block", 3: "stop"}.get(rank, "allow")
        message = self._message(action, pattern, name, count, extra)
        return LoopGuardDecision(
            action=action,
            pattern=pattern,
            message=message,
            signature=sig,
            tool_name=name,
            count=count,
            details={
                "surface": self.surface,
                "consecutive": self._consecutive,
                "window_count": window_count,
                "cycle_count": cycles,
                "cycle_period": period,
                "previous_result_streak": prev_result_count,
            },
        )

    def record_tool_result(self, signature: str, ok: bool, content: str) -> str:
        """记录本次工具结果；返回建议追加到工具结果末尾的提醒（无则空串）。"""
        if not self.enabled or not signature:
            return ""
        digest = _result_hash(ok, content)
        prev = self._result_state.get(signature)
        if prev is not None and prev[0] == digest:
            count = prev[1] + 1
        else:
            count = 1
        self._result_state[signature] = (digest, count)
        if count >= self.same_result_warn:
            name = signature.split("::", 1)[0]
            if count >= self.same_result_stop:
                # 已超过硬阈值：下一轮观察时通常会触发 block/stop；这里给出明确提醒
                return (
                    f"[Loop Guard] 工具 {name} 已连续 {count} 次返回完全相同的结果，"
                    "继续重复不会有进展；请立即换方案或给出结论。"
                )
            return (
                f"[Loop Guard] 工具 {name} 已连续 {count} 次返回相同结果。"
                "请确认是否在重复无效操作；下一轮请换方法，避免继续相同调用。"
            )
        return ""


def detect_repeated_tail(
    text: str,
    *,
    min_period: int = 20,
    max_period: int = 1000,
    min_repeats: int = 8,
    min_chars: int = 2000,
    min_distinct_chars: int = 8,
) -> dict | None:
    """检测文本尾部是否存在连续重复段落；返回 {period, repeats, chars} 或 None。"""
    raw = str(text or "")
    n = len(raw)
    if n < min_chars:
        return None
    upper = min(max_period, n)
    for period in range(min_period, upper + 1):
        repeats = max(min_repeats, (min_chars + period - 1) // period)
        if period * repeats > n:
            continue
        unit = raw[-period:]
        if len(set(unit)) < min_distinct_chars:
            continue
        if raw.endswith(unit * repeats):
            return {"period": period, "repeats": repeats, "chars": period * repeats}
    return None


class StreamRepetitionGuard:
    """单次响应内的 reasoning/text 重复检测（流式，按通道独立累计）。"""

    def __init__(
        self,
        *,
        min_period: int = 20,
        max_period: int = 1000,
        min_repeats: int = 8,
        min_chars: int = 2000,
        min_distinct_chars: int = 8,
        check_every: int = 2048,
        sample_chars: int = 16000,
    ):
        self.min_period = min_period
        self.max_period = max_period
        self.min_repeats = min_repeats
        self.min_chars = min_chars
        self.min_distinct_chars = min_distinct_chars
        self.check_every = max(256, int(check_every))
        self.sample_chars = max(sample_chars, max_period * min_repeats)
        self._buffers: dict[str, str] = {}
        self._checked: dict[str, int] = {}

    def feed(self, channel: str, delta: str) -> dict | None:
        if not delta:
            return None
        buf = self._buffers.get(channel, "") + str(delta)
        if len(buf) > self.sample_chars:
            buf = buf[-self.sample_chars:]
        self._buffers[channel] = buf
        if len(buf) < self.min_chars:
            return None
        last_checked = self._checked.get(channel, 0)
        if len(buf) - last_checked < self.check_every:
            return None
        self._checked[channel] = len(buf)
        return detect_repeated_tail(
            buf, min_period=self.min_period, max_period=self.max_period,
            min_repeats=self.min_repeats, min_chars=self.min_chars,
            min_distinct_chars=self.min_distinct_chars,
        )

    def finish(self, channel: str) -> dict | None:
        buf = self._buffers.get(channel, "")
        if len(buf) < self.min_chars:
            return None
        return detect_repeated_tail(
            buf, min_period=self.min_period, max_period=self.max_period,
            min_repeats=self.min_repeats, min_chars=self.min_chars,
            min_distinct_chars=self.min_distinct_chars,
        )


def stream_stop_decision(channel: str, info: dict) -> LoopGuardDecision:
    period = int(info.get("period") or 0)
    repeats = int(info.get("repeats") or 0)
    chars = int(info.get("chars") or 0)
    label = "思考内容" if channel == "reasoning" else "输出内容"
    return LoopGuardDecision(
        action="stop",
        pattern=f"{channel}_repetition",
        message=(
            f"检测到模型{label}重复（{period} 字符片段连续重复 {repeats} 次，共 {chars} 字符），"
            "平台已中止本轮以避免继续消耗 token。"
        ),
        count=repeats,
        details={"channel": channel, "period": period, "repeats": repeats, "chars": chars},
    )
