"""动态上下文裁剪（参考 oh-my-opencode 的 Dynamic Context Pruning）。

只裁剪模型可见的旧工具结果与旧写入参数，不删除消息、不改 user/assistant 正文，
保证 assistant.tool_calls 与 role=tool 的配对完整：
1. 去重工具调用：同一工具 + 同一参数再次调用时，较早那次的结果替换为占位符；
2. 被后续读取/写入覆盖的写入：write_file / edit_file 之后又读取或写同一路径时，
   省略较早调用的文件内容参数（保留 path）；
3. 失败工具输出清理：超过 purge_error_turns 轮的失败输出替换为占位符；
最近 keep_turns 轮（按 user 消息分组的轮次）的工具输出保持不变。
"""

from __future__ import annotations

import json

TOOL_PRUNED_DUPLICATE = "[重复工具调用结果已清理：见后续相同参数调用]"
TOOL_PRUNED_ERROR = "[较早的失败工具输出已清理]"
WRITE_CONTENT_OMITTED = "[写入内容已省略：该文件后续被读取或写入覆盖]"
MISSING_TOOL_RESULT_PLACEHOLDER = "[该工具调用未返回结果（平台已修复消息序列）]"

# 最近 keep_turns 轮的工具输出保持不变
DEFAULT_KEEP_TURNS = 3
# 失败工具输出超过 purge_error_turns 轮后清理
DEFAULT_PURGE_ERROR_TURNS = 5
# 写入类工具：参数中的文件内容可被省略
DEFAULT_WRITE_TOOLS = ("write_file", "edit_file", "write_training_contract_file")
# 读取类工具：后续读取同一路径说明旧写入内容已被覆盖
DEFAULT_READ_TOOLS = ("read_file",)
# 白名单：这些工具的结果永不被去重/清理（对应 oh-my-opencode DCP 的 protected_tools）
DEFAULT_PROTECTED_TOOLS = (
    "ask_user", "validate_training_contract", "write_training_contract_file",
    "spawn_subagent", "get_subagent", "list_subagents", "stop_subagent",
    "schedule_message", "list_scheduled_messages", "cancel_scheduled_message",
)

_ERROR_MARKERS = (
    "error", "traceback", "exception", "failed", "failure", "not found", "permission denied",
    "timeout", "timed out", "失败", "错误", "异常", "不存在", "超时", "无权限",
)


def _turn_indexes(messages: list[dict]) -> list[int]:
    turns: list[int] = []
    turn = 0
    for msg in messages:
        if isinstance(msg, dict) and msg.get("role") == "user":
            turn += 1
        turns.append(turn)
    return turns


def _parse_args(raw) -> dict | None:
    if isinstance(raw, dict):
        return dict(raw)
    if not isinstance(raw, str):
        return None
    try:
        data = json.loads(raw)
    except Exception:  # noqa: BLE001 非法 JSON 参数不参与裁剪
        return None
    return data if isinstance(data, dict) else None


def _call_signature(name: str, args: dict | None, raw: str) -> str:
    if args is not None:
        return name + "|" + json.dumps(args, ensure_ascii=False, sort_keys=True)
    return name + "|" + str(raw or "")


def _is_error_content(text: str) -> bool:
    low = str(text or "").lower()
    if not low:
        return False
    if '"ok": false' in low or '"ok":false' in low or '"ok": False' in low:
        return True
    return any(marker in low for marker in _ERROR_MARKERS)


def _clone_messages(messages: list[dict]) -> list[dict]:
    """浅拷贝消息并深拷贝 assistant.tool_calls，避免修改调用方持有的历史消息。"""
    out: list[dict] = []
    for msg in messages or []:
        if not isinstance(msg, dict):
            out.append(msg)
            continue
        item = dict(msg)
        tcs = msg.get("tool_calls")
        if isinstance(tcs, list):
            copied: list = []
            for tc in tcs:
                if not isinstance(tc, dict):
                    copied.append(tc)
                    continue
                tc_item = dict(tc)
                fn = tc.get("function")
                if isinstance(fn, dict):
                    tc_item["function"] = dict(fn)
                copied.append(tc_item)
            item["tool_calls"] = copied
        out.append(item)
    return out


def prune_tool_context(
    messages: list[dict],
    *,
    keep_turns: int = DEFAULT_KEEP_TURNS,
    purge_error_turns: int = DEFAULT_PURGE_ERROR_TURNS,
    write_tools: tuple[str, ...] = DEFAULT_WRITE_TOOLS,
    read_tools: tuple[str, ...] = DEFAULT_READ_TOOLS,
    protected_tools: tuple[str, ...] = DEFAULT_PROTECTED_TOOLS,
) -> tuple[list[dict], dict]:
    """对 OpenAI 格式消息做动态上下文裁剪，返回 (新消息列表, 统计)。

    统计键：deduped（去重清理的结果数）、superseded_writes（省略写入内容参数的调用数）、
    purged_errors（清理的失败输出数）。``protected_tools`` 中的工具结果不会被清理。
    """
    out = _clone_messages(messages)
    turns = _turn_indexes(out)
    last_turn = max(turns) if turns else 0
    keep_turns = max(1, int(keep_turns or DEFAULT_KEEP_TURNS))
    protected_from = last_turn - keep_turns + 1
    protected_set = {str(t) for t in (protected_tools or ())}
    stats = {"deduped": 0, "superseded_writes": 0, "purged_errors": 0}

    calls: list[dict] = []
    tool_msg_at: dict[str, int] = {}
    for i, msg in enumerate(out):
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        if role == "tool":
            cid = str(msg.get("tool_call_id") or "")
            if cid:
                tool_msg_at[cid] = i
        elif role == "assistant":
            for j, tc in enumerate(msg.get("tool_calls") or []):
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                name = str(fn.get("name") or "")
                if not name:
                    continue
                raw = fn.get("arguments")
                args = _parse_args(raw)
                args_text = raw if isinstance(raw, str) else json.dumps(raw or {}, ensure_ascii=False)
                calls.append({
                    "id": str(tc.get("id") or ""),
                    "name": name,
                    "args": args,
                    "raw": args_text,
                    "msg_idx": i,
                    "tc_idx": j,
                    "turn": turns[i],
                    "path": str((args or {}).get("path") or "").strip(),
                })

    def _protected(turn: int) -> bool:
        return turn >= protected_from

    # 1) 去重工具调用：同一工具 + 同一参数再次出现时，清理较早那次的结果
    groups: dict[str, list[dict]] = {}
    for call in calls:
        groups.setdefault(_call_signature(call["name"], call["args"], call["raw"]), []).append(call)
    for group in groups.values():
        if len(group) < 2:
            continue
        for call in group[:-1]:
            if _protected(call["turn"]) or call["name"] in protected_set:
                continue
            ti = tool_msg_at.get(call["id"])
            if ti is None:
                continue
            msg = out[ti]
            if str(msg.get("content") or "") == TOOL_PRUNED_DUPLICATE:
                continue
            msg["content"] = TOOL_PRUNED_DUPLICATE
            stats["deduped"] += 1

    # 2) 被后续读取/写入覆盖的写入：省略较早写入调用的文件内容参数
    for idx, call in enumerate(calls):
        if call["name"] not in write_tools or not call["path"] or call["args"] is None:
            continue
        if _protected(call["turn"]):
            continue
        superseded = any(
            (other["name"] in read_tools or other["name"] in write_tools) and other["path"] == call["path"]
            for other in calls[idx + 1:]
        )
        if not superseded:
            continue
        args = dict(call["args"])
        changed = False
        for key in ("content", "old_string", "new_string"):
            if isinstance(args.get(key), str) and args[key]:
                args[key] = WRITE_CONTENT_OMITTED
                changed = True
        if not changed:
            continue
        tc = out[call["msg_idx"]]["tool_calls"][call["tc_idx"]]
        tc["function"]["arguments"] = json.dumps(args, ensure_ascii=False)
        stats["superseded_writes"] += 1

    # 3) 失败工具输出：超过 purge_error_turns 轮后清理
    purge_after = max(1, int(purge_error_turns or DEFAULT_PURGE_ERROR_TURNS))
    protected_by_id = {c["id"] for c in calls if c["name"] in protected_set}
    for ti, msg in enumerate(out):
        if not isinstance(msg, dict) or msg.get("role") != "tool":
            continue
        turn = turns[ti]
        if _protected(turn) or (last_turn - turn) < purge_after:
            continue
        cid = str(msg.get("tool_call_id") or "")
        if cid in protected_by_id:
            continue
        content = str(msg.get("content") or "")
        if content in (TOOL_PRUNED_ERROR, TOOL_PRUNED_DUPLICATE):
            continue
        if not _is_error_content(content):
            continue
        msg["content"] = TOOL_PRUNED_ERROR
        stats["purged_errors"] += 1

    return out, stats


# ---------- 会话序列自恢复（参考 oh-my-opencode session-recovery / empty-message-sanitizer / thinking-block-validator） ----------

def sanitize_messages(messages: list[dict]) -> tuple[list[dict], dict]:
    """修复可导致上游 API 拒绝的消息序列缺陷，返回 (新消息列表, 统计)。

    修复项（参考 oh-my-opencode 的 session-recovery / empty-message-sanitizer / thinking-block-validator）：
    1. 空 assistant 消息（无正文、无工具调用、无推理）删除，避免空消息导致 API 报错；
    2. assistant 带 tool_calls 但对应 role=tool 结果缺失时，插入占位工具结果以恢复配对；
    3. 孤立的 role=tool 消息（前面没有匹配 tool_calls 的 assistant）删除；
    4. 思考内容（reasoning）残缺（非字符串类型或空白但存在字段）时规范化。
    不修改入参列表本身。
    """
    out = _clone_messages(messages)
    stats = {"removed_empty_assistant": 0, "filled_missing_tool_results": 0,
             "removed_orphan_tool": 0, "fixed_reasoning": 0}

    # 第一遍：删除空 assistant 消息
    kept: list[dict] = []
    for msg in out:
        if isinstance(msg, dict) and msg.get("role") == "assistant":
            has_content = bool(str(msg.get("content") or "").strip())
            has_calls = bool(msg.get("tool_calls"))
            has_reasoning = bool(str(msg.get("reasoning") or "").strip())
            if not has_content and not has_calls and not has_reasoning:
                stats["removed_empty_assistant"] += 1
                continue
        kept.append(msg)
    out = kept

    # 第二遍：登记 assistant tool_calls 与 tool 结果的配对
    tool_call_ids: set[str] = set()
    for msg in out:
        if isinstance(msg, dict) and msg.get("role") == "assistant":
            for tc in msg.get("tool_calls") or []:
                if isinstance(tc, dict) and str(tc.get("id") or ""):
                    tool_call_ids.add(str(tc["id"]))
    answered: set[str] = set()
    for msg in out:
        if isinstance(msg, dict) and msg.get("role") == "tool":
            cid = str(msg.get("tool_call_id") or "")
            if cid:
                answered.add(cid)

    # 第三遍：重建序列。策略：缺少结果的 tool_call，占位结果插入到该 assistant 消息
    # 之后紧跟的一段已有 tool 结果之后（与 OpenAI 消息序次约定一致），或序列末尾。
    rebuilt: list[dict] = []
    i = 0
    n = len(out)
    while i < n:
        msg = out[i]
        if not isinstance(msg, dict):
            rebuilt.append(msg)
            i += 1
            continue
        if msg.get("role") == "assistant":
            rebuilt.append(msg)
            tcs = msg.get("tool_calls") or []
            own_ids = [
                str(tc["id"]) for tc in tcs
                if isinstance(tc, dict) and str(tc.get("id") or "")
            ]
            # 收下紧随其后已有的 tool 结果
            j = i + 1
            while j < n and isinstance(out[j], dict) and out[j].get("role") == "tool":
                rebuilt.append(out[j])
                j += 1
            # 为仍缺失的调用补占位结果（插在这段结果之后）
            missing = [cid for cid in own_ids if cid not in answered]
            for cid in missing:
                rebuilt.append({
                    "role": "tool", "tool_call_id": cid,
                    "content": MISSING_TOOL_RESULT_PLACEHOLDER,
                })
                answered.add(cid)
                stats["filled_missing_tool_results"] += 1
            i = j
            continue
        if msg.get("role") == "tool":
            cid = str(msg.get("tool_call_id") or "")
            if cid and cid not in tool_call_ids:
                # 孤立工具结果：没有任何 assistant 调用它
                stats["removed_orphan_tool"] += 1
                i += 1
                continue
            rebuilt.append(msg)
            i += 1
            continue
        rebuilt.append(msg)
        i += 1

    # 第四遍：规范化思考内容字段
    for msg in rebuilt:
        if isinstance(msg, dict) and "reasoning" in msg:
            r = msg.get("reasoning")
            if r is not None and not (isinstance(r, str) and r.strip()):
                msg["reasoning"] = ""
                stats["fixed_reasoning"] += 1

    return rebuilt, stats
