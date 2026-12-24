"""草稿异步确认：立即返回 confirming、后台成功/失败状态、提交中 409、幂等与中断恢复。"""

from __future__ import annotations

import copy
import threading
import time

from fastapi import HTTPException

from app.models import ConversationDraft, Project
from app.services import projects as proj_svc
from tests.conftest import DEFAULT_ROWS, wait_draft_confirm


def _new_ready_draft(client, headers, *, name="异步确认项目", task="CNN 图像分类", tests=None):
    r = client.post("/api/v1/projects/chat-drafts", headers=headers, json={"kind": "new"})
    assert r.status_code == 200, r.text
    did = r.json()["id"]
    r = client.put(f"/api/v1/projects/chat-drafts/{did}/rows", headers=headers, json={"rows": copy.deepcopy(DEFAULT_ROWS)})
    assert r.status_code == 200, r.text
    for msg in (
        f"名称：{name}",
        f"任务：{task}",
        "环境：CPU · Python 3.11",
        "数据：自动生成，训练/验证/测试 8:1:1",
        "指标：准确率、F1、延迟",
        "约束：仅调整训练代码，不修改测试集",
    ):
        r = client.post(f"/api/v1/projects/chat-drafts/{did}/messages", headers=headers, json={"text": msg})
        assert r.status_code == 200, r.text
    for t in (tests if tests is not None else [("基准测试集", "/data/test")]):
        r = client.post(f"/api/v1/projects/chat-drafts/{did}/tests", headers=headers, json={"name": t[0], "path": t[1]})
        assert r.status_code == 200, r.text
    return did


def _gate_confirm(monkeypatch):
    """让后台 confirm_draft 阻塞在事件上，便于稳定观察 confirming 状态。"""
    release = threading.Event()
    entered = threading.Event()
    real = proj_svc.confirm_draft

    def wrapped(db, user, draft_id, brief="", settings=None):
        entered.set()
        assert release.wait(10), "测试未释放后台确认"
        return real(db, user, draft_id, brief=brief, settings=settings)

    monkeypatch.setattr(proj_svc, "confirm_draft", wrapped)
    return entered, release


def test_confirm_returns_confirming_then_succeeds(client, h_admin1, app, monkeypatch):
    did = _new_ready_draft(client, h_admin1, name="异步成功项目")
    entered, release = _gate_confirm(monkeypatch)

    r = client.post(f"/api/v1/projects/chat-drafts/{did}/confirm", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "confirming", "draft_id": did}
    assert entered.wait(5)

    detail = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    assert detail["status"] == "confirming"
    assert detail["confirming"] is True
    assert detail["confirm_error"] == ""
    assert detail["confirm_project_id"] is None

    # 提交中草稿仍在列表中
    listing = client.get("/api/v1/projects", headers=h_admin1).json()
    assert any(d["id"] == did for d in listing["drafts"])

    # 重复提交幂等返回 confirming
    r = client.post(f"/api/v1/projects/chat-drafts/{did}/confirm", headers=h_admin1, json={})
    assert r.status_code == 200 and r.json() == {"status": "confirming", "draft_id": did}

    release.set()
    dto = wait_draft_confirm(client, h_admin1, did)
    assert dto["status"] == "confirmed"
    assert dto["confirming"] is False
    assert dto["confirm_error"] == ""
    pid = dto["confirm_project_id"]
    assert isinstance(pid, int)
    project = client.get(f"/api/v1/projects/{pid}", headers=h_admin1)
    assert project.status_code == 200 and project.json()["name"] == "异步成功项目"

    # 已确认后再提交返回 confirmed + 项目 id
    r = client.post(f"/api/v1/projects/chat-drafts/{did}/confirm", headers=h_admin1, json={})
    assert r.status_code == 200
    assert r.json() == {"status": "confirmed", "draft_id": did, "confirm_project_id": pid}
    with app.state.session_factory() as db:
        assert db.get(ConversationDraft, did).project_id == pid


def test_confirming_blocks_modification_endpoints(client, h_admin1, monkeypatch):
    did = _new_ready_draft(client, h_admin1, name="提交中锁定项目")
    entered, release = _gate_confirm(monkeypatch)
    try:
        r = client.post(f"/api/v1/projects/chat-drafts/{did}/confirm", headers=h_admin1, json={})
        assert r.status_code == 200 and r.json()["status"] == "confirming"
        assert entered.wait(5)

        assert client.post(f"/api/v1/projects/chat-drafts/{did}/messages", headers=h_admin1, json={"text": "环境：CPU"}).status_code == 409
        assert client.post(f"/api/v1/projects/chat-drafts/{did}/messages/stream", headers=h_admin1, json={"text": "环境：CPU"}).status_code == 409
        assert client.post(f"/api/v1/projects/chat-drafts/{did}/messages/queue", headers=h_admin1, json={"text": "环境：CPU"}).status_code == 409
        assert client.put(f"/api/v1/projects/chat-drafts/{did}/rows", headers=h_admin1, json={"rows": copy.deepcopy(DEFAULT_ROWS)}).status_code == 409
        assert client.post(f"/api/v1/projects/chat-drafts/{did}/tests", headers=h_admin1, json={"name": "t", "path": "/data/t2"}).status_code == 409
        assert client.delete(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).status_code == 409
        assert client.put(f"/api/v1/projects/chat-drafts/{did}/training-env", headers=h_admin1, json={"env_id": None}).status_code == 409
        assert client.put(f"/api/v1/projects/chat-drafts/{did}/test-env", headers=h_admin1, json={"env_id": None}).status_code == 409
        assert client.put(f"/api/v1/projects/chat-drafts/{did}/breeding-envs", headers=h_admin1, json={"env_ids": []}).status_code == 409
        assert client.post(f"/api/v1/projects/chat-drafts/{did}/contract/validate", headers=h_admin1).status_code == 409
        assert client.post(f"/api/v1/projects/chat-drafts/{did}/compact", headers=h_admin1).status_code == 409
    finally:
        release.set()
    dto = wait_draft_confirm(client, h_admin1, did)
    assert dto["status"] == "confirmed"


def test_confirm_http_error_unlocks_draft_and_can_retry(client, h_admin1, monkeypatch):
    did = _new_ready_draft(client, h_admin1, name="失败重试项目")
    real = proj_svc.confirm_draft

    def boom(db, user, draft_id, brief="", settings=None):
        raise HTTPException(status_code=422, detail="数据目录校验失败")

    monkeypatch.setattr(proj_svc, "confirm_draft", boom)
    r = client.post(f"/api/v1/projects/chat-drafts/{did}/confirm", headers=h_admin1, json={})
    assert r.status_code == 200 and r.json() == {"status": "confirming", "draft_id": did}

    dto = wait_draft_confirm(client, h_admin1, did)
    assert dto["status"] == "draft"
    assert dto["confirming"] is False
    assert dto["confirm_error"] == "数据目录校验失败"
    assert dto["confirm_project_id"] is None
    # 失败后草稿解锁，可继续修改
    assert client.put(f"/api/v1/projects/chat-drafts/{did}/rows", headers=h_admin1, json={"rows": copy.deepcopy(DEFAULT_ROWS)}).status_code == 200

    monkeypatch.setattr(proj_svc, "confirm_draft", real)
    r = client.post(f"/api/v1/projects/chat-drafts/{did}/confirm", headers=h_admin1, json={})
    assert r.status_code == 200 and r.json()["status"] == "confirming"
    dto = wait_draft_confirm(client, h_admin1, did)
    assert dto["status"] == "confirmed" and dto["confirm_error"] == ""
    assert dto["confirm_project_id"]


def test_confirm_internal_error_is_reported(client, h_admin1, monkeypatch):
    did = _new_ready_draft(client, h_admin1, name="内部错误项目")

    def boom(db, user, draft_id, brief="", settings=None):
        raise RuntimeError("磁盘满了")

    monkeypatch.setattr(proj_svc, "confirm_draft", boom)
    r = client.post(f"/api/v1/projects/chat-drafts/{did}/confirm", headers=h_admin1, json={})
    assert r.status_code == 200 and r.json()["status"] == "confirming"
    dto = wait_draft_confirm(client, h_admin1, did)
    assert dto["status"] == "draft" and dto["confirming"] is False
    assert "内部错误" in dto["confirm_error"] and "磁盘满了" in dto["confirm_error"]


def test_confirm_real_validation_error_unlocks(client, h_admin1):
    # 档案齐全但未登记测试集：后台 confirm_draft 抛 422
    did = _new_ready_draft(client, h_admin1, name="缺少测试集项目", tests=[])
    r = client.post(f"/api/v1/projects/chat-drafts/{did}/confirm", headers=h_admin1, json={})
    assert r.status_code == 200 and r.json()["status"] == "confirming"
    dto = wait_draft_confirm(client, h_admin1, did)
    assert dto["status"] == "draft" and dto["confirming"] is False
    assert "独立测试集" in dto["confirm_error"]


def test_stale_confirming_recovered_on_get(client, h_admin1, app):
    did = _new_ready_draft(client, h_admin1, name="中断恢复项目")
    with app.state.session_factory() as db:
        db.get(ConversationDraft, did).status = "confirming"
        db.commit()
    # 模拟服务重启：内存中无活跃任务
    with proj_svc._confirm_jobs_lock:
        proj_svc._confirm_jobs.pop(did, None)

    detail = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    assert detail["status"] == "draft"
    assert detail["confirming"] is False
    assert detail["confirm_error"] == proj_svc.CONFIRM_STALE_ERROR
    assert detail["confirm_project_id"] is None
    with app.state.session_factory() as db:
        assert db.get(ConversationDraft, did).status == "draft"


def test_stale_confirming_restarts_on_post(client, h_admin1, app):
    did = _new_ready_draft(client, h_admin1, name="重新提交项目")
    with app.state.session_factory() as db:
        db.get(ConversationDraft, did).status = "confirming"
        db.commit()
    with proj_svc._confirm_jobs_lock:
        proj_svc._confirm_jobs.pop(did, None)

    r = client.post(f"/api/v1/projects/chat-drafts/{did}/confirm", headers=h_admin1, json={})
    assert r.status_code == 200 and r.json() == {"status": "confirming", "draft_id": did}
    dto = wait_draft_confirm(client, h_admin1, did)
    assert dto["status"] == "confirmed"
    pid = dto["confirm_project_id"]
    assert pid and client.get(f"/api/v1/projects/{pid}", headers=h_admin1).status_code == 200
    with app.state.session_factory() as db:
        assert db.get(Project, pid).name == "重新提交项目"


def test_confirming_draft_kept_in_list_and_modify_draft_reused(client, h_admin1, app, monkeypatch):
    from tests.conftest import create_project

    project = create_project(client, h_admin1, name="修改中项目")
    pid = project["id"]
    r = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1)
    md = r.json()
    client.post(f"/api/v1/projects/chat-drafts/{md['id']}/messages", headers=h_admin1, json={"text": "环境：CPU 16 核"})
    entered, release = _gate_confirm(monkeypatch)
    try:
        r = client.post(f"/api/v1/projects/chat-drafts/{md['id']}/confirm", headers=h_admin1, json={})
        assert r.status_code == 200 and r.json()["status"] == "confirming"
        assert entered.wait(5)
        listing = client.get("/api/v1/projects", headers=h_admin1).json()
        assert any(d["id"] == md["id"] for d in listing["drafts"])
        r = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1)
        assert r.status_code == 200 and r.json()["id"] == md["id"]
    finally:
        release.set()
    dto = wait_draft_confirm(client, h_admin1, md["id"])
    assert dto["status"] == "confirmed", dto.get("confirm_error")
    assert dto["confirm_project_id"] == pid
    assert dto["project_id"] == pid
    assert client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()["version"] == 2


def test_confirm_job_status_helper(client, h_admin1, app, monkeypatch):
    did = _new_ready_draft(client, h_admin1, name="任务状态项目")
    assert proj_svc.confirm_job_status(did)["running"] is False
    entered, release = _gate_confirm(monkeypatch)
    try:
        client.post(f"/api/v1/projects/chat-drafts/{did}/confirm", headers=h_admin1, json={})
        assert entered.wait(5)
        status = proj_svc.confirm_job_status(did)
        assert status["running"] is True and status["done"] is False
    finally:
        release.set()
    deadline = time.time() + 10
    while time.time() < deadline:
        status = proj_svc.confirm_job_status(did)
        if status["done"]:
            break
        time.sleep(0.05)
    assert status["done"] is True and status["error"] == ""
    assert isinstance(status["project_id"], int)
