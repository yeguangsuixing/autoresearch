"""运行环境资源选项（resource_options）与目标创建时的 GPU / CPU 并发校验。"""

from __future__ import annotations

from app.models import TrainingEnv
from app.services import remote_ssh, training_env
from tests.conftest import create_project

GPU_PROBE = {
    "gpus": [
        "GPU 0: NVIDIA A100-SXM4-80GB (UUID: GPU-aaa)",
        "GPU 1: NVIDIA H100 PCIe (UUID: GPU-bbb)",
    ],
    "cpu_count": 16,
}


def _make_env(client, headers, app, *, max_parallel=None, probe=None):
    payload = {
        "name": "A100 训练机", "host": "10.0.0.5", "port": 22, "username": "trainer",
        "auth_type": "password", "password": "pw", "remote_root": "/data/orbit",
        "reference_dir": "/data/ref", "max_parallel": max_parallel,
    }
    r = client.post("/api/v1/training-envs", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    env_id = r.json()["id"]
    if probe is not None:
        with app.state.session_factory() as db:
            env = db.get(TrainingEnv, env_id)
            env.last_probe = probe
            env.last_status = "ok"
            db.commit()
    return env_id


def _set_env(app, env_id, *, max_parallel=None, probe=None):
    with app.state.session_factory() as db:
        env = db.get(TrainingEnv, env_id)
        env.max_parallel = max_parallel
        env.last_probe = probe
        db.commit()


def _bind(client, headers, project_id, env_id):
    r = client.put(f"/api/v1/projects/{project_id}/training-env", headers=headers, json={"env_id": env_id})
    assert r.status_code == 200, r.text


def _goal(client, headers, project_id, **kw):
    payload = {
        "project_id": project_id, "name": "资源目标", "target": [96, None, None],
        "tests": [["基准测试集", "/data/test"]], "concurrency": 2,
    }
    payload.update(kw)
    return client.post("/api/v1/goals", headers=headers, json=payload)


# ---------------------------------------------------------------- 纯函数
def test_resource_options_sim_and_ssh_exact_structure():
    assert training_env.resource_options(None) == {
        "mode": "sim", "env_id": None, "env_name": "", "max_parallel": None, "probed": False,
        "cpu_count": None, "gpus": [], "has_gpu": False, "cpu_max": 50, "slot_max": 50,
    }

    env = TrainingEnv(
        id=7, owner_id=1, name="A100 训练机", host="10.0.0.5", port=22, username="trainer",
        auth_type="password", remote_root="/data/orbit", reference_dir="/data/ref",
        max_parallel=8, last_probe=GPU_PROBE,
    )
    assert training_env.resource_options(env) == {
        "mode": "ssh", "env_id": 7, "env_name": "A100 训练机", "max_parallel": 8, "probed": True,
        "cpu_count": 16,
        "gpus": [
            {"index": 0, "name": "NVIDIA A100-SXM4-80GB", "label": "GPU 0 · NVIDIA A100-SXM4-80GB"},
            {"index": 1, "name": "NVIDIA H100 PCIe", "label": "GPU 1 · NVIDIA H100 PCIe"},
        ],
        "has_gpu": True, "cpu_max": 8, "slot_max": 8,
    }


def test_resource_options_clamp_and_fallbacks():
    # max_parallel 夹到 1..50
    env = TrainingEnv(
        id=8, owner_id=1, name="大机器", host="h", port=22, username="u", auth_type="password",
        remote_root="/r", reference_dir="", max_parallel=100,
        last_probe={"gpus": ["GPU 0: A100"], "cpu_count": 64},
    )
    opts = training_env.resource_options(env)
    assert opts["cpu_max"] == 50 and opts["slot_max"] == 50 and opts["max_parallel"] == 100
    assert opts["cpu_count"] == 64

    # 未探测：probed False，cpu_count None，无 GPU；max_parallel 决定上限
    env2 = TrainingEnv(
        id=9, owner_id=1, name="未探测", host="h", port=22, username="u", auth_type="password",
        remote_root="/r", reference_dir="", max_parallel=None, last_probe=None,
    )
    opts2 = training_env.resource_options(env2)
    assert opts2["probed"] is False and opts2["cpu_count"] is None and opts2["gpus"] == []
    assert opts2["has_gpu"] is False and opts2["cpu_max"] == 50 and opts2["slot_max"] == 50

    # 探测到 CPU 核数但未设 max_parallel：cpu_max 按核数（夹 1..50），slot_max 50
    env3 = TrainingEnv(
        id=10, owner_id=1, name="CPU 机", host="h", port=22, username="u", auth_type="password",
        remote_root="/r", reference_dir="", max_parallel=None, last_probe={"gpus": [], "cpu_count": 12},
    )
    opts3 = training_env.resource_options(env3)
    assert opts3["probed"] is True and opts3["has_gpu"] is False
    assert opts3["cpu_count"] == 12 and opts3["cpu_max"] == 12 and opts3["slot_max"] == 50

    # cpu_count 为 0 或缺失 → None，cpu_max 回退 50
    env4 = TrainingEnv(
        id=11, owner_id=1, name="旧探测", host="h", port=22, username="u", auth_type="password",
        remote_root="/r", reference_dir="", max_parallel=None, last_probe={"gpus": ["GPU 0: A100"]},
    )
    opts4 = training_env.resource_options(env4)
    assert opts4["cpu_count"] is None and opts4["cpu_max"] == 50
    assert opts4["gpus"] == [{"index": 0, "name": "A100", "label": "GPU 0 · A100"}]


def test_probe_reports_cpu_count(monkeypatch):
    def fake_run(target, command, *, timeout=20.0, max_output=200_000):
        if command.startswith("uname -srm"):
            return remote_ssh.RemoteResult(0, "Linux 5.15 x86_64\n", "")
        if command.startswith("hostname"):
            return remote_ssh.RemoteResult(0, "gpu-node\n", "")
        if "python3 --version" in command:
            return remote_ssh.RemoteResult(0, "Python 3.11.8\n", "")
        if command.startswith("nproc"):
            return remote_ssh.RemoteResult(0, "24\n", "")
        if "nvidia-smi" in command:
            return remote_ssh.RemoteResult(0, "GPU 0: NVIDIA A100-SXM4-80GB (UUID: GPU-aaa)\n", "")
        if command.startswith("mkdir -p"):
            return remote_ssh.RemoteResult(0, "", "")
        if command.startswith("df -hP"):
            return remote_ssh.RemoteResult(0, "100G\n", "")
        if command.startswith("test -d"):
            return remote_ssh.RemoteResult(0, "", "")
        return remote_ssh.RemoteResult(0, "", "")

    monkeypatch.setattr(remote_ssh, "run", fake_run)
    target = remote_ssh.RemoteTarget(host="10.0.0.5", username="trainer", password="x")
    info = remote_ssh.probe(target, remote_root="/data/orbit", reference_dir="/data/ref")
    assert info["cpu_count"] == 24
    assert info["gpus"] == ["GPU 0: NVIDIA A100-SXM4-80GB (UUID: GPU-aaa)"]

    monkeypatch.setattr(remote_ssh, "run", lambda *a, **k: remote_ssh.RemoteResult(1, "", ""))
    info2 = remote_ssh.probe(target, remote_root="/data/orbit", reference_dir="")
    assert info2["cpu_count"] == 0


# ---------------------------------------------------------------- project_dto.resource_options
def test_project_dto_resource_options_owner_vs_shared(client, h_admin1, h_member1, app):
    p = create_project(client, h_admin1, name="资源项目")
    pid = p["id"]
    # 未绑定环境 → sim 版
    assert p["resource_options"] == training_env.resource_options(None)

    env_id = _make_env(client, h_admin1, app, max_parallel=6, probe=GPU_PROBE)
    _bind(client, h_admin1, pid, env_id)
    owner_dto = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert owner_dto["resource_options"]["mode"] == "ssh"
    assert owner_dto["resource_options"]["env_id"] == env_id
    assert owner_dto["resource_options"]["has_gpu"] is True
    assert owner_dto["resource_options"]["gpus"][0]["label"] == "GPU 0 · NVIDIA A100-SXM4-80GB"
    assert owner_dto["resource_options"]["cpu_max"] == 6 and owner_dto["resource_options"]["slot_max"] == 6

    # 共享成员：非属主返回 sim 版，不暴露环境探测细节
    r = client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})
    assert r.status_code == 200
    shared_dto = client.get(f"/api/v1/projects/{pid}", headers=h_member1).json()
    assert shared_dto["resource_options"] == training_env.resource_options(None)
    assert shared_dto["task_type"] == "vision" and shared_dto["task_type_label"] == "视觉"
    assert len(shared_dto["metric_defs"]) == 3
    assert shared_dto["test_kind_options"] == [{"value": "", "label": "普通测试集"}]


# ---------------------------------------------------------------- create_goal 资源校验
def test_create_goal_validates_gpu_slots_and_cpu_concurrency_with_env(client, h_admin1, app):
    p = create_project(client, h_admin1, name="GPU 目标项目")
    pid = p["id"]
    env_id = _make_env(client, h_admin1, app, max_parallel=2, probe=GPU_PROBE)
    _bind(client, h_admin1, pid, env_id)

    # 超出 GPU 槽位上限
    r = _goal(client, h_admin1, pid, slots=["GPU 0", "GPU 1", "GPU 0"])
    assert r.status_code == 422 and r.json()["detail"] == "GPU 并发槽位不能超过运行环境上限 2"
    # GPU 索引越界
    r = _goal(client, h_admin1, pid, slots=["GPU 2"])
    assert r.status_code == 422 and r.json()["detail"] == "所选 GPU 不在运行环境可用 GPU 范围内"
    # CPU 并发超过 cpu_max
    r = _goal(client, h_admin1, pid, concurrency=3)
    assert r.status_code == 422 and r.json()["detail"] == "并发数不能超过运行环境上限 2"
    # 合法 GPU 槽位 / CPU 并发
    r = _goal(client, h_admin1, pid, slots=["GPU 0", "GPU 1"])
    assert r.status_code == 200, r.text
    assert r.json()["slots"] == ["GPU 0", "GPU 1"] and r.json()["n"] == 2
    r = _goal(client, h_admin1, pid, concurrency=2)
    assert r.status_code == 200, r.text

    # 未探测 / 无 GPU
    _set_env(app, env_id, max_parallel=None, probe=None)
    r = _goal(client, h_admin1, pid, slots=["GPU 0"])
    assert r.status_code == 422
    assert r.json()["detail"] == "运行环境尚未探测到可用 GPU，请先在运行环境页测试连接或改用 CPU 并发"
    _set_env(app, env_id, max_parallel=None, probe={"gpus": [], "cpu_count": 8})
    r = _goal(client, h_admin1, pid, slots=["GPU 0"])
    assert r.status_code == 422
    assert r.json()["detail"] == "运行环境尚未探测到可用 GPU，请先在运行环境页测试连接或改用 CPU 并发"
    # 无 GPU 时 CPU 并发上限取探测到的核数
    r = _goal(client, h_admin1, pid, concurrency=8)
    assert r.status_code == 200, r.text
    r = _goal(client, h_admin1, pid, concurrency=9)
    assert r.status_code == 422 and r.json()["detail"] == "并发数不能超过运行环境上限 8"


def test_create_goal_unbound_env_keeps_1_to_50(client, h_admin1):
    p = create_project(client, h_admin1, name="未绑定项目")
    pid = p["id"]
    r = _goal(client, h_admin1, pid, concurrency=51)
    assert r.status_code == 422 and r.json()["detail"] == "并发数需在 1–50 之间"
    r = _goal(client, h_admin1, pid, slots=[f"GPU {i % 2}" for i in range(51)])
    assert r.status_code == 422 and r.json()["detail"] == "GPU 槽位配置错误"
    r = _goal(client, h_admin1, pid, slots=["GPU 0", "GPU 0"])
    assert r.status_code == 200, r.text
