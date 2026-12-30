"""执行者 Agent 重启后续跑测试。

覆盖：流式 reasoning / 正文增量落库（重启后可从事件还原最后内容）、
``resume_interrupted_sessions`` 对 running 会话重新投递续跑、续跑注入历史工具结果且不重复执行、
实验已中断时收尾为 interrupted、遗留排队消息在续跑/不续跑两种情况下分别 claim / expired。
LLM 用打桩的流式接口，远端用内存假实现，不访问外网。
"""

from __future__ import annotations

import threading

import pytest
from sqlalchemy import select

from app.models import Experiment, ExperimentAgentEvent, ExperimentAgentSession, Goal
from app.providers.llm import LLMClient
from app.services import experiment_trace, remote_ssh
from app.services.agent import experiment_workspace_agent
from tests.conftest import configure_agent, create_goal, create_project
from tests.test_experiment_agent_trace import DISPATCH_IDEA, FakeRemote

ENV_PAYLOAD = {
    "name": "resume 训练机",
    "host": "10.0.0.9",
    "port": 22,
    "username": "trainer",
    "auth_type": "password",
    "password": "s3cret-pw",
    "remote_root": "/data/orbit",
    "reference_dir": "/data/ref-project",
}


@pytest.fixture
def fake_remote(monkeypatch):
    fake = FakeRemote()
    for name in ("probe", "listdir", "stat", "read_file", "write_file", "run"):
        monkeypatch.setattr(remote_ssh, name, getattr(fake, name))
    return fake


def _bind_env(client, headers, project_id: int) -> dict:
    r = client.post("/api/v1/training-envs", headers=headers, json=dict(ENV_PAYLOAD))
    assert r.status_code == 200, r.text
    env = r.json()
    r = client.put(f"/api/v1/projects/{project_id}/training-env", headers=headers, json={"env_id": env["id"]})
    assert r.status_code == 200, r.text
    return env


def _create_exp(app, client, headers, *, name: str, state: str = "running", **fields) -> tuple[int, int, str]:
    """建项目 / 目标 / 绑定运行环境 / 直接插入一个实验行（已提交），返回 (goal_id, exp_id, remote_dir)。"""
    configure_agent(client, headers, context_tokens=32000)
    project = create_project(client, headers, name=name)
    env = _bind_env(client, headers, project["id"])
    goal_dto = create_goal(client, headers, project["id"], name=name + "目标", target=[99.9, None, None], concurrency=1)
    remote_dir = f"/data/orbit/p{project['id']}/g{goal_dto['id']}/exp-000001"
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_dto["id"])
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=1, kind=0, slot=1, device="CPU",
            dataset={}, tests=[], prompt_snapshot="任务书：测试实验", state=state,
            env_id=env["id"], remote_dir=remote_dir, workspace=remote_dir, **fields,
        )
        goal.state = "\u7814\u7a76\u4e2d"
        db.add(exp)
        db.commit()
        return goal.id, exp.id, remote_dir


def _seed_session(app, goal_id: int, exp_id: int, *, status: str = "running", **fields) -> None:
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        db.add(ExperimentAgentSession(
            firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp_id,
            status=status, model="mock", context={}, summary="", error="", **fields,
        ))
        db.commit()


def _seed_event(app, exp_id: int, type_: str, **fields) -> int:
    with app.state.session_factory() as db:
        return experiment_trace.append_event(db, exp_id, type_, **fields)


def _events(app, exp_id: int) -> list[ExperimentAgentEvent]:
    with app.state.session_factory() as db:
        return list(db.scalars(
            select(ExperimentAgentEvent)
            .where(ExperimentAgentEvent.experiment_id == exp_id)
            .order_by(ExperimentAgentEvent.seq)
        ))


def _session(app, exp_id: int) -> ExperimentAgentSession:
    with app.state.session_factory() as db:
        return db.scalar(select(ExperimentAgentSession).where(ExperimentAgentSession.experiment_id == exp_id))


def _fake_stream(monkeypatch, handler):
    """把 LLMClient.chat_stream 替换成 handler(messages) 返回的 (kind, payload) 生成器。"""
    def stream(self, messages, *, tools=None, temperature=0.4, max_tokens=1200, on_empty_retry=None, observer=None):
        return handler(messages)
    monkeypatch.setattr(LLMClient, "chat_stream", stream)


def _done(content: str, reasoning: str = "", tool_calls=None) -> tuple[str, dict]:
    return ("done", {
        "content": content,
        "reasoning": reasoning,
        "tool_calls": tool_calls or [],
        "model": "fake",
        "finish_reason": "stop",
    })


# ---------------------------------------------------------------- 1) 流式增量落库
def test_streaming_deltas_visible_before_round_end(client, h_admin1, app, tmp_path, monkeypatch, fake_remote):
    """模拟重启：模型仍在生成时，reasoning / 正文已经能从事件读到；整轮结束同一事件补全、不重复。"""
    goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="流式增量项目")
    fake_remote.dirs.add("/data/ref-project")
    app.state.settings.llm_agents_enabled = True
    snapshots: list[list[dict]] = []

    def handler(messages):
        yield "reasoning", "先看看目录。"
        yield "text", "我先检查"
        with app.state.session_factory() as db:
            rows = db.scalars(
                select(ExperimentAgentEvent)
                .where(ExperimentAgentEvent.experiment_id == exp_id)
                .order_by(ExperimentAgentEvent.seq)
            ).all()
            snapshots.append([
                {"type": r.type, "content": (r.data or {}).get("content"), "partial": (r.data or {}).get("partial")}
                for r in rows if r.type in ("reasoning", "assistant")
            ])
        yield "text", "工作目录。"
        yield _done("我先检查工作目录。", "先看看目录。")

    _fake_stream(monkeypatch, handler)
    try:
        with app.state.session_factory() as db:
            goal = db.get(Goal, goal_id)
            exp = db.get(Experiment, exp_id)
            result, run = experiment_workspace_agent(
                db, goal, exp, idea=DISPATCH_IDEA, settings=app.state.settings, transport=None,
            )
            db.commit()
    finally:
        app.state.settings.llm_agents_enabled = False

    assert result is not None and run is not None and run.status == "ok"
    # 轮次尚未结束时事件已可见：reasoning 与正文都是 partial，内容可还原到最后一段
    first = snapshots[0]
    assert [e["type"] for e in first] == ["reasoning", "assistant"]
    assert first[0]["content"] == "先看看目录。" and first[0]["partial"] is True
    assert first[1]["content"] == "我先检查" and first[1]["partial"] is True

    events = _events(app, exp_id)
    reasoning = [e for e in events if e.type == "reasoning"]
    assistant = [e for e in events if e.type == "assistant"]
    # 同一轮只保留一条事件：整轮结束补全而不是重复追加
    assert [e.data["content"] for e in reasoning] == ["先看看目录。"]
    assert [e.data["content"] for e in assistant] == ["我先检查工作目录。"]
    assert all((e.data or {}).get("partial") is False for e in reasoning + assistant)
    trace = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    partial_flags = [ev["partial"] for ev in trace["events"] if ev["type"] in ("reasoning", "assistant")]
    assert partial_flags == [False, False]


# ---------------------------------------------------------------- 2) running 会话重新投递续跑
def test_resume_dispatches_running_session(client, h_admin1, app, tmp_path):
    goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="续跑投递项目", launch_state=None)
    _seed_session(app, goal_id, exp_id, status="running")

    dispatched: list[int] = []
    stats = experiment_trace.resume_interrupted_sessions(
        app.state.session_factory, settings=app.state.settings, dispatch=dispatched.append,
    )
    assert stats["scanned"] == 1 and stats["resumed"] == 1 and stats["interrupted"] == 0
    assert dispatched == [exp_id]

    row = _session(app, exp_id)
    assert row.status == "resuming"
    trace = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    assert trace["status"] == "resuming" and trace["active"] is True and trace["resuming"] is True


def test_resume_skips_session_already_resuming(client, h_admin1, app, tmp_path):
    goal_id, exp_id, _ = _create_exp(app, client, h_admin1, name="续跑防重项目", launch_state=None)
    _seed_session(app, goal_id, exp_id, status="running")

    entered = threading.Event()
    release = threading.Event()

    def blocking_dispatch(experiment_id: int) -> None:
        entered.set()
        assert release.wait(15)

    worker = threading.Thread(
        target=experiment_trace.resume_interrupted_sessions,
        args=(app.state.session_factory,),
        kwargs={"settings": app.state.settings, "dispatch": blocking_dispatch},
    )
    worker.start()
    try:
        assert entered.wait(10), "resume dispatch did not start"
        second: list[int] = []
        stats = experiment_trace.resume_interrupted_sessions(
            app.state.session_factory, settings=app.state.settings, dispatch=second.append,
        )
        assert stats["resumed"] == 0 and stats["skipped"] == 1
        assert second == []
    finally:
        release.set()
        worker.join(20)
    assert not worker.is_alive()
    assert _session(app, exp_id).status == "resuming"


# ---------------------------------------------------------------- 3) 续跑注入历史工具结果且不重复执行
def test_resume_replays_completed_tools_without_reexecuting(client, h_admin1, app, tmp_path, monkeypatch, fake_remote):
    goal_id, exp_id, remote_dir = _create_exp(app, client, h_admin1, name="续跑恢复项目", launch_state=None)
    fake_remote.dirs.add("/data/ref-project")
    _seed_session(
        app, goal_id, exp_id, status="running",
        system_prompt="SYS-RESUME", user_prompt="USER-RESUME",
    )
    _seed_event(app, exp_id, "user", content="实验 #1 · 方向 剪枝 · 唯一改动 剪掉 20% 通道", status="sent")
    _seed_event(app, exp_id, "assistant", content="先写入 hello.txt")
    _seed_event(app, exp_id, "tool_call", call_id="tc-1", name="write_file", args={
        "path": "hello.txt", "content": "hi\n", "purpose": "新建文件",
    })
    _seed_event(app, exp_id, "tool_result", call_id="tc-1", name="write_file", ok=True, output="已写入 hello.txt（3 字节）")
    # 中断前发出的工具调用没有结果：结果未知，不能重复执行
    _seed_event(app, exp_id, "tool_call", call_id="tc-2", name="run_bash", args={"command": "ls", "purpose": "查看目录"})
    _seed_event(app, exp_id, "user", content="顺便改一下配置", status="queued")

    seen: list[list[dict]] = []

    def handler(messages):
        seen.append(messages)
        yield _done("已基于已有结果继续完成。")

    _fake_stream(monkeypatch, handler)
    app.state.settings.llm_agents_enabled = True
    try:
        with app.state.session_factory() as db:
            goal = db.get(Goal, goal_id)
            exp = db.get(Experiment, exp_id)
            result, run = experiment_workspace_agent(
                db, goal, exp, idea=DISPATCH_IDEA, settings=app.state.settings, transport=None, resume=True,
            )
            db.commit()
    finally:
        app.state.settings.llm_agents_enabled = False

    assert result is not None and run is not None and run.status == "ok"
    assert result["summary"] == "已基于已有结果继续完成。"
    assert "hello.txt" in result["files"]

    sent = seen[0]
    assert sent[0] == {"role": "system", "content": "SYS-RESUME"}
    assert sent[1] == {"role": "user", "content": "USER-RESUME"}
    tools_msgs = {m["tool_call_id"]: m for m in sent if m.get("role") == "tool"}
    assert set(tools_msgs) == {"tc-1", "tc-2"}
    assert "已写入 hello.txt" in tools_msgs["tc-1"]["content"]
    assert "结果未知" in tools_msgs["tc-2"]["content"]
    tool_ids = [
        tc["id"] for m in sent if m.get("role") == "assistant" for tc in (m.get("tool_calls") or [])
    ]
    assert tool_ids == ["tc-1", "tc-2"]
    assert any("服务重启导致上一轮中断" in str(m.get("content") or "") for m in sent)
    assert any(str(m.get("content") or "") == "用户补充消息：顺便改一下配置" for m in sent)
    # 已完成的工具不再执行：远端没有收到新的写入 / 命令
    assert ("write_file", f"{remote_dir}/hello.txt") not in fake_remote.calls
    assert not any(call[0] == "run" for call in fake_remote.calls)

    events = _events(app, exp_id)
    # 原始 assistant 文本未被重复追加（只有历史那条 + 本轮新回复）
    texts = [e.data["content"] for e in events if e.type == "assistant"]
    assert texts == ["先写入 hello.txt", "已基于已有结果继续完成。"]
    resume_events = [
        e for e in events if e.type == "status" and (e.data or {}).get("meta", {}).get("kind") == "resume"
    ]
    assert len(resume_events) == 1
    assert resume_events[0].data["meta"]["restored_calls"] == 2
    assert resume_events[0].data["meta"]["queued_messages"] == 1
    queued = [e for e in events if e.type == "user" and (e.data or {}).get("content") == "顺便改一下配置"]
    assert [e.data["status"] for e in queued] == ["sent"]

    row = _session(app, exp_id)
    assert row.status == "done" and row.runtime.get("resumed") is True


# ---------------------------------------------------------------- 4) 实验已中断：收尾 + 排队消息过期
def test_resume_marks_interrupted_experiment_and_expires_queued(client, h_admin1, app):
    goal_id, exp_id, _ = _create_exp(
        app, client, h_admin1, name="已中断续跑项目",
        state="interrupted", launch_state="preparing",
        note="服务重启：实验尚未提交（Agent 正在准备工作区），本次实验未启动；可在实验报告里重派",
    )
    _seed_session(app, goal_id, exp_id, status="running")
    _seed_event(app, exp_id, "user", content="重启前的补充要求", status="queued")

    dispatched: list[int] = []
    stats = experiment_trace.resume_interrupted_sessions(
        app.state.session_factory, settings=app.state.settings, dispatch=dispatched.append,
    )
    assert dispatched == []
    assert stats["scanned"] == 1 and stats["resumed"] == 0 and stats["interrupted"] == 1
    assert stats["expired_messages"] == 1

    row = _session(app, exp_id)
    assert row.status == "interrupted" and row.finished_at is not None
    assert "不再续跑" in row.summary and "未启动" in row.summary
    events = _events(app, exp_id)
    assert any(e.type == "status" and "不再续跑" in e.data["content"] for e in events)
    expired = [e for e in events if e.type == "user"]
    assert [e.data["status"] for e in expired] == ["expired"]
    assert any(e.type == "status" and e.data.get("meta", {}).get("kind") == "queued_expired" for e in events)

    trace = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1).json()
    assert trace["status"] == "interrupted" and trace["active"] is False and trace["resuming"] is False

    # 幂等：已收尾的会话不会被重复处理
    with app.state.session_factory() as db:
        assert experiment_trace.reconcile_interrupted_sessions(db) == 0


# ---------------------------------------------------------------- 5) 续跑前 Agent 未启用时安全收尾
def test_resume_worker_skips_when_agent_disabled(client, h_admin1, app, tmp_path):
    goal_id, exp_id, _ = _create_exp(
        app, client, h_admin1, name="\u672a\u542f\u7528\u7eed\u8dd1\u9879\u76ee", launch_state=None,
    )
    _seed_session(app, goal_id, exp_id, status="resuming")

    app.state.settings.llm_agents_enabled = False
    experiment_trace._resume_worker(app.state.session_factory, exp_id, app.state.settings, None)

    row = _session(app, exp_id)
    assert row.status == "interrupted" and row.finished_at is not None
    assert "\u672a\u542f\u7528" in row.summary
    events = _events(app, exp_id)
    assert any(e.type == "status" and e.data.get("meta", {}).get("kind") == "resume_skipped" for e in events)


# ---------------------------------------------------------------- 6) 续跑完成后按 decision 提交训练 / 收口实验
def test_resume_worker_submits_training_after_decision(client, h_admin1, app, monkeypatch):
    from app.models import CoordinatorNotice
    from app.services import agent as agent_svc, remote_exec, sim

    goal_id, exp_id, remote_dir = _create_exp(
        app, client, h_admin1, name="续跑提交项目", launch_state="preparing",
    )
    _seed_session(app, goal_id, exp_id, status="running")
    resumed_flags: list[bool] = []

    def fake_agent(db, goal, exp, *, idea, settings, transport=None, resume=False, **kwargs):
        resumed_flags.append(bool(resume))
        experiment_trace.finish_session(
            db, exp.id, status="done", summary="已续跑并确认可训练。", error="", context={},
        )
        return {
            "serial": exp.serial, "summary": "已续跑并确认可训练。", "files": ["config.yaml"],
            "rounds": 1, "decision": "submit", "note": "学习率已调整", "reason": "",
        }, None

    monkeypatch.setattr(agent_svc, "experiment_workspace_agent", fake_agent)
    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a: True)
    monkeypatch.setattr(remote_exec, "submit_remote_job", lambda *a, **kw: True)

    # 模拟启动顺序：先实验对账（保留可续跑的实验），再会话对账 + 续跑
    with app.state.session_factory() as db:
        stats = sim.reconcile_experiments_on_startup(db, settings=app.state.settings)
        assert stats["unstarted"] == 0
        assert experiment_trace.reconcile_interrupted_sessions(db) == 0

    res = experiment_trace.resume_interrupted_sessions(
        app.state.session_factory, settings=app.state.settings,
        dispatch=lambda eid: experiment_trace._resume_worker(
            app.state.session_factory, eid, app.state.settings, None,
        ),
    )
    assert res["resumed"] == 1 and resumed_flags == [True]

    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        assert exp.state == "running" and exp.launch_state == "submitted"
        assert exp.workspace_note == "已续跑并确认可训练。"
        assert "实验工作目录" in (exp.prompt_snapshot or "")
        notices = db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == goal_id)).all()
        assert any("【准备完成】" in n.text and "已提交远端训练" in n.text for n in notices)


def test_resume_worker_aborts_experiment_when_agent_disabled(client, h_admin1, app):
    from app.models import CoordinatorNotice

    goal_id, exp_id, _ = _create_exp(
        app, client, h_admin1, name="续跑未启用项目", launch_state="preparing",
    )
    _seed_session(app, goal_id, exp_id, status="resuming")
    app.state.settings.llm_agents_enabled = False
    experiment_trace._resume_worker(app.state.session_factory, exp_id, app.state.settings, None)

    row = _session(app, exp_id)
    assert row.status == "interrupted" and "未启用" in row.summary
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        assert exp.state == "interrupted" and exp.launch_state == "aborted"
        assert "准备阶段放弃" in (exp.note or "")
        notices = db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == goal_id)).all()
        assert any("【准备失败】" in n.text for n in notices)


def test_resume_worker_aborts_experiment_when_agent_decides_abort(client, h_admin1, app, monkeypatch):
    from app.models import CoordinatorNotice
    from app.services import agent as agent_svc

    goal_id, exp_id, _ = _create_exp(
        app, client, h_admin1, name="续跑放弃项目", launch_state="preparing",
    )
    _seed_session(app, goal_id, exp_id, status="resuming")

    def fake_agent(db, goal, exp, *, idea, settings, transport=None, resume=False, **kwargs):
        experiment_trace.finish_session(
            db, exp.id, status="done", summary="放弃本次准备：依赖缺失", error="", context={},
        )
        return {
            "serial": exp.serial, "summary": "放弃本次准备：依赖缺失", "files": [], "rounds": 1,
            "decision": "abort", "note": "", "reason": "依赖缺失，无法验证",
        }, None

    monkeypatch.setattr(agent_svc, "experiment_workspace_agent", fake_agent)
    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a: True)
    experiment_trace._resume_worker(app.state.session_factory, exp_id, app.state.settings, None)

    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        assert exp.state == "interrupted" and exp.launch_state == "aborted"
        assert "依赖缺失，无法验证" in (exp.note or "")
        notices = db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == goal_id)).all()
        assert any("【准备失败】" in n.text for n in notices)


# ---------------------------------------------------------------- 7) 续跑失败后压缩上下文并再次续跑
def test_resume_worker_retries_after_compact_when_first_resume_fails(client, h_admin1, app, monkeypatch):
    """续跑首次失败（如空内容/截断）：恢复会话为 running 并登记强制压缩，再续跑一次；成功则正常提交。"""
    from app.services import agent as agent_svc, remote_exec

    goal_id, exp_id, _ = _create_exp(
        app, client, h_admin1, name="续跑重试项目", launch_state="preparing",
    )
    _seed_session(app, goal_id, exp_id, status="resuming")
    calls: list[bool] = []

    def fake_agent(db, goal, exp, *, idea, settings, transport=None, resume=False, **kwargs):
        calls.append(bool(resume))
        if len(calls) == 1:
            experiment_trace.finish_session(
                db, exp.id, status="error", summary="", error="模型返回了空内容：输出被截断", context={},
            )
            return None, type("Run", (), {"error": "模型返回了空内容：输出被截断"})()
        experiment_trace.finish_session(
            db, exp.id, status="done", summary="二次续跑成功。", error="", context={},
        )
        return {
            "serial": exp.serial, "summary": "二次续跑成功。", "files": [],
            "rounds": 1, "decision": "submit", "note": "已调整", "reason": "",
        }, None

    monkeypatch.setattr(agent_svc, "experiment_workspace_agent", fake_agent)
    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a: True)
    monkeypatch.setattr(remote_exec, "submit_remote_job", lambda *a, **kw: True)
    experiment_trace._resume_worker(app.state.session_factory, exp_id, app.state.settings, None)

    assert calls == [True, True]
    events = _events(app, exp_id)
    assert any(e.type == "status" and (e.data or {}).get("meta", {}).get("kind") == "resume_retry" for e in events)
    # 二次续跑前登记的强制压缩请求在第二轮开头会被领取并执行（compaction 事件存在或至少 compact_request 已 claim）
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        assert exp.state == "running" and exp.launch_state == "submitted"
        assert exp.workspace_note == "二次续跑成功。"


def test_resume_worker_aborts_after_second_resume_failure(client, h_admin1, app, monkeypatch):
    """续跑两次都失败：最终按准备失败中断并通知协调者。"""
    from app.models import CoordinatorNotice
    from app.services import agent as agent_svc

    goal_id, exp_id, _ = _create_exp(
        app, client, h_admin1, name="续跑两次失败项目", launch_state="preparing",
    )
    _seed_session(app, goal_id, exp_id, status="resuming")
    calls: list[int] = []

    def fake_agent(db, goal, exp, *, idea, settings, transport=None, resume=False, **kwargs):
        calls.append(1)
        experiment_trace.finish_session(
            db, exp.id, status="error", summary="", error="模型返回了空内容：输出被截断", context={},
        )
        return None, type("Run", (), {"error": "模型返回了空内容：输出被截断"})()

    monkeypatch.setattr(agent_svc, "experiment_workspace_agent", fake_agent)
    monkeypatch.setattr(agent_svc, "sim_agent_ready", lambda *a: True)
    experiment_trace._resume_worker(app.state.session_factory, exp_id, app.state.settings, None)

    assert len(calls) == 2
    row = _session(app, exp_id)
    # 第二次失败时会话由 agent 自身以 error 收尾（携带错误），实验按准备失败中断
    assert row.status in ("interrupted", "error")
    assert "空内容" in (row.error or row.summary or "") or "续跑失败" in (row.summary or "")
    with app.state.session_factory() as db:
        exp = db.get(Experiment, exp_id)
        assert exp.state == "interrupted" and exp.launch_state == "aborted"
        assert "准备阶段放弃" in (exp.note or "")
        notices = db.scalars(select(CoordinatorNotice).where(CoordinatorNotice.goal_id == goal_id)).all()
        assert any("【准备失败】" in n.text for n in notices)
