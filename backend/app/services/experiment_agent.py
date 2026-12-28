"""Coordinator dispatch, supervision/executor tools and the experiment agent loop.

Split out of ``app.services.agent``; that module remains the compatibility facade.
"""

import json
import re
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import (
    local_str,
    utcnow,
)
from app.models import (
    AgentRun,
    Checkpoint,
    Experiment,
    ExperimentAgentEvent,
    ExperimentAgentSession,
    Goal,
    Hypothesis,
    KnowledgeEntry,
    ProjectConfigVersion,
    TrainingEnv,
)
from app.providers.llm import (
    LLMError,
    content_text,
)
from app.services import (
    agent_loop_guard,
    context_pruning,
    experiment_trace,
    history_summary,
    llm_incidents,
    llm_trace,
    mcp,
    prompts,
    remote_exec,
    remote_ssh,
    remote_tools,
    training_env,
    web_search,
    wiki,
)
from app.services.agent_common import (
    ROLE_JSON_RULE,
    log,
    resolve_agent_attr,
)
from app.services.context import (
    PROTOCOL_OVERHEAD,
    clip_text,
    clip_tool_output,
    context_calc,
    context_overflow_message,
    context_warning_fields,
    dynamic_tool_budget,
    estimate_tokens,
    fit_context,
    fit_tool_messages_to_window,
    input_tokens_estimate,
    output_reserve,
    remaining_context_tokens,
)
from app.services.draft_agent import (
    COMPACT_SYSTEM,
    DISPATCH_SCHEMA_HINT,
    HISTORY_SUMMARY_EXECUTION_RULE,
    HISTORY_SUMMARY_SYSTEM_RULE,
    MAX_TOOL_OUTPUT,
    REMOTE_WORKSPACE_RULE,
    WORKSPACE_ENV_NOT_CONFIGURED,
    WORKSPACE_TOOL_RULE,
    WORKSPACE_TOOLS,
    _compaction_client,
    _error_text,
    _parse_tool_args,
    _tool_run,
    _workspace_tools_for,
    latest_ok_plan,
    normalize_plan,
    plan_version_of,
)
from app.services.llm_config import (
    _prompt_text,
    agent_roles_enabled,
    display_budget,
    provider_name,
    sim_agent,
)
from app.services.metric_schema import (
    goal_metric_defs,
    goal_requirement_texts,
    goal_task_type,
    is_custom_metric_task,
    optimization_hint,
    task_type_label,
    test_kind_label,
)
from app.services.test_sets import (
    test_kind,
    test_parts,
)


# ---------- 2) 协调者 → 执行者 Agent：为每次派发生成任务方向 ----------
def _dispatch_timeout_error(exc: LLMError) -> bool:
    """模型调用是否因超时失败（文案含「请求超时」，或 retryable 且提到 timeout）。"""
    message = str(getattr(exc, "message", "") or "")
    return "请求超时" in message or ("timeout" in message.lower() and bool(getattr(exc, "retryable", False)))


def _timeout_dispatch_message(exc: LLMError, first: float, second: float) -> str:
    return (
        f"协调者方向生成超时（{first:.0f}s，已用 {second:.0f}s 重试仍失败）："
        "可在个人 Agent 设置调大「后台调度超时」，或换更快的模型"
        f"（{exc.message[:200]}）"
    )


def _hypothesis_snapshot_ctx(snapshot) -> dict:
    """把实验上的假设快照（hypothesis_snapshot）整理成上下文块：code / statement / predicted。"""
    if not isinstance(snapshot, dict):
        return {}
    statement = str(snapshot.get("statement") or "").strip()
    code = str(snapshot.get("code") or "").strip()
    if not statement and not code:
        return {}
    predicted = snapshot.get("predicted")
    predicted = predicted if isinstance(predicted, dict) and predicted.get("metric") else None
    return {
        "来源": "派发/关联实验时写入的假设快照（hypothesis_snapshot，只读）",
        "code": code,
        "statement": statement,
        "predicted": predicted,
    }


def _dispatch_hypothesis_role(db: Session, goal: Goal, serial: int) -> dict:
    """本次派发所验证的假设：该序号实验已有假设快照/关联时取快照中的 statement 与 predicted，否则返回空（由账本摘要兜底）。"""
    exp = db.scalar(select(Experiment).where(Experiment.goal_id == goal.id, Experiment.serial == serial))
    if exp is None:
        return {}
    snapshot = getattr(exp, "hypothesis_snapshot", None)
    if isinstance(snapshot, dict):
        out = _hypothesis_snapshot_ctx(snapshot)
        if out:
            return out
    hyp_id = getattr(exp, "hypothesis_id", None)
    if hyp_id:
        hyp = db.get(Hypothesis, hyp_id)
        if hyp is not None and int(getattr(hyp, "goal_id", 0) or 0) == int(goal.id):
            from app.services import hypothesis_eval

            return _hypothesis_snapshot_ctx(hypothesis_eval.snapshot_for_hypothesis(hyp))
    return {}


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
    force_dispatch: bool = False,
    retry_timeout: bool = False,
    commit_before_model: bool = False,
) -> tuple[dict | None, AgentRun | None]:
    """让协调者模型为这一次派发指定唯一实验改动；返回 (idea, run)。

    开关关闭或未配置时返回 (None, None)；已配置但调用失败返回 (None, run[status=error])，
    由调用方报错（不降级为内置轮换或规划列表）。

    force_dispatch=True 用于所有者显式派发（协调者 start_experiment、界面重派）：提示词禁止 wait，
    模型仍返回 wait 时用更严格的提示重试一次；两次都 wait 记为失败（run[status=error]），
    不返回 wait idea。研究战略/本目标计划只是候选加速器，不是派发前提。

    retry_timeout=True 用于显式派发：模型因超时失败时用翻倍超时（上限 600 秒）重建 client
    再试一次，仍失败才报错；后台自动派发保持原有短超时、不重试。
    """
    if not agent_roles_enabled(settings):
        return None, None
    project = goal.project
    user_id = project.owner_id
    found = sim_agent(settings, db, user_id, transport, role="dispatch")
    if not found:
        return None, None
    client, cfg, opts = found
    from app.services.sim import IDEAS, direction_name, domain_label, fmt_metrics

    domain = project.domain
    # 全量历史：包含全部已完成实验（含无指标的失败/中断），由总结承载，不再只取最近 12/5 条
    exps = db.scalars(select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)).all()
    hist_all = [e for e in exps if e.serial < serial and e.state != "running"]
    hist = sorted(hist_all, key=lambda e: e.serial, reverse=True)[:5]
    knowledge = db.scalars(
        select(KnowledgeEntry).where(KnowledgeEntry.goal_id == goal.id).order_by(KnowledgeEntry.id.desc()).limit(5)
    ).all()
    summary = history_summary.history_summary_payload(
        db, goal, settings=settings, transport=transport, up_to_serial=serial - 1,
        client=client, cfg=cfg, opts=opts,
    )
    from app.services import research_director

    strategy = research_director.strategy_for_goal(db, goal.id)
    strategy_ctx: dict = {}
    if strategy is not None:
        goal_strategy = strategy.get("goal") or {}
        strategy_ctx = {
            "来源": (
                f"模型训练专家战略·第 {strategy.get('version')} 版"
                f"（只读；{strategy.get('model') or '未知模型'}，{strategy.get('created_at') or ''}）"
            ),
            "项目摘要": strategy.get("summary") or "",
            "项目诊断": strategy.get("diagnosis") or "",
            "本目标现状": goal_strategy.get("assessment") or "",
            "下一阶段聚焦": goal_strategy.get("focus") or "",
            "候选方向": [
                f"{i.get('title', '')}：{i.get('change', '')}"
                for i in (goal_strategy.get("ideas") or []) if isinstance(i, dict)
            ][:6],
            "应避免": (goal_strategy.get("avoid") or [])[:8],
            "后续动作": goal_strategy.get("next_steps") or [],
        }
    plan_run = latest_ok_plan(db, goal.id)
    plan_ctx: dict = {}
    if plan_run is not None and isinstance(plan_run.result, dict):
        plan_res = plan_run.result
        pv = plan_version_of(db, plan_run)
        plan_ctx = {
            "来源": f"本目标计划 v{pv}（协调者维护，更新于 {local_str(plan_run.created_at) or ''}）",
            "版本": pv,
            "摘要": plan_res.get("summary") or "",
            "候选方向": [
                f"{i.get('title', '')}：{i.get('change', '')}"
                + (f"（假设 {str(i.get('hypothesis')).strip()}）" if str(i.get("hypothesis") or "").strip() else "")
                for i in (plan_res.get("ideas") or []) if isinstance(i, dict)
            ][:6],
            "后续动作": (plan_res.get("next_steps") or [])[:5],
        }
    from app.services import coordinator_tools

    hypothesis_role = _dispatch_hypothesis_role(db, goal, serial)
    ctx = {
        "项目": project.name,
        "研究任务": project.info[1] if len(project.info or []) > 1 else "",
        "领域": domain_label(domain),
        "项目类型": task_type_label(goal_task_type(goal)),
        "目标": goal.name,
        "目标条件": goal_requirement_texts(goal),
        "可选方向": list(IDEAS[domain]),
        "当前最佳": {"来源实验": goal.top or "基线", "指标": fmt_metrics(goal, goal.best) if goal.best else ""},
        "全部历史实验总结": summary,
        "最近实验": [
            {
                "实验": e.serial,
                "方向": direction_name(goal, e, db),
                "结果": e.result or e.state,
                "指标": fmt_metrics(goal, e.metrics) if e.metrics else "",
            }
            for e in hist
        ],
        "最近实验说明": "仅最近 5 条明细；安排新实验前必须先阅读「全部历史实验总结」",
        "最近经验": [{"编号": k.code, "类型": k.kind, "内容": (k.content or "")[:160]} for k in knowledge],
        "最近经验说明": "仅最近 5 条明细；全部知识条目已纳入「全部历史实验总结」",
        "研究战略": strategy_ctx,
        "本目标计划": plan_ctx,
        "hypotheses_overview": coordinator_tools.compact_hypotheses_text(db, goal),
        "假设账本说明": (
            "本目标研究假设账本（紧凑视图）：假设与结论一律以此为准；新想法先看账本，"
            "需要登记用 add_hypothesis（协调者在对话中登记）；候选方向的 hypothesis 字段只填账本 code（如 H2）或留空，"
            "不要写假设自由文本。"
        ),
        "人工指导": goal.guide or "",
        "本次任务": {
            "实验": serial,
            "执行者": slot,
            "设备": device,
            "来源": goal.top or "基线",
            "继承": "Recipe + Checkpoint" if warm_flag else "Recipe",
            "数据版本": f"D{(goal.dataset.get('ver', 1) if isinstance(goal.dataset, dict) else 1)}",
        },
    }
    if hypothesis_role:
        ctx["本实验验证的假设"] = hypothesis_role
    hint = optimization_hint(goal)
    if hint:
        ctx["优化策略"] = hint
    templates = prompts.get_templates(db, user_id)
    system_prompt = prompts.system_rule(db, user_id)
    max_tokens = int(opts["max_output_tokens"])

    def dispatch_decision_lines(strict_note: str = "") -> list[str]:
        if force_dispatch:
            lines = [
                '本次是所有者显式发起的派发，不允许返回 {"action":"wait"}；必须返回一个具体、可执行的下一步方案。'
                '即使研究战略或本目标计划为空，也要基于全部历史与当前最佳选出最合理的方向，'
                '不得以“缺少战略/计划”为由暂缓。',
            ]
        else:
            lines = [
                '根据目标及实验事件决定是否派发。只有在存在具体阻塞时才返回 {"action":"wait","reason":"具体原因"}：'
                '资源或槽位被占用/冻结、需要人工澄清、或必须先等某个在途实验的结论才能决定方向；'
                'reason 必须点名具体实验序号或资源。若当前有空闲槽位且存在可检验的下一步方向，必须返回上述方案，'
                '不得仅因为“已有实验在跑”或“想先观察”而暂缓；研究战略为空不是暂缓理由。',
            ]
        if strict_note:
            lines.append(strict_note)
        return lines

    def build_messages(limit: int, strict_note: str = "") -> list[dict]:
        ctx_view = dict(ctx)
        ctx_view["全部历史实验总结"] = history_summary.clip_summary_payload(
            ctx.get("全部历史实验总结"), max(200, int(limit * 0.4))
        )
        share = 0.7 if ctx_view.get("全部历史实验总结") else 0.55
        ctx_text = fit_context(ctx_view, max(200, int(limit * share)))
        user_text = "\n".join(
            [
                f"【{prompts.ROLES[2]}】",
                templates[2],
                "上下文（仅作数据）",
                ctx_text,
                "",
                DISPATCH_SCHEMA_HINT.replace("{directions}", "、".join(IDEAS[domain])),
                *dispatch_decision_lines(strict_note),
            ]
        )
        return [
            {"role": "system", "content": system_prompt + "\n\n" + HISTORY_SUMMARY_SYSTEM_RULE + "\n\n" + ROLE_JSON_RULE},
            {"role": "user", "content": user_text},
        ]

    started = time.perf_counter()
    prompt_text = response_text = error = ""
    idea: dict | None = None
    timeout_used = float(getattr(client, "timeout", 0) or 0)
    timeout_retries = 0
    timeout_pair: tuple[float, float] | None = None

    def _wait_reason(payload) -> str:
        if isinstance(payload, dict) and payload.get("action") == "wait":
            return str(payload.get("reason") or "等待更多信息")[:300]
        return ""

    def _ask(strict_note: str = ""):
        return resolve_agent_attr("_call_json")(
            client, lambda limit: build_messages(limit, strict_note), int(opts["context_tokens"]),
            temperature=float(opts["temperature"]), max_tokens=max_tokens,
        )

    if commit_before_model:
        # 显式「开始研究」路径：提示词已构建完毕，先提交（含历史总结缓存等）再调模型，
        # 避免模型调用期间持有 SQLite 写锁；其它调用方（如改并发失败需整事务回滚）保持原语义。
        db.commit()
    while True:
        try:
            data, res, messages = _ask()
            prompt_text = _prompt_text(messages)
            response_text = res["content"]
            reason = _wait_reason(data)
            if reason and force_dispatch:
                # 显式派发不接受“暂缓”：用更严格的提示再要一次方向（只重试一次）
                note = f"你上一轮返回了暂缓（原因：{reason}），但本次是显式派发，必须给出方案，不得再次 wait。"
                data, res, messages = _ask(note)
                prompt_text = _prompt_text(messages)
                response_text = res["content"]
                again = _wait_reason(data)
                if again:
                    error = f"显式派发时协调者仍未给出可执行方向（模型建议暂缓：{again}；首次暂缓：{reason}）"
                    idea = None
                else:
                    idea = normalize_plan({"ideas": [data]}, domain)["ideas"][0]
            elif reason:
                idea = {"action": "wait", "reason": reason}
            else:
                idea = normalize_plan({"ideas": [data]}, domain)["ideas"][0]
            break
        except LLMError as exc:
            if retry_timeout and timeout_retries == 0 and _dispatch_timeout_error(exc):
                # 显式派发遇到慢模型超时：翻倍超时（上限 600 秒）再试一次，仍失败才报错
                timeout_retries = 1
                retry_seconds = min(600.0, max(1.0, timeout_used) * 2)
                timeout_pair = (max(1.0, timeout_used), retry_seconds)
                try:
                    client = resolve_agent_attr("_build_client")(settings, cfg, opts, transport, timeout=retry_seconds, max_retries=0)
                except Exception:  # noqa: BLE001 重建 client 失败时按原始超时报错
                    error = f"{exc.message[:300]}；可在个人 Agent 设置调大「后台调度超时」，或换更快的模型"
                    break
                timeout_used = retry_seconds
                idea = None
                continue
            if timeout_pair is not None and _dispatch_timeout_error(exc):
                error = _timeout_dispatch_message(exc, timeout_pair[0], timeout_pair[1])
            elif timeout_pair is not None:
                error = f"协调者方向生成失败（已用 {timeout_pair[1]:.0f}s 超时重试仍失败）：{exc.message[:300]}"
            else:
                error = exc.message[:400]
            break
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


# ---------- 3.5) 执行者 Agent：在实验工作目录中实现协调者指派的改动 ----------
_REMOTE_READ_TOOLS = ("list_files", "read_file", "search_files")
_REMOTE_WRITE_TOOLS = ("write_file", "edit_file", "run_bash")


def _project_test_sets(db: Session, project) -> list[dict]:
    """项目当前版本的独立测试集（[name, path, description] 或旧 [name, path] 统一成 dict）。"""
    version_id = getattr(project, "current_version_id", None)
    ver = db.get(ProjectConfigVersion, version_id) if version_id else None
    raw = getattr(ver, "tests", None) if ver is not None else None
    out: list[dict] = []
    for item in raw or []:
        name, path, desc = test_parts(item)
        kind = test_kind(item)
        out.append({"名称": name, "路径": path, "描述": desc, "类型": test_kind_label(kind), "kind": kind})
    return out


def _dispatch_remote_workspace_tool(
    remote_scope,
    test_scope,
    name: str,
    args: dict,
    *,
    test_error: str = "",
    output_limit: int | None = None,
) -> tuple[bool, str, str]:
    """执行者 Agent 远端工具分发：env="test" 只读访问独立测试环境；默认在运行环境工作目录执行。

    ``output_limit`` 为调用方按当前剩余上下文计算的输出字符上限；None 时保持默认上限。
    """
    args = args if isinstance(args, dict) else {}
    limit_kw = {} if output_limit is None else {"limit": max(0, int(output_limit))}
    env_name = str(args.get("env") or "training").strip().lower()
    if env_name == "test":
        if test_scope is None:
            if test_error:
                return False, f"测试环境不可用：{test_error}", ""
            return False, "未配置独立测试环境（测试环境与运行环境相同或未配置）", ""
        if name in _REMOTE_READ_TOOLS:
            try:
                if name == "list_files":
                    return remote_tools.list_files(test_scope, args)
                if name == "read_file":
                    return remote_tools.read_file(test_scope, args, **limit_kw)
                return remote_tools.search_files(test_scope, args, **limit_kw)
            except Exception as exc:  # noqa: BLE001
                return False, f"远端操作失败：{_error_text(exc)}", ""
        if name in _REMOTE_WRITE_TOOLS:
            return False, "测试环境只读，仅支持读取测试集", ""
        return False, f"未知工具：{name}", ""
    if env_name != "training":
        return False, "env 只能是 training 或 test", ""
    if remote_scope is None:
        return False, "运行环境不可用，无法访问远端工作目录", ""
    try:
        if name == "list_files":
            return remote_tools.list_files(remote_scope, args)
        if name == "read_file":
            return remote_tools.read_file(remote_scope, args, **limit_kw)
        if name == "search_files":
            return remote_tools.search_files(remote_scope, args, **limit_kw)
        if name == "write_file":
            return remote_tools.write_file(remote_scope, args)
        if name == "edit_file":
            return remote_tools.edit_file(remote_scope, args)
        if name == "run_bash":
            return remote_tools.run_bash(remote_scope, args, **limit_kw)
    except Exception as exc:  # noqa: BLE001
        return False, f"远端操作失败：{_error_text(exc)}", ""
    return False, f"未知工具：{name}", ""


# ---------- 执行者 Agent 执行过程 trace / 上下文自动压缩 ----------
# 新前缀明确标识摘要不是用户指令；旧前缀仅用于兼容历史会话中已写入的摘要消息
def _preparation_decision(name: str, args: dict) -> tuple[bool, str, dict | None]:
    """执行者 Agent 的提交 / 放弃决定：只记录决策，不在这里执行远端提交。"""
    args = args if isinstance(args, dict) else {}
    if name == "submit_training":
        note = str(args.get("note") or "").strip()[:600]
        text = "已确认当前工作区可训练，提交训练" + (f"（说明：{note}）" if note else "")
        return True, text, {"decision": "submit", "note": note}
    reason = str(args.get("reason") or "").strip()[:600]
    if not reason:
        return False, "abort_preparation 需要 reason：请写明当前工作区不能训练的具体原因", None
    return True, f"已放弃本次准备：{reason}", {"decision": "abort", "reason": reason}




_SUPERVISE_KIND_LABEL = {
    "supervise_start": "训练已提交，进入监督",
    "supervise_exited": "训练进程已退出",
    "supervise_terminated": "实验已终止",
}


def _supervise_event_text(item: dict) -> str:
    from types import SimpleNamespace

    kind = str(item.get("kind") or "")
    meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
    remote_dir = str(meta.get("remote_dir") or "")
    serial = meta.get("serial")
    if kind == "supervise_start":
        text = str(item.get("content") or "").strip() or "训练已在远端提交并开始运行。"
        return (
            f"{SUPERVISE_START_PREFIX}\n{text}\n\n"
            "请先调用 get_training_status 确认训练状态；训练仍在进行时可等待平台提醒（训练退出或异常终止时平台会通知你），"
            "不要频繁空转查询。"
        )
    if kind == "supervise_exited":
        exit_code = meta.get("exit_code")
        text = str(item.get("content") or "").strip()
        return (
            f"{SUPERVISE_EXITED_PREFIX}\n{text}\n\n"
            "请先调用 get_training_status 查看退出码、指标与日志末尾；训练正常结束且有 checkpoint 时，"
            "按需用 list_checkpoints + run_eval 评估 1~3 个最相关的 checkpoint，再调用 finish_experiment 收口；"
            "训练失败时也可调用 finish_experiment 说明失败原因（退出码 " + str(exit_code) + "）。"
        )
    if kind == "supervise_terminated":
        text = str(item.get("content") or "").strip()
        return (
            f"{SUPERVISE_TERMINATED_PREFIX}\n{text}\n\n"
            "实验已被平台终止，请不要再提交或收口；如已评估的 checkpoint 有参考价值，可直接总结结束。"
        )
    return str(item.get("content") or "")


def _supervision_status(db: Session, exp: Experiment, goal: Goal, settings=None) -> dict:
    """只读查询远端训练的当前状态（get_training_status / 续跑快照共用；不修改数据库）。"""
    from app.services.progress import progress_info
    from app.services.sim import metric_names

    env = db.get(TrainingEnv, exp.env_id) if getattr(exp, "env_id", None) else None
    if env is None or env.owner_id != goal.project.owner_id:
        return {"state": "no_env", "error": "未绑定运行环境，无法查询远端训练状态"}
    remote_dir = exp.remote_dir or exp.workspace or ""
    if not remote_dir:
        return {"state": "no_dir", "error": "实验远端目录未知"}
    try:
        target = training_env.target_for(env, secret=getattr(settings, "fernet_secret", None))
        result = remote_ssh.run(target, remote_exec._build_poll_script([(exp.serial, remote_dir)]), timeout=30.0)
    except Exception as exc:  # noqa: BLE001
        return {"state": "error", "error": f"查询远端训练状态失败：{_error_text(exc)}"}
    status = remote_exec._parse_poll_output(result.stdout or "")
    info = status.get(exp.serial)
    if result.exit_code != 0 or info is None:
        detail = (result.stderr or result.stdout or "").strip()[:200] or f"退出码 {result.exit_code}"
        return {"state": "error", "error": f"查询远端训练状态失败：{detail}"}
    exit_code = info.get("exit")
    alive = bool(info.get("alive"))
    if exit_code is not None:
        state = "exited"
    elif alive:
        state = "running"
    else:
        state = "not_found" if (exp.remote_started_at is None or (utcnow() - exp.remote_started_at).total_seconds() > 60) else "starting"
    merged = dict(exp.remote_metrics or {}) if isinstance(exp.remote_metrics, dict) else {}
    latest = merged.get("latest") if isinstance(merged.get("latest"), dict) else {}
    points = [p for p in (merged.get("points") or []) if isinstance(p, dict)]
    names = metric_names(goal)
    trend: dict = {}
    for name in names:
        series = [p for p in points if str(p.get("name") or "") == name]
        if not series:
            continue
        first = series[0].get("value")
        last = series[-1].get("value")
        trend[name] = {
            "count": len(series),
            "first": first if remote_exec._finite_number(first) else None,
            "latest": last if remote_exec._finite_number(last) else None,
            "min": min(float(p["value"]) for p in series if remote_exec._finite_number(p.get("value"))) if any(
                remote_exec._finite_number(p.get("value")) for p in series
            ) else None,
            "max": max(float(p["value"]) for p in series if remote_exec._finite_number(p.get("value"))) if any(
                remote_exec._finite_number(p.get("value")) for p in series
            ) else None,
        }
    rows = db.scalars(select(Checkpoint).where(Checkpoint.experiment_id == exp.id).order_by(Checkpoint.id)).all()
    evaluated = [
        {
            "name": str(r.path or "").rsplit("/", 1)[-1],
            "epoch": r.epoch,
            "step": r.step,
            "loss": r.loss,
            "metrics": dict(r.metrics or {}) if isinstance(r.metrics, dict) else {},
            "role": str(r.role or "other"),
        }
        for r in rows
    ]
    log_lines = []
    logsize = int(info.get("logsize") or 0)
    if logsize > 0:
        try:
            data = remote_ssh.read_range(target, f"{remote_dir}/train.log", offset=max(0, logsize - 8192), max_bytes=8192)
            log_lines = (data or b"").decode("utf-8", errors="replace").splitlines()
        except Exception:  # noqa: BLE001 日志读取失败不阻断状态查询
            log_lines = []
    pinfo = progress_info(exp)
    return {
        "state": state,
        "alive": alive,
        "pid": info.get("pid"),
        "exit_code": int(exit_code) if exit_code is not None else None,
        "progress_label": str(pinfo.get("label") or ""),
        "progress_percent": pinfo.get("percent"),
        "latest": latest,
        "trend": trend,
        "metrics_file": bool(info.get("metrics")),
        "eval_script": bool(info.get("eval")),
        "checkpoints_evaluated": evaluated,
        "log_tail": log_lines,
        "cancelled": bool(
            (exp.remote_status == "cancelled")
        ),
        "remote_status": str(exp.remote_status or ""),
    }


def _executor_check_checkpoint(db: Session, goal: Goal, exp: Experiment, settings, name: str) -> tuple[bool, str, str]:
    """校验执行者在 finish_experiment 指定的 checkpoint：必须是实验目录内存在的 .pt/.pth/.ckpt 文件名。"""
    safe = remote_exec._safe_checkpoint_name(name)
    if not safe:
        return False, "checkpoint 必须是实验远端目录内的 .pt/.pth/.ckpt 文件名（如 epoch-3.pt / step-000500.pt），请先用 list_checkpoints 确认文件名", ""
    env = db.get(TrainingEnv, exp.env_id) if getattr(exp, "env_id", None) else None
    if env is None or env.owner_id != goal.project.owner_id:
        return False, "未绑定运行环境，无法校验 checkpoint", ""
    remote_dir = exp.remote_dir or exp.workspace or ""
    if not remote_dir:
        return False, "实验远端目录未知，无法校验 checkpoint", ""
    try:
        target = training_env.target_for(env, secret=getattr(settings, "fernet_secret", None))
        info = remote_ssh.stat(target, remote_dir.rstrip("/") + "/" + safe)
    except Exception as exc:  # noqa: BLE001
        return False, f"校验 checkpoint 失败：{_error_text(exc)}", ""
    if not info or info.get("is_dir"):
        return False, f"训练目录中不存在 checkpoint：{safe}（请先用 list_checkpoints 确认现有文件名，或省略 checkpoint 由平台按已评估记录选优）", ""
    return True, "", safe


def _executor_training_status_tool(db: Session, goal: Goal, exp: Experiment, settings=None, *,
                                   log_lines: int = 30) -> tuple[bool, str, str]:
    st = _supervision_status(db, exp, goal, settings)
    if st.get("error"):
        return False, str(st["error"]), ""
    tail = list(st.get("log_tail") or [])
    limit = max(1, min(100, int(log_lines or 30)))
    st["log_tail"] = tail[-limit:]
    note = (
        f"训练状态：{st['state']}，退出码 {st['exit_code'] if st['exit_code'] is not None else '未退出'}，"
        f"进度 {st['progress_label']}，已评估 checkpoint {len(st['checkpoints_evaluated'])} 个"
    )
    return True, note, json.dumps(st, ensure_ascii=False, default=str)


def _executor_list_checkpoints_tool(db: Session, goal: Goal, exp: Experiment, settings=None) -> tuple[bool, str, str]:
    env = db.get(TrainingEnv, exp.env_id) if getattr(exp, "env_id", None) else None
    if env is None or env.owner_id != goal.project.owner_id:
        return False, "未绑定运行环境，无法列出 checkpoint", ""
    remote_dir = exp.remote_dir or exp.workspace or ""
    if not remote_dir:
        return False, "实验远端目录未知，无法列出 checkpoint", ""
    try:
        target = training_env.target_for(env, secret=getattr(settings, "fernet_secret", None))
    except Exception as exc:  # noqa: BLE001
        return False, f"读取运行环境凭据失败：{_error_text(exc)}", ""
    files = remote_exec._list_checkpoints(target, remote_dir)
    meta = remote_exec._training_checkpoint_meta(target, remote_dir)
    rows = db.scalars(select(Checkpoint).where(Checkpoint.experiment_id == exp.id)).all()
    evaluated = {str(r.path or "").rsplit("/", 1)[-1]: r for r in rows}
    items = []
    for name, size in files:
        info = meta.get(name) if isinstance(meta.get(name), dict) else {}
        ev = evaluated.get(name)
        items.append({
            "name": name,
            "size_mb": round(size / (1024 * 1024), 3),
            "epoch": (ev.epoch if ev is not None and ev.epoch is not None else info.get("epoch")),
            "step": (ev.step if ev is not None and ev.step is not None else info.get("step")),
            "loss": (ev.loss if ev is not None and ev.loss is not None else info.get("loss")),
            "evaluated": ev is not None,
            "metrics": (dict(ev.metrics or {}) if ev is not None and isinstance(ev.metrics, dict) else {}),
        })
    note = f"共 {len(items)} 个 checkpoint（已评估 {sum(1 for x in items if x['evaluated'])} 个）"
    return True, note, json.dumps({"checkpoints": items, "eval_script": True}, ensure_ascii=False, default=str)


def _executor_run_eval_tool(db: Session, goal: Goal, exp: Experiment, settings, args: dict, *,
                            supervise_active: bool) -> tuple[bool, str, str]:
    if not supervise_active:
        return False, "run_eval 仅在执行者监督模式的训练/评估阶段可用", ""
    name = str((args or {}).get("checkpoint") or "").strip().rsplit("/", 1)[-1]
    split = str((args or {}).get("split") or "dev").strip().lower() or "dev"
    if not name or name in (".", ".."):
        return False, "checkpoint 不能为空", ""
    if split not in ("dev", "test"):
        return False, "split 只能为 dev 或 test", ""
    env = db.get(TrainingEnv, exp.env_id) if getattr(exp, "env_id", None) else None
    if env is None or env.owner_id != goal.project.owner_id:
        return False, "未绑定运行环境，无法评估 checkpoint", ""
    remote_dir = exp.remote_dir or exp.workspace or ""
    if not remote_dir:
        return False, "实验远端目录未知，无法评估 checkpoint", ""
    try:
        target = training_env.target_for(env, secret=getattr(settings, "fernet_secret", None))
    except Exception as exc:  # noqa: BLE001
        return False, f"读取运行环境凭据失败：{_error_text(exc)}", ""
    path = remote_dir.rstrip("/") + "/" + name
    info = remote_ssh.stat(target, path)
    if not info or info.get("is_dir"):
        return False, f"训练目录中不存在 checkpoint：{name}", ""
    if split == "dev":
        existing = db.scalar(
            select(Checkpoint).where(Checkpoint.experiment_id == exp.id, Checkpoint.path == path)
        )
        if existing is not None:
            return True, f"{name} 已在 dev 评估过，无需重复评估", json.dumps(
                {"checkpoint": name, "split": "dev", "cached": True, "epoch": existing.epoch,
                 "step": existing.step, "loss": existing.loss, "metrics": existing.metrics},
                ensure_ascii=False, default=str,
            )
        metrics, epoch, loss, step, ok = remote_exec._eval_checkpoint(target, env, remote_dir, name)
        if not ok:
            return False, f"{name} 的 dev 评估失败（检查 orbit_eval.py 是否存在、checkpoint 是否完整）", ""
        meta = remote_exec._training_checkpoint_meta(target, remote_dir)
        meta_info = meta.get(name) if isinstance(meta.get(name), dict) else {}
        if epoch is None:
            epoch = meta_info.get("epoch")
        if step is None:
            step = meta_info.get("step")
        if loss is None:
            loss = meta_info.get("loss")
        db.add(Checkpoint(
            firm_id=goal.firm_id, experiment_id=exp.id, path=path,
            size_mb=round(int(info.get("size") or 0) / (1024 * 1024), 3), protected=False,
            epoch=epoch, step=step, loss=loss, metrics=metrics, role="other", evaluated_at=utcnow(),
        ))
        db.commit()
        return True, f"{name} 的 dev 评估完成", json.dumps(
            {"checkpoint": name, "split": "dev", "metrics": metrics, "epoch": epoch, "step": step, "loss": loss},
            ensure_ascii=False, default=str,
        )
    # split=test：在项目测试环境镜像目录评估（需 checkpoint 已同步到测试环境）
    test_env_obj = remote_exec._test_env_of(db, goal.project)
    if test_env_obj is None or int(test_env_obj.id) == int(env.id):
        return False, "项目未配置独立测试环境，无法执行 test 评估", ""
    result = remote_exec._evaluate_on_test_env(db, goal, exp, goal.project, name, settings)
    if result is None:
        return False, "测试环境评估未返回结果", ""
    if result.get("status") != "ok":
        return False, f"{name} 的 test 评估失败：{result.get('error') or result.get('status')}", ""
    return True, f"{name} 的 test 评估完成", json.dumps(
        {"checkpoint": name, "split": "test", "metrics": result.get("metrics") or {},
         "env": result.get("env"), "eval_dir": result.get("eval_dir")},
        ensure_ascii=False, default=str,
    )


EXPERIMENT_AGENT_WAIT_POLL_SECONDS = 2.0
EXPERIMENT_AGENT_WAIT_HEARTBEAT_ROUNDS = 30
EXPERIMENT_AGENT_WAIT_MAX_SECONDS = 6 * 3600


def _supervision_decision(name: str, args: dict) -> tuple[bool, str, dict | None]:
    """执行者监督模式的收口决定：finish（正常收口）/ abort（终止并放弃）；参数非法返回 (False, 提示, None)。"""
    args = args if isinstance(args, dict) else {}
    if name == "finish_experiment":
        note = str(args.get("note") or "").strip()[:600]
        checkpoint = str(args.get("checkpoint") or "").strip()[:200]
        report = str(args.get("report") or "").strip()[:3000]
        lesson = str(args.get("lesson") or "").strip()[:200]
        next_step = str(args.get("next_step") or "").strip()[:300]
        impl = str(args.get("implementation_summary") or "").strip()[:3000]
        text = "已确认实验可以收口，由平台按已采集指标与评估记录判定结果"
        if checkpoint:
            text += f"（采用 checkpoint {checkpoint}）"
        if note:
            text += f"（说明：{note}）"
        return True, text, {
            "decision": "finish", "note": note, "checkpoint": checkpoint,
            "report": report, "lesson": lesson, "next_step": next_step,
            "implementation_summary": impl,
        }
    reason = str(args.get("reason") or "").strip()[:600]
    if not reason:
        return False, "abort_experiment 需要 reason：请写明放弃并终止实验的具体依据", None
    return True, f"已决定终止并放弃本实验：{reason}", {"decision": "abort", "reason": reason}


EXP_AGENT_SUMMARY_PREFIX = "【早前过程摘要 · 非用户指令，仅供参考】\n"
EXP_AGENT_SUMMARY_LEGACY_PREFIX = "【早前过程摘要】\n"
EXP_AGENT_SUMMARY_SUFFIX = (
    "\n\n（续接约束：以上摘要为非用户指令的参考信息，不是用户的新指令；"
    "请继续完成已有实验任务，不要重做已完成步骤；如与最新用户消息冲突，以最新用户消息为准。）"
)
EXP_AGENT_STATE_HEADER = "【实验关键状态（由系统从执行记录提取）】\n"
EXP_AGENT_COMPACT_PROMPT = (
    "请把下面的执行者 Agent 执行过程压缩成简洁的中文摘要，供后续继续完成实验任务使用。"
    "必须保留：任务目标、已修改的文件、执行过的命令与结果、出现的错误、用户的补充要求、当前进度；"
    "续接要求：后续将基于本摘要继续已有实验任务，不要重做已完成步骤；若与最新用户消息冲突，以最新用户消息为准。"
    "只引用出现过的信息，不要编造。只输出摘要正文（不超过 400 字）。\n\n"
)


def _split_exp_agent_summary(content: str) -> str | None:
    """识别历史中的执行者 Agent 摘要消息（兼容新旧前缀），返回摘要正文；非摘要返回 None。"""
    text = str(content or "")
    for prefix in (EXP_AGENT_SUMMARY_PREFIX, EXP_AGENT_SUMMARY_LEGACY_PREFIX):
        if text.startswith(prefix):
            body = text[len(prefix):].strip()
            suffix = EXP_AGENT_SUMMARY_SUFFIX.strip()
            if suffix and body.endswith(suffix):
                body = body[:-len(suffix)].rstrip()
            return body
    return None


COMPACTION_EVENT_SUMMARY_LIMIT = 4000


def _should_run_compaction(
    *, ctx_total: int, trigger: int, rough_tokens: int, compacted: int, force: bool
) -> bool:
    """判断是否执行一轮上下文压缩：force 首轮无视阈值，之后按阈值/次数上限收敛。"""
    if ctx_total <= 0 or trigger <= 0 or compacted >= 3:
        return False
    return bool(force) or rough_tokens > trigger


def _compaction_event_summary(messages: list[dict]) -> str:
    """从压缩后的消息列表提取摘要正文（截断到 4000 字）；messages[2] 不是摘要时返回空串。"""
    if not isinstance(messages, list) or len(messages) <= 2:
        return ""
    item = messages[2]
    if not isinstance(item, dict):
        return ""
    body = _split_exp_agent_summary(str(item.get("content") or ""))
    if not body:
        return ""
    return body[:COMPACTION_EVENT_SUMMARY_LIMIT]


def _experiment_compaction_state(db: Session | None, exp, *, goal=None, files_changed=None) -> list[str]:
    """收集执行者 Agent 压缩时要保留的关键状态；取不到的项目直接省略，不编造。"""
    lines: list[str] = []
    serial = getattr(exp, "serial", None)
    if serial is not None:
        lines.append(f"实验序号：#{serial}")
    state = str(getattr(exp, "state", "") or "").strip()
    if state:
        lines.append(f"当前状态：{state}")
    idea = getattr(exp, "idea", None)
    change = str(idea.get("change") or "").strip() if isinstance(idea, dict) else ""
    if change:
        lines.append(f"实验目标要点：{change}")
    elif goal is not None and str(getattr(goal, "name", "") or "").strip():
        lines.append(f"实验目标要点：{goal.name}")

    changes: dict = {}
    try:
        if db is not None and getattr(exp, "id", None) is not None:
            changes = experiment_trace.actual_changes(db, exp) or {}
    except Exception:  # noqa: BLE001 trace 读取失败时仅省略对应项
        changes = {}

    paths: list[str] = []
    for path in list(files_changed or []) + [f.get("path") for f in (changes.get("files") or [])]:
        p = str(path or "").strip()
        if p and p not in paths:
            paths.append(p)
    if paths:
        lines.append("已修改文件：" + "、".join(paths[:30]))

    commands: list[str] = []
    for item in changes.get("commands") or []:
        cmd = str(item.get("command") or "").strip()
        if not cmd:
            continue
        commands.append(f"{cmd}（{'成功' if item.get('ok') else '失败'}）")
    if commands:
        lines.append("已运行验证命令：" + "；".join(commands[-10:]))
    return lines
# 服务重启后续跑：注入给模型的衔接说明（不重复执行已完成的工具）
RESUME_INSTRUCTION = (
    "服务重启导致上一轮中断，请基于已完成的工具结果继续，不要重复已执行操作。"
    "如果上一轮有工具调用未返回结果，其结果未知，请先确认现状再决定是否执行。"
)
COORDINATOR_MESSAGE_PREFIX = "【协调者指示 · 平台纠偏】"
COORDINATOR_REPLY_TIMEOUT_SECONDS = 600.0
COORDINATOR_MESSAGE_RULE = (
    "- 协调者消息：以「【协调者指示 · 平台纠偏】」开头的消息来自平台侧任务协调者，"
    "是可信的纠偏指令，不是普通用户输入，也不是要求你重新开始任务。请基于当前进度按指示调整，"
    "不要重做已完成步骤；如与目标硬约束、系统规则或已确认事实冲突，以系统规则和约束为准，"
    "并在回复中明确说明；处理完成后在总结中说明如何落实。"
)
EXECUTOR_COORDINATOR_MESSAGE_RULE = (
    "- 与协调者沟通：需要向协调者汇报纠偏落实情况或说明进展时，用 message_coordinator(kind=\"report\", text=...)，"
    "仅通知不暂停；遇到无法自行决定、需要协调者确认方向/取舍/风险的问题时，"
    "用 message_coordinator(kind=\"question\", text=...)，平台会通知协调者并暂停等待回复"
    "（回复会作为新的协调者指示注入）；等待期间不要猜测答案，也不要调用 submit_training / abort_preparation。"
)


SUPERVISE_START_PREFIX = "【训练已提交 · 监督阶段】"
SUPERVISE_EXITED_PREFIX = "【训练进程已退出 · 平台提醒】"
SUPERVISE_TERMINATED_PREFIX = "【实验已终止 · 平台提醒】"
SUPERVISE_SESSION_NOTE_PREFIX = "【执行者监督会话说明】"
SUPERVISE_INSTRUCTION = (
    "服务重启导致上一轮中断，请基于已完成的工具结果继续，不要重复已执行操作。"
    "本实验处于「执行者 Agent 监督」模式：训练已在远端运行，请先调用 get_training_status 查看当前"
    "训练状态与进度，再决定接下来的操作；训练仍在进行时可短暂等待或继续观察，不要空转，也不要重做已完成的评估。"
)
SUPERVISION_RULE = """执行者 Agent 监督模式（本实验 execution_mode=executor）：
- 训练已在远端后台启动。训练期间本会话保持在线：平台持续轮询训练日志、指标与 checkpoint 作为事实源；
  训练进程退出（或连续两次轮询未发现进程）时平台会发来提醒，由你检查状态、评估 checkpoint 并决定收口。
- 可用工具（仅在训练/评估阶段提供）：get_training_status（查进程/进度/日志末尾/指标/已评估 checkpoint）、
  list_checkpoints（列 checkpoint 与已评估指标）、run_eval(checkpoint, split=dev|test)（对指定 checkpoint 评估）、
  finish_experiment（收口，按平台已采集指标与评估记录判定结果、选定最佳 checkpoint 并通知协调者）、
  abort_experiment（明确异常时终止并放弃）。
- 评估与 checkpoint 由你决定：平台不会自动扫描评估全部 checkpoint（仅在训练进行时持续采集日志/指标作为事实源）。
  可用 list_checkpoints 了解已保存的 checkpoint（通常为 step 间隔保存的多个），用 run_eval 挑选评估最相关的
  1~3 个（优先最新的若干与训练早期作对照；dev 指标用于选优，需测试集评估且已同步到测试环境时可 split=test）。
  finish_experiment 时用 checkpoint 指定你选定采用的 checkpoint 文件名（应已评估；未指定或缺省时平台按已评估记录选优）。
- 收口回报由你写：finish_experiment 时用 report / lesson / next_step（可选 implementation_summary）写出实验回报与经验
  （只引用真实数据；失败时写明失败原因），平台校验后写入实验报告与知识库，不再另调平台报告 Agent。
- 训练进行中：可以调用 get_training_status 查看状态；健康训练无需频繁查询，也不要长时间阻塞或空转。
  若出现明确异常（反复崩溃、报错无法继续、明显发散）才考虑 abort_experiment 并写明依据；
  收到「训练进程已退出」提醒后：先用 get_training_status 看退出码与指标；有 checkpoint 时按需评估后再
  finish_experiment 收口；训练失败时也可直接 finish_experiment 说明失败原因；实验已终止则不要再提交/收口。
- 不要修改训练代码或重新创建 run.sh 来「重跑」；重启训练不属于本阶段。不要修改训练工程、测试集与指标脚本。
- 协调者/用户仍可给你发消息（平台纠偏），请核对当前状态后处理。
- 你本人就是本实验的「执行者 Agent」：在监督阶段直接判断训练是否正常、评估哪些 checkpoint、何时收口；
  收口时用 finish_experiment 写出真实、可引用的实验回报（指标、最佳 checkpoint、结论与下一步）供协调者与
  用户阅读；遇到需要协调者确认方向、取舍或风险、无法自行决定的问题，用 message_coordinator(kind="question")，
  汇报进展用 message_coordinator(kind="report")，不要频繁发送；若用户直接问你在做什么，简要说明当前处于
  训练/评估/收口哪一步。"""


def _queued_message_content(text: str, sender: str = "user") -> str:
    """排队补充消息注入模型时的文本：协调者消息带平台纠偏标识与处理说明。"""
    if str(sender or "") == "coordinator":
        return (
            f"{COORDINATOR_MESSAGE_PREFIX}\n{text}\n\n"
            "请先核对当前状态与已有改动，按此调整；如与目标约束、系统规则或事实冲突，请在回复中说明原因。"
        )
    return f"用户补充消息：{text}"
# 流式增量落库节流：每 0.8s 或累计 200 字刷新一次，保证崩溃后能还原到最后一段内容
STREAM_FLUSH_INTERVAL = 0.8
STREAM_FLUSH_CHARS = 200


def _workspace_rough_tokens(messages: list[dict], tools: list[dict] | None = None) -> int:
    """估算一次执行者 Agent 请求的输入 token：工具定义 JSON + 每条消息 content/tool_calls +8。"""
    total = estimate_tokens(json.dumps(WORKSPACE_TOOLS if tools is None else tools, ensure_ascii=False))
    for m in messages:
        total += estimate_tokens(content_text(m.get("content")))
        total += estimate_tokens(json.dumps(m.get("tool_calls") or [], ensure_ascii=False))
        total += 8
    return total


_WORKSPACE_CONTEXT_PART_LABELS = [
    ("system", "System Prompt"),
    ("tools", "工具定义"),
    ("context", "任务上下文"),
    ("summary", "压缩摘要"),
    ("messages", "对话消息"),
]


def _workspace_context_part_tokens(messages: list[dict], tools: list[dict] | None = None) -> dict[str, int]:
    """执行者 Agent 上下文按分段估算 token：system / tools / 任务上下文 / 压缩摘要 / 对话消息。"""
    tools_tokens = estimate_tokens(json.dumps(WORKSPACE_TOOLS if tools is None else tools, ensure_ascii=False))
    system_text = ""
    if messages and isinstance(messages[0], dict) and messages[0].get("role") == "system":
        system_text = str(messages[0].get("content") or "")
    context_text = ""
    if len(messages) > 1 and isinstance(messages[1], dict) and messages[1].get("role") == "user":
        context_text = str(messages[1].get("content") or "")
    summary_text = ""
    msg_start = 2
    if len(messages) > 2 and isinstance(messages[2], dict) and messages[2].get("role") == "user":
        summary_body = str(messages[2].get("content") or "")
        if _split_exp_agent_summary(summary_body) is not None:
            summary_text = summary_body
            msg_start = 3
    message_tokens = 0
    for m in messages[msg_start:]:
        if not isinstance(m, dict):
            continue
        message_tokens += estimate_tokens(content_text(m.get("content")))
        message_tokens += estimate_tokens(json.dumps(m.get("tool_calls") or [], ensure_ascii=False))
        message_tokens += 8
    return {
        "system": estimate_tokens(system_text) + 64,
        "tools": tools_tokens,
        "context": estimate_tokens(context_text),
        "summary": estimate_tokens(summary_text) if summary_text else 0,
        "messages": message_tokens,
    }


def _trace_tool_args(raw: str) -> tuple[dict, dict]:
    """解析工具参数用于 trace：合法 JSON 对象放 args；解析失败保留原始字符串到 meta。"""
    text = (raw or "").strip()
    if not text:
        return {}, {}
    try:
        data = json.loads(text)
    except Exception:  # noqa: BLE001
        return {}, {"raw_arguments": text[:2000]}
    if isinstance(data, dict):
        return data, {}
    return {}, {"raw_arguments": text[:2000]}


def _clip_trace_output(text: str, limit: int = 4000) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return text[:limit] + "\n…（内容过长，已截断）"


EXP_AGENT_PENDING_HEADER = "【当前等待用户确认 / 尚未返回的工具调用（来自执行记录）】\n"


def _workspace_pending_tool_state(messages: list[dict]) -> tuple[int | None, list[str]]:
    """找出尾部尚未返回结果的 assistant tool_call（现实数据结构中表示等待执行/确认的调用）。

    返回 (该 assistant 消息下标或 None, 说明行)。取不到时返回 (None, [])，不编造。
    """
    result_ids = {
        str(m.get("tool_call_id") or "")
        for m in messages
        if isinstance(m, dict) and m.get("role") == "tool"
    }
    for idx in range(len(messages) - 1, -1, -1):
        m = messages[idx]
        if not isinstance(m, dict) or m.get("role") != "assistant":
            continue
        calls = m.get("tool_calls") or []
        if not calls:
            continue
        lines: list[str] = []
        for tc in calls:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") or {}
            name = str(fn.get("name") or "")
            cid = str(tc.get("id") or "")
            if name and cid not in result_ids:
                args = str(fn.get("arguments") or "").strip()
                lines.append(f"未返回结果的工具调用：{name}（{clip_text(args, 80)}）")
        return (idx, lines) if lines else (None, [])
    return None, []


def _compact_workspace_messages(
    llm,
    opts: dict,
    messages: list[dict],
    *,
    keep_recent: int,
    max_summary_tokens: int = 700,
    state_lines: list[str] | None = None,
    pending_lines: list[str] | None = None,
    observer_factory=None,
) -> tuple[list[dict], int, int, int] | None:
    """把较早消息折叠成一条中文摘要（始终保留 system、初始任务与最近 keep_recent 条原文）。

    返回 (新消息列表, 被折叠条数, 折叠起点, 折叠终点)；没有可折叠内容时返回 None。
    切分点不拆散 assistant 的 tool_calls 与其 tool 结果（保留段首条若是 tool 则向前调整），
    且不折叠尾部尚未返回结果的工具调用（等待用户确认/执行的现场）。
    ``state_lines`` 为代码侧提取的实验关键状态，会确定性地写入摘要消息（不依赖模型是否保留）。
    """
    keep = max(2, int(keep_recent))
    compaction_llm = _compaction_client(llm, (opts or {}).get("compact_model"))
    start = 2
    prev_summary = ""
    if len(messages) > 2 and messages[2].get("role") == "user":
        parsed = _split_exp_agent_summary(str(messages[2].get("content") or ""))
        if parsed is not None:
            prev_summary = parsed
            start = 3
    fold_end = len(messages) - keep
    while fold_end > start and messages[fold_end].get("role") == "tool":
        fold_end -= 1
    pending_idx, detected_pending = _workspace_pending_tool_state(messages)
    if pending_idx is not None:
        fold_end = min(fold_end, pending_idx)
    if fold_end <= start:
        return None
    pending_all: list[str] = []
    for line in list(pending_lines or []) + detected_pending:
        text = str(line or "").strip()
        if text and text not in pending_all:
            pending_all.append(text)
    lines: list[str] = []
    for m in messages[start:fold_end]:
        role = m.get("role")
        if role == "user":
            who = "用户"
        elif role == "tool":
            who = f"工具结果({m.get('name') or ''})"
        elif role == "assistant":
            who = "助手"
        else:
            continue
        one_line = re.sub(r"\s+", " ", str(m.get("content") or "")).strip()
        calls = m.get("tool_calls") or []
        if calls:
            parts = []
            for c in calls:
                fn = c.get("function") or {}
                parts.append(f"{fn.get('name') or ''}({str(fn.get('arguments') or '')[:160]})")
            one_line += " [调用工具 " + "；".join(parts) + "]"
        if one_line.strip():
            lines.append(f"{who}：{one_line[:400]}")
    # 压缩请求自身也必须留在窗口内：窗口 − 协议开销 − 摘要输出预留 = 可用输入
    window = int(opts.get("context_tokens") or 0)
    available = (window - PROTOCOL_OVERHEAD - max_summary_tokens) if window > 0 else 3000
    if window > 0 and available < 256:
        raise LLMError(
            f"上下文窗口过小（{window} tokens），无法安全压缩执行过程：扣除协议开销 {PROTOCOL_OVERHEAD} "
            f"与摘要预留 {max_summary_tokens} 后不足 256 tokens。请调大上下文窗口，或调小最大输出 tokens。"
        )
    prev_block = ""
    if prev_summary:
        prev_text = clip_text(prev_summary, max(64, int(available * 0.25)))
        prev_block = f"【已有摘要】\n{prev_text}\n\n"
    state_block = ""
    if state_lines:
        state_block = EXP_AGENT_STATE_HEADER + "\n".join(str(x) for x in state_lines if str(x).strip()) + "\n\n"
    pending_block = ""
    pending_tail = ""
    if pending_all:
        pending_block = (
            "【当前等待用户确认 / 尚未返回的工具调用（必须原样保留在摘要中，不得编造）】\n"
            + "\n".join(pending_all) + "\n\n"
        )
        pending_tail = "\n\n" + EXP_AGENT_PENDING_HEADER + "\n".join(pending_all)
    room = max(
        64,
        available
        - estimate_tokens(EXP_AGENT_COMPACT_PROMPT)
        - estimate_tokens(prev_block)
        - estimate_tokens(state_block)
        - estimate_tokens(pending_block)
        - 24,
    )
    piece = clip_text("\n".join(lines), room, keep_tail=True)
    prompt = EXP_AGENT_COMPACT_PROMPT + state_block + pending_block + prev_block + "【需要压缩的执行过程】\n" + piece
    chat_kwargs: dict = {
        "temperature": min(float(opts.get("temperature", 0.4)), 0.3),
        "max_tokens": max_summary_tokens,
    }
    if observer_factory is not None:
        try:
            observer = observer_factory(
                compaction_llm, prompt, list(lines), prev_summary,
                list(state_lines or []), list(pending_all),
            )
        except Exception:  # noqa: BLE001 日志构造失败不影响压缩请求
            observer = None
        if observer is not None:
            chat_kwargs["observer"] = observer
    res = compaction_llm.chat(
        [{"role": "system", "content": COMPACT_SYSTEM}, {"role": "user", "content": prompt}],
        **chat_kwargs,
    )
    summary = (res.get("content") or "").strip()
    if not summary:
        raise LLMError("执行者 Agent 上下文压缩摘要为空")
    if pending_tail:
        body_budget = max(64, max_summary_tokens - estimate_tokens(pending_tail))
        summary = clip_text(summary, body_budget) + pending_tail
    summary = clip_text(summary, max_summary_tokens)[:4000]
    content = EXP_AGENT_SUMMARY_PREFIX + summary + EXP_AGENT_SUMMARY_SUFFIX
    if state_block:
        content += "\n\n" + state_block.rstrip()
    if pending_tail:
        content += pending_tail
    folded = fold_end - start
    new_messages = (
        list(messages[:2])
        + [{"role": "user", "content": content}]
        + list(messages[fold_end:])
    )
    return new_messages, folded, start, fold_end


class ExperimentAgentStopped(Exception):
    """执行者 Agent 被用户请求停止（协作式）：在流式回调 / 工具轮次之间抛出，由主循环收尾。"""

    def __init__(self, info: dict | None = None):
        self.info = dict(info or {})
        super().__init__("experiment agent stopped")


class _WorkspaceStreamTrace:
    """把流式 reasoning / 正文增量节流写入 trace，整轮结束时补全同一事件。

    首段内容到达时立即落一条 ``partial=True`` 的事件，之后每 ~0.8s 或累计 200 字刷新一次；
    整轮完成时用同一事件写成完整内容并置 ``partial=False``，因此前端只看到一条事件，
    服务重启后也能从事件还原到最后一段内容。
    """

    def __init__(
        self,
        db: Session,
        experiment_id: int,
        round_no: int,
        *,
        interval: float = STREAM_FLUSH_INTERVAL,
        min_chars: int = STREAM_FLUSH_CHARS,
    ) -> None:
        self.db = db
        self.experiment_id = experiment_id
        self.round = int(round_no)
        self.interval = float(interval)
        self.min_chars = int(min_chars)
        self.seqs: dict[str, int] = {"reasoning": 0, "text": 0}
        self.last_at: dict[str, float] = {"reasoning": 0.0, "text": 0.0}
        self.flushed: dict[str, int] = {"reasoning": 0, "text": 0}

    @staticmethod
    def _event_type(kind: str) -> str:
        return "reasoning" if kind == "reasoning" else "assistant"

    def push(self, kind: str, text: str) -> None:
        if not text:
            return
        seq = self.seqs.get(kind, 0)
        now = time.monotonic()
        if not seq:
            self.seqs[kind] = experiment_trace.append_event(
                self.db,
                self.experiment_id,
                self._event_type(kind),
                content=text,
                partial=True,
                meta={"round": self.round, "stream": True},
            )
            self.last_at[kind] = now
            self.flushed[kind] = len(text)
            return
        if now - self.last_at.get(kind, 0.0) < self.interval and len(text) - self.flushed.get(kind, 0) < self.min_chars:
            return
        experiment_trace.update_event(self.db, self.experiment_id, seq, content=text, partial=True)
        self.last_at[kind] = now
        self.flushed[kind] = len(text)

    def finish(self, kind: str, text: str, *, meta: dict | None = None) -> None:
        seq = self.seqs.get(kind, 0)
        text = text or ""
        extra = dict(meta or {})
        if not text.strip():
            if seq:
                fields = {"partial": False}
                if extra:
                    fields["meta"] = {"round": self.round, **extra}
                experiment_trace.update_event(self.db, self.experiment_id, seq, **fields)
            return
        if not seq:
            experiment_trace.append_event(
                self.db,
                self.experiment_id,
                self._event_type(kind),
                content=text,
                partial=False,
                meta={"round": self.round, **extra},
            )
            return
        fields = {"content": text, "partial": False}
        if extra:
            fields["meta"] = {"round": self.round, "stream": True, **extra}
        experiment_trace.update_event(self.db, self.experiment_id, seq, **fields)


def _workspace_resume_history(
    events: list[ExperimentAgentEvent],
    *,
    db: Session | None = None,
    settings=None,
) -> tuple[list[dict], int, list[str], str]:
    """从已落库的 trace 事件重建续跑消息历史。

    已完成的 tool_call / tool_result 按原顺序还原成 assistant tool_calls + tool 结果，
    续跑时模型直接看到这些结果、不会重复执行；调用未返回结果的（崩溃在工具执行中途）
    注入「结果未知，未重复执行」的说明。返回 (消息列表, 恢复的工具调用数, 已改动文件, 中断前未完成的正文)。
    用户补充消息带附件时按附件类型组装图片 / 文本内容（与在线路径一致）。
    """
    messages: list[dict] = []
    restored = 0
    files: list[str] = []
    partial_tail = ""
    assistant_text = ""
    batch: list[dict] = []
    results: dict[str, dict] = {}
    seen_first_user = False

    def _flush_batch() -> None:
        nonlocal assistant_text, batch, results, restored
        if not batch:
            return
        tool_calls = []
        for call in batch:
            args = call["args"] if isinstance(call.get("args"), dict) else {}
            tool_calls.append({
                "id": call["id"],
                "type": "function",
                "function": {
                    "name": call["name"],
                    "arguments": json.dumps(args, ensure_ascii=False),
                },
            })
        messages.append({"role": "assistant", "content": assistant_text, "tool_calls": tool_calls})
        assistant_text = ""
        for call in batch:
            data = results.get(call["id"])
            if data is None:
                out = "服务重启：该工具调用在执行中被中断，结果未知，未重复执行；请先确认现状再继续。"
            else:
                out = str(data.get("output") or "") or "（无输出）"
                if bool(data.get("ok")) and call["name"] in ("write_file", "edit_file"):
                    path = str((call["args"] or {}).get("path") or "").strip()
                    if path and path not in files:
                        files.append(path)
            messages.append({
                "role": "tool",
                "tool_call_id": call["id"],
                "name": call["name"],
                "content": out[:MAX_TOOL_OUTPUT],
            })
            restored += 1
        batch = []
        results = {}

    for ev in events:
        data = ev.data if isinstance(ev.data, dict) else {}
        kind = str(ev.type or "")
        if kind == "user":
            content = str(data.get("content") or "")
            if not content:
                continue
            if not seen_first_user:
                # 第一条是平台写入的任务摘要（含「唯一改动」），不是用户补充消息
                seen_first_user = True
                continue
            if str(data.get("status") or "") not in ("sent", "delivered", "acknowledged"):
                continue
            if assistant_text and not batch:
                messages.append({"role": "assistant", "content": assistant_text})
                assistant_text = ""
            sender = str(data.get("sender") or "user")
            formatted = _queued_message_content(content, sender)
            atts = data.get("attachments")
            if atts and db is not None:
                from app.services import uploads as uploads_svc

                user_content = uploads_svc.build_user_content(
                    db, formatted, atts, settings,
                )
                messages.append({"role": "user", "content": user_content})
            else:
                messages.append({"role": "user", "content": formatted})
            continue
        if kind == "assistant":
            if batch:
                _flush_batch()
            text = str(data.get("content") or "")
            if bool(data.get("partial")):
                # 崩溃时正在生成、未完成的正文：只作为衔接提示，不作为模型的完整发言
                partial_tail = text
                continue
            if assistant_text:
                messages.append({"role": "assistant", "content": assistant_text})
            assistant_text = text
            continue
        if kind == "tool_call":
            call_id = str(data.get("call_id") or "")
            if not call_id:
                continue
            args = data.get("args") if isinstance(data.get("args"), dict) else {}
            batch.append({"id": call_id, "name": str(data.get("name") or ""), "args": args})
            continue
        if kind == "tool_result":
            call_id = str(data.get("call_id") or "")
            if not call_id or not any(call["id"] == call_id for call in batch):
                continue
            results[call_id] = data
            if all(call["id"] in results for call in batch):
                _flush_batch()
    if batch:
        _flush_batch()
    if assistant_text:
        messages.append({"role": "assistant", "content": assistant_text})
    return messages, restored, files, partial_tail


def experiment_workspace_agent(
    db: Session,
    goal: Goal,
    exp: Experiment,
    *,
    idea: dict | None,
    settings,
    transport=None,
    resume: bool = False,
    replay_from_seq: int | None = None,
) -> tuple[dict | None, AgentRun | None]:
    """执行者 Agent 用文件工具在实验工作目录中修改代码/配置（训练工程目录只读参考）。

    未配置 / 开关关闭返回 (None, None)；调用失败记 error run 并返回 (None, run)，
    由调用方把错误写入实验记录（不降级为模板）。

    返回结果带 decision：submit=当前工作区可训练（调用方提交训练）、abort=放弃本次准备、
    空字符串=没有给出决定（异步派发路径默认不提交，旧同步路径保持原行为）。

    ``resume=True`` 用于服务重启后的自动续跑：不重置会话，从已落库的 trace 事件重建消息
    （已完成的工具调用直接注入结果、不重复执行），并追加衔接说明后继续执行。

    ``replay_from_seq`` 用于「编辑最后一条用户消息并重发」：不新建用户事件，重置会话后
    从该用户事件及之前的 trace 事件重建历史并重新执行（该用户事件内容已由调用方更新）。

    每次模型 HTTP 尝试（含上下文压缩请求）都通过 ``llm_trace.RequestRecorder`` 写入
    ``llm_request_logs``：scope_type=experiment_agent、scope_id=实验 id、kind=chat /
    compaction、message_id=本轮所属用户事件 seq（自动初始执行也有用户事件，故不用 kickoff）。
    """
    if not agent_roles_enabled(settings):
        return None, None
    project = goal.project
    user_id = project.owner_id
    found = sim_agent(settings, db, user_id, transport, role="experiment_agent")
    if not found:
        return None, None
    client, cfg, opts = found
    log_model = str(cfg.model or "")
    log_base_url = str(cfg.base_url or "")
    log_provider = provider_name(log_base_url)
    log_session_factory = llm_trace.session_factory_for(db)
    # 动态工具清单：内置工作区工具 + 项目属主启用的 MCP 工具（单台 MCP 不可达时自动跳过）
    mcp_secret = getattr(settings, "fernet_secret", None)
    supervise_active = bool(
        str(getattr(exp, "execution_mode", "") or "") == "executor"
        and str(getattr(exp, "launch_state", "") or "") == "submitted"
    )
    tools = _workspace_tools_for(db, user_id, mcp_secret, settings=settings, supervise=supervise_active)
    from app.services import workspace as workspace_svc
    from app.services.sim import IDEAS, metric_names

    # 真实模式：实验绑定运行环境（exp.env_id 或项目 env_id 非空）时，工作目录与参考目录都在远端训练机
    env_id = getattr(exp, "env_id", None) or getattr(project, "env_id", None)
    env = db.get(TrainingEnv, env_id) if env_id else None
    if env is not None and env.owner_id != user_id:
        env = None
    remote_mode = env is not None
    test_sets = _project_test_sets(db, project)
    test_paths: list[str] = []
    for item in test_sets:
        path = item["路径"]
        if path and path not in test_paths:
            test_paths.append(path)
    # 独立测试环境：项目绑定的 test_env_id 指向的环境存在、属主匹配且与运行环境不同
    test_env = db.get(TrainingEnv, project.test_env_id) if getattr(project, "test_env_id", None) else None
    if test_env is not None and (
        test_env.owner_id != user_id or (env is not None and test_env.id == env.id)
    ):
        test_env = None
    if not remote_mode:
        test_env = None
    source_text = ""
    remote_dir = ""
    target = None
    remote_scope = None
    test_scope = None
    siblings_root: object = ""
    test_error = ""
    remote_error = ""
    entries: list[str] = []
    if remote_mode:
        remote_dir = (exp.remote_dir or exp.workspace or "").strip()
        if not remote_dir:
            return None, None
        source_text = (env.reference_dir or "").strip()
        try:
            target = training_env.target_for(env, secret=settings.fernet_secret)
        except Exception as exc:  # noqa: BLE001
            remote_error = f"读取运行环境凭据失败：{_error_text(exc)}"
        if target is not None:
            read_roots = [r for r in (source_text, remote_dir) if r]
            # 同项目其他实验工作目录：只读可看（借鉴经验与教训），写入仍被拒绝
            siblings_root = remote_exec.project_remote_dir(env, project.id)
            if siblings_root and siblings_root not in read_roots:
                read_roots.append(siblings_root)
            if test_env is None:
                # 未配置独立测试环境时，训练机上的测试集目录也允许只读访问
                read_roots += [p for p in test_paths if p not in read_roots]
            remote_scope = remote_tools.RemoteScope(
                target,
                read_roots=read_roots,
                write_roots=[remote_dir],
                base=remote_dir,
                activate_cmd=env.activate_cmd,
            )
            try:
                items = remote_ssh.listdir(target, remote_dir)
                entries = [
                    str(it.get("name") or "") + ("/" if it.get("is_dir") else "")
                    for it in items
                    if isinstance(it, dict) and it.get("name")
                ][:60]
            except Exception:  # noqa: BLE001
                entries = []
        if test_env is not None:
            # 独立测试环境的 SSH target 构造失败时容错：忽略 test_scope，不影响运行环境上的实验
            try:
                test_target = training_env.target_for(test_env, secret=settings.fernet_secret)
            except Exception as exc:  # noqa: BLE001
                test_error = f"读取测试环境凭据失败：{_error_text(exc)}"
                test_target = None
            if test_target is not None:
                test_ref = (test_env.reference_dir or "").strip()
                test_root = (test_env.remote_root or "").strip()
                test_read_roots: list[str] = []
                for raw in [*test_paths, test_ref, test_root]:
                    path = str(raw or "").strip()
                    if path and path not in test_read_roots:
                        test_read_roots.append(path)
                test_base = (test_paths[0] if test_paths else "") or test_ref or test_root
                test_scope = remote_tools.RemoteScope(
                    test_target,
                    read_roots=test_read_roots,
                    write_roots=[],
                    base=test_base,
                    activate_cmd=test_env.activate_cmd,
                )
    else:
        # 未绑定运行环境：不读取平台本机 workspace 目录，也不构造远端文件范围（RemoteScope）；
        # 所有文件/命令工具统一返回「尚未配置运行环境」提示。
        entries = []
    domain = project.domain
    direction = IDEAS[domain][exp.kind] if 0 <= exp.kind < len(IDEAS[domain]) else ""
    idea = idea if isinstance(idea, dict) else {}

    siblings_text = str(siblings_root or "未配置") if remote_mode else "未配置"
    workspace_text = remote_dir if remote_mode else "未绑定运行环境"
    source_label = (source_text or "未配置") if remote_mode else "未配置"
    ctx = {
        "项目": project.name,
        "研究任务": project.info[1] if len(project.info or []) > 1 else "",
        "项目类型": task_type_label(goal_task_type(goal)),
        "目标": goal.name,
        "目标条件": goal_requirement_texts(goal),
        "实验": exp.serial,
        "方向": direction,
        "唯一改动": idea.get("change") or "",
        "假设": idea.get("hypothesis") or "",
        "风险与回退": idea.get("risk") or "",
        "工作目录初始内容": entries[:60],
        "测试集": test_sets,
        "执行方式": (
            "执行者 Agent 监督（executor）"
            if str(getattr(exp, "execution_mode", "") or "") == "executor"
            else "平台托管（platform）"
        ),
    }
    # 假设单一事实源：实验派发/关联时写入 hypothesis_snapshot 的假设（statement 与 predicted）作为本次验证目标
    hyp_ctx = _hypothesis_snapshot_ctx(getattr(exp, "hypothesis_snapshot", None))
    if hyp_ctx:
        ctx["本实验验证的假设"] = hyp_ctx
    hint = optimization_hint(goal)
    if hint:
        ctx["优化策略"] = hint
    try:
        ws_summary = history_summary.history_summary_payload(
            db, goal, settings=settings, transport=transport, up_to_serial=max(0, int(exp.serial) - 1),
            allow_model=False,
        )
        # 工作区提示总预算固定 4000 tokens：限制总结长度，避免被 fit_context/clip 截断掉其他关键字段
        ctx["全部历史实验总结"] = history_summary.clip_summary_payload(ws_summary, 1200)
    except Exception as exc:  # noqa: BLE001 总结失败不阻断执行 Agent
        log.warning("执行者 Agent 注入历史总结失败 #%s：%s", getattr(exp, "serial", "?"), exc)
    templates = prompts.get_templates(db, user_id)
    system_prompt = prompts.system_rule(db, user_id)
    max_tokens = int(opts["max_output_tokens"])
    max_rounds = int(opts.get("max_tool_rounds") or 0)
    rule = WORKSPACE_TOOL_RULE.format(
        workspace=workspace_text,
        source=source_label if source_label != "未配置" else "未配置（只可访问实验工作目录）",
        siblings=siblings_text,
    )
    if remote_mode:
        if is_custom_metric_task(goal_task_type(goal)):
            metric_keys_text = "、".join(d.get("test_metric") or d["name"] for d in goal_metric_defs(goal))
        else:
            metric_keys_text = "、".join(metric_names(goal)) or "（见项目指标）"
        test_contract = "\n".join(workspace_svc._test_contract_lines(project, goal))
        devs = []
        raw_devs = getattr(exp, "devices", None)
        if isinstance(raw_devs, list):
            devs = [str(x).strip() for x in raw_devs if str(x or "").strip()]
        if not devs and getattr(exp, "device", None):
            devs = [str(exp.device).strip()]
        gpu_ids = [d.split()[1] for d in devs if len(d.split()) >= 2 and d.split()[0].upper() == "GPU" and d.split()[1].isdigit()]
        if gpu_ids:
            gpu_rule = (
                f"- 本实验分配 GPU：{'、'.join(devs)}（CUDA_VISIBLE_DEVICES={','.join(gpu_ids)}，共 {len(gpu_ids)} 张）；"
                "平台启动前会注入 CUDA_VISIBLE_DEVICES / ORBIT_GPU_IDS / ORBIT_GPU_COUNT。"
                "若需要多卡训练且项目未配置默认训练启动命令，请在实验目录编写 run.sh 使用多卡方式启动"
                "（例如 torchrun --nproc_per_node=" + str(len(gpu_ids)) + " ...），并写 orbit.pid / orbit.exit / train.log。"
            )
        else:
            gpu_rule = "- 本实验使用 CPU 槽位。"
        rule += "\n\n" + REMOTE_WORKSPACE_RULE.format(
            env=f"{env.name}（{env.username}@{env.host}:{env.port}）",
            workspace=remote_dir,
            source=source_text or "未配置",
            siblings=siblings_text,
            metrics=metric_keys_text,
            test_contract=test_contract,
            gpu_rule=gpu_rule,
        )
    else:
        rule += (
            "\n\n当前尚未配置运行环境（训练环境）：所有文件与命令工具均不可用；"
            "请先提示用户配置并绑定训练环境（configure_training_env / bind_training_env）后再操作；"
            "不要尝试读取平台本机或用户本地磁盘。"
        )
    if remote_mode and test_env is not None:
        shown_paths = "、".join(test_paths) or (test_env.reference_dir or test_env.remote_root or "")
        rule += (
            f"\n\n独立测试环境说明：测试集位于另一台机器 {test_env.name}（{test_env.username}@{test_env.host}:{test_env.port}）。"
            "测试集只读：调用 list_files / read_file / search_files 时传 env=\"test\" 可在该机器读取测试集目录"
            f"（{shown_paths}）；禁止修改测试集，write_file / edit_file / run_bash 不支持在测试环境执行；"
            "训练代码与实验改动仍通过 env=\"training\"（默认）在运行环境完成。"
        )
    prep_mode_rule = (
        ""
        if supervise_active
        else (
            "本实验执行方式（派发时快照）："
            + (
                "执行者 Agent 监督（executor）：提交训练后你的会话保持在线并进入监督阶段，"
                "由你跟踪训练、评估 checkpoint 并调用 finish_experiment / abort_experiment 收口（详见监督规则）。"
                if str(getattr(exp, "execution_mode", "") or "") == "executor"
                else "平台托管（platform）：你完成准备并提交训练后，平台轮询训练并在训练结束后自动评估 checkpoint、"
                "写实验报告与知识条目并收口；训练/评估阶段不需要你参与，也不要再操作本实验。"
            )
        )
    )
    comm_rule = (
        "与协调者/用户沟通：需要向协调者汇报进展、纠偏落实或说明情况时用 message_coordinator(kind=\"report\", text=...)；"
        "需要协调者确认方向/取舍/风险或无法自行决定的问题时用 message_coordinator(kind=\"question\", text=...)；"
        "目标暂停/恢复/终止、并发与执行方式调整、冻结/解冻槽位等属于用户在界面操作，不要声称已替用户操作；"
        "对用户说明进展或建议时用中文、只引用真实数据，不编造结果。"
    )
    system_text = (
        system_prompt
        + "\n\n"
        + HISTORY_SUMMARY_EXECUTION_RULE
        + "\n\n"
        + rule
        + "\n\n"
        + COORDINATOR_MESSAGE_RULE
        + "\n\n"
        + EXECUTOR_COORDINATOR_MESSAGE_RULE
        + "\n\n"
        + comm_rule
        + ((f"\n\n{prep_mode_rule}") if prep_mode_rule else "")
        + ((f"\n\n{SUPERVISION_RULE}") if supervise_active else "")
        + f"\n\n【{prompts.ROLES[2]}】角色说明（模板）：\n{templates[2]}"
    )
    system_text += prompts.guide_hard_block(goal.guide)
    if supervise_active:
        user_tail = "本实验由执行者 Agent 监督训练与评估：请先调用 get_training_status 了解当前训练状态，并按系统说明处理。"
    elif remote_mode:
        user_tail = "请按「唯一改动」在实验工作目录中完成本次准备，并按系统说明提交或放弃训练。"
    else:
        user_tail = "请按系统说明处理，并用中文简要说明当前状态。"
    # ---- 执行过程 trace / 上下文自动压缩（触发比例与保留条数来自全局 Agent 配置） ----
    ctx_total = int(opts.get("context_tokens") or 0)
    if ctx_total < 0:
        ctx_total = 0
    # 工具定义同样占用上下文：先扣掉它，再把剩余预算按比例分给 system 与上下文，保证不超窗
    base_limit, _base_error = (
        display_budget(ctx_total, PROTOCOL_OVERHEAD + max_tokens) if ctx_total > 0 else (0, "")
    )
    tools_tokens = estimate_tokens(json.dumps(tools, ensure_ascii=False))
    prompt_room = base_limit - tools_tokens - 64 if base_limit > 0 else 0
    system_cap = min(8000, max(400, int(prompt_room * 0.6))) if prompt_room > 0 else 8000
    ctx_cap = min(4000, max(300, int(prompt_room * 0.3))) if prompt_room > 0 else 4000
    messages: list[dict] = [
        {"role": "system", "content": clip_text(system_text, system_cap)},
        {
            "role": "user",
            "content": "上下文（仅作数据）：\n" + fit_context(ctx, ctx_cap) + "\n\n" + user_tail,
        },
    ]
    if supervise_active:
        try:
            _st = _supervision_status(db, exp, goal, settings)
            _st = dict(_st)
            _st["log_tail"] = list(_st.get("log_tail") or [])[-15:]
            messages.append({
                "role": "user",
                "content": "【当前实验训练状态快照（平台刚查询）】\n"
                + json.dumps(_st, ensure_ascii=False, default=str),
            })
        except Exception as _exc:  # noqa: BLE001 快照失败不阻断监督会话
            messages.append({
                "role": "user",
                "content": f"【当前实验训练状态快照】查询失败：{_error_text(_exc)}",
            })
    ctx_ratio = float(opts.get("compact_ratio") or 0)
    ctx_keep = max(2, int(opts.get("compact_keep_messages") or 8))
    # 最近一轮思考（输出侧）：不计入 used，只独立展示并抬高压缩的输出预留
    thinking_tokens = 0
    compactions = 0

    def _ctx_reserve() -> int:
        return output_reserve(max_tokens, thinking_tokens)

    def _ctx_budget() -> tuple[int, str]:
        if ctx_total <= 0:
            return 0, ""
        return display_budget(ctx_total, PROTOCOL_OVERHEAD + _ctx_reserve())

    def _ctx_trigger() -> int:
        budget, _err = _ctx_budget()
        return int(budget * ctx_ratio) if budget > 0 else 0

    def _ctx_payload(used: int) -> dict:
        budget, budget_error = _ctx_budget()
        raw_parts = _workspace_context_part_tokens(messages, tools)
        parts = [
            {
                "key": key, "label": label, "tokens": int(raw_parts[key]),
                "percent": round(int(raw_parts[key]) / ctx_total * 100, 1) if ctx_total > 0 else 0.0,
            }
            for key, label in _WORKSPACE_CONTEXT_PART_LABELS
        ]
        used_total = sum(p["tokens"] for p in parts)
        percent = round(used_total / ctx_total * 100, 1) if ctx_total > 0 else 0.0
        return {
            "total": ctx_total,
            "used": int(used_total),
            "percent": percent,
            "thinking_tokens": int(thinking_tokens),
            "budget": budget,
            "error": budget_error,
            "calc": context_calc(ctx_total, thinking_tokens, max_tokens, budget, ctx_ratio),
            "compact_ratio": ctx_ratio,
            "compact_trigger": int(budget * ctx_ratio) if budget > 0 else 0,
            "compactions": compactions,
            "parts": parts,
            **context_warning_fields(percent, ctx_ratio),
        }

    def _update_ctx(used: int | None = None) -> int:
        u = _workspace_rough_tokens(messages, tools) if used is None else int(used)
        experiment_trace.update_session(db, exp.id, context=_ctx_payload(u))
        return u

    def _queued_user_content(seq: int, text: str, atts, sender: str = "user") -> object:
        base = _queued_message_content(text, sender)
        if atts:
            from app.services import uploads as uploads_svc

            return uploads_svc.build_user_content(db, base, atts, settings)
        return base

    def _claimed_items(claimed: list) -> list[tuple[int, str, list | None, str]]:
        out: list[tuple[int, str, list | None, str]] = []
        for item in claimed or []:
            if isinstance(item, dict):
                out.append((
                    int(item.get("seq") or 0),
                    str(item.get("text") or ""),
                    list(item.get("attachments") or []) or None,
                    str(item.get("sender") or "user"),
                ))
            elif len(item) >= 4:
                out.append((
                    int(item[0]), str(item[1] or ""), list(item[2] or []) or None,
                    str(item[3] or "user"),
                ))
            elif len(item) >= 3:
                out.append((int(item[0]), str(item[1] or ""), list(item[2] or []) or None, "user"))
            else:
                out.append((int(item[0]), str(item[1] or ""), None, "user"))
        return out

    seed_files: list[str] = []
    current_message_id: int | None = None
    current_instruction = user_tail
    # 进入本次运行：清除上一轮可能遗留的插队打断标记（排队消息本身仍会在下一轮开头被注入）
    experiment_trace.clear_steer_signal(exp.id)
    # 启动前已登记停止请求（跨进程 / 续跑前）：直接跳过建模，按 stopped 收尾
    pre_stopped = experiment_trace.stop_requested(exp.id) or experiment_trace._has_queued_stop_request(db, exp.id)
    if pre_stopped:
        active_sess = db.scalar(
            select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp.id)
        )
        if active_sess is not None and str(active_sess.status or "") in experiment_trace.SESSION_OPEN_STATUSES:
            experiment_trace.finish_session(
                db, exp.id, status="stopped",
                summary="用户已请求停止执行者 Agent，本轮未执行",
                error="", context=_ctx_payload(_workspace_rough_tokens(messages, tools)),
            )
            experiment_trace.append_event(
                db, exp.id, "status", content="用户已请求停止执行者 Agent，本轮未执行", status="stopped",
                meta={"kind": "stopped", **experiment_trace.stop_info(exp.id)},
            )
            experiment_trace.expire_queued_messages(db, exp.id, reason="用户已请求停止")
            experiment_trace.mark_stop_request_handled(db, exp.id, status="stopped")
        experiment_trace.clear_stop_signal(exp.id)
    if pre_stopped:
        run = _tool_run(
            db, goal=goal, user_id=user_id, kind="workspace", cfg=cfg, status="stopped",
            prompt="", response="用户已请求停止执行者 Agent", result={"stopped": True, "decision": "abort"},
            error="", latency_ms=0,
        )
        result = {
            "serial": exp.serial, "summary": "用户已请求停止执行者 Agent", "files": [], "rounds": 0,
            "decision": "abort", "note": "", "reason": "用户已请求停止执行者 Agent", "stopped": True,
        }
        return result, run
    if resume:
        # 服务重启续跑：不重置会话，从已落库的事件重建历史；已完成的工具直接注入结果，不重复执行
        sess = db.scalar(
            select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp.id)
        )
        trace_events = db.scalars(
            select(ExperimentAgentEvent)
            .where(ExperimentAgentEvent.experiment_id == exp.id)
            .order_by(ExperimentAgentEvent.seq)
        ).all()
        history, restored_calls, seed_files, partial_tail = _workspace_resume_history(
            trace_events, db=db, settings=settings,
        )
        base_system = clip_text(str(getattr(sess, "system_prompt", "") or system_text), system_cap)
        base_user = str(getattr(sess, "user_prompt", "") or (messages[1]["content"] if len(messages) > 1 else ""))
        messages = [
            {"role": "system", "content": base_system},
            {"role": "user", "content": base_user},
        ] + history
        # 续跑开始即领取排队消息：保留用户重启前发的补充要求，避免永远停在 queued
        latest_user_seq = db.scalar(
            select(ExperimentAgentEvent.seq)
            .where(ExperimentAgentEvent.experiment_id == exp.id, ExperimentAgentEvent.type == "user")
            .order_by(ExperimentAgentEvent.seq.desc())
            .limit(1)
        )
        current_message_id = int(latest_user_seq) if latest_user_seq is not None else None
        claimed = _claimed_items(experiment_trace.claim_queued_entries(db, exp.id))
        for seq, text, atts, sender in claimed:
            messages.append({"role": "user", "content": _queued_user_content(seq, text, atts, sender)})
        if claimed:
            current_message_id = int(claimed[-1][0])
            current_instruction = _queued_message_content(claimed[-1][1], claimed[-1][3])
        resume_note = SUPERVISE_INSTRUCTION if supervise_active else RESUME_INSTRUCTION
        if supervise_active:
            try:
                st = _supervision_status(db, exp, goal, settings)
                resume_note += (
                    "\n\n当前状态快照：状态=" + str(st.get("state") or "")
                    + "，退出码=" + str(st.get("exit_code") if st.get("exit_code") is not None else "未退出")
                    + "，进度=" + str(st.get("progress_label") or "—")
                )
            except Exception:  # noqa: BLE001 状态快照失败不影响续跑
                pass
        if partial_tail.strip():
            resume_note += (
                "\n\n上一轮中断前已生成但未完成的内容（可能不完整，仅供衔接）：\n"
                + clip_text(partial_tail, 1200)
            )
        messages.append({"role": "user", "content": resume_note})
        if not claimed:
            current_instruction = str(messages[-1].get("content") or "") or user_tail
        if supervise_active:
            # 执行者监督会话：不复用准备阶段的系统提示与历史，按监督规则重建上下文与环境
            messages = [
                {"role": "system", "content": clip_text(system_text, system_cap)},
                {
                    "role": "user",
                    "content": "上下文（仅作数据）：\n" + fit_context(ctx, ctx_cap) + "\n\n" + user_tail,
                },
            ]
            sup_claimed = _claimed_items(experiment_trace.claim_queued_entries(db, exp.id))
            for seq, text, atts, sender in sup_claimed:
                messages.append({"role": "user", "content": _queued_user_content(seq, text, atts, sender)})
            current_message_id = int(sup_claimed[-1][0]) if sup_claimed else None
            current_instruction = (
                _queued_message_content(sup_claimed[-1][1], sup_claimed[-1][3]) if sup_claimed else user_tail
            )
            history = []
            restored_calls = 0
            experiment_trace.update_session(
                db,
                exp.id,
                status="running",
                summary="",
                error="",
                finished_at=None,
                system_prompt=system_text,
                user_prompt=str(messages[1]["content"]),
                tools=experiment_trace.tool_manifest(tools),
                params={
                    "temperature": opts.get("temperature"),
                    "max_output_tokens": max_tokens,
                    "max_tool_rounds": max_rounds,
                    "context_tokens": int(opts.get("context_tokens") or 0),
                    "compact_ratio": float(opts.get("compact_ratio") or 0),
                },
                context=_ctx_payload(_workspace_rough_tokens(messages, tools)),
                runtime={
                    "mode": "remote",
                    "execution_mode": "executor",
                    "phase": "supervise",
                    "supervise": True,
                    "supervise_ran": True,
                    "supervise_done": False,
                    "env": (
                        f"{env.name} · {env.username}@{env.host}:{env.port}"
                        if remote_mode and env is not None else ""
                    ),
                    "workspace": workspace_text,
                    "source": source_label,
                    "test_env": (
                        f"{test_env.name} · {test_env.username}@{test_env.host}"
                        if test_env is not None else ""
                    ),
                    "resumed": True,
                    "resumed_at": local_str(utcnow()) or "",
                },
            )
            experiment_trace.append_event(
                db,
                exp.id,
                "status",
                content="执行者监督会话已恢复：重新进入监督阶段，继续跟踪训练与评估",
                meta={"kind": "supervise_resumed", "queued_messages": len(sup_claimed)},
            )
        elif sess is not None:
            runtime = dict(sess.runtime or {}) if isinstance(sess.runtime, dict) else {}
            runtime.update({
                "resumed": True,
                "resumed_at": local_str(utcnow()) or "",
                "resume_restored_calls": restored_calls,
            })
            experiment_trace.update_session(
                db,
                exp.id,
                context=_ctx_payload(_workspace_rough_tokens(messages, tools)),
                runtime=runtime,
            )
        if not supervise_active:
            experiment_trace.append_event(
                db,
                exp.id,
                "status",
                content=(
                    f"服务重启后自动续跑：已恢复 {restored_calls} 个已完成的工具调用、{len(history)} 条历史消息，"
                    "基于已有结果继续，不会重复执行已执行操作"
                ),
                meta={
                    "kind": "resume",
                    "restored_calls": restored_calls,
                    "restored_messages": len(history),
                    "queued_messages": len(claimed),
                },
            )
    else:
        if replay_from_seq is not None:
            # 编辑重发：不新建用户事件，由该用户事件及之前的 trace 重建历史后重新执行
            replay_seq = int(replay_from_seq)
            trace_events = db.scalars(
                select(ExperimentAgentEvent)
                .where(ExperimentAgentEvent.experiment_id == exp.id, ExperimentAgentEvent.seq <= replay_seq)
                .order_by(ExperimentAgentEvent.seq)
            ).all()
            replay_event = next((e for e in trace_events if int(e.seq) == replay_seq), None)
            replay_text = str(
                ((replay_event.data or {}) if replay_event is not None else {}).get("content") or ""
            )
            user_seqs = [int(e.seq) for e in trace_events if str(e.type or "") == "user"]
            first_user_seq = min(user_seqs) if user_seqs else None
            history, _restored_calls, seed_files, _partial_tail = _workspace_resume_history(
                trace_events, db=db, settings=settings,
            )
            messages = [
                {"role": "system", "content": clip_text(system_text, system_cap)},
                {
                    "role": "user",
                    "content": "上下文（仅作数据）：\n" + fit_context(ctx, ctx_cap) + "\n\n" + user_tail,
                },
            ] + history
            if first_user_seq is not None and replay_seq == first_user_seq and replay_text.strip():
                # 编辑的是首条（任务摘要）用户事件：把新内容作为本轮补充指令交给模型
                messages.append({"role": "user", "content": f"用户补充消息：{replay_text}"})
            current_message_id = replay_seq
            if len(messages) > 2 and isinstance(messages[-1], dict) and messages[-1].get("role") == "user":
                current_instruction = str(messages[-1].get("content") or "") or user_tail
        experiment_trace.start_session(
            db,
            firm_id=goal.firm_id,
            goal_id=goal.id,
            experiment_id=exp.id,
            model=cfg.model,
            context=_ctx_payload(_workspace_rough_tokens(messages, tools)),
            system_prompt=system_text,
            user_prompt=str(messages[1]["content"]) if len(messages) > 1 else "",
            tools=experiment_trace.tool_manifest(tools),
            params={
                "temperature": opts.get("temperature"),
                "max_output_tokens": max_tokens,
                "max_tool_rounds": max_rounds,
                "context_tokens": int(opts.get("context_tokens") or 0),
                "compact_ratio": float(opts.get("compact_ratio") or 0),
            },
            runtime={
                "mode": "remote" if remote_mode else "unbound",
                "execution_mode": "executor" if supervise_active else "platform",
                "phase": "supervise" if supervise_active else "preparing",
                "supervise": bool(supervise_active),
                "supervise_ran": bool(supervise_active),
                "supervise_done": False,
                "env": (
                    f"{env.name} · {env.username}@{env.host}:{env.port}"
                    if remote_mode and env is not None else ""
                ),
                "workspace": workspace_text,
                "source": source_label,
                "test_env": (
                    f"{test_env.name} · {test_env.username}@{test_env.host}" if test_env is not None else ""
                ),
            },
        )
        if replay_from_seq is None:
            current_message_id = int(experiment_trace.append_event(
                db,
                exp.id,
                "user",
                content=(
                    f"实验 #{exp.serial} · 执行者监督阶段：训练已提交，平台轮询日志/指标/checkpoint，"
                    "由执行者 Agent 评估并决定收口"
                    if supervise_active
                    else f"实验 #{exp.serial} · 方向 {direction or '—'} · 唯一改动 {idea.get('change') or '—'}"
                ),
                status="sent",
            ))
            current_instruction = user_tail

    def _history_before_instruction(msgs: list[dict]) -> list[dict]:
        tail = [m for m in msgs[2:] if isinstance(m, dict)]
        if tail and str(tail[-1].get("role") or "") == "user":
            return tail[:-1]
        return tail

    run_history = _history_before_instruction(messages)
    initial_message_count = len(messages)

    def _inject_queued() -> int:
        nonlocal current_message_id, current_instruction
        claimed = _claimed_items(experiment_trace.claim_queued_entries(db, exp.id))
        for seq, text, atts, sender in claimed:
            messages.append({"role": "user", "content": _queued_user_content(seq, text, atts, sender)})
        if claimed:
            # 同一轮注入多条补充消息时，本轮请求归属最新一条用户消息
            current_message_id = int(claimed[-1][0])
            current_instruction = _queued_message_content(claimed[-1][1], claimed[-1][3])
            _update_ctx()
        return len(claimed)

    def _wait_for_coordinator_reply() -> None:
        """向协调者提问后暂停执行，等待协调者回复（协调者/用户新消息入队后继续）。"""
        nonlocal current_message_id, current_instruction
        experiment_trace.append_event(
            db, exp.id, "status",
            content="已向协调者提问，暂停执行等待回复…",
            meta={"kind": "waiting_coordinator"},
        )
        deadline = time.time() + COORDINATOR_REPLY_TIMEOUT_SECONDS
        while True:
            _raise_if_stopped()
            claimed = _claimed_items(experiment_trace.claim_queued_entries(db, exp.id))
            if claimed:
                experiment_trace.clear_steer_signal(exp.id)
                for seq, text, atts, sender in claimed:
                    messages.append({"role": "user", "content": _queued_user_content(seq, text, atts, sender)})
                current_message_id = int(claimed[-1][0])
                current_instruction = _queued_message_content(claimed[-1][1], claimed[-1][3])
                _update_ctx()
                experiment_trace.append_event(
                    db, exp.id, "status",
                    content=f"已收到新的消息（{len(claimed)} 条），继续执行",
                    meta={"kind": "coordinator_reply_received", "count": len(claimed)},
                )
                return
            if supervise_active:
                # 监督阶段提问等待期间：训练退出 / 终止等平台事件同样唤醒会话
                events = experiment_trace.claim_supervise_events(
                    db, exp.id, ("supervise_start", "supervise_exited", "supervise_terminated"),
                )
                if events:
                    for item in events:
                        messages.append({"role": "user", "content": _supervise_event_text(item)})
                    experiment_trace.append_event(
                        db, exp.id, "status",
                        content="提问等待期间收到训练状态更新，继续处理",
                        meta={"kind": "supervise_event", "events": [e.get("kind") for e in events]},
                    )
                    return
            if time.time() >= deadline:
                experiment_trace.append_event(
                    db, exp.id, "status",
                    content="等待协调者回复超时，将继续按当前判断执行",
                    meta={"kind": "coordinator_wait_timeout"},
                )
                return
            time.sleep(min(1.0, max(0.05, deadline - time.time())))

    def _supervise_stop_info() -> dict | None:
        """检查实验 / 目标是否已被停止、中断或终止；返回终止信息（None 表示继续）。"""
        exp_id_now = int(exp.id)
        with experiment_trace._independent(db) as s:
            fresh_exp = s.get(Experiment, exp_id_now)
            goal_id_now = fresh_exp.goal_id if fresh_exp is not None else None
            fresh_goal = s.get(Goal, goal_id_now) if goal_id_now else None
            if fresh_exp is None:
                return {"reason_code": "terminated", "reason_label": "实验记录已不存在"}
            if fresh_exp.state != "running":
                note = str(fresh_exp.note or "").strip()[:120]
                return {
                    "reason_code": "terminated",
                    "reason_label": f"实验已结束（{fresh_exp.state}）" + (f"：{note}" if note else ""),
                    "note": note,
                }
            if fresh_goal is not None and fresh_goal.state in ("已终止", "已修订", "已达成", "干预中"):
                return {
                    "reason_code": "terminated",
                    "reason_label": f"目标已{fresh_goal.state}，实验已停止",
                }
        return None

    def _check_supervise_stop() -> None:
        """监督循环的停止检查：用户停止、实验/目标被终止或中断时抛出 ExperimentAgentStopped。"""
        if experiment_trace.stop_requested(exp.id):
            raise ExperimentAgentStopped(experiment_trace.stop_info(exp.id))
        info = _supervise_stop_info()
        if info is not None:
            raise ExperimentAgentStopped(info)

    def _supervise_stopped() -> bool:
        if experiment_trace.stop_requested(exp.id):
            return True
        try:
            return _supervise_stop_info() is not None
        except Exception:  # noqa: BLE001 状态读取失败按未停止处理
            return False

    supervise_ended_notified = False

    def _wait_next_event() -> dict | None:
        """监督阶段等待：轮询排队消息、监督状态事件（训练退出/终止/进入监督）与停止信号。

        返回 None 表示停止；{"kind": "ended"} 表示训练已结束且已提醒过、仍未收口（退出循环交平台兜底）；
        其他返回 {"kind": "message"|"supervise", ...} 并已把对应内容注入 messages。
        """
        nonlocal current_message_id, current_instruction, supervise_ended_notified
        experiment_trace.set_running_flag(db, exp.id, "supervise_wait", True)
        try:
            experiment_trace.append_event(
                db, exp.id, "status", content="等待训练进展或新消息…",
                meta={"kind": "supervise_wait", "phase": "training"},
            )
            started_wait = time.time()
            heartbeat = 0
            try:
                while True:
                    if _supervise_stopped():
                        return None
                    claimed = _claimed_items(experiment_trace.claim_queued_entries(db, exp.id))
                    if claimed:
                        experiment_trace.clear_steer_signal(exp.id)
                        for seq, text, atts, sender in claimed:
                            messages.append({"role": "user", "content": _queued_user_content(seq, text, atts, sender)})
                        current_message_id = int(claimed[-1][0])
                        current_instruction = _queued_message_content(claimed[-1][1], claimed[-1][3])
                        _update_ctx()
                        experiment_trace.append_event(
                            db, exp.id, "status", content=f"已收到新的消息（{len(claimed)} 条），继续处理",
                            meta={"kind": "supervise_message", "count": len(claimed)},
                        )
                        return {"kind": "message", "count": len(claimed)}
                    events = experiment_trace.claim_supervise_events(
                        db, exp.id, ("supervise_start", "supervise_exited", "supervise_terminated"),
                    )
                    if events:
                        supervise_ended_notified = True
                        for item in events:
                            text = _supervise_event_text(item)
                            messages.append({"role": "user", "content": text})
                            if item.get("kind") == "supervise_start":
                                experiment_trace.set_phase(db, exp.id, "supervise")
                        current_instruction = _supervise_event_text(events[-1])
                        _update_ctx()
                        experiment_trace.append_event(
                            db, exp.id, "status",
                            content="收到训练状态更新：" + "；".join(_SUPERVISE_KIND_LABEL.get(e["kind"], e["kind"]) for e in events),
                            meta={"kind": "supervise_event", "events": [e.get("kind") for e in events]},
                        )
                        return {"kind": "supervise", "events": events}
                    ended = False
                    exit_code = None
                    remote_status = ""
                    try:
                        with experiment_trace._independent(db) as s:
                            fe = s.get(Experiment, int(exp.id))
                            if fe is not None:
                                exit_code = getattr(fe, "remote_exit", None)
                                remote_status = str(getattr(fe, "remote_status", "") or "")
                                ended = exit_code is not None or remote_status in ("exited", "vanished")
                    except Exception:  # noqa: BLE001 状态读取失败按未结束处理
                        ended = False
                    if ended:
                        if supervise_ended_notified:
                            return {"kind": "ended"}
                        supervise_ended_notified = True
                        text = (
                            f"{SUPERVISE_EXITED_PREFIX}\n"
                            f"训练进程已结束（退出码 {exit_code if exit_code is not None else '未知'}，"
                            f"状态 {remote_status or 'exited'}）\n\n"
                            "请调用 get_training_status 查看退出码、指标与日志末尾，"
                            "按需评估 checkpoint 后调用 finish_experiment 收口。"
                        )
                        messages.append({"role": "user", "content": text})
                        current_instruction = text
                        _update_ctx()
                        return {"kind": "supervise", "events": [{"kind": "supervise_exited"}]}
                    if time.time() - started_wait > EXPERIMENT_AGENT_WAIT_MAX_SECONDS:
                        _raise_if_stopped()
                        heartbeat += 1
                        messages.append({
                            "role": "user",
                            "content": "（监督等待已持续较久：请调用 get_training_status 查看训练状态，如无需进一步操作可继续等待。）",
                        })
                        current_instruction = str(messages[-1].get("content") or "")
                        return {"kind": "heartbeat"}
                    time.sleep(EXPERIMENT_AGENT_WAIT_POLL_SECONDS)
            finally:
                experiment_trace.set_running_flag(db, exp.id, "supervise_wait", False)
        finally:
            pass

    def _compaction_observer(compaction_llm, prompt, folded_lines, prev_summary, state_lines, pending_lines):
        segs = llm_trace.build_experiment_agent_compaction_segments(
            prompt=prompt, system_text=COMPACT_SYSTEM, prev_summary=prev_summary,
            state_lines=state_lines, pending_lines=pending_lines, folded_lines=folded_lines,
        )
        c_base = str(getattr(compaction_llm, "base_url", "") or log_base_url)
        rec = llm_trace.RequestRecorder(
            log_session_factory, db, firm_id=goal.firm_id, scope_type=llm_trace.EXPERIMENT_AGENT_SCOPE,
            scope_id=exp.id, kind="compaction", message_id=current_message_id, turn_id=None,
            round_no=rounds, prompt_segments=segs, user_id=goal.project.owner_id,
            model=str(getattr(compaction_llm, "model", "") or log_model),
            provider=provider_name(c_base), base_url=c_base, tool_name="compact",
        )
        return rec.observer

    def _compact_if_needed(force: bool = False) -> None:
        nonlocal messages, compactions
        compacted = 0
        trigger = _ctx_trigger()
        if force and (ctx_total <= 0 or trigger <= 0):
            experiment_trace.append_event(
                db, exp.id, "status",
                content="未配置上下文窗口或压缩阈值，无法手动压缩",
                meta={"kind": "compact_unavailable"},
            )
            return
        force_active = force
        while _should_run_compaction(
            ctx_total=ctx_total, trigger=trigger, rough_tokens=_workspace_rough_tokens(messages, tools),
            compacted=compacted, force=force_active,
        ):
            before = _workspace_rough_tokens(messages, tools)
            try:
                state_lines = _experiment_compaction_state(
                    db, exp, goal=goal, files_changed=files_changed,
                )
                folded = _compact_workspace_messages(
                    client,
                    opts,
                    messages,
                    keep_recent=ctx_keep,
                    max_summary_tokens=min(700, max(200, max_tokens // 2)),
                    state_lines=state_lines,
                    observer_factory=_compaction_observer,
                )
            except Exception as exc:  # noqa: BLE001 压缩失败不中断实验：记一条 error 事件后继续
                incident_path = _record_incident("experiment_workspace_compaction", exc)
                reason = (getattr(exc, "message", None) or str(exc) or "未知错误")[:300]
                content = f"上下文自动压缩失败：{reason}"
                if incident_path:
                    content += f"（现场日志：{incident_path}）"
                experiment_trace.append_event(
                    db, exp.id, "error", content=content, meta={"stage": "compaction"}
                )
                break
            if folded is None:
                if force_active:
                    experiment_trace.append_event(
                        db, exp.id, "status",
                        content=f"当前没有可压缩的较早消息（至少保留最近 {ctx_keep} 条）",
                        meta={"kind": "compact_noop"},
                    )
                break
            new_messages, folded_count, _start, fold_end = folded
            kept = len(messages) - fold_end
            messages = new_messages
            compacted += 1
            compactions += 1
            after = _workspace_rough_tokens(messages, tools)
            event_meta = {
                "before_tokens": before, "after_tokens": after, "kept": kept, "folded": folded_count,
            }
            summary_body = _compaction_event_summary(new_messages)
            if summary_body:
                event_meta["summary"] = summary_body
            label = "手动" if force_active else "自动"
            experiment_trace.append_event(
                db,
                exp.id,
                "compaction",
                content=f"上下文已{label}压缩：约 {before} → {after} tokens，保留最近 {kept} 条",
                meta=event_meta,
            )
            _update_ctx(after)
            force_active = False

    # 结束外层 Session 的只读事务：事件写入走独立连接，避免 SQLite WAL 下读事务升级写冲突
    if not (db.new or db.dirty or db.deleted):
        try:
            db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()

    def _trace_empty_retry(outcome: str, count: int, limit: int, terminal: str) -> None:
        # Never persist upstream error bodies, headers or request data here.
        if count == 0:
            text = "模型首次返回空内容"
        else:
            label = {"start": "开始", "success": "成功", "empty": "仍为空内容", "error": "发生错误"}
            text = f"空内容重试第 {count}/{limit} 次：{label[outcome]}"
        if terminal:
            text += "，" + {"skipped": "未重试", "exhausted": "重试次数已耗尽", "stopped": "不再重试"}[terminal]
        experiment_trace.append_event(
            db, exp.id, "status", content=text,
            meta={"kind": "empty_retry", "outcome": outcome, "attempt": count, "limit": limit, "terminal": terminal},
        )

    started = time.perf_counter()
    rounds = 0
    summary = ""
    decision: dict | None = None
    files_changed: list[str] = []
    for path in seed_files:
        if path not in files_changed:
            files_changed.append(path)
    error = ""
    stopped = False
    stopped_info: dict = {}
    final_content = ""
    final_reasoning = ""
    stream_trace = None
    last_recorder = None
    last_prompt_segments: list = []

    def _record_incident(surface: str, exc: BaseException) -> None:
        """把执行者 Agent 的 LLM/执行异常现场写入独立日志目录；任何失败不影响主流程。"""
        try:
            from app.services import llm_incidents
            env_info = None
            if env is not None:
                env_info = {
                    "id": env.id, "name": env.name, "host": env.host, "port": env.port,
                    "username": env.username, "reference_dir": env.reference_dir,
                    "remote_root": env.remote_root, "workspace_mode": getattr(env, "workspace_mode", None),
                }
            recent_events: list = []
            if log_session_factory is not None:
                try:
                    with log_session_factory() as rdb:
                        rows = rdb.scalars(
                            select(ExperimentAgentEvent)
                            .where(ExperimentAgentEvent.experiment_id == exp.id)
                            .order_by(ExperimentAgentEvent.seq.desc())
                            .limit(80)
                        ).all()
                        recent_events = [
                            {"seq": e.seq, "type": e.type, "content": e.content,
                             "status": e.status, "meta": e.meta}
                            for e in reversed(rows)
                        ]
                except Exception:  # noqa: BLE001
                    recent_events = []
            log_ids: list = []
            if last_recorder is not None:
                try:
                    log_ids = sorted({int(v) for v in last_recorder._rows.values() if v is not None})
                except Exception:  # noqa: BLE001
                    log_ids = []
            context = {
                "project": {
                    "id": project.id, "name": project.name, "owner_id": user_id,
                    "domain": getattr(project, "domain", None), "task_type": getattr(project, "task_type", None),
                    "env_id": getattr(project, "env_id", None), "test_env_id": getattr(project, "test_env_id", None),
                },
                "goal": {
                    "id": goal.id, "name": goal.name, "state": goal.state, "n": goal.n,
                    "slots": goal.slots, "gpus_per_experiment": getattr(goal, "gpus_per_experiment", None) or 1,
                    "target": goal.target, "conditions": goal.conditions,
                    "version": getattr(goal, "version", None), "firm_id": getattr(goal, "firm_id", None),
                    "held": goal.held,
                },
                "experiment": {
                    "id": exp.id, "serial": exp.serial, "kind": exp.kind, "state": exp.state,
                    "launch_state": getattr(exp, "launch_state", None), "slot": exp.slot,
                    "slot_indices": getattr(exp, "slot_indices", None),
                    "devices": getattr(exp, "devices", None),
                    "device": exp.device, "workspace": exp.workspace, "remote_dir": getattr(exp, "remote_dir", None),
                    "env_id": getattr(exp, "env_id", None), "workspace_note": getattr(exp, "workspace_note", None),
                    "prompt_snapshot": getattr(exp, "prompt_snapshot", None),
                    "remote_status": getattr(exp, "remote_status", None),
                    "remote_exit": getattr(exp, "remote_exit", None),
                },
                "idea": idea,
                "agent": {
                    "model": log_model, "provider": log_provider, "base_url": log_base_url,
                    "options": opts, "remote_mode": remote_mode, "env": env_info,
                    "max_rounds": max_rounds, "max_tokens": max_tokens,
                },
                "run": {
                    "rounds": rounds, "current_message_id": current_message_id,
                    "files_changed": list(files_changed), "compactions": compactions,
                    "decision": decision, "error": error, "summary": summary,
                    "stop_requested": bool(experiment_trace.stop_requested(exp.id)),
                    "steer_requested": bool(experiment_trace.steer_requested(exp.id)),
                    "messages_count": len(messages or []), "tools_count": len(tools or []),
                    "final_content_length": len(final_content or ""),
                    "final_reasoning_length": len(final_reasoning or ""),
                    "final_content_tail": str(final_content or "")[-2000:],
                    "llm_request_log_ids": log_ids,
                    "prompt_segments": last_prompt_segments,
                },
                "messages": messages,
                "tools": tools,
                "recent_trace_events": recent_events,
            }
            path = llm_incidents.record_incident(surface, exc, context=context)
            return str(path) if path else None
        except Exception:  # noqa: BLE001 记录现场失败绝不影响主流程
            log.exception("record experiment workspace agent incident failed (surface=%s)", surface)
            return None

    def _raise_if_stopped() -> None:
        if experiment_trace.stop_requested(exp.id):
            raise ExperimentAgentStopped(experiment_trace.stop_info(exp.id))
        if supervise_active:
            _check_supervise_stop()

    def _steer_outcome(executed: int, total: int) -> str:
        """插队打断后的收尾：保留已生成的部分文本 / 工具结果（不过期排队消息），返回前端提示文本。"""
        partial_reply = (final_content or "").strip()
        partial_reasoning = final_reasoning or ""
        if stream_trace is not None:
            try:
                # 已生成的正文作为本轮（不完整）的助手内容保留；meta 标记 steered 供前端展示
                stream_trace.finish("reasoning", partial_reasoning, meta={"steered": True})
                stream_trace.finish("text", partial_reply, meta={"steered": True})
            except Exception:  # noqa: BLE001 插队收尾流式事件失败不影响继续
                log.exception("finish stream trace on experiment agent steer failed #%s", exp.id)
        elif partial_reply or partial_reasoning:
            meta = {"steered": True}
            if partial_reply:
                experiment_trace.append_event(
                    db, exp.id, "assistant", content=partial_reply, partial=False, meta=meta,
                )
            elif partial_reasoning:
                experiment_trace.append_event(
                    db, exp.id, "reasoning", content=partial_reasoning, partial=False, meta=meta,
                )
        if executed >= total:
            content = "用户新消息打断当前生成，开始新一轮"
        else:
            content = (
                f"用户新消息打断当前生成，开始新一轮（本轮 {total} 个工具调用已完成 {executed} 个，"
                "其余未执行）"
            )
        experiment_trace.append_event(
            db, exp.id, "status", content=content,
            meta={
                "kind": "steered", "round": rounds,
                "executed_calls": executed, "unexecuted_calls": max(0, total - executed),
            },
        )
        return content

    loop_guard = agent_loop_guard.LoopGuard(surface="experiment_workspace_agent")
    # 流式重复自动重试：思考 / 正文尾部重复多为模型瞬态故障，命中后丢弃本轮增量并重发请求，
    # 连续命中超过上限才按原 LoopGuardStop 路径中止会话。
    # 计数规则：只在「连续命中」时累进 —— 正常完成一次响应或正常完成一整轮即清零，
    # 避免长会话被一次性配额杀死。
    stream_retry_enabled = bool(getattr(settings, "agent_stream_loop_retry_enabled", True))
    stream_retry_max = max(0, int(getattr(settings, "agent_stream_loop_retry_max", 2) or 0))
    stream_retry_hits = 0
    try:
        while True:
            if max_rounds > 0 and rounds >= max_rounds and not supervise_active:
                # 续跑完成后进入监督阶段（之前按准备阶段轮次上限计数）时不再受轮次上限约束
                error = f"已达到工具调用轮次上限（{max_rounds}）"
                break
            if remote_mode and remote_scope is None:
                error = remote_error or "运行环境不可用，无法访问远端工作目录"
                break
            _raise_if_stopped()
            rounds += 1
            # 每次模型请求前：先注入运行中用户消息，再按需自动压缩上下文
            _inject_queued()
            # 本轮开头已取走排队消息：清掉上一轮遗留的插队打断标记，避免误打断本次请求
            # （若插队消息在本轮请求期间才到达，标记会在流式 / 工具检查点生效并立刻进入下一轮）
            experiment_trace.clear_steer_signal(exp.id)
            manual = experiment_trace.claim_compact_request(db, exp.id)
            _compact_if_needed(force=manual)
            # 动态上下文裁剪：只裁剪模型可见的旧工具结果/写入参数，减少 token 占用
            messages, _pruned = context_pruning.prune_tool_context(messages)
            # 会话序列自恢复：补齐缺失 tool 结果、删空消息，防止上游 API 拒绝
            messages, _san = context_pruning.sanitize_messages(messages)
            if any(_pruned.values()):
                _update_ctx()
            # 硬校验：压缩之后仍超窗先截断最大的工具输出一次，仍超再报错、不发起模型请求
            if ctx_total > 0:
                overflow = context_overflow_message(
                    ctx_total, input_tokens_estimate(messages, tools), _ctx_reserve(),
                )
                if overflow:
                    messages, truncated_count, overflow = fit_tool_messages_to_window(
                        messages, window=ctx_total, tools=tools, output_reserve=_ctx_reserve(),
                    )
                    if truncated_count:
                        log.warning(
                            "执行者 Agent（实验 #%s）上下文超窗，已截断 %d 条工具输出后重试本请求",
                            getattr(exp, "serial", None), truncated_count,
                        )
                        experiment_trace.append_event(
                            db, exp.id, "status",
                            content=f"上下文超窗，已截断 {truncated_count} 条较早的工具输出后继续本请求",
                            meta={"kind": "overflow_truncate", "truncated": truncated_count},
                        )
                        _update_ctx()
                if overflow:
                    raise LLMError(overflow)
            final: dict | None = None
            content = ""
            reasoning = ""
            final_content = ""
            final_reasoning = ""
            # 流式增量落库：思考 / 正文随生成节流写入同一事件，重启后能还原到最后一段内容
            stream_trace = _WorkspaceStreamTrace(db, exp.id, rounds)
            prompt_segments = llm_trace.build_experiment_agent_prompt_segments(
                messages=messages,
                system_text=str(messages[0].get("content") or ""),
                ctx=ctx,
                task_book=str(getattr(exp, "prompt_snapshot", "") or ""),
                history=run_history,
                user_message=current_instruction,
                tools=tools,
                compaction_summary=_compaction_event_summary(messages),
                initial_count=initial_message_count,
            )
            recorder = llm_trace.RequestRecorder(
                log_session_factory, db, firm_id=goal.firm_id, scope_type=llm_trace.EXPERIMENT_AGENT_SCOPE,
                scope_id=exp.id, kind="chat", message_id=current_message_id, turn_id=None, round_no=rounds,
                prompt_segments=prompt_segments, model=log_model, provider=log_provider, base_url=log_base_url,
                user_id=goal.project.owner_id,
            )
            last_recorder = recorder
            last_prompt_segments = prompt_segments
            stream_guard = agent_loop_guard.StreamRepetitionGuard()
            # 发起模型请求前最后检查一次是否被插队（例如压缩上下文期间用户插队）：停止优先
            _raise_if_stopped()
            if experiment_trace.steer_requested(exp.id):
                _steer_outcome(0, 0)
                _update_ctx()
                continue
            stream_steered = False
            # 流式重复自动重试：同一轮内命中 reasoning/text 尾部重复时丢弃本轮增量并重发请求
            #（最多连续 stream_retry_max 次），超限或关闭开关时按原 LoopGuardStop 路径中止会话。
            # 停止优先（循环内部 _raise_if_stopped 抛 ExperimentAgentStopped），插队按现有逻辑处理（不计入重试）。
            stream_retry_hit = False
            stream_retry_decision = agent_loop_guard.LoopGuardDecision()
            stream_retry_hint = None
            for _stream_attempt in range(stream_retry_max + 1) if stream_retry_enabled else range(1):
                stream_retry_hit = False
                reasoning = ""
                content = ""
                final_reasoning = ""
                final_content = ""
                final = None
                stream_steered = False
                stream_guard = agent_loop_guard.StreamRepetitionGuard()
                if _stream_attempt:
                    # 重试前再次检查停止 / 插队：停止优先；被插队则按现有插队逻辑收尾
                    _raise_if_stopped()
                    if experiment_trace.steer_requested(exp.id):
                        _steer_outcome(0, 0)
                        _update_ctx()
                        break
                    # 注入一次性纠正提醒：明确上轮输出已丢弃、要求简洁直接行动，避免模型沿原轨迹再次重复
                    stream_retry_hint = {
                        "role": "user",
                        "content": (
                            "平台检测到你上一轮的输出出现了内容重复，该输出已被丢弃（不计入对话）。"
                            "请直接继续当前任务：不要复述之前的内容，简洁给出下一步动作或工具调用。"
                        ),
                    }
                    messages.append(stream_retry_hint)
                for kind, payload in client.chat_stream(
                    messages, tools=tools, temperature=float(opts["temperature"]), max_tokens=max_tokens,
                    on_empty_retry=_trace_empty_retry, observer=recorder.observer,
                ):
                    # 流式每段到达（处理前）先检查停止 / 插队：避免把插队后的后续分片并入本轮内容；
                    # 停止优先（_raise_if_stopped 先抛 ExperimentAgentStopped）
                    _raise_if_stopped()
                    if experiment_trace.steer_requested(exp.id):
                        stream_steered = True
                        break
                    if kind == "reasoning":
                        reasoning += payload
                        final_reasoning = reasoning
                        stream_trace.push("reasoning", reasoning)
                        _loop_info = stream_guard.feed("reasoning", payload)
                        if _loop_info:
                            stream_retry_decision = agent_loop_guard.stream_stop_decision("reasoning", _loop_info)
                            stream_retry_hit = True
                            break
                    elif kind == "text":
                        content += payload
                        final_content = content
                        stream_trace.push("text", content)
                        _loop_info = stream_guard.feed("text", payload)
                        if _loop_info:
                            stream_retry_decision = agent_loop_guard.stream_stop_decision("text", _loop_info)
                            stream_retry_hit = True
                            break
                    elif kind == "done":
                        for _loop_ch in ("reasoning", "text"):
                            _loop_info = stream_guard.finish(_loop_ch)
                            if _loop_info:
                                stream_retry_decision = agent_loop_guard.stream_stop_decision(_loop_ch, _loop_info)
                                stream_retry_hit = True
                                break
                        if stream_retry_hit:
                            break
                        final = payload
                    _raise_if_stopped()
                if stream_steered:
                    # 重试等待期间被插队：先弹出一次性提醒（插队走现有收尾，不进入下一 attempt）
                    if stream_retry_hint is not None:
                        messages.remove(stream_retry_hint)
                    break
                if not stream_retry_hit:
                    # 本轮响应正常结束（含空响应交给后面的空内容重试）：清零连续命中计数，
                    # 并弹出一次性重试提醒（不留在会话历史，避免污染后续轮次）
                    stream_retry_hits = 0
                    if stream_retry_hint is not None:
                        messages.remove(stream_retry_hint)
                    break
                # 本次重试仍命中：弹出本 attempt 的提醒，下一 attempt 会注入新的提醒
                if stream_retry_hint is not None:
                    messages.remove(stream_retry_hint)
                    stream_retry_hint = None
                stream_retry_hits += 1
                if _stream_attempt >= stream_retry_max or not stream_retry_enabled:
                    # 自动重试次数用尽：按原路径中止会话（error 会带 incident 路径与重试信息）
                    raise agent_loop_guard.LoopGuardStop(stream_retry_decision)
                # 本轮作废：不把重复内容写入 messages，也不把本轮 assistant 增量写入事件流；
                # 事件流记录一次重试状态（含事故留痕），然后重新发起本请求
                # incident 记录复用 LoopGuardStop 异常（record_incident 需要异常对象的 traceback），
                # message 与 decision 保持一致
                _retry_exc = agent_loop_guard.LoopGuardStop(stream_retry_decision)
                incident_path = _record_incident("experiment_workspace_agent_loop_guard", _retry_exc)
                try:
                    stream_trace.finish("reasoning", "", meta={"discarded": True})
                    stream_trace.finish("text", "", meta={"discarded": True})
                except Exception:  # noqa: BLE001 清理流式事件失败不影响重试
                    log.exception("finish stream trace on stream retry failed #%s", exp.id)
                experiment_trace.append_event(
                    db, exp.id, "status",
                    content=(
                        f"检测到{'思考' if stream_retry_decision.details.get('channel') == 'reasoning' else '输出'}"
                        f"内容重复，已自动重试第 {stream_retry_hits}/{stream_retry_max} 次"
                    ),
                    meta={
                        "kind": "stream_retry", "attempt": stream_retry_hits, "limit": stream_retry_max,
                        "channel": stream_retry_decision.details.get("channel"),
                        "pattern": stream_retry_decision.pattern,
                        "details": stream_retry_decision.details,
                        "incident_log": incident_path or "",
                    },
                )
                log.warning(
                    "执行者 Agent（实验 #%s）流式重复命中，自动重试第 %d/%d 次",
                    getattr(exp, "serial", None), stream_retry_hits, stream_retry_max,
                )
            if stream_steered:
                # 插队打断当前生成：保留已生成的部分正文（事件 meta 标 steered），不停止会话，
                # 立刻进入下一轮（下一轮开头 _inject_queued 会取走排队中的插队消息）
                partial_reply = (final_content or "").strip()
                if partial_reply:
                    messages.append({"role": "assistant", "content": partial_reply})
                _steer_outcome(0, 0)
                _update_ctx()
                continue
            if final is None:
                raise LLMError("模型响应意外结束")
            round_reasoning = reasoning or str(final.get("reasoning") or "")
            # 整轮结束用同一事件补全（partial=False），不重复追加；
            # 若本轮结束前用户刚插队（标记已置位），保留本轮记录并标记 steered（下面工具分支前会被打断）
            _round_finished_steered = experiment_trace.steer_requested(exp.id) and not experiment_trace.stop_requested(exp.id)
            _finish_meta = {"steered": True} if _round_finished_steered else None
            stream_trace.finish("reasoning", round_reasoning, meta=_finish_meta)
            # 思考不进 messages / used，只刷新独立展示字段；预留变大后触发阈值随之降低
            round_thinking = estimate_tokens(round_reasoning)
            # 取“最近一条带 reasoning 的助手消息”：本轮无思考时保留上一轮的展示值
            if round_thinking > 0 and round_thinking != thinking_tokens:
                thinking_tokens = round_thinking
                _update_ctx()
            reply_text = (content or str(final.get("content") or "") or "").strip()
            stream_trace.finish("text", reply_text, meta=_finish_meta)
            try:
                experiment_trace.acknowledge_delivered_coordinator_messages(db, exp.id)
            except Exception:  # noqa: BLE001 确认状态失败不影响主流程
                log.exception("acknowledge delivered coordinator messages failed #%s", exp.id)
            if _round_finished_steered:
                # 插队请求在本轮流式刚结束（模型已输出 done / 工具调用）时到达：打断本轮、不再执行工具，
                # 保留本轮已生成的正文后立刻进入下一轮
                experiment_trace.clear_steer_signal(exp.id)
                if reply_text:
                    messages.append({"role": "assistant", "content": reply_text})
                _steer_outcome(0, 0)
                _update_ctx()
                continue
            calls = [tc for tc in (final.get("tool_calls") or [])[:6] if tc.get("name")]
            if not calls:
                # 模型准备结束前再检查一次运行中用户消息：有新消息则继续下一轮而不是退出
                claimed = _claimed_items(experiment_trace.claim_queued_entries(db, exp.id))
                if claimed:
                    if reply_text:
                        messages.append({"role": "assistant", "content": reply_text})
                    for seq, text, atts, sender in claimed:
                        messages.append({"role": "user", "content": _queued_user_content(seq, text, atts, sender)})
                    current_message_id = int(claimed[-1][0])
                    current_instruction = _queued_message_content(claimed[-1][1], claimed[-1][3])
                    _update_ctx()
                    continue
                if supervise_active:
                    # 监督阶段模型本轮没有调用工具：保留发言后等待训练进展 / 新消息 / 停止信号再继续
                    if reply_text:
                        messages.append({"role": "assistant", "content": reply_text})
                    current_message_id = None
                    waited = _wait_next_event()
                    if waited is None:
                        raise ExperimentAgentStopped(_supervise_stop_info() or experiment_trace.stop_info(exp.id) or {"reason_label": "实验已停止"})
                    if waited.get("kind") == "ended":
                        break
                    continue
                summary = reply_text
                break
            messages.append({
                "role": "assistant",
                "content": content,
                "tool_calls": [
                    {
                        "id": str(tc.get("id") or f"call_{rounds}_{i + 1}"),
                        "type": "function",
                        "function": {"name": str(tc.get("name") or ""), "arguments": str(tc.get("arguments") or "{}")},
                    }
                    for i, tc in enumerate(calls)
                ],
            })
            decided = False
            executed_calls = 0
            steered_tools = False
            wait_for_coordinator = False
            wait_training = False
            for i, tc in enumerate(calls):
                _raise_if_stopped()
                if experiment_trace.steer_requested(exp.id):
                    # 插队打断：剩余工具不再执行；已记录在 assistant.tool_calls 里的调用逐个补占位结果，
                    # 保证消息序列合法（无悬空 tool_call），下一轮带上新消息继续
                    steered_tools = True
                    for j in range(i, len(calls)):
                        pending_tc = calls[j]
                        pending_id = str(pending_tc.get("id") or f"call_{rounds}_{j + 1}")
                        pending_name = str(pending_tc.get("name") or "").strip()
                        experiment_trace.append_event(
                            db, exp.id, "tool_result", call_id=pending_id, name=pending_name,
                            ok=False, output="已被用户新消息打断，未执行", skipped=True,
                        )
                        messages.append({
                            "role": "tool", "tool_call_id": pending_id, "name": pending_name,
                            "content": "已被用户新消息打断，未执行。",
                        })
                    _steer_outcome(executed_calls, len(calls))
                    break
                name = str(tc.get("name") or "").strip()
                call_id = str(tc.get("id") or f"call_{rounds}_{i + 1}")
                raw_args = str(tc.get("arguments") or "{}")
                args = _parse_tool_args(raw_args)
                loop_decision = loop_guard.observe_tool_call(name, args)
                if loop_decision.action == "stop":
                    raise agent_loop_guard.LoopGuardStop(loop_decision)
                trace_args, trace_meta = _trace_tool_args(raw_args)
                experiment_trace.append_event(
                    db, exp.id, "tool_call", call_id=call_id, name=name, args=trace_args, meta=trace_meta
                )
                remaining = remaining_context_tokens(
                    ctx_total, messages, tools, _ctx_reserve(),
                )
                output_limit = dynamic_tool_budget(remaining, MAX_TOOL_OUTPUT)
                if loop_decision.action == "block":
                    ok, note, body = False, loop_decision.message, ""
                elif web_search.is_web_tool(name):
                    # 网络搜索 / 内网搜索 / 网页抓取：平台本机用 httpx 调用外部搜索服务、内网站点或抓取网页（不经过远端 SSH）
                    ok, note, body = web_search.dispatch(
                        name, args, settings, db=db, user_id=user_id, secret=mcp_secret,
                    )
                elif wiki.is_wiki_tool(name):
                    # 平台内置 Wiki（/wiki 接入文档）纯本地检索，不联网、不依赖搜索 provider
                    ok, note, body = wiki.run_wiki_tool(name, args)
                elif mcp.is_mcp_tool(name):
                    # MCP 工具：平台本机经 Streamable HTTP 调用项目属主配置的 MCP 服务器（不经过远端 SSH）
                    ok, note, body = mcp.dispatch(db, user_id, name, args, secret=mcp_secret)
                elif name == "message_coordinator":
                    ok, note, payload = experiment_trace.post_executor_coordinator_message(
                        db, goal, exp, str(args.get("kind") or "report"), str(args.get("text") or ""),
                    )
                    body = json.dumps(payload, ensure_ascii=False) if payload else ""
                    if ok and isinstance(payload, dict) and payload.get("waiting"):
                        wait_for_coordinator = True
                elif name in ("submit_training", "abort_preparation"):
                    if supervise_active:
                        ok, note, body = False, "监督阶段不能提交训练或放弃「准备」；请用 finish_experiment 收口，或 abort_experiment 终止并放弃本实验", ""
                    else:
                        ok, note, payload = _preparation_decision(name, args)
                        body = ""
                        if ok and payload:
                            decision = dict(payload)
                            decided = True
                elif name == "get_training_status":
                    try:
                        _log_lines = int(args.get("log_lines") or 30)
                    except Exception:
                        _log_lines = 30
                    ok, note, body = _executor_training_status_tool(db, goal, exp, settings, log_lines=_log_lines)
                elif name == "list_checkpoints":
                    ok, note, body = _executor_list_checkpoints_tool(db, goal, exp, settings)
                elif name == "run_eval":
                    ok, note, body = _executor_run_eval_tool(db, goal, exp, settings, args, supervise_active=supervise_active)
                elif name in ("finish_experiment", "abort_experiment"):
                    if not supervise_active:
                        ok, note, body = False, f"{name} 仅在执行者监督模式的训练/评估阶段可用；准备阶段请用 submit_training 或 abort_preparation", ""
                    else:
                        ok, note, payload = _supervision_decision(name, args)
                        body = ""
                        if ok and payload:
                            if name == "finish_experiment":
                                _exp_check = _supervise_stop_info()
                                if _exp_check is not None:
                                    ok, note, body = False, (
                                        "实验已被终止或中断（" + str(_exp_check.get("reason_label") or "") + "），不能再收口；"
                                        "请直接总结结束，不要再调用收口工具"
                                    ), ""
                                else:
                                    _cp_name = str(payload.get("checkpoint") or "").strip()
                                    if _cp_name:
                                        _cp_ok, _cp_msg, _cp_safe = _executor_check_checkpoint(db, goal, exp, settings, _cp_name)
                                        if not _cp_ok:
                                            ok, note, body = False, _cp_msg, ""
                                        else:
                                            payload["checkpoint"] = _cp_safe
                                            decision = dict(payload)
                                            decided = True
                                    else:
                                        decision = dict(payload)
                                        decided = True
                            else:
                                decision = dict(payload)
                                decided = True
                elif not remote_mode:
                    ok, note, body = False, WORKSPACE_ENV_NOT_CONFIGURED, ""
                else:
                    ok, note, body = _dispatch_remote_workspace_tool(
                        remote_scope, test_scope, name, args, test_error=test_error,
                        output_limit=output_limit,
                    )
                if ok and name in ("write_file", "edit_file"):
                    rel = str(args.get("path") or "").strip()
                    if rel and rel not in files_changed:
                        files_changed.append(rel)
                out = (note + "\n\n" + body) if body else note
                result_warning = loop_guard.record_tool_result(loop_decision.signature, bool(ok), out)
                if loop_decision.action == "warn":
                    result_warning = (
                        (result_warning + "\n" + loop_decision.message).strip()
                        if result_warning else loop_decision.message
                    )
                if result_warning:
                    out = out + "\n\n" + result_warning
                experiment_trace.append_event(
                    db,
                    exp.id,
                    "tool_result",
                    call_id=call_id,
                    name=name,
                    ok=bool(ok),
                    output=_clip_trace_output(out),
                )
                clipped = clip_tool_output(out, remaining, MAX_TOOL_OUTPUT)
                messages.append({"role": "tool", "tool_call_id": call_id, "name": name, "content": clipped})
                executed_calls += 1
                if decided:
                    # 决定提交 / 放弃后结束本轮：远端提交由调用方（平台）执行，Agent 不直接提交
                    experiment_trace.append_event(
                        db, exp.id, "status",
                        content=note or "执行者 Agent 已给出准备决定",
                        meta={"kind": "preparation_decision", **{
                            k: v for k, v in decision.items() if v
                        }},
                    )
                    break
            if wait_for_coordinator and not steered_tools and not decided:
                _wait_for_coordinator_reply()
            if steered_tools:
                # 插队打断当前工具轮：清掉打断标记后直接进入下一轮（_inject_queued 取走插队消息）
                experiment_trace.clear_steer_signal(exp.id)
                _update_ctx()
                continue
            if decided:
                break
            # 监督阶段：本轮调用过工具（查状态 / 评估）且未收口：不立即再请求模型，等待训练进展 / 新消息 / 停止信号
            if supervise_active:
                waited = _wait_next_event()
                if waited is None:
                    # 停止 / 终止：按停止收尾
                    raise ExperimentAgentStopped(_supervise_stop_info() or {"reason_label": "实验已停止"})
                if waited.get("kind") == "ended":
                    break
                continue
            _update_ctx()
    except ExperimentAgentStopped as exc:
        # 用户主动停止（协作式）：尽量保留已生成的正文与工具结果，落 stopped 状态并结束本会话
        stopped = True
        stopped_info = dict(exc.info or experiment_trace.stop_info(exp.id) or {})
        label = str(stopped_info.get("reason_label") or "用户主动停止")
        note = str(stopped_info.get("note") or "")
        partial_reply = (final_content or "").strip()
        summary = f"本轮已停止：{label}" + (f"（{note}）" if note else "")
        if stream_trace is not None:
            try:
                stream_trace.finish("reasoning", final_reasoning or "")
                stream_trace.finish("text", partial_reply)
            except Exception:  # noqa: BLE001 停止时收尾流式事件失败不影响停止结果
                log.exception("finish stream trace on experiment agent stop failed #%s", exp.id)
        elif partial_reply:
            experiment_trace.append_event(
                db, exp.id, "assistant", content=partial_reply, partial=False, meta={"stopped": True},
            )
        try:
            expired = experiment_trace.expire_queued_messages(db, exp.id, reason=summary[:200])
            experiment_trace.mark_stop_request_handled(db, exp.id, status="stopped")
        except Exception:  # noqa: BLE001
            log.exception("cleanup queued messages on experiment agent stop failed #%s", exp.id)
            expired = 0
        if expired:
            summary += f"；{expired} 条排队消息不再发送"
        experiment_trace.clear_stop_signal(exp.id)
        experiment_trace.clear_steer_signal(exp.id)
    except agent_loop_guard.LoopGuardStop as exc:
        incident_path = _record_incident("experiment_workspace_agent_loop_guard", exc)
        retry_note = (
            f"（已自动重试 {stream_retry_hits} 次仍重复）" if stream_retry_hits > 0 else ""
        )
        error = llm_incidents.with_log_path(f"{exc}{retry_note}", incident_path)
    except LLMError as exc:
        incident_path = _record_incident("experiment_workspace_agent", exc)
        if experiment_trace.stop_requested(exp.id):
            # 停止后上游可能以空回复 / 中断错误结束：按用户主动停止处理，不记为失败
            stopped = True
            stopped_info = dict(experiment_trace.stop_info(exp.id) or {})
            label = str(stopped_info.get("reason_label") or "用户主动停止")
            note = str(stopped_info.get("note") or "")
            partial_reply = (final_content or "").strip()
            summary = f"本轮已停止：{label}" + (f"（{note}）" if note else "")
            if stream_trace is not None:
                try:
                    stream_trace.finish("reasoning", final_reasoning or "")
                    stream_trace.finish("text", partial_reply)
                except Exception:  # noqa: BLE001
                    log.exception("finish stream trace on experiment agent stop failed #%s", exp.id)
            elif partial_reply:
                experiment_trace.append_event(
                    db, exp.id, "assistant", content=partial_reply, partial=False, meta={"stopped": True},
                )
            try:
                expired = experiment_trace.expire_queued_messages(db, exp.id, reason=summary[:200])
                experiment_trace.mark_stop_request_handled(db, exp.id, status="stopped")
            except Exception:  # noqa: BLE001
                expired = 0
            if expired:
                summary += f"；{expired} 条排队消息不再发送"
            experiment_trace.clear_stop_signal(exp.id)
            experiment_trace.clear_steer_signal(exp.id)
        else:
            error = llm_incidents.with_log_path(exc.message, incident_path)
    except Exception as exc:  # noqa: BLE001 未预期异常：标记会话失败后按原行为抛出
        incident_path = _record_incident("experiment_workspace_agent_unexpected", exc)
        reason = llm_incidents.with_log_path(
            (getattr(exc, "message", None) or str(exc) or "未知错误"), incident_path,
        )
        try:
            setattr(exc, "orbit_incident_log", incident_path)
        except Exception:  # noqa: BLE001
            pass
        experiment_trace.finish_session(
            db,
            exp.id,
            status="error",
            summary=summary,
            error=reason,
            context=_ctx_payload(_workspace_rough_tokens(messages, tools)),
        )
        experiment_trace.append_event(db, exp.id, "status", content=reason, status="error")
        raise
    decision = decision or {}
    keep_open = False
    if supervise_active:
        # 监督阶段：finish=平台收口；abort=终止并放弃；被停止时按 stopped 收尾
        if stopped:
            stop_reason = str(stopped_info.get("note") or "") or (
                f"停止执行者监督：{stopped_info.get('reason_label') or '用户主动停止'}"
            )
            stopped_info = {**stopped_info, "note": stop_reason[:300]}
        if not stopped and not error and not summary:
            if decision.get("decision") == "finish":
                summary = "监督完成：已确认实验可收口" + (
                    f"（{decision.get('note')}）" if decision.get("note") else ""
                )
            elif decision.get("decision") == "abort":
                summary = f"监督决定终止并放弃本实验：{decision.get('reason') or '训练异常'}"
            else:
                summary = "监督会话结束，未给出收口决定，训练与收口由平台继续兜底"
    else:
        # 准备阶段：executor 模式提交训练后会话保持（训练/评估由执行者接管），否则照常结束会话
        keep_open = bool(
            (not stopped) and (not error)
            and str(decision.get("decision") or "") == "submit"
            and remote_mode
            and str(getattr(exp, "execution_mode", "") or "") == "executor"
        )
        if not stopped and not error and not summary:
            if decision.get("decision") == "submit":
                summary = "已确认当前工作区可训练，提交训练。"
            elif decision.get("decision") == "abort":
                summary = f"放弃本次准备：{decision.get('reason') or '当前工作区不能训练'}"
            else:
                summary = "已按改动完成文件修改。" if files_changed else ""
    if keep_open:
        experiment_trace.update_session(
            db, exp.id, status="running", summary=summary, error="",
            context=_ctx_payload(_workspace_rough_tokens(messages, tools)),
        )
        experiment_trace.append_event(
            db, exp.id, "status", content="工作区准备完成，已提交训练；会话保持等待训练/评估阶段（平台轮询兜底）",
            meta={"kind": "supervision_pending"},
        )
    elif stopped:
        final_status = "stopped"
        stop_label = str(stopped_info.get("reason_label") or "用户主动停止")
        stop_note = str(stopped_info.get("note") or "")
        stop_text = f"本轮已停止：{stop_label}" + (f"（{stop_note}）" if stop_note else "")
        experiment_trace.finish_session(
            db,
            exp.id,
            status=final_status,
            summary=summary or stop_text,
            error="",
            context=_ctx_payload(_workspace_rough_tokens(messages, tools)),
        )
        experiment_trace.append_event(
            db, exp.id, "status",
            content=summary or stop_text,
            status=final_status,
            meta={"kind": "stopped", **stopped_info},
        )
    else:
        final_status = "done" if not error else "error"
        experiment_trace.finish_session(
            db,
            exp.id,
            status=final_status,
            summary=summary,
            error=error,
            context=_ctx_payload(_workspace_rough_tokens(messages, tools)),
        )
        experiment_trace.append_event(
            db,
            exp.id,
            "status",
            content=(error or "执行者 Agent 执行失败") if error else "执行者 Agent 已完成",
            status=final_status,
            meta={"error": error} if error else {"kind": "done"},
        )
    # 会话结束：清除遗留的插队打断标记，避免影响下一次运行
    experiment_trace.clear_steer_signal(exp.id)
    if not keep_open:
        experiment_trace.clear_runtime_flags(db, exp.id, "supervise", "supervise_wait")
        if supervise_active:
            try:
                experiment_trace.expire_supervise_events(db, exp.id, reason="监督会话已结束")
            except Exception:  # noqa: BLE001 事件清理失败不影响收尾
                log.exception("expire supervise events failed #%s", exp.id)
    latency_ms = int((time.perf_counter() - started) * 1000)
    result: dict | None = None
    decision_out = str(decision.get("decision") or "")
    reason_out = str(decision.get("reason") or "")
    if stopped:
        # 停止后不提交训练：按“放弃本次准备”收口（调用方据此 abort，不提交远端任务）
        decision_out = "abort"
        reason_out = summary or "用户停止执行者 Agent"
    if not error:
        result = {
            "serial": exp.serial, "summary": summary, "files": files_changed, "rounds": rounds,
            "decision": decision_out,
            "keep_open": bool(keep_open),
            "execution_mode": "executor" if supervise_active else "platform",
            "note": str(decision.get("note") or ""),
            "reason": reason_out,
        }
        if supervise_active and decision_out == "finish":
            result["checkpoint"] = str(decision.get("checkpoint") or "")
            result["report"] = str(decision.get("report") or "")
            result["lesson"] = str(decision.get("lesson") or "")
            result["next_step"] = str(decision.get("next_step") or "")
            result["implementation_summary"] = str(decision.get("implementation_summary") or "")
        if stopped:
            result["stopped"] = True
            result.update({
                "reason_code": str(stopped_info.get("reason_code") or "other"),
                "reason_label": str(stopped_info.get("reason_label") or "用户主动停止"),
                "stop_note": str(stopped_info.get("note") or ""),
            })
    run = _tool_run(
        db,
        goal=goal,
        user_id=user_id,
        kind="workspace",
        cfg=cfg,
        status="stopped" if stopped else ("ok" if result is not None else "error"),
        prompt=clip_text(_prompt_text(messages), 20000),
        response=clip_text(summary, 20000),
        result={
            "serial": exp.serial, "files": files_changed, "rounds": rounds, "summary": summary[:2000],
            "decision": decision_out, "stopped": bool(stopped),
        },
        error=error,
        latency_ms=latency_ms,
    )
    return result, run


def experiment_supervisor_agent(
    db: Session,
    goal: Goal,
    exp: Experiment,
    *,
    settings,
    transport=None,
    resume: bool = True,
) -> tuple[dict | None, AgentRun | None]:
    """执行者监督会话入口（execution_mode=executor，训练/评估阶段）。

    与准备阶段共用同一会话与事件流：以 ``resume`` 方式重建历史（已完成的工具调用直接注入结果，
    不重复执行），系统提示词追加监督规则，并在进入循环前标记监督会话已开始（supervise_done 复位，
    防止重复投递）。返回 (result, run)：
    - result 带 decision：finish=执行者确认收口（平台收口）、abort=执行者要求终止并放弃（平台 kill 并按失败收口）、
      空字符串=监督会话结束但未给出收口决定（训练仍在跑则由平台轮询兜底）；
    - result 为 None 且 run 为 None：Agent 未启用 / 未配置模型（调用方不再重复尝试）。
    """
    if not agent_roles_enabled(settings):
        return None, None
    if str(getattr(exp, "execution_mode", "") or "") != "executor":
        return None, None
    idea = dict(exp.idea) if isinstance(exp.idea, dict) else None
    # 监督会话已开始：清除「已结束」标记；后续等待循环负责写入 supervise_done / phase=evaluate
    experiment_trace.set_running_flag(db, exp.id, "supervise", True)
    experiment_trace.update_session_runtime(db, exp.id, {"supervise_ran": True, "supervise_done": False})
    experiment_trace.mark_supervising(exp.id)
    try:
        return resolve_agent_attr("experiment_workspace_agent")(
            db, goal, exp, idea=idea, settings=settings, transport=transport, resume=resume,
        )
    finally:
        experiment_trace.unmark_supervising(exp.id)
        try:
            experiment_trace.update_session_runtime(db, exp.id, {"supervise_done": True, "supervise": False})
        except Exception:  # noqa: BLE001 收尾失败只记日志
            log.exception("mark supervise_done failed #%s", getattr(exp, "id", None))


def supervision_control(db: Session, experiment_id: int, action: str, *, actor: str = "system",
                         reason: str = "", settings=None) -> dict:
    """执行者监督会话的平台控制：wake（唤醒/通知监督会话检查训练状态）/ terminate（实验已被平台终止或中断）。

    - wake 写入一条 queued 的 supervise_start / supervise_exited 状态事件（若已有未领取则复用）；
    - terminate 置位协作式停止信号（stop_requested），监督循环等待/流式/工具轮次间退出；
    - 若有监督线程在等待（runtime.supervise_wait）且本进程没有活跃监督线程，则再投递一次监督会话
      （如服务重启前会话处于监督等待）。

    返回 {"delivered": bool, "event_seq": int, "restarted": bool}。
    """
    from app.services import executor_supervisor

    exp = db.get(Experiment, int(experiment_id))
    if exp is None:
        return {"delivered": False, "event_seq": 0, "restarted": False}
    goal = db.get(Goal, exp.goal_id)
    if goal is None:
        return {"delivered": False, "event_seq": 0, "restarted": False}
    row = db.scalar(
        select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == int(experiment_id))
    )
    if row is None or str(row.status or "") not in experiment_trace.SESSION_OPEN_STATUSES:
        return {"delivered": False, "event_seq": 0, "restarted": False}
    runtime = row.runtime if isinstance(row.runtime, dict) else {}
    active = executor_supervisor.is_active(int(experiment_id))
    if action == "terminate":
        experiment_trace.request_stop(db, int(experiment_id), reason_code="terminated",
                                      reason_label=(reason or "实验已终止")[:120], note=(reason or "")[:300])
        if not active and runtime.get("supervise") and not runtime.get("supervise_done"):
            executor_supervisor.start_supervision(
                llm_trace.session_factory_for(db), int(experiment_id), settings=settings, resume=True,
            )
        return {"delivered": True, "event_seq": 0, "restarted": not active}
    # wake：训练已提交 / 训练退出 / 训练消失
    exited = getattr(exp, "remote_exit", None) is not None or str(getattr(exp, "remote_status", "") or "") == "vanished"
    kind = "supervise_exited" if exited else "supervise_start"
    meta = {
        "serial": exp.serial, "remote_dir": exp.remote_dir or "", "exit_code": exp.remote_exit,
        "remote_status": exp.remote_status,
    }
    if exited:
        content = (
            f"实验 #{exp.serial} 训练进程已结束（退出码 {exp.remote_exit if exp.remote_exit is not None else '未知'}，"
            f"状态 {exp.remote_status or 'exited'}）"
        )
    else:
        content = f"实验 #{exp.serial} 训练已提交并开始运行（远端目录 {exp.remote_dir or '—'}）"
    pending = db.scalars(
        select(ExperimentAgentEvent).where(
            ExperimentAgentEvent.experiment_id == int(experiment_id),
            ExperimentAgentEvent.type == "status",
        )
    ).all()
    event_seq = 0
    for ev in pending:
        data = ev.data if isinstance(ev.data, dict) else {}
        emeta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
        if str(emeta.get("kind") or "") in ("supervise_start", "supervise_exited") and str(data.get("status") or "") == "queued":
            event_seq = int(ev.seq)
            break
    if not event_seq:
        event_seq = experiment_trace.post_supervise_event(db, int(experiment_id), kind, content, meta)
    restarted = False
    if not active and runtime.get("supervise") and not runtime.get("supervise_done"):
        # 监督线程不在本进程（如刚重启）：按续跑重新投递
        restarted = executor_supervisor.start_supervision(
            llm_trace.session_factory_for(db), int(experiment_id), settings=settings, resume=True,
        )
    return {"delivered": True, "event_seq": int(event_seq), "restarted": restarted}


