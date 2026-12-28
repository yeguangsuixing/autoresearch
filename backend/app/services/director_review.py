"""模型训练专家（研究总监）复盘：以对话事件方式推入项目级专家对话，由专家 Agent 自行回复并用
``send_coordinator_message`` 向目标协调者发送指导。

流程：``due_goals`` 找出需要复盘的目标（调度器每 60 秒扫描一次）→ ``trigger_review_via_chat``
创建 running 的 ``DirectorReview`` 行，并把「复盘事件」以 user 消息推入项目级模型训练专家对话
（ChatTurn kind=director，hub key ("director", project_id)）；专家 Agent 正常流式回复，调用
``send_coordinator_message`` 时由 ``research_director_chat.execute`` 以「【模型训练专家复盘】」
前缀写入 CoordinatorNotice 并回填复盘行 sent / notice_id / coordinator_message；轮次结束时由
``finalize_turn_review`` 回填 summary / details / status，供前端复盘面板轮询展示。

所有数据只作数据；旧库新增可空列（projects.director_review_interval_minutes、
director_reviews.turn_id）由启动时的 _add_missing_columns 自动补齐。
"""

from __future__ import annotations

import logging
import re
import threading
from datetime import timedelta

from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.events import bus
from app.db.base import local_str, utcnow
from app.models import (
    CoordinatorNotice,
    DirectorReview,
    Goal,
    Project,
    ProjectDirectorMessage,
)
from app.providers.llm import LLMError
from app.services import agent

log = logging.getLogger("orbit")

# 发给协调者的消息前缀（单条通知由 notices.deliver 原样投递）
REVIEW_PREFIX = "【模型训练专家复盘】"
DIRECTOR_PREFIX = "【模型训练专家】"
# notices.deliver 用于匹配以上两种前缀的公共前缀（不含右括号）
DIRECTOR_PREFIX_ROOT = "【模型训练专家"

# 复盘事件消息前缀（推送进模型训练专家对话的 user 消息）
REVIEW_EVENT_PREFIX_SCHEDULED = "【定时复盘事件】"
REVIEW_EVENT_PREFIX_MANUAL = "【手动复盘事件】"

DEFAULT_INTERVAL_MINUTES = 60
MAX_INTERVAL_MINUTES = 24 * 60 * 7
DEFAULT_WINDOW_MINUTES = 60
MAX_WINDOW_MINUTES = 24 * 60
MAX_MESSAGE_CHARS = 4000
MAX_SUMMARY_CHARS = 600
MAX_REPLY_CHARS = 20000
RUNNING_STALE_SECONDS = 15 * 60

# 进程内正在执行的 (project_id, goal_id)，避免同一目标同时跑两个复盘
_ACTIVE_LOCK = threading.Lock()
_ACTIVE_REVIEWS: set[tuple[int, int]] = set()


def _clip(text, limit: int, *, one_line: bool = False) -> str:
    s = str(text or "")
    if one_line:
        s = re.sub(r"\s+", " ", s).strip()
    else:
        s = s.strip()
    if limit <= 0:
        return ""
    if len(s) <= limit:
        return s
    if limit == 1:
        return "…"
    return s[: limit - 1] + "…"


def _window_minutes(settings, window_minutes) -> int:
    if window_minutes is None:
        window_minutes = getattr(settings, "director_review_window_minutes", DEFAULT_WINDOW_MINUTES) if settings is not None else DEFAULT_WINDOW_MINUTES
    try:
        val = int(window_minutes)
    except (TypeError, ValueError):
        val = DEFAULT_WINDOW_MINUTES
    return max(1, min(val, MAX_WINDOW_MINUTES))


def review_interval_minutes(project) -> int:
    """项目生效的定时复盘间隔（分钟）：NULL 回退默认 60 分钟，0 表示关闭定时复盘。"""
    raw = getattr(project, "director_review_interval_minutes", None)
    if raw is None:
        return DEFAULT_INTERVAL_MINUTES
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_INTERVAL_MINUTES
    return max(0, min(val, MAX_INTERVAL_MINUTES))


def review_settings_dto(project) -> dict:
    return {"interval_minutes": review_interval_minutes(project)}


def normalize_review_interval(value) -> int:
    """校验复盘间隔：0 表示关闭；其余为 1..7 天（分钟）。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("interval_minutes 必须为整数")
    if value < 0 or value > MAX_INTERVAL_MINUTES:
        raise ValueError(f"interval_minutes 取值需为 0（关闭）或 1~{MAX_INTERVAL_MINUTES}")
    return value


def update_review_settings(db, project, interval_minutes) -> dict:
    """保存项目级定时复盘间隔（0 关闭）；返回 {ok, interval_minutes}。"""
    val = normalize_review_interval(interval_minutes)
    project.director_review_interval_minutes = val
    db.commit()
    return {"ok": True, "interval_minutes": val}


def director_review_dto(row) -> dict:
    """复盘记录 DTO（snake_case，与教研战略 DTO 等现有风格一致；时间为东八区可读字符串）。"""
    if row is None:
        return {}
    details = row.details if isinstance(row.details, dict) else {}
    return {
        "id": row.id,
        "project_id": row.project_id,
        "goal_id": row.goal_id,
        "trigger": row.trigger,
        "status": row.status,
        "window_minutes": row.window_minutes,
        "summary": row.summary or "",
        "details": details,
        "coordinator_message": row.coordinator_message or "",
        "sent": bool(row.sent),
        "notice_id": row.notice_id,
        "model": row.model or "",
        "error": row.error or "",
        "turn_id": getattr(row, "turn_id", None),
        "created_at": local_str(row.created_at) or "",
        "finished_at": local_str(row.finished_at) or "",
    }

def send_to_coordinator(db, goal, content, *, prefix: str = REVIEW_PREFIX) -> CoordinatorNotice:
    """给目标协调者写一条通知（不 commit，由调用方提交）。

    校验内容非空、去首尾空白、超长按 4000 字截断并注明；目标处于「研究中」时状态为
    「排队中」，否则为「仅记录」。返回已 flush 的 CoordinatorNotice（含 id）。
    """
    text = str(content or "").strip()
    if not text:
        raise ValueError("发送给协调者的消息不能为空")
    if len(text) > MAX_MESSAGE_CHARS:
        note = "…（内容过长已截断）"
        text = text[: MAX_MESSAGE_CHARS - len(note)] + note
    notice = CoordinatorNotice(
        goal_id=goal.id,
        firm_id=goal.firm_id,
        text=(prefix or "") + text,
        state="排队中" if goal.state == "研究中" else "仅记录",
    )
    db.add(notice)
    db.flush()
    return notice


# ---------------------------------------------------------------- 调度与执行
def _cleanup_stale(db, *, project_id: int, now) -> int:
    """把超过 15 分钟仍为 running 的复盘标为 failed，避免永久悬挂。"""
    cutoff = now - timedelta(seconds=RUNNING_STALE_SECONDS)
    rows = db.scalars(
        select(DirectorReview).where(
            DirectorReview.project_id == project_id,
            DirectorReview.status == "running",
            DirectorReview.created_at < cutoff,
        )
    ).all()
    for row in rows:
        row.status = "failed"
        row.error = (row.error or "") or "运行超时（超过 15 分钟未完成）"
        row.finished_at = now
    if rows:
        # sessionmaker 关闭了 autoflush：立即 flush，保证后续 running 查询看不到已超时的行
        db.flush()
    return len(rows)


def _resolve_goal(db, project: Project, goal_id):
    if goal_id is not None:
        try:
            gid = int(goal_id)
        except (TypeError, ValueError):
            return None, "goal_not_found"
        goal = db.get(Goal, gid)
        if goal is None or goal.project_id != project.id:
            return None, "goal_not_found"
        return goal, ""
    goal = db.scalar(
        select(Goal).where(Goal.project_id == project.id, Goal.state == "研究中").order_by(Goal.id)
    )
    if goal is None:
        return None, "no_active_goal"
    return goal, ""


def _agent_missing_detail(db, settings, owner_id: int) -> str:
    if settings is None or not agent.agent_roles_enabled(settings):
        return "AGENT_NOT_CONFIGURED: 未启用 Agent 模型"
    cfg = agent._cfg(db, owner_id)
    opts = agent.resolve_options(cfg, settings)
    return agent.missing_config_detail(cfg, opts) or ""


def _cfg_model(db, owner_id: int) -> str:
    try:
        cfg = agent._cfg(db, owner_id)
        return str(getattr(cfg, "model", "") or "") if cfg is not None else ""
    except Exception:  # noqa: BLE001
        return ""


def _error_text(exc) -> str:
    if isinstance(exc, LLMError):
        return (getattr(exc, "message", "") or str(exc))[:500]
    return f"{type(exc).__name__}: {exc}"[:500]


def _record_review_ops(db, row: DirectorReview, *, ok: bool, detail: dict) -> None:
    from app.services import ops

    summary = (
        f"模型训练专家复盘目标「{getattr(db.get(Goal, row.goal_id), 'name', row.goal_id)}」（#{row.id}）"
        if ok else f"模型训练专家复盘失败（#{row.id}）：{_clip(row.error, 160, one_line=True)}"
    )
    ops.record_event(
        # ops 的分类白名单不含新分类，沿用战略/专家事件的 strategy 分类
        db, category="strategy", action="director.review",
        status="ok" if ok else "error", actor="model_expert",
        firm_id=row.firm_id, project_id=row.project_id, goal_id=row.goal_id,
        summary=summary, detail=detail,
    )


def _publish(row: DirectorReview) -> None:
    try:
        bus.publish(row.firm_id, {
            "type": "project.director_review", "project_id": row.project_id,
            "goal_id": row.goal_id, "review_id": row.id,
        })
    except Exception:  # noqa: BLE001
        log.warning("publish director review event failed", exc_info=True)


def _mark_failed(db, review_id: int, error: str, *, model: str = "") -> dict:
    """把复盘行标记为 failed、记录 ops 事件并提交。"""
    row = db.get(DirectorReview, review_id)
    if row is None:
        return {"started": False, "reason": "not_found"}
    if row.status == "done":
        return {**director_review_dto(row), "started": True}
    row.status = "failed"
    row.error = _clip(error or "复盘失败", 500)
    row.finished_at = utcnow()
    if model and not row.model:
        row.model = model
    try:
        _record_review_ops(db, row, ok=False, detail={
            "review_id": row.id, "goal_id": row.goal_id, "project_id": row.project_id,
            "trigger": row.trigger, "error": row.error[:300],
        })
    except Exception:  # noqa: BLE001
        log.warning("record director review failed event failed", exc_info=True)
    db.commit()
    _publish(row)
    return {**director_review_dto(row), "started": True}


def _create_running_row(db, project: Project, goal: Goal, *, trigger: str, window_minutes: int, model: str) -> DirectorReview:
    row = DirectorReview(
        firm_id=project.firm_id,
        project_id=project.id,
        goal_id=goal.id,
        trigger=trigger if trigger in ("scheduled", "manual") else "scheduled",
        status="running",
        window_minutes=window_minutes,
        summary="",
        details={},
        coordinator_message="",
        sent=False,
        notice_id=None,
        model=model,
        error="",
        turn_id=None,
    )
    db.add(row)
    return row


def _review_event_text(goal: Goal, *, trigger: str, window_minutes: int) -> str:
    """推入模型训练专家对话的复盘事件消息文本（user 角色，由平台事件触发）。"""
    scheduled = trigger == "scheduled"
    prefix = REVIEW_EVENT_PREFIX_SCHEDULED if scheduled else REVIEW_EVENT_PREFIX_MANUAL
    trigger_text = "定时复盘" if scheduled else "手动复盘"
    now_text = local_str(utcnow()) or "—"
    return (
        f"{prefix}目标 #{goal.id}「{goal.name}」需要做一次{trigger_text}"
        f"（复盘窗口：最近 {window_minutes} 分钟；当前时间：{now_text}）。\n"
        "请以项目级模型训练专家（研究总监）的身份，复盘该目标协调者近期的行为质量、实验设计、"
        "进展方向与沟通闭环：先用 read_strategy / list_goals / get_goal_experiments 等工具核实事实，"
        "再在回复中给出有证据的简短结论与建议。\n"
        f"如需指导协调者，请调用 send_coordinator_message 工具（goal_id 填 {goal.id}），"
        "把具体、可执行的结论发给协调者；若协调者表现良好、无需干预，则不要调用该工具，"
        "直接说明无需干预的理由即可。\n"
        "本消息由平台复盘事件自动推送，不是用户手动输入。"
    )

def _app_state_for(db, app_state, settings, transport):
    """无 app_state 时构造最小运行态（session_factory + settings + transport）供后台对话使用。"""
    if app_state is not None:
        return app_state
    from types import SimpleNamespace

    from app.db.session import get_latest_session_factory

    sf = get_latest_session_factory()
    if sf is None:
        from sqlalchemy.orm import sessionmaker

        sf = sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False, future=True)
    return SimpleNamespace(session_factory=sf, settings=settings, llm_transport=transport)


def trigger_review_via_chat(
    db, project: Project, goal: Goal, *, trigger: str = "scheduled",
    settings=None, transport=None, app_state=None, window_minutes: int | None = None,
) -> dict:
    """以「对话事件 + 专家 Agent 答复」方式启动一次复盘，立即返回（生成在后台线程）。

    返回 {started, reason, review}：创建 running 复盘行并把复盘事件推入模型训练专家对话；
    专家 Agent 回复期间调用 send_coordinator_message 时记录通知；轮次结束时由
    chat_runtime.director_turn 调用 finalize_turn_review 回填 summary/details/status。
    已有 running 复盘或同一目标正在复盘时返回 started=False, reason="running"。
    """
    trigger = trigger if trigger in ("scheduled", "manual") else "scheduled"
    if settings is None:
        settings = getattr(app_state, "settings", None) if app_state is not None else None
        if settings is None:
            try:
                settings = get_settings()
            except Exception:  # noqa: BLE001
                settings = None

    with _ACTIVE_LOCK:
        now = utcnow()
        _cleanup_stale(db, project_id=project.id, now=now)
        key = (project.id, goal.id)
        existing = db.scalar(
            select(DirectorReview).where(
                DirectorReview.goal_id == goal.id, DirectorReview.status == "running",
            ).order_by(DirectorReview.id.desc()).limit(1)
        )
        if existing is not None or key in _ACTIVE_REVIEWS:
            if existing is None:
                existing = db.scalar(
                    select(DirectorReview).where(DirectorReview.goal_id == goal.id)
                    .order_by(DirectorReview.id.desc()).limit(1)
                )
            return {
                "started": False, "reason": "running",
                "review": director_review_dto(existing) if existing is not None else None,
            }
        missing = _agent_missing_detail(db, settings, project.owner_id)
        if missing:
            model = _cfg_model(db, project.owner_id)
            if trigger == "manual":
                row = _create_running_row(
                    db, project, goal, trigger=trigger,
                    window_minutes=_window_minutes(settings, window_minutes), model=model,
                )
                row.status = "failed"
                row.error = missing[:500]
                row.finished_at = now
                db.add(row)
                db.commit()
                db.refresh(row)
                return {
                    "started": False, "reason": "agent_not_configured",
                    "error": missing, "review": director_review_dto(row),
                }
            return {"started": False, "reason": "agent_not_configured", "error": missing, "review": None}

        model = _cfg_model(db, project.owner_id)
        window = _window_minutes(settings, window_minutes)
        row = _create_running_row(db, project, goal, trigger=trigger, window_minutes=window, model=model)
        db.add(row)
        db.commit()
        db.refresh(row)
        review_id = row.id
        dto = director_review_dto(row)
        text = _review_event_text(goal, trigger=trigger, window_minutes=window)

        from app.services import chat_runtime

        state = _app_state_for(db, app_state, settings, transport)
        ctx = {
            "app_state": state, "user_id": project.owner_id, "project_id": project.id,
            "goal_id": goal.id, "settings": settings, "transport": transport,
        }

        def initial_params() -> dict:
            params = chat_runtime.director_initial_params(project.id, text, goal.id)
            params["review_id"] = review_id
            return params

        _ACTIVE_REVIEWS.add(key)
        try:
            # 专家对话正忙：把复盘事件作为 queued 用户消息落库并排入当前回合（回合会在下一轮模型
            # 请求前带上它；取用时 mark_queued_sent 标为 sent，刷新后仍可见）
            active_rt = chat_runtime.hub.get(("director", project.id))
            if active_rt is not None and not active_rt.is_closed():
                qmsg = ProjectDirectorMessage(
                    firm_id=project.firm_id, project_id=project.id, user_id=None,
                    role="user", content=text, status="queued",
                )
                db.add(qmsg)
                db.commit()
                db.refresh(qmsg)
                ok, _n = active_rt.enqueue(text, qmsg.id)
                if ok:
                    _publish(row)
                    return {"started": True, "reason": "", "review": dto, "queued": True}
                # 回合刚好收尾：撤回占位消息，继续走新回合
                db.delete(qmsg)
                db.commit()
            _rt, _action = chat_runtime.hub.submit_or_enqueue(
                ("director", project.id), chat_runtime.director_turn, ctx, initial_params,
                enqueue_text=text,
            )
        except Exception as exc:  # noqa: BLE001
            _ACTIVE_REVIEWS.discard(key)
            log.exception("start director review chat turn failed (project %s goal %s)", project.id, goal.id)
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass
            failed = _mark_failed(db, review_id, f"启动复盘对话失败：{_error_text(exc)}")
            return {"started": False, "reason": "submit_failed", "review": failed, "error": str(exc)}

    _publish(row)
    return {"started": True, "reason": "", "review": dto}


def active_review_for_project(db, project_id: int):
    """返回项目下最近一条 running 的复盘行（排队进入普通对话回合的复盘事件找默认目标用）。"""
    try:
        return db.scalar(
            select(DirectorReview).where(
                DirectorReview.project_id == int(project_id),
                DirectorReview.status == "running",
            ).order_by(DirectorReview.id.desc()).limit(1)
        )
    except Exception:  # noqa: BLE001
        return None


def active_review_for_goal(db, project_id: int, goal_id: int):
    """返回项目下指定目标正在 running 的复盘行（供 send_coordinator_message 工具关联复盘）。"""
    try:
        return db.scalar(
            select(DirectorReview).where(
                DirectorReview.project_id == int(project_id),
                DirectorReview.goal_id == int(goal_id),
                DirectorReview.status == "running",
            ).order_by(DirectorReview.id.desc()).limit(1)
        )
    except Exception:  # noqa: BLE001
        return None


def record_review_notice(db, row, *, goal_id: int, message: str, notice_id: int | None) -> None:
    """send_coordinator_message 工具执行时回填复盘行：sent / notice_id / coordinator_message（不 commit）。"""
    if row is None or row.status != "running":
        return
    if row.goal_id is not None and int(row.goal_id) != int(goal_id):
        return
    row.sent = True
    row.notice_id = int(notice_id) if notice_id is not None else None
    row.coordinator_message = str(message or "")[:MAX_MESSAGE_CHARS]


def finalize_review_row(
    db, row: DirectorReview, *, final_text: str = "", error: str = "", model: str = "",
) -> None:
    """回填复盘结果：成功写 summary/details/reply；错误或停止写 failed；记录 ops 并广播（commit）。"""
    if row is None or row.status != "running":
        return
    reply = str(final_text or "").strip()
    message = str(row.coordinator_message or "").strip()
    if error:
        row.status = "failed"
        row.error = _clip(error, 500)
    else:
        row.status = "done"
        row.summary = _clip(reply, MAX_SUMMARY_CHARS, one_line=True)
        row.error = ""
    row.details = {
        "reply": reply[:MAX_REPLY_CHARS],
        "coordinator_message": message,
    }
    if model and not row.model:
        row.model = model
    row.finished_at = utcnow()
    try:
        _record_review_ops(db, row, ok=not error, detail={
            "review_id": row.id, "goal_id": row.goal_id, "project_id": row.project_id,
            "trigger": row.trigger, "window_minutes": row.window_minutes,
            "sent": bool(row.sent), "notice_id": row.notice_id, "model": row.model,
            "error": (row.error or "")[:300] if error else "",
        })
    except Exception:  # noqa: BLE001
        log.warning("record director review ops event failed", exc_info=True)
    db.commit()
    _publish(row)


def finalize_turn_review(
    session_factory, *, project_id: int, turn_id: int, review_id: int | None = None,
    final_text: str = "", error: str = "", model: str = "", turn_started_at=None,
) -> int:
    """模型训练专家对话轮次结束时回填复盘行（含进程重启续跑后的轮次）。

    - review_id 指定的复盘行（正常创建流程，turn_id 已关联）；
    - 或本轮开始后创建、尚未关联轮次的 running 复盘（hub 正忙时事件被 enqueue 到本轮的情况）。
    """
    count = 0
    try:
        with session_factory() as db:
            rows: list[DirectorReview] = []
            if review_id is not None:
                row = db.get(DirectorReview, int(review_id))
                if row is not None and row.status == "running":
                    rows.append(row)
            extras = db.scalars(
                select(DirectorReview).where(
                    DirectorReview.project_id == project_id,
                    DirectorReview.status == "running",
                    DirectorReview.turn_id.is_(None),
                )
            ).all()
            for row in extras:
                if review_id is not None and row.id == int(review_id):
                    continue
                if turn_started_at is not None and row.created_at is not None and row.created_at < turn_started_at:
                    continue
                rows.append(row)
            for row in rows:
                if row.turn_id is None and turn_id:
                    row.turn_id = int(turn_id)
                finalize_review_row(db, row, final_text=final_text, error=error, model=model)
                with _ACTIVE_LOCK:
                    _ACTIVE_REVIEWS.discard((row.project_id, row.goal_id))
                count += 1
    except Exception:  # noqa: BLE001 回填失败不影响对话轮次收尾
        log.exception("finalize director review for turn %s failed", turn_id)
    return count

def due_goals(db, *, now=None, interval_seconds: int | None = None, settings=None) -> list[tuple[int, int]]:
    """返回本轮需要定时复盘的目标 [(project_id, goal_id)]。

    只考虑 state == "研究中" 的目标；每个项目按其 director_review_interval_minutes 节流
    （NULL 回退系统设置/传入的 interval_seconds；0 表示关闭定时复盘，跳过该项目）。排除：
    - 项目属主未配置可用 Agent 模型；
    - 该目标存在近 15 分钟内的 running 复盘（超时 running 由 trigger 运行时兜底清理）；
    - 该目标最近任意一条复盘（含手动/失败）距今 < 项目有效间隔。
    """
    now = now or utcnow()
    if settings is None:
        try:
            settings = get_settings()
        except Exception:  # noqa: BLE001
            settings = None
    if interval_seconds is None:
        interval_seconds = getattr(settings, "director_review_interval_seconds", 3600) if settings is not None else 3600
    try:
        interval = max(0, int(interval_seconds or 0))
    except (TypeError, ValueError):
        interval = 3600
    goals = db.scalars(select(Goal).where(Goal.state == "研究中").order_by(Goal.id)).all()
    if not goals:
        return []
    goal_ids = [g.id for g in goals]
    cutoff = now - timedelta(seconds=RUNNING_STALE_SECONDS)
    running_ids = {
        gid for gid in db.scalars(
            select(DirectorReview.goal_id).where(
                DirectorReview.goal_id.in_(goal_ids),
                DirectorReview.status == "running",
                DirectorReview.created_at >= cutoff,
            )
        ).all() if gid is not None
    }
    latest_rows = db.execute(
        select(DirectorReview.goal_id, func.max(DirectorReview.created_at))
        .where(DirectorReview.goal_id.in_(goal_ids))
        .group_by(DirectorReview.goal_id)
    ).all()
    latest_by_goal = {gid: ts for gid, ts in latest_rows if gid is not None and ts is not None}
    out: list[tuple[int, int]] = []
    for goal in goals:
        if goal.id in running_ids:
            continue
        project = db.get(Project, goal.project_id)
        if project is None:
            continue
        raw_minutes = getattr(project, "director_review_interval_minutes", None)
        proj_minutes = None
        if raw_minutes is not None:
            try:
                proj_minutes = int(raw_minutes)
            except (TypeError, ValueError):
                proj_minutes = None
        if proj_minutes is not None:
            if proj_minutes <= 0:
                # 0 = 关闭该项目的定时复盘
                continue
            proj_interval = proj_minutes * 60
        else:
            proj_interval = interval
        last = latest_by_goal.get(goal.id)
        if last is not None and proj_interval > 0 and (now - last).total_seconds() < proj_interval:
            continue
        if settings is not None and not agent.sim_agent_ready(settings, db, project.owner_id):
            continue
        out.append((project.id, goal.id))
    return out