"""实验工作区 Agent 手动压缩上下文请求测试。

覆盖：request_compact 会话状态校验（缺失/结束/中断返回 None，running/resuming 返回 seq）、
事件内容与去重、claim_compact_request 领取且不影响排队用户消息、claim_queued_messages 跳过
compact_request、expire_compact_requests 过期清理与收尾联动、路由 200/409/401/404、trace 展示
meta.kind 与状态流转，以及压缩触发判定的纯函数逻辑。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models import Experiment, ExperimentAgentEvent, ExperimentAgentSession, Goal
from app.services import experiment_trace
from app.services.agent import _should_run_compaction
from tests.conftest import configure_agent, create_goal, create_project


def _create_exp(app, client, headers, *, name="手动压缩项目", session_status="running") -> tuple[int, int]:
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


def _event(app, exp_id: int, seq: int) -> ExperimentAgentEvent | None:
    with app.state.session_factory() as db:
        return db.scalar(
            select(ExperimentAgentEvent).where(
                ExperimentAgentEvent.experiment_id == exp_id, ExperimentAgentEvent.seq == seq
            )
        )


def _events(app, exp_id: int) -> list[ExperimentAgentEvent]:
    with app.state.session_factory() as db:
        return list(db.scalars(
            select(ExperimentAgentEvent)
            .where(ExperimentAgentEvent.experiment_id == exp_id)
            .order_by(ExperimentAgentEvent.seq)
        ).all())


def _queue_direct(app, exp_id: int, text: str, *, status: str = "queued") -> int:
    with app.state.session_factory() as db:
        return experiment_trace.append_event(db, exp_id, "user", content=text, status=status)


def _post_compact(client, headers, exp_id: int):
    return client.post(f"/api/v1/experiments/{exp_id}/agent-compact", headers=headers)


def _trace_event(client, headers, exp_id: int, seq: int) -> dict:
    data = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=headers).json()
    return next(e for e in data["events"] if e["seq"] == seq)
# ---------------------------------------------------------------- 1) 会话状态校验
@pytest.mark.parametrize("session_status", ["done", "error", "interrupted", None])
def test_request_compact_returns_none_when_session_not_open(client, h_admin1, app, session_status):
    _goal_id, exp_id = _create_exp(app, client, h_admin1, name=f"未运行-{session_status}", session_status=session_status)
    with app.state.session_factory() as db:
        assert experiment_trace.request_compact(db, exp_id) is None
    assert _events(app, exp_id) == []


@pytest.mark.parametrize("session_status", ["running", "resuming"])
def test_request_compact_inserts_event_when_session_open(client, h_admin1, app, session_status):
    _goal_id, exp_id = _create_exp(app, client, h_admin1, name=f"运行中-{session_status}", session_status=session_status)
    with app.state.session_factory() as db:
        seq = experiment_trace.request_compact(db, exp_id)
    assert isinstance(seq, int) and seq == 1
    ev = _event(app, exp_id, seq)
    assert ev is not None
    assert ev.type == "status"
    data = dict(ev.data or {})
    assert data["content"] == "已请求手动压缩上下文，将在下一轮模型请求前执行"
    assert data["status"] == "queued"
    assert data["meta"] == {"kind": "compact_request"}
    assert ev.created_at is not None


# ---------------------------------------------------------------- 2) 去重
def test_request_compact_dedupes_existing_queued_request(client, h_admin1, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1)
    with app.state.session_factory() as db:
        first = experiment_trace.request_compact(db, exp_id)
        second = experiment_trace.request_compact(db, exp_id)
    assert first == second == 1
    events = _events(app, exp_id)
    assert len(events) == 1
    assert dict(events[0].data or {})["status"] == "queued"


def test_request_compact_after_claimed_inserts_new_request(client, h_admin1, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1)
    with app.state.session_factory() as db:
        first = experiment_trace.request_compact(db, exp_id)
        assert experiment_trace.claim_compact_request(db, exp_id) is True
        second = experiment_trace.request_compact(db, exp_id)
    assert second == first + 1
    assert len(_events(app, exp_id)) == 2


# ---------------------------------------------------------------- 3) 领取
def test_claim_compact_request_marks_claimed_once(client, h_admin1, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1)
    with app.state.session_factory() as db:
        seq = experiment_trace.request_compact(db, exp_id)
        assert experiment_trace.claim_compact_request(db, exp_id) is True
        assert experiment_trace.claim_compact_request(db, exp_id) is False
    ev = _event(app, exp_id, seq)
    data = dict(ev.data or {})
    assert data["status"] == "claimed"
    # content / meta 保留
    assert data["content"] == "已请求手动压缩上下文，将在下一轮模型请求前执行"
    assert data["meta"] == {"kind": "compact_request"}


def test_claim_compact_request_without_requests_returns_false(client, h_admin1, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1)
    with app.state.session_factory() as db:
        assert experiment_trace.claim_compact_request(db, exp_id) is False

# ---------------------------------------------------------------- 4) 与用户消息队列互不干扰
def test_claim_queued_messages_skips_compact_request(client, h_admin1, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1)
    with app.state.session_factory() as db:
        compact_seq = experiment_trace.request_compact(db, exp_id)
        user_seq = experiment_trace.queue_user_message(db, exp_id, "用户补充内容")
        claimed = experiment_trace.claim_queued_messages(db, exp_id)
    assert claimed == [(user_seq, "用户补充内容")]
    # compact_request 事件保持 queued，未被用户消息领取逻辑改动
    data = dict(_event(app, exp_id, compact_seq).data or {})
    assert data["status"] == "queued"
    assert dict(_event(app, exp_id, user_seq).data or {})["status"] == "sent"


def test_claim_compact_request_does_not_touch_queued_user_messages(client, h_admin1, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1)
    with app.state.session_factory() as db:
        user_seq = experiment_trace.queue_user_message(db, exp_id, "等待注入的用户消息")
        compact_seq = experiment_trace.request_compact(db, exp_id)
        assert experiment_trace.claim_compact_request(db, exp_id) is True
    assert dict(_event(app, exp_id, user_seq).data or {})["status"] == "queued"
    assert dict(_event(app, exp_id, compact_seq).data or {})["status"] == "claimed"
    with app.state.session_factory() as db:
        assert experiment_trace.claim_queued_messages(db, exp_id) == [(user_seq, "等待注入的用户消息")]


# ---------------------------------------------------------------- 5) 过期清理
def test_expire_compact_requests_marks_queued_expired(client, h_admin1, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1)
    with app.state.session_factory() as db:
        seq = experiment_trace.request_compact(db, exp_id)
        user_seq = experiment_trace.queue_user_message(db, exp_id, "用户消息不受影响")
        assert experiment_trace.expire_compact_requests(db, exp_id, reason="会话结束") == 1
        assert experiment_trace.expire_compact_requests(db, exp_id) == 0
    data = dict(_event(app, exp_id, seq).data or {})
    assert data["status"] == "expired"
    assert data["expire_reason"] == "会话结束"
    assert data["content"] == "已请求手动压缩上下文，将在下一轮模型请求前执行"
    assert data["meta"] == {"kind": "compact_request"}
    # 排队用户消息不被压缩请求过期逻辑改动
    assert dict(_event(app, exp_id, user_seq).data or {})["status"] == "queued"


def test_expire_compact_requests_skips_claimed(client, h_admin1, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1)
    with app.state.session_factory() as db:
        seq = experiment_trace.request_compact(db, exp_id)
        assert experiment_trace.claim_compact_request(db, exp_id) is True
        assert experiment_trace.expire_compact_requests(db, exp_id) == 0
    assert dict(_event(app, exp_id, seq).data or {})["status"] == "claimed"


def test_finalize_session_expires_queued_compact_request(client, h_admin1, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1)
    with app.state.session_factory() as db:
        seq = experiment_trace.request_compact(db, exp_id)
        row = db.scalar(
            select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp_id)
        )
        experiment_trace._finalize_session(db, row, status="done", note="服务重启：会话结束", kind="done")
    data = dict(_event(app, exp_id, seq).data or {})
    assert data["status"] == "expired"
    assert data["expire_reason"] == "服务重启：会话结束"

# ---------------------------------------------------------------- 6) 路由
def test_route_request_compact_returns_200_and_dedupes(client, h_admin1, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1)
    r = _post_compact(client, h_admin1, exp_id)
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "queued": True, "seq": 1}

    # 重复请求复用同一条 queued 事件
    r2 = _post_compact(client, h_admin1, exp_id)
    assert r2.status_code == 200, r2.text
    assert r2.json() == {"ok": True, "queued": True, "seq": 1}
    assert len(_events(app, exp_id)) == 1


@pytest.mark.parametrize("session_status", ["done", "error", "interrupted", None])
def test_route_request_compact_returns_409_when_not_running(client, h_admin1, app, session_status):
    _goal_id, exp_id = _create_exp(app, client, h_admin1, name=f"路由未运行-{session_status}", session_status=session_status)
    r = _post_compact(client, h_admin1, exp_id)
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "实验 Agent 未在运行，无法手动压缩"
    assert _events(app, exp_id) == []


def test_route_request_compact_permissions(client, h_admin1, h_admin2, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1)
    # 其他 firm → 404
    assert _post_compact(client, h_admin2, exp_id).status_code == 404
    # 未登录 → 401
    assert client.post(f"/api/v1/experiments/{exp_id}/agent-compact").status_code == 401
    # 不存在 / 不可见实验 → 404
    assert _post_compact(client, h_admin1, 999999).status_code == 404
    assert _post_compact(client, h_admin2, 999999).status_code == 404
    # 均未写入事件
    assert _events(app, exp_id) == []


# ---------------------------------------------------------------- 7) trace 展示状态流转
def test_trace_shows_compact_request_kind_and_status_transitions(client, h_admin1, app):
    _goal_id, exp_id = _create_exp(app, client, h_admin1)
    r = _post_compact(client, h_admin1, exp_id)
    assert r.status_code == 200, r.text
    seq = r.json()["seq"]

    ev = _trace_event(client, h_admin1, exp_id, seq)
    assert ev["type"] == "status"
    assert ev["content"] == "已请求手动压缩上下文，将在下一轮模型请求前执行"
    assert ev["status"] == "queued"
    assert ev["meta"] == {"kind": "compact_request"}
    assert ev["ts"]

    with app.state.session_factory() as db:
        assert experiment_trace.claim_compact_request(db, exp_id) is True
    ev = _trace_event(client, h_admin1, exp_id, seq)
    assert ev["status"] == "claimed"
    assert ev["meta"] == {"kind": "compact_request"}

    # 再请求一次 → 新事件，过期后 trace 显示 expired
    r = _post_compact(client, h_admin1, exp_id)
    seq2 = r.json()["seq"]
    assert seq2 == seq + 1
    with app.state.session_factory() as db:
        assert experiment_trace.expire_compact_requests(db, exp_id, reason="会话结束") == 1
    ev2 = _trace_event(client, h_admin1, exp_id, seq2)
    assert ev2["status"] == "expired"
    assert ev2["meta"] == {"kind": "compact_request"}


# ---------------------------------------------------------------- 8) 压缩触发判定纯函数
def test_should_run_compaction_logic():
    # 未配置上下文窗口或阈值：任何情况都不压缩
    assert _should_run_compaction(ctx_total=0, trigger=0, rough_tokens=9999, compacted=0, force=True) is False
    assert _should_run_compaction(ctx_total=32000, trigger=0, rough_tokens=9999, compacted=0, force=True) is False
    assert _should_run_compaction(ctx_total=32000, trigger=100, rough_tokens=9999, compacted=0, force=False) is True
    # 低于阈值：仅 force 生效
    assert _should_run_compaction(ctx_total=32000, trigger=1000, rough_tokens=500, compacted=0, force=False) is False
    assert _should_run_compaction(ctx_total=32000, trigger=1000, rough_tokens=500, compacted=0, force=True) is True
    # 次数上限 3：达到后不再压缩（包括 force）
    assert _should_run_compaction(ctx_total=32000, trigger=1000, rough_tokens=5000, compacted=3, force=True) is False
    assert _should_run_compaction(ctx_total=32000, trigger=1000, rough_tokens=5000, compacted=2, force=False) is True