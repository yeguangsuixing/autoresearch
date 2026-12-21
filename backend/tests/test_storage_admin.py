import asyncio

from app.core.events import EventBus


def test_storage_permissions_and_cleanup(client, h_admin1, h_member1, h_admin2):
    r = client.get("/api/v1/storage", headers=h_admin1)
    assert r.status_code == 200
    d = r.json()
    assert d["used_gb"] == 872.0 and d["protected_gb"] == 690.0 and d["reclaimable_gb"] == 182.0
    assert d["auto"] is False and d["can_manage"] is True
    d2 = client.get("/api/v1/storage", headers=h_admin2).json()
    assert d2["used_gb"] == 500.0 and d2["firm_id"] != d["firm_id"]
    m = client.get("/api/v1/storage", headers=h_member1).json()
    assert m["can_manage"] is False
    assert client.post("/api/v1/storage/actions", headers=h_member1, json={"action": "grow"}).status_code == 403
    assert client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "unknown"}).status_code == 422
    d = client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "toggle_lock"}).json()
    assert d["locked"] is True
    d = client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "toggle_auto"}).json()
    assert d["auto"] is True and d["used_gb"] == 872.0
    d = client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "grow"}).json()
    assert d["used_gb"] == 952.0
    assert any("已锁定" in e for e in d["events"])
    client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "toggle_lock"})
    d = client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "grow"}).json()
    assert d["used_gb"] == 700.0
    assert any("自动回收" in e for e in d["events"])
    d = client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "cleanup"}).json()
    assert d["used_gb"] == 700.0 and any("无需回收" in e for e in d["events"])
    client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "toggle_auto"})
    d = client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "grow"}).json()
    assert d["used_gb"] == 780.0
    d = client.post("/api/v1/storage/actions", headers=h_admin1, json={"action": "cleanup"}).json()
    assert d["used_gb"] == 700.0
    assert client.get("/api/v1/storage", headers=h_admin1).json()["used_gb"] == 700.0


def test_admin_firm_and_user_management(client, h_admin1, h_member1, h_admin2, h_platform, app):
    assert client.get("/api/v1/admin/firms", headers=h_admin1).status_code == 403
    assert client.get("/api/v1/admin/users", headers=h_member1).status_code == 403
    assert client.post("/api/v1/admin/users", headers=h_member1, json={"name": "非法", "email": "x@test.local"}).status_code == 403
    firms = client.get("/api/v1/admin/firms", headers=h_platform).json()["firms"]
    assert len(firms) == 2 and {f["name"] for f in firms} == {"星河智能", "云川声学"}
    r = client.post("/api/v1/admin/firms", headers=h_platform, json={"name": "未来声学", "admin_name": "王五", "admin_email": "wang@future.test"})
    assert r.status_code == 200
    assert r.json()["name"] == "未来声学"
    assert client.post("/api/v1/admin/firms", headers=h_platform, json={"name": "重复", "admin_name": "x", "admin_email": "wang@future.test"}).status_code == 409
    assert client.post("/api/v1/admin/firms", headers=h_platform, json={"name": "", "admin_name": "", "admin_email": ""}).status_code == 422
    new_admin = client.post("/api/v1/auth/login", json={"email": "wang@future.test", "password": "orbit123"}).json()["token"]
    nh = {"Authorization": "Bearer " + new_admin}
    assert client.get("/api/v1/auth/me", headers=nh).json()["firm_name"] == "未来声学"
    assert client.get("/api/v1/storage", headers=nh).json()["used_gb"] == 0.0
    users = client.get("/api/v1/admin/users", headers=h_admin1).json()["users"]
    assert len(users) == 2 and all(u["firm_id"] == 1 for u in users)
    r = client.post("/api/v1/admin/users", headers=h_admin1, json={"name": "新成员", "email": "new@xinghe.test"})
    assert r.status_code == 200 and r.json()["role"] == "member" and r.json()["firm_id"] == 1
    assert client.post("/api/v1/admin/users", headers=h_admin1, json={"name": "重复", "email": "new@xinghe.test"}).status_code == 409
    assert client.post("/api/v1/admin/users", headers=h_admin1, json={"name": "", "email": "bad"}).status_code == 422
    login_new = client.post("/api/v1/auth/login", json={"email": "new@xinghe.test", "password": "orbit123"})
    assert login_new.status_code == 200
    assert client.get("/api/v1/projects", headers={"Authorization": "Bearer " + login_new.json()["token"]}).json()["projects"] == []
    users_all = client.get("/api/v1/admin/users", headers=h_platform).json()["users"]
    assert len(users_all) >= 6
    assert client.post("/api/v1/admin/users", headers=h_platform, json={"name": "平台添加", "email": "p@future.test"}).status_code == 422
    r = client.post("/api/v1/admin/users", headers=h_platform, json={"name": "平台添加", "email": "p@future.test", "firm_id": 3, "role": "firm_admin"})
    assert r.status_code == 200 and r.json()["role"] == "firm_admin"
    logs = client.get("/api/v1/admin/audit", headers=h_admin1)
    assert logs.status_code == 200
    actions = {x["action"] for x in logs.json()["logs"]}
    assert "user.create" in actions or "storage.toggle_auto" in actions
    assert client.get("/api/v1/admin/audit", headers=h_member1).status_code == 403


def test_sse_requires_valid_token(client, h_admin1):
    assert client.get("/api/v1/events/stream").status_code == 422
    assert client.get("/api/v1/events/stream?token=bad").status_code == 401


def test_event_bus_publish_subscribe():
    async def run():
        bus = EventBus()
        q1 = bus.subscribe(1)
        q2 = bus.subscribe(2)
        assert bus.subscriber_count(1) == 1
        bus.publish(1, {"type": "goal.updated", "goal_id": 3})
        ev = await asyncio.wait_for(q1.get(), timeout=1)
        assert ev["goal_id"] == 3
        assert q2.empty()
        bus.unsubscribe(1, q1)
        assert bus.subscriber_count(1) == 0
        bus.publish(1, {"type": "noop"})

    asyncio.run(run())


def test_models_health_and_persistence(client, h_admin1):
    p = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    assert p["kind"] == "new"
    assert client.get(f"/api/v1/projects/chat-drafts/{p['id']}", headers=h_admin1).status_code == 200
    assert client.get("/api/v1/goals/99999", headers=h_admin1).status_code == 404
