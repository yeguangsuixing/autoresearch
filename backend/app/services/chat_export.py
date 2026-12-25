"""对话导出为 Markdown：目标协调者对话与项目研究总监对话。

导出内容包括标题、元信息、待回答问题（协调者）与按时间正序排列的消息。
消息保留原始 Markdown 正文；思考过程放入可折叠的 ``<details>`` 块；
工具调用展示名称、目的、参数摘要（≤300 字符）与输出摘要（≤500 字符，超出标注截断）。
"""

from __future__ import annotations

import json
import re
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import local_str, to_local, utcnow
from app.models import Goal, GoalChatMessage, ProjectDirectorMessage, User
from app.services import goals as goal_svc
from app.services import projects as proj_svc

SUPPORTED_FORMATS = ("markdown",)
PARAM_LIMIT = 300
OUTPUT_LIMIT = 500

SELFCHECK_PREFIX = "【平台自检】"
PLATFORM_EVENT_PREFIXES = ("【平台事件", "【子 Agent 完成】")

# 与前端 toolLabels.ts 保持一致的工具中文名
TOOL_LABELS = {
    "start_experiment": "立即派发实验",
    "stop_experiment": "停止实验",
    "freeze_slot": "冻结槽位",
    "release_slot": "解冻槽位",
    "get_experiments": "查询实验",
    "get_agent_messages": "查看 Agent 消息",
    "read_guidance": "读取方向指导",
    "write_guidance": "更新方向指导",
    "read_plan": "读取本目标计划",
    "write_plan": "更新研究计划",
    "read_strategy": "读取研究战略",
    "write_strategy": "写入研究战略",
    "spawn_subagent": "派发子 Agent",
    "get_subagent": "查看子 Agent",
    "list_subagents": "列出子 Agent",
    "stop_subagent": "停止子 Agent",
    "read_project_config": "读取项目档案",
    "update_project_config": "修改项目档案",
    "list_data_breeding": "查看数据繁衍",
    "start_data_breeding": "启动数据繁衍",
    "cancel_data_breeding": "取消数据繁衍",
    "list_goals": "列出研究目标",
    "get_goal_experiments": "查询目标实验",
    "list_files": "列出文件",
    "read_file": "读取文件",
    "search_files": "搜索文件",
    "write_file": "写入文件",
    "edit_file": "编辑文件",
    "run_bash": "执行命令",
    "validate_training_contract": "校验训练契约",
    "write_training_contract_file": "写入契约文件",
    "ask_user": "询问用户",
    "read_profile": "读取项目档案",
    "delete_test_set": "删除测试集",
    "read_training_env": "读取运行环境",
    "list_training_envs": "列出运行环境",
    "bind_training_env": "绑定运行环境",
    "configure_training_env": "配置运行环境",
}

ROLE_LABELS = {
    "user": "用户",
    "developer": "开发者反馈",
    "system": "系统",
    "tool": "工具",
}


def _check_format(export_format: str | None) -> str:
    value = (export_format or "markdown").strip().lower()
    if value not in SUPPORTED_FORMATS:
        raise HTTPException(status_code=422, detail=f"暂不支持导出格式：{export_format}（仅支持 markdown）")
    return value


def _one_line(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _minute(value: str | None) -> str:
    text = (value or "").strip()
    if not text:
        return "时间未知"
    return text[:16]


def _message_dict(row: Any) -> dict:
    segments = row.segments if isinstance(row.segments, list) else []
    return {
        "role": row.role or "",
        "content": row.content or "",
        "reasoning": row.reasoning or "",
        "tools": row.tools if isinstance(row.tools, list) else [],
        "segments": [dict(s) for s in segments if isinstance(s, dict)],
        "created_at": local_str(row.created_at) or "",
    }


def _segments_text(segments: list, kind: str) -> str:
    parts = [str(s.get("text") or "") for s in segments if isinstance(s, dict) and s.get("type") == kind]
    return "".join(parts)


def _role_label(role: str, content: str, *, assistant_label: str) -> str:
    text = (content or "").lstrip()
    if text.startswith(SELFCHECK_PREFIX):
        return "平台自检"
    if any(text.startswith(prefix) for prefix in PLATFORM_EVENT_PREFIXES):
        return "平台事件"
    if role == "assistant":
        return assistant_label
    if role in ROLE_LABELS:
        return ROLE_LABELS[role]
    return role or "未知角色"


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "…（已截断）"


def _code_fence(text: str) -> str:
    longest = max((len(m.group(0)) for m in re.finditer(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def _inline_code(text: str) -> str:
    longest = max((len(m.group(0)) for m in re.finditer(r"`+", text)), default=0)
    ticks = "`" * (longest + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{ticks}{pad}{text}{pad}{ticks}"


def _details_block(reasoning: str) -> str:
    safe = reasoning.replace("</details", "&lt;/details").replace("</summary", "&lt;/summary")
    return f"<details>\n<summary>思考过程</summary>\n\n{safe}\n\n</details>"


def _extract_tools(msg: dict) -> list[dict]:
    tools = [t for t in (msg.get("tools") or []) if isinstance(t, dict)]
    if tools:
        return tools
    segments = msg.get("segments") or []
    return [s for s in segments if isinstance(s, dict) and s.get("type") == "tool"]


def _tool_name(tool: dict) -> str:
    fn = tool.get("function") if isinstance(tool.get("function"), dict) else {}
    return str(tool.get("name") or fn.get("name") or tool.get("tool") or "").strip()


def _tool_args(tool: dict) -> Any:
    raw = tool.get("args")
    if raw is None:
        raw = tool.get("arguments")
    if raw is None:
        fn = tool.get("function") if isinstance(tool.get("function"), dict) else {}
        raw = fn.get("arguments")
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return raw
    return raw if raw is not None else {}


def _tool_args_text(tool: dict) -> str:
    args = _tool_args(tool)
    if args in (None, "", {}, []):
        return "（无）"
    if isinstance(args, str):
        text = args
    else:
        try:
            text = json.dumps(args, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError):
            text = str(args)
    return _truncate(re.sub(r"\s+", " ", text).strip(), PARAM_LIMIT)


def _tool_output_text(tool: dict) -> str:
    raw = tool.get("output")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raw = tool.get("result")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raw = tool.get("summary")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return "（无输出）"
    if not isinstance(raw, str):
        try:
            raw = json.dumps(raw, ensure_ascii=False)
        except (TypeError, ValueError):
            raw = str(raw)
    return _truncate(raw, OUTPUT_LIMIT)


def _render_tool(tool: dict, index: int) -> str:
    name = _tool_name(tool)
    label = str(tool.get("label") or "").strip() or TOOL_LABELS.get(name) or name or "工具调用"
    if name and name != label:
        title = f"{label}（{name}）"
    else:
        title = label
    ok = tool.get("ok")
    status = "成功" if ok is True else ("失败" if ok is False else "未完成")
    args = _tool_args(tool)
    purpose = str(tool.get("purpose") or "").strip()
    if not purpose and isinstance(args, dict):
        purpose = str(args.get("purpose") or args.get("description") or args.get("reason") or "").strip()
    args_text = _tool_args_text(tool)
    output = _tool_output_text(tool)
    fence = _code_fence(output)
    lines = [f"#### 工具调用 {index}：{title}（{status}）", ""]
    if purpose:
        lines.append(f"- 目的：{_one_line(purpose)}")
    lines.append(f"- 参数：{_inline_code(args_text)}")
    lines.append("- 输出：")
    lines.append("")
    lines.append(f"{fence}text")
    lines.append(output)
    lines.append(fence)
    lines.append("")
    return "\n".join(lines)


def _render_message(msg: dict, index: int, *, assistant_label: str) -> str:
    role = str(msg.get("role") or "")
    content = str(msg.get("content") or "")
    segments = msg.get("segments") or []
    if not content.strip():
        content = _segments_text(segments, "text")
    body = content if content.strip() else "（无正文）"
    reasoning = str(msg.get("reasoning") or "")
    if not reasoning.strip():
        reasoning = _segments_text(segments, "reasoning")
    label = _role_label(role, content, assistant_label=assistant_label)
    created = _minute(str(msg.get("created_at") or ""))
    parts = [f"### {index}. {label} · {created}", ""]
    if reasoning.strip():
        parts.append(_details_block(reasoning))
        parts.append("")
    parts.append(body.rstrip())
    parts.append("")
    tools = _extract_tools(msg)
    if tools:
        parts.append("")
        parts.extend(_render_tool(tool, i) for i, tool in enumerate(tools, 1))
    return "\n".join(parts).rstrip()


def _pending_options(item: dict) -> list[str]:
    out: list[str] = []
    raw = item.get("options")
    if not isinstance(raw, list):
        return out
    for opt in raw:
        if isinstance(opt, str):
            text = opt.strip()
            if text:
                out.append(text)
            continue
        if not isinstance(opt, dict):
            continue
        label = ""
        for key in ("label", "text", "value", "name", "title"):
            value = opt.get(key)
            if isinstance(value, str) and value.strip():
                label = value.strip()
                break
        if not label:
            continue
        desc = str(opt.get("description") or "").strip()
        out.append(f"{label}（{desc}）" if desc else label)
    return out


def _pending_section(pending: Any) -> str:
    if not isinstance(pending, dict) or pending.get("skipped"):
        return ""
    raw = pending.get("questions")
    if not isinstance(raw, list) or not raw:
        if pending.get("question"):
            raw = [{"question": pending.get("question"), "options": pending.get("options")}]
        else:
            raw = []
    questions: list[dict] = []
    for item in raw:
        if isinstance(item, str):
            text = item.strip()
            options: list[str] = []
        elif isinstance(item, dict):
            text = str(item.get("question") or item.get("text") or "").strip()
            options = _pending_options(item)
        else:
            continue
        if text:
            questions.append({"text": text, "options": options})
    if not questions:
        return ""
    lines = ["## 待回答问题", ""]
    purpose = str(pending.get("purpose") or "").strip()
    created = pending.get("created_at")
    created_text = local_str(created) if hasattr(created, "year") else str(created or "")
    if purpose:
        lines.append(f"- 提问目的：{_one_line(purpose)}")
    if created_text.strip():
        lines.append(f"- 提问时间：{_minute(created_text)}")
    if purpose or created_text.strip():
        lines.append("")
    for i, q in enumerate(questions, 1):
        lines.append(f"{i}. {q['text']}")
        for opt in q["options"]:
            lines.append(f"   - {opt}")
    lines.append("")
    return "\n".join(lines)


def _render_document(
    title: str, meta_lines: list[str], pending_section: str,
    messages: list[dict], *, assistant_label: str,
) -> str:
    lines = [title, ""]
    lines.extend(meta_lines)
    lines.append("")
    if pending_section:
        lines.append(pending_section.rstrip())
        lines.append("")
    lines.append("## 消息")
    lines.append("")
    if not messages:
        lines.append("暂无消息。")
    else:
        blocks = [
            _render_message(msg, i, assistant_label=assistant_label)
            for i, msg in enumerate(messages, 1)
        ]
        lines.append("\n\n---\n\n".join(blocks))
    return "\n".join(lines).rstrip() + "\n"


def _export_result(filename: str, content: str, message_count: int) -> dict:
    return {
        "filename": filename,
        "content": content,
        "format": "markdown",
        "message_count": message_count,
    }


def export_coordinator_chat(
    db: Session, user: User, goal_id: int, *, export_format: str | None = "markdown",
) -> dict:
    """导出目标协调者对话为 Markdown；仅项目所有者可导出。"""
    fmt = _check_format(export_format)
    goal: Goal = goal_svc.get_owned_goal(db, user, goal_id)
    project = goal.project
    rows = db.scalars(
        select(GoalChatMessage)
        .where(GoalChatMessage.goal_id == goal.id)
        .order_by(GoalChatMessage.created_at, GoalChatMessage.id)
    ).all()
    messages = [_message_dict(r) for r in rows]
    now = to_local(utcnow())
    stamp = now.strftime("%Y%m%d-%H%M")
    export_time = now.strftime("%Y-%m-%d %H:%M")
    goal_name = _one_line(goal.name) or f"目标 #{goal.id}"
    project_name = _one_line(project.name if project is not None else "")
    title = f"# 目标对话导出 · {goal_name}（{project_name}）" if project_name else f"# 目标对话导出 · {goal_name}"
    meta = [
        f"- 导出时间：{export_time}",
        f"- 消息总数：{len(messages)}",
        f"- 目标状态：{_one_line(goal.state) or '未知'}",
    ]
    if project_name:
        meta.append(f"- 所属项目：{project_name}")
    content = _render_document(
        title, meta, _pending_section(goal.pending_question), messages, assistant_label="协调者",
    )
    filename = f"goal-{goal.id}-chat-{stamp}.md"
    return {**_export_result(filename, content, len(messages)), "format": fmt}


def export_director_chat(
    db: Session, user: User, project_id: int, *, export_format: str | None = "markdown",
) -> dict:
    """导出项目研究总监（模型训练专家）对话为 Markdown；仅项目所有者可导出。"""
    fmt = _check_format(export_format)
    project = proj_svc.get_owned_project(db, user, project_id)
    rows = db.scalars(
        select(ProjectDirectorMessage)
        .where(ProjectDirectorMessage.project_id == project.id)
        .order_by(ProjectDirectorMessage.created_at, ProjectDirectorMessage.id)
    ).all()
    messages = [_message_dict(r) for r in rows]
    now = to_local(utcnow())
    stamp = now.strftime("%Y%m%d-%H%M")
    export_time = now.strftime("%Y-%m-%d %H:%M")
    project_name = _one_line(project.name) or f"项目 #{project.id}"
    title = f"# 研究总监对话导出 · {project_name}"
    meta = [
        f"- 导出时间：{export_time}",
        f"- 消息总数：{len(messages)}",
        f"- 所属项目：{project_name}",
    ]
    content = _render_document(
        title, meta, "", messages, assistant_label="研究总监",
    )
    filename = f"project-{project.id}-director-chat-{stamp}.md"
    return {**_export_result(filename, content, len(messages)), "format": fmt}
