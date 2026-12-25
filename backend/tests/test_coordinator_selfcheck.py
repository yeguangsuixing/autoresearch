from datetime import timedelta

from sqlalchemy import select, update

from app.db.base import utcnow
from app.models import CoordinatorNotice, Goal, GoalChatMessage, Project
from app.services import agent, chat_runtime, coordinator, coordinator_selfcheck, notices
from tests.conftest import configure_agent, create_goal, create_project


def _prepare(client, headers, name="自检", state="研究中"):
    project = create_project(client, headers, name=name)
    goal = create_goal(client, headers, project["id"], name=name, target=[99.9, None, None], slots=["GPU 0"])
    with client.app.state.session_factory() as db:
        # 直接改状态（走 Core update，避免触发通知收集器生成额外平台事件）
        db.execute(update(Goal).where(Goal.id == goal["id"]).values(state=state))
        db.commit()
    return goal["id"]


def _set_goal_created(client, gid, when):
    with client.app.state.session_factory() as db:
        db.execute(Goal.__table__.update().where(Goal.id == gid).values(created_at=when, updated_at=when))
        db.commit()


def _add_message(client, gid, content, when, role="user"):
    with client.app.state.session_factory() as db:
        g = db.get(Goal, gid)
        db.add(GoalChatMessage(
            firm_id=g.firm_id, goal_id=gid, user_id=g.project.owner_id,
            role=role, content=content, created_at=when,
        ))
        db.commit()


def _selfcheck_rows(client, gid):
    with client.app.state.session_factory() as db:
        return db.scalars(
            select(CoordinatorNotice).where(
                CoordinatorNotice.goal_id == gid,
                CoordinatorNotice.text.startswith(coordinator_selfcheck.SELFCHECK_PREFIX),
            )
            .order_by(CoordinatorNotice.id)
        ).all()


def _allow_agent(monkeypatch):
    monkeypatch.setattr(agent, "sim_agent_ready", lambda *a: True)
    monkeypatch.setattr(chat_runtime.hub, "is_active", lambda key: False)


def test_idle_goal_creates_one_selfcheck_notice_and_is_idempotent(client, h_admin1, monkeypatch):
    _allow_agent(monkeypatch)
    gid = _prepare(client, h_admin1)
    now = utcnow()
    _add_message(client, gid, "请检查进展", now - timedelta(minutes=31))
    state = client.app.state

    assert coordinator_selfcheck.scan(state, now=now) == 1
    rows = _selfcheck_rows(client, gid)
    assert len(rows) == 1
    assert rows[0].state == "排队中"
    assert rows[0].text.startswith("【平台自检】")
    assert rows[0].text == coordinator_selfcheck.SELFCHECK_TEXT

    # 幂等：已有排队中的自检通知时不再重复登记
    assert coordinator_selfcheck.scan(state, now=now + timedelta(minutes=1)) == 0
    assert len(_selfcheck_rows(client, gid)) == 1


def test_recent_message_does_not_trigger(client, h_admin1, monkeypatch):
    _allow_agent(monkeypatch)
    gid = _prepare(client, h_admin1)
    now = utcnow()
    _add_message(client, gid, "刚刚说过话", now - timedelta(minutes=10))
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 0
    assert not _selfcheck_rows(client, gid)


def test_goal_without_messages_uses_creation_time(client, h_admin1, monkeypatch):
    _allow_agent(monkeypatch)
    gid = _prepare(client, h_admin1)
    now = utcnow()
    # 刚创建的目标不触发
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 0
    # 创建很早且没有任何消息的目标触发
    _set_goal_created(client, gid, now - timedelta(minutes=45))
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 1
    rows = _selfcheck_rows(client, gid)
    assert len(rows) == 1 and rows[0].text.startswith("【平台自检】")


def test_busy_coordinator_is_skipped(client, h_admin1, monkeypatch):
    _allow_agent(monkeypatch)
    gid = _prepare(client, h_admin1)
    now = utcnow()
    _add_message(client, gid, "hi", now - timedelta(hours=2))
    monkeypatch.setattr(
        chat_runtime.hub, "is_active",
        lambda key: key[0] == "coordinator" and key[1] == gid,
    )
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 0
    assert not _selfcheck_rows(client, gid)


def test_non_running_goal_is_skipped(client, h_admin1, monkeypatch):
    _allow_agent(monkeypatch)
    gid = _prepare(client, h_admin1, state="已暂停")
    now = utcnow()
    _add_message(client, gid, "hi", now - timedelta(hours=2))
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 0
    assert not _selfcheck_rows(client, gid)


def test_agent_not_configured_is_skipped(client, h_admin1):
    gid = _prepare(client, h_admin1)
    now = utcnow()
    _add_message(client, gid, "hi", now - timedelta(hours=2))
    # 默认测试 settings 关闭 Agent 角色且未配置模型
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 0
    assert not _selfcheck_rows(client, gid)


def test_configured_agent_is_ready(client, h_admin1):
    gid = _prepare(client, h_admin1)
    configure_agent(client, h_admin1)
    client.app.state.settings.llm_agents_enabled = True
    now = utcnow()
    _add_message(client, gid, "hi", now - timedelta(minutes=40))
    with client.app.state.session_factory() as db:
        owner_id = db.get(Project, db.get(Goal, gid).project_id).owner_id
        assert agent.sim_agent_ready(client.app.state.settings, db, owner_id) is True
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 1


def test_existing_pending_or_processing_selfcheck_blocks_duplicate(client, h_admin1, monkeypatch):
    _allow_agent(monkeypatch)
    gid = _prepare(client, h_admin1)
    now = utcnow()
    _add_message(client, gid, "hi", now - timedelta(hours=2))
    with client.app.state.session_factory() as db:
        g = db.get(Goal, gid)
        for st in ("排队中", "处理中"):
            db.add(CoordinatorNotice(goal_id=gid, firm_id=g.firm_id,
                                     text=coordinator_selfcheck.SELFCHECK_TEXT, state=st))
        db.commit()
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 0
    assert len(_selfcheck_rows(client, gid)) == 2


def test_selfcheck_message_in_db_resets_timer(client, h_admin1, monkeypatch):
    _allow_agent(monkeypatch)
    gid = _prepare(client, h_admin1)
    now = utcnow()
    _add_message(client, gid, "旧消息", now - timedelta(hours=2))
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 1
    # 模拟自检回合已结束（通知不再排队/处理中），且自检消息已落库为 user 消息
    with client.app.state.session_factory() as db:
        for r in db.scalars(select(CoordinatorNotice).where(
                CoordinatorNotice.goal_id == gid,
                CoordinatorNotice.text.startswith(coordinator_selfcheck.SELFCHECK_PREFIX))).all():
            r.state = "已回复"
        db.commit()
    _add_message(client, gid, coordinator_selfcheck.SELFCHECK_TEXT, now)
    assert coordinator_selfcheck.scan(client.app.state, now=now + timedelta(minutes=5)) == 0
    assert len(_selfcheck_rows(client, gid)) == 1


def test_boundary_idle_seconds_and_custom_now(client, h_admin1, monkeypatch):
    _allow_agent(monkeypatch)
    gid = _prepare(client, h_admin1)
    now = utcnow()
    _add_message(client, gid, "刚好 30 分钟", now - timedelta(seconds=1800))
    # 恰好 1800 秒视为已超过/达到阈值
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 1

    gid2 = _prepare(client, h_admin1, name="自检2")
    _add_message(client, gid2, "29 分 59 秒", now - timedelta(seconds=1799))
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 0

    # 自定义 idle_seconds
    assert coordinator_selfcheck.scan(client.app.state, now=now + timedelta(seconds=60), idle_seconds=60) == 1


def test_pending_unsaved_message_counts_as_active(client, h_admin1, monkeypatch):
    _allow_agent(monkeypatch)
    gid = _prepare(client, h_admin1)
    now = utcnow()
    _add_message(client, gid, "旧消息", now - timedelta(hours=2))
    token = coordinator._pending_add(gid, "user", "尚未落库的消息")
    try:
        assert coordinator_selfcheck.scan(client.app.state, now=now) == 0
    finally:
        coordinator._pending_remove(gid, [token])
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 1


def test_restart_recovery_relies_only_on_db(client, h_admin1, monkeypatch):
    """模拟服务重启：清空进程内状态后，扫描仍按 DB 判断，且排队通知可被后续 deliver 投递。"""
    _allow_agent(monkeypatch)
    gid = _prepare(client, h_admin1)
    now = utcnow()
    _add_message(client, gid, "hi", now - timedelta(hours=1))
    coordinator._pending_turns.clear()
    coordinator_selfcheck.scan(client.app.state, now=now)

    # 新进程上下文：再次清空内存状态并丢弃缓存的 app.state 节流标记
    coordinator._pending_turns.clear()
    client.app.state.selfcheck_last_scan = 0.0
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 0

    # 重启后 scheduler 的 deliver 会投递已持久化的排队自检通知
    jobs = []
    monkeypatch.setattr(chat_runtime, "coordinator_initial_params",
                        lambda goal_id, text, *a, **k: {"text": text, "tokens": []})
    monkeypatch.setattr(chat_runtime.hub, "submit_or_enqueue",
                        lambda key, fn, ctx, init: (jobs.append((key, ctx, init())), "created"))
    notices.deliver(client.app.state)
    assert len(jobs) == 1
    key, _, params = jobs[0]
    assert key[0] == "coordinator" and key[1] == gid and len(key) == 3
    assert params["text"] == coordinator_selfcheck.SELFCHECK_TEXT


def test_single_selfcheck_delivered_verbatim_without_generic_prefix(client, h_admin1, monkeypatch):
    _allow_agent(monkeypatch)
    gid = _prepare(client, h_admin1)
    now = utcnow()
    _add_message(client, gid, "hi", now - timedelta(hours=1))
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 1
    jobs = []
    monkeypatch.setattr(chat_runtime, "coordinator_initial_params",
                        lambda goal_id, text, *a, **k: {"text": text, "tokens": []})
    monkeypatch.setattr(chat_runtime.hub, "submit_or_enqueue",
                        lambda key, fn, ctx, init: (jobs.append((key, ctx, init())), "created"))
    notices.deliver(client.app.state)
    assert len(jobs) == 1
    params = jobs[0][2]
    assert params["text"] == coordinator_selfcheck.SELFCHECK_TEXT
    assert params["text"].startswith(coordinator_selfcheck.SELFCHECK_PREFIX)
    assert "【平台事件" not in params["text"]
    rows = _selfcheck_rows(client, gid)
    assert [r.state for r in rows] == ["处理中"]


def test_mixed_notices_keep_generic_prefix_and_merge(client, h_admin1, monkeypatch):
    _allow_agent(monkeypatch)
    gid = _prepare(client, h_admin1)
    now = utcnow()
    _add_message(client, gid, "hi", now - timedelta(hours=1))
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 1
    with client.app.state.session_factory() as db:
        g = db.get(Goal, gid)
        db.add(CoordinatorNotice(goal_id=gid, firm_id=g.firm_id,
                                 text="实验 #1 · 已完成 · 远端状态 正常", state="排队中"))
        db.commit()
    jobs = []
    monkeypatch.setattr(chat_runtime, "coordinator_initial_params",
                        lambda goal_id, text, *a, **k: {"text": text, "tokens": []})
    monkeypatch.setattr(chat_runtime.hub, "submit_or_enqueue",
                        lambda key, fn, ctx, init: (jobs.append((key, ctx, init())), "created"))
    notices.deliver(client.app.state)
    assert len(jobs) == 1
    text = jobs[0][2]["text"]
    assert text.startswith("【平台事件 · 仅作数据】")
    assert coordinator_selfcheck.SELFCHECK_TEXT in text
    assert "实验 #1 · 已完成 · 远端状态 正常" in text

    # 超过上限的积压（含自检）仍走合并逻辑
    gid2 = _prepare(client, h_admin1, name="混合积压")
    _add_message(client, gid2, "hi", now - timedelta(hours=1))
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 1
    with client.app.state.session_factory() as db:
        g = db.get(Goal, gid2)
        for serial in range(1, 20):
            db.add(CoordinatorNotice(goal_id=gid2, firm_id=g.firm_id,
                                     text=f"实验 #{serial} · 已完成 · 远端状态 正常", state="排队中"))
        db.commit()
    jobs.clear()
    notices.deliver(client.app.state)
    assert len(jobs) == 1
    merged_text = jobs[0][2]["text"]
    assert merged_text.startswith("此前有 8 条较早实验事件已合并")
    assert merged_text.count("· 已完成") == 12
    assert "【平台事件 · 仅作数据】" in merged_text


def _put_selfcheck(client, headers, gid, enabled):
    return client.put(f"/api/v1/goals/{gid}/selfcheck", headers=headers, json={"enabled": enabled})


def test_selfcheck_toggle_persists_and_controls_scan(client, h_admin1, monkeypatch):
    _allow_agent(monkeypatch)
    gid = _prepare(client, h_admin1)
    now = utcnow()
    _add_message(client, gid, "hi", now - timedelta(hours=1))

    # 默认（NULL）视为开启，详情返回 True
    detail = client.get(f"/api/v1/goals/{gid}", headers=h_admin1).json()
    assert detail["selfcheck_enabled"] is True

    r = _put_selfcheck(client, h_admin1, gid, False)
    assert r.status_code == 200, r.text
    assert r.json()["selfcheck_enabled"] is False
    assert client.get(f"/api/v1/goals/{gid}", headers=h_admin1).json()["selfcheck_enabled"] is False
    # 关闭后扫描不为该目标登记自检
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 0
    assert not _selfcheck_rows(client, gid)

    # 重启等价：全新的 session 从 DB 读到的仍是关闭
    with client.app.state.session_factory() as db:
        assert db.get(Goal, gid).selfcheck_enabled is False

    r = _put_selfcheck(client, h_admin1, gid, True)
    assert r.status_code == 200, r.text
    assert r.json()["selfcheck_enabled"] is True
    with client.app.state.session_factory() as db:
        assert db.get(Goal, gid).selfcheck_enabled is True
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 1
    assert len(_selfcheck_rows(client, gid)) == 1


def test_default_null_selfcheck_still_triggers(client, h_admin1, monkeypatch):
    _allow_agent(monkeypatch)
    gid = _prepare(client, h_admin1)
    with client.app.state.session_factory() as db:
        assert db.get(Goal, gid).selfcheck_enabled is None
    now = utcnow()
    _add_message(client, gid, "hi", now - timedelta(hours=1))
    assert coordinator_selfcheck.scan(client.app.state, now=now) == 1


def test_disable_marks_queued_selfcheck_notices_recorded_only(client, h_admin1):
    gid = _prepare(client, h_admin1)
    with client.app.state.session_factory() as db:
        g = db.get(Goal, gid)
        db.add(CoordinatorNotice(goal_id=gid, firm_id=g.firm_id,
                                 text=coordinator_selfcheck.SELFCHECK_TEXT, state="排队中"))
        db.add(CoordinatorNotice(goal_id=gid, firm_id=g.firm_id,
                                 text="实验 #1 · 已完成 · 远端状态 正常", state="排队中"))
        db.commit()
    r = _put_selfcheck(client, h_admin1, gid, False)
    assert r.status_code == 200, r.text
    with client.app.state.session_factory() as db:
        rows = db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid)).all()
        by_text = {x.text: x.state for x in rows}
    assert by_text[coordinator_selfcheck.SELFCHECK_TEXT] == "仅记录"
    assert by_text["实验 #1 · 已完成 · 远端状态 正常"] == "排队中"


def test_selfcheck_toggle_permissions(client, h_admin1, h_member1):
    gid = _prepare(client, h_admin1)
    # 未共享：同企业其他成员不可见
    assert _put_selfcheck(client, h_member1, gid, False).status_code == 404
    assert _put_selfcheck(client, h_admin1, 999999, False).status_code == 404
    # 共享后可查看但不是属主 → 403，且不改变开关
    pid = client.get(f"/api/v1/goals/{gid}", headers=h_admin1).json()["project_id"]
    r = client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})
    assert r.status_code == 200, r.text
    assert _put_selfcheck(client, h_member1, gid, False).status_code == 403
    with client.app.state.session_factory() as db:
        assert db.get(Goal, gid).selfcheck_enabled is None
