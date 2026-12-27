"""协调者对话「停止本轮」：停止原因落库，并进入下一轮协调者上下文。"""
import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.models import AgentRun, Goal, GoalChatMessage, User
from app.services import chat_runtime, coordinator
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import _sse_response, _sse_text


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'coordinator_stop.db'}",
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


def _me(client, headers):
    r = client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _goal(client, headers, name):
    p = create_project(client, headers, name=name)
    g = create_goal(client, headers, p["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    assert client.post(f"/api/v1/goals/{g['id']}/start", headers=headers).status_code == 200
    return p, g


def test_stop_without_active_turn_reports_inactive(client, h_admin1):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "停止空转项目")
    r = client.post(
        f"/api/v1/goals/{g['id']}/coordinator/stop",
        headers=h_admin1,
        json={"reason_code": "direction", "reason_label": "方向需要调整，先停下来", "note": ""},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["active"] is False and body["ok"] is True

    # 空 body 也可调用：合并后的 StopBody 全部字段可选，缺省原因回退为「用户主动停止」
    r = client.post(f"/api/v1/goals/{g['id']}/coordinator/stop", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert r.json()["reason_code"] == "other" and r.json()["reason_label"] == "用户主动停止"


def test_stop_endpoint_flags_active_turn(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "停止进行中项目")
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        sid = coordinator.ensure_default_session(db, g["id"], goal.firm_id).id
        db.commit()
    key = ("coordinator", g["id"], sid)
    rt = chat_runtime.TurnRuntime(key)
    with chat_runtime.hub._lock:
        chat_runtime.hub._active[key] = rt
    try:
        r = client.post(
            f"/api/v1/goals/{g['id']}/coordinator/stop",
            headers=h_admin1,
            json={"reason_code": "manual", "reason_label": "我要先自己检查代码 / 数据", "note": "先核对训练日志"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["active"] is True
        assert rt.stop_requested() is True
        info = rt.stop_info()
        assert info["reason_code"] == "manual"
        assert info["reason_label"] == "我要先自己检查代码 / 数据"
        assert info["note"] == "先核对训练日志"
    finally:
        with chat_runtime.hub._lock:
            chat_runtime.hub._active.pop(key, None)
        rt.finish()


def test_claim_done_drops_queue_after_stop():
    rt = chat_runtime.TurnRuntime(("coordinator", 1, 1))
    assert rt.enqueue("排队消息") == (True, 1)
    assert rt.request_stop({"reason_code": "manual"}) is True
    assert rt.claim_done() == []
    assert rt.is_closed() is True


def test_stream_chat_stops_and_records_reason(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "停止记录项目")
    gid = g["id"]
    owner_id = _me(client, h_admin1)["id"]
    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(
        lambda request: _sse_response(*_sse_text("正在检查当前进度", pieces=4))
    )
    try:
        state = {
            "stop": False,
            "info": {
                "reason_code": "offtrack",
                "reason_label": "当前思路跑偏了",
                "note": "先别派新实验",
            },
        }
        events = []
        with app.state.session_factory() as db:
            user = db.get(User, owner_id)
            gen = coordinator.stream_chat(
                db, user, gid, "现在进展如何？",
                settings=app.state.settings, transport=app.state.llm_transport,
                drain=lambda: [], claim_done=lambda: [],
                stop_requested=lambda: state["stop"], stop_info=lambda: state["info"],
            )
            for ev in gen:
                events.append(ev)
                if ev["type"] == "text":
                    state["stop"] = True

            types = [e["type"] for e in events]
            assert "stopped" in types, types
            assert types[-1] == "done"
            stopped = next(e for e in events if e["type"] == "stopped")
            assert stopped["reason_code"] == "offtrack"
            assert stopped["reason_label"] == "当前思路跑偏了"

            db.expire_all()
            goal = db.get(Goal, gid)
            assert goal.last_stop_code == "offtrack"
            assert goal.last_stop_label == "当前思路跑偏了"
            assert goal.last_stop_note == "先别派新实验"
            assert goal.last_stop_at is not None

            msgs = db.scalars(
                select(GoalChatMessage).where(GoalChatMessage.goal_id == gid).order_by(GoalChatMessage.id)
            ).all()
            assert [m.role for m in msgs] == ["user", "assistant"]
            assert "本轮已停止：当前思路跑偏了" in msgs[-1].content
            assert "先别派新实验" in msgs[-1].content

            run = db.scalar(
                select(AgentRun)
                .where(AgentRun.goal_id == gid, AgentRun.kind == "chat")
                .order_by(AgentRun.id.desc())
            )
            assert run is not None and run.status == "stopped"
            assert run.result.get("stopped") is True
            assert run.result.get("reason_code") == "offtrack"

            ctx, _scope = coordinator._build_context(db, goal, owner_id)
            assert "最近一次用户停止" in ctx
            assert ctx["最近一次用户停止"]["原因"] == "当前思路跑偏了"
            assert ctx["最近一次用户停止"]["补充说明"] == "先别派新实验"

            # 下一轮真实对话会消费掉停止原因：本轮上下文可见，之后清空
            db.expire_all()
            second = list(
                coordinator.stream_chat(
                    db, user, gid, "继续说明一下",
                    settings=app.state.settings, transport=app.state.llm_transport,
                    drain=lambda: [], claim_done=lambda: [],
                )
            )
            assert second and second[-1]["type"] == "done"
            db.expire_all()
            assert db.get(Goal, gid).last_stop_at is None
    finally:
        app.state.llm_agents_enabled = False
        app.state.llm_transport = None
