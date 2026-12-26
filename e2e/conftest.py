import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
DIST = ROOT / "frontend" / "dist"
VENV_PY = BACKEND / ".venv" / "Scripts" / "python.exe"
VENV_PY_UNIX = BACKEND / ".venv" / "bin" / "python"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _chrome_executable() -> str | None:
    env = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
    candidates = [env] if env else []
    candidates += [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/usr/bin/chromium",
        "/usr/bin/google-chrome",
    ]
    for c in candidates:
        if c and Path(c).exists():
            return c
    return None


@pytest.fixture(scope="session")
def base_url(tmp_path_factory):
    assert (DIST / "index.html").exists(), "前端尚未构建，请先运行 npm run build"
    db_path = tmp_path_factory.mktemp("e2e") / "orbit-e2e.db"
    port = _free_port()
    env = os.environ.copy()
    env.update(
        {
            "ORBIT_DATABASE_URL": "sqlite:///" + db_path.as_posix(),
            "ORBIT_SIM_TICK_SECONDS": "0.5",
            "ORBIT_SIM_AUTOSTART": "true",
            "ORBIT_SEED_DEMO": "true",
            "ORBIT_WORKSPACE_DIR": str(db_path.parent / "workspaces"),
            # E2E 不访问外网：关闭真实 Agent 角色（对话/目标简报/派发/实验回报走内置规则与模板），
            # 真实流式对话 / 工具调用 / Question Tool / 报错行为由后端单测（MockTransport）覆盖
            "ORBIT_LLM_AGENTS_ENABLED": "false",
        }
    )
    python = str(VENV_PY) if VENV_PY.exists() else (str(VENV_PY_UNIX) if VENV_PY_UNIX.exists() else sys.executable)
    log_path = db_path.parent / "server.log"
    log_file = open(log_path, "wb")
    proc = subprocess.Popen(
        [python, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(BACKEND),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 90
    while time.time() < deadline:
        if proc.poll() is not None:
            out = log_path.read_text(errors="ignore") if log_path.exists() else ""
            raise RuntimeError(f"后端启动失败：\n{out}")
        try:
            if httpx.get(url + "/healthz", timeout=1).status_code == 200:
                break
        except Exception:
            time.sleep(0.3)
    else:
        proc.terminate()
        raise RuntimeError("后端启动超时")
    yield url
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


@pytest.fixture(scope="session")
def browser():
    exe = _chrome_executable()
    with sync_playwright() as p:
        kwargs = {"headless": True, "args": ["--no-sandbox"]}
        if exe:
            kwargs["executable_path"] = exe
        b = p.chromium.launch(**kwargs)
        yield b
        b.close()


class Session:
    def __init__(self, page, base_url: str):
        self.page = page
        self.base_url = base_url
        self.errors: list[str] = []

    def goto(self, path: str):
        self.page.goto(self.base_url + path)
        self.page.wait_for_load_state("domcontentloaded")

    def tid(self, name: str):
        return self.page.locator(f'[data-testid="{name}"]')

    def login_demo(self, account_id: int):
        self.goto("/login")
        self.page.locator(f'[data-testid="demo-account-{account_id}"]').wait_for()
        self.page.locator(f'[data-testid="demo-account-{account_id}"]').click()
        self.page.wait_for_url(lambda u: "/login" not in u, timeout=15000)

    def wait_overview(self):
        self.page.wait_for_function(
            "() => { const e = document.querySelector('[data-testid=\"stat-goals\"]'); return e && e.textContent.trim() !== '' && e.textContent.trim() !== '—' }",
            timeout=15000,
        )
        return self

    def wait_tid_text(self, name: str, text: str, timeout=15000):
        self.page.wait_for_function(
            "([sel, t]) => { const e = document.querySelector(sel); return e && e.textContent.includes(t) }",
            arg=[f'[data-testid="{name}"]', text],
            timeout=timeout,
        )
        return self

    def switch_identity(self, label: str):
        name = label.split("/")[-1].strip()
        self.tid("identity-select").click()
        self.page.locator(".el-select-dropdown__item", has_text=label).first.click()
        self.page.wait_for_function(
            """async (who) => {
                const t = localStorage.getItem('orbit_token') || ''
                if (!t) return false
                try {
                    const r = await fetch('/api/v1/auth/me', { headers: { Authorization: 'Bearer ' + t } })
                    if (!r.ok) return false
                    const j = await r.json()
                    return j.name === who
                } catch (e) { return false }
            }""",
            arg=name,
            timeout=15000,
        )
        # 等界面身份选择器与路由切换完成（切换后非首页会回到总览）
        self.page.wait_for_function(
            """(label) => {
                const e = document.querySelector('[data-testid="identity-select"]')
                return !!e && e.textContent.includes(label) && location.pathname === '/'
            }""",
            arg=label,
            timeout=15000,
        )

    def wait_for(self, locator, timeout=15000):
        locator.wait_for(timeout=timeout)
        return locator

    def shot(self, name: str):
        worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
        out = Path(__file__).resolve().parent / "test-results" / worker
        out.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=str(out / name), full_page=False)


@pytest.fixture
def session(browser, base_url):
    context = browser.new_context(viewport={"width": 1440, "height": 1000})
    page = context.new_page()
    s = Session(page, base_url)

    page.on("pageerror", lambda err: s.errors.append(f"pageerror: {err}"))

    def _on_console(msg):
        if msg.type == "error":
            s.errors.append(f"console: {msg.text}")

    def _on_response(resp):
        if resp.status >= 400 and "/api/" in resp.url:
            s.errors.append(f"http {resp.status}: {resp.request.method} {resp.url}")

    page.on("console", _on_console)
    page.on("response", _on_response)
    yield s
    assert not s.errors, "浏览器出现错误：\n" + "\n".join(s.errors[:10])
    context.close()


_CLIENTS: dict[str, httpx.Client] = {}
_LOGIN_HEADERS: dict[tuple[str, str], dict] = {}


def http_client(base_url: str) -> httpx.Client:
    """复用 HTTP 长连接，避免每次请求重新建连（Windows 上单次建连开销可达数百毫秒）。"""
    client = _CLIENTS.get(base_url)
    if client is None:
        client = httpx.Client(base_url=base_url, timeout=30)
        _CLIENTS[base_url] = client
    return client


def api_login(base_url: str, email: str, password: str = "orbit123") -> dict:
    key = (base_url, email)
    cached = _LOGIN_HEADERS.get(key)
    if cached is not None:
        return dict(cached)
    r = http_client(base_url).post("/api/v1/auth/login", json={"email": email, "password": password}, timeout=20)
    assert r.status_code == 200, r.text
    headers = {"Authorization": "Bearer " + r.json()["token"]}
    _LOGIN_HEADERS[key] = headers
    return dict(headers)
