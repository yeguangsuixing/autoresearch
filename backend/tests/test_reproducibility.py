"""可复现性：经 SSH 在训练环境计算数据目录指纹与环境依赖快照。"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
from types import SimpleNamespace

from app.services import remote_ssh
from app.services import training_env as env_svc
from app.services.projects import (
    MANIFEST_MARKER,
    build_manifest_script,
    dataset_manifest,
    parse_manifest_output,
)
from tests.conftest import confirm_project, create_project

ENV_PAYLOAD = {
    "name": "指纹训练机",
    "host": "10.0.0.5",
    "port": 2222,
    "username": "trainer",
    "auth_type": "password",
    "password": "s3cret-pw",
    "remote_root": "/data/orbit",
    "reference_dir": "/data/ref-project",
}


def _make_tree(root: pathlib.Path) -> None:
    (root / "sub").mkdir(parents=True, exist_ok=True)
    (root / "a.txt").write_text("hello", encoding="utf-8")
    (root / "sub" / "b.bin").write_bytes(b"0123456789")


def _rows(*paths: str) -> list[list]:
    return [["主训练集", "图形", str(p), 3, 0, ""] for p in paths]


def _run_script(paths, **kwargs) -> list[dict]:
    script = build_manifest_script(paths, **kwargs)
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    return parse_manifest_output(proc.stdout)


def _extract_script(command: str) -> str:
    head = "<<'ORBIT_MANIFEST_PY'\n"
    start = command.index(head) + len(head)
    end = command.index("\nORBIT_MANIFEST_PY", start)
    return command[start:end]


def _fake_env(**overrides):
    data = {"id": 7, "owner_id": 1, "name": "训练机", "activate_cmd": ""}
    data.update(overrides)
    return SimpleNamespace(**data)


def test_manifest_script_is_stable_and_detects_changes(tmp_path):
    root = tmp_path / "data"
    _make_tree(root)

    first = _run_script([str(root)])[0]
    second = _run_script([str(root)])[0]
    assert first["exists"] is True
    assert first["file_count"] == 2 and first["total_bytes"] == 15
    assert first["hash"] and first["hash"] == second["hash"]
    assert first["truncated"] is False

    (root / "a.txt").write_text("hellO", encoding="utf-8")
    third = _run_script([str(root)])[0]
    assert third["hash"] != first["hash"]


def test_manifest_script_marks_missing_and_truncates(tmp_path):
    missing = _run_script([str(tmp_path / "not-here")])[0]
    assert missing["exists"] is False and missing["hash"] is None
    assert missing["file_count"] == 0 and missing["total_bytes"] == 0

    root = tmp_path / "many"
    root.mkdir()
    for i in range(5):
        (root / f"f{i}.txt").write_text(str(i), encoding="utf-8")
    entry = _run_script([str(root)], max_files=3)[0]
    assert entry["exists"] is True
    assert entry["file_count"] == 3 and entry["truncated"] is True
    assert entry["total_bytes"] == sum(len(str(i)) for i in range(3))


def test_manifest_without_env_returns_hint_without_local_or_ssh(tmp_path, monkeypatch):
    root = tmp_path / "data"
    _make_tree(root)

    def forbidden(*args, **kwargs):
        raise AssertionError("未绑定环境时不应访问本机或 SSH")

    monkeypatch.setattr(remote_ssh, "run", forbidden)
    monkeypatch.setattr(env_svc, "target_for", forbidden)
    entry = dataset_manifest(_rows(str(root)))[0]
    assert entry["exists"] is False and entry["hash"] is None
    assert entry["file_count"] == 0 and entry["total_bytes"] == 0
    assert entry["truncated"] is False
    assert "未绑定训练环境" in entry["remote_hint"]


def test_manifest_runs_script_over_remote_ssh(tmp_path, monkeypatch):
    root = tmp_path / "data"
    _make_tree(root)
    weird = '/tmp/x"; rm -rf / #'

    calls = []

    def fake_target_for(env, *, secret=None):
        calls.append(("target", env.id, secret))
        return SimpleNamespace(host="10.0.0.5", password="pw")

    def fake_run(target, command, *, timeout=20.0, max_output=200_000):
        calls.append(("run", command, timeout, max_output))
        script = _extract_script(command)
        proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30)
        assert proc.returncode == 0, proc.stderr
        return remote_ssh.RemoteResult(0, proc.stdout, proc.stderr)

    monkeypatch.setattr(env_svc, "target_for", fake_target_for)
    monkeypatch.setattr(remote_ssh, "run", fake_run)

    env = _fake_env(activate_cmd="source /opt/env.sh")
    settings = SimpleNamespace(fernet_secret="fernet-secret-xyz")
    entries = dataset_manifest(_rows(str(root), weird), env=env, settings=settings)

    assert calls[0] == ("target", 7, "fernet-secret-xyz")
    run_call = calls[1]
    assert run_call[1].startswith("source /opt/env.sh && python - <<'ORBIT_MANIFEST_PY'\n")
    assert json.dumps(weird) in run_call[1]
    assert run_call[2] >= 10.0 and run_call[3] == 200_000

    first = entries[0]
    assert first["name"] == "主训练集" and first["path"] == str(root)
    assert first["exists"] is True and first["remote_hint"] == ""
    assert first["file_count"] == 2 and first["total_bytes"] == 15
    assert first["hash"] and len(first["hash"]) == 32
    assert first["truncated"] is False

    second = entries[1]
    assert second["exists"] is False and second["hash"] is None
    assert second["remote_hint"] == f"远端路径不存在：{weird}"


def test_manifest_remote_failure_hides_credentials(monkeypatch):
    password = "s3cret-pw"
    private_key = "-----BEGIN KEY-----\nKEYLINE-1234567890\n-----END KEY-----"
    passphrase = "passphrase-abc123"
    target = SimpleNamespace(password=password, private_key=private_key, passphrase=passphrase)
    monkeypatch.setattr(env_svc, "target_for", lambda env, *, secret=None: target)

    def boom(*args, **kwargs):
        raise RuntimeError(f"认证失败 {password} {private_key} {passphrase}")

    monkeypatch.setattr(remote_ssh, "run", boom)
    settings = SimpleNamespace(fernet_secret="fernet-secret-xyz")
    entry = dataset_manifest(_rows("/data/train"), env=_fake_env(), settings=settings)[0]
    assert entry["exists"] is False and entry["hash"] is None
    assert entry["remote_hint"].startswith("远端校验失败：")
    for secret in (password, "KEYLINE-1234567890", passphrase, "fernet-secret-xyz"):
        assert secret not in entry["remote_hint"]

    # 脚本输出无法解析 / 非零退出码同样不抛异常
    monkeypatch.setattr(remote_ssh, "run", lambda *a, **k: remote_ssh.RemoteResult(0, "garbage", ""))
    entry = dataset_manifest(_rows("/data/train"), env=_fake_env(), settings=settings)[0]
    assert entry["exists"] is False and entry["remote_hint"].startswith("远端校验失败：")

    monkeypatch.setattr(
        remote_ssh, "run", lambda *a, **k: remote_ssh.RemoteResult(1, "", f"err {password}")
    )
    entry = dataset_manifest(_rows("/data/train"), env=_fake_env(), settings=settings)[0]
    assert entry["exists"] is False and password not in entry["remote_hint"]
    assert entry["remote_hint"].startswith("远端校验失败：")


def test_update_dataset_route_uses_remote_manifest(client, h_admin1, app, monkeypatch):
    from app.models import Project, ProjectConfigVersion

    r = client.post("/api/v1/training-envs", headers=h_admin1, json=ENV_PAYLOAD)
    assert r.status_code == 200, r.text
    env_id = r.json()["id"]
    project = create_project(client, h_admin1, name="远端指纹项目")
    pid = project["id"]
    r = client.put(f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": env_id})
    assert r.status_code == 200, r.text

    calls = []

    def fake_run(target, command, *, timeout=20.0, max_output=200_000):
        calls.append((target, command, timeout, max_output))
        payload = [{"exists": True, "file_count": 3, "total_bytes": 42, "hash": "a" * 32, "truncated": False}]
        return remote_ssh.RemoteResult(0, MANIFEST_MARKER + json.dumps(payload), "")

    monkeypatch.setattr(remote_ssh, "run", fake_run)
    r = client.put(
        f"/api/v1/projects/{pid}/datasets", headers=h_admin1,
        json={"rows": [["主训练集", "图形", "/remote/data", 3, 0, ""]]},
    )
    assert r.status_code == 200, r.text
    assert len(calls) == 1
    target, command, _timeout, _max_output = calls[0]
    assert target.host == "10.0.0.5" and target.password == "s3cret-pw"
    assert "ORBIT_MANIFEST_PY" in command and "/remote/data" in command
    with app.state.session_factory() as db:
        p = db.get(Project, pid)
        v = db.get(ProjectConfigVersion, p.current_version_id)
        assert v.dataset_manifest[0]["name"] == "主训练集"
        assert v.dataset_manifest[0]["exists"] is True
        assert v.dataset_manifest[0]["hash"] == "a" * 32


def test_confirm_modify_route_uses_remote_manifest(client, h_admin1, app, monkeypatch):
    r = client.post("/api/v1/training-envs", headers=h_admin1, json=ENV_PAYLOAD)
    assert r.status_code == 200, r.text
    env_id = r.json()["id"]
    project = create_project(client, h_admin1, name="确认走远端项目")
    pid = project["id"]
    r = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1)
    assert r.status_code == 200, r.text
    md = r.json()
    r = client.put(f"/api/v1/projects/chat-drafts/{md['id']}/training-env", headers=h_admin1, json={"env_id": env_id})
    assert r.status_code == 200, r.text

    calls = []

    def fake_run(target, command, *, timeout=20.0, max_output=200_000):
        calls.append(command)
        payload = [
            {"exists": True, "file_count": 1, "total_bytes": 5, "hash": "b" * 32, "truncated": False},
            {"exists": False, "file_count": 0, "total_bytes": 0, "hash": None, "truncated": False},
        ]
        return remote_ssh.RemoteResult(0, MANIFEST_MARKER + json.dumps(payload), "")

    monkeypatch.setattr(remote_ssh, "run", fake_run)
    project = confirm_project(client, h_admin1, md["id"])
    assert len(calls) == 1 and "ORBIT_MANIFEST_PY" in calls[0]
    manifest = project["dataset_manifest"]
    assert manifest[0]["exists"] is True and manifest[0]["hash"] == "b" * 32
    assert manifest[1]["exists"] is False and manifest[1]["hash"] is None


def test_env_lock_is_truncated_and_failure_is_silent(monkeypatch):
    big = "pkg==1.0\n" * 5000
    monkeypatch.setattr(env_svc.remote_ssh, "run", lambda *a, **k: SimpleNamespace(stdout=big, exit_code=0))
    lock = env_svc.collect_env_lock(target=None)
    assert lock is not None and len(lock) <= env_svc.ENV_LOCK_MAX_BYTES

    def boom(*a, **k):
        raise RuntimeError("ssh down")

    monkeypatch.setattr(env_svc.remote_ssh, "run", boom)
    assert env_svc.collect_env_lock(target=None) is None

    monkeypatch.setattr(env_svc.remote_ssh, "run", lambda *a, **k: SimpleNamespace(stdout="", exit_code=0))
    assert env_svc.collect_env_lock(target=None) is None


def _run_script_with_fake_clock(paths, **kwargs) -> list[dict]:
    """把脚本里的 time.monotonic 换成每次调用 +1 秒的假时钟，用于确定性地测试每目录预算。"""
    script = build_manifest_script(paths, **kwargs)
    stub = (
        "class _FakeClock:\n"
        "    def __init__(self):\n"
        "        self.value = 0.0\n"
        "    def monotonic(self):\n"
        "        self.value += 1.0\n"
        "        return self.value\n"
        "time = _FakeClock()\n"
    )
    assert script.count("import time\n") == 1
    script = script.replace("import time\n", stub, 1)
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    return parse_manifest_output(proc.stdout)


def test_manifest_script_budget_is_per_directory(tmp_path):
    # 第一个目录扫描次数多、耗尽自身预算；第二个目录应重新计时并完整扫描
    slow = tmp_path / "slow"
    slow.mkdir()
    for i in range(4):
        (slow / f"f{i}.txt").write_text(str(i), encoding="utf-8")
    fast = tmp_path / "fast"
    fast.mkdir()
    (fast / "a.txt").write_text("a", encoding="utf-8")
    (fast / "b.txt").write_text("b", encoding="utf-8")

    entries = _run_script_with_fake_clock([str(slow), str(fast)], budget_seconds=3.0)
    assert entries[0]["truncated"] is True and entries[0]["file_count"] < 4
    assert entries[1]["truncated"] is False and entries[1]["file_count"] == 2
    assert entries[1]["hash"] is not None


def _capture_manifest(monkeypatch, env, rows, **kwargs):
    calls = []
    target = SimpleNamespace(host="10.0.0.5", password="pw")

    monkeypatch.setattr(env_svc, "target_for", lambda env, *, secret=None: target)

    def fake_run(target, command, *, timeout=20.0, max_output=200_000):
        calls.append({"command": command, "timeout": timeout, "max_output": max_output})
        payload = [
            {"exists": True, "file_count": 1, "total_bytes": 1, "hash": "c" * 32, "truncated": False}
            for _ in rows
        ]
        return remote_ssh.RemoteResult(0, MANIFEST_MARKER + json.dumps(payload), "")

    monkeypatch.setattr(remote_ssh, "run", fake_run)
    entries = dataset_manifest(rows, env=env, settings=SimpleNamespace(fernet_secret="f"), **kwargs)
    assert len(calls) == 1
    return calls[0], entries


def test_manifest_uses_env_timeout_and_scales_ssh_timeout(monkeypatch):
    env = _fake_env(manifest_timeout_seconds=45.0)
    call, entries = _capture_manifest(monkeypatch, env, _rows("/d1", "/d2", "/d3"))
    assert "BUDGET_SECONDS = 45.0" in call["command"]
    assert call["timeout"] == 45.0 * 3 + 10.0
    assert all(entry["exists"] for entry in entries)


def test_manifest_budget_priority_and_ssh_timeout_limits(monkeypatch):
    # 环境未配置 / 非法值 -> 回退 3 秒
    for value in (None, 0, 121, -1, "abc"):
        env = _fake_env(manifest_timeout_seconds=value)
        call, _ = _capture_manifest(monkeypatch, env, _rows("/d1", "/d2"))
        assert "BUDGET_SECONDS = 3.0" in call["command"]
        assert call["timeout"] == 3.0 * 2 + 10.0

    # 旧环境对象没有该属性 -> 同样回退
    call, _ = _capture_manifest(monkeypatch, _fake_env(), _rows("/d1"))
    assert "BUDGET_SECONDS = 3.0" in call["command"] and call["timeout"] == 13.0

    # 显式 budget_seconds 优先于环境配置
    env = _fake_env(manifest_timeout_seconds=45.0)
    call, _ = _capture_manifest(monkeypatch, env, _rows("/d1", "/d2"), budget_seconds=7.0)
    assert "BUDGET_SECONDS = 7.0" in call["command"]
    assert call["timeout"] == 7.0 * 2 + 10.0

    # 按目录数放大，上限 600 秒；下限 10 秒
    env = _fake_env(manifest_timeout_seconds=120.0)
    call, _ = _capture_manifest(monkeypatch, env, _rows(*[f"/d{i}" for i in range(10)]))
    assert call["timeout"] == 600.0
    call, _ = _capture_manifest(monkeypatch, env, _rows("/d1"), budget_seconds=0.0)
    assert call["timeout"] == 10.0


def test_update_dataset_route_uses_env_manifest_timeout(client, h_admin1, monkeypatch):
    r = client.post(
        "/api/v1/training-envs", headers=h_admin1, json={**ENV_PAYLOAD, "manifest_timeout_seconds": 25}
    )
    assert r.status_code == 200, r.text
    env_id = r.json()["id"]
    project = create_project(client, h_admin1, name="自定义超时项目")
    pid = project["id"]
    r = client.put(f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": env_id})
    assert r.status_code == 200, r.text

    calls = []

    def fake_run(target, command, *, timeout=20.0, max_output=200_000):
        calls.append((command, timeout))
        payload = [
            {"exists": True, "file_count": 1, "total_bytes": 1, "hash": "d" * 32, "truncated": False}
            for _ in range(2)
        ]
        return remote_ssh.RemoteResult(0, MANIFEST_MARKER + json.dumps(payload), "")

    monkeypatch.setattr(remote_ssh, "run", fake_run)
    r = client.put(
        f"/api/v1/projects/{pid}/datasets", headers=h_admin1,
        json={"rows": [["主训练集", "图形", "/remote/a", 3, 0, ""], ["增强集", "合成", "/remote/b", 1, 1, "固定种子扩增"]]},
    )
    assert r.status_code == 200, r.text
    assert len(calls) == 1
    command, timeout = calls[0]
    assert "BUDGET_SECONDS = 25.0" in command
    assert timeout == 25.0 * 2 + 10.0


def test_confirm_modify_route_uses_env_manifest_timeout(client, h_admin1, monkeypatch):
    r = client.post(
        "/api/v1/training-envs", headers=h_admin1, json={**ENV_PAYLOAD, "manifest_timeout_seconds": 18}
    )
    assert r.status_code == 200, r.text
    env_id = r.json()["id"]
    project = create_project(client, h_admin1, name="确认自定义超时项目")
    pid = project["id"]
    r = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1)
    assert r.status_code == 200, r.text
    md = r.json()
    r = client.put(f"/api/v1/projects/chat-drafts/{md['id']}/training-env", headers=h_admin1, json={"env_id": env_id})
    assert r.status_code == 200, r.text

    calls = []

    def fake_run(target, command, *, timeout=20.0, max_output=200_000):
        calls.append((command, timeout))
        payload = [
            {"exists": True, "file_count": 1, "total_bytes": 5, "hash": "e" * 32, "truncated": False},
            {"exists": False, "file_count": 0, "total_bytes": 0, "hash": None, "truncated": False},
        ]
        return remote_ssh.RemoteResult(0, MANIFEST_MARKER + json.dumps(payload), "")

    monkeypatch.setattr(remote_ssh, "run", fake_run)
    confirm_project(client, h_admin1, md["id"])
    assert len(calls) == 1
    command, timeout = calls[0]
    assert "BUDGET_SECONDS = 18.0" in command
    assert timeout == 18.0 * 2 + 10.0
