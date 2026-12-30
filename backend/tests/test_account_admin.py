"""账号管理补全：修改自己的密码、管理员重置密码、启用/停用与角色调整。"""

from __future__ import annotations

from tests.conftest import PW


def _login_ok(client, email: str, password: str) -> bool:
    return client.post("/api/v1/auth/login", json={"email": email, "password": password}).status_code == 200


def test_change_own_password(client, h_member1):
    url = "/api/v1/auth/password"
    assert client.put(url, headers=h_member1, json={"old_password": "wrong", "new_password": "newpass123"}).status_code == 422
    assert client.put(url, headers=h_member1, json={"old_password": PW, "new_password": "123"}).status_code == 422
    assert client.put(url, headers=h_member1, json={"old_password": PW, "new_password": PW}).status_code == 422

    r = client.put(url, headers=h_member1, json={"old_password": PW, "new_password": "newpass123"})
    assert r.status_code == 200, r.text
    new_token = r.json().get("token")
    assert new_token
    assert not _login_ok(client, "member1@test.local", PW)
    assert _login_ok(client, "member1@test.local", "newpass123")
    # 修改密码后旧令牌立即失效；接口返回的新令牌可继续使用
    assert client.get("/api/v1/auth/me", headers=h_member1).status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_token}"}).status_code == 200


def test_firm_admin_reset_and_toggle_member(client, h_admin1, h_member1, h_admin2):
    # 重置成员密码：不传密码则生成一次性临时密码
    r = client.post("/api/v1/admin/users/2/reset-password", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["user_id"] == 2 and data["generated"] is True and len(data["password"]) >= 8
    assert _login_ok(client, "member1@test.local", data["password"])

    # 停用后无法登录，重新启用后恢复
    assert client.patch("/api/v1/admin/users/2", headers=h_admin1, json={"is_active": False}).status_code == 200
    assert not _login_ok(client, "member1@test.local", data["password"])
    assert client.patch("/api/v1/admin/users/2", headers=h_admin1, json={"is_active": True}).status_code == 200
    assert _login_ok(client, "member1@test.local", data["password"])

    # 企业管理员不能调角色、不能碰其他企业、不能重置自己、不能碰其他管理员
    assert client.patch("/api/v1/admin/users/2", headers=h_admin1, json={"role": "firm_admin"}).status_code == 403
    assert client.post("/api/v1/admin/users/3/reset-password", headers=h_admin1, json={}).status_code == 403  # admin2 属其他企业
    assert client.post("/api/v1/admin/users/1/reset-password", headers=h_admin1, json={}).status_code == 422  # 自己
    assert client.post("/api/v1/admin/users/3/reset-password", headers=h_admin2, json={}).status_code == 422  # 自己

    # 普通成员不能访问账号管理接口（管理员重置密码后，旧令牌立即失效返回 401；重新登录后为 403）
    assert client.post("/api/v1/admin/users/2/reset-password", headers=h_member1, json={}).status_code == 401
    # 旧令牌已因密码重置失效，用临时密码重新登录后再验证权限（403）
    relogin = client.post("/api/v1/auth/login", json={"email": "member1@test.local", "password": data["password"]})
    assert relogin.status_code == 200
    h_fresh = {"Authorization": f"Bearer {relogin.json()['token']}"}
    assert client.post("/api/v1/admin/users/2/reset-password", headers=h_fresh, json={}).status_code == 403
    assert client.patch("/api/v1/admin/users/2", headers=h_fresh, json={"is_active": False}).status_code == 403


def test_firm_admin_cannot_reset_other_firm_admin(client, h_admin1):
    # admin2（id=3）是另一企业的管理员；admin1 属企业 1，访问应被拒绝
    assert client.post("/api/v1/admin/users/3/reset-password", headers=h_admin1, json={}).status_code == 403


def test_platform_admin_manage_roles_and_status(client, h_platform):
    # 平台管理员可重置任意成员密码
    r = client.post("/api/v1/admin/users/2/reset-password", headers=h_platform, json={"password": "resetpass1"})
    assert r.status_code == 200 and r.json()["generated"] is False
    assert _login_ok(client, "member1@test.local", "resetpass1")

    # 角色调整：成员 → 企业管理员 → 成员
    assert client.patch("/api/v1/admin/users/2", headers=h_platform, json={"role": "firm_admin"}).status_code == 200
    assert client.patch("/api/v1/admin/users/2", headers=h_platform, json={"role": "member"}).status_code == 200
    assert client.patch("/api/v1/admin/users/2", headers=h_platform, json={"role": "platform_admin"}).status_code == 422

    # 禁用/启用企业管理员
    assert client.patch("/api/v1/admin/users/1", headers=h_platform, json={"is_active": False}).status_code == 200
    assert client.patch("/api/v1/admin/users/1", headers=h_platform, json={"is_active": True}).status_code == 200

    # 不能改自己的角色/状态，也不能把平台管理员改成普通角色
    me = client.get("/api/v1/auth/me", headers=h_platform).json()
    assert client.patch(f"/api/v1/admin/users/{me['id']}", headers=h_platform, json={"is_active": False}).status_code == 422
    assert client.patch(f"/api/v1/admin/users/{me['id']}", headers=h_platform, json={"role": "member"}).status_code == 422
