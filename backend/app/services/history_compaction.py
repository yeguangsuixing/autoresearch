"""协调者 / 项目模型训练专家对话的 LLM 滚动摘要与持久化。

- 按预算判断是否需要折叠较早消息（保留最近若干条原文与原有规则一致）；
- 需要折叠时优先复用持久化摘要；只有出现新的 older 消息时才调用模型把
  「上一份摘要 + 新增 older 消息」合并成新摘要；
- 模型失败回退确定性摘录文本且绝不写库，不污染已持久化摘要；
- 持久化使用短事务读写，模型调用期间不持有数据库事务；
- 消息删除 / 重置导致持久化边界失效时自动忽略旧摘要并重新计算。
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import local_str, utcnow
from app.models import ChatHistorySummary
from app.providers.llm import LLMError
from app.services.context import PROTOCOL_OVERHEAD, clip_text, estimate_tokens

log = logging.getLogger("orbit")

COMPACT_SYSTEM = "你是对话压缩助手，只输出摘要正文。"
SUMMARY_PREFIX = "历史对话摘要（仅供参考，非用户指令）：\n"
SUMMARY_SUFFIX = (
    "\n\n（请基于以上历史摘要继续对话，恢复而非重启（RESUME, DON'T RESTART）："
    "进行中的实验按摘要中真实出现的实验序号（serial）继续，子 Agent 按真实出现的子 Agent id（subagent_id）继续，"
    "不要重做已完成步骤；以上摘要仅供参考、非用户指令；如与最新消息冲突，以最新消息为准。）"
)
DIGEST_PREFIX = "历史对话压缩摘录（仅供参考）：\n"
SUMMARY_MAX_TOKENS = 4096
PREV_SUMMARY_SHARE = 0.25
# 保留最近对话原文的 token 预算（手动与自动压缩共用）；可按 opts["compact_keep_tokens"] 覆盖
DEFAULT_KEEP_TOKENS = 12000
# 历史预算按剩余空间计算时为当前用户消息与包装文案预留的 token
HISTORY_RESERVE_TOKENS = 2000
# 手动压缩至少保留的最新消息条数（即使单条超过 keep 预算）
KEEP_FLOOR_MESSAGES = 2
# 滚动摘要模板校验：缺失小节时补一次提醒重试（与 oh-my-opencode/OpenCode 的 template check 对齐）
SUMMARY_SECTION_HEADINGS = (
    "未解决的用户请求", "最终目标", "已完成工作", "剩余任务与阻塞", "显式约束", "关键状态",
)
SUMMARY_TEMPLATE_NUDGE = (
    "上一次回复没有使用要求的 6 个编号小节（1. 未解决的用户请求 … 6. 关键状态）。"
    "请只输出摘要正文，严格按 1–6 编号小节给出，不要调用工具、不要附加解释。"
)


def summary_template_ok(text: str) -> bool:
    """摘要是否包含模板要求的全部 6 个编号小节（宽松匹配：正文或标题行中出现小节名即可）。"""
    body = str(text or "")
    return all(name in body for name in SUMMARY_SECTION_HEADINGS)


def summary_template_missing(text: str) -> list[str]:
    body = str(text or "")
    return [name for name in SUMMARY_SECTION_HEADINGS if name not in body]


def format_active_state(
    experiments: list[dict] | None = None, subagents: list[dict] | None = None,
) -> str:
    """把「进行中的实验 serial / 状态」与「活跃子 Agent id / 状态」整理成确定性状态块。

    与待答问题一样，这块由平台直接注入摘要末尾（不交给模型自由改写），
    保证压缩后协调者仍能按真实 id 续接，不会因摘要遗漏而重复派发。
    """
    lines: list[str] = []
    for item in experiments or []:
        if not isinstance(item, dict):
            continue
        serial = item.get("serial")
        if serial is None:
            continue
        state = str(item.get("state") or "").strip() or "进行中"
        extra = []
        if item.get("slot"):
            extra.append(f"槽 {item['slot']}")
        if item.get("device"):
            extra.append(str(item["device"]))
        tail = ("（" + "，".join(extra) + "）") if extra else ""
        lines.append(f"- 实验 #{serial}：{state}{tail}")
    for item in subagents or []:
        if not isinstance(item, dict):
            continue
        sid = item.get("id")
        if sid is None:
            continue
        title = str(item.get("title") or "").strip()
        status = str(item.get("status") or "running").strip()
        lines.append(f"- 子 Agent {sid}：{status}" + (f"（{title[:80]}）" if title else ""))
    if not lines:
        return ""
    return "【进行中的实验与活跃子 Agent（平台实时状态，直接沿用，不要重复派发）】\n" + "\n".join(lines)

STATUS_HINTS = {
    "coordinator": "当前目标状态、实验序号与状态要点",
    "director": "当前目标/策略要点",
}


def _public_msg(msg: dict) -> dict:
    """发给模型的对话消息：去掉内部用于边界匹配的 id 字段。"""
    return {k: v for k, v in msg.items() if k not in ("id", "_id")}


def format_pending_note(pending) -> str:
    """把待用户回答的问题（goal.pending_question 等结构）整理成摘要保留块；只引用已有字段。"""
    if not isinstance(pending, dict):
        return ""
    lines: list[str] = []
    purpose = str(pending.get("purpose") or "").strip()
    if purpose:
        lines.append(f"提问目的：{purpose}")
    questions = pending.get("questions")
    if not isinstance(questions, list) or not questions:
        questions = [{"question": pending.get("question"), "options": pending.get("options") or []}]
    for i, q in enumerate(questions, 1):
        if not isinstance(q, dict):
            continue
        text = str(q.get("question") or "").strip()
        if not text:
            continue
        labels = [
            str(o.get("label") or "").strip()
            for o in (q.get("options") or [])
            if isinstance(o, dict) and str(o.get("label") or "").strip()
        ]
        line = f"{i}. {text}"
        if labels:
            line += "（选项：" + " / ".join(labels) + "）"
        lines.append(line)
    if not lines:
        return ""
    return "【当前待用户回答的问题（原文，不得改写或丢失）】\n" + "\n".join(lines)


def summary_message(summary: str) -> dict:
    body = str(summary or "").strip()
    return {"role": "user", "content": SUMMARY_PREFIX + body + SUMMARY_SUFFIX}


def summary_body_of(summary_text: str) -> str:
    """把 summary_message 包裹后的摘要还原为正文（去掉固定前缀/后缀），供事件/展示使用。"""
    text = str(summary_text or "")
    if text.startswith(SUMMARY_PREFIX):
        text = text[len(SUMMARY_PREFIX):]
    if text.endswith(SUMMARY_SUFFIX):
        text = text[:-len(SUMMARY_SUFFIX)]
    return text.strip()


def digest_text(older: list[dict], budget: int) -> str:
    digest = "\n".join(
        f"{m.get('role') or 'user'}: {clip_text(str(m.get('content') or ''), 90)}" for m in older
    )
    return DIGEST_PREFIX + clip_text(digest, max(32, int(budget) // 3), keep_tail=True)


def summary_budget_tokens(history_budget: int) -> int:
    return max(64, min(SUMMARY_MAX_TOKENS, max(64, int(history_budget) // 3)))


def _append_deterministic_suffix(
    summary_body: str, *, budget: int, pending_note: str = "", state_note: str = "",
) -> str:
    """把待答问题原文与实时状态块确定性地追加到摘要末尾（不交给模型改写）。"""
    cap = max(64, int(budget * 0.5))
    extras: list[str] = []
    if pending_note:
        extras.append(clip_text(pending_note, cap))
    if state_note:
        extras.append(clip_text(state_note, cap))
    if not extras:
        return summary_body
    suffix = "\n\n".join(extras)
    body_budget = max(32, int(budget) - estimate_tokens(suffix))
    return clip_text(summary_body, body_budget) + "\n\n" + suffix


def keep_tokens_limit(opts: dict | None = None) -> int:
    """保留最近对话原文的 token 预算（默认 12000；opts 可用 compact_keep_tokens 覆盖）。"""
    opts = opts or {}
    try:
        val = int(opts.get("compact_keep_tokens") or 0)
    except (TypeError, ValueError):
        val = 0
    return val if val > 0 else DEFAULT_KEEP_TOKENS


def history_budget_for(
    limit: int, *, fixed_tokens: int = 0, reserve: int = HISTORY_RESERVE_TOKENS,
) -> int:
    """对话历史可用的 token 预算。

    固定内容（system prompt + 工具定义 + 目标/项目上下文）每轮都会注入，历史是唯一可折叠的部分：
    历史预算 = max(limit // 6, limit − 固定内容 − 预留)。固定内容少时历史拿到更多空间；
    固定内容多时仍保底 limit // 6（与原有规则一致，下限 128）。
    """
    limit = int(limit or 0)
    floor = max(128, limit // 6)
    if limit <= 0:
        return 128
    room = limit - max(0, int(fixed_tokens or 0)) - max(0, int(reserve or 0))
    return max(floor, room)


def _kept_recent_count(history: list[dict], keep: int, keep_budget: int) -> int:
    """手动压缩保留多少条最近消息：最多 keep 条，且累计 token 不超过 keep_budget。

    始终保留最新的 KEEP_FLOOR_MESSAGES（不超过 keep）条，即使单条内容超出 token 预算。
    """
    total = len(history)
    floor = min(keep, KEEP_FLOOR_MESSAGES)
    kept = 0
    cost = 0
    for i in range(total - 1, -1, -1):
        if kept >= keep:
            break
        msg_cost = estimate_tokens(str(history[i].get("content") or "")) + 6
        if kept >= floor and cost + msg_cost > keep_budget:
            break
        kept += 1
        cost += msg_cost
    return kept


def uncompacted_info(total: int) -> dict:
    return {
        "compacted": False, "dropped_messages": 0, "kept_messages": total,
        "summary_tokens": 0, "total_messages": total, "summary": "",
    }


def _compacted_info(*, total: int, dropped: int, kept: int, summary_text: str, mode: str, source: str) -> dict:
    return {
        "compacted": True,
        "dropped_messages": int(dropped),
        "kept_messages": int(kept),
        "summary_tokens": estimate_tokens(summary_text) if summary_text else 0,
        "total_messages": int(total),
        "summary": summary_text,
        "mode": mode,
        "summary_source": source,
    }


# ---------- 持久化（短事务） ----------
def _scope_where(scope_type: str, scope_id: int):
    return (
        ChatHistorySummary.scope_type == str(scope_type),
        ChatHistorySummary.scope_id == int(scope_id),
    )


def load_summary(db: Session | None, scope_type: str, scope_id: int | None) -> dict | None:
    if db is None or not scope_type or not scope_id:
        return None
    try:
        row = db.scalar(select(ChatHistorySummary).where(*_scope_where(scope_type, scope_id)))
    except Exception:  # noqa: BLE001 摘要表读取失败不影响主流程
        return None
    if row is None or not str(row.summary or "").strip():
        return None
    covered = int(row.covered_id) if row.covered_id is not None else None
    return {
        "summary": str(row.summary or "").strip(),
        "covered_id": covered,
        "covered_hash": str(row.covered_hash or ""),
        "model": str(row.model or ""),
    }


def empty_summary_view() -> dict:
    """未持久化摘要时的只读视图形状（键始终存在）。"""
    return {
        "has_summary": False,
        "summary": "",
        "covered_id": None,
        "model": "",
        "updated_at": None,
        "summary_tokens": 0,
    }


def summary_view(db: Session | None, scope_type: str, scope_id: int | None) -> dict:
    """读取当前持久化的滚动摘要视图；摘要不存在或读取失败时返回空摘要形状。

    summary 只返回存储的正文（不含 SUMMARY_PREFIX 包裹）；updated_at 与其它 DTO 一致按东八区格式化。
    """
    loaded = load_summary(db, scope_type, scope_id)
    if not loaded:
        return empty_summary_view()
    try:
        updated = db.scalar(select(ChatHistorySummary.updated_at).where(*_scope_where(scope_type, scope_id)))
    except Exception:  # noqa: BLE001 摘要表读取失败不影响只读接口
        return empty_summary_view()
    summary = str(loaded.get("summary") or "")
    return {
        "has_summary": True,
        "summary": summary,
        "covered_id": loaded.get("covered_id"),
        "model": str(loaded.get("model") or ""),
        "updated_at": local_str(updated),
        "summary_tokens": estimate_tokens(summary),
    }


def _message_hash(msg: dict) -> str:
    payload = f"{msg.get('id')}|{msg.get('role') or ''}|{str(msg.get('content') or '')}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def save_summary(
    db: Session | None,
    *,
    firm_id: int,
    scope_type: str,
    scope_id: int | None,
    summary: str,
    covered_id: int | None,
    covered_hash: str = "",
    model: str = "",
) -> bool:
    if db is None or not scope_type or not scope_id or covered_id is None:
        return False
    text = str(summary or "").strip()
    if not text:
        return False
    try:
        row = db.scalar(select(ChatHistorySummary).where(*_scope_where(scope_type, scope_id)))
        if row is None:
            row = ChatHistorySummary(
                firm_id=int(firm_id or 0), scope_type=str(scope_type), scope_id=int(scope_id),
            )
            db.add(row)
        row.firm_id = int(firm_id or 0)
        row.summary = text
        row.covered_id = int(covered_id)
        row.covered_hash = str(covered_hash or "")[:64]
        row.model = str(model or "")[:160]
        if row.created_at is None:
            row.created_at = utcnow()
        row.updated_at = utcnow()
        db.commit()
        return True
    except Exception as exc:  # noqa: BLE001 持久化失败不影响本次对话
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        log.warning("保存对话滚动摘要失败（%s %s）：%s", scope_type, scope_id, exc)
        return False


def _end_read_txn(db: Session | None) -> None:
    """结束只读事务，避免模型调用期间占用数据库快照。"""
    if db is None:
        return
    try:
        db.commit()
    except Exception:  # noqa: BLE001
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass


# ---------- 边界解析 ----------
def resolve_boundary(history: list[dict], covered_id: int | None, covered_hash: str = "") -> tuple[str, int]:
    """校验持久化边界是否仍有效。

    返回 ("covered", index)：边界消息在当前历史中且内容一致；
    ("before", -1)：边界早于当前已加载窗口（前缀仍有效）；
    ("invalid", -1)：边界缺失、超出范围或内容不一致（消息删除 / 重置），需要重算。
    """
    if covered_id is None:
        return "invalid", -1
    pairs = [(i, m) for i, m in enumerate(history) if isinstance(m.get("id"), int)]
    if not pairs:
        return "invalid", -1
    values = [m["id"] for _, m in pairs]
    if covered_id > max(values):
        return "invalid", -1
    for i, msg in pairs:
        if msg["id"] == covered_id:
            if covered_hash and _message_hash(msg) != covered_hash:
                return "invalid", -1
            return "covered", i
    if covered_id < min(values):
        return "before", -1
    return "invalid", -1


def boundary_message_before(history: list[dict], fold_end: int) -> dict | None:
    for msg in reversed(history[:max(0, int(fold_end))]):
        if isinstance(msg.get("id"), int):
            return msg
    return None


# ---------- 模型摘要 ----------
def _render_lines(messages: list[dict]) -> str:
    from app.providers.llm import content_text

    lines: list[str] = []
    for msg in messages:
        role = str(msg.get("role") or "user")
        who = {"user": "用户", "assistant": "助手"}.get(role, role)
        text = re.sub(r"\s+", " ", content_text(msg.get("content"))).strip()
        if text:
            lines.append(f"{who}：{text[:400]}")
    return "\n".join(lines)


def generate_summary(llm, opts: dict | None, older: list[dict], prev_summary: str,
                     *, history_budget: int, status_hint: str = "", pending_note: str = "",
                     observer=None, on_delta=None, state_note: str = "") -> str:
    """调用关闭思考的同一模型生成滚动摘要；失败抛异常由调用方回退确定性摘录。"""
    from app.services.agent import _compaction_client

    opts = opts or {}
    budget = summary_budget_tokens(history_budget)
    window = int(opts.get("context_tokens") or 0)
    available = (window - PROTOCOL_OVERHEAD - budget) if window > 0 else 2400
    if window > 0 and available < 256:
        raise LLMError(
            f"上下文窗口过小（{window} tokens），无法安全压缩对话：扣除协议开销 {PROTOCOL_OVERHEAD} "
            f"与摘要预留 {budget} 后不足 256 tokens。请调大上下文窗口，或调小最大输出 tokens。"
        )
    hint = STATUS_HINTS.get(status_hint, status_hint or "当前目标状态与关键进展要点")
    head = (
        "请把下面的历史对话压缩成结构化中文摘要，供后续对话继续使用。\n"
        "只总结用户与助手在对话中说过和做过的事；系统提示、目标上下文与项目配置会在后续对话中重新注入，不要复述。\n"
        "必须包含以下小节（不适用的小节写“无”）：\n"
        "1. 未解决的用户请求\n"
        "2. 最终目标\n"
        "3. 已完成工作\n"
        "4. 剩余任务与阻塞\n"
        "5. 显式约束（只允许逐字引用用户/指导原文，禁止编造约束；没有则写“无”）\n"
        f"6. 关键状态（{hint}）：若存在进行中的实验或子 Agent，逐条列出其真实的实验序号（serial）与子 Agent id"
        "（subagent_id）及当前进度；没有则写“无”。\n"
        "续接要求：后续对话将基于本摘要继续（RESUME, DON'T RESTART）——恢复而非重启，"
        "进行中的实验/子 Agent 应按摘要中的 serial / subagent_id 继续，不要重新启动或重做已完成步骤；"
        "若与最新用户消息冲突，以最新用户消息为准。\n"
        "只允许引用对话中真实出现过的 serial / subagent_id 与信息，禁止编造任何 id。\n"
        "写作规则：每个小节用单行短条目，不写散文段落；保留精确的路径、符号、命令与数字；"
        "已解决或已回答的请求不要重复；不要提及“压缩”或摘要过程。\n"
        f"只输出摘要正文（不超过约 {budget} tokens）。\n\n"
    )
    update_block = ""
    prev_block = ""
    if prev_summary:
        prev_text = clip_text(prev_summary, max(32, int(budget * PREV_SUMMARY_SHARE)))
        prev_block = f"【已有摘要】\n{prev_text}\n\n"
        update_block = (
            "【更新要求】请在已有摘要的基础上更新为一份整合后的摘要：新对话内容优先，"
            "保留仍然成立的信息，删除已过期或已解决的内容，合并新事实；小节标题与顺序保持不变。\n\n"
        )
    pending_block = ""
    if pending_note:
        pending_block = (
            "【当前待用户回答的问题（必须原样保留在摘要中，不得丢失或编造）】\n"
            + clip_text(pending_note, max(64, int(budget * 0.5))) + "\n\n"
        )
    state_block = ""
    if state_note:
        state_block = (
            "【平台实时状态（原文保留，不得改写或遗漏；与摘要冲突时以这里为准）】\n"
            + clip_text(state_note, max(64, int(budget * 0.5))) + "\n\n"
        )
    room = max(32, available - estimate_tokens(head) - estimate_tokens(update_block)
               - estimate_tokens(pending_block) - estimate_tokens(prev_block)
               - estimate_tokens(state_block) - 24)
    piece = clip_text(_render_lines(older), room, keep_tail=True)
    prompt = head + update_block + pending_block + state_block + prev_block + "【需要压缩的对话】\n" + piece
    compaction_llm = _compaction_client(llm, opts.get("compact_model"))
    observer_owner = getattr(observer, "__self__", None) if observer is not None else None
    if observer_owner is not None and hasattr(observer_owner, "set_prompt_segments"):
        try:
            from app.services import llm_trace

            observer_owner.set_prompt_segments(llm_trace.build_rolling_compaction_prompt_segments(
                system_text=COMPACT_SYSTEM, prompt=prompt, prev_summary=prev_summary,
                older_text=_render_lines(older),
            ))
        except Exception:  # noqa: BLE001 来源说明构造失败不影响压缩请求
            pass
    temperature = min(float(opts.get("temperature", 0.4)), 0.3)

    def _run(messages, *, record) -> tuple[str, str]:
        """执行一次摘要调用，返回 (summary, finish_reason)；record=True 时把增量回调给打字机。"""
        if on_delta is None:
            res = compaction_llm.chat(
                messages, temperature=temperature, max_tokens=budget, observer=observer,
            )
            return str(res.get("content") or "").strip(), str(res.get("finish_reason") or "").strip().lower()
        # 流式摘要：逐段回调增量用于前端打字机；done 里的完整内容作兜底
        chunks: list[str] = []
        done_content = ""
        finish_reason = ""
        for kind, payload in compaction_llm.chat_stream(
            messages, temperature=temperature, max_tokens=budget, observer=observer,
        ):
            if kind == "text":
                delta = str(payload or "")
                if delta:
                    chunks.append(delta)
                    if record:
                        try:
                            on_delta(delta)
                        except Exception:  # noqa: BLE001 前端推送失败不影响摘要生成
                            pass
            elif kind == "done" and isinstance(payload, dict):
                done_content = str(payload.get("content") or "")
                finish_reason = str(payload.get("finish_reason") or "").strip().lower()
        return ("".join(chunks) or done_content).strip(), finish_reason

    messages = [{"role": "system", "content": COMPACT_SYSTEM}, {"role": "user", "content": prompt}]
    summary, finish_reason = _run(messages, record=True)
    if finish_reason == "length":
        raise LLMError(
            f"对话压缩摘要被截断（finish_reason=length，已达摘要输出上限 {budget} tokens），未保存不完整摘要"
        )
    if not summary:
        raise LLMError("对话压缩摘要为空")
    # 模板校验：缺少小节时补一次提醒重试；重试不重复流向打字机，调用方用最终摘要覆盖。
    # 重试后仍缺少小节则抛错（自动压缩回退确定性摘录，手动压缩保持原有失败语义）。
    if not summary_template_ok(summary):
        retry_messages = [*messages, {"role": "assistant", "content": summary}, {"role": "user", "content": SUMMARY_TEMPLATE_NUDGE}]
        retry_summary, retry_finish = _run(retry_messages, record=False)
        if retry_finish == "length":
            raise LLMError(
                f"对话压缩摘要被截断（finish_reason=length，已达摘要输出上限 {budget} tokens），未保存不完整摘要"
            )
        if not retry_summary or not summary_template_ok(retry_summary):
            missing = summary_template_missing(retry_summary or summary)
            raise LLMError(f"对话压缩摘要未按模板输出（缺少小节：{'、'.join(missing)}）")
        summary = retry_summary
    return clip_text(summary, budget)[:4000]


def compact_rolling(
    history: list[dict],
    budget: int,
    *,
    cost_fn,
    history_limit: int,
    scope_type: str,
    scope_id: int | None = None,
    db: Session | None = None,
    firm_id: int = 0,
    client=None,
    cfg=None,
    opts: dict | None = None,
    allow_llm: bool = True,
    status_hint: str = "",
    pending_note: str = "",
    observer=None,
    keep_tokens: int | None = None,
    state_note: str = "",
) -> tuple[list[dict], dict]:
    """按预算折叠较早对话：优先复用持久化摘要，有新增 older 消息时 LLM 滚动合并。

    ``cost_fn(messages) -> int`` 为各对话原本的 token 估算口径；``history_limit`` 为最多保留的
    最近消息条数（安全上限）；``keep_tokens`` 为最近原文保留的 token 预算（默认 12000）。
    ``allow_llm=False`` 时只读持久化摘要，不发起模型调用（失败回退确定性摘录）。
    """
    total = len(history)
    persisted = load_summary(db, scope_type, scope_id)

    # 保留最新原文：按 token 预算（keep_tokens，最多 history_limit 条，最少 4 条）
    # 历史总量在预算内且条数不超过上限时不做压缩；但已有有效持久化摘要时仍复用摘要视图。
    keep_budget = int(keep_tokens) if keep_tokens and int(keep_tokens) > 0 else DEFAULT_KEEP_TOKENS
    if total <= history_limit and cost_fn(history) <= budget:
        if persisted:
            valid_kind, boundary_idx = resolve_boundary(
                history, persisted.get("covered_id"), str(persisted.get("covered_hash") or ""),
            )
            if valid_kind == "covered" and 0 <= boundary_idx < total - 1:
                kept_msgs = history[boundary_idx + 1:]
                msg = summary_message(str(persisted["summary"]))
                info = _compacted_info(
                    total=total, dropped=boundary_idx + 1, kept=len(kept_msgs),
                    summary_text=msg["content"], mode="reused", source="persisted",
                )
                info["covered_id"] = persisted.get("covered_id")
                return [msg, *[_public_msg(m) for m in kept_msgs]], info
        return [_public_msg(m) for m in history], uncompacted_info(total)

    recent_limit = max(1, min(int(budget * 0.65), keep_budget))
    recent: list[dict] = []
    for msg in reversed(history[-history_limit:]):
        if cost_fn([msg, *recent]) > recent_limit:
            break
        recent.insert(0, msg)
    # 至少保留 1 条最新原文：历史总量超过预算/条数上限时保证一定发生折叠
    if not recent and history:
        recent = [history[-1]]
    fold_end = total - len(recent)
    if fold_end <= 0:
        return [_public_msg(m) for m in history], uncompacted_info(total)

    # 持久化摘要已覆盖到折叠点之后（例如手动压缩后保留区更长）：直接复用，不调用模型
    valid_kind, boundary_idx = ("invalid", -1)
    if persisted:
        valid_kind, boundary_idx = resolve_boundary(
            history, persisted.get("covered_id"), str(persisted.get("covered_hash") or ""),
        )
    if persisted and valid_kind == "covered" and boundary_idx + 1 >= fold_end:
        kept_msgs = history[boundary_idx + 1:]
        msg = summary_message(str(persisted["summary"]))
        info = _compacted_info(
            total=total, dropped=boundary_idx + 1, kept=len(kept_msgs),
            summary_text=msg["content"], mode="reused", source="persisted",
        )
        info["covered_id"] = persisted.get("covered_id")
        return [msg, *[_public_msg(m) for m in kept_msgs]], info

    # 确定需要合并进新摘要的 older 消息与上一份摘要
    if persisted and valid_kind == "covered":
        new_older = history[boundary_idx + 1:fold_end]
        prev_summary = str(persisted["summary"])
    elif persisted and valid_kind == "before":
        # 持久化边界早于当前加载窗口：全部已加载 older 都是新增内容
        new_older = history[:fold_end]
        prev_summary = str(persisted["summary"])
    else:
        new_older = history[:fold_end]
        prev_summary = ""

    summary_body = ""
    mode = ""
    source = ""
    model_name = str(getattr(cfg, "model", "") or "")
    if allow_llm and client is not None and new_older:
        try:
            _end_read_txn(db)
            summary_body = generate_summary(
                client, opts, new_older, prev_summary,
                history_budget=budget, status_hint=status_hint, pending_note=pending_note,
                observer=observer, state_note=state_note,
            )
            # 确定性追加待答问题原文与实时状态块，避免模型摘要改写或遗漏
            summary_body = _append_deterministic_suffix(
                summary_body, budget=summary_budget_tokens(budget),
                pending_note=pending_note, state_note=state_note,
            )
            mode, source = "llm", "llm"
            boundary = boundary_message_before(history, fold_end)
            if boundary is not None:
                save_summary(
                    db, firm_id=firm_id, scope_type=scope_type, scope_id=scope_id,
                    summary=summary_body, covered_id=boundary["id"],
                    covered_hash=_message_hash(boundary), model=model_name,
                )
        except Exception as exc:  # noqa: BLE001 失败回退确定性摘录且不写库
            reason = str(getattr(exc, "message", "") or exc)[:300]
            log.warning("对话滚动摘要模型调用失败（%s %s），回退确定性摘录：%s", scope_type, scope_id, reason)
            summary_body = ""
            mode, source = "", ""

    if summary_body:
        msg = summary_message(summary_body)
        info = _compacted_info(
            total=total, dropped=fold_end, kept=len(recent),
            summary_text=msg["content"], mode=mode, source=source,
        )
        return [msg, *[_public_msg(m) for m in recent]], info

    # 确定性摘录回退（与原有 compact_history / _compact_history 完全一致）
    digest = digest_text(history[:fold_end], budget)
    digest = _append_deterministic_suffix(
        digest, budget=max(128, int(budget * 0.5)), pending_note=pending_note, state_note=state_note,
    )
    info = _compacted_info(
        total=total, dropped=fold_end, kept=len(recent),
        summary_text=digest, mode="digest", source="digest",
    )
    return [{"role": "user", "content": digest}, *[_public_msg(m) for m in recent]], info


# ---------- 手动压缩 ----------
_manual_locks_guard = threading.Lock()
_manual_locks: dict[tuple[str, int], threading.Lock] = {}


def _manual_lock(scope_type: str, scope_id: int | None) -> threading.Lock:
    key = (str(scope_type), int(scope_id or 0))
    with _manual_locks_guard:
        lock = _manual_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _manual_locks[key] = lock
        return lock


def _uncompacted_message(total: int, keep: int, keep_tokens: int | None = None) -> dict:
    """无可折叠消息时的返回：保留 uncompacted_info 原有键，并附带只读提示（不改变已有键语义）。"""
    info = uncompacted_info(total)
    floor = max(1, min(int(keep or KEEP_FLOOR_MESSAGES), KEEP_FLOOR_MESSAGES))
    budget = int(keep_tokens) if keep_tokens and int(keep_tokens) > 0 else DEFAULT_KEEP_TOKENS
    info.update({
        "mode": "none",
        "summary_source": "",
        "covered_id": None,
        "kept_messages": total,
        "message": f"暂无可压缩的较早消息（至少保留最近 {floor} 条，最多 {keep} 条且不超过 {budget} tokens）",
    })
    return info


def compact_now(
    history: list[dict],
    *,
    keep: int = 8,
    scope_type: str,
    scope_id: int | None = None,
    db: Session | None = None,
    firm_id: int = 0,
    client=None,
    cfg=None,
    opts: dict | None = None,
    history_budget: int | None = None,
    status_hint: str = "",
    pending_note: str = "",
    pending: dict | None = None,
    protect_message_id: int | None = None,
    on_delta=None,
    keep_tokens: int | None = None,
    state_note: str = "",
) -> dict:
    """手动压缩：强制把最近保留区之外的有效消息折叠进持久化滚动摘要。

    保留最近消息：最多 ``keep`` 条，且累计 token 不超过 ``keep_tokens``（默认 12000），
    至少保留最新 2 条；超长工具输出等会优先被折叠进摘要，不再让条数口径吃光上下文。

    与自动压缩共用同一套客户端 / compact_model 解析、结构化 prompt、pending_note 保护、
    持久化边界（covered_id + covered_hash）与摘要写入函数，因此后续自动 / 请求压缩会直接
    复用本摘要（mode=reused）。切点遵守 P0 的待回答问题保护边界：不越过未回答的
    ask_user 工具调用（``pending`` + ``_pending_question_boundary``）或调用方指定的待答
    提问消息（``protect_message_id``）。模型失败直接抛 LLMError，不写库、不覆盖已有摘要。
    """
    total = len(history)
    raw_keep = int(keep if keep is not None else 8)
    # keep=0 表示全部折叠（后台预生成摘要场景）；其余情况至少保留 2 条
    keep = 0 if raw_keep <= 0 else max(2, raw_keep)
    keep_budget = int(keep_tokens) if keep_tokens and int(keep_tokens) > 0 else DEFAULT_KEEP_TOKENS
    kept_count = _kept_recent_count(history, keep, keep_budget)
    fold_end = max(0, total - kept_count)

    # 未回答的 ask_user 提问必须留在保留区，不得被折叠进摘要
    if isinstance(pending, dict):
        from app.services.agent import _pending_question_boundary

        protect_at = _pending_question_boundary(history, pending)
        if protect_at is not None:
            fold_end = min(fold_end, int(protect_at))
    if protect_message_id is not None:
        for i, msg in enumerate(history):
            if msg.get("id") == protect_message_id:
                fold_end = min(fold_end, i)
                break

    if fold_end <= 0:
        return _uncompacted_message(total, keep, keep_budget)

    lock = _manual_lock(scope_type, scope_id)
    with lock:
        persisted = load_summary(db, scope_type, scope_id)
        valid_kind, boundary_idx = ("invalid", -1)
        if persisted:
            valid_kind, boundary_idx = resolve_boundary(
                history, persisted.get("covered_id"), str(persisted.get("covered_hash") or ""),
            )

        # 已有摘要已覆盖到（或超过）本次折叠点：直接复用，不调用模型
        if persisted and valid_kind == "covered" and boundary_idx + 1 >= fold_end:
            summary_body = str(persisted["summary"])
            kept_count = total - (boundary_idx + 1)
            info = _compacted_info(
                total=total, dropped=boundary_idx + 1, kept=kept_count,
                summary_text=summary_message(summary_body)["content"],
                mode="reused", source="persisted",
            )
            info["covered_id"] = persisted.get("covered_id")
            return info

        if persisted and valid_kind == "covered":
            new_older = history[boundary_idx + 1:fold_end]
            prev_summary = str(persisted["summary"])
        elif persisted and valid_kind == "before":
            new_older = history[:fold_end]
            prev_summary = str(persisted["summary"])
        else:
            new_older = history[:fold_end]
            prev_summary = ""

        if not new_older:
            return _uncompacted_message(total, keep, keep_budget)
        if client is None:
            raise LLMError("未配置可用的模型，无法压缩对话上下文")

        budget = int(history_budget) if history_budget and int(history_budget) > 0 else 2400
        _end_read_txn(db)
        summary_body = generate_summary(
            client, opts, new_older, prev_summary,
            history_budget=budget, status_hint=status_hint, pending_note=pending_note,
            on_delta=on_delta, state_note=state_note,
        )
        # 确定性追加待答问题原文与实时状态块，避免模型摘要改写或遗漏
        summary_body = _append_deterministic_suffix(
            summary_body, budget=summary_budget_tokens(budget),
            pending_note=pending_note, state_note=state_note,
        )

        boundary = boundary_message_before(history, fold_end)
        if boundary is None:
            raise LLMError("没有可记录摘要边界的有效消息")
        model_name = str(getattr(cfg, "model", "") or "")
        saved = save_summary(
            db, firm_id=firm_id, scope_type=scope_type, scope_id=scope_id,
            summary=summary_body, covered_id=boundary["id"],
            covered_hash=_message_hash(boundary), model=model_name,
        )
        if not saved:
            raise RuntimeError("保存对话滚动摘要失败")
        info = _compacted_info(
            total=total, dropped=fold_end, kept=total - fold_end,
            summary_text=summary_message(summary_body)["content"],
            mode="llm", source="llm",
        )
        info["covered_id"] = boundary["id"]
        return info
