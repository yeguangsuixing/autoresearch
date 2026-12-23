"""运行环境（/environments）与项目绑定面板的端到端验证。

覆盖：登录进入环境页、空状态、表单校验、新建、编辑（凭据留空保持原值且不回显）、
项目绑定 / 解绑、删除、桌面与手机宽度无横向溢出。
测试数据带时间戳 + 随机后缀，并在 finally 中通过 API 兜底清理，可与其他用例并行运行。
"""

import secrets
import time

from conftest import Session, api_login, http_client
from test_fullstack import create_project_api, wait_until

PASSWORD = "secret123"
ACTIVATE_CMD = "source ~/miniconda3/etc/profile.d/conda.sh && conda activate train"
DEMO_MEMBER_EMAIL = "lin@xinghe.example"


def _suffix() -> str:
    return f"{int(time.time() * 1000) % 100000000}-{secrets.token_hex(2)}"


def _headers(base_url):
    return api_login(base_url, DEMO_MEMBER_EMAIL)


def list_envs_api(base_url):
    r = http_client(base_url).get("/api/v1/training-envs", headers=_headers(base_url), timeout=20)
    assert r.status_code == 200, r.text
    return r.json()["items"]


def get_env_api(base_url, env_id):
    return http_client(base_url).get(f"/api/v1/training-envs/{env_id}", headers=_headers(base_url), timeout=20)


def delete_env_api(base_url, env_id):
    try:
        http_client(base_url).delete(f"/api/v1/training-envs/{env_id}", headers=_headers(base_url), timeout=20)
    except Exception:
        pass


def env_card(session, env_id):
    return session.page.locator(f'[data-testid="env-card"][data-env-id="{env_id}"]')


def wait_env_loaded(session):
    session.page.wait_for_function(
        """() => !!document.querySelector('[data-testid="env-empty"]')
            || document.querySelectorAll('[data-testid="env-card"]').length > 0""",
        timeout=15000,
    )


def assert_no_overflow(session, label):
    overflow = session.page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 1, f"{label} 出现横向溢出：{overflow}px"


def _flat(text: str) -> str:
    return " ".join(text.split())


def _create_env_api(base_url, name, **overrides):
    payload = {
        "name": name,
        "host": "10.0.0.9",
        "port": 22,
        "username": "trainer",
        "auth_type": "password",
        "password": PASSWORD,
        "remote_root": "/data/orbit",
        "reference_dir": "/data/train-project",
        "activate_cmd": ACTIVATE_CMD,
        "max_parallel": 1,
        "note": "E2E API 备注",
    }
    payload.update(overrides)
    r = http_client(base_url).post("/api/v1/training-envs", headers=_headers(base_url), json=payload, timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def test_environments_crud_project_binding_and_layout(session, base_url):
    suffix = _suffix()
    env_name = f"E2E 训练机 {suffix}"
    env_name2 = f"E2E 训练机改 {suffix}"
    note1 = f"E2E 备注 A {suffix}"
    note2 = f"E2E 备注 B {suffix}"
    env_id = None
    try:
        session.login_demo(1)  # 星河智能 / 林澈（lin@xinghe.example）
        session.wait_overview()
        assert session.tid("nav-environments").count() == 1
        session.tid("nav-environments").click()
        session.page.wait_for_url("**/environments", timeout=15000)
        wait_env_loaded(session)

        cards_before = session.tid("env-card").count()
        if cards_before == 0:
            assert session.tid("env-empty").is_visible()
            assert "尚未配置运行环境" in session.tid("env-empty").inner_text()
        else:
            assert cards_before >= 1
        assert_no_overflow(session, "/environments 空状态")
        session.shot("env-01-empty.png")

        # 表单校验：空表单直接保存被前端拦截，错误提示出现且对话框保持打开、不新增卡片
        session.tid("env-new-btn").click()
        session.wait_for(session.tid("env-name-input"))
        # 新建未保存时测试连接按钮禁用并提示保存后可测试
        assert session.tid("env-test-btn").is_disabled()
        assert "保存后可测试连接" in session.tid("env-test-hint").inner_text()
        session.tid("env-save-btn").click()
        session.wait_for(session.tid("env-form-error"))
        assert "请填写环境名称" in session.tid("env-form-error").inner_text()
        assert session.tid("env-name-input").is_visible()
        assert session.tid("env-card").count() == cards_before
        session.shot("env-02-validation.png")
        session.tid("env-cancel-btn").click()
        session.tid("env-name-input").wait_for(state="hidden", timeout=15000)

        # 新建运行环境
        session.tid("env-new-btn").click()
        session.wait_for(session.tid("env-name-input"))
        session.tid("env-name-input").fill(env_name)
        session.tid("env-host-input").fill("10.0.0.9")
        session.tid("env-port-input").fill("2222")
        session.tid("env-username-input").fill("trainer")
        session.tid("env-auth-password").check()
        session.tid("env-password-input").fill(PASSWORD)
        session.tid("env-remote-root-input").fill("/data/orbit")
        session.tid("env-reference-dir-input").fill("/data/train-project")
        session.tid("env-activate-cmd-input").fill(ACTIVATE_CMD)
        session.tid("env-max-parallel-input").fill("1")
        session.tid("env-note-input").fill(note1)
        session.tid("env-save-btn").click()
        session.tid("env-name-input").wait_for(state="hidden", timeout=15000)

        env = wait_until(
            lambda: next((e for e in list_envs_api(base_url) if e["name"] == env_name), None),
            timeout=15,
            message="新建的运行环境未出现在列表中",
        )
        env_id = env["id"]
        assert env["host"] == "10.0.0.9" and env["port"] == 2222 and env["username"] == "trainer"
        assert env["remote_root"] == "/data/orbit" and env["reference_dir"] == "/data/train-project"
        assert env["activate_cmd"] == ACTIVATE_CMD and env["max_parallel"] == 1 and env["note"] == note1
        assert env["has_password"] is True and env["last_status"] is None
        assert "password" not in env and "password_enc" not in env
        assert PASSWORD not in str(env)

        card = env_card(session, env_id)
        session.wait_for(card)
        card_text = _flat(card.inner_text())
        for token in (
            env_name,
            "trainer@10.0.0.9:2222",
            "未测试",
            "未记录",
            "/data/orbit",
            "/data/train-project",
            ACTIVATE_CMD,
            "并发上限 1",
            note1,
            "最近测试：未测试",
        ):
            assert token in card_text, f"环境卡片缺少 {token!r}：{card_text}"
        assert card.locator('[data-testid="env-status"]').inner_text().strip() == "未测试"
        assert card.locator('[data-testid="env-fingerprint"]').inner_text().strip() == "未记录"
        # 卡片上不再提供测试连接按钮
        assert card.locator('[data-testid="env-test-btn"]').count() == 0
        assert card.locator("button", has_text="测试连接").count() == 0
        assert PASSWORD not in session.page.locator(".page").inner_text()
        assert_no_overflow(session, "/environments 新建后")
        session.shot("env-03-created.png")

        # 编辑：密码输入框为空且提示留空保持原值；修改名称与备注后列表更新
        card.locator('[data-testid="env-edit-btn"]').click()
        session.wait_for(session.tid("env-name-input"))
        assert session.tid("env-name-input").input_value() == env_name
        assert session.tid("env-host-input").input_value() == "10.0.0.9"
        assert session.tid("env-port-input").input_value() == "2222"
        assert session.tid("env-username-input").input_value() == "trainer"
        assert session.tid("env-remote-root-input").input_value() == "/data/orbit"
        assert session.tid("env-reference-dir-input").input_value() == "/data/train-project"
        assert session.tid("env-activate-cmd-input").input_value() == ACTIVATE_CMD
        assert session.tid("env-max-parallel-input").input_value() == "1"
        assert session.tid("env-note-input").input_value() == note1
        pw_input = session.tid("env-password-input")
        assert pw_input.input_value() == ""
        assert "留空则保持原密码不变" in (pw_input.get_attribute("placeholder") or "")
        cred_hint = session.wait_for(session.tid("env-cred-hint"))
        assert "留空则保持原密码不变" in cred_hint.inner_text()
        assert PASSWORD not in session.page.locator("body").inner_text()
        session.tid("env-name-input").fill(env_name2)
        session.tid("env-note-input").fill(note2)
        session.tid("env-save-btn").click()
        session.tid("env-name-input").wait_for(state="hidden", timeout=15000)

        wait_until(
            lambda: next((e for e in list_envs_api(base_url) if e["id"] == env_id and e["name"] == env_name2), None),
            timeout=15,
            message="编辑后的运行环境未保存",
        )
        updated = get_env_api(base_url, env_id).json()
        assert updated["name"] == env_name2 and updated["note"] == note2
        assert updated["has_password"] is True  # 留空不覆盖原密码
        assert PASSWORD not in str(updated)

        card = env_card(session, env_id)
        session.page.wait_for_function(
            """([id, name]) => {
                const c = document.querySelector('[data-testid="env-card"][data-env-id="' + id + '"]')
                return !!c && c.textContent.includes(name)
            }""",
            arg=[env_id, env_name2],
            timeout=15000,
        )
        card_text2 = _flat(card.inner_text())
        assert env_name2 in card_text2 and note2 in card_text2
        assert "trainer@10.0.0.9:2222" in card_text2
        assert card.locator('[data-testid="env-status"]').inner_text().strip() == "未测试"
        assert env_name not in session.page.locator(".page").inner_text()
        assert PASSWORD not in session.page.locator(".page").inner_text()
        assert_no_overflow(session, "/environments 编辑后")
        session.shot("env-04-edited.png")

        # 测试连接在编辑弹窗内：卡片无测试按钮；打开编辑弹窗点击测试连接并断言结果
        assert card.locator('[data-testid="env-test-btn"]').count() == 0
        card.locator('[data-testid="env-edit-btn"]').click()
        session.wait_for(session.tid("env-name-input"))
        dialog = session.page.locator('.el-dialog:has([data-testid="env-name-input"])')
        test_btn = dialog.locator('[data-testid="env-test-btn"]')
        assert test_btn.count() == 1 and not test_btn.is_disabled()
        test_btn.click()
        session.page.wait_for_function(
            """() => {
                const e = document.querySelector('[data-testid="env-test-result-status"]')
                return !!e && e.textContent.trim().length > 0
            }""",
            timeout=60000,
        )
        status_text = _flat(session.tid("env-test-result-status").inner_text())
        assert ("连接成功" in status_text or "连接失败" in status_text), status_text
        assert env_name2 in status_text
        result_msg = _flat(session.tid("env-test-result-message").inner_text())
        assert result_msg and "500" not in result_msg, result_msg
        assert session.tid("env-test-result").is_visible()
        session.shot("env-04b-dialog-test-result.png")
        session.tid("env-test-result-close").click()
        session.tid("env-test-result-status").wait_for(state="hidden", timeout=15000)
        # 关闭结果后仍停留在编辑弹窗；取消关闭
        assert session.tid("env-name-input").is_visible()
        session.tid("env-cancel-btn").click()
        session.tid("env-name-input").wait_for(state="hidden", timeout=15000)
        # 测试结果已写回卡片状态（不再是「未测试」）
        card = env_card(session, env_id)
        session.wait_for(card)
        assert card.locator('[data-testid="env-status"]').inner_text().strip() in ("成功", "失败")

        # 项目绑定：新建项目 → 项目页选择刚建的环境 → 保存绑定 → 解绑
        _, project = create_project_api(base_url, f"E2E 环境绑定项目 {suffix}")
        project_id = project["id"]
        session.page.goto(base_url + f"/projects/{project_id}")
        session.wait_for(session.tid("project-title"))
        section = session.wait_for(session.tid("project-env-section"))
        assert session.tid("project-env-current").inner_text().strip() == "未绑定（模拟模式）"
        assert "尚未绑定训练环境" in _flat(section.inner_text())
        # 训练环境编辑改为弹窗：卡片只展示状态，绑定 / 解绑都在弹窗内完成
        session.tid("train-env-edit").click()
        session.wait_for(session.tid("project-env-select"))
        assert session.tid("project-env-unbind").is_disabled()
        session.page.wait_for_function(
            """(name) => [...document.querySelectorAll('[data-testid="project-env-select"] option')]
                .some((o) => o.textContent.includes(name))""",
            arg=env_name2,
            timeout=15000,
        )
        option_text = " ".join(
            session.tid("project-env-select").locator("option", has_text=env_name2).inner_text().split()
        )
        assert "trainer@10.0.0.9:2222" in option_text
        session.tid("project-env-select").select_option(str(env_id))
        session.tid("project-env-save").click()
        session.tid("train-env-dialog").wait_for(state="hidden", timeout=15000)
        session.wait_tid_text("project-env-current", "已绑定")
        assert session.tid("project-env-current").inner_text().strip() == f"已绑定 · {env_name2}"
        section_text = _flat(section.inner_text())
        for token in ("trainer@10.0.0.9:2222", "/data/orbit", "/data/train-project"):
            assert token in section_text, f"项目训练环境面板缺少 {token!r}：{section_text}"
        assert "训练环境" in section_text and "运行环境" not in section_text, section_text
        # 解绑按钮在弹窗内：重新打开弹窗断言可用
        session.tid("train-env-edit").click()
        session.wait_for(session.tid("project-env-select"))
        assert not session.tid("project-env-unbind").is_disabled()
        assert_no_overflow(session, "项目页绑定后")
        session.shot("env-05-project-bound.png")

        session.tid("project-env-unbind").click()
        session.tid("train-env-dialog").wait_for(state="hidden", timeout=15000)
        session.wait_tid_text("project-env-current", "未绑定")
        assert session.tid("project-env-current").inner_text().strip() == "未绑定（模拟模式）"
        # 下拉选项仍包含已建环境，但已绑定的详情区（SSH / 目录）应消失
        assert section.locator(".kv").count() == 0
        assert "远端工作目录" not in _flat(section.inner_text())
        assert "尚未绑定训练环境" in _flat(section.inner_text())
        session.shot("env-06-project-unbound.png")
        # 重新打开弹窗：下拉回到空选项、解绑按钮禁用，然后取消关闭
        session.tid("train-env-edit").click()
        session.wait_for(session.tid("project-env-select"))
        assert session.tid("project-env-select").input_value() == ""
        assert session.tid("project-env-unbind").is_disabled()
        assert session.tid("project-env-select").locator("option", has_text=env_name2).count() == 1
        session.tid("train-env-cancel").click()
        session.tid("project-env-select").wait_for(state="hidden", timeout=15000)

        # 从项目页「管理训练环境」回到环境页并删除
        session.tid("project-env-manage").click()
        session.page.wait_for_url("**/environments", timeout=15000)
        card = env_card(session, env_id)
        session.wait_for(card)
        card.locator('[data-testid="env-delete-btn"]').click()
        session.wait_for(session.tid("env-delete-confirm"))
        confirm_text = _flat(session.page.locator("body").inner_text())
        assert f"确定删除运行环境「{env_name2}」" in confirm_text
        assert "trainer@10.0.0.9" in confirm_text
        session.shot("env-07-delete-confirm.png")
        session.tid("env-delete-confirm").click()
        session.page.wait_for_function(
            """(id) => !document.querySelector('[data-testid="env-card"][data-env-id="' + id + '"]')""",
            arg=env_id,
            timeout=15000,
        )
        assert env_card(session, env_id).count() == 0
        if session.tid("env-card").count() == 0:
            assert session.tid("env-empty").is_visible()
        assert get_env_api(base_url, env_id).status_code == 404
        env_id = None
        assert_no_overflow(session, "/environments 删除后")
        session.shot("env-08-deleted.png")
    finally:
        if env_id is not None:
            delete_env_api(base_url, env_id)


def test_project_env_binding_survives_reload(session, base_url):
    suffix = _suffix()
    env_name = f"E2E 刷新绑定 {suffix}"
    env = _create_env_api(base_url, env_name)
    env_id = env["id"]
    try:
        _, project = create_project_api(base_url, f"E2E 刷新绑定项目 {suffix}")
        project_id = project["id"]
        bind = http_client(base_url).put(
            f"/api/v1/projects/{project_id}/training-env",
            headers=_headers(base_url),
            json={"env_id": env_id},
            timeout=20,
        )
        assert bind.status_code == 200 and bind.json()["env_id"] == env_id

        session.login_demo(1)
        session.wait_overview()
        session.page.goto(base_url + f"/projects/{project_id}")
        session.wait_for(session.tid("project-title"))
        session.wait_for(session.tid("project-env-section"))
        current = session.tid("project-env-current").inner_text().strip()
        assert current == f"已绑定 · {env_name}", f"刷新后项目页未显示已绑定环境（实际：{current}）"
        session.shot("env-reload-binding.png")
        # 下拉与解绑按钮在弹窗内：打开弹窗核对选项与当前选中值
        session.tid("train-env-edit").click()
        session.wait_for(session.tid("project-env-select"))
        session.page.wait_for_function(
            """(name) => [...document.querySelectorAll('[data-testid="project-env-select"] option')]
                .some((o) => o.textContent.includes(name))""",
            arg=env_name,
            timeout=15000,
        )
        assert session.tid("project-env-select").input_value() == str(env_id)
        assert not session.tid("project-env-unbind").is_disabled()
    finally:
        delete_env_api(base_url, env_id)


def test_environments_mobile_layout_no_overflow(browser, base_url):
    suffix = _suffix()
    env_name = f"E2E 手机布局 {suffix}"
    env = _create_env_api(
        base_url,
        env_name,
        note="很长的备注用于验证手机宽度下运行环境卡片不会撑出横向滚动条 " * 3,
    )
    env_id = env["id"]
    context = browser.new_context(viewport={"width": 390, "height": 844})
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    s = Session(page, base_url)
    try:
        s.login_demo(1)
        page.goto(base_url + "/environments")
        page.wait_for_function(
            """(id) => !!document.querySelector('[data-testid="env-card"][data-env-id="' + id + '"]')""",
            arg=env_id,
            timeout=15000,
        )
        overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        assert overflow <= 1, f"手机宽度 /environments 出现横向溢出：{overflow}px"
        s.shot("env-mobile-01-list.png")

        s.tid("env-new-btn").click()
        s.wait_for(s.tid("env-name-input"))
        overflow_dialog = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        assert overflow_dialog <= 1, f"手机宽度新建对话框出现横向溢出：{overflow_dialog}px"
        s.shot("env-mobile-02-dialog.png")
        s.tid("env-cancel-btn").click()
        s.tid("env-name-input").wait_for(state="hidden", timeout=15000)
        assert not errors, errors
    finally:
        delete_env_api(base_url, env_id)
        context.close()
