"""对话滚动摘要只读接口：

- GET /goals/{goal_id}/coordinator/summary 与 GET /projects/{project_id}/director-chat/summary；
- 返回固定形状 {has_summary, summary, covered_id, model, updated_at, summary_tokens}；
- 无摘要返回空形状；有摘要时 summary 为存储正文（不含 SUMMARY_PREFIX），updated_at 为本地时间字符串；
- 权限与 compact/export 一致：未登录 401、跨公司 404、共享成员非所有者 403、不存在 404；
- coordinator 与 director 两个 scope 相互独立；读取异常不返回 500。
"""

from __future__ import annotations

import json
from datetime import datetime

import httpx

from app.models import ChatHistorySummary, Goal, GoalChatMessage, Project, ProjectDirectorMessage
from app.services import history_compaction
from app.services.context import estimate_tokens
from tests.conftest import configure_agent, create_goal, create_project, template_summary

COMPACT_SYSTEM = "你是对话压缩助手，只输出摘要正文。"
EMPTY_KEYS = {"has_summary", "summary", "covered_id", "model", "updated_at", "summary_tokens"}


def _empty_shape() -> dict:
    return {
        "has_summary": False,
        "summary": "",
        "covered_id": None,
        "model": "",
        "updated_at": None,
        "summary_tokens": 0,
    }


def chat_body(content: str, model: str = "mock-model") -> dict:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
    }


def _is_compaction(body: dict) -> bool:
    return str((body.get("messages") or [{}])[0].get("content") or "") == COMPACT_SYSTEM


def _seed_coord(app, gid: int, n: int) -> list[int]:
    ids: list[int] = []
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        for i in range(n):
            msg = GoalChatMessage(
                firm_id=goal.firm_id, goal_id=goal.id, user_id=goal.project.owner_id,
                role="user" if i % 2 == 0 else "assistant",
                content=("旧背景" if i % 2 == 0 else "旧回复") + f"{i}：" + "甲乙丙丁" * 20,
                tools=[], segments=[],
            )
            db.add(msg)
            db.flush()
            ids.append(msg.id)
        db.commit()
    return ids


def _seed_director(app, pid: int, n: int) -> list[int]:
    ids: list[int] = []
    with app.state.session_factory() as db:
        project = db.get(Project, pid)
        for i in range(n):
            msg = ProjectDirectorMessage(
                firm_id=project.firm_id, project_id=project.id, user_id=project.owner_id,
                role="user" if i % 2 == 0 else "assistant",
                content=("旧背景" if i % 2 == 0 else "旧回复") + f"{i}：" + "甲乙丙丁" * 20,
                tools=[],
            )
            db.add(msg)
            db.flush()
            ids.append(msg.id)
        db.commit()
    return ids


def _firm_of_project(app, pid: int) -> int:
    with app.state.session_factory() as db:
        return db.get(Project, pid).firm_id


def _firm_of_goal(app, gid: int) -> int:
    with app.state.session_factory() as db:
        return db.get(Goal, gid).firm_id


def _save(app, *, firm_id: int, scope_type: str, scope_id: int, summary: str, covered_id: int, model: str) -> None:
    with app.state.session_factory() as db:
        ok = history_compaction.save_summary(
            db, firm_id=firm_id, scope_type=scope_type, scope_id=scope_id,
            summary=summary, covered_id=covered_id, covered_hash="hash", model=model,
        )
        assert ok


def test_summary_endpoints_empty_shape(app, client, h_admin1):
    p = create_project(client, h_admin1, name="摘要空项目")
    g = create_goal(client, h_admin1, p["id"], name="摘要空目标", target=[99.9, None, None], concurrency=1)
    for url in (
        f"/api/v1/goals/{g['id']}/coordinator/summary",
        f"/api/v1/projects/{p['id']}/director-chat/summary",
    ):
        r = client.get(url, headers=h_admin1)
        assert r.status_code == 200, r.text
        data = r.json()
        assert set(data) == EMPTY_KEYS
        assert data == _empty_shape()


def test_director_summary_after_save(app, client, h_admin1):
    p = create_project(client, h_admin1, name="模型训练专家摘要项目")
    pid = p["id"]
    ids = _seed_director(app, pid, 2)
    summary = "第一行摘要\n第二行：已完成准备，下一步派发实验。"
    _save(app, firm_id=_firm_of_project(app, pid), scope_type="director", scope_id=pid,
          summary=summary, covered_id=ids[1], model="mock-model")

    r = client.get(f"/api/v1/projects/{pid}/director-chat/summary", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert set(data) == EMPTY_KEYS
    assert data["has_summary"] is True
    assert data["summary"] == summary
    assert data["covered_id"] == ids[1]
    assert data["model"] == "mock-model"
    assert data["summary_tokens"] == estimate_tokens(summary) > 0
    assert isinstance(data["updated_at"], str) and data["updated_at"]
    assert len(data["updated_at"]) == 19 and data["updated_at"][4] == "-" and data["updated_at"][10] == " "

    # updated_at 与其它 DTO 一致：库内 naive UTC -> 东八区本地时间字符串
    p2 = create_project(client, h_admin1, name="模型训练专家摘要本地时间项目")
    pid2 = p2["id"]
    with app.state.session_factory() as db:
        project = db.get(Project, pid2)
        db.add(ChatHistorySummary(
            firm_id=project.firm_id, scope_type="director", scope_id=pid2,
            covered_id=1, covered_hash="", summary="本地时间摘要", model="m",
            created_at=datetime(2026, 12, 25, 0, 0, 0), updated_at=datetime(2026, 12, 25, 0, 0, 0),
        ))
        db.commit()
    r2 = client.get(f"/api/v1/projects/{pid2}/director-chat/summary", headers=h_admin1)
    assert r2.status_code == 200, r2.text
    assert r2.json()["updated_at"] == "2026-12-25 08:00:00"


def test_coordinator_summary_after_manual_compact(app, client, h_admin1):
    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512, compact_keep_messages=4)
    p = create_project(client, h_admin1, name="协调摘要项目")
    g = create_goal(client, h_admin1, p["id"], name="协调摘要目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    ids = _seed_coord(app, gid, 30)

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if _is_compaction(body):
            return httpx.Response(200, json=chat_body(template_summary("手动摘要：早期实验准备已完成。")))
        raise AssertionError("手动压缩不应发起主对话请求")

    app.state.llm_transport = httpx.MockTransport(handler)
    app.state.settings.llm_agents_enabled = True
    try:
        r = client.post(f"/api/v1/goals/{gid}/coordinator/compact", headers=h_admin1, json={})
        assert r.status_code == 200, r.text
        comp = r.json()["compression"]
        assert comp["compacted"] is True
        assert comp["covered_id"] == ids[25]
    finally:
        app.state.llm_transport = None
        app.state.settings.llm_agents_enabled = False

    r = client.get(f"/api/v1/goals/{gid}/coordinator/summary", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert set(data) == EMPTY_KEYS
    assert data["has_summary"] is True
    # 存储正文不带 SUMMARY_PREFIX 包裹；正文包含模型摘要与平台确定性状态块
    assert data["summary"].startswith(template_summary("手动摘要：早期实验准备已完成。"))
    assert history_compaction.SUMMARY_PREFIX not in data["summary"]
    assert "【待回答的问题（平台实时状态）】" in data["summary"]
    assert data["covered_id"] == ids[25]
    assert data["model"] == "orbit-demo"
    assert data["summary_tokens"] == estimate_tokens(data["summary"]) > 0
    assert isinstance(data["updated_at"], str) and data["updated_at"]
    assert data["updated_at"][:4] == "2026"


def test_summary_scopes_are_independent(app, client, h_admin1):
    p = create_project(client, h_admin1, name="摘要独立项目")
    p2 = create_project(client, h_admin1, name="摘要独立备选项目")
    g = create_goal(client, h_admin1, p["id"], name="摘要独立目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    # 取一个与目标 id 不同的项目 id，验证 project/coordinator 同号也不串扰
    pid = p["id"] if p["id"] != gid else p2["id"]

    # 同号但不同 scope_type：coordinator/pid 与 director/gid 不应被对应 GET 读到
    _save(app, firm_id=_firm_of_project(app, pid), scope_type="coordinator", scope_id=pid,
          summary="错配的协调摘要", covered_id=101, model="m-coord")
    _save(app, firm_id=_firm_of_goal(app, gid), scope_type="director", scope_id=gid,
          summary="错配的模型训练专家摘要", covered_id=202, model="m-dir")
    assert client.get(f"/api/v1/goals/{gid}/coordinator/summary", headers=h_admin1).json() == _empty_shape()
    assert client.get(f"/api/v1/projects/{pid}/director-chat/summary", headers=h_admin1).json() == _empty_shape()

    # 写入各自 scope 后互不串扰
    _save(app, firm_id=_firm_of_goal(app, gid), scope_type="coordinator", scope_id=gid,
          summary="协调者自己的摘要", covered_id=303, model="m1")
    _save(app, firm_id=_firm_of_project(app, pid), scope_type="director", scope_id=pid,
          summary="模型训练专家自己的摘要", covered_id=404, model="m2")
    coord = client.get(f"/api/v1/goals/{gid}/coordinator/summary", headers=h_admin1).json()
    direct = client.get(f"/api/v1/projects/{pid}/director-chat/summary", headers=h_admin1).json()
    assert coord["summary"] == "协调者自己的摘要" and coord["covered_id"] == 303 and coord["model"] == "m1"
    assert direct["summary"] == "模型训练专家自己的摘要" and direct["covered_id"] == 404 and direct["model"] == "m2"


def test_summary_permissions_and_not_found(app, client, h_admin1, h_admin2, h_member1):
    p = create_project(client, h_admin1, name="摘要权限项目")
    g = create_goal(client, h_admin1, p["id"], name="摘要权限目标", target=[99.9, None, None], concurrency=1)
    gid, pid = g["id"], p["id"]
    coord_url = f"/api/v1/goals/{gid}/coordinator/summary"
    director_url = f"/api/v1/projects/{pid}/director-chat/summary"

    # 未登录 401
    assert client.get(coord_url).status_code == 401
    assert client.get(director_url).status_code == 401

    # 其他公司用户不可见 404
    assert client.get(coord_url, headers=h_admin2).status_code == 404
    assert client.get(director_url, headers=h_admin2).status_code == 404

    # 同公司成员未共享 404；共享后非所有者 403
    assert client.get(coord_url, headers=h_member1).status_code == 404
    assert client.get(director_url, headers=h_member1).status_code == 404
    share = client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})
    assert share.status_code == 200, share.text
    assert client.get(coord_url, headers=h_member1).status_code == 403
    assert client.get(director_url, headers=h_member1).status_code == 403

    # 不存在的目标 / 项目 404
    assert client.get("/api/v1/goals/999999/coordinator/summary", headers=h_admin1).status_code == 404
    assert client.get("/api/v1/projects/999999/director-chat/summary", headers=h_admin1).status_code == 404


def test_summary_view_handles_db_errors(monkeypatch):
    assert history_compaction.summary_view(None, "coordinator", 1) == _empty_shape()
    assert history_compaction.summary_view(None, "director", None) == _empty_shape()

    class _BrokenDb:
        def scalar(self, *args, **kwargs):
            raise RuntimeError("db down")

    assert history_compaction.summary_view(_BrokenDb(), "coordinator", 1) == _empty_shape()

    # load_summary 成功但读取 updated_at 失败：同样返回空形状而不是抛错
    monkeypatch.setattr(
        history_compaction, "load_summary",
        lambda db, scope_type, scope_id: {
            "summary": "已加载", "covered_id": 1, "covered_hash": "", "model": "m",
        },
    )
    assert history_compaction.summary_view(_BrokenDb(), "coordinator", 1) == _empty_shape()
