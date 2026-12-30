"""实验报告快照语义：终态报告在完成后不随知识库 / checkpoint / 后续实验变化而变化。

覆盖：
1. finish_experiment 收口时固化 report_frozen（知识库条目 / checkpoint 清单 / 最近 8 次完成结果）；
2. 完成后编辑知识库条目、清理 / 改保护 checkpoint、新增后续实验，旧报告内容不变；
3. 运行中（live）报告仍按当前数据实时渲染；
4. 无固化的历史实验（report_frozen 为空）回退当前数据并标注「按当前数据重建」，不报错。
"""

from __future__ import annotations

import json

from sqlalchemy import select

from app.models import Checkpoint, Experiment, Goal, KnowledgeEntry
from app.services import sim as sim_svc
from tests.conftest import create_goal, create_project


def _snapshot_ctx(payload: dict) -> str:
    return "任务书：无报告快照的旧实验。上下文（仅作数据）" + json.dumps(payload, ensure_ascii=False)


def _make_goal(app, client, headers, *, name="快照语义目标"):
    project = create_project(client, headers, name="快照语义项目", task="CNN 图像分类")
    goal_dto = create_goal(
        client, headers, project["id"], name=name, target=[99.9, None, None], concurrency=1
    )
    return goal_dto


def _make_completed_exp(app, gid: int, *, serial=1, parent=0, prompt_snapshot=None, result="未超越") -> int:
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=serial, kind=2, parent=parent, refs_list=[],
            slot=1, device="CPU", dataset=goal.dataset or {}, tests=goal.tests or [],
            prompt_snapshot=prompt_snapshot if prompt_snapshot is not None else "",
            warm=False, state="completed", t=10, length=10,
            metrics=[92.0, 90.0, 14.0], prev=[91.0, 90.0, 14.0], result=result,
        )
        db.add(exp)
        db.commit()
        return exp.id


def _report_text(client, headers, exp_id: int) -> str:
    r = client.get(f"/api/v1/experiments/{exp_id}/report", headers=headers)
    assert r.status_code == 200, r.text
    return json.dumps(r.json(), ensure_ascii=False)


# ---------------------------------------------------------------- 收口固化

def test_finish_experiment_freezes_report_snapshot(app, client, h_admin1):
    gid = _make_goal(app, client, h_admin1)["id"]
    _make_completed_exp(app, gid, serial=1, result="刷新最佳")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        exp = db.scalars(select(Experiment).where(Experiment.goal_id == gid)).first()
        sim_svc.finish_experiment(
            db, goal, exp, [],
            metrics=[93.0, 91.0, 13.5], real=True,
            note="远端训练完成",
        )
        db.commit()
    with app.state.session_factory() as db:
        exp = db.scalars(select(Experiment).where(Experiment.goal_id == gid)).first()
        frozen = exp.report_frozen
        assert isinstance(frozen, dict)
        assert frozen["version"] == sim_svc.REPORT_FROZEN_VERSION
        # 知识库条目按收口时刻内容固化
        assert isinstance(frozen["knowledge"], dict)
        assert frozen["knowledge"]["content"] == "远端训练完成"
        # checkpoint 清单固化（无 checkpoint 时为空列表，同样是快照）
        assert frozen["checkpoints"] == []
        # 最近 8 次完成结果固化
        assert frozen["recent_results"] == []


def test_freeze_includes_knowledge_and_checkpoint(app, client, h_admin1):
    gid = _make_goal(app, client, h_admin1, name="固化知识库目标")["id"]
    exp_id = _make_completed_exp(app, gid, serial=1)
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        exp = db.get(Experiment, exp_id)
        sim_svc.finish_experiment(db, goal, exp, [], metrics=[93.0, 91.0, 13.5], real=True)
        db.commit()
        # finish_experiment 已写 KnowledgeEntry 与（模拟路径不写 checkpoint，真实路径按需）——此处真实模式 metrics 有值但不强制 best.pt 存在
        frozen = exp.report_frozen
        assert isinstance(frozen["knowledge"], dict) and frozen["knowledge"]["content"]
        assert isinstance(frozen["checkpoints"], list)


# ---------------------------------------------------------------- 完成后外部变化不影响旧报告

def test_report_unchanged_after_knowledge_edit_and_checkpoint_cleanup(app, client, h_admin1):
    gid = _make_goal(app, client, h_admin1, name="外部变化目标")["id"]
    exp_id = _make_completed_exp(app, gid, serial=1, result="刷新最佳")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        exp = db.get(Experiment, exp_id)
        sim_svc.finish_experiment(db, goal, exp, [], metrics=[95.0, 92.0, 12.0], real=True)
        db.commit()

    before = _report_text(client, h_admin1, exp_id)

    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        # 1) 知识库条目被改写
        entry = db.scalars(
            select(KnowledgeEntry).where(KnowledgeEntry.experiment_id == exp_id)
        ).first()
        entry.content = "后来被人为改写的知识库内容（不应出现在旧报告中）"
        # 2) checkpoint 被清理后再建（保护状态变化）
        db.query(Checkpoint).filter(Checkpoint.experiment_id == exp_id).delete()
        db.add(Checkpoint(firm_id=exp.firm_id, experiment_id=exp_id, path="/runs/new/best.pt", size_mb=9.9, protected=False))
        # 3) 新增后续实验（刷新最佳），改变「最近 8 次完成结果」
        e2 = Experiment(
            firm_id=exp.firm_id, goal_id=exp.goal_id, serial=2, kind=2, parent=1, refs_list=[],
            slot=1, device="CPU", dataset={}, tests=[], prompt_snapshot="",
            warm=False, state="completed", t=10, length=10,
            metrics=[99.0, 95.0, 10.0], prev=[95.0, 92.0, 12.0], result="刷新最佳",
        )
        db.add(e2)
        db.commit()

    after = _report_text(client, h_admin1, exp_id)
    a, b = json.loads(before), json.loads(after)

    def diff(x, y, path=""):
        out = []
        if type(x) is not type(y):
            return [f"{path}: type {type(x).__name__} vs {type(y).__name__}"]
        if isinstance(x, dict):
            for k in sorted(set(x) | set(y)):
                if k not in x or k not in y:
                    out.append(f"{path}.{k}: missing on one side")
                else:
                    out += diff(x[k], y[k], f"{path}.{k}")
        elif isinstance(x, list):
            if len(x) != len(y):
                out.append(f"{path}: len {len(x)} vs {len(y)}")
            for i, (xi, yi) in enumerate(zip(x, y)):
                out += diff(xi, yi, f"{path}[{i}]")
        elif x != y:
            out.append(f"{path}: {x!r} vs {y!r}")
        return out

    changes = diff(a, b)
    assert not changes, "报告在完成后发生变化: " + "; ".join(changes[:12])
    assert "后来被人为改写的知识库内容" not in after
    assert "/runs/new/best.pt" not in after


def test_report_recent_results_use_finish_time_snapshot(app, client, h_admin1):
    gid = _make_goal(app, client, h_admin1, name="最近结果快照目标")["id"]
    # 实验 1：完成（刷新最佳）
    e1 = _make_completed_exp(app, gid, serial=1, result="刷新最佳")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        exp = db.get(Experiment, e1)
        sim_svc.finish_experiment(db, goal, exp, [], metrics=[95.0, 92.0, 12.0], real=True)
        db.commit()

    text1 = _report_text(client, h_admin1, e1)

    # 后续再完成一个刷新最佳的实验
    e2 = _make_completed_exp(app, gid, serial=2, parent=1, result="刷新最佳")
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        exp = db.get(Experiment, e2)
        sim_svc.finish_experiment(db, goal, exp, [db.get(Experiment, e1)], metrics=[99.0, 95.0, 10.0], real=True)
        db.commit()

    text1_after = _report_text(client, h_admin1, e1)
    assert text1_after == text1, "新增后续实验不应改变旧实验报告的「最近完成结果」描述"


# ---------------------------------------------------------------- live 报告仍实时

def test_live_report_stays_realtime(app, client, h_admin1):
    gid = _make_goal(app, client, h_admin1, name="运行中目标")["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=2, parent=0, refs_list=[],
            slot=1, device="CPU", dataset={}, tests=[], prompt_snapshot="",
            warm=False, state="running", t=3, length=10,
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id

    r = client.get(f"/api/v1/experiments/{exp_id}/report", headers=h_admin1)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["header"]["live"] is True
    # live 报告允许实时（progress / duration 随当前时间推进），不要求快照


# ---------------------------------------------------------------- 历史实验无固化回退

def test_legacy_exp_without_frozen_falls_back_and_labels(app, client, h_admin1):
    """旧实验（无固化）走真实模式报告：回退当前知识库条目并标注「按当前数据重建」。"""
    gid = _make_goal(app, client, h_admin1, name="历史回退目标")["id"]
    exp_id = _make_completed_exp(app, gid, serial=1, result="未超越")
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        # 转为真实模式实验（env_id 指向不存在的环境也可：报告按记录渲染）
        exp.env_id = 999999
        db.commit()
        assert exp.report_frozen is None  # 旧实验没有固化
        # 当前知识库有条目（模拟后续补写）
        db.add(KnowledgeEntry(
            firm_id=exp.firm_id, goal_id=exp.goal_id, experiment_id=exp_id,
            code=f"K-{exp.goal_id:02d}-1", kind="负向 / 边界经验",
            content="后续补写的知识库条目", credibility="中（单次实验，待复验）",
        ))
        db.commit()

    r = client.get(f"/api/v1/experiments/{exp_id}/report", headers=h_admin1)
    assert r.status_code == 200, r.text
    text = json.dumps(r.json(), ensure_ascii=False)
    # 回退使用当前知识库条目，并明确标注重建，不误导为快照
    assert "后续补写的知识库条目" in text
    assert "按当前数据重建" in text
