"""登录令牌生命周期：修改/重置密码后旧令牌立即失效，活跃使用中滑动续期。"""

import time

from app.core.security import create_access_token, decode_access_token_payload
from tests.conftest import PW, login


def test_token_version_invalidates_old_tokens_after_password_change(client, h_member1):
    me = client.get("/api/v1/auth/me", headers=h_member1)
    assert me.status_code == 200
    old_token = h_member1["Authorization"].split(" ", 1)[1]

    r = client.put("/api/v1/auth/password", headers=h_member1,
                   json={"old_password": PW, "new_password": "newpass123"})
    assert r.status_code == 200, r.text
    new_token = r.json()["token"]
    assert new_token and new_token != old_token

    # 旧令牌（其他设备）立即失效
    assert client.get("/api/v1/auth/me", headers=h_member1).status_code == 401
    # 接口返回的新令牌可用
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_token}"}).status_code == 200
    # 旧密码不能再登录，新密码可以
    login_old = client.post("/api/v1/auth/login", json={"email": "member1@test.local", "password": PW})
    assert login_old.status_code == 401
    login_new = client.post("/api/v1/auth/login", json={"email": "member1@test.local", "password": "newpass123"})
    assert login_new.status_code == 200


def test_admin_reset_password_invalidates_member_token(client, h_admin1, h_member1):
    assert client.get("/api/v1/auth/me", headers=h_member1).status_code == 200
    r = client.post("/api/v1/admin/users/2/reset-password", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    tmp_pw = r.json()["password"]
    # 重置密码后成员旧令牌立即失效
    assert client.get("/api/v1/auth/me", headers=h_member1).status_code == 401
    login_new = client.post("/api/v1/auth/login", json={"email": "member1@test.local", "password": tmp_pw})
    assert login_new.status_code == 200
    h_new = {"Authorization": f"Bearer {login_new.json()['token']}"}
    assert client.get("/api/v1/auth/me", headers=h_new).status_code == 200


def test_deactivated_account_token_not_revived_after_reenable(client, h_admin1, h_member1):
    assert client.get("/api/v1/auth/me", headers=h_member1).status_code == 200
    assert client.patch("/api/v1/admin/users/2", headers=h_admin1, json={"is_active": False}).status_code == 200
    # 停用后旧令牌无效
    assert client.get("/api/v1/auth/me", headers=h_member1).status_code == 401
    assert client.patch("/api/v1/admin/users/2", headers=h_admin1, json={"is_active": True}).status_code == 200
    # 重新启用后旧令牌也不会复活（版本已递增）
    assert client.get("/api/v1/auth/me", headers=h_member1).status_code == 401
    h_new = login(client, "member1@test.local")
    assert client.get("/api/v1/auth/me", headers=h_new).status_code == 200


def test_sliding_renewal_hands_out_new_token_when_half_lived(app, client):
    settings = app.state.settings
    minutes = settings.access_token_minutes
    # 刚签发的令牌（剩余 > 一半）不续期
    fresh = create_access_token(2, settings.jwt_secret, minutes, 0)
    r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {fresh}"})
    assert r.status_code == 200
    assert r.headers.get("x-access-token") in (None, "")

    # 用掉超过一半有效期的令牌：响应头下发新令牌，新令牌有效期重新从当前开始
    payload = _payload_with_age(2, settings.jwt_secret, minutes, int(minutes * 60 * 0.6))
    r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {payload}"})
    assert r.status_code == 200, r.text
    renewed = r.headers.get("x-access-token")
    assert renewed and renewed != payload
    new_payload = decode_access_token_payload(renewed, settings.jwt_secret)
    assert new_payload is not None and int(new_payload["ver"]) == 0
    assert float(new_payload["exp"]) - time.time() > (minutes * 60) * 0.9
    # 新令牌可用
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {renewed}"}).status_code == 200


def test_login_remember_me_issues_long_lived_token(app, client):
    from app.core.security import decode_access_token_payload
    from tests.conftest import PW

    settings = app.state.settings
    r = client.post("/api/v1/auth/login", json={"email": "member1@test.local", "password": PW})
    assert r.status_code == 200
    normal = decode_access_token_payload(r.json()["token"], settings.jwt_secret)
    assert abs((normal["exp"] - normal["iat"]) - settings.access_token_minutes * 60) <= 1

    r = client.post("/api/v1/auth/login", json={"email": "member1@test.local", "password": PW, "remember_me": True})
    assert r.status_code == 200
    long_lived = decode_access_token_payload(r.json()["token"], settings.jwt_secret)
    assert abs((long_lived["exp"] - long_lived["iat"]) - settings.remember_token_minutes * 60) <= 1
    assert settings.remember_token_minutes > settings.access_token_minutes
    assert int(long_lived["ver"]) == 0
    # 长效令牌可用
    h = {"Authorization": f"Bearer {r.json()['token']}"}
    assert client.get("/api/v1/auth/me", headers=h).status_code == 200


def test_sliding_renewal_keeps_remember_me_lifetime(app, client):
    """“记住登录”的长效令牌续期后仍保持长效，不会被降回普通有效期。"""
    settings = app.state.settings
    remember_minutes = settings.remember_token_minutes
    # 用掉 60% 的 30 天令牌（剩余 < 一半，触发续期）
    payload = _payload_with_age(2, settings.jwt_secret, remember_minutes, int(remember_minutes * 60 * 0.6))
    r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {payload}"})
    assert r.status_code == 200, r.text
    renewed = r.headers.get("x-access-token")
    assert renewed
    new_payload = decode_access_token_payload(renewed, settings.jwt_secret)
    assert new_payload is not None
    new_lifetime = new_payload["exp"] - new_payload["iat"]
    assert new_lifetime >= remember_minutes * 60 * 0.99


def _payload_with_age(user_id: int, secret: str, minutes: int, age_seconds: int) -> str:
    """签发一个 iat 在 age_seconds 之前、exp 在 total-age 之后的令牌（用于模拟已用掉一半以上有效期）。"""
    from datetime import datetime, timedelta, timezone

    import jwt

    total = minutes * 60
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "iat": now - timedelta(seconds=age_seconds),
        "exp": now + timedelta(seconds=max(60, total - age_seconds)),
        "ver": 0,
    }
    return jwt.encode(payload, secret, algorithm="HS256")
