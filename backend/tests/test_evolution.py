"""自进化提案（RSI P1/P2/P3）：生成 / 回放 / 决策应用 / 补丁验证。"""

import json
import subprocess
from datetime import timedelta

import httpx
import pytest

from app.db.base import utcnow
from app.models import AgentConfig, ChatTurn, ChatTurnEvent, LLMRequestLog, QualityEvent, User
from app.services.self_improve import git_bin
from tests.conftest import configure_agent, create_goal, create_project


def _chat_body(content: str) -> dict:
    return {
        "id": "chatcmpl-evo",
        "object": "chat.completion",
        "model": "mock-model",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def _admin(app):
    with app.state.session_factory() as db:
        user = db.query(User).filter(User.email == "admin1@test.local").one()
        return user.id, user.firm_id


def _goal(client, headers, name="进化目标"):
    project = create_project(client, headers)
    return project, create_goal(client, headers, project["id"], name=name)


def _seed_signal(app, goal, *, edit=True, error=True):
    uid, fid = _admin(app)
    now = utcnow()
    with app.state.session_factory() as db:
        if edit:
            db.add(QualityEvent(firm_id=fid, user_id=uid, kind="edit_resend", goal_id=goal["id"],
                                project_id=goal["project_id"], target_type="coordinator_message", target_id=1))
        if error:
            db.add(ChatTurn(firm_id=fid, kind="coordinator", target_id=goal["id"], user_id=uid,
                            status="error", user_text="为什么实验失败了", error="工具调用超时",
                            created_at=now - timedelta(minutes=10)))
        db.commit()


# ---------- P1：提示词提案生成 ----------

def test_prompt_proposal_generate_heuristic_and_dedupe(client, h_admin1, app):
    _, goal = _goal(client, h_admin1)
    _seed_signal(app, goal)
    r = client.post("/api/v1/quality/proposals/generate?layer=prompt", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["created"] == 1
    item = data["items"][0]
    assert item["layer"] == "prompt"
    assert item["status"] == "draft"
    assert item["source"] == "heuristic"
    assert "编辑重发" in item["patch"]
    assert item["evidence"]["edit_resend_count"] == 1
    assert item["evidence"]["turn_error_count"] == 1
    r2 = client.post("/api/v1/quality/proposals/generate?layer=prompt", headers=h_admin1)
    assert r2.status_code == 200
    assert r2.json()["created"] == 0
    assert r2.json()["items"][0]["id"] == item["id"]
    ls = client.get("/api/v1/quality/proposals?layer=prompt", headers=h_admin1)
    assert ls.status_code == 200
    assert [p["id"] for p in ls.json()["items"]] == [item["id"]]


def test_prompt_proposal_requires_signal_and_admin(client, h_admin1, h_admin2, h_member1):
    assert client.post("/api/v1/quality/proposals/generate?layer=prompt", headers=h_admin2).status_code == 422
    assert client.post("/api/v1/quality/proposals/generate?layer=prompt", headers=h_member1).status_code == 403
    assert client.post("/api/v1/quality/proposals/generate?layer=code", headers=h_admin1).status_code == 422


def test_prompt_proposal_generate_uses_llm_when_configured(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=32000)
    _, goal = _goal(client, h_admin1)
    _seed_signal(app, goal)

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        assert payload["messages"][0]["role"] == "system"
        return httpx.Response(200, json=_chat_body(json.dumps({
            "title": "先确认指标口径再分析",
            "hypothesis": "用户常纠正指标指代",
            "patch": "回答涉及指标时，先确认指标名称与测试集。",
        }, ensure_ascii=False)))

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        r = client.post("/api/v1/quality/proposals/generate?layer=prompt", headers=h_admin1)
    finally:
        app.state.llm_transport = None
        app.state.settings.llm_agents_enabled = False
    assert r.status_code == 200, r.text
    item = r.json()["items"][0]
    assert item["source"] == "llm"
    assert item["title"] == "先确认指标口径再分析"
    assert "先确认指标名称" in item["patch"]


# ---------- P1：决策 / 应用 ----------

def test_prompt_proposal_decide_and_apply(client, h_admin1, app):
    _, goal = _goal(client, h_admin1)
    configure_agent(client, h_admin1, prompt="基础规则。")
    _seed_signal(app, goal)
    item = client.post("/api/v1/quality/proposals/generate?layer=prompt", headers=h_admin1).json()["items"][0]
    pid = item["id"]
    assert client.post(f"/api/v1/quality/proposals/{pid}/decide", headers=h_admin1,
                       json={"action": "bogus"}).status_code == 422
    acc = client.post(f"/api/v1/quality/proposals/{pid}/decide", headers=h_admin1, json={"action": "accept"})
    assert acc.status_code == 200 and acc.json()["status"] == "accepted"
    applied = client.post(f"/api/v1/quality/proposals/{pid}/apply", headers=h_admin1)
    assert applied.status_code == 200, applied.text
    assert applied.json()["status"] == "applied"
    again = client.post(f"/api/v1/quality/proposals/{pid}/apply", headers=h_admin1)
    assert again.status_code == 200 and again.json()["status"] == "applied"
    uid, _ = _admin(app)
    with app.state.session_factory() as db:
        cfg = db.query(AgentConfig).filter(AgentConfig.user_id == uid).one()
        assert "基础规则。" in cfg.system_prompt
        assert cfg.system_prompt.count(f"【自进化补充规则 #{pid}】") == 1
        assert item["patch"].strip()[:10] in cfg.system_prompt
    r = client.post(f"/api/v1/quality/proposals/{pid}/decide", headers=h_admin1, json={"action": "reject"})
    assert r.status_code == 409


def test_prompt_proposal_rejected_cannot_apply(client, h_admin1, app):
    _, goal = _goal(client, h_admin1)
    configure_agent(client, h_admin1, prompt="基础规则。")
    _seed_signal(app, goal)
    item = client.post("/api/v1/quality/proposals/generate?layer=prompt", headers=h_admin1).json()["items"][0]
    pid = item["id"]
    assert client.post(f"/api/v1/quality/proposals/{pid}/decide", headers=h_admin1,
                       json={"action": "reject"}).json()["status"] == "rejected"
    assert client.post(f"/api/v1/quality/proposals/{pid}/apply", headers=h_admin1).status_code == 409


def test_non_prompt_proposal_cannot_apply(client, h_admin1):
    r = client.post("/api/v1/quality/proposals", headers=h_admin1, json={
        "layer": "tool", "target": "x", "title": "工具建议", "hypothesis": "h", "patch": "p",
    })
    assert r.status_code == 201
    pid = r.json()["id"]
    assert client.post(f"/api/v1/quality/proposals/{pid}/apply", headers=h_admin1).status_code == 422


# ---------- P1：离线回放 ----------

def _seed_replay_sample(app, goal, *, system="你是协调者。", user_text="实验进展如何？"):
    uid, fid = _admin(app)
    with app.state.session_factory() as db:
        turn = ChatTurn(firm_id=fid, kind="coordinator", target_id=goal["id"], user_id=uid,
                        status="done", user_text=user_text)
        db.add(turn)
        db.flush()
        db.add(LLMRequestLog(
            firm_id=fid, scope_type="coordinator", scope_id=goal["id"], kind="chat",
            turn_id=turn.id, round_no=1, attempt_no=1, status="ok", model="mock-model",
            request_body={"model": "mock-model", "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user_text},
            ]},
            response_body={"choices": [{"message": {"role": "assistant", "content": "原始回答"}}]},
        ))
        db.commit()
        return turn.id


def test_replay_proposal_compares_candidate_with_baseline(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=32000)
    _, goal = _goal(client, h_admin1)
    _seed_replay_sample(app, goal)
    proposal = client.post("/api/v1/quality/proposals", headers=h_admin1, json={
        "layer": "prompt", "target": "agent_config.system_prompt",
        "title": "回放测试", "hypothesis": "补充规则",
        "patch": "【回放规则】回答前先确认指标。",
    }).json()
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        seen.append(payload)
        return httpx.Response(200, json=_chat_body("候选回答更长一些"))

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        r = client.post(f"/api/v1/quality/proposals/{proposal['id']}/replay", headers=h_admin1)
    finally:
        app.state.llm_transport = None
        app.state.settings.llm_agents_enabled = False
    assert r.status_code == 200, r.text
    ev = r.json()["eval"]
    assert ev["sample_count"] == 1
    assert ev["errors"] == 0
    assert ev["baseline"]["ok_rate"] == 100.0
    assert ev["candidate"]["ok_rate"] == 100.0
    assert ev["candidate"]["avg_chars"] == len("候选回答更长一些")
    assert ev["baseline"]["avg_chars"] == len("原始回答")
    assert ev["delta"]["avg_chars"] == len("候选回答更长一些") - len("原始回答")
    sent_system = seen[0]["messages"][0]["content"]
    assert "你是协调者。" in sent_system
    assert "【回放规则】回答前先确认指标。" in sent_system
    listed = client.get("/api/v1/quality/proposals", headers=h_admin1).json()["items"]
    row = next(p for p in listed if p["id"] == proposal["id"])
    assert row["eval"]["sample_count"] == 1


def test_replay_without_samples_returns_empty_eval(client, h_admin1, app):
    configure_agent(client, h_admin1, context_tokens=32000)
    proposal = client.post("/api/v1/quality/proposals", headers=h_admin1, json={
        "layer": "prompt", "title": "空样本", "patch": "规则",
    }).json()
    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(lambda req: httpx.Response(200, json=_chat_body("x")))
    try:
        r = client.post(f"/api/v1/quality/proposals/{proposal['id']}/replay", headers=h_admin1)
    finally:
        app.state.llm_transport = None
        app.state.settings.llm_agents_enabled = False
    assert r.status_code == 200, r.text
    assert r.json()["eval"]["sample_count"] == 0


def test_replay_requires_agent_enabled(client, h_admin1, app):
    proposal = client.post("/api/v1/quality/proposals", headers=h_admin1, json={
        "layer": "prompt", "title": "未启用", "patch": "规则",
    }).json()
    r = client.post(f"/api/v1/quality/proposals/{proposal['id']}/replay", headers=h_admin1)
    assert r.status_code == 409


# ---------- P2：工具/工作流候选 ----------

def _seed_tool_failure(app, goal):
    uid, fid = _admin(app)
    with app.state.session_factory() as db:
        turn = ChatTurn(firm_id=fid, kind="coordinator", target_id=goal["id"], user_id=uid,
                        status="done", user_text="派发实验")
        db.add(turn)
        db.flush()
        db.add(ChatTurnEvent(turn_id=turn.id, seq=1, type="tool_call",
                             data={"name": "start_experiment", "id": "c1", "arguments": {}}))
        db.add(ChatTurnEvent(turn_id=turn.id, seq=2, type="tool_result",
                             data={"name": "start_experiment", "ok": False, "summary": "缺少训练环境"}))
        db.add(QualityEvent(firm_id=fid, user_id=uid, kind="dispatch_failed", goal_id=goal["id"],
                            project_id=goal["project_id"], target_type="goal", target_id=goal["id"],
                            detail={"title": "派发失败"}))
        db.commit()


def test_tool_and_workflow_proposals_generated(client, h_admin1, app):
    _, goal = _goal(client, h_admin1)
    _seed_tool_failure(app, goal)
    r = client.post("/api/v1/quality/proposals/generate?layer=tool", headers=h_admin1)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    layers = {i["layer"]: i for i in items}
    assert "tool" in layers and "workflow" in layers
    tool = layers["tool"]
    assert tool["target"] == "start_experiment"
    assert tool["evidence"]["failures"] == 1
    assert "start_experiment" in tool["patch"]
    assert layers["workflow"]["target"] == "dispatch"
    r2 = client.post("/api/v1/quality/proposals/generate?layer=tool", headers=h_admin1)
    assert r2.status_code == 200
    assert {i["id"] for i in r2.json()["items"]} == {i["id"] for i in items}


def test_tool_proposals_require_signal(client, h_admin1):
    assert client.post("/api/v1/quality/proposals/generate?layer=tool", headers=h_admin1).status_code == 422


# ---------- P3：自改进补丁验证 ----------

def _make_repo(tmp_path) -> str:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "hello.txt").write_text("hello\n", encoding="utf-8")

    def run(*args):
        subprocess.run([git_bin(), "-C", str(repo), *args], check=True, capture_output=True, text=True)

    run("init", "-b", "main")
    run("config", "user.email", "test@local")
    run("config", "user.name", "Test")
    run("add", "-A")
    run("commit", "-m", "init")
    return str(repo)


PATCH = """diff --git a/hello.txt b/hello.txt
--- a/hello.txt
+++ b/hello.txt
@@ -1 +1,2 @@
 hello
+world
"""


def _create_code_proposal(client, headers, patch=PATCH):
    r = client.post("/api/v1/quality/proposals", headers=headers, json={
        "layer": "code", "target": "hello.txt", "title": "补充 world",
        "hypothesis": "hello 后应跟 world", "patch": patch,
    })
    assert r.status_code == 201, r.text
    return r.json()


def test_self_improve_requires_repo_and_patch(client, h_admin1):
    prop = client.post("/api/v1/quality/proposals", headers=h_admin1, json={
        "layer": "code", "title": "非补丁", "patch": "这不是 diff",
    }).json()
    assert client.post(f"/api/v1/quality/proposals/{prop['id']}/self-improve",
                       headers=h_admin1).status_code == 422
    good = _create_code_proposal(client, h_admin1)
    assert client.post(f"/api/v1/quality/proposals/{good['id']}/self-improve",
                       headers=h_admin1).status_code == 409


def test_self_improve_applies_patch_in_worktree(client, h_admin1, app, tmp_path):
    repo = _make_repo(tmp_path)
    app.state.settings.evolution_repo_root = repo
    prop = _create_code_proposal(client, h_admin1)
    r = client.post(f"/api/v1/quality/proposals/{prop['id']}/self-improve", headers=h_admin1)
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["status"] == "passed", job
    assert job["branch"] == f"rsi/proposal-{prop['id']}"
    assert len(job["commit_sha"]) == 40
    with open(job["worktree"] + "/hello.txt", encoding="utf-8") as fh:
        assert fh.read() == "hello\nworld\n"
    with open(repo + "/hello.txt", encoding="utf-8") as fh:
        assert fh.read() == "hello\n"
    branch_out = subprocess.run([git_bin(), "-C", repo, "branch", "--list", job["branch"]],
                                capture_output=True, text=True).stdout
    assert job["branch"] in branch_out
    head = subprocess.run([git_bin(), "-C", repo, "rev-parse", "main"],
                          capture_output=True, text=True).stdout.strip()
    assert head != job["commit_sha"]
    jobs = client.get("/api/v1/quality/self-improve/jobs", headers=h_admin1).json()["items"]
    assert jobs and jobs[0]["id"] == job["id"]
    assert jobs[0]["status"] == "passed"


def test_self_improve_job_failed_when_tests_fail(client, h_admin1, app, tmp_path):
    repo = _make_repo(tmp_path)
    app.state.settings.evolution_repo_root = repo
    app.state.settings.evolution_test_command = "exit 1"
    prop = _create_code_proposal(client, h_admin1)
    r = client.post(f"/api/v1/quality/proposals/{prop['id']}/self-improve", headers=h_admin1)
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["status"] == "failed"
    assert "测试未通过" in job["error"]
    assert job["commit_sha"] == ""
    with open(repo + "/hello.txt", encoding="utf-8") as fh:
        assert fh.read() == "hello\n"


def test_self_improve_bad_patch_records_failed(client, h_admin1, app, tmp_path):
    repo = _make_repo(tmp_path)
    app.state.settings.evolution_repo_root = repo
    bad = PATCH.replace(" hello", " not-hello")
    prop = _create_code_proposal(client, h_admin1, patch=bad)
    r = client.post(f"/api/v1/quality/proposals/{prop['id']}/self-improve", headers=h_admin1)
    assert r.status_code == 200
    assert r.json()["status"] == "failed"
    assert "补丁" in r.json()["error"]
