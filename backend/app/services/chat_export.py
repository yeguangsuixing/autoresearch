"""对话导出为 Markdown：目标协调者对话与项目模型训练专家对话。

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
from app.models import Experiment, Goal, GoalChatMessage, ProjectDirectorMessage, User
from app.services import experiment_trace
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
    "feedback": "反馈",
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
    item = {
        "role": row.role or "",
        "content": row.content or "",
        "reasoning": row.reasoning or "",
        "tools": row.tools if isinstance(row.tools, list) else [],
        "segments": [dict(s) for s in segments if isinstance(s, dict)],
        "created_at": local_str(row.created_at) or "",
    }
    atts = getattr(row, "attachments", None)
    if atts:
        item["attachments"] = [dict(a) for a in atts if isinstance(a, dict)]
    return item


def _attachments_note(attachments: Any) -> str:
    """导出时列出附件文件名：[附件：a.png（图片）、notes.md（文本）]。"""
    if not isinstance(attachments, list) or not attachments:
        return ""
    labels: list[str] = []
    for item in attachments:
        if not isinstance(item, dict):
            continue
        name = _one_line(item.get("filename") or f"附件#{item.get('id')}")
        kind = str(item.get("kind") or "")
        suffix = "（图片）" if kind == "image" else ("（文本）" if kind == "text" else "")
        labels.append(name + suffix)
    if not labels:
        return ""
    return "附件：" + "、".join(labels)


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
    att_note = _attachments_note(msg.get("attachments"))
    if att_note:
        parts.append(att_note)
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
    session_id: int | None = None,
) -> dict:
    """导出目标协调者对话为 Markdown；仅项目所有者可导出。按会话导出（缺省为默认会话，含旧数据）。"""
    from app.services import coordinator as coord_svc

    fmt = _check_format(export_format)
    goal: Goal = goal_svc.get_owned_goal(db, user, goal_id)
    project = goal.project
    default = coord_svc.ensure_default_session(db, goal.id, goal.firm_id)
    db.commit()
    session = coord_svc.get_session_or_404(db, goal, session_id)
    is_default = session.id == default.id
    rows = db.scalars(
        select(GoalChatMessage)
        .where(*coord_svc.session_messages_where(goal.id, session.id, default.id))
        .order_by(GoalChatMessage.created_at, GoalChatMessage.id)
    ).all()
    messages = [_message_dict(r) for r in rows]
    now = to_local(utcnow())
    stamp = now.strftime("%Y%m%d-%H%M")
    export_time = now.strftime("%Y-%m-%d %H:%M")
    goal_name = _one_line(goal.name) or f"目标 #{goal.id}"
    project_name = _one_line(project.name if project is not None else "")
    session_title = _one_line(session.title or "")
    title = f"# 目标对话导出 · {goal_name}（{project_name}）" if project_name else f"# 目标对话导出 · {goal_name}"
    meta = [
        f"- 导出时间：{export_time}",
        f"- 消息总数：{len(messages)}",
        f"- 目标状态：{_one_line(goal.state) or '未知'}",
    ]
    if not is_default and session_title:
        meta.append(f"- 会话：{session_title}")
    if project_name:
        meta.append(f"- 所属项目：{project_name}")
    content = _render_document(
        title, meta, _pending_section(goal.pending_question) if is_default else "",
        messages, assistant_label="协调者",
    )
    filename = f"goal-{goal.id}-chat-{stamp}.md"
    return {**_export_result(filename, content, len(messages)), "format": fmt}


def export_director_chat(
    db: Session, user: User, project_id: int, *, export_format: str | None = "markdown",
) -> dict:
    """导出项目模型训练专家对话为 Markdown；仅项目所有者可导出。"""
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
    title = f"# 模型训练专家对话导出 · {project_name}"
    meta = [
        f"- 导出时间：{export_time}",
        f"- 消息总数：{len(messages)}",
        f"- 所属项目：{project_name}",
    ]
    content = _render_document(
        title, meta, "", messages, assistant_label="模型训练专家",
    )
    filename = f"project-{project.id}-director-chat-{stamp}.md"
    return {**_export_result(filename, content, len(messages)), "format": fmt}


# ---------- 实验工作区 Agent 执行记录导出 ----------

AGENT_ARG_LIMIT = 300
AGENT_OUTPUT_LIMIT = 500


def _quote_block(prefix: str, text: str) -> str:
    """引用块：首行带前缀，其余行以 ``> `` 续行以保留多行内容。"""
    rows = (text or "").splitlines() or [""]
    lines = [f"> {prefix}{rows[0]}".rstrip()]
    lines.extend(f"> {row}".rstrip() if row else ">" for row in rows[1:])
    return "\n".join(lines)


def _agent_args_text(ev: dict) -> str:
    args = ev.get("args")
    if not isinstance(args, dict):
        args = {}
    try:
        text = json.dumps(args, ensure_ascii=False, indent=2)
    except (TypeError, ValueError):
        text = str(args)
    return _truncate(text, AGENT_ARG_LIMIT)


def _agent_output_text(raw: Any) -> str:
    text = str(raw or "")
    if not text.strip():
        return "（无输出）"
    return _truncate(text, AGENT_OUTPUT_LIMIT)


def _render_agent_tool_call(ev: dict, result: dict | None) -> str:
    name = str(ev.get("name") or "").strip() or "（未知工具）"
    args_text = _agent_args_text(ev)
    fence = _code_fence(args_text)
    lines = [f"### 工具调用：{name}", ""]
    if result is None:
        lines.append("- 状态：未返回结果")
    else:
        lines.append(f"- 状态：{'成功' if bool(result.get('ok', False)) else '失败'}")
    lines.extend(["- 参数：", "", f"{fence}json", args_text, fence, ""])
    if result is not None:
        output = _agent_output_text(result.get("output"))
        ofence = _code_fence(output)
        label = "输出（失败）" if not bool(result.get("ok", False)) else "输出"
        lines.extend([f"- {label}：", "", f"{ofence}text", output, ofence, ""])
    return "\n".join(lines).rstrip()


def _render_agent_tool_result(ev: dict) -> str:
    name = str(ev.get("name") or "").strip() or "（未知工具）"
    ok = bool(ev.get("ok", False))
    output = _agent_output_text(ev.get("output"))
    fence = _code_fence(output)
    lines = [f"### 工具结果：{name}（{'成功' if ok else '失败'}）", ""]
    call_id = str(ev.get("call_id") or "").strip()
    if call_id:
        lines.append(f"- 调用 ID：{_inline_code(call_id)}")
    lines.extend(["- 输出：", "", f"{fence}text", output, fence])
    return "\n".join(lines)


COMPACTION_SUMMARY_LIMIT = 4000


def _compaction_summary_block(summary: Any) -> str:
    """压缩摘要的折叠块；为空时返回空串（不渲染空 details）。"""
    text = str(summary or "").strip()
    if not text:
        return ""
    text = _truncate(text, COMPACTION_SUMMARY_LIMIT)
    safe = text.replace("</details", "&lt;/details").replace("</summary", "&lt;/summary")
    return f"<details>\n<summary>压缩摘要</summary>\n\n{safe}\n\n</details>"


def _compaction_meta_line(meta: dict) -> str:
    parts: list[str] = []
    before = meta.get("before_tokens")
    after = meta.get("after_tokens")
    if before is not None:
        parts.append(f"压缩前 tokens：{before}")
    if after is not None:
        parts.append(f"压缩后 tokens：{after}")
    kept = meta.get("kept")
    if kept is not None:
        parts.append(f"保留条数：{kept}")
    return " · ".join(parts)


def _render_agent_event(ev: dict, result: dict | None = None) -> str:
    type_ = str(ev.get("type") or "")
    content = str(ev.get("content") or "")
    if type_ == "user":
        body = content.rstrip() or "（无正文）"
        att_note = _attachments_note(ev.get("attachments"))
        if att_note:
            return f"### 用户\n\n{body}\n\n{att_note}"
        return f"### 用户\n\n{body}"
    if type_ == "assistant":
        body = content.rstrip() or "（无正文）"
        return f"### 助手\n\n{body}"
    if type_ == "reasoning":
        if not content.strip():
            return ""
        return _details_block(content.rstrip())
    if type_ == "tool_call":
        return _render_agent_tool_call(ev, result)
    if type_ == "tool_result":
        return _render_agent_tool_result(ev)
    if type_ == "compaction":
        lines = [_quote_block("上下文压缩", "")]
        meta = ev.get("meta") if isinstance(ev.get("meta"), dict) else {}
        meta_line = _compaction_meta_line(meta)
        if meta_line:
            lines.append(f"> {meta_line}")
        if content.strip():
            lines.append(">")
            lines.append(_quote_block("", content.rstrip()))
        summary_block = _compaction_summary_block(meta.get("summary"))
        if summary_block:
            lines.append("")
            lines.append(summary_block)
        return "\n".join(lines)
    if type_ == "error":
        return _quote_block("错误：", content.strip() or "（未知错误）")
    if type_ == "status":
        return _quote_block("状态：", content.strip() or "（无说明）")
    body = content.strip() or "（无内容）"
    label = type_ or "事件"
    return f"### {label}\n\n{body}"


def render_agent_events(events: list[dict]) -> list[str]:
    """按 seq 顺序渲染事件块；tool_result 通过 call_id 挂到对应 tool_call 下，未匹配的单独展示。"""
    calls = {str(ev.get("call_id") or "") for ev in events if ev.get("type") == "tool_call"}
    calls.discard("")
    results_by_call: dict[str, dict] = {}
    for ev in events:
        if ev.get("type") != "tool_result":
            continue
        cid = str(ev.get("call_id") or "")
        if cid and cid in calls and cid not in results_by_call:
            results_by_call[cid] = ev
    blocks: list[str] = []
    for ev in events:
        type_ = str(ev.get("type") or "")
        if type_ == "tool_call":
            cid = str(ev.get("call_id") or "")
            block = _render_agent_event(ev, results_by_call.get(cid) if cid else None)
        elif type_ == "tool_result":
            cid = str(ev.get("call_id") or "")
            if cid and cid in results_by_call and results_by_call[cid] is ev:
                continue
            block = _render_agent_event(ev)
        else:
            block = _render_agent_event(ev)
        if block:
            blocks.append(block)
    return blocks


def export_experiment_agent_markdown(
    db: Session, goal: Goal, exp: Experiment, settings=None, *,
    export_format: str | None = "markdown",
) -> dict:
    """导出实验工作区 Agent 执行记录（trace）为 Markdown；权限由调用方校验。"""
    fmt = _check_format(export_format)
    trace = experiment_trace.trace_dto(db, goal, exp, settings)
    events = [ev for ev in (trace.get("events") or []) if isinstance(ev, dict)]
    now = to_local(utcnow())
    stamp = now.strftime("%Y%m%d-%H%M")
    export_time = now.strftime("%Y-%m-%d %H:%M")

    serial = getattr(exp, "serial", None)
    serial_text = str(serial) if serial is not None else str(trace.get("serial") or "?")
    goal_name = _one_line(goal.name) or f"目标 #{goal.id}"
    project = getattr(goal, "project", None)
    project_name = _one_line(project.name if project is not None else "")
    if project_name:
        title = f"# 实验 #{serial_text} · 工作区 Agent 执行记录 · {goal_name}（{project_name}）"
    else:
        title = f"# 实验 #{serial_text} · 工作区 Agent 执行记录 · {goal_name}"

    status = _one_line(trace.get("status")) or "unknown"
    model = _one_line(trace.get("model"))
    summary = str(trace.get("summary") or "").strip()
    error = str(trace.get("error") or "").strip()
    meta = [
        f"- 导出时间：{export_time}",
        f"- 状态：{status}",
        f"- 模型：{model or '未记录'}",
        f"- 开始时间：{_minute(trace.get('started_at'))}",
        f"- 结束时间：{_minute(trace.get('finished_at'))}",
        f"- 事件总数：{len(events)}",
    ]
    if summary:
        meta.append(f"- 摘要：{_one_line(summary)}")
    if error:
        meta.append(f"- 错误：{_one_line(error)}")

    lines = [title, ""]
    lines.extend(meta)
    lines.extend(["", "## 执行事件", ""])
    blocks = render_agent_events(events)
    if not blocks:
        lines.append("暂无执行记录。")
    else:
        lines.append("\n\n---\n\n".join(blocks))
    content = "\n".join(lines).rstrip() + "\n"
    filename = f"goal-{goal.id}-exp-{serial_text}-agent-{stamp}.md"
    return {**_export_result(filename, content, len(events)), "format": fmt}


# ---------- 协调者子 Agent 会话导出 ----------

SUBAGENT_MODE_LABELS = {
    "wait": "等待（wait）",
    "background": "后台（background）",
}


def _subagent_event_data(ev: dict) -> dict:
    data = ev.get("data")
    return data if isinstance(data, dict) else {}


def _subagent_call_id(data: dict) -> str:
    return str(data.get("id") or data.get("call_id") or "").strip()


def _subagent_args_text(data: dict) -> str:
    args = data.get("arguments")
    if args is None:
        args = data.get("args")
    if args is None:
        args = {}
    if isinstance(args, str):
        text = args
    else:
        try:
            text = json.dumps(args, ensure_ascii=False, indent=2)
        except (TypeError, ValueError):
            text = str(args)
    return _truncate(text, AGENT_ARG_LIMIT)


def _subagent_output_text(data: dict) -> str:
    raw = data.get("output")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raw = data.get("summary")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return "（无输出）"
    if not isinstance(raw, str):
        try:
            raw = json.dumps(raw, ensure_ascii=False)
        except (TypeError, ValueError):
            raw = str(raw)
    return _truncate(raw, AGENT_OUTPUT_LIMIT)


def _render_subagent_tool_call(data: dict, result: dict | None) -> str:
    if isinstance(result, dict) and isinstance(result.get("data"), dict):
        result = result["data"]
    name = str(data.get("name") or "").strip() or "（未知工具）"
    args_text = _subagent_args_text(data)
    fence = _code_fence(args_text)
    lines = [f"### 工具调用：{name}", ""]
    if result is None:
        lines.append("- 状态：未返回结果")
    else:
        lines.append(f"- 状态：{'成功' if bool(result.get('ok', False)) else '失败'}")
    lines.extend(["- 参数：", "", f"{fence}json", args_text, fence, ""])
    if result is not None:
        output = _subagent_output_text(result)
        ofence = _code_fence(output)
        label = "输出（失败）" if not bool(result.get("ok", False)) else "输出"
        lines.extend([f"- {label}：", "", f"{ofence}text", output, ofence, ""])
    return "\n".join(lines).rstrip()


def _render_subagent_tool_result(data: dict) -> str:
    name = str(data.get("name") or "").strip() or "（未知工具）"
    ok = bool(data.get("ok", False))
    output = _subagent_output_text(data)
    fence = _code_fence(output)
    lines = [f"### 工具结果：{name}", "", f"- 状态：{'成功' if ok else '失败'}"]
    call_id = _subagent_call_id(data)
    if call_id:
        lines.append(f"- 调用 ID：{_inline_code(call_id)}")
    lines.extend(["- 输出：", "", f"{fence}text", output, fence])
    return "\n".join(lines)


def _render_subagent_event(ev: dict, result: dict | None = None) -> str:
    type_ = str(ev.get("type") or "")
    data = _subagent_event_data(ev)
    if type_ == "user":
        body = str(data.get("content") or data.get("objective") or "").rstrip() or "（无正文）"
        return f"### 任务目标\n\n{body}"
    if type_ == "text":
        body = str(data.get("text") or data.get("content") or "").rstrip() or "（无正文）"
        return f"### 回复\n\n{body}"
    if type_ == "reasoning":
        text = str(data.get("text") or data.get("content") or "")
        if not text.strip():
            return ""
        return _details_block(text.rstrip())
    if type_ == "tool_call":
        return _render_subagent_tool_call(data, result)
    if type_ == "tool_result":
        return _render_subagent_tool_result(data)
    if type_ == "error":
        return _quote_block("错误：", str(data.get("error") or data.get("content") or "").strip() or "（未知错误）")
    if type_ == "status":
        status = str(data.get("status") or "").strip()
        reason = str(data.get("reason") or data.get("note") or "").strip()
        return _quote_block("状态：", f"{status} {reason}".strip() or "（无说明）")
    body = str(data.get("text") or data.get("content") or data.get("error") or "").strip() or "（无内容）"
    return f"### {type_ or '事件'}\n\n{body}"


def render_subagent_events(events: list[dict]) -> list[str]:
    """按 seq 顺序渲染子 Agent 事件块；tool_result 按相同调用 id/工具名挂到 tool_call 下，未匹配的单独展示。"""
    ordered = sorted(
        [ev for ev in events if isinstance(ev, dict)],
        key=lambda ev: int(ev.get("seq") or 0),
    )
    call_names: dict[str, str] = {}
    for ev in ordered:
        if ev.get("type") != "tool_call":
            continue
        data = _subagent_event_data(ev)
        cid = _subagent_call_id(data)
        if cid:
            call_names[cid] = str(data.get("name") or "").strip()
    results_by_call: dict[str, dict] = {}
    for ev in ordered:
        if ev.get("type") != "tool_result":
            continue
        data = _subagent_event_data(ev)
        cid = _subagent_call_id(data)
        if not cid or cid not in call_names or cid in results_by_call:
            continue
        call_name = call_names[cid]
        result_name = str(data.get("name") or "").strip()
        if call_name and result_name and call_name != result_name:
            continue
        results_by_call[cid] = ev
    blocks: list[str] = []
    for ev in ordered:
        type_ = str(ev.get("type") or "")
        if type_ == "tool_call":
            data = _subagent_event_data(ev)
            cid = _subagent_call_id(data)
            block = _render_subagent_event(ev, results_by_call.get(cid) if cid else None)
        elif type_ == "tool_result":
            data = _subagent_event_data(ev)
            cid = _subagent_call_id(data)
            if cid and results_by_call.get(cid) is ev:
                continue
            block = _render_subagent_event(ev)
        else:
            block = _render_subagent_event(ev)
        if block:
            blocks.append(block)
    return blocks


def export_subagent_markdown(
    db: Session, user: User, goal_id: int, subagent_id: int, *,
    export_format: str | None = "markdown",
) -> dict:
    """导出协调者子 Agent 会话为 Markdown；权限口径与详情/事件接口一致（仅项目所有者）。"""
    from app.services import subagents as subagent_svc

    fmt = _check_format(export_format)
    goal = goal_svc.get_owned_goal(db, user, goal_id)
    sess = subagent_svc._find_session(db, goal.id, subagent_id)
    dto = subagent_svc.session_dto(db, sess)
    raw_events = subagent_svc.load_events(subagent_svc.session_factory_from_db(db), sess.id)
    events = [ev for ev in raw_events if isinstance(ev, dict)]

    now = to_local(utcnow())
    stamp = now.strftime("%Y%m%d-%H%M")
    export_time = now.strftime("%Y-%m-%d %H:%M")

    objective = str(dto.get("objective") or "").strip()
    title_text = _one_line(dto.get("title"))
    if not title_text:
        title_text = _one_line(objective)[:40] or "未命名任务"
    goal_name = _one_line(goal.name) or f"目标 #{goal.id}"
    title = f"# 子 Agent #{sess.id} · {title_text} · {goal_name}"

    mode = str(dto.get("mode") or "wait").strip()
    mode_label = SUBAGENT_MODE_LABELS.get(mode, mode)
    status = _one_line(dto.get("status")) or "unknown"
    summary = str(dto.get("summary") or "").strip()
    error = str(dto.get("error") or "").strip()
    meta = [
        f"- 导出时间：{export_time}",
        f"- 模式：{mode_label}",
        f"- 状态：{status}",
        f"- 创建时间：{_minute(dto.get('created_at'))}",
        f"- 开始时间：{_minute(dto.get('started_at'))}",
        f"- 结束时间：{_minute(dto.get('finished_at'))}",
        f"- 事件总数：{len(events)}",
    ]
    if summary:
        meta.append(f"- 摘要：{_one_line(summary)}")
    if error:
        meta.append(f"- 错误：{_one_line(error)}")

    lines = [title, ""]
    lines.extend(meta)
    if objective:
        lines.extend(["", "## 任务目标", "", objective.rstrip()])
    lines.extend(["", "## 事件时间线", ""])
    blocks = render_subagent_events(events)
    if not blocks:
        lines.append("暂无事件记录。")
    else:
        lines.append("\n\n---\n\n".join(blocks))
    content = "\n".join(lines).rstrip() + "\n"
    filename = f"goal-{goal.id}-subagent-{sess.id}-{stamp}.md"
    return {**_export_result(filename, content, len(events)), "format": fmt}


# ---------- 项目草稿对话导出 ----------

DRAFT_KIND_LABELS = {
    "new": "新建项目",
    "modify": "修改项目",
}

DRAFT_STATUS_LABELS = {
    "draft": "草稿",
    "confirming": "确认中",
    "confirmed": "已确认",
}


def _draft_time_text(value: Any) -> str:
    """草稿消息里的 created_at 多数是本地时间字符串，兼容 datetime。"""
    if hasattr(value, "year"):
        return local_str(value) or ""
    return str(value or "")


def _draft_segments(value: Any) -> list[dict]:
    if not isinstance(value, list):
        return []
    return [dict(s) for s in value if isinstance(s, dict)]


def _draft_tool_call(call: Any) -> dict | None:
    """把 assistant.tool_calls 的一项转换为 _render_tool 可识别的工具 dict。"""
    if not isinstance(call, dict):
        return None
    fn = call.get("function") if isinstance(call.get("function"), dict) else {}
    name = str(call.get("name") or fn.get("name") or call.get("tool") or "").strip()
    raw_args = call.get("arguments")
    if raw_args is None:
        raw_args = fn.get("arguments")
    if raw_args is None:
        raw_args = call.get("args")
    if raw_args is None:
        args: Any = {}
    elif isinstance(raw_args, str):
        try:
            args = json.loads(raw_args)
        except (TypeError, ValueError):
            args = raw_args
    else:
        args = raw_args
    if not name and args in (None, "", {}, []):
        return None
    return {
        "name": name,
        "args": args,
        "label": TOOL_LABELS.get(name),
        "ok": None,
    }


def _draft_assistant_message(msg: dict) -> dict:
    """把草稿中的 assistant 消息归一化为 _render_message 需要的结构。"""
    segments = _draft_segments(msg.get("segments"))
    raw_tools = msg.get("tools") if isinstance(msg.get("tools"), list) else []
    tools = [
        t for t in _extract_tools({"tools": raw_tools, "segments": segments}) if isinstance(t, dict)
    ]
    raw_calls = msg.get("tool_calls")
    if isinstance(raw_calls, list):
        for call in raw_calls:
            converted = _draft_tool_call(call)
            if converted is not None:
                tools.append(converted)
    return {
        "role": "assistant",
        "content": msg.get("content") if isinstance(msg.get("content"), str) else str(msg.get("content") or ""),
        "reasoning": msg.get("reasoning") if isinstance(msg.get("reasoning"), str) else str(msg.get("reasoning") or ""),
        "segments": segments,
        "tools": tools,
        "created_at": _draft_time_text(msg.get("created_at")),
    }


def _draft_plain_message(msg: dict) -> dict:
    item = {
        "role": str(msg.get("role") or ""),
        "content": msg.get("content") if isinstance(msg.get("content"), str) else str(msg.get("content") or ""),
        "reasoning": msg.get("reasoning") if isinstance(msg.get("reasoning"), str) else str(msg.get("reasoning") or ""),
        "segments": _draft_segments(msg.get("segments")),
        "created_at": _draft_time_text(msg.get("created_at")),
    }
    atts = msg.get("attachments")
    if isinstance(atts, list) and atts:
        item["attachments"] = [a for a in atts if isinstance(a, dict)]
    return item


def _render_draft_tool_message(msg: dict, index: int) -> str:
    ui = msg.get("ui") if isinstance(msg.get("ui"), dict) else {}
    name = str(msg.get("name") or ui.get("name") or "").strip()
    raw_ok = ui.get("ok")
    ok = raw_ok if isinstance(raw_ok, bool) else None
    content = msg.get("content")
    summary = str(ui.get("summary") or "").strip()
    output = content if (isinstance(content, str) and content.strip()) else (summary or content)
    tool = {
        "name": name,
        "label": str(ui.get("label") or "").strip(),
        "purpose": str(ui.get("purpose") or "").strip(),
        "summary": summary,
        "ok": ok,
        "output": output,
    }
    created = _minute(_draft_time_text(msg.get("created_at")))
    header = f"### {index}. 工具 · {created}"
    return "\n".join([header, "", _render_tool(tool, 1)]).rstrip()


def _render_draft_unknown_message(msg: dict, index: int) -> str:
    role = _one_line(msg.get("role")) or "未知角色"
    created = _minute(_draft_time_text(msg.get("created_at")))
    content = msg.get("content") if isinstance(msg.get("content"), str) else str(msg.get("content") or "")
    body = content.rstrip() or "（无正文）"
    return f"### {index}. {role} · {created}\n\n{body}"


def render_draft_messages(messages: list[Any]) -> list[str]:
    """按原顺序渲染草稿消息块，兼容缺失或异常字段。"""
    blocks: list[str] = []
    for i, raw in enumerate(messages, 1):
        msg = raw if isinstance(raw, dict) else {"role": "", "content": str(raw or "")}
        role = str(msg.get("role") or "").strip()
        if role == "assistant":
            block = _render_message(_draft_assistant_message(msg), i, assistant_label="Agent")
        elif role in ("user", "system", "feedback"):
            block = _render_message(_draft_plain_message(msg), i, assistant_label="Agent")
        elif role == "tool":
            block = _render_draft_tool_message(msg, i)
        else:
            block = _render_draft_unknown_message(msg, i)
        blocks.append(block)
    return blocks


def _draft_summary_section(draft: Any) -> str:
    summary = str(getattr(draft, "context_summary", "") or "").strip()
    if not summary:
        return ""
    try:
        upto = int(getattr(draft, "summary_upto", 0) or 0)
    except (TypeError, ValueError):
        upto = 0
    lines = ["## 上下文压缩摘要", ""]
    if upto > 0:
        lines.append(f"- 已覆盖较早消息：前 {upto} 条")
        lines.append("")
    block = _compaction_summary_block(summary)
    if block:
        lines.append(block)
    lines.append("")
    return "\n".join(lines)


def export_draft_chat(
    db: Session, user: User, draft_id: int, *, export_format: str | None = "markdown",
) -> dict:
    """导出项目草稿对话为 Markdown；仅草稿所有者可导出。"""
    fmt = _check_format(export_format)
    d = proj_svc.get_draft_for_user(db, user, draft_id)
    raw_messages = d.messages if isinstance(d.messages, list) else []
    values = d.values if isinstance(d.values, list) else []
    draft_name = _one_line(values[0] if values else "") or f"草稿 #{d.id}"
    kind = str(d.kind or "").strip() or "new"
    kind_label = DRAFT_KIND_LABELS.get(kind, kind)
    if kind == "modify":
        title_name = f"修改项目 · {draft_name}"
    else:
        title_name = draft_name
    title = f"# 草稿对话导出 · {title_name}"

    status = str(d.status or "").strip() or "draft"
    status_label = DRAFT_STATUS_LABELS.get(status, status)
    now = to_local(utcnow())
    stamp = now.strftime("%Y%m%d-%H%M")
    export_time = now.strftime("%Y-%m-%d %H:%M")
    meta = [
        f"- 导出时间：{export_time}",
        f"- 消息总数：{len(raw_messages)}",
        f"- 草稿类型：{kind_label}",
        f"- 草稿状态：{status_label}",
    ]
    summary_section = _draft_summary_section(d)
    pending_section = _pending_section(d.pending_question)

    lines = [title, ""]
    lines.extend(meta)
    lines.append("")
    if summary_section:
        lines.append(summary_section.rstrip())
        lines.append("")
    if pending_section:
        lines.append(pending_section.rstrip())
        lines.append("")
    lines.append("## 消息")
    lines.append("")
    if not raw_messages:
        lines.append("暂无消息。")
    else:
        blocks = render_draft_messages(raw_messages)
        lines.append("\n\n---\n\n".join(blocks))
    content = "\n".join(lines).rstrip() + "\n"
    filename = f"draft-{d.id}-chat-{stamp}.md"
    return {**_export_result(filename, content, len(raw_messages)), "format": fmt}
