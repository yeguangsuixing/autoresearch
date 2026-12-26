"""假设账本第二期：预测快照 + 自动判定 + 证据闭环 + 负结果进历史总结与计划去重。"""
import json

from sqlalchemy import select

from app.models import (
    CoordinatorNotice,
    Experiment,
    Goal,
    Hypothesis,
    HypothesisExperiment,
    User,
)
from app.services import coordinator as coord_svc
from app.services import history_summary, hypothesis_eval, sim
from app.services.coordinator_tools import compact_hypotheses_text, execute
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_coordinator_stop import _me


# ---------- 辅助 ----------
def _goal(app, client, headers, name):
    """配置 Agent 并建项目 + 目标（不启动），返回 (project_id, goal_id, user_id)。"""
    configure_agent(client, headers)
    p = create_project(client, headers, name=name)
    g = create_goal(client, headers, p["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        uid = db.get(User, _me(client, headers)["id"]).id
    return p["id"], g["id"], uid


def _sess(app, uid):
    db = app.state.session_factory()
    return db, db.get(User, uid)


def _m0(app, gid):
    """目标第一个指标名（整体指标，用于 predicted.metric 下标取值路径）。"""
    with app.state.session_factory() as db:
        return sim.metric_names(db.get(Goal, gid))[0]


def _pred(metric, op=">=", target=0.95, test_set=""):
    return {"metric": metric, "op": op, "target": target, "test_set": test_set}


def _set_goal_state(app, gid, state="研究中", **extra):
    with app.state.session_factory() as db:
        g = db.get(Goal, gid)
        g.state = state
        for k, v in extra.items():
            setattr(g, k, v)
        db.commit()


def _add_hyp(db, user, gid, statement, predicted=None, rationale="依据 #1", **extra):
    args = {"purpose": "登记假设", "statement": statement, "rationale": rationale, **extra}
    if predicted is not None:
        args["predicted"] = predicted
    ok, msg, data = execute(db, user, gid, "add_hypothesis", args)
    assert ok, msg
    return json.loads(data)["hypothesis"]


def _dispatch_with_hyp(app, gid, uid, code, *, title="改动", change="改动内容", monkeypatch=None):
    """用 start_experiment(hypothesis_code=...) 派发一个实验（不真正启动准备），返回 serial。"""
    if monkeypatch is not None:
        monkeypatch.setattr("app.services.dispatch_jobs.start_preparation", lambda *a, **k: None)
    _set_goal_state(app, gid, "研究中", held=[])
    db, user = _sess(app, uid)
    ok, msg, data = execute(db, user, gid, "start_experiment", {
        "purpose": "p", "direction": {"title": title, "change": change}, "hypothesis_code": code,
    }, settings=app.state.settings)
    db.close()
    assert ok and json.loads(data).get("serials"), msg
    return json.loads(data)["serials"][0]


def _finish_serial(app, gid, serial, *, metrics, test_metrics=None, note=None):
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        exp = db.scalar(select(Experiment).where(Experiment.goal_id == gid, Experiment.serial == serial))
        sim.finish_experiment(db, goal, exp, None, settings=None, real=True, metrics=metrics,
                              test_metrics=test_metrics, note=note)
        db.commit()
        return exp.id


def _seed_exp(app, gid, *, serial, metrics=None, relation=None, hyp_id=None, state="completed",
              result="未刷新", note="备注"):
    """直接造一条实验（可关联假设），返回 experiment id。"""
    with app.state.session_factory() as db:
        g = db.get(Goal, gid)
        exp = Experiment(
            firm_id=g.firm_id, goal_id=gid, serial=serial, kind=1, parent=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="", state=state, t=30, length=30,
            result=result, metrics=metrics, note=note, hypothesis_id=hyp_id,
        )
        db.add(exp)
        db.flush()
        if relation is not None and hyp_id is not None:
            db.add(HypothesisExperiment(
                hypothesis_id=hyp_id, experiment_id=exp.id, relation=relation,
            ))
        g.serial = max(g.serial or 0, serial)
        db.commit()
        return exp.id


def _eval_exp(app, gid, exp_id):
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        hypothesis_eval.evaluate_for_experiment(db, goal, db.get(Experiment, exp_id))
        db.commit()


def _notices(app, gid):
    with app.state.session_factory() as db:
        rows = db.scalars(
            select(CoordinatorNotice).where(CoordinatorNotice.goal_id == gid)
            .order_by(CoordinatorNotice.id.desc())
        ).all()
        return [r.text for r in rows]


# ---------- 1. 判定纯逻辑 ----------
def test_compare_value_ops_and_boundary():
    assert hypothesis_eval.compare_value(">=", 0.05, 0.05) is True
    assert hypothesis_eval.compare_value(">=", 0.05, 0.05 - 5e-10) is True  # 容差内视为相等
    assert hypothesis_eval.compare_value(">=", 0.05, 0.05 - 1e-3) is False
    assert hypothesis_eval.compare_value("<=", 0.05, 0.05) is True
    assert hypothesis_eval.compare_value("<=", 0.05, 0.05 + 5e-10) is True
    assert hypothesis_eval.compare_value("<=", 0.05, 0.051) is False
    assert hypothesis_eval.compare_value(">", 0.05, 0.05) is False  # 严格大于：相等不满足
    assert hypothesis_eval.compare_value(">", 0.05, 0.05 + 5e-10) is False  # 差 5e-10 在容差内
    assert hypothesis_eval.compare_value(">", 0.05, 0.05 + 1e-8) is True
    assert hypothesis_eval.compare_value("<", 0.05, 0.05) is False
    assert hypothesis_eval.compare_value("<", 0.05, 0.05 - 5e-10) is False
    assert hypothesis_eval.compare_value("<", 0.05, 0.0499) is True
    # 非法输入
    assert hypothesis_eval.compare_value("==", 0.05, 0.05) is None
    assert hypothesis_eval.compare_value(">=", 0.05, None) is None
    assert hypothesis_eval.compare_value(">=", 0.05, True) is None


def test_recommended_from_counts_rules():
    rec = hypothesis_eval.recommended_from_counts
    # 1 个 tests、无 control → needs_more_data
    assert rec(1, False, 1, 0) == "needs_more_data"
    # 2 个 tests、无 control → needs_more_data（缺对照）
    assert rec(2, False, 2, 0) == "needs_more_data"
    # 1 个 tests + control → needs_more_data（重复不足）
    assert rec(1, True, 1, 0) == "needs_more_data"
    # 0 个 tests + control → needs_more_data
    assert rec(0, True, 0, 0) == "needs_more_data"
    # 证据充分：全部满足 → supported
    assert rec(2, True, 2, 0) == "supported"
    # 全部不满足 → refuted
    assert rec(2, True, 0, 2) == "refuted"
    # 混合 → inconclusive
    assert rec(2, True, 1, 1) == "inconclusive"
    # 含无法判定 → inconclusive
    assert rec(2, True, 1, 0) == "inconclusive"
    assert rec(3, True, 0, 0) == "inconclusive"


def test_evidence_from_rows_control_not_counted():
    rows = [
        {"relation": "tests", "state": "completed", "verdict": "predicted_met"},
        {"relation": "ablation", "state": "completed", "verdict": "predicted_met"},
        {"relation": "control", "state": "completed", "verdict": None},
        {"relation": "tests", "state": "running", "verdict": None},  # 未完成不计
    ]
    ev = hypothesis_eval.evidence_from_rows(rows)
    assert ev == {"repeats": 2, "has_control": True, "met_count": 2, "not_met_count": 0,
                  "recommended": "supported"}
    # control 不计入 repeats
    ev2 = hypothesis_eval.evidence_from_rows([{"relation": "control", "state": "completed", "verdict": None}])
    assert ev2["repeats"] == 0 and ev2["has_control"] is True and ev2["recommended"] == "needs_more_data"


def test_resolve_metric_paths(app, client, h_admin1):
    _pid, gid, _uid = _goal(app, client, h_admin1, "指标取值")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        names = sim.metric_names(goal)
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=gid, serial=1, kind=1, parent=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="", state="completed",
            metrics=[0.9, 0.8, 0.1], test_metrics={"集A": {"错误率": 0.03}, "集B": {"错误率": 0.08}},
        )
        # 1) test_set 指定：只从 test_metrics[test_set] 取
        val, src = hypothesis_eval.resolve_metric(
            goal, exp, {"metric": "错误率", "op": "<=", "target": 0.05, "test_set": "集A"})
        assert val == 0.03 and src == "集A"
        # 指定测试集里没有该指标 → None（不回退整体指标）
        val, _src = hypothesis_eval.resolve_metric(
            goal, exp, {"metric": "错误率", "op": "<=", "target": 0.05, "test_set": "集C"})
        assert val is None
        # 2) 未指定 test_set：先按 goal 指标名在 metrics 按下标取
        val, src = hypothesis_eval.resolve_metric(
            goal, exp, {"metric": names[0], "op": ">=", "target": 0.5, "test_set": ""})
        assert val == 0.9 and src == ""
        # 3) metrics 里找不到（不是整体指标名）：再到各测试集的 test_metrics 找同名键（按键顺序取第一个）
        val, src = hypothesis_eval.resolve_metric(
            goal, exp, {"metric": "错误率", "op": "<=", "target": 0.05, "test_set": ""})
        assert val == 0.03 and src == "集A"
        # 4) 都没有 → None
        val, _src = hypothesis_eval.resolve_metric(
            goal, exp, {"metric": "不存在的指标", "op": "<=", "target": 0.05, "test_set": ""})
        assert val is None


# ---------- 2. 派发快照 + finish_experiment 自动判定 ----------
def test_start_experiment_writes_predicted_snapshot(app, client, h_admin1, monkeypatch):
    _pid, gid, uid = _goal(app, client, h_admin1, "派发快照")
    pred = _pred(_m0(app, gid))
    db, user = _sess(app, uid)
    hyp = _add_hyp(db, user, gid, "正则化能把准确率提到 95% 以上", predicted=pred)
    db.close()
    _dispatch_with_hyp(app, gid, uid, hyp["code"], title="加正则化", monkeypatch=monkeypatch)
    with app.state.session_factory() as db2:
        exp = db2.scalar(select(Experiment).where(Experiment.goal_id == gid, Experiment.serial == 1))
        assert exp.hypothesis_id == hyp["id"]
        assert exp.hypothesis_snapshot == {
            "hypothesis_id": hyp["id"], "code": "H1", "statement": hyp["statement"], "predicted": pred,
        }
        links = db2.scalars(select(HypothesisExperiment).where(HypothesisExperiment.experiment_id == exp.id)).all()
        assert [link.relation for link in links] == ["tests"] and links[0].verdict is None


def test_finish_experiment_writes_verdict_note_and_notice(app, client, h_admin1, monkeypatch):
    _pid, gid, uid = _goal(app, client, h_admin1, "自动判定")
    m0 = _m0(app, gid)
    pred = _pred(m0)
    db, user = _sess(app, uid)
    hyp = _add_hyp(db, user, gid, "正则化能把准确率提到 95% 以上", predicted=pred)
    db.close()
    _dispatch_with_hyp(app, gid, uid, hyp["code"], monkeypatch=monkeypatch)
    exp_id = _finish_serial(app, gid, 1, metrics=[0.97, 0.96, 10.0])
    with app.state.session_factory() as db2:
        link = db2.scalar(select(HypothesisExperiment).where(HypothesisExperiment.experiment_id == exp_id))
        assert link.verdict == "predicted_met"
        assert f"预测 {m0} ≥ 0.95" in link.verdict_note and "实测 0.97 (EXP-1)" in link.verdict_note
        assert "无对照" in link.verdict_note and "证据：1 个验证实验，无对照" in link.verdict_note
        assert "(需补证据)" not in link.verdict_note  # 证据不足只在 note 里说明，不覆盖单条指标判定
        vm = link.verdict_metrics
        assert vm["predicted_metric"] == m0 and vm["predicted_op"] == ">="
        assert vm["predicted_target"] == 0.95 and vm["actual"] == 0.97
        assert vm["control_actual"] is None and vm["repeats"] == 1 and vm["verdict"] == "predicted_met"
        assert link.verdict_at is not None
        # 假设级证据：1 个验证实验无对照 → needs_more_data（不自动建议 supported/refuted）
        hrow = db2.get(Hypothesis, hyp["id"])
        ev = hypothesis_eval.hypothesis_evidence_summary(db2, hrow)
        assert ev == {"repeats": 1, "has_control": False, "met_count": 1, "not_met_count": 0,
                      "recommended": "needs_more_data"}
        goal = db2.get(Goal, gid)
        assert any("假设 H1 判定" in line and "满足" in line for line in (goal.log or []))
        assert any("需补证据" in line for line in (goal.log or []))
    texts = _notices(app, gid)
    assert any("【假设证据】假设 H1 证据更新" in t and "需补证据" in t and "start_experiment" in t
               for t in texts)
    # 重复评估同一实验：不重复追加通知
    before = len(texts)
    _eval_exp(app, gid, exp_id)
    assert len(_notices(app, gid)) == before


def test_evidence_two_tests_then_control_flips_to_supported(app, client, h_admin1, monkeypatch):
    _pid, gid, uid = _goal(app, client, h_admin1, "补证据")
    pred = _pred(_m0(app, gid))
    db, user = _sess(app, uid)
    hyp = _add_hyp(db, user, gid, "更强数据增强能把准确率提到 95% 以上", predicted=pred)
    db.close()
    # 两条同假设验证实验先后完成，都满足预测
    _dispatch_with_hyp(app, gid, uid, hyp["code"], title="增强A", monkeypatch=monkeypatch)
    _finish_serial(app, gid, 1, metrics=[0.97, 0.96, 10.0])
    _dispatch_with_hyp(app, gid, uid, hyp["code"], title="增强B", monkeypatch=monkeypatch)
    _finish_serial(app, gid, 2, metrics=[0.97, 0.96, 10.0])
    with app.state.session_factory() as db:
        ev = hypothesis_eval.hypothesis_evidence_summary(db, db.get(Hypothesis, hyp["id"]))
        assert ev["repeats"] == 2 and ev["met_count"] == 2 and not ev["has_control"]
        assert ev["recommended"] == "needs_more_data"
    # 证据仍不足：协调者 conclude supported 被拒绝并提示补对照
    db, user = _sess(app, uid)
    ok, msg, _ = execute(db, user, gid, "conclude_hypothesis", {
        "purpose": "p", "hypothesis_id": hyp["id"], "status": "supported", "conclusion": "两次都满足",
    })
    assert not ok and "证据不足" in msg and "control" in msg, msg
    db.close()
    # 补一条 control 对照（实测较低），完成后证据充分 → supported
    control_id = _seed_exp(app, gid, serial=3, metrics=[0.90, 0.89, 10.0], relation="control",
                           hyp_id=hyp["id"], state="running")
    _finish_serial(app, gid, 3, metrics=[0.90, 0.89, 10.0])
    with app.state.session_factory() as db:
        hrow = db.get(Hypothesis, hyp["id"])
        ev = hypothesis_eval.hypothesis_evidence_summary(db, hrow)
        assert ev == {"repeats": 2, "has_control": True, "met_count": 2, "not_met_count": 0,
                      "recommended": "supported"}
        links = db.scalars(
            select(HypothesisExperiment).where(HypothesisExperiment.hypothesis_id == hyp["id"])
            .order_by(HypothesisExperiment.id)
        ).all()
        control_link = links[2]
        assert control_link.experiment_id == control_id
        # control 实验本身不判（verdict 为空），只记录对照实测值
        assert control_link.verdict is None and "对照实验" in control_link.verdict_note
        assert control_link.verdict_metrics["actual"] == 0.90
        # 先前 tests 关联的 evidence 说明刷新为「有对照」，control_actual / delta 写入
        test_link = links[0]
        assert "对照 EXP-3 0.9" in test_link.verdict_note
        assert "证据：2 个验证实验，有对照" in test_link.verdict_note
        assert test_link.verdict_metrics["control_actual"] == 0.9
        assert test_link.verdict_metrics["delta"] == round(0.97 - 0.9, 6)
    texts = _notices(app, gid)
    assert "【假设证据】假设 H1 证据充分" in texts[0] and "supported" in texts[0]
    # 证据充分后协调者 conclude supported 成功
    db, user = _sess(app, uid)
    ok, msg, data = execute(db, user, gid, "conclude_hypothesis", {
        "purpose": "p", "hypothesis_id": hyp["id"], "status": "supported", "conclusion": "两次都满足且优于对照",
    })
    assert ok, msg
    res = json.loads(data)
    assert res["warning"] == "" and res["status"] == "supported"
    assert res["hypothesis"]["evidence"]["recommended"] == "supported"
    db.close()


def test_not_met_verdict_and_failed_experiment_inconclusive(app, client, h_admin1, monkeypatch):
    _pid, gid, uid = _goal(app, client, h_admin1, "不满足与失败")
    pred = _pred(_m0(app, gid))
    db, user = _sess(app, uid)
    hyp = _add_hyp(db, user, gid, "调大批量能把准确率提到 95% 以上", predicted=pred)
    db.close()
    _dispatch_with_hyp(app, gid, uid, hyp["code"], title="大批量", monkeypatch=monkeypatch)
    _finish_serial(app, gid, 1, metrics=[0.92, 0.90, 10.0])
    _dispatch_with_hyp(app, gid, uid, hyp["code"], title="失败的实验", monkeypatch=monkeypatch)
    _finish_serial(app, gid, 2, metrics=None, note="远端训练失败，退出码 1")
    with app.state.session_factory() as db:
        e1 = db.scalar(select(Experiment).where(Experiment.goal_id == gid, Experiment.serial == 1))
        e2 = db.scalar(select(Experiment).where(Experiment.goal_id == gid, Experiment.serial == 2))
        link1 = db.scalar(select(HypothesisExperiment).where(HypothesisExperiment.experiment_id == e1.id))
        link2 = db.scalar(select(HypothesisExperiment).where(HypothesisExperiment.experiment_id == e2.id))
        assert link1.verdict == "predicted_not_met" and "不满足" in link1.verdict_note
        assert "实测 0.92 (EXP-1)" in link1.verdict_note
        assert link2.verdict == "inconclusive" and "实验失败，无有效指标" in link2.verdict_note
        assert link2.verdict_metrics["actual"] is None
        ev = hypothesis_eval.hypothesis_evidence_summary(db, db.get(Hypothesis, hyp["id"]))
        # 2 个已完成验证实验、无对照 → 仍 needs_more_data；not_met 计数正确
        assert ev["repeats"] == 2 and ev["not_met_count"] == 1 and ev["met_count"] == 0
        assert ev["recommended"] == "needs_more_data"
        logs = db.get(Goal, gid).log or []
        assert any("假设 H1 判定" in line and "不满足" in line for line in logs)
        assert any("实验失败，无有效指标" in line for line in logs)


def test_repeat_group_leader_gets_verdict(app, client, h_admin1, monkeypatch):
    """重复组结算（settle_repeat_group）后组长实验补上 verdict。"""
    configure_agent(client, h_admin1)
    p = create_project(client, h_admin1, name="重复判定")
    g = create_goal(client, h_admin1, p["id"], name="重复判定目标", target=[99.9, None, None],
                    concurrency=1, repeats=2)
    gid = g["id"]
    with app.state.session_factory() as db:
        uid = db.get(User, _me(client, h_admin1)["id"]).id
    pred = _pred(_m0(app, gid))
    db, user = _sess(app, uid)
    hyp = _add_hyp(db, user, gid, "重复实验组能把准确率提到 95% 以上", predicted=pred)
    db.close()
    _dispatch_with_hyp(app, gid, uid, hyp["code"], title="重复组长", monkeypatch=monkeypatch)
    # 同组第二个成员（模拟已派满）：直接造一条 completed 的同组实验
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        leader = db.scalar(select(Experiment).where(Experiment.goal_id == gid, Experiment.serial == 1))
        assert leader.group_serial == 1 and leader.repeat_index == 0
        db.add(Experiment(
            firm_id=goal.firm_id, goal_id=gid, serial=2, kind=leader.kind, parent=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="", state="completed", t=30, length=30,
            metrics=[0.96, 0.95, 10.0], result="待汇总", group_serial=1, repeat_index=1,
        ))
        goal.serial = max(goal.serial or 0, 2)
        db.commit()
    _finish_serial(app, gid, 1, metrics=[0.97, 0.96, 10.0])
    with app.state.session_factory() as db:
        leader = db.scalar(select(Experiment).where(Experiment.goal_id == gid, Experiment.serial == 1))
        link = db.scalar(select(HypothesisExperiment).where(HypothesisExperiment.experiment_id == leader.id))
        assert link.verdict == "predicted_met" and "实测 0.97" in link.verdict_note
        # 重复组已按中位数结算
        goal = db.get(Goal, gid)
        assert any("重复组 #1 判定" in line for line in (goal.log or []))


# ---------- 3. link_experiment 补算 verdict ----------
def test_link_completed_experiment_backfills_verdict(app, client, h_admin1):
    _pid, gid, uid = _goal(app, client, h_admin1, "手工关联补算")
    pred = _pred(_m0(app, gid))
    db, user = _sess(app, uid)
    hyp = _add_hyp(db, user, gid, "余弦退火能把准确率提到 95% 以上", predicted=pred)
    db.close()
    exp_id = _seed_exp(app, gid, serial=1, metrics=[0.97, 0.96, 10.0])
    db, user = _sess(app, uid)
    ok, msg, data = execute(db, user, gid, "link_experiment", {
        "purpose": "p", "hypothesis_id": hyp["id"], "serial": 1,
    })
    db.close()
    assert ok, msg
    res = json.loads(data)
    assert res["verdict"] == "predicted_met" and "实测 0.97" in res["verdict_note"]
    assert res["hypothesis"]["experiments"][0]["verdict"] == "predicted_met"
    with app.state.session_factory() as db2:
        exp = db2.get(Experiment, exp_id)
        # 手工关联也写实验列与快照
        assert exp.hypothesis_id == hyp["id"]
        assert exp.hypothesis_snapshot["predicted"] == pred
        link = db2.scalar(select(HypothesisExperiment).where(HypothesisExperiment.experiment_id == exp_id))
        assert link.verdict == "predicted_met" and link.verdict_at is not None


# ---------- 4. 人工裁断 REST 带 evidence_warning ----------
def test_rest_user_conclude_allows_with_evidence_warning(app, client, h_admin1):
    _pid, gid, uid = _goal(app, client, h_admin1, "人工裁断")
    pred = _pred(_m0(app, gid))
    db, user = _sess(app, uid)
    hyp = _add_hyp(db, user, gid, "人工决定的假设", predicted=pred)
    db.close()
    url = f"/api/v1/goals/{gid}/hypotheses/{hyp['id']}/conclude"
    r = client.post(url, headers=h_admin1, json={"status": "supported", "conclusion": "人工复核后确认"})
    assert r.status_code == 200, r.text
    dto = r.json()
    assert dto["status"] == "supported" and dto["concluded_by"] == f"user:{uid}"
    # 证据不足仍允许人工裁断，但带 evidence_warning 提示；evidence 汇总仍是 needs_more_data
    assert dto["evidence_warning"] and "证据不足" in dto["evidence_warning"]
    assert dto["evidence"]["recommended"] == "needs_more_data"
    # 证据充分时无警告（另一条假设：2 个验证实验 + 1 个对照，全部满足）
    db, user = _sess(app, uid)
    hyp2 = _add_hyp(db, user, gid, "证据充分的假设", predicted=pred)
    db.close()
    for serial, rel, metrics in (
        (11, "tests", [0.97, 0.96, 10.0]),
        (12, "tests", [0.97, 0.96, 10.0]),
        (13, "control", [0.90, 0.89, 10.0]),
    ):
        _eval_exp(app, gid, _seed_exp(app, gid, serial=serial, metrics=metrics, relation=rel, hyp_id=hyp2["id"]))
    url2 = f"/api/v1/goals/{gid}/hypotheses/{hyp2['id']}/conclude"
    r2 = client.post(url2, headers=h_admin1, json={"status": "supported", "conclusion": "复验通过"})
    assert r2.status_code == 200, r2.text
    dto2 = r2.json()
    assert dto2["evidence_warning"] == ""
    assert dto2["evidence"]["recommended"] == "supported"
    assert [e["verdict"] for e in dto2["experiments"]] == ["predicted_met", "predicted_met", None]


# ---------- 5. REST GET /hypotheses DTO ----------
def test_rest_hypotheses_dto_includes_verdict_and_evidence(app, client, h_admin1):
    _pid, gid, uid = _goal(app, client, h_admin1, "接口 DTO")
    pred = _pred(_m0(app, gid))
    db, user = _sess(app, uid)
    hyp = _add_hyp(db, user, gid, "DTO 假设", predicted=pred)
    db.close()
    _seed_exp(app, gid, serial=1, metrics=[0.97, 0.96, 10.0])
    db, user = _sess(app, uid)
    ok, msg, _ = execute(db, user, gid, "link_experiment", {
        "purpose": "p", "hypothesis_id": hyp["id"], "serial": 1,
    })
    db.close()
    assert ok, msg
    r = client.get(f"/api/v1/goals/{gid}/hypotheses", headers=h_admin1)
    assert r.status_code == 200, r.text
    item = r.json()["hypotheses"][0]
    assert item["evidence"] == {"repeats": 1, "has_control": False, "met_count": 1,
                                "not_met_count": 0, "recommended": "needs_more_data"}
    row = item["experiments"][0]
    assert row["verdict"] == "predicted_met" and "实测 0.97" in row["verdict_note"]
    assert row["verdict_metrics"]["actual"] == 0.97
    assert row["verdict_metrics"]["verdict"] == "predicted_met"


# ---------- 6. 账本文本 ----------
def test_compact_ledger_text_marks_need_more_data_and_verdict(app, client, h_admin1):
    _pid, gid, uid = _goal(app, client, h_admin1, "账本文本")
    pred = _pred(_m0(app, gid))
    db, user = _sess(app, uid)
    h1 = _add_hyp(db, user, gid, "证据不足的假设", predicted=pred)
    h2 = _add_hyp(db, user, gid, "证据充分的假设", predicted=pred)
    db.close()
    # h1：1 个验证实验 + 无对照；h2：2 个验证实验（均不满足）+ 1 个对照
    for serial, hid, rel, metrics in (
        (1, h1["id"], "tests", [0.97, 0.96, 10.0]),
        (2, h2["id"], "tests", [0.92, 0.90, 10.0]),
        (3, h2["id"], "tests", [0.93, 0.91, 10.0]),
        (4, h2["id"], "control", [0.90, 0.89, 10.0]),
    ):
        _eval_exp(app, gid, _seed_exp(app, gid, serial=serial, metrics=metrics, relation=rel, hyp_id=hid))
    with app.state.session_factory() as db2:
        goal = db2.get(Goal, gid)
        text = compact_hypotheses_text(db2, goal)
        assert len(text) <= 1500
        h1_line = next(line for line in text.splitlines() if line.startswith("- H1 "))
        assert "H1 [open] 证据不足的假设" in h1_line and "#1 tests[满足]" in h1_line
        assert "(需补证据)" in h1_line and "证据：1 验证实验/无对照" in h1_line
        h2_line = next(line for line in text.splitlines() if line.startswith("- H2 "))
        assert "#2 tests[不满足]" in h2_line and "#3 tests[不满足]" in h2_line
        assert "证据充分，自动推荐 refuted" in h2_line and "(需补证据)" not in h2_line
        ctx, _scope = coord_svc._build_context(db2, goal, goal.project.owner_id, settings=app.state.settings)
        assert ctx["hypotheses_overview"] == text and "(需补证据)" in ctx["hypotheses_overview"]


# ---------- 7. 负结果闭环 ----------
def test_refuted_hypothesis_in_history_summary_input_and_text(app, client, h_admin1):
    _pid, gid, uid = _goal(app, client, h_admin1, "负结果历史")
    from app.db.base import utcnow

    db, user = _sess(app, uid)
    h_ref = _add_hyp(db, user, gid, "去掉 Dropout 能提升召回率", predicted=_pred(_m0(app, gid)))
    h_ok = _add_hyp(db, user, gid, "更深的网络能提升召回率")
    for hid, status, conclusion in ((h_ref["id"], "refuted", "召回率下降 3 个点"),
                                    (h_ok["id"], "supported", "提升明显")):
        row = db.get(Hypothesis, hid)
        row.status = status
        row.conclusion = conclusion
        row.concluded_at = utcnow()
    db.commit()
    db.close()
    _seed_exp(app, gid, serial=1, metrics=[0.92, 0.90, 10.0])
    with app.state.session_factory() as db2:
        goal = db2.get(Goal, gid)
        data = history_summary.collect_history(db2, goal)
        assert data["refuted_hypotheses"] == [
            {"code": "H1", "statement": "去掉 Dropout 能提升召回率", "conclusion": "召回率下降 3 个点",
             "hypothesis_id": h_ref["id"]},
        ]
        payload = history_summary.history_summary_payload(db2, goal, allow_model=False)
        assert payload["已证伪假设"] == [
            {"code": "H1", "statement": "去掉 Dropout 能提升召回率", "conclusion": "召回率下降 3 个点"},
        ]
        assert "## 已证伪假设" in payload["总结"]
        assert "H1 去掉 Dropout 能提升召回率（召回率下降 3 个点）" in payload["总结"]
        assert "H2 更深的网络" not in payload["总结"]  # 非 refuted 不进证伪清单
        # 超过 10 条只取 10 条
        for i in range(11):
            db2.add(Hypothesis(
                firm_id=goal.firm_id, goal_id=gid, code=f"R{i + 1}", statement=f"证伪 {i}",
                rationale="r", status="refuted", conclusion="无效", concluded_at=utcnow(),
            ))
        db2.commit()
        assert len(hypothesis_eval.refuted_hypotheses(db2, goal)) == 10
        # 证伪清单变化使历史总结指纹失效（缓存重算）
        data2 = history_summary.collect_history(db2, goal)
        assert data2["fingerprint"] != data["fingerprint"]


def test_write_plan_warns_similar_to_refuted(app, client, h_admin1):
    _pid, gid, uid = _goal(app, client, h_admin1, "计划去重")
    db, user = _sess(app, uid)
    hyp = _add_hyp(db, user, gid, "去掉 Dropout 能提升验证集准确率")
    row = db.get(Hypothesis, hyp["id"])
    row.status = "refuted"
    row.conclusion = "准确率下降"
    db.commit()
    db.close()
    db, user = _sess(app, uid)
    ok, msg, data = execute(db, user, gid, "write_plan", {
        "purpose": "写计划", "summary": "继续优化",
        "ideas": [
            {"title": "去掉 Dropout", "change": "关闭 Dropout 层，去掉 Dropout 能提升验证集准确率"},
            {"title": "学习率预热", "change": "前 500 步线性预热到 1e-3"},
        ],
    })
    assert ok and "与已证伪假设相似" in msg, msg
    res = json.loads(data)
    assert len(res["warnings"]) == 1
    assert "H1" in res["warnings"][0] and "去掉 Dropout" in res["warnings"][0]
    assert "准确率下降" in res["warnings"][0]
    # 计划本身不改写，warnings 随 plan 保留；read_plan 可见
    plan = json.loads(execute(db, user, gid, "read_plan", {"purpose": "读计划"})[2])
    assert [i["title"] for i in plan["ideas"]] == ["去掉 Dropout", "学习率预热"]
    assert plan["warnings"] == res["warnings"]
    # 与已证伪假设不相似的 idea 不报警
    ok, msg2, data2 = execute(db, user, gid, "write_plan", {
        "purpose": "写计划", "summary": "换方向",
        "ideas": [{"title": "Mixup 增强", "change": "加入 Mixup 数据混合与标签平滑"}],
    })
    assert ok and json.loads(data2)["warnings"] == [], msg2
    assert "注意" not in msg2
    db.close()


# ---------- 8. 旧库补列 ----------
def test_add_missing_columns_adds_hypothesis_eval_columns(tmp_path):
    from sqlalchemy import create_engine, inspect, text

    from app.db.session import _add_missing_columns

    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}", future=True)
    with engine.begin() as conn:
        # 模拟一期旧库：experiments 无 hypothesis_id / hypothesis_snapshot，hypothesis_experiments 无 verdict 列
        conn.execute(text("CREATE TABLE experiments (id INTEGER PRIMARY KEY, goal_id INTEGER)"))
        conn.execute(text("CREATE TABLE hypothesis_experiments (id INTEGER PRIMARY KEY, hypothesis_id INTEGER)"))
    _add_missing_columns(engine)
    insp = inspect(engine)
    exp_cols = {c["name"] for c in insp.get_columns("experiments")}
    link_cols = {c["name"] for c in insp.get_columns("hypothesis_experiments")}
    assert {"hypothesis_id", "hypothesis_snapshot"} <= exp_cols
    assert {"verdict", "verdict_note", "verdict_at", "verdict_metrics"} <= link_cols
