"""执行者 Agent 流式输出重复自动重试测试：StreamRepetitionGuard 命中后不直接判死，而是丢弃本轮并重发。

覆盖（打桩 LLMClient.chat_stream + 内存假远端，全部不访问外网）：
- 命中思考重复 → 自动重试一次后成功：会话正常 done、事件流有 stream_retry 状态、重试后内容正常、
  被丢弃的本轮不进 messages / 事件流、事故日志仍留痕；重试请求的 messages 末尾带一次性 user 纠正提醒，
  重试成功后该提醒从 messages 弹出（后续轮次不再出现）；
- 连续命中超过上限 → 最终按原 LoopGuardStop 路径失败（error 含重试信息与 incident 路径）；
- 关闭开关（agent_stream_loop_retry_enabled=False）→ 首次命中即按原路径失败；
- 用户停止优先于重试：停止后立即按 stopped 收口，不再重试；
- 插队与重试不冲突：重试请求开始前被插队则按现有插队逻辑处理（进入下一轮，不吞掉插队消息）；
- 正常无重复输出不受影响（一次请求即完成）。
"""

from __future__ import annotations

import threading

from app.services import experiment_trace, remote_ssh
from tests.test_experiment_agent_steer import (
    FakeRemote,
    _create_exp,
    _done,
    _events,
    _fake_stream,
    _run_agent_in_thread,
    _session,
    _status_kind,
    _tc,
)

# 触发 StreamRepetitionGuard 的重复文本：16 字符单元 * 150 次 = 2400 字符尾部重复，
# detect_repeated_tail 会以 32 字符（两个单元）为周期识别（>= min_period=20），实测命中。
REPEAT_UNIT = "这一段思考内容在不断重复循环着。"
REPEAT_TEXT = REPEAT_UNIT * 150


def _repeated_reasoning(prefix: str = "先想一下") -> str:
    """构造一段命中尾部重复检测的思考文本（尾部重复段 >= min_chars=2000）。"""
    return prefix + REPEAT_TEXT


# ---------------------------------------------------------------- 辅助 fixture
def _fake_remote(monkeypatch):
    fake = FakeRemote()
    for name in ("probe", "listdir", "stat", "read_file", "write_file", "run"):
        monkeypatch.setattr(remote_ssh, name, getattr(fake, name))
    return fake


def _agent_enabled(app):
    app.state.settings.llm_agents_enabled = True


# 重试时注入的一次性 user 纠正提醒关键词
HINT_KEY = "内容重复"


def _has_hint(msgs: list[dict]) -> bool:
    return any(m.get("role") == "user" and HINT_KEY in str(m.get("content") or "") for m in msgs)


# ================================================================ 1) 命中重复 → 自动重试一次后成功
def test_stream_retry_recovers_after_one_hit(
    client, h_admin1, app, monkeypatch,
):
    fake = _fake_remote(monkeypatch)
    _goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="重试成功")
    _agent_enabled(app)
    fake.dirs.add("/data/ref-project")
    seen: list[list[dict]] = []

    def factory(idx, messages):
        seen.append([dict(m) for m in messages])
        if idx == 0:
            # 第一次：尾部重复的思考 → 命中守卫
            def first():
                yield "reasoning", _repeated_reasoning()
            return first()

        def second():
            # 重试成功：输出一个工具调用，制造「后续轮次」以验证提醒已被弹出
            yield "text", "先看一眼目录"
            yield _done("先看一眼目录", tool_calls=[
                _tc("retry-tc-1", "run_bash", {"command": "echo retry-ok", "purpose": "重试后第一个工具"}),
            ])
        if idx == 1:
            return second()

        def third():
            yield "text", "重试后的正常回答"
            yield _done("重试后的正常回答")
        return third()

    _fake_stream(monkeypatch, factory)
    thread, box = _run_agent_in_thread(app, exp_id)
    thread.join(20)
    assert not thread.is_alive()
    assert "err" not in box, box.get("err")
    result, run = box["out"]
    assert run is not None and run.status == "ok"
    assert result["summary"] == "重试后的正常回答"
    # 三次请求：第一次命中守卫被丢弃，重试成功（带提醒），工具结果后的第三轮不再带提醒
    assert len(seen) == 3
    assert not any(m.get("role") == "assistant" and "重复循环" in str(m.get("content") or "") for m in seen[1])
    # 重试请求的 messages 末尾注入了一次性 user 纠正提醒
    assert _has_hint(seen[1]), "重试请求的 messages 应包含一次性纠正提醒"
    hint_msg = next(m for m in seen[1] if m.get("role") == "user" and HINT_KEY in str(m.get("content") or ""))
    assert "已被丢弃" in hint_msg["content"] and "不要复述" in hint_msg["content"]
    # 重试成功后提醒已弹出：第三轮请求的 messages 不再包含该提醒
    assert not _has_hint(seen[2]), "重试成功后提醒应从 messages 弹出，不应出现在后续轮次"
    # 事件流：有 stream_retry 状态事件；被丢弃的本轮 reasoning 不出现在最终事件内容里
    events = _events(app, exp_id)
    retries = _status_kind(events, "stream_retry")
    assert len(retries) == 1
    meta = retries[0].data["meta"]
    assert meta["attempt"] == 1 and meta["limit"] == 2 and meta["channel"] == "reasoning"
    assert "已自动重试第 1/2 次" in retries[0].data["content"]
    # 会话 done、没有 error
    row = _session(app, exp_id)
    assert row is not None and row.status == "done" and row.error == ""
    # 事故留痕：incident_log 字段存在（即使重试成功）
    assert isinstance(meta.get("incident_log"), str)


# ================================================================ 2) 连续命中超过上限 → 原路径失败
def test_stream_retry_exhausted_fails_with_retry_note(
    client, h_admin1, app, monkeypatch,
):
    fake = _fake_remote(monkeypatch)
    _goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="重试超限")
    _agent_enabled(app)
    fake.dirs.add("/data/ref-project")
    requests = {"n": 0}

    def factory(idx, messages):
        requests["n"] += 1
        requests.setdefault("hints", []).append(_has_hint(list(messages)))
        # 每次请求都输出尾部重复的思考
        def always():
            yield "reasoning", _repeated_reasoning()
        return always()

    _fake_stream(monkeypatch, factory)
    thread, box = _run_agent_in_thread(app, exp_id)
    thread.join(20)
    assert not thread.is_alive()
    assert "err" not in box, box.get("err")
    result, run = box["out"]
    # 会话 error、result None
    assert result is None and run is not None and run.status == "error"
    row = _session(app, exp_id)
    assert row is not None and row.status == "error"
    assert "思考内容重复" in row.error and "已自动重试 3 次仍重复" in row.error
    # 请求次数 = 1 + 重试 2 次 = 3；首次不带提醒，两次重试请求各带一条提醒
    assert requests["n"] == 3
    assert requests["hints"] == [False, True, True]
    events = _events(app, exp_id)
    retries = _status_kind(events, "stream_retry")
    assert len(retries) == 2
    assert [r.data["meta"]["attempt"] for r in retries] == [1, 2]


# ================================================================ 3) 关闭开关 → 首次命中即失败
def test_stream_retry_disabled_fails_immediately(
    client, h_admin1, app, monkeypatch,
):
    fake = _fake_remote(monkeypatch)
    _goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="重试关闭")
    _agent_enabled(app)
    app.state.settings.agent_stream_loop_retry_enabled = False
    try:
        fake.dirs.add("/data/ref-project")

        def factory(idx, messages):
            def always():
                yield "reasoning", _repeated_reasoning()
            return always()

        _fake_stream(monkeypatch, factory)
        thread, box = _run_agent_in_thread(app, exp_id)
        thread.join(20)
        assert not thread.is_alive()
        assert "err" not in box, box.get("err")
        result, run = box["out"]
        assert result is None and run is not None and run.status == "error"
        row = _session(app, exp_id)
        assert row is not None and row.status == "error" and "思考内容重复" in row.error
        # 没有重试状态事件
        assert _status_kind(_events(app, exp_id), "stream_retry") == []
    finally:
        app.state.settings.agent_stream_loop_retry_enabled = True


# ================================================================ 4) 用户停止优先于重试
def test_stop_takes_priority_over_stream_retry(
    client, h_admin1, app, monkeypatch,
):
    fake = _fake_remote(monkeypatch)
    _goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="停止优先于重试")
    _agent_enabled(app)
    fake.dirs.add("/data/ref-project")
    first_chunk_seen = threading.Event()
    release_first = threading.Event()

    def factory(idx, messages):
        def first():
            # 先输出一小段不触发守卫的思考，让测试拿到「流式已开始」的信号
            yield "reasoning", "开始思考："
            first_chunk_seen.set()
            assert release_first.wait(8), "test did not release first stream"
            # 用户已停止：这之后不会到达（流式循环在下一个分片前先检查停止）
            yield "reasoning", _repeated_reasoning()
            yield "text", "不应到达这里"
            yield _done("不应到达这里")
        return first()

    _fake_stream(monkeypatch, factory)
    thread, box = _run_agent_in_thread(app, exp_id)
    try:
        assert first_chunk_seen.wait(8), "agent did not start streaming"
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
    # 立即按 stopped 收口：不重试、不再发起新请求
    assert result is not None and result.get("stopped") is True and result.get("decision") == "abort"
    assert run is not None and run.status == "stopped"
    row = _session(app, exp_id)
    assert row is not None and row.status == "stopped"


# ================================================================ 5) 插队与重试不冲突
def test_steer_during_stream_retry_takes_over(
    client, h_admin1, app, monkeypatch,
):
    fake = _fake_remote(monkeypatch)
    _goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="插队压过重试")
    _agent_enabled(app)
    fake.dirs.add("/data/ref-project")
    seen: list[list[dict]] = []
    first_chunk_seen = threading.Event()
    release_first = threading.Event()

    def factory(idx, messages):
        seen.append([dict(m) for m in messages])
        if idx == 0:
            def first():
                # 先输出一小段不触发守卫的思考，让测试拿到「流式已开始」的信号
                yield "reasoning", "开始思考："
                first_chunk_seen.set()
                assert release_first.wait(8), "test did not release first stream"
                # 用户已插队：这之后不会到达（流式循环在下一个分片前先检查插队标记）
                yield "reasoning", _repeated_reasoning()
                yield "text", "不应被采纳"
                yield _done("不应被采纳")
            return first()

        def second():
            yield "text", "已按新消息处理"
            yield _done("已按新消息处理")
        return second()

    _fake_stream(monkeypatch, factory)
    thread, box = _run_agent_in_thread(app, exp_id)
    try:
        assert first_chunk_seen.wait(8), "agent did not start streaming"
        with app.state.session_factory() as db:
            res = experiment_trace.steer_message(db, exp_id, "换一个思路")
        assert res["steered"] is True
        release_first.set()
        thread.join(15)
        assert not thread.is_alive()
    finally:
        release_first.set()
    assert "err" not in box, box.get("err")
    result, run = box["out"]
    assert run is not None and run.status == "ok"
    assert result["summary"] == "已按新消息处理" and not result.get("stopped")
    # 插队按现有逻辑生效：进入新一轮、带上插队消息；重试事件可能有一条（第一次命中时）但不是必须
    events = _events(app, exp_id)
    steered = _status_kind(events, "steered")
    assert len(steered) >= 1
    user_ev = next(e for e in events if e.type == "user" and (e.data or {}).get("content") == "换一个思路")
    assert user_ev.data["status"] == "sent"


# ================================================================ 6) 正常无重复输出不受影响
def test_normal_output_unaffected_by_retry_loop(
    client, h_admin1, app, monkeypatch,
):
    fake = _fake_remote(monkeypatch)
    _goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="正常输出回归")
    _agent_enabled(app)
    fake.dirs.add("/data/ref-project")
    seen: list[list[dict]] = []

    def factory(idx, messages):
        seen.append([dict(m) for m in messages])

        def only():
            yield "reasoning", "正常思考，没有重复。" * 3
            yield "text", "正常完成"
            yield _done("正常完成")
        return only()

    _fake_stream(monkeypatch, factory)
    thread, box = _run_agent_in_thread(app, exp_id)
    thread.join(20)
    assert not thread.is_alive()
    assert "err" not in box, box.get("err")
    result, run = box["out"]
    assert run is not None and run.status == "ok"
    assert result["summary"] == "正常完成" and result["rounds"] == 1
    events = _events(app, exp_id)
    assert _status_kind(events, "stream_retry") == []
    row = _session(app, exp_id)
    assert row is not None and row.status == "done" and row.error == ""
    reasoning_ev = [e for e in events if e.type == "reasoning"]
    assert reasoning_ev and reasoning_ev[-1].data.get("partial") is False
