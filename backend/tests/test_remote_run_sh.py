"""提交远端训练时保留工作区已有 run.sh（方案 A）。"""

from __future__ import annotations

from types import SimpleNamespace

from app.services import remote_exec


def _objects(remote_dir: str = "/data/orbit/p5/g8/exp-000006", serial: int = 6):
    project = SimpleNamespace(id=5, domain=2)
    goal = SimpleNamespace(id=8)
    exp = SimpleNamespace(
        id=123, serial=serial, device="CPU", remote_dir=remote_dir,
        env_id=None, remote_status=None, launch_state=None, remote_started_at=None,
        remote_command=None, remote_pid=None, remote_exit=None, remote_finished_at=None,
        remote_log=None, remote_log_bytes=None, remote_metrics=None, remote_check_at=None,
        workspace=None,
    )
    env = SimpleNamespace(id=1, activate_cmd="", name="trainer")
    return project, goal, exp, env


def _patch_submit(monkeypatch, *, stat_result, writes: list, runs: list):
    monkeypatch.setattr(remote_exec.training_env_svc, "target_for", lambda env, secret=None: object())
    monkeypatch.setattr(remote_exec.remote_ssh, "stat", lambda target, path: stat_result)
    monkeypatch.setattr(
        remote_exec.remote_ssh, "write_file",
        lambda target, path, content: writes.append((path, content)),
    )
    monkeypatch.setattr(
        remote_exec.remote_ssh, "run",
        lambda target, command, timeout=20.0, max_output=200_000: (
            runs.append(command) or SimpleNamespace(exit_code=0, stdout="launched\n", stderr="")
        ),
    )


def test_submit_remote_job_keeps_existing_custom_run_sh(monkeypatch):
    project, goal, exp, env = _objects()
    writes: list = []
    runs: list = []
    _patch_submit(
        monkeypatch,
        stat_result={"is_dir": False, "size": 1958, "mtime": 1.0},
        writes=writes, runs=runs,
    )

    ok = remote_exec.submit_remote_job(None, None, project, goal, exp, env)

    assert ok is True
    # 已存在工作区 run.sh：不写文件、不覆盖
    assert writes == []
    assert len(runs) == 1 and "bash run.sh" in runs[0]
    assert exp.remote_status == "submitted"
    assert exp.launch_state == "submitted"
    assert exp.remote_command == "cd /data/orbit/p5/g8/exp-000006\nbash run.sh"
    assert exp.remote_dir == "/data/orbit/p5/g8/exp-000006"


def test_submit_remote_job_generates_platform_run_sh_when_missing(monkeypatch):
    project, goal, exp, env = _objects()
    writes: list = []
    runs: list = []
    _patch_submit(monkeypatch, stat_result=None, writes=writes, runs=runs)

    ok = remote_exec.submit_remote_job(None, None, project, goal, exp, env)

    assert ok is True
    assert len(writes) == 1
    path, script = writes[0]
    assert path == "/data/orbit/p5/g8/exp-000006/run.sh"
    assert "python train.py --config config.yaml --seed 48 --device cpu --threads 8" in script
    assert "orbit.pid" in script and "orbit.exit" in script and "train.log" in script
    # 默认平台模板仍记录实际命令
    assert exp.remote_command == (
        "cd /data/orbit/p5/g8/exp-000006\n"
        "python train.py --config config.yaml --seed 48 --device cpu --threads 8"
    )
    assert len(runs) == 1 and "bash run.sh" in runs[0]


def test_submit_remote_job_ignores_empty_run_sh_and_generates_template(monkeypatch):
    project, goal, exp, env = _objects()
    writes: list = []
    runs: list = []
    _patch_submit(
        monkeypatch,
        stat_result={"is_dir": False, "size": 0, "mtime": 1.0},
        writes=writes, runs=runs,
    )

    ok = remote_exec.submit_remote_job(None, None, project, goal, exp, env)

    assert ok is True
    assert len(writes) == 1
    assert "python train.py" in writes[0][1]
    assert exp.remote_command.endswith("--threads 8")
