"""已有项目手动修改任务类型：接口、版本快照、领域约束与目标指标冻结。"""

from __future__ import annotations

from app.models import AuditLog, Project, ProjectConfigVersion
from app.services import sim
from app.services.metric_schema import DEFAULT_METRIC_NAMES
from app.services.test_sets import test_kind as kind_of
from tests.conftest import create_project


def _wake_project(client, headers, *, name="唤醒项目"):
    p = create_project(client, headers, name=name, task="语音唤醒", tests=[])
    pid = p["id"]
    r = client.post(f"/api/v1/projects/{pid}/tests", headers=headers, json={"name": "唤醒测试集A", "path": "/data/test_wake", "kind": "wake"})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/v1/projects/{pid}/tests", headers=headers, json={"name": "误唤醒测试集B", "path": "/data/test_fw", "kind": "false_wake"})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/v1/projects/{pid}/tests", headers=headers, json={"name": "普通测试集C", "path": "/data/test_c"})
    assert r.status_code == 200, r.text
    return client.get(f"/api/v1/projects/{pid}", headers=headers).json()


def _switch(client, headers, pid, task_type):
    return client.put(f"/api/v1/projects/{pid}/task-type", headers=headers, json={"task_type": task_type})


def _audits(app, action):
    with app.state.session_factory() as db:
        return db.query(AuditLog).filter(AuditLog.action == action).all()


def _versions(app, pid):
    with app.state.session_factory() as db:
        return db.query(ProjectConfigVersion).filter(ProjectConfigVersion.project_id == pid).order_by(ProjectConfigVersion.version).all()


def test_legacy_vision_and_acoustic_switch_to_wake_word(client, h_admin1, app):
    cases = [
        ("CNN 图像分类", "视觉", "vision", 0, "准确率、F1、延迟"),
        ("语音降噪", "声学", "acoustic", 1, "PESQ、STOI、RTF"),
    ]
    for task, label, old_tt, domain, metrics in cases:
        p = create_project(client, h_admin1, name=f"{label}项目", task=task, metrics=metrics)
        pid = p["id"]
        assert p["task_type"] == old_tt and p["domain"] == domain
        assert p["version"] == 1
        old_tests = p["tests"]
        assert old_tests == [["基准测试集", "/data/test", ""]]
        before_audits = len(_audits(app, "project.task_type"))

        # 使用中文别名切换（大小写/别名归一化）
        r = _switch(client, h_admin1, pid, "语音唤醒")
        assert r.status_code == 200, r.text
        dto = r.json()
        assert dto["version"] == 2
        assert dto["task_type"] == "wake_word" and dto["task_type_label"] == "语音唤醒"
        assert dto["metric_names"] == DEFAULT_METRIC_NAMES["wake_word"]
        assert dto["metric_keys"] == [0, 1]
        assert dto["base_metrics"] == [None, None]
        assert len(dto["metric_defs"]) == 2
        assert [d["key"] for d in dto["metric_defs"]] == ["wake_rate", "false_wake_count"]
        assert [o["value"] for o in dto["test_kind_options"]] == ["wake", "false_wake", ""]
        assert dto["task_type_options"] == [
            {"value": "wake_word", "label": "语音唤醒"},
            {"value": "asr", "label": "语音识别"},
            {"value": old_tt, "label": label},
        ]
        # 测试集保留现有 kind（普通测试集保持普通）
        assert dto["tests"] == [["基准测试集", "/data/test", ""]]
        assert dto["info"][4] == "，".join(DEFAULT_METRIC_NAMES["wake_word"])

        versions = _versions(app, pid)
        assert [v.version for v in versions] == [1, 2]
        ver = versions[-1]
        assert ver.task_type == "wake_word"
        assert ver.metric_names == DEFAULT_METRIC_NAMES["wake_word"]
        assert ver.metric_keys == [0, 1]
        assert ver.base_metrics == [None, None]
        assert ver.dataset == p["dataset"]
        assert ver.info[4] == "，".join(DEFAULT_METRIC_NAMES["wake_word"])
        with app.state.session_factory() as db:
            proj = db.get(Project, pid)
            assert proj.task_type == "wake_word"
            assert proj.metric_names == DEFAULT_METRIC_NAMES["wake_word"]
            assert proj.metric_keys == [0, 1]
            assert proj.base_metrics == [None, None]
            assert proj.current_version_id == ver.id
            assert proj.info[4] == "，".join(DEFAULT_METRIC_NAMES["wake_word"])

        audits = _audits(app, "project.task_type")
        assert len(audits) == before_audits + 1
        audit = audits[-1]
        assert audit.detail == {"project_id": pid, "version": 2, "task_type": "wake_word", "previous_task_type": old_tt}


def test_wake_word_switch_to_asr_clears_test_kinds_and_uses_wer_cer(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="唤醒切识别")
    pid = p["id"]
    assert p["task_type"] == "wake_word"
    assert len(p["metric_defs"]) == 2

    r = _switch(client, h_admin1, pid, "ASR")
    assert r.status_code == 200, r.text
    dto = r.json()
    assert dto["task_type"] == "asr" and dto["task_type_label"] == "语音识别"
    assert dto["version"] == p["version"] + 1
    assert dto["metric_names"] == ["WER %", "CER %", "RTF", "EER %", "最小检测代价", "FA 率（次/小时）"]
    assert dto["metric_keys"] == [0, 1, 2, 3, 4, 5]
    assert dto["base_metrics"] == [None, None, None, None, None, None]
    assert [d["key"] for d in dto["metric_defs"]] == ["wer", "cer", "rtf", "eer", "min_dcf", "fa_rate"]
    assert [o["value"] for o in dto["test_kind_options"]] == [""]
    assert dto["task_type_options"][-1] == {"value": "acoustic", "label": "声学"}
    # 所有测试集 kind 清空为普通（含默认基准测试集）
    assert len(dto["tests"]) == 4
    assert all(kind_of(t) == "" and len(t) == 3 for t in dto["tests"])
    assert [t[0] for t in dto["tests"]] == ["基准测试集", "唤醒测试集A", "误唤醒测试集B", "普通测试集C"]
    assert dto["info"][4] == "WER %，CER %，RTF，EER %，最小检测代价，FA 率（次/小时）"

    ver = _versions(app, pid)[-1]
    assert ver.task_type == "asr" and ver.metric_names == ["WER %", "CER %", "RTF", "EER %", "最小检测代价", "FA 率（次/小时）"]
    assert all(kind_of(t) == "" for t in ver.tests)
    audits = _audits(app, "project.task_type")
    assert audits[-1].detail["previous_task_type"] == "wake_word" and audits[-1].detail["task_type"] == "asr"


def test_wake_word_switch_back_to_acoustic_restores_legacy_metrics(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="唤醒切声学")
    pid = p["id"]
    old_tests = p["tests"]
    assert any(kind_of(t) for t in old_tests)
    old_ver_id = _versions(app, pid)[-1].id

    r = _switch(client, h_admin1, pid, "acoustic")
    assert r.status_code == 200, r.text
    dto = r.json()
    assert dto["task_type"] == "acoustic" and dto["task_type_label"] == "声学"
    assert dto["metric_names"] == sim.NAMES[1] and len(dto["metric_names"]) == 3
    assert dto["metric_keys"] == [0, 1, 2]
    assert dto["base_metrics"] == [None, None, None]
    assert len(dto["metric_defs"]) == 3
    assert [d["key"] for d in dto["metric_defs"]] == ["pesq", "stoi", "rtf"]
    assert [o["value"] for o in dto["test_kind_options"]] == [""]
    assert all(kind_of(t) == "" for t in dto["tests"])
    assert dto["info"][4] == "，".join(sim.NAMES[1])
    assert dto["task_type_options"] == [
        {"value": "wake_word", "label": "语音唤醒"},
        {"value": "asr", "label": "语音识别"},
        {"value": "acoustic", "label": "声学"},
    ]

    # 旧版本快照仍保留原有测试集 kind，新版本清空
    versions = _versions(app, pid)
    old_ver = next(v for v in versions if v.id == old_ver_id)
    assert [kind_of(t) for t in old_ver.tests] == ["", "wake", "false_wake", ""]
    assert old_ver.task_type == "wake_word"
    new_ver = versions[-1]
    assert new_ver.id != old_ver_id
    assert all(kind_of(t) == "" for t in new_ver.tests)


def test_task_type_domain_constraint_unknown_and_same_type(client, h_admin1, app):
    p = create_project(client, h_admin1, name="视觉约束项目", task="CNN 图像分类")
    pid = p["id"]
    assert p["task_type"] == "vision"
    audits_before = len(_audits(app, "project.task_type"))

    # 跨领域 legacy：视觉 → 声学 / 通用 均 422
    for target in ("acoustic", "声学", "generic", "通用"):
        r = _switch(client, h_admin1, pid, target)
        assert r.status_code == 422, r.text
        assert "已有项目不能跨领域修改项目类型" in r.json()["detail"]

    # 未知类型 422，中文 detail
    r = _switch(client, h_admin1, pid, "unknown-kind")
    assert r.status_code == 422
    assert "未知项目类型" in r.json()["detail"]
    r = _switch(client, h_admin1, pid, "")
    assert r.status_code == 422 and "未知项目类型" in r.json()["detail"]

    # 相同类型（含别名/大小写）不生成新版本、不写审计
    for same in ("vision", "VISION", "视觉"):
        r = _switch(client, h_admin1, pid, same)
        assert r.status_code == 200, r.text
        assert r.json()["version"] == 1
        assert r.json()["task_type"] == "vision"
    assert len(_versions(app, pid)) == 1
    assert len(_audits(app, "project.task_type")) == audits_before

    # wake_word / asr 允许任意领域；vision 项目可切到 asr
    r = _switch(client, h_admin1, pid, "asr")
    assert r.status_code == 200, r.text
    assert r.json()["task_type"] == "asr" and r.json()["version"] == 2


def test_task_type_permission_semantics(client, h_admin1, h_admin2, h_member1):
    p = create_project(client, h_admin1, name="权限项目", task="CNN 图像分类")
    pid = p["id"]
    # 其他公司用户不可见 → 404
    r = _switch(client, h_admin2, pid, "wake_word")
    assert r.status_code == 404
    # 同公司成员未共享 → 404
    r = _switch(client, h_member1, pid, "wake_word")
    assert r.status_code == 404
    # 共享后成员可见但不是属主 → 403
    r = client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})
    assert r.status_code == 200, r.text
    r = _switch(client, h_member1, pid, "wake_word")
    assert r.status_code == 403
    assert "仅项目创建者" in r.json()["detail"]
    # 属主仍可正常切换
    r = _switch(client, h_admin1, pid, "wake_word")
    assert r.status_code == 200, r.text
    assert r.json()["task_type"] == "wake_word"


def test_goal_metric_freeze_across_task_type_switch(client, h_admin1, app):
    p = create_project(client, h_admin1, name="目标冻结项目", task="CNN 图像分类", metrics="准确率、F1、延迟")
    pid = p["id"]
    r = client.post("/api/v1/goals", headers=h_admin1, json={
        "project_id": pid, "name": "旧目标", "target": [96, None, None],
        "tests": [["基准测试集", "/data/test"]], "concurrency": 1,
    })
    assert r.status_code == 200, r.text
    old_gid = r.json()["id"]
    before = client.get(f"/api/v1/goals/{old_gid}", headers=h_admin1).json()
    assert before["task_type"] == "vision" and len(before["metric_names"]) == 3
    assert [d["key"] for d in before["metric_defs"]] == ["accuracy", "f1", "latency"]

    # 切换为语音唤醒
    r = _switch(client, h_admin1, pid, "wake_word")
    assert r.status_code == 200, r.text
    # 旧目标指标名 / 定义 / 任务类型 / 阈值均不变
    after = client.get(f"/api/v1/goals/{old_gid}", headers=h_admin1).json()
    assert after["task_type"] == "vision" and after["task_type_label"] == "视觉"
    assert after["metric_names"] == before["metric_names"] and len(after["metric_names"]) == 3
    assert after["metric_defs"] == before["metric_defs"]
    assert after["target"] == before["target"] and after["conditions"] == before["conditions"]

    # 唤醒项目下把测试集设为唤醒类型，再创建新目标
    r = client.put(f"/api/v1/projects/{pid}/tests/0/kind", headers=h_admin1, json={"kind": "wake"})
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/goals", headers=h_admin1, json={
        "project_id": pid, "name": "新目标", "target": [95, None],
        "conditions": [{"metric": "wake_rate", "scope": "single", "tests": ["基准测试集"], "op": "ge", "value": 95}],
        "tests": [["基准测试集", "/data/test"]], "concurrency": 1,
    })
    assert r.status_code == 200, r.text
    new_detail = r.json()
    assert new_detail["task_type"] == "wake_word" and new_detail["task_type_label"] == "语音唤醒"
    assert new_detail["metric_names"] == DEFAULT_METRIC_NAMES["wake_word"] and len(new_detail["metric_names"]) == 2
    assert [d["key"] for d in new_detail["metric_defs"]] == ["wake_rate", "false_wake_count"]
    assert len(new_detail["conditions"]) == 1 and new_detail["conditions"][0]["metric"] == "wake_rate"
    assert new_detail["target"] == [95.0, None]

    # 旧目标依旧 3 指标
    again = client.get(f"/api/v1/goals/{old_gid}", headers=h_admin1).json()
    assert again["metric_names"] == before["metric_names"]
    assert again["metric_defs"] == before["metric_defs"]
