"""全路由冒烟：以普通业务账号遍历前端所有页面，要求无控制台错误、无 4xx/5xx 接口响应。

覆盖范围来自 frontend/src/router/index.ts（公开页 /login 单独由登录用例覆盖）。
"""
from conftest import Session, api_login, http_client


def _api(base_url: str) -> tuple[dict, object]:
    headers = api_login(base_url, "lin@xinghe.example")
    return headers, http_client(base_url)


def test_all_pages_render_without_console_or_http_errors(session: Session, base_url: str):
    headers, client = _api(base_url)
    overview = client.get("/api/v1/overview", headers=headers).json()
    goals = overview.get("goals") or []
    assert goals, "演示数据应至少有一个目标"
    goal_id = goals[0]["id"]
    projects = client.get("/api/v1/projects?scope=mine", headers=headers).json().get("projects") or []
    assert projects, "演示数据应至少有一个项目"
    project_id = projects[0]["id"]
    draft = client.post("/api/v1/projects/chat-drafts", headers=headers, json={"kind": "new"}).json()
    draft_id = draft["id"]
    exps = client.get(
        f"/api/v1/goals/{goal_id}/experiments", params={"page": 1, "page_size": 5}, headers=headers
    ).json()
    exp_ids = [e["id"] for e in (exps.get("items") or [])[:2]]

    pages = [
        # 页面路由清单来自 frontend/src/router/index.ts
        "/",
        "/projects",
        f"/projects/{project_id}",
        "/environments",
        "/evals",
        f"/chat/{draft_id}",
        f"/goals/{goal_id}",
        f"/goals/{goal_id}/compare" + (("?ids=" + ",".join(str(x) for x in exp_ids)) if exp_ids else ""),
        "/storage",
        "/ops",
        "/quality",
        "/evolution",
        "/wiki",
        "/admin",
    ]

    # 通过演示账号按钮登录（与真实用户路径一致）
    session.login_demo(1)
    session.wait_overview()

    failures: list[str] = []
    for path in pages:
        session.errors.clear()
        session.page.goto(base_url + path)
        session.page.wait_for_timeout(900)
        # 页面正文必须有可见内容（不能是空白或崩溃页）
        body_text = (session.page.locator("body").inner_text() or "").strip()
        errs = list(session.errors)
        if errs:
            failures.append(f"{path}: " + " | ".join(errs[:6]))
        if len(body_text) < 20 or "TypeError" in body_text or "Cannot read properties" in body_text:
            failures.append(f"{path}: 页面疑似空白/报错（文本长度 {len(body_text)}）")
    assert not failures, "页面冒烟失败：\n" + "\n".join(failures)
