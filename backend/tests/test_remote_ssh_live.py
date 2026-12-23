"""``app.services.remote_ssh`` 的真实传输层集成测试。

通过本地 :class:`tests.fake_ssh.FakeSSHServer`（paramiko 服务端模式，127.0.0.1 随机端口）
走真实的 SSH/SFTP 协议：exec 由本机 Git bash 执行，SFTP 映射到每个测试独立的临时根目录。
"""

from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("ORBIT_TEST_SSH") != "1",
    reason="需要真实 SSH 训练机：设置 ORBIT_TEST_SSH=1 后再运行",
)

import shlex
import socket
import stat as stat_mod
import threading
import time
from io import StringIO

import paramiko
import pytest

from app.services import remote_ssh
from tests.fake_ssh import FakeSSHServer, find_bash


@pytest.fixture(autouse=True)
def _reset_connection_cache():
    remote_ssh.close_all()
    yield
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
        server.stop()


def _target(server: FakeSSHServer, **overrides) -> remote_ssh.RemoteTarget:
    params = {
        "host": server.host,
        "port": server.port,
        "username": server.username,
        "auth_type": "password",
        "password": server.password,
    }
    params.update(overrides)
    return remote_ssh.RemoteTarget(**params)


def _paramiko_client(server: FakeSSHServer, **overrides) -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    kwargs = {
        "hostname": server.host,
        "port": server.port,
        "username": server.username,
        "password": server.password,
        "look_for_keys": False,
        "allow_agent": False,
        "timeout": 8,
    }
    kwargs.update(overrides)
    client.connect(**kwargs)
    return client


def _rsa_pem(key: paramiko.RSAKey) -> str:
    buf = StringIO()
    key.write_private_key(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- run
def test_run_stdout_stderr_exit_code(ssh_server):
    target = _target(ssh_server)
    result = remote_ssh.run(target, "echo out-1; echo err-1 >&2; exit 7")
    assert result.exit_code == 7
    assert result.stdout == "out-1\n"
    assert result.stderr == "err-1\n"
    assert result.truncated is False
    assert result.fingerprint.startswith("SHA256:")
    assert "=" not in result.fingerprint

    ok = remote_ssh.run(target, "echo ok")
    assert ok.exit_code == 0
    assert ok.stdout.strip() == "ok"
    assert ok.stderr == ""
    assert ok.fingerprint == result.fingerprint


def test_sftp_and_bash_share_remote_root(ssh_server):
    target = _target(ssh_server)
    remote_dir = ssh_server.remote_path("shared")
    sftp_file = f"{remote_dir}/from-sftp.txt"
    remote_ssh.write_file(target, sftp_file, "sftp-内容\n")

    res = remote_ssh.run(target, f"cd {shlex.quote(remote_dir)} && cat from-sftp.txt")
    assert res.exit_code == 0, res.stderr
    assert res.stdout == "sftp-内容\n"

    bash_file = f"{remote_dir}/from-bash.txt"
    res = remote_ssh.run(target, f"printf 'bash-data' > {shlex.quote(bash_file)}")
    assert res.exit_code == 0, res.stderr
    assert remote_ssh.read_file(target, bash_file) == b"bash-data"
    # 远端根目录就是本机临时目录：本地也能看到 SFTP 写入的文件
    assert (ssh_server.root / "shared" / "from-sftp.txt").read_text(encoding="utf-8") == "sftp-内容\n"


def test_run_output_truncation(ssh_server):
    target = _target(ssh_server)
    result = remote_ssh.run(target, "head -c 5000 /dev/zero | tr '\\0' 'a'", max_output=128)
    assert result.exit_code == 0, result.stderr
    assert result.truncated is True
    assert result.stdout == "a" * 128
    assert len(result.stdout) + len(result.stderr) == 128

    mixed = remote_ssh.run(target, "printf 'out'; printf 'err' >&2", max_output=4)
    assert mixed.truncated is True
    assert len(mixed.stdout) + len(mixed.stderr) == 4

    untruncated = remote_ssh.run(target, "printf 'out'; printf 'err' >&2", max_output=64)
    assert untruncated.truncated is False
    assert untruncated.stdout == "out"
    assert untruncated.stderr == "err"


def test_run_large_output(ssh_server):
    target = _target(ssh_server)
    start = time.monotonic()
    result = remote_ssh.run(target, "head -c 300000 /dev/zero | tr '\\0' 'z'", max_output=150_000)
    elapsed = time.monotonic() - start
    assert result.exit_code == 0, result.stderr
    assert result.truncated is True
    assert len(result.stdout) == 150_000
    assert elapsed < 15


def test_run_timeout(ssh_server):
    target = _target(ssh_server)
    start = time.monotonic()
    with pytest.raises(remote_ssh.RemoteTimeoutError):
        remote_ssh.run(target, "sleep 3", timeout=0.5)
    elapsed = time.monotonic() - start
    assert 0.4 <= elapsed < 2.5

    # 超时只关闭该通道：连接可继续复用，服务端会终止超时命令的子进程
    result = remote_ssh.run(target, "echo after-timeout")
    assert result.exit_code == 0
    assert result.stdout.strip() == "after-timeout"

    deadline = time.monotonic() + 3.0
    while ssh_server.active_process_count() > 0 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert ssh_server.active_process_count() == 0


# ---------------------------------------------------------------- SFTP 往返
def test_file_roundtrip(ssh_server):
    target = _target(ssh_server)
    path = ssh_server.remote_path("nested", "dir", "data.bin")
    payload = bytes(range(256)) * 8
    remote_ssh.write_file(target, path, payload)  # 父目录不存在，由 write_file 经 run mkdir -p 创建

    info = remote_ssh.stat(target, path)
    assert info is not None
    assert info["is_dir"] is False
    assert info["size"] == len(payload)
    assert info["mtime"] > 0

    parent = remote_ssh.stat(target, ssh_server.remote_path("nested", "dir"))
    assert parent is not None and parent["is_dir"] is True

    assert remote_ssh.read_file(target, path) == payload
    assert remote_ssh.read_file(target, path, max_bytes=17) == payload[:17]
    assert remote_ssh.read_range(target, path) == payload
    assert remote_ssh.read_range(target, path, offset=100, max_bytes=50) == payload[100:150]
    assert remote_ssh.read_range(target, path, offset=len(payload) - 10, max_bytes=100) == payload[-10:]
    assert remote_ssh.read_range(target, path, offset=len(payload) + 5, max_bytes=10) == b""

    remote_ssh.write_file(target, ssh_server.remote_path("nested", "dir", "a.txt"), "hello")
    remote_ssh.write_file(target, ssh_server.remote_path("nested", "dir", "b.txt"), "world!")
    listing = remote_ssh.listdir(target, ssh_server.remote_path("nested", "dir"))
    assert listing == [
        {"name": "a.txt", "is_dir": False, "size": 5},
        {"name": "b.txt", "is_dir": False, "size": 6},
        {"name": "data.bin", "is_dir": False, "size": len(payload)},
    ]
    nested = remote_ssh.listdir(target, ssh_server.remote_path("nested"))
    assert [(item["name"], item["is_dir"]) for item in nested] == [("dir", True)]


def test_write_file_overwrite_and_str(ssh_server):
    target = _target(ssh_server)
    path = ssh_server.remote_path("overwrite.txt")
    remote_ssh.write_file(target, path, "first-longer-content")
    assert remote_ssh.read_file(target, path) == b"first-longer-content"
    remote_ssh.write_file(target, path, "short")
    assert remote_ssh.read_file(target, path) == b"short"
    remote_ssh.write_file(target, path, "中文\n")
    assert remote_ssh.read_file(target, path) == "中文\n".encode()


def test_missing_paths(ssh_server):
    target = _target(ssh_server)
    remote_ssh.write_file(target, ssh_server.remote_path("exists", "keep.txt"), "x")
    missing_paths = [
        ssh_server.remote_path("exists", "missing.bin"),
        ssh_server.remote_path("no-such-dir"),
        f"{ssh_server.remote_path('no-such-dir')}/deep/missing.bin",
    ]
    for missing in missing_paths:
        assert remote_ssh.read_range(target, missing, offset=0, max_bytes=16) == b""
        assert remote_ssh.read_range(target, missing, offset=4, max_bytes=16) == b""
        assert remote_ssh.stat(target, missing) is None
        with pytest.raises(remote_ssh.RemoteError):
            remote_ssh.read_file(target, missing)
    with pytest.raises(remote_ssh.RemoteError):
        remote_ssh.listdir(target, ssh_server.remote_path("no-such-dir"))


def test_sftp_minimal_operations(ssh_server):
    client = _paramiko_client(ssh_server)
    try:
        sftp = client.open_sftp()
        try:
            base = ssh_server.remote_path("ops")
            sftp.mkdir(base)
            info = sftp.stat(base)
            assert stat_mod.S_ISDIR(info.st_mode)

            file_one = f"{base}/one.txt"
            with sftp.open(file_one, "wb") as handle:
                handle.write(b"abc")
            assert sftp.stat(file_one).st_size == 3
            assert sftp.normalize(file_one).lower() == file_one.lower()

            file_two = f"{base}/two.txt"
            sftp.rename(file_one, file_two)
            assert sftp.stat(file_two).st_size == 3
            with pytest.raises(IOError):
                sftp.stat(file_one)

            # rename 非破坏性：目标已存在时失败
            file_three = f"{base}/three.txt"
            with sftp.open(file_three, "wb") as handle:
                handle.write(b"xyz")
            with pytest.raises(IOError):
                sftp.rename(file_three, file_two)

            sftp.remove(file_two)
            sftp.remove(file_three)
            sftp.rmdir(base)
            with pytest.raises(IOError):
                sftp.stat(base)
        finally:
            sftp.close()
    finally:
        client.close()


def test_sftp_rejects_paths_outside_root(ssh_server):
    client = _paramiko_client(ssh_server)
    try:
        sftp = client.open_sftp()
        try:
            outside = str(ssh_server.root.parent / "outside.txt").replace("\\", "/")
            with pytest.raises(IOError):
                sftp.stat(outside)
            with pytest.raises(IOError):
                sftp.stat("../outside.txt")
            with pytest.raises(IOError):
                sftp.open(outside, "wb")
            assert not (ssh_server.root.parent / "outside.txt").exists()
        finally:
            sftp.close()
    finally:
        client.close()


# ---------------------------------------------------------------- 认证
def test_auth_password_failure(ssh_server):
    with pytest.raises(remote_ssh.RemoteAuthError):
        remote_ssh.run(_target(ssh_server, password="wrong-password"), "echo hi")
    with pytest.raises(remote_ssh.RemoteAuthError):
        remote_ssh.run(_target(ssh_server, username="nobody"), "echo hi")
    with pytest.raises(remote_ssh.RemoteAuthError):
        remote_ssh.run(_target(ssh_server, password=None), "echo hi")


def test_auth_public_key(ssh_server):
    key = paramiko.RSAKey.generate(2048)
    pem = _rsa_pem(key)
    assert pem.startswith("-----BEGIN RSA PRIVATE KEY-----")
    reloaded = paramiko.RSAKey.from_private_key(StringIO(pem))
    assert reloaded.get_base64() == key.get_base64()

    ssh_server.add_user("orbit-key", pubkey=key)
    target = _target(ssh_server, username="orbit-key", auth_type="key", password=None, private_key=pem)
    result = remote_ssh.run(target, "echo key-ok")
    assert result.exit_code == 0, result.stderr
    assert result.stdout.strip() == "key-ok"
    assert result.fingerprint.startswith("SHA256:")

    other = paramiko.RSAKey.generate(2048)
    bad_target = _target(
        ssh_server,
        username="orbit-key",
        auth_type="key",
        password=None,
        private_key=_rsa_pem(other),
        cache_key="orbit-key-wrong-key",
    )
    with pytest.raises(remote_ssh.RemoteAuthError):
        remote_ssh.run(bad_target, "echo nope")


def test_auth_invalid_private_key(ssh_server):
    ssh_server.add_user("orbit-key", pubkey=paramiko.RSAKey.generate(2048))
    target = _target(
        ssh_server,
        username="orbit-key",
        auth_type="key",
        password=None,
        private_key="not-a-valid-private-key",
        cache_key="orbit-key-invalid-pem",
    )
    with pytest.raises(remote_ssh.RemoteAuthError):
        remote_ssh.run(target, "echo hi")


# ---------------------------------------------------------------- 主机指纹
def test_host_fingerprint_lifecycle(ssh_server):
    fingerprint = remote_ssh.fetch_host_fingerprint(_target(ssh_server))
    assert fingerprint.startswith("SHA256:")
    assert "=" not in fingerprint
    assert fingerprint == ssh_server.fingerprint

    first = remote_ssh.run(_target(ssh_server), "echo first")
    assert first.exit_code == 0
    assert first.fingerprint == fingerprint

    remote_ssh.close_all()
    same = remote_ssh.run(_target(ssh_server, host_key_fp=fingerprint), "echo second")
    assert same.exit_code == 0
    assert same.fingerprint == fingerprint

    # 缺少 SHA256: 前缀也能匹配（normalize_fingerprint）
    remote_ssh.close_all()
    stripped = remote_ssh.run(
        _target(ssh_server, host_key_fp=fingerprint.split(":", 1)[1]), "echo third"
    )
    assert stripped.exit_code == 0
    assert stripped.fingerprint == fingerprint

    wrong = _target(ssh_server, host_key_fp="SHA256:" + "A" * 43, cache_key="wrong-host-key")
    with pytest.raises(remote_ssh.RemoteHostKeyError):
        remote_ssh.run(wrong, "echo nope")

    remote_ssh.close_all()
    again = remote_ssh.run(_target(ssh_server), "echo after-close-all")
    assert again.exit_code == 0
    assert again.fingerprint == fingerprint


# ---------------------------------------------------------------- probe
def test_probe_environment(ssh_server):
    (ssh_server.root / "ref-project").mkdir(parents=True, exist_ok=True)
    remote_root = ssh_server.remote_path("probe-root")
    reference_remote = ssh_server.remote_path("ref-project")
    target = _target(ssh_server)

    info = remote_ssh.probe(
        target, remote_root=remote_root, reference_dir=reference_remote, activate_cmd="true"
    )
    assert info["hostname"]
    assert info["os"]
    assert info["python"]
    assert isinstance(info["gpus"], list)
    assert info["disk_free"]
    assert info["remote_root_writable"] is True
    assert info["reference_dir_exists"] is True
    assert info["activate_ok"] is True
    assert info["activate_error"] == ""
    assert info["fingerprint"].startswith("SHA256:")

    stat_root = remote_ssh.stat(target, remote_root)
    assert stat_root is not None and stat_root["is_dir"] is True

    fingerprint = remote_ssh.fetch_host_fingerprint(_target(ssh_server))
    assert info["fingerprint"] == fingerprint

    missing = remote_ssh.probe(
        target,
        remote_root=remote_root,
        reference_dir=ssh_server.remote_path("does-not-exist"),
        activate_cmd=None,
    )
    assert missing["reference_dir_exists"] is False
    assert missing["activate_ok"] is True
    assert missing["activate_error"] == ""
    assert missing["fingerprint"] == info["fingerprint"] == fingerprint


# ---------------------------------------------------------------- 服务器生命周期
def test_server_stop_releases_resources(tmp_path, bash_path):
    root = tmp_path / "remote"
    root.mkdir()
    server = FakeSSHServer(root, bash=bash_path).start()
    port = server.port
    assert port > 0
    target = remote_ssh.RemoteTarget(
        host=server.host,
        port=port,
        username=server.username,
        auth_type="password",
        password=server.password,
    )
    assert remote_ssh.run(target, "echo alive").exit_code == 0
    remote_ssh.close_all()
    server.stop()

    assert server.active_process_count() == 0
    leftover = [t.name for t in threading.enumerate() if t.name.startswith("fake-ssh-") and t.is_alive()]
    assert leftover == []
    # 监听 socket 已关闭，端口不再接受连接
    with pytest.raises(OSError):
        socket.create_connection((server.host, port), timeout=1.0).close()
