"""需求 3 端到端验证：项目档案支持在项目页手动编辑并生成新的配置版本。

测试数据带时间戳 + 随机后缀，可与其他用例并行运行。
截图保存在 e2e/test-results/<worker>/（已在 .gitignore 中忽略）。
断言尽量使用 data-testid、版本号与具体字段值，避免依赖其他提交可能改动的固定文案。
"""

import os
import secrets
import time
from pathlib import Path

from conftest import Session, api_login, http_client
from test_fullstack import create_project_api

DEMO_MEMBER_EMAIL = "lin@xinghe.example"


def _suffix() -> str:
    return f"{int(time.time() * 1000) % 100000000}-{secrets.token_hex(2)}"


def _headers(base_url):
    return api_login(base_url, DEMO_MEMBER_EMAIL)


def _flat(text: str) -> str:
    return " ".join(text.split())


def _get_project_api(base_url, project_id):
    r = http_client(base_url).get(f"/api/v1/projects/{project_id}", headers=_headers(base_url), timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def _shot(session, name, full_page=False):
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    out = Path(__file__).resolve().parent / "test-results" / worker
    out.mkdir(parents=True, exist_ok=True)
    p = out / name
    session.page.screenshot(path=str(p), full_page=full_page)
    return str(p)


def _assert_no_overflow(session, label):
    overflow = session.page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    assert overflow <= 1, f"{label} 出现横向溢出：{overflow}px"


def _wait_body_contains(session, text, timeout=15000):
    session.page.wait_for_function(
        "(t) => document.body && document.body.innerText.includes(t)",
        arg=text,
        timeout=timeout,
    )


def _open_profile_dialog(session):
    session.wait_for(session.tid("project-profile-edit"))
    session.tid("project-profile-edit").click()
    dialog = session.page.locator('[data-testid="project-profile-dialog"]')
    if dialog.count() == 0:
        dialog = session.page.locator('.el-dialog:has([data-testid="project-profile-save"])')
    dialog.wait_for(state="visible", timeout=10000)
    return dialog


def _dialog_closed(session):
    session.page.wait_for_function(
        """() => {
            const d = document.querySelector('[data-testid="project-profile-dialog"]');
            const s = document.querySelector('[data-testid="project-profile-save"]');
            return (!d || d.offsetParent === null) && (!s || s.offsetParent === null);
        }""",
        timeout=10000,
    )


def test_project_profile_manual_edit(session, base_url):
    suffix = _suffix()
    _, project = create_project_api(
        base_url,
        f"E2E 档案编辑项目 {suffix}",
        tests=[["验收集", "/data/test_e2e_profile", f"验收描述 {suffix}"]],
    )
    project_id = project["id"]
    info = list(project["info"])
    assert project["version"] == 1
    assert len(info) == 6
    dataset_before = project["dataset"]
    tests_before = project["tests"]

    session.login_demo(1)
    session.wait_overview()
    session.page.goto(base_url + f"/projects/{project_id}")
    session.wait_for(session.tid("project-title"))
    assert "v1" in session.tid("project-title").inner_text()

    # 1) 打开弹窗：预填当前 6 个字段，未改动时保存按钮禁用
    dialog = _open_profile_dialog(session)
    assert "编辑项目档案" in _flat(dialog.inner_text())
    for i in range(6):
        field = session.tid(f"project-profile-field-{i}")
        field.wait_for(state="visible")
        assert field.input_value() == info[i], f"字段 {i} 预填值不符"
    assert session.tid("project-profile-save").is_disabled()

    # 2) 修改指标与约束并保存 -> 生成新配置版本 v2，页面档案区显示新值
    new_metrics = "清晰度、噪声"
    new_constraint = f"仅训练模型，不改测试集 {suffix}"
    session.tid("project-profile-field-4").fill(new_metrics)
    session.tid("project-profile-field-5").fill(new_constraint)
    save = session.tid("project-profile-save")
    session.page.wait_for_function(
        "() => { const b = document.querySelector('[data-testid=\"project-profile-save\"]'); return b && !b.disabled }",
        timeout=5000,
    )
    save.click()
    _dialog_closed(session)
    session.wait_tid_text("project-title", "v2")
    _wait_body_contains(session, new_metrics)
    _wait_body_contains(session, new_constraint)
    body = _flat(session.page.locator(".page").inner_text())
    assert new_metrics in body and new_constraint in body
    assert "D1" in body, f"数据版本不应变化：{body}"
    _wait_body_contains(session, "验收集")
    _assert_no_overflow(session, "项目页手动编辑档案后")

    saved = _get_project_api(base_url, project_id)
    assert saved["version"] == 2
    assert saved["info"][4] == new_metrics and saved["info"][5] == new_constraint
    assert saved["metric_keys"] == [0, 1]
    assert saved["metric_names"][:2] == ["清晰度", "噪声"]
    assert saved["dataset"] == dataset_before and saved["dataset_version"] == 1
    assert saved["tests"] == tests_before
    _shot(session, "profile-edit-saved-desktop.png", full_page=True)

    # 3) 刷新页面后新值与版本号仍保留，数据版本/测试集未丢失
    session.page.reload()
    session.wait_for(session.tid("project-title"))
    session.wait_tid_text("project-title", "v2")
    _wait_body_contains(session, new_metrics)
    _wait_body_contains(session, new_constraint)
    body = _flat(session.page.locator(".page").inner_text())
    assert "D1" in body and "验收集" in body
    assert session.page.locator('[data-testid="project-test-desc"]').count() >= 1

    # 再次打开弹窗，预填值应为已保存的新值
    dialog = _open_profile_dialog(session)
    assert session.tid("project-profile-field-4").input_value() == new_metrics
    assert session.tid("project-profile-field-5").input_value() == new_constraint
    session.tid("project-profile-cancel").click()
    _dialog_closed(session)


def test_project_profile_validation_and_cancel(session, base_url):
    suffix = _suffix()
    _, project = create_project_api(base_url, f"E2E 档案校验项目 {suffix}")
    project_id = project["id"]
    info = list(project["info"])

    session.login_demo(1)
    session.wait_overview()
    session.page.goto(base_url + f"/projects/{project_id}")
    session.wait_for(session.tid("project-title"))

    # 1) 清空某字段 -> 保存按钮禁用
    dialog = _open_profile_dialog(session)
    session.tid("project-profile-field-5").fill("")
    assert session.tid("project-profile-save").is_disabled()
    # 仅空白字符同样禁用
    session.tid("project-profile-field-5").fill("   ")
    assert session.tid("project-profile-save").is_disabled()
    # 恢复为原值 -> 仍禁用（无差异）
    session.tid("project-profile-field-5").fill(info[5])
    assert session.tid("project-profile-save").is_disabled()

    # 2) Escape 关闭后原值不变，未产生新版本
    session.page.keyboard.press("Escape")
    _dialog_closed(session)
    body = _flat(session.page.locator(".page").inner_text())
    assert info[5] in body and "v1" in session.tid("project-title").inner_text()
    assert _get_project_api(base_url, project_id)["version"] == 1

    # 3) 指标无法识别 -> 弹窗内显示错误且不关闭，不产生新版本
    dialog = _open_profile_dialog(session)
    assert session.tid("project-profile-field-5").input_value() == info[5]
    assert session.tid("project-profile-error").count() == 0
    session.tid("project-profile-field-4").fill("、、、")
    session.tid("project-profile-save").click()
    err = session.wait_for(session.tid("project-profile-error"))
    assert "未识别到可用指标" in _flat(err.inner_text())
    assert session.tid("project-profile-save").count() == 1
    assert session.tid("project-profile-dialog").is_visible()
    assert _get_project_api(base_url, project_id)["version"] == 1

    # 4) 跨领域修改研究任务 -> 弹窗内显示错误
    session.tid("project-profile-field-4").fill(info[4])
    session.tid("project-profile-field-1").fill("语音降噪")
    session.tid("project-profile-save").click()
    session.page.wait_for_function(
        """() => {
            const e = document.querySelector('[data-testid="project-profile-error"]');
            return !!e && e.textContent.includes('已有项目不能跨领域修改');
        }""",
        timeout=10000,
    )
    assert _get_project_api(base_url, project_id)["version"] == 1

    # 5) 取消关闭弹窗；重新打开后错误已清空且字段恢复为原值
    session.tid("project-profile-cancel").click()
    _dialog_closed(session)
    body = _flat(session.page.locator(".page").inner_text())
    assert info[1] in body and info[4] in body
    assert "v1" in session.tid("project-title").inner_text()

    dialog = _open_profile_dialog(session)
    assert session.tid("project-profile-error").count() == 0
    for i in range(6):
        assert session.tid(f"project-profile-field-{i}").input_value() == info[i]
    session.tid("project-profile-cancel").click()
    _dialog_closed(session)
    assert _get_project_api(base_url, project_id)["version"] == 1
    # 上面两次是刻意触发的 422 校验错误（界面已正确展示），从浏览器错误收集中剔除这两次预期响应
    session.errors = [e for e in session.errors if "/profile" not in e and "Failed to load resource" not in e]
    _assert_no_overflow(session, "项目页档案校验后")
