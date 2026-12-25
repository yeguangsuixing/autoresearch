"""协调者子 Agent 会话导出 Markdown：时间线渲染、截断、孤立工具结果、权限与格式校验。"""

from __future__ import annotations

import re
from datetime import datetime

from app.models import SubagentEvent, SubagentSession
from tests.conftest import create_goal, create_project


def _setup(client, headers, name="子Agent导出项目"):
    project = create_project(client, headers, name=name)
    goal = create_goal(
        client, headers, project["id"], name=name + "目标", target=[99.9, None, None], concurrency=1,
    )
    return project, goal


def _seed_session(
    app, gid: int, *, title="全事件任务", objective="调研当前目标并总结现状",
    mode="background", status="done", summary="", error="",
    created_at=None, started_at=None, finished_at=None,
) -> int:
    with app.state.session_factory() as db:
        sess = SubagentSession(
            goal_id=gid, project_id=None, user_id=None, title=title, objective=objective,
            mode=mode, status=status, summary=summary, error=error,
            started_at=started_at, finished_at=finished_at,
        )
        if created_at is not None:
            sess.created_at = created_at
        db.add(sess)
        db.commit()
        return int(sess.id)


def _seed_events(app, sid: int, items: list[dict]) -> None:
    with app.state.session_factory() as db:
        for seq, item in enumerate(items, 1):
            data = {k: v for k, v in item.items() if k not in ("type", "seq")}
            db.add(SubagentEvent(
                session_id=sid, seq=item.get("seq", seq), type=item["type"], data=data,
                created_at=datetime(2026, 12, 25, 0, seq, 0),
            ))
        db.commit()


def _full_events() -> list[dict]:
    return [
        {"type": "user", "content": "请读取方向指导并总结现状", "title": "现状调研", "mode": "wait"},
        {"type": "reasoning", "text": "先查看指导内容，再决定是否查询实验。"},
        {"type": "text", "text": "我先读取方向指导。"},
        {"type": "tool_call", "id": "c1", "name": "read_guidance",
         "arguments": {"purpose": "读取方向指导"}},
        {"type": "tool_result", "id": "c1", "name": "read_guidance", "ok": True,
         "output": "方向指导正文：优先提升唤醒率"},
        {"type": "error", "error": "模型调用超时"},
        {"type": "status", "status": "failed", "reason": "模型错误"},
    ]


def test_full_timeline_markdown(app, client, h_admin1):
    _, g = _setup(client, h_admin1, name="全事件项目")
    gid, goal_name = g["id"], g["name"]
    sid = _seed_session(
        app, gid, title="全事件任务", objective="调研当前目标并总结现状",
        mode="background", status="failed", summary="已完成初步调研", error="模型调用超时",
        created_at=datetime(2026, 12, 25, 0, 0, 0),
        started_at=datetime(2026, 12, 25, 0, 1, 0),
        finished_at=datetime(2026, 12, 25, 0, 5, 0),
    )
    events = _full_events()
    _seed_events(app, sid, events)

    r = client.get(f"/api/v1/goals/{gid}/subagents/{sid}/export", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert set(data) >= {"filename", "content", "format", "message_count"}
    assert data["format"] == "markdown"
    assert data["message_count"] == len(events)
    assert re.fullmatch(rf"goal-{gid}-subagent-{sid}-\d{{8}}-\d{{4}}\.md", data["filename"]), data["filename"]
    content = data["content"]

    # 标题与元信息
    assert content.startswith(f"# 子 Agent #{sid} · 全事件任务 · {goal_name}")
    assert "- 模式：后台（background）" in content
    assert "- 状态：failed" in content
    assert "- 创建时间：2026-12-25 08:00" in content
    assert "- 开始时间：2026-12-25 08:01" in content
    assert "- 结束时间：2026-12-25 08:05" in content
    assert f"- 事件总数：{len(events)}" in content
    assert "- 摘要：已完成初步调研" in content
    assert "- 错误：模型调用超时" in content
    assert "## 任务目标" in content and "调研当前目标并总结现状" in content
    assert "## 事件时间线" in content

    # 事件按 seq 正序排列
    headings = [
        "### 任务目标",
        "<summary>思考过程</summary>",
        "### 回复",
        "### 工具调用：read_guidance",
        "> 错误：模型调用超时",
        "> 状态：failed 模型错误",
    ]
    positions = [content.index(h) for h in headings]
    assert positions == sorted(positions)

    # 各事件内容
    assert "请读取方向指导并总结现状" in content
    assert "<details>" in content and "先查看指导内容，再决定是否查询实验。" in content
    assert "我先读取方向指导。" in content
    assert "```json" in content and '"purpose": "读取方向指导"' in content
    assert "- 状态：成功" in content
    assert "方向指导正文：优先提升唤醒率" in content
    assert "### 工具结果：" not in content  # 匹配到调用的结果挂在调用下
    assert "\n---\n" in content

    # wait 模式展示中文标签
    sid_wait = _seed_session(app, gid, title="等待任务", objective="等待调研", mode="wait")
    r2 = client.get(f"/api/v1/goals/{gid}/subagents/{sid_wait}/export", headers=h_admin1)
    assert r2.status_code == 200, r2.text
    assert "- 模式：等待（wait）" in r2.json()["content"]
    assert "暂无事件记录。" in r2.json()["content"]


def test_tool_args_and_output_truncated(app, client, h_admin1):
    _, g = _setup(client, h_admin1, name="截断项目")
    gid = g["id"]
    sid = _seed_session(app, gid)
    long_arg = "甲乙丙丁" * 200
    long_output = "输出内容" * 400
    _seed_events(app, sid, [
        {"type": "tool_call", "id": "c1", "name": "read_file",
         "arguments": {"path": "/data/train.py", "content": long_arg}},
        {"type": "tool_result", "id": "c1", "name": "read_file", "ok": True, "output": long_output},
    ])
    r = client.get(f"/api/v1/goals/{gid}/subagents/{sid}/export", headers=h_admin1)
    assert r.status_code == 200, r.text
    content = r.json()["content"]
    assert content.count("…（已截断）") >= 2
    assert long_arg not in content
    assert long_output not in content
    assert '"/data/train.py"' in content
    assert "```json" in content and "```text" in content


def test_tool_result_without_matching_call_rendered_standalone(app, client, h_admin1):
    _, g = _setup(client, h_admin1, name="孤立结果项目")
    gid = g["id"]
    sid = _seed_session(app, gid)
    _seed_events(app, sid, [
        {"type": "tool_call", "id": "c1", "name": "get_experiments", "arguments": {"purpose": "查实验"}},
        {"type": "tool_result", "id": "c1", "name": "get_experiments", "ok": True, "output": "实验列表"},
        {"type": "tool_result", "id": "orphan-9", "name": "read_file", "ok": False,
         "output": "文件不存在：/data/missing.txt"},
    ])
    r = client.get(f"/api/v1/goals/{gid}/subagents/{sid}/export", headers=h_admin1)
    assert r.status_code == 200, r.text
    content = r.json()["content"]
    assert content.count("### 工具结果：") == 1
    assert "### 工具结果：read_file" in content
    assert "- 状态：失败" in content
    assert "orphan-9" in content
    assert "文件不存在：/data/missing.txt" in content
    assert "实验列表" in content


def test_failed_tool_marked(app, client, h_admin1):
    _, g = _setup(client, h_admin1, name="失败工具项目")
    gid = g["id"]
    sid = _seed_session(app, gid)
    _seed_events(app, sid, [
        {"type": "tool_call", "id": "c2", "name": "get_experiments", "arguments": {"purpose": "查实验"}},
        {"type": "tool_result", "id": "c2", "name": "get_experiments", "ok": False,
         "output": "远端服务不可用"},
    ])
    r = client.get(f"/api/v1/goals/{gid}/subagents/{sid}/export", headers=h_admin1)
    assert r.status_code == 200, r.text
    content = r.json()["content"]
    assert "### 工具调用：get_experiments" in content
    assert "- 状态：失败" in content
    assert "- 输出（失败）：" in content
    assert "远端服务不可用" in content


def test_no_events_export_and_title_fallback(app, client, h_admin1):
    _, g = _setup(client, h_admin1, name="空事件项目")
    gid, goal_name = g["id"], g["name"]
    sid = _seed_session(
        app, gid, title="", objective="回退标题来自目标", status="done", summary="执行完成",
    )
    r = client.get(f"/api/v1/goals/{gid}/subagents/{sid}/export?format=markdown", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["message_count"] == 0
    assert re.fullmatch(rf"goal-{gid}-subagent-{sid}-\d{{8}}-\d{{4}}\.md", data["filename"]), data["filename"]
    content = data["content"]
    assert content.splitlines()[0] == f"# 子 Agent #{sid} · 回退标题来自目标 · {goal_name}"
    assert "- 状态：done" in content
    assert "- 摘要：执行完成" in content
    assert "- 事件总数：0" in content
    assert "暂无事件记录。" in content


def test_export_format_validation(app, client, h_admin1):
    _, g = _setup(client, h_admin1, name="格式项目")
    gid = g["id"]
    sid = _seed_session(app, gid)
    url = f"/api/v1/goals/{gid}/subagents/{sid}/export"
    ok = client.get(url + "?format=markdown", headers=h_admin1)
    assert ok.status_code == 200, ok.text
    bad = client.get(url + "?format=json", headers=h_admin1)
    assert bad.status_code == 422, bad.text
    assert "仅支持 markdown" in bad.json()["detail"]


def test_export_permissions_and_not_found(app, client, h_admin1, h_admin2, h_member1):
    project, g = _setup(client, h_admin1, name="权限项目")
    gid = g["id"]
    sid = _seed_session(app, gid, status="running")
    url = f"/api/v1/goals/{gid}/subagents/{sid}/export"
    events_url = f"/api/v1/goals/{gid}/subagents/{sid}/events"

    # 未登录 401
    assert client.get(url).status_code == 401

    # 其他企业用户不可见 404
    assert client.get(url, headers=h_admin2).status_code == 404
    # 同企业成员未共享 -> 404
    assert client.get(url, headers=h_member1).status_code == 404
    # 共享后与 events 接口口径一致：非所有者 403
    share = client.patch(f"/api/v1/projects/{project['id']}/share", headers=h_admin1, json={"share": True})
    assert share.status_code == 200, share.text
    assert client.get(url, headers=h_member1).status_code == client.get(events_url, headers=h_member1).status_code == 403

    # 属主查询不存在的子 Agent -> 404；不存在/不可见目标 -> 404
    assert client.get(f"/api/v1/goals/{gid}/subagents/999999/export", headers=h_admin1).status_code == 404
    assert client.get(f"/api/v1/goals/999999/subagents/{sid}/export", headers=h_admin1).status_code == 404
    assert client.get(url, headers=h_admin2).status_code == 404

    # 跨目标访问子 Agent -> 404
    _, g2 = _setup(client, h_admin1, name="另一目标")
    assert client.get(f"/api/v1/goals/{g2['id']}/subagents/{sid}/export", headers=h_admin1).status_code == 404
