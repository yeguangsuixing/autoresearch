"""项目级模型训练专家 send_coordinator_message 工具测试。"""

import json

from sqlalchemy import select

from app.models import CoordinatorNotice, Goal, Project, User
from app.services import research_director_chat as director_chat
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import _sse_response, _sse_text, _sse_tool
from tests.test_research_director_chat import _me, _post_director_stream, _roles_on


def _execute(app, client, headers, project_id, args, *, current_goal_id=None):
    with app.state.session_factory() as db:
        project = db.get(Project, project_id)
        user = db.get(User, _me(client, headers)["id"])
        return director_chat.execute(
            db, user, project, "send_coordinator_message", args, current_goal_id=current_goal_id,
        )


def _notices(app, goal_id):
    """只取模型训练专家工具写入的通知（目标状态变更等平台事件不计入）。"""
    with app.state.session_factory() as db:
        return [
            r for r in db.scalars(
                select(CoordinatorNotice).where(CoordinatorNotice.goal_id == goal_id)
                .order_by(CoordinatorNotice.id)
            ).all()
            if (r.text or "").startswith(director_chat.COORDINATOR_MESSAGE_PREFIX)
        ]


def _set_goal_state(app, goal_id, state):
    with app.state.session_factory() as db:
        g = db.get(Goal, goal_id)
        g.state = state
        db.commit()


def test_send_coordinator_tool_definition_and_prompt(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="协调者消息工具定义项目")

    def handler(request):
        return _sse_response(*_sse_text("ok"))

    with _roles_on(app, handler):
        data = client.get(f"/api/v1/projects/{p['id']}/director/messages", headers=h_admin1).json()
        tools = {t["name"]: t for t in data["available_tools"]}
        assert "send_coordinator_message" in tools
        assert "协调者" in tools["send_coordinator_message"]["description"]
        assert "send_coordinator_message" in data["system_prompt"]
        assert "send_coordinator_message" in director_chat.DIRECTOR_CHAT_ROLE_RULE
    schema = next(t["function"] for t in director_chat.TOOLS if t["function"]["name"] == "send_coordinator_message")
    params = schema["parameters"]
    assert set(params["properties"]) == {"purpose", "goal_id", "message"}
    assert set(params["required"]) == {"purpose", "message"}
    assert params["additionalProperties"] is False


def test_send_coordinator_message_success_states_and_default_goal(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="协调者消息发送项目")
    g = create_goal(client, h_admin1, p["id"], name="研究中目标")
    gid = g["id"]
    _set_goal_state(app, gid, "研究中")

    # 缺省 goal_id 落到当前查看目标；消息去首尾空白
    ok, summary, body = _execute(
        app, client, h_admin1, p["id"],
        {"purpose": "发送方向纠偏", "message": "  建议优先验证学习率衰减。  "},
        current_goal_id=gid,
    )
    assert ok is True, summary
    data = json.loads(body)
    assert data["ok"] is True and data["goal_id"] == gid and data["state"] == "排队中"
    assert isinstance(data["notice_id"], int)
    rows = _notices(app, gid)
    assert len(rows) == 1
    row = rows[0]
    assert row.id == data["notice_id"]
    assert row.goal_id == gid and row.firm_id == p["firm_id"]
    assert row.text == "【模型训练专家】建议优先验证学习率衰减。"
    assert row.state == "排队中"

    # 显式 goal_id，目标已结束 -> 仅记录
    g2 = create_goal(client, h_admin1, p["id"], name="已结束目标")
    _set_goal_state(app, g2["id"], "已结束")
    ok2, summary2, body2 = _execute(
        app, client, h_admin1, p["id"],
        {"purpose": "发送复盘建议", "goal_id": g2["id"], "message": "复盘建议内容"},
    )
    assert ok2 is True, summary2
    data2 = json.loads(body2)
    assert data2["ok"] is True and data2["goal_id"] == g2["id"] and data2["state"] == "仅记录"
    rows2 = _notices(app, g2["id"])
    assert len(rows2) == 1
    assert rows2[0].text == "【模型训练专家】复盘建议内容"
    assert rows2[0].state == "仅记录" and rows2[0].firm_id == p["firm_id"]


def test_send_coordinator_message_goal_errors(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="协调者消息目标错误项目")
    g = create_goal(client, h_admin1, p["id"], name="本项目目标")
    other = create_project(client, h_admin1, name="协调者消息别处项目")
    other_goal = create_goal(client, h_admin1, other["id"], name="别处目标")

    # 指定不存在 / 不属于本项目的 goal_id
    for bad in (999999, other_goal["id"], 0, "1"):
        ok, summary, body = _execute(
            app, client, h_admin1, p["id"],
            {"purpose": "错误目标", "goal_id": bad, "message": "不应写入"},
        )
        assert ok is False and summary and body == ""
    assert _notices(app, other_goal["id"]) == []

    # 既没有当前目标也没传 goal_id
    ok, summary, body = _execute(
        app, client, h_admin1, p["id"], {"purpose": "缺少目标", "message": "不应写入"},
    )
    assert ok is False and "goal_id" in summary
    assert _notices(app, g["id"]) == []


def test_send_coordinator_message_message_errors(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="协调者消息内容错误项目")
    g = create_goal(client, h_admin1, p["id"], name="内容校验目标")
    gid = g["id"]
    _set_goal_state(app, gid, "研究中")

    for args in (
        {"purpose": "缺少消息"},
        {"purpose": "空消息", "message": ""},
        {"purpose": "空白消息", "message": "   \n  "},
        {"purpose": "超长消息", "message": "长" * (director_chat.COORDINATOR_MESSAGE_MAX + 1)},
        {"purpose": "非字符串消息1", "message": 123},
        {"purpose": "非字符串消息2", "message": ["内容"]},
    ):
        ok, summary, body = _execute(app, client, h_admin1, p["id"], args, current_goal_id=gid)
        assert ok is False and summary and body == "", args
    assert _notices(app, gid) == []

    # 恰好达到上限允许写入
    ok, summary, body = _execute(
        app, client, h_admin1, p["id"],
        {"purpose": "上限消息", "message": "长" * director_chat.COORDINATOR_MESSAGE_MAX},
        current_goal_id=gid,
    )
    assert ok is True, summary
    assert isinstance(json.loads(body)["notice_id"], int)
    rows = _notices(app, gid)
    assert len(rows) == 1
    assert len(rows[0].text) == len(director_chat.COORDINATOR_MESSAGE_PREFIX) + director_chat.COORDINATOR_MESSAGE_MAX


def test_send_coordinator_message_in_stream_turn(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="协调者消息流式项目")
    pid = p["id"]
    g = create_goal(client, h_admin1, pid, name="流式发送目标")
    gid = g["id"]
    _set_goal_state(app, gid, "研究中")
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            return _sse_response(*_sse_tool(
                "send_coordinator_message",
                {"purpose": "发送纠偏消息", "message": "优先验证余弦退火。"},
                call_id="s1",
            ))
        tool_msg = next(m for m in reversed(body["messages"]) if m["role"] == "tool")
        assert tool_msg["tool_call_id"] == "s1"
        assert "排队中" in tool_msg["content"]
        return _sse_response(*_sse_text("已将建议发送给目标协调者。"))

    with _roles_on(app, handler):
        events = _post_director_stream(
            client, h_admin1, pid, {"text": "请纠偏这个目标", "goal_id": gid},
        )
        types = [e["type"] for e in events]
        assert types.count("tool_call") == 1 and types.count("tool_result") == 1
        result = next(e for e in events if e["type"] == "tool_result")
        assert result["name"] == "send_coordinator_message" and result["ok"] is True
        assert types[-1] == "done"
        assert events[-1]["message"]["content"] == "已将建议发送给目标协调者。"
        assert [t["name"] for t in events[-1]["message"]["tools"]] == ["send_coordinator_message"]
    rows = _notices(app, gid)
    assert len(rows) == 1 and rows[0].text == "【模型训练专家】优先验证余弦退火。"
