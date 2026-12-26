"""方案 B：执行者↔协调者完整协调通道测试：状态流转、回执/提问、历史记录。"""

from __future__ import annotations

import json

from sqlalchemy import select

from app.models import CoordinatorNotice, Experiment, Goal, User
from app.services import experiment_trace
from app.services.coordinator_tools import execute
from tests.test_coordinator_executor_message import _call, _events, _setup


def test_coordinator_message_status_transitions(app, client, h_admin1):
    gid, exp_id, uid = _setup(app, client, h_admin1, name="消息状态流转")
    ok, summary, raw = _call(app, uid, gid, {"serial": 1, "text": "第一条协调者纠偏", "mode": "queue"})
    assert ok, summary
    seq = json.loads(raw)["seq"]
    ev = next(e for e in _events(app, exp_id) if e.seq == seq)
    data = dict(ev.data or {})
    assert data["status"] == "queued" and data["sender"] == "coordinator"

    with app.state.session_factory() as db:
        entries = experiment_trace.claim_queued_entries(db, exp_id)
    assert len(entries) == 1 and entries[0]["seq"] == seq
    assert entries[0]["sender"] == "coordinator" and entries[0]["status"] == "delivered"
    ev = next(e for e in _events(app, exp_id) if e.seq == seq)
    data = dict(ev.data or {})
    assert data["status"] == "delivered" and data["delivered_at"]

    with app.state.session_factory() as db:
        assert experiment_trace.acknowledge_delivered_coordinator_messages(db, exp_id) == 1
    ev = next(e for e in _events(app, exp_id) if e.seq == seq)
    data = dict(ev.data or {})
    assert data["status"] == "acknowledged" and data["acknowledged_at"]

    # 新排队消息在会话结束时过期
    ok, summary, raw = _call(app, uid, gid, {"serial": 1, "text": "第二条等待消息", "mode": "queue"})
    assert ok, summary
    seq2 = json.loads(raw)["seq"]
    with app.state.session_factory() as db:
        expired = experiment_trace.expire_queued_messages(db, exp_id, reason="会话结束")
    assert expired == 1
    ev2 = next(e for e in _events(app, exp_id) if e.seq == seq2)
    assert dict(ev2.data or {})["status"] == "expired"

    # trace 返回状态，前端可区分展示
    trace = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    shown = {e["seq"]: e for e in trace["events"]}
    assert shown[seq]["status"] == "acknowledged" and shown[seq2]["status"] == "expired"


def test_executor_post_to_coordinator_and_history_tool(app, client, h_admin1):
    gid, exp_id, uid = _setup(app, client, h_admin1, name="执行者向协调者发消息")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        exp = db.get(Experiment, exp_id)
        ok, note, payload = experiment_trace.post_executor_coordinator_message(
            db, goal, exp, "question", "是否改用余弦学习率？",
        )
        assert ok and "暂停" in note, note
        assert payload["kind"] == "question" and payload["waiting"] is True
        assert payload["notice_state"] == "排队中"
        q_seq = payload["seq"]

        ok2, note2, payload2 = experiment_trace.post_executor_coordinator_message(
            db, goal, exp, "report", "已按协调者要求调整学习率",
        )
        assert ok2 and "回执" in note2, note2
        assert payload2["kind"] == "report" and payload2["waiting"] is False

        assert experiment_trace.post_executor_coordinator_message(db, goal, exp, "bad", "x")[0] is False
        assert experiment_trace.post_executor_coordinator_message(db, goal, exp, "question", "  ")[0] is False

        notices = [
            n for n in db.scalars(
                select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid).order_by(CoordinatorNotice.id)
            )
            if n.text.startswith(("【执行者 Agent 提问】", "【执行者 Agent 回执】"))
        ]
    assert len(notices) == 2
    assert notices[0].state == "排队中" and notices[0].text.startswith("【执行者 Agent 提问】")
    assert "实验 #1" in notices[0].text and "是否改用余弦学习率？" in notices[0].text
    assert "send_experiment_message(serial=1" in notices[0].text
    assert notices[1].text.startswith("【执行者 Agent 回执】") and "已按协调者要求调整学习率" in notices[1].text

    # 协调者发一条纠偏并推进到 acknowledged
    ok, summary, raw = _call(app, uid, gid, {"serial": 1, "text": "同意，改用余弦学习率", "mode": "queue"})
    assert ok, summary
    with app.state.session_factory() as db:
        assert len(experiment_trace.claim_queued_entries(db, exp_id)) == 1
        assert experiment_trace.acknowledge_delivered_coordinator_messages(db, exp_id) == 1

    # 协调者通过 get_experiment_messages 查看历史纠偏与执行者消息
    with app.state.session_factory() as db:
        user = db.get(User, uid)
        ok, summary, body = execute(db, user, gid, "get_experiment_messages", {
            "purpose": "查看历史纠偏记录", "serial": 1,
        })
    assert ok, summary
    history = json.loads(body)
    assert history["used"] == 1 and history["limit"] == 5
    assert history["coordinator_messages"][0]["text"] == "同意，改用余弦学习率"
    assert history["coordinator_messages"][0]["status"] == "acknowledged"
    assert history["coordinator_messages"][0]["acknowledged_at"]
    kinds = [m["kind"] for m in history["executor_messages"]]
    assert kinds == ["question", "report"]
    assert history["executor_messages"][0]["text"] == "是否改用余弦学习率？"
    assert history["executor_messages"][0]["seq"] == q_seq
