"""平台侧 checkpoint 评估：解析、扫描评估、按指标选优、loss 保留。"""
from types import SimpleNamespace

from sqlalchemy import select

from app.models import Checkpoint, Experiment, Goal
from app.services import remote_exec, sim
from tests.conftest import create_goal, create_project


def _goal(client, headers, name, *, n=1):
    project = create_project(client, headers, name=name)
    goal = create_goal(client, headers, project["id"], name=name + "目标", target=[99.9, None, None], concurrency=n)
    return goal


def _add_exp(app, goal_id, *, serial=1):
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal_id, serial=serial, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="", state="running", env_id=1, remote_dir="/r/exp-1",
            launch_state="submitted",
        )
        db.add(exp)
        db.commit()
        return exp.id


def test_parse_eval_output():
    out = (
        '{"checkpoint":"epoch-0001.pt","epoch":1,"loss":1.25,"name":"准确率 %","value":91.5}\n'
        '{"name":"CER %","value":8.5}\n'
        "not-json\n"
    )
    metrics, epoch, loss, step = remote_exec._parse_eval_output(out)
    assert metrics == {"准确率 %": 91.5, "CER %": 8.5}
    assert epoch == 1 and loss == 1.25 and step is None


def test_sync_checkpoints_creates_rows(client, h_admin1, app, monkeypatch):
    goal = _goal(client, h_admin1, "checkpoint 扫描项目")
    exp_id = _add_exp(app, goal["id"])
    monkeypatch.setattr(remote_exec, "_list_checkpoints", lambda target, d: [("epoch-0001.pt", 1024), ("epoch-0002.pt", 2048)])
    monkeypatch.setattr(remote_exec, "_test_env_of", lambda session, project: SimpleNamespace(id=2, name="test", remote_root="/t", reference_dir="/tref", activate_cmd=""))
    monkeypatch.setattr(remote_exec, "_ensure_test_workspace", lambda target, tenv, project, goal, exp: ("/t/p5/g8/exp-000001", ""))
    monkeypatch.setattr(remote_exec.training_env_svc, "target_for", lambda env, secret=None: object())
    monkeypatch.setattr(remote_exec.remote_ssh, "stat", lambda target, path: {"size": 1024, "is_dir": False})

    calls = []

    def fake_eval(target, env, remote_dir, name):
        calls.append(name)
        return (
            {"准确率 %": 90.0 if name.endswith("1.pt") else 93.0},
            int(name[-6:-3].lstrip("0") or 0), 1.0, None, True,
        )

    monkeypatch.setattr(remote_exec, "_eval_checkpoint", fake_eval)
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        env = SimpleNamespace(id=1, activate_cmd="")
        assert remote_exec._sync_checkpoints(db, db.get(Goal, goal["id"]), exp, object(), env, "/r/exp-1", limit=1) is True
        db.commit()
        rows = db.scalars(select(Checkpoint).where(Checkpoint.experiment_id == exp_id)).all()
        assert len(rows) == 1 and rows[0].path.endswith("epoch-0001.pt")

        assert remote_exec._sync_checkpoints(db, db.get(Goal, goal["id"]), exp, object(), env, "/r/exp-1", limit=1) is True
        db.commit()
        rows = db.scalars(select(Checkpoint).where(Checkpoint.experiment_id == exp_id)).all()
        assert len(rows) == 2
        assert calls == ["epoch-0001.pt", "epoch-0002.pt"]
        # 已评估过的文件不会重复评估
        assert remote_exec._sync_checkpoints(db, db.get(Goal, goal["id"]), exp, object(), env, "/r/exp-1", limit=1) is False


def test_select_best_checkpoint_by_metric_and_keep_loss(client, h_admin1, app, monkeypatch):
    goal = _goal(client, h_admin1, "checkpoint 选优项目")
    exp_id = _add_exp(app, goal["id"])
    with app.state.session_factory() as db:
        goal_obj = db.get(Goal, goal["id"])
        names = sim.metric_names(goal_obj)
        assert names
        primary = names[0]
        def metrics_with(value: float) -> dict:
            data = {name: 1.0 for name in names}
            data[primary] = value
            return data

        db.add_all([
            Checkpoint(firm_id=goal_obj.firm_id, experiment_id=exp_id, path="/r/exp-1/epoch-0001.pt", size_mb=1,
                       metrics=metrics_with(90.0), epoch=1, loss=0.9, role="other", protected=False),
            Checkpoint(firm_id=goal_obj.firm_id, experiment_id=exp_id, path="/r/exp-1/epoch-0002.pt", size_mb=1,
                       metrics=metrics_with(95.0), epoch=2, loss=1.2, role="other", protected=False),
            Checkpoint(firm_id=goal_obj.firm_id, experiment_id=exp_id, path="/r/exp-1/epoch-0003.pt", size_mb=1,
                       metrics=metrics_with(92.0), epoch=3, loss=0.6, role="other", protected=False),
        ])
        db.commit()

        commands = []
        monkeypatch.setattr(remote_exec.remote_ssh, "run", lambda target, cmd, timeout=None: commands.append(cmd) or SimpleNamespace(exit_code=0, stdout="", stderr=""))
        exp = db.get(Experiment, exp_id)
        values, missing, best = remote_exec._select_best_checkpoint(db, goal_obj, exp, object(), "/r/exp-1")
        db.commit()
        assert values and values[0] == 95.0 and missing == []
        assert best.path.endswith("epoch-0002.pt")
        rows = {r.path: r for r in db.scalars(select(Checkpoint).where(Checkpoint.experiment_id == exp_id)).all()}
        assert rows["/r/exp-1/epoch-0002.pt"].role == "metric_best"
        assert rows["/r/exp-1/epoch-0003.pt"].role == "loss_best"
        assert rows["/r/exp-1/epoch-0001.pt"].role == "other"
        joined = " ".join(commands)
        assert "epoch-0002.pt" in joined and "best.pt" in joined
        assert "loss-best.pt" in joined and "epoch-0003.pt" in joined


def test_test_env_eval_skips_when_not_bound(client, h_admin1, app):
    goal = _goal(client, h_admin1, "测试环境未绑定项目")
    exp_id = _add_exp(app, goal["id"])
    with app.state.session_factory() as db:
        goal_obj = db.get(Goal, goal["id"])
        exp = db.get(Experiment, exp_id)
        project = goal_obj.project
        project.test_env_id = None
        db.commit()
        assert remote_exec._evaluate_on_test_env(db, goal_obj, exp, project, None, None) is None
