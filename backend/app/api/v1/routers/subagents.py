"""目标子 Agent（/goals/{goal_id}/subagent*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    User,
)
from app.services import subagents as subagent_svc

router = APIRouter()


class SubagentSettingsBody(BaseModel):
    max_parallel: int | None = None


# ---------- goals & research ----------


@router.get("/goals/{goal_id}/subagent-settings")
def get_subagent_settings(goal_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """读取目标子 Agent 并发上限（生效值）与当前活跃子 Agent 数。"""
    return subagent_svc.settings_for_goal(db, user, goal_id)


@router.put("/goals/{goal_id}/subagent-settings")
def put_subagent_settings(goal_id: int, body: SubagentSettingsBody, user: User = Depends(get_current_user),
                          db: Session = Depends(get_db)):
    """设置目标子 Agent 并发上限：1–10 或 null（使用默认 3）。"""
    if "max_parallel" not in body.model_fields_set:
        raise HTTPException(status_code=422, detail="请提供 max_parallel（1 至 10 的整数或 null）")
    return subagent_svc.set_settings(db, user, goal_id, body.max_parallel)


@router.get("/goals/{goal_id}/subagents")
def list_goal_subagents(goal_id: int, limit: int = 50, user: User = Depends(get_current_user),
                        db: Session = Depends(get_db)):
    """列出目标的子 Agent（创建倒序）。"""
    return subagent_svc.list_for_goal(db, user, goal_id, limit)


@router.get("/goals/{goal_id}/subagents/{subagent_id}")
def get_goal_subagent(goal_id: int, subagent_id: int, user: User = Depends(get_current_user),
                      db: Session = Depends(get_db)):
    """子 Agent 详情（状态、摘要、错误、事件计数与最近事件时间）。"""
    return subagent_svc.detail_for_goal(db, user, goal_id, subagent_id)


@router.get("/goals/{goal_id}/subagents/{subagent_id}/events")
def get_goal_subagent_events(goal_id: int, subagent_id: int, after_seq: int = 0,
                             user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """增量查询子 Agent 事件（前端轮询用）。"""
    return subagent_svc.events_for_goal(db, user, goal_id, subagent_id, after_seq=after_seq)


@router.get("/goals/{goal_id}/subagents/{subagent_id}/export")
def export_goal_subagent(goal_id: int, subagent_id: int, format: str = "markdown",
                         user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """导出子 Agent 会话为 Markdown（权限口径与子 Agent 详情/事件接口一致）。"""
    from app.services import chat_export

    return chat_export.export_subagent_markdown(
        db, user, goal_id, subagent_id, export_format=format,
    )


@router.post("/goals/{goal_id}/subagents/{subagent_id}/stop")
def stop_goal_subagent(goal_id: int, subagent_id: int, user: User = Depends(get_current_user),
                       db: Session = Depends(get_db)):
    """单独停止子 Agent；已结束的幂等返回。停止后不会再写完成通知。"""
    return subagent_svc.stop_for_goal(db, user, goal_id, subagent_id)


@router.get("/goals/{goal_id}/subagents/{subagent_id}/llm-requests")
def get_goal_subagent_llm_requests(goal_id: int, subagent_id: int, message_id: int | None = None,
                                   latest: int = 0, kind: str | None = None,
                                   user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """查询子 Agent 的 LLM 请求日志（提示词出处、请求体、响应、重试与耗时）。

    权限口径与 /events、/export 一致（他人或不存在返回 404）。
    - kind 指定时按类型返回该子 Agent 全部日志；
    - message_id 指定时（子 Agent 事件 seq）：每轮请求归属到本轮首个输出事件（reasoning /
      text / tool_call）的 seq；其他事件回退到包含它的轮次（不大于该 seq 的最近请求目标，
      早于全部目标时取最早一轮）；
    - 否则（latest / 默认）返回最后一轮（round_no 最大）的日志。
    子 Agent 的任务由协调者派发（seq=1 的 user 事件），对话框没有用户输入消息，因此不提供编辑重发。
    """
    return subagent_svc.llm_requests_for_goal(
        db, user, goal_id, subagent_id, message_id=message_id, latest=latest, kind=kind,
    )
