"""草稿阶段绑定运行/测试环境接口与草稿 Agent 环境工具测试。

覆盖：PUT /projects/chat-drafts/{id}/training-env 与 /test-env（绑定/切换/解绑、DTO、跨用户/非属主校验、
确认草稿后项目继承绑定）；list_training_envs / bind_training_env 结果辅助函数与流式工具分支；
ask_user 跳过/回答后 tool 消息 ui.questions 保留。
"""

from __future__ import annotations

import json
from contextlib import contextmanager

import httpx
import pytest

from app.core.config import Settings
from app.db.base import utcnow
from app.models import ConversationDraft, Project, TrainingEnv, User
from app.services import agent as agent_svc
from app.services.agent import (
    BIND_TRAINING_ENV_TOOL,
    DRAFT_TOOLS,
    LIST_TRAINING_ENVS_TOOL,
    _bind_training_env_result,
    _list_training_envs_result,
)
from tests.conftest import configure_agent

ENV_PAYLOAD = {
    "name": "A100 训练机",
    "host": "10.0.0.5",
    "port": 2222,
    "username": "trainer",
    "auth_type": "password",
    "password": "s3cret-pw!",
    "remote_root": "/data/orbit",
    "reference_dir": "/data/ref-project",
    "activate_cmd": "source /opt/env.sh",
    "max_parallel": 2,
    "note": "内网机",
}

TEST_ENV_PAYLOAD = {
    "name": "测试机",
    "kind": "test",
    "host": "10.0.0.6",
    "port": 2200,
    "username": "tester",
    "auth_type": "key",
    "private_key": "-----BEGIN OPENSSH PRIVATE KEY-----\nsecret-key-body\n-----END OPENSSH PRIVATE KEY-----",
    "passphrase": "key-passphrase!",
    "remote_root": "/data/orbit-test",
    "reference_dir": "/data/test-ref",
}

LIST_FIELDS = {
    "id", "name", "host", "port", "username", "auth_type", "remote_root", "reference_dir",
    "activate_cmd", "max_parallel", "note", "last_status", "last_check_at", "last_probe", "bound",
}


# ---------------------------------------------------------------- fixtures / helpers
@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'agent.db'}",
        sim_autostart=False,
        seed_demo=False,
        jwt_secret="test-secret-key-for-jwt-signing-0123456789",
        fernet_secret="test-fernet-secret-0123456789",
        frontend_dist=str(tmp_path / "no-dist"),
        workspace_dir=str(tmp_path / "workspaces"),
        llm_timeout_seconds=5.0,
        llm_max_retries=0,
        llm_retry_backoff_seconds=0.0,
        llm_agents_enabled=False,
    )


@pytest.fixture
def install_llm(app):
    def install(handler):
        app.state.llm_transport = httpx.MockTransport(handler)
        return app.state.llm_transport

    yield install
    app.state.llm_transport = None


@contextmanager
def _roles_on(app):
    app.state.settings.llm_agents_enabled = True
    try:
        yield
    finally:
        app.state.settings.llm_agents_enabled = False


def _sse_response(*chunks: dict, model: str = "orbit-demo") -> httpx.Response:
    body = "".join("data: " + json.dumps(c, ensure_ascii=False) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "text/event-stream"})


def _sse_text(text: str, model: str = "orbit-demo", pieces: int = 2) -> list[dict]:
    size = max(1, (len(text) + pieces - 1) // pieces)
    return [
        {
            "id": "s", "object": "chat.completion.chunk", "model": model,
            "choices": [{"index": 0, "delta": {"content": text[i:i + size]}, "finish_reason": None}],
        }
        for i in range(0, len(text), size)
    ]


def _sse_tool(name: str, args: dict, call_id: str = "call_1", text: str = "", model: str = "orbit-demo") -> list[dict]:
    chunks = []
    if text:
        chunks.append({
            "id": "s", "object": "chat.completion.chunk", "model": model,
            "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}],
        })
    raw = json.dumps(args, ensure_ascii=False)
    half = len(raw) // 2
    chunks.append({
        "id": "s", "object": "chat.completion.chunk", "model": model,
        "choices": [{
            "index": 0,
            "delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {"name": name, "arguments": raw[:half]}}]},
            "finish_reason": None,
        }],
    })
    chunks.append({
        "id": "s", "object": "chat.completion.chunk", "model": model,
        "choices": [{
            "index": 0,
            "delta": {"tool_calls": [{"index": 0, "function": {"arguments": raw[half:]}}]},
            "finish_reason": "tool_calls",
        }],
    })
    return chunks


def _parse_sse(text: str) -> list[dict]:
    events = []
    for block in text.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                raw = line[5:].strip()
                if raw and raw != "[DONE]":
                    events.append(json.loads(raw))
    return events


def _post_stream(client, headers, draft_id, payload: dict) -> list[dict]:
    r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/messages/stream", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return _parse_sse(r.text)


def _all_keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _all_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _all_keys(v)


def _create_env(client, headers, payload: dict | None = None, **overrides) -> dict:
    data = dict(payload or ENV_PAYLOAD)
    data.update(overrides)
    r = client.post("/api/v1/training-envs", headers=headers, json=data)
    assert r.status_code == 200, r.text
    return r.json()


def _new_draft(client, headers) -> dict:
    r = client.post("/api/v1/projects/chat-drafts", headers=headers, json={"kind": "new"})
    assert r.status_code == 200, r.text
    return r.json()


def _fill_draft(client, headers, draft_id, *, name="绑定项目"):
    rows = [["主训练集", "图形", "/data/train", 1, 0, ""]]
    r = client.put(f"/api/v1/projects/chat-drafts/{draft_id}/rows", headers=headers, json={"rows": rows})
    assert r.status_code == 200, r.text
    for msg in (
        f"名称：{name}",
        "任务：CNN 图像分类",
        "环境：CPU · Python 3.11",
        "数据：自动生成，训练/验证/测试 8:1:1",
        "指标：准确率、F1、延迟",
        "约束：仅调整训练代码，不修改测试集",
    ):
        r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/messages", headers=headers, json={"text": msg})
        assert r.status_code == 200, r.text


# ---------------------------------------------------------------- 草稿绑定接口
def test_draft_env_bind_switch_unbind_and_dto(client, h_admin1, app):
    draft = _new_draft(client, h_admin1)
    did = draft["id"]
    assert draft["env_id"] is None and draft["test_env_id"] is None
    env_a = _create_env(client, h_admin1)
    env_b = _create_env(client, h_admin1, TEST_ENV_PAYLOAD, name="第二台", host="10.0.0.9", kind="training")

    def expected_summary(env):
        return {
            "id": env["id"], "name": env["name"], "host": env["host"], "port": env["port"],
            "username": env["username"], "remote_root": env["remote_root"], "reference_dir": env["reference_dir"],
        }

    # 绑定训练环境
    r = client.put(f"/api/v1/projects/chat-drafts/{did}/training-env", headers=h_admin1, json={"env_id": env_a["id"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == did and body["env_id"] == env_a["id"] and body["test_env_id"] is None
    assert body["env"] == expected_summary(env_a) and body["test_env"] is None
    assert "context" in body and "values" in body and "messages" in body
    assert "s3cret-pw!" not in r.text
    detail = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    assert body["env"] == detail["env"] and body["env_id"] == detail["env_id"]

    # 切换训练环境
    r = client.put(f"/api/v1/projects/chat-drafts/{did}/training-env", headers=h_admin1, json={"env_id": env_b["id"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["env_id"] == env_b["id"] and body["env"]["name"] == "第二台"
    assert "secret-key-body" not in r.text and "key-passphrase!" not in r.text

    # 绑定测试环境（与运行环境独立；只能用「测试环境」类型的机器）
    env_test = _create_env(client, h_admin1, TEST_ENV_PAYLOAD, name="独立测试机", host="10.0.0.10")
    r = client.put(f"/api/v1/projects/chat-drafts/{did}/test-env", headers=h_admin1, json={"env_id": env_test["id"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["env_id"] == env_b["id"] and body["test_env_id"] == env_test["id"]
    assert body["env"]["id"] == env_b["id"] and body["test_env"] == expected_summary(env_test)
    # 训练环境不能当测试环境：应被拒绝
    bad = client.put(f"/api/v1/projects/chat-drafts/{did}/test-env", headers=h_admin1, json={"env_id": env_a["id"]})
    assert bad.status_code == 422

    # 解绑训练环境与测试环境（env_id=null）
    r = client.put(f"/api/v1/projects/chat-drafts/{did}/training-env", headers=h_admin1, json={"env_id": None})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["env_id"] is None and body["env"] is None and body["test_env_id"] == env_test["id"]
    r = client.put(f"/api/v1/projects/chat-drafts/{did}/test-env", headers=h_admin1, json={"env_id": None})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["test_env_id"] is None and body["test_env"] is None
    with app.state.session_factory() as db:
        row = db.get(ConversationDraft, did)
        assert row.env_id is None and row.test_env_id is None


def test_draft_env_bind_ownership_and_missing(client, h_admin1, h_admin2, app):
    draft = _new_draft(client, h_admin1)
    did = draft["id"]
    other_env = _create_env(client, h_admin2, name="别人的环境", host="10.9.9.9")
    own_env = _create_env(client, h_admin1)

    # 跨用户环境：按现有 get_env 异常 404
    for endpoint in ("training-env", "test-env"):
        r = client.put(f"/api/v1/projects/chat-drafts/{did}/{endpoint}", headers=h_admin1, json={"env_id": other_env["id"]})
        assert r.status_code == 404, r.text
        assert "不存在或无权访问" in r.json()["detail"]
        r = client.put(f"/api/v1/projects/chat-drafts/{did}/{endpoint}", headers=h_admin1, json={"env_id": 999999})
        assert r.status_code == 404
        # 非属主草稿：404
        r = client.put(f"/api/v1/projects/chat-drafts/{did}/{endpoint}", headers=h_admin2, json={"env_id": own_env["id"]})
        assert r.status_code == 404
    with app.state.session_factory() as db:
        row = db.get(ConversationDraft, did)
        assert row.env_id is None and row.test_env_id is None


def test_draft_confirm_inherits_env_and_test_env(client, h_admin1, app):
    draft = _new_draft(client, h_admin1)
    did = draft["id"]
    _fill_draft(client, h_admin1, did, name="草稿绑定项目")
    train_env = _create_env(client, h_admin1)
    test_env = _create_env(client, h_admin1, TEST_ENV_PAYLOAD)

    r = client.put(f"/api/v1/projects/chat-drafts/{did}/training-env", headers=h_admin1, json={"env_id": train_env["id"]})
    assert r.status_code == 200, r.text
    r = client.put(f"/api/v1/projects/chat-drafts/{did}/test-env", headers=h_admin1, json={"env_id": test_env["id"]})
    assert r.status_code == 200, r.text
    r = client.post(
        f"/api/v1/projects/chat-drafts/{did}/tests", headers=h_admin1,
        json={"name": "验收集", "path": "/data/test_accept"},
    )
    assert r.status_code == 200, r.text

    r = client.post(f"/api/v1/projects/chat-drafts/{did}/confirm", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    project = r.json()
    assert project["env_id"] == train_env["id"] and project["test_env_id"] == test_env["id"]
    with app.state.session_factory() as db:
        p = db.get(Project, project["id"])
        assert p.env_id == train_env["id"] and p.test_env_id == test_env["id"]
        assert db.get(TrainingEnv, p.env_id).name == "A100 训练机"
        assert db.get(TrainingEnv, p.test_env_id).name == "测试机"


# ---------------------------------------------------------------- 工具契约与结果函数
def test_env_tool_schemas_in_draft_tools():
    names = {t["function"]["name"] for t in DRAFT_TOOLS}
    assert {"list_training_envs", "bind_training_env"} <= names
    list_fn = LIST_TRAINING_ENVS_TOOL["function"]
    assert list_fn["name"] == "list_training_envs"
    assert set(list_fn["parameters"]["properties"]) == {"purpose"}
    bind_fn = BIND_TRAINING_ENV_TOOL["function"]
    assert bind_fn["name"] == "bind_training_env"
    props = bind_fn["parameters"]["properties"]
    assert bind_fn["parameters"]["required"] == ["env_id"]
    assert props["env_id"]["type"] == "integer"
    assert props["role"]["enum"] == ["training", "test"]
    assert set(props) == {"purpose", "env_id", "role"}
    rule = agent_svc.DRAFT_TOOL_RULE
    assert "list_training_envs" in rule and "bind_training_env" in rule and "configure_training_env" in rule


def test_list_training_envs_result_public_fields_and_bound(client, h_admin1, h_admin2, app):
    env_pw = _create_env(client, h_admin1)
    env_key = _create_env(client, h_admin1, TEST_ENV_PAYLOAD, name="密钥机", host="10.0.0.7")
    _create_env(client, h_admin2, name="他人机器", host="10.9.9.9")
    draft = _new_draft(client, h_admin1)
    did = draft["id"]
    with app.state.session_factory() as db:
        row = db.get(ConversationDraft, did)
        row.env_id = env_pw["id"]
        row.test_env_id = env_key["id"]
        db.commit()
        pw_env = db.get(TrainingEnv, env_pw["id"])
        pw_env.last_status = "ok"
        pw_env.last_check_at = utcnow()
        pw_env.last_probe = {
            "fingerprint": "SHA256:FP-1",
            "hostname": "gpu-node-01",
            "gpus": ["GPU 0: NVIDIA A100-SXM4-80GB"],
            "password": "should-not-leak",
            "private_key": "should-not-leak",
        }
        db.commit()
        user = db.get(User, row.user_id)
        ok, summary, payload = _list_training_envs_result(db, user, row)

    assert ok is True and summary == "共 2 个运行环境"
    assert payload["env_id"] == env_pw["id"] and payload["test_env_id"] == env_key["id"]
    assert payload["count"] == 2 and len(payload["envs"]) == 2
    by_id = {item["id"]: item for item in payload["envs"]}
    assert set(by_id) == {env_pw["id"], env_key["id"]}  # 只列当前用户的环境
    for item in payload["envs"]:
        assert set(item) == LIST_FIELDS
    first = by_id[env_pw["id"]]
    assert first["name"] == "A100 训练机" and first["username"] == "trainer" and first["host"] == "10.0.0.5"
    assert first["auth_type"] == "password" and first["remote_root"] == "/data/orbit"
    assert first["reference_dir"] == "/data/ref-project" and first["activate_cmd"] == "source /opt/env.sh"
    assert first["max_parallel"] == 2 and first["note"] == "内网机"
    assert first["last_status"] == "ok" and first["last_check_at"] is not None
    assert first["last_probe"]["hostname"] == "gpu-node-01"
    assert first["last_probe"]["gpus"] == ["GPU 0: NVIDIA A100-SXM4-80GB"]
    assert first["bound"] == ["training"]
    second = by_id[env_key["id"]]
    assert second["bound"] == ["test"] and second["auth_type"] == "key"
    assert second["activate_cmd"] == "" and second["reference_dir"] == "/data/test-ref"

    raw = json.dumps(payload, ensure_ascii=False)
    for forbidden in ("s3cret-pw!", "secret-key-body", "key-passphrase!", "should-not-leak"):
        assert forbidden not in raw
    assert not (set(_all_keys(payload)) & {
        "password", "password_enc", "private_key", "private_key_enc", "passphrase", "passphrase_enc",
    })


def test_list_training_envs_bound_same_env_both_roles(client, h_admin1, app):
    env = _create_env(client, h_admin1)
    draft = _new_draft(client, h_admin1)
    with app.state.session_factory() as db:
        row = db.get(ConversationDraft, draft["id"])
        row.env_id = env["id"]
        row.test_env_id = env["id"]
        db.commit()
        user = db.get(User, row.user_id)
        ok, _summary, payload = _list_training_envs_result(db, user, row)
    assert ok is True
    assert payload["envs"][0]["bound"] == ["training", "test"]


def test_bind_training_env_result_roles_and_errors(client, h_admin1, h_admin2, app):
    env_a = _create_env(client, h_admin1)
    env_b = _create_env(client, h_admin1, TEST_ENV_PAYLOAD, name="测试机", host="10.0.0.6")
    other = _create_env(client, h_admin2, name="别人的环境", host="10.9.9.9")
    draft = _new_draft(client, h_admin1)
    did = draft["id"]

    with app.state.session_factory() as db:
        row = db.get(ConversationDraft, did)
        user = db.get(User, row.user_id)

        # 绑定运行环境（默认 role=training）
        ok, summary, payload = _bind_training_env_result(db, user, row, {"env_id": env_a["id"]})
        assert ok is True and summary == "已绑定运行环境 · A100 训练机（trainer@10.0.0.5）"
        assert row.env_id == env_a["id"] and row.test_env_id is None
        assert payload["ok"] is True and payload["role"] == "training" and payload["env_id"] == env_a["id"]
        assert payload["draft_env_id"] == env_a["id"] and payload["draft_test_env_id"] is None
        assert payload["env"]["name"] == "A100 训练机" and payload["env"]["has_password"] is True
        assert "s3cret-pw!" not in json.dumps(payload, ensure_ascii=False)
        db.commit()

        # 绑定测试环境（role=test），不影响运行环境
        ok, summary, payload = _bind_training_env_result(db, user, row, {"env_id": env_b["id"], "role": "test"})
        assert ok is True and summary == "已绑定测试环境 · 测试机（tester@10.0.0.6）"
        assert row.env_id == env_a["id"] and row.test_env_id == env_b["id"]
        assert payload["role"] == "test" and payload["draft_test_env_id"] == env_b["id"]
        assert "secret-key-body" not in json.dumps(payload, ensure_ascii=False)
        db.commit()

        # 切换到另一个运行环境
        ok, summary, payload = _bind_training_env_result(db, user, row, {"env_id": env_b["id"], "role": "training"})
        assert ok is True and summary == "已绑定运行环境 · 测试机（tester@10.0.0.6）"
        assert row.env_id == env_b["id"] and row.test_env_id == env_b["id"]
        db.commit()

        # 非法 role：失败且不改草稿
        ok, summary, payload = _bind_training_env_result(db, user, row, {"env_id": env_a["id"], "role": "invalid"})
        assert ok is False and "role" in summary and payload["ok"] is False and "role" in payload["message"]
        assert row.env_id == env_b["id"] and row.test_env_id == env_b["id"]

        # 他人环境 / 不存在的 env_id / 非法 env_id：失败且不改草稿
        for bad_args, expected in (
            ({"env_id": other["id"]}, "不存在或无权访问"),
            ({"env_id": 999999}, "不存在或无权访问"),
            ({"env_id": "abc"}, "env_id 必须是整数"),
            ({}, "env_id"),
        ):
            ok, summary, payload = _bind_training_env_result(db, user, row, bad_args)
            assert ok is False and payload["ok"] is False
            assert expected in summary and expected in payload["message"]
            assert row.env_id == env_b["id"] and row.test_env_id == env_b["id"]
        db.commit()


# ---------------------------------------------------------------- 流式工具分支
def test_list_and_bind_env_tools_stream(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1)
    env_a = _create_env(client, h_admin1)
    env_b = _create_env(client, h_admin1, TEST_ENV_PAYLOAD)
    draft = _new_draft(client, h_admin1)
    did = draft["id"]
    steps = [
        ("list_training_envs", {"purpose": "查看可用环境"}, "l1"),
        ("bind_training_env", {"env_id": env_a["id"], "purpose": "绑定运行环境"}, "b1"),
        ("bind_training_env", {"env_id": env_b["id"], "role": "test", "purpose": "绑定测试环境"}, "b2"),
    ]
    state = {"n": 0}
    tool_payloads: dict[str, dict] = {}
    tool_names_seen: set[str] = set()

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        tool_names_seen.update(t["function"]["name"] for t in body.get("tools", []))
        last = body["messages"][-1]
        if last.get("role") == "tool":
            tool_payloads[str(last.get("tool_call_id"))] = json.loads(last["content"])
        if state["n"] < len(steps):
            name, args, call_id = steps[state["n"]]
            state["n"] += 1
            return _sse_response(*_sse_tool(name, args, call_id=call_id))
        return _sse_response(*_sse_text("已绑定运行环境与测试环境。"))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, did, {"text": "用 17 服务器和测试机"})

    assert {"list_training_envs", "bind_training_env"} <= tool_names_seen
    calls = [e for e in events if e["type"] == "tool_call"]
    results = [e for e in events if e["type"] == "tool_result"]
    assert [c["name"] for c in calls] == ["list_training_envs", "bind_training_env", "bind_training_env"]
    assert [r["name"] for r in results] == ["list_training_envs", "bind_training_env", "bind_training_env"]
    assert results[0]["ok"] is True and results[0]["summary"] == "共 2 个运行环境"
    assert results[1]["ok"] is True and results[1]["summary"] == "已绑定运行环境 · A100 训练机（trainer@10.0.0.5）"
    assert results[2]["ok"] is True and results[2]["summary"] == "已绑定测试环境 · 测试机（tester@10.0.0.6）"
    assert results[1]["purpose"] == "绑定运行环境" and results[2]["purpose"] == "绑定测试环境"

    list_payload = tool_payloads["l1"]
    assert list_payload["count"] == 2 and list_payload["env_id"] is None and list_payload["test_env_id"] is None
    assert tool_payloads["b1"]["env_id"] == env_a["id"]
    assert tool_payloads["b2"]["draft_test_env_id"] == env_b["id"]
    raw_events = json.dumps(events, ensure_ascii=False)
    for forbidden in ("s3cret-pw!", "secret-key-body", "key-passphrase!"):
        assert forbidden not in raw_events

    done = events[-1]
    assert done["type"] == "done"
    assert done["draft"]["env_id"] == env_a["id"] and done["draft"]["test_env_id"] == env_b["id"]
    tool_msgs = [m for m in done["draft"]["messages"] if m.get("role") == "tool"]
    by_name = {m["ui"]["name"]: m for m in tool_msgs}
    assert by_name["list_training_envs"]["ui"]["label"] == "列出运行环境"
    assert by_name["list_training_envs"]["ui"]["summary"] == "共 2 个运行环境"
    assert by_name["bind_training_env"]["ui"]["label"] in ("绑定运行环境", "绑定测试环境")
    assert all(m["ui"]["purpose"] for m in tool_msgs)
    # 草稿绑定已落库
    with app.state.session_factory() as db:
        row = db.get(ConversationDraft, did)
        assert row.env_id == env_a["id"] and row.test_env_id == env_b["id"]
        assert "s3cret-pw!" not in json.dumps(row.messages, ensure_ascii=False)


# ---------------------------------------------------------------- ask_user ui.questions
ASK_QUESTIONS = [
    {
        "question": "这个项目主要处理什么任务？",
        "options": [
            {"label": "CNN 图像分类", "description": "视觉任务"},
            {"label": "语音降噪", "description": "声学任务"},
        ],
    },
    {"question": "是否使用已有运行环境？"},
]


def test_ask_user_answer_keeps_questions_in_tool_ui(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1)
    draft = _new_draft(client, h_admin1)
    did = draft["id"]
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] > 1:
            return _sse_response(*_sse_text("明白了。"))
        return _sse_response(*_sse_tool("ask_user", {"questions": ASK_QUESTIONS, "purpose": "确认任务"}, call_id="ask_a1"))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, did, {"text": "帮我建个项目"})
    q = next(e for e in events if e["type"] == "question")
    assert len(q["questions"]) == 2

    with _roles_on(app):
        events2 = _post_stream(client, h_admin1, did, {"answer": "CNN 图像分类", "question_id": q["question_id"]})
    done = events2[-1]
    assert done["type"] == "done" and done["pending_question"] is None
    tool_msg = next(m for m in done["draft"]["messages"] if m.get("role") == "tool" and m.get("name") == "ask_user")
    ui = tool_msg["ui"]
    assert ui["label"] == "提问回答" and ui["ok"] is True and ui["purpose"] == "确认任务"
    assert ui["question_id"] == q["question_id"]
    assert len(ui["questions"]) == 2
    assert ui["questions"][0]["question"] == "这个项目主要处理什么任务？"
    assert ui["questions"][0]["options"][1]["label"] == "语音降噪"
    assert ui["questions"][1] == {"question": "是否使用已有运行环境？", "options": []}


def test_ask_user_skipped_keeps_questions_in_tool_ui(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1)
    draft = _new_draft(client, h_admin1)
    did = draft["id"]
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] > 1:
            return _sse_response(*_sse_text("好的，直接按新消息处理。"))
        return _sse_response(*_sse_tool("ask_user", {"questions": ASK_QUESTIONS, "purpose": "确认任务"}, call_id="ask_s1"))

    install_llm(handler)
    with _roles_on(app):
        events = _post_stream(client, h_admin1, did, {"text": "帮我建个项目"})
    q = next(e for e in events if e["type"] == "question")

    # 不回答提问，直接发送新消息 → 跳过提问的 tool 消息仍保留 questions
    with _roles_on(app):
        events2 = _post_stream(client, h_admin1, did, {"text": "直接告诉你：语音降噪"})
    done = events2[-1]
    assert done["type"] == "done" and done["pending_question"] is None
    tool_msg = next(m for m in done["draft"]["messages"] if m.get("role") == "tool" and m.get("name") == "ask_user")
    ui = tool_msg["ui"]
    assert ui["label"] == "提问回答" and ui["ok"] is False
    assert ui["summary"] == "用户未回答，已跳过"
    assert len(ui["questions"]) == 2
    assert ui["questions"][0]["question"] == "这个项目主要处理什么任务？"
    assert ui["questions"][0]["options"][0]["label"] == "CNN 图像分类"
    assert ui["questions"][1]["question"] == "是否使用已有运行环境？"
    # 跳过的提问与 pending 中的问题一致
    assert ui["questions"] == q["questions"]
