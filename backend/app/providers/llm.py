"""OpenAI-compatible Chat Completions provider.

Works with any service exposing ``POST {base_url}/chat/completions`` such as
SiliconFlow, OpenRouter, DeepSeek, DashScope compatible mode, Ark, BigModel,
Moonshot or a local Ollama instance. Network access goes through httpx, which
honours HTTP_PROXY / HTTPS_PROXY from the environment by default.
"""

import atexit
import json
import random
import re
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

DEFAULT_TIMEOUT = 45.0
RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}
# 单次退避等待上限与上游 Retry-After 的封顶（秒）
MAX_BACKOFF_SECONDS = 30.0
MAX_RETRY_AFTER_SECONDS = 60.0
# 共享连接池（进程级）的客户端数量上限：按 timeout 配置分组，
# 每组的 httpx.Client 被多个 LLMClient 实例复用，避免每次请求重建 TCP/TLS 连接
HTTP_CLIENT_POOL_LIMIT = 8


def _close_quietly(client) -> None:
    try:
        client.close()
    except Exception:  # noqa: BLE001 关闭失败不影响调用方
        pass


class _SharedHTTPClientPool:
    """进程级 httpx.Client 缓存：按 timeout 配置复用 keep-alive 连接池。

    LLMClient 实例在 Agent 调用里是“每次请求新建、用完丢弃”的（llm_config.sim_agent /
    get_agent_client 等），实例级复用意义有限；因此默认创建的 httpx.Client 统一放进进程级
    缓存，使同一 timeout 配置的多次 LLM 请求复用同一个连接池（httpx 连接池按
    scheme/host/port 分桶，同一 base_url 的 TCP/TLS 连接得以保持）。

    - 只缓存默认构造（transport is None）的客户端；注入的 transport（如测试的
      MockTransport）始终由各 LLMClient 自建、close() 时关闭，不会跨实例共享；
    - 线程安全；容量满了按最久未用淘汰并关闭；进程退出时 atexit 统一关闭。
    """

    def __init__(self, limit: int = HTTP_CLIENT_POOL_LIMIT):
        self._limit = max(1, int(limit))
        self._lock = threading.Lock()
        self._clients: OrderedDict[tuple, httpx.Client] = OrderedDict()

    @staticmethod
    def _key(timeout: httpx.Timeout | None, verify: bool = True) -> tuple:
        # httpx.Timeout 字段均可哈希（float | None），作为缓存键稳定；
        # verify 也进入缓存键，避免“跳过证书校验”和“严格校验”共用同一个连接池
        base = (None,) if timeout is None else tuple(
            getattr(timeout, name) for name in ("connect", "read", "write", "pool")
        )
        return (*base, bool(verify))

    def acquire(self, client_factory: Callable[[], httpx.Client],
                timeout: httpx.Timeout | None, *, verify: bool = True) -> httpx.Client:
        key = self._key(timeout, verify)
        evicted: httpx.Client | None = None
        with self._lock:
            client = self._clients.get(key)
            if client is not None and not getattr(client, "is_closed", False):
                self._clients.move_to_end(key)
                return client
            client = client_factory()
            self._clients[key] = client
            self._clients.move_to_end(key)
            while len(self._clients) > self._limit:
                _, evicted = self._clients.popitem(last=False)
        if evicted is not None:
            _close_quietly(evicted)
        return client

    def clear(self) -> None:
        with self._lock:
            clients = list(self._clients.values())
            self._clients.clear()
        for client in clients:
            _close_quietly(client)

    def __len__(self) -> int:
        with self._lock:
            return len(self._clients)


# 进程级共享连接池；LLMClient.close() 仅释放实例自建/注入的 transport 客户端，
# 不会关闭共享池里的客户端（供后续请求继续复用）
_SHARED_HTTP_CLIENTS = _SharedHTTPClientPool()
atexit.register(_SHARED_HTTP_CLIENTS.clear)


def close_shared_http_clients() -> None:
    """关闭并清空进程级共享 httpx.Client 缓存（服务 shutdown / 测试清理用）。

    之后仍有请求时 LLMClient 会按需重新创建客户端，不影响后续调用。
    """
    _SHARED_HTTP_CLIENTS.clear()


def parse_retry_after(value) -> float | None:
    """解析 Retry-After 响应头（秒数或 HTTP 日期），返回需要等待的秒数；无法解析返回 None。"""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    try:
        target = parsedate_to_datetime(text)
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        return max(0.0, (target - datetime.now(timezone.utc)).total_seconds())
    except Exception:  # noqa: BLE001
        return None


def retry_delay_seconds(attempt: int, base: float, *, retry_after: float | None = None,
                        cap: float = MAX_BACKOFF_SECONDS) -> float:
    """指数退避 + 抖动（0~25%）。

    attempt 从 0 开始：base、2×base、4×base… 封顶 cap；上游返回 Retry-After 时至少等待
    其要求的秒数（封顶 MAX_RETRY_AFTER_SECONDS）。base 为 0 且无 Retry-After 时返回 0。
    """
    delay = max(0.0, float(base or 0.0)) * (2 ** max(0, int(attempt)))
    delay = min(delay, max(0.0, float(cap)))
    if retry_after is not None and retry_after > 0:
        delay = max(delay, min(float(retry_after), MAX_RETRY_AFTER_SECONDS))
    if delay <= 0:
        return 0.0
    return delay + random.uniform(0.0, delay * 0.25)


class LLMError(Exception):
    """Raised when the upstream model service fails or returns an unusable body."""

    def __init__(self, message: str, *, status: int | None = None, retryable: bool = False,
                 details: dict | None = None, retry_after: float | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.retryable = retryable
        self.retry_after = retry_after
        # 保留完整失败现场（请求体、响应状态/头/体、每次重试记录等），供事故日志分析；不包含 API Key。
        self.details: dict = dict(details or {})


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


# 截断（finish_reason=length）空回复允许重试的上限：思考模型的 reasoning 长度非确定，
# 同类截断重发一次有概率生成正文；仍不允许自动降级到备用模型（见 _should_fallback）。
MAX_LENGTH_EMPTY_RETRIES = 1


def empty_content_error(finish_reason=None, *, details: dict | None = None) -> LLMError:
    """构造「空回复」错误：被 max_tokens 截断的允许有限重试，其余按上游偶发处理、允许重试。

    个别 OpenAI 兼容网关会在模型停止但未产出文本、或中转丢包时返回空 content；
    这类失败重发同一请求通常即可恢复，因此标记 retryable，交给 chat() /
    chat_stream() 的重试循环处理（次数来自 Agent 配置的 max_retries，默认 1）。
    finish_reason=length 只说明本次输出预算被耗尽（对思考模型常是 reasoning 过长），
    允许同模型最多重试 MAX_LENGTH_EMPTY_RETRIES 次；重试仍为空时直接报错，不降级。
    """
    reason = str(finish_reason or "").strip().lower()
    info = dict(details or {})
    info.setdefault("kind", "empty_content")
    info.setdefault("finish_reason", reason or None)
    if reason == "length":
        return EmptyContentError(
            "模型返回了空内容：输出被截断（finish_reason=length，已达 max_tokens 上限），"
            "请调大 max_output_tokens 后重试",
            retryable=True,
            details=info,
        )
    return EmptyContentError(
        "模型返回了空内容（上游偶发空回复，已按可重试处理）", retryable=True, details=info,
    )


def chat_url(base_url: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def thinking_extra(mode_or_cfg) -> dict | None:
    """生成“深度思考开关”的请求体扩展字段（全后端唯一实现）。

    接受以下入参：
    - 模式字符串 "default" / "on" / "off"（见 llm_config.thinking_mode_of）；
    - 带 ``enable_thinking`` 属性的 Agent 配置对象（None=模型默认，True=开启，False=关闭）；
    - None 或布尔值。
    default（或未配置）返回 None，表示不向请求体写入该字段。
    """
    if isinstance(mode_or_cfg, str):
        mode = mode_or_cfg.strip().lower()
        if mode == "on":
            return {"enable_thinking": True}
        if mode == "off":
            return {"enable_thinking": False}
        return None
    if isinstance(mode_or_cfg, bool):
        return {"enable_thinking": mode_or_cfg}
    val = getattr(mode_or_cfg, "enable_thinking", None)
    return None if val is None else {"enable_thinking": bool(val)}


def disable_thinking_body(extra_body: dict | None) -> dict:
    """构造“关闭深度思考”的请求体扩展字段。

    同时写顶层 enable_thinking 与嵌套 chat_template_kwargs.enable_thinking：
    部分 OpenAI 兼容网关只识别 chat_template_kwargs 里的开关，会忽略顶层字段，
    只发顶层时模型仍开启深度思考，思考内容挤占输出会导致压缩摘要为空/失败。
    已有的 chat_template_kwargs 其它模板变量（如 thinking 等）原样保留；
    不修改传入字典及其嵌套对象。
    """
    body = dict(extra_body or {})
    body["enable_thinking"] = False
    raw_ctk = body.get("chat_template_kwargs")
    ctk = dict(raw_ctk) if isinstance(raw_ctk, dict) else {}
    ctk["enable_thinking"] = False
    body["chat_template_kwargs"] = ctk
    return body


def redact_headers(headers: dict | None) -> dict:
    """复制请求头并脱敏凭证类字段（Authorization / api-key / x-api-key）。"""
    out: dict = {}
    for key, value in (headers or {}).items():
        low = str(key).strip().lower()
        if low in ("authorization", "api-key", "x-api-key", "cookie", "set-cookie"):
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


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _safe_payload(payload: dict) -> dict:
    """请求体脱敏副本（内联图片 data URL 替换为占位），用于错误现场保存。"""
    try:
        out = sanitize_payload_for_log(payload)
        if isinstance(out.get("tools"), list):
            out["tools"] = json.loads(json.dumps(out["tools"], ensure_ascii=False, default=str))
        return out
    except Exception:
        return {"model": str(payload.get("model") or ""), "messages_count": len(payload.get("messages") or [])}


def _response_snapshot(resp: httpx.Response, *, limit: int = 16000) -> dict:
    """响应快照：状态码、响应头、正文（截断），供 429/空回复等事故分析。"""
    out: dict = {"status_code": resp.status_code}
    try:
        out["headers"] = redact_headers(dict(resp.headers))
    except Exception:
        out["headers"] = {}
    body = ""
    try:
        body = resp.text or ""
    except Exception:
        try:
            raw = resp.content or b""
            body = raw.decode("utf-8", "replace")
        except Exception:
            body = ""
    out["body_text"] = body[:limit]
    if len(body) > limit:
        out["body_truncated"] = True
        out["body_length"] = len(body)
    try:
        parsed = resp.json()
        dumped = json.dumps(parsed, ensure_ascii=False, default=str)
        if len(dumped) <= limit:
            out["body_json"] = parsed
        else:
            out["body_json_truncated"] = True
    except Exception:
        pass
    return out


def _attempt_summary(attempt_no: int, started_at: str, duration_ms: int, error: LLMError,
                     *, partial: bool = False) -> dict:
    details = dict(getattr(error, "details", {}) or {})
    out = {
        "attempt": attempt_no,
        "started_at": started_at,
        "duration_ms": duration_ms,
        "error": error.message,
        "error_type": type(error).__name__,
        "status": getattr(error, "status", None),
        "retryable": bool(getattr(error, "retryable", False)),
        "kind": str(details.get("kind") or ""),
        "partial": bool(partial),
    }
    if isinstance(details.get("response"), dict):
        out["response"] = details["response"]
    for key in ("finish_reason", "model", "usage", "error_object", "raw_tail", "response_json"):
        if details.get(key) is not None:
            out[key] = details[key]
    return out


def _request_details(base_url: str, model: str, url: str, payload: dict, *, stream: bool,
                     headers: dict | None = None) -> dict:
    return {
        "url": url,
        "base_url": base_url,
        "model": model,
        "stream": bool(stream),
        "headers": redact_headers(headers or {}),
        "payload": _safe_payload(payload),
    }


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
        fallback_models: list[str] | None = None,
        max_backoff_seconds: float = MAX_BACKOFF_SECONDS,
        fallback_targets: list[dict] | None = None,
        model_targets: dict | None = None,
        routing_context: dict | None = None,
        verify_tls: bool = True,
    ):
        self.base_url = (base_url or "").strip()
        self.api_key = api_key or ""
        self.model = model or ""
        self.timeout = float(timeout or DEFAULT_TIMEOUT)
        self.max_retries = max(0, int(max_retries))
        self.backoff_seconds = max(0.0, float(backoff_seconds))
        self.max_backoff_seconds = max(0.0, float(max_backoff_seconds))
        self.extra_body = dict(extra_body or {})
        self.transport = transport
        self.http_client = http_client
        # 是否校验 HTTPS 证书；False 仅用于用户明确信任的自签名/内网 HTTPS 平台
        self.verify_tls = bool(verify_tls)
        # 多模型路由上下文（模型目录/用途/场景路由元数据；不含 Key）与各模型运行时目标（仅内存）
        self.model_targets: dict = dict(model_targets or {})
        self.routing_context: dict = dict(routing_context or {})
        # 惰性创建的实例私有 httpx.Client（仅注入 transport 时使用）；默认走进程级共享池
        self._client: httpx.Client | None = None
        self._client_lock = threading.Lock()
        # 备用模型（旧配置：同一端点与 API Key）；fallback_targets 支持跨平台备用模型
        self._candidate_specs = self._build_candidate_specs(self.model, fallback_models, fallback_targets)
        self.fallback_models = [spec["model"] for spec in self._candidate_specs]

    def _timeout(self) -> httpx.Timeout:
        return httpx.Timeout(self.timeout, connect=min(self.timeout, 10.0))

    def _shared_enabled(self) -> bool:
        return self.transport is None

    def _get_client(self, verify_tls: bool | None = None) -> httpx.Client:
        """返回用于发送请求的 httpx.Client（线程安全、惰性创建）。

        - 显式传入 http_client：原样使用；
        - 注入 transport（测试 MockTransport / 自定义）：实例私有客户端，close() 时释放；
        - 默认：进程级共享池，按 (timeout, verify_tls) 配置复用同一个 keep-alive 连接池，
          close() 不关闭共享客户端；verify_tls=False 时仅跳过该客户端的证书校验。
        """
        if self.http_client is not None:
            return self.http_client
        verify = self.verify_tls if verify_tls is None else bool(verify_tls)
        if self._client is None:
            with self._client_lock:
                if self._client is None:
                    timeout = self._timeout()
                    if self._shared_enabled():
                        # 进程级共享池：被关闭（如服务 shutdown / clear）后 acquire 会自动重建
                        return _SHARED_HTTP_CLIENTS.acquire(
                            lambda: httpx.Client(timeout=timeout, transport=None, trust_env=True, verify=verify),
                            timeout,
                            verify=verify,
                        )
                    self._client = httpx.Client(
                        timeout=timeout, transport=self.transport, trust_env=True, verify=verify,
                    )
        return self._client

    def close(self) -> None:
        """释放实例私有资源（注入 transport 时自建的 httpx.Client）。

        共享池里的客户端不会在这里关闭（其他 LLMClient 实例仍在复用），进程退出时统一回收；
        可重复调用；close() 之后再次发起请求会自动重建客户端（或重新取用共享池）。
        """
        with self._client_lock:
            client = self._client
            self._client = None
        if client is not None:
            _close_quietly(client)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    @staticmethod
    def _normalize_models(primary: str, fallbacks) -> list[str]:
        out: list[str] = []
        for item in [primary, *(fallbacks or [])]:
            name = str(item or "").strip()
            if name and name not in out:
                out.append(name)
        return out

    def _build_candidate_specs(self, primary: str, fallback_models, fallback_targets) -> list[dict]:
        """构造候选目标序列：首项主模型，其后按顺序为备用模型（可来自不同平台）。"""
        specs: list[dict] = []

        def add(model, base_url=None, api_key=None, verify_tls=None):
            name = str(model or "").strip()
            if not name:
                return
            url = str(self.base_url if base_url is None else base_url).strip()
            key = str(self.api_key if api_key is None else api_key)
            verify = self.verify_tls if verify_tls is None else bool(verify_tls)
            sig = (url, name, verify)
            if any((sp["base_url"], sp["model"], sp.get("verify_tls", True)) == sig for sp in specs):
                return
            specs.append({"model": name, "base_url": url, "api_key": key, "verify_tls": verify})

        add(primary, self.base_url, self.api_key, self.verify_tls)
        if fallback_targets:
            for t in fallback_targets:
                if isinstance(t, dict):
                    add(t.get("model"), t.get("base_url"), t.get("api_key"), t.get("verify_tls"))
                else:
                    add(t, self.base_url, self.api_key, self.verify_tls)
        else:
            for m in fallback_models or []:
                add(m, self.base_url, self.api_key, self.verify_tls)
        return specs

    def model_candidates(self) -> list[str]:
        return [spec["model"] for spec in self._candidate_specs] or ([self.model] if self.model else [])

    def _delay(self, attempt: int, error: "LLMError | None") -> float:
        retry_after = getattr(error, "retry_after", None) if error is not None else None
        if not self.backoff_seconds and not retry_after:
            return 0.0
        return retry_delay_seconds(attempt, self.backoff_seconds, retry_after=retry_after,
                                   cap=self.max_backoff_seconds)

    def _should_fallback(self, cand_idx: int, candidates: list[str], error: "LLMError | None") -> bool:
        """是否应降级到下一个备用模型：仅对可重试错误（429/5xx/超时/空回复等）降级，上下文超限不降级。"""
        if error is None or cand_idx + 1 >= len(candidates):
            return False
        if not error.retryable:
            return False
        if is_context_length_error(error):
            return False
        return True

    def _headers(self) -> dict[str, str]:
        return self._headers_for({"api_key": self.api_key})

    def _headers_for(self, spec: dict, accept: str | None = None) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {spec.get('api_key') or self.api_key}",
            "Content-Type": "application/json",
            "Accept": accept or "application/json",
        }

    def _post(self, url: str, payload: dict, headers: dict | None = None, *, verify_tls: bool | None = None) -> httpx.Response:
        timeout = self._timeout()
        use_headers = headers if headers is not None else self._headers()
        if self.http_client is not None:
            return self.http_client.post(url, json=payload, headers=use_headers, timeout=timeout)
        # 复用同一个 httpx.Client（共享连接池 / 实例私有），响应读完后连接自动回到池里
        return self._get_client(verify_tls).post(url, json=payload, headers=use_headers, timeout=timeout)

    def _run_attempts(
        self,
        *,
        url: str,
        payload: dict,
        observer: Callable[[str, dict], None] | None,
        stream: bool,
        attempt_fn: Callable[[str], Iterator[tuple[str, object]]],
        on_empty_retry: Callable[[str, int, int, str], None] | None = None,
    ):
        """chat() / chat_stream() 共用的外层尝试框架（重试 / 退避 / 降级 / 观测 / 错误现场）。

        - 每次模型最多尝试 ``max_retries + 1`` 次，仅对 retryable 错误重试；
        - 主模型重试耗尽后按 ``fallback_models`` 顺序降级（上下文超限等不降级）；
        - 发出 attempt_start / attempt_error（成功时 attempt_end）/ fallback 观测事件，
          并记录每次失败摘要（attempts）与最终 LLMError 的完整 details；
        - ``attempt_fn(candidate)`` 执行单次请求：成功产出 ("done", 结果)，
          流式场景可先产出若干 ("reasoning", 增量) / ("text", 增量)；失败抛 LLMError。

        作为生成器转发出流式增量与最终结果；全部失败时抛出组装好 details 的 LLMError。
        """
        specs = self._candidate_specs or [{"model": self.model, "base_url": self.base_url, "api_key": self.api_key}]
        candidates = [sp["model"] for sp in specs]
        max_attempts = len(candidates) * (self.max_retries + 1)
        accept = "text/event-stream" if stream else "application/json"
        last_error: LLMError | None = None
        attempts: list[dict] = []
        # 仅流式空回复重试回调使用：以首次空回复的尝试下标为基准计数
        first_empty: int | None = None
        attempt_total = 0
        cand_idx = 0
        attempt = 0
        while True:
            spec = specs[cand_idx]
            candidate = spec["model"]
            candidate_url = chat_url(spec["base_url"])
            payload["model"] = candidate
            attempt_total += 1
            attempt_no = attempt_total
            attempt_index = attempt_total - 1
            attempt_started_at = _utc_iso()
            started_at = time.perf_counter()
            if first_empty is not None and on_empty_retry:
                on_empty_retry("start", attempt_index - first_empty, (max_attempts - 1) - first_empty, "")
            headers = self._headers_for(spec, accept)
            _emit_observer(observer, "attempt_start", {
                "attempt": attempt_no, "model": candidate, "url": candidate_url,
                "headers": redact_headers(headers), "payload": payload, "stream": stream,
            })
            started = False
            try:
                for kind, data in attempt_fn(spec):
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
                            on_empty_retry(
                                "success", attempt_index - first_empty, (max_attempts - 1) - first_empty, "",
                            )
                        _emit_observer(observer, "attempt_end", {
                            "attempt": attempt_no, "model": candidate, "ok": True, "response": data,
                            "duration_ms": int((time.perf_counter() - started_at) * 1000),
                        })
                        yield "done", data
                return
            except LLMError as exc:
                last_error = exc
                if stream:
                    last_error.details.setdefault(
                        "kind", "empty_content" if isinstance(exc, EmptyContentError) else "error",
                    )
                    last_error.details.setdefault("url", candidate_url)
            except httpx.TimeoutException as exc:
                last_error = LLMError(
                    f"请求超时（{self.timeout:.0f}s）：{exc}", retryable=True,
                    details={"kind": "timeout", "exception_type": type(exc).__name__, "exception": repr(exc),
                             "timeout_seconds": self.timeout, "url": candidate_url},
                )
            except httpx.HTTPError as exc:
                last_error = LLMError(
                    f"网络错误：{exc}", retryable=True,
                    details={"kind": "network_error", "exception_type": type(exc).__name__, "exception": repr(exc),
                             "url": candidate_url},
                )
            duration_ms = int((time.perf_counter() - started_at) * 1000)
            attempts.append(_attempt_summary(
                attempt_no, attempt_started_at, duration_ms, last_error, partial=bool(started),
            ))
            _emit_observer(observer, "attempt_error", {
                "attempt": attempt_no, "model": candidate, "ok": False, "error": last_error.message,
                "status": getattr(last_error, "status", None),
                "retryable": bool(getattr(last_error, "retryable", False)),
                "partial": bool(started),
                "duration_ms": duration_ms,
            })
            retry_same = (not started) and attempt < self.max_retries and last_error.retryable
            # finish_reason=length 的空回复（预算被思考/输出耗尽）只允许最多 1 次同模型重试，
            # 防止在思考模型上把重试预算全部花光后仍全是空输出；也不允许自动降级。
            if (
                retry_same
                and isinstance(last_error, EmptyContentError)
                and str((last_error.details or {}).get("finish_reason") or "").lower() == "length"
                and attempt >= MAX_LENGTH_EMPTY_RETRIES
            ):
                retry_same = False
            fallback = (not started) and not retry_same and self._should_fallback(cand_idx, candidates, last_error)
            # 截断空回复不自动降级到备用模型：预算不足应报错并提示调大 max_output_tokens，
            # 由调用方/用户决定是否切换模型（自动降级会把「预算不足」掩盖成别的模型结果）。
            if (
                isinstance(last_error, EmptyContentError)
                and str((last_error.details or {}).get("finish_reason") or "").lower() == "length"
            ):
                fallback = False
            stop = started or not (retry_same or fallback)
            empty = isinstance(last_error, EmptyContentError)
            if empty and first_empty is None:
                first_empty = attempt_index
            if first_empty is not None and on_empty_retry:
                count = attempt_index - first_empty
                outcome = "empty" if empty else "error"
                terminal = ""
                if stop:
                    if count == 0:
                        terminal = "skipped"
                    elif attempt_index >= max_attempts - 1 and last_error.retryable and not started:
                        terminal = "exhausted"
                    else:
                        terminal = "stopped"
                on_empty_retry(outcome, count, (max_attempts - 1) - first_empty, terminal)
            if stop:
                break
            if retry_same:
                delay = self._delay(attempt, last_error)
                if delay:
                    time.sleep(delay)
                attempt += 1
                continue
            # 降级到下一个备用模型
            cand_idx += 1
            attempt = 0
            _emit_observer(observer, "fallback", {
                "attempt": attempt_total, "from": candidate, "to": candidates[cand_idx],
                "status": getattr(last_error, "status", None), "error": last_error.message,
            })
        assert last_error is not None
        details = dict(last_error.details or {})
        details.setdefault("kind", "error")
        details.setdefault("model", candidates[cand_idx])
        if cand_idx > 0:
            details["models_tried"] = candidates[: cand_idx + 1]
        current_spec = specs[cand_idx]
        current_url = chat_url(current_spec["base_url"])
        request_headers = self._headers_for(current_spec, accept)
        details["request"] = _request_details(
            current_spec["base_url"], candidates[cand_idx], current_url, payload, stream=stream, headers=request_headers,
        )
        details["attempts"] = attempts
        if "response" not in details and attempts and isinstance(attempts[-1].get("response"), dict):
            details["response"] = attempts[-1]["response"]
        last_error.details = details
        raise last_error

    def _chat_once(self, url: str, payload: dict, model: str | None, headers: dict | None = None,
                   *, verify_tls: bool | None = None):
        """单次非流式请求：发请求并解析；失败抛带完整现场的 LLMError。成功产出 ("done", 解析结果)。"""
        try:
            resp = self._post(url, payload, headers, verify_tls=verify_tls)
        except httpx.TimeoutException as exc:
            raise LLMError(
                f"请求超时（{self.timeout:.0f}s）：{exc}", retryable=True,
                details={"kind": "timeout", "exception_type": type(exc).__name__, "exception": repr(exc),
                         "timeout_seconds": self.timeout, "url": url},
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMError(
                f"网络错误：{exc}", retryable=True,
                details={"kind": "network_error", "exception_type": type(exc).__name__, "exception": repr(exc),
                         "url": url},
            ) from exc
        if resp.status_code >= 400:
            retry_after = parse_retry_after(resp.headers.get("retry-after"))
            raise LLMError(
                f"HTTP {resp.status_code}：{_error_text(resp)}",
                status=resp.status_code,
                retryable=resp.status_code in RETRYABLE_STATUS,
                retry_after=retry_after,
                details={"kind": "http_error", "response": _response_snapshot(resp), "url": url,
                         "retry_after": retry_after},
            )
        try:
            parsed = self._parse(resp, model)
        except LLMError as exc:
            try:
                exc.details.setdefault("response", _response_snapshot(resp))
                exc.details.setdefault(
                    "kind", "empty_content" if isinstance(exc, EmptyContentError) else "parse_error",
                )
            except Exception:  # noqa: BLE001
                pass
            raise
        yield "done", parsed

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
        result: dict | None = None
        for kind, data in self._run_attempts(
            url=url,
            payload=payload,
            observer=observer,
            stream=False,
            attempt_fn=lambda spec: self._chat_once(
                chat_url(spec["base_url"]), payload, spec["model"], self._headers_for(spec),
                verify_tls=spec.get("verify_tls", self.verify_tls),
            ),
        ):
            if kind == "done":
                result = data
        assert result is not None
        return result

    def _yield_json_completion(self, data, model: str | None = None):
        active_model = model or self.model
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise LLMError(
                "响应格式异常：缺少 choices",
                details={"kind": "invalid_response", "response_json": data},
            )
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        if not isinstance(message, dict):
            raise LLMError(
                "响应格式异常：缺少 choices[0].message",
                details={"kind": "invalid_response", "response_json": data},
            )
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
            raise empty_content_error(
                choices[0].get("finish_reason"),
                details={
                    "kind": "empty_content", "model": str(data.get("model") or active_model),
                    "finish_reason": choices[0].get("finish_reason"), "usage": data.get("usage") or {},
                    "response_json": data,
                },
            )
        if reasoning:
            yield "reasoning", reasoning
        if text:
            yield "text", text
        yield "done", {
            "content": text,
            "tool_calls": tool_calls,
            "reasoning": reasoning,
            "model": str(data.get("model") or active_model),
            "finish_reason": choices[0].get("finish_reason"),
        }

    def _consume_stream(self, resp: httpx.Response, model: str | None = None):
        active_model = model or self.model
        """解析一次流式响应：逐段产出 ("text", delta)，最后产出 ("done", 汇总)。

        兼容 SSE（text/event-stream）与部分中转站忽略 stream=true 直接返回 JSON 的情况。
        出错时把响应状态/头/正文与最近原始事件线索保留在 LLMError.details 中。
        """
        raw_tail: deque = deque(maxlen=24)
        if resp.status_code >= 400:
            try:
                resp.read()
            except Exception:
                pass
            raise LLMError(
                f"HTTP {resp.status_code}：{_error_text(resp)}",
                status=resp.status_code,
                retryable=resp.status_code in RETRYABLE_STATUS,
                retry_after=parse_retry_after(resp.headers.get("retry-after")),
                details={"kind": "http_error", "response": _response_snapshot(resp),
                         "retry_after": parse_retry_after(resp.headers.get("retry-after"))},
            )
        ctype = (resp.headers.get("content-type") or "").lower()
        if "application/json" in ctype:
            try:
                data = resp.json()
            except Exception:
                raise LLMError(
                    "响应不是合法 JSON：" + (resp.text or "")[:120],
                    details={"kind": "invalid_json", "response": _response_snapshot(resp)},
                )
            yield from self._yield_json_completion(data, active_model)
            return
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        calls: dict[int, dict] = {}
        model = active_model
        finish_reason = None
        usage: dict = {}
        saw_data = False
        for raw_line in resp.iter_lines():
            line = raw_line.decode("utf-8", "replace").strip() if isinstance(raw_line, bytes) else str(raw_line).strip()
            if line:
                raw_tail.append(line[:1200])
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
                raise LLMError(
                    f"流式响应错误：{str(msg)[:300]}",
                    details={
                        "kind": "stream_error", "error_object": err, "model": model,
                        "finish_reason": finish_reason, "usage": usage, "raw_tail": list(raw_tail),
                    },
                )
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
                yield from self._yield_json_completion(data, active_model)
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
            raise empty_content_error(
                finish_reason,
                details={
                    "kind": "empty_content", "model": model, "finish_reason": finish_reason,
                    "usage": usage, "saw_data": saw_data,
                    "content_length": len(content), "reasoning_length": len(reasoning),
                    "tool_calls_count": len(tool_calls), "raw_tail": list(raw_tail),
                },
            )
        yield "done", {
            "content": content,
            "tool_calls": tool_calls,
            "reasoning": reasoning,
            "model": model,
            "finish_reason": finish_reason,
            "usage": usage,
        }

    def _stream_once(self, url: str, payload: dict, headers: dict | None = None, *,
                     verify_tls: bool | None = None):
        timeout = self._timeout()
        use_headers = dict(headers if headers is not None else self._headers())
        use_headers["Accept"] = "text/event-stream"
        if self.http_client is not None:
            ctx = self.http_client.stream("POST", url, json=payload, headers=use_headers, timeout=timeout)
        else:
            # 复用同一个 httpx.Client（共享连接池 / 实例私有）；响应上下文退出后连接回到池里
            ctx = self._get_client(verify_tls).stream("POST", url, json=payload, headers=use_headers)
        with ctx as resp:
            yield from self._consume_stream(resp, payload.get("model"))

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
        失败抛出 LLMError（只对尚未输出任何文本且可重试的错误重试；重试耗尽后按配置降级备用模型）。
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
        yield from self._run_attempts(
            url=url,
            payload=payload,
            observer=observer,
            stream=True,
            attempt_fn=lambda spec: self._stream_once(
                chat_url(spec["base_url"]), payload, self._headers_for(spec),
                verify_tls=spec.get("verify_tls", self.verify_tls),
            ),
            on_empty_retry=on_empty_retry,
        )

    def _parse(self, resp: httpx.Response, model: str | None = None) -> dict:
        active_model = model or self.model
        try:
            data = resp.json()
        except Exception:
            raise LLMError(
                "响应不是合法 JSON：" + (resp.text or "")[:120],
                details={"kind": "invalid_json", "response": _response_snapshot(resp)},
            )
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise LLMError(
                "响应格式异常：缺少 choices",
                details={"kind": "invalid_response", "response": _response_snapshot(resp),
                         "response_json": data},
            )
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        if not isinstance(message, dict):
            raise LLMError(
                "响应格式异常：缺少 choices[0].message",
                details={"kind": "invalid_response", "response": _response_snapshot(resp),
                         "response_json": data},
            )
        text = content_text(message.get("content"))
        if not text.strip():
            raise empty_content_error(
                choices[0].get("finish_reason"),
                details={
                    "kind": "empty_content", "model": str(data.get("model") or active_model),
                    "finish_reason": choices[0].get("finish_reason"),
                    "usage": data.get("usage") or {}, "response": _response_snapshot(resp),
                },
            )
        return {
            "content": text,
            "reasoning": delta_reasoning(message),
            "model": str(data.get("model") or active_model),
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
        try:
            return parse_json_object(res["content"]), res
        except LLMError as exc:
            exc.details = {
                **(exc.details or {}),
                "kind": "invalid_json_content",
                "response_content": str(res.get("content") or "")[:16000],
                "response": dict(res),
                "request": {
                    "url": chat_url(self.base_url), "base_url": self.base_url, "model": self.model,
                    "stream": False,
                    "payload": _safe_payload({
                        "model": self.model, "messages": messages,
                        "temperature": temperature, "max_tokens": max_tokens,
                        "response_format": {"type": "json_object"},
                    }),
                },
            }
            raise
