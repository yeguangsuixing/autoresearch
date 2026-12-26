"""模型训练专家（项目级研究战略）后端单测：规范化、生成与版本、API、工具、协调者上下文与派发整合。"""

import json
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app.models import AgentRun, AuditLog, Experiment, Goal, Project, ProjectStrategy, User
from app.providers.llm import LLMError
from app.services import agent, coordinator
from app.services import research_director as rd
from app.services.coordinator_tools import FIELDS, execute
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import chat_body


@pytest.fixture
def install_llm(app):
    def install(handler):
        app.state.llm_transport = httpx.MockTransport(handler)
        return app.state.llm_transport

    yield install
    app.state.llm_transport = None


def _me(client, headers):
    r = client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def strategy_json(goal_id, **overrides) -> str:
    data = {
        "summary": "项目整体稳步推进，目标一接近阈值",
        "diagnosis": "近期方向重复，缺少跨方向探索",
        "hypotheses": ["降低学习率可稳定后期收敛", "换卷积核可提升感受野"],
        "goals": [
            {
                "goal_id": goal_id,
                "assessment": "准确率接近阈值但波动",
                "focus": "尝试学习率衰减与卷积核调整",
                "ideas": [
                    {
                        "title": "学习率衰减",
                        "direction": "学习率衰减",
                        "change": "加入余弦退火调度",
                        "hypothesis": "后期收敛更稳",
                        "rationale": "近期指标波动",
                        "risk": "收敛变慢",
                    },
                    {
                        "title": "卷积核调整",
                        "direction": "卷积核调整",
                        "change": "把 3x3 卷积核改为 5x5",
                        "hypothesis": "感受野增大提升准确率",
                        "rationale": "早前实验有效",
                        "risk": "延迟上升",
                    },
                ],
                "avoid": ["批归一化（已验证无效）"],
                "next_steps": ["先验证学习率衰减"],
            }
        ],
        "next_steps": ["统一整理各目标方向"],
    }
    data.update(overrides)
    return json.dumps(data, ensure_ascii=False)


def _wait_status(client, headers, pid, timeout=5.0, goal_id=None):
    deadline = time.time() + timeout
    params = {"goal_id": goal_id} if goal_id is not None else None
    while time.time() < deadline:
        st = client.get(f"/api/v1/projects/{pid}/strategy/status", headers=headers, params=params).json()
        if st["finished"]:
            return st
        time.sleep(0.02)
    raise AssertionError("研究战略后台任务未在超时内结束")


def _add_strategy(app, project, goal_ids, *, version=None, summary="目标级摘要", diagnosis="诊断",
                  focus="聚焦学习率衰减", ideas=None, avoid=None, next_steps=None, status="ok",
                  model="director-model", error=""):
    """为每个目标写入一条目标级战略行（严格按 goal_id 存储，版本按目标独立递增）。"""
    if isinstance(goal_ids, int):
        goal_ids = [goal_ids]
    ids = []
    with app.state.session_factory() as db:
        pid = project["id"] if isinstance(project, dict) else project.id
        project = db.get(Project, pid)
        for gid in goal_ids:
            if version is None:
                versions = [
                    r.version for r in db.query(ProjectStrategy)
                    .filter_by(project_id=project.id, goal_id=gid).all()
                ]
                row_version = max(versions, default=0) + 1
            else:
                row_version = version
            result = {}
            if status == "ok":
                result = {
                    "summary": summary,
                    "diagnosis": diagnosis,
                    "hypotheses": ["跨实验假设甲"],
                    "goals": [
                        {
                            "goal_id": gid,
                            "assessment": "目标现状",
                            "focus": focus,
                            "ideas": ideas if ideas is not None else [
                                {"title": "学习率衰减", "direction": "学习率衰减", "kind": 2,
                                 "change": "加入余弦退火调度", "hypothesis": "收敛更稳", "rationale": "波动", "risk": "变慢"}
                            ],
                            "avoid": avoid if avoid is not None else ["批归一化"],
                            "next_steps": next_steps if next_steps is not None else ["验证学习率衰减"],
                        }
                    ],
                    "next_steps": ["项目后续动作"],
                }
            row = ProjectStrategy(
                firm_id=project.firm_id, project_id=project.id, goal_id=gid,
                user_id=project.owner_id, version=row_version, status=status,
                provider="api.example.invalid", base_url="https://api.example.invalid/v1",
                model=model, error=error, result=result,
                prompt="prompt", response="response", latency_ms=12,
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            ids.append(row.id)
    return ids[0] if ids else None


def _add_plan(app, goal_id, *, summary="本目标计划", ideas=None, status="ok", model="coord-model"):
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        result = {}
        if status == "ok":
            result = {
                "summary": summary,
                "hypotheses": ["计划假设"],
                "ideas": ideas if ideas is not None else [
                    {"title": "计划方向", "direction": "几何增强", "kind": 0, "change": "计划改动"},
                ],
                "next_steps": ["计划后续"],
            }
        row = AgentRun(
            firm_id=goal.firm_id, goal_id=goal.id, user_id=goal.project.owner_id, kind="plan",
            status=status, provider="coordinator", base_url="https://api.example.invalid/v1",
            model=model, result=result, prompt="plan", response="{}", latency_ms=0,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row.id


# ---------- 1. normalize_strategy ----------
def test_normalize_strategy_mapping_filter_and_truncate():
    project = SimpleNamespace(domain=0)
    goals = [SimpleNamespace(id=1), SimpleNamespace(id=2)]
    data = {
        "summary": "长" * 400,
        "diagnosis": "诊" * 600,
        "hypotheses": ["假设"] * 10,
        "goals": [
            {
                "goal_id": 999,
                "assessment": "不存在的目标",
                "ideas": [{"title": "会被丢弃", "change": "x"}],
            },
            {
                "goal_id": 1,
                "assessment": "评" * 500,
                "focus": "聚" * 300,
                "ideas": [
                    {"title": "卷积核调整", "direction": "卷积核调整", "change": "改 5x5"},
                    {"title": "学习率", "direction": "学习率衰减调度", "change": "余弦退火"},
                    {"title": "猜测", "direction": "完全未知方向", "change": "未知改动"},
                    {"title": "", "change": ""},
                    {"title": "", "change": "只有改动内容没有标题"},
                    {"title": "批归一化", "direction": "批归一化", "change": "加 BN"},
                    {"title": "通道剪枝", "direction": "通道剪枝", "change": "剪 10%"},
                    {"title": "几何增强", "direction": "几何增强", "change": "翻转"},
                    {"title": "类别权重", "direction": "类别权重", "change": "调权重"},
                    {"title": "第九条", "direction": "几何增强", "change": "应被截断"},
                ],
                "avoid": ["避" * 300] * 12,
                "next_steps": ["步骤"] * 8,
            },
            {"goal_id": 1, "assessment": "重复目标应丢弃"},
            {"goal_id": "2", "assessment": "字符串 id 也识别", "ideas": []},
            "非法条目",
        ],
        "next_steps": ["项目动作"] * 8,
    }
    res = rd.normalize_strategy(data, project, goals)
    assert len(res["summary"]) == 300 and len(res["diagnosis"]) == 500
    # 假设单一事实源：战略不再保存 hypotheses（输入里的也丢弃），next_steps 截断保留
    assert "hypotheses" not in res and len(res["next_steps"]) == 5
    assert [g["goal_id"] for g in res["goals"]] == [1, 2]
    g1, g2 = res["goals"]
    assert len(g1["assessment"]) == 400 and len(g1["focus"]) == 200
    assert len(g1["ideas"]) == 8  # 每目标最多 8 条
    assert len(g1["avoid"]) == 10 and len(g1["avoid"][0]) == 200
    assert len(g1["next_steps"]) == 5
    kinds = [i["kind"] for i in g1["ideas"]]
    assert kinds[0] == 3 and g1["ideas"][0]["direction"] == "卷积核调整"
    assert kinds[1] == 2 and g1["ideas"][1]["direction"] == "学习率衰减"
    assert kinds[2] is None and g1["ideas"][2]["direction"] == ""  # 未知方向不猜测
    assert g1["ideas"][3]["title"] == "只有改动内容没有标题"[:12]
    assert g1["ideas"][3]["change"] == "只有改动内容没有标题"
    assert g2["ideas"] == []


def test_normalize_strategy_rejects_invalid_input():
    project = SimpleNamespace(domain=0)
    goals = [SimpleNamespace(id=1)]
    with pytest.raises(LLMError):
        rd.normalize_strategy("not a dict", project, goals)
    with pytest.raises(LLMError):
        rd.normalize_strategy({"summary": "x", "goals": [{"goal_id": 999}]}, project, goals)
    with pytest.raises(LLMError):
        rd.normalize_strategy({"summary": "x", "goals": []}, project, goals)
    with pytest.raises(LLMError):
        rd.normalize_strategy({"goals": "bad"}, project, goals)


# ---------- 4. direction_ledger / stagnation_stats ----------
def test_direction_ledger_and_stagnation_stats(app, client, h_admin1):
    p = create_project(client, h_admin1, name="台账项目")
    g = create_goal(client, h_admin1, p["id"], name="台账目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        assert rd.direction_ledger(db, goal) == []
        assert rd.stagnation_stats(db, goal) == {
            "streak": 0, "threshold": 10, "stagnant": False, "completed": 0,
            "last_best_serial": 0, "distinct_directions_recent": 0,
        }
        rows = [
            (1, 0, "completed", "失败"),
            (2, 1, "completed", "刷新最佳"),
            (3, 1, "interrupted", "中断"),
            (4, 2, "completed", "失败"),
            (5, 0, "running", None),
        ]
        for serial, kind, state, result in rows:
            db.add(Experiment(
                firm_id=goal.firm_id, goal_id=goal.id, serial=serial, kind=kind, parent=0, refs_list=[],
                slot=1, device="CPU", dataset={}, tests=[], prompt_snapshot="", state=state,
                t=0, length=30, result=result,
            ))
        db.commit()
        ledger = rd.direction_ledger(db, goal)
        by_name = {item["direction"]: item for item in ledger}
        assert by_name["几何增强"]["attempts"] == 2  # kind 0：serial 1 + running 的 5
        assert by_name["几何增强"]["failures"] == 1
        assert by_name["几何增强"]["last_serial"] == 5
        assert by_name["几何增强"]["last_result"] == "running"
        assert by_name["通道剪枝"] == {
            "direction": "通道剪枝", "attempts": 2, "best_refreshes": 1, "failures": 1,
            "last_serial": 3, "last_result": "中断",
        }
        assert by_name["学习率衰减"]["attempts"] == 1 and by_name["学习率衰减"]["failures"] == 1
        assert [i["direction"] for i in ledger][0] == "几何增强"  # 最近活跃排前
        stats = rd.stagnation_stats(db, goal)
        assert stats["streak"] == 2  # serial 3、4 连续未刷新最佳（running 的 5 不计）
        assert stats["threshold"] == 10 and stats["stagnant"] is False
        assert stats["completed"] == 4 and stats["last_best_serial"] == 2
        assert stats["distinct_directions_recent"] == 3


def test_stagnation_detects_threshold(app, client, h_admin1):
    p = create_project(client, h_admin1, name="停滞项目")
    g = create_goal(client, h_admin1, p["id"], name="停滞目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        for serial in range(1, 12):
            db.add(Experiment(
                firm_id=goal.firm_id, goal_id=goal.id, serial=serial, kind=(serial - 1) % 6, parent=0,
                refs_list=[], slot=1, device="CPU", dataset={}, tests=[], prompt_snapshot="",
                state="completed", t=0, length=30,
                result="刷新最佳" if serial == 1 else "失败",
            ))
        db.commit()
        stats = rd.stagnation_stats(db, goal)
        assert stats["streak"] == 10 and stats["threshold"] == rd.STAGNATION_THRESHOLD == 10
        assert stats["stagnant"] is True
        assert stats["last_best_serial"] == 1 and stats["completed"] == 11
        assert stats["distinct_directions_recent"] == 6

# ---------- 3. plan_ideas 优先研究战略，无战略回退旧规划 ----------
def test_plan_ideas_prefers_plan_then_strategy_and_dedupes(app, client, h_admin1):
    p = create_project(client, h_admin1, name="计划优先项目")
    g = create_goal(client, h_admin1, p["id"], name="计划优先目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    with app.state.session_factory() as db:
        assert agent.plan_ideas(db, gid) == []

    _add_plan(app, gid, ideas=[
        {"title": "计划方向", "direction": "几何增强", "kind": 0, "change": "计划改动"},
    ])
    with app.state.session_factory() as db:
        ideas = agent.plan_ideas(db, gid)
        assert [i["title"] for i in ideas] == ["计划方向"]
        assert ideas[0]["change"] == "计划改动"

    # 同时有计划与战略：计划在前、战略在后，并按 (title, change) 去重
    _add_strategy(app, p, [gid], ideas=[
        {"title": "战略方向", "direction": "学习率衰减", "kind": 2, "change": "战略改动"},
        {"title": "计划方向", "direction": "几何增强", "kind": 0, "change": "计划改动"},
    ])
    with app.state.session_factory() as db:
        ideas = agent.plan_ideas(db, gid)
        assert [i["title"] for i in ideas] == ["计划方向", "战略方向"]
        assert ideas[0]["change"] == "计划改动" and ideas[0]["kind"] == 0
        assert ideas[1]["change"] == "战略改动" and ideas[1]["kind"] == 2

    # 另一目标无自己的战略：该目标的计划候选仍然可用
    g2 = create_goal(client, h_admin1, p["id"], name="无战略目标", target=[None, None, 20.0], concurrency=1)
    _add_plan(app, g2["id"], ideas=[
        {"title": "另一计划方向", "direction": "几何增强", "kind": 0, "change": "另一改动"},
    ])
    with app.state.session_factory() as db:
        assert rd.strategy_for_goal(db, g2["id"]) is None
        assert [i["title"] for i in agent.plan_ideas(db, g2["id"])] == ["另一计划方向"]


def test_plan_ideas_uses_strategy_only_without_plan(app, client, h_admin1):
    p = create_project(client, h_admin1, name="纯战略项目")
    g = create_goal(client, h_admin1, p["id"], name="纯战略目标", target=[99.9, None, None], concurrency=1)
    _add_strategy(app, p, [g["id"]], ideas=[
        {"title": "战略方向", "direction": "学习率衰减", "kind": 2, "change": "战略改动"},
    ])
    with app.state.session_factory() as db:
        ideas = agent.plan_ideas(db, g["id"])
        assert [i["title"] for i in ideas] == ["战略方向"]
        assert ideas[0]["kind"] == 2


# ---------- 2 + 5. generate_strategy / API ----------
def test_generate_strategy_api_versions_and_errors(client, app, h_admin1, h_admin2, h_member1, install_llm):
    p = create_project(client, h_admin1, name="研究战略项目")
    g = create_goal(client, h_admin1, p["id"], name="战略目标", target=[99.9, None, None], concurrency=1)
    other = create_project(client, h_admin1, name="研究战略另一项目")
    other_goal = create_goal(client, h_admin1, other["id"], name="他项目目标", target=[99.9, None, None], concurrency=1)
    pid, gid = p["id"], g["id"]
    base = f"/api/v1/projects/{pid}/strategy"
    q = {"goal_id": gid}

    # goal_id 必填：总览、状态、生成缺失 goal_id 均为 422
    assert client.get(base, headers=h_admin1).status_code == 422
    assert client.get(f"{base}/status", headers=h_admin1).status_code == 422
    assert client.post(f"{base}/generate", headers=h_admin1).status_code == 422
    assert client.post(f"{base}/generate", headers=h_admin1, json={}).status_code == 422

    # 初始总览
    r = client.get(base, headers=h_admin1, params=q)
    assert r.status_code == 200, r.text
    ov = r.json()
    assert ov["goal_id"] == gid and "legacy" not in json.dumps(ov)
    assert ov["latest"] is None and ov["last_run"] is None and ov["history"] == []
    assert ov["job"]["running"] is False and ov["job"]["finished"] is False
    assert list(ov["stagnation"].keys()) == [str(gid)]
    assert ov["stagnation"][str(gid)]["threshold"] == 10
    assert ov["stagnation"][str(gid)]["streak"] == 0
    assert client.get(f"{base}/status", headers=h_admin1, params=q).json()["running"] is False

    # 未配置 Agent → 409
    r = client.post(f"{base}/generate", headers=h_admin1, json=q)
    assert r.status_code == 409 and "AGENT_NOT_CONFIGURED" in r.json()["detail"]

    # 目标不属于项目 → 404
    assert client.get(base, headers=h_admin1, params={"goal_id": other_goal["id"]}).status_code == 404
    assert client.get(f"{base}/status", headers=h_admin1, params={"goal_id": other_goal["id"]}).status_code == 404
    assert client.post(f"{base}/generate", headers=h_admin1, json={"goal_id": other_goal["id"]}).status_code == 404

    # 非属主/跨企业不可见
    assert client.get(base, headers=h_admin2, params=q).status_code == 404
    assert client.post(f"{base}/generate", headers=h_admin2, json=q).status_code == 404
    assert client.get(base, headers=h_member1, params=q).status_code == 404
    assert client.post(f"{base}/generate", headers=h_member1, json=q).status_code == 404
    assert client.get(f"{base}/status", headers=h_member1, params=q).status_code == 404

    configure_agent(client, h_admin1, model="director-model", context_tokens=32000)
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=chat_body(strategy_json(gid), model="director-model"))

    install_llm(handler)
    r = client.post(f"{base}/generate", headers=h_admin1, json=q)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["running"] is True and body["already"] is False
    st = _wait_status(client, h_admin1, pid, goal_id=gid)
    assert st["running"] is False and st["error"] == "" and st["finished"] is True

    ov = client.get(base, headers=h_admin1, params=q).json()
    latest = ov["latest"]
    assert latest is not None and latest["version"] == 1 and latest["status"] == "ok"
    assert latest["project_id"] == pid and latest["goal_id"] == gid and latest["model"] == "director-model"
    assert latest["provider"] == "api.example.invalid"
    assert latest["summary"].startswith("项目整体稳步推进")
    assert latest["diagnosis"] and latest["next_steps"]
    # 新生成的战略不再带 hypotheses 自由文本（假设统一记在目标假设账本），历史字段兼容为空列表
    assert latest["hypotheses"] == []
    assert latest["goals"][0]["goal_id"] == gid
    assert latest["goals"][0]["ideas"][0]["kind"] == 2
    assert "prompt" not in latest and "response" not in latest and "legacy" not in latest
    assert ov["last_run"]["id"] == latest["id"]
    assert len(ov["history"]) == 1 and "diagnosis" not in ov["history"][0]

    # 请求内容：用户公共规则 + 目标模型训练专家规则 + JSON 约束 + 该目标上下文与 schema
    req = seen[0]
    sys_text = req["messages"][0]["content"]
    user_text = req["messages"][1]["content"]
    assert "你是测试公共规则" in sys_text and "模型训练专家" in sys_text and "只输出一个合法的 JSON 对象" in sys_text
    assert f"goal_id={gid}" in sys_text
    assert req["response_format"] == {"type": "json_object"}
    assert "【模型训练专家】" in user_text and "战略目标" in user_text
    assert "方向台账" in user_text and "停滞检测" in user_text and "历史实验总结" in user_text
    assert "上一版战略摘要" in user_text and "他项目目标" not in user_text

    # 第二版：版本递增，上下文带上一版摘要
    seen.clear()
    r = client.post(f"{base}/generate", headers=h_admin1, json=q)
    assert r.status_code == 200
    _wait_status(client, h_admin1, pid, goal_id=gid)
    ov = client.get(base, headers=h_admin1, params=q).json()
    assert ov["latest"]["version"] == 2
    assert [h["version"] for h in ov["history"]] == [2, 1]
    assert "上一版战略摘要" in seen[0]["messages"][1]["content"]

    # 同一 (项目, 目标) 已有任务在跑时复用（already=True）
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, h_admin1)["id"])
        rd._strategy_jobs[(pid, gid)] = {"started_at": time.time(), "done": False, "error": "", "duration": 0.0}
        try:
            reused = rd.start_strategy_async(
                app.state, user, pid, app.state.settings, goal_id=gid, transport=app.state.llm_transport,
            )
            assert reused["running"] is True and reused["already"] is True
        finally:
            rd._strategy_jobs.pop((pid, gid), None)

    # 模型调用失败：写 error 行（version 3）、仍返回 502 语义，latest 保持上一版 ok
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, h_admin1)["id"])
        install_llm(lambda request: httpx.Response(500, json={"error": {"message": "director exploded"}}))
        with pytest.raises(HTTPException) as ei:
            rd.generate_strategy(db, user, pid, app.state.settings, goal_id=gid, transport=app.state.llm_transport)
        assert ei.value.status_code == 502
        assert ei.value.detail.startswith("模型训练专家生成失败：") and "director exploded" in ei.value.detail

        # 模型返回非法 JSON 同样写 error 行并 502
        install_llm(lambda request: httpx.Response(200, json=chat_body("抱歉，我无法输出 JSON")))
        with pytest.raises(HTTPException) as ei2:
            rd.generate_strategy(db, user, pid, app.state.settings, goal_id=gid, transport=app.state.llm_transport)
        assert ei2.value.status_code == 502 and "模型训练专家生成失败：" in ei2.value.detail

    ov = client.get(base, headers=h_admin1, params=q).json()
    assert ov["latest"]["version"] == 2  # 最新 ok 仍是第二版
    assert ov["last_run"]["status"] == "error" and ov["last_run"]["version"] == 4
    assert "director exploded" in ov["history"][1]["error"]  # history: v4 error, v3 error, v2, v1
    assert [h["version"] for h in ov["history"]] == [4, 3, 2, 1]
    with app.state.session_factory() as db:
        rows = (db.query(ProjectStrategy).filter_by(project_id=pid, goal_id=gid)
                .order_by(ProjectStrategy.version).all())
        assert [r.version for r in rows] == [1, 2, 3, 4]
        assert rows[0].model == "director-model" and rows[0].result["summary"]
        assert rows[0].prompt and rows[0].response
        assert rows[2].status == "error" and rows[2].result == {} and "director exploded" in rows[2].error

    # 共享后成员可读总览与状态，但不能生成
    client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})
    assert client.get(base, headers=h_member1, params=q).status_code == 200
    assert client.get(f"{base}/status", headers=h_member1, params=q).status_code == 200
    assert client.post(f"{base}/generate", headers=h_member1, json=q).status_code == 403

# ---------- 6. coordinator_tools：write_plan 移除，read_strategy 只读 ----------
def test_coordinator_tools_plan_and_strategy_are_separate(app, client, h_admin1, h_admin2):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="工具战略项目")
    g = create_goal(client, h_admin1, p["id"], name="工具战略目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    assert "write_plan" in FIELDS and "read_strategy" in FIELDS and "read_plan" in FIELDS
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, h_admin1)["id"])
        other = db.get(User, _me(client, h_admin2)["id"])
        # 无计划、无战略：read_plan 明确说没有计划，read_strategy 返回 None
        ok, _msg, data = execute(db, user, gid, "read_strategy", {})
        assert ok and json.loads(data) is None
        ok, _msg, data = execute(db, user, gid, "read_plan", {})
        payload = json.loads(data)
        assert ok and payload["exists"] is False and payload["ideas"] == []
        assert payload["summary"] == "" and "write_plan" in payload["hint"]
        # 其他用户不能读计划，也不能写计划
        assert not execute(db, other, gid, "read_plan", {})[0]
        assert not execute(db, other, gid, "write_plan", {
            "summary": "越权计划", "ideas": [{"title": "A", "change": "B"}],
        })[0]
        # 空 ideas 被拒
        assert not execute(db, user, gid, "write_plan", {"summary": "计划", "ideas": []})[0]
        # write_plan 写入 ok 计划
        ok, msg, data = execute(db, user, gid, "write_plan", {
            "purpose": "记录本目标计划", "summary": "先验证几何增强",
            "ideas": [{
                "title": "几何增强", "direction": "几何增强", "change": "加入随机裁剪",
                "hypothesis": "泛化更好", "rationale": "训练集偏小", "risk": "收敛变慢",
            }],
            "hypotheses": ["随机裁剪可提升泛化"], "next_steps": ["观察两轮指标"],
        })
        assert ok and "计划已更新" in msg and "1 条候选方向" in msg
        run_id = json.loads(data)["run_id"]
        latest = agent.latest_ok_plan(db, gid)
        assert latest is not None and latest.id == run_id
        assert latest.kind == "plan" and latest.status == "ok"
        assert latest.result["summary"] == "先验证几何增强"
        assert latest.result["next_steps"] == ["观察两轮指标"]
        ok, _msg, data = execute(db, user, gid, "read_plan", {})
        payload = json.loads(data)
        assert ok and payload["exists"] is True and payload["run_id"] == run_id
        assert payload["summary"] == "先验证几何增强"
        assert payload["ideas"][0]["title"] == "几何增强"
        # 计划不再保存/返回 hypotheses 自由文本（旧调用方传入也会被忽略），假设统一记在假设账本
        assert "hypotheses" not in payload and "hypotheses" not in latest.result
        assert payload["updated_at"]

    _add_strategy(app, p, [gid], focus="聚焦学习率衰减", avoid=["批归一化（无效）"])
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, h_admin1)["id"])
        ok, _msg, data = execute(db, user, gid, "read_strategy", {})
        assert ok
        strategy = json.loads(data)
        assert strategy["version"] == 1 and strategy["model"] == "director-model"
        assert strategy["summary"] == "目标级摘要" and strategy["diagnosis"] == "诊断"
        assert strategy["goal"]["focus"] == "聚焦学习率衰减"
        assert strategy["goal"]["ideas"][0]["title"] == "学习率衰减"
        # read_plan 仍只返回本目标计划，不回退到研究战略
        ok, _msg, data = execute(db, user, gid, "read_plan", {})
        plan_payload = json.loads(data)
        assert ok and plan_payload["exists"] is True
        assert plan_payload["summary"] == "先验证几何增强"
        assert plan_payload["ideas"][0]["title"] == "几何增强"
        # 目标落库内容不变
        db.expire_all()
        assert db.get(Goal, gid).guide == ""


def test_read_plan_returns_no_strategy_when_plan_missing(app, client, h_admin1):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="仅战略项目")
    g = create_goal(client, h_admin1, p["id"], name="仅战略目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    _add_strategy(app, p, [gid], ideas=[
        {"title": "战略方向", "direction": "学习率衰减", "kind": 2, "change": "战略改动"},
    ])
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, h_admin1)["id"])
        ok, _msg, data = execute(db, user, gid, "read_plan", {})
        payload = json.loads(data)
        assert ok and payload["exists"] is False
        assert payload["summary"] == "" and payload["ideas"] == []
        assert "战略方向" not in data and "目标级摘要" not in data
        ok, _msg, data = execute(db, user, gid, "read_strategy", {})
        strategy = json.loads(data)
        assert ok and strategy is not None and strategy["version"] == 1
        assert strategy["goal"]["ideas"][0]["title"] == "战略方向"


def test_plan_ideas_keeps_plan_candidates_when_strategy_misses_goal(app, client, h_admin1):
    p = create_project(client, h_admin1, name="计划兜底项目")
    g = create_goal(client, h_admin1, p["id"], name="计划兜底目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    _add_plan(app, gid, ideas=[
        {"title": "计划方向", "direction": "几何增强", "kind": 0, "change": "计划改动"},
    ])
    with app.state.session_factory() as db:
        assert rd.strategy_for_goal(db, gid) is None
        ideas = agent.plan_ideas(db, gid)
        assert [i["title"] for i in ideas] == ["计划方向"]
        # 派发候选仍非空：即使该目标没有研究战略，也不会落到“没有本目标的条目”提示
        assert len(agent.plan_ideas(db, gid)) == 1


def test_write_plan_rejects_empty_ideas(app, client, h_admin1):
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="空计划项目")
    g = create_goal(client, h_admin1, p["id"], name="空计划目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, h_admin1)["id"])
        assert not execute(db, user, g["id"], "write_plan", {"summary": "计划", "ideas": []})[0]
        assert not execute(db, user, g["id"], "write_plan", {"summary": "", "ideas": [{"title": "A", "change": "B"}]})[0]
        assert not execute(db, user, g["id"], "write_plan", {"summary": 3, "ideas": [{"title": "A", "change": "B"}]})[0]
        assert agent.latest_ok_plan(db, g["id"]) is None


# ---------- 7. coordinator 上下文与研究战略 ----------
def test_coordinator_context_includes_research_strategy(app, client, h_admin1):
    p = create_project(client, h_admin1, name="战略上下文项目")
    g = create_goal(client, h_admin1, p["id"], name="战略上下文目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        ctx, _scope = coordinator._build_context(db, goal, goal.project.owner_id)
        assert ctx["模型训练专家战略"] is None and "模型训练专家战略说明" in ctx
        assert ctx["本目标计划"] is None and "本目标计划说明" in ctx
        assert "write_plan" in ctx["本目标计划说明"]
        assert "最新规划" not in ctx

    _add_strategy(
        app, p, [g["id"]], summary="战略摘要甲", diagnosis="战略诊断乙",
        focus="下一阶段聚焦丙", avoid=["避免丁"], next_steps=["目标动作戊"],
    )
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        ctx, _scope = coordinator._build_context(db, goal, goal.project.owner_id)
        strat = ctx["模型训练专家战略"]
        assert strat["来源"].startswith("模型训练专家战略") and strat["版本"] == 1
        assert strat["模型"] == "director-model" and strat["时间"]
        assert strat["项目摘要"] == "战略摘要甲" and strat["项目诊断"] == "战略诊断乙"
        # 假设单一事实源：战略里的旧 hypotheses 不再注入上下文，由 hypotheses_overview 假设账本提供
        assert "跨实验假设" not in strat
        assert "跨实验假设甲" not in json.dumps(ctx, ensure_ascii=False)
        assert ctx["hypotheses_overview"].startswith("【假设账本】")
        assert strat["本目标现状"] == "目标现状" and strat["下一阶段聚焦"] == "下一阶段聚焦丙"
        assert strat["候选方向"][0]["标题"] == "学习率衰减"
        assert strat["候选方向"][0]["改动"] == "加入余弦退火调度"
        assert strat["应避免"] == ["避免丁"]
        assert strat["后续动作"] == ["目标动作戊"] and strat["项目后续动作"] == ["项目后续动作"]
        # 离线摘要可基于上下文生成
        summary = coordinator._offline_summary(ctx)
        assert "战略上下文目标" in summary

    # 协调者工具规则：战略只读，计划由协调者 write_plan 维护
    rule = coordinator.COORDINATOR_TOOL_RULE
    assert "read_strategy" in rule and "read_plan" in rule and "write_plan" in rule
    assert "不能修改" in rule and "只读" in rule and "项目页" in rule
    assert "约束限制是硬约束" in rule


def test_coordinator_dispatch_includes_strategy_focus_and_avoid(app, client, h_admin1, install_llm):
    p = create_project(client, h_admin1, name="派发战略项目")
    g = create_goal(client, h_admin1, p["id"], name="派发战略目标", target=[99.9, None, None], concurrency=1)
    configure_agent(client, h_admin1, model="coord-model", context_tokens=32000)
    _add_strategy(app, p, [g["id"]], focus="下一阶段聚焦丙", avoid=["应避免丁"])
    app.state.settings.llm_agents_enabled = True
    seen: list[str] = []
    try:
        def handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content)
            seen.append("\n".join(str(m.get("content") or "") for m in payload["messages"]))
            return httpx.Response(200, json=chat_body(json.dumps({
                "title": "学习率衰减", "direction": "学习率衰减", "change": "加入余弦退火调度",
                "hypothesis": "收敛更稳", "risk": "变慢",
            }, ensure_ascii=False)))

        install_llm(handler)
        with app.state.session_factory() as db:
            goal = db.get(Goal, g["id"])
            idea, run = agent.coordinator_dispatch(
                db, goal, serial=1, slot=1, device="CPU", warm_flag=False,
                settings=app.state.settings, transport=app.state.llm_transport,
            )
        assert run is not None and run.status == "ok"
        assert idea is not None and idea["title"] == "学习率衰减"
        prompt = seen[0]
        assert "研究战略" in prompt and "模型训练专家战略" in prompt
        assert "下一阶段聚焦丙" in prompt and "应避免丁" in prompt
        assert "加入余弦退火调度" in prompt
    finally:
        app.state.settings.llm_agents_enabled = False


# ---------- 8. 目标级研究战略（独立版本、严格隔离、任务隔离） ----------
def test_goal_strategy_generation_independent_versions(client, app, h_admin1, install_llm):
    configure_agent(client, h_admin1, model="director-model", context_tokens=32000)
    p = create_project(client, h_admin1, name="目标战略项目")
    ga = create_goal(client, h_admin1, p["id"], name="目标甲-准确率", target=[99.9, None, None], concurrency=1)
    gb = create_goal(client, h_admin1, p["id"], name="目标乙-延迟", target=[None, None, 20.0], concurrency=1)
    other = create_project(client, h_admin1, name="目标战略另一项目")
    other_goal = create_goal(client, h_admin1, other["id"], name="他项目目标", target=[99.9, None, None], concurrency=1)
    pid, aid, bid = p["id"], ga["id"], gb["id"]
    base = f"/api/v1/projects/{pid}/strategy"
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        seen.append(payload)
        sys_text = payload["messages"][0]["content"]
        if f"goal_id={aid}" in sys_text:
            gid, summary = aid, "目标甲战略摘要"
        else:
            gid, summary = bid, "目标乙战略摘要"
        return httpx.Response(200, json=chat_body(
            strategy_json(gid, summary=summary), model="director-model",
        ))

    install_llm(handler)

    # 目标级总览初始为空
    ov = client.get(base, headers=h_admin1, params={"goal_id": aid}).json()
    assert ov["goal_id"] == aid and ov["latest"] is None and ov["last_run"] is None and ov["history"] == []
    assert list(ov["stagnation"].keys()) == [str(aid)]

    # 生成目标甲 v1
    r = client.post(f"{base}/generate", headers=h_admin1, json={"goal_id": aid})
    assert r.status_code == 200, r.text
    st = _wait_status(client, h_admin1, pid, goal_id=aid)
    assert st["finished"] is True and st["running"] is False and st["error"] == ""
    ov_a = client.get(base, headers=h_admin1, params={"goal_id": aid}).json()
    assert ov_a["latest"]["version"] == 1 and ov_a["latest"]["goal_id"] == aid
    assert "legacy" not in ov_a["latest"]
    assert ov_a["latest"]["summary"] == "目标甲战略摘要"
    assert [g["goal_id"] for g in ov_a["latest"]["goals"]] == [aid]
    assert ov_a["last_run"]["id"] == ov_a["latest"]["id"]

    # 目标级提示包含目标完整上下文与兄弟目标简要列表，不包含兄弟目标完整战略
    req_a = seen[-1]
    user_a = req_a["messages"][1]["content"]
    assert "目标甲-准确率" in user_a and "其他目标" in user_a and "目标乙-延迟" in user_a
    assert "方向台账" in user_a and "停滞检测" in user_a and "历史实验总结" in user_a
    assert "上一版战略摘要" in user_a
    assert "目标乙-延迟" not in req_a["messages"][0]["content"]
    assert "目标研究战略" in req_a["messages"][0]["content"]

    # 生成目标乙 v1（独立从 1 开始），再生成目标甲 v2
    client.post(f"{base}/generate", headers=h_admin1, json={"goal_id": bid})
    _wait_status(client, h_admin1, pid, goal_id=bid)
    client.post(f"{base}/generate", headers=h_admin1, json={"goal_id": aid})
    _wait_status(client, h_admin1, pid, goal_id=aid)

    ov_a = client.get(base, headers=h_admin1, params={"goal_id": aid}).json()
    ov_b = client.get(base, headers=h_admin1, params={"goal_id": bid}).json()
    assert ov_a["latest"]["version"] == 2 and ov_a["latest"]["summary"] == "目标甲战略摘要"
    assert [h["version"] for h in ov_a["history"]] == [2, 1]
    assert ov_b["latest"]["version"] == 1 and ov_b["latest"]["summary"] == "目标乙战略摘要"
    assert [h["version"] for h in ov_b["history"]] == [1]
    assert ov_a["latest"]["id"] != ov_b["latest"]["id"]
    assert "目标乙战略摘要" not in json.dumps(ov_a, ensure_ascii=False)
    assert "目标甲战略摘要" not in json.dumps(ov_b, ensure_ascii=False)

    # 缺失 goal_id 一律 422，不存在“项目级总览”
    assert client.get(base, headers=h_admin1).status_code == 422
    assert client.get(f"{base}/status", headers=h_admin1).status_code == 422
    assert client.post(f"{base}/generate", headers=h_admin1, json={}).status_code == 422

    # 目标级任务状态按目标隔离
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, h_admin1)["id"])
        rd._strategy_jobs[(pid, aid)] = {"started_at": time.time(), "done": False, "error": "", "duration": 0.0}
        try:
            assert rd.strategy_job_status(pid, aid)["running"] is True
            assert rd.strategy_job_status(pid, bid)["running"] is False
            with pytest.raises(TypeError):
                rd.strategy_job_status(pid)
            with pytest.raises(HTTPException) as ei:
                rd.start_strategy_async(
                    app.state, user, pid, app.state.settings, goal_id=other_goal["id"],
                    transport=app.state.llm_transport,
                )
            assert ei.value.status_code == 404
        finally:
            rd._strategy_jobs.pop((pid, aid), None)

    # 非法 goal_id：生成/总览/状态均 404
    assert client.post(f"{base}/generate", headers=h_admin1, json={"goal_id": other_goal["id"]}).status_code == 404
    assert client.get(base, headers=h_admin1, params={"goal_id": other_goal["id"]}).status_code == 404
    assert client.get(f"{base}/status", headers=h_admin1, params={"goal_id": other_goal["id"]}).status_code == 404
    assert client.get(base, headers=h_admin1, params={"goal_id": 999999}).status_code == 404

    # 审计记录包含 goal_id
    with app.state.session_factory() as db:
        logs = db.query(AuditLog).filter_by(action="project.strategy").order_by(AuditLog.id).all()
        goal_logs = [row for row in logs if row.detail.get("goal_id") == aid]
        assert goal_logs and all(row.detail["project_id"] == pid for row in goal_logs)
        rows = db.query(ProjectStrategy).filter_by(project_id=pid, goal_id=aid).all()
        assert sorted(r.version for r in rows) == [1, 2]
        assert all(r.result["goals"][0]["goal_id"] == aid for r in rows)


def test_goal_strategy_ignores_null_goal_rows_and_stays_isolated(client, app, h_admin1, install_llm):
    """goal_id IS NULL 的历史项目级战略行不再被读取/提取/合并。"""
    configure_agent(client, h_admin1, model="director-model", context_tokens=32000)
    p = create_project(client, h_admin1, name="目标战略严格项目")
    ga = create_goal(client, h_admin1, p["id"], name="严格目标甲", target=[99.9, None, None], concurrency=1)
    gb = create_goal(client, h_admin1, p["id"], name="严格目标乙", target=[None, None, 20.0], concurrency=1)
    pid, aid, bid = p["id"], ga["id"], gb["id"]
    base = f"/api/v1/projects/{pid}/strategy"

    # 写入一条旧的项目级（goal_id=None）战略行，严格按目标读取时应完全忽略
    with app.state.session_factory() as db:
        project = db.get(Project, pid)
        db.add(ProjectStrategy(
            firm_id=project.firm_id, project_id=pid, goal_id=None, user_id=project.owner_id,
            version=1, status="ok", provider="old", base_url="", model="old-model", error="",
            result={
                "summary": "旧项目级摘要", "diagnosis": "旧诊断", "hypotheses": ["旧假设"],
                "goals": [{
                    "goal_id": aid, "assessment": "旧目标现状", "focus": "旧目标聚焦",
                    "ideas": [{"title": "旧思路", "direction": "学习率衰减", "kind": 2, "change": "旧改动"}],
                    "avoid": ["旧避免"], "next_steps": ["旧动作"],
                }],
                "next_steps": ["旧项目动作"],
            },
            prompt="", response="", latency_ms=0,
        ))
        db.commit()

    ov_a = client.get(base, headers=h_admin1, params={"goal_id": aid}).json()
    assert ov_a["latest"] is None and ov_a["last_run"] is None and ov_a["history"] == []
    ov_b = client.get(base, headers=h_admin1, params={"goal_id": bid}).json()
    assert ov_b["latest"] is None
    with app.state.session_factory() as db:
        assert rd.latest_ok_strategy(db, pid, aid) is None
        assert rd.strategy_for_goal(db, aid) is None
        assert rd.strategy_for_goal(db, bid) is None

    # 生成目标甲独立战略：版本从 1 开始，内容不混入旧项目级行
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat_body(
            strategy_json(aid, summary="新目标甲摘要"), model="director-model",
        ))

    install_llm(handler)
    client.post(f"{base}/generate", headers=h_admin1, json={"goal_id": aid})
    _wait_status(client, h_admin1, pid, goal_id=aid)
    ov_a = client.get(base, headers=h_admin1, params={"goal_id": aid}).json()
    assert ov_a["latest"]["version"] == 1 and ov_a["latest"]["goal_id"] == aid
    assert ov_a["latest"]["summary"] == "新目标甲摘要"
    assert "旧项目级摘要" not in json.dumps(ov_a, ensure_ascii=False)
    with app.state.session_factory() as db:
        sa = rd.strategy_for_goal(db, aid)
        assert sa["scope"] == "goal" and "legacy" not in sa
        assert sa["version"] == 1 and sa["summary"] == "新目标甲摘要"
        assert sa["goal"]["goal_id"] == aid
        # 目标乙没有自己的目标级战略：仍为 None，不提取旧项目级行
        assert rd.strategy_for_goal(db, bid) is None
        # 旧项目级行仍留在库中但被所有读取路径忽略
        rows = db.query(ProjectStrategy).filter_by(project_id=pid).order_by(ProjectStrategy.id).all()
        assert [(r.goal_id, r.version) for r in rows] == [(None, 1), (aid, 1)]