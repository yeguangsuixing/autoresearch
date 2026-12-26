import copy

from sqlalchemy import select

from app.core.security import decrypt_secret
from app.models import AgentConfig
from tests.conftest import DEFAULT_ROWS, PW, configure_agent, confirm_project, create_goal, create_project, login


def test_health_and_login(client):
    from app.core.config import Settings

    assert client.get("/api/v1/healthz").json()["ok"] is True
    assert Settings.model_fields["seed_demo"].default is False
    # 默认未开启 seed_demo：演示账号入口返回空列表，不泄露真实用户邮箱与固定密码
    demo = client.get("/api/v1/auth/demo-accounts")
    assert demo.status_code == 200
    assert demo.json() == []
    assert client.post("/api/v1/auth/login", json={"email": "admin1@test.local", "password": "wrong"}).status_code == 401
    r = client.post("/api/v1/auth/login", json={"email": "admin1@test.local", "password": PW})
    assert r.status_code == 200
    token = r.json()["token"]
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["name"] == "林澈"
    assert me.json()["is_admin"] is True
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": "Bearer bad"}).status_code == 401


def test_agent_config_validation_and_encryption(client, h_admin1, app):
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "http://api.example.com/v1", "model": "m", "api_key": "secret-key-1234", "system_prompt": "规则"},
    )
    assert r.status_code == 422
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "https://api.example.invalid/v1", "model": "m", "system_prompt": "规则"},
    )
    assert r.status_code == 422
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "https://api.example.invalid/v1", "model": "orbit-demo", "api_key": "secret-key-1234", "system_prompt": "规则", "context_tokens": 32000},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["configured"] is True and data["context_tokens"] == 32000 and data["usage_ready"] is True
    assert "secret-key-1234" not in str(data)
    assert data["api_key_masked"].endswith("1234")
    with app.state.session_factory() as db:
        cfg = db.scalar(select(AgentConfig))
        assert "secret-key-1234" not in cfg.api_key_enc
        assert decrypt_secret(cfg.api_key_enc, app.state.settings.fernet_secret) == "secret-key-1234"
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "https://api.example.invalid/v2", "model": "orbit-demo-2", "system_prompt": "规则2"},
    )
    assert r.status_code == 200
    with app.state.session_factory() as db:
        cfg = db.scalar(select(AgentConfig))
        assert decrypt_secret(cfg.api_key_enc, app.state.settings.fernet_secret) == "secret-key-1234"
    assert client.get("/api/v1/me/agent-config", headers=login(client, "member1@test.local")).json()["configured"] is False
    # 局域网地址（如内网中转 / 局域网 Ollama）允许 http
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "http://192.168.1.10:3000/v1", "model": "m", "system_prompt": "规则"},
    )
    assert r.status_code == 200 and r.json()["base_url"] == "http://192.168.1.10:3000/v1"


def test_prompt_templates_save_reset_preview(client, h_admin1):
    r = client.get("/api/v1/me/prompts", headers=h_admin1)
    assert r.status_code == 200
    data = r.json()
    assert len(data["templates"]) == 4
    assert len(data["defaults"]) == 4
    assert data["roles"] == ["新建项目", "修改项目", "协调者 → 执行者 Agent", "协调者对话"]
    custom = ["新项目模板X", "改项目模板X", "派发模板X", "协调者对话模板X"]
    r = client.put("/api/v1/me/prompts", headers=h_admin1, json={"templates": custom})
    assert r.status_code == 200 and r.json()["templates"] == custom
    r = client.put("/api/v1/me/prompts", headers=h_admin1, json={"templates": ["", "b", "c"]})
    assert r.status_code == 422
    r = client.put("/api/v1/me/prompts", headers=h_admin1, json={"templates": custom + ["多出来"]})
    assert r.status_code == 422
    r = client.post("/api/v1/me/prompts/0/reset", headers=h_admin1)
    assert r.status_code == 200
    assert r.json()["templates"][0] == data["defaults"][0]
    assert r.json()["templates"][1] == "改项目模板X"
    # 已删除「新建目标」模板：旧编号 2 现在是「协调者 → 执行者 Agent」，4 越界
    r = client.post("/api/v1/me/prompts/preview", headers=h_admin1, json={"role": 2, "template": "预览派发模板", "system_prompt": "系统规则"})
    assert r.status_code == 200
    preview = r.json()["preview"]
    assert "系统规则" in preview and "【协调者 → 执行者 Agent】" in preview and "预览派发模板" in preview
    r = client.post("/api/v1/me/prompts/preview", headers=h_admin1, json={"role": 3, "template": "预览对话模板", "system_prompt": "系统规则"})
    assert r.status_code == 200 and "【协调者对话】" in r.json()["preview"] and "预览对话模板" in r.json()["preview"]
    r = client.post("/api/v1/me/prompts/preview", headers=h_admin1, json={"role": 4, "template": "x", "system_prompt": "系统规则"})
    assert r.status_code == 422
    r = client.post("/api/v1/me/prompts/4/reset", headers=h_admin1)
    assert r.status_code == 422


def test_legacy_executor_default_template_auto_upgrades(client, h_admin1, app):
    """仍等于旧默认（含「实验工作区 Agent（实验执行者）」）的执行者模板会自动升级为新的「执行者 Agent」默认值。"""
    from app.models import PromptTemplate, User
    from app.services import prompts

    r = client.get("/api/v1/me/prompts", headers=h_admin1)
    assert r.status_code == 200
    assert "执行者 Agent" in r.json()["defaults"][2]
    with app.state.session_factory() as db:
        user = db.scalar(select(User).where(User.email == "admin1@test.local"))
        row = db.scalar(select(PromptTemplate).where(PromptTemplate.user_id == user.id, PromptTemplate.role == 2))
        row.content = prompts._LEGACY_EXECUTOR_DEFAULT
        db.commit()
    r = client.get("/api/v1/me/prompts", headers=h_admin1)
    assert r.status_code == 200
    tpl = r.json()["templates"][2]
    assert tpl == r.json()["defaults"][2]
    assert "你的角色是「执行者 Agent」" in tpl and "实验工作区 Agent" not in tpl


def test_create_project_via_chat_and_visibility(client, h_admin1, h_member1, h_admin2, h_platform, app):
    r = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"})
    draft = r.json()
    assert draft["ready"] is False and draft["rows"] == []
    r = client.post(f"/api/v1/projects/chat-drafts/{draft['id']}/confirm", headers=h_admin1, json={})
    assert r.status_code == 422
    bad = copy.deepcopy(DEFAULT_ROWS)
    bad[0][3] = -1
    assert client.put(f"/api/v1/projects/chat-drafts/{draft['id']}/rows", headers=h_admin1, json={"rows": bad}).status_code == 422
    bad = copy.deepcopy(DEFAULT_ROWS)
    bad[1][2] = bad[0][2]
    assert client.put(f"/api/v1/projects/chat-drafts/{draft['id']}/rows", headers=h_admin1, json={"rows": bad}).status_code == 422
    bad = [["公网数据", "通用", "/data/pub", 1, 2, "http://insecure"]]
    assert client.put(f"/api/v1/projects/chat-drafts/{draft['id']}/rows", headers=h_admin1, json={"rows": bad}).status_code == 422

    project = create_project(client, h_admin1, name="私有CNN", task="CNN 图像分类")
    assert project["version"] == 1 and project["dataset_version"] == 1 and project["mine"] is True
    pid = project["id"]
    assert len(project["dataset"]["rows"]) == 2
    assert project["tests"] == [["基准测试集", "/data/test", ""]]
    r = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"})
    d2 = r.json()
    r = client.post(f"/api/v1/projects/chat-drafts/{d2['id']}/messages", headers=h_admin1, json={"text": "名称：我的项目"})
    assert r.status_code == 200
    body = r.json()
    assert body["values"][0] == "我的项目"
    assert "新建项目" in body["last_prompt"]
    md = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1).json()
    assert md["kind"] == "modify" and md["values"][0] == "私有CNN"
    r = client.post(f"/api/v1/projects/chat-drafts/{md['id']}/messages", headers=h_admin1, json={"text": "任务：语音降噪"})
    assert "跨领域" in r.json()["messages"][-1]["content"]
    client.post(f"/api/v1/projects/chat-drafts/{md['id']}/messages", headers=h_admin1, json={"text": "名称：私有CNN v2"})
    rows2 = copy.deepcopy(DEFAULT_ROWS)
    rows2.append(["新数据", "本地", "/data/new", 2, 0, ""])
    r = client.put(f"/api/v1/projects/chat-drafts/{md['id']}/rows", headers=h_admin1, json={"rows": rows2})
    assert r.status_code == 200 and r.json()["ds_changed"] is True
    modified = confirm_project(client, h_admin1, md["id"])
    assert modified["version"] == 2 and modified["dataset_version"] == 2 and modified["name"] == "私有CNN v2"
    assert len(modified["dataset"]["rows"]) == 3
    fresh = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    assert fresh["id"] != md["id"] and fresh["values"] == ["", "", "", "", "", ""]
    listing = client.get(f"/api/v1/projects/chat-drafts/{fresh['id']}", headers=h_admin1)
    assert listing.status_code == 200

    assert client.get(f"/api/v1/projects/{pid}", headers=h_member1).status_code == 404
    r = client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})
    assert r.status_code == 200 and r.json()["share"] is True
    view = client.get(f"/api/v1/projects/{pid}", headers=h_member1)
    assert view.status_code == 200
    assert view.json()["mine"] is False
    assert "隐藏" in view.json()["dataset"]["rows"][0][2]
    assert client.patch(f"/api/v1/projects/{pid}/share", headers=h_member1, json={"share": False}).status_code == 403
    assert client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_member1).status_code == 403
    assert client.put(f"/api/v1/projects/{pid}/datasets", headers=h_member1, json={"rows": DEFAULT_ROWS}).status_code == 403
    assert client.post(f"/api/v1/projects/{pid}/tests", headers=h_member1, json={"name": "x", "path": "/x"}).status_code == 403
    assert client.get(f"/api/v1/projects/{pid}", headers=h_admin2).status_code == 404
    assert client.post("/api/v1/goals", headers=h_admin2, json={"project_id": pid, "name": "x", "target": [96, None, None], "tests": [["基准测试集", "/data/test"]], "concurrency": 1}).status_code == 404
    assert [p["id"] for p in client.get("/api/v1/projects?scope=mine", headers=h_admin1).json()["projects"]] == [pid]
    shared = client.get("/api/v1/projects?scope=shared", headers=h_member1).json()["projects"]
    assert [p["id"] for p in shared] == [pid]
    assert client.post("/api/v1/projects/chat-drafts", headers=h_platform, json={"kind": "new"}).status_code == 403


def test_test_suite_append_and_snapshots(client, h_admin1, h_member1, app):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="快照项目", task="CNN 图像分类")
    pid = project["id"]
    goal = create_goal(client, h_admin1, pid, name="旧目标", target=[96, None, None], tests=[["基准测试集", "/data/test"]])
    assert goal["tests"] == [["基准测试集", "/data/test", ""]]
    assert goal["dataset"]["ver"] == 1
    r = client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "噪声测试", "path": "/data/test_noise"})
    assert r.status_code == 200
    assert [t[0] for t in r.json()["tests"]] == ["基准测试集", "噪声测试"]
    assert client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "噪声测试", "path": "/data/other"}).status_code == 422
    old = client.get(f"/api/v1/goals/{goal['id']}", headers=h_admin1).json()
    assert [t[0] for t in old["tests"]] == ["基准测试集"]
    assert old["dataset"]["ver"] == 1
    g2 = create_goal(client, h_admin1, pid, name="新目标", target=[96, None, None], tests=[["基准测试集", "/data/test"], ["噪声测试", "/data/test_noise"]])
    assert len(g2["tests"]) == 2
    rows2 = copy.deepcopy(DEFAULT_ROWS)
    rows2.append(["新增数据", "本地", "/data/extra", 2, 0, ""])
    r = client.put(f"/api/v1/projects/{pid}/datasets", headers=h_admin1, json={"rows": rows2})
    assert r.status_code == 200 and r.json()["dataset_version"] == 2
    assert client.get(f"/api/v1/goals/{g2['id']}", headers=h_admin1).json()["dataset"]["ver"] == 1
    r = client.post(f"/api/v1/goals/{g2['id']}/start", headers=h_admin1)
    assert r.status_code == 200
    assert all(x["dataset"]["ver"] == 1 for x in r.json()["live"])
    r = client.post(f"/api/v1/goals/{g2['id']}/interventions", headers=h_admin1, json={"action": "halt_all", "guide": "使用新数据"})
    assert r.status_code == 200 and r.json()["state"] == "干预中"
    r = client.post(f"/api/v1/goals/{g2['id']}/interventions", headers=h_admin1, json={"action": "resume"})
    assert r.status_code == 200
    assert r.json()["state"] in ("恢复中", "研究中")
    import time

    for _ in range(100):
        body = client.get(f"/api/v1/goals/{g2['id']}", headers=h_admin1).json()
        if body["state"] == "研究中":
            break
        time.sleep(0.05)
    assert body["state"] == "研究中" and body["held"] == []
    assert len(body["live"]) == 2 and all(x["dataset"]["ver"] == 2 for x in body["live"])
    assert all("使用新数据" in x["prompt_snapshot"] for x in body["live"])


def test_modify_project_does_not_change_existing_goal_version(client, h_admin1):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="版本项目")
    g = create_goal(client, h_admin1, p["id"], name="目标A")
    md = client.post(f"/api/v1/projects/{p['id']}/modify-drafts", headers=h_admin1).json()
    client.post(f"/api/v1/projects/chat-drafts/{md['id']}/messages", headers=h_admin1, json={"text": "环境：CPU 16 核"})
    assert confirm_project(client, h_admin1, md["id"])["version"] == 2
    old = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
    assert old["config_version"] == 1
    assert client.get(f"/api/v1/projects/{p['id']}", headers=h_admin1).json()["version"] == 2
    assert old["tests"] == g["tests"]
    assert old["dataset"]["ver"] == 1


def test_init_schema_migrates_prompt_template_roles(tmp_path):
    """旧库 5 套模板编号（0 新建项目/1 修改项目/2 新建目标/3 派发/4 对话）
    启动迁移后变为 4 套（0 新建项目/1 修改项目/2 派发/3 对话），旧 2 号行删除，且幂等。"""
    from sqlalchemy import create_engine, text

    from app.db.session import init_schema

    engine = create_engine(f"sqlite:///{tmp_path / 'legacy_prompts.db'}")
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE users (id INTEGER PRIMARY KEY, name VARCHAR(80) NOT NULL DEFAULT '')"
        ))
        conn.execute(text(
            "CREATE TABLE prompt_templates (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, "
            "role INTEGER NOT NULL, content TEXT NOT NULL, updated_at DATETIME, "
            "UNIQUE (user_id, role))"
        ))
        conn.execute(text("INSERT INTO users (id, name) VALUES (1, 'u1')"))
        for role, content in [(0, "新"), (1, "改"), (2, "目标"), (3, "派发"), (4, "对话")]:
            conn.execute(text(
                "INSERT INTO prompt_templates (user_id, role, content) VALUES (1, :r, :c)"
            ), {"r": role, "c": content})
    init_schema(engine)
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT role, content FROM prompt_templates WHERE user_id = 1 ORDER BY role"
        )).all()
    assert [(r, c) for r, c in rows] == [(0, "新"), (1, "改"), (2, "派发"), (3, "对话")]
    init_schema(engine)  # 幂等：再次启动不重复迁移
    with engine.connect() as conn:
        rows2 = conn.execute(text(
            "SELECT role, content FROM prompt_templates WHERE user_id = 1 ORDER BY role"
        )).all()
    assert [(r, c) for r, c in rows2] == [(0, "新"), (1, "改"), (2, "派发"), (3, "对话")]
