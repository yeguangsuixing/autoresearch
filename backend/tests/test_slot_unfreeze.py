"""目标槽位：手动解冻单个槽位。"""
from app.models import Goal
from tests.conftest import create_goal, create_project


def _goal(client, headers, name, *, n=1):
    project = create_project(client, headers, name=name)
    return create_goal(client, headers, project["id"], name=name + "目标", target=[99.9, None, None], concurrency=n)


def _set(app, gid, *, held, state):
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.held = list(held)
        goal.state = state
        db.commit()


def test_unfreeze_single_slot(client, h_admin1, app):
    g = _goal(client, h_admin1, "解冻单槽项目", n=2)
    _set(app, g["id"], held=[2], state="研究中")

    r = client.post(f"/api/v1/goals/{g['id']}/slots/2/unfreeze", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["held"] == [] and data["state"] == "研究中"

    # 已解冻的槽位再次解冻 → 409
    assert client.post(f"/api/v1/goals/{g['id']}/slots/2/unfreeze", headers=h_admin1).status_code == 409
    # 越界槽位 → 422
    assert client.post(f"/api/v1/goals/{g['id']}/slots/9/unfreeze", headers=h_admin1).status_code == 422


def test_unfreeze_keeps_state_when_other_slots_frozen(client, h_admin1, app):
    g = _goal(client, h_admin1, "多槽解冻项目", n=3)
    _set(app, g["id"], held=[1, 3], state="干预中")

    r = client.post(f"/api/v1/goals/{g['id']}/slots/1/unfreeze", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["held"] == [3] and data["state"] == "干预中"

    r = client.post(f"/api/v1/goals/{g['id']}/slots/3/unfreeze", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert r.json()["held"] == [] and r.json()["state"] == "研究中"


def test_unfreeze_owner_only_and_finished_goal(client, h_admin1, h_admin2, app):
    g = _goal(client, h_admin1, "解冻权限项目", n=1)
    _set(app, g["id"], held=[1], state="研究中")
    assert client.post(f"/api/v1/goals/{g['id']}/slots/1/unfreeze", headers=h_admin2).status_code in (403, 404)

    _set(app, g["id"], held=[1], state="已终止")
    assert client.post(f"/api/v1/goals/{g['id']}/slots/1/unfreeze", headers=h_admin1).status_code == 409
