"""训练环境工作目录模式：auto / overlay / worktree / copy。"""
from app.services import workspace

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
    assert workspace.workspace_mode_candidates("auto") == ["overlay", "worktree", "copy"]
    assert workspace.workspace_mode_candidates("overlay") == ["overlay"]
    assert workspace.workspace_mode_candidates("worktree") == ["worktree"]
    assert workspace.workspace_mode_candidates("copy") == ["copy"]
    assert workspace.workspace_mode_candidates("hardlink") == ["overlay", "worktree", "copy"]
    assert workspace.workspace_mode_candidates(None) == ["overlay", "worktree", "copy"]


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
