"""服务重启影响汇总 + 磁盘水位告警：按属主发通知、数量、去重、无影响不发、通知异常不影响启动/采样。"""

from __future__ import annotations

from app.db.base import utcnow
from app.models import (
    ChatTurn,
    Experiment,
    ExperimentAgentSession,
    Goal,
    Project,
    TrainingEnv,
    User,
    UserNotification,
)
from app.services import startup_notices, storage


def _ids(app, email: str) -> tuple[int, int]:
    with app.state.session_factory() as db:
        user = db.query(User).filter(User.email == email).one()
        return int(user.id), int(user.firm_id)


def _make_goal(app, email: str, *, project_name: str = "重启项目", goal_name: str = "重启目标") -> dict:
    """直接落库一个项目 + 目标（绕开派发流程，只用于构造受影响对象）。"""
    uid, firm_id = _ids(app, email)
    with app.state.session_factory() as db:
        project = Project(firm_id=firm_id, owner_id=uid, name=project_name)
        db.add(project)
        db.flush()
        goal = Goal(firm_id=firm_id, project_id=project.id, name=goal_name, state="研究中")
        db.add(goal)
        db.commit()
        return {"uid": uid, "firm_id": firm_id, "project_id": int(project.id), "goal_id": int(goal.id)}


def _add_experiment(app, ctx: dict, *, serial: int, state: str, note: str = "", workspace_note: str | None = None) -> int:
    with app.state.session_factory() as db:
        exp = Experiment(
            firm_id=ctx["firm_id"],
            goal_id=ctx["goal_id"],
            serial=serial,
            kind=0,
            slot=1,
            state=state,
            note=note,
            workspace_note=workspace_note,
            finished_at=utcnow() if state == "interrupted" else None,
        )
        db.add(exp)
        db.commit()
        return int(exp.id)


def _add_session(app, ctx: dict, experiment_id: int, *, status: str) -> int:
    with app.state.session_factory() as db:
        row = ExperimentAgentSession(
            firm_id=ctx["firm_id"],
            goal_id=ctx["goal_id"],
            experiment_id=experiment_id,
            status=status,
            finished_at=None if status == "resuming" else utcnow(),
        )
        db.add(row)
        db.commit()
        return int(row.id)


def _add_turn(app, ctx: dict) -> int:
    with app.state.session_factory() as db:
        row = ChatTurn(
            firm_id=ctx["firm_id"],
            kind="coordinator",
            target_id=ctx["goal_id"],
            user_id=ctx["uid"],
            status="interrupted",
            user_text="继续",
        )
        db.add(row)
        db.commit()
        return int(row.id)


def _notices(app, **filters) -> list[UserNotification]:
    with app.state.session_factory() as db:
        return db.query(UserNotification).filter_by(**filters).order_by(UserNotification.id).all()


def test_restart_summary_per_owner_counts_and_dedupe(app):
    admin = _make_goal(app, "admin1@test.local")
    member = _make_goal(app, "member1@test.local", project_name="成员项目", goal_name="成员目标")
    exp_manual = _add_experiment(
        app, admin, serial=1, state="interrupted", note="服务重启：实验尚未提交，本次实验未启动"
    )
    _add_experiment(
        app, admin, serial=2, state="running", workspace_note="服务重启：派发时 Agent 执行中断，模拟实验继续推进"
    )
    _add_session(app, admin, exp_manual, status="interrupted")
    turn = _add_turn(app, member)

    stats = {
        "experiments": {"sim_continue": 1, "unstarted": 1, "untracked": 0},
        "agent_sessions": {"closed": 1},
        "chat_turns": [{
            "id": turn, "firm_id": member["firm_id"], "kind": "coordinator",
            "target_id": member["goal_id"], "user_id": member["uid"],
            "user_text": "继续", "user_message_id": None,
        }],
    }
    assert startup_notices.summarize_restart(app.state.session_factory, stats) == 2

    rows = _notices(app)
    assert len(rows) == 2
    admin_row = next(row for row in rows if row.user_id == admin["uid"])
    member_row = next(row for row in rows if row.user_id == member["uid"])

    assert admin_row.kind == "restart_summary"
    assert admin_row.severity == "warning"
    assert admin_row.target_type == "system"
    assert admin_row.link_path == "/overview"
    assert admin_row.dedupe_key.startswith("restart_summary:")
    assert "2 个实验" in admin_row.title and "1 个 Agent 会话" in admin_row.title
    assert "对话" not in admin_row.title
    assert "已自动续跑 1 项，需要重新派发 2 项" in admin_row.body
    assert f"/goals/{admin['goal_id']}" in admin_row.body

    assert "1 个对话" in member_row.title
    assert "1 个实验" not in member_row.title and "Agent 会话" not in member_row.title
    assert "已自动续跑 1 项，需要重新派发 0 项" in member_row.body
    assert f"/goals/{member['goal_id']}" in member_row.body

    # 同一次启动里重复调用（例如重复执行对账）不重复发
    assert startup_notices.summarize_restart(app.state.session_factory, stats) == 0
    assert len(_notices(app)) == 2


def test_no_notice_without_affected_targets(app):
    _make_goal(app, "admin1@test.local")
    empty = {
        "experiments": {"sim_continue": 0, "unstarted": 0, "untracked": 0},
        "agent_sessions": {"closed": 0, "scanned": 0},
        "chat_turns": [],
    }
    assert startup_notices.summarize_restart(app.state.session_factory, empty) == 0
    assert startup_notices.summarize_restart(app.state.session_factory, None) == 0
    assert _notices(app) == []


def test_disk_low_repeat_and_recovered(app, settings, monkeypatch):
    admin = _make_goal(app, "admin1@test.local")
    admin2_uid, _firm2 = _ids(app, "admin2@test.local")
    monkeypatch.setattr(storage, "_remote_disk", lambda env, s: {"status": "ok"})
    state = {"capacity_gb": 100.0, "used_gb": 88.0, "free_gb": 12.0, "disk_path": "G:/ws"}
    monkeypatch.setattr(storage, "_disk_info", lambda s: dict(state))
    storage._DISK_ALERT_STATE.clear()

    with app.state.session_factory() as db:
        first = storage.check_disk_alerts(db, settings)
    assert first["checked"] == 1
    assert [item["key"] for item in first["low"]] == ["local"]
    assert first["recovered"] == [] and first["notified"] == 2

    low = _notices(app, kind="disk_low")
    assert {row.user_id for row in low} == {admin["uid"], admin2_uid}
    assert all(row.severity == "warning" and row.link_path == "/storage" for row in low)
    assert {row.dedupe_key for row in low} == {"disk_low:local"}
    assert "磁盘余量不足" in low[0].title and "12%" in low[0].title
    assert str(settings.workspace_dir) in low[0].body and "建议" in low[0].body

    # 同一天再次采样：仍判定为低水位，但冷却窗口内不重复发
    with app.state.session_factory() as db:
        again = storage.check_disk_alerts(db, settings)
    assert again["low"] and again["notified"] == 0
    assert len(_notices(app, kind="disk_low")) == 2

    # 回落到 ≤70%：发一条恢复通知
    state.update({"used_gb": 68.0, "free_gb": 32.0})
    with app.state.session_factory() as db:
        recovered = storage.check_disk_alerts(db, settings)
    assert [item["key"] for item in recovered["recovered"]] == ["local"]
    assert recovered["notified"] == 2
    rows = _notices(app, kind="disk_recovered")
    assert {row.dedupe_key for row in rows} == {"disk_recovered:local"}
    assert "已恢复" in rows[0].title and "68%" in rows[0].title

    # 再次采样不再重复发恢复通知
    with app.state.session_factory() as db:
        assert storage.check_disk_alerts(db, settings)["notified"] == 0
    assert len(_notices(app, kind="disk_recovered")) == 2


def test_disk_alert_for_remote_env(app, settings, monkeypatch):
    admin = _make_goal(app, "admin1@test.local")
    admin2_uid, _firm2 = _ids(app, "admin2@test.local")
    with app.state.session_factory() as db:
        env = TrainingEnv(
            owner_id=admin["uid"], name="训练机A", host="10.0.0.9", port=22,
            username="root", remote_root="/data/orbit",
        )
        db.add(env)
        db.flush()
        db.get(Project, admin["project_id"]).env_id = env.id
        db.commit()
        env_id = int(env.id)

    monkeypatch.setattr(
        storage, "_disk_info",
        lambda s: {"capacity_gb": 100.0, "used_gb": 20.0, "free_gb": 80.0, "disk_path": "G:/ws"},
    )
    monkeypatch.setattr(
        storage, "_remote_disk",
        lambda env, s: {"status": "ok", "capacity_gb": 200.0, "used_gb": 190.0, "free_gb": 10.0},
    )
    storage._DISK_ALERT_STATE.clear()

    with app.state.session_factory() as db:
        summary = storage.check_disk_alerts(db, settings)
    assert [item["key"] for item in summary["low"]] == [str(env_id)]
    assert summary["recovered"] == []

    rows = _notices(app, kind="disk_low")
    assert {row.dedupe_key for row in rows} == {f"disk_low:{env_id}"}
    # 只有绑定该环境的项目属主与企业管理员收到（另一家企业无绑定，不打扰）
    assert {row.user_id for row in rows} == {admin["uid"]}
    assert admin2_uid not in {row.user_id for row in rows}
    assert "训练机A" in rows[0].title
    assert "/data/orbit" in rows[0].body
    # 本机 20% 已用且从无告警历史：不发恢复通知
    assert _notices(app, kind="disk_recovered") == []


def test_notification_failure_does_not_break_startup_or_sampling(app, settings, monkeypatch):
    admin = _make_goal(app, "admin1@test.local")
    _add_experiment(app, admin, serial=1, state="interrupted", note="服务重启：实验尚未提交")

    def boom(*_args, **_kwargs):
        raise RuntimeError("notify down")

    monkeypatch.setattr(startup_notices.user_notifications, "emit", boom)
    # 启动对账通知失败：吞掉异常、返回 0，不影响启动流程
    assert startup_notices.summarize_restart(app.state.session_factory, {"experiments": {"unstarted": 1}}) == 0

    monkeypatch.setattr(
        storage, "_disk_info",
        lambda s: {"capacity_gb": 100.0, "used_gb": 90.0, "free_gb": 10.0, "disk_path": "G:/ws"},
    )
    monkeypatch.setattr(storage, "_remote_disk", lambda env, s: {"status": "ok"})
    storage._DISK_ALERT_STATE.clear()
    with app.state.session_factory() as db:
        summary = storage.check_disk_alerts(db, settings)
    # 采样判定照常返回，只是通知条数为 0
    assert summary["checked"] == 1 and summary["low"] and summary["notified"] == 0
    assert _notices(app) == []
