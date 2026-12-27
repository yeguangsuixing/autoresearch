"""权限矩阵：把每个带资源 id 的接口用 4 种身份各请求一次，校验「共享成员不能写、跨企业一律 404」等口径。

身份：
- admin1：资源属主（星河智能 企业管理员）
- member1：同企业普通成员（项目未共享时不可见；共享后只读）
- admin2：跨企业管理员（任何资源都不可见）
- platform：平台管理员（不参与企业业务资源）

任何「共享可读成员写到资源」「跨企业看到/写到资源」「接口 5xx」都视为权限缺陷。
"""
import pytest
from sqlalchemy import select

from app.models import ExperimentAgentSession, Hypothesis, SubagentSession, UserNotification
from app.services.goals import run_tick
from tests.conftest import configure_agent, create_goal, create_project


def _make_project_goal(client, app, headers, name="权限矩阵项目"):
    configure_agent(client, headers)
    project = create_project(client, headers, name=name)
    pid = project["id"]
    goal = create_goal(client, headers, pid, name=name + "目标", target=[99.9, None, None], concurrency=1)
    gid = goal["id"]
    client.post(f"/api/v1/goals/{gid}/start", headers=headers)
    with app.state.session_factory() as db:
        run_tick(db, settings=app.state.settings, transport=None)
    detail = client.get(f"/api/v1/goals/{gid}", headers=headers).json()
    exp_id = detail["live"][0]["id"] if detail.get("live") else None
    return project, goal, exp_id


def _route_rows(spec, ids):
    """构造所有带路径参数的 /api/v1 路由（除 auth），返回 (status, method, url, text)。"""
    param_map = dict(ids)
    out = []
    for path, ops in spec["paths"].items():
        if not path.startswith("/api/v1") or "/auth/" in path or "{" not in path:
            continue
        names = [p.split("}")[0] for p in path.split("{")[1:]]
        if any(n not in param_map or param_map[n] is None for n in names):
            continue
        url = path
        for n in names:
            url = url.replace("{" + n + "}", str(param_map[n]))
        for method in ops:
            m = method.upper()
            if m not in ("GET", "POST", "PUT", "PATCH", "DELETE") or "sim/tick" in url:
                continue
            # 「我的」个人资源（/me/*）：按用户 id 命名空间隔离，非属主返回空表/重置自己的默认值，不属于跨企业越权
            if "/me/" in url or url.startswith("/api/v1/me"):
                continue
            # 通知忽略：对不属于自己的通知返回 {ok: false}，按设计 200
            if "/notifications/" in url and "/dismiss" in url:
                continue
            out.append((m, url))
    return out


def _call(client, method, url, headers):
    kwargs = {"headers": headers}
    if method in ("POST", "PUT", "PATCH"):
        kwargs["json"] = {}
    try:
        r = client.request(method, url, **kwargs)
        return r.status_code, r.text[:200]
    except Exception as exc:  # noqa: BLE001
        return f"EXC:{type(exc).__name__}", str(exc)[:200]


def _setup_ids(client, app, h_admin1):
    project, goal, exp_id = _make_project_goal(client, app, h_admin1)
    pid, gid = project["id"], goal["id"]
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    es = client.post("/api/v1/eval-sets", headers=h_admin1, json={"name": "矩阵评测集", "items": "a | b"}).json()
    bench = client.post("/api/v1/benchmarks", headers=h_admin1, json={"eval_set_id": es["id"], "name": "基线"}).json()
    up = client.post("/api/v1/uploads", headers=h_admin1, files={"file": ("a.txt", b"hello", "text/plain")}).json()
    site = client.post("/api/v1/me/intranet-sites", headers=h_admin1, json={
        "name": "矩阵站点", "base_url": "http://127.0.0.1:9", "kind": "web", "auth_type": "none",
    }).json()
    env = client.post("/api/v1/training-envs", headers=h_admin1, json={
        "name": "矩阵训练机", "host": "10.0.0.5", "port": 22, "username": "trainer",
        "auth_type": "password", "password": "pw", "remote_root": "/data/orbit", "reference_dir": "/data/ref",
    }).json()
    with app.state.session_factory() as db:
        me = client.get("/api/v1/auth/me", headers=h_admin1).json()
        hyp = Hypothesis(firm_id=goal["firm_id"] if "firm_id" in goal else 1, goal_id=gid, code="H1",
                         statement="矩阵假设", status="open")
        db.add(hyp)
        db.flush()
        sub = SubagentSession(goal_id=gid, user_id=me["id"], title="矩阵子代理", objective="x", mode="wait", status="done")
        db.add(sub)
        notif = UserNotification(firm_id=1, user_id=me["id"], kind="x", title="矩阵通知", body="x", severity="info")
        db.add(notif)
        db.flush()
        if exp_id is not None:
            db.add(ExperimentAgentSession(firm_id=1, goal_id=gid, experiment_id=exp_id, status="done", model="m"))
        db.commit()
        hyp_id, sub_id, notif_id = hyp.id, sub.id, notif.id
        me_id = me["id"]
    ids = {
        "project_id": pid, "goal_id": gid, "exp_id": exp_id, "experiment_id": exp_id,
        "draft_id": draft["id"], "eval_set_id": es["id"], "benchmark_id": bench["id"],
        "upload_id": up["id"], "env_id": env["id"], "site_id": site["id"],
        "user_id": me_id, "hypothesis_id": hyp_id, "subagent_id": sub_id,
        "notification_id": notif_id, "slot": "CPU 1", "index": 0, "session_id": 1,
        "message_id": 1, "seq": 1, "role": "0", "thread_id": 1, "task_id": 1,
        "proposal_id": 1, "server_id": 1, "doc_id": "x",
    }
    return ids


def _probe(client, spec, ids, headers):
    rows = []
    for m, url in _route_rows(spec, ids):
        status, text = _call(client, m, url, headers)
        rows.append((status, m, url, text))
    return rows


def test_cross_firm_and_platform_cannot_access_business_resources(client, app, h_admin1, h_admin2, h_platform):
    ids = _setup_ids(client, app, h_admin1)
    spec = client.app.openapi()
    for label, headers in (("跨企业管理员", h_admin2), ("平台管理员", h_platform)):
        rows = _probe(client, spec, ids, headers)
        # 平台管理员对 /admin/users/{id}、/admin/firms/{id} 的管理操作按设计允许
        bad = [(s, m, u, t) for s, m, u, t in rows
               if not (label == "平台管理员" and u.startswith("/api/v1/admin/"))
               and (isinstance(s, str) or s >= 500 or (isinstance(s, int) and s < 400))]
        assert not bad, f"{label} 出现了对业务资源的可见/可写响应：{bad[:10]}"


def test_unshared_member_cannot_see_or_write(client, app, h_admin1, h_member1):
    ids = _setup_ids(client, app, h_admin1)
    spec = client.app.openapi()
    rows = _probe(client, spec, ids, h_member1)
    bad = []
    for s, m, u, t in rows:
        ok_default = m == "GET" and u == f"/api/v1/uploads/{ids['upload_id']}"  # 同企业附件按设计可见
        if isinstance(s, str) or s >= 500 or (isinstance(s, int) and s < 400 and not ok_default):
            bad.append((s, m, u, t[:100]))
    assert not bad, f"同企业非分享成员越权访问：{bad[:10]}"


def test_shared_member_can_read_but_not_write_shared_resources(client, app, h_admin1, h_member1):
    """项目共享后普通成员可读，但所有写操作必须被拒绝（典型越权：执行者 Agent 控制接口）。"""
    ids = _setup_ids(client, app, h_admin1)
    pid, gid, exp_id = ids["project_id"], ids["goal_id"], ids["exp_id"]
    r = client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})
    assert r.status_code == 200
    if exp_id is None:
        pytest.skip("没有派发实验，跳过执行者 Agent 控制接口权限校验")
    with app.state.session_factory() as db:
        row = db.scalar(select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp_id))
        if row is None:
            db.add(ExperimentAgentSession(firm_id=1, goal_id=gid, experiment_id=exp_id, status="running", model="m"))
        else:
            row.status = "running"
        db.commit()
    # 先验证：读可以
    assert client.get(f"/api/v1/goals/{gid}", headers=h_member1).status_code == 200
    assert client.get(f"/api/v1/experiments/{exp_id}", headers=h_member1).status_code == 200
    # 写/控制必须 403（或 404）
    writes = [
        ("POST", f"/api/v1/experiments/{exp_id}/agent-messages", {"text": "越权指令"}),
        ("POST", f"/api/v1/experiments/{exp_id}/agent-messages/steer", {"text": "越权插队"}),
        ("POST", f"/api/v1/experiments/{exp_id}/agent-compact", {}),
        ("POST", f"/api/v1/experiments/{exp_id}/agent-stop", {}),
        ("POST", f"/api/v1/experiments/{exp_id}/agent-messages/1/cancel", {}),
        ("POST", f"/api/v1/experiments/{exp_id}/agent-messages/1/edit-resend", {"text": "改"}),
        ("POST", f"/api/v1/experiments/{exp_id}/redispatch", {}),
        ("POST", f"/api/v1/goals/{gid}/pause", {}),
        ("PATCH", f"/api/v1/goals/{gid}", {"name": "改名"}),
    ]
    leaked = []
    for m, url, body in writes:
        r = client.request(m, url, headers=h_member1, json=body)
        if r.status_code < 400:
            leaked.append((m, url, r.status_code, r.text[:120]))
    assert not leaked, f"共享成员（只读）越权写/控制实验：{leaked}"
