# -*- coding: utf-8 -*-
"""目标上下文与提示词去重：目标条件为唯一目标口径，去掉重复字段与重复说明。"""
import json
from contextlib import contextmanager

import httpx
import pytest
from sqlalchemy import select

from app.models import Experiment, Goal
from app.services import agent as agent_svc
from app.services import coordinator
from app.services.metric_schema import goal_requirement_texts
from tests.conftest import configure_agent, create_goal, create_project


@pytest.fixture
def install_llm(app):
    def install(handler):
        app.state.llm_transport = httpx.MockTransport(handler)
        return app.state.llm_transport

    yield install
    app.state.llm_transport = None


@contextmanager
def _roles_on(app):
    app.state.settings.llm_agents_enabled = True
    try:
        yield
    finally:
        app.state.settings.llm_agents_enabled = False


def _sse(*chunks):
    body = "".join("data: " + json.dumps(c, ensure_ascii=False) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "text/event-stream"})


def _text_chunk(text):
    return {
        "id": "s", "object": "chat.completion.chunk", "model": "orbit-demo",
        "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": "stop"}],
    }


def test_goal_requirement_texts_prefers_conditions_and_falls_back(client, h_admin1):
    p = create_project(client, h_admin1, name="要求口径项目", task="语音唤醒", tests=[])
    pid = p["id"]
    for payload in (
        {"name": "唤醒测试集A", "path": "/data/test_wake", "kind": "wake"},
        {"name": "误唤醒测试集B", "path": "/data/test_fw", "kind": "false_wake"},
    ):
        assert client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json=payload).status_code == 200
    conds = [
        {"metric": "wake_rate", "scope": "single", "tests": ["唤醒测试集A"], "op": "ge", "value": 95},
        {"metric": "false_wake_count", "scope": "single", "tests": ["误唤醒测试集B"], "op": "le", "value": 5},
    ]
    r = client.post("/api/v1/goals", headers=h_admin1, json={
        "project_id": pid, "name": "双口径目标", "target": [95, None], "conditions": conds,
        "tests": [["唤醒测试集A", "/data/test_wake"]], "concurrency": 1,
    })
    assert r.status_code == 200, r.text
    gid = r.json()["id"]
    with client.app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        # 有目标条件时以条件为准，不再带入整体指标目标（target[0]=95）
        assert goal_requirement_texts(goal) == [
            "唤醒测试集A 唤醒率 ≥ 95%",
            "误唤醒测试集B 误唤醒次数 ≤ 5",
        ]

    # 无条件型（legacy）整体指标目标：回退为整体阈值文本，避免丢失目标要求
    legacy = create_project(client, h_admin1, name="旧目标项目", task="CNN 图像分类")
    lg = create_goal(client, h_admin1, legacy["id"], name="旧目标", target=[96, None, None], concurrency=1)
    with client.app.state.session_factory() as db:
        goal = db.get(Goal, lg["id"])
        req = goal_requirement_texts(goal)
        assert len(req) == 1 and "准确率" in req[0] and "96" in req[0]


def test_executor_prompt_drops_duplicate_target_and_env_fields(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="提示词去重项目", task="CNN 图像分类")
    g = create_goal(client, h_admin1, p["id"], name="提示词去重目标", target=[95, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书内容", state="running", workspace="",
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id

    captured: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        captured.append([str(m.get("content") or "") for m in payload["messages"]])
        return _sse(_text_chunk("当前尚未配置运行环境，未修改任何文件。"))

    install_llm(handler)
    with _roles_on(app):
        with app.state.session_factory() as db:
            goal = db.get(Goal, g["id"])
            exp = db.get(Experiment, exp_id)
            result, run = agent_svc.experiment_workspace_agent(
                db, goal, exp,
                idea={"change": "把学习率改为 0.002", "hypothesis": "收敛更稳定", "risk": "可能变慢"},
                settings=app.state.settings, transport=app.state.llm_transport,
            )
            db.commit()
            assert run is not None and run.status == "ok" and result is not None

    assert captured and len(captured[0]) == 2
    system_text, user_text = captured[0]
    # 首轮用户上下文：不再提供 目标阈值 / 指标 / 与系统提示词重复的路径与环境字段
    assert '"目标阈值"' not in user_text and '"指标"' not in user_text
    assert "目标条件" in user_text and "准确率" in user_text and "95" in user_text
    for dup in ('"实验工作目录"', '"训练工程目录（只读参考）"', '"测试环境"', '"运行环境"', '"任务书摘要"'):
        assert dup not in user_text, dup
    # 系统提示词：角色名只在角色模板出现一次，不再重复固定角色句
    assert system_text.count("你的角色是「执行者 Agent」") == 1
    assert "你的角色是「执行者 Agent」。" not in system_text
    # 未配置环境的提示只在系统提示词中出现一次，不在首轮用户消息尾部重复
    assert system_text.count("当前尚未配置运行环境") == 1
    assert "当前尚未配置运行环境" not in user_text
    # 工作区规则仍保留路径与权限要点
    assert "实验工作目录（唯一可写）" in system_text and "平台本机" in system_text


def test_coordinator_target_context_uses_conditions_and_named_best(client, h_admin1, app):
    p = create_project(client, h_admin1, name="协调去重项目", task="CNN 图像分类")
    g = create_goal(client, h_admin1, p["id"], name="协调去重目标", target=[96, 88, 12], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        ctx, _scope = coordinator._build_context(db, goal, goal.project.owner_id)
        target = ctx["目标"]
        assert "指标" not in target and "目标阈值" not in target and "测试集类型" not in target
        assert set(target["当前最佳"].keys()) == {"准确率 %", "F1 %", "延迟 ms"}
        assert target["目标条件"] and any("准确率" in x and "96" in x for x in target["目标条件"])
        assert isinstance(target["测试集"], list) and target["测试集"][0]["名称"] == "基准测试集"
        # 上下文说明只保留视图/使用要点，不再复述系统规则里的策略
        assert "start_experiment(hypothesis_code=...)" not in ctx["假设账本说明"]
        summary = coordinator._offline_summary(ctx)
        assert "当前最佳：" in summary and "目标条件：" in summary
