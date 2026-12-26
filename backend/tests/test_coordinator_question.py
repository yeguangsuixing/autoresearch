"""协调者 Question Tool：ask_user 保存待回答问题、结束本轮，用户回答/新消息后清空。"""
import json

import httpx
from sqlalchemy import select

from app.models import AgentRun, Goal, GoalChatMessage, User
from app.services import coordinator
from tests.conftest import configure_agent
from tests.test_agent_llm import _sse_response, _sse_text
from tests.test_coordinator_stop import _goal


def _sse_tools(*calls, text=""):
    """构造一条带多个 tool_call 的流式响应：calls 为 (call_id, name, args) 列表。"""
    chunks = []
    if text:
        chunks.append({
            "id": "s", "object": "chat.completion.chunk", "model": "orbit-demo",
            "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}],
        })
    for index, (call_id, name, args) in enumerate(calls):
        chunks.append({
            "id": "s", "object": "chat.completion.chunk", "model": "orbit-demo",
            "choices": [{
                "index": 0,
                "delta": {"tool_calls": [{
                    "index": index, "id": call_id, "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
                }]},
                "finish_reason": None,
            }],
        })
    chunks.append({
        "id": "s", "object": "chat.completion.chunk", "model": "orbit-demo",
        "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
    })
    return chunks


ASK_ARGS = {
    "purpose": "确认评估口径",
    "questions": [
        {"question": "本轮以哪个测试集为准？", "options": [
            {"label": "基准测试集"}, {"label": "唤醒测试集", "description": "只看唤醒率"},
        ]},
        {"question": "最多跑几轮？"},
    ],
}


def _stream(app, gid, text="现在进展如何？", transport=None, **kwargs):
    owner_id = None
    events = []
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        owner_id = goal.project.owner_id
        user = db.get(User, owner_id)
        for ev in coordinator.stream_chat(
            db, user, gid, text, settings=app.state.settings,
            transport=transport or app.state.llm_transport,
            drain=lambda: [], claim_done=lambda: [], **kwargs,
        ):
            events.append(ev)
    return events, owner_id


def test_ask_user_saves_pending_and_ends_turn(app, client, h_admin1):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "提问落库项目")
    gid = g["id"]
    app.state.settings.llm_agents_enabled = True
    requests = []

    def handler(request):
        requests.append(json.loads(request.content.decode("utf-8")))
        if len(requests) == 1:
            return _sse_response(*_sse_tools(
                ("call_1", "read_plan", {"purpose": "确认计划"}),
                ("call_2", "ask_user", ASK_ARGS),
                text="我需要先确认两点：",
            ))
        return _sse_response(*_sse_text("不该走到这里"))

    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        events, _owner = _stream(app, gid)
        types = [e["type"] for e in events]
        assert types[-1] == "done", types
        assert "question" in types, types
        # 提问后不再请求模型：整轮只调用一次
        assert len(requests) == 1
        # 普通工具先执行，ask_user 放最后
        assert [e["name"] for e in events if e["type"] == "tool_call"] == ["read_plan", "ask_user"]
        question_ev = next(e for e in events if e["type"] == "question")
        assert [q["question"] for q in question_ev["questions"]] == ["本轮以哪个测试集为准？", "最多跑几轮？"]
        assert question_ev["purpose"] == "确认评估口径"
        done = events[-1]
        assert [q["id"] for q in done["pending_question"]["questions"]] == ["q1", "q2"]
        assert done["pending_question"]["created_at"]
        assert done["message"]["content"] == "我需要先确认两点："
        assert [t["name"] for t in done["message"]["tools"]] == ["read_plan", "ask_user"]

        with app.state.session_factory() as db:
            goal = db.get(Goal, gid)
            pending = goal.pending_question
            assert isinstance(pending, dict) and len(pending["questions"]) == 2
            assert pending["questions"][1]["options"] == []
            assert pending["purpose"] == "确认评估口径"
            assert pending["created_at"]
            msgs = db.scalars(
                select(GoalChatMessage).where(GoalChatMessage.goal_id == gid).order_by(GoalChatMessage.id)
            ).all()
            assert [m.role for m in msgs] == ["user", "assistant"]
            assert msgs[-1].content == "我需要先确认两点："
            assert [t["name"] for t in msgs[-1].tools] == ["read_plan", "ask_user"]
            run = db.scalar(
                select(AgentRun).where(AgentRun.goal_id == gid, AgentRun.kind == "chat").order_by(AgentRun.id.desc())
            )
            assert run is not None and run.result.get("pending_question") is True
    finally:
        app.state.llm_agents_enabled = False
        app.state.llm_transport = None


def test_tools_after_ask_user_not_executed(app, client, h_admin1):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "提问终止项目")
    gid = g["id"]
    app.state.settings.llm_agents_enabled = True
    requests = []

    def handler(request):
        requests.append(1)
        if len(requests) == 1:
            # ask_user 写在最前，后面还有普通工具与第二个 ask_user：后两者都不应执行
            return _sse_response(*_sse_tools(
                ("call_1", "ask_user", ASK_ARGS),
                ("call_2", "read_plan", {"purpose": "读取当前计划"}),
                ("call_3", "ask_user", {"purpose": "再问一次", "questions": [{"question": "还有吗？"}]}),
            ))
        return _sse_response(*_sse_text("不该走到这里"))

    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        events, _owner = _stream(app, gid)
        assert len(requests) == 1
        assert [e["name"] for e in events if e["type"] == "tool_call"] == ["read_plan", "ask_user"]
        assert [e["type"] for e in events].count("question") == 1
        with app.state.session_factory() as db:
            goal = db.get(Goal, gid)
            assert goal.guide in (None, "")
            assert goal.pending_question["purpose"] == "确认评估口径"
    finally:
        app.state.llm_agents_enabled = False
        app.state.llm_transport = None


def test_new_user_message_clears_pending(app, client, h_admin1):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "清理待答项目")
    gid = g["id"]
    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(lambda request: _sse_response(*_sse_text("好的，按基准测试集来")))
    try:
        with app.state.session_factory() as db:
            goal = db.get(Goal, gid)
            goal.pending_question = {
                "questions": [{"id": "q1", "question": "本轮以哪个测试集为准？", "options": []}],
                "purpose": "确认评估口径", "created_at": "2026-12-24 20:00:00",
            }
            db.commit()
        events, _owner = _stream(app, gid, text="问题1：本轮以哪个测试集为准？\n回答：基准测试集")
        assert events[-1]["type"] == "done" and events[-1]["pending_question"] is None
        with app.state.session_factory() as db:
            assert db.get(Goal, gid).pending_question is None
    finally:
        app.state.llm_agents_enabled = False
        app.state.llm_transport = None


def test_auto_turn_expires_old_pending_and_can_ask(app, client, h_admin1):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "自动回合提问项目")
    gid = g["id"]
    app.state.settings.llm_agents_enabled = True
    existing = {
        "id": "q_old",
        "questions": [{"id": "q1", "question": "是否继续跑满 10 轮？", "options": []}],
        "purpose": "确认轮次", "created_at": "2026-12-24 19:00:00", "status": "pending",
    }
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.pending_question = existing
        db.commit()
    # 自动回合（无人发话）结束且没有重新提问：旧待答问题已过时，作废（reason=new_event）
    app.state.llm_transport = httpx.MockTransport(lambda request: _sse_response(*_sse_text("实验运行正常")))
    try:
        _events, _owner = _stream(app, gid, text="【平台自检】检查实验", user_message=False)
        with app.state.session_factory() as db:
            goal = db.get(Goal, gid)
            assert goal.pending_question is None
            last = goal.last_expired_question
            assert last["id"] == "q_old" and last["expired_reason"] == "new_event"
            assert last["questions"][0]["question"] == "是否继续跑满 10 轮？"
        # 自动回合里模型提问：同样保存待回答并结束
        app.state.llm_transport = httpx.MockTransport(
            lambda request: _sse_response(*_sse_tools(("call_1", "ask_user", ASK_ARGS)))
        )
        events, _owner = _stream(app, gid, text="【平台自检】检查实验", user_message=False)
        assert events[-1]["type"] == "done"
        assert events[-1]["pending_question"]["purpose"] == "确认评估口径"
        with app.state.session_factory() as db:
            assert db.get(Goal, gid).pending_question["purpose"] == "确认评估口径"
    finally:
        app.state.llm_agents_enabled = False
        app.state.llm_transport = None


def test_list_messages_returns_pending_for_restore(app, client, h_admin1):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "刷新恢复项目")
    gid = g["id"]
    pending = {
        "questions": [{"id": "q1", "question": "本轮以哪个测试集为准？", "options": [{"label": "基准测试集"}]}],
        "purpose": "确认评估口径", "created_at": "2026-12-24 20:05:00",
    }
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.pending_question = pending
        db.commit()
    r = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["pending_question"]["questions"][0]["question"] == "本轮以哪个测试集为准？"
    assert body["pending_question"]["purpose"] == "确认评估口径"
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.pending_question = None
        db.commit()
    cleared = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1).json()
    assert cleared["pending_question"] is None
