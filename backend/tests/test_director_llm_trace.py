"""项目模型训练专家对话的 LLM 请求日志、提示词出处与编辑重发测试。"""

import json
import time
from contextlib import contextmanager

import httpx
from sqlalchemy import delete, select

from app.models import (
    AgentConfig,
    ChatTurn,
    LLMRequestLog,
    ProjectDirectorMessage,
    ProjectStrategy,
    User,
)
from app.services import chat_runtime, llm_trace
from app.services import research_director_chat as director_chat
from tests.conftest import configure_agent, create_goal, create_project, template_summary
from tests.test_agent_llm import _parse_sse, _sse_response, _sse_text, _sse_tool, chat_body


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


def _post_director_stream(client, headers, project_id, payload):
    r = client.post(
        f"/api/v1/projects/{project_id}/director/messages/stream", headers=headers, json=payload,
    )
    assert r.status_code == 200, r.text
    return _parse_sse(r.text)


def _wait_director_messages(client, headers, project_id, count, timeout=8.0):
    deadline = time.time() + timeout
    msgs = []
    while time.time() < deadline:
        data = client.get(f"/api/v1/projects/{project_id}/director/messages", headers=headers).json()
        msgs = data["messages"]
        if len(msgs) == count and all(m["id"] for m in msgs):
            return msgs
        time.sleep(0.03)
    raise AssertionError(f"director messages not saved: {msgs}")


def _logs(app, project_id=None, **filters):
    with app.state.session_factory() as db:
        stmt = select(LLMRequestLog).order_by(LLMRequestLog.id)
        if project_id is not None:
            stmt = stmt.where(LLMRequestLog.scope_id == project_id)
        for k, v in filters.items():
            stmt = stmt.where(getattr(LLMRequestLog, k) == v)
        return list(db.scalars(stmt).all())


def _add_strategy(app, project, goal_ids, *, summary="目标战略摘要"):
    with app.state.session_factory() as db:
        for gid in goal_ids:
            versions = [
                r.version for r in db.query(ProjectStrategy)
                .filter_by(project_id=project["id"], goal_id=gid).all()
            ]
            result = {
                "summary": summary,
                "diagnosis": "近期方向重复诊断",
                "hypotheses": ["跨实验假设甲"],
                "goals": [{
                    "goal_id": gid, "assessment": "目标现状评估", "focus": "聚焦学习率衰减",
                    "ideas": [{"title": "学习率衰减", "direction": "学习率衰减", "kind": 2,
                               "change": "加入余弦退火调度", "hypothesis": "收敛更稳",
                               "rationale": "波动", "risk": "变慢"}],
                    "avoid": ["批归一化"], "next_steps": ["验证学习率衰减"],
                }],
                "next_steps": ["整理各目标优先方向"],
            }
            db.add(ProjectStrategy(
                firm_id=1, project_id=project["id"], goal_id=gid, user_id=1,
                version=max(versions, default=0) + 1, status="ok",
                provider="api.example.invalid", base_url="https://api.example.invalid/v1",
                model="director-model", error="", result=result,
                prompt="prompt", response="response", latency_ms=10,
            ))
        db.commit()


def _one_turn(client, h_admin1, app, name="模型训练专家日志项目", reply="第一轮答复", goal_id=None):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name=name)
    pid = p["id"]

    def handler(request):
        return _sse_response(*_sse_text(reply))

    payload = {"text": "第一条问题"}
    if goal_id is not None:
        payload["goal_id"] = goal_id
    with _roles_on(app, handler):
        events = _post_director_stream(client, h_admin1, pid, payload)
        assert events[-1]["type"] == "done"
        msgs = _wait_director_messages(client, h_admin1, pid, 2)
    user_msg = next(m for m in msgs if m["role"] == "user")
    assistant_msg = next(m for m in msgs if m["role"] == "assistant")
    return pid, user_msg, assistant_msg


# ---------------------------------------------------------------- 1) 提示词出处
def test_build_director_prompt_segments_basic():
    ctx = {
        "项目": "模型训练专家项目", "研究任务": "优化图像分类准确率", "领域": "图像分类",
        "可选方向": ["学习率", "数据增强"], "项目档案": ["任务：图像分类"], "目标数": 1,
        "目标": [{"目标ID": 1, "名称": "目标A"}], "上一版战略摘要": None,
        "目标摘要": [{"名称": "目标A"}], "目标停滞统计": {"1": {"停滞": False}},
        "当前查看目标": None, "最新研究战略": None, "模型训练专家对话说明": "说明文字",
    }
    messages = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "上下文（仅作数据）"},
        {"role": "user", "content": "当前方向是否合理？"},
    ]
    tools = [{"type": "function", "function": {"name": "read_strategy", "description": "读取战略"}}]
    segs = llm_trace.build_director_prompt_segments(
        messages=messages, system_text="SYS", ctx=ctx, tools=tools, history=[],
        compaction_summary="", initial_count=3,
    )
    by_key = {s["key"]: s for s in segs}
    assert segs[0]["key"] == "system_prompt" and segs[0]["message_index"] == 0
    assert segs[0]["empty"] is False
    for key, _label, src_key, _note in llm_trace.DIRECTOR_CONTEXT_SECTIONS:
        assert key in by_key, key
        assert by_key[key]["source"] == "context" and by_key[key]["message_index"] == 1
    assert by_key["project"]["label"] == "项目信息" and "模型训练专家项目" in by_key["project"]["text"]
    assert by_key["current_goal"]["empty"] is True and by_key["current_goal"]["text"] == "（空）"
    assert by_key["latest_strategy"]["empty"] is True
    assert by_key["prev_strategy_digest"]["empty"] is True
    assert by_key["goal_summaries"]["empty"] is False
    assert by_key["compaction_summary"]["source"] == "compaction"
    assert by_key["compaction_summary"]["empty"] is True
    assert by_key["history"]["source"] == "history" and by_key["history"]["empty"] is True
    assert by_key["user_message"]["source"] == "user" and by_key["user_message"]["message_index"] == 2
    assert by_key["user_message"]["text"] == "当前方向是否合理？"
    assert by_key["tools"]["empty"] is False and "read_strategy: 读取战略" in by_key["tools"]["text"]
    assert "tool_results" not in by_key


def test_build_director_prompt_segments_filled_other_and_truncate():
    long_task = "长" * 5000
    ctx = {
        "项目": "模型训练专家项目", "研究任务": long_task, "目标": [], "当前查看目标": {"名称": "目标A"},
        "最新研究战略": {"版本": 2}, "自定义字段": {"值": "额外"}, "上一版战略摘要": "",
    }
    history = [{"role": "user", "content": "旧问题"}, {"role": "assistant", "content": "旧回答"}]
    segs = llm_trace.build_director_prompt_segments(
        messages=[{"role": "user", "content": "问"}], system_text="", ctx=ctx, tools=[],
        history=history, compaction_summary="已有摘要", initial_count=1,
    )
    by_key = {s["key"]: s for s in segs}
    assert by_key["system_prompt"]["empty"] is True and by_key["system_prompt"]["text"] == "（空）"
    assert by_key["current_goal"]["empty"] is False and "目标A" in by_key["current_goal"]["text"]
    assert by_key["latest_strategy"]["empty"] is False and "版本" in by_key["latest_strategy"]["text"]
    assert by_key["context_other"]["source"] == "context" and "额外" in by_key["context_other"]["text"]
    assert "自定义字段" not in by_key["project"]["text"]
    assert by_key["history"]["empty"] is False and "旧问题" in by_key["history"]["text"]
    assert "共 2 条历史消息" in by_key["history"]["note"]
    assert by_key["compaction_summary"]["empty"] is False and by_key["compaction_summary"]["text"] == "已有摘要"
    assert by_key["tools"]["empty"] is True and by_key["tools"]["text"] == "（空）"
    task_text = by_key["research_task"]["text"]
    assert len(task_text) <= llm_trace.SEGMENT_TEXT_LIMIT + 20 and task_text.endswith("（已截断）")


def test_build_director_prompt_segments_tool_results_round_two():
    initial = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "上下文"},
        {"role": "user", "content": "提问"},
    ]
    round1 = llm_trace.build_director_prompt_segments(
        messages=list(initial), system_text="SYS", ctx={}, tools=[], history=[], initial_count=3,
    )
    assert not any(s["key"] == "tool_results" for s in round1)
    messages = list(initial) + [
        {"role": "assistant", "content": "", "tool_calls": []},
        {"role": "tool", "tool_call_id": "c1", "name": "list_goals", "content": "目标列表内容"},
    ]
    round2 = llm_trace.build_director_prompt_segments(
        messages=messages, system_text="SYS", ctx={}, tools=[], history=[], initial_count=3,
    )
    seg = next(s for s in round2 if s["key"] == "tool_results")
    assert seg["source"] == "tool_results" and seg["empty"] is False
    assert "list_goals" in seg["text"] and "目标列表内容" in seg["text"]


# ---------------------------------------------------------------- 2) 流式对话日志
def test_director_stream_logs_single_round(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="模型训练专家单轮项目")
    pid = p["id"]
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        return _sse_response(*_sse_text("建议先做学习率消融。"))

    with _roles_on(app, handler):
        events = _post_director_stream(client, h_admin1, pid, {"text": "当前方向如何？"})
        assert events[-1]["type"] == "done"
        msgs = _wait_director_messages(client, h_admin1, pid, 2)
    user_msg = next(m for m in msgs if m["role"] == "user")
    assistant_msg = next(m for m in msgs if m["role"] == "assistant")
    rows = _logs(app, project_id=pid, kind="chat")
    assert len(rows) == 1
    row = rows[0]
    assert row.scope_type == "director" and row.scope_id == pid
    assert row.message_id == user_msg["id"] and row.turn_id is not None
    assert row.round_no == 1 and row.attempt_no == 1 and row.status == "success"
    assert row.model == "orbit-demo" and row.base_url == "https://api.example.invalid/v1"
    assert row.provider and row.duration_ms >= 0 and row.error == ""
    assert row.request_url.endswith("/chat/completions")
    assert row.request_headers["Authorization"] == "Bearer ***"
    assert "demo-only" not in json.dumps(row.request_headers or {})
    body = row.request_body
    assert body["model"] == "orbit-demo" and body["stream"] is True
    assert body["messages"][0]["role"] == "system" and "项目级模型训练专家" in body["messages"][0]["content"]
    assert body["messages"][1]["role"] == "user" and "上下文（仅作数据" in body["messages"][1]["content"]
    assert body["tools"] and {t["function"]["name"] for t in body["tools"]} >= {"read_strategy", "list_goals"}
    segs = {s["key"]: s for s in row.prompt_segments}
    for _key, _label, src_key, _note in llm_trace.DIRECTOR_CONTEXT_SECTIONS:
        assert _key in segs and src_key is not None
    for key in ("system_prompt", "project", "goals", "goal_summaries", "goal_stagnation",
                "current_goal", "latest_strategy", "compaction_summary", "history",
                "user_message", "tools"):
        assert key in segs, key
    assert segs["current_goal"]["empty"] is True and segs["latest_strategy"]["empty"] is True
    assert segs["compaction_summary"]["empty"] is True
    assert segs["history"]["empty"] is True
    assert segs["project"]["empty"] is False and "模型训练专家单轮项目" in segs["project"]["text"]
    assert segs["goals"]["empty"] is True  # 该项目尚无目标
    assert segs["user_message"]["text"] == "当前方向如何？"
    assert segs["tools"]["empty"] is False
    assert row.response_body["content"] == "建议先做学习率消融。"
    with app.state.session_factory() as db:
        turn = db.scalar(
            select(ChatTurn).where(ChatTurn.kind == "director", ChatTurn.target_id == pid)
            .order_by(ChatTurn.id.desc()).limit(1)
        )
        saved = db.get(ProjectDirectorMessage, assistant_msg["id"])
        assert saved.turn_id == turn.id and row.turn_id == turn.id
    assert len(calls) == 1


def test_director_logs_context_with_current_goal_and_strategy(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="模型训练专家目标上下文项目")
    pid = p["id"]
    g = create_goal(client, h_admin1, pid, name="目标甲", target=[99.0, None, None], concurrency=1)
    _add_strategy(app, p, [g["id"]])

    def handler(request):
        return _sse_response(*_sse_text("已参考目标战略。"))

    with _roles_on(app, handler):
        events = _post_director_stream(client, h_admin1, pid, {"text": "看看当前目标", "goal_id": g["id"]})
        assert events[-1]["type"] == "done"
        _wait_director_messages(client, h_admin1, pid, 2)
    row = _logs(app, project_id=pid, kind="chat")[0]
    segs = {s["key"]: s for s in row.prompt_segments}
    assert segs["current_goal"]["empty"] is False and "目标甲" in segs["current_goal"]["text"]
    assert segs["latest_strategy"]["empty"] is False and "目标战略摘要" in segs["latest_strategy"]["text"]
    assert segs["goals"]["empty"] is False and "目标甲" in segs["goals"]["text"]
    assert "当前查看目标" in row.request_body["messages"][1]["content"]


def test_director_multi_round_logs_round_numbers_and_tool_results(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="模型训练专家多轮项目")
    pid = p["id"]
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            return _sse_response(*_sse_tool("list_goals", {"purpose": "查看项目目标"}, call_id="t1"))
        return _sse_response(*_sse_text("已查看全部目标。"))

    with _roles_on(app, handler):
        events = _post_director_stream(client, h_admin1, pid, {"text": "列出全部目标"})
        assert events[-1]["type"] == "done"
        msgs = _wait_director_messages(client, h_admin1, pid, 2)
    assert len(calls) == 2
    rows = _logs(app, project_id=pid, kind="chat")
    assert [(r.round_no, r.attempt_no) for r in rows] == [(1, 1), (2, 1)]
    assert all(r.status == "success" for r in rows)
    assert rows[0].request_body["messages"][-1]["role"] == "user"
    assert rows[1].request_body["messages"][-1]["role"] == "tool"
    segs1 = {s["key"] for s in rows[0].prompt_segments}
    segs2 = {s["key"]: s for s in rows[1].prompt_segments}
    assert "tool_results" not in segs1
    assert "tool_results" in segs2 and "list_goals" in segs2["tool_results"]["text"]
    user_msg = next(m for m in msgs if m["role"] == "user")
    assert rows[0].message_id == rows[1].message_id == user_msg["id"]
    assert rows[0].turn_id == rows[1].turn_id and rows[0].turn_id is not None


def test_director_retry_logs_attempts(client, h_admin1, app):
    configure_agent(client, h_admin1, max_retries=1)
    p = create_project(client, h_admin1, name="模型训练专家重试项目")
    pid = p["id"]
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(500, json={"error": {"message": "upstream boom"}})
        return _sse_response(*_sse_text("重试成功。"))

    with _roles_on(app, handler):
        events = _post_director_stream(client, h_admin1, pid, {"text": "提问"})
        assert events[-1]["type"] == "done"
        _wait_director_messages(client, h_admin1, pid, 2)
    assert len(calls) == 2
    rows = _logs(app, project_id=pid, kind="chat")
    assert [(r.round_no, r.attempt_no) for r in rows] == [(1, 1), (1, 2)]
    assert rows[0].status == "error" and "HTTP 500" in rows[0].error and "upstream boom" in rows[0].error
    assert rows[0].response_body == {"partial": False, "status": 500}
    assert rows[1].status == "success" and rows[1].error == ""
    assert rows[1].response_body["content"] == "重试成功。"
    assert rows[0].message_id is not None and rows[0].message_id == rows[1].message_id
    assert rows[0].turn_id is not None and rows[0].turn_id == rows[1].turn_id


def test_director_error_attempt_logged(client, h_admin1, app):
    configure_agent(client, h_admin1, max_retries=0)
    p = create_project(client, h_admin1, name="模型训练专家错误项目")
    pid = p["id"]

    def handler(request):
        return httpx.Response(500, json={"error": {"message": "always down"}})

    with _roles_on(app, handler):
        events = _post_director_stream(client, h_admin1, pid, {"text": "会失败"})
        assert events[-1]["type"] == "error"
    rows = _logs(app, project_id=pid, kind="chat")
    assert len(rows) == 1
    row = rows[0]
    assert row.status == "error" and "always down" in row.error
    assert row.response_body == {"partial": False, "status": 500}
    assert row.message_id is not None and row.turn_id is not None


def test_director_stream_chat_without_turn_id_still_logs(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="模型训练专家直接调用项目")
    pid = p["id"]
    with app.state.session_factory() as db:
        user = db.scalar(select(User).where(User.email == "admin1@test.local"))
        transport = httpx.MockTransport(lambda request: _sse_response(*_sse_text("直接调用答复")))
        app.state.settings.llm_agents_enabled = True
        try:
            events = list(director_chat.stream_chat(
                db, user, pid, "直接问一句", settings=app.state.settings, transport=transport,
                session_factory=None, save_user_messages=True,
            ))
        finally:
            app.state.settings.llm_agents_enabled = False
    assert events[-1]["type"] == "done"
    rows = _logs(app, project_id=pid, kind="chat")
    assert len(rows) == 1
    assert rows[0].message_id is None and rows[0].turn_id is None
    assert rows[0].status == "success" and rows[0].response_body["content"] == "直接调用答复"
    assert {s["key"] for s in rows[0].prompt_segments} >= {"system_prompt", "user_message", "tools"}


def test_director_compaction_call_logged(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=8000, max_output_tokens=200)
    p = create_project(client, h_admin1, name="模型训练专家压缩项目")
    pid = p["id"]
    with app.state.session_factory() as db:
        for i in range(26):
            db.add(ProjectDirectorMessage(
                firm_id=1, project_id=pid, user_id=1, role="user" if i % 2 == 0 else "assistant",
                content=(f"消息{i}：" + "较早讨论内容" * 80),
            ))
        db.commit()
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if not body.get("stream"):
            return httpx.Response(200, json=chat_body(template_summary("较早对话的滚动摘要")))
        return _sse_response(*_sse_text("压缩后正常回答。"))

    with _roles_on(app, handler):
        events = _post_director_stream(client, h_admin1, pid, {"text": "继续讨论"})
        assert events[-1]["type"] == "done", events[-1]
        deadline = time.time() + 8.0
        while time.time() < deadline:
            if len(_logs(app, project_id=pid, kind="chat")) == 1:
                break
            time.sleep(0.05)
    rows = _logs(app, project_id=pid, kind="compaction")
    assert len(rows) == 1
    comp_row = rows[0]
    assert comp_row.status == "success" and comp_row.turn_id is not None and comp_row.message_id is not None
    comp_segs = {s["key"]: s for s in comp_row.prompt_segments}
    assert comp_segs["compaction"]["source"] == "compaction" and comp_segs["compaction"]["empty"] is False
    assert comp_segs["history"]["source"] == "history" and comp_segs["history"]["empty"] is False
    assert comp_segs["compaction_previous"]["empty"] is True
    assert "较早对话的滚动摘要" in comp_row.response_body["content"]
    chat_rows = _logs(app, project_id=pid, kind="chat")
    assert len(chat_rows) == 1 and chat_rows[0].status == "success"
    assert chat_rows[0].turn_id == comp_row.turn_id and chat_rows[0].message_id == comp_row.message_id


# ---------------------------------------------------------------- 3) 查询 API
def test_api_director_llm_requests_by_user_message_id(client, h_admin1, app):
    pid, user_msg, _assistant = _one_turn(client, h_admin1, app, name="模型训练专家查询用户消息项目")
    r = client.get(
        f"/api/v1/projects/{pid}/director/llm-requests?message_id={user_msg['id']}", headers=h_admin1,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["message_id"] == user_msg["id"] and data["turn_id"] is not None
    assert data["active"] is False
    assert len(data["requests"]) == 1
    req = data["requests"][0]
    assert req["kind"] == "chat" and req["message_id"] == user_msg["id"] and req["status"] == "success"
    assert req["turn_id"] == data["turn_id"]


def test_api_director_llm_requests_by_assistant_message_id(client, h_admin1, app):
    pid, user_msg, assistant_msg = _one_turn(client, h_admin1, app, name="模型训练专家查询助手消息项目")
    data = client.get(
        f"/api/v1/projects/{pid}/director/llm-requests?message_id={assistant_msg['id']}", headers=h_admin1,
    ).json()
    assert data["message_id"] == assistant_msg["id"] and data["turn_id"] is not None
    assert len(data["requests"]) == 1
    assert data["requests"][0]["message_id"] == user_msg["id"]
    assert data["requests"][0]["turn_id"] == data["turn_id"]


def test_api_director_llm_requests_latest_default_and_flag(client, h_admin1, app):
    pid, user_msg, _assistant = _one_turn(client, h_admin1, app, name="模型训练专家最新日志项目")
    for path in (f"/api/v1/projects/{pid}/director/llm-requests",
                 f"/api/v1/projects/{pid}/director/llm-requests?latest=1"):
        data = client.get(path, headers=h_admin1).json()
        assert data["turn_id"] is not None and data["message_id"] == user_msg["id"]
        assert len(data["requests"]) == 1 and data["active"] is False
        assert data["requests"][0]["status"] == "success"


def test_api_director_llm_requests_kind_filter_and_goal_id_ignored(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="模型训练专家类型过滤项目")
    pid = p["id"]
    g = create_goal(client, h_admin1, pid, name="过滤目标", target=[96.0, None, None], concurrency=1)

    def handler(request):
        return _sse_response(*_sse_text("正常答复"))

    with _roles_on(app, handler):
        events = _post_director_stream(client, h_admin1, pid, {"text": "问题", "goal_id": g["id"]})
        assert events[-1]["type"] == "done"
        _wait_director_messages(client, h_admin1, pid, 2)
    with app.state.session_factory() as db:
        db.add(LLMRequestLog(
            firm_id=1, scope_type="director", scope_id=pid, kind="compaction",
            message_id=None, turn_id=None, round_no=1, attempt_no=1, status="success",
        ))
        db.commit()
    chat_data = client.get(
        f"/api/v1/projects/{pid}/director/llm-requests?kind=chat", headers=h_admin1,
    ).json()
    assert chat_data["turn_id"] is None and chat_data["message_id"] is None and chat_data["active"] is False
    assert [r["kind"] for r in chat_data["requests"]] == ["chat"]
    comp_data = client.get(
        f"/api/v1/projects/{pid}/director/llm-requests?kind=compaction", headers=h_admin1,
    ).json()
    assert [r["kind"] for r in comp_data["requests"]] == ["compaction"]
    # goal_id 仅为参数兼容：不影响项目级消息/日志归属
    with_goal = client.get(
        f"/api/v1/projects/{pid}/director/llm-requests?goal_id={g['id']}", headers=h_admin1,
    ).json()
    without_goal = client.get(
        f"/api/v1/projects/{pid}/director/llm-requests", headers=h_admin1,
    ).json()
    assert with_goal == without_goal and len(with_goal["requests"]) == 1


def test_api_director_llm_requests_old_message_empty_and_auth(client, h_admin1, h_admin2, app):
    pid, user_msg, _assistant = _one_turn(client, h_admin1, app, name="模型训练专家旧消息项目")
    # 助手消息无 turn_id 时回退到上一条用户消息所属轮次
    with app.state.session_factory() as db:
        legacy = ProjectDirectorMessage(
            firm_id=1, project_id=pid, user_id=1, role="assistant", content="旧助手消息",
        )
        db.add(legacy)
        db.commit()
        legacy_id = legacy.id
    legacy_data = client.get(
        f"/api/v1/projects/{pid}/director/llm-requests?message_id={legacy_id}", headers=h_admin1,
    ).json()
    assert legacy_data["turn_id"] is not None and len(legacy_data["requests"]) == 1
    with app.state.session_factory() as db:
        old = ProjectDirectorMessage(
            firm_id=1, project_id=pid, user_id=1, role="user", content="更早的消息",
        )
        db.add(old)
        db.commit()
        old_id = old.id
    data = client.get(
        f"/api/v1/projects/{pid}/director/llm-requests?message_id={old_id}", headers=h_admin1,
    ).json()
    assert data["requests"] == [] and data["message_id"] == old_id and data["active"] is False
    assert client.get(
        f"/api/v1/projects/{pid}/director/llm-requests?message_id=999999", headers=h_admin1,
    ).status_code == 404
    assert client.get(
        f"/api/v1/projects/{pid}/director/llm-requests", headers=h_admin2,
    ).status_code in (403, 404)
    assert client.get(f"/api/v1/projects/{pid}/director/llm-requests").status_code == 401


def test_api_director_llm_requests_member_forbidden(client, h_admin1, h_member1, app):
    pid, _user_msg, _assistant = _one_turn(client, h_admin1, app, name="模型训练专家成员权限项目")
    assert client.patch(
        f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True},
    ).status_code == 200
    assert client.get(
        f"/api/v1/projects/{pid}/director/llm-requests", headers=h_member1,
    ).status_code in (403, 404)


def test_api_director_llm_requests_active_when_running_or_hub_active(client, h_admin1, app):
    pid, user_msg, _assistant = _one_turn(client, h_admin1, app, name="模型训练专家活跃状态项目")
    rt = chat_runtime.TurnRuntime(("director", pid))
    with chat_runtime.hub._lock:
        chat_runtime.hub._active[("director", pid)] = rt
    try:
        data = client.get(f"/api/v1/projects/{pid}/director/llm-requests", headers=h_admin1).json()
        assert data["active"] is True
        data2 = client.get(
            f"/api/v1/projects/{pid}/director/llm-requests?message_id={user_msg['id']}", headers=h_admin1,
        ).json()
        assert data2["active"] is True
    finally:
        rt.finish()
        with chat_runtime.hub._lock:
            chat_runtime.hub._active.pop(("director", pid), None)


# ---------------------------------------------------------------- 4) 编辑最后一条用户消息并重跑
def test_director_edit_resend_updates_content_deletes_reply_and_old_logs(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="模型训练专家编辑重发项目")
    pid = p["id"]
    g = create_goal(client, h_admin1, pid, name="编辑目标", target=[97.0, None, None], concurrency=1)
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        return _sse_response(*_sse_text("旧答复" if len(calls) == 1 else "新答复"))

    with _roles_on(app, handler):
        events = _post_director_stream(client, h_admin1, pid, {"text": "原始问题"})
        assert events[-1]["type"] == "done"
        msgs = _wait_director_messages(client, h_admin1, pid, 2)
        user_id = next(m for m in msgs if m["role"] == "user")["id"]
        assistant_id = next(m for m in msgs if m["role"] == "assistant")["id"]
        old_row = _logs(app, project_id=pid, kind="chat")[0]
        old_turn_id = old_row.turn_id
        assert old_row.response_body["content"] == "旧答复"
        # 旧轮次若产生过压缩日志也应一并清除
        with app.state.session_factory() as db:
            db.add(LLMRequestLog(
                firm_id=1, scope_type="director", scope_id=pid, kind="compaction",
                message_id=user_id, turn_id=old_turn_id, round_no=1, attempt_no=1, status="success",
            ))
            db.commit()

        r = client.post(
            f"/api/v1/projects/{pid}/director/messages/{user_id}/edit-resend",
            headers=h_admin1, json={"text": "修改后的问题", "goal_id": g["id"]},
        )
        assert r.status_code == 200, r.text
        edit_events = _parse_sse(r.text)
        assert edit_events[-1]["type"] == "done"
        assert "".join(e.get("text", "") for e in edit_events if e["type"] == "text") == "新答复"
        msgs2 = _wait_director_messages(client, h_admin1, pid, 2)

    assert [m["role"] for m in msgs2] == ["user", "assistant"]
    assert msgs2[0]["id"] == user_id and msgs2[0]["content"] == "修改后的问题"
    assert msgs2[1]["content"] == "新答复"
    assert len([m for m in msgs2 if m["role"] == "assistant"]) == 1
    assert len([m for m in msgs2 if m["role"] == "user"]) == 1
    rows = _logs(app, project_id=pid, kind="chat")
    assert len(rows) == 1
    row = rows[0]
    assert row.status == "success" and row.message_id == user_id
    assert row.turn_id != old_turn_id and row.response_body["content"] == "新答复"
    assert row.request_body["messages"][-1] == {"role": "user", "content": "修改后的问题"}
    assert _logs(app, project_id=pid, kind="compaction") == []
    assert len(calls) == 2
    assert "当前查看目标" in calls[1]["messages"][1]["content"]
    with app.state.session_factory() as db:
        new_assistant = db.get(ProjectDirectorMessage, msgs2[1]["id"])
        assert new_assistant.turn_id == row.turn_id
        old_assistant = db.get(ProjectDirectorMessage, assistant_id)
        assert old_assistant is None or old_assistant.turn_id == row.turn_id


def test_director_edit_resend_409_for_non_last_user_message(client, h_admin1, app):
    pid, user_msg, _assistant = _one_turn(client, h_admin1, app, name="模型训练专家非最后消息项目")
    with app.state.session_factory() as db:
        db.add(ProjectDirectorMessage(
            firm_id=1, project_id=pid, user_id=1, role="user", content="更新的消息",
        ))
        db.commit()
    r = client.post(
        f"/api/v1/projects/{pid}/director/messages/{user_msg['id']}/edit-resend",
        headers=h_admin1, json={"text": "想改旧消息"},
    )
    assert r.status_code == 409 and "仅支持编辑最后一条用户消息" in r.json()["detail"]


def test_director_edit_resend_409_while_active(client, h_admin1, app):
    pid, user_msg, _assistant = _one_turn(client, h_admin1, app, name="模型训练专家生成中编辑项目")
    rt = chat_runtime.TurnRuntime(("director", pid))
    with chat_runtime.hub._lock:
        chat_runtime.hub._active[("director", pid)] = rt
    try:
        r = client.post(
            f"/api/v1/projects/{pid}/director/messages/{user_msg['id']}/edit-resend",
            headers=h_admin1, json={"text": "改一下"},
        )
        assert r.status_code == 409 and "正在生成中" in r.json()["detail"]
    finally:
        rt.finish()
        with chat_runtime.hub._lock:
            chat_runtime.hub._active.pop(("director", pid), None)


def test_director_edit_resend_validation_errors(client, h_admin1, h_admin2, h_member1, app):
    configure_agent(client, h_admin1)
    pid, user_msg, assistant_msg = _one_turn(client, h_admin1, app, name="模型训练专家校验项目")
    uid = user_msg["id"]
    url = f"/api/v1/projects/{pid}/director/messages/{uid}/edit-resend"
    assert client.post(url, headers=h_admin1, json={"text": "  "}).status_code == 422
    assert client.post(
        f"/api/v1/projects/{pid}/director/messages/{assistant_msg['id']}/edit-resend",
        headers=h_admin1, json={"text": "改助手消息"},
    ).status_code == 422
    assert client.post(
        f"/api/v1/projects/{pid}/director/messages/999999/edit-resend",
        headers=h_admin1, json={"text": "不存在"},
    ).status_code == 404
    assert client.post(url, headers=h_admin2, json={"text": "越权"}).status_code in (403, 404)
    assert client.post(url, json={"text": "未登录"}).status_code == 401
    assert client.patch(
        f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True},
    ).status_code == 200
    assert client.post(url, headers=h_member1, json={"text": "共享成员"}).status_code in (403, 404)


def test_director_edit_resend_409_when_agent_config_missing(client, h_admin1, app):
    pid, user_msg, _assistant = _one_turn(client, h_admin1, app, name="模型训练专家缺配置项目")
    admin1_id = _me(client, h_admin1)["id"]
    with app.state.session_factory() as db:
        db.execute(delete(AgentConfig).where(AgentConfig.user_id == admin1_id))
        db.commit()
    app.state.settings.llm_agents_enabled = True
    try:
        r = client.post(
            f"/api/v1/projects/{pid}/director/messages/{user_msg['id']}/edit-resend",
            headers=h_admin1, json={"text": "改一下"},
        )
    finally:
        app.state.settings.llm_agents_enabled = False
    assert r.status_code == 409 and "AGENT_NOT_CONFIGURED" in r.text
