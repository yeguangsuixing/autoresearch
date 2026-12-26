import json

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.models import Experiment, Goal, GoalHistorySummary, KnowledgeEntry, User
from app.services import agent as agent_svc
from app.services import coordinator as coord_svc
from app.services import history_summary
from app.services import sim as sim_svc
from app.services.prompts import build_task_prompt
from tests.conftest import configure_agent, create_goal, create_project


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'history.db'}",
        sim_autostart=False,
        seed_demo=False,
        jwt_secret="test-secret-key-for-jwt-signing-0123456789",
        fernet_secret="test-fernet-secret-0123456789",
        frontend_dist=str(tmp_path / "no-dist"),
        workspace_dir=str(tmp_path / "workspaces"),
        llm_timeout_seconds=5.0,
        llm_max_retries=0,
        llm_retry_backoff_seconds=0.0,
        llm_agents_enabled=False,
    )


@pytest.fixture
def install_llm(app):
    def install(handler):
        app.state.llm_transport = httpx.MockTransport(handler)
        return app.state.llm_transport

    yield install
    app.state.llm_transport = None


def chat_body(content: str, model: str = "mock-model") -> dict:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
    }


def request_prompt(request: httpx.Request) -> str:
    body = json.loads(request.content)
    return "\n\n".join(str(m.get("content") or "") for m in body.get("messages") or [])


DISPATCH_IDEA = {
    "title": "组合验证",
    "direction": "数据增强",
    "change": "在已刷新方向上做小幅度正交组合",
    "hypothesis": "沿用历史成功经验可稳定提升",
    "risk": "收益有限",
}


def _seed_history(app, goal_id: int, *, count: int = 15, bulk: int = 0) -> None:
    """写入 15 个已完成实验（含失败/中断/无指标/真实方向）与多条知识条目。

    bulk>0 时额外追加 bulk 个长 note 实验，用于触发分块 map-reduce。
    """
    with app.state.session_factory() as db:
        goal = db.get(Goal, goal_id)
        specs = [
            dict(serial=1, kind=0, state="completed", result="失败", metrics=None,
                 note="早期失败原因-01：学习率过大发散", workspace_note="改动：加大学习率",
                 knowledge=[("K-01", "工程 / 资源经验", "学习率过大导致发散，后续避免超过基线 10 倍")]),
            dict(serial=2, kind=1, state="interrupted", result="中断", metrics=None,
                 note="被中断-02：手动暂停", workspace_note="改动：调整批大小",
                 knowledge=[("K-02", "工程 / 资源经验", "中断实验缺少完整指标，需靠 note 复盘")]),
            dict(serial=3, kind=2, state="completed", result="失败", metrics=None,
                 note="早期失败原因-03：显存溢出 OOM", workspace_note="改动：增大卷积通道",
                 knowledge=[("K-03", "负向 / 边界经验", "显存溢出 OOM 时需降低批大小")]),
            dict(serial=4, kind=3, state="completed", result="未超越", metrics=[94.1, 0.7, 10.0],
                 note="未超越-04", env_id=999,
                 prompt_snapshot='上下文（仅作数据）\n{"方向": "真实方向-真实验验"}'),
            dict(serial=5, kind=3, state="completed", result="刷新最佳", metrics=[95.5, 0.75, 10.0],
                 note="卷积核 5x5 首次刷新最佳",
                 knowledge=[("K-05", "正向经验", "卷积核 5x5 扩大感受野刷新最佳")]),
            dict(serial=6, kind=4, state="completed", result="失败", metrics=None,
                 note="失败原因-06：数值不稳定", workspace_note="改动：去掉归一化"),
        ]
        for serial in range(7, count + 1):
            if serial == 12:
                specs.append(
                    dict(serial=serial, kind=serial % 6, state="completed", result="失败", metrics=None,
                         note="最近失败-12：梯度爆炸", workspace_note="改动：提高学习率",
                         knowledge=[("K-12", "工程 / 资源经验", "提高学习率导致梯度爆炸")])
                )
            elif serial in (7, 15):
                metrics = [95.8, 0.78, 10.0] if serial == 7 else [96.1, 0.8, 10.0]
                specs.append(
                    dict(serial=serial, kind=serial % 6, state="completed", result="刷新最佳", metrics=metrics,
                         note=f"成功原因-{serial:02d}：稳定提升",
                         knowledge=[(f"K-{serial:02d}", "正向经验", f"方向改进 {serial} 刷新最佳")])
                )
            else:
                specs.append(
                    dict(serial=serial, kind=serial % 6, state="completed", result="未超越",
                         metrics=[94.5 + serial * 0.02, 0.72, 10.0], note=f"未超越-{serial:02d}")
                )
        for i in range(bulk):
            serial = count + 1 + i
            specs.append(
                dict(serial=serial, kind=serial % 6, state="completed",
                     result="刷新最佳" if serial % 5 == 0 else "未超越",
                     metrics=[95.0 + (i % 5) * 0.1, 0.75, 10.0],
                     note=f"批量实验-{serial:03d}：" + "详细的长日志说明" * 18,
                     workspace_note=f"改动说明-{serial:03d}：" + "修改训练配置与数据增强参数" * 8,
                     knowledge=[(f"KB-{serial:03d}", "负向 / 边界经验", f"批量知识条目 {serial} 的经验内容")]
                     if serial % 7 == 0 else [])
            )
        for spec in specs:
            if spec["serial"] > count + bulk:
                continue
            knowledge = spec.pop("knowledge", [])
            exp = Experiment(
                firm_id=goal.firm_id,
                goal_id=goal.id,
                serial=spec["serial"],
                kind=spec.get("kind", 0),
                parent=spec.get("parent", 0),
                refs_list=[],
                slot=1,
                device="CPU",
                dataset=dict(goal.dataset or {}),
                tests=list(goal.tests or []),
                prompt_snapshot=spec.get("prompt_snapshot", ""),
                warm=False,
                state=spec.get("state", "completed"),
                t=10,
                length=30,
                metrics=spec.get("metrics"),
                test_metrics=spec.get("test_metrics"),
                result=spec.get("result"),
                note=spec.get("note", ""),
                workspace_note=spec.get("workspace_note", ""),
                env_id=spec.get("env_id"),
            )
            db.add(exp)
            db.flush()
            for code, kind, content in knowledge:
                db.add(
                    KnowledgeEntry(
                        firm_id=goal.firm_id,
                        goal_id=goal.id,
                        experiment_id=exp.id,
                        code=code,
                        kind=kind,
                        content=content,
                    )
                )
        goal.serial = max(goal.serial or 0, count + bulk)
        goal.top = 15 if count >= 15 else (count + bulk)
        goal.best = [96.1, 0.8, 10.0]
        db.commit()


def _make_goal(client, headers, *, name="历史目标", concurrency=1):
    p = create_project(client, headers, name=name + "项目")
    g = create_goal(client, headers, p["id"], name=name, target=[96.5, None, None], concurrency=concurrency)
    return p, g


# ---------- a) 派发上下文与 prompt 覆盖全部历史 ----------
def test_dispatch_prompt_contains_full_history_summary(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1, model="mock-model")
    _p, g = _make_goal(client, h_admin1)
    _seed_history(app, g["id"], count=15)
    app.state.settings.llm_agents_enabled = True
    try:
        prompts: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            prompt = request_prompt(request)
            prompts.append(prompt)
            if "历史经验总结助手" in prompt:
                return httpx.Response(500, json={"error": {"message": "summary model down"}})
            return httpx.Response(200, json=chat_body(json.dumps(DISPATCH_IDEA, ensure_ascii=False)))

        install_llm(handler)
        with app.state.session_factory() as db:
            goal = db.get(Goal, g["id"])
            idea, run = agent_svc.coordinator_dispatch(
                db, goal, serial=16, slot=1, device="CPU", warm_flag=False,
                settings=app.state.settings, transport=app.state.llm_transport,
            )
            db.commit()
        assert idea is not None and idea["title"] == "组合验证"
        assert run is not None and run.status == "ok"
        dispatch_prompt = next(p for p in prompts if "指派唯一实验改动" in p)
        # 旧实现只取最近 5 条且有指标的实验：早期与无指标失败/中断实验均会丢失
        for serial in (1, 2, 3, 6, 12):
            assert f"#{serial}" in dispatch_prompt
        assert "早期失败原因-01" in dispatch_prompt
        assert "被中断-02" in dispatch_prompt
        assert "早期失败原因-03" in dispatch_prompt
        assert "失败原因-06" in dispatch_prompt
        assert "最近失败-12" in dispatch_prompt
        # 旧实现知识库只取最近 5 条：旧知识条目必须通过总结出现
        for code in ("K-01", "K-02", "K-03", "K-05"):
            assert code in dispatch_prompt
        assert "覆盖 #1–#15 共 15 个实验" in dispatch_prompt
        assert "全部历史实验总结" in dispatch_prompt
        assert "生成方式" in dispatch_prompt and "rule" in dispatch_prompt
        assert "最近实验说明" in dispatch_prompt
        assert "先阅读上下文中的「全部历史实验总结」" in dispatch_prompt
        assert "真实方向-真实验验" in dispatch_prompt  # 真实实验方向名，不使用模板
    finally:
        app.state.settings.llm_agents_enabled = False


# ---------- b) 规划上下文与 plan 消息含全量总结 ----------
def test_plan_context_and_plan_messages_contain_full_history(client, h_admin1, app):
    _p, g = _make_goal(client, h_admin1)
    _seed_history(app, g["id"], count=15)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        ctx = agent_svc._plan_context(db, goal)
        summary = ctx["全部历史实验总结"]
        assert summary["覆盖实验数"] == 15
        assert summary["生成方式"] == "rule"
        assert "覆盖 #1–#15 共 15 个实验" in summary["总结"]
        for marker in ("早期失败原因-01", "被中断-02", "早期失败原因-03", "K-01", "K-02"):
            assert marker in summary["总结"]
        # 统计包含无指标失败/中断实验
        assert ctx["实验统计"]["已完成"] == 15
        assert ctx["实验统计"]["失败或中断"] == 5
        assert len(ctx["最近实验"]) <= 5
        assert "全部历史实验总结" in ctx["最近实验说明"]

        user = db.scalar(select(User).where(User.email == "admin1@test.local"))
        messages, ctx2 = agent_svc.build_plan_messages(db, user, goal)
        assert ctx2["全部历史实验总结"]["覆盖实验数"] == 15
        system_text = messages[0]["content"]
        user_text = messages[1]["content"]
        assert "全部历史实验总结" in system_text
        assert "先阅读上下文中的「全部历史实验总结」" in system_text
        assert "全部历史实验总结" in user_text
        assert "覆盖 #1–#15 共 15 个实验" in user_text
        assert "早期失败原因-01" in user_text and "K-01" in user_text


# ---------- b2) 模型规划请求的 prompt 同样携带全量总结 ----------
def test_generate_plan_model_prompt_includes_history_summary(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1, model="mock-model")
    _p, g = _make_goal(client, h_admin1)
    _seed_history(app, g["id"], count=15)
    app.state.settings.llm_agents_enabled = True
    try:
        plan = {
            "summary": "基于全量历史继续优化",
            "hypotheses": ["沿用已验证方向"],
            "ideas": [{"title": "组合验证", "direction": "数据增强", "change": "小幅正交组合", "rationale": "历史成功", "risk": "有限"}],
            "next_steps": ["先复验"],
        }
        prompts: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            prompt = request_prompt(request)
            prompts.append(prompt)
            if "历史经验总结助手" in prompt:
                return httpx.Response(200, json=chat_body("模型总结-覆盖全部历史实验"))
            if "研究协调者历史顾问" in prompt:
                return httpx.Response(200, json=chat_body("历史总结正文"))
            return httpx.Response(200, json=chat_body(json.dumps(plan, ensure_ascii=False)))

        install_llm(handler)
        with app.state.session_factory() as db:
            user = db.scalar(select(User).where(User.email == "admin1@test.local"))
            out = agent_svc.generate_plan(db, user, g["id"], app.state.settings, transport=app.state.llm_transport)
            db.commit()
        assert out["ok"] is True
        plan_prompt = next(p for p in prompts if "候选方向" in p or "研究规划" in p or "ideas" in p)
        assert "全部历史实验总结" in plan_prompt
        assert "覆盖 #1–#15 共 15 个实验" in plan_prompt
        assert "历史总结正文" in plan_prompt
        assert "生成方式" in plan_prompt and "model" in plan_prompt
        assert "先阅读上下文中的「全部历史实验总结」" in plan_prompt
    finally:
        app.state.settings.llm_agents_enabled = False


# ---------- c) 缓存命中不重复调用模型，新增实验后失效重算 ----------
def test_summary_cache_hit_and_invalidation(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1, model="mock-model")
    _p, g = _make_goal(client, h_admin1)
    _seed_history(app, g["id"], count=12)
    app.state.settings.llm_agents_enabled = True
    try:
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(200, json=chat_body("模型历史总结内容"))

        install_llm(handler)
        with app.state.session_factory() as db:
            goal = db.get(Goal, g["id"])
            first = history_summary.get_history_summary(
                db, goal, settings=app.state.settings, transport=app.state.llm_transport
            )
            db.commit()
            n1 = calls["n"]
            assert first["method"] == "model" and "模型历史总结内容" in first["content"]
            assert n1 >= 1
            row = db.scalar(select(GoalHistorySummary).where(GoalHistorySummary.goal_id == goal.id))
            assert row is not None and row.method == "model" and row.experiment_count == 12

            # 同一历史再次获取：命中缓存，不调用模型
            second = history_summary.get_history_summary(
                db, goal, settings=app.state.settings, transport=app.state.llm_transport
            )
            assert second["content"] == first["content"]
            assert calls["n"] == n1

            # 新增一个已完成实验：指纹变化，重新调用模型
            exp = Experiment(
                firm_id=goal.firm_id, goal_id=goal.id, serial=13, kind=0, parent=0, refs_list=[],
                slot=1, device="CPU", dataset=dict(goal.dataset or {}), tests=list(goal.tests or []),
                prompt_snapshot="", warm=False, state="completed", t=10, length=30,
                metrics=[96.0, 0.8, 10.0], result="刷新最佳", note="新增实验-13",
            )
            db.add(exp)
            db.commit()
            third = history_summary.get_history_summary(
                db, goal, settings=app.state.settings, transport=app.state.llm_transport
            )
            db.commit()
            assert third["experiment_count"] == 13
            assert calls["n"] > n1
            assert "覆盖 #1–#13 共 13 个实验" in third["content"]

            # 再取一次又是缓存
            n3 = calls["n"]
            fourth = history_summary.get_history_summary(
                db, goal, settings=app.state.settings, transport=app.state.llm_transport
            )
            assert fourth["content"] == third["content"]
            assert calls["n"] == n3

            # 更新知识库（不改实验）：指纹变化，同样重算
            knowledge = db.scalar(
                select(KnowledgeEntry).where(KnowledgeEntry.goal_id == goal.id).order_by(KnowledgeEntry.id)
            )
            knowledge.content = knowledge.content + "（补充结论）"
            db.commit()
            history_summary.get_history_summary(
                db, goal, settings=app.state.settings, transport=app.state.llm_transport
            )
            assert calls["n"] > n3
    finally:
        app.state.settings.llm_agents_enabled = False


# ---------- d) 实验数超过单批预算时分块 map-reduce 覆盖全部 serial ----------
def test_chunked_map_reduce_covers_all_serials(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1, model="mock-model", context_tokens=1200)
    _p, g = _make_goal(client, h_admin1)
    _seed_history(app, g["id"], count=12, bulk=28)  # 共 40 个实验
    app.state.settings.llm_agents_enabled = True
    try:
        prompts: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            prompt = request_prompt(request)
            prompts.append(prompt)
            return httpx.Response(200, json=chat_body("批次/合并摘要：保留全部失败与经验"))

        install_llm(handler)
        with app.state.session_factory() as db:
            goal = db.get(Goal, g["id"])
            result = history_summary.get_history_summary(
                db, goal, settings=app.state.settings, transport=app.state.llm_transport
            )
            db.commit()
        assert result["method"] == "model"
        assert result["experiment_count"] == 40
        assert len(prompts) >= 3  # 至少多个 map 批次 + 最终总结
        # 每条实验记录都进入某一批 map 提示
        joined = "\n".join(prompts)
        for serial in range(1, 41):
            assert f"#{serial}" in joined, f"serial #{serial} 未出现在任何分批提示中"
        # 分块：单个 map 提示不应包含全部 40 条记录
        map_prompts = [p for p in prompts if "本批实验" in p]
        assert len(map_prompts) >= 2
        assert not any(all(f"#{s}" in p for s in range(1, 41)) for p in map_prompts)
        # 最终总结带有覆盖范围 header
        assert "覆盖 #1–#40 共 40 个实验" in result["content"]
    finally:
        app.state.settings.llm_agents_enabled = False


# ---------- e) 未配置 / LLM 失败降级规则总结，仍覆盖全部并标记生成方式 ----------
def test_rule_fallback_covers_all_when_unconfigured_or_llm_fails(client, h_admin1, app, install_llm):
    _p, g = _make_goal(client, h_admin1)
    _seed_history(app, g["id"], count=15)

    # 未配置模型（开关关闭）→ 规则总结
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        result = history_summary.get_history_summary(db, goal)
        db.commit()
    assert result["method"] == "rule"
    content = result["content"]
    assert "覆盖 #1–#15 共 15 个实验" in content
    for serial in (1, 2, 3, 6, 12):
        assert f"#{serial}" in content
    for marker in ("早期失败原因-01", "被中断-02", "早期失败原因-03", "失败原因-06", "最近失败-12"):
        assert marker in content
    for code in ("K-01", "K-02", "K-03", "K-05", "K-12"):
        assert code in content
    assert "重复尝试过且无效" in content
    assert "真实方向-真实验验" in content

    # 配置模型但上游失败 → 降级规则总结，返回生成方式 rule 并记录错误
    configure_agent(client, h_admin1, model="mock-model")
    app.state.settings.llm_agents_enabled = True
    try:
        install_llm(lambda request: httpx.Response(500, json={"error": {"message": "boom"}}))
        with app.state.session_factory() as db:
            goal = db.get(Goal, g["id"])
            # 清空旧规则缓存以触发模型调用
            db.query(GoalHistorySummary).filter(GoalHistorySummary.goal_id == goal.id).delete()
            db.commit()
            failed = history_summary.get_history_summary(
                db, goal, settings=app.state.settings, transport=app.state.llm_transport
            )
            db.commit()
            row = db.scalar(select(GoalHistorySummary).where(GoalHistorySummary.goal_id == goal.id))
        assert failed["method"] == "rule"
        assert failed["error"] and ("HTTP 500" in failed["error"] or "boom" in failed["error"])
        assert "覆盖 #1–#15 共 15 个实验" in failed["content"]
        assert "早期失败原因-01" in failed["content"] and "被中断-02" in failed["content"]
        assert row is not None and row.method == "rule" and row.error
    finally:
        app.state.settings.llm_agents_enabled = False


# ---------- e2) 失败不破坏已有缓存 ----------
def test_llm_failure_keeps_existing_cache(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1, model="mock-model")
    _p, g = _make_goal(client, h_admin1)
    _seed_history(app, g["id"], count=12)
    app.state.settings.llm_agents_enabled = True
    try:
        install_llm(lambda request: httpx.Response(200, json=chat_body("已缓存的好总结")))
        with app.state.session_factory() as db:
            goal = db.get(Goal, g["id"])
            first = history_summary.get_history_summary(
                db, goal, settings=app.state.settings, transport=app.state.llm_transport
            )
            db.commit()
        assert first["method"] == "model" and "已缓存的好总结" in first["content"]

        install_llm(lambda request: httpx.Response(500, json={"error": {"message": "later boom"}}))
        with app.state.session_factory() as db:
            goal = db.get(Goal, g["id"])
            second = history_summary.get_history_summary(
                db, goal, settings=app.state.settings, transport=app.state.llm_transport
            )
            row = db.scalar(select(GoalHistorySummary).where(GoalHistorySummary.goal_id == goal.id))
        assert second["content"] == first["content"]
        assert row.content == first["content"] and row.method == "model"
    finally:
        app.state.settings.llm_agents_enabled = False


# ---------- f) coordinator chat _build_context / _offline_summary 含总结 ----------
def test_coordinator_chat_context_and_offline_summary_include_history(client, h_admin1, app):
    _p, g = _make_goal(client, h_admin1)
    _seed_history(app, g["id"], count=15)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        ctx, _scope = coord_svc._build_context(db, goal, goal.project.owner_id)
        full = ctx["全部历史实验总结"]
        assert full["覆盖实验数"] == 15
        assert "覆盖 #1–#15 共 15 个实验" in full["总结"]
        for marker in ("早期失败原因-01", "被中断-02", "K-01", "K-02"):
            assert marker in full["总结"]
        assert "全部历史实验总结" in ctx["最近完成说明"]
        summary = coord_svc._offline_summary(ctx)
        assert "全部历史实验总结（覆盖 15 个实验" in summary
        assert "早期失败原因-01" in summary
        assert "最近完成明细" in summary
        assert "最近完成（5 个）" not in summary


# ---------- g) 任务书上下文（模拟/真实）含全量总结与最近动态 ----------
def test_task_prompt_context_includes_full_history(client, h_admin1, app):
    _p, g = _make_goal(client, h_admin1)
    _seed_history(app, g["id"], count=15)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        goal.log = ["最近动态-第16次派发前"]
        db.commit()
        ctx = sim_svc.task_prompt_context(
            goal, 16, 1, 0, "CPU", dict(goal.dataset or {}), False, real=False
        )
        assert ctx["最近动态"] == "最近动态-第16次派发前"
        assert "经验" not in ctx  # 与最近动态重复，已去掉
        full = ctx["全部历史实验总结"]
        assert full["覆盖实验数"] == 15
        assert full["生成方式"] == "rule"
        assert "覆盖 #1–#15 共 15 个实验" in full["总结"]
        for marker in ("早期失败原因-01", "被中断-02", "K-01"):
            assert marker in full["总结"]

        # 真实模式同样生效
        ctx_real = sim_svc.task_prompt_context(
            goal, 16, 1, 0, "CPU", dict(goal.dataset or {}), False, agent_idea={"title": "真实改动"}, real=True
        )
        assert ctx_real["全部历史实验总结"]["覆盖实验数"] == 15
        assert "覆盖 #1–#15 共 15 个实验" in ctx_real["全部历史实验总结"]["总结"]

        # 写入任务书 Prompt 后同样携带
        project = goal.project
        owner_id = project.owner_id
        text = build_task_prompt(db, owner_id, project, goal, ctx)
        assert "全部历史实验总结" in text and "覆盖 #1–#15 共 15 个实验" in text
        assert "早期失败原因-01" in text


def _sse_reply(text: str) -> httpx.Response:
    obj = {"choices": [{"delta": {"role": "assistant", "content": text}, "finish_reason": "stop"}]}
    raw = "data: " + json.dumps(obj, ensure_ascii=False) + "\n\ndata: [DONE]\n\n"
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=raw.encode("utf-8"))


# ---------- h) 执行者 Agent 提示包含全量历史总结 ----------
def test_workspace_agent_prompt_includes_full_history(client, h_admin1, app, install_llm, tmp_path):
    configure_agent(client, h_admin1, model="mock-model")
    _p, g = _make_goal(client, h_admin1)
    _seed_history(app, g["id"], count=15)
    ws = tmp_path / "ws-exp16"
    ws.mkdir()
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        # 预置与派发/工作区相同指纹的规则总结缓存，验证复用缓存且不额外调用模型
        history_summary.history_summary_payload(db, goal, up_to_serial=15)
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=16, kind=0, parent=0, refs_list=[],
            slot=1, device="CPU", dataset=dict(goal.dataset or {}), tests=list(goal.tests or []),
            prompt_snapshot="任务书摘要", warm=False, state="running", t=0, length=30,
            workspace=str(ws),
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id
    app.state.settings.llm_agents_enabled = True
    try:
        prompts: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            prompt = request_prompt(request)
            prompts.append(prompt)
            assert "历史经验总结助手" not in prompt  # 应命中缓存，不重新生成总结
            return _sse_reply("已检查历史教训，无需改动。")

        install_llm(handler)
        with app.state.session_factory() as db:
            goal = db.get(Goal, g["id"])
            exp = db.get(Experiment, exp_id)
            result, run = agent_svc.experiment_workspace_agent(
                db, goal, exp, idea={"title": "测试改动", "change": "微调"}, settings=app.state.settings,
                transport=app.state.llm_transport,
            )
            db.commit()
        assert run is not None and run.status == "ok" and result is not None
        assert prompts, "执行者 Agent 应发出模型请求"
        prompt = prompts[0]
        assert "全部历史实验总结" in prompt
        assert "覆盖 #1–#15 共 15 个实验" in prompt
        for marker in ("早期失败原因-01", "被中断-02", "K-01"):
            assert marker in prompt
        assert "修改实验工作目录前，先阅读上下文中的「全部历史实验总结」" in prompt
    finally:
        app.state.settings.llm_agents_enabled = False


# ---------- i) 实验回报 Agent 上下文包含该实验之前的全量历史总结 ----------
def test_report_agent_context_includes_full_history(client, h_admin1, app, install_llm):
    configure_agent(client, h_admin1, model="mock-model")
    _p, g = _make_goal(client, h_admin1)
    _seed_history(app, g["id"], count=15)
    with app.state.session_factory() as db:
        goal = db.get(Goal, g["id"])
        history_summary.history_summary_payload(db, goal, up_to_serial=15)
        exp = Experiment(
            firm_id=goal.firm_id, goal_id=goal.id, serial=16, kind=1, parent=15, refs_list=[],
            slot=1, device="CPU", dataset=dict(goal.dataset or {}), tests=list(goal.tests or []),
            prompt_snapshot="任务书摘要", warm=False, state="completed", t=30, length=30,
            metrics=[96.0, 0.79, 10.0], result="未超越", note="本轮未超越",
        )
        db.add(exp)
        db.commit()
        exp_id = exp.id
    app.state.settings.llm_agents_enabled = True
    try:
        prompts: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            prompt = request_prompt(request)
            prompts.append(prompt)
            assert "历史经验总结助手" not in prompt  # 复用缓存
            return httpx.Response(
                200,
                json=chat_body(json.dumps({"report": "回报正文", "lesson": "去重后的经验", "next_step": "避免重复无效方向"}, ensure_ascii=False)),
            )

        install_llm(handler)
        with app.state.session_factory() as db:
            goal = db.get(Goal, g["id"])
            exp = db.get(Experiment, exp_id)
            parsed, run = agent_svc.experiment_agent_report(
                db, goal, exp, prev=[96.1, 0.8, 10.0], metrics=[96.0, 0.79, 10.0], status="未超越",
                settings=app.state.settings, transport=app.state.llm_transport,
            )
            db.commit()
        assert parsed is not None and run is not None and run.status == "ok"
        assert prompts
        prompt = prompts[0]
        assert "全部历史实验总结" in prompt
        assert "覆盖 #1–#15 共 15 个实验" in prompt
        # 不是只有最近 5 条：早期失败/中断与旧知识编号都出现
        for marker in ("早期失败原因-01", "被中断-02", "早期失败原因-03", "K-01", "K-02"):
            assert marker in prompt
        assert "写回报、lesson 与 next_step 前，先阅读上下文中的「全部历史实验总结」" in prompt
    finally:
        app.state.settings.llm_agents_enabled = False
