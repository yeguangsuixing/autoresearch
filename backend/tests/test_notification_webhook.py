"""可选 Webhook 外发：关闭不发送、严重度过滤、payload、失败不影响、进程内去重。"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.models import User
from app.services import notification_webhook as hook
from app.services import user_notifications

PAYLOAD_KEYS = {"id", "kind", "severity", "title", "body", "link_path", "created_at", "user_id"}


class _Response:
    def read(self):
        return b"{}"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _settings(url="http://hook.local/notify", minimum="critical"):
    return Settings(
        database_url="sqlite://",
        notify_webhook_url=url,
        notify_webhook_min_severity=minimum,
    )


@pytest.fixture(autouse=True)


def _reset_hook(monkeypatch):
    hook.reset_state()
    monkeypatch.setattr(hook, "_settings_override", None)
    yield
    hook.reset_state()


def _capture(monkeypatch):
    calls = []

    def fake(request, timeout=None):
        calls.append((request, timeout))
        return _Response()

    monkeypatch.setattr(hook.urllib.request, "urlopen", fake)
    return calls


def _fail(monkeypatch):
    def boom(request, timeout=None):
        raise OSError("connection refused")

    monkeypatch.setattr(hook.urllib.request, "urlopen", boom)


def _emit(app, *, severity="critical", **kwargs):
    with app.state.session_factory() as db:
        user = db.scalar(select(User).where(User.email == "member1@test.local"))
        kwargs.setdefault("kind", "dispatch_failed")
        kwargs.setdefault("title", "派发失败")
        nid = user_notifications.emit(
            db, firm_id=user.firm_id, user_id=user.id, severity=severity, **kwargs
        )
        db.commit()
        return nid


def test_disabled_url_sends_nothing_and_does_not_enqueue(app, monkeypatch):
    calls = _capture(monkeypatch)
    nid = _emit(app, severity="critical")
    assert hook.dispatch_pending(session_factory=app.state.session_factory) == 0
    assert calls == []
    assert hook.enqueue(nid, severity="critical") is False
    assert list(hook._pending) == []


def test_emit_enqueues_only_when_configured(app, monkeypatch):
    _emit(app, severity="critical")
    assert list(hook._pending) == []

    monkeypatch.setattr(hook, "_settings_override", _settings())
    nid = _emit(app, severity="critical")
    assert list(hook._pending) == [nid]
    # 告警级别不足的不入队
    _emit(app, severity="warning")
    assert list(hook._pending) == [nid]


def test_only_notifications_at_or_above_min_severity(app, monkeypatch):
    monkeypatch.setattr(hook, "_settings_override", _settings(minimum="critical"))
    crit = _emit(app, severity="critical", title="磁盘不足", body="剩余 3%", link_path="/ops")
    _emit(app, severity="warning", title="环境告警")
    _emit(app, severity="info", title="普通提示")
    calls = _capture(monkeypatch)

    assert hook.dispatch_pending(session_factory=app.state.session_factory) == 1
    assert len(calls) == 1
    request, timeout = calls[0]
    assert timeout == 5.0
    assert request.get_method() == "POST"
    payload = json.loads(request.data.decode("utf-8"))
    assert set(payload) == PAYLOAD_KEYS
    assert payload["id"] == crit
    assert payload["kind"] == "dispatch_failed"
    assert payload["severity"] == "critical"
    assert payload["title"] == "磁盘不足"
    assert payload["body"] == "剩余 3%"
    assert payload["link_path"] == "/ops"
    assert isinstance(payload["user_id"], int)
    assert payload["created_at"]


def test_warning_threshold_includes_warning(app, monkeypatch):
    monkeypatch.setattr(hook, "_settings_override", _settings(minimum="warning"))
    crit = _emit(app, severity="critical")
    warn = _emit(app, severity="warning")
    _emit(app, severity="info")
    calls = _capture(monkeypatch)

    assert hook.dispatch_pending(session_factory=app.state.session_factory) == 2
    sent = {json.loads(request.data.decode("utf-8"))["id"] for request, _ in calls}
    assert sent == {crit, warn}


def test_request_failure_is_swallowed_and_retried(app, monkeypatch):
    monkeypatch.setattr(hook, "_settings_override", _settings())
    nid = _emit(app, severity="critical")
    _fail(monkeypatch)

    # 失败不抛异常，也不记为已发送
    assert hook.dispatch_pending(session_factory=app.state.session_factory) == 0

    calls = _capture(monkeypatch)
    assert hook.dispatch_pending(session_factory=app.state.session_factory) == 1
    assert [json.loads(request.data.decode("utf-8"))["id"] for request, _ in calls] == [nid]


def test_duplicate_dispatch_does_not_resend_in_process(app, monkeypatch):
    monkeypatch.setattr(hook, "_settings_override", _settings())
    _emit(app, severity="critical")
    calls = _capture(monkeypatch)

    assert hook.dispatch_pending(session_factory=app.state.session_factory) == 1
    assert hook.dispatch_pending(session_factory=app.state.session_factory) == 0
    assert len(calls) == 1
