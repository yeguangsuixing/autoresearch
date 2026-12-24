import json

from app.models import Goal, User
from app.services import coordinator
from app.services.coordinator_tools import FIELDS, execute
from tests.conftest import configure_agent
from tests.test_coordinator_stop import _goal, _me


def test_goal_tools(app, client, h_admin1, h_admin2):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "工具验证")
    gid = g["id"]
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, h_admin1)["id"])
        other = db.get(User, _me(client, h_admin2)["id"])
        assert not execute(db, other, gid, "read_plan", {})[0]
        assert not execute(db, other, gid, "write_guidance", {"guide": "bad"})[0]
        assert not execute(db, user, gid, "get_experiments", {"goal_id": gid + 1})[0]
        assert execute(db, user, gid, "write_guidance", {"guide": "check"})[0]
        assert db.get(Goal, gid).guide == "check"
        # 计划归协调者维护：write_plan 可写、read_plan 读计划；read_strategy 只读研究战略
        assert "write_plan" in FIELDS and "read_strategy" in FIELDS and "read_plan" in FIELDS
        assert "read_guidance" in FIELDS
        ok, msg, data = execute(db, user, gid, "write_plan", {
            "purpose": "记录本目标计划", "summary": "工具验证计划",
            "ideas": [{"title": "几何增强", "change": "加入随机裁剪"}],
        })
        assert ok and "计划已更新" in msg, msg
        plan = json.loads(execute(db, user, gid, "read_plan", {})[2])
        assert plan["exists"] is True and plan["summary"] == "工具验证计划"
        assert plan["ideas"][0]["title"] == "几何增强"
        ok, _msg, data = execute(db, user, gid, "read_strategy", {})
        assert ok and json.loads(data) is None  # 尚未生成项目研究战略，计划不会冒充战略
        assert json.loads(execute(db, user, gid, "get_experiments", {})[2])[0]["serial"] == 1
        assert not execute(db, user, gid, "get_agent_messages", {"serial": 999})[0]
        coordinator.developer_feedback(db, user, gid, "review")
        assert coordinator.list_messages(db, user, gid)["messages"][-1]["created_at"]
        assert coordinator.list_messages(db, user, gid)["messages"][-1]["role"] == "developer"


def test_read_guidance(app, client, h_admin1, h_admin2):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "方向指导读取")
    gid = g["id"]
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, h_admin1)["id"])
        other = db.get(User, _me(client, h_admin2)["id"])
        # 非所有者不能读取；参数只允许公共 purpose
        assert not execute(db, other, gid, "read_guidance", {})[0]
        assert not execute(db, user, gid, "read_guidance", {"guide": "x"})[0]
        ok, msg, data = execute(db, user, gid, "read_guidance", {"purpose": "确认当前方向指导"})
        assert ok and json.loads(data) == {"guide": ""}
        assert msg == "当前目标尚未设置方向指导"
        assert db.get(Goal, gid).guide in (None, "")
        # 写入后再读取，返回刚写入的指导且不改变其内容
        assert execute(db, user, gid, "write_guidance", {"guide": "保留强增强方向"})[0]
        ok, msg, data = execute(db, user, gid, "read_guidance", {"purpose": "确认写入结果"})
        assert ok and json.loads(data) == {"guide": "保留强增强方向"}
        assert msg == "已读取方向指导（7 字）"
        assert db.get(Goal, gid).guide == "保留强增强方向"


def test_ask_user_tool(app, client, h_admin1, monkeypatch):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "提问测试")
    gid = g["id"]
    monkeypatch.setattr(app.state.settings, "llm_agents_enabled", True)
    url = f"/api/v1/goals/{gid}/coordinator/messages"
    data = client.get(url, headers=h_admin1).json()
    tools = {t["name"]: t for t in data["available_tools"]}
    assert "ask_user" in tools
    assert "向用户提问" in tools["ask_user"]["description"]
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, h_admin1)["id"])
        ok, msg, body = execute(db, user, gid, "ask_user", {
            "purpose": "确认评估口径",
            "questions": [
                {"question": "本轮以哪个测试集为准？", "options": [{"label": "基准测试集"}, {"label": "唤醒测试集", "description": "只看唤醒率"}]},
                {"question": "最多跑几轮？"},
            ],
        })
        assert ok and "2 个问题" in msg
        payload = json.loads(body)
        assert [q["question"] for q in payload["questions"]] == ["本轮以哪个测试集为准？", "最多跑几轮？"]
        assert payload["questions"][0]["options"][1] == {"label": "唤醒测试集", "description": "只看唤醒率"}
        assert payload["questions"][1]["options"] == []

        bad, bad_msg, _ = execute(db, user, gid, "ask_user", {"questions": []})
        assert not bad and "questions" in bad_msg


def test_compact():
    history = [{"role": "user", "content": str(i)} for i in range(40)]
    output = coordinator.compact_history(history, 500)
    assert len(output) < len(history) and output[-1] == history[-1]
    out2, info = coordinator.compact_history_info(history, 500)
    assert out2 == output
    assert info["compacted"] is True
    assert info["dropped_messages"] > 0 and info["kept_messages"] >= 0
    assert info["total_messages"] == len(history) and info["summary"]


def test_stop_owner_only(app, client, h_admin1, h_admin2, h_member1, monkeypatch):
    from app.models import Experiment
    from app.services import goals

    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "停止测试")
    gid = g["id"]
    url = f"/api/v1/goals/{gid}/coordinator/messages"
    unauth = client.get(url, headers=h_admin1).json()
    assert not unauth["available_tools"]
    # 未启用 Agent 时不返回上下文/压缩快照
    assert unauth["context"] is None and unauth["compression"] is None
    monkeypatch.setattr(app.state.settings, "llm_agents_enabled", True)
    data = client.get(url, headers=h_admin1).json()
    # 上下文占用：与专家对话同构，包含固定分区
    ctx = data["context"]
    assert ctx and ctx["configured"] is True and ctx["total"] > 0
    assert [p["key"] for p in ctx["parts"]] == ["system", "tools", "context", "summary", "messages"]
    assert ctx["used"] >= 0 and 0 <= ctx["percent"] <= 100
    comp = data["compression"]
    assert comp and comp["total_messages"] == 0 and comp["compacted"] is False
    assert "stop_experiment" in data["system_prompt"]
    assert any(t["name"] == "stop_experiment" for t in data["available_tools"])
    names = [t["name"] for t in data["available_tools"]]
    assert "release_slot" in names
    # 冻结/解冻是同一类操作，清单里相邻展示
    assert names.index("release_slot") == names.index("freeze_slot") + 1
    assert "read_guidance" in data["system_prompt"]
    assert any(t["name"] == "read_guidance" for t in data["available_tools"])
    assert "exampleSecret" not in coordinator._public_prompt("api_key=exampleSecret")
    calls = []
    monkeypatch.setattr(goals, "_kill_remote_experiment", lambda *a: calls.append(a[2].serial))
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, h_admin1)["id"])
        other = db.get(User, _me(client, h_admin2)["id"])
        exp = db.query(Experiment).filter_by(goal_id=gid, serial=1).one()
        exp.remote_dir = "/mock"
        db.commit()

        def stop(text, actor=user, **extra):
            args = {"serial": 1, "reason": "调整方向", **extra}
            return execute(db, actor, gid, "stop_experiment", args, instruction=text)

        cmd = "请停止实验 #1"
        for text in ("", "不要停止实验 #1", "停止实验 #2", "停止实验 #1？"):
            assert not stop(text)[0]
        assert not stop(cmd, other)[0]
        assert not stop(cmd, goal_id=gid + 1)[0]
        assert not stop(cmd, reason=" ")[0]
        assert not calls
        # 一条消息里包含多条指令（多行、夹在其他话里）也应放行
        ok, msg, _ = stop("先按计划来：\n停止实验 #1\n停止实验 #2")
        assert ok and "已释放" in msg
        assert exp.state == "interrupted" and "调整方向" in exp.note
        assert exp.slot not in db.get(Goal, gid).held
        assert stop(cmd)[0] and calls == [1]
        pid = db.get(Goal, gid).project.id
    client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})
    shared = client.get(url, headers=h_member1).json()
    assert not shared["system_prompt"] and not shared["available_tools"]

def test_release_slot_by_owner_instruction(app, client, h_admin1):
    """解冻：所有者明确要求时解除槽位冻结；不停止运行中的实验。"""
    from app.models import Experiment

    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "解冻测试")
    gid = g["id"]
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, h_admin1)["id"])
        exp = db.query(Experiment).filter_by(goal_id=gid, serial=1).one()
        goal = db.get(Goal, gid)
        goal.held = [exp.slot]
        goal.state = "干预中"
        db.commit()
        slot = exp.slot

        def release(text):
            return execute(db, user, gid, "release_slot", {"serial": 1, "reason": "确认空闲"}, instruction=text)

        for text in ("", "不要解冻槽位 %d" % slot, "解冻槽位 %d" % (slot + 1), "为什么解冻槽位 %d？" % slot):
            assert not release(text)[0]
        # 自然人说话：没点号码也能按意图解冻
        ok, msg, _ = release("那个槽位可以继续派实验了，谢谢")
        assert ok and "已解除" in msg
        goal = db.get(Goal, gid)
        db.refresh(goal)
        assert slot not in goal.held and goal.state == "研究中"
        ok, msg, _ = release("解冻槽位 %d" % slot)
        assert ok and "未冻结" in msg
