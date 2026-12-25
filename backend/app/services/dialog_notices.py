"""对话异常（输出截断 / 上下文超限 / 工具轮次上限）的用户通知。

三类异常来自目标协调者、模型训练专家与草稿三条对话链路；统一在这里判定错误类型、
组装用户可执行的建议并写入站内通知（顶栏铃铛）。通知与业务事务同事务
（``user_notifications.emit`` 不 commit），任何通知异常只记日志，绝不影响对话主流程。
"""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.providers.llm import CONTEXT_LENGTH_HINTS
from app.services import user_notifications

log = logging.getLogger("orbit")

KIND_TRUNCATED = "dialog_truncated"
KIND_CONTEXT_LIMIT = "dialog_context_limit"
KIND_TOOL_ROUNDS = "dialog_tool_rounds"
KIND_DEGRADED = "dialog_degraded_after_compaction"

KINDS = (KIND_TRUNCATED, KIND_CONTEXT_LIMIT, KIND_TOOL_ROUNDS, KIND_DEGRADED)
# 同类异常同一目标 30 分钟内不重复提醒
COOLDOWN_SECONDS = 1800

_TITLES = {
    KIND_TRUNCATED: "回复被截断（达到输出上限）",
    KIND_CONTEXT_LIMIT: "上下文超限，已自动压缩/请精简对话",
    KIND_TOOL_ROUNDS: "工具轮次达到上限",
    KIND_DEGRADED: "压缩后连续多轮没有正文回复",
}

_ISSUE_LABELS = {
    KIND_TRUNCATED: "输出被截断（finish_reason=length，已达输出上限）",
    KIND_CONTEXT_LIMIT: "上下文超限",
    KIND_TOOL_ROUNDS: "工具调用达到轮次上限",
    KIND_DEGRADED: "压缩后连续多轮没有正文回复",
}

_ACTIONS = {
    KIND_TRUNCATED: "可在「个人 Agent 设置 → 高级调用参数」调大 max_output_tokens 后重试。",
    KIND_CONTEXT_LIMIT: "可压缩对话历史、调大上下文窗口或精简消息后重试。",
    KIND_TOOL_ROUNDS: (
        "可在「个人 Agent 设置 → 高级调用参数 → 工具调用轮次上限」调大轮次上限"
        "（设为 0 表示不限制）后重试。"
    ),
    KIND_DEGRADED: (
        "平台已自动重跑一次对话压缩恢复上下文；若仍未恢复，"
        "可在对话框点击「立即压缩」手动重建摘要，或把关键背景直接发给协调者。"
    ),
}

_CHAIN_NAMES = {
    "coordinator": "目标协调者对话",
    "director": "模型训练专家对话",
    "draft": "草稿对话",
}


def classify_dialog_error(text) -> str | None:
    """按错误文案判定对话异常类型；普通报错返回 None（不刷通知）。

    - 工具轮次上限：调用链抛出的「已达到工具调用轮次上限」
    - 输出截断：provider 对 ``finish_reason=length`` 的空回复错误
    - 上下文超限：本地硬校验文案或上游 OpenAI 兼容网关的上下文超限报错
    """
    raw = "" if text is None else str(text)
    if not raw.strip():
        return None
    if "工具调用轮次上限" in raw:
        return KIND_TOOL_ROUNDS
    low = raw.lower()
    if "finish_reason=length" in low or "输出被截断" in raw or "max_tokens 上限" in raw:
        return KIND_TRUNCATED
    if "上下文" in raw and any(hint in raw for hint in ("超出", "超限", "过长", "超窗")):
        return KIND_CONTEXT_LIMIT
    if any(hint in low for hint in CONTEXT_LENGTH_HINTS):
        return KIND_CONTEXT_LIMIT
    return None


def _body(kind: str, chain: str, detail: str) -> str:
    chain_name = _CHAIN_NAMES.get(str(chain or ""), "对话")
    parts = [f"{chain_name}出现{_ISSUE_LABELS[kind]}。"]
    text = str(detail or "").strip()
    if text:
        parts.append(f"错误摘要：{text[:200]}")
    parts.append(_ACTIONS[kind])
    return "\n".join(parts)


def notify_degradation(
    db: Session,
    *,
    goal=None,
    user_id: int | None = None,
    firm_id: int | None = None,
) -> int | None:
    """压缩后退化通知（不 commit）：连续多轮没有正文时提醒属主，按 kind + 目标去重。"""
    return notify_dialog_issue(
        db, kind=KIND_DEGRADED,
        goal=goal, user_id=user_id, firm_id=firm_id,
        detail="压缩后连续多轮只调用工具、没有输出正文。",
    )


def notify_dialog_issue(
    db: Session,
    *,
    kind: str,
    chain: str = "",
    goal=None,
    project=None,
    user_id: int | None = None,
    firm_id: int | None = None,
    detail: str = "",
) -> int | None:
    """写入一条对话异常通知（不 commit）；收件人为对话属主，按 ``kind + 目标`` 去重。

    协调者对话优先指向目标（收件人 = 目标所属项目属主），专家 / 草稿对话指向项目；
    尚未绑定项目的草稿直接发给草稿属主。任一目标都不存在时返回 None。
    """
    if kind not in _TITLES:
        return None
    body = _body(kind, chain, detail)
    kwargs = dict(
        kind=kind,
        title=_TITLES[kind],
        body=body,
        severity="warning",
        cooldown_seconds=COOLDOWN_SECONDS,
    )
    if goal is not None:
        return user_notifications.emit_to_goal(
            db, goal,
            link_path=f"/goals/{goal.id}",
            dedupe_key=f"{kind}:goal:{goal.id}",
            **kwargs,
        )
    if project is not None:
        return user_notifications.emit_to_project(
            db, project,
            link_path=f"/projects/{project.id}",
            dedupe_key=f"{kind}:project:{project.id}",
            **kwargs,
        )
    if user_id and firm_id:
        return user_notifications.emit(
            db, firm_id=firm_id, user_id=user_id,
            target_type="chat",
            link_path="",
            dedupe_key=f"{kind}:user:{user_id}",
            **kwargs,
        )
    return None
