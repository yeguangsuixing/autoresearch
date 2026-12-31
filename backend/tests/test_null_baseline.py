"""方案 A：新项目基线置空。

- 新建项目 / 配置版本 / 目标的 baseline 均为与指标数量等长的 None 列表；
- 空基线下首个有效实验直接成为当前最佳（不要求“优于基线”，因为基线不存在）；
- 首个实验后，进度 / 图谱 / 报告接口不抛异常、文案不出现 nan；
- 已存在数值基线的历史项目行为保持不变。
"""

from __future__ import annotations

import json

from app.models import Experiment, Goal, Project, ProjectConfigVersion
from app.services import sim
from tests.conftest import configure_agent, create_goal, create_project


def _start(client, headers, goal_id):
    r = client.post(f"/api/v1/goals/{goal_id}/start", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _detail(client, headers, goal_id):
    r = client.get(f"/api/v1/goals/{goal_id}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_new_project_and_goal_have_null_baseline(client, h_admin1, app):
    p = create_project(client, h_admin1, name="空基线项目", task="CNN 图像分类")
    assert p["base_metrics"] == [None, None, None]
    with app.state.session_factory() as db:
        proj = db.get(Project, p["id"])
        ver = db.get(ProjectConfigVersion, proj.current_version_id)
        assert ver.base_metrics == [None, None, None]
        assert proj.base_metrics == [None, None, None]

    g = create_goal(client, h_admin1, p["id"], name="空基线目标", target=[96, None, None])
    assert g["best"] == [None, None, None] and g["top"] == 0
    detail = _detail(client, h_admin1, g["id"])
    assert detail["best"] == [None, None, None]
    assert detail["hist_count"] == 0 and detail["trend"] == []


def test_new_wake_and_asr_projects_have_null_baseline_of_metric_count(client, h_admin1):
    wake = create_project(client, h_admin1, name="空基线唤醒", task="语音唤醒", tests=[])
    assert wake["task_type"] == "wake_word"
    assert wake["base_metrics"] == [None, None]

    asr = create_project(client, h_admin1, name="空基线识别", task="ASR 语音识别", tests=[])
    assert asr["task_type"] == "asr"
    assert asr["base_metrics"] == [None, None, None, None, None, None]


def test_first_simulated_experiment_becomes_best_and_reports_are_safe(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="首个实验项目", task="CNN 图像分类")
    g = create_goal(client, h_admin1, p["id"], name="首个实验目标", target=[99.9, None, None], concurrency=1)
    assert g["best"] == [None, None, None]

    _start(client, h_admin1, g["id"])
    detail = _detail(client, h_admin1, g["id"])
    for _ in range(240):
        assert client.post("/api/v1/sim/tick", headers=h_admin1).status_code == 200
        detail = _detail(client, h_admin1, g["id"])
        if detail["hist_count"] >= 1:
            break
    assert detail["hist_count"] >= 1
    # 首个有效实验直接成为当前最佳（best 由全 None 变为该实验指标）
    assert detail["top"] >= 1
    assert detail["best"] == detail["trend"][0]["metrics"]
    assert all(v is not None for v in detail["best"])

    exps = client.get(f"/api/v1/goals/{g['id']}/experiments?page_size=100", headers=h_admin1)
    assert exps.status_code == 200
    item = next(x for x in exps.json()["items"] if x["serial"] == detail["top"])
    assert item["result"] == "刷新最佳"
    assert item["prev"] == [None, None, None]

    # 报告 / 图谱接口不抛异常，文案不出现 nan
    report = client.get(f"/api/v1/experiments/{item['id']}/report", headers=h_admin1)
    assert report.status_code == 200, report.text
    dumped = json.dumps(report.json(), ensure_ascii=False)
    assert "nan" not in dumped.lower()
    assert "无基线" in dumped or "首个实验" in dumped

    graph = client.get(f"/api/v1/goals/{g['id']}/graph?mode=focus", headers=h_admin1)
    assert graph.status_code == 200, graph.text
    base_node = next(n for n in graph.json()["nodes"] if n["type"] == "base")
    assert base_node["primary_value"] == "未测量"
    assert "nan" not in json.dumps(graph.json(), ensure_ascii=False).lower()


def test_legacy_numeric_baseline_keeps_old_comparison_behavior(client, h_admin1, app):
    p = create_project(client, h_admin1, name="旧基线项目", task="CNN 图像分类")
    g = create_goal(client, h_admin1, p["id"], name="旧基线目标", target=[96, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        # 模拟方案 A 之前已存在的项目：基线为历史实测值
        goal.best = [91.0, 90.0, 14.0]
        goal.project.base_metrics = [91.0, 90.0, 14.0]
        db.commit()

    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        assert goal.best == [91.0, 90.0, 14.0]
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, parent=0, refs_list=[],
            slot=1, device="CPU", dataset=goal.dataset, tests=goal.tests, prompt_snapshot="",
            warm=False, state="running", t=0, length=100,
        )
        db.add(exp)
        db.flush()
        # 明显劣于历史基线的结果：不因“首个实验”而被当作最佳
        sim.finish_experiment(db, goal, exp, [], metrics=[80.0, 80.0, 20.0], real=True)
        assert exp.result == "未超越"
        assert goal.top == 0 and goal.best == [91.0, 90.0, 14.0]
        db.rollback()
