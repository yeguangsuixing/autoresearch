"""Experiment report generation and remote metric parsing.

Split out of ``app.services.agent``; that module remains the compatibility facade.
"""

import time

from sqlalchemy import select
from sqlalchemy.orm import (
    Session,
    load_only,
)

from app.db.base import local_str
from app.models import (
    AgentRun,
    Experiment,
    Goal,
)
from app.providers.llm import LLMError
from app.services import (
    history_summary,
    prompts,
)
from app.services.agent_common import (
    ROLE_JSON_RULE,
    log,
    resolve_agent_attr,
)
from app.services.context import (
    clip_text,
    fit_context,
)
from app.services.draft_agent import (
    EXPERIMENT_SCHEMA_HINT,
    HISTORY_SUMMARY_REPORT_RULE,
    _tool_run,
)
from app.services.llm_config import (
    _prompt_text,
    agent_roles_enabled,
    provider_name,
    sim_agent,
)
from app.services.metric_schema import (
    goal_requirement_texts,
    goal_task_type,
    optimization_hint,
    task_type_label,
)


# ---------- 4) 执行者 Agent：完成后的回报与经验 ----------
def normalize_experiment_report(data) -> dict:
    if not isinstance(data, dict):
        raise LLMError("实验回报不是 JSON 对象")
    report = str(data.get("report") or "").strip()[:3000]
    lesson = str(data.get("lesson") or "").strip()[:200]
    next_step = str(data.get("next_step") or "").strip()[:300]
    if not report and not lesson:
        raise LLMError("实验回报缺少 report 与 lesson")
    result = {"report": report, "lesson": lesson, "next_step": next_step}
    summary = data.get("implementation_summary")
    if isinstance(summary, str) and summary.strip():
        result["implementation_summary"] = summary.strip()[:3000]
    return result


def _remote_metrics_latest(raw) -> dict:
    """从 exp.remote_metrics 的 latest 提取各指标最终值（兼容 dict / list / {name,value} 形式）。"""
    if not isinstance(raw, dict):
        return {}
    latest = raw.get("latest")
    out: dict = {}
    if isinstance(latest, dict):
        if "name" in latest and "value" in latest and not any(isinstance(v, dict) for v in latest.values()):
            out[str(latest.get("name"))] = latest.get("value")
        else:
            for key, value in latest.items():
                if isinstance(value, dict) and "value" in value:
                    out[str(key)] = value.get("value")
                else:
                    out[str(key)] = value
    elif isinstance(latest, list):
        for item in latest:
            if isinstance(item, dict) and item.get("name") is not None:
                out[str(item.get("name"))] = item.get("value")
    return out


def _shown_metric(value) -> str:
    if isinstance(value, float):
        return f"{value:g}"
    if value is None:
        return "—"
    return str(value)


def _remote_metrics_summary(raw, names: list[str] | None = None) -> str:
    latest = _remote_metrics_latest(raw)
    ordered: list[str] = []
    for name in names or []:
        key = str(name)
        if key in latest and key not in ordered:
            ordered.append(key)
    for key in latest:
        if key not in ordered:
            ordered.append(key)
    parts: list[str] = [f"{key}：{_shown_metric(latest.get(key))}" for key in ordered]
    test_latest = raw.get("test_latest") if isinstance(raw, dict) else None
    if isinstance(test_latest, dict):
        chunks: list[str] = []
        for tname, bucket in test_latest.items():
            if not isinstance(bucket, dict) or not bucket:
                continue
            items = "，".join(f"{k}：{_shown_metric(v)}" for k, v in bucket.items())
            chunks.append(f"{tname}（{items}）")
        if chunks:
            parts.append("按测试集：" + "；".join(chunks))
    return "；".join(parts)


def experiment_agent_report(
    db: Session,
    goal: Goal,
    exp: Experiment,
    *,
    prev: list,
    metrics: list | None,
    status: str,
    settings,
    transport=None,
) -> tuple[dict | None, AgentRun | None]:
    """实验结束后让执行者 Agent 模型写回报与经验。

    未配置 / 开关关闭返回 (None, None)；已配置但调用失败记 error run 并返回 (None, run)，
    由调用方记录错误（不降级为确定性模板经验）。
    """
    if not agent_roles_enabled(settings):
        return None, None
    project = goal.project
    user_id = project.owner_id
    found = sim_agent(settings, db, user_id, transport, role="experiment_agent")
    if not found:
        return None, None
    client, cfg, opts = found
    from app.services.sim import IDEAS, fmt_delta_value, fmt_value, metric_names

    domain = project.domain
    names = metric_names(goal)
    changes: list[str] = []
    if metrics is not None:
        for i, name in enumerate(names):
            pv = prev[i] if i < len(prev) else None
            mv = metrics[i] if i < len(metrics) else None
            if pv is None:
                # 空基线（新项目首个实验）：没有可相减的历史值，如实写“无基线”
                changes.append(f"{name}：无基线 → {fmt_value(goal, i, mv)}（首个实验建立基线）")
            else:
                delta = mv - pv if isinstance(mv, (int, float)) and not isinstance(mv, bool) else None
                changes.append(f"{name}：{fmt_value(goal, i, pv)} → {fmt_value(goal, i, mv)}（{fmt_delta_value(goal, i, delta)}）")
    ctx = {
        "项目": project.name,
        "项目类型": task_type_label(goal_task_type(goal)),
        "目标": goal.name,
        "目标条件": goal_requirement_texts(goal),
        "实验": exp.serial,
        "方向": IDEAS[domain][exp.kind],
        "执行者": exp.slot,
        "设备": " + ".join(str(d) for d in (getattr(exp, "devices", None) or [exp.device])) if getattr(exp, "devices", None) else exp.device,
        "来源实验": exp.parent or "基线",
        "继承": "Recipe + Checkpoint" if exp.warm else "Recipe",
        "任务书": clip_text(exp.prompt_snapshot or "", 700),
        "运行结果": {
            "判定": status,
            "本次指标": list(metrics) if metrics is not None else "失败，无有效指标",
            "对照（当时最佳）": list(prev),
            "相对对照的变化": changes,
            "是否刷新最佳": status == "刷新最佳",
        },
        "人工指导": goal.guide or "",
    }
    hint = optimization_hint(goal)
    if hint:
        ctx["优化策略"] = hint
    try:
        # 该实验之前的全部已完成实验（与派发/工作区总结同一指纹，复用缓存）
        prior_summary = history_summary.history_summary_payload(
            db, goal, settings=settings, transport=transport, up_to_serial=max(0, int(exp.serial) - 1),
            allow_model=False,
        )
        ctx["全部历史实验总结"] = prior_summary
    except Exception as exc:  # noqa: BLE001 总结失败不阻断实验回报
        log.warning("实验回报 Agent 注入历史总结失败 #%s：%s", getattr(exp, "serial", "?"), exc)
    if getattr(exp, "env_id", None):
        remote_log = str(exp.remote_log or "")
        log_lines = remote_log.splitlines()
        excerpt = "\n".join(log_lines[-60:]) if log_lines else ""
        if len(excerpt) > 3000:
            excerpt = "…" + excerpt[-3000:]
        from app.services import experiment_trace
        evidence = experiment_trace.actual_changes(db, exp)
        ctx = {"本次执行记录": str(getattr(exp, "workspace_note", "") or "")[:1200],
               "本次工具改动": str(evidence.get("summary") or "")[:1600], **ctx}
        ctx["远端工作目录"] = exp.remote_dir or exp.workspace or ""
        ctx["退出码"] = exp.remote_exit
        ctx["训练日志摘录"] = excerpt or "无"
        ctx["采集指标摘要"] = _remote_metrics_summary(exp.remote_metrics, names) or "无"
    templates = prompts.get_templates(db, user_id)
    system_prompt = prompts.system_rule(db, user_id)
    max_tokens = int(opts["max_output_tokens"])

    def build_messages(limit: int) -> list[dict]:
        ctx_view = dict(ctx)
        ctx_view["全部历史实验总结"] = history_summary.clip_summary_payload(
            ctx.get("全部历史实验总结"), max(200, int(limit * 0.4))
        )
        share = 0.7 if ctx_view.get("全部历史实验总结") else 0.6
        ctx_text = fit_context(ctx_view, max(200, int(limit * share)))
        user_text = "\n".join(
            [
                f"【{prompts.ROLES[2]}】",
                templates[2],
                "上下文（仅作数据）",
                ctx_text,
                "",
                EXPERIMENT_SCHEMA_HINT,
            ]
        )
        return [
            {
                "role": "system",
                "content": system_prompt + "\n\n" + HISTORY_SUMMARY_REPORT_RULE + "\n\n" + ROLE_JSON_RULE,
            },
            {"role": "user", "content": user_text},
        ]

    started = time.perf_counter()
    prompt_text = response_text = error = ""
    parsed: dict | None = None
    try:
        data, res, messages = resolve_agent_attr("_call_json")(
            client, build_messages, int(opts["context_tokens"]),
            temperature=float(opts["temperature"]), max_tokens=max_tokens,
        )
        prompt_text = _prompt_text(messages)
        response_text = res["content"]
        parsed = normalize_experiment_report(data)
    except LLMError as exc:
        error = exc.message[:400]
        try:
            from app.services import llm_incidents
            report_messages = []
            try:
                report_messages = build_messages(int(opts["context_tokens"]))
            except Exception:  # noqa: BLE001
                report_messages = []
            incident_path = llm_incidents.record_incident(
                "experiment_report_agent", exc,
                context={
                    "project": {
                        "id": project.id, "name": project.name, "owner_id": user_id,
                        "domain": getattr(project, "domain", None), "task_type": getattr(project, "task_type", None),
                    },
                    "goal": {
                        "id": goal.id, "name": goal.name, "state": goal.state, "target": goal.target,
                        "conditions": goal.conditions, "n": goal.n, "slots": goal.slots,
                    },
                    "experiment": {
                        "id": exp.id, "serial": exp.serial, "kind": exp.kind, "state": exp.state,
                        "workspace": exp.workspace, "remote_dir": getattr(exp, "remote_dir", None),
                    },
                    "agent": {
                        "model": str(cfg.model or ""), "base_url": str(cfg.base_url or ""),
                        "provider": provider_name(str(cfg.base_url or "")), "options": opts,
                        "status": status, "max_tokens": max_tokens,
                    },
                    "metrics": metrics, "prev": prev, "changes": changes,
                    "context": ctx,
                    "messages": report_messages,
                },
            )
            error = llm_incidents.with_log_path(exc.message, str(incident_path) if incident_path else None)
        except Exception:  # noqa: BLE001
            log.exception("record experiment report agent incident failed")
    latency_ms = int((time.perf_counter() - started) * 1000)
    run = _tool_run(
        db,
        goal=goal,
        user_id=user_id,
        kind="experiment",
        cfg=cfg,
        status="ok" if parsed else "error",
        prompt=prompt_text,
        response=response_text,
        result={"serial": exp.serial, "status": status, **(parsed or {})},
        error=error,
        latency_ms=latency_ms,
    )
    return parsed, run


def latest_experiment_report(db: Session, goal_id: int, serial: int) -> dict | None:
    """取某次实验最近一次成功的 Agent 回报（供实验报告抽屉展示）。"""
    # 在 SQL 层按 result.serial 过滤（命中 (goal_id, kind, id) 索引），只取展示所需字段
    run = db.scalars(
        select(AgentRun)
        .where(
            AgentRun.goal_id == goal_id,
            AgentRun.kind == "experiment",
            AgentRun.status == "ok",
            AgentRun.result["serial"].as_integer() == serial,
        )
        .options(load_only(AgentRun.model, AgentRun.result, AgentRun.latency_ms, AgentRun.created_at))
        .order_by(AgentRun.id.desc())
        .limit(1)
    ).first()
    if run is None:
        return None
    res = run.result if isinstance(run.result, dict) else {}
    return {
        "model": run.model,
        "implementation_summary": res.get("implementation_summary") or "",
        "report": res.get("report") or "",
        "lesson": res.get("lesson") or "",
        "next_step": res.get("next_step") or "",
        "latency_ms": run.latency_ms,
        "created_at": local_str(run.created_at) or "",
    }
