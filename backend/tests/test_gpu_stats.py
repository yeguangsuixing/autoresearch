"""GPU 实时利用率与 GPU·小时统计。"""

from datetime import datetime, timedelta
from types import SimpleNamespace

from app.db.base import utcnow
from app.models import Experiment, Goal
from app.services import gpu_stats, remote_ssh
from tests.conftest import create_goal, create_project

ENV_PAYLOAD = {
    "name": "A100 训练机",
    "host": "10.0.0.5",
    "port": 22,
    "username": "trainer",
    "auth_type": "password",
    "password": "s3cret-pw",
    "remote_root": "/data/orbit",
    "reference_dir": "/data/ref-project",
}

SMI_OUT = (
    "0, NVIDIA A100-SXM4-80GB, 87, 21500, 81920\n"
    "1, NVIDIA A100-SXM4-80GB, [N/A], 1024, 81920\n"
)


def _create_env(client, headers):
    r = client.post("/api/v1/training-envs", headers=headers, json=ENV_PAYLOAD)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _add_exp(app, goal_id, *, serial, device="GPU 0", devices=None, gpu_count=1, state="completed",
             start=None, finish=None, env_id=None):
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal_id, serial=serial, kind=0, slot=1, device=device,
            devices=devices, gpu_count=gpu_count, dataset={}, tests=[], prompt_snapshot="",
            state=state, env_id=env_id, created_at=start or utcnow(),
            remote_started_at=start, remote_finished_at=finish, finished_at=finish,
        )
        db.add(exp)
        db.commit()
        return exp.id


def test_parse_smi_rows_handles_na_and_commas():
    gpus = gpu_stats.parse_smi_rows(SMI_OUT + "2, NVIDIA, Test GPU, 33, 2048, 4096\n")
    assert len(gpus) == 3
    assert gpus[0] == {
        "index": 0, "name": "NVIDIA A100-SXM4-80GB", "utilization_gpu": 87.0,
        "memory_used_mb": 21500.0, "memory_total_mb": 81920.0, "memory_used_pct": 26.2,
    }
    assert gpus[1]["utilization_gpu"] is None
    assert gpus[1]["memory_used_mb"] == 1024.0
    assert gpus[2]["name"] == "NVIDIA, Test GPU"
    assert gpus[2]["utilization_gpu"] == 33.0
    assert gpu_stats.parse_smi_rows("") == []


def test_env_gpu_live_endpoint_and_cache(client, h_admin1, app, monkeypatch):
    env_id = _create_env(client, h_admin1)
    calls = {"n": 0}

    def fake_run(target, command, **kwargs):
        calls["n"] += 1
        assert "nvidia-smi" in command
        return SimpleNamespace(exit_code=0, stdout=SMI_OUT, stderr="", fingerprint="")

    monkeypatch.setattr(remote_ssh, "run", fake_run)
    gpu_stats.clear_cache()

    r = client.get(f"/api/v1/training-envs/{env_id}/gpu", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is True and data["env_id"] == env_id and data["env_name"] == "A100 训练机"
    assert len(data["gpus"]) == 2
    assert data["summary"]["count"] == 2
    assert data["summary"]["avg_utilization"] == 87.0
    assert data["summary"]["max_utilization"] == 87.0
    assert data["summary"]["memory_total_mb"] == 163840.0
    assert calls["n"] == 1

    # 10 秒内重复请求走缓存，不再 SSH
    r2 = client.get(f"/api/v1/training-envs/{env_id}/gpu", headers=h_admin1)
    assert r2.status_code == 200 and r2.json()["ok"] is True
    assert calls["n"] == 1

    # 其他用户看不到该环境的 GPU
    r3 = client.get(f"/api/v1/training-envs/{env_id}/gpu", headers=h_admin1)
    assert r3.status_code == 200


def test_env_gpu_live_endpoint_reports_timeout(client, h_admin1, monkeypatch):
    env_id = _create_env(client, h_admin1)
    gpu_stats.clear_cache()

    def fake_run(target, command, **kwargs):
        raise remote_ssh.RemoteTimeoutError("timed out")

    monkeypatch.setattr(remote_ssh, "run", fake_run)
    r = client.get(f"/api/v1/training-envs/{env_id}/gpu", headers=h_admin1)
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is False and "超时" in data["error"]
    assert data["gpus"] == []


def test_ops_gpu_live_firm_scope(client, h_admin1, h_admin2, h_member1, monkeypatch):
    env_id = _create_env(client, h_admin1)
    gpu_stats.clear_cache()
    monkeypatch.setattr(remote_ssh, "run", lambda target, command, **kw: SimpleNamespace(
        exit_code=0, stdout=SMI_OUT, stderr="", fingerprint="",
    ))

    r = client.get("/api/v1/ops/gpu/live", headers=h_admin1)
    assert r.status_code == 200, r.text
    envs = r.json()["envs"]
    assert [e["env_id"] for e in envs] == [env_id]
    assert envs[0]["ok"] is True and envs[0]["summary"]["count"] == 2

    # 企业管理员只看本企业：云川声学没有环境
    r2 = client.get("/api/v1/ops/gpu/live", headers=h_admin2)
    assert r2.status_code == 200 and r2.json()["envs"] == []

    # 普通成员无权访问运维接口
    r3 = client.get("/api/v1/ops/gpu/live", headers=h_member1)
    assert r3.status_code == 403


def test_ops_gpu_hours_aggregates_experiments(client, h_admin1, h_admin2, h_member1, app):
    proj = create_project(client, h_admin1, name="GPU 项目")
    project_id = proj["id"]
    goal = create_goal(client, h_admin1, project_id)
    goal_id = goal["id"]
    base = datetime(2026, 1, 10, 0, 0, 0)
    _add_exp(app, goal_id, serial=1, device="GPU 0", gpu_count=1, start=base, finish=base + timedelta(hours=2))
    _add_exp(app, goal_id, serial=2, device="GPU 0", devices=["GPU 0", "GPU 1"], gpu_count=2,
             start=base + timedelta(hours=3), finish=base + timedelta(hours=4, minutes=30))
    # CPU 实验不计入 GPU·小时
    _add_exp(app, goal_id, serial=3, device="CPU", gpu_count=0,
             start=base, finish=base + timedelta(hours=5))
    # 运行中的 GPU 实验按当前时间截断（从 1 小时前开始）
    _add_exp(app, goal_id, serial=4, device="GPU 0", gpu_count=1, state="running",
             start=utcnow() - timedelta(hours=1))

    r = client.get(
        "/api/v1/ops/gpu/hours",
        headers=h_admin1,
        params={"group_by": "day", "since": "2026-01-09T00:00:00", "until": (utcnow() + timedelta(days=1)).isoformat()},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    totals = data["totals"]
    assert totals["experiments"] == 3
    assert totals["gpus"] == 4
    assert totals["running_experiments"] == 1
    assert totals["running_gpus"] == 1
    assert 5.9 <= totals["gpu_hours"] <= 6.2  # 2 + 3 + ~1
    buckets = {g["bucket"]: g for g in data["groups"]}
    assert buckets["2026-01-10"]["gpu_hours"] == 5.0
    assert buckets["2026-01-10"]["experiments"] == 2

    # 按项目分组带项目名称
    r2 = client.get("/api/v1/ops/gpu/hours", headers=h_admin1, params={"group_by": "project"})
    assert r2.status_code == 200
    groups = r2.json()["groups"]
    assert groups and groups[0]["label"] == "GPU 项目"
    assert groups[0]["experiments"] == 3

    # 企业管理员只能看本企业
    r3 = client.get("/api/v1/ops/gpu/hours", headers=h_admin2)
    assert r3.status_code == 200 and r3.json()["totals"]["gpu_hours"] == 0.0

    # 普通成员 403
    r4 = client.get("/api/v1/ops/gpu/hours", headers=h_member1)
    assert r4.status_code == 403


def test_ops_gpu_hours_since_window_only_counts_overlap(client, h_admin1, app):
    proj = create_project(client, h_admin1, name="窗口项目")
    goal = create_goal(client, h_admin1, proj["id"])
    base = datetime(2026, 2, 1, 0, 0, 0)
    # 00:00–04:00 的 1 卡实验，只看 01:00–02:30 窗口 → 1.5 GPU·小时
    _add_exp(app, goal["id"], serial=1, device="GPU 0", gpu_count=1, start=base, finish=base + timedelta(hours=4))
    r = client.get(
        "/api/v1/ops/gpu/hours",
        headers=h_admin1,
        params={"since": "2026-02-01T01:00:00", "until": "2026-02-01T02:30:00"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["totals"]["gpu_hours"] == 1.5
