"""前端构建版本号：用 index.html 的哈希作为构建标识，供前端轮询判断是否需要刷新。"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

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
