"""快速冒烟 E2E（CI 的 e2e job 运行本文件）。

覆盖：演示账号登录与侧边导航、评测集与基准 CRUD、运维「用量与成本 / GPU 统计」、
个人设置「我的用量」、实验并排对比页。所有用例只依赖演示种子数据，不访问外网。
"""

import time

from conftest import Session, api_login, http_client


def ui_login(session: Session, email: str):
    """通过登录表单（邮箱 + 密码）登录并等待全局总览加载完成。"""
    session.goto("/login")
    session.tid("login-email").fill(email)
    session.tid("login-password").fill("orbit123")
    session.tid("login-submit").click()
    session.page.wait_for_url(lambda u: "/login" not in u, timeout=15000)
    session.wait_overview()


def test_login_nav_and_pages(session):
    ui_login(session, "lin@xinghe.example")
    # 企业管理员可见完整业务菜单 + 运维 / 管理入口
    for key in ("overview", "projects", "environments", "evals", "research", "storage", "wiki", "ops", "admin"):
        assert session.tid("nav-" + key).is_visible(), f"缺少导航项 {key}"

    session.tid("nav-evals").click()
    session.page.wait_for_url("**/evals")
    session.tid("evals-view").wait_for()

    session.tid("nav-environments").click()
    session.page.wait_for_url("**/environments")
    session.tid("env-refresh-btn").wait_for()

    session.tid("nav-ops").click()
    session.page.wait_for_url("**/ops")
    session.tid("ops-tab-overview").wait_for()


def test_eval_set_and_benchmark_flow(session, base_url):
    ui_login(session, "lin@xinghe.example")
    session.tid("nav-evals").click()
    session.tid("evals-view").wait_for()

    name = f"冒烟评测集-{int(time.time() * 1000)}"
    session.tid("evals-new-btn").click()
    session.tid("eval-name").fill(name)
    session.tid("eval-items").fill("你好 | hello\n再见 | bye")
    session.wait_tid_text("eval-items-count", "2")
    session.tid("eval-save").click()

    card = session.page.locator('[data-testid^="eval-card-"]', has_text=name).first
    card.wait_for(timeout=15000)
    assert "2 条用例" in card.locator('[data-testid="eval-item-count"]').inner_text()

    # 添加基准
    card.locator('[data-testid^="eval-add-bench-"]').click()
    session.tid("bench-name").fill("基线")
    session.tid("bench-target").fill("0.9")
    session.tid("bench-save").click()
    bench_row = card.locator('[data-testid^="eval-bench-row-"]', has_text="基线").first
    bench_row.wait_for(timeout=15000)
    assert "0.9" in bench_row.inner_text()

    # 后端数据校验：用例逐行解析与基准落库
    headers = api_login(base_url, "lin@xinghe.example")
    client = http_client(base_url)
    r = client.get("/api/v1/eval-sets", params={"q": name}, headers=headers)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert len(items) == 1 and items[0]["item_count"] == 2, r.text
    detail = client.get(f"/api/v1/eval-sets/{items[0]['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    dto = detail.json()
    assert [it["input"] for it in dto["items"]] == ["你好", "再见"]
    assert dto["items"][0]["expected"] == "hello"
    assert len(dto["benchmarks"]) == 1 and dto["benchmarks"][0]["name"] == "基线"


def test_usage_and_gpu_pages(session):
    ui_login(session, "lin@xinghe.example")
    session.tid("nav-ops").click()
    session.tid("ops-tab-usage").wait_for()
    session.tid("ops-tab-usage").click()
    session.tid("ops-usage-totals").wait_for(timeout=15000)
    assert "定价版本" in session.tid("ops-usage-pricing").inner_text()
    assert session.tid("ops-usage-requests").is_visible()

    session.tid("ops-tab-gpu").click()
    session.tid("ops-gpu-hours-totals").wait_for(timeout=15000)
    assert session.tid("ops-gpu-refresh").is_visible()

    # 个人设置 → 我的用量
    session.tid("nav-overview").click()
    session.wait_overview()
    session.tid("open-settings").click()
    session.tid("settings-tab-usage").click()
    session.tid("usage-totals").wait_for(timeout=15000)
    assert session.tid("usage-requests").is_visible()
    assert session.tid("usage-cost").is_visible()


def test_experiment_compare_page(session, base_url):
    ui_login(session, "lin@xinghe.example")
    headers = api_login(base_url, "lin@xinghe.example")
    client = http_client(base_url)
    overview = client.get("/api/v1/overview", headers=headers).json()
    goal = next(g for g in overview["goals"] if g.get("project_name") == "CNN · 几何图形分类")
    goal_id = goal["id"]
    exps = client.get(f"/api/v1/goals/{goal_id}/experiments", params={"page": 1, "page_size": 5}, headers=headers).json()
    items = exps["items"]
    assert len(items) >= 2, exps
    ids = [items[0]["id"], items[1]["id"]]

    session.page.goto(session.base_url + f"/goals/{goal_id}/compare")
    session.tid("compare-view").wait_for(timeout=15000)
    session.tid(f"compare-pick-{ids[0]}").wait_for(timeout=15000)
    session.tid(f"compare-pick-{ids[0]}").click()
    session.tid(f"compare-pick-{ids[1]}").click()
    session.tid(f"compare-col-{ids[0]}").wait_for(timeout=15000)
    assert session.page.locator('[data-testid^="compare-col-"]').count() == 2
    session.tid("compare-row-result").wait_for()
    assert "EXP-" in session.page.locator('[data-testid="compare-table"]').inner_text()
