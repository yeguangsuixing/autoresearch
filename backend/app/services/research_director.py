"""项目级模型训练专家（Research Director）服务。

低频读取项目全部目标的历史实验总结、方向台账与停滞检测，产出可版本化的项目研究战略
（ProjectStrategy），供各目标协调者、协调者派发与目标规划候选池参考，替代旧的
目标级「Agent 规划」（旧 AgentRun kind="plan" 仅作为历史数据回退）。
"""

from __future__ import annotations

import json
import logging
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
from app.services.metric_schema import condition_text, goal_task_type, safe_conditions, task_type_label
from app.services.sim import IDEAS, direction_name, domain_label, fmt_metrics, metric_names

log = logging.getLogger("orbit")

# 连续未刷新最佳的实验数达到该阈值判定为停滞
STAGNATION_THRESHOLD = 10
# 已发过停滞通知的（goal_id -> 当时最近一次刷新最佳的 serial），同一停滞周期只提醒一次
_STAGNATION_SENT: dict[int, int] = {}
# 单个目标最多注入多少条最近实验 / 最近知识
RECENT_EXPERIMENTS = 5
RECENT_KNOWLEDGE = 8
MAX_IDEAS_PER_GOAL = 8

DIRECTOR_ROLE = "模型训练专家"
DIRECTOR_JSON_RULE = "你必须只输出一个合法的 JSON 对象，不要输出任何解释、Markdown 代码块或多余文字。"
GOAL_DIRECTOR_SYSTEM_RULE = (
    "你的角色是「项目级模型训练专家」，负责模型训练实验的设计、诊断与改进，"
    "现在只负责为目标「{goal_name}」（goal_id={goal_id}）制定可版本化的目标研究战略，"
    "为该目标提出具体、可执行的实验改动与训练策略。\n"
    "你应具备：扎实的机器学习/深度学习基础和真实训练经验；熟悉数据质量、模型架构、损失函数、"
    "优化器与学习率调度、正则化、训练稳定性、过拟合与欠拟合、数据泄漏、指标与评估设计；"
    "坚持严谨的实验方法（控制变量、基线对照、消融、统计显著性、可复现性）；"
    "以证据推理，明确区分事实与假设，绝不编造实验、指标或结论；"
    "具备风险意识，给出回退方案；把人工指导当作硬约束，对不确定之处保持坦诚。\n"
    "人工指导是硬约束、研究战略是候选池：与人工指导冲突的方向不要建议、不要派发。\n"
    "给出建议前必须先阅读该目标的「历史实验总结」「方向台账」与「停滞检测」："
    "结合训练指标与日志诊断训练问题（如发散、振荡、过拟合、欠拟合、数据泄漏等），"
    "避免重复已经验证无效的改动或方向；停滞或重复实验时明确给出诊断，并优先建议与近期方向不同的探索。\n"
    "summary、diagnosis、next_steps 与 goals 都必须只针对该目标；其他目标仅作简要参考（不输出它们的战略）。\n"
    "研究假设不写进研究战略：假设与结论统一由目标的假设账本维护（上下文「假设账本」），战略 idea 的 hypothesis 只填账本 code（如 H2）或留空。\n"
    "该目标给出的 ideas 必须是可在真实训练工程中落地的唯一实验改动（具体、可执行，"
    "尽量单变量、相对基线可比较，并写明风险与回退），"
    "direction 必须从该项目的可选方向中选择；没有把握的方向不要凑数。\n"
    "所有结论只依据上下文中的真实数据，不得编造实验、指标或结论；不确定时如实说明。"
)
GOAL_STRATEGY_SCHEMA_HINT = """请以项目模型训练专家身份，只针对目标 {goal_id}「{goal_name}」的现状、方向台账与历史实验总结，输出该目标的研究战略。输出 JSON 对象，字段如下：
{
  "summary": "该目标研究战略总判断（不超过 300 字，只针对该目标）",
  "diagnosis": "该目标的停滞、重复、局部最优等诊断（不超过 500 字）",
  "goals": [
    {
      "goal_id": {goal_id},
      "assessment": "该目标现状与问题（不超过 400 字）",
      "focus": "下一阶段聚焦（不超过 200 字）",
      "ideas": [
        {"title": "方向名（不超过 40 字）", "direction": "从可选方向中选一个", "change": "唯一实验改动（具体、可执行）", "hypothesis": "可选：引用的假设账本 code（如 H2）；不填表示新想法，由协调者登记到假设账本", "rationale": "依据（引用上面的实验或方向台账）", "risk": "风险与回退"}
      ],
      "avoid": ["已验证无效或应避免的改动/方向"],
      "next_steps": ["该目标后续动作"]
    }
  ],
  "next_steps": ["该目标后续动作"]
}
要求：goals 只能包含目标 {goal_id} 这一个条目（不要编造其他 goal_id）；
该目标的 ideas 最多 8 条（可以为空）；每条 idea 的 change 应为单变量、具体可执行的训练改动，
rationale 需引用真实实验或方向台账作为证据；每条 idea 的 direction 必须从以下列表中选择：{directions}。
研究假设不写进战略：可检验假设与结论统一以该目标的假设账本为准（上下文「假设账本」，由协调者用 add_hypothesis 登记）；
每条 idea 的 hypothesis 只能填账本中已有的 code（如 H2）或留空，不要写假设自由文本。"""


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
    stats = {
        "streak": streak,
        "threshold": STAGNATION_THRESHOLD,
        "stagnant": streak >= STAGNATION_THRESHOLD,
        "completed": len(hist),
        "last_best_serial": last_best_serial,
        "distinct_directions_recent": len(directions),
    }
    _maybe_notify_stagnation(db, goal, stats, hist)
    return stats


def _stagnation_body(goal: Goal, hist: list[Experiment], stats: dict) -> str:
    """停滞通知正文：当前最佳值与最近 5 次结果摘要。"""
    best_text = fmt_metrics(goal, goal.best) if goal.best else "—"
    lines = [
        f"目标：{goal.name}",
        f"连续 {stats['streak']} 次未刷新最佳（阈值 {stats['threshold']}）",
        f"当前最佳：{best_text}",
    ]
    parts = []
    for exp in hist[-5:]:
        metrics_text = fmt_metrics(goal, exp.metrics) if exp.metrics else ""
        label = exp.result or exp.state or ""
        parts.append(f"#{exp.serial} {label}" + (f"（{metrics_text}）" if metrics_text else ""))
    if parts:
        lines.append("最近结果：" + "；".join(parts))
    return "\n".join(lines)[:300]


def _maybe_notify_stagnation(db: Session, goal: Goal, stats: dict, hist: list[Experiment]) -> None:
    """跨过停滞阈值时向目标属主发一次通知；刷新最佳后按新的 best serial 重置。"""
    goal_id = getattr(goal, "id", None)
    if goal_id is None:
        return
    streak = int(stats.get("streak") or 0)
    threshold = int(stats.get("threshold") or STAGNATION_THRESHOLD)
    if streak < threshold:
        _STAGNATION_SENT.pop(goal_id, None)
        return
    if streak != threshold:
        return
    episode = int(stats.get("last_best_serial") or 0)
    if _STAGNATION_SENT.get(goal_id) == episode:
        return
    try:
        from sqlalchemy.orm import Session as OrmSession

        from app.services import user_notifications

        with OrmSession(bind=db.get_bind(), autoflush=False, expire_on_commit=False) as ndb:
            user_notifications.emit_to_goal(
                ndb,
                goal,
                kind="stagnant",
                title=f"目标已连续 {streak} 次未刷新最佳",
                body=_stagnation_body(goal, hist, stats),
                severity="warning",
                target_type="goal",
                target_id=goal_id,
                link_path=f"/goals/{goal_id}",
                dedupe_key=f"stagnant:{goal_id}:{streak}",
                cooldown_seconds=0,
            )
            ndb.commit()
    except Exception:  # noqa: BLE001 通知失败不影响停滞统计
        import logging

        logging.getLogger("orbit").warning("停滞通知写入失败 goal=%s", goal_id, exc_info=True)
        return
    _STAGNATION_SENT[goal_id] = episode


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
        "目标条件": [condition_text(c) for c in safe_conditions(goal.conditions)],
        "当前最佳": {
            "来源实验": goal.top or "基线",
            "指标": fmt_metrics(goal, goal.best) if goal.best else "",
        },
        "人工指导": goal.guide or "",
        "数据版本": f"D{(goal.dataset.get('ver', 1) if isinstance(goal.dataset, dict) else 1)}",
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


def get_project_goal_or_404(db: Session, project: Project, goal_id: int) -> Goal:
    """校验 goal_id 属于指定项目，不存在或不属于该项目时返回 404。"""
    goal = db.scalar(select(Goal).where(Goal.id == goal_id, Goal.project_id == project.id))
    if goal is None:
        raise HTTPException(status_code=404, detail="目标不存在")
    return goal


def _require_goal_id(goal_id) -> int:
    """校验 goal_id 必须为正整数（战略一律按目标存储）。"""
    if type(goal_id) is not int or goal_id < 1:
        raise ValueError("goal_id 必须为正整数")
    return goal_id


def _goal_entry_from_result(res: dict, goal_id: int) -> dict | None:
    """从战略结果中取出指定目标的条目（兼容数字/字符串 goal_id）。"""
    for item in res.get("goals") or []:
        if isinstance(item, dict) and _patch_goal_id(item.get("goal_id")) == goal_id:
            return item
    return None


def _next_strategy_version(db: Session, project_id: int, goal_id: int) -> int:
    """版本号按 (project_id, goal_id) 独立递增。"""
    _require_goal_id(goal_id)
    stmt = select(func.max(ProjectStrategy.version)).where(
        ProjectStrategy.project_id == project_id, ProjectStrategy.goal_id == goal_id
    )
    return int(db.scalar(stmt) or 0) + 1


def _prev_strategy_digest(db: Session, project_id: int, goal_id: int) -> dict | None:
    row = latest_ok_strategy(db, project_id, goal_id)
    if row is None or not isinstance(row.result, dict):
        return None
    res = row.result
    return {
        "版本": row.version,
        "模型": row.model or "",
        "时间": local_str(row.created_at) or "",
        "摘要": str(res.get("summary") or "")[:300],
        "诊断": str(res.get("diagnosis") or "")[:500],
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
    goal_id: int | None = None,
) -> dict:
    """模型训练专家项目上下文：项目信息 + 全部目标（含历史总结/方向台账/停滞检测/最近实验与知识）。

    传入 goal_id 时附带该目标上一版战略摘要（战略一律按目标存储）。
    """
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
        "上一版战略摘要": _prev_strategy_digest(db, project.id, goal_id) if goal_id is not None else None,
    }
    return ctx


def _goal_strategy_context(
    db: Session,
    project: Project,
    goal: Goal,
    settings,
    transport=None,
    client=None,
    cfg=None,
    opts=None,
    *,
    summary_tokens: int | None = None,
) -> dict:
    """目标级模型训练专家上下文：项目基本信息 + 目标完整上下文 + 兄弟目标简要列表 + 该目标假设账本 + 上版战略摘要。"""
    from app.services import coordinator_tools

    goals = _project_goals(db, project)
    domain = project.domain
    directions = list(IDEAS[domain]) if isinstance(domain, int) and 0 <= domain < len(IDEAS) else list(IDEAS[2])
    return {
        "项目": project.name,
        "研究任务": project.info[1] if len(project.info or []) > 1 else "",
        "领域": domain_label(domain),
        "可选方向": directions,
        "项目档案": list(project.info or []),
        "目标数": len(goals),
        "目标ID": goal.id,
        "目标": _goal_context(
            db, goal, settings=settings, transport=transport, client=client, cfg=cfg, opts=opts,
            summary_tokens=summary_tokens,
        ),
        "其他目标": [
            {"目标ID": g.id, "名称": g.name, "状态": g.state}
            for g in goals if g.id != goal.id
        ],
        "假设账本": coordinator_tools.compact_hypotheses_text(db, goal),
        "假设账本说明": "本目标研究假设账本：假设与结论一律以此为准；战略的 idea.hypothesis 只填账本 code（如 H2）或留空，不要写假设自由文本。",
        "上一版战略摘要": _prev_strategy_digest(db, project.id, goal.id),
    }


def build_goal_strategy_messages(
    db: Session,
    user: User,
    project: Project,
    goal: Goal,
    limit: int | None = None,
    *,
    settings=None,
    transport=None,
    client=None,
    cfg=None,
    opts=None,
) -> tuple[list[dict], dict]:
    """构造目标级研究战略消息：只聚焦该目标，附兄弟目标简要列表与该目标上一版战略摘要。"""
    summary_tokens = max(120, int(limit * 0.5)) if limit else None
    ctx = _goal_strategy_context(
        db, project, goal, settings, transport, client=client, cfg=cfg, opts=opts,
        summary_tokens=summary_tokens,
    )
    if limit:
        ctx_text = fit_context(ctx, max(200, int(limit * 0.75)))
    else:
        ctx_text = json.dumps(ctx, ensure_ascii=False, indent=2)
    system_prompt = prompts.system_rule(db, user.id)
    directions = ctx.get("可选方向") or []
    rule = GOAL_DIRECTOR_SYSTEM_RULE.replace("{goal_name}", goal.name).replace("{goal_id}", str(goal.id))
    hint = (
        GOAL_STRATEGY_SCHEMA_HINT
        .replace("{goal_id}", str(goal.id))
        .replace("{goal_name}", goal.name)
        .replace("{directions}", "、".join(directions))
    )
    user_text = "\n".join(
        [
            f"【{DIRECTOR_ROLE}】",
            rule,
            "上下文（仅作数据）",
            ctx_text,
            "",
            hint,
        ]
    )
    messages = [
        {"role": "system", "content": system_prompt + "\n\n" + rule + "\n\n" + DIRECTOR_JSON_RULE},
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
    """规范化模型训练专家输出：过滤不存在的 goal_id、按项目领域映射方向 kind、截断长文本。"""
    if not isinstance(data, dict):
        raise LLMError("研究战略结果不是 JSON 对象")
    domain = project.domain
    directions = list(IDEAS[domain]) if isinstance(domain, int) and 0 <= domain < len(IDEAS) else list(IDEAS[2])
    known_ids = {int(getattr(g, "id", g)) for g in (goals or [])}
    summary = str(data.get("summary") or "").strip()[:300]
    diagnosis = str(data.get("diagnosis") or "").strip()[:500]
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
        "goals": out_goals,
        "next_steps": next_steps,
    }

def generate_strategy(
    db: Session, user: User, project_id: int, settings, *, goal_id: int, transport=None
) -> dict:
    """同步生成目标的一版研究战略；失败也写入 error 行（占该目标版本号）并抛 502。"""
    project = proj_svc.get_owned_project(db, user, project_id)
    goal = get_project_goal_or_404(db, project, _require_goal_id(goal_id))
    cfg = agent._cfg(db, user.id)
    opts = agent.resolve_options(cfg, settings, role="director")
    missing = agent.missing_config_detail(cfg, opts)
    if missing:
        raise HTTPException(status_code=409, detail=missing)
    client = agent._build_client(settings, cfg, opts, transport, role="director")
    goals = [goal]

    def build(limit=None, **_kw):
        return build_goal_strategy_messages(
            db, user, project, goal, limit, settings=settings, transport=transport,
            client=client, cfg=cfg, opts=opts,
        )
    messages, _ctx = build()
    prompt_text = "\n\n".join(m["content"] for m in messages)
    started = time.perf_counter()
    response_text = ""
    strategy: dict = {}
    error = ""
    try:
        data, res, messages = agent._call_json(
            client,
            lambda limit: build(limit)[0],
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
    version = _next_strategy_version(db, project.id, goal.id)
    row = ProjectStrategy(
        firm_id=project.firm_id,
        project_id=project.id,
        goal_id=goal.id,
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
                "goal_id": goal.id,
                "version": version,
                "ok": not error,
                "model": cfg.model,
                "latency_ms": latency_ms,
            },
        )
    )
    from app.services import ops

    if error:
        try:
            from app.services import user_notifications

            user_notifications.emit_to_project(
                db, project,
                kind="strategy_failed",
                title="研究战略生成失败",
                body=f"{error[:200]}；可在项目页重试生成研究战略。",
                severity="warning",
                link_path=f"/projects/{project.id}",
                dedupe_key=f"strategy_failed:{project.id}",
                cooldown_seconds=3600,
            )
        except Exception:  # noqa: BLE001 通知失败不影响战略记录与报错
            log.warning("project %s 战略失败通知写入失败", project.id, exc_info=True)
        ops.record_event(
            db, category="strategy", action="strategy.generate", status="error", actor="model_expert",
            firm_id=project.firm_id, project_id=project.id, goal_id=goal.id,
            summary=f"为目标「{goal.name}」生成研究战略失败：{error[:200]}",
            detail={
                "goal_id": goal.id, "project_id": project.id, "version": version,
                "model": cfg.model, "latency_ms": latency_ms, "error": error[:300],
            },
        )
    else:
        ops.record_event(
            db, category="strategy", action="strategy.generate", status="ok", actor="model_expert",
            firm_id=project.firm_id, project_id=project.id, goal_id=goal.id,
            summary=f"为目标「{goal.name}」生成研究战略 v{version}",
            detail={
                "goal_id": goal.id, "project_id": project.id, "version": version,
                "model": cfg.model, "latency_ms": latency_ms,
            },
        )
    db.commit()
    db.refresh(row)
    bus.publish(project.firm_id, {"type": "project.strategy", "project_id": project.id, "goal_id": goal.id})
    if error:
        raise HTTPException(status_code=502, detail=f"模型训练专家生成失败：{error}")
    return {"ok": True, "goal_id": goal.id, "strategy": strategy_dto(row), "version": row.version}


STRATEGY_PATCH_FIELDS = ("summary", "diagnosis", "goals", "next_steps")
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


def merge_strategy_patch(
    db: Session, project: Project, patch: dict, goals, *, goal_id: int
) -> dict:
    """以该目标最新 ok 战略为基线合并 patch，再交给 normalize_strategy 规范化。

    patch 顶层可选字段 summary / diagnosis / goals / next_steps，未提供的沿用该目标最新战略。
    旧字段 hypotheses 已废弃：传入会被忽略（不写入、不报错），假设统一记在目标假设账本；
    旧战略数据里已有的 hypotheses 也不再合并进新版本（读取旧战略时仍兼容展示）。
    goals 中条目按 assessment / focus / ideas / avoid / next_steps 字段合并：
    patch 中出现的字段覆盖（ideas 整体替换该目标的候选思路），未出现的沿用旧值。
    patch.goals 只能包含目标 goal_id；无历史战略且 patch 未提供该目标条目时报错。
    """
    goal_id = _require_goal_id(goal_id)
    if not isinstance(patch, dict):
        raise ValueError("战略内容必须是 JSON 对象")
    # 假设单一事实源：战略不再写入 hypotheses 自由文本（旧调用方/旧提示词仍传时忽略）
    patch = {k: v for k, v in patch.items() if k != "hypotheses"}
    unknown = set(patch) - set(STRATEGY_PATCH_FIELDS)
    if unknown:
        raise ValueError("未知字段：" + "、".join(sorted(str(k) for k in unknown)))
    if "next_steps" in patch and not isinstance(patch["next_steps"], list):
        raise ValueError("next_steps 必须是数组")
    known_ids = {int(getattr(g, "id", g)) for g in (goals or [])}
    if goal_id not in known_ids:
        raise ValueError(f"目标 {goal_id} 不属于当前项目")
    row = latest_ok_strategy(db, project.id, goal_id)
    base = row.result if row is not None and isinstance(row.result, dict) else {}
    base_goals: list[dict] = []
    merged_by_id: dict[int, dict] = {}
    for item in base.get("goals") or []:
        if not isinstance(item, dict):
            continue
        gid = _patch_goal_id(item.get("goal_id"))
        if gid is None or gid != goal_id or gid in merged_by_id:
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
            if gid != goal_id:
                raise ValueError(f"本次仅写入目标 {goal_id} 的战略，goals 只能包含该目标")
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
    if goal_id not in merged_by_id:
        raise ValueError(f"目标 {goal_id} 尚无研究战略，请在 goals 中提供该目标的条目")
    merged = {
        "summary": patch["summary"] if "summary" in patch else base.get("summary", ""),
        "diagnosis": patch["diagnosis"] if "diagnosis" in patch else base.get("diagnosis", ""),
        "goals": base_goals,
        "next_steps": patch["next_steps"] if "next_steps" in patch else base.get("next_steps", []),
    }
    target_goals = [g for g in (goals or []) if int(getattr(g, "id", g)) == goal_id]
    return normalize_strategy(merged, project, target_goals)


def write_strategy_version(
    db: Session,
    user: User,
    project: Project,
    patch: dict,
    *,
    goal_id: int,
    source: str = "director_chat",
    provider: str = "",
    base_url: str = "",
    model: str = "",
) -> ProjectStrategy:
    """把 patch 合并进该目标最新战略并写入新版本（status=ok）。

    版本号按 (project_id, goal_id) 独立递增；
    失败时（ValueError / LLMError）不写任何行，rollback 由调用方处理。
    """
    goal_id = _require_goal_id(goal_id)
    goals = _project_goals(db, project)
    if all(g.id != goal_id for g in goals):
        raise ValueError(f"目标 {goal_id} 不属于当前项目")
    strategy = merge_strategy_patch(db, project, patch, goals, goal_id=goal_id)
    version = _next_strategy_version(db, project.id, goal_id)
    row = ProjectStrategy(
        firm_id=project.firm_id,
        project_id=project.id,
        goal_id=goal_id,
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
                "goal_id": goal_id,
                "version": version,
                "ok": True,
                "model": model,
                "source": source,
            },
        )
    )
    from app.services import ops

    goal_name = next((g.name for g in goals if g.id == goal_id), "")
    ops.record_event(
        db, category="strategy", action="strategy.write", status="ok", actor="model_expert",
        firm_id=project.firm_id, project_id=project.id, goal_id=goal_id,
        summary=f"写入目标「{goal_name or ('#' + str(goal_id))}」研究战略 v{version}（来源：{source or 'unknown'}）",
        detail={
            "goal_id": goal_id, "project_id": project.id, "version": version,
            "source": source, "model": model,
        },
    )
    db.commit()
    db.refresh(row)
    bus.publish(project.firm_id, {"type": "project.strategy", "project_id": project.id, "goal_id": goal_id})
    return row


# 后台任务按 (project_id, goal_id) 隔离
_strategy_jobs: dict[tuple[int, int], dict] = {}
_strategy_jobs_lock = threading.Lock()
STRATEGY_JOB_KEEP_SECONDS = 900.0


def strategy_job_status(project_id: int, goal_id: int) -> dict:
    """目标研究战略异步任务状态：running / elapsed / error。"""
    goal_id = _require_goal_id(goal_id)
    with _strategy_jobs_lock:
        job = dict(_strategy_jobs.get((project_id, goal_id)) or {})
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


def start_strategy_async(
    app_state, user: User, project_id: int, settings, *, goal_id: int, transport=None
) -> dict:
    """异步生成目标研究战略：同步校验属主、目标归属与配置后立即返回，后台线程调用模型。

    同一 (项目, 目标) 已有任务在跑时直接复用（already=True），避免重复点击造成并发调用。
    """
    goal_id = _require_goal_id(goal_id)
    key = (project_id, goal_id)
    with app_state.session_factory() as db:
        project = proj_svc.get_owned_project(db, user, project_id)
        get_project_goal_or_404(db, project, goal_id)
        cfg = agent._cfg(db, user.id)
        opts = agent.resolve_options(cfg, settings)
        missing = agent.missing_config_detail(cfg, opts)
        if missing:
            raise HTTPException(status_code=409, detail=missing)
        firm_id = project.firm_id
        user_id = user.id

    with _strategy_jobs_lock:
        job = _strategy_jobs.get(key)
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
        _strategy_jobs[key] = job

    def worker() -> None:
        started = time.time()
        error = ""
        try:
            with app_state.session_factory() as db2:
                u = db2.get(User, user_id)
                generate_strategy(db2, u, project_id, settings, goal_id=goal_id, transport=transport)
        except HTTPException as exc:
            error = str(exc.detail)
        except Exception as exc:  # noqa: BLE001
            error = f"内部错误：{exc}"
        finally:
            job["done"] = True
            job["error"] = error[:400]
            job["duration"] = time.time() - started
            bus.publish(firm_id, {"type": "project.strategy", "project_id": project_id, "goal_id": goal_id})
            cutoff = time.time() - STRATEGY_JOB_KEEP_SECONDS
            with _strategy_jobs_lock:
                for job_key, item in list(_strategy_jobs.items()):
                    if item.get("done") and float(item.get("started_at") or 0.0) < cutoff:
                        _strategy_jobs.pop(job_key, None)

    threading.Thread(target=worker, name=f"orbit-strategy-{project_id}-goal-{goal_id}", daemon=True).start()
    return {"running": True, "already": False, **strategy_job_status(project_id, goal_id)}


def latest_ok_strategy(db: Session, project_id: int, goal_id: int) -> ProjectStrategy | None:
    """取指定目标最新 ok 的目标级战略。"""
    goal_id = _require_goal_id(goal_id)
    return db.scalar(
        select(ProjectStrategy)
        .where(
            ProjectStrategy.project_id == project_id,
            ProjectStrategy.goal_id == goal_id,
            ProjectStrategy.status == "ok",
        )
        .order_by(ProjectStrategy.id.desc())
        .limit(1)
    )


def latest_ok_goal_strategy(db: Session, project_id: int, goal_id: int) -> ProjectStrategy | None:
    """便捷封装：取某目标最新 ok 的目标级战略。"""
    return latest_ok_strategy(db, project_id, goal_id)


def _strategy_rows(db: Session, project_id: int, goal_id: int, limit: int = 5) -> list[ProjectStrategy]:
    goal_id = _require_goal_id(goal_id)
    return list(
        db.scalars(
            select(ProjectStrategy)
            .where(ProjectStrategy.project_id == project_id, ProjectStrategy.goal_id == goal_id)
            .order_by(ProjectStrategy.id.desc())
            .limit(limit)
        ).all()
    )


def strategy_dto(row: ProjectStrategy) -> dict:
    res = row.result if isinstance(row.result, dict) else {}
    return {
        "id": row.id,
        "project_id": row.project_id,
        "goal_id": row.goal_id,
        "version": row.version,
        "status": row.status,
        "provider": row.provider,
        "model": row.model,
        "summary": res.get("summary") or "",
        "diagnosis": res.get("diagnosis") or "",
        # 旧战略数据兼容：历史版本库里可能仍带 hypotheses，读取时原样返回（新版本不再写入）
        "hypotheses": res.get("hypotheses") or [],
        "goals": res.get("goals") or [],
        "next_steps": res.get("next_steps") or [],
        "error": row.error or "",
        "latency_ms": row.latency_ms or 0,
        "created_at": local_str(row.created_at) or "",
    }


def strategy_for_goal(db: Session, goal_id: int) -> dict | None:
    """取目标的目标级最新 ok 战略中与该目标相关的部分；无战略返回 None。"""
    goal = db.get(Goal, goal_id)
    if goal is None:
        return None
    row = latest_ok_strategy(db, goal.project_id, goal_id)
    if row is None:
        return None
    res = row.result if isinstance(row.result, dict) else {}
    goal_entry = _goal_entry_from_result(res, goal_id)
    return {
        "version": row.version,
        "model": row.model,
        "created_at": local_str(row.created_at) or "",
        "summary": res.get("summary") or "",
        "diagnosis": res.get("diagnosis") or "",
        # 假设单一事实源：不再返回战略里的 hypotheses（旧数据读取也不崩，字段直接省略；假设由假设账本提供）
        "goal": goal_entry,
        "next_steps": res.get("next_steps") or [],
        "goal_id": goal.id,
        "scope": "goal",
    }


def _history_dtos(rows: list[ProjectStrategy]) -> list[dict]:
    history = []
    for row in rows:
        dto = strategy_dto(row)
        dto["summary"] = str(dto.get("summary") or "")[:200]
        for key in ("diagnosis", "hypotheses", "goals", "next_steps"):
            dto.pop(key, None)
        history.append(dto)
    return history


def project_strategy_overview(
    db: Session, user: User, project_id: int, *, goal_id: int
) -> dict:
    """目标研究战略总览：最新 ok、最近一次运行（含 error）、最近 5 次历史、该目标停滞统计与任务状态。"""
    if type(goal_id) is not int or goal_id < 1:
        # 非法 goal_id 按「目标不存在」处理，避免未捕获的 ValueError 变成 500
        raise HTTPException(status_code=404, detail="目标不存在")
    project = proj_svc.get_project_or_404(db, user, project_id)
    goal = get_project_goal_or_404(db, project, goal_id)
    rows = _strategy_rows(db, project.id, goal.id, 5)
    latest_row = latest_ok_strategy(db, project.id, goal.id)
    return {
        "goal_id": goal.id,
        "latest": strategy_dto(latest_row) if latest_row is not None else None,
        "last_run": strategy_dto(rows[0]) if rows else None,
        "history": _history_dtos(rows),
        "stagnation": {goal.id: stagnation_stats(db, goal)},
        "job": strategy_job_status(project.id, goal.id),
    }