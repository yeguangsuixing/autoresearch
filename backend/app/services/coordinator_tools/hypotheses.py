"""研究假设账本：数据层、DTO、总览与紧凑上下文文本。"""
import re

from sqlalchemy import select

from app.db.base import local_str
from app.models import Experiment, Hypothesis, HypothesisExperiment
from app.services import hypothesis_eval
from app.services.sim import metric_names

from .common import _clip_chars

# ---------- 研究假设账本 ----------
HYPOTHESIS_STATUSES = ("open", "testing", "supported", "refuted", "inconclusive", "dropped")
HYPOTHESIS_CONCLUDE_STATUSES = ("supported", "refuted", "inconclusive", "dropped")
HYPOTHESIS_RELATIONS = ("tests", "control", "ablation")
HYPOTHESIS_STATEMENT_MAX = 300
HYPOTHESIS_RATIONALE_MAX = 2000
HYPOTHESIS_CONCLUSION_MAX = 1000
HYPOTHESIS_CODE_MAX = 16
PREDICTED_OPS = (">=", "<=", ">", "<")
# 每目标未结论（open/testing）假设上限 30 条；全部状态合计上限 100 条
HYPOTHESIS_MAX_ACTIVE = 30
HYPOTHESIS_MAX_TOTAL = 100
# 上下文里的紧凑账本上限（字符数）
HYPOTHESIS_LEDGER_MAX_CHARS = 1500
HYPOTHESIS_LEDGER_CONCLUDED_LIMIT = 10
HYPOTHESIS_LEDGER_REFUTED_LIMIT = 5


def _statement_key(text: str) -> str:
    """statement 去重用的简单规范化：去掉全部空白并转小写。"""
    return re.sub(r"\s+", "", str(text or "")).lower()


def _normalize_predicted(raw) -> dict | None:
    """校验并规范化 predicted：{metric, op, target, test_set}；None 表示不设预期。"""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("predicted 必须是对象（metric/op/target/test_set）")
    metric = raw.get("metric")
    if not isinstance(metric, str) or not metric.strip():
        raise ValueError("predicted.metric 不能为空")
    op = raw.get("op")
    if op not in PREDICTED_OPS:
        raise ValueError("predicted.op 只能是 >=、<=、> 或 <")
    target = raw.get("target")
    if isinstance(target, bool) or not isinstance(target, (int, float)):
        raise ValueError("predicted.target 必须是数值")
    test_set = raw.get("test_set")
    if test_set is None:
        test_set = ""
    if not isinstance(test_set, str):
        raise ValueError("predicted.test_set 必须是字符串")
    return {
        "metric": metric.strip()[:120],
        "op": op,
        "target": target,
        "test_set": test_set.strip()[:120],
    }


def _normalize_hypothesis_code(raw, goal_id: int, db) -> str:
    """校验用户指定的 code：非空、≤16 字符、目标内唯一。"""
    code = str(raw or "").strip()
    if not code or len(code) > HYPOTHESIS_CODE_MAX:
        raise ValueError(f"code 须为 1 至 {HYPOTHESIS_CODE_MAX} 个字符")
    exists = db.scalar(
        select(Hypothesis.id).where(Hypothesis.goal_id == goal_id, Hypothesis.code == code)
    )
    if exists is not None:
        raise ValueError(f"假设编号 {code} 已存在，请换一个编号或留空自动生成")
    return code


def _next_hypothesis_code(db, goal_id: int) -> str:
    """生成下一个 H{n} 编号：取已有 H 数字编号最大值 +1，并避开已占用的编号。"""
    used = set(db.scalars(select(Hypothesis.code).where(Hypothesis.goal_id == goal_id)).all())
    max_n = 0
    for code in used:
        m = re.fullmatch(r"H(\d+)", str(code or ""))
        if m:
            max_n = max(max_n, int(m.group(1)))
    n = max_n + 1
    while f"H{n}" in used:
        n += 1
    return f"H{n}"


def _hypothesis_experiment_rows(db, goal, hypothesis_ids: list[int]) -> dict[int, list[dict]]:
    """批量取假设关联的实验（按实验序号升序）：{hypothesis_id: [{serial, relation, result, metrics, ...}]}。

    二期起每项另带自动判定字段：verdict（predicted_met/predicted_not_met/inconclusive/null）、
    verdict_note、verdict_metrics（含 repeats / has_control，假设级证据汇总可直接从这些行派生）；
    另带 state（completed 等，供 evidence 只统计已完成实验）。
    """
    out: dict[int, list[dict]] = {hid: [] for hid in hypothesis_ids}
    if not hypothesis_ids:
        return out
    names = metric_names(goal)
    rows = db.execute(
        select(HypothesisExperiment, Experiment)
        .join(Experiment, Experiment.id == HypothesisExperiment.experiment_id)
        .where(
            HypothesisExperiment.hypothesis_id.in_(hypothesis_ids),
            Experiment.goal_id == goal.id,
        )
        .order_by(Experiment.serial, HypothesisExperiment.id)
    ).all()
    for link, exp in rows:
        metrics: dict = {}
        if exp.metrics:
            metrics = {
                names[i]: exp.metrics[i] for i in range(min(len(names), len(exp.metrics)))
            }
        out.setdefault(link.hypothesis_id, []).append({
            "serial": exp.serial,
            "relation": link.relation,
            "state": exp.state or "",
            "result": exp.result or "",
            "metrics": metrics,
            "verdict": link.verdict,
            "verdict_note": link.verdict_note or "",
            "verdict_metrics": link.verdict_metrics,
        })
    return out


def _hypothesis_evidence(experiments: list[dict]) -> dict:
    """由关联实验行派生假设级证据：{repeats, has_control, met_count, not_met_count, recommended}。"""
    return hypothesis_eval.evidence_from_rows(experiments)


def _hypothesis_dto(hyp: Hypothesis, experiments: list[dict]) -> dict:
    """假设 DTO（字段名与前端约定一致）；evidence 为假设级自动证据汇总。"""
    return {
        "id": hyp.id,
        "code": hyp.code,
        "statement": hyp.statement,
        "rationale": hyp.rationale or "",
        "predicted": hyp.predicted,
        "status": hyp.status,
        "conclusion": hyp.conclusion or "",
        "concluded_by": hyp.concluded_by or "",
        "concluded_at": local_str(hyp.concluded_at) or "",
        "experiments": experiments,
        "evidence": _hypothesis_evidence(experiments),
        "created_at": local_str(hyp.created_at) or "",
        "updated_at": local_str(hyp.updated_at) or "",
    }


def _hypothesis_counts(rows: list[Hypothesis]) -> dict:
    counts = {s: 0 for s in HYPOTHESIS_STATUSES}
    for h in rows:
        if h.status in counts:
            counts[h.status] += 1
    return {"total": len(rows), **counts}


def hypotheses_overview(db, goal, *, status: str | None = None) -> dict:
    """本目标假设账本（按 id 升序）及计数；status 可选过滤列表，counts 始终统计全量。"""
    if status is not None and status not in HYPOTHESIS_STATUSES:
        raise ValueError(
            "status 只能是 open、testing、supported、refuted、inconclusive 或 dropped"
        )
    rows = db.scalars(
        select(Hypothesis).where(Hypothesis.goal_id == goal.id).order_by(Hypothesis.id)
    ).all()
    counts = _hypothesis_counts(rows)
    selected = [h for h in rows if status is None or h.status == status]
    linked = _hypothesis_experiment_rows(db, goal, [h.id for h in selected])
    items = [_hypothesis_dto(h, linked.get(h.id, [])) for h in selected]
    # 顶层同时给出 counts 与各状态计数，兼容工具侧「顶层统计」的读取方式
    return {"hypotheses": items, "counts": counts, **counts}


def compact_hypotheses_text(db, goal) -> str:
    """协调者/模型训练专家上下文用的紧凑假设账本（≤1500 字）。

    open/testing 全列；已结论的只列最近 10 条；另列最近若干已证伪 statement 摘要，避免重复提出。
    """
    rows = db.scalars(
        select(Hypothesis).where(Hypothesis.goal_id == goal.id).order_by(Hypothesis.id)
    ).all()
    counts = _hypothesis_counts(rows)
    header = (
        f"【假设账本】共 {counts['total']} 条：open {counts['open']} · testing {counts['testing']} · "
        f"supported {counts['supported']} · refuted {counts['refuted']} · "
        f"inconclusive {counts['inconclusive']} · dropped {counts['dropped']}"
    )
    if not rows:
        return header + "\n尚无假设；可用 add_hypothesis 登记可检验假设。"
    active = [h for h in rows if h.status in ("open", "testing")]
    concluded = [h for h in rows if h.status not in ("open", "testing")]
    concluded.sort(key=lambda h: (h.concluded_at or h.updated_at or h.created_at), reverse=True)

    linked = _hypothesis_experiment_rows(db, goal, [h.id for h in rows])

    exp_labels = {
        "predicted_met": "满足", "predicted_not_met": "不满足", "inconclusive": "无法判定",
    }

    def exp_text(hyp: Hypothesis) -> str:
        items = linked.get(hyp.id, [])
        if not items:
            return "未关联实验"
        def one(e: dict) -> str:
            label = exp_labels.get(e.get("verdict") or "")
            return f"#{e['serial']} {e['relation']}" + (f"[{label}]" if label else "")
        return "、".join(one(e) for e in items[:8]) + (
            f" 等 {len(items)} 个" if len(items) > 8 else ""
        )

    def evidence_text(hyp: Hypothesis) -> str:
        ev = _hypothesis_evidence(linked.get(hyp.id, []))
        if ev["recommended"] == hypothesis_eval.VERDICT_NEEDS_MORE_DATA:
            reason = "无对照" if not ev["has_control"] else f"仅 {ev['repeats']} 个验证实验"
            return f"｜证据：{ev['repeats']} 验证实验/{'有' if ev['has_control'] else '无'}对照（{reason}）"
        return f"｜证据充分，自动推荐 {ev['recommended']}"

    def predicted_text(hyp: Hypothesis) -> str:
        p = hyp.predicted
        if not isinstance(p, dict) or not p.get("metric"):
            return ""
        tail = f" @ {p.get('test_set')}" if p.get("test_set") else ""
        return f"｜预测：{p.get('metric')} {p.get('op')} {p.get('target')}{tail}"

    lines: list[str] = [header]
    omitted = 0
    if active:
        lines.append("进行中/待验证（open/testing）：")
        for h in active:
            ev = _hypothesis_evidence(linked.get(h.id, []))
            line = (
                f"- {h.code} [{h.status}] {_clip_chars(h.statement, 90)}"
                f"{predicted_text(h)}{evidence_text(h)}｜实验：{exp_text(h)}"
            )
            if ev["recommended"] == hypothesis_eval.VERDICT_NEEDS_MORE_DATA:
                line += " (需补证据)"
            if h.rationale:
                line += f"｜依据：{_clip_chars(h.rationale, 40)}"
            lines.append(line)
    if concluded:
        lines.append(f"最近结论（最多 {HYPOTHESIS_LEDGER_CONCLUDED_LIMIT} 条）：")
        for h in concluded[:HYPOTHESIS_LEDGER_CONCLUDED_LIMIT]:
            line = (
                f"- {h.code} [{h.status}] {_clip_chars(h.statement, 70)}"
                f" → {_clip_chars(h.conclusion or '未填写结论', 60)}｜实验：{exp_text(h)}"
            )
            lines.append(line)
    refuted = [h for h in concluded if h.status == "refuted"]
    if refuted:
        lines.append("已证伪（避免重复提出同一方向）：")
        for h in refuted[:HYPOTHESIS_LEDGER_REFUTED_LIMIT]:
            lines.append(f"- {h.code} {_clip_chars(h.statement, 70)}")

    # 逐行拼装并控制总长度（≤1500 字）；超出时保留前面的行并给出省略说明
    out: list[str] = []
    total = 0
    for idx, line in enumerate(lines):
        # 为可能的省略说明预留空间
        reserve = 24 if idx < len(lines) - 1 else 0
        if total + len(line) + 1 + reserve > HYPOTHESIS_LEDGER_MAX_CHARS:
            omitted = len(lines) - idx
            break
        out.append(line)
        total += len(line) + 1
    if omitted:
        note = f"…（其余 {omitted} 行已省略，详见 list_hypotheses）"
        if total + len(note) > HYPOTHESIS_LEDGER_MAX_CHARS:
            note = _clip_chars(note, max(1, HYPOTHESIS_LEDGER_MAX_CHARS - total))
        out.append(note)
    text = "\n".join(out)
    if len(text) > HYPOTHESIS_LEDGER_MAX_CHARS:
        text = text[: HYPOTHESIS_LEDGER_MAX_CHARS - 1] + "…"
    return text


def _record_hypothesis_event(db, goal, action, summary, detail, *, actor="coordinator"):
    """运维事件（goal.audit 可见）：假设类事件归入「对话与待办」类别。"""
    from app.services import ops as ops_svc

    ops_svc.record_event(
        db, category="chat", action=action, status="ok", actor=actor,
        firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
        summary=summary, detail=detail,
    )


def _create_hypothesis(
    db, goal, *, statement: str, rationale: str, predicted: dict | None, code: str | None,
    created_by: str, check_active: bool = True,
) -> tuple[Hypothesis, bool]:
    """新建假设（不提交）：返回 (hypothesis, duplicate)。重复 statement 时返回已存在的那条。"""
    key = _statement_key(statement)
    existing_rows = db.scalars(
        select(Hypothesis).where(Hypothesis.goal_id == goal.id).order_by(Hypothesis.id)
    ).all()
    for h in existing_rows:
        if _statement_key(h.statement) == key:
            return h, True
    if len(existing_rows) >= HYPOTHESIS_MAX_TOTAL:
        raise ValueError(f"假设数量已达上限（每目标最多 {HYPOTHESIS_MAX_TOTAL} 条）")
    active_count = sum(1 for h in existing_rows if h.status in ("open", "testing"))
    if check_active and active_count >= HYPOTHESIS_MAX_ACTIVE:
        raise ValueError(
            f"未结论假设数量已达上限（每目标最多 {HYPOTHESIS_MAX_ACTIVE} 条 open/testing，"
            "请先给已有假设下结论）"
        )
    if code:
        hyp_code = _normalize_hypothesis_code(code, goal.id, db)
    else:
        hyp_code = _next_hypothesis_code(db, goal.id)
    hyp = Hypothesis(
        firm_id=goal.firm_id,
        goal_id=goal.id,
        code=hyp_code,
        statement=statement,
        rationale=rationale,
        predicted=predicted,
        status="open",
        conclusion="",
        concluded_by="",
        concluded_at=None,
        created_by=created_by,
    )
    db.add(hyp)
    db.flush()
    return hyp, False


def _hypothesis_rows(db, goal) -> list[Hypothesis]:
    return db.scalars(
        select(Hypothesis).where(Hypothesis.goal_id == goal.id).order_by(Hypothesis.id)
    ).all()


def _get_hypothesis(db, goal, raw_id) -> Hypothesis:
    if type(raw_id) is not int or raw_id < 1:
        raise ValueError("hypothesis_id 必须为正整数")
    hyp = db.scalar(
        select(Hypothesis).where(Hypothesis.id == raw_id, Hypothesis.goal_id == goal.id)
    )
    if hyp is None:
        raise ValueError(f"假设不存在：本目标账本中没有 #{raw_id}")
    return hyp
