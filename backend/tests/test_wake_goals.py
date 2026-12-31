"""语音唤醒 / 语音识别任务类型：指标模板、测试集类型、目标条件与模拟指标。"""

from __future__ import annotations

import json

from sqlalchemy import select

from app.models import AuditLog, ConversationDraft, Experiment, Goal, Project, ProjectConfigVersion, TrainingEnv
from app.services import agent as agent_svc
from app.services import sim
from app.services import workspace as workspace_svc
from app.services.metric_schema import (
    DEFAULT_METRIC_NAMES,
    condition_text,
    detect_task_type,
    evaluate_conditions,
    metric_defs,
    overall_from_test_metrics,
    task_type_label,
)
from app.services.metric_schema import test_kind_options as kind_options
from tests.conftest import configure_agent, create_project

C_WAKE = {"metric": "wake_rate", "scope": "single", "tests": ["唤醒测试集A"], "op": "ge", "value": 95}
C_FW = {"metric": "false_wake_count", "scope": "single", "tests": ["误唤醒测试集B"], "op": "le", "value": 5}


def _wake_project(client, headers, *, name="唤醒项目", task="语音唤醒"):
    p = create_project(client, headers, name=name, task=task, tests=[])
    pid = p["id"]
    r = client.post(f"/api/v1/projects/{pid}/tests", headers=headers, json={"name": "唤醒测试集A", "path": "/data/test_wake", "kind": "wake"})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/v1/projects/{pid}/tests", headers=headers, json={"name": "误唤醒测试集B", "path": "/data/test_fw", "kind": "false_wake"})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/v1/projects/{pid}/tests", headers=headers, json={"name": "普通测试集C", "path": "/data/test_c"})
    assert r.status_code == 200, r.text
    return client.get(f"/api/v1/projects/{pid}", headers=headers).json()


def _goal_payload(pid, target, conditions, tests=None):
    return {
        "project_id": pid, "name": "唤醒目标", "target": target, "conditions": conditions,
        "tests": tests if tests is not None else [["普通测试集C", "/data/test_c"]], "concurrency": 1,
    }


def _create_goal_raw(client, headers, payload):
    return client.post("/api/v1/goals", headers=headers, json=payload)


# ---------------------------------------------------------------- 指标模板
def test_metric_schema_detection_and_defs():
    assert detect_task_type("语音唤醒模型", 1) == "wake_word"
    assert detect_task_type("Wake-Word 检测", 1) == "wake_word"
    assert detect_task_type("ASR 语音识别", 1) == "asr"
    assert detect_task_type("语音转写模型", 1) == "asr"
    assert detect_task_type("CNN 图像分类", 0) == "vision"
    assert detect_task_type("语音降噪", 1) == "acoustic"
    assert detect_task_type("文本分类", 2) == "generic"

    wake = metric_defs("wake_word")
    assert [d["key"] for d in wake] == ["wake_rate", "false_wake_count"]
    assert wake[0]["name"] == "唤醒率" and wake[0]["unit"] == "%" and wake[0]["direction"] == "ge"
    assert wake[0]["format"] == "percent" and wake[0]["aggregate"] == "avg" and wake[0]["summable"] is False
    assert wake[0]["test_metric"] == "wake_rate" and wake[0]["test_kind"] == "wake"
    assert wake[1]["name"] == "误唤醒次数" and wake[1]["unit"] == "次" and wake[1]["direction"] == "le"
    assert wake[1]["format"] == "integer" and wake[1]["aggregate"] == "sum" and wake[1]["summable"] is True
    assert wake[1]["test_metric"] == "false_wake_count" and wake[1]["test_kind"] == "false_wake"

    asr = metric_defs("asr")
    assert [d["key"] for d in asr] == ["wer", "cer", "rtf", "eer", "min_dcf", "fa_rate"]
    assert all(d["direction"] == "le" and d["aggregate"] == "avg" for d in asr)
    assert [d["format"] for d in asr] == ["percent", "percent", "number", "percent", "number", "number"]
    assert all(d["test_kind"] == "" and d["test_metric"] == d["key"] for d in asr)

    # legacy 3 指标保持原样
    vision = metric_defs("vision")
    assert [d["key"] for d in vision] == ["accuracy", "f1", "latency"]
    assert [d["direction"] for d in vision] == ["ge", "ge", "le"]
    assert [d["key"] for d in metric_defs("acoustic")] == ["pesq", "stoi", "rtf"]
    assert [d["key"] for d in metric_defs("generic")] == ["primary", "secondary", "latency"]

    assert kind_options("wake_word") == [
        {"value": "wake", "label": "唤醒测试集"},
        {"value": "false_wake", "label": "误唤醒测试集"},
        {"value": "", "label": "普通测试集"},
    ]
    assert kind_options("vision") == [{"value": "", "label": "普通测试集"}]
    assert task_type_label("wake_word") == "语音唤醒" and task_type_label("asr") == "语音识别"
    assert DEFAULT_METRIC_NAMES["wake_word"] == ["唤醒率 %", "误唤醒次数"]
    assert DEFAULT_METRIC_NAMES["asr"] == ["WER %", "CER %", "RTF", "EER %", "最小检测代价", "FA 率（次/小时）"]
    import app.services.metric_schema as metric_schema
    assert not hasattr(metric_schema, "DEFAULT_BASE_METRICS")


# ---------------------------------------------------------------- 项目与测试集类型
def test_wake_project_task_type_metrics_and_test_kinds(client, h_admin1, app):
    p = _wake_project(client, h_admin1)
    pid = p["id"]
    assert p["task_type"] == "wake_word" and p["task_type_label"] == "语音唤醒"
    assert p["metric_names"] == ["唤醒率 %", "误唤醒次数"]
    assert p["base_metrics"] == [None, None]
    assert [d["key"] for d in p["metric_defs"]] == ["wake_rate", "false_wake_count"]
    assert p["test_kind_options"] == kind_options("wake_word")
    tests = {t[0]: t for t in p["tests"]}
    assert tests["基准测试集"] == ["基准测试集", "/data/test", ""]
    assert tests["唤醒测试集A"] == ["唤醒测试集A", "/data/test_wake", "", "wake"]
    assert tests["误唤醒测试集B"] == ["误唤醒测试集B", "/data/test_fw", "", "false_wake"]
    assert tests["普通测试集C"] == ["普通测试集C", "/data/test_c", ""]

    # PUT /projects/{id}/tests/{index}/kind：生成新版本、更新 current_version_id、写审计
    v0 = p["version"]
    r = client.put(f"/api/v1/projects/{pid}/tests/3/kind", headers=h_admin1, json={"kind": "wake"})
    assert r.status_code == 200, r.text
    dto = r.json()
    assert dto["version"] == v0 + 1
    assert dto["tests"][3] == ["普通测试集C", "/data/test_c", "", "wake"]
    with app.state.session_factory() as db:
        proj = db.get(Project, pid)
        ver = db.get(ProjectConfigVersion, proj.current_version_id)
        assert ver.version == v0 + 1 and ver.tests[3][3] == "wake"
        logs = db.scalars(select(AuditLog).where(AuditLog.action == "project.test_kind").order_by(AuditLog.id.desc())).all()
        assert logs and logs[0].detail["project_id"] == pid and logs[0].detail["kind"] == "wake"
        assert logs[0].detail["index"] == 3
    # 越界 404 / 未知类型 422 / 中文别名 422 之外可识别
    assert client.put(f"/api/v1/projects/{pid}/tests/99/kind", headers=h_admin1, json={"kind": "wake"}).status_code == 404
    assert client.put(f"/api/v1/projects/{pid}/tests/0/kind", headers=h_admin1, json={"kind": "bogus"}).status_code == 422
    r = client.put(f"/api/v1/projects/{pid}/tests/3/kind", headers=h_admin1, json={"kind": "普通"})
    assert r.status_code == 200 and r.json()["tests"][3] == ["普通测试集C", "/data/test_c", ""]

    # ASR 项目
    a = create_project(client, h_admin1, name="识别项目", task="ASR 语音识别", tests=[])
    assert a["task_type"] == "asr" and a["task_type_label"] == "语音识别"
    assert a["metric_names"] == ["WER %", "CER %", "RTF", "EER %", "最小检测代价", "FA 率（次/小时）"]
    assert a["base_metrics"] == [None, None, None, None, None, None]
    assert [d["key"] for d in a["metric_defs"]] == ["wer", "cer", "rtf", "eer", "min_dcf", "fa_rate"]
    assert a["test_kind_options"] == [{"value": "", "label": "普通测试集"}]


def test_non_wake_project_rejects_test_kinds(client, h_admin1):
    p = create_project(client, h_admin1, name="视觉项目")
    pid = p["id"]
    r = client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "x", "path": "/data/x", "kind": "wake"})
    assert r.status_code == 422 and r.json()["detail"] == "仅语音唤醒项目支持唤醒/误唤醒测试集类型"
    r = client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "x", "path": "/data/x", "kind": "bogus"})
    assert r.status_code == 422
    r = client.put(f"/api/v1/projects/{pid}/tests/0/kind", headers=h_admin1, json={"kind": "false_wake"})
    assert r.status_code == 422 and r.json()["detail"] == "仅语音唤醒项目支持唤醒/误唤醒测试集类型"
    r = client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "普通集", "path": "/data/x"})
    assert r.status_code == 200 and r.json()["tests"][-1] == ["普通集", "/data/x", ""]


def test_draft_task_type_defs_and_kind_validation(client, h_admin1):
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    assert d["task_type"] == "generic" and d["task_type_label"] == "通用"
    assert len(d["metric_defs"]) == 3 and d["test_kind_options"] == [{"value": "", "label": "普通测试集"}]

    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/messages", headers=h_admin1, json={"text": "任务：语音唤醒模型"})
    assert r.status_code == 200, r.text
    dto = r.json()
    assert dto["task_type"] == "wake_word" and dto["task_type_label"] == "语音唤醒"
    assert [x["key"] for x in dto["metric_defs"]] == ["wake_rate", "false_wake_count"]
    assert len(dto["test_kind_options"]) == 3
    assert dto["keys"] == [0, 1]

    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/tests", headers=h_admin1, json={"name": "唤醒集", "path": "/data/wake", "kind": "wake"})
    assert r.status_code == 200, r.text
    assert r.json()["tests"][-1] == ["唤醒集", "/data/wake", "", "wake"]
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/tests", headers=h_admin1, json={"name": "误唤醒集", "path": "/data/fw", "kind": "误唤醒"})
    assert r.status_code == 200 and r.json()["tests"][-1] == ["误唤醒集", "/data/fw", "", "false_wake"]

    # 非唤醒草稿不允许唤醒 / 误唤醒类型
    d2 = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    r = client.post(f"/api/v1/projects/chat-drafts/{d2['id']}/tests", headers=h_admin1, json={"name": "唤醒集", "path": "/data/wake", "kind": "wake"})
    assert r.status_code == 422 and r.json()["detail"] == "仅语音唤醒项目支持唤醒/误唤醒测试集类型"


def test_agent_test_updates_support_kind(client, h_admin1, app):
    from app.services import projects as proj_svc

    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, d["id"])
        vals = list(draft.values)
        vals[1] = "语音唤醒模型"
        draft.values = vals
        applied, rejected = proj_svc._apply_agent_test_updates(draft, {"测试集": [{"名称": "唤醒集", "路径": "/data/w", "类型": "唤醒"}]})
        assert applied == ["测试集"] and not rejected
        assert draft.tests[-1] == ["唤醒集", "/data/w", "", "wake"]
        applied, rejected = proj_svc._apply_agent_test_updates(draft, {"测试集": [["误唤醒集", "/data/fw", "说明", "误唤醒"]]})
        assert applied == ["测试集"] and not rejected
        assert draft.tests[-1] == ["误唤醒集", "/data/fw", "说明", "false_wake"]
        # 更新已有项未提供类型 → 保留原类型
        applied, rejected = proj_svc._apply_agent_test_updates(draft, {"测试集": [{"名称": "唤醒集", "路径": "/data/w2"}]})
        assert applied == ["测试集"] and not rejected
        assert draft.tests[-2] == ["唤醒集", "/data/w2", "", "wake"]
        # 非唤醒项目拒绝类型
        vals[1] = "CNN 图像分类"
        draft.values = vals
        applied, rejected = proj_svc._apply_agent_test_updates(draft, {"测试集": [{"名称": "新集", "路径": "/data/n", "类型": "唤醒"}]})
        assert applied == [] and rejected and "仅语音唤醒项目" in rejected[0]
        db.rollback()


def test_draft_context_includes_test_kind(client, h_admin1, app):
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    with app.state.session_factory() as db:
        draft = db.get(ConversationDraft, d["id"])
        vals = list(draft.values)
        vals[1] = "语音唤醒模型"
        draft.values = vals
        draft.tests = [["唤醒集", "/data/w", "", "wake"]]
        db.commit()
        ctx = agent_svc._draft_context(db, draft)
    assert ctx["测试集"][0]["kind"] == "wake" and ctx["测试集"][0]["类型"] == "唤醒测试集"
    assert ctx["项目类型"] == "语音唤醒"


# ---------------------------------------------------------------- 目标条件校验与描述
def test_goal_conditions_normalization_desc_and_auto_merge(client, h_admin1):
    p = _wake_project(client, h_admin1)
    pid = p["id"]
    r = _create_goal_raw(client, h_admin1, _goal_payload(pid, [95, None], [C_WAKE, C_FW]))
    assert r.status_code == 200, r.text
    g = r.json()
    assert g["conditions"] == [
        {"id": "c1", "metric": "wake_rate", "metric_label": "唤醒率", "scope": "single", "tests": ["唤醒测试集A"], "op": "ge", "value": 95.0, "unit": "%"},
        {"id": "c2", "metric": "false_wake_count", "metric_label": "误唤醒次数", "scope": "single", "tests": ["误唤醒测试集B"], "op": "le", "value": 5.0, "unit": "次"},
    ]
    assert g["desc"] == "唤醒率 ≥ 95 · 唤醒测试集A 唤醒率 ≥ 95% · 误唤醒测试集B 误唤醒次数 ≤ 5"
    # 条件引用测试集自动并入（追加去重，保持项目版本顺序）
    assert [t[0] for t in g["tests"]] == ["普通测试集C", "唤醒测试集A", "误唤醒测试集B"]
    assert g["task_type"] == "wake_word" and g["task_type_label"] == "语音唤醒"
    assert [d["key"] for d in g["metric_defs"]] == ["wake_rate", "false_wake_count"]
    assert g["condition_results"] and all(x["missing"] and not x["satisfied"] for x in g["condition_results"])
    assert g["best_test_metrics"] is None
    # 目标简报已移除，目标详情不再返回 brief
    assert "brief" not in g and "prompt_snapshot" not in g

    # avg / sum 条件 + 去重
    p2 = _wake_project(client, h_admin1, name="聚合条件项目")
    pid2 = p2["id"]
    r = client.put(f"/api/v1/projects/{pid2}/tests/3/kind", headers=h_admin1, json={"kind": "wake"})
    assert r.status_code == 200
    conds = [
        {"metric": "wake_rate", "scope": "avg", "tests": ["唤醒测试集A", "普通测试集C", "唤醒测试集A"], "value": 95},
        {"metric": "false_wake_count", "scope": "sum", "tests": ["误唤醒测试集B"], "value": 10},
    ]
    r = _create_goal_raw(client, h_admin1, _goal_payload(pid2, [None, None], conds, tests=[["唤醒测试集A", "/data/test_wake"]]))
    assert r.status_code == 200, r.text
    g2 = r.json()
    assert g2["conditions"][0]["tests"] == ["唤醒测试集A", "普通测试集C"]
    assert condition_text(g2["conditions"][0]) == "唤醒测试集A、普通测试集C 平均唤醒率 ≥ 95%"
    assert condition_text(g2["conditions"][1]) == "误唤醒测试集B 总误唤醒次数 ≤ 10"
    assert g2["desc"] == "唤醒测试集A、普通测试集C 平均唤醒率 ≥ 95% · 误唤醒测试集B 总误唤醒次数 ≤ 10"
    assert [t[0] for t in g2["tests"]] == ["唤醒测试集A", "误唤醒测试集B", "普通测试集C"]


def test_goal_conditions_validation_errors(client, h_admin1):
    p = _wake_project(client, h_admin1)
    pid = p["id"]

    def bad(payload, status=422, detail=None):
        r = _create_goal_raw(client, h_admin1, payload)
        assert r.status_code == status, r.text
        if detail is not None:
            assert r.json()["detail"] == detail

    # target 全空且无条件
    bad(_goal_payload(pid, [None, None], []), detail="请至少选择一个目标指标或添加目标条件")
    # 指标个数必须与任务类型一致
    bad(_goal_payload(pid, [95, None, None], []), detail="目标指标格式错误")
    # 逐条条件校验（非列表由接口模型直接拒绝 422）
    r = _create_goal_raw(client, h_admin1, _goal_payload(pid, [95, None], "x"))
    assert r.status_code == 422
    bad(_goal_payload(pid, [95, None], [{**C_WAKE, "metric": "unknown"}]), detail="目标条件指标不在项目已定义指标中")
    bad(_goal_payload(pid, [95, None], [{**C_WAKE, "scope": "median"}]), detail="目标条件统计方式不合法")
    bad(_goal_payload(pid, [95, None], [{**C_WAKE, "op": "le"}]), detail="目标条件比较方向与指标方向不一致")
    bad(_goal_payload(pid, [95, None], [{**C_WAKE, "scope": "sum"}]), detail="该指标不支持按测试集汇总条件")
    bad(_goal_payload(pid, [95, None], [{**C_WAKE, "scope": "single", "tests": ["唤醒测试集A", "普通测试集C"]}]), detail="单测试集条件需且仅需选择一个测试集")
    bad(_goal_payload(pid, [95, None], [{**C_WAKE, "scope": "avg", "tests": []}]), detail="目标条件至少需要一个测试集")
    bad(_goal_payload(pid, [95, None], [{**C_WAKE, "tests": ["不存在"]}]), detail="目标条件引用的测试集不在项目当前版本中")
    bad(_goal_payload(pid, [95, None], [{**C_WAKE, "tests": ["误唤醒测试集B"]}]), detail="目标条件引用的测试集类型与指标不匹配")
    bad(_goal_payload(pid, [95, None], [{**C_WAKE, "value": -1}]), detail="目标条件值不能为负")
    bad(_goal_payload(pid, [95, None], [{**C_FW, "value": 5.5}]), detail="整数指标的目标条件值必须为整数")
    bad(_goal_payload(pid, [95, None], [{**C_WAKE, "value": "abc"}]), detail="目标条件值必须是数字")
    bad(_goal_payload(pid, [95, None], [{**C_WAKE, "value": "NaN"}]), detail="目标条件值必须是数字")
    bad(_goal_payload(pid, [95, None], [C_WAKE] * 21), detail="目标条件不能超过 20 条")

    # legacy 项目不支持按测试集条件
    legacy = create_project(client, h_admin1, name="旧项目")
    r = _create_goal_raw(client, h_admin1, {
        "project_id": legacy["id"], "name": "旧目标", "target": [96, None, None],
        "conditions": [C_WAKE], "tests": [["基准测试集", "/data/test"]], "concurrency": 1,
    })
    assert r.status_code == 422 and r.json()["detail"] == "当前项目类型不支持按测试集设定目标条件"
    # target 非空下标须在 metric_keys
    r = client.put(f"/api/v1/projects/{pid}/profile", headers=h_admin1, json={"values": [
        "唤醒项目", "语音唤醒模型", "CPU · Python 3.11", "自动生成", "唤醒率 %、误唤醒次数", "仅调整训练代码",
    ]})
    assert r.status_code == 200, r.text


def test_sim_fits_requires_target_and_conditions(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="拟合项目")
    pid = p["id"]
    r = _create_goal_raw(client, h_admin1, _goal_payload(pid, [95, None], [C_WAKE]))
    assert r.status_code == 200, r.text
    gid = r.json()["id"]
    r = _create_goal_raw(client, h_admin1, _goal_payload(pid, [None, None], [C_WAKE, C_FW]))
    assert r.status_code == 200, r.text
    gid2 = r.json()["id"]
    with app.state.session_factory() as db:
        g1 = db.get(Goal, gid)
        g2 = db.get(Goal, gid2)
        tm_ok = {"唤醒测试集A": {"wake_rate": 96.0}}
        assert sim.fits(g1, [95.5, 10.0], tm_ok) is True
        assert sim.fits(g1, [95.5, 10.0], {"唤醒测试集A": {"wake_rate": 90.0}}) is False
        assert sim.fits(g1, [95.5, 10.0], None) is False
        assert sim.fits(g1, [90.0, 10.0], tm_ok) is False
        tm_both_ok = {"唤醒测试集A": {"wake_rate": 96.0}, "误唤醒测试集B": {"false_wake_count": 3}}
        assert sim.fits(g2, [90.0, 20.0], tm_both_ok) is True
        assert sim.fits(g2, [90.0, 20.0], {"唤醒测试集A": {"wake_rate": 96.0}, "误唤醒测试集B": {"false_wake_count": 9}}) is False
        # 条件评估：缺数据 → missing
        res = evaluate_conditions(g2.conditions, None)
        assert all(x["missing"] and x["actual"] is None and x["satisfied"] is False for x in res)


# ---------------------------------------------------------------- 模拟实验与报告 / 图谱
def test_wake_sim_experiment_conditions_graph_and_report(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = _wake_project(client, h_admin1, name="唤醒模拟项目")
    pid = p["id"]
    r = _create_goal_raw(client, h_admin1, _goal_payload(pid, [None, None], [C_WAKE, C_FW]))
    assert r.status_code == 200, r.text
    gid = r.json()["id"]
    r = client.post(f"/api/v1/goals/{gid}/start", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert len(r.json()["live"]) == 1

    detail = None
    for _ in range(240):
        r = client.post("/api/v1/sim/tick", headers=h_admin1)
        assert r.status_code == 200, r.text
        detail = client.get(f"/api/v1/goals/{gid}", headers=h_admin1).json()
        if detail["hist_count"] >= 1:
            break
    assert detail["hist_count"] >= 1
    exp_id = detail["trend"][0]["serial"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        exp = db.scalars(select(Experiment).where(Experiment.goal_id == gid, Experiment.serial == exp_id)).first()
        tm = exp.test_metrics
        assert set(tm) == {"唤醒测试集A", "误唤醒测试集B"}
        assert isinstance(tm["唤醒测试集A"]["wake_rate"], float)
        assert isinstance(tm["误唤醒测试集B"]["false_wake_count"], int)
        # 各测试集指标与项目整体指标自洽
        assert overall_from_test_metrics("wake_word", tm, goal.tests) == exp.metrics
        assert len(exp.metrics) == 2
        exp_pk = exp.id

    # 实验 DTO 含测试集指标与条件评估
    exps = client.get(f"/api/v1/goals/{gid}/experiments?page_size=100", headers=h_admin1).json()["items"]
    item = next(x for x in exps if x["id"] == exp_pk)
    assert item["test_metrics"] == tm
    assert item["conditions_total"] == 2 and 0 <= item["conditions_passed"] <= 2
    assert len(item["condition_results"]) == 2
    assert all("actual" in c and "satisfied" in c and "text" in c for c in item["condition_results"])

    # goal_detail
    assert detail["task_type"] == "wake_word" and detail["task_type_label"] == "语音唤醒"
    assert [d["key"] for d in detail["metric_defs"]] == ["wake_rate", "false_wake_count"]
    assert len(detail["conditions"]) == 2 and len(detail["condition_results"]) == 2
    assert detail["best_test_metrics"] == tm
    assert detail["trend"][0]["test_metrics"] == tm

    # 图谱：节点条件 + 顶层 condition_overview
    graph = client.get(f"/api/v1/goals/{gid}/graph?mode=focus", headers=h_admin1).json()
    assert graph["task_type"] == "wake_word" and len(graph["metric_defs"]) == 2
    assert len(graph["condition_overview"]) == 2
    for ov in graph["condition_overview"]:
        for key in ("id", "text", "metric", "scope", "tests", "op", "value", "unit", "best_actual", "best_serial", "satisfied"):
            assert key in ov
        assert ov["best_actual"] is not None and ov["best_serial"] == exp_id
        if ov["op"] == "ge":
            assert ov["satisfied"] == (ov["best_actual"] >= ov["value"])
        else:
            assert ov["satisfied"] == (ov["best_actual"] <= ov["value"])
    exp_nodes = [n for n in graph["nodes"] if n["type"] == "exp"]
    assert exp_nodes and exp_nodes[0]["condition_total"] == 2
    assert len(exp_nodes[0]["conditions"]) == 2
    base_nodes = [n for n in graph["nodes"] if n["type"] == "base"]
    assert base_nodes and base_nodes[0]["condition_total"] == 2 and base_nodes[0]["condition_passed"] == 0

    # 报告 header 与顶层带测试集指标 / 条件结果
    report = client.get(f"/api/v1/experiments/{exp_pk}/report", headers=h_admin1).json()
    assert report["test_metrics"] == tm and report["experiment"]["test_metrics"] == tm
    assert len(report["condition_results"]) == 2 and len(report["header"]["condition_results"]) == 2
    assert report["header"]["test_metrics"] == tm
    assert report["header"]["task_type"] == "wake_word"
    dumped = json.dumps(report, ensure_ascii=False)
    assert "目标条件判定" in dumped and "目标要求：" in dumped


def test_workspace_manifest_and_task_prompt_contract(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="契约项目")
    pid = p["id"]
    r = _create_goal_raw(client, h_admin1, _goal_payload(pid, [95, None], [C_WAKE, C_FW]))
    assert r.status_code == 200, r.text
    gid = r.json()["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        project = goal.project
        assert agent_svc._project_test_sets(db, project)[1] == {
            "名称": "唤醒测试集A", "路径": "/data/test_wake", "描述": "", "类型": "唤醒测试集", "kind": "wake",
        }
        ctx = sim.task_prompt_context(goal, 1, 1, 0, "CPU", goal.dataset, False)
        assert ctx["项目类型"] == "语音唤醒"
        assert ctx["目标条件"] == ["唤醒测试集A 唤醒率 ≥ 95%", "误唤醒测试集B 误唤醒次数 ≤ 5"]
        assert {"名称": "唤醒测试集A", "类型": "唤醒测试集"} in ctx["测试集类型"]
        assert {"名称": "误唤醒测试集B", "类型": "误唤醒测试集"} in ctx["测试集类型"]

        exp = Experiment(serial=1, kind=0, slot=1, device="CPU")
        env = TrainingEnv(
            id=1, owner_id=project.owner_id, name="训练机", host="10.0.0.5", port=22, username="trainer",
            auth_type="password", remote_root="/data/orbit", reference_dir="/data/ref",
        )
        text = workspace_svc.remote_manifest_text(
            project=project, goal=goal, exp=exp, idea={}, seed={"copied": 0, "bytes": 0},
            source="/data/ref", env=env, remote_dir="/data/orbit/x",
        )
        assert '"name": "wake_rate", "test": "<唤醒测试集名>", "value": 95.2' in text
        assert '"name": "false_wake_count", "test": "<误唤醒测试集名>", "value": 3' in text
        assert "唤醒测试集A（唤醒测试集）" in text and "误唤醒测试集B（误唤醒测试集）" in text

    # ASR 项目 manifest 契约
    a = create_project(client, h_admin1, name="识别契约项目", task="ASR 语音识别", tests=[])
    r = _create_goal_raw(client, h_admin1, {
        "project_id": a["id"], "name": "识别目标", "target": [10, None, None, None, None, None],
        "conditions": [{"metric": "wer", "scope": "single", "tests": ["基准测试集"], "value": 12}],
        "tests": [["基准测试集", "/data/test"]], "concurrency": 1,
    })
    assert r.status_code == 200, r.text
    with app.state.session_factory() as db:
        goal = db.get(Goal, r.json()["id"])
        project = goal.project
        exp = Experiment(serial=1, kind=0, slot=1, device="CPU")
        env = TrainingEnv(
            id=1, owner_id=project.owner_id, name="训练机", host="10.0.0.5", port=22, username="trainer",
            auth_type="password", remote_root="/data/orbit", reference_dir="/data/ref",
        )
        text = workspace_svc.remote_manifest_text(
            project=project, goal=goal, exp=exp, idea={}, seed={"copied": 0, "bytes": 0},
            source="/data/ref", env=env, remote_dir="/data/orbit/x",
        )
        assert '"name": "wer", "test": "<测试集名>", "value": 5.2' in text
        assert '"name": "cer", "test": "<测试集名>", "value": 2.1' in text
        assert "基准测试集（普通测试集）" in text
