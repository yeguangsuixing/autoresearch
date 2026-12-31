"""第三批账号体验：忘记密码（重置码）、企业编辑、会话吊销。"""

from __future__ import annotations

from app.models import Firm


def _create_user(client, headers, email, *, name="新成员", password="Abc12345"):
    r = client.post("/api/v1/admin/users", headers=headers, json={"name": name, "email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def test_forgot_password_reset_code_flow(client, h_admin1):
    u = _create_user(client, h_admin1, "forgot1@test.local", password="Abc12345")
    # 管理员生成一次性重置码
    r = client.post(f"/api/v1/admin/users/{u['id']}/reset-code", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    code = data["code"]
    assert code and data["expires_minutes"] == 30

    # 凭码自助改密（无需登录）
    r = client.post("/api/v1/auth/forgot-password", json={
        "email": "forgot1@test.local", "code": code, "new_password": "NewPass77",
    })
    assert r.status_code == 200, r.text
    # 旧密码失效，新密码可登录
    assert client.post("/api/v1/auth/login", json={"email": "forgot1@test.local", "password": "Abc12345"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"email": "forgot1@test.local", "password": "NewPass77"}).status_code == 200

    # 重置码一次性：再用同一个码失败
    r = client.post("/api/v1/auth/forgot-password", json={
        "email": "forgot1@test.local", "code": code, "new_password": "Another88",
    })
    assert r.status_code == 422


def test_forgot_password_rejects_bad_code(client, h_admin1):
    u = _create_user(client, h_admin1, "forgot2@test.local", password="Abc12345")
    client.post(f"/api/v1/admin/users/{u['id']}/reset-code", headers=h_admin1)
    # 错误码
    assert client.post("/api/v1/auth/forgot-password", json={
        "email": "forgot2@test.local", "code": "WRONGCOD", "new_password": "NewPass77",
    }).status_code == 422
    # 弱密码（不符合复杂度策略）
    r = client.get("/api/v1/admin/users", headers=h_admin1).json()["users"]
    uid = next(x["id"] for x in r if x["email"] == "forgot2@test.local")
    code = client.post(f"/api/v1/admin/users/{uid}/reset-code", headers=h_admin1).json()["code"]
    assert client.post("/api/v1/auth/forgot-password", json={
        "email": "forgot2@test.local", "code": code, "new_password": "short1",
    }).status_code == 422
    # 邮箱不存在不泄露
    assert client.post("/api/v1/auth/forgot-password", json={
        "email": "nobody@test.local", "code": "ABCD1234", "new_password": "NewPass77",
    }).status_code == 422


def test_update_firm_name(client, h_platform, h_admin1, app):
    r = client.patch("/api/v1/admin/firms/1", headers=h_platform, json={"name": "星河智能（新）"})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "星河智能（新）"
    with app.state.session_factory() as db:
        assert db.get(Firm, 1).name == "星河智能（新）"
    # 空名称 422
    assert client.patch("/api/v1/admin/firms/1", headers=h_platform, json={"name": "  "}).status_code == 422
    # 企业不存在 404
    assert client.patch("/api/v1/admin/firms/999", headers=h_platform, json={"name": "X"}).status_code == 404
    # 企业管理员不能改名
    assert client.patch("/api/v1/admin/firms/1", headers=h_admin1, json={"name": "不应成功"}).status_code == 403


def test_revoke_user_sessions(client, h_admin1, app):
    u = _create_user(client, h_admin1, "revoke1@test.local", password="Abc12345")
    h_u = {"Authorization": "Bearer " + client.post(
        "/api/v1/auth/login", json={"email": "revoke1@test.local", "password": "Abc12345"}).json()["token"]}
    assert client.get("/api/v1/auth/me", headers=h_u).status_code == 200
    # 吊销会话
    r = client.post(f"/api/v1/admin/users/{u['id']}/revoke-sessions", headers=h_admin1)
    assert r.status_code == 200 and r.json()["revoked"] is True
    # 旧令牌立即失效
    assert client.get("/api/v1/auth/me", headers=h_u).status_code == 401
    # 重新登录可继续
    h_new = {"Authorization": "Bearer " + client.post(
        "/api/v1/auth/login", json={"email": "revoke1@test.local", "password": "Abc12345"}).json()["token"]}
    assert client.get("/api/v1/auth/me", headers=h_new).status_code == 200
    # 普通成员不能吊销
    assert client.post(f"/api/v1/admin/users/{u['id']}/revoke-sessions", headers=h_new).status_code == 403
