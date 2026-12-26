"""执行者 Agent 插队（steer）测试：用户新消息立即中止当前生成 / 工具轮并开新一轮。

覆盖：
- 纯 experiment_trace 级：request_steer / steer_requested / clear_steer_signal；steer_message 在会话未运行时
  409、运行中写入 queued 用户事件并置插队标记；插队排队消息仍可撤回、注入后撤回 409；
- API 级：POST /experiments/{id}/agent-messages/steer 未登录 401、跨 firm 404、空文本 422、会话未运行 409、
  运行中 200（返回 steered / seq 且事件为 queued 用户消息）；
- Agent 循环级（打桩 LLMClient.chat_stream + 内存假远端）：
  * 流式生成中途插队 → 部分正文保留为 assistant 事件（partial=False, meta.steered=True）、不再输出剩余分片、
    立刻发起第二轮且 messages 带新用户消息、会话正常 done（不是 stopped / decision 不是 abort）、
    用户消息 queued → sent、事件流有 status meta.kind=steered；
  * 对照：普通 post_message 不打断流式生成（只有一次完整流式输出）；
  * 工具轮中插队（两个工具调用，执行第一个时插队）→ 第二个工具不执行并补「未执行」tool 占位结果，
    下一轮 messages 合法（无悬空 tool_call）且带新消息；
  * 插队在本轮结束（模型已输出 done / 工具调用）前后到达 → 不执行任何工具，补全全部 tool 占位结果后开新一轮；
  * stop 优先：同时请求停止与插队 → 会话 stopped（不是继续）；
  * 运行前残留的插队标记不影响新运行。
"""

from __future__ import annotations

import json
import threading
import time

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models import CoordinatorNotice, Experiment, ExperimentAgentEvent, ExperimentAgentSession, Goal
from app.providers.llm import LLMClient
from app.services import experiment_trace, remote_ssh
from app.services.agent import experiment_workspace_agent
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_experiment_agent_trace import DISPATCH_IDEA

ENV_PAYLOAD = {
    "name": "steer 训练机",
    "host": "10.0.0.9",
    "port": 22,
    "username": "trainer",
    "auth_type": "password",
    "password": "s3cret-pw",
    "remote_root": "/data/orbit",
    "reference_dir": "/data/ref-project",
}


class FakeRemote:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.dirs: set[str] = set()
        self.calls: list[tuple] = []

    def probe(self, target, *, remote_root, reference_dir, activate_cmd=None):
        return {
            "fingerprint": "SHA256:FP", "hostname": "node", "os": "Linux", "python": "3.11", "gpus": [],
            "disk_free": "1T", "remote_root_writable": True, "reference_dir_exists": True,
            "activate_ok": True, "activate_error": "",
        }

    def listdir(self, target, path):
        self.calls.append(("listdir", path))
        prefix = path.rstrip("/") + "/"
        names: dict[str, bool] = {}
        for p in list(self.files) + list(self.dirs):
            if p.startswith(prefix):
                rest = p[len(prefix):]
                if "/" in rest:
                    names[rest.split("/")[0]] = True
                else:
                    names[rest] = p in self.dirs
        if not names and path not in self.dirs and path != "/data/ref-project":
            raise remote_ssh.RemoteError(f"远端目录不存在：{path}")
        return [
            {"name": n, "is_dir": d, "size": 0 if d else len(self.files.get(prefix + n, b""))}
            for n, d in names.items()
        ]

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
        return remote_ssh.RemoteResult(0, "ok\n", "", "SHA256:FP")


@pytest.fixture
def fake_remote(monkeypatch):
    fake = FakeRemote()
    for name in ("probe", "listdir", "stat", "read_file", "write_file", "run"):
        monkeypatch.setattr(remote_ssh, name, getattr(fake, name))
    return fake


@pytest.fixture
def agent_enabled(app):
    """返回启用函数：在项目 / 目标建好后再打开 Agent 开关（建档对话在关闭状态下走模板，不调 LLM）。"""

    def enable():
        # 兜底：任何意外的真实 LLM 请求立刻失败，不访问外网
        app.state.llm_transport = httpx.MockTransport(
            lambda request: httpx.Response(599, text="unexpected LLM call")
        )
        app.state.settings.llm_agents_enabled = True

    yield enable
    app.state.settings.llm_agents_enabled = False
    app.state.llm_transport = None


# ---------------------------------------------------------------- 辅助
def _create_exp(app, client, headers, *, name="插队项目", session_status="running", remote=True) -> tuple[int, int, str]:
    """建项目 / 目标（可选绑定运行环境）/ 直接插入一个实验行，返回 (goal_id, exp_id, remote_dir)。"""
    configure_agent(client, headers, context_tokens=32000)
    project = create_project(client, headers, name=name)
    env_id = None
    if remote:
        r = client.post("/api/v1/training-envs", headers=headers, json=dict(ENV_PAYLOAD, name=f"{name}-env"))
        assert r.status_code == 200, r.text
        env_id = r.json()["id"]
        r = client.put(f"/api/v1/projects/{project['id']}/training-env", headers=headers, json={"env_id": env_id})
        assert r.status_code == 200, r.text
    goal_dto = create_goal(client, headers, project["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        remote_dir = f"/data/orbit/p{project['id']}/g{goal_dto['id']}/exp-000001" if remote else ""
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书：测试实验", state="running",
            env_id=env_id, remote_dir=remote_dir or None, workspace=remote_dir or None,
        )
        goal.state = "研究中"
        db.add(exp)
        db.commit()
        exp_id = exp.id
        if session_status is not None:
            db.add(ExperimentAgentSession(
                firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp_id,
                status=session_status, model="mock", context={}, summary="", error="",
            ))
            db.commit()
        return goal.id, exp_id, remote_dir


def _events(app, exp_id: int) -> list[ExperimentAgentEvent]:
    with app.state.session_factory() as db:
        return list(db.scalars(
            select(ExperimentAgentEvent)
            .where(ExperimentAgentEvent.experiment_id == exp_id)
            .order_by(ExperimentAgentEvent.seq)
        ))


def _session(app, exp_id: int) -> ExperimentAgentSession | None:
    with app.state.session_factory() as db:
        return db.scalar(select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp_id))


def _done(content: str, reasoning: str = "", tool_calls=None) -> tuple[str, dict]:
    return ("done", {
        "content": content, "reasoning": reasoning, "tool_calls": tool_calls or [],
        "model": "fake", "finish_reason": "tool_calls" if tool_calls else "stop",
    })


def _tc(call_id: str, name: str, args: dict) -> dict:
    return {"id": call_id, "name": name, "arguments": json.dumps(args, ensure_ascii=False)}


def _fake_stream(monkeypatch, factory):
    """把 LLMClient.chat_stream 替换成 factory(call_index, messages) 返回 (kind, payload) 生成器的生成器。"""
    lock = threading.Lock()
    counter = {"n": 0}

    def stream(self, messages, *, tools=None, temperature=0.4, max_tokens=1200, on_empty_retry=None, observer=None):
        with lock:
            idx = counter["n"]
            counter["n"] += 1
        return factory(idx, messages)

    monkeypatch.setattr(LLMClient, "chat_stream", stream)
    return counter


def _status_kind(events: list[ExperimentAgentEvent], kind: str) -> list[ExperimentAgentEvent]:
    return [
        e for e in events
        if e.type == "status" and ((e.data or {}).get("meta") or {}).get("kind") == kind
    ]


def _run_agent_in_thread(app, exp_id: int):
    box: dict = {}

    def runner():
        try:
            with app.state.session_factory() as db:
                goal = db.get(Goal, db.get(Experiment, exp_id).goal_id)
                exp = db.get(Experiment, exp_id)
                box["out"] = experiment_workspace_agent(
                    db, goal, exp, idea=DISPATCH_IDEA, settings=app.state.settings, transport=None,
                )
                db.commit()
        except Exception as exc:  # noqa: BLE001
            box["err"] = exc

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    return thread, box


def _valid_tool_sequence(msgs: list[dict]) -> None:
    """断言 messages 里每个 assistant.tool_calls 后都紧跟对应顺序的 tool 结果（无悬空 / 无孤立 tool）。"""
    i = 0
    while i < len(msgs):
        m = msgs[i]
        if m.get("role") == "assistant" and m.get("tool_calls"):
            ids = [tc["id"] for tc in m["tool_calls"]]
            following: list[str] = []
            j = i + 1
            while j < len(msgs) and msgs[j].get("role") == "tool":
                following.append(msgs[j]["tool_call_id"])
                j += 1
            assert following == ids, f"tool 结果与 tool_calls 不匹配：{following} vs {ids}"
            i = j
            continue
        assert m.get("role") != "tool", f"出现孤立 tool 消息：{m}"
        i += 1


def _wait_until(pred, timeout=8.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return False


def _has_user(msgs: list[dict], text: str) -> bool:
    return any(m.get("role") == "user" and str(m.get("content") or "") == text for m in msgs)


# ================================================================ 1) experiment_trace 级
def test_steer_signal_set_check_clear_and_independent_of_stop():
    exp_id = 987654
    experiment_trace.clear_steer_signal(exp_id)
    experiment_trace.clear_stop_signal(exp_id)
    assert experiment_trace.steer_requested(exp_id) is False
    experiment_trace.request_steer(exp_id)
    assert experiment_trace.steer_requested(exp_id) is True
    # 插队标记与停止标记互不影响
    assert experiment_trace.stop_requested(exp_id) is False
    assert experiment_trace.stop_info(exp_id) == {}
    # 其他实验不受影响
    assert experiment_trace.steer_requested(exp_id + 1) is False
    experiment_trace.clear_steer_signal(exp_id)
    assert experiment_trace.steer_requested(exp_id) is False
    # 清除不存在的实验也不报错
    experiment_trace.clear_steer_signal(exp_id + 2)


@pytest.mark.parametrize("session_status", ["done", "error", "interrupted", None])
def test_steer_message_returns_409_when_session_not_running(app, client, h_admin1, session_status):
    _goal_id, exp_id, _ = _create_exp(
        app, client, h_admin1, name=f"插队未运行-{session_status}", session_status=session_status, remote=False,
    )
    experiment_trace.clear_steer_signal(exp_id)
    with app.state.session_factory() as db, pytest.raises(HTTPException) as ei:
        experiment_trace.steer_message(db, exp_id, "插队消息")
    assert ei.value.status_code == 409
    assert ei.value.detail == "执行者 Agent 当前未在运行，无法插队发送"
    # 不写事件、不置插队标记
    assert _events(app, exp_id) == []
    assert experiment_trace.steer_requested(exp_id) is False


@pytest.mark.parametrize("session_status", ["running", "resuming"])
def test_steer_message_queues_user_event_and_sets_steer_flag(app, client, h_admin1, session_status):
    _goal_id, exp_id, _ = _create_exp(
        app, client, h_admin1, name=f"插队运行-{session_status}", session_status=session_status, remote=False,
    )
    experiment_trace.clear_steer_signal(exp_id)
    with app.state.session_factory() as db:
        res = experiment_trace.steer_message(db, exp_id, "改用小学习率")
    assert res == {"ok": True, "steered": True, "queued": True, "seq": 1}
    assert experiment_trace.steer_requested(exp_id) is True
    # 只是内存标记：不落 stop_request 等持久化停止事件
    events = _events(app, exp_id)
    assert len(events) == 1
    ev = events[0]
    assert ev.type == "user" and ev.seq == 1
    data = dict(ev.data or {})
    assert data["status"] == "queued" and data["content"] == "改用小学习率"
    assert experiment_trace.stop_requested(exp_id) is False
    assert experiment_trace.steer_requested(exp_id + 1) is False
    experiment_trace.clear_steer_signal(exp_id)


def test_steer_queued_message_can_be_cancelled_and_after_claim_409(app, client, h_admin1):
    _goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="插队撤回", remote=False)
    experiment_trace.clear_steer_signal(exp_id)
    with app.state.session_factory() as db:
        res = experiment_trace.steer_message(db, exp_id, "先撤回这条")
    seq = res["seq"]
    r = client.post(f"/api/v1/experiments/{exp_id}/agent-messages/{seq}/cancel", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "seq": seq, "status": "cancelled"}
    with app.state.session_factory() as db:
        # 被撤回的插队消息不会被领取
        assert experiment_trace.claim_queued_messages(db, exp_id) == []
        res2 = experiment_trace.steer_message(db, exp_id, "再插队一条")
    assert res2["seq"] == seq + 1
    with app.state.session_factory() as db:
        assert experiment_trace.claim_queued_messages(db, exp_id) == [(seq + 1, "再插队一条")]
    # 已注入（sent）后不可撤回 → 409
    r = client.post(f"/api/v1/experiments/{exp_id}/agent-messages/{seq + 1}/cancel", headers=h_admin1)
    assert r.status_code == 409 and "sent" in r.json()["detail"]
    experiment_trace.clear_steer_signal(exp_id)


# ================================================================ 2) API 级
def test_steer_route_requires_login_and_owner(client, h_admin1, h_admin2, app):
    _goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="插队权限", remote=False)
    url = f"/api/v1/experiments/{exp_id}/agent-messages/steer"
    # 未登录 → 401
    assert client.post(url, json={"text": "插队"}).status_code == 401
    # 其他 firm → 404（不泄露实验是否存在）
    r = client.post(url, headers=h_admin2, json={"text": "插队"})
    assert r.status_code == 404
    # 不存在的实验 → 404
    assert client.post(
        "/api/v1/experiments/999999/agent-messages/steer", headers=h_admin1, json={"text": "插队"},
    ).status_code == 404
    # 均未写入事件、未置插队标记
    assert _events(app, exp_id) == []
    assert experiment_trace.steer_requested(exp_id) is False


def test_steer_route_validation_and_inactive_session(client, h_admin1, app):
    _goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="插队校验", session_status="done", remote=False)
    url = f"/api/v1/experiments/{exp_id}/agent-messages/steer"
    # 空文本（含纯空白）→ 422
    for payload in ({"text": ""}, {"text": "   "}, {}):
        r = client.post(url, headers=h_admin1, json=payload)
        assert r.status_code == 422, r.text
        assert r.json()["detail"] == "消息不能为空"
    # 会话未运行 → 409
    r = client.post(url, headers=h_admin1, json={"text": "插队消息"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "执行者 Agent 当前未在运行，无法插队发送"
    assert _events(app, exp_id) == []


def test_steer_route_while_running_returns_seq_and_queued_event(client, h_admin1, app):
    _goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="插队接口", remote=False)
    experiment_trace.clear_steer_signal(exp_id)
    url = f"/api/v1/experiments/{exp_id}/agent-messages/steer"
    r = client.post(url, headers=h_admin1, json={"text": "  改用 cosine 学习率  "})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == {"ok": True, "steered": True, "queued": True, "seq": 1}
    assert experiment_trace.steer_requested(exp_id) is True
    trace = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    ev = next(e for e in trace["events"] if e["seq"] == body["seq"])
    assert ev["type"] == "user" and ev["status"] == "queued" and ev["content"] == "改用 cosine 学习率"
    experiment_trace.clear_steer_signal(exp_id)


# ================================================================ 3) Agent 循环级：流式生成中途插队
def test_steer_mid_stream_aborts_generation_and_starts_new_round(
    client, h_admin1, app, monkeypatch, fake_remote, agent_enabled,
):
    goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="插队流式中途")
    agent_enabled()
    fake_remote.dirs.add("/data/ref-project")
    seen: list[list[dict]] = []
    first_chunk_seen = threading.Event()
    release_first = threading.Event()

    def factory(idx, messages):
        seen.append([dict(m) for m in messages])
        if idx == 0:
            def first():
                yield "text", "第一轮开头"
                first_chunk_seen.set()
                assert release_first.wait(8), "test did not release first stream"
                # 若未被插队打断，会继续输出并正常结束
                yield "text", "第一轮剩余内容应当被丢弃"
                yield _done("第一轮开头第一轮剩余内容应当被丢弃")
            return first()

        def second():
            yield "text", "已按新消息处理"
            yield _done("已按新消息处理")
        return second()

    _fake_stream(monkeypatch, factory)
    thread, box = _run_agent_in_thread(app, exp_id)
    try:
        assert first_chunk_seen.wait(8), "agent did not start streaming"
        r = client.post(
            f"/api/v1/experiments/{exp_id}/agent-messages/steer", headers=h_admin1, json={"text": "换成 cosine"},
        )
        assert r.status_code == 200 and r.json()["steered"] is True
        steer_seq = r.json()["seq"]
        # 释放第一轮流式（模拟上游继续吐字）：循环应在下一片之前就因插队中断，不等第一轮自然结束
        release_first.set()
        thread.join(15)
        assert not thread.is_alive(), "agent loop did not finish after steer"
    finally:
        release_first.set()
    assert "err" not in box, box.get("err")
    result, run = box["out"]
    # 正常结束（不是 stopped / abort）
    assert result is not None and not result.get("stopped") and result.get("decision") != "abort"
    assert run is not None and run.status == "ok"
    assert result["summary"] == "已按新消息处理"
    assert result["rounds"] == 2
    # 自动发起第二轮，首次请求不带新消息；第二轮请求带新用户消息
    assert len(seen) == 2
    assert not _has_user(seen[0], "用户补充消息：换成 cosine")
    assert _has_user(seen[1], "用户补充消息：换成 cosine")

    events = _events(app, exp_id)
    # 第一轮的 assistant 事件保留部分正文（未输出「应当被丢弃」的剩余内容），meta 标记 steered
    assistants = [e for e in events if e.type == "assistant"]
    assert len(assistants) == 2
    first_assistant = dict(assistants[0].data or {})
    assert first_assistant["content"] == "第一轮开头"
    assert first_assistant.get("partial") is False
    assert (first_assistant.get("meta") or {}).get("steered") is True
    assert not any("应当被丢弃" in json.dumps(e.data or {}, ensure_ascii=False) for e in events)
    second_assistant = dict(assistants[1].data or {})
    assert second_assistant["content"] == "已按新消息处理"
    assert not (second_assistant.get("meta") or {}).get("steered")
    # 插队用户事件 queued → sent
    user_ev = next(e for e in events if e.type == "user" and (e.data or {}).get("content") == "换成 cosine")
    assert user_ev.seq == steer_seq and user_ev.data["status"] == "sent"
    # 事件时间线里有 status meta.kind=steered 提示
    steered_status = _status_kind(events, "steered")
    assert len(steered_status) == 1
    assert steered_status[0].data["content"] == "用户新消息打断当前生成，开始新一轮"
    assert steered_status[0].data["meta"]["round"] == 1
    # 没有 stopped 事件
    assert _status_kind(events, "stopped") == []
    # 会话正常 done；插队标记已清除
    row = _session(app, exp_id)
    assert row is not None and row.status == "done" and row.error == ""
    assert experiment_trace.steer_requested(exp_id) is False
    assert experiment_trace.stop_requested(exp_id) is False


# ================================================================ 4) 对照：普通排队消息不打断流式生成
def test_plain_post_message_does_not_interrupt_stream(
    client, h_admin1, app, monkeypatch, fake_remote, agent_enabled,
):
    goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="普通排队不打断")
    agent_enabled()
    fake_remote.dirs.add("/data/ref-project")
    seen: list[list[dict]] = []
    first_chunk_seen = threading.Event()
    release_first = threading.Event()

    def factory(idx, messages):
        seen.append([dict(m) for m in messages])
        if idx == 0:
            def first():
                yield "text", "第一段"
                first_chunk_seen.set()
                assert release_first.wait(8), "test did not release first stream"
                yield "text", "第二段"
                yield _done("第一段第二段")
            return first()

        def second():
            yield "text", "已处理补充消息"
            yield _done("已处理补充消息")
        return second()

    _fake_stream(monkeypatch, factory)
    thread, box = _run_agent_in_thread(app, exp_id)
    try:
        assert first_chunk_seen.wait(8), "agent did not start streaming"
        r = client.post(f"/api/v1/experiments/{exp_id}/agent-messages", headers=h_admin1, json={"text": "普通排队"})
        assert r.status_code == 200 and r.json().get("queued") is True and not r.json().get("steered")
        assert experiment_trace.steer_requested(exp_id) is False
        release_first.set()
        thread.join(15)
        assert not thread.is_alive()
    finally:
        release_first.set()
    assert "err" not in box, box.get("err")
    result, run = box["out"]
    assert run is not None and run.status == "ok"
    assert result["rounds"] == 2
    events = _events(app, exp_id)
    assistants = [dict(e.data or {}) for e in events if e.type == "assistant"]
    # 第一轮完整输出（未被截断），没有 steered 标记
    assert assistants[0]["content"] == "第一段第二段"
    assert not (assistants[0].get("meta") or {}).get("steered")
    assert _status_kind(events, "steered") == []
    # 补充消息在第一轮结束后才进入下一轮请求
    assert len(seen) == 2
    assert not _has_user(seen[0], "用户补充消息：普通排队")
    assert _has_user(seen[1], "用户补充消息：普通排队")


# ================================================================ 5) 工具轮中插队
def test_steer_during_tool_round_skips_remaining_tools(
    client, h_admin1, app, monkeypatch, fake_remote, agent_enabled,
):
    goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="插队工具轮")
    agent_enabled()
    fake_remote.dirs.add("/data/ref-project")
    seen: list[list[dict]] = []
    tool1_done = threading.Event()
    release_tool1 = threading.Event()
    original_run = fake_remote.run
    blocked_once = {"done": False}

    def run(target, command, **kwargs):
        # 第一个 run_bash 工具调用阻塞，等测试插队后再返回；之后（第二轮）不再阻塞
        if "echo first-tool" in command and not blocked_once["done"]:
            blocked_once["done"] = True
            out = original_run(target, command, **kwargs)
            tool1_done.set()
            assert release_tool1.wait(8)
            return out
        return original_run(target, command, **kwargs)

    monkeypatch.setattr(remote_ssh, "run", run)

    def factory(idx, messages):
        seen.append(messages)
        if idx == 0:
            def first():
                yield "text", "先跑两个命令"
                yield _done("先跑两个命令", tool_calls=[
                    _tc("tc-1", "run_bash", {"command": "echo first-tool", "purpose": "第一条命令"}),
                    _tc("tc-2", "run_bash", {"command": "echo second-tool", "purpose": "第二条命令"}),
                ])
            return first()

        def second():
            yield "text", "已改为执行新指令"
            yield _done("已改为执行新指令")
        return second()

    _fake_stream(monkeypatch, factory)
    steer_box: dict = {}

    def poster():
        # 第一个工具执行完（结果已写入）后、第二个工具前的检查点之前插队
        assert tool1_done.wait(10)
        with app.state.session_factory() as db:
            steer_box["res"] = experiment_trace.steer_message(db, exp_id, "别跑第二个命令")
        release_tool1.set()

    p_thread = threading.Thread(target=poster, daemon=True)
    p_thread.start()
    thread, box = _run_agent_in_thread(app, exp_id)
    try:
        thread.join(20)
        assert not thread.is_alive(), "agent loop did not finish after tool steer"
        p_thread.join(10)
    finally:
        release_tool1.set()

    assert "err" not in box, box.get("err")
    result, run = box["out"]
    assert run is not None and run.status == "ok"
    assert result["summary"] == "已改为执行新指令" and not result.get("stopped")
    # 第二个工具没有执行，第一个执行了
    assert not any("second-tool" in str(call[1]) for call in fake_remote.calls if call[0] == "run")
    assert any("first-tool" in str(call[1]) for call in fake_remote.calls if call[0] == "run")
    events = _events(app, exp_id)
    # 第一轮的助手文本与已执行工具结果都在，第二个工具补了占位结果
    assistant_texts = [dict(e.data or {}) for e in events if e.type == "assistant"]
    assert assistant_texts[0]["content"] == "先跑两个命令"
    tool_calls_ev = [e for e in events if e.type == "tool_call"]
    assert [e.data["call_id"] for e in tool_calls_ev] == ["tc-1"]
    tool_results = [dict(e.data or {}) for e in events if e.type == "tool_result"]
    assert [t["call_id"] for t in tool_results] == ["tc-1", "tc-2"]
    assert tool_results[1]["ok"] is False and "已被用户新消息打断，未执行" in tool_results[1]["output"]
    assert tool_results[1].get("skipped") is True
    steered = _status_kind(events, "steered")
    assert len(steered) == 1
    meta = steered[0].data["meta"]
    assert meta["executed_calls"] == 1 and meta["unexecuted_calls"] == 1
    assert "2 个工具调用已完成 1 个" in steered[0].data["content"]
    # 下一轮请求 messages 合法（无悬空 tool_call）且带新用户消息
    assert len(seen) == 2
    next_msgs = seen[1]
    _valid_tool_sequence(next_msgs)
    placeholder = next(m for m in next_msgs if m.get("role") == "tool" and m.get("tool_call_id") == "tc-2")
    assert "已被用户新消息打断，未执行" in placeholder["content"]
    assert _has_user(next_msgs, "用户补充消息：别跑第二个命令")
    user_ev = next(e for e in events if e.type == "user" and (e.data or {}).get("content") == "别跑第二个命令")
    assert user_ev.data["status"] == "sent" and user_ev.seq == steer_box["res"]["seq"]
    assert experiment_trace.steer_requested(exp_id) is False
    row = _session(app, exp_id)
    assert row is not None and row.status == "done"


# ================================================================ 6) 本轮结束（工具调用已输出、尚未执行）前插队
def test_steer_after_round_finished_skips_all_tools_and_continues(
    client, h_admin1, app, monkeypatch, fake_remote, agent_enabled,
):
    goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="插队流式结束后")
    agent_enabled()
    fake_remote.dirs.add("/data/ref-project")
    seen: list[list[dict]] = []
    done_call_started = threading.Event()
    release_done = threading.Event()

    def factory(idx, messages):
        seen.append(messages)
        if idx == 0:
            def first():
                yield "text", "准备执行工具"
                # 模拟「模型已输出 done（含工具调用）」的瞬间用户插队：插队先到、本轮收尾后应立即打断
                done_call_started.set()
                assert release_done.wait(8)
                yield _done("准备执行工具", tool_calls=[
                    _tc("tc-a", "run_bash", {"command": "echo should-not-run", "purpose": "不该执行"}),
                ])
            return first()

        def second():
            yield "text", "收到新消息，直接回答"
            yield _done("收到新消息，直接回答")
        return second()

    _fake_stream(monkeypatch, factory)
    thread, box = _run_agent_in_thread(app, exp_id)
    try:
        assert done_call_started.wait(8), "first stream not started"
        with app.state.session_factory() as db:
            res = experiment_trace.steer_message(db, exp_id, "先别跑工具")
        assert res["steered"] is True
        release_done.set()
        thread.join(15)
        assert not thread.is_alive()
    finally:
        release_done.set()
    assert "err" not in box, box.get("err")
    result, run = box["out"]
    assert run is not None and run.status == "ok"
    assert result["summary"] == "收到新消息，直接回答" and result["rounds"] == 2
    events = _events(app, exp_id)
    # 任何工具都没有执行（也无 tool_call 事件）；本轮 assistant 文本保留并标记 steered
    assert not any(e.type == "tool_call" for e in events)
    assert not any("should-not-run" in str(call[1]) for call in fake_remote.calls if call[0] == "run")
    assistants = [dict(e.data or {}) for e in events if e.type == "assistant"]
    assert assistants[0]["content"] == "准备执行工具"
    assert (assistants[0].get("meta") or {}).get("steered") is True
    steered = _status_kind(events, "steered")
    assert len(steered) == 1 and steered[0].data["meta"]["executed_calls"] == 0
    assert steered[0].data["meta"]["unexecuted_calls"] == 0
    # 第二轮 messages 带新消息且合法（本轮没有写入 assistant tool_calls，无需占位结果）
    assert len(seen) == 2
    assert _has_user(seen[1], "用户补充消息：先别跑工具")
    _valid_tool_sequence(seen[1])
    assert experiment_trace.steer_requested(exp_id) is False


# ================================================================ 6b) 流式已全部输出后（下一轮检查前）插队
def test_steer_after_stream_generator_exhausted_still_interrupts_round(
    client, h_admin1, app, monkeypatch, fake_remote, agent_enabled,
):
    goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="插队生成结束后")
    agent_enabled()
    fake_remote.dirs.add("/data/ref-project")
    seen: list[list[dict]] = []

    def factory(idx, messages):
        seen.append(messages)
        if idx == 0:
            def first():
                yield "text", "本轮的完整正文"
                yield _done("本轮的完整正文", tool_calls=[
                    _tc("tc-z", "run_bash", {"command": "echo should-not-run", "purpose": "不该执行"}),
                ])
                # 生成器在 done 之后、被关闭 / 迭代结束前置入插队标记：模拟收尾瞬间到达的插队
                experiment_trace.request_steer(exp_id)
            return first()

        def second():
            yield "text", "新一轮回答"
            yield _done("新一轮回答")
        return second()

    _fake_stream(monkeypatch, factory)
    thread, box = _run_agent_in_thread(app, exp_id)
    try:
        thread.join(15)
        assert not thread.is_alive()
    finally:
        experiment_trace.clear_steer_signal(exp_id)
    assert "err" not in box, box.get("err")
    result, run = box["out"]
    assert run is not None and run.status == "ok" and result["summary"] == "新一轮回答"
    assert result["rounds"] == 2
    events = _events(app, exp_id)
    assert not any(e.type == "tool_call" for e in events)
    assert not any("should-not-run" in str(call[1]) for call in fake_remote.calls if call[0] == "run")
    assistants = [dict(e.data or {}) for e in events if e.type == "assistant"]
    assert assistants[0]["content"] == "本轮的完整正文"
    assert (assistants[0].get("meta") or {}).get("steered") is True
    assert len(_status_kind(events, "steered")) == 1
    assert len(seen) == 2
    _valid_tool_sequence(seen[1])
    assert experiment_trace.steer_requested(exp_id) is False


# ================================================================ 7) stop 优先于 steer
def test_stop_takes_priority_over_steer(client, h_admin1, app, monkeypatch, fake_remote, agent_enabled):
    goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="停止优先")
    agent_enabled()
    fake_remote.dirs.add("/data/ref-project")
    seen: list[list[dict]] = []
    first_chunk_seen = threading.Event()
    release_first = threading.Event()

    def factory(idx, messages):
        seen.append(messages)

        def first():
            yield "text", "生成中的内容"
            first_chunk_seen.set()
            assert release_first.wait(8)
            yield "text", "后续"
            yield _done("生成中的内容后续")
        return first()

    _fake_stream(monkeypatch, factory)
    thread, box = _run_agent_in_thread(app, exp_id)
    try:
        assert first_chunk_seen.wait(8), "agent did not start streaming"
        # 同一时刻既插队又停止：停止优先
        with app.state.session_factory() as db:
            experiment_trace.steer_message(db, exp_id, "插队消息")
        with app.state.session_factory() as db:
            res = experiment_trace.request_stop(db, exp_id, reason_code="manual", reason_label="手动停止")
            db.commit()
        assert res["requested"] is True
        release_first.set()
        thread.join(15)
        assert not thread.is_alive()
    finally:
        release_first.set()
    assert "err" not in box, box.get("err")
    result, run = box["out"]
    # 会话 stopped、decision=abort、排队消息 expired、不再发起第二轮
    assert result.get("stopped") is True and result.get("decision") == "abort"
    assert run is not None and run.status == "stopped"
    assert len(seen) == 1
    row = _session(app, exp_id)
    assert row is not None and row.status == "stopped"
    events = _events(app, exp_id)
    user_ev = next(e for e in events if e.type == "user" and (e.data or {}).get("content") == "插队消息")
    assert user_ev.data["status"] == "expired"
    assert _status_kind(events, "steered") == []
    assert len(_status_kind(events, "stopped")) == 1
    assert experiment_trace.steer_requested(exp_id) is False
    assert experiment_trace.stop_requested(exp_id) is False


# ================================================================ 8) 运行前残留的插队标记不影响新运行
def test_leftover_steer_flag_is_cleared_on_direct_run(client, h_admin1, app, monkeypatch, agent_enabled):
    goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="残留插队标记", remote=False)
    agent_enabled()
    experiment_trace.request_steer(exp_id)
    seen: list[list[dict]] = []

    def factory(idx, messages):
        seen.append(messages)

        def first():
            yield "text", "正常完成"
            yield _done("正常完成")
        return first()

    _fake_stream(monkeypatch, factory)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        exp = db.get(Experiment, exp_id)
        result, run = experiment_workspace_agent(
            db, goal, exp, idea=DISPATCH_IDEA, settings=app.state.settings, transport=None,
        )
        db.commit()
    assert run is not None and run.status == "ok" and result["summary"] == "正常完成"
    assert len(seen) == 1 and result["rounds"] == 1
    events = _events(app, exp_id)
    assert _status_kind(events, "steered") == []
    assert experiment_trace.steer_requested(exp_id) is False


def test_coordinator_message_steer_injected_with_platform_label(
    client, h_admin1, app, monkeypatch, fake_remote, agent_enabled,
):
    """协调者插队消息注入执行者：带平台纠偏前缀与注意事项，系统提示词包含协调者消息规则。"""
    _goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="协调者消息插队")
    agent_enabled()
    fake_remote.dirs.add("/data/ref-project")
    seen: list[list[dict]] = []
    first_chunk_seen = threading.Event()
    release_first = threading.Event()
    sent: dict = {}

    def factory(idx, messages):
        seen.append([dict(m) for m in messages])
        if idx == 0:
            def first():
                yield "text", "第一轮开头"
                first_chunk_seen.set()
                assert release_first.wait(8), "test did not release first stream"
                yield "text", "第一轮剩余内容应被丢弃"
                yield _done("第一轮开头第一轮剩余内容应被丢弃")
            return first()

        def second():
            yield "text", "已按协调者要求调整"
            yield _done("已按协调者要求调整")
        return second()

    _fake_stream(monkeypatch, factory)
    thread, box = _run_agent_in_thread(app, exp_id)
    try:
        assert first_chunk_seen.wait(8), "agent did not start streaming"
        with app.state.session_factory() as db:
            sent["res"] = experiment_trace.steer_message(
                db, exp_id, "请改用余弦学习率", sender="coordinator",
            )
        assert sent["res"]["steered"] is True
        release_first.set()
        thread.join(15)
        assert not thread.is_alive(), "agent loop did not finish after coordinator steer"
    finally:
        release_first.set()

    assert "err" not in box, box.get("err")
    result, run = box["out"]
    assert result is not None and run is not None and run.status == "ok"
    assert result["summary"] == "已按协调者要求调整"
    assert len(seen) == 2
    second = seen[1]
    system = next(m["content"] for m in second if m.get("role") == "system")
    assert "协调者消息：以「【协调者指示 · 平台纠偏】」开头的消息" in system
    coord_msgs = [
        m for m in second
        if m.get("role") == "user" and str(m.get("content") or "").startswith("【协调者指示 · 平台纠偏】")
    ]
    assert len(coord_msgs) == 1
    assert "请改用余弦学习率" in coord_msgs[0]["content"]
    assert "如与目标约束、系统规则或事实冲突" in coord_msgs[0]["content"]
    ev = next(
        e for e in _events(app, exp_id)
        if e.type == "user" and (e.data or {}).get("content") == "请改用余弦学习率"
    )
    assert ev.seq == sent["res"]["seq"]
    assert (ev.data or {}).get("sender") == "coordinator"
    assert (ev.data or {}).get("status") == "acknowledged"
    assert (ev.data or {}).get("delivered_at") and (ev.data or {}).get("acknowledged_at")
    experiment_trace.clear_steer_signal(exp_id)


def test_executor_message_coordinator_question_pauses_and_resumes_with_reply(
    client, h_admin1, app, monkeypatch, fake_remote, agent_enabled,
):
    """执行者 message_coordinator(question) 通知协调者并暂停，协调者回复后继续执行。"""
    goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="向协调者提问暂停")
    agent_enabled()
    fake_remote.dirs.add("/data/ref-project")
    seen: list[list[dict]] = []

    def factory(idx, messages):
        seen.append([dict(m) for m in messages])
        if idx == 0:
            def first():
                yield "text", "需要确认学习率方案"
                yield _done("需要确认学习率方案", tool_calls=[
                    _tc("mc-1", "message_coordinator", {
                        "kind": "question", "text": "是否改用余弦学习率？", "purpose": "向协调者确认学习率方案",
                    }),
                ])
            return first()

        def second():
            yield "text", "已按协调者回复改用余弦学习率"
            yield _done("已按协调者回复改用余弦学习率")
        return second()

    _fake_stream(monkeypatch, factory)
    thread, box = _run_agent_in_thread(app, exp_id)
    try:
        assert _wait_until(lambda: any(
            e.type == "status" and ((e.data or {}).get("meta") or {}).get("kind") == "waiting_coordinator"
            for e in _events(app, exp_id)
        )), "agent did not pause waiting for coordinator"
        with app.state.session_factory() as db:
            notices = [
                n for n in db.scalars(
                    select(CoordinatorNotice).where(CoordinatorNotice.goal_id == goal_id)
                ).all()
                if n.text.startswith(("【执行者 Agent 提问】", "【执行者 Agent 回执】"))
            ]
            assert len(notices) == 1 and notices[0].state == "排队中"
            assert notices[0].text.startswith("【执行者 Agent 提问】")
            assert "是否改用余弦学习率？" in notices[0].text
            assert "send_experiment_message(serial=1" in notices[0].text
            res = experiment_trace.steer_message(
                db, exp_id, "同意，改用余弦学习率", sender="coordinator",
            )
            assert res["steered"] is True
        thread.join(20)
        assert not thread.is_alive(), "agent did not resume after coordinator reply"
    finally:
        pass

    assert "err" not in box, box.get("err")
    result, run = box["out"]
    assert result is not None and run is not None and run.status == "ok"
    assert result["summary"] == "已按协调者回复改用余弦学习率"
    assert result.get("stopped") is not True
    assert len(seen) == 2
    second = seen[1]
    coord_msgs = [
        m for m in second
        if m.get("role") == "user" and "【协调者指示 · 平台纠偏】" in str(m.get("content") or "")
    ]
    assert len(coord_msgs) == 1 and "同意，改用余弦学习率" in coord_msgs[0]["content"]

    events = _events(app, exp_id)
    kinds = [((e.data or {}).get("meta") or {}).get("kind") for e in events if e.type == "status"]
    assert "waiting_coordinator" in kinds and "coordinator_reply_received" in kinds
    tool_ev = next(e for e in events if e.type == "tool_call" and (e.data or {}).get("name") == "message_coordinator")
    assert tool_ev is not None
    reply_ev = next(
        e for e in events
        if e.type == "user"
        and (e.data or {}).get("sender") == "coordinator"
        and (e.data or {}).get("content") == "同意，改用余弦学习率"
    )
    assert (reply_ev.data or {}).get("status") == "acknowledged"
