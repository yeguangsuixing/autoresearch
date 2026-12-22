"""项目 DTO 的训练环境字段（env_id / env）口径测试。

- 属主：项目详情与项目列表都返回 env_id 与环境摘要 env（id/name/host/port/username/remote_root/reference_dir，不含凭据）；
- 未绑定：env_id / env 均为 None；
- 共享项目非属主：env_id 仍返回（用于判断真实训练模式），但 env 摘要为 None，不泄露主机/用户名；
- 环境被删除或指向他人环境：env_id / env 均为 None。
"""

from app.models import Project
from tests.conftest import DEFAULT_ROWS, create_project

ENV_PAYLOAD = {
    "name": "A100 训练机",
    "host": "10.0.0.5",
    "port": 2222,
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
    r = client.post("/api/v1/training-envs", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return r.json()


def _bind(client, headers, project_id, env_id):
    r = client.put(f"/api/v1/projects/{project_id}/training-env", headers=headers, json={"env_id": env_id})
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "env_id": env_id}
    return r.json()


def _list_project(client, headers, project_id):
    r = client.get("/api/v1/projects", headers=headers)
    assert r.status_code == 200, r.text
    found = next((p for p in r.json()["projects"] if p["id"] == project_id), None)
    assert found is not None, f"项目 {project_id} 未出现在列表中"
    return r, found


def _expected_summary(env):
    return {
        "id": env["id"], "name": env["name"], "host": env["host"], "port": env["port"],
        "username": env["username"], "remote_root": env["remote_root"],
        "reference_dir": env["reference_dir"],
    }


def test_project_dto_env_fields_for_owner(client, h_admin1):
    env = _create_env(client, h_admin1)
    project = create_project(client, h_admin1, name="环境字段项目")
    pid = project["id"]

    # 未绑定：详情与列表均为 None
    r = client.get(f"/api/v1/projects/{pid}", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["env_id"] is None and body["env"] is None
    _, listed = _list_project(client, h_admin1, pid)
    assert listed["env_id"] is None and listed["env"] is None

    # 绑定后：详情包含 env_id 与 env 摘要（不含凭据/激活命令/备注）
    _bind(client, h_admin1, pid, env["id"])
    r = client.get(f"/api/v1/projects/{pid}", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["env_id"] == env["id"]
    assert body["env"] == _expected_summary(env)
    assert "s3cret-pw" not in r.text and "activ" not in str(body["env"])

    # 项目列表一致
    r, listed = _list_project(client, h_admin1, pid)
    assert listed["env_id"] == env["id"]
    assert listed["env"] == _expected_summary(env)
    assert "s3cret-pw" not in r.text

    # 修改数据集返回的项目 DTO 一致
    r = client.put(
        f"/api/v1/projects/{pid}/datasets", headers=h_admin1,
        json={"rows": [list(row) for row in DEFAULT_ROWS]},
    )
    assert r.status_code == 200, r.text
    assert r.json()["env_id"] == env["id"] and r.json()["env"] == _expected_summary(env)

    # 解绑后恢复 None
    _bind(client, h_admin1, pid, None)
    r = client.get(f"/api/v1/projects/{pid}", headers=h_admin1)
    assert r.json()["env_id"] is None and r.json()["env"] is None
    _, listed = _list_project(client, h_admin1, pid)
    assert listed["env_id"] is None and listed["env"] is None


def test_shared_project_hides_env_summary_from_members(client, h_admin1, h_member1, h_admin2):
    env = _create_env(client, h_admin1)
    project = create_project(client, h_admin1, name="共享环境项目")
    pid = project["id"]
    _bind(client, h_admin1, pid, env["id"])

    # 共享前：同企业非属主不可见
    assert client.get(f"/api/v1/projects/{pid}", headers=h_member1).status_code == 404
    r = client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})
    assert r.status_code == 200, r.text
    assert r.json()["env_id"] == env["id"] and r.json()["env"] == _expected_summary(env)

    # 共享成员：可见项目、知道已绑定（env_id），但拿不到主机/用户名摘要
    r = client.get(f"/api/v1/projects/{pid}", headers=h_member1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mine"] is False and body["share"] is True
    assert body["env_id"] == env["id"]
    assert body["env"] is None
    assert "10.0.0.5" not in r.text and "trainer" not in r.text and "s3cret-pw" not in r.text

    r, listed = _list_project(client, h_member1, pid)
    assert listed["env_id"] == env["id"] and listed["env"] is None
    assert "10.0.0.5" not in r.text

    # 属主始终可见摘要
    r = client.get(f"/api/v1/projects/{pid}", headers=h_admin1)
    assert r.json()["env_id"] == env["id"] and r.json()["env"] == _expected_summary(env)

    # 跨企业仍不可见
    assert client.get(f"/api/v1/projects/{pid}", headers=h_admin2).status_code == 404


def test_project_env_fields_none_when_env_deleted_or_foreign(client, h_admin1, h_admin2, app):
    # 环境删除后自动解绑，DTO 回到 None
    env = _create_env(client, h_admin1, name="将被删除的环境")
    project = create_project(client, h_admin1, name="环境删除项目")
    pid = project["id"]
    _bind(client, h_admin1, pid, env["id"])
    r = client.delete(f"/api/v1/training-envs/{env['id']}", headers=h_admin1)
    assert r.status_code == 200, r.text

    r = client.get(f"/api/v1/projects/{pid}", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert r.json()["env_id"] is None and r.json()["env"] is None
    _, listed = _list_project(client, h_admin1, pid)
    assert listed["env_id"] is None and listed["env"] is None

    # 项目误指向他人拥有的环境：不返回 env 摘要，也不暴露该 env_id
    foreign = _create_env(client, h_admin2, name="他人环境", host="10.0.0.9")
    with app.state.session_factory() as db:
        row = db.get(Project, pid)
        row.env_id = foreign["id"]
        db.commit()

    r = client.get(f"/api/v1/projects/{pid}", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["env_id"] is None and body["env"] is None
    assert "10.0.0.9" not in r.text and "他人环境" not in r.text
    _, listed = _list_project(client, h_admin1, pid)
    assert listed["env_id"] is None and listed["env"] is None
