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

# 最近 keep_turns 轮的工具输出保持不变
DEFAULT_KEEP_TURNS = 3
# 失败工具输出超过 purge_error_turns 轮后清理
DEFAULT_PURGE_ERROR_TURNS = 5
# 写入类工具：参数中的文件内容可被省略
DEFAULT_WRITE_TOOLS = ("write_file", "edit_file", "write_training_contract_file")
# 读取类工具：后续读取同一路径说明旧写入内容已被覆盖
DEFAULT_READ_TOOLS = ("read_file",)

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
) -> tuple[list[dict], dict]:
    """对 OpenAI 格式消息做动态上下文裁剪，返回 (新消息列表, 统计)。

    统计键：deduped（去重清理的结果数）、superseded_writes（省略写入内容参数的调用数）、
    purged_errors（清理的失败输出数）。
    """
    out = _clone_messages(messages)
    turns = _turn_indexes(out)
    last_turn = max(turns) if turns else 0
    keep_turns = max(1, int(keep_turns or DEFAULT_KEEP_TURNS))
    protected_from = last_turn - keep_turns + 1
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
            if _protected(call["turn"]):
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
    for ti, msg in enumerate(out):
        if not isinstance(msg, dict) or msg.get("role") != "tool":
            continue
        turn = turns[ti]
        if _protected(turn) or (last_turn - turn) < purge_after:
            continue
        content = str(msg.get("content") or "")
        if content in (TOOL_PRUNED_ERROR, TOOL_PRUNED_DUPLICATE):
            continue
        if not _is_error_content(content):
            continue
        msg["content"] = TOOL_PRUNED_ERROR
        stats["purged_errors"] += 1

    return out, stats
