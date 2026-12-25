"""用户通知中心基础设施：emit/列表/未读数/已读/忽略、去重冷却、越权与租户隔离、DTO 时间格式。"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from app.db.base import utcnow
from app.models import Goal, Project, User, UserNotification
from app.services import user_notifications as notify_svc

URL = "/api/v1/notifications"
TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
DTO_KEYS = {
    "id", "kind", "severity", "title", "body", "target_type",
    "target_id", "link_path", "state", "created_at", "read_at",
}


def _user(app, email: str) -> User:
    with app.state.session_factory() as db:
        return db.query(User).filter(User.email == email).one()


def _emit(app, email: str = "member1@test.local", **kwargs) -> int | None:
    with app.state.session_factory() as db:
        user = db.query(User).filter(User.email == email).one()
        kwargs.setdefault("kind", "experiment_failed")
        kwargs.setdefault("title", "实验失败")
        nid = notify_svc.emit(db, firm_id=user.firm_id, user_id=user.id, **kwargs)
        db.commit()
        return nid


def _count(app, **filters) -> int:
    with app.state.session_factory() as db:
        return db.query(UserNotification).filter_by(**filters).count()


def test_emit_list_unread_read_dismiss(app, client, h_member1):
    first = _emit(
        app,
        kind="question",
        title="需要确认评估口径",
        body="请选择测试集",
        severity="warning",
        target_type="goal",
        target_id=7,
        link_path="/goals/7",
    )
    second = _emit(app, kind="dispatch_failed", title="派发失败", severity="critical")
    assert first and second and second > first

    r = client.get(URL, headers=h_member1)
    assert r.status_code == 200
    data = r.json()
    assert data["unread"] == 2
    assert [item["id"] for item in data["items"]] == [second, first]
    top = data["items"][0]
    assert set(top) == DTO_KEYS
    assert top["state"] == "unread" and top["read_at"] is None
    assert top["severity"] == "critical" and top["target_type"] == "system"
    assert TIME_RE.match(top["created_at"]), top["created_at"]
    older = data["items"][1]
    assert older["severity"] == "warning"
    assert older["target_type"] == "goal" and older["target_id"] == 7
    assert older["link_path"] == "/goals/7"
    assert older["body"] == "请选择测试集"

    r = client.post(URL + "/read", headers=h_member1, json={"ids": [first]})
    assert r.status_code == 200 and r.json() == {"updated": 1}
    assert client.get(URL + "/unread-count", headers=h_member1).json() == {"unread": 1}
    read_item = client.get(URL, headers=h_member1).json()["items"][1]
    assert read_item["state"] == "read"
    assert TIME_RE.match(read_item["read_at"]), read_item["read_at"]

    r = client.post(f"{URL}/{second}/dismiss", headers=h_member1)
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert client.get(URL + "/unread-count", headers=h_member1).json() == {"unread": 0}
    dismissed = client.get(URL, headers=h_member1).json()["items"][0]
    assert dismissed["state"] == "dismissed"

    # 已读的通知再次标记不算更新
    r = client.post(URL + "/read", headers=h_member1, json={"ids": [first]})
    assert r.json() == {"updated": 0}


def test_dedupe_cooldown_window(app, client, h_member1):
    nid = _emit(app, dedupe_key="dispatch:1", title="首次通知")
    assert nid is not None
    assert _emit(app, dedupe_key="dispatch:1", title="冷却内重复") is None
    assert _count(app, dedupe_key="dispatch:1") == 1

    with app.state.session_factory() as db:
        row = db.get(UserNotification, nid)
        row.created_at = utcnow() - timedelta(hours=2)
        db.commit()

    later = _emit(app, dedupe_key="dispatch:1", title="冷却外通知", cooldown_seconds=3600)
    assert later is not None and later != nid
    assert _count(app, dedupe_key="dispatch:1") == 2

    # 已忽略的旧通知不再阻止同 key 再次提醒
    with app.state.session_factory() as db:
        db.get(UserNotification, later).state = "dismissed"
        db.commit()
    again = _emit(app, dedupe_key="dispatch:1", title="忽略后再次提醒")
    assert again is not None

    # cooldown_seconds=0 视为不去重
    zero_a = _emit(app, dedupe_key="zero", title="A", cooldown_seconds=0)
    zero_b = _emit(app, dedupe_key="zero", title="B", cooldown_seconds=0)
    assert zero_a and zero_b and zero_a != zero_b


def test_cannot_read_or_dismiss_others_notifications(app, client, h_member1, h_admin1):
    mine = _emit(app, email="member1@test.local")
    assert mine is not None

    r = client.post(URL + "/read", headers=h_admin1, json={"ids": [mine]})
    assert r.json() == {"updated": 0}
    r = client.post(f"{URL}/{mine}/dismiss", headers=h_admin1)
    assert r.json() == {"ok": False}

    with app.state.session_factory() as db:
        assert db.get(UserNotification, mine).state == "unread"
    assert client.get(URL, headers=h_member1).json()["unread"] == 1


def test_tenant_isolation(app, client, h_member1, h_admin2):
    nid = _emit(app, email="admin2@test.local", title="云川专属通知")
    assert nid is not None

    other = client.get(URL, headers=h_member1).json()
    assert other == {"items": [], "unread": 0}
    assert client.get(URL + "/unread-count", headers=h_member1).json() == {"unread": 0}

    own = client.get(URL, headers=h_admin2).json()
    assert own["unread"] == 1
    assert [item["id"] for item in own["items"]] == [nid]


def test_pagination_unread_only_and_mark_all(app, client, h_member1):
    ids = [_emit(app, kind=f"custom_{i}", title=f"通知 {i}") for i in range(3)]
    assert all(ids)

    page = client.get(URL, headers=h_member1, params={"limit": 2}).json()
    assert [item["id"] for item in page["items"]] == [ids[2], ids[1]]
    assert page["unread"] == 3

    older = client.get(URL, headers=h_member1, params={"before_id": ids[1], "limit": 10}).json()
    assert [item["id"] for item in older["items"]] == [ids[0]]

    r = client.post(URL + "/read", headers=h_member1, json={"all": True})
    assert r.json() == {"updated": 3}
    unread = client.get(URL, headers=h_member1, params={"unread_only": True}).json()
    assert unread == {"items": [], "unread": 0}
    assert len(client.get(URL, headers=h_member1).json()["items"]) == 3


def test_emit_to_project_and_goal(app, client, h_member1):
    with app.state.session_factory() as db:
        user = db.query(User).filter(User.email == "member1@test.local").one()
        project = Project(firm_id=user.firm_id, owner_id=user.id, name="项目甲")
        db.add(project)
        db.flush()
        goal = Goal(firm_id=user.firm_id, project_id=project.id, name="目标甲")
        db.add(goal)
        db.flush()
        project_id, goal_id = project.id, goal.id
        pid = notify_svc.emit_to_project(db, project, kind="project_event", title="项目通知")
        gid = notify_svc.emit_to_goal(db, goal, kind="goal_event", title="目标通知", dedupe_key="goal:1")
        db.commit()

    assert pid and gid
    items = {item["id"]: item for item in client.get(URL, headers=h_member1).json()["items"]}
    assert items[pid]["target_type"] == "project" and items[pid]["target_id"] == project_id
    assert items[gid]["target_type"] == "goal" and items[gid]["target_id"] == goal_id


def test_dto_created_at_is_local_time_string(app):
    with app.state.session_factory() as db:
        user = db.query(User).filter(User.email == "member1@test.local").one()
        nid = notify_svc.emit(db, firm_id=user.firm_id, user_id=user.id, kind="system", title="时间格式")
        db.get(UserNotification, nid).created_at = datetime(2026, 12, 23, 2, 3, 19)
        db.commit()
        dto = notify_svc.list_for_user(db, user)[0]
    assert dto["created_at"] == "2026-12-23 10:03:19"
    assert dto["read_at"] is None
