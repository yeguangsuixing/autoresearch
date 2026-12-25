"""前端构建版本号与桌面端版本握手。

- build：用 index.html 的哈希作为构建标识，供前端轮询判断是否需要刷新；
- meta_payload：在 build 基础上附带 API 版本与桌面端版本策略（最新版 / 最低兼容版 / 下载地址 / 自动更新源），
  旧桌面端据此决定「改用服务器提供的界面 / 提示下载新版桌面端 / 版本过低强制升级 / 静默自动更新」。
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urljoin

# 后端 API 主版本：桌面端只连接兼容的 API 版本，重大不兼容变更时递增
API_VERSION = "1"

# 后端托管桌面端更新包的静态路由前缀（与 main.py 中 StaticFiles 挂载一致）
DESKTOP_UPDATES_PATH = "desktop-updates/"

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


def _with_slash(url: str) -> str:
    return url if url.endswith("/") else url + "/"


def _latest_exe_in_dir(update_dir: str) -> str:
    """取更新目录里最近修改的安装包文件名；目录不存在或没有 .exe 时返回空串。"""
    try:
        dir_path = Path(update_dir)
        if not dir_path.is_dir():
            return ""
        exes = [p for p in dir_path.glob("*.exe") if p.is_file()]
        if not exes:
            return ""
        exes.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return exes[0].name
    except OSError:
        return ""


def _desktop_download_url(settings, base_url: str) -> str:
    explicit = str(getattr(settings, "desktop_download_url", "") or "").strip()
    if explicit:
        return explicit
    update_dir = str(getattr(settings, "desktop_update_dir", "") or "").strip()
    public_base = str(base_url or "").strip()
    if update_dir and public_base:
        name = _latest_exe_in_dir(update_dir)
        if name:
            return urljoin(_with_slash(public_base), DESKTOP_UPDATES_PATH + quote(name))
    return ""


def _desktop_update_url(settings, download_url: str, base_url: str) -> str:
    """推导桌面端自动更新源地址（generic provider 根目录，需可访问 latest.yml）。

    优先级：显式 desktop_update_url > download_url 所在目录 > 后端托管目录（desktop_update_dir + public url）。
    """
    explicit = str(getattr(settings, "desktop_update_url", "") or "").strip()
    if explicit:
        return _with_slash(explicit)
    if download_url:
        try:
            derived = _with_slash(urljoin(download_url, "./"))
            if derived.startswith(("http://", "https://")):
                return derived
        except ValueError:
            pass
    update_dir = str(getattr(settings, "desktop_update_dir", "") or "").strip()
    public_base = str(base_url or "").strip()
    if update_dir and public_base:
        return _with_slash(urljoin(_with_slash(public_base), DESKTOP_UPDATES_PATH))
    return ""


def meta_payload(dist_dir: str | None = None, settings=None, base_url: str = "") -> dict:
    """GET /api/v1/meta/build 的响应体：前端构建 + API 版本 + 桌面端版本策略。"""
    info = dict(frontend_build(dist_dir))
    info["api_version"] = API_VERSION
    download_url = _desktop_download_url(settings, base_url)
    info["desktop"] = {
        "latest_version": str(getattr(settings, "desktop_latest_version", "") or ""),
        "min_version": str(getattr(settings, "desktop_min_version", "") or ""),
        "download_url": download_url,
        # 静默自动更新源（结尾带 /）：桌面端配置 electron-updater generic provider 后自动检查/下载/安装
        "update_url": _desktop_update_url(settings, download_url, base_url),
        # 桌面端可在内置界面过期时回退到服务器托管的最新界面
        "remote_ui": True,
    }
    return info
