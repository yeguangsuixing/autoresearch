"""平台事件自愈、静默失败通知与排队消息过期。"""

from __future__ import annotations

import time
from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import select, update

from app.db.base import utcnow
from app.models import (
    CoordinatorNotice,
    Experiment,
    Goal,
    GoalChatMessage,
    Project,
    ProjectDirectorMessage,
    UserNotification,
)
from app.services import (
    agent,
    chat_runtime,
    chat_turns,
    coordinator,
    notices,
    research_director_chat,
)
from tests.conftest import create_goal, create_project


def _project_goal(client, headers, name):
    project = create_project(client, headers, name=name)
    goal = create_goal(client, headers, project["id"], name=name,
                       target=[99.9, None, None], slots=["GPU 0"])
    return project["id"], goal["id"]


def _activate(factory, gid):
    # 用 core update 避免触发 Goal 的 before_flush 事件通知，保持本测试的通知集合干净
    with factory() as db:
        db.execute(update(Goal).where(Goal.id == gid).values(state="研究中"))
        db.commit()


def _rows(factory, model, *where):
    with factory() as db:
        return db.scalars(select(model).where(*where)).all()


def test_reset_stuck_requeues_and_notifies(client, h_admin1):
    _, gid = _project_goal(client, h_admin1, "处理中自愈")
    factory = client.app.state.session_factory
    _activate(factory, gid)
    old = utcnow() - timedelta(minutes=30)
    with factory() as db:
        goal = db.get(Goal, gid)
        db.add_all([
            CoordinatorNotice(goal_id=gid, firm_id=goal.firm_id,
                              text=f"实验 #{n} · 失败 · 远端状态 异常", state="处理中",
                              created_at=old)
            for n in (1, 2)
        ])
        db.commit()

    with factory() as db:
        # 有活跃回合时不动
        assert notices.reset_stuck(
            db, is_active=lambda key: key[0] == "coordinator" and key[1] == gid,
        ) == 0
        db.rollback()
        # 无活跃回合时全部重置，并发一条 notice_stuck
        assert notices.reset_stuck(db) == 2
        db.commit()

    states = [r.state for r in _rows(factory, CoordinatorNotice, CoordinatorNotice.goal_id == gid)]
    assert states == ["排队中", "排队中"]
    with factory() as db:
        note = db.scalar(select(UserNotification).where(UserNotification.kind == "notice_stuck"))
        assert note is not None
        assert note.severity == "warning"
        assert note.title == "有 2 条平台事件重新排队"
        assert note.link_path == f"/goals/{gid}"
        assert note.dedupe_key == f"notice_stuck:{gid}"

    # 新卡住的通知不满足 10 分钟阈值，deliver 的自愈不会误伤
    with factory() as db:
        db.add(CoordinatorNotice(goal_id=gid, firm_id=db.get(Goal, gid).firm_id,
                                 text="实验 #3 · 运行中", state="处理中"))
        db.commit()
        assert notices.reset_stuck(db, older_than_seconds=600) == 0
        db.rollback()


def test_unconfigured_agent_marks_record_only_and_notifies(client, h_admin1, monkeypatch):
    _, gid = _project_goal(client, h_admin1, "未配置模型")
    factory = client.app.state.session_factory
    _activate(factory, gid)
    with factory() as db:
        goal = db.get(Goal, gid)
        db.add_all([
            CoordinatorNotice(goal_id=gid, firm_id=goal.firm_id,
                              text=f"实验 #{n} · 已完成", state="排队中")
            for n in range(3)
        ])
        db.commit()
        owner = goal.project.owner_id

    state = client.app.state
    monkeypatch.setattr(agent, "sim_agent_ready", lambda *args: False)
    monkeypatch.setattr(chat_runtime.hub, "is_active", lambda key: False)
    notices.deliver(state)

    rows = _rows(factory, CoordinatorNotice, CoordinatorNotice.goal_id == gid)
    assert [r.state for r in rows] == ["仅记录"] * 3
    with factory() as db:
        note = db.scalar(select(UserNotification).where(
            UserNotification.kind == "agent_unconfigured"))
        assert note is not None
        assert note.severity == "critical"
        assert note.title == "Agent 未配置，3 条平台事件无法处理"
        assert "个人 Agent 设置" in note.body
        assert note.link_path == f"/goals/{gid}"
        assert note.dedupe_key == f"agent_unconfigured:{owner}"


def test_reply_save_failure_notifies_and_keeps_pending(client, h_admin1, monkeypatch):
    _, gid = _project_goal(client, h_admin1, "保存失败")
    factory = client.app.state.session_factory
    with factory() as db:
        goal = db.get(Goal, gid)
        firm_id, owner = goal.firm_id, goal.project.owner_id
    monkeypatch.setattr(coordinator, "_save_items",
                        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("disk full")))
    coordinator._schedule_save(
        factory, None, firm_id=firm_id, goal_id=gid, user_id=owner,
        items=[("user", "请汇报进展", []), ("assistant", "已经生成的回复", [])],
    )

    deadline = time.time() + 5
    while time.time() < deadline:
        with factory() as db:
            note = db.scalar(select(UserNotification).where(
                UserNotification.kind == "reply_save_failed",
                UserNotification.target_id == gid,
            ))
            if note is not None:
                severity, title, body = note.severity, note.title, note.body
                dedupe = note.dedupe_key
                break
        time.sleep(0.05)
    else:
        raise AssertionError("未发出 reply_save_failed 通知")

    assert severity == "critical"
    assert title == "协调者回复未能保存"
    assert "disk full" in body
    assert dedupe == f"reply_save_failed:goal:{gid}"
    pending = coordinator._pending_list(gid)
    assert any(p["content"] == "已经生成的回复" for p in pending), pending
    coordinator._pending_remove(gid, [p["token"] for p in pending])


def test_director_save_failure_notifies_and_keeps_pending(client, h_admin1, monkeypatch):
    pid, _ = _project_goal(client, h_admin1, "专家保存失败")
    factory = client.app.state.session_factory
    with factory() as db:
        project = db.get(Project, pid)
        firm_id, owner = project.firm_id, project.owner_id
    monkeypatch.setattr(research_director_chat, "_save_items",
                        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("no space")))
    research_director_chat._schedule_save(
        factory, None, firm_id=firm_id, project_id=pid, user_id=owner,
        items=[("user", "分析项目", []), ("assistant", "专家回复", [])],
    )

    deadline = time.time() + 5
    while time.time() < deadline:
        with factory() as db:
            note = db.scalar(select(UserNotification).where(
                UserNotification.kind == "reply_save_failed",
                UserNotification.target_id == pid,
                UserNotification.target_type == "project",
            ))
            if note is not None:
                body, dedupe = note.body, note.dedupe_key
                break
        time.sleep(0.05)
    else:
        raise AssertionError("未发出专家 reply_save_failed 通知")

    assert "no space" in body
    assert dedupe == f"reply_save_failed:project:{pid}"
    pending = research_director_chat._pending_list(pid)
    assert any(p["content"] == "专家回复" for p in pending), pending
    research_director_chat._pending_remove(pid, [p["token"] for p in pending])


def test_queued_messages_expire_and_notify(client, h_admin1):
    pid, gid = _project_goal(client, h_admin1, "排队过期")
    factory = client.app.state.session_factory
    old = utcnow() - timedelta(minutes=20)
    long_text = "请把失败原因和完整日志贴出来，并说明下一步计划。" * 5
    with factory() as db:
        goal = db.get(Goal, gid)
        firm_id, owner = goal.firm_id, goal.project.owner_id
        db.add_all([
            GoalChatMessage(firm_id=firm_id, goal_id=gid, user_id=owner, role="user",
                            content=long_text, status="queued", created_at=old),
            ProjectDirectorMessage(firm_id=firm_id, project_id=pid, user_id=owner, role="user",
                                   content="项目级排队消息", status="queued", created_at=old),
        ])
        db.commit()

    with factory() as db:
        assert chat_turns.expire_stale_queued(db) == 2
        db.commit()

    with factory() as db:
        assert db.scalar(select(GoalChatMessage).where(GoalChatMessage.goal_id == gid)).status == "expired"
        assert db.scalar(select(ProjectDirectorMessage).where(
            ProjectDirectorMessage.project_id == pid)).status == "expired"
        notes = db.scalars(select(UserNotification).where(
            UserNotification.kind == "queued_expired")).all()
        assert len(notes) == 2
        assert all(n.severity == "warning" for n in notes)
        assert any(long_text[:80] in n.body for n in notes)
        assert all(n.link_path in (f"/goals/{gid}", f"/projects/{pid}") for n in notes)


def test_failed_experiment_notice_includes_reason(client, h_admin1):
    _, gid = _project_goal(client, h_admin1, "失败实验原因")
    factory = client.app.state.session_factory
    _activate(factory, gid)
    with factory() as db:
        goal = db.get(Goal, gid)
        db.add(Experiment(
            firm_id=goal.firm_id, goal_id=gid, serial=1, kind=0, slot=0,
            state="interrupted", result="失败", note="OOM 内存不足",
        ))
        db.commit()
        row = db.scalar(select(CoordinatorNotice).where(
            CoordinatorNotice.goal_id == gid,
            CoordinatorNotice.text.contains("实验 #1"),
        ))
        assert row is not None
        assert "原因 OOM 内存不足；失败" in row.text

    assert len(notices._failure_detail(SimpleNamespace(note="x" * 300, result=None))) == 200
