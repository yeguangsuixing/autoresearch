"""待回答问题全局提醒：聚合当前用户自己的草稿待答提问与目标协调者待答提问。

口径：
- 草稿：仅 `status == "draft"` 且 `pending_question` 能解析出至少一个问题；
  `confirming` / `confirmed` 视为已提交，不再提醒。
- 目标：经 `Project.owner_id == user.id`（且 Project.firm_id == Goal.firm_id，
  用户有企业时还要求同企业）归属过滤，排除已归档目标。
- 管理员不特殊放开：平台/企业管理员同样只看到自己拥有的草稿与目标。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.db.base import DISPLAY_TZ, local_str, to_local
from app.models import ConversationDraft, Goal, Project, User

MAX_ITEMS = 50

# 终态目标：与协调者提问超时判定（ask_timeout）共用同一口径，终态目标不再提醒待答问题
TERMINAL_GOAL_STATES = ("已终止", "已达成", "已修订", "终止中")


def is_terminal_goal_state(state: str | None) -> bool:
    return str(state or "") in TERMINAL_GOAL_STATES


DRAFT_STATUS_LABELS = {
    "draft": "待确认",
    "confirming": "提交中",
    "confirmed": "已确认",
}


def _option_text(option) -> str:
    """选项统一提取展示文本：字符串原样；对象取 label / text / value / name。"""
    if isinstance(option, str):
        return option.strip()
    if isinstance(option, dict):
        for key in ("label", "text", "value", "name", "title"):
            value = option.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _normalize_question(item) -> dict | None:
    if isinstance(item, str):
        text = item.strip()
        if not text:
            return None
        return {"text": text, "options": []}
    if not isinstance(item, dict):
        return None
    text = str(item.get("question") or item.get("text") or "").strip()
    if not text:
        return None
    raw_options = item.get("options")
    options: list[str] = []
    if isinstance(raw_options, list):
        for opt in raw_options:
            label = _option_text(opt)
            if label and label not in options:
                options.append(label)
    out: dict = {"text": text, "options": options}
    purpose = str(item.get("purpose") or "").strip()
    if purpose:
        out["purpose"] = purpose
    return out


def normalize_pending(pending) -> tuple[list[dict], str, str]:
    """把草稿/目标两种 pending_question 结构归一化为 (questions, purpose, created_at)。"""
    if not isinstance(pending, dict) or pending.get("skipped"):
        return [], "", ""
    raw = pending.get("questions")
    if not isinstance(raw, list) or not raw:
        # 兼容旧版草稿单问题结构：{id, tool_call_id, question, options}
        raw = []
        if pending.get("question"):
            raw = [{"question": pending.get("question"), "options": pending.get("options")}]
    questions: list[dict] = []
    for item in raw:
        question = _normalize_question(item)
        if question is not None:
            questions.append(question)
    purpose = str(pending.get("purpose") or "").strip()
    created = pending.get("created_at")
    if isinstance(created, datetime):
        created_text = local_str(created) or ""
    elif isinstance(created, str):
        created_text = created.strip()
    else:
        created_text = ""
    return questions, purpose, created_text


def _sort_time(value) -> float:
    if isinstance(value, datetime):
        local = to_local(value)
        return local.timestamp() if local is not None else float("-inf")
    if isinstance(value, str) and value.strip():
        text = value.strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(text, fmt).replace(tzinfo=DISPLAY_TZ).timestamp()
            except ValueError:
                continue
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return float("-inf")
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=DISPLAY_TZ)
        return parsed.timestamp()
    return float("-inf")


def _created_text(pending_created: str, fallback) -> str | None:
    if pending_created:
        return pending_created
    return local_str(fallback)


def _draft_title(draft: ConversationDraft, project_name: str | None) -> str:
    values = draft.values or []
    name = values[0].strip() if values and isinstance(values[0], str) else ""
    base = name or f"项目草稿 #{draft.id}"
    pname = (project_name or "").strip()
    if pname and pname != base:
        return f"{base} · {pname}"
    return base


def _goal_title(goal: Goal, project_name: str | None) -> str:
    name = (goal.name or "").strip() or f"目标 #{goal.id}"
    pname = (project_name or "").strip()
    return f"{name} · {pname}" if pname else name


def collect_pending_questions(db: Session, user: User, *, limit: int = MAX_ITEMS) -> dict:
    """聚合当前用户的待回答问题，按提问时间倒序，返回 {items, total}（items 最多 limit 条）。"""
    size = max(1, min(int(limit or MAX_ITEMS), MAX_ITEMS))
    entries: list[dict] = []

    # 草稿：一次查询 join 项目名，不做 N+1
    draft_query = (
        select(ConversationDraft, Project.name)
        .outerjoin(
            Project,
            and_(
                Project.id == ConversationDraft.project_id,
                Project.firm_id == ConversationDraft.firm_id,
            ),
        )
        .where(
            ConversationDraft.user_id == user.id,
            ConversationDraft.status == "draft",
            ConversationDraft.pending_question.is_not(None),
        )
    )
    if user.firm_id is not None:
        draft_query = draft_query.where(ConversationDraft.firm_id == user.firm_id)
    for draft, project_name in db.execute(draft_query).all():
        questions, purpose, pending_created = normalize_pending(draft.pending_question)
        if not questions:
            continue
        raw_pending = draft.pending_question if isinstance(draft.pending_question, dict) else {}
        # 草稿回答 ask_user 需要 question_id（即 pending_question.id / question_id），供桌面端快捷回答直接提交
        question_id = str(raw_pending.get("id") or raw_pending.get("question_id") or "")
        fallback = getattr(draft, "updated_at", None) or getattr(draft, "created_at", None)
        entries.append({
            "kind": "draft",
            "target_id": draft.id,
            "title": _draft_title(draft, project_name),
            "questions": questions,
            "question_id": question_id,
            "purpose": purpose,
            "created_at": _created_text(pending_created, fallback),
            "status_label": DRAFT_STATUS_LABELS.get(draft.status or "", "待确认"),
            "_sort": _sort_time(pending_created or fallback),
        })

    # 目标：一次查询 join 项目，按 project.owner_id 与同企业过滤
    goal_query = (
        select(Goal, Project.name)
        .join(
            Project,
            and_(
                Project.id == Goal.project_id,
                Project.firm_id == Goal.firm_id,
            ),
        )
        .where(
            Project.owner_id == user.id,
            Goal.pending_question.is_not(None),
            Goal.archived_at.is_(None),
            Goal.state.notin_(TERMINAL_GOAL_STATES),
        )
    )
    if user.firm_id is not None:
        goal_query = goal_query.where(Goal.firm_id == user.firm_id)
    for goal, project_name in db.execute(goal_query).all():
        questions, purpose, pending_created = normalize_pending(goal.pending_question)
        if not questions:
            continue
        raw_pending = goal.pending_question if isinstance(goal.pending_question, dict) else {}
        fallback = getattr(goal, "updated_at", None) or getattr(goal, "created_at", None)
        entries.append({
            "kind": "goal",
            "target_id": goal.id,
            "title": _goal_title(goal, project_name),
            "questions": questions,
            "question_id": str(raw_pending.get("id") or raw_pending.get("question_id") or ""),
            "purpose": purpose,
            "created_at": _created_text(pending_created, fallback),
            "status_label": (goal.state or "").strip() or None,
            "_sort": _sort_time(pending_created or fallback),
        })

    entries.sort(key=lambda item: (-item["_sort"], item["kind"], -item["target_id"]))
    total = len(entries)
    items = []
    for entry in entries[:size]:
        item = dict(entry)
        item.pop("_sort", None)
        items.append(item)
    return {"items": items, "total": total}


def pending_questions(db: Session, user: User, *, limit: int = MAX_ITEMS) -> dict:
    """API 入口：返回当前用户的待回答问题列表与总数。"""
    return collect_pending_questions(db, user, limit=limit)
