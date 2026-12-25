"""实时推送：通知提交后广播 notification 事件；提问事件广播 chat.question 给桌面端/前端。"""

from __future__ import annotations

from app.core.events import bus
from app.models import ConversationDraft, User
from app.services import chat_runtime
from app.services import user_notifications as notify_svc


def _member(app):
    with app.state.session_factory() as db:
        user = db.query(User).filter(User.email == "member1@test.local").one()
        return user.firm_id, user.id


def _capture(monkeypatch):
    events = []
    monkeypatch.setattr(bus, "publish", lambda firm_id, event: events.append((firm_id, event)))
    return events


def test_notification_emit_publishes_after_commit(app, monkeypatch):
    firm_id, user_id = _member(app)
    events = _capture(monkeypatch)
    with app.state.session_factory() as wdb:
        nid = notify_svc.emit(wdb, firm_id=firm_id, user_id=user_id, kind="question",
                              title="提问", body="请回答", severity="warning",
                              target_type="goal", target_id=7, link_path="/goals/7")
        # 未提交前不广播
        assert events == []
        wdb.commit()
    assert len(events) == 1
    ev_firm, ev = events[0]
    assert ev_firm == firm_id
    assert ev["type"] == "notification"
    assert ev["id"] == nid and ev["severity"] == "warning"
    assert ev["link_path"] == "/goals/7" and ev["title"] == "提问"


def test_notification_emit_rollback_does_not_publish(app, monkeypatch):
    firm_id, user_id = _member(app)
    events = _capture(monkeypatch)
    with app.state.session_factory() as wdb:
        notify_svc.emit(wdb, firm_id=firm_id, user_id=user_id, kind="system", title="回滚")
        wdb.rollback()
    assert events == []


def test_question_event_publishes_chat_question(app, monkeypatch):
    firm_id, user_id = _member(app)
    with app.state.session_factory() as db:
        draft = ConversationDraft(firm_id=firm_id, user_id=user_id, kind="new", values=[])
        db.add(draft)
        db.commit()
        draft_id = draft.id
    events = _capture(monkeypatch)
    chat_runtime._note_turn_event(app.state, "draft", {"type": "question", "questions": [{"question": "Q?"}]},
                                  draft_id=draft_id)
    assert len(events) == 1
    ev_firm, ev = events[0]
    assert ev_firm == firm_id
    assert ev["type"] == "chat.question"
    assert ev["draft_id"] == draft_id
    assert ev["questions"] == 1
