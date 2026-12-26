from pathlib import Path
import re
import time

import httpx

from conftest import Session, api_login, http_client

ROWS = [
    ["主训练集", "图形", "/data/train", 3, 0, ""],
    ["增强集", "合成", "/data/aug", 1, 1, "固定种子扩增"],
]

DEFAULT_TEST = ["基准测试集", "/data/test", ""]


def create_project_api(base_url, name, task="CNN 图像分类", rows=None, tests=None):
    headers = api_login(base_url, "lin@xinghe.example")
    client = httpx.Client(base_url=base_url, headers=headers, timeout=30)
    draft = client.post("/api/v1/projects/chat-drafts", json={"kind": "new"}).json()
    # 新建草稿不再自带默认测试集：必须显式登记（否则 confirm 返回 422「请至少保留一个测试集」）。
    # helper 统一登记基准测试集，再按项目版本顺序追加调用方要求的测试集。
    requested = [list(t) for t in (tests or [])]
    if not any(t[0] == DEFAULT_TEST[0] and t[1] == DEFAULT_TEST[1] for t in requested):
        requested = [list(DEFAULT_TEST)] + requested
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
    for t in requested:
        body = {"name": t[0], "path": t[1]}
        if len(t) > 2:
            body["description"] = t[2]
        r = client.post(f"/api/v1/projects/chat-drafts/{draft['id']}/tests", json=body)
        assert r.status_code == 200, r.text
    r = client.post(f"/api/v1/projects/chat-drafts/{draft['id']}/confirm", json={})
    assert r.status_code == 200, r.text
    assert r.json()["status"] in ("confirming", "confirmed"), r.text
    # confirm 改为后台异步执行：轮询草稿直到 confirmed 或后台失败
    deadline = time.time() + 120
    while True:
        detail = client.get(f"/api/v1/projects/chat-drafts/{draft['id']}")
        assert detail.status_code == 200, detail.text
        dto = detail.json()
        if dto.get("status") == "confirmed":
            project_id = dto.get("confirm_project_id")
            assert project_id, dto
            break
        assert not dto.get("confirm_error"), f"草稿确认失败：{dto.get('confirm_error')}"
        assert time.time() < deadline, f"等待草稿确认超时：{dto}"
        time.sleep(0.1)
    r = client.get(f"/api/v1/projects/{project_id}")
    assert r.status_code == 200, r.text
    created = r.json()
    expected = [[t[0], t[1], t[2] if len(t) > 2 else ""] for t in requested]
    actual = [[t[0], t[1], t[2] if len(t) > 2 else ""] for t in (created.get("tests") or [])]
    assert actual == expected, f"项目测试集未按显式登记结果落库：{actual}"
    return client, created


def ensure_agent_config(base_url):
    headers = api_login(base_url, "lin@xinghe.example")
    http_client(base_url).put(
        "/api/v1/me/agent-config",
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


def create_unprobed_env_api(base_url, name):
    """创建一个未探测的 SSH 运行环境（本机拒绝连接的端口），用于验证没有探测结果时不展示假 GPU。"""
    headers = api_login(base_url, "lin@xinghe.example")
    payload = {
        "name": name,
        "host": "127.0.0.1",
        "port": 1,
        "username": "trainer",
        "auth_type": "password",
        "password": "secret123",
        "remote_root": "/data/orbit",
        "reference_dir": "/data/train-project",
        "activate_cmd": "source ~/miniconda3/etc/profile.d/conda.sh && conda activate train",
        "max_parallel": 5,
        "note": "E2E GPU 目标资源探测",
    }
    r = http_client(base_url).post("/api/v1/training-envs", headers=headers, json=payload, timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def page_token(page) -> str:
    return page.evaluate("localStorage.getItem('orbit_token') || ''")


def api_get(base_url, page, path):
    token = page_token(page)
    r = http_client(base_url).get("/api/v1" + path, headers={"Authorization": f"Bearer {token}"}, timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def api_post(base_url, page, path, payload=None):
    token = page_token(page)
    r = http_client(base_url).post("/api/v1" + path, headers={"Authorization": f"Bearer {token}"}, json=payload or {}, timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def api_get_as(base_url, email, path):
    headers = api_login(base_url, email)
    r = http_client(base_url).get("/api/v1" + path, headers=headers, timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def reset_prompt_role(base_url, role: int):
    headers = api_login(base_url, "lin@xinghe.example")
    r = http_client(base_url).post(f"/api/v1/me/prompts/{role}/reset", headers=headers, json={}, timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def sim_tick(base_url, page, ticks: int = 1):
    """通过显式 tick 接口推进模拟，避免等待真实 0.5s tick 间隔。"""
    for _ in range(ticks):
        api_post(base_url, page, "/sim/tick")


def drive_sim_until(base_url, page, predicate, *, ticks: int = 3, timeout: float = 60, message: str = "条件未在超时内满足"):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        sim_tick(base_url, page, ticks)
        last = predicate()
        if last:
            return last
        time.sleep(0.02)
    raise AssertionError(f"{message}（最后结果：{last}）")


def wait_until(predicate, timeout=60, interval=0.1, message="条件未在超时内满足"):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"{message}（最后结果：{last}）")


def flat_text(text: str) -> str:
    """把多行/多空白文本归一化为单空格，便于断言平铺列表内容。"""
    return re.sub(r"\s+", " ", text).strip()


def test_auth_tenant_and_identity_switch(session, base_url):
    session.login_demo(1)  # 星河智能 / 林澈
    session.wait_overview()
    overview = api_get(base_url, session.page, "/overview")
    goal_ids = [g["id"] for g in overview["goals"]]
    assert len(goal_ids) >= 3
    assert {"CNN · 几何图形分类", "实时语音降噪", "远场语音增强"} <= {g["project_name"] for g in overview["goals"]}
    assert session.tid("stat-goals").inner_text() == str(len(goal_ids))
    cards = session.page.locator('[data-testid^="overview-goal-"]')
    assert cards.count() == len(goal_ids)
    session.shot("01-overview.png")

    session.switch_identity("星河智能 / 宋宁")
    session.page.goto(base_url + "/projects")
    session.page.wait_for_selector('[data-testid^="project-card-"]')
    names = session.page.locator('[data-testid^="project-card-"] h2').all_inner_texts()
    assert names == [p["name"] for p in api_get_as(base_url, "song@xinghe.example", "/projects")["projects"]]
    assert "实时语音降噪" in names and "远场语音增强" in names
    assert "CNN · 几何图形分类" not in names  # 林澈的私有项目对宋宁不可见
    cards = session.page.locator('[data-testid^="project-card-"]')
    shared_card = cards.filter(has_text="实时语音降噪")
    own_card = cards.filter(has_text="远场语音增强")
    assert shared_card.locator('[data-testid^="edit-project-"]').count() == 0
    assert shared_card.get_by_text("共享只读").count() == 1
    assert own_card.locator('[data-testid^="edit-project-"]').count() == 1

    session.switch_identity("云川声学 / 沈言")
    session.page.goto(base_url + "/projects")
    session.page.wait_for_selector('[data-testid^="project-card-"]')
    names = session.page.locator('[data-testid^="project-card-"] h2').all_inner_texts()
    assert names == [p["name"] for p in api_get_as(base_url, "shen@yunchuan.example", "/projects")["projects"]]
    assert "车内降噪" in names and "实时语音降噪" not in names  # 跨企业隔离

    session.switch_identity("平台 / 平台管理员")
    assert session.tid("nav-storage").count() == 0
    assert session.tid("nav-admin").count() == 1


def test_agent_settings_and_prompts(session, base_url):
    reset_prompt_role(base_url, 3)  # 保证场景模板从默认值开始，避免受同 worker 其他用例影响
    session.login_demo(1)
    session.wait_overview()
    session.tid("open-settings").click()
    session.wait_for(session.tid("demo-config"))
    session.tid("demo-config").click()
    assert session.page.locator("#model").input_value() == "orbit-demo"
    # 上下文窗口由配置界面设定（演示配置填 32000），高级参数有默认值且可调整
    assert session.page.locator("#context-tokens").input_value() == "32000"
    assert session.page.locator("#opt-temperature").input_value() == "0.4"
    assert session.page.locator("#opt-compact-ratio").input_value() == "0.8"
    assert session.page.locator("#opt-thinking").input_value() == "default"
    assert session.page.locator("#opt-tool-rounds").input_value() == "0"
    # 个人设置不再提供「训练工程目录（workspace_root）」输入
    assert session.page.locator("#workspace-root").count() == 0
    settings_dialog = session.page.locator('[data-testid="save-agent"]').locator("xpath=ancestor::div[contains(@class,'el-dialog')]").first
    assert "训练工程目录" not in settings_dialog.inner_text()
    session.tid("save-agent").click()
    session.tid("save-agent").wait_for(state="hidden")
    session.wait_tid_text("open-settings", "orbit-demo")
    assert "orbit-demo" in session.tid("open-settings").inner_text()

    session.tid("open-settings").click()
    session.tid("settings-tab-prompts").click()
    session.tid("role-select").select_option("2")
    marker = "E2E 派发模板：先提出单一可检验假设，再执行。"
    session.tid("role-template").fill(marker)
    session.tid("save-role").click()
    session.wait_tid_text("role-notice", "已保存")
    assert "已保存" in session.tid("role-notice").inner_text()
    session.tid("preview-role").click()
    session.page.wait_for_selector('[data-testid="role-preview"]')
    preview = session.tid("role-preview").inner_text()
    assert marker in preview and "【协调者 → 执行者 Agent】" in preview

    session.page.reload()
    session.wait_overview()
    session.tid("open-settings").click()
    session.tid("settings-tab-prompts").click()
    session.tid("role-select").select_option("2")
    assert session.tid("role-template").input_value() == marker
    session.tid("reset-role").click()
    session.page.wait_for_function(
        "(prev) => { const e = document.querySelector('[data-testid=\"role-template\"]'); return !!e && e.value && e.value !== prev }",
        arg=marker,
        timeout=15000,
    )
    assert session.tid("role-template").input_value() != marker
    session.page.keyboard.press("Escape")


def test_create_project_via_chat_and_modify(session, base_url):
    session.login_demo(1)
    session.wait_overview()
    # 顶栏不再提供「新建项目」：统一从项目中心进入对话创建项目
    session.page.goto(base_url + "/projects")
    session.wait_for(session.tid("projects-new")).click()
    session.page.wait_for_url("**/chat/*")
    session.wait_for(session.tid("chat-thread"))

    # 项目档案右栏平铺展示独立测试集与训练数据源，无需点击任何按钮
    tests_section = session.wait_for(session.tid("chat-tests-section"))
    rows_section = session.wait_for(session.tid("chat-rows-section"))
    assert tests_section.is_visible() and rows_section.is_visible()
    test_items = session.page.locator('[data-testid="chat-test-item"]')
    row_items = session.page.locator('[data-testid="chat-row-item"]')
    # 新草稿不再自动带「基准测试集」：平铺区显示空状态，测试集必须显式登记
    assert "独立测试集（0）" in flat_text(tests_section.inner_text())
    assert "尚未登记独立测试集" in flat_text(tests_section.inner_text())
    assert test_items.count() == 0
    assert "测试集 · 0 / 追加" in session.tid("chat-tests-btn").inner_text()
    # 新草稿尚无训练数据目录：平铺区显示空状态文案
    assert row_items.count() == 0
    assert "尚未登记训练数据目录" in rows_section.inner_text()
    assert "编辑 · 0 个目录" in session.tid("chat-rows-btn").inner_text()

    # 点击「编辑 · N 个目录」仍打开数据源编辑对话框
    session.tid("chat-rows-btn").click()
    session.wait_for(session.tid("dataset-add"))
    for i in range(3):
        session.tid("dataset-add").click()
    rows = [
        ("主训练集", "语音", "/data/train", "3", "0", ""),
        ("增强集", "合成", "/data/aug", "1", "1", "固定种子扩增"),
        ("补充数据", "本地", "/data/extra", "2", "0", ""),
    ]
    for i, (name, cat, path, weight, source, note) in enumerate(rows):
        session.tid(f"ds-name-{i}").fill(name)
        session.tid(f"ds-category-{i}").fill(cat)
        session.tid(f"ds-path-{i}").fill(path)
        session.tid(f"ds-weight-{i}").fill(weight)
        session.tid(f"ds-source-{i}").select_option(source)
        if note:
            session.tid(f"ds-note-{i}").fill(note)
    session.tid("dataset-save").click()
    session.wait_tid_text("chat-rows-btn", "3 个目录")
    assert "编辑 · 3 个目录" in session.tid("chat-rows-btn").inner_text()

    # 保存后无需再点按钮：右栏立即平铺 3 行训练数据源（名称/类别/来源/路径/权重/采样占比/说明）
    session.page.wait_for_function(
        "() => document.querySelectorAll('[data-testid=\"chat-row-item\"]').length === 3",
        timeout=15000,
    )
    assert "训练数据源（3 个目录）" in flat_text(session.tid("chat-rows-section").inner_text())
    row_texts = [flat_text(t) for t in session.page.locator('[data-testid="chat-row-item"]').all_inner_texts()]
    assert len(row_texts) == 3
    for token in ("主训练集", "语音", "本地目录", "/data/train", "权重 3", "采样占比 50.0%"):
        assert token in row_texts[0], row_texts[0]
    for token in ("增强集", "合成", "Agent 生成", "/data/aug", "权重 1", "采样占比 16.7%", "说明：固定种子扩增"):
        assert token in row_texts[1], row_texts[1]
    for token in ("补充数据", "本地", "本地目录", "/data/extra", "权重 2", "采样占比 33.3%"):
        assert token in row_texts[2], row_texts[2]
    assert "说明：" not in row_texts[0] and "说明：" not in row_texts[2]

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

    # 点击「测试集 · N / 追加」仍打开追加对话框；显式登记基准与噪声两个测试集后平铺列表立即刷新
    appended = [("基准测试集", "/data/test"), ("噪声场景", "/data/test_noise")]
    for i, (tname, tpath) in enumerate(appended, start=1):
        session.tid("chat-tests-btn").click()
        session.wait_for(session.tid("chat-test-name"))
        session.tid("chat-test-name").fill(tname)
        session.tid("chat-test-path").fill(tpath)
        session.tid("chat-test-save").click()
        session.wait_tid_text("chat-tests-btn", f"{i} / 追加")
        session.page.wait_for_function(
            "(n) => document.querySelectorAll('[data-testid=\"chat-test-item\"]').length === n",
            arg=i,
            timeout=15000,
        )
    assert "测试集 · 2 / 追加" in session.tid("chat-tests-btn").inner_text()
    test_texts = [flat_text(t) for t in session.page.locator('[data-testid="chat-test-item"]').all_inner_texts()]
    assert "基准测试集" in test_texts[0] and "/data/test" in test_texts[0]
    assert "噪声场景" in test_texts[1] and "/data/test_noise" in test_texts[1]
    assert session.tid("chat-test-item-0").inner_text().strip() == "T1"
    assert session.tid("chat-test-item-1").inner_text().strip() == "T2"
    assert "独立测试集（2）" in flat_text(session.tid("chat-tests-section").inner_text())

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
    # 修改草稿页同样平铺展示已有测试集与训练数据源
    edit_rows = [flat_text(t) for t in session.page.locator('[data-testid="chat-row-item"]').all_inner_texts()]
    edit_tests = [flat_text(t) for t in session.page.locator('[data-testid="chat-test-item"]').all_inner_texts()]
    assert len(edit_rows) == 3 and len(edit_tests) == 2
    assert "Agent 生成" in edit_rows[1] and "说明：固定种子扩增" in edit_rows[1]
    assert "噪声场景" in edit_tests[1] and "/data/test_noise" in edit_tests[1]
    assert "编辑 · 3 个目录" in session.tid("chat-rows-btn").inner_text()
    assert "测试集 · 2 / 追加" in session.tid("chat-tests-btn").inner_text()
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
    env = create_unprobed_env_api(base_url, "GPU E2E 未探测环境")
    env_id = env["id"]
    bind = client.put(f"/api/v1/projects/{project['id']}/training-env", json={"env_id": env_id})
    assert bind.status_code == 200, bind.text

    session.login_demo(1)
    session.wait_overview()
    session.page.goto(base_url + f"/projects/{project['id']}")
    session.wait_for(session.tid("project-new-goal"))
    session.tid("project-new-goal").click()
    session.wait_for(session.tid("target-name"))
    # 运行环境尚未探测：不展示写死的 4 张假 GPU，只能使用 CPU 并发
    env_info = session.tid("target-env-info").inner_text()
    assert "尚未探测" in env_info and "GPU 槽位上限" not in env_info, env_info
    assert session.tid("resource-mode").count() == 0
    assert session.page.locator('[data-testid^="gpu-use-"]').count() == 0
    assert "尚未探测" in session.tid("target-resource-note").inner_text()
    total = session.tid("target-total").inner_text()
    assert "合计 4 个并发槽位" in total, total
    session.page.keyboard.press("Escape")
    session.tid("target-name").wait_for(state="hidden", timeout=15000)

    # 解绑后按真实 API 创建 GPU 槽位目标（项目处于模拟模式，后端允许显式 GPU 槽位），
    # 再验证目标页的 5 槽派发、补位与实时标签（不再依赖目标弹窗里的假 GPU）。
    assert client.put(f"/api/v1/projects/{project['id']}/training-env", json={"env_id": None}).status_code == 200
    assert client.delete(f"/api/v1/training-envs/{env_id}").status_code == 200
    tests = [[t[0], t[1]] for t in project["tests"]]
    payload = {
        "project_id": project["id"],
        "name": "GPU 目标",
        "target": [99.9, None, None],
        "tests": tests,
        "slots": ["GPU 0", "GPU 0", "GPU 2", "GPU 2", "GPU 2"],
    }
    r = client.post("/api/v1/goals", json=payload)
    assert r.status_code == 200, r.text
    goal = r.json()
    goal_id = goal["id"]
    assert goal["slots"] == payload["slots"] and goal["n"] == 5, goal
    session.page.goto(base_url + f"/goals/{goal_id}")
    session.wait_for(session.tid("goal-title"))
    assert "待开始" in session.tid("goal-title").inner_text()
    assert session.tid("goal-live-count").inner_text() == "0/5"
    assert session.tid("concurrency-value").count() == 0

    session.tid("btn-start").click()
    session.page.wait_for_function(
        "() => !!document.querySelector('[data-testid^=\"live-chip-\"]') || !!document.querySelector('[data-testid=\"save-agent\"]')",
        timeout=15000,
    )
    if session.tid("save-agent").count():
        session.tid("demo-config").click()
        session.tid("save-agent").click()
        session.tid("save-agent").wait_for(state="hidden")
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

    d = drive_sim_until(base_url, session.page, refilled, timeout=60, message="实验未完成补位")
    slots = d["slots"]
    assert sorted(x["device"] for x in d["live"]) == sorted(slots)
    assert all(slots[x["slot"] - 1] == x["device"] for x in d["live"])
    assert sum(x["device"] == "GPU 0" for x in d["live"]) == 2
    assert sum(x["device"] == "GPU 2" for x in d["live"]) == 3
    # 每个实验由平台创建独立工作目录
    assert all(x["workspace"] and Path(x["workspace"]).is_dir() for x in d["live"])
    assert all((Path(x["workspace"]) / "EXPERIMENT.md").is_file() for x in d["live"])
    new_serials = sorted({x["serial"] for x in d["live"]} - initial_serials)
    assert new_serials, "应有新实验补位"
    session.page.wait_for_function(
        """(sers) => {
            const chips = [...document.querySelectorAll('[data-testid^="live-chip-"]')]
            return chips.length === 5 && sers.some((s) => chips.some((c) => c.textContent.includes('EXP-' + s + ' ·')))
        }""",
        arg=new_serials,
        timeout=15000,
    )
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
    # 新建目标不再预填任何写死的目标值，必须显式填写整体要求；
    # 取不可达阈值，避免目标在补位观察期内提前达标收尾而停止派发
    session.tid("req-value-0").fill("99.99")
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
    api_post(base_url, session.page, f"/goals/{goal_id}/interventions", {
        "action": "halt_selected", "experiment_ids": [victim["id"]], "guide": "优先验证新增数据",
    })
    session.page.reload()
    session.wait_for(session.tid("held-warning"))
    assert "冻结 1 槽" in session.tid("held-warning").inner_text()
    assert session.tid("goal-live-count").inner_text() == "2/3"

    def partial():
        dd = api_get(base_url, session.page, f"/goals/{goal_id}")
        if dd["held"] == [victim["slot"]] and len(dd["live"]) == 2 and any(x["serial"] > initial_max_serial for x in dd["live"]):
            return dd
        return None

    dd = drive_sim_until(base_url, session.page, partial, timeout=60, message="未发生部分补位")
    assert all(x["slot"] != victim["slot"] for x in dd["live"])
    fresh = [x for x in dd["live"] if x["serial"] > initial_max_serial]
    assert fresh, "应有新实验补位"
    assert all("优先验证新增数据" in x["prompt_snapshot"] for x in fresh)
    assert dd["guide"] == "优先验证新增数据"
    fresh_serials = [x["serial"] for x in fresh]
    session.page.wait_for_function(
        """(sers) => {
            const chips = [...document.querySelectorAll('[data-testid^="live-chip-"]')]
            const count = document.querySelector('[data-testid="goal-live-count"]')
            return !!count && count.textContent.trim() === '2/3' && chips.length === 2
                && sers.some((s) => chips.some((c) => c.textContent.includes('EXP-' + s + ' ·')))
        }""",
        arg=fresh_serials,
        timeout=15000,
    )
    assert session.tid("goal-live-count").inner_text() == "2/3"

    api_post(base_url, session.page, f"/goals/{goal_id}/interventions", {"action": "halt_all"})
    session.wait_tid_text("held-warning", "冻结 3 槽")
    session.wait_tid_text("goal-live-count", "0/3")
    session.tid("held-more-actions").click()
    # 页面每 2.2s 轮询目标详情：停止前发出的请求可能晚到并短暂覆盖状态，
    # 因此等「0/3 + 修订按钮」在同一帧同时成立，避免两次独立读取落在不同渲染上（断言强度不变）。
    session.page.wait_for_function(
        """() => {
            const count = document.querySelector('[data-testid="goal-live-count"]')
            const revise = document.querySelector('[data-testid="btn-revise"]')
            return !!count && count.textContent.trim() === '0/3' && !!revise
        }""",
        timeout=15000,
    )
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
    session.wait_tid_text("held-warning", "D2")
    assert "D2" in session.tid("held-warning").inner_text()

    session.tid("btn-resume-held").click()
    session.wait_tid_text("goal-live-count", "3/3")
    assert session.tid("held-warning").count() == 0
    resumed = api_get(base_url, session.page, f"/goals/{goal_id}")
    assert resumed["held"] == [] and len(resumed["live"]) == 3
    assert all(x["dataset"]["ver"] == 2 for x in resumed["live"])
    assert all("优先验证新增数据" in x["prompt_snapshot"] for x in resumed["live"])
    session.shot("04-intervention-resumed.png")

    api_post(base_url, session.page, f"/goals/{goal_id}/interventions", {"action": "halt_all"})
    session.wait_tid_text("held-warning", "冻结 3 槽")
    session.tid("held-more-actions").click()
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

    def wait_transform_changed(prev, timeout=5000):
        session.page.wait_for_function(
            "(prev) => { const e = document.querySelector('[data-testid=\"graph-svg\"] > g'); return !!e && e.getAttribute('transform') !== prev }",
            arg=prev,
            timeout=timeout,
        )
        return root.get_attribute("transform")

    t0 = root.get_attribute("transform")
    wrap.scroll_into_view_if_needed()
    box = wrap.bounding_box()
    cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    session.page.mouse.move(cx, cy)
    session.page.mouse.down()
    session.page.mouse.move(cx + 260, cy - 320, steps=8)
    mid = wait_transform_changed(t0)
    session.page.mouse.move(cx + 320, max(5, box["y"] - 60), steps=6)
    t1 = wait_transform_changed(mid)
    session.page.mouse.up()
    assert mid != t0, "拖拽未平移图谱"
    assert t1 != mid, "拖出画布后应继续平移"

    session.page.mouse.move(cx, cy)
    session.page.mouse.wheel(0, -500)
    t2 = wait_transform_changed(t1)
    assert t2 != t1, "滚轮未缩放图谱"

    session.tid("graph-fit").click()
    t3 = wait_transform_changed(t2)
    assert t3 != t2

    def top_inside():
        return session.page.evaluate(
            """(box) => {
                const e = document.querySelector('[data-testid="graph-svg"] g.gnode.st-top')
                if (!e) return false
                const r = e.getBoundingClientRect()
                return r.x >= box.x && r.x <= box.x + box.width + 5 && r.y >= box.y - 5 && r.y <= box.y + box.height
            }""",
            box,
        )

    # 图谱每 2.2s 轮询刷新，节点数变化后适配结果可能过期，重试几次直到当前最佳节点落在画布内
    for _ in range(4):
        if top_inside():
            break
        session.tid("graph-fit").click()
        session.page.evaluate("() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))")
    assert top_inside()

    # 图谱在拖拽结束后 250ms 内忽略节点点击（防止拖拽误触）
    session.page.wait_for_timeout(300)
    session.page.locator('[data-testid="graph-svg"] g.gnode.st-top').first.click()
    session.wait_for(session.tid("report-drawer"))
    session.page.wait_for_selector('[data-testid="report-drawer"] section')
    report = session.tid("report-drawer")
    assert report.locator("section").count() == 7
    text = report.inner_text()
    for kw in ["实验背景与动机", "借鉴的已有成果", "实验目标与假设", "实验方案与具体改动", "实验运行信息", "执行过程与实际效果", "复核结论与经验沉淀", "Checkpoint", "复现命令", "数据配方", "协调者 Agent", "执行者 Agent-"]:
        assert kw in text, f"报告缺少：{kw}"
    header_before = report.locator("h2").first.inner_text()
    ref_btn = report.locator('[data-testid^="ref-exp-"]').first
    ref_label = ref_btn.inner_text()
    m = re.search(r"EXP-(\d+)", ref_label)
    assert m, f"来源实验按钮缺少编号：{ref_label}"
    with session.page.expect_response(lambda r: "/experiments/" in r.url and r.url.endswith("/report") and r.status == 200, timeout=15000):
        ref_btn.click()
    session.page.wait_for_function(
        "(s) => { const e = document.querySelector('[data-testid=\"report-drawer\"] .report-head .tag.gray'); return !!e && e.textContent.trim() === 'EXP-' + s }",
        arg=m.group(1),
        timeout=15000,
    )
    assert session.page.locator('[data-testid="report-drawer"] .tag.gray').first.inner_text().startswith("EXP-")
    assert report.locator("h2").first.inner_text() == header_before
    with session.page.expect_response(
        lambda r: "/experiments/" in r.url and "/review" in r.url and r.status == 200, timeout=15000
    ) as review_resp:
        report.locator('[data-testid="open-review"]').first.click()
    review = review_resp.value.json()
    assert review["scope"] == "actual", review
    assert re.search(r"/experiments/(\d+)/review", review_resp.value.url), review_resp.value.url
    assert review["mode"] in ("sim", "real"), review.get("mode")
    session.wait_for(session.tid("review-overlay"))
    # 已移除「大型变更样例」下拉：只审阅当前实验的实际改动，界面上不再有 scope 选择器
    assert session.tid("review-scope").count() == 0
    overlay_text = session.tid("review-overlay").inner_text()
    assert "大型变更样例" not in overlay_text and "9,600" not in overlay_text
    assert "当前实验改动" in session.tid("review-scope-label").inner_text()
    if review.get("simulated"):
        sim_note = session.wait_for(session.tid("review-simulated-note"))
        assert "非真实工具改动" in sim_note.inner_text()
    else:
        assert session.tid("review-simulated-note").count() == 0

    files = review["files"]
    selected = review["selected"]
    assert files and selected, f"实际改动审阅应至少包含一个文件：{review}"
    stats_text = flat_text(session.tid("review-stats").inner_text())
    for token in (
        f"{review['stats']['files']} 个匹配文件",
        f"+{review['stats']['additions']} 行",
        f"−{review['stats']['deletions']} 行",
    ):
        assert token in stats_text, f"审阅统计缺少 {token!r}：{stats_text}"
    assert session.tid("review-files").locator("button").count() == len(files)
    assert session.tid("review-selected-path").inner_text() == selected["path"]
    assert session.tid("review-hunk-0").count() == 1
    pager_text = flat_text(session.page.locator(".review-pager").inner_text())
    assert f"第 {selected['page']} / {selected['total_pages']} 页" in pager_text, pager_text
    assert f"每页 {selected['page_size']} 个变更块" in pager_text
    if selected["total_pages"] > 1:
        session.tid("review-next").click()
        session.page.wait_for_function(
            "(n) => (document.querySelector('.review-pager')?.textContent || '').includes('第 2 / ' + n + ' 页')",
            arg=selected["total_pages"],
            timeout=15000,
        )
        assert f"第 2 / {selected['total_pages']} 页" in flat_text(session.page.locator(".review-pager").inner_text())
    else:
        assert session.tid("review-next").is_disabled()

    file_idx = 1 if len(files) > 1 else 0
    if len(files) > 1:
        session.tid("review-file-1").click()
        session.wait_tid_text("review-selected-path", files[1]["path"])
        assert session.tid("review-selected-path").inner_text() == files[1]["path"]
    search_path = files[file_idx]["path"]
    session.tid("review-search").fill(search_path)
    session.tid("review-search-btn").click()
    session.wait_tid_text("review-stats", "1 个匹配文件")
    session.wait_tid_text("review-selected-path", search_path)
    assert "1 个匹配文件" in session.tid("review-stats").inner_text()
    assert session.tid("review-selected-path").inner_text() == search_path
    session.tid("review-more-actions").click()  # 折叠/换行等低频操作收进「更多 ⋯」，先展开
    session.tid("review-fold-all").click()
    session.page.wait_for_function("() => document.querySelectorAll('.hunk-body').length === 0")
    assert session.page.locator(".hunk-body").count() == 0
    session.tid("review-more-actions").click()
    session.tid("review-expand-all").click()
    session.page.wait_for_function("() => document.querySelectorAll('.hunk-body').length >= 1")
    assert session.page.locator(".hunk-body").count() >= 1
    assert session.page.locator(".hunk-body").first.locator(".hunk-col.left").count() == 1
    session.tid("review-split-toggle").click()
    session.page.wait_for_function("() => document.querySelectorAll('.hunk-body.unified').length >= 1")
    assert session.page.locator(".hunk-body.unified").count() >= 1
    session.tid("review-more-actions").click()
    session.tid("review-wrap-toggle").click()
    session.page.wait_for_function("() => document.querySelectorAll('.hunk-body.nowrap').length >= 1")
    assert session.page.locator(".hunk-body.nowrap").count() >= 1
    session.shot("05-review.png")
    session.tid("review-back").click()
    session.page.wait_for_function("() => !document.querySelector('[data-testid=\"review-overlay\"]')")
    assert session.tid("review-overlay").count() == 0
    session.tid("report-close").click()
    session.page.wait_for_function("() => !document.querySelector('[data-testid=\"report-drawer\"]')")
    assert session.tid("report-drawer").count() == 0

    with session.page.expect_response(lambda r: "/goals/1/graph" in r.url and "mode=best" in r.url and r.status == 200, timeout=15000) as resp_info:
        session.tid("graph-mode").select_option("best")
    best_graph = resp_info.value.json()
    session.wait_tid_text("graph-stats", f"当前视图 {best_graph['node_count']} 个节点")
    assert "最佳演化路径" in session.tid("graph-mode").locator("option:checked").inner_text()
    t_prev = root.get_attribute("transform")
    session.tid("graph-zoom-in").click()
    t_prev = wait_transform_changed(t_prev)
    session.tid("graph-zoom-out").click()
    t_prev = wait_transform_changed(t_prev)
    session.tid("graph-reset").click()
    session.page.wait_for_function(
        "() => { const e = document.querySelector('[data-testid=\"graph-svg\"] > g'); return !!e && /scale\\(1\\)$/.test(e.getAttribute('transform') || '') }",
        timeout=5000,
    )
    with session.page.expect_response(lambda r: "/goals/1/graph" in r.url and "mode=focus" in r.url and r.status == 200, timeout=15000) as resp_info:
        session.tid("graph-mode").select_option("focus")
    focus_graph = resp_info.value.json()
    session.wait_tid_text("graph-stats", f"当前视图 {focus_graph['node_count']} 个节点")
    session.shot("06-graph.png")


def test_live_report_and_audio_domain(session, base_url):
    ensure_agent_config(base_url)
    session.login_demo(1)
    session.wait_overview()
    # 选进度最低的种子实验，避免同 worker 其他用例推进 tick 后点击时恰好完成
    live = api_get(base_url, session.page, "/goals/2")["live"]
    assert live, "种子目标 2 应有运行中的实验"
    target = min(live, key=lambda x: x["progress"])
    session.page.goto(base_url + "/goals/2")
    chip = session.wait_for(session.page.locator(f'[data-testid="live-chip-{target["id"]}"]'))
    chip.click()
    session.wait_for(session.tid("report-drawer"))
    session.page.wait_for_selector('[data-testid="report-drawer"] section')
    text = session.tid("report-drawer").inner_text()
    assert "实验正在执行" in text and "待生成" in text
    assert session.tid("report-drawer").locator("canvas").count() == 1
    assert session.tid("audio-play-output").count() == 1
    session.tid("audio-play-noisy").click()
    session.tid("report-close").click()
    session.tid("report-drawer").wait_for(state="detached")
    session.tid("tab-experience").click()
    session.page.wait_for_selector("text=Checkpoint 引用保护")
    exp_text = session.page.locator("section.panel").last.inner_text()
    assert "已保护" in exp_text and "Recipe 与经验" in exp_text
    session.shot("07-experience.png")


def ensure_storage_baseline(base_url):
    """确认存储页处于真实数据模式：容量/占用/可回收均为空值，grow/cleanup 后端明确 501。"""
    headers = api_login(base_url, "lin@xinghe.example")
    client = httpx.Client(base_url=base_url, headers=headers, timeout=20)
    r = client.get("/api/v1/storage")
    r.raise_for_status()
    st = r.json()
    if st["locked"]:
        r = client.post("/api/v1/storage/actions", json={"action": "toggle_lock"})
        r.raise_for_status()
        st = r.json()
    if st["auto"]:
        r = client.post("/api/v1/storage/actions", json={"action": "toggle_auto"})
        r.raise_for_status()
        st = r.json()
    assert not st["locked"] and not st["auto"], st
    for key in ("used_gb", "capacity_gb", "reclaimable_gb"):
        assert st.get(key) is None, f"未接入真实磁盘采集时 {key} 应为空值：{st}"
    assert st.get("simulated") is False, st
    assert "未接入真实磁盘采集" in (st.get("note") or ""), st
    # 后端未接入真实存储管理：扩容/清理必须明确 501，不能静默伪造容量
    for action in ("grow", "cleanup"):
        r = client.post("/api/v1/storage/actions", json={"action": action})
        assert r.status_code == 501, f"{action} 应返回 501：{r.status_code} {r.text}"
    return st


def test_storage_and_admin(session, base_url):
    ensure_agent_config(base_url)
    ensure_storage_baseline(base_url)
    session.login_demo(1)
    session.wait_overview()
    session.tid("nav-storage").click()
    session.wait_for(session.tid("storage-used"))
    # 不再展示 872 / 1000 / 80 等模拟容量：明确提示未接入真实磁盘采集
    assert session.tid("storage-used").inner_text().strip() == "未接入真实磁盘采集"
    note = session.tid("storage-note")
    assert "未接入真实磁盘采集" in note.inner_text()
    assert session.tid("storage-simulated").count() == 0
    page_text = session.page.locator(".page").inner_text()
    assert "null" not in page_text.lower() and "None" not in page_text, page_text
    # grow/cleanup 未接入真实存储管理：按钮禁用并说明原因，不能点击伪造扩容
    assert session.tid("storage-grow").is_disabled()
    assert session.tid("storage-cleanup").is_disabled()
    assert "未接入真实存储管理" in session.tid("storage-grow-note").inner_text()
    assert "未接入真实存储管理" in session.tid("storage-cleanup-note").inner_text()
    # 可回收容量为空值 → 表格显示「—」，不渲染 null
    rows = session.page.locator("section.panel").first.locator("tbody tr")
    assert "过期中间 Checkpoint" in rows.nth(1).inner_text()
    assert "—" in rows.nth(1).inner_text()
    session.shot("08-storage.png")

    # lock / auto 仍可用（真实状态写入并产生记录），结束前恢复基线
    session.tid("storage-lock").click()
    session.page.wait_for_function("() => (document.querySelector('[data-testid=\"storage-lock\"]')?.textContent || '').includes('解除锁定')")
    assert "已锁定" in session.page.locator("section.panel").first.inner_text()
    session.tid("storage-auto").click()
    session.page.wait_for_function("() => (document.querySelector('[data-testid=\"storage-auto\"]')?.textContent || '').includes('关闭自动清理')")
    assert "自动清理已开启" in session.page.locator("section.panel").first.inner_text()
    session.tid("storage-auto").click()
    session.page.wait_for_function("() => (document.querySelector('[data-testid=\"storage-auto\"]')?.textContent || '').includes('启用自动清理')")
    session.tid("storage-lock").click()
    session.page.wait_for_function("() => (document.querySelector('[data-testid=\"storage-lock\"]')?.textContent || '').includes('锁定中间文件')")

    session.tid("nav-admin").click()
    session.wait_for(session.tid("user-name"))
    session.tid("user-name").fill("E2E 新成员")
    member_email = f"e2e-member-{int(time.time() * 1000)}@xinghe.example"
    session.tid("user-email").fill(member_email)
    session.tid("create-user").click()
    session.page.wait_for_function("(mail) => (document.querySelector('.page')?.textContent || '').includes(mail)", arg=member_email)
    member_text = session.page.locator(".page").inner_text()
    assert "E2E 新成员" in member_text and member_email in member_text

    session.switch_identity("平台 / 平台管理员")
    session.page.goto(base_url + "/admin")
    session.wait_for(session.tid("create-firm"))
    session.page.wait_for_selector('[data-testid^="firm-row-"]')
    before = session.page.locator('[data-testid^="firm-row-"]').count()
    assert before >= 2
    firm_name = "E2E 声学科技"
    session.tid("firm-name").fill(firm_name)
    session.tid("firm-admin-name").fill("测试管理员")
    session.tid("firm-admin-email").fill(f"e2e-admin-{int(time.time() * 1000)}@firm.example")
    session.tid("create-firm").click()
    session.page.wait_for_function(
        """([name, n]) => {
            const rows = document.querySelectorAll('[data-testid^="firm-row-"]')
            return rows.length === n && (document.querySelector('.page')?.textContent || '').includes(name)
        }""",
        arg=[firm_name, before + 1],
        timeout=15000,
    )
    assert session.page.locator('[data-testid^="firm-row-"]').count() == before + 1
    assert firm_name in session.page.locator(".page").inner_text()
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
    session.tid("save-agent").wait_for(state="hidden")

    session.page.goto(base_url + "/goals/1")
    session.wait_for(session.tid("btn-agent-plan"))
    session.tid("btn-agent-plan").click()
    session.wait_tid_text("plan-error", "Agent 规划失败", timeout=60000)
    detail = api_get(base_url, session.page, "/goals/1")
    assert any("Agent 规划失败" in line for line in detail["log"])
    assert detail["agent_runs"] and detail["agent_runs"][0]["status"] == "error"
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
    session.page.wait_for_function(
        "(id) => !document.querySelector('[data-testid=\"resume-draft-' + id + '\"]')",
        arg=d["id"],
        timeout=15000,
    )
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
    session.page.wait_for_function(
        "(id) => !document.querySelector('[data-testid=\"delete-draft-' + id + '\"]')",
        arg=md["id"],
        timeout=15000,
    )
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
    s.shot("10-mobile-report.png")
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
    # 新建目标不再预填任何写死的目标值，必须显式填写整体要求；
    # 取不可达阈值，避免目标提前达标收尾影响暂停/恢复/终止流程
    session.tid("req-value-0").fill("99.99")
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
