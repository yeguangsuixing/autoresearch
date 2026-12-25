"""目标状态变化 / 战略与简报生成失败 / 对话异常接入用户通知的回归测试。

覆盖：暂停 / 恢复 / 终止各发一次且冷却去重、战略失败、简报失败、
三类对话异常（截断 / 上下文超限 / 工具轮次）各发一次并按目标去重，
以及通知写入异常不影响业务返回。
"""

from __future__ import annotations

import time

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models import ConversationDraft, Goal, User, UserNotification
from app.providers.llm import LLMError, empty_content_error
from app.services import agent as agent_svc
from app.services import chat_runtime, dialog_notices, sim, user_notifications
from app.services import goals as goal_svc
from app.services import research_director as rd
from tests.conftest import configure_agent, create_goal, create_project

OWNER_EMAIL = "admin1@test.local"
TOOL_ROUNDS_ERROR = "已达到工具调用轮次上限（8）；可在「个人 Agent 设置 → 高级调用参数 → 工具调用轮次上限」调整"
CONTEXT_ERROR = "上下文仍超出窗口：估算输入 9000 + 协议开销 200 + 输出预留 2000 > 窗口 8192。请调大上下文窗口、调小最大输出，或清理历史。"


@pytest.fixture(autouse=True)
def _isolate_goal_brief_jobs():
    """后台简报任务表是模块级状态，按用例清空避免 goal id 复用时串状态。"""
    with goal_svc._goal_brief_jobs_lock:
        goal_svc._goal_brief_jobs.clear()
    yield
    with goal_svc._goal_brief_jobs_lock:
        goal_svc._goal_brief_jobs.clear()


def _owner(db) -> User:
    return db.scalar(select(User).where(User.email == OWNER_EMAIL))


def _notes(app, kind: str | None = None) -> list[UserNotification]:
    with app.state.session_factory() as db:
        stmt = select(UserNotification).order_by(UserNotification.id)
        if kind:
            stmt = stmt.where(UserNotification.kind == kind)
        return list(db.scalars(stmt).all())


def _set_state(app, goal_id: int, state: str) -> None:
    with app.state.session_factory() as db:
        db.get(Goal, goal_id).state = state
        db.commit()


def _wait_brief(client, headers, goal_id: int, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    status: dict = {}
    while time.time() < deadline:
        status = client.get(f"/api/v1/goals/{goal_id}/brief/status", headers=headers).json()
        if not status["running"]:
            return status
        time.sleep(0.05)
    raise AssertionError(f"目标简报生成超时：{status}")


# ---------------- 1. 目标状态变化 ----------------
def test_goal_state_pause_resume_terminate_notify_and_dedupe(client, h_admin1, app):
    project = create_project(client, h_admin1, name="状态通知项目")
    goal = create_goal(client, h_admin1, project["id"], name="状态通知目标", concurrency=1)
    gid = goal["id"]

    # 暂停：warning + 目标链接 + 600s 去重键
    _set_state(app, gid, "研究中")
    with app.state.session_factory() as db:
        goal_svc.pause_goal(db, _owner(db), gid)
    rows = _notes(app, "goal_state")
    assert len(rows) == 1
    row = rows[0]
    assert row.title == "目标已暂停派发" and row.severity == "warning"
    assert row.link_path == f"/goals/{gid}"
    assert row.dedupe_key == f"goal_state:{gid}:已暂停"
    assert row.target_type == "goal" and row.target_id == gid
    assert "暂停" in row.body and "原因：" in row.body

    # 幂等：状态再变回研究中后再次暂停，同一状态 10 分钟内不重复
    _set_state(app, gid, "研究中")
    with app.state.session_factory() as db:
        goal_svc.pause_goal(db, _owner(db), gid)
    assert len(_notes(app, "goal_state")) == 1

    # 恢复：info
    with app.state.session_factory() as db:
        goal_svc.resume_goal(db, _owner(db), gid)
    rows = _notes(app, "goal_state")
    assert len(rows) == 2
    assert rows[1].title == "目标已恢复研究" and rows[1].severity == "info"
    assert rows[1].dedupe_key == f"goal_state:{gid}:研究中"

    # 恢复去重：再次从已暂停恢复，10 分钟内不重复
    _set_state(app, gid, "已暂停")
    with app.state.session_factory() as db:
        goal_svc.resume_goal(db, _owner(db), gid)
    assert len(_notes(app, "goal_state")) == 2

    # 终止：critical
    with app.state.session_factory() as db:
        goal_svc.terminate_goal(db, _owner(db), gid)
    rows = _notes(app, "goal_state")
    assert len(rows) == 3
    assert rows[2].title == "目标已终止" and rows[2].severity == "critical"
    assert rows[2].dedupe_key == f"goal_state:{gid}:已终止"
    with app.state.session_factory() as db:
        assert db.get(Goal, gid).state == "已终止"


def test_contract_auto_pause_also_writes_goal_state(client, h_admin1, app):
    """sim 的门禁自动暂停分支：暂停状态通知与契约原因通知同时写入。"""
    project = create_project(client, h_admin1, name="自动暂停通知项目")
    goal = create_goal(client, h_admin1, project["id"], name="自动暂停通知目标", concurrency=1)
    _set_state(app, goal["id"], "研究中")

    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        assert sim.pause_for_contract(db, g, "训练契约未通过（缺少 orbit_metrics.py）") is True
        db.commit()

    rows = _notes(app, "goal_state")
    assert len(rows) == 1
    assert rows[0].title == "目标已暂停派发" and rows[0].severity == "warning"
    assert "训练契约未通过" in rows[0].body
    # 契约原因通知仍保持原样
    assert len(_notes(app, "contract_blocked")) == 1


def test_intervention_pause_resume_notifies(client, h_admin1, app):
    """冻结全部槽位（干预中）同样视为暂停派发；全部解冻后补恢复通知。"""
    project = create_project(client, h_admin1, name="干预通知项目")
    goal = create_goal(client, h_admin1, project["id"], name="干预通知目标", concurrency=1)
    gid = goal["id"]
    _set_state(app, gid, "研究中")

    with app.state.session_factory() as db:
        goal_svc.freeze_slot(db, _owner(db), gid, 1, reason="检查数据分布")
    rows = _notes(app, "goal_state")
    assert len(rows) == 1
    assert rows[0].title == "目标已暂停派发" and rows[0].severity == "warning"
    assert rows[0].dedupe_key == f"goal_state:{gid}:干预中"
    assert "冻结" in rows[0].body and "检查数据分布" in rows[0].body

    with app.state.session_factory() as db:
        goal_svc.unfreeze_slot(db, _owner(db), gid, 1)
    rows = _notes(app, "goal_state")
    assert len(rows) == 2
    assert rows[1].title == "目标已恢复研究" and rows[1].severity == "info"
    assert rows[1].dedupe_key == f"goal_state:{gid}:研究中"


# ---------------- 2. 研究战略生成失败 ----------------
def test_strategy_failure_notifies_once(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1, model="director-model")
    project = create_project(client, h_admin1, name="战略失败通知项目")
    goal = create_goal(client, h_admin1, project["id"], name="战略失败通知目标", concurrency=1)

    def boom(*args, **kwargs):
        raise LLMError("战略模型超时：upstream 504")

    monkeypatch.setattr(rd.agent, "_call_json", boom)
    with app.state.session_factory() as db:
        with pytest.raises(HTTPException) as excinfo:
            rd.generate_strategy(
                db, _owner(db), project["id"], app.state.settings, goal_id=goal["id"],
            )
        assert excinfo.value.status_code == 502

    rows = _notes(app, "strategy_failed")
    assert len(rows) == 1
    row = rows[0]
    assert row.title == "研究战略生成失败" and row.severity == "warning"
    assert "战略模型超时" in row.body and "重试" in row.body
    assert row.link_path == f"/projects/{project['id']}"
    assert row.dedupe_key == f"strategy_failed:{project['id']}"
    assert row.target_type == "project" and row.target_id == project["id"]

    # 一小时内再次失败：冷却合并，不重复刷通知
    with app.state.session_factory() as db:
        with pytest.raises(HTTPException):
            rd.generate_strategy(
                db, _owner(db), project["id"], app.state.settings, goal_id=goal["id"],
            )
    assert len(_notes(app, "strategy_failed")) == 1


# ---------------- 3. 目标简报生成失败 ----------------
def test_brief_failure_notifies_once(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="简报失败通知项目")

    def boom(db, user, ctx, *, settings, transport=None):
        raise LLMError("简报模型失败：context length exceeded")

    monkeypatch.setattr(agent_svc, "generate_goal_brief", boom)
    app.state.settings.llm_agents_enabled = True
    try:
        goal = create_goal(client, h_admin1, project["id"], name="简报失败通知目标", concurrency=1)
        status = _wait_brief(client, h_admin1, goal["id"])
        assert status["error"], status

        rows = _notes(app, "brief_failed")
        assert len(rows) == 1
        row = rows[0]
        assert row.title == "目标简报生成失败" and row.severity == "warning"
        assert "简报模型失败" in row.body and "重试" in row.body
        assert row.link_path == f"/goals/{goal['id']}"
        assert row.dedupe_key == f"brief_failed:{goal['id']}"

        # 手动重试仍失败：一小时内冷却合并
        r = client.post(f"/api/v1/goals/{goal['id']}/brief/generate", headers=h_admin1)
        assert r.status_code == 200, r.text
        assert _wait_brief(client, h_admin1, goal["id"])["error"]
        assert len(_notes(app, "brief_failed")) == 1
    finally:
        app.state.settings.llm_agents_enabled = False


# ---------------- 4. 对话异常 ----------------
def test_dialog_error_classification():
    assert dialog_notices.classify_dialog_error(empty_content_error("length").message) == dialog_notices.KIND_TRUNCATED
    assert dialog_notices.classify_dialog_error("输出被截断（finish_reason=length）") == dialog_notices.KIND_TRUNCATED
    assert dialog_notices.classify_dialog_error(CONTEXT_ERROR) == dialog_notices.KIND_CONTEXT_LIMIT
    assert (
        dialog_notices.classify_dialog_error("Error code: 400 - maximum context length is 8192 tokens")
        == dialog_notices.KIND_CONTEXT_LIMIT
    )
    assert dialog_notices.classify_dialog_error(TOOL_ROUNDS_ERROR) == dialog_notices.KIND_TOOL_ROUNDS
    assert dialog_notices.classify_dialog_error("协调者模型超时") is None
    assert dialog_notices.classify_dialog_error("") is None


def test_dialog_errors_notify_once_per_target(client, h_admin1, app):
    project = create_project(client, h_admin1, name="对话异常通知项目")
    goal = create_goal(client, h_admin1, project["id"], name="对话异常通知目标", concurrency=1)
    gid = goal["id"]
    cases = [
        (dialog_notices.KIND_TRUNCATED, empty_content_error("length").message, "回复被截断"),
        (dialog_notices.KIND_CONTEXT_LIMIT, CONTEXT_ERROR, "上下文超限"),
        (dialog_notices.KIND_TOOL_ROUNDS, TOOL_ROUNDS_ERROR, "工具轮次达到上限"),
    ]
    for kind, text, title in cases:
        ev = {"type": "error", "error": text}
        chat_runtime._note_turn_event(app.state, "coordinator", ev, goal_id=gid)
        rows = _notes(app, kind)
        assert len(rows) == 1
        row = rows[0]
        assert row.title.startswith(title) and row.severity == "warning"
        assert row.link_path == f"/goals/{gid}"
        assert row.dedupe_key == f"{kind}:goal:{gid}"
        assert row.target_type == "goal" and row.target_id == gid
        # 30 分钟冷却：同一目标再次触发不重复
        chat_runtime._note_turn_event(app.state, "coordinator", ev, goal_id=gid)
        assert len(_notes(app, kind)) == 1

    # done 事件的 truncated 标记（finish_reason=length 且有输出）同样触发截断通知
    chat_runtime._note_turn_event(
        app.state, "coordinator", {"type": "done", "truncated": True}, goal_id=gid,
    )
    assert len(_notes(app, dialog_notices.KIND_TRUNCATED)) == 1

    # 专家链路：按项目去重并链接项目页
    chat_runtime._note_turn_event(
        app.state, "director", {"type": "error", "error": TOOL_ROUNDS_ERROR}, project_id=project["id"],
    )
    rows = _notes(app, dialog_notices.KIND_TOOL_ROUNDS)
    assert len(rows) == 2
    assert rows[1].link_path == f"/projects/{project['id']}"
    assert rows[1].dedupe_key == f"{dialog_notices.KIND_TOOL_ROUNDS}:project:{project['id']}"

    # 普通报错不刷通知
    chat_runtime._note_turn_event(
        app.state, "coordinator", {"type": "error", "error": "协调者模型超时"}, goal_id=gid,
    )
    assert len(_notes(app)) == 4


def test_draft_dialog_error_notifies_draft_owner(client, h_admin1, app):
    with app.state.session_factory() as db:
        owner = _owner(db)
        draft = ConversationDraft(
            firm_id=owner.firm_id, user_id=owner.id, kind="new",
            values=[], rows=[], tests=[], messages=[], status="draft",
        )
        db.add(draft)
        db.commit()
        draft_id = draft.id

    chat_runtime._note_turn_event(
        app.state, "draft", {"type": "error", "error": CONTEXT_ERROR}, draft_id=draft_id,
    )
    rows = _notes(app, dialog_notices.KIND_CONTEXT_LIMIT)
    assert len(rows) == 1
    row = rows[0]
    assert row.target_type == "chat" and row.target_id is None
    assert row.link_path == ""
    assert row.dedupe_key == f"{dialog_notices.KIND_CONTEXT_LIMIT}:user:{_owner_id(app)}"


def _owner_id(app) -> int:
    with app.state.session_factory() as db:
        return _owner(db).id


# ---------------- 5. 通知异常不影响业务 ----------------
def test_notification_failure_does_not_break_goal_state(client, h_admin1, app, monkeypatch):
    project = create_project(client, h_admin1, name="通知异常项目")
    goal = create_goal(client, h_admin1, project["id"], name="通知异常目标", concurrency=1)
    gid = goal["id"]
    _set_state(app, gid, "研究中")

    def boom(*args, **kwargs):
        raise RuntimeError("notification backend down")

    monkeypatch.setattr(user_notifications, "emit_to_goal", boom)
    with app.state.session_factory() as db:
        goal_svc.pause_goal(db, _owner(db), gid)
    with app.state.session_factory() as db:
        assert db.get(Goal, gid).state == "已暂停"
    assert _notes(app, "goal_state") == []

    # 对话异常通知失败同样不抛出
    chat_runtime._note_turn_event(
        app.state, "coordinator", {"type": "error", "error": TOOL_ROUNDS_ERROR}, goal_id=gid,
    )
    assert _notes(app) == []
