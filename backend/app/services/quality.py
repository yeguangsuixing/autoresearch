"""平台质量观测（RSI 自进化 Phase 0）。

把分散在各处的「质量信号」归一成结构化指标：用户纠偏（编辑重发、停止）、
对话轮次失败、实验派发与训练失败、人工提问拒绝等。提供：
- ``record_event``：业务侧写入一条质量信号（不抛异常，不影响主流程）；
- ``overview``：质量健康度总览（按时间窗口聚合指标 + 趋势 + 分 goal/分模型明细）；
- ``events``：信号明细查询。

本模块是自进化闭环的「体测成绩单」——没有量化指标，后续的提示词优化、
工具候选提案都无从比较。
"""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.base import local_str, utcnow
from app.models import (
    ChatTurn,
    Experiment,
    Goal,
    LLMRequestLog,
    QualityEvent,
)

log = logging.getLogger("orbit")

EVENT_KINDS = [
    {"key": "edit_resend", "label": "编辑重发（用户纠偏）"},
    {"key": "stop", "label": "用户停止"},
    {"key": "turn_error", "label": "对话轮次失败"},
    {"key": "dispatch_failed", "label": "实验派发失败"},
]
_KIND_LABELS = {item["key"]: item["label"] for item in EVENT_KINDS}


def _clean_detail(detail) -> dict:
    if not isinstance(detail, dict):
        return {}
    out: dict = {}
    for key, value in detail.items():
        if isinstance(value, (str, int, float, bool)) or value is None:
            out[str(key)] = value
    return out


def record_event(
    db: Session,
    *,
    kind: str,
    firm_id: int | None = None,
    user_id: int | None = None,
    goal_id: int | None = None,
    project_id: int | None = None,
    target_type: str = "",
    target_id: int | None = None,
    detail: dict | None = None,
) -> QualityEvent | None:
    """向当前会话追加一条质量信号（不提交）；异常只记日志，不影响主流程。"""
    try:
        key = str(kind or "").strip()
        if key not in _KIND_LABELS:
            key = key[:40] or "other"
        event = QualityEvent(
            firm_id=firm_id,
            user_id=user_id,
            kind=key,
            goal_id=goal_id,
            project_id=project_id,
            target_type=str(target_type or "")[:20],
            target_id=target_id,
            detail=_clean_detail(detail),
        )
        db.add(event)
        return event
    except Exception:  # noqa: BLE001 质量信号失败不能阻断业务
        log.warning("record quality event failed: %s", kind, exc_info=True)
        return None


def _scope_cond(model, user):
    """平台管理员看全局；企业管理员只看本企业。"""
    if getattr(user, "role", None) == "platform_admin":
        return None
    firm_id = getattr(user, "firm_id", None)
    if firm_id is None:
        return None
    return model.firm_id == firm_id


def _scoped_where(model, user) -> list:
    cond = _scope_cond(model, user)
    return [cond] if cond is not None else []


def _ratio(numerator: int, denominator: int) -> float | None:
    if not denominator:
        return None
    return round(float(numerator) * 100.0 / float(denominator), 2)


def _int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def overview(db: Session, user, *, hours: int = 24) -> dict:
    """质量健康度总览：指标卡 + 趋势 + 明细，按租户隔离。"""
    hours = max(1, min(720, _int(hours) or 24))
    now = utcnow()
    cutoff = now - timedelta(hours=hours)

    def _count(model, *conds) -> int:
        where = [*_scoped_where(model, user), *conds]
        return _int(db.scalar(select(func.count()).select_from(model).where(*where)))

    # ---------- 对话轮次 ----------
    turn_count = _count(ChatTurn, ChatTurn.created_at >= cutoff)
    turn_error = _count(ChatTurn, ChatTurn.created_at >= cutoff, ChatTurn.status == "error")
    turn_stopped = _count(ChatTurn, ChatTurn.created_at >= cutoff, ChatTurn.status == "stopped")
    turn_interrupted = _count(ChatTurn, ChatTurn.created_at >= cutoff, ChatTurn.status == "interrupted")
    turn_kind_rows = db.execute(
        select(ChatTurn.kind, ChatTurn.status, func.count()).where(
            *_scoped_where(ChatTurn, user), ChatTurn.created_at >= cutoff,
        ).group_by(ChatTurn.kind, ChatTurn.status)
    ).all()
    kind_totals: dict[str, dict] = {}
    for kind, status, cnt in turn_kind_rows:
        item = kind_totals.setdefault(str(kind or ""), {"kind": str(kind or ""), "total": 0, "errors": 0})
        item["total"] += _int(cnt)
        if status == "error":
            item["errors"] += _int(cnt)

    # ---------- 质量信号 ----------
    ev_count = _count(QualityEvent, QualityEvent.created_at >= cutoff)
    kind_rows = db.execute(
        select(QualityEvent.kind, func.count()).where(
            *_scoped_where(QualityEvent, user), QualityEvent.created_at >= cutoff,
        ).group_by(QualityEvent.kind)
    ).all()
    kind_counts = {str(k): _int(v) for k, v in kind_rows}
    edit_resend = kind_counts.get("edit_resend", 0)

    # ---------- 实验 ----------
    exp_total = _count(Experiment, Experiment.created_at >= cutoff)
    exp_failed = _count(Experiment, Experiment.created_at >= cutoff, Experiment.result == "失败")
    exp_interrupted = _count(Experiment, Experiment.created_at >= cutoff, Experiment.result == "中断")
    exp_best = _count(Experiment, Experiment.created_at >= cutoff, Experiment.result == "刷新最佳")
    exp_done = _count(Experiment, Experiment.created_at >= cutoff, Experiment.state == "completed")

    # ---------- LLM 请求（性能） ----------
    llm_total = _count(LLMRequestLog, LLMRequestLog.created_at >= cutoff)
    llm_errors = _count(LLMRequestLog, LLMRequestLog.created_at >= cutoff, LLMRequestLog.status == "error")
    try:
        llm_avg = db.scalar(
            select(func.avg(LLMRequestLog.duration_ms)).where(
                *_scoped_where(LLMRequestLog, user),
                LLMRequestLog.created_at >= cutoff, LLMRequestLog.status == "ok",
            )
        )
    except Exception:  # noqa: BLE001
        llm_avg = None

    metrics = [
        {"key": "turn_error_rate", "label": "对话轮次失败率", "value": _ratio(turn_error, turn_count),
         "unit": "%", "numerator": turn_error, "denominator": turn_count, "basis": "ChatTurn.status=error"},
        {"key": "edit_resend_rate", "label": "用户纠偏率（编辑重发）", "value": _ratio(edit_resend, turn_count),
         "unit": "%", "numerator": edit_resend, "denominator": turn_count, "basis": "质量信号 edit_resend / 对话轮次"},
        {"key": "stop_rate", "label": "用户停止率", "value": _ratio(turn_stopped, turn_count),
         "unit": "%", "numerator": turn_stopped, "denominator": turn_count, "basis": "ChatTurn.status=stopped"},
        {"key": "experiment_fail_rate", "label": "实验失败率", "value": _ratio(exp_failed, exp_total),
         "unit": "%", "numerator": exp_failed, "denominator": exp_total, "basis": "Experiment.result=失败"},
        {"key": "dispatch_fail_rate", "label": "实验派发失败率", "value": _ratio(kind_counts.get("dispatch_failed", 0), exp_total),
         "unit": "%", "numerator": kind_counts.get("dispatch_failed", 0), "denominator": exp_total,
         "basis": "质量信号 dispatch_failed / 实验派发量"},
    ]

    return {
        "window_hours": hours,
        "generated_at": local_str(now),
        "metrics": metrics,
        "counts": {
            "turns": turn_count,
            "turn_error": turn_error,
            "turn_stopped": turn_stopped,
            "turn_interrupted": turn_interrupted,
            "edit_resend": edit_resend,
            "quality_events": ev_count,
            "experiments": exp_total,
            "experiments_done": exp_done,
            "experiments_failed": exp_failed,
            "experiments_interrupted": exp_interrupted,
            "experiments_best": exp_best,
            "llm_requests": llm_total,
            "llm_errors": llm_errors,
        },
        "llm_avg_ms": round(float(llm_avg), 1) if llm_avg is not None else None,
        "turn_kinds": sorted(kind_totals.values(), key=lambda x: -x["total"]),
        "event_kinds": [
            {"key": item["key"], "label": item["label"], "count": kind_counts.get(item["key"], 0)}
            for item in EVENT_KINDS
        ],
        "trend": _hourly_trend(db, user, cutoff, now, 24),
        "top_issues": _top_issues(db, user, cutoff),
        "recent_events": events(db, user, limit=30)["items"],
    }


def _hourly_trend(db: Session, user, cutoff, now, buckets: int = 24) -> list[dict]:
    """按时间桶聚合趋势（对话失败数、编辑重发数）。"""
    try:
        step = (now - cutoff) / max(1, buckets)
        out: list[dict] = []
        for i in range(buckets):
            start = cutoff + step * i
            end = cutoff + step * (i + 1) if i < buckets - 1 else now
            err_cnt = _int(db.scalar(
                select(func.count()).select_from(ChatTurn).where(
                    *_scoped_where(ChatTurn, user), ChatTurn.created_at >= start,
                    ChatTurn.created_at < end, ChatTurn.status == "error",
                )
            ))
            edit_cnt = _int(db.scalar(
                select(func.count()).select_from(QualityEvent).where(
                    *_scoped_where(QualityEvent, user), QualityEvent.created_at >= start,
                    QualityEvent.created_at < end, QualityEvent.kind == "edit_resend",
                )
            ))
            out.append({"start": local_str(start), "turn_error": err_cnt, "edit_resend": edit_cnt})
        return out
    except Exception:  # noqa: BLE001
        log.warning("quality trend 计算失败", exc_info=True)
        return []


def _top_issues(db: Session, user, cutoff, limit: int = 10) -> list[dict]:
    """按目标聚合问题数：轮次失败 + 编辑重发 + 实验失败。"""
    try:
        counts: dict[int, dict] = {}

        def _bump(gid: int, field: str, cnt: int) -> None:
            item = counts.setdefault(gid, {
                "goal_id": gid, "goal_name": "", "turn_errors": 0,
                "edit_resend": 0, "experiment_failed": 0,
            })
            item[field] += _int(cnt)

        rows = db.execute(
            select(ChatTurn.target_id, func.count()).where(
                *_scoped_where(ChatTurn, user), ChatTurn.created_at >= cutoff,
                ChatTurn.kind == "coordinator", ChatTurn.status == "error",
            ).group_by(ChatTurn.target_id)
        ).all()
        for gid, cnt in rows:
            _bump(_int(gid), "turn_errors", cnt)
        rows = db.execute(
            select(QualityEvent.goal_id, func.count()).where(
                *_scoped_where(QualityEvent, user), QualityEvent.created_at >= cutoff,
                QualityEvent.kind == "edit_resend", QualityEvent.goal_id.isnot(None),
            ).group_by(QualityEvent.goal_id)
        ).all()
        for gid, cnt in rows:
            _bump(_int(gid), "edit_resend", cnt)
        rows = db.execute(
            select(Experiment.goal_id, func.count()).where(
                *_scoped_where(Experiment, user), Experiment.created_at >= cutoff,
                Experiment.result == "失败",
            ).group_by(Experiment.goal_id)
        ).all()
        for gid, cnt in rows:
            _bump(_int(gid), "experiment_failed", cnt)
        items = sorted(
            counts.values(),
            key=lambda x: -(x["turn_errors"] + x["edit_resend"] + x["experiment_failed"]),
        )[:limit]
        gids = [x["goal_id"] for x in items]
        if gids:
            try:
                names = {
                    gid: name for gid, name in db.execute(
                        select(Goal.id, Goal.name).where(Goal.id.in_(gids))
                    ).all()
                }
                for item in items:
                    item["goal_name"] = names.get(item["goal_id"], "")
            except Exception:  # noqa: BLE001
                pass
        return items
    except Exception:  # noqa: BLE001
        log.warning("quality top issues 计算失败", exc_info=True)
        return []


def events(
    db: Session, user, *, kind: str | None = None, goal_id: int | None = None,
    limit: int = 50,
) -> dict:
    """质量信号明细（按时间倒序），按租户隔离。"""
    try:
        limit = max(1, min(200, _int(limit) or 50))
        conds = _scoped_where(QualityEvent, user)
        if kind:
            conds.append(QualityEvent.kind == str(kind))
        if goal_id is not None:
            conds.append(QualityEvent.goal_id == int(goal_id))
        rows = db.scalars(
            select(QualityEvent).where(*conds).order_by(QualityEvent.id.desc()).limit(limit)
        ).all()
        items = []
        for row in rows:
            items.append({
                "id": row.id,
                "kind": row.kind,
                "kind_label": _KIND_LABELS.get(row.kind, row.kind),
                "user_id": row.user_id,
                "goal_id": row.goal_id,
                "project_id": row.project_id,
                "target_type": row.target_type,
                "target_id": row.target_id,
                "detail": row.detail if isinstance(row.detail, dict) else {},
                "created_at": local_str(row.created_at),
            })
        return {"items": items, "kinds": EVENT_KINDS}
    except Exception:  # noqa: BLE001
        log.warning("quality events 查询失败", exc_info=True)
        return {"items": [], "kinds": EVENT_KINDS}
