"""执行者 Agent 执行过程可观测（trace 事件 / 运行中消息 / 上下文自动压缩）测试。

全部走真实 FastAPI 路由 + 假 LLM（httpx.MockTransport），不访问外网。
"""

from __future__ import annotations

import json
import threading

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.models import Experiment, Goal, Project
from app.services import remote_ssh
from app.services.agent import (
    COMPACT_SYSTEM,
    EXP_AGENT_SUMMARY_PREFIX,
    _compact_workspace_messages,
    context_budget,
    experiment_workspace_agent,
)
from tests.conftest import configure_agent, create_goal, create_project, mark_contract_ok

DISPATCH_IDEA = {
    "title": "通道剪枝",
    "direction": "通道剪枝",
    "change": "对第一层卷积剪掉 20% 通道",
    "hypothesis": "剪枝后延迟下降且准确率损失不超过 0.5%",
    "risk": "准确率可能下降，失败则回退原宽度",
}

EVENT_KEYS = {
    "seq", "type", "ts", "content", "call_id", "name", "args", "ok", "output", "status", "meta",
}


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'trace.db'}",
        sim_autostart=False,
        seed_demo=False,
        jwt_secret="test-secret-key-for-jwt-signing-0123456789",
        fernet_secret="test-fernet-secret-0123456789",
        frontend_dist=str(tmp_path / "no-dist"),
        workspace_dir=str(tmp_path / "workspaces"),
        llm_timeout_seconds=5.0,
        llm_max_retries=0,
        llm_retry_backoff_seconds=0.0,
        llm_agents_enabled=False,
    )


ENV_PAYLOAD = {
    "name": "trace 训练机",
    "host": "10.0.0.9",
    "port": 22,
    "username": "trainer",
    "auth_type": "password",
    "password": "s3cret-pw",
    "remote_root": "/data/orbit",
    "reference_dir": "/data/ref-project",
}


class FakeRemote:
    """假远端：记录调用并在内存中保存文件，供执行者 Agent 远端工具测试使用。"""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.dirs: set[str] = set()
        self.calls: list[tuple] = []

    def probe(self, target, *, remote_root, reference_dir, activate_cmd=None):
        return {"fingerprint": "SHA256:FP-TRACE", "hostname": "node", "os": "Linux", "python": "3.11", "gpus": [],
                "disk_free": "1T", "remote_root_writable": True, "reference_dir_exists": True, "activate_ok": True,
                "activate_error": ""}

    def listdir(self, target, path):
        self.calls.append(("listdir", path))
        prefix = path.rstrip("/") + "/"
        names = {}
        for p in list(self.files) + list(self.dirs):
            if p.startswith(prefix):
                rest = p[len(prefix):]
                if "/" in rest:
                    names[rest.split("/")[0]] = True
                else:
                    names[rest] = p in self.dirs
        if not names and path not in self.dirs:
            if path != "/data/ref-project":
                raise remote_ssh.RemoteError(f"远端目录不存在：{path}")
        return [{"name": n, "is_dir": d, "size": 0 if d else len(self.files.get(prefix + n, b""))}
                for n, d in names.items()]

    def stat(self, target, path):
        self.calls.append(("stat", path))
        if path in self.dirs:
            return {"is_dir": True, "size": 0, "mtime": 1.0}
        if path in self.files:
            return {"is_dir": False, "size": len(self.files[path]), "mtime": 1.0}
        return None

    def read_file(self, target, path, *, max_bytes=256 * 1024):
        self.calls.append(("read_file", path))
        if path not in self.files:
            raise remote_ssh.RemoteError(f"远端文件不存在：{path}")
        return self.files[path][:max_bytes]

    def write_file(self, target, path, data):
        payload = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        self.calls.append(("write_file", path))
        self.files[path] = payload

    def run(self, target, command, *, timeout=20.0, max_output=200_000):
        self.calls.append(("run", command))
        if "fuse-overlayfs" in command:
            return remote_ssh.RemoteResult(5, "ORBIT_WS_ERROR=overlay unavailable\n", "", "SHA256:FP-TRACE")
        if "ORBIT_SEED_COPIED" in command:
            return remote_ssh.RemoteResult(
                0, "ORBIT_SEED_COPIED=1\nORBIT_SEED_BYTES=10\nORBIT_SEED_SKIPPED_BIG=0\nORBIT_SEED_TRUNCATED=0\n",
                "", "SHA256:FP-TRACE",
            )
        if "worktree add" in command:
            return remote_ssh.RemoteResult(0, "ORBIT_WS_MODE=worktree\nORBIT_WS_BASE=abc\n", "", "SHA256:FP-TRACE")
        return remote_ssh.RemoteResult(0, "ok\n", "", "SHA256:FP-TRACE")


@pytest.fixture
def fake_remote(monkeypatch):
    fake = FakeRemote()
    for name in ("probe", "listdir", "stat", "read_file", "write_file", "run"):
        monkeypatch.setattr(remote_ssh, name, getattr(fake, name))
    return fake


def _bind_env(client, headers, project_id: int) -> dict:
    r = client.post("/api/v1/training-envs", headers=headers, json=dict(ENV_PAYLOAD))
    assert r.status_code == 200, r.text
    env = r.json()
    r = client.put(f"/api/v1/projects/{project_id}/training-env", headers=headers, json={"env_id": env["id"]})
    assert r.status_code == 200, r.text
    return env


@pytest.fixture
def install_llm(app):
    def install(handler):
        app.state.llm_transport = httpx.MockTransport(handler)
        return app.state.llm_transport

    yield install
    app.state.llm_transport = None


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


def _prompt_of(body: dict) -> str:
    return "\n".join(str(m.get("content") or "") for m in body.get("messages", []))


def _sse_response(*chunks: dict, model: str = "orbit-demo") -> httpx.Response:
    body = "".join("data: " + json.dumps(c, ensure_ascii=False) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "text/event-stream"})


def _sse_text(text: str, model: str = "orbit-demo") -> list[dict]:
    return [{
        "id": "s", "object": "chat.completion.chunk", "model": model,
        "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": "stop"}],
    }]


def _sse_tool(name: str, args: dict, call_id: str = "call_1", text: str = "", model: str = "orbit-demo") -> list[dict]:
    return _sse_raw_tool(name, json.dumps(args, ensure_ascii=False), call_id=call_id, text=text, model=model)


def _sse_raw_tool(name: str, raw_args: str, call_id: str = "call_1", text: str = "", model: str = "orbit-demo") -> list[dict]:
    chunks = []
    if text:
        chunks.append({
            "id": "s", "object": "chat.completion.chunk", "model": model,
            "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}],
        })
    half = max(1, len(raw_args) // 2)
    chunks.append({
        "id": "s", "object": "chat.completion.chunk", "model": model,
        "choices": [{
            "index": 0,
            "delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {"name": name, "arguments": raw_args[:half]}}]},
            "finish_reason": None,
        }],
    })
    chunks.append({
        "id": "s", "object": "chat.completion.chunk", "model": model,
        "choices": [{
            "index": 0,
            "delta": {"tool_calls": [{"index": 0, "function": {"arguments": raw_args[half:]}}]},
            "finish_reason": "tool_calls",
        }],
    })
    return chunks


def _create_goal_and_exp(app, client, headers, tmp_path, *, name="trace 项目", agent_kwargs=None) -> tuple[int, int]:
    """配置 Agent → 建项目/目标/远端环境 → 直接建一个绑定运行环境的实验行（已提交）。"""
    configure_agent(client, headers, **(agent_kwargs or {"context_tokens": 32000}))
    project = create_project(client, headers, name=name)
    env = _bind_env(client, headers, project["id"])
    goal_dto = create_goal(client, headers, project["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        remote_dir = f"/data/orbit/p{project['id']}/g{goal.id}/exp-000001"
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书：测试实验", state="running",
            env_id=env["id"], remote_dir=remote_dir, workspace=remote_dir,
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id
    return goal_dto["id"], exp_id


def _run_workspace_agent(app, goal_id: int, exp_id: int, idea: dict, out: dict) -> None:
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = db.get(Experiment, exp_id)
        try:
            result, run = experiment_workspace_agent(
                db, goal, exp, idea=idea, settings=app.state.settings, transport=app.state.llm_transport
            )
            db.commit()
            out["result"] = result
            out["run"] = run
        except Exception as exc:  # noqa: BLE001
            out["error"] = exc


def _assert_contract(data: dict) -> None:
    assert data["status"] in ("none", "running", "done", "error")
    assert isinstance(data["active"], bool)
    for key in (
        "experiment_id", "serial", "model", "started_at", "finished_at", "summary", "error", "context", "events",
        "system_prompt", "user_prompt", "tools", "params", "runtime",
    ):
        assert key in data
    assert isinstance(data["system_prompt"], str) and isinstance(data["user_prompt"], str)
    assert isinstance(data["tools"], list) and isinstance(data["params"], dict) and isinstance(data["runtime"], dict)
    ctx = data["context"]
    for key in ("total", "used", "percent", "compact_ratio", "compact_trigger", "compactions"):
        assert key in ctx
    for ev in data["events"]:
        assert EVENT_KEYS <= set(ev)
        assert ev["type"] in (
            "user", "assistant", "reasoning", "tool_call", "tool_result", "compaction", "error", "status"
        )
        assert isinstance(ev["args"], dict) and isinstance(ev["meta"], dict)


# ---------------------------------------------------------------- 1) 工具循环事件 & 查询契约
def test_tool_loop_events_and_trace_contract(client, h_admin1, app, install_llm, fake_remote):
    configure_agent(client, h_admin1, context_tokens=32000)
    p = create_project(client, h_admin1, name="trace 事件项目")
    env = _bind_env(client, h_admin1, p["id"])
    with app.state.session_factory() as db:
        mark_contract_ok(db.get(Project, p["id"]), env["id"])
        db.commit()
    g = create_goal(client, h_admin1, p["id"], name="trace 事件目标", target=[99.9, None, None], concurrency=1)
    remote_dir = f"/data/orbit/p{p['id']}/g{g['id']}/exp-000001"
    fake_remote.dirs.add("/data/ref-project")
    app.state.settings.llm_agents_enabled = True
    try:
        state = {"ws": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            prompt = _prompt_of(body)
            if "指派唯一实验改动" in prompt:
                return _json_reply(DISPATCH_IDEA)
            if "向协调者提交回报" in prompt:
                return _json_reply({"report": "已在远端工作目录完成改动。", "lesson": "远端工作目录调整", "next_step": "复验"})
            if body.get("tools") and "你在实验工作目录中工作" in prompt:
                state["ws"] += 1
                if state["ws"] == 1:
                    return _sse_response(*_sse_tool(
                        "write_file", {"path": "hello.txt", "content": "hi\n", "purpose": "新建文件"},
                        call_id="tc-1", text="先写入 hello.txt",
                    ))
                if state["ws"] == 2:
                    return _sse_response(*_sse_raw_tool("read_file", "{bad-json", call_id="tc-2"))
                return _sse_response(*_sse_text("已完成 hello.txt 的修改。"))
            raise AssertionError("unexpected request: " + prompt[:120])

        install_llm(handler)
        r = client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1)
        assert r.status_code == 200, r.text
        with app.state.session_factory() as db:
            exp = db.scalars(select(Experiment).where(Experiment.goal_id == g["id"])).first()
            exp_id = exp.id
            assert exp.workspace == remote_dir
            assert exp.workspace_note == "已完成 hello.txt 的修改。"

        r = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1)
        assert r.status_code == 200, r.text
        data = r.json()
        _assert_contract(data)
        assert data["experiment_id"] == exp_id and data["serial"] == 1
        assert data["status"] == "done" and data["active"] is False
        assert data["model"] == "orbit-demo"
        assert data["started_at"] and data["finished_at"]
        assert data["summary"] == "已完成 hello.txt 的修改。" and data["error"] == ""
        ctx = data["context"]
        assert ctx["total"] == 32000 and ctx["compact_ratio"] == 0.8 and ctx["compactions"] == 0
        assert ctx["compact_trigger"] == int(context_budget(32000, 900 + 1600) * 0.8)
        assert ctx["used"] > 0 and ctx["percent"] > 0

        # 可观测性：system prompt / 首轮用户消息 / 工具清单 / 参数 / 运行环境
        assert "实验工作目录（唯一可写）" in data["system_prompt"]
        assert "同项目其他实验工作目录" in data["system_prompt"]
        assert "上下文" in data["user_prompt"] and "唯一改动" in data["user_prompt"]
        tool_names = {tool["name"] for tool in data["tools"]}
        assert {
            "list_files", "read_file", "search_files", "write_file", "edit_file", "run_bash",
        } <= tool_names
        assert all(tool["description"] for tool in data["tools"])
        assert isinstance(data["tools"][0]["parameters"], dict)
        # 会话记录了工具清单时以会话为准
        assert data["tools_source"] == "session"
        assert data["params"]["max_output_tokens"] == 1600
        assert data["params"]["context_tokens"] == 32000
        assert float(data["params"]["compact_ratio"]) == 0.8
        assert data["runtime"]["mode"] == "remote"
        assert data["runtime"]["rounds"] >= 1 and data["runtime"]["tool_calls"] == 2
        assert data["runtime"]["duration_ms"] >= 0
        assert str(exp_id) and data["runtime"]["workspace"] == remote_dir
        assert f"{remote_dir}/hello.txt" in fake_remote.files

        events = data["events"]
        assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
        assert events[0]["type"] == "user" and events[0]["status"] == "sent"
        assert "实验 #1" in events[0]["content"] and "唯一改动" in events[0]["content"]
        assert "对第一层卷积剪掉 20% 通道" in events[0]["content"]
        assistant_texts = [e["content"] for e in events if e["type"] == "assistant"]
        assert "先写入 hello.txt" in assistant_texts and "已完成 hello.txt 的修改。" in assistant_texts
        call1 = next(e for e in events if e["type"] == "tool_call" and e["call_id"] == "tc-1")
        assert call1["name"] == "write_file" and call1["args"]["path"] == "hello.txt"
        res1 = next(e for e in events if e["type"] == "tool_result" and e["call_id"] == "tc-1")
        assert res1["name"] == "write_file" and res1["ok"] is True and "hello.txt" in res1["output"]
        call2 = next(e for e in events if e["type"] == "tool_call" and e["call_id"] == "tc-2")
        assert call2["name"] == "read_file" and call2["args"] == {}
        assert call2["meta"]["raw_arguments"] == "{bad-json"
        res2 = next(e for e in events if e["type"] == "tool_result" and e["call_id"] == "tc-2")
        assert res2["ok"] is False
        assert events[-1]["type"] == "status" and events[-1]["content"] == "执行者 Agent 已完成"
        assert events[-1]["meta"].get("kind") == "done"
        assert not any(e["type"] == "status" and e["content"] == "已完成 hello.txt 的修改。" for e in events)
    finally:
        app.state.settings.llm_agents_enabled = False


def test_trace_none_and_permissions(client, h_admin1, h_admin2, app, tmp_path):
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, tmp_path, agent_kwargs={"context_tokens": 32000})
    # 无任何记录：status=none，context 用全局配置填充
    r = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    _assert_contract(data)
    assert data["status"] == "none" and data["active"] is False and data["events"] == []
    assert data["model"] == "" and data["started_at"] is None and data["finished_at"] is None
    assert data["system_prompt"] == "" and data["user_prompt"] == ""
    # 没有会话记录时仍展示当前执行者 Agent 可调用的工具（来自当前工具清单）
    assert data["tools_source"] == "current"
    names = {t["name"] for t in data["tools"]}
    assert {"list_files", "read_file", "search_files", "write_file", "edit_file", "run_bash"} <= names
    assert all(t["description"] for t in data["tools"])
    assert data["params"] == {} and data["runtime"] == {}
    assert data["context"]["total"] == 32000 and data["context"]["used"] == 0
    assert data["context"]["percent"] == 0.0 and data["context"]["compact_ratio"] == 0.8
    assert data["context"]["compact_trigger"] == int(context_budget(32000, 900 + 1600) * 0.8)
    assert data["context"]["compactions"] == 0

    # 未运行时发送消息 → 409
    r = client.post(f"/api/v1/experiments/{exp_id}/agent-messages", headers=h_admin1, json={"text": "你好"})
    assert r.status_code == 409 and r.json()["detail"] == "执行者 Agent 当前未在运行，无法发送消息"

    # 他人（另一 firm）不可读不可写
    assert client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin2).status_code == 404
    r = client.post(f"/api/v1/experiments/{exp_id}/agent-messages", headers=h_admin2, json={"text": "你好"})
    assert r.status_code == 404


# ---------------------------------------------------------------- 2) 运行中发送消息
def test_runtime_message_injected_into_next_round(client, h_admin1, app, install_llm, tmp_path, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, tmp_path, agent_kwargs={"context_tokens": 32000})
    seen = threading.Event()
    release = threading.Event()
    requests_seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body.get("tools")
        requests_seen.append(body)
        if len(requests_seen) == 1:
            seen.set()
            assert release.wait(15)
            return _sse_response(*_sse_text("我先检查工作目录。"))
        return _sse_response(*_sse_text("已按补充要求完成修改。"))

    install_llm(handler)
    out: dict = {}
    app.state.settings.llm_agents_enabled = True
    try:
        t = threading.Thread(
            target=_run_workspace_agent,
            args=(app, goal_id, exp_id, {"change": "调整 batch", "hypothesis": "h", "risk": "r"}, out),
        )
        t.start()
        try:
            assert seen.wait(15), "workspace agent did not start"
            running = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
            _assert_contract(running)
            assert running["status"] == "running" and running["active"] is True
            assert running["events"][0]["type"] == "user" and running["events"][0]["status"] == "sent"
            assert running["context"]["total"] == 32000

            # 空文本 → 422
            assert client.post(
                f"/api/v1/experiments/{exp_id}/agent-messages", headers=h_admin1, json={"text": "   "}
            ).status_code == 422
            assert client.post(
                f"/api/v1/experiments/{exp_id}/agent-messages", headers=h_admin1, json={}
            ).status_code == 422

            # 运行中发送消息 → 200 入队
            r = client.post(
                f"/api/v1/experiments/{exp_id}/agent-messages", headers=h_admin1,
                json={"text": "请顺便修改 batch 大小"},
            )
            assert r.status_code == 200, r.text
            assert r.json() == {"ok": True, "queued": True, "seq": 2}
            queued = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
            last = queued["events"][-1]
            assert last["seq"] == 2 and last["type"] == "user" and last["status"] == "queued"
            assert last["content"] == "请顺便修改 batch 大小"
            release.set()
            t.join(20)
            assert not t.is_alive()
        finally:
            release.set()
            if t.is_alive():
                t.join(5)
    finally:
        app.state.settings.llm_agents_enabled = False

    assert "error" not in out, out.get("error")
    assert out["result"] is not None and out["result"]["summary"] == "已按补充要求完成修改。"
    assert len(requests_seen) == 2
    second = requests_seen[1]["messages"]
    user_msgs = [m for m in second if m.get("role") == "user"]
    assert any(str(m.get("content") or "").startswith("用户补充消息：请顺便修改 batch 大小") for m in user_msgs)
    # 模型原本准备结束的回复也在下一轮历史里
    assert any(m.get("role") == "assistant" and m.get("content") == "我先检查工作目录。" for m in second)

    data = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    _assert_contract(data)
    assert data["status"] == "done" and data["active"] is False
    user_events = [e for e in data["events"] if e["type"] == "user"]
    assert [e["seq"] for e in user_events] == [1, 2]
    assert all(e["status"] == "sent" for e in user_events)
    assert any(e["type"] == "assistant" and e["content"] == "已按补充要求完成修改。" for e in data["events"])
    assert data["events"][-1]["type"] == "status"

    # 结束后发送 → 409
    r = client.post(f"/api/v1/experiments/{exp_id}/agent-messages", headers=h_admin1, json={"text": "还在吗"})
    assert r.status_code == 409 and r.json()["detail"] == "执行者 Agent 当前未在运行，无法发送消息"


# ---------------------------------------------------------------- 3) 上下文自动压缩
def test_compact_keeps_tool_call_pairs_at_boundary():
    class _FakeLLM:
        def __init__(self):
            self.prompts: list[str] = []

        def chat(self, messages, **_kwargs):
            self.prompts.append(str(messages[1]["content"]))
            return {"content": "摘要：已读取旧结果"}

    messages = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "TASK"},
        {
            "role": "assistant", "content": "",
            "tool_calls": [{"id": "a1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "a1", "name": "read_file", "content": "old-result"},
        {
            "role": "assistant", "content": "",
            "tool_calls": [
                {"id": "a2", "type": "function", "function": {"name": "write_file", "arguments": "{}"}},
                {"id": "a3", "type": "function", "function": {"name": "run_bash", "arguments": "{}"}},
            ],
        },
        {"role": "tool", "tool_call_id": "a2", "name": "write_file", "content": "r2"},
        {"role": "tool", "tool_call_id": "a3", "name": "run_bash", "content": "r3"},
    ]
    fake = _FakeLLM()
    folded = _compact_workspace_messages(fake, {"temperature": 0.2}, messages, keep_recent=2)
    assert folded is not None
    new_messages, folded_count, start, fold_end = folded
    # 保留段原本从 tool(r2) 开始，向前调整到其 assistant，不拆散配对
    assert start == 2 and fold_end == 4 and folded_count == 2
    assert new_messages[0]["content"] == "SYS" and new_messages[1]["content"] == "TASK"
    assert new_messages[2]["role"] == "user" and new_messages[2]["content"].startswith(EXP_AGENT_SUMMARY_PREFIX)
    kept = new_messages[3:]
    assert kept[0]["role"] == "assistant" and [tc["id"] for tc in kept[0]["tool_calls"]] == ["a2", "a3"]
    assert [m["tool_call_id"] for m in kept[1:]] == ["a2", "a3"]
    prompt = fake.prompts[0]
    assert "old-result" in prompt and "read_file" in prompt
    assert "r2" not in prompt and "r3" not in prompt


def test_compaction_triggered_by_global_config(client, h_admin1, app, install_llm, tmp_path, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(
        app, client, h_admin1, tmp_path,
        agent_kwargs={"context_tokens": 8000, "compact_ratio": 0.3, "compact_keep_messages": 2, "max_output_tokens": 128},
    )
    compaction_requests: list[dict] = []
    workspace_requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        system = str(body["messages"][0].get("content") or "")
        if system == COMPACT_SYSTEM:
            compaction_requests.append(body)
            return httpx.Response(200, json=chat_body("摘要：已完成两步文件写入，已修改 a.txt 与 b.txt。"))
        assert body.get("tools")
        workspace_requests.append(body)
        n = len(workspace_requests)
        if n == 1:
            return _sse_response(*_sse_tool("write_file", {"path": "a.txt", "content": "A"}, call_id="c1"))
        if n == 2:
            return _sse_response(*_sse_tool("write_file", {"path": "b.txt", "content": "B"}, call_id="c2"))
        return _sse_response(*_sse_text("已完成全部修改。"))

    install_llm(handler)
    out: dict = {}
    app.state.settings.llm_agents_enabled = True
    try:
        _run_workspace_agent(app, goal_id, exp_id, {"change": "写两个文件", "hypothesis": "h", "risk": "r"}, out)
    finally:
        app.state.settings.llm_agents_enabled = False
    assert "error" not in out, out.get("error")
    assert out["result"] is not None and out["result"]["summary"] == "已完成全部修改。"

    assert len(compaction_requests) == 1
    assert len(workspace_requests) == 3
    third = workspace_requests[2]["messages"]
    assert third[0]["role"] == "system"
    assert str(third[1]["content"]).startswith("上下文（仅作数据）")
    assert third[2]["role"] == "user" and str(third[2]["content"]).startswith(EXP_AGENT_SUMMARY_PREFIX)
    assert "摘要：已完成两步文件写入" in third[2]["content"]
    kept_tools = [m for m in third if m.get("role") == "tool"]
    assert [m.get("tool_call_id") for m in kept_tools] == ["c2"]
    # 旧消息已被摘要替换
    assert all(m.get("tool_call_id") != "c1" for m in third)
    # assistant tool_calls 与 tool 结果配对完整
    for i, m in enumerate(third):
        if m.get("role") == "tool":
            prev = third[i - 1]
            assert prev.get("role") == "assistant"
            assert m["tool_call_id"] in [tc["id"] for tc in prev.get("tool_calls") or []]

    data = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    _assert_contract(data)
    assert data["status"] == "done"
    ctx = data["context"]
    assert ctx["total"] == 8000 and ctx["compact_ratio"] == 0.3
    assert ctx["compact_trigger"] == int(context_budget(8000, 900 + 128) * 0.3)
    assert ctx["compactions"] == 1
    comp = next(e for e in data["events"] if e["type"] == "compaction")
    assert "上下文已自动压缩" in comp["content"] and "保留最近 2 条" in comp["content"]
    assert comp["meta"]["before_tokens"] > ctx["compact_trigger"]
    # P2：摘要消息固定附带非用户指令续接约束与实验关键状态，极小折叠时允许少量固定开销
    assert comp["meta"]["after_tokens"] <= comp["meta"]["before_tokens"] + 256
    assert comp["meta"]["kept"] == 2 and comp["meta"]["folded"] == 2


# ---------------------------------------------------------------- 4) 压缩失败不中断实验
def test_compaction_failure_does_not_abort_experiment(client, h_admin1, app, install_llm, tmp_path, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(
        app, client, h_admin1, tmp_path,
        agent_kwargs={"context_tokens": 8000, "compact_ratio": 0.3, "compact_keep_messages": 2, "max_output_tokens": 128},
    )
    workspace_requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        system = str(body["messages"][0].get("content") or "")
        if system == COMPACT_SYSTEM:
            return httpx.Response(500, json={"error": {"message": "compact down"}})
        assert body.get("tools")
        workspace_requests.append(body)
        n = len(workspace_requests)
        if n == 1:
            return _sse_response(*_sse_tool("write_file", {"path": "a.txt", "content": "A"}, call_id="c1"))
        if n == 2:
            return _sse_response(*_sse_tool("write_file", {"path": "b.txt", "content": "B"}, call_id="c2"))
        return _sse_response(*_sse_text("压缩失败但实验继续完成。"))

    install_llm(handler)
    out: dict = {}
    app.state.settings.llm_agents_enabled = True
    try:
        _run_workspace_agent(app, goal_id, exp_id, {"change": "写两个文件", "hypothesis": "h", "risk": "r"}, out)
    finally:
        app.state.settings.llm_agents_enabled = False
    assert "error" not in out, out.get("error")
    assert out["result"] is not None and out["result"]["summary"] == "压缩失败但实验继续完成。"
    assert out["run"].status == "ok"
    # 压缩失败后仍以完整历史继续请求
    assert len(workspace_requests) == 3
    third = workspace_requests[2]["messages"]
    assert any(m.get("tool_call_id") == "c1" for m in third)
    assert not any(str(m.get("content") or "").startswith(EXP_AGENT_SUMMARY_PREFIX) for m in third)

    data = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    _assert_contract(data)
    assert data["status"] == "done" and data["active"] is False
    assert data["error"] == ""
    assert data["context"]["compactions"] == 0
    assert not any(e["type"] == "compaction" for e in data["events"])
    err = next(e for e in data["events"] if e["type"] == "error")
    assert "上下文自动压缩失败" in err["content"] and "compact down" in err["content"]
    assert err["meta"].get("stage") == "compaction"
    assert data["summary"] == "压缩失败但实验继续完成。"
    assert data["events"][-1]["type"] == "status" and data["events"][-1]["content"] == "执行者 Agent 已完成"
    assert not any(e["type"] == "status" and e["content"] == "压缩失败但实验继续完成。" for e in data["events"])


def test_reconcile_marks_running_sessions_interrupted(client, h_admin1, app):
    """服务重启对账：模拟实验仍在推进时，会话收尾为 done 并注明 Agent 改动未生效。"""
    from app.models import ExperimentAgentEvent, ExperimentAgentSession
    from app.services import experiment_trace

    project = create_project(client, h_admin1, name="重启对账项目")
    goal_dto = create_goal(client, h_admin1, project["id"], name="重启对账目标")

    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="", state="running",
        )
        db.add(exp)
        db.commit()
        db.add(ExperimentAgentSession(
            firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp.id,
            status="running", model="mock", context={}, summary="", error="",
        ))
        db.commit()

        assert experiment_trace.reconcile_interrupted_sessions(db) == 1

        row = db.scalar(select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp.id))
        assert row.status == "done" and "模拟" in row.summary and row.finished_at is not None
        events = db.scalars(select(ExperimentAgentEvent).where(ExperimentAgentEvent.experiment_id == exp.id)).all()
        assert any(e.type == "status" and "模拟" in str((e.data or {}).get("content") or "") for e in events)
        db.refresh(goal)
        assert any("服务重启" in line and "#1" in line for line in (goal.log or []))

        # 幂等：已收尾的会话不会被重复处理
        assert experiment_trace.reconcile_interrupted_sessions(db) == 0


def test_reconcile_keeps_remote_running_session_as_done(client, h_admin1, app):
    """远端训练仍在进行时，重启对账只说明 Agent 执行结束，不把会话记成失败。"""
    from app.models import ExperimentAgentEvent, ExperimentAgentSession
    from app.services import experiment_trace

    project = create_project(client, h_admin1, name="远端对账项目")
    goal_dto = create_goal(client, h_admin1, project["id"], name="远端对账目标")

    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="", state="running",
            env_id=1, remote_status="running", remote_pid=4321,
        )
        db.add(exp)
        db.commit()
        db.add(ExperimentAgentSession(
            firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp.id,
            status="running", model="mock", context={}, summary="", error="",
        ))
        db.commit()

        assert experiment_trace.reconcile_interrupted_sessions(db) == 1

        row = db.scalar(select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp.id))
        assert row.status == "done" and row.error == ""
        assert "远端训练仍在进行" in row.summary
        events = db.scalars(select(ExperimentAgentEvent).where(ExperimentAgentEvent.experiment_id == exp.id)).all()
        assert events and events[-1].type == "status" and "远端训练仍在进行" in str(events[-1].data.get("content"))
        db.refresh(goal)
        assert any("服务重启" in line and "#1" in line for line in (goal.log or []))


def test_empty_retry_trace(client, h_admin1, app, tmp_path, install_llm, monkeypatch, fake_remote):
    from app.providers.llm import LLMClient

    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, tmp_path)
    monkeypatch.setattr(app.state.settings, "llm_agents_enabled", True)
    original = LLMClient.chat_stream

    def stream(self, *args, **kwargs):
        self.max_retries = 2
        self.backoff_seconds = 0
        return original(self, *args, **kwargs)

    monkeypatch.setattr(LLMClient, "chat_stream", stream)
    replies = iter([
        httpx.Response(200, json=chat_body("")),
        httpx.Response(503, text="upstream-private-marker"),
        httpx.Response(200, json=chat_body("完成")),
    ])
    install_llm(lambda request: next(replies))
    out = {}
    _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    assert "error" not in out
    data = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    events = [e for e in data["events"] if e["meta"].get("kind") == "empty_retry"]
    assert [(e["meta"]["outcome"], e["meta"]["attempt"]) for e in events] == [
        ("empty", 0), ("start", 1), ("error", 1), ("start", 2), ("success", 2),
    ]
    assert all(e["type"] == "status" and e["ts"] and e["content"] for e in events)
    assert "upstream-private-marker" not in json.dumps(data)


def test_empty_retry_trace_skipped_when_no_retries(client, h_admin1, app, tmp_path, install_llm, monkeypatch, fake_remote):
    """max_retries=0 时模型首次空回复直接跳过重试，落库文案带「未重试」。"""
    from app.providers.llm import LLMClient

    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, tmp_path)
    monkeypatch.setattr(app.state.settings, "llm_agents_enabled", True)
    original = LLMClient.chat_stream

    def stream(self, *args, **kwargs):
        self.max_retries = 0
        self.backoff_seconds = 0
        return original(self, *args, **kwargs)

    monkeypatch.setattr(LLMClient, "chat_stream", stream)
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json=chat_body(""))

    install_llm(handler)
    out = {}
    _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    assert "error" not in out
    assert out["run"].status == "error"
    assert len(calls) == 1

    data = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    _assert_contract(data)
    assert data["status"] == "error"
    assert "模型返回了空内容" in data["error"]
    events = [e for e in data["events"] if e["meta"].get("kind") == "empty_retry"]
    assert len(events) == 1
    ev = events[0]
    assert ev["type"] == "status"
    assert ev["content"] == "模型首次返回空内容，未重试"
    assert ev["meta"] == {
        "kind": "empty_retry",
        "outcome": "empty",
        "attempt": 0,
        "limit": 0,
        "terminal": "skipped",
    }


def test_empty_retry_trace_exhausted_after_consecutive_empty(client, h_admin1, app, tmp_path, install_llm, monkeypatch, fake_remote):
    """max_retries=1 且连续两次空回复时，最后一次重试落库为「重试次数已耗尽」。"""
    from app.providers.llm import LLMClient

    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, tmp_path)
    monkeypatch.setattr(app.state.settings, "llm_agents_enabled", True)
    original = LLMClient.chat_stream

    def stream(self, *args, **kwargs):
        self.max_retries = 1
        self.backoff_seconds = 0
        return original(self, *args, **kwargs)

    monkeypatch.setattr(LLMClient, "chat_stream", stream)
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json=chat_body(""))

    install_llm(handler)
    out = {}
    _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    assert "error" not in out
    assert out["run"].status == "error"
    assert len(calls) == 2

    data = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    _assert_contract(data)
    assert data["status"] == "error"
    assert "模型返回了空内容" in data["error"]
    events = [e for e in data["events"] if e["meta"].get("kind") == "empty_retry"]
    assert [(e["meta"]["outcome"], e["meta"]["attempt"], e["meta"]["limit"], e["meta"]["terminal"]) for e in events] == [
        ("empty", 0, 1, ""),
        ("start", 1, 1, ""),
        ("empty", 1, 1, "exhausted"),
    ]
    assert [e["content"] for e in events] == [
        "模型首次返回空内容",
        "空内容重试第 1/1 次：开始",
        "空内容重试第 1/1 次：仍为空内容，重试次数已耗尽",
    ]
    assert all(e["type"] == "status" and e["ts"] for e in events)


def test_llm_error_incident_log_keeps_full_context_and_redacts_secret(
    client, h_admin1, app, tmp_path, install_llm, monkeypatch, fake_remote
):
    """执行者 Agent 遇到 HTTP 429 时把完整现场写入独立日志，且不泄露 API Key。"""
    incident_dir = tmp_path / "llm_incidents"
    monkeypatch.setenv("ORBIT_LLM_INCIDENT_DIR", str(incident_dir))
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, tmp_path)
    monkeypatch.setattr(app.state.settings, "llm_agents_enabled", True)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            429,
            json={"error": {"message": "rate limit exceeded", "type": "rate_limit_error"}},
            headers={"x-ratelimit-remaining": "0", "retry-after": "30", "x-request-id": "req-429-test"},
        )

    install_llm(handler)
    out = {}
    _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    assert len(calls) == 1
    assert out["run"].status == "error"
    assert "HTTP 429" in out["run"].error

    files = sorted(incident_dir.glob("incident_*.json"))
    assert len(files) == 1
    # 页面可见的停止原因 / AgentRun 错误文案里带上日志路径，便于直接定位
    assert "现场日志：" in out["run"].error and files[0].name in out["run"].error
    trace_data = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    assert "现场日志：" in trace_data["error"] and files[0].name in trace_data["error"]
    raw = files[0].read_text(encoding="utf-8")
    assert "demo-only" not in raw
    data = json.loads(raw)
    assert data["surface"] == "experiment_workspace_agent"
    assert data["error"]["type"] == "LLMError"
    assert data["error"]["status"] == 429
    assert data["error"]["retryable"] is True
    details = data["error"]["details"]
    assert details["kind"] == "http_error"
    resp = details["response"]
    assert resp["status_code"] == 429
    assert "rate limit exceeded" in resp["body_text"]
    assert resp["headers"].get("retry-after") == "30"
    assert resp["headers"].get("x-request-id") == "req-429-test"
    req = details["request"]
    assert req["url"].endswith("/chat/completions")
    assert req["headers"]["Authorization"] == "Bearer ***"
    assert req["headers"]["Accept"] == "text/event-stream"
    assert any(m.get("role") == "system" for m in req["payload"]["messages"])
    assert data["attempts"] and data["attempts"][0]["attempt"] == 1
    assert data["attempts"][0]["response"]["status_code"] == 429
    ctx = data["context"]
    assert ctx["goal"]["id"] == goal_id
    assert ctx["experiment"]["id"] == exp_id and ctx["experiment"]["serial"] == 1
    assert ctx["agent"]["model"] == "orbit-demo"
    assert ctx["project"]["owner_id"] == 1
    assert isinstance(ctx["messages"], list) and isinstance(ctx["tools"], list)
    assert data["traceback"] and "LLMError" in data["traceback"]
    lines = (incident_dir / "index.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["experiment_id"] == exp_id


def test_empty_content_incident_log_keeps_finish_reason_and_attempts(
    client, h_admin1, app, tmp_path, install_llm, monkeypatch, fake_remote
):
    """模型空回复也写入独立现场日志，保留 finish_reason、请求体、响应与尝试记录。"""
    incident_dir = tmp_path / "llm_incidents_empty"
    monkeypatch.setenv("ORBIT_LLM_INCIDENT_DIR", str(incident_dir))
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, tmp_path)
    monkeypatch.setattr(app.state.settings, "llm_agents_enabled", True)
    install_llm(lambda request: httpx.Response(200, json=chat_body("")))
    out = {}
    _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    assert out["run"].status == "error"
    assert "空内容" in out["run"].error

    files = sorted(incident_dir.glob("incident_*.json"))
    assert len(files) == 1
    data = json.loads(files[0].read_text(encoding="utf-8"))
    assert data["surface"] == "experiment_workspace_agent"
    assert data["error"]["type"] == "EmptyContentError"
    assert data["error"]["retryable"] is True
    details = data["error"]["details"]
    assert details["kind"] == "empty_content"
    assert details["finish_reason"] == "stop"
    assert details["model"] == "mock-model"
    assert details["response_json"]["choices"][0]["message"]["content"] == ""
    assert details["request"]["headers"]["Authorization"] == "Bearer ***"
    assert any(m.get("role") == "system" for m in details["request"]["payload"]["messages"])
    assert data["attempts"] and data["attempts"][0]["kind"] == "empty_content"
    assert "EmptyContentError" in data["traceback"]
    assert data["context"]["goal"]["id"] == goal_id and data["context"]["experiment"]["id"] == exp_id


def test_workspace_agent_loop_guard_blocks_repeated_calls_and_stops(
    client, h_admin1, app, tmp_path, install_llm, monkeypatch, fake_remote
):
    """执行者 Agent 连续重复同一工具调用（仅改 purpose）时应先警告、再阻止，第 5 次中止。"""
    incident_dir = tmp_path / "loop_guard_incidents"
    monkeypatch.setenv("ORBIT_LLM_INCIDENT_DIR", str(incident_dir))
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, tmp_path)
    monkeypatch.setattr(app.state.settings, "llm_agents_enabled", True)
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        n = len(calls)
        return _sse_response(*_sse_tool(
            "run_bash", {"command": "echo hello-loop", "purpose": f"第 {n} 次查看"},
            call_id=f"c{n}",
        ))

    install_llm(handler)
    out = {}
    _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    assert "run" in out, repr(out.get("error"))
    assert out["run"].status == "error"
    assert "工具调用循环" in out["run"].error
    assert "现场日志：" in out["run"].error
    assert len(calls) == 5
    # 第 3、4 次被阻止，第 5 次 stop；只有前两次真正执行工具
    assert sum(1 for c in fake_remote.calls if c[0] == "run") == 2

    trace = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    assert trace["status"] == "error"
    assert "工具调用循环" in trace["error"]
    tool_results = [e for e in trace["events"] if e["type"] == "tool_result"]
    assert len(tool_results) == 4
    assert any("Loop Guard" in str(e.get("output") or "") for e in tool_results)


def test_workspace_agent_stream_repetition_guard_stops_looping_text(
    client, h_admin1, app, tmp_path, install_llm, monkeypatch, fake_remote
):
    """单次响应内正文反复重复同一段落时：先自动重试，重试用尽后按 LoopGuardStop 路径中止会话。"""
    monkeypatch.setenv("ORBIT_LLM_INCIDENT_DIR", str(tmp_path / "stream_loop_incidents"))
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, tmp_path)
    monkeypatch.setattr(app.state.settings, "llm_agents_enabled", True)
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        unit = "Let me check the config file once more. "
        return _sse_response(*_sse_text(unit * 100))

    install_llm(handler)
    out = {}
    _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    assert "run" in out, repr(out.get("error"))
    assert out["run"].status == "error"
    assert "重复" in out["run"].error
    # 默认开启流式重复软失败：首轮命中后自动重试 2 次，三次均命中才最终失败。
    assert len(calls) == 3
    trace = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    assert trace["status"] == "error"
    retry_events = [
        event for event in trace["events"]
        if event["type"] == "status" and (event.get("meta") or {}).get("kind") == "stream_retry"
    ]
    assert len(retry_events) == 2
    assert [event["meta"]["attempt"] for event in retry_events] == [1, 2]

