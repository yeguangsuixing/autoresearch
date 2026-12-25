"""服务重启影响汇总：把启动对账受影响的实验 / Agent 会话 / 对话轮次按属主汇总成一条通知。

统计口径来自各对账函数的返回值（``sim.reconcile_experiments_on_startup``、
``experiment_trace.reconcile_interrupted_sessions`` / ``resume_interrupted_sessions``、
``chat_turns.reconcile_on_startup``）；受影响目标的属主与站内链接来自对账后的数据库状态：

- 实验：备注里带「服务重启」标记（未启动 / 停止跟踪），或工作区备注标记为模拟实验继续推进；
- Agent 会话：仍处于 ``resuming``（已在自动续跑）或刚刚收尾为 interrupted / done / error 的会话；
- 对话轮次：``chat_turns.reconcile_on_startup`` 返回的待恢复轮次列表。

约定：
- 只发通知，不改任何业务状态；``dedupe_key`` 用进程内唯一的启动 id 生成，
  同一次启动里重复调用不会重复发。
- 任何异常只记日志并返回 0，绝不影响服务启动。
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import Experiment, ExperimentAgentSession, Goal, Project
from app.services import user_notifications

log = logging.getLogger("orbit")

# 本次进程启动的唯一标识：同一次启动里的多次调用共用同一个 dedupe_key
STARTUP_ID = uuid.uuid4().hex
KIND = "restart_summary"
SEVERITY = "warning"
LINK_PATH = "/overview"
COOLDOWN_SECONDS = 86400
MAX_TARGETS = 5
RESTART_MARKER = "服务重启"
# 对账写入的「服务重启」标记会长期保留，只认启动前后这段时间内收尾的目标，避免旧记录被反复计入
MARKER_WINDOW = timedelta(minutes=10)


def _as_int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _counts(stats: dict | None) -> dict:
    """从各对账函数返回值汇总受影响数量（实验 / Agent 会话 / 对话轮次）。"""
    data = stats if isinstance(stats, dict) else {}
    experiments = data.get("experiments") or {}
    sessions = data.get("agent_sessions") or {}
    turns = data.get("chat_turns") or []
    exp_total = sum(_as_int(experiments.get(key)) for key in ("sim_continue", "unstarted", "untracked"))
    sess_total = _as_int(sessions.get("closed")) + _as_int(sessions.get("scanned"))
    if not sess_total:
        sess_total = sum(_as_int(sessions.get(key)) for key in ("resumed", "done", "interrupted", "skipped"))
    return {
        "experiments": exp_total,
        "sessions": sess_total,
        "turns": len(turns) if isinstance(turns, list) else 0,
    }


def _marker_since(stats: dict) -> datetime:
    """对账收尾时间下界：优先用调用方给的启动时间，否则取最近 MARKER_WINDOW。"""
    raw = stats.get("started_at") if isinstance(stats, dict) else None
    if isinstance(raw, datetime):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return datetime.fromisoformat(raw.strip())
        except ValueError:
            pass
    return utcnow() - MARKER_WINDOW


def _entry(entries: dict, firm_id, user_id) -> dict:
    key = (int(firm_id), int(user_id))
    entry = entries.get(key)
    if entry is None:
        entry = {"auto": 0, "manual": 0, "experiments": 0, "sessions": 0, "turns": 0, "targets": []}
        entries[key] = entry
    return entry


def _add_target(entry: dict, label: str, path: str = "") -> None:
    """记录受影响目标（同一描述 + 链接只记一次）。"""
    if any(item["label"] == label and item["path"] == path for item in entry["targets"]):
        return
    entry["targets"].append({"label": label, "path": path})


def _restart_experiments(db: Session, since: datetime):
    """启动对账标记过的实验（未启动 / 停止跟踪 / 模拟实验继续推进）。"""
    return db.execute(
        select(Experiment, Goal, Project)
        .join(Goal, Experiment.goal_id == Goal.id)
        .join(Project, Goal.project_id == Project.id)
        .where(
            or_(
                and_(
                    Experiment.state == "interrupted",
                    Experiment.note.contains(RESTART_MARKER),
                    Experiment.finished_at >= since,
                ),
                and_(
                    Experiment.state == "running",
                    Experiment.workspace_note.contains(RESTART_MARKER),
                ),
            )
        )
    ).all()


def _restart_sessions(db: Session, since: datetime):
    """重启时接管过的 Agent 会话：仍在续跑，或刚刚被收尾。"""
    return db.execute(
        select(ExperimentAgentSession, Goal, Project)
        .join(Goal, ExperimentAgentSession.goal_id == Goal.id)
        .join(Project, Goal.project_id == Project.id)
        .where(
            or_(
                ExperimentAgentSession.status == "resuming",
                and_(
                    ExperimentAgentSession.status.in_(("interrupted", "done", "error")),
                    ExperimentAgentSession.finished_at >= since,
                ),
            )
        )
    ).all()


def _turn_owner(db: Session, turn: dict) -> tuple[int | None, int | None, str, str]:
    """对话轮次 -> (firm_id, user_id, 目标描述, 站内路径)。"""
    firm_id = _as_int(turn.get("firm_id")) or None
    user_id = _as_int(turn.get("user_id")) or None
    kind = str(turn.get("kind") or "")
    target_id = _as_int(turn.get("target_id"))
    label = "对话轮次"
    path = ""
    project = None
    if kind == "coordinator" and target_id:
        goal = db.get(Goal, target_id)
        if goal is not None:
            project = db.get(Project, goal.project_id)
            label = f"目标「{goal.name}」对话"
            path = f"/goals/{goal.id}"
    elif kind == "director" and target_id:
        project = db.get(Project, target_id)
        if project is not None:
            label = f"项目「{project.name}」对话"
            path = f"/projects/{project.id}"
    if project is not None:
        firm_id = firm_id or project.firm_id
        user_id = user_id or project.owner_id
    return firm_id, user_id, label, path


def _collect(db: Session, stats: dict, since: datetime) -> dict:
    entries: dict = {}
    for exp, goal, project in _restart_experiments(db, since):
        if not project.owner_id:
            continue
        entry = _entry(entries, goal.firm_id, project.owner_id)
        entry["experiments"] += 1
        entry["manual" if exp.state == "interrupted" else "auto"] += 1
        _add_target(entry, f"目标「{goal.name}」实验 #{exp.serial}", f"/goals/{goal.id}")
    for sess, goal, project in _restart_sessions(db, since):
        if not project.owner_id:
            continue
        entry = _entry(entries, goal.firm_id, project.owner_id)
        entry["sessions"] += 1
        # 仍为 interrupted / error 的会话需要重新派发，其余由启动流程自动续跑或已正常结束
        entry["manual" if sess.status in ("interrupted", "error") else "auto"] += 1
        _add_target(entry, f"目标「{goal.name}」Agent 会话", f"/goals/{goal.id}")
    turns = stats.get("chat_turns") or []
    resumed = _as_int(stats.get("chat_resumed")) if "chat_resumed" in stats else None
    turn_manual = resumed is not None and resumed <= 0
    for turn in turns if isinstance(turns, list) else []:
        if not isinstance(turn, dict):
            continue
        firm_id, user_id, label, path = _turn_owner(db, turn)
        if not firm_id or not user_id:
            continue
        entry = _entry(entries, firm_id, user_id)
        entry["turns"] += 1
        entry["manual" if turn_manual else "auto"] += 1
        _add_target(entry, label, path)
    return entries


def _title(entry: dict) -> str:
    parts = []
    if entry["experiments"]:
        parts.append(f"{entry['experiments']} 个实验")
    if entry["sessions"]:
        parts.append(f"{entry['sessions']} 个 Agent 会话")
    if entry["turns"]:
        parts.append(f"{entry['turns']} 个对话")
    return "服务重启：" + "、".join(parts) + "已自动恢复"


def _body(entry: dict) -> str:
    lines = [f"已自动续跑 {entry['auto']} 项，需要重新派发 {entry['manual']} 项。"]
    targets = entry["targets"][:MAX_TARGETS]
    if targets:
        lines.append("")
        lines.append("受影响目标：")
        for item in targets:
            lines.append(f"· {item['label']}（{item['path']}）" if item["path"] else f"· {item['label']}")
        rest = len(entry["targets"]) - len(targets)
        if rest > 0:
            lines.append(f"· 其余 {rest} 个目标见总览")
    lines.append("")
    lines.append("详情见总览；未自动续跑的实验可在实验报告里重新派发。")
    return "\n".join(lines)


def summarize_restart(session_factory, stats: dict | None = None, *, startup_id: str | None = None) -> int:
    """启动对账完成后调用：为受影响的属主各发一条 restart_summary，返回实际发出的条数。"""
    if not any(_counts(stats).values()):
        return 0
    try:
        return _summarize(session_factory, stats or {}, startup_id or STARTUP_ID)
    except Exception:  # noqa: BLE001 通知失败不能阻止服务启动
        log.exception("restart summary notification failed")
        return 0


def _summarize(session_factory, stats: dict, startup_id: str) -> int:
    since = _marker_since(stats)
    sent = 0
    with session_factory() as db:
        entries = _collect(db, stats, since)
        for (firm_id, user_id), entry in entries.items():
            nid = user_notifications.emit(
                db,
                firm_id=firm_id,
                user_id=user_id,
                kind=KIND,
                title=_title(entry),
                body=_body(entry),
                severity=SEVERITY,
                target_type="system",
                link_path=LINK_PATH,
                dedupe_key=f"{KIND}:{startup_id}",
                cooldown_seconds=COOLDOWN_SECONDS,
            )
            if nid:
                sent += 1
        if sent:
            db.commit()
        else:
            db.rollback()
    if sent:
        log.info("restart summary notice sent to %s user(s)", sent)
    return sent
