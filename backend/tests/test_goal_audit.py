"""目标详情页的后台活动审计：仅目标所有者可查看，且只返回该目标事件。"""

from __future__ import annotations

from sqlalchemy import select

from app.models import Firm
from app.services import ops
from tests.conftest import create_goal, create_project


def _firm_id(app, name="星河智能") -> int:
    with app.state.session_factory() as db:
        fid = db.scalar(select(Firm.id).where(Firm.name == name))
        assert fid is not None
        return fid


def _add(app, **kwargs) -> None:
    with app.state.session_factory() as db:
        ops.record_event(db, **kwargs)
        db.commit()


def test_goal_audit_owner_only_and_scoped(client, app, h_admin1, h_member1):
    f1 = _firm_id(app)
    p = create_project(client, h_admin1, name="审计项目")
    g = create_goal(client, h_admin1, p["id"], name="审计目标")
    gid = g["id"]
    other = create_goal(client, h_admin1, p["id"], name="另一个目标")

    _add(app, category="dispatch", action="experiment.dispatch", status="ok",
         summary="本目标派发成功", firm_id=f1, project_id=p["id"], goal_id=gid, actor="coordinator")
    _add(app, category="dispatch", action="experiment.dispatch", status="error",
         summary="本目标派发失败", firm_id=f1, project_id=p["id"], goal_id=gid, actor="system")
    _add(app, category="system", action="system.tick", status="info",
         summary="另一个目标的事件", firm_id=f1, project_id=p["id"], goal_id=other["id"], actor="system")

    url = f"/api/v1/goals/{gid}/audit"
    r = client.get(url, headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total"] == 2
    assert [x["summary"] for x in data["items"]] == ["本目标派发失败", "本目标派发成功"]
    assert all(x["goal_id"] == gid for x in data["items"])
    assert data["categories"] and data["statuses"]

    # 状态过滤
    failed = client.get(url + "?status=error", headers=h_admin1).json()
    assert failed["total"] == 1 and failed["items"][0]["summary"] == "本目标派发失败"
    # 关键字过滤
    missed = client.get(url + "?q=成功", headers=h_admin1).json()
    assert missed["total"] == 1 and missed["items"][0]["summary"] == "本目标派发成功"

    # 非所有者（同企业成员）不可查看目标级审计
    assert client.get(url, headers=h_member1).status_code in (403, 404)
