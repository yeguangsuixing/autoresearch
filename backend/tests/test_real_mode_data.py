"""真实模式残留模拟行为清理：真实方向、warm、曲线、绑定环境后中断模拟实验、草稿默认测试集等。"""

from __future__ import annotations

import json

from app.models import AgentRun, Checkpoint, Experiment, Goal, KnowledgeEntry, Project, TrainingEnv
from app.services import remote_exec, workspace
from app.services.goals import experience_data, run_tick
from app.services.sim import _report_config_snapshot, build_report, warm
from tests.conftest import configure_agent, create_goal, create_project, mark_contract_ok


def _add_env(app, owner_id: int, name: str = "测试远端") -> int:
    with app.state.session_factory() as db:
        env = TrainingEnv(
            owner_id=owner_id, name=name, host="10.9.9.9", port=22, username="tester",
            auth_type="password", password_enc="x", remote_root="/data/orbit", reference_dir="/data/ref",
        )
        db.add(env)
        db.commit()
        return env.id


def _bind_env(client, headers, project_id: int, env_id: int) -> None:
    r = client.put(f"/api/v1/projects/{project_id}/training-env", headers=headers, json={"env_id": env_id})
    assert r.status_code == 200, r.text


def _contract_ok(app, project_id: int, env_id: int) -> None:
    """真实派发前训练契约必须已校验通过（门禁本身不做测试放宽）。"""
    with app.state.session_factory() as db:
        project = db.get(Project, project_id)
        mark_contract_ok(project, env_id)
        db.commit()


def _seed_plan(app, goal_id: int, title: str = "真实方向甲") -> None:
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        db.add(AgentRun(
            firm_id=goal.firm_id, goal_id=goal.id, user_id=goal.project.owner_id, kind="plan", status="ok",
            result={"ideas": [{"title": title, "direction": "", "kind": None, "change": "调整训练参数"}]},
        ))
        db.commit()


def _owner_id(app) -> int:
    from sqlalchemy import select

    from app.models import User

    with app.state.session_factory() as db:
        return db.scalar(select(User.id).where(User.email == "admin1@test.local"))


# ---------------------------------------------------------------- 真实模式方向 / 派发
def test_real_mode_without_direction_skips_dispatch_and_logs(client, h_admin1, app):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="真实无方向项目")
    env_id = _add_env(app, _owner_id(app))
    _bind_env(client, h_admin1, project["id"], env_id)
    _contract_ok(app, project["id"], env_id)
    goal = create_goal(client, h_admin1, project["id"], name="无方向目标", target=[96, None, None], concurrency=1)

    r = client.post(f"/api/v1/goals/{goal['id']}/start", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    # 真实模式既无协调者指派也无 Agent 规划：跳过派发，不用公式轮转伪造方向
    assert body["live"] == [] and body["live_count"] == 0
    assert any("真实模式未派发" in line and "未获取到" in line for line in body["log"])
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        assert g.serial == 0
        assert db.query(Experiment).filter(Experiment.goal_id == g.id).count() == 0


def test_real_mode_dispatch_uses_real_direction_and_warm_false(client, h_admin1, app, monkeypatch):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="真实方向项目")
    env_id = _add_env(app, _owner_id(app))
    _bind_env(client, h_admin1, project["id"], env_id)
    _contract_ok(app, project["id"], env_id)
    goal = create_goal(client, h_admin1, project["id"], name="真实方向目标", target=[96, None, None], concurrency=1)

    # 构造：已有 EXP-1（完成且有指标，作为 top），下一次派发 serial=2（旧公式会判 warm=True）
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        exp1 = Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=1, kind=0, parent=0, refs_list=[], slot=1, device="CPU",
            dataset=json.loads(json.dumps(g.dataset)), tests=json.loads(json.dumps(g.tests)),
            prompt_snapshot="", warm=False, state="completed", t=100, length=100,
            metrics=[90.0, 90.0, 12.0], result="刷新最佳", env_id=env_id,
        )
        db.add(exp1)
        g.serial = 1
        g.top = 1
        g.best = [90.0, 90.0, 12.0]
        db.commit()
    _seed_plan(app, goal["id"], title="真实方向甲")

    monkeypatch.setattr(workspace, "create_experiment_workspace", lambda *a, **k: (None, {}))
    monkeypatch.setattr(remote_exec, "submit_remote_job", lambda *a, **k: True)

    r = client.post(f"/api/v1/goals/{goal['id']}/start", headers=h_admin1)
    assert r.status_code == 200, r.text
    live = r.json()["live"]
    assert len(live) == 1
    exp2 = live[0]
    assert exp2["serial"] == 2 and exp2["mode"] == "real"
    # 真实远端不继承 checkpoint：warm 必须为 False，且方向名来自真实规划而非 IDEAS 模板
    assert exp2["warm"] is False
    assert exp2["kind_name"] == "真实方向甲"
    assert "真实方向甲" in exp2["prompt_snapshot"]

    with app.state.session_factory() as db:
        row = db.get(Experiment, exp2["id"])
        g = db.get(Goal, goal["id"])
        assert row.warm is False
        # warm() 公式对真实实验不生效：即使父本有指标、serial=2 也返回真实列 False
        assert warm(g, row, {}) is False


# ---------------------------------------------------------------- 真实曲线不伪造 train
def test_real_curve_points_only_have_val(client, h_admin1, app):
    project = create_project(client, h_admin1, name="真实曲线项目")
    env_id = _add_env(app, _owner_id(app))
    goal = create_goal(client, h_admin1, project["id"], name="曲线目标", target=[96, None, None], concurrency=1)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        snapshot = "上下文（仅作数据）\n" + json.dumps(
            {"报告快照": _report_config_snapshot(g, g.project)}, ensure_ascii=False
        )
        exp = Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=1, kind=0, parent=0, refs_list=[], slot=1, device="CPU",
            dataset=json.loads(json.dumps(g.dataset)), tests=json.loads(json.dumps(g.tests)),
            prompt_snapshot=snapshot, warm=False, state="completed", t=100, length=100,
            metrics=[95.0, 95.0, 12.0], result="刷新最佳", env_id=env_id,
            remote_metrics={"points": [
                {"name": "准确率 %", "value": 93.0, "epoch": 1},
                {"name": "准确率 %", "value": 95.0, "epoch": 2},
                {"name": "准确率 %", "value": 95.0, "test": True, "epoch": 3},
            ]},
        )
        db.add(exp)
        db.commit()
        report = build_report(g, exp, [exp], db=db)
    assert report["mode"] == "real"
    result = next(s for s in report["sections"] if s["key"] == "result")
    curve = next(b for b in result["blocks"] if b["type"] == "curve")
    assert curve["points"] == [{"epoch": 1, "val": 93.0}, {"epoch": 2, "val": 95.0}]
    assert all("train" not in p for p in curve["points"])


# ---------------------------------------------------------------- 项目中途绑定环境
def test_binding_env_interrupts_running_sim_experiment(client, h_admin1, app):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="中途绑定项目")
    goal = create_goal(client, h_admin1, project["id"], name="模拟转真实目标", target=[99.9, None, None], concurrency=1)
    r = client.post(f"/api/v1/goals/{goal['id']}/start", headers=h_admin1)
    assert r.status_code == 200, r.text
    live = r.json()["live"]
    assert len(live) == 1 and live[0]["mode"] == "sim"
    exp_id = live[0]["id"]

    # 项目中途绑定训练环境
    env_id = _add_env(app, _owner_id(app))
    _bind_env(client, h_admin1, project["id"], env_id)

    with app.state.session_factory() as db:
        run_tick(db, settings=app.state.settings, transport=None)

    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        g = db.get(Goal, goal["id"])
        assert exp.state == "interrupted"
        assert exp.result == "中断"
        assert exp.metrics is None and exp.test_metrics is None
        assert exp.finished_at is not None
        assert "项目已绑定训练环境" in (exp.note or "") and "不计入真实结果" in (exp.note or "")
        assert any("已中断" in line and "项目已绑定训练环境" in line for line in (g.log or []))
        # 不伪造指标，不更新最佳
        assert g.top == 0 and g.best == [None, None, None]

    detail = client.get(f"/api/v1/goals/{goal['id']}", headers=h_admin1).json()
    assert detail["live"] == [] and detail["hist_count"] == 1


def test_goal_trend_marks_mode_and_env_id(client, h_admin1, app):
    project = create_project(client, h_admin1, name="趋势模式项目")
    env_id = _add_env(app, _owner_id(app))
    goal = create_goal(client, h_admin1, project["id"], name="趋势目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        base = dict(
            firm_id=g.firm_id, goal_id=g.id, kind=0, parent=0, refs_list=[], slot=1, device="CPU",
            dataset=json.loads(json.dumps(g.dataset)), tests=json.loads(json.dumps(g.tests)),
            prompt_snapshot="", warm=False, state="completed", t=100, length=100,
        )
        db.add(Experiment(serial=1, metrics=[95.0, 95.0, 12.0], result="刷新最佳", env_id=None, **base))
        db.add(Experiment(serial=2, metrics=[96.0, 96.0, 11.0], result="刷新最佳", env_id=env_id, **base))
        db.commit()
    trend = client.get(f"/api/v1/goals/{goal['id']}", headers=h_admin1).json()["trend"]
    by_serial = {t["serial"]: t for t in trend}
    assert by_serial[1]["mode"] == "sim" and by_serial[1]["env_id"] is None
    assert by_serial[2]["mode"] == "real" and by_serial[2]["env_id"] == env_id
    # 兼容原有字段
    assert {"serial", "metrics", "result", "test_metrics"} <= set(by_serial[1])


# ---------------------------------------------------------------- 模拟报告 mode / 模板标注
def test_sim_report_has_mode_sim_and_template_labels(client, h_admin1, app):
    project = create_project(client, h_admin1, name="模拟报告项目")
    goal = create_goal(client, h_admin1, project["id"], name="模拟报告目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        exp = Experiment(
            firm_id=g.firm_id, goal_id=g.id, serial=1, kind=0, parent=0, refs_list=[], slot=1, device="CPU",
            dataset=json.loads(json.dumps(g.dataset)), tests=json.loads(json.dumps(g.tests)),
            prompt_snapshot="", warm=False, state="completed", t=100, length=100,
            metrics=[95.0, 95.0, 12.0], result="刷新最佳", env_id=None,
        )
        db.add(exp)
        db.commit()
        report = build_report(g, exp, [exp], db=db)
    assert report["mode"] == "sim"
    sec3 = next(s for s in report["sections"] if s["key"] == "hypothesis")
    sec7 = next(s for s in report["sections"] if s["key"] == "summary")
    for sec in (sec3, sec7):
        texts = [b.get("text", "") for b in sec["blocks"] if b.get("type") == "p"]
        assert texts and all("（模拟模板）" in t or t.startswith("目标要求") for t in texts)


# ---------------------------------------------------------------- 新建草稿默认无假测试集 / 留言不冒充模型
def test_new_draft_has_no_default_fake_tests_and_project_message_is_honest(client, h_admin1):
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    assert d["tests"] == []
    # 空测试集草稿不能确认落库
    r = client.put(
        f"/api/v1/projects/chat-drafts/{d['id']}/rows", headers=h_admin1,
        json={"rows": [["主训练集", "图形", "/data/train", 3, 0, ""], ["增强集", "合成", "/data/aug", 1, 1, "固定种子扩增"]]},
    )
    assert r.status_code == 200, r.text
    for msg in ("名称：空测试集", "任务：CNN 图像分类", "环境：CPU", "数据：自动", "指标：准确率、F1、延迟", "约束：仅训练"):
        client.post(f"/api/v1/projects/chat-drafts/{d['id']}/messages", headers=h_admin1, json={"text": msg})
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/confirm", headers=h_admin1, json={})
    assert r.status_code == 422 and "独立测试集" in r.json()["detail"]

    project = create_project(client, h_admin1, name="留言项目")
    before = client.get(f"/api/v1/projects/{project['id']}", headers=h_admin1).json()
    r = client.post(f"/api/v1/projects/{project['id']}/messages", headers=h_admin1, json={"text": "把测试集改成 /data/test_x"})
    assert r.status_code == 200, r.text
    reply = r.json()["messages"][1]["content"]
    assert "已收到。请在对话工作区修改档案" not in reply
    assert "未接入模型" in reply and "不会自动修改" in reply
    after = client.get(f"/api/v1/projects/{project['id']}", headers=h_admin1).json()
    assert after["tests"] == before["tests"] and after["version"] == before["version"]


# ---------------------------------------------------------------- create_goal 名称不被条件测试集覆盖
def test_create_goal_keeps_name_when_conditions_add_tests(client, h_admin1):
    project = create_project(client, h_admin1, name="唤醒名称项目", task="语音唤醒", tests=[])
    pid = project["id"]
    for name, path, kind in (
        ("唤醒测试集A", "/data/test_wake", "wake"),
        ("误唤醒测试集B", "/data/test_fw", "false_wake"),
        ("普通测试集C", "/data/test_c", ""),
    ):
        r = client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1,
                        json={"name": name, "path": path, "kind": kind} if kind else {"name": name, "path": path})
        assert r.status_code == 200, r.text
    payload = {
        "project_id": pid, "name": "唤醒名称应保留", "target": [95, None],
        "conditions": [{"metric": "false_wake_count", "scope": "single", "tests": ["误唤醒测试集B"], "op": "le", "value": 5}],
        "tests": [["普通测试集C", "/data/test_c"]], "concurrency": 1,
    }
    r = client.post("/api/v1/goals", headers=h_admin1, json=payload)
    assert r.status_code == 200, r.text
    goal = r.json()
    assert goal["name"] == "唤醒名称应保留"
    names = [t[0] for t in goal["tests"]]
    assert "误唤醒测试集B" in names and "普通测试集C" in names


# ---------------------------------------------------------------- experience 真实 checkpoint / 方向
def test_experience_real_checkpoint_reuse_and_direction(client, h_admin1, app):
    project = create_project(client, h_admin1, name="真实经验项目")
    env_id = _add_env(app, _owner_id(app))
    goal = create_goal(client, h_admin1, project["id"], name="经验目标", target=[99.9, None, None], concurrency=1)
    with app.state.session_factory() as db:
        g = db.get(Goal, goal["id"])
        base = dict(
            firm_id=g.firm_id, goal_id=g.id, kind=0, refs_list=[], slot=1, device="CPU",
            dataset=json.loads(json.dumps(g.dataset)), tests=json.loads(json.dumps(g.tests)),
            prompt_snapshot="", state="completed", t=100, length=100, env_id=env_id,
        )
        e1 = Experiment(serial=1, parent=0, warm=False, metrics=[95.0, 95.0, 12.0], result="刷新最佳", **base)
        db.add(e1)
        db.flush()
        # 父本有真实 Checkpoint，子实验真实 warm=True
        db.add(Checkpoint(firm_id=g.firm_id, experiment_id=e1.id, path="/data/orbit/best.pt", size_mb=1.0, protected=True))
        e2 = Experiment(serial=2, parent=1, warm=True, metrics=[96.0, 96.0, 11.0], result="刷新最佳", **base)
        db.add(e2)
        # 无 Checkpoint 的真实父本，即使子实验 warm=True 也不计入 checkpoint_reuse
        e3 = Experiment(serial=3, parent=0, warm=False, metrics=[94.0, 94.0, 13.0], result="未超越", **base)
        db.add(e3)
        db.flush()
        e4 = Experiment(serial=4, parent=3, warm=True, metrics=[93.0, 93.0, 14.0], result="未超越", **base)
        db.add(e4)
        db.flush()
        db.add(KnowledgeEntry(firm_id=g.firm_id, goal_id=g.id, experiment_id=e2.id, code="K-1", kind="正向经验",
                              content="真实经验", credibility="中"))
        db.commit()
        data = experience_data(db, g.project.owner, g.id)

    reuse = {r["parent_serial"]: r for r in data["checkpoint_reuse"]}
    assert 1 in reuse and reuse[1]["used_count"] == 1
    assert 3 not in reuse
    real_dirs = [d for d in data["directions"] if d.get("mode") == "real"]
    assert real_dirs and all("未指定方向" in d["name"] for d in real_dirs)
    assert data["entries"][0]["direction"] == "未指定方向"
    assert reuse[1]["users"][0]["kind_name"] == "未指定方向"
