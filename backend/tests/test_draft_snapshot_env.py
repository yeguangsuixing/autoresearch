"""``agent._draft_snapshot``（草稿流式 done 事件附带的 draft 快照）的 env 摘要应与 GET 草稿响应同口径。"""

from app.models import ConversationDraft, User
from app.services import agent as agent_svc
from tests.conftest import create_project

ENV_PAYLOAD = {
    "name": "A100 训练机",
    "host": "10.0.0.5",
    "port": 22,
    "username": "trainer",
    "auth_type": "password",
    "password": "s3cret-pw",
    "remote_root": "/data/orbit",
    "reference_dir": "/data/ref-project",
    "activate_cmd": "source /opt/conda/etc/profile.d/conda.sh && conda activate train",
    "max_parallel": 2,
    "note": "内网机",
}


def _create_env(client, headers, **overrides):
    payload = dict(ENV_PAYLOAD)
    payload.update(overrides)
    r = client.post("/api/v1/training-envs", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return r.json()


def _snapshot(app, draft_id):
    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, draft_id)
        user = db.get(User, draft.user_id)
        return agent_svc._draft_snapshot(draft, db, user)


def test_draft_snapshot_includes_env_summary(client, h_admin1, h_admin2, app):
    r = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"})
    created = r.json()
    assert r.status_code == 200 and created["env"] is None and created["test_env"] is None
    assert "env" in created and "test_env" in created
    draft_id = created["id"]
    assert _snapshot(app, draft_id)["env"] is None

    e1 = _create_env(client, h_admin1)
    e2 = _create_env(client, h_admin2, name="他人环境", host="10.0.0.9")
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft_id)
        d.env_id = e1["id"]
        db.commit()

    detail = client.get(f"/api/v1/projects/chat-drafts/{draft_id}", headers=h_admin1).json()
    snap = _snapshot(app, draft_id)
    assert snap["env"] == detail["env"] == {
        "id": e1["id"], "name": "A100 训练机", "host": "10.0.0.5", "port": 22,
        "username": "trainer", "remote_root": "/data/orbit", "reference_dir": "/data/ref-project",
    }

    # 草稿指向他人环境时不展示
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft_id)
        d.env_id = e2["id"]
        db.commit()
    assert _snapshot(app, draft_id)["env"] is None

    # 草稿自身未绑定 env_id 时回退项目绑定的环境（与 _draft_response 同口径）
    project = create_project(client, h_admin1, name="绑定环境的项目")
    pid = project["id"]
    assert client.put(
        f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": e1["id"]},
    ).status_code == 200
    m = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1)
    assert m.status_code == 200, m.text
    modify_created = m.json()
    assert "env" in modify_created and "test_env" in modify_created
    modify_id = modify_created["id"]
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, modify_id)
        d.env_id = None
        db.commit()
    modify_detail = client.get(f"/api/v1/projects/chat-drafts/{modify_id}", headers=h_admin1).json()
    assert _snapshot(app, modify_id)["env"] == modify_detail["env"]
    assert modify_detail["env"]["id"] == e1["id"]
