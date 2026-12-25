"""运维类用户通知：环境不可达/恢复、繁衍结果/登记、实验完成/刷新最佳、停滞、调度器停摆。

覆盖去重冷却、收件人范围、与 train_failed 不重复，以及通知异常不影响主流程。
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db.base import utcnow
from app.models import (
    DataBreedingRun,
    DataBreedingTask,
    Experiment,
    Goal,
    Project,
    TrainingEnv,
    User,
    UserNotification,
)
from app.services import data_breeding, ops_notifications, sim, user_notifications
from app.services import research_director as rd
from tests.conftest import create_goal, create_project

OWNER_EMAIL = "member1@test.local"
ADMIN_EMAIL = "admin1@test.local"


@pytest.fixture(autouse=True)
def _reset_ops_state():
    ops_notifications._ENV_FAIL_STREAK.clear()
    ops_notifications._ENV_LAST_OK.clear()
    ops_notifications.note_scheduler_start(mono=0.0)
    rd._STAGNATION_SENT.clear()
    yield
    ops_notifications._ENV_FAIL_STREAK.clear()
    ops_notifications._ENV_LAST_OK.clear()
    ops_notifications.note_scheduler_start(mono=0.0)
    rd._STAGNATION_SENT.clear()


def _uid(app, email: str) -> int:
    with app.state.session_factory() as db:
        return int(db.scalar(select(User.id).where(User.email == email)))


def _notes(app, kind: str | None = None) -> list[UserNotification]:
    with app.state.session_factory() as db:
        stmt = select(UserNotification).order_by(UserNotification.id)
        if kind:
            stmt = stmt.where(UserNotification.kind == kind)
        return list(db.scalars(stmt).all())


def _bind_env(app, project_id: int) -> int:
    with app.state.session_factory() as db:
        owner = db.scalar(select(User).where(User.email == OWNER_EMAIL))
        env = TrainingEnv(
            owner_id=owner.id, name="训练机A", host="10.9.9.9", port=22, username="tester",
            auth_type="password", password_enc="x", remote_root="/data/orbit", reference_dir="/data/ref",
        )
        db.add(env)
        db.flush()
        project = db.get(Project, project_id)
        project.env_id = env.id
        db.commit()
        return env.id


# ---------------------------------------------------------------- 1. 环境不可达/恢复
def test_env_unreachable_and_recovered_dedupe(app, client, h_member1):
    project = create_project(client, h_member1, name="环境通知项目")
    env_id = _bind_env(app, project["id"])

    # 前两次失败不告警：连续 3 次才判定不可达
    with app.state.session_factory() as db:
        env = db.get(TrainingEnv, env_id)
        ops_notifications.note_env_failure(db, env, "SSH 连接超时")
        ops_notifications.note_env_failure(db, env, "SSH 连接超时")
        db.commit()
    assert _notes(app, "env_unreachable") == []

    with app.state.session_factory() as db:
        env = db.get(TrainingEnv, env_id)
        ops_notifications.note_env_failure(db, env, "SSH 连接超时")
        ops_notifications.note_env_failure(db, env, "SSH 连接超时")
        db.commit()

    rows = _notes(app, "env_unreachable")
    assert len(rows) == 2  # 项目属主 + 企业管理员
    assert {row.user_id for row in rows} == {_uid(app, OWNER_EMAIL), _uid(app, ADMIN_EMAIL)}
    for row in rows:
        assert row.severity == "critical"
        assert row.title == "训练环境不可达：训练机A"
        assert "SSH 连接超时" in row.body and "最后成功" in row.body
        assert row.link_path == "/ops"
        assert row.dedupe_key == f"env_unreachable:{env_id}"

    # 恢复可达：每个收件人一条 info，连续两次成功不重复
    with app.state.session_factory() as db:
        env = db.get(TrainingEnv, env_id)
        ops_notifications.note_env_success(db, env)
        ops_notifications.note_env_success(db, env)
        db.commit()
    recovered = _notes(app, "env_recovered")
    assert len(recovered) == 2
    assert all(row.severity == "info" and row.dedupe_key == f"env_recovered:{env_id}" for row in recovered)


# ---------------------------------------------------------------- 2. 数据繁衍
def _task(db, project: Project, *, status: str = "running", name: str = "繁衍任务") -> DataBreedingTask:
    task = DataBreedingTask(
        firm_id=project.firm_id, project_id=project.id, user_id=project.owner_id,
        name=name, status=status, source_path="/data/raw", category="音频", weight=1.0,
    )
    db.add(task)
    db.flush()
    return task


def _run(db, task: DataBreedingTask, *, status: str, output_dir: str = "", error: str = "") -> DataBreedingRun:
    run = DataBreedingRun(
        task_id=task.id, project_id=task.project_id, env_id=None, status=status,
        output_dir=output_dir or None, error=error,
        summary={"kept": 3, "rejected": 1, "total": 4, "output_files": 2} if status == "succeeded" else None,
    )
    db.add(run)
    db.flush()
    return run


def test_breeding_failed_partial_and_registered(app, client, h_member1):
    # 失败
    project = create_project(client, h_member1, name="繁衍失败项目")
    with app.state.session_factory() as db:
        p = db.get(Project, project["id"])
        task = _task(db, p)
        run = _run(db, task, status="failed", error="命令退出码 2")
        assert data_breeding._aggregate_task(db, task, p, [run], utcnow())
        db.commit()
        assert task.status == "failed"
    rows = _notes(app, "breeding_failed")
    assert len(rows) == 1
    row = rows[0]
    assert row.severity == "critical" and row.title == "数据繁衍任务失败"
    assert "繁衍任务" in row.body and "成功 0 / 失败或取消 1" in row.body and "命令退出码 2" in row.body
    assert row.link_path == f"/projects/{project['id']}"
    assert row.dedupe_key.startswith("breeding_failed:")

    # 部分成功：登记新版本 + warning
    project = create_project(client, h_member1, name="繁衍部分成功项目")
    with app.state.session_factory() as db:
        p = db.get(Project, project["id"])
        task = _task(db, p, name="部分成功任务")
        ok = _run(db, task, status="succeeded", output_dir="/data/out-partial")
        bad = _run(db, task, status="failed", error="第二个环境超时")
        assert data_breeding._aggregate_task(db, task, p, [ok, bad], utcnow())
        db.commit()
        assert task.status == "partial" and task.dataset_version == 2
    partial = _notes(app, "breeding_failed")[-1]
    assert partial.severity == "warning" and partial.title == "数据繁衍任务部分成功"
    assert "成功 1 / 失败或取消 1" in partial.body
    reg = _notes(app, "breeding_registered")[-1]
    assert reg.severity == "info" and reg.title == "繁衍完成，已登记 D2"
    assert "1 个输出目录" in reg.body and "D2" in reg.body

    # 全部成功并登记
    project = create_project(client, h_member1, name="繁衍登记项目")
    with app.state.session_factory() as db:
        p = db.get(Project, project["id"])
        task = _task(db, p, name="登记任务")
        ok = _run(db, task, status="succeeded", output_dir="/data/out-ok")
        assert data_breeding._aggregate_task(db, task, p, [ok], utcnow())
        db.commit()
        assert task.status == "succeeded" and task.is_registered
    assert len(_notes(app, "breeding_failed")) == 2  # 失败 + 部分成功两条，全部成功不再新增
    registered = [row for row in _notes(app, "breeding_registered") if "登记任务" in row.body]
    assert len(registered) == 1 and registered[0].title == "繁衍完成，已登记 D2"


# ---------------------------------------------------------------- 3. 实验停滞
def test_stagnation_notifies_once_at_threshold(app, client, h_admin1):
    project = create_project(client, h_admin1, name="停滞通知项目")
    goal = create_goal(client, h_admin1, project["id"], name="停滞目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        g.best = [95.0, 95.0, 5.0]
        for serial in range(1, 12):
            db.add(Experiment(
                firm_id=g.firm_id, goal_id=g.id, serial=serial, kind=(serial - 1) % 6, parent=0,
                refs_list=[], slot=1, device="CPU", dataset={}, tests=[], prompt_snapshot="",
                state="completed", t=0, length=30, metrics=[95.0, 95.0, 5.0] if serial == 1 else [90.0, 90.0, 20.0],
                result="刷新最佳" if serial == 1 else "失败",
            ))
        db.commit()

        stats = rd.stagnation_stats(db, g)
        assert stats["streak"] == 10 and stats["stagnant"] is True
        rd.stagnation_stats(db, g)  # 同一条停滞重复读取不再发
        db.commit()
    rows = _notes(app, "stagnant")
    assert len(rows) == 1
    row = rows[0]
    assert row.severity == "warning"
    assert row.title == "目标已连续 10 次未刷新最佳"
    assert "当前最佳" in row.body and "最近结果" in row.body
    assert row.link_path == f"/goals/{goal['id']}"
    assert row.dedupe_key == f"stagnant:{goal['id']}:10"

    # 刷新最佳后再次连续 10 次未刷新：属于新的停滞周期，可再次提醒
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        db.add(Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=12, kind=0, parent=0, refs_list=[],
            slot=1, device="CPU", dataset={}, tests=[], prompt_snapshot="", state="completed",
            t=0, length=30, metrics=[96.0, 96.0, 4.0], result="刷新最佳",
        ))
        for serial in range(13, 23):
            db.add(Experiment(
                firm_id=g.firm_id, goal_id=g.id, serial=serial, kind=0, parent=0, refs_list=[],
                slot=1, device="CPU", dataset={}, tests=[], prompt_snapshot="", state="completed",
                t=0, length=30, metrics=[90.0, 90.0, 20.0], result="失败",
            ))
        db.commit()
        stats = rd.stagnation_stats(db, g)
        assert stats["streak"] == 10 and stats["last_best_serial"] == 12
        db.commit()
    assert len(_notes(app, "stagnant")) == 2


# ---------------------------------------------------------------- 4. 实验完成 / 刷新最佳
def _add_running_exp(db, goal: Goal, serial: int) -> Experiment:
    exp = Experiment(
        firm_id=goal.firm_id, goal_id=goal.id, serial=serial, kind=0, parent=0, refs_list=[],
        slot=1, device="CPU", dataset={}, tests=[], prompt_snapshot="", state="running",
    )
    db.add(exp)
    db.flush()
    return exp


def test_experiment_done_and_best_without_train_failed(app, client, h_admin1):
    project = create_project(client, h_admin1, name="实验完成通知项目")
    goal = create_goal(client, h_admin1, project["id"], name="实验完成目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        g.best = [88.0, 88.0, 20.0]
        first = _add_running_exp(db, g, 1)
        sim.finish_experiment(db, g, first, settings=None, real=True, metrics=[95.0, 95.0, 5.0])
        db.commit()
        assert first.result == "刷新最佳"

        second = _add_running_exp(db, g, 2)
        sim.finish_experiment(db, g, second, settings=None, real=True, metrics=[80.0, 80.0, 40.0])
        db.commit()
        assert second.result == "未超越"

    done = _notes(app, "experiment_done")
    assert len(done) == 2
    assert {row.dedupe_key for row in done} == {f"experiment_done:{goal['id']}:1", f"experiment_done:{goal['id']}:2"}
    assert all(row.severity == "info" and row.link_path == f"/goals/{goal['id']}" for row in done)
    assert "实验：#1" in done[0].body and "方向：" in done[0].body

    best = _notes(app, "experiment_best")
    assert len(best) == 1
    assert best[0].title.startswith("刷新最佳：") and "→" in best[0].title
    assert best[0].dedupe_key == f"experiment_best:{goal['id']}:1"
    assert best[0].severity == "info"

    # 成功完成不触发 P0 的训练失败通知
    assert _notes(app, "train_failed") == []


# ---------------------------------------------------------------- 5. 调度器心跳
def test_scheduler_stall_and_recovery_dedupe(app):
    admins = {_uid(app, ADMIN_EMAIL), _uid(app, "admin2@test.local")}
    with app.state.session_factory() as db:
        ops_notifications.note_scheduler_start(mono=1000.0)
        assert ops_notifications.check_scheduler_stall(db, mono=1200.0) is False
        assert ops_notifications.check_scheduler_stall(db, mono=1000.0 + 301) is True
        ops_notifications.check_scheduler_stall(db, mono=1000.0 + 900)  # 同一停摆周期不重复
    stalled = _notes(app, "scheduler_stalled")
    assert len(stalled) == 2 and {row.user_id for row in stalled} == admins
    for row in stalled:
        assert row.severity == "critical" and row.title == "研究调度器已停止推进"
        assert row.link_path == "/ops" and row.dedupe_key == "scheduler_stalled"
        assert "最后成功" in row.body

    with app.state.session_factory() as db:
        assert ops_notifications.note_scheduler_tick(db, mono=1400.0) == 2
        assert ops_notifications.note_scheduler_tick(db, mono=1500.0) == 0
    recovered = _notes(app, "scheduler_recovered")
    assert len(recovered) == 2
    assert all(row.severity == "info" and row.dedupe_key == "scheduler_recovered" for row in recovered)


# ---------------------------------------------------------------- 6. 通知异常不影响主流程
def test_notification_failure_does_not_break_main_flow(app, client, h_admin1, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("notification backend down")

    monkeypatch.setattr(user_notifications, "emit", boom)

    project = create_project(client, h_admin1, name="通知异常项目")
    env_id = _bind_env(app, project["id"])
    goal = create_goal(client, h_admin1, project["id"], name="通知异常目标", target=[99.9, None, None], concurrency=1)

    with app.state.session_factory() as db:
        env = db.get(TrainingEnv, env_id)
        for _ in range(3):
            ops_notifications.note_env_failure(db, env, "SSH 不可达")
        db.commit()

        p = db.get(Project, project["id"])
        task = _task(db, p)
        run = _run(db, task, status="failed", error="繁衍失败")
        assert data_breeding._aggregate_task(db, task, p, [run], utcnow())
        db.commit()
        assert task.status == "failed"

        g = db.get(Goal, goal["id"])
        g.best = [88.0, 88.0, 20.0]
        exp = _add_running_exp(db, g, 1)
        sim.finish_experiment(db, g, exp, settings=None, real=True, metrics=[95.0, 95.0, 5.0])
        db.commit()
        assert exp.state == "completed" and exp.result == "刷新最佳"

        for serial in range(2, 12):
            db.add(Experiment(
                firm_id=g.firm_id, goal_id=g.id, serial=serial, kind=0, parent=0, refs_list=[],
                slot=1, device="CPU", dataset={}, tests=[], prompt_snapshot="", state="completed",
                t=0, length=30, metrics=[80.0, 80.0, 40.0], result="失败",
            ))
        db.commit()
        assert rd.stagnation_stats(db, g)["stagnant"] is True
        ops_notifications.check_scheduler_stall(db, mono=1000.0 + 301)

    assert _notes(app, "env_unreachable") == []
