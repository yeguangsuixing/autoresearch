"""一个实验占用多个 GPU：目标配置、槽位组预留、启动命令与 GPU 环境注入。"""
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models import CoordinatorNotice, Experiment, Goal, User
from app.services import coordinator_tools, remote_exec, sim
from tests.conftest import create_project
from tests.test_coordinator_stop import _me


def _gpu_goal(client, headers, *, name="多 GPU 目标", slots=("GPU 0", "GPU 1", "GPU 2", "GPU 3"), k=2):
    project = create_project(client, headers, name=name + "项目")
    r = client.post("/api/v1/goals", headers=headers, json={
        "project_id": project["id"], "name": name,
        "target": [99.9, None, None], "tests": [["基准测试集", "/data/test"]],
        "slots": list(slots), "gpus_per_experiment": k,
    })
    assert r.status_code == 200, r.text
    return project, r.json()


def test_goal_create_multi_gpu_validation_and_fields(client, h_admin1):
    project, goal = _gpu_goal(client, h_admin1, name="双卡目标")
    assert goal["gpus_per_experiment"] == 2
    assert goal["effective_concurrency"] == 2
    assert goal["slots"] == ["GPU 0", "GPU 1", "GPU 2", "GPU 3"]
    # 多卡组合不能混入 CPU 槽位
    r = client.post("/api/v1/goals", headers=h_admin1, json={
        "project_id": project["id"], "name": "混卡", "target": [99.9, None, None],
        "tests": [["基准测试集", "/data/test"]], "slots": ["CPU", "GPU 0"], "gpus_per_experiment": 2,
    })
    assert r.status_code == 422 and "只能包含 GPU" in r.json()["detail"]
    # 槽位数不足
    r = client.post("/api/v1/goals", headers=h_admin1, json={
        "project_id": project["id"], "name": "槽位不足", "target": [99.9, None, None],
        "tests": [["基准测试集", "/data/test"]], "slots": ["GPU 0"], "gpus_per_experiment": 2,
    })
    assert r.status_code == 422 and "至少" in r.json()["detail"]
    # 非法 K
    r = client.post("/api/v1/goals", headers=h_admin1, json={
        "project_id": project["id"], "name": "非法K", "target": [99.9, None, None],
        "tests": [["基准测试集", "/data/test"]], "slots": ["GPU 0", "GPU 1"], "gpus_per_experiment": 0,
    })
    assert r.status_code == 422
    detail = client.get(f"/api/v1/goals/{goal['id']}", headers=h_admin1).json()
    # 多卡目标的加槽菜单不再提供 CPU 槽位
    assert all(o.get("device") != "CPU" for o in detail["slot_options"])


def test_dispatch_slot_group_packs_distinct_gpus(app, h_admin1):
    g = Goal(
        firm_id=1, project_id=1, name="g", n=4, gpus_per_experiment=2,
        slots=["GPU 0", "GPU 1", "GPU 2", "GPU 3"], held=[],
    )
    first = sim.dispatch_slot_group(g, [])
    assert first == {"slot": 1, "slots": [1, 2], "devices": ["GPU 0", "GPU 1"]}
    live = [SimpleNamespace(slot=1, slot_indices=[1, 2], state="running")]
    second = sim.dispatch_slot_group(g, live)
    assert second == {"slot": 3, "slots": [3, 4], "devices": ["GPU 2", "GPU 3"]}
    live.append(SimpleNamespace(slot=3, slot_indices=[3, 4], state="running"))
    assert sim.dispatch_slot_group(g, live) is None
    # 冻结一个槽位后跳过该槽位组，选择剩余可用 GPU
    g2 = Goal(firm_id=1, project_id=1, name="g2", n=3, gpus_per_experiment=2,
              slots=["GPU 0", "GPU 1", "GPU 2"], held=[1])
    picked = sim.dispatch_slot_group(g2, [])
    assert picked["slots"] == [2, 3] and picked["devices"] == ["GPU 1", "GPU 2"]


def test_dispatch_slot_group_duplicate_gpu_not_counted_twice():
    g = Goal(firm_id=1, project_id=1, name="g", n=3, gpus_per_experiment=2,
             slots=["GPU 0", "GPU 0", "GPU 1"], held=[])
    picked = sim.dispatch_slot_group(g, [])
    assert picked == {"slot": 1, "slots": [1, 3], "devices": ["GPU 0", "GPU 1"]}
    live = [SimpleNamespace(slot=1, slot_indices=[1, 3], state="running")]
    assert sim.dispatch_slot_group(g, live) is None


def test_experiment_row_dto_and_blockers_multi(app, client, h_admin1):
    _, goal = _gpu_goal(client, h_admin1, name="两卡调度", slots=["GPU 0", "GPU 1"], k=2)
    gid = goal["id"]
    with app.state.session_factory() as db:
        g = db.get(Goal, gid)
        picked = sim.dispatch_slot_group(g, [])
        exp = sim.create_experiment_row(
            db, g, g.project, idea={"title": "双卡方向", "change": "使用 2 卡 DDP"},
            slots=picked["slots"], devices=picked["devices"], serial=1, real=False,
        )
        db.add(exp)
        db.commit()
        dto = sim.experiment_to_dto(g, exp)
        assert dto["slot"] == 1 and dto["slot_indices"] == [1, 2]
        assert dto["devices"] == ["GPU 0", "GPU 1"] and dto["gpu_count"] == 2
        blockers = sim.dispatch_blockers(db, g)
        assert any("2 卡 GPU 组" in b for b in blockers)


def test_set_gpus_per_experiment_api_and_notice(client, app, h_admin1):
    _, goal = _gpu_goal(client, h_admin1, name="改每实验卡数", slots=["GPU 0", "GPU 1", "GPU 2", "GPU 3"], k=1)
    gid = goal["id"]
    r = client.put(f"/api/v1/goals/{gid}/gpus-per-experiment", headers=h_admin1, json={"gpus_per_experiment": 2})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["gpus_per_experiment"] == 2 and body["effective_concurrency"] == 2
    assert any("调整每实验 GPU 数 1 → 2" in line for line in body["log"])
    with app.state.session_factory() as db:
        notices = db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid)).all()
        assert any("每实验 GPU 数调整为 2" in (n.text or "") for n in notices)
        g = db.get(Goal, gid)
        db.add(Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=1, kind=0, slot=1, device="GPU 0",
            slot_indices=[1, 2], devices=["GPU 0", "GPU 1"], dataset={}, tests=[],
            prompt_snapshot="", state="running", t=0, length=10,
        ))
        db.commit()
    r = client.put(f"/api/v1/goals/{gid}/gpus-per-experiment", headers=h_admin1, json={"gpus_per_experiment": 1})
    assert r.status_code == 409 and "运行中的实验" in r.json()["detail"]
    # 添加 CPU 槽位被拒绝
    r = client.patch(f"/api/v1/goals/{gid}/concurrency", headers=h_admin1, json={"delta": 1, "device": "CPU"})
    assert r.status_code == 422 and "只能添加 GPU" in r.json()["detail"]


def test_project_run_command_api_and_template_placeholders(client, h_admin1, h_admin2):
    p = create_project(client, h_admin1, name="多卡命令项目")
    template = (
        "torchrun --nproc_per_node={gpu_count} {script} --name exp-{serial} --seed {seed} "
        "--devices {devices} --cuda {cuda_visible_devices} --device {device} --cfg {config}"
    )
    r = client.put(f"/api/v1/projects/{p['id']}/run-command", headers=h_admin1, json={"command": template})
    assert r.status_code == 200, r.text
    assert r.json()["run_command"] == template
    detail = client.get(f"/api/v1/projects/{p['id']}", headers=h_admin1).json()
    assert detail["run_command"] == template
    assert client.put(
        f"/api/v1/projects/{p['id']}/run-command", headers=h_admin2, json={"command": "echo x"},
    ).status_code in (403, 404)
    assert client.put(
        f"/api/v1/projects/{p['id']}/run-command", headers=h_admin1, json={"command": "x" * 1001},
    ).status_code == 422

    project = SimpleNamespace(id=p["id"], domain=0, run_command=template)
    exp = SimpleNamespace(serial=7, device="GPU 0", devices=["GPU 0", "GPU 1"], slot_indices=[1, 2])
    command = remote_exec.build_run_command(project, exp)
    assert command == (
        "torchrun --nproc_per_node=2 train.py --name exp-7 --seed 49 "
        "--devices GPU 0,GPU 1 --cuda 0,1 --device gpu --cfg config.yaml"
    )
    env = SimpleNamespace(activate_cmd="conda activate x")
    script = remote_exec.build_run_script(env, command, exp)
    assert "export CUDA_VISIBLE_DEVICES=0,1" in script
    assert "export ORBIT_GPU_IDS=0,1" in script
    assert "export ORBIT_GPU_COUNT=2" in script
    launch = remote_exec.build_launch_command(env, "/data/orbit/exp", exp)
    assert "CUDA_VISIBLE_DEVICES=0,1" in launch and "ORBIT_GPU_COUNT=2" in launch
    # 清空后回退平台默认模板
    cleared = client.put(f"/api/v1/projects/{p['id']}/run-command", headers=h_admin1, json={"command": "  "})
    assert cleared.status_code == 200 and cleared.json()["run_command"] == ""


def test_submit_multi_gpu_requires_template_or_custom_run_sh(monkeypatch):
    project = SimpleNamespace(id=5, domain=0, run_command=None)
    goal = SimpleNamespace(id=8)
    exp = SimpleNamespace(
        id=1, serial=1, device="GPU 0", devices=["GPU 0", "GPU 1"], slot_indices=[1, 2],
        env_id=None, remote_dir="/data/orbit/p5/g8/exp-000001", remote_status=None,
        launch_state=None, remote_started_at=None, remote_command=None,
    )
    env = SimpleNamespace(id=1, activate_cmd="", name="trainer")
    monkeypatch.setattr(remote_exec.training_env_svc, "target_for", lambda env, secret=None: object())
    monkeypatch.setattr(remote_exec.remote_ssh, "stat", lambda target, path: None)
    with pytest.raises(ValueError, match="多 GPU 实验需要"):
        remote_exec.submit_remote_job(None, None, project, goal, exp, env)


def test_task_prompt_context_includes_multi_gpu(app, client, h_admin1):
    _, goal = _gpu_goal(client, h_admin1, name="任务书多卡", slots=["GPU 0", "GPU 1"], k=2)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        ctx = sim.task_prompt_context(
            g, 1, 1, 0, "GPU 0", g.dataset, False, devices=["GPU 0", "GPU 1"],
        )
        assert ctx["设备"] == "GPU 0 + GPU 1" and ctx["GPU 数"] == 2
def test_dynamic_per_experiment_gpu_count_packing():
    g = Goal(firm_id=1, project_id=1, name="g", n=4, gpus_per_experiment=2,
             slots=["GPU 0", "GPU 1", "GPU 2", "GPU 3"], held=[])
    first = sim.dispatch_slot_group(g, [], gpu_count=1)
    assert first == {"slot": 1, "slots": [1], "devices": ["GPU 0"]}
    live = [SimpleNamespace(slot=1, slot_indices=[1], state="running")]
    second = sim.dispatch_slot_group(g, live, gpu_count=2)
    assert second == {"slot": 2, "slots": [2, 3], "devices": ["GPU 1", "GPU 2"]}
    live.append(SimpleNamespace(slot=2, slot_indices=[2, 3], state="running"))
    third = sim.dispatch_slot_group(g, live, gpu_count=1)
    assert third == {"slot": 4, "slots": [4], "devices": ["GPU 3"]}
    live.append(SimpleNamespace(slot=4, slot_indices=[4], state="running"))
    assert sim.dispatch_slot_group(g, live, gpu_count=1) is None


def test_start_experiment_accepts_per_experiment_gpu_count(client, app, h_admin1, monkeypatch):
    _, goal = _gpu_goal(client, h_admin1, name="动态卡数", slots=["GPU 0", "GPU 1", "GPU 2", "GPU 3"], k=2)
    gid = goal["id"]
    with app.state.session_factory() as db:
        g = db.get(Goal, gid)
        g.state = "研究中"
        db.commit()
        user = db.get(User, _me(client, h_admin1)["id"])
    monkeypatch.setattr("app.services.dispatch_jobs.start_preparation", lambda *a, **k: None)
    direction = {"title": "单卡方向", "change": "先用 1 张卡验证"}
    with app.state.session_factory() as db:
        user = db.get(User, user.id)
        ok, msg, _ = coordinator_tools.execute(
            db, user, gid, "start_experiment",
            {"purpose": "非法卡数", "direction": direction, "gpu_count": 3},
            settings=app.state.settings, session_factory=app.state.session_factory,
        )
        assert not ok and "1–2" in msg, msg
        ok, msg, body = coordinator_tools.execute(
            db, user, gid, "start_experiment",
            {"purpose": "单卡实验", "direction": direction, "gpu_count": 1},
            settings=app.state.settings, session_factory=app.state.session_factory,
        )
        assert ok, msg
    with app.state.session_factory() as db:
        exp1 = db.scalar(select(Experiment).where(Experiment.goal_id == gid, Experiment.serial == 1))
        assert exp1.slot_indices == [1] and exp1.devices == ["GPU 0"] and exp1.gpu_count == 1
        uid = _me(client, h_admin1)["id"]
        user = db.get(User, uid)
        ok, msg, body = coordinator_tools.execute(
            db, user, gid, "start_experiment",
            {"purpose": "双卡实验", "direction": {"title": "双卡方向", "change": "再用 2 张卡"}},
            settings=app.state.settings, session_factory=app.state.session_factory,
        )
        assert ok, msg
        exp2 = db.scalar(select(Experiment).where(Experiment.goal_id == gid, Experiment.serial == 2))
        assert exp2.slot_indices == [2, 3] and exp2.devices == ["GPU 1", "GPU 2"] and exp2.gpu_count == 2
        ok, msg, body = coordinator_tools.execute(
            db, user, gid, "start_experiment",
            {"purpose": "再派双卡", "direction": {"title": "第三方向", "change": "没有足够卡"}},
            settings=app.state.settings, session_factory=app.state.session_factory,
        )
        assert ok, msg
        payload = json.loads(body)
        assert payload["added"] == 0 and any("2 卡 GPU 组" in b for b in payload["blockers"])
