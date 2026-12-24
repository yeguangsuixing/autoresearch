"""实验运维面板：实际工作目录模式（overlay/worktree/copy/local）与复制统计。"""
from sqlalchemy import select

from app.models import Experiment, Goal
from app.services import sim, workspace
from tests.conftest import create_goal, create_project


def _seed_exp(app, goal_id, workspace_path, stats, *, serial=1):
    with app.state.session_factory() as db:
        exp = Experiment(
            firm_id=1, goal_id=goal_id, serial=serial, kind=0, slot=serial, device="CPU",
            state="completed", t=30, length=30, workspace=workspace_path,
            workspace_stats=stats,
        )
        db.add(exp)
        db.commit()
        return exp.id


def _ops(client, headers, exp_id):
    r = client.get(f"/api/v1/experiments/{exp_id}/ops", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_ops_reports_overlay_mode(client, h_admin1, app, tmp_path):
    p = create_project(client, h_admin1, name="模式运维项目")
    g = create_goal(client, h_admin1, p["id"], name="模式运维目标", concurrency=1)
    ws = tmp_path / "ws"
    ws.mkdir()
    exp_id = _seed_exp(app, g["id"], str(ws), {
        "mode": "overlay", "requested": "auto", "source": "/data/ref", "copied": 0,
        "bytes": 0, "base_commit": "", "skipped_big": 0, "truncated": False,
    })
    d = _ops(client, h_admin1, exp_id)
    assert d["workspace"] == {
        "mode": "overlay",
        "requested": "auto",
        "source": "/data/ref",
        "copied": 0,
        "bytes": 0,
        "base_commit": "",
        "path": str(ws),
        "recorded": True,
    }


def test_ops_legacy_experiment_reports_unknown(client, h_admin1, app, tmp_path):
    p = create_project(client, h_admin1, name="旧运维项目")
    g = create_goal(client, h_admin1, p["id"], name="旧运维目标", concurrency=1)
    ws = tmp_path / "ws"
    ws.mkdir()
    exp_id = _seed_exp(app, g["id"], str(ws), None)
    ws_info = _ops(client, h_admin1, exp_id)["workspace"]
    assert ws_info["mode"] == "unknown"
    assert ws_info["recorded"] is False
    assert ws_info["requested"] == ""
    assert ws_info["path"] == str(ws)


def test_ops_copy_and_worktree_stats(client, h_admin1, app, tmp_path):
    p = create_project(client, h_admin1, name="统计运维项目")
    g = create_goal(client, h_admin1, p["id"], name="统计运维目标", concurrency=1)
    copy_ws = tmp_path / "copy"
    copy_ws.mkdir()
    copy_id = _seed_exp(app, g["id"], str(copy_ws), {
        "mode": "copy", "requested": "copy", "source": "/data/ref",
        "copied": 12, "bytes": 2048, "skipped_big": 1, "truncated": False,
    }, serial=1)
    copy_info = _ops(client, h_admin1, copy_id)["workspace"]
    assert copy_info["mode"] == "copy"
    assert copy_info["copied"] == 12 and copy_info["bytes"] == 2048

    wt_ws = tmp_path / "wt"
    wt_ws.mkdir()
    wt_id = _seed_exp(app, g["id"], str(wt_ws), {
        "mode": "worktree", "requested": "worktree", "source": "/data/ref",
        "copied": 0, "bytes": 0, "base_commit": "abc1234",
    }, serial=2)
    wt_info = _ops(client, h_admin1, wt_id)["workspace"]
    assert wt_info["mode"] == "worktree"
    assert wt_info["base_commit"] == "abc1234"


def test_sim_local_workspace_records_local_mode(client, h_admin1, app):
    p = create_project(client, h_admin1, name="本地模式项目")
    g = create_goal(client, h_admin1, p["id"], name="本地模式目标", concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.state = "研究中"
        db.commit()
        assert sim.fill_goal(db, goal, settings=app.state.settings) == 1
        db.commit()
        exp = db.scalar(select(Experiment).where(Experiment.goal_id == goal.id))
        assert isinstance(exp.workspace_stats, dict)
        assert exp.workspace_stats["mode"] == "local"
        assert exp.workspace_stats["requested"] == "sim"


def test_sim_records_returned_remote_stats(client, h_admin1, app, monkeypatch, tmp_path):
    p = create_project(client, h_admin1, name="远端模式项目")
    g = create_goal(client, h_admin1, p["id"], name="远端模式目标", concurrency=1)
    fake_stats = {
        "mode": "worktree", "requested": "auto", "source": "/data/ref-project",
        "copied": 0, "bytes": 0, "skipped_big": 0, "truncated": False,
        "base_commit": "abc1234",
    }

    def fake_create(db, settings, *, project, goal, exp, idea=None, env=None):
        exp.workspace = str(tmp_path / "remote-ws")
        return exp.workspace, dict(fake_stats)

    monkeypatch.setattr(workspace, "create_experiment_workspace", fake_create)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.state = "研究中"
        db.commit()
        assert sim.fill_goal(db, goal, settings=app.state.settings) == 1
        db.commit()
        exp = db.scalar(select(Experiment).where(Experiment.goal_id == goal.id))
        assert exp.workspace_stats == fake_stats
