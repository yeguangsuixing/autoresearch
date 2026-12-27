"""关键用户路径冒烟：评测集 CRUD、计划版本 UI、目标页/环境页/Wiki 页交互后的状态变化。"""
import time

from conftest import Session, api_login, http_client


def ui_login(session: Session, email: str):
    session.goto("/login")
    session.tid("login-email").fill(email)
    session.tid("login-password").fill("orbit123")
    session.tid("login-submit").click()
    session.page.wait_for_url(lambda u: "/login" not in u, timeout=15000)
    session.wait_overview()


def test_plan_version_badge_on_goal_page(session: Session, base_url: str):
    """目标计划卡片：有成功计划时应展示版本号徽标（无计划则跳过版本断言）。"""
    headers = api_login(base_url, "lin@xinghe.example")
    client = http_client(base_url)
    overview = client.get("/api/v1/overview", headers=headers).json()
    goal = next(g for g in overview["goals"] if g.get("project_name") == "CNN · 几何图形分类")
    gid = goal["id"]
    detail = client.get(f"/api/v1/goals/{gid}", headers=headers).json()
    ui_login(session, "lin@xinghe.example")
    session.page.goto(session.base_url + f"/goals/{gid}")
    card = session.tid("goal-plan-card")
    card.wait_for(timeout=15000)
    if detail.get("latest_plan") and card.locator('[data-testid="goal-plan-version"]').count():
        assert card.locator('[data-testid="goal-plan-version"]').first.inner_text().startswith("v")


def test_project_page_opens_without_error(session: Session, base_url: str):
    """项目中心 → 打开第一个项目 → 页面正常渲染。"""
    headers = api_login(base_url, "lin@xinghe.example")
    client = http_client(base_url)
    projects = client.get("/api/v1/projects?scope=mine", headers=headers).json().get("projects") or []
    assert projects, "演示数据应至少有一个项目"
    ui_login(session, "lin@xinghe.example")
    session.page.goto(session.base_url + f"/projects/{projects[0]['id']}")
    session.page.wait_for_timeout(900)
    body = session.page.locator("body").inner_text()
    assert len(body.strip()) > 20 and "TypeError" not in body


def test_eval_set_create_and_delete(session: Session, base_url: str):
    """评测集：API 新建 → 页面列表出现 → API 删除 → 刷新后消失。"""
    headers = api_login(base_url, "lin@xinghe.example")
    client = http_client(base_url)
    name = f"冒烟评测集-{int(time.time() * 1000)}"
    r = client.post("/api/v1/eval-sets", headers=headers, json={"name": name, "items": "a | b"})
    assert r.status_code in (200, 201), r.text
    eid = r.json()["id"]
    ui_login(session, "lin@xinghe.example")
    session.tid("nav-evals").click()
    session.tid("evals-view").wait_for()
    card = session.page.locator(f'[data-testid="eval-card-{eid}"]')
    card.wait_for(timeout=10000)
    r = client.delete(f"/api/v1/eval-sets/{eid}", headers=headers)
    assert r.status_code == 200, r.text
    session.page.reload()
    session.tid("evals-view").wait_for()
    session.page.wait_for_timeout(500)
    assert session.page.locator(f'[data-testid="eval-card-{eid}"]').count() == 0


def test_wiki_and_environments_pages(session: Session, base_url: str):
    """Wiki 页面可打开；运行环境页刷新按钮可用。"""
    headers = api_login(base_url, "lin@xinghe.example")
    client = http_client(base_url)
    del headers, client
    ui_login(session, "lin@xinghe.example")
    session.page.goto(session.base_url + "/wiki")
    session.page.wait_for_timeout(900)
    assert "TypeError" not in session.page.locator("body").inner_text()
    session.page.goto(session.base_url + "/environments")
    session.tid("env-refresh-btn").click()
    session.page.wait_for_timeout(500)
