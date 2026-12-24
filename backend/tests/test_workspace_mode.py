"""训练环境工作目录模式：auto / overlay / worktree / copy。"""
from app.models import Experiment, Goal, TrainingEnv
from app.services import remote_ssh, workspace
from tests.conftest import create_goal, create_project

ENV_PAYLOAD = {
    "name": "模式环境",
    "host": "10.0.0.9",
    "port": 22,
    "username": "trainer",
    "auth_type": "password",
    "password": "s3cret-pw",
    "remote_root": "/data/orbit",
    "reference_dir": "/data/ref-project",
}


def test_workspace_mode_candidates():
    assert workspace.workspace_mode_candidates("auto") == ["overlay", "copy"]
    assert workspace.workspace_mode_candidates("overlay") == ["overlay"]
    assert workspace.workspace_mode_candidates("worktree") == ["worktree"]
    assert workspace.workspace_mode_candidates("copy") == ["copy"]
    assert workspace.workspace_mode_candidates("hardlink") == ["overlay", "copy"]
    assert workspace.workspace_mode_candidates(None) == ["overlay", "copy"]
    assert workspace.workspace_mode_candidates("") == ["overlay", "copy"]


def test_remote_scripts_cover_expected_commands():
    overlay = workspace.remote_overlay_script("/data/orbit/p1/g2/exp-1", "/data/ref")
    assert "fuse-overlayfs" in overlay
    assert "mount -t overlay" in overlay
    assert "upperdir=" in overlay and "lowerdir=" in overlay
    assert "ORBIT_WS_MODE=overlay" in overlay

    worktree = workspace.remote_worktree_script("/data/orbit/p1/g2/exp-1", "/data/ref")
    assert "worktree add --detach" in worktree
    assert "ORBIT_WS_MODE=worktree" in worktree
    assert "ORBIT_WS_BASE=" in worktree

    seed = workspace.remote_seed_script("/data/orbit/p1/g2/exp-1", "/data/ref", ["data/dict.bin", "assets/*.json"])
    assert "patterns=(" in seed and "data/dict.bin" in seed and "assets/*.json" in seed
    assert "ORBIT_SEED_WHITELIST" in seed
    assert "cp --" in seed


def test_env_workspace_mode_roundtrip(client, h_admin1):
    r = client.post("/api/v1/training-envs", headers=h_admin1, json={**ENV_PAYLOAD, "workspace_mode": "worktree"})
    assert r.status_code == 200, r.text
    env = r.json()
    assert env["workspace_mode"] == "worktree"

    r = client.put(f"/api/v1/training-envs/{env['id']}", headers=h_admin1, json={"workspace_mode": "overlay"})
    assert r.status_code == 200, r.text
    assert r.json()["workspace_mode"] == "overlay"

    r = client.post("/api/v1/training-envs", headers=h_admin1, json=ENV_PAYLOAD)
    assert r.status_code == 200, r.text
    assert r.json()["workspace_mode"] == "auto"

    bad = {**ENV_PAYLOAD, "name": "非法模式环境", "workspace_mode": "hardlink"}
    r = client.post("/api/v1/training-envs", headers=h_admin1, json=bad)
    assert r.status_code == 422


def test_env_seed_allowlist(client, h_admin1):
    r = client.post(
        "/api/v1/training-envs",
        headers=h_admin1,
        json={**ENV_PAYLOAD, "name": "白名单环境", "seed_allowlist": ["./data/dict.bin", " assets/*.json "]},
    )
    assert r.status_code == 200, r.text
    env = r.json()
    assert env["seed_allowlist"] == ["data/dict.bin", "assets/*.json"]

    r = client.put(f"/api/v1/training-envs/{env['id']}", headers=h_admin1, json={"seed_allowlist": []})
    assert r.status_code == 200, r.text
    assert r.json()["seed_allowlist"] == []

    for bad in ("not-a-list", ["../etc/passwd"], [f"f{i}" for i in range(21)]):
        r = client.post(
            "/api/v1/training-envs",
            headers=h_admin1,
            json={**ENV_PAYLOAD, "name": "非法白名单环境", "seed_allowlist": bad},
        )
        assert r.status_code == 422, (bad, r.text)


def _fake_remote(monkeypatch, *, overlay_ok: bool):
    calls: list[str] = []
    files: dict[str, str] = {}

    def fake_run(target, command, *, timeout=20.0, max_output=200_000):
        calls.append(command)
        if "fuse-overlayfs" in command:
            if overlay_ok:
                return remote_ssh.RemoteResult(0, "ORBIT_WS_MODE=overlay\n", "", "SHA256:FP")
            return remote_ssh.RemoteResult(5, "ORBIT_WS_ERROR=overlay unavailable\n", "", "SHA256:FP")
        if "worktree add --detach" in command:
            return remote_ssh.RemoteResult(0, "ORBIT_WS_MODE=worktree\nORBIT_WS_BASE=abc123\n", "", "SHA256:FP")
        if "ORBIT_SEED_COPIED" in command:
            return remote_ssh.RemoteResult(
                0,
                "ORBIT_SEED_COPIED=2\nORBIT_SEED_BYTES=20\nORBIT_SEED_SKIPPED_BIG=0\nORBIT_SEED_TRUNCATED=0\n",
                "",
                "SHA256:FP",
            )
        return remote_ssh.RemoteResult(0, "", "", "SHA256:FP")

    def fake_write_file(target, path, content):
        files[path] = content

    monkeypatch.setattr(remote_ssh, "run", fake_run)
    monkeypatch.setattr(remote_ssh, "write_file", fake_write_file)
    return calls, files


def _prepare_remote_workspace(app, client, headers, *, workspace_mode: str):
    r = client.post(
        "/api/v1/training-envs",
        headers=headers,
        json={**ENV_PAYLOAD, "name": f"模式-{workspace_mode}", "workspace_mode": workspace_mode},
    )
    assert r.status_code == 200, r.text
    env_id = r.json()["id"]
    project = create_project(client, headers, name=f"模式项目-{workspace_mode}")
    goal_dto = create_goal(client, headers, project["id"], name="模式目标")
    with app.state.session_factory() as db:
        env = db.get(TrainingEnv, env_id)
        goal = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=0, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书", state="running",
        )
        db.add(exp)
        db.flush()
        remote_dir, stats = workspace._create_remote_workspace(
            db, app.state.settings, project=project_obj(db, goal.project_id), goal=goal, exp=exp, idea=None, env=env
        )
        db.commit()
        exp_workspace, exp_remote_dir = exp.workspace, exp.remote_dir
    return remote_dir, stats, exp_workspace, exp_remote_dir


def project_obj(db, project_id):
    from app.models import Project

    return db.get(Project, project_id)


def test_auto_falls_back_to_copy_and_never_uses_git_worktree(client, h_admin1, app, monkeypatch):
    calls, files = _fake_remote(monkeypatch, overlay_ok=False)
    remote_dir, stats, exp_workspace, exp_remote_dir = _prepare_remote_workspace(
        app, client, h_admin1, workspace_mode="auto"
    )
    assert stats["mode"] == "copy" and stats["copied"] == 2
    assert stats["requested"] == "auto"
    assert remote_dir == exp_workspace == exp_remote_dir
    assert not any("worktree add" in c for c in calls)
    assert any("fuse-overlayfs" in c for c in calls)
    assert any("ORBIT_SEED_COPIED" in c for c in calls)
    manifest = files[f"{remote_dir}/EXPERIMENT.md"]
    assert "工作目录模式：复制轻量文本/代码" in manifest
    assert "overlay → copy" in manifest


def test_explicit_worktree_still_uses_git_worktree(client, h_admin1, app, monkeypatch):
    calls, files = _fake_remote(monkeypatch, overlay_ok=False)
    remote_dir, stats, exp_workspace, _ = _prepare_remote_workspace(
        app, client, h_admin1, workspace_mode="worktree"
    )
    assert stats["mode"] == "worktree" and stats["base_commit"] == "abc123"
    assert stats["requested"] == "worktree"
    assert remote_dir == exp_workspace
    assert any("worktree add --detach" in c for c in calls)
    assert not any("ORBIT_SEED_COPIED" in c for c in calls)
    assert "工作目录模式：git worktree" in files[f"{remote_dir}/EXPERIMENT.md"]


def test_explicit_overlay_failure_raises_without_fallback(client, h_admin1, app, monkeypatch):
    import pytest

    calls, _files = _fake_remote(monkeypatch, overlay_ok=False)
    with pytest.raises(remote_ssh.RemoteError) as ei:
        _prepare_remote_workspace(app, client, h_admin1, workspace_mode="overlay")
    assert "workspace_mode=overlay" in str(ei.value)
    assert not any("ORBIT_SEED_COPIED" in c or "worktree add" in c for c in calls)
