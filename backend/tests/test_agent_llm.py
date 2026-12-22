import json

import httpx
import pytest
from fastapi import HTTPException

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
