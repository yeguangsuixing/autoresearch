"""平台质量观测（RSI Phase 0）：质量信号写入与健康度接口。"""

from datetime import timedelta

from app.db.base import utcnow
from app.models import ChatTurn, Experiment, QualityEvent, User
from tests.conftest import create_goal, create_project


def _setup_goal(client, headers, name="质量目标"):
    project = create_project(client, headers)
    goal = create_goal(client, headers, project["id"], name=name)
    return project, goal


def _admin(client, app):
    with app.state.session_factory() as db:
        user = db.query(User).filter(User.email == "admin1@test.local").one()
        return user.id, user.firm_id


def _platform_headers(client):
    r = client.post("/api/v1/auth/login", json={"email": "platform@test.local", "password": "orbit123"})
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["token"]}


def test_quality_overview_requires_admin(client, h_member1):
    assert client.get("/api/v1/quality/overview", headers=h_member1).status_code == 403
    assert client.get("/api/v1/quality/events", headers=h_member1).status_code == 403


def test_quality_overview_empty_shapes(client, h_admin1):
    r = client.get("/api/v1/quality/overview", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["window_hours"] == 24
    assert data["counts"]["turns"] == 0
    assert data["counts"]["quality_events"] == 0
    keys = {m["key"] for m in data["metrics"]}
    assert {"turn_error_rate", "edit_resend_rate", "stop_rate",
            "experiment_fail_rate", "dispatch_fail_rate"} <= keys
    assert len(data["trend"]) == 24
    assert data["event_kinds"]
    assert data["recent_events"] == []
    for m in data["metrics"]:
        assert m["value"] is None  # 无数据时比率为 null 而不是 0


def test_quality_counts_turns_of_kinds(client, h_admin1, app):
    project, goal = _setup_goal(client, h_admin1)
    uid, fid = _admin(client, app)
    now = utcnow()
    with app.state.session_factory() as db:
        db.add_all([
            ChatTurn(firm_id=fid, kind="coordinator", target_id=goal["id"], user_id=uid,
                     status="done", user_text="a", created_at=now - timedelta(hours=1)),
            ChatTurn(firm_id=fid, kind="coordinator", target_id=goal["id"], user_id=uid,
                     status="error", user_text="b", created_at=now - timedelta(minutes=10)),
            ChatTurn(firm_id=fid, kind="draft", target_id=project["id"], user_id=uid,
                     status="stopped", user_text="c", created_at=now - timedelta(minutes=5)),
        ])
        db.commit()
    r = client.get("/api/v1/quality/overview", headers=h_admin1)
    assert r.status_code == 200, r.text
    counts = r.json()["counts"]
    assert counts["turns"] == 3
    assert counts["turn_error"] == 1
    assert counts["turn_stopped"] == 1
    kinds = {k["kind"]: k for k in r.json()["turn_kinds"]}
    assert kinds["coordinator"]["total"] == 2
    assert kinds["coordinator"]["errors"] == 1
    assert kinds["draft"]["total"] == 1


def test_quality_events_and_rate(client, h_admin1, app):
    project, goal = _setup_goal(client, h_admin1)
    uid, fid = _admin(client, app)
    now = utcnow()
    with app.state.session_factory() as db:
        db.add_all([
            ChatTurn(firm_id=fid, kind="coordinator", target_id=goal["id"], user_id=uid,
                     status="done", user_text="a", created_at=now - timedelta(minutes=30)),
            ChatTurn(firm_id=fid, kind="coordinator", target_id=goal["id"], user_id=uid,
                     status="done", user_text="b", created_at=now - timedelta(minutes=20)),
            QualityEvent(firm_id=fid, user_id=uid, kind="edit_resend",
                         goal_id=goal["id"], project_id=project["id"],
                         target_type="coordinator_message", target_id=1,
                         detail={"surface": "coordinator"}),
            QualityEvent(firm_id=fid, user_id=uid, kind="dispatch_failed",
                         goal_id=goal["id"], project_id=project["id"],
                         target_type="goal", target_id=goal["id"], detail={"title": "x"}),
        ])
        db.commit()
    r = client.get("/api/v1/quality/overview", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    by_key = {m["key"]: m for m in data["metrics"]}
    assert by_key["edit_resend_rate"]["numerator"] == 1
    assert by_key["edit_resend_rate"]["denominator"] == 2
    assert by_key["edit_resend_rate"]["value"] == 50.0
    assert by_key["dispatch_fail_rate"]["numerator"] == 1
    assert data["counts"]["quality_events"] == 2
    kinds = {k["key"]: k["count"] for k in data["event_kinds"]}
    assert kinds["edit_resend"] == 1
    assert kinds["dispatch_failed"] == 1
    top = data["top_issues"]
    assert top and top[0]["goal_id"] == goal["id"]
    assert top[0]["edit_resend"] == 1
    assert top[0]["goal_name"] == "质量目标"
    assert sum(t["edit_resend"] for t in data["trend"]) == 1
    assert sum(t["turn_error"] for t in data["trend"]) == 0

    r = client.get("/api/v1/quality/events", headers=h_admin1)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert len(items) == 2
    assert {i["kind"] for i in items} == {"edit_resend", "dispatch_failed"}
    r = client.get("/api/v1/quality/events?kind=edit_resend", headers=h_admin1)
    assert [i["kind"] for i in r.json()["items"]] == ["edit_resend"]
    r = client.get(f"/api/v1/quality/events?goal_id={goal['id']}", headers=h_admin1)
    assert len(r.json()["items"]) == 2


def test_quality_firm_isolation(client, h_admin1, h_admin2, app):
    project, goal = _setup_goal(client, h_admin1)
    uid, fid = _admin(client, app)
    with app.state.session_factory() as db:
        db.add(QualityEvent(firm_id=fid, user_id=uid, kind="edit_resend",
                            goal_id=goal["id"], project_id=project["id"]))
        db.commit()
    r = client.get("/api/v1/quality/overview", headers=h_admin2)
    assert r.status_code == 200, r.text
    assert r.json()["counts"]["quality_events"] == 0
    assert client.get("/api/v1/quality/events", headers=h_admin2).json()["items"] == []
    r_platform = client.get("/api/v1/quality/overview", headers=_platform_headers(client))
    assert r_platform.status_code == 200
    assert r_platform.json()["counts"]["quality_events"] == 1


def test_quality_window_filters_old_data(client, h_admin1, app):
    project, goal = _setup_goal(client, h_admin1)
    uid, fid = _admin(client, app)
    with app.state.session_factory() as db:
        db.add(QualityEvent(firm_id=fid, user_id=uid, kind="stop",
                            goal_id=goal["id"], project_id=project["id"],
                            created_at=utcnow() - timedelta(hours=50)))
        db.add(QualityEvent(firm_id=fid, user_id=uid, kind="stop",
                            goal_id=goal["id"], project_id=project["id"],
                            created_at=utcnow() - timedelta(minutes=5)))
        db.commit()
    assert client.get("/api/v1/quality/overview?hours=24", headers=h_admin1).json()["counts"]["quality_events"] == 1
    r72 = client.get("/api/v1/quality/overview?hours=72", headers=h_admin1)
    assert r72.json()["counts"]["quality_events"] == 2
    assert r72.json()["window_hours"] == 72
    # hours=0 走默认 24；超过上限收敛到 720
    assert client.get("/api/v1/quality/overview?hours=0", headers=h_admin1).json()["window_hours"] == 24
    assert client.get("/api/v1/quality/overview?hours=99999", headers=h_admin1).json()["window_hours"] == 720


def test_quality_experiment_failure_rate(client, h_admin1, app):
    project, goal = _setup_goal(client, h_admin1)
    uid, fid = _admin(client, app)
    with app.state.session_factory() as db:
        for serial, result, state in ((1, "刷新最佳", "completed"), (2, "失败", "completed"), (3, "失败", "completed")):
            db.add(Experiment(firm_id=fid, goal_id=goal["id"], serial=serial, kind=0,
                              parent=0, refs_list=[], slot=0, device="CPU", dataset={}, tests=[],
                              prompt_snapshot="", state=state, result=result))
        db.commit()
    r = client.get("/api/v1/quality/overview", headers=h_admin1)
    data = r.json()
    assert data["counts"]["experiments"] == 3
    assert data["counts"]["experiments_failed"] == 2
    by_key = {m["key"]: m for m in data["metrics"]}
    assert by_key["experiment_fail_rate"]["value"] == round(2 * 100.0 / 3, 2)
    top = {t["goal_id"]: t for t in data["top_issues"]}
    assert top[goal["id"]]["experiment_failed"] == 2
