"""研究计划（read_plan / write_plan）工具。"""
import json
import re

from sqlalchemy import select

from app.db.base import local_str
from app.models import AgentRun, Hypothesis
from app.services import goals, hypothesis_eval


def _plan_payload(db, goal):
    """本目标最新一条 ok 计划；无计划时明确返回 exists=False，绝不回退研究战略。"""
    from app.services.agent import latest_ok_plan, plan_version_of

    run = latest_ok_plan(db, goal.id)
    if run is None or not isinstance(run.result, dict):
        return {
            "exists": False, "summary": "", "ideas": [], "next_steps": [],
            "hint": "尚未写入计划：用 write_plan 写入本目标计划；研究战略请用 read_strategy 读取",
        }
    res = run.result
    return {
        "exists": True,
        "run_id": run.id,
        "version": plan_version_of(db, run),
        "updated_at": local_str(run.created_at) or "",
        "model": run.model or "",
        "summary": res.get("summary") or "",
        "ideas": res.get("ideas") or [],
        "next_steps": res.get("next_steps") or [],
        "warnings": res.get("warnings") or [],
    }


def _hypothesis_code_warnings(db, goal, ideas) -> list[str]:
    """检查 idea.hypothesis 填写的假设 code 是否在账本中；不存在时给出提醒（不拒绝写入计划）。"""
    rows = db.scalars(select(Hypothesis.code).where(Hypothesis.goal_id == goal.id)).all()
    codes = {str(c or "").strip().upper() for c in rows if str(c or "").strip()}
    warnings: list[str] = []
    for idea in ideas or []:
        if not isinstance(idea, dict):
            continue
        raw = str(idea.get("hypothesis") or "").strip()
        if not raw or raw.upper() in codes:
            continue
        title = str(idea.get("title") or idea.get("change") or "").strip()[:40]
        warnings.append(
            f"idea「{title}」的 hypothesis={raw[:40]} 不在假设账本中，请先 add_hypothesis 登记（或清空该字段表示新想法）"
        )
    return warnings


def _write_plan(db, user, goal, args):
    """write_plan 工具：校验并写入本目标研究计划（不依赖 execute 的局部状态）。"""
    from app.services import agent as agent_svc

    summary = args.get("summary")
    if not isinstance(summary, str) or not 0 < len(summary.strip()) <= 300:
        raise ValueError("计划摘要须为 1 至 300 字")
    raw_ideas = args.get("ideas")
    if (
        not isinstance(raw_ideas, list)
        or not 1 <= len(raw_ideas) <= 8
        or not all(isinstance(i, dict) for i in raw_ideas)
    ):
        raise ValueError("计划候选方向须为 1 至 8 个对象")
    cfg = agent_svc._cfg(db, goal.project.owner_id)
    if cfg is None:
        raise ValueError("协调者模型未配置，请先在「Agent 设置」中配置模型")
    plan = agent_svc.normalize_plan(
        {
            "summary": summary,
            "ideas": raw_ideas,
            "next_steps": args.get("next_steps"),
        },
        goal.project.domain,
    )
    purpose = str(args.get("purpose") or "")
    # 负结果闭环：idea 与已证伪假设相似 / idea.hypothesis 不在账本中时给出警告（不改写 plan 本身，warnings 随 plan 保留）
    refuted_warnings = hypothesis_eval.find_refuted_similarity_warnings(db, goal, plan["ideas"])
    code_warnings = _hypothesis_code_warnings(db, goal, plan["ideas"])
    plan_warnings = [*refuted_warnings, *code_warnings]
    # 并发写计划（协调者多次回合/并发工具调用）时，版本号分配与写入必须在进程内互斥，
    # 否则多个请求会读到同一个「当前最大版本」并写出重复版本号。
    from app.services.locks import goal_lock

    with goal_lock:
        plan_version = agent_svc.next_plan_version(db, goal.id)
        run = AgentRun(
            firm_id=goal.firm_id,
            goal_id=goal.id,
            user_id=user.id,
            kind="plan",
            status="ok",
            plan_version=plan_version,
            provider=agent_svc.provider_name(cfg.base_url),
            base_url=cfg.base_url,
            model=cfg.model,
            prompt=("[协调者 write_plan] " + purpose)[:20000],
            response=json.dumps(plan, ensure_ascii=False),
            result={**plan, "warnings": plan_warnings},
            error="",
            latency_ms=0,
        )
        db.add(run)
        from app.services import ops as ops_svc

        ops_svc.record_event(
            db, category="strategy", action="coordinator.write_plan", status="ok", actor="coordinator",
            firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
            summary=(
                f"协调者更新研究计划 v{plan_version}（{len(plan['ideas'])} 条候选方向）"
                + (f" · {len(refuted_warnings)} 条与已证伪假设相似" if refuted_warnings else "")
                + (f" · {len(code_warnings)} 条 hypothesis 不在假设账本" if code_warnings else "")
            ),
            detail={"goal_id": goal.id, "run_id": run.id, "idea_count": len(plan["ideas"]),
                    "warnings": plan_warnings},
        )
        firm_id = goal.firm_id
        db.commit()
    goals._publish(firm_id, "goal.plan", goal.id)
    summary = f"计划已更新（v{plan_version} · {len(plan['ideas'])} 条候选方向）"
    if refuted_warnings:
        summary += f"；注意：{len(refuted_warnings)} 条候选方向与已证伪假设相似，请改用其它方向"
    if code_warnings:
        summary += (
            f"；注意：{len(code_warnings)} 条候选方向的 hypothesis 不在假设账本中，"
            "请先 add_hypothesis 登记或清空该字段"
        )
        for w in code_warnings:
            m = re.search(r"hypothesis=([^\s]+)", w)
            if m:
                summary += f"（{m.group(1)}）"
    return (
        True,
        summary,
        json.dumps(
            {"run_id": run.id, "version": plan_version,
             "updated_at": local_str(run.created_at) or "",
             "ideas": len(plan["ideas"]), "warnings": plan_warnings},
            ensure_ascii=False,
        ),
    )
