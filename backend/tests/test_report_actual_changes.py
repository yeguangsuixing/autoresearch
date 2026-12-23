"""实验报告第四部分 / 变更审阅使用实验 Agent 真实改动（trace 事件）的测试。"""

from __future__ import annotations

import json

from app.models import Experiment, Goal
from app.services import experiment_trace
from app.services.dirs_data import DIRS
from tests.conftest import create_goal, create_project

TEMPLATE = DIRS[0][2]  # 视觉领域 · 学习率衰减：模板 diff 含 warmup_epochs
SUMMARY_TITLE = "实验 Agent 在工作目录中的改动记录"


def _make_exp(app, client, headers, *, env_id=None, workspace_note=None, kind=2) -> tuple[int, int]:
    project = create_project(client, headers, name="真实改动项目")
    goal_dto = create_goal(
        client, headers, project["id"], name="真实改动目标", target=[99.9, None, None], concurrency=1
    )
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=kind, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书：测试实验", state="completed", t=10, length=10,
            metrics=[92.0, 90.0, 14.0], prev=[91.0, 90.0, 14.0], result="刷新最佳",
            workspace="/data/work/exp-000001", workspace_note=workspace_note,
            env_id=env_id, remote_dir="/data/work/exp-000001",
            remote_command="cd /data/work/exp-000001 && python train.py --config config.yaml",
            remote_exit=0, remote_status="exited",
            remote_log="epoch 1/10 loss=0.5\ntraining done\n",
        )
        db.add(exp)
        db.commit()
        return goal.id, exp.id


def _add_trace(app, goal_id: int, exp_id: int, events: list[tuple[str, dict]], *, summary: str = "已修改 config.yaml 并新建 orbit_metrics.py。") -> None:
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        if summary is not None:
            experiment_trace.start_session(
                db, firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp_id,
                model="mock-model", context={},
            )
        for kind, data in events:
            experiment_trace.append_event(db, exp_id, kind, **data)
        if summary is not None:
            experiment_trace.finish_session(db, exp_id, status="done", summary=summary)


def _standard_events() -> list[tuple[str, dict]]:
    return [
        ("tool_call", {"call_id": "c1", "name": "edit_file", "args": {
            "path": "config.yaml", "old_string": "lr: 0.001", "new_string": "lr: 0.0005", "replace_all": False,
        }}),
        ("tool_result", {"call_id": "c1", "name": "edit_file", "ok": True, "output": "修改 config.yaml：替换 1 处"}),
        ("tool_call", {"call_id": "c2", "name": "write_file", "args": {
            "path": "orbit_metrics.py", "content": "import json\nprint('metrics')\n",
        }}),
        ("tool_result", {"call_id": "c2", "name": "write_file", "ok": True, "output": "新建 orbit_metrics.py（2 行）"}),
        ("tool_call", {"call_id": "c3", "name": "run_bash", "args": {"command": "python -m py_compile orbit_metrics.py"}}),
        ("tool_result", {"call_id": "c3", "name": "run_bash", "ok": True, "output": ""}),
        ("tool_call", {"call_id": "c4", "name": "run_bash", "args": {"command": "ls missing_dir"}}),
        ("tool_result", {"call_id": "c4", "name": "run_bash", "ok": False, "output": "ls: cannot access 'missing_dir'"}),
        ("tool_call", {"call_id": "c5", "name": "edit_file", "args": {
            "path": "train.py", "old_string": "x = 1", "new_string": "x = 2",
        }}),
        ("tool_result", {"call_id": "c5", "name": "edit_file", "ok": False, "output": "文件不存在：train.py"}),
    ]


def _plan_blocks(client, headers, exp_id: int) -> list[dict]:
    r = client.get(f"/api/v1/experiments/{exp_id}/report", headers=headers)
    assert r.status_code == 200, r.text
    section = next(s for s in r.json()["sections"] if s["key"] == "plan")
    assert section["title"] == "四、实验方案与具体改动"
    return section["blocks"]


def _plan_text(blocks: list[dict]) -> str:
    return json.dumps(blocks, ensure_ascii=False)


# ---------------------------------------------------------------- 1) 有 trace：真实文件 / diff / 命令
def test_report_plan_uses_actual_tool_changes(client, h_admin1, app):
    goal_id, exp_id = _make_exp(app, client, h_admin1, env_id=999999)
    _add_trace(app, goal_id, exp_id, _standard_events())

    blocks = _plan_blocks(client, h_admin1, exp_id)
    text = _plan_text(blocks)
    # 首段说明来自实际工具调用记录
    assert any(b["type"] == "p" and "实际工具调用记录" in b["text"] for b in blocks)
    # 文件摘要列表
    lst = next(b for b in blocks if b["type"] == "list")
    assert "修改 config.yaml（1 次修改，+1 / −1 行）" in lst["items"]
    assert "新建 orbit_metrics.py（2 行）" in lst["items"]
    assert any(item.startswith("失败：修改 train.py（文件不存在：train.py）") for item in lst["items"])
    # 真实 diff 行
    diff = next(b for b in blocks if b["type"] == "diff")
    assert diff["lines"][:3] == ["# config.yaml", "-lr: 0.001", "+lr: 0.0005"]
    assert "# orbit_metrics.py" in diff["lines"]
    assert "+import json" in diff["lines"] and "+print('metrics')" in diff["lines"]
    # 真实命令（失败标记）
    log = next(b for b in blocks if b["type"] == "log")
    assert log["title"] == "执行过的命令（run_bash）"
    assert "$ python -m py_compile orbit_metrics.py" in log["lines"]
    assert "$ ls missing_dir（失败）" in log["lines"]
    # workspace_note / 会话总结仍以 prompt block 出现
    prompt = next(b for b in blocks if b["type"] == "prompt" and b["title"] == SUMMARY_TITLE)
    assert prompt["text"] == "已修改 config.yaml 并新建 orbit_metrics.py。"
    # 不含 DIRS 模板文案
    assert "warmup_epochs" not in text
    assert TEMPLATE["changes"][0] not in text
    assert "scheduler：StepLR → CosineAnnealingLR" not in text
    # 任务书快照保留
    assert any(b["type"] == "prompt" and b["title"] == "派发任务书 Prompt 快照" for b in blocks)


def test_actual_changes_aggregates_truncates_and_limits(app, client, h_admin1):
    goal_id, exp_id = _make_exp(app, client, h_admin1)
    long_content = "\n".join(f"line_{i}" for i in range(130)) + "\n"
    events: list[tuple[str, dict]] = [
        ("tool_call", {"call_id": "e1", "name": "edit_file", "args": {
            "path": "config.yaml", "old_string": "lr: 0.001", "new_string": "lr: 0.002",
        }}),
        ("tool_result", {"call_id": "e1", "name": "edit_file", "ok": True, "output": "修改 config.yaml：替换 1 处"}),
        ("tool_call", {"call_id": "e2", "name": "edit_file", "args": {
            "path": "config.yaml", "old_string": "batch: 32", "new_string": "batch: 16",
        }}),
        ("tool_result", {"call_id": "e2", "name": "edit_file", "ok": True, "output": "修改 config.yaml：替换 1 处"}),
        ("tool_call", {"call_id": "e3", "name": "write_file", "args": {"path": "big.py", "content": long_content}}),
        ("tool_result", {"call_id": "e3", "name": "write_file", "ok": True, "output": "新建 big.py（130 行）"}),
        ("tool_call", {"call_id": "e4", "name": "write_file", "args": {"path": "bad.py", "content": "x"}}),
        ("tool_result", {"call_id": "e4", "name": "write_file", "ok": False, "output": "写入失败：权限不足"}),
    ]
    for i in range(35):
        cmd = "echo " + ("x" * 400 if i == 34 else str(i))
        events.append(("tool_call", {"call_id": f"b{i}", "name": "run_bash", "args": {"command": cmd}}))
        events.append(("tool_result", {"call_id": f"b{i}", "name": "run_bash", "ok": True, "output": ""}))
    _add_trace(app, goal_id, exp_id, events)

    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        changes = experiment_trace.actual_changes(db, exp)

    assert changes["available"] is True
    files = {f["path"]: f for f in changes["files"]}
    assert list(files) == ["config.yaml", "big.py"]
    cfg = files["config.yaml"]
    assert cfg["edits"] == 2 and cfg["additions"] == 2 and cfg["deletions"] == 2
    assert cfg["lines"] == [
        "-lr: 0.001", "+lr: 0.002", "-batch: 32", "+batch: 16",
    ]
    big = files["big.py"]
    assert big["additions"] == 130 and big["written_lines"] == 130
    assert len(big["lines"]) == 121  # 120 行 + 截断说明
    assert big["lines"][0] == "+line_0"
    assert "共 130 行，已截断" in big["lines"][-1]
    assert changes["failed"] == [{"path": "bad.py", "tool": "write_file", "reason": "写入失败：权限不足"}]
    assert len(changes["commands"]) == 30  # 只保留最近 30 条
    assert changes["commands"][0]["command"] == "echo 5"
    # 超长命令截断到 300 字符 + 省略号
    assert changes["commands"][-1]["command"].endswith("…")
    assert len(changes["commands"][-1]["command"]) == 301


# ---------------------------------------------------------------- 2) 无 trace 但有 workspace_note
def test_report_without_trace_uses_workspace_note_only(client, h_admin1, app):
    note = "已修改 config.yaml：lr 0.001 → 0.0005"
    for env_id in (None, 999999):
        _goal_id, exp_id = _make_exp(app, client, h_admin1, env_id=env_id, workspace_note=note)
        blocks = _plan_blocks(client, h_admin1, exp_id)
        text = _plan_text(blocks)
        assert any(b["type"] == "p" and "未保存工具级改动明细" in b["text"] for b in blocks)
        prompt = next(b for b in blocks if b["type"] == "prompt" and b["title"] == SUMMARY_TITLE)
        assert prompt["text"] == note
        assert not any(b["type"] == "diff" for b in blocks)
        assert "warmup_epochs" not in text
        assert TEMPLATE["changes"][0] not in text
        assert TEMPLATE["diff"][0] not in [ln for b in blocks if b["type"] == "diff" for ln in b.get("lines", [])]


def test_real_report_without_trace_or_note_has_no_template(client, h_admin1, app):
    _goal_id, exp_id = _make_exp(app, client, h_admin1, env_id=999999)
    blocks = _plan_blocks(client, h_admin1, exp_id)
    text = _plan_text(blocks)
    assert any(b["type"] == "p" and "未记录到工作区 Agent 的工具调用与改动明细" in b["text"] for b in blocks)
    assert not any(b["type"] == "diff" for b in blocks)
    assert not any(b["type"] == "list" for b in blocks)
    assert "warmup_epochs" not in text
    assert TEMPLATE["changes"][0] not in text
    assert any(b["type"] == "prompt" and b["title"] == "派发任务书 Prompt 快照" for b in blocks)


# ---------------------------------------------------------------- 3) 纯模拟：保留模板并标注
def test_sim_report_without_trace_keeps_template_with_label(client, h_admin1, app):
    _goal_id, exp_id = _make_exp(app, client, h_admin1, env_id=None)
    blocks = _plan_blocks(client, h_admin1, exp_id)
    first_p = next(b for b in blocks if b["type"] == "p")
    assert "模拟实验" in first_p["text"] and "并非真实工具改动" in first_p["text"]
    lst = next(b for b in blocks if b["type"] == "list")
    assert lst["items"] == TEMPLATE["changes"]
    diff = next(b for b in blocks if b["type"] == "diff")
    assert diff["lines"] == TEMPLATE["diff"]
    assert "warmup_epochs" in _plan_text(blocks)


# ---------------------------------------------------------------- 4) 变更审阅
def test_review_uses_actual_changes_or_empty_for_real(client, h_admin1, app):
    # 有 trace 的真实实验 → 真实文件与 hunk
    goal_id, exp_id = _make_exp(app, client, h_admin1, env_id=999999)
    _add_trace(app, goal_id, exp_id, _standard_events())
    actual = client.get(f"/api/v1/experiments/{exp_id}/review?scope=actual", headers=h_admin1).json()
    assert [f["path"] for f in actual["files"]] == ["config.yaml", "orbit_metrics.py"]
    assert actual["stats"]["total_files"] == 2
    assert actual["stats"]["total_additions"] == 3 and actual["stats"]["total_deletions"] == 1
    assert actual["selected"]["path"] == "config.yaml"
    hunk = actual["selected"]["hunks"][0]
    assert hunk["removed"] == ["-lr: 0.001"]
    assert hunk["added"] == ["+lr: 0.0005"]
    second = client.get(
        f"/api/v1/experiments/{exp_id}/review?scope=actual&file=1", headers=h_admin1
    ).json()
    assert second["selected"]["path"] == "orbit_metrics.py"
    assert second["selected"]["additions"] == 2

    # 无 trace 的真实实验 → 空列表（不再展示模板）
    _goal2, real_id = _make_exp(app, client, h_admin1, env_id=999999)
    empty = client.get(f"/api/v1/experiments/{real_id}/review?scope=actual", headers=h_admin1).json()
    assert empty["files"] == [] and empty["stats"]["files"] == 0 and empty["selected"] is None

    # 无 trace 的纯模拟实验 → 保留模板
    _goal3, sim_id = _make_exp(app, client, h_admin1, env_id=None)
    sim = client.get(f"/api/v1/experiments/{sim_id}/review?scope=actual", headers=h_admin1).json()
    assert sim["stats"]["files"] >= 1
    assert sim["files"][0]["path"] == "configs/train.yaml"
    assert sim["stats"]["additions"] > 0


def test_build_review_without_db_stays_compatible(client, h_admin1, app):
    # 直接调用 build_review(db=None) 时按无 trace 处理：真实为空、模拟用模板
    from app.services.reports import build_review

    goal_id, exp_id = _make_exp(app, client, h_admin1, env_id=999999)
    _add_trace(app, goal_id, exp_id, _standard_events())
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = db.get(Experiment, exp_id)
        review = build_review(goal, exp, "actual")
        assert review["scope"] == "actual" and review["files"] == []

    _goal2, sim_id = _make_exp(app, client, h_admin1, env_id=None)
    with app.state.session_factory() as db:
        goal2 = db.get(Goal, _goal2)
        sim_exp = db.get(Experiment, sim_id)
        sim_review = build_review(goal2, sim_exp, "actual")
        assert sim_review["stats"]["files"] >= 1


# ---------------------------------------------------------------- 5) 关键执行参数不编造
def test_real_report_key_params_have_no_fabricated_seed(client, h_admin1, app):
    goal_id, exp_id = _make_exp(app, client, h_admin1, env_id=999999)
    _add_trace(app, goal_id, exp_id, _standard_events())
    blocks = _plan_blocks(client, h_admin1, exp_id)
    kv = next(b for b in blocks if b["type"] == "kv" and b.get("title") == "关键执行参数")
    rows = {row[0]: row[1] for row in kv["rows"]}
    assert "随机种子" not in rows
    assert "执行脚本" not in rows
    assert rows["训练设备"] == "CPU"
    assert rows["远端工作目录"] == "/data/work/exp-000001"
    assert rows["执行命令"] == "cd /data/work/exp-000001 && python train.py --config config.yaml"
    assert rows["环境激活命令"] == "—"
    assert "训练环境" in rows
    # 无远端命令时显示未记录，而不是编造命令
    _goal2, exp2 = _make_exp(app, client, h_admin1, env_id=999999)
    with app.state.session_factory() as db:
        row = db.get(Experiment, exp2)
        row.remote_command = None
        db.commit()
    blocks2 = _plan_blocks(client, h_admin1, exp2)
    kv2 = next(b for b in blocks2 if b["type"] == "kv" and b.get("title") == "关键执行参数")
    rows2 = {r[0]: r[1] for r in kv2["rows"]}
    assert rows2["执行命令"] == "—（未记录）"
    assert "随机种子" not in rows2
