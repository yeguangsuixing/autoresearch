"""执行者 Agent 过程对话框端到端验证。

E2E 服务以 ORBIT_LLM_AGENTS_ENABLED=false 启动：实验不经过真实 LLM Agent，
因此报告抽屉里「Agent 过程」对话框应展示「无记录」状态与空状态文案，输入区禁用；
带登录态调用接口时：GET /experiments/{id}/agent-trace 返回 status=none、
active=false、events=[]；POST /experiments/{id}/agent-messages 对未运行实验返回 409，
空文本返回 422。
"""

import os
from pathlib import Path


def _shot(session, name, full_page=False):
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    out = Path(__file__).resolve().parent / "test-results" / worker
    out.mkdir(parents=True, exist_ok=True)
    p = out / name
    session.page.screenshot(path=str(p), full_page=full_page)
    return str(p)


def _auth_headers(page):
    token = page.evaluate("localStorage.getItem('orbit_token') || ''")
    assert token, "页面缺少登录态 token"
    return {"Authorization": f"Bearer {token}"}


def _open_seed_report(session, base_url):
    """进入种子目标 1 的研究页，点击图谱最佳节点打开某实验的报告抽屉。"""
    session.login_demo(1)
    session.wait_overview()
    session.page.goto(base_url + "/goals/1")
    session.wait_for(session.page.locator('[data-testid="graph-svg"] g.gnode').first)
    session.wait_for(session.page.locator('[data-testid="graph-svg"] g.gnode.st-top').first)
    # 图谱在拖拽结束后 250ms 内忽略节点点击（防止拖拽误触）
    session.page.wait_for_timeout(300)
    session.page.locator('[data-testid="graph-svg"] g.gnode.st-top').first.click()
    session.wait_for(session.tid("report-drawer"))
    session.page.wait_for_selector('[data-testid="report-drawer"] section')
    session.wait_for(session.tid("open-exp-agent"))
    return session.tid("report-drawer")


def _close_agent_dialog(session):
    wrap = session.page.locator(".el-dialog").filter(has=session.tid("exp-agent-dialog"))
    wrap.locator(".el-dialog__headerbtn").click()
    session.page.wait_for_function(
        "() => !document.querySelector('[data-testid=\"exp-agent-dialog\"]')",
        timeout=15000,
    )


def test_experiment_agent_dialog_empty_state_and_api_contract(session, base_url):
    report = _open_seed_report(session, base_url)
    exp_badge = report.locator(".report-head .tag.gray").first.inner_text().strip()
    assert exp_badge.startswith("EXP-"), exp_badge

    with session.page.expect_response(
        lambda r: "/api/v1/experiments/" in r.url and r.url.endswith("/agent-trace") and r.status == 200,
        timeout=15000,
    ) as resp_info:
        session.tid("open-exp-agent").click()
    trace = resp_info.value.json()
    exp_id = trace["experiment_id"]
    serial = trace["serial"]
    assert trace["status"] == "none" and trace["active"] is False and trace["events"] == []

    dialog = session.wait_for(session.tid("exp-agent-dialog"))
    assert dialog.is_visible()
    dialog_wrap = session.page.locator(".el-dialog").filter(has=session.tid("exp-agent-dialog"))
    assert f"执行者 Agent · EXP-{serial}" in dialog_wrap.locator(".el-dialog__header").inner_text()

    # 状态标签：LLM Agent 在 E2E 中关闭，trace 为 none → 「无记录」
    session.wait_tid_text("exp-agent-status", "无记录")
    status = session.tid("exp-agent-status")
    assert status.inner_text().strip() == "无记录"
    assert "tag gray" in (status.get_attribute("class") or "")

    # 空状态文案与上下文区
    empty = session.wait_for(session.tid("exp-agent-empty"))
    assert empty.is_visible()
    assert "该实验暂无 Agent 执行记录" in empty.inner_text()
    ctx = session.wait_for(session.tid("exp-agent-context"))
    assert ctx.is_visible()
    ctx_text = ctx.inner_text().strip()
    assert ctx_text, "上下文区文案为空"
    assert "未配置上下文窗口" in ctx_text or "已用" in ctx_text, ctx_text

    # 未运行：输入框与发送按钮禁用，无时间线
    assert not session.tid("exp-agent-input").is_enabled()
    assert session.tid("exp-agent-input").is_disabled()
    assert session.tid("exp-agent-send").is_disabled()
    assert session.tid("exp-agent-thread").count() == 0
    _shot(session, "exp-agent-dialog-empty.png")

    # 关闭对话框：对话框消失，报告抽屉仍在
    _close_agent_dialog(session)
    assert not session.tid("exp-agent-dialog").is_visible()
    assert session.tid("report-drawer").count() == 1

    # 带登录态的页面请求校验接口契约
    headers = _auth_headers(session.page)
    req = session.page.request
    r = req.get(f"{base_url}/api/v1/experiments/{exp_id}/agent-trace", headers=headers, timeout=20000)
    assert r.status == 200, r.text()
    data = r.json()
    assert data["experiment_id"] == exp_id, data
    assert data["status"] == "none", data
    assert data["active"] is False, data
    assert data["events"] == [], data
    for key in ("serial", "model", "started_at", "finished_at", "summary", "error", "context"):
        assert key in data, f"trace 缺少字段 {key}"
    assert isinstance(data["context"], dict) and "total" in data["context"], data["context"]

    r = req.post(
        f"{base_url}/api/v1/experiments/{exp_id}/agent-messages",
        headers=headers,
        data={"text": "hello"},
        timeout=20000,
    )
    assert r.status == 409, f"未运行实验应返回 409，实际 {r.status}: {r.text()}"
    assert "未在运行" in r.text()

    for empty_text in ("", "   "):
        r = req.post(
            f"{base_url}/api/v1/experiments/{exp_id}/agent-messages",
            headers=headers,
            data={"text": empty_text},
            timeout=20000,
        )
        assert r.status == 422, f"空文本应返回 422（{empty_text!r}），实际 {r.status}: {r.text()}"

    # 再次打开对话框可正常展示（关闭后状态重置）
    with session.page.expect_response(
        lambda r: "/api/v1/experiments/" in r.url and r.url.endswith("/agent-trace") and r.status == 200,
        timeout=15000,
    ):
        session.tid("open-exp-agent").click()
    session.wait_for(session.tid("exp-agent-dialog"))
    session.wait_tid_text("exp-agent-status", "无记录")
    session.wait_for(session.tid("exp-agent-empty"))

    # 清理：关闭对话框与报告抽屉
    _close_agent_dialog(session)
    session.tid("report-close").click()
    session.page.wait_for_function(
        "() => !document.querySelector('[data-testid=\"report-drawer\"]')",
        timeout=15000,
    )
