"""模型调用容错：指数退避 / Retry-After、备用模型降级。"""

import time
from types import SimpleNamespace

import httpx
import pytest

from app.providers.llm import (
    LLMClient,
    LLMError,
    parse_retry_after,
    retry_delay_seconds,
)
from app.services.agent import parse_fallback_models, resolve_options


def chat_body(content: str, model: str = "mock-model") -> dict:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
    }


def sse_body(content: str, model: str = "mock-model") -> bytes:
    lines = [
        f'data: {{"model": "{model}", "choices": [{{"delta": {{"content": "{content}"}}, "finish_reason": null}}]}}',
        f'data: {{"model": "{model}", "choices": [{{"delta": {{}}, "finish_reason": "stop"}}]}}',
        "data: [DONE]",
    ]
    return ("\n\n".join(lines) + "\n\n").encode("utf-8")


# ---------- 退避计算 ----------


def test_retry_delay_exponential_with_cap_and_jitter():
    d0 = retry_delay_seconds(0, 0.5)
    assert 0.5 <= d0 <= 0.5 * 1.25
    d2 = retry_delay_seconds(2, 0.5)
    assert 2.0 <= d2 <= 2.0 * 1.25
    capped = retry_delay_seconds(10, 0.5, cap=3.0)
    assert 3.0 <= capped <= 3.0 * 1.25


def test_retry_delay_honors_retry_after_and_zero_base():
    assert retry_delay_seconds(0, 0.0) == 0.0
    d = retry_delay_seconds(0, 0.0, retry_after=4.0)
    assert 4.0 <= d <= 4.0 * 1.25
    # Retry-After 封顶 60 秒
    huge = retry_delay_seconds(0, 0.0, retry_after=9999)
    assert 60.0 <= huge <= 60.0 * 1.25
    # Retry-After 小于指数退避时取较大值
    d2 = retry_delay_seconds(3, 0.5, retry_after=1.0)
    assert 4.0 <= d2 <= 4.0 * 1.25


def test_parse_retry_after_variants():
    assert parse_retry_after("3") == 3.0
    assert parse_retry_after(" 0 ") == 0.0
    assert parse_retry_after("") is None
    assert parse_retry_after("not-a-number") is None
    # HTTP 日期形式（过去时间 → 0）
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0


# ---------- 429 Retry-After 与退避 ----------


def test_429_retry_after_sleeps_at_least_required(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", lambda s: sleeps.append(s))
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"retry-after": "3"}, json={"error": {"message": "rate limited"}})
        return httpx.Response(200, json=chat_body("ok"))

    client = LLMClient(
        "https://x.example/v1", "k", "m", max_retries=1, backoff_seconds=0.5,
        transport=httpx.MockTransport(handler),
    )
    assert client.chat([{"role": "user", "content": "x"}])["content"] == "ok"
    assert calls["n"] == 2
    assert len(sleeps) == 1
    assert 3.0 <= sleeps[0] <= 3.0 * 1.25


def test_5xx_retries_with_exponential_backoff(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", lambda s: sleeps.append(s))
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] <= 2:
            return httpx.Response(503, json={"error": {"message": "busy"}})
        return httpx.Response(200, json=chat_body("ok"))

    client = LLMClient(
        "https://x.example/v1", "k", "m", max_retries=2, backoff_seconds=0.5,
        transport=httpx.MockTransport(handler),
    )
    assert client.chat([{"role": "user", "content": "x"}])["content"] == "ok"
    assert calls["n"] == 3
    assert len(sleeps) == 2
    assert 0.5 <= sleeps[0] <= 0.5 * 1.25
    assert 1.0 <= sleeps[1] <= 1.0 * 1.25


# ---------- 备用模型降级 ----------


def test_chat_falls_back_to_backup_model_after_retries_exhausted():
    seen_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read()
        import json

        model = json.loads(body)["model"]
        seen_models.append(model)
        if model == "primary":
            return httpx.Response(503, json={"error": {"message": "primary down"}})
        return httpx.Response(200, json=chat_body("from-backup", model=model))

    client = LLMClient(
        "https://x.example/v1", "k", "primary", max_retries=1, backoff_seconds=0,
        fallback_models=["backup-1", "backup-2"],
        transport=httpx.MockTransport(handler),
    )
    res = client.chat([{"role": "user", "content": "x"}])
    assert res["content"] == "from-backup"
    assert res["model"] == "backup-1"
    # 主模型重试 1 次（共 2 次）后降级到 backup-1，一次成功
    assert seen_models == ["primary", "primary", "backup-1"]


def test_chat_fallback_skips_non_retryable_errors():
    seen_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        model = json.loads(request.read())["model"]
        seen_models.append(model)
        return httpx.Response(401, json={"error": {"message": "invalid api key"}})

    client = LLMClient(
        "https://x.example/v1", "k", "primary", max_retries=2, backoff_seconds=0,
        fallback_models=["backup-1"],
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(LLMError) as ei:
        client.chat([{"role": "user", "content": "x"}])
    assert ei.value.status == 401
    assert seen_models == ["primary"]


def test_chat_fallback_skips_context_length_errors():
    seen_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        model = json.loads(request.read())["model"]
        seen_models.append(model)
        return httpx.Response(400, json={"error": {"message": "maximum context length exceeded"}})

    client = LLMClient(
        "https://x.example/v1", "k", "primary", max_retries=1, backoff_seconds=0,
        fallback_models=["backup-1"],
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(LLMError) as ei:
        client.chat([{"role": "user", "content": "x"}])
    assert seen_models == ["primary"]
    assert "maximum context length" in ei.value.message


def test_chat_all_models_fail_reports_models_tried():
    seen_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        model = json.loads(request.read())["model"]
        seen_models.append(model)
        return httpx.Response(502, json={"error": {"message": "bad gateway"}})

    client = LLMClient(
        "https://x.example/v1", "k", "primary", max_retries=1, backoff_seconds=0,
        fallback_models=["backup-1"],
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(LLMError) as ei:
        client.chat([{"role": "user", "content": "x"}])
    assert seen_models == ["primary", "primary", "backup-1", "backup-1"]
    assert ei.value.details["model"] == "backup-1"
    assert ei.value.details["models_tried"] == ["primary", "backup-1"]
    assert len(ei.value.details["attempts"]) == 4


def test_chat_observer_numbers_attempts_continuously_across_fallback():
    events: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        model = json.loads(request.read())["model"]
        if model == "primary":
            return httpx.Response(429, json={"error": {"message": "rate limited"}})
        return httpx.Response(200, json=chat_body("ok", model=model))

    client = LLMClient(
        "https://x.example/v1", "k", "primary", max_retries=1, backoff_seconds=0,
        fallback_models=["backup-1"],
        transport=httpx.MockTransport(handler),
    )
    client.chat([{"role": "user", "content": "x"}], observer=lambda e, d: events.append((e, d)))
    starts = [d for e, d in events if e == "attempt_start"]
    assert [d["attempt"] for d in starts] == [1, 2, 3]
    assert [d["model"] for d in starts] == ["primary", "primary", "backup-1"]
    fallbacks = [d for e, d in events if e == "fallback"]
    assert fallbacks and fallbacks[0]["from"] == "primary" and fallbacks[0]["to"] == "backup-1"
    ends = [d for e, d in events if e == "attempt_end"]
    assert ends and ends[0]["model"] == "backup-1"


def test_chat_stream_falls_back_to_backup_model():
    seen_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.read())
        seen_models.append(body["model"])
        if body["model"] == "primary":
            return httpx.Response(503, json={"error": {"message": "primary down"}})
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=sse_body("流式备用", model=body["model"]),
        )

    client = LLMClient(
        "https://x.example/v1", "k", "primary", max_retries=1, backoff_seconds=0,
        fallback_models=["backup-1"],
        transport=httpx.MockTransport(handler),
    )
    out = list(client.chat_stream([{"role": "user", "content": "x"}]))
    text = "".join(d for k, d in out if k == "text")
    done = [d for k, d in out if k == "done"]
    assert text == "流式备用"
    assert done and done[0]["model"] == "backup-1"
    assert seen_models == ["primary", "primary", "backup-1"]


# ---------- 配置解析 ----------


def test_parse_fallback_models_normalizes_and_dedupes():
    assert parse_fallback_models("a, b，c; a\n b", primary="a") == ["b", "c"]
    assert parse_fallback_models("", primary="a") == []
    assert parse_fallback_models(None) == []
    assert parse_fallback_models(["x", "y", "x"]) == ["x", "y"]
    assert parse_fallback_models(",".join(f"m{i}" for i in range(9))) == ["m0", "m1", "m2", "m3", "m4"]


def test_resolve_options_reads_fallback_models():
    settings = SimpleNamespace(
        llm_timeout_seconds=45.0, llm_sim_timeout_seconds=20.0, llm_max_retries=1,
    )
    cfg = SimpleNamespace(
        context_tokens=32000, compact_model=None, compact_ratio=None, compact_keep_messages=None,
        temperature=None, max_output_tokens=None, timeout_seconds=None, sim_timeout_seconds=None,
        max_retries=None, max_tool_rounds=None, model="primary", fallback_models="backup-1, backup-2, primary",
    )
    opts = resolve_options(cfg, settings)
    assert opts["fallback_models"] == ["backup-1", "backup-2"]
    cfg.fallback_models = None
    assert resolve_options(cfg, settings)["fallback_models"] == []
