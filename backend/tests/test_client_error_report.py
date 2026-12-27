"""前端运行时错误上报：写入运维事件并按同消息去重（错误热点聚合基础）。"""
from sqlalchemy import select

from app.models import OpsEvent


def test_client_error_recorded_and_deduped(client, app, h_admin1):
    payload = {"message": "TypeError: boom", "source": "unhandledrejection", "path": "/goals/1", "stack": "at x"}
    r = client.post("/api/v1/client-errors", headers=h_admin1, json=payload)
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True and r.json()["recorded"] is True
    # 相同错误短时间内再次上报不重复写
    r2 = client.post("/api/v1/client-errors", headers=h_admin1, json=payload)
    assert r2.status_code == 200 and r2.json()["recorded"] is False
    with app.state.session_factory() as db:
        rows = db.scalars(select(OpsEvent).where(OpsEvent.action == "client.error")).all()
        assert len(rows) == 1
        assert rows[0].category == "system" and rows[0].status == "error"
        assert "TypeError: boom" in rows[0].summary
        assert rows[0].detail["path"] == "/goals/1"
        assert rows[0].detail["stack"] == "at x"
    # 未登录不可上报
    assert client.post("/api/v1/client-errors", json=payload).status_code == 401
    # 运维事件接口可查到（category=system）
    ev = client.get("/api/v1/ops/events", params={"category": "system", "status": "error"}, headers=h_admin1).json()
    assert any(it["action"] == "client.error" for it in ev["items"])
