"""接入文档页：Webhook 状态与测试接口。

覆盖：状态脱敏、未配置 / 已配置的测试发送、失败摘要不回滚站内通知、企业管理员权限。
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.models import UserNotification
from app.services import notification_webhook as hook

HOOK_URL = "https://hooks.example.com:8443/notify?token=SECRET"
STATUS = "/api/v1/notify-webhook/status"
TEST = "/api/v1/notify-webhook/test"


class _Response:
    def read(self):
        return b"{}"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def _reset_webhook():
    hook.reset_state()
    yield
    hook.reset_state()


def _configure(app, url=HOOK_URL, minimum="critical"):
    app.state.settings.notify_webhook_url = url
    app.state.settings.notify_webhook_min_severity = minimum


def _capture(monkeypatch):
    calls = []

    def fake(request, timeout=None):
        calls.append((request, timeout))
        return _Response()

    monkeypatch.setattr(hook.urllib.request, "urlopen", fake)
    return calls


def _webhook_test_rows(app, user_id):
    with app.state.session_factory() as db:
        return db.scalars(
            select(UserNotification).where(
                UserNotification.user_id == user_id,
                UserNotification.kind == "webhook_test",
            )
        ).all()


def _user_id(app, email):
    with app.state.session_factory() as db:
        from app.models import User

        return db.scalar(select(User.id).where(User.email == email))


def test_status_requires_login(client):
    assert client.get(STATUS).status_code == 401


def test_status_disabled_when_url_empty(client, app, h_member1):
    r = client.get(STATUS, headers=h_member1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["enabled"] is False
    assert body["url_host"] == ""
    assert body["min_severity"] == "critical"
    assert body["transport"] == "urllib"
    assert body["last_sent_at"] is None


def test_status_masks_path_query_and_token(client, app, h_member1):
    _configure(app, url="https://user:TOKEN@hooks.example.com:8443/notify?token=SECRET", minimum="warning")
    r = client.get(STATUS, headers=h_member1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["enabled"] is True
    assert body["url_host"] == "hooks.example.com:8443"
    assert body["min_severity"] == "warning"
    assert "TOKEN" not in r.text and "SECRET" not in r.text
    assert "/notify" not in body["url_host"]


def test_test_endpoint_disabled_but_still_writes_notification(client, app, h_admin1):
    r = client.post(TEST, headers=h_admin1)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "ok": False,
        "enabled": False,
        "sent": 0,
        "error": "未配置 ORBIT_NOTIFY_WEBHOOK_URL",
    }
    rows = _webhook_test_rows(app, _user_id(app, "admin1@test.local"))
    assert len(rows) == 1
    assert rows[0].severity == "critical"
    assert rows[0].title == "Webhook 测试通知"
    assert "admin1@test.local" in rows[0].body
    assert rows[0].link_path == ""

    listed = client.get("/api/v1/notifications", headers=h_admin1).json()["items"]
    assert any(item["kind"] == "webhook_test" for item in listed)


def test_test_endpoint_sends_and_updates_last_sent_at(client, app, h_admin1, monkeypatch):
    _configure(app)
    calls = _capture(monkeypatch)

    r = client.post(TEST, headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == {"ok": True, "enabled": True, "sent": 1, "error": ""}
    assert len(calls) == 1
    payload = json.loads(calls[0][0].data.decode("utf-8"))
    assert payload["kind"] == "webhook_test"
    assert payload["title"] == "Webhook 测试通知"
    assert calls[0][0].get_method() == "POST"

    status = client.get(STATUS, headers=h_admin1).json()
    assert status["last_sent_at"] is not None
    assert status["last_sent_at"].startswith("20")
    assert hook.last_sent_at() is not None


def test_test_endpoint_returns_summary_when_request_fails(client, app, h_admin1, monkeypatch):
    _configure(app)

    def boom(request, timeout=None):
        raise OSError("connection refused")

    monkeypatch.setattr(hook.urllib.request, "urlopen", boom)

    r = client.post(TEST, headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False
    assert body["enabled"] is True
    assert body["sent"] == 0
    assert body["error"]
    assert hook.last_sent_at() is None
    # 外发失败不回滚站内通知
    assert len(_webhook_test_rows(app, _user_id(app, "admin1@test.local"))) == 1


def test_test_endpoint_summarizes_dispatch_exception(client, app, h_admin1, monkeypatch):
    _configure(app)

    def boom(**kwargs):
        raise RuntimeError("upstream unavailable")

    monkeypatch.setattr(hook, "dispatch_pending", boom)

    r = client.post(TEST, headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False
    assert body["enabled"] is True
    assert body["sent"] == 0
    assert "upstream unavailable" in body["error"]


def test_test_endpoint_requires_firm_admin(client, h_member1, h_platform):
    assert client.post(TEST, headers=h_member1).status_code == 403
    assert client.post(TEST, headers=h_platform).status_code == 403


def test_status_is_visible_to_regular_members(client, app, h_member1):
    _configure(app)
    r = client.get(STATUS, headers=h_member1)
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is True
