"""项目训练契约：校验服务、契约文件写入限制、草稿工具与接口权限 / 落库测试。

远端访问全部 monkeypatch remote_ssh.run/read_file/stat/listdir/write_file，不依赖真实训练机。
"""

from __future__ import annotations

import json
import posixpath

import httpx
import pytest

from app.models import ConversationDraft, Project, TrainingEnv
from app.services import agent as agent_svc
from app.services import contract, remote_ssh
from tests.conftest import configure_agent, create_project

ENV_PAYLOAD = {
    "name": "契约训练机",
    "host": "10.0.0.5",
    "port": 2222,
    "username": "trainer",
    "auth_type": "password",
    "password": "s3cret-pw",
    "remote_root": "/data/orbit",
    "reference_dir": "/data/ref-project",
}

TEST_ENV_PAYLOAD = {
    "name": "契约测试机",
    "kind": "test",
    "host": "10.0.0.6",
    "port": 2200,
    "username": "tester",
    "auth_type": "password",
    "password": "s3cret-pw",
    "remote_root": "/data/orbit-test",
    "reference_dir": "/data/test-ref",
}

GOOD_TRAIN = (
    "import json, torch\n"
    "for epoch in range(3):\n"
    "    torch.save({'epoch': epoch}, f'epoch-{epoch:04d}.pt')\n"
    "    with open('checkpoints.jsonl', 'a') as f:\n"
    "        f.write(json.dumps({'file': f'epoch-{epoch:04d}.pt', 'epoch': epoch, 'loss': 0.1}) + '\\n')\n"
)


def _create_env(client, headers, payload=None, **overrides):
    data = dict(payload or ENV_PAYLOAD)
    data.update(overrides)
    r = client.post("/api/v1/training-envs", headers=headers, json=data)
    assert r.status_code == 200, r.text
    return r.json()


def _bind(client, headers, project_id, env_id):
    r = client.put(f"/api/v1/projects/{project_id}/training-env", headers=headers, json={"env_id": env_id})
    assert r.status_code == 200, r.text


def _bind_test(client, headers, project_id, env_id):
    r = client.put(f"/api/v1/projects/{project_id}/test-env", headers=headers, json={"env_id": env_id})
    assert r.status_code == 200, r.text


def _install_remote(monkeypatch, trees: dict[str, dict[str, str]], written: list | None = None):
    """按参考工程目录树模拟远端 stat / listdir / read_file / write_file。"""

    def match(path: str):
        norm = str(path or "").replace("\\", "/").rstrip("/")
        for root, files in trees.items():
            normalized_root = root.rstrip("/")
            if norm == normalized_root:
                return normalized_root, None
            for rel in files:
                if posixpath.join(normalized_root, rel) == norm:
                    return normalized_root, rel
        return None, None

    def fake_stat(target, path):
        root, rel = match(path)
        if root is None:
            return None
        if rel is None:
            return {"is_dir": True, "size": 0, "mtime": 0.0}
        return {"is_dir": False, "size": len(trees[root][rel].encode("utf-8")), "mtime": 0.0}

    def fake_listdir(target, path):
        root, rel = match(path)
        if root is None or rel is not None:
            raise remote_ssh.RemoteError(f"远端目录不存在：{path}")
        files = trees[root]
        names = sorted(name for name in files if "/" not in name)
        return [
            {"name": name, "is_dir": False, "size": len(files[name].encode("utf-8"))}
            for name in names
        ]

    def fake_read_file(target, path, *, max_bytes=256 * 1024):
        root, rel = match(path)
        if root is None or rel is None:
            raise remote_ssh.RemoteError(f"远端文件不存在：{path}")
        return trees[root][rel].encode("utf-8")[:max_bytes]

    def fake_write_file(target, path, data):
        if written is not None:
            written.append((path, data))

    monkeypatch.setattr(remote_ssh, "stat", fake_stat)
    monkeypatch.setattr(remote_ssh, "listdir", fake_listdir)
    monkeypatch.setattr(remote_ssh, "read_file", fake_read_file)
    monkeypatch.setattr(remote_ssh, "write_file", fake_write_file)


def _checks(body: dict) -> dict[str, dict]:
    return {c["name"]: c for c in body["checks"]}


GOOD_TREE = {
    "/data/ref-project": {
        "orbit_metrics.py": "print('{\"name\": \"acc\", \"value\": 0.9}')\n",
        "orbit_eval.py": "print('{\"checkpoint\": \"epoch-0001.pt\", \"epoch\": 1, \"loss\": 0.1, \"name\": \"acc\", \"value\": 0.9}')\n",
        "train.py": GOOD_TRAIN,
    }
}


def test_validate_contract_pass_persists_and_dto(client, h_admin1, app, monkeypatch):
    env = _create_env(client, h_admin1)
    project = create_project(client, h_admin1, name="契约通过项目")
    pid = project["id"]
    _bind(client, h_admin1, pid, env["id"])
    _install_remote(monkeypatch, GOOD_TREE)

    r = client.post(f"/api/v1/projects/{pid}/contract/validate", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True, body
    assert body["env_id"] == env["id"] and body["env_name"] == "契约训练机"
    assert body["checked_at"]
    checks = _checks(body)
    assert [c["name"] for c in body["checks"]] == [
        "training_env", "reference_dir", "orbit_metrics", "orbit_eval", "train_entry",
    ]
    assert all(c["ok"] for c in body["checks"])
    assert "train.py" in checks["train_entry"]["detail"]

    with app.state.session_factory() as db:
        assert db.get(Project, pid).contract["ok"] is True
    dto = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert dto["contract"]["ok"] is True and dto["contract"]["checks"]


def test_validate_contract_missing_files_and_entry_markers(client, h_admin1, app, monkeypatch):
    env = _create_env(client, h_admin1)
    project = create_project(client, h_admin1, name="契约缺失项目")
    pid = project["id"]
    _bind(client, h_admin1, pid, env["id"])
    _install_remote(monkeypatch, {"/data/ref-project": {"train.py": "print('no markers here')\n"}})

    r = client.post(f"/api/v1/projects/{pid}/contract/validate", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False
    checks = _checks(body)
    assert checks["orbit_metrics"]["ok"] is False
    assert checks["orbit_eval"]["ok"] is False
    assert checks["train_entry"]["ok"] is False
    assert "缺少文件" in checks["orbit_metrics"]["detail"]
    assert "epoch-" in checks["train_entry"]["detail"]


def test_validate_contract_checks_test_env_orbit_eval(client, h_admin1, app, monkeypatch):
    env = _create_env(client, h_admin1)
    test_env = _create_env(client, h_admin1, payload=TEST_ENV_PAYLOAD)
    project = create_project(client, h_admin1, name="契约测试环境项目")
    pid = project["id"]
    _bind(client, h_admin1, pid, env["id"])
    _bind_test(client, h_admin1, pid, test_env["id"])
    _install_remote(
        monkeypatch,
        {
            "/data/ref-project": dict(GOOD_TREE["/data/ref-project"]),
            "/data/test-ref": {"train.py": "print('x')\n"},
        },
    )

    r = client.post(f"/api/v1/projects/{pid}/contract/validate", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False
    assert body["test_env_id"] == test_env["id"] and body["test_env_name"] == "契约测试机"
    checks = _checks(body)
    assert checks["orbit_metrics"]["ok"] and checks["train_entry"]["ok"]
    assert checks["test_env_orbit_eval"]["ok"] is False
    assert "缺少文件" in checks["test_env_orbit_eval"]["detail"]


def test_validate_contract_without_training_env(client, h_admin1, app):
    project = create_project(client, h_admin1, name="未绑定环境项目")
    pid = project["id"]
    r = client.post(f"/api/v1/projects/{pid}/contract/validate", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False
    assert _checks(body)["training_env"]["ok"] is False
    assert "未绑定训练环境" in _checks(body)["training_env"]["detail"]
    with app.state.session_factory() as db:
        assert db.get(Project, pid).contract["ok"] is False


def test_contract_validate_permissions(client, h_admin1, h_member1, h_admin2, app):
    project = create_project(client, h_admin1, name="契约权限项目")
    pid = project["id"]
    assert client.post(f"/api/v1/projects/{pid}/contract/validate", headers=h_member1).status_code == 404
    assert client.post(f"/api/v1/projects/{pid}/contract/validate", headers=h_admin2).status_code == 404
    with app.state.session_factory() as db:
        assert db.get(Project, pid).contract is None


@pytest.mark.parametrize("path", [
    "",
    "../orbit_metrics.py",
    "a/../../b.py",
    "/etc/orbit_metrics.py",
    "C:\\orbit_metrics.py",
    "~/.orbit/orbit_metrics.py",
    "orbit_metrics.sh",
    "orbit_metrics.py/",
    "a//b.py",
])
def test_normalize_contract_write_rejects_invalid_paths(path):
    with pytest.raises(ValueError):
        contract.normalize_contract_write(path, "x")


def test_normalize_contract_write_accepts_whitelist_and_rejects_oversize():
    rel, data = contract.normalize_contract_write("sub\\TRAINING_CONTRACT.md", "内容")
    assert rel == "sub/TRAINING_CONTRACT.md"
    assert data == "内容".encode("utf-8")
    rel, _ = contract.normalize_contract_write("orbit_eval.py", "")
    assert rel == "orbit_eval.py"
    with pytest.raises(ValueError):
        contract.normalize_contract_write("orbit_metrics.py", "x" * (contract.WRITE_MAX_BYTES + 1))


def test_write_contract_file_uses_reference_dir(client, h_admin1, app, monkeypatch, settings):
    env = _create_env(client, h_admin1)
    written: list = []
    _install_remote(monkeypatch, {"/data/ref-project": {}}, written)
    with app.state.session_factory() as db:
        env_row = db.get(TrainingEnv, env["id"])
        result = contract.write_contract_file(env_row, settings, "orbit_metrics.py", "print('{}')\n")
    assert result["ok"] is True
    assert result["remote_path"] == "/data/ref-project/orbit_metrics.py"
    assert written == [("/data/ref-project/orbit_metrics.py", b"print('{}')\n")]


def test_draft_contract_tools_require_env(client, h_admin1, app, monkeypatch, settings):
    r = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"})
    assert r.status_code == 200, r.text
    draft_id = r.json()["id"]
    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, draft_id)
        ok, summary, payload = agent_svc._draft_contract_validate_result(db, draft, settings)
        assert ok is False
        assert "未绑定训练环境" in payload["error"]
        assert payload["checks"][0]["ok"] is False
        assert "未通过" in summary
        ok, summary, payload = agent_svc._draft_contract_write_result(
            db, draft, settings, {"path": "orbit_metrics.py", "content": "x"}
        )
        assert ok is False
        assert "未绑定训练环境" in payload["error"]

    env = _create_env(client, h_admin1)
    r = client.put(f"/api/v1/projects/chat-drafts/{draft_id}/training-env", headers=h_admin1, json={"env_id": env["id"]})
    assert r.status_code == 200, r.text
    _install_remote(monkeypatch, GOOD_TREE)
    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, draft_id)
        ok, summary, payload = agent_svc._draft_contract_validate_result(db, draft, settings)
    assert ok is True and payload["ok"] is True
    assert "通过" in summary


def test_draft_contract_tools_schema_and_stream(client, h_admin1, app, monkeypatch):
    names = {t["function"]["name"] for t in agent_svc.DRAFT_TOOLS}
    assert {"validate_training_contract", "write_training_contract_file"} <= names
    assert "training_contract" in agent_svc.DRAFT_TOOL_RULE or "训练契约" in agent_svc.DRAFT_TOOL_RULE

    env = _create_env(client, h_admin1)
    r = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"})
    draft_id = r.json()["id"]
    client.put(f"/api/v1/projects/chat-drafts/{draft_id}/training-env", headers=h_admin1, json={"env_id": env["id"]})
    _install_remote(monkeypatch, GOOD_TREE)

    configure_agent(client, h_admin1)

    def handler(request):
        body = json.loads(request.content)
        has_tool = any(m.get("role") == "tool" for m in body["messages"])
        if has_tool:
            chunks = _sse_text("训练契约已通过。")
        else:
            chunks = _sse_tool("validate_training_contract", {"purpose": "校验训练契约"})
        return _sse_response(*chunks)

    app.state.llm_transport = httpx.MockTransport(handler)
    app.state.settings.llm_agents_enabled = True
    try:
        r = client.post(
            f"/api/v1/projects/chat-drafts/{draft_id}/messages/stream",
            headers=h_admin1,
            json={"text": "检查训练契约"},
        )
    finally:
        app.state.llm_transport = None
        app.state.settings.llm_agents_enabled = False
    assert r.status_code == 200, r.text
    events = _parse_sse(r.text)
    results = [e for e in events if e.get("type") == "tool_result" and e.get("name") == "validate_training_contract"]
    assert results and results[0]["ok"] is True
    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, draft_id)
        tool_msgs = [m for m in draft.messages if m.get("role") == "tool" and m.get("name") == "validate_training_contract"]
    assert tool_msgs
    raw = tool_msgs[0]["content"]
    assert json.loads(raw[raw.index("{"):])["ok"] is True


# ---------------------------------------------------------------- 流式测试辅助
def _sse_response(*chunks: dict, model: str = "orbit-demo") -> httpx.Response:
    body = "".join("data: " + json.dumps(c, ensure_ascii=False) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode("utf-8"), headers={"content-type": "text/event-stream"})


def _sse_text(text: str, model: str = "orbit-demo") -> list[dict]:
    return [{
        "id": "s", "object": "chat.completion.chunk", "model": model,
        "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}],
    }]


def _sse_tool(name: str, args: dict, call_id: str = "call_1", model: str = "orbit-demo") -> list[dict]:
    raw = json.dumps(args, ensure_ascii=False)
    return [{
        "id": "s", "object": "chat.completion.chunk", "model": model,
        "choices": [{
            "index": 0,
            "delta": {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {"name": name, "arguments": raw}}]},
            "finish_reason": "tool_calls",
        }],
    }]


def _parse_sse(text: str) -> list[dict]:
    events = []
    for block in text.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                raw = line[5:].strip()
                if raw and raw != "[DONE]":
                    events.append(json.loads(raw))
    return events
