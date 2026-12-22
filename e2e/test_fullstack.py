from pathlib import Path
import time

import httpx

from conftest import Session, api_login

ROWS = [
    ["主训练集", "图形", "/data/train", 3, 0, ""],
    ["增强集", "合成", "/data/aug", 1, 1, "固定种子扩增"],
]


def create_project_api(base_url, name, task="CNN 图像分类", rows=None, tests=None):
    headers = api_login(base_url, "lin@xinghe.example")
    client = httpx.Client(base_url=base_url, headers=headers, timeout=30)
    draft = client.post("/api/v1/projects/chat-drafts", json={"kind": "new"}).json()
    rows = rows or [list(r) for r in ROWS]
    if "语音" in task or "降噪" in task:
        for r in rows:
            if r[2] == "/data/train":
                r[1] = "语音"
    assert client.put(f"/api/v1/projects/chat-drafts/{draft['id']}/rows", json={"rows": rows}).status_code == 200
    metrics = "PESQ、STOI、RTF" if ("语音" in task or "降噪" in task) else "准确率、F1、延迟"
    for text in [
        f"名称：{name}",
        f"任务：{task}",
        "环境：CPU · Python 3.11",
        "数据：自动生成，训练/验证/测试 8:1:1",
        f"指标：{metrics}",
        "约束：仅调整训练代码，不修改测试集",
    ]:
        r = client.post(f"/api/v1/projects/chat-drafts/{draft['id']}/messages", json={"text": text})
        assert r.status_code == 200, r.text
    for t in tests or []:
        r = client.post(f"/api/v1/projects/chat-drafts/{draft['id']}/tests", json={"name": t[0], "path": t[1]})
        assert r.status_code == 200, r.text
    r = client.post(f"/api/v1/projects/chat-drafts/{draft['id']}/confirm", json={})
    assert r.status_code == 200, r.text
    return client, r.json()


def ensure_agent_config(base_url):
    headers = api_login(base_url, "lin@xinghe.example")
    httpx.put(
        base_url + "/api/v1/me/agent-config",
        headers=headers,
        json={
            "base_url": "https://api.example.invalid/v1",
            "model": "orbit-demo",
            "api_key": "demo-only",
            "system_prompt": "你是测试公共规则。",
            "context_tokens": 32000,
        },
        timeout=10,
    ).raise_for_status()


def page_token(page) -> str:
    return page.evaluate("localStorage.getItem('orbit_token') || ''")


def api_get(base_url, page, path):
    token = page_token(page)
    r = httpx.get(base_url + "/api/v1" + path, headers={"Authorization": f"Bearer {token}"}, timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def wait_until(predicate, timeout=60, interval=0.4, message="条件未在超时内满足"):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"{message}（最后结果：{last}）")


def test_auth_tenant_and_identity_switch(session, base_url):
    session.login_demo(1)  # 星河智能 / 林澈
    session.wait_overview()
    assert session.tid("stat-goals").inner_text() == "3"
    cards = session.page.locator('[data-testid^="overview-goal-"]')
    assert cards.count() == 3
    session.shot("01-overview.png")

    session.switch_identity("星河智能 / 宋宁")
    session.page.wait_for_timeout(800)
    session.page.goto(base_url + "/projects")
    session.page.wait_for_selector('[data-testid^="project-card-"]')
    names = session.page.locator('[data-testid^="project-card-"] h2').all_inner_texts()
    assert names == ["实时语音降噪", "远场语音增强"]
    cards = session.page.locator('[data-testid^="project-card-"]')
    shared_card = cards.filter(has_text="实时语音降噪")
    own_card = cards.filter(has_text="远场语音增强")
    assert shared_card.locator('[data-testid^="edit-project-"]').count() == 0
    assert shared_card.get_by_text("共享只读").count() == 1
    assert own_card.locator('[data-testid^="edit-project-"]').count() == 1

    session.switch_identity("云川声学 / 沈言")
    session.page.wait_for_timeout(1000)
    session.page.goto(base_url + "/projects")
    session.page.wait_for_selector('[data-testid^="project-card-"]')
    assert session.page.locator('[data-testid^="project-card-"] h2').all_inner_texts() == ["车内降噪"]

    session.switch_identity("平台 / 平台管理员")
    session.page.wait_for_timeout(1000)
    assert session.tid("nav-storage").count() == 0
    assert session.tid("nav-admin").count() == 1
    assert session.tid("new-project").count() == 0


def test_agent_settings_and_prompts(session, base_url):
    session.login_demo(1)
    session.wait_overview()
    session.tid("open-settings").click()
    session.wait_for(session.tid("demo-config"))
    session.tid("demo-config").click()
    assert session.page.locator("#model").input_value() == "orbit-demo"
    # 上下文窗口由配置界面设定（演示配置填 32000），高级参数有默认值且可调整
    assert session.page.locator("#context-tokens").input_value() == "32000"
    assert session.page.locator("#opt-temperature").input_value() == "0.4"
    assert session.page.locator("#opt-compact-ratio").input_value() == "0.75"
    assert session.page.locator("#opt-thinking").input_value() == "default"
    assert session.page.locator("#opt-tool-rounds").input_value() == "0"
    assert "训练工程目录（只读参考）" in session.page.locator('label:has(#workspace-root)').inner_text()
    session.tid("save-agent").click()
    session.page.wait_for_timeout(600)
    assert "orbit-demo" in session.tid("open-settings").inner_text()

    session.tid("open-settings").click()
    session.tid("settings-tab-prompts").click()
    session.tid("role-select").select_option("3")
    marker = "E2E 派发模板：先提出单一可检验假设，再执行。"
    session.tid("role-template").fill(marker)
    session.tid("save-role").click()
    session.page.wait_for_timeout(500)
    assert "已保存" in session.tid("role-notice").inner_text()
    session.tid("preview-role").click()
    session.page.wait_for_selector('[data-testid="role-preview"]')
    preview = session.tid("role-preview").inner_text()
    assert marker in preview and "【协调者 → 实验 Agent】" in preview

    session.page.reload()
    session.wait_overview()
    session.tid("open-settings").click()
    session.tid("settings-tab-prompts").click()
    session.tid("role-select").select_option("3")
    assert session.tid("role-template").input_value() == marker
    session.tid("reset-role").click()
    session.page.wait_for_timeout(500)
    assert session.tid("role-template").input_value() != marker
    session.page.keyboard.press("Escape")


def test_create_project_via_chat_and_modify(session, base_url):
    session.login_demo(1)
    session.wait_overview()
    session.tid("new-project").click()
    session.page.wait_for_url("**/chat/*")
    session.wait_for(session.tid("chat-thread"))

    session.tid("chat-rows-btn").click()
    session.wait_for(session.tid("dataset-add"))
    for i in range(3):
        session.tid("dataset-add").click()
    rows = [
        ("主训练集", "语音", "/data/train", "3"),
        ("增强集", "合成", "/data/aug", "1"),
        ("补充数据", "本地", "/data/extra", "2"),
    ]
    for i, (name, cat, path, weight) in enumerate(rows):
        session.tid(f"ds-name-{i}").fill(name)
        session.tid(f"ds-category-{i}").fill(cat)
        session.tid(f"ds-path-{i}").fill(path)
        session.tid(f"ds-weight-{i}").fill(weight)
    session.tid("dataset-save").click()
    session.page.wait_for_timeout(600)
    assert "3 个目录" in session.tid("chat-rows-btn").inner_text()

    answers = [
        "名称：声学实验项目 A",
        "任务：语音降噪",
        "环境：CPU · Python 3.11",
        "数据：自动生成，训练/验证/测试 8:1:1",
        "指标：PESQ、STOI、RTF",
        "约束：仅调整训练代码，不修改测试集",
    ]
    for text in answers:
        before = session.page.locator('[data-testid="chat-thread"] .msg').count()
        session.tid("chat-input").fill(text)
        session.tid("chat-send").click()
        session.wait_for(session.page.locator('[data-testid="chat-thread"] .msg').nth(before + 1))
    assert session.tid("chat-confirm").is_enabled()

    session.tid("chat-tests-btn").click()
    session.tid("chat-test-name").fill("噪声场景")
    session.tid("chat-test-path").fill("/data/test_noise")
    session.tid("chat-test-save").click()
    session.page.wait_for_timeout(500)
    assert "2 / 追加" in session.tid("chat-tests-btn").inner_text()

    session.tid("chat-confirm").click()
    session.page.wait_for_url("**/projects/*")
    session.wait_for(session.tid("project-title"))
    assert "声学实验项目 A · v1" in session.tid("project-title").inner_text()
    body = session.page.locator(".page").inner_text()
    assert "补充数据" in body and "噪声场景" in body
    assert session.page.locator("table").first.locator("tbody tr").count() == 3
    project_id = session.page.url.rstrip("/").split("/")[-1]
    session.shot("02-project.png")

    session.tid("project-edit-chat").click()
    session.page.wait_for_url("**/chat/*")
    session.wait_for(session.tid("chat-fieldval-0"))
    assert "声学实验项目 A" in session.tid("chat-fieldval-0").inner_text()
    before = session.page.locator('[data-testid="chat-thread"] .msg').count()
    session.tid("chat-input").fill("环境：CPU 16 核")
    session.tid("chat-send").click()
    session.wait_for(session.page.locator('[data-testid="chat-thread"] .msg').nth(before + 1))
    session.tid("chat-confirm").click()
    session.page.wait_for_url(f"**/projects/{project_id}")
    session.wait_for(session.tid("project-title"))
    assert "声学实验项目 A · v2" in session.tid("project-title").inner_text()
    assert "CPU 16 核" in session.page.locator(".page").inner_text()

    session.page.reload()
    session.wait_for(session.tid("project-title"))
    assert "声学实验项目 A · v2" in session.tid("project-title").inner_text()


def test_goal_gpu_slots_dispatch_and_refill(session, base_url):
    client, project = create_project_api(base_url, "GPU E2E 项目")
    ensure_agent_config(base_url)
    session.login_demo(1)
    session.wait_overview()
    session.page.goto(base_url + f"/projects/{project['id']}")
    session.wait_for(session.tid("project-new-goal"))
    session.tid("project-new-goal").click()
    session.wait_for(session.tid("target-name"))
    session.tid("target-name").fill("GPU 目标")
    session.tid("target-value-0").fill("99.9")
    session.tid("resource-mode").select_option("GPU")
    session.tid("gpu-use-0").check()
    session.tid("gpu-limit-0").fill("2")
    session.tid("gpu-use-2").check()
    session.tid("gpu-limit-2").fill("3")
    total = session.tid("target-total").inner_text()
    assert "5 个槽位" in total and "GPU 0×2" in total and "GPU 2×3" in total
    session.tid("target-submit").click()
    session.page.wait_for_url("**/goals/*")
    session.wait_for(session.tid("goal-title"))
    goal_id = int(session.page.url.rstrip("/").split("/")[-1])
    assert "待开始" in session.tid("goal-title").inner_text()
    assert session.tid("goal-live-count").inner_text() == "0/5"
    assert session.tid("concurrency-value").count() == 0

    session.tid("btn-start").click()
    session.page.wait_for_timeout(600)
    if session.tid("save-agent").count():
        session.tid("demo-config").click()
        session.tid("save-agent").click()
        session.page.wait_for_timeout(500)
        session.tid("btn-start").click()
    session.wait_for(session.page.locator('[data-testid^="live-chip-"]').first, timeout=15000)
    assert session.tid("goal-live-count").inner_text() == "5/5"
    chips = session.page.locator('[data-testid^="live-chip-"]')
    assert chips.count() == 5
    texts = chips.all_inner_texts()
    assert sum("GPU 0" in t for t in texts) == 2
    assert sum("GPU 2" in t for t in texts) == 3

    initial = api_get(base_url, session.page, f"/goals/{goal_id}")
    initial_serials = {x["serial"] for x in initial["live"]}

    def refilled():
        d = api_get(base_url, session.page, f"/goals/{goal_id}")
        if len(d["live"]) == 5 and any(x["serial"] not in initial_serials for x in d["live"]):
            return d
        return None

    d = wait_until(refilled, timeout=60, message="实验未完成补位")
    slots = d["slots"]
    assert sorted(x["device"] for x in d["live"]) == sorted(slots)
    assert all(slots[x["slot"] - 1] == x["device"] for x in d["live"])
    assert sum(x["device"] == "GPU 0" for x in d["live"]) == 2
    assert sum(x["device"] == "GPU 2" for x in d["live"]) == 3
    # 每个实验由平台创建独立工作目录
    assert all(x["workspace"] and Path(x["workspace"]).is_dir() for x in d["live"])
    assert all((Path(x["workspace"]) / "EXPERIMENT.md").is_file() for x in d["live"])
    session.page.wait_for_timeout(800)
    assert session.tid("goal-live-count").inner_text() == "5/5"
    session.shot("03-gpu-goal.png")


def test_intervention_freeze_data_version_and_revise(session, base_url):
    client, project = create_project_api(base_url, "干预 E2E 项目")
    ensure_agent_config(base_url)
    session.login_demo(1)
    session.wait_overview()
    session.page.goto(base_url + f"/projects/{project['id']}")
    session.wait_for(session.tid("project-new-goal"))
    session.tid("project-new-goal").click()
    session.wait_for(session.tid("target-name"))
    session.tid("target-name").fill("干预目标")
    session.tid("target-concurrency").fill("3")
    session.tid("target-submit").click()
    session.page.wait_for_url("**/goals/*")
    session.wait_for(session.tid("btn-start"))
    goal_id = int(session.page.url.rstrip("/").split("/")[-1])
    session.tid("btn-start").click()
    session.wait_for(session.page.locator('[data-testid^="live-chip-"]').first)
    assert session.tid("goal-live-count").inner_text() == "3/3"

    d = api_get(base_url, session.page, f"/goals/{goal_id}")
    victim = d["live"][1]
    initial_max_serial = max(x["serial"] for x in d["live"])
    session.tid("btn-intervene").click()
    session.wait_for(session.tid(f"halt-exp-{victim['id']}"))
    session.tid(f"halt-exp-{victim['id']}").check()
    session.tid("intervention-guide").fill("优先验证新增数据")
    session.tid("intervention-halt-selected").click()
    session.wait_for(session.tid("held-warning"))
    assert "冻结 1 槽" in session.tid("held-warning").inner_text()
    assert session.tid("goal-live-count").inner_text() == "2/3"

    def partial():
        dd = api_get(base_url, session.page, f"/goals/{goal_id}")
        if dd["held"] == [victim["slot"]] and len(dd["live"]) == 2 and any(x["serial"] > initial_max_serial for x in dd["live"]):
            return dd
        return None

    dd = wait_until(partial, timeout=60, message="未发生部分补位")
    assert all(x["slot"] != victim["slot"] for x in dd["live"])
    fresh = [x for x in dd["live"] if x["serial"] > initial_max_serial]
    assert fresh, "应有新实验补位"
    assert all("优先验证新增数据" in x["prompt_snapshot"] for x in fresh)
    assert dd["guide"] == "优先验证新增数据"
    session.page.wait_for_timeout(900)
    assert session.tid("goal-live-count").inner_text() == "2/3"

    session.tid("btn-intervene").click()
    session.wait_for(session.tid("intervention-halt-all"))
    session.tid("intervention-halt-all").click()
    session.wait_tid_text("held-warning", "冻结 3 槽")
    assert session.tid("goal-live-count").inner_text() == "0/3"
    assert session.tid("btn-revise").count() == 1

    session.tid("btn-add-data").click()
    session.wait_for(session.tid("dataset-add"))
    session.tid("dataset-add").click()
    session.tid("ds-name-2").fill("人工新增")
    session.tid("ds-category-2").fill("本地")
    session.tid("ds-path-2").fill("/data/human")
    session.tid("ds-weight-2").fill("4")
    session.tid("dataset-save").click()
    session.page.wait_for_timeout(900)
    assert "D2" in session.tid("held-warning").inner_text()

    session.tid("btn-resume-held").click()
    session.wait_tid_text("goal-live-count", "3/3")
    assert session.tid("held-warning").count() == 0
    resumed = api_get(base_url, session.page, f"/goals/{goal_id}")
    assert resumed["held"] == [] and len(resumed["live"]) == 3
    assert all(x["dataset"]["ver"] == 2 for x in resumed["live"])
    assert all("优先验证新增数据" in x["prompt_snapshot"] for x in resumed["live"])
    session.shot("04-intervention-resumed.png")

    session.tid("btn-intervene").click()
    session.wait_for(session.tid("intervention-halt-all"))
    session.tid("intervention-halt-all").click()
    session.wait_for(session.tid("btn-revise"))
    session.tid("btn-revise").click()
    session.wait_for(session.tid("target-name"))
    assert "修订" in session.tid("target-name").input_value()
    session.tid("target-name").fill("干预目标 · 修订版")
    session.tid("target-submit").click()
    session.page.wait_for_url(lambda u: "/goals/" in u and not u.endswith(f"/goals/{goal_id}"), timeout=15000)
    session.wait_for(session.tid("goal-title"))
    new_goal_id = int(session.page.url.rstrip("/").split("/")[-1])
    assert new_goal_id != goal_id
    assert "待开始" in session.tid("goal-title").inner_text()
    assert "干预目标 · 修订版" in session.tid("goal-title").inner_text()
    session.page.get_by_role("button", name="查看原目标").click()
    session.page.wait_for_url(f"**/goals/{goal_id}")
    session.wait_for(session.tid("goal-title"))
    assert "已修订" in session.tid("goal-title").inner_text()


def test_graph_drag_zoom_report_and_review(session, base_url):
    ensure_agent_config(base_url)
    session.login_demo(1)
    session.wait_overview()
    session.page.goto(base_url + "/goals/1")
    session.wait_for(session.page.locator('[data-testid="graph-svg"] g.gnode').first)
    svg = session.tid("graph-svg")
    wrap = session.page.locator(".graph-wrap").first
    root = svg.locator("> g").first
    assert svg.locator("g.gnode").count() >= 30

    t0 = root.get_attribute("transform")
    wrap.scroll_into_view_if_needed()
    session.page.wait_for_timeout(200)
    box = wrap.bounding_box()
    cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    session.page.mouse.move(cx, cy)
    session.page.mouse.down()
    session.page.mouse.move(cx + 260, cy - 320, steps=8)
    mid = root.get_attribute("transform")
    session.page.mouse.move(cx + 320, max(5, box["y"] - 60), steps=6)
    session.page.mouse.up()
    t1 = root.get_attribute("transform")
    assert mid != t0, "拖拽未平移图谱"
    assert t1 != mid, "拖出画布后应继续平移"

    session.page.mouse.move(cx, cy)
    session.page.mouse.wheel(0, -500)
    session.page.wait_for_timeout(300)
    t2 = root.get_attribute("transform")
    assert t2 != t1, "滚轮未缩放图谱"

    session.tid("graph-fit").click()
    session.page.wait_for_timeout(400)
    t3 = root.get_attribute("transform")
    assert t3 != t2
    # 图谱每 2.2s 轮询刷新，节点数变化后适配结果可能过期，重试几次直到当前最佳节点落在画布内
    for _ in range(4):
        top_box = session.page.locator('[data-testid="graph-svg"] g.gnode.st-top').first.bounding_box()
        if top_box and box["x"] <= top_box["x"] <= box["x"] + box["width"] + 5 and box["y"] - 5 <= top_box["y"] <= box["y"] + box["height"]:
            break
        session.tid("graph-fit").click()
        session.page.wait_for_timeout(150)
    assert top_box and box["x"] <= top_box["x"] <= box["x"] + box["width"] + 5 and box["y"] - 5 <= top_box["y"] <= box["y"] + box["height"]

    session.page.locator('[data-testid="graph-svg"] g.gnode.st-top').first.click()
    session.wait_for(session.tid("report-drawer"))
    session.page.wait_for_selector('[data-testid="report-drawer"] section')
    report = session.tid("report-drawer")
    assert report.locator("section").count() == 7
    text = report.inner_text()
    for kw in ["实验背景与动机", "借鉴的已有成果", "实验目标与假设", "实验方案与具体改动", "实验运行信息", "执行过程与实际效果", "复核结论与经验沉淀", "Checkpoint", "复现命令", "数据配方", "协调者 Agent", "实验 Agent-"]:
        assert kw in text, f"报告缺少：{kw}"
    header_before = report.locator("h2").first.inner_text()
    ref_btn = report.locator('[data-testid^="ref-exp-"]').first
    ref_btn.click()
    session.page.wait_for_timeout(700)
    assert session.page.locator('[data-testid="report-drawer"] .tag.gray').first.inner_text().startswith("EXP-")
    assert report.locator("h2").first.inner_text() == header_before
    report.locator('[data-testid="open-review"]').first.click()
    session.wait_for(session.tid("review-overlay"))
    assert "个匹配文件" in session.tid("review-stats").inner_text()
    assert session.tid("review-files").locator("button").count() >= 1
    session.tid("review-scope").select_option("demo")
    session.page.wait_for_timeout(900)
    stats = session.tid("review-stats").inner_text()
    assert "40 个匹配文件" in stats and "+4800 行" in stats and "−4800 行" in stats
    assert session.tid("review-files").locator("button").count() == 40
    assert session.tid("review-selected-path").inner_text() == "demo/configs/stage_0.yaml"
    assert session.tid("review-hunk-0").count() == 1
    session.tid("review-next").click()
    session.page.wait_for_timeout(700)
    assert "第 2 / 6 页" in session.page.locator(".review-pager").inner_text()
    session.tid("review-file-1").click()
    session.page.wait_for_timeout(700)
    assert session.tid("review-selected-path").inner_text() == "demo/configs/stage_1.yaml"
    session.tid("review-search").fill("stage_39")
    session.tid("review-search-btn").click()
    session.page.wait_for_timeout(700)
    assert "1 个匹配文件" in session.tid("review-stats").inner_text()
    assert session.tid("review-selected-path").inner_text() == "demo/configs/stage_39.yaml"
    session.tid("review-fold-all").click()
    session.page.wait_for_timeout(200)
    assert session.page.locator(".hunk-body").count() == 0
    session.tid("review-expand-all").click()
    session.page.wait_for_timeout(200)
    assert session.page.locator(".hunk-body").count() >= 1
    assert session.page.locator(".hunk-body").first.locator(".hunk-col.left").count() == 1
    session.tid("review-split-toggle").click()
    session.page.wait_for_timeout(200)
    assert session.page.locator(".hunk-body.unified").count() >= 1
    session.tid("review-wrap-toggle").click()
    session.page.wait_for_timeout(200)
    assert session.page.locator(".hunk-body.nowrap").count() >= 1
    session.shot("05-review.png")
    session.tid("review-back").click()
    session.page.wait_for_timeout(300)
    assert session.tid("review-overlay").count() == 0
    session.tid("report-close").click()
    session.page.wait_for_timeout(300)
    assert session.tid("report-drawer").count() == 0

    session.tid("graph-mode").select_option("best")
    session.page.wait_for_timeout(900)
    assert "最佳演化路径" in session.tid("graph-mode").locator("option:checked").inner_text()
    session.tid("graph-zoom-in").click()
    session.page.wait_for_timeout(300)
    session.tid("graph-zoom-out").click()
    session.page.wait_for_timeout(300)
    session.tid("graph-reset").click()
    session.page.wait_for_timeout(300)
    session.tid("graph-mode").select_option("focus")
    session.page.wait_for_timeout(700)
    session.shot("06-graph.png")


def test_live_report_and_audio_domain(session, base_url):
    ensure_agent_config(base_url)
    session.login_demo(1)
    session.wait_overview()
    session.page.goto(base_url + "/goals/2")
    session.wait_for(session.page.locator('[data-testid^="live-chip-"]').first)
    chip = session.page.locator('[data-testid^="live-chip-"]').first
    chip.click()
    session.wait_for(session.tid("report-drawer"))
    session.page.wait_for_selector('[data-testid="report-drawer"] section')
    text = session.tid("report-drawer").inner_text()
    assert "实验正在执行" in text and "待生成" in text
    assert session.tid("report-drawer").locator("canvas").count() == 1
    assert session.tid("audio-play-output").count() == 1
    session.tid("audio-play-noisy").click()
    session.page.wait_for_timeout(200)
    session.tid("report-close").click()
    session.tid("tab-experience").click()
    session.page.wait_for_selector("text=Checkpoint 引用保护")
    exp_text = session.page.locator("section.panel").last.inner_text()
    assert "已保护" in exp_text and "Recipe 与经验" in exp_text
    session.shot("07-experience.png")


def test_storage_and_admin(session, base_url):
    ensure_agent_config(base_url)
    session.login_demo(1)
    session.wait_overview()
    session.tid("nav-storage").click()
    session.wait_for(session.tid("storage-used"))
    assert "872 / 1000 GB" in session.tid("storage-used").inner_text()
    session.tid("storage-lock").click()
    session.page.wait_for_timeout(500)
    assert "已锁定" in session.page.locator("section.panel").first.inner_text()
    session.tid("storage-auto").click()
    session.page.wait_for_timeout(500)
    session.tid("storage-grow").click()
    session.page.wait_for_timeout(500)
    assert "952 / 1000 GB" in session.tid("storage-used").inner_text()
    assert "已锁定，跳过" in session.tid("storage-events").inner_text()
    session.tid("storage-lock").click()
    session.page.wait_for_timeout(400)
    session.tid("storage-grow").click()
    session.page.wait_for_timeout(500)
    assert "700 / 1000 GB" in session.tid("storage-used").inner_text()
    assert "自动回收" in session.tid("storage-events").inner_text()
    session.shot("08-storage.png")

    session.tid("nav-admin").click()
    session.wait_for(session.tid("user-name"))
    session.tid("user-name").fill("E2E 新成员")
    session.tid("user-email").fill(f"e2e-member-{int(time.time())}@xinghe.example")
    session.tid("create-user").click()
    session.page.wait_for_timeout(700)
    assert "E2E 新成员" in session.page.locator(".page").inner_text()

    session.switch_identity("平台 / 平台管理员")
    session.page.wait_for_timeout(1000)
    session.page.goto(base_url + "/admin")
    session.wait_for(session.tid("create-firm"))
    session.page.wait_for_selector('[data-testid^="firm-row-"]')
    rows = session.page.locator('[data-testid^="firm-row-"]')
    assert rows.count() == 2
    session.tid("firm-name").fill("E2E 声学科技")
    session.tid("firm-admin-name").fill("测试管理员")
    session.tid("firm-admin-email").fill(f"e2e-admin-{int(time.time())}@firm.example")
    session.tid("create-firm").click()
    session.page.wait_for_timeout(800)
    assert session.page.locator('[data-testid^="firm-row-"]').count() == 3
    assert "E2E 声学科技" in session.page.locator(".page").inner_text()
    session.shot("09-admin.png")


def test_agent_presets_test_connection_and_plan_failure(session, base_url):
    ensure_agent_config(base_url)
    session.login_demo(1)
    session.wait_overview()
    session.tid("open-settings").click()
    session.wait_for(session.tid("provider-preset"))
    session.tid("provider-preset").select_option("siliconflow")
    assert session.page.locator("#endpoint").input_value() == "https://api.siliconflow.cn/v1"
    assert "DeepSeek" in session.tid("preset-note").inner_text()
    session.tid("provider-preset").select_option("custom")
    session.tid("demo-config").click()
    assert session.page.locator("#endpoint").input_value() == "https://api.example.invalid/v1"
    session.tid("test-agent").click()
    session.wait_tid_text("test-result", "连接失败", timeout=60000)
    session.tid("save-agent").click()
    session.page.wait_for_timeout(600)

    session.page.goto(base_url + "/goals/1")
    session.wait_for(session.tid("btn-agent-plan"))
    session.tid("btn-agent-plan").click()
    session.wait_tid_text("plan-error", "Agent 规划失败", timeout=60000)
    detail = api_get(base_url, session.page, "/goals/1")
    assert "Agent 规划失败" in detail["log"][0]
    assert detail["agent_runs"][0]["status"] == "error"
    session.errors = [e for e in session.errors if "/agent-plan" not in e and "502" not in e]


def test_delete_unfinished_draft_from_ui(session, base_url):
    headers = api_login(base_url, "lin@xinghe.example")
    client = httpx.Client(base_url=base_url, headers=headers, timeout=20)
    d = client.post("/api/v1/projects/chat-drafts", json={"kind": "new"}).json()
    session.login_demo(1)
    session.wait_overview()
    session.page.goto(base_url + "/projects")
    session.wait_for(session.tid(f"resume-draft-{d['id']}"))
    session.tid(f"delete-draft-{d['id']}").click()
    session.wait_for(session.tid(f"delete-draft-confirm-{d['id']}"))
    session.tid(f"delete-draft-confirm-{d['id']}").click()
    session.page.wait_for_timeout(700)
    assert session.tid(f"resume-draft-{d['id']}").count() == 0
    assert client.get(f"/api/v1/projects/chat-drafts/{d['id']}").status_code == 404

    # 对话页也可以删除草稿
    d2 = client.post("/api/v1/projects/chat-drafts", json={"kind": "new"}).json()
    session.page.goto(base_url + f"/chat/{d2['id']}")
    session.wait_for(session.tid("chat-delete"))
    session.tid("chat-delete").click()
    session.wait_for(session.tid("chat-delete-confirm"))
    session.tid("chat-delete-confirm").click()
    session.page.wait_for_url("**/projects")
    assert client.get(f"/api/v1/projects/chat-drafts/{d2['id']}").status_code == 404

    # 修改项目草稿也会出现在草稿栏并可删除
    md = client.post("/api/v1/projects/1/modify-drafts").json()
    session.page.goto(base_url + "/projects")
    session.wait_for(session.tid(f"delete-draft-{md['id']}"))
    session.tid(f"delete-draft-{md['id']}").click()
    session.wait_for(session.tid(f"delete-draft-confirm-{md['id']}"))
    session.tid(f"delete-draft-confirm-{md['id']}").click()
    session.page.wait_for_timeout(700)
    assert session.tid(f"delete-draft-{md['id']}").count() == 0
    assert client.get(f"/api/v1/projects/chat-drafts/{md['id']}").status_code == 404


def test_mobile_layout_no_overflow(browser, base_url):
    context = browser.new_context(viewport={"width": 390, "height": 844})
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    s = Session(page, base_url)
    s.login_demo(1)
    page.goto(base_url + "/goals/1")
    page.wait_for_selector('[data-testid="graph-svg"] g.gnode')
    overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 1, f"手机宽度出现横向溢出：{overflow}"
    page.locator('[data-testid="graph-svg"] g.gnode.st-top').first.click()
    page.wait_for_selector('[data-testid="report-drawer"]')
    overflow2 = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow2 <= 1
    out = Path(__file__).resolve().parent / "test-results"
    out.mkdir(exist_ok=True)
    page.screenshot(path=str(out / "10-mobile-report.png"))
    page.locator('[data-testid="report-close"]').click()
    page.goto(base_url + "/")
    page.wait_for_function("() => { const e = document.querySelector('[data-testid=\"stat-goals\"]'); return e && e.textContent.trim() !== '—' && e.textContent.trim() !== '' }", timeout=15000)
    overflow3 = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow3 <= 1
    assert not errors, errors
    context.close()


def test_async_controls_and_coordinator_chat(session, base_url):
    _, project = create_project_api(base_url, "控制与对话 E2E 项目")
    ensure_agent_config(base_url)
    session.login_demo(1)
    session.wait_overview()
    session.page.goto(base_url + f"/projects/{project['id']}")
    session.wait_for(session.tid("project-new-goal"))
    session.tid("project-new-goal").click()
    session.wait_for(session.tid("target-name"))
    session.tid("target-name").fill("控制对话目标")
    session.tid("target-concurrency").fill("2")
    session.tid("target-submit").click()
    session.page.wait_for_url("**/goals/*")
    session.wait_for(session.tid("btn-start"))
    goal_id = int(session.page.url.rstrip("/").split("/")[-1])
    session.tid("btn-start").click()
    session.wait_for(session.page.locator('[data-testid^="live-chip-"]').first)
    assert session.tid("goal-live-count").inner_text() == "2/2"

    # 协调者对话：询问进展，得到基于实时状态的回复并持久化
    session.tid("tab-chat").click()
    session.wait_for(session.tid("goal-chat-input"))
    session.tid("goal-chat-input").fill("现在进展如何？")
    session.tid("goal-chat-send").click()
    session.page.wait_for_function(
        "() => document.querySelectorAll('[data-testid=\"goal-chat-msg\"]').length >= 2",
        timeout=15000,
    )
    msgs = session.page.locator('[data-testid="goal-chat-msg"]')
    assert msgs.count() >= 2
    last = msgs.last.inner_text()
    assert "控制对话目标" in last and "在途实验" in last
    session.shot("05-coordinator-chat.png")
    # 等后台保存完成（消息带数据库 id）后刷新页面，对话仍在
    wait_until(
        lambda: all(m["id"] for m in api_get(base_url, session.page, f"/goals/{goal_id}/coordinator/messages")["messages"]),
        timeout=15, message="协调者对话未保存",
    )
    session.page.reload()
    session.wait_for(session.tid("tab-chat"))
    session.tid("tab-chat").click()
    session.page.wait_for_function(
        "() => document.querySelectorAll('[data-testid=\"goal-chat-msg\"]').length >= 2",
        timeout=15000,
    )
    assert "现在进展如何？" in session.page.locator('[data-testid="goal-chat-msg"]').first.inner_text()

    # 暂停 → 已暂停；恢复 → 研究中；终止 → 已终止（过渡状态由轮询 / SSE 自动刷新）
    session.tid("btn-pause").click()
    session.wait_tid_text("goal-title", "已暂停")
    session.wait_for(session.tid("btn-resume"))
    session.tid("btn-resume").click()
    session.wait_tid_text("goal-title", "研究中")
    session.wait_tid_text("goal-live-count", "2/2")
    session.wait_for(session.tid("btn-terminate"))
    session.tid("btn-terminate").click()
    session.wait_tid_text("goal-title", "已终止")
    session.wait_tid_text("goal-live-count", "0/2")
    session.shot("06-goal-terminated.png")
