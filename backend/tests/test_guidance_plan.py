"""人工指导改为界面维护并注入 system prompt；协调者计划（write_plan）展示与事件。"""
import asyncio
import json

import httpx

from app.core.events import bus
from app.models import AgentRun, Experiment, Goal, User
from app.services import agent as agent_svc
from app.services import subagents
from app.services.coordinator_tools import FIELDS, execute
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import _sse_response, _sse_text
from tests.test_coordinator_stop import _goal, _me

GUIDE = "只允许调整卷积核与学习率，不要改数据，也不要动测试集。"


def _set_guide(app, gid: int, text: str) -> None:
    with app.state.session_factory() as db:
        db.get(Goal, gid).guide = text
        db.commit()


def _enable(app, handler):
    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)


def _disable(app):
    app.state.settings.llm_agents_enabled = False
    app.state.llm_transport = None


def test_guidance_tools_not_in_toolset(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "指导工具下线")
    gid = g["id"]
    assert "read_guidance" not in FIELDS and "write_guidance" not in FIELDS
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, h_admin1)["id"])
        for name, args in (("read_guidance", {}), ("write_guidance", {"guide": "x"})):
            ok, msg, _body = execute(db, user, gid, name, args)
            assert not ok and "未知工具" in msg
        assert db.get(Goal, gid).guide in (None, "")


def test_coordinator_prompt_and_preview_embed_guide(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "协调者指导注入")
    gid = g["id"]
    _set_guide(app, gid, GUIDE)
    captured: list[dict] = []

    def handler(request):
        captured.append(json.loads(request.content))
        return _sse_response(*_sse_text("收到，按人工指导执行。"))

    _enable(app, handler)
    try:
        data = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1).json()
        assert "【约束限制（硬约束）】" in data["system_prompt"]
        assert GUIDE in data["system_prompt"]
        assert not any(t["name"] in ("read_guidance", "write_guidance") for t in data["available_tools"])

        r = client.post(
            f"/api/v1/goals/{gid}/coordinator/messages/stream", headers=h_admin1,
            json={"text": "现在按什么方向继续？"},
        )
        assert r.status_code == 200, r.text
        assert captured
        system_text = captured[0]["messages"][0]["content"]
        assert "【约束限制（硬约束）】" in system_text and GUIDE in system_text

        # 清空指导：预览与真实请求都不应再出现硬约束块
        _set_guide(app, gid, "")
        preview = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1).json()
        assert "【约束限制（硬约束）】" not in preview["system_prompt"]
        captured.clear()
        r = client.post(
            f"/api/v1/goals/{gid}/coordinator/messages/stream", headers=h_admin1,
            json={"text": "继续"},
        )
        assert r.status_code == 200, r.text
        assert captured and "【约束限制（硬约束）】" not in captured[0]["messages"][0]["content"]
    finally:
        _disable(app)


def test_experiment_agent_prompt_embeds_guide(client, h_admin1, app):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="实验指导注入项目")
    goal_dto = create_goal(client, h_admin1, project["id"], name="实验指导注入目标")
    _set_guide(app, goal_dto["id"], GUIDE)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=0, device="GPU 0",
            dataset={}, tests=[], prompt_snapshot="任务书", state="running", workspace="",
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id

    captured: list[dict] = []

    def handler(request):
        captured.append(json.loads(request.content))
        return _sse_response(*_sse_text("已按人工指导修改。"))

    _enable(app, handler)
    try:
        with app.state.session_factory() as db:
            result, run = agent_svc.experiment_workspace_agent(
                db, db.get(Goal, goal_dto["id"]), db.get(Experiment, exp_id),
                idea={"change": "调整学习率"}, settings=app.state.settings,
                transport=app.state.llm_transport,
            )
            db.commit()
            assert result is not None and run is not None and run.status == "ok"
        assert captured
        system_text = captured[0]["messages"][0]["content"]
        assert "【约束限制（硬约束）】" in system_text and GUIDE in system_text
    finally:
        _disable(app)


def test_subagent_system_prompt_embeds_guide():
    with_guide = subagents._subagent_system_text("基础规则", 100000, GUIDE)
    assert "【约束限制（硬约束）】" in with_guide and GUIDE in with_guide
    without = subagents._subagent_system_text("基础规则", 100000)
    assert "【约束限制（硬约束）】" not in without


def test_write_plan_publishes_goal_plan_and_detail_reads_latest_ok_plan(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "计划事件")
    gid = g["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        firm_id, user_id = goal.firm_id, goal.project.owner_id
        # 非计划类的 ok 运行不能冒充计划
        db.add(AgentRun(
            firm_id=firm_id, goal_id=gid, user_id=user_id, kind="chat", status="ok",
            model="fake", result={"summary": "聊天记录"}, response="{}",
        ))
        db.commit()
    detail = client.get(f"/api/v1/goals/{gid}", headers=h_admin1).json()
    assert detail["latest_plan"] is None

    async def run_and_wait():
        q = bus.subscribe(firm_id)
        try:
            with app.state.session_factory() as db:
                user = db.get(User, user_id)
                ok, msg, body = execute(db, user, gid, "write_plan", {
                    "purpose": "总结后更新计划",
                    "summary": "先做几何增强，再调学习率",
                    "ideas": [
                        {"title": "几何增强", "change": "加入随机裁剪"},
                        {"title": "学习率衰减", "change": "改用余弦退火"},
                    ],
                    "next_steps": ["完成 #3 后复核验证集"],
                })
                assert ok and "计划已更新" in msg, msg
                run_id = json.loads(body)["run_id"]
            event = await asyncio.wait_for(q.get(), timeout=1)
            return event, run_id
        finally:
            bus.unsubscribe(firm_id, q)

    event, run_id = asyncio.run(run_and_wait())
    assert event["type"] == "goal.plan" and event["goal_id"] == gid

    detail = client.get(f"/api/v1/goals/{gid}", headers=h_admin1).json()
    plan = detail["latest_plan"]
    assert plan and plan["id"] == run_id and plan["kind"] == "plan"
    assert plan["result"]["summary"] == "先做几何增强，再调学习率"
    assert [i["title"] for i in plan["result"]["ideas"]] == ["几何增强", "学习率衰减"]
    assert plan["result"]["next_steps"] == ["完成 #3 后复核验证集"]

def test_guidance_save_bypasses_goal_lock_and_dispatch(client, h_admin1, app, monkeypatch):
    from app.services import goals as goals_svc

    p = create_project(client, h_admin1, name="约束快速保存")
    g = create_goal(client, h_admin1, p["id"], name="约束快速保存目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]

    def boom(*args, **kwargs):
        raise AssertionError("guidance save must not take goal_lock or dispatch")

    monkeypatch.setattr(goals_svc, "_intervene_sync", boom)
    monkeypatch.setattr(goals_svc, "fill_goal", boom)

    r = client.post(
        f"/api/v1/goals/{gid}/interventions",
        headers=h_admin1,
        json={"action": "guidance", "guide": GUIDE},
    )
    assert r.status_code == 200, r.text
    assert r.json()["guide"] == GUIDE
