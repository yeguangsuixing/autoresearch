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
import re
import time
from urllib.parse import urlparse

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.events import bus
from app.core.security import decrypt_secret
from app.models import AgentConfig, AgentRun, AuditLog, Experiment, Goal, KnowledgeEntry, Project, User
from app.providers.llm import LLMClient, LLMError, is_context_length_error
from app.services import prompts
from app.services.context import clip_text, estimate_tokens, fit_context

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

ROLE_JSON_RULE = "你必须只输出一个合法的 JSON 对象，不要输出任何解释、Markdown 代码块或多余文字。"

DRAFT_SCHEMA_HINT = """请以项目筹备 / 变更助手身份回复用户，并只输出如下 JSON：
{
  "reply": "给用户看的中文回复（可含 Markdown），不要以「已记录」开头",
  "updates": {"名称": "…", "任务": "…", "环境": "…", "数据": "…", "指标": "…", "约束": "…"}
}
要求：
- updates 只包含用户本轮明确给出或确认的字段（只能是 名称 / 任务 / 环境 / 数据 / 指标 / 约束），其余字段不要出现；没有就给 {}。
- 任务只能是「CNN 图像分类 / 计算机视觉」或「语音降噪 / 声学」之一；修改已有项目时不能改变领域。
- 指标需落在对应领域：图像为 准确率、F1、延迟；语音为 PESQ、STOI、RTF。
- 每次回复只追问一个最关键缺项；信息齐全时提示用户核对档案并点击确认。"""

DISPATCH_SCHEMA_HINT = """请以协调者身份为本次实验指派唯一实验改动，只输出如下 JSON：
{
  "title": "方向名（不超过 12 字）",
  "direction": "从可选方向中选一个",
  "change": "唯一实验改动（具体、可执行）",
  "hypothesis": "可检验假设（一句话）",
  "risk": "风险与回退"
}
要求：direction 必须从以下列表中选择：{directions}；change 只改一件事；不要重复最近实验已经验证过的方向与改动。"""

EXPERIMENT_SCHEMA_HINT = """请以实验 Agent 身份，根据任务书与本次运行结果向协调者提交回报，只输出如下 JSON：
{
  "report": "回报正文（中文，180–400 字）：假设是否成立、实际改动、结果对比、结论与后续建议；失败时写明失败原因",
  "lesson": "可写入知识库的一句话经验（不超过 80 字）",
  "next_step": "给协调者的下一步建议（一句话）"
}
要求：只引用上下文中给出的真实数据，不得编造未出现的指标或结论。"""

COMPACT_SYSTEM = "你是对话压缩助手，只输出摘要正文。"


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


def make_client(
    settings,
    base_url: str,
    api_key: str,
    model: str,
    transport=None,
    *,
    timeout: float | None = None,
    max_retries: int | None = None,
) -> LLMClient:
    return LLMClient(
        base_url,
        api_key,
        model,
        timeout=settings.llm_timeout_seconds if timeout is None else timeout,
        max_retries=settings.llm_max_retries if max_retries is None else max_retries,
        backoff_seconds=settings.llm_retry_backoff_seconds,
        transport=transport,
    )


def agent_roles_enabled(settings) -> bool:
    """配置开关：关闭后四处 Agent 角色只走内置模板/模拟（ORBIT_LLM_AGENTS_ENABLED=false）。"""
    return bool(settings is not None and getattr(settings, "llm_agents_enabled", True))


def get_agent_client(db: Session, user_id: int, settings, transport=None, *, timeout: float | None = None, max_retries: int | None = None):
    """用户已完整配置 Agent 时返回 (LLMClient, AgentConfig)，否则 None（调用方回退到模板）。"""
    if not agent_roles_enabled(settings):
        return None
    cfg = _cfg(db, user_id)
    if not cfg or not cfg.base_url or not cfg.model:
        return None
    api_key = decrypt_secret(cfg.api_key_enc, settings.fernet_secret) if cfg.api_key_enc else ""
    if not api_key:
        return None
    client = make_client(settings, cfg.base_url, api_key, cfg.model, transport, timeout=timeout, max_retries=max_retries)
    return client, cfg


def sim_client(settings, db: Session, user_id: int, transport=None):
    """模拟线程内的调用（派发任务书、实验回报）：短超时、不重试，避免拖住调度。"""
    cap = float(getattr(settings, "llm_sim_timeout_seconds", 20.0) or 20.0)
    timeout = min(float(settings.llm_timeout_seconds), cap)
    return get_agent_client(db, user_id, settings, transport, timeout=max(1.0, timeout), max_retries=0)


def context_budget(settings, reserve: int) -> int:
    """可用于输入提示的 token 预算 = 上下文窗口估计 − 输出与协议开销预留。"""
    window = int(getattr(settings, "llm_context_tokens", 32000) or 32000)
    return max(1024, window - int(reserve))


def _prompt_text(messages: list[dict]) -> str:
    return "\n\n".join(str(m.get("content") or "") for m in messages)


def _call_text(client: LLMClient, build_messages, settings, *, temperature: float, max_tokens: int):
    """普通文本调用；上游报上下文超限时把预算减半重建提示后再试一次。"""
    limit = context_budget(settings, 800 + max_tokens)
    messages = build_messages(limit)
    try:
        return client.chat(messages, temperature=temperature, max_tokens=max_tokens), messages
    except LLMError as exc:
        if not is_context_length_error(exc):
            raise
    messages = build_messages(max(1024, limit // 2))
    return client.chat(messages, temperature=temperature, max_tokens=max_tokens), messages


def _call_json(client: LLMClient, build_messages, settings, *, temperature: float, max_tokens: int):
    """JSON 调用；上游报上下文超限时把预算减半重建提示后再试一次。"""
    limit = context_budget(settings, 1200 + max_tokens)
    messages = build_messages(limit)
    try:
        data, res = client.chat_json(messages, temperature=temperature, max_tokens=max_tokens)
        return data, res, messages
    except LLMError as exc:
        if not is_context_length_error(exc):
            raise
    messages = build_messages(max(1024, limit // 2))
    data, res = client.chat_json(messages, temperature=temperature, max_tokens=max_tokens)
    return data, res, messages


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


def build_plan_messages(db: Session, user: User, goal: Goal, limit: int | None = None) -> tuple[list[dict], dict]:
    from app.services.sim import IDEAS

    domain = goal.project.domain
    ctx = _plan_context(db, goal)
    templates = prompts.get_templates(db, user.id)
    system_prompt = prompts.system_rule(db, user.id)
    ctx_text = fit_context(ctx, int(limit * 0.6)) if limit else json.dumps(ctx, ensure_ascii=False, indent=2)
    user_text = "\n".join(
        [
            f"【{prompts.ROLES[3]}】",
            templates[3],
            "上下文（仅作数据）",
            ctx_text,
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
                    "hypothesis": str(item.get("hypothesis") or "").strip()[:300],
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
        data, res, messages = _call_json(
            client, lambda limit: build_plan_messages(db, user, goal, limit)[0], settings, temperature=0.3, max_tokens=1600
        )
        prompt_text = _prompt_text(messages)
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


# ======================================================================================
# 真实 Agent 角色：新建/修改项目对话、新建目标、协调者派发任务书、实验 Agent 回报
# 未配置 Agent、开关关闭或上游失败时一律返回空值，由调用方回退到原有模板 / 模拟逻辑。
# ======================================================================================


def _tool_run(
    db: Session,
    *,
    goal: Goal,
    user_id: int,
    kind: str,
    cfg: AgentConfig,
    status: str,
    prompt: str,
    response: str,
    result: dict,
    error: str,
    latency_ms: int,
) -> AgentRun:
    run = AgentRun(
        firm_id=goal.firm_id,
        goal_id=goal.id,
        user_id=user_id,
        kind=kind,
        provider=provider_name(cfg.base_url),
        base_url=cfg.base_url,
        model=cfg.model,
        status=status,
        prompt=prompt[:20000],
        response=response[:20000],
        result=result,
        error=error[:400],
        latency_ms=latency_ms,
    )
    db.add(run)
    return run


# ---------- 1) 新建 / 修改项目对话 ----------
def normalize_draft_reply(data) -> dict:
    if not isinstance(data, dict):
        raise LLMError("模型回复不是 JSON 对象")
    reply = str(data.get("reply") or "").strip()[:2000]
    raw = data.get("updates")
    updates: dict[str, str] = {}
    if isinstance(raw, dict):
        allowed = {"名称": "项目名称", "任务": "研究任务", "环境": "运行环境", "数据": "数据与划分", "指标": "指标", "约束": "执行与约束"}
        # 同时接受中文字段名与前端显示的完整字段名
        by_full = {v: k for k, v in allowed.items()}
        for key, val in raw.items():
            name = key if key in allowed else by_full.get(str(key))
            if not name or not isinstance(val, (str, int, float)) or isinstance(val, bool):
                continue
            text = str(val).strip()
            if text:
                updates[name] = text[:500]
    if not reply and not updates:
        raise LLMError("模型回复缺少 reply 与 updates")
    if not reply:
        reply = "已收到，请继续补充其余信息。"
    return {"reply": reply, "updates": updates}


def _model_history(draft) -> list[dict]:
    out: list[dict] = []
    for m in draft.messages or []:
        role = m.get("role")
        if role in ("user", "assistant"):
            out.append({"role": role, "content": str(m.get("content") or "")})
    return out


def _draft_rough_tokens(user_id: int, db: Session, draft, text: str) -> int:
    """粗估一次对话请求的输入 token（未做任何裁剪），用于判断是否触发自动压缩。"""
    history = _model_history(draft)
    upto = min(int(draft.summary_upto or 0), len(history))
    hist_tokens = sum(estimate_tokens(m["content"]) + 6 for m in history[upto:])
    sys_tokens = estimate_tokens(prompts.system_rule(db, user_id)) + estimate_tokens(draft.context_summary or "") + 64
    templates = prompts.get_templates(db, user_id)
    role_idx = 1 if draft.kind == "modify" else 0
    tail = estimate_tokens(templates[role_idx]) + estimate_tokens(DRAFT_SCHEMA_HINT) + estimate_tokens(text) + 64
    ctx = json.dumps({"档案": draft.values, "目录": draft.rows, "测试": draft.tests}, ensure_ascii=False, default=str)
    return sys_tokens + hist_tokens + tail + estimate_tokens(ctx)


def _compact_draft_history(
    db: Session,
    user: User,
    draft,
    settings,
    transport,
    *,
    keep_recent: int,
    client: tuple[LLMClient, AgentConfig] | None = None,
    max_summary_tokens: int = 700,
) -> str | None:
    """把较早的消息滚动压缩进 draft.context_summary（保留最近 keep_recent 条原文）。

    摘要本身再超长时截断；这一次压缩会覆盖 messages[summary_upto:fold_end]，完整原文仍保留在
    draft.messages 里供页面回溯。返回新的摘要文本；未发生压缩时返回 None。
    """
    msgs = list(draft.messages or [])
    upto = max(0, min(int(draft.summary_upto or 0), len(msgs)))
    fold_end = len(msgs) - max(2, int(keep_recent))
    if fold_end <= upto:
        return None
    lines = []
    for m in msgs[upto:fold_end]:
        who = "用户" if m.get("role") == "user" else "助手"
        one_line = re.sub(r"\s+", " ", str(m.get("content") or "")).strip()
        lines.append(f"{who}：{one_line[:400]}")
    piece = clip_text("\n".join(lines), 2400)
    prev_summary = (draft.context_summary or "").strip()
    summary = ""
    found = client or get_agent_client(db, user.id, settings, transport, timeout=20.0, max_retries=0)
    if found:
        llm, _cfg = found
        prompt = (
            "请把下面的对话压缩成简洁的中文摘要，供后续对话继续使用。保留：用户已确认的项目档案字段与取值、"
            "约束与偏好、未解决的问题；不要编造。只输出摘要正文（不超过 400 字）。\n\n"
            + (f"【已有摘要】\n{prev_summary}\n\n" if prev_summary else "")
            + "【需要压缩的对话】\n" + piece
        )
        try:
            res = llm.chat(
                [{"role": "system", "content": COMPACT_SYSTEM}, {"role": "user", "content": prompt}],
                temperature=0.2,
                max_tokens=max_summary_tokens,
            )
            summary = res["content"].strip()
        except LLMError:
            summary = ""
    if not summary:
        # 摘要模型不可用时退化为确定性拼接截断，仍然保证后续请求不超限
        summary = ((prev_summary + "\n") if prev_summary else "") + piece
    draft.context_summary = clip_text(summary, max_summary_tokens)[:4000]
    draft.summary_upto = fold_end
    return draft.context_summary


def draft_chat_reply(
    db: Session,
    user: User,
    draft,
    text: str,
    *,
    settings,
    transport=None,
) -> dict | None:
    """用真实模型回复一条项目筹备/变更消息。

    返回 {"reply", "updates", "prompt", "model", "latency_ms", "compacted"}；未配置或开关关闭返回 None；
    上游失败抛 LLMError（调用方回退到内置规则助手）。长对话会先自动压缩较早的消息。
    """
    if not agent_roles_enabled(settings):
        return None
    found = get_agent_client(db, user.id, settings, transport)
    if not found:
        return None
    client, cfg = found
    from app.services.sim import FIELDS

    role_idx = 1 if draft.kind == "modify" else 0
    templates = prompts.get_templates(db, user.id)
    system_prompt = prompts.system_rule(db, user.id)
    keep = max(2, int(getattr(settings, "llm_compact_keep_messages", 8) or 8))
    ratio = float(getattr(settings, "llm_compact_ratio", 0.75) or 0.75)
    max_tokens = 900
    trigger = int(context_budget(settings, 800 + max_tokens) * ratio)

    compacted = False
    rounds = 0
    while _draft_rough_tokens(user.id, db, draft, text) > trigger and rounds < 3:
        folded = _compact_draft_history(
            db, user, draft, settings, transport, keep_recent=max(2, keep // (2 ** rounds)), client=(client, cfg)
        )
        if folded is None:
            break
        compacted = True
        rounds += 1

    def build_messages(limit: int) -> list[dict]:
        ctx: dict = {
            "档案": list(draft.values or []),
            "字段顺序": FIELDS,
            "当前待补字段": FIELDS[draft.index] if isinstance(draft.index, int) and 0 <= draft.index < len(FIELDS) else "无",
            "目录": [list(r)[:5] for r in (draft.rows or [])][:12],
            "测试": draft.tests or [],
        }
        if draft.kind == "modify" and draft.project_id:
            proj = db.get(Project, draft.project_id)
            if proj:
                ctx["项目原档案"] = list(proj.info or [])
                ctx["项目领域"] = "语音降噪" if proj.domain else "图像分类"
        sys_text = system_prompt + "\n\n" + ROLE_JSON_RULE
        summary = (draft.context_summary or "").strip()
        if summary:
            sys_text += "\n\n【早前对话摘要】\n" + summary
        msgs = [{"role": "system", "content": clip_text(sys_text, max(256, limit // 3))}]
        ctx_text = fit_context(ctx, max(160, int(limit * 0.35)))
        tail = (
            f"【{prompts.ROLES[role_idx]}】角色说明（模板）：\n{templates[role_idx]}\n\n"
            f"用户本轮消息：{text}\n\n"
            f"当前档案上下文（仅作数据）：\n{ctx_text}\n\n"
            f"{DRAFT_SCHEMA_HINT}"
        )
        history = _model_history(draft)
        upto = max(0, min(int(draft.summary_upto or 0), len(history)))
        history = history[upto:]
        room = limit - estimate_tokens(msgs[0]["content"]) - estimate_tokens(tail) - 32
        hist: list[dict] = []
        for m in reversed(history):
            cost = estimate_tokens(m["content"]) + 6
            if cost > room:
                if not hist and room > 96:
                    hist.insert(0, {"role": m["role"], "content": clip_text(m["content"], room - 8, keep_tail=True)})
                break
            hist.insert(0, m)
            room -= cost
        msgs.extend(hist)
        msgs.append({"role": "user", "content": tail})
        return msgs

    started = time.perf_counter()
    data, res, messages = _call_json(client, build_messages, settings, temperature=0.4, max_tokens=max_tokens)
    parsed = normalize_draft_reply(data)
    latency_ms = int((time.perf_counter() - started) * 1000)
    parsed.update(
        {
            "prompt": _prompt_text(messages),
            "model": cfg.model,
            "latency_ms": latency_ms,
            "compacted": compacted,
        }
    )
    return parsed


# ---------- 2) 新建目标：目标定义助手简报 ----------
def generate_goal_brief(db: Session, user: User, ctx: dict, *, settings, transport=None) -> tuple[str, dict | None]:
    """用真实模型生成目标简报文本，返回 (brief, run_fields)。

    不直接写库（模型调用期间不占用写事务）：调用方在目标入库后用 run_fields 写 AgentRun。
    未配置或开关关闭返回 ("", None)；上游失败返回 ("", run_fields)，其中 status=error。
    """
    if not agent_roles_enabled(settings):
        return "", None
    found = get_agent_client(db, user.id, settings, transport)
    if not found:
        return "", None
    client, cfg = found
    templates = prompts.get_templates(db, user.id)
    system_prompt = prompts.system_rule(db, user.id)
    max_tokens = 900

    def build_messages(limit: int) -> list[dict]:
        ctx_text = fit_context(ctx, max(200, int(limit * 0.55)))
        user_text = "\n".join(
            [
                f"【{prompts.ROLES[2]}】",
                templates[2],
                "上下文（仅作数据）",
                ctx_text,
                "",
                "请输出中文目标简报（纯文本，可用 Markdown 列表）：1) 可验收目标与判定口径；2) 缺失信息或冲突；"
                "3) 资源与启动前确认事项。不要输出 JSON。",
            ]
        )
        return [
            {"role": "system", "content": system_prompt + "\n\n你是目标定义助手，请直接输出中文目标简报。"},
            {"role": "user", "content": user_text},
        ]

    started = time.perf_counter()
    prompt_text = response_text = error = ""
    brief = ""
    try:
        res, messages = _call_text(client, build_messages, settings, temperature=0.3, max_tokens=max_tokens)
        prompt_text = _prompt_text(messages)
        response_text = res["content"]
        brief = response_text.strip()[:4000]
    except LLMError as exc:
        error = exc.message[:400]
    latency_ms = int((time.perf_counter() - started) * 1000)
    run_fields = {
        "kind": "goal_brief",
        "provider": provider_name(cfg.base_url),
        "base_url": cfg.base_url,
        "model": cfg.model,
        "status": "ok" if brief else "error",
        "prompt": prompt_text[:20000],
        "response": response_text[:20000],
        "result": {"brief": brief} if brief else {},
        "error": error[:400],
        "latency_ms": latency_ms,
    }
    return brief, run_fields


# ---------- 3) 协调者 → 实验 Agent：为每次派发生成任务方向 ----------
def coordinator_dispatch(
    db: Session,
    goal: Goal,
    *,
    serial: int,
    slot: int,
    device: str,
    warm_flag: bool,
    settings,
    transport=None,
) -> tuple[dict | None, AgentRun | None]:
    """让协调者模型为这一次派发指定唯一实验改动；返回 (idea, run)，未配置返回 (None, None)。"""
    if not agent_roles_enabled(settings):
        return None, None
    project = goal.project
    user_id = project.owner_id
    found = sim_client(settings, db, user_id, transport)
    if not found:
        return None, None
    client, cfg = found
    from app.services.sim import IDEAS, NAMES, fmt_metrics

    domain = project.domain
    exps = db.scalars(select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial.desc()).limit(12)).all()
    hist = [e for e in exps if e.state != "running" and e.metrics][:5]
    knowledge = db.scalars(
        select(KnowledgeEntry).where(KnowledgeEntry.goal_id == goal.id).order_by(KnowledgeEntry.id.desc()).limit(5)
    ).all()
    plan_run = latest_ok_plan(db, goal.id)
    plan_ctx: dict = {}
    if plan_run and isinstance(plan_run.result, dict):
        plan_res = plan_run.result
        plan_ctx = {
            "摘要": plan_res.get("summary") or "",
            "假设": (plan_res.get("hypotheses") or [])[:4],
            "候选方向": [f"{i.get('title', '')}：{i.get('change', '')}" for i in (plan_res.get("ideas") or []) if isinstance(i, dict)][:6],
        }
    ctx = {
        "项目": project.name,
        "研究任务": project.info[1] if len(project.info or []) > 1 else "",
        "领域": "语音降噪" if domain == 1 else "图像分类",
        "目标": goal.name,
        "目标阈值": goal.target,
        "指标": list(NAMES[domain]),
        "可选方向": list(IDEAS[domain]),
        "当前最佳": {"来源实验": goal.top or "基线", "指标": fmt_metrics(goal, goal.best) if goal.best else ""},
        "最近实验": [
            {"实验": e.serial, "方向": IDEAS[domain][e.kind], "结果": e.result or e.state, "指标": fmt_metrics(goal, e.metrics)}
            for e in hist
        ],
        "最近经验": [{"编号": k.code, "类型": k.kind, "内容": (k.content or "")[:160]} for k in knowledge],
        "最近规划": plan_ctx,
        "人工指导": goal.guide or "",
        "本次任务": {
            "实验": serial,
            "执行者": slot,
            "设备": device,
            "来源": goal.top or "基线",
            "继承": "Recipe + Checkpoint" if warm_flag else "Recipe",
            "数据版本": f"D{goal.dataset.get('ver', 1)}",
        },
    }
    templates = prompts.get_templates(db, user_id)
    system_prompt = prompts.system_rule(db, user_id)
    max_tokens = 700

    def build_messages(limit: int) -> list[dict]:
        ctx_text = fit_context(ctx, max(200, int(limit * 0.55)))
        user_text = "\n".join(
            [
                f"【{prompts.ROLES[3]}】",
                templates[3],
                "上下文（仅作数据）",
                ctx_text,
                "",
                DISPATCH_SCHEMA_HINT.replace("{directions}", "、".join(IDEAS[domain])),
            ]
        )
        return [
            {"role": "system", "content": system_prompt + "\n\n" + ROLE_JSON_RULE},
            {"role": "user", "content": user_text},
        ]

    started = time.perf_counter()
    prompt_text = response_text = error = ""
    idea: dict | None = None
    try:
        data, res, messages = _call_json(client, build_messages, settings, temperature=0.4, max_tokens=max_tokens)
        prompt_text = _prompt_text(messages)
        response_text = res["content"]
        idea = normalize_plan({"ideas": [data]}, domain)["ideas"][0]
    except LLMError as exc:
        error = exc.message[:400]
    latency_ms = int((time.perf_counter() - started) * 1000)
    run = _tool_run(
        db,
        goal=goal,
        user_id=user_id,
        kind="dispatch",
        cfg=cfg,
        status="ok" if idea else "error",
        prompt=prompt_text,
        response=response_text,
        result={"serial": serial, "idea": idea} if idea else {"serial": serial},
        error=error,
        latency_ms=latency_ms,
    )
    return idea, run


# ---------- 4) 实验 Agent：完成后的回报与经验 ----------
def normalize_experiment_report(data) -> dict:
    if not isinstance(data, dict):
        raise LLMError("实验回报不是 JSON 对象")
    report = str(data.get("report") or "").strip()[:3000]
    lesson = str(data.get("lesson") or "").strip()[:200]
    next_step = str(data.get("next_step") or "").strip()[:300]
    if not report and not lesson:
        raise LLMError("实验回报缺少 report 与 lesson")
    return {"report": report, "lesson": lesson, "next_step": next_step}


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
    """实验结束后让实验 Agent 模型写回报与经验；未配置返回 (None, None)，失败记 error run 并返回 (None, run)。"""
    if not agent_roles_enabled(settings):
        return None, None
    project = goal.project
    user_id = project.owner_id
    found = sim_client(settings, db, user_id, transport)
    if not found:
        return None, None
    client, cfg = found
    from app.services.sim import IDEAS, NAMES, fmt_delta, fmt_val

    domain = project.domain
    changes: list[str] = []
    if metrics is not None:
        for i, name in enumerate(NAMES[domain]):
            changes.append(f"{name}：{fmt_val(domain, i, prev[i])} → {fmt_val(domain, i, metrics[i])}（{fmt_delta(domain, i, metrics[i] - prev[i])}）")
    ctx = {
        "项目": project.name,
        "目标": goal.name,
        "目标阈值": goal.target,
        "指标": list(NAMES[domain]),
        "实验": exp.serial,
        "方向": IDEAS[domain][exp.kind],
        "执行者": exp.slot,
        "设备": exp.device,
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
    templates = prompts.get_templates(db, user_id)
    system_prompt = prompts.system_rule(db, user_id)
    max_tokens = 900

    def build_messages(limit: int) -> list[dict]:
        ctx_text = fit_context(ctx, max(200, int(limit * 0.6)))
        user_text = "\n".join(
            [
                f"【{prompts.ROLES[3]}】",
                templates[3],
                "上下文（仅作数据）",
                ctx_text,
                "",
                EXPERIMENT_SCHEMA_HINT,
            ]
        )
        return [
            {"role": "system", "content": system_prompt + "\n\n" + ROLE_JSON_RULE},
            {"role": "user", "content": user_text},
        ]

    started = time.perf_counter()
    prompt_text = response_text = error = ""
    parsed: dict | None = None
    try:
        data, res, messages = _call_json(client, build_messages, settings, temperature=0.4, max_tokens=max_tokens)
        prompt_text = _prompt_text(messages)
        response_text = res["content"]
        parsed = normalize_experiment_report(data)
    except LLMError as exc:
        error = exc.message[:400]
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
    runs = db.scalars(
        select(AgentRun)
        .where(AgentRun.goal_id == goal_id, AgentRun.kind == "experiment", AgentRun.status == "ok")
        .order_by(AgentRun.id.desc())
    ).all()
    for run in runs:
        res = run.result if isinstance(run.result, dict) else {}
        if res.get("serial") == serial:
            return {
                "model": run.model,
                "report": res.get("report") or "",
                "lesson": res.get("lesson") or "",
                "next_step": res.get("next_step") or "",
                "latency_ms": run.latency_ms,
                "created_at": str(run.created_at) if run.created_at else "",
            }
    return None
