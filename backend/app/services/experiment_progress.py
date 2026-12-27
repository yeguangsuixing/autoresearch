"""实验进度详情图：单实验生命周期阶段、角色泳道消息/事件与当前阶段标注。

数据全部实时从数据库读取（实验行、执行者会话/事件、checkpoint、实验回报、知识库），
配合调度器对远端训练状态的轮询结果；前端按短周期轮询 + 平台事件刷新实现实时更新。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.base import local_str, utcnow
from app.models import (
    Checkpoint,
    Experiment,
    ExperimentAgentEvent,
    ExperimentAgentSession,
    Goal,
    KnowledgeEntry,
    SubagentSession,
)
from app.services import experiment_trace, sim
from app.services.progress import progress_info

LANES = [
    {"key": "user", "label": "用户 / 所有者"},
    {"key": "coordinator", "label": "协调者 Agent"},
    {"key": "platform", "label": "平台调度与服务"},
    {"key": "executor", "label": "执行者 Agent"},
    {"key": "remote", "label": "远端训练环境 / 模拟引擎"},
    {"key": "test", "label": "独立测试环境"},
]

# 时序图顶部角色（列）与左右位置：用户 → 协调者 → 执行者 → 平台 → 远端 → 测试环境
SEQ_ACTORS = [
    {"key": "user", "label": "用户", "full": "用户 / 所有者"},
    {"key": "coordinator", "label": "协调者", "full": "协调者 Agent"},
    {"key": "platform", "label": "平台", "full": "平台调度与服务"},
    {"key": "executor", "label": "执行者", "full": "执行者 Agent"},
    {"key": "remote", "label": "远端", "full": "远端训练环境 / 模拟引擎"},
    {"key": "test", "label": "测试环境", "full": "独立测试环境"},
]
SEQ_ORDER = {a["key"]: i for i, a in enumerate(SEQ_ACTORS)}

STATUS_LABELS = {
    "done": "已完成",
    "current": "进行中",
    "pending": "未到达",
    "failed": "失败",
    "skipped": "已跳过",
}

STAGES = [
    {"key": "dispatch", "title": "派发创建", "actor": "coordinator"},
    {"key": "workspace", "title": "准备工作区", "actor": "platform"},
    {"key": "agent", "title": "执行者准备改动", "actor": "executor"},
    {"key": "submit", "title": "提交训练", "actor": "platform"},
    {"key": "training", "title": "训练运行", "actor": "remote"},
    {"key": "metrics", "title": "指标评测", "actor": "test"},
    {"key": "summary", "title": "总结沉淀", "actor": "platform"},
]


def _short(value, limit: int = 240) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def _fmt_num(value) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "—"
    f = float(value)
    if abs(f - round(f)) < 1e-9:
        return str(int(round(f)))
    return f"{f:.4g}"


def _metric_names(goal: Goal) -> list[str]:
    try:
        return list(sim.metric_names(goal))
    except Exception:  # noqa: BLE001
        return []


def _metrics_text(names: list[str], values) -> str:
    if not isinstance(values, (list, tuple)):
        return ""
    parts: list[str] = []
    for i, value in enumerate(values):
        if value is None:
            continue
        name = names[i] if i < len(names) else f"指标{i + 1}"
        parts.append(f"{name} {_fmt_num(value)}")
    return " · ".join(parts)


def _fmt_duration(start, end) -> str:
    if not isinstance(start, datetime) or not isinstance(end, datetime):
        return "—"
    sec = max(0, int((end - start).total_seconds()))
    if sec >= 3600:
        return f"{sec // 3600} 小时 {(sec % 3600) // 60} 分"
    return f"{sec // 60} 分 {sec % 60:02d} 秒"


def _item(lane: str, title: str, text: str = "", *, time=None, tone: str = "info", badge: str = "") -> dict:
    return {
        "lane": lane,
        "title": title,
        "text": _short(text, 320),
        "time": _str_time(time),
        "tone": tone,
        "badge": badge,
    }


def _str_time(value) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        return value
    return _str_time_local(value)


def _str_time_local(dt) -> str:
    try:
        return local_str(dt) or ""
    except Exception:  # noqa: BLE001
        return ""


def _stage(key: str, title: str, actor: str, status: str, summary: str = "", *, time=None,
           items: list[dict] | None = None, note: str = "") -> dict:
    return {
        "key": key,
        "title": title,
        "actor": actor,
        "status": status,
        "status_label": STATUS_LABELS.get(status, status),
        "summary": _short(summary, 320),
        "time": _str_time(time),
        "items": list(items or []),
        "note": _short(note, 320),
    }


def _report_and_knowledge(db: Session, goal: Goal, exp: Experiment):
    report = None
    try:
        from app.services.agent import latest_experiment_report

        report = latest_experiment_report(db, goal.id, exp.serial)
    except Exception:  # noqa: BLE001
        report = None
    knowledge = db.scalar(
        select(KnowledgeEntry).where(KnowledgeEntry.experiment_id == exp.id).order_by(KnowledgeEntry.id.desc()).limit(1)
    )
    return report, knowledge


def _load_subagents(db: Session, goal: Goal, exp: Experiment, now) -> list:
    """本实验生命周期内活跃的协调者子 Agent 会话（按目标维度读取，读取失败不影响进度图）。"""
    try:
        rows = list(
            db.scalars(
                select(SubagentSession)
                .where(SubagentSession.goal_id == goal.id)
                .order_by(SubagentSession.id)
            ).all()
        )
    except Exception:  # noqa: BLE001 子代理表缺失 / 查询失败
        return []
    floor = exp.created_at if isinstance(exp.created_at, datetime) else None
    ceiling = exp.finished_at if isinstance(exp.finished_at, datetime) else now
    if floor is None or not isinstance(ceiling, datetime):
        return []
    out = []
    for s in rows:
        created = s.created_at
        if not isinstance(created, datetime):
            continue
        if (floor - timedelta(seconds=2)) <= created <= (ceiling + timedelta(seconds=10)):
            out.append(s)
    return out


def _stage_for_dt(ts, exp) -> str:
    """按实验关键时间点把任意时间归入 7 个阶段之一（用于子代理等目标级事件）。"""
    if not isinstance(ts, datetime):
        return "dispatch"
    created = exp.created_at
    if isinstance(created, datetime) and ts <= created:
        return "dispatch"
    if isinstance(exp.finished_at, datetime) and ts >= exp.finished_at:
        return "summary"
    rs = exp.remote_started_at
    rf = exp.remote_finished_at
    if isinstance(rs, datetime) and ts >= rs:
        if isinstance(rf, datetime) and ts >= rf:
            return "metrics"
        return "training"
    if exp.workspace:
        return "agent"
    return "dispatch"


def _parse_dt(value):
    """把本地时间字符串解析为本地（naive）datetime；无法解析返回 None。"""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("T", " ").replace("Z", "")[:19])
    except Exception:  # noqa: BLE001
        return None


def _seq_index(seq: int | None, total: int) -> int:
    """无时间戳的事件在时间轴上的插入位置：按 Agent 事件序号比例映射到 1..total-1。"""
    if total <= 1:
        return 1
    try:
        n = int(seq or 0)
    except Exception:  # noqa: BLE001
        n = 0
    if n <= 0:
        return 1
    return max(1, min(total - 1, 1 + int(round((total - 2) * min(1.0, n / max(1.0, (total - 1) * 1.0))))))


def progress_dto(db: Session, goal: Goal, exp: Experiment, settings=None) -> dict:
    now = utcnow()
    state = str(exp.state or "")
    result = str(exp.result or "")
    launch = str(exp.launch_state or "")
    live = state == "running"
    real = bool(getattr(exp, "env_id", None))
    sim_mode = not real
    executor_mode = str(getattr(exp, "execution_mode", "") or "") == "executor"
    preparing = live and launch == "preparing"
    submitted = launch == "submitted"
    interrupted = state == "interrupted"
    completed = state == "completed"
    sim_run = launch == "sim" or (
        sim_mode and launch not in ("preparing", "aborted") and (live or completed or interrupted)
    )
    unstarted = sim.is_unstarted(exp)
    failed_result = completed and result in ("失败", "中断")
    success = completed and not failed_result
    prep_aborted = interrupted and launch == "aborted"
    note = str(exp.note or "").strip()
    ws_note = str(exp.workspace_note or "").strip()
    remote_status = str(exp.remote_status or "")
    remote_exit = exp.remote_exit
    exit_seen = remote_exit is not None or remote_status in ("exited", "vanished", "cancelled")
    training_started = bool(exp.remote_started_at) or submitted or sim_run

    session = db.scalar(
        select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp.id)
    )
    runtime = dict(session.runtime) if session is not None and isinstance(session.runtime, dict) else {}
    phase = str(runtime.get("phase") or "")
    supervise_waiting = bool(runtime.get("supervise_wait"))
    session_open = session is not None and str(session.status or "") in experiment_trace.SESSION_OPEN_STATUSES
    supervise_active = live and executor_mode and session_open and phase == "supervise"

    # 事件统计与关键消息（只取必要类型，避免长会话整表读取）
    counts = dict(
        db.execute(
            select(ExperimentAgentEvent.type, func.count())
            .where(ExperimentAgentEvent.experiment_id == exp.id)
            .group_by(ExperimentAgentEvent.type)
        ).all()
    )
    rounds = int(counts.get("assistant") or 0)
    tool_calls = int(counts.get("tool_call") or 0)
    compactions = int(counts.get("compaction") or 0)
    user_events = list(
        db.scalars(
            select(ExperimentAgentEvent)
            .where(ExperimentAgentEvent.experiment_id == exp.id, ExperimentAgentEvent.type == "user")
            .order_by(ExperimentAgentEvent.seq)
        ).all()
    )
    status_events = list(
        db.scalars(
            select(ExperimentAgentEvent)
            .where(ExperimentAgentEvent.experiment_id == exp.id, ExperimentAgentEvent.type == "status")
            .order_by(ExperimentAgentEvent.seq)
        ).all()
    )
    coord_msgs: list[dict] = []
    for ev in user_events:
        data = ev.data if isinstance(ev.data, dict) else {}
        if str(data.get("sender") or "") == experiment_trace.COORDINATOR_SENDER:
            coord_msgs.append({
                "seq": int(ev.seq),
                "text": str(data.get("content") or ""),
                "status": str(data.get("status") or ""),
                "time": _str_time_local(ev.created_at),
            })
    exec_msgs: list[dict] = []
    prep_decision: dict | None = None
    for ev in status_events:
        data = ev.data if isinstance(ev.data, dict) else {}
        meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
        kind = str(meta.get("kind") or "")
        if kind in ("coordinator_question", "coordinator_report"):
            exec_msgs.append({
                "kind": "question" if kind.endswith("question") else "report",
                "text": str(data.get("content") or ""),
                "time": _str_time_local(ev.created_at),
            })
        elif kind == "preparation_decision" and prep_decision is None:
            prep_decision = dict(meta)

    subagents = _load_subagents(db, goal, exp, now)
    subagent_ids = {int(s.id) for s in subagents}

    checkpoints = list(
        db.scalars(select(Checkpoint).where(Checkpoint.experiment_id == exp.id).order_by(Checkpoint.id)).all()
    )
    report, knowledge = _report_and_knowledge(db, goal, exp)
    remote_metrics = exp.remote_metrics if isinstance(exp.remote_metrics, dict) else {}
    supervision = remote_metrics.get("supervision") if isinstance(remote_metrics.get("supervision"), dict) else {}
    latest_metrics = remote_metrics.get("latest") if isinstance(remote_metrics.get("latest"), dict) else {}
    test_eval = remote_metrics.get("test_env") if isinstance(remote_metrics.get("test_env"), dict) else None
    pinfo = progress_info(exp)
    names = _metric_names(goal)

    idea: dict = {}
    try:
        raw_idea = sim._dispatch_idea(db, exp)
        if isinstance(raw_idea, dict):
            idea = raw_idea
    except Exception:  # noqa: BLE001
        idea = {}
    if not idea and isinstance(exp.idea, dict):
        idea = exp.idea
    try:
        direction = sim.direction_name(goal, exp, db) or ""
    except Exception:  # noqa: BLE001
        direction = str(idea.get("title") or "")
    idea_title = str(idea.get("title") or direction or "")
    idea_change = str(idea.get("change") or "")

    workspace_stats = exp.workspace_stats if isinstance(exp.workspace_stats, dict) else {}
    workspace_mode = str(workspace_stats.get("mode") or "")
    workspace_done = bool(exp.workspace)
    ckpt_count = len([c for c in checkpoints if isinstance(c.metrics, dict) and c.metrics])
    best_ckpt = str(supervision.get("checkpoint") or "")
    if not best_ckpt:
        for c in checkpoints:
            if str(c.role or "") == "metric_best":
                best_ckpt = str(c.path or "").rsplit("/", 1)[-1]
                break
    best_ckpt = best_ckpt or next(
        (str(c.path or "").rsplit("/", 1)[-1] for c in checkpoints if isinstance(c.metrics, dict) and c.metrics),
        "",
    )

    # 失败 / 中断停在哪个阶段
    def failure_stage() -> str:
        blob = f"{note}\n{ws_note}"
        if not workspace_done and (prep_aborted or unstarted or interrupted):
            return "workspace"
        if any(k in blob for k in ("工作目录创建失败", "工作区创建失败")):
            return "workspace"
        if any(k in blob for k in ("任务书生成失败", "远端训练提交失败", "远端训练任务提交失败", "提交失败", "提交异常")):
            return "submit"
        if prep_aborted:
            return "agent"
        if unstarted:
            if submitted and "未发现远端训练进程" in blob:
                return "training"
            return "submit" if workspace_done else "workspace"
        if "缺少指标" in blob:
            return "metrics"
        if interrupted and not training_started:
            return "agent" if workspace_done else "workspace"
        if training_started:
            return "training"
        return "agent"

    terminal = not live
    fail_key = failure_stage() if terminal and (interrupted or failed_result) else ""

    summary_in_progress = bool(
        live and sim_mode and launch == "sim"
        and int(exp.t or 0) >= max(0, int(exp.length or 0) - 2)
    )

    # ---------------- 各阶段状态 ----------------
    # 1) 派发创建
    dispatch_status = "done"
    dispatch_items = [
        _item(
            "user", "发起研究",
            f"目标「{goal.name}」· 执行方式：{'执行者 Agent 监督' if executor_mode else '平台托管'}",
            time=exp.created_at, tone="done",
        ),
        _item(
            "coordinator",
            "start_experiment 派发" if (idea_title or idea_change) else "平台派发实验",
            (f"方向「{idea_title or direction or '—'}」" + (f" · 唯一改动：{idea_change}" if idea_change else ""))
            if (idea_title or idea_change or direction) else "由调度器按目标配置派发",
            time=exp.created_at, tone="done",
        ),
        _item(
            "platform", "创建实验行",
            f"EXP-{exp.serial} · 槽位 {sim.experiment_device_text(exp)} · {'真实训练' if real else '模拟模式'} · "
            f"{'执行者监督' if executor_mode else '平台托管'}",
            time=exp.created_at, tone="done",
        ),
    ]
    dispatch_stage = _stage("dispatch", "派发创建", "coordinator", dispatch_status,
                            f"实验 #{exp.serial} 已创建并锁定槽位", time=exp.created_at,
                            items=dispatch_items)

    # 2) 准备工作区
    workspace_items: list[dict] = []
    if workspace_done:
        workspace_status = "done"
        workspace_summary = f"独立工作目录：{exp.workspace}"
        workspace_items.append(_item(
            "platform", "创建实验工作目录", exp.workspace or "", time=exp.created_at, tone="done",
        ))
        if workspace_stats:
            copied = workspace_stats.get("copied")
            size_mb = round(float(workspace_stats.get("bytes") or 0) / (1024 * 1024), 2)
            workspace_items.append(_item(
                "remote", f"工作区模式：{workspace_mode or '未知'}",
                f"复制参考工程 {copied if copied is not None else '—'} 个文件 · {size_mb} MB"
                + (" · 已截断" if workspace_stats.get("truncated") else ""),
                tone="done",
            ))
    elif live and preparing:
        workspace_status = "current"
        workspace_summary = "正在创建实验工作目录…"
        workspace_items.append(_item("platform", "创建实验工作目录", "等待远端环境响应…", tone="current"))
    elif fail_key == "workspace":
        workspace_status = "failed"
        workspace_summary = _short(note or ws_note or "实验工作目录未创建", 120)
        workspace_items.append(_item("platform", "准备工作区失败", note or ws_note or "未创建工作目录", time=exp.finished_at, tone="failed"))
    else:
        workspace_status = "skipped" if terminal else "pending"
        workspace_summary = "未到达" if terminal else "等待创建"
    workspace_stage = _stage(
        "workspace", "准备工作区", "platform", workspace_status, workspace_summary,
        time=exp.created_at if workspace_done else None, items=workspace_items,
    )

    # 3) 执行者准备改动
    agent_items: list[dict] = []
    agent_summary = "无执行者会话记录"
    if session is not None:
        ctx = session.context if isinstance(session.context, dict) else {}
        ctx_percent = ctx.get("percent")
        part_text = f"{session.model or '模型未记录'} · {rounds} 轮 · {tool_calls} 次工具调用"
        if ctx_percent is not None:
            part_text += f" · 上下文 {ctx_percent}%"
        if compactions:
            part_text += f" · 压缩 {compactions} 次"
        agent_summary = part_text + (f" · {_short(ws_note, 80)}" if ws_note else "")
        agent_items.append(_item(
            "executor", "执行者 Agent 工作区准备",
            (f"{part_text}" + (f"\n{_short(ws_note, 160)}" if ws_note else "")),
            time=session.started_at, tone="info",
        ))
    if prep_decision:
        dec = str(prep_decision.get("decision") or "")
        if dec == "submit":
            agent_items.append(_item(
                "executor", "submit_training 决定提交训练",
                str(prep_decision.get("note") or "已确认工作区可训练"),
                time=session.finished_at if session is not None else None, tone="done",
            ))
        elif dec == "abort":
            agent_items.append(_item(
                "executor", "abort_preparation 放弃本次准备",
                str(prep_decision.get("reason") or ws_note or "当前工作区不可训练"),
                time=session.finished_at if session is not None else None, tone="failed",
            ))
    elif prep_aborted and fail_key == "agent":
        agent_items.append(_item("executor", "准备阶段放弃 / 失败", note or ws_note or "执行者 Agent 未能完成准备", time=exp.finished_at, tone="failed"))
    if coord_msgs:
        last_msg = coord_msgs[-1]
        coord_status = " · ".join(
            sorted({str(m.get("status") or "") for m in coord_msgs if str(m.get("status") or "")})
        )
        agent_items.append(_item(
            "coordinator", f"协调者纠偏 {len(coord_msgs)} 条（上限 5）",
            f"「{_short(last_msg.get('text'), 100)}」" + (f" · 状态 {coord_status}" if coord_status else ""),
            time=last_msg.get("time"), tone="info",
        ))
    if exec_msgs:
        last_exec = exec_msgs[-1]
        agent_items.append(_item(
            "executor", "message_coordinator 提问 / 回执" if last_exec["kind"] == "question" else "message_coordinator 回执",
            _short(last_exec.get("text"), 120),
            time=last_exec.get("time"), tone="info",
        ))
    if fail_key == "agent" and not prep_decision:
        agent_items.append(_item(
            "executor", "执行者准备中断", note or ws_note or "执行者 Agent 未完成或未给出决定",
            time=exp.finished_at, tone="failed",
        ))

    if fail_key == "agent":
        agent_status = "failed"
    elif preparing:
        agent_status = "current" if workspace_done else "pending"
    elif fail_key == "workspace":
        agent_status = "skipped" if terminal else "pending"
    elif fail_key == "submit" and terminal:
        agent_status = "done" if session is not None else "skipped"
    elif training_started or completed or (interrupted and training_started):
        agent_status = "done" if (session is not None or prep_decision or ws_note) else "skipped"
    elif live:
        agent_status = "done" if session is not None and launch != "preparing" else "pending"
    else:
        agent_status = "done" if session is not None and (rounds or tool_calls or prep_decision) else "skipped"
        if fail_key == "agent":
            agent_status = "failed"
    agent_stage = _stage(
        "agent", "执行者准备改动", "executor", agent_status, agent_summary,
        time=session.started_at if session is not None else None, items=agent_items,
    )

    # 4) 提交训练
    submit_items: list[dict] = []
    if fail_key == "submit":
        submit_status = "failed"
        submit_summary = _short(note or ws_note or "提交训练失败", 120)
        submit_items.append(_item("platform", "提交训练失败", note or ws_note or "任务书生成或远端提交失败", time=exp.finished_at, tone="failed"))
        submit_items.append(_item("coordinator", "平台事件【准备失败】", f"实验 #{exp.serial} 未提交训练：{_short(note or ws_note, 100)}", time=exp.finished_at, tone="failed"))
    elif training_started:
        submit_status = "done"
        submit_summary = (f"已提交远端训练 · {exp.remote_dir or exp.workspace or ''}" if real else "已开始模拟推进")
        submit_items.append(_item(
            "platform", "提交训练" if real else "进入模拟推进",
            (f"写 run.sh 并 setsid nohup 启动；工作目录 {exp.remote_dir or exp.workspace or '—'}" if real
             else "模拟引擎推进（无远端训练）"),
            time=exp.remote_started_at if real else None, tone="done",
        ))
        submit_items.append(_item(
            "coordinator", "平台事件【准备完成】",
            f"实验 #{exp.serial} " + ("已提交远端训练" if real else "已开始模拟推进"),
            time=exp.remote_started_at, tone="done",
        ))
    elif fail_key in ("workspace", "agent") and terminal:
        submit_status = "skipped"
        submit_summary = "未到达"
    elif terminal:
        submit_status = "skipped"
        submit_summary = "未进入提交阶段"
    else:
        submit_status = "pending"
        submit_summary = "等待执行者 Agent 完成准备并提交"
    submit_stage = _stage(
        "submit", "提交训练", "platform", submit_status, submit_summary,
        time=exp.remote_started_at, items=submit_items,
    )

    # 5) 训练运行
    train_items: list[dict] = []
    if fail_key == "training":
        train_status = "failed"
    elif live and training_started:
        if real and exit_seen:
            train_status = "done"
        elif sim_mode and summary_in_progress:
            train_status = "done"
        else:
            train_status = "current"
    elif completed:
        train_status = "failed" if fail_key == "training" else "done"
    elif interrupted and training_started:
        train_status = "failed"
    elif fail_key in ("workspace", "agent", "submit"):
        train_status = "skipped"
    else:
        train_status = "pending" if live else "skipped"

    if training_started:
        if real:
            train_summary = (
                f"远端训练{'已退出' if exit_seen else '运行中'} · 退出码 "
                f"{remote_exit if remote_exit is not None else '未退出'} · 进度 {pinfo.get('label') or '—'}"
            )
            train_items.append(_item(
                "remote", "远端训练进程",
                f"状态 {remote_status or 'submitted'} · 进度 {pinfo.get('label') or '—'}"
                + (f" · 退出码 {remote_exit}" if remote_exit is not None else ""),
                time=exp.remote_started_at, tone="failed" if fail_key == "training" else ("current" if train_status == "current" else "done"),
            ))
            if exp.remote_log:
                last_line = next((ln.strip() for ln in reversed(str(exp.remote_log).splitlines()) if ln.strip()), "")
                if last_line:
                    train_items.append(_item("remote", "train.log 末尾", _short(last_line, 140), time=exp.remote_check_at, tone="info"))
        else:
            train_summary = f"模拟推进 · 进度 {pinfo.get('label') or '—'}"
            train_items.append(_item(
                "remote", "模拟训练推进", f"进度 {pinfo.get('label') or '—'}", tone="current" if train_status == "current" else "done",
            ))
        if latest_metrics:
            train_items.append(_item(
                "platform", "最新指标",
                _metrics_text(names, [latest_metrics.get(n) for n in names]) or _short(str(latest_metrics), 140),
                time=exp.remote_check_at, tone="info",
            ))
        if fail_key == "training" and (note or ws_note):
            train_items.append(_item("remote", "训练失败 / 中断", note or ws_note, time=exp.finished_at, tone="failed"))
        if executor_mode:
            if supervise_active:
                train_items.append(_item(
                    "executor", "执行者 Agent 监督训练",
                    "等待训练进展 / 新消息（监督会话在线）" if supervise_waiting else "监督会话在线，跟踪训练状态",
                    time=exp.remote_check_at, tone="current",
                ))
            elif session is not None and phase == "supervise":
                train_items.append(_item(
                    "executor", "执行者监督会话",
                    "监督会话已结束，训练继续由平台轮询兜底",
                    time=session.finished_at, tone="info",
                ))
            elif training_started and live:
                train_items.append(_item("platform", "执行者监督线程待启动", "调度 tick 将启动监督会话", tone="info"))
        if sim_mode:
            train_items.append(_item(
                "platform", "平台推进（模拟）", "由模拟引擎推进并在结束时生成结果指标",
                time=exp.remote_check_at, tone="info" if train_status != "failed" else "failed",
            ))
        else:
            train_items.append(_item(
                "platform", "平台轮询（事实源）",
                ("采集 train.log 与 orbit_metrics.py；等待执行者监督会话评估收口" if executor_mode
                 else "采集 train.log 与 orbit_metrics.py；自动扫描评估 checkpoint"),
                time=exp.remote_check_at, tone="info" if train_status != "failed" else "failed",
            ))
        if interrupted and training_started:
            train_items.append(_item("user", "人工停止 / 终止", note or "实验被停止或终止", time=exp.finished_at, tone="failed"))
    elif fail_key in ("workspace", "agent", "submit"):
        train_summary = "未进入训练"
    else:
        train_summary = "等待提交训练"
    train_stage = _stage(
        "training", "训练运行", "remote", train_status, train_summary,
        time=exp.remote_started_at, items=train_items,
    )

    # 6) 指标评测
    metric_items: list[dict] = []
    if fail_key == "metrics":
        metrics_status = "failed"
    elif live:
        if real and submitted and exit_seen:
            metrics_status = "current"
        elif sim_mode and summary_in_progress:
            metrics_status = "done"
        else:
            metrics_status = "pending"
    elif completed:
        if fail_key in ("workspace", "agent", "submit", "training"):
            metrics_status = "skipped"
        else:
            metrics_status = "done"
    else:
        metrics_status = "skipped" if terminal else "pending"

    if checkpoints:
        ck_text = []
        for c in checkpoints[:6]:
            cname = str(c.path or "").rsplit("/", 1)[-1] or "checkpoint"
            cmetric = ""
            if isinstance(c.metrics, dict):
                primary = names[0] if names else ""
                if primary and primary in c.metrics:
                    cmetric = f" · {primary} {_fmt_num(c.metrics.get(primary))}"
            marker = "epoch" if c.epoch is not None else ("step" if c.step is not None else "")
            marker_text = f" · {marker} {c.epoch if marker == 'epoch' else c.step}" if marker else ""
            role = str(c.role or "other")
            role_text = " · metric-best" if role == "metric_best" else (" · loss-best" if role == "loss_best" else "")
            ck_text.append(f"{cname}{marker_text} · loss {_fmt_num(c.loss)}{cmetric}{role_text}")
        if len(checkpoints) > 6:
            ck_text.append(f"…共 {len(checkpoints)} 个")
        if sim_mode:
            metric_items.append(_item(
                "platform", "模拟最佳 checkpoint",
                "、".join(str(c.path or "").rsplit("/", 1)[-1] for c in checkpoints[:6]),
                time=checkpoints[0].evaluated_at if checkpoints else None,
                tone="done" if metrics_status in ("done", "current") else "info",
            ))
        else:
            metric_items.append(_item(
                "test", f"orbit_eval --split dev（{len(checkpoints)} 个）", "\n".join(ck_text),
                tone="done" if metrics_status in ("done", "current") else "info",
            ))
    if executor_mode:
        eval_hint = (
            f"由执行者按需评估（已评估 {len(checkpoints)} 个）"
            + (f" · 选定 checkpoint {best_ckpt}" if supervision.get("chosen_by_executor") and best_ckpt else "")
            if checkpoints or supervision.get("chosen_by_executor")
            else "由执行者按需评估（尚未调用 run_eval）"
        )
        metric_items.append(_item("executor", "run_eval 由执行者决定", eval_hint, tone="info"))
    elif training_started and real:
        metric_items.append(_item(
            "platform", "平台自动评估 checkpoint",
            "检测到 orbit_eval.py 时自动扫描评估新 checkpoint（每 15 秒 1 个）",
            tone="info",
        ))
    if test_eval:
        te_status = str(test_eval.get("status") or "")
        if te_status == "ok":
            mtext = _metrics_text(names, [test_eval.get("metrics", {}).get(n) for n in names]) or _short(str(test_eval.get("metrics") or {}), 140)
            metric_items.append(_item(
                "test", "orbit_eval --split test",
                f"最佳 checkpoint {test_eval.get('checkpoint') or best_ckpt or 'best.pt'} · {mtext}",
                time=test_eval.get("at"), tone="done",
            ))
        else:
            metric_items.append(_item(
                "test", "orbit_eval --split test",
                _short(test_eval.get("error") or te_status or "测试环境评估失败", 160),
                time=test_eval.get("at"), tone="failed" if te_status == "error" else "info",
            ))
    if metrics_status == "failed":
        metric_items.append(_item("platform", "指标评测失败", note or "缺少指标", time=exp.finished_at, tone="failed"))
    if exp.metrics:
        metric_items.append(_item(
            "platform", "本次实验指标", _metrics_text(names, exp.metrics) or _short(str(exp.metrics), 140),
            time=exp.finished_at, tone="failed" if failed_result else "done",
        ))

    if metrics_status == "done":
        if sim_mode:
            metrics_summary = "模拟结果指标已生成" + (f" · 最佳 {best_ckpt}" if best_ckpt else "")
        else:
            metrics_summary = f"已评估 {ckpt_count} 个 checkpoint" + (f" · 采用 {best_ckpt}" if best_ckpt else "")
    elif metrics_status == "current":
        metrics_summary = (
            "执行者 Agent 评估 checkpoint 并决定收口" if executor_mode else "评估 checkpoint 与测试集收口中"
        )
    elif metrics_status == "failed":
        metrics_summary = _short(note or "缺少指标", 120)
    elif metrics_status == "pending":
        metrics_summary = "等待训练结束"
    else:
        metrics_summary = "未到达"
    metrics_stage = _stage(
        "metrics", "指标评测", "test", metrics_status, metrics_summary,
        time=exp.remote_finished_at or (exp.finished_at if remote_exit is not None else None),
        items=metric_items,
    )

    # 7) 总结沉淀
    summary_items: list[dict] = []
    if live and summary_in_progress:
        summary_status = "current"
    elif completed:
        summary_status = "done" if (report or knowledge or note or exp.result) else "skipped"
    elif interrupted:
        summary_status = "done" if report else "skipped"
    else:
        summary_status = "pending" if live else "skipped"

    outcome = "running" if live else ("success" if success else ("failed" if failed_result else "interrupted"))
    executed_report = bool(supervision.get("report_by_executor")) or (
        isinstance(report, dict) and "执行者 Agent 监督" in str(report.get("model") or "")
    )
    if report or knowledge:
        rtext_parts: list[str] = []
        if report:
            src = "执行者监督回报" if executed_report else "平台报告 Agent"
            rtext_parts.append(f"{src}：{_short(report.get('report') or report.get('implementation_summary') or '—', 120)}")
            if report.get("lesson"):
                rtext_parts.append(f"经验：{_short(report.get('lesson'), 80)}")
        if knowledge:
            rtext_parts.append(f"知识条目 {knowledge.code}：{_short(knowledge.content, 100)}")
        summary_items.append(_item("platform", "实验回报与知识库", "\n".join(rtext_parts), tone="done" if outcome in ("success", "running") else "info"))
    if terminal:
        summary_items.append(_item(
            "platform", "结果判定与归档",
            f"结果：{exp.result or '—'}" + (f" · {_short(note, 140)}" if note else ""),
            time=exp.finished_at, tone="failed" if outcome in ("failed", "interrupted") else "done",
        ))
        summary_items.append(_item(
            "coordinator", "平台事件 → 协调者",
            f"实验 #{exp.serial} · {state} · 远端状态 {remote_status or '未上报'} → 协调者总结并决定下一步",
            time=exp.finished_at, tone="done",
        ))
        if outcome == "success":
            user_text = "experiment_best + experiment_done（刷新最佳）" if result == "刷新最佳" else "experiment_done（实验完成）"
        elif outcome == "failed":
            user_text = "train_failed（训练失败通知）"
        else:
            user_text = "实验中断 / 目标状态更新通知"
        summary_items.append(_item("user", "用户通知（铃铛）", user_text, time=exp.finished_at, tone="info"))

    if summary_status == "done":
        summary_text = f"结果：{exp.result or '—'}" + (f" · {_short(note, 80)}" if note else "")
    elif summary_status == "current":
        summary_text = "汇总结果、写入知识库并通知协调者"
    elif summary_status == "pending":
        summary_text = "等待实验收口"
    else:
        summary_text = "未到达"
    summary_stage = _stage(
        "summary", "总结沉淀", "platform", summary_status, summary_text,
        time=exp.finished_at, items=summary_items,
    )

    stages = [dispatch_stage, workspace_stage, agent_stage, submit_stage, train_stage, metrics_stage, summary_stage]
    stage_by_key = {s["key"]: s for s in stages}

    # ---------------- 时序图数据（顶部角色 + 按时间排序的交互箭头） ----------------
    seq_events = _build_sequence_events(
        goal=goal, exp=exp, real=real, sim_mode=sim_mode, executor_mode=executor_mode,
        live=live, preparing=preparing, training_started=training_started, exit_seen=exit_seen,
        interrupted=interrupted, completed=completed, failed_result=failed_result, success=success,
        outcome=("running" if live else ("success" if success else ("failed" if failed_result else "interrupted"))),
        note=note, ws_note=ws_note, remote_status=remote_status, remote_exit=remote_exit,
        session=session, runtime=runtime, session_open=session_open, supervise_active=supervise_active,
        supervise_waiting=supervise_waiting, phase=phase, rounds=rounds, tool_calls=tool_calls,
        compactions=compactions, coord_msgs=coord_msgs, exec_msgs=exec_msgs, prep_decision=prep_decision,
        checkpoints=checkpoints, report=report, knowledge=knowledge, supervision=supervision,
        latest_metrics=latest_metrics, test_eval=test_eval, pinfo=pinfo, names=names,
        idea_title=idea_title, idea_change=idea_change, direction=direction,
        remote_metrics=remote_metrics, outcome_label_hint=None, user_events=user_events,
        status_events=status_events, now=now, fail_key=fail_key, summary_in_progress=summary_in_progress,
        subagents=subagents,
    )
    sequence = _finish_sequence(seq_events, exp=exp, goal=goal, live=live, supervise_active=supervise_active,
                                training_started=training_started, sim_mode=sim_mode, exit_seen=exit_seen,
                                preparing=preparing, real=real, executor_mode=executor_mode, outcome=(
                                    "running" if live else ("success" if success else ("failed" if failed_result else "interrupted"))),
                                pinfo=pinfo, remote_status=remote_status, remote_exit=remote_exit,
                                session=session, runtime=runtime, checkpoints=checkpoints, names=names,
                                supervise_waiting=supervise_waiting, summary_in_progress=summary_in_progress,
                                finished_at=exp.finished_at, remote_started_at=exp.remote_started_at,
                                remote_check_at=exp.remote_check_at)

    # ---------------- 当前阶段 ----------------
    if live:
        if preparing:
            active_key = "agent" if workspace_done else "workspace"
        elif training_started:
            if real and exit_seen:
                active_key = "metrics"
            elif sim_mode and summary_in_progress:
                active_key = "summary"
            else:
                active_key = "training"
        else:
            active_key = "agent"
        active_stage = stage_by_key[active_key]
        current_status = "current"
        current_label = f"{active_stage['title']}（进行中）"
    elif outcome == "success":
        active_key = "summary"
        active_stage = stage_by_key[active_key]
        current_status = "done"
        current_label = f"已完成 · {active_stage['title']}"
    elif outcome == "failed":
        active_key = fail_key if fail_key in stage_by_key else "summary"
        active_stage = stage_by_key[active_key]
        current_status = "failed"
        current_label = f"失败 · 停在「{active_stage['title']}」"
    else:
        active_key = fail_key if fail_key in stage_by_key else "summary"
        active_stage = stage_by_key[active_key]
        current_status = "failed" if active_stage["status"] == "failed" else "interrupted"
        current_label = f"已中断 · 停在「{active_stage['title']}」"

    session_ctx = session.context if session is not None and isinstance(session.context, dict) else {}
    start_dt = exp.remote_started_at or exp.created_at
    end_dt = exp.finished_at or now
    elapsed = max(0, int((end_dt - start_dt).total_seconds())) if isinstance(start_dt, datetime) and isinstance(end_dt, datetime) else 0

    if live:
        current_status_label = "进行中"
    elif outcome == "success":
        current_status_label = "已完成"
    elif outcome == "failed":
        current_status_label = "失败"
    else:
        current_status_label = "已中断"

    return {
        "experiment": {
            "id": exp.id,
            "serial": exp.serial,
            "goal_id": goal.id,
            "goal_name": goal.name,
            "project_id": goal.project_id,
            "project_name": goal.project.name if goal.project is not None else "",
            "title": f"EXP-{exp.serial}",
            "kind_name": direction or idea_title or "实验",
            "state": state,
            "result": result,
            "note": note,
            "mode": "real" if real else "sim",
            "execution_mode": "executor" if executor_mode else "platform",
            "launch_state": launch,
            "remote_status": remote_status,
            "remote_exit": remote_exit,
            "remote_dir": exp.remote_dir or "",
            "workspace": exp.workspace or "",
            "slot": exp.slot,
            "device": exp.device,
            "device_text": sim.experiment_device_text(exp),
            "created_at": _str_time_local(exp.created_at),
            "finished_at": _str_time_local(exp.finished_at),
            "remote_started_at": _str_time_local(exp.remote_started_at),
            "remote_finished_at": _str_time_local(exp.remote_finished_at),
            "live": live,
            "unstarted": bool(unstarted),
            "progress": {
                "unit": pinfo.get("unit"),
                "value": pinfo.get("value"),
                "total": pinfo.get("total"),
                "percent": pinfo.get("percent"),
                "label": pinfo.get("label"),
                "short_label": pinfo.get("short_label"),
            },
            "metrics": list(exp.metrics) if isinstance(exp.metrics, list) else None,
            "metric_names": names,
            "test_metrics": exp.test_metrics if isinstance(exp.test_metrics, dict) else None,
            "elapsed_seconds": elapsed,
            "elapsed_label": _fmt_duration(start_dt, end_dt),
            "best_checkpoint": best_ckpt,
            "agent_session": (
                {
                    "status": str(session.status or ""),
                    "model": str(session.model or ""),
                    "phase": phase,
                    "supervise_wait": supervise_waiting,
                    "supervise_done": bool(runtime.get("supervise_done")),
                    "started_at": _str_time_local(session.started_at),
                    "finished_at": _str_time_local(session.finished_at),
                    "rounds": rounds,
                    "tool_calls": tool_calls,
                    "compactions": compactions,
                    "context_percent": session_ctx.get("percent"),
                    "context_used": session_ctx.get("used"),
                    "context_total": session_ctx.get("total"),
                    "coordinator_messages": len(coord_msgs),
                    "executor_messages": len(exec_msgs),
                }
                if session is not None
                else None
            ),
            "report_available": bool(report),
            "knowledge_code": knowledge.code if knowledge is not None else "",
        },
        "lanes": LANES,
        "stages": stages,
        "current_stage": {
            "key": active_key,
            "index": next(i for i, s in enumerate(stages) if s["key"] == active_key),
            "title": active_stage["title"],
            "status": current_status,
            "status_label": current_status_label,
            "summary": active_stage["summary"],
            "label": current_label,
        },
        "outcome": outcome,
        "outcome_label": current_label,
        "sequence": sequence,
        "server_time": _str_time_local(now),
        "poll_hint_ms": 2000,
    }


def _build_sequence_events(*, goal, exp, real, sim_mode, executor_mode, live, preparing, training_started,
                           exit_seen, interrupted, completed, failed_result, success, outcome, note, ws_note,
                           remote_status, remote_exit, session, runtime, session_open, supervise_active,
                           supervise_waiting, phase, rounds, tool_calls, compactions, coord_msgs, exec_msgs,
                           prep_decision, checkpoints, report, knowledge, supervision, latest_metrics, test_eval,
                           pinfo, names, idea_title, idea_change, direction, remote_metrics,
                           outcome_label_hint, user_events, status_events, now, fail_key="", summary_in_progress=False,
                           subagents=None) -> list[dict]:
    """把实验的真实记录整理为时序图事件（from/to/msg/kind/ts/seq/order）。时间未知的事件用 order 排序。"""
    items: list[dict] = []

    def add(frm, to, msg, ts=None, kind="message", seq=None, order=0, stage=None):
        if not stage:
            if order <= 0:
                stage = "dispatch"
            elif order == 1:
                stage = "workspace"
            elif order <= 5:
                stage = "agent"
            elif order <= 8:
                stage = "submit"
            elif order <= 13 or 20 <= order <= 22:
                stage = "training"
            elif order <= 19:
                stage = "metrics"
            else:
                stage = "summary"
        items.append({
            "from": frm, "to": to, "msg": _short(msg, 180), "ts": _str_time_local(ts) if not isinstance(ts, str) else ts,
            "kind": kind, "seq": seq, "order": order, "stage": stage,
        })

    created = _str_time_local(exp.created_at)
    remote_started = _str_time_local(exp.remote_started_at)
    finished = _str_time_local(exp.finished_at)
    remote_finished = _str_time_local(exp.remote_finished_at)
    check_at = _str_time_local(exp.remote_check_at)

    # 阶段 0：派发创建
    add("user", "platform", "启动目标「" + str(goal.name) + "」（开始研究）", created, "request", order=0)
    if idea_title or idea_change or direction:
        add("coordinator", "platform",
            "start_experiment 派发：方向「" + str(idea_title or direction or "—") + "」"
            + (f" · 唯一改动：{idea_change}" if idea_change else ""),
            created, "request", order=0)
    add("platform", "platform",
        f"创建实验 EXP-{exp.serial}（{'真实训练' if real else '模拟'} · {'执行者监督' if executor_mode else '平台托管'} · 槽位 {sim.experiment_device_text(exp)}）",
        created, "internal", order=0)

    # 阶段 1：准备工作区 / 执行者准备
    if exp.workspace:
        add("platform", "remote" if real else "platform",
            f"创建实验工作目录 {exp.workspace}" + (f"（{str(exp.workspace_stats.get('mode'))}）" if isinstance(exp.workspace_stats, dict) and exp.workspace_stats.get("mode") else ""),
            created, "request", order=1)
    prep_ts = _str_time_local(session.started_at) if session is not None and session.started_at is not None else None
    if session is not None:
        parts = []
        if rounds:
            parts.append(f"{rounds} 轮")
        if tool_calls:
            parts.append(f"{tool_calls} 次工具调用")
        if compactions:
            parts.append(f"压缩 {compactions} 次")
        ctx_pct = (session.context or {}).get("percent") if isinstance(session.context, dict) else None
        detail = " · ".join(parts) + (f" · 上下文 {ctx_pct}%" if ctx_pct is not None else "")
        msg = "执行者 Agent 准备改动" + (f"（{detail}）" if detail else "")
        if ws_note:
            msg += f"：{ws_note}"
        add("platform", "executor", msg, prep_ts, "request", order=2)
    for m in coord_msgs:
        add("coordinator", "executor", f"send_experiment_message（{m.get('status') or '已入队'}）：{m.get('text')}",
            m.get("time"), "message", seq=m.get("seq"), order=3)
    for m in exec_msgs:
        kind = "question" if m.get("kind") == "question" else "report"
        add("executor", "coordinator",
            f"message_coordinator({kind})：{m.get('text')}", m.get("time"), kind, order=4)
    if prep_decision:
        dec = str(prep_decision.get("decision") or "")
        if dec == "submit":
            add("executor", "platform", "submit_training：" + (str(prep_decision.get("note") or "确认当前工作区可训练")),
                _str_time_local(session.finished_at) if session is not None and session.finished_at is not None else None,
                "decision", order=5)
        elif dec == "abort":
            add("executor", "platform", "abort_preparation：" + str(prep_decision.get("reason") or ws_note or "当前工作区不可训练"),
                _str_time_local(session.finished_at) if session is not None and session.finished_at is not None else None,
                "abort", order=5)

    # 阶段 2：提交训练
    if training_started:
        if real:
            add("platform", "remote", "提交远端训练：写 run.sh 并 setsid nohup 启动", remote_started, "request", order=6)
            add("remote", "platform", f"训练已启动（状态 {remote_status or 'submitted'}）", remote_started, "reply", order=7)
        else:
            add("platform", "platform", "进入模拟推进（无远端训练）", remote_started or created, "internal", order=6)
        if remote_started or not real:
            add("platform", "coordinator", f"平台事件【准备完成】实验 #{exp.serial} " + ("已提交远端训练" if real else "已开始模拟推进"),
                remote_started or created, "notice", order=8)

    # 阶段 3：训练进行中
    progress_text = str(pinfo.get("label") or "—")
    if real and training_started:
        if live and not exit_seen:
            add("platform", "remote", f"轮询训练状态（{remote_status or 'submitted'} · 进度 {progress_text}）",
                check_at or remote_started, "reply", order=10)
            if latest_metrics:
                add("remote", "platform", "orbit_metrics.py 返回最新指标：" + (_metrics_text(names, [latest_metrics.get(n) for n in names]) or _short(str(latest_metrics), 100)),
                    check_at, "reply", order=11)
        elif exit_seen:
            add("remote", "platform", f"训练进程结束（退出码 {remote_exit if remote_exit is not None else '未知'}，状态 {remote_status or 'exited'}）",
                remote_finished or finished, "reply", order=10)
        elif interrupt_needed(interrupted, training_started):
            add("remote", "platform", f"训练被停止（进度 {progress_text}）", finished, "reply", order=10)
    if sim_mode and training_started:
        add("platform", "platform", f"模拟训练推进（进度 {progress_text}）", None, "internal", order=10)

    # 执行者监督（executor 模式）
    if executor_mode and training_started:
        if supervise_active:
            add("platform", "executor", "唤醒监督会话：训练已提交 / 正在运行，保持会话在线"
                + ("（等待训练进展 / 新消息）" if supervise_waiting else ""),
                _str_time_local(session.started_at) if session is not None and session.started_at is not None else None,
                "request", order=12)
            add("executor", "platform", f"监督会话回执：{rounds} 轮 · {tool_calls} 次工具调用（get_training_status 等）",
                check_at or None, "reply", order=13)
        elif session is not None and phase == "supervise":
            add("platform", "executor", "监督会话已结束，训练与收口由平台继续兜底",
                _str_time_local(session.finished_at) if session.finished_at is not None else None, "notice", order=12)

    # 阶段 4：指标评测 / 收口
    if real and training_started and exit_seen and not failed_result:
        if executor_mode:
            chosen = str(supervision.get("checkpoint") or "")
            if checkpoints:
                ck_summary = "、".join(
                    f"{str(c.path or '').rsplit('/', 1)[-1]}（{_fmt_num(c.loss if c.loss is not None else '—')}）"
                    for c in checkpoints[:5]
                )
                add("executor", "test" if any(c.metrics for c in checkpoints) else "remote",
                    "run_eval 评估 checkpoint：" + ck_summary, None, "request", order=14)
                add("test" if any(c.metrics for c in checkpoints) else "remote", "executor",
                    "返回 dev 指标：" + "；".join(
                        f"{str(c.path or '').rsplit('/', 1)[-1]} {_metrics_text(names, [c.metrics.get(n) for n in names])}"
                        for c in checkpoints[:3] if isinstance(c.metrics, dict)
                    ),
                    None, "reply", order=15)
            if supervision.get("chosen_by_executor") and chosen:
                add("executor", "platform", f"指定收口 checkpoint：{chosen}", finished or None, "decision", order=16)
            executed_report = bool(supervision.get("report_by_executor")) or (
                isinstance(report, dict) and "执行者 Agent 监督" in str(report.get("model") or "")
            )
            if executed_report and isinstance(report, dict):
                add("executor", "platform",
                    f"finish_experiment：{_short(report.get('report') or report.get('implementation_summary') or '已确认收口', 120)}",
                    finished or None, "decision", order=17)
        else:
            if checkpoints:
                add("platform", "test", f"评估 checkpoint（orbit_eval --split dev，{len(checkpoints)} 个）", None, "request", order=14)
                add("test", "platform", "返回 dev 指标：" + "；".join(
                    f"{str(c.path or '').rsplit('/', 1)[-1]} {_metrics_text(names, [c.metrics.get(n) for n in names])}"
                    for c in checkpoints[:3] if isinstance(c.metrics, dict)
                ), None, "reply", order=15)
            if not executor_mode and (report or knowledge):
                add("platform", "platform", "平台报告 Agent 写实验回报与知识条目", finished or None, "internal", order=17)
        if test_eval:
            add("platform", "test", f"测试环境评估最佳 checkpoint {test_eval.get('checkpoint') or 'best.pt'}（--split test）",
                test_eval.get("at"), "request", order=18)
            te_status = str(test_eval.get("status") or "")
            if te_status == "ok":
                add("test", "platform", "test 指标：" + (_metrics_text(names, [test_eval.get("metrics", {}).get(n) for n in names]) or _short(str(test_eval.get("metrics") or {}), 100)),
                    test_eval.get("at"), "reply", order=19)
            else:
                add("test", "platform", "test 评估未完成：" + _short(test_eval.get("error") or te_status, 100),
                    test_eval.get("at"), "abort", order=19)
    if sim_mode and (completed or (live and summary_in_progress)):
        add("platform", "platform",
            "生成模拟结果指标：" + (_metrics_text(names, exp.metrics) if isinstance(exp.metrics, list) and exp.metrics else "模拟公式计算结果"),
            finished or None, "internal", order=16)
    # 失败 / 中断 / 终止相关
    if fail_key == "workspace":
        add("platform", "remote" if real else "platform",
            "准备工作区失败：" + (note or ws_note or "实验工作目录未创建"), finished or created, "abort", order=1)
    elif fail_key == "submit":
        add("platform", "platform",
            "提交训练失败：" + (note or ws_note or "任务书生成 / 远端训练提交失败"), finished or None, "abort", order=8)
    elif fail_key == "agent" and not prep_decision:
        add("executor", "platform",
            "准备阶段中断 / 失败：" + (note or ws_note or "执行者 Agent 未完成准备"), finished or None, "abort", order=5)
    elif fail_key == "metrics":
        add("platform", "platform",
            "指标评测失败：" + (note or "缺少指标"), finished or None, "abort", order=19)
    if failed_result and note:
        if "执行者监督决定终止并放弃" in note or (executor_mode and "监督" in note and "abort" in note):
            add("executor", "remote", "abort_experiment：终止训练进程并放弃本实验（kill 进程组）", finished or None, "abort", order=20)
    if interrupted:
        add("user", "platform", "人工停止 / 终止实验：" + (_short(note or "停止实验", 100)), finished, "request", order=21)
        if real and training_started:
            add("platform", "remote", "kill_remote_experiment 终止远端训练进程组", finished, "request", order=22)
    if (preparing or (interrupted and not training_started)) and not training_started:
        pass

    # 阶段 7：总结沉淀与通知
    if real and training_started and exit_seen and not failed_result and not executor_mode:
        pass
    if completed or interrupted:
        add("platform", "platform",
            f"结果判定与归档：{exp.result or exp.state}" + (f" · {_short(note or ws_note, 100)}" if (note or ws_note) else ""),
            finished or None, "internal", order=30)
        add("platform", "coordinator",
            f"平台事件：实验 #{exp.serial} · {exp.state} · 远端状态 {remote_status or '未上报'} → 协调者总结并决定下一步",
            finished or None, "notice", order=31)
        if outcome == "success":
            add("platform", "user", "用户通知：experiment_best + experiment_done（刷新最佳）" if exp.result == "刷新最佳" else "用户通知：experiment_done（实验完成）",
                finished or None, "notice", order=32)
        elif outcome == "failed":
            add("platform", "user", "用户通知：train_failed（训练失败）", finished or None, "notice", order=32)
        else:
            add("platform", "user", "用户通知：实验中断", finished or None, "notice", order=32)
    if not training_started and (preparing or (interrupted and not training_started)):
        add("platform", "coordinator", f"平台事件：实验 #{exp.serial} 准备失败 / 中断" + (f" · {_short(note or ws_note, 100)}" if (note or ws_note) else ""),
            finished or None, "notice", order=31)
        add("platform", "user", "用户通知：实验准备失败", finished or None, "notice", order=32)

    # 协调者子 Agent（按目标维度，覆盖本实验生命周期）：派发 → 子代理自身调研 → 返回摘要 / 完成通知
    for _s in (subagents or []):
        _sid = int(_s.id)
        _actor = f"subagent-{_sid}"
        _title = str(_s.title or "").strip() or "未命名任务"
        _mode = str(_s.mode or "wait")
        _mode_label = "后台运行" if _mode == "background" else "等待结果"
        _writable = "可写" if getattr(_s, "writable", False) else "只读"
        _created = _s.created_at
        _finished = _s.finished_at or _created
        _start_ts = _str_time_local(_created)
        _finish_ts = _str_time_local(_finished)
        _objective = str(_s.objective or "").strip()
        _start_stage = _stage_for_dt(_created, exp)
        _finish_stage = _stage_for_dt(_finished, exp)
        add("coordinator", _actor,
            f"spawn_subagent #{_sid}「{_title}」（{_mode_label} · {_writable}）：{_short(_objective or '—', 88)}",
            _start_ts, "request", order=0, stage=_start_stage)
        _status = str(_s.status or "")
        _running = _status in ("running", "interrupted")
        add(_actor, _actor,
            f"子 Agent #{_sid}「{_title}」{'调研中' if _status == 'running' else ('等待续跑' if _status == 'interrupted' else '调研')}"
            f"（{_mode_label} · {_writable}）",
            None if (_running and live) else _start_ts, "internal", order=1, stage=_start_stage)
        if _status == "done":
            _summary_text = str(_s.summary or "").strip() or "—"
            if _mode == "background":
                # 后台子 Agent 由平台转达完成通知，但时序图中统一画成「子代理 → 协调者」的返回箭头
                add(_actor, "coordinator",
                    f"子 Agent #{_sid}「{_title}」完成（后台运行，平台事件【子 Agent 完成】）：{_short(_summary_text, 96)}",
                    _finish_ts, "reply", order=4, stage=_finish_stage)
            else:
                add(_actor, "coordinator",
                    f"子 Agent #{_sid}「{_title}」返回调研摘要：{_short(_summary_text, 104)}",
                    _finish_ts, "reply", order=4, stage=_finish_stage)
        elif _status == "failed":
            add(_actor, "coordinator", f"子 Agent #{_sid}「{_title}」失败：{_short(_s.error or '未知错误', 100)}",
                _finish_ts, "abort", order=4, stage=_finish_stage)
        elif _status == "stopped":
            add("coordinator", _actor, f"stop_subagent #{_sid}「{_title}」：已停止",
                _finish_ts, "abort", order=4, stage=_finish_stage)
        elif _status == "interrupted" and not live:
            add(_actor, "coordinator", f"子 Agent #{_sid}「{_title}」执行中断，未返回摘要",
                _finish_ts, "abort", order=4, stage=_finish_stage)

    return items


def interrupt_needed(interrupted: bool, training_started: bool) -> bool:
    return bool(interrupted and training_started)


def _finish_sequence(items: list[dict], *, exp, goal, live, supervise_active, training_started, sim_mode,
                     exit_seen, preparing, real, executor_mode, outcome, pinfo, remote_status, remote_exit,
                     session, runtime, checkpoints, names, supervise_waiting, summary_in_progress,
                     finished_at, remote_started_at, remote_check_at) -> dict:
    """排序（时间优先，其次阶段顺序 / 事件序号）并补充当前进行中的箭头与阶段标注。"""
    exp_id = int(exp.id)
    stage_rank = {"dispatch": 0, "workspace": 1, "agent": 2, "submit": 3,
                  "training": 4, "metrics": 5, "summary": 6}
    for i, ev in enumerate(items):
        ev["id"] = f"seq-{i + 1}"
    ordered = sorted(
        enumerate(items),
        key=lambda pair: (
            stage_rank.get(str(pair[1].get("stage") or ""), 9),
            _parse_dt(pair[1].get("ts")) or datetime(1970, 1, 1),
            pair[1].get("order", 0),
            pair[1].get("seq") or 0,
            pair[0],
        ),
    )
    events = [ev for _i, ev in ordered]
    # 无时间戳的事件尽量放在对应阶段的首尾
    for ev in events:
        ts = str(ev.get("ts") or "")
        if not ts:
            ev["ts"] = ""
    # 当前进行中的箭头（随进度实时变化）
    if live:
        progress_text = str(pinfo.get("label") or "—")
        live_stage = "summary" if (sim_mode and summary_in_progress) else "training"
        if preparing:
            live_stage = "agent"

        def add_live(frm, to, msg):
            events.append({"from": frm, "to": to, "msg": msg, "ts": "", "kind": "live", "seq": 0,
                           "order": 99, "stage": live_stage})

        if preparing:
            add_live("platform", "executor", "执行者 Agent 正在准备改动（实时）")
        elif real and training_started and exit_seen:
            # 训练进程已退出：进入指标评测阶段（执行者监督评估 / 平台默认评估）
            live_stage = "metrics"
            if executor_mode and supervise_active:
                add_live("executor", "remote", "监督会话评估 checkpoint 并决定收口（实时）")
            else:
                add_live("platform", "test", "平台评估 checkpoint 与测试集（实时）")
        elif executor_mode and supervise_active:
            if supervise_waiting:
                add_live("executor", "platform", "监督会话等待训练进展 / 新消息（实时）")
                add_live("platform", "remote", f"平台轮询远端训练状态（{remote_status or 'running'} · 进度 {progress_text}，实时）")
            else:
                add_live("executor", "platform", f"监督会话在线，跟踪训练状态（进度 {progress_text}，实时）")
        elif real and training_started and not exit_seen:
            add_live("platform", "remote", f"平台轮询远端训练状态（{remote_status or 'running'} · 进度 {progress_text}，实时）")
        elif sim_mode and training_started:
            if summary_in_progress:
                add_live("platform", "coordinator", "实验收口中，即将通知协调者（实时）")
            else:
                add_live("platform", "platform", f"模拟训练推进中（进度 {progress_text}，实时）")
        elif real and exit_seen:
            live_stage = "metrics"
            if executor_mode and supervise_active:
                add_live("executor", "remote", "监督会话评估 checkpoint 并决定收口（实时）")
            else:
                add_live("platform", "test", "平台评估 checkpoint 与测试集（实时）")
    for ev in events:
        ev["live"] = ev.get("kind") == "live"
    # 去重相邻重复箭头
    deduped: list[dict] = []
    seen = set()
    for ev in events:
        key = (ev["from"], ev["to"], ev["msg"], ev.get("ts") or "")
        if key in seen and not ev.get("live"):
            continue
        seen.add(key)
        deduped.append(ev)
    for i, ev in enumerate(deduped):
        ev["id"] = f"seq-{i + 1}"
    used_sub_keys: set[str] = set()
    for ev in deduped:
        for key in (str(ev.get("from") or ""), str(ev.get("to") or "")):
            if key.startswith("subagent-"):
                used_sub_keys.add(key)
    dynamic_actors: list[dict] = []
    for key in sorted(used_sub_keys, key=lambda k: int(k.split("-", 1)[1]) if k.split("-", 1)[1].isdigit() else 0):
        sid = key.split("-", 1)[1]
        dynamic_actors.append({
            "key": key, "label": f"子代理#{sid}", "full": f"协调者子 Agent #{sid}",
            "kind": "subagent", "dynamic": True,
        })
    actors = list(SEQ_ACTORS)
    if dynamic_actors:
        actors = [SEQ_ACTORS[0], SEQ_ACTORS[1]] + dynamic_actors + list(SEQ_ACTORS[2:])
    return {
        "actors": actors,
        "events": deduped,
        "count": len(deduped),
        "live_count": sum(1 for ev in deduped if ev.get("live")),
    }

