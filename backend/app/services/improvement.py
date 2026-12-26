"""自进化提案（RSI Phase 1 / Phase 2）。

P1 提示词优化：从质量信号（编辑重发、对话失败）里提炼证据，生成候选提示词补充规则，
    并支持用历史真实请求做**离线回放评测**（把候选规则拼进原请求的 system 消息重跑，与原始响应对比）。
P2 工具/工作流候选：从工具返回失败、派发失败信号里提炼候选提案（只提议、不自动改代码）。

所有提案写入 ``improvement_proposals`` 表，状态机：draft → accepted / rejected → applied。
任何 AI 生成都带 ``source``（heuristic / llm），LLM 不可用时自动退回规则模板，不阻塞。
"""

from __future__ import annotations

import logging
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.base import local_str, utcnow
from app.models import (
    AgentConfig,
    ChatTurn,
    ChatTurnEvent,
    ImprovementProposal,
    LLMRequestLog,
    QualityEvent,
)
from app.providers.llm import LLMError, content_text, parse_json_object

log = logging.getLogger("orbit")

LAYERS = [
    {"key": "prompt", "label": "提示词优化"},
    {"key": "tool", "label": "工具候选"},
    {"key": "workflow", "label": "工作流候选"},
    {"key": "code", "label": "代码补丁"},
]
LAYER_LABELS = {item["key"]: item["label"] for item in LAYERS}
STATUSES = ["draft", "accepted", "rejected", "applied"]
MAX_PATCH_CHARS = 12000


def _scope_cond(model, user):
    if getattr(user, "role", None) == "platform_admin":
        return None
    firm_id = getattr(user, "firm_id", None)
    if firm_id is None:
        return None
    return model.firm_id == firm_id


def _int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _clip(text, limit: int = MAX_PATCH_CHARS) -> str:
    s = str(text or "")
    return s if len(s) <= limit else s[:limit] + "\n…（已截断）"


def proposal_dto(row: ImprovementProposal) -> dict:
    return {
        "id": row.id,
        "firm_id": row.firm_id,
        "user_id": row.user_id,
        "layer": row.layer,
        "layer_label": LAYER_LABELS.get(row.layer, row.layer),
        "target": row.target or "",
        "title": row.title or "",
        "hypothesis": row.hypothesis or "",
        "patch": row.patch or "",
        "evidence": row.evidence if isinstance(row.evidence, dict) else {},
        "eval": row.eval if isinstance(row.eval, dict) else {},
        "status": row.status or "draft",
        "source": row.source or "signal",
        "created_at": local_str(row.created_at) or "",
        "updated_at": local_str(row.updated_at) or "",
    }


def get_proposal(db: Session, user, proposal_id: int) -> ImprovementProposal:
    row = db.get(ImprovementProposal, int(proposal_id))
    if row is None:
        raise HTTPException(status_code=404, detail="提案不存在")
    cond = _scope_cond(ImprovementProposal, user)
    if cond is not None and not db.scalar(select(ImprovementProposal.id).where(ImprovementProposal.id == row.id, cond)):
        raise HTTPException(status_code=404, detail="提案不存在")
    return row


def list_proposals(db: Session, user, *, layer: str | None = None, status: str | None = None,
                   limit: int = 100) -> dict:
    layer = (layer or "").strip() or None
    status = (status or "").strip() or None
    if layer and layer not in LAYER_LABELS:
        raise HTTPException(status_code=422, detail="未知提案层级")
    conds = []
    cond = _scope_cond(ImprovementProposal, user)
    if cond is not None:
        conds.append(cond)
    if layer:
        conds.append(ImprovementProposal.layer == layer)
    if status:
        conds.append(ImprovementProposal.status == status)
    limit = max(1, min(200, _int(limit) or 100))
    rows = db.scalars(
        select(ImprovementProposal).where(*conds).order_by(ImprovementProposal.id.desc()).limit(limit)
    ).all()
    return {"items": [proposal_dto(r) for r in rows], "layers": LAYERS}


def _decode_json_text(value) -> dict:
    """容错解码：LLM 有时把补丁写成 JSON 字符串或带围栏的 JSON。"""
    if isinstance(value, dict):
        return value
    return parse_json_object(str(value or ""))


def create_proposal(db: Session, *, firm_id, user_id, layer: str, target: str, title: str,
                    hypothesis: str, patch: str, evidence: dict | None = None,
                    source: str = "signal") -> ImprovementProposal:
    row = ImprovementProposal(
        firm_id=firm_id, user_id=user_id, layer=layer, target=str(target or "")[:200],
        title=str(title or "")[:200], hypothesis=str(hypothesis or ""),
        patch=_clip(patch), evidence=evidence or {}, eval={}, status="draft",
        source=str(source or "signal")[:30],
    )
    db.add(row)
    db.flush()
    return row


def decide_proposal(db: Session, user, proposal_id: int, action: str) -> dict:
    action = str(action or "").strip().lower()
    if action not in ("accept", "reject"):
        raise HTTPException(status_code=422, detail="action 只能是 accept 或 reject")
    row = get_proposal(db, user, proposal_id)
    if row.status == "applied":
        raise HTTPException(status_code=409, detail="提案已应用，不能再修改状态")
    row.status = "accepted" if action == "accept" else "rejected"
    db.commit()
    return proposal_dto(row)


def apply_proposal(db: Session, user, proposal_id: int) -> dict:
    """把提示词提案追加到当前用户的个人 Agent 系统提示词末尾（幂等）。"""
    row = get_proposal(db, user, proposal_id)
    if row.layer != "prompt":
        raise HTTPException(status_code=422, detail="仅提示词提案支持直接应用")
    if row.status == "rejected":
        raise HTTPException(status_code=409, detail="提案已被拒绝，不能应用")
    if row.status == "applied":
        return proposal_dto(row)
    patch = str(row.patch or "").strip()
    if not patch:
        raise HTTPException(status_code=422, detail="提案内容为空")
    cfg = db.scalar(select(AgentConfig).where(AgentConfig.user_id == user.id))
    if cfg is None:
        raise HTTPException(status_code=409, detail="请先完成个人 Agent 设置")
    marker = f"【自进化补充规则 #{row.id}】"
    prompt = str(cfg.system_prompt or "")
    if marker not in prompt:
        cfg.system_prompt = (prompt.rstrip() + "\n\n" + marker + "\n" + patch).strip()
    row.status = "applied"
    db.commit()
    return proposal_dto(row)


# ---------- P1：证据采集 & 提示词提案 ----------

def _evidence_window(db: Session, user, hours: int) -> dict:
    hours = max(1, min(720, _int(hours) or 168))
    cutoff = utcnow() - timedelta(hours=hours)
    conds = [ChatTurn.kind == "coordinator", ChatTurn.created_at >= cutoff,
             ChatTurn.status.in_(("error", "done", "stopped"))]
    cond = _scope_cond(ChatTurn, user)
    if cond is not None:
        conds.append(cond)
    turns = db.scalars(select(ChatTurn).where(*conds).order_by(ChatTurn.id.desc()).limit(200)).all()
    errors = [
        {"turn_id": t.id, "goal_id": t.target_id, "error": (t.error or "")[:200],
         "user_text": (t.user_text or "")[:120]}
        for t in turns if t.status == "error"
    ]
    eq_conds = [QualityEvent.created_at >= cutoff, QualityEvent.kind == "edit_resend"]
    econd = _scope_cond(QualityEvent, user)
    if econd is not None:
        eq_conds.append(econd)
    edits = db.scalars(
        select(QualityEvent).where(*eq_conds).order_by(QualityEvent.id.desc()).limit(200)
    ).all()
    # 编辑重发事件带 goal_id：取该目标最近被重发的用户消息文本作为证据
    edit_rows = [
        {"event_id": e.id, "goal_id": e.goal_id, "target_type": e.target_type,
         "target_id": e.target_id, "detail": e.detail if isinstance(e.detail, dict) else {}}
        for e in edits
    ]
    return {
        "window_hours": hours,
        "turn_count": len(turns),
        "turn_errors": errors[:20],
        "edit_resends": edit_rows[:20],
        "edit_resend_count": len(edits),
        "turn_error_count": len(errors),
    }


def _heuristic_prompt_proposal(evidence: dict) -> dict | None:
    edits = _int(evidence.get("edit_resend_count"))
    errors = _int(evidence.get("turn_error_count"))
    if not edits and not errors:
        return None
    parts: list[str] = []
    title_parts: list[str] = []
    if edits:
        title_parts.append("减少用户纠偏")
        parts.append(
            f"- 最近 {evidence.get('window_hours', 168)} 小时内出现 {edits} 次用户编辑重发（说明首轮回答偏离用户预期）："
            "回答前先确认用户指的是哪个实验/指标/目标；不确定时先提一个澄清问题，或先用一句话复述你的理解再展开。"
        )
    if errors:
        title_parts.append("降低对话失败")
        parts.append(
            f"- 出现 {errors} 次对话轮次失败（工具调用或模型请求出错）：调用工具前先校验必填参数与目标状态；"
            "失败后不要盲目重试，先读取错误信息并改用只读方式核实，再决定下一步。"
        )
    return {
        "title": "：".join(title_parts) + "（规则补充）",
        "hypothesis": (
            f"窗口内编辑重发 {edits} 次、对话失败 {errors} 次；补充上述约束规则可减少"
            "答非所问与工具误用，且不改变现有能力边界。"
        ),
        "patch": "【自进化规则补充】\n" + "\n".join(parts),
    }


def _llm_prompt_proposal(db: Session, user, settings, transport, evidence: dict) -> dict | None:
    """尝试用用户自己的模型生成更具体的提示词补充规则；任何失败返回 None 走启发式。"""
    try:
        from app.services import agent as agent_svc

        if not agent_svc.agent_roles_enabled(settings):
            return None
        cfg = agent_svc._cfg(db, user.id)
        opts = agent_svc.resolve_options(cfg, settings)
        if agent_svc.missing_config_detail(cfg, opts):
            return None
        base_url, model, api_key = agent_svc.resolve_credentials(db, user, settings)
        client = agent_svc.make_client(settings, base_url, api_key, model, transport=transport,
                                        fallback_models=opts.get("fallback_models"))
        system = (
            "你是 AutoResearch 平台的自进化优化器。根据最近的质量信号，提出一条可以追加到"
            "“协调者系统提示词”末尾的补充规则，用于减少用户纠偏/对话失败。"
            "只输出 JSON：{\"title\": \"...\", \"hypothesis\": \"...\", \"patch\": \"...\"}。"
            "patch 必须是不超过 200 字的中文规则文本，不要包含任何密钥或用户隐私。"
        )
        user_msg = (
            "质量信号证据（JSON）：\n" + str(evidence)[:3000]
        )
        res = client.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user_msg}],
            temperature=0.2, max_tokens=600,
        )
        data = _decode_json_text(res.get("content"))
        title = str(data.get("title") or "").strip()
        patch = str(data.get("patch") or "").strip()
        if not title or not patch:
            return None
        return {
            "title": title[:120],
            "hypothesis": str(data.get("hypothesis") or "").strip()[:500],
            "patch": "【自进化规则补充】\n" + patch,
        }
    except Exception:  # noqa: BLE001 LLM 不可用/格式异常时退回启发式
        log.info("llm prompt proposal failed; fallback to heuristic", exc_info=True)
        return None


def _existing_draft(db: Session, firm_id, layer: str, title: str, target: str = "") -> ImprovementProposal | None:
    conds = [ImprovementProposal.layer == layer, ImprovementProposal.status == "draft",
             ImprovementProposal.title == title]
    if firm_id is None:
        conds.append(ImprovementProposal.firm_id.is_(None))
    else:
        conds.append(ImprovementProposal.firm_id == firm_id)
    if target:
        conds.append(ImprovementProposal.target == target)
    return db.scalar(select(ImprovementProposal).where(*conds).limit(1))


def generate_prompt_proposals(db: Session, user, settings, transport=None, *,
                              hours: int = 168) -> dict:
    """P1：从近窗口质量信号生成提示词优化候选（LLM 优先，失败退回启发式）。"""
    evidence = _evidence_window(db, user, hours)
    if not evidence["edit_resend_count"] and not evidence["turn_error_count"]:
        raise HTTPException(status_code=422, detail="窗口内没有足够的质量信号（编辑重发 / 对话失败）")
    created: list[ImprovementProposal] = []
    source = "heuristic"
    candidate = _llm_prompt_proposal(db, user, settings, transport, evidence)
    if candidate is not None:
        source = "llm"
    if candidate is None:
        candidate = _heuristic_prompt_proposal(evidence)
    if candidate is None:
        raise HTTPException(status_code=422, detail="没有可生成的提示词提案")
    firm_id = getattr(user, "firm_id", None)
    existing = _existing_draft(db, firm_id, "prompt", candidate["title"])
    if existing is not None:
        return {"items": [proposal_dto(existing)], "created": 0, "evidence": evidence}
    row = create_proposal(
        db, firm_id=firm_id, user_id=user.id, layer="prompt",
        target="agent_config.system_prompt", title=candidate["title"],
        hypothesis=candidate["hypothesis"], patch=candidate["patch"],
        evidence=evidence, source=source,
    )
    db.commit()
    created.append(row)
    return {"items": [proposal_dto(r) for r in created], "created": len(created), "evidence": evidence}


# ---------- P1：离线回放评测 ----------

def _response_summary(resp) -> dict:
    """从 OpenAI 响应体或归一化响应 dict 提取可比较的摘要。"""
    if not isinstance(resp, dict):
        return {"ok": False, "chars": 0, "tool_calls": 0}
    # 归一化响应 {content, tool_calls, ...}
    if "content" in resp and "choices" not in resp:
        text = content_text(resp.get("content"))
        tcs = resp.get("tool_calls") or []
        return {"ok": bool(text.strip() or tcs), "chars": len(text.strip()), "tool_calls": len(tcs)}
    choices = resp.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        msg = choices[0].get("message") if isinstance(choices[0].get("message"), dict) else {}
        text = content_text(msg.get("content"))
        tcs = msg.get("tool_calls") or []
        return {"ok": bool(text.strip() or tcs), "chars": len(text.strip()), "tool_calls": len(tcs)}
    return {"ok": False, "chars": 0, "tool_calls": 0}


def _replay_samples(db: Session, user, limit: int) -> list[dict]:
    conds = [
        ChatTurn.kind == "coordinator",
        ChatTurn.status.in_(("done", "error")),
        LLMRequestLog.round_no == 1,
        LLMRequestLog.attempt_no == 1,
    ]
    cond = _scope_cond(ChatTurn, user)
    if cond is not None:
        conds.append(cond)
    rows = db.execute(
        select(ChatTurn, LLMRequestLog)
        .join(LLMRequestLog, LLMRequestLog.turn_id == ChatTurn.id)
        .where(*conds)
        .order_by(ChatTurn.id.desc())
        .limit(max(limit * 3, limit))
    ).all()
    samples: list[dict] = []
    seen: set[int] = set()
    for turn, log_row in rows:
        if turn.id in seen:
            continue
        body = log_row.request_body if isinstance(log_row.request_body, dict) else {}
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            continue
        if not any(isinstance(m, dict) and str(m.get("role") or "") == "system" for m in messages):
            continue
        seen.add(turn.id)
        samples.append({
            "turn_id": turn.id,
            "goal_id": turn.target_id,
            "messages": messages,
            "baseline": _response_summary(log_row.response_body),
            "user_text": (turn.user_text or "")[:100],
        })
        if len(samples) >= limit:
            break
    return samples


def _with_candidate(messages: list[dict], patch: str) -> list[dict]:
    out = [dict(m) for m in messages if isinstance(m, dict)]
    for m in out:
        if str(m.get("role") or "") == "system":
            m["content"] = (content_text(m.get("content")).rstrip() + "\n\n" + patch).strip()
            return out
    out.insert(0, {"role": "system", "content": patch})
    return out


def replay_proposal(db: Session, user, proposal_id: int, settings, transport=None, *,
                    limit: int | None = None) -> dict:
    """P1：把提案的补丁拼进历史真实请求重跑，对比原始响应（离线回放）."""
    from app.services import agent as agent_svc

    row = get_proposal(db, user, proposal_id)
    patch = str(row.patch or "").strip()
    if not patch:
        raise HTTPException(status_code=422, detail="提案内容为空，无法回放")
    if not agent_svc.agent_roles_enabled(settings):
        raise HTTPException(status_code=409, detail="AGENT_NOT_CONFIGURED: 未启用 Agent 模型")
    cfg = agent_svc._cfg(db, user.id)
    opts = agent_svc.resolve_options(cfg, settings)
    missing = agent_svc.missing_config_detail(cfg, opts)
    if missing:
        raise HTTPException(status_code=409, detail=missing)
    base_url, model, api_key = agent_svc.resolve_credentials(db, user, settings)
    client = agent_svc.make_client(settings, base_url, api_key, model, transport=transport,
                                        fallback_models=opts.get("fallback_models"))
    limit = max(1, min(20, _int(limit or getattr(settings, "evolution_max_replay_cases", 8)) or 8))
    samples = _replay_samples(db, user, limit)
    results: list[dict] = []
    for s in samples:
        candidate_msgs = _with_candidate(s["messages"], patch)
        entry = {
            "turn_id": s["turn_id"], "goal_id": s["goal_id"],
            "baseline": s["baseline"], "candidate": None, "error": "",
        }
        try:
            res = client.chat(candidate_msgs, temperature=0.0, max_tokens=400)
            cand = _response_summary({"content": res.get("content"), "tool_calls": res.get("tool_calls")})
            cand["finish_reason"] = res.get("finish_reason")
            cand["model"] = res.get("model")
            entry["candidate"] = cand
        except LLMError as exc:
            entry["error"] = str(getattr(exc, "message", exc))[:300]
        except Exception as exc:  # noqa: BLE001 单条失败不影响其余样本
            entry["error"] = str(exc)[:300]
        results.append(entry)

    def _agg(items: list[dict], key: str) -> dict:
        valid = [i[key] for i in items if isinstance(i.get(key), dict)]
        n = len(valid)
        if not n:
            return {"count": 0, "ok_rate": None, "avg_chars": None, "tool_call_rate": None}
        ok_rate = round(100.0 * sum(1 for v in valid if v.get("ok")) / n, 2)
        avg_chars = round(sum(int(v.get("chars") or 0) for v in valid) / n, 1)
        tool_rate = round(100.0 * sum(1 for v in valid if v.get("tool_calls")) / n, 2)
        return {"count": n, "ok_rate": ok_rate, "avg_chars": avg_chars, "tool_call_rate": tool_rate}

    baseline = _agg(results, "baseline")
    candidate = _agg(results, "candidate")
    summary = {
        "ran_at": local_str(utcnow()),
        "sample_count": len(samples),
        "errors": sum(1 for r in results if r["error"]),
        "baseline": baseline,
        "candidate": candidate,
        "delta": {
            "ok_rate": None if (baseline["ok_rate"] is None or candidate["ok_rate"] is None)
            else round(candidate["ok_rate"] - baseline["ok_rate"], 2),
            "avg_chars": None if (baseline["avg_chars"] is None or candidate["avg_chars"] is None)
            else round(candidate["avg_chars"] - baseline["avg_chars"], 1),
        },
        "samples": results,
    }
    row.eval = summary
    db.commit()
    return {"proposal": proposal_dto(row), "eval": summary}


# ---------- P2：工具 / 工作流候选 ----------

def generate_tool_proposals(db: Session, user, settings=None, transport=None, *,
                            hours: int = 168) -> dict:
    """P2：从工具失败、派发失败信号生成工具/工作流候选提案（启发式，先提议不改代码）。"""
    hours = max(1, min(720, _int(hours) or 168))
    cutoff = utcnow() - timedelta(hours=hours)
    firm_id = getattr(user, "firm_id", None)

    # 1) 统计工具调用与失败
    conds = [ChatTurn.created_at >= cutoff]
    cond = _scope_cond(ChatTurn, user)
    if cond is not None:
        conds.append(cond)
    rows = db.execute(
        select(ChatTurnEvent.data).join(ChatTurn, ChatTurn.id == ChatTurnEvent.turn_id).where(
            *conds, ChatTurnEvent.type.in_(("tool_call", "tool_result")),
        ).limit(5000)
    ).all()
    tool_counts: dict[str, dict] = {}
    for (data,) in rows:
        if not isinstance(data, dict):
            continue
        name = str(data.get("name") or "").strip()
        if not name:
            continue
        item = tool_counts.setdefault(name, {"name": name, "calls": 0, "results": 0, "failures": 0, "error_sample": ""})
        if "ok" in data:
            item["results"] += 1
            if data.get("ok") is False:
                item["failures"] += 1
                if not item["error_sample"]:
                    item["error_sample"] = str(data.get("summary") or data.get("error") or data.get("output") or "")[:160]
        else:
            item["calls"] += 1

    created: list[ImprovementProposal] = []
    for name, item in sorted(tool_counts.items(), key=lambda kv: -kv[1]["failures"]):
        if item["failures"] < 1:
            continue
        rate = round(100.0 * item["failures"] / max(1, item["results"]), 1)
        title = f"工具 {name} 失败率 {rate}%：补充参数校验与失败提示"
        target = name
        existing = _existing_draft(db, firm_id, "tool", title, target)
        if existing is not None:
            created.append(existing)
            continue
        probe = (
            f"【工具候选提案】\n"
            f"工具 `{name}` 近 {hours} 小时调用 {item['calls']} 次、有结果 {item['results']} 次、失败 {item['failures']} 次（{rate}%）。\n"
            f"失败样例：{item['error_sample'] or '（无错误文本）'}\n"
            f"建议：为该工具补充入参校验与更明确的失败说明（先改工具描述/返回文案，再决定是否改实现代码）。"
        )
        row = create_proposal(
            db, firm_id=firm_id, user_id=user.id, layer="tool", target=target, title=title,
            hypothesis=f"工具 `{name}` 的失败集中在参数/返回处理；先补充提示与校验可降低失败率。",
            patch=probe,
            evidence={"tool": name, "calls": item["calls"], "results": item["results"],
                      "failures": item["failures"], "failure_rate_pct": rate,
                      "error_sample": item["error_sample"], "window_hours": hours},
            source="heuristic",
        )
        created.append(row)

    # 2) 派发失败 → 工作流候选
    eq_conds = [QualityEvent.created_at >= cutoff, QualityEvent.kind == "dispatch_failed"]
    econd = _scope_cond(QualityEvent, user)
    if econd is not None:
        eq_conds.append(econd)
    dispatch_failed = _int(db.scalar(select(func.count()).select_from(QualityEvent).where(*eq_conds)))
    if dispatch_failed:
        title = f"实验派发失败 {dispatch_failed} 次：增加派发前环境预检"
        existing = _existing_draft(db, firm_id, "workflow", title, "dispatch")
        if existing is not None:
            created.append(existing)
        else:
            row = create_proposal(
                db, firm_id=firm_id, user_id=user.id, layer="workflow", target="dispatch", title=title,
                hypothesis="派发前先校验训练环境与项目配置，可减少派发失败与退避重试。",
                patch=(
                    "【工作流候选提案】\n"
                    f"近 {hours} 小时派发失败 {dispatch_failed} 次。建议在 start_experiment 前增加一次只读预检："
                    "检查训练环境可达性、项目契约状态与工作区目录，再提交训练。"
                ),
                evidence={"dispatch_failed": dispatch_failed, "window_hours": hours},
                source="heuristic",
            )
            created.append(row)

    if not created:
        raise HTTPException(status_code=422, detail="窗口内没有工具失败或派发失败信号")
    db.commit()
    return {"items": [proposal_dto(r) for r in created], "created": len(created)}
