import json, time
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8040"
out = Path("visual")
out.mkdir(exist_ok=True)
report = {"console_errors": [], "pages": {}}

def shot(pg, name):
    p = out / (name + ".png")
    pg.screenshot(path=str(p), full_page=False)
    return str(p)

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=r"C:\Program Files\Google\Chrome\Application\chrome.exe", headless=True, args=["--no-sandbox"])
    ctx = b.new_context(viewport={"width": 1440, "height": 1000})
    pg = ctx.new_page()
    pg.on("console", lambda m: report["console_errors"].append(m.text[:200]) if m.type == "error" else None)
    pg.on("pageerror", lambda e: report["console_errors"].append("PAGEERR " + str(e)[:200]))

    pg.goto(BASE + "/login"); pg.wait_for_timeout(1200)
    report["pages"]["login"] = {"shot": shot(pg, "01-login"), "demo_btns": pg.locator('[data-testid^="demo-account-"]').count(),
        "login_wrap_bg": pg.evaluate("getComputedStyle(document.querySelector('.login-wrap')).backgroundImage.slice(0,60)")}
    pg.locator('[data-testid="demo-account-1"]').click()
    pg.wait_for_function("() => { const e = document.querySelector('[data-testid=\"stat-goals\"]'); return e && e.textContent.trim() !== '—' && e.textContent.trim() !== '' }", timeout=15000)
    pg.wait_for_timeout(1500)
    gwrap = pg.locator(".graph-wrap.mini").first.bounding_box()
    svg_box = pg.locator('[data-testid="mini-graph-svg"]').first.bounding_box()
    nodes = pg.locator('[data-testid="mini-graph-svg"] g.gnode')
    first_node = nodes.first.bounding_box()
    report["pages"]["overview"] = {"shot": shot(pg, "02-overview"), "stats": pg.locator(".stats").inner_text().replace("\n", " | "),
        "graph_wrap": gwrap, "svg": svg_box, "nodes": nodes.count(), "first_node_box": first_node,
        "cards": pg.locator('[data-testid^="overview-goal-"]').count(),
        "sidebar_w": pg.evaluate("document.querySelector('.sidebar').getBoundingClientRect().width"),
        "overflow_x": pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")}

    pg.goto(BASE + "/goals/1"); pg.wait_for_selector('[data-testid="graph-svg"] g.gnode'); pg.wait_for_timeout(1200)
    gw = pg.locator(".graph-wrap.tall").first.bounding_box()
    sv = pg.locator('[data-testid="graph-svg"]').first.bounding_box()
    nb = pg.locator('[data-testid="graph-svg"] g.gnode.st-top').first.bounding_box()
    report["pages"]["research"] = {"shot": shot(pg, "03-research"), "graph_wrap": gw, "svg": sv, "top_node_box": nb,
        "nodes": pg.locator('[data-testid="graph-svg"] g.gnode').count(),
        "legend": pg.locator(".legend").inner_text().replace("\n", " "),
        "trend_chart_h": pg.evaluate("document.querySelector('[data-testid=\"trend-chart\"] canvas')?.height || 0"),
        "overflow_x": pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")}

    pg.locator('[data-testid="graph-svg"] g.gnode.st-top').first.click()
    pg.wait_for_selector('[data-testid="report-drawer"] section'); pg.wait_for_timeout(600)
    panel = pg.locator(".report-panel").bounding_box()
    report["pages"]["report"] = {"shot": shot(pg, "04-report"), "panel": panel, "sections": pg.locator('[data-testid="report-drawer"] section').count(),
        "text_len": len(pg.locator('[data-testid="report-drawer"]').inner_text())}
    pg.locator('[data-testid="open-review"]').first.click(); pg.wait_for_timeout(800)
    dlg = pg.locator(".review-dialog").bounding_box()
    report["pages"]["review"] = {"shot": shot(pg, "05-review"), "dialog": dlg, "files": pg.locator('[data-testid="review-files"] button').count(),
        "stats": pg.locator('[data-testid="review-stats"]').inner_text().replace("\n", " ")}
    pg.locator('[data-testid="review-back"]').click(); pg.wait_for_timeout(300)
    pg.locator('[data-testid="report-close"]').click(); pg.wait_for_timeout(300)
    pg.locator('[data-testid="tab-experience"]').click(); pg.wait_for_timeout(900)
    report["pages"]["experience"] = {"shot": shot(pg, "06-experience"), "rows": pg.locator("section.panel table tbody tr").count()}
    pg.locator('[data-testid="nav-storage"]').click(); pg.wait_for_timeout(900)
    report["pages"]["storage"] = {"shot": shot(pg, "07-storage"), "used": pg.locator('[data-testid="storage-used"]').inner_text()}
    ctx.close()

    m = b.new_context(viewport={"width": 390, "height": 844})
    mp = m.new_page()
    mp.goto(BASE + "/login"); mp.wait_for_timeout(1000)
    mp.locator('[data-testid="demo-account-1"]').click(); mp.wait_for_timeout(1500)
    report["pages"]["mobile_overview"] = {"shot": shot(mp, "08-mobile-overview"), "overflow_x": mp.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")}
    mp.goto(BASE + "/goals/1"); mp.wait_for_selector('[data-testid="graph-svg"] g.gnode'); mp.wait_for_timeout(800)
    report["pages"]["mobile_research"] = {"shot": shot(mp, "09-mobile-research"), "overflow_x": mp.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"),
        "graph_wrap": mp.locator(".graph-wrap.tall").first.bounding_box()}
    m.close()
    b.close()

print(json.dumps(report, ensure_ascii=True, indent=1))
