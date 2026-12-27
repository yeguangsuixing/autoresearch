"""草稿 Agent 与执行者 Agent 的「独立测试环境」支持测试。

覆盖：configure_training_env(role=test) 绑定/标签/结果、read_training_env 返回 test_env、
草稿状态行/上下文/快照、草稿远端只读工具按 env/路径路由、执行者 Agent env=test 只读访问与未配置报错、
独立测试环境 SSH target 构造失败容错、运行环境与测试环境相同时测试集路径并入训练只读根。
全部走真实 FastAPI 路由 + 假 LLM（httpx.MockTransport）与 monkeypatch 的 remote_ssh 层。
"""

from __future__ import annotations

import json
from contextlib import contextmanager

import httpx
import pytest

from app.core.config import Settings
from app.models import ConversationDraft, Experiment, Goal, TrainingEnv, User
from app.services import remote_ssh
from app.services.agent import (
    DRAFT_TOOLS,
    WORKSPACE_TOOLS,
    _dispatch_remote_workspace_tool,
    _draft_context,
    _draft_env_status_line,
    _draft_remote_tool_for,
    _draft_snapshot,
    _text_hits_path,
    experiment_workspace_agent,
)
from tests.conftest import configure_agent, create_goal, create_project

TRAIN_ENV_PAYLOAD = {
    "name": "A100 训练机",
    "host": "10.0.0.5",
    "port": 2222,
    "username": "trainer",
    "auth_type": "password",
    "password": "s3cret-pw!",
    "remote_root": "/data/orbit",
    "reference_dir": "/data/ref-project",
    "activate_cmd": "source /opt/env.sh",
    "max_parallel": 2,
}

TEST_ENV_PAYLOAD = {
    "name": "测试机",
    "kind": "test",
    "host": "10.0.0.6",
    "port": 2200,
    "username": "tester",
    "auth_type": "password",
    "password": "test-pw!",
    "remote_root": "/data/orbit-test",
    "reference_dir": "/data/test-ref",
    "activate_cmd": "source /opt/test-env.sh",
}

METRICS_SCRIPT = (
    "import json\n"
    "print(json.dumps({'name': '准确率', 'value': 0.91}, ensure_ascii=False))\n"
)

TEST_SET_DESC = "噪声场景，仅用于最终验收"


# ---------------------------------------------------------------- fixtures / helpers
@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'agent.db'}",
        sim_autostart=False,
        seed_demo=False,
        jwt_secret="test-secret-key-for-jwt-signing-0123456789",
        fernet_secret="test-fernet-secret-0123456789",
        frontend_dist=str(tmp_path / "no-dist"),
        workspace_dir=str(tmp_path / "workspaces"),
        upload_dir=str(tmp_path / "uploads"),
        llm_timeout_seconds=5.0,
        llm_max_retries=0,
        llm_retry_backoff_seconds=0.0,
        llm_agents_enabled=False,
        # 后台预生成摘要会起线程并额外调用压缩模型：测试中关闭，避免后台线程干扰或退出挂起
        compact_precompute=False,
        # 后台存储采样会与对话事件写入争抢 SQLite 写锁：测试中关闭
        storage_sampler_enabled=False,
        # 若意外走到真实 SSH，用极短超时快速失败，避免挂起等待连接/认证/命令超时
        ssh_connect_timeout_seconds=0.2,
        ssh_banner_timeout_seconds=0.2,
        ssh_auth_timeout_seconds=0.2,
        ssh_command_timeout_seconds=1.0,
        ssh_poll_interval_seconds=0.05,
        remote_launch_timeout_seconds=5.0,
    )


@pytest.fixture
def install_llm(app):
    def install(handler):
        app.state.llm_transport = httpx.MockTransport(handler)
        return app.state.llm_transport

    yield install
    app.state.llm_transport = None


@contextmanager
def _roles_on(app):
    app.state.settings.llm_agents_enabled = True
    try:
        yield
    finally:
        app.state.settings.llm_agents_enabled = False


def _sse_response(*chunks: dict, model: str = "orbit-demo") -> httpx.Response:
    body = "".join("data: " + json.dumps(c, ensure_ascii=False) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "text/event-stream"})


def _sse_text(text: str, model: str = "orbit-demo", pieces: int = 2) -> list[dict]:
    size = max(1, (len(text) + pieces - 1) // pieces)
    return [
        {
            "id": "s", "object": "chat.completion.chunk", "model": model,
            "choices": [{"index": 0, "delta": {"content": text[i:i + size]}, "finish_reason": None}],
        }
        for i in range(0, len(text), size)
    ]


def _sse_tool(name: str, args: dict, call_id: str = "call_1", text: str = "", model: str = "orbit-demo") -> list[dict]:
    chunks = []
    if text:
        chunks.append({
            "id": "s", "object": "chat.completion.chunk", "model": model,
            "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}],
        })
    raw = json.dumps(args, ensure_ascii=False)
    half = len(raw) // 2
    chunks.append({
        "id": "s", "object": "chat.completion.chunk", "model": model,
        "choices": [{
            "index": 0,
            "delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {"name": name, "arguments": raw[:half]}}]},
            "finish_reason": None,
        }],
    })
    chunks.append({
        "id": "s", "object": "chat.completion.chunk", "model": model,
        "choices": [{
            "index": 0,
            "delta": {"tool_calls": [{"index": 0, "function": {"arguments": raw[half:]}}]},
            "finish_reason": "tool_calls",
        }],
    })
    return chunks


def _parse_sse(text: str) -> list[dict]:
    events = []
    for block in text.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                raw = line[5:].strip()
                if raw and raw != "[DONE]":
                    events.append(json.loads(raw))
    return events


def _post_stream(client, headers, draft_id, payload: dict) -> list[dict]:
    r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/messages/stream", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return _parse_sse(r.text)


def _create_env(client, headers, payload: dict) -> dict:
    r = client.post("/api/v1/training-envs", headers=headers, json=dict(payload))
    assert r.status_code == 200, r.text
    return r.json()


class RecordingRemote:
    """按 target.host 记录调用的假远端，用于断言工具被路由到运行环境还是测试环境。"""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.dirs: set[str] = set()
        self.listdir_map: dict[str, list[dict]] = {}
        self.calls: list[tuple[str, str, str]] = []
        self.write_calls: list[tuple[str, str, bytes]] = []
        self.probe_calls: list[tuple[str, str, str]] = []
        self.probe_error: Exception | None = None
        self.probe_result = {
            "fingerprint": "SHA256:FP-TEST",
            "hostname": "node-01",
            "os": "Linux 6.1 x86_64",
            "python": "Python 3.11.8",
            "gpus": ["GPU 0: NVIDIA A100"],
            "disk_free": "1.5T",
            "remote_root_writable": True,
            "reference_dir_exists": True,
            "activate_ok": True,
            "activate_error": "",
        }

    def probe(self, target, *, remote_root, reference_dir, activate_cmd=None):
        self.probe_calls.append((target.host, remote_root, reference_dir))
        if self.probe_error is not None:
            raise self.probe_error
        return dict(self.probe_result)

    def listdir(self, target, path):
        self.calls.append(("listdir", target.host, path))
        if path in self.listdir_map:
            return list(self.listdir_map[path])
        if path in self.dirs:
            return [{"name": "train.py", "is_dir": False, "size": 10}]
        raise remote_ssh.RemoteError(f"远端目录不存在：{path}")

    def stat(self, target, path):
        self.calls.append(("stat", target.host, path))
        if path in self.dirs:
            return {"is_dir": True, "size": 0, "mtime": 1.0}
        if path in self.files:
            return {"is_dir": False, "size": len(self.files[path]), "mtime": 1.0}
        return None

    def read_file(self, target, path, *, max_bytes=256 * 1024):
        self.calls.append(("read_file", target.host, path))
        if path not in self.files:
            raise remote_ssh.RemoteError(f"远端文件不存在：{path}")
        return self.files[path][:max_bytes]

    def write_file(self, target, path, data):
        payload = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        self.calls.append(("write_file", target.host, path))
        self.write_calls.append((target.host, path, payload))
        self.files[path] = payload

    def run(self, target, command, *, timeout=20.0, max_output=200_000):
        self.calls.append(("run", target.host, command))
        return remote_ssh.RemoteResult(0, "ok\n", "", "SHA256:FP-TEST")


@pytest.fixture
def fake_remote(monkeypatch):
    fake = RecordingRemote()
    for name in ("probe", "listdir", "stat", "read_file", "write_file", "run"):
        monkeypatch.setattr(remote_ssh, name, getattr(fake, name))
    return fake


def _setup_project_with_test_env(client, headers, app, *, separate=True, tests=None):
    """创建项目、运行环境（+可选独立测试环境），返回 (project, env, test_env_or_none)。"""
    project = create_project(client, headers, name="测试环境项目")
    pid = project["id"]
    for name, path, desc in tests or []:
        r = client.post(
            f"/api/v1/projects/{pid}/tests",
            headers=headers,
            json={"name": name, "path": path, "description": desc},
        )
        assert r.status_code == 200, r.text
    env = _create_env(client, headers, TRAIN_ENV_PAYLOAD)
    r = client.put(f"/api/v1/projects/{pid}/training-env", headers=headers, json={"env_id": env["id"]})
    assert r.status_code == 200, r.text
    test_env = None
    if separate:
        test_env = _create_env(client, headers, TEST_ENV_PAYLOAD)
        r = client.put(f"/api/v1/projects/{pid}/test-env", headers=headers, json={"env_id": test_env["id"]})
        assert r.status_code == 200, r.text
    return project, env, test_env


def _add_experiment(app, project_id, goal_id, env_id, remote_dir):
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=0, device="GPU 0",
            dataset={}, tests=[], prompt_snapshot="任务书：把学习率改为 0.002", state="running",
            env_id=env_id, remote_dir=remote_dir, workspace=remote_dir,
        )
        db.add(exp)
        db.commit()
        return exp.id


# ---------------------------------------------------------------- schema
def test_configure_and_read_env_tool_schemas_and_workspace_env_selector():
    from app.services.agent import CONFIGURE_TRAINING_ENV_TOOL, READ_TRAINING_ENV_TOOL

    conf = CONFIGURE_TRAINING_ENV_TOOL["function"]
    role = conf["parameters"]["properties"]["role"]
    assert role["enum"] == ["training", "test"]
    assert "role=test" in conf["description"] and "测试环境" in conf["description"]
    assert "测试环境" in READ_TRAINING_ENV_TOOL["function"]["description"]

    for tools in (WORKSPACE_TOOLS, DRAFT_TOOLS):
        by_name = {t["function"]["name"]: t["function"]["parameters"]["properties"] for t in tools}
        for name in ("list_files", "read_file", "search_files", "write_file", "edit_file", "run_bash"):
            if name not in by_name:
                continue
            assert by_name[name]["env"]["enum"] == ["training", "test"], name
            assert by_name[name]["env"]["type"] == "string"

    # 草稿工具描述改为经 SSH 在远端环境执行，不再提及平台后端主机 / PowerShell；共享常量保持原样
    from app.services import agent as agent_svc

    draft_by_name = {t["function"]["name"]: t["function"] for t in DRAFT_TOOLS}
    for name in ("list_files", "read_file", "search_files", "run_bash"):
        desc = draft_by_name[name]["description"]
        assert "平台后端主机" not in desc and "PowerShell" not in desc, name
        assert "SSH" in desc and "env" in desc, name
    assert "平台后端主机" in agent_svc.RUN_BASH_TOOL["function"]["description"]
    assert "测试环境只读" in draft_by_name["run_bash"]["description"]


# ---------------------------------------------------------------- configure_training_env(role=...)
def test_configure_training_env_role_test_binds_test_env_and_label(client, h_admin1, app, install_llm, fake_remote):
    configure_agent(client, h_admin1)
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    args = {**TEST_ENV_PAYLOAD, "role": "test", "test": False, "purpose": "配置测试环境"}
    seen_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        last = body["messages"][-1]
        if last.get("role") == "tool":
            seen_payloads.append(json.loads(last["content"]))
            return _sse_response(*_sse_text("测试环境已配置。"))
        return _sse_response(*_sse_tool("configure_training_env", args, call_id="t1"))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, draft["id"], {"text": "配置测试环境 10.0.0.6"})

    call_ev = next(e for e in events if e["type"] == "tool_call")
    assert call_ev["arguments"]["password"] == "***"
    assert call_ev["arguments"]["role"] == "test"
    result_ev = next(e for e in events if e["type"] == "tool_result")
    assert result_ev["ok"] is True
    assert result_ev["summary"] == "测试环境 · 测试机 · tester@10.0.0.6:2200"

    assert len(seen_payloads) == 1
    payload = seen_payloads[0]
    assert payload["ok"] is True and payload["role"] == "test"
    assert payload["test_env_id"] == payload["env"]["id"]
    assert payload["env"]["name"] == "测试机"

    done = events[-1]
    assert done["type"] == "done"
    draft_dto = done["draft"]
    env_id = draft_dto["test_env_id"]
    assert env_id is not None
    assert draft_dto["env_id"] is None and draft_dto["env"] is None
    assert draft_dto["test_env"] == {
        "id": env_id, "name": "测试机", "host": "10.0.0.6", "port": 2200,
        "username": "tester", "remote_root": "/data/orbit-test", "reference_dir": "/data/test-ref",
    }
    tool_msg = next(m for m in draft_dto["messages"] if m.get("role") == "tool" and m.get("name") == "configure_training_env")
    assert tool_msg["ui"]["label"] == "配置测试环境"
    assert tool_msg["ui"]["ok"] is True
    assert "test-pw!" not in json.dumps(events, ensure_ascii=False)

    detail = client.get(f"/api/v1/projects/chat-drafts/{draft['id']}", headers=h_admin1).json()
    assert detail["test_env_id"] == env_id and detail["test_env"]["name"] == "测试机"
    assert detail["env_id"] is None

    with app.state.session_factory() as db:
        row = db.get(ConversationDraft, draft["id"])
        assert row.test_env_id == env_id and row.env_id is None
        assert db.get(TrainingEnv, env_id).name == "测试机"


def test_configure_training_env_role_training_default_and_invalid_role(client, h_admin1, app, install_llm, fake_remote):
    configure_agent(client, h_admin1)
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    args = {
        "name": "训练机", "host": "10.1.1.1", "username": "trainer", "password": "pw-1",
        "remote_root": "/data/orbit", "reference_dir": "/data/ref", "test": False, "purpose": "配置运行环境",
    }
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        last = body["messages"][-1]
        if last.get("role") == "tool":
            seen.append(json.loads(last["content"]))
            return _sse_response(*_sse_text("运行环境已配置。"))
        return _sse_response(*_sse_tool("configure_training_env", args, call_id="tr1"))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, draft["id"], {"text": "配置运行环境"})
    result_ev = next(e for e in events if e["type"] == "tool_result")
    assert result_ev["ok"] is True
    assert result_ev["summary"] == "训练机 · trainer@10.1.1.1:22"
    assert seen[0]["role"] == "training" and seen[0]["env_id"] == seen[0]["env"]["id"]
    assert "test_env_id" not in seen[0]
    done = events[-1]
    assert done["draft"]["env_id"] is not None and done["draft"]["test_env_id"] is None
    tool_msg = next(m for m in done["draft"]["messages"] if m.get("role") == "tool")
    assert tool_msg["ui"]["label"] == "配置运行环境"
    env_id = done["draft"]["env_id"]

    # 非法 role：报错且不创建环境、不改绑定
    bad_args = {
        "name": "坏角色", "host": "10.1.1.2", "username": "trainer", "password": "pw-2",
        "role": "both", "test": False, "purpose": "错误角色",
    }
    seen_bad: list[dict] = []

    def handler_bad(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        last = body["messages"][-1]
        if last.get("role") == "tool":
            seen_bad.append(json.loads(last["content"]))
            return _sse_response(*_sse_text("角色无效。"))
        return _sse_response(*_sse_tool("configure_training_env", bad_args, call_id="bad1"))

    install_llm(handler_bad)
    with _roles_on(app):
        events_bad = _post_stream(client, h_admin1, draft["id"], {"text": "用错误角色配置"})
    res_bad = next(e for e in events_bad if e["type"] == "tool_result")
    assert res_bad["ok"] is False
    assert res_bad["summary"] == "配置运行环境失败：role 只能是 training 或 test"
    assert seen_bad and seen_bad[0]["ok"] is False and seen_bad[0]["message"] == "role 只能是 training 或 test"
    done_bad = events_bad[-1]
    assert done_bad["draft"]["env_id"] == env_id and done_bad["draft"]["test_env_id"] is None
    with app.state.session_factory() as db:
        names = [e.name for e in db.query(TrainingEnv).all()]
        assert names == ["训练机"]


# ---------------------------------------------------------------- read_training_env
def test_read_training_env_returns_test_env_fields(client, h_admin1, app, install_llm, fake_remote):
    configure_agent(client, h_admin1)
    env = _create_env(client, h_admin1, TRAIN_ENV_PAYLOAD)
    test_env = _create_env(client, h_admin1, TEST_ENV_PAYLOAD)
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    fake_remote.listdir_map["/data/ref-project"] = [{"name": "train.py", "is_dir": False, "size": 12}]
    fake_remote.listdir_map["/data/test-ref"] = [{"name": "test.py", "is_dir": False, "size": 12}]
    seen: list[dict] = []

    def run_read():
        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            last = body["messages"][-1]
            if last.get("role") == "tool":
                seen.append(json.loads(last["content"]))
                return _sse_response(*_sse_text("已读取。"))
            return _sse_response(*_sse_tool("read_training_env", {"purpose": "查看运行环境"}, call_id="rd1"))

        install_llm(handler)
        with _roles_on(app):
            events = _post_stream(client, h_admin1, draft["id"], {"text": "查看运行环境"})
        return events

    # 1) 未配置任何环境：configured=False，且带 test_env_id/test_env 字段
    events0 = run_read()
    res0 = next(e for e in events0 if e["type"] == "tool_result")
    assert res0["ok"] is True and res0["summary"] == "未配置运行环境"
    assert seen[-1]["configured"] is False
    assert seen[-1]["test_env_id"] is None and seen[-1]["test_env"] is None

    # 2) 仅运行环境：test_env 为空
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft["id"])
        d.env_id = env["id"]
        db.commit()
    events1 = run_read()
    res1 = next(e for e in events1 if e["type"] == "tool_result")
    assert res1["summary"] == "运行环境 · A100 训练机（trainer@10.0.0.5）"
    assert seen[-1]["configured"] is True
    assert seen[-1]["test_env_id"] is None and seen[-1]["test_env"] is None

    # 3) 绑定独立测试环境：返回 test_env 摘要（不含凭据）
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft["id"])
        d.test_env_id = test_env["id"]
        db.commit()
    events2 = run_read()
    res2 = next(e for e in events2 if e["type"] == "tool_result")
    assert res2["summary"] == "运行环境 · A100 训练机（trainer@10.0.0.5）"
    payload = seen[-1]
    assert payload["configured"] is True
    assert payload["test_env_id"] == test_env["id"]
    assert payload["test_env"] == {
        "id": test_env["id"], "name": "测试机", "host": "10.0.0.6", "port": 2200,
        "username": "tester", "remote_root": "/data/orbit-test", "reference_dir": "/data/test-ref",
    }
    raw = json.dumps(events2, ensure_ascii=False)
    assert "s3cret-pw!" not in raw and "test-pw!" not in raw


# ---------------------------------------------------------------- 状态行 / 上下文 / 快照
def test_draft_status_context_snapshot_with_separate_test_env(client, h_admin1, app, fake_remote):
    env = _create_env(client, h_admin1, TRAIN_ENV_PAYLOAD)
    test_env = _create_env(client, h_admin1, TEST_ENV_PAYLOAD)
    draft_id = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()["id"]
    expected_test_summary = {
        "id": test_env["id"], "name": "测试机", "host": "10.0.0.6", "port": 2200,
        "username": "tester", "remote_root": "/data/orbit-test", "reference_dir": "/data/test-ref",
    }
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft_id)
        user = db.get(User, d.user_id)

        # 无任何环境
        assert "当前测试环境" not in _draft_env_status_line(db, d)
        assert _draft_context(db, d)["测试环境"] == "未配置"
        snap0 = _draft_snapshot(d, db, user)
        assert snap0["test_env"] is None and snap0["test_env_id"] is None

        # 仅运行环境：提示测试环境未单独配置
        d.env_id = env["id"]
        db.commit()
        line = _draft_env_status_line(db, d)
        assert "当前运行环境：A100 训练机" in line
        assert "测试环境未单独配置（与运行环境相同）；配置/修改测试环境用 configure_training_env(role='test')" in line
        assert "当前测试环境：" not in line
        assert _draft_context(db, d)["测试环境"] == "与运行环境相同"
        snap1 = _draft_snapshot(d, db, user)
        assert snap1["test_env"] is None and snap1["test_env_id"] is None

        # 独立测试环境：状态行、上下文与快照都带测试环境
        d.test_env_id = test_env["id"]
        db.commit()
        line2 = _draft_env_status_line(db, d)
        assert "当前测试环境：测试机（tester@10.0.0.6:2200），测试集位于该机器；" in line2
        assert "测试环境未单独配置" not in line2
        assert _draft_context(db, d)["测试环境"] == expected_test_summary
        snap2 = _draft_snapshot(d, db, user)
        assert snap2["test_env"] == expected_test_summary
        assert snap2["test_env_id"] == test_env["id"]

    detail = client.get(f"/api/v1/projects/chat-drafts/{draft_id}", headers=h_admin1).json()
    assert detail["test_env"] == expected_test_summary and detail["test_env_id"] == test_env["id"]


def test_draft_snapshot_falls_back_to_project_test_env_for_modify_draft(client, h_admin1, app, fake_remote):
    project = create_project(client, h_admin1, name="绑定测试环境的项目")
    pid = project["id"]
    env = _create_env(client, h_admin1, TRAIN_ENV_PAYLOAD)
    test_env = _create_env(client, h_admin1, TEST_ENV_PAYLOAD)
    assert client.put(f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": env["id"]}).status_code == 200
    assert client.put(f"/api/v1/projects/{pid}/test-env", headers=h_admin1, json={"env_id": test_env["id"]}).status_code == 200
    m = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1)
    assert m.status_code == 200, m.text
    modify_dto = m.json()
    modify_id = modify_dto["id"]
    # 修改项目草稿创建响应同样带 env / test_env 摘要
    assert modify_dto["env"]["id"] == env["id"]
    assert modify_dto["test_env"]["id"] == test_env["id"]
    # 模拟旧草稿：草稿自身未保存 test_env_id，回退项目绑定
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, modify_id)
        d.test_env_id = None
        db.commit()
    detail = client.get(f"/api/v1/projects/chat-drafts/{modify_id}", headers=h_admin1).json()
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, modify_id)
        user = db.get(User, d.user_id)
        snap = _draft_snapshot(d, db, user)
    assert detail["test_env"]["id"] == test_env["id"]
    assert snap["test_env"] == detail["test_env"]
    assert snap["test_env_id"] == detail["test_env_id"] is None


# ---------------------------------------------------------------- 草稿远端工具路由
def test_text_hits_path_prefix_boundaries():
    assert _text_hits_path("/data/test/a.txt", "/data/test") is True
    assert _text_hits_path("ls /data/test && cat x", "/data/test") is True
    assert _text_hits_path("/data/test", "/data/test/") is True
    assert _text_hits_path("D:\\data\\test\\a.txt", "/data/test") is True
    assert _text_hits_path("/data/test_noise/a.txt", "/data/test") is False
    assert _text_hits_path("/data/other", "/data/test") is False
    assert _text_hits_path("", "/data/test") is False
    assert _text_hits_path("/data/test/a.txt", "") is False


def test_draft_remote_tool_for_routes_by_env_and_test_paths(client, h_admin1, app, fake_remote):
    env = _create_env(client, h_admin1, TRAIN_ENV_PAYLOAD)
    test_env = _create_env(client, h_admin1, TEST_ENV_PAYLOAD)
    draft_id = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()["id"]
    fake_remote.files["/data/test_noise/gt.json"] = b'{"label": 1}\n'
    fake_remote.listdir_map["/data/test_noise"] = [{"name": "gt.json", "is_dir": False, "size": 12}]
    fake_remote.listdir_map["/data/test"] = [{"name": "base.json", "is_dir": False, "size": 12}]
    fake_remote.listdir_map["/data/ref-project"] = [{"name": "train.py", "is_dir": False, "size": 10}]
    fake_remote.listdir_map["/data/orbit"] = [{"name": "work", "is_dir": True, "size": 0}]
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft_id)
        settings = app.state.settings
        d.env_id = env["id"]
        d.tests = [["基准测试集", "/data/test"], ["噪声场景", "/data/test_noise", TEST_SET_DESC]]
        db.commit()

        # 未单独配置测试环境：env=test 明确报错
        ok, summary, _ = _draft_remote_tool_for(db, d, settings, "list_files", {"env": "test"})
        assert ok is False and summary.startswith("未配置独立测试环境（与运行环境相同或未配置）")
        assert 'env="training"' in summary
        # 未传 env：默认运行环境
        ok, summary, _ = _draft_remote_tool_for(db, d, settings, "list_files", {"path": "/data/ref-project"})
        assert ok is True
        assert fake_remote.calls[-1][:2] == ("listdir", "10.0.0.5")

        d.test_env_id = test_env["id"]
        db.commit()

        # env=test：走测试环境 scope，基准目录为第一个测试集路径（/data/test）
        ok, summary, body = _draft_remote_tool_for(db, d, settings, "list_files", {"env": "test", "path": "."})
        assert ok is True and "base.json" in summary + body
        assert fake_remote.calls[-1] == ("listdir", "10.0.0.6", "/data/test")

        # 未传 env 但 path 命中测试集路径 → 测试环境
        ok, summary, body = _draft_remote_tool_for(db, d, settings, "read_file", {"path": "/data/test_noise/gt.json"})
        assert ok is True and '"label": 1' in body
        assert fake_remote.calls[-1][:2] == ("read_file", "10.0.0.6")

        # 未传 env 但 command 命中测试集路径 → 测试环境；测试环境只读，run_bash 被拒绝
        runs_before = len([c for c in fake_remote.calls if c[0] == "run"])
        ok, summary, body = _draft_remote_tool_for(db, d, settings, "run_bash", {"command": "cat /data/test_noise/gt.json"})
        assert ok is False and summary == "测试环境只读，仅支持读取测试集"
        assert len([c for c in fake_remote.calls if c[0] == "run"]) == runs_before

        # env=test 显式调用 run_bash 同样被拒绝
        ok, summary, _ = _draft_remote_tool_for(db, d, settings, "run_bash", {"env": "test", "command": "ls"})
        assert ok is False and summary == "测试环境只读，仅支持读取测试集"
        assert len([c for c in fake_remote.calls if c[0] == "run"]) == runs_before

        # 未传 env 且不命中测试集路径 → 运行环境
        ok, summary, _ = _draft_remote_tool_for(db, d, settings, "list_files", {"path": "/data/ref-project"})
        assert ok is True and fake_remote.calls[-1][:2] == ("listdir", "10.0.0.5")

        # env=training 强制运行环境：测试集路径不在训练 scope 读根内 → 拒绝
        before_listdir = len([c for c in fake_remote.calls if c[0] == "listdir"])
        ok, summary, _ = _draft_remote_tool_for(
            db, d, settings, "list_files", {"env": "training", "path": "/data/test_noise"}
        )
        assert ok is False and "超出允许范围" in summary
        assert len([c for c in fake_remote.calls if c[0] == "listdir"]) == before_listdir

        # 非法 env
        ok, summary, _ = _draft_remote_tool_for(db, d, settings, "list_files", {"env": "other"})
        assert ok is False and summary == "env 只能是 training 或 test"


def test_draft_stream_routes_test_env_tool_and_reports_error(client, h_admin1, app, install_llm, fake_remote):
    """端到端：草稿对话里 list_files(env="test") 走测试环境；未配置时报错且不崩。"""
    configure_agent(client, h_admin1)
    env = _create_env(client, h_admin1, TRAIN_ENV_PAYLOAD)
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft["id"])
        d.env_id = env["id"]
        d.tests = [["噪声场景", "/data/test_noise", TEST_SET_DESC]]
        db.commit()
    fake_remote.listdir_map["/data/test_noise"] = [{"name": "gt.json", "is_dir": False, "size": 12}]
    tool_contents: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        last = body["messages"][-1]
        if last.get("role") == "tool":
            tool_contents.append(str(last.get("content") or ""))
            return _sse_response(*_sse_text("已查看。"))
        return _sse_response(*_sse_tool("list_files", {"env": "test", "path": "/data/test_noise", "purpose": "查看测试集"}, call_id="lf1"))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, draft["id"], {"text": "看一下测试集"})
    res = next(e for e in events if e["type"] == "tool_result")
    assert res["ok"] is False and "未配置独立测试环境（与运行环境相同或未配置）" in res["summary"]
    assert events[-1]["type"] == "done"

    # 绑定独立测试环境后同一调用成功
    test_env = _create_env(client, h_admin1, TEST_ENV_PAYLOAD)
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft["id"])
        d.test_env_id = test_env["id"]
        db.commit()
    tool_contents.clear()

    def handler2(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        last = body["messages"][-1]
        if last.get("role") == "tool":
            tool_contents.append(str(last.get("content") or ""))
            return _sse_response(*_sse_text("已查看测试集。"))
        return _sse_response(*_sse_tool("list_files", {"env": "test", "path": ".", "purpose": "查看测试集"}, call_id="lf2"))

    install_llm(handler2)
    with _roles_on(app):
        events2 = _post_stream(client, h_admin1, draft["id"], {"text": "再看一下测试集"})
    res2 = next(e for e in events2 if e["type"] == "tool_result")
    assert res2["ok"] is True and "gt.json" in tool_contents[-1]
    assert fake_remote.calls[-1] == ("listdir", "10.0.0.6", "/data/test_noise")


# ---------------------------------------------------------------- 执行者 Agent
def test_dispatch_remote_workspace_tool_test_env_guards():
    for name, args in (
        ("write_file", {"env": "test", "path": "a", "content": "x"}),
        ("edit_file", {"env": "test", "path": "a", "old_string": "x", "new_string": "y"}),
        ("run_bash", {"env": "test", "command": "ls"}),
    ):
        ok, summary, _ = _dispatch_remote_workspace_tool(None, object(), name, args)
        assert ok is False and summary == "测试环境只读，仅支持读取测试集", name
    ok, summary, _ = _dispatch_remote_workspace_tool(None, None, "read_file", {"env": "test", "path": "/x"})
    assert ok is False and summary == "未配置独立测试环境（测试环境与运行环境相同或未配置）"
    ok, summary, _ = _dispatch_remote_workspace_tool(None, None, "list_files", {"env": "bogus"})
    assert ok is False and summary == "env 只能是 training 或 test"
    ok, summary, _ = _dispatch_remote_workspace_tool(None, None, "list_files", {})
    assert ok is False and summary == "运行环境不可用，无法访问远端工作目录"


def test_experiment_workspace_agent_separate_test_env_readonly(client, h_admin1, app, install_llm, fake_remote):
    configure_agent(client, h_admin1)
    project, env, test_env = _setup_project_with_test_env(
        client, h_admin1, app,
        separate=True,
        tests=[("噪声场景", "/data/test_noise", TEST_SET_DESC)],
    )
    pid = project["id"]
    goal_dto = create_goal(client, h_admin1, pid, name="测试环境目标")
    remote_dir = f"/data/orbit/p{pid}/g{goal_dto['id']}/exp-000001"
    exp_id = _add_experiment(app, pid, goal_dto["id"], env["id"], remote_dir)
    fake_remote.listdir_map[remote_dir] = [{"name": "train.py", "is_dir": False, "size": 10}]
    fake_remote.listdir_map["/data/test_noise"] = [{"name": "gt.json", "is_dir": False, "size": 12}]
    fake_remote.files["/data/test_noise/gt.json"] = b'{"label": 1}\n'
    fake_remote.files[f"{remote_dir}/train.py"] = b"lr = 0.001\n"

    steps = [
        ("list_files", {"env": "test", "path": "/data/test_noise", "purpose": "查看测试集"}, "c1"),
        ("read_file", {"env": "test", "path": "/data/test_noise/gt.json", "purpose": "读取测试标注"}, "c2"),
        ("write_file", {"env": "test", "path": "/data/test_noise/hack.txt", "content": "x", "purpose": "尝试修改测试集"}, "c3"),
        ("run_bash", {"env": "test", "command": "rm -rf /data/test_noise", "purpose": "尝试删除测试集"}, "c4"),
        ("write_file", {"path": "orbit_metrics.py", "content": METRICS_SCRIPT, "purpose": "写入指标脚本"}, "c5"),
        ("run_bash", {"command": "python orbit_metrics.py", "purpose": "验证指标脚本"}, "c6"),
        ("list_files", {"path": "/data/test_noise", "purpose": "默认环境查看测试集路径"}, "c7"),
    ]
    prompts: list[str] = []
    tool_outputs: dict[str, str] = {}
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        prompts.append("\n".join(str(m.get("content") or "") for m in body["messages"]))
        for tool in body.get("tools", []):
            props = tool["function"]["parameters"]["properties"]
            if tool["function"]["name"] in ("list_files", "read_file", "write_file", "edit_file", "run_bash"):
                assert props["env"]["enum"] == ["training", "test"]
        last = body["messages"][-1]
        if last.get("role") == "tool":
            tool_outputs[str(last.get("tool_call_id"))] = str(last.get("content") or "")
        if state["n"] < len(steps):
            name, args, call_id = steps[state["n"]]
            state["n"] += 1
            return _sse_response(*_sse_tool(name, args, call_id=call_id))
        return _sse_response(*_sse_text("已完成测试集只读查看与实验改动。"))

    install_llm(handler)
    with _roles_on(app):
        with app.state.session_factory() as db:
            goal = db.get(Goal, goal_dto["id"])
            exp = db.get(Experiment, exp_id)
            result, run = experiment_workspace_agent(
                db, goal, exp,
                idea={"change": "把学习率改为 0.002", "hypothesis": "收敛更稳定", "risk": "可能变慢"},
                settings=app.state.settings, transport=app.state.llm_transport,
            )
            db.commit()
            run_status = run.status if run is not None else None

    assert result is not None and run_status == "ok"
    assert result["files"] == ["orbit_metrics.py"]
    assert state["n"] == len(steps)

    # 提示词：系统说明里的独立测试环境说明 + 上下文中的测试集（含描述）；测试环境地址只在系统提示词出现一次
    prompt0 = prompts[0]
    assert "独立测试环境说明" in prompt0 and "测试集只读" in prompt0
    assert "测试机" in prompt0 and "10.0.0.6" in prompt0
    assert "噪声场景" in prompt0 and TEST_SET_DESC in prompt0
    assert "测试机（tester@10.0.0.6" in prompt0
    assert prompt0.count("tester@10.0.0.6") == 1
    assert "测试集只读" in prompt0

    # env=test 只读工具走测试环境
    assert "gt.json" in tool_outputs["c1"]
    assert '"label": 1' in tool_outputs["c2"]
    assert ("listdir", "10.0.0.6", "/data/test_noise") in fake_remote.calls
    assert ("read_file", "10.0.0.6", "/data/test_noise/gt.json") in fake_remote.calls
    # 写 / 命令在测试环境被拒绝
    assert "测试环境只读，仅支持读取测试集" in tool_outputs["c3"]
    assert "测试环境只读，仅支持读取测试集" in tool_outputs["c4"]
    assert not any(call[0] in ("write_file", "run") and call[1] == "10.0.0.6" for call in fake_remote.calls)

    # 默认 env=training：写入与命令都在运行环境工作目录
    assert len(fake_remote.write_calls) == 1
    write_host, write_path, write_payload = fake_remote.write_calls[0]
    assert write_host == "10.0.0.5" and write_path == f"{remote_dir}/orbit_metrics.py"
    assert write_payload == METRICS_SCRIPT.encode("utf-8")
    assert "退出码 0" in tool_outputs["c6"]
    run_calls = [call for call in fake_remote.calls if call[0] == "run"]
    assert len(run_calls) == 1 and run_calls[0][1] == "10.0.0.5"
    script = run_calls[0][2]
    assert script.splitlines()[0] == "source /opt/env.sh"
    assert f"cd {remote_dir} || exit 97" in script.splitlines()

    # 独立测试环境时，训练 scope 不包含测试集路径（未传 env 读取测试集路径被拒绝）
    assert "超出允许范围" in tool_outputs["c7"]


# ---------------------------------------------------------------- 草稿未配置环境
def test_draft_remote_tool_for_unconfigured_env_never_reads_local(client, h_admin1, app, fake_remote, tmp_path):
    """未配置环境时四个文件/命令工具都返回提示并要求先配置环境，不读取平台本机文件。"""
    local_file = tmp_path / "secret.txt"
    local_file.write_text("LOCAL-SECRET-ONLY", encoding="utf-8")
    draft_id = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()["id"]
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft_id)
        settings = app.state.settings
        before_calls = list(fake_remote.calls)
        for name, args in (
            ("list_files", {"path": str(tmp_path)}),
            ("read_file", {"path": str(local_file)}),
            ("search_files", {"query": "LOCAL-SECRET", "path": str(tmp_path)}),
            ("run_bash", {"command": f"cat {local_file}"}),
            ("list_files", {"env": "training", "path": str(tmp_path)}),
            ("read_file", {"env": "test", "path": str(local_file)}),
        ):
            ok, summary, body = _draft_remote_tool_for(db, d, settings, name, args)
            assert ok is False, name
            assert "LOCAL-SECRET-ONLY" not in summary + body
            if args.get("env") == "test":
                assert summary.startswith("未配置独立测试环境")
            else:
                assert "尚未配置运行环境" in summary, name
                assert "configure_training_env" in summary and "bind_training_env" in summary
        assert fake_remote.calls == before_calls

    # 只配置测试环境、未配置运行环境：测试环境只读可用；run_bash 仍被拒绝；训练环境提示先配置
    test_env = _create_env(client, h_admin1, TEST_ENV_PAYLOAD)
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft_id)
        settings = app.state.settings
        d.test_env_id = test_env["id"]
        d.tests = [["噪声场景", "/data/test_noise", TEST_SET_DESC]]
        db.commit()
        fake_remote.listdir_map["/data/test_noise"] = [{"name": "gt.json", "is_dir": False, "size": 12}]
        ok, summary, body = _draft_remote_tool_for(db, d, settings, "list_files", {"env": "test", "path": "."})
        assert ok is True and "gt.json" in summary + body
        assert fake_remote.calls[-1][:2] == ("listdir", "10.0.0.6")
        ok, summary, _ = _draft_remote_tool_for(db, d, settings, "run_bash", {"env": "training", "command": "ls"})
        assert ok is False and "尚未配置运行环境" in summary
        ok, summary, _ = _draft_remote_tool_for(db, d, settings, "run_bash", {"env": "test", "command": "ls"})
        assert ok is False and summary == "测试环境只读，仅支持读取测试集"


def test_draft_stream_unconfigured_env_file_tools_prompt_configure(client, h_admin1, app, install_llm, fake_remote, tmp_path):
    """端到端：草稿对话未配置环境时调用文件/命令工具，均提示先配置并绑定环境，不读取本机文件。"""
    configure_agent(client, h_admin1)
    local_file = tmp_path / "secret.txt"
    local_file.write_text("LOCAL-SECRET-ONLY", encoding="utf-8")
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    steps = [
        ("list_files", {"path": str(tmp_path)}, "u1"),
        ("read_file", {"path": str(local_file)}, "u2"),
        ("search_files", {"query": "LOCAL-SECRET", "path": str(tmp_path)}, "u3"),
        ("run_bash", {"command": f"cat {local_file}"}, "u4"),
    ]
    tool_outputs: dict[str, str] = {}
    seen_prompts: list[str] = []
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen_prompts.append("\n".join(str(m.get("content") or "") for m in body["messages"]))
        last = body["messages"][-1]
        if last.get("role") == "tool":
            tool_outputs[str(last.get("tool_call_id"))] = str(last.get("content") or "")
        if state["n"] < len(steps):
            name, args, call_id = steps[state["n"]]
            state["n"] += 1
            return _sse_response(*_sse_tool(name, args, call_id=call_id))
        return _sse_response(*_sse_text("请先配置并绑定运行环境。"))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, draft["id"], {"text": "看看我的训练工程"})
    results = [e for e in events if e["type"] == "tool_result"]
    assert [r["name"] for r in results] == ["list_files", "read_file", "search_files", "run_bash"]
    for res in results:
        assert res["ok"] is False
        assert "尚未配置运行环境" in res["summary"]
        assert "bind_training_env" in res["summary"]
    for content in tool_outputs.values():
        assert "LOCAL-SECRET-ONLY" not in content
    assert not fake_remote.calls
    # system prompt 不再输出本机 workspace_root 读取引导，包含远端环境说明与先配置环境提示
    prompt = seen_prompts[0]
    assert "平台后端主机" not in prompt
    assert "通过平台 SSH" in prompt and "env" in prompt
    assert "当前尚未配置运行环境" in prompt and "bind_training_env" in prompt
    assert "可以访问用户在本对话消息中明确给出的本地路径" not in prompt
    assert "不要尝试读取平台本机或用户本地磁盘" in prompt
