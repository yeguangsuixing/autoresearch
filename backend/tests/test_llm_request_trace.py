"""显式 LLM 请求日志：observer 事件、RequestRecorder、提示词出处、协调者对话与目标简报、编辑重发。"""

import json
import time
from contextlib import contextmanager

import httpx
import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.models import AgentConfig, ChatTurn, GoalChatMessage, LLMRequestLog, User
from app.providers.llm import LLMClient, LLMError, redact_headers
from app.services import agent as agent_svc
from app.services import chat_runtime
from app.services import coordinator as coord_svc
from app.services import goals as goal_svc
from app.services import llm_trace
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import _parse_sse, _sse_response, _sse_text, _sse_tool, chat_body

BRIEF = "可验收目标：准确率 ≥ 96%。\n缺失信息：无。"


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


@pytest.fixture(autouse=True)
def _isolate_brief_jobs():
    with goal_svc._goal_brief_jobs_lock:
        goal_svc._goal_brief_jobs.clear()
    yield
    with goal_svc._goal_brief_jobs_lock:
        goal_svc._goal_brief_jobs.clear()


# ---------------------------------------------------------------- helpers
def _wait_idle(timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not chat_runtime.hub.active_keys():
            return
        time.sleep(0.02)
    raise AssertionError(f"background turns still active: {chat_runtime.hub.active_keys()}")


@contextmanager
def _roles_on(app, handler=None):
    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler) if handler is not None else None
    try:
        yield
    finally:
        _wait_idle()
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


def _me(client, headers):
    r = client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _goal(client, headers, name):
    p = create_project(client, headers, name=name)
    g = create_goal(client, headers, p["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    assert client.post(f"/api/v1/goals/{g['id']}/start", headers=headers).status_code == 200
    return p, g


def _post_coord_stream(client, headers, goal_id, payload):
    r = client.post(f"/api/v1/goals/{goal_id}/coordinator/messages/stream", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return _parse_sse(r.text)


def _wait_messages(client, headers, goal_id, count, timeout=8.0):
    deadline = time.time() + timeout
    msgs = []
    while time.time() < deadline:
        msgs = client.get(f"/api/v1/goals/{goal_id}/coordinator/messages", headers=headers).json()["messages"]
        if len(msgs) == count and all(m["id"] for m in msgs):
            return msgs
        time.sleep(0.03)
    raise AssertionError(f"coordinator messages not saved: {msgs}")


def _logs(app, goal_id=None, **filters):
    with app.state.session_factory() as db:
        stmt = select(LLMRequestLog).order_by(LLMRequestLog.id)
        if goal_id is not None:
            stmt = stmt.where(LLMRequestLog.scope_id == goal_id)
        for k, v in filters.items():
            stmt = stmt.where(getattr(LLMRequestLog, k) == v)
        return list(db.scalars(stmt).all())


def _client(handler, *, max_retries=0, api_key="sk-secret-real-key-123"):
    return LLMClient(
        "https://api.example.invalid/v1", api_key, "orbit-demo",
        transport=httpx.MockTransport(handler), max_retries=max_retries, backoff_seconds=0.0,
    )


class _Collector:
    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def __call__(self, event, data):
        self.events.append((event, data))

    def names(self):
        return [e for e, _d in self.events]


def _brief_ctx():
    return {
        "项目": "简报项目", "项目档案": ["任务：图像分类"], "目标": "提升准确率",
        "指标": ["准确率"], "阈值": [96, None, None], "当前基线": ["未测量（待首个实验）"],
        "测试": [["基准测试集", "/data/test"]], "并发": 1, "设备": None,
    }


# ---------------------------------------------------------------- 1) observer 事件
def test_chat_stream_observer_success_events():
    obs = _Collector()
    client = _client(lambda request: _sse_response(*_sse_text("你好世界")))
    events = list(client.chat_stream([{"role": "user", "content": "hi"}], observer=obs))
    assert [k for k, _ in events][-1] == "done"
    assert obs.names() == ["attempt_start", "attempt_end"]
    start = obs.events[0][1]
    assert start["attempt"] == 1 and start["stream"] is True
    assert start["url"].endswith("/chat/completions")
    assert start["payload"]["stream"] is True and start["payload"]["model"] == "orbit-demo"
    assert start["payload"]["messages"] == [{"role": "user", "content": "hi"}]
    end = obs.events[1][1]
    assert end["attempt"] == 1 and end["ok"] is True
    assert end["response"]["content"] == "你好世界"
    assert isinstance(end["duration_ms"], int) and end["duration_ms"] >= 0


def test_chat_stream_observer_retry_after_500():
    obs = _Collector()
    replies = iter([httpx.Response(500, json={"error": {"message": "boom"}}),
                    _sse_response(*_sse_text("恢复"))])

    def handler(request):
        return next(replies)

    client = _client(handler, max_retries=1)
    events = list(client.chat_stream([{"role": "user", "content": "hi"}], observer=obs))
    assert events[-1][0] == "done" and events[-1][1]["content"] == "恢复"
    assert obs.names() == ["attempt_start", "attempt_error", "attempt_start", "attempt_end"]
    err = obs.events[1][1]
    assert err["attempt"] == 1 and err["ok"] is False
    assert err["status"] == 500 and err["retryable"] is True and err["partial"] is False
    assert "HTTP 500" in err["error"] and "boom" in err["error"]
    end = obs.events[3][1]
    assert end["attempt"] == 2 and end["ok"] is True and end["response"]["content"] == "恢复"


def test_chat_stream_observer_retry_after_empty_content():
    obs = _Collector()
    replies = iter([_sse_response(), _sse_response(*_sse_text("第二次成功"))])

    def handler(request):
        return next(replies)

    client = _client(handler, max_retries=1)
    events = list(client.chat_stream([{"role": "user", "content": "hi"}], observer=obs))
    assert events[-1][1]["content"] == "第二次成功"
    assert obs.names() == ["attempt_start", "attempt_error", "attempt_start", "attempt_end"]
    err = obs.events[1][1]
    assert err["status"] is None and err["retryable"] is True
    assert "空内容" in err["error"]


def test_chat_stream_observer_headers_masked():
    obs = _Collector()
    client = _client(lambda request: _sse_response(*_sse_text("ok")))
    list(client.chat_stream([{"role": "user", "content": "hi"}], observer=obs))
    headers = obs.events[0][1]["headers"]
    assert headers["Authorization"] == "Bearer ***"
    assert headers["Accept"] == "text/event-stream"
    assert headers["Content-Type"] == "application/json"
    dumped = json.dumps([d for _e, d in obs.events], ensure_ascii=False)
    assert "sk-secret-real-key-123" not in dumped


def test_chat_stream_observer_exception_does_not_break_stream():
    def bad_observer(event, data):
        raise RuntimeError("observer 崩了")

    client = _client(lambda request: _sse_response(*_sse_text("照常返回")))
    events = list(client.chat_stream([{"role": "user", "content": "hi"}], observer=bad_observer))
    assert events[-1][0] == "done" and events[-1][1]["content"] == "照常返回"


def test_chat_observer_success_and_retry():
    obs = _Collector()
    replies = iter([httpx.Response(503, text="busy"), httpx.Response(200, json=chat_body("完成"))])

    def handler(request):
        return next(replies)

    client = _client(handler, max_retries=1)
    res = client.chat([{"role": "user", "content": "hi"}], observer=obs)
    assert res["content"] == "完成"
    assert obs.names() == ["attempt_start", "attempt_error", "attempt_start", "attempt_end"]
    assert obs.events[0][1]["stream"] is False and obs.events[0][1]["payload"]["stream"] is False
    assert obs.events[0][1]["headers"]["Authorization"] == "Bearer ***"
    err = obs.events[1][1]
    assert err["status"] == 503 and err["retryable"] is True and err["partial"] is False
    end = obs.events[3][1]
    assert end["ok"] is True and end["response"]["content"] == "完成"


def test_redact_headers_helper():
    out = redact_headers({
        "Authorization": "Bearer sk-xyz", "api-key": "abc", "X-API-Key": "def",
        "Content-Type": "application/json", "X-Other": "visible",
    })
    assert out["Authorization"] == "Bearer ***"
    assert out["api-key"] == "***" and out["X-API-Key"] == "***"
    assert out["Content-Type"] == "application/json" and out["X-Other"] == "visible"
    assert "sk-xyz" not in json.dumps(out) and "abc" not in json.dumps(out)


# ---------------------------------------------------------------- 2) RequestRecorder / 查询
EXPECTED_DTO_KEYS = {
    "id", "kind", "message_id", "turn_id", "round_no", "attempt_no", "status", "model",
    "provider", "base_url", "request_url", "request_headers", "request_body", "prompt_segments",
    "response_body", "error", "duration_ms", "created_at",
}


def test_request_recorder_roundtrip_and_dto(app):
    segments = [{"key": "system_prompt", "label": "System Prompt", "source": "system_prompt",
                 "message_index": 0, "text": "规则", "empty": False, "note": "note"}]
    rec = llm_trace.RequestRecorder(
        app.state.session_factory, None, firm_id=1, scope_type="coordinator", scope_id=4242,
        kind="chat", message_id=5, turn_id=7, round_no=2, prompt_segments=segments,
        model="m-1", provider="prov", base_url="https://api.example.invalid/v1",
    )
    rec.observer("attempt_start", {
        "attempt": 1, "url": "https://api.example.invalid/v1/chat/completions",
        "headers": {"Authorization": "Bearer sk-secret-real-key-123", "Accept": "text/event-stream"},
        "payload": {"model": "m-1", "messages": [{"role": "user", "content": "hi"}], "stream": True},
        "stream": True,
    })
    rec.observer("attempt_end", {"attempt": 1, "ok": True, "response": {"content": "答复"}, "duration_ms": 123})
    rows = llm_trace.list_requests(app.state.session_factory(), scope_type="coordinator", scope_id=4242)
    assert len(rows) == 1
    dto = rows[0]
    assert set(dto.keys()) == EXPECTED_DTO_KEYS
    assert dto["kind"] == "chat" and dto["message_id"] == 5 and dto["turn_id"] == 7
    assert dto["round_no"] == 2 and dto["attempt_no"] == 1 and dto["status"] == "success"
    assert dto["model"] == "m-1" and dto["provider"] == "prov"
    assert dto["request_url"].endswith("/chat/completions")
    assert dto["request_headers"]["Authorization"] == "Bearer ***"
    assert "sk-secret-real-key-123" not in json.dumps(dto)
    assert dto["request_body"]["stream"] is True
    assert dto["prompt_segments"] == segments
    assert dto["response_body"]["content"] == "答复"
    assert dto["error"] == "" and dto["duration_ms"] == 123
    assert isinstance(dto["created_at"], str) and len(dto["created_at"]) == 19


def test_request_recorder_error_then_retry_and_ordering(app):
    sf = app.state.session_factory
    rec1 = llm_trace.RequestRecorder(
        sf, None, firm_id=1, scope_type="coordinator", scope_id=4243, kind="chat",
        message_id=11, turn_id=21, round_no=1, prompt_segments=[], model="m",
    )
    rec1.observer("attempt_start", {"attempt": 1, "url": "u1", "headers": {}, "payload": {"round": 1}})
    rec1.observer("attempt_end", {"attempt": 1, "ok": True, "response": {"content": "第一轮"}, "duration_ms": 10})
    rec2 = llm_trace.RequestRecorder(
        sf, None, firm_id=1, scope_type="coordinator", scope_id=4243, kind="chat",
        message_id=11, turn_id=21, round_no=2, prompt_segments=[], model="m",
    )
    rec2.observer("attempt_start", {"attempt": 1, "url": "u2", "headers": {}, "payload": {"round": 2}})
    rec2.observer("attempt_error", {"attempt": 1, "ok": False, "error": "HTTP 500：boom", "status": 500,
                                   "retryable": True, "partial": False, "duration_ms": 30})
    rec2.observer("attempt_start", {"attempt": 2, "url": "u2", "headers": {}, "payload": {"round": 2}})
    rec2.observer("attempt_end", {"attempt": 2, "ok": True, "response": {"content": "第二轮"}, "duration_ms": 40})
    rows = llm_trace.list_requests(sf(), scope_type="coordinator", scope_id=4243)
    assert [(r["round_no"], r["attempt_no"]) for r in rows] == [(1, 1), (2, 1), (2, 2)]
    assert [r["status"] for r in rows] == ["success", "error", "success"]
    err = rows[1]
    assert "HTTP 500" in err["error"] and err["duration_ms"] == 30
    assert err["response_body"] == {"partial": False, "status": 500}
    assert rows[2]["response_body"]["content"] == "第二轮"


def test_request_recorder_swallows_errors_and_retries_locked():
    class LockedFactory:
        def __init__(self):
            self.calls = 0

        def __call__(self):
            self.calls += 1
            raise OperationalError("INSERT", {}, Exception("database is locked"))

    locked = LockedFactory()
    rec = llm_trace.RequestRecorder(
        locked, None, firm_id=1, scope_type="coordinator", scope_id=1, kind="chat", model="m",
    )
    rec.observer("attempt_start", {"attempt": 1, "url": "u", "headers": {}, "payload": {}})
    assert locked.calls == 3  # 最多重试 3 次后放弃，不抛异常

    class BrokenFactory:
        def __init__(self):
            self.calls = 0

        def __call__(self):
            self.calls += 1
            raise RuntimeError("db down")

    broken = BrokenFactory()
    rec2 = llm_trace.RequestRecorder(
        broken, None, firm_id=1, scope_type="coordinator", scope_id=1, kind="chat", model="m",
    )
    rec2.observer("attempt_start", {"attempt": 1, "url": "u", "headers": {}, "payload": {}})
    rec2.observer("attempt_end", {"attempt": 1, "ok": True, "response": {}, "duration_ms": 1})
    rec2.observer("attempt_error", {"attempt": 1, "ok": False, "error": "x"})
    assert broken.calls == 1  # 非锁冲突不重试


def test_list_requests_filters(app):
    sf = app.state.session_factory
    with sf() as db:
        db.add_all([
            LLMRequestLog(firm_id=1, scope_type="coordinator", scope_id=77, kind="chat",
                          message_id=1, turn_id=10, round_no=1, attempt_no=1, status="success"),
            LLMRequestLog(firm_id=1, scope_type="coordinator", scope_id=77, kind="chat",
                          message_id=2, turn_id=20, round_no=1, attempt_no=1, status="success"),
            LLMRequestLog(firm_id=1, scope_type="coordinator", scope_id=77, kind="goal_brief",
                          message_id=None, turn_id=None, round_no=1, attempt_no=1, status="success"),
        ])
        db.commit()
    assert len(llm_trace.list_requests(sf(), scope_type="coordinator", scope_id=77)) == 3
    assert len(llm_trace.list_requests(sf(), scope_type="coordinator", scope_id=77, kind="chat")) == 2
    assert [r["message_id"] for r in llm_trace.list_requests(
        sf(), scope_type="coordinator", scope_id=77, message_id=2)] == [2]
    assert [r["turn_id"] for r in llm_trace.list_requests(
        sf(), scope_type="coordinator", scope_id=77, turn_id=10)] == [10]
    assert len(llm_trace.list_requests(sf(), scope_type="coordinator", scope_id=77, kind="goal_brief")) == 1


def test_latest_turn_requests_uses_latest_turn(app):
    sf = app.state.session_factory
    with sf() as db:
        t1 = ChatTurn(firm_id=1, kind="coordinator", target_id=88, status="done", user_message_id=101)
        db.add(t1)
        db.flush()
        t2 = ChatTurn(firm_id=1, kind="coordinator", target_id=88, status="done", user_message_id=102)
        db.add(t2)
        db.flush()
        db.add_all([
            LLMRequestLog(firm_id=1, scope_type="coordinator", scope_id=88, kind="chat",
                          message_id=101, turn_id=t1.id, round_no=1, attempt_no=1, status="success"),
            LLMRequestLog(firm_id=1, scope_type="coordinator", scope_id=88, kind="chat",
                          message_id=102, turn_id=t2.id, round_no=1, attempt_no=1, status="success"),
            LLMRequestLog(firm_id=1, scope_type="coordinator", scope_id=88, kind="goal_brief",
                          message_id=None, turn_id=None, round_no=1, attempt_no=1, status="success"),
        ])
        db.commit()
        latest_id = t2.id
    data = llm_trace.latest_turn_requests(sf(), scope_type="coordinator", scope_id=88, kind="chat")
    assert data["turn_id"] == latest_id and data["message_id"] == 102
    assert len(data["requests"]) == 1 and data["requests"][0]["message_id"] == 102


def test_latest_turn_requests_falls_back_to_logs_without_turn(app):
    sf = app.state.session_factory
    with sf() as db:
        db.add(LLMRequestLog(firm_id=1, scope_type="coordinator", scope_id=89, kind="chat",
                             message_id=None, turn_id=555, round_no=1, attempt_no=1, status="success"))
        db.commit()
    data = llm_trace.latest_turn_requests(sf(), scope_type="coordinator", scope_id=89, kind="chat")
    assert data["turn_id"] == 555 and len(data["requests"]) == 1
    empty = llm_trace.latest_turn_requests(sf(), scope_type="coordinator", scope_id=99999, kind="chat")
    assert empty == {"turn_id": None, "message_id": None, "requests": []}


# ---------------------------------------------------------------- 3) 提示词出处
def test_build_coordinator_prompt_segments_basic():
    ctx = {
        "目标": {"名称": "目标A", "人工指导": "", "指标": ["准确率"]},
        "在途实验": [{"实验": "#1"}],
        "最近完成": [],
        "全部历史实验总结": {"总结": "历史经验"},
        "知识库（最新）": [{"编号": "K1"}],
        "模型训练专家战略": None,
        "本目标计划": None,
        "最新日志": ["创建目标"],
        "环境": {"运行环境（训练环境）": {"名称": "训练机"}},
    }
    messages = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "上下文..."},
        {"role": "user", "content": "实际提问"},
    ]
    tools = [{"type": "function", "function": {"name": "read_guidance", "description": "读取指导"}}]
    history = [{"role": "user", "content": "旧问题"}, {"role": "assistant", "content": "旧回答"}]
    segs = llm_trace.build_coordinator_prompt_segments(
        messages=messages, system_text="SYS", ctx=ctx, tools=tools, history=history,
        compaction_summary="", initial_count=3,
    )
    by_key = {s["key"]: s for s in segs}
    assert segs[0]["key"] == "system_prompt" and segs[0]["message_index"] == 0
    assert segs[0]["label"] == "System Prompt（系统提示词）" and segs[0]["empty"] is False
    for key in ("goal", "guidance", "strategy", "plan", "in_progress", "recent",
                "history_summary", "knowledge", "logs", "environment"):
        assert key in by_key, key
        assert by_key[key]["source"] == "context" and by_key[key]["message_index"] == 1
    assert "last_stop" not in by_key
    assert by_key["guidance"]["label"] == "方向指导（人工指导）"
    assert by_key["guidance"]["empty"] is True and by_key["guidance"]["text"] == "（空）"
    assert by_key["strategy"]["empty"] is True and by_key["strategy"]["label"] == "研究战略（模型训练专家，只读）"
    assert by_key["plan"]["empty"] is True and by_key["plan"]["label"] == "本目标计划（协调者维护）"
    assert by_key["goal"]["empty"] is False and "目标A" in by_key["goal"]["text"]
    assert by_key["recent"]["empty"] is True
    assert by_key["compaction_summary"]["source"] == "compaction"
    assert by_key["compaction_summary"]["empty"] is True and by_key["compaction_summary"]["message_index"] is None
    assert by_key["history"]["source"] == "history" and by_key["history"]["empty"] is False
    assert "共 2 条历史消息" in by_key["history"]["note"]
    assert "旧问题" in by_key["history"]["text"]
    assert by_key["user_message"]["message_index"] == 2 and by_key["user_message"]["text"] == "实际提问"
    assert by_key["tools"]["empty"] is False and "read_guidance: 读取指导" in by_key["tools"]["text"]
    assert "共 1 个工具" in by_key["tools"]["note"]
    assert "tool_results" not in by_key


def test_build_coordinator_prompt_segments_guidance_last_stop_and_other():
    ctx = {
        "目标": {"名称": "目标B", "人工指导": "必须保持准确率"},
        "模型训练专家战略": {"版本": 2, "项目摘要": "战略摘要"},
        "本目标计划": {"摘要": "计划摘要"},
        "在途实验": [],
        "最近完成": [],
        "全部历史实验总结": None,
        "知识库（最新）": [],
        "最新日志": [],
        "环境": {},
        "最近一次用户停止": {"原因": "方向调整"},
        "自定义字段": {"值": "额外"},
    }
    segs = llm_trace.build_coordinator_prompt_segments(
        messages=[{"role": "user", "content": "问"}], system_text="SYS", ctx=ctx, tools=[],
        history=[], compaction_summary="旧摘要内容", initial_count=1,
    )
    by_key = {s["key"]: s for s in segs}
    assert by_key["guidance"]["empty"] is False and by_key["guidance"]["text"] == "必须保持准确率"
    assert by_key["strategy"]["empty"] is False and "战略摘要" in by_key["strategy"]["text"]
    assert by_key["plan"]["empty"] is False and "计划摘要" in by_key["plan"]["text"]
    assert by_key["last_stop"]["label"] == "最近一次用户停止" and "方向调整" in by_key["last_stop"]["text"]
    assert by_key["context_other"]["source"] == "context" and "额外" in by_key["context_other"]["text"]
    assert "自定义字段" not in by_key["goal"]["text"]
    assert by_key["compaction_summary"]["text"] == "旧摘要内容" and by_key["compaction_summary"]["empty"] is False
    assert by_key["history"]["empty"] is True and by_key["history"]["text"] == "（空）"
    assert by_key["tools"]["empty"] is True and by_key["tools"]["text"] == "（空）"


def test_build_coordinator_prompt_segments_tool_results_round_two():
    initial = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "上下文"},
        {"role": "user", "content": "提问"},
    ]
    round1 = llm_trace.build_coordinator_prompt_segments(
        messages=list(initial), system_text="SYS", ctx={}, tools=[], history=[], initial_count=3,
    )
    assert not any(s["key"] == "tool_results" for s in round1)
    messages = list(initial) + [
        {"role": "assistant", "content": "", "tool_calls": []},
        {"role": "tool", "tool_call_id": "c1", "name": "read_guidance", "content": "指导内容" * 10},
    ]
    round2 = llm_trace.build_coordinator_prompt_segments(
        messages=messages, system_text="SYS", ctx={}, tools=[], history=[], initial_count=3,
    )
    seg = next(s for s in round2 if s["key"] == "tool_results")
    assert seg["source"] == "tool_results" and seg["empty"] is False
    assert "read_guidance" in seg["text"] and "指导内容" in seg["text"]


def test_build_goal_brief_prompt_segments():
    segs = llm_trace.build_goal_brief_prompt_segments(
        system_text="规则\n\n你是目标定义助手，请直接输出中文目标简报。",
        scene_template="【目标】场景模板内容",
        ctx=_brief_ctx(), instruction="请输出中文目标简报。",
    )
    by_key = {s["key"]: s for s in segs}
    assert segs[0]["key"] == "system_prompt" and segs[0]["message_index"] == 0
    assert by_key["scene_template"]["label"] == "场景模板：目标简报"
    assert by_key["scene_template"]["source"] == "scene_template"
    assert by_key["scene_template"]["text"] == "【目标】场景模板内容"
    assert by_key["goal"]["label"] == "目标信息" and "提升准确率" in by_key["goal"]["text"]
    assert by_key["project"]["label"] == "项目信息"
    assert by_key["devices"]["empty"] is True and by_key["devices"]["text"] == "（空）"
    assert by_key["user_instruction"]["label"] == "输出要求"
    assert by_key["user_instruction"]["text"] == "请输出中文目标简报。"
    assert all(set(s.keys()) == {"key", "label", "source", "message_index", "text", "empty", "note"} for s in segs)


# ---------------------------------------------------------------- 4) 协调者对话端到端
def test_coordinator_stream_logs_single_round(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "请求日志项目")
    gid = g["id"]
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        return _sse_response(*_sse_text("进展正常，暂无异常。"))

    with _roles_on(app, handler):
        events = _post_coord_stream(client, h_admin1, gid, {"text": "现在进展如何？"})
        assert events[-1]["type"] == "done"
        msgs = _wait_messages(client, h_admin1, gid, 2)
    user_msg = next(m for m in msgs if m["role"] == "user")
    assistant_msg = next(m for m in msgs if m["role"] == "assistant")
    rows = _logs(app, goal_id=gid, kind="chat")
    assert len(rows) == 1
    row = rows[0]
    assert row.scope_type == "coordinator" and row.scope_id == gid
    assert row.message_id == user_msg["id"]
    assert row.round_no == 1 and row.attempt_no == 1 and row.status == "success"
    assert row.model == "orbit-demo" and row.base_url == "https://api.example.invalid/v1"
    assert row.duration_ms >= 0 and row.error == ""
    assert row.request_url.endswith("/chat/completions")
    assert row.request_headers["Authorization"] == "Bearer ***"
    assert "demo-only" not in json.dumps(row.request_headers or {})
    body = row.request_body
    assert body["model"] == "orbit-demo" and body["stream"] is True
    assert isinstance(body["messages"], list) and body["messages"][0]["role"] == "system"
    assert body["tools"] and body["tools"][0]["type"] == "function"
    assert isinstance(body["temperature"], (int, float)) and isinstance(body["max_tokens"], int)
    segs = {s["key"]: s for s in row.prompt_segments}
    for key in ("system_prompt", "goal", "guidance", "strategy", "plan", "in_progress", "recent",
                "history_summary", "knowledge", "logs", "environment", "compaction_summary",
                "history", "user_message", "tools"):
        assert key in segs, key
    assert segs["guidance"]["empty"] is True
    assert segs["strategy"]["empty"] is True
    assert segs["plan"]["empty"] is True
    assert segs["user_message"]["text"] == "现在进展如何？"
    assert segs["tools"]["empty"] is False
    assert segs["history"]["empty"] is True
    assert row.response_body["content"] == "进展正常，暂无异常。"
    with app.state.session_factory() as db:
        turn = db.scalar(select(ChatTurn).where(ChatTurn.kind == "coordinator", ChatTurn.target_id == gid)
                         .order_by(ChatTurn.id.desc()).limit(1))
        saved = db.get(GoalChatMessage, assistant_msg["id"])
        assert saved.turn_id == turn.id and row.turn_id == turn.id
    assert len(calls) == 1


def test_coordinator_logs_guidance_filled_when_set(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "指导填充项目")
    gid = g["id"]
    with app.state.session_factory() as db:
        from app.models import Goal
        goal = db.get(Goal, gid)
        goal.guide = "只做卷积核与学习率调整，不改数据"
        db.commit()

    def handler(request):
        return _sse_response(*_sse_text("收到指导。"))

    with _roles_on(app, handler):
        events = _post_coord_stream(client, h_admin1, gid, {"text": "检查指导"})
        assert events[-1]["type"] == "done"
        _wait_messages(client, h_admin1, gid, 2)
    row = _logs(app, goal_id=gid, kind="chat")[0]
    segs = {s["key"]: s for s in row.prompt_segments}
    assert segs["guidance"]["empty"] is False
    assert segs["guidance"]["text"] == "只做卷积核与学习率调整，不改数据"
    assert segs["goal"]["empty"] is False and "只做卷积核与学习率调整" in segs["goal"]["text"]


def test_coordinator_multi_round_logs_round_numbers(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "多轮工具项目")
    gid = g["id"]
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            return _sse_response(*_sse_tool("read_guidance", {"purpose": "读取人工指导"}, call_id="g1"))
        return _sse_response(*_sse_text("已读取指导并回答。"))

    with _roles_on(app, handler):
        events = _post_coord_stream(client, h_admin1, gid, {"text": "看看指导"})
        assert events[-1]["type"] == "done"
        msgs = _wait_messages(client, h_admin1, gid, 2)
    assert len(calls) == 2
    rows = _logs(app, goal_id=gid, kind="chat")
    assert [(r.round_no, r.attempt_no) for r in rows] == [(1, 1), (2, 1)]
    assert all(r.status == "success" for r in rows)
    assert rows[0].request_body["messages"][-1]["role"] == "user"
    assert rows[1].request_body["messages"][-1]["role"] == "tool"
    segs2 = {s["key"]: s for s in rows[1].prompt_segments}
    assert "tool_results" in segs2
    assert "read_guidance" in segs2["tool_results"]["text"]
    assert "tool_results" not in {s["key"] for s in rows[0].prompt_segments}
    assert rows[0].message_id == rows[1].message_id == next(m for m in msgs if m["role"] == "user")["id"]
    assert rows[0].turn_id == rows[1].turn_id and rows[0].turn_id is not None


def test_coordinator_retry_logs_attempts(client, h_admin1, app):
    configure_agent(client, h_admin1, max_retries=1)
    _, g = _goal(client, h_admin1, "重试日志项目")
    gid = g["id"]
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(500, json={"error": {"message": "upstream boom"}})
        return _sse_response(*_sse_text("重试成功。"))

    with _roles_on(app, handler):
        events = _post_coord_stream(client, h_admin1, gid, {"text": "提问"})
        assert events[-1]["type"] == "done"
        _wait_messages(client, h_admin1, gid, 2)
    assert len(calls) == 2
    rows = _logs(app, goal_id=gid, kind="chat")
    assert [(r.round_no, r.attempt_no) for r in rows] == [(1, 1), (1, 2)]
    assert rows[0].status == "error" and "HTTP 500" in rows[0].error and "upstream boom" in rows[0].error
    assert rows[0].response_body == {"partial": False, "status": 500}
    assert rows[1].status == "success" and rows[1].error == ""
    assert rows[1].response_body["content"] == "重试成功。"
    assert rows[0].message_id is not None and rows[0].message_id == rows[1].message_id
    assert rows[0].turn_id is not None and rows[0].turn_id == rows[1].turn_id


def test_coordinator_stream_chat_without_turn_id_still_logs(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "直接调用项目")
    gid = g["id"]
    with app.state.session_factory() as db:
        user = db.scalar(select(User).where(User.email == "admin1@test.local"))
        transport = httpx.MockTransport(lambda request: _sse_response(*_sse_text("直接调用答复")))
        app.state.settings.llm_agents_enabled = True
        try:
            events = list(coord_svc.stream_chat(
                db, user, gid, "直接问一句", settings=app.state.settings, transport=transport,
                session_factory=None, save_user_messages=True,
            ))
        finally:
            app.state.settings.llm_agents_enabled = False
    assert events[-1]["type"] == "done"
    rows = _logs(app, goal_id=gid, kind="chat")
    assert len(rows) == 1
    assert rows[0].message_id is None and rows[0].turn_id is None
    assert rows[0].status == "success" and rows[0].response_body["content"] == "直接调用答复"
    assert {s["key"] for s in rows[0].prompt_segments} >= {"system_prompt", "user_message", "tools"}


def test_coordinator_error_attempt_logged(client, h_admin1, app):
    configure_agent(client, h_admin1, max_retries=0)
    _, g = _goal(client, h_admin1, "错误日志项目")
    gid = g["id"]

    def handler(request):
        return httpx.Response(500, json={"error": {"message": "always down"}})

    with _roles_on(app, handler):
        events = _post_coord_stream(client, h_admin1, gid, {"text": "会失败"})
        assert events[-1]["type"] == "error"
    rows = _logs(app, goal_id=gid, kind="chat")
    assert len(rows) == 1
    assert rows[0].status == "error" and "always down" in rows[0].error
    assert rows[0].response_body == {"partial": False, "status": 500}
    assert rows[0].message_id is not None and rows[0].turn_id is not None


# ---------------------------------------------------------------- 5) 目标简报（首轮请求）
def test_goal_brief_direct_logs_goal_brief_kind(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="直接简报项目")
    g = create_goal(client, h_admin1, p["id"], name="直接简报目标", target=[96, None, None])
    gid = g["id"]
    app.state.settings.llm_agents_enabled = True
    try:
        with app.state.session_factory() as db:
            user = db.scalar(select(User).where(User.email == "admin1@test.local"))
            transport = httpx.MockTransport(lambda request: httpx.Response(200, json=chat_body(BRIEF)))
            brief, run_fields = agent_svc.generate_goal_brief(
                db, user, _brief_ctx(), settings=app.state.settings, transport=transport,
                firm_id=user.firm_id, goal_id=gid,
            )
    finally:
        app.state.settings.llm_agents_enabled = False
    assert brief == BRIEF and run_fields["kind"] == "goal_brief"
    assert "_llm_trace" not in run_fields
    rows = _logs(app, goal_id=gid, kind="goal_brief")
    assert len(rows) == 1
    row = rows[0]
    assert row.scope_type == "coordinator" and row.scope_id == gid
    assert row.message_id is None and row.turn_id is None
    assert row.round_no == 1 and row.attempt_no == 1 and row.status == "success"
    assert row.request_body["stream"] is False
    assert row.response_body["content"] == BRIEF
    segs = {s["key"]: s for s in row.prompt_segments}
    assert {"system_prompt", "scene_template", "goal", "project", "user_instruction"} <= set(segs)
    assert segs["system_prompt"]["text"].endswith("你是目标定义助手，请直接输出中文目标简报。")
    assert segs["user_instruction"]["source"] == "user"


def test_goal_brief_direct_failure_logs_error(client, h_admin1, app):
    configure_agent(client, h_admin1, max_retries=0)
    p = create_project(client, h_admin1, name="失败简报项目")
    g = create_goal(client, h_admin1, p["id"], name="失败简报目标", target=[96, None, None])
    gid = g["id"]
    app.state.settings.llm_agents_enabled = True
    try:
        with app.state.session_factory() as db:
            user = db.scalar(select(User).where(User.email == "admin1@test.local"))
            transport = httpx.MockTransport(
                lambda request: httpx.Response(500, json={"error": {"message": "brief boom"}})
            )
            with pytest.raises(LLMError):
                agent_svc.generate_goal_brief(
                    db, user, _brief_ctx(), settings=app.state.settings, transport=transport,
                    firm_id=user.firm_id, goal_id=gid,
                )
    finally:
        app.state.settings.llm_agents_enabled = False
    rows = _logs(app, goal_id=gid, kind="goal_brief")
    assert len(rows) == 1 and rows[0].status == "error"
    assert "brief boom" in rows[0].error
    assert rows[0].response_body == {"partial": False, "status": 500}


def test_sync_create_goal_persists_goal_brief_logs(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="同步建档项目")
    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(lambda request: httpx.Response(200, json=chat_body(BRIEF)))
    try:
        r = client.post("/api/v1/goals", headers=h_admin1, json={
            "project_id": p["id"], "name": "同步简报目标", "target": [96, None, None],
            "tests": [["基准测试集", "/data/test"]], "concurrency": 1,
        })
        assert r.status_code == 200, r.text
        g = r.json()
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None
    assert g["brief"] == BRIEF
    rows = _logs(app, goal_id=g["id"], kind="goal_brief")
    assert len(rows) == 1
    row = rows[0]
    assert row.scope_type == "coordinator" and row.scope_id == g["id"]
    assert row.message_id is None and row.turn_id is None and row.status == "success"
    assert row.response_body["content"] == BRIEF
    assert row.request_body["messages"][0]["role"] == "system"
    segs = {s["key"]: s for s in row.prompt_segments}
    assert "system_prompt" in segs and "goal" in segs and "user_instruction" in segs
    # 首轮请求接口可直接取回
    api = client.get(f"/api/v1/goals/{g['id']}/coordinator/llm-requests?kind=goal_brief", headers=h_admin1).json()
    assert api["turn_id"] is None and api["message_id"] is None and api["active"] is False
    assert len(api["requests"]) == 1 and api["requests"][0]["kind"] == "goal_brief"


def test_goal_brief_async_path_logs_directly(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="异步简报项目")

    def fake_build_client(settings, cfg, opts, transport=None, **kwargs):
        return LLMClient(
            cfg.base_url, "demo-only", cfg.model,
            transport=httpx.MockTransport(lambda request: httpx.Response(200, json=chat_body(BRIEF))),
            max_retries=0, backoff_seconds=0.0,
        )

    monkeypatch.setattr(agent_svc, "_build_client", fake_build_client)
    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = None
    try:
        r = client.post("/api/v1/goals", headers=h_admin1, json={
            "project_id": p["id"], "name": "异步简报目标", "target": [96, None, None],
            "tests": [["基准测试集", "/data/test"]], "concurrency": 1,
        })
        assert r.status_code == 200, r.text
        g = r.json()
        assert g["brief_generating"] is True
        deadline = time.time() + 10.0
        status = {}
        while time.time() < deadline:
            status = client.get(f"/api/v1/goals/{g['id']}/brief/status", headers=h_admin1).json()
            if not status["running"]:
                break
            time.sleep(0.05)
        assert status and status.get("running") is False and status.get("error") == "", status
        assert status.get("brief") == BRIEF
    finally:
        app.state.settings.llm_agents_enabled = False
    rows = _logs(app, goal_id=g["id"], kind="goal_brief")
    assert len(rows) == 1 and rows[0].status == "success"
    assert rows[0].scope_type == "coordinator" and rows[0].scope_id == g["id"]
    assert rows[0].response_body["content"] == BRIEF
    assert any(s["key"] == "scene_template" for s in rows[0].prompt_segments)


# ---------------------------------------------------------------- 6) 查询 API
def _one_turn(client, h_admin1, app, name="查询日志项目", reply="第一轮答复"):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, name)
    gid = g["id"]

    def handler(request):
        return _sse_response(*_sse_text(reply))

    with _roles_on(app, handler):
        events = _post_coord_stream(client, h_admin1, gid, {"text": "第一条问题"})
        assert events[-1]["type"] == "done"
        msgs = _wait_messages(client, h_admin1, gid, 2)
    user_msg = next(m for m in msgs if m["role"] == "user")
    assistant_msg = next(m for m in msgs if m["role"] == "assistant")
    return gid, user_msg, assistant_msg


def test_api_llm_requests_by_user_message_id(client, h_admin1, app):
    gid, user_msg, _assistant = _one_turn(client, h_admin1, app)
    r = client.get(f"/api/v1/goals/{gid}/coordinator/llm-requests?message_id={user_msg['id']}", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["message_id"] == user_msg["id"] and data["turn_id"] is not None
    assert data["active"] is False
    assert len(data["requests"]) == 1
    req = data["requests"][0]
    assert req["kind"] == "chat" and req["message_id"] == user_msg["id"] and req["status"] == "success"
    assert req["turn_id"] == data["turn_id"]


def test_api_llm_requests_by_assistant_message_id(client, h_admin1, app):
    gid, user_msg, assistant_msg = _one_turn(client, h_admin1, app, name="助手消息查询项目")
    data = client.get(
        f"/api/v1/goals/{gid}/coordinator/llm-requests?message_id={assistant_msg['id']}", headers=h_admin1
    ).json()
    assert data["message_id"] == assistant_msg["id"] and data["turn_id"] is not None
    assert len(data["requests"]) == 1
    assert data["requests"][0]["message_id"] == user_msg["id"]
    assert data["requests"][0]["turn_id"] == data["turn_id"]


def test_api_llm_requests_latest_default_and_flag(client, h_admin1, app):
    gid, user_msg, _assistant = _one_turn(client, h_admin1, app, name="最新日志项目")
    for path in (f"/api/v1/goals/{gid}/coordinator/llm-requests",
                 f"/api/v1/goals/{gid}/coordinator/llm-requests?latest=1"):
        data = client.get(path, headers=h_admin1).json()
        assert data["turn_id"] is not None and data["message_id"] == user_msg["id"]
        assert len(data["requests"]) == 1 and data["active"] is False
        assert data["requests"][0]["status"] == "success"


def test_api_llm_requests_kind_goal_brief(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="类型查询项目")
    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(lambda request: httpx.Response(200, json=chat_body(BRIEF)))
    try:
        g = client.post("/api/v1/goals", headers=h_admin1, json={
            "project_id": p["id"], "name": "类型查询目标", "target": [96, None, None],
            "tests": [["基准测试集", "/data/test"]], "concurrency": 1,
        }).json()
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None
    data = client.get(f"/api/v1/goals/{g['id']}/coordinator/llm-requests?kind=goal_brief", headers=h_admin1).json()
    assert data["turn_id"] is None and data["message_id"] is None and data["active"] is False
    assert [r["kind"] for r in data["requests"]] == ["goal_brief"]


def test_api_llm_requests_old_message_empty_and_auth(client, h_admin1, h_admin2, app):
    gid, user_msg, _assistant = _one_turn(client, h_admin1, app, name="旧消息查询项目")
    # 助手消息无 turn_id 时回退到上一条用户消息所属轮次
    with app.state.session_factory() as db:
        legacy = GoalChatMessage(firm_id=1, goal_id=gid, user_id=1, role="assistant", content="旧助手消息")
        db.add(legacy)
        db.commit()
        legacy_id = legacy.id
    legacy_data = client.get(
        f"/api/v1/goals/{gid}/coordinator/llm-requests?message_id={legacy_id}", headers=h_admin1
    ).json()
    assert legacy_data["turn_id"] is not None and len(legacy_data["requests"]) == 1
    with app.state.session_factory() as db:
        old = GoalChatMessage(firm_id=1, goal_id=gid, user_id=1, role="user", content="更早的消息")
        db.add(old)
        db.commit()
        old_id = old.id
    data = client.get(f"/api/v1/goals/{gid}/coordinator/llm-requests?message_id={old_id}", headers=h_admin1).json()
    assert data["requests"] == [] and data["message_id"] == old_id and data["active"] is False
    # 不存在的消息 404；他人目标不可见；未登录 401
    assert client.get(
        f"/api/v1/goals/{gid}/coordinator/llm-requests?message_id=999999", headers=h_admin1
    ).status_code == 404
    assert client.get(
        f"/api/v1/goals/{gid}/coordinator/llm-requests", headers=h_admin2
    ).status_code in (403, 404)
    assert client.get(f"/api/v1/goals/{gid}/coordinator/llm-requests").status_code == 401


def test_api_llm_requests_active_when_running_or_hub_active(client, h_admin1, app):
    gid, user_msg, _assistant = _one_turn(client, h_admin1, app, name="活跃状态项目")
    rt = chat_runtime.TurnRuntime(("coordinator", gid))
    with chat_runtime.hub._lock:
        chat_runtime.hub._active[("coordinator", gid)] = rt
    try:
        data = client.get(f"/api/v1/goals/{gid}/coordinator/llm-requests", headers=h_admin1).json()
        assert data["active"] is True
        data2 = client.get(
            f"/api/v1/goals/{gid}/coordinator/llm-requests?message_id={user_msg['id']}", headers=h_admin1
        ).json()
        assert data2["active"] is True
    finally:
        rt.finish()
        with chat_runtime.hub._lock:
            chat_runtime.hub._active.pop(("coordinator", gid), None)


# ---------------------------------------------------------------- 7) 编辑最后一条用户消息并重跑
def test_edit_resend_updates_content_deletes_reply_and_old_logs(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "编辑重发项目")
    gid = g["id"]
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        return _sse_response(*_sse_text("旧答复" if len(calls) == 1 else "新答复"))

    with _roles_on(app, handler):
        events = _post_coord_stream(client, h_admin1, gid, {"text": "原始问题"})
        assert events[-1]["type"] == "done"
        msgs = _wait_messages(client, h_admin1, gid, 2)
        user_id = next(m for m in msgs if m["role"] == "user")["id"]
        assistant_id = next(m for m in msgs if m["role"] == "assistant")["id"]
        old_turn_id = _logs(app, goal_id=gid, kind="chat")[0].turn_id
        assert _logs(app, goal_id=gid, kind="chat")[0].response_body["content"] == "旧答复"

        r = client.post(
            f"/api/v1/goals/{gid}/coordinator/messages/{user_id}/edit-resend",
            headers=h_admin1, json={"text": "修改后的问题"},
        )
        assert r.status_code == 200, r.text
        edit_events = _parse_sse(r.text)
        assert edit_events[-1]["type"] == "done"
        assert "".join(e.get("text", "") for e in edit_events if e["type"] == "text") == "新答复"
        msgs2 = _wait_messages(client, h_admin1, gid, 2)

    assert [m["role"] for m in msgs2] == ["user", "assistant"]
    assert msgs2[0]["id"] == user_id and msgs2[0]["content"] == "修改后的问题"
    # 旧助手回复已被删除；SQLite 可能复用被删除的最大 id，故不比较 id，只校验内容与轮次关联
    assert msgs2[1]["content"] == "新答复"
    assert len([m for m in msgs2 if m["role"] == "assistant"]) == 1 and len([m for m in msgs2 if m["role"] == "user"]) == 1
    # 旧日志已删除，只剩新轮次的一条成功日志
    rows = _logs(app, goal_id=gid, kind="chat")
    assert len(rows) == 1
    row = rows[0]
    assert row.status == "success" and row.message_id == user_id
    assert row.turn_id != old_turn_id and row.response_body["content"] == "新答复"
    assert row.request_body["messages"][-1] == {"role": "user", "content": "修改后的问题"}
    assert len(calls) == 2
    # 新助手消息已关联新 turn_id（再次回复时历史不带被删除的旧助手答复）
    with app.state.session_factory() as db:
        new_assistant = db.get(GoalChatMessage, msgs2[1]["id"])
        assert new_assistant.turn_id == row.turn_id
        old_assistant = db.get(GoalChatMessage, assistant_id)
        # 旧助手消息已删除（若 id 被 SQLite 复用，则此处只剩带新 turn_id 的新助手消息）
        assert old_assistant is None or old_assistant.turn_id == row.turn_id


def test_edit_resend_409_for_non_last_user_message(client, h_admin1, app):
    gid, user_msg, _assistant = _one_turn(client, h_admin1, app, name="非最后消息项目")
    with app.state.session_factory() as db:
        db.add(GoalChatMessage(firm_id=1, goal_id=gid, user_id=1, role="user", content="更新的消息"))
        db.commit()
    r = client.post(
        f"/api/v1/goals/{gid}/coordinator/messages/{user_msg['id']}/edit-resend",
        headers=h_admin1, json={"text": "想改旧消息"},
    )
    assert r.status_code == 409 and "仅支持编辑最后一条用户消息" in r.json()["detail"]


def test_edit_resend_409_while_active(client, h_admin1, app):
    gid, user_msg, _assistant = _one_turn(client, h_admin1, app, name="生成中编辑项目")
    rt = chat_runtime.TurnRuntime(("coordinator", gid))
    with chat_runtime.hub._lock:
        chat_runtime.hub._active[("coordinator", gid)] = rt
    try:
        r = client.post(
            f"/api/v1/goals/{gid}/coordinator/messages/{user_msg['id']}/edit-resend",
            headers=h_admin1, json={"text": "改一下"},
        )
        assert r.status_code == 409 and "正在生成中" in r.json()["detail"]
    finally:
        rt.finish()
        with chat_runtime.hub._lock:
            chat_runtime.hub._active.pop(("coordinator", gid), None)


def test_edit_resend_validation_errors(client, h_admin1, h_admin2, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "校验项目")
    gid = g["id"]

    def handler(request):
        return _sse_response(*_sse_text("答复"))

    with _roles_on(app, handler):
        _post_coord_stream(client, h_admin1, gid, {"text": "问题"})
        msgs = _wait_messages(client, h_admin1, gid, 2)
    user_id = next(m for m in msgs if m["role"] == "user")["id"]
    assistant_id = next(m for m in msgs if m["role"] == "assistant")["id"]
    url = f"/api/v1/goals/{gid}/coordinator/messages/{user_id}/edit-resend"
    assert client.post(url, headers=h_admin1, json={"text": "  "}).status_code == 422
    assert client.post(
        f"/api/v1/goals/{gid}/coordinator/messages/{assistant_id}/edit-resend",
        headers=h_admin1, json={"text": "改助手消息"},
    ).status_code == 422
    assert client.post(
        f"/api/v1/goals/{gid}/coordinator/messages/999999/edit-resend",
        headers=h_admin1, json={"text": "不存在"},
    ).status_code == 404
    assert client.post(url, headers=h_admin2, json={"text": "越权"}).status_code in (403, 404)
    assert client.post(url, json={"text": "未登录"}).status_code == 401


def test_edit_resend_409_when_agent_config_missing(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "缺配置项目")
    gid = g["id"]

    def handler(request):
        return _sse_response(*_sse_text("答复"))

    with _roles_on(app, handler):
        _post_coord_stream(client, h_admin1, gid, {"text": "问题"})
        msgs = _wait_messages(client, h_admin1, gid, 2)
    user_id = next(m for m in msgs if m["role"] == "user")["id"]
    # 删除当前用户的 Agent 配置，模拟「角色开启但未配置」
    admin1_id = _me(client, h_admin1)["id"]
    with app.state.session_factory() as db:
        db.execute(delete(AgentConfig).where(AgentConfig.user_id == admin1_id))
        db.commit()
    app.state.settings.llm_agents_enabled = True
    try:
        r = client.post(
            f"/api/v1/goals/{gid}/coordinator/messages/{user_id}/edit-resend",
            headers=h_admin1, json={"text": "改一下"},
        )
    finally:
        app.state.settings.llm_agents_enabled = False
    assert r.status_code == 409 and "AGENT_NOT_CONFIGURED" in r.text
