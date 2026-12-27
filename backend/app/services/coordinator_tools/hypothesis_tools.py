"""假设账本写操作工具：登记、修订、关联实验、结论与人工裁断。"""
import json

from sqlalchemy import func, select

from app.db.base import utcnow
from app.models import AuditLog, Experiment, Hypothesis, HypothesisExperiment
from app.services import goals, hypothesis_eval

from .common import _clip_chars
from .hypotheses import (
    HYPOTHESIS_CONCLUDE_STATUSES,
    HYPOTHESIS_CONCLUSION_MAX,
    HYPOTHESIS_RATIONALE_MAX,
    HYPOTHESIS_RELATIONS,
    HYPOTHESIS_STATEMENT_MAX,
    _create_hypothesis,
    _get_hypothesis,
    _hypothesis_dto,
    _hypothesis_evidence,
    _hypothesis_experiment_rows,
    _hypothesis_rows,
    _normalize_predicted,
    _record_hypothesis_event,
    _statement_key,
)


def _add_hypothesis(db, user, goal_id, args):
    """向目标假设账本登记一条假设；规范化后 statement 重复时返回已有 id。"""
    db.expire_all()
    goal = goals.get_owned_goal(db, user, goal_id)
    statement = args.get("statement")
    if not isinstance(statement, str) or not statement.strip():
        raise ValueError("statement 不能为空：请用一句话写清可检验假设")
    statement = statement.strip()
    if len(statement) > HYPOTHESIS_STATEMENT_MAX:
        raise ValueError(f"statement 不能超过 {HYPOTHESIS_STATEMENT_MAX} 字")
    rationale = args.get("rationale")
    if not isinstance(rationale, str) or not rationale.strip():
        raise ValueError("rationale 不能为空：请写明依据（已有实验号/观察/文献）")
    rationale = rationale.strip()
    if len(rationale) > HYPOTHESIS_RATIONALE_MAX:
        raise ValueError(f"rationale 不能超过 {HYPOTHESIS_RATIONALE_MAX} 字")
    predicted = _normalize_predicted(args.get("predicted"))
    raw_code = args.get("code")
    if raw_code is not None and not isinstance(raw_code, str):
        raise ValueError("code 必须是字符串")
    hyp, duplicate = _create_hypothesis(
        db, goal, statement=statement, rationale=rationale, predicted=predicted,
        code=raw_code, created_by="coordinator",
    )
    if not duplicate:
        goals._log(goal, f"协调者登记假设 {hyp.code}：{_clip_chars(hyp.statement, 80)}")
        _record_hypothesis_event(
            db, goal, "coordinator.hypothesis.add",
            f"协调者登记假设 {hyp.code}：{_clip_chars(hyp.statement, 120)}",
            {"goal_id": goal.id, "hypothesis_id": hyp.id, "code": hyp.code},
        )
        db.commit()
        goals._publish(goal.firm_id, "goal.updated", goal.id)
        dto = _hypothesis_dto(hyp, [])
        return (
            True,
            f"已登记假设 {hyp.code}（当前共 {len(_hypothesis_rows(db, goal))} 条）",
            json.dumps(
                {"ok": True, "id": dto["id"], "code": dto["code"], "hypothesis": dto, "duplicate": False},
                ensure_ascii=False,
            ),
        )
    dto = _hypothesis_dto(hyp, _hypothesis_experiment_rows(db, goal, [hyp.id]).get(hyp.id, []))
    db.commit()
    return (
        True,
        f"假设已存在（{hyp.code}），未重复登记；如需调整请用 update_hypothesis",
        json.dumps(
            {"ok": True, "id": dto["id"], "code": dto["code"], "hypothesis": dto, "duplicate": True},
            ensure_ascii=False,
        ),
    )


def _update_hypothesis(db, user, goal_id, args):
    """修订假设内容：仅 status∈{open, testing} 且尚未关联任何实验时允许。"""
    db.expire_all()
    goal = goals.get_owned_goal(db, user, goal_id)
    hyp = _get_hypothesis(db, goal, args.get("hypothesis_id"))
    if hyp.status not in ("open", "testing"):
        raise ValueError(f"假设 {hyp.code} 已结论（status={hyp.status}），不可修改；如需新方向请用 add_hypothesis")
    link_count = db.scalar(
        select(func.count()).select_from(HypothesisExperiment).where(
            HypothesisExperiment.hypothesis_id == hyp.id
        )
    ) or 0
    if link_count:
        raise ValueError(f"假设 {hyp.code} 已关联 {int(link_count)} 个实验，不可修改；如需调整请另建新假设")
    has_statement = "statement" in args
    has_rationale = "rationale" in args
    has_predicted = "predicted" in args
    if not (has_statement or has_rationale or has_predicted):
        raise ValueError("至少提供 statement、rationale、predicted 之一")
    updates: list[str] = []
    if has_statement:
        statement = args.get("statement")
        if not isinstance(statement, str) or not statement.strip():
            raise ValueError("statement 不能为空")
        statement = statement.strip()
        if len(statement) > HYPOTHESIS_STATEMENT_MAX:
            raise ValueError(f"statement 不能超过 {HYPOTHESIS_STATEMENT_MAX} 字")
        key = _statement_key(statement)
        others = db.scalars(
            select(Hypothesis).where(Hypothesis.goal_id == goal.id, Hypothesis.id != hyp.id)
        ).all()
        for other in others:
            if _statement_key(other.statement) == key:
                raise ValueError(f"与已有假设 {other.code} 重复，未修改 statement")
        hyp.statement = statement
        updates.append("statement")
    if has_rationale:
        rationale = args.get("rationale")
        if not isinstance(rationale, str) or not rationale.strip():
            raise ValueError("rationale 不能为空")
        rationale = rationale.strip()
        if len(rationale) > HYPOTHESIS_RATIONALE_MAX:
            raise ValueError(f"rationale 不能超过 {HYPOTHESIS_RATIONALE_MAX} 字")
        hyp.rationale = rationale
        updates.append("rationale")
    if has_predicted:
        hyp.predicted = _normalize_predicted(args.get("predicted"))
        updates.append("predicted")
    hyp.updated_at = utcnow()
    goals._log(goal, f"协调者修订假设 {hyp.code}：{'、'.join(updates)}")
    _record_hypothesis_event(
        db, goal, "coordinator.hypothesis.update",
        f"协调者修订假设 {hyp.code}：{'、'.join(updates)}",
        {"goal_id": goal.id, "hypothesis_id": hyp.id, "code": hyp.code, "fields": updates},
    )
    db.commit()
    goals._publish(goal.firm_id, "goal.updated", goal.id)
    dto = _hypothesis_dto(hyp, _hypothesis_experiment_rows(db, goal, [hyp.id]).get(hyp.id, []))
    return (
        True,
        f"已修订假设 {hyp.code}：{'、'.join(updates)}",
        json.dumps({"ok": True, "hypothesis": dto}, ensure_ascii=False),
    )


def _link_experiment(db, user, goal_id, args):
    """把本目标的一条实验挂到假设下；假设 open → testing。"""
    db.expire_all()
    goal = goals.get_owned_goal(db, user, goal_id)
    hyp = _get_hypothesis(db, goal, args.get("hypothesis_id"))
    if hyp.status not in ("open", "testing"):
        raise ValueError(f"假设 {hyp.code} 已结论（status={hyp.status}），不能再关联新实验；请改用 add_hypothesis 派生的新假设")
    serial = args.get("serial")
    if type(serial) is not int or serial < 1:
        raise ValueError("serial 必须为正整数")
    relation = args.get("relation")
    if relation is None:
        relation = "tests"
    if relation not in HYPOTHESIS_RELATIONS:
        raise ValueError("relation 只能是 tests、control 或 ablation")
    exp = db.scalar(select(Experiment).where(Experiment.goal_id == goal.id, Experiment.serial == serial))
    if exp is None:
        raise ValueError(f"当前目标中未找到实验 #{serial}")
    link = db.scalar(
        select(HypothesisExperiment).where(
            HypothesisExperiment.hypothesis_id == hyp.id,
            HypothesisExperiment.experiment_id == exp.id,
        )
    )
    created = False
    relation_changed = False
    if link is None:
        link = HypothesisExperiment(
            hypothesis_id=hyp.id, experiment_id=exp.id, relation=relation, created_at=utcnow(),
        )
        db.add(link)
        db.flush()
        created = True
    elif link.relation != relation:
        link.relation = relation
        link.verdict = None
        link.verdict_note = ""
        link.verdict_metrics = None
        link.verdict_at = None
        relation_changed = True
    # 同期写入实验列与假设快照（首次关联或尚无快照时），旧数据补 snapshot
    if exp.hypothesis_id is None or exp.hypothesis_snapshot is None:
        exp.hypothesis_id = hyp.id
        exp.hypothesis_snapshot = hypothesis_eval.snapshot_for_hypothesis(hyp)
    previous_status = hyp.status
    if hyp.status == "open":
        hyp.status = "testing"
    if created or relation_changed or previous_status != hyp.status:
        hyp.updated_at = utcnow()
        goals._log(
            goal,
            f"假设 {hyp.code} 关联实验 #{serial}（{relation}）"
            + ("，状态 open→testing" if previous_status != hyp.status else ""),
        )
        _record_hypothesis_event(
            db, goal, "coordinator.hypothesis.link",
            f"假设 {hyp.code} 关联实验 #{serial}（{relation}）",
            {"goal_id": goal.id, "hypothesis_id": hyp.id, "serial": serial, "relation": relation,
             "created": created},
        )
    # 关联的是已完成实验（或关系变化 / 尚未判定过）：立即补算一次自动判定（不抛异常、不重复通知）
    verdict_info = None
    if exp.state == "completed" and (
        created or relation_changed or (link.verdict is None and link.verdict_at is None)
    ):
        evaluated = hypothesis_eval.evaluate_for_experiment(db, goal, exp) or {}
        for item in evaluated.get("links") or []:
            if item.get("hypothesis_id") == hyp.id:
                verdict_info = item
                break
    db.commit()
    goals._publish(goal.firm_id, "goal.updated", goal.id)
    dto = _hypothesis_dto(hyp, _hypothesis_experiment_rows(db, goal, [hyp.id]).get(hyp.id, []))
    action = "已关联" if created else "已存在关联"
    summary = (
        f"假设 {hyp.code} {action}实验 #{serial}（{relation}）"
        + ("，状态改为 testing" if previous_status != hyp.status else "")
    )
    payload = {"ok": True, "hypothesis": dto, "serial": serial, "relation": relation, "created": created,
               "status": hyp.status}
    if verdict_info is not None and verdict_info.get("verdict"):
        payload["verdict"] = verdict_info["verdict"]
        payload["verdict_note"] = verdict_info.get("note") or ""
        summary += f"；自动判定 {verdict_info['verdict']}"
    return (
        True,
        summary,
        json.dumps(payload, ensure_ascii=False),
    )


def _evidence_warning(evidence: dict) -> str:
    """证据不足（验证实验 < 2 或缺对照）时的一句话警告；证据充分返回空串。"""
    if evidence.get("recommended") != hypothesis_eval.VERDICT_NEEDS_MORE_DATA:
        return ""
    reasons = []
    if int(evidence.get("repeats") or 0) < hypothesis_eval.MIN_REPEATS:
        reasons.append(f"仅 {int(evidence.get('repeats') or 0)} 个验证实验")
    if not evidence.get("has_control"):
        reasons.append("缺少对照")
    why = "/".join(reasons) or "证据不足"
    return f"{why}，证据不足，建议补证据（start_experiment 补重复实验或挂 control 对照）或改为 inconclusive"


def _conclude_hypothesis_row(
    db, goal, hyp: Hypothesis, *, status: str, conclusion: str, concluded_by: str,
    next_hypothesis: str | None = None,
) -> tuple[Hypothesis, str, str, Hypothesis | None, bool]:
    """给假设写入结论（不提交）；返回 (hyp, warning, 关联实验数, 派生假设, 派生是否重复)。

    证据不足（已完成验证实验 < 2 或缺 relation=control 对照）时按 status 给 warning；
    协调者工具侧据此拒绝 supported/refuted，人工裁断（REST）不受限，仅回传 warning。
    """
    links = _hypothesis_experiment_rows(db, goal, [hyp.id]).get(hyp.id, [])
    evidence_count = len(links)
    evidence = _hypothesis_evidence(links)
    warning = _evidence_warning(evidence) if status in ("supported", "refuted") else ""
    hyp.status = status
    hyp.conclusion = conclusion
    hyp.concluded_by = concluded_by
    hyp.concluded_at = utcnow()
    hyp.updated_at = utcnow()
    derived: Hypothesis | None = None
    derived_duplicate = False
    if next_hypothesis:
        derived, derived_duplicate = _create_hypothesis(
            db, goal, statement=next_hypothesis,
            rationale=f"由假设 {hyp.code}（{status}）派生：{conclusion}",
            predicted=None, code=None, created_by=concluded_by, check_active=False,
        )
    return hyp, warning, str(evidence_count), derived, derived_duplicate


def _conclude_hypothesis(db, user, goal_id, args):
    """给假设下结论；supported/refuted 需要证据充分（≥2 个已完成验证实验且有 control 对照），
    证据不足直接拒绝（提示补实验或改用 inconclusive）；inconclusive/dropped 不受限；可派生新假设。"""
    db.expire_all()
    goal = goals.get_owned_goal(db, user, goal_id)
    hyp = _get_hypothesis(db, goal, args.get("hypothesis_id"))
    status = args.get("status")
    if status not in HYPOTHESIS_CONCLUDE_STATUSES:
        raise ValueError("status 只能是 supported、refuted、inconclusive 或 dropped")
    conclusion = args.get("conclusion")
    if not isinstance(conclusion, str) or not conclusion.strip():
        raise ValueError("conclusion 不能为空：请用一句话说明依据")
    conclusion = conclusion.strip()
    if len(conclusion) > HYPOTHESIS_CONCLUSION_MAX:
        raise ValueError(f"conclusion 不能超过 {HYPOTHESIS_CONCLUSION_MAX} 字")
    # 证据门槛（先校验参数格式，再校验证据，避免空 conclusion 的错误被证据提示掩盖）
    if status in ("supported", "refuted"):
        evidence = hypothesis_eval.hypothesis_evidence_summary(db, hyp)
        if evidence["recommended"] == hypothesis_eval.VERDICT_NEEDS_MORE_DATA:
            reasons = []
            if evidence["repeats"] < hypothesis_eval.MIN_REPEATS:
                reasons.append(f"验证实验 {evidence['repeats']}/{hypothesis_eval.MIN_REPEATS}")
            if not evidence["has_control"]:
                reasons.append("无 relation=control 对照")
            # 注意 execute 会把错误截断到 160 字：把补证据建议放在前面
            raise ValueError(
                f"证据不足，未结论：假设 {hyp.code} {'、'.join(reasons)}。"
                f"请用 start_experiment(hypothesis_code=\"{hyp.code}\") 补重复实验并挂 control 对照，"
                "或改用 inconclusive"
            )
    raw_next = args.get("next_hypothesis")
    next_statement = ""
    if raw_next is not None:
        if not isinstance(raw_next, str):
            raise ValueError("next_hypothesis 必须是字符串")
        next_statement = raw_next.strip()
        if len(next_statement) > HYPOTHESIS_STATEMENT_MAX:
            raise ValueError(f"next_hypothesis 不能超过 {HYPOTHESIS_STATEMENT_MAX} 字")
    hyp, warning, evidence_count, derived, derived_duplicate = _conclude_hypothesis_row(
        db, goal, hyp, status=status, conclusion=conclusion, concluded_by="coordinator",
        next_hypothesis=next_statement or None,
    )
    goals._log(
        goal,
        f"协调者结论假设 {hyp.code}：{status} · {_clip_chars(conclusion, 80)}"
        + (f" · 派生 {derived.code}" if derived is not None else ""),
    )
    _record_hypothesis_event(
        db, goal, "coordinator.hypothesis.conclude",
        f"协调者结论假设 {hyp.code}：{status} · {_clip_chars(conclusion, 100)}",
        {"goal_id": goal.id, "hypothesis_id": hyp.id, "code": hyp.code, "status": status,
         "evidence_count": int(evidence_count), "warning": warning,
         "next_hypothesis_code": derived.code if derived is not None else ""},
    )
    db.commit()
    goals._publish(goal.firm_id, "goal.updated", goal.id)
    dto = _hypothesis_dto(hyp, _hypothesis_experiment_rows(db, goal, [hyp.id]).get(hyp.id, []))
    payload: dict = {
        "ok": True, "hypothesis": dto, "evidence_count": int(evidence_count),
        "warning": warning, "status": hyp.status, "conclusion": hyp.conclusion,
    }
    if derived is not None:
        payload["next_hypothesis"] = _hypothesis_dto(
            derived, _hypothesis_experiment_rows(db, goal, [derived.id]).get(derived.id, [])
        )
        payload["next_code"] = derived.code
        payload["next_hypothesis_code"] = derived.code
        payload["next_duplicate"] = derived_duplicate
    summary = f"已结论假设 {hyp.code}：{status}"
    if warning:
        summary += f"（{warning}）"
    if derived is not None:
        summary += f"；已派生新假设 {derived.code}" + ("（已存在）" if derived_duplicate else "")
    return True, summary, json.dumps(payload, ensure_ascii=False)


def conclude_hypothesis_by_user(db, goal, hypothesis_id, status: str, conclusion: str, user):
    """人工裁断（REST）：写 Hypothesis、goal.log、AuditLog 与运维事件；调用方负责提交/发布。

    人工裁断不受证据门槛限制（人是最终裁决），返回 (hyp, evidence_warning)：证据不足时
    warning 非空，由 REST 写入 DTO 的 evidence_warning 供前端提示。
    """
    hyp = _get_hypothesis(db, goal, hypothesis_id)
    if status not in HYPOTHESIS_CONCLUDE_STATUSES:
        raise ValueError("status 只能是 supported、refuted、inconclusive 或 dropped")
    if not isinstance(conclusion, str) or not conclusion.strip():
        raise ValueError("conclusion 不能为空：请用一句话说明裁断依据")
    conclusion = conclusion.strip()
    if len(conclusion) > HYPOTHESIS_CONCLUSION_MAX:
        raise ValueError(f"conclusion 不能超过 {HYPOTHESIS_CONCLUSION_MAX} 字")
    # 人工裁断是最终裁决：证据不足不拒绝，只在 evidence_warning 里提示（前端展示）
    hyp, warning, evidence_count, _derived, _dup = _conclude_hypothesis_row(
        db, goal, hyp, status=status, conclusion=conclusion,
        concluded_by=f"user:{user.id}",
    )
    goals._log(
        goal,
        f"用户裁断假设 {hyp.code}：{status} · {_clip_chars(conclusion, 80)}"
        + (f" · {warning}" if warning else ""),
    )
    db.add(AuditLog(
        firm_id=goal.firm_id, user_id=user.id, action="goal.hypothesis.conclude",
        detail={"goal_id": goal.id, "hypothesis_id": hyp.id, "code": hyp.code,
                "status": status, "conclusion": _clip_chars(conclusion, 300),
                "evidence_warning": warning},
    ))
    _record_hypothesis_event(
        db, goal, "goal.hypothesis.conclude",
        f"用户裁断假设 {hyp.code}：{status} · {_clip_chars(conclusion, 100)}",
        {"goal_id": goal.id, "hypothesis_id": hyp.id, "code": hyp.code, "status": status,
         "evidence_count": int(evidence_count), "user_id": user.id, "evidence_warning": warning},
        actor="user",
    )
    return hyp, warning
