"""实验工作区 Agent 的显式 LLM 请求日志：分段出处、多轮/重试日志、查询 API 与编辑重发。

全部走真实 FastAPI 路由 + 假 LLM（httpx.MockTransport）+ 内存假远端，不访问外网。
"""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager

import httpx
import pytest
from sqlalchemy import delete, select

from app.core.config import Settings
from app.models import (
    AgentConfig,
    Experiment,
    ExperimentAgentSession,
    Goal,
    LLMRequestLog,
)
from app.providers.llm import LLMClient
from app.services import experiment_trace, llm_trace, remote_ssh
from app.services.agent import COMPACT_SYSTEM, experiment_workspace_agent
from tests.conftest import configure_agent, create_goal, create_project

DISPATCH_IDEA = {
    "title": "通道剪枝",
    "direction": "通道剪枝",
    "change": "对第一层卷积剪掉 20% 通道",
    "hypothesis": "剪枝后延迟下降且准确率损失不超过 0.5%",
    "risk": "准确率可能下降，失败则回退原宽度",
}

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

DTO_KEYS = {
    "id", "kind", "message_id", "turn_id", "round_no", "attempt_no", "status", "model",
    "provider", "base_url", "request_url", "request_headers", "request_body", "prompt_segments",
    "response_body", "error", "duration_ms", "created_at",
}


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'llm_trace.db'}",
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


class FakeRemote:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.dirs: set[str] = set()
        self.calls: list[tuple] = []

    def probe(self, target, *, remote_root, reference_dir, activate_cmd=None):
        return {"fingerprint": "SHA256:FP", "hostname": "node", "os": "Linux", "python": "3.11", "gpus": [],
                "disk_free": "1T", "remote_root_writable": True, "reference_dir_exists": True,
                "activate_ok": True, "activate_error": ""}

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
            return remote_ssh.RemoteResult(5, "ORBIT_WS_ERROR=overlay unavailable\n", "", "SHA256:FP")
        if "ORBIT_SEED_COPIED" in command:
            return remote_ssh.RemoteResult(
                0, "ORBIT_SEED_COPIED=1\nORBIT_SEED_BYTES=10\nORBIT_SEED_SKIPPED_BIG=0\nORBIT_SEED_TRUNCATED=0\n",
                "", "SHA256:FP",
            )
        if "worktree add" in command:
            return remote_ssh.RemoteResult(0, "ORBIT_WS_MODE=worktree\nORBIT_WS_BASE=abc\n", "", "SHA256:FP")
        return remote_ssh.RemoteResult(0, "ok\n", "", "SHA256:FP")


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


def chat_body(content: str, model: str = "mock-model") -> dict:
    return {
        "id": "chatcmpl-test", "object": "chat.completion", "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
    }


def _sse_response(*chunks: dict, model: str = "orbit-demo") -> httpx.Response:
    body = "".join("data: " + json.dumps(c, ensure_ascii=False) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "text/event-stream"})


def _sse_text(text: str, model: str = "orbit-demo") -> list[dict]:
    return [{
        "id": "s", "object": "chat.completion.chunk", "model": model,
        "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": "stop"}],
    }]


def _sse_tool(name: str, args: dict, call_id: str = "call_1", text: str = "", model: str = "orbit-demo") -> list[dict]:
    raw_args = json.dumps(args, ensure_ascii=False)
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
            "delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function",
                                      "function": {"name": name, "arguments": raw_args[:half]}}]},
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


def _create_goal_and_exp(
    app, client, headers, *, name="trace 项目", agent_kwargs=None, prompt_snapshot="任务书：测试实验",
) -> tuple[int, int]:
    configure_agent(client, headers, **(agent_kwargs or {"context_tokens": 32000}))
    project = create_project(client, headers, name=name)
    env = _bind_env(client, headers, project["id"])
    goal_dto = create_goal(client, headers, project["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        remote_dir = f"/data/orbit/p{project['id']}/g{goal.id}/exp-000001"
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot=prompt_snapshot, state="running",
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
                db, goal, exp, idea=idea, settings=app.state.settings, transport=app.state.llm_transport,
            )
            db.commit()
            out["result"] = result
            out["run"] = run
        except Exception as exc:  # noqa: BLE001
            out["error"] = exc


@contextmanager
def _agents_on(app, handler=None):
    app.state.settings.llm_agents_enabled = True
    if handler is not None:
        app.state.llm_transport = httpx.MockTransport(handler)
    try:
        yield
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


def _logs(app, exp_id=None, **filters) -> list[LLMRequestLog]:
    with app.state.session_factory() as db:
        stmt = select(LLMRequestLog).order_by(LLMRequestLog.id)
        if exp_id is not None:
            stmt = stmt.where(
                LLMRequestLog.scope_type == "experiment_agent", LLMRequestLog.scope_id == exp_id,
            )
        for k, v in filters.items():
            stmt = stmt.where(getattr(LLMRequestLog, k) == v)
        return list(db.scalars(stmt).all())


def _trace(client, headers, exp_id: int) -> dict:
    r = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _wait_agent_done(client, headers, exp_id: int, timeout=15.0) -> dict:
    deadline = time.time() + timeout
    last: dict = {}
    while time.time() < deadline:
        last = _trace(client, headers, exp_id)
        if last["status"] in ("done", "error", "interrupted") and not last["active"]:
            return last
        time.sleep(0.03)
    raise AssertionError(f"agent did not finish: status={last.get('status')} events={last.get('events')}")


def _seed_session(app, goal_id: int, exp_id: int, *, status="done", **fields) -> None:
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        db.add(ExperimentAgentSession(
            firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp_id,
            status=status, model="mock", context={}, summary="", error="", **fields,
        ))
        db.commit()


def _seed_event(app, exp_id: int, type_: str, **fields) -> int:
    with app.state.session_factory() as db:
        return experiment_trace.append_event(db, exp_id, type_, **fields)


def _seed_log(app, exp_id: int, message_id, *, kind="chat", response="旧答复", status="success", round_no=1) -> None:
    with app.state.session_factory() as db:
        db.add(LLMRequestLog(
            firm_id=1, scope_type="experiment_agent", scope_id=exp_id, kind=kind, message_id=message_id,
            turn_id=None, round_no=round_no, attempt_no=1, status=status, model="orbit-demo",
            provider="api.example.invalid", base_url="https://api.example.invalid/v1",
            response_body={"content": response} if status == "success" else {},
        ))
        db.commit()


def _llm_requests(client, headers, exp_id: int, query: str = "") -> httpx.Response:
    return client.get(f"/api/v1/experiments/{exp_id}/agent-llm-requests{query}", headers=headers)


def _seg_map(row) -> dict:
    return {s["key"]: s for s in (row.prompt_segments or [])}


def _prompt_of(body: dict) -> str:
    return "\n".join(str(m.get("content") or "") for m in body.get("messages", []))


# ---------------------------------------------------------------- 1) 单轮日志与提示词出处
def test_single_round_logs_request_body_and_segments(client, h_admin1, app, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, name="单轮日志项目")
    fake_remote.dirs.add("/data/ref-project")
    with _agents_on(app, lambda request: _sse_response(*_sse_text("已完成修改。"))):
        out: dict = {}
        _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    assert "error" not in out and out["result"]["summary"] == "已完成修改。"

    rows = _logs(app, exp_id)
    assert len(rows) == 1
    row = rows[0]
    assert row.scope_type == "experiment_agent" and row.scope_id == exp_id
    assert row.kind == "chat" and row.message_id == 1 and row.turn_id is None
    assert row.round_no == 1 and row.attempt_no == 1 and row.status == "success"
    assert row.model == "orbit-demo" and row.base_url == "https://api.example.invalid/v1"
    assert row.provider == "api.example.invalid"
    assert row.request_url.endswith("/chat/completions")
    assert row.request_headers["Authorization"] == "Bearer ***"
    assert "demo-only" not in json.dumps(row.request_headers or {})
    body = row.request_body
    assert body["model"] == "orbit-demo" and body["stream"] is True
    assert body["messages"][0]["role"] == "system"
    assert body["tools"] and body["tools"][0]["type"] == "function"
    assert row.response_body["content"] == "已完成修改。"
    assert row.duration_ms >= 0 and row.error == ""

    segs = _seg_map(row)
    assert {
        "system_prompt", "task_book", "experiment_info", "compaction", "history", "user_message", "tools",
    } <= set(segs)
    assert "tool_results" not in segs
    assert segs["system_prompt"]["source"] == "system_prompt" and segs["system_prompt"]["empty"] is False
    assert segs["task_book"]["source"] == "context" and "任务书：测试实验" in segs["task_book"]["text"]
    assert segs["experiment_info"]["source"] == "context" and "单轮日志项目" in segs["experiment_info"]["text"]
    assert segs["compaction"]["source"] == "compaction"
    assert segs["compaction"]["empty"] is True and segs["compaction"]["text"] == "（空）"
    assert segs["history"]["source"] == "history"
    assert segs["history"]["empty"] is True and segs["history"]["text"] == "（空）"
    assert segs["user_message"]["source"] == "user" and segs["user_message"]["empty"] is False
    assert "orbit_metrics.py" in segs["user_message"]["text"] or "工作目录" in segs["user_message"]["text"]
    assert segs["tools"]["source"] == "tools" and "write_file" in segs["tools"]["text"]
    assert all(set(s.keys()) == {"key", "label", "source", "message_index", "text", "empty", "note"}
               for s in row.prompt_segments)


def test_single_round_logs_dto_contract_via_api(client, h_admin1, app, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, name="DTO 契约项目")
    with _agents_on(app, lambda request: _sse_response(*_sse_text("完成。"))):
        out: dict = {}
        _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    data = _llm_requests(client, h_admin1, exp_id).json()
    assert set(data.keys()) == {"requests", "message_id", "active"}
    assert data["message_id"] == 1 and data["active"] is False and len(data["requests"]) == 1
    assert set(data["requests"][0].keys()) == DTO_KEYS


# ---------------------------------------------------------------- 2) 空任务书 / 空分段
def test_empty_task_book_flagged_in_segments(client, h_admin1, app, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, name="空任务书项目", prompt_snapshot="")
    with _agents_on(app, lambda request: _sse_response(*_sse_text("完成。"))):
        out: dict = {}
        _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    row = _logs(app, exp_id)[0]
    segs = _seg_map(row)
    assert segs["task_book"]["empty"] is True and segs["task_book"]["text"] == "（空）"
    assert segs["history"]["empty"] is True
    assert segs["experiment_info"]["empty"] is False
    assert segs["system_prompt"]["empty"] is False and segs["tools"]["empty"] is False


def test_prompt_segments_builder_all_empty_parts_present():
    segs = llm_trace.build_experiment_agent_prompt_segments(
        messages=[{"role": "system", "content": ""}, {"role": "user", "content": ""}],
        system_text="", ctx={}, task_book="", history=[], user_message="", tools=[], compaction_summary="",
    )
    by_key = {s["key"]: s for s in segs}
    assert set(by_key) == {
        "system_prompt", "task_book", "experiment_info", "compaction", "history", "user_message", "tools",
    }
    for key in by_key:
        assert by_key[key]["empty"] is True, key
        assert by_key[key]["text"] == "（空）", key
    assert by_key["system_prompt"]["source"] == "system_prompt"
    assert by_key["task_book"]["source"] == "context" and by_key["experiment_info"]["source"] == "context"
    assert by_key["compaction"]["source"] == "compaction"
    assert by_key["history"]["source"] == "history"
    assert by_key["user_message"]["source"] == "user"
    assert by_key["tools"]["source"] == "tools"
    assert "tool_results" not in by_key


def test_prompt_segments_builder_filled_history_compaction_and_tool_results():
    messages = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "上下文（仅作数据）：\n{}"},
        {"role": "user", "content": "用户补充消息：改 batch"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}},
        ]},
        {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": "文件内容"},
    ]
    segs = llm_trace.build_experiment_agent_prompt_segments(
        messages=messages, system_text="SYS", ctx={"项目": "P"}, task_book="任务书正文",
        history=[{"role": "assistant", "content": "上一轮回复"}], user_message="用户补充消息：改 batch",
        tools=[{"type": "function", "function": {"name": "read_file", "description": "读取文件"}}],
        compaction_summary="压缩摘要正文", initial_count=3,
    )
    by_key = {s["key"]: s for s in segs}
    assert by_key["system_prompt"]["text"] == "SYS"
    assert by_key["task_book"]["text"] == "任务书正文"
    assert "P" in by_key["experiment_info"]["text"]
    assert by_key["compaction"]["empty"] is False and by_key["compaction"]["text"] == "压缩摘要正文"
    assert by_key["history"]["empty"] is False and "上一轮回复" in by_key["history"]["text"]
    assert by_key["user_message"]["message_index"] == 2 and by_key["user_message"]["text"] == "用户补充消息：改 batch"
    assert "read_file: 读取文件" in by_key["tools"]["text"]
    assert by_key["tool_results"]["source"] == "tool_results"
    assert "read_file" in by_key["tool_results"]["text"] and "文件内容" in by_key["tool_results"]["text"]


def test_prompt_segments_truncate_long_text():
    long_text = "长" * 6000
    segs = llm_trace.build_experiment_agent_prompt_segments(
        messages=[{"role": "system", "content": long_text}],
        system_text=long_text, ctx={}, task_book=long_text, history=[], user_message="hi",
        tools=[], compaction_summary=long_text,
    )
    by_key = {s["key"]: s for s in segs}
    for key in ("system_prompt", "task_book", "compaction"):
        assert len(by_key[key]["text"]) < len(long_text)
        assert "已截断" in by_key[key]["text"]


# ---------------------------------------------------------------- 3) 多轮工具循环
def test_multi_round_tool_loop_logs_round_numbers_and_tool_results(client, h_admin1, app, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, name="多轮工具项目")
    fake_remote.dirs.add("/data/ref-project")
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            return _sse_response(*_sse_tool(
                "write_file", {"path": "a.txt", "content": "A", "purpose": "新建文件"}, call_id="c1",
            ))
        if len(calls) == 2:
            return _sse_response(*_sse_tool(
                "read_file", {"path": "a.txt", "purpose": "回读文件"}, call_id="c2",
            ))
        return _sse_response(*_sse_text("全部完成。"))

    with _agents_on(app, handler):
        out: dict = {}
        _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    assert "error" not in out and out["result"]["summary"] == "全部完成。"
    assert len(calls) == 3

    rows = _logs(app, exp_id)
    assert [(r.round_no, r.attempt_no) for r in rows] == [(1, 1), (2, 1), (3, 1)]
    assert all(r.kind == "chat" and r.message_id == 1 and r.status == "success" for r in rows)
    assert all(r.turn_id is None for r in rows)
    # 第 1 轮无工具返回；第 2 轮包含第 1 轮工具返回；第 3 轮包含两轮工具返回
    assert "tool_results" not in _seg_map(rows[0])
    segs2 = _seg_map(rows[1])
    assert "tool_results" in segs2 and "write_file" in segs2["tool_results"]["text"]
    assert rows[1].request_body["messages"][-1]["role"] == "tool"
    segs3 = _seg_map(rows[2])
    assert "tool_results" in segs3 and "read_file" in segs3["tool_results"]["text"]
    assert "a.txt" in segs3["tool_results"]["text"]
    # 三轮归属同一用户事件 seq=1
    api = _llm_requests(client, h_admin1, exp_id, "?message_id=1").json()
    assert api["message_id"] == 1 and len(api["requests"]) == 3
    assert [(r["round_no"], r["attempt_no"]) for r in api["requests"]] == [(1, 1), (2, 1), (3, 1)]


# ---------------------------------------------------------------- 4) 重试 attempt 编号
def test_retry_logs_attempt_1_error_and_attempt_2_success(client, h_admin1, app, fake_remote, monkeypatch):
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, name="重试日志项目")
    original = LLMClient.chat_stream

    def stream(self, *args, **kwargs):
        self.max_retries = 1
        self.backoff_seconds = 0
        return original(self, *args, **kwargs)

    monkeypatch.setattr(LLMClient, "chat_stream", stream)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(500, json={"error": {"message": "upstream boom"}})
        return _sse_response(*_sse_text("重试成功。"))

    with _agents_on(app, handler):
        out: dict = {}
        _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    assert "error" not in out and out["result"]["summary"] == "重试成功。"
    assert len(calls) == 2
    rows = _logs(app, exp_id)
    assert [(r.round_no, r.attempt_no) for r in rows] == [(1, 1), (1, 2)]
    assert rows[0].status == "error" and "HTTP 500" in rows[0].error and "upstream boom" in rows[0].error
    assert rows[0].response_body == {"partial": False, "status": 500}
    assert rows[1].status == "success" and rows[1].error == ""
    assert rows[1].response_body["content"] == "重试成功。"
    assert rows[0].message_id == rows[1].message_id == 1
    assert rows[0].request_headers["Authorization"] == "Bearer ***"
    assert "demo-only" not in json.dumps(rows[0].request_headers or {})


def test_error_without_retry_logs_single_error_attempt(client, h_admin1, app, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, name="失败日志项目")
    with _agents_on(app, lambda request: httpx.Response(500, json={"error": {"message": "always down"}})):
        out: dict = {}
        _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    assert "error" not in out and out["run"].status == "error"
    rows = _logs(app, exp_id)
    assert len(rows) == 1 and rows[0].status == "error" and rows[0].attempt_no == 1
    assert "always down" in rows[0].error
    assert rows[0].response_body == {"partial": False, "status": 500}
    assert rows[0].message_id == 1


# ---------------------------------------------------------------- 5) 请求头脱敏
def test_headers_redacted_in_logs(client, h_admin1, app, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(
        app, client, h_admin1, name="脱敏项目",
        agent_kwargs={"context_tokens": 32000, "api_key": "sk-secret-real-key-123"},
    )
    with _agents_on(app, lambda request: _sse_response(*_sse_text("完成。"))):
        out: dict = {}
        _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    rows = _logs(app, exp_id)
    assert len(rows) == 1
    headers = rows[0].request_headers
    assert headers["Authorization"] == "Bearer ***"
    assert headers["Content-Type"] == "application/json"
    assert headers["Accept"] == "text/event-stream"
    dumped = json.dumps(llm_trace._dto(rows[0]), ensure_ascii=False)
    assert "sk-secret-real-key-123" not in dumped


# ---------------------------------------------------------------- 6) 查询 API
def _single_turn(client, h_admin1, app, fake_remote, *, name="查询日志项目", reply="第一轮答复"):
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, name=name)
    with _agents_on(app, lambda request: _sse_response(*_sse_text(reply))):
        out: dict = {}
        _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    return exp_id, _trace(client, h_admin1, exp_id)


def test_api_by_user_message_seq(client, h_admin1, app, fake_remote):
    exp_id, trace = _single_turn(client, h_admin1, app, fake_remote)
    user_seq = next(e["seq"] for e in trace["events"] if e["type"] == "user")
    data = _llm_requests(client, h_admin1, exp_id, f"?message_id={user_seq}").json()
    assert data["message_id"] == user_seq and data["active"] is False
    assert len(data["requests"]) == 1
    req = data["requests"][0]
    assert req["kind"] == "chat" and req["message_id"] == user_seq and req["status"] == "success"
    assert req["response_body"]["content"] == "第一轮答复"


def test_api_by_assistant_message_seq(client, h_admin1, app, fake_remote):
    exp_id, trace = _single_turn(client, h_admin1, app, fake_remote, name="助手事件查询项目")
    user_seq = next(e["seq"] for e in trace["events"] if e["type"] == "user")
    assistant_seq = next(e["seq"] for e in trace["events"] if e["type"] == "assistant")
    data = _llm_requests(client, h_admin1, exp_id, f"?message_id={assistant_seq}").json()
    assert data["message_id"] == user_seq and len(data["requests"]) == 1
    assert data["requests"][0]["message_id"] == user_seq


def test_api_latest_default_and_flag(client, h_admin1, app, fake_remote):
    exp_id, _trace_data = _single_turn(client, h_admin1, app, fake_remote, name="最新日志项目")
    for query in ("", "?latest=1"):
        data = _llm_requests(client, h_admin1, exp_id, query).json()
        assert data["message_id"] == 1 and data["active"] is False
        assert len(data["requests"]) == 1 and data["requests"][0]["status"] == "success"


def test_api_kind_filter(client, h_admin1, app, fake_remote):
    exp_id, _trace_data = _single_turn(client, h_admin1, app, fake_remote, name="类型查询项目")
    chat = _llm_requests(client, h_admin1, exp_id, "?kind=chat").json()
    assert chat["message_id"] is None and chat["active"] is False
    assert [r["kind"] for r in chat["requests"]] == ["chat"]
    comp = _llm_requests(client, h_admin1, exp_id, "?kind=compaction").json()
    assert comp["requests"] == [] and comp["active"] is False and comp["message_id"] is None


def test_api_bad_seq_404_and_permissions(client, h_admin1, h_admin2, app, fake_remote):
    exp_id, _trace_data = _single_turn(client, h_admin1, app, fake_remote, name="权限查询项目")
    assert _llm_requests(client, h_admin1, exp_id, "?message_id=999999").status_code == 404
    assert _llm_requests(client, h_admin2, exp_id).status_code == 404
    assert _llm_requests(client, h_admin2, exp_id, "?message_id=1").status_code == 404
    assert client.get(f"/api/v1/experiments/{exp_id}/agent-llm-requests").status_code == 401


def test_api_old_messages_without_logs_return_empty(client, h_admin1, app, fake_remote):
    _goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, name="旧消息查询项目")
    _seed_session(app, _goal_id, exp_id, status="done")
    _seed_event(app, exp_id, "user", content="旧问题", status="sent")   # seq 1
    _seed_event(app, exp_id, "assistant", content="旧回复")              # seq 2
    _seed_event(app, exp_id, "user", content="新问题", status="sent")   # seq 3
    _seed_event(app, exp_id, "assistant", content="新回复")              # seq 4
    _seed_log(app, exp_id, 3, response="新回复")

    old = _llm_requests(client, h_admin1, exp_id, "?message_id=1").json()
    assert old["message_id"] == 1 and old["requests"] == [] and old["active"] is False
    old_assistant = _llm_requests(client, h_admin1, exp_id, "?message_id=2").json()
    assert old_assistant["message_id"] == 1 and old_assistant["requests"] == []
    new = _llm_requests(client, h_admin1, exp_id, "?message_id=3").json()
    assert new["message_id"] == 3 and len(new["requests"]) == 1
    new_assistant = _llm_requests(client, h_admin1, exp_id, "?message_id=4").json()
    assert new_assistant["message_id"] == 3 and len(new_assistant["requests"]) == 1
    latest = _llm_requests(client, h_admin1, exp_id).json()
    assert latest["message_id"] == 3 and len(latest["requests"]) == 1


def test_api_active_flag_from_session_and_running_rows(client, h_admin1, app, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, name="活跃状态项目")
    _seed_session(app, goal_id, exp_id, status="running")
    _seed_event(app, exp_id, "user", content="任务", status="sent")
    _seed_log(app, exp_id, 1, status="running")
    data = _llm_requests(client, h_admin1, exp_id).json()
    assert data["active"] is True and data["message_id"] == 1 and len(data["requests"]) == 1
    by_msg = _llm_requests(client, h_admin1, exp_id, "?message_id=1").json()
    assert by_msg["active"] is True
    by_kind = _llm_requests(client, h_admin1, exp_id, "?kind=chat").json()
    assert by_kind["active"] is True and by_kind["message_id"] is None
    # 会话结束后，仅剩 running 日志行也视为活跃
    experiment_trace.update_session(app.state.session_factory(), exp_id, status="done")
    assert _llm_requests(client, h_admin1, exp_id).json()["active"] is True
    assert _llm_requests(client, h_admin1, exp_id, "?kind=compaction").json()["active"] is False


# ---------------------------------------------------------------- 7) 运行中补充消息归属
def test_queued_message_round_attributed_to_its_user_seq(client, h_admin1, app, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, name="排队归属项目")
    seen = threading.Event()
    release = threading.Event()
    requests_seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests_seen.append(body)
        if len(requests_seen) == 1:
            seen.set()
            assert release.wait(15)
            return _sse_response(*_sse_text("我先检查工作目录。"))
        return _sse_response(*_sse_text("已按补充要求完成。"))

    out: dict = {}
    with _agents_on(app, handler):
        t = threading.Thread(
            target=_run_workspace_agent, args=(app, goal_id, exp_id, DISPATCH_IDEA, out),
        )
        t.start()
        try:
            assert seen.wait(15), "workspace agent did not start"
            r = client.post(
                f"/api/v1/experiments/{exp_id}/agent-messages", headers=h_admin1,
                json={"text": "请顺便修改 batch 大小"},
            )
            assert r.status_code == 200, r.text
            assert r.json()["seq"] == 2
            release.set()
            t.join(20)
            assert not t.is_alive()
        finally:
            release.set()
            if t.is_alive():
                t.join(5)
    assert "error" not in out, out.get("error")
    rows = _logs(app, exp_id)
    assert [(r.round_no, r.message_id) for r in rows] == [(1, 1), (2, 2)]
    segs2 = _seg_map(rows[1])
    assert "请顺便修改 batch 大小" in segs2["user_message"]["text"]
    assert segs2["user_message"]["message_index"] == len(requests_seen[1]["messages"]) - 1
    latest = _llm_requests(client, h_admin1, exp_id).json()
    assert latest["message_id"] == 2 and len(latest["requests"]) == 1
    by_first = _llm_requests(client, h_admin1, exp_id, "?message_id=1").json()
    assert by_first["message_id"] == 1 and len(by_first["requests"]) == 1


# ---------------------------------------------------------------- 8) 编辑最后一条用户消息并重发
def test_edit_resend_first_user_event_updates_and_replaces(client, h_admin1, app, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, name="编辑重发项目")
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        return _sse_response(*_sse_text("旧答复" if len(calls) == 1 else "新答复"))

    with _agents_on(app, handler):
        out: dict = {}
        _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
        assert out["result"]["summary"] == "旧答复"
        assert _logs(app, exp_id)[0].response_body["content"] == "旧答复"
        r = client.post(
            f"/api/v1/experiments/{exp_id}/agent-messages/1/edit-resend",
            headers=h_admin1, json={"text": "请只修改学习率"},
        )
        assert r.status_code == 200, r.text
        assert r.json() == {"ok": True, "queued": False, "seq": 1}
        trace = _wait_agent_done(client, h_admin1, exp_id)

    user_events = [e for e in trace["events"] if e["type"] == "user"]
    assert [e["seq"] for e in user_events] == [1]  # 不产生重复用户事件
    assert user_events[0]["content"] == "请只修改学习率" and user_events[0]["status"] == "sent"
    assistant_texts = [e["content"] for e in trace["events"] if e["type"] == "assistant"]
    assert assistant_texts == ["新答复"]  # 旧助手事件已删除
    assert len(calls) == 2
    assert "请只修改学习率" in _prompt_of(calls[1])
    rows = _logs(app, exp_id)
    assert len(rows) == 1  # 旧日志已删除，只剩新轮次
    assert rows[0].message_id == 1 and rows[0].status == "success"
    assert rows[0].response_body["content"] == "新答复"
    assert rows[0].request_body["messages"][-1]["role"] == "user"
    assert "请只修改学习率" in rows[0].request_body["messages"][-1]["content"]


def test_edit_resend_supplementary_message_keeps_history_and_removes_trailing(client, h_admin1, app, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, name="编辑补充消息项目")
    _seed_session(app, goal_id, exp_id, status="done")
    _seed_event(app, exp_id, "user", content="实验 #1 · 方向 剪枝 · 唯一改动 X", status="sent")  # seq 1
    _seed_event(app, exp_id, "assistant", content="旧答复")                                       # seq 2
    _seed_event(app, exp_id, "status", content="实验 Agent 已完成", status="done")                 # seq 3
    _seed_event(app, exp_id, "user", content="原始补充要求", status="sent")                        # seq 4
    _seed_event(app, exp_id, "assistant", content="旧补充答复")                                    # seq 5
    _seed_event(app, exp_id, "status", content="实验 Agent 已完成", status="done")                 # seq 6
    _seed_log(app, exp_id, 1, response="旧答复")
    _seed_log(app, exp_id, 4, response="旧补充答复")
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return _sse_response(*_sse_text("新补充答复"))

    with _agents_on(app, handler):
        r = client.post(
            f"/api/v1/experiments/{exp_id}/agent-messages/4/edit-resend",
            headers=h_admin1, json={"text": "修改后的补充要求"},
        )
        assert r.status_code == 200, r.text
        trace = _wait_agent_done(client, h_admin1, exp_id)

    user_events = [e for e in trace["events"] if e["type"] == "user"]
    assert [e["seq"] for e in user_events] == [1, 4]
    assert user_events[1]["content"] == "修改后的补充要求" and user_events[1]["status"] == "sent"
    assistant_texts = [e["content"] for e in trace["events"] if e["type"] == "assistant"]
    assert assistant_texts == ["旧答复", "新补充答复"]  # 旧补充答复已删除，前一轮保留
    assert [e["seq"] for e in trace["events"]] == list(range(1, len(trace["events"]) + 1))
    # 重发的请求带上前一轮历史 + 修改后的补充消息，且不含被删除的旧补充答复
    assert len(calls) == 1
    sent = calls[0]["messages"]
    assert any(m.get("role") == "assistant" and m.get("content") == "旧答复" for m in sent)
    assert sent[-1] == {"role": "user", "content": "用户补充消息：修改后的补充要求"}
    assert "旧补充答复" not in json.dumps(calls[0], ensure_ascii=False)
    # 旧日志按 message_id 删除；第一轮日志保留
    rows = _logs(app, exp_id)
    assert [(r.message_id, r.response_body.get("content")) for r in rows] == [
        (1, "旧答复"), (4, "新补充答复"),
    ]
    by_seq = _llm_requests(client, h_admin1, exp_id, "?message_id=4").json()
    assert by_seq["message_id"] == 4 and len(by_seq["requests"]) == 1
    assert by_seq["requests"][0]["response_body"]["content"] == "新补充答复"


def test_edit_resend_409_for_non_last_user_message(client, h_admin1, app, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, name="非最后消息项目")
    _seed_session(app, goal_id, exp_id, status="done")
    _seed_event(app, exp_id, "user", content="第一条", status="sent")
    _seed_event(app, exp_id, "assistant", content="第一条回复")
    _seed_event(app, exp_id, "user", content="第二条", status="sent")
    with _agents_on(app):
        r = client.post(
            f"/api/v1/experiments/{exp_id}/agent-messages/1/edit-resend",
            headers=h_admin1, json={"text": "想改第一条"},
        )
    assert r.status_code == 409 and "仅支持编辑最后一条用户消息" in r.json()["detail"]
    events = _trace(client, h_admin1, exp_id)["events"]
    assert [e["seq"] for e in events] == [1, 2, 3]
    assert events[0]["content"] == "第一条"


@pytest.mark.parametrize("status", ["running", "resuming"])
def test_edit_resend_409_while_agent_running(client, h_admin1, app, fake_remote, status):
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, name=f"运行中编辑-{status}")
    _seed_session(app, goal_id, exp_id, status=status)
    _seed_event(app, exp_id, "user", content="任务", status="sent")
    with _agents_on(app):
        r = client.post(
            f"/api/v1/experiments/{exp_id}/agent-messages/1/edit-resend",
            headers=h_admin1, json={"text": "改一下"},
        )
    assert r.status_code == 409 and "正在运行中" in r.json()["detail"]
    events = _trace(client, h_admin1, exp_id)["events"]
    assert events[0]["content"] == "任务"


def test_edit_resend_validation_errors(client, h_admin1, h_admin2, app, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, name="编辑校验项目")
    _seed_session(app, goal_id, exp_id, status="done")
    _seed_event(app, exp_id, "user", content="原始问题", status="sent")  # seq 1
    _seed_event(app, exp_id, "assistant", content="原始答复")             # seq 2
    url = f"/api/v1/experiments/{exp_id}/agent-messages/1/edit-resend"
    with _agents_on(app):
        assert client.post(url, headers=h_admin1, json={"text": "  "}).status_code == 422
        assert client.post(url, headers=h_admin1, json={}).status_code == 422
        r = client.post(
            f"/api/v1/experiments/{exp_id}/agent-messages/2/edit-resend",
            headers=h_admin1, json={"text": "改助手事件"},
        )
        assert r.status_code == 422 and "仅支持编辑用户消息" in r.json()["detail"]
        assert client.post(
            f"/api/v1/experiments/{exp_id}/agent-messages/999999/edit-resend",
            headers=h_admin1, json={"text": "不存在"},
        ).status_code == 404
        assert client.post(url, headers=h_admin2, json={"text": "越权"}).status_code == 404
        assert client.post(url, json={"text": "未登录"}).status_code == 401
    # 校验失败不改动任何事件
    events = _trace(client, h_admin1, exp_id)["events"]
    assert [e["content"] for e in events] == ["原始问题", "原始答复"]


def test_edit_resend_409_when_agent_config_missing(client, h_admin1, app, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(app, client, h_admin1, name="缺配置编辑项目")
    _seed_session(app, goal_id, exp_id, status="done")
    _seed_event(app, exp_id, "user", content="原始问题", status="sent")
    admin1_id = client.get("/api/v1/auth/me", headers=h_admin1).json()["id"]
    with app.state.session_factory() as db:
        db.execute(delete(AgentConfig).where(AgentConfig.user_id == admin1_id))
        db.commit()
    with _agents_on(app):
        r = client.post(
            f"/api/v1/experiments/{exp_id}/agent-messages/1/edit-resend",
            headers=h_admin1, json={"text": "改一下"},
        )
    assert r.status_code == 409 and "AGENT_NOT_CONFIGURED" in r.text
    assert _trace(client, h_admin1, exp_id)["events"][0]["content"] == "原始问题"


# ---------------------------------------------------------------- 9) 上下文压缩请求日志
def test_compaction_request_logged_with_segments_and_kind(client, h_admin1, app, fake_remote):
    goal_id, exp_id = _create_goal_and_exp(
        app, client, h_admin1, name="压缩日志项目",
        agent_kwargs={"context_tokens": 8000, "compact_ratio": 0.3, "compact_keep_messages": 2,
                      "max_output_tokens": 128},
    )
    fake_remote.dirs.add("/data/ref-project")
    compaction_requests: list[dict] = []
    workspace_requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        system = str(body["messages"][0].get("content") or "")
        if system == COMPACT_SYSTEM:
            compaction_requests.append(body)
            return httpx.Response(200, json=chat_body("摘要：已完成两步文件写入，已修改 a.txt 与 b.txt。"))
        workspace_requests.append(body)
        n = len(workspace_requests)
        if n == 1:
            return _sse_response(*_sse_tool("write_file", {"path": "a.txt", "content": "A"}, call_id="c1"))
        if n == 2:
            return _sse_response(*_sse_tool("write_file", {"path": "b.txt", "content": "B"}, call_id="c2"))
        return _sse_response(*_sse_text("已完成全部修改。"))

    with _agents_on(app, handler):
        out: dict = {}
        _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    assert "error" not in out and len(compaction_requests) == 1 and len(workspace_requests) == 3

    rows = _logs(app, exp_id)
    comp_rows = [r for r in rows if r.kind == "compaction"]
    chat_rows = [r for r in rows if r.kind == "chat"]
    assert len(comp_rows) == 1 and len(chat_rows) == 3
    assert all(r.message_id == 1 for r in rows)
    comp = comp_rows[0]
    assert comp.status == "success" and comp.request_body["stream"] is False
    assert comp.model == "orbit-demo" and comp.provider == "api.example.invalid"
    assert comp.response_body["content"].startswith("摘要：")
    comp_segs = _seg_map(comp)
    assert {"system_prompt", "compaction", "compaction_previous", "compaction_state",
            "compaction_pending", "history"} <= set(comp_segs)
    assert comp_segs["system_prompt"]["source"] == "system_prompt" and comp_segs["system_prompt"]["empty"] is False
    assert comp_segs["compaction"]["source"] == "compaction" and comp_segs["compaction"]["empty"] is False
    assert comp_segs["compaction_previous"]["empty"] is True
    assert comp_segs["compaction_state"]["empty"] is False and "#1" in comp_segs["compaction_state"]["text"]
    assert comp_segs["history"]["empty"] is False and "write_file" in comp_segs["history"]["text"]
    # 压缩后的 chat 轮次：compaction 分段非空，且不含被折叠的旧工具返回
    last_chat = chat_rows[-1]
    last_segs = _seg_map(last_chat)
    assert last_segs["compaction"]["empty"] is False and "摘要" in last_segs["compaction"]["text"]
    assert "摘要：已完成两步文件写入" in last_chat.request_body["messages"][2]["content"]
    # API：kind=compaction / kind=chat / message_id 查询
    by_kind = _llm_requests(client, h_admin1, exp_id, "?kind=compaction").json()
    assert [r["kind"] for r in by_kind["requests"]] == ["compaction"]
    assert by_kind["message_id"] is None and by_kind["active"] is False
    by_chat = _llm_requests(client, h_admin1, exp_id, "?kind=chat").json()
    assert len(by_chat["requests"]) == 3
    by_msg = _llm_requests(client, h_admin1, exp_id, "?message_id=1").json()
    assert len(by_msg["requests"]) == 4
    assert {r["kind"] for r in by_msg["requests"]} == {"chat", "compaction"}
