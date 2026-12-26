"""项目页保留对话记录：详情返回消息、共享成员不可见、修改草稿续接历史且确认不重复写入。"""

from __future__ import annotations

from tests.conftest import confirm_project, create_project


def test_project_detail_messages_and_modify_draft_continuation(client, h_admin1, h_member1):
    project = create_project(client, h_admin1, name="对话保留项目")
    pid = project["id"]

    detail = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    msgs = detail["messages"]
    assert msgs, "确认后项目详情应返回对话记录"
    assert any(m["role"] == "user" and "对话保留项目" in m["content"] for m in msgs)
    assert any(m["role"] == "assistant" for m in msgs)
    assert sorted(msgs[0].keys()) == ["content", "created_at", "id", "role"]

    # 列表接口不携带完整对话，避免项目多时响应膨胀
    listing = client.get("/api/v1/projects", headers=h_admin1).json()
    listed = next(x for x in listing["projects"] if x["id"] == pid)
    assert listed["messages"] == []

    # 共享成员看不到项目对话
    r = client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})
    assert r.status_code == 200
    shared = client.get(f"/api/v1/projects/{pid}", headers=h_member1).json()
    assert shared["messages"] == []

    # 修改草稿续接历史对话，最后一条是新的修改项目开场消息
    md = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1, json={}).json()
    assert len(md["messages"]) >= 2
    assert any("对话保留项目" in m["content"] for m in md["messages"][:-1])
    assert "修改项目" in md["messages"][-1]["content"]
    assert all("from_history" not in m for m in md["messages"])

    # 修改并确认：只追加本次新对话，不重复复制带入的历史消息
    r = client.post(f"/api/v1/projects/chat-drafts/{md['id']}/messages", headers=h_admin1, json={"text": "名称：对话保留项目 v2"})
    assert r.status_code == 200, r.text
    r = client.put(f"/api/v1/projects/chat-drafts/{md['id']}/rows", headers=h_admin1, json={"rows": [["新数据", "本地", "/data/new", 1, 0, ""]]})
    assert r.status_code == 200, r.text
    modified = confirm_project(client, h_admin1, md["id"])
    assert modified["name"] == "对话保留项目 v2"
    new_texts = [m["content"] for m in modified["messages"]]
    for old in msgs:
        assert new_texts.count(old["content"]) == 1, (old["content"], new_texts.count(old["content"]))
    assert len(modified["messages"]) > len(msgs)
    assert any("v2" in t for t in new_texts)
