"""对话输入框附近上下文占用信息（ContextMeter）与手动压缩的端到端验证。

E2E 服务以 ORBIT_LLM_AGENTS_ENABLED=false 启动：配置了模型与上下文窗口时占用条可正常展示
（已用 / 总量 / 百分比 / 占比条 / 图例）；点击手动压缩会因无可用模型返回 409，页面在占用条附近
显示具体错误而不崩溃。未配置上下文窗口时展示「未配置上下文窗口」并禁用压缩按钮。
"""

import json
import os
import secrets
import time
from pathlib import Path

from conftest import Session, api_login, http_client
from test_fullstack import ensure_agent_config

DEMO_MEMBER_EMAIL = "lin@xinghe.example"


def _suffix() -> str:
    return f"{int(time.time() * 1000) % 100000000}-{secrets.token_hex(2)}"


def _headers(base_url):
    return api_login(base_url, DEMO_MEMBER_EMAIL)


def _delete_draft_api(base_url, draft_id):
    if draft_id is None:
        return
    try:
        http_client(base_url).delete(f"/api/v1/projects/chat-drafts/{draft_id}", headers=_headers(base_url), timeout=20)
    except Exception:
        pass


def _shot(session, name, full_page=False):
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    out = Path(__file__).resolve().parent / "test-results" / worker
    out.mkdir(parents=True, exist_ok=True)
    p = out / name
    session.page.screenshot(path=str(p), full_page=full_page)
    return str(p)


def test_context_meter_display_and_manual_compact_error(browser, base_url):
    suffix = _suffix()
    draft_id = None
    context = browser.new_context(viewport={"width": 1440, "height": 1000})
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    s = Session(page, base_url)
    try:
        ensure_agent_config(base_url)
        headers = _headers(base_url)
        client = http_client(base_url)
        r = client.post("/api/v1/projects/chat-drafts", headers=headers, json={"kind": "new"}, timeout=20)
        assert r.status_code == 200, r.text
        draft = r.json()
        draft_id = draft["id"]
        ctx = draft["context"]
        assert ctx["configured"] is True and ctx["total"] == 32000
        assert [p["key"] for p in ctx["parts"]] == ["system", "tools", "context", "summary", "messages"]

        for text in [f"名称：上下文占用 E2E 项目 {suffix}", "任务：CNN 图像分类"]:
            rr = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/messages", headers=headers, json={"text": text}, timeout=20)
            assert rr.status_code == 200, rr.text

        s.login_demo(1)
        s.wait_overview()
        page.goto(base_url + f"/chat/{draft_id}")
        s.wait_for(s.tid("chat-context-meter"))

        detail = client.get(f"/api/v1/projects/chat-drafts/{draft_id}", headers=headers, timeout=20).json()
        api_ctx = detail["context"]
        summary = s.tid("chat-context-summary").inner_text()
        assert "已用" in summary and "%" in summary
        assert summary == f"已用 {api_ctx['used']} / {api_ctx['total']} tokens（{api_ctx['percent']}%）", summary

        assert s.tid("chat-context-bar").count() == 1
        for key in ("system", "tools", "context", "summary", "messages"):
            seg = s.tid(f"chat-context-seg-{key}")
            assert seg.count() == 1, key
            assert seg.evaluate("e => e.style.width") != ""
            assert seg.evaluate("e => e.style.background || e.style.backgroundColor") != ""
            assert s.tid(f"chat-context-legend-{key}").count() == 1, key
        assert s.tid("chat-context-seg-free").count() == 1
        assert s.tid("chat-context-legend-free").count() == 1

        # 占比条各段宽度（含剩余段）合计约为 100%
        width_sum = page.evaluate(
            """() => [...document.querySelectorAll('[data-testid="chat-context-bar"] > span')]
                .reduce((s, e) => s + parseFloat(e.style.width || '0'), 0)"""
        )
        assert 99.0 <= width_sum <= 101.5, width_sum

        btn = s.tid("chat-compact-btn")
        assert btn.inner_text() == "手动压缩"
        assert btn.is_enabled()

        # E2E 服务关闭了真实 Agent 角色 → 点击手动压缩得到 409 具体错误，显示在占用条附近且不崩溃
        btn.click()
        err = s.wait_for(s.tid("chat-compact-error"))
        err_text = err.inner_text()
        assert "未配置可用的模型" in err_text and "压缩" in err_text, err_text
        page.wait_for_function(
            """() => (document.querySelector('[data-testid="chat-compact-btn"]')?.textContent || '').trim() === '手动压缩'""",
            timeout=15000,
        )
        assert not errors, errors

        # 未配置上下文窗口（拦截 GET 草稿响应）：摘要提示未配置且压缩按钮禁用
        def _unconfigured(route):
            resp = route.fetch()
            data = resp.json()
            c = data.get("context") or {}
            c.update({"configured": False, "total": 0, "percent": 0.0, "used": 0, "free": 0, "over": False})
            c["parts"] = [dict(p, percent=0.0) for p in c.get("parts", [])]
            data["context"] = c
            route.fulfill(
                status=resp.status,
                headers={"content-type": "application/json; charset=utf-8"},
                body=json.dumps(data, ensure_ascii=False),
            )

        pattern = f"**/api/v1/projects/chat-drafts/{draft_id}"
        page.route(pattern, _unconfigured)
        page.reload()
        s.wait_for(s.tid("chat-context-meter"))
        assert s.tid("chat-context-summary").inner_text() == "未配置上下文窗口"
        assert not s.tid("chat-compact-btn").is_enabled()
        assert s.tid("chat-compact-error").count() == 0
        page.unroute(pattern, _unconfigured)

        overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        assert overflow <= 1, f"ChatView 上下文占用条出现横向溢出：{overflow}px"
        _shot(s, "context-meter.png", full_page=True)
    finally:
        _delete_draft_api(base_url, draft_id)
        context.close()
