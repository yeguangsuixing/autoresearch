"""真实训练按测试集采集指标：orbit_metrics.py 解析 test 字段、test_latest、退出码 0 聚合与完成逻辑。"""

from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import select

from app.models import Experiment, Goal, TrainingEnv
from app.services import remote_exec, remote_ssh, sim
from tests.conftest import create_goal, create_project

C_WAKE = {"metric": "wake_rate", "scope": "single", "tests": ["唤醒测试集A"], "op": "ge", "value": 95}
C_FW = {"metric": "false_wake_count", "scope": "single", "tests": ["误唤醒测试集B"], "op": "le", "value": 5}


def _wake_project(client, headers, *, name="唤醒真实项目"):
    p = create_project(client, headers, name=name, task="语音唤醒", tests=[])
    pid = p["id"]
    for name, path, kind in (
        ("唤醒测试集A", "/data/test_wake", "wake"),
        ("误唤醒测试集B", "/data/test_fw", "false_wake"),
        ("普通测试集C", "/data/test_c", ""),
    ):
        r = client.post(f"/api/v1/projects/{pid}/tests", headers=headers, json={"name": name, "path": path, "kind": kind})
        assert r.status_code == 200, r.text
    return client.get(f"/api/v1/projects/{pid}", headers=headers).json()


def _goal(client, headers, pid, target, conditions, tests=None):
    payload = {
        "project_id": pid, "name": "真实目标", "target": target, "conditions": conditions,
        "tests": tests if tests is not None else [["普通测试集C", "/data/test_c"]], "concurrency": 1,
    }
    r = client.post("/api/v1/goals", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return r.json()


def _exp(goal: Goal, serial: int, **kw) -> Experiment:
    return Experiment(
        firm_id=goal.firm_id, goal_id=goal.id, serial=serial, kind=0, parent=0, refs_list=[],
        slot=1, device="CPU", dataset=goal.dataset, tests=goal.tests, prompt_snapshot="",
        warm=False, state="running", t=0, length=100, **kw,
    )


# ---------------------------------------------------------------- 解析与累积
def test_parse_metric_lines_reads_test_field():
    stdout = "\n".join([
        json.dumps({"name": "wake_rate", "test": "唤醒测试集A", "value": 95.2, "step": 1, "epoch": 1, "total_epochs": 3}),
        json.dumps({"name": "false_wake_count", "test": " 误唤醒测试集B ", "value": 3}),
        json.dumps({"name": "准确率 %", "value": 92.1}),
        json.dumps({"name": "wer", "test": "", "value": 5.0}),
        "not json",
        json.dumps({"name": "", "test": "X", "value": 1}),
        json.dumps({"name": "bad", "test": "X", "value": "nan"}),
    ])
    points = remote_exec.parse_metric_lines(stdout)
    assert len(points) == 4
    assert points[0]["test"] == "唤醒测试集A" and points[0]["value"] == 95.2
    assert points[0]["step"] == 1 and points[0]["epoch"] == 1 and points[0]["total_epochs"] == 3
    assert points[1] == {"name": "false_wake_count", "value": 3.0, "test": "误唤醒测试集B"}
    assert "test" not in points[2] and points[2]["name"] == "准确率 %"
    assert "test" not in points[3]


def test_apply_metrics_writes_test_latest_and_latest_separately():
    exp = Experiment(serial=1, goal_id=1)
    now = datetime(2026, 1, 1, 12, 0, 0)
    points = remote_exec.parse_metric_lines("\n".join([
        json.dumps({"name": "wake_rate", "test": "唤醒测试集A", "value": 95.2, "step": 1}),
        json.dumps({"name": "wake_rate", "test": "唤醒测试集A2", "value": 93.0, "step": 1}),
        json.dumps({"name": "false_wake_count", "test": "误唤醒测试集B", "value": 3, "step": 1}),
        json.dumps({"name": "准确率 %", "value": 92.1, "step": 1}),
    ]))
    remote_exec._apply_metrics(exp, points, now)
    rm = exp.remote_metrics
    assert rm["test_latest"] == {
        "唤醒测试集A": {"wake_rate": 95.2},
        "唤醒测试集A2": {"wake_rate": 93.0},
        "误唤醒测试集B": {"false_wake_count": 3.0},
    }
    # 带 test 的点不写入 latest；不带 test 的点仍写 latest
    assert rm["latest"] == {"准确率 %": 92.1}
    assert len(rm["points"]) == 4
    assert rm["points"][0]["test"] == "唤醒测试集A"

    # 同 test 同名同 step 更新而非追加；后续新 step 追加；已有 test_latest 保留
    more = remote_exec.parse_metric_lines("\n".join([
        json.dumps({"name": "wake_rate", "test": "唤醒测试集A", "value": 96.0, "step": 1}),
        json.dumps({"name": "wake_rate", "test": "唤醒测试集A", "value": 97.0, "step": 2}),
        json.dumps({"name": "false_wake_count", "test": "误唤醒测试集B", "value": 2, "step": 2}),
    ]))
    remote_exec._apply_metrics(exp, more, now)
    rm2 = exp.remote_metrics
    assert rm2["test_latest"]["唤醒测试集A"] == {"wake_rate": 97.0}
    assert rm2["test_latest"]["误唤醒测试集B"] == {"false_wake_count": 2.0}
    assert rm2["test_latest"]["唤醒测试集A2"] == {"wake_rate": 93.0}
    assert rm2["latest"] == {"准确率 %": 92.1}
    a_points = [p for p in rm2["points"] if p.get("test") == "唤醒测试集A"]
    assert [(p["step"], p["value"]) for p in a_points] == [(1, 96.0), (2, 97.0)]


# ---------------------------------------------------------------- 退出码 0 聚合
def test_exit_metrics_wake_asr_and_legacy(client, h_admin1, app):
    p = _wake_project(client, h_admin1)
    g = _goal(client, h_admin1, p["id"], [95, None], [C_WAKE, C_FW])
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        exp = _exp(goal, 1)
        exp.remote_metrics = {
            "latest": {},
            "test_latest": {
                "唤醒测试集A": {"wake_rate": 95.2, "false_wake_count": 99},
                "误唤醒测试集B": {"false_wake_count": 3},
            },
        }
        values, missing, tm = remote_exec._exit_metrics(goal.project, goal, exp)
        assert values == [95.2, 3.0] and missing == []
        assert tm == {"唤醒测试集A": {"wake_rate": 95.2}, "误唤醒测试集B": {"false_wake_count": 3.0}}

        # 缺少唤醒测试集数据 → 该指标回退 latest；误唤醒仍由 test_latest 聚合
        exp2 = _exp(goal, 2)
        exp2.remote_metrics = {
            "latest": {"wake_rate": 90.0},
            "test_latest": {"误唤醒测试集B": {"false_wake_count": 4}},
        }
        values, missing, tm = remote_exec._exit_metrics(goal.project, goal, exp2)
        assert values == [90.0, 4.0] and missing == []
        assert tm == {"误唤醒测试集B": {"false_wake_count": 4.0}}

        # 全部缺失 → missing
        exp3 = _exp(goal, 3)
        exp3.remote_metrics = {"latest": {}, "test_latest": {}}
        values, missing, tm = remote_exec._exit_metrics(goal.project, goal, exp3)
        assert values == [] and missing == ["唤醒率 %", "误唤醒次数"] and tm is None

    # ASR：各测试集 WER / CER / RTF / EER / minDCF / FA Rate 聚合（WER/CER 按词数加权，未提供权重时算术平均）
    a = create_project(client, h_admin1, name="ASR 真实项目", task="ASR 语音识别", tests=[])
    r = client.post(f"/api/v1/projects/{a['id']}/tests", headers=h_admin1, json={"name": "测试集2", "path": "/data/test2"})
    assert r.status_code == 200, r.text
    ag = _goal(client, h_admin1, a["id"], [10, None, None, None, None, None], [], tests=[["基准测试集", "/data/test"], ["测试集2", "/data/test2"]])
    with app.state.session_factory() as db:
        goal = db.get(Goal, ag["id"])
        exp = _exp(goal, 1)
        exp.remote_metrics = {
            "latest": {},
            "test_latest": {
                "基准测试集": {"wer": 5.2, "cer": 2.1, "rtf": 0.42, "eer": 6.5, "min_dcf": 0.1000, "fa_rate": 2.5},
                "测试集2": {"wer": 4.8, "cer": 2.3, "rtf": 0.38, "eer": 6.0, "min_dcf": 0.0900, "fa_rate": 2.2},
            },
        }
        values, missing, tm = remote_exec._exit_metrics(goal.project, goal, exp)
        assert values == [5.0, 2.2, 0.4, 6.25, 0.095, 2.35] and missing == []
        assert tm["基准测试集"] == {"wer": 5.2, "cer": 2.1, "rtf": 0.42, "eer": 6.5, "min_dcf": 0.1, "fa_rate": 2.5}

    # legacy 3 指标：仍从 latest 按指标名取值，test_metrics 为 None
    legacy = create_project(client, h_admin1, name="旧指标项目")
    lg = create_goal(client, h_admin1, legacy["id"], name="旧目标", target=[96, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, lg["id"])
        exp = _exp(goal, 1)
        exp.remote_metrics = {"latest": {"准确率 %": 92.1, "F1 %": 90.0, "延迟 ms": 12.0}, "test_latest": {"X": {"accuracy": 1}}}
        values, missing, tm = remote_exec._exit_metrics(goal.project, goal, exp)
        assert values == [92.1, 90.0, 12.0] and missing == [] and tm is None


def test_finish_experiment_real_metrics_length_and_test_metrics(client, h_admin1, app):
    p = _wake_project(client, h_admin1)
    g = _goal(client, h_admin1, p["id"], [None, None], [C_WAKE, C_FW])
    tm = {"唤醒测试集A": {"wake_rate": 96.0}, "误唤醒测试集B": {"false_wake_count": 3}}
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        # 长度不符（唤醒项目需 2 项）→ 视为失败
        bad = _exp(goal, 1)
        db.add(bad)
        db.flush()
        sim.finish_experiment(db, goal, bad, [], metrics=[95.2], test_metrics=tm, real=True)
        assert bad.metrics is None and bad.result == "失败"
        assert bad.test_metrics == tm
        # 正确长度 → 写入指标与测试集指标，满足目标 + 全部条件 → 达标收尾
        good = _exp(goal, 2)
        db.add(good)
        db.flush()
        sim.finish_experiment(db, goal, good, [], metrics=[95.2, 3.0], test_metrics=tm, real=True)
        assert good.metrics == [95.2, 3.0] and good.result == "刷新最佳"
        assert good.test_metrics == tm
        assert goal.top == 2 and goal.best == [95.2, 3.0]
        assert goal.state == "达标收尾"
        db.rollback()


# ---------------------------------------------------------------- poll_goal 端到端（假远端）
def test_poll_goal_exit_zero_builds_test_metrics(client, h_admin1, app, monkeypatch):
    p = _wake_project(client, h_admin1)
    # 创建 SSH 环境并绑定项目（凭据仅用于 target_for 解密，不发起真实连接）
    r = client.post("/api/v1/training-envs", headers=h_admin1, json={
        "name": "训练机", "host": "10.0.0.5", "port": 22, "username": "trainer",
        "auth_type": "password", "password": "pw", "remote_root": "/data/orbit",
        "reference_dir": "/data/ref",
    })
    assert r.status_code == 200, r.text
    env_id = r.json()["id"]
    r = client.put(f"/api/v1/projects/{p['id']}/training-env", headers=h_admin1, json={"env_id": env_id})
    assert r.status_code == 200, r.text
    g = _goal(client, h_admin1, p["id"], [None, None], [C_WAKE, C_FW])

    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        exp = _exp(goal, 1, env_id=env_id)
        db.add(exp)
        db.commit()
        exp_pk = exp.id

    metric_lines = "\n".join([
        json.dumps({"name": "wake_rate", "test": "唤醒测试集A", "value": 95.2, "step": 1, "epoch": 1, "total_epochs": 3}),
        json.dumps({"name": "false_wake_count", "test": "误唤醒测试集B", "value": 3, "step": 1, "epoch": 1, "total_epochs": 3}),
    ])
    poll_out = "@@EXP 1\nexit=0\npid=missing\nalive=0\nlogsize=0\nmetrics=1\n"
    seen_commands: list[str] = []

    def fake_run(target, command, *, timeout=20.0, max_output=200_000):
        seen_commands.append(command)
        if command.startswith("cd ") and "orbit_metrics.py" in command:
            return remote_ssh.RemoteResult(0, metric_lines + "\n", "")
        return remote_ssh.RemoteResult(0, poll_out, "")

    monkeypatch.setattr(remote_ssh, "run", fake_run)
    remote_exec.reset_poll_state()
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        exps = db.scalars(select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)).all()
        env = db.get(TrainingEnv, env_id)
        changed = remote_exec.poll_goal(db, app.state.settings, goal, exps, goal.project, env)
        db.commit()
        assert changed is True
        exp = db.get(Experiment, exp_pk)
        assert exp.state == "completed" and exp.remote_exit == 0
        assert exp.remote_metrics["test_latest"] == {
            "唤醒测试集A": {"wake_rate": 95.2},
            "误唤醒测试集B": {"false_wake_count": 3.0},
        }
        assert exp.remote_metrics["latest"] == {}
        assert exp.test_metrics == {"唤醒测试集A": {"wake_rate": 95.2}, "误唤醒测试集B": {"false_wake_count": 3.0}}
        assert exp.metrics == [95.2, 3.0] and exp.result == "刷新最佳"
        assert goal.top == 1 and goal.best == [95.2, 3.0]
    assert any("orbit_metrics.py" in c and c.startswith("cd ") for c in seen_commands)
    remote_exec.reset_poll_state()
