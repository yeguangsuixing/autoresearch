"""前端构建版本号与桌面端版本握手。

- build：用 index.html 的哈希作为构建标识，供前端轮询判断是否需要刷新；
- meta_payload：在 build 基础上附带 API 版本与桌面端版本策略（最新版 / 最低兼容版 / 下载地址），
  旧桌面端据此决定「改用服务器提供的界面 / 提示下载新版桌面端 / 版本过低强制升级」。
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

# 后端 API 主版本：桌面端只连接兼容的 API 版本，重大不兼容变更时递增
API_VERSION = "1"

_cache: dict[str, tuple[tuple[int, int], dict]] = {}


def _default_dist() -> Path:
    return Path(__file__).resolve().parents[3] / "frontend" / "dist"


def frontend_build(dist_dir: str | None = None) -> dict:
    """返回 {"build", "generated_at"}；index.html 变化（重建前端）时 build 随之变化。"""
    index = (Path(dist_dir) if dist_dir else _default_dist()) / "index.html"
    try:
        st = index.stat()
    except OSError:
        return {"build": "unknown", "generated_at": None}
    key = (int(st.st_mtime), int(st.st_size))
    cached = _cache.get(str(index))
    if cached and cached[0] == key:
        return cached[1]
    digest = hashlib.sha256(index.read_bytes()).hexdigest()[:12]
    info = {
        "build": digest,
        "generated_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
    }
    _cache[str(index)] = (key, info)
    return info


def meta_payload(dist_dir: str | None = None, settings=None) -> dict:
    """GET /api/v1/meta/build 的响应体：前端构建 + API 版本 + 桌面端版本策略。"""
    info = dict(frontend_build(dist_dir))
    info["api_version"] = API_VERSION
    info["desktop"] = {
        "latest_version": str(getattr(settings, "desktop_latest_version", "") or ""),
        "min_version": str(getattr(settings, "desktop_min_version", "") or ""),
        "download_url": str(getattr(settings, "desktop_download_url", "") or ""),
        # 桌面端可在内置界面过期时回退到服务器托管的最新界面
        "remote_ui": True,
    }
    return info
