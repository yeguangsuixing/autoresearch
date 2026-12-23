def test_seed_counts_and_tenant_visibility(demo_app):
    app, client, tokens = demo_app
    lin = tokens["lin@xinghe.example"]
    song = tokens["song@xinghe.example"]
    shen = tokens["shen@yunchuan.example"]
    admin = tokens["admin@orbit.example"]
    r = client.get("/api/v1/overview", headers=lin)
    assert r.status_code == 200
    data = r.json()
    assert data["stats"]["goals"] == 3
    assert data["stats"]["live_experiments"] == 24
    assert data["stats"]["hist_experiments"] >= 1044
    names = {g["project_name"] for g in data["goals"]}
    assert {"CNN · 几何图形分类", "实时语音降噪", "远场语音增强"} == names
    lin_projects = client.get("/api/v1/projects", headers=lin).json()["projects"]
    assert [p["name"] for p in lin_projects] == ["CNN · 几何图形分类", "实时语音降噪", "远场语音增强"]
    song_projects = client.get("/api/v1/projects", headers=song).json()["projects"]
    assert [p["name"] for p in song_projects] == ["实时语音降噪", "远场语音增强"]
    song_mine = client.get("/api/v1/projects?scope=mine", headers=song).json()["projects"]
    assert [p["name"] for p in song_mine] == ["远场语音增强"]
    shen_projects = client.get("/api/v1/projects", headers=shen).json()["projects"]
    assert [p["name"] for p in shen_projects] == ["车内降噪"]
    assert client.get("/api/v1/projects?scope=mine", headers=shen).json()["projects"][0]["name"] == "车内降噪"
    assert client.get("/api/v1/goals/1", headers=shen).status_code == 404
    assert client.get("/api/v1/goals/4", headers=song).status_code == 404
    g2 = client.get("/api/v1/goals/2", headers=song)
    assert g2.status_code == 200 and g2.json()["mine"] is False
    assert client.post("/api/v1/goals/2/pause", headers=song).status_code == 403
    assert client.post("/api/v1/goals/2/interventions", headers=song, json={"action": "guidance", "guide": "x"}).status_code == 403
    assert client.get("/api/v1/overview", headers=admin).json()["goals"] == []
    assert client.get("/api/v1/admin/firms", headers=admin).status_code == 200
    accounts = client.get("/api/v1/auth/demo-accounts").json()
    assert len(accounts) == 4
    assert {a["email"] for a in accounts} == {
        "lin@xinghe.example", "song@xinghe.example", "shen@yunchuan.example", "admin@orbit.example",
    }
    assert all(a["demo_password"] == "orbit123" and a["is_demo"] is True for a in accounts)
    assert all(t["mode"] == "sim" and t["env_id"] is None for g in data["goals"] for t in g["trend"])


def test_demo_accounts_whitelist_excludes_real_users(demo_app):
    app, client, _tokens = demo_app
    from sqlalchemy import select

    from app.core.security import hash_password
    from app.models import Firm, User

    with app.state.session_factory() as db:
        firm = db.scalar(select(Firm).where(Firm.name == "星河智能"))
        extra = User(
            firm_id=firm.id, name="真实用户", email="real@xinghe.example",
            password_hash=hash_password("real-secret-pw"), role="member",
        )
        db.add(extra)
        db.commit()
        extra_id = extra.id
    try:
        accounts = client.get("/api/v1/auth/demo-accounts").json()
        emails = {a["email"] for a in accounts}
        assert emails == {"lin@xinghe.example", "song@xinghe.example", "shen@yunchuan.example", "admin@orbit.example"}
        assert "real@xinghe.example" not in emails
        assert all(a["email"].endswith(".example") for a in accounts)
    finally:
        with app.state.session_factory() as db:
            row = db.get(User, extra_id)
            if row is not None:
                db.delete(row)
                db.commit()


def test_demo_tables_and_seed_model(demo_app):
    app, client, tokens = demo_app
    from sqlalchemy import func, inspect, select

    from app.models import Checkpoint, Experiment, Firm, Goal, KnowledgeEntry, Project, User

    insp = inspect(app.state.engine)
    tables = set(insp.get_table_names())
    for name in ["firms", "users", "agent_configs", "prompt_templates", "projects", "project_config_versions",
                 "conversation_drafts", "project_messages", "goals", "experiments", "knowledge_entries",
                 "checkpoints", "storage_accounts", "audit_logs"]:
        assert name in tables
    with app.state.session_factory() as db:
        assert db.scalar(select(func.count(Firm.id))) == 2
        assert db.scalar(select(func.count(User.id))) == 4
        assert db.scalar(select(func.count(Project.id))) == 4
        assert db.scalar(select(func.count(Goal.id))) == 4
        live = db.scalars(select(Experiment).where(Experiment.state == "running")).all()
        assert len(live) == 30
        assert db.scalar(select(func.count(KnowledgeEntry.id))) >= 1000
        assert db.scalar(select(func.count(Checkpoint.id))) >= 1000


def test_graph_modes_and_structure(demo_app):
    app, client, tokens = demo_app
    lin = tokens["lin@xinghe.example"]
    g = client.get("/api/v1/goals/1", headers=lin).json()
    assert g["project_name"] == "CNN · 几何图形分类"
    assert g["live_count"] == 10 and g["hist_count"] == 358
    assert len(g["trend"]) == 337
    assert g["device_usage"][0]["slots"] == 10
    focus = client.get("/api/v1/goals/1/graph?mode=focus", headers=lin).json()
    assert focus["node_count"] >= 40
    assert focus["ghost_count"] >= 1
    assert focus["hist_count"] == 358 and focus["live_count"] == 10
    types = {n["type"] for n in focus["nodes"]}
    assert {"ghost", "exp"} <= types and types <= {"base", "ghost", "exp"}
    live_nodes = [n for n in focus["nodes"] if n["status"] == "live"]
    assert len(live_nodes) == 10 and all(0 <= n["progress"] <= 100 for n in live_nodes)
    assert any(e["type"] == "ref" for e in focus["edges"])
    assert any(e["type"] == "inherit" and e["best"] for e in focus["edges"])
    best = client.get("/api/v1/goals/1/graph?mode=best", headers=lin).json()
    recent = client.get("/api/v1/goals/1/graph?mode=recent", headers=lin).json()
    assert best["node_count"] < focus["node_count"] < recent["node_count"]
    assert client.get("/api/v1/goals/1/graph?mode=bad", headers=lin).status_code == 422
    ov = client.get("/api/v1/overview", headers=lin).json()
    goal1 = next(x for x in ov["goals"] if x["id"] == 1)
    assert len(goal1["live"]) == 10 and goal1["hist_count"] == 358


def test_experiment_report_live_failed_and_links(demo_app):
    app, client, tokens = demo_app
    lin = tokens["lin@xinghe.example"]
    g = client.get("/api/v1/goals/1", headers=lin).json()
    top_id = g["top_exp_id"]
    assert top_id
    rep = client.get(f"/api/v1/experiments/{top_id}/report", headers=lin)
    assert rep.status_code == 200
    data = rep.json()
    assert data["header"]["id"] == top_id
    assert data["header"]["live"] is False
    keys = [s["key"] for s in data["sections"]]
    assert keys == ["background", "references", "hypothesis", "plan", "run", "result", "summary"]
    date_blocks = [b for s in data["sections"] for b in s["blocks"]]
    btypes = {b["type"] for b in date_blocks}
    for t in ["p", "refs", "list", "diff", "kv", "table", "code", "curve", "metrics_table", "log", "domain", "downstream"]:
        assert t in btypes
    refs = next(b for b in date_blocks if b["type"] == "refs")
    assert len(refs["items"]) >= 1 and refs["items"][0]["is_parent"] is True
    assert "EXP-" in data["header"]["title"]
    ex = client.get(f"/api/v1/experiments/{top_id}", headers=lin)
    assert ex.status_code == 200 and ex.json()["id"] == top_id
    live_id = g["live"][0]["id"]
    lrep = client.get(f"/api/v1/experiments/{live_id}/report", headers=lin).json()
    assert lrep["header"]["live"] is True
    lblocks = [b for s in lrep["sections"] for b in s["blocks"]]
    assert any(b["type"] == "progress" for b in lblocks)
    assert any("实验正在执行" in b.get("text", "") for b in lblocks)
    assert any("待生成" in b.get("text", "") for b in lblocks)
    failed_page = client.get("/api/v1/goals/1/experiments?status=失败&page_size=5", headers=lin).json()
    assert failed_page["total"] >= 1 and failed_page["items"][0]["result"] == "失败"
    fail_id = failed_page["items"][0]["id"]
    frep = client.get(f"/api/v1/experiments/{fail_id}/report", headers=lin).json()
    fblocks = [b for s in frep["sections"] for b in s["blocks"]]
    assert any(b["type"] == "failure" for b in fblocks)
    page = client.get("/api/v1/goals/1/experiments?page=2&page_size=10", headers=lin).json()
    assert page["page"] == 2 and len(page["items"]) == 10 and page["total"] > 300
    q = client.get("/api/v1/goals/1/experiments?q=几何增强&page_size=50", headers=lin).json()
    assert q["total"] >= 1 and all("几何增强" in x["kind_name"] or "几何增强" in (x["note"] or "") for x in q["items"])


def test_experience_checkpoint_protection_and_logs(demo_app):
    app, client, tokens = demo_app
    lin = tokens["lin@xinghe.example"]
    exp_data = client.get("/api/v1/goals/1/experience", headers=lin).json()
    assert len(exp_data["directions"]) == 6
    assert sum(d["total"] for d in exp_data["directions"]) >= 300
    assert len(exp_data["entries"]) > 0
    assert len(exp_data["checkpoint_reuse"]) > 0
    first = exp_data["checkpoint_reuse"][0]
    assert first["protected"] is True and first["used_count"] >= 1
    logs = client.get("/api/v1/goals/1/logs", headers=lin).json()["logs"]
    assert len(logs) > 10
    assert any("派发" in x or "已总结" in x for x in logs)
    storage = client.get("/api/v1/storage", headers=lin).json()
    # 演示种子实验全部为模拟实验（env_id 为空），其假 Checkpoint 不计入真实保护量
    assert storage["protected_checkpoints"] == 0 and storage["protected_gb"] == 0.0
    assert isinstance(storage["capacity_gb"], (int, float)) and storage["capacity_gb"] > 0
    assert isinstance(storage["used_gb"], (int, float))
    assert storage["simulated"] is False and "WORKSPACE_DIR" in storage["note"]


def test_review_actual_and_large_demo(demo_app):
    app, client, tokens = demo_app
    lin = tokens["lin@xinghe.example"]
    g = client.get("/api/v1/goals/1", headers=lin).json()
    exp_id = g["top_exp_id"]
    actual = client.get(f"/api/v1/experiments/{exp_id}/review?scope=actual", headers=lin).json()
    assert actual["scope"] == "actual"
    assert actual["mode"] == "sim" and actual["simulated"] is True
    assert "模拟模板" in actual["note"] and "非真实改动" in actual["note"]
    assert actual["stats"]["files"] >= 1 and actual["stats"]["additions"] > 0
    assert actual["selected"] and len(actual["selected"]["hunks"]) >= 1
    demo = client.get(f"/api/v1/experiments/{exp_id}/review?scope=demo&page_size=20", headers=lin).json()
    assert demo["mode"] == "demo" and demo["simulated"] is True
    assert "演示样例" in demo["note"] and "非真实改动" in demo["note"]
    assert demo["stats"]["files"] == 40
    assert demo["stats"]["additions"] == 4800 and demo["stats"]["deletions"] == 4800
    assert len(demo["files"]) == 40
    assert demo["selected"]["total_pages"] == 6
    assert len(demo["selected"]["hunks"]) == 20
    h1 = demo["selected"]["hunks"][0]
    assert len(h1["removed"]) == 1 and len(h1["added"]) == 1
    p2 = client.get(f"/api/v1/experiments/{exp_id}/review?scope=demo&page=2", headers=lin).json()
    assert p2["selected"]["page"] == 2 and p2["selected"]["hunks"][0]["index"] == 20
    search = client.get(f"/api/v1/experiments/{exp_id}/review?scope=demo&q=stage_39", headers=lin).json()
    assert search["stats"]["files"] == 1
    assert search["files"][0]["path"] == "demo/configs/stage_39.yaml"
    f2 = client.get(f"/api/v1/experiments/{exp_id}/review?scope=demo&file=1", headers=lin).json()
    assert f2["selected"]["path"] == "demo/configs/stage_1.yaml"
    none = client.get(f"/api/v1/experiments/{exp_id}/review?scope=demo&q=not-exist-xyz", headers=lin).json()
    assert none["stats"]["files"] == 0 and none["selected"] is None
    over = client.get(f"/api/v1/experiments/{exp_id}/review?scope=demo&page=999", headers=lin).json()
    assert over["selected"]["page"] == 6
