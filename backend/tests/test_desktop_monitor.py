"""桌面端实验监控接口：活跃目标、运行中实验进度/阶段、槽位占用、近期失败与租户隔离。"""

from __future__ import annotations

from datetime import timedelta

from app.db.base import utcnow
from app.models import Experiment, Firm, Goal, Project, User

URL = "/api/v1/monitor/active"


def _seed(app):
    with app.state.session_factory() as db:
        member = db.query(User).filter(User.email == "member1@test.local").one()
        firm_id = member.firm_id
        project = Project(firm_id=firm_id, owner_id=member.id, name="项目甲")
        db.add(project)
        db.flush()
        goal = Goal(
            firm_id=firm_id, project_id=project.id, name="目标甲", state="研究中",
            slots=["GPU 0", "GPU 1"], best=[3.2, 0.11, 12.0], target=[2.0, 0.2, 20.0],
            pending_question={"questions": [{"id": "q1", "question": "继续吗？", "options": []}]},
        )
        db.add(goal)
        db.flush()
        running = Experiment(
            firm_id=firm_id, goal_id=goal.id, serial=5, kind=0, parent=4, slot=0, device="GPU 0",
            state="running", t=15, length=30, metrics={"wer": 4.1},
        )
        running2 = Experiment(
            firm_id=firm_id, goal_id=goal.id, serial=6, kind=1, parent=4, slot=1, device="GPU 1",
            state="running", t=28, length=30, metrics={"wer": 3.9},
        )
        failed = Experiment(
            firm_id=firm_id, goal_id=goal.id, serial=4, kind=0, parent=2, slot=0, device="GPU 0",
            state="completed", result="失败", t=30, length=30, finished_at=utcnow() - timedelta(hours=1),
            note="OOM",
        )
        old_failed = Experiment(
            firm_id=firm_id, goal_id=goal.id, serial=3, kind=0, parent=1, slot=0, device="GPU 0",
            state="interrupted", result="失败", t=10, length=30, finished_at=utcnow() - timedelta(hours=30),
        )
        # 其他企业：不可见
        from app.services import user_notifications as _unused  # noqa: F401 确保模块可导入

        other_firm = db.query(Firm).filter(Firm.name == "云川声学").one()
        p2 = Project(firm_id=other_firm.id, owner_id=db.query(User).filter(User.email == "admin2@test.local").one().id, name="别家项目")
        db.add(p2)
        db.flush()
        g2 = Goal(firm_id=other_firm.id, project_id=p2.id, name="别家目标", state="研究中", slots=["GPU 9"])
        db.add(g2)
        db.flush()
        db.add(Experiment(firm_id=other_firm.id, goal_id=g2.id, serial=1, kind=0, parent=0, slot=0, device="GPU 9",
                          state="running", t=5, length=30))
        db.add_all([running, running2, failed, old_failed])
        db.commit()
        return goal.id, failed.id


def test_monitor_active_aggregates_running_experiments(app, client, h_member1):
    goal_id, failed_id = _seed(app)
    r = client.get(URL, headers=h_member1)
    assert r.status_code == 200
    data = r.json()
    assert data["stats"]["running_experiments"] == 2
    assert data["stats"]["active_goals"] == 1
    assert data["stats"]["slots_total"] == 2
    assert data["stats"]["slots_used"] == 2
    assert data["stats"]["pending_questions"] == 1
    assert data["stats"]["failed_recent"] == 1

    goal = data["goals"][0]
    assert goal["id"] == goal_id and goal["name"] == "目标甲"
    assert goal["state"] == "研究中" and goal["project_name"] == "项目甲"
    assert goal["slots_total"] == 2 and goal["slots_used"] == 2 and goal["live_count"] == 2
    assert goal["pending_question"] is True
    assert goal["mine"] is True and goal["held_slots"] == 0
    assert goal["best"]["value"] == 3.2 and goal["best"]["name"]
    exps = goal["experiments"]
    assert [e["serial"] for e in exps] == [5, 6]
    first = exps[0]
    assert first["slot"] == 0 and first["device"] == "GPU 0" and first["mode"] == "sim"
    assert first["progress"] == 50 and first["stage"] == "训练中"
    assert first["metrics"] == {"wer": 4.1}
    # 模拟实验沿用 t/length 阈值：t=28 / length=30 已达「总结中」区间（旧实现因阈值漂移返回评估中）
    assert exps[1]["progress"] == 93 and exps[1]["stage"] == "总结中"
    assert first["elapsed_seconds"] >= 0

    failures = data["recent_failures"]
    assert len(failures) == 1 and failures[0]["id"] == failed_id
    assert failures[0]["goal_name"] == "目标甲" and failures[0]["result"] == "失败"
    # 其他企业的目标/实验不可见
    assert all(g["name"] != "别家目标" for g in data["goals"])


def test_monitor_active_requires_auth(client):
    assert client.get(URL).status_code == 401


def test_health_endpoints_expose_api_version(client):
    root = client.get("/healthz").json()
    assert root["ok"] is True and root["api_version"] == "1"
    assert root["service"] == "orbit-backend" and root["time"]
    mh = client.get("/api/v1/monitor/health").json()
    assert mh["ok"] is True and mh["api_version"] == "1" and mh["time"]
