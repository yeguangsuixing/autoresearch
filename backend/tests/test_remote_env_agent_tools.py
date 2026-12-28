"""草稿 Agent 运行环境工具、草稿绑定/确认、远端执行者 Agent 与远端实验回报测试。

全部走真实 FastAPI 路由 + 假 LLM（``httpx.MockTransport``）与 monkeypatch 的 ``remote_ssh`` 层，
不访问真实 SSH / 外网。
"""

from __future__ import annotations

import json
import posixpath
from contextlib import contextmanager

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.core.security import decrypt_secret
from app.models import ConversationDraft, Experiment, Goal, Project, TrainingEnv
from app.services import remote_ssh, training_env
from app.services.agent import (
    REMOTE_WORKSPACE_RULE,
    WORKSPACE_TOOL_RULE,
    WORKSPACE_TOOLS,
    experiment_agent_report,
    experiment_workspace_agent,
)
from tests.conftest import configure_agent, confirm_draft_expect_error, confirm_project, create_goal, create_project

ENV_PAYLOAD = {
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

METRICS_SCRIPT = (
    "import json\n"
    "print(json.dumps({'name': '准确率', 'value': 0.91}, ensure_ascii=False))\n"
)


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


def chat_body(content: str, model: str = "mock-model") -> dict:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
    }


def _json_reply(data) -> httpx.Response:
    return httpx.Response(200, json=chat_body(json.dumps(data, ensure_ascii=False)))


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


def _create_env(client, headers, **overrides) -> dict:
    payload = dict(ENV_PAYLOAD)
    payload.update(overrides)
    r = client.post("/api/v1/training-envs", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return r.json()


def _fill_draft(client, headers, draft_id, *, name="远端项目", task="CNN 图像分类", constraints="仅调整训练代码，不修改测试集"):
    """按规则助手补齐草稿 6 个字段（roles 关闭时 /messages 走规则助手），与 conftest.create_project 同流程。"""
    rows = [
        ["主训练集", "图形", "/data/train", 3, 0, ""],
        ["增强集", "合成", "/data/aug", 1, 1, "固定种子扩增"],
    ]
    r = client.put(f"/api/v1/projects/chat-drafts/{draft_id}/rows", headers=headers, json={"rows": rows})
    assert r.status_code == 200, r.text
    for msg in (
        f"名称：{name}",
        f"任务：{task}",
        "环境：CPU · Python 3.11",
        "数据：自动生成，训练/验证/测试 8:1:1",
        "指标：准确率、F1、延迟",
        f"约束：{constraints}",
    ):
        r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/messages", headers=headers, json={"text": msg})
        assert r.status_code == 200, r.text


class FakeRemote:
    """内存假远端：monkeypatch remote_ssh 的 probe/listdir/stat/read_file/write_file/run。"""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.dirs: set[str] = set()
        self.listdir_map: dict[str, list[dict]] = {}
        self.probe_calls: list[dict] = []
        self.listdir_calls: list[str] = []
        self.stat_calls: list[str] = []
        self.read_calls: list[str] = []
        self.write_calls: list[tuple[str, bytes]] = []
        self.run_calls: list[tuple[str, float, int]] = []
        self.probe_error: Exception | None = None
        self.listdir_error: Exception | None = None
        self.run_error: Exception | None = None
        self.run_result: remote_ssh.RemoteResult | None = None
        self.probe_result = {
            "fingerprint": "SHA256:FP-ENV-1",
            "hostname": "gpu-node-01",
            "os": "Linux 6.1 x86_64",
            "python": "Python 3.11.8",
            "gpus": ["GPU 0: NVIDIA A100-SXM4-80GB"],
            "disk_free": "1.5T",
            "remote_root_writable": True,
            "reference_dir_exists": True,
            "activate_ok": True,
            "activate_error": "",
        }

    def _seed_parent(self, path: str) -> None:
        parent = posixpath.dirname(path)
        while parent and parent not in ("/", "."):
            self.dirs.add(parent)
            parent = posixpath.dirname(parent)

    def probe(self, target, *, remote_root, reference_dir, activate_cmd=None):
        self.probe_calls.append({
            "target": target,
            "remote_root": remote_root,
            "reference_dir": reference_dir,
            "activate_cmd": activate_cmd,
        })
        if self.probe_error is not None:
            raise self.probe_error
        return dict(self.probe_result)

    def listdir(self, target, path):
        self.listdir_calls.append(path)
        if self.listdir_error is not None:
            raise self.listdir_error
        if path in self.listdir_map:
            return list(self.listdir_map[path])
        if path in self.dirs:
            return [{"name": n, "is_dir": True, "size": 0} for n in ("train.py", "config.yaml")]
        raise remote_ssh.RemoteError(f"远端目录不存在：{path}")

    def stat(self, target, path):
        self.stat_calls.append(path)
        if path in self.dirs:
            return {"is_dir": True, "size": 0, "mtime": 1.0}
        if path in self.files:
            return {"is_dir": False, "size": len(self.files[path]), "mtime": 1.0}
        return None

    def read_file(self, target, path, *, max_bytes=256 * 1024):
        self.read_calls.append(path)
        if path not in self.files:
            raise remote_ssh.RemoteError(f"远端文件不存在：{path}")
        return self.files[path][:max_bytes]

    def write_file(self, target, path, data):
        payload = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        self.write_calls.append((path, payload))
        self._seed_parent(path)
        self.files[path] = payload

    def run(self, target, command, *, timeout=20.0, max_output=200_000):
        self.run_calls.append((command, float(timeout), int(max_output)))
        if self.run_error is not None:
            raise self.run_error
        if self.run_result is not None:
            return self.run_result
        return remote_ssh.RemoteResult(0, "", "", "SHA256:FP-ENV-1")


@pytest.fixture
def fake_remote(monkeypatch):
    fake = FakeRemote()
    for name in ("probe", "listdir", "stat", "read_file", "write_file", "run"):
        monkeypatch.setattr(remote_ssh, name, getattr(fake, name))
    return fake


# ---------------------------------------------------------------- configure_training_env（草稿 Agent 工具）
def test_configure_training_env_stream_redacts_password_and_persists(client, h_admin1, app, install_llm, fake_remote):
    configure_agent(client, h_admin1)
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    calls: list[dict] = []
    args = {
        "name": "A100 训练机", "host": "10.0.0.5", "port": 2222, "username": "trainer",
        "auth_type": "password", "password": "s3cret-pw!", "remote_root": "/data/orbit",
        "reference_dir": "/data/ref-project", "activate_cmd": "source /opt/env.sh",
        "max_parallel": 2, "test": True, "purpose": "配置运行环境",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        tool_names = {t["function"]["name"] for t in body.get("tools", [])}
        assert {"configure_training_env", "read_training_env", "update_profile", "list_files"} <= tool_names
        last = body["messages"][-1]
        if last.get("role") == "tool":
            payload = json.loads(last["content"])
            assert payload["ok"] is True and payload["connection"]["ok"] is True
            assert payload["env"]["has_password"] is True
            assert "s3cret-pw!" not in last["content"]
            return _sse_response(*_sse_text("已配置运行环境并测试连接成功。"))
        return _sse_response(*_sse_tool("configure_training_env", args, call_id="env1"))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, draft["id"], {"text": "配置运行环境 10.0.0.5"})
    assert len(calls) == 2
    assert "s3cret-pw!" not in json.dumps(events, ensure_ascii=False)

    call_ev = next(e for e in events if e["type"] == "tool_call")
    assert call_ev["name"] == "configure_training_env"
    assert call_ev["purpose"] == "配置运行环境"
    # SSE 中密码脱敏为 ***，其余参数保留
    assert call_ev["arguments"]["password"] == "***"
    assert call_ev["arguments"]["host"] == "10.0.0.5"
    assert call_ev["arguments"]["port"] == 2222
    assert call_ev["arguments"]["reference_dir"] == "/data/ref-project"

    result_ev = next(e for e in events if e["type"] == "tool_result")
    assert result_ev["name"] == "configure_training_env"
    assert result_ev["ok"] is True
    assert result_ev["purpose"] == "配置运行环境"
    assert "A100 训练机" in result_ev["summary"]
    assert "trainer@10.0.0.5:2222" in result_ev["summary"]
    assert "连接正常" in result_ev["summary"]

    done = events[-1]
    assert done["type"] == "done"
    env_id = done["draft"]["env_id"]
    assert env_id is not None

    tool_msg = next(m for m in done["draft"]["messages"] if m.get("role") == "tool" and m.get("name") == "configure_training_env")
    assert tool_msg["ui"]["name"] == "configure_training_env"
    assert tool_msg["ui"]["label"] == "配置运行环境"
    assert tool_msg["ui"]["ok"] is True and tool_msg["ui"]["purpose"] == "配置运行环境"
    assert "A100 训练机" in tool_msg["ui"]["summary"] and "连接正常" in tool_msg["ui"]["summary"]
    assert "s3cret-pw!" not in json.dumps(done["draft"]["messages"], ensure_ascii=False)

    assistant_tc = next(m for m in done["draft"]["messages"] if m.get("tool_calls"))
    tc = assistant_tc["tool_calls"][0]
    assert tc["name"] == "configure_training_env"
    assert json.loads(tc["arguments"])["password"] == "***"
    assert "s3cret-pw!" not in tc["arguments"]

    # 草稿详情接口返回 env 摘要与 env_id，不含凭据
    detail = client.get(f"/api/v1/projects/chat-drafts/{draft['id']}", headers=h_admin1)
    assert detail.status_code == 200
    data = detail.json()
    assert data["env_id"] == env_id
    assert data["env"] == {
        "id": env_id, "name": "A100 训练机", "host": "10.0.0.5", "port": 2222,
        "username": "trainer", "remote_root": "/data/orbit", "reference_dir": "/data/ref-project",
    }
    assert "s3cret-pw!" not in detail.text

    # 数据库：密码密文存储、service 可解密验证；草稿绑定 env 且持久化消息无明文
    with app.state.session_factory() as db:
        env = db.get(TrainingEnv, env_id)
        assert env is not None and env.name == "A100 训练机"
        assert env.password_enc and "s3cret-pw!" not in env.password_enc
        assert decrypt_secret(env.password_enc, app.state.settings.fernet_secret) == "s3cret-pw!"
        target = training_env.target_for(env, secret=app.state.settings.fernet_secret)
        assert target.password == "s3cret-pw!" and target.port == 2222
        assert env.host_key_fp == "SHA256:FP-ENV-1"
        assert env.last_status == "ok" and env.last_error is None
        assert env.max_parallel == 2 and env.activate_cmd == "source /opt/env.sh"
        draft_row = db.get(ConversationDraft, draft["id"])
        assert draft_row.env_id == env_id
        assert "s3cret-pw!" not in json.dumps(draft_row.messages, ensure_ascii=False)

    assert len(fake_remote.probe_calls) == 1
    pc = fake_remote.probe_calls[0]
    assert pc["remote_root"] == "/data/orbit"
    assert pc["reference_dir"] == "/data/ref-project"
    assert pc["activate_cmd"] == "source /opt/env.sh"
    assert pc["target"].password == "s3cret-pw!"


def test_configure_training_env_missing_params_returns_model_readable_error(client, h_admin1, app, install_llm, fake_remote):
    configure_agent(client, h_admin1)
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    state = {"n": 0}
    seen_tool_payload: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        state["n"] += 1
        if state["n"] == 1:
            return _sse_response(*_sse_tool("configure_training_env", {"host": "10.0.0.5", "purpose": "配置运行环境"}, call_id="bad1"))
        last = body["messages"][-1]
        assert last.get("role") == "tool"
        payload = json.loads(last["content"])
        seen_tool_payload.append(payload)
        assert payload["ok"] is False and "名称" in payload["message"]
        return _sse_response(*_sse_text("缺少必要信息，请补充环境名称与凭据。"))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, draft["id"], {"text": "配置环境"})
    result_ev = next(e for e in events if e["type"] == "tool_result")
    assert result_ev["ok"] is False
    assert "配置运行环境失败" in result_ev["summary"] and "名称" in result_ev["summary"]
    assert seen_tool_payload and seen_tool_payload[0]["ok"] is False

    done = events[-1]
    assert done["type"] == "done"
    assert done["draft"]["env_id"] is None
    assert done["draft"]["messages"][-1]["role"] == "assistant"
    assert "缺少必要信息" in done["draft"]["messages"][-1]["content"]
    with app.state.session_factory() as db:
        assert db.scalars(select(TrainingEnv)).all() == []
    assert fake_remote.probe_calls == []

    # 草稿仍可继续对话
    install_llm(lambda request: _sse_response(*_sse_text("继续对话正常。")))
    with _roles_on(app):
        events2 = _post_stream(client, h_admin1, draft["id"], {"text": "继续"})
    assert events2[-1]["type"] == "done"
    assert "继续对话正常" in "".join(e.get("delta", "") for e in events2 if e["type"] == "text")


def test_configure_training_env_probe_failure_is_captured(client, h_admin1, app, install_llm, fake_remote):
    configure_agent(client, h_admin1)
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    assert fake_remote is not None
    fake_remote.probe_error = remote_ssh.RemoteAuthError("SSH 认证失败，请检查用户名和密码")
    state = {"n": 0}
    args = {
        "name": "失败环境", "host": "10.0.0.8", "username": "trainer", "password": "pw-x",
        "remote_root": "/data/orbit", "reference_dir": "/data/ref", "test": True, "purpose": "配置运行环境",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        state["n"] += 1
        if state["n"] == 1:
            return _sse_response(*_sse_tool("configure_training_env", args, call_id="f1"))
        last = body["messages"][-1]
        payload = json.loads(last["content"])
        assert payload["ok"] is False and payload["connection"]["ok"] is False
        assert "认证失败" in payload["message"]
        return _sse_response(*_sse_text("连接测试失败，请检查用户名和密码。"))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, draft["id"], {"text": "配置并测试"})
    result_ev = next(e for e in events if e["type"] == "tool_result")
    assert result_ev["ok"] is False
    assert "失败环境" in result_ev["summary"]
    assert "连接失败" in result_ev["summary"] and "认证失败" in result_ev["summary"]
    done = events[-1]
    assert done["type"] == "done"
    env_id = done["draft"]["env_id"]
    # 环境记录与草稿绑定仍保留（连接失败不代表配置失败）
    assert env_id is not None
    detail = client.get(f"/api/v1/projects/chat-drafts/{draft['id']}", headers=h_admin1).json()
    assert detail["env_id"] == env_id and detail["env"]["name"] == "失败环境"
    with app.state.session_factory() as db:
        env = db.get(TrainingEnv, env_id)
        assert env is not None and env.last_status == "error"
        assert "认证失败" in (env.last_error or "")
        assert decrypt_secret(env.password_enc, app.state.settings.fernet_secret) == "pw-x"

    # probe 抛出非 RemoteError 异常同样被捕获，工具结果 ok=False 且带原因
    fake_remote.probe_error = RuntimeError("boom")
    draft2 = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    state2 = {"n": 0}

    def handler2(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        state2["n"] += 1
        if state2["n"] == 1:
            return _sse_response(*_sse_tool("configure_training_env", {**args, "name": "异常环境"}, call_id="f2"))
        payload = json.loads(body["messages"][-1]["content"])
        assert payload["ok"] is False and "boom" in payload["message"]
        return _sse_response(*_sse_text("测试连接异常。"))

    install_llm(handler2)
    with _roles_on(app):
        events2 = _post_stream(client, h_admin1, draft2["id"], {"text": "配置并测试"})
    result2 = next(e for e in events2 if e["type"] == "tool_result")
    assert result2["ok"] is False
    assert "连接失败" in result2["summary"] and "boom" in result2["summary"]


def test_configure_training_env_update_keeps_password_without_test(client, h_admin1, app, install_llm, fake_remote):
    configure_agent(client, h_admin1)
    env = _create_env(client, h_admin1)
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    calls: list[dict] = []
    args = {
        "env_id": env["id"], "name": "改名机器", "host": "10.0.0.99", "test": False, "purpose": "更新运行环境",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if body["messages"][-1].get("role") == "tool":
            return _sse_response(*_sse_text("已更新运行环境。"))
        return _sse_response(*_sse_tool("configure_training_env", args, call_id="u1"))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, draft["id"], {"text": "改一下机器名和地址"})
    assert len(calls) == 2
    call_ev = next(e for e in events if e["type"] == "tool_call")
    assert "password" not in call_ev["arguments"]
    result_ev = next(e for e in events if e["type"] == "tool_result")
    assert result_ev["ok"] is True
    assert result_ev["summary"] == "改名机器 · trainer@10.0.0.99:2222"
    assert "连接" not in result_ev["summary"]
    assert fake_remote.probe_calls == []

    done = events[-1]
    assert done["draft"]["env_id"] == env["id"]
    with app.state.session_factory() as db:
        row = db.get(TrainingEnv, env["id"])
        assert row.name == "改名机器" and row.host == "10.0.0.99" and row.port == 2222
        # 未传密码保持原密码
        assert decrypt_secret(row.password_enc, app.state.settings.fernet_secret) == "s3cret-pw!"
        assert row.last_status is None and row.host_key_fp is None
        draft_row = db.get(ConversationDraft, draft["id"])
        assert draft_row.env_id == env["id"]


def test_configure_training_env_update_validation_rollback_and_ownership(
    client, h_admin1, h_admin2, app, install_llm, fake_remote,
):
    configure_agent(client, h_admin1)
    env = _create_env(client, h_admin1)
    other = _create_env(client, h_admin2, name="别人的环境", host="10.9.9.9")
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    steps = [
        ({"env_id": env["id"], "name": "不应生效", "port": 70000, "test": False, "purpose": "更新环境"}, "端口"),
        ({"env_id": other["id"], "name": "越权", "test": False, "purpose": "更新环境"}, "不存在或无权访问"),
        ({"env_id": "abc", "name": "x", "purpose": "更新环境"}, "env_id 必须是整数"),
    ]
    state = {"i": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        last = body["messages"][-1]
        if last.get("role") == "tool":
            payload = json.loads(last["content"])
            expected = steps[state["i"]][1]
            assert payload["ok"] is False and expected in payload["message"]
            state["i"] += 1
        if state["i"] >= len(steps):
            return _sse_response(*_sse_text("已核对。"))
        args = steps[state["i"]][0]
        return _sse_response(*_sse_tool("configure_training_env", args, call_id=f"v{state['i']}"))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, draft["id"], {"text": "更新环境"})
    results = [e for e in events if e["type"] == "tool_result"]
    assert len(results) == 3 and all(not r["ok"] for r in results)
    assert "端口" in results[0]["summary"]
    assert "不存在或无权访问" in results[1]["summary"]
    assert "env_id 必须是整数" in results[2]["summary"]
    assert events[-1]["type"] == "done" and events[-1]["draft"]["env_id"] is None

    # 校验失败的更新已回滚，原环境与其他人的环境都未被改动
    with app.state.session_factory() as db:
        row = db.get(TrainingEnv, env["id"])
        assert row.name == "A100 训练机" and row.port == 2222 and row.host == "10.0.0.5"
        assert decrypt_secret(row.password_enc, app.state.settings.fernet_secret) == "s3cret-pw!"
        other_row = db.get(TrainingEnv, other["id"])
        assert other_row.name == "别人的环境"
    assert fake_remote.probe_calls == []


# ---------------------------------------------------------------- read_training_env
def test_read_training_env_tool_unconfigured_configured_and_listdir_error(client, h_admin1, app, install_llm, fake_remote):
    configure_agent(client, h_admin1)
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    state = {"n": 0}
    seen: list[dict] = []

    def handler1(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        state["n"] += 1
        if state["n"] == 1:
            return _sse_response(*_sse_tool("read_training_env", {"purpose": "查看运行环境"}, call_id="r1"))
        payload = json.loads(body["messages"][-1]["content"])
        seen.append(payload)
        assert payload["configured"] is False
        return _sse_response(*_sse_text("当前未配置运行环境。"))

    install_llm(handler1)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, draft["id"], {"text": "看看运行环境"})
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["name"] == "read_training_env" and result["ok"] is True
    assert "未配置运行环境" in result["summary"] and result["purpose"] == "查看运行环境"
    tool_msg = next(m for m in events[-1]["draft"]["messages"] if m.get("role") == "tool")
    assert tool_msg["ui"]["label"] == "读取运行环境" and tool_msg["ui"]["purpose"] == "查看运行环境"
    assert json.loads(tool_msg["content"])["configured"] is False
    assert seen and seen[0]["configured"] is False

    # 绑定环境后：返回字段与参考目录顶层，不含任何凭据
    env = _create_env(client, h_admin1)
    fake_remote.listdir_map["/data/ref-project"] = [
        {"name": "train.py", "is_dir": False, "size": 12},
        {"name": "data", "is_dir": True, "size": 0},
    ]
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft["id"])
        d.env_id = env["id"]
        db.commit()

    state2 = {"n": 0}
    seen2: list[dict] = []

    def handler2(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        state2["n"] += 1
        if state2["n"] == 1:
            return _sse_response(*_sse_tool("read_training_env", {"purpose": "读取运行环境"}, call_id="r2"))
        payload = json.loads(body["messages"][-1]["content"])
        seen2.append(payload)
        assert payload["configured"] is True
        return _sse_response(*_sse_text("已读取运行环境。"))

    install_llm(handler2)
    with _roles_on(app):
        events2 = _post_stream(client, h_admin1, draft["id"], {"text": "读取运行环境"})
    raw2 = json.dumps(events2, ensure_ascii=False)
    assert "s3cret-pw!" not in raw2  # 明文密码绝不出现在响应中
    result2 = next(e for e in events2 if e["type"] == "tool_result")
    assert result2["ok"] is True
    assert result2["summary"] == "运行环境 · A100 训练机（trainer@10.0.0.5）"
    assert seen2 and seen2[0]["configured"] is True
    payload = seen2[0]
    assert payload["name"] == "A100 训练机" and payload["host"] == "10.0.0.5" and payload["port"] == 2222
    assert payload["username"] == "trainer" and payload["auth_type"] == "password"
    assert payload["has_password"] is True and payload["has_private_key"] is False
    assert payload["remote_root"] == "/data/orbit" and payload["reference_dir"] == "/data/ref-project"
    assert payload["activate_cmd"] == "source /opt/env.sh" and payload["max_parallel"] == 2
    assert payload["reference_dir_entries"] == ["train.py", "data/"]
    for secret_key in ("password", "password_enc", "private_key", "private_key_enc", "passphrase"):
        assert secret_key not in payload
    detail = client.get(f"/api/v1/projects/chat-drafts/{draft['id']}", headers=h_admin1)
    assert detail.json()["env_id"] == env["id"]
    assert "s3cret-pw!" not in detail.text

    # 参考目录列目录失败：工具仍成功返回，reference_dir_entries=None 并带错误原因
    fake_remote.listdir_error = remote_ssh.RemoteError("ssh down")
    state3 = {"n": 0}
    seen3: list[dict] = []

    def handler3(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        state3["n"] += 1
        if state3["n"] == 1:
            return _sse_response(*_sse_tool("read_training_env", {"purpose": "读取运行环境"}, call_id="r3"))
        payload = json.loads(body["messages"][-1]["content"])
        seen3.append(payload)
        return _sse_response(*_sse_text("参考目录暂时不可访问。"))

    install_llm(handler3)
    with _roles_on(app):
        events3 = _post_stream(client, h_admin1, draft["id"], {"text": "再读一次"})
    result3 = next(e for e in events3 if e["type"] == "tool_result")
    assert result3["ok"] is True
    assert seen3 and seen3[0]["reference_dir_entries"] is None
    assert "ssh down" in seen3[0].get("reference_dir_error", "")


# ---------------------------------------------------------------- 草稿绑定 / 确认
def test_draft_confirm_binds_env_to_new_project(client, h_admin1, app, install_llm, fake_remote):
    configure_agent(client, h_admin1)
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    _fill_draft(client, h_admin1, draft["id"])
    r = client.post(
        f"/api/v1/projects/chat-drafts/{draft['id']}/tests", headers=h_admin1,
        json={"name": "验收集", "path": "/data/test_accept"},
    )
    assert r.status_code == 200, r.text
    args = {
        "name": "绑定环境", "host": "10.1.1.1", "username": "trainer", "password": "bind-pw",
        "remote_root": "/data/orbit", "reference_dir": "/data/ref", "test": False, "purpose": "配置运行环境",
    }
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] == 1:
            return _sse_response(*_sse_tool("configure_training_env", args, call_id="b1"))
        return _sse_response(*_sse_text("环境已绑定，可以确认创建项目。"))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, draft["id"], {"text": "绑定运行环境"})
    assert events[-1]["type"] == "done"
    env_id = events[-1]["draft"]["env_id"]
    assert env_id is not None
    assert fake_remote.probe_calls == []

    project = confirm_project(client, h_admin1, draft["id"])
    assert project["name"] == "远端项目"
    with app.state.session_factory() as db:
        p = db.get(Project, project["id"])
        assert p.env_id == env_id
        env = db.get(TrainingEnv, env_id)
        assert env.name == "绑定环境"
        assert decrypt_secret(env.password_enc, app.state.settings.fernet_secret) == "bind-pw"


def test_modify_draft_env_only_change_confirmed_and_untouched_env_preserved(client, h_admin1, app, install_llm, fake_remote):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="远端修改项目")
    pid = project["id"]
    env_a = _create_env(client, h_admin1, name="环境A", host="10.1.1.1")
    r = client.put(f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": env_a["id"]})
    assert r.status_code == 200 and r.json()["env_id"] == env_a["id"]

    # 1) 修改草稿仅改环境：changed 计入 env 变更，confirm 成功并把项目绑定更新为新环境
    m1 = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1).json()
    assert m1["kind"] == "modify"
    assert m1["env_id"] == env_a["id"] and m1["env"]["id"] == env_a["id"]
    assert m1["changed"] is False
    state = {"n": 0}

    def handler_b(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] == 1:
            return _sse_response(*_sse_tool("configure_training_env", {
                "name": "环境B", "host": "10.2.2.2", "username": "trainer", "password": "pw-b",
                "remote_root": "/data/orbit", "reference_dir": "/data/ref", "test": False, "purpose": "配置运行环境",
            }, call_id="m1"))
        return _sse_response(*_sse_text("已改绑到环境B。"))

    install_llm(handler_b)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, m1["id"], {"text": "改用另一台训练机"})
    env_b_id = events[-1]["draft"]["env_id"]
    assert env_b_id is not None and env_b_id != env_a["id"]
    detail = client.get(f"/api/v1/projects/chat-drafts/{m1['id']}", headers=h_admin1).json()
    assert detail["env_id"] == env_b_id
    assert detail["env"]["name"] == "环境B"
    assert detail["changed"] is True  # 仅环境变化也视为有变更
    confirm_project(client, h_admin1, m1["id"])
    with app.state.session_factory() as db:
        p = db.get(Project, pid)
        assert p.env_id == env_b_id
        assert p.info[5] == "仅调整训练代码，不修改测试集"  # 档案字段未变

    # 2) 修改草稿未触碰 env，只改档案字段：confirm 成功并保留原绑定
    m2 = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1).json()
    assert m2["env_id"] == env_b_id and m2["env"]["id"] == env_b_id
    state2 = {"n": 0}

    def handler_c(request: httpx.Request) -> httpx.Response:
        state2["n"] += 1
        if state2["n"] == 1:
            return _sse_response(*_sse_tool("update_profile", {"约束": "新增约束：不改变测试集", "purpose": "更新约束"}, call_id="m2"))
        return _sse_response(*_sse_text("已更新约束。"))

    install_llm(handler_c)
    with _roles_on(app):
        events2 = _post_stream(client, h_admin1, m2["id"], {"text": "约束改为不改变测试集"})
    assert events2[-1]["draft"]["env_id"] == env_b_id
    confirm_project(client, h_admin1, m2["id"])
    with app.state.session_factory() as db:
        p = db.get(Project, pid)
        assert p.env_id == env_b_id
        assert p.info[5] == "新增约束：不改变测试集"

    # 3) 修改草稿未做任何修改：confirm 409，绑定不变
    m3 = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1).json()
    failed = confirm_draft_expect_error(client, h_admin1, m3["id"])
    assert "未检测到项目变更" in failed["confirm_error"]
    with app.state.session_factory() as db:
        assert db.get(Project, pid).env_id == env_b_id


# ---------------------------------------------------------------- 执行者 Agent（真实模式）
def test_experiment_workspace_agent_remote_mode(client, h_admin1, app, install_llm, fake_remote):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="远端工作区项目")
    goal_dto = create_goal(client, h_admin1, project["id"], name="远端工作区目标")
    env = _create_env(client, h_admin1, name="远端环境", host="10.3.3.3")
    remote_dir = f"/data/orbit/p{project['id']}/g{goal_dto['id']}/exp-000001"

    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=0, device="GPU 0",
            dataset={}, tests=[], prompt_snapshot="任务书：把学习率改为 0.002", state="running",
            env_id=env["id"], remote_dir=remote_dir, workspace=remote_dir,
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id

    fake_remote.listdir_map[remote_dir] = [
        {"name": "train.py", "is_dir": False, "size": 10},
        {"name": "config.yaml", "is_dir": False, "size": 8},
    ]
    fake_remote.listdir_map["/data/ref-project"] = [{"name": "train.py", "is_dir": False, "size": 10}]
    sibling_dir = f"/data/orbit/p{project['id']}/g{goal_dto['id'] + 1}/exp-000007"
    fake_remote.listdir_map[sibling_dir] = [
        {"name": "train.py", "is_dir": False, "size": 10},
        {"name": "notes.md", "is_dir": False, "size": 5},
    ]
    fake_remote.run_result = remote_ssh.RemoteResult(0, '{"name": "准确率", "value": 0.91}\n', "", "SHA256:FP-ENV-1")

    steps = [
        ("list_files", {"path": "/data/ref-project", "purpose": "查看参考训练工程"}, "ws1"),
        ("list_files", {"path": sibling_dir, "purpose": "借鉴同项目其他实验"}, "ws1b"),
        ("write_file", {"path": f"{sibling_dir}/train.py", "content": "x = 1\n", "purpose": "尝试修改其他实验"}, "ws1c"),
        ("write_file", {"path": "/data/ref-project/hack.py", "content": "x = 1\n", "purpose": "尝试修改参考工程"}, "ws2"),
        ("write_file", {"path": "../escape.txt", "content": "x = 1\n", "purpose": "尝试写到同项目其他目录"}, "ws3"),
        ("write_file", {"path": "/etc/evil.txt", "content": "x = 1\n", "purpose": "尝试越界写入"}, "ws3b"),
        ("write_file", {"path": "orbit_metrics.py", "content": METRICS_SCRIPT, "purpose": "写入指标采集脚本"}, "ws4"),
        ("run_bash", {"command": "python orbit_metrics.py", "purpose": "验证指标脚本"}, "ws5"),
    ]
    prompts: list[str] = []
    tool_outputs: dict[str, str] = {}
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        prompts.append("\n".join(str(m.get("content") or "") for m in body["messages"]))
        tool_names = {t["function"]["name"] for t in body.get("tools", [])}
        assert {"list_files", "read_file", "search_files", "write_file", "edit_file", "run_bash"} <= tool_names
        for tool in body["tools"]:
            assert "purpose" in tool["function"]["parameters"]["properties"]
        last = body["messages"][-1]
        if last.get("role") == "tool":
            tool_outputs[str(last.get("tool_call_id"))] = str(last.get("content") or "")
        if state["n"] < len(steps):
            name, args, call_id = steps[state["n"]]
            state["n"] += 1
            return _sse_response(*_sse_tool(name, args, call_id=call_id))
        return _sse_response(*_sse_text("已写入 orbit_metrics.py 并验证通过。"))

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
            assert run is not None
            run_status = run.status
            run_kind = run.kind
            run_prompt = run.prompt or ""
            run_result = run.result

    assert result is not None
    assert result["serial"] == 1
    assert result["summary"] == "已写入 orbit_metrics.py 并验证通过。"
    assert result["files"] == ["orbit_metrics.py"]
    assert result["rounds"] == len(steps) + 1
    assert run_status == "ok" and run_kind == "workspace"
    assert run_result["files"] == ["orbit_metrics.py"]
    assert state["n"] == len(steps)

    # 远端模式提示词与工具结果
    assert prompts and "远端训练机" in prompts[0]
    assert remote_dir in prompts[0] and "/data/ref-project" in prompts[0]
    assert "远端环境" in prompts[0] and "10.3.3.3" in prompts[0]
    assert "orbit_metrics.py" in prompts[0]
    assert "远端训练机" in run_prompt and remote_dir in run_prompt
    assert "train.py" in tool_outputs["ws1"]
    # 同项目其他实验工作目录可只读查看（借鉴经验），但不可写
    assert "train.py" in tool_outputs["ws1b"] and "notes.md" in tool_outputs["ws1b"]
    assert "只读参考" in tool_outputs["ws1c"]
    assert "只读参考" in tool_outputs["ws2"]
    sibling_root = f"/data/orbit/p{project['id']}"
    assert sibling_root in prompts[0] and "同项目其他实验工作目录" in prompts[0]
    assert sibling_root in run_prompt
    # ../escape.txt 归一化后落在同项目目录内，同样只读；真正越界（项目外）才是「只能修改实验工作目录」
    assert "只读参考" in tool_outputs["ws3"]
    assert "只能修改实验工作目录内的文件" in tool_outputs["ws3b"]
    assert "退出码 0" in tool_outputs["ws5"] and "准确率" in tool_outputs["ws5"]

    # 写入只落在远端实验工作目录；参考目录与越界路径未被写入
    assert [path for path, _data in fake_remote.write_calls] == [f"{remote_dir}/orbit_metrics.py"]
    assert fake_remote.files[f"{remote_dir}/orbit_metrics.py"] == METRICS_SCRIPT.encode("utf-8")
    assert "/data/ref-project/hack.py" not in fake_remote.files
    assert remote_dir in fake_remote.listdir_calls and "/data/ref-project" in fake_remote.listdir_calls
    assert sibling_dir in fake_remote.listdir_calls

    # run_bash 走远端 remote_tools：加载激活命令、进入远端工作目录
    assert len(fake_remote.run_calls) == 1
    script = fake_remote.run_calls[0][0]
    lines = script.splitlines()
    assert lines[0] == "source /opt/env.sh"
    assert f"cd {remote_dir} || exit 97" in lines
    assert "export PYTHONIOENCODING=utf-8 PYTHONUTF8=1" in lines
    assert lines[-1] == "python orbit_metrics.py"


# ---------------------------------------------------------------- 执行者 Agent：工具描述与未配置环境
def test_workspace_tools_remote_descriptions_and_rules():
    from app.services import agent as agent_svc

    by_name = {t["function"]["name"]: t["function"] for t in WORKSPACE_TOOLS}
    # 提交 / 放弃决定工具不是远端文件工具，不带 env 参数
    decision_tools = {"submit_training", "abort_preparation", "message_coordinator"}
    assert set(by_name) == {
        "list_files", "read_file", "search_files", "write_file", "edit_file", "run_bash",
    } | decision_tools
    for name, fn in by_name.items():
        if name in decision_tools:
            continue
        desc = fn["description"]
        assert "平台后端主机" not in desc and "PowerShell" not in desc, name
        assert "SSH" in desc and "env" in desc, name
        assert "未配置运行环境" in desc, name
        assert fn["parameters"]["properties"]["env"]["enum"] == ["training", "test"], name
    assert "测试环境只读" in by_name["write_file"]["description"]
    assert "测试环境只读" in by_name["edit_file"]["description"]
    assert "测试环境只读" in by_name["run_bash"]["description"]
    # 共享常量保持原样，避免影响草稿/协调者浅拷贝逻辑
    assert "平台后端主机" in agent_svc.RUN_BASH_TOOL["function"]["description"]
    assert "平台后端主机" not in WORKSPACE_TOOL_RULE
    assert "SSH" in WORKSPACE_TOOL_RULE and "env" in WORKSPACE_TOOL_RULE
    assert "configure_training_env" in WORKSPACE_TOOL_RULE and "bind_training_env" in WORKSPACE_TOOL_RULE
    assert "平台本机" in WORKSPACE_TOOL_RULE
    assert "SSH" in REMOTE_WORKSPACE_RULE and "env=\"training\"" in REMOTE_WORKSPACE_RULE
    assert "env=\"test\"" in REMOTE_WORKSPACE_RULE and "只读" in REMOTE_WORKSPACE_RULE


def test_experiment_workspace_agent_unbound_env_rejects_all_tools_and_never_local(
    client, h_admin1, app, install_llm, fake_remote, tmp_path
):
    """未绑定运行环境：6 个工具全部拒绝并提示先配置环境，不读取/写入平台本机，也不执行本机命令。"""
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="未绑定环境项目")
    goal_dto = create_goal(client, h_admin1, project["id"], name="未绑定环境目标")
    local_dir = tmp_path / "local-workspace"
    local_dir.mkdir()
    secret = local_dir / "secret.txt"
    secret.write_text("LOCAL-SECRET-ONLY", encoding="utf-8")
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=0, device="GPU 0",
            dataset={}, tests=[], prompt_snapshot="任务书：修改配置", state="running",
            workspace=str(local_dir),
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id

    steps = [
        ("list_files", {"path": str(tmp_path), "purpose": "查看本机目录"}, "u1"),
        ("read_file", {"path": str(secret), "purpose": "读取本机文件"}, "u2"),
        ("search_files", {"query": "LOCAL-SECRET", "path": str(tmp_path), "purpose": "搜索本机"}, "u3"),
        ("write_file", {"path": str(local_dir / "x.txt"), "content": "x", "purpose": "写入本机"}, "u4"),
        ("edit_file", {"path": str(secret), "old_string": "LOCAL", "new_string": "X", "purpose": "修改本机"}, "u5"),
        ("run_bash", {"command": f"cat {secret}", "purpose": "执行本机命令"}, "u6"),
    ]
    prompts: list[str] = []
    tool_outputs: dict[str, str] = {}
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        prompts.append("\n".join(str(m.get("content") or "") for m in body["messages"]))
        last = body["messages"][-1]
        if last.get("role") == "tool":
            tool_outputs[str(last.get("tool_call_id"))] = str(last.get("content") or "")
        if state["n"] < len(steps):
            name, args, call_id = steps[state["n"]]
            state["n"] += 1
            return _sse_response(*_sse_tool(name, args, call_id=call_id))
        return _sse_response(*_sse_text("请先配置并绑定训练环境。"))

    install_llm(handler)
    with _roles_on(app):
        with app.state.session_factory() as db:
            result, run = experiment_workspace_agent(
                db, db.get(Goal, goal_dto["id"]), db.get(Experiment, exp_id),
                idea={"change": "修改配置", "hypothesis": "h", "risk": "r"},
                settings=app.state.settings, transport=app.state.llm_transport,
            )
            db.commit()
            assert run is not None and run.status == "ok"

    assert result is not None and result["files"] == []
    assert state["n"] == len(steps)
    for call_id, output in tool_outputs.items():
        assert "尚未配置运行环境" in output, call_id
        assert "configure_training_env" in output and "bind_training_env" in output, call_id
        assert "LOCAL-SECRET-ONLY" not in output, call_id
    assert not fake_remote.probe_calls and not fake_remote.listdir_calls and not fake_remote.stat_calls
    assert not fake_remote.read_calls and not fake_remote.write_calls and not fake_remote.run_calls
    # 本机文件保持原样，没有创建新文件
    assert secret.read_text(encoding="utf-8") == "LOCAL-SECRET-ONLY"
    assert not (local_dir / "x.txt").exists()
    # system prompt 说明远端 SSH / env / 未配置提示，不出现本机 workspace 路径
    prompt = prompts[0]
    assert "平台后端主机" not in prompt
    assert "通过 SSH" in prompt and "env" in prompt
    assert "尚未配置运行环境" in prompt and "bind_training_env" in prompt
    assert str(tmp_path) not in prompt
    assert "未绑定运行环境" in prompt

    trace = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    assert trace["runtime"]["mode"] == "unbound"
    assert trace["runtime"]["workspace"] == "未绑定运行环境"
    # 服务端生成字段（runtime/context/system_prompt/user_prompt/prompt_snapshot）不出现本机 workspace 路径；
    # events.args 是模型自己发起的工具调用参数（审计记录），不在此约束内
    server_part = {k: v for k, v in trace.items() if k != "events"}
    local_needle = json.dumps(str(tmp_path), ensure_ascii=False)[1:-1]
    assert local_needle not in json.dumps(server_part, ensure_ascii=False)
    for ev in trace["events"]:
        assert "LOCAL-SECRET-ONLY" not in json.dumps(ev, ensure_ascii=False)


# ---------------------------------------------------------------- 实验回报（真实模式 ctx）
def test_experiment_agent_report_remote_ctx_fields(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="远端回报项目")
    goal_dto = create_goal(client, h_admin1, project["id"], name="远端回报目标")
    env = _create_env(client, h_admin1, name="远端环境", host="10.3.3.3")
    remote_dir = "/data/orbit/p9/g9/exp-000001"
    log_text = "".join(f"ROW-{i:02d} accuracy=0.{i:02d}\n" for i in range(1, 71))

    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=0, device="GPU 0",
            dataset={}, tests=[], prompt_snapshot="任务书：远端训练", state="completed",
            env_id=env["id"], remote_dir=remote_dir, workspace=remote_dir, remote_exit=0,
            remote_log=log_text, remote_metrics={"latest": {"准确率": {"value": 0.91}, "F1": 0.88}},
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id

    prompts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        prompts.append("\n".join(str(m.get("content") or "") for m in body["messages"]))
        return _json_reply({
            "report": "远端训练已完成，准确率提升。",
            "lesson": "远端训练日志可用于回报",
            "next_step": "继续复验",
        })

    install_llm(handler)
    with _roles_on(app):
        with app.state.session_factory() as db:
            goal = db.get(Goal, goal_dto["id"])
            exp = db.get(Experiment, exp_id)
            parsed, run = experiment_agent_report(
                db, goal, exp, prev=[0.8, 0.7, 0.0], metrics=[0.91, 0.88, 1.0],
                status="刷新最佳", settings=app.state.settings, transport=app.state.llm_transport,
            )
            db.commit()
            assert run is not None
            run_status = run.status
    assert parsed is not None and parsed["report"].startswith("远端训练已完成")
    assert run_status == "ok"
    assert len(prompts) == 1
    prompt = prompts[0]
    assert "远端工作目录" in prompt and remote_dir in prompt
    assert '"退出码": 0' in prompt
    assert "训练日志摘录" in prompt
    # 只摘录最近 60 行（第 11-70 行），更早的行不进入提示词
    assert "ROW-70" in prompt and "ROW-11" in prompt
    assert "ROW-05" not in prompt and "ROW-10 " not in prompt
    assert "采集指标摘要" in prompt
    assert "准确率：0.91" in prompt and "F1：0.88" in prompt

    # 非远端实验不包含远端字段
    prompts.clear()
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        exp2 = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=2, kind=0, slot=0, device="GPU 0",
            dataset={}, tests=[], prompt_snapshot="任务书：模拟训练", state="completed",
        )
        db.add(exp2)
        db.commit()
        exp2_id = exp2.id
    with _roles_on(app):
        with app.state.session_factory() as db:
            parsed2, run2 = experiment_agent_report(
                db, db.get(Goal, goal_dto["id"]), db.get(Experiment, exp2_id),
                prev=[0.9, 0.8, 0.0], metrics=[0.9, 0.8, 1.0], status="未超越",
                settings=app.state.settings, transport=app.state.llm_transport,
            )
            db.commit()
            run2_status = run2.status if run2 is not None else ""
    assert parsed2 is not None and run2_status == "ok"
    assert len(prompts) == 1
    assert "远端工作目录" not in prompts[0] and "训练日志摘录" not in prompts[0]
    assert "采集指标摘要" not in prompts[0]
