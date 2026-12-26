"""对话附件上传与多模态消息测试。

覆盖：上传（图片 / 文本、大小上限、类型白名单、权限 / 跨 firm）、下载权限、四类对话携带图片附件
时送入模型的 user 消息为 OpenAI 内容块数组（image_url 为 data URL）且历史接口回显 attachments、
文本附件拼进文本并截断、content_text 对内容块数组的降级、导出包含附件文件名。
"""

from __future__ import annotations

import json
import time
from contextlib import contextmanager

import httpx
from sqlalchemy import select

from app.models import Experiment, ExperimentAgentEvent, ExperimentAgentSession, Goal
from app.providers.llm import LLMClient, content_blocks, content_text, sanitize_messages_for_log, user_message_content
from app.services import chat_runtime
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import _parse_sse, _sse_response, _sse_text

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00\x01\x02\x03" * 8


def _wait_idle(timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not chat_runtime.hub.active_keys():
            return
        time.sleep(0.02)
    raise AssertionError(f"background turns still active: {chat_runtime.hub.active_keys()}")


@contextmanager
def _roles_on(app, handler):
    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        yield
    finally:
        _wait_idle()
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


def _me(client, headers):
    r = client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _upload(client, headers, filename="pic.png", content=PNG_BYTES, content_type="image/png"):
    r = client.post(
        "/api/v1/uploads", headers=headers,
        files={"file": (filename, content, content_type)},
    )
    return r


def _upload_ok(client, headers, filename="pic.png", content=PNG_BYTES, content_type="image/png") -> dict:
    r = _upload(client, headers, filename, content, content_type)
    assert r.status_code in (200, 201), r.text
    return r.json()


def _new_draft(client, headers):
    r = client.post("/api/v1/projects/chat-drafts", headers=headers, json={"kind": "new"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _last_user_content(captured: dict):
    msgs = captured["messages"]
    for msg in reversed(msgs):
        if msg.get("role") == "user":
            return msg.get("content")
    raise AssertionError(f"no user message in {msgs}")


# ---------------------------------------------------------------- 1) 上传与下载
def test_upload_image_returns_metadata_and_download_inline(client, h_admin1):
    r = _upload(client, h_admin1)
    assert r.status_code in (200, 201), r.text
    data = r.json()
    assert data["filename"] == "pic.png"
    assert data["mime"] == "image/png" and data["kind"] == "image"
    assert data["size"] == len(PNG_BYTES)
    assert data["url"] == f"/api/v1/uploads/{data['id']}"

    r = client.get(data["url"], headers=h_admin1)
    assert r.status_code == 200
    assert r.content == PNG_BYTES
    assert r.headers["content-type"].startswith("image/png")
    assert "inline" in r.headers.get("content-disposition", "")
    assert "no-store" in r.headers.get("cache-control", "")

    # 未登录不能下载
    assert client.get(data["url"]).status_code == 401


def test_upload_text_code_and_rejects_bad_type_empty_and_oversize(client, h_admin1, app):
    r = _upload(client, h_admin1, "notes.md", b"# hello\n", "text/markdown")
    assert r.status_code in (200, 201), r.text
    assert r.json()["kind"] == "text" and r.json()["mime"] == "text/markdown"

    r = _upload(client, h_admin1, "script.py", b"print(1)\n", "application/octet-stream")
    assert r.status_code in (200, 201), r.text
    assert r.json()["kind"] == "text"

    # 非法类型
    r = _upload(client, h_admin1, "evil.exe", b"MZ...", "application/octet-stream")
    assert r.status_code in (415, 422), r.text
    # 空文件
    r = _upload(client, h_admin1, "empty.txt", b"", "text/plain")
    assert r.status_code == 422
    # 超过大小上限（通过 settings 调小上限验证 413）
    old_limit = app.state.settings.upload_max_bytes
    app.state.settings.upload_max_bytes = 32
    try:
        r = _upload(client, h_admin1, "big.txt", b"x" * 200, "text/plain")
        assert r.status_code in (413, 422), r.text
    finally:
        app.state.settings.upload_max_bytes = old_limit


def test_upload_download_permissions_same_firm_and_cross_firm(client, h_admin1, h_member1, h_admin2):
    data = _upload_ok(client, h_admin1)
    url = data["url"]
    # 同 firm 成员可下载
    assert client.get(url, headers=h_member1).status_code == 200
    # 其它 firm 不可见（404，不泄露存在性）
    assert client.get(url, headers=h_admin2).status_code == 404
    # 不存在 → 404
    assert client.get("/api/v1/uploads/999999", headers=h_admin1).status_code == 404
    # 平台管理员（无 firm）不可见
    r = client.post("/api/v1/auth/login", json={"email": "platform@test.local", "password": "orbit123"})
    h_platform = {"Authorization": "Bearer " + r.json()["token"]}
    assert client.get(url, headers=h_platform).status_code == 404


# ---------------------------------------------------------------- 2) 草稿：图片附件 → 内容数组
def test_draft_message_with_image_attachment_sends_content_blocks(client, h_admin1, app):
    configure_agent(client, h_admin1)
    did = _new_draft(client, h_admin1)
    up = _upload_ok(client, h_admin1)
    captured = []

    def handler(request):
        captured.append(json.loads(request.content))
        return _sse_response(*_sse_text("我看到了图片。"))

    with _roles_on(app, handler):
        r = client.post(
            f"/api/v1/projects/chat-drafts/{did}/messages/stream", headers=h_admin1,
            json={"text": "看看这张图", "attachments": [up["id"]]},
        )
        assert r.status_code == 200, r.text
        events = _parse_sse(r.text)

    assert events[-1]["type"] == "done"
    assert len(captured) == 1
    content = _last_user_content(captured[0])
    assert isinstance(content, list)
    assert content[0]["type"] == "text" and "看看这张图" in content[0]["text"]
    image_blocks = [b for b in content if b.get("type") == "image_url"]
    assert len(image_blocks) == 1
    url = image_blocks[0]["image_url"]["url"]
    assert url.startswith("data:image/png;base64,")

    # 历史接口回显 attachments
    draft = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    user_msg = next(m for m in draft["messages"] if m["role"] == "user")
    assert user_msg["content"] == "看看这张图"
    assert user_msg["attachments"] == [{
        "id": up["id"], "filename": "pic.png", "mime": "image/png", "size": len(PNG_BYTES),
        "url": up["url"], "kind": "image",
    }]
    # 请求日志落库不包含 base64（脱敏为占位）
    import base64

    from app.models import LLMRequestLog

    raw_b64 = base64.b64encode(PNG_BYTES).decode("ascii")
    with app.state.session_factory() as db:
        row = db.scalar(
            select(LLMRequestLog)
            .where(LLMRequestLog.scope_type == "draft", LLMRequestLog.scope_id == did)
            .order_by(LLMRequestLog.id.desc())
        )
        assert row is not None
        body_text = json.dumps(row.request_body or {}, ensure_ascii=False)
        assert "base64," in body_text and "省略图片数据" in body_text
        assert raw_b64 not in body_text


def test_draft_text_attachment_appended_and_truncated(client, h_admin1, app):
    configure_agent(client, h_admin1)
    did = _new_draft(client, h_admin1)
    long_text = "A" * 10000
    txt = _upload_ok(client, h_admin1, "material.txt", long_text.encode("utf-8"), "text/plain")
    md = _upload_ok(client, h_admin1, "notes.md", "关键结论：学习率减半".encode("utf-8"), "text/markdown")
    captured = []

    def handler(request):
        captured.append(json.loads(request.content))
        return _sse_response(*_sse_text("收到附件。"))

    with _roles_on(app, handler):
        events = _parse_sse(client.post(
            f"/api/v1/projects/chat-drafts/{did}/messages/stream", headers=h_admin1,
            json={"text": "参考附件", "attachments": [txt["id"], md["id"]]},
        ).text)
    assert events[-1]["type"] == "done"
    content = _last_user_content(captured[0])
    assert isinstance(content, str)
    assert "参考附件" in content
    assert "【附件：material.txt】" in content
    assert "【附件：notes.md】" in content and "关键结论：学习率减半" in content
    # 截断：不包含 10000 个 A，带截断标记
    assert "A" * 9000 not in content
    assert "已截断" in content


def test_content_text_degrades_openai_content_blocks():
    blocks = [
        {"type": "text", "text": "请看这张图"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
    ]
    assert content_text(blocks) == "请看这张图[图片]"
    assert content_text("旧消息") == "旧消息"
    assert content_text(None) == ""
    # 构造与脱敏辅助
    built = content_blocks("说明", [{"url": "data:image/png;base64,AAAA"}])
    assert built[0] == {"type": "text", "text": "说明"}
    assert built[1]["type"] == "image_url"
    assert user_message_content("纯文本", []) == "纯文本"
    sanitized = sanitize_messages_for_log([{"role": "user", "content": built}])
    assert "AAAA" not in json.dumps(sanitized)
    assert "省略图片数据" in json.dumps(sanitized, ensure_ascii=False)


# ---------------------------------------------------------------- 3) 附件上传校验 / 导出
def test_message_rejects_invalid_or_foreign_attachment(client, h_admin1, h_admin2, app):
    configure_agent(client, h_admin1)
    did = _new_draft(client, h_admin1)
    foreign = _upload_ok(client, h_admin2, "other.png")
    r = client.post(
        f"/api/v1/projects/chat-drafts/{did}/messages/stream", headers=h_admin1,
        json={"text": "带别人的附件", "attachments": [foreign["id"]]},
    )
    assert r.status_code == 404, r.text
    r = client.post(
        f"/api/v1/projects/chat-drafts/{did}/messages/stream", headers=h_admin1,
        json={"text": "不存在的附件", "attachments": [999999]},
    )
    assert r.status_code == 404, r.text
    r = client.post(
        f"/api/v1/projects/chat-drafts/{did}/messages/stream", headers=h_admin1,
        json={"text": "坏格式", "attachments": "not-a-list"},
    )
    assert r.status_code == 422


def test_draft_export_and_history_include_attachment_filename(client, h_admin1):
    configure_agent(client, h_admin1)
    did = _new_draft(client, h_admin1)
    up = _upload_ok(client, h_admin1, "diagram.png")
    # 角色关闭走内置规则助手（无需 LLM），消息仍应持久化附件
    r = client.post(
        f"/api/v1/projects/chat-drafts/{did}/messages", headers=h_admin1,
        json={"text": "请记录附图", "attachments": [up["id"]]},
    )
    assert r.status_code == 200, r.text
    draft = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    user_msg = next(m for m in draft["messages"] if m["role"] == "user" and m["content"] == "请记录附图")
    assert user_msg["attachments"][0]["filename"] == "diagram.png"
    assert user_msg["attachments"][0]["kind"] == "image"

    r = client.get(f"/api/v1/projects/chat-drafts/{did}/export", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert "diagram.png" in r.json()["content"]


# ---------------------------------------------------------------- 4) 协调者 / 模型训练专家：图片附件
def test_coordinator_message_with_image_attachment(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="协调附件项目")
    g = create_goal(client, h_admin1, p["id"], name="协调附件目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    assert client.post(f"/api/v1/goals/{gid}/start", headers=h_admin1).status_code == 200
    up = _upload_ok(client, h_admin1)
    captured = []

    def handler(request):
        captured.append(json.loads(request.content))
        return _sse_response(*_sse_text("已结合图片分析。"))

    with _roles_on(app, handler):
        r = client.post(
            f"/api/v1/goals/{gid}/coordinator/messages/stream", headers=h_admin1,
            json={"text": "看看这张训练曲线", "attachments": [up["id"]]},
        )
        assert r.status_code == 200, r.text
        events = _parse_sse(r.text)
    assert events[-1]["type"] == "done"
    content = _last_user_content(captured[0])
    assert isinstance(content, list)
    assert content[0]["type"] == "text" and "看看这张训练曲线" in content[0]["text"]
    image = next(b for b in content if b["type"] == "image_url")
    assert image["image_url"]["url"].startswith("data:image/png;base64,")

    # 历史列表回显附件
    data = client.get(f"/api/v1/goals/{gid}/coordinator/messages", headers=h_admin1).json()
    user_msg = next(m for m in data["messages"] if m["role"] == "user" and m["content"] == "看看这张训练曲线")
    assert user_msg["attachments"][0]["id"] == up["id"]
    assert user_msg["attachments"][0]["kind"] == "image"


def test_director_message_with_image_attachment(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="模型训练专家附件项目")
    pid = p["id"]
    up = _upload_ok(client, h_admin1, "curve.png")
    captured = []

    def handler(request):
        captured.append(json.loads(request.content))
        return _sse_response(*_sse_text("已结合图片给出建议。"))

    with _roles_on(app, handler):
        r = client.post(
            f"/api/v1/projects/{pid}/director/messages/stream", headers=h_admin1,
            json={"text": "看这张损失曲线", "attachments": [up["id"]]},
        )
        assert r.status_code == 200, r.text
        events = _parse_sse(r.text)
    assert events[-1]["type"] == "done"
    content = _last_user_content(captured[0])
    assert isinstance(content, list)
    image = next(b for b in content if b["type"] == "image_url")
    assert image["image_url"]["url"].startswith("data:image/png;base64,")
    assert "看这张损失曲线" in content[0]["text"]

    deadline = time.time() + 5
    msgs = []
    while time.time() < deadline:
        msgs = client.get(f"/api/v1/projects/{pid}/director/messages", headers=h_admin1).json()["messages"]
        if any(m["role"] == "user" and m["content"] == "看这张损失曲线" for m in msgs):
            break
        time.sleep(0.03)
    user_msg = next(m for m in msgs if m["role"] == "user" and m["content"] == "看这张损失曲线")
    assert user_msg["attachments"][0]["id"] == up["id"]
    assert user_msg["attachments"][0]["url"] == up["url"]


# ---------------------------------------------------------------- 5) 执行者 Agent：图片附件
def test_experiment_agent_message_with_image_attachment(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1, context_tokens=32000)
    project = create_project(client, h_admin1, name="实验附件项目")
    goal_dto = create_goal(client, h_admin1, project["id"], name="实验附件目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书：测试实验", state="running",
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id
        db.add(ExperimentAgentSession(
            firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp_id,
            status="running", model="mock", context={}, summary="", error="",
        ))
        db.commit()
    up = _upload_ok(client, h_admin1, "workspace.png")

    r = client.post(
        f"/api/v1/experiments/{exp_id}/agent-messages", headers=h_admin1,
        json={"text": "参考这张截图调整代码", "attachments": [up["id"]]},
    )
    assert r.status_code == 200, r.text
    seq = r.json()["seq"]
    trace = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    ev = next(e for e in trace["events"] if e["seq"] == seq)
    assert ev["attachments"][0]["id"] == up["id"] and ev["attachments"][0]["kind"] == "image"
    assert ev["status"] == "queued"

    captured: list[list[dict]] = []

    def stream(self, messages, *, tools=None, temperature=0.4, max_tokens=1200, on_empty_retry=None, observer=None):
        captured.append(messages)
        yield "done", {
            "content": "收到，按图片调整。", "reasoning": "", "tool_calls": [],
            "model": "fake", "finish_reason": "stop",
        }

    monkeypatch.setattr(LLMClient, "chat_stream", stream)
    app.state.settings.llm_agents_enabled = True
    try:
        from app.services.agent import experiment_workspace_agent

        with app.state.session_factory() as db:
            goal = db.get(Goal, goal_dto["id"])
            exp = db.get(Experiment, exp_id)
            result, run = experiment_workspace_agent(
                db, goal, exp, idea=None, settings=app.state.settings, transport=None,
            )
            db.commit()
    finally:
        app.state.settings.llm_agents_enabled = False
    assert result is not None and run is not None and run.status == "ok"
    assert captured, "model was not called"
    user_msgs = [m for m in captured[0] if m.get("role") == "user" and isinstance(m.get("content"), list)]
    assert user_msgs, captured[0]
    image = next(b for b in user_msgs[-1]["content"] if b["type"] == "image_url")
    assert image["image_url"]["url"].startswith("data:image/png;base64,")
    assert "参考这张截图调整代码" in user_msgs[-1]["content"][0]["text"]

    with app.state.session_factory() as db:
        row = db.scalar(
            select(ExperimentAgentEvent).where(
                ExperimentAgentEvent.experiment_id == exp_id, ExperimentAgentEvent.seq == seq,
            )
        )
        assert row is not None and (row.data or {}).get("status") == "sent"
