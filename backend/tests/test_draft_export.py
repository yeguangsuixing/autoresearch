"""项目草稿对话导出 Markdown：标题/元信息、消息归一化、工具、压缩摘要、待回答问题、权限与格式校验。"""

from __future__ import annotations

import json
import re

from app.models import ConversationDraft, User
from tests.conftest import create_project


def _new_draft(client, headers, *, kind="new", project_id=None) -> int:
    payload = {"kind": kind}
    if project_id is not None:
        payload["project_id"] = project_id
    r = client.post("/api/v1/projects/chat-drafts", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _set_draft(app, draft_id: int, **fields) -> None:
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft_id)
        assert d is not None
        for key, value in fields.items():
            setattr(d, key, value)
        db.commit()


def _export(client, headers, draft_id: int, query: str = ""):
    return client.get(f"/api/v1/projects/chat-drafts/{draft_id}/export{query}", headers=headers)


def test_draft_export_basic_new(app, client, h_admin1):
    draft_id = _new_draft(client, h_admin1)
    messages = [
        {"role": "user", "content": "你好，帮我整理项目资料。", "created_at": "2026-12-25 08:00:00"},
        {"role": "assistant", "content": "好的，请先告诉我项目名称。", "created_at": "2026-12-25 08:01:00"},
    ]
    _set_draft(app, draft_id, values=["图像分类实验", "", "", "", "", ""], messages=messages)

    r = _export(client, h_admin1, draft_id)
    assert r.status_code == 200, r.text
    data = r.json()
    assert set(data) >= {"filename", "content", "format", "message_count"}
    assert data["format"] == "markdown"
    assert data["message_count"] == 2
    assert re.fullmatch(rf"draft-{draft_id}-chat-\d{{8}}-\d{{4}}\.md", data["filename"]), data["filename"]

    content = data["content"]
    assert content.startswith("# 草稿对话导出 · 图像分类实验\n")
    assert "- 导出时间：" in content
    assert "- 消息总数：2" in content
    assert "- 草稿类型：新建项目" in content
    assert "- 草稿状态：草稿" in content
    assert "## 消息" in content
    assert "### 1. 用户 · 2026-12-25 08:00" in content
    assert "### 2. Agent · 2026-12-25 08:01" in content
    assert "\n---\n" in content
    assert "- 上下文压缩摘要" not in content and "## 上下文压缩摘要" not in content
    assert "## 待回答问题" not in content

    # 显式 format=markdown 与默认一致；大小写不敏感
    r2 = _export(client, h_admin1, draft_id, "?format=Markdown")
    assert r2.status_code == 200, r2.text
    assert r2.json()["content"] == content


def test_draft_export_service_default_format(app, client, h_admin1):
    from app.services import chat_export

    draft_id = _new_draft(client, h_admin1)
    _set_draft(app, draft_id, values=["服务调用草稿", "", "", "", "", ""], messages=[])
    with app.state.session_factory() as db:
        user = db.get(User, db.get(ConversationDraft, draft_id).user_id)
        res = chat_export.export_draft_chat(db, user, draft_id, export_format=None)
    assert res["format"] == "markdown"
    assert res["message_count"] == 0
    assert res["filename"].startswith(f"draft-{draft_id}-chat-")


def test_draft_export_messages_reasoning_and_segments(app, client, h_admin1):
    draft_id = _new_draft(client, h_admin1)
    messages = [
        {
            "role": "user",
            "content": "请总结当前资料：\n\n| 字段 | 值 |\n| --- | --- |\n| 名称 | 测试 |",
            "created_at": "2026-12-25 08:00:00",
        },
        {
            "role": "assistant",
            "content": "",
            "reasoning": "先检查字段\n```text\nreason fence\n```\n</details>",
            "segments": [
                {"type": "reasoning", "text": "片段里的思考"},
                {"type": "text", "text": "第一段正文。"},
                {"type": "text", "text": "第二段正文。"},
            ],
            "agent": {"model": "orbit-demo"},
            "created_at": "2026-12-25 08:01:00",
        },
        {
            "role": "assistant",
            "content": "",
            "segments": [
                {"type": "reasoning", "text": "仅片段思考"},
                {"type": "text", "text": "来自片段的正文。"},
            ],
            "created_at": "2026-12-25 08:02:00",
        },
    ]
    _set_draft(app, draft_id, values=["片段草稿", "", "", "", "", ""], messages=messages)

    r = _export(client, h_admin1, draft_id)
    assert r.status_code == 200, r.text
    content = r.json()["content"]

    assert "### 1. 用户 · 2026-12-25 08:00" in content
    assert "### 2. Agent · 2026-12-25 08:01" in content
    assert "### 3. Agent · 2026-12-25 08:02" in content
    assert content.index("### 1. 用户") < content.index("### 2. Agent") < content.index("### 3. Agent")

    # 正文 Markdown 原样保留
    assert "| 字段 | 值 |" in content

    # 思考过程折叠块与 </details> 转义（显式 reasoning 优先于片段）
    assert "<summary>思考过程</summary>" in content
    assert "先检查字段" in content
    assert "&lt;/details>" in content
    assert content.count("&lt;/details>") == 1
    assert "片段里的思考" not in content
    # 无显式 reasoning 时从片段提取
    assert "仅片段思考" in content

    # 正文为空时由 text 片段拼接，且片段顺序保持
    assert "第一段正文。" in content and "第二段正文。" in content
    assert content.index("第一段正文。") < content.index("第二段正文。")
    assert "第一段正文。第二段正文。" in content
    assert "来自片段的正文。" in content


def test_draft_export_assistant_tool_calls_and_tool_segments(app, client, h_admin1):
    draft_id = _new_draft(client, h_admin1)
    messages = [
        {
            "role": "assistant",
            "content": "我需要确认口径。",
            "tool_calls": [
                {
                    "id": "c1", "name": "ask_user",
                    "arguments": json.dumps({"question": "以哪个测试集为准？", "purpose": "确认评估口径"}, ensure_ascii=False),
                },
                {"id": "c2", "name": "read_file", "arguments": {"path": "/data/a.log", "purpose": "查看日志"}},
                {"id": "c3", "name": "write_plan", "arguments": "not json {"},
                {"id": "c4", "function": {"name": "list_goals", "arguments": "{\"project_id\": 7}"}},
            ],
            "segments": [
                {"type": "reasoning", "text": "先确认再执行"},
                {"type": "text", "text": "我需要确认口径。"},
                {"type": "tool", "name": "list_files", "ok": True, "purpose": "查看目录",
                 "args": {"path": "."}, "output": "a.txt"},
            ],
            "created_at": "2026-12-25 08:05:00",
        },
    ]
    _set_draft(app, draft_id, values=["工具调用草稿", "", "", "", "", ""], messages=messages)

    r = _export(client, h_admin1, draft_id)
    assert r.status_code == 200, r.text
    content = r.json()["content"]

    assert "### 1. Agent · 2026-12-25 08:05" in content
    assert "先确认再执行" in content
    assert "我需要确认口径。" in content

    # 片段工具在前，随后是 tool_calls 转换出的工具
    assert "#### 工具调用 1：列出文件（list_files）（成功）" in content
    assert "- 目的：查看目录" in content
    assert "a.txt" in content

    # ask_user：JSON 字符串参数被解析，purpose 取自参数
    assert "#### 工具调用 2：询问用户（ask_user）（未完成）" in content
    assert "- 目的：确认评估口径" in content
    assert '"question":"以哪个测试集为准？"' in content

    # dict 参数
    assert "#### 工具调用 3：读取文件（read_file）（未完成）" in content
    assert "- 目的：查看日志" in content
    assert "/data/a.log" in content

    # 非法 JSON 字符串参数原样保留
    assert "#### 工具调用 4：更新研究计划（write_plan）（未完成）" in content
    assert "`not json {`" in content

    # OpenAI 旧结构 function.name / function.arguments
    assert "#### 工具调用 5：列出研究目标（list_goals）（未完成）" in content
    assert '"project_id":7' in content


def test_draft_export_tool_role_messages(app, client, h_admin1):
    draft_id = _new_draft(client, h_admin1)
    messages = [
        {
            "role": "tool", "name": "ask_user", "tool_call_id": "c1",
            "content": "用户回答：以基准测试集为准",
            "ui": {"label": "询问用户", "purpose": "确认评估口径", "summary": "已得到答案", "ok": True},
            "created_at": "2026-12-25 08:06:00",
        },
        {
            "role": "tool", "name": "run_bash", "tool_call_id": "c2",
            "content": "",
            "ui": {"label": "执行命令", "purpose": "查看目录", "summary": "命令执行失败：权限不足", "ok": False},
            "created_at": "2026-12-25 08:07:00",
        },
        {
            "role": "tool", "name": "get_experiments",
            "content": "查询超时", "created_at": "2026-12-25 08:08:00",
        },
    ]
    _set_draft(app, draft_id, values=["工具消息草稿", "", "", "", "", ""], messages=messages)

    r = _export(client, h_admin1, draft_id)
    assert r.status_code == 200, r.text
    content = r.json()["content"]

    assert "### 1. 工具 · 2026-12-25 08:06" in content
    assert "#### 工具调用 1：询问用户（ask_user）（成功）" in content
    assert "- 目的：确认评估口径" in content
    assert "用户回答：以基准测试集为准" in content
    assert "已得到答案" not in content  # content 非空时不回退到 ui.summary

    assert "### 2. 工具 · 2026-12-25 08:07" in content
    assert "#### 工具调用 1：执行命令（run_bash）（失败）" in content
    assert "- 目的：查看目录" in content
    assert "命令执行失败：权限不足" in content  # content 为空时回退到 ui.summary

    # 无 ui 字段：label 取自工具中文名映射
    assert "### 3. 工具 · 2026-12-25 08:08" in content
    assert "#### 工具调用 1：查询实验（get_experiments）（未完成）" in content
    assert "查询超时" in content


def test_draft_export_system_and_feedback_messages(app, client, h_admin1):
    draft_id = _new_draft(client, h_admin1)
    messages = [
        {"role": "system", "content": "系统提示：仅根据平台数据回答。", "created_at": "2026-12-25 08:10:00"},
        {"role": "feedback", "content": "用户反馈：请更简洁。", "created_at": "2026-12-25 08:11:00"},
    ]
    _set_draft(app, draft_id, values=["系统消息草稿", "", "", "", "", ""], messages=messages)

    r = _export(client, h_admin1, draft_id)
    assert r.status_code == 200, r.text
    content = r.json()["content"]
    assert "### 1. 系统 · 2026-12-25 08:10" in content
    assert "系统提示：仅根据平台数据回答。" in content
    assert "### 2. 反馈 · 2026-12-25 08:11" in content
    assert "用户反馈：请更简洁。" in content


def test_draft_export_context_summary_and_pending_order(app, client, h_admin1):
    draft_id = _new_draft(client, h_admin1)
    pending = {
        "purpose": "确认评估口径",
        "created_at": "2026-12-25 08:05:00",
        "questions": [
            {"question": "本轮以哪个测试集为准？", "options": [
                {"label": "基准测试集"},
                {"label": "唤醒测试集", "description": "只看唤醒率"},
            ]},
            {"question": "最多跑几轮？", "options": []},
        ],
    }
    messages = [
        {"role": "user", "content": "请继续上次的讨论。", "created_at": "2026-12-25 08:20:00"},
    ]
    _set_draft(
        app, draft_id,
        values=["压缩草稿", "", "", "", "", ""],
        messages=messages,
        context_summary="此前讨论了数据集拆分与评估口径。\n</details>伪造结束标签",
        summary_upto=4,
        pending_question=pending,
    )

    r = _export(client, h_admin1, draft_id)
    assert r.status_code == 200, r.text
    content = r.json()["content"]

    assert "## 上下文压缩摘要" in content
    assert "前 4 条" in content
    assert "此前讨论了数据集拆分与评估口径。" in content
    assert "&lt;/details>伪造结束标签" in content
    assert "<summary>压缩摘要</summary>" in content

    assert "## 待回答问题" in content
    assert "- 提问目的：确认评估口径" in content
    assert "- 提问时间：2026-12-25 08:05" in content
    assert "1. 本轮以哪个测试集为准？" in content
    assert "基准测试集" in content
    assert "唤醒测试集（只看唤醒率）" in content
    assert "2. 最多跑几轮？" in content

    assert "## 消息" in content
    assert content.index("## 上下文压缩摘要") < content.index("## 待回答问题") < content.index("## 消息")
    assert content.index("## 消息") < content.index("### 1. 用户 · 2026-12-25 08:20")


def test_draft_export_summary_without_upto(app, client, h_admin1):
    draft_id = _new_draft(client, h_admin1)
    _set_draft(
        app, draft_id,
        values=["仅摘要草稿", "", "", "", "", ""],
        messages=[{"role": "user", "content": "继续。", "created_at": "2026-12-25 08:30:00"}],
        context_summary="只有摘要文本，没有覆盖条数。",
        summary_upto=0,
        pending_question={"skipped": True, "questions": [{"question": "被跳过的问题"}]},
    )

    r = _export(client, h_admin1, draft_id)
    assert r.status_code == 200, r.text
    content = r.json()["content"]
    assert "## 上下文压缩摘要" in content
    assert "只有摘要文本，没有覆盖条数。" in content
    assert "已覆盖较早消息" not in content
    # 跳过或空的 pending_question 不渲染
    assert "## 待回答问题" not in content
    assert "被跳过的问题" not in content


def test_draft_export_pending_question_single_question_shape(app, client, h_admin1):
    draft_id = _new_draft(client, h_admin1)
    _set_draft(
        app, draft_id,
        values=["单问题草稿", "", "", "", "", ""],
        messages=[{"role": "assistant", "content": "请回答问题。", "created_at": "2026-12-25 08:40:00"}],
        pending_question={"purpose": "确认口径", "question": "是否以准确率为唯一指标？", "options": ["是", "否"]},
    )

    r = _export(client, h_admin1, draft_id)
    assert r.status_code == 200, r.text
    content = r.json()["content"]
    assert "## 待回答问题" in content
    assert "1. 是否以准确率为唯一指标？" in content
    assert "   - 是" in content
    assert "   - 否" in content
    assert content.index("## 待回答问题") < content.index("## 消息")


def test_draft_export_empty_messages(app, client, h_admin1):
    draft_id = _new_draft(client, h_admin1)
    _set_draft(app, draft_id, values=["空对话草稿", "", "", "", "", ""], messages=[])

    r = _export(client, h_admin1, draft_id)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["message_count"] == 0
    content = data["content"]
    assert content.startswith("# 草稿对话导出 · 空对话草稿")
    assert "- 消息总数：0" in content
    assert "## 消息" in content
    assert "暂无消息。" in content


def test_draft_export_markdown_fence_escaping(app, client, h_admin1):
    draft_id = _new_draft(client, h_admin1)
    tool_output = "日志：\n```\ninner\n```\nend"
    messages = [
        {
            "role": "user",
            "content": "代码如下：\n\n```python\nprint('ok')\n```\n\n请检查。",
            "created_at": "2026-12-25 08:50:00",
        },
        {
            "role": "tool", "name": "run_bash",
            "content": tool_output,
            "ui": {"label": "执行命令", "purpose": "查看日志", "ok": True},
            "created_at": "2026-12-25 08:51:00",
        },
        {
            "role": "assistant",
            "content": "参数中带反引号：",
            "tool_calls": [{"id": "c1", "name": "run_bash", "arguments": {"command": "echo `date`"}}],
            "created_at": "2026-12-25 08:52:00",
        },
    ]
    _set_draft(app, draft_id, values=["围栏草稿", "", "", "", "", ""], messages=messages)

    r = _export(client, h_admin1, draft_id)
    assert r.status_code == 200, r.text
    content = r.json()["content"]

    # 正文里的代码块原样保留
    assert "```python\nprint('ok')\n```" in content
    # 工具输出包含 ``` 时自动加长围栏到 4 个反引号
    assert "````text\n日志：\n```\ninner\n```\nend\n````" in content
    # 行内参数含反引号时自动加长 inline code
    assert '``{"command":"echo `date`"}``' in content


def test_draft_export_modify_kind_and_special_name(app, client, h_admin1):
    project = create_project(client, h_admin1, name="原始项目名")
    draft_id = _new_draft(client, h_admin1, kind="modify", project_id=project["id"])

    r = _export(client, h_admin1, draft_id)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["content"].startswith("# 草稿对话导出 · 修改项目 · 原始项目名\n")
    assert "- 草稿类型：修改项目" in data["content"]
    assert "- 消息总数：" in data["content"]

    # 特殊字符与空白：名称按单行展示
    _set_draft(app, draft_id, values=["  多行\n名称\t带*星号*  ", "", "", "", "", ""], messages=[])
    r2 = _export(client, h_admin1, draft_id)
    assert r2.status_code == 200, r2.text
    assert r2.json()["content"].startswith("# 草稿对话导出 · 修改项目 · 多行 名称 带*星号*\n")

    # 名称为空时回退为 草稿 #{id}
    _set_draft(app, draft_id, values=["", "", "", "", "", ""], messages=[])
    r3 = _export(client, h_admin1, draft_id)
    assert r3.status_code == 200, r3.text
    assert r3.json()["content"].startswith(f"# 草稿对话导出 · 修改项目 · 草稿 #{draft_id}\n")


def test_draft_export_name_fallback_and_values_not_list(app, client, h_admin1):
    draft_id = _new_draft(client, h_admin1)
    _set_draft(app, draft_id, values=[], messages=[])
    r = _export(client, h_admin1, draft_id)
    assert r.status_code == 200, r.text
    assert r.json()["content"].startswith(f"# 草稿对话导出 · 草稿 #{draft_id}\n")


def test_draft_export_unknown_role_and_malformed_entries(app, client, h_admin1):
    draft_id = _new_draft(client, h_admin1)
    messages = [
        {"role": "audit", "content": "未知角色消息", "created_at": "2026-12-25 09:00:00"},
        "纯字符串消息",
        {"content": "缺少角色字段", "created_at": "2026-12-25 09:01:00"},
        {"role": "assistant"},
        {"role": "assistant", "content": 123, "segments": "bad", "tool_calls": "bad", "created_at": "2026-12-25 09:02:00"},
        {"role": "tool", "name": "run_bash", "ui": "bad", "content": "工具内容", "created_at": "2026-12-25 09:03:00"},
    ]
    _set_draft(app, draft_id, values=["异常字段草稿", "", "", "", "", ""], messages=messages)

    r = _export(client, h_admin1, draft_id)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["message_count"] == 6
    content = data["content"]

    assert "### 1. audit · 2026-12-25 09:00" in content
    assert "未知角色消息" in content
    assert "### 2. 未知角色 · 时间未知" in content
    assert "纯字符串消息" in content
    assert "### 3. 未知角色 · 2026-12-25 09:01" in content
    assert "缺少角色字段" in content
    assert "### 4. Agent · 时间未知" in content
    assert "（无正文）" in content
    assert "### 5. Agent · 2026-12-25 09:02" in content
    assert "123" in content
    assert "### 6. 工具 · 2026-12-25 09:03" in content
    assert "#### 工具调用 1：执行命令（run_bash）（未完成）" in content
    assert "工具内容" in content


def test_draft_export_unsupported_format(app, client, h_admin1):
    draft_id = _new_draft(client, h_admin1)
    _set_draft(app, draft_id, values=["格式草稿", "", "", "", "", ""], messages=[])

    ok = _export(client, h_admin1, draft_id, "?format=markdown")
    assert ok.status_code == 200, ok.text
    for fmt in ("json", "pdf", "HTML"):
        bad = _export(client, h_admin1, draft_id, f"?format={fmt}")
        assert bad.status_code == 422, bad.text
        assert "仅支持 markdown" in bad.json()["detail"]


def test_draft_export_permissions_and_not_found(app, client, h_admin1, h_admin2, h_member1):
    draft_id = _new_draft(client, h_admin1)
    _set_draft(app, draft_id, values=["权限草稿", "", "", "", "", ""], messages=[])
    url = f"/api/v1/projects/chat-drafts/{draft_id}/export"

    # 未登录 401
    assert client.get(url).status_code == 401
    # 其他公司用户 404
    assert client.get(url, headers=h_admin2).status_code == 404
    # 同公司成员不可导出他人草稿 404
    assert client.get(url, headers=h_member1).status_code == 404
    # 不存在的草稿 404
    assert client.get("/api/v1/projects/chat-drafts/999999/export", headers=h_admin1).status_code == 404
    # 所有者可导出
    assert client.get(url, headers=h_admin1).status_code == 200
