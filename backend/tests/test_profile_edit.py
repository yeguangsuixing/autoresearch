"""项目档案手动编辑（PUT /projects/{id}/profile）接口测试。"""

from __future__ import annotations

import copy

from sqlalchemy import select

from app.models import AuditLog, Project, ProjectConfigVersion
from tests.conftest import DEFAULT_ROWS, create_project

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
    r = client.post("/api/v1/training-envs", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return r.json()


def _put_profile(client, headers, project_id, values, brief=None):
    body = {"values": values}
    if brief is not None:
        body["brief"] = brief
    return client.put(f"/api/v1/projects/{project_id}/profile", headers=headers, json=body)


def _bump_dataset(client, headers, project_id):
    rows = copy.deepcopy(DEFAULT_ROWS)
    rows[0][3] = 5
    r = client.put(f"/api/v1/projects/{project_id}/datasets", headers=headers, json={"rows": rows})
    assert r.status_code == 200, r.text
    return r.json()


def _new_values(base: list[str]) -> list[str]:
    return [
        "档案新名称",
        "CNN 图像分类（微调）",
        "GPU · A100 40G",
        "固定划分 7:2:1，独立验收集",
        "清晰度、噪声",
        "仅训练模型，不修改测试集",
    ]


def test_update_profile_owner_success(client, h_admin1, app):
    project = create_project(
        client, h_admin1, name="档案原名", task="CNN 图像分类",
        tests=[["验收集", "/data/test_accept"]],
    )
    pid = project["id"]
    assert project["version"] == 1
    project = _bump_dataset(client, h_admin1, pid)
    assert project["version"] == 2 and project["dataset_version"] == 2
    prev_dataset = copy.deepcopy(project["dataset"])
    prev_tests = copy.deepcopy(project["tests"])
    assert len(prev_tests) == 1
    with app.state.session_factory() as db:
        prev_ver = db.get(ProjectConfigVersion, db.get(Project, pid).current_version_id)
        prev_brief = prev_ver.brief
        prev_base_metrics = list(prev_ver.base_metrics)

    values = _new_values(project["info"])
    r = _put_profile(client, h_admin1, pid, values)
    assert r.status_code == 200, r.text
    dto = r.json()
    assert dto["version"] == 3
    assert dto["name"] == "档案新名称"
    assert dto["info"] == values
    assert dto["metric_keys"] == [0, 1]
    assert dto["metric_names"] == ["清晰度", "噪声", "延迟 ms"]
    assert dto["dataset"] == prev_dataset and dto["dataset_version"] == 2
    assert dto["tests"] == prev_tests
    assert dto["base_metrics"] == prev_base_metrics

    with app.state.session_factory() as db:
        p = db.get(Project, pid)
        assert p.name == "档案新名称" and p.info == values
        assert p.metric_keys == [0, 1] and p.metric_names == ["清晰度", "噪声", "延迟 ms"]
        versions = db.scalars(
            select(ProjectConfigVersion).where(ProjectConfigVersion.project_id == pid).order_by(ProjectConfigVersion.version)
        ).all()
        assert [v.version for v in versions] == [1, 2, 3]
        ver = versions[-1]
        assert p.current_version_id == ver.id
        assert ver.info == values and ver.metric_keys == [0, 1]
        assert ver.base_metrics == prev_base_metrics
        assert ver.dataset == prev_dataset
        assert ver.tests == prev_tests
        assert ver.brief == prev_brief  # 未传 brief 时继承原 brief
        logs = db.scalars(select(AuditLog).where(AuditLog.action == "project.profile")).all()
        assert len(logs) == 1
        assert logs[0].firm_id == p.firm_id
        assert logs[0].detail == {"project_id": pid, "version": 3}

    # 传 brief 时使用新 brief，再次不传则继承该 brief
    values2 = list(values)
    values2[5] = "仅训练模型"
    r = _put_profile(client, h_admin1, pid, values2, brief="手动编辑简报")
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 4 and r.json()["brief"] == "手动编辑简报"
    values3 = list(values2)
    values3[2] = "CPU · Python 3.11"
    r = _put_profile(client, h_admin1, pid, values3)
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 5 and r.json()["brief"] == "手动编辑简报"
    assert r.json()["dataset"] == prev_dataset and r.json()["tests"] == prev_tests


def test_update_profile_requires_owner(client, h_admin1, h_member1, h_admin2, app):
    project = create_project(client, h_admin1, name="权限项目")
    pid = project["id"]
    values = _new_values(project["info"])

    # 未共享时同企业成员不可见 -> 404
    assert _put_profile(client, h_member1, pid, values).status_code == 404
    # 共享后成员只读 -> 403
    assert client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True}).status_code == 200
    r = _put_profile(client, h_member1, pid, values)
    assert r.status_code == 403, r.text
    assert "仅项目创建者" in r.json()["detail"]
    # 跨企业 -> 404
    assert _put_profile(client, h_admin2, pid, values).status_code == 404
    # 均未产生新版本
    with app.state.session_factory() as db:
        versions = db.scalars(select(ProjectConfigVersion).where(ProjectConfigVersion.project_id == pid)).all()
        assert len(versions) == 1
        assert db.get(Project, pid).info == project["info"]


def test_update_profile_validation(client, h_admin1, app):
    project = create_project(client, h_admin1, name="校验项目")
    pid = project["id"]
    base = list(project["info"])

    # 字段数不为 6
    assert _put_profile(client, h_admin1, pid, base[:5]).status_code == 422
    assert _put_profile(client, h_admin1, pid, base + ["额外"]).status_code == 422
    assert client.put(f"/api/v1/projects/{pid}/profile", headers=h_admin1, json={}).status_code == 422
    # 非字符串元素 -> pydantic 422
    assert client.put(f"/api/v1/projects/{pid}/profile", headers=h_admin1, json={"values": base[:5] + [123]}).status_code == 422

    # 空字段 / 纯空白字段 -> 422
    for i in range(6):
        vals = list(base)
        vals[i] = ""
        r = _put_profile(client, h_admin1, pid, vals)
        assert r.status_code == 422, (i, r.text)
        assert "6 个字段都不能为空" in r.json()["detail"]
        vals[i] = "   "
        assert _put_profile(client, h_admin1, pid, vals).status_code == 422

    # 超长：名称截断到 80，其余截断到 600（与草稿一致）
    long_vals = list(base)
    long_vals[0] = "名" * 100
    long_vals[1] = "CNN " + "任务" * 400
    r = _put_profile(client, h_admin1, pid, long_vals)
    assert r.status_code == 200, r.text
    dto = r.json()
    assert len(dto["info"][0]) == 80 and dto["info"][0] == "名" * 80
    assert len(dto["info"][1]) == 600
    assert dto["name"] == "名" * 80
    # 截断后与当前完全相同 -> 409
    r = _put_profile(client, h_admin1, pid, long_vals)
    assert r.status_code == 409, r.text
    assert "未检测到项目变更" in r.json()["detail"]

    # 没有任何改动 -> 409
    project2 = create_project(client, h_admin1, name="无改动项目")
    assert _put_profile(client, h_admin1, project2["id"], project2["info"]).status_code == 409
    # 首尾空白差异不视为改动
    padded = [f"  {x}  " for x in project2["info"]]
    assert _put_profile(client, h_admin1, project2["id"], padded).status_code == 409


def test_update_profile_domain_and_metrics(client, h_admin1, app):
    project = create_project(client, h_admin1, name="领域项目", task="CNN 图像分类")
    pid = project["id"]
    base = list(project["info"])

    # 跨领域修改研究任务 -> 422
    cross = list(base)
    cross[1] = "语音降噪"
    cross[4] = "PESQ、STOI、RTF"
    r = _put_profile(client, h_admin1, pid, cross)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "已有项目不能跨领域修改"

    # 指标无法识别 -> 422
    bad_metrics = list(base)
    bad_metrics[4] = "、、、"
    r = _put_profile(client, h_admin1, pid, bad_metrics)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "未识别到可用指标"

    # 校验失败不产生新版本，原档案不变
    with app.state.session_factory() as db:
        versions = db.scalars(select(ProjectConfigVersion).where(ProjectConfigVersion.project_id == pid)).all()
        assert len(versions) == 1
        assert db.get(Project, pid).info == base


def test_update_profile_keeps_env_bindings(client, h_admin1, app):
    env_train = _create_env(client, h_admin1, name="训练机")
    env_test = _create_env(client, h_admin1, name="测试机", host="10.0.0.6", kind="test")
    project = create_project(client, h_admin1, name="环境绑定项目")
    pid = project["id"]
    r = client.put(f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": env_train["id"]})
    assert r.status_code == 200, r.text
    r = client.put(f"/api/v1/projects/{pid}/test-env", headers=h_admin1, json={"env_id": env_test["id"]})
    assert r.status_code == 200, r.text

    values = _new_values(project["info"])
    r = _put_profile(client, h_admin1, pid, values)
    assert r.status_code == 200, r.text
    dto = r.json()
    assert dto["version"] == 2
    assert dto["env_id"] == env_train["id"]
    assert dto["test_env_id"] == env_test["id"]
    assert dto["env"]["name"] == "训练机" and dto["test_env"]["name"] == "测试机"
    with app.state.session_factory() as db:
        p = db.get(Project, pid)
        assert p.env_id == env_train["id"] and p.test_env_id == env_test["id"]
