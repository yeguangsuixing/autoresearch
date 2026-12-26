"""语音唤醒项目 · 目标条件端到端验证：

1. 创建语音唤醒项目（研究任务含「语音唤醒」），项目页显示项目类型徽标与测试集类型徽标。
2. 在项目页修改测试集类型（唤醒测试集 / 误唤醒测试集），并追加带类型的新测试集。
3. 打开新建目标弹窗：统一目标要求区默认 1 条整体要求（2 个整体指标可选），类型下拉含
   唤醒率/误唤醒次数 4 类按测试集要求；添加单个唤醒率、多个平均唤醒率、误唤醒总次数 3 条条件并提交。
4. 目标页显示条件摘要；API 校验目标条件与自动并入的测试集。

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


def _wait_tid_contains(session, testid, text, timeout=15000):
    session.page.wait_for_function(
        """([sel, t]) => [...document.querySelectorAll(sel)].some((e) => (e.textContent || '').includes(t))""",
        arg=[f'[data-testid="{testid}"]', text],
        timeout=timeout,
    )


def _option_values(session, testid):
    return session.page.locator(f'[data-testid="{testid}"] option').evaluate_all("els => els.map((e) => e.value)")


def _test_kind(entry):
    return entry[3] if isinstance(entry, list) and len(entry) > 3 else ""


def test_wake_word_project_goal_conditions(session, base_url):
    suffix = _suffix()
    project_name = f"E2E 语音唤醒项目 {suffix}"
    goal_name = f"唤醒率目标 {suffix}"
    wake_a = f"唤醒测试集A-{suffix}"
    wake_b = f"唤醒测试集B-{suffix}"
    false_wake_x = f"误唤醒测试集X-{suffix}"
    normal_set = f"普通测试集-{suffix}"

    _, project = create_project_api(
        base_url,
        project_name,
        task="语音唤醒模型训练",
        tests=[
            [wake_a, "/data/test_wake_a", "唤醒场景 A"],
            [false_wake_x, "/data/test_fw_x", "误唤醒场景 X"],
            [normal_set, "/data/test_normal", "普通场景"],
        ],
    )
    project_id = project["id"]
    assert project.get("task_type") == "wake_word", f"项目未识别为语音唤醒：{project.get('task_type')}"
    assert len(project.get("metric_names") or []) == 2
    defs = project.get("metric_defs") or []
    assert [d.get("key") for d in defs] == ["wake_rate", "false_wake_count"], defs

    session.login_demo(1)
    session.wait_overview()
    session.page.goto(base_url + f"/projects/{project_id}")
    session.wait_for(session.tid("project-title"))

    # 1) 项目类型徽标与测试集类型徽标（helper 显式登记「基准测试集」，追加的 3 个测试集在其后）
    badge = session.wait_for(session.tid("project-type-badge"))
    assert "语音唤醒" in badge.inner_text()
    session.wait_for(session.tid("project-test-kind-3"))
    for i in range(4):
        assert "普通测试集" in session.tid(f"project-test-kind-{i}").inner_text()

    # 2) 修改测试集类型：唤醒（wake_a）/ 误唤醒（false_wake_x）
    session.tid("test-kind-1").select_option("wake")
    session.wait_tid_text("project-test-kind-1", "唤醒测试集")
    session.tid("test-kind-2").select_option("false_wake")
    session.wait_tid_text("project-test-kind-2", "误唤醒测试集")
    assert "普通测试集" in session.tid("project-test-kind-3").inner_text()

    proj = _get_project_api(base_url, project_id)
    assert len(proj["tests"]) == 4, proj["tests"]
    assert _test_kind(proj["tests"][1]) == "wake", proj["tests"][1]
    assert _test_kind(proj["tests"][2]) == "false_wake", proj["tests"][2]
    assert _test_kind(proj["tests"][3]) == ""

    # 追加带类型的新测试集（唤醒测试集 B）：先打开追加弹窗，提交成功后弹窗自动关闭
    session.tid("open-append-test").click()
    session.wait_for(session.tid("add-test-kind"))
    session.tid("add-test-name").fill(wake_b)
    session.tid("add-test-path").fill("/data/test_wake_b")
    session.tid("add-test-desc").fill("唤醒场景 B")
    session.tid("add-test-kind").select_option("wake")
    session.tid("append-test-btn").click()
    session.tid("append-test-dialog").wait_for(state="hidden", timeout=15000)
    _wait_tid_contains(session, "project-test-kind-4", "唤醒测试集")
    proj = _get_project_api(base_url, project_id)
    assert len(proj["tests"]) == 5, proj["tests"]
    assert proj["tests"][4][0] == wake_b and _test_kind(proj["tests"][4]) == "wake", proj["tests"][4]
    _shot(session, "wake-goal-project-tests.png", full_page=True)

    # 3) 新建目标：统一目标要求区（唤醒项目不再提供整体指标，默认 1 条按测试集条件）
    session.tid("project-new-goal").click()
    session.wait_for(session.tid("target-name"))
    assert "模拟模式" in session.tid("target-env-info").inner_text()
    assert session.tid("target-requirements").count() == 1
    assert session.tid("target-add-req").count() == 1
    assert session.tid("req-type-0").count() == 1
    assert session.tid("req-value-0").count() == 1
    assert session.tid("req-value-1").count() == 0
    overall_values = _option_values(session, "req-type-0")
    assert all(not v.startswith("overall:") for v in overall_values), f"唤醒项目不应出现整体指标：{overall_values}"
    assert "wake_rate|avg" in overall_values, f"缺少按测试集条件：{overall_values}"
    # 默认行即平均唤醒率（多唤醒测试集），默认已勾选全部唤醒测试集
    assert session.tid(f"req-tests-0-{wake_a}").count() == 1
    assert session.tid(f"req-tests-0-{wake_b}").count() == 1
    assert session.tid(f"req-tests-0-{false_wake_x}").count() == 0
    assert "整体指标" not in session.tid("target-tests-note").inner_text()
    session.tid("target-name").fill(goal_name)

    # 条件 0：默认行改为单个唤醒测试集的唤醒率 ≥ 95%
    session.tid("req-type-0").select_option("wake_rate|single")
    session.tid("req-test-0").select_option(wake_a)
    session.tid("req-value-0").fill("95")
    session.wait_tid_text("req-preview-0", f"{wake_a} 唤醒率 ≥ 95%")

    # 条件 1：多个唤醒测试集的平均唤醒率 ≥ 93%
    session.tid("target-add-req").click()
    session.wait_for(session.tid("req-type-1"))
    type_values = _option_values(session, "req-type-1")
    for expected in (
        "wake_rate|single",
        "wake_rate|avg",
        "false_wake_count|single",
        "false_wake_count|sum",
    ):
        assert expected in type_values, f"缺少要求类型 {expected}：{type_values}"
    # 唤醒率条件只列出唤醒测试集
    test_values = _option_values(session, "req-test-1")
    assert wake_a in test_values, f"单个唤醒测试集下拉缺少 {wake_a}：{test_values}"
    assert wake_b in test_values, f"单个唤醒测试集下拉缺少 {wake_b}：{test_values}"
    assert false_wake_x not in test_values, f"唤醒测试集下拉不应包含误唤醒测试集：{test_values}"
    assert normal_set not in test_values, f"唤醒测试集下拉不应包含普通测试集：{test_values}"
    session.tid("req-type-1").select_option("wake_rate|avg")
    assert session.tid(f"req-tests-1-{wake_a}").count() == 1
    assert session.tid(f"req-tests-1-{wake_b}").count() == 1
    assert session.tid(f"req-tests-1-{false_wake_x}").count() == 0
    session.tid(f"req-tests-1-{wake_a}").check()
    session.tid(f"req-tests-1-{wake_b}").check()
    session.tid("req-value-1").fill("93")
    _wait_tid_contains(session, "req-preview-1", "平均唤醒率")
    assert "93%" in session.tid("req-preview-1").inner_text()

    # 条件 2：误唤醒测试集的误唤醒总次数 ≤ 8
    session.tid("target-add-req").click()
    session.wait_for(session.tid("req-type-2"))
    session.tid("req-type-2").select_option("false_wake_count|sum")
    assert session.tid(f"req-tests-2-{false_wake_x}").count() == 1
    assert session.tid(f"req-tests-2-{wake_a}").count() == 0
    session.tid(f"req-tests-2-{false_wake_x}").check()
    session.tid("req-value-2").fill("8")
    _wait_tid_contains(session, "req-preview-2", "总误唤醒次数")
    assert "8" in session.tid("req-preview-2").inner_text()

    assert session.tid("target-error").count() == 0
    _shot(session, "wake-goal-target-dialog.png", full_page=True)
    session.tid("target-submit").click()
    session.page.wait_for_url("**/goals/*", timeout=15000)
    session.wait_for(session.tid("goal-title"))
    goal_id = int(session.page.url.rstrip("/").split("/")[-1])

    # 4) 目标页显示条件摘要
    strip = session.wait_for(session.tid("goal-condition-strip"))
    assert "目标条件" in strip.inner_text()
    tokens = ["唤醒率", "平均唤醒率", "总误唤醒次数", "95", "93", "8"]
    session.page.wait_for_function(
        """(tokens) => {
            const els = [0, 1, 2].map((i) => document.querySelector(`[data-testid="goal-condition-${i}"]`))
            if (els.some((e) => !e)) return false
            const t = els.map((e) => e.textContent || '').join(' | ')
            return tokens.every((k) => t.includes(k))
        }""",
        arg=tokens,
        timeout=15000,
    )
    cond_texts = [_flat(session.tid(f"goal-condition-{i}").inner_text()) for i in range(3)]
    joined = " | ".join(cond_texts)
    for token in tokens:
        assert token in joined, f"目标页条件摘要缺少 {token!r}：{joined}"
    _shot(session, "wake-goal-detail-conditions.png", full_page=True)

    # API 校验目标条件与自动并入的测试集
    goal = _get_goal_api(base_url, goal_id)
    assert len(goal.get("target") or []) == 2
    assert goal["target"][0] is None and goal["target"][1] is None, goal.get("target")
    conds = goal.get("conditions") or []
    assert len(conds) == 3, conds
    by_scope = {(c.get("metric"), c.get("scope")): c for c in conds}
    c0 = by_scope[("wake_rate", "single")]
    assert c0.get("tests") == [wake_a] and c0.get("op") == "ge" and float(c0.get("value")) == 95
    c1 = by_scope[("wake_rate", "avg")]
    assert set(c1.get("tests") or []) == {wake_a, wake_b} and c1.get("op") == "ge" and float(c1.get("value")) == 93
    c2 = by_scope[("false_wake_count", "sum")]
    assert c2.get("tests") == [false_wake_x] and c2.get("op") == "le" and float(c2.get("value")) == 8
    goal_tests = [t[0] for t in (goal.get("tests") or [])]
    for name in (wake_a, wake_b, false_wake_x):
        assert name in goal_tests, f"条件引用的测试集未并入目标：{goal_tests}"
