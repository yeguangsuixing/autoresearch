"""LLM 异常现场快照日志。

执行者 Agent 等 LLM 调用失败时，把完整现场写入独立目录（默认 backend/logs/llm_incidents/），
每个事故一个 pretty JSON 文件，并追加一行摘要到同目录 index.jsonl，便于事后分析。
所有写入都做异常兜底：日志失败绝不影响主流程；API Key / 密码 / 图片 data URL 会脱敏。
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import sys
import threading
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.providers.llm import redact_headers, sanitize_messages_for_log

log = logging.getLogger("orbit.llm_incident")

_WRITE_LOCK = threading.Lock()
_SENSITIVE_KEYS = {
    "authorization", "proxy-authorization", "api-key", "x-api-key", "api_key", "apikey",
    "password", "passwd", "passphrase", "private_key", "secret", "client_secret",
    "fernet_secret", "cookie", "set-cookie", "access_token", "refresh_token", "token",
    "api_key_enc", "password_enc",
}
_SECRET_PATTERNS = (
    (re.compile(r"(?i)(authorization\s*[:=]\s*)(?:bearer\s+)?\S+"), r"\1***"),
    (re.compile(r"(?i)((?:api[ _-]?key|password|passwd|passphrase|secret|token|密钥|密码)\s*[:=：]\s*)[^\s,;，；]+"), r"\1***"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"), "sk-***"),
    (re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@"), r"\1***@"),
    (re.compile(r"data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=\s]+"), "data:image/<省略图片数据>"),
)


def incident_dir() -> Path:
    """事故日志目录：可用 ORBIT_LLM_INCIDENT_DIR 覆盖，默认 backend/logs/llm_incidents。"""
    override = os.environ.get("ORBIT_LLM_INCIDENT_DIR", "").strip()
    base = Path(override) if override else Path(__file__).resolve().parents[2] / "logs" / "llm_incidents"
    return base


def _redact_text(text: str) -> str:
    value = str(text)
    for pattern, replacement in _SECRET_PATTERNS:
        value = pattern.sub(replacement, value)
    return value


def _sanitize(value, key: str = ""):
    if isinstance(value, dict):
        out: dict = {}
        for k, v in value.items():
            kk = str(k)
            low = kk.lower()
            if low in _SENSITIVE_KEYS or "password" in low or low.endswith("_secret"):
                out[kk] = "***"
            elif low == "messages" and isinstance(v, list):
                out[kk] = _sanitize(sanitize_messages_for_log(v))
            elif low in ("headers", "request_headers") and isinstance(v, dict):
                out[kk] = redact_headers({str(hk): str(hv) for hk, hv in v.items()})
            else:
                out[kk] = _sanitize(v, kk)
        return out
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in value]
    if isinstance(value, (bytes, bytearray)):
        try:
            return _redact_text(value.decode("utf-8", "replace"))
        except Exception:
            return repr(value)
    if isinstance(value, str):
        return _redact_text(value)
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return _redact_text(repr(value))


def _jsonable(value):
    try:
        json.dumps(value, ensure_ascii=False, default=str)
        return value
    except Exception:
        return _sanitize(value)


def with_log_path(message: str, path, *, max_message: int = 220, max_total: int = 400) -> str:
    """把现场日志路径附加到用户可见的错误文案末尾（总长不超过 max_total，避免被 AgentRun 截断丢路径）。"""
    base = str(message or "").strip()
    if not path:
        return base[:max_total]
    suffix = f"（现场日志：{path}）"
    keep = max(0, min(len(base), max_message, max_total - len(suffix)))
    if keep < len(base):
        base = (base[: max(0, keep - 1)] + "…") if keep > 0 else ""
    out = base + suffix
    return out[:max_total] if len(out) > max_total else out


def record_incident(
    surface: str,
    error: BaseException | None = None,
    *,
    context: dict | None = None,
    attempts: list | None = None,
    extra: dict | None = None,
    traceback_text: str | None = None,
) -> Path | None:
    """记录一次完整事故现场，返回生成的 JSON 文件路径；任何失败返回 None 不影响主流程。"""
    try:
        now_utc = datetime.now(timezone.utc)
        local = now_utc.astimezone()
        incident_id = uuid.uuid4().hex
        error_obj: dict = {}
        if error is not None:
            details = dict(getattr(error, "details", {}) or {})
            error_obj = {
                "type": type(error).__name__,
                "message": _redact_text(str(getattr(error, "message", None) or str(error) or "")),
                "repr": _redact_text(repr(error)),
                "status": getattr(error, "status", None),
                "retryable": bool(getattr(error, "retryable", False)),
                "details": details,
            }
            if traceback_text is None:
                traceback_text = "".join(
                    traceback.format_exception(type(error), error, error.__traceback__)
                )
        record = {
            "incident_id": incident_id,
            "created_at": local.isoformat(timespec="milliseconds"),
            "created_at_utc": now_utc.isoformat(timespec="milliseconds"),
            "timezone": str(local.tzinfo),
            "surface": surface,
            "error": error_obj,
            "traceback": _redact_text(traceback_text or ""),
            "attempts": attempts if attempts is not None else (error_obj.get("details") or {}).get("attempts"),
            "context": context or {},
            "extra": extra or {},
            "process": {
                "pid": os.getpid(),
                "thread": threading.current_thread().name,
                "cwd": str(Path.cwd()),
                "python": sys.version.split()[0],
                "platform": platform.platform(),
            },
        }
        clean = _sanitize(_jsonable(record))

        directory = incident_dir()
        directory.mkdir(parents=True, exist_ok=True)
        stamp = local.strftime("%Y%m%d_%H%M%S_%f")[:-3]
        safe_surface = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(surface or "llm"))[:48]
        safe_hint = ""
        if isinstance(context, dict):
            ids = []
            goal = context.get("goal") if isinstance(context.get("goal"), dict) else {}
            exp = context.get("experiment") if isinstance(context.get("experiment"), dict) else {}
            if goal.get("id") is not None:
                ids.append(f"goal{goal.get('id')}")
            if exp.get("id") is not None:
                ids.append(f"exp{exp.get('id')}")
            if exp.get("serial") is not None:
                ids.append(f"serial{exp.get('serial')}")
            safe_hint = "_" + "_".join(ids) if ids else ""
        filename = f"incident_{stamp}_{safe_surface}{safe_hint}_{incident_id[:8]}.json"
        path = directory / filename
        text = json.dumps(clean, ensure_ascii=False, indent=2, default=str)
        with _WRITE_LOCK:
            path.write_text(text + "\n", encoding="utf-8")
            summary = {
                "incident_id": incident_id,
                "created_at": clean.get("created_at"),
                "surface": surface,
                "file": str(path),
                "error_type": error_obj.get("type", ""),
                "error_message": error_obj.get("message", ""),
                "status": error_obj.get("status"),
                "goal_id": (context or {}).get("goal", {}).get("id") if isinstance(context, dict) else None,
                "experiment_id": (context or {}).get("experiment", {}).get("id") if isinstance(context, dict) else None,
                "experiment_serial": (context or {}).get("experiment", {}).get("serial") if isinstance(context, dict) else None,
            }
            index_path = directory / "index.jsonl"
            with index_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(_sanitize(summary), ensure_ascii=False, default=str) + "\n")
        log.error(
            "LLM incident captured -> %s (surface=%s goal=%s exp=%s error=%s)",
            path, surface,
            summary.get("goal_id"), summary.get("experiment_id"), summary.get("error_message", "")[:200],
        )
        return path
    except Exception:  # noqa: BLE001 记录现场失败绝不影响主流程
        log.warning("write LLM incident log failed", exc_info=True)
        return None
