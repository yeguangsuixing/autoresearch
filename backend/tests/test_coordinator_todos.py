"""协调者待办清单工具：add_todo / list_todos / update_todo 与对外只读接口。

待办清单归属目标（goal 级），跨会话与平台事件共享同一份数据，持久化在
coordinator_todos 表（由 create_all 自动建表）。
"""
import json

from app.models import User
from app.services.coordinator_tools import FIELDS, execute
from tests.conftest import configure_agent
from tests.test_coordinator_stop import _goal, _me


def _goal_with_user(app, client, headers, name):
    """配置 Agent、建目标，返回 (goal_id, user_id)。"""
    configure_agent(client, headers)
    _, g = _goal(client, headers, name)
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, headers)["id"])
        user_id = user.id
    return g["id"], user_id


def _session_and_user(app, headers, user_id):
    """开一个新数据库会话并重取 user，模拟一次独立回合。"""
    db = app.state.session_factory()
    return db, db.get(User, user_id)


def test_tools_registered():
    """三个待办工具均已在 TOOLS 清单注册且字段符合 _tool 格式。"""
    for name in ("add_todo", "list_todos", "update_todo"):
        assert name in FIELDS, name
    assert "content" in FIELDS["add_todo"]
    assert "status" in FIELDS["list_todos"]
    assert set(FIELDS["update_todo"]) >= {"todo_id", "status", "content"}


def test_add_todo_success_and_empty_rejected(app, client, h_admin1):
    gid, user_id = _goal_with_user(app, client, h_admin1, "待办添加")

    db, user = _session_and_user(app, h_admin1, user_id)
    ok, msg, data = execute(db, user, gid, "add_todo", {
        "purpose": "记录行动项", "content": "等待 #5732 训练完成后再复盘",
    })
    db.commit()
    db.close()
    assert ok, msg
    payload = json.loads(data)
    assert payload["ok"] is True
    assert payload["todo"]["content"] == "等待 #5732 训练完成后再复盘"
    assert payload["todo"]["status"] == "pending"
    assert payload["todo"]["created_at"] and payload["todo"]["updated_at"]
    assert payload["total_pending"] == 1

    # 空 content（纯空白）被拒，错误信息明确
    db, user = _session_and_user(app, h_admin1, user_id)
    ok, msg, _d = execute(db, user, gid, "add_todo", {"purpose": "空白内容", "content": "   "})
    assert not ok and "content" in msg, msg

    # 缺 content 同样被拒
    ok, msg, _d = execute(db, user, gid, "add_todo", {"purpose": "缺参数"})
    assert not ok and "content" in msg, msg
    db.close()

    # 第二条入库：total_pending 递增
    db, user = _session_and_user(app, h_admin1, user_id)
    ok, msg, data = execute(db, user, gid, "add_todo", {"purpose": "第二条", "content": "提醒用户确认测试集"})
    db.commit()
    db.close()
    assert ok, msg
    assert json.loads(data)["total_pending"] == 2


def test_list_todos_order_and_status_filter(app, client, h_admin1):
    gid, user_id = _goal_with_user(app, client, h_admin1, "待办列表")

    db, user = _session_and_user(app, h_admin1, user_id)
    for text in ("第一条", "第二条", "第三条"):
        ok, msg, _d = execute(db, user, gid, "add_todo", {"purpose": "p", "content": text})
        assert ok, msg
    db.commit()

    # 全部：按加入顺序（sort_id、id）排列
    ok, _msg, data = execute(db, user, gid, "list_todos", {})
    payload = json.loads(data)
    assert [t["content"] for t in payload["todos"]] == ["第一条", "第二条", "第三条"]
    assert payload["pending_count"] == 3 and payload["done_count"] == 0

    # 标记第二条 done 后，过滤与计数同步变化
    second_id = payload["todos"][1]["id"]
    ok, _m, _d = execute(db, user, gid, "update_todo", {"todo_id": second_id, "status": "done"})
    assert ok
    db.commit()

    ok, _msg, data = execute(db, user, gid, "list_todos", {"status": "pending"})
    payload = json.loads(data)
    assert [t["content"] for t in payload["todos"]] == ["第一条", "第三条"]
    assert payload["pending_count"] == 2 and payload["done_count"] == 1

    ok, _msg, data = execute(db, user, gid, "list_todos", {"status": "done"})
    payload = json.loads(data)
    assert [t["content"] for t in payload["todos"]] == ["第二条"]

    # 非法 status 被拒
    ok, msg, _d = execute(db, user, gid, "list_todos", {"status": "bogus"})
    assert not ok and "status" in msg
    db.rollback()
    db.close()


def test_update_todo_status_and_content(app, client, h_admin1):
    gid, user_id = _goal_with_user(app, client, h_admin1, "待办更新")

    db, user = _session_and_user(app, h_admin1, user_id)
    ok, _m, data = execute(db, user, gid, "add_todo", {"purpose": "p", "content": "原始内容"})
    assert ok
    todo_id = json.loads(data)["todo"]["id"]
    db.commit()

    # 改状态
    ok, msg, data = execute(db, user, gid, "update_todo", {"todo_id": todo_id, "status": "done"})
    assert ok and "done" in msg, msg
    todo = json.loads(data)["todo"]
    assert todo["status"] == "done" and todo["content"] == "原始内容"

    # 改内容（状态保留）
    ok, _m, data = execute(db, user, gid, "update_todo", {"todo_id": todo_id, "content": "改写后的待办"})
    todo = json.loads(data)["todo"]
    assert ok and todo["content"] == "改写后的待办" and todo["status"] == "done"

    # 状态与内容同时更新
    ok, _m, data = execute(db, user, gid, "update_todo", {
        "todo_id": todo_id, "status": "pending", "content": "重新打开并改写",
    })
    todo = json.loads(data)["todo"]
    assert ok and todo["status"] == "pending" and todo["content"] == "重新打开并改写"

    # 取消
    ok, _m, data = execute(db, user, gid, "update_todo", {"todo_id": todo_id, "status": "cancelled"})
    assert ok and json.loads(data)["todo"]["status"] == "cancelled"
    db.commit()

    # 什么都不更新被拒
    ok, msg, _d = execute(db, user, gid, "update_todo", {"todo_id": todo_id})
    assert not ok, msg
    db.rollback()
    db.close()


def test_update_todo_missing_and_cross_goal(app, client, h_admin1):
    gid_a, user_id = _goal_with_user(app, client, h_admin1, "待办归属A")

    db, user = _session_and_user(app, h_admin1, user_id)
    ok, _m, data = execute(db, user, gid_a, "add_todo", {"purpose": "p", "content": "目标A的待办"})
    assert ok
    todo_id = json.loads(data)["todo"]["id"]
    db.commit()

    # 不存在的 todo_id
    ok, msg, _d = execute(db, user, gid_a, "update_todo", {"todo_id": 999999, "status": "done"})
    assert not ok and "待办不存在" in msg, msg

    # 同一所有者的另一个目标：跨 goal 的 todo_id 必须报错
    _p, g_b = _goal(client, h_admin1, "待办归属B")
    ok, msg, _d = execute(db, user, g_b["id"], "update_todo", {"todo_id": todo_id, "status": "done"})
    assert not ok and "待办不存在" in msg, msg

    # 合法更新仍然成功
    ok, _m, _d = execute(db, user, gid_a, "update_todo", {"todo_id": todo_id, "status": "done"})
    assert ok
    db.commit()
    db.close()


def test_todos_shared_across_sessions(app, client, h_admin1):
    """不同会话上下文（含平台事件回合）写待办：清单为 goal 级，读写同一份数据。"""
    gid, user_id = _goal_with_user(app, client, h_admin1, "跨会话待办")

    # 默认会话上下文写入
    db, user = _session_and_user(app, h_admin1, user_id)
    ok, msg, _d = execute(db, user, gid, "add_todo", {"purpose": "p", "content": "默认会话写的"})
    assert ok, msg
    db.commit()
    db.close()

    # 新建非默认会话（模拟用户在另一个会话里操作）
    r = client.post(f"/api/v1/goals/{gid}/coordinator/sessions", headers=h_admin1, json={"title": "二号会话"})
    assert r.status_code == 200, r.text
    session_b = r.json()["session"]
    assert session_b["id"]

    # 非默认会话上下文写入第二条
    db, user = _session_and_user(app, h_admin1, user_id)
    ok, msg, _d = execute(db, user, gid, "add_todo", {"purpose": "p", "content": "二号会话写的"})
    assert ok, msg
    db.commit()
    db.close()

    # 平台事件回合（无具体会话）写入第三条
    db, user = _session_and_user(app, h_admin1, user_id)
    ok, msg, _d = execute(db, user, gid, "add_todo", {"purpose": "p", "content": "平台事件回合写的"})
    assert ok, msg
    db.commit()

    # 任意会话读到的都是合并后的同一份清单
    ok, _m, data = execute(db, user, gid, "list_todos", {})
    contents = [t["content"] for t in json.loads(data)["todos"]]
    assert contents == ["默认会话写的", "二号会话写的", "平台事件回合写的"]
    db.close()


def test_coordinator_todos_route(app, client, h_admin1, h_member1):
    """GET /goals/{id}/coordinator/todos：仅返回 pending，需登录且目标对用户可见。"""
    gid, user_id = _goal_with_user(app, client, h_admin1, "待办接口")

    db, user = _session_and_user(app, h_admin1, user_id)
    for text in ("待办一", "待办二", "待办三"):
        ok, msg, _d = execute(db, user, gid, "add_todo", {"purpose": "p", "content": text})
        assert ok, msg
    db.commit()

    url = f"/api/v1/goals/{gid}/coordinator/todos"
    r = client.get(url, headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [t["content"] for t in body["todos"]] == ["待办一", "待办二", "待办三"]
    assert all(t["status"] == "pending" for t in body["todos"])
    assert body["pending_count"] == 3 and body["done_count"] == 0

    # 标记一条 done、一条 cancelled 后，接口只返回剩下的 pending
    todos = body["todos"]
    ok, _m, _d = execute(db, user, gid, "update_todo", {"todo_id": todos[0]["id"], "status": "done"})
    assert ok
    ok, _m, _d = execute(db, user, gid, "update_todo", {"todo_id": todos[1]["id"], "status": "cancelled"})
    assert ok
    db.commit()
    db.close()

    body = client.get(url, headers=h_admin1).json()
    assert [t["content"] for t in body["todos"]] == ["待办三"]
    assert body["pending_count"] == 1 and body["done_count"] == 1

    # status=all 也能取到 done/cancelled 的完整历史
    r_all2 = client.get(url + "?status=all", headers=h_admin1).json()
    assert [t["status"] for t in r_all2["todos"]] == ["done", "cancelled", "pending"]

    # 同企业但非项目所有者且项目未共享：不可见（404）
    r = client.get(url, headers=h_member1)
    assert r.status_code == 404, r.text

    # 未登录：拒绝
    r = client.get(url)
    assert r.status_code in (401, 403), r.text
