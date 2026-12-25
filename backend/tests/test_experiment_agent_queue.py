"""实验工作区 Agent 运行中排队消息撤回测试。

覆盖：撤回排队消息后不再被 claim、已发送消息不可撤回（409）、不存在 / 非本实验 / 非用户消息（404）、
跨 firm 不可见（404）、未登录（401）、会话未运行（409）、trace 中状态与内容、重复撤回（409）。
路由走真实 FastAPI（TestClient），服务函数另行直测。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models import Experiment, ExperimentAgentEvent, ExperimentAgentSession, Goal
from app.services import experiment_trace
from tests.conftest import configure_agent, create_goal, create_project


def _create_exp(app, client, headers, *, name="撤回消息项目", session_status="running") -> tuple[int, int]:
    """建项目 / 目标，并插入一个实验行；session_status 为 None 时不建会话行。"""
    configure_agent(client, headers, context_tokens=32000)
    project = create_project(client, headers, name=name)
    goal_dto = create_goal(client, headers, project["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书：测试实验", state="running",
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
        return goal_dto["id"], exp_id


def _add_exp(app, goal_id: int) -> int:
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=2, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="", state="running",
        )
        db.add(exp)
        db.commit()
        return exp.id


def _event(app, exp_id: int, seq: int) -> ExperimentAgentEvent | None:
    with app.state.session_factory() as db:
        return db.scalar(
            select(ExperimentAgentEvent).where(
                ExperimentAgentEvent.experiment_id == exp_id, ExperimentAgentEvent.seq == seq
            )
        )


def _queue_direct(app, exp_id: int, text: str, *, status: str = "queued") -> int:
    with app.state.session_factory() as db:
        return experiment_trace.append_event(db, exp_id, "user", content=text, status=status)


def _cancel(client, headers, exp_id: int, seq: int):
    return client.post(f"/api/v1/experiments/{exp_id}/agent-messages/{seq}/cancel", headers=headers)


def _trace_event(client, headers, exp_id: int, seq: int) -> dict:
    data = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=headers).json()
    return next(e for e in data["events"] if e["seq"] == seq)


# ---------------------------------------------------------------- 1) 撤回排队消息 → claim 跳过
def test_cancel_queued_message_then_claim_skips_it(client, h_admin1, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1)

    r = client.post(f"/api/v1/experiments/{exp_id}/agent-messages", headers=h_admin1, json={"text": "请顺便调整 batch"})
    assert r.status_code == 200, r.text
    seq = r.json()["seq"]
    assert seq == 1

    # 撤回前 trace 显示 queued
    ev = _trace_event(client, h_admin1, exp_id, seq)
    assert ev["type"] == "user" and ev["status"] == "queued" and ev["content"] == "请顺便调整 batch"

    r = _cancel(client, h_admin1, exp_id, seq)
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "seq": seq, "status": "cancelled"}

    with app.state.session_factory() as db:
        row = _event(app, exp_id, seq)
        assert row is not None
        data = dict(row.data or {})
        assert data["status"] == "cancelled"
        assert data["content"] == "请顺便调整 batch"  # 内容保留
        assert data.get("cancelled_at")
        # 被撤回的消息不会被 agent 循环领取
        assert experiment_trace.claim_queued_messages(db, exp_id) == []

    # 再排一条：只领取新的 queued 消息，被撤回的仍不出现
    r = client.post(f"/api/v1/experiments/{exp_id}/agent-messages", headers=h_admin1, json={"text": "新的补充"})
    assert r.status_code == 200, r.text
    new_seq = r.json()["seq"]
    assert new_seq == seq + 1
    with app.state.session_factory() as db:
        claimed = experiment_trace.claim_queued_messages(db, exp_id)
    assert claimed == [(new_seq, "新的补充")]
    with app.state.session_factory() as db:
        assert dict(_event(app, exp_id, seq).data or {})["status"] == "cancelled"
        assert dict(_event(app, exp_id, new_seq).data or {})["status"] == "sent"


# ---------------------------------------------------------------- 2) 已发送消息不可撤回
def test_cancel_sent_message_returns_409_and_keeps_status(client, h_admin1, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1)
    seq = _queue_direct(app, exp_id, "已经开始处理的消息")
    with app.state.session_factory() as db:
        assert experiment_trace.claim_queued_messages(db, exp_id) == [(seq, "已经开始处理的消息")]
        # 服务层直测：not_queued + 当前状态
        res = experiment_trace.cancel_queued_message(db, exp_id, seq)
    assert res == {"ok": False, "reason": "not_queued", "status": "sent"}

    r = _cancel(client, h_admin1, exp_id, seq)
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert "消息已发送或已结束，无法撤回" in detail and "sent" in detail
    with app.state.session_factory() as db:
        assert dict(_event(app, exp_id, seq).data or {})["status"] == "sent"


def test_cancel_expired_message_returns_409(client, h_admin1, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1)
    seq = _queue_direct(app, exp_id, "已过期的消息")
    with app.state.session_factory() as db:
        assert experiment_trace.expire_queued_messages(db, exp_id, reason="会话结束") == 1
        res = experiment_trace.cancel_queued_message(db, exp_id, seq)
    assert res == {"ok": False, "reason": "not_queued", "status": "expired"}
    r = _cancel(client, h_admin1, exp_id, seq)
    assert r.status_code == 409 and "expired" in r.json()["detail"]


# ---------------------------------------------------------------- 3) 不存在 / 非用户消息 / 其他实验
def test_cancel_missing_or_non_user_event_returns_404(client, h_admin1, app):
    goal_id, exp_id = _create_exp(app, client, h_admin1)
    other_exp_id = _add_exp(app, goal_id)

    # 完全不存在的事件
    r = _cancel(client, h_admin1, exp_id, 999)
    assert r.status_code == 404 and r.json()["detail"] == "消息不存在或已失效"
    with app.state.session_factory() as db:
        assert experiment_trace.cancel_queued_message(db, exp_id, 999) == {"ok": False, "reason": "not_found"}

    # 非 user 类型事件：即使 data 里带 status=queued 也不能撤回
    with app.state.session_factory() as db:
        assistant_seq = experiment_trace.append_event(db, exp_id, "assistant", content="模型回复", status="queued")
    r = _cancel(client, h_admin1, exp_id, assistant_seq)
    assert r.status_code == 404 and r.json()["detail"] == "消息不存在或已失效"
    with app.state.session_factory() as db:
        assert dict(_event(app, exp_id, assistant_seq).data or {})["status"] == "queued"

    # 另一实验的 seq 不存在于本实验
    r = _cancel(client, h_admin1, other_exp_id, assistant_seq)
    assert r.status_code == 404 and r.json()["detail"] == "消息不存在或已失效"

    # 本实验的排队消息不能被另一个实验的路径撤回，且保持 queued
    r = client.post(f"/api/v1/experiments/{exp_id}/agent-messages", headers=h_admin1, json={"text": "本实验排队消息"})
    seq = r.json()["seq"]
    r = _cancel(client, h_admin1, other_exp_id, seq)
    assert r.status_code == 404
    with app.state.session_factory() as db:
        assert dict(_event(app, exp_id, seq).data or {})["status"] == "queued"


# ---------------------------------------------------------------- 4) 权限
def test_cancel_permissions(client, h_admin1, h_admin2, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1)
    seq = _queue_direct(app, exp_id, "仅本 firm 可见的消息")

    # 其他 firm → 404（不泄露消息是否存在）
    r = _cancel(client, h_admin2, exp_id, seq)
    assert r.status_code == 404
    # 未登录 → 401
    r = client.post(f"/api/v1/experiments/{exp_id}/agent-messages/{seq}/cancel")
    assert r.status_code == 401
    # 消息仍保持 queued
    with app.state.session_factory():
        assert dict(_event(app, exp_id, seq).data or {})["status"] == "queued"

    # 不存在 / 不可见实验 → 404（先于 seq 校验）
    assert _cancel(client, h_admin2, 999999, seq).status_code == 404


# ---------------------------------------------------------------- 5) 会话未运行
@pytest.mark.parametrize("session_status", ["done", "error", "interrupted", None])
def test_cancel_when_session_not_running_returns_409(client, h_admin1, app, session_status):
    _goal_id, exp_id = _create_exp(app, client, h_admin1, name=f"未运行项目-{session_status}", session_status=session_status)
    seq = _queue_direct(app, exp_id, "遗留的排队消息")

    with app.state.session_factory() as db:
        assert experiment_trace.cancel_queued_message(db, exp_id, seq) == {"ok": False, "reason": "not_running"}

    r = _cancel(client, h_admin1, exp_id, seq)
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "实验 Agent 未在运行，无需撤回"
    with app.state.session_factory() as db:
        assert dict(_event(app, exp_id, seq).data or {})["status"] == "queued"


def test_cancel_not_running_checked_after_not_queued(client, h_admin1, app):
    """已发送/已结束的消息优先报 not_queued（409 文案不同），而不是 not_running。"""
    _goal_id, exp_id = _create_exp(app, client, h_admin1, name="优先级项目", session_status="done")
    seq = _queue_direct(app, exp_id, "已发送", status="sent")
    r = _cancel(client, h_admin1, exp_id, seq)
    assert r.status_code == 409
    assert "消息已发送或已结束，无法撤回" in r.json()["detail"]


# ---------------------------------------------------------------- 6) trace 展示 & 重复撤回
def test_trace_shows_cancelled_and_second_cancel_returns_409(client, h_admin1, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1)
    r = client.post(f"/api/v1/experiments/{exp_id}/agent-messages", headers=h_admin1, json={"text": "需要撤回的补充要求"})
    seq = r.json()["seq"]
    assert _cancel(client, h_admin1, exp_id, seq).status_code == 200

    data = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    events = data["events"]
    assert len(events) == 1
    ev = events[0]
    assert ev["seq"] == seq and ev["type"] == "user"
    assert ev["status"] == "cancelled"
    assert ev["content"] == "需要撤回的补充要求"
    assert ev["ts"]

    # 再次撤回 → 409（当前状态 cancelled）
    r = _cancel(client, h_admin1, exp_id, seq)
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert "消息已发送或已结束，无法撤回" in detail and "cancelled" in detail
    with app.state.session_factory() as db:
        assert experiment_trace.cancel_queued_message(db, exp_id, seq) == {
            "ok": False, "reason": "not_queued", "status": "cancelled",
        }
