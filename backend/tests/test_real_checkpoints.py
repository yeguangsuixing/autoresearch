"""真实训练产物登记：扫描解析、命令构造与幂等写入。"""
from types import SimpleNamespace

from sqlalchemy import select

from app.models import Checkpoint, Experiment, Goal
from app.services import remote_exec
from tests.conftest import create_goal, create_project


def test_parse_checkpoint_listing_handles_dirty_lines():
    stdout = "2048\t/data/p/exp/best.pt\nnot-a-line\nabc\t/x/y.pt\n512\t/data/p/exp/last.pt\n"
    assert remote_exec.parse_checkpoint_listing(stdout) == [
        ("/data/p/exp/best.pt", 2048),
        ("/data/p/exp/last.pt", 512),
    ]
    assert remote_exec.parse_checkpoint_listing("") == []


def test_scan_command_covers_globs_and_limits():
    cmd = remote_exec._checkpoint_scan_command("/data/p/exp")
    for glob in ("*.pt", "*.pth", "*.ckpt", "*.safetensors", "*.bin"):
        assert glob in cmd
    assert "find /data/p/exp" in cmd
    assert "head -n 50" in cmd
    assert f"-{remote_exec.CHECKPOINT_MAX_BYTES}c" in cmd


def test_register_checkpoints_is_idempotent(client, h_admin1, app, monkeypatch):
    project = create_project(client, h_admin1, name="产物登记项目")
    goal_dto = create_goal(client, h_admin1, project["id"], name="产物登记目标", concurrency=1)

    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="", state="running", env_id=1,
        )
        db.add(exp)
        db.commit()

        stdout = "2048\t/data/p/exp/best.pt\n512\t/data/p/exp/last.pt\n"
        monkeypatch.setattr(
            remote_exec.remote_ssh, "run",
            lambda *a, **k: SimpleNamespace(stdout=stdout, exit_code=0),
        )
        assert remote_exec.register_checkpoints(db, goal, exp, target=None, remote_dir="/data/p/exp") == 2
        db.commit()
        assert remote_exec.register_checkpoints(db, goal, exp, target=None, remote_dir="/data/p/exp") == 0

        rows = db.scalars(select(Checkpoint).where(Checkpoint.experiment_id == exp.id)).all()
        assert {r.path for r in rows} == {"/data/p/exp/best.pt", "/data/p/exp/last.pt"}
        assert all(r.protected for r in rows)
        best = next(r for r in rows if r.path.endswith("best.pt"))
        assert round(best.size_mb, 3) == 0.002  # 2048 字节按 MB 保留 3 位


def test_register_checkpoints_survives_remote_failure(client, h_admin1, app, monkeypatch):
    project = create_project(client, h_admin1, name="产物失败项目")
    goal_dto = create_goal(client, h_admin1, project["id"], name="产物失败目标", concurrency=1)

    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="", state="running", env_id=1,
        )
        db.add(exp)
        db.commit()

        def boom(*a, **k):
            raise RuntimeError("ssh down")

        monkeypatch.setattr(remote_exec.remote_ssh, "run", boom)
        assert remote_exec.register_checkpoints(db, goal, exp, target=None, remote_dir="/data/p/exp") == 0
