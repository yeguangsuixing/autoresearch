"""实验并排对比接口。"""

from app.db.base import utcnow
from app.models import Experiment, Goal
from tests.conftest import create_goal, create_project


def _add_exp(app, goal_id, serial, **overrides):
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal_id, serial=serial, kind=overrides.get("kind", 0),
            slot=1, device=overrides.get("device", "CPU"), dataset={}, tests=[], prompt_snapshot="",
            state=overrides.get("state", "completed"), metrics=overrides.get("metrics"),
            test_metrics=overrides.get("test_metrics"), result=overrides.get("result"),
            note=overrides.get("note", ""), created_at=overrides.get("created_at", utcnow()),
            finished_at=overrides.get("finished_at"),
        )
        db.add(exp)
        db.commit()
        return exp.id


def test_compare_experiments_returns_requested_order_and_context(client, h_admin1, h_admin2, app):
    proj = create_project(client, h_admin1, name="对比项目")
    goal = create_goal(client, h_admin1, proj["id"], name="对比目标")
    exp1 = _add_exp(app, goal["id"], 1, device="GPU 0", result="刷新最佳", metrics=[91.5, 90.2, 14.0], note="第一次")
    exp2 = _add_exp(app, goal["id"], 2, device="CPU", result="未超越", metrics=[89.0, 88.0, 16.0], note="第二次")

    r = client.get("/api/v1/experiments/compare", headers=h_admin1, params={"ids": f"{exp2}, {exp1}, {exp2}"})
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert [i["id"] for i in items] == [exp2, exp1]
    first = items[0]
    assert first["goal_id"] == goal["id"]
    assert first["goal_name"] == "对比目标"
    assert first["project_id"] == proj["id"]
    assert first["project_name"] == "对比项目"
    assert first["metrics"] == [89.0, 88.0, 16.0]
    assert first["result"] == "未超越" and first["note"] == "第二次"
    assert first["device"] == "CPU"
    assert items[1]["device"] == "GPU 0" and items[1]["note"] == "第一次"
    assert items[1]["serial"] == 1

    # 跨企业无权访问：任一实验不属于当前用户时返回 404
    r2 = client.get("/api/v1/experiments/compare", headers=h_admin2, params={"ids": str(exp1)})
    assert r2.status_code == 404


def test_compare_experiments_validates_ids(client, h_admin1, h_admin2, app):
    proj = create_project(client, h_admin1, name="校验项目")
    goal = create_goal(client, h_admin1, proj["id"])
    exp_id = _add_exp(app, goal["id"], 1)

    r = client.get("/api/v1/experiments/compare", headers=h_admin1, params={"ids": ""})
    assert r.status_code == 422
    r = client.get("/api/v1/experiments/compare", headers=h_admin1, params={"ids": "abc"})
    assert r.status_code == 422
    r = client.get("/api/v1/experiments/compare", headers=h_admin1, params={"ids": "0"})
    assert r.status_code == 422
    # 超过 8 个实验
    r = client.get("/api/v1/experiments/compare", headers=h_admin1, params={"ids": ",".join(str(i) for i in range(1, 10))})
    assert r.status_code == 422
    # 不存在的实验
    r = client.get("/api/v1/experiments/compare", headers=h_admin1, params={"ids": "999999"})
    assert r.status_code == 404
    # 单个实验也可以查看（并排页选择阶段用）
    r = client.get("/api/v1/experiments/compare", headers=h_admin1, params={"ids": str(exp_id)})
    assert r.status_code == 200 and len(r.json()["items"]) == 1
