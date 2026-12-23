"""目标修改：待开始 / 研究中的名称、指标值与条件修改，测试集选择锁定。"""

from sqlalchemy import select

from app.db.base import utcnow
from app.models import AuditLog, Goal
from tests.conftest import create_project

C_WAKE = {"metric": "wake_rate", "scope": "single", "tests": ["唤醒测试集A"], "op": "ge", "value": 95}
C_FW = {"metric": "false_wake_count", "scope": "single", "tests": ["误唤醒测试集B"], "op": "le", "value": 5}


def _wake_project(client, headers, *, name="唤醒修改项目"):
    p = create_project(client, headers, name=name, task="语音唤醒", tests=[])
    pid = p["id"]
    for payload in (
        {"name": "唤醒测试集A", "path": "/data/test_wake", "kind": "wake"},
        {"name": "误唤醒测试集B", "path": "/data/test_fw", "kind": "false_wake"},
        {"name": "普通测试集C", "path": "/data/test_c"},
    ):
        r = client.post(f"/api/v1/projects/{pid}/tests", headers=headers, json=payload)
        assert r.status_code == 200, r.text
    return pid


def _create_goal(client, headers, pid, *, name="唤醒目标", target=None, conditions=None, tests=None):
    payload = {
        "project_id": pid,
        "name": name,
        "target": target if target is not None else [95, None],
        "conditions": conditions if conditions is not None else [],
        "tests": tests if tests is not None else [["唤醒测试集A", "/data/test_wake"]],
        "concurrency": 1,
    }
    r = client.post("/api/v1/goals", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return r.json()


def _patch(client, headers, goal_id, body):
    return client.patch(f"/api/v1/goals/{goal_id}", headers=headers, json=body)


def _goal_row(app, goal_id):
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        return {
            "name": goal.name, "state": goal.state, "target": list(goal.target or []),
            "conditions": list(goal.conditions or []), "tests": goal.tests,
            "archived_at": goal.archived_at, "log": list(goal.log or []),
        }


def test_update_name_and_target_before_start(client, h_admin1):
    pid = _wake_project(client, h_admin1)
    g = _create_goal(client, h_admin1, pid)
    r = _patch(client, h_admin1, g["id"], {"name": "  新目标名  ", "target": [97, None]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "新目标名"
    assert body["target"] == [97.0, None]
    assert body["state"] == "待开始"
    assert [t[0] for t in body["tests"]] == ["唤醒测试集A"]
    # 返回体与 GET 详情一致
    assert body == client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
    assert any(line.startswith("修改目标") and "名称" in line and "指标值" in line for line in body["log"])


def test_update_target_while_researching_keeps_tests(client, h_admin1, app):
    pid = _wake_project(client, h_admin1, name="研究中的修改项目")
    g = _create_goal(client, h_admin1, pid)
    with app.state.session_factory() as db:
        db.get(Goal, g["id"]).state = "研究中"
        db.commit()
    r = _patch(client, h_admin1, g["id"], {"target": [98, 6]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["target"] == [98.0, 6.0]
    assert body["state"] == "研究中"
    assert body["tests"] == g["tests"]
    assert [t[0] for t in body["tests"]] == ["唤醒测试集A"]
    assert _goal_row(app, g["id"])["target"] == [98.0, 6.0]
    with app.state.session_factory() as db:
        audits = db.scalars(select(AuditLog).where(AuditLog.action == "goal.update")).all()
        assert any((a.detail or {}).get("goal_id") == g["id"] for a in audits)


def test_tests_selection_is_locked(client, h_admin1, app):
    pid = _wake_project(client, h_admin1, name="测试集锁定项目")
    g = _create_goal(client, h_admin1, pid)
    r = _patch(client, h_admin1, g["id"], {"tests": [["普通测试集C", "/data/test_c"]]})
    assert r.status_code == 422
    assert r.json()["detail"] == "测试集选择不可修改"
    assert _goal_row(app, g["id"])["tests"] == g["tests"]
    # 同一选择（前端可能只传名称）不算冲突
    r = _patch(client, h_admin1, g["id"], {"tests": ["唤醒测试集A"]})
    assert r.status_code == 200, r.text
    # 改 project_id 同样被拒绝
    other = create_project(client, h_admin1, name="另一个唤醒项目", task="语音唤醒", tests=[])
    r = _patch(client, h_admin1, g["id"], {"project_id": other["id"]})
    assert r.status_code == 422
    assert r.json()["detail"] == "测试集选择不可修改"


def test_conditions_cannot_reference_unselected_tests(client, h_admin1, app):
    pid = _wake_project(client, h_admin1, name="条件锁定项目")
    g = _create_goal(client, h_admin1, pid)
    r = _patch(client, h_admin1, g["id"], {"conditions": [C_FW]})
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "条件引用了目标未选择的测试集"
    row = _goal_row(app, g["id"])
    assert row["conditions"] == [] and row["tests"] == g["tests"]
    # 引用已选测试集的条件可以保存，且不会改变测试集选择
    r = _patch(client, h_admin1, g["id"], {"conditions": [C_WAKE]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["conditions"] == [{
        "id": "c1", "metric": "wake_rate", "metric_label": "唤醒率", "scope": "single",
        "tests": ["唤醒测试集A"], "op": "ge", "value": 95.0, "unit": "%",
    }]
    assert body["tests"] == g["tests"]


def test_archived_and_finished_goals_rejected(client, h_admin1, app):
    pid = _wake_project(client, h_admin1, name="终态项目")
    archived = _create_goal(client, h_admin1, pid, name="归档目标")
    done = _create_goal(client, h_admin1, pid, name="已达成目标")
    with app.state.session_factory() as db:
        a = db.get(Goal, archived["id"])
        a.state, a.archived_at = "已终止", utcnow()
        db.get(Goal, done["id"]).state = "已达成"
        db.commit()
    r = _patch(client, h_admin1, archived["id"], {"name": "不能改"})
    assert r.status_code == 409
    assert r.json()["detail"] == "已归档目标不可修改"
    r = _patch(client, h_admin1, done["id"], {"target": [99, None]})
    assert r.status_code == 409
    assert "已达成" in r.json()["detail"] and "不可修改" in r.json()["detail"]
    assert _goal_row(app, done["id"])["target"] == [95.0, None]


def test_permissions_and_missing_goal(client, h_admin1, h_member1, app):
    pid = _wake_project(client, h_admin1, name="权限项目")
    g = _create_goal(client, h_admin1, pid)
    # 同企业未共享 → 不可见（404）
    assert _patch(client, h_member1, g["id"], {"name": "越权"}).status_code == 404
    assert _patch(client, h_admin1, 999999, {"name": "不存在"}).status_code == 404
    # 共享后可查看但不是属主 → 403
    r = client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})
    assert r.status_code == 200, r.text
    r = _patch(client, h_member1, g["id"], {"name": "越权"})
    assert r.status_code == 403


def test_target_and_name_validation(client, h_admin1, app):
    pid = _wake_project(client, h_admin1, name="校验项目")
    g = _create_goal(client, h_admin1, pid)

    def bad(body, detail):
        r = _patch(client, h_admin1, g["id"], body)
        assert r.status_code == 422, r.text
        assert r.json()["detail"] == detail

    bad({"target": [95]}, "目标指标格式错误")
    bad({"target": [95, None, None]}, "目标指标格式错误")
    bad({"target": [95, -1]}, "目标值不能为负")
    bad({"target": [None, None]}, "请至少选择一个目标指标或添加目标条件")
    bad({"name": "   "}, "目标名称不能为空")
    row = _goal_row(app, g["id"])
    assert row["target"] == [95.0, None] and row["name"] == "唤醒目标"
