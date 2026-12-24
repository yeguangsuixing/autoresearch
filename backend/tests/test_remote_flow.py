"""真实模式（SSH 远端训练环境）端到端集成测试。

通过本地 :class:`tests.fake_ssh.FakeSSHServer` 走**真实 paramiko 传输 + 真实远端 shell（Git Bash）**
执行，覆盖：

- 训练环境创建 → ``POST /training-envs/{id}/test``（记录主机指纹）→ 项目绑定；
- 目标启动后在远端实验目录（``<remote_root>/p<项目>/g<目标>/exp-<序号>``）复制参考训练工程、
  写 ``EXPERIMENT.md`` / ``run.sh``，后台执行 ``train.py``；tick 轮询 ``orbit.exit`` / ``train.log``
  并执行 ``python orbit_metrics.py`` 采集真实指标，按真实指标完成实验（刷新最佳 / 失败）；
- ``GET /experiments/{id}/report`` 真实报告（``mode="real"``、无模拟 ``domain`` 区块、有日志与曲线）；
- 失败路径：训练退出码非 0、退出码 0 但缺少指标、进程消失（vanish，无需真等 30 秒宽限）；
- 终止路径：``POST /goals/{id}/terminate`` 中断在途真实实验并写 ``orbit.cancelled``。

本机没有可用 bash 时按 ``test_remote_ssh_live.py`` 的方式 skip。
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import timedelta
from pathlib import Path

import pytest

from app.db.base import utcnow
from app.models import Experiment, Goal, Project
from app.services import remote_exec, remote_ssh
from app.services.goals import run_tick
from app.services.sim import experiment_to_dto
from tests.conftest import configure_agent, create_goal, create_project, mark_contract_ok
from tests.fake_ssh import FakeSSHServer, find_bash

pytestmark = pytest.mark.skipif(
    os.environ.get("ORBIT_TEST_SSH") != "1",
    reason="需要真实 SSH 训练机：设置 ORBIT_TEST_SSH=1 后再运行",
)

# conftest.create_project 默认任务「CNN 图像分类」→ 视觉领域默认三项指标
DEFAULT_METRIC_NAMES = ["准确率 %", "F1 %", "延迟 ms"]
SUCCESS_METRICS = [96.5, 95.2, 12.3]  # 主指标 96.5 ≥ 目标 96 → 达标收尾

_ORBIT_METRICS_PY = r'''import json
import os
import sys

# 平台约定：按行输出 {"name", "value", "step"?, "epoch"?, "total_epochs"?}
path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", "metrics.jsonl")
if not os.path.exists(path):
    sys.exit(0)
with open(path, "r", encoding="utf-8") as fh:
    for raw in fh:
        line = raw.strip()
        if not line:
            continue
        obj = json.loads(line)
        print(json.dumps(obj, ensure_ascii=True))
'''

_TRAIN_OK = r'''import json
import sys
import time
from pathlib import Path

NAMES = __NAMES__
SERIES = __SERIES__


def main():
    out = Path("results")
    out.mkdir(exist_ok=True)
    metrics_path = out / "metrics.jsonl"
    total = 3
    for epoch in range(1, total + 1):
        time.sleep(0.15)
        for name in NAMES:
            row = {"name": name, "value": SERIES[name][epoch - 1], "step": epoch, "epoch": epoch, "total_epochs": total}
            with metrics_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=True) + "\n")
        print("epoch %d/%d loss=%.3f" % (epoch, total, 0.5 / epoch), flush=True)
    print("training done", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

_TRAIN_FAIL = r'''import json
import sys
import time
from pathlib import Path

NAMES = __NAMES__


def main():
    out = Path("results")
    out.mkdir(exist_ok=True)
    print("epoch 1/3 loss=0.420", flush=True)
    time.sleep(0.2)
    # 故意仍写出完整指标：验证非 0 退出码优先于已采集到的指标
    with (out / "metrics.jsonl").open("a", encoding="utf-8") as fh:
        for name in NAMES:
            row = {"name": name, "value": 1.0, "step": 1, "epoch": 1, "total_epochs": 3}
            fh.write(json.dumps(row, ensure_ascii=True) + "\n")
    print("runtime error: loss diverged", flush=True)
    return 2


if __name__ == "__main__":
    sys.exit(main())
'''

_TRAIN_MISSING_METRICS = r'''import json
import sys
import time
from pathlib import Path

NAMES = __NAMES__


def main():
    out = Path("results")
    out.mkdir(exist_ok=True)
    print("epoch 1/2 loss=0.500", flush=True)
    time.sleep(0.2)
    # 只写前两个指标，故意缺失第三个 → orbit_metrics.py 输出缺项
    for name in NAMES[:2]:
        row = {"name": name, "value": 88.0, "step": 1, "epoch": 1, "total_epochs": 2}
        with (out / "metrics.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=True) + "\n")
    print("training done (metrics incomplete)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

_TRAIN_LONG = r'''import os
import sys
import time
from pathlib import Path


def main():
    # 记录本进程 Windows PID，便于测试判断 / 清理残留（Git Bash 下 MSYS kill 不结束 Windows 子进程）
    Path("train.pid").write_text(str(os.getpid()), encoding="utf-8")
    print("long training started pid=%d" % os.getpid(), flush=True)
    for step in range(60):
        time.sleep(0.5)
        print("epoch %d/60 loss=0.500" % (step + 1), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''


# ---------------------------------------------------------------- 基础工具
def _pid_alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"],
            capture_output=True, text=True, timeout=10, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return f'"{pid}"' in out


def _kill_pid_force(pid: int) -> None:
    if os.name != "nt":
        try:
            os.kill(pid, 9)
        except OSError:
            pass
        return
    try:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def _cleanup_training_processes(root: Path) -> list[int]:
    """兜底清理测试训练进程：tests 里的长训练 train.py 会把本机 PID 写到 train.pid。"""
    killed: list[int] = []
    for pid_file in root.rglob("train.pid"):
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            continue
        if _pid_alive(pid):
            _kill_pid_force(pid)
            if not _pid_alive(pid):
                killed.append(pid)
    return killed


def _wait_for(predicate, *, timeout=10.0, interval=0.05, message="条件"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError(f"等待超时：{message}")


def _target(server: FakeSSHServer) -> remote_ssh.RemoteTarget:
    return remote_ssh.RemoteTarget(
        host=server.host, port=server.port, username=server.username,
        auth_type="password", password=server.password,
    )


@pytest.fixture(autouse=True)
def _reset_remote_state():
    """清空模块级轮询 / 派发退避缓存与待执行控制动作，并关闭所有缓存的 SSH 连接。"""
    from app.services import controls, sim

    remote_exec.reset_poll_state()
    remote_ssh.close_all()
    sim._REMOTE_DISPATCH_BACKOFF.clear()
    sim._DISPATCH_BACKOFF.clear()
    for gid in range(1, 51):
        controls.clear_pending(gid)
    yield
    remote_exec.reset_poll_state()
    remote_ssh.close_all()


@pytest.fixture(scope="module")
def bash_path():
    path = find_bash()
    if not path:
        pytest.skip("本机无可用 bash")
    return path


@pytest.fixture
def ssh_server(tmp_path, bash_path):
    root = tmp_path / "remote"
    root.mkdir()
    server = FakeSSHServer(root, bash=bash_path).start()
    try:
        yield server
    finally:
        remote_ssh.close_all()
        _cleanup_training_processes(server.root)
        server.stop()


@pytest.fixture
def fast_poll(app, monkeypatch):
    monkeypatch.setattr(app.state.settings, "ssh_poll_interval_seconds", 0.0)
    return app


# ---------------------------------------------------------------- 参考训练工程
def _series(names: list[str], final: list[float]) -> dict[str, list[float]]:
    """主指标 3 个 epoch 逐步上升、延迟逐步下降，最后一条等于 final。"""
    return {
        names[0]: [round(final[0] - 2.5, 3), round(final[0] - 1.0, 3), final[0]],
        names[1]: [round(final[1] - 2.2, 3), round(final[1] - 0.9, 3), final[1]],
        names[2]: [round(final[2] + 0.8, 3), round(final[2] + 0.3, 3), final[2]],
    }


def _write_ref_project(server: FakeSSHServer, *, metric_names, train_template: str, series=None) -> Path:
    ref = server.root / "ref-project"
    ref.mkdir(parents=True, exist_ok=True)
    (ref / "config.yaml").write_text("epochs: 3\nseed: 42\nbatch_size: 8\n", encoding="utf-8")
    (ref / "orbit_metrics.py").write_text(_ORBIT_METRICS_PY, encoding="utf-8")
    source = train_template.replace("__NAMES__", json.dumps(metric_names, ensure_ascii=True))
    if "__SERIES__" in source:
        rows = series if series is not None else _series(metric_names, SUCCESS_METRICS)
        source = source.replace("__SERIES__", json.dumps(rows, ensure_ascii=True))
    (ref / "train.py").write_text(source, encoding="utf-8")
    return ref


# ---------------------------------------------------------------- API / 流程辅助
def _create_env(client, headers, server: FakeSSHServer) -> dict:
    payload = {
        "name": "FakeSSH 远端训练机",
        "host": server.host,
        "port": server.port,
        "username": server.username,
        "auth_type": "password",
        "password": server.password,
        "remote_root": server.remote_path("orbit"),
        "reference_dir": server.remote_path("ref-project"),
        "activate_cmd": "true",
        "max_parallel": 1,
    }
    r = client.post("/api/v1/training-envs", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    created = r.json()
    assert created["host_key_fp"] is None

    r = client.post(f"/api/v1/training-envs/{created['id']}/test", headers=headers)
    assert r.status_code == 200, r.text
    tested = r.json()
    assert tested["ok"] is True, tested
    assert tested["message"] == "连接成功"
    assert tested["fingerprint"] == server.fingerprint
    assert tested["fingerprint"].startswith("SHA256:") and "=" not in tested["fingerprint"]
    probe = tested["probe"]
    assert probe["python"], probe  # FakeSSH 下 python 可用
    assert probe["remote_root_writable"] is True
    assert probe["reference_dir_exists"] is True
    assert probe["activate_ok"] is True and probe["activate_error"] == ""
    env = tested["env"]
    assert env["host_key_fp"] == server.fingerprint
    assert env["last_status"] == "ok" and env["last_error"] is None
    assert env["last_probe"]["python"] == probe["python"]
    assert "password" not in env and server.password not in r.text
    return env


def _create_remote_project(client, headers, env_id: int, *, name: str) -> dict:
    project = create_project(client, headers, name=name)
    pid = project["id"]
    r = client.put(f"/api/v1/projects/{pid}/training-env", headers=headers, json={"env_id": env_id})
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "env_id": env_id}
    # 真实派发要求训练契约已校验通过；本用例的参考工程只满足训练/指标约定，
    # 直接标记契约通过，门禁本身由 test_contract_gate.py 覆盖。
    with client.app.state.session_factory() as db:
        mark_contract_ok(db.get(Project, pid), env_id)
        db.commit()
    r = client.get(f"/api/v1/projects/{pid}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _bootstrap_remote_flow(client, headers, server: FakeSSHServer, *, train_template: str, final=None,
                           project_name="远端训练项目"):
    """写参考工程 → 创建/探测训练环境 → 创建并绑定项目 → 按项目指标名重写参考工程。"""
    _write_ref_project(server, metric_names=DEFAULT_METRIC_NAMES, train_template=train_template)
    env = _create_env(client, headers, server)
    project = _create_remote_project(client, headers, env["id"], name=project_name)
    names = project["metric_names"]
    assert len(names) == 3 and all(names)
    series = _series(names, final) if final is not None else None
    _write_ref_project(server, metric_names=names, train_template=train_template, series=series)
    return env, project, names


def _goal_detail(client, headers, goal_id: int) -> dict:
    r = client.get(f"/api/v1/goals/{goal_id}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _wait_goal_state(client, headers, goal_id: int, state: str, timeout=10.0) -> dict:
    def check():
        detail = _goal_detail(client, headers, goal_id)
        return detail if detail["state"] == state else None

    return _wait_for(check, timeout=timeout, message=f"目标状态变为 {state}")


def _goal_experiments(client, headers, goal_id: int) -> list[dict]:
    r = client.get(f"/api/v1/goals/{goal_id}/experiments", headers=headers, params={"page_size": 100})
    assert r.status_code == 200, r.text
    return r.json()["items"]


def _get_experiment(client, headers, exp_id: int) -> dict:
    r = client.get(f"/api/v1/experiments/{exp_id}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _get_report(client, headers, exp_id: int) -> dict:
    r = client.get(f"/api/v1/experiments/{exp_id}/report", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _seed_plan_idea(app, goal_id: int, *, title="远端真实方向", change="按协调者方向调整训练配置"):
    """真实模式必须来自真实方向（协调者指派或 Agent 规划）；测试用 Agent 规划记录提供方向。"""
    from app.models import AgentRun

    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        db.add(AgentRun(
            firm_id=goal.firm_id, goal_id=goal.id, user_id=goal.project.owner_id, kind="plan", status="ok",
            result={"ideas": [{
                "title": title, "direction": "", "kind": None, "change": change,
                "hypothesis": "", "rationale": "", "risk": "",
            }]},
        ))
        db.commit()


def _start_paused_goal(app, client, headers, project_id: int, *, target, name="远端训练目标") -> int:
    """创建目标并启动（派发 exp-000001），随即暂停：tick 仍会轮询真实实验，但不会在失败后补派新实验。"""
    goal = create_goal(client, headers, project_id, name=name, target=target, concurrency=1)
    assert goal["n"] == 1
    gid = goal["id"]
    _seed_plan_idea(app, gid)
    r = client.post(f"/api/v1/goals/{gid}/start", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"] == "研究中" and len(body["live"]) == 1
    r = client.post(f"/api/v1/goals/{gid}/pause", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["state"] in ("暂停中", "已暂停")
    paused = _wait_goal_state(client, headers, gid, "已暂停")
    assert paused["live_count"] == 1
    return gid


def _run_until_experiment_done(app, client, headers, goal_id: int, *, serial=1, timeout=30.0, interval=0.25) -> dict:
    deadline = time.monotonic() + timeout
    exp = None
    while time.monotonic() < deadline:
        with app.state.session_factory() as db:
            run_tick(db, settings=app.state.settings, transport=getattr(app.state, "llm_transport", None))
        items = _goal_experiments(client, headers, goal_id)
        exp = next((item for item in items if item["serial"] == serial), None)
        if exp is not None and exp["state"] != "running":
            return exp
        time.sleep(interval)
    raise AssertionError(f"实验 #{serial} 未在 {timeout}s 内结束：{exp}")


def _exp_dir(server: FakeSSHServer, project_id: int, goal_id: int, serial=1) -> Path:
    return server.root / "orbit" / f"p{project_id}" / f"g{goal_id}" / f"exp-{serial:06d}"


# ---------------------------------------------------------------- 成功全链路
def test_real_training_success_full_flow(client, h_member1, app, ssh_server, fast_poll):
    configure_agent(client, h_member1)
    env, project, names = _bootstrap_remote_flow(
        client, h_member1, ssh_server, train_template=_TRAIN_OK, final=SUCCESS_METRICS, project_name="真实训练成功项目"
    )
    series = _series(names, SUCCESS_METRICS)

    goal = create_goal(client, h_member1, project["id"], name="真实训练成功目标", target=[96, None, None], concurrency=1)
    gid = goal["id"]
    assert goal["n"] == 1
    _seed_plan_idea(app, gid)
    r = client.post(f"/api/v1/goals/{gid}/start", headers=h_member1)
    assert r.status_code == 200, r.text
    started = r.json()
    assert started["state"] == "研究中" and len(started["live"]) == 1
    assert started["live"][0]["serial"] == 1 and started["live"][0]["mode"] == "real"
    # 真实实验方向名来自真实规划 / dispatch，不使用 IDEAS 模板名
    assert started["live"][0]["kind_name"] == "远端真实方向"

    exp = _run_until_experiment_done(app, client, h_member1, gid, serial=1)
    assert exp["state"] == "completed"
    assert exp["mode"] == "real"
    assert exp["metrics"] == SUCCESS_METRICS
    assert exp["prev"] == [None, None, None]
    assert exp["result"] == "刷新最佳"
    assert exp["remote_status"] == "exited"
    assert exp["remote_exit"] == 0

    expected_remote_dir = ssh_server.remote_path("orbit", f"p{project['id']}", f"g{gid}", "exp-000001")
    assert exp["remote_dir"] == expected_remote_dir
    assert exp["workspace"] == expected_remote_dir
    exp_dir = _exp_dir(ssh_server, project["id"], gid)
    for filename in ("EXPERIMENT.md", "run.sh", "train.log", "orbit.exit", "orbit_metrics.py", "config.yaml", "train.py"):
        assert (exp_dir / filename).is_file(), filename
    assert (exp_dir / "orbit.exit").read_text(encoding="utf-8").strip() == "0"
    manifest = (exp_dir / "EXPERIMENT.md").read_text(encoding="utf-8")
    assert "远端训练环境" in manifest and expected_remote_dir in manifest
    assert (exp_dir / "results" / "metrics.jsonl").is_file()

    with app.state.session_factory() as db:
        goal_row = db.get(Goal, gid)
        exp_row = db.get(Experiment, exp["id"])
        project_row = db.get(Project, project["id"])
        assert project_row.env_id == env["id"]
        assert exp_row.env_id == env["id"]
        assert "epoch 1/3 loss=0.500" in (exp_row.remote_log or "")
        assert "training done" in (exp_row.remote_log or "")
        assert exp_row.remote_log_bytes == (exp_dir / "train.log").stat().st_size
        latest = (exp_row.remote_metrics or {}).get("latest", {})
        assert latest == {names[i]: SUCCESS_METRICS[i] for i in range(3)}
        dto = experiment_to_dto(goal_row, exp_row, {e.serial: e for e in goal_row.experiments})
        assert dto["mode"] == "real"
        assert dto["remote_status"] == "exited"
        assert dto["remote_exit"] == 0
        assert dto["metrics"] == SUCCESS_METRICS

    goal_detail = _goal_detail(client, h_member1, gid)
    assert goal_detail["best"] == SUCCESS_METRICS
    assert goal_detail["top"] == 1
    assert goal_detail["state"] in ("达标收尾", "已达成")
    assert len(_goal_experiments(client, h_member1, gid)) == 1  # 达标后不补派新实验

    report = _get_report(client, h_member1, exp["id"])
    assert report["mode"] == "real"
    assert report["metric_names"] == names
    assert report["experiment"]["mode"] == "real"
    assert report["experiment"]["metrics"] == SUCCESS_METRICS
    assert report["experiment"]["remote_dir"] == expected_remote_dir
    keys = [section["key"] for section in report["sections"]]
    assert "domain" not in keys
    assert {"background", "references", "hypothesis", "plan", "run", "result", "summary"} <= set(keys)
    all_blocks = [block for section in report["sections"] for block in section["blocks"]]
    assert all(block.get("type") != "domain" for block in all_blocks)

    run_section = next(section for section in report["sections"] if section["key"] == "run")
    run_kv = next(block for block in run_section["blocks"] if block["type"] == "kv")
    run_rows = {row[0]: row[1] for row in run_kv["rows"]}
    assert run_rows["远端工作目录"] == expected_remote_dir
    assert run_rows["退出码"] == "0"
    assert run_rows["远端状态"] == "exited"

    result_section = next(section for section in report["sections"] if section["key"] == "result")
    result_blocks = result_section["blocks"]
    assert "metrics_table" in [block["type"] for block in result_blocks]
    curve = next(block for block in result_blocks if block["type"] == "curve")
    assert curve["metric"] == names[0]
    assert [point["epoch"] for point in curve["points"]] == [1, 2, 3]
    assert [point["val"] for point in curve["points"]] == series[names[0]]
    # 真实远端没有训练集曲线：只输出真实 val，不伪造 train
    assert all("train" not in point for point in curve["points"])
    log_block = next(block for block in result_blocks if block["type"] == "log")
    log_text = "\n".join(log_block["lines"])
    assert "epoch 1/3 loss=0.500" in log_text
    assert "training done" in log_text


# ---------------------------------------------------------------- 失败路径
def test_real_training_nonzero_exit_code_fails(client, h_member1, app, ssh_server, fast_poll):
    configure_agent(client, h_member1)
    env, project, names = _bootstrap_remote_flow(
        client, h_member1, ssh_server, train_template=_TRAIN_FAIL, final=None, project_name="远端失败项目"
    )
    gid = _start_paused_goal(app, client, h_member1, project["id"], target=[99.9, None, None], name="非零退出码目标")
    exp = _run_until_experiment_done(app, client, h_member1, gid, serial=1)

    assert exp["state"] == "completed" and exp["mode"] == "real"
    assert exp["metrics"] is None
    assert exp["result"] == "失败"
    assert exp["remote_status"] == "exited"
    assert exp["remote_exit"] == 2
    assert "退出码 2" in exp["note"]

    exp_dir = _exp_dir(ssh_server, project["id"], gid)
    assert (exp_dir / "orbit.exit").read_text(encoding="utf-8").strip() == "2"
    train_log = (exp_dir / "train.log").read_text(encoding="utf-8")
    assert "epoch 1/3 loss=0.420" in train_log and "loss diverged" in train_log

    with app.state.session_factory() as db:
        exp_row = db.get(Experiment, exp["id"])
        assert exp_row.env_id == env["id"]
        assert "loss diverged" in (exp_row.remote_log or "")
        # 即便 orbit_metrics.py 采到了指标，非 0 退出码仍优先按失败处理
        assert ((exp_row.remote_metrics or {}).get("latest") or {}).get(names[0]) == 1.0

    report = _get_report(client, h_member1, exp["id"])
    assert report["mode"] == "real"
    assert report["experiment"]["metrics"] is None
    assert report["experiment"]["remote_exit"] == 2
    all_blocks = [block for section in report["sections"] for block in section["blocks"]]
    assert all(block.get("type") != "domain" for block in all_blocks)
    result_section = next(section for section in report["sections"] if section["key"] == "result")
    result_blocks = result_section["blocks"]
    block_types = [block["type"] for block in result_blocks]
    assert "failure" in block_types
    assert "metrics_table" not in block_types and "curve" not in block_types
    failure = next(block for block in result_blocks if block["type"] == "failure")
    assert failure["stage"] == "训练结束"
    assert "退出码 2" in failure["text"]
    assert "loss diverged" in failure["text"]

    goal_detail = _goal_detail(client, h_member1, gid)
    assert goal_detail["best"] == [None, None, None]
    assert goal_detail["state"] == "已暂停"
    assert len(_goal_experiments(client, h_member1, gid)) == 1


def test_real_training_missing_metrics_fails(client, h_member1, app, ssh_server, fast_poll):
    configure_agent(client, h_member1)
    env, project, names = _bootstrap_remote_flow(
        client, h_member1, ssh_server, train_template=_TRAIN_MISSING_METRICS, final=None,
        project_name="远端缺指标项目",
    )
    gid = _start_paused_goal(app, client, h_member1, project["id"], target=[99.9, None, None], name="缺失指标目标")
    exp = _run_until_experiment_done(app, client, h_member1, gid, serial=1)

    assert exp["state"] == "completed" and exp["mode"] == "real"
    assert exp["metrics"] is None
    assert exp["result"] == "失败"
    assert exp["remote_status"] == "exited" and exp["remote_exit"] == 0
    assert "缺少指标" in exp["note"] and names[2] in exp["note"]

    with app.state.session_factory() as db:
        exp_row = db.get(Experiment, exp["id"])
        assert exp_row.env_id == env["id"]
        latest = (exp_row.remote_metrics or {}).get("latest", {})
        assert latest.get(names[0]) == 88.0 and latest.get(names[1]) == 88.0
        assert names[2] not in latest

    report = _get_report(client, h_member1, exp["id"])
    assert report["mode"] == "real"
    result_section = next(section for section in report["sections"] if section["key"] == "result")
    failure = next(block for block in result_section["blocks"] if block["type"] == "failure")
    assert "缺少指标" in failure["text"]
    assert "退出码：0" in failure["text"]

    goal_detail = _goal_detail(client, h_member1, gid)
    assert goal_detail["best"] == [None, None, None]
    assert len(_goal_experiments(client, h_member1, gid)) == 1


def test_real_training_vanished_process_fails(client, h_member1, app, ssh_server, fast_poll):
    """无 orbit.exit 且无存活进程：第一次轮询标记 vanished，第二次按失败完成（无需真等 30 秒宽限）。"""
    env, project, _names = _bootstrap_remote_flow(
        client, h_member1, ssh_server, train_template=_TRAIN_OK, final=SUCCESS_METRICS, project_name="远端进程消失项目"
    )
    goal = create_goal(client, h_member1, project["id"], name="进程消失目标", target=[99.9, None, None], concurrency=1)
    gid = goal["id"]

    exp_dir = _exp_dir(ssh_server, project["id"], gid)
    exp_dir.mkdir(parents=True, exist_ok=True)
    (exp_dir / "train.log").write_text("epoch 1/3 loss=0.420\n", encoding="utf-8")
    remote_dir = ssh_server.remote_path("orbit", f"p{project['id']}", f"g{gid}", "exp-000001")

    # 直接构造一个「30 秒前提交、无 orbit.exit / orbit.pid」的真实实验，目标置为已暂停以免补派新实验
    with app.state.session_factory() as db:
        goal_row = db.get(Goal, gid)
        goal_row.state = "已暂停"
        exp_row = Experiment(
            firm_id=goal_row.firm_id, goal_id=gid, serial=1, kind=0, parent=0, refs_list=[], slot=1,
            device="CPU", dataset=json.loads(json.dumps(goal_row.dataset)),
            tests=json.loads(json.dumps(goal_row.tests)), prompt_snapshot="", warm=False,
            state="running", t=0, length=100, env_id=env["id"], remote_dir=remote_dir,
            remote_status="running", remote_started_at=utcnow() - timedelta(seconds=60),
        )
        db.add(exp_row)
        goal_row.serial = 1
        db.commit()
        exp_id = exp_row.id

    with app.state.session_factory() as db:
        run_tick(db, settings=app.state.settings, transport=getattr(app.state, "llm_transport", None))
    with app.state.session_factory() as db:
        exp_row = db.get(Experiment, exp_id)
        assert exp_row.state == "running"
        assert exp_row.remote_status == "vanished"
        assert "epoch 1/3 loss=0.420" in (exp_row.remote_log or "")

    with app.state.session_factory() as db:
        run_tick(db, settings=app.state.settings, transport=getattr(app.state, "llm_transport", None))
    exp = _get_experiment(client, h_member1, exp_id)
    assert exp["state"] == "completed" and exp["mode"] == "real"
    assert exp["metrics"] is None
    assert exp["result"] == "失败"
    assert exp["remote_status"] == "vanished"
    assert "进程已消失" in exp["note"]

    report = _get_report(client, h_member1, exp_id)
    assert report["mode"] == "real"
    result_section = next(section for section in report["sections"] if section["key"] == "result")
    result_blocks = result_section["blocks"]
    failure = next(block for block in result_blocks if block["type"] == "failure")
    assert failure["stage"] == "运行中 / 进程消失"
    assert "进程已消失" in failure["text"]
    log_block = next(block for block in result_blocks if block["type"] == "log")
    assert any("epoch 1/3 loss=0.420" in line for line in log_block["lines"])
    assert _goal_detail(client, h_member1, gid)["best"] == [None, None, None]


# ---------------------------------------------------------------- 取消 / 终止
def test_terminate_goal_interrupts_remote_experiment(client, h_member1, app, ssh_server, fast_poll):
    configure_agent(client, h_member1)
    env, project, _names = _bootstrap_remote_flow(
        client, h_member1, ssh_server, train_template=_TRAIN_LONG, final=None, project_name="远端终止项目"
    )
    gid = create_goal(client, h_member1, project["id"], name="终止目标", target=[99.9, None, None], concurrency=1)["id"]
    _seed_plan_idea(app, gid)
    r = client.post(f"/api/v1/goals/{gid}/start", headers=h_member1)
    assert r.status_code == 200, r.text
    started = r.json()
    assert started["state"] == "研究中" and len(started["live"]) == 1
    exp_id = started["live"][0]["id"]

    exp_dir = _exp_dir(ssh_server, project["id"], gid)

    def remote_started():
        log_path = exp_dir / "train.log"
        if not (exp_dir / "orbit.pid").is_file() or not (exp_dir / "train.pid").is_file() or not log_path.is_file():
            return False
        return "long training started" in log_path.read_text(encoding="utf-8", errors="replace")

    _wait_for(remote_started, timeout=15.0, message="远端长训练启动")
    bash_pid = int((exp_dir / "orbit.pid").read_text(encoding="utf-8").strip())
    python_pid = int((exp_dir / "train.pid").read_text(encoding="utf-8").strip())
    assert _pid_alive(python_pid)  # 确认训练进程确实在运行

    r = client.post(f"/api/v1/goals/{gid}/terminate", headers=h_member1)
    assert r.status_code == 200, r.text
    assert r.json()["state"] in ("终止中", "已终止")
    goal_detail = _wait_goal_state(client, h_member1, gid, "已终止")
    assert goal_detail["live"] == []

    exp = _get_experiment(client, h_member1, exp_id)
    assert exp["state"] == "interrupted"
    assert exp["result"] == "中断"
    assert exp["mode"] == "real"
    assert exp["remote_status"] == "cancelled"
    assert "用户终止" in exp["note"]
    assert (exp_dir / "orbit.cancelled").is_file()

    # 远端 run.sh 的 bash 进程（orbit.pid）应已被 kill
    res = remote_ssh.run(_target(ssh_server), f"if kill -0 {bash_pid} 2>/dev/null; then echo alive; else echo dead; fi")
    assert res.exit_code == 0, res.stderr
    assert res.stdout.strip() == "dead"

    if os.name != "nt":
        # Linux：setsid + kill -TERM -- -$pid 会结束整个进程组
        assert not _pid_alive(python_pid)
    elif _pid_alive(python_pid):
        # Git Bash（MSYS）下 kill 只结束 MSYS bash，Windows 的 Python 子进程可能仍在跑；
        # 这里清理掉残留进程，避免污染后续测试（真实 Linux 主机上不存在该差异）。
        _kill_pid_force(python_pid)
        assert not _pid_alive(python_pid)

    with app.state.session_factory() as db:
        exp_row = db.get(Experiment, exp_id)
        assert exp_row.env_id == env["id"]
        assert exp_row.state == "interrupted"
