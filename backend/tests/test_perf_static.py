"""静态资源 gzip / 缓存头与 anyio 线程池扩容的回归测试。

覆盖：
- /assets/*.js、*.css 带 Accept-Encoding: gzip 时返回 content-encoding: gzip、vary: Accept-Encoding，
  且 200 与 304 都带长缓存头 public, max-age=31536000, immutable；
- 不带 gzip 的 Accept-Encoding 时不压缩（仍声明 Vary: Accept-Encoding），小于阈值的静态文件不压缩；
- 首页 /（index.html）与 SPA 回退保持 no-cache 且不压缩；/healthz 正常；
- 大于阈值的 JSON（/openapi.json）同样被压缩，且压缩/错误响应仍带 CORS 头（CORSMiddleware 在最外层）；
- 启动（lifespan）后 anyio 默认线程池容量被设为 settings.threadpool_tokens，并能同时跑超过默认 40 个
  令牌的同步任务。
"""

from __future__ import annotations

import threading
import time

import anyio
import anyio.to_thread
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import ASSETS_CACHE_CONTROL, create_app

SAMPLE_JS = "console.log('orbit');\n" * 2000
SAMPLE_CSS = ".orbit-main { color: #333; }\n" * 2000
INDEX_HTML = '<!doctype html><html><body><div id="app">orbit-shell</div></body></html>'
IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"


def _settings(tmp_path, **overrides) -> Settings:
    base = dict(
        database_url=f"sqlite:///{tmp_path / 'perf.db'}",
        sim_autostart=False,
        seed_demo=False,
        jwt_secret="test-secret-key-for-jwt-signing-0123456789",
        fernet_secret="test-fernet-secret-0123456789",
        frontend_dist=str(tmp_path / "dist"),
        workspace_dir=str(tmp_path / "workspaces"),
        upload_dir=str(tmp_path / "uploads"),
        llm_agents_enabled=False,
        compact_precompute=False,
        storage_sampler_enabled=False,
    )
    base.update(overrides)
    return Settings(**base)


def _write_dist(tmp_path) -> None:
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    # 用 write_bytes 固定内容：Windows 上 write_text 会把 \n 转成 \r\n，导致与测试常量不一致
    (dist / "index.html").write_bytes(INDEX_HTML.encode("utf-8"))
    (assets / "index-deadbeef.js").write_bytes(SAMPLE_JS.encode("utf-8"))
    (assets / "index-deadbeef.css").write_bytes(SAMPLE_CSS.encode("utf-8"))
    (assets / "tiny-deadbeef.js").write_bytes(b"1;")


def _client(tmp_path, **overrides) -> TestClient:
    _write_dist(tmp_path)
    return TestClient(create_app(_settings(tmp_path, **overrides)))


def test_asset_js_gzip_and_immutable_cache_headers(tmp_path):
    assert ASSETS_CACHE_CONTROL == IMMUTABLE_CACHE_CONTROL
    with _client(tmp_path) as client:
        res = client.get("/assets/index-deadbeef.js", headers={"Accept-Encoding": "gzip"})
    raw = SAMPLE_JS.encode("utf-8")
    assert res.status_code == 200
    assert res.headers["content-encoding"] == "gzip"
    assert "javascript" in res.headers["content-type"]
    assert "accept-encoding" in res.headers.get("vary", "").lower()
    assert res.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
    # httpx 自动解压；解压后应与原文件逐字节一致
    assert res.content == raw
    # 大文件分块流式压缩时不带 content-length；若带，应为压缩后的线上体积
    if "content-length" in res.headers:
        assert int(res.headers["content-length"]) < len(raw) * 0.5


def test_asset_css_gzip_and_immutable_cache_headers(tmp_path):
    with _client(tmp_path) as client:
        res = client.get("/assets/index-deadbeef.css", headers={"Accept-Encoding": "gzip"})
    raw = SAMPLE_CSS.encode("utf-8")
    assert res.status_code == 200
    assert res.headers["content-encoding"] == "gzip"
    assert "css" in res.headers["content-type"]
    assert "accept-encoding" in res.headers.get("vary", "").lower()
    assert res.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
    assert res.content == raw
    # 单块响应（< 64KB 分块大小）会给出压缩后的 content-length，应明显小于原文
    assert int(res.headers["content-length"]) < len(raw) * 0.5


def test_asset_without_gzip_is_not_compressed(tmp_path):
    with _client(tmp_path) as client:
        res = client.get("/assets/index-deadbeef.js", headers={"Accept-Encoding": "identity"})
    raw = SAMPLE_JS.encode("utf-8")
    assert res.status_code == 200
    assert "content-encoding" not in res.headers
    assert res.content == raw
    assert int(res.headers["content-length"]) == len(raw)
    assert res.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
    # 未压缩分支也声明 Vary，共享缓存才能区分压缩 / 未压缩两个变体
    assert "accept-encoding" in res.headers.get("vary", "").lower()


def test_small_asset_below_gzip_threshold_not_compressed(tmp_path):
    with _client(tmp_path) as client:
        res = client.get("/assets/tiny-deadbeef.js", headers={"Accept-Encoding": "gzip"})
    assert res.status_code == 200
    assert "content-encoding" not in res.headers
    assert res.text == "1;"
    assert res.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
    assert "accept-encoding" in res.headers.get("vary", "").lower()


def test_asset_not_modified_keeps_cache_headers(tmp_path):
    with _client(tmp_path) as client:
        first = client.get("/assets/index-deadbeef.js", headers={"Accept-Encoding": "gzip"})
        etag = first.headers["etag"]
        res = client.get(
            "/assets/index-deadbeef.js",
            headers={"Accept-Encoding": "gzip", "If-None-Match": etag, "Origin": "http://example.test"},
        )
    assert res.status_code == 304
    assert res.content == b""
    assert "content-encoding" not in res.headers
    assert res.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
    assert "accept-encoding" in res.headers.get("vary", "").lower()
    assert res.headers.get("access-control-allow-origin") == "*"


def test_missing_asset_404_is_not_cached_immutable(tmp_path):
    with _client(tmp_path) as client:
        res = client.get(
            "/assets/missing-deadbeef.js",
            headers={"Accept-Encoding": "gzip", "Origin": "http://example.test"},
        )
    assert res.status_code == 404
    assert "immutable" not in res.headers.get("cache-control", "")
    assert res.headers.get("access-control-allow-origin") == "*"


def test_gzip_can_be_disabled(tmp_path):
    with _client(tmp_path, gzip_enabled=False) as client:
        res = client.get("/assets/index-deadbeef.js", headers={"Accept-Encoding": "gzip"})
    assert res.status_code == 200
    assert "content-encoding" not in res.headers
    assert res.content == SAMPLE_JS.encode("utf-8")
    assert res.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
    assert "accept-encoding" not in res.headers.get("vary", "").lower()


def test_index_html_stays_no_cache_and_uncompressed(tmp_path):
    with _client(tmp_path) as client:
        root = client.get("/", headers={"Accept-Encoding": "gzip"})
        spa = client.get("/projects/42", headers={"Accept-Encoding": "gzip"})
    for res in (root, spa):
        assert res.status_code == 200
        assert res.headers["cache-control"] == "no-cache"
        # index.html 远小于 1KB 压缩阈值：不压缩
        assert "content-encoding" not in res.headers
        assert "orbit-shell" in res.text


def test_healthz_ok(tmp_path):
    with _client(tmp_path) as client:
        res = client.get("/healthz", headers={"Accept-Encoding": "gzip"})
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert data["service"] == "orbit-backend"
    assert "content-encoding" not in res.headers


def test_large_json_is_gzipped_and_keeps_cors_headers(tmp_path):
    with _client(tmp_path) as client:
        res = client.get("/openapi.json", headers={"Accept-Encoding": "gzip", "Origin": "http://example.test"})
        missing = client.get(
            "/api/v1/definitely-missing",
            headers={"Accept-Encoding": "gzip", "Origin": "http://example.test"},
        )
    assert res.status_code == 200
    assert res.headers["content-encoding"] == "gzip"
    assert "accept-encoding" in res.headers.get("vary", "").lower()
    # CORSMiddleware 在最外层：压缩响应与 404 都带 CORS 头
    assert res.headers.get("access-control-allow-origin") == "*"
    assert len(res.json()["paths"]) > 10
    assert missing.status_code == 404
    assert missing.headers.get("access-control-allow-origin") == "*"


def test_sse_event_stream_is_not_gzipped(tmp_path):
    app = create_app(_settings(tmp_path))

    @app.get("/_test_sse", include_in_schema=False)
    async def _test_sse():
        # 每帧 > 1KB 且一次性给出，若是可压缩类型会被 GZipMiddleware 压缩
        frame = "data: " + ("x" * 2048) + "\n\n"

        async def gen():
            yield frame

        return StreamingResponse(gen(), media_type="text/event-stream")

    with TestClient(app) as client:
        res = client.get(
            "/_test_sse",
            headers={"Accept-Encoding": "gzip", "Origin": "http://example.test"},
        )
    assert res.status_code == 200
    assert "content-encoding" not in res.headers
    # 默认排除列表含 text/event-stream：既不压缩也不追加 Accept-Encoding 的 Vary
    assert "accept-encoding" not in res.headers.get("vary", "").lower()
    assert res.headers.get("access-control-allow-origin") == "*"
    assert res.text == "data: " + ("x" * 2048) + "\n\n"


def test_asset_vary_header_not_duplicated_without_cors_origin(tmp_path):
    # 不带 Origin 时 CORSMiddleware 只补 Vary: Origin，可单独校验 Accept-Encoding 只出现一次
    with _client(tmp_path) as client:
        compressed = client.get("/assets/index-deadbeef.js", headers={"Accept-Encoding": "gzip"})
        plain = client.get("/assets/index-deadbeef.js", headers={"Accept-Encoding": "identity"})
        tiny = client.get("/assets/tiny-deadbeef.js", headers={"Accept-Encoding": "gzip"})
    assert compressed.headers.get_list("vary") == ["Accept-Encoding, Origin"]
    assert plain.headers.get_list("vary") == ["Accept-Encoding, Origin"]
    # 小文件不经过 GZipMiddleware 的压缩判定，由 ImmutableStaticFiles 补 Vary
    assert tiny.headers.get_list("vary") == ["Accept-Encoding, Origin"]


def test_settings_threadpool_tokens_default_and_env(monkeypatch):
    monkeypatch.delenv("ORBIT_THREADPOOL_TOKENS", raising=False)
    assert Settings(_env_file=None).threadpool_tokens == 120
    monkeypatch.setenv("ORBIT_THREADPOOL_TOKENS", "160")
    assert Settings(_env_file=None).threadpool_tokens == 160


def _limiter_tokens(client: TestClient) -> int:
    limiter = client.portal.call(anyio.to_thread.current_default_thread_limiter)
    return int(limiter.total_tokens)


def test_lifespan_raises_anyio_thread_pool_tokens(tmp_path):
    with _client(tmp_path) as client:
        assert _limiter_tokens(client) == 120
        assert client.app.state.threadpool_tokens == 120


def test_threadpool_tokens_configurable_and_zero_keeps_default(tmp_path):
    with _client(tmp_path, threadpool_tokens=160) as client:
        assert _limiter_tokens(client) == 160
    # <= 0 表示保持 anyio 默认并发（anyio 4.x asyncio 后端默认 40）
    with _client(tmp_path, threadpool_tokens=0) as client:
        assert _limiter_tokens(client) == 40


def _peak_concurrent_threads(portal, count: int, timeout: float = 5.0) -> int:
    """在 portal 的事件循环里向 anyio 默认线程池同时投递 count 个阻塞任务，返回同时启动过的最大数量。"""
    lock = threading.Lock()
    release = threading.Event()
    state = {"started": 0}

    def worker() -> None:
        with lock:
            state["started"] += 1
        release.wait(timeout)

    async def run() -> int:
        async with anyio.create_task_group() as tg:
            for _ in range(count):
                tg.start_soon(anyio.to_thread.run_sync, worker)
            deadline = time.monotonic() + timeout
            try:
                while time.monotonic() < deadline:
                    with lock:
                        if state["started"] >= count:
                            break
                    await anyio.sleep(0.01)
                with lock:
                    peak = state["started"]
            finally:
                release.set()
        return peak

    return int(portal.call(run))


def test_thread_pool_runs_more_than_default_40_sync_tasks_concurrently(tmp_path):
    count = 60  # > anyio 默认 40，<= 扩容后的 120
    with _client(tmp_path) as client:
        peak = _peak_concurrent_threads(client.portal, count)
    assert peak == count
