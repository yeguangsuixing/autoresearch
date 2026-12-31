"""配置版本冻结指标名 / 任务类型，以及与删除 / 归档目标的功能集成测试。"""

from __future__ import annotations

import time
from types import SimpleNamespace

from sqlalchemy import create_engine, text

from app.db import session as session_mod
from app.models import Project, ProjectConfigVersion
from app.services import sim
from app.services.metric_schema import goal_metric_defs, goal_task_type
from tests.conftest import configure_agent, create_project

C_WAKE = {"metric": "wake_rate", "scope": "single", "tests": ["唤醒测试集A"], "op": "ge", "value": 95}
C_FW = {"metric": "false_wake_count", "scope": "single", "tests": ["误唤醒测试集B"], "op": "le", "value": 5}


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


def _goal_payload(pid, target, conditions, tests=None):
    return {
        "project_id": pid, "name": "冻结目标", "target": target, "conditions": conditions,
        "tests": tests if tests is not None else [["普通测试集C", "/data/test_c"]], "concurrency": 1,
    }


def _detail(client, headers, gid):
    r = client.get(f"/api/v1/goals/{gid}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _wait_state(client, headers, gid, state, timeout=8.0):
    deadline = time.time() + timeout
    d = _detail(client, headers, gid)
    while d["state"] != state and time.time() < deadline:
        time.sleep(0.05)
        d = _detail(client, headers, gid)
    assert d["state"] == state, f"state={d['state']} expected {state}"
    return d


def test_wake_goal_metric_freeze_across_profile_and_test_kind(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="唤醒冻结项目")
    pid = p["id"]
    r = client.post("/api/v1/goals", headers=h_admin1, json=_goal_payload(pid, [95, None], [C_WAKE, C_FW]))
    assert r.status_code == 200, r.text
    gid = r.json()["id"]
    before = _detail(client, h_admin1, gid)
    assert before["metric_names"] == ["唤醒率 %", "误唤醒次数"]
    assert [d["key"] for d in before["metric_defs"]] == ["wake_rate", "false_wake_count"]

    # 编辑项目档案生成新版本：新版本同时写入 metric_names 与 task_type
    r = client.put(f"/api/v1/projects/{pid}/profile", headers=h_admin1, json={"values": [
        "唤醒冻结项目", "语音唤醒模型", "CPU · Python 3.11", "自动生成，训练/验证/测试 8:1:1",
        "唤醒率 %、误唤醒次数", "仅调整训练代码，不修改测试集",
    ]})
    assert r.status_code == 200, r.text
    # 修改测试集类型生成新版本
    r = client.put(f"/api/v1/projects/{pid}/tests/3/kind", headers=h_admin1, json={"kind": "wake"})
    assert r.status_code == 200, r.text
    with app.state.session_factory() as db:
        versions = db.query(ProjectConfigVersion).filter(ProjectConfigVersion.project_id == pid).order_by(ProjectConfigVersion.version).all()
        assert len(versions) >= 4
        for ver in versions:
            assert ver.task_type == "wake_word"
            assert ver.metric_names == ["唤醒率 %", "误唤醒次数"]

    # 旧目标仍按其配置版本：2 个指标名、指标定义不变
    after = _detail(client, h_admin1, gid)
    assert after["metric_names"] == ["唤醒率 %", "误唤醒次数"] and len(after["metric_names"]) == 2
    assert after["metric_defs"] == before["metric_defs"]
    assert after["task_type"] == "wake_word" and after["task_type_label"] == "语音唤醒"
    assert after["conditions"] == before["conditions"] and after["desc"] == before["desc"]


def test_legacy_goal_keeps_old_metric_names_after_project_rename(client, h_admin1, app):
    p = create_project(client, h_admin1, name="文本项目", task="文本分类", metrics="准确率、困惑度、延迟")
    pid = p["id"]
    assert p["metric_names"] == ["准确率", "困惑度", "延迟"]
    r = client.post("/api/v1/goals", headers=h_admin1, json={
        "project_id": pid, "name": "旧名目标", "target": [96, None, None],
        "tests": [["基准测试集", "/data/test"]], "concurrency": 1,
    })
    assert r.status_code == 200, r.text
    gid = r.json()["id"]
    before = _detail(client, h_admin1, gid)
    assert before["metric_names"] == ["准确率", "困惑度", "延迟"]
    assert [d["name"] for d in before["metric_defs"]] == ["准确率", "困惑度", "延迟"]
    assert "准确率 ≥ 96" in before["desc"]

    r = client.put(f"/api/v1/projects/{pid}/profile", headers=h_admin1, json={"values": [
        "文本项目", "文本分类", "CPU · Python 3.11", "自动生成，训练/验证/测试 8:1:1",
        "清晰度、噪声、耗时", "仅调整训练代码，不修改测试集",
    ]})
    assert r.status_code == 200, r.text
    dto = r.json()
    assert dto["metric_names"] == ["清晰度", "噪声", "耗时"]
    with app.state.session_factory() as db:
        proj = db.get(Project, pid)
        ver = db.get(ProjectConfigVersion, proj.current_version_id)
        assert ver.metric_names == ["清晰度", "噪声", "耗时"]
        assert ver.task_type == "generic"

    # 旧目标仍用旧指标名与旧指标定义，不随项目改名漂移
    after = _detail(client, h_admin1, gid)
    assert after["metric_names"] == ["准确率", "困惑度", "延迟"]
    assert after["labels"] == ["准确率", "困惑度", "延迟"]
    assert [d["name"] for d in after["metric_defs"]] == ["准确率", "困惑度", "延迟"]
    assert "准确率 ≥ 96" in after["desc"]
    # 项目目标列表里的旧目标 desc 也按旧名
    proj_dto = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    summary = next(g for g in proj_dto["goals"] if g["id"] == gid)
    assert "准确率 ≥ 96" in summary["desc"]

    # 新目标使用新版本的新指标名
    r = client.post("/api/v1/goals", headers=h_admin1, json={
        "project_id": pid, "name": "新名目标", "target": [0.9, None, None],
        "tests": [["基准测试集", "/data/test"]], "concurrency": 1,
    })
    assert r.status_code == 200, r.text
    new_detail = r.json()
    assert new_detail["metric_names"] == ["清晰度", "噪声", "耗时"]
    assert [d["name"] for d in new_detail["metric_defs"]] == ["清晰度", "噪声", "耗时"]


def test_delete_pending_goal_with_conditions_and_archive_keeps_condition_fields(client, h_admin1, app):
    configure_agent(client, h_admin1)
    p = _wake_project(client, h_admin1, name="归档项目")
    pid = p["id"]

    # 待开始且带 conditions 的目标可直接删除，不因条件引用测试集失败
    r = client.post("/api/v1/goals", headers=h_admin1, json=_goal_payload(pid, [95, None], [C_WAKE, C_FW]))
    assert r.status_code == 200, r.text
    pending_id = r.json()["id"]
    assert r.json()["conditions"] and len(r.json()["conditions"]) == 2
    r = client.delete(f"/api/v1/goals/{pending_id}", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "id": pending_id}
    assert client.get(f"/api/v1/goals/{pending_id}", headers=h_admin1).status_code == 404

    # 已开始的目标不能删除，归档需先终止
    r = client.post("/api/v1/goals", headers=h_admin1, json=_goal_payload(pid, [None, None], [C_WAKE, C_FW]))
    assert r.status_code == 200, r.text
    gid = r.json()["id"]
    r = client.post(f"/api/v1/goals/{gid}/start", headers=h_admin1)
    assert r.status_code == 200, r.text
    assert client.delete(f"/api/v1/goals/{gid}", headers=h_admin1).status_code == 409
    assert client.post(f"/api/v1/goals/{gid}/archive", headers=h_admin1).status_code == 409

    detail = None
    for _ in range(240):
        r = client.post("/api/v1/sim/tick", headers=h_admin1)
        assert r.status_code == 200, r.text
        detail = _detail(client, h_admin1, gid)
        if detail["hist_count"] >= 1:
            break
    assert detail is not None and detail["hist_count"] >= 1
    assert detail["conditions"] and len(detail["conditions"]) == 2

    r = client.post(f"/api/v1/goals/{gid}/terminate", headers=h_admin1)
    assert r.status_code == 200, r.text
    _wait_state(client, h_admin1, gid, "已终止")

    r = client.post(f"/api/v1/goals/{gid}/archive", headers=h_admin1)
    assert r.status_code == 200, r.text
    archived = r.json()
    assert archived["archived"] is True and archived["archived_at"]
    assert archived["state"] == "已终止"
    assert archived["task_type"] == "wake_word" and archived["task_type_label"] == "语音唤醒"
    assert [d["key"] for d in archived["metric_defs"]] == ["wake_rate", "false_wake_count"]
    assert archived["conditions"] == detail["conditions"]
    assert len(archived["condition_results"]) == 2
    assert all("actual" in c and "satisfied" in c and "text" in c for c in archived["condition_results"])
    assert archived["best_test_metrics"] is not None
    assert archived["trend"] and "test_metrics" in archived["trend"][0]

    # 归档只读展示：详情字段完整，图谱仍有 condition_overview
    again = _detail(client, h_admin1, gid)
    assert again["archived"] is True and again["archived_at"] == archived["archived_at"]
    assert again["conditions"] == archived["conditions"]
    assert len(again["condition_results"]) == 2
    assert again["best_test_metrics"] == archived["best_test_metrics"]
    assert again["metric_defs"] == archived["metric_defs"]
    graph = client.get(f"/api/v1/goals/{gid}/graph?mode=focus", headers=h_admin1).json()
    assert len(graph["condition_overview"]) == 2
    assert graph["task_type"] == "wake_word" and len(graph["metric_defs"]) == 2

    # 项目目标列表：archived 与 conditions 共存
    proj_dto = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    summary = next(g for g in proj_dto["goals"] if g["id"] == gid)
    assert summary["archived"] is True
    assert len(summary["conditions"]) == 2
    assert summary["desc"] == archived["desc"]


def test_metric_names_goal_snapshots_two_and_three_and_fallback():
    wake_proj = SimpleNamespace(task_type="wake_word", domain=1, metric_names=None, info=["p", "语音唤醒"])
    asr_proj = SimpleNamespace(task_type="asr", domain=1, metric_names=None, info=["p", "ASR 语音识别"])
    legacy_proj = SimpleNamespace(task_type="generic", domain=2, metric_names=["新A", "新B", "新C"], info=["p", "文本分类"])

    # 2 项快照（wake_word）
    wake_goal = SimpleNamespace(
        config_version_id=1, project=wake_proj,
        config_version=SimpleNamespace(task_type="wake_word", metric_names=["自定义唤醒率", "自定义误唤醒"]),
    )
    assert sim.metric_names(wake_goal) == ["自定义唤醒率", "自定义误唤醒"]
    assert goal_task_type(wake_goal) == "wake_word"
    # 唤醒项目指标定义保持 schema 固定名
    assert [d["key"] for d in goal_metric_defs(wake_goal)] == ["wake_rate", "false_wake_count"]
    assert [d["name"] for d in goal_metric_defs(wake_goal)] == ["唤醒率", "误唤醒次数"]

    # 3 项快照（legacy），优先于项目当前指标名
    legacy_goal = SimpleNamespace(
        config_version_id=2, project=legacy_proj,
        config_version=SimpleNamespace(task_type="generic", metric_names=["旧A", "旧B", "旧C"]),
    )
    assert sim.metric_names(legacy_goal) == ["旧A", "旧B", "旧C"]
    assert [d["name"] for d in goal_metric_defs(legacy_goal)] == ["旧A", "旧B", "旧C"]

    # 快照缺失 / 长度不符 → 回退项目当前名（长度匹配时），否则默认模板
    no_snap_goal = SimpleNamespace(
        config_version_id=3, project=legacy_proj,
        config_version=SimpleNamespace(task_type="generic", metric_names=None),
    )
    assert sim.metric_names(no_snap_goal) == ["新A", "新B", "新C"]
    bad_len_goal = SimpleNamespace(
        config_version_id=4, project=legacy_proj,
        config_version=SimpleNamespace(task_type="generic", metric_names=["仅两项", "仍两项"]),
    )
    assert sim.metric_names(bad_len_goal) == ["新A", "新B", "新C"]
    blank_snap_goal = SimpleNamespace(
        config_version_id=5, project=legacy_proj,
        config_version=SimpleNamespace(task_type="generic", metric_names=["旧A", " ", "旧C"]),
    )
    assert sim.metric_names(blank_snap_goal) == ["新A", "新B", "新C"]
    default_legacy = SimpleNamespace(
        config_version_id=6, project=SimpleNamespace(task_type="generic", domain=2, metric_names=None, info=["p", "文本分类"]),
        config_version=None,
    )
    assert sim.metric_names(default_legacy) == sim.NAMES[2]
    assert goal_task_type(default_legacy) == "generic"

    # 唤醒 / 识别目标快照缺失 → 回退默认名
    wake_fallback = SimpleNamespace(
        config_version_id=7, project=wake_proj,
        config_version=SimpleNamespace(task_type="wake_word", metric_names=None),
    )
    assert sim.metric_names(wake_fallback) == ["唤醒率 %", "误唤醒次数"]
    asr_fallback = SimpleNamespace(
        config_version_id=8, project=asr_proj,
        config_version=SimpleNamespace(task_type="asr", metric_names=["WER %"]),
    )
    assert sim.metric_names(asr_fallback) == ["WER %", "CER %", "RTF", "EER %", "最小检测代价", "FA 率（次/小时）"]

    # 版本任务类型为空时回退项目当前任务类型
    no_tt = SimpleNamespace(
        config_version_id=9, project=asr_proj,
        config_version=SimpleNamespace(task_type=None, metric_names=["WER %", "CER %", "RTF", "EER %", "最小检测代价", "FA 率（次/小时）"]),
    )
    assert goal_task_type(no_tt) == "asr"
    assert sim.metric_names(no_tt) == ["WER %", "CER %", "RTF", "EER %", "最小检测代价", "FA 率（次/小时）"]


def test_backfill_version_task_type_and_metric_names(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'backfill.db'}", future=True)
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE projects (id INTEGER PRIMARY KEY, task_type VARCHAR(40), metric_names JSON)"
        ))
        conn.execute(text(
            "CREATE TABLE project_config_versions (id INTEGER PRIMARY KEY, project_id INTEGER, "
            "task_type VARCHAR(40), metric_names JSON)"
        ))
        conn.execute(text("INSERT INTO projects (id, task_type, metric_names) VALUES (1, 'wake_word', '[\"唤醒率 %\", \"误唤醒次数\"]')"))
        conn.execute(text("INSERT INTO projects (id, task_type, metric_names) VALUES (2, NULL, NULL)"))
        conn.execute(text("INSERT INTO project_config_versions (id, project_id, task_type, metric_names) VALUES (1, 1, NULL, NULL)"))
        conn.execute(text("INSERT INTO project_config_versions (id, project_id, task_type, metric_names) VALUES (2, 2, NULL, NULL)"))
        conn.execute(text(
            "INSERT INTO project_config_versions (id, project_id, task_type, metric_names) "
            "VALUES (3, 1, 'asr', '[\"WER %\", \"CER %\"]')"
        ))
    session_mod._backfill_version_metric_names(engine)
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT id, task_type, metric_names FROM project_config_versions ORDER BY id"
        )).fetchall()
        projects = conn.execute(text("SELECT id, task_type FROM projects ORDER BY id")).fetchall()
    assert rows[0][1] == "wake_word"
    assert rows[0][2] == '["唤醒率 %", "误唤醒次数"]'
    # 项目上也为 NULL 的历史数据保持 NULL
    assert rows[1][1] is None and rows[1][2] is None
    # 已有快照的版本不被覆盖
    assert rows[2][1] == "asr" and rows[2][2] == '["WER %", "CER %"]'
    assert projects[1][1] is None


def test_update_test_kind_and_append_test_versions_carry_snapshots(client, h_admin1, app):
    p = _wake_project(client, h_admin1, name="快照项目")
    pid = p["id"]
    r = client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "追加唤醒集", "path": "/data/test_w2", "kind": "wake"})
    assert r.status_code == 200, r.text
    r = client.put(f"/api/v1/projects/{pid}/tests/3/kind", headers=h_admin1, json={"kind": "false_wake"})
    assert r.status_code == 200, r.text
    r = client.put(f"/api/v1/projects/{pid}/datasets", headers=h_admin1, json={"rows": [
        ["主训练集", "语音", "/data/train", 3, 0, ""],
        ["增强集", "合成", "/data/aug", 1, 1, "固定种子扩增"],
    ]})
    assert r.status_code == 200, r.text
    with app.state.session_factory() as db:
        proj = db.get(Project, pid)
        versions = db.query(ProjectConfigVersion).filter(ProjectConfigVersion.project_id == pid).order_by(ProjectConfigVersion.version).all()
        assert len(versions) >= 5
        for ver in versions:
            assert ver.task_type == "wake_word"
            assert ver.metric_names == ["唤醒率 %", "误唤醒次数"]
        goal = SimpleNamespace(config_version_id=versions[0].id, project=proj, config_version=versions[0])
        assert sim.metric_names(goal) == ["唤醒率 %", "误唤醒次数"]
