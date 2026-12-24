"""overlay 依赖检测与安装：SSH stdin、探测状态判定、接口与审计。"""
from __future__ import annotations

import contextlib

import pytest
from sqlalchemy import select

from app.models import AuditLog, TrainingEnv
from app.services import remote_ssh, training_env

ENV_PAYLOAD = {
    "name": "overlay 机器",
    "host": "10.0.0.21",
    "port": 22,
    "username": "trainer",
    "auth_type": "password",
    "password": "ssh-pw",
    "remote_root": "/data/orbit",
    "reference_dir": "/data/ref",
    "workspace_mode": "overlay",
}

SUDO_PASSWORD = "sudo-pw-123"


# ---------------------------------------------------------------- fake SSH channel
class FakeChannel:
    def __init__(self) -> None:
        self.command = ""
        self.sent: list[bytes] = []
        self.write_shutdown = False
        self.send_error: Exception | None = None

    def exec_command(self, command: str) -> None:
        self.command = command

    def sendall(self, data: bytes) -> None:
        if self.send_error is not None:
            raise self.send_error
        self.sent.append(data)

    def shutdown_write(self) -> None:
        self.write_shutdown = True

    def recv_ready(self) -> bool:
        return False

    def recv_stderr_ready(self) -> bool:
        return False

    def exit_status_ready(self) -> bool:
        return True

    def recv_exit_status(self) -> int:
        return 0

    def close(self) -> None:
        pass


class FakeTransport:
    def __init__(self, channel: FakeChannel) -> None:
        self.channel = channel

    def is_active(self) -> bool:
        return True

    def open_session(self, timeout=None):  # noqa: ARG002
        return self.channel


class FakeClient:
    def __init__(self, channel: FakeChannel) -> None:
        self.channel = channel

    def get_transport(self) -> FakeTransport:
        return FakeTransport(self.channel)


def _patch_session(monkeypatch, channel: FakeChannel) -> None:
    @contextlib.contextmanager
    def fake_session(target):  # noqa: ARG001
        yield FakeClient(channel), "SHA256:test"

    monkeypatch.setattr(remote_ssh, "_session", fake_session)


def test_run_sends_stdin_and_shuts_down_write(monkeypatch):
    channel = FakeChannel()
    _patch_session(monkeypatch, channel)
    target = remote_ssh.RemoteTarget(host="h", username="u")

    result = remote_ssh.run(target, "sudo -S -p '' sh -c 'true'", stdin_text="pw-secret\n")

    assert result.exit_code == 0
    assert channel.sent == [b"pw-secret\n"]
    assert channel.write_shutdown is True
    # 密码只在 stdin，不在命令行
    assert "pw-secret" not in channel.command


def test_run_stdin_error_never_leaks_password(monkeypatch):
    channel = FakeChannel()
    channel.send_error = RuntimeError("channel write failed for pw-secret")
    _patch_session(monkeypatch, channel)
    target = remote_ssh.RemoteTarget(host="h", username="u")

    with pytest.raises(remote_ssh.RemoteError) as excinfo:
        remote_ssh.run(target, "sudo -S -p '' sh -c 'true'", stdin_text="pw-secret\n")

    message = str(excinfo.value)
    assert "pw-secret" not in message
    assert "***" in message


# ---------------------------------------------------------------- probe parsing
READY_STDOUT = """ORBIT_OS=Linux
ORBIT_UID=1000
ORBIT_FUSE=1
ORBIT_FUSE_PATH=/usr/bin/fuse-overlayfs
ORBIT_FUSERMOUNT3=1
ORBIT_SUDO=1
ORBIT_SUDO_NOPASS=0
ORBIT_PKGMGR=apt-get
ORBIT_MOUNT=1
ORBIT_ROOT_MOUNT=0
ORBIT_SUDO_MOUNT=0
"""

MISSING_NOPASS_STDOUT = """ORBIT_OS=Linux
ORBIT_UID=1000
ORBIT_FUSE=0
ORBIT_FUSE_PATH=
ORBIT_FUSERMOUNT3=0
ORBIT_SUDO=1
ORBIT_SUDO_NOPASS=1
ORBIT_PKGMGR=apt-get
ORBIT_MOUNT=0
ORBIT_ROOT_MOUNT=0
ORBIT_SUDO_MOUNT=0
"""

NEED_SUDO_STDOUT = """ORBIT_OS=Linux
ORBIT_UID=1000
ORBIT_FUSE=0
ORBIT_FUSE_PATH=
ORBIT_FUSERMOUNT3=0
ORBIT_SUDO=1
ORBIT_SUDO_NOPASS=0
ORBIT_PKGMGR=dnf
ORBIT_MOUNT=0
ORBIT_ROOT_MOUNT=0
ORBIT_SUDO_MOUNT=0
"""

UNSUPPORTED_STDOUT = """ORBIT_OS=Linux
ORBIT_UID=1000
ORBIT_FUSE=0
ORBIT_FUSE_PATH=
ORBIT_FUSERMOUNT3=0
ORBIT_SUDO=0
ORBIT_SUDO_NOPASS=0
ORBIT_PKGMGR=
ORBIT_MOUNT=0
ORBIT_ROOT_MOUNT=0
ORBIT_SUDO_MOUNT=0
"""

FUSE_FAIL_STDOUT = """ORBIT_OS=Linux
ORBIT_UID=1000
ORBIT_FUSE=1
ORBIT_FUSE_PATH=/usr/bin/fuse-overlayfs
ORBIT_FUSERMOUNT3=1
ORBIT_SUDO=0
ORBIT_SUDO_NOPASS=0
ORBIT_PKGMGR=apt-get
ORBIT_MOUNT=0
ORBIT_ROOT_MOUNT=0
ORBIT_SUDO_MOUNT=0
"""

ROOT_FALLBACK_STDOUT = """ORBIT_OS=Linux
ORBIT_UID=0
ORBIT_FUSE=0
ORBIT_FUSE_PATH=
ORBIT_FUSERMOUNT3=0
ORBIT_SUDO=0
ORBIT_SUDO_NOPASS=0
ORBIT_PKGMGR=apt-get
ORBIT_MOUNT=0
ORBIT_ROOT_MOUNT=1
ORBIT_SUDO_MOUNT=0
"""


class FakeEnv:
    id = 101
    host = "10.0.0.21"
    port = 22
    username = "trainer"
    auth_type = "password"
    password_enc = None
    private_key_enc = None
    passphrase_enc = None
    host_key_fp = None
    overlay = None


def _probe(monkeypatch, stdout: str) -> dict:
    monkeypatch.setattr(
        training_env.remote_ssh,
        "run",
        lambda *args, **kwargs: remote_ssh.RemoteResult(exit_code=0, stdout=stdout, stderr=""),
    )
    env = FakeEnv()
    result = training_env.probe_overlay(env)
    assert env.overlay == result
    return result


def test_probe_overlay_ready_with_fuse(monkeypatch):
    result = _probe(monkeypatch, READY_STDOUT)
    assert result["status"] == "ready"
    assert result["fuse_installed"] is True
    assert result["fuse_path"] == "/usr/bin/fuse-overlayfs"
    assert result["mount_ok"] is True
    assert result["fallback_mount"] == ""
    assert result["checked_at"]


def test_probe_overlay_missing_with_passwordless_sudo(monkeypatch):
    result = _probe(monkeypatch, MISSING_NOPASS_STDOUT)
    assert result["status"] == "missing"
    assert result["fuse_installed"] is False
    assert result["sudo_nopass"] is True
    assert result["package_manager"] == "apt-get"


def test_probe_overlay_need_sudo(monkeypatch):
    result = _probe(monkeypatch, NEED_SUDO_STDOUT)
    assert result["status"] == "need_sudo"
    assert result["sudo"] is True and result["sudo_nopass"] is False


def test_probe_overlay_unsupported(monkeypatch):
    result = _probe(monkeypatch, UNSUPPORTED_STDOUT)
    assert result["status"] == "unsupported"
    assert "包管理器" in result["detail"]


def test_probe_overlay_fuse_mount_failure_is_error(monkeypatch):
    result = _probe(monkeypatch, FUSE_FAIL_STDOUT)
    assert result["status"] == "error"
    assert "挂载测试失败" in result["detail"]


def test_probe_overlay_root_mount_fallback_ready(monkeypatch):
    result = _probe(monkeypatch, ROOT_FALLBACK_STDOUT)
    assert result["status"] == "ready"
    assert result["fallback_mount"] == "root"
    assert result["is_root"] is True


def test_probe_overlay_failure_is_structured(monkeypatch):
    def boom(*args, **kwargs):  # noqa: ARG001
        raise remote_ssh.RemoteAuthError("认证失败：bad password")

    monkeypatch.setattr(training_env.remote_ssh, "run", boom)
    env = FakeEnv()
    result = training_env.probe_overlay(env)
    assert result["status"] == "error"
    assert "认证失败" in result["detail"]
    assert env.overlay["status"] == "error"


# ---------------------------------------------------------------- API
def _create_env(client, headers) -> int:
    r = client.post("/api/v1/training-envs", headers=headers, json=ENV_PAYLOAD)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _fake_run_sequence(monkeypatch, *, first_probe: str, final_probe: str, install_exit: int = 0,
                       install_output: str = "installed\n"):
    """按调用顺序返回：第一次 probe -> 安装命令 -> 第二次 probe。记录安装调用的 kwargs。"""
    state = {"probe_calls": 0, "install_calls": []}

    def fake_run(target, command, **kwargs):  # noqa: ARG001
        if "install" in command or "add --no-cache" in command or "pacman -Sy" in command:
            state["install_calls"].append({"command": command, "kwargs": kwargs})
            return remote_ssh.RemoteResult(exit_code=install_exit, stdout=install_output, stderr="")
        state["probe_calls"] += 1
        stdout = first_probe if state["probe_calls"] == 1 else final_probe
        return remote_ssh.RemoteResult(exit_code=0, stdout=stdout, stderr="")

    monkeypatch.setattr(training_env.remote_ssh, "run", fake_run)
    return state


def test_check_endpoint_saves_overlay_and_invalidates_on_target_change(client, h_admin1, app, monkeypatch):
    env_id = _create_env(client, h_admin1)
    monkeypatch.setattr(
        training_env.remote_ssh,
        "run",
        lambda *args, **kwargs: remote_ssh.RemoteResult(exit_code=0, stdout=READY_STDOUT, stderr=""),
    )

    r = client.post(f"/api/v1/training-envs/{env_id}/overlay/check", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is True and data["overlay"]["status"] == "ready"

    with app.state.session_factory() as db:
        env = db.get(TrainingEnv, env_id)
        assert env.overlay and env.overlay["status"] == "ready"

    # 改用户名 -> 连接目标变化，旧探测结果清空
    r = client.put(f"/api/v1/training-envs/{env_id}", headers=h_admin1, json={"username": "other"})
    assert r.status_code == 200, r.text
    assert r.json()["overlay"]["status"] == "unknown"
    with app.state.session_factory() as db:
        assert db.get(TrainingEnv, env_id).overlay is None


def test_install_ready_skips_install(client, h_admin1, monkeypatch):
    env_id = _create_env(client, h_admin1)
    state = _fake_run_sequence(monkeypatch, first_probe=READY_STDOUT, final_probe=READY_STDOUT)

    r = client.post(f"/api/v1/training-envs/{env_id}/overlay/install", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is True
    assert data["installed"] is False
    assert data["need_sudo_password"] is False
    assert data["message"] == "overlay 依赖已就绪"
    assert state["install_calls"] == []


def test_install_needs_sudo_password(client, h_admin1, app, monkeypatch):
    env_id = _create_env(client, h_admin1)
    state = _fake_run_sequence(monkeypatch, first_probe=NEED_SUDO_STDOUT, final_probe=NEED_SUDO_STDOUT)

    r = client.post(f"/api/v1/training-envs/{env_id}/overlay/install", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is False
    assert data["need_sudo_password"] is True
    assert "需要 sudo 密码" in data["message"]
    assert state["install_calls"] == []
    with app.state.session_factory() as db:
        assert db.get(TrainingEnv, env_id).overlay["status"] == "need_sudo"


def test_install_with_password_uses_stdin_and_never_leaks(client, h_admin1, app, monkeypatch):
    env_id = _create_env(client, h_admin1)
    state = _fake_run_sequence(
        monkeypatch,
        first_probe=NEED_SUDO_STDOUT,
        final_probe=READY_STDOUT,
        install_output=f"reading password {SUDO_PASSWORD}\ninstalled\n",
    )

    r = client.post(
        f"/api/v1/training-envs/{env_id}/overlay/install",
        headers=h_admin1,
        json={"sudo_password": SUDO_PASSWORD},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is True and data["installed"] is True
    assert data["overlay"]["status"] == "ready"
    assert len(state["install_calls"]) == 1
    call = state["install_calls"][0]
    assert "sudo -S" in call["command"]
    assert call["kwargs"]["stdin_text"] == SUDO_PASSWORD + "\n"
    assert SUDO_PASSWORD not in call["command"]
    assert SUDO_PASSWORD not in r.text
    assert "***" in data["output_tail"]

    with app.state.session_factory() as db:
        env = db.get(TrainingEnv, env_id)
        assert env.overlay["status"] == "ready"
        logs = db.scalars(select(AuditLog).where(AuditLog.action == "env.overlay.install")).all()
        assert len(logs) == 1
        detail = logs[0].detail
        assert set(detail) == {"env_id", "ok", "installed", "sudo_used", "status"}
        assert detail["sudo_used"] is True and detail["ok"] is True
        assert SUDO_PASSWORD not in str(detail)


def test_install_failure_message_and_audit_without_password(client, h_admin1, app, monkeypatch):
    env_id = _create_env(client, h_admin1)
    _fake_run_sequence(
        monkeypatch,
        first_probe=NEED_SUDO_STDOUT,
        final_probe=NEED_SUDO_STDOUT,
        install_exit=1,
        install_output=f"sudo: {SUDO_PASSWORD}\nSorry, try again.\n",
    )

    r = client.post(
        f"/api/v1/training-envs/{env_id}/overlay/install",
        headers=h_admin1,
        json={"sudo_password": SUDO_PASSWORD},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is False
    assert "sudo 密码错误" in data["message"]
    assert SUDO_PASSWORD not in r.text
    assert "***" in data["output_tail"]

    with app.state.session_factory() as db:
        logs = db.scalars(select(AuditLog).where(AuditLog.action == "env.overlay.install")).all()
        assert logs and SUDO_PASSWORD not in str(logs[-1].detail)


def test_overlay_endpoints_only_owner(client, h_admin1, h_admin2):
    env_id = _create_env(client, h_admin1)
    for path in (f"/api/v1/training-envs/{env_id}/overlay/check", f"/api/v1/training-envs/{env_id}/overlay/install"):
        r = client.post(path, headers=h_admin2, json={})
        assert r.status_code == 404, r.text


def test_overlay_column_present():
    assert "overlay" in {c.name for c in TrainingEnv.__table__.columns}
