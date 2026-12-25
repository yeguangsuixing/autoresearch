"""协调者提问超时自动继续：超过设定时间无人回答时，清空待答并登记「提问超时」通知。"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.db.base import local_str, utcnow
from app.models import CoordinatorNotice, Goal
from app.services import ask_timeout
from tests.conftest import configure_agent, create_goal, create_project

PENDING = {
    "questions": [{"id": "q1", "question": "是否继续派发第 10 个实验？", "options": []}],
    "purpose": "确认下一步",
}


def _setup(client, app, headers, *, minutes=None):
    p = create_project(client, headers, name="超时项目")
    g = create_goal(client, headers, p["id"], name="超时目标")
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.pending_question = {**PENDING, "created_at": local_str(utcnow() - timedelta(minutes=15))}
        goal.ask_timeout_minutes = minutes
        db.commit()
    return g["id"]


def _notices(app, gid):
    with app.state.session_factory() as db:
        return list(db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid)).all())


def test_ask_timeout_auto_continue(client, app, h_admin1, monkeypatch):
    gid = _setup(client, app, h_admin1, minutes=600)  # 调大避免后台扫描抢先处理
    configure_agent(client, h_admin1)
    monkeypatch.setattr(app.state.settings, "llm_agents_enabled", True)
    # 默认 10 分钟：15 分钟前的提问在默认口径下已超时
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        assert ask_timeout.effective_minutes(goal) == 600
        goal.ask_timeout_minutes = None
        db.commit()
        assert ask_timeout.effective_minutes(goal) == ask_timeout.ASK_TIMEOUT_DEFAULT_MINUTES

    # 未到时间：不处理
    assert ask_timeout.scan(app.state, now=utcnow() - timedelta(minutes=10)) == 0  # 已等待 5 分钟 < 10 分钟
    with app.state.session_factory() as db:
        assert db.get(Goal, gid).pending_question is not None

    handled = ask_timeout.scan(app.state)
    assert handled == 1
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        assert goal.pending_question is None
    notices = _notices(app, gid)
    assert len(notices) == 1
    text = notices[0].text
    assert text.startswith(ask_timeout.ASK_TIMEOUT_PREFIX)
    assert "提问超时" in text and "分钟" in text
    assert "是否继续派发第 10 个实验？" in text
    assert "按你自己的判断" in text and "自助安排" in text and "继续推进" in text

    # 已清空待答：再次扫描不重复登记
    assert ask_timeout.scan(app.state) == 0
    assert len(_notices(app, gid)) == 1


def test_ask_timeout_disabled_and_not_yet_due(client, app, h_admin1, monkeypatch):
    gid = _setup(client, app, h_admin1, minutes=0)
    configure_agent(client, h_admin1)
    monkeypatch.setattr(app.state.settings, "llm_agents_enabled", True)
    assert ask_timeout.scan(app.state, now=utcnow() + timedelta(hours=2)) == 0
    with app.state.session_factory() as db:
        assert db.get(Goal, gid).pending_question is not None
    assert _notices(app, gid) == []

    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.ask_timeout_minutes = 30
        goal.pending_question = {**PENDING, "created_at": local_str(utcnow() - timedelta(minutes=5))}
        db.commit()
    assert ask_timeout.scan(app.state) == 0


def test_set_ask_timeout_api(client, app, h_admin1):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="设置超时项目")
    g = create_goal(client, h_admin1, p["id"], name="设置超时目标")
    gid = g["id"]
    assert client.get(f"/api/v1/goals/{gid}", headers=h_admin1).json()["ask_timeout_minutes"] == 10

    r = client.put(f"/api/v1/goals/{gid}/ask-timeout", headers=h_admin1, json={"minutes": 25})
    assert r.status_code == 200, r.text
    assert r.json()["ask_timeout_minutes"] == 25

    r = client.put(f"/api/v1/goals/{gid}/ask-timeout", headers=h_admin1, json={"minutes": 0})
    assert r.status_code == 200 and r.json()["ask_timeout_minutes"] == 0

    r = client.put(f"/api/v1/goals/{gid}/ask-timeout", headers=h_admin1, json={"minutes": None})
    assert r.status_code == 200 and r.json()["ask_timeout_minutes"] == 10

    # 超时 Prompt 预览：不传 minutes 用当前生效值，0 表示关闭不发送
    prev = client.get(f"/api/v1/goals/{gid}/ask-timeout/preview", headers=h_admin1).json()
    assert prev["minutes"] == 10 and prev["enabled"] is True
    assert prev["text"].startswith(ask_timeout.ASK_TIMEOUT_PREFIX)
    assert "等待约 10 分钟" in prev["text"] and "按你自己的判断" in prev["text"]
    assert "是否继续派发第 10 个实验？" in prev["text"]
    prev30 = client.get(f"/api/v1/goals/{gid}/ask-timeout/preview?minutes=30", headers=h_admin1).json()
    assert prev30["minutes"] == 30 and "等待约 30 分钟" in prev30["text"]
    off = client.get(f"/api/v1/goals/{gid}/ask-timeout/preview?minutes=0", headers=h_admin1).json()
    assert off == {"minutes": 0, "enabled": False, "text": ""}

    assert client.put(f"/api/v1/goals/{gid}/ask-timeout", headers=h_admin1, json={"minutes": -1}).status_code == 422
    assert client.put(f"/api/v1/goals/{gid}/ask-timeout", headers=h_admin1, json={"minutes": 99999}).status_code == 422
