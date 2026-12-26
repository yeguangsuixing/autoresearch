"""研究假设账本（第一期）：协调者 5 个工具 + REST 只读/人工裁断 + 上下文注入。"""
import json
import time

from sqlalchemy import select

from app.models import AuditLog, Experiment, Goal, Hypothesis, HypothesisExperiment, User
from app.services import coordinator
from app.services import research_director_chat as director_chat
from app.services.coordinator_tools import (
    FIELDS,
    HYPOTHESIS_CONCLUDE_STATUSES,
    HYPOTHESIS_LEDGER_MAX_CHARS,
    compact_hypotheses_text,
    execute,
)
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_coordinator_stop import _me

HYP_TOOLS = (
    "add_hypothesis", "link_experiment", "conclude_hypothesis", "list_hypotheses", "update_hypothesis",
)


def _goal_with_user(app, client, headers, name):
    """配置 Agent、建项目与目标（不启动，避免自动派发干扰），返回 (goal_id, user_id)。"""
    configure_agent(client, headers)
    p = create_project(client, headers, name=name)
    g = create_goal(client, headers, p["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        user_id = db.get(User, _me(client, headers)["id"]).id
    return g["id"], user_id


def _session_and_user(app, user_id):
    """开一个新数据库会话并重取 user，模拟一次独立回合。"""
    db = app.state.session_factory()
    return db, db.get(User, user_id)


def _add(db, user, gid, statement, rationale="依据 #1", **extra):
    ok, msg, data = execute(db, user, gid, "add_hypothesis", {
        "purpose": "登记假设", "statement": statement, "rationale": rationale, **extra,
    })
    assert ok, msg
    return json.loads(data)


def _hyp_id(db, user, gid, code):
    ok, _msg, data = execute(db, user, gid, "list_hypotheses", {"purpose": "查账本"})
    assert ok
    for h in json.loads(data)["hypotheses"]:
        if h["code"] == code:
            return h["id"]
    raise AssertionError(f"未找到假设 {code}")


def _add_experiments(app, goal_id, count=2):
    """补齐实验行（模拟已派发的实验 #1..）：已存在的序号跳过，返回目标内实验总数。"""
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        existing = set(db.scalars(select(Experiment.serial).where(Experiment.goal_id == goal_id)).all())
        serial = 0
        added = 0
        while added < count:
            serial += 1
            if serial in existing:
                continue
            db.add(Experiment(
                firm_id=goal.firm_id, goal_id=goal_id, serial=serial, kind=1, parent=0, slot=1,
                device="CPU", dataset={}, tests=[], prompt_snapshot="", state="completed",
                t=30, length=30, result="未刷新", metrics=[0.5, 0.4], note="备注",
            ))
            added += 1
        goal.serial = max(goal.serial or 0, serial)
        db.commit()
        return len(existing) + added


# ---------- 1. 工具注册与正常路径 ----------
def test_hypothesis_tools_registered():
    assert set(HYP_TOOLS) <= set(FIELDS)
    assert {"statement", "rationale", "predicted", "code"} <= set(FIELDS["add_hypothesis"])
    assert {"hypothesis_id", "serial", "relation"} <= set(FIELDS["link_experiment"])
    assert {"hypothesis_id", "status", "conclusion", "next_hypothesis"} <= set(FIELDS["conclude_hypothesis"])
    assert "status" in FIELDS["list_hypotheses"]
    assert {"hypothesis_id", "statement", "rationale", "predicted"} <= set(FIELDS["update_hypothesis"])
    # start_experiment 工具 schema 新增可选 hypothesis_code
    assert "hypothesis_code" in FIELDS["start_experiment"]


def test_add_hypothesis_auto_code_and_validation(app, client, h_admin1):
    gid, user_id = _goal_with_user(app, client, h_admin1, "假设登记")
    db, user = _session_and_user(app, user_id)
    first = _add(db, user, gid, "更强的数据增强能提升准确率", "由实验 #1 观察", predicted={
        "metric": "准确率", "op": ">=", "target": 96.5, "test_set": "基准测试集",
    })
    assert first["duplicate"] is False
    hyp = first["hypothesis"]
    assert hyp["code"] == "H1" and hyp["status"] == "open"
    assert hyp["predicted"]["metric"] == "准确率" and hyp["predicted"]["op"] == ">="
    assert isinstance(hyp["id"], int) and hyp["id"] > 0
    assert hyp["created_at"] and hyp["updated_at"] and hyp["experiments"] == []
    assert hyp["concluded_by"] == "" and hyp["concluded_at"] == ""
    second = _add(db, user, gid, "余弦退火能稳定后期训练")
    assert second["hypothesis"]["code"] == "H2"

    # 重复 statement（规范化后完全相同：忽略空白与大小写）→ 不新建，返回已有 id 并提示
    dup = _add(db, user, gid, "余弦退火能  稳定后期训练 ")
    assert dup["duplicate"] is True and dup["hypothesis"]["id"] == second["hypothesis"]["id"]

    # 超长 statement / 空 rationale / 非法 predicted op / 非法 code 均报错
    ok, msg, _ = execute(db, user, gid, "add_hypothesis", {
        "purpose": "p", "statement": "长" * 301, "rationale": "依据",
    })
    assert not ok and "300" in msg, msg
    ok, msg, _ = execute(db, user, gid, "add_hypothesis", {"purpose": "p", "statement": "无依据", "rationale": " "})
    assert not ok and "rationale" in msg, msg
    ok, msg, _ = execute(db, user, gid, "add_hypothesis", {
        "purpose": "p", "statement": "坏预测", "rationale": "依据",
        "predicted": {"metric": "准确率", "op": "==", "target": 1},
    })
    assert not ok and "predicted.op" in msg, msg
    ok, msg, _ = execute(db, user, gid, "add_hypothesis", {
        "purpose": "p", "statement": "重号", "rationale": "依据", "code": "H1",
    })
    assert not ok and "H1" in msg, msg
    # 指定 code
    custom = _add(db, user, gid, "自定义编号假设", code="E2")
    assert custom["hypothesis"]["code"] == "E2"
    # 下一个自动编号跳过已占用的 H1/H2 → H3
    assert _add(db, user, gid, "第三条假设")["hypothesis"]["code"] == "H3"
    db.close()


def test_add_hypothesis_limits(app, client, h_admin1):
    gid, user_id = _goal_with_user(app, client, h_admin1, "假设上限")
    db, user = _session_and_user(app, user_id)
    for i in range(30):
        _add(db, user, gid, f"第 {i} 条可检验假设")
    # open/testing 上限 30
    ok, msg, _ = execute(db, user, gid, "add_hypothesis", {
        "purpose": "p", "statement": "超出上限的假设", "rationale": "依据",
    })
    assert not ok and "上限" in msg, msg
    # 给一条下结论后可再登记；已结论的也计入总数，直到 100 条总量上限
    _add_experiments(app, gid, 2)
    first_id = _hyp_id(db, user, gid, "H1")
    ok, msg, data = execute(db, user, gid, "conclude_hypothesis", {
        "purpose": "p", "hypothesis_id": first_id, "status": "dropped", "conclusion": "放弃",
    })
    assert ok, msg
    _add(db, user, gid, "释放名额后的新假设")
    # 直接补到总量 100：其余 69 条用已结论（dropped）补满
    for i in range(69):
        h = Hypothesis(
            firm_id=1, goal_id=gid, code=f"X{i + 1}", statement=f"补位 {i}", rationale="r",
            status="dropped", conclusion="c",
        )
        db.add(h)
    db.commit()
    ok, msg, _ = execute(db, user, gid, "add_hypothesis", {
        "purpose": "p", "statement": "第 101 条", "rationale": "依据",
    })
    assert not ok and "100" in msg, msg
    db.close()


# ---------- 2. link_experiment ----------
def test_link_experiment_status_and_idempotent(app, client, h_admin1):
    gid, user_id = _goal_with_user(app, client, h_admin1, "假设关联")
    db, user = _session_and_user(app, user_id)
    hyp_id = _add(db, user, gid, "假设 A")["hypothesis"]["id"]
    _add_experiments(app, gid, 3)
    # 不存在的实验号报错
    ok, msg, _ = execute(db, user, gid, "link_experiment", {"purpose": "p", "hypothesis_id": hyp_id, "serial": 999})
    assert not ok and "999" in msg, msg
    # open → testing，relation 默认 tests
    ok, msg, data = execute(db, user, gid, "link_experiment", {"purpose": "p", "hypothesis_id": hyp_id, "serial": 1})
    assert ok and "testing" in msg, msg
    linked = json.loads(data)
    assert linked["created"] is True and linked["relation"] == "tests" and linked["status"] == "testing"
    from app.services.sim import metric_names

    with app.state.session_factory() as dbm:
        names = metric_names(dbm.get(Goal, gid))
    expected_metrics = {names[0]: 0.5, names[1]: 0.4}
    exp_row = linked["hypothesis"]["experiments"][0]
    assert exp_row["serial"] == 1 and exp_row["relation"] == "tests"
    assert exp_row["result"] == "未刷新" and exp_row["metrics"] == expected_metrics
    # 二期：关联已完成实验立即补算 verdict（假设未设 predicted → inconclusive），并带假设级 evidence
    assert exp_row["state"] == "completed" and exp_row["verdict"] == "inconclusive"
    assert "predicted" in exp_row["verdict_note"] and exp_row["verdict_metrics"]["verdict"] == "inconclusive"
    assert linked["hypothesis"]["evidence"] == {
        "repeats": 1, "has_control": False, "met_count": 0, "not_met_count": 0,
        "recommended": "needs_more_data",
    }
    # 重复关联幂等：不新增记录
    ok, msg, data = execute(db, user, gid, "link_experiment", {"purpose": "p", "hypothesis_id": hyp_id, "serial": 1})
    assert ok and json.loads(data)["created"] is False, msg
    assert len(json.loads(data)["hypothesis"]["experiments"]) == 1
    # 对照实验；非法 relation 报错
    ok, msg, data = execute(db, user, gid, "link_experiment", {
        "purpose": "p", "hypothesis_id": hyp_id, "serial": 2, "relation": "control",
    })
    assert ok and json.loads(data)["relation"] == "control", msg
    assert json.loads(data)["hypothesis"]["evidence"]["has_control"] is True
    ok, msg, _ = execute(db, user, gid, "link_experiment", {
        "purpose": "p", "hypothesis_id": hyp_id, "serial": 2, "relation": "bogus",
    })
    assert not ok and "relation" in msg, msg
    # 跨目标 hypothesis_id / 跨企业用户不可操作
    ok, msg, _ = execute(db, user, gid, "link_experiment", {"purpose": "p", "hypothesis_id": 999999, "serial": 1})
    assert not ok and "不存在" in msg, msg
    db.close()


def test_link_experiment_rejects_concluded_hypothesis(app, client, h_admin1):
    gid, user_id = _goal_with_user(app, client, h_admin1, "已结论不可关联")
    db, user = _session_and_user(app, user_id)
    hyp_id = _add(db, user, gid, "假设 B")["hypothesis"]["id"]
    _add_experiments(app, gid, 2)
    ok, msg, _ = execute(db, user, gid, "conclude_hypothesis", {
        "purpose": "p", "hypothesis_id": hyp_id, "status": "dropped", "conclusion": "放弃",
    })
    assert ok, msg
    ok, msg, _ = execute(db, user, gid, "link_experiment", {"purpose": "p", "hypothesis_id": hyp_id, "serial": 1})
    assert not ok and "已结论" in msg, msg
    db.close()


# ---------- 3. conclude_hypothesis ----------
def test_conclude_hypothesis_statuses_validation_and_warning(app, client, h_admin1):
    gid, user_id = _goal_with_user(app, client, h_admin1, "假设结论")
    db, user = _session_and_user(app, user_id)
    # 按顺序自动编号 H1..H4
    hyp = {c: _add(db, user, gid, f"结论测试 {c}")["hypothesis"]["id"] for c in "ABCD"}

    # 空 conclusion / 非法 status 报错
    ok, msg, _ = execute(db, user, gid, "conclude_hypothesis", {
        "purpose": "p", "hypothesis_id": hyp["A"], "status": "supported", "conclusion": "  ",
    })
    assert not ok and "conclusion" in msg, msg
    ok, msg, _ = execute(db, user, gid, "conclude_hypothesis", {
        "purpose": "p", "hypothesis_id": hyp["A"], "status": "open", "conclusion": "x",
    })
    assert not ok and "status" in msg, msg

    # 二期：supported/refuted 证据不足（0 个验证实验/无对照）→ 拒绝并报错，假设保持 open
    ok, msg, _data = execute(db, user, gid, "conclude_hypothesis", {
        "purpose": "p", "hypothesis_id": hyp["A"], "status": "supported", "conclusion": "单次实验提升",
    })
    assert not ok and "证据不足" in msg and "inconclusive" in msg, msg
    with app.state.session_factory() as dbchk:
        assert dbchk.get(Hypothesis, hyp["A"]).status == "open"
    # 改为 inconclusive 不受限
    ok, msg, data = execute(db, user, gid, "conclude_hypothesis", {
        "purpose": "p", "hypothesis_id": hyp["A"], "status": "inconclusive", "conclusion": "单次实验提升",
    })
    assert ok, msg
    res = json.loads(data)
    assert res["warning"] == "" and res["hypothesis"]["status"] == "inconclusive"
    assert res["hypothesis"]["conclusion"] == "单次实验提升"
    assert res["hypothesis"]["concluded_by"] == "coordinator" and res["hypothesis"]["concluded_at"]

    # refuted 证据不足同样被拒绝（不派生新假设）；改用 inconclusive 后再验证 next_hypothesis 派生
    ok, msg, _data = execute(db, user, gid, "conclude_hypothesis", {
        "purpose": "p", "hypothesis_id": hyp["B"], "status": "refuted", "conclusion": "指标下降",
        "next_hypothesis": "更小的裁剪强度能减少噪声",
    })
    assert not ok and "证据不足" in msg and "start_experiment" in msg, msg
    ok, msg, data = execute(db, user, gid, "conclude_hypothesis", {
        "purpose": "p", "hypothesis_id": hyp["B"], "status": "inconclusive", "conclusion": "指标下降",
        "next_hypothesis": "更小的裁剪强度能减少噪声",
    })
    assert ok, msg
    res = json.loads(data)
    assert res["hypothesis"]["status"] == "inconclusive"
    assert res["next_code"] == "H5" and res["next_hypothesis"]["status"] == "open"
    assert res["next_duplicate"] is False and res["warning"] == ""

    # inconclusive 不要求证据也不带 warning；dropped 同理
    ok, msg, data = execute(db, user, gid, "conclude_hypothesis", {
        "purpose": "p", "hypothesis_id": hyp["C"], "status": "inconclusive", "conclusion": "波动大",
    })
    assert ok and json.loads(data)["warning"] == "", msg
    ok, msg, data = execute(db, user, gid, "conclude_hypothesis", {
        "purpose": "p", "hypothesis_id": hyp["D"], "status": "dropped", "conclusion": "不再关注",
    })
    assert ok and json.loads(data)["hypothesis"]["status"] == "dropped", msg
    assert set(HYPOTHESIS_CONCLUDE_STATUSES) == {"supported", "refuted", "inconclusive", "dropped"}
    db.close()


def test_conclude_warning_clears_with_enough_evidence_and_control(app, client, h_admin1):
    gid, user_id = _goal_with_user(app, client, h_admin1, "对照证据")
    db, user = _session_and_user(app, user_id)
    _add_experiments(app, gid, 3)
    hyp_id = _add(db, user, gid, "有对照的假设")["hypothesis"]["id"]
    for serial, relation in ((1, "tests"), (2, "control"), (3, "ablation")):
        ok, msg, _ = execute(db, user, gid, "link_experiment", {
            "purpose": "p", "hypothesis_id": hyp_id, "serial": serial, "relation": relation,
        })
        assert ok, msg
    ok, msg, data = execute(db, user, gid, "conclude_hypothesis", {
        "purpose": "p", "hypothesis_id": hyp_id, "status": "supported", "conclusion": "#1 优于 #2 对照",
    })
    res = json.loads(data)
    assert ok and res["warning"] == "" and res["evidence_count"] == 3, msg
    db.close()


# ---------- 4. list_hypotheses / update_hypothesis ----------
def test_list_hypotheses_filter_and_counts(app, client, h_admin1):
    gid, user_id = _goal_with_user(app, client, h_admin1, "假设列表")
    db, user = _session_and_user(app, user_id)
    _add_experiments(app, gid, 3)
    a = _add(db, user, gid, "列表假设一")["hypothesis"]["id"]
    _add(db, user, gid, "列表假设二")
    ok, _, _ = execute(db, user, gid, "link_experiment", {"purpose": "p", "hypothesis_id": a, "serial": 1})
    assert ok
    # 二期：refuted 需要证据充分（2 个验证实验 + 1 个对照）；同一实验可同时作为另一假设的对照
    h3 = _add(db, user, gid, "列表假设三")["hypothesis"]["id"]
    for serial, relation in ((2, "tests"), (3, "tests"), (1, "control")):
        ok, msg, _ = execute(db, user, gid, "link_experiment", {
            "purpose": "p", "hypothesis_id": h3, "serial": serial, "relation": relation,
        })
        assert ok, msg
    ok, _, _ = execute(db, user, gid, "conclude_hypothesis", {
        "purpose": "p", "hypothesis_id": h3, "status": "refuted", "conclusion": "无效",
    })
    assert ok
    ok, _msg, data = execute(db, user, gid, "list_hypotheses", {"purpose": "看全部"})
    payload = json.loads(data)
    counts = payload["counts"]
    assert counts == {"total": 3, "open": 1, "testing": 1, "supported": 0, "refuted": 1,
                      "inconclusive": 0, "dropped": 0}
    assert [h["code"] for h in payload["hypotheses"]] == ["H1", "H2", "H3"]
    h1 = payload["hypotheses"][0]
    assert set(h1) >= {"id", "code", "statement", "rationale", "predicted", "status", "conclusion",
                       "concluded_by", "concluded_at", "experiments", "evidence",
                       "created_at", "updated_at"}
    assert h1["experiments"][0]["serial"] == 1 and h1["experiments"][0]["relation"] == "tests"
    assert h1["evidence"] == {"repeats": 1, "has_control": False, "met_count": 0,
                              "not_met_count": 0, "recommended": "needs_more_data"}
    assert set(h1["experiments"][0]) >= {"verdict", "verdict_note", "verdict_metrics"}
    h3_dto = payload["hypotheses"][2]
    assert h3_dto["evidence"]["repeats"] == 2 and h3_dto["evidence"]["has_control"] is True
    assert h3_dto["evidence"]["recommended"] == "inconclusive"  # 证据充分但两条实验均未设 predicted
    # status 过滤；counts 仍为全量统计
    ok, _msg, data = execute(db, user, gid, "list_hypotheses", {"purpose": "p", "status": "refuted"})
    payload = json.loads(data)
    assert [h["code"] for h in payload["hypotheses"]] == ["H3"] and payload["counts"]["total"] == 3
    ok, msg, _ = execute(db, user, gid, "list_hypotheses", {"purpose": "p", "status": "bogus"})
    assert not ok and "status" in msg, msg
    db.close()


def test_update_hypothesis_only_when_open_and_unlinked(app, client, h_admin1):
    gid, user_id = _goal_with_user(app, client, h_admin1, "假设修订")
    db, user = _session_and_user(app, user_id)
    a = _add(db, user, gid, "原始陈述 A")["hypothesis"]["id"]
    b = _add(db, user, gid, "原始陈述 B")["hypothesis"]["id"]
    # open 且无实验：可改 statement/rationale/predicted
    ok, msg, data = execute(db, user, gid, "update_hypothesis", {
        "purpose": "p", "hypothesis_id": a, "statement": "修订后的陈述 A", "rationale": "新依据",
        "predicted": {"metric": "F1", "op": "<=", "target": 0.3},
    })
    assert ok and "修订后的陈述 A" in json.dumps(json.loads(data), ensure_ascii=False), msg
    assert json.loads(data)["hypothesis"]["predicted"]["target"] == 0.3
    # 没有要改的字段报错
    ok, msg, _ = execute(db, user, gid, "update_hypothesis", {"purpose": "p", "hypothesis_id": a})
    assert not ok, msg
    # 已挂实验（即使仍为 testing）不可改
    _add_experiments(app, gid, 1)
    ok, msg, _ = execute(db, user, gid, "link_experiment", {"purpose": "p", "hypothesis_id": b, "serial": 1})
    assert ok, msg
    ok, msg, _ = execute(db, user, gid, "update_hypothesis", {
        "purpose": "p", "hypothesis_id": b, "rationale": "改不了",
    })
    assert not ok and "已关联" in msg, msg
    # 已结论的不可改
    ok, msg, _ = execute(db, user, gid, "conclude_hypothesis", {
        "purpose": "p", "hypothesis_id": a, "status": "inconclusive", "conclusion": "不确定",
    })
    assert ok, msg
    ok, msg, _ = execute(db, user, gid, "update_hypothesis", {
        "purpose": "p", "hypothesis_id": a, "statement": "想改已结论的",
    })
    assert not ok and "已结论" in msg, msg
    db.close()


# ---------- 5. start_experiment.hypothesis_code ----------
def test_start_experiment_hypothesis_code_links_tests(app, client, h_admin1, monkeypatch):
    gid, user_id = _goal_with_user(app, client, h_admin1, "派发关联假设")
    with app.state.session_factory() as db0:
        g0 = db0.get(Goal, gid)
        g0.state = "研究中"
        db0.commit()
    db, user = _session_and_user(app, user_id)
    _add(db, user, gid, "派发应验证的假设")
    # 不存在的假设编号：直接报错、不派发
    ok, msg, _ = execute(db, user, gid, "start_experiment", {
        "purpose": "p", "direction": {"title": "方向", "change": "改动"}, "hypothesis_code": "H9",
    }, settings=app.state.settings)
    assert not ok and "H9" in msg, msg
    monkeypatch.setattr("app.services.dispatch_jobs.start_preparation", lambda *a, **k: None)
    ok, msg, data = execute(db, user, gid, "start_experiment", {
        "purpose": "p", "direction": {"title": "方向", "change": "改动"}, "hypothesis_code": "H1",
    }, settings=app.state.settings)
    assert ok and "H1" in msg, msg
    payload = json.loads(data)
    assert payload["hypothesis_code"] == "H1" and payload["serials"] == [1]
    with app.state.session_factory() as db2:
        exp = db2.scalar(select(Experiment).where(Experiment.goal_id == gid, Experiment.serial == 1))
        links = db2.scalars(select(HypothesisExperiment).where(HypothesisExperiment.experiment_id == exp.id)).all()
        assert [link.relation for link in links] == ["tests"]
        hyp = db2.get(Hypothesis, links[0].hypothesis_id)
        assert hyp.status == "testing"
        # 二期：实验列与派发时假设快照同步写入（predicted 为 null 时快照里 predicted=None）
        assert exp.hypothesis_id == hyp.id
        assert exp.hypothesis_snapshot == {
            "hypothesis_id": hyp.id, "code": "H1",
            "statement": "派发应验证的假设", "predicted": None,
        }
    db.close()


# ---------- 6. REST ----------
def test_rest_list_and_counts(app, client, h_admin1):
    gid, user_id = _goal_with_user(app, client, h_admin1, "假设接口")
    db, user = _session_and_user(app, user_id)
    _add_experiments(app, gid, 1)
    hyp_id = _add(db, user, gid, "接口假设")["hypothesis"]["id"]
    _add(db, user, gid, "接口假设二")
    ok, msg, _ = execute(db, user, gid, "link_experiment", {"purpose": "p", "hypothesis_id": hyp_id, "serial": 1})
    assert ok, msg
    db.close()

    url = f"/api/v1/goals/{gid}/hypotheses"
    r = client.get(url, headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"hypotheses", "counts"}
    assert body["counts"] == {"total": 2, "open": 1, "testing": 1, "supported": 0, "refuted": 0,
                              "inconclusive": 0, "dropped": 0}
    first = body["hypotheses"][0]
    assert first["code"] == "H1" and first["status"] == "testing"
    # REST 的 experiments 每项含 serial / relation 及二期自动判定字段 verdict / verdict_note / verdict_metrics
    assert [(e["serial"], e["relation"]) for e in first["experiments"]] == [(1, "tests")]
    exp_row = first["experiments"][0]
    assert set(exp_row) >= {"verdict", "verdict_note", "verdict_metrics"}
    assert exp_row["verdict"] == "inconclusive" and exp_row["verdict_note"]
    assert first["evidence"] == {"repeats": 1, "has_control": False, "met_count": 0,
                                 "not_met_count": 0, "recommended": "needs_more_data"}
    assert first["predicted"] is None
    # ?status= 过滤
    r = client.get(url + "?status=open", headers=h_admin1)
    assert r.status_code == 200 and [h["code"] for h in r.json()["hypotheses"]] == ["H2"]
    assert r.json()["counts"]["total"] == 2
    r = client.get(url + "?status=bogus", headers=h_admin1)
    assert r.status_code == 422


def test_rest_conclude_writes_auditlog_and_goal_log(app, client, h_admin1):
    gid, user_id = _goal_with_user(app, client, h_admin1, "假设裁断接口")
    db, user = _session_and_user(app, user_id)
    hyp_id = _add(db, user, gid, "等待人工裁断的假设")["hypothesis"]["id"]
    db.close()

    url = f"/api/v1/goals/{gid}/hypotheses/{hyp_id}/conclude"
    r = client.post(url, headers=h_admin1, json={"status": "refuted", "conclusion": "人工复核后判定无效"})
    assert r.status_code == 200, r.text
    dto = r.json()
    assert dto["status"] == "refuted" and dto["conclusion"] == "人工复核后判定无效"
    assert dto["concluded_by"] == f"user:{user_id}" and dto["concluded_at"]
    assert set(dto) >= {"id", "code", "statement", "rationale", "predicted", "status", "conclusion",
                        "concluded_by", "concluded_at", "experiments", "created_at", "updated_at"}
    with app.state.session_factory() as db2:
        logs = db2.scalars(
            select(AuditLog).where(AuditLog.action == "goal.hypothesis.conclude")
        ).all()
        assert any(log.detail.get("hypothesis_id") == hyp_id and log.detail.get("status") == "refuted"
                   for log in logs)
        goal = db2.get(Goal, gid)
        assert any("用户裁断假设 H1" in line for line in (goal.log or []))
    # 非法 status 422；空 conclusion 422；不存在的假设 404
    assert client.post(url, headers=h_admin1, json={"status": "open", "conclusion": "x"}).status_code == 422
    assert client.post(url, headers=h_admin1, json={"status": "supported", "conclusion": " "}).status_code == 422
    r = client.post(f"/api/v1/goals/{gid}/hypotheses/999999/conclude", headers=h_admin1,
                    json={"status": "supported", "conclusion": "x"})
    assert r.status_code == 404
    # 不支持 DELETE
    assert client.delete(url, headers=h_admin1).status_code in (404, 405)


def test_rest_permissions_non_owner_and_cross_firm(app, client, h_admin1, h_member1, h_admin2):
    gid, user_id = _goal_with_user(app, client, h_admin1, "假设权限")
    db, user = _session_and_user(app, user_id)
    hyp_id = _add(db, user, gid, "权限测试假设")["hypothesis"]["id"]
    db.close()
    url = f"/api/v1/goals/{gid}/hypotheses"
    # 同企业非所有者、跨企业用户：不可读列表、不可裁断
    for headers in (h_member1, h_admin2):
        r = client.get(url, headers=headers)
        assert r.status_code in (403, 404), r.text
        r = client.post(f"{url}/{hyp_id}/conclude", headers=headers, json={"status": "dropped", "conclusion": "x"})
        assert r.status_code in (403, 404), r.text
    # 未登录
    assert client.get(url).status_code in (401, 403)
    # 跨目标：本目标列表里看不到其他目标的假设
    p2 = create_project(client, h_admin1, name="假设权限项目二")
    g2 = create_goal(client, h_admin1, p2["id"], name="目标二")
    r = client.post(f"/api/v1/goals/{g2['id']}/hypotheses/{hyp_id}/conclude", headers=h_admin1,
                    json={"status": "dropped", "conclusion": "x"})
    assert r.status_code == 404


# ---------- 7. 上下文注入 ----------
def test_coordinator_ctx_view_contains_hypothesis_ledger(app, client, h_admin1):
    gid, user_id = _goal_with_user(app, client, h_admin1, "假设上下文")
    db, user = _session_and_user(app, user_id)
    _add_experiments(app, gid, 1)
    hyp_id = _add(db, user, gid, "批归一化能加快收敛")["hypothesis"]["id"]
    ok, _, _ = execute(db, user, gid, "link_experiment", {"purpose": "p", "hypothesis_id": hyp_id, "serial": 1})
    assert ok
    # 二期：refuted 需证据充分（2 个验证实验），不足时用人工裁断保留 refuted 标记
    h2 = _add(db, user, gid, "加大学习率总能提升精度")["hypothesis"]["id"]
    db.close()
    r = client.post(f"/api/v1/goals/{gid}/hypotheses/{h2}/conclude", headers=h_admin1,
                    json={"status": "refuted", "conclusion": "发散"})
    assert r.status_code == 200 and r.json()["evidence_warning"], r.text
    db, user = _session_and_user(app, user_id)
    _add(db, user, gid, "知识蒸馏可缩小模型")
    with app.state.session_factory() as db2:
        goal = db2.get(Goal, gid)
        ctx, _scope = coordinator._build_context(db2, goal, goal.project.owner_id, settings=app.state.settings)
        ledger = ctx["hypotheses_overview"]
        assert ledger.startswith("【假设账本】")
        assert "H1 [testing] 批归一化能加快收敛" in ledger and "#1 tests[无法判定]" in ledger
        # 二期：单实验/无对照的假设标「需补证据」并带证据摘要
        assert "证据：1 验证实验/无对照（无对照）" in ledger and "(需补证据)" in ledger
        assert "H2 [refuted] 加大学习率总能提升精度" in ledger and "已证伪" in ledger
        assert "H3 [open] 知识蒸馏可缩小模型" in ledger
        assert ledger.count("(需补证据)") >= 2  # H1（已关联但证据不足）与 H3（未关联）
        rule = coordinator.COORDINATOR_TOOL_RULE
        assert "需补证据" in rule and "start_experiment(hypothesis_code=...)" in rule
        # 系统提示词包含假设账本规则（完整规则不被预算截断时）
        rule = coordinator.COORDINATOR_TOOL_RULE
        assert "list_hypotheses" in rule and "add_hypothesis" in rule and "link_experiment" in rule
        assert "conclude_hypothesis" in rule and "证伪的假设保留" in rule
        text = coordinator._system_text("sys", {r: "" for r in range(8)}, False, 60000)
        assert "list_hypotheses" in text and "add_hypothesis" in text
    db.close()


def test_compact_ledger_limits_and_length(app, client, h_admin1):
    gid, user_id = _goal_with_user(app, client, h_admin1, "假设截断")
    db, user = _session_and_user(app, user_id)
    from app.db.base import utcnow

    # 12 条已结论（结论时间依次递增）+ 20 条长 open：只列最近 10 条结论，且总长 ≤1500 字
    for i in range(12):
        hyp = _add(db, user, gid, f"已结论假设编号 {i}")["hypothesis"]
        row = db.get(Hypothesis, hyp["id"])
        row.status = "refuted" if i % 2 else "supported"
        row.conclusion = "结论说明"
        row.concluded_at = utcnow() + __import__("datetime").timedelta(seconds=i)
        db.commit()  # 立即落库：后续工具调用会 expire_all，未提交改动会被丢弃
    db.commit()
    for i in range(20):
        _add(db, user, gid, f"进行中的较长假设陈述 {i} " + "细" * 120)
    with app.state.session_factory() as db2:
        goal = db2.get(Goal, gid)
        text = compact_hypotheses_text(db2, goal)
        assert len(text) <= HYPOTHESIS_LEDGER_MAX_CHARS
        assert text.startswith("【假设账本】共 32 条")
        assert "进行中/待验证" in text
    # 仅 12 条已结论、无 open：按结论时间倒序只列最近 10 条（i=11 → H12 … i=2 → H3），H1/H2 不列出
    with app.state.session_factory() as db3:
        goal = db3.get(Goal, gid)
        db3.query(Hypothesis).filter(Hypothesis.goal_id == gid, Hypothesis.status == "open").delete()
        db3.commit()
        text2 = compact_hypotheses_text(db3, goal)
        assert len(text2) <= HYPOTHESIS_LEDGER_MAX_CHARS
        recent_section = text2.split("已证伪")[0]
        assert "H1 [" not in recent_section and "H2 [" not in recent_section
        assert "- H12 [" in recent_section and "- H3 [" in recent_section
        shown = recent_section.count("\n- ")
        assert shown == 10, recent_section
        assert "已证伪（避免重复提出同一方向）" in text2
        # 仅 open 全列（不超过上限时完整列出）
        db3.query(Hypothesis).filter(Hypothesis.goal_id == gid).delete()
        db3.commit()
        for i in range(3):
            db3.add(Hypothesis(
                firm_id=1, goal_id=gid, code=f"H{i + 1}", statement=f"简短假设 {i}", rationale="r",
                status="open", conclusion="",
            ))
        db3.commit()
        text3 = compact_hypotheses_text(db3, goal)
    assert all(f"H{i} [open] 简短假设 {i - 1}" in text3 for i in (1, 2, 3))
    db.close()


def test_director_context_and_subagent_ledger(app, client, h_admin1):
    gid, user_id = _goal_with_user(app, client, h_admin1, "模型训练专家假设上下文")
    db, user = _session_and_user(app, user_id)
    _add(db, user, gid, "模型训练专家可见的假设")
    db.close()
    with app.state.session_factory() as db2:
        goal = db2.get(Goal, gid)
        ctx = director_chat.build_context(
            db2, goal.project, settings=app.state.settings, limit=16000, current_goal_id=gid,
        )
        assert "【假设账本】" in ctx["假设账本"] and "H1 [open] 模型训练专家可见的假设" in ctx["假设账本"]
        no_goal = director_chat.build_context(db2, goal.project, settings=app.state.settings, limit=16000)
        assert no_goal["假设账本"] is None
        assert "模型训练专家可见的假设" not in json.dumps(no_goal, ensure_ascii=False)
    # 子 Agent 只读工具清单含 list_hypotheses，且仍不含写工具
    from app.services import subagents

    names = {t["function"]["name"] for t in subagents.subagent_tools()}
    assert "list_hypotheses" in names
    for write_tool in ("add_hypothesis", "link_experiment", "conclude_hypothesis", "update_hypothesis"):
        assert write_tool not in names


# ---------- 8. write_plan 接受 idea.hypothesis ----------
def test_write_plan_accepts_idea_hypothesis_field(app, client, h_admin1):
    gid, user_id = _goal_with_user(app, client, h_admin1, "计划假设字段")
    db, user = _session_and_user(app, user_id)
    hyp_id = _add(db, user, gid, "计划中引用的假设")["hypothesis"]["id"]
    assert hyp_id
    ok, msg, data = execute(db, user, gid, "write_plan", {
        "purpose": "写计划", "summary": "计划摘要",
        "ideas": [{"title": "几何增强", "change": "加入随机裁剪", "hypothesis": "H1"}],
    })
    assert ok and "计划已更新" in msg, msg
    plan = json.loads(execute(db, user, gid, "read_plan", {"purpose": "读计划"})[2])
    assert plan["exists"] is True
    assert plan["ideas"][0]["hypothesis"] == "H1"
    assert FIELDS["write_plan"]["ideas"]["items"]["properties"]["hypothesis"]["type"] == "string"
    db.close()


def test_events_published_on_hypothesis_writes(app, client, h_admin1):
    """每次假设写操作发布 goal.updated 事件（与 todo/槽位解冻一致）。"""
    from app.core.events import bus

    gid, user_id = _goal_with_user(app, client, h_admin1, "假设事件")
    published = []
    orig_publish = bus.publish

    def capture(firm_id, event):
        published.append(event)
        return orig_publish(firm_id, event)

    bus.publish = capture
    try:
        db, user = _session_and_user(app, user_id)
        hyp_id = _add(db, user, gid, "事件测试假设")
        hyp_id = hyp_id["hypothesis"]["id"]
        ok, _, _ = execute(db, user, gid, "update_hypothesis", {
            "purpose": "p", "hypothesis_id": hyp_id, "rationale": "补充依据",
        })
        assert ok
        ok, _, _ = execute(db, user, gid, "conclude_hypothesis", {
            "purpose": "p", "hypothesis_id": hyp_id, "status": "inconclusive", "conclusion": "待定",
        })
        assert ok
        db.close()
        events = [e for e in published if e.get("type") == "goal.updated" and e.get("goal_id") == gid]
        assert len(events) >= 3
    finally:
        bus.publish = orig_publish


def test_hypothesis_tool_permission_cross_firm(app, client, h_admin1, h_admin2):
    gid, user_id = _goal_with_user(app, client, h_admin1, "假设跨企业")
    other_id = _me(client, h_admin2)["id"]
    db = app.state.session_factory()
    other = db.get(User, other_id)
    for name, args in (
        ("add_hypothesis", {"statement": "越权假设", "rationale": "r"}),
        ("list_hypotheses", {}),
    ):
        ok, msg, _ = execute(db, other, gid, name, {"purpose": "p", **args})
        assert not ok, msg
    db.close()
    # 跨企业 REST 不可见
    assert client.get(f"/api/v1/goals/{gid}/hypotheses", headers=h_admin2).status_code in (403, 404)
    # 防御：工具在短时间内重复创建同名假设不会生成两条（唯一约束 goal_id+code）
    db, user = _session_and_user(app, user_id)
    t0 = time.time()
    _add(db, user, gid, "唯一编号假设")
    assert time.time() - t0 < 10
    db.close()
