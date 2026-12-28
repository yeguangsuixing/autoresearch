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
from tests.conftest import configure_agent, confirm_project, create_project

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


def _install_remote(monkeypatch, trees: dict[str, dict[str, str]], written: list | None = None, run_result=None):
    """按参考工程目录树模拟远端 stat / listdir / read_file / write_file / run。"""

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

    def fake_run(target, command, *, timeout=20.0, max_output=200_000, stdin_text=None):
        if callable(run_result):
            return run_result(command, timeout)
        if run_result is not None:
            return run_result
        return remote_ssh.RemoteResult(0, '{"name": "准确率 %", "value": 0.9, "epoch": 1, "total_epochs": 10}\n', "")

    monkeypatch.setattr(remote_ssh, "stat", fake_stat)
    monkeypatch.setattr(remote_ssh, "listdir", fake_listdir)
    monkeypatch.setattr(remote_ssh, "read_file", fake_read_file)
    monkeypatch.setattr(remote_ssh, "write_file", fake_write_file)
    monkeypatch.setattr(remote_ssh, "run", fake_run)


def _checks(body: dict) -> dict[str, dict]:
    return {c["name"]: c for c in body["checks"]}


GOOD_METRICS_SCRIPT = (
    "import json\n"
    "with open('train.log') as f:\n"
    "    lines = f.readlines()\n"
    "print(json.dumps({'name': '准确率 %', 'value': 0.9, 'epoch': 1, 'total_epochs': 10}))\n"
)

GOOD_TREE = {
    "/data/ref-project": {
        "orbit_metrics.py": GOOD_METRICS_SCRIPT,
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
    assert "进度字段可用" in checks["orbit_metrics"]["detail"] and "epoch=1/10" in checks["orbit_metrics"]["detail"]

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
        assert draft.contract is not None and draft.contract["ok"] is True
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


# ---------------------------------------------------------------- 草稿训练契约
def _contract_payload(ok: bool = True, *, error: str = "", checked_at: str = "2026-12-24 12:00:00") -> dict:
    return {
        "ok": ok,
        "checked_at": checked_at,
        "env_id": 1,
        "env_name": "契约训练机",
        "test_env_id": None,
        "test_env_name": "",
        "checks": [{"name": "orbit_metrics", "label": "orbit_metrics.py", "ok": ok, "detail": "已找到" if ok else "缺少文件"}],
        "error": error,
    }


def _fake_validate(ok: bool = True, *, checked_at: str = "2026-12-24 12:00:00"):
    def fake(*, env, test_env=None, settings=None, metric_names=None):
        payload = _contract_payload(ok, checked_at=checked_at)
        payload["env_id"] = env.id if env is not None else None
        payload["env_name"] = env.name if env is not None else ""
        payload["test_env_id"] = test_env.id if test_env is not None else None
        payload["test_env_name"] = test_env.name if test_env is not None else ""
        if not ok:
            payload["error"] = "缺少文件：/data/ref-project/orbit_metrics.py"
        return payload

    return fake


def test_draft_contract_validate_endpoint_persists_and_dto(client, h_admin1, app, monkeypatch):
    env = _create_env(client, h_admin1)
    r = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"})
    draft_id = r.json()["id"]
    client.put(f"/api/v1/projects/chat-drafts/{draft_id}/training-env", headers=h_admin1, json={"env_id": env["id"]})

    monkeypatch.setattr(contract, "validate_contract", _fake_validate(True))
    r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/contract/validate", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["checked_at"] == "2026-12-24 12:00:00"
    assert body["checks"][0]["label"] == "orbit_metrics.py"
    with app.state.session_factory() as db:
        saved = db.get(ConversationDraft, draft_id)
        assert saved.contract["ok"] is True
    r = client.get(f"/api/v1/projects/chat-drafts/{draft_id}", headers=h_admin1)
    assert r.json()["contract"]["ok"] is True

    monkeypatch.setattr(contract, "validate_contract", _fake_validate(False))
    r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/contract/validate", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False and "orbit_metrics.py" in body["error"]
    with app.state.session_factory() as db:
        assert db.get(ConversationDraft, draft_id).contract["ok"] is False


def test_draft_contract_validate_without_training_env(client, h_admin1, app):
    r = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"})
    draft_id = r.json()["id"]
    r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/contract/validate", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False
    assert "未绑定训练环境" in body["error"]
    with app.state.session_factory() as db:
        assert db.get(ConversationDraft, draft_id).contract["ok"] is False


def test_draft_contract_validate_permissions(client, h_admin1, h_admin2, app):
    r = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"})
    draft_id = r.json()["id"]
    r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/contract/validate", headers=h_admin2)
    assert r.status_code == 404
    with app.state.session_factory() as db:
        assert db.get(ConversationDraft, draft_id).contract is None


def test_draft_env_change_clears_contract(client, h_admin1, app, monkeypatch):
    env1 = _create_env(client, h_admin1)
    env2 = _create_env(client, h_admin1, name="第二台训练机")
    test_env = _create_env(client, h_admin1, TEST_ENV_PAYLOAD)
    r = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"})
    draft_id = r.json()["id"]
    client.put(f"/api/v1/projects/chat-drafts/{draft_id}/training-env", headers=h_admin1, json={"env_id": env1["id"]})
    monkeypatch.setattr(contract, "validate_contract", _fake_validate(True))
    r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/contract/validate", headers=h_admin1)
    assert r.json()["ok"] is True

    r = client.put(f"/api/v1/projects/chat-drafts/{draft_id}/training-env", headers=h_admin1, json={"env_id": env2["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["contract"] is None
    with app.state.session_factory() as db:
        assert db.get(ConversationDraft, draft_id).contract is None

    r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/contract/validate", headers=h_admin1)
    assert r.json()["ok"] is True
    r = client.put(f"/api/v1/projects/chat-drafts/{draft_id}/test-env", headers=h_admin1, json={"env_id": test_env["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["contract"] is None
    with app.state.session_factory() as db:
        assert db.get(ConversationDraft, draft_id).contract is None


def test_confirm_new_draft_copies_contract(client, h_admin1, app):
    from sqlalchemy import select

    from app.models import User
    from app.services import projects as proj_svc

    with app.state.session_factory() as db:
        user = db.scalars(select(User).where(User.email == "admin1@test.local")).one()
        d = proj_svc.create_draft(db, user, "new")
        d.values = ["契约项目", "CNN 图像分类", "CPU · Python 3.11", "自动生成，训练/验证/测试 8:1:1", "准确率、F1、延迟", "仅调整训练代码"]
        d.rows = [["主训练集", "图形", "/data/train", 3, 0, ""]]
        d.tests = [["基准测试集", "/data/test"]]
        d.index = 6
        d.contract = _contract_payload(True)
        db.commit()
        result = proj_svc.confirm_draft(db, user, d.id)
        project = db.get(Project, result["id"])
        assert project.contract["ok"] is True
        assert project.contract["checked_at"] == "2026-12-24 12:00:00"


def test_confirm_modify_writes_new_contract_or_clears_stale(client, h_admin1, app, monkeypatch):
    project = create_project(client, h_admin1)
    pid = project["id"]
    env = _create_env(client, h_admin1)
    with app.state.session_factory() as db:
        db.get(Project, pid).contract = _contract_payload(True, checked_at="2026-01-01 00:00:00")
        db.commit()

    r = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1)
    md = r.json()
    client.put(f"/api/v1/projects/chat-drafts/{md['id']}/training-env", headers=h_admin1, json={"env_id": env["id"]})
    monkeypatch.setattr(contract, "validate_contract", _fake_validate(True, checked_at="2026-12-24 13:00:00"))
    monkeypatch.setattr(remote_ssh, "run", lambda *a, **k: remote_ssh.RemoteResult(0, "", ""))
    r = client.post(f"/api/v1/projects/chat-drafts/{md['id']}/contract/validate", headers=h_admin1)
    assert r.json()["ok"] is True
    confirm_project(client, h_admin1, md["id"])
    with app.state.session_factory() as db:
        assert db.get(Project, pid).contract["checked_at"] == "2026-12-24 13:00:00"

    env2 = _create_env(client, h_admin1, name="清空契约训练机")
    r = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1)
    md2 = r.json()
    r = client.put(f"/api/v1/projects/chat-drafts/{md2['id']}/training-env", headers=h_admin1, json={"env_id": env2["id"]})
    # 换环境后不再回退展示项目旧契约，草稿自身也已清空
    assert r.json()["contract"] is None
    with app.state.session_factory() as db:
        assert db.get(ConversationDraft, md2["id"]).contract is None
    confirm_project(client, h_admin1, md2["id"])
    with app.state.session_factory() as db:
        assert db.get(Project, pid).contract is None

def test_validate_contract_accepts_step_checkpoint_entry(client, h_admin1, app, monkeypatch):
    """step 型训练工程：保存 step-XXXXXX.pt 并写 checkpoints.jsonl 也能通过训练契约。"""
    env = _create_env(client, h_admin1, payload=dict(ENV_PAYLOAD, name="step 契约训练机"))
    project = create_project(client, h_admin1, name="step 契约项目")
    pid = project["id"]
    _bind(client, h_admin1, pid, env["id"])
    step_train = (
        "import json, torch\n"
        "for step in range(0, 1000, 100):\n"
        "    torch.save({'step': step}, f'step-{step:06d}.pt')\n"
        "    with open('checkpoints.jsonl', 'a') as f:\n"
        "        f.write(json.dumps({'file': f'step-{step:06d}.pt', 'step': step, 'loss': 0.1}) + '\\n')\n"
    )
    tree = {
        "/data/ref-project": {
            **GOOD_TREE["/data/ref-project"],
            "train.py": step_train,
        }
    }
    _install_remote(monkeypatch, tree)
    r = client.post(f"/api/v1/projects/{pid}/contract/validate", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True, body
    checks = _checks(body)
    assert checks["train_entry"]["ok"] is True
    assert "train.py" in checks["train_entry"]["detail"]


def _validate_orbit_metrics(client, headers, monkeypatch, script, run_result, *, env_overrides=None):
    env = _create_env(client, headers, payload=dict(ENV_PAYLOAD, **(env_overrides or {})))
    project = create_project(client, headers, name="orbit_metrics 校验项目")
    pid = project["id"]
    _bind(client, headers, pid, env["id"])
    tree = {
        "/data/ref-project": {
            "orbit_metrics.py": script,
            "orbit_eval.py": GOOD_TREE["/data/ref-project"]["orbit_eval.py"],
            "train.py": GOOD_TRAIN,
        }
    }
    _install_remote(monkeypatch, tree, run_result=run_result)
    r = client.post(f"/api/v1/projects/{pid}/contract/validate", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_orbit_metrics_execution_nonzero_exit_fails(client, h_admin1, monkeypatch):
    body = _validate_orbit_metrics(
        client, h_admin1, monkeypatch, GOOD_METRICS_SCRIPT,
        remote_ssh.RemoteResult(2, "", "Traceback: boom"),
    )
    assert body["ok"] is False
    check = _checks(body)["orbit_metrics"]
    assert check["ok"] is False
    assert "退出码 2" in check["detail"] and "boom" in check["detail"]


def test_orbit_metrics_invalid_json_line_fails(client, h_admin1, monkeypatch):
    body = _validate_orbit_metrics(
        client, h_admin1, monkeypatch, GOOD_METRICS_SCRIPT,
        remote_ssh.RemoteResult(0, "not json line\n", ""),
    )
    check = _checks(body)["orbit_metrics"]
    assert check["ok"] is False
    assert "第 1 行" in check["detail"] and "合法 JSON" in check["detail"]


def test_orbit_metrics_missing_progress_fields_fails(client, h_admin1, monkeypatch):
    body = _validate_orbit_metrics(
        client, h_admin1, monkeypatch, GOOD_METRICS_SCRIPT,
        remote_ssh.RemoteResult(0, '{"name": "准确率 %", "value": 0.9}\n', ""),
    )
    check = _checks(body)["orbit_metrics"]
    assert check["ok"] is False
    assert "进度" in check["detail"] and "total_epochs" in check["detail"]


def test_orbit_metrics_metric_name_mismatch_fails(client, h_admin1, monkeypatch):
    body = _validate_orbit_metrics(
        client, h_admin1, monkeypatch, GOOD_METRICS_SCRIPT,
        remote_ssh.RemoteResult(0, '{"name": "acc", "value": 0.9, "epoch": 1, "total_epochs": 10}\n', ""),
    )
    check = _checks(body)["orbit_metrics"]
    assert check["ok"] is False
    assert "指标名不在项目指标集合内" in check["detail"] and "acc" in check["detail"]


def test_orbit_metrics_step_progress_and_activate_command(client, h_admin1, monkeypatch):
    commands: list[tuple[str, float]] = []

    def run_result(command, timeout):
        commands.append((command, timeout))
        return remote_ssh.RemoteResult(
            0, '{"name": "准确率 %", "value": 0.92, "step": 500, "total_steps": 5000}\n', "",
        )

    body = _validate_orbit_metrics(
        client, h_admin1, monkeypatch, GOOD_METRICS_SCRIPT, run_result,
        env_overrides={"activate_cmd": "source /opt/venv/bin/activate"},
    )
    check = _checks(body)["orbit_metrics"]
    assert body["ok"] is True, body
    assert check["ok"] is True and "step=500/5000" in check["detail"]
    assert commands and commands[0][0] == (
        "cd /data/ref-project && source /opt/venv/bin/activate && python orbit_metrics.py"
    )
    assert commands[0][1] == contract.METRICS_EXEC_TIMEOUT_SECONDS


def test_orbit_metrics_empty_output_checks_static_progress_fields(client, h_admin1, monkeypatch):
    bad_script = "print('no progress here')\n"
    body = _validate_orbit_metrics(
        client, h_admin1, monkeypatch, bad_script, remote_ssh.RemoteResult(0, "", ""),
    )
    check = _checks(body)["orbit_metrics"]
    assert body["ok"] is False
    assert check["ok"] is False
    assert "当前输出为空" in check["detail"] and "total_epochs" in check["detail"]

    body = _validate_orbit_metrics(
        client, h_admin1, monkeypatch, GOOD_METRICS_SCRIPT, remote_ssh.RemoteResult(0, "", ""),
    )
    check = _checks(body)["orbit_metrics"]
    assert body["ok"] is True, body
    assert check["ok"] is True
    assert "当前输出为空" in check["detail"] and "静态确认" in check["detail"]


def test_orbit_metrics_final_only_script_fails_when_output_empty(client, h_admin1, monkeypatch):
    final_only = (
        "import json\n"
        "metrics = json.load(open('best.pt.metrics.json'))\n"
        "print(json.dumps({'name': '准确率 %', 'value': metrics['acc'], 'epoch': 10, 'total_epochs': 10}))\n"
    )
    body = _validate_orbit_metrics(
        client, h_admin1, monkeypatch, final_only, remote_ssh.RemoteResult(0, "", ""),
    )
    check = _checks(body)["orbit_metrics"]
    assert check["ok"] is False
    assert "当前输出为空" in check["detail"] and "最终评估结果" in check["detail"]


def test_validate_contract_without_training_env_does_not_execute(client, h_admin1, app, monkeypatch):
    def fail_run(*args, **kwargs):
        raise AssertionError("未绑定训练环境时不应执行远端命令")

    monkeypatch.setattr(remote_ssh, "run", fail_run)
    project = create_project(client, h_admin1, name="未绑定环境不执行项目")
    r = client.post(f"/api/v1/projects/{project['id']}/contract/validate", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is False
    assert "未绑定训练环境" in _checks(r.json())["training_env"]["detail"]
