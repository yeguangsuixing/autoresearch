"""协调者给执行者 Agent 发消息工具测试：steer/queue、准备阶段入队、上限、撤回与展示。"""

from __future__ import annotations

import json

from sqlalchemy import select

from app.models import Experiment, ExperimentAgentEvent, ExperimentAgentSession, Goal, User
from app.services import experiment_trace
from app.services.agent import _queued_message_content
from app.services.coordinator_tools import execute
from tests.conftest import configure_agent, create_goal, create_project


def _me(client, headers):
    r = client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _setup(
    app, client, headers, *, name="协调者消息项目",
    launch_state="preparing", session_status="running", serial=1,
):
    configure_agent(client, headers, context_tokens=32000)
    project = create_project(client, headers, name=name)
    goal_dto = create_goal(client, headers, project["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        goal.state = "研究中"
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=serial, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书：测试实验", state="running",
            launch_state=launch_state,
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id
        if session_status is not None:
            db.add(ExperimentAgentSession(
                firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp_id,
                status=session_status, model="mock", context={}, summary="", error="",
            ))
            db.commit()
    return goal_dto["id"], exp_id, _me(client, headers)["id"]


def _call(app, user_id: int, goal_id: int, args: dict):
    with app.state.session_factory() as db:
        user = db.get(User, user_id)
        return execute(db, user, goal_id, "send_experiment_message", {
            "purpose": "纠正执行者方向", **args,
        })


def _events(app, exp_id: int) -> list[ExperimentAgentEvent]:
    with app.state.session_factory() as db:
        return list(db.scalars(
            select(ExperimentAgentEvent)
            .where(ExperimentAgentEvent.experiment_id == exp_id)
            .order_by(ExperimentAgentEvent.seq)
        ))


def test_tool_defaults_to_steer_and_can_be_cancelled_by_user(client, h_admin1, app):
    gid, exp_id, uid = _setup(app, client, h_admin1)
    experiment_trace.clear_steer_signal(exp_id)
    ok, summary, raw = _call(app, uid, gid, {
        "serial": 1, "text": "请改用余弦学习率，并重新验证样本量",
    })
    assert ok, summary
    data = json.loads(raw)
    assert data["ok"] is True and data["mode"] == "steer"
    assert data["steered"] is True and data["queued"] is True
    assert data["sender"] == "coordinator" and data["used"] == 1 and data["limit"] == 5
    assert "已向实验 #1 的执行者 Agent 发送纠偏消息" in summary
    assert experiment_trace.steer_requested(exp_id) is True

    events = _events(app, exp_id)
    assert len(events) == 1
    ev_data = dict(events[0].data or {})
    assert ev_data["content"] == "请改用余弦学习率，并重新验证样本量"
    assert ev_data["status"] == "queued" and ev_data["sender"] == "coordinator"

    # 用户可以在执行者对话框撤回协调者的排队消息
    r = client.post(f"/api/v1/experiments/{exp_id}/agent-messages/{events[0].seq}/cancel", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "seq": events[0].seq, "status": "cancelled"}
    assert dict(_events(app, exp_id)[0].data or {})["status"] == "cancelled"
    experiment_trace.clear_steer_signal(exp_id)

    # trace 返回 sender，供前端区分展示；get_agent_messages 也能看到来源
    trace = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    shown = next(e for e in trace["events"] if e["seq"] == events[0].seq)
    assert shown["sender"] == "coordinator" and shown["content"] == "请改用余弦学习率，并重新验证样本量"


def test_tool_queue_mode_does_not_steer(client, h_admin1, app):
    gid, exp_id, uid = _setup(app, client, h_admin1, name="排队模式")
    experiment_trace.clear_steer_signal(exp_id)
    ok, summary, raw = _call(app, uid, gid, {"serial": 1, "text": "补充检查测试集", "mode": "queue"})
    assert ok, summary
    data = json.loads(raw)
    assert data["mode"] == "queue" and data["steered"] is False
    assert "排队" in summary
    assert experiment_trace.steer_requested(exp_id) is False
    ev_data = dict(_events(app, exp_id)[0].data or {})
    assert ev_data["sender"] == "coordinator" and ev_data["status"] == "queued"


def test_preparing_without_session_still_queues_and_can_be_cancelled(client, h_admin1, app):
    gid, exp_id, uid = _setup(
        app, client, h_admin1, name="准备阶段发消息", session_status=None, launch_state="preparing",
    )
    ok, summary, raw = _call(app, uid, gid, {"serial": 1, "text": "执行者启动后先检查数据划分"})
    assert ok, summary
    data = json.loads(raw)
    assert data["steered"] is False and data["waiting_start"] is True
    assert "准备阶段" in summary
    events = _events(app, exp_id)
    assert len(events) == 1
    ev_data = dict(events[0].data or {})
    assert ev_data["sender"] == "coordinator" and ev_data["status"] == "queued"

    # 会话尚未创建也可撤回
    r = client.post(f"/api/v1/experiments/{exp_id}/agent-messages/{events[0].seq}/cancel", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert dict(_events(app, exp_id)[0].data or {})["status"] == "cancelled"


def test_limit_blocks_after_five_and_advises_redispatch(client, h_admin1, app):
    gid, exp_id, uid = _setup(app, client, h_admin1, name="消息上限")
    for i in range(5):
        ok, summary, raw = _call(app, uid, gid, {"serial": 1, "text": f"第 {i + 1} 条纠偏", "mode": "queue"})
        assert ok, summary
        assert json.loads(raw)["used"] == i + 1
    ok, summary, raw = _call(app, uid, gid, {"serial": 1, "text": "第六条第纠偏", "mode": "queue"})
    assert ok is False
    assert "已达上限（5 条）" in summary and "重新派发一个新实验" in summary
    assert len(_events(app, exp_id)) == 5


def test_rejects_not_running_and_wrong_serial(client, h_admin1, app):
    gid, exp_id, uid = _setup(
        app, client, h_admin1, name="已结束执行者", launch_state="submitted", session_status="done",
    )
    ok, summary, _raw = _call(app, uid, gid, {"serial": 1, "text": "已经提交训练后再纠偏"})
    assert ok is False and "执行者 Agent 不再接收消息" in summary
    assert _events(app, exp_id) == []

    ok, summary, _raw = _call(app, uid, gid, {"serial": 99, "text": "不存在的实验"})
    assert ok is False and "未找到实验 #99" in summary

    ok, summary, _raw = _call(app, uid, gid, {"serial": 1, "text": ""})
    assert ok is False and "text 不能为空" in summary


def test_claim_entries_and_coordinator_message_formatting(app, client, h_admin1):
    gid, exp_id, uid = _setup(app, client, h_admin1, name="消息格式")
    ok, summary, _raw = _call(app, uid, gid, {"serial": 1, "text": "请调整学习率", "mode": "queue"})
    assert ok, summary
    with app.state.session_factory() as db:
        entries = experiment_trace.claim_queued_entries(db, exp_id)
    assert len(entries) == 1
    assert entries[0]["seq"] == 1 and entries[0]["text"] == "请调整学习率"
    assert entries[0]["sender"] == "coordinator"
    assert entries[0]["attachments"] is None

    coordinator_text = _queued_message_content("请调整学习率", "coordinator")
    assert coordinator_text.startswith("【协调者指示 · 平台纠偏】\n请调整学习率")
    assert "如与目标约束、系统规则或事实冲突" in coordinator_text
    assert _queued_message_content("普通消息", "user") == "用户补充消息：普通消息"
