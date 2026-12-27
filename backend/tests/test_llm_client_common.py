"""LLMClient 公共重试框架与深度思考请求体兼容层的单元测试。

用 httpx.MockTransport 同时驱动 ``chat`` 与 ``chat_stream``，验证两者共享的
重试 / 退避 / 降级 / observer 事件 / 错误现场行为一致；并验证集中后的
``thinking_extra`` / ``disable_thinking_body`` 语义与兼容入口。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from app.providers.llm import (
    LLMClient,
    LLMError,
    disable_thinking_body,
    thinking_extra,
)


def chat_body(content: str, model: str = "mock-model") -> dict:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
    }


def text_chunk(text: str) -> dict:
    return {"choices": [{"delta": {"content": text}, "finish_reason": None}]}


def stop_chunk() -> dict:
    return {"choices": [{"delta": {}, "finish_reason": "stop"}]}


def sse_response(*chunks: dict) -> httpx.Response:
    lines = [f"data: {json.dumps(chunk, ensure_ascii=False)}" for chunk in chunks]
    lines.append("data: [DONE]")
    body = ("\n\n".join(lines) + "\n\n").encode("utf-8")
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)


def _client(handler, **kwargs) -> LLMClient:
    kwargs.setdefault("max_retries", 1)
    kwargs.setdefault("backoff_seconds", 0)
    return LLMClient(
        "https://x.example/v1", "sk-secret", "primary",
        transport=httpx.MockTransport(handler), **kwargs,
    )


def _invoke(mode: str, client: LLMClient, observer=None, on_empty_retry=None):
    messages = [{"role": "user", "content": "hi"}]
    if mode == "chat":
        return client.chat(messages, observer=observer)
    return list(client.chat_stream(messages, observer=observer, on_empty_retry=on_empty_retry))


# ---------------------------------------------------------------- 重试框架
@pytest.mark.parametrize("mode", ["chat", "stream"])
@pytest.mark.parametrize("status", [429, 500])
def test_retryable_http_status_retries_exhausted(mode, status):
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status, json={"error": {"message": "upstream busy"}})

    events: list[tuple[str, dict]] = []
    client = _client(handler, max_retries=2)
    with pytest.raises(LLMError) as ei:
        _invoke(mode, client, observer=lambda event, data: events.append((event, data)))

    assert len(calls) == 3  # 首次 + max_retries(2)
    assert ei.value.status == status and ei.value.retryable is True
    assert f"HTTP {status}" in ei.value.message
    assert [name for name, _ in events] == ["attempt_start", "attempt_error"] * 3
    errors = [data for name, data in events if name == "attempt_error"]
    assert all(d["partial"] is False and d["status"] == status and d["retryable"] is True for d in errors)
    assert [data["attempt"] for data in errors] == [1, 2, 3]
    starts = [data for name, data in events if name == "attempt_start"]
    assert starts[0]["stream"] is (mode == "stream")
    assert starts[0]["url"].endswith("/chat/completions")
    assert len(ei.value.details["attempts"]) == 3
    assert ei.value.details["request"]["stream"] is (mode == "stream")
    accept = "text/event-stream" if mode == "stream" else "application/json"
    assert ei.value.details["request"]["headers"]["Accept"] == accept


@pytest.mark.parametrize("mode", ["chat", "stream"])
def test_retryable_timeout_retries_exhausted(mode):
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ReadTimeout("timed out", request=request)

    events: list[tuple[str, dict]] = []
    client = _client(handler, max_retries=1)
    with pytest.raises(LLMError) as ei:
        _invoke(mode, client, observer=lambda event, data: events.append((event, data)))

    assert len(calls) == 2
    assert ei.value.status is None and ei.value.retryable is True
    assert "超时" in ei.value.message
    assert [name for name, _ in events] == ["attempt_start", "attempt_error"] * 2
    errors = [data for name, data in events if name == "attempt_error"]
    assert all(d["status"] is None and d["retryable"] is True and d["partial"] is False for d in errors)
    assert ei.value.details["attempts"][0]["kind"] == "timeout"


@pytest.mark.parametrize("mode", ["chat", "stream"])
def test_success_emits_attempt_start_and_end(mode):
    def handler(request: httpx.Request) -> httpx.Response:
        if mode == "chat":
            return httpx.Response(200, json=chat_body("完成"))
        return sse_response(text_chunk("完成"), stop_chunk())

    events: list[tuple[str, dict]] = []
    client = _client(handler, max_retries=1)
    result = _invoke(mode, client, observer=lambda event, data: events.append((event, data)))

    if mode == "chat":
        assert result["content"] == "完成"
    else:
        assert result[-1][0] == "done" and result[-1][1]["content"] == "完成"
    assert [name for name, _ in events] == ["attempt_start", "attempt_end"]
    start = events[0][1]
    assert start["attempt"] == 1 and start["stream"] is (mode == "stream")
    assert start["headers"]["Authorization"] == "Bearer ***"
    end = events[1][1]
    assert end["attempt"] == 1 and end["ok"] is True
    assert end["response"]["content"] == "完成"
    assert isinstance(end["duration_ms"], int) and end["duration_ms"] >= 0
    dumped = json.dumps([data for _, data in events], ensure_ascii=False)
    assert "sk-secret" not in dumped


@pytest.mark.parametrize("mode", ["chat", "stream"])
def test_non_retryable_status_is_not_retried(mode):
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(400, json={"error": {"message": "bad request"}})

    events: list[tuple[str, dict]] = []
    client = _client(handler, max_retries=2)
    with pytest.raises(LLMError) as ei:
        _invoke(mode, client, observer=lambda event, data: events.append((event, data)))

    assert len(calls) == 1
    assert ei.value.status == 400 and ei.value.retryable is False
    assert [name for name, _ in events] == ["attempt_start", "attempt_error"]
    assert len(ei.value.details["attempts"]) == 1


@pytest.mark.parametrize("mode", ["chat", "stream"])
def test_empty_content_retries_then_succeeds(mode):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            if mode == "chat":
                return httpx.Response(200, json=chat_body("   "))
            return sse_response(stop_chunk())
        if mode == "chat":
            return httpx.Response(200, json=chat_body("恢复"))
        return sse_response(text_chunk("恢复"), stop_chunk())

    events: list[tuple[str, dict]] = []
    client = _client(handler, max_retries=1)
    result = _invoke(mode, client, observer=lambda event, data: events.append((event, data)))

    assert calls["n"] == 2
    if mode == "chat":
        assert result["content"] == "恢复"
    else:
        assert result[-1][0] == "done" and result[-1][1]["content"] == "恢复"
    assert [name for name, _ in events] == ["attempt_start", "attempt_error", "attempt_start", "attempt_end"]
    err = events[1][1]
    assert err["status"] is None and err["retryable"] is True and err["partial"] is False
    assert "空内容" in err["error"]


@pytest.mark.parametrize("mode", ["chat", "stream"])
def test_exhausted_retries_fall_back_to_next_model(mode):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read())
        seen.append(body["model"])
        if body["model"] == "primary":
            return httpx.Response(503, json={"error": {"message": "primary down"}})
        if mode == "chat":
            return httpx.Response(200, json=chat_body("from-backup", model=body["model"]))
        return sse_response(text_chunk("from-backup"), stop_chunk())

    events: list[tuple[str, dict]] = []
    client = _client(handler, max_retries=1, fallback_models=["backup"])
    result = _invoke(mode, client, observer=lambda event, data: events.append((event, data)))

    assert seen == ["primary", "primary", "backup"]
    assert [name for name, _ in events] == [
        "attempt_start", "attempt_error", "attempt_start", "attempt_error",
        "fallback", "attempt_start", "attempt_end",
    ]
    fallback = events[4][1]
    assert fallback["from"] == "primary" and fallback["to"] == "backup"
    starts = [data for name, data in events if name == "attempt_start"]
    assert [data["attempt"] for data in starts] == [1, 2, 3]
    if mode == "chat":
        assert result["content"] == "from-backup" and result["model"] == "backup"
    else:
        assert result[-1][1]["content"] == "from-backup" and result[-1][1]["model"] == "backup"


def test_stream_partial_output_stops_retry_and_marks_partial(monkeypatch):
    """流式已推送文本后失败：不再重试，attempt_error / attempts 摘要标记 partial。"""
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return sse_response(stop_chunk())

    def fake_consume(self, resp, model=None):
        yield "text", "部分输出"
        raise LLMError("上游临时失败", retryable=True)

    monkeypatch.setattr(LLMClient, "_consume_stream", fake_consume)
    events: list[tuple[str, dict]] = []
    client = _client(handler, max_retries=2)
    got: list[tuple[str, object]] = []
    with pytest.raises(LLMError) as ei:
        for kind, data in client.chat_stream(
            [{"role": "user", "content": "hi"}], observer=lambda event, payload: events.append((event, payload)),
        ):
            got.append((kind, data))

    assert got == [("text", "部分输出")]
    assert len(calls) == 1  # 已向调用方输出内容，不再重试
    assert [name for name, _ in events] == ["attempt_start", "attempt_error"]
    err = events[1][1]
    assert err["attempt"] == 1 and err["partial"] is True and err["retryable"] is True
    assert ei.value.details["attempts"][0]["partial"] is True


# ---------------------------------------------------------------- 深度思考请求体兼容
def test_thinking_extra_modes_and_config():
    assert thinking_extra("on") == {"enable_thinking": True}
    assert thinking_extra("off") == {"enable_thinking": False}
    assert thinking_extra("default") is None
    assert thinking_extra(None) is None
    assert thinking_extra(SimpleNamespace(enable_thinking=True)) == {"enable_thinking": True}
    assert thinking_extra(SimpleNamespace(enable_thinking=False)) == {"enable_thinking": False}
    assert thinking_extra(SimpleNamespace(enable_thinking=None)) is None
    assert thinking_extra(True) == {"enable_thinking": True}


def test_disable_thinking_body_merges_and_does_not_mutate():
    source = {"foo": "bar", "chat_template_kwargs": {"thinking": True, "enable_thinking": True}}
    nested = source["chat_template_kwargs"]
    out = disable_thinking_body(source)

    assert out["enable_thinking"] is False
    assert out["foo"] == "bar"
    assert out["chat_template_kwargs"] == {"thinking": True, "enable_thinking": False}
    # 原字典与其嵌套对象都不被修改，结果也不共享嵌套引用
    assert source == {"foo": "bar", "chat_template_kwargs": {"thinking": True, "enable_thinking": True}}
    assert out["chat_template_kwargs"] is not nested
    # chat_template_kwargs 为非 dict 时重建为仅含开关的新字典
    bad = {"chat_template_kwargs": "not-a-dict"}
    out2 = disable_thinking_body(bad)
    assert out2["chat_template_kwargs"] == {"enable_thinking": False}
    assert bad["chat_template_kwargs"] == "not-a-dict"
    assert disable_thinking_body(None) == {
        "enable_thinking": False, "chat_template_kwargs": {"enable_thinking": False},
    }


def test_thinking_compat_entries_delegate_to_central_helpers():
    from app.services import agent as agent_svc
    from app.services import llm_config

    cfg = SimpleNamespace(enable_thinking=True)
    assert llm_config._thinking_extra(cfg) == thinking_extra(cfg) == {"enable_thinking": True}
    assert agent_svc._thinking_extra(cfg) == {"enable_thinking": True}
    assert agent_svc._thinking_extra(SimpleNamespace(enable_thinking=None)) is None

    source = {"chat_template_kwargs": {"thinking": True}}
    expected = disable_thinking_body(source)
    assert llm_config._disable_thinking_body(source) == expected
    assert agent_svc._disable_thinking_body(source) == expected


# ---------------------------------------------------------------- HTTP 连接复用
def test_llm_client_reuses_single_httpx_client_across_chat_and_stream(monkeypatch):
    """同一 LLMClient 多次 chat()（含 chat_stream）复用一个底层 httpx.Client，close 不被调用。"""
    from app.providers import llm as llm_module

    created: list[httpx.Client] = []
    closed: list[httpx.Client] = []
    real_init = httpx.Client.__init__
    real_client_cls = llm_module.httpx.Client

    class TrackingClient(real_client_cls):
        def __init__(self, *args, **kwargs):
            real_init(self, *args, **kwargs)
            created.append(self)

        def close(self):
            closed.append(self)
            super().close()

    monkeypatch.setattr(llm_module.httpx, "Client", TrackingClient)

    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        body = json.loads(request.content or b"{}")
        if body.get("stream"):
            return sse_response(text_chunk("你好"), stop_chunk())
        return httpx.Response(200, json=chat_body("ok"))

    transport = httpx.MockTransport(handler)
    client = LLMClient("https://x.example/v1", "k", "m", max_retries=0, transport=transport)
    messages = [{"role": "user", "content": "hi"}]
    first = client.chat(messages)
    streamed = list(client.chat_stream(messages))
    second = client.chat(messages)
    underlying = client._get_client()

    assert first["content"] == "ok"
    assert streamed[-1][0] == "done" and streamed[-1][1]["content"] == "你好"
    assert second["content"] == "ok"
    assert len(calls) == 3
    # 只创建一个底层 httpx.Client，三次请求（非流式 + 流式 + 非流式）共用它
    assert len(created) == 1
    assert underlying is created[0]
    assert closed == []
    # 超时集中在复用的 client 上：read=timeout，connect=min(timeout, 10)
    assert underlying.timeout.read == 45.0
    assert underlying.timeout.connect == 10.0
    # 显式 close() 后连接关闭，且再次请求会自动重建（不返回已关闭的 client）
    client.close()
    assert closed == [underlying]
    assert underlying.is_closed
    assert client._client is None
    assert client.chat(messages)["content"] == "ok"
    assert len(created) == 2 and client._get_client() is created[1]
    client.close()
    client.close()  # 可重复调用
    assert closed == [underlying, created[1]]


def test_llm_client_default_uses_process_shared_http_client_pool(monkeypatch):
    """未注入 transport 时走进程级共享池：不同 LLMClient 实例复用同一个 httpx.Client。"""
    from app.providers import llm as llm_module

    pool = llm_module._SHARED_HTTP_CLIENTS
    pool.clear()
    real_client = llm_module.httpx.Client
    built: list[httpx.Client] = []

    def fake_client(*args, **kwargs):
        obj = real_client(*args, **kwargs)
        built.append(obj)
        return obj

    try:
        monkeypatch.setattr(llm_module.httpx, "Client", fake_client)
        first = LLMClient("https://x.example/v1", "k", "m", timeout=45.0, max_retries=0)
        second = LLMClient("https://x.example/v1", "k2", "m2", timeout=45.0, max_retries=0)
        shared_first = first._get_client()
        shared_second = second._get_client()
        assert shared_first is shared_second
        assert built == [shared_first]
        # 不同 timeout 配置不共用（连接池超时参数不同）
        other = LLMClient("https://x.example/v1", "k", "m", timeout=12.0, max_retries=0)
        other_client = other._get_client()
        assert other_client is not shared_first
        assert other.timeout == 12.0 and other_client.timeout.connect == 10.0
        # 实例 close() 不关闭共享池里的客户端（后续请求继续复用）
        first.close()
        assert not shared_first.is_closed
        assert second._get_client() is shared_first
        assert len(pool) == 2
        # 池清空（如服务 shutdown）后，旧 LLMClient 再次请求自动重建客户端
        llm_module.close_shared_http_clients()
        assert len(pool) == 0 and shared_first.is_closed and other_client.is_closed
        rebuilt = other._get_client()
        assert rebuilt is not shared_first and rebuilt is not other_client and not rebuilt.is_closed
        assert rebuilt is not shared_first and not rebuilt.is_closed
        assert len(pool) == 1
    finally:
        pool.clear()
