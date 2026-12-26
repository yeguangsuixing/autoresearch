"""假设单一事实源：假设账本是唯一权威来源，计划/研究战略不再保存或注入假设自由文本。

覆盖：
- 协调者计划 write_plan / read_plan / PLAN_SCHEMA_HINT / normalize_plan / 上下文注入 / idea.hypothesis 校验提示
- 执行者 Agent 派发上下文：计划块无假设自由文本，有 hypothesis_snapshot 时给出 statement 与 predicted
- 研究战略：schema / patch / 旧数据兼容 / 上下文注入不再带「跨实验假设」
"""
import json

import httpx
import pytest

from app.models import AgentRun, Experiment, Goal, Hypothesis, Project, ProjectStrategy, User
from app.services import agent, coordinator, hypothesis_eval
from app.services import research_director as rd
from app.services import research_director_chat as director_chat
from app.services.coordinator_tools import FIELDS, TOOLS, execute
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_agent_llm import chat_body
from tests.test_coordinator_stop import _me


# ---------- 辅助 ----------
def _goal(app, client, headers, name, *, domain_task="CNN 图像分类"):
    """配置 Agent 并建项目 + 目标（不启动），返回 (project_id, goal_id, user_id)。"""
    configure_agent(client, headers)
    p = create_project(client, headers, name=name, task=domain_task)
    g = create_goal(client, headers, p["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        uid = db.get(User, _me(client, headers)["id"]).id
    return p["id"], g["id"], uid


def _sess(app, uid):
    db = app.state.session_factory()
    return db, db.get(User, uid)


def _add_hyp(db, user, gid, statement, *, rationale="依据 #1", predicted=None, code=None):
    args = {"purpose": "登记假设", "statement": statement, "rationale": rationale}
    if predicted is not None:
        args["predicted"] = predicted
    if code is not None:
        args["code"] = code
    ok, msg, data = execute(db, user, gid, "add_hypothesis", args)
    assert ok, msg
    return json.loads(data)["hypothesis"]


def _seed_plan(app, gid, *, summary="旧计划摘要", hypotheses=("计划自由文本假设",), ideas=None, next_steps=None):
    """直接写入一条旧格式计划（含 hypotheses 自由文本），验证读取/上下文兼容旧数据。"""
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        result = {
            "summary": summary,
            "hypotheses": list(hypotheses),
            "ideas": ideas if ideas is not None else [
                {"title": "旧候选方向", "direction": "", "kind": None, "change": "旧改动"},
            ],
            "next_steps": next_steps if next_steps is not None else ["旧下一步"],
            "warnings": [],
        }
        row = AgentRun(
            firm_id=goal.firm_id, goal_id=goal.id, user_id=goal.project.owner_id, kind="plan",
            status="ok", provider="coordinator", base_url="https://api.example.invalid/v1",
            model="coord-model", result=result, prompt="plan", response="{}", latency_ms=0,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row.id


def _seed_strategy(app, pid, gid, *, hypotheses=("旧战略自由文本假设",), ideas=None, summary="旧战略摘要"):
    """直接写入一条旧格式战略（含 hypotheses 自由文本），验证旧数据读取兼容且不再注入上下文。"""
    with app.state.session_factory() as db:
        project = db.get(Project, pid)
        versions = [
            r.version for r in db.query(ProjectStrategy).filter_by(project_id=pid, goal_id=gid).all()
        ]
        result = {
            "summary": summary,
            "diagnosis": "旧战略诊断",
            "hypotheses": list(hypotheses),
            "goals": [{
                "goal_id": gid,
                "assessment": "旧目标现状",
                "focus": "旧目标聚焦",
                "ideas": ideas if ideas is not None else [
                    {"title": "旧战略方向", "direction": "", "kind": None, "change": "旧战略改动",
                     "hypothesis": "", "rationale": "旧依据", "risk": "旧风险"},
                ],
                "avoid": ["旧避免"],
                "next_steps": ["旧目标下一步"],
            }],
            "next_steps": ["旧项目下一步"],
        }
        row = ProjectStrategy(
            firm_id=project.firm_id, project_id=pid, goal_id=gid, user_id=project.owner_id,
            version=max(versions, default=0) + 1, status="ok",
            provider="api.example.invalid", base_url="https://api.example.invalid/v1",
            model="director-model", error="", result=result,
            prompt="prompt", response="response", latency_ms=10,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row.id


# ---------- 1. write_plan 工具 schema ----------
def test_write_plan_schema_has_no_hypotheses_and_points_to_ledger():
    tool = next(t["function"] for t in TOOLS if t["function"]["name"] == "write_plan")
    props = tool["parameters"]["properties"]
    assert "hypotheses" not in props
    assert {"purpose", "summary", "ideas", "next_steps"} <= set(props)
    desc = tool["description"]
    assert "假设账本" in desc and "add_hypothesis" in desc
    assert "计划里不写假设" in desc or "假设不再写在计划里" in desc
    assert "hypotheses 为可检验假设" not in desc
    idea_props = FIELDS["write_plan"]["ideas"]["items"]["properties"]
    assert idea_props["hypothesis"]["type"] == "string"
    assert "假设账本 code" in idea_props["hypothesis"].get("description", "")
    # read_strategy 描述不再宣称返回「跨实验假设」，改为指向假设账本
    read_desc = next(
        t["function"]["description"] for t in TOOLS if t["function"]["name"] == "read_strategy"
    )
    assert "跨实验假设" not in read_desc
    assert "list_hypotheses" in read_desc


# ---------- 2. write_plan 忽略旧 hypotheses 参数 ----------
def test_write_plan_ignores_legacy_hypotheses_arg(app, client, h_admin1):
    _pid, gid, uid = _goal(app, client, h_admin1, "计划旧假设参数")
    db, user = _sess(app, uid)
    ok, msg, data = execute(db, user, gid, "write_plan", {
        "purpose": "写计划", "summary": "计划摘要",
        "ideas": [{"title": "几何增强", "change": "加入随机裁剪"}],
        "hypotheses": ["不应保存的假设自由文本"],
        "next_steps": ["观察两轮"],
    })
    assert ok and "计划已更新" in msg, msg
    run = agent.latest_ok_plan(db, gid)
    assert run is not None
    assert "hypotheses" not in run.result
    assert "不应保存的假设自由文本" not in json.dumps(run.result, ensure_ascii=False)
    assert set(run.result) == {"summary", "ideas", "next_steps", "warnings"}
    plan = json.loads(execute(db, user, gid, "read_plan", {"purpose": "读计划"})[2])
    assert plan["exists"] is True
    assert "hypotheses" not in plan
    assert plan["summary"] == "计划摘要"
    db.close()


# ---------- 3. normalize_plan 丢弃 hypotheses、保留 idea.hypothesis ----------
def test_normalize_plan_drops_hypotheses_keeps_idea_hypothesis():
    data = {
        "summary": "s",
        "hypotheses": ["x", "y"],
        "ideas": [
            {"title": "t", "change": "c", "direction": "数据增强", "hypothesis": "H1"},
        ],
        "next_steps": ["n"],
    }
    plan = agent.normalize_plan(data, 2)  # 通用领域（含「数据增强」方向）
    assert "hypotheses" not in plan
    assert set(plan) == {"summary", "ideas", "next_steps"}
    assert plan["summary"] == "s" and plan["next_steps"] == ["n"]
    idea = plan["ideas"][0]
    assert idea["hypothesis"] == "H1"
    assert idea["direction"] == "数据增强" and idea["kind"] == 0


def test_plan_schema_hint_has_no_hypotheses_field_and_mentions_ledger():
    hint = agent.PLAN_SCHEMA_HINT
    assert '"hypotheses"' not in hint
    assert "假设账本" in hint and "add_hypothesis" in hint
    assert '"hypothesis"' in hint  # idea 级字段保留（填账本 code）
    assert "可检验假设不写进计划" in hint


# ---------- 4. 协调者上下文：计划块无假设自由文本，假设来自账本 ----------
def test_coordinator_context_plan_has_no_free_text_hypotheses(app, client, h_admin1):
    _pid, gid, uid = _goal(app, client, h_admin1, "协调者上下文单一假设")
    db, user = _sess(app, uid)
    _add_hyp(db, user, gid, "账本里的权威假设甲")
    db.close()
    _seed_plan(app, gid)
    _seed_strategy(app, _pid, gid)
    with app.state.session_factory() as db2:
        goal = db2.get(Goal, gid)
        ctx, _scope = coordinator._build_context(db2, goal, goal.project.owner_id, settings=app.state.settings)
        plan_ctx = ctx["本目标计划"]
        assert plan_ctx is not None and plan_ctx["摘要"] == "旧计划摘要"
        assert "假设" not in plan_ctx
        assert "计划自由文本假设" not in json.dumps(plan_ctx, ensure_ascii=False)
        ledger = ctx["hypotheses_overview"]
        assert ledger.startswith("【假设账本】")
        assert "账本里的权威假设甲" in ledger
        # 战略块不再注入「跨实验假设」，旧数据里的 hypotheses 不出现在上下文
        strat = ctx["模型训练专家战略"]
        assert strat is not None and "跨实验假设" not in strat
        assert "旧战略自由文本假设" not in json.dumps(ctx, ensure_ascii=False)
        # 计划更新说明也明确不写假设自由文本
        assert "不写假设自由文本" in ctx["本目标计划说明"]
        # 旧计划数据仍可读（read_plan 兼容旧行，只是不再返回 hypotheses 自由文本）
        payload = json.loads(execute(db2, db2.get(User, uid), gid, "read_plan", {"purpose": "读"})[2])
        assert payload["exists"] is True and "hypotheses" not in payload
        assert payload["summary"] == "旧计划摘要"


# ---------- 5. 执行者 Agent 派发上下文：账本兜底、计划块无假设自由文本 ----------
def _dispatch_prompt(app, client, headers, gid, uid, *, serial=1):
    """调 coordinator_dispatch，返回捕获到的模型 prompt 文本与 idea。"""
    app.state.settings.llm_agents_enabled = True
    seen: list[str] = []
    idea_payload = {
        "title": "几何增强", "direction": "几何增强", "change": "加入随机裁剪",
        "hypothesis": "", "risk": "变慢",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        seen.append("\n".join(str(m.get("content") or "") for m in payload["messages"]))
        return httpx.Response(200, json=chat_body(json.dumps(idea_payload, ensure_ascii=False)))

    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        idea, run = agent.coordinator_dispatch(
            db, goal, serial=serial, slot=1, device="CPU", warm_flag=False,
            settings=app.state.settings, transport=httpx.MockTransport(handler),
        )
    return seen[0], idea, run


def test_coordinator_dispatch_context_has_ledger_and_no_plan_free_text(app, client, h_admin1):
    _pid, gid, uid = _goal(app, client, h_admin1, "派发上下文单一假设")
    db, user = _sess(app, uid)
    _add_hyp(db, user, gid, "派发时可见的账本假设")
    db.close()
    _seed_plan(app, gid)
    _seed_strategy(app, _pid, gid)
    try:
        prompt, idea, run = _dispatch_prompt(app, client, h_admin1, gid, uid)
    finally:
        app.state.settings.llm_agents_enabled = False
    assert run is not None and run.status == "ok" and idea is not None
    assert "【假设账本】" in prompt and "派发时可见的账本假设" in prompt
    assert "本目标计划" in prompt and "旧计划摘要" in prompt
    # 计划块不再注入「假设」自由文本；战略块不再注入「跨实验假设」
    assert "计划自由文本假设" not in prompt
    assert "旧战略自由文本假设" not in prompt
    assert "跨实验假设" not in prompt
    assert "本实验验证的假设" not in prompt  # 尚无 hypothesis_snapshot 时不显示


# ---------- 6. 派发上下文在有 hypothesis_snapshot 时给出 statement 与 predicted ----------
def test_dispatch_context_includes_hypothesis_snapshot_statement_and_predicted(app, client, h_admin1):
    _pid, gid, uid = _goal(app, client, h_admin1, "派发假设快照")
    db, user = _sess(app, uid)
    hyp = _add_hyp(
        db, user, gid, "学习率预热可降低早期发散", predicted={"metric": "准确率", "op": ">=", "target": 0.91},
    )
    db.close()
    with app.state.session_factory() as db2:
        goal = db2.get(Goal, gid)
        hyp_row = db2.get(Hypothesis, hyp["id"])
        snapshot = hypothesis_eval.snapshot_for_hypothesis(hyp_row)
        db2.add(Experiment(
            firm_id=goal.firm_id, goal_id=gid, serial=1, kind=1, parent=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="", state="completed", t=30, length=30,
            result="未刷新", metrics=[0.5, 0.4], note="备注",
            hypothesis_id=hyp["id"], hypothesis_snapshot=snapshot,
        ))
        goal.serial = 1
        db2.commit()
        # 助手本身（可直接单测）：返回 code / statement / predicted
        role = agent._dispatch_hypothesis_role(db2, goal, 1)
        assert role["code"] == "H1"
        assert role["statement"] == "学习率预热可降低早期发散"
        assert role["predicted"]["metric"] == "准确率" and role["predicted"]["target"] == 0.91
        # 没有实验/快照的序号返回空
        assert agent._dispatch_hypothesis_role(db2, goal, 99) == {}
    _seed_plan(app, gid)
    try:
        prompt, _idea, run = _dispatch_prompt(app, client, h_admin1, gid, uid)
    finally:
        app.state.settings.llm_agents_enabled = False
    assert run is not None and run.status == "ok"
    assert "本实验验证的假设" in prompt
    assert "学习率预热可降低早期发散" in prompt
    assert "准确率" in prompt and "0.91" in prompt
    assert "计划自由文本假设" not in prompt


# ---------- 7. _plan_payload / read_plan：不返回 hypotheses，warnings 保留且含未知 code 提示 ----------
def test_read_plan_payload_without_hypotheses_and_unknown_code_warning(app, client, h_admin1):
    _pid, gid, uid = _goal(app, client, h_admin1, "计划未知假设 code")
    db, user = _sess(app, uid)
    _add_hyp(db, user, gid, "账本已有假设 H1")
    # 无计划：不返回 hypotheses 字段
    empty = json.loads(execute(db, user, gid, "read_plan", {"purpose": "读"})[2])
    assert empty["exists"] is False and "hypotheses" not in empty

    # idea.hypothesis 填不存在的 H9：不报错、写入成功，warnings 提示先 add_hypothesis
    ok, msg, data = execute(db, user, gid, "write_plan", {
        "purpose": "写计划", "summary": "计划摘要",
        "ideas": [
            {"title": "几何增强", "change": "加入随机裁剪", "hypothesis": "H9"},
            {"title": "学习率衰减", "change": "余弦退火", "hypothesis": "H1"},
            {"title": "类别权重", "change": "调整权重", "hypothesis": ""},
        ],
    })
    assert ok and "计划已更新" in msg, msg
    res = json.loads(data)
    assert res["warnings"] and len(res["warnings"]) == 1
    warning = res["warnings"][0]
    assert "H9" in warning and "不在假设账本中" in warning and "add_hypothesis" in warning
    assert "H9" in msg and "add_hypothesis" in msg
    assert "hypotheses" not in res
    plan = json.loads(execute(db, user, gid, "read_plan", {"purpose": "读"})[2])
    assert "hypotheses" not in plan
    assert plan["warnings"] == res["warnings"]
    assert [i["hypothesis"] for i in plan["ideas"]] == ["H9", "H1", ""]
    # 计划本身不改写（idea 保留模型给的 code）
    run = agent.latest_ok_plan(db, gid)
    assert run.result["warnings"] == res["warnings"]
    db.close()


# ---------- 8. 研究战略 schema / prompt 文案不含 hypotheses ----------
def test_goal_strategy_schema_hint_and_rule_no_hypotheses():
    hint = rd.GOAL_STRATEGY_SCHEMA_HINT
    assert '"hypotheses": [' not in hint
    assert "假设账本" in hint and "add_hypothesis" in hint
    idea_line = next(line for line in hint.splitlines() if '"title": "方向名（不超过 40 字）"' in line)
    assert "假设账本 code" in idea_line and "假设" in idea_line
    rule = rd.GOAL_DIRECTOR_SYSTEM_RULE
    assert "summary、diagnosis、next_steps 与 goals" in rule
    assert "研究假设不写进研究战略" in rule


def test_normalize_strategy_drops_hypotheses_keeps_idea_hypothesis():
    from types import SimpleNamespace

    project = SimpleNamespace(domain=2)
    goals = [SimpleNamespace(id=1)]
    res = rd.normalize_strategy({
        "summary": "s", "diagnosis": "d", "hypotheses": ["a", "b"],
        "goals": [{
            "goal_id": 1, "assessment": "a", "focus": "f",
            "ideas": [{"title": "t", "direction": "数据增强", "change": "c", "hypothesis": "H2"}],
        }],
    }, project, goals)
    assert "hypotheses" not in res
    assert set(res) == {"summary", "diagnosis", "goals", "next_steps"}
    assert res["goals"][0]["ideas"][0]["hypothesis"] == "H2"


def test_goal_strategy_context_has_ledger_and_prev_digest_without_hypotheses(app, client, h_admin1):
    pid, gid, uid = _goal(app, client, h_admin1, "战略上下文假设账本")
    db, user = _sess(app, uid)
    _add_hyp(db, user, gid, "战略应看到的账本假设")
    db.close()
    _seed_strategy(app, pid, gid)
    with app.state.session_factory() as db2:
        goal = db2.get(Goal, gid)
        project = goal.project
        ctx = rd._goal_strategy_context(db2, project, goal, app.state.settings)
        assert ctx["假设账本"].startswith("【假设账本】")
        assert "战略应看到的账本假设" in ctx["假设账本"]
        digest = ctx["上一版战略摘要"]
        assert digest is not None and "假设" not in digest
        assert "旧战略自由文本假设" not in json.dumps(ctx, ensure_ascii=False)
        messages, _ctx = rd.build_goal_strategy_messages(db2, user, project, goal, settings=app.state.settings)
        user_text = messages[1]["content"]
        assert "假设账本" in user_text and "战略应看到的账本假设" in user_text
        assert '"hypotheses": [' not in user_text
        assert "旧战略自由文本假设" not in user_text


# ---------- 9. 研究战略 patch / write_strategy：忽略 hypotheses、不报错 ----------
def test_strategy_patch_fields_and_merge_ignore_hypotheses(app, client, h_admin1):
    assert "hypotheses" not in rd.STRATEGY_PATCH_FIELDS
    assert set(rd.STRATEGY_PATCH_FIELDS) == {"summary", "diagnosis", "goals", "next_steps"}
    pid, gid, uid = _goal(app, client, h_admin1, "战略补丁忽略假设")
    _seed_strategy(app, pid, gid)
    with app.state.session_factory() as db:
        project = db.get(Goal, gid).project
        goal = db.get(Goal, gid)
        merged = rd.merge_strategy_patch(
            db, project,
            {"summary": "新战略摘要", "hypotheses": ["不应写入的新假设"]},
            [goal], goal_id=gid,
        )
        assert merged["summary"] == "新战略摘要"
        assert "hypotheses" not in merged
        # 其他未知字段仍严格拒绝
        with pytest.raises(ValueError):
            rd.merge_strategy_patch(db, project, {"project_id": 1}, [goal], goal_id=gid)
        # 旧战略数据兼容：strategy_dto 仍返回旧 hypotheses（不崩，供历史查看）；
        # strategy_for_goal（协调者 read_strategy / 上下文读取路径）不再返回 hypotheses 字段
        old_row = db.query(ProjectStrategy).filter_by(project_id=pid, goal_id=gid).order_by(ProjectStrategy.id).first()
        dto = rd.strategy_dto(old_row)
        assert dto["hypotheses"] == ["旧战略自由文本假设"]
        sf = rd.strategy_for_goal(db, gid)
        assert "hypotheses" not in sf and sf["summary"] == "旧战略摘要"
        # 上下文 build_context 不再注入旧 hypotheses
        ctx = director_chat.build_context(
            db, project, settings=app.state.settings, limit=16000, current_goal_id=gid,
        )
        strat_ctx = ctx["最新研究战略"]
        assert "跨实验假设" not in strat_ctx
        assert "旧战略自由文本假设" not in json.dumps(ctx, ensure_ascii=False)
        assert ctx["假设账本"].startswith("【假设账本】")
    # write_strategy 工具 schema 不含 hypotheses；正常写入的新版本不含 hypotheses
    assert "hypotheses" not in director_chat.FIELDS["write_strategy"]
    read_desc = next(t["function"]["description"] for t in director_chat.TOOLS if t["function"]["name"] == "read_strategy")
    assert "跨实验假设" not in read_desc
    with app.state.session_factory() as db2:
        user = db2.get(User, uid)
        project = db2.get(Goal, gid).project
        ok, msg, body = director_chat.execute(db2, user, project, "write_strategy", {
            "purpose": "写战略", "summary": "对话写入的新战略",
            "goals": [{"goal_id": gid, "focus": "新聚焦"}],
        }, current_goal_id=gid)
        assert ok, msg
        data = json.loads(body)
        # DTO 保留历史兼容字段（新版本为空列表）；真正的落库 result 不含 hypotheses
        assert data["hypotheses"] == [] and data["summary"] == "对话写入的新战略"
        rows = db2.query(ProjectStrategy).filter_by(project_id=pid, goal_id=gid).order_by(ProjectStrategy.version).all()
        latest = rows[-1].result
        assert latest["summary"] == "对话写入的新战略"
        assert "hypotheses" not in latest
        assert rows[0].result["hypotheses"] == ["旧战略自由文本假设"]  # 旧版本行保留原值（读取兼容）
        # 旧提示词/模型仍传 hypotheses：工具层按 schema 拒绝（不写入、不崩）；直接调 write_strategy_version 则忽略
        ok2, msg2, _body2 = director_chat.execute(db2, user, project, "write_strategy", {
            "purpose": "写战略", "summary": "带旧字段",
            "hypotheses": ["对话不应写入的假设"],
            "goals": [{"goal_id": gid, "focus": "又一次聚焦"}],
        }, current_goal_id=gid)
        assert ok2 is False and "未知" in msg2
        assert len(db2.query(ProjectStrategy).filter_by(project_id=pid, goal_id=gid).all()) == len(rows)
        row = rd.write_strategy_version(
            db2, user, project, {"summary": "忽略旧字段", "hypotheses": ["仍不应写入"]}, goal_id=gid,
            source="test",
        )
        assert "hypotheses" not in row.result and "仍不应写入" not in json.dumps(row.result, ensure_ascii=False)
