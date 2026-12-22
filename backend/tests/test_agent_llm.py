import json

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core.config import Settings
from app.providers.llm import LLMClient, LLMError, chat_url, parse_json_object
from app.services.agent import normalize_plan, validate_base_url
from tests.conftest import configure_agent, create_goal, create_project


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'agent.db'}",
        sim_autostart=False,
        seed_demo=False,
        jwt_secret="test-secret-key-for-jwt-signing-0123456789",
        fernet_secret="test-fernet-secret-0123456789",
        frontend_dist=str(tmp_path / "no-dist"),
        llm_timeout_seconds=5.0,
        llm_max_retries=0,
        llm_retry_backoff_seconds=0.0,
        # 默认关闭四处角色调用；需要真实 Agent 角色的用例用 enable_roles 夹具打开（仍走 MockTransport）
        llm_agents_enabled=False,
    )


@pytest.fixture
def install_llm(app):
    def install(handler):
        app.state.llm_transport = httpx.MockTransport(handler)
        return app.state.llm_transport

    yield install
    app.state.llm_transport = None


def chat_body(content: str, model: str = "mock-model") -> dict:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
    }


def plan_json(**overrides) -> str:
    data = {
        "summary": "先做卷积核调整，再验证学习率衰减",
        "hypotheses": ["增大卷积核感受野可提升准确率", "余弦退火能稳定后期收敛"],
        "ideas": [
            {"title": "卷积核调整", "direction": "卷积核调整", "change": "把 3x3 卷积核改为 5x5", "rationale": "EXP-1 卷积核调整后指标最高", "risk": "延迟上升"},
            {"title": "学习率衰减", "direction": "学习率衰减", "change": "加入余弦退火调度", "rationale": "后期验证指标波动", "risk": "收敛变慢"},
            {"title": "批归一化", "direction": "批归一化", "change": "在卷积后加入 BatchNorm", "rationale": "稳定训练", "risk": "小批量时抖动"},
        ],
        "next_steps": ["优先验证卷积核调整", "记录失败原因"],
    }
    data.update(overrides)
    return json.dumps(data, ensure_ascii=False)


# ---------- LLM client unit tests ----------
def test_chat_url_join():
    assert chat_url("https://api.siliconflow.cn/v1") == "https://api.siliconflow.cn/v1/chat/completions"
    assert chat_url("https://api.siliconflow.cn/v1/") == "https://api.siliconflow.cn/v1/chat/completions"
    assert chat_url("https://x.example/v1/chat/completions") == "https://x.example/v1/chat/completions"


def test_llm_client_sends_openai_request_and_parses_reply():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=chat_body("你好"))

    client = LLMClient("https://api.siliconflow.cn/v1", "sk-test", "deepseek-ai/DeepSeek-V3", max_retries=0, transport=httpx.MockTransport(handler))
    res = client.chat([{"role": "user", "content": "hi"}], temperature=0.1, max_tokens=32)
    assert res["content"] == "你好"
    assert res["model"] == "mock-model"
    assert len(seen) == 1
    req = seen[0]
    assert str(req.url) == "https://api.siliconflow.cn/v1/chat/completions"
    assert req.headers["authorization"] == "Bearer sk-test"
    body = json.loads(req.content)
    assert body["model"] == "deepseek-ai/DeepSeek-V3"
    assert body["messages"] == [{"role": "user", "content": "hi"}]
    assert body["stream"] is False


def test_llm_client_retries_5xx_and_maps_errors():
    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503, json={"error": {"message": "upstream busy"}})
        return httpx.Response(200, json=chat_body("ok"))

    client = LLMClient("https://x.example/v1", "k", "m", max_retries=1, backoff_seconds=0, transport=httpx.MockTransport(flaky))
    assert client.chat([{"role": "user", "content": "x"}])["content"] == "ok"
    assert calls["n"] == 2

    calls["n"] = 0

    def unauthorized(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(401, json={"error": {"message": "invalid api key"}})

    client = LLMClient("https://x.example/v1", "k", "m", max_retries=2, backoff_seconds=0, transport=httpx.MockTransport(unauthorized))
    with pytest.raises(LLMError) as ei:
        client.chat([{"role": "user", "content": "x"}])
    assert ei.value.status == 401
    assert "invalid api key" in ei.value.message
    assert calls["n"] == 1  # 401 is not retried


def test_llm_client_timeout_and_bad_body():
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    client = LLMClient("https://x.example/v1", "k", "m", max_retries=0, transport=httpx.MockTransport(slow))
    with pytest.raises(LLMError) as ei:
        client.chat([{"role": "user", "content": "x"}])
    assert "超时" in ei.value.message

    def broken(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": []})

    client = LLMClient("https://x.example/v1", "k", "m", max_retries=0, transport=httpx.MockTransport(broken))
    with pytest.raises(LLMError):
        client.chat([{"role": "user", "content": "x"}])


def test_chat_json_falls_back_when_response_format_unsupported():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": {"message": "response_format json_object is not supported"}})
        return httpx.Response(200, json=chat_body('```json\n{"summary": "ok", "ideas": [{"title": "t"}]}\n```'))

    client = LLMClient("https://x.example/v1", "k", "m", max_retries=0, transport=httpx.MockTransport(handler))
    data, res = client.chat_json([{"role": "user", "content": "x"}])
    assert data["summary"] == "ok"
    assert "```json" in res["content"]
    assert "response_format" in seen[0] and "response_format" not in seen[1]


def test_parse_json_object_rejects_garbage():
    with pytest.raises(LLMError):
        parse_json_object("这不是 JSON")
    assert parse_json_object('前缀 {"a": 1} 后缀') == {"a": 1}


def test_normalize_plan_validates_and_maps_direction():
    plan = normalize_plan(json.loads(plan_json()), 0)
    assert plan["ideas"][0]["kind"] == 3  # 卷积核调整
    assert plan["ideas"][1]["kind"] == 2  # 学习率衰减
    assert plan["ideas"][2]["kind"] == 4  # 批归一化
    with pytest.raises(LLMError):
        normalize_plan({"summary": "x", "ideas": []}, 0)
    with pytest.raises(LLMError):
        normalize_plan([], 0)
    # direction 不在列表里时按标题模糊匹配，匹配不到则 kind 为空
    fuzzy = normalize_plan({"ideas": [{"title": "尝试频谱损失", "change": "换损失函数"}, {"title": "未知", "change": "随便"}]}, 1)
    assert fuzzy["ideas"][0]["kind"] == 0 and fuzzy["ideas"][0]["direction"] == "频谱损失"
    assert fuzzy["ideas"][1]["kind"] is None


# ---------- API tests ----------
def test_validate_base_url_rules():
    ok = [
        "https://api.siliconflow.cn/v1",
        "  https://api.siliconflow.cn/v1/  ",
        "https://x.example/openai/deployments/gpt-4o/v1",
        "http://127.0.0.1:11434/v1",
        "http://localhost:11434/v1",
        "http://[::1]:11434/v1",
        "http://192.168.1.10:11434/v1",
        "http://10.0.0.8:11434/v1",
        "http://172.16.5.4:8000/v1",
        "http://ollama:11434/v1",
        "http://host.docker.internal:11434/v1",
        "http://gpu-box.lan:8000/v1",
        "http://relay.internal/v1",
    ]
    for url in ok:
        assert validate_base_url(url) == url.strip()

    bad_format = ["", "api.siliconflow.cn/v1", "ftp://192.168.1.10/v1", "http://", "https：//api.siliconflow.cn/v1"]
    for url in bad_format:
        with pytest.raises(HTTPException) as ei:
            validate_base_url(url)
        assert ei.value.status_code == 422 and "格式不正确" in ei.value.detail

    for url in ["https://user:pass@api.example.com/v1", "http://key@192.168.1.10/v1"]:
        with pytest.raises(HTTPException) as ei:
            validate_base_url(url)
        assert ei.value.status_code == 422 and "用户名或密码" in ei.value.detail

    for url in ["https://api.example.com/v1?api-version=1", "https://api.example.com/v1#frag"]:
        with pytest.raises(HTTPException) as ei:
            validate_base_url(url)
        assert ei.value.status_code == 422 and "参数" in ei.value.detail

    # 公网地址不允许明文 http，局域网 / 本机允许
    for url in ["http://api.example.com/v1", "http://8.8.8.8/v1", "http://example.org/v1"]:
        with pytest.raises(HTTPException) as ei:
            validate_base_url(url)
        assert ei.value.status_code == 422 and "https://" in ei.value.detail


def test_presets_and_connection_test(client, h_admin1, install_llm):
    presets = client.get("/api/v1/me/agent-presets", headers=h_admin1)
    assert presets.status_code == 200
    ids = {p["id"] for p in presets.json()["presets"]}
    assert {"siliconflow", "openrouter", "deepseek", "ollama"} <= ids
    sf = next(p for p in presets.json()["presets"] if p["id"] == "siliconflow")
    assert sf["base_url"] == "https://api.siliconflow.cn/v1"

    # 未配置且未传参 -> 422
    r = client.post("/api/v1/me/agent-config/test", headers=h_admin1, json={})
    assert r.status_code == 422

    # 本机 Ollama 允许 http，其他 http 拒绝
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b", "api_key": "ollama", "system_prompt": "规则"},
    )
    assert r.status_code == 200
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "http://api.example.com/v1", "model": "m", "api_key": "k", "system_prompt": "规则"},
    )
    assert r.status_code == 422

    configure_agent(client, h_admin1, model="deepseek-ai/DeepSeek-V3")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=chat_body("OK", model="deepseek-ai/DeepSeek-V3"))

    install_llm(handler)
    r = client.post("/api/v1/me/agent-config/test", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is True and data["reply"] == "OK" and data["latency_ms"] >= 0
    assert str(seen[0].url) == "https://api.example.invalid/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer demo-only"

    # 用表单中的覆盖值测试（不保存）
    r = client.post(
        "/api/v1/me/agent-config/test",
        headers=h_admin1,
        json={"base_url": "https://api.siliconflow.cn/v1", "model": "Qwen/Qwen2.5-7B-Instruct", "api_key": "sk-override"},
    )
    assert r.status_code == 200 and r.json()["ok"] is True
    assert str(seen[1].url) == "https://api.siliconflow.cn/v1/chat/completions"
    assert seen[1].headers["authorization"] == "Bearer sk-override"

    def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "invalid api key"}})

    install_llm(failing)
    r = client.post("/api/v1/me/agent-config/test", headers=h_admin1, json={})
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is False and "HTTP 401" in data["error"] and "invalid api key" in data["error"]

    # 审计日志记录测试动作
    logs = client.get("/api/v1/admin/audit", headers=h_admin1).json()["logs"]
    assert any(x["action"] == "agent.test" for x in logs)


def test_goal_agent_plan_and_dispatch_uses_plan(client, h_admin1, h_member1, h_admin2, install_llm):
    p = create_project(client, h_admin1, name="Agent规划项目")
    g = create_goal(client, h_admin1, p["id"], name="规划目标", target=[99.9, None, None], concurrency=1)

    # 未配置 Agent 时拒绝
    r = client.post(f"/api/v1/goals/{g['id']}/agent-plan", headers=h_admin1)
    assert r.status_code == 409 and "AGENT_NOT_CONFIGURED" in r.json()["detail"]

    configure_agent(client, h_admin1, model="deepseek-ai/DeepSeek-V3")
    client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1)

    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=chat_body(plan_json(), model="deepseek-ai/DeepSeek-V3"))

    install_llm(handler)
    r = client.post(f"/api/v1/goals/{g['id']}/agent-plan", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    plan = body["plan"]
    assert plan["summary"].startswith("先做卷积核调整")
    assert len(plan["ideas"]) == 3 and plan["ideas"][0]["kind"] == 3
    run = body["run"]
    assert run["status"] == "ok" and run["model"] == "deepseek-ai/DeepSeek-V3"
    assert run["provider"] == "api.example.invalid" and run["prompt"] and run["response"]

    # 请求里带了用户的 System Prompt、派发模板与 JSON 约束
    req = seen[0]
    assert req["model"] == "deepseek-ai/DeepSeek-V3"
    assert req["messages"][0]["role"] == "system" and "你是测试公共规则" in req["messages"][0]["content"]
    assert "【协调者 → 实验 Agent】" in req["messages"][1]["content"]
    assert "几何增强" in req["messages"][1]["content"]
    assert req["response_format"] == {"type": "json_object"}

    # 目标详情带出规划
    detail = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
    assert detail["latest_plan"]["id"] == run["id"]
    assert detail["agent_runs"][0]["status"] == "ok"
    assert "Agent 规划（deepseek-ai/DeepSeek-V3）" in detail["log"][0]

    # 增加并发后，新派发的实验采用规划里的方向并写入任务 Prompt
    r = client.patch(f"/api/v1/goals/{g['id']}/concurrency", headers=h_admin1, json={"n": 2})
    assert r.status_code == 200, r.text
    detail = r.json()
    live = sorted(detail["live"], key=lambda x: x["serial"])
    assert len(live) == 2
    second = live[1]
    assert second["serial"] == 2
    # serial 2 -> 第 2 条 idea（学习率衰减，kind=2）
    assert second["kind"] == 2 and second["kind_name"] == "学习率衰减"
    assert "Agent 规划" in second["prompt_snapshot"] and "余弦退火" in second["prompt_snapshot"]
    assert "Agent 规划「学习率衰减」" in detail["log"][0]

    # 其他企业不可见，同企业非所有者（未共享）也不可见
    assert client.post(f"/api/v1/goals/{g['id']}/agent-plan", headers=h_admin2).status_code == 404
    assert client.post(f"/api/v1/goals/{g['id']}/agent-plan", headers=h_member1).status_code == 404

    # 共享后成员可见目标详情，但看不到 Prompt 与响应原文
    client.patch(f"/api/v1/projects/{p['id']}/share", headers=h_admin1, json={"share": True})
    shared = client.get(f"/api/v1/goals/{g['id']}", headers=h_member1).json()
    assert shared["latest_plan"]["id"] == run["id"]
    assert shared["latest_plan"]["prompt"] == "" and shared["latest_plan"]["response"] == ""
    assert shared["latest_plan"]["base_url"] == ""
    runs = client.get(f"/api/v1/goals/{g['id']}/agent-runs", headers=h_member1).json()
    assert runs["owner"] is False and runs["runs"][0]["prompt"] == ""
    owner_runs = client.get(f"/api/v1/goals/{g['id']}/agent-runs", headers=h_admin1).json()
    assert owner_runs["owner"] is True and owner_runs["runs"][0]["prompt"]


def test_agent_plan_failure_is_logged_and_keeps_simulation(client, h_admin1, install_llm):
    configure_agent(client, h_admin1, model="deepseek-chat")
    p = create_project(client, h_admin1, name="规划失败项目")
    g = create_goal(client, h_admin1, p["id"], name="失败目标", target=[99.9, None, None], concurrency=1)
    client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1)

    def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": {"message": "upstream exploded"}})

    install_llm(failing)
    r = client.post(f"/api/v1/goals/{g['id']}/agent-plan", headers=h_admin1)
    assert r.status_code == 502
    assert "Agent 规划失败" in r.json()["detail"] and "upstream exploded" in r.json()["detail"]

    detail = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
    assert detail["agent_runs"][0]["status"] == "error"
    assert "upstream exploded" in detail["agent_runs"][0]["error"]
    assert detail["latest_plan"] is None
    assert "Agent 规划失败" in detail["log"][0]

    # 失败后仍按内置轮换派发（不阻塞模拟）
    r = client.patch(f"/api/v1/goals/{g['id']}/concurrency", headers=h_admin1, json={"n": 2})
    detail = r.json()
    live = sorted(detail["live"], key=lambda x: x["serial"])
    assert live[1]["kind"] == (2 + 0) % 6
    assert "Agent 规划" not in live[1]["prompt_snapshot"]

    # 非 JSON 回复同样记为失败
    install_llm(lambda request: httpx.Response(200, json=chat_body("抱歉，我无法输出 JSON")))
    r = client.post(f"/api/v1/goals/{g['id']}/agent-plan", headers=h_admin1)
    assert r.status_code == 502 and "有效 JSON" in r.json()["detail"]

    # 终止后的目标不能再规划
    client.post(f"/api/v1/goals/{g['id']}/terminate", headers=h_admin1)
    r = client.post(f"/api/v1/goals/{g['id']}/agent-plan", headers=h_admin1)
    assert r.status_code == 409


# ---------- 真实 Agent 角色：对话 / 目标 / 派发 / 实验回报 + 上下文压缩 ----------
@pytest.fixture
def enable_roles(app):
    app.state.settings.llm_agents_enabled = True
    yield
    app.state.settings.llm_agents_enabled = False


def _json_reply(data) -> httpx.Response:
    return httpx.Response(200, json=chat_body(json.dumps(data, ensure_ascii=False)))


def _prompt_of(request: httpx.Request) -> str:
    return "\n".join(m["content"] for m in json.loads(request.content)["messages"])


def test_context_budget_helpers():
    from app.services.context import clip_text, estimate_tokens, fit_context

    assert estimate_tokens("") == 0
    assert estimate_tokens("你好世界") >= 4
    assert estimate_tokens("hello world") < estimate_tokens("你好世界你好世界")
    clipped = clip_text("字" * 5000, 200)
    assert estimate_tokens(clipped) <= 230 and "截断" in clipped
    tail = clip_text("HEAD" + "字" * 2000 + "TAIL", 100, keep_tail=True)
    assert tail.endswith("TAIL") and tail.startswith("…") and "截断" in tail
    assert clip_text("短文本", 100) == "短文本"

    ctx = {"小": 1, "列表": [{"id": i, "text": "内容" * 20} for i in range(80)]}
    fitting = fit_context(ctx, 400)
    assert estimate_tokens(fitting) <= 420
    data = json.loads(fitting)
    assert len(data["列表"]) < 80 and data["小"] == 1  # 优先裁剪最大的列表


def test_context_length_error_detection():
    from app.providers.llm import is_context_length_error

    assert is_context_length_error(LLMError("HTTP 400：This model's maximum context length is 8192 tokens", status=400))
    assert is_context_length_error(LLMError("HTTP 400：上下文长度超过限制", status=400))
    assert is_context_length_error(LLMError("HTTP 413：prompt is too long", status=413))
    assert not is_context_length_error(LLMError("HTTP 400：response_format is not supported", status=400))
    assert not is_context_length_error(LLMError("HTTP 401：invalid api key", status=401))
    assert not is_context_length_error(LLMError("请求超时", retryable=True))


def test_call_json_retries_with_smaller_budget_on_context_overflow():
    from app.services.agent import _call_json

    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(len(request.content))
        if len(calls) == 1:
            return httpx.Response(400, json={"error": {"message": "maximum context length exceeded, reduce the length"}})
        return httpx.Response(200, json=chat_body('{"ok": true}'))

    llm = LLMClient("https://x.example/v1", "k", "m", max_retries=0, transport=httpx.MockTransport(handler))
    limits: list[int] = []

    def build(limit: int) -> list[dict]:
        limits.append(limit)
        return [{"role": "user", "content": "x"}]

    settings = Settings(llm_context_tokens=6000, llm_max_retries=0)
    data, _res, _messages = _call_json(llm, build, settings, temperature=0, max_tokens=200)
    assert data == {"ok": True}
    assert len(calls) == 2 and limits[1] == max(1024, limits[0] // 2)


def test_init_schema_adds_new_columns_to_existing_db(tmp_path):
    from sqlalchemy import create_engine, inspect, text

    from app.db.session import init_schema

    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        conn.execute(text(
            'CREATE TABLE conversation_drafts (id INTEGER PRIMARY KEY, firm_id INTEGER NOT NULL, user_id INTEGER NOT NULL, '
            'kind VARCHAR(20), "values" JSON, "rows" JSON, tests JSON, messages JSON, test_changed BOOLEAN, '
            'ds_changed BOOLEAN, "index" INTEGER, status VARCHAR(20), created_at DATETIME, updated_at DATETIME)'
        ))
        conn.execute(text("INSERT INTO conversation_drafts (id, firm_id, user_id, kind, status) VALUES (1, 1, 1, 'new', 'draft')"))
    init_schema(engine)
    cols = {c["name"] for c in inspect(engine).get_columns("conversation_drafts")}
    assert {"project_id", "context_summary", "summary_upto"} <= cols
    init_schema(engine)  # 幂等
    with engine.connect() as conn:
        row = conn.execute(text("SELECT context_summary, summary_upto FROM conversation_drafts WHERE id = 1")).one()
    assert row[0] is None and row[1] is None


def test_draft_chat_uses_llm_and_falls_back(client, h_admin1, app, install_llm, enable_roles):
    configure_agent(client, h_admin1)

    def draft_handler(request: httpx.Request) -> httpx.Response:
        prompt = _prompt_of(request)
        assert "【新建项目】" in prompt and "updates" in prompt
        assert "你是测试公共规则" in prompt
        return _json_reply({"reply": "好的，项目名称已了解。请问研究对象是什么任务？", "updates": {"名称": "声学实验项目 A"}})

    install_llm(draft_handler)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/messages", headers=h_admin1, json={"text": "名称：声学实验项目 A"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["values"][0] == "声学实验项目 A"
    last = data["messages"][-1]
    assert last["role"] == "assistant" and last["agent"]["model"] == "orbit-demo"
    assert "已记录 **项目名称**" in last["content"] and "请问研究对象" in last["content"]
    # 返回给前端的 Prompt 快照就是实际发给模型的提示（含当前档案与本轮用户消息）
    assert "【新建项目】" in data["last_prompt"] and "用户本轮消息：名称：声学实验项目 A" in data["last_prompt"]

    # 模型给出不符合领域的任务 → 不写入草稿并提示未记录
    install_llm(lambda request: _json_reply({"reply": "已了解你的需求。", "updates": {"任务": "提升模型精度", "环境": "CPU · Python 3.11"}}))
    data = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/messages", headers=h_admin1, json={"text": "做分类，CPU 环境"}).json()
    assert data["values"][1] == "" and data["values"][2] == "CPU · Python 3.11"
    assert "未记录" in data["messages"][-1]["content"] and "已记录 **运行环境**" in data["messages"][-1]["content"]

    # 上游失败 → 回退内置规则助手，草稿仍能推进
    install_llm(lambda request: httpx.Response(500, json={"error": {"message": "upstream down"}}))
    data = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/messages", headers=h_admin1, json={"text": "任务：CNN 图像分类"}).json()
    assert data["values"][1] == "CNN 图像分类"
    last = data["messages"][-1]
    assert "已记录 **研究任务**" in last["content"] and "已回退内置助手" in last["content"] and "agent" not in last


def test_modify_draft_uses_llm_and_rejects_cross_domain(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="修改对话项目")  # 角色默认关闭 → 内置助手建项
    app.state.settings.llm_agents_enabled = True
    try:
        prompts_seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            prompt = _prompt_of(request)
            prompts_seen.append(prompt)
            if "任务" in prompt:
                return _json_reply({"reply": "已有项目不能跨领域修改，请确认。", "updates": {"任务": "语音降噪", "环境": "CPU 16 核"}})
            return _json_reply({"reply": "已更新运行环境。", "updates": {"环境": "CPU 16 核"}})

        install_llm(handler)
        d = client.post(f"/api/v1/projects/{p['id']}/modify-drafts", headers=h_admin1).json()
        data = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/messages", headers=h_admin1, json={"text": "环境改成 CPU 16 核"}).json()
        assert "【修改项目】" in prompts_seen[0] and "项目原档案" in prompts_seen[0]
        assert data["values"][2] == "CPU 16 核"
        data = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/messages", headers=h_admin1, json={"text": "任务改成语音降噪"}).json()
        assert data["values"][1] == p["info"][1]  # 跨领域修改被拒绝
        assert "未记录" in data["messages"][-1]["content"]
    finally:
        app.state.settings.llm_agents_enabled = False


def test_draft_context_auto_compaction(client, h_admin1, app, install_llm, enable_roles):
    configure_agent(client, h_admin1)
    app.state.settings.llm_compact_keep_messages = 2
    app.state.settings.llm_context_tokens = 5000
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    # 直接写入一段很长的历史对话，触发自动压缩
    history = [{"role": "assistant", "content": "### 你好，我是 Orbit\n" + "请告诉我项目名称。" }]
    for i in range(20):
        history.append({"role": "user", "content": f"第 {i} 轮补充：" + "这是较早的对话内容，包含一些背景信息。" * 6})
        history.append({"role": "assistant", "content": f"已收到第 {i} 轮信息。"})
    with app.state.session_factory() as db:
        from app.models import ConversationDraft

        row = db.get(ConversationDraft, d["id"])
        row.messages = history
        db.commit()
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        system = body["messages"][0]["content"]
        if "对话压缩助手" in system:
            return httpx.Response(200, json=chat_body("摘要：用户已确认项目名称为声学实验项目 A。"))
        return _json_reply({"reply": "好的，已收到名称。", "updates": {"名称": "声学实验项目 A"}})

    install_llm(handler)
    data = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/messages", headers=h_admin1, json={"text": "名称：声学实验项目 A"}).json()
    assert data["values"][0] == "声学实验项目 A"
    assert data["context_summary"] == "摘要：用户已确认项目名称为声学实验项目 A。"
    assert data["summary_upto"] == len(history) - 2  # 保留最近 2 条原文
    assert len(data["messages"]) == len(history) + 2  # 页面仍保留完整历史 + 本轮用户消息 + 助手回复
    assert data["messages"][-1]["agent"].get("compacted") is True
    # 第一次调用是摘要，第二次是主对话；主对话的 system 里带了摘要，且历史只保留最近 2 条
    assert len(calls) == 2 and "对话压缩助手" in calls[0]["messages"][0]["content"]
    main = calls[1]["messages"]
    assert "【早前对话摘要】" in main[0]["content"] and "摘要：用户已确认" in main[0]["content"]
    assert sum(1 for m in main if m["role"] in ("user", "assistant")) == 3  # 2 条历史 + 本轮用户消息


def test_goal_brief_uses_llm_and_falls_back(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="目标简报项目")  # 角色默认关闭 → 内置助手建项
    app.state.settings.llm_agents_enabled = True
    try:
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            prompt = _prompt_of(request)
            seen.append(prompt)
            return httpx.Response(200, json=chat_body("可验收目标：准确率 ≥ 96%。\n缺失信息：无。"))

        install_llm(handler)
        g = create_goal(client, h_admin1, p["id"], name="简报目标", target=[96, None, None])
        assert g["brief"].startswith("可验收目标：准确率 ≥ 96%")
        assert "【新建目标】" in seen[0] and "你是测试公共规则" in seen[0] and "简报目标" in seen[0]
        with app.state.session_factory() as db:
            from app.models import AgentRun

            run = db.scalars(select(AgentRun).where(AgentRun.kind == "goal_brief")).all()[-1]
            assert run.status == "ok" and run.model == "orbit-demo" and run.result["brief"].startswith("可验收目标")

        # 上游失败 → 回退为模板拼装的简报，目标仍创建成功
        install_llm(lambda request: httpx.Response(500, json={"error": {"message": "boom"}}))
        g2 = create_goal(client, h_admin1, p["id"], name="简报失败目标")
        assert "【新建目标】" in g2["brief"] and "目标定义助手" in g2["brief"]
        with app.state.session_factory() as db:
            from app.models import AgentRun

            last = db.scalars(select(AgentRun).where(AgentRun.kind == "goal_brief").order_by(AgentRun.id.desc())).first()
            assert last.status == "error" and "boom" in last.error
    finally:
        app.state.settings.llm_agents_enabled = False


DISPATCH_IDEA = {
    "title": "通道剪枝",
    "direction": "通道剪枝",
    "change": "对第一层卷积剪掉 20% 通道",
    "hypothesis": "剪枝后延迟下降且准确率损失不超过 0.5%",
    "risk": "准确率可能下降，失败则回退原宽度",
}


def test_dispatch_uses_coordinator_llm_and_falls_back(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="派发项目")
    g = create_goal(client, h_admin1, p["id"], name="派发目标", target=[99.9, None, None], concurrency=1)
    app.state.settings.llm_agents_enabled = True
    try:
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            prompt = _prompt_of(request)
            seen.append(prompt)
            assert "指派唯一实验改动" in prompt
            return _json_reply(DISPATCH_IDEA)

        install_llm(handler)
        r = client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1)
        assert r.status_code == 200, r.text
        detail = r.json()
        live = detail["live"]
        assert len(live) == 1 and live[0]["kind_name"] == "通道剪枝" and live[0]["kind"] == 1
        assert "通道剪枝：对第一层卷积剪掉 20% 通道" in live[0]["prompt_snapshot"]
        assert "假设：剪枝后延迟下降" in live[0]["prompt_snapshot"]
        assert "协调者指派「通道剪枝」" in detail["log"][0]
        assert "可选方向" in seen[0] and "几何增强" in seen[0] and "【协调者 → 实验 Agent】" in seen[0]
        with app.state.session_factory() as db:
            from app.models import AgentRun

            run = db.scalars(select(AgentRun).where(AgentRun.kind == "dispatch").order_by(AgentRun.id.desc())).first()
            assert run.status == "ok" and run.result["serial"] == 1 and run.result["idea"]["title"] == "通道剪枝"

        # 上游失败 → 不阻塞派发，回退内置轮换
        install_llm(lambda request: httpx.Response(500, json={"error": {"message": "coordinator down"}}))
        r = client.patch(f"/api/v1/goals/{g['id']}/concurrency", headers=h_admin1, json={"n": 2})
        assert r.status_code == 200, r.text
        detail = r.json()
        second = sorted(detail["live"], key=lambda x: x["serial"])[1]
        assert second["serial"] == 2 and second["kind"] == (2 + 0) % 6
        assert "协调者指派" not in detail["log"][0] and "Agent 规划" not in second["prompt_snapshot"]
        with app.state.session_factory() as db:
            from app.models import AgentRun

            failed = db.scalars(select(AgentRun).where(AgentRun.kind == "dispatch").order_by(AgentRun.id.desc())).first()
            assert failed.status == "error" and "coordinator down" in failed.error
    finally:
        app.state.settings.llm_agents_enabled = False


def test_experiment_agent_report_written_and_shown(client, h_admin1, app, install_llm):
    from app.models import AgentRun, Experiment, KnowledgeEntry
    from app.services.goals import run_tick

    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="回报项目")
    g = create_goal(client, h_admin1, p["id"], name="回报目标", target=[99.9, None, None], concurrency=1)
    app.state.settings.llm_agents_enabled = True
    try:
        report_calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            prompt = _prompt_of(request)
            if "向协调者提交回报" in prompt:
                report_calls.append(prompt)
                return _json_reply({"report": "本次实验验证了剪枝假设，延迟下降。", "lesson": "第一层剪枝 20% 延迟下降明显", "next_step": "建议复验"})
            return _json_reply(DISPATCH_IDEA)

        install_llm(handler)
        client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1)
        with app.state.session_factory() as db:
            for _ in range(60):
                run_tick(db, settings=app.state.settings, transport=app.state.llm_transport)
                exp = db.scalars(select(Experiment).where(Experiment.goal_id == g["id"])).first()
                if exp and exp.state == "completed":
                    break
            assert exp is not None and exp.state == "completed"
            exp_id = exp.id
        assert len(report_calls) == 1
        assert "任务书" in report_calls[0] and "本次指标" in report_calls[0] and "通道剪枝" in report_calls[0]

        report = client.get(f"/api/v1/experiments/{exp_id}/report", headers=h_admin1).json()
        assert report["agent_report"]["report"].startswith("本次实验验证了剪枝假设")
        section = next(s for s in report["sections"] if s["key"] == "agent-report")
        block = section["blocks"][0]
        assert block["type"] == "agent_report" and block["lesson"] == "第一层剪枝 20% 延迟下降明显"
        assert block["model"] == "orbit-demo"

        with app.state.session_factory() as db:
            entry = db.scalars(select(KnowledgeEntry).where(KnowledgeEntry.goal_id == g["id"])).first()
            assert entry is not None and entry.content == "第一层剪枝 20% 延迟下降明显"
            run = db.scalars(select(AgentRun).where(AgentRun.kind == "experiment").order_by(AgentRun.id.desc())).first()
            assert run.status == "ok" and run.result["serial"] == 1 and run.result["status"] == exp.result
        detail = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
        assert any(line.startswith("实验 Agent 回报 #1（orbit-demo）") for line in detail["log"])

        # 第二次实验：模型失败 → 报告仍生成，知识库回到模板文本，报告无 agent 章节
        state = {"report": False}

        def flaky(request: httpx.Request) -> httpx.Response:
            prompt = _prompt_of(request)
            if "向协调者提交回报" in prompt:
                state["report"] = True
                return httpx.Response(502, json={"error": {"message": "report model down"}})
            return httpx.Response(500, json={"error": {"message": "dispatch down"}})

        install_llm(flaky)
        client.patch(f"/api/v1/goals/{g['id']}/concurrency", headers=h_admin1, json={"n": 2})
        with app.state.session_factory() as db:
            for _ in range(80):
                run_tick(db, settings=app.state.settings, transport=app.state.llm_transport)
                exp2 = db.scalars(select(Experiment).where(Experiment.goal_id == g["id"], Experiment.serial == 2)).first()
                if exp2 and exp2.state == "completed":
                    break
            assert exp2 is not None and exp2.state == "completed"
            exp2_id, exp2_result = exp2.id, exp2.result
        assert state["report"] is True
        report2 = client.get(f"/api/v1/experiments/{exp2_id}/report", headers=h_admin1).json()
        assert report2["agent_report"] is None and all(s["key"] != "agent-report" for s in report2["sections"])
        assert report2["experiment"]["result"] == exp2_result
        with app.state.session_factory() as db:
            entry2 = db.scalars(select(KnowledgeEntry).where(KnowledgeEntry.goal_id == g["id"], KnowledgeEntry.experiment_id == exp2_id)).first()
            assert entry2 is not None and entry2.content and entry2.content != "第一层剪枝 20% 延迟下降明显"
            failed = db.scalars(select(AgentRun).where(AgentRun.kind == "experiment", AgentRun.status == "error").order_by(AgentRun.id.desc())).first()
            assert failed is not None and "report model down" in failed.error
    finally:
        app.state.settings.llm_agents_enabled = False


def test_roles_disabled_keeps_builtin_templates(client, h_admin1, install_llm):
    """ORBIT_LLM_AGENTS_ENABLED=false 时即使配置了 Agent 也不调用模型。"""
    configure_agent(client, h_admin1)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return _json_reply({"reply": "x", "updates": {}})

    install_llm(handler)
    p = create_project(client, h_admin1, name="关闭角色项目")
    g = create_goal(client, h_admin1, p["id"], name="关闭角色目标", target=[96, None, None], concurrency=1)
    assert "【新建目标】" in g["brief"]
    detail = client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1).json()
    assert "协调者指派" not in detail["log"][0] and "Agent 规划" not in detail["live"][0]["prompt_snapshot"]
    assert calls == []
