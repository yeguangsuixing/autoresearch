"""假设账本二期：预测快照 + 自动判定 + 证据闭环。

实验完成（模拟 / 真实 / 重复组结算）后，平台按假设登记的 ``predicted``（metric / op / target /
test_set）与实验自身指标自动判定：

- 单条关联实验（relation 为 tests / ablation）的 ``HypothesisExperiment.verdict``：
  ``predicted_met``（满足预测）/ ``predicted_not_met``（不满足）/ ``inconclusive``（无法判定：
  无 predicted、实验失败或缺少指标数据）。control 对照实验不判本身（verdict 保持 NULL，note 记录
  对照实测值供展示）。
- 假设级证据（``hypothesis_evidence_summary`` / ``evidence_from_rows``）：
  ``{repeats, has_control, met_count, not_met_count, recommended}``。
  ``repeats`` 为已完成（state=completed）的 tests/ablation 实验数；``has_control`` 为是否存在已完成
  的 relation=control 实验；``recommended`` 取值：
  - ``needs_more_data``：repeats < 2 或缺少对照（证据不足，不自动建议 supported/refuted）；
  - ``supported``：证据充分且全部有效判定都为 predicted_met；
  - ``refuted``：证据充分且全部有效判定都为 predicted_not_met；
  - ``inconclusive``：证据充分但判定混合 / 含 inconclusive。

本模块的所有入口都不抛异常影响实验收尾：异常只记录日志。
"""

from __future__ import annotations

import logging
import math
import re

from sqlalchemy import select

from app.db.base import utcnow
from app.models import CoordinatorNotice, Experiment, Hypothesis, HypothesisExperiment

log = logging.getLogger("orbit")

VERDICT_MET = "predicted_met"
VERDICT_NOT_MET = "predicted_not_met"
VERDICT_INCONCLUSIVE = "inconclusive"
VERDICT_NEEDS_MORE_DATA = "needs_more_data"
VERDICTS = (VERDICT_MET, VERDICT_NOT_MET, VERDICT_INCONCLUSIVE, VERDICT_NEEDS_MORE_DATA)

RECOMMENDED_SUPPORTED = "supported"
RECOMMENDED_REFUTED = "refuted"
RECOMMENDED_INCONCLUSIVE = "inconclusive"
RECOMMENDED_NEEDS_MORE_DATA = VERDICT_NEEDS_MORE_DATA

OPS = (">=", "<=", ">", "<")
OP_SYMBOLS = {">=": "≥", "<=": "≤", ">": ">", "<": "<"}
TEST_RELATIONS = ("tests", "ablation")
# 至少需要的验证实验数（不含 control）
MIN_REPEATS = 2
# 浮点比较容差
FLOAT_TOL = 1e-9

# history_summary / 计划去重最多纳入的已证伪假设条数
REFUTED_LIMIT = 10
# 计划 idea 与已证伪 statement 相似度阈值
SIMILAR_MIN_SCORE = 0.5
SIMILAR_MIN_OVERLAP = 4
SIMILAR_MIN_OVERLAP_SHORT = 2


def _fmt_num(value) -> str:
    if value is None:
        return "—"
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(v):
        return str(value)
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return f"{v:.6f}".rstrip("0").rstrip(".")


def _num(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    return v if math.isfinite(v) else None


def _predicted_text(predicted: dict) -> str:
    metric = str(predicted.get("metric") or "")
    op = OP_SYMBOLS.get(predicted.get("op"), str(predicted.get("op") or ""))
    target = _fmt_num(predicted.get("target"))
    text = f"{metric} {op} {target}"
    if predicted.get("test_set"):
        text += f" @ {predicted['test_set']}"
    return text


def _normalized_predicted(hyp) -> dict | None:
    """从假设读取可判定的 predicted；缺失或不完整返回 None。"""
    raw = getattr(hyp, "predicted", None)
    if not isinstance(raw, dict):
        return None
    metric = str(raw.get("metric") or "").strip()
    op = raw.get("op")
    target = raw.get("target")
    if not metric or op not in OPS:
        return None
    if isinstance(target, bool) or not isinstance(target, (int, float)) or not math.isfinite(float(target)):
        return None
    test_set = raw.get("test_set")
    test_set = str(test_set).strip() if isinstance(test_set, str) else ""
    return {"metric": metric, "op": op, "target": float(target), "test_set": test_set}


def snapshot_for_hypothesis(hyp) -> dict:
    """派发 / 关联实验时写入 Experiment.hypothesis_snapshot 的假设快照。"""
    predicted = getattr(hyp, "predicted", None)
    return {
        "hypothesis_id": getattr(hyp, "id", None),
        "code": str(getattr(hyp, "code", "") or ""),
        "statement": str(getattr(hyp, "statement", "") or ""),
        "predicted": predicted if isinstance(predicted, dict) else None,
    }


def compare_value(op: str, target: float, actual: float) -> bool | None:
    """按 op 比较实测值与预测阈值；浮点用 FLOAT_TOL 容差。非法输入返回 None。

    ``>=`` / ``<=`` 边界相等算满足；``>`` / ``<`` 需要差超过 1e-9 才算严格满足。
    """
    t = _num(target)
    a = _num(actual)
    if t is None or a is None or op not in OPS:
        return None
    diff = a - t
    if op == ">=":
        return diff >= -FLOAT_TOL
    if op == "<=":
        return diff <= FLOAT_TOL
    if op == ">":
        return diff > FLOAT_TOL
    return diff < -FLOAT_TOL


def _lookup_metric(block, metric: str) -> float | None:
    if not isinstance(block, dict):
        return None
    val = _num(block.get(metric))
    if val is not None:
        return val
    lower = metric.lower()
    for key, raw in block.items():
        if str(key).strip().lower() == lower:
            val = _num(raw)
            if val is not None:
                return val
    return None


def resolve_metric(goal, exp: Experiment, predicted: dict) -> tuple[float | None, str]:
    """取实验在预测指标上的实测值；返回 (value, 实际取值来源的测试集名，整体指标为空串)。

    - predicted.test_set 非空：只从 exp.test_metrics[test_set][metric] 取；
    - 为空：先按 goal 指标名在 exp.metrics 中按下标取，再在各测试集的 test_metrics 里找同名键。
    """
    metric = predicted["metric"]
    test_set = predicted.get("test_set") or ""
    tm = exp.test_metrics if isinstance(exp.test_metrics, dict) else {}
    if test_set:
        return _lookup_metric(tm.get(test_set), metric), test_set
    try:
        from app.services.sim import metric_names

        names = list(metric_names(goal) or [])
    except Exception:  # noqa: BLE001 指标名解析失败按无整体指标处理
        names = []
    if metric in names and exp.metrics:
        idx = names.index(metric)
        if idx < len(exp.metrics):
            val = _num(exp.metrics[idx])
            if val is not None:
                return val, ""
    for name, block in tm.items():
        val = _lookup_metric(block, metric)
        if val is not None:
            return val, str(name)
    return None, ""


def recommended_from_counts(repeats: int, has_control: bool, met_count: int, not_met_count: int) -> str:
    """由证据计数推导假设级建议结论。"""
    if repeats < MIN_REPEATS or not has_control:
        return RECOMMENDED_NEEDS_MORE_DATA
    inconclusive_count = max(0, repeats - met_count - not_met_count)
    if met_count > 0 and not_met_count == 0 and inconclusive_count == 0:
        return RECOMMENDED_SUPPORTED
    if not_met_count > 0 and met_count == 0 and inconclusive_count == 0:
        return RECOMMENDED_REFUTED
    return RECOMMENDED_INCONCLUSIVE


def evidence_from_rows(rows) -> dict:
    """由关联实验行（含 relation / state / verdict）汇总假设级证据。"""
    repeats = 0
    has_control = False
    met = 0
    not_met = 0
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        state = row.get("state")
        if state and state != "completed":
            continue
        relation = row.get("relation")
        if relation == "control":
            has_control = True
        elif relation in TEST_RELATIONS:
            repeats += 1
            verdict = row.get("verdict")
            if verdict == VERDICT_MET:
                met += 1
            elif verdict == VERDICT_NOT_MET:
                not_met += 1
    return {
        "repeats": repeats,
        "has_control": has_control,
        "met_count": met,
        "not_met_count": not_met,
        "recommended": recommended_from_counts(repeats, has_control, met, not_met),
    }


def _completed_links(db, goal_id: int, hypothesis_id: int):
    return db.execute(
        select(HypothesisExperiment, Experiment)
        .join(Experiment, Experiment.id == HypothesisExperiment.experiment_id)
        .where(
            HypothesisExperiment.hypothesis_id == hypothesis_id,
            Experiment.goal_id == goal_id,
            Experiment.state == "completed",
        )
        .order_by(Experiment.serial, HypothesisExperiment.id)
    ).all()


def hypothesis_evidence_summary(db, hyp) -> dict:
    """假设级证据汇总：{repeats, has_control, met_count, not_met_count, recommended}。"""
    rows: list[dict] = []
    try:
        for link, exp in _completed_links(db, hyp.goal_id, hyp.id):
            rows.append({"relation": link.relation, "state": exp.state, "verdict": link.verdict})
    except Exception:  # noqa: BLE001 汇总失败按无证据处理
        log.warning("假设证据汇总失败 hypothesis=%s", getattr(hyp, "id", None), exc_info=True)
    return evidence_from_rows(rows)


def _control_reference(db, goal, hyp, predicted: dict, *, exclude_exp_id: int | None = None):
    """假设下已完成 control 实验的实测值均值（用于展示 delta / 对照）；返回 (均值|None, serials)。"""
    values: list[float] = []
    serials: list[int] = []
    try:
        rows = _completed_links(db, hyp.goal_id, hyp.id)
    except Exception:  # noqa: BLE001
        return None, []
    for link, exp in rows:
        if link.relation != "control":
            continue
        if exclude_exp_id is not None and exp.id == exclude_exp_id:
            continue
        val, _ts = resolve_metric(goal, exp, predicted)
        if val is None:
            continue
        values.append(val)
        serials.append(int(exp.serial))
    if not values:
        return None, []
    return sum(values) / len(values), serials


def _baseline_reference(db, goal, hyp, predicted: dict, *, exclude_exp_id: int | None = None):
    """无对照时的参照：假设下最早完成的其它 tests/ablation 实验，其次目标当前最佳（goal.top）。"""
    try:
        rows = _completed_links(db, hyp.goal_id, hyp.id)
    except Exception:  # noqa: BLE001
        rows = []
    for link, exp in rows:
        if link.relation not in TEST_RELATIONS:
            continue
        if exclude_exp_id is not None and exp.id == exclude_exp_id:
            continue
        val, _ts = resolve_metric(goal, exp, predicted)
        if val is not None:
            return val, int(exp.serial)
    if goal is not None and getattr(goal, "top", None):
        best = db.scalar(
            select(Experiment).where(Experiment.goal_id == goal.id, Experiment.serial == goal.top)
        )
        if best is not None and best.id != exclude_exp_id:
            val, _ts = resolve_metric(goal, best, predicted)
            if val is not None:
                return val, int(best.serial)
    return None, None


def _evidence_suffix(evidence: dict) -> str:
    text = f"证据：{evidence['repeats']} 个验证实验，{'有' if evidence['has_control'] else '无'}对照"
    recommended = evidence.get("recommended")
    if recommended == RECOMMENDED_NEEDS_MORE_DATA:
        text += "（需补证据）"
    else:
        text += f"（自动推荐：{recommended}）"
    return text


def _control_text(control_actual, control_serials) -> str:
    if control_actual is None:
        return "无对照"
    serials = "、".join(f"EXP-{s}" for s in (control_serials or []))
    return f"对照 {serials} {_fmt_num(control_actual)}" if serials else f"对照 {_fmt_num(control_actual)}"


def _verdict_word(verdict: str) -> str:
    return {
        VERDICT_MET: "满足",
        VERDICT_NOT_MET: "不满足",
        VERDICT_INCONCLUSIVE: "无法判定",
    }.get(verdict, str(verdict or ""))


def _build_link_note(
    *, verdict: str, predicted: dict | None, actual, exp: Experiment, reason: str,
    control_actual, control_serials, baseline_actual, ref_serial, evidence: dict,
) -> str:
    if verdict == VERDICT_INCONCLUSIVE:
        head = reason or "无法自动判定"
    else:
        parts = [
            f"预测 {_predicted_text(predicted)}",
            f"实测 {_fmt_num(actual)} (EXP-{exp.serial})（{_verdict_word(verdict)}）",
            _control_text(control_actual, control_serials),
        ]
        if control_actual is None and baseline_actual is not None and ref_serial is not None:
            parts.append(f"参照 EXP-{ref_serial} {_fmt_num(baseline_actual)}")
        head = " · ".join(parts)
    return f"{head} · {_evidence_suffix(evidence)}"


def _notice_state(goal) -> str:
    return "排队中" if getattr(goal, "state", "") == "研究中" else "仅记录"


def _add_notice(session, goal, text: str) -> None:
    try:
        session.add(CoordinatorNotice(
            goal_id=goal.id, firm_id=goal.firm_id, text=text, state=_notice_state(goal),
        ))
    except Exception:  # noqa: BLE001 通知失败不影响判定
        log.warning("假设判定通知写入失败 goal=%s", getattr(goal, "id", None), exc_info=True)


def _goal_log(goal, line: str) -> None:
    try:
        from app.services import sim

        sim._goal_log_insert(goal, line, dedupe=True)
    except Exception:  # noqa: BLE001 日志失败不影响判定
        log.warning("假设判定日志写入失败 goal=%s", getattr(goal, "id", None), exc_info=True)


def _missing_reason(evidence: dict) -> str:
    reasons = []
    if evidence["repeats"] < MIN_REPEATS:
        reasons.append(f"验证实验不足 {MIN_REPEATS} 个（当前 {evidence['repeats']} 个）")
    if not evidence["has_control"]:
        reasons.append("缺少 relation=control 对照")
    return "；".join(reasons) or "证据不足"


def _link_notice_text(hyp, exp: Experiment, verdict: str, predicted: dict | None, actual,
                      reason: str, evidence: dict) -> str:
    code = hyp.code
    if verdict == VERDICT_INCONCLUSIVE:
        outcome = reason or "无法自动判定"
    else:
        outcome = (
            f"EXP-{exp.serial} 实测 {_fmt_num(actual)}"
            + (f"（预测 {_predicted_text(predicted)}，{_verdict_word(verdict)}）" if predicted else "")
        )
    if evidence["recommended"] == RECOMMENDED_NEEDS_MORE_DATA:
        return (
            f"【假设证据】假设 {code} 证据更新：{outcome}；当前 {evidence['repeats']} 个验证实验/"
            f"{'有' if evidence['has_control'] else '无'}对照，{_missing_reason(evidence)}，需补证据——"
            f"请用 start_experiment(hypothesis_code=\"{code}\") 补同方向重复验证实验，"
            "或用 link_experiment 挂 relation=control 对照；证据充分后再 conclude_hypothesis。"
        )
    return (
        f"【假设证据】假设 {code} 证据充分：{outcome}；当前 {evidence['repeats']} 个验证实验/"
        f"有对照，自动推荐 {evidence['recommended']}（满足 {evidence['met_count']} / "
        f"不满足 {evidence['not_met_count']}），可用 conclude_hypothesis 下结论。"
    )


def evaluate_link(session, goal, hyp, link: HypothesisExperiment, exp: Experiment, *,
                  notify: bool = True, write_log: bool = True) -> dict:
    """对一条 tests/ablation 关联：按该实验自身指标对 predicted 自动判定并落库。"""
    predicted = _normalized_predicted(hyp)
    failed = exp.metrics is None or exp.result == "失败"
    actual = None
    test_set_used = ""
    verdict = VERDICT_INCONCLUSIVE
    reason = ""
    if failed:
        reason = "实验失败，无有效指标"
    elif predicted is None:
        reason = "假设未给出可判定预测（predicted），无法自动判定"
    else:
        actual, test_set_used = resolve_metric(goal, exp, predicted)
        if actual is None:
            reason = (
                f"预测 {_predicted_text(predicted)} · "
                f"实验未提供指标「{predicted['metric']}」的实测值，无法自动判定"
            )
        else:
            met = compare_value(predicted["op"], predicted["target"], actual)
            if met is None:
                reason = f"预测 {_predicted_text(predicted)} · 指标值无效，无法自动判定"
            else:
                verdict = VERDICT_MET if met else VERDICT_NOT_MET

    control_actual = None
    control_serials: list[int] = []
    baseline_actual = None
    ref_serial = None
    if predicted is not None and not failed:
        control_actual, control_serials = _control_reference(session, goal, hyp, predicted)
        if control_actual is None:
            baseline_actual, ref_serial = _baseline_reference(
                session, goal, hyp, predicted, exclude_exp_id=exp.id
            )
    reference = control_actual if control_actual is not None else baseline_actual
    delta = round(actual - reference, 6) if (actual is not None and reference is not None) else None

    prev_verdict = link.verdict
    prev_note = link.verdict_note or ""
    prev_at = link.verdict_at
    # 先写入 verdict 并 flush，使证据汇总（查询关联行）包含本条判定
    link.verdict = verdict
    session.flush()
    evidence = hypothesis_evidence_summary(session, hyp)
    note = _build_link_note(
        verdict=verdict, predicted=predicted, actual=actual, exp=exp, reason=reason,
        control_actual=control_actual, control_serials=control_serials,
        baseline_actual=baseline_actual, ref_serial=ref_serial, evidence=evidence,
    )
    metrics_payload = {
        "predicted_metric": predicted["metric"] if predicted else "",
        "predicted_op": predicted["op"] if predicted else "",
        "predicted_target": predicted["target"] if predicted else None,
        "test_set": predicted["test_set"] if (predicted and predicted["test_set"]) else test_set_used,
        "actual": actual,
        "control_actual": control_actual,
        "control_serials": control_serials,
        "delta": delta,
        "repeats": evidence["repeats"],
        "has_control": evidence["has_control"],
        "verdict": verdict,
    }
    link.verdict_note = note
    link.verdict_metrics = metrics_payload
    new_judgement = prev_verdict != verdict
    changed = new_judgement or prev_note != note or prev_at is None
    if changed:
        link.verdict_at = utcnow()
    # 每条关联实验在同一次判定变化时只通知一次：verdict 变了才通知（防重复通知）
    if new_judgement:
        if write_log:
            if verdict == VERDICT_INCONCLUSIVE:
                _goal_log(
                    goal,
                    f"假设 {hyp.code} 判定 · EXP-{exp.serial} {reason or '无法自动判定'}"
                    f" · {_evidence_suffix(evidence)}",
                )
            else:
                _goal_log(
                    goal,
                    f"假设 {hyp.code} 判定 · EXP-{exp.serial} 预测 {_predicted_text(predicted)} → "
                    f"实测 {_fmt_num(actual)}（{_verdict_word(verdict)}）· {_evidence_suffix(evidence)}",
                )
        if notify:
            _add_notice(session, goal, _link_notice_text(hyp, exp, verdict, predicted, actual, reason, evidence))
    return {
        "hypothesis_id": hyp.id,
        "code": hyp.code,
        "serial": exp.serial,
        "relation": link.relation,
        "verdict": verdict,
        "note": note,
        "evidence": evidence,
        "changed": changed,
    }


def evaluate_control_link(session, goal, hyp, link: HypothesisExperiment, exp: Experiment, *,
                          notify: bool = True) -> dict | None:
    """control 对照实验完成：不判它自己，记录对照实测值并刷新该假设下 tests 关联的证据说明。"""
    predicted = _normalized_predicted(hyp)
    failed = exp.metrics is None or exp.result == "失败"
    actual, test_set_used = (None, "")
    if predicted is not None and not failed:
        actual, test_set_used = resolve_metric(goal, exp, predicted)
    prev_note = link.verdict_note or ""
    prev_at = link.verdict_at
    session.flush()
    evidence = hypothesis_evidence_summary(session, hyp)
    if failed:
        head = f"对照实验失败，无有效指标 · EXP-{exp.serial}"
    elif predicted is None:
        head = f"对照实验（不参与自动判定）· EXP-{exp.serial}"
    elif actual is None:
        head = (
            f"对照实验（不参与自动判定）· 预测 {_predicted_text(predicted)} · "
            f"未提供指标「{predicted['metric']}」的实测值 · EXP-{exp.serial}"
        )
    else:
        head = (
            f"对照实验（不参与自动判定）· 预测 {_predicted_text(predicted)} · "
            f"实测 {_fmt_num(actual)} (EXP-{exp.serial})"
        )
    note = f"{head} · {_evidence_suffix(evidence)}"
    metrics_payload = {
        "predicted_metric": predicted["metric"] if predicted else "",
        "predicted_op": predicted["op"] if predicted else "",
        "predicted_target": predicted["target"] if predicted else None,
        "test_set": predicted["test_set"] if (predicted and predicted["test_set"]) else test_set_used,
        "actual": actual,
        "control_actual": None,
        "delta": None,
        "repeats": evidence["repeats"],
        "has_control": evidence["has_control"],
        "verdict": None,
        "role": "control",
    }
    link.verdict = None
    link.verdict_note = note
    link.verdict_metrics = metrics_payload
    first = prev_at is None
    changed = first or prev_note != note
    if not changed:  # 同一实验的对照记录未变化：不重复写日志 / 通知
        return {
            "hypothesis_id": hyp.id, "code": hyp.code, "serial": exp.serial,
            "relation": "control", "verdict": None, "note": note, "evidence": evidence, "changed": False,
        }
    link.verdict_at = utcnow()
    # 对照补齐后刷新该假设下 tests 关联的证据说明（不逐条发通知，避免刷屏）
    try:
        for other_link, other_exp in _completed_links(session, hyp.goal_id, hyp.id):
            if other_link.id == link.id or other_link.relation not in TEST_RELATIONS:
                continue
            evaluate_link(session, goal, hyp, other_link, other_exp, notify=False, write_log=False)
    except Exception:  # noqa: BLE001 刷新失败不影响对照记录与通知
        log.warning("刷新假设 %s 关联实验证据失败", getattr(hyp, "id", None), exc_info=True)
    _goal_log(
        goal,
        f"假设 {hyp.code} 对照完成 · EXP-{exp.serial} 实测 {_fmt_num(actual)}"
        f" · {_evidence_suffix(evidence)}",
    )
    if notify:
        if evidence["recommended"] == RECOMMENDED_NEEDS_MORE_DATA:
            _add_notice(
                session, goal,
                f"【假设证据】假设 {hyp.code} 对照实验 EXP-{exp.serial} 完成（实测 {_fmt_num(actual)}）；"
                f"当前 {evidence['repeats']} 个验证实验/{'有' if evidence['has_control'] else '无'}对照，"
                f"{_missing_reason(evidence)}，需补证据——请用 start_experiment(hypothesis_code=\"{hyp.code}\") "
                "补同方向重复验证实验；证据充分后再 conclude_hypothesis。",
            )
        else:
            _add_notice(
                session, goal,
                f"【假设证据】假设 {hyp.code} 证据充分：对照实验 EXP-{exp.serial} 完成；"
                f"当前 {evidence['repeats']} 个验证实验/有对照，自动推荐 {evidence['recommended']}"
                f"（满足 {evidence['met_count']} / 不满足 {evidence['not_met_count']}），"
                "可用 conclude_hypothesis 下结论。",
            )
    return {
        "hypothesis_id": hyp.id, "code": hyp.code, "serial": exp.serial,
        "relation": "control", "verdict": None, "note": note, "evidence": evidence, "changed": True,
    }


def evaluate_for_experiment(session, goal, experiment, *, notify: bool = True) -> dict | None:
    """实验完成后的自动判定入口：评估与该实验关联的全部假设行。

    测试关系（tests/ablation）的实验按自身指标判定 predicted 是否满足；control 实验不判本身，
    只记录对照实测值并刷新该假设的证据说明并通知协调者。永不抛出异常。
    """
    try:
        if session is None or goal is None or experiment is None:
            return None
        if getattr(experiment, "id", None) is None:
            return None
        session.flush()  # 让收尾写入的 metrics / state / result 对后续查询可见
        links = session.scalars(
            select(HypothesisExperiment)
            .where(HypothesisExperiment.experiment_id == experiment.id)
            .order_by(HypothesisExperiment.id)
        ).all()
        if not links:
            return None
        results: list[dict] = []
        for link in links:
            if link.relation not in TEST_RELATIONS:
                continue
            hyp = session.get(Hypothesis, link.hypothesis_id)
            if hyp is None or int(hyp.goal_id or 0) != int(goal.id):
                continue
            results.append(evaluate_link(session, goal, hyp, link, experiment, notify=notify))
        for link in links:
            if link.relation != "control":
                continue
            hyp = session.get(Hypothesis, link.hypothesis_id)
            if hyp is None or int(hyp.goal_id or 0) != int(goal.id):
                continue
            res = evaluate_control_link(session, goal, hyp, link, experiment, notify=notify)
            if res is not None:
                results.append(res)
        return {"experiment_id": experiment.id, "serial": experiment.serial, "links": results}
    except Exception:  # noqa: BLE001 判定失败不得影响实验收尾
        log.exception(
            "假设自动判定失败 goal=%s experiment=%s",
            getattr(goal, "id", None), getattr(experiment, "id", None),
        )
        return None


# ---------- 负结果闭环：已证伪假设清单 + 计划去重提示 ----------
def refuted_hypotheses(db, goal, limit: int = REFUTED_LIMIT) -> list[dict]:
    """目标下已证伪假设（按结论时间倒序，最多 limit 条）：[{code, statement, conclusion}]。"""
    try:
        rows = db.scalars(
            select(Hypothesis)
            .where(Hypothesis.goal_id == goal.id, Hypothesis.status == "refuted")
            .order_by(Hypothesis.concluded_at.desc(), Hypothesis.id.desc())
        ).all()
    except Exception:  # noqa: BLE001
        log.warning("读取已证伪假设失败 goal=%s", getattr(goal, "id", None), exc_info=True)
        return []
    return [
        {
            "code": str(h.code or ""),
            "statement": str(h.statement or ""),
            "conclusion": str(h.conclusion or ""),
        }
        for h in rows[: max(0, int(limit))]
    ]


def _norm_text(text) -> str:
    return re.sub(r"[\s\u3000]+", "", str(text or "")).lower()


def _tokens(text) -> set[str]:
    norm = _norm_text(text)
    grams = {norm[i:i + 2] for i in range(len(norm) - 1)} if len(norm) >= 2 else ({norm} if norm else set())
    words = set(re.findall(r"[a-z0-9_.+-]{2,}", str(text or "").lower()))
    return grams | words


def similar_text(a_text, b_text) -> bool:
    """简单相似判定：规范化后子串包含，或双字组/词重叠达到阈值（避免过度复杂）。"""
    a, b = _norm_text(a_text), _norm_text(b_text)
    if not a or not b:
        return False
    if len(b) >= 4 and (b in a or a in b):
        return True
    ta, tb = _tokens(a_text), _tokens(b_text)
    if not ta or not tb:
        return False
    overlap = len(ta & tb)
    min_len = min(len(ta), len(tb))
    need = SIMILAR_MIN_OVERLAP if min_len >= 6 else SIMILAR_MIN_OVERLAP_SHORT
    return overlap >= need and (overlap / min_len) >= SIMILAR_MIN_SCORE


def find_refuted_similarity_warnings(db, goal, ideas, *, limit: int = REFUTED_LIMIT) -> list[str]:
    """检查计划候选方向是否与已证伪假设相似；返回提示列表（不改写计划本身）。"""
    refuted = refuted_hypotheses(db, goal, limit=limit)
    if not refuted:
        return []
    warnings: list[str] = []
    for idea in ideas or []:
        if not isinstance(idea, dict):
            continue
        text = " ".join(str(idea.get(k) or "") for k in ("title", "change", "hypothesis", "rationale"))
        title = str(idea.get("title") or idea.get("change") or "").strip()[:40]
        for hyp in refuted:
            if not similar_text(text, hyp["statement"]):
                continue
            conclusion = hyp["conclusion"]
            tail = f"（结论：{conclusion[:40]}）" if conclusion else ""
            warnings.append(f"idea「{title}」与已证伪假设 {hyp['code']} 相似：{hyp['statement'][:60]}{tail}")
            break
    return warnings
