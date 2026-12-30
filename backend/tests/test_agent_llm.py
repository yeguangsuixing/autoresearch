import json
import time
from pathlib import Path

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
        workspace_dir=str(tmp_path / "workspaces"),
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


def test_llm_client_retries_empty_content_then_succeeds():
    """上游偶发空回复（finish_reason=stop 且 content 为空）应重试一次后成功。"""
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json={"choices": [{"message": {"content": ""}, "finish_reason": "stop"}]})
        return httpx.Response(200, json=chat_body("ok"))

    client = LLMClient("https://x.example/v1", "k", "m", max_retries=1, backoff_seconds=0, transport=httpx.MockTransport(handler))
    assert client.chat([{"role": "user", "content": "x"}])["content"] == "ok"
    assert calls["n"] == 2


def test_llm_stream_retries_empty_content_then_succeeds():
    """流式：一个文本都没产出时（空回复）同样重试。"""
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=b'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n',
            )
        return httpx.Response(200, json=chat_body("恢复"))

    client = LLMClient("https://x.example/v1", "k", "m", max_retries=1, backoff_seconds=0, transport=httpx.MockTransport(handler))
    done = [data for kind, data in client.chat_stream([{"role": "user", "content": "x"}]) if kind == "done"]
    assert done and done[0]["content"] == "恢复"
    assert calls["n"] == 2


def test_llm_empty_content_truncated_retries_once_then_errors():
    """finish_reason=length 的空回复允许 1 次同模型重试（思考链非确定，重试可能出正文）；仍为空则报可操作的错误。"""
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": "   "}, "finish_reason": "length"}]})

    client = LLMClient("https://x.example/v1", "k", "m", max_retries=2, backoff_seconds=0, transport=httpx.MockTransport(handler))
    with pytest.raises(LLMError) as ei:
        client.chat([{"role": "user", "content": "x"}])
    assert "max_output_tokens" in ei.value.message
    # max_retries=2 也只重试 1 次：截断空回复的重试上限独立于普通错误
    assert calls["n"] == 2


def test_llm_empty_content_truncated_retry_then_succeeds():
    """截断空回复重试一次后出正文：正常返回，不报错。"""
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json={"choices": [{"message": {"content": ""}, "finish_reason": "length"}]})
        return httpx.Response(200, json=chat_body("ok"))

    client = LLMClient("https://x.example/v1", "k", "m", max_retries=2, backoff_seconds=0, transport=httpx.MockTransport(handler))
    assert client.chat([{"role": "user", "content": "x"}])["content"] == "ok"
    assert calls["n"] == 2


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

    # 首次配置必须填写上下文窗口（不能用隐藏默认值），并校验取值范围
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b", "api_key": "ollama", "system_prompt": "规则"},
    )
    assert r.status_code == 422 and "上下文窗口" in r.json()["detail"]
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b", "api_key": "ollama", "system_prompt": "规则", "context_tokens": 512},
    )
    assert r.status_code == 422 and "上下文窗口" in r.json()["detail"]

    # 本机 Ollama 允许 http，其他 http 拒绝
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b", "api_key": "ollama", "system_prompt": "规则", "context_tokens": 8192},
    )
    assert r.status_code == 200
    saved = r.json()
    assert saved["context_tokens"] == 8192 and saved["context_ready"] is True and saved["usage_ready"] is True
    # 未传的高级参数回显默认值
    assert saved["temperature"] == 0.4 and saved["max_output_tokens"] == 1600
    assert saved["compact_ratio"] == 0.8 and saved["compact_keep_messages"] == 8
    assert saved["timeout_seconds"] == 5.0 and saved["max_retries"] == 0
    assert saved["thinking_mode"] == "default"
    assert saved["workspace_root"] == ""
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "http://api.example.com/v1", "model": "m", "api_key": "k", "system_prompt": "规则", "context_tokens": 8192},
    )
    assert r.status_code == 422
    # 高级参数可自定义并校验范围
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={
            "base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b", "system_prompt": "规则",
            "context_tokens": 64000, "temperature": 0.9, "max_output_tokens": 2048,
            "timeout_seconds": 60, "max_retries": 2, "compact_ratio": 0.6, "compact_keep_messages": 4,
            "thinking_mode": "off",
        },
    )
    assert r.status_code == 200, r.text
    saved = r.json()
    assert saved["context_tokens"] == 64000 and saved["temperature"] == 0.9 and saved["max_output_tokens"] == 2048
    assert saved["timeout_seconds"] == 60.0 and saved["max_retries"] == 2
    assert saved["compact_ratio"] == 0.6 and saved["compact_keep_messages"] == 4
    assert saved["thinking_mode"] == "off"
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b", "system_prompt": "规则", "compact_ratio": 0.99},
    )
    assert r.status_code == 422 and "压缩触发比例" in r.json()["detail"]
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b", "system_prompt": "规则", "temperature": 3},
    )
    assert r.status_code == 422 and "温度" in r.json()["detail"]
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b", "system_prompt": "规则", "thinking_mode": "maybe"},
    )
    assert r.status_code == 422 and "思考模式" in r.json()["detail"]
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b", "system_prompt": "规则", "workspace_root": "C:\\definitely-not-exists-orbit-xyz"},
    )
    assert r.status_code == 422 and "训练工程目录" in r.json()["detail"]
    # 工具调用轮次上限：默认 0（不限制），可配置且校验范围
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b", "system_prompt": "规则"},
    )
    assert r.status_code == 200 and r.json()["max_tool_rounds"] == 0
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b", "system_prompt": "规则", "max_tool_rounds": 5},
    )
    assert r.status_code == 200 and r.json()["max_tool_rounds"] == 5
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b", "system_prompt": "规则", "max_tool_rounds": -1},
    )
    assert r.status_code == 422 and "工具调用轮次上限" in r.json()["detail"]
    # 最大输出 tokens 上限为 65536（64K）
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b", "system_prompt": "规则", "max_output_tokens": 65536},
    )
    assert r.status_code == 200, r.text
    assert r.json()["max_output_tokens"] == 65536
    r = client.put(
        "/api/v1/me/agent-config",
        headers=h_admin1,
        json={"base_url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b", "system_prompt": "规则", "max_output_tokens": 65537},
    )
    assert r.status_code == 422 and "最大输出 tokens" in r.json()["detail"]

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

    # 深度思考开关：on 发送 enable_thinking=true，default 不发送该参数
    r = client.post(
        "/api/v1/me/agent-config/test",
        headers=h_admin1,
        json={"base_url": "https://api.siliconflow.cn/v1", "model": "Qwen/Qwen3.8-27B", "api_key": "sk-override", "thinking_mode": "on"},
    )
    assert r.status_code == 200 and r.json()["ok"] is True
    assert json.loads(seen[2].content).get("enable_thinking") is True
    r = client.post(
        "/api/v1/me/agent-config/test",
        headers=h_admin1,
        json={"base_url": "https://api.siliconflow.cn/v1", "model": "Qwen/Qwen3.8-27B", "api_key": "sk-override", "thinking_mode": "default"},
    )
    assert r.status_code == 200 and r.json()["ok"] is True
    assert "enable_thinking" not in json.loads(seen[3].content)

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


def test_goal_agent_plan_and_dispatch_uses_plan(client, h_admin1, h_member1, h_admin2, app, install_llm):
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
    assert "【协调者 → 执行者 Agent】" in req["messages"][1]["content"]
    assert "几何增强" in req["messages"][1]["content"]
    assert req["response_format"] == {"type": "json_object"}

    # 目标详情带出规划
    detail = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
    assert detail["latest_plan"]["id"] == run["id"]
    assert detail["agent_runs"][0]["status"] == "ok"
    assert "Agent 规划（deepseek-ai/DeepSeek-V3）" in detail["log"][0]

    # 增加并发后：接口只改并发并通知协调者，不在请求内补派实验
    r = client.patch(f"/api/v1/goals/{g['id']}/concurrency", headers=h_admin1, json={"n": 2})
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["n"] == 2 and len(detail["live"]) == 1
    # 后台 tick 补位派发时，新实验采用规划里的方向并写入任务 Prompt
    from app.services.goals import run_tick

    with app.state.session_factory() as db:
        run_tick(db, settings=app.state.settings, transport=app.state.llm_transport)
    detail = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
    live = sorted(detail["live"], key=lambda x: x["serial"])
    assert len(live) == 2
    second = live[1]
    assert second["serial"] == 2
    # serial 2 -> 第 2 条 idea（学习率衰减，kind=2）
    assert second["kind"] == 2 and second["kind_name"] == "学习率衰减"
    assert "Agent 规划" in second["prompt_snapshot"] and "余弦退火" in second["prompt_snapshot"]
    assert "研究战略「学习率衰减」" in detail["log"][0]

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


def test_agent_plan_failure_is_logged_and_keeps_simulation(client, h_admin1, app, install_llm):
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

    # 规划失败后：增加并发只改并发并通知协调者（不补派、不调用模型），后台 tick 仍按内置轮换派发（不阻塞模拟）
    from app.services.goals import run_tick

    r = client.patch(f"/api/v1/goals/{g['id']}/concurrency", headers=h_admin1, json={"n": 2})
    assert r.status_code == 200, r.text
    assert r.json()["n"] == 2 and len(r.json()["live"]) == 1
    with app.state.session_factory() as db:
        run_tick(db, settings=app.state.settings, transport=app.state.llm_transport)
    detail = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
    live = sorted(detail["live"], key=lambda x: x["serial"])
    assert len(live) == 2
    assert live[1]["kind"] == (2 + 0) % 6
    assert "Agent 规划" not in live[1]["prompt_snapshot"]

    # 非 JSON 回复同样记为失败
    install_llm(lambda request: httpx.Response(200, json=chat_body("抱歉，我无法输出 JSON")))
    r = client.post(f"/api/v1/goals/{g['id']}/agent-plan", headers=h_admin1)
    assert r.status_code == 502 and "有效 JSON" in r.json()["detail"]

    # 终止后的目标不能再规划（终止在后台执行，等待完成）
    client.post(f"/api/v1/goals/{g['id']}/terminate", headers=h_admin1)
    for _ in range(100):
        if client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()["state"] == "已终止":
            break
        time.sleep(0.05)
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
    return "\n".join(str(m.get("content") or "") for m in json.loads(request.content)["messages"])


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

    data, _res, _messages = _call_json(llm, build, 6000, temperature=0, max_tokens=200)
    assert data == {"ok": True}
    assert len(calls) == 2 and limits[1] == max(384, limits[0] // 2)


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
        conn.execute(text(
            'CREATE TABLE agent_configs (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, base_url VARCHAR(500) NOT NULL, '
            'model VARCHAR(160) NOT NULL, api_key_enc TEXT NOT NULL, system_prompt TEXT NOT NULL, updated_at DATETIME)'
        ))
    init_schema(engine)
    cols = {c["name"] for c in inspect(engine).get_columns("conversation_drafts")}
    assert {"project_id", "context_summary", "summary_upto", "pending_question"} <= cols
    cfg_cols = {c["name"] for c in inspect(engine).get_columns("agent_configs")}
    assert {"context_tokens", "compact_ratio", "compact_keep_messages", "temperature", "max_output_tokens", "timeout_seconds", "max_retries"} <= cfg_cols
    init_schema(engine)  # 幂等
    with engine.connect() as conn:
        row = conn.execute(text("SELECT context_summary, summary_upto, pending_question FROM conversation_drafts WHERE id = 1")).one()
    assert row[0] is None and row[1] is None and row[2] is None


def test_draft_chat_streams_with_tools_and_errors(client, h_admin1, app, install_llm, enable_roles):
    configure_agent(client, h_admin1)
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        assert body["stream"] is True and body["model"] == "orbit-demo"
        # 调用参数来自用户配置的默认值
        assert body["temperature"] == 0.4 and body["max_tokens"] == 1600
        tool_names = {t["function"]["name"] for t in body["tools"]}
        assert {"update_profile", "ask_user"} <= tool_names
        # 每个工具都声明了 purpose 参数，便于模型说明调用目的
        for t in body["tools"]:
            props = t["function"]["parameters"]["properties"]
            assert "purpose" in props and props["purpose"]["type"] == "string", t["function"]["name"]
        if body["messages"][-1].get("role") == "tool":
            return _sse_response(*_sse_text("好的，已了解。请问研究对象是什么任务？"))
        return _sse_response(*_sse_tool("update_profile", {"名称": "声学实验项目 A", "purpose": "记录项目名称"}))

    install_llm(handler)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    events = _post_stream(client, h_admin1, d["id"], {"text": "名称：声学实验项目 A"})
    kinds = [e["type"] for e in events]
    assert "text" in kinds and "tool_call" in kinds and "tool_result" in kinds and kinds[-1] == "done"
    call_ev = next(e for e in events if e["type"] == "tool_call")
    assert call_ev["name"] == "update_profile" and call_ev["arguments"] == {"名称": "声学实验项目 A", "purpose": "记录项目名称"}
    assert call_ev["purpose"] == "记录项目名称"
    result_ev = next(e for e in events if e["type"] == "tool_result")
    assert result_ev["ok"] is True and "已记录：项目名称" in result_ev["summary"]
    assert result_ev["purpose"] == "记录项目名称"
    # 文本是逐段流式推送的，拼起来就是完整回复
    assert len([e for e in events if e["type"] == "text"]) >= 2
    streamed = "".join(e["delta"] for e in events if e["type"] == "text")
    assert streamed == "好的，已了解。请问研究对象是什么任务？"
    done = events[-1]
    assert done["draft"]["values"][0] == "声学实验项目 A"
    last = done["draft"]["messages"][-1]
    assert last["role"] == "assistant" and last["agent"]["model"] == "orbit-demo"
    assert "请问研究对象" in last["content"]
    assert "【新建项目】" in done["last_prompt"] and "名称：声学实验项目 A" in done["last_prompt"]
    assert "purpose" in done["last_prompt"]
    # 工具结果消息的前端展示信息里带上 purpose，刷新页面后仍能看到调用目的
    tool_ui = next(m["ui"] for m in done["draft"]["messages"] if m["role"] == "tool")
    assert tool_ui["purpose"] == "记录项目名称"
    # 第二轮请求带上了 assistant tool_calls 与 tool 结果
    msgs = calls[1]["messages"]
    tc_msg = next(m for m in msgs if m["role"] == "assistant" and m.get("tool_calls"))
    assert tc_msg["tool_calls"][0]["function"]["name"] == "update_profile"
    tool_msg = next(m for m in msgs if m["role"] == "tool")
    assert tool_msg["tool_call_id"] == "call_1" and "已记录" in tool_msg["content"]

    # 研究任务不再限定图像/声学：任意任务描述都可写入，后端自动匹配通用指标模板
    state = {"n": 0}

    def handler2(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        if state["n"] == 1:
            return _sse_response(*_sse_tool("update_profile", {"任务": "文本分类模型微调", "环境": "CPU · Python 3.11"}, call_id="call_2"))
        return _sse_response(*_sse_text("已了解你的需求。"))

    install_llm(handler2)
    events = _post_stream(client, h_admin1, d["id"], {"text": "做文本分类，CPU 环境"})
    results = [e for e in events if e["type"] == "tool_result"]
    assert len(results) == 1 and results[0]["ok"] is True and "已记录：研究任务、运行环境" in results[0]["summary"]
    done = events[-1]
    assert done["draft"]["values"][1] == "文本分类模型微调" and done["draft"]["values"][2] == "CPU · Python 3.11"

    # 上游失败 → 流式 error 事件带具体报错，不回退规则助手，也不写入字段
    install_llm(lambda request: httpx.Response(500, json={"error": {"message": "upstream down"}}))
    events = _post_stream(client, h_admin1, d["id"], {"text": "任务：CNN 图像分类"})
    assert events[-1]["type"] == "error"
    assert "HTTP 500" in events[-1]["error"] and "upstream down" in events[-1]["error"]
    assert not any(e["type"] == "done" for e in events)
    draft = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()
    assert draft["values"][1] == "文本分类模型微调"  # 失败调用不写入字段，保留此前已记录的任务
    assert all("已回退内置助手" not in (m.get("content") or "") for m in draft["messages"])
    # 非流式 /messages 同样直接报错（502 + 具体原因）
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/messages", headers=h_admin1, json={"text": "任务：CNN 图像分类"})
    assert r.status_code == 502 and "HTTP 500" in r.json()["detail"] and "upstream down" in r.json()["detail"]


def test_update_profile_supports_tests_and_training_rows(client, h_admin1, app, install_llm, enable_roles):
    """update_profile 支持结构化写入独立测试集与训练数据源（整体替换 / 追加更新 / 校验失败反馈）。"""
    configure_agent(client, h_admin1)
    calls: list[dict] = []
    state = {"step": 0}
    rows = [
        {"名称": "主训练集", "类别": "语音", "路径": "/data/train", "权重": 3, "来源": "本地目录"},
        {"名称": "增强集", "类别": "合成", "路径": "/data/aug", "权重": 1, "来源": "Agent 生成", "说明": "固定种子扩增"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if body["messages"][-1].get("role") != "tool":
            state["step"] += 1
            if state["step"] == 1:
                return _sse_response(*_sse_tool("update_profile", {
                    "purpose": "记录训练数据与测试集",
                    "训练集": rows,
                    "测试集": [{"名称": "噪声场景", "路径": "/data/test_noise"}],
                }, call_id="u1"))
            if state["step"] == 2:
                return _sse_response(*_sse_tool("update_profile", {
                    "purpose": "调整训练权重并更新测试集路径",
                    "追加训练集": [{"名称": "主训练集", "类别": "语音", "路径": "/data/train", "权重": 5}],
                    "测试集": [{"名称": "噪声场景", "路径": "/data/test_noise_v2"}],
                }, call_id="u2"))
            if state["step"] == 3:
                # 测试集目录与训练目录冲突 → 拒绝且不改动草稿
                return _sse_response(*_sse_tool("update_profile", {
                    "purpose": "尝试登记与训练目录冲突的测试集",
                    "测试集": [{"名称": "冲突测试", "路径": "/data/train"}],
                }, call_id="u3"))
            return _sse_response(*_sse_tool("update_profile", {
                "purpose": "尝试写入零权重训练数据",
                "训练集": [{"名称": "零权重", "类别": "语音", "路径": "/data/zero", "权重": 0}],
            }, call_id="u4"))
        return _sse_response(*_sse_text("已更新。"))

    install_llm(handler)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    events = _post_stream(client, h_admin1, d["id"], {"text": "训练目录 /data/train 权重 3，/data/aug 权重 1；测试集 /data/test_noise"})
    props = next(
        t["function"]["parameters"]["properties"] for t in calls[0]["tools"]
        if t["function"]["name"] == "update_profile"
    )
    assert {"测试集", "追加测试集", "训练集", "追加训练集"} <= set(props)
    assert "名称" in props["训练集"]["items"]["properties"] and "权重" in props["训练集"]["items"]["properties"]
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["ok"] is True and "已记录：训练集、测试集" in result["summary"]
    draft = events[-1]["draft"]
    assert draft["rows"] == [
        ["主训练集", "语音", "/data/train", 3.0, 0, ""],
        ["增强集", "合成", "/data/aug", 1.0, 1, "固定种子扩增"],
    ]
    assert draft["tests"] == [["噪声场景", "/data/test_noise", ""]]
    assert draft["values"][3] == "已登记训练目录，验证与测试集独立固定"

    events = _post_stream(client, h_admin1, d["id"], {"text": "主训练集权重改成 5，噪声测试集目录换成 /data/test_noise_v2"})
    # 下一轮请求的上下文里完整展示训练数据源（含来源与说明）和测试集
    ctx_prompt = calls[2]["messages"][0]["content"]
    assert "训练数据" in ctx_prompt and "测试集" in ctx_prompt
    assert "Agent 生成" in ctx_prompt and "固定种子扩增" in ctx_prompt and "噪声场景" in ctx_prompt
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["ok"] is True and "已记录：训练集、测试集" in result["summary"]
    draft = events[-1]["draft"]
    assert draft["rows"][0] == ["主训练集", "语音", "/data/train", 5.0, 0, ""]
    assert draft["rows"][1][3] == 1.0
    assert draft["tests"] == [["噪声场景", "/data/test_noise_v2", ""]]

    events = _post_stream(client, h_admin1, d["id"], {"text": "测试集用 /data/train"})
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["ok"] is False and "未采纳：测试集" in result["summary"] and "与训练数据目录相同" in result["summary"]
    draft = events[-1]["draft"]
    assert draft["tests"] == [["噪声场景", "/data/test_noise_v2", ""]]
    assert draft["rows"][0][3] == 5.0

    events = _post_stream(client, h_admin1, d["id"], {"text": "训练集只保留零权重数据"})
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["ok"] is False and "未采纳：训练集" in result["summary"] and "权重" in result["summary"]
    draft = events[-1]["draft"]
    assert len(draft["rows"]) == 2 and draft["rows"][0][3] == 5.0


def test_read_profile_tool_returns_draft_state(client, h_admin1, app, install_llm, enable_roles):
    """read_profile 只读返回当前草稿档案、训练数据源与独立测试集。"""
    configure_agent(client, h_admin1)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    r = client.put(
        f"/api/v1/projects/chat-drafts/{d['id']}/rows",
        headers=h_admin1,
        json={"rows": [
            ["主训练集", "语音", "/data/train", 3, 0, ""],
            ["增强集", "合成", "/data/aug", 1, 1, "固定种子扩增"],
        ]},
    )
    assert r.status_code == 200, r.text
    r = client.post(
        f"/api/v1/projects/chat-drafts/{d['id']}/tests",
        headers=h_admin1,
        json={"name": "噪声场景", "path": "/data/test_noise"},
    )
    assert r.status_code == 200, r.text

    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            params = next(
                t["function"]["parameters"] for t in body["tools"]
                if t["function"]["name"] == "read_profile"
            )
            props = params["properties"]
            assert "purpose" in props and props["purpose"]["type"] == "string"
            assert set(params.get("required", [])) <= {"purpose"}
            assert params.get("additionalProperties") is False
            return _sse_response(*_sse_tool("read_profile", {"purpose": "核对当前训练集与测试集"}, call_id="rp1"))
        last = body["messages"][-1]
        assert last.get("role") == "tool"
        data = json.loads(last["content"])
        assert data["kind"] == "new"
        assert data["字段顺序"] == ["名称", "任务", "环境", "数据", "指标", "约束"]
        assert data["档案"]["数据"] == "已登记训练目录，验证与测试集独立固定"
        assert data["档案"]["名称"] == ""
        assert data["已填字段数"] == 1 and data["是否齐全"] is False
        assert data["当前待补字段"] == "项目名称"
        rows = {x["路径"]: x for x in data["训练数据"]}
        assert rows["/data/train"]["名称"] == "主训练集" and rows["/data/train"]["来源"] == "本地目录"
        assert rows["/data/aug"]["来源"] == "Agent 生成" and rows["/data/aug"]["说明"] == "固定种子扩增"
        assert {"名称": "噪声场景", "路径": "/data/test_noise", "描述": "", "类型": "普通测试集", "kind": ""} in data["测试集"]
        return _sse_response(*_sse_text("已核对当前档案。"))

    install_llm(handler)
    events = _post_stream(client, h_admin1, d["id"], {"text": "现在训练集和测试集分别是什么？"})
    call_ev = next(e for e in events if e["type"] == "tool_call")
    assert call_ev["name"] == "read_profile" and call_ev["purpose"] == "核对当前训练集与测试集"
    result_ev = next(e for e in events if e["type"] == "tool_result")
    assert result_ev["ok"] is True and result_ev["purpose"] == "核对当前训练集与测试集"
    assert "训练目录" in result_ev["summary"] and "测试集" in result_ev["summary"]
    assert result_ev["summary"] == "已填 1/6 项 · 2 个训练目录 · 1 个测试集"
    done = events[-1]
    assert done["type"] == "done"
    tool_ui = next(
        m["ui"] for m in done["draft"]["messages"]
        if m["role"] == "tool" and m["ui"]["name"] == "read_profile"
    )
    assert tool_ui["label"] == "读取项目档案" and tool_ui["ok"] is True
    assert tool_ui["purpose"] == "核对当前训练集与测试集"
    assert "训练目录" in tool_ui["summary"]
    last_msg = done["draft"]["messages"][-1]
    assert last_msg["role"] == "assistant" and last_msg["content"] == "已核对当前档案。"
    assert len(calls) == 2


def test_draft_file_tools_use_remote_ssh_not_local(
    client, h_admin1, app, install_llm, enable_roles, tmp_path, monkeypatch,
):
    """草稿的文件工具一律经平台 SSH 在远端环境执行，不读取平台本机/用户本地磁盘。"""
    from types import SimpleNamespace

    from app.models import ConversationDraft
    from app.services import remote_ssh

    configure_agent(client, h_admin1)
    proj = tmp_path / "train_proj"
    proj.mkdir()
    (proj / "train.py").write_text("LOCAL-SECRET-SHOULD-NOT-BE-READ\n", encoding="utf-8")
    (proj / "config.yaml").write_text("epochs: 10\n", encoding="utf-8")
    from app.services import agent as agent_svc

    # 本地文件/命令工具已移除：草稿的文件工具只能经平台 SSH 在远端环境执行
    for name in (
        "_list_files_tool", "_read_file_tool", "_search_files_tool",
        "_write_file_tool", "_edit_file_tool", "_run_bash_tool",
    ):
        assert not hasattr(agent_svc, name)

    remote_files = {
        "/data/ref-project/train.py": b"def main():\n    print('remote-hello')\n",
        "/data/ref-project/config.yaml": b"epochs: 10\nlr: 0.001\n",
    }
    remote_calls: list[tuple] = []

    def fake_probe(target, **kwargs):
        remote_calls.append(("probe", target.host))
        return {
            "fingerprint": "SHA256:FP", "hostname": "node-01", "os": "Linux", "python": "Python 3.11",
            "gpus": [], "disk_free": "1T", "remote_root_writable": True, "reference_dir_exists": True,
            "activate_ok": True, "activate_error": "",
        }

    def fake_stat(target, path):
        remote_calls.append(("stat", target.host, path))
        return {"is_dir": True, "size": 0, "mtime": 1.0}

    def fake_listdir(target, path):
        remote_calls.append(("listdir", target.host, path))
        return [{"name": "train.py", "is_dir": False, "size": 34}, {"name": "config.yaml", "is_dir": False, "size": 22}]

    def fake_read_file(target, path, *, max_bytes=256 * 1024):
        remote_calls.append(("read_file", target.host, path))
        return remote_files[path]

    def fake_run(target, script, **kwargs):
        remote_calls.append(("run", target.host, script))
        return SimpleNamespace(stdout="/data/ref-project/train.py:1:def main():", stderr="", exit_code=0)

    monkeypatch.setattr(remote_ssh, "probe", fake_probe)
    monkeypatch.setattr(remote_ssh, "stat", fake_stat)
    monkeypatch.setattr(remote_ssh, "listdir", fake_listdir)
    monkeypatch.setattr(remote_ssh, "read_file", fake_read_file)
    monkeypatch.setattr(remote_ssh, "run", fake_run)

    r = client.post("/api/v1/training-envs", headers=h_admin1, json={
        "name": "A100 训练机", "host": "10.0.0.5", "port": 2222, "username": "trainer",
        "auth_type": "password", "password": "s3cret-pw!", "remote_root": "/data/orbit",
        "reference_dir": "/data/ref-project", "activate_cmd": "source /opt/env.sh", "max_parallel": 2,
    })
    assert r.status_code == 200, r.text
    env = r.json()

    # 1) 未配置运行环境：工具返回提示并提醒先配置/绑定环境，不读取本机文件
    def handler_unconfigured(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        last = body["messages"][-1]
        if last.get("role") == "tool":
            assert "LOCAL-SECRET-SHOULD-NOT-BE-READ" not in (last.get("content") or "")
            return _sse_response(*_sse_text("尚未配置环境，请先配置。"))
        return _sse_response(*_sse_tool("read_file", {"path": str(proj / "train.py")}, call_id="call_u1"))

    install_llm(handler_unconfigured)
    d0 = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    events_u = _post_stream(client, h_admin1, d0["id"], {"text": "读一下 train.py"})
    res_u = next(e for e in events_u if e["type"] == "tool_result")
    assert res_u["ok"] is False
    assert "尚未配置运行环境" in res_u["summary"]
    assert "configure_training_env" in res_u["summary"] and "bind_training_env" in res_u["summary"]
    assert not any(c[0] in ("listdir", "read_file", "run") for c in remote_calls)

    # 2) 绑定运行环境后：相对路径经 SSH 在远端参考工程目录执行
    draft = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft["id"])
        d.env_id = env["id"]
        db.commit()
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        state["n"] += 1
        assert any(t["function"]["name"] == "read_file" for t in body.get("tools", []))
        last = body["messages"][-1]
        content = last.get("content") or ""
        assert "LOCAL-SECRET-SHOULD-NOT-BE-READ" not in content
        if state["n"] == 1:
            return _sse_response(*_sse_tool("list_files", {"path": "."}, call_id="call_1"))
        if state["n"] == 2:
            assert last.get("role") == "tool" and "train.py" in content and "config.yaml" in content
            return _sse_response(*_sse_tool("search_files", {"query": "def main", "path": "."}, call_id="call_2"))
        if state["n"] == 3:
            assert last.get("role") == "tool" and "train.py" in content
            return _sse_response(*_sse_tool("read_file", {"path": "train.py"}, call_id="call_3"))
        assert last.get("role") == "tool" and "remote-hello" in content
        return _sse_response(*_sse_text("脚本入口是 main，config 里 lr=0.001。"))

    install_llm(handler)
    events = _post_stream(client, h_admin1, draft["id"], {"text": "分析一下现在的训练工程"})
    results = [e for e in events if e["type"] == "tool_result"]
    assert [r["name"] for r in results] == ["list_files", "search_files", "read_file"]
    assert all(r["ok"] for r in results)
    done = events[-1]
    assert done["type"] == "done" and done["draft"]["messages"][-1]["role"] == "assistant"
    assert "main" in done["draft"]["messages"][-1]["content"]
    remote_kinds = [c[0] for c in remote_calls]
    assert "listdir" in remote_kinds and "read_file" in remote_kinds and "run" in remote_kinds
    assert all(c[1] == "10.0.0.5" for c in remote_calls if len(c) > 1)


def test_draft_question_tool_pauses_and_resumes(client, h_admin1, app, install_llm, enable_roles):
    configure_agent(client, h_admin1)
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        last = body["messages"][-1]
        if last.get("role") == "tool" and last.get("tool_call_id") == "ask_1":
            return _sse_response(*_sse_text("明白了，研究对象是语音降噪。"))
        return _sse_response(*_sse_tool("ask_user", {
            "questions": [{
                "question": "这个项目主要处理什么任务？",
                "options": [
                    {"label": "CNN 图像分类", "description": "视觉任务"},
                    {"label": "语音降噪", "description": "声学任务"},
                ],
            }],
        }, call_id="ask_1"))

    install_llm(handler)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    events = _post_stream(client, h_admin1, d["id"], {"text": "帮我建个项目"})
    q = next(e for e in events if e["type"] == "question")
    assert q["question"] == "这个项目主要处理什么任务？" and len(q["options"]) == 2
    assert len(q["questions"]) == 1 and q["questions"][0]["question"] == "这个项目主要处理什么任务？"
    assert q["options"][1]["label"] == "语音降噪" and q["options"][1]["description"] == "声学任务"
    done = events[-1]
    assert done["type"] == "done" and done["pending_question"]["id"] == q["question_id"]
    assert done["pending_question"]["question"] == "这个项目主要处理什么任务？"
    assert done["pending_question"]["questions"][0]["question"] == "这个项目主要处理什么任务？"
    assert done["draft"]["pending_question"]["id"] == q["question_id"]
    assert done["draft"]["messages"][-1]["tool_calls"][0]["name"] == "ask_user"
    # 刷新草稿后仍能取到待回答问题
    reloaded = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()
    assert reloaded["pending_question"]["question"] == "这个项目主要处理什么任务？"

    # 用错误的 question_id 回答 → error，不触发模型调用
    bad = _post_stream(client, h_admin1, d["id"], {"answer": "语音降噪", "question_id": "wrong"})
    assert bad[-1]["type"] == "error" and "失效" in bad[-1]["error"]
    assert len(seen) == 1

    # 回答提问 → 续接对话并清除 pending_question
    events = _post_stream(client, h_admin1, d["id"], {"answer": "语音降噪", "question_id": q["question_id"]})
    assert any(e["type"] == "text" and "语音降噪" in e["delta"] for e in events)
    done = events[-1]
    assert done["type"] == "done" and done["pending_question"] is None
    assert done["draft"]["pending_question"] is None
    tool_msgs = [m for m in done["draft"]["messages"] if m["role"] == "tool"]
    assert tool_msgs[-1]["tool_call_id"] == "ask_1" and tool_msgs[-1]["content"] == "语音降噪"
    assert tool_msgs[-1]["ui"]["label"] == "提问回答"
    # 发给模型的续接消息里 tool 结果紧跟 assistant tool_calls
    msgs = seen[1]["messages"]
    idx = next(i for i, m in enumerate(msgs) if m["role"] == "assistant" and m.get("tool_calls"))
    assert msgs[idx]["tool_calls"][0]["id"] == "ask_1"
    assert msgs[idx + 1]["role"] == "tool" and msgs[idx + 1]["tool_call_id"] == "ask_1" and msgs[idx + 1]["content"] == "语音降噪"


def test_modify_draft_uses_llm_and_rejects_cross_domain(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="修改对话项目")  # 角色默认关闭 → 内置助手建项
    app.state.settings.llm_agents_enabled = True
    try:
        prompts_seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            prompt = _prompt_of(request)
            prompts_seen.append(prompt)
            if body["messages"][-1].get("role") == "tool":
                return _sse_response(*_sse_text("已处理，请确认。"))
            if "任务改成语音降噪" in prompt:
                return _sse_response(*_sse_tool("update_profile", {"任务": "语音降噪", "环境": "CPU 16 核"}, call_id="mc1"))
            return _sse_response(*_sse_tool("update_profile", {"环境": "CPU 16 核"}, call_id="mc2"))

        install_llm(handler)
        d = client.post(f"/api/v1/projects/{p['id']}/modify-drafts", headers=h_admin1).json()
        data = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/messages", headers=h_admin1, json={"text": "环境改成 CPU 16 核"}).json()
        assert "【修改项目】" in prompts_seen[0] and "项目原档案" in prompts_seen[0]
        assert data["values"][2] == "CPU 16 核"
        data = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/messages", headers=h_admin1, json={"text": "任务改成语音降噪"}).json()
        assert data["values"][1] == p["info"][1]  # 跨领域修改被拒绝
        tool_msgs = [m for m in data["messages"] if m["role"] == "tool"]
        assert "未采纳：研究任务" in tool_msgs[-1]["ui"]["summary"]
    finally:
        app.state.settings.llm_agents_enabled = False


def test_draft_context_auto_compaction(client, h_admin1, app, install_llm, enable_roles):
    # 上下文窗口、压缩触发比例与保留条数都由用户 Agent 配置决定
    configure_agent(client, h_admin1, context_tokens=12000, compact_keep_messages=2, compact_ratio=0.75)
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
        if body["messages"][-1].get("role") == "tool":
            return _sse_response(*_sse_text("好的，已收到名称。"))
        return _sse_response(*_sse_tool("update_profile", {"名称": "声学实验项目 A"}, call_id="cc1"))

    install_llm(handler)
    events = _post_stream(client, h_admin1, d["id"], {"text": "名称：声学实验项目 A"})
    assert any(e["type"] == "compaction" and "摘要：用户已确认" in e["summary"] for e in events)
    data = events[-1]["draft"]
    assert data["values"][0] == "声学实验项目 A"
    assert data["context_summary"] == "摘要：用户已确认项目名称为声学实验项目 A。"
    assert data["summary_upto"] == len(history) + 1 - 2  # 保留最近 2 条原文（含本轮用户消息）
    assert len(data["messages"]) == len(history) + 4  # 页面仍保留完整历史 + 用户消息 + tool 调用 + tool 结果 + 最终回复
    assert data["messages"][-1]["agent"].get("compacted") is True
    # 第一次调用是摘要，第二次是主对话第一轮（tool call），第三次是工具结果后的最终回复
    assert len(calls) == 3 and "对话压缩助手" in calls[0]["messages"][0]["content"]
    main = calls[1]["messages"]
    assert "【早前对话摘要】" in main[0]["content"] and "摘要：用户已确认" in main[0]["content"]
    assert sum(1 for m in main if m["role"] in ("user", "assistant")) == 2  # 2 条历史（本轮用户消息已在其中）


def test_create_goal_has_no_brief_and_does_not_call_llm(client, h_admin1, app, install_llm):
    """目标简报已移除：建目标不调用模型，响应不含 brief / prompt_snapshot / brief_generating。"""
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="目标简报移除项目")
    app.state.settings.llm_agents_enabled = True
    try:
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(_prompt_of(request))
            return httpx.Response(200, json=chat_body("不应被调用"))

        install_llm(handler)
        g = create_goal(client, h_admin1, p["id"], name="无简报目标", target=[96, None, None])
        assert calls == []
        for key in ("brief", "prompt_snapshot", "brief_generating"):
            assert key not in g, key
        with app.state.session_factory() as db:
            from app.models import AgentRun

            runs = db.scalars(
                select(AgentRun).where(AgentRun.goal_id == g["id"], AgentRun.kind == "goal_brief")
            ).all()
            assert runs == []
        # 已移除的简报路由不再存在
        assert client.get(f"/api/v1/goals/{g['id']}/brief/status", headers=h_admin1).status_code == 404
        assert client.post(f"/api/v1/goals/{g['id']}/brief/generate", headers=h_admin1).status_code == 404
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
            if "你在实验工作目录中工作" in prompt:
                return httpx.Response(200, json=chat_body("已检查工作目录，无需改动。"))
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
        assert "可选方向" in seen[0] and "几何增强" in seen[0] and "【协调者 → 执行者 Agent】" in seen[0]
        # 派发后会创建实验工作目录并调用执行者 Agent 在工作目录中实现改动
        ws_prompt = next(p for p in seen if "你在实验工作目录中工作" in p)
        assert "实验工作目录（唯一可写）" in ws_prompt and "训练工程目录（只读参考）" in ws_prompt
        assert live[0]["workspace"] and Path(live[0]["workspace"]).is_dir()
        assert (Path(live[0]["workspace"]) / "EXPERIMENT.md").is_file()
        assert live[0]["workspace_note"] == "已检查工作目录，无需改动。"
        with app.state.session_factory() as db:
            from app.models import AgentRun

            run = db.scalars(select(AgentRun).where(AgentRun.kind == "dispatch").order_by(AgentRun.id.desc())).first()
            assert run.status == "ok" and run.result["serial"] == 1 and run.result["idea"]["title"] == "通道剪枝"
            ws_run = db.scalars(select(AgentRun).where(AgentRun.kind == "workspace").order_by(AgentRun.id.desc())).first()
            assert ws_run is not None and ws_run.status == "ok" and ws_run.result["serial"] == 1

        # 上游失败：PATCH 并发只改并发并通知协调者，不调用协调者模型 → 200（不再 502、不补派实验）
        install_llm(lambda request: httpx.Response(500, json={"error": {"message": "coordinator down"}}))
        calls_before = len(seen)
        r = client.patch(f"/api/v1/goals/{g['id']}/concurrency", headers=h_admin1, json={"n": 2})
        assert r.status_code == 200, r.text
        assert len(seen) == calls_before  # 请求内没有任何模型调用
        detail = r.json()
        assert detail["n"] == 2 and len(detail["live"]) == 1 and detail["serial"] == 1
        assert "调整并发 1 → 2" == detail["log"][0]
        assert not any("协调者派发失败" in line for line in detail["log"])

        # 后台 tick 路径：按新并发补位，记录错误日志并跳过派发（不降级），5 秒内不重复请求
        from app.services import sim as sim_svc
        from app.services.goals import run_tick

        assert client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()["n"] == 2
        sim_svc._DISPATCH_BACKOFF.pop(g["id"], None)
        with app.state.session_factory() as db:
            run_tick(db, settings=app.state.settings, transport=app.state.llm_transport)
        detail = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
        assert len(detail["live"]) == 1 and detail["serial"] == 1
        assert detail["log"][0].startswith("协调者派发失败 #2（orbit-demo）· ") and "coordinator down" in detail["log"][0]
        with app.state.session_factory() as db:
            from app.models import AgentRun

            errors = db.scalars(select(AgentRun).where(AgentRun.kind == "dispatch", AgentRun.status == "error")).all()
            assert len(errors) == 1 and "coordinator down" in errors[0].error
        with app.state.session_factory() as db:
            run_tick(db, settings=app.state.settings, transport=app.state.llm_transport)
        with app.state.session_factory() as db:
            from app.models import AgentRun

            assert len(db.scalars(select(AgentRun).where(AgentRun.kind == "dispatch", AgentRun.status == "error")).all()) == 1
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
            if "你在实验工作目录中工作" in prompt:
                return httpx.Response(200, json=chat_body("已检查工作目录，无需改动。"))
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
        summary = next(s for s in report["sections"] if s["key"] == "summary")
        block = next(b for b in summary["blocks"] if b.get("type") == "agent_report")
        assert block["type"] == "agent_report" and block["lesson"] == "第一层剪枝 20% 延迟下降明显"
        assert block["model"] == "orbit-demo"

        with app.state.session_factory() as db:
            entry = db.scalars(select(KnowledgeEntry).where(KnowledgeEntry.goal_id == g["id"])).first()
            assert entry is not None and entry.content == "第一层剪枝 20% 延迟下降明显"
            run = db.scalars(select(AgentRun).where(AgentRun.kind == "experiment").order_by(AgentRun.id.desc())).first()
            assert run.status == "ok" and run.result["serial"] == 1 and run.result["status"] == exp.result
        detail = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
        assert any(line.startswith("执行者 Agent 回报 #1（orbit-demo）") for line in detail["log"])

        # 第二次实验：回报模型失败 → 报告仍在，但不生成 agent 章节，也不降级为模板经验；知识库与日志写明失败原因
        state = {"report": False}

        def flaky(request: httpx.Request) -> httpx.Response:
            prompt = _prompt_of(request)
            if "向协调者提交回报" in prompt:
                state["report"] = True
                return httpx.Response(502, json={"error": {"message": "report model down"}})
            if "你在实验工作目录中工作" in prompt:
                return httpx.Response(200, json=chat_body("已检查工作目录，无需改动。"))
            return _json_reply(DISPATCH_IDEA)

        install_llm(flaky)
        r = client.patch(f"/api/v1/goals/{g['id']}/concurrency", headers=h_admin1, json={"n": 2})
        assert r.status_code == 200 and r.json()["n"] == 2 and r.json()["live"] == []  # 不补派
        assert state["report"] is False  # PATCH 不调用任何模型
        # 实验完成后的自动补位会暂停到通知回合结束；本用例直接清掉窗口，让后台 tick 按新并发补位
        with app.state.session_factory() as db:
            from app.models import Goal as GoalModel

            db.get(GoalModel, g["id"]).dispatch_hold_until = None
            db.commit()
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
        assert report2["agent_report"] is None
        assert all(b.get("type") != "agent_report" for s in report2["sections"] for b in s.get("blocks", []))
        assert report2["experiment"]["result"] == exp2_result
        with app.state.session_factory() as db:
            entry2 = db.scalars(select(KnowledgeEntry).where(KnowledgeEntry.goal_id == g["id"], KnowledgeEntry.experiment_id == exp2_id)).first()
            # P0：回报失败的错误信息只留在 AgentRun / 日志，不作为知识库经验正文
            assert entry2 is not None and entry2.content
            assert not entry2.content.startswith("执行者 Agent 回报失败")
            assert "report model down" not in entry2.content
            failed = db.scalars(select(AgentRun).where(AgentRun.kind == "experiment", AgentRun.status == "error").order_by(AgentRun.id.desc())).first()
            assert failed is not None and "report model down" in failed.error
        detail = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
        assert any(line.startswith("执行者 Agent 回报失败 #2（orbit-demo）") and "report model down" in line for line in detail["log"])
    finally:
        app.state.settings.llm_agents_enabled = False


def test_delete_unfinished_draft(client, h_admin1, h_member1):
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    # 非所有者不能删除
    assert client.delete(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_member1).status_code == 404
    r = client.delete(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1)
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["id"] == d["id"]
    assert client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).status_code == 404
    listed = client.get("/api/v1/projects", headers=h_admin1).json()
    assert all(x["id"] != d["id"] for x in listed["drafts"])

    # 修改项目草稿：出现在草稿列表、重复点击复用同一条、同样可以删除
    p = create_project(client, h_admin1, name="草稿修改项目")
    md1 = client.post(f"/api/v1/projects/{p['id']}/modify-drafts", headers=h_admin1).json()
    md2 = client.post(f"/api/v1/projects/{p['id']}/modify-drafts", headers=h_admin1).json()
    assert md1["id"] == md2["id"]
    listed = client.get("/api/v1/projects", headers=h_admin1).json()
    row = next(x for x in listed["drafts"] if x["id"] == md1["id"])
    assert row["kind"] == "modify" and row["values"][0] == "草稿修改项目"
    r = client.delete(f"/api/v1/projects/chat-drafts/{md1['id']}", headers=h_admin1)
    assert r.status_code == 200
    assert client.get(f"/api/v1/projects/chat-drafts/{md1['id']}", headers=h_admin1).status_code == 404


def test_draft_stream_requires_context_tokens(client, h_admin1, app, install_llm, enable_roles):
    """旧配置没有上下文窗口时，对话/规划/启动等入口返回 409 并提示补全（不使用隐藏默认值）。"""
    configure_agent(client, h_admin1)
    with app.state.session_factory() as db:
        from app.models import AgentConfig

        cfg = db.scalars(select(AgentConfig)).first()
        cfg.context_tokens = None
        db.commit()
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/messages/stream", headers=h_admin1, json={"text": "你好"})
    assert r.status_code == 409 and "AGENT_NOT_CONFIGURED" in r.json()["detail"] and "上下文窗口" in r.json()["detail"]
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/messages", headers=h_admin1, json={"text": "你好"})
    assert r.status_code == 409 and "上下文窗口" in r.json()["detail"]
    # GET 配置不会伪造上下文窗口默认值
    cfg = client.get("/api/v1/me/agent-config", headers=h_admin1).json()
    assert cfg["context_tokens"] is None and cfg["context_ready"] is False and cfg["usage_ready"] is False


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
    assert "brief" not in g
    detail = client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1).json()
    assert "协调者指派" not in detail["log"][0] and "Agent 规划" not in detail["live"][0]["prompt_snapshot"]
    assert calls == []


def test_ask_user_multiple_questions(client, h_admin1, app, install_llm, enable_roles):
    """ask_user 一次可以提多个问题：SSE/pending_question 带 questions 数组，回答后整体回传给模型。"""
    configure_agent(client, h_admin1)
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        last = body["messages"][-1]
        if last.get("role") == "tool" and last.get("tool_call_id") == "ask_multi":
            return _sse_response(*_sse_text("明白了：文本分类任务，CPU 训练，不用自定义指标。"))
        return _sse_response(*_sse_tool("ask_user", {"purpose": "确认任务与训练环境", "questions": [
            {"question": "这个项目主要处理什么任务？", "options": [
                {"label": "文本分类", "description": "NLP 分类"},
                {"label": "语音降噪", "description": "声学任务"},
            ]},
            {"question": "你希望在什么硬件上训练？"},
            {"question": "是否需要自定义指标？", "options": [{"label": "是"}, {"label": "否"}]},
        ]}, call_id="ask_multi"))

    install_llm(handler)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    events = _post_stream(client, h_admin1, d["id"], {"text": "帮我建个项目"})
    q = next(e for e in events if e["type"] == "question")
    assert len(q["questions"]) == 3
    assert q["questions"][0]["question"] == "这个项目主要处理什么任务？" and len(q["questions"][0]["options"]) == 2
    assert q["questions"][1] == {"question": "你希望在什么硬件上训练？", "options": []}
    assert q["questions"][2]["question"] == "是否需要自定义指标？"
    # 兼容旧字段：第一个问题
    assert q["question"] == "这个项目主要处理什么任务？" and q["options"][0]["label"] == "文本分类"
    assert q["purpose"] == "确认任务与训练环境"
    done = events[-1]
    assert done["type"] == "done" and done["pending_question"]["id"] == q["question_id"]
    assert len(done["pending_question"]["questions"]) == 3
    assert done["pending_question"]["question"] == "这个项目主要处理什么任务？"
    assert done["pending_question"]["purpose"] == "确认任务与训练环境"
    reloaded = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()
    assert len(reloaded["pending_question"]["questions"]) == 3
    assert reloaded["pending_question"]["purpose"] == "确认任务与训练环境"

    # 超过 6 个问题只保留前 6 个
    def handler_many(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["messages"][-1].get("role") == "tool":
            return _sse_response(*_sse_text("收到。"))
        return _sse_response(*_sse_tool("ask_user", {"questions": [f"问题 {i}" for i in range(1, 9)]}, call_id="ask_many"))

    install_llm(handler_many)
    d_many = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    ev_many = _post_stream(client, h_admin1, d_many["id"], {"text": "多问几个"})
    q_many = next(e for e in ev_many if e["type"] == "question")
    assert [x["question"] for x in q_many["questions"]] == [f"问题 {i}" for i in range(1, 7)]

    # 回答（前端把多个答案合成一段文本）→ 作为 ask_user 的 tool 结果续接
    install_llm(handler)
    answer = "1. 这个项目主要处理什么任务？：文本分类\n2. 你希望在什么硬件上训练？：CPU\n3. 是否需要自定义指标？：否"
    events = _post_stream(client, h_admin1, d["id"], {"answer": answer, "question_id": q["question_id"]})
    text = "".join(e.get("delta", "") for e in events if e["type"] == "text")
    assert "明白了" in text and events[-1]["type"] == "done"
    done = events[-1]
    assert done["type"] == "done" and done["pending_question"] is None
    tool_msgs = [m for m in done["draft"]["messages"] if m["role"] == "tool"]
    assert tool_msgs[-1]["tool_call_id"] == "ask_multi" and tool_msgs[-1]["content"] == answer
    assert tool_msgs[-1]["ui"]["purpose"] == "确认任务与训练环境"
    assert seen[-1]["messages"][-1]["role"] == "tool" and seen[-1]["messages"][-1]["content"] == answer


def test_all_tools_declare_purpose_and_helper_fallbacks():
    from app.services.agent import DRAFT_TOOLS, WORKSPACE_TOOLS, _tool_purpose

    for tool in [*DRAFT_TOOLS, *WORKSPACE_TOOLS]:
        props = tool["function"]["parameters"]["properties"]
        assert "purpose" in props and props["purpose"]["type"] == "string", tool["function"]["name"]
    draft_names = {t["function"]["name"] for t in DRAFT_TOOLS}
    workspace_names = {t["function"]["name"] for t in WORKSPACE_TOOLS}
    assert "read_profile" in draft_names and "read_profile" not in workspace_names
    assert _tool_purpose({"purpose": "  查看日志  "}) == "查看日志"
    assert _tool_purpose({"description": "兼容说明"}) == "兼容说明"
    assert _tool_purpose({"purpose": "长" * 100}) == "长" * 80
    assert _tool_purpose({}) == ""
    assert _tool_purpose(None) == ""


def test_tool_round_limit_configurable(client, h_admin1, app, install_llm, enable_roles):
    """工具调用轮次上限由用户配置：达到上限报错并提示设置入口；0 表示不限制。"""
    configure_agent(client, h_admin1, max_tool_rounds=2)
    calls = {"n": 0}

    def always_tool(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return _sse_response(*_sse_tool("list_files", {"path": "."}, call_id=f"lf{calls['n']}"))

    install_llm(always_tool)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    events = _post_stream(client, h_admin1, d["id"], {"text": "看看目录"})
    assert events[-1]["type"] == "error"
    assert "已达到工具调用轮次上限（2）" in events[-1]["error"]
    assert "工具调用轮次上限" in events[-1]["error"] and "设为 0 表示不限制" in events[-1]["error"]
    assert calls["n"] == 2

    # 设为 0：连续 3 轮工具调用后仍可继续，直到模型给出最终回复
    configure_agent(client, h_admin1, max_tool_rounds=0)
    calls["n"] = 0

    def three_then_text(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] <= 3:
            return _sse_response(*_sse_tool("list_files", {"path": "."}, call_id=f"lf{calls['n']}"))
        return _sse_response(*_sse_text("查看完成。"))

    install_llm(three_then_text)
    d2 = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    events = _post_stream(client, h_admin1, d2["id"], {"text": "看看目录"})
    assert events[-1]["type"] == "done" and calls["n"] == 4
    text = "".join(e.get("delta", "") for e in events if e["type"] == "text")
    assert "查看完成" in text


def test_experiment_workspace_created_seeded_and_modified(client, h_admin1, app, install_llm, tmp_path):
    """每个实验由平台创建独立工作目录：从训练工程目录复制轻量代码/配置（只读参考）；未绑定运行环境时执行者 Agent 工具全部拒绝且不改本机文件。"""
    from app.models import AgentRun, Experiment
    from app.services.goals import run_tick

    train_dir = tmp_path / "train_project"
    (train_dir / "sub").mkdir(parents=True)
    (train_dir / "data").mkdir()
    (train_dir / "train.py").write_text("def main():\n    print('train')\n", encoding="utf-8")
    (train_dir / "config.yaml").write_text("lr: 0.001\nbatch: 32\n", encoding="utf-8")
    (train_dir / "sub" / "model.py").write_text("class Net:\n    pass\n", encoding="utf-8")
    (train_dir / "data" / "raw.bin").write_bytes(b"\x00\x01\x02")
    (train_dir / "weights.pt").write_bytes(b"not copied")
    (train_dir / "big.txt").write_text("x" * (200 * 1024), encoding="utf-8")
    (train_dir / ".hidden").write_text("skip", encoding="utf-8")

    configure_agent(client, h_admin1, workspace_root=str(train_dir))
    p = create_project(client, h_admin1, name="工作目录项目")
    g = create_goal(client, h_admin1, p["id"], name="工作目录目标", target=[99.9, None, None], concurrency=1)
    app.state.settings.llm_agents_enabled = True
    try:
        ws_state = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            prompt = _prompt_of(request)
            if "向协调者提交回报" in prompt:
                return _json_reply({"report": "当前未配置运行环境，未做改动。", "lesson": "先绑定运行环境", "next_step": "配置环境"})
            if "你在实验工作目录中工作" in prompt:
                ws_state["n"] += 1
                n = ws_state["n"]
                if n == 1:
                    return _sse_response(*_sse_tool("edit_file", {
                        "path": "config.yaml", "old_string": "lr: 0.001", "new_string": "lr: 0.002",
                    }, call_id="ws1"))
                if n == 2:
                    return _sse_response(*_sse_tool("write_file", {
                        "path": str(train_dir / "hack.py"), "content": "x = 1\n",
                    }, call_id="ws2"))
                if n == 3:
                    return _sse_response(*_sse_tool("write_file", {
                        "path": "../escape.txt", "content": "x = 1\n",
                    }, call_id="ws3"))
                if n == 4:
                    return _sse_response(*_sse_tool("write_file", {
                        "path": "notes/plan.md", "content": "# 计划\n- 学习率 0.002\n",
                    }, call_id="ws4"))
                if n == 5:
                    return _sse_response(*_sse_tool("run_bash", {
                        "command": "echo hacked > hacked.txt",
                    }, call_id="ws5"))
                return _sse_response(*_sse_text("当前尚未配置运行环境，未修改任何文件。"))
            assert "指派唯一实验改动" in prompt
            return _json_reply(DISPATCH_IDEA)

        install_llm(handler)
        r = client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1)
        assert r.status_code == 200, r.text
        live = r.json()["live"][0]
        ws = Path(live["workspace"])
        assert ws.is_dir() and ws == Path(app.state.settings.workspace_dir).resolve() / f"p{p['id']}" / f"g{g['id']}" / "exp-000001"
        assert live["workspace_note"] == "当前尚未配置运行环境，未修改任何文件。"
        # 轻量代码/配置被复制，数据、权重、大文件与隐藏文件不复制
        assert (ws / "train.py").read_text(encoding="utf-8").startswith("def main")
        assert (ws / "sub" / "model.py").is_file() and (ws / "sub" / "model.py").read_text(encoding="utf-8").startswith("class Net")
        assert not (ws / "data").exists() and not (ws / "weights.pt").exists() and not (ws / "big.txt").exists() and not (ws / ".hidden").exists()
        manifest = (ws / "EXPERIMENT.md").read_text(encoding="utf-8")
        assert "工作目录项目" in manifest and "通道剪枝" in manifest and "对第一层卷积剪掉 20% 通道" in manifest
        assert str(train_dir.resolve()) in manifest and "复制了 3 个文本/代码文件" in manifest and "跳过了 1 个超过" in manifest
        # 未绑定运行环境：执行者 Agent 不读取/修改平台本机文件，工具全部拒绝并提示先配置环境
        assert (ws / "config.yaml").read_text(encoding="utf-8") == "lr: 0.001\nbatch: 32\n"
        assert (train_dir / "config.yaml").read_text(encoding="utf-8") == "lr: 0.001\nbatch: 32\n"
        assert not (ws / "notes" / "plan.md").exists() and not (train_dir / "hack.py").exists()
        assert not (ws.parent / "escape.txt").exists() and not (ws / "hacked.txt").exists()
        ws_msgs = ws_state["n"]
        assert ws_msgs == 6
        # 暂停目标，避免实验完成后后台 tick 自动派发下一个实验（暂停在后台执行，等待完成）
        assert client.post(f"/api/v1/goals/{g['id']}/pause", headers=h_admin1).status_code == 200
        for _ in range(100):
            if client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()["state"] == "已暂停":
                break
            time.sleep(0.05)
        assert client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()["state"] == "已暂停"

        with app.state.session_factory() as db:
            for _ in range(60):
                run_tick(db, settings=app.state.settings, transport=app.state.llm_transport)
                exp = db.scalars(select(Experiment).where(Experiment.goal_id == g["id"])).first()
                if exp and exp.state == "completed":
                    break
            assert exp is not None and exp.state == "completed"
            exp_id = exp.id
            ws_run = db.scalars(select(AgentRun).where(AgentRun.kind == "workspace").order_by(AgentRun.id.desc())).first()
            assert ws_run is not None and ws_run.status == "ok"
            assert ws_run.result["files"] == [] and ws_run.result["rounds"] == 6
            assert "尚未配置运行环境" in (ws_run.prompt or "")
            assert "configure_training_env" in (ws_run.prompt or "")
            assert "bind_training_env" in (ws_run.prompt or "")

        report = client.get(f"/api/v1/experiments/{exp_id}/report", headers=h_admin1).json()
        assert report["experiment"]["workspace"] == str(ws)
        assert report["experiment"]["workspace_note"] == "当前尚未配置运行环境，未修改任何文件。"
        plan = next(s for s in report["sections"] if s["key"] == "plan")
        assert any(b["type"] == "p" and str(ws) in b["text"] for b in plan["blocks"])
        assert not any(b["type"] == "prompt" for b in plan["blocks"])
        run_sec = next(s for s in report["sections"] if s["key"] == "run")
        kv = next(b for b in run_sec["blocks"] if b["type"] == "kv")
        assert ["实验工作目录", str(ws)] in kv["rows"]
        assert f"cd {ws}" in next(b for b in run_sec["blocks"] if b["type"] == "code")["text"]
    finally:
        app.state.settings.llm_agents_enabled = False


def test_generic_domain_project_and_custom_metrics(client, h_admin1, app):
    """研究任务不再限定图像/声学：其他任务自动归为通用领域，并按用户写出的指标名自定义指标。"""
    from app.models import Experiment
    from app.services.goals import run_tick
    from app.services.projects import detect_domain, resolve_metrics

    assert detect_domain("CNN 图像分类") == 0 and detect_domain("语音降噪") == 1 and detect_domain("文本分类模型微调") == 2
    assert resolve_metrics(2, "准确率、困惑度、延迟") == (["准确率", "困惑度", "延迟"], [0, 1, 2])
    assert resolve_metrics(2, "ROUGE-L；BLEU") == (["ROUGE-L", "BLEU", "耗时 ms"], [0, 1])
    assert resolve_metrics(0, "准确率、F1、延迟") == (None, [0, 1, 2])
    assert resolve_metrics(1, "PESQ、STOI") == (None, [0, 1])

    configure_agent(client, h_admin1)  # 角色默认关闭 → 内置模板仿真（不访问模型）
    p = create_project(client, h_admin1, name="文本分类项目", task="文本分类模型微调", metrics="准确率、困惑度、延迟")
    assert p["domain"] == 2 and p["metric_names"] == ["准确率", "困惑度", "延迟"] and p["metric_keys"] == [0, 1, 2]
    g = create_goal(client, h_admin1, p["id"], name="提升文本分类效果", target=[0.95, None, None], concurrency=1)
    assert g["metric_names"] == ["准确率", "困惑度", "延迟"] and g["labels"] == ["准确率", "困惑度", "延迟"]
    assert "准确率" in g["desc"] and "F1" not in g["desc"]

    r = client.post(f"/api/v1/goals/{g['id']}/start", headers=h_admin1)
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["metric_names"] == ["准确率", "困惑度", "延迟"]
    live = detail["live"][0]
    assert live["workspace"] and (Path(live["workspace"]) / "EXPERIMENT.md").is_file()
    # 任务书与报告都使用用户自定义的指标名
    assert "准确率" in live["prompt_snapshot"] and "困惑度" in live["prompt_snapshot"]

    with app.state.session_factory() as db:
        for _ in range(80):
            run_tick(db, settings=app.state.settings, transport=None)
            exp = db.scalars(select(Experiment).where(Experiment.goal_id == g["id"])).first()
            if exp and exp.state == "completed":
                break
        assert exp is not None and exp.state == "completed"
        exp_id = exp.id

    report = client.get(f"/api/v1/experiments/{exp_id}/report", headers=h_admin1).json()
    assert report["metric_names"] == ["准确率", "困惑度", "延迟"]
    result_sec = next(s for s in report["sections"] if s["key"] == "result")
    table = next(b for b in result_sec["blocks"] if b["type"] == "metrics_table")
    assert [row[0] for row in table["rows"]] == ["准确率", "困惑度", "延迟"]
    # 第 3 个指标按越低越好处理（≤ 目标）
    assert table["rows"][2][4].startswith("≤ ") or table["rows"][2][4] == "—"
    curve = next(b for b in result_sec["blocks"] if b["type"] == "curve")
    assert curve["metric"] == "准确率"
    detail = client.get(f"/api/v1/goals/{g['id']}", headers=h_admin1).json()
    assert detail["metric_names"] == ["准确率", "困惑度", "延迟"]



@pytest.mark.parametrize("retries, replies, expected", [
    (0, [""], [("empty", 0, "skipped")]),
    (2, ["length", "length"], [("empty", 0, ""), ("start", 1, ""), ("empty", 1, "stopped")]),
    (1, ["", ""], [("empty", 0, ""), ("start", 1, ""), ("empty", 1, "exhausted")]),
    (2, ["", "error", "ok"], [
        ("empty", 0, ""), ("start", 1, ""), ("error", 1, ""), ("start", 2, ""), ("success", 2, ""),
    ]),
])
def test_empty_retry_observer(retries, replies, expected):
    events = []
    calls = []

    def handler(request):
        if calls:
            assert events[-1] == ("start", len(calls), retries, "")
        reply = replies[len(calls)]
        calls.append(reply)
        if reply == "error":
            return httpx.Response(503, text="private upstream response")
        body = chat_body("ok" if reply == "ok" else "")
        if reply == "length":
            body["choices"][0]["finish_reason"] = "length"
        return httpx.Response(200, json=body)

    client = LLMClient("https://x.example", "secret", "m", max_retries=retries,
                       backoff_seconds=0, transport=httpx.MockTransport(handler))
    stream = client.chat_stream([], on_empty_retry=lambda *args: events.append(args))
    if replies[-1] == "ok":
        assert list(stream)[-1][1]["content"] == "ok"
    else:
        with pytest.raises(LLMError):
            list(stream)
    assert calls == replies
    assert events == [(phase, n, retries, terminal) for phase, n, terminal in expected]


def test_empty_retry_observer_not_called_when_first_request_succeeds():
    """首次请求直接成功时不触发 on_empty_retry 回调。"""
    events = []
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json=chat_body("直接成功"))

    client = LLMClient("https://x.example", "secret", "m", max_retries=2,
                       backoff_seconds=0, transport=httpx.MockTransport(handler))
    done = [
        data
        for kind, data in client.chat_stream([], on_empty_retry=lambda *args: events.append(args))
        if kind == "done"
    ]
    assert done and done[0]["content"] == "直接成功"
    assert len(calls) == 1
    assert events == []


def test_empty_retry_observer_ignores_earlier_retryable_error():
    """首次空回复之前的普通错误不触发回调；计数与上限都相对真正的首次空回复。"""
    events = []
    calls = []

    def handler(request):
        reply = ["error", "", "ok"][len(calls)]
        calls.append(reply)
        if reply == "error":
            return httpx.Response(503, text="private upstream response")
        return httpx.Response(200, json=chat_body("ok" if reply == "ok" else ""))

    client = LLMClient("https://x.example", "secret", "m", max_retries=2,
                       backoff_seconds=0, transport=httpx.MockTransport(handler))
    stream = client.chat_stream([], on_empty_retry=lambda *args: events.append(args))
    assert list(stream)[-1][1]["content"] == "ok"
    assert calls == ["error", "", "ok"]
    # 第 1 次 503 不产生事件；第 2 次（下标 1）首次空回复起才计数：
    # limit = max_retries(2) - first_empty(1) = 1
    assert events == [
        ("empty", 0, 1, ""),
        ("start", 1, 1, ""),
        ("success", 1, 1, ""),
    ]


def test_empty_retry_observer_skipped_after_error_exhausts_budget():
    """先发生一次普通错误再空回复：剩余重试次数为 0 时首次空回复直接 skipped。"""
    events = []
    calls = []

    def handler(request):
        reply = ["error", ""][len(calls)]
        calls.append(reply)
        if reply == "error":
            return httpx.Response(503, text="private upstream response")
        return httpx.Response(200, json=chat_body(""))

    client = LLMClient("https://x.example", "secret", "m", max_retries=1,
                       backoff_seconds=0, transport=httpx.MockTransport(handler))
    with pytest.raises(LLMError) as ei:
        list(client.chat_stream([], on_empty_retry=lambda *args: events.append(args)))
    assert "空内容" in ei.value.message
    assert calls == ["error", ""]
    assert events == [("empty", 0, 0, "skipped")]


def test_llm_stream_empty_content_truncated_retries_once_without_observer():
    """finish_reason=length 的流式空回复即使未提供回调也只重试一次（思考链非确定），仍空则报错。"""
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=b'data: {"choices": [{"delta": {}, "finish_reason": "length"}]}\n\ndata: [DONE]\n\n',
        )

    client = LLMClient("https://x.example", "secret", "m", max_retries=2,
                       backoff_seconds=0, transport=httpx.MockTransport(handler))
    with pytest.raises(LLMError) as ei:
        list(client.chat_stream([]))
    assert "max_output_tokens" in ei.value.message
    # 截断空回复的重试上限是 1 次，不受 max_retries=2 影响
    assert len(calls) == 2


def test_draft_stream_emits_live_context_growth(client, h_admin1, app, install_llm, enable_roles):
    """草稿工具调用循环实时推送 context 事件，工具结果写入后立即增长。"""
    configure_agent(client, h_admin1)
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return _sse_response(*_sse_tool("read_profile", {"purpose": "核对档案"}, call_id="rp1"))
        return _sse_response(*_sse_text("已核对。"))

    install_llm(handler)
    events = _post_stream(client, h_admin1, d["id"], {"text": "核对一下当前档案"})
    assert events[-1]["type"] == "done"
    assert len(calls) == 2

    context_events = [e for e in events if e.get("type") == "context"]
    assert len(context_events) >= 2, [e.get("type") for e in events]
    for ev in context_events:
        usage = ev["context"]
        assert usage["configured"] is True
        assert usage["used"] == sum(p["tokens"] for p in usage["parts"])
        assert usage["percent"] == round(usage["used"] / usage["total"] * 100, 1)
        assert [p["key"] for p in usage["parts"]] == ["system", "tools", "context", "summary", "messages"]

    first, last = context_events[0]["context"], context_events[-1]["context"]
    assert last["used"] > first["used"]
    first_msg = next(p["tokens"] for p in first["parts"] if p["key"] == "messages")
    last_msg = next(p["tokens"] for p in last["parts"] if p["key"] == "messages")
    assert last_msg > first_msg

    types = [e["type"] for e in events]
    assert types.index("context") < types.index("tool_call")
    assert types[types.index("tool_result") + 1] == "context"
