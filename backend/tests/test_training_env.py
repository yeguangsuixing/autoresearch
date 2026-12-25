import os
import shlex
import shutil
import subprocess

import paramiko
import pytest

from app.core.security import decrypt_secret
from app.models import ConversationDraft, Experiment, Project, TrainingEnv
from app.services import remote_ssh, training_env
from tests.conftest import create_project

ENV_PAYLOAD = {
    "name": "A100 训练机",
    "host": "10.0.0.5",
    "port": 22,
    "username": "trainer",
    "auth_type": "password",
    "password": "s3cret-pw",
    "remote_root": "/data/orbit",
    "reference_dir": "/data/ref-project",
    "activate_cmd": "source /opt/conda/etc/profile.d/conda.sh && conda activate train",
    "max_parallel": 2,
    "note": "内网机",
}


def _create_env(client, headers, **overrides):
    payload = dict(ENV_PAYLOAD)
    payload.update(overrides)
    return client.post("/api/v1/training-envs", headers=headers, json=payload)


def test_model_columns_present():
    assert TrainingEnv.__tablename__ == "training_envs"
    assert {"env_id"} <= {c.name for c in Project.__table__.columns}
    assert {"env_id"} <= {c.name for c in ConversationDraft.__table__.columns}
    exp_cols = {c.name for c in Experiment.__table__.columns}
    assert {
        "env_id", "remote_dir", "remote_pid", "remote_status", "remote_exit", "remote_started_at",
        "remote_finished_at", "remote_command", "remote_log", "remote_log_bytes", "remote_metrics",
        "remote_check_at",
    } <= exp_cols


def test_training_env_crud_and_secrets_hidden(client, h_admin1, app):
    r = _create_env(client, h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    env_id = data["id"]
    assert data["name"] == "A100 训练机" and data["host"] == "10.0.0.5" and data["port"] == 22
    assert data["username"] == "trainer" and data["auth_type"] == "password"
    assert data["has_password"] is True and data["has_private_key"] is False
    assert data["remote_root"] == "/data/orbit" and data["reference_dir"] == "/data/ref-project"
    assert data["activate_cmd"].startswith("source /opt/conda") and data["max_parallel"] == 2
    assert data["host_key_fp"] is None and data["last_status"] is None and data["last_probe"] is None
    assert data["created_at"] and data["updated_at"]
    for bad_key in ("password", "password_enc", "private_key", "private_key_enc", "passphrase", "passphrase_enc"):
        assert bad_key not in data
    assert "s3cret-pw" not in r.text

    secret = app.state.settings.fernet_secret
    with app.state.session_factory() as db:
        env = db.get(TrainingEnv, env_id)
        assert env.password_enc and "s3cret-pw" not in env.password_enc
        assert decrypt_secret(env.password_enc, secret) == "s3cret-pw"
        assert env.owner_id is not None
        target = training_env.target_for(env, secret=secret)
        assert target.password == "s3cret-pw" and target.auth_type == "password"
        assert target.host == "10.0.0.5" and target.username == "trainer" and target.port == 22
        assert target.host_key_fp is None and target.cache_key == f"env:{env_id}"

    # 列表 / 单个
    r = client.get("/api/v1/training-envs", headers=h_admin1)
    assert r.status_code == 200
    items = r.json()["items"]
    assert [i["id"] for i in items] == [env_id]
    assert "s3cret-pw" not in r.text
    r = client.get(f"/api/v1/training-envs/{env_id}", headers=h_admin1)
    assert r.status_code == 200 and r.json()["id"] == env_id

    # 更新时不传密码 / 传空字符串 -> 保留旧密码
    r = client.put(f"/api/v1/training-envs/{env_id}", headers=h_admin1, json={"name": "改名后的机器"})
    assert r.status_code == 200 and r.json()["name"] == "改名后的机器"
    r = client.put(f"/api/v1/training-envs/{env_id}", headers=h_admin1, json={"password": "", "max_parallel": None})
    assert r.status_code == 200 and r.json()["has_password"] is True and r.json()["max_parallel"] is None
    with app.state.session_factory() as db:
        env = db.get(TrainingEnv, env_id)
        assert decrypt_secret(env.password_enc, secret) == "s3cret-pw"
        assert env.name == "改名后的机器"

    # 传新密码 -> 覆盖
    r = client.put(f"/api/v1/training-envs/{env_id}", headers=h_admin1, json={"password": "new-pw-2"})
    assert r.status_code == 200 and "new-pw-2" not in r.text
    with app.state.session_factory() as db:
        env = db.get(TrainingEnv, env_id)
        assert decrypt_secret(env.password_enc, secret) == "new-pw-2"

    # 切换为密钥认证：需要私钥，切换后清理 password_enc
    r = client.put(f"/api/v1/training-envs/{env_id}", headers=h_admin1, json={"auth_type": "key"})
    assert r.status_code == 422 and "私钥" in r.json()["detail"]
    private_key = "-----BEGIN OPENSSH PRIVATE KEY-----\nFAKEKEYDATA\n-----END OPENSSH PRIVATE KEY-----"
    r = client.put(
        f"/api/v1/training-envs/{env_id}", headers=h_admin1,
        json={"auth_type": "key", "private_key": private_key, "passphrase": "key-pass"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["auth_type"] == "key" and body["has_private_key"] is True and body["has_password"] is False
    assert "FAKEKEYDATA" not in r.text and "key-pass" not in r.text
    with app.state.session_factory() as db:
        env = db.get(TrainingEnv, env_id)
        assert env.password_enc is None
        assert decrypt_secret(env.private_key_enc, secret) == private_key.strip()
        assert decrypt_secret(env.passphrase_enc, secret) == "key-pass"
        target = training_env.target_for(env, secret=secret)
        assert target.private_key == private_key.strip() and target.passphrase == "key-pass"
        assert target.password is None

    # 密钥认证不传私钥也不传口令 -> 保留原私钥；口令为空保持原值
    r = client.put(f"/api/v1/training-envs/{env_id}", headers=h_admin1, json={"private_key": "", "passphrase": ""})
    assert r.status_code == 200 and r.json()["has_private_key"] is True
    with app.state.session_factory() as db:
        env = db.get(TrainingEnv, env_id)
        assert decrypt_secret(env.private_key_enc, secret) == private_key.strip()
        assert decrypt_secret(env.passphrase_enc, secret) == "key-pass"

    # 删除
    r = client.delete(f"/api/v1/training-envs/{env_id}", headers=h_admin1)
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert client.get("/api/v1/training-envs", headers=h_admin1).json()["items"] == []
    assert client.get(f"/api/v1/training-envs/{env_id}", headers=h_admin1).status_code == 404
    with app.state.session_factory() as db:
        assert db.get(TrainingEnv, env_id) is None


def test_training_env_validation(client, h_admin1):
    # 缺少必填项 / 非法认证方式 / 非法端口 / 非法并发数
    cases = [
        ({"name": "x", "host": "h", "username": "u", "auth_type": "password"}, "密码"),
        ({"name": "x", "host": "h", "username": "u", "auth_type": "key"}, "私钥"),
        ({"name": "x", "host": "h", "username": "u", "auth_type": "token", "password": "p"}, "认证方式"),
        ({"name": "", "host": "h", "username": "u", "password": "p"}, "名称"),
        ({"name": "x", "host": "", "username": "u", "password": "p"}, "主机"),
        ({"name": "x", "host": "h", "username": "", "password": "p"}, "用户名"),
        ({"name": "x", "host": "h", "username": "u", "password": "p", "port": 70000}, "端口"),
        ({"name": "x", "host": "h", "username": "u", "password": "p", "max_parallel": 0}, "并发"),
    ]
    for payload, keyword in cases:
        r = client.post("/api/v1/training-envs", headers=h_admin1, json=payload)
        assert r.status_code == 422, (payload, r.text)
        assert keyword in r.json()["detail"], (payload, r.json())
    # 默认值
    r = client.post("/api/v1/training-envs", headers=h_admin1, json={
        "name": "默认值机器", "host": "10.0.0.7", "username": "u", "password": "p",
    })
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["port"] == 22 and data["auth_type"] == "password"
    assert data["remote_root"] == "/tmp/orbit" and data["reference_dir"] == ""
    assert data["manifest_timeout_seconds"] is None


def test_manifest_timeout_seconds_configurable(client, h_admin1, app):
    # 创建时可保存，并随查询 / 列表返回
    r = _create_env(client, h_admin1, manifest_timeout_seconds=12.5)
    assert r.status_code == 200, r.text
    env_id = r.json()["id"]
    assert r.json()["manifest_timeout_seconds"] == 12.5
    assert client.get(f"/api/v1/training-envs/{env_id}", headers=h_admin1).json()["manifest_timeout_seconds"] == 12.5
    assert client.get("/api/v1/training-envs", headers=h_admin1).json()["items"][0]["manifest_timeout_seconds"] == 12.5

    # 边界 1 / 120 秒合法
    for value in (1, 120):
        r = client.put(
            f"/api/v1/training-envs/{env_id}", headers=h_admin1, json={"manifest_timeout_seconds": value}
        )
        assert r.status_code == 200, r.text
        assert r.json()["manifest_timeout_seconds"] == float(value)

    # 0 / 121 / 负数 / 非数字 -> 422，且不覆盖已保存值
    for bad in (0, 121, -5, 0.5, "abc", {"a": 1}):
        r = client.put(
            f"/api/v1/training-envs/{env_id}", headers=h_admin1, json={"manifest_timeout_seconds": bad}
        )
        assert r.status_code == 422, (bad, r.text)
    assert client.get(f"/api/v1/training-envs/{env_id}", headers=h_admin1).json()["manifest_timeout_seconds"] == 120.0

    # 创建时传非法值同样 422
    for bad in (0, 121, "abc"):
        r = _create_env(client, h_admin1, manifest_timeout_seconds=bad)
        assert r.status_code == 422, (bad, r.text)

    # 清空为 null
    r = client.put(
        f"/api/v1/training-envs/{env_id}", headers=h_admin1, json={"manifest_timeout_seconds": None}
    )
    assert r.status_code == 200 and r.json()["manifest_timeout_seconds"] is None
    with app.state.session_factory() as db:
        assert db.get(TrainingEnv, env_id).manifest_timeout_seconds is None

    # 服务层：空字符串也视为留空
    assert training_env._validate_manifest_timeout("") is None
    assert training_env._validate_manifest_timeout(None) is None


def test_training_env_isolation(client, h_admin1, h_admin2, h_member1):
    e1 = _create_env(client, h_admin1).json()
    env_path = f"/api/v1/training-envs/{e1['id']}"
    for headers in (h_admin2, h_member1):
        assert client.get("/api/v1/training-envs", headers=headers).json()["items"] == []
        assert client.get(env_path, headers=headers).status_code == 404
        assert client.put(env_path, headers=headers, json={"name": "篡改"}).status_code == 404
        assert client.delete(env_path, headers=headers).status_code == 404
        assert client.post(f"{env_path}/test", headers=headers).status_code == 404
    # 未登录
    assert client.get("/api/v1/training-envs").status_code == 401


def test_project_binding_and_unbinding(client, h_admin1, h_admin2, h_member1, app):
    project = create_project(client, h_admin1, name="远端训练项目")
    pid = project["id"]
    e1 = _create_env(client, h_admin1).json()
    e2 = _create_env(client, h_admin2, name="别人的环境", host="10.0.0.9").json()

    r = client.put(f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": e1["id"]})
    assert r.status_code == 200 and r.json() == {"ok": True, "env_id": e1["id"]}
    with app.state.session_factory() as db:
        assert db.get(Project, pid).env_id == e1["id"]

    # 绑定他人的环境 -> 404，原绑定不变
    r = client.put(f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": e2["id"]})
    assert r.status_code == 404
    with app.state.session_factory() as db:
        assert db.get(Project, pid).env_id == e1["id"]

    # 他人（不同企业）不可见项目 -> 404
    r = client.put(f"/api/v1/projects/{pid}/training-env", headers=h_admin2, json={"env_id": e2["id"]})
    assert r.status_code == 404

    # 同企业共享后非 owner 成员可见但不可改 -> 403
    r = client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})
    assert r.status_code == 200
    r = client.put(f"/api/v1/projects/{pid}/training-env", headers=h_member1, json={"env_id": e1["id"]})
    assert r.status_code == 403

    # 解绑
    r = client.put(f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": None})
    assert r.status_code == 200 and r.json() == {"ok": True, "env_id": None}
    with app.state.session_factory() as db:
        assert db.get(Project, pid).env_id is None

    # 删除环境时自动解绑项目
    r = client.put(f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": e1["id"]})
    assert r.json()["env_id"] == e1["id"]
    assert client.delete(f"/api/v1/training-envs/{e1['id']}", headers=h_admin1).json() == {"ok": True}
    with app.state.session_factory() as db:
        assert db.get(Project, pid).env_id is None


def test_probe_parses_with_monkeypatched_run(monkeypatch):
    calls = []

    def fake_run(target, command, *, timeout=20.0, max_output=200_000):
        calls.append(command)
        if command.startswith("uname -srm"):
            return remote_ssh.RemoteResult(0, "Linux 5.15.0-91-generic x86_64\n", "", "SHA256:FP1")
        if command.startswith("hostname"):
            return remote_ssh.RemoteResult(0, "gpu-node-01\n", "")
        if "python3 --version" in command:
            return remote_ssh.RemoteResult(0, "Python 3.11.8\n", "")
        if "nproc" in command:
            return remote_ssh.RemoteResult(0, "16\n", "")
        if "nvidia-smi" in command:
            return remote_ssh.RemoteResult(
                0,
                "GPU 0: NVIDIA A100-SXM4-80GB (UUID: GPU-aaa)\nGPU 1: NVIDIA A100-SXM4-80GB (UUID: GPU-bbb)\n",
                "",
            )
        if command.startswith("mkdir -p"):
            return remote_ssh.RemoteResult(0, "", "")
        if command.startswith("df -hP"):
            return remote_ssh.RemoteResult(0, "1.2T\n", "")
        if command.startswith("test -d"):
            return remote_ssh.RemoteResult(0, "", "")
        if command.endswith("&& python --version"):
            return remote_ssh.RemoteResult(0, "Python 3.11.8\n", "")
        raise AssertionError("unexpected command: " + command)

    monkeypatch.setattr(remote_ssh, "run", fake_run)
    target = remote_ssh.RemoteTarget(host="10.0.0.5", username="trainer", password="x")
    info = remote_ssh.probe(
        target,
        remote_root="/data/my orbit",
        reference_dir="/data/ref project",
        activate_cmd="source /opt/env.sh",
    )
    assert info["fingerprint"] == "SHA256:FP1"
    assert info["os"] == "Linux 5.15.0-91-generic x86_64"
    assert info["hostname"] == "gpu-node-01"
    assert info["python"] == "Python 3.11.8"
    assert info["gpus"] == [
        "GPU 0: NVIDIA A100-SXM4-80GB (UUID: GPU-aaa)",
        "GPU 1: NVIDIA A100-SXM4-80GB (UUID: GPU-bbb)",
    ]
    assert info["disk_free"] == "1.2T"
    assert info["remote_root_writable"] is True
    assert info["reference_dir_exists"] is True
    assert info["activate_ok"] is True and info["activate_error"] == ""
    joined = "\n".join(calls)
    assert shlex.quote("/data/my orbit") in joined
    assert shlex.quote("/data/ref project") in joined
    assert "source /opt/env.sh && python --version" in joined


def test_probe_failures_and_optional_activate(monkeypatch):
    def fake_run(target, command, *, timeout=20.0, max_output=200_000):
        if command.startswith("uname -srm"):
            return remote_ssh.RemoteResult(0, "Linux 6.1 aarch64\n", "")
        if command.startswith("hostname"):
            return remote_ssh.RemoteResult(1, "", "hostname: not found")
        if "python3 --version" in command:
            return remote_ssh.RemoteResult(0, "python not found\n", "")
        if "nproc" in command:
            return remote_ssh.RemoteResult(1, "", "")
        if "nvidia-smi" in command:
            return remote_ssh.RemoteResult(0, "", "")
        if command.startswith("mkdir -p"):
            return remote_ssh.RemoteResult(1, "", "mkdir: cannot create directory: Permission denied")
        if command.startswith("df -hP"):
            return remote_ssh.RemoteResult(1, "", "df: no such file")
        if command.startswith("test -d"):
            return remote_ssh.RemoteResult(1, "", "")
        if command.endswith("&& python --version"):
            return remote_ssh.RemoteResult(1, "", "bash: conda: command not found")
        raise AssertionError("unexpected command: " + command)

    monkeypatch.setattr(remote_ssh, "run", fake_run)
    target = remote_ssh.RemoteTarget(host="10.0.0.5", username="trainer", password="x", host_key_fp="SHA256:STORED")
    info = remote_ssh.probe(target, remote_root="/srv/orbit", reference_dir="/srv/ref", activate_cmd="conda activate env")
    assert info["fingerprint"] == "SHA256:STORED"
    assert info["hostname"] == "" and info["python"] == "" and info["gpus"] == []
    assert info["disk_free"] == ""
    assert info["remote_root_writable"] is False and info["reference_dir_exists"] is False
    assert info["activate_ok"] is False and "conda" in info["activate_error"]

    info2 = remote_ssh.probe(target, remote_root="/srv/orbit", reference_dir="", activate_cmd=None)
    assert info2["activate_ok"] is True and info2["activate_error"] == ""
    assert info2["reference_dir_exists"] is False


def test_probe_gpu_command_has_wsl_fallback_and_parses_gtx970(monkeypatch):
    """SSH 非交互会话 PATH 不含 nvidia-smi 时，探针通过 /usr/lib/wsl/lib 兜底并解析出 GPU 行。"""
    command = remote_ssh._GPU_PROBE_COMMAND
    # 先查 PATH，再按常见路径兜底；命令保持 POSIX sh 兼容（不能用 bash 专属 [[ ]]）
    assert "command -v nvidia-smi" in command
    assert "/usr/lib/wsl/lib/nvidia-smi" in command
    assert "/usr/local/nvidia/bin/nvidia-smi" in command
    assert '"$SMI" -L' in command
    assert "[[" not in command

    def fake_run(target, cmd, *, timeout=20.0, max_output=200_000):
        if cmd.startswith("uname -srm"):
            return remote_ssh.RemoteResult(0, "Linux 6.6.87.2-microsoft-standard-WSL2 x86_64\n", "")
        if cmd.startswith("hostname"):
            return remote_ssh.RemoteResult(0, "wsl-host\n", "")
        if "python3 --version" in cmd:
            return remote_ssh.RemoteResult(0, "Python 3.12.3\n", "")
        if "nproc" in cmd:
            return remote_ssh.RemoteResult(0, "8\n", "")
        if "nvidia-smi" in cmd:
            assert cmd == command
            # 模拟远端 PATH 中没有 nvidia-smi、只有 /usr/lib/wsl/lib/nvidia-smi 可执行
            return remote_ssh.RemoteResult(
                0,
                "GPU 0: NVIDIA GeForce GTX 970 (UUID: GPU-d3acaab5-b5e5-4178-6a97-ec36db3e0086)\n",
                "",
            )
        if cmd.startswith("mkdir -p"):
            return remote_ssh.RemoteResult(0, "", "")
        if cmd.startswith("df -hP"):
            return remote_ssh.RemoteResult(0, "45G\n", "")
        if cmd.startswith("test -d"):
            return remote_ssh.RemoteResult(0, "", "")
        raise AssertionError("unexpected command: " + cmd)

    monkeypatch.setattr(remote_ssh, "run", fake_run)
    target = remote_ssh.RemoteTarget(host="127.0.0.1", port=2222, username="orbit", password="x")
    info = remote_ssh.probe(target, remote_root="/home/orbit/orbit", reference_dir="")
    assert info["gpus"] == [
        "GPU 0: NVIDIA GeForce GTX 970 (UUID: GPU-d3acaab5-b5e5-4178-6a97-ec36db3e0086)"
    ]
    assert training_env.parse_probe_gpus(info["gpus"]) == [
        {"index": 0, "name": "NVIDIA GeForce GTX 970", "label": "GPU 0 · NVIDIA GeForce GTX 970"}
    ]


@pytest.mark.skipif(os.name == "nt", reason="需要本机 POSIX sh 才能实际执行探针命令")
def test_gpu_probe_command_shell_semantics(tmp_path):
    """在 POSIX sh 下实际执行探针：PATH 优先、WSL 路径兜底、均不存在时静默返回空。"""
    sh = shutil.which("sh")
    if not sh:
        pytest.skip("本机没有 POSIX sh")

    wsl_stub = tmp_path / "wsl-nvidia-smi"
    wsl_stub.write_text(
        "#!/bin/sh\necho 'GPU 0: NVIDIA GeForce GTX 970 (UUID: GPU-wsl)'\n", encoding="utf-8"
    )
    wsl_stub.chmod(0o755)
    # 把 WSL 兜底路径替换为临时可执行桩，其余命令保持原样
    command = remote_ssh._GPU_PROBE_COMMAND.replace(
        "/usr/lib/wsl/lib/nvidia-smi", shlex.quote(str(wsl_stub))
    )
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    env = {"PATH": str(empty_bin), "HOME": str(tmp_path)}

    fallback = subprocess.run(
        [sh, "-c", command], env=env, capture_output=True, text=True, check=False
    )
    assert fallback.returncode == 0
    assert fallback.stdout.splitlines() == ["GPU 0: NVIDIA GeForce GTX 970 (UUID: GPU-wsl)"]

    # PATH 中有 nvidia-smi 时优先使用 PATH 中的版本（普通 Linux 探测行为不变）
    path_bin = tmp_path / "path-bin"
    path_bin.mkdir()
    path_stub = path_bin / "nvidia-smi"
    path_stub.write_text(
        "#!/bin/sh\necho 'GPU 0: NVIDIA A100-SXM4-80GB (UUID: GPU-path)'\n", encoding="utf-8"
    )
    path_stub.chmod(0o755)
    preferred = subprocess.run(
        [sh, "-c", command],
        env={"PATH": f"{path_bin}{os.pathsep}{empty_bin}", "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert preferred.returncode == 0
    assert preferred.stdout.splitlines() == ["GPU 0: NVIDIA A100-SXM4-80GB (UUID: GPU-path)"]

    # 任何候选都不存在时输出为空且退出码 0
    command_none = remote_ssh._GPU_PROBE_COMMAND.replace(
        "/usr/lib/wsl/lib/nvidia-smi", "/nonexistent/nvidia-smi"
    ).replace("/usr/local/nvidia/bin/nvidia-smi", "/nonexistent/nvidia-smi-2")
    missing = subprocess.run(
        [sh, "-c", command_none], env=env, capture_output=True, text=True, check=False
    )
    assert missing.returncode == 0
    assert missing.stdout == ""


def test_connection_records_fingerprint_and_rejects_change(client, h_admin1, app, monkeypatch):
    env_id = _create_env(client, h_admin1).json()["id"]
    probe_payload = {
        "fingerprint": "SHA256:FP-GOOD", "hostname": "h", "os": "Linux", "python": "Python 3.11",
        "gpus": ["GPU 0: A100"], "disk_free": "10G", "remote_root_writable": True,
        "reference_dir_exists": True, "activate_ok": True, "activate_error": "",
    }
    seen_targets = []

    def good_probe(target, *, remote_root, reference_dir, activate_cmd=None):
        seen_targets.append(target)
        return dict(probe_payload)

    monkeypatch.setattr(remote_ssh, "probe", good_probe)
    r = client.post(f"/api/v1/training-envs/{env_id}/test", headers=h_admin1)
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["ok"] is True and res["fingerprint"] == "SHA256:FP-GOOD"
    assert res["env"]["host_key_fp"] == "SHA256:FP-GOOD"
    assert res["env"]["last_status"] == "ok" and res["env"]["last_error"] is None
    assert res["env"]["last_check_at"] is not None
    assert res["env"]["last_probe"]["python"] == "Python 3.11"
    assert "s3cret-pw" not in r.text
    assert seen_targets[0].host_key_fp is None
    assert seen_targets[0].password == "s3cret-pw"
    assert seen_targets[0].cache_key == f"env:{env_id}"

    # 之后用已存指纹构造 target；probe 抛指纹变化错误 -> ok false，不覆盖原指纹
    def mismatch_probe(target, *, remote_root, reference_dir, activate_cmd=None):
        seen_targets.append(target)
        assert target.host_key_fp == "SHA256:FP-GOOD"
        raise remote_ssh.RemoteHostKeyError("远端主机指纹已变化：期望 SHA256:FP-GOOD，实际 SHA256:EVIL")

    monkeypatch.setattr(remote_ssh, "probe", mismatch_probe)
    r = client.post(f"/api/v1/training-envs/{env_id}/test", headers=h_admin1)
    assert r.status_code == 200
    res = r.json()
    assert res["ok"] is False and "指纹" in res["message"]
    assert res["fingerprint"] == "SHA256:FP-GOOD"
    assert res["env"]["host_key_fp"] == "SHA256:FP-GOOD"
    assert res["env"]["last_status"] == "error" and "指纹" in res["env"]["last_error"]
    assert seen_targets[1].host_key_fp == "SHA256:FP-GOOD"

    # probe 未抛异常但返回的指纹不一致 -> 仍然判失败且保留原指纹
    def sneaky_probe(target, *, remote_root, reference_dir, activate_cmd=None):
        return {**probe_payload, "fingerprint": "SHA256:EVIL"}

    monkeypatch.setattr(remote_ssh, "probe", sneaky_probe)
    r = client.post(f"/api/v1/training-envs/{env_id}/test", headers=h_admin1)
    res = r.json()
    assert res["ok"] is False and "指纹" in res["message"]
    assert res["env"]["host_key_fp"] == "SHA256:FP-GOOD"

    # 修改 host 会清空旧指纹，下次测试重新记录
    r = client.put(f"/api/v1/training-envs/{env_id}", headers=h_admin1, json={"host": "10.0.0.66"})
    assert r.status_code == 200 and r.json()["host_key_fp"] is None
    monkeypatch.setattr(remote_ssh, "probe", good_probe)
    res = client.post(f"/api/v1/training-envs/{env_id}/test", headers=h_admin1).json()
    assert res["ok"] is True and res["env"]["host_key_fp"] == "SHA256:FP-GOOD"


def test_connection_errors_never_500(client, h_admin1, app, monkeypatch):
    env_id = _create_env(client, h_admin1).json()["id"]

    def auth_fail(target, **kwargs):
        raise remote_ssh.RemoteAuthError("SSH 认证失败，请检查用户名和密码")

    monkeypatch.setattr(remote_ssh, "probe", auth_fail)
    r = client.post(f"/api/v1/training-envs/{env_id}/test", headers=h_admin1)
    assert r.status_code == 200
    res = r.json()
    assert res["ok"] is False and "认证失败" in res["message"]
    assert res["env"]["last_status"] == "error"

    def timeout_fail(target, **kwargs):
        raise remote_ssh.RemoteTimeoutError("连接远端超时")

    monkeypatch.setattr(remote_ssh, "probe", timeout_fail)
    res = client.post(f"/api/v1/training-envs/{env_id}/test", headers=h_admin1).json()
    assert res["ok"] is False and "超时" in res["message"]

    # 凭据无法解密 -> ok false（不抛 500）
    with app.state.session_factory() as db:
        env = db.get(TrainingEnv, env_id)
        env.password_enc = "not-a-valid-fernet-token"
        db.commit()
    res = client.post(f"/api/v1/training-envs/{env_id}/test", headers=h_admin1).json()
    assert res["ok"] is False and "解密" in res["message"]


def test_env_dir_exists_uses_stat(monkeypatch):
    env = TrainingEnv(
        id=1, owner_id=1, name="n", host="h", port=22, username="u", auth_type="password",
        password_enc="", remote_root="/data/orbit", reference_dir="", updated_at=None, created_at=None,
    )
    seen = []

    def fake_stat(target, path):
        seen.append(path)
        return {"is_dir": path == "/data/orbit", "size": 0, "mtime": 0.0}

    monkeypatch.setattr(remote_ssh, "stat", fake_stat)
    secret = "orbit-dev-fernet-secret-change-me-0123456789"
    assert training_env.env_dir_exists(env, "/data/orbit", secret=secret) is True
    assert training_env.env_dir_exists(env, "/data/other", secret=secret) is False
    assert training_env.env_dir_exists(env, "", secret=secret) is False
    assert seen == ["/data/orbit", "/data/other"]


def test_draft_response_includes_env(client, h_admin1, h_admin2, app):
    r = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"})
    assert r.status_code == 200 and r.json()["env"] is None
    draft_id = r.json()["id"]

    e1 = _create_env(client, h_admin1).json()
    e2 = _create_env(client, h_admin2, name="他人环境", host="10.0.0.9").json()
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft_id)
        d.env_id = e1["id"]
        db.commit()

    r = client.get(f"/api/v1/projects/chat-drafts/{draft_id}", headers=h_admin1)
    assert r.status_code == 200
    assert r.json()["env"] == {
        "id": e1["id"], "name": e1["name"], "host": e1["host"], "port": 22,
        "username": "trainer", "remote_root": "/data/orbit", "reference_dir": "/data/ref-project",
    }
    assert "s3cret-pw" not in r.text

    # 草稿指向他人环境时不展示
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft_id)
        d.env_id = e2["id"]
        db.commit()
    r = client.get(f"/api/v1/projects/chat-drafts/{draft_id}", headers=h_admin1)
    assert r.json()["env"] is None

    # 项目绑定了环境：modify 草稿自身未绑定 env_id 时回退显示项目环境
    project = create_project(client, h_admin1, name="绑定环境的项目")
    pid = project["id"]
    assert client.put(
        f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": e1["id"]},
    ).status_code == 200
    r = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["project_id"] == pid and data["env"]["id"] == e1["id"]


def test_fingerprint_format_and_match():
    key = paramiko.RSAKey.generate(2048)
    fp = remote_ssh._key_fingerprint(key)
    assert fp.startswith("SHA256:")
    body = fp.split(":", 1)[1]
    assert "=" not in body
    assert remote_ssh.fingerprints_match(fp, fp)
    assert remote_ssh.fingerprints_match(None, fp)
    assert remote_ssh.fingerprints_match("", fp)
    assert remote_ssh.fingerprints_match(body, fp)
    assert not remote_ssh.fingerprints_match("SHA256:other", fp)


def test_close_cache_entry():
    remote_ssh._entries["env:424242"] = remote_ssh._Entry()
    remote_ssh.close(424242)
    assert "env:424242" not in remote_ssh._entries
    remote_ssh._entries["custom-key"] = remote_ssh._Entry()
    remote_ssh.close_all()
    assert remote_ssh._entries == {}
