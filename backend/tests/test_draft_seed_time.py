"""草稿开场消息带 created_at（避免前端显示「时间未知」）。"""

from app.models import ConversationDraft
from tests.conftest import create_project


def test_new_draft_seed_message_has_created_at(client, h_admin1):
    r = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"})
    assert r.status_code == 200, r.text
    msg = r.json()["messages"][0]
    assert msg["role"] == "assistant"
    assert msg["created_at"], "种子开场消息应带 created_at"
    # 格式与其它消息一致：YYYY-MM-DD HH:MM:SS
    assert len(msg["created_at"]) == 19


def test_modify_draft_seed_message_has_created_at(client, h_admin1):
    project = create_project(client, h_admin1)
    r = client.post(f"/api/v1/projects/{project['id']}/modify-drafts", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    msgs = r.json()["messages"]
    # 修改草稿会续接该项目历史对话（新项目创建对话的记录），最后一条是修改项目开场消息
    assert all(m.get("created_at") for m in msgs), "修改项目对话所有开场消息都应带 created_at"
    msg = msgs[-1]
    assert "修改项目" in msg["content"]
    assert msg["created_at"], "修改项目开场消息应带 created_at"
    assert len(msg["created_at"]) == 19


def test_legacy_single_seed_message_falls_back_to_draft_created_at(client, h_admin1, app):
    project = create_project(client, h_admin1)
    with app.state.session_factory() as db:
        d = ConversationDraft(
            firm_id=1, user_id=1, project_id=project["id"], kind="modify",
            values=["旧项目", "", "", "", "", ""], rows=[], tests=[],
            messages=[{"role": "assistant", "content": "**修改项目**：旧种子消息"}],
            index=-1, status="draft",
        )
        db.add(d)
        db.commit()
        draft_id = d.id
    r = client.get(f"/api/v1/projects/chat-drafts/{draft_id}", headers=h_admin1)
    assert r.status_code == 200, r.text
    msg = r.json()["messages"][0]
    assert msg["created_at"], "旧草稿单条种子消息应回退为草稿创建时间，而不是显示时间未知"


def test_legacy_multi_message_history_kept_as_is(client, h_admin1, app):
    project = create_project(client, h_admin1)
    with app.state.session_factory() as db:
        d = ConversationDraft(
            firm_id=1, user_id=1, project_id=project["id"], kind="modify",
            values=["旧项目", "", "", "", "", ""], rows=[], tests=[],
            messages=[
                {"role": "assistant", "content": "旧种子消息"},
                {"role": "user", "content": "改一下环境"},
            ],
            index=-1, status="draft",
        )
        db.add(d)
        db.commit()
        draft_id = d.id
    r = client.get(f"/api/v1/projects/chat-drafts/{draft_id}", headers=h_admin1)
    assert r.status_code == 200, r.text
    msgs = r.json()["messages"]
    # 多消息历史没有时间戳时不在 DTO 层硬补，保持旧数据原样
    assert "created_at" not in msgs[0]
    assert "created_at" not in msgs[1]
