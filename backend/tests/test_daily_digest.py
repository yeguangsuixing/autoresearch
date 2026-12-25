"""每日研究摘要与通知清理：统计口径、当天只发一次、无数据不发、按用户隔离、purge 调度。"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.db.base import to_local, utcnow
from app.models import ConversationDraft, Experiment, Goal, Project, User, UserNotification
from app.services import daily_digest, user_notifications


def _user(app, email="member1@test.local"):
    with app.state.session_factory() as db:
        return db.scalar(select(User).where(User.email == email))


def _seed_project(app, email="member1@test.local", *, name="摘要项目", best=None):
    """建一个属于该用户的项目与目标，返回 (project_id, goal_id, user_id)。"""
    with app.state.session_factory() as db:
        user = db.scalar(select(User).where(User.email == email))
        project = Project(
            firm_id=user.firm_id,
            owner_id=user.id,
            name=name,
            metric_keys=[0, 1, 2],
            base_metrics=[90.0, 0.88, 10.5],
        )
        db.add(project)
        db.flush()
        goal = Goal(
            firm_id=user.firm_id,
            project_id=project.id,
            name=f"{name}目标",
            target=[95, None, None],
            best=list(best or [92.0, 0.91, 9.8]),
            top=1,
        )
        db.add(goal)
        db.flush()
        db.commit()
        return project.id, goal.id, user.id


def _add_experiment(app, goal_id, *, serial, result, state="completed", prev=None, metrics=None):
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = Experiment(
            firm_id=goal.firm_id,
            goal_id=goal.id,
            serial=serial,
            kind=0,
            slot=0,
            state=state,
            result=result,
            prev=prev,
            metrics=metrics,
            finished_at=utcnow() if state in ("completed", "interrupted") else None,
        )
        db.add(exp)
        db.commit()
        return exp.id


def _emit(app, *, email="member1@test.local", severity="info", **kwargs):
    with app.state.session_factory() as db:
        user = db.scalar(select(User).where(User.email == email))
        kwargs.setdefault("kind", "notice_stuck")
        kwargs.setdefault("title", "测试通知")
        nid = user_notifications.emit(
            db, firm_id=user.firm_id, user_id=user.id, severity=severity, **kwargs
        )
        db.commit()
        return nid


def test_build_digest_counts(app):
    pid, gid, uid = _seed_project(app)
    _add_experiment(app, gid, serial=1, result="刷新最佳", prev=[91.0, 0.90, 10.2], metrics=[94.0, 0.92, 9.6])
    _add_experiment(app, gid, serial=2, result="未超越", prev=[94.0, 0.92, 9.6], metrics=[93.5, 0.92, 9.7])
    _add_experiment(app, gid, serial=3, result="失败", metrics=None)
    _add_experiment(app, gid, serial=4, result="中断", state="interrupted")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.pending_question = {
            "questions": [{"question": "用哪个测试集？"}, {"question": "是否重跑？"}],
            "purpose": "确认评估口径",
        }
        db.add(ConversationDraft(
            firm_id=goal.firm_id,
            user_id=uid,
            project_id=pid,
            pending_question={"id": "q1", "question": "保留旧版本吗？"},
        ))
        db.commit()
    _emit(app, severity="critical", title="临界告警")
    _emit(app, severity="warning", title="普通告警")
    info_id = _emit(app, severity="info", title="信息通知")
    with app.state.session_factory() as db:
        user = db.get(User, uid)
        user_notifications.mark_read(db, user, ids=[info_id])
        db.commit()

    with app.state.session_factory() as db:
        digest = daily_digest.build_digest(db, user_id=uid, since=utcnow() - timedelta(hours=24))

    assert digest["completed"] == 2
    assert digest["failed"] == 2
    assert digest["best_refreshes"] == 1
    assert digest["best_change"] == "准确率 91.00% → 94.00%"
    assert digest["pending_questions"] == 3
    assert digest["unread_critical"] == 1
    assert digest["unread_warning"] == 1
    assert digest["unread_alerts"] == 2
    assert [item["id"] for item in digest["goals"]] == [gid]
    assert digest["goals"][0]["path"] == f"/goals/{gid}"
    assert digest["has_data"] is True


def test_build_digest_empty_without_project(app):
    uid = _user(app, "admin2@test.local").id
    with app.state.session_factory() as db:
        digest = daily_digest.build_digest(db, user_id=uid, since=utcnow() - timedelta(hours=24))
    assert digest["has_data"] is False
    assert digest["goals"] == []
    assert digest["completed"] == digest["failed"] == digest["pending_questions"] == 0


def test_emit_once_per_day_skips_empty_users_and_isolates(app):
    pid, gid, uid = _seed_project(app, name="甲项目")
    _add_experiment(app, gid, serial=1, result="刷新最佳", prev=[90.0, 0.90, 10.3], metrics=[95.0, 0.93, 9.5])
    _other_pid, other_gid, other_uid = _seed_project(app, "admin2@test.local", name="乙项目")
    _add_experiment(app, other_gid, serial=1, result="未超越", prev=[80.0, 0.80, 12.0], metrics=[79.0, 0.80, 12.1])
    _empty_pid, _empty_gid, empty_uid = _seed_project(app, "admin1@test.local", name="无数据项目")

    now = utcnow()
    assert daily_digest.emit_daily_digest(app.state.session_factory, now=now) == 2
    # 同一天再次触发不会重复发送
    assert daily_digest.emit_daily_digest(app.state.session_factory, now=now) == 0

    with app.state.session_factory() as db:
        rows = db.scalars(
            select(UserNotification)
            .where(UserNotification.kind == "daily_digest")
            .order_by(UserNotification.user_id)
        ).all()
    assert [row.user_id for row in rows] == [uid, other_uid]
    assert empty_uid not in {row.user_id for row in rows}
    first = rows[0]
    assert first.severity == "info"
    assert first.link_path == "/overview"
    assert first.title.startswith("昨日研究摘要：")
    assert "1 个实验完成" in first.title and "1 次刷新最佳" in first.title
    assert "准确率" in first.body
    day = to_local(now).date().isoformat()
    assert first.dedupe_key == f"daily_digest:{uid}:{day}"
    # 第二个用户只统计自己的实验，不混入第一个用户的数据
    assert "1 个实验完成" in rows[1].title


def test_emit_daily_digest_swallows_errors():
    def broken_factory():
        raise RuntimeError("database down")

    assert daily_digest.emit_daily_digest(broken_factory) == 0


def test_daily_maintenance_purges_only_old_read_or_dismissed(app):
    user = _user(app)
    old = utcnow() - timedelta(days=40)
    with app.state.session_factory() as db:
        db.add_all([
            UserNotification(firm_id=user.firm_id, user_id=user.id, kind="t", title="旧已读", state="read", created_at=old),
            UserNotification(firm_id=user.firm_id, user_id=user.id, kind="t", title="旧已忽略", state="dismissed", created_at=old),
            UserNotification(firm_id=user.firm_id, user_id=user.id, kind="t", title="旧未读", state="unread", created_at=old),
            UserNotification(
                firm_id=user.firm_id, user_id=user.id, kind="t", title="新已读", state="read",
                created_at=utcnow() - timedelta(days=1),
            ),
        ])
        db.commit()

    stats = daily_digest.run_daily_maintenance(app.state.session_factory)

    assert stats["purged"] == 2
    assert stats["digest_sent"] == 0
    with app.state.session_factory() as db:
        titles = {row.title for row in db.scalars(select(UserNotification)).all()}
    assert titles == {"旧未读", "新已读"}
