"""协调者定时消息：工具注册/校验、到点触发通知与幂等、非研究中目标只留痕、原样投递。"""
import json
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.db.base import local_str, utcnow
from app.models import CoordinatorNotice, CoordinatorScheduledMessage, Goal, User
from app.services import agent, chat_runtime, coordinator, coordinator_tools, notices, scheduled_messages
from tests.conftest import create_goal, create_project
from tests.test_coordinator_stop import _me

SCHEDULED_TOOL = "schedule_message"


def _goal(client, headers, name, *, state="研究中"):
    project = create_project(client, headers, name=name)
    goal = create_goal(client, headers, project["id"], name=name + "目标",
                       target=[99.9, None, None], concurrency=1)
    with client.app.state.session_factory() as db:
        # 用 Core UPDATE 改状态：绕开 notices.collect 的 Goal 变更通知，只留本用例自己造的通知
        db.execute(update(Goal).where(Goal.id == goal["id"]).values(state=state))
        db.commit()
    return goal["id"]


def _user(client, headers):
    with client.app.state.session_factory() as db:
        return db.get(User, _me(client, headers)["id"])


def test_tool_schema_registered():
    tool = next(t for t in coordinator_tools.TOOLS if t["function"]["name"] == SCHEDULED_TOOL)
    fn = tool["function"]
    params = fn["parameters"]
    assert set(params["required"]) == {"purpose", "delay_seconds", "message"}
    assert params["properties"]["delay_seconds"]["type"] == "integer"
    assert params["properties"]["delay_seconds"]["minimum"] == 30
    assert params["properties"]["delay_seconds"]["maximum"] == 604800
    assert params["properties"]["message"]["minLength"] == 1
    assert params["properties"]["message"]["maxLength"] == 2000
    assert scheduled_messages.MESSAGE_PREFIX in fn["description"]
    assert any(t["function"]["name"] == SCHEDULED_TOOL for t in coordinator.CHAT_TOOLS)
    assert SCHEDULED_TOOL in coordinator.COORDINATOR_TOOL_RULE
    assert SCHEDULED_TOOL in coordinator_tools.FIELDS


def test_schedule_message_persists_and_validates(client, h_admin1, app):
    gid = _goal(client, h_admin1, "定时消息落库")
    with app.state.session_factory() as db:
        user = _user(client, h_admin1)
        before = utcnow()
        ok, msg, body = coordinator_tools.execute(db, user, gid, SCHEDULED_TOOL, {
            "purpose": "等训练收敛", "delay_seconds": 600, "message": "回来看看训练是否收敛",
        })
        assert ok, msg
        assert msg.startswith("已设置定时消息：")
        assert "约 10 分钟后" in msg
        payload = json.loads(body)
        row = db.scalars(select(CoordinatorScheduledMessage)).one()
        assert row.id == payload["id"] and row.goal_id == gid
        assert row.state == "待触发" and row.fired_at is None and row.notice_id is None
        assert row.message == "回来看看训练是否收敛"
        assert (row.due_at - before).total_seconds() == pytest.approx(600, abs=5)
        assert payload["due_at"] == local_str(row.due_at)
        assert payload["due_at"] in msg
        assert f"#{row.id}" in msg and "cancel_scheduled_message" in msg

        for extra, hint in [
            ({"delay_seconds": 29, "message": "太短"}, "30 至 604800"),
            ({"delay_seconds": 604801, "message": "太长"}, "30 至 604800"),
            ({"delay_seconds": 60.5, "message": "浮点秒"}, "30 至 604800"),
            ({"delay_seconds": True, "message": "布尔"}, "30 至 604800"),
            ({"delay_seconds": 60, "message": ""}, "message"),
            ({"delay_seconds": 60, "message": "   "}, "message"),
            ({"delay_seconds": 60, "message": "长" * 2001}, "message"),
            ({"delay_seconds": 60}, "message"),
        ]:
            ok, err, _ = coordinator_tools.execute(db, user, gid, SCHEDULED_TOOL, {"purpose": "校验", **extra})
            assert not ok and hint in err, (extra, err)
        assert db.scalars(select(CoordinatorScheduledMessage)).all() == [row]

    ended = _goal(client, h_admin1, "已结束目标", state="已达成")
    with app.state.session_factory() as db:
        user = _user(client, h_admin1)
        ok, err, _ = coordinator_tools.execute(db, user, ended, SCHEDULED_TOOL, {
            "purpose": "结束后提醒", "delay_seconds": 60, "message": "不该设置成功",
        })
        assert not ok and "研究中" in err
        assert db.scalars(select(CoordinatorScheduledMessage).where(
            CoordinatorScheduledMessage.goal_id == ended)).all() == []


def test_fire_due_notice_and_idempotent(client, h_admin1, app):
    gid = _goal(client, h_admin1, "定时触发")
    with app.state.session_factory() as db:
        user = _user(client, h_admin1)
        ok, msg, _ = coordinator_tools.execute(db, user, gid, SCHEDULED_TOOL, {
            "purpose": "等 40 分钟", "delay_seconds": 2400, "message": "回来复盘本次实验",
        })
        assert ok, msg
        row = db.scalars(select(CoordinatorScheduledMessage)).one()
        # 未到期不触发
        assert scheduled_messages.fire_due(db) == 0
        assert row.state == "待触发"
        # 到期触发：生成通知、回填 notice_id、行状态变已触发
        due = row.due_at + timedelta(seconds=1)
        assert scheduled_messages.fire_due(db, now=due) == 1
        db.commit()
        db.refresh(row)
        assert row.state == "已触发" and row.fired_at == due
        notice = db.get(CoordinatorNotice, row.notice_id)
        assert notice is not None and notice.goal_id == gid
        assert notice.text == "【定时消息】回来复盘本次实验"
        assert notice.state == "排队中"
        # 重复调用幂等
        assert scheduled_messages.fire_due(db, now=due + timedelta(seconds=5)) == 0
        assert db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid)).all() == [notice]


def test_fire_due_records_only_when_goal_not_researching(client, h_admin1, app):
    gid = _goal(client, h_admin1, "已暂停目标", state="已暂停")
    with app.state.session_factory() as db:
        row = scheduled_messages.schedule(db, db.get(Goal, gid), "继续推进下一轮", 30)
        db.commit()
        assert scheduled_messages.fire_due(db, now=row.due_at) == 1
        db.commit()
        db.refresh(row)
        notice = db.get(CoordinatorNotice, row.notice_id)
        assert notice.state == "仅记录"
        assert notice.text == "【定时消息】继续推进下一轮"
        assert db.scalars(select(CoordinatorNotice).where(
            CoordinatorNotice.goal_id == gid, CoordinatorNotice.state == "排队中")).all() == []


def test_deliver_scheduled_message_verbatim(client, h_admin1, app, monkeypatch):
    gid = _goal(client, h_admin1, "原样投递")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        db.add(CoordinatorNotice(goal_id=gid, firm_id=goal.firm_id,
                                 text="【定时消息】回来看看训练曲线", state="排队中"))
        db.commit()
    state = app.state
    jobs = []
    monkeypatch.setattr(agent, "sim_agent_ready", lambda *a: True)
    monkeypatch.setattr(chat_runtime, "coordinator_initial_params",
                        lambda goal_id, text, *a, **k: {"text": text, "tokens": []})
    monkeypatch.setattr(chat_runtime.hub, "submit_or_enqueue",
                        lambda key, fn, ctx, init: (jobs.append((key, ctx, init())), "created"))
    notices.deliver(state)
    assert len(jobs) == 1
    key, _ctx, params = jobs[0]
    assert key[0] == "coordinator" and key[1] == gid and len(key) == 3
    assert params["text"] == "【定时消息】回来看看训练曲线"


def test_list_and_cancel_tools_registered():
    tools = {t["function"]["name"]: t["function"] for t in coordinator_tools.TOOLS}
    list_fn = tools["list_scheduled_messages"]
    assert set(list_fn["parameters"]["required"]) == {"purpose"}
    assert list_fn["parameters"]["properties"]["include_done"]["type"] == "boolean"
    cancel_fn = tools["cancel_scheduled_message"]
    assert set(cancel_fn["parameters"]["required"]) == {"purpose", "message_id"}
    message_id = cancel_fn["parameters"]["properties"]["message_id"]
    assert message_id["type"] == "integer" and message_id["minimum"] == 1
    for name in ("list_scheduled_messages", "cancel_scheduled_message"):
        assert name in coordinator_tools.FIELDS
        assert name in coordinator.COORDINATOR_TOOL_RULE
        assert any(t["function"]["name"] == name for t in coordinator.CHAT_TOOLS)
    assert "include_done" in list_fn["description"]
    assert "message_id" in cancel_fn["description"]


def test_list_messages_pending_order(client, h_admin1, app):
    gid = _goal(client, h_admin1, "定时列表")
    with app.state.session_factory() as db:
        user = _user(client, h_admin1)
        ok, msg, body = coordinator_tools.execute(db, user, gid, "list_scheduled_messages", {"purpose": "看列表"})
        assert ok, msg
        empty = json.loads(body)
        assert empty["pending"] == [] and empty["pending_count"] == 0
        assert "done" not in empty and empty["now"]
        goal = db.get(Goal, gid)
        late = scheduled_messages.schedule(db, goal, "长" * 400, 3600)
        early = scheduled_messages.schedule(db, goal, "先回来的提醒", 1800)
        db.commit()
        ok, msg, body = coordinator_tools.execute(db, user, gid, "list_scheduled_messages", {"purpose": "看列表"})
        assert ok and msg == "定时消息列表"
        data = json.loads(body)
        assert data["pending_count"] == 2
        assert [i["id"] for i in data["pending"]] == [early.id, late.id]
        first, second = data["pending"]
        assert first["state"] == "待触发"
        assert 1700 <= first["in_seconds"] <= 1800
        assert 3500 <= second["in_seconds"] <= 3600
        assert first["due_at"] == local_str(early.due_at)
        assert first["message"] == "先回来的提醒"
        assert len(second["message"]) == 301 and second["message"].endswith("…")
        assert "done" not in data


def test_list_messages_include_done(client, h_admin1, app):
    gid = _goal(client, h_admin1, "定时列表已完成")
    with app.state.session_factory() as db:
        user = _user(client, h_admin1)
        goal = db.get(Goal, gid)
        fired = scheduled_messages.schedule(db, goal, "已触发的那条", 1800)
        cancelled = scheduled_messages.schedule(db, goal, "被取消的那条", 3600)
        pending = scheduled_messages.schedule(db, goal, "还在等的那条", 5400)
        db.commit()
        assert scheduled_messages.fire_due(db, now=fired.due_at) == 1
        db.commit()
        assert scheduled_messages.cancel(db, gid, cancelled.id).state == "已取消"
        db.commit()

        ok, _msg, body = coordinator_tools.execute(db, user, gid, "list_scheduled_messages", {"purpose": "只看待触发"})
        data = json.loads(body)
        assert [i["id"] for i in data["pending"]] == [pending.id]
        assert "done" not in data

        ok, _msg, body = coordinator_tools.execute(
            db, user, gid, "list_scheduled_messages", {"purpose": "含历史", "include_done": True})
        data = json.loads(body)
        assert [i["id"] for i in data["pending"]] == [pending.id]
        done = data["done"]
        assert [i["id"] for i in done] == [cancelled.id, fired.id]
        assert [i["state"] for i in done] == ["已取消", "已触发"]
        assert done[0]["notice_id"] is None
        assert done[1]["notice_id"] is not None
        assert done[1]["message"] == "已触发的那条"
        # in_seconds 统一按「相对当前时间」计算（>=0）：本用例的触发是合成时刻，原定时间仍在未来
        assert 3500 <= done[0]["in_seconds"] <= 3600
        assert 1700 <= done[1]["in_seconds"] <= 1800


def test_cancel_message_success(client, h_admin1, app):
    gid = _goal(client, h_admin1, "取消定时")
    with app.state.session_factory() as db:
        user = _user(client, h_admin1)
        row = scheduled_messages.schedule(db, db.get(Goal, gid), "这条会被取消", 600)
        db.commit()
        ok, msg, _ = coordinator_tools.execute(
            db, user, gid, "cancel_scheduled_message", {"purpose": "不需要了", "message_id": row.id})
        assert ok, msg
        assert msg.startswith(f"已取消定时消息 #{row.id}（原定 ")
        db.refresh(row)
        assert row.state == "已取消"
        data = json.loads(coordinator_tools.execute(
            db, user, gid, "list_scheduled_messages", {"purpose": "确认"})[2])
        assert data["pending"] == [] and data["pending_count"] == 0
        # 已取消的到期不再触发，也不生成通知
        assert scheduled_messages.fire_due(db, now=row.due_at + timedelta(seconds=1)) == 0
        assert db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid)).all() == []


def test_cancel_message_errors(client, h_admin1, app):
    gid = _goal(client, h_admin1, "取消错误")
    other = _goal(client, h_admin1, "另一个目标")
    with app.state.session_factory() as db:
        user = _user(client, h_admin1)
        goal = db.get(Goal, gid)
        pending = scheduled_messages.schedule(db, goal, "待触发", 5400)
        fired = scheduled_messages.schedule(db, goal, "会触发", 1200)
        cancelled = scheduled_messages.schedule(db, goal, "会取消", 1800)
        foreign = scheduled_messages.schedule(db, db.get(Goal, other), "别人的提醒", 60)
        db.commit()
        scheduled_messages.fire_due(db, now=fired.due_at)
        db.commit()
        scheduled_messages.cancel(db, gid, cancelled.id)
        db.commit()

        def cancel(args):
            return coordinator_tools.execute(db, user, gid, "cancel_scheduled_message", {"purpose": "取消", **args})

        ok, err, _ = cancel({"message_id": 999999})
        assert not ok and "未找到该目标的定时消息 #999999" in err
        ok, err, _ = cancel({"message_id": foreign.id})
        assert not ok and "未找到该目标的定时消息" in err
        ok, err, _ = cancel({"message_id": fired.id})
        assert not ok and f"定时消息 #{fired.id} 当前状态为「已触发」，不能再取消" in err
        ok, err, _ = cancel({"message_id": cancelled.id})
        assert not ok and f"定时消息 #{cancelled.id} 当前状态为「已取消」，不能再取消" in err
        for bad in (0, -1, True, 1.5, "3"):
            ok, err, _ = cancel({"message_id": bad})
            assert not ok and "message_id 必须为正整数" in err, (bad, err)
        ok, err, _ = coordinator_tools.execute(db, user, gid, "cancel_scheduled_message", {"purpose": "缺参"})
        assert not ok and "message_id 必须为正整数" in err
        db.refresh(pending)
        assert pending.state == "待触发"
