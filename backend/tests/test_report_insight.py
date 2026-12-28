"""实验研究报告增强内容测试：结论速览、实验设计与可信度、产物与评估、失败根因、决策下一步、知识库污染防护与修复迁移。"""

import json

from sqlalchemy import select, text

from app.models import AgentRun, Checkpoint, Experiment, KnowledgeEntry, Project, Goal, User
from app.services import report_export
from app.services import report_insight as insight
from tests.conftest import configure_agent, create_goal, create_project, login


def _make(app, client, headers):
    configure_agent(client, headers, model="orbit-demo")
    p = create_project(client, headers, name="洞察报告项目", task="CNN 图像分类")
    g = create_goal(client, headers, p["id"], name="洞察报告目标", target=[99.9, None, None], concurrency=1)
    return p, g


def _real_env(app):
    from app.models import TrainingEnv

    with app.state.session_factory() as db:
        owner_id = db.scalar(select(User.id).where(User.email == "admin1@test.local"))
        env = TrainingEnv(
            owner_id=owner_id, name="洞察训练机", host="10.0.0.9", port=22, username="u",
            auth_type="password", password_enc="x", remote_root="/data/orbit", reference_dir="/data/ref",
        )
        db.add(env)
        db.commit()
        return env.id


def _seed(app, goal_id, *, metrics=(93.8, 92.9, 12.8), result="刷新最佳", state="completed", remote_exit=0,
          remote_log="", note="", repeats=None, env_id=None, serials=None):
    if env_id is None:
        env_id = _real_env(app)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal_id)
        if repeats is not None:
            g.repeats = repeats
        serials = serials or [1]
        out = []
        for s in serials:
            exp = Experiment(
                firm_id=g.firm_id, goal_id=g.id, serial=s, kind=0, parent=0, refs_list=[], slot=1, device="CPU",
                dataset={}, tests=[], state=state, result=result,
                metrics=list(metrics) if metrics is not None else None,
                env_id=env_id, remote_dir="/data/w", remote_log=remote_log, remote_status="exited" if remote_exit is not None else "submitted",
                remote_exit=remote_exit, remote_command="python train.py --seed 7",
                note=note,
            )
            db.add(exp)
            db.flush()
            out.append(exp.id)
        db.commit()
    return out


def test_quick_summary_and_design_and_artifacts_in_report(client, h_admin1, app):
    p, g = _make(app, client, h_admin1)
    (exp_id,) = _seed(app, g["id"], metrics=(93.8, 92.9, 12.8), result="刷新最佳", note="首个实验，建立当前最佳基线")
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        db.add(Checkpoint(firm_id=exp.firm_id, experiment_id=exp_id,
                          path="/data/w/best.pt", size_mb=2.6, protected=True))
        db.commit()
    r = client.get(f"/api/v1/experiments/{exp_id}/report", headers=h_admin1)
    assert r.status_code == 200, r.text
    rep = r.json()

    # 顶部结论速览（非编号章节）
    conclusion = rep["conclusion"]
    assert conclusion["title"] == "结论速览"
    assert conclusion["one_line"].startswith("方向") and "刷新最佳" in conclusion["one_line"]
    labels = [c[0] for c in conclusion["cards"]]
    assert labels == ["判定", "假设是否被支持", "关键指标 vs 来源", "是否进入当前最佳", "可信度 / 是否需复验", "下一步建议"]
    cards = dict((c[0], c[1]) for c in conclusion["cards"])
    assert cards["判定"] == "刷新最佳"
    assert "假设被支持" in cards["假设是否被支持"]
    assert "93.800" in cards["关键指标 vs 来源"]
    assert "EXP-1" in cards["是否进入当前最佳"] or "当前最佳" in cards["是否进入当前最佳"]
    assert cards["下一步建议"]
    assert conclusion["adopt"].startswith("已采纳")
    assert conclusion["next_actions"]

    by_key = {s["key"]: s for s in rep["sections"]}
    assert [s["key"] for s in rep["sections"]] == [
        "background", "references", "hypothesis", "plan", "run", "result", "summary",
    ]
    # 章节 3：实验设计与变量控制（可信度）kv
    hyp_blocks = by_key["hypothesis"]["blocks"]
    design = next(b for b in hyp_blocks if b.get("type") == "kv" and b.get("title") == "实验设计与变量控制（可信度）")
    d = {row[0]: row[1] for row in design["rows"]}
    assert "对照组 / 基线" in d and "控制变量 / 改动范围" in d and "保持不变项" in d
    assert d["随机种子"] == "7"
    assert "重复次数" in d and "可信度等级" in d
    assert any(b.get("type") == "list" for b in hyp_blocks)
    # 章节 6：产物与评估（checkpoint）
    res_blocks = by_key["result"]["blocks"]
    artifacts = next(b for b in res_blocks if b.get("type") == "kv" and b.get("title") == "产物与评估")
    a = {row[0]: row[1] for row in artifacts["rows"]}
    assert "评估测试集" in a and "结果指标" in a
    assert "采用的 checkpoint" in a and "/data/w/best.pt" in a["采用的 checkpoint"]
    assert any("已保护" in v for k, v in a.items() if "保护" in k)
    # 章节 7：决策与下一步 + 后续实验
    sum_blocks = by_key["summary"]["blocks"]
    decision = next(b for b in sum_blocks if b.get("type") == "kv" and b.get("title") == "决策与下一步")
    dl = {row[0]: row[1] for row in decision["rows"]}
    assert dl["是否采纳 / 更新最佳"].startswith("已采纳")
    assert dl["下一步行动"] and dl["需复验事项"] and dl["后续实验"]
    assert any(b.get("type") == "downstream" for b in sum_blocks)
    # 第一章精简：不再出现“立项摘要（实际记录）”的重复句
    bg_text = " ".join(b.get("text", "") for b in by_key["background"]["blocks"])
    assert "立项摘要（实际记录）" not in bg_text
    # 明细折叠标记
    run_flags = by_key["run"]["blocks"]
    assert any(b.get("collapsible") for b in run_flags)
    assert any(b.get("type") == "log" and b.get("collapsible") for b in res_blocks)
    # Markdown 导出含结论速览
    md = report_export.render_report_markdown(rep)
    assert "## 结论速览" in md and "> 方向" in md
    assert report_export.render_report_markdown(rep).index("## 结论速览") < md.index("## 关键指标")


def test_failure_root_cause_and_no_placeholder_summary(client, h_admin1, app):
    p, g = _make(app, client, h_admin1)
    (exp_id,) = _seed(
        app, g["id"], metrics=None, result="失败", state="completed", remote_exit=1,
        remote_log="Traceback (most recent call last):\n  File train.py line 3\nRuntimeError: CUDA out of memory",
        note="远端训练失败，未产生有效指标。",
    )
    r = client.get(f"/api/v1/experiments/{exp_id}/report", headers=h_admin1)
    assert r.status_code == 200, r.text
    rep = r.json()
    by_key = {s["key"]: s for s in rep["sections"]}
    res_blocks = by_key["result"]["blocks"]
    fail = next(b for b in res_blocks if b.get("type") == "kv" and b.get("title") == "失败 / 异常根因")
    f = {row[0]: row[1] for row in fail["rows"]}
    assert f["根因分类"] == "资源"
    assert "退出码 1" in f["证据（退出码 / 日志 / 说明）"]
    assert f["失败阶段"] and f["直接原因"] and f["修复 / 重试条件"]
    # 产物与评估：未生成 checkpoint 时明确未记录
    artifacts = next(b for b in res_blocks if b.get("type") == "kv" and b.get("title") == "产物与评估")
    a = {row[0]: row[1] for row in artifacts["rows"]}
    assert any("未生成或未登记 best.pt" in v or "未登记 best.pt" in v for v in a.values())
    # 方案章没有占位句“未记录独立方案总结”
    plan_text = " ".join(b.get("text", "") for b in by_key["plan"]["blocks"])
    assert "未记录独立方案总结" not in plan_text
    # 结论速览：失败判定不可采纳，且下一步
    cards = dict((c[0], c[1]) for c in rep["conclusion"]["cards"])
    assert cards["判定"] == "失败"
    assert "无法判定" in cards["假设是否被支持"]
    assert rep["conclusion"]["adopt"].startswith("未采纳")


def test_polluted_knowledge_entry_is_not_used_as_lesson_and_db_repair_migrates(client, h_admin1, app):
    p, g = _make(app, client, h_admin1)
    (exp_id,) = _seed(app, g["id"], metrics=(93.8, 92.9, 12.8), result="刷新最佳", note="首个实验")
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        db.add(KnowledgeEntry(
            firm_id=exp.firm_id, goal_id=g["id"], experiment_id=exp_id, code=f"K-{g['id']:02d}-1",
            kind="正向经验",
            content="执行者 Agent 回报失败（Qwen/Qwen3.8-27B）：请求超时（20s）：The read operation timed out",
            credibility="中（单次实验，待复验）",
        ))
        db.commit()
    r = client.get(f"/api/v1/experiments/{exp_id}/report", headers=h_admin1)
    assert r.status_code == 200, r.text
    rep = r.json()
    summary_blocks = next(s for s in rep["sections"] if s["key"] == "summary")["blocks"]
    joined = json.dumps(summary_blocks, ensure_ascii=False)
    # 知识库原内容（执行者 Agent 回报失败 / 请求超时）不作为经验教训出现在结论正文
    assert "执行者 Agent 回报失败（Qwen/Qwen3.8-27B）：请求超时" not in joined
    # 而是按真实结果摘要重述，并说明原条目失效
    assert "首个实验" in joined
    assert "已按实验结果摘要重述" in joined
    ev = next(b for b in summary_blocks if b.get("type") == "kv" and any(r0[0] == "反例 / 支撑" for r0 in b.get("rows", [])))
    evidence_val = next(r0[1] for r0 in ev["rows"] if r0[0] == "反例 / 支撑")
    assert "回报失败信息" in evidence_val
    assert any("原内容为「执行者 Agent 回报失败」调用错误" in (b.get("text") or "") for b in summary_blocks)

    # 启动修复迁移：把污染条目的 content 重述为实验结果摘要
    from app.db.session import init_schema

    init_schema(app.state.session_factory.kw["bind"])
    with app.state.session_factory() as db:
        row = db.scalars(select(KnowledgeEntry).where(KnowledgeEntry.experiment_id == exp_id)).first()
        assert row is not None
        assert not row.content.startswith("执行者 Agent 回报失败")
        assert "请求超时" not in row.content
        assert "首个实验" in row.content and "刷新最佳" in row.content


def test_agent_report_block_merged_into_summary_chapter_and_export(client, h_admin1, app):
    p, g = _make(app, client, h_admin1)
    (exp_id,) = _seed(app, g["id"], metrics=(93.8, 92.9, 12.8), result="刷新最佳", note="首个实验")
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        db.add(AgentRun(
            firm_id=exp.firm_id, goal_id=g["id"], user_id=1, kind="experiment", provider="x",
            base_url="https://x.invalid/v1", model="orbit-demo", status="ok", prompt="", response="r", result={
                "serial": 1, "status": "刷新最佳", "report": "模型回报正文。", "lesson": "经验条目", "next_step": "下一步建议",
            }, error="", latency_ms=123, created_at=exp.created_at,
        ))
        db.commit()
    rep = client.get(f"/api/v1/experiments/{exp_id}/report", headers=h_admin1).json()
    keys = [s["key"] for s in rep["sections"]]
    assert "agent-report" not in keys and keys[-1] == "summary"
    summary = next(s for s in rep["sections"] if s["key"] == "summary")
    block = next(b for b in summary["blocks"] if b.get("type") == "agent_report")
    assert block["title"] == "执行者 Agent 回报（模型生成）"
    assert block["text"] == "模型回报正文。"
    md = report_export.render_report_markdown(rep)
    assert md.count("\n## 执行者 Agent 回报（模型生成）") == 0
    assert "### 执行者 Agent 回报（模型生成）" in md
    assert "**写入知识库的经验：**经验条目" in md


def test_simulated_report_has_conclusion_and_new_blocks(client, h_admin1, app):
    configure_agent(client, h_admin1, model="orbit-demo")
    p = create_project(client, h_admin1, name="模拟洞察项目", task="CNN 图像分类")
    g = create_goal(client, h_admin1, p["id"], name="模拟洞察目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        exp = Experiment(
            firm_id=db.get(Goal, g["id"]).firm_id, goal_id=g["id"], serial=3, kind=0, parent=0, refs_list=[],
            slot=1, device="CPU", dataset={}, tests=[], state="completed", result="未超越",
            metrics=[90.5, 91.0, 13.0], length=10, t=10,
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id
    rep = client.get(f"/api/v1/experiments/{exp_id}/report", headers=h_admin1).json()
    assert rep["mode"] == "sim"
    assert rep["conclusion"]["title"] == "结论速览"
    t = {c[0]: c[1] for c in rep["conclusion"]["cards"]}
    assert t["判定"] == "未超越"
    by_key = {s["key"]: s for s in rep["sections"]}
    assert any(b.get("title") == "实验设计与变量控制（可信度）" for b in by_key["hypothesis"]["blocks"])
    assert any(b.get("title") == "产物与评估" for b in by_key["result"]["blocks"])
    assert any(b.get("title") == "决策与下一步" for b in by_key["summary"]["blocks"])
