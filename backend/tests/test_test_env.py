"""独立测试环境（project.test_env_id / draft.test_env_id）与测试集校验接口测试。"""

from __future__ import annotations

import pytest

from app.models import ConversationDraft, Project, TrainingEnv
from app.services import remote_ssh
from tests.conftest import create_project
from tests.fake_ssh import FakeSSHServer, find_bash

ENV_PAYLOAD = {
    "name": "A100 训练机",
    "kind": "test",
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


def _summary(env):
    return {
        "id": env["id"], "name": env["name"], "host": env["host"], "port": env["port"],
        "username": env["username"], "remote_root": env["remote_root"], "reference_dir": env["reference_dir"],
    }


def _bind_test_env(client, headers, project_id, env_id):
    return client.put(f"/api/v1/projects/{project_id}/test-env", headers=headers, json={"env_id": env_id})


def _draft_new(client, headers):
    r = client.post("/api/v1/projects/chat-drafts", headers=headers, json={"kind": "new"})
    assert r.status_code == 200, r.text
    return r.json()


def _fill_draft(client, headers, draft_id, name="测试环境项目"):
    rows = [
        ["主训练集", "图形", "/data/train", 3, 0, ""],
        ["增强集", "合成", "/data/aug", 1, 1, "固定种子扩增"],
    ]
    assert client.put(f"/api/v1/projects/chat-drafts/{draft_id}/rows", headers=headers, json={"rows": rows}).status_code == 200
    for msg in (f"名称：{name}", "任务：CNN 图像分类", "环境：CPU", "数据：自动", "指标：准确率、F1、延迟", "约束：仅训练"):
        assert client.post(f"/api/v1/projects/chat-drafts/{draft_id}/messages", headers=headers, json={"text": msg}).status_code == 200


# ---------------------------------------------------------------- 模型与绑定 API
def test_model_columns_have_test_env_id():
    assert "test_env_id" in {c.name for c in Project.__table__.columns}
    assert "test_env_id" in {c.name for c in ConversationDraft.__table__.columns}


def test_bind_test_env_api_and_dto(client, h_admin1, h_admin2, h_member1, app):
    env = _create_env(client, h_admin1)
    other = _create_env(client, h_admin1, name="第二台", host="10.0.0.6")
    project = create_project(client, h_admin1, name="测试环境项目")
    pid = project["id"]

    # 未绑定
    body = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert body["test_env_id"] is None and body["test_env"] is None

    # 绑定后属主可见 test_env_id 与 test_env 摘要
    r = _bind_test_env(client, h_admin1, pid, env["id"])
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "test_env_id": env["id"]}
    with app.state.session_factory() as db:
        assert db.get(Project, pid).test_env_id == env["id"]
    body = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert body["test_env_id"] == env["id"] and body["test_env"] == _summary(env)
    assert body["env_id"] is None and body["env"] is None
    listed = client.get("/api/v1/projects", headers=h_admin1).json()["projects"]
    found = next(p for p in listed if p["id"] == pid)
    assert found["test_env_id"] == env["id"] and found["test_env"] == _summary(env)

    # 绑定他人环境 -> 404，原绑定不变
    foreign = _create_env(client, h_admin2, name="他人环境", host="10.0.0.9")
    r = _bind_test_env(client, h_admin1, pid, foreign["id"])
    assert r.status_code == 404
    with app.state.session_factory() as db:
        assert db.get(Project, pid).test_env_id == env["id"]

    # 跨企业 -> 404
    assert _bind_test_env(client, h_admin2, pid, other["id"]).status_code == 404
    # 共享成员可见但不可改 -> 403
    assert client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True}).status_code == 200
    assert _bind_test_env(client, h_member1, pid, env["id"]).status_code == 403
    # 共享成员：test_env_id 可见，test_env 摘要隐藏（不泄露主机/用户名）
    r = client.get(f"/api/v1/projects/{pid}", headers=h_member1)
    assert r.status_code == 200, r.text
    member_body = r.json()
    assert member_body["test_env_id"] == env["id"] and member_body["test_env"] is None
    assert "10.0.0.5" not in r.text and "trainer" not in r.text and "s3cret-pw" not in r.text

    # 解绑
    r = _bind_test_env(client, h_admin1, pid, None)
    assert r.status_code == 200 and r.json() == {"ok": True, "test_env_id": None}
    with app.state.session_factory() as db:
        assert db.get(Project, pid).test_env_id is None
    body = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert body["test_env_id"] is None and body["test_env"] is None


def test_project_test_env_foreign_or_deleted(client, h_admin1, h_admin2, app):
    env = _create_env(client, h_admin1, name="测试机")
    project = create_project(client, h_admin1, name="测试环境删除项目")
    pid = project["id"]
    assert _bind_test_env(client, h_admin1, pid, env["id"]).status_code == 200

    # 删除环境 -> 项目 test_env_id 自动清空
    assert client.delete(f"/api/v1/training-envs/{env['id']}", headers=h_admin1).status_code == 200
    with app.state.session_factory() as db:
        assert db.get(Project, pid).test_env_id is None
    body = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert body["test_env_id"] is None and body["test_env"] is None

    # 项目误指向他人环境：不返回 test_env 摘要，也不泄露他人主机/名称
    foreign = _create_env(client, h_admin2, name="他人测试机", host="10.0.0.9")
    with app.state.session_factory() as db:
        db.get(Project, pid).test_env_id = foreign["id"]
        db.commit()
    r = client.get(f"/api/v1/projects/{pid}", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["test_env_id"] == foreign["id"]
    assert body["test_env"] is None
    assert "10.0.0.9" not in r.text and "他人测试机" not in r.text


# ---------------------------------------------------------------- 草稿
def test_draft_test_env_fields_fallback_and_delete(client, h_admin1, h_admin2, app):
    e1 = _create_env(client, h_admin1)
    foreign = _create_env(client, h_admin2, name="他人环境", host="10.0.0.9")
    d = _draft_new(client, h_admin1)
    assert d["test_env_id"] is None and d["test_env"] is None
    draft_id = d["id"]

    with app.state.session_factory() as db:
        db.get(ConversationDraft, draft_id).test_env_id = e1["id"]
        db.commit()
    detail = client.get(f"/api/v1/projects/chat-drafts/{draft_id}", headers=h_admin1).json()
    assert detail["test_env_id"] == e1["id"] and detail["test_env"] == _summary(e1)

    # 草稿指向他人环境时不展示摘要
    with app.state.session_factory() as db:
        db.get(ConversationDraft, draft_id).test_env_id = foreign["id"]
        db.commit()
    detail = client.get(f"/api/v1/projects/chat-drafts/{draft_id}", headers=h_admin1).json()
    assert detail["test_env"] is None

    # 删除环境时清空草稿 test_env_id
    with app.state.session_factory() as db:
        db.get(ConversationDraft, draft_id).test_env_id = e1["id"]
        db.commit()
    assert client.delete(f"/api/v1/training-envs/{e1['id']}", headers=h_admin1).status_code == 200
    with app.state.session_factory() as db:
        assert db.get(ConversationDraft, draft_id).test_env_id is None


def test_draft_test_env_falls_back_to_project_and_modify_copies(client, h_admin1, app):
    e1 = _create_env(client, h_admin1)
    e2 = _create_env(client, h_admin1, name="独立测试机", host="10.0.0.6")
    project = create_project(client, h_admin1, name="项目测试环境")
    pid = project["id"]
    assert _bind_test_env(client, h_admin1, pid, e1["id"]).status_code == 200

    # modify 草稿创建时复制项目 test_env_id；草稿自身未绑定（为 None）时回退显示项目环境
    r = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1)
    assert r.status_code == 200, r.text
    md = r.json()
    assert md["test_env_id"] == e1["id"] and md["test_env"] == _summary(e1)
    assert md["changed"] is False
    with app.state.session_factory() as db:
        assert db.get(ConversationDraft, md["id"]).test_env_id == e1["id"]
        db.get(ConversationDraft, md["id"]).test_env_id = None
        db.commit()
    fallback = client.get(f"/api/v1/projects/chat-drafts/{md['id']}", headers=h_admin1).json()
    assert fallback["test_env_id"] is None and fallback["test_env"] == _summary(e1)

    # 未做任何修改直接确认 -> 409
    r = client.post(f"/api/v1/projects/chat-drafts/{md['id']}/confirm", headers=h_admin1, json={})
    assert r.status_code == 409 and "未检测到项目变更" in r.json()["detail"]

    # 仅修改 test_env_id 也算变更，确认后写回项目
    with app.state.session_factory() as db:
        db.get(ConversationDraft, md["id"]).test_env_id = e2["id"]
        db.commit()
    assert client.get(f"/api/v1/projects/chat-drafts/{md['id']}", headers=h_admin1).json()["changed"] is True
    r = client.post(f"/api/v1/projects/chat-drafts/{md['id']}/confirm", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2
    assert r.json()["test_env_id"] == e2["id"] and r.json()["test_env"] == _summary(e2)
    with app.state.session_factory() as db:
        assert db.get(Project, pid).test_env_id == e2["id"]

    # 新建草稿绑定 test_env_id 后确认 -> 新项目复制 test_env_id
    d = _draft_new(client, h_admin1)
    _fill_draft(client, h_admin1, d["id"], name="新建带测试环境")
    r = client.post(
        f"/api/v1/projects/chat-drafts/{d['id']}/tests", headers=h_admin1,
        json={"name": "验收集", "path": "/data/test_accept"},
    )
    assert r.status_code == 200, r.text
    with app.state.session_factory() as db:
        db.get(ConversationDraft, d["id"]).test_env_id = e2["id"]
        db.commit()
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/confirm", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    created = r.json()
    assert created["test_env_id"] == e2["id"] and created["test_env"] == _summary(e2)


# ---------------------------------------------------------------- 校验测试集
def test_check_project_tests_without_env_and_permissions(client, h_admin1, h_admin2, h_member1):
    project = create_project(client, h_admin1, name="无环境项目")
    pid = project["id"]
    assert client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={
        "name": "噪声测试", "path": "/data/test_noise", "description": "噪声场景，仅用于最终验收",
    }).status_code == 200
    r = client.post(f"/api/v1/projects/{pid}/tests/check", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["available"] is False
    assert data["message"] == "未绑定训练环境或测试环境"
    assert data["env_id"] is None and data["effective_env_id"] is None and data["env_name"] == ""
    assert data["is_separate"] is False
    assert data["items"] == [
        {"name": "基准测试集", "path": "/data/test", "description": "", "exists": None, "is_dir": False, "error": ""},
        {"name": "噪声测试", "path": "/data/test_noise", "description": "噪声场景，仅用于最终验收",
         "exists": None, "is_dir": False, "error": ""},
    ]
    assert client.post(f"/api/v1/projects/{pid}/tests/check", headers=h_admin2).status_code == 404
    assert client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True}).status_code == 200
    assert client.post(f"/api/v1/projects/{pid}/tests/check", headers=h_member1).status_code == 403


def test_check_project_tests_with_monkeypatched_stat(client, h_admin1, h_admin2, app, monkeypatch):
    train = _create_env(client, h_admin1, name="训练机", kind="training")
    test = _create_env(client, h_admin1, name="测试机", host="10.0.0.7")
    foreign = _create_env(client, h_admin2, name="他人机", host="10.0.0.9")
    project = create_project(client, h_admin1, name="校验项目")
    pid = project["id"]
    assert client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={
        "name": "噪声测试", "path": "/data/test_noise", "description": "噪声",
    }).status_code == 200
    assert client.put(f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": train["id"]}).status_code == 200

    seen: list[tuple[str, str]] = []

    def fake_stat(target, path):
        seen.append((target.host, path))
        if path == "/data/test":
            return {"is_dir": True, "size": 0, "mtime": 0.0}
        return None

    monkeypatch.setattr(remote_ssh, "stat", fake_stat)
    # 仅绑定训练环境：effective = train，env_id 为 None
    data = client.post(f"/api/v1/projects/{pid}/tests/check", headers=h_admin1).json()
    assert data["available"] is True
    assert data["env_id"] is None and data["effective_env_id"] == train["id"] and data["env_name"] == "训练机"
    assert data["is_separate"] is False
    assert [(i["path"], i["exists"], i["is_dir"]) for i in data["items"]] == [
        ("/data/test", True, True), ("/data/test_noise", False, False),
    ]
    assert seen == [("10.0.0.5", "/data/test"), ("10.0.0.5", "/data/test_noise")]

    # 绑定独立测试环境：effective = test，is_separate True，stat 走测试环境主机
    assert _bind_test_env(client, h_admin1, pid, test["id"]).status_code == 200
    seen.clear()
    data = client.post(f"/api/v1/projects/{pid}/tests/check", headers=h_admin1).json()
    assert data["available"] is True
    assert data["env_id"] == test["id"] and data["effective_env_id"] == test["id"] and data["env_name"] == "测试机"
    assert data["is_separate"] is True
    assert seen == [("10.0.0.7", "/data/test"), ("10.0.0.7", "/data/test_noise")]

    # 单条异常记录到 item.error，exists None，其余条目仍检查
    def fake_stat_partial(target, path):
        if path == "/data/test_noise":
            raise remote_ssh.RemoteError("SSH 操作失败：permission denied")
        return {"is_dir": False, "size": 10, "mtime": 0.0}

    monkeypatch.setattr(remote_ssh, "stat", fake_stat_partial)
    data = client.post(f"/api/v1/projects/{pid}/tests/check", headers=h_admin1).json()
    assert data["available"] is True
    first, second = data["items"]
    assert first["exists"] is True and first["is_dir"] is False and first["error"] == ""
    assert second["exists"] is None and second["error"] == "SSH 操作失败：permission denied"

    # 连接级异常：available False，message 为错误文本，各 item exists None
    def fake_stat_conn(target, path):
        raise remote_ssh.RemoteAuthError("SSH 认证失败，请检查用户名和密码")

    monkeypatch.setattr(remote_ssh, "stat", fake_stat_conn)
    data = client.post(f"/api/v1/projects/{pid}/tests/check", headers=h_admin1).json()
    assert data["available"] is False and "认证失败" in data["message"]
    assert all(i["exists"] is None and i["error"] == "" for i in data["items"])
    assert data["env_name"] == "测试机" and data["is_separate"] is True

    # 测试环境指向他人环境 -> 视为无效，回退训练环境
    with app.state.session_factory() as db:
        db.get(Project, pid).test_env_id = foreign["id"]
        db.commit()
    monkeypatch.setattr(remote_ssh, "stat", fake_stat)
    data = client.post(f"/api/v1/projects/{pid}/tests/check", headers=h_admin1).json()
    assert data["env_id"] is None and data["effective_env_id"] == train["id"]
    assert data["env_name"] == "训练机" and data["is_separate"] is False

    # 项目只绑定他人环境（训练环境无效）-> 无可用环境
    with app.state.session_factory() as db:
        row = db.get(Project, pid)
        row.env_id = foreign["id"]
        row.test_env_id = None
        db.commit()
    data = client.post(f"/api/v1/projects/{pid}/tests/check", headers=h_admin1).json()
    assert data["available"] is False and data["message"] == "未绑定训练环境或测试环境"
    assert data["effective_env_id"] is None and all(i["exists"] is None for i in data["items"])


# ---------------------------------------------------------------- FakeSSH 端到端
@pytest.fixture(scope="module")
def bash_path():
    path = find_bash()
    if not path:
        pytest.skip("本机无可用 bash")
    return path


def test_check_project_tests_with_fake_ssh(client, h_admin1, app, tmp_path, bash_path):
    root = tmp_path / "remote"
    root.mkdir()
    (root / "testset").mkdir()
    (root / "afile").write_text("x", encoding="utf-8")
    (root / "orbit").mkdir()
    (root / "ref").mkdir()
    server = FakeSSHServer(root, bash=bash_path).start()
    try:
        payload = {
            "name": "FakeSSH 测试机", "host": server.host, "port": server.port, "username": server.username,
            "auth_type": "password", "password": server.password,
            "remote_root": server.remote_path("orbit"), "reference_dir": server.remote_path("ref"),
            "activate_cmd": "true",
        }
        r = client.post("/api/v1/training-envs", headers=h_admin1, json=payload)
        assert r.status_code == 200, r.text
        env = r.json()
        r = client.post("/api/v1/training-envs", headers=h_admin1, json={**payload, "name": "FakeSSH 独立测试机", "kind": "test"})
        assert r.status_code == 200, r.text
        test_env = r.json()

        project = create_project(client, h_admin1, name="FakeSSH 校验项目")
        pid = project["id"]
        assert client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={
            "name": "目录测试集", "path": server.remote_path("testset"), "description": "目录存在",
        }).status_code == 200
        assert client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={
            "name": "文件测试集", "path": server.remote_path("afile"), "description": "存在但不是目录",
        }).status_code == 200
        assert client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={
            "name": "缺失测试集", "path": server.remote_path("missing"), "description": "",
        }).status_code == 200
        assert client.put(f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": env["id"]}).status_code == 200

        data = client.post(f"/api/v1/projects/{pid}/tests/check", headers=h_admin1).json()
        assert data["available"] is True, data
        assert data["env_id"] is None and data["effective_env_id"] == env["id"]
        assert data["env_name"] == "FakeSSH 测试机" and data["is_separate"] is False
        by_name = {i["name"]: i for i in data["items"]}
        assert by_name["目录测试集"]["exists"] is True and by_name["目录测试集"]["is_dir"] is True
        assert by_name["文件测试集"]["exists"] is True and by_name["文件测试集"]["is_dir"] is False
        assert by_name["缺失测试集"]["exists"] is False and by_name["缺失测试集"]["is_dir"] is False
        # 默认路径 /data/test 在 FakeSSH 根目录之外（Windows 上映射到不存在的盘符路径），不会被判为存在
        assert by_name["基准测试集"]["exists"] is not True
        assert by_name["目录测试集"]["description"] == "目录存在"

        # 绑定独立测试环境后 is_separate True，仍可检查
        assert _bind_test_env(client, h_admin1, pid, test_env["id"]).status_code == 200
        data = client.post(f"/api/v1/projects/{pid}/tests/check", headers=h_admin1).json()
        assert data["available"] is True, data
        assert data["env_id"] == test_env["id"] and data["effective_env_id"] == test_env["id"]
        assert data["env_name"] == "FakeSSH 独立测试机" and data["is_separate"] is True
        assert {i["name"]: i["exists"] for i in data["items"]}["目录测试集"] is True

        # 测试环境凭证错误 -> 连接级失败，不抛 500
        with app.state.session_factory() as db:
            row = db.get(TrainingEnv, test_env["id"])
            row.password_enc = "not-a-valid-fernet-token"
            db.commit()
        data = client.post(f"/api/v1/projects/{pid}/tests/check", headers=h_admin1).json()
        assert data["available"] is False and data["message"]
        assert all(i["exists"] is None for i in data["items"])
    finally:
        remote_ssh.close_all()
        server.stop()
