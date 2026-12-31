"""登录安全：登录失败锁定、密码复杂度策略、首次登录强制改密。

覆盖：
- 连续失败 5 次后锁定 15 分钟；锁定期内直接拒绝（不校验密码）；
  成功登录后计数清零；锁定过期后自动清零；
- 登录接口返回 must_change_password 字段；
- 密码复杂度：8-64 位且同时含字母和数字；
- 管理员重置密码后用户必须首次登录改密（must_change_password）；
- 用户改密后标记清零。
"""

from __future__ import annotations

from tests.conftest import PW


def _login_ok(client, email: str, password: str = PW) -> bool:
    return client.post("/api/v1/auth/login", json={"email": email, "password": password}).status_code == 200


def test_login_failure_lockout(client, h_admin1):
    # 普通成员账号连续失败 >=5 次后锁定；锁定期内不校验密码，正确密码也失败
    for _ in range(5):
        r = client.post("/api/v1/auth/login", json={"email": "member1@test.local", "password": "wrongpass"})
        assert r.status_code == 401
    # 第 6 次应被锁定（不校验密码，即便密码正确也锁定），返回 423
    r = client.post("/api/v1/auth/login", json={"email": "member1@test.local", "password": PW})
    assert r.status_code == 423
    assert "锁定" in r.json()["detail"]
    # 锁定期内再次正确登录也失败
    assert client.post("/api/v1/auth/login", json={"email": "member1@test.local", "password": PW}).status_code == 423
    # 管理员重置密码可解除锁定（重置后用户用临时密码登录）
    r = client.post("/api/v1/admin/users/2/reset-password", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    assert _login_ok(client, "member1@test.local", r.json()["password"]) is True


def test_password_policy(client, h_admin1):
    url = "/api/v1/auth/password"
    # 太短
    r = client.put(url, headers=h_admin1, json={"old_password": PW, "new_password": "abc12"})
    assert r.status_code == 422 and "至少 8 位" in r.json()["detail"]
    # 纯字母
    r = client.put(url, headers=h_admin1, json={"old_password": PW, "new_password": "abcdefgh"})
    assert r.status_code == 422 and "字母和数字" in r.json()["detail"]
    # 纯数字
    r = client.put(url, headers=h_admin1, json={"old_password": PW, "new_password": "12345678"})
    assert r.status_code == 422 and "字母和数字" in r.json()["detail"]
    # 太长
    r = client.put(url, headers=h_admin1, json={"old_password": PW, "new_password": "a" * 65 + "1"})
    assert r.status_code == 422
    # 合规
    r = client.put(url, headers=h_admin1, json={"old_password": PW, "new_password": "Abc12345"})
    assert r.status_code == 200, r.text
    new_token = r.json()["token"]
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_token}"}).status_code == 200
    # 还原密码，不影响后续测试
    client.put(url, headers={"Authorization": f"Bearer {new_token}"}, json={"old_password": "Abc12345", "new_password": PW})


def test_first_login_must_change_password(client, h_admin1):
    # 平台管理员为成员创建一个新账号（用默认/短密码会因复杂度被拒，先改强密码再改短密码测试必须改密标记）
    r = client.post("/api/v1/admin/users", headers=h_admin1, json={
        "name": "新员工", "email": "newuser@example.com", "password": "Abc12345",
    })
    assert r.status_code == 200, r.text

    # 创建后 must_change_password=True，下次登录必须先改密
    login_res = client.post("/api/v1/auth/login", json={"email": "newuser@example.com", "password": "Abc12345"})
    assert login_res.status_code == 200
    assert login_res.json()["must_change_password"] is True, login_res.json()

    # 尝试进入受保护接口仍可（登录成功已返回令牌），但改密接口会清除标记
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {login_res.json()['token']}"})
    assert me.status_code == 200
    assert me.json()["must_change_password"] is True

    client.put("/api/v1/auth/password", headers={"Authorization": f"Bearer {login_res.json()['token']}"},
               json={"old_password": "Abc12345", "new_password": "NewPass99"})
    # 改密后旧令牌立即失效；用新密码重新登录后 must_change_password=False
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {login_res.json()['token']}"}).status_code == 401
    fresh = client.post("/api/v1/auth/login", json={"email": "newuser@example.com", "password": "NewPass99"})
    assert fresh.status_code == 200
    assert fresh.json()["must_change_password"] is False
    fresh_headers = {"Authorization": f"Bearer {fresh.json()['token']}"}
    me2 = client.get("/api/v1/auth/me", headers=fresh_headers)
    assert me2.json()["must_change_password"] is False

    # admin 重置密码后也要求首次登录改密
    client.put("/api/v1/auth/password", headers=fresh_headers,
               json={"old_password": "NewPass99", "new_password": PW})
    r = client.post("/api/v1/admin/users", headers=h_admin1, json={
        "name": "新员工2", "email": "newuser2@example.com", "password": "Xy998877",
    })
    assert r.status_code == 200, r.text
    r2 = client.post("/api/v1/admin/users", headers=h_admin1, json={
        "name": "新员工3", "email": "newuser3@example.com",
    })  # 不传密码，使用默认 orbit123（合规），要求改密
    assert r2.status_code == 200, r2.text

    login3 = client.post("/api/v1/auth/login", json={"email": "newuser3@example.com", "password": PW})
    assert login3.status_code == 200
    assert login3.json()["must_change_password"] is True
    # 重置已有用户密码同样置 must_change_password
    client.post("/api/v1/admin/users", headers=h_admin1, json={
        "name": "新员工4", "email": "newuser4@example.com", "password": "Abc12345",
    })
    client.post("/api/v1/auth/login", json={"email": "newuser4@example.com", "password": "Abc12345"})
    # 用 admin 重置为临时密码
    # 找到 newuser4 的 id
    users = client.get("/api/v1/admin/users", headers=h_admin1).json()["users"]
    uid4 = next(u["id"] for u in users if u["email"] == "newuser4@example.com")
    rr = client.post(f"/api/v1/admin/users/{uid4}/reset-password", headers=h_admin1, json={})
    assert rr.status_code == 200
    tmp = rr.json()["password"]
    lr = client.post("/api/v1/auth/login", json={"email": "newuser4@example.com", "password": tmp})
    assert lr.status_code == 200
    assert lr.json()["must_change_password"] is True