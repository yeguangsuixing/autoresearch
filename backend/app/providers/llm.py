"""OpenAI-compatible Chat Completions provider.

Works with any service exposing ``POST {base_url}/chat/completions`` such as
SiliconFlow, OpenRouter, DeepSeek, DashScope compatible mode, Ark, BigModel,
Moonshot or a local Ollama instance. Network access goes through httpx, which
honours HTTP_PROXY / HTTPS_PROXY from the environment by default.
"""

import json
import re
import time
from collections.abc import Callable

import httpx

DEFAULT_TIMEOUT = 45.0
RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


class LLMError(Exception):
    """Raised when the upstream model service fails or returns an unusable body."""

    def __init__(self, message: str, *, status: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.message = message
        self.status = status
        self.retryable = retryable


# Providers word "prompt exceeds the context window" differently; these hints cover
# the common OpenAI-compatible gateways (SiliconFlow, OpenRouter, DeepSeek, DashScope,
# Ollama, vLLM, Azure, ...), English and Chinese.
CONTEXT_LENGTH_HINTS = (
    "context length", "context_length", "context window", "context window is", "maximum context",
    "max context", "too many tokens", "token limit", "reduce the length", "prompt is too long",
    "input is too long", "exceeds the maximum", "maximum number of tokens", "prompt too long",
    "上下文长度", "上下文超", "超出上下文", "超过最大长度", "超出最大", "token 数量超过", "输入过长",
)


def is_context_length_error(err: Exception) -> bool:
    """True when the provider rejected the request because the prompt exceeded the model window."""
    status = getattr(err, "status", None)
    if status is not None and status not in (400, 413, 422):
        return False
    text = str(getattr(err, "message", err)).lower()
    return any(h in text for h in CONTEXT_LENGTH_HINTS)


class EmptyContentError(LLMError):
    """An otherwise valid completion without text or tool calls."""


def empty_content_error(finish_reason=None) -> LLMError:
    """构造「空回复」错误：被 max_tokens 截断的不重试，其余按上游偶发处理、允许重试。

    个别 OpenAI 兼容网关会在模型停止但未产出文本、或中转丢包时返回空 content；
    这类失败重发同一请求通常即可恢复，因此标记 retryable，交给 chat() /
    chat_stream() 的重试循环处理（次数来自 Agent 配置的 max_retries，默认 1）。
    """
    reason = str(finish_reason or "").strip().lower()
    if reason == "length":
        return EmptyContentError(
            "模型返回了空内容：输出被截断（finish_reason=length，已达 max_tokens 上限），"
            "请调大 max_output_tokens 后重试",
            retryable=False,
        )
    return EmptyContentError("模型返回了空内容（上游偶发空回复，已按可重试处理）", retryable=True)


def chat_url(base_url: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def redact_headers(headers: dict | None) -> dict:
    """复制请求头并脱敏凭证类字段（Authorization / api-key / x-api-key）。"""
    out: dict = {}
    for key, value in (headers or {}).items():
        low = str(key).strip().lower()
        if low in ("authorization", "api-key", "x-api-key"):
            text = str(value or "")
            out[key] = "Bearer ***" if text.lower().startswith("bearer ") else "***"
        else:
            out[key] = value
    return out


def _emit_observer(observer, event: str, data: dict) -> None:
    """调用请求观测回调；回调自身异常一律吞掉，绝不影响模型请求。"""
    if observer is None:
        return
    try:
        observer(event, data)
    except Exception:  # noqa: BLE001
        pass


def _error_text(resp: httpx.Response) -> str:
    try:
        data = resp.json()
    except Exception:
        text = (resp.text or "").strip()
        return text[:300] if text else f"HTTP {resp.status_code}"
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])[:300]
        if isinstance(err, str) and err:
            return err[:300]
        for key in ("detail", "message", "msg"):
            if data.get(key):
                return str(data[key])[:300]
    return json.dumps(data, ensure_ascii=False)[:300]


IMAGE_PLACEHOLDER = "[图片]"


def content_text(content) -> str:
    """把消息 content 归一化成纯文本。

    兼容字符串、OpenAI 内容块数组（``[{"type": "text", "text": ...},
    {"type": "image_url", "image_url": {"url": ...}}]``）。图片块不展开 base64，
    只输出 ``[图片]`` 占位，供摘要 / 日志 / 标题等纯文本场景降级使用。
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if item.get("type") == "image_url" or item.get("image_url") is not None:
                    parts.append(IMAGE_PLACEHOLDER)
                elif item.get("text") is not None:
                    parts.append(str(item["text"]))
                elif item.get("content") is not None:
                    parts.append(content_text(item.get("content")))
        return "".join(parts)
    if isinstance(content, dict):
        if content.get("type") == "image_url" or content.get("image_url") is not None:
            return IMAGE_PLACEHOLDER
        if content.get("text") is not None:
            return str(content["text"])
        return ""
    return "" if content is None else str(content)


def content_blocks(text: str, images: list[dict] | None = None) -> list[dict]:
    """构造 OpenAI 内容块数组：文本块 + 若干 ``image_url`` 图片块（data URL 或 http URL）。"""
    blocks: list[dict] = [{"type": "text", "text": str(text or "")}]
    for image in images or []:
        if not isinstance(image, dict):
            continue
        url = str(image.get("url") or "").strip()
        if not url:
            continue
        detail = str(image.get("detail") or "").strip()
        image_url: dict = {"url": url}
        if detail:
            image_url["detail"] = detail
        blocks.append({"type": "image_url", "image_url": image_url})
    return blocks


def user_message_content(text_value, images: list[dict] | None = None):
    """组装 user 消息的 content：无图片时保持纯字符串（兼容所有上游），有图片时输出内容块数组。"""
    text = content_text(text_value)
    if not images:
        return text
    return content_blocks(text, images)


def sanitize_messages_for_log(messages) -> list:
    """脱敏用于日志/追踪的消息列表：把内联图片 data URL 替换为短占位，避免把 base64 写进数据库。"""
    out: list = []
    for msg in messages or []:
        if not isinstance(msg, dict):
            out.append(msg)
            continue
        item = dict(msg)
        content = item.get("content")
        if isinstance(content, list):
            blocks = []
            for block in content:
                if isinstance(block, dict) and (
                    block.get("type") == "image_url" or block.get("image_url") is not None
                ):
                    image_url = block.get("image_url")
                    url = image_url.get("url") if isinstance(image_url, dict) else str(image_url or "")
                    mime = ""
                    if url.startswith("data:") and ";" in url:
                        mime = url[5:url.find(";")]
                    blocks.append({
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime or 'image'};base64,<省略图片数据>"},
                    })
                else:
                    blocks.append(block)
            item["content"] = blocks
        out.append(item)
    return out


def sanitize_payload_for_log(payload: dict) -> dict:
    """复制请求体并脱敏 messages 中的内联图片，供 LLMRequestLog 落库。"""
    if not isinstance(payload, dict):
        return {}
    out = dict(payload)
    if isinstance(out.get("messages"), list):
        out["messages"] = sanitize_messages_for_log(out["messages"])
    return out


def reasoning_text(value) -> str:
    """从 OpenAI 兼容的思考字段（reasoning_content / reasoning / thinking）提取纯文本。

    值可能是字符串，也可能是 list/dict（如 [{"type": "text", "text": "..."}]、{"content": "..."}），
    无法提取时返回空字符串，绝不影响正文与工具调用解析。
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(reasoning_text(item) for item in value)
    if isinstance(value, dict):
        for key in ("text", "thinking", "reasoning_content", "reasoning", "content", "value", "summary", "delta"):
            if value.get(key) is not None:
                got = reasoning_text(value.get(key))
                if got:
                    return got
        return ""
    return ""


def delta_reasoning(obj) -> str:
    """从 delta / message 对象提取思考文本：兼容 reasoning_content / reasoning / thinking。"""
    if not isinstance(obj, dict):
        return ""
    for key in ("reasoning_content", "reasoning", "thinking"):
        if key in obj:
            text = reasoning_text(obj.get(key))
            if text:
                return text
    return ""


def parse_json_object(text: str) -> dict:
    raw = (text or "").strip()
    if not raw:
        raise LLMError("模型返回了空内容")
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", raw, re.S)
    if fence:
        raw = fence.group(1).strip()
    candidates = [raw]
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        candidates.append(raw[start:end + 1])
    for cand in candidates:
        try:
            data = json.loads(cand)
        except Exception:
            continue
        if isinstance(data, dict):
            return data
    raise LLMError("模型未返回有效 JSON：" + raw[:120].replace("\n", " "))


class LLMClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = 1,
        backoff_seconds: float = 0.5,
        extra_body: dict | None = None,
        transport: httpx.BaseTransport | None = None,
        http_client: httpx.Client | None = None,
    ):
        self.base_url = (base_url or "").strip()
        self.api_key = api_key or ""
        self.model = model or ""
        self.timeout = float(timeout or DEFAULT_TIMEOUT)
        self.max_retries = max(0, int(max_retries))
        self.backoff_seconds = max(0.0, float(backoff_seconds))
        self.extra_body = dict(extra_body or {})
        self.transport = transport
        self.http_client = http_client

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _post(self, url: str, payload: dict) -> httpx.Response:
        timeout = httpx.Timeout(self.timeout, connect=min(self.timeout, 10.0))
        if self.http_client is not None:
            return self.http_client.post(url, json=payload, headers=self._headers(), timeout=timeout)
        with httpx.Client(timeout=timeout, transport=self.transport, trust_env=True) as client:
            return client.post(url, json=payload, headers=self._headers())

    def chat(
        self,
        messages: list[dict],
        *,
        temperature: float = 0.4,
        max_tokens: int = 1200,
        response_format: dict | None = None,
        observer: Callable[[str, dict], None] | None = None,
    ) -> dict:
        payload: dict = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if response_format:
            payload["response_format"] = response_format
        if self.extra_body:
            payload.update(self.extra_body)
        url = chat_url(self.base_url)
        last_error: LLMError | None = None
        for attempt in range(self.max_retries + 1):
            attempt_no = attempt + 1
            started_at = time.perf_counter()
            _emit_observer(observer, "attempt_start", {
                "attempt": attempt_no, "url": url, "headers": redact_headers(self._headers()),
                "payload": payload, "stream": False,
            })
            try:
                resp = self._post(url, payload)
            except httpx.TimeoutException as exc:
                last_error = LLMError(f"请求超时（{self.timeout:.0f}s）：{exc}", retryable=True)
            except httpx.HTTPError as exc:
                last_error = LLMError(f"网络错误：{exc}", retryable=True)
            else:
                if resp.status_code < 400:
                    try:
                        parsed = self._parse(resp)
                    except LLMError as exc:
                        last_error = exc
                    else:
                        _emit_observer(observer, "attempt_end", {
                            "attempt": attempt_no, "ok": True, "response": parsed,
                            "duration_ms": int((time.perf_counter() - started_at) * 1000),
                        })
                        return parsed
                else:
                    last_error = LLMError(
                        f"HTTP {resp.status_code}：{_error_text(resp)}",
                        status=resp.status_code,
                        retryable=resp.status_code in RETRYABLE_STATUS,
                    )
            _emit_observer(observer, "attempt_error", {
                "attempt": attempt_no, "ok": False, "error": last_error.message,
                "status": getattr(last_error, "status", None),
                "retryable": bool(getattr(last_error, "retryable", False)),
                "partial": False,
                "duration_ms": int((time.perf_counter() - started_at) * 1000),
            })
            if attempt < self.max_retries and last_error.retryable:
                if self.backoff_seconds:
                    time.sleep(self.backoff_seconds * (attempt + 1))
                continue
            break
        assert last_error is not None
        raise last_error

    def _yield_json_completion(self, data):
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise LLMError("响应格式异常：缺少 choices")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        if not isinstance(message, dict):
            raise LLMError("响应格式异常：缺少 choices[0].message")
        text = content_text(message.get("content"))
        reasoning = delta_reasoning(message)
        tool_calls: list[dict] = []
        for i, tc in enumerate(message.get("tool_calls") or []):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") or {}
            if not isinstance(fn, dict) or not fn.get("name"):
                continue
            tool_calls.append({
                "id": str(tc.get("id") or f"call_{i + 1}"),
                "name": str(fn["name"]),
                "arguments": str(fn.get("arguments") or "{}"),
            })
        if not text.strip() and not tool_calls:
            raise empty_content_error(choices[0].get("finish_reason"))
        if reasoning:
            yield "reasoning", reasoning
        if text:
            yield "text", text
        yield "done", {
            "content": text,
            "tool_calls": tool_calls,
            "reasoning": reasoning,
            "model": str(data.get("model") or self.model),
            "finish_reason": choices[0].get("finish_reason"),
        }

    def _consume_stream(self, resp: httpx.Response):
        """解析一次流式响应：逐段产出 ("text", delta)，最后产出 ("done", 汇总)。

        兼容 SSE（text/event-stream）与部分中转站忽略 stream=true 直接返回 JSON 的情况。
        """
        if resp.status_code >= 400:
            try:
                resp.read()
            except Exception:
                pass
            raise LLMError(
                f"HTTP {resp.status_code}：{_error_text(resp)}",
                status=resp.status_code,
                retryable=resp.status_code in RETRYABLE_STATUS,
            )
        ctype = (resp.headers.get("content-type") or "").lower()
        if "application/json" in ctype:
            try:
                data = resp.json()
            except Exception:
                raise LLMError("响应不是合法 JSON：" + (resp.text or "")[:120])
            yield from self._yield_json_completion(data)
            return
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        calls: dict[int, dict] = {}
        model = self.model
        finish_reason = None
        usage: dict = {}
        saw_data = False
        for raw_line in resp.iter_lines():
            line = raw_line.decode("utf-8", "replace").strip() if isinstance(raw_line, bytes) else str(raw_line).strip()
            if not line or line.startswith(":") or not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if not data_str:
                continue
            if data_str == "[DONE]":
                saw_data = True
                break
            try:
                chunk = json.loads(data_str)
            except Exception:
                continue
            saw_data = True
            if not isinstance(chunk, dict):
                continue
            if chunk.get("error"):
                err = chunk["error"]
                msg = err.get("message") if isinstance(err, dict) else str(err)
                raise LLMError(f"流式响应错误：{str(msg)[:300]}")
            if chunk.get("model"):
                model = str(chunk["model"])
            # 捕获流末尾的 usage 统计（stream_options.include_usage 与不支持的网关均兼容）
            if chunk.get("usage") and isinstance(chunk["usage"], dict):
                usage = chunk["usage"]
            choices = chunk.get("choices")
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                continue
            choice = choices[0]
            if choice.get("finish_reason"):
                finish_reason = choice.get("finish_reason")
            delta = choice.get("delta") or choice.get("message") or {}
            if not isinstance(delta, dict):
                continue
            reasoning_delta = delta_reasoning(delta)
            if reasoning_delta:
                reasoning_parts.append(reasoning_delta)
                yield "reasoning", reasoning_delta
            text = content_text(delta.get("content"))
            if text:
                content_parts.append(text)
                yield "text", text
            for tc in delta.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                idx = tc.get("index", 0)
                if not isinstance(idx, int):
                    idx = 0
                slot = calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if tc.get("id"):
                    slot["id"] = str(tc["id"])
                fn = tc.get("function") or {}
                if isinstance(fn, dict):
                    if fn.get("name") and not slot["name"]:
                        slot["name"] = str(fn["name"])
                    if fn.get("arguments"):
                        slot["arguments"] += str(fn["arguments"])
        if not saw_data:
            # 个别网关会忽略 stream=true 直接返回完整 JSON 响应
            data = None
            try:
                resp.read()
                data = resp.json()
            except Exception:
                data = None
            if isinstance(data, dict) and data.get("choices"):
                yield from self._yield_json_completion(data)
                return
        content = "".join(content_parts)
        reasoning = "".join(reasoning_parts)
        tool_calls = [
            {
                "id": calls[i]["id"] or f"call_{i + 1}",
                "name": calls[i]["name"],
                "arguments": calls[i]["arguments"] or "{}",
            }
            for i in sorted(calls)
            if calls[i]["name"]
        ]
        if not content.strip() and not tool_calls:
            raise empty_content_error(finish_reason)
        yield "done", {
            "content": content,
            "tool_calls": tool_calls,
            "reasoning": reasoning,
            "model": model,
            "finish_reason": finish_reason,
            "usage": usage,
        }

    def _stream_once(self, url: str, payload: dict):
        timeout = httpx.Timeout(self.timeout, connect=min(self.timeout, 10.0))
        headers = self._headers()
        headers["Accept"] = "text/event-stream"
        client: httpx.Client | None = None
        if self.http_client is not None:
            ctx = self.http_client.stream("POST", url, json=payload, headers=headers, timeout=timeout)
        else:
            client = httpx.Client(timeout=timeout, transport=self.transport, trust_env=True)
            ctx = client.stream("POST", url, json=payload, headers=headers)
        try:
            with ctx as resp:
                yield from self._consume_stream(resp)
        finally:
            if client is not None:
                client.close()

    def chat_stream(
        self,
        messages: list[dict],
        *,
        tools: list[dict] | None = None,
        temperature: float = 0.4,
        max_tokens: int = 1200,
        on_empty_retry: Callable[[str, int, int, str], None] | None = None,
        observer: Callable[[str, dict], None] | None = None,
    ):
        """流式调用（支持 function calling）。

        逐段产出 ("text", delta)；结束时产出 ("done", {"content", "tool_calls", "model", "finish_reason"})；
        失败抛出 LLMError（只对尚未输出任何文本且可重试的错误重试）。
        """
        payload: dict = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            # 主动请求上游在流末尾回传 usage 统计（OpenAI 兼容；不支持该字段的中转站会忽略）
            "stream_options": {"include_usage": True},
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if self.extra_body:
            payload.update(self.extra_body)
        url = chat_url(self.base_url)
        last_error: LLMError | None = None
        # Count only requests actually made after the first empty completion.
        first_empty: int | None = None
        for attempt in range(self.max_retries + 1):
            attempt_no = attempt + 1
            started_at = time.perf_counter()
            if first_empty is not None and on_empty_retry:
                on_empty_retry("start", attempt - first_empty, self.max_retries - first_empty, "")
            started = False
            stream_headers = self._headers()
            stream_headers["Accept"] = "text/event-stream"
            _emit_observer(observer, "attempt_start", {
                "attempt": attempt_no, "url": url, "headers": redact_headers(stream_headers),
                "payload": payload, "stream": True,
            })
            try:
                for kind, data in self._stream_once(url, payload):
                    if kind == "reasoning":
                        if data:
                            # 已向调用方推送过思考内容：后续失败不再重试，避免重复推送
                            started = True
                            yield "reasoning", data
                    elif kind == "text":
                        if data:
                            started = True
                            yield "text", data
                    elif kind == "done":
                        if first_empty is not None and on_empty_retry:
                            on_empty_retry("success", attempt - first_empty, self.max_retries - first_empty, "")
                        _emit_observer(observer, "attempt_end", {
                            "attempt": attempt_no, "ok": True, "response": data,
                            "duration_ms": int((time.perf_counter() - started_at) * 1000),
                        })
                        yield "done", data
                return
            except LLMError as exc:
                last_error = exc
            except httpx.TimeoutException as exc:
                last_error = LLMError(f"请求超时（{self.timeout:.0f}s）：{exc}", retryable=True)
            except httpx.HTTPError as exc:
                last_error = LLMError(f"网络错误：{exc}", retryable=True)
            _emit_observer(observer, "attempt_error", {
                "attempt": attempt_no, "ok": False, "error": last_error.message,
                "status": getattr(last_error, "status", None),
                "retryable": bool(getattr(last_error, "retryable", False)),
                "partial": bool(started),
                "duration_ms": int((time.perf_counter() - started_at) * 1000),
            })
            stop = started or attempt >= self.max_retries or not last_error.retryable
            empty = isinstance(last_error, EmptyContentError)
            if empty and first_empty is None:
                first_empty = attempt
            if first_empty is not None and on_empty_retry:
                count = attempt - first_empty
                outcome = "empty" if empty else "error"
                terminal = ""
                if stop:
                    if count == 0:
                        terminal = "skipped"
                    elif attempt >= self.max_retries and last_error.retryable and not started:
                        terminal = "exhausted"
                    else:
                        terminal = "stopped"
                on_empty_retry(outcome, count, self.max_retries - first_empty, terminal)
            if stop:
                break
            if self.backoff_seconds:
                time.sleep(self.backoff_seconds * (attempt + 1))
        assert last_error is not None
        raise last_error

    def _parse(self, resp: httpx.Response) -> dict:
        try:
            data = resp.json()
        except Exception:
            raise LLMError("响应不是合法 JSON：" + (resp.text or "")[:120])
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise LLMError("响应格式异常：缺少 choices")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        if not isinstance(message, dict):
            raise LLMError("响应格式异常：缺少 choices[0].message")
        text = content_text(message.get("content"))
        if not text.strip():
            raise empty_content_error(choices[0].get("finish_reason"))
        return {
            "content": text,
            "reasoning": delta_reasoning(message),
            "model": str(data.get("model") or self.model),
            "usage": data.get("usage") or {},
            "finish_reason": choices[0].get("finish_reason"),
        }

    def chat_json(
        self,
        messages: list[dict],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1500,
    ) -> tuple[dict, dict]:
        try:
            res = self.chat(messages, temperature=temperature, max_tokens=max_tokens, response_format={"type": "json_object"})
        except LLMError as exc:
            text = str(exc).lower()
            if exc.status in (400, 422) and "response_format" in text:
                res = self.chat(messages, temperature=temperature, max_tokens=max_tokens)
            else:
                raise
        return parse_json_object(res["content"]), res
