"""已有项目手动修改项目类型端到端验证：

1. 通过 API 创建 legacy 项目（研究任务「语音降噪」→ acoustic，3 指标）并创建一个目标（待开始）。
2. UI 登录进入项目页，把项目类型从声学改为「语音唤醒」：
   - 下拉选 wake_word，点击「修改类型」，在 ElMessageBox 确认框确认；
   - 断言项目类型徽标显示「语音唤醒」、测试集类型控件出现（test-kind-0 / add-test-kind）；
   - 打开新建目标弹窗，统一目标要求区默认 1 条整体要求，类型下拉含 2 个整体指标与 4 个按测试集选项
     （legacy 3 指标项目只有 3 个整体选项），添加要求后测试集选择区可见。
3. 通过 API 校验旧目标详情仍为旧 3 指标，项目当前 task_type == wake_word 且配置版本号增加。

测试数据带时间戳 + 随机后缀，可与其他用例并行运行。
截图保存在 e2e/test-results/<worker>/（已在 .gitignore 中忽略）。
"""

import os
import secrets
import time
from pathlib import Path

from conftest import api_login, http_client
from test_fullstack import create_project_api

DEMO_MEMBER_EMAIL = "lin@xinghe.example"


def _suffix() -> str:
    return f"{int(time.time() * 1000) % 100000000}-{secrets.token_hex(2)}"


def _headers(base_url):
    return api_login(base_url, DEMO_MEMBER_EMAIL)


def _flat(text: str) -> str:
    return " ".join(text.split())


def _shot(session, name, full_page=False):
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    out = Path(__file__).resolve().parent / "test-results" / worker
    out.mkdir(parents=True, exist_ok=True)
    p = out / name
    session.page.screenshot(path=str(p), full_page=full_page)
    return str(p)


def _get_project_api(base_url, project_id):
    r = http_client(base_url).get(f"/api/v1/projects/{project_id}", headers=_headers(base_url), timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def _get_goal_api(base_url, goal_id):
    r = http_client(base_url).get(f"/api/v1/goals/{goal_id}", headers=_headers(base_url), timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def _create_goal_api(base_url, project):
    tests = [[t[0], t[1]] for t in (project.get("tests") or [])]
    assert tests, "项目缺少独立测试集"
    payload = {
        "project_id": project["id"],
        "name": f"旧指标目标 {_suffix()}",
        "target": [3.5, 0.9, 0.5],
        "tests": tests,
    }
    r = http_client(base_url).post("/api/v1/goals", headers=_headers(base_url), json=payload, timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def test_project_change_task_type_to_wake_word(session, base_url):
    suffix = _suffix()
    project_name = f"E2E 类型修改项目 {suffix}"
    _, project = create_project_api(
        base_url,
        project_name,
        task="语音降噪",
        tests=[[f"降噪测试集-{suffix}", "/data/test_denoise", "降噪场景"]],
    )
    project_id = project["id"]
    assert project.get("task_type") == "acoustic", f"项目未识别为声学：{project.get('task_type')}"
    assert len(project.get("metric_names") or []) == 3, project.get("metric_names")
    assert len(project.get("metric_defs") or []) == 3, project.get("metric_defs")
    version_before = int(project.get("version") or 0)

    goal = _create_goal_api(base_url, project)
    goal_id = goal["id"]
    goal_before = _get_goal_api(base_url, goal_id)
    assert len(goal_before.get("metric_names") or []) == 3, goal_before.get("metric_names")
    assert len(goal_before.get("metric_defs") or []) == 3, goal_before.get("metric_defs")

    session.login_demo(1)
    session.wait_overview()
    session.page.goto(base_url + f"/projects/{project_id}")
    session.wait_for(session.tid("project-title"))

    # 1) 初始为声学：徽标「声学」，类型下拉存在且当前值为 acoustic，无测试集类型控件
    badge = session.wait_for(session.tid("project-type-badge"))
    assert "声学" in badge.inner_text(), badge.inner_text()
    type_select = session.wait_for(session.tid("project-type-select"))
    assert type_select.input_value() == "acoustic"
    assert session.tid("project-type-save").is_disabled()
    assert session.tid("test-kind-0").count() == 0

    # 2) 改为「语音唤醒」：下拉选择 -> 点击「修改类型」-> 确认框
    type_select.select_option("wake_word")
    save_btn = session.tid("project-type-save")
    session.page.wait_for_function(
        "() => { const b = document.querySelector('[data-testid=\"project-type-save\"]'); return b && !b.disabled }",
        timeout=5000,
    )
    save_btn.click()

    box = session.page.locator(".el-message-box")
    box.wait_for(state="visible", timeout=10000)
    box_text = _flat(box.inner_text())
    for token in ("修改项目类型", "新的配置版本", "已有目标保持原指标定义", "切离语音唤醒会清空测试集类型"):
        assert token in box_text, f"确认框缺少提示 {token!r}：{box_text}"
    _shot(session, "project-type-confirm.png")
    box.locator(".el-message-box__btns .el-button--primary").click()

    session.wait_tid_text("project-type-badge", "语音唤醒")
    session.wait_for(session.tid("project-type-select"))
    session.page.wait_for_function(
        "() => { const s = document.querySelector('[data-testid=\"project-type-select\"]'); return s && s.value === 'wake_word' }",
        timeout=10000,
    )
    assert session.tid("project-type-save").is_disabled()

    # 测试集类型控件出现（创建 helper 显式登记了 1 个「基准测试集」）
    session.wait_for(session.tid("test-kind-0"))
    assert "普通测试集" in session.tid("project-test-kind-0").inner_text()
    # 追加弹窗内才有 add-test-kind：打开弹窗确认后取消
    session.tid("open-append-test").click()
    session.wait_for(session.tid("add-test-kind"))
    assert session.tid("add-test-kind").count() == 1
    session.tid("append-test-cancel").click()
    session.tid("append-test-dialog").wait_for(state="hidden", timeout=15000)
    _shot(session, "project-type-changed.png", full_page=True)

    # 3) 新建目标弹窗：统一目标要求区，仅 2 个整体指标 + 按测试集选项
    session.tid("project-new-goal").click()
    session.wait_for(session.tid("target-name"))
    assert session.tid("target-requirements").count() == 1
    assert session.tid("target-add-req").count() == 1
    assert session.tid("req-type-0").count() == 1
    assert session.tid("req-value-0").count() == 1
    assert session.tid("req-value-1").count() == 0
    assert session.tid("req-value-2").count() == 0
    req_values = session.tid("req-type-0").locator("option").evaluate_all("els => els.map((e) => e.value)")
    for expected in (
        "overall:0",
        "overall:1",
        "wake_rate|single",
        "wake_rate|avg",
        "false_wake_count|single",
        "false_wake_count|sum",
    ):
        assert expected in req_values, f"缺少要求类型 {expected}：{req_values}"
    assert "overall:2" not in req_values, f"唤醒项目不应出现第 3 个整体指标：{req_values}"
    session.tid("target-add-req").click()
    session.wait_for(session.tid("req-type-1"))
    # 新增要求默认按测试集条件，测试集选择区始终可见（项目测试集未设类型时给出明确提示）
    assert session.tid("req-test-1").count() == 1
    empty_hint = session.wait_for(session.tid("req-tests-empty-1"))
    assert "唤醒测试集" in empty_hint.inner_text() and "类型" in empty_hint.inner_text()
    _shot(session, "project-type-target-dialog.png", full_page=True)
    dialog = session.page.locator(".el-dialog").filter(has=session.tid("target-name"))
    dialog.get_by_role("button", name="取消").click()
    session.page.wait_for_function(
        "() => { const e = document.querySelector('[data-testid=\"target-name\"]'); return !e || e.offsetParent === null }",
        timeout=10000,
    )

    # 4) API 校验：项目类型与版本、旧目标仍保留旧 3 指标
    proj = _get_project_api(base_url, project_id)
    assert proj.get("task_type") == "wake_word", proj.get("task_type")
    assert int(proj.get("version") or 0) > version_before, (version_before, proj.get("version"))
    assert [d.get("key") for d in (proj.get("metric_defs") or [])] == ["wake_rate", "false_wake_count"], proj.get("metric_defs")
    assert len(proj.get("metric_names") or []) == 2, proj.get("metric_names")

    old_goal = _get_goal_api(base_url, goal_id)
    assert len(old_goal.get("metric_names") or []) == 3, old_goal.get("metric_names")
    assert len(old_goal.get("metric_defs") or []) == 3, old_goal.get("metric_defs")
