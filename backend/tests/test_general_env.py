"""通用环境（kind=general）服务、项目/草稿绑定、删除解绑、协调者读写与上下文测试。

覆盖：
- POST /training-envs kind=general 创建并被接受（kind_label=通用环境），非法 kind 422 指明 general；
- PUT /projects/{id}/general-envs 校验 kind（训练环境 422）、去重保持顺序、非 owner 404；
- 项目 DTO 含 general_env_ids / general_envs（共享成员仅 id 列表，摘要为空）；
- 草稿绑定、modify 草稿复制项目绑定、确认时应用、general_env_changed 判定；
- DELETE 环境时从项目与草稿的 general_env_ids 解绑并保留其余顺序；
- 协调者 _build_context 生成通用环境 scope 与 ctx「环境」→「通用环境」（含未绑定与凭据失败分支，ctx 不含凭据）；
- _dispatch_env_tool：env=general + env_id / env=general:<id> 读写（list/read/write/edit/run_bash），拒绝未绑定 env_id，
  test 只读拒绝写入与 run_bash，training 可写范围保持不变；
- read_project_config 返回 general_envs。
全部走真实 FastAPI 路由 + 假 LLM（httpx.MockTransport）与 monkeypatch 的 remote_ssh 层。
"""

from __future__ import annotations

import json

import httpx
import pytest

from app.models import Goal, User
from app.services import coordinator, coordinator_tools, remote_ssh, training_env
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_test_env import (
    TEST_ENV_PAYLOAD,
    TRAIN_ENV_PAYLOAD,
    RecordingRemote,
    _create_env,
    _sse_response,
    _sse_text,
    _sse_tool,
)

GEN_ENV_A_PAYLOAD = {
    "name": "通用机 A",
    "kind": "general",
    "host": "10.0.0.7",
    "port": 2200,
    "username": "general",
    "auth_type": "password",
    "password": "general-pw-a!",
    "remote_root": "/data/general-a",
    "reference_dir": "/data/general-a/ref",
    "activate_cmd": "source /opt/general-a.sh",
}

GEN_ENV_B_PAYLOAD = {
    "name": "通用机 B",
    "kind": "general",
    "host": "10.0.0.8",
    "port": 2222,
    "username": "general",
    "auth_type": "password",
    "password": "general-pw-b!",
    "remote_root": "/data/general-b",
    "reference_dir": "/data/general-b/ref",
}


# ---------------------------------------------------------------- fixtures / helpers
@pytest.fixture
def fake_remote(monkeypatch):
    fake = RecordingRemote()
    for name in ("listdir", "stat", "read_file", "write_file", "run"):
        monkeypatch.setattr(remote_ssh, name, getattr(fake, name))
    return fake


@pytest.fixture
def fake_targets(monkeypatch):
    calls: list[str] = []

    def target_for(env, *, secret=None):
        calls.append(str(getattr(env, "host", "")))
        return remote_ssh.RemoteTarget(
            host=env.host, port=int(env.port or 22), username="remote-user",
            auth_type="password", password=f"remote-pw-{env.host}", cache_key=f"env:{env.id}",
        )

    monkeypatch.setattr(training_env, "target_for", target_for)
    return calls


def _owner_id(client, headers) -> int:
    r = client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _make_goal(client, headers, project_id, name="通用环境目标"):
    return create_goal(client, headers, project_id, name=name, target=[99.9, None, None], concurrency=1)


def _run_turn(app, client, headers, goal_id, text, handler):
    app.state.llm_transport = httpx.MockTransport(handler)
    app.state.settings.llm_agents_enabled = True
    owner_id = _owner_id(client, headers)
    try:
        with app.state.session_factory() as db:
            user = db.get(User, owner_id)
            return list(coordinator.stream_chat(
                db, user, goal_id, text,
                settings=app.state.settings, transport=app.state.llm_transport,
            ))
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


def _tool_turn_handler(steps, tool_outputs, schemas=None, final_text="已完成。"):
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if schemas is not None:
            schemas.append({t["function"]["name"]: t["function"] for t in body.get("tools", [])})
        last = body["messages"][-1]
        if last.get("role") == "tool":
            tool_outputs[str(last.get("tool_call_id"))] = str(last.get("content") or "")
        if state["n"] < len(steps):
            name, args, call_id = steps[state["n"]]
            state["n"] += 1
            return _sse_response(*_sse_tool(name, args, call_id=call_id))
        return _sse_response(*_sse_text(final_text))

    return handler


def _bind_general(client, headers, project_id, env_ids):
    return client.put(
        f"/api/v1/projects/{project_id}/general-envs", headers=headers, json={"env_ids": env_ids},
    )


# ---------------------------------------------------------------- 环境创建与 kind 校验
def test_create_general_env_kind_and_invalid_kind_message(client, h_admin1):
    gen = _create_env(client, h_admin1, GEN_ENV_A_PAYLOAD)
    assert gen["kind"] == "general" and gen["kind_label"] == "通用环境"
    assert gen["id"] > 0 and "password" not in gen and gen["has_password"] is True

    r = client.post("/api/v1/training-envs", headers=h_admin1, json={**GEN_ENV_A_PAYLOAD, "kind": "unknown"})
    assert r.status_code == 422
    assert r.json()["detail"] == "环境类型只能是 training / test / breeding / general"

    listed = client.get("/api/v1/training-envs", headers=h_admin1).json()["items"]
    assert any(e["id"] == gen["id"] and e["kind"] == "general" for e in listed)


# ---------------------------------------------------------------- 项目绑定
def test_bind_project_general_envs_validation_dedupe_and_owner(client, h_admin1, h_admin2):
    project = create_project(client, h_admin1, name="通用环境绑定项目")
    pid = project["id"]
    gen_a = _create_env(client, h_admin1, GEN_ENV_A_PAYLOAD)
    gen_b = _create_env(client, h_admin1, GEN_ENV_B_PAYLOAD)
    train = _create_env(client, h_admin1, TRAIN_ENV_PAYLOAD)
    test_env = _create_env(client, h_admin1, TEST_ENV_PAYLOAD)

    # 去重并保持提交顺序
    r = _bind_general(client, h_admin1, pid, [gen_b["id"], gen_a["id"], gen_b["id"]])
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "general_env_ids": [gen_b["id"], gen_a["id"]]}

    dto = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert dto["general_env_ids"] == [gen_b["id"], gen_a["id"]]
    assert [e["id"] for e in dto["general_envs"]] == [gen_b["id"], gen_a["id"]]
    assert {"id", "name", "host", "remote_root", "reference_dir"} <= set(dto["general_envs"][0])
    assert dto["general_envs"][0]["name"] == "通用机 B"

    # kind 校验：训练 / 测试环境被拒绝 422
    for bad in (train, test_env):
        r = _bind_general(client, h_admin1, pid, [bad["id"]])
        assert r.status_code == 422, r.text
        assert "通用环境" in r.json()["detail"]
    # 类型错误 / 不存在 / 他人环境
    r = _bind_general(client, h_admin1, pid, ["x"])
    assert r.status_code == 422
    r = _bind_general(client, h_admin1, pid, [999999])
    assert r.status_code == 404
    r = _bind_general(client, h_admin2, pid, [gen_a["id"]])
    assert r.status_code == 404

    # 审计日志
    with client.app.state.session_factory() as db:
        from sqlalchemy import select

        from app.models import AuditLog

        row = db.scalar(select(AuditLog).where(AuditLog.action == "project.general_envs"))
        assert row is not None and row.detail["env_ids"] == [gen_b["id"], gen_a["id"]]

    # 解绑全部
    r = _bind_general(client, h_admin1, pid, [])
    assert r.status_code == 200 and r.json()["general_env_ids"] == []


def test_project_dto_hides_general_env_summary_from_shared_members(client, h_admin1, h_member1):
    project = create_project(client, h_admin1, name="共享通用环境项目")
    pid = project["id"]
    gen = _create_env(client, h_admin1, GEN_ENV_A_PAYLOAD)
    assert _bind_general(client, h_admin1, pid, [gen["id"]]).status_code == 200
    assert client.patch(
        f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True},
    ).status_code == 200

    member_dto = client.get(f"/api/v1/projects/{pid}", headers=h_member1).json()
    assert member_dto["general_env_ids"] == [gen["id"]]
    assert member_dto["general_envs"] == []


# ---------------------------------------------------------------- 草稿绑定 / modify 草稿
def test_draft_general_envs_bind_copy_and_confirm(client, h_admin1, app):
    # 新建草稿阶段绑定并确认
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    gen_a = _create_env(client, h_admin1, GEN_ENV_A_PAYLOAD)
    gen_b = _create_env(client, h_admin1, GEN_ENV_B_PAYLOAD)
    train = _create_env(client, h_admin1, TRAIN_ENV_PAYLOAD)
    r = client.put(
        f"/api/v1/projects/chat-drafts/{draft['id']}/general-envs",
        headers=h_admin1, json={"env_ids": [gen_a["id"], gen_a["id"]]},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["general_env_ids"] == [gen_a["id"]]
    assert [e["id"] for e in body["general_envs"]] == [gen_a["id"]]
    r = client.put(
        f"/api/v1/projects/chat-drafts/{draft['id']}/general-envs",
        headers=h_admin1, json={"env_ids": [train["id"]]},
    )
    assert r.status_code == 422

    # 用 create_project 的步骤补全并确认：直接改草稿绑定后确认
    from tests.conftest import DEFAULT_ROWS, confirm_project

    r = client.put(f"/api/v1/projects/chat-drafts/{draft['id']}/rows", headers=h_admin1, json={"rows": DEFAULT_ROWS})
    assert r.status_code == 200, r.text
    for msg in (
        "名称：草稿通用环境项目", "任务：CNN 图像分类", "环境：CPU · Python 3.11",
        "数据：自动生成，训练/验证/测试 8:1:1", "指标：准确率、F1、延迟", "约束：仅调整训练代码",
    ):
        assert client.post(
            f"/api/v1/projects/chat-drafts/{draft['id']}/messages", headers=h_admin1, json={"text": msg},
        ).status_code == 200
    assert client.post(
        f"/api/v1/projects/chat-drafts/{draft['id']}/tests", headers=h_admin1,
        json={"name": "基准测试集", "path": "/data/test"},
    ).status_code == 200
    project = confirm_project(client, h_admin1, draft["id"])
    assert project["general_env_ids"] == [gen_a["id"]]
    assert [e["id"] for e in project["general_envs"]] == [gen_a["id"]]

    # 已确认草稿再绑定 → 409
    r = client.put(
        f"/api/v1/projects/chat-drafts/{draft['id']}/general-envs",
        headers=h_admin1, json={"env_ids": []},
    )
    assert r.status_code == 409

    # modify 草稿复制项目当前通用环境；仅改通用环境即视为有变更并在确认时生效
    md = client.post(
        "/api/v1/projects/chat-drafts", headers=h_admin1,
        json={"kind": "modify", "project_id": project["id"]},
    )
    assert md.status_code == 200, md.text
    md_body = md.json()
    assert md_body["general_env_ids"] == [gen_a["id"]]
    assert md_body["changed"] is False
    r = client.put(
        f"/api/v1/projects/chat-drafts/{md_body['id']}/general-envs",
        headers=h_admin1, json={"env_ids": [gen_b["id"], gen_a["id"]]},
    )
    assert r.status_code == 200, r.text
    assert r.json()["general_env_ids"] == [gen_b["id"], gen_a["id"]]
    assert r.json()["changed"] is True

    updated = confirm_project(client, h_admin1, md_body["id"])
    assert updated["general_env_ids"] == [gen_b["id"], gen_a["id"]]


# ---------------------------------------------------------------- 删除环境时解绑
def test_delete_general_env_unbinds_project_and_draft(client, h_admin1, app):
    project = create_project(client, h_admin1, name="删除通用环境项目")
    pid = project["id"]
    gen_a = _create_env(client, h_admin1, GEN_ENV_A_PAYLOAD)
    gen_b = _create_env(client, h_admin1, GEN_ENV_B_PAYLOAD)
    assert _bind_general(client, h_admin1, pid, [gen_a["id"], gen_b["id"]]).status_code == 200

    md = client.post(
        "/api/v1/projects/chat-drafts", headers=h_admin1,
        json={"kind": "modify", "project_id": pid},
    ).json()
    assert md["general_env_ids"] == [gen_a["id"], gen_b["id"]]

    r = client.delete(f"/api/v1/training-envs/{gen_a['id']}", headers=h_admin1)
    assert r.status_code == 200, r.text

    dto = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert dto["general_env_ids"] == [gen_b["id"]]
    draft = client.get(f"/api/v1/projects/chat-drafts/{md['id']}", headers=h_admin1).json()
    assert draft["general_env_ids"] == [gen_b["id"]]


# ---------------------------------------------------------------- 协调者上下文
def test_build_context_includes_general_env_scopes_and_no_secrets(client, h_admin1, app, fake_remote, fake_targets):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="协调者通用环境项目")
    pid = project["id"]
    train = _create_env(client, h_admin1, TRAIN_ENV_PAYLOAD)
    assert client.put(f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": train["id"]}).status_code == 200
    test_env = _create_env(client, h_admin1, TEST_ENV_PAYLOAD)
    assert client.put(f"/api/v1/projects/{pid}/test-env", headers=h_admin1, json={"env_id": test_env["id"]}).status_code == 200
    gen_a = _create_env(client, h_admin1, GEN_ENV_A_PAYLOAD)
    gen_b = _create_env(client, h_admin1, GEN_ENV_B_PAYLOAD)
    assert _bind_general(client, h_admin1, pid, [gen_a["id"], gen_b["id"]]).status_code == 200
    g = _make_goal(client, h_admin1, pid)

    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        ctx, scopes = coordinator._build_context(db, goal, goal.project.owner_id, settings=app.state.settings)

    assert [s.env_id for s in scopes.general_scopes] == [gen_a["id"], gen_b["id"]]
    scope_a = scopes.general_scopes[0].scope
    assert scope_a is not None and scopes.general_scopes[0].error == ""
    assert scope_a.target.host == "10.0.0.7"
    expected_roots = ["/data/general-a/ref", "/data/general-a", f"/data/general-a/p{pid}"]
    assert scope_a.read_roots == expected_roots
    assert scope_a.write_roots == expected_roots
    assert scope_a.base == "/data/general-a/ref"
    assert scope_a.activate_cmd == "source /opt/general-a.sh"
    scope_b = scopes.general_scopes[1].scope
    assert scope_b is not None and scope_b.target.host == "10.0.0.8"
    assert scope_b.base == "/data/general-b/ref"
    assert scopes.general_scopes[0].name == "通用机 A"
    # 原有训练/测试 scope 不受影响
    assert scopes.training_scope is not None and scopes.test_scope is not None and scopes.test_scope.write_roots == []

    env_ctx = ctx["环境"]
    assert "运行环境（训练环境）" in env_ctx and "测试环境" in env_ctx and "环境说明" in env_ctx
    general_ctx = env_ctx["通用环境"]
    assert isinstance(general_ctx, list) and [item["id"] for item in general_ctx] == [gen_a["id"], gen_b["id"]]
    first = general_ctx[0]
    assert first["名称"] == "通用机 A"
    assert "可读写" in first["状态"]
    assert first["参考目录"] == "/data/general-a/ref"
    assert first["工作根目录"] == f"/data/general-a/p{pid}"
    # ctx 中不出现任何凭据
    dumped = json.dumps(ctx, ensure_ascii=False, default=str)
    for secret in ("general-pw-a!", "general-pw-b!", "s3cret-pw!", "test-pw!", "remote-pw-"):
        assert secret not in dumped


def test_build_context_no_general_env_and_credential_error(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="无通用环境项目")
    pid = project["id"]
    g = _make_goal(client, h_admin1, pid)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        ctx, scopes = coordinator._build_context(db, goal, goal.project.owner_id, settings=app.state.settings)
    assert scopes.general_scopes == []
    assert ctx["环境"]["通用环境"] == "未绑定通用环境"
    ok, summary, _ = coordinator._dispatch_env_tool(scopes, "read_file", {"env": "general", "env_id": 1, "path": "a"})
    assert ok is False and summary.startswith("通用环境不可用：")

    # 凭据读取失败：记录错误而不抛出
    gen = _create_env(client, h_admin1, GEN_ENV_A_PAYLOAD)
    assert _bind_general(client, h_admin1, pid, [gen["id"]]).status_code == 200

    def boom(*_a, **_k):
        raise ValueError("凭据解密失败，请重新填写密码或私钥")

    monkeypatch.setattr(training_env, "target_for", boom)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        ctx, scopes = coordinator._build_context(db, goal, goal.project.owner_id, settings=app.state.settings)
    assert len(scopes.general_scopes) == 1
    entry = scopes.general_scopes[0]
    assert entry.scope is None and "凭据解密失败" in entry.error
    assert "不可用" in ctx["环境"]["通用环境"][0]["状态"]
    ok, summary, _ = coordinator._dispatch_env_tool(scopes, "read_file", {"env": "general", "env_id": gen["id"], "path": "a"})
    assert ok is False and summary.startswith("通用环境不可用：") and "凭据解密失败" in summary


# ---------------------------------------------------------------- 工具分发
def test_dispatch_env_tool_general_read_write_and_guards(client, h_admin1, app, fake_remote, fake_targets):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="通用环境分发项目")
    pid = project["id"]
    train = _create_env(client, h_admin1, TRAIN_ENV_PAYLOAD)
    assert client.put(f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": train["id"]}).status_code == 200
    test_env = _create_env(client, h_admin1, TEST_ENV_PAYLOAD)
    assert client.put(f"/api/v1/projects/{pid}/test-env", headers=h_admin1, json={"env_id": test_env["id"]}).status_code == 200
    gen = _create_env(client, h_admin1, GEN_ENV_A_PAYLOAD)
    other_gen = _create_env(client, h_admin1, GEN_ENV_B_PAYLOAD)
    assert _bind_general(client, h_admin1, pid, [gen["id"]]).status_code == 200
    g = _make_goal(client, h_admin1, pid)
    fake_remote.listdir_map["/data/general-a/ref"] = [{"name": "notes.md", "is_dir": False, "size": 5}]
    fake_remote.files["/data/general-a/ref/notes.md"] = b"hello\n"

    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        _ctx, scopes = coordinator._build_context(db, goal, goal.project.owner_id, settings=app.state.settings)

    # 绑定通用环境：读写均可
    ok, summary, body = coordinator._dispatch_env_tool(
        scopes, "list_files", {"env": "general", "env_id": gen["id"], "path": "."},
    )
    assert ok is True and "notes.md" in body, summary
    ok, summary, body = coordinator._dispatch_env_tool(
        scopes, "read_file", {"env": "general", "env_id": gen["id"], "path": "notes.md"},
    )
    assert ok is True and "hello" in body and "notes.md" in summary, summary
    ok, summary, _ = coordinator._dispatch_env_tool(
        scopes, "search_files", {"env": "general", "env_id": gen["id"], "query": "hello", "path": "."},
    )
    assert ok is True, summary
    ok, summary, _ = coordinator._dispatch_env_tool(
        scopes, "write_file", {"env": "general", "env_id": gen["id"], "path": "out.txt", "content": "新内容\n"},
    )
    assert ok is True, summary
    assert ("10.0.0.7", "/data/general-a/ref/out.txt", "新内容\n".encode("utf-8")) in fake_remote.write_calls
    ok, summary, _ = coordinator._dispatch_env_tool(
        scopes, "edit_file", {
            "env": "general", "env_id": gen["id"], "path": "out.txt", "old_string": "新内容", "new_string": "改后",
        },
    )
    assert ok is True, summary
    assert fake_remote.files["/data/general-a/ref/out.txt"] == "改后\n".encode("utf-8")
    ok, summary, _ = coordinator._dispatch_env_tool(
        scopes, "run_bash", {"env": "general", "env_id": gen["id"], "command": "echo hi"},
    )
    assert ok is True, summary
    assert any(c[0] == "run" and c[1] == "10.0.0.7" for c in fake_remote.calls)

    # env=general:<id> 等价写法
    ok, summary, body = coordinator._dispatch_env_tool(
        scopes, "read_file", {"env": f"general:{gen['id']}", "path": "notes.md"},
    )
    assert ok is True and "hello" in body, summary

    # 缺失 env_id / 非绑定 id（他人环境）/ 非法 id 全部拒绝且不触发远端调用
    before = len(fake_remote.calls)
    for args in (
        {"env": "general", "path": "notes.md"},
        {"env": "general", "env_id": other_gen["id"], "path": "notes.md"},
        {"env": "general", "env_id": 999999, "path": "notes.md"},
        {"env": "general", "env_id": "abc", "path": "notes.md"},
        {"env": "general:abc", "path": "notes.md"},
    ):
        ok, summary, _ = coordinator._dispatch_env_tool(scopes, "read_file", args)
        assert ok is False and summary.startswith("通用环境不可用："), (args, summary)
    assert len(fake_remote.calls) == before

    # 未知 env
    ok, summary, _ = coordinator._dispatch_env_tool(scopes, "list_files", {"env": "bogus"})
    assert ok is False and summary == "env 只能是 training / test / general"

    # test 环境：即使带 env_id 也拒绝写入与 run_bash
    for name, args in (
        ("write_file", {"env": "test", "env_id": gen["id"], "path": "a", "content": "x"}),
        ("edit_file", {"env": "test", "path": "a", "old_string": "x", "new_string": "y"}),
        ("run_bash", {"env": "test", "command": "ls"}),
    ):
        ok, summary, _ = coordinator._dispatch_env_tool(scopes, name, args)
        assert ok is False and summary == "测试环境只读，仅支持读取测试集", name
    assert not any(c[1] == "10.0.0.6" for c in fake_remote.calls)

    # training 环境：可写范围保持原有约束（写入实验工作目录外拒绝）
    ok, summary, _ = coordinator._dispatch_env_tool(
        scopes, "write_file", {"path": "/data/general-a/ref/out.txt", "content": "x"},
    )
    assert ok is False, summary


def test_coordinator_chat_stream_uses_general_env_tools(client, h_admin1, app, fake_remote, fake_targets):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="通用环境对话项目")
    pid = project["id"]
    gen = _create_env(client, h_admin1, GEN_ENV_A_PAYLOAD)
    assert _bind_general(client, h_admin1, pid, [gen["id"]]).status_code == 200
    g = _make_goal(client, h_admin1, pid)
    fake_remote.dirs.add("/data/general-a/ref")
    fake_remote.files["/data/general-a/ref/notes.md"] = b"hello\n"

    steps = [
        ("read_file", {"env": "general", "env_id": gen["id"], "path": "notes.md", "purpose": "读取通用环境说明"}, "t1"),
        ("write_file", {"env": "general", "env_id": gen["id"], "path": "result.txt", "content": "OK\n", "purpose": "写结果"}, "t2"),
        ("edit_file", {
            "env": "general", "env_id": gen["id"], "path": "result.txt", "old_string": "OK", "new_string": "DONE",
            "purpose": "改结果",
        }, "t3"),
        ("run_bash", {"env": "general", "env_id": gen["id"], "command": "ls", "purpose": "查看目录"}, "t4"),
    ]
    outputs: dict[str, str] = {}
    schemas: list[dict] = []
    events = _run_turn(
        app, client, h_admin1, g["id"], "用通用环境", _tool_turn_handler(steps, outputs, schemas=schemas),
    )
    assert events[-1]["type"] == "done"
    results = {e["id"]: e for e in events if e["type"] == "tool_result"}
    for cid in ("t1", "t2", "t3", "t4"):
        assert results[cid]["ok"] is True, (cid, results[cid])
    assert fake_remote.files["/data/general-a/ref/result.txt"] == b"DONE\n"
    assert all(c[1] != "10.0.0.5" for c in fake_remote.calls)

    # schema：协调者工具含写入工具、env 枚举含 general、env_id 可选整数，且共享常量未被修改
    sent = schemas[0]
    for name in ("list_files", "read_file", "search_files", "write_file", "edit_file", "run_bash"):
        props = sent[name]["parameters"]["properties"]
        assert props["env"]["enum"] == ["training", "test", "general"], name
        assert "env_id" in props and props["env_id"]["type"] == "integer", name
    assert "测试环境只读" in sent["write_file"]["description"]
    assert "测试环境只读" in sent["edit_file"]["description"]
    assert "通用环境" in sent["run_bash"]["description"]
    from app.services import agent

    assert agent.REMOTE_ENV_PROP["enum"] == ["training", "test"]
    shared_write = next(t for t in agent.FILE_WRITE_TOOLS if t["function"]["name"] == "write_file")
    assert "env_id" not in shared_write["function"]["parameters"]["properties"]


# ---------------------------------------------------------------- read_project_config
def test_read_project_config_includes_general_envs(client, h_admin1, app):
    project = create_project(client, h_admin1, name="配置读取通用环境")
    pid = project["id"]
    gen = _create_env(client, h_admin1, GEN_ENV_A_PAYLOAD)
    assert _bind_general(client, h_admin1, pid, [gen["id"]]).status_code == 200
    g = _make_goal(client, h_admin1, pid)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        owner = db.get(User, goal.project.owner_id)
        ok, msg, data = coordinator_tools.execute(db, owner, g["id"], "read_project_config", {})
        assert ok, msg
        payload = json.loads(data)
    assert payload["general_envs"] == [{
        "id": gen["id"], "name": "通用机 A", "host": "10.0.0.7",
        "remote_root": "/data/general-a", "reference_dir": "/data/general-a/ref",
    }]
    assert "password" not in data and gen["id"] == payload["general_envs"][0]["id"]
