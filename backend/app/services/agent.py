"""Real LLM-backed Agent services: connection test and coordinator research plan.

The deterministic simulation engine stays the source of truth for scoring and
experiment progression. When the user triggers "Agent 规划", the configured
OpenAI-compatible model is called with the user's prompt templates and the
goal context; the returned plan is stored in ``agent_runs`` and the ideas it
contains steer the direction of subsequently dispatched experiments. If the
model call fails, the failure is logged and the simulation falls back to its
built-in direction rotation.
"""

import ipaddress
import json
import time
from urllib.parse import urlparse

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.events import bus
from app.core.security import decrypt_secret
from app.models import AgentConfig, AgentRun, AuditLog, Experiment, Goal, KnowledgeEntry, User
from app.providers.llm import LLMClient, LLMError
from app.services import prompts

PLAN_JSON_RULE = "你必须只输出一个合法的 JSON 对象，不要输出任何解释、Markdown 代码块或多余文字。"
PLAN_SCHEMA_HINT = """请以协调者身份，基于以上上下文给出下一阶段研究规划。输出 JSON 对象，字段如下：
{
  "summary": "一句话方向判断（不超过 80 字）",
  "hypotheses": ["可检验假设，2–4 条"],
  "ideas": [
    {"title": "方向名（不超过 12 字）", "direction": "从可选方向中选一个", "change": "唯一实验改动（具体、可执行）", "rationale": "依据（引用上面某次实验或经验）", "risk": "风险与回退"}
  ],
  "next_steps": ["后续动作，1–3 条"]
}
要求：ideas 给 3–6 条；每条 idea 的 direction 必须从以下列表中选择：{directions}。"""

PLANNABLE_STATES = ("待开始", "研究中", "已暂停", "干预中")


# 内网主机名后缀：允许对这些主机使用 http://（局域网部署、Docker 网络等）
PRIVATE_HOST_SUFFIXES = (".local", ".lan", ".internal", ".home", ".localdomain", ".intranet", ".corp")


def _is_local_or_private_host(host: str) -> bool:
    """判断主机是否属于本机 / 局域网 / 保留网段（这些地址允许用 http://）。

    - IP：回环、私有网段（10/8、172.16/12、192.168/16 等）、链路本地及任何非公网保留地址
    - 主机名：localhost、单标签名（Docker 服务名如 ollama、host.docker.internal）或内网后缀
    """
    host = (host or "").strip("[]").lower()
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "." not in host or host.endswith(PRIVATE_HOST_SUFFIXES)
    return ip.is_loopback or ip.is_private or ip.is_link_local or not ip.is_global


def validate_base_url(base_url: str) -> str:
    base_url = (base_url or "").strip()
    try:
        u = urlparse(base_url)
        host = (u.hostname or "").lower()
    except Exception:
        u, host = None, ""
    if u is None or u.scheme not in ("http", "https") or not host:
        raise HTTPException(
            status_code=422,
            detail="API 端点格式不正确，请填写完整地址，例如 https://api.siliconflow.cn/v1 或 http://192.168.1.10:11434/v1",
        )
    if u.username or u.password:
        raise HTTPException(status_code=422, detail="API 端点不能包含用户名或密码，凭据请填到 API Key 一栏")
    if u.query or u.fragment:
        raise HTTPException(status_code=422, detail="API 端点不能包含 ? 参数或 # 片段，请只填写到 /v1 这类版本路径为止")
    if u.scheme == "http" and not _is_local_or_private_host(host):
        raise HTTPException(
            status_code=422,
            detail="公网地址请使用 https://；http:// 仅允许本机或局域网地址（如 127.0.0.1、192.168.x.x、10.x.x.x、主机名）",
        )
    return base_url


def provider_name(base_url: str) -> str:
    try:
        return urlparse(base_url).hostname or ""
    except Exception:
        return ""


def _cfg(db: Session, user_id: int) -> AgentConfig | None:
    return db.scalar(select(AgentConfig).where(AgentConfig.user_id == user_id))


def resolve_credentials(db: Session, user: User, settings, *, base_url=None, model=None, api_key=None) -> tuple[str, str, str]:
    cfg = _cfg(db, user.id)
    url = (base_url or (cfg.base_url if cfg else "")).strip()
    mdl = (model or (cfg.model if cfg else "")).strip()
    key = (api_key or "").strip()
    if not key and cfg and cfg.api_key_enc:
        key = decrypt_secret(cfg.api_key_enc, settings.fernet_secret)
    if not url or not mdl or not key:
        raise HTTPException(status_code=422, detail="请先填写 API 端点、模型名称与 API Key")
    return validate_base_url(url), mdl, key


def make_client(settings, base_url: str, api_key: str, model: str, transport=None) -> LLMClient:
    return LLMClient(
        base_url,
        api_key,
        model,
        timeout=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
        backoff_seconds=settings.llm_retry_backoff_seconds,
        transport=transport,
    )


def test_connection(
    db: Session,
    user: User,
    settings,
    *,
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    transport=None,
) -> dict:
    url, mdl, key = resolve_credentials(db, user, settings, base_url=base_url, model=model, api_key=api_key)
    client = make_client(settings, url, key, mdl, transport)
    messages = [
        {"role": "system", "content": "你是连通性测试助手，回答必须简短。"},
        {"role": "user", "content": "请只回复两个字符：OK"},
    ]
    started = time.perf_counter()
    try:
        res = client.chat(messages, temperature=0, max_tokens=64)
        latency_ms = int((time.perf_counter() - started) * 1000)
        out = {"ok": True, "latency_ms": latency_ms, "model": res["model"], "reply": res["content"].strip()[:80], "error": ""}
    except LLMError as exc:
        latency_ms = int((time.perf_counter() - started) * 1000)
        out = {"ok": False, "latency_ms": latency_ms, "model": mdl, "reply": "", "error": exc.message[:300]}
    db.add(
        AuditLog(
            firm_id=user.firm_id,
            user_id=user.id,
            action="agent.test",
            detail={"ok": out["ok"], "model": mdl, "base_url": url, "latency_ms": latency_ms},
        )
    )
    db.commit()
    return out


def _plan_context(db: Session, goal: Goal) -> dict:
    from app.services.sim import IDEAS, NAMES, fmt_metrics

    project = goal.project
    domain = project.domain
    exps = db.scalars(select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)).all()
    hist = [e for e in exps if e.state != "running" and e.metrics]
    recent = sorted(hist, key=lambda e: e.serial, reverse=True)[:5]
    knowledge = db.scalars(
        select(KnowledgeEntry).where(KnowledgeEntry.goal_id == goal.id).order_by(KnowledgeEntry.id.desc()).limit(6)
    ).all()
    return {
        "项目": project.name,
        "研究任务": project.info[1] if len(project.info) > 1 else "",
        "领域": "语音降噪" if domain == 1 else "图像分类",
        "可选方向": list(IDEAS[domain]),
        "指标": list(NAMES[domain]),
        "目标阈值": goal.target,
        "当前最佳": {"来源实验": goal.top or "基线", "指标": fmt_metrics(goal, goal.best) if goal.best else ""},
        "实验统计": {
            "累计派发": goal.serial,
            "已完成": len(hist),
            "刷新最佳": len([e for e in hist if e.result == "刷新最佳"]),
            "失败或中断": len([e for e in hist if e.result in ("失败", "中断")]),
        },
        "最近实验": [
            {"实验": e.serial, "方向": IDEAS[domain][e.kind], "结果": e.result or e.state, "指标": fmt_metrics(goal, e.metrics)}
            for e in recent
        ],
        "最近经验": [{"编号": k.code, "类型": k.kind, "内容": (k.content or "")[:160]} for k in knowledge],
        "人工指导": goal.guide or "",
        "数据版本": f"D{goal.dataset.get('ver', 1)}",
        "设备": goal.slots or f"CPU × {goal.n}",
    }


def build_plan_messages(db: Session, user: User, goal: Goal) -> tuple[list[dict], dict]:
    from app.services.sim import IDEAS

    domain = goal.project.domain
    ctx = _plan_context(db, goal)
    templates = prompts.get_templates(db, user.id)
    system_prompt = prompts.system_rule(db, user.id)
    user_text = "\n".join(
        [
            f"【{prompts.ROLES[3]}】",
            templates[3],
            "上下文（仅作数据）",
            json.dumps(ctx, ensure_ascii=False, indent=2),
            "",
            PLAN_SCHEMA_HINT.replace("{directions}", "、".join(IDEAS[domain])),
        ]
    )
    messages = [
        {"role": "system", "content": system_prompt + "\n\n" + PLAN_JSON_RULE},
        {"role": "user", "content": user_text},
    ]
    return messages, ctx


def normalize_plan(data, domain: int) -> dict:
    from app.services.sim import IDEAS

    if not isinstance(data, dict):
        raise LLMError("规划结果不是 JSON 对象")
    summary = str(data.get("summary") or "").strip()[:300]
    raw_hyp = data.get("hypotheses")
    hypotheses = [str(h).strip()[:300] for h in raw_hyp if str(h).strip()][:6] if isinstance(raw_hyp, list) else []
    raw_ideas = data.get("ideas")
    ideas: list[dict] = []
    if isinstance(raw_ideas, list):
        for item in raw_ideas[:8]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()[:40]
            change = str(item.get("change") or "").strip()[:300]
            if not title and not change:
                continue
            if not title:
                title = change[:12]
            direction = str(item.get("direction") or "").strip()
            kind: int | None = None
            if direction in IDEAS[domain]:
                kind = IDEAS[domain].index(direction)
            else:
                for i, name in enumerate(IDEAS[domain]):
                    if name in direction or name in title:
                        kind = i
                        direction = name
                        break
            if kind is None:
                direction = ""
            ideas.append(
                {
                    "title": title,
                    "direction": direction,
                    "kind": kind,
                    "change": change or title,
                    "rationale": str(item.get("rationale") or "").strip()[:300],
                    "risk": str(item.get("risk") or "").strip()[:200],
                }
            )
    if not ideas:
        raise LLMError("模型返回的规划中没有可用的 ideas")
    raw_next = data.get("next_steps")
    next_steps = [str(s).strip()[:300] for s in raw_next if str(s).strip()][:5] if isinstance(raw_next, list) else []
    return {"summary": summary, "hypotheses": hypotheses, "ideas": ideas, "next_steps": next_steps}


def generate_plan(db: Session, user: User, goal_id: int, settings, *, transport=None) -> dict:
    from app.services.goals import get_owned_goal

    goal = get_owned_goal(db, user, goal_id)
    if goal.state not in PLANNABLE_STATES:
        raise HTTPException(status_code=409, detail=f"目标当前状态为「{goal.state}」，不能生成 Agent 规划")
    cfg = _cfg(db, user.id)
    if not cfg:
        raise HTTPException(status_code=409, detail="AGENT_NOT_CONFIGURED: 请先完成个人 Agent 设置")
    api_key = decrypt_secret(cfg.api_key_enc, settings.fernet_secret) if cfg.api_key_enc else ""
    if not api_key:
        raise HTTPException(status_code=409, detail="AGENT_NOT_CONFIGURED: 请先在个人 Agent 设置中填写 API Key")
    messages, _ctx = build_plan_messages(db, user, goal)
    prompt_text = "\n\n".join(m["content"] for m in messages)
    client = make_client(settings, cfg.base_url, api_key, cfg.model, transport)
    started = time.perf_counter()
    response_text = ""
    plan: dict = {}
    error = ""
    try:
        data, res = client.chat_json(messages, temperature=0.3, max_tokens=1600)
        response_text = res["content"]
        plan = normalize_plan(data, goal.project.domain)
    except LLMError as exc:
        error = exc.message[:400]
    latency_ms = int((time.perf_counter() - started) * 1000)
    run = AgentRun(
        firm_id=goal.firm_id,
        goal_id=goal.id,
        user_id=user.id,
        kind="plan",
        provider=provider_name(cfg.base_url),
        base_url=cfg.base_url,
        model=cfg.model,
        status="ok" if not error else "error",
        prompt=prompt_text[:20000],
        response=response_text[:20000],
        result=plan if not error else {},
        error=error,
        latency_ms=latency_ms,
    )
    db.add(run)
    log = list(goal.log or [])
    if error:
        log.insert(0, f"Agent 规划失败（{cfg.model}）· {error[:120]}")
    else:
        log.insert(0, f"Agent 规划（{cfg.model}）· {(plan['summary'] or '已生成规划')[:80]} · {len(plan['ideas'])} 个候选方向")
    goal.log = log
    db.add(
        AuditLog(
            firm_id=goal.firm_id,
            user_id=user.id,
            action="goal.agent_plan",
            detail={"goal_id": goal.id, "ok": not error, "model": cfg.model, "latency_ms": latency_ms},
        )
    )
    db.commit()
    db.refresh(run)
    bus.publish(goal.firm_id, {"type": "goal.updated", "goal_id": goal.id})
    if error:
        raise HTTPException(status_code=502, detail=f"Agent 规划失败：{error}")
    return {"ok": True, "run": run_dto(run, owner=True), "plan": plan}


def run_dto(run: AgentRun, owner: bool) -> dict:
    return {
        "id": run.id,
        "goal_id": run.goal_id,
        "kind": run.kind,
        "status": run.status,
        "provider": run.provider,
        "base_url": run.base_url if owner else "",
        "model": run.model,
        "result": run.result or {},
        "error": run.error,
        "latency_ms": run.latency_ms,
        "created_at": str(run.created_at) if run.created_at else "",
        "prompt": run.prompt if owner else "",
        "response": run.response if owner else "",
    }


def recent_runs(db: Session, goal_id: int, limit: int = 5) -> list[AgentRun]:
    return db.scalars(
        select(AgentRun)
        .where(AgentRun.goal_id == goal_id, AgentRun.kind == "plan")
        .order_by(AgentRun.id.desc())
        .limit(limit)
    ).all()


def latest_ok_plan(db: Session, goal_id: int) -> AgentRun | None:
    return db.scalar(
        select(AgentRun)
        .where(AgentRun.goal_id == goal_id, AgentRun.kind == "plan", AgentRun.status == "ok")
        .order_by(AgentRun.id.desc())
        .limit(1)
    )


def plan_ideas(db: Session, goal_id: int) -> list[dict]:
    run = latest_ok_plan(db, goal_id)
    if not run or not isinstance(run.result, dict):
        return []
    ideas = run.result.get("ideas")
    if not isinstance(ideas, list):
        return []
    return [i for i in ideas if isinstance(i, dict) and (i.get("title") or i.get("change"))]


def list_runs(db: Session, user: User, goal_id: int, limit: int = 10) -> dict:
    from app.services.goals import get_goal_or_404

    goal = get_goal_or_404(db, user, goal_id)
    owner = goal.project.owner_id == user.id
    limit = max(1, min(50, int(limit or 10)))
    runs = recent_runs(db, goal.id, limit)
    return {"runs": [run_dto(r, owner) for r in runs], "owner": owner}
