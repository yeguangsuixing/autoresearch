"""实验进度详情图：单实验生命周期阶段、角色泳道消息/事件与当前阶段标注。

数据全部实时从数据库读取（实验行、执行者会话/事件、checkpoint、实验回报、知识库），
配合调度器对远端训练状态的轮询结果；前端按短周期轮询 + 平台事件刷新实现实时更新。
"""
from __future__ import annotations

from datetime import datetime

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
        "server_time": _str_time_local(now),
        "poll_hint_ms": 2000,
    }
