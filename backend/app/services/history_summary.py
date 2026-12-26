"""目标全量历史实验经验总结。

协调者每次派发/规划/对话前，需要先看到目标下**全部**已完成实验的经验教训（包括无指标的
失败/中断实验与全部知识条目），而不是只截取最近 5 条。本模块负责：

1. collect_history：收集全部非 running 实验（按 serial 升序）及关联知识条目，并计算指纹；
2. build_llm_summary：按 token 预算分块 map-reduce 调用项目已配置的模型生成总结；
3. build_rule_summary：未配置模型 / 模型调用失败时的确定性规则总结（始终覆盖全部实验）；
4. GoalHistorySummary 缓存：仅当历史实验或知识库指纹变化时重新生成。

模块不主动 commit 调用方事务，失败时不会破坏已有缓存；所有入口都不会让协调者派发崩溃。
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from collections import OrderedDict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import Experiment, Goal, GoalHistorySummary, KnowledgeEntry
from app.providers.llm import LLMError
from app.services.context import clip_text, estimate_tokens

log = logging.getLogger("orbit")

# 最终总结占协调者上下文的比重与上下限（tokens）
HISTORY_SUMMARY_RATIO = 0.25
HISTORY_SUMMARY_MIN_TOKENS = 700
HISTORY_SUMMARY_MAX_TOKENS = 5000
# 未配置模型（规则总结 / 离线上下文）时的默认预算
HISTORY_SUMMARY_DEFAULT_TOKENS = 4000
# 明确的 map / reduce 上限，防止异常数据导致无限循环
HISTORY_SUMMARY_MAX_MAP_BATCHES = 240
HISTORY_SUMMARY_MAX_REDUCE_ROUNDS = 6

FAIL_RESULTS = ("失败",)
INTERRUPT_RESULTS = ("中断",)

MAP_SYSTEM = (
    "你是自动化实验平台的历史经验总结助手。只根据给定实验记录归纳，不得编造。"
    "输出简洁中文要点；必须保留失败/中断实验的 serial 与原因、指标变化与经验条目编号。"
)
FINAL_SYSTEM = (
    "你是自动化实验平台的研究协调者历史顾问。只根据给定摘要归纳，不得编造。"
    "输出一份覆盖全部已完成实验的中文经验总结。"
)

_locks_guard = threading.Lock()
_goal_locks: dict[int, threading.Lock] = {}


def _goal_lock(goal_id: int) -> threading.Lock:
    with _locks_guard:
        lock = _goal_locks.get(goal_id)
        if lock is None:
            lock = threading.Lock()
            _goal_locks[goal_id] = lock
        return lock


# ---------- 1) 全量历史收集 ----------
def _safe_direction(goal: Goal, exp: Experiment, db: Session) -> str:
    try:
        from app.services.sim import direction_name

        return str(direction_name(goal, exp, db) or "")
    except Exception:  # noqa: BLE001 方向名解析失败时退化为内部方向编号
        return f"方向{getattr(exp, 'kind', 0)}"


def _safe_metrics_text(goal: Goal, values) -> str:
    if not values:
        return ""
    try:
        from app.services.sim import fmt_metrics

        return str(fmt_metrics(goal, values) or "")
    except Exception:  # noqa: BLE001
        try:
            return json.dumps(values, ensure_ascii=False, default=str)
        except Exception:  # noqa: BLE001
            return ""


def _test_metrics_text(test_metrics) -> str:
    if not test_metrics:
        return ""
    try:
        text = json.dumps(test_metrics, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        text = str(test_metrics)
    return text[:400]


def _status_of(exp: Experiment) -> str:
    result = str(exp.result or "")
    state = str(exp.state or "")
    if result in INTERRUPT_RESULTS or (state == "interrupted" and result not in FAIL_RESULTS):
        return "中断"
    if result in FAIL_RESULTS:
        return "失败"
    if state == "completed":
        return "成功"
    return "中断"


def _knowledge_item(k: KnowledgeEntry) -> dict:
    return {
        "id": k.id,
        "code": str(k.code or ""),
        "kind": str(k.kind or ""),
        "content": str(k.content or ""),
        "credibility": str(getattr(k, "credibility", "") or ""),
        "experiment_id": k.experiment_id,
    }


def collect_history(db: Session, goal: Goal, up_to_serial: int | None = None) -> dict:
    """收集目标下全部已完成实验（state != running）与关联知识条目。

    ``up_to_serial`` 用于协调者派发时排除本次及之后的实验；为 None 时取全部非 running 实验。
    """
    exps_all = db.scalars(
        select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)
    ).all()
    if up_to_serial is not None:
        in_scope = [e for e in exps_all if e.serial <= int(up_to_serial)]
        excluded_ids = {e.id for e in exps_all if e.serial > int(up_to_serial)}
    else:
        in_scope = list(exps_all)
        excluded_ids = set()
    hist = [e for e in in_scope if e.state != "running"]

    knowledge_all = db.scalars(
        select(KnowledgeEntry).where(KnowledgeEntry.goal_id == goal.id).order_by(KnowledgeEntry.id)
    ).all()
    knowledge = [k for k in knowledge_all if k.experiment_id not in excluded_ids]
    by_exp_id: dict[int, list[dict]] = {}
    for k in knowledge:
        by_exp_id.setdefault(k.experiment_id, []).append(_knowledge_item(k))

    collected_ids = {e.id for e in hist}
    records: list[dict] = []
    orphan_knowledge: list[dict] = []
    for k in knowledge:
        if k.experiment_id not in collected_ids and k.experiment_id not in excluded_ids:
            item = _knowledge_item(k)
            item["experiment_id"] = None
            orphan_knowledge.append(item)

    for e in hist:
        item = {
            "serial": int(e.serial),
            "id": e.id,
            "direction": _safe_direction(goal, e, db),
            "kind": e.kind,
            "state": e.state,
            "result": str(e.result or e.state or ""),
            "status": _status_of(e),
            "refresh": e.result == "刷新最佳",
            "metrics": _safe_metrics_text(goal, e.metrics),
            "has_metrics": bool(e.metrics),
            "test_metrics": _test_metrics_text(e.test_metrics),
            "note": str(e.note or ""),
            "workspace_note": str(e.workspace_note or ""),
            "parent": int(e.parent or 0),
            "warm": bool(e.warm),
            "knowledge": by_exp_id.get(e.id, []),
        }
        records.append(item)

    stats = {
        "成功": sum(1 for r in records if r["status"] == "成功"),
        "失败": sum(1 for r in records if r["status"] == "失败"),
        "中断": sum(1 for r in records if r["status"] == "中断"),
        "刷新最佳": sum(1 for r in records if r["refresh"]),
        "未超越": sum(1 for r in records if r["result"] == "未超越"),
        "持平": sum(1 for r in records if r["result"] == "持平"),
        "无指标": sum(1 for r in records if not r["has_metrics"]),
    }

    by_direction: "OrderedDict[str, list[dict]]" = OrderedDict()
    for rec in records:
        key = rec["direction"] or "未指定方向"
        by_direction.setdefault(key, []).append(rec)

    # 假设账本二期：已证伪假设清单进入历史总结（避免重复提出同一方向），最多 REFUTED_LIMIT 条
    refuted: list[dict] = []
    try:
        from app.models import Hypothesis

        rows = db.scalars(
            select(Hypothesis)
            .where(Hypothesis.goal_id == goal.id, Hypothesis.status == "refuted")
            .order_by(Hypothesis.concluded_at.desc(), Hypothesis.id.desc())
        ).all()
        refuted = [
            {
                "code": str(h.code or ""),
                "statement": str(h.statement or ""),
                "conclusion": str(h.conclusion or ""),
                "hypothesis_id": h.id,
            }
            for h in rows[:REFUTED_LIMIT]
        ]
    except Exception:  # noqa: BLE001 旧库无假设表等情况下忽略
        refuted = []

    fp_payload = {
        "goal": goal.id,
        "experiments": [
            [
                r["serial"], r["state"], r["result"], r["direction"], r["metrics"],
                r["test_metrics"], r["note"], r["workspace_note"], r["parent"], r["warm"],
                [[k["code"], k["kind"], k["content"]] for k in r["knowledge"]],
            ]
            for r in records
        ],
        "orphan_knowledge": [[k["code"], k["kind"], k["content"]] for k in orphan_knowledge],
        "refuted_hypotheses": [[h["code"], h["statement"], h["conclusion"]] for h in refuted],
    }
    fingerprint = hashlib.sha256(
        json.dumps(fp_payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()

    first_serial = records[0]["serial"] if records else None
    last_serial = records[-1]["serial"] if records else None
    return {
        "records": records,
        "knowledge_count": len(knowledge),
        "orphan_knowledge": orphan_knowledge,
        "refuted_hypotheses": refuted,
        "stats": stats,
        "by_direction": by_direction,
        "first_serial": first_serial,
        "last_serial": last_serial,
        "up_to_serial": last_serial if last_serial is not None else int(up_to_serial or 0),
        "experiment_count": len(records),
        "fingerprint": fingerprint,
    }


REFUTED_LIMIT = 10


def _refuted_text(data: dict, statement_len: int = 50, conclusion_len: int = 40) -> str:
    """已证伪假设的一行文本；无已证伪假设时返回空串。"""
    refuted = data.get("refuted_hypotheses") or []
    if not refuted:
        return ""
    parts = []
    for h in refuted:
        item = f"{h['code']} {_plain_clip(h['statement'], statement_len)}"
        if h.get("conclusion"):
            item += f"（{_plain_clip(h['conclusion'], conclusion_len)}）"
        parts.append(item)
    return "；".join(parts)


def coverage_header(goal: Goal, data: dict) -> str:
    stats = data["stats"]
    if not data["records"]:
        return (
            f"覆盖 #— 共 0 个实验（尚无已完成实验；关联知识 {data['knowledge_count']} 条）"
        )
    return (
        f"覆盖 #{data['first_serial']}–#{data['last_serial']} 共 {data['experiment_count']} 个实验"
        f"（成功 {stats['成功']} / 失败 {stats['失败']} / 中断 {stats['中断']}；"
        f"刷新最佳 {stats['刷新最佳']} 次；关联知识 {data['knowledge_count']} 条）"
    )


def current_best_text(goal: Goal) -> str:
    source = f"EXP-{goal.top}" if goal.top else "基线"
    try:
        from app.services.sim import fmt_metrics

        metrics = str(fmt_metrics(goal, goal.best) or "") if goal.best else ""
    except Exception:  # noqa: BLE001
        metrics = ""
    return f"{source}" + (f"（{metrics}）" if metrics else "")


# ---------- 2) 预算 ----------
def summary_budget_tokens(context_tokens: int | None) -> int:
    ctx = int(context_tokens or 0)
    if ctx <= 0:
        return HISTORY_SUMMARY_DEFAULT_TOKENS
    target = int(ctx * HISTORY_SUMMARY_RATIO)
    return max(HISTORY_SUMMARY_MIN_TOKENS, min(HISTORY_SUMMARY_MAX_TOKENS, target))


def _map_input_budget(context_tokens: int) -> int:
    ctx = int(context_tokens or 0)
    if ctx <= 0:
        return 6000
    return max(600, min(int(ctx * 0.5), 12000))


# ---------- 3) 规则总结（确定性，覆盖全部实验） ----------
_RULE_CLIPS = [
    (400, 300, 200),  # layer 0：尽量完整
    (220, 180, 120),
    (120, 100, 70),
    (70, 60, 40),
    (36, 30, 24),
]


def _plain_clip(text: str, max_chars: int) -> str:
    text = " ".join(str(text or "").split())
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    return text[: max(1, max_chars - 1)] + "…"


def _serial_ranges(serials: list[int]) -> str:
    values = sorted({int(s) for s in serials})
    if not values:
        return "无"
    parts: list[str] = []
    start = prev = values[0]
    for v in values[1:]:
        if v == prev + 1:
            prev = v
            continue
        parts.append(f"#{start}" if start == prev else f"#{start}–#{prev}")
        start = prev = v
    parts.append(f"#{start}" if start == prev else f"#{start}–#{prev}")
    return "、".join(parts)


def _direction_best(goal: Goal, items: list[dict]) -> str:
    refreshed = [r for r in items if r["refresh"] and r["metrics"]]
    if refreshed:
        r = refreshed[-1]
        return f"#{r['serial']} {r['metrics']}"
    with_metrics = [r for r in items if r["metrics"]]
    if with_metrics:
        r = with_metrics[-1]
        return f"#{r['serial']} {r['metrics']}"
    return "无有效指标"


def _rule_text(goal: Goal, data: dict, layer: int) -> str:
    note_len, know_len, _ = _RULE_CLIPS[min(layer, len(_RULE_CLIPS) - 1)]
    records = data["records"]
    lines = [coverage_header(goal, data), f"当前最佳：{current_best_text(goal)}"]

    if not records and not data["orphan_knowledge"]:
        lines.append("尚无已完成实验，暂无历史经验教训。")
        refuted_text = _refuted_text(data)
        if refuted_text:
            lines.append("## 已证伪假设（假设账本，后续不要重复提出同一方向）")
            lines.append("- " + refuted_text)
        return "\n".join(lines)

    # 失败 / 中断实验：任何压缩层级都逐条保留 serial 与原因
    bad = [r for r in records if r["status"] in ("失败", "中断")]
    lines.append(f"## 失败/中断实验（共 {len(bad)} 个，全部保留）")
    if bad:
        for r in bad:
            parts = [f"#{r['serial']}", r["direction"] or "未指定方向", r["status"]]
            if r["metrics"]:
                parts.append(r["metrics"])
            if r["note"]:
                parts.append("原因：" + _plain_clip(r["note"], note_len))
            elif r["workspace_note"]:
                parts.append("改动：" + _plain_clip(r["workspace_note"], note_len))
            if r["workspace_note"] and r["note"]:
                parts.append("改动：" + _plain_clip(r["workspace_note"], note_len))
            lines.append("- " + " · ".join(parts))
            if layer <= 1:
                for k in r["knowledge"]:
                    lines.append(
                        f"  - 经验 [{k['code']}][{k['kind']}] {_plain_clip(k['content'], know_len)}"
                    )
    else:
        lines.append("- 无")

    # 各方向结论（成功实验按方向聚合，失败/中断计数保留）
    lines.append("## 各方向结论（成功原因 / 失败原因 / 踩坑与规避）")
    for direction, items in data["by_direction"].items():
        succ = [r for r in items if r["status"] == "成功"]
        fail = [r for r in items if r["status"] == "失败"]
        inter = [r for r in items if r["status"] == "中断"]
        all_serials = [r["serial"] for r in items]
        if layer == 0:
            detail = "；".join(
                f"#{r['serial']}={r['result'] or r['state']}"
                + (f"({r['metrics']})" if r["metrics"] else "(无指标)")
                for r in items
            )
        else:
            chunks = [f"成功 {len(succ)} 个（{_serial_ranges([r['serial'] for r in succ])}）" if succ else "成功 0 个"]
            if fail:
                chunks.append(f"失败 {len(fail)} 个（{_serial_ranges([r['serial'] for r in fail])}）")
            if inter:
                chunks.append(f"中断 {len(inter)} 个（{_serial_ranges([r['serial'] for r in inter])}）")
            chunks.append(f"全部 serial：{_serial_ranges(all_serials)}")
            detail = "；".join(chunks)
        lines.append(
            f"- {direction}：共 {len(items)} 个（成功 {len(succ)} / 失败 {len(fail)} / 中断 {len(inter)}）；"
            f"{detail}；方向最佳：{_direction_best(goal, items)}"
        )
        if layer <= 2:
            for r in succ:
                if layer == 0:
                    lines.append(
                        f"  - 成功 #{r['serial']} {r['result'] or 'completed'}"
                        + (f" {r['metrics']}" if r["metrics"] else "")
                        + (f"：{_plain_clip(r['note'], note_len)}" if r["note"] else "")
                    )
                for k in r["knowledge"]:
                    lines.append(
                        f"  - 经验 [{k['code']}][{k['kind']}] {_plain_clip(k['content'], know_len)}"
                    )
            if layer == 2:
                for r in items:
                    if r["status"] != "成功":
                        for k in r["knowledge"]:
                            lines.append(
                                f"  - 经验 [{k['code']}][{k['kind']}] {_plain_clip(k['content'], know_len)}"
                            )
        elif layer >= 3:
            # 最小层级也只保留知识条目编号 + 极简内容，避免丢失
            for r in items:
                for k in r["knowledge"]:
                    lines.append(f"  - [{k['code']}] {_plain_clip(k['content'], know_len)}")

    # 已证实 / 未证实假设 + 重复尝试且无效的方向
    confirmed = []
    unconfirmed = []
    repeated_ineffective = []
    for direction, items in data["by_direction"].items():
        succ = [r for r in items if r["status"] == "成功"]
        refresh = [r for r in items if r["refresh"]]
        if refresh:
            confirmed.append(f"{direction}（刷新最佳 {len(refresh)} 次：{_serial_ranges([r['serial'] for r in refresh])}）")
        elif succ:
            unconfirmed.append(f"{direction}（成功 {len(succ)} 次：{_serial_ranges([r['serial'] for r in succ])}，未刷新最佳）")
        bad_here = [r for r in items if r["status"] in ("失败", "中断") or r["result"] == "未超越"]
        if len(bad_here) >= 2 and not refresh:
            repeated_ineffective.append(
                f"{direction}（{len(bad_here)} 次失败/未超越/中断：{_serial_ranges([r['serial'] for r in bad_here])}，避免重复）"
            )
    lines.append("## 已证实 / 未证实假设")
    lines.append("- 已证实（刷新最佳）：" + ("；".join(confirmed) if confirmed else "暂无"))
    lines.append("- 未证实 / 收益有限：" + ("；".join(unconfirmed) if unconfirmed else "暂无"))
    refuted_text = _refuted_text(data)
    if refuted_text:
        lines.append("## 已证伪假设（假设账本，后续不要重复提出同一方向）")
        lines.append("- " + refuted_text)
    lines.append("## 重复尝试过且无效的改动（后续应避免直接重复）")
    lines.append("- " + ("；".join(repeated_ineffective) if repeated_ineffective else "暂无"))

    # 当前最佳与指标变化
    refreshes = [r for r in records if r["refresh"]]
    if refreshes:
        trail = "；".join(
            f"#{r['serial']} {r['metrics'] or '(无指标)'}" for r in refreshes[-8:]
        )
    else:
        trail = "无刷新最佳记录"
    lines.append("## 当前最佳与指标变化")
    lines.append(f"- 当前最佳：{current_best_text(goal)}；刷新最佳轨迹：{trail}")
    if data["orphan_knowledge"]:
        lines.append(f"## 目标级知识条目（{len(data['orphan_knowledge'])} 条）")
        for k in data["orphan_knowledge"]:
            lines.append(f"- [{k['code']}][{k['kind']}] {_plain_clip(k['content'], know_len)}")

    lines.append(
        "- 下一步建议：优先在已刷新最佳的方向上做小幅复验与正交组合；"
        "避开上面列出的重复无效方向；新实验需针对失败/中断原因（见 note/改动）做规避，并在实验后补充知识条目。"
    )
    return "\n".join(lines)


def build_rule_summary(goal: Goal, data: dict, budget_tokens: int) -> str:
    """确定性规则总结：逐层压缩，始终保留全部失败/中断 serial 与各方向结论。"""
    budget = max(256, int(budget_tokens or HISTORY_SUMMARY_DEFAULT_TOKENS))
    for layer in range(len(_RULE_CLIPS)):
        text = _rule_text(goal, data, layer)
        if estimate_tokens(text) <= budget:
            return text
    text = _rule_text(goal, data, len(_RULE_CLIPS) - 1)
    if estimate_tokens(text) <= budget:
        return text
    # 极端兜底：保留头部覆盖信息，截断尾部
    head = coverage_header(goal, data) + f"\n当前最佳：{current_best_text(goal)}\n"
    return head + clip_text(text, max(128, budget - estimate_tokens(head)))


# ---------- 4) 模型分块 map-reduce 总结 ----------
def _render_record(rec: dict, clip_len: int = 600) -> str:
    parts = [
        f"#{rec['serial']}",
        f"方向={rec['direction'] or '未指定方向'}",
        f"结果={rec['result'] or rec['state']}",
        f"状态={rec['status']}/{rec['state']}",
    ]
    if rec["metrics"]:
        parts.append(f"指标={rec['metrics']}")
    else:
        parts.append("指标=无")
    if rec["test_metrics"]:
        parts.append(f"测试指标={rec['test_metrics'][:240]}")
    if rec["parent"]:
        parts.append(f"父实验=#{rec['parent']}")
    if rec["note"]:
        parts.append("note=" + _plain_clip(rec["note"], clip_len))
    if rec["workspace_note"]:
        parts.append("改动=" + _plain_clip(rec["workspace_note"], clip_len))
    for k in rec["knowledge"]:
        parts.append(
            f"经验[{k['code']}|{k['kind']}]=" + _plain_clip(k["content"], clip_len)
        )
    return "｜".join(parts)


def _fit_record_text(rec: dict, max_tokens: int) -> str:
    text = ""
    for clip_len in (600, 320, 160, 80, 40, 20):
        text = _render_record(rec, clip_len)
        if estimate_tokens(text) <= max_tokens:
            return text
    return clip_text(text, max(64, max_tokens))


def _make_batches(records: list[dict], batch_budget: int) -> list[tuple[list[dict], str]]:
    """把全部实验记录按预算分组；每条记录必须进入某一批，分批循环有明确上限。"""
    budget = max(200, int(batch_budget))
    batches: list[tuple[list[dict], str]] = []
    cur: list[dict] = []
    cur_text = ""
    idx = 0
    total = len(records)
    while idx < total:
        rec = records[idx]
        item = _fit_record_text(rec, max(96, budget - 64))
        candidate = item if not cur_text else cur_text + "\n\n" + item
        if cur and estimate_tokens(candidate) > budget:
            batches.append((cur, cur_text))
            cur, cur_text = [], ""
            if len(batches) >= HISTORY_SUMMARY_MAX_MAP_BATCHES:
                # 达到上限：剩余记录压缩为最后一批，确保不丢任何 serial
                rest = records[idx:]
                rest_text = "\n".join(_fit_record_text(r, 80) for r in rest)
                batches.append((rest, clip_text(rest_text, budget * 2)))
                idx = total
                break
            continue
        cur.append(rec)
        cur_text = candidate
        idx += 1
    if cur:
        batches.append((cur, cur_text))
    return batches


def _group_texts(texts: list[str], budget: int) -> list[list[str]]:
    groups: list[list[str]] = []
    cur: list[str] = []
    cur_tokens = 0
    for text in texts:
        t = clip_text(text, max(128, budget - 64))
        tokens = estimate_tokens(t)
        if cur and cur_tokens + tokens > budget:
            groups.append(cur)
            cur, cur_tokens = [], 0
        cur.append(t)
        cur_tokens += tokens
    if cur:
        groups.append(cur)
    return groups


def _chat(client, messages: list[dict], *, max_tokens: int) -> str:
    res = client.chat(messages, temperature=0.2, max_tokens=max(64, int(max_tokens)))
    text = str(res.get("content") or "").strip()
    if not text:
        raise LLMError("模型返回了空的历史总结")
    return text


def build_llm_summary(client, cfg, opts: dict, goal: Goal, data: dict, budget_tokens: int) -> str:
    """按上下文预算分块 map → reduce → final，覆盖全部实验。调用失败抛 LLMError/异常。"""
    from app.services.agent import _compaction_client

    # 摘要类调用统一走压缩客户端：优先 compact_model、强制关闭深度思考
    client = _compaction_client(client, (opts or {}).get("compact_model"))
    context_tokens = int((opts or {}).get("context_tokens") or 0)
    if context_tokens <= 0:
        raise LLMError("未配置模型上下文窗口（tokens）")
    budget = max(256, int(budget_tokens or HISTORY_SUMMARY_DEFAULT_TOKENS))
    map_input_budget = _map_input_budget(context_tokens)
    batch_budget = max(240, map_input_budget - 480)
    max_out = int((opts or {}).get("max_output_tokens") or 1200)
    # 输出上限也不能超过上下文窗口里扣除输入后的余量
    avail_out = max(128, context_tokens - map_input_budget - 320)
    map_out = max(128, min(900, max_out, avail_out))
    merge_out = max(160, min(1400, max_out, avail_out))

    batches = _make_batches(data["records"], batch_budget)
    stats_text = (
        f"目标：{goal.name}；{coverage_header(goal, data)}；当前最佳：{current_best_text(goal)}。"
    )
    refuted_text = _refuted_text(data, statement_len=80, conclusion_len=60)
    if refuted_text:
        stats_text += f"\n已证伪假设（假设账本，避免重复提出同一方向）：{refuted_text}。"
    parts: list[str] = []
    for i, (recs, text) in enumerate(batches):
        serials = [r["serial"] for r in recs]
        user = "\n".join(
            [
                stats_text,
                f"本批实验（第 {i + 1}/{len(batches)} 批，共 {len(recs)} 条，serial：{_serial_ranges(serials)}）：",
                text,
                "",
                "请总结本批实验：1) 各方向/结果的经验教训（成功原因、失败原因、踩坑与规避）；"
                "2) 失败/中断实验的 serial、原因与 note；3) 涉及的知识条目编号与要点；"
                "4) 对后续实验的启示。不要编造未出现的信息。",
            ]
        )
        out = _chat(
            client,
            [{"role": "system", "content": MAP_SYSTEM}, {"role": "user", "content": user}],
            max_tokens=map_out,
        )
        parts.append(f"[批 {i + 1}/{len(batches)}：{_serial_ranges(serials)}]\n{out}")

    # reduce：多轮合并直到只剩一份（有明确轮次上限）
    rounds = 0
    while len(parts) > 1 and rounds < HISTORY_SUMMARY_MAX_REDUCE_ROUNDS:
        rounds += 1
        groups = _group_texts(parts, batch_budget)
        if len(groups) >= len(parts) and len(parts) > 1:
            # 单条摘要本身超过预算时先裁剪，再尝试合并
            clipped = [clip_text(p, max(128, batch_budget // len(parts))) for p in parts]
            groups = _group_texts(clipped, batch_budget)
        new_parts: list[str] = []
        for gi, group in enumerate(groups):
            user = "\n".join(
                [
                    stats_text,
                    f"以下是第 {rounds} 轮合并的第 {gi + 1}/{len(groups)} 组分批摘要：",
                    "\n\n".join(group),
                    "",
                    "请合并为一份连贯摘要：去重但不丢任何失败/中断实验的 serial 与教训，"
                    "保留关键知识条目编号、已证实/未证实方向、重复无效改动与当前最佳变化。不要编造。",
                ]
            )
            out = _chat(
                client,
                [{"role": "system", "content": MAP_SYSTEM}, {"role": "user", "content": user}],
                max_tokens=merge_out,
            )
            new_parts.append(out)
        if len(new_parts) >= len(parts) and len(groups) == len(parts):
            break
        parts = new_parts
    if len(parts) > 1:
        per = max(160, batch_budget // max(1, len(parts)))
        parts = [clip_text(p, per) for p in parts]

    header = coverage_header(goal, data)
    body_budget = max(160, budget - estimate_tokens(header) - 12)
    merged = clip_text("\n\n".join(parts), max(200, batch_budget))
    final_user = "\n".join(
        [
            stats_text,
            "以下是全部分批摘要（覆盖全部已完成实验）：",
            merged,
            "",
            f"请生成最终历史实验总结（不超过约 {body_budget} tokens 的简洁中文），必须包含：",
            f"1) 开头写明覆盖范围：{header}；",
            "2) 按方向/结果归纳经验教训：成功原因、失败原因、踩过的坑与规避建议；",
            "3) 已证实 / 未证实假设；4) 重复尝试过且无效的改动（后续避免重复）；",
            "5) 当前最佳与指标变化；6) 全部失败/中断实验的 serial 与原因要点；7) 下一步建议；"
            "8) 已证伪假设（假设账本的证伪清单，单列一节并提醒不要重复提出同一方向）。",
            "不得丢失失败/中断实验与知识条目，只引用给定信息，不要编造。",
        ]
    )
    final_max = max(160, min(budget, max_out, avail_out))
    out = _chat(
        client,
        [{"role": "system", "content": FINAL_SYSTEM}, {"role": "user", "content": final_user}],
        max_tokens=final_max,
    )
    out = out.strip()
    lines = out.splitlines()
    if lines and lines[0].lstrip().startswith("覆盖") and "个实验" in lines[0]:
        lines = lines[1:]
    body = "\n".join(lines).strip()
    body = clip_text(body, body_budget) if body else ""
    return header + ("\n" + body if body else "")


# ---------- 5) 缓存与入口 ----------
def _row_dict(row: GoalHistorySummary) -> dict:
    return {
        "goal_id": row.goal_id,
        "fingerprint": row.fingerprint,
        "up_to_serial": int(row.up_to_serial or 0),
        "experiment_count": int(row.experiment_count or 0),
        "knowledge_count": int(row.knowledge_count or 0),
        "content": row.content or "",
        "method": row.method or "rule",
        "model": row.model or "",
        "error": row.error or "",
    }


def _save_cache(db: Session, goal: Goal, data: dict, *, content: str, method: str, model: str, error: str) -> None:
    try:
        with db.begin_nested():
            row = db.scalar(select(GoalHistorySummary).where(GoalHistorySummary.goal_id == goal.id))
            if row is None:
                row = GoalHistorySummary(goal_id=goal.id, firm_id=goal.firm_id)
                db.add(row)
            row.firm_id = goal.firm_id
            row.fingerprint = data["fingerprint"]
            row.up_to_serial = int(data["up_to_serial"] or 0)
            row.experiment_count = int(data["experiment_count"])
            row.knowledge_count = int(data["knowledge_count"])
            row.content = content
            row.method = method
            row.model = model or ""
            row.error = error or ""
            if row.created_at is None:
                row.created_at = utcnow()
            row.updated_at = utcnow()
    except Exception as exc:  # noqa: BLE001 缓存写入失败不影响本次总结返回
        log.warning("保存目标 %s 历史总结缓存失败：%s", goal.id, exc)


def _resolve_client(db: Session, goal: Goal, settings, transport, client, cfg, opts):
    if client is not None:
        return client, cfg, opts
    if settings is None:
        return None, None, None
    try:
        from app.services.agent import get_agent_client

        found = get_agent_client(db, goal.project.owner_id, settings, transport, role="compaction")
    except Exception as exc:  # noqa: BLE001
        log.warning("解析历史总结模型客户端失败：%s", exc)
        return None, None, None
    if not found:
        return None, None, None
    return found


def get_history_summary(
    db: Session,
    goal: Goal,
    *,
    settings=None,
    transport=None,
    up_to_serial: int | None = None,
    client=None,
    cfg=None,
    opts=None,
    allow_model: bool = True,
) -> dict:
    """获取（或生成并缓存）目标全量历史总结。永不抛出：模型失败自动降级为规则总结。

    ``allow_model=False`` 时只读缓存，未命中则生成规则总结（不发起模型调用），
    供任务书/工作区/回报等高频路径复用派发阶段已生成的总结。
    """
    data = collect_history(db, goal, up_to_serial)
    fingerprint = data["fingerprint"]
    if allow_model:
        client, cfg, opts = _resolve_client(db, goal, settings, transport, client, cfg, opts)
    else:
        client, cfg, opts = None, None, None
    context_tokens = int((opts or {}).get("context_tokens") or 0) if opts else 0
    budget = summary_budget_tokens(context_tokens)

    with _goal_lock(int(goal.id)):
        existing = db.scalar(select(GoalHistorySummary).where(GoalHistorySummary.goal_id == goal.id))
        cached_valid = bool(
            existing is not None
            and existing.fingerprint == fingerprint
            and (existing.content or "").strip()
        )
        if cached_valid:
            # 同一指纹命中缓存：模型或规则总结都直接复用，仅指纹变化时重算
            return _row_dict(existing)

        error = ""
        model_content = None
        if client is not None and int(data["experiment_count"]) > 0:
            try:
                model_content = build_llm_summary(client, cfg, opts or {}, goal, data, budget)
            except Exception as exc:  # noqa: BLE001
                error = str(getattr(exc, "message", "") or exc)[:400]
                log.warning("目标 %s 历史总结模型调用失败，降级为规则总结：%s", goal.id, error)

        if model_content is None and cached_valid:
            # 失败时保留已有缓存，不用失败结果覆盖
            return _row_dict(existing)

        if model_content is not None:
            method = "model"
            content = model_content
            model_name = str(getattr(cfg, "model", "") or "")
        else:
            method = "rule"
            content = build_rule_summary(goal, data, budget)
            model_name = str(getattr(cfg, "model", "") or "") if client is not None else ""

        _save_cache(
            db, goal, data, content=content, method=method, model=model_name, error=error
        )
        try:
            from app.services import ops as ops_svc

            method_label = "模型总结" if method == "model" else "规则总结"
            event_status = "error" if error else "ok"
            summary = (
                f"为目标「{goal.name}」生成历史总结（{method_label}，"
                f"{int(data['experiment_count'])} 个实验）"
            )
            if error:
                summary += f"：{error[:160]}"
            ops_svc.record_event(
                db, category="evaluation", action="history.summary", status=event_status,
                actor="model_expert" if method == "model" else "system",
                firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
                summary=summary,
                detail={"goal_id": goal.id, "method": method, "model": model_name,
                        "experiment_count": int(data["experiment_count"]),
                        "knowledge_count": int(data["knowledge_count"]), "error": error[:300]},
            )
        except Exception:  # noqa: BLE001 评估事件失败不影响总结返回
            pass
        return {
            "goal_id": goal.id,
            "fingerprint": fingerprint,
            "up_to_serial": int(data["up_to_serial"] or 0),
            "experiment_count": int(data["experiment_count"]),
            "knowledge_count": int(data["knowledge_count"]),
            "content": content,
            "method": method,
            "model": model_name,
            "error": error,
        }


def history_summary_payload(
    db: Session,
    goal: Goal,
    *,
    settings=None,
    transport=None,
    up_to_serial: int | None = None,
    client=None,
    cfg=None,
    opts=None,
    allow_model: bool = True,
) -> dict:
    """注入上下文的总结结构；任何异常都退化为最小安全结构，不影响协调者派发。"""
    try:
        row = get_history_summary(
            db,
            goal,
            settings=settings,
            transport=transport,
            up_to_serial=up_to_serial,
            client=client,
            cfg=cfg,
            opts=opts,
            allow_model=allow_model,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("目标 %s 历史总结生成异常：%s", goal.id, exc)
        row = {
            "experiment_count": 0,
            "knowledge_count": 0,
            "up_to_serial": int(up_to_serial or 0),
            "content": f"历史实验总结生成失败：{str(exc)[:200]}",
            "method": "rule",
            "model": "",
        }
    # 假设账本二期：已证伪假设清单随总结进入上下文（避免重复提出同一方向）；查询失败不影响总结
    refuted_hypotheses: list[dict] = []
    try:
        from app.services import hypothesis_eval

        refuted_hypotheses = hypothesis_eval.refuted_hypotheses(db, goal)
    except Exception:  # noqa: BLE001
        log.warning("目标 %s 已证伪假设清单读取失败", getattr(goal, "id", None), exc_info=True)
    return {
        "覆盖实验数": int(row.get("experiment_count") or 0),
        "截至": int(row.get("up_to_serial") or 0),
        "关联知识数": int(row.get("knowledge_count") or 0),
        "总结": str(row.get("content") or ""),
        "生成方式": str(row.get("method") or "rule"),
        "模型": str(row.get("model") or ""),
        "已证伪假设": [
            {"code": h["code"], "statement": h["statement"], "conclusion": h["conclusion"]}
            for h in refuted_hypotheses
        ],
    }


def clip_summary_payload(payload: dict | None, max_tokens: int) -> dict:
    """按注入预算裁剪总结正文（不修改缓存原值）。"""
    if not isinstance(payload, dict):
        return {}
    out = dict(payload)
    text = str(out.get("总结") or "")
    if max_tokens > 0 and estimate_tokens(text) > max_tokens:
        out["总结"] = clip_text(text, max(64, int(max_tokens)))
        out["已压缩注入"] = True
    return out
