"""第二批账号管理：用户删除/数据转移、用户活跃统计、审计分页过滤。"""

from __future__ import annotations

from app.models import Project, User
from tests.conftest import create_project


def _create_user(client, headers, email, *, name="新成员", password="Abc12345", **kw):
    payload = {"name": name, "email": email, "password": password, **kw}
    r = client.post("/api/v1/admin/users", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return r.json()


def _login_headers(client, email, password="Abc12345"):
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def test_delete_user_without_business_data(client, h_admin1):
    # 企业管理员创建成员（无业务数据）→ 可直接删除
    u = _create_user(client, h_admin1, "temp1@test.local")
    r = client.delete(f"/api/v1/admin/users/{u['id']}", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert r.json()["deleted"] is True
    # 该账号已无法登录
    assert client.post("/api/v1/auth/login", json={"email": "temp1@test.local", "password": "Abc12345"}).status_code == 401
    # 再删一次 404
    assert client.delete(f"/api/v1/admin/users/{u['id']}", headers=h_admin1).status_code == 404


def test_delete_user_with_projects_requires_receiver(client, h_admin1, app):
    # 成员创建项目后：不传接收人删除 → 409；传接收人 → 项目归属转移
    u = _create_user(client, h_admin1, "owner1@test.local", password="Abc12345")
    h_u = _login_headers(client, "owner1@test.local")
    proj = create_project(client, h_u, name="成员项目")
    pid = proj["id"]
    with app.state.session_factory() as db:
        assert db.get(Project, pid).owner_id == u["id"]

    # 不传接收人且名下有项目 → 409
    r = client.delete(f"/api/v1/admin/users/{u['id']}", headers=h_admin1)
    assert r.status_code == 409
    assert "接收人" in r.json()["detail"]

    # 接收人必须同企业
    r = client.delete(f"/api/v1/admin/users/{u['id']}?receiver_id=3", headers=h_admin1)
    assert r.status_code in (403, 422)  # 3 是其他企业管理员（不在本企业可管理范围）

    # 指定本企业 admin 为接收人 → 项目转给 admin1
    r = client.delete(f"/api/v1/admin/users/{u['id']}?receiver_id=1", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["deleted"] is True
    assert data["reassigned"].get("projects", 0) >= 1
    with app.state.session_factory() as db:
        assert db.get(Project, pid).owner_id == 1
        assert db.get(User, u["id"]) is None

    # 不能删除自己、不能删除平台管理员
    assert client.delete("/api/v1/admin/users/1", headers=h_admin1).status_code == 422
    assert client.delete("/api/v1/admin/users/4", headers=h_admin1).status_code == 403  # 平台管理员不在本企业管理范围


def test_delete_user_rejects_bad_receiver(client, h_admin1, app):
    u = _create_user(client, h_admin1, "owner2@test.local", password="Abc12345")
    h_u = _login_headers(client, "owner2@test.local")
    create_project(client, h_u, name="成员项目2")
    # receiver 不存在 / 是自己 → 422
    assert client.delete(f"/api/v1/admin/users/{u['id']}?receiver_id=999", headers=h_admin1).status_code == 422
    assert client.delete(f"/api/v1/admin/users/{u['id']}?receiver_id={u['id']}", headers=h_admin1).status_code == 422
    # 普通成员不能删除用户
    assert client.delete(f"/api/v1/admin/users/{u['id']}", headers=h_u).status_code == 403


def test_list_users_includes_activity_fields(client, h_admin1, h_member1):
    r = client.get("/api/v1/admin/users", headers=h_admin1)
    assert r.status_code == 200, r.text
    users = r.json()["users"]
    by_email = {u["email"]: u for u in users}
    me = by_email["member1@test.local"]
    # 新字段存在
    for key in ("must_change_password", "locked", "locked_until", "failed_login_count", "last_login_at"):
        assert key in me, key
    # 登录过的成员 last_login_at 非空
    assert me["last_login_at"], me


def test_audit_pagination_and_filters(client, h_admin1, h_member1):
    # 生成一些审计事件：重置密码 + 修改资料
    client.post("/api/v1/admin/users/2/reset-password", headers=h_admin1, json={"password": "Reset1234"})
    client.patch("/api/v1/admin/users/2", headers=h_admin1, json={"name": "宋宁2"})

    r = client.get("/api/v1/admin/audit?page=1&page_size=2", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert len(data["logs"]) <= 2
    assert data["page"] == 1 and data["page_size"] == 2 and data["total"] >= 2

    # action 前缀过滤
    r = client.get("/api/v1/admin/audit?action=user.reset_password", headers=h_admin1)
    assert r.status_code == 200
    logs = r.json()["logs"]
    assert logs and all(l["action"].startswith("user.reset_password") for l in logs)

    # user_id 过滤
    r = client.get("/api/v1/admin/audit?user_id=1&action=user.update", headers=h_admin1)
    assert r.status_code == 200
    assert all(l["detail"] is not None for l in r.json()["logs"])

    # 分页 bounds：page_size 上限 200；非法时间 422
    r = client.get("/api/v1/admin/audit?page_size=999", headers=h_admin1)
    assert r.status_code == 200 and r.json()["page_size"] == 200
    assert client.get("/api/v1/admin/audit?start=not-a-date", headers=h_admin1).status_code == 422
