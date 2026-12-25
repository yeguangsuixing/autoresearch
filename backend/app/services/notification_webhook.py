"""可选 Webhook 外发：把严重度达标的用户通知 POST 到外部地址。

配置（backend/app/core/config.py）：
- ``ORBIT_NOTIFY_WEBHOOK_URL``：为空表示关闭，不产生任何网络请求；
- ``ORBIT_NOTIFY_WEBHOOK_MIN_SEVERITY``：最低外发严重度，默认 ``critical``。

语义：
- ``emit`` 只把达标通知 id 投进进程内队列（不发网络请求、不阻塞业务事务），由调度器
  每 30 秒调用 ``dispatch_pending`` 外发；同时兜底扫描最近 1 天的通知，避免入队丢失。
- 已发送 id 记录在进程内 set（上限 5000）：同一进程内不重复发送；进程重启后可能重复
  发送，属于可接受的「至少一次」语义（不为此新增数据表，也不改写通知正文）。
- 单条发送失败只记日志，不抛出、不标记已发送，下一轮会重试。
"""

from __future__ import annotations

import contextlib
import json
import logging
import threading
import urllib.request
from collections import deque
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import select

from app.db.base import local_str, utcnow
from app.models import UserNotification

log = logging.getLogger("orbit")

TIMEOUT_SECONDS = 5.0
RECENT_WINDOW = timedelta(days=1)
DEFAULT_LIMIT = 50
MAX_LIMIT = 200
MAX_TRACKED = 5000
SEVERITIES = ("info", "warning", "critical")
# 实际外发使用标准库 urllib.request，供「接入文档」页展示。
TRANSPORT = "urllib"

_lock = threading.Lock()
_pending: deque[int] = deque(maxlen=MAX_TRACKED)
_sent: set[int] = set()
_sent_order: deque[int] = deque()
# 测试注入 Settings；生产走 app.core.config.get_settings()
_settings_override = None
_factory_lock = threading.Lock()
_factory_cache: tuple[str, object] | None = None
# 进程内最近一次成功外发时间（naive UTC）；进程重启后归零。
_last_sent_at: datetime | None = None


def reset_state() -> None:
    """清空进程内队列、已发送记录与最近发送时间（仅测试使用）。"""
    global _last_sent_at
    with _lock:
        _pending.clear()
        _sent.clear()
        _sent_order.clear()
        _last_sent_at = None


def last_sent_at():
    """进程内最近一次成功外发时间（naive UTC）；从未成功发送时为 None。"""
    return _last_sent_at


def _settings():
    if _settings_override is not None:
        return _settings_override
    try:
        from app.core.config import get_settings

        return get_settings()
    except Exception:  # noqa: BLE001 配置不可用时视为未配置
        return None


def _rank(severity) -> int:
    text = str(severity or "").strip()
    return SEVERITIES.index(text) if text in SEVERITIES else 0


def _config(settings=None) -> tuple[str, str]:
    """(webhook_url, 最低严重度)；URL 为空表示关闭。"""
    current = settings if settings is not None else _settings()
    url = str(getattr(current, "notify_webhook_url", "") or "").strip()
    minimum = str(getattr(current, "notify_webhook_min_severity", "critical") or "critical").strip()
    if minimum not in SEVERITIES:
        minimum = "critical"
    return url, minimum


def url_host(url: str) -> str:
    """脱敏展示：只保留 host[:port]，去掉协议、账号、path、query 与 token。"""
    text = str(url or "").strip()
    if not text:
        return ""
    parsed = urlsplit(text)
    if not parsed.netloc and not parsed.scheme:
        parsed = urlsplit("//" + text)
    return parsed.netloc.rsplit("@", 1)[-1]


def status(settings=None) -> dict:
    """当前 Webhook 配置概况（URL 已脱敏），供接入文档页展示。"""
    url, minimum = _config(settings)
    return {
        "enabled": bool(url),
        "min_severity": minimum,
        "url_host": url_host(url),
        "transport": TRANSPORT,
        "last_sent_at": local_str(_last_sent_at),
    }


def _allowed(severity, minimum: str) -> bool:
    return _rank(severity) >= _rank(minimum)


def _limit(limit) -> int:
    try:
        size = int(limit)
    except (TypeError, ValueError):
        size = DEFAULT_LIMIT
    return max(1, min(size, MAX_LIMIT))


def enqueue(notification_id, severity: str = "critical") -> bool:
    """emit 成功后把通知 id 投进进程内队列；未配置 URL 或严重度不足时不入队。"""
    try:
        url, minimum = _config()
        if not url or not _allowed(severity, minimum):
            return False
        with _lock:
            _pending.append(int(notification_id))
        return True
    except Exception:  # noqa: BLE001 入队失败不能影响业务通知
        log.warning("enqueue notification %s for webhook failed", notification_id, exc_info=True)
        return False


def _is_sent(notification_id: int) -> bool:
    with _lock:
        return notification_id in _sent


def _mark_sent(notification_id: int) -> None:
    global _last_sent_at
    with _lock:
        if notification_id in _sent:
            return
        _last_sent_at = utcnow()
        _sent.add(notification_id)
        _sent_order.append(notification_id)
        while len(_sent_order) > MAX_TRACKED:
            oldest = _sent_order.popleft()
            _sent.discard(oldest)


def _drain_queue(size: int) -> list[int]:
    with _lock:
        ids = []
        while _pending and len(ids) < size:
            ids.append(int(_pending.popleft()))
        return ids


def _default_session_factory():
    """未显式传 session_factory 时按当前配置懒加载默认库。"""
    global _factory_cache
    from app.core.config import get_settings
    from app.db.session import make_engine, make_session_factory

    settings = get_settings()
    url = str(settings.database_url or "")
    with _factory_lock:
        if _factory_cache is None or _factory_cache[0] != url:
            _factory_cache = (url, make_session_factory(make_engine(url)))
        return _factory_cache[1]


@contextlib.contextmanager


def _open_session(session_factory=None):
    if session_factory is None:
        session_factory = _default_session_factory()
    with session_factory() as db:
        yield db


def _queued_rows(db, ids: list[int]) -> list[UserNotification]:
    if not ids:
        return []
    found = {
        row.id: row
        for row in db.scalars(select(UserNotification).where(UserNotification.id.in_(ids))).all()
    }
    return [found[item] for item in ids if item in found]


def _recent_rows(db, minimum: str, size: int, *, exclude_ids: set[int]) -> list[UserNotification]:
    """兜底扫描最近 1 天达到严重度的通知（进程重启前的入队丢失也能补发）。"""
    allowed = [item for item in SEVERITIES if _allowed(item, minimum)]
    rows = db.scalars(
        select(UserNotification)
        .where(
            UserNotification.created_at >= utcnow() - RECENT_WINDOW,
            UserNotification.severity.in_(allowed),
        )
        .order_by(UserNotification.id.asc())
        .limit(size * 4 + 50)
    ).all()
    return [
        row
        for row in rows
        if row.id not in exclude_ids and not _is_sent(row.id)
    ][:size]


def _payload(row: UserNotification) -> dict:
    return {
        "id": row.id,
        "kind": row.kind,
        "severity": row.severity,
        "title": row.title,
        "body": row.body,
        "link_path": row.link_path,
        "created_at": local_str(row.created_at),
        "user_id": row.user_id,
    }


def _post(url: str, row: UserNotification) -> bool:
    body = json.dumps(_payload(row), ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            response.read()
        return True
    except Exception as exc:  # noqa: BLE001 单条失败只记日志，下一轮重试
        log.warning("post notification %s to webhook failed: %s", row.id, exc)
        return False


def dispatch_pending(limit: int = DEFAULT_LIMIT, *, session_factory=None, settings=None) -> int:
    """外发队列里与最近未发送的达标通知，返回成功条数；未配置 URL 时直接返回 0。"""
    try:
        url, minimum = _config(settings)
        if not url:
            return 0
        size = _limit(limit)
        queued = _drain_queue(size)
        with _open_session(session_factory) as db:
            rows = _queued_rows(db, queued)
            rows.extend(
                _recent_rows(db, minimum, size, exclude_ids={row.id for row in rows})
            )
        sent = 0
        for row in rows:
            if sent >= size:
                break
            if not _allowed(row.severity, minimum) or _is_sent(row.id):
                continue
            if _post(url, row):
                _mark_sent(row.id)
                sent += 1
        return sent
    except Exception:  # noqa: BLE001 外发失败绝不影响调度器与业务
        log.exception("notification webhook dispatch failed")
        return 0
