"""执行者 Agent 任务书快照：分段解析、降级原文与 trace 字段暴露。"""

from __future__ import annotations

import json

from app.models import Experiment
from app.services.experiment_trace import parse_prompt_snapshot
from app.services.prompts import assemble
from tests.test_experiment_agent_export import _create_exp


def _standard_task() -> str:
    return assemble(
        "你是研究助手。\n记录实验并区分实测与假设。",
        2,
        "你是协调者指定的实验执行者。依据任务书提出可检验假设。",
        {
            "项目": "视觉项目", "目标": "提升 mAP", "指标": [88.0, None, None],
            "指标名称": ["mAP"], "项目类型": "视觉", "目标条件": ["mAP ≥ 88"],
            "人工指导": "先跑基线", "实验": 3, "执行者": 1, "方向": "增强数据增广",
            "设备": "A100", "优化策略": "优先小改动",
        },
    )


def _set_snapshot(app, exp_id: int, text: str) -> None:
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        exp.prompt_snapshot = text
        db.commit()


def test_parse_standard_task_splits_three_sections():
    sections = parse_prompt_snapshot(_standard_task())
    assert [s["key"] for s in sections] == ["system", "role", "context"]
    assert [s["label"] for s in sections] == ["System Prompt", "角色模板", "上下文（仅作数据）"]
    assert sections[0]["text"] == "你是研究助手。\n记录实验并区分实测与假设。"
    assert sections[0]["note"] == "个人 Agent 设置中的全局系统规则"
    assert sections[1]["text"].startswith("你是协调者指定的实验执行者")
    assert "【协调者 → 执行者 Agent】" not in sections[1]["text"]
    assert "「协调者 → 执行者 Agent」" in sections[1]["note"]
    ctx = sections[2]["context"]
    assert isinstance(ctx, dict) and ctx["方向"] == "增强数据增广"
    assert json.loads(sections[2]["text"]) == ctx
    assert sections[2]["note"] == "派发时冻结的目标、项目与实验上下文"


def test_parse_legacy_role_marker_still_splits_sections():
    """改名前的任务书标记（【协调者 → 实验 Agent】）在历史 prompt_snapshot 中仍能正确分段。"""
    text = "SYS\n【协调者 → 实验 Agent】\nROLE\n上下文（仅作数据）\n{\"方向\": \"增强数据增广\"}"
    sections = parse_prompt_snapshot(text)
    assert [s["key"] for s in sections] == ["system", "role", "context"]
    assert sections[0]["text"] == "SYS" and sections[1]["text"] == "ROLE"
    assert "「协调者 → 执行者 Agent」" in sections[1]["note"]
    assert sections[2]["context"]["方向"] == "增强数据增广"


def test_parse_missing_marker_falls_back_to_raw():
    text = "只有一段没有标记的旧任务书"
    sections = parse_prompt_snapshot(text)
    assert len(sections) == 1
    assert sections[0]["key"] == "raw"
    assert sections[0]["label"] == "任务书原文"
    assert sections[0]["text"] == text


def test_parse_bad_json_falls_back_to_raw_and_keeps_text():
    text = "SYS\n【协调者 → 执行者 Agent】\nROLE\n上下文（仅作数据）\n{不是合法 JSON"
    sections = parse_prompt_snapshot(text)
    assert len(sections) == 1
    assert sections[0]["key"] == "raw"
    assert sections[0]["text"] == text


def test_parse_empty_returns_empty_list():
    assert parse_prompt_snapshot("") == []
    assert parse_prompt_snapshot("   \n ") == []


def test_trace_dto_exposes_prompt_snapshot_and_sections(app, client, h_admin1):
    _, _, exp_id = _create_exp(app, client, h_admin1, name="快照项目", goal_name="快照目标", serial=3)
    _set_snapshot(app, exp_id, _standard_task())
    r = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["prompt_snapshot"] == _standard_task()
    assert [s["key"] for s in data["prompt_sections"]] == ["system", "role", "context"]
    assert data["prompt_sections"][2]["context"]["实验"] == 3


def test_trace_dto_old_experiment_has_empty_snapshot_fields(app, client, h_admin1):
    _, _, exp_id = _create_exp(
        app, client, h_admin1, name="旧快照项目", goal_name="旧快照目标", serial=4, with_session=False,
    )
    r = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["prompt_snapshot"] == ""
    assert data["prompt_sections"] == []
