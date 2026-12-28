"""报告接口查询优化：agent_runs 索引、按 result.serial 精确取数、报告只加载必要字段。"""

from __future__ import annotations

from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select, text

from app.db.base import Base
from app.db.session import init_schema, make_engine
from app.models import AgentRun, Experiment, Goal, TrainingEnv, User
from app.services.agent import latest_experiment_report
from app.services.sim import _dispatch_idea, report_experiments
from tests.conftest import create_goal, create_project


def _owner_id(app) -> int:
    with app.state.session_factory() as db:
        return db.scalar(select(User.id).where(User.email == "admin1@test.local"))


def _add_env(app, *, name: str = "报告远端") -> int:
    with app.state.session_factory() as db:
        env = TrainingEnv(
            owner_id=_owner_id(app), name=name, host="10.9.9.9", port=22, username="tester",
            auth_type="password", password_enc="x", remote_root="/data/orbit", reference_dir="/data/ref",
        )
        db.add(env)
        db.commit()
        return env.id


def _idea(title: str) -> dict:
    return {"title": title, "direction": title, "change": "c", "hypothesis": "h", "risk": "r", "rationale": "why"}


def _add_run(db, goal_id: int, *, kind: str, result: dict, status: str = "ok") -> AgentRun:
    goal = db.get(Goal, goal_id)
    run = AgentRun(
        firm_id=goal.firm_id, goal_id=goal.id, user_id=goal.project.owner_id, kind=kind, status=status,
        prompt="P" * 4096, response="R" * 1024, result=result, model="bench-model", latency_ms=7,
    )
    db.add(run)
    db.flush()
    return run


def _new_goal(client, headers, *, name: str) -> dict:
    project = create_project(client, headers, name=name + "项目")
    return create_goal(client, headers, project["id"], name=name, target=[99, None, None], concurrency=1)


def test_dispatch_idea_returns_latest_run_for_serial(app, client, h_admin1):
    goal = _new_goal(client, h_admin1, name="派发想法目标")
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        exp = Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=7, kind=2, slot=1, device="CPU",
            dataset={}, tests=[], state="completed", result="持平", metrics=[90.0, 90.0, 14.0],
        )
        other = Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=9, kind=2, slot=1, device="CPU",
            dataset={}, tests=[], state="completed", result="持平", metrics=[90.0, 90.0, 14.0],
        )
        db.add_all([exp, other])
        db.flush()
        _add_run(db, g.id, kind="dispatch", result={"serial": 7, "idea": _idea("旧想法")})
        _add_run(db, g.id, kind="dispatch", result={"serial": 6, "idea": _idea("别的实验")})
        _add_run(db, g.id, kind="experiment", result={"serial": 7, "report": "实验回报"})
        _add_run(db, g.id, kind="dispatch", result={"serial": 7, "idea": _idea("最新想法")})
        db.commit()

        idea = _dispatch_idea(db, exp)
        assert idea is not None and idea["title"] == "最新想法"
        assert _dispatch_idea(db, other) is None


def test_latest_experiment_report_filters_by_serial(app, client, h_admin1):
    goal = _new_goal(client, h_admin1, name="实验回报目标")
    with app.state.session_factory() as db:
        gid = goal["id"]
        _add_run(db, gid, kind="experiment", result={"serial": 3, "report": "旧三"})
        _add_run(db, gid, kind="experiment", result={
            "serial": 4, "report": "四", "implementation_summary": "四摘要",
        })
        _add_run(db, gid, kind="experiment", result={"serial": 3, "report": "新三"})
        _add_run(db, gid, kind="experiment", status="error", result={"serial": 4, "report": "失败四"})
        _add_run(db, gid, kind="dispatch", result={"serial": 4, "idea": _idea("派发")})
        db.commit()

        four = latest_experiment_report(db, gid, 4)
        assert four is not None and four["report"] == "四" and four["implementation_summary"] == "四摘要"
        assert four["model"] == "bench-model" and four["latency_ms"] == 7
        three = latest_experiment_report(db, gid, 3)
        assert three is not None and three["report"] == "新三"
        assert latest_experiment_report(db, gid, 99) is None


def test_report_endpoint_with_long_history(app, client, h_admin1):
    env_id = _add_env(app)
    goal = _new_goal(client, h_admin1, name="长历史目标")
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        for s in range(1, 33):
            db.add(Experiment(
                firm_id=g.firm_id, goal_id=g.id, serial=s, kind=2,
                parent=30 if s in (31, 32) else max(0, s - 1), refs_list=[],
                slot=1, device="CPU", dataset={}, tests=[], prompt_snapshot=("任务书 %d " % s) * 40,
                state="completed", result="刷新最佳" if s % 5 == 0 else "持平",
                metrics=[90.0 + s % 3, 90.0, 14.0], env_id=env_id, remote_dir="/data/w",
                remote_log="epoch log line\n" * 200, remote_status="exited", remote_exit=0,
                remote_command="python train.py --seed 1",
            ))
            db.flush()
            _add_run(db, g.id, kind="dispatch", result={"serial": s, "idea": _idea("方向%d" % s)})
            _add_run(db, g.id, kind="experiment", result={
                "serial": s, "report": "回报%d" % s, "implementation_summary": "摘要%d" % s,
            })
        db.commit()
        target_id = db.scalar(select(Experiment.id).where(Experiment.goal_id == g.id, Experiment.serial == 30))

    r = client.get(f"/api/v1/experiments/{target_id}/report", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["header"]["serial"] == 30
    assert body["experiment"]["serial"] == 30
    assert body["experiment"]["kind_name"] == "方向30"
    assert body["agent_report"]["report"] == "回报30"
    assert body["agent_report"]["implementation_summary"] == "摘要30"
    assert body["sections"][0]["key"] == "background"
    summary_sec = next(s for s in body["sections"] if s["key"] == "summary")
    assert any(b.get("type") == "agent_report" for b in summary_sec["blocks"])
    summary = next(s for s in body["sections"] if s["key"] == "summary")
    down = next(b for b in summary["blocks"] if b["type"] == "downstream")
    assert [i["serial"] for i in down["items"]] == [31, 32]
    assert down["items"][0]["kind"] == "方向31"
    assert all(i["exp_id"] for i in down["items"])


def test_report_experiments_loads_only_report_fields(app, client, h_admin1):
    goal = _new_goal(client, h_admin1, name="字段裁剪目标")
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        for s in (1, 2):
            db.add(Experiment(
                firm_id=g.firm_id, goal_id=g.id, serial=s, kind=2, slot=1, device="CPU",
                dataset={}, tests=[], state="completed", result="持平", metrics=[90.0, 90.0, 14.0],
                prompt_snapshot="S" * 20000, remote_log="L" * 50000, logs=[{"step": 1}], note="备注",
            ))
        db.commit()

    with app.state.session_factory() as db:
        exps = report_experiments(db, goal["id"])
    assert [e.serial for e in exps] == [1, 2]
    for exp in exps:
        unloaded = sa_inspect(exp).unloaded
        assert "prompt_snapshot" in unloaded
        assert "remote_log" in unloaded
        assert "logs" in unloaded


def test_agent_runs_index_present(app):
    with app.state.engine.connect() as conn:
        names = {
            row[0]
            for row in conn.execute(text(
                "select name from sqlite_master where type='index' and tbl_name='agent_runs'"
            ))
        }
        pragma = {row[1] for row in conn.execute(text("PRAGMA index_list('agent_runs')"))}
    assert "ix_agent_runs_goal_kind_id" in names
    assert "ix_agent_runs_goal_kind_id" in pragma


def test_init_schema_adds_index_to_existing_db(tmp_path):
    engine = make_engine("sqlite:///" + str(tmp_path / "legacy.db").replace("\\", "/"))
    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        conn.execute(text("DROP INDEX ix_agent_runs_goal_kind_id"))
    init_schema(engine)
    with engine.connect() as conn:
        names = {
            row[0]
            for row in conn.execute(text(
                "select name from sqlite_master where type='index' and tbl_name='agent_runs'"
            ))
        }
    engine.dispose()
    assert "ix_agent_runs_goal_kind_id" in names
