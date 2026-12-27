"""目标待办清单与定时消息工具。"""
import json

from sqlalchemy import func, select

from app.db.base import local_str
from app.models import CoordinatorTodo
from app.services import goals, scheduled_messages


def _todo_dto(todo: CoordinatorTodo) -> dict:
    return {
        "id": todo.id,
        "content": todo.content,
        "status": todo.status,
        "created_at": local_str(todo.created_at) or "",
        "updated_at": local_str(todo.updated_at) or "",
    }


def _todos_overview(db, goal) -> dict:
    """本目标全部待办（按 sort_id、id 排序）及计数。"""
    todos = db.scalars(
        select(CoordinatorTodo)
        .where(CoordinatorTodo.goal_id == goal.id)
        .order_by(CoordinatorTodo.sort_id, CoordinatorTodo.id)
    ).all()
    dtos = [_todo_dto(t) for t in todos]
    return {
        "todos": dtos,
        "pending_count": sum(1 for t in todos if t.status == "pending"),
        "done_count": sum(1 for t in todos if t.status == "done"),
    }


SCHEDULE_MIN_SECONDS = 30
SCHEDULE_MAX_SECONDS = 604800
SCHEDULE_MESSAGE_MAX_CHARS = 2000


def _schedule_message(db, goal, args):
    """协调者给自己设的定时提醒：只登记不等待，到点由后台任务投递回本目标协调者对话。"""
    if goal.state != "研究中":
        raise ValueError(f"目标当前状态为 {goal.state}，只有「研究中」的目标可以设置定时消息")
    delay = args.get("delay_seconds")
    if type(delay) is not int or not SCHEDULE_MIN_SECONDS <= delay <= SCHEDULE_MAX_SECONDS:
        raise ValueError("delay_seconds 须为 30 至 604800 之间的整数秒")
    message = args.get("message")
    if not isinstance(message, str) or not 0 < len(message.strip()) <= SCHEDULE_MESSAGE_MAX_CHARS:
        raise ValueError("message 须为 1 至 2000 字的提醒内容")
    row = scheduled_messages.schedule(db, goal, message.strip(), delay)
    db.commit()
    due_at = local_str(row.due_at) or ""
    minutes = max(1, int(round(delay / 60)))
    return (
        True,
        f"已设置定时消息：{due_at}（约 {minutes} 分钟后），编号 #{row.id}；可用 cancel_scheduled_message 取消",
        json.dumps({"id": row.id, "due_at": due_at, "delay_seconds": delay}, ensure_ascii=False),
    )


def _list_scheduled_messages(db, goal_id, args):
    include_done = args.get("include_done")
    if include_done is None:
        include_done = False
    if not isinstance(include_done, bool):
        raise ValueError("include_done 必须是布尔值")
    data = scheduled_messages.list_messages(db, goal_id, include_done)
    db.commit()
    return True, "定时消息列表", json.dumps(data, ensure_ascii=False)


def _cancel_scheduled_message(db, goal_id, args):
    message_id = args.get("message_id")
    if type(message_id) is not int or message_id < 1:
        raise ValueError("message_id 必须为正整数")
    row = scheduled_messages.cancel(db, goal_id, message_id)
    db.commit()
    due_at = local_str(row.due_at) or ""
    return True, f"已取消定时消息 #{row.id}（原定 {due_at}）", ""


TODO_MAX_CHARS = 2000


def _record_todo_event(db, goal, action, summary, detail):
    from app.services import ops as ops_svc

    ops_svc.record_event(
        db, category="chat", action=action, status="ok", actor="coordinator",
        firm_id=goal.firm_id, project_id=goal.project_id, goal_id=goal.id,
        summary=summary, detail=detail,
    )


def _add_todo(db, user, goal_id, args):
    """向目标待办清单添加一条待办（goal 级共享，跨会话可见）。"""
    db.expire_all()
    goal = goals.get_owned_goal(db, user, goal_id)
    content = args.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("content 不能为空：请用一句话简明描述要做什么")
    content = content.strip()[:TODO_MAX_CHARS]
    max_sort = db.scalar(
        select(func.max(CoordinatorTodo.sort_id)).where(CoordinatorTodo.goal_id == goal.id)
    )
    todo = CoordinatorTodo(
        firm_id=goal.firm_id,
        goal_id=goal.id,
        user_id=user.id,
        content=content,
        status="pending",
        sort_id=(max_sort or 0) + 1,
    )
    db.add(todo)
    db.flush()
    total_pending = db.scalar(
        select(func.count()).select_from(CoordinatorTodo).where(
            CoordinatorTodo.goal_id == goal.id, CoordinatorTodo.status == "pending"
        )
    ) or 0
    _record_todo_event(
        db, goal, "coordinator.todo.add",
        f"协调者添加待办：{content[:120]}",
        {"goal_id": goal.id, "todo_id": todo.id, "content": content[:200]},
    )
    db.commit()
    return (
        True,
        f"已添加待办 #{todo.id}（当前待完成 {total_pending} 条）",
        json.dumps({"ok": True, "todo": _todo_dto(todo), "total_pending": int(total_pending)}, ensure_ascii=False),
    )


def _update_todo(db, user, goal_id, args):
    """更新待办状态/内容：todo_id 必须存在于本目标，否则报错（跨目标 todo_id 一律拒绝）。"""
    db.expire_all()
    goal = goals.get_owned_goal(db, user, goal_id)
    todo_id = args.get("todo_id")
    if type(todo_id) is not int or todo_id < 1:
        raise ValueError("todo_id 必须为正整数")
    todo = db.scalar(
        select(CoordinatorTodo).where(
            CoordinatorTodo.id == todo_id, CoordinatorTodo.goal_id == goal.id
        )
    )
    if todo is None:
        raise ValueError(f"待办不存在：本目标清单中没有 #{todo_id}")
    status = args.get("status")
    content = args.get("content")
    if status is None and content is None:
        raise ValueError("status 与 content 至少提供一个")
    if status is not None and status not in ("pending", "done", "cancelled"):
        raise ValueError("status 只能是 pending、done 或 cancelled")
    updates = []
    if status is not None:
        todo.status = status
        updates.append(f"状态改为 {status}")
    if content is not None:
        if not content.strip():
            raise ValueError("content 不能为空：如需移除待办请改用 cancelled 状态")
        todo.content = content.strip()[:TODO_MAX_CHARS]
        updates.append("内容已改写")
    _record_todo_event(
        db, goal, "coordinator.todo.update",
        f"协调者更新待办 #{todo.id}：{'、'.join(updates) or '无变更'}",
        {"goal_id": goal.id, "todo_id": todo.id, "status": todo.status},
    )
    db.commit()
    return (
        True,
        f"已更新待办 #{todo.id}：{'、'.join(updates) or '无变更'}",
        json.dumps({"ok": True, "todo": _todo_dto(todo)}, ensure_ascii=False),
    )
