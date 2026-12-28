"""协调者远端环境：文件/命令工具经 SSH 在训练环境/测试环境执行，不读取平台本机目录。

覆盖：
- 配置了训练环境 + 独立测试环境时 _build_context 生成两个环境信息与远端 scope，且 ctx 不含凭据；
- stream_chat 中 env=training 走训练环境 scope，env=test 走测试环境 scope 且只读（run_bash 被拒绝）；
- env 非法值报错；未配置运行环境时报错且不读取本机文件；
- system prompt / 工具 schema 含训练环境、测试环境与 env 说明。
全部走真实 FastAPI 路由 + 假 LLM（httpx.MockTransport）与 monkeypatch 的 remote_ssh 层。
"""

from __future__ import annotations

import json

import httpx
import pytest

from app.models import Experiment, Goal, User
from app.services import agent, coordinator, remote_ssh, training_env
from tests.conftest import configure_agent, create_goal
from tests.test_agent_test_env import (
    RecordingRemote,
    _setup_project_with_test_env,
    _sse_response,
    _sse_text,
    _sse_tool,
)

TEST_SET_DESC = "噪声场景，仅用于最终验收"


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
            auth_type="password", password="remote-password", cache_key=f"env:{env.id}",
        )

    monkeypatch.setattr(training_env, "target_for", target_for)
    return calls


def _owner_id(client, headers) -> int:
    r = client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _add_experiment(app, goal_id, *, env_id, remote_dir=None, workspace=None, serial=1) -> int:
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=serial, kind=0, slot=serial - 1, device="GPU 0",
            dataset={}, tests=[], prompt_snapshot="任务书", state="running",
            env_id=env_id, remote_dir=remote_dir, workspace=workspace,
        )
        db.add(exp)
        db.commit()
        return exp.id


def _make_goal(client, headers, project_id, name="远端协调目标"):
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


def _tool_turn_handler(steps, tool_outputs, prompts=None, schemas=None, final_text="已完成查看。"):
    """按顺序发出 steps 中的工具调用；收到 tool 结果后返回最终文本。"""
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if prompts is not None:
            prompts.append("\n".join(str(m.get("content") or "") for m in body["messages"]))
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


# ---------------------------------------------------------------- (a) _build_context 环境信息
def test_build_context_envs_and_no_secrets(client, h_admin1, app, fake_remote, fake_targets):
    configure_agent(client, h_admin1)
    project, env, test_env = _setup_project_with_test_env(
        client, h_admin1, app,
        separate=True,
        tests=[("噪声场景", "/data/test_noise", TEST_SET_DESC)],
    )
    pid = project["id"]
    goal_dto = _make_goal(client, h_admin1, pid)
    remote_dir = f"/data/orbit/p{pid}/g{goal_dto['id']}/exp-000001"
    _add_experiment(app, goal_dto["id"], env_id=env["id"], remote_dir=remote_dir, workspace=r"C:\local\exp1")
    _add_experiment(app, goal_dto["id"], env_id=env["id"], remote_dir=None, workspace="/data/orbit/p1/g1/exp-000002", serial=2)

    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        ctx, scopes = coordinator._build_context(db, goal, goal.project.owner_id, settings=app.state.settings)

    # scope：训练环境 run_bash 可写（训练目录可写、测试集保持只读），含参考目录/项目工作根/远端实验目录，不含本地 Windows 路径
    assert scopes.training_scope is not None and scopes.test_scope is not None
    train_scope = scopes.training_scope
    assert train_scope.target.host == "10.0.0.5"
    assert "/data/ref-project" in train_scope.write_roots
    assert f"/data/orbit/p{pid}" in train_scope.write_roots
    assert remote_dir in train_scope.write_roots
    assert "/data/test_noise" not in train_scope.write_roots
    assert "/data/ref-project" in train_scope.read_roots
    assert f"/data/orbit/p{pid}" in train_scope.read_roots
    assert "/data/orbit" in train_scope.read_roots
    assert remote_dir in train_scope.read_roots
    assert "/data/orbit/p1/g1/exp-000002" in train_scope.read_roots
    assert train_scope.base == "/data/ref-project"
    assert not any("C:" in r or "\\" in r for r in train_scope.read_roots)
    # 有独立测试环境时，测试集路径不并入训练只读根
    assert "/data/test_noise" not in train_scope.read_roots
    assert scopes.training_error == ""

    test_scope = scopes.test_scope
    assert test_scope.target.host == "10.0.0.6"
    assert test_scope.write_roots == []
    assert "/data/test" in test_scope.read_roots and "/data/test_noise" in test_scope.read_roots
    assert "/data/test-ref" in test_scope.read_roots and "/data/orbit-test" in test_scope.read_roots
    assert test_scope.base == "/data/test"
    assert scopes.test_error == ""

    # 上下文的「环境」块
    env_ctx = ctx["环境"]
    assert "SSH" in env_ctx["环境说明"] and "env=training" in env_ctx["环境说明"] and "env=test" in env_ctx["环境说明"]
    train_ctx = env_ctx["运行环境（训练环境）"]
    assert train_ctx["名称"] == "A100 训练机"
    assert train_ctx["状态"] == "已配置"
    assert train_ctx["参考目录"] == "/data/ref-project"
    assert train_ctx["工作根目录"] == f"/data/orbit/p{pid}"
    assert train_ctx["实验工作目录"] == {"#2": "/data/orbit/p1/g1/exp-000002", "#1": remote_dir}
    test_ctx = env_ctx["测试环境"]
    assert test_ctx["名称"] == "测试机"
    assert test_ctx["状态"].startswith("已配置")
    assert "只读" in test_ctx["说明"]
    assert any(t["路径"] == "/data/test_noise" and t["名称"] == "噪声场景" for t in test_ctx["测试集"])
    assert test_ctx["根目录"] == {"参考目录": "/data/test-ref", "工作根目录": "/data/orbit-test"}

    # 上下文与元信息里绝不出现密码、主机、用户名等凭据/敏感信息
    dumped = json.dumps({"ctx": ctx, "train_env": scopes.training_env, "test_env": scopes.test_env},
                        ensure_ascii=False, default=str)
    for secret in ("s3cret-pw!", "test-pw!", "10.0.0.5", "10.0.0.6", "trainer", "tester", "remote-password"):
        assert secret not in dumped, secret


def test_build_context_without_env_reports_unconfigured(client, h_admin1, app):
    configure_agent(client, h_admin1)
    from tests.conftest import create_project

    p = create_project(client, h_admin1, name="无环境项目")
    g = _make_goal(client, h_admin1, p["id"])
    fake_local = __file__
    _add_experiment(app, g["id"], env_id=None, remote_dir=None, workspace=fake_local)

    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        ctx, scopes = coordinator._build_context(db, goal, goal.project.owner_id, settings=app.state.settings)
        assert scopes.training_scope is None and scopes.test_scope is None
        assert "未配置运行环境" in scopes.training_error
        assert "未配置独立测试环境" in scopes.test_error
        train_ctx = ctx["环境"]["运行环境（训练环境）"]
        assert train_ctx["名称"] == "未配置" and "未配置" in train_ctx["状态"]
        assert "未配置" in ctx["环境"]["测试环境"]["状态"]
        # 本机路径不会进入环境块与 scope（按 JSON 转义后的形式比对，Windows 反斜杠路径同样有效）
        local_needle = json.dumps(fake_local, ensure_ascii=False)[1:-1]
        assert local_needle not in json.dumps(ctx, ensure_ascii=False, default=str)
        # settings 为 None 时也不崩：按不可用处理
        ctx2, scopes2 = coordinator._build_context(db, goal, goal.project.owner_id)
        assert scopes2.training_scope is None and scopes2.test_scope is None
        assert ctx2["环境"]["运行环境（训练环境）"]["状态"].startswith("未配置")


def test_build_context_without_settings_reports_unavailable(client, h_admin1, app, fake_remote, fake_targets):
    configure_agent(client, h_admin1)
    project, env, test_env = _setup_project_with_test_env(client, h_admin1, app, separate=True)
    g = _make_goal(client, h_admin1, project["id"])
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        ctx, scopes = coordinator._build_context(db, goal, goal.project.owner_id, settings=None)
    assert scopes.training_scope is None and scopes.test_scope is None
    assert "未提供平台配置" in scopes.training_error
    assert "未提供平台配置" in scopes.test_error
    assert "不可用" in ctx["环境"]["运行环境（训练环境）"]["状态"]
    assert "不可用" in ctx["环境"]["测试环境"]["状态"]


# ---------------------------------------------------------------- (b) env=training 走训练环境
def test_stream_chat_training_env_tools(client, h_admin1, app, fake_remote, fake_targets):
    configure_agent(client, h_admin1)
    project, env, test_env = _setup_project_with_test_env(client, h_admin1, app, separate=True)
    g = _make_goal(client, h_admin1, project["id"])
    fake_remote.listdir_map["/data/ref-project"] = [{"name": "train.py", "is_dir": False, "size": 10}]
    fake_remote.files["/data/ref-project/train.py"] = b"lr = 0.001\n"

    steps = [
        ("list_files", {"env": "training", "path": "/data/ref-project", "purpose": "查看训练工程"}, "c1"),
        ("read_file", {"env": "training", "path": "/data/ref-project/train.py", "purpose": "读取训练脚本"}, "c2"),
        ("search_files", {"env": "training", "query": "lr", "path": "/data/ref-project", "purpose": "搜索学习率"}, "c3"),
        ("run_bash", {"env": "training", "command": "ls", "purpose": "查看目录"}, "c4"),
        ("run_bash", {"command": "pwd", "purpose": "默认训练环境"}, "c5"),
    ]
    outputs: dict[str, str] = {}
    schemas: list[dict] = []
    events = _run_turn(
        app, client, h_admin1, g["id"], "看看训练工程",
        _tool_turn_handler(steps, outputs, schemas=schemas),
    )
    assert events[-1]["type"] == "done"
    results = {e["id"]: e for e in events if e["type"] == "tool_result"}
    assert all(results[cid]["ok"] for cid in ("c1", "c2", "c3", "c4", "c5"))
    assert "train.py" in outputs["c1"]
    assert "lr = 0.001" in outputs["c2"]

    # 所有调用都只落在训练环境主机
    assert fake_remote.calls
    assert {call[1] for call in fake_remote.calls} == {"10.0.0.5"}
    assert ("listdir", "10.0.0.5", "/data/ref-project") in fake_remote.calls
    assert ("read_file", "10.0.0.5", "/data/ref-project/train.py") in fake_remote.calls
    run_calls = [c for c in fake_remote.calls if c[0] == "run"]
    assert run_calls and all(c[1] == "10.0.0.5" for c in run_calls)
    # run_bash 经 remote_tools：加载激活命令并进入基准工作目录（search_files 也经 run 执行，按命令区分）
    bash_calls = [c for c in run_calls if "export PYTHONIOENCODING=utf-8" in c[2]]
    assert len(bash_calls) == 2
    script = bash_calls[0][2]
    assert script.splitlines()[0] == "source /opt/env.sh"
    assert "cd /data/ref-project || exit 97" in script

    # 模型看到的工具 schema 含 env 枚举
    for tool in ("list_files", "read_file", "search_files", "write_file", "edit_file", "run_bash"):
        assert schemas[0][tool]["parameters"]["properties"]["env"]["enum"] == ["training", "test", "general"], tool


# ---------------------------------------------------------------- (c) env=test 只读测试环境
def test_stream_chat_test_env_readonly(client, h_admin1, app, fake_remote, fake_targets):
    configure_agent(client, h_admin1)
    project, env, test_env = _setup_project_with_test_env(
        client, h_admin1, app,
        separate=True,
        tests=[("噪声场景", "/data/test_noise", TEST_SET_DESC)],
    )
    g = _make_goal(client, h_admin1, project["id"])
    fake_remote.listdir_map["/data/test_noise"] = [{"name": "gt.json", "is_dir": False, "size": 12}]
    fake_remote.files["/data/test_noise/gt.json"] = b'{"label": 1}\n'

    steps = [
        ("list_files", {"env": "test", "path": "/data/test_noise", "purpose": "查看测试集"}, "t1"),
        ("read_file", {"env": "test", "path": "/data/test_noise/gt.json", "purpose": "读取测试标注"}, "t2"),
        ("search_files", {"env": "test", "query": "label", "path": "/data/test_noise", "purpose": "搜索测试标注"}, "t3"),
        ("run_bash", {"env": "test", "command": "rm -rf /data/test_noise", "purpose": "尝试修改测试集"}, "t4"),
    ]
    outputs: dict[str, str] = {}
    events = _run_turn(
        app, client, h_admin1, g["id"], "看看测试集",
        _tool_turn_handler(steps, outputs),
    )
    assert events[-1]["type"] == "done"
    results = {e["id"]: e for e in events if e["type"] == "tool_result"}
    assert results["t1"]["ok"] is True and "gt.json" in outputs["t1"]
    assert results["t2"]["ok"] is True and '"label": 1' in outputs["t2"]
    assert results["t3"]["ok"] is True
    assert results["t4"]["ok"] is False and "测试环境只读，仅支持读取测试集" in results["t4"]["summary"]

    # 读工具走测试环境主机；search_files 经 run 执行只读 find/grep，run_bash 的 rm 未在测试环境执行
    assert ("listdir", "10.0.0.6", "/data/test_noise") in fake_remote.calls
    assert ("read_file", "10.0.0.6", "/data/test_noise/gt.json") in fake_remote.calls
    assert not any(c[0] == "run" and "rm -rf" in c[2] for c in fake_remote.calls)
    assert not fake_remote.write_calls

    # 直接分发：测试环境拒绝写入/编辑/run_bash；未知 env 报错；未绑定通用环境时 general 报错
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        _ctx, scopes = coordinator._build_context(db, goal, goal.project.owner_id, settings=app.state.settings)
    for name, args in (
        ("write_file", {"env": "test", "path": "a", "content": "x"}),
        ("edit_file", {"env": "test", "path": "a", "old_string": "x", "new_string": "y"}),
        ("run_bash", {"env": "test", "command": "ls"}),
    ):
        ok, summary, _ = coordinator._dispatch_env_tool(scopes, name, args)
        assert ok is False and summary == "测试环境只读，仅支持读取测试集", name
    ok, summary, _ = coordinator._dispatch_env_tool(scopes, "list_files", {"env": "bogus"})
    assert ok is False and summary == "env 只能是 training / test / general"
    ok, summary, _ = coordinator._dispatch_env_tool(scopes, "list_files", {"env": "general", "env_id": 1})
    assert ok is False and summary.startswith("通用环境不可用：")
    # 协调者工具集含写入工具（仅训练环境可写范围与通用环境允许写入，测试环境只读拒绝）
    names = {t["function"]["name"] for t in coordinator.CHAT_TOOLS}
    assert "write_file" in names and "edit_file" in names
    assert {"list_files", "read_file", "search_files", "run_bash"} <= names


# ---------------------------------------------------------------- (e) 未配置训练环境
def test_unconfigured_training_env_reports_error_without_local_read(client, h_admin1, app, fake_remote, fake_targets):
    configure_agent(client, h_admin1)
    from tests.conftest import create_project

    p = create_project(client, h_admin1, name="未配置运行环境项目")
    g = _make_goal(client, h_admin1, p["id"])
    outputs: dict[str, str] = {}
    steps = [
        ("list_files", {"env": "training", "path": __file__, "purpose": "尝试读取本机"}, "e1"),
        ("read_file", {"path": __file__, "purpose": "默认训练环境读取本机"}, "e2"),
        ("run_bash", {"env": "training", "command": "dir", "purpose": "尝试本机命令"}, "e3"),
    ]
    events = _run_turn(
        app, client, h_admin1, g["id"], "看看文件",
        _tool_turn_handler(steps, outputs),
    )
    assert events[-1]["type"] == "done"
    results = {e["id"]: e for e in events if e["type"] == "tool_result"}
    for cid in ("e1", "e2", "e3"):
        assert results[cid]["ok"] is False
        assert results[cid]["summary"] == "运行环境不可用：项目未配置运行环境，无法访问远端文件"
    # 未触发任何远端调用，也未读取本机文件
    assert fake_remote.calls == []
    assert fake_remote.write_calls == []

    # 直接分发同样报错
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        _ctx, scopes = coordinator._build_context(db, goal, goal.project.owner_id, settings=app.state.settings)
    ok, summary, _ = coordinator._dispatch_env_tool(scopes, "list_files", {"path": "."})
    assert ok is False and summary == "运行环境不可用：项目未配置运行环境，无法访问远端文件"
    ok, summary, _ = coordinator._dispatch_env_tool(scopes, "list_files", {"env": "test", "path": "."})
    assert ok is False and summary.startswith("测试环境不可用：未配置独立测试环境")


def test_training_env_test_paths_merged_when_no_separate_test_env(client, h_admin1, app, fake_remote, fake_targets):
    configure_agent(client, h_admin1)
    project, env, _test_env = _setup_project_with_test_env(
        client, h_admin1, app,
        separate=False,
        tests=[("噪声场景", "/data/test_noise", TEST_SET_DESC)],
    )
    g = _make_goal(client, h_admin1, project["id"])
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        ctx, scopes = coordinator._build_context(db, goal, goal.project.owner_id, settings=app.state.settings)
    assert scopes.test_scope is None
    assert "未配置独立测试环境" in scopes.test_error
    assert scopes.training_scope is not None
    assert "/data/test_noise" in scopes.training_scope.read_roots
    assert "/data/test_noise" not in scopes.training_scope.write_roots
    # 训练环境目录的 run_bash 可写；测试集目录保持只读，不能用 run_bash 进入
    assert scopes.training_scope.write_roots
    ok, summary, _ = coordinator._dispatch_env_tool(
        scopes, "run_bash", {"command": "ls", "cwd": "/data/ref-project"},
    )
    assert ok is True, summary
    ok, summary, _ = coordinator._dispatch_env_tool(
        scopes, "run_bash", {"command": "ls", "cwd": "/data/test_noise"},
    )
    assert ok is False and "只读" in summary
    ctx_test = ctx["环境"]["测试环境"]
    assert "未配置" in ctx_test["状态"]
    assert "env=training" in ctx_test["说明"]


# ---------------------------------------------------------------- (f) system prompt / 工具说明
def test_system_prompt_and_tool_descriptions_mention_envs(client, h_admin1, app):
    configure_agent(client, h_admin1)
    from tests.conftest import create_project

    p = create_project(client, h_admin1, name="提示词项目")
    g = _make_goal(client, h_admin1, p["id"])
    rule = coordinator.COORDINATOR_TOOL_RULE
    for kw in (
        "训练环境", "测试环境", "env=training", "env=test", "SSH", "只读",
        "run_bash", "未配置独立测试环境", "运行环境未配置", "purpose",
    ):
        assert kw in rule, kw
    assert "平台后端主机" not in rule and "PowerShell" not in rule
    assert "本机" in rule
    assert "purpose" in rule and "不超过 30 字" in rule

    app.state.settings.llm_agents_enabled = True
    try:
        data = client.get(f"/api/v1/goals/{g['id']}/coordinator/messages", headers=h_admin1).json()
    finally:
        app.state.settings.llm_agents_enabled = False
    prompt = data["system_prompt"]
    assert "训练环境" in prompt and "测试环境" in prompt and "env=training" in prompt and "env=test" in prompt
    tools = {t["name"]: t for t in data["available_tools"]}
    for name in ("list_files", "read_file", "search_files", "run_bash"):
        assert name in tools, name
        assert "env" in tools[name]["description"] or "环境" in tools[name]["description"], name
    assert "通过 SSH" in tools["run_bash"]["description"]
    assert "平台后端主机" not in tools["run_bash"]["description"]
    assert "测试环境只读" in tools["run_bash"]["description"]
    assert "可写" in tools["run_bash"]["description"]

    # 共享常量未被原地修改
    assert "平台后端主机" in agent.RUN_BASH_TOOL["function"]["description"]
    shared_list = next(t for t in agent.FILE_READ_TOOLS if t["function"]["name"] == "list_files")
    assert shared_list["function"]["description"] == "列出目录中的文件与子目录（只读）。"


def test_chat_tools_schema_env_enum():
    by_name = {t["function"]["name"]: t["function"] for t in coordinator.CHAT_TOOLS}
    for name in ("list_files", "read_file", "search_files", "write_file", "edit_file", "run_bash"):
        props = by_name[name]["parameters"]["properties"]
        assert "purpose" in props, name
        assert props["env"]["type"] == "string" and props["env"]["enum"] == ["training", "test", "general"], name
        assert props["env_id"]["type"] == "integer", name
    assert "SSH" in by_name["run_bash"]["description"]
    assert "test" in by_name["run_bash"]["description"]
    for name in ("list_files", "read_file", "search_files"):
        assert "env" in by_name[name]["description"] or "环境" in by_name[name]["description"], name
