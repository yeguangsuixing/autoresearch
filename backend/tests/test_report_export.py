"""实验报告 Markdown 导出：内容结构、区块渲染、权限与格式校验。"""

from __future__ import annotations

import json
import re
from datetime import datetime

from sqlalchemy import select

from app.models import AgentRun, Experiment, Goal, User
from app.services import report_export
from app.services import sim as sim_svc
from tests.conftest import create_project

C_WAKE = {"metric": "wake_rate", "scope": "single", "tests": ["唤醒测试集A"], "op": "ge", "value": 95}
C_FW = {"metric": "false_wake_count", "scope": "single", "tests": ["误唤醒测试集B"], "op": "le", "value": 5}


def _wake_project(client, headers, *, name="报告导出唤醒项目"):
    p = create_project(client, headers, name=name, task="语音唤醒", tests=[])
    pid = p["id"]
    for payload in (
        {"name": "唤醒测试集A", "path": "/data/test_wake", "kind": "wake"},
        {"name": "误唤醒测试集B", "path": "/data/test_fw", "kind": "false_wake"},
        {"name": "普通测试集C", "path": "/data/test_c"},
    ):
        r = client.post(f"/api/v1/projects/{pid}/tests", headers=headers, json=payload)
        assert r.status_code == 200, r.text
    return client.get(f"/api/v1/projects/{pid}", headers=headers).json()


def _create_goal(client, headers, pid, *, name="报告导出目标"):
    payload = {
        "project_id": pid, "name": name,
        "target": [95, None], "conditions": [C_WAKE, C_FW],
        "tests": [["唤醒测试集A", "/data/test_wake"], ["误唤醒测试集B", "/data/test_fw"]],
        "concurrency": 1,
    }
    r = client.post("/api/v1/goals", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return r.json()


def _create_exp(
    app, gid: int, *, serial=1, state="completed", t=10, length=10, kind=0,
    metrics=None, prev=None, result=None, test_metrics=None, parent=None,
) -> int:
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        snapshot = json.dumps(
            {"报告快照": sim_svc._report_config_snapshot(goal, goal.project)}, ensure_ascii=False,
        )
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=serial, kind=kind, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot=snapshot, state=state, t=t, length=length,
            metrics=metrics, prev=prev, result=result, test_metrics=test_metrics, parent=parent,
        )
        db.add(exp)
        db.commit()
        return exp.id


def _seed_agent_report(
    app, gid: int, serial: int, *, model="orbit-demo", report="模型回报正文：本次实验达到目标。",
    lesson="剪枝 20% 延迟下降明显", next_step="建议复验", latency_ms=1234,
) -> None:
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        user = db.scalars(select(User).where(User.email == "admin1@test.local")).first()
        db.add(AgentRun(
            firm_id=goal.firm_id, goal_id=goal.id, user_id=user.id, kind="experiment",
            provider=model, model=model, status="ok",
            result={
                "serial": serial, "report": report, "lesson": lesson, "next_step": next_step,
                "status": "刷新最佳",
            },
            latency_ms=latency_ms, created_at=datetime(2026, 12, 25, 0, 0, 0),
        ))
        db.commit()


def _rich_endpoint_exp(app, client, headers):
    project = _wake_project(client, headers)
    goal = _create_goal(client, headers, project["id"])
    _create_exp(app, goal["id"], serial=2, metrics=[95.0, 6], result="刷新最佳")
    exp_id = _create_exp(
        app, goal["id"], serial=3, metrics=[96.5, 4], prev=[95.0, 6], result="刷新最佳", parent=2,
        test_metrics={"唤醒测试集A": {"wake_rate": 96.5}, "误唤醒测试集B": {"false_wake_count": 4}},
    )
    return project, goal, exp_id

def test_export_report_markdown_structure(app, client, h_admin1):
    project, goal, exp_id = _rich_endpoint_exp(app, client, h_admin1)
    r = client.get(f"/api/v1/experiments/{exp_id}/report/export", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert set(data) >= {"filename", "content", "format", "section_count"}
    assert data["format"] == "markdown"
    assert re.fullmatch(rf"goal-{goal['id']}-exp-3-report-\d{{8}}-\d{{4}}\.md", data["filename"]), data["filename"]
    content = data["content"]
    assert content.startswith(f"# 实验报告 · EXP-3 · {project['name']} / 报告导出目标")
    assert content.endswith("\n")

    # 头部元信息
    meta_line = content.splitlines()[2]
    assert "状态：刷新最佳" in meta_line
    assert "模式：模拟模式" in meta_line
    assert "时间：" in meta_line and "耗时：" in meta_line
    assert "类别：" in meta_line and "来源：" in meta_line

    # 关键指标（含相对来源的差值）
    assert "## 关键指标" in content
    assert "| 指标 | 当前值 | 来源值 | 变化 |" in content
    assert "| 唤醒率 | 96.50% | 95.00% | +1.50 pp |" in content
    assert "| 误唤醒次数 | 4 | 6 | -2 |" in content

    # 目标条件核对
    assert "## 目标条件核对" in content
    assert "| 条件 | 要求 | 最佳实测 | 结果 |" in content
    assert "| 唤醒测试集A 唤醒率 | 唤醒测试集A 唤醒率 ≥ 95% | 96.50% | ✓ 满足 |" in content
    assert "| 误唤醒测试集B 误唤醒次数 | 误唤醒测试集B 误唤醒次数 ≤ 5 | 4 | ✓ 满足 |" in content

    # 按测试集指标（测试集列带类型标签）
    assert "## 按测试集指标" in content
    assert "| 测试集 | 唤醒率 % | 误唤醒次数 |" in content
    assert "| 唤醒测试集A（唤醒测试集） | 96.50% | — |" in content
    assert "| 误唤醒测试集B（误唤醒测试集） | — | 4 |" in content

    # 各章节标题（含作者标注）
    assert "## 一、实验背景与动机（协调者 Agent）" in content
    assert "## 四、实验方案与具体改动（执行者 Agent）" in content
    assert "## 七、复核结论与经验沉淀（协调者复核）" in content

    report = client.get(f"/api/v1/experiments/{exp_id}/report", headers=h_admin1).json()
    assert data["section_count"] == len(report["sections"])
    for sec in report["sections"]:
        assert sec["title"] in content


def test_export_content_matches_report_including_agent_report(app, client, h_admin1):
    project, goal, exp_id = _rich_endpoint_exp(app, client, h_admin1)
    _seed_agent_report(app, goal["id"], 3)

    report = client.get(f"/api/v1/experiments/{exp_id}/report", headers=h_admin1).json()
    r = client.get(f"/api/v1/experiments/{exp_id}/report/export?format=markdown", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    content = data["content"]

    assert report["agent_report"] is not None
    assert data["section_count"] == len(report["sections"])
    assert all(sec["key"] != "agent-report" for sec in report["sections"])
    summary_section = next(s for s in report["sections"] if s["key"] == "summary")
    agent_block = next(b for b in summary_section["blocks"] if b.get("type") == "agent_report")
    assert agent_block["title"] == "执行者 Agent 回报（模型生成）"
    assert "### 执行者 Agent 回报（模型生成）" in content
    assert "模型 orbit-demo · 1234 ms · 2026-12-25 08:00:00" in content
    assert "模型回报正文：本次实验达到目标。" in content
    assert "**写入知识库的经验：**剪枝 20% 延迟下降明显" in content
    assert "**下一步建议：**建议复验" in content
    # 报告中的每个章节与决定性正文均在导出内容中出现
    for sec in report["sections"]:
        assert sec["title"] in content
    assert report["agent_report"]["report"] in content

    # build_report_payload 与 GET /report 返回体完全相同
    with app.state.session_factory() as db:
        goal_row = db.get(Goal, goal["id"])
        exp_row = db.get(Experiment, exp_id)
        payload = report_export.build_report_payload(db, goal_row, exp_row)
    assert payload == report


def test_export_format_validation(app, client, h_admin1):
    _, _, exp_id = _rich_endpoint_exp(app, client, h_admin1)
    url = f"/api/v1/experiments/{exp_id}/report/export"
    ok = client.get(url + "?format=markdown", headers=h_admin1)
    assert ok.status_code == 200, ok.text
    assert ok.json()["format"] == "markdown"
    bad = client.get(url + "?format=json", headers=h_admin1)
    assert bad.status_code == 422, bad.text
    assert "仅支持 markdown" in bad.json()["detail"]


def test_export_permissions_and_not_found(app, client, h_admin1, h_admin2, h_member1):
    project, _, exp_id = _rich_endpoint_exp(app, client, h_admin1)
    url = f"/api/v1/experiments/{exp_id}/report/export"

    # 未登录 401
    assert client.get(url).status_code == 401
    # 其他公司用户不可见 404
    assert client.get(url, headers=h_admin2).status_code == 404
    # 同公司成员未共享不可见 404；共享后与 GET /report 口径一致可查看
    assert client.get(url, headers=h_member1).status_code == 404
    assert client.get(f"/api/v1/experiments/{exp_id}/report", headers=h_member1).status_code == 404
    share = client.patch(f"/api/v1/projects/{project['id']}/share", headers=h_admin1, json={"share": True})
    assert share.status_code == 200, share.text
    assert client.get(url, headers=h_member1).status_code == 200
    assert client.get(f"/api/v1/experiments/{exp_id}/report", headers=h_member1).status_code == 200

    # 实验不存在 404
    missing = client.get("/api/v1/experiments/999999/report/export", headers=h_admin1)
    assert missing.status_code == 404
    assert missing.json()["detail"] == "实验不存在"

def _rich_report() -> dict:
    return {
        "mode": "sim",
        "project_name": "富区块项目",
        "goal_name": "富区块目标",
        "metric_names": ["准确率 %", "F1 %"],
        "metric_defs": [
            {"key": "accuracy", "label": "准确率 %", "format": "percent", "decimals": 2, "direction": "ge"},
            {"key": "f1", "label": "F1 %", "format": "percent", "decimals": 2, "direction": "ge"},
        ],
        "header": {
            "serial": 12, "status": "完成", "live": False, "unstarted": False,
            "benchmark": "当前最佳方案", "time": "第 3 天 08:00", "duration": "5 分钟",
            "parent_label": "EXP-2", "metrics": [92.5, None], "prev": [91.0, None],
        },
        "experiment": {"serial": 12, "kind_name": "剪枝实验", "mode": "sim"},
        "sections": [
            {
                "key": "rich", "title": "一、章节", "author": "coordinator",
                "blocks": [
                    {"type": "p", "text": "段落正文第一段。"},
                    {"type": "list", "items": ["条目甲", "条目乙"]},
                    {
                        "type": "refs",
                        "items": [
                            {
                                "name": "来源实验", "status": "刷新最佳", "kind": "剪枝", "is_parent": True,
                                "serial": 2, "metrics_text": "准确率 95.00%", "borrow": "继承代码与配置",
                                "exp_id": 11,
                            },
                            {
                                "name": "借鉴实验", "status": "未超越", "kind": None, "is_parent": False,
                                "serial": 1, "metrics_text": "准确率 93.00%", "borrow": "参考参数区间",
                            },
                        ],
                    },
                    {"type": "diff", "lines": ["--- a/train.py", "+++ b/train.py", "-lr = 0.001", "+lr = 0.0005"]},
                    {"type": "review", "text": "请在变更审阅中查看逐文件改动。"},
                    {"type": "md", "title": "人工指导", "text": "**加粗** 指导正文\n\n- 列表项"},
                    {"type": "kv", "title": "关键超参数", "rows": [["lr", "0.0005"], ["batch_size", "32"]]},
                    {
                        "type": "table", "title": "数据划分", "headers": ["名称", "说明"],
                        "rows": [["a|b", "第一行\n第二行"], ["c", "x|y"]],
                    },
                    {"type": "table", "title": "空表", "headers": [], "rows": [["不应出现"]]},
                    {"type": "code", "title": "复现命令", "text": "python train.py\n```bash\necho hi\n```"},
                    {
                        "type": "metrics_table",
                        "headers": ["指标", "来源方案值", "本次结果", "变化", "项目目标", "判定"],
                        "rows": [["准确率", "95%", "96%", "+1", "96%", "达标", "第七列秘密"]],
                    },
                    {"type": "curve", "metric": "准确率", "target": 96.0, "points": [{"val": 90.0}, {"val": 92.5}]},
                    {"type": "progress", "stage": "训练中", "value": 60},
                    {
                        "type": "failure", "title": "执行失败", "stage": "数据加载 / 初始化",
                        "text": "RuntimeError: 数据目录不存在\n退出码 1",
                    },
                    {"type": "log", "title": "训练日志", "lines": ["epoch 1 loss=0.5", "epoch 2 loss=0.3"]},
                    {
                        "type": "downstream",
                        "items": [
                            {"exp_id": 21, "serial": 5, "kind": "剪枝", "live": True},
                            {"exp_id": 22, "serial": 6, "kind": "量化", "live": False},
                        ],
                        "total": 2,
                    },
                    {
                        "type": "agent_report", "model": "orbit-demo", "latency_ms": 1200,
                        "created_at": "2026-12-25 08:00:00", "text": "模型回报正文。",
                        "lesson": "经验条目", "next_step": "下一步建议",
                    },
                    {
                        "type": "prompt", "title": "任务书 Prompt 快照",
                        "text": "你是执行者 Agent。\n```\n任务书正文\n```",
                    },
                    {"type": "domain", "domain": 0, "has_metrics": True},
                    {"type": "unknown_widget", "text": "不应渲染的未知区块"},
                    {"type": "domain"},
                ],
            },
            {"key": "tail", "title": "二、无作者章节", "author": None, "blocks": [{"type": "p", "text": "收尾段落。"}]},
        ],
    }


def test_render_rich_blocks_markdown():
    report = _rich_report()
    content = report_export.render_report_markdown(report)

    assert content.startswith("# 实验报告 · EXP-12 · 富区块项目 / 富区块目标\n\n")
    assert (
        "状态：完成 · 模式：模拟模式 · 时间：第 3 天 08:00 · 耗时：5 分钟 · 类别：剪枝实验"
        " · 来源：EXP-2 · 基准：当前最佳方案"
    ) in content

    # 关键指标表格
    assert "## 关键指标" in content
    assert "| 准确率 | 92.50% | 91.00% | +1.50 pp |" in content
    assert "| F1 | — | — | — |" in content

    # 章节标题与作者标注
    assert "## 一、章节（协调者 Agent）" in content
    assert "## 二、无作者章节\n\n收尾段落。" in content

    # 段落、列表、引用卡片
    assert "段落正文第一段。" in content
    assert "- 条目甲\n- 条目乙" in content
    assert "### 来源实验" in content
    assert "状态：刷新最佳 · 类型：剪枝 · 主继承" in content
    assert "准确率 95.00%" in content
    assert "**直接继承：**继承代码与配置" in content
    assert "### 借鉴实验" in content
    assert "状态：未超越" in content
    assert "**借鉴成果：**参考参数区间" in content

    # diff / review / md
    assert "```diff\n--- a/train.py\n+++ b/train.py\n-lr = 0.001\n+lr = 0.0005\n```" in content
    assert "请在变更审阅中查看逐文件改动。" in content
    assert "### 人工指导\n\n**加粗** 指导正文" in content

    # kv / table（含管道与换行转义、空表跳过）
    assert "### 关键超参数" in content
    assert "| 项目 | 内容 |\n| --- | --- |\n| lr | 0.0005 |\n| batch_size | 32 |" in content
    assert "### 数据划分" in content
    assert "| 名称 | 说明 |\n| --- | --- |\n| a\\|b | 第一行 第二行 |\n| c | x\\|y |" in content
    assert "空表" not in content and "不应出现" not in content

    # code：内容含 ``` 时使用更长的围栏
    assert "### 复现命令" in content
    assert "````\npython train.py\n```bash\necho hi\n```\n````" in content

    # metrics_table：只渲染前 6 列
    assert "| 指标 | 来源方案值 | 本次结果 | 变化 | 项目目标 | 判定 |" in content
    assert "| 准确率 | 95% | 96% | +1 | 96% | 达标 |" in content
    assert "第七列秘密" not in content

    # curve / progress / failure / log
    assert "曲线：准确率 · 目标：96 · 数据点：2 · 末点：92.5" in content
    assert "训练中：60%" in content
    assert "### 执行失败" in content
    assert "失败阶段：数据加载 / 初始化" in content
    assert "RuntimeError: 数据目录不存在\n退出码 1" in content
    assert "### 训练日志\n\n```\nepoch 1 loss=0.5\nepoch 2 loss=0.3\n```" in content

    # downstream / agent_report / prompt / domain / 未知区块
    assert "- EXP-5 · 剪枝（运行中）\n- EXP-6 · 量化" in content
    assert "共 2 个后续实验直接继承或引用了本实验。" in content
    assert "模型 orbit-demo · 1200 ms · 2026-12-25 08:00:00" in content
    assert "模型回报正文。" in content
    assert "**写入知识库的经验：**经验条目" in content
    assert "**下一步建议：**下一步建议" in content
    assert "<details>\n<summary>任务书 Prompt 快照</summary>" in content
    assert "任务书正文" in content
    assert "</details>" in content
    assert "领域样本预览（合成音频 / 几何示意）未包含在 Markdown 导出中。" in content
    assert "不应渲染的未知区块" not in content


def test_render_unknown_block_without_crash():
    report = {
        "header": {"serial": 2, "status": "运行中", "live": True},
        "experiment": {"serial": 2},
        "sections": [{
            "key": "only", "title": "章节", "author": None,
            "blocks": [
                {"type": "future_block", "payload": {"nested": [1, 2, 3]}},
                {"type": None},
                {"no_type": True},
                {"type": "p", "text": "仍可渲染的段落"},
            ],
        }],
    }
    content = report_export.render_report_markdown(report)
    assert "## 章节\n\n仍可渲染的段落" in content
    assert "future_block" not in content


def test_render_empty_report_is_valid_markdown():
    report = {
        "mode": "real",
        "project_name": "空项目",
        "goal_name": "空目标",
        "header": {
            "serial": 7, "status": "completed", "live": True, "unstarted": True,
            "time": "08:00", "duration": "3 分钟", "parent_label": "项目基线",
            "benchmark": None, "metrics": None, "prev": [],
        },
        "experiment": {"kind_name": "真实方向", "mode": "real"},
        "sections": [],
    }
    content = report_export.render_report_markdown(report)
    assert content.startswith("# 实验报告 · EXP-7 · 空项目 / 空目标\n\n")
    assert "状态：运行中 · 模式：真实训练 · 时间：08:00 · 耗时：3 分钟 · 类别：真实方向 · 来源：项目基线" in content
    assert "本次实验未启动" in content
    assert "## " not in content
    assert content.endswith("\n")