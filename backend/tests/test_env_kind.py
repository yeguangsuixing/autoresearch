"""运行环境类型（训练 / 测试 / 繁衍）：默认值、DTO 与绑定校验。"""
from tests.conftest import create_project

BASE = {
    "host": "10.9.0.1",
    "port": 22,
    "username": "trainer",
    "auth_type": "password",
    "password": "pw",
    "remote_root": "/data/orbit",
    "reference_dir": "/data/ref",
}


def _env(client, headers, name, **overrides):
    r = client.post("/api/v1/training-envs", headers=headers, json={**BASE, "name": name, **overrides})
    assert r.status_code == 200, r.text
    return r.json()


def test_env_kind_default_dto_and_update(client, h_admin1):
    default_env = _env(client, h_admin1, "默认环境")
    assert default_env["kind"] == "training" and default_env["kind_label"] == "训练环境"

    test_env = _env(client, h_admin1, "测试机", kind="test", host="10.9.0.2")
    assert test_env["kind"] == "test" and test_env["kind_label"] == "测试环境"

    r = client.put(f"/api/v1/training-envs/{default_env['id']}", headers=h_admin1, json={"kind": "breeding"})
    assert r.status_code == 200 and r.json()["kind"] == "breeding"

    bad = client.post("/api/v1/training-envs", headers=h_admin1, json={**BASE, "name": "非法", "kind": "unknown"})
    assert bad.status_code == 422


def test_binding_requires_matching_kind(client, h_admin1):
    project = create_project(client, h_admin1, name="类型校验项目")
    pid = project["id"]
    train = _env(client, h_admin1, "训练机", kind="training", host="10.9.0.3")
    test = _env(client, h_admin1, "测试机", kind="test", host="10.9.0.4")

    assert client.put(f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": train["id"]}).status_code == 200
    assert client.put(f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": test["id"]}).status_code == 422
    assert client.put(f"/api/v1/projects/{pid}/test-env", headers=h_admin1, json={"env_id": test["id"]}).status_code == 200
    assert client.put(f"/api/v1/projects/{pid}/test-env", headers=h_admin1, json={"env_id": train["id"]}).status_code == 422


def test_breeding_binding_requires_breeding_kind(client, h_admin1):
    project = create_project(client, h_admin1, name="繁衍类型项目")
    pid = project["id"]
    train = _env(client, h_admin1, "训练机", kind="training", host="10.9.0.5")
    breed = _env(client, h_admin1, "繁衍机", kind="breeding", host="10.9.0.6")

    ok = client.put(f"/api/v1/projects/{pid}/breeding-envs", headers=h_admin1, json={"env_ids": [breed["id"]]})
    assert ok.status_code == 200 and ok.json()["breed_env_ids"] == [breed["id"]]

    bad = client.put(f"/api/v1/projects/{pid}/breeding-envs", headers=h_admin1, json={"env_ids": [train["id"]]})
    assert bad.status_code == 422
