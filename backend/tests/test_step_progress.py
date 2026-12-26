"""按 step 训练的实验适配：指标解析、进度更新、checkpoint 评估、报告曲线与运维展示。"""

from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import select

from app.models import Checkpoint, Experiment, Goal
from app.services import experiment_ops, remote_exec, sim
from app.services.progress import progress_info
from tests.conftest import create_goal, create_project
from tests.test_checkpoint_eval import _add_exp, _goal


def test_parse_metric_lines_step_total_and_update_progress():
    out = (
        '{"name": "准确率 %", "value": 92.1, "step": 500, "total_steps": 5000, "unit": "step"}\n'
        '{"name": "准确率 %", "value": 91.0, "step": 250, "total_steps": 5000}\n'
    )
    points = remote_exec.parse_metric_lines(out)
    assert points[0]["step"] == 500 and points[0]["total_steps"] == 5000
    assert points[0]["unit"] == "step"
    assert points[1]["step"] == 250 and points[1]["total_steps"] == 5000

    exp = Experiment(
        firm_id=1, goal_id=1, serial=1, kind=0, slot=1, device="CPU", state="running",
        env_id=1, t=0, length=100, remote_metrics={"points": points},
    )
    remote_exec._update_progress(exp, points[:1], points)
    assert exp.length == 100 and exp.t == 10
    assert exp.remote_metrics["progress"] == {
        "unit": "step", "value": 500, "total": 5000, "percent": 10,
    }
    info = progress_info(exp)
    assert info["unit"] == "step" and info["short_label"] == "step 500/5000"
    assert info["label"] == "step 500/5000（10%）"

    # epoch 型保持不变
    exp_epoch = Experiment(
        firm_id=1, goal_id=1, serial=2, kind=0, slot=1, device="CPU", state="running",
        env_id=1, t=0, length=100,
        remote_metrics={"points": [{"name": "准确率 %", "value": 91.0, "epoch": 2, "total_epochs": 4}]},
    )
    remote_exec._update_progress(exp_epoch, exp_epoch.remote_metrics["points"], exp_epoch.remote_metrics["points"])
    assert exp_epoch.t == 50
    assert exp_epoch.remote_metrics["progress"]["unit"] == "epoch"
    assert progress_info(exp_epoch)["label"] == "epoch 2/4（50%）"


def test_parse_eval_output_and_checkpoint_meta_support_step(monkeypatch):
    out = '{"checkpoint":"step-000500.pt","step":500,"loss":0.5,"name":"准确率 %","value":92.0}\n'
    metrics, epoch, loss, step = remote_exec._parse_eval_output(out)
    assert metrics == {"准确率 %": 92.0}
    assert epoch is None and step == 500 and loss == 0.5

    raw = b'{"file": "step-000500.pt", "step": 500, "loss": 0.4}\n'
    monkeypatch.setattr(remote_exec.remote_ssh, "read_file", lambda target, path, max_bytes=0: raw)
    meta = remote_exec._training_checkpoint_meta(object(), "/r/exp-1")
    assert meta["step-000500.pt"] == {"epoch": None, "step": 500, "loss": 0.4}


def test_checkpoint_scan_script_and_sync_step_checkpoint(client, h_admin1, app, monkeypatch):
    script = remote_exec._checkpoint_scan_script("/r/exp-1")
    assert "step-*.pt" in script and "epoch-*.pt" in script and "checkpoint-*.pt" in script
    assert "sort -u" in script

    goal = _goal(client, h_admin1, "step checkpoint 扫描")
    exp_id = _add_exp(app, goal["id"])
    monkeypatch.setattr(remote_exec, "_list_checkpoints", lambda target, d: [("step-000500.pt", 2048)])
    monkeypatch.setattr(
        remote_exec, "_test_env_of",
        lambda session, project: SimpleNamespace(id=2, name="test", remote_root="/t", reference_dir="/tref", activate_cmd=""),
    )
    monkeypatch.setattr(
        remote_exec, "_ensure_test_workspace",
        lambda target, tenv, project, goal, exp: ("/t/p5/g8/exp-000001", ""),
    )
    monkeypatch.setattr(remote_exec.training_env_svc, "target_for", lambda env, secret=None: object())
    monkeypatch.setattr(remote_exec.remote_ssh, "stat", lambda target, path: {"size": 2048, "is_dir": False})
    monkeypatch.setattr(remote_exec, "_training_checkpoint_meta", lambda target, remote_dir: {})

    def fake_eval(target, env, remote_dir, name):
        assert name == "step-000500.pt"
        return {"准确率 %": 92.0}, None, 0.5, 500, True

    monkeypatch.setattr(remote_exec, "_eval_checkpoint", fake_eval)
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        env = SimpleNamespace(id=1, activate_cmd="")
        assert remote_exec._sync_checkpoints(db, db.get(Goal, goal["id"]), exp, object(), env, "/r/exp-1") is True
        db.commit()
        row = db.scalar(select(Checkpoint).where(Checkpoint.experiment_id == exp_id))
        assert row is not None
        assert row.step == 500 and row.epoch is None and row.loss == 0.5
        assert row.path.endswith("step-000500.pt")


def test_report_step_curve_x_unit(client, h_admin1, app):
    project = create_project(client, h_admin1, name="step 曲线项目")
    goal_dto = create_goal(client, h_admin1, project["id"], name="step 曲线目标", target=[96, None, None], concurrency=1)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="", state="running", env_id=1,
            remote_metrics={
                "progress": {"unit": "step", "value": 1000, "total": 5000, "percent": 20},
                "points": [
                    {"name": sim.metric_names(g)[0], "value": 90.0, "step": 500, "total_steps": 5000},
                    {"name": sim.metric_names(g)[0], "value": 92.5, "step": 1000, "total_steps": 5000},
                    {"name": sim.metric_names(g)[0], "value": 99.0, "step": 1500, "test": True},
                ],
            },
        )
        db.add(exp)
        db.commit()
        main, points, unit = sim._real_curve_points(g, exp)
    assert main == sim.metric_names(g)[0]
    assert unit == "step"
    assert points == [{"epoch": 500, "val": 90.0}, {"epoch": 1000, "val": 92.5}]
    assert progress_info(exp)["label"] == "step 1000/5000（20%）"


def test_ops_dto_exposes_step_checkpoint_and_progress(client, h_admin1, app):
    project = create_project(client, h_admin1, name="step 运维项目")
    goal_dto = create_goal(client, h_admin1, project["id"], name="step 运维目标", target=[95, 90, 15], concurrency=1)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=1, kind=0, slot=1, device="CPU",
            state="completed", t=20, length=100, metrics=[92.0, 90.0, 12.0],
            remote_metrics={"progress": {"unit": "step", "value": 1000, "total": 5000, "percent": 20}},
        )
        db.add(exp)
        db.flush()
        db.add(Checkpoint(
            firm_id=g.firm_id, experiment_id=exp.id, path="/r/exp-1/step-000500.pt",
            size_mb=1.0, protected=True, step=500, epoch=None, loss=0.5,
            metrics={"准确率 %": 92.0}, role="other",
        ))
        db.commit()
        dto = experiment_ops.ops_dto(db, g, exp)
    assert dto["experiment"]["progress_unit"] == "step"
    assert dto["experiment"]["progress_label"] == "step 1000/5000（20%）"
    cp = dto["checkpoints"][0]
    assert cp["step"] == 500 and cp["epoch"] is None
