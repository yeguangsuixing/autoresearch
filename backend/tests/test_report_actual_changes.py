"""实验报告第四部分 / 变更审阅使用实验 Agent 真实改动（trace 事件）的测试。"""

from __future__ import annotations

import json

from app.models import Experiment, Goal
from app.services import experiment_trace
from app.services import sim as sim_svc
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
        snapshot = _snapshot_with_context({"报告快照": sim_svc._report_config_snapshot(goal, goal.project)})
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=kind, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot=snapshot, state="completed", t=10, length=10,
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
    # 只给改动概况 + 审阅入口，不再罗列文件与 diff
    assert not any(b["type"] == "list" for b in blocks)
    assert not any(b["type"] == "diff" for b in blocks)
    summary_p = next(b for b in blocks if b["type"] == "p" and "改动 2 个文件" in b["text"])
    assert "1 项失败" in summary_p["text"]
    assert "展开变更审阅" in summary_p["text"]
    review = next(b for b in blocks if b["type"] == "review")
    assert "逐文件改动" in review["text"]
    # 变更明细不再出现在报告区块里（Prompt 快照本身不含 diff 行）
    assert not any("lr: 0.001" in str(b.get("lines") or []) for b in blocks)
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
    assert actual["mode"] == "real" and actual["simulated"] is False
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
    assert empty["mode"] == "real" and empty["simulated"] is False
    assert empty["files"] == [] and empty["stats"]["files"] == 0 and empty["selected"] is None

    # 无 trace 的纯模拟实验 → 保留模板，但明确标注为模拟模板
    _goal3, sim_id = _make_exp(app, client, h_admin1, env_id=None)
    sim = client.get(f"/api/v1/experiments/{sim_id}/review?scope=actual", headers=h_admin1).json()
    assert sim["mode"] == "sim" and sim["simulated"] is True
    assert "模拟模板" in sim["note"] and "非真实改动" in sim["note"]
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
        assert review["mode"] == "real" and review["simulated"] is False

    _goal2, sim_id = _make_exp(app, client, h_admin1, env_id=None)
    with app.state.session_factory() as db:
        goal2 = db.get(Goal, _goal2)
        sim_exp = db.get(Experiment, sim_id)
        sim_review = build_review(goal2, sim_exp, "actual")
        assert sim_review["stats"]["files"] >= 1
        assert sim_review["mode"] == "sim" and sim_review["simulated"] is True

    # _parse_diff_lines 不再写死 configs/experiment.yaml 路径
    from app.services.reports import _parse_diff_lines
    fallback = _parse_diff_lines(["-a", "+b"])
    assert fallback[0]["path"] != "configs/experiment.yaml"


def test_overview_trend_marks_real_experiments(client, h_admin1, app):
    _goal_id, _exp_id = _make_exp(app, client, h_admin1, env_id=999999)
    ov = client.get("/api/v1/overview", headers=h_admin1).json()
    goal = next(g for g in ov["goals"] if g["id"] == _goal_id)
    assert goal["trend"]
    item = next(t for t in goal["trend"] if t["serial"] == 1)
    assert item["mode"] == "real" and item["env_id"] == 999999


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


# ---------------------------------------------------------------- 6) 真实模式：报告只用实际数据，不套模板 / 不编造


def _wake_report_goal(client, headers, app, *, name="真实报告唤醒项目"):
    p = create_project(client, headers, name=name, task="语音唤醒", tests=[])
    pid = p["id"]
    for tname, tpath, kind in (
        ("唤醒测试集A", "/data/test_wake", "wake"),
        ("误唤醒测试集B", "/data/test_fw", "false_wake"),
    ):
        r = client.post(f"/api/v1/projects/{pid}/tests", headers=headers, json={"name": tname, "path": tpath, "kind": kind})
        assert r.status_code == 200, r.text
    payload = {
        "project_id": pid, "name": "唤醒真实报告目标", "target": [97, 4],
        "tests": [["唤醒测试集A", "/data/test_wake"], ["误唤醒测试集B", "/data/test_fw"]],
        "concurrency": 1,
    }
    r = client.post("/api/v1/goals", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "唤醒真实报告目标", r.json().get("name")
    gid = r.json()["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.guide = "优先保证误唤醒不超标"
        goal.brief = "目标 brief：在保持误唤醒受控的前提下提高唤醒率"
        # 直接写入规范化后的目标条件（与 _normalize_conditions 结构一致）
        goal.conditions = [
            {"id": "c1", "metric": "false_wake_count", "metric_label": "误唤醒次数", "scope": "single",
             "tests": ["误唤醒测试集B"], "op": "le", "value": 5.0, "unit": "次"},
            {"id": "c2", "metric": "wake_rate", "metric_label": "唤醒率", "scope": "single",
             "tests": ["唤醒测试集A"], "op": "ge", "value": 96.0, "unit": "%"},
        ]
        db.commit()
    return gid


def _seed_real_wake_experiments(
    app, gid, *, with_idea=True, prompt_snapshot="", remote_command=None, knowledge=True,
    warm=False, with_tests=True, dataset=None,
):
    from app.models import AgentRun, KnowledgeEntry

    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        owner_id = goal.project.owner_id
        if not with_tests:
            goal.tests = []
        exp1 = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, parent=0, refs_list=[],
            slot=1, device="CPU", dataset={"ver": 1, "rows": []}, tests=goal.tests,
            prompt_snapshot="", warm=False, state="completed", t=10, length=10,
            metrics=[90.0, 6.0],
            test_metrics={"唤醒测试集A": {"wake_rate": 90.0}, "误唤醒测试集B": {"false_wake_count": 6.0}},
            prev=[None, None], result="刷新最佳", note="首个实验",
            env_id=999999, remote_dir="/data/work/exp-000001",
            remote_command="cd /data/work/exp-000001 && python train.py --seed 111", remote_exit=0, remote_status="exited",
        )
        db.add(exp1)
        db.flush()
        exp2 = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=2, kind=0, parent=1, refs_list=[],
            slot=1, device="CPU",
            dataset=dataset if dataset is not None else {"ver": 1, "rows": [["自定义训练集", "语音", "/data/custom_train", 4, 0, ""]]},
            tests=goal.tests if with_tests else [], prompt_snapshot=prompt_snapshot,
            warm=warm, state="completed", t=10, length=10,
            metrics=[98.0, 3.0],
            test_metrics={"唤醒测试集A": {"wake_rate": 98.0}, "误唤醒测试集B": {"false_wake_count": 3.0}},
            prev=[90.0, 6.0], result="刷新最佳", note="刷新最佳 · 唤醒率 90.00% → 98.00%",
            env_id=999999, remote_dir="/data/work/exp-000002", remote_command=remote_command,
            remote_exit=0, remote_status="exited", remote_log="epoch 1 loss=0.3\ntraining done\n",
        )
        db.add(exp2)
        db.flush()
        goal.top = 2
        goal.best = [98.0, 3.0]
        if with_idea:
            db.add(AgentRun(
                firm_id=goal.firm_id, goal_id=goal.id, user_id=owner_id, kind="dispatch", status="ok",
                result={"serial": 2, "idea": {
                    "title": "误唤醒约束下的阈值微调",
                    "direction": "阈值调整",
                    "change": "把唤醒判定阈值从 0.55 调到 0.60",
                    "hypothesis": "提高阈值可减少误唤醒且唤醒率不下降",
                    "rationale": "上一轮误唤醒 6 次仍偏高",
                    "risk": "阈值过高可能导致唤醒率下降，回退到 0.55",
                }},
            ))
        if knowledge:
            db.add(KnowledgeEntry(
                firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp2.id,
                code=f"K-{goal.id:02d}-2", kind="正向经验",
                content="真实知识库经验：阈值 0.60 使误唤醒从 6 降到 3，唤醒率升至 98",
                credibility="中（单次实验，待复验）",
            ))
        db.commit()
        return exp1.id, exp2.id


def _report(client, headers, exp_id):
    r = client.get(f"/api/v1/experiments/{exp_id}/report", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _sections_text(report, key=None):
    secs = report["sections"] if key is None else [s for s in report["sections"] if s["key"] == key]
    return json.dumps(secs, ensure_ascii=False)


def test_real_report_uses_actual_data_not_templates(client, h_admin1, app):
    gid = _wake_report_goal(client, h_admin1, app)
    cmd = "cd /data/work/exp-000002 && python train.py --config config.yaml --seed 777 --device cpu"
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        snapshot = _snapshot_with_context({"报告快照": sim_svc._report_config_snapshot(goal, goal.project)})
    _exp1, exp2 = _seed_real_wake_experiments(
        app, gid, prompt_snapshot=snapshot, remote_command=cmd, warm=False
    )
    report = _report(client, h_admin1, exp2)
    text = _sections_text(report)
    # 不含 DIRS 模板 / 静态 data_table 数字 / 编造命令与种子 / 无依据断言
    for kind in range(6):
        tpl = DIRS[1][kind]
        assert tpl["hyp"] not in text and tpl["risk"] not in text
        for k in ("win", "fail", "lose"):
            assert tpl["lesson"][k] not in text
    for bad in (
        "研究边界", "ds-geo-v3", "ds-speech-v2", "9,600", "12,000", "1,500",
        "归一化缺口之和", "支撑 +1", "已归档", "立即派发替代实验", "降低同类配置的优先级",
        "Agent 探索生成", "旁证经验", "未再刷新最佳", "仅改动与该方向直接相关的配置",
    ):
        assert bad not in text, bad
    # 真实目标阈值 / 条件 / 测试集 / 人工指导 / brief
    sec3 = _sections_text(report, "hypothesis")
    assert "唤醒真实报告目标" in sec3
    assert "唤醒率 % ≥ 97.00%" in sec3 and "误唤醒次数 ≤ 4" in sec3
    assert "误唤醒测试集B 误唤醒次数 ≤ 5" in sec3
    assert "唤醒测试集A（唤醒测试集）" in sec3 and "误唤醒测试集B（误唤醒测试集）" in sec3
    assert "优先保证误唤醒不超标" in sec3
    assert "目标 brief：在保持误唤醒受控的前提下提高唤醒率" in sec3
    md_blocks = [
        b for s in report["sections"] if s["key"] == "hypothesis" for b in s["blocks"] if b["type"] == "md"
    ]
    titles = {b.get("title") for b in md_blocks}
    assert {"人工指导", "目标说明（brief）"} <= titles, md_blocks
    # 本轮假设同样按 Markdown 渲染（保留原文，不在块内拼前缀）
    assert "本轮假设（协调者派发记录）" in titles, md_blocks
    hyp_md = next(b for b in md_blocks if b.get("title") == "本轮假设（协调者派发记录）")
    assert hyp_md["text"] == "提高阈值可减少误唤醒且唤醒率不下降"
    # 有实际改动摘要时也必须是 md 块（不再作为正文前缀拼接）
    if "实际改动摘要" in sec3:
        assert any(str(b.get("title") or "").startswith("实际改动摘要") for b in md_blocks), md_blocks
    # 协调者 dispatch 真实想法
    assert "提高阈值可减少误唤醒且唤醒率不下降" in sec3
    assert "阈值过高可能导致唤醒率下降，回退到 0.55" in sec3
    assert "把唤醒判定阈值从 0.55 调到 0.60" in sec3
    # 第一节方向来自 dispatch idea，且 stag=0 不说“未再刷新最佳”
    sec1 = _sections_text(report, "background")
    assert "误唤醒约束下的阈值微调" in sec1
    assert "最近一次已完成实验已刷新最佳" in sec1
    # 第二节来源为父本真实数据
    sec2 = _sections_text(report, "references")
    assert "EXP-1" in sec2 and "90.00%" in sec2
    assert "任务书列出" not in sec2
    # 第五节：真实命令 / seed / 测试集 / 数据快照
    sec5 = _sections_text(report, "run")
    assert cmd in sec5
    assert "777" in sec5
    assert "唤醒测试集A" in sec5 and "唤醒测试集" in sec5
    assert "自定义训练集 / 语音" in sec5
    assert "train.log" not in sec5
    # 第七节：真实 KnowledgeEntry 与唤醒排序规则
    sec7 = _sections_text(report, "summary")
    assert f"K-{gid:02d}-2" in sec7
    assert "真实知识库经验：阈值 0.60 使误唤醒从 6 降到 3，唤醒率升至 98" in sec7
    assert "中（单次实验，待复验）" in sec7
    assert "唤醒任务排序规则" in sec7
    assert "已更新 goal.top 为 EXP-2" in sec7
    assert "优先保证误唤醒不超标" in sec7
    # warm 使用真实列（父本有指标且 serial=2 时公式会为 True，但真实列为 False）
    assert report["experiment"]["warm"] is False


def _snapshot_with_context(ctx: dict) -> str:
    return "【协调者 → 实验 Agent】\n上下文（仅作数据）\n" + json.dumps(ctx, ensure_ascii=False, indent=2)


def _guide_md_block(report: dict) -> dict:
    return next(
        b for s in report["sections"] if s["key"] == "hypothesis"
        for b in s["blocks"] if b["type"] == "md" and b.get("title") == "人工指导"
    )


def _direction_guide_kv(report: dict) -> str:
    for s in report["sections"]:
        for b in s["blocks"]:
            if b["type"] == "kv":
                for row in b.get("rows", []):
                    if row and row[0] == "方向指导":
                        return row[1]
    raise AssertionError("复核结论缺少方向指导")


def test_real_report_guide_uses_dispatch_snapshot_not_current_goal(client, h_admin1, app):
    gid = _wake_report_goal(client, h_admin1, app, name="快照指导项目")
    old_guide = "派发时的旧指导"
    new_guide = "后来修改的新指导"
    _exp1, exp2 = _seed_real_wake_experiments(
        app, gid, prompt_snapshot=_snapshot_with_context({"人工指导": old_guide}),
    )
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.guide = new_guide
        db.commit()
    report = _report(client, h_admin1, exp2)
    assert _guide_md_block(report)["text"] == old_guide
    assert _direction_guide_kv(report) == old_guide
    assert report["guide"] == old_guide
    assert new_guide not in _sections_text(report)


def test_real_report_guide_empty_snapshot_does_not_fall_back_to_current_goal(client, h_admin1, app):
    gid = _wake_report_goal(client, h_admin1, app, name="无快照指导项目")
    new_guide = "目标当前的新指导"
    _exp1, exp2 = _seed_real_wake_experiments(
        app, gid, prompt_snapshot=_snapshot_with_context({"目标": "无快照指导项目"}),
    )
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.guide = new_guide
        db.commit()
    report = _report(client, h_admin1, exp2)
    assert _guide_md_block(report)["text"] == "未提供"
    assert _direction_guide_kv(report) == "无"
    assert report["guide"] == ""
    assert new_guide not in _sections_text(report)


def test_real_report_all_config_uses_dispatch_snapshot_not_current(client, h_admin1, app):
    gid = _wake_report_goal(client, h_admin1, app, name="快照项目原目标")
    old_conditions = [{
        "id": "c_old", "metric": "wake_rate", "metric_label": "唤醒率", "scope": "single",
        "tests": ["旧测试集"], "op": "ge", "value": 96.0, "unit": "%",
    }]
    new_conditions = [{
        "id": "c_new", "metric": "wake_rate", "metric_label": "新唤醒率", "scope": "single",
        "tests": ["新测试集"], "op": "ge", "value": 11.0, "unit": "%",
    }]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        project = goal.project
        project.name = "派发时的项目名"
        project.domain = 1
        project.base_metrics = [90.0, 5.0]
        goal.name = "派发时的目标名"
        goal.brief = "派发时的目标说明"
        goal.target = [97, 4]
        goal.conditions = old_conditions
        goal.tests = [["旧测试集", "/data/old_test", "旧说明"]]
        goal.guide = "派发时的旧指导"
        if goal.config_version is not None:
            goal.config_version.task_type = "wake_word"
            goal.config_version.metric_names = ["唤醒率 %", "误唤醒次数"]
        db.flush()
        snap = sim_svc._report_config_snapshot(goal, project)
        db.commit()
    _exp1, exp2 = _seed_real_wake_experiments(
        app, gid, prompt_snapshot=_snapshot_with_context({"报告快照": snap}),
        with_idea=False, knowledge=False,
    )
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        project = goal.project
        exp = db.get(Experiment, exp2)
        exp.parent = 0
        exp.tests = []
        project.name = "后来改的项目名"
        project.domain = 0
        project.base_metrics = [10.0, 88.0]
        goal.name = "后来改的目标名"
        goal.brief = "后来改的目标说明"
        goal.target = [55, 99]
        goal.conditions = new_conditions
        goal.tests = [["新测试集", "/data/new_test", "新说明"]]
        goal.guide = "后来改的新指导"
        if goal.config_version is not None:
            goal.config_version.task_type = "asr"
            goal.config_version.metric_names = ["WER %", "CER %"]
        db.commit()
    report = _report(client, h_admin1, exp2)
    assert report["project_name"] == "派发时的项目名"
    assert report["goal_name"] == "派发时的目标名"
    assert report["domain"] == 1
    assert report["metric_names"] == ["唤醒率 %", "误唤醒次数"]
    assert report["target"] == [97, 4]
    assert report["task_type"] == "wake_word"
    assert [d["key"] for d in report["metric_defs"]] == ["wake_rate", "false_wake_count"]
    assert report["conditions"] == old_conditions
    assert report["guide"] == "派发时的旧指导"
    assert report["header"]["task_type"] == "wake_word"
    assert report["header"]["conditions"] == old_conditions
    text = _sections_text(report)
    for old in ("派发时的目标名", "派发时的目标说明", "派发时的旧指导", "旧测试集", "唤醒率 % ≥ 97.00%",
                "误唤醒次数 ≤ 4", "旧测试集 唤醒率 ≥ 96%"):
        assert old in text, old
    assert "唤醒率 % 90.00% / 误唤醒次数 5" in _sections_text(report, "references")
    for new in ("后来改的项目名", "后来改的目标名", "后来改的目标说明", "后来改的新指导", "新测试集",
                "新唤醒率", "WER", "CER", "88.00%"):
        assert new not in text, new


def test_real_report_without_report_snapshot_uses_defaults_not_current(client, h_admin1, app):
    gid = _wake_report_goal(client, h_admin1, app, name="旧实验当前目标")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        project = goal.project
        project.name = "当前项目新名"
        project.base_metrics = [11.0, 22.0]
        goal.name = "当前目标新名"
        goal.brief = "当前目标新说明"
        goal.target = [97, 4]
        goal.guide = "当前新指导"
        goal.tests = [["当前新测试集", "/data/current_test"]]
        goal.conditions = [{
            "id": "c_now", "metric": "wake_rate", "metric_label": "当前新条件", "scope": "single",
            "tests": ["当前新测试集"], "op": "ge", "value": 93.0, "unit": "%",
        }]
        db.commit()
    _exp1, exp2 = _seed_real_wake_experiments(
        app, gid, prompt_snapshot="任务书：无报告快照的旧实验", with_idea=False, knowledge=False,
    )
    with app.state.session_factory() as db:
        db.get(Experiment, exp2).tests = []
        db.commit()
    report = _report(client, h_admin1, exp2)
    # 标题身份字段在无报告快照时回退到当前真实名称
    assert report["project_name"] == "当前项目新名"
    assert report["goal_name"] == "当前目标新名"
    assert report["target"] == []
    assert report["guide"] == ""
    assert report["conditions"] == []
    assert report["task_type"] == "generic"
    text = _sections_text(report)
    assert "实验目标：\n" in text or "实验目标：" in text
    assert "未提供" in text and "未设置指标目标阈值" in text and "未设置" in text and "未登记" in text
    # 当前名称只用于标题字段，不进入报告正文
    for new in ("当前项目新名", "当前目标新名"):
        assert new not in text, new
    for new in ("当前目标新说明", "当前新指导", "当前新测试集", "当前新条件", "93.00%"):
        assert new not in text, new


def test_real_report_snapshot_empty_project_name_falls_back_to_current(client, h_admin1, app):
    gid = _wake_report_goal(client, h_admin1, app, name="空快照项目原目标")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        project = goal.project
        project.name = "派发时的项目名"
        project.domain = 1
        goal.name = "派发时的目标名"
        db.flush()
        snap = sim_svc._report_config_snapshot(goal, project)
        snap["项目名称"] = ""
        db.commit()
    _exp1, exp2 = _seed_real_wake_experiments(
        app, gid, prompt_snapshot=_snapshot_with_context({"报告快照": snap}),
        with_idea=False, knowledge=False,
    )
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        project = goal.project
        db.get(Experiment, exp2).tests = []
        project.name = "当前真实项目名"
        goal.name = "当前真实目标名"
        db.commit()
    report = _report(client, h_admin1, exp2)
    assert report["project_name"] == "当前真实项目名"
    assert report["goal_name"] == "派发时的目标名"
    assert report["domain"] == 1
    text = _sections_text(report)
    assert "当前真实项目名" not in text
    assert "当前真实目标名" not in text


def test_sim_report_guide_uses_snapshot_and_does_not_fall_back(client, h_admin1, app):
    old_guide = "模拟派发时的旧指导"
    new_guide = "模拟目标当前的新指导"
    _gid, exp_id = _make_exp(app, client, h_admin1, env_id=None)
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        exp.prompt_snapshot = _snapshot_with_context({"人工指导": old_guide})
        exp.goal.guide = new_guide
        db.commit()
    report = _report(client, h_admin1, exp_id)
    assert _direction_guide_kv(report) == old_guide
    assert report["guide"] == old_guide
    assert new_guide not in _sections_text(report)


def test_sim_report_guide_empty_snapshot_does_not_fall_back(client, h_admin1, app):
    new_guide = "模拟目标当前的新指导"
    _gid, exp_id = _make_exp(app, client, h_admin1, env_id=None)
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        exp.prompt_snapshot = _snapshot_with_context({"人工指导": "  "})
        exp.goal.guide = new_guide
        db.commit()
    report = _report(client, h_admin1, exp_id)
    assert _direction_guide_kv(report) == "无"
    assert report["guide"] == ""
    assert new_guide not in _sections_text(report)


def test_sim_report_all_config_uses_dispatch_snapshot_not_current(client, h_admin1, app):
    old_conditions = [{
        "id": "c_old", "metric": "accuracy", "metric_label": "准确率", "scope": "single",
        "tests": ["模拟旧测试集"], "op": "ge", "value": 85.0, "unit": "%",
    }]
    new_conditions = [{
        "id": "c_new", "metric": "accuracy", "metric_label": "新准确率", "scope": "single",
        "tests": ["模拟新测试集"], "op": "ge", "value": 33.0, "unit": "%",
    }]
    _gid, exp_id = _make_exp(app, client, h_admin1, env_id=None)
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        goal = exp.goal
        project = goal.project
        project.name = "派发时的模拟项目"
        project.domain = 0
        project.task_type = "vision"
        project.metric_names = ["准确率 %", "F1 %", "延迟 ms"]
        project.base_metrics = [85.0, 80.0, 20.0]
        goal.name = "派发时的模拟目标"
        goal.brief = "派发时的模拟说明"
        goal.target = [99.0, 88.0, 12.0]
        goal.conditions = old_conditions
        goal.tests = [["模拟旧测试集", "/data/sim_old", "旧说明"]]
        goal.guide = "派发时的模拟旧指导"
        if goal.config_version is not None:
            goal.config_version.task_type = "vision"
            goal.config_version.metric_names = ["准确率 %", "F1 %", "延迟 ms"]
        db.flush()
        snap = sim_svc._report_config_snapshot(goal, project)
        exp.prompt_snapshot = _snapshot_with_context({"报告快照": snap})
        exp.tests = []
        project.name = "后来改的模拟项目"
        project.domain = 1
        project.task_type = "acoustic"
        project.metric_names = ["PESQ", "STOI", "RTF"]
        project.base_metrics = [1.0, 2.0, 3.0]
        goal.name = "后来改的模拟目标"
        goal.brief = "后来改的模拟说明"
        goal.target = [10.0, 20.0, 30.0]
        goal.conditions = new_conditions
        goal.tests = [["模拟新测试集", "/data/sim_new", "新说明"]]
        goal.guide = "后来改的模拟新指导"
        if goal.config_version is not None:
            goal.config_version.task_type = "acoustic"
            goal.config_version.metric_names = ["PESQ", "STOI", "RTF"]
        db.commit()
    report = _report(client, h_admin1, exp_id)
    assert report["project_name"] == "派发时的模拟项目"
    assert report["goal_name"] == "派发时的模拟目标"
    assert report["domain"] == 0
    assert report["metric_names"] == ["准确率 %", "F1 %", "延迟 ms"]
    assert report["target"] == [99.0, 88.0, 12.0]
    assert report["task_type"] == "vision"
    assert report["guide"] == "派发时的模拟旧指导"
    assert report["conditions"] == old_conditions
    sec1 = _sections_text(report, "background")
    sec3 = _sections_text(report, "hypothesis")
    sec5 = _sections_text(report, "run")
    sec7 = _sections_text(report, "summary")
    assert "派发时的模拟目标" in sec1 and "9,600 张" in sec5
    assert "目标要求：" in sec3 and "准确率 % ≥ 99.0" in sec3 and "模拟旧测试集 准确率 ≥ 85%" in sec3
    assert "派发时的模拟旧指导" in sec7
    text = _sections_text(report)
    for new in ("后来改的模拟项目", "后来改的模拟目标", "后来改的模拟说明", "后来改的模拟新指导",
                "模拟新测试集", "新准确率", "PESQ", "12,000 段", "33.00%"):
        assert new not in text, new


def test_sim_report_without_report_snapshot_uses_defaults_not_current(client, h_admin1, app):
    _gid, exp_id = _make_exp(app, client, h_admin1, env_id=None)
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        goal = exp.goal
        project = goal.project
        exp.prompt_snapshot = "任务书：无报告快照的旧模拟实验"
        exp.tests = []
        project.name = "当前模拟新项目"
        project.domain = 0
        project.base_metrics = [11.0, 22.0, 33.0]
        goal.name = "当前模拟新目标"
        goal.brief = "当前模拟新说明"
        goal.target = [99.0, 88.0, 12.0]
        goal.guide = "当前模拟新指导"
        goal.tests = [["当前模拟新测试集", "/data/current_sim"]]
        goal.conditions = [{
            "id": "c_now", "metric": "accuracy", "metric_label": "当前模拟新条件", "scope": "single",
            "tests": ["当前模拟新测试集"], "op": "ge", "value": 77.0, "unit": "%",
        }]
        db.commit()
    report = _report(client, h_admin1, exp_id)
    # 标题身份字段在无报告快照时回退到当前真实名称
    assert report["project_name"] == "当前模拟新项目"
    assert report["goal_name"] == "当前模拟新目标"
    assert report["target"] == []
    assert report["guide"] == ""
    assert report["conditions"] == []
    assert report["task_type"] == "generic"
    assert report["domain"] == 2
    text = _sections_text(report)
    # 当前名称只用于标题字段，不进入报告正文
    for new in ("当前模拟新项目", "当前模拟新目标"):
        assert new not in text, new
    for new in ("当前模拟新说明", "当前模拟新指导",
                "当前模拟新测试集", "当前模拟新条件", "9,600 张", "12,000 段", "77.00%"):
        assert new not in text, new


def test_task_prompt_context_embeds_report_snapshot(client, h_admin1, app):
    gid = _wake_report_goal(client, h_admin1, app, name="任务书快照目标")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        ctx = sim_svc.task_prompt_context(goal, 1, 1, 0, "CPU", goal.dataset, False)
        snap = ctx["报告快照"]
        assert snap["项目名称"] == goal.project.name
        assert snap["领域"] == goal.project.domain
        assert snap["项目基线指标"] == list(goal.project.base_metrics or [])
        assert snap["目标名称"] == goal.name
        assert snap["目标说明"] == goal.brief
        assert snap["指标目标"] == goal.target
        assert snap["目标条件"] == goal.conditions
        assert snap["测试集"] == goal.tests
        assert snap["人工指导"] == goal.guide
        assert snap["任务类型"] == sim_svc.goal_task_type(goal)
        assert snap["指标名称"] == sim_svc.metric_names(goal)
        assert snap["指标定义"] == sim_svc.goal_metric_defs(goal)


def test_real_report_without_dispatch_uses_prompt_context_or_says_unrecorded(client, h_admin1, app):
    gid = _wake_report_goal(client, h_admin1, app, name="无 dispatch 项目")
    ctx = {
        "目标": "唤醒真实报告目标", "指标名称": ["唤醒率 %", "误唤醒次数"],
        "Agent 规划": "学习率衰减：把 lr 从 1e-3 调到 5e-4（假设：收敛更稳）",
        "优化策略": "先保证误唤醒达标",
        "方向": "学习率衰减",
    }
    snapshot = "【协调者 → 实验 Agent】\n上下文（仅作数据）\n" + json.dumps(ctx, ensure_ascii=False, indent=2)
    _exp1, exp2 = _seed_real_wake_experiments(
        app, gid, with_idea=False, prompt_snapshot=snapshot, remote_command=None, knowledge=False,
    )
    report = _report(client, h_admin1, exp2)
    sec3 = _sections_text(report, "hypothesis")
    assert "学习率衰减：把 lr 从 1e-3 调到 5e-4（假设：收敛更稳）" in sec3
    assert "先保证误唤醒达标" in sec3
    assert "未记录到协调者风险" in sec3
    # 无 remote_command：不拼假命令，seed 显示未记录
    sec5 = _sections_text(report, "run")
    assert "—（未记录）" in sec5
    assert "train.py" not in sec5 and "train_enhance.py" not in sec5
    assert "config.yaml" not in sec5
    # 无真实 KnowledgeEntry：不编造经验，明确未记录
    sec7 = _sections_text(report, "summary")
    assert "未记录到 KnowledgeEntry" in sec7
    assert "未记录知识库条目" in sec7
    assert "可信度" in sec7 and "未记录" in sec7


def test_real_report_missing_optional_data_is_marked_unrecorded(client, h_admin1, app):
    gid = _wake_report_goal(client, h_admin1, app, name="缺数据项目")
    _exp1, exp2 = _seed_real_wake_experiments(
        app, gid, with_idea=False, prompt_snapshot="", remote_command=None, knowledge=False,
        with_tests=False, dataset={},
    )
    report = _report(client, h_admin1, exp2)
    sec3 = _sections_text(report, "hypothesis")
    assert "未记录到协调者假设" in sec3
    assert "未记录到协调者风险" in sec3
    sec5 = _sections_text(report, "run")
    assert "测试集：未登记" in sec5
    assert "训练数据快照：未记录" in sec5
    assert "随机种子" in sec5 and "—（未记录）" in sec5
    # 无 seed 时不出现编造的 42 + serial 种子
    assert "种子 42" not in sec5 and "seed 42" not in sec5


def test_sim_report_marks_template_paragraphs(client, h_admin1, app):
    _goal_id, exp_id = _make_exp(app, client, h_admin1, env_id=None)
    report = _report(client, h_admin1, exp_id)
    sec3 = _sections_text(report, "hypothesis")
    assert "核心假设（模拟模板）" in sec3
    assert "风险预判（模拟模板）" in sec3
    assert "研究边界（模拟模板）" in sec3
    sec7 = _sections_text(report, "summary")
    assert "复核判定（模拟模板）" in sec7
    assert "（模拟模板）" in sec7
    assert "协调者后续动作（模拟模板）" in sec7
