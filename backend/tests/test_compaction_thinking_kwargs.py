"""压缩/摘要请求关闭深度思考的网关兼容层：

用户网关只认请求体里的 chat_template_kwargs.enable_thinking，顶层 enable_thinking 会被忽略。
逐条验证所有压缩入口实际发出的 HTTP 请求体同时带有：
- 顶层 enable_thinking is False（兼容只认顶层的网关）；
- chat_template_kwargs == {"enable_thinking": False}（兼容只认嵌套字段的网关）。
"""

from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import select

from app.models import (
    ConversationDraft,
    Goal,
    GoalChatMessage,
    LLMRequestLog,
    Project,
    ProjectDirectorMessage,
    User,
)
from app.services import history_summary
from app.services.agent import (
    COMPACT_SYSTEM,
    _compact_workspace_messages,
    get_agent_client,
)
from tests.conftest import configure_agent, create_goal, create_project, template_summary
from tests.test_full_history_summary import _make_goal, _seed_history


@pytest.fixture(autouse=True)
def _cleanup_roles_and_transport(app):
    yield
    app.state.settings.llm_agents_enabled = False
    app.state.llm_transport = None


def _roles_on(app, handler):
    """启用 Agent 角色并安装 fake transport（在数据准备完成后调用，避免准备阶段触发真实请求）。"""
    app.state.llm_transport = httpx.MockTransport(handler)
    app.state.settings.llm_agents_enabled = True


def chat_body(content: str, model: str = "mock-model") -> dict:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
    }


def _assert_thinking_off(body: dict) -> None:
    assert body.get("enable_thinking") is False, body
    assert body.get("chat_template_kwargs") == {"enable_thinking": False}, body


def _create_draft(client, headers) -> dict:
    r = client.post("/api/v1/projects/chat-drafts", headers=headers, json={"kind": "new"})
    assert r.status_code == 200, r.text
    return r.json()


def _set_draft_messages(app, draft_id: int, messages: list[dict]) -> None:
    with app.state.session_factory() as db:
        row = db.get(ConversationDraft, draft_id)
        row.messages = messages
        db.commit()


def _draft_history(n: int = 10) -> list[dict]:
    history = [{"role": "assistant", "content": "### 你好，我是 Orbit\n请告诉我项目名称。"}]
    for i in range(n):
        history.append({"role": "user", "content": f"第 {i} 轮补充：" + "这是较早的对话背景与约束。" * 6})
        history.append({"role": "assistant", "content": f"已收到第 {i} 轮信息。"})
    return history


def _long_pairs(n: int = 12, tag: str = "旧背景") -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for i in range(n):
        items.append(("user", f"{tag}{i}轮：" + "甲乙丙丁" * 20))
        items.append(("assistant", f"{tag}{i}回复：" + "戊己庚辛" * 20))
    return items


def _seed_coord(app, gid: int, items: list[tuple[str, str]]) -> None:
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        for role, content in items:
            db.add(GoalChatMessage(
                firm_id=goal.firm_id, goal_id=goal.id, user_id=goal.project.owner_id,
                role=role, content=content, tools=[],
            ))
        db.commit()


def _seed_director(app, pid: int, items: list[tuple[str, str]]) -> None:
    with app.state.session_factory() as db:
        project = db.get(Project, pid)
        for role, content in items:
            db.add(ProjectDirectorMessage(
                firm_id=project.firm_id, project_id=project.id, user_id=project.owner_id,
                role=role, content=content, tools=[],
            ))
        db.commit()


# ---------------------------------------------------------------- a) 草稿手动压缩
def test_draft_manual_compact_request_disables_thinking_in_chat_template_kwargs(
    client, h_admin1, app,
):
    # 主对话开启深度思考时，压缩仍必须关闭思考
    configure_agent(client, h_admin1, context_tokens=32000, compact_keep_messages=2, thinking_mode="on")
    d = _create_draft(client, h_admin1)
    _set_draft_messages(app, d["id"], _draft_history(10))
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        assert "对话压缩助手" in body["messages"][0]["content"]
        return httpx.Response(200, json=chat_body("摘要：用户已确认项目名称为声学实验项目 A。"))

    _roles_on(app, handler)
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/compact", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert r.json()["compacted"] is True
    assert len(seen) == 1
    _assert_thinking_off(seen[0])
    # llm_trace 记录的请求体同样包含该字段
    with app.state.session_factory() as db:
        rows = db.scalars(select(LLMRequestLog).where(LLMRequestLog.kind == "compaction")).all()
    assert len(rows) == 1
    _assert_thinking_off(rows[0].request_body)


# ---------------------------------------------------------------- b) 协调者手动压缩
def test_coordinator_manual_compact_request_disables_thinking_in_chat_template_kwargs(
    client, h_admin1, app,
):
    configure_agent(
        client, h_admin1, context_tokens=32000, max_output_tokens=512,
        compact_keep_messages=4, thinking_mode="on",
    )
    p = create_project(client, h_admin1, name="压缩思考开关协调项目")
    g = create_goal(client, h_admin1, p["id"], name="压缩思考开关协调目标", target=[99.9, None, None], concurrency=1)
    _seed_coord(app, g["id"], _long_pairs(12))
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        assert str((body.get("messages") or [{}])[0].get("content") or "") == COMPACT_SYSTEM
        return httpx.Response(200, json=chat_body(template_summary("手动摘要：协调者早期准备已完成。")))

    _roles_on(app, handler)
    r = client.post(f"/api/v1/goals/{g['id']}/coordinator/compact", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    assert r.json()["compression"]["compacted"] is True
    assert len(seen) == 1
    _assert_thinking_off(seen[0])


# ---------------------------------------------------------------- c) 模型训练专家手动压缩
def test_director_manual_compact_request_disables_thinking_in_chat_template_kwargs(
    client, h_admin1, app,
):
    configure_agent(
        client, h_admin1, context_tokens=32000, max_output_tokens=512,
        compact_keep_messages=6, thinking_mode="on",
    )
    p = create_project(client, h_admin1, name="压缩思考开关模型训练专家项目")
    _seed_director(app, p["id"], _long_pairs(12))
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        assert str((body.get("messages") or [{}])[0].get("content") or "") == COMPACT_SYSTEM
        return httpx.Response(200, json=chat_body(template_summary("模型训练专家手动摘要：学习率衰减策略已确认。")))

    _roles_on(app, handler)
    r = client.post(f"/api/v1/projects/{p['id']}/director-chat/compact", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    assert r.json()["compression"]["compacted"] is True
    assert len(seen) == 1
    _assert_thinking_off(seen[0])


# ---------------------------------------------------------------- d) 历史实验总结（map/reduce）
def test_history_summary_llm_requests_disable_thinking_in_chat_template_kwargs(
    client, h_admin1, app,
):
    configure_agent(client, h_admin1, model="mock-model", context_tokens=1200, thinking_mode="on")
    _p, g = _make_goal(client, h_admin1, name="压缩思考开关历史目标")
    _seed_history(app, g["id"], count=12, bulk=28)  # 共 40 个实验，触发分批 + 合并 >1 次调用
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=chat_body("批次/合并摘要：保留全部失败与经验"))

    _roles_on(app, handler)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        result = history_summary.get_history_summary(
            db, goal, settings=app.state.settings, transport=app.state.llm_transport,
        )
        db.commit()
    assert result["method"] == "model"
    assert len(seen) >= 3  # 多个 map 批次 + 最终总结
    for body in seen:
        _assert_thinking_off(body)


# ---------------------------------------------------------------- e) 实验/工作区 Agent 对话压缩
def test_workspace_compaction_request_disables_thinking_in_chat_template_kwargs(
    client, h_admin1, app,
):
    configure_agent(client, h_admin1, context_tokens=8000, max_output_tokens=1600, thinking_mode="on")
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=chat_body("摘要：实验执行过程摘要。"))

    _roles_on(app, handler)
    with app.state.session_factory() as db:
        user_id = db.query(User).filter(User.email == "admin1@test.local").one().id
    messages: list[dict] = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "TASK"},
    ]
    for i in range(30):
        messages.append({"role": "assistant", "content": f"第{i}步：" + "读取并修改了训练脚本。" * 15})
        messages.append({"role": "tool", "content": f"第{i}步输出：" + "命令输出内容。" * 20})
    with app.state.session_factory() as db:
        found = get_agent_client(db, user_id, app.state.settings, app.state.llm_transport)
        assert found is not None
        llm, _cfg_row, opts = found
        folded = _compact_workspace_messages(llm, opts, messages, keep_recent=2, max_summary_tokens=700)
    assert folded is not None
    assert len(seen) == 1
    assert seen[0]["messages"][0]["content"] == COMPACT_SYSTEM
    _assert_thinking_off(seen[0])
