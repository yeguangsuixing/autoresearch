"""旧项目训练契约修复闭环：让 Agent 自动修复契约（modify 草稿初始指令）+ 仅契约变化的提交写回。

远端访问全部 monkeypatch remote_ssh.run/read_file/stat/listdir/write_file，不依赖真实训练机。
"""

from __future__ import annotations

import json

import httpx
import sqlalchemy as sa

from app.models import AuditLog, ConversationDraft, Project
from app.services import contract, remote_ssh
from app.services import projects as proj_svc
from tests.conftest import configure_agent, confirm_project, create_project
from tests.test_project_contract import (
    ENV_PAYLOAD,
    GOOD_TREE,
    _contract_payload,
    _create_env,
    _fake_validate,
    _install_remote,
    _sse_response,
    _sse_text,
    _sse_tool,
)

LEGACY_OK = {
    "ok": True,
    "checked_at": "2026-03-01 08:00:00",
    "env_id": None,
    "env_name": "",
    "test_env_id": None,
    "test_env_name": "",
    "checks": [
        {"name": "orbit_metrics", "label": "orbit_metrics.py", "ok": True, "detail": "静态检查通过"},
        {"name": "orbit_eval", "label": "orbit_eval.py", "ok": True, "detail": "已找到"},
        {"name": "train_entry", "label": "训练入口（逐 epoch checkpoint）", "ok": True, "detail": "已找到"},
    ],
    "error": "",
}


def _project_with_contract(client, headers, app, env_id, body_contract, **kwargs):
    project = create_project(client, headers, name="旧契约修复项目", **kwargs)
    r = client.put(f"/api/v1/projects/{project['id']}/training-env", headers=headers, json={"env_id": env_id})
    assert r.status_code == 200, r.text
    with app.state.session_factory() as db:
        p = db.get(Project, project["id"])
        merged = dict(body_contract)
        if merged.get("env_id") is None:
            merged["env_id"] = env_id
        p.contract = merged
        db.commit()
    return project


def test_validate_result_records_rule_version_and_instruction_lists_failures():
    text = contract.contract_fix_instruction({
        "ok": False,
        "checked_at": "2026-12-24 12:00:00",
        "checks": [
            {"name": "orbit_metrics", "label": "orbit_metrics.py", "ok": False, "detail": "退出码 2：Traceback"},
            {"name": "orbit_eval", "label": "orbit_eval.py", "ok": True, "detail": "已找到"},
        ],
        "error": "",
    })
    assert "契约修复" in text and "orbit_metrics.py" in text and "退出码 2：Traceback" in text
    failed_section = text.split("当前契约校验未通过项：", 1)[1]
    assert "orbit_metrics.py" in failed_section and "orbit_eval.py" not in failed_section  # 通过项不列出
    assert "validate_training_contract" in text and "write_training_contract_file" in text
    assert "不要改动训练入口" in text or "不要改动训练入口脚本的训练逻辑" in text
    # 旧版规则通过：提示按最新规则重新校验
    legacy_text = contract.contract_fix_instruction(LEGACY_OK)
    assert "旧版规则" in legacy_text and "validate_training_contract" in legacy_text
    latest_text = contract.contract_fix_instruction({**_contract_payload(True), "version": contract.CONTRACT_VERSION})
    assert "复核" in latest_text
    # 校验结果带规则版本号；旧契约无版本字段不被门禁阻塞（放行语义不变）
    assert contract.CONTRACT_VERSION == 2
    bare = contract.validate_contract(env=None, settings=None)
    assert bare["version"] == contract.CONTRACT_VERSION and bare["ok"] is False

    class _P:
        env_id = 1
        test_env_id = None
        contract = LEGACY_OK
    assert contract.project_contract_blocker(_P()) == ""


def test_auto_fix_creates_modify_draft_with_failed_details_and_owner_only(client, h_admin1, h_member1, app, monkeypatch):
    env = _create_env(client, h_admin1)
    failed = {
        **_contract_payload(False, error=""),
        "version": 2,
        "checks": [
            {"name": "orbit_metrics", "label": "orbit_metrics.py", "ok": False, "detail": "orbit_metrics.py 缺少训练期进度字段"},
            {"name": "orbit_eval", "label": "orbit_eval.py", "ok": True, "detail": "已找到"},
        ],
    }
    project = _project_with_contract(client, h_admin1, app, env["id"], failed)
    pid = project["id"]
    # 非属主一律拒绝且不创建草稿：未共享 404（对非属主隐藏）；共享为只读后 403
    assert client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_member1, json={"auto_fix_contract": True}).status_code == 404
    r = client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})
    assert r.status_code == 200
    assert client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_member1, json={"auto_fix_contract": True}).status_code == 403
    with app.state.session_factory() as db:
        assert db.scalars(sa.select(ConversationDraft).where(
            ConversationDraft.project_id == pid, ConversationDraft.kind == "modify"
        )).all() == []

    r = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1, json={"auto_fix_contract": True})
    assert r.status_code == 200, r.text
    dto = r.json()
    assert dto["kind"] == "modify" and dto["contract_fix"] is True and dto["contract_fix_pending"] is True
    prompt = dto["contract_fix_prompt"]
    assert "契约修复" in prompt and "orbit_metrics.py" in prompt
    assert "orbit_metrics.py 缺少训练期进度字段" in prompt
    assert "validate_training_contract" in prompt and "write_training_contract_file" in prompt
    user_msgs = [m for m in dto["messages"] if m["role"] == "user" and m["content"] == prompt]
    assert len(user_msgs) == 1 and dto["messages"][-1]["content"] == prompt
    # 仅契约校验结果变化前：changed 为 false（草稿尚未重新校验）
    assert dto["contract"]["ok"] is False
    with app.state.session_factory() as db:
        row = db.get(ConversationDraft, dto["id"])
        assert row.contract_fix_prompt == prompt
        assert row.contract_fix_upto == len(row.messages) - 1
        assert db.scalars(sa.select(AuditLog).where(AuditLog.action == "project.contract.fix")).first() is not None

    # 重复点击：复用同一草稿，尚未消费时不重复追加指令
    again = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1, json={"auto_fix_contract": True}).json()
    assert again["id"] == dto["id"]
    assert sum(1 for m in again["messages"] if m["role"] == "user" and m["content"] == prompt) == 1


def test_auto_fix_message_for_legacy_contract_and_plain_message(client, h_admin1, app):
    env = _create_env(client, h_admin1)
    project = _project_with_contract(client, h_admin1, app, env["id"], LEGACY_OK)
    pid = project["id"]
    r = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1, json={"auto_fix_contract": True})
    dto = r.json()
    assert "旧版规则" in dto["contract_fix_prompt"]
    # 草稿里还没有重新校验：项目旧契约（按旧版规则通过）只读回退展示，changed 不算契约变化
    assert dto["contract"]["checked_at"] == LEGACY_OK["checked_at"]
    assert dto["changed"] is False
    # 复用已存在且指令已待消费的草稿：不重复追加
    again = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1, json={"auto_fix_contract": True}).json()
    assert again["id"] == dto["id"]

    # 通用初始 message（非契约修复）：预置用户消息并待发起，不标记契约修复
    project2 = create_project(client, h_admin1, name="通用初始消息项目")
    r2 = client.post(f"/api/v1/projects/{project2['id']}/modify-drafts", headers=h_admin1, json={"message": "请把环境说明改成 CPU 8 核"})
    assert r2.status_code == 200, r2.text
    dto2 = r2.json()
    assert dto2["contract_fix"] is False and dto2["contract_fix_pending"] is True
    assert dto2["messages"][-1] == {"role": "user", "content": "请把环境说明改成 CPU 8 核", "created_at": dto2["messages"][-1]["created_at"]}


def test_contract_validate_auto_executes_pending_fix_instruction_once(client, h_admin1, app, monkeypatch):
    env = _create_env(client, h_admin1)
    project = _project_with_contract(client, h_admin1, app, env["id"], _contract_payload(False))
    pid = project["id"]
    monkeypatch.setattr(contract, "validate_contract", _fake_validate(True, checked_at="2026-12-28 10:00:00"))
    configure_agent(client, h_admin1)
    calls: list[list[dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body["messages"])
        has_tool = any(m.get("role") == "tool" for m in body["messages"])
        if has_tool:
            return _sse_response(*_sse_text("训练契约已通过。"))
        return _sse_response(*_sse_tool("validate_training_contract", {"purpose": "校验训练契约"}, call_id="vc1"))

    app.state.llm_transport = httpx.MockTransport(handler)
    app.state.settings.llm_agents_enabled = True
    try:
        dto = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1, json={"auto_fix_contract": True}).json()
        did = dto["id"]
        prompt = dto["contract_fix_prompt"]
        count_before = len(dto["messages"])
        # 后台对话流：契约修复草稿允许空正文触发（指令已预置在 draft.messages）
        r = client.post(f"/api/v1/projects/chat-drafts/{did}/messages/stream", headers=h_admin1, json={})
        assert r.status_code == 200, r.text
        events = [json.loads(line[5:].strip()) for block in r.text.split("\n\n") for line in block.splitlines() if line.startswith("data:") and line[5:].strip() not in ("", "[DONE]")]
        assert any(e.get("type") == "tool_result" and e.get("name") == "validate_training_contract" for e in events)
        done = [e for e in events if e.get("type") == "done"]
        assert done and done[-1]["draft"]["contract_fix_pending"] is False
        assert calls and prompt in calls[0][-1]["content"]  # 模型看到的最后一条消息即契约修复指令
        with app.state.session_factory() as db:
            row = db.get(ConversationDraft, did)
            # 预置指令只作为一条用户消息，不重复追加
            assert sum(1 for m in row.messages if m.get("role") == "user" and m.get("content") == prompt) == 1
            assert len(row.messages) > count_before
            assert row.contract_fix_upto is None  # 已消费
            assert row.contract and row.contract["ok"] is True, row.contract
        # 后续再空正文触发：422（指令只消费一次，不再自动触发）
        r2 = client.post(f"/api/v1/projects/chat-drafts/{did}/messages/stream", headers=h_admin1, json={})
        assert r2.status_code == 422
        # 确认修改写回通过后的契约（模拟校验结果无 version → 视为旧版规则通过）
        confirm_project(client, h_admin1, did)
        again = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1, json={"auto_fix_contract": True}).json()
        # 新草稿（旧草稿已 confirmed）：按项目已通过但无版本号的契约提示按最新规则重新校验
        assert again["id"] != did and again["contract_fix_pending"] is True
        assert "旧版规则" in again["contract_fix_prompt"]
        assert sum(1 for m in again["messages"] if m.get("role") == "user" and m.get("content") == again["contract_fix_prompt"]) == 1
    finally:
        app.state.llm_transport = None
        app.state.settings.llm_agents_enabled = False


def test_modify_draft_changed_includes_contract_and_confirm_writes_back(client, h_admin1, app, monkeypatch):
    env = _create_env(client, h_admin1)
    same_failed = {
        **_contract_payload(False, checked_at="2026-01-01 00:00:00"),
        "error": "缺少文件：/data/ref-project/orbit_metrics.py",
        "env_id": env["id"],
        "env_name": env["name"],
    }
    project = _project_with_contract(client, h_admin1, app, env["id"], same_failed)
    pid = project["id"]
    md = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1).json()
    did = md["id"]
    # 未做任何修改（包括未重新校验）：changed=false，提交 409
    assert md["changed"] is False
    # 仅契约校验结果不变（同一失败结果，仅 checked_at 不同）：仍不算变化
    monkeypatch.setattr(contract, "validate_contract", _fake_validate(False, checked_at="2026-12-28 10:00:00"))
    r = client.post(f"/api/v1/projects/chat-drafts/{did}/contract/validate", headers=h_admin1)
    assert r.status_code == 200 and r.json()["ok"] is False
    assert r.json()["env_id"] == env["id"]
    dto = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    assert dto["changed"] is False
    other = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1)
    assert other.status_code == 200 and other.json()["id"] == did

    # 契约变为通过（Agent 修复脚本后）：仅契约变化 → changed=true，可提交并写回 project.contract
    monkeypatch.setattr(contract, "validate_contract", _fake_validate(True, checked_at="2026-12-28 11:00:00"))
    r = client.post(f"/api/v1/projects/chat-drafts/{did}/contract/validate", headers=h_admin1)
    assert r.json()["ok"] is True
    dto = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
    assert dto["changed"] is True
    result = confirm_project(client, h_admin1, did)
    assert result["contract"]["ok"] is True and result["contract"]["checked_at"] == "2026-12-28 11:00:00"
    with app.state.session_factory() as db:
        p = db.get(Project, pid)
        assert p.contract["ok"] is True and p.contract["checked_at"] == "2026-12-28 11:00:00"
        log = db.scalars(sa.select(AuditLog).where(AuditLog.action == "project.modify").order_by(AuditLog.id.desc())).first()
        assert log.detail.get("contract_ok") is True and log.detail.get("contract_checked_at") == "2026-12-28 11:00:00"


def test_modify_submit_with_failed_contract_allowed_and_keeps_failed_state(client, h_admin1, app, monkeypatch):
    env = _create_env(client, h_admin1)
    legacy = {**LEGACY_OK, "env_id": env["id"]}
    project = _project_with_contract(client, h_admin1, app, env["id"], legacy)
    pid = project["id"]
    md = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1).json()
    assert md["changed"] is False
    # 重新校验失败（旧契约按新规则不通过）：changed=true（旧通过→新未通过），允许提交并保留未通过状态
    monkeypatch.setattr(contract, "validate_contract", _fake_validate(False, checked_at="2026-12-28 12:00:00"))
    client.post(f"/api/v1/projects/chat-drafts/{md['id']}/contract/validate", headers=h_admin1)
    assert client.get(f"/api/v1/projects/chat-drafts/{md['id']}", headers=h_admin1).json()["changed"] is True
    result = confirm_project(client, h_admin1, md["id"])
    assert result["contract"]["ok"] is False and result["contract"]["checked_at"] == "2026-12-28 12:00:00"
    with app.state.session_factory() as db:
        p = db.get(Project, pid)
        assert p.contract["ok"] is False and contract.project_contract_blocker(p) != ""


def test_confirm_modify_contract_for_old_env_after_env_change_is_cleared(client, h_admin1, app, monkeypatch):
    env_a = _create_env(client, h_admin1)
    env_b = _create_env(client, h_admin1, name="新契约训练机")
    project = _project_with_contract(client, h_admin1, app, env_a["id"], _contract_payload(False))
    pid = project["id"]
    md = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1).json()
    did = md["id"]
    # 草稿在 env_a 上校验通过
    monkeypatch.setattr(contract, "validate_contract", _fake_validate(True, checked_at="2026-12-28 13:00:00"))
    client.post(f"/api/v1/projects/chat-drafts/{did}/contract/validate", headers=h_admin1)
    # 随后换到 env_b 但没有重新校验：提交时不应把 env_a 的通过契约写到 env_b 项目上
    r = client.put(f"/api/v1/projects/chat-drafts/{did}/training-env", headers=h_admin1, json={"env_id": env_b["id"]})
    assert r.status_code == 200 and r.json()["contract"] is None
    confirm_project(client, h_admin1, did)
    with app.state.session_factory() as db:
        p = db.get(Project, pid)
        assert p.env_id == env_b["id"] and p.contract is None


def test_old_failed_contract_without_version_still_blocked_and_ok_passes(client, h_admin1, app):
    """门禁语义不变：无 version 的旧契约 ok=true 继续放行；失败契约继续拦截（不因缺少版本号改变判定）。"""
    env = _create_env(client, h_admin1)
    ok_project = _project_with_contract(client, h_admin1, app, env["id"], LEGACY_OK)
    bad_project = _project_with_contract(client, h_admin1, app, env["id"], _contract_payload(False))
    with app.state.session_factory() as db:
        assert contract.project_contract_blocker(db.get(Project, ok_project["id"])) == ""
        assert "未通过" in contract.project_contract_blocker(db.get(Project, bad_project["id"]))


def test_draft_dto_contract_changed_ignores_checked_at_only():
    d = ConversationDraft(kind="modify", project_id=1, messages=[], values=["a"] * 6, rows=[], tests=[])
    p = Project(id=1, env_id=1, contract={**_contract_payload(True), "checked_at": "a"})
    d.contract = {**_contract_payload(True), "checked_at": "b"}
    assert proj_svc._draft_contract_changed(None, d, p) is False
    d.contract = {**_contract_payload(False), "checked_at": "b"}
    assert proj_svc._draft_contract_changed(None, d, p) is True
    d.contract = None
    assert proj_svc._draft_contract_changed(None, d, p) is False


def test_stream_empty_body_requires_pending_instruction(client, h_admin1, app):
    """空正文只对「契约修复 / 初始指令待消费」的修改草稿放行；普通草稿仍 422。"""
    project = create_project(client, h_admin1, name="普通修改草稿")
    md = client.post(f"/api/v1/projects/{project['id']}/modify-drafts", headers=h_admin1, json={}).json()
    r = client.post(f"/api/v1/projects/chat-drafts/{md['id']}/messages/stream", headers=h_admin1, json={})
    assert r.status_code == 422
    r = client.post(f"/api/v1/projects/chat-drafts/{md['id']}/messages/stream", headers=h_admin1, json={"text": ""})
    assert r.status_code == 422


def test_edit_resend_allows_pending_initial_message_index(client, h_admin1, app):
    """预置的修复指令即使其后已有历史消息（from_history 在前、指令在末尾）也可被自动触发（edit-resend 预检放行）。"""
    project = create_project(client, h_admin1, name="初始指令下标")
    md = client.post(f"/api/v1/projects/{project['id']}/modify-drafts", headers=h_admin1, json={"message": "请把环境说明改成 CPU 8 核"}).json()
    msgs = md["messages"]
    assert md["contract_fix_pending"] is True
    assert msgs[-1]["role"] == "user" and msgs[-1]["content"] == "请把环境说明改成 CPU 8 核"
    with app.state.session_factory() as db:
        row = db.get(ConversationDraft, md["id"])
        assert proj_svc.contract_fix_pending(row) is True
        content, idx = proj_svc.take_pending_initial_message(row)
        assert content == "请把环境说明改成 CPU 8 核" and idx == len(msgs) - 1
        assert proj_svc.contract_fix_pending(row) is False
        assert proj_svc.take_pending_initial_message(row) is None


def test_auto_fix_prompt_includes_error_when_no_failed_labels():
    text = contract.contract_fix_instruction({"ok": False, "checks": [], "error": "远端连接失败：超时"})
    assert "校验错误：远端连接失败：超时" in text


def test_auto_fix_remote_write_then_validate_via_agent_tools(client, h_admin1, app, monkeypatch):
    """契约修复指令驱动 Agent：write_training_contract_file 写回参考工程 → validate_training_contract 通过。"""
    env = _create_env(client, h_admin1)
    failed = {
        **_contract_payload(False, error=""),
        "version": 2,
        "checks": [{"name": "orbit_metrics", "label": "orbit_metrics.py", "ok": False, "detail": "退出码 2"}],
    }
    project = _project_with_contract(client, h_admin1, app, env["id"], failed, metrics="准确率 %")
    pid = project["id"]
    written: list = []
    tree = {"/data/ref-project": {**GOOD_TREE["/data/ref-project"], "orbit_metrics.py": "print('bad')\n"}}
    _install_remote(monkeypatch, tree, written=written)
    configure_agent(client, h_admin1)
    fixed_script = GOOD_TREE["/data/ref-project"]["orbit_metrics.py"]
    steps = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        last = body["messages"][-1]
        steps["n"] += 1
        if last.get("role") == "tool" and last.get("tool_call_id") == "wf1":
            # 写入成功后同步模拟远端内容，供随后真实执行校验
            tree["/data/ref-project"]["orbit_metrics.py"] = fixed_script
            return _sse_response(*_sse_tool("validate_training_contract", {"purpose": "复验契约"}, call_id="vc2"))
        if last.get("role") == "tool" and last.get("tool_call_id") == "vc2":
            return _sse_response(*_sse_text("契约已修复并通过校验。"))
        if steps["n"] == 1:
            return _sse_response(*_sse_tool(
                "write_training_contract_file",
                {"purpose": "修复 orbit_metrics.py", "path": "orbit_metrics.py", "content": fixed_script},
                call_id="wf1",
            ))
        return _sse_response(*_sse_text("start"))

    app.state.llm_transport = httpx.MockTransport(handler)
    app.state.settings.llm_agents_enabled = True
    try:
        dto = client.post(f"/api/v1/projects/{pid}/modify-drafts", headers=h_admin1, json={"auto_fix_contract": True}).json()
        did = dto["id"]
        r = client.post(f"/api/v1/projects/chat-drafts/{did}/messages/stream", headers=h_admin1, json={})
        assert r.status_code == 200, r.text
        events = [json.loads(line[5:].strip()) for block in r.text.split("\n\n") for line in block.splitlines() if line.startswith("data:") and line[5:].strip() not in ("", "[DONE]")]
        results = [e for e in events if e.get("type") == "tool_result"]
        assert [e["name"] for e in results] == ["write_training_contract_file", "validate_training_contract"], events
        assert results[0]["ok"] is True and results[1]["ok"] is True
        assert written and written[0][0] == "/data/ref-project/orbit_metrics.py"
        dto_after = client.get(f"/api/v1/projects/chat-drafts/{did}", headers=h_admin1).json()
        assert dto_after["contract"]["ok"] is True
        assert dto_after["changed"] is True  # 仅契约变化即可提交
        confirm_project(client, h_admin1, did)
        with app.state.session_factory() as db:
            p = db.get(Project, pid)
            assert p.contract["ok"] is True and contract.project_contract_blocker(p) == ""
    finally:
        app.state.llm_transport = None
        app.state.settings.llm_agents_enabled = False
    _ = remote_ssh  # 远端访问均被 _install_remote 接管
    _ = ENV_PAYLOAD
