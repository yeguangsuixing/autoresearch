"""本轮新增需求的端到端验证：

1. 个人 Agent 设置不再提供「训练工程目录」输入（#workspace-root）。
2. 独立测试集可选描述（条目 [name, path, description]）：项目页与对话草稿页的展示与追加。
3. 项目独立测试环境绑定面板（与训练环境相同 / 单独绑定 / 解除）与「校验测试集」按钮。

测试数据带时间戳 + 随机后缀，全部在 finally 中通过 API 兜底清理，可与其他用例并行运行。
截图保存在 e2e/test-results/<worker>/（已在 .gitignore 中忽略）。
"""

import os
import secrets
import time
from pathlib import Path

from conftest import Session, api_login, http_client
from test_fullstack import create_project_api, wait_until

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
    """创建运行环境；默认 host/port 指向本机立即拒绝连接的端口，避免测试等待超时。"""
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
        "note": "E2E 测试环境",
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


def _get_project_api(base_url, project_id):
    r = http_client(base_url).get(f"/api/v1/projects/{project_id}", headers=_headers(base_url), timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def _bind_project_env_api(base_url, project_id, path, env_id):
    r = http_client(base_url).put(
        f"/api/v1/projects/{project_id}/{path}",
        headers=_headers(base_url),
        json={"env_id": env_id},
        timeout=20,
    )
    assert r.status_code == 200, r.text
    return r.json()


def _shot(session, name, full_page=False):
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    out = Path(__file__).resolve().parent / "test-results" / worker
    out.mkdir(parents=True, exist_ok=True)
    p = out / name
    session.page.screenshot(path=str(p), full_page=full_page)
    return str(p)


def _shot_locator(session, locator, name):
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    out = Path(__file__).resolve().parent / "test-results" / worker
    out.mkdir(parents=True, exist_ok=True)
    p = out / name
    locator.screenshot(path=str(p))
    return str(p)


def _assert_no_overflow(session, label):
    overflow = session.page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 1, f"{label} 出现横向溢出：{overflow}px"


def _wait_desc_contains(session, testid, text, timeout=15000):
    session.page.wait_for_function(
        """([sel, t]) => [...document.querySelectorAll(sel)].some((e) => e.textContent.includes(t))""",
        arg=[f'[data-testid="{testid}"]', text],
        timeout=timeout,
    )


def _goto_last_tests_page(session):
    """测试集表格分页：翻到最后一页，避免断言假设所有测试集都在第一页。"""
    for _ in range(50):
        nxt = session.tid("tests-next")
        if nxt.count() == 0 or nxt.is_disabled():
            return
        nxt.click()
        session.page.wait_for_timeout(100)


def test_agent_settings_without_workspace_root(session, base_url):
    session.login_demo(1)
    session.wait_overview()
    session.tid("open-settings").click()
    session.wait_for(session.tid("demo-config"))

    assert session.page.locator("#workspace-root").count() == 0
    dialog = session.page.locator('.el-dialog:has([data-testid="save-agent"])')
    assert dialog.count() == 1
    dialog_text = dialog.inner_text()
    assert "训练工程目录" not in dialog_text, "个人设置对话框仍出现「训练工程目录」"
    # 其余个人设置项仍正常渲染
    assert session.page.locator("#model").count() == 1
    assert "个人 Agent 设置" in dialog_text

    # 关闭对话框（不保存），确认对话框已关闭
    session.page.keyboard.press("Escape")
    try:
        session.tid("save-agent").wait_for(state="hidden", timeout=5000)
    except Exception:
        dialog.locator(".el-dialog__headerbtn").click()
        session.tid("save-agent").wait_for(state="hidden", timeout=5000)
    assert session.tid("save-agent").count() == 0


def test_project_test_desc_and_separate_test_env(session, base_url):
    suffix = _suffix()
    env_train_name = f"E2E 训练机 {suffix}"
    env_test_name = f"E2E 测试机 {suffix}"
    desc0 = f"验收基准集描述 {suffix}"
    desc1 = f"噪声场景描述 {suffix}"
    desc2 = f"压力测试描述 {suffix}"
    env_train_id = env_test_id = None
    try:
        env_train = _create_env_api(base_url, env_train_name)
        env_train_id = env_train["id"]
        env_test = _create_env_api(base_url, env_test_name, username="tester")
        env_test_id = env_test["id"]

        _, project = create_project_api(
            base_url,
            f"E2E 测试环境项目 {suffix}",
            tests=[
                ["验收基准集", "/data/test_e2e_base", desc0],
                ["噪声场景", "/data/test_noise", desc1],
            ],
        )
        project_id = project["id"]
        assert project["test_env_id"] is None
        assert project["tests"][0] == ["基准测试集", "/data/test", ""]
        assert project["tests"][1] == ["验收基准集", "/data/test_e2e_base", desc0]
        assert project["tests"][2] == ["噪声场景", "/data/test_noise", desc1]
        # 运行环境绑定到 env_train，便于验证「独立测试环境」
        _bind_project_env_api(base_url, project_id, "training-env", env_train_id)

        session.login_demo(1)
        session.wait_overview()
        session.page.goto(base_url + f"/projects/{project_id}")
        session.wait_for(session.tid("project-title"))
        session.wait_for(session.tid("project-test-env-section"))

        # 1) 测试集描述展示（初始两个描述；列表为表格 + 分页，默认每页 5 条）
        _wait_desc_contains(session, "project-test-desc", desc0)
        _wait_desc_contains(session, "project-test-desc", desc1)
        table = session.wait_for(session.tid("project-tests-table"))
        assert "共 3 个" in _flat(session.tid("project-tests-count").inner_text())
        row2_text = _flat(table.locator("tbody tr", has_text="验收基准集").first.inner_text())
        assert "T2 · 验收基准集" in row2_text and "/data/test_e2e_base" in row2_text, row2_text
        assert desc0 in row2_text, row2_text
        row3_text = _flat(table.locator("tbody tr", has_text="噪声场景").first.inner_text())
        assert "T3 · 噪声场景" in row3_text and "/data/test_noise" in row3_text, row3_text
        assert desc1 in row3_text, row3_text
        _assert_no_overflow(session, "项目页测试集描述")

        # 2) 追加带描述的测试集：先打开追加弹窗，提交成功后弹窗自动关闭
        session.tid("open-append-test").click()
        session.wait_for(session.tid("add-test-name"))
        session.tid("add-test-name").fill("压力测试集")
        session.tid("add-test-path").fill("/data/test_stress")
        session.tid("add-test-desc").fill(desc2)
        session.tid("append-test-btn").click()
        session.tid("append-test-dialog").wait_for(state="hidden", timeout=15000)
        _wait_desc_contains(session, "project-test-desc", desc2)
        assert "共 4 个" in _flat(session.tid("project-tests-count").inner_text())
        # 追加后页面自动跳到最后一页，新行应在当前页可见
        _goto_last_tests_page(session)
        row4_text = _flat(table.locator("tbody tr", has_text="压力测试集").first.inner_text())
        assert "T4 · 压力测试集" in row4_text and "/data/test_stress" in row4_text, row4_text
        assert desc2 in row4_text, row4_text
        saved = _get_project_api(base_url, project_id)
        assert saved["tests"][3] == ["压力测试集", "/data/test_stress", desc2]
        assert len(saved["tests"]) == 4

        # 3) 测试环境面板：初始与训练环境相同（编辑入口在弹窗内）
        section = session.tid("project-test-env-section")
        assert section.is_visible()
        assert session.tid("project-test-env-current").inner_text().strip() == "与训练环境相同"
        assert "未单独绑定，测试环境与训练环境相同" in _flat(section.inner_text())
        session.tid("test-env-edit").click()
        session.wait_for(session.tid("project-test-env-select"))
        assert session.tid("project-test-env-unbind").is_disabled()
        first_opt = session.tid("project-test-env-select").locator("option").first
        assert first_opt.get_attribute("value") == ""
        assert "与训练环境相同" in first_opt.inner_text()
        # 下拉包含两个环境
        session.page.wait_for_function(
            """([n1, n2]) => {
                const opts = [...document.querySelectorAll('[data-testid="project-test-env-select"] option')]
                return opts.some((o) => o.textContent.includes(n1)) && opts.some((o) => o.textContent.includes(n2))
            }""",
            arg=[env_train_name, env_test_name],
            timeout=15000,
        )

        # 4) 选择测试环境并保存 → 弹窗自动关闭；卡片显示「已绑定 · 环境名」，详情区显示测试机
        session.tid("project-test-env-select").select_option(str(env_test_id))
        session.tid("project-test-env-save").click()
        session.tid("test-env-dialog").wait_for(state="hidden", timeout=15000)
        session.wait_tid_text("project-test-env-current", f"已绑定 · {env_test_name}")
        assert session.tid("project-test-env-current").inner_text().strip() == f"已绑定 · {env_test_name}"
        section_text = _flat(section.inner_text())
        for token in ("tester@127.0.0.1:1", "/data/orbit", "/data/train-project"):
            assert token in section_text, f"测试环境面板缺少 {token!r}：{section_text}"
        # 解绑按钮在弹窗内：重新打开弹窗断言可用且当前选中测试机
        session.tid("test-env-edit").click()
        session.wait_for(session.tid("project-test-env-select"))
        assert session.tid("project-test-env-select").input_value() == str(env_test_id)
        assert not session.tid("project-test-env-unbind").is_disabled()
        assert session.tid("project-test-env-error").count() == 0
        wait_until(
            lambda: _get_project_api(base_url, project_id)["test_env_id"] == env_test_id,
            timeout=15,
            message="项目测试环境绑定未保存",
        )
        saved = _get_project_api(base_url, project_id)
        assert saved["test_env"]["name"] == env_test_name
        assert saved["env_id"] == env_train_id and saved["test_env_id"] != saved["env_id"]
        _assert_no_overflow(session, "项目页绑定独立测试环境")

        # 关闭测试环境弹窗，避免与追加弹窗叠加
        session.tid("test-env-cancel").click()
        session.tid("project-test-env-select").wait_for(state="hidden", timeout=15000)

        # 5) 校验测试集：在追加弹窗内执行；连接被拒绝时给出错误信息，不卡死、不崩溃
        session.tid("open-append-test").click()
        session.wait_for(session.tid("check-tests-btn"))
        session.tid("check-tests-btn").click()
        session.page.wait_for_function(
            """() => {
                const e = document.querySelector('[data-testid="test-check-msg"]')
                return !!e && e.textContent.trim().length > 0
            }""",
            timeout=30000,
        )
        msg = _flat(session.tid("test-check-msg").inner_text())
        assert msg and "校验中" not in msg
        assert env_test_name in msg and "独立测试环境" in msg, msg
        assert any(k in msg for k in ("失败", "拒绝", "超时", "连接")), f"未给出连接错误信息：{msg}"
        session.page.wait_for_function(
            "() => document.querySelectorAll('[data-testid=\"test-check-item\"]').length === 4",
            timeout=15000,
        )
        items = [_flat(t) for t in session.page.locator('[data-testid="test-check-item"]').all_inner_texts()]
        joined = " | ".join(items)
        for token in (
            "基准测试集", "/data/test",
            "验收基准集", "/data/test_e2e_base", desc0,
            "噪声场景", "/data/test_noise", desc1,
            "压力测试集", "/data/test_stress", desc2,
        ):
            assert token in joined, f"校验结果缺少 {token!r}：{joined}"
        assert session.tid("check-tests-btn").inner_text().strip() == "校验测试集"
        _shot(session, "test-env-desc-append-dialog.png")
        # 校验后取消关闭弹窗（不实际追加）
        session.tid("append-test-cancel").click()
        session.tid("append-test-dialog").wait_for(state="hidden", timeout=15000)
        _assert_no_overflow(session, "项目页校验测试集后")
        _shot(session, "test-env-desc-project-desktop.png", full_page=True)
        _shot_locator(session, section, "test-env-desc-project-testenv-section.png")
        tests_panel = session.page.locator('section.panel:has([data-testid="open-append-test"])')
        _shot_locator(session, tests_panel, "test-env-desc-project-tests-section.png")

        # 6) 解除独立测试环境 → 恢复「与训练环境相同」
        session.tid("test-env-edit").click()
        session.wait_for(session.tid("project-test-env-select"))
        session.tid("project-test-env-unbind").click()
        session.tid("test-env-dialog").wait_for(state="hidden", timeout=15000)
        session.wait_tid_text("project-test-env-current", "与训练环境相同")
        assert session.tid("project-test-env-current").inner_text().strip() == "与训练环境相同"
        assert section.locator(".kv").count() == 0
        wait_until(
            lambda: _get_project_api(base_url, project_id)["test_env_id"] is None,
            timeout=15,
            message="项目测试环境未解除",
        )
        # 重新打开弹窗：下拉为空、解绑按钮禁用、无错误提示
        session.tid("test-env-edit").click()
        session.wait_for(session.tid("project-test-env-select"))
        assert session.tid("project-test-env-select").input_value() == ""
        assert session.tid("project-test-env-unbind").is_disabled()
        assert session.tid("project-test-env-error").count() == 0
        session.tid("test-env-cancel").click()
        session.tid("project-test-env-select").wait_for(state="hidden", timeout=15000)
    finally:
        _delete_env_api(base_url, env_test_id)
        _delete_env_api(base_url, env_train_id)


def test_chat_draft_test_desc_and_test_env_line(session, base_url):
    suffix = _suffix()
    desc = f"验收专用描述 {suffix}"
    env_name = f"E2E 草稿测试机 {suffix}"
    draft_id = modify_draft_id = env_id = None
    try:
        headers = _headers(base_url)
        client = http_client(base_url)
        r = client.post("/api/v1/projects/chat-drafts", headers=headers, json={"kind": "new"}, timeout=20)
        assert r.status_code == 200, r.text
        draft = r.json()
        draft_id = draft["id"]
        # 新建草稿不再自动带测试集：必须显式登记；兼容性方面下面会用 2 元旧格式响应验证前端不崩溃
        assert draft["tests"] == [], draft["tests"]
        assert draft.get("env") is None and draft.get("test_env") is None
        r = client.post(
            f"/api/v1/projects/chat-drafts/{draft_id}/tests",
            headers=headers,
            json={"name": "基准测试集", "path": "/data/test"},
            timeout=20,
        )
        assert r.status_code == 200, r.text
        draft = r.json()
        assert draft["tests"] == [["基准测试集", "/data/test", ""]], draft["tests"]

        session.login_demo(1)
        session.wait_overview()
        # 模拟旧数据：把默认测试集临时改成旧 2 元格式 [name, path]，验证前端渲染不崩溃
        import json as _json

        draft_url = f"**/api/v1/projects/chat-drafts/{draft_id}"

        def _legacy_tests(route):
            resp = route.fetch()
            data = resp.json()
            data["tests"] = [list(t[:2]) for t in data.get("tests", [])]
            route.fulfill(
                status=resp.status,
                headers={"content-type": "application/json; charset=utf-8"},
                body=_json.dumps(data),
            )

        session.page.route(draft_url, _legacy_tests)
        session.page.goto(base_url + f"/chat/{draft_id}")
        session.wait_for(session.tid("chat-tests-section"))
        # 未配置环境时项目档案仍始终显示运行环境与测试环境信息（未绑定文案）
        env_line = session.wait_for(session.tid("chat-env-line"))
        env_line_text = _flat(env_line.inner_text())
        assert "运行环境" in env_line_text and "模拟模式" in env_line_text, env_line_text
        assert "未绑定运行环境" in env_line_text and "配置 SSH 运行环境" in env_line_text, env_line_text
        test_env_line = session.wait_for(session.tid("chat-test-env-line"))
        test_env_line_text = _flat(test_env_line.inner_text())
        assert "测试环境" in test_env_line_text and "与运行环境相同" in test_env_line_text, test_env_line_text
        assert "未单独配置" in test_env_line_text, test_env_line_text
        assert "1 / 追加" in session.tid("chat-tests-btn").inner_text()
        first_item = session.tid("chat-test-item").first
        assert "基准测试集" in first_item.inner_text() and "/data/test" in first_item.inner_text()
        assert first_item.locator('[data-testid="chat-test-desc"]').count() == 0
        session.page.unroute(draft_url, _legacy_tests)

        # 通过追加对话框填写描述
        session.tid("chat-tests-btn").click()
        name_input = session.page.locator('input[data-testid="chat-test-name"]')
        session.wait_for(name_input)
        name_input.fill("验收测试集")
        session.page.locator('input[data-testid="chat-test-path"]').fill("/data/test_accept")
        session.page.locator('input[data-testid="chat-test-desc"]').fill(desc)
        session.tid("chat-test-save").click()
        session.wait_tid_text("chat-tests-btn", "2 / 追加")
        session.page.wait_for_function(
            "() => document.querySelectorAll('[data-testid=\"chat-test-item\"]').length === 2",
            timeout=15000,
        )
        items = [_flat(t) for t in session.page.locator('[data-testid="chat-test-item"]').all_inner_texts()]
        assert "验收测试集" in items[1] and "/data/test_accept" in items[1] and desc in items[1]
        desc_spans = session.page.locator('[data-testid="chat-test-item"] [data-testid="chat-test-desc"]')
        assert desc_spans.count() == 1
        assert desc in desc_spans.first.inner_text()
        api_draft = client.get(f"/api/v1/projects/chat-drafts/{draft_id}", headers=headers, timeout=20).json()
        assert api_draft["tests"][1] == ["验收测试集", "/data/test_accept", desc]
        assert api_draft["tests"][0][0] == "基准测试集" and api_draft["tests"][0][1] == "/data/test"
        _assert_no_overflow(session, "ChatView 草稿桌面")
        _shot(session, "test-env-desc-chat-desktop.png", full_page=True)
        _shot_locator(session, session.tid("chat-tests-section"), "test-env-desc-chat-tests-section.png")

        # 修改项目草稿：项目绑定了独立测试环境时展示 chat-test-env-line
        env = _create_env_api(base_url, env_name)
        env_id = env["id"]
        _, project = create_project_api(base_url, f"E2E 草稿测试环境项目 {suffix}")
        project_id = project["id"]
        bind = _bind_project_env_api(base_url, project_id, "test-env", env_id)
        assert bind["test_env_id"] == env_id
        r = client.post(f"/api/v1/projects/{project_id}/modify-drafts", headers=headers, json={}, timeout=20)
        assert r.status_code == 200, r.text
        md = r.json()
        modify_draft_id = md["id"]
        assert md["test_env_id"] == env_id
        session.page.goto(base_url + f"/chat/{modify_draft_id}")
        line = session.wait_for(session.tid("chat-test-env-line"))
        line_text = _flat(line.inner_text())
        assert env_name in line_text and "独立测试环境" in line_text, line_text
        assert "trainer@127.0.0.1:1" in line_text
        # 修改项目草稿同样始终显示运行环境信息（该项目未绑定运行环境 → 未绑定模拟模式）
        modify_env_line = session.wait_for(session.tid("chat-env-line"))
        modify_env_text = _flat(modify_env_line.inner_text())
        assert "运行环境" in modify_env_text and "模拟模式" in modify_env_text, modify_env_text
        assert "未绑定运行环境" in modify_env_text, modify_env_text
        _assert_no_overflow(session, "ChatView 修改草稿测试环境行")
    finally:
        _delete_draft_api(base_url, modify_draft_id)
        _delete_draft_api(base_url, draft_id)
        _delete_env_api(base_url, env_id)


def test_test_env_and_desc_mobile_layout_no_overflow(browser, base_url):
    suffix = _suffix()
    env_name = f"E2E 手机测试机 {suffix}"
    long_desc = ("很长的独立测试集描述用于验证手机宽度下不会撑出横向滚动条 " * 3).strip()
    env_id = draft_id = None
    context = browser.new_context(viewport={"width": 390, "height": 844})
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    s = Session(page, base_url)
    try:
        env = _create_env_api(base_url, env_name)
        env_id = env["id"]
        _, project = create_project_api(
            base_url,
            f"E2E 手机测试项目 {suffix}",
            tests=[
                ["手机基准集", "/data/test_e2e_mobile", long_desc],
                ["噪声场景", "/data/test_noise", f"短描述 {suffix}"],
            ],
        )
        project_id = project["id"]
        _bind_project_env_api(base_url, project_id, "training-env", env_id)
        _bind_project_env_api(base_url, project_id, "test-env", env_id)
        r = http_client(base_url).post(
            "/api/v1/projects/chat-drafts", headers=_headers(base_url), json={"kind": "new"}, timeout=20
        )
        assert r.status_code == 200, r.text
        draft_id = r.json()["id"]
        r = http_client(base_url).post(
            f"/api/v1/projects/chat-drafts/{draft_id}/tests",
            headers=_headers(base_url),
            json={"name": "手机端测试集", "path": "/data/test_mobile", "description": long_desc},
            timeout=20,
        )
        assert r.status_code == 200, r.text

        s.login_demo(1)
        page.goto(base_url + f"/projects/{project_id}")
        page.wait_for_function(
            """(d) => [...document.querySelectorAll('[data-testid="project-test-desc"]')].some((e) => e.textContent.includes(d))""",
            arg=long_desc,
            timeout=15000,
        )
        assert s.tid("project-test-env-current").inner_text().strip() == f"已绑定 · {env_name}"
        overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        assert overflow <= 1, f"手机宽度项目页出现横向溢出：{overflow}px"
        _shot(s, "test-env-desc-project-mobile.png", full_page=True)
        s.tid("project-test-env-section").scroll_into_view_if_needed()
        overflow_env = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        assert overflow_env <= 1, f"手机宽度项目页测试环境面板出现横向溢出：{overflow_env}px"
        _shot_locator(s, s.tid("project-test-env-section"), "test-env-desc-project-testenv-mobile.png")
        _shot_locator(
            s,
            page.locator('section.panel:has([data-testid="open-append-test"])'),
            "test-env-desc-project-tests-mobile.png",
        )

        page.goto(base_url + f"/chat/{draft_id}")
        s.wait_for(s.tid("chat-tests-section"))
        page.wait_for_function(
            """(d) => [...document.querySelectorAll('[data-testid="chat-test-item"]')].some((e) => e.textContent.includes(d))""",
            arg=long_desc,
            timeout=15000,
        )
        overflow_chat = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        assert overflow_chat <= 1, f"手机宽度对话草稿出现横向溢出：{overflow_chat}px"
        _shot(s, "test-env-desc-chat-mobile.png", full_page=True)
        assert not errors, errors
    finally:
        _delete_draft_api(base_url, draft_id)
        _delete_env_api(base_url, env_id)
        context.close()
