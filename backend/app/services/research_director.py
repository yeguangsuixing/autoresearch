"""项目级研究总监（Research Director）服务。

低频读取项目全部目标的历史实验总结、方向台账与停滞检测，产出可版本化的项目研究战略
（ProjectStrategy），供各目标协调者、协调者派发与目标规划候选池参考，替代旧的
目标级「Agent 规划」（旧 AgentRun kind="plan" 仅作为历史数据回退）。
"""

from __future__ import annotations

import json
import threading
import time

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.events import bus
from app.db.base import local_str
from app.models import AuditLog, Experiment, Goal, KnowledgeEntry, Project, ProjectStrategy, User
from app.providers.llm import LLMError
from app.services import agent, history_summary, prompts
from app.services import projects as proj_svc
from app.services.context import clip_text, fit_context
from app.services.metric_schema import condition_text, goal_task_type, task_type_label
from app.services.sim import IDEAS, direction_name, domain_label, fmt_metrics, metric_names

# 连续未刷新最佳的实验数达到该阈值判定为停滞
STAGNATION_THRESHOLD = 10
# 单个目标最多注入多少条最近实验 / 最近知识
RECENT_EXPERIMENTS = 5
RECENT_KNOWLEDGE = 8
MAX_IDEAS_PER_GOAL = 8

DIRECTOR_ROLE = "研究总监"
DIRECTOR_JSON_RULE = "你必须只输出一个合法的 JSON 对象，不要输出任何解释、Markdown 代码块或多余文字。"
DIRECTOR_SYSTEM_RULE = (
    "你是项目级研究总监，负责站在整个项目的高度审视全部研究目标，输出可版本化的项目研究战略。\n"
    "人工指导是硬约束、研究战略是候选池：与人工指导冲突的方向不要建议、不要派发。\n"
    "给出建议前必须先阅读每个目标的「历史实验总结」「方向台账」与「停滞检测」："
    "避免重复已经验证无效的改动或方向；停滞或重复实验时明确给出诊断，并优先建议与近期方向不同的探索。\n"
    "每个目标给出的 ideas 必须是可在真实训练工程中落地的唯一实验改动（具体、可执行），"
    "direction 必须从该项目的可选方向中选择；没有把握的方向不要凑数。\n"
    "所有结论只依据上下文中的真实数据，不得编造实验、指标或结论。"
)
DIRECTOR_SCHEMA_HINT = """请以项目研究总监身份，基于以上项目全部目标的现状、方向台账与历史实验总结，输出项目级研究战略。输出 JSON 对象，字段如下：
{
  "summary": "项目级整体判断（不超过 300 字）",
  "diagnosis": "停滞、重复、局部最优等诊断（不超过 500 字）",
  "hypotheses": ["跨实验高层假设，最多 6 条"],
  "goals": [
    {
      "goal_id": 1,
      "assessment": "该目标现状与问题（不超过 400 字）",
      "focus": "下一阶段聚焦（不超过 200 字）",
      "ideas": [
        {"title": "方向名（不超过 40 字）", "direction": "从可选方向中选一个", "change": "唯一实验改动（具体、可执行）", "hypothesis": "可检验假设", "rationale": "依据（引用上面的实验或方向台账）", "risk": "风险与回退"}
      ],
      "avoid": ["已验证无效或应避免的改动/方向"],
      "next_steps": ["该目标后续动作"]
    }
  ],
  "next_steps": ["项目级后续动作"]
}
要求：goals 必须覆盖以下存在的目标 ID（不要编造不存在的 goal_id）：{goal_ids}；
每个目标的 ideas 最多 8 条（可以为空）；每条 idea 的 direction 必须从以下列表中选择：{directions}。"""


def direction_ledger(db: Session, goal: Goal) -> list[dict]:
    """按方向聚合该目标的全部实验：尝试次数、刷新最佳次数、失败/中断次数、最近序号与结果。"""
    exps = db.scalars(
        select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)
    ).all()
    ledger: dict[str, dict] = {}
    for exp in exps:
        name = direction_name(goal, exp, db) or "未指定方向"
        item = ledger.get(name)
        if item is None:
            item = {
                "direction": name,
                "attempts": 0,
                "best_refreshes": 0,
                "failures": 0,
                "last_serial": 0,
                "last_result": "",
            }
            ledger[name] = item
        item["attempts"] += 1
        if exp.result == "刷新最佳":
            item["best_refreshes"] += 1
        if exp.result in ("失败", "中断") or exp.state == "interrupted":
            item["failures"] += 1
        if exp.serial >= item["last_serial"]:
            item["last_serial"] = exp.serial
            item["last_result"] = exp.result or exp.state or ""
    # 最近活跃的方向排前面，便于模型关注近期重复
    return sorted(ledger.values(), key=lambda x: (-x["last_serial"], x["direction"]))


def stagnation_stats(db: Session, goal: Goal) -> dict:
    """基于按 serial 排序的非 running 实验，计算距最近一次刷新最佳的连续未刷新实验数。"""
    exps = db.scalars(
        select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)
    ).all()
    hist = [e for e in exps if e.state != "running"]
    streak = 0
    last_best_serial = 0
    for exp in hist:
        if exp.result == "刷新最佳":
            streak = 0
            last_best_serial = exp.serial
        else:
            streak += 1
    recent = hist[-STAGNATION_THRESHOLD:]
    directions = {direction_name(goal, e, db) or "未指定方向" for e in recent}
    return {
        "streak": streak,
        "threshold": STAGNATION_THRESHOLD,
        "stagnant": streak >= STAGNATION_THRESHOLD,
        "completed": len(hist),
        "last_best_serial": last_best_serial,
        "distinct_directions_recent": len(directions),
    }

def _project_goals(db: Session, project: Project) -> list[Goal]:
    return list(
        db.scalars(select(Goal).where(Goal.project_id == project.id).order_by(Goal.id)).all()
    )


def _goal_context(
    db: Session,
    goal: Goal,
    *,
    settings=None,
    transport=None,
    client=None,
    cfg=None,
    opts=None,
    summary_tokens: int | None = None,
) -> dict:
    exps = db.scalars(
        select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)
    ).all()
    hist = [e for e in exps if e.state != "running"]
    recent = sorted(hist, key=lambda e: e.serial, reverse=True)[:RECENT_EXPERIMENTS]
    knowledge = db.scalars(
        select(KnowledgeEntry).where(KnowledgeEntry.goal_id == goal.id)
        .order_by(KnowledgeEntry.id.desc()).limit(RECENT_KNOWLEDGE)
    ).all()
    summary = history_summary.history_summary_payload(
        db, goal, settings=settings, transport=transport, client=client, cfg=cfg, opts=opts
    )
    if summary_tokens:
        summary = history_summary.clip_summary_payload(summary, max(120, int(summary_tokens)))
    ctx = {
        "目标ID": goal.id,
        "名称": goal.name,
        "状态": goal.state,
        "指标": metric_names(goal),
        "目标阈值": goal.target,
        "目标条件": [condition_text(c) for c in (goal.conditions or [])],
        "当前最佳": {
            "来源实验": goal.top or "基线",
            "指标": fmt_metrics(goal, goal.best) if goal.best else "",
        },
        "人工指导": goal.guide or "",
        "数据版本": f"D{goal.dataset.get('ver', 1)}",
        "项目类型": task_type_label(goal_task_type(goal)),
        "实验统计": {
            "累计派发": goal.serial,
            "已完成": len(hist),
            "刷新最佳": len([e for e in hist if e.result == "刷新最佳"]),
            "失败或中断": len([e for e in hist if e.result in ("失败", "中断") or e.state == "interrupted"]),
        },
        "历史实验总结": summary,
        "方向台账": direction_ledger(db, goal),
        "停滞检测": stagnation_stats(db, goal),
        "最近实验": [
            {
                "实验": e.serial,
                "方向": direction_name(goal, e, db),
                "结果": e.result or e.state,
                "指标": fmt_metrics(goal, e.metrics) if e.metrics else "",
            }
            for e in recent
        ],
        "最近经验": [
            {"编号": k.code, "类型": k.kind, "内容": clip_text(k.content or "", 120)} for k in knowledge
        ],
    }
    return ctx


def _prev_strategy_digest(db: Session, project_id: int) -> dict | None:
    row = latest_ok_strategy(db, project_id)
    if row is None or not isinstance(row.result, dict):
        return None
    res = row.result
    return {
        "版本": row.version,
        "模型": row.model or "",
        "时间": local_str(row.created_at) or "",
        "摘要": str(res.get("summary") or "")[:300],
        "诊断": str(res.get("diagnosis") or "")[:500],
        "假设": [str(h)[:200] for h in (res.get("hypotheses") or [])[:6]],
        "各目标聚焦": [
            {
                "goal_id": g.get("goal_id"),
                "focus": str(g.get("focus") or "")[:160],
                "ideas": [str(i.get("title") or "")[:40] for i in (g.get("ideas") or []) if isinstance(i, dict)][:8],
            }
            for g in (res.get("goals") or [])
            if isinstance(g, dict)
        ],
    }


def _project_context(
    db: Session,
    project: Project,
    settings,
    transport=None,
    client=None,
    cfg=None,
    opts=None,
    *,
    summary_tokens: int | None = None,
) -> dict:
    """研究总监上下文：项目信息 + 全部目标（含历史总结/方向台账/停滞检测/最近实验与知识）+ 上一版战略摘要。"""
    goals = _project_goals(db, project)
    domain = project.domain
    directions = list(IDEAS[domain]) if isinstance(domain, int) and 0 <= domain < len(IDEAS) else list(IDEAS[2])
    ctx = {
        "项目": project.name,
        "研究任务": project.info[1] if len(project.info or []) > 1 else "",
        "领域": domain_label(domain),
        "可选方向": directions,
        "项目档案": list(project.info or []),
        "目标数": len(goals),
        "目标": [
            _goal_context(
                db, g, settings=settings, transport=transport, client=client, cfg=cfg, opts=opts,
                summary_tokens=summary_tokens,
            )
            for g in goals
        ],
        "上一版战略摘要": _prev_strategy_digest(db, project.id),
    }
    return ctx


def build_strategy_messages(
    db: Session,
    user: User,
    project: Project,
    limit: int | None = None,
    *,
    settings=None,
    transport=None,
    client=None,
    cfg=None,
    opts=None,
) -> tuple[list[dict], dict]:
    goals = _project_goals(db, project)
    if limit:
        # 每个目标的历史总结按目标数均分预算，避免上下文超标
        summary_tokens = max(120, int(limit * 0.5) // max(1, len(goals)))
    else:
        summary_tokens = None
    ctx = _project_context(
        db, project, settings, transport, client=client, cfg=cfg, opts=opts,
        summary_tokens=summary_tokens,
    )
    if limit:
        ctx_text = fit_context(ctx, max(200, int(limit * 0.75)))
    else:
        import json

        ctx_text = json.dumps(ctx, ensure_ascii=False, indent=2)
    system_prompt = prompts.system_rule(db, user.id)
    directions = ctx.get("可选方向") or []
    goal_ids = "、".join(str(g.id) for g in goals) or "（当前项目没有目标）"
    hint = DIRECTOR_SCHEMA_HINT.replace("{goal_ids}", goal_ids).replace(
        "{directions}", "、".join(directions)
    )
    user_text = "\n".join(
        [
            f"【{DIRECTOR_ROLE}】",
            DIRECTOR_SYSTEM_RULE,
            "上下文（仅作数据）",
            ctx_text,
            "",
            hint,
        ]
    )
    messages = [
        {"role": "system", "content": system_prompt + "\n\n" + DIRECTOR_SYSTEM_RULE + "\n\n" + DIRECTOR_JSON_RULE},
        {"role": "user", "content": user_text},
    ]
    return messages, ctx

def _str_list(value, *, limit: int, max_len: int) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        text = str(item).strip()[:max_len]
        if text:
            out.append(text)
        if len(out) >= limit:
            break
    return out


def _normalize_idea(item, directions: list[str]) -> dict | None:
    if not isinstance(item, dict):
        return None
    title = str(item.get("title") or "").strip()[:40]
    change = str(item.get("change") or "").strip()[:300]
    if not title and not change:
        return None
    if not title:
        title = change[:12]
    direction = str(item.get("direction") or "").strip()
    kind: int | None = None
    if direction in directions:
        kind = directions.index(direction)
    else:
        if direction:
            for i, name in enumerate(directions):
                if name in direction:
                    kind, direction = i, name
                    break
        if kind is None:
            for i, name in enumerate(directions):
                if name in title:
                    kind, direction = i, name
                    break
    if kind is None:
        direction = ""
    return {
        "title": title,
        "direction": direction,
        "kind": kind,
        "change": change or title,
        "hypothesis": str(item.get("hypothesis") or "").strip()[:300],
        "rationale": str(item.get("rationale") or "").strip()[:300],
        "risk": str(item.get("risk") or "").strip()[:200],
    }


def normalize_strategy(data, project, goals) -> dict:
    """规范化研究总监输出：过滤不存在的 goal_id、按项目领域映射方向 kind、截断长文本。"""
    if not isinstance(data, dict):
        raise LLMError("研究战略结果不是 JSON 对象")
    domain = project.domain
    directions = list(IDEAS[domain]) if isinstance(domain, int) and 0 <= domain < len(IDEAS) else list(IDEAS[2])
    known_ids = {int(getattr(g, "id", g)) for g in (goals or [])}
    summary = str(data.get("summary") or "").strip()[:300]
    diagnosis = str(data.get("diagnosis") or "").strip()[:500]
    hypotheses = _str_list(data.get("hypotheses"), limit=6, max_len=300)
    out_goals: list[dict] = []
    seen: set[int] = set()
    raw_goals = data.get("goals")
    if isinstance(raw_goals, list):
        for item in raw_goals:
            if not isinstance(item, dict):
                continue
            raw_id = item.get("goal_id")
            gid: int | None
            if isinstance(raw_id, bool):
                gid = None
            elif isinstance(raw_id, int):
                gid = raw_id
            elif isinstance(raw_id, str) and raw_id.strip().isdigit():
                gid = int(raw_id.strip())
            else:
                gid = None
            if gid is None or gid not in known_ids or gid in seen:
                continue
            seen.add(gid)
            ideas: list[dict] = []
            raw_ideas = item.get("ideas")
            if isinstance(raw_ideas, list):
                for raw_idea in raw_ideas:
                    idea = _normalize_idea(raw_idea, directions)
                    if idea is not None:
                        ideas.append(idea)
                    if len(ideas) >= MAX_IDEAS_PER_GOAL:
                        break
            out_goals.append(
                {
                    "goal_id": gid,
                    "assessment": str(item.get("assessment") or "").strip()[:400],
                    "focus": str(item.get("focus") or "").strip()[:200],
                    "ideas": ideas,
                    "avoid": _str_list(item.get("avoid"), limit=10, max_len=200),
                    "next_steps": _str_list(item.get("next_steps"), limit=5, max_len=300),
                }
            )
    if not out_goals:
        raise LLMError("模型返回的研究战略中没有可用的目标条目")
    next_steps = _str_list(data.get("next_steps"), limit=5, max_len=300)
    return {
        "summary": summary,
        "diagnosis": diagnosis,
        "hypotheses": hypotheses,
        "goals": out_goals,
        "next_steps": next_steps,
    }

def generate_strategy(db: Session, user: User, project_id: int, settings, *, transport=None) -> dict:
    """同步生成一版项目研究战略；失败也写入 error 行（占版本号）并抛 502。"""
    project = proj_svc.get_owned_project(db, user, project_id)
    cfg = agent._cfg(db, user.id)
    opts = agent.resolve_options(cfg, settings)
    missing = agent.missing_config_detail(cfg, opts)
    if missing:
        raise HTTPException(status_code=409, detail=missing)
    client = agent._build_client(settings, cfg, opts, transport)
    goals = _project_goals(db, project)
    messages, _ctx = build_strategy_messages(
        db, user, project, settings=settings, transport=transport, client=client, cfg=cfg, opts=opts
    )
    prompt_text = "\n\n".join(m["content"] for m in messages)
    started = time.perf_counter()
    response_text = ""
    strategy: dict = {}
    error = ""
    try:
        data, res, messages = agent._call_json(
            client,
            lambda limit: build_strategy_messages(
                db, user, project, limit, settings=settings, transport=transport,
                client=client, cfg=cfg, opts=opts,
            )[0],
            int(opts["context_tokens"]),
            temperature=float(opts["temperature"]),
            max_tokens=int(opts["max_output_tokens"]),
        )
        prompt_text = agent._prompt_text(messages)
        response_text = res["content"]
        strategy = normalize_strategy(data, project, goals)
    except LLMError as exc:
        error = exc.message[:400]
    latency_ms = int((time.perf_counter() - started) * 1000)
    version = int(
        db.scalar(select(func.max(ProjectStrategy.version)).where(ProjectStrategy.project_id == project.id)) or 0
    ) + 1
    row = ProjectStrategy(
        firm_id=project.firm_id,
        project_id=project.id,
        user_id=user.id,
        version=version,
        status="ok" if not error else "error",
        provider=agent.provider_name(cfg.base_url),
        base_url=cfg.base_url,
        model=cfg.model,
        error=error,
        result=strategy if not error else {},
        prompt=prompt_text[:20000],
        response=response_text[:20000],
        latency_ms=latency_ms,
    )
    db.add(row)
    db.add(
        AuditLog(
            firm_id=project.firm_id,
            user_id=user.id,
            action="project.strategy",
            detail={
                "project_id": project.id,
                "version": version,
                "ok": not error,
                "model": cfg.model,
                "latency_ms": latency_ms,
            },
        )
    )
    db.commit()
    db.refresh(row)
    bus.publish(project.firm_id, {"type": "project.strategy", "project_id": project.id})
    if error:
        raise HTTPException(status_code=502, detail=f"研究总监生成失败：{error}")
    return {"ok": True, "strategy": strategy_dto(row), "version": row.version}


STRATEGY_PATCH_FIELDS = ("summary", "diagnosis", "hypotheses", "goals", "next_steps")
STRATEGY_GOAL_PATCH_FIELDS = ("assessment", "focus", "ideas", "avoid", "next_steps")


def _patch_goal_id(value) -> int | None:
    """解析 goal_id：仅接受正整数或纯数字字符串，拒绝 bool 与其它类型。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str) and value.strip().isdigit():
        gid = int(value.strip())
        return gid if gid > 0 else None
    return None


def merge_strategy_patch(db: Session, project: Project, patch: dict, goals) -> dict:
    """以最新 ok 战略为基线合并 patch，再交给 normalize_strategy 规范化。

    patch 顶层可选字段 summary / diagnosis / hypotheses / goals / next_steps，未提供的沿用最新战略。
    goals 中每个条目按 assessment / focus / ideas / avoid / next_steps 字段合并：
    patch 中出现的字段覆盖（ideas 整体替换该目标的候选思路），未出现的沿用旧值；
    最新战略中未被提及的目标保持原顺序保留，新目标追加在后。
    """
    if not isinstance(patch, dict):
        raise ValueError("战略内容必须是 JSON 对象")
    unknown = set(patch) - set(STRATEGY_PATCH_FIELDS)
    if unknown:
        raise ValueError("未知字段：" + "、".join(sorted(str(k) for k in unknown)))
    for field in ("hypotheses", "next_steps"):
        if field in patch and not isinstance(patch[field], list):
            raise ValueError(f"{field} 必须是数组")
    known_ids = {int(getattr(g, "id", g)) for g in (goals or [])}
    row = latest_ok_strategy(db, project.id)
    base = row.result if row is not None and isinstance(row.result, dict) else {}
    base_goals: list[dict] = []
    merged_by_id: dict[int, dict] = {}
    for item in base.get("goals") or []:
        if not isinstance(item, dict):
            continue
        gid = _patch_goal_id(item.get("goal_id"))
        if gid is None or gid in merged_by_id:
            continue
        entry = dict(item)
        entry["goal_id"] = gid
        base_goals.append(entry)
        merged_by_id[gid] = entry
    if "goals" in patch:
        raw_goals = patch["goals"]
        if not isinstance(raw_goals, list):
            raise ValueError("goals 必须是数组")
        seen: set[int] = set()
        for item in raw_goals:
            if not isinstance(item, dict):
                raise ValueError("goals 的每一项必须是对象")
            extra = set(item) - {"goal_id", *STRATEGY_GOAL_PATCH_FIELDS}
            if extra:
                raise ValueError("目标条目含未知字段：" + "、".join(sorted(str(k) for k in extra)))
            gid = _patch_goal_id(item.get("goal_id"))
            if gid is None:
                raise ValueError("goal_id 必须为正整数")
            if gid not in known_ids:
                raise ValueError(f"目标 {gid} 不属于当前项目")
            if gid in seen:
                raise ValueError(f"目标 {gid} 在 goals 中重复出现")
            seen.add(gid)
            entry = merged_by_id.get(gid)
            if entry is None:
                entry = {"goal_id": gid}
                base_goals.append(entry)
                merged_by_id[gid] = entry
            for field in STRATEGY_GOAL_PATCH_FIELDS:
                if field not in item:
                    continue
                value = item[field]
                if field in ("ideas", "avoid", "next_steps"):
                    if not isinstance(value, list):
                        raise ValueError(f"{field} 必须是数组")
                    entry[field] = list(value)
                else:
                    entry[field] = value
    merged = {
        "summary": patch["summary"] if "summary" in patch else base.get("summary", ""),
        "diagnosis": patch["diagnosis"] if "diagnosis" in patch else base.get("diagnosis", ""),
        "hypotheses": patch["hypotheses"] if "hypotheses" in patch else base.get("hypotheses", []),
        "goals": base_goals,
        "next_steps": patch["next_steps"] if "next_steps" in patch else base.get("next_steps", []),
    }
    return normalize_strategy(merged, project, goals)


def write_strategy_version(
    db: Session,
    user: User,
    project: Project,
    patch: dict,
    *,
    source: str = "director_chat",
    provider: str = "",
    base_url: str = "",
    model: str = "",
) -> ProjectStrategy:
    """把 patch 合并进最新战略并写入新版本（status=ok）。

    失败时（ValueError / LLMError）不写任何行，rollback 由调用方处理。
    """
    goals = _project_goals(db, project)
    strategy = merge_strategy_patch(db, project, patch, goals)
    version = int(
        db.scalar(select(func.max(ProjectStrategy.version)).where(ProjectStrategy.project_id == project.id)) or 0
    ) + 1
    row = ProjectStrategy(
        firm_id=project.firm_id,
        project_id=project.id,
        user_id=user.id,
        version=version,
        status="ok",
        provider=provider,
        base_url=base_url,
        model=model,
        error="",
        result=strategy,
        prompt="",
        response=json.dumps(patch, ensure_ascii=False, default=str)[:20000],
        latency_ms=0,
    )
    db.add(row)
    db.add(
        AuditLog(
            firm_id=project.firm_id,
            user_id=user.id,
            action="project.strategy",
            detail={
                "project_id": project.id,
                "version": version,
                "ok": True,
                "model": model,
                "source": source,
            },
        )
    )
    db.commit()
    db.refresh(row)
    bus.publish(project.firm_id, {"type": "project.strategy", "project_id": project.id})
    return row


_strategy_jobs: dict[int, dict] = {}
_strategy_jobs_lock = threading.Lock()
STRATEGY_JOB_KEEP_SECONDS = 900.0


def strategy_job_status(project_id: int) -> dict:
    """研究总监战略异步任务状态：running / elapsed / error。"""
    with _strategy_jobs_lock:
        job = dict(_strategy_jobs.get(project_id) or {})
    if not job:
        return {"running": False, "started_at": None, "elapsed_seconds": 0, "error": "", "finished": False}
    running = not job.get("done")
    started = float(job.get("started_at") or 0.0)
    seconds = (time.time() - started) if running else float(job.get("duration") or 0.0)
    return {
        "running": running,
        "started_at": started or None,
        "elapsed_seconds": int(max(0.0, seconds)),
        "error": job.get("error") or "",
        "finished": bool(job.get("done")),
    }


def start_strategy_async(app_state, user: User, project_id: int, settings, *, transport=None) -> dict:
    """异步生成项目研究战略：同步校验属主与配置后立即返回，后台线程调用模型。

    同一项目已有任务在跑时直接复用（already=True），避免重复点击造成并发调用。
    """
    with app_state.session_factory() as db:
        project = proj_svc.get_owned_project(db, user, project_id)
        cfg = agent._cfg(db, user.id)
        opts = agent.resolve_options(cfg, settings)
        missing = agent.missing_config_detail(cfg, opts)
        if missing:
            raise HTTPException(status_code=409, detail=missing)
        firm_id = project.firm_id
        user_id = user.id

    with _strategy_jobs_lock:
        job = _strategy_jobs.get(project_id)
        if job and not job.get("done"):
            started = float(job.get("started_at") or 0.0)
            return {
                "running": True,
                "already": True,
                "started_at": started,
                "elapsed_seconds": int(max(0.0, time.time() - started)),
                "error": job.get("error") or "",
                "finished": False,
            }
        job = {"started_at": time.time(), "done": False, "error": "", "duration": 0.0}
        _strategy_jobs[project_id] = job

    def worker() -> None:
        started = time.time()
        error = ""
        try:
            with app_state.session_factory() as db2:
                u = db2.get(User, user_id)
                generate_strategy(db2, u, project_id, settings, transport=transport)
        except HTTPException as exc:
            error = str(exc.detail)
        except Exception as exc:  # noqa: BLE001
            error = f"内部错误：{exc}"
        finally:
            job["done"] = True
            job["error"] = error[:400]
            job["duration"] = time.time() - started
            bus.publish(firm_id, {"type": "project.strategy", "project_id": project_id})
            cutoff = time.time() - STRATEGY_JOB_KEEP_SECONDS
            with _strategy_jobs_lock:
                for pid, item in list(_strategy_jobs.items()):
                    if item.get("done") and float(item.get("started_at") or 0.0) < cutoff:
                        _strategy_jobs.pop(pid, None)

    threading.Thread(target=worker, name=f"orbit-strategy-{project_id}", daemon=True).start()
    return {"running": True, "already": False, **strategy_job_status(project_id)}

def latest_ok_strategy(db: Session, project_id: int) -> ProjectStrategy | None:
    return db.scalar(
        select(ProjectStrategy)
        .where(ProjectStrategy.project_id == project_id, ProjectStrategy.status == "ok")
        .order_by(ProjectStrategy.id.desc())
        .limit(1)
    )


def strategy_dto(row: ProjectStrategy) -> dict:
    res = row.result if isinstance(row.result, dict) else {}
    return {
        "id": row.id,
        "project_id": row.project_id,
        "version": row.version,
        "status": row.status,
        "provider": row.provider,
        "model": row.model,
        "summary": res.get("summary") or "",
        "diagnosis": res.get("diagnosis") or "",
        "hypotheses": res.get("hypotheses") or [],
        "goals": res.get("goals") or [],
        "next_steps": res.get("next_steps") or [],
        "error": row.error or "",
        "latency_ms": row.latency_ms or 0,
        "created_at": local_str(row.created_at) or "",
    }


def strategy_for_goal(db: Session, goal_id: int) -> dict | None:
    """取目标所属项目最新 ok 战略中与该目标相关的部分；无战略返回 None。"""
    goal = db.get(Goal, goal_id)
    if goal is None:
        return None
    row = latest_ok_strategy(db, goal.project_id)
    if row is None:
        return None
    res = row.result if isinstance(row.result, dict) else {}
    goal_entry = None
    for item in res.get("goals") or []:
        if isinstance(item, dict) and item.get("goal_id") == goal_id:
            goal_entry = item
            break
    return {
        "version": row.version,
        "model": row.model,
        "created_at": local_str(row.created_at) or "",
        "summary": res.get("summary") or "",
        "diagnosis": res.get("diagnosis") or "",
        "hypotheses": res.get("hypotheses") or [],
        "goal": goal_entry,
        "next_steps": res.get("next_steps") or [],
    }


def project_strategy_overview(db: Session, user: User, project_id: int) -> dict:
    """项目研究战略总览：最新 ok、最近一次运行（含 error）、最近 5 次历史、各目标停滞统计与后台任务状态。"""
    project = proj_svc.get_project_or_404(db, user, project_id)
    goals = _project_goals(db, project)
    latest = latest_ok_strategy(db, project.id)
    rows = db.scalars(
        select(ProjectStrategy)
        .where(ProjectStrategy.project_id == project.id)
        .order_by(ProjectStrategy.id.desc())
        .limit(5)
    ).all()
    last = rows[0] if rows else None
    history = []
    for row in rows:
        dto = strategy_dto(row)
        dto["summary"] = str(dto.get("summary") or "")[:200]
        for key in ("diagnosis", "hypotheses", "goals", "next_steps"):
            dto.pop(key, None)
        history.append(dto)
    return {
        "latest": strategy_dto(latest) if latest is not None else None,
        "last_run": strategy_dto(last) if last is not None else None,
        "history": history,
        "stagnation": {g.id: stagnation_stats(db, g) for g in goals},
        "job": strategy_job_status(project.id),
    }