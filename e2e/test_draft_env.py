"""ChatView 草稿阶段运行环境 / 测试环境选择控件的端到端验证。

覆盖：新建草稿页展示运行环境与测试环境下拉；选择训练环境后草稿 env_id 与 env 摘要更新；
选择测试环境后 test_env_id / test_env 更新；切回空值解除绑定并校验为 null。
测试数据带时间戳 + 随机后缀，并在 finally 中通过 API 兜底清理，可与其他用例并行运行。
"""

import secrets
import time

from conftest import api_login, http_client
from test_fullstack import wait_until

DEMO_MEMBER_EMAIL = "lin@xinghe.example"
PASSWORD = "secret123"
ACTIVATE_CMD = "source ~/miniconda3/etc/profile.d/conda.sh && conda activate train"


def _suffix() -> str:
    return f"{int(time.time() * 1000) % 100000000}-{secrets.token_hex(2)}"


def _headers(base_url):
    return api_login(base_url, DEMO_MEMBER_EMAIL)


def _flat(text: str) -> str:
    return " ".join(text.split())


def _create_env_api(base_url, name, **overrides):
    """创建运行环境；host/port 指向本机立即拒绝连接的端口，避免后续操作等待。"""
    payload = {
        "name": name,
        "host": "127.0.0.1",
        "port": 1,
        "username": "trainer",
        "auth_type": "password",
        "password": PASSWORD,
        "remote_root": "/data/orbit",
        "reference_dir": "/data/train-project",
        "activate_cmd": ACTIVATE_CMD,
        "max_parallel": 1,
        "note": "E2E 草稿环境",
    }
    payload.update(overrides)
    r = http_client(base_url).post("/api/v1/training-envs", headers=_headers(base_url), json=payload, timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def _delete_env_api(base_url, env_id):
    if env_id is None:
        return
    try:
        http_client(base_url).delete(f"/api/v1/training-envs/{env_id}", headers=_headers(base_url), timeout=20)
    except Exception:
        pass


def _delete_draft_api(base_url, draft_id):
    if draft_id is None:
        return
    try:
        http_client(base_url).delete(f"/api/v1/projects/chat-drafts/{draft_id}", headers=_headers(base_url), timeout=20)
    except Exception:
        pass


def _get_draft_api(base_url, draft_id):
    r = http_client(base_url).get(f"/api/v1/projects/chat-drafts/{draft_id}", headers=_headers(base_url), timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def _draft_with_field(base_url, draft_id, field, expected):
    draft = _get_draft_api(base_url, draft_id)
    return draft if draft.get(field) == expected else None


def test_draft_env_selects_bind_and_unbind(session, base_url):
    suffix = _suffix()
    env_name = f"E2E 草稿训练机 {suffix}"
    env_id = None
    draft_id = None
    try:
        env = _create_env_api(base_url, env_name)
        env_id = env["id"]

        r = http_client(base_url).post(
            "/api/v1/projects/chat-drafts", headers=_headers(base_url), json={"kind": "new"}, timeout=20
        )
        assert r.status_code == 200, r.text
        draft = r.json()
        draft_id = draft["id"]
        assert draft.get("env_id") is None
        assert draft.get("test_env_id") is None

        session.login_demo(1)
        session.wait_overview()
        session.page.goto(base_url + f"/chat/{draft_id}")
        session.wait_for(session.tid("chat-env-line"))

        env_select = session.wait_for(session.tid("chat-env-select"))
        test_env_select = session.wait_for(session.tid("chat-test-env-select"))
        assert env_select.is_visible() and test_env_select.is_visible()
        assert env_select.input_value() == ""
        assert test_env_select.input_value() == ""
        # 默认选项文案
        assert "模拟模式（不绑定运行环境）" in _flat(env_select.locator("option").first.inner_text())
        assert "与运行环境相同" in _flat(test_env_select.locator("option").first.inner_text())
        # 初始展示：模拟模式 / 未单独配置
        env_line_text = _flat(session.tid("chat-env-line").inner_text())
        assert "模拟模式" in env_line_text and "未绑定运行环境" in env_line_text, env_line_text
        test_line_text = _flat(session.tid("chat-test-env-line").inner_text())
        assert "测试环境" in test_line_text and "与运行环境相同" in test_line_text, test_line_text

        # 等待环境列表加载出选项（两个下拉都包含新建环境）
        session.page.wait_for_function(
            """(name) => {
                const sel = (id) => document.querySelector('[data-testid="' + id + '"]')
                const has = (e) => !!e && [...e.querySelectorAll('option')].some((o) => o.textContent.includes(name))
                return has(sel('chat-env-select')) && has(sel('chat-test-env-select'))
            }""",
            arg=env_name,
            timeout=15000,
        )
        option_text = _flat(env_select.locator("option", has_text=env_name).inner_text())
        assert env_name in option_text and "trainer@127.0.0.1" in option_text, option_text

        # 1) 选择训练环境：草稿 env_id 与 env 摘要更新，页面展示真实训练详情
        env_select.select_option(str(env_id))
        bound = wait_until(
            lambda: _draft_with_field(base_url, draft_id, "env_id", env_id),
            timeout=15,
            message="草稿运行环境 env_id 未更新",
        )
        env_summary = bound.get("env") or {}
        assert env_summary.get("id") == env_id, env_summary
        assert env_summary.get("name") == env_name, env_summary
        assert env_summary.get("username") == "trainer" and env_summary.get("host") == "127.0.0.1", env_summary
        assert env_summary.get("remote_root") == "/data/orbit", env_summary
        assert env_summary.get("reference_dir") == "/data/train-project", env_summary
        session.page.wait_for_function(
            """([sel, name]) => {
                const e = document.querySelector(sel)
                return !!e && e.textContent.includes(name) && e.textContent.includes('真实训练')
                    && e.textContent.includes('trainer@127.0.0.1:1') && e.textContent.includes('/data/orbit')
            }""",
            arg=['[data-testid="chat-env-line"]', env_name],
            timeout=15000,
        )
        assert env_select.input_value() == str(env_id)

        # 2) 选择测试环境：草稿 test_env_id 与 test_env 摘要更新
        test_env_select.select_option(str(env_id))
        bound_test = wait_until(
            lambda: _draft_with_field(base_url, draft_id, "test_env_id", env_id),
            timeout=15,
            message="草稿测试环境 test_env_id 未更新",
        )
        assert bound_test.get("env_id") == env_id
        test_summary = bound_test.get("test_env") or {}
        assert test_summary.get("id") == env_id, test_summary
        assert test_summary.get("name") == env_name, test_summary
        session.page.wait_for_function(
            """([sel, name]) => {
                const e = document.querySelector(sel)
                return !!e && e.textContent.includes(name) && e.textContent.includes('独立测试环境')
                    && e.textContent.includes('trainer@127.0.0.1:1')
            }""",
            arg=['[data-testid="chat-test-env-line"]', env_name],
            timeout=15000,
        )
        assert test_env_select.input_value() == str(env_id)

        # 3) 测试环境切回「与运行环境相同」：test_env_id 为 null，test_env 为空
        test_env_select.select_option("")
        cleared_test = wait_until(
            lambda: _draft_with_field(base_url, draft_id, "test_env_id", None),
            timeout=15,
            message="草稿测试环境未解除绑定",
        )
        assert cleared_test.get("env_id") == env_id
        assert not cleared_test.get("test_env"), cleared_test.get("test_env")
        assert test_env_select.input_value() == ""
        session.page.wait_for_function(
            """(sel) => {
                const e = document.querySelector(sel)
                return !!e && e.textContent.includes('与运行环境相同') && !e.textContent.includes('独立测试环境')
            }""",
            arg='[data-testid="chat-test-env-line"]',
            timeout=15000,
        )

        # 4) 运行环境切回模拟模式：env_id 为 null，env 为空
        env_select.select_option("")
        cleared = wait_until(
            lambda: _draft_with_field(base_url, draft_id, "env_id", None),
            timeout=15,
            message="草稿运行环境未解除绑定",
        )
        assert cleared.get("test_env_id") is None
        assert not cleared.get("env"), cleared.get("env")
        assert env_select.input_value() == ""
        assert test_env_select.input_value() == ""
        session.wait_tid_text("chat-env-line", "未绑定运行环境")
        session.wait_tid_text("chat-test-env-line", "未单独配置")
        env_line_text = _flat(session.tid("chat-env-line").inner_text())
        assert "模拟模式" in env_line_text, env_line_text
        assert "未绑定运行环境" in env_line_text, env_line_text
    finally:
        _delete_draft_api(base_url, draft_id)
        _delete_env_api(base_url, env_id)
