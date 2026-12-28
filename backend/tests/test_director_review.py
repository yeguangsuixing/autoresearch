"""模型训练专家（研究总监）复盘：解析、上下文、发送、执行、原样投递、API 与定时扫描。"""

import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select, update

from app.db.base import utcnow
from app.models import (
    CoordinatorNotice,
    CoordinatorTodo,
    DirectorReview,
    Experiment,
    Goal,
    GoalChatMessage,
    Hypothesis,
    OpsEvent,
    Project,
    User,
)
from app.services import agent, chat_runtime, director_review, notices
from tests.conftest import configure_agent, create_goal, create_project


# ---------------------------------------------------------------- helpers
def _chat_body(content: str, model: str = "mock-model") -> dict:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
    }


def _review_json(**overrides) -> dict:
    data = {
        "summary": "协调者窗口内派发了 3 个同方向实验，收益递减；还需补齐对照实验。",
        "findings": [
            {"title": "方向重复", "evidence": "实验 #2 与 #3 均为学习率衰减", "severity": "warn"},
            {"title": "缺少对照", "evidence": "实验 #3 无 control 关联", "severity": "critical"},
            {"title": "坏severity", "evidence": "应被归一化为 info", "severity": "big"},
        ],
        "suggestions": [
            {"priority": 2, "title": "减少重复方向", "action": "先核实方向台账再派发", "rationale": "收益递减", "expected_effect": "减少无效实验"},
            {"priority": 1, "title": "补控制变量实验", "action": "派发一个只改学习率的对照实验", "rationale": "当前无法归因", "expected_effect": "可归因"},
        ],
        "coordinator_message": "你最近连续派发了相似实验（#2/#3），请先核实结果并补一个控制变量实验。",
    }
    data.update(overrides)
    return data


def _make_goal(client, headers, *, name="复盘目标", state="研究中"):
    project = create_project(client, headers, name=name + "项目")
    goal = create_goal(client, headers, project["id"], name=name, target=[99.9, None, None], concurrency=1)
    with client.app.state.session_factory() as db:
        # Core UPDATE 绕过 notices.collect，避免生成额外平台事件干扰用例
        db.execute(update(Goal).where(Goal.id == goal["id"]).values(state=state))
        db.commit()
    return project["id"], goal["id"]


def _set_state(client, gid, state):
    with client.app.state.session_factory() as db:
        db.execute(update(Goal).where(Goal.id == gid).values(state=state))
        db.commit()


def _user_id(client, email="admin1@test.local"):
    with client.app.state.session_factory() as db:
        return db.scalar(select(User.id).where(User.email == email))


@pytest.fixture
def enable_roles(app):
    def enable():
        app.state.settings.llm_agents_enabled = True
    yield enable
    app.state.settings.llm_agents_enabled = False


@pytest.fixture
def install_transport(app):
    def install(handler):
        transport = httpx.MockTransport(handler)
        app.state.llm_transport = transport
        return transport

    yield install
    app.state.llm_transport = None


def _json_handler(payload: dict | str):
    content = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_chat_body(content))

    return handler


# ---------------------------------------------------------------- parse_review_response
def test_parse_review_response_standard_json_normalizes():
    data = _review_json()
    parsed = director_review.parse_review_response(json.dumps(data, ensure_ascii=False))
    assert parsed["summary"] == data["summary"]
    assert [f["severity"] for f in parsed["findings"]] == ["warn", "critical", "info"]
    # 建议按 priority 排序、重排为 1..N
    assert [s["title"] for s in parsed["suggestions"]] == ["补控制变量实验", "减少重复方向"]
    assert [s["priority"] for s in parsed["suggestions"]] == [1, 2]
    assert parsed["coordinator_message"] == data["coordinator_message"]


def test_parse_review_response_tolerates_fence_and_surrounding_text():
    data = _review_json(coordinator_message="【模型训练专家复盘】" + "请核实 #2。")
    fenced = "```json\n" + json.dumps(data, ensure_ascii=False) + "\n```"
    parsed = director_review.parse_review_response("这是说明文字。\n" + fenced + "\n以上。")
    assert parsed["summary"].startswith("协调者")
    # 模型自带的前缀会被去掉，避免发送时重复
    assert parsed["coordinator_message"] == "请核实 #2。"

    plain = "前文一些解释\n" + json.dumps(data, ensure_ascii=False) + "\n后文一些解释"
    parsed2 = director_review.parse_review_response(plain)
    assert parsed2["coordinator_message"] == "请核实 #2。"


def test_parse_review_response_limits_suggestions_and_raises_on_invalid():
    many = _review_json(suggestions=[
        {"priority": i, "title": f"建议{i}", "action": "做点什么", "rationale": "r", "expected_effect": "e"}
        for i in range(1, 9)
    ])
    parsed = director_review.parse_review_response(json.dumps(many, ensure_ascii=False))
    assert len(parsed["suggestions"]) == 5
    assert [s["priority"] for s in parsed["suggestions"]] == [1, 2, 3, 4, 5]

    with pytest.raises(ValueError):
        director_review.parse_review_response("完全不是 JSON")
    with pytest.raises(ValueError):
        director_review.parse_review_response("")
    with pytest.raises(ValueError):
        director_review.parse_review_response(json.dumps({"summary": "", "findings": [], "suggestions": [], "coordinator_message": ""}))


def test_system_prompt_covers_required_dimensions():
    prompt = director_review.REVIEW_SYSTEM_PROMPT
    for keyword in ("协调者行为质量", "实验设计与方法", "进度与方向", "沟通与闭环", "信息不足", "coordinator_message", "JSON"):
        assert keyword in prompt


# ---------------------------------------------------------------- build_review_context
def test_build_review_context_window_limits_and_history(client, h_admin1, app):
    pid, gid = _make_goal(client, h_admin1, name="上下文目标")
    now = utcnow()
    uid = _user_id(client)
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        # 消息：1 条窗口内 + 1 条窗口外近期 + 85 条很旧（最旧的几条应被 80 条上限裁掉）
        db.add(GoalChatMessage(firm_id=goal.firm_id, goal_id=gid, user_id=uid, role="user",
                               content="窗口内消息-WIN", created_at=now - timedelta(minutes=5)))
        db.add(GoalChatMessage(firm_id=goal.firm_id, goal_id=gid, user_id=uid, role="assistant",
                               content="窗口内助手回复-ASSIST", created_at=now - timedelta(minutes=4),
                               tools=[{"name": "get_experiments", "ok": True, "purpose": "查看实验", "summary": "3 个实验"}]))
        db.add(GoalChatMessage(firm_id=goal.firm_id, goal_id=gid, user_id=uid, role="user",
                               content="近期历史消息-OLD", created_at=now - timedelta(hours=2)))
        for i in range(85):
            db.add(GoalChatMessage(
                firm_id=goal.firm_id, goal_id=gid, user_id=uid, role="user",
                content=f"很旧的消息-{i}" + ("-EXCLUDED" if i == 84 else ""),
                created_at=now - timedelta(hours=3, minutes=i),
            ))
        # 窗口内实验与窗口外旧实验
        db.add(Experiment(
            firm_id=goal.firm_id, goal_id=gid, serial=1, kind=0, slot=0, state="completed",
            result="刷新最佳", metrics=[95.0, None, None], prev=[90.0, None, None],
            idea={"title": "余弦退火", "change": "加入余弦退火调度"},
            created_at=now - timedelta(minutes=20), finished_at=now - timedelta(minutes=10),
        ))
        db.add(Experiment(
            firm_id=goal.firm_id, goal_id=gid, serial=2, kind=1, slot=0, state="completed",
            result="未刷新最佳", metrics=[91.0, None, None],
            created_at=now - timedelta(hours=5), finished_at=now - timedelta(hours=4),
        ))
        db.add(Experiment(
            firm_id=goal.firm_id, goal_id=gid, serial=3, kind=2, slot=0, state="interrupted",
            result="中断", note="显存不足", created_at=now - timedelta(minutes=15),
            finished_at=now - timedelta(minutes=12),
        ))
        # 假设 / 待办
        db.add(Hypothesis(firm_id=goal.firm_id, goal_id=gid, code="H1", statement="余弦退火能稳定后期收敛"))
        db.add(CoordinatorTodo(firm_id=goal.firm_id, goal_id=gid, user_id=uid, content="补做学习率对照实验", status="pending", sort_id=1))
        # 此前专家复盘与已发送通知
        db.add(DirectorReview(
            firm_id=goal.firm_id, project_id=pid, goal_id=gid, trigger="scheduled", status="done",
            window_minutes=60, summary="上次复盘摘要-PREV", details={},
            coordinator_message="上次建议多关注学习率-PREVMSG", sent=True, model="m",
            created_at=now - timedelta(hours=2), finished_at=now - timedelta(hours=2),
        ))
        db.add(CoordinatorNotice(
            goal_id=gid, firm_id=goal.firm_id, text="【模型训练专家复盘】历史专家通知-PREVNOTICE",
            state="已回复", created_at=now - timedelta(hours=2),
        ))
        db.commit()
        goal = db.get(Goal, gid)
        ctx = director_review.build_review_context(db, goal.project, goal, window_minutes=60, now=now, settings=app.state.settings)

    assert len(ctx) <= director_review.CONTEXT_MAX_CHARS
    assert "窗口内消息-WIN" in ctx
    assert "窗口内助手回复-ASSIST" in ctx
    assert "工具调用" in ctx and "get_experiments" in ctx
    assert "近期历史消息-OLD" in ctx and "窗口外·历史" in ctx
    assert "很旧的消息-0-EXCLUDED" not in ctx
    assert "#1" in ctx and "余弦退火" in ctx and "刷新最佳" in ctx
    assert "#2" in ctx and "窗口外·历史" in ctx
    assert "显存不足" in ctx and "失败/中断实验" in ctx
    assert "H1" in ctx and "余弦退火能稳定后期收敛" in ctx
    assert "补做学习率对照实验" in ctx
    assert "上次复盘摘要-PREV" in ctx and "上次建议多关注学习率-PREVMSG" in ctx
    assert "历史专家通知-PREVNOTICE" in ctx
    assert "模型训练专家复盘" in ctx


def test_build_review_context_is_bounded(client, h_admin1, app):
    pid, gid = _make_goal(client, h_admin1, name="超长上下文")
    now = utcnow()
    uid = _user_id(client)
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        for i in range(80):
            db.add(GoalChatMessage(
                firm_id=goal.firm_id, goal_id=gid, user_id=uid, role="assistant",
                content=f"消息{i}" + "很长" * 1000, created_at=now - timedelta(minutes=1),
            ))
        db.commit()
        goal = db.get(Goal, gid)
        ctx = director_review.build_review_context(db, goal.project, goal, window_minutes=60, now=now)
    assert len(ctx) <= director_review.CONTEXT_MAX_CHARS
    assert "长度限制" in ctx or len(ctx) < director_review.CONTEXT_MAX_CHARS


# ---------------------------------------------------------------- send_to_coordinator
def test_send_to_coordinator_state_prefix_and_no_commit(client, h_admin1, app):
    pid, gid = _make_goal(client, h_admin1, name="发送中")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        notice = director_review.send_to_coordinator(db, goal, "  请核实实验 #1 的指标。  ")
        assert notice.id is not None
        assert notice.goal_id == gid and notice.firm_id == goal.firm_id
        assert notice.text == director_review.REVIEW_PREFIX + "请核实实验 #1 的指标。"
        assert notice.state == "排队中"
        # 未 commit：另一个会话/连接看不到该通知
        with app.state.session_factory() as db2:
            assert db2.scalar(select(CoordinatorNotice).where(CoordinatorNotice.id == notice.id)) is None
        db.commit()
    with app.state.session_factory() as db:
        assert db.get(CoordinatorNotice, notice.id) is not None

    _set_state(client, gid, "已暂停")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        n2 = director_review.send_to_coordinator(db, goal, "目标已暂停时的消息", prefix=director_review.DIRECTOR_PREFIX)
        assert n2.state == "仅记录"
        assert n2.text == director_review.DIRECTOR_PREFIX + "目标已暂停时的消息"
        with pytest.raises(ValueError):
            director_review.send_to_coordinator(db, goal, "   ")
        n3 = director_review.send_to_coordinator(db, goal, "长" * 5000)
        assert len(n3.text) <= len(director_review.REVIEW_PREFIX) + director_review.MAX_MESSAGE_CHARS
        assert "已截断" in n3.text


# ---------------------------------------------------------------- run_review
def test_run_review_success_sends_notice_and_records_done(client, h_admin1, app, enable_roles):
    pid, gid = _make_goal(client, h_admin1, name="成功复盘")
    configure_agent(client, h_admin1, model="deepseek-ai/DeepSeek-V3")
    enable_roles()
    transport = httpx.MockTransport(_json_handler(_review_json()))
    res = director_review.run_review(
        app.state.session_factory, app.state.settings,
        project_id=pid, goal_id=gid, trigger="manual", transport=transport,
    )
    assert res["started"] is True
    assert res["status"] == "done"
    assert res["sent"] is True
    assert res["notice_id"] is not None
    assert res["model"] == "deepseek-ai/DeepSeek-V3"
    assert res["summary"].startswith("协调者")
    assert res["details"]["findings"] and res["details"]["suggestions"]
    assert res["coordinator_message"] == _review_json()["coordinator_message"]
    assert res["finished_at"]

    with app.state.session_factory() as db:
        row = db.get(DirectorReview, res["id"])
        assert row.status == "done" and row.sent is True
        assert row.trigger == "manual" and row.window_minutes == 60
        notice = db.get(CoordinatorNotice, row.notice_id)
        assert notice.text == director_review.REVIEW_PREFIX + res["coordinator_message"]
        assert notice.state == "排队中"
        events = db.scalars(select(OpsEvent).where(OpsEvent.category == "strategy", OpsEvent.action == "director.review")).all()
        assert any(e.actor == "model_expert" and e.status == "ok" for e in events)


def test_run_review_empty_coordinator_message_skips_notice(client, h_admin1, app, enable_roles):
    pid, gid = _make_goal(client, h_admin1, name="无需打扰")
    configure_agent(client, h_admin1)
    enable_roles()
    transport = httpx.MockTransport(_json_handler(_review_json(coordinator_message="")))
    res = director_review.run_review(
        app.state.session_factory, app.state.settings,
        project_id=pid, goal_id=gid, trigger="scheduled", transport=transport,
    )
    assert res["started"] is True and res["status"] == "done"
    assert res["sent"] is False and res["notice_id"] is None
    assert res["coordinator_message"] == ""
    with app.state.session_factory() as db:
        assert db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid)).all() == []


def test_run_review_llm_failure_marks_failed_without_raise(client, h_admin1, app, enable_roles):
    pid, gid = _make_goal(client, h_admin1, name="失败复盘")
    configure_agent(client, h_admin1)
    enable_roles()

    def failing(request):
        return httpx.Response(500, json={"error": {"message": "upstream down"}})

    res = director_review.run_review(
        app.state.session_factory, app.state.settings,
        project_id=pid, goal_id=gid, trigger="manual", transport=httpx.MockTransport(failing),
    )
    assert res["started"] is True and res["status"] == "failed"
    assert res["error"] and "upstream" in res["error"].lower()
    assert res["sent"] is False
    with app.state.session_factory() as db:
        row = db.get(DirectorReview, res["id"])
        assert row.status == "failed" and row.error and row.finished_at is not None
        assert db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid)).all() == []

    # 非 JSON 回复同样写 failed，不抛异常
    res2 = director_review.run_review(
        app.state.session_factory, app.state.settings,
        project_id=pid, goal_id=gid, trigger="manual",
        transport=httpx.MockTransport(_json_handler("这不是 JSON")),
    )
    assert res2["started"] is True and res2["status"] == "failed" and res2["error"]


def test_run_review_skips_when_running_and_cleans_stale(client, h_admin1, app, enable_roles):
    pid, gid = _make_goal(client, h_admin1, name="并发复盘")
    configure_agent(client, h_admin1)
    enable_roles()
    now = utcnow()
    with app.state.session_factory() as db:
        existing = DirectorReview(
            firm_id=db.get(Goal, gid).firm_id, project_id=pid, goal_id=gid,
            trigger="manual", status="running", window_minutes=60, created_at=now - timedelta(minutes=1),
        )
        db.add(existing)
        db.commit()
        existing_id = existing.id
    called = {"n": 0}

    def handler(request):
        called["n"] += 1
        return httpx.Response(200, json=_chat_body(json.dumps(_review_json(), ensure_ascii=False)))

    res = director_review.run_review(
        app.state.session_factory, app.state.settings,
        project_id=pid, goal_id=gid, trigger="manual", transport=httpx.MockTransport(handler),
    )
    assert res["started"] is False and res["reason"] == "running"
    assert res["review"]["id"] == existing_id
    assert called["n"] == 0
    with app.state.session_factory() as db:
        assert len(db.scalars(select(DirectorReview).where(DirectorReview.goal_id == gid)).all()) == 1

    # 超过 15 分钟的 running 会被清理为 failed，随后可以正常启动新一轮
    with app.state.session_factory() as db:
        db.execute(update(DirectorReview).where(DirectorReview.id == existing_id)
                   .values(created_at=now - timedelta(minutes=30)))
        db.commit()
    res2 = director_review.run_review(
        app.state.session_factory, app.state.settings,
        project_id=pid, goal_id=gid, trigger="manual", transport=httpx.MockTransport(handler),
    )
    assert res2["started"] is True and res2["status"] == "done"
    assert called["n"] == 1
    with app.state.session_factory() as db:
        old = db.get(DirectorReview, existing_id)
        assert old.status == "failed" and "超时" in old.error


def test_run_review_manual_without_agent_config(client, h_admin1, app):
    # 默认 llm_agents_enabled=False：手动触发写 failed 行并说明，定时触发直接跳过不写噪音行
    pid, gid = _make_goal(client, h_admin1, name="未配置")
    res = director_review.run_review(
        app.state.session_factory, app.state.settings,
        project_id=pid, goal_id=gid, trigger="manual",
    )
    assert res["started"] is False and res["reason"] == "agent_not_configured"
    assert res["status"] == "failed" and "AGENT_NOT_CONFIGURED" in res["error"]
    with app.state.session_factory() as db:
        rows = db.scalars(select(DirectorReview).where(DirectorReview.goal_id == gid)).all()
        assert len(rows) == 1 and rows[0].status == "failed"

    res2 = director_review.run_review(
        app.state.session_factory, app.state.settings,
        project_id=pid, goal_id=gid, trigger="scheduled",
    )
    assert res2["started"] is False and res2["reason"] == "agent_not_configured"
    with app.state.session_factory() as db:
        assert len(db.scalars(select(DirectorReview).where(DirectorReview.goal_id == gid)).all()) == 1


def test_run_review_no_active_goal_and_goal_validation(client, h_admin1, app, enable_roles):
    pid, gid = _make_goal(client, h_admin1, name="无研究中", state="已暂停")
    configure_agent(client, h_admin1)
    enable_roles()
    res = director_review.run_review(app.state.session_factory, app.state.settings, project_id=pid, trigger="scheduled")
    assert res["started"] is False and res["reason"] == "no_active_goal"
    res2 = director_review.run_review(app.state.session_factory, app.state.settings, project_id=pid, goal_id=999999, trigger="manual")
    assert res2["started"] is False and res2["reason"] == "goal_not_found"


# ---------------------------------------------------------------- notices.deliver
@pytest.mark.parametrize("prefix", [director_review.REVIEW_PREFIX, director_review.DIRECTOR_PREFIX])
def test_deliver_director_notice_verbatim(client, h_admin1, app, monkeypatch, prefix):
    pid, gid = _make_goal(client, h_admin1, name="原样投递")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        db.add(CoordinatorNotice(goal_id=gid, firm_id=goal.firm_id,
                                 text=prefix + "请先核实实验 #1 再决定方向", state="排队中"))
        db.commit()
    jobs = []
    monkeypatch.setattr(agent, "sim_agent_ready", lambda *a: True)
    monkeypatch.setattr(chat_runtime, "coordinator_initial_params",
                        lambda goal_id, text, *a, **k: {"text": text, "tokens": []})
    monkeypatch.setattr(chat_runtime.hub, "submit_or_enqueue",
                        lambda key, fn, ctx, init: (jobs.append((key, ctx, init())), "created"))
    notices.deliver(app.state)
    assert len(jobs) == 1
    key, _ctx, params = jobs[0]
    assert key[0] == "coordinator" and key[1] == gid
    assert params["text"] == prefix + "请先核实实验 #1 再决定方向"
    assert "【平台事件" not in params["text"]


# ---------------------------------------------------------------- HTTP API
def test_api_post_review_requires_owner_and_config(client, h_admin1, h_member1, h_admin2, app, enable_roles):
    pid, gid = _make_goal(client, h_admin1, name="接口触发")
    configure_agent(client, h_admin1)
    enable_roles()
    # 非所有者不能触发（未共享项目不可见 -> 404；共享后非所有者 -> 403）
    r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_member1, json={})
    assert r.status_code == 404
    with app.state.session_factory() as db:
        db.execute(update(Project).where(Project.id == pid).values(share=True))
        db.commit()
    r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_member1, json={})
    assert r.status_code == 403
    r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_admin2, json={})
    assert r.status_code == 404

    calls = []

    def fake_start(session_factory, settings, **kwargs):
        calls.append(kwargs)
        return {"started": True, "reason": "", "review": {"id": 7, "project_id": pid, "goal_id": gid, "status": "running"}}

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(director_review, "start_review_async", fake_start)
    try:
        r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_admin1, json={"goal_id": gid, "force": True})
        assert r.status_code == 200, r.text
        assert r.json() == {"started": True, "review": {"id": 7, "project_id": pid, "goal_id": gid, "status": "running"}}
        assert calls and calls[0]["trigger"] == "manual" and calls[0]["goal_id"] == gid and calls[0]["project_id"] == pid

        # 未传 goal_id 时自动选「研究中」目标
        r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_admin1)
        assert r.status_code == 200, r.text
        assert calls[-1]["goal_id"] == gid

        # 已有 running：返回 started=false + 已有 review
        existing = {"id": 9, "project_id": pid, "goal_id": gid, "status": "running"}
        monkeypatch.setattr(director_review, "start_review_async",
                            lambda *a, **k: {"started": False, "reason": "running", "review": existing})
        r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_admin1, json={})
        assert r.status_code == 200 and r.json() == {"started": False, "reason": "running", "review": existing}

        # 指定不属于该项目的目标 -> 404
        r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_admin1, json={"goal_id": 999999})
        assert r.status_code == 404
    finally:
        monkeypatch.undo()

    # 未配置模型 -> 409
    app.state.settings.llm_agents_enabled = False
    r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_admin1, json={})
    assert r.status_code == 409 and "AGENT_NOT_CONFIGURED" in r.json()["detail"]


def test_api_post_review_no_active_goal_409(client, h_admin1, app, enable_roles):
    pid, gid = _make_goal(client, h_admin1, name="无研究中接口", state="已暂停")
    configure_agent(client, h_admin1)
    enable_roles()
    r = client.post(f"/api/v1/projects/{pid}/director/review", headers=h_admin1, json={})
    assert r.status_code == 409 and "研究中" in r.json()["detail"]


def test_api_get_reviews_filter_permission_and_order(client, h_admin1, h_member1, h_admin2, app):
    pid, gid1 = _make_goal(client, h_admin1, name="列表目标一")
    # 同一项目第二个目标
    goal2 = create_goal(client, h_admin1, pid, name="列表目标二", target=[99.9, None, None], concurrency=1)
    gid2 = goal2["id"]
    now = utcnow()
    with app.state.session_factory() as db:
        firm_id = db.get(Project, pid).firm_id
        db.add_all([
            DirectorReview(firm_id=firm_id, project_id=pid, goal_id=gid1, trigger="manual", status="done",
                           window_minutes=60, summary="r1", details={"suggestions": []}, coordinator_message="m1",
                           sent=True, notice_id=1, model="m", created_at=now - timedelta(minutes=3), finished_at=now - timedelta(minutes=2)),
            DirectorReview(firm_id=firm_id, project_id=pid, goal_id=gid2, trigger="scheduled", status="failed",
                           window_minutes=30, summary="", details={}, coordinator_message="", sent=False,
                           model="m", error="boom", created_at=now - timedelta(minutes=2), finished_at=now - timedelta(minutes=1)),
            DirectorReview(firm_id=firm_id, project_id=pid, goal_id=gid1, trigger="scheduled", status="done",
                           window_minutes=60, summary="r3", details={}, coordinator_message="", sent=False,
                           model="m", created_at=now - timedelta(minutes=1), finished_at=now),
        ])
        db.commit()

    r = client.get(f"/api/v1/projects/{pid}/director/reviews", headers=h_admin1)
    assert r.status_code == 200, r.text
    reviews = r.json()["reviews"]
    assert [x["summary"] for x in reviews] == ["r3", "", "r1"]
    assert reviews[0]["created_at"] and reviews[0]["finished_at"]
    assert set(reviews[0].keys()) >= {
        "id", "project_id", "goal_id", "trigger", "status", "window_minutes", "summary", "details",
        "coordinator_message", "sent", "notice_id", "model", "error", "created_at", "finished_at",
    }
    assert reviews[1]["error"] == "boom"

    r = client.get(f"/api/v1/projects/{pid}/director/reviews?goal_id={gid2}", headers=h_admin1)
    assert [x["goal_id"] for x in r.json()["reviews"]] == [gid2]
    r = client.get(f"/api/v1/projects/{pid}/director/reviews?limit=1", headers=h_admin1)
    assert len(r.json()["reviews"]) == 1

    # 权限：未共享时成员不可读；共享后成员可读，其他企业仍不可读
    r = client.get(f"/api/v1/projects/{pid}/director/reviews", headers=h_member1)
    assert r.status_code == 404
    with app.state.session_factory() as db:
        db.execute(update(Project).where(Project.id == pid).values(share=True))
        db.commit()
    r = client.get(f"/api/v1/projects/{pid}/director/reviews", headers=h_member1)
    assert r.status_code == 200
    r = client.get(f"/api/v1/projects/{pid}/director/reviews", headers=h_admin2)
    assert r.status_code == 404


# ---------------------------------------------------------------- due_goals 定时扫描
def test_due_goals_interval_running_agent_and_state(client, h_admin1, app, enable_roles):
    pid, gid = _make_goal(client, h_admin1, name="定时扫描")
    configure_agent(client, h_admin1)
    enable_roles()
    now = utcnow()
    with app.state.session_factory() as db:
        assert (pid, gid) in director_review.due_goals(
            db, interval_seconds=3600, settings=app.state.settings, now=now,
        )
        goal = db.get(Goal, gid)
        # 近期 running 复盘：跳过
        row = DirectorReview(
            firm_id=goal.firm_id, project_id=pid, goal_id=gid, trigger="scheduled",
            status="running", window_minutes=60, created_at=now - timedelta(minutes=1),
        )
        db.add(row)
        db.commit()
        assert (pid, gid) not in director_review.due_goals(
            db, interval_seconds=0, settings=app.state.settings, now=now,
        )
        # 已完成（或失败）的最近复盘在间隔内节流；超过间隔后重新到期
        row.status = "failed"
        row.error = "boom"
        row.created_at = now - timedelta(minutes=20)
        db.commit()
        assert (pid, gid) not in director_review.due_goals(
            db, interval_seconds=3600, settings=app.state.settings, now=now,
        )
        later = now + timedelta(minutes=50)
        assert (pid, gid) in director_review.due_goals(
            db, interval_seconds=3600, settings=app.state.settings, now=later,
        )

    # 属主未配置可用模型：跳过
    with app.state.session_factory() as db:
        settings = app.state.settings
        settings.llm_agents_enabled = False
        try:
            assert (pid, gid) not in director_review.due_goals(
                db, interval_seconds=0, settings=settings, now=now,
            )
        finally:
            settings.llm_agents_enabled = True

    # 非「研究中」目标：跳过
    _set_state(client, gid, "已暂停")
    with app.state.session_factory() as db:
        assert (pid, gid) not in director_review.due_goals(
            db, interval_seconds=0, settings=app.state.settings, now=now,
        )


def test_due_goals_skips_stale_running(client, h_admin1, app, enable_roles):
    pid, gid = _make_goal(client, h_admin1, name="超时running")
    configure_agent(client, h_admin1)
    enable_roles()
    now = utcnow()
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        db.add(DirectorReview(
            firm_id=goal.firm_id, project_id=pid, goal_id=gid, trigger="scheduled",
            status="running", window_minutes=60, created_at=now - timedelta(minutes=30),
        ))
        db.commit()
        # 超过 15 分钟的 running 不算阻塞，由 run_review 启动时兜底标 failed
        assert (pid, gid) in director_review.due_goals(
            db, interval_seconds=0, settings=app.state.settings, now=now,
        )
