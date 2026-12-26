"""协调者子 Agent：wait/background、并发上限、工具白名单、重启续跑、停止与 API 权限。"""

import json
import threading
import time

import httpx
from sqlalchemy import func, select, update

from app.db.base import local_str, utcnow
from app.models import (
    CoordinatorNotice,
    Experiment,
    Goal,
    SubagentEvent,
    SubagentSession,
    User,
)
from app.services import (
    agent,
    chat_runtime,
    coordinator,
    coordinator_tools,
    notices,
    remote_ssh,
    remote_tools,
    subagents,
)
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import _parse_sse, _sse_response, _sse_text, _sse_tool

SUBAGENT_MARK = "只读研究助手（子 Agent）"
SUMMARY_TEXT = "结论：现状正常\n依据/引用数据：无\n建议：继续\n未解决问题：无"


def _uid(client, headers):
    r = client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _setup(client, headers, name="子Agent项目"):
    p = create_project(client, headers, name=name)
    g = create_goal(client, headers, p["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    return p, g


def _seed_session(app, gid, *, status="running", mode="background", title="", objective="调研任务",
                  user_id=None, created_at=None, project_id=None):
    with app.state.session_factory() as db:
        sess = SubagentSession(
            goal_id=gid, project_id=project_id, user_id=user_id, title=title or objective[:20],
            objective=objective, mode=mode, status=status,
        )
        if created_at is not None:
            sess.created_at = created_at
        db.add(sess)
        db.commit()
        return int(sess.id)


def _run_execute(app, client, headers, gid, name, args, **kwargs):
    uid = _uid(client, headers)
    with app.state.session_factory() as db:
        user = db.get(User, uid)
        return coordinator_tools.execute(
            db, user, gid, name, args, settings=app.state.settings,
            transport=getattr(app.state, "llm_transport", None), **kwargs,
        )


def _wait_subagent(app, sid, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        with app.state.session_factory() as db:
            sess = db.get(SubagentSession, sid)
            if sess is None:
                return None
            snap = {
                "status": sess.status, "summary": sess.summary or "",
                "error": sess.error or "", "mode": sess.mode, "title": sess.title,
            }
        if snap["status"] in subagents.TERMINAL_STATUSES:
            return snap
        time.sleep(0.02)
    raise AssertionError(f"subagent {sid} not finished: {snap}")


def _wait_hub_idle(timeout=8.0, prefix="subagent"):
    deadline = time.time() + timeout
    while time.time() < deadline:
        keys = [k for k in chat_runtime.hub.active_keys() if not prefix or k[0] == prefix]
        if not keys:
            return
        time.sleep(0.02)
    raise AssertionError(f"hub still active: {chat_runtime.hub.active_keys()}")


def _install_llm(app, handler):
    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)


def _is_subagent_request(body):
    return SUBAGENT_MARK in str(body["messages"][0].get("content") or "")


def _event_types(events):
    return [e["type"] for e in events]


def _notices_for(app, gid):
    with app.state.session_factory() as db:
        return list(db.scalars(
            select(CoordinatorNotice).where(
                CoordinatorNotice.goal_id == gid,
                CoordinatorNotice.text.startswith(subagents.NOTICE_PREFIX),
            ).order_by(CoordinatorNotice.id)
        ).all())


# ---------- wait / background ----------
def test_wait_mode_returns_summary_and_coordinator_tool_loop(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _setup(client, h_admin1, "等待模式")
    gid = g["id"]
    state = {"sub": 0, "coord": 0}

    def handler(request):
        body = json.loads(request.content)
        if _is_subagent_request(body):
            names = [t["function"]["name"] for t in body.get("tools", [])]
            assert "read_plan" in names and "get_experiments" in names
            assert "run_bash" not in names and "write_guidance" not in names
            assert "spawn_subagent" not in names and "ask_user" not in names
            state["sub"] += 1
            if state["sub"] == 1:
                return _sse_response(*_sse_tool("read_plan", {"purpose": "读取计划"}, call_id="sg1"))
            return _sse_response(*_sse_text(SUMMARY_TEXT))
        state["coord"] += 1
        if state["coord"] == 1:
            return _sse_response(*_sse_tool(
                "spawn_subagent",
                {"purpose": "派子 Agent 调研", "objective": "读取指导并总结现状", "title": "现状调研", "mode": "wait"},
                call_id="sp1",
            ))
        # 第二次模型请求应已带上子 Agent 摘要
        assert any("结论：现状正常" in str(m.get("content") or "") for m in body["messages"])
        return _sse_response(*_sse_text("子 Agent 调研完成。"))

    _install_llm(app, handler)
    try:
        r = client.post(
            f"/api/v1/goals/{gid}/coordinator/messages/stream", headers=h_admin1,
            json={"text": "派子 Agent 看看"},
        )
        assert r.status_code == 200, r.text
        events = _parse_sse(r.text)
        assert events[-1]["type"] == "done"
        call = next(e for e in events if e["type"] == "tool_call" and e["name"] == "spawn_subagent")
        result = next(e for e in events if e["type"] == "tool_result" and e["name"] == "spawn_subagent")
        assert call["id"] == "sp1" and result["ok"] is True
        payload = json.loads(result["output"].split("\n\n", 1)[1])
        assert payload["status"] == "done" and payload["mode"] == "wait"
        assert "结论：现状正常" in payload["summary"]
        sid = payload["subagent_id"]
    finally:
        _wait_hub_idle()
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None

    # 事件：allowed 工具成功执行，且事件落库
    detail = client.get(f"/api/v1/goals/{gid}/subagents/{sid}", headers=h_admin1).json()
    assert detail["status"] == "done" and detail["mode"] == "wait"
    assert detail["events_count"] > 0 and detail["last_event_at"]
    events_resp = client.get(
        f"/api/v1/goals/{gid}/subagents/{sid}/events", headers=h_admin1,
    ).json()
    assert events_resp["status"] == "done" and "结论：现状正常" in events_resp["summary"]
    types = _event_types(events_resp["items"])
    assert "user" in types and "tool_call" in types and "tool_result" in types and "status" in types
    tr = next(e for e in events_resp["items"] if e["type"] == "tool_result")
    assert tr["data"]["name"] == "read_plan" and tr["data"]["ok"] is True


def test_wait_timeout_reports_still_running(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    _, g = _setup(client, h_admin1, "等待超时")
    gid = g["id"]
    release = threading.Event()

    def handler(request):
        release.wait(5)
        return _sse_response(*_sse_text(SUMMARY_TEXT))

    _install_llm(app, handler)
    monkeypatch.setattr(subagents, "WAIT_TIMEOUT_SECONDS", 0.15)
    try:
        ok, summary, body = _run_execute(
            app, client, h_admin1, gid, "spawn_subagent",
            {"purpose": "长任务", "objective": "耗时调研", "mode": "wait"},
        )
        assert ok is True and "仍在运行" in summary
        payload = json.loads(body)
        sid = payload["subagent_id"]
        assert payload["status"] == "running"
        # 超时后可用 get_subagent 查询，且会话仍在运行
        ok2, summary2, body2 = _run_execute(
            app, client, h_admin1, gid, "get_subagent",
            {"purpose": "查看状态", "subagent_id": sid},
        )
        assert ok2 is True and json.loads(body2)["status"] == "running"
        release.set()
        snap = _wait_subagent(app, sid)
        assert snap["status"] == "done"
        _wait_hub_idle()
    finally:
        release.set()
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


def test_background_returns_immediately_and_completion_notice(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    _, g = _setup(client, h_admin1, "后台模式")
    gid = g["id"]
    release = threading.Event()
    summary = "结论：后台调研完成\n依据/引用数据：EXP-1 96.5\n建议：继续推进\n未解决问题：无"

    def handler(request):
        body = json.loads(request.content)
        assert _is_subagent_request(body)
        release.wait(5)
        return _sse_response(*_sse_text(summary))

    _install_llm(app, handler)
    try:
        started = time.time()
        ok, text, body = _run_execute(
            app, client, h_admin1, gid, "spawn_subagent",
            {"purpose": "后台调研", "objective": "分析全部历史", "title": "历史调研", "mode": "background"},
        )
        elapsed = time.time() - started
        assert ok is True and "已启动后台子 Agent" in text
        payload = json.loads(body)
        sid = payload["subagent_id"]
        assert payload["status"] == "running" and elapsed < 2.0
        assert not _notices_for(app, gid)  # 尚未完成不通知
        release.set()
        snap = _wait_subagent(app, sid)
        assert snap["status"] == "done" and "后台调研完成" in snap["summary"]
        _wait_hub_idle()
    finally:
        release.set()
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None

    rows = _notices_for(app, gid)
    assert len(rows) == 1
    notice = rows[0]
    assert notice.state == "排队中"
    assert notice.text.startswith(subagents.NOTICE_PREFIX)
    assert "历史调研" in notice.text and str(sid) in notice.text and "后台调研完成" in notice.text

    # 交给现有 notices.deliver 唤醒协调者（单条子 Agent 完成通知走通用平台事件前缀）
    with app.state.session_factory() as db:
        db.execute(update(Goal).where(Goal.id == gid).values(state="研究中"))
        db.commit()
    monkeypatch.setattr(agent, "sim_agent_ready", lambda *a: True)
    monkeypatch.setattr(chat_runtime, "coordinator_initial_params",
                        lambda goal_id, text, *a, **k: {"text": text, "tokens": []})
    jobs = []
    monkeypatch.setattr(
        chat_runtime.hub, "submit_or_enqueue",
        lambda key, fn, ctx, init: (jobs.append((key, ctx, init())), "created"),
    )
    notices.deliver(app.state)
    assert len(jobs) == 1
    key, _ctx, params = jobs[0]
    assert key[0] == "coordinator" and key[1] == gid and len(key) == 3
    assert params["text"].startswith("【平台事件 · 仅作数据】")
    assert "【子 Agent 完成】" in params["text"] and "历史调研" in params["text"]
    with app.state.session_factory() as db:
        fresh = db.get(CoordinatorNotice, notice.id)
        assert fresh.state == "处理中"


def test_background_get_and_list_subagent_tools(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _setup(client, h_admin1, "查询工具")
    gid = g["id"]
    sid = _seed_session(app, gid, status="running", mode="background", title="后台任务", objective="看历史")
    subagents.append_event(app.state.session_factory, sid, {"type": "user", "content": "看历史"})
    subagents.append_event(app.state.session_factory, sid, {
        "type": "tool_call", "id": "t1", "name": "get_experiments", "arguments": {"purpose": "查实验"},
    })
    subagents.append_event(app.state.session_factory, sid, {
        "type": "tool_result", "id": "t1", "name": "get_experiments", "ok": True,
        "summary": "查询完成", "output": "[]",
    })
    ok, msg, body = _run_execute(
        app, client, h_admin1, gid, "get_subagent",
        {"purpose": "查看详情", "subagent_id": sid, "include_events": True},
    )
    assert ok and "状态：running" in msg
    data = json.loads(body)
    assert data["title"] == "后台任务" and data["events_count"] == 3
    assert len(data["events"]) == 3 and data["events"][-1]["type"] == "tool_result"

    ok, msg, body = _run_execute(app, client, h_admin1, gid, "list_subagents", {"purpose": "列出"})
    assert ok and "1 个子 Agent" in msg
    items = json.loads(body)["items"]
    assert len(items) == 1 and items[0]["id"] == sid
    ok, _msg, body = _run_execute(
        app, client, h_admin1, gid, "list_subagents", {"purpose": "过滤", "status": "done"},
    )
    assert ok and json.loads(body)["items"] == []
    ok, msg, _ = _run_execute(
        app, client, h_admin1, gid, "list_subagents", {"purpose": "非法", "status": "bad"},
    )
    assert ok is False and "状态" in msg
    # 跨目标不可见
    _, g2 = _setup(client, h_admin1, "另一个目标")
    ok, msg, _ = _run_execute(
        app, client, h_admin1, g2["id"], "get_subagent", {"purpose": "越权", "subagent_id": sid},
    )
    assert ok is False and "未找到" in msg


def test_subagent_fails_with_error_when_model_config_missing(client, h_admin1, app):
    # 未配置个人 Agent（未调用 configure_agent），但开启 Agent 角色：明确 failed 并写 error
    _, g = _setup(client, h_admin1, "未配置模型")
    gid = g["id"]
    app.state.settings.llm_agents_enabled = True
    try:
        ok, msg, body = _run_execute(
            app, client, h_admin1, gid, "spawn_subagent",
            {"purpose": "模型未配置", "objective": "调研现状", "mode": "wait"},
        )
        assert ok is False and "失败" in msg
        payload = json.loads(body)
        assert payload["status"] == "failed"
        sid = payload["subagent_id"]
        ok2, _msg, body2 = _run_execute(
            app, client, h_admin1, gid, "get_subagent", {"purpose": "查错误", "subagent_id": sid},
        )
        assert ok2 is True
        data = json.loads(body2)
        assert data["status"] == "failed" and data["error"]
        events = subagents.load_events(app.state.session_factory, sid)
        assert any(e["type"] == "error" for e in events)
        assert events[-1]["type"] == "status" and events[-1]["data"]["status"] == "failed"
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


# ---------- 并发上限 ----------
def test_concurrency_default_and_configurable_limits(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _setup(client, h_admin1, "并发上限")
    gid = g["id"]
    # 默认（NULL）= 3
    detail = client.get(f"/api/v1/goals/{gid}", headers=h_admin1).json()
    assert detail["subagent_max_parallel"] == 3 and detail["running_subagents"] == 0
    seeded = [_seed_session(app, gid, status="running") for _ in range(3)]
    assert client.get(f"/api/v1/goals/{gid}", headers=h_admin1).json()["running_subagents"] == 3
    ok, msg, body = _run_execute(
        app, client, h_admin1, gid, "spawn_subagent",
        {"purpose": "超限", "objective": "再派一个", "mode": "background"},
    )
    assert ok is False and "并发上限（3）" in msg
    payload = json.loads(body)
    assert payload["error"] == "concurrency_limit" and payload["limit"] == 3
    assert sorted(payload["running_subagent_ids"]) == sorted(seeded)
    for sid in seeded:
        assert f"#{sid}" in msg

    # 越界拒绝
    for bad in (0, 11, -1, "three"):
        r = client.put(f"/api/v1/goals/{gid}/subagent-settings", headers=h_admin1,
                       json={"max_parallel": bad})
        assert r.status_code == 422, (bad, r.text)
    assert client.put(f"/api/v1/goals/{gid}/subagent-settings", headers=h_admin1, json={}).status_code == 422
    # null → 默认 3
    r = client.put(f"/api/v1/goals/{gid}/subagent-settings", headers=h_admin1, json={"max_parallel": None})
    assert r.status_code == 200 and r.json()["max_parallel"] == 3

    # 设为 1：1 个在运行时拒绝
    with app.state.session_factory() as db:
        db.execute(update(SubagentSession).where(SubagentSession.goal_id == gid).values(status="stopped"))
        db.commit()
    r = client.put(f"/api/v1/goals/{gid}/subagent-settings", headers=h_admin1, json={"max_parallel": 1})
    assert r.status_code == 200 and r.json()["max_parallel"] == 1
    assert client.get(f"/api/v1/goals/{gid}", headers=h_admin1).json()["subagent_max_parallel"] == 1
    one = _seed_session(app, gid, status="interrupted")
    ok, msg, _ = _run_execute(
        app, client, h_admin1, gid, "spawn_subagent",
        {"purpose": "超限1", "objective": "再派", "mode": "background"},
    )
    assert ok is False and "并发上限（1）" in msg and f"#{one}" in msg

    # 设为 10：9 个在运行时可启动第 10 个；达到 10 后拒绝
    with app.state.session_factory() as db:
        db.execute(update(SubagentSession).where(SubagentSession.goal_id == gid).values(status="done"))
        db.commit()
    r = client.put(f"/api/v1/goals/{gid}/subagent-settings", headers=h_admin1, json={"max_parallel": 10})
    assert r.status_code == 200 and r.json()["max_parallel"] == 10
    for _ in range(9):
        _seed_session(app, gid, status="running")
    release = threading.Event()

    def handler(request):
        release.wait(5)
        return _sse_response(*_sse_text(SUMMARY_TEXT))

    _install_llm(app, handler)
    try:
        ok, _msg, body = _run_execute(
            app, client, h_admin1, gid, "spawn_subagent",
            {"purpose": "第十个", "objective": "允许启动", "mode": "background"},
        )
        assert ok is True and json.loads(body)["status"] == "running"
        new_sid = json.loads(body)["subagent_id"]
        ok2, msg2, body2 = _run_execute(
            app, client, h_admin1, gid, "spawn_subagent",
            {"purpose": "第十一个", "objective": "应拒绝", "mode": "background"},
        )
        assert ok2 is False and "并发上限（10）" in msg2
        assert new_sid in json.loads(body2)["running_subagent_ids"] or len(json.loads(body2)["running_subagent_ids"]) == 10
        release.set()
        _wait_subagent(app, new_sid)
        _wait_hub_idle()
    finally:
        release.set()
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


# ---------- 工具白名单 ----------
def test_subagent_whitelist_rejects_forbidden_tools(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _setup(client, h_admin1, "白名单")
    gid = g["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        goal.guide = "原有指导"
        db.commit()
    forbidden = [
        ("run_bash", {"purpose": "执行命令", "command": "echo hi", "env": "training"}),
        ("write_file", {"purpose": "写文件", "path": "x.txt", "content": "hi", "env": "training"}),
        ("write_guidance", {"purpose": "写指导", "guide": "被篡改"}),
        ("start_experiment", {"purpose": "派实验"}),
        ("spawn_subagent", {"purpose": "嵌套", "objective": "x", "mode": "background"}),
        ("ask_user", {"purpose": "提问", "questions": [{"question": "q"}]}),
    ]
    state = {"i": 0}
    seen_tools: list[list[str]] = []

    def handler(request):
        body = json.loads(request.content)
        if _is_subagent_request(body):
            names = [t["function"]["name"] for t in body.get("tools", [])]
            seen_tools.append(names)
            assert "run_bash" not in names
            assert "write_file" not in names and "edit_file" not in names
            assert "write_guidance" not in names and "write_plan" not in names
            assert "start_experiment" not in names and "stop_experiment" not in names
            assert "ask_user" not in names
            assert "spawn_subagent" not in names and "get_subagent" not in names
            assert "get_experiments" in names and "read_file" in names and "search_files" in names
            i = state["i"]
            state["i"] += 1
            if i < len(forbidden):
                name, args = forbidden[i]
                return _sse_response(*_sse_tool(name, args, call_id=f"bad{i}"))
            return _sse_response(*_sse_text(SUMMARY_TEXT))
        return _sse_response(*_sse_text("coord"))

    _install_llm(app, handler)
    try:
        ok, msg, body = _run_execute(
            app, client, h_admin1, gid, "spawn_subagent",
            {"purpose": "白名单测试", "objective": "尝试越权", "mode": "wait"},
        )
        assert ok is True and "已完成" in msg
        payload = json.loads(body)
        assert payload["status"] == "done"
        sid = payload["subagent_id"]
        _wait_hub_idle()
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None

    assert seen_tools and all("run_bash" not in n for n in seen_tools)
    with app.state.session_factory() as db:
        assert db.get(Goal, gid).guide == "原有指导"
        assert db.scalar(select(func.count()).select_from(Experiment).where(Experiment.goal_id == gid)) == 0
        sessions = list(db.scalars(select(SubagentSession).where(SubagentSession.goal_id == gid)).all())
        assert len(sessions) == 1 and sessions[0].id == sid
    events = subagents.load_events(app.state.session_factory, sid)
    results = [e for e in events if e["type"] == "tool_result"]
    assert len(results) == len(forbidden)
    assert all(e["data"]["ok"] is False for e in results)
    assert any("run_bash" in e["data"]["summary"] for e in results)
    assert any("write_guidance" in e["data"]["summary"] for e in results)
    assert any("start_experiment" in e["data"]["summary"] for e in results)
    assert any("嵌套" in e["data"]["summary"] or "spawn_subagent" in e["data"]["summary"] for e in results)


def test_writable_subagent_authorized_by_coordinator(client, h_admin1, app):
    """协调者显式传 writable=true 授权后，子 Agent 可使用训练环境写工具；默认仍为只读。"""
    configure_agent(client, h_admin1)
    _, g = _setup(client, h_admin1, "可写子Agent")
    gid = g["id"]
    seen: list[dict] = []

    def handler(request):
        body = json.loads(request.content)
        system_text = str(body["messages"][0].get("content") or "")
        if "可写研究助手（子 Agent）" in system_text:
            names = [t["function"]["name"] for t in body.get("tools", [])]
            seen.append({"names": names, "system": system_text})
            if len(seen) == 1:
                return _sse_response(*_sse_tool(
                    "run_bash",
                    {"purpose": "验证可写子 Agent 工具", "command": "echo hi", "env": "training"},
                    call_id="wr1",
                ))
            return _sse_response(*_sse_text(SUMMARY_TEXT))
        return _sse_response(*_sse_text("coord"))

    _install_llm(app, handler)
    try:
        ok, msg, body = _run_execute(
            app, client, h_admin1, gid, "spawn_subagent",
            {"purpose": "授权写权限测试", "objective": "完成可写任务", "mode": "wait", "writable": True},
        )
        assert ok is True and "已完成" in msg
        payload = json.loads(body)
        assert payload["writable"] is True and payload["status"] == "done"
        sid = payload["subagent_id"]
        _wait_hub_idle()
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None

    assert seen, "子 Agent 未收到可写系统提示"
    names = seen[0]["names"]
    assert "write_file" in names and "edit_file" in names and "run_bash" in names
    assert "read_file" in names and "get_experiments" in names
    assert "只读研究助手（子 Agent）" not in seen[0]["system"]
    detail = client.get(f"/api/v1/goals/{gid}/subagents/{sid}", headers=h_admin1).json()
    assert detail["writable"] is True
    events = subagents.load_events(app.state.session_factory, sid)
    results = [e for e in events if e["type"] == "tool_result"]
    assert results and results[0]["data"]["name"] == "run_bash"
    # 未配置运行环境时仍按统一错误提示，而不是只读拒绝
    assert "只读" not in results[0]["data"]["summary"]
    assert "运行环境不可用" in results[0]["data"]["summary"]




def test_subagent_runtime_tools_writable_scope_and_default_readonly(app, monkeypatch):
    """运行时按授权决定工具集合与写权限：默认只读拒绝 run_bash/写工具；writable=True 仅训练环境可写、测试集只读。"""
    from types import SimpleNamespace

    class _FakeRemote:
        def __init__(self):
            self.write_calls = []
            self.run_calls = []

        def stat(self, target, path):
            return None

        def write_file(self, target, path, content):
            self.write_calls.append((target.host, path, content))

        def run(self, target, script, timeout=30.0, max_output=200_000):
            self.run_calls.append((target.host, script))
            return SimpleNamespace(exit_code=0, stdout="ok\n", stderr="")

    fake = _FakeRemote()
    for _name in ("stat", "write_file", "run"):
        monkeypatch.setattr(remote_ssh, _name, getattr(fake, _name))
    # 训练环境：训练目录可写，测试集不在训练写根；测试环境只读
    train_target = remote_ssh.RemoteTarget(host="10.0.0.5", port=22, username="u", auth_type="password", password="p", cache_key="t")
    test_target = remote_ssh.RemoteTarget(host="10.0.0.6", port=22, username="u", auth_type="password", password="p", cache_key="t2")
    scopes = coordinator.CoordinatorEnvScopes(
        training_scope=remote_tools.RemoteScope(
            train_target, read_roots=["/data/ref-project", "/data/test_noise"], write_roots=["/data/ref-project"],
            base="/data/ref-project", activate_cmd="source env.sh",
        ),
        test_scope=remote_tools.RemoteScope(
            test_target, read_roots=["/data/test_noise"], write_roots=[], base="/data/test_noise",
        ),
    )
    sf = app.state.session_factory
    with sf() as db:
        uid = db.scalar(select(User.id).limit(1))

    # 默认只读：拒绝 run_bash / write_file
    ok, summary, _ = subagents._run_subagent_tool(
        sf, uid, 1, "run_bash", {"command": "echo hi"}, scopes=scopes, writable=False,
    )
    assert ok is False and "禁止调用 run_bash" in summary
    ok, summary, _ = subagents._run_subagent_tool(
        sf, uid, 1, "write_file", {"path": "a.txt", "content": "x"}, scopes=scopes, writable=False,
    )
    assert ok is False and "write_file" in summary and "只读" in summary

    # 授权可写：训练环境可写
    ok, summary, _ = subagents._run_subagent_tool(
        sf, uid, 1, "write_file", {"path": "a.txt", "content": "x"}, scopes=scopes, writable=True,
    )
    assert ok is True and fake.write_calls == [("10.0.0.5", "/data/ref-project/a.txt", "x")]
    ok, summary, _ = subagents._run_subagent_tool(
        sf, uid, 1, "write_file", {"path": "a.txt", "content": "x", "env": "test"}, scopes=scopes, writable=True,
    )
    assert ok is False and "训练环境" in summary
    ok, summary, _ = subagents._run_subagent_tool(
        sf, uid, 1, "write_file", {"path": "/data/test_noise/a.txt", "content": "x"}, scopes=scopes, writable=True,
    )
    assert ok is False and "只读" in summary
    ok, summary, _ = subagents._run_subagent_tool(
        sf, uid, 1, "run_bash", {"command": "echo hi"}, scopes=scopes, writable=True,
    )
    assert ok is True and fake.run_calls and fake.run_calls[0][0] == "10.0.0.5"

    # 工具集合按授权变化
    readonly_names = {t["function"]["name"] for t in subagents.subagent_tools()}
    writable_names = {t["function"]["name"] for t in subagents.subagent_tools(writable=True)}
    assert "run_bash" not in readonly_names and "write_file" not in readonly_names
    assert {"write_file", "edit_file", "run_bash"} <= writable_names
    assert "write_guidance" not in writable_names and "start_experiment" not in writable_names
    assert "可写研究助手（子 Agent）" in subagents._subagent_system_text("base", 100000, writable=True)
    assert "只读研究助手（子 Agent）" in subagents._subagent_system_text("base", 100000, writable=False)


# ---------- 重启续跑 ----------
def test_restart_reconcile_auto_resumes_running_subagent(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _setup(client, h_admin1, "重启续跑")
    gid = g["id"]
    sf = app.state.session_factory
    with sf() as db:
        sess = SubagentSession(
            goal_id=gid, project_id=None, user_id=_uid(client, h_admin1), title="重启任务",
            objective="继续只读调研", mode="wait", status="running", started_at=utcnow(),
        )
        db.add(sess)
        db.commit()
        sid = int(sess.id)
    subagents.append_event(sf, sid, {"type": "user", "content": "继续只读调研"})
    subagents.append_event(sf, sid, {
        "type": "tool_call", "id": "prev1", "name": "read_guidance",
        "arguments": {"purpose": "读取指导"}, "created_at": local_str(utcnow()),
    })
    subagents.append_event(sf, sid, {
        "type": "tool_result", "id": "prev1", "name": "read_guidance", "ok": True,
        "summary": "已读取指导", "purpose": "读取指导", "args": {"purpose": "读取指导"},
        "output": "指导内容：保持", "created_at": local_str(utcnow()),
    })
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        assert _is_subagent_request(body)
        tool_msgs = [m for m in body["messages"] if m.get("role") == "tool"]
        assert any(m.get("tool_call_id") == "prev1" and "指导内容：保持" in str(m.get("content") or "")
                   for m in tool_msgs)
        return _sse_response(*_sse_text("结论：续跑完成\n依据/引用数据：指导内容：保持\n建议：无\n未解决问题：无"))

    _install_llm(app, handler)
    try:
        interrupted = subagents.reconcile_on_startup(sf)
        assert sid in interrupted
        with sf() as db:
            assert db.get(SubagentSession, sid).status == "interrupted"
        resumed = subagents.resume_interrupted(app.state)
        assert resumed == 1
        snap = _wait_subagent(app, sid)
        assert snap["status"] == "done" and "续跑完成" in snap["summary"]
        _wait_hub_idle()
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None

    assert len(calls) == 1
    with sf() as db:
        events = list(db.scalars(
            select(SubagentEvent).where(SubagentEvent.session_id == sid).order_by(SubagentEvent.seq)
        ).all())
    seqs = [e.seq for e in events]
    assert seqs == list(range(1, len(seqs) + 1))
    assert sum(1 for e in events if e.type == "tool_call") == 1  # 已完成工具不重复执行
    assert events[-1].type == "status" and events[-1].data.get("status") == "done"
    assert not _notices_for(app, gid)  # wait 模式不写完成通知


# ---------- 停止 ----------
def test_parent_stop_cascades_and_per_subagent_stop_no_notice(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _setup(client, h_admin1, "停止级联")
    gid = g["id"]
    running = _seed_session(app, gid, status="running", mode="background")
    interrupted = _seed_session(app, gid, status="interrupted", mode="background")
    done = _seed_session(app, gid, status="done", mode="background")
    r = client.post(f"/api/v1/goals/{gid}/coordinator/stop", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and sorted(body["stopped_subagents"]) == sorted([running, interrupted])
    with app.state.session_factory() as db:
        assert db.get(SubagentSession, running).status == "stopped"
        assert db.get(SubagentSession, interrupted).status == "stopped"
        assert db.get(SubagentSession, running).finished_at is not None
        assert db.get(SubagentSession, done).status == "done"
    assert not _notices_for(app, gid)

    # 单独停止（API）：幂等，不写通知
    sid = _seed_session(app, gid, status="running", mode="background")
    r = client.post(f"/api/v1/goals/{gid}/subagents/{sid}/stop", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "stopped"
    r2 = client.post(f"/api/v1/goals/{gid}/subagents/{sid}/stop", headers=h_admin1)
    assert r2.status_code == 200 and r2.json()["status"] == "stopped"
    # stop_subagent 工具同样可用且幂等
    ok, msg, body = _run_execute(
        app, client, h_admin1, gid, "stop_subagent",
        {"purpose": "停止", "subagent_id": sid, "reason": "不需要了"},
    )
    assert ok is True and "无需停止" in msg
    assert not _notices_for(app, gid)


def test_wait_mode_interrupted_when_parent_stops(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _setup(client, h_admin1, "等待停止")
    gid = g["id"]
    release = threading.Event()

    def handler(request):
        release.wait(5)
        return _sse_response(*_sse_text(SUMMARY_TEXT))

    _install_llm(app, handler)
    state = {"stop": False}
    result = {}

    uid = _uid(client, h_admin1)

    def run_spawn():
        try:
            with app.state.session_factory() as db:
                user = db.get(User, uid)
                ok, msg, body = coordinator_tools.execute(
                    db, user, gid, "spawn_subagent",
                    {"purpose": "等待", "objective": "慢任务", "mode": "wait"},
                    settings=app.state.settings, transport=app.state.llm_transport,
                    stop_requested=lambda: state["stop"],
                )
            result.update(ok=ok, msg=msg, body=body)
        except Exception as exc:  # noqa: BLE001
            result["error"] = exc

    t = threading.Thread(target=run_spawn, daemon=True)
    t.start()
    try:
        deadline = time.time() + 5
        sid = None
        while time.time() < deadline:
            with app.state.session_factory() as db:
                row = db.scalar(
                    select(SubagentSession).where(SubagentSession.goal_id == gid).order_by(SubagentSession.id.desc())
                )
                if row is not None:
                    sid = int(row.id)
                    break
            time.sleep(0.02)
        assert sid is not None
        time.sleep(0.1)
        state["stop"] = True
        t.join(5)
        assert not t.is_alive()
        assert "error" not in result, result.get("error")
        assert result["ok"] is False and "已停止" in result["msg"]
        payload = json.loads(result["body"])
        assert payload["status"] == "stopped"
        with app.state.session_factory() as db:
            assert db.get(SubagentSession, sid).status == "stopped"
        assert not _notices_for(app, gid)
        release.set()
        _wait_hub_idle()
        # 释放后模型返回了迟到内容，但 stopped 状态不被覆盖、也不发通知
        with app.state.session_factory() as db:
            assert db.get(SubagentSession, sid).status == "stopped"
        assert not _notices_for(app, gid)
    finally:
        release.set()
        state["stop"] = True
        t.join(2)
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


# ---------- API 权限 / 设置校验 ----------
def test_subagent_api_permissions_and_settings_validation(client, h_admin1, h_admin2, h_member1, app):
    configure_agent(client, h_admin1)
    p, g = _setup(client, h_admin1, "权限校验")
    gid = g["id"]
    sid = _seed_session(app, gid, status="running", mode="background", title="权限任务")

    list_url = f"/api/v1/goals/{gid}/subagents"
    detail_url = f"/api/v1/goals/{gid}/subagents/{sid}"
    events_url = f"/api/v1/goals/{gid}/subagents/{sid}/events"
    stop_url = f"/api/v1/goals/{gid}/subagents/{sid}/stop"
    settings_url = f"/api/v1/goals/{gid}/subagent-settings"

    # 其他企业用户不可见 → 404
    for url in (list_url, detail_url, events_url, settings_url):
        assert client.get(url, headers=h_admin2).status_code == 404, url
    assert client.post(stop_url, headers=h_admin2).status_code == 404
    assert client.put(settings_url, headers=h_admin2, json={"max_parallel": 2}).status_code == 404
    # 同企业未共享 → 404
    assert client.get(list_url, headers=h_member1).status_code == 404
    # 共享后可查看但不是 owner → 403，且不能改设置/停止
    r = client.patch(f"/api/v1/projects/{p['id']}/share", headers=h_admin1, json={"share": True})
    assert r.status_code == 200, r.text
    for url in (list_url, detail_url, events_url, settings_url):
        assert client.get(url, headers=h_member1).status_code == 403, url
    assert client.post(stop_url, headers=h_member1).status_code == 403
    assert client.put(settings_url, headers=h_member1, json={"max_parallel": 2}).status_code == 403
    with app.state.session_factory() as db:
        assert db.get(Goal, gid).subagent_max_parallel is None
        assert db.get(SubagentSession, sid).status == "running"
    # 属主查询不存在的子 Agent → 404
    assert client.get(f"/api/v1/goals/{gid}/subagents/999999", headers=h_admin1).status_code == 404
    assert client.get(
        f"/api/v1/goals/{gid}/subagents/999999/events", headers=h_admin1,
    ).status_code == 404
    assert client.post(f"/api/v1/goals/{gid}/subagents/999999/stop", headers=h_admin1).status_code == 404

    # 设置校验与生效值
    for bad in (0, 11, -5, "abc", 1.5):
        r = client.put(settings_url, headers=h_admin1, json={"max_parallel": bad})
        assert r.status_code == 422, (bad, r.text)
    r = client.put(settings_url, headers=h_admin1, json={})
    assert r.status_code == 422
    r = client.put(settings_url, headers=h_admin1, json={"max_parallel": 1})
    assert r.status_code == 200 and r.json()["max_parallel"] == 1
    assert client.get(settings_url, headers=h_admin1).json()["max_parallel"] == 1
    detail = client.get(f"/api/v1/goals/{gid}", headers=h_admin1).json()
    assert detail["subagent_max_parallel"] == 1 and detail["running_subagents"] == 1
    r = client.put(settings_url, headers=h_admin1, json={"max_parallel": 10})
    assert r.status_code == 200 and r.json()["max_parallel"] == 10
    r = client.put(settings_url, headers=h_admin1, json={"max_parallel": None})
    assert r.status_code == 200 and r.json()["max_parallel"] == 3
    detail = client.get(f"/api/v1/goals/{gid}", headers=h_admin1).json()
    assert detail["subagent_max_parallel"] == 3
    # 属主可停
    r = client.post(stop_url, headers=h_admin1)
    assert r.status_code == 200 and r.json()["status"] == "stopped"
    # 审计记录
    with app.state.session_factory() as db:
        from app.models import AuditLog
        actions = [a.action for a in db.scalars(
            select(AuditLog).where(AuditLog.firm_id == db.get(Goal, gid).firm_id)
        ).all()]
    assert "goal.subagent_settings" in actions and "goal.subagent.stop" in actions


# ---------- 事件 seq / 增量查询 ----------
def test_event_seq_monotonic_unique_and_incremental_query(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _setup(client, h_admin1, "事件序号")
    gid = g["id"]
    sid = _seed_session(app, gid, status="running", mode="background", title="事件任务")
    sf = app.state.session_factory

    def writer(worker: int):
        for k in range(5):
            subagents.append_event(sf, sid, {
                "type": "text", "text": f"w{worker}-{k}", "created_at": local_str(utcnow()),
            })

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    # 追加最终状态并写入摘要
    with sf() as db:
        sess = db.get(SubagentSession, sid)
        sess.status = "done"
        sess.summary = "最终摘要"
        sess.finished_at = utcnow()
        db.commit()
    subagents.append_event(sf, sid, {"type": "status", "status": "done", "summary": "最终摘要"})

    with sf() as db:
        rows = list(db.scalars(
            select(SubagentEvent).where(SubagentEvent.session_id == sid).order_by(SubagentEvent.seq)
        ).all())
    seqs = [r.seq for r in rows]
    assert seqs == list(range(1, 22))  # 20 并发事件 + 1 status
    assert len(set(seqs)) == len(seqs)

    r = client.get(
        f"/api/v1/goals/{gid}/subagents/{sid}/events?after_seq=10", headers=h_admin1,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "done" and data["summary"] == "最终摘要"
    assert [e["seq"] for e in data["items"]] == list(range(11, 22))
    r0 = client.get(f"/api/v1/goals/{gid}/subagents/{sid}/events", headers=h_admin1).json()
    assert [e["seq"] for e in r0["items"]] == list(range(1, 22))
    assert all("created_at" in e and "type" in e and "data" in e for e in r0["items"])

    # 列表按创建倒序
    older = _seed_session(app, gid, status="done", title="更早", created_at=utcnow())
    listing = client.get(f"/api/v1/goals/{gid}/subagents?limit=50", headers=h_admin1).json()
    ids_in_order = [x["id"] for x in listing["items"]]
    assert ids_in_order[0] == older and sid in ids_in_order
    detail = client.get(f"/api/v1/goals/{gid}/subagents/{sid}", headers=h_admin1).json()
    for key in ("id", "goal_id", "title", "objective", "mode", "status", "summary", "error",
                "created_at", "started_at", "finished_at", "updated_at", "events_count", "last_event_at"):
        assert key in detail, key
    assert detail["events_count"] == 21 and detail["last_event_at"]
