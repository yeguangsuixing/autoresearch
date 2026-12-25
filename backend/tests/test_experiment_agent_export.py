"""实验工作区 Agent 执行记录导出 Markdown：内容结构、事件映射、工具截断、权限与格式校验。"""

from __future__ import annotations

import re
from datetime import datetime

from app.models import Experiment, ExperimentAgentEvent, ExperimentAgentSession, Goal
from tests.conftest import create_goal, create_project


def _create_exp(app, client, headers, *, name="导出实验项目", goal_name="导出实验目标", serial=1,
                state="done", model="orbit-demo", summary="", error="",
                started_at=None, finished_at=None, with_session=True) -> tuple[int, int, int]:
    """建项目 / 目标 / 实验（以及可选的 Agent 会话），返回 (project_id, goal_id, exp_id)。"""
    project = create_project(client, headers, name=name)
    goal_dto = create_goal(
        client, headers, project["id"], name=goal_name, target=[99.9, None, None], concurrency=1,
    )
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=serial, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="", state="done",
        )
        db.add(exp)
        db.commit()
        if with_session:
            db.add(ExperimentAgentSession(
                firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp.id,
                status=state, model=model, context={}, summary=summary, error=error,
                started_at=started_at, finished_at=finished_at,
            ))
            db.commit()
        return project["id"], goal.id, exp.id


def _seed_events(app, exp_id: int, items: list[dict]) -> None:
    with app.state.session_factory() as db:
        for seq, item in enumerate(items, 1):
            data = {k: v for k, v in item.items() if k not in ("type", "seq")}
            db.add(ExperimentAgentEvent(
                experiment_id=exp_id, seq=item.get("seq", seq), type=item["type"], data=data,
                created_at=datetime(2026, 12, 25, 0, seq, 0),
            ))
        db.commit()


def _full_events() -> list[dict]:
    return [
        {"type": "user", "content": "请读取工作区并检查训练脚本。"},
        {"type": "reasoning", "content": "先查看目录结构，再决定是否修改训练脚本。"},
        {"type": "tool_call", "call_id": "call-1", "name": "run_bash", "args": {"command": "ls -la"}},
        {"type": "tool_result", "call_id": "call-1", "name": "run_bash", "ok": True,
         "output": "train.py\nREADME.md"},
        {"type": "assistant", "content": "已完成目录检查，准备运行训练。"},
        {"type": "compaction", "content": "上下文已自动压缩：约 30000 → 12000 tokens，保留最近 6 条",
         "meta": {"before_tokens": 30000, "after_tokens": 12000, "kept": 6}},
        {"type": "error", "content": "训练脚本存在语法错误"},
        {"type": "status", "content": "已提交远程训练任务"},
    ]


def test_empty_export_contains_no_records(app, client, h_admin1):
    pid, gid, exp_id = _create_exp(
        app, client, h_admin1, name="空导出项目", goal_name="空导出目标", serial=2, with_session=False,
    )
    r = client.get(f"/api/v1/experiments/{exp_id}/agent-export", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["format"] == "markdown"
    assert data["message_count"] == 0
    assert set(data) >= {"filename", "content", "format", "message_count"}
    assert re.fullmatch(rf"goal-{gid}-exp-2-agent-\d{{8}}-\d{{4}}\.md", data["filename"]), data["filename"]
    content = data["content"]
    assert content.startswith("# 实验 #2 · 工作区 Agent 执行记录 · 空导出目标（空导出项目）")
    assert "- 状态：none" in content
    assert "- 事件总数：0" in content
    assert "## 执行事件" in content
    assert "暂无执行记录。" in content
    assert "- 错误：" not in content

    # 有会话但没有任何事件：同样是合法导出，展示会话元信息
    pid2, gid2, exp_id2 = _create_exp(
        app, client, h_admin1, name="无事件项目", goal_name="无事件目标", serial=5,
        state="done", model="orbit-demo", summary="模拟执行完成",
    )
    r2 = client.get(f"/api/v1/experiments/{exp_id2}/agent-export?format=markdown", headers=h_admin1)
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert d2["message_count"] == 0
    assert "暂无执行记录。" in d2["content"]
    assert "- 状态：done" in d2["content"]
    assert "- 模型：orbit-demo" in d2["content"]
    assert "- 摘要：模拟执行完成" in d2["content"]


def test_full_timeline_markdown(app, client, h_admin1):
    _, gid, exp_id = _create_exp(
        app, client, h_admin1, name="全事件项目", goal_name="全事件目标", serial=1,
        state="done", model="orbit-demo", summary="已完成剪枝并提交训练",
        started_at=datetime(2026, 12, 25, 0, 0, 0), finished_at=datetime(2026, 12, 25, 0, 5, 0),
    )
    events = _full_events()
    _seed_events(app, exp_id, events)

    r = client.get(f"/api/v1/experiments/{exp_id}/agent-export", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["message_count"] == len(events)
    assert re.fullmatch(rf"goal-{gid}-exp-1-agent-\d{{8}}-\d{{4}}\.md", data["filename"]), data["filename"]
    content = data["content"]

    # 标题与元信息
    assert content.startswith("# 实验 #1 · 工作区 Agent 执行记录 · 全事件目标（全事件项目）")
    assert "- 导出时间：" in content
    assert "- 状态：done" in content
    assert "- 模型：orbit-demo" in content
    assert "- 开始时间：2026-12-25 08:00" in content
    assert "- 结束时间：2026-12-25 08:05" in content
    assert "- 摘要：已完成剪枝并提交训练" in content
    assert "- 错误：" not in content

    # 事件按 seq 正序排列
    headings = [
        "### 用户",
        "<summary>思考过程</summary>",
        "### 工具调用：run_bash",
        "### 助手",
        "> 上下文压缩",
        "> 错误：训练脚本存在语法错误",
        "> 状态：已提交远程训练任务",
    ]
    positions = [content.index(h) for h in headings]
    assert positions == sorted(positions)
    assert "### 工具结果：" not in content  # 匹配到调用的结果已挂到工具调用下，不单独展示

    # 各事件内容
    assert "请读取工作区并检查训练脚本。" in content
    assert "<details>" in content and "先查看目录结构，再决定是否修改训练脚本。" in content
    assert "```json" in content and '"command": "ls -la"' in content
    assert "- 状态：成功" in content
    assert "train.py\nREADME.md" in content
    assert "已完成目录检查，准备运行训练。" in content
    assert "压缩前 tokens：30000" in content and "压缩后 tokens：12000" in content
    assert "保留最近 6 条" in content
    assert "已提交远程训练任务" in content
    assert "\n---\n" in content

    # 思考过程为空时跳过 details，不影响其余事件
    _, _, exp_id2 = _create_exp(app, client, h_admin1, name="空思考项目", goal_name="空思考目标", serial=7)
    _seed_events(app, exp_id2, [
        {"type": "reasoning", "content": "   "},
        {"type": "assistant", "content": "正文"},
    ])
    r2 = client.get(f"/api/v1/experiments/{exp_id2}/agent-export", headers=h_admin1)
    assert r2.status_code == 200, r2.text
    assert "<summary>思考过程</summary>" not in r2.json()["content"]
    assert "正文" in r2.json()["content"]


def test_tool_args_and_output_truncated(app, client, h_admin1):
    _, _, exp_id = _create_exp(app, client, h_admin1, name="截断项目", goal_name="截断目标", serial=1)
    long_arg = "甲乙丙丁" * 200
    long_output = "输出内容" * 400
    _seed_events(app, exp_id, [
        {"type": "tool_call", "call_id": "c1", "name": "read_file",
         "args": {"path": "/data/train.py", "content": long_arg}},
        {"type": "tool_result", "call_id": "c1", "name": "read_file", "ok": True, "output": long_output},
    ])
    r = client.get(f"/api/v1/experiments/{exp_id}/agent-export", headers=h_admin1)
    assert r.status_code == 200, r.text
    content = r.json()["content"]
    assert content.count("…（已截断）") >= 2  # 参数与输出均被截断
    assert long_arg not in content
    assert long_output not in content
    # 截断后保留前缀：json 参数前 300 字符内的路径仍在
    assert '"/data/train.py"' in content
    assert "```json" in content
    assert "```text" in content


def test_tool_result_without_matching_call_rendered_standalone(app, client, h_admin1):
    _, _, exp_id = _create_exp(app, client, h_admin1, name="孤立结果项目", goal_name="孤立结果目标", serial=1)
    _seed_events(app, exp_id, [
        {"type": "tool_call", "call_id": "c1", "name": "run_bash", "args": {"command": "pwd"}},
        {"type": "tool_result", "call_id": "c1", "name": "run_bash", "ok": True, "output": "/data/orbit"},
        {"type": "tool_result", "call_id": "orphan-9", "name": "read_file", "ok": False,
         "output": "文件不存在：/data/missing.txt"},
    ])
    r = client.get(f"/api/v1/experiments/{exp_id}/agent-export", headers=h_admin1)
    assert r.status_code == 200, r.text
    content = r.json()["content"]
    # 匹配的结果挂在调用下，孤立的 tool_result 独立成节
    assert content.count("### 工具结果：") == 1
    assert "### 工具结果：read_file（失败）" in content
    assert "orphan-9" in content
    assert "文件不存在：/data/missing.txt" in content
    assert "/data/orbit" in content


def test_failed_tool_marked(app, client, h_admin1):
    _, _, exp_id = _create_exp(app, client, h_admin1, name="失败工具项目", goal_name="失败工具目标", serial=1)
    _seed_events(app, exp_id, [
        {"type": "tool_call", "call_id": "c2", "name": "run_bash", "args": {"command": "python train.py"}},
        {"type": "tool_result", "call_id": "c2", "name": "run_bash", "ok": False,
         "output": "ModuleNotFoundError: No module named 'torch'"},
    ])
    r = client.get(f"/api/v1/experiments/{exp_id}/agent-export", headers=h_admin1)
    assert r.status_code == 200, r.text
    content = r.json()["content"]
    assert "### 工具调用：run_bash" in content
    assert "- 状态：失败" in content
    assert "- 输出（失败）：" in content
    assert "ModuleNotFoundError" in content


def test_export_format_validation(app, client, h_admin1):
    _, _, exp_id = _create_exp(app, client, h_admin1, name="格式项目", goal_name="格式目标", serial=1)
    url = f"/api/v1/experiments/{exp_id}/agent-export"
    ok = client.get(url + "?format=markdown", headers=h_admin1)
    assert ok.status_code == 200, ok.text
    bad = client.get(url + "?format=json", headers=h_admin1)
    assert bad.status_code == 422, bad.text
    assert "仅支持 markdown" in bad.json()["detail"]


def test_export_permissions_and_not_found(app, client, h_admin1, h_admin2, h_member1):
    pid, gid, exp_id = _create_exp(app, client, h_admin1, name="权限项目", goal_name="权限目标", serial=1)
    url = f"/api/v1/experiments/{exp_id}/agent-export"

    # 未登录 401
    assert client.get(url).status_code == 401

    # 其他公司用户不可见 404
    assert client.get(url, headers=h_admin2).status_code == 404

    # 同公司成员未共享不可见 404；共享后可查看（与 _get_exp / GET /experiments/{id} 口径一致）
    assert client.get(url, headers=h_member1).status_code == 404
    share = client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})
    assert share.status_code == 200, share.text
    assert client.get(url, headers=h_member1).status_code == 200
    assert client.get(f"/api/v1/experiments/{exp_id}", headers=h_member1).status_code == 200

    # 实验不存在 404
    missing = client.get("/api/v1/experiments/999999/agent-export", headers=h_admin1)
    assert missing.status_code == 404
    assert missing.json()["detail"] == "实验不存在"
