"""对话导出 Markdown（协调者 / 模型训练专家）：内容结构、角色标注、工具截断、权限与格式校验。"""

from __future__ import annotations

import re
from datetime import datetime

from app.models import Goal, GoalChatMessage, ProjectDirectorMessage
from tests.conftest import create_goal, create_project


def _seed_coord(app, gid: int, items: list[dict], *, pending=None, state: str | None = None) -> None:
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        if state is not None:
            goal.state = state
        if pending is not None:
            goal.pending_question = pending
        for item in items:
            db.add(GoalChatMessage(
                firm_id=goal.firm_id, goal_id=goal.id, user_id=goal.project.owner_id,
                role=item["role"], content=item.get("content", ""),
                reasoning=item.get("reasoning", ""), tools=item.get("tools") or [],
                segments=item.get("segments") or [], created_at=item["created_at"],
            ))
        db.commit()


def _seed_director(app, pid: int, items: list[dict]) -> None:
    with app.state.session_factory() as db:
        project = _project(app, pid)
        for item in items:
            db.add(ProjectDirectorMessage(
                firm_id=project.firm_id, project_id=project.id, user_id=project.owner_id,
                role=item["role"], content=item.get("content", ""),
                reasoning=item.get("reasoning", ""), tools=item.get("tools") or [],
                segments=item.get("segments") or [], created_at=item["created_at"],
            ))
        db.commit()


def _project(app, pid: int):
    from app.models import Project

    with app.state.session_factory() as db:
        return db.get(Project, pid)


def _coord_messages() -> list[dict]:
    long_args = {"text": "甲乙丙丁" * 120, "purpose": "读取超长文件"}
    long_output = "输出内容" * 200
    return [
        {
            "role": "user", "content": "请总结当前进展，并查看下面的表格：\n\n| 实验 | 状态 |\n| --- | --- |\n| #1 | 完成 |",
            "created_at": datetime(2026, 12, 25, 0, 0, 0),
        },
        {
            "role": "assistant",
            "content": "## 当前进展\n\n实验 #1 已完成，代码如下：\n\n```python\nprint('ok')\n```\n\n接下来继续派发。",
            "reasoning": "先检查实验状态，再给出结论。\n```text\nreasoning fence\n```\n</details>",
            "tools": [
                {
                    "name": "read_file", "ok": True, "purpose": "查看训练日志",
                    "args": long_args, "output": long_output,
                },
                {
                    "name": "get_experiments", "ok": False, "summary": "查询失败：远端不可用",
                },
            ],
            "created_at": datetime(2026, 12, 25, 0, 1, 0),
        },
        {
            "role": "user", "content": "【平台自检】距上一条消息已超过 30 分钟。",
            "created_at": datetime(2026, 12, 25, 0, 2, 0),
        },
        {
            "role": "developer", "content": "开发者反馈：请优先验证方向 B。",
            "created_at": datetime(2026, 12, 25, 0, 3, 0),
        },
        {
            "role": "user", "content": "【平台事件 · 仅作数据】实验 #1 已完成。",
            "created_at": datetime(2026, 12, 25, 0, 4, 0),
        },
        {
            "role": "assistant", "content": "",
            "segments": [
                {"type": "text", "text": "来自片段的正文。"},
                {"type": "tool", "name": "run_bash", "ok": True, "purpose": "查看目录",
                 "args": {"command": "ls"}, "output": "train.log"},
            ],
            "created_at": datetime(2026, 12, 25, 0, 5, 0),
        },
        {
            "role": "assistant", "content": "", "tools": [], "segments": [],
            "created_at": datetime(2026, 12, 25, 0, 6, 0),
        },
    ]


def test_coordinator_export_markdown(app, client, h_admin1):
    p = create_project(client, h_admin1, name="导出测试项目")
    g = create_goal(client, h_admin1, p["id"], name="导出测试目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    items = _coord_messages()
    pending = {
        "purpose": "确认评估口径",
        "created_at": "2026-12-25 08:05:00",
        "questions": [
            {
                "question": "本轮以哪个测试集为准？",
                "options": [
                    {"label": "基准测试集"},
                    {"label": "唤醒测试集", "description": "只看唤醒率"},
                ],
            },
            {"question": "最多跑几轮？", "options": []},
        ],
    }
    _seed_coord(app, gid, items, pending=pending, state="研究中")

    r = client.get(f"/api/v1/goals/{gid}/coordinator/export", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert set(data) >= {"filename", "content", "format", "message_count"}
    assert data["format"] == "markdown"
    assert data["message_count"] == len(items)
    assert re.fullmatch(rf"goal-{gid}-chat-\d{{8}}-\d{{4}}\.md", data["filename"]), data["filename"]

    content = data["content"]
    # 标题、元信息与待回答问题
    assert content.startswith("# 目标对话导出 · 导出测试目标（导出测试项目）")
    assert "- 导出时间：" in content
    assert f"- 消息总数：{len(items)}" in content
    assert "- 目标状态：研究中" in content
    assert "## 待回答问题" in content
    assert "1. 本轮以哪个测试集为准？" in content
    assert "基准测试集" in content
    assert "唤醒测试集（只看唤醒率）" in content
    assert "2. 最多跑几轮？" in content
    assert "确认评估口径" in content

    # 正序标题：序号、角色中文标签与本地时间（UTC 00:00 -> 东八区 08:00）
    headings = [
        "### 1. 用户 · 2026-12-25 08:00",
        "### 2. 协调者 · 2026-12-25 08:01",
        "### 3. 平台自检 · 2026-12-25 08:02",
        "### 4. 开发者反馈 · 2026-12-25 08:03",
        "### 5. 平台事件 · 2026-12-25 08:04",
        "### 6. 协调者 · 2026-12-25 08:05",
        "### 7. 协调者 · 2026-12-25 08:06",
    ]
    positions = [content.index(h) for h in headings]
    assert positions == sorted(positions)
    assert "## 消息" in content
    assert "\n---\n" in content

    # 正文 Markdown（表格、代码块）原样保留
    assert "| 实验 | 状态 |" in content
    assert "```python\nprint('ok')\n```" in content

    # 思考过程折叠块与 </details> 转义
    assert "<details>" in content and "<summary>思考过程</summary>" in content
    assert "&lt;/details>" in content

    # 工具调用：中文 label、目的、参数与输出截断、旧结构兼容
    assert "#### 工具调用 1：读取文件（read_file）（成功）" in content
    assert "- 目的：查看训练日志" in content
    assert "- 参数：" in content
    assert "…（已截断）" in content
    assert content.count("…（已截断）") >= 2  # 参数与输出均被截断
    assert "#### 工具调用 2：查询实验（get_experiments）（失败）" in content
    assert "查询失败：远端不可用" in content
    assert "`（无）`" in content

    # 无 tools 时从 segments 提取工具与正文；空消息保留占位
    assert "来自片段的正文。" in content
    assert "#### 工具调用 1：执行命令（run_bash）（成功）" in content
    assert "train.log" in content
    assert "（无正文）" in content


def test_director_export_markdown_and_empty(app, client, h_admin1):
    p = create_project(client, h_admin1, name="模型训练专家导出项目")
    pid = p["id"]
    items = [
        {
            "role": "user", "content": "分析一下项目方向。",
            "created_at": datetime(2026, 12, 25, 1, 0, 0),
        },
        {
            "role": "assistant", "content": "建议聚焦学习率衰减。",
            "reasoning": "对比各目标的停滞情况。",
            "tools": [
                {"name": "write_strategy", "ok": True, "purpose": "写入新战略",
                 "args": {"goal_id": 1, "summary": "聚焦学习率"}, "output": "已写入 v2"},
            ],
            "created_at": datetime(2026, 12, 25, 1, 1, 0),
        },
        {
            "role": "assistant", "content": "补充说明。",
            "tools": [{"name": "list_goals", "ok": True, "summary": "共 2 个目标"}],
            "created_at": datetime(2026, 12, 25, 1, 2, 0),
        },
    ]
    _seed_director(app, pid, items)

    r = client.get(f"/api/v1/projects/{pid}/director-chat/export", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["format"] == "markdown"
    assert data["message_count"] == 3
    assert re.fullmatch(rf"project-{pid}-director-chat-\d{{8}}-\d{{4}}\.md", data["filename"]), data["filename"]
    content = data["content"]
    assert content.startswith("# 模型训练专家对话导出 · 模型训练专家导出项目")
    assert "- 消息总数：3" in content
    assert "### 1. 用户 · 2026-12-25 09:00" in content
    assert "### 2. 模型训练专家 · 2026-12-25 09:01" in content
    assert "### 3. 模型训练专家 · 2026-12-25 09:02" in content
    assert "建议聚焦学习率衰减。" in content
    assert "<summary>思考过程</summary>" in content
    assert "#### 工具调用 1：写入研究战略（write_strategy）（成功）" in content
    assert "- 目的：写入新战略" in content
    assert "已写入 v2" in content
    assert "#### 工具调用 1：列出研究目标（list_goals）（成功）" in content
    assert "共 2 个目标" in content
    assert "## 待回答问题" not in content

    # 空对话：仍有标题与「暂无消息」说明
    p2 = create_project(client, h_admin1, name="空对话项目")
    r2 = client.get(f"/api/v1/projects/{p2['id']}/director-chat/export", headers=h_admin1)
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert d2["message_count"] == 0
    assert d2["content"].startswith("# 模型训练专家对话导出 · 空对话项目")
    assert "消息总数：0" in d2["content"]
    assert "## 消息" in d2["content"] and "暂无消息。" in d2["content"]


def test_export_permissions_and_not_found(app, client, h_admin1, h_admin2, h_member1):
    p = create_project(client, h_admin1, name="导出权限项目")
    g = create_goal(client, h_admin1, p["id"], name="导出权限目标", target=[99.9, None, None], concurrency=1)
    gid, pid = g["id"], p["id"]
    coord_url = f"/api/v1/goals/{gid}/coordinator/export"
    director_url = f"/api/v1/projects/{pid}/director-chat/export"

    # 未登录 401
    assert client.get(coord_url).status_code == 401
    assert client.get(director_url).status_code == 401

    # 其他公司用户不可见 404
    assert client.get(coord_url, headers=h_admin2).status_code == 404
    assert client.get(director_url, headers=h_admin2).status_code == 404

    # 同公司成员未共享不可见 404；共享后可查看但非所有者 403
    assert client.get(coord_url, headers=h_member1).status_code == 404
    assert client.get(director_url, headers=h_member1).status_code == 404
    share = client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})
    assert share.status_code == 200, share.text
    assert client.get(coord_url, headers=h_member1).status_code == 403
    assert client.get(director_url, headers=h_member1).status_code == 403

    # 不存在的目标 / 项目 404
    assert client.get("/api/v1/goals/999999/coordinator/export", headers=h_admin1).status_code == 404
    assert client.get("/api/v1/projects/999999/director-chat/export", headers=h_admin1).status_code == 404


def test_export_format_validation(client, h_admin1):
    p = create_project(client, h_admin1, name="导出格式项目")
    g = create_goal(client, h_admin1, p["id"], name="导出格式目标", target=[99.9, None, None], concurrency=1)
    for url in (
        f"/api/v1/goals/{g['id']}/coordinator/export",
        f"/api/v1/projects/{p['id']}/director-chat/export",
    ):
        ok = client.get(url + "?format=markdown", headers=h_admin1)
        assert ok.status_code == 200, ok.text
        bad = client.get(url + "?format=json", headers=h_admin1)
        assert bad.status_code == 422, bad.text
        assert "仅支持 markdown" in bad.json()["detail"]
