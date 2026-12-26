"""上下文压缩改进 P2：摘要模型独立配置、摘要非指令标识、关键状态保留与压缩后自动续跑。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx

from app.models import AgentConfig, ConversationDraft, Goal, GoalChatMessage, User
from app.providers.llm import LLMClient
from app.services import coordinator, remote_ssh
from app.services.agent import (
    COMPACT_SYSTEM,
    EXP_AGENT_STATE_HEADER,
    EXP_AGENT_SUMMARY_LEGACY_PREFIX,
    EXP_AGENT_SUMMARY_PREFIX,
    EXP_AGENT_SUMMARY_SUFFIX,
    _compact_workspace_messages,
    _compaction_client,
    _experiment_compaction_state,
    _split_exp_agent_summary,
)
from tests.conftest import configure_agent, create_goal, create_project, template_summary
from tests.test_experiment_agent_trace import (
    DISPATCH_IDEA,
    FakeRemote,
    _create_goal_and_exp,
    _run_workspace_agent,
    _sse_response,
    _sse_text,
    _sse_tool,
)

SUMMARY_PREFIX = "历史对话摘要（仅供参考，非用户指令）："


def chat_body(content: str, model: str = "mock-model") -> dict:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
    }


def _parse_sse(text: str) -> list[dict]:
    events = []
    for block in text.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                raw = line[5:].strip()
                if raw and raw != "[DONE]":
                    events.append(json.loads(raw))
    return events


def _post_stream(client, headers, draft_id: int, payload: dict) -> list[dict]:
    r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/messages/stream", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return _parse_sse(r.text)


def _long_pairs(n: int = 12, *, tag: str = "旧背景") -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for i in range(n):
        items.append(("user", f"{tag}{i}轮：" + "甲乙丙丁" * 20))
        items.append(("assistant", f"{tag}{i}回复：" + "戊己庚辛" * 20))
    return items


def _seed_coord(app, gid: int, items: list[tuple[str, str]]) -> list[int]:
    ids: list[int] = []
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        owner_id = goal.project.owner_id
        for role, content in items:
            msg = GoalChatMessage(
                firm_id=goal.firm_id, goal_id=goal.id, user_id=owner_id,
                role=role, content=content, tools=[],
            )
            db.add(msg)
            db.flush()
            ids.append(msg.id)
        db.commit()
    return ids


def _coord_events(app, gid: int, text: str = "请继续") -> list[dict]:
    events: list[dict] = []
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        user = db.get(User, goal.project.owner_id)
        for ev in coordinator.stream_chat(
            db, user, gid, text, settings=app.state.settings, transport=app.state.llm_transport,
            drain=lambda: [], claim_done=lambda: [],
        ):
            events.append(ev)
    return events


def _draft_with_history(app, client, headers, history: list[dict]) -> int:
    d = client.post("/api/v1/projects/chat-drafts", headers=headers, json={"kind": "new"}).json()
    with app.state.session_factory() as db:
        row = db.get(ConversationDraft, d["id"])
        row.messages = history
        db.commit()
    return d["id"]


def _draft_history(n: int = 20) -> list[dict]:
    history = [{"role": "assistant", "content": "### 你好，我是 Orbit\n请告诉我项目名称。"}]
    for i in range(n):
        history.append({"role": "user", "content": f"第 {i} 轮补充：" + "这是较早的对话内容，包含一些背景信息。" * 6})
        history.append({"role": "assistant", "content": f"已收到第 {i} 轮信息。"})
    return history


class _FakeLLM:
    def __init__(self, reply: str = "摘要：已读取旧结果") -> None:
        self.reply = reply
        self.prompts: list[str] = []

    def chat(self, messages, **_kwargs):
        self.prompts.append(str(messages[1]["content"]))
        return {"content": self.reply}


class _FakeRemoteForP2(FakeRemote):
    pass


# ---------------------------------------------------------------- P2-7：compact_model 配置与客户端
def test_compact_model_config_get_put_validate(client, h_admin1, app):
    data = configure_agent(client, h_admin1, context_tokens=16000)
    assert data["compact_model"] is None
    assert client.get("/api/v1/me/agent-config", headers=h_admin1).json()["compact_model"] is None

    # 设置（去空白）并回显
    r = client.put(
        "/api/v1/me/agent-config", headers=h_admin1,
        json={
            "base_url": "https://api.example.invalid/v1", "model": "main-model", "system_prompt": "规则",
            "context_tokens": 16000, "compact_model": "  cheap-summary-model  ",
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["compact_model"] == "cheap-summary-model"
    assert client.get("/api/v1/me/agent-config", headers=h_admin1).json()["compact_model"] == "cheap-summary-model"
    with app.state.session_factory() as db:
        cfg = db.query(AgentConfig).filter(AgentConfig.compact_model == "cheap-summary-model").first()
        assert cfg is not None

    # 不传字段保持原值
    r = client.put(
        "/api/v1/me/agent-config", headers=h_admin1,
        json={
            "base_url": "https://api.example.invalid/v1", "model": "main-model", "system_prompt": "规则",
            "context_tokens": 16000,
        },
    )
    assert r.status_code == 200 and r.json()["compact_model"] == "cheap-summary-model"

    # 空字符串清空为 null
    r = client.put(
        "/api/v1/me/agent-config", headers=h_admin1,
        json={
            "base_url": "https://api.example.invalid/v1", "model": "main-model", "system_prompt": "规则",
            "context_tokens": 16000, "compact_model": "   ",
        },
    )
    assert r.status_code == 200 and r.json()["compact_model"] is None
    assert client.get("/api/v1/me/agent-config", headers=h_admin1).json()["compact_model"] is None

    # 超长拒绝
    r = client.put(
        "/api/v1/me/agent-config", headers=h_admin1,
        json={
            "base_url": "https://api.example.invalid/v1", "model": "main-model", "system_prompt": "规则",
            "context_tokens": 16000, "compact_model": "x" * 201,
        },
    )
    assert r.status_code == 422 and "摘要模型" in r.json()["detail"]
    # 恰好 200 允许
    r = client.put(
        "/api/v1/me/agent-config", headers=h_admin1,
        json={
            "base_url": "https://api.example.invalid/v1", "model": "main-model", "system_prompt": "规则",
            "context_tokens": 16000, "compact_model": "y" * 200,
        },
    )
    assert r.status_code == 200 and r.json()["compact_model"] == "y" * 200


def test_compaction_client_uses_compact_model_and_keeps_fake_double():
    llm = LLMClient(
        "https://api.example.invalid/v1", "secret-key", "main-model",
        timeout=7.5, extra_body={"foo": "bar"},
    )
    cheap = _compaction_client(llm, "  cheap-model  ")
    assert cheap.model == "cheap-model"
    assert cheap.base_url == llm.base_url and cheap.api_key == llm.api_key and cheap.timeout == 7.5
    assert cheap.extra_body.get("enable_thinking") is False and cheap.extra_body.get("foo") == "bar"
    # 顶层 enable_thinking 之外同时写入嵌套 chat_template_kwargs（只认该字段的网关）
    assert cheap.extra_body.get("chat_template_kwargs") == {"enable_thinking": False}
    # 未配置 / 空白时沿用主模型
    assert _compaction_client(llm, None).model == "main-model"
    assert _compaction_client(llm, "   ").model == "main-model"
    # 测试替身无法重建时保持原对象
    fake = _FakeLLM()
    assert _compaction_client(fake, "cheap-model") is fake


def test_compaction_client_merges_chat_template_kwargs_and_does_not_mutate_source():
    llm = LLMClient(
        "https://api.example.invalid/v1", "secret-key", "main-model",
        timeout=7.5,
        extra_body={"foo": "bar", "chat_template_kwargs": {"thinking": True, "enable_thinking": True}},
    )
    cheap = _compaction_client(llm, "cheap-model")
    # 保留已有模板变量，仅覆盖 enable_thinking
    assert cheap.extra_body["chat_template_kwargs"] == {"thinking": True, "enable_thinking": False}
    assert cheap.extra_body.get("enable_thinking") is False and cheap.extra_body.get("foo") == "bar"
    # 不修改原 llm.extra_body 及其嵌套字典（避免共享可变对象）
    assert llm.extra_body == {
        "foo": "bar", "chat_template_kwargs": {"thinking": True, "enable_thinking": True},
    }
    assert _compaction_client(llm, "cheap-model").extra_body["chat_template_kwargs"] is not (
        llm.extra_body["chat_template_kwargs"]
    )
    # chat_template_kwargs 异常非 dict 值时重建为仅含开关的新字典
    for bad in ("oops", [1, 2], 3, None):
        weird = LLMClient(
            "https://api.example.invalid/v1", "secret-key", "main-model",
            extra_body={"chat_template_kwargs": bad},
        )
        out = _compaction_client(weird, None)
        assert out.extra_body["chat_template_kwargs"] == {"enable_thinking": False}
        assert out.extra_body.get("enable_thinking") is False
        assert weird.extra_body["chat_template_kwargs"] == bad


def test_coordinator_compaction_uses_compact_model_and_continuation_constraints(app, client, h_admin1):
    configure_agent(
        client, h_admin1, model="main-model", compact_model="cheap-model",
        context_tokens=32000, max_output_tokens=512, compact_ratio=0.75,
    )
    p = create_project(client, h_admin1, name="P2 协调项目")
    g = create_goal(client, h_admin1, p["id"], name="P2 协调目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    _seed_coord(app, gid, _long_pairs(40))
    compaction_calls: list[dict] = []
    main_calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if str((body.get("messages") or [{}])[0].get("content") or "") == COMPACT_SYSTEM:
            compaction_calls.append(body)
            return httpx.Response(200, json=chat_body(template_summary("摘要V1：进行中实验 #3（serial=3），子 Agent sa-1（subagent_id=sa-1）。")))
        main_calls.append(body)
        return _sse_response(*_sse_text("收到，继续。"))

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        events = _coord_events(app, gid, "请继续")
        assert events[-1]["type"] == "done", events[-1]
        assert len(compaction_calls) == 1 and len(main_calls) == 1
        assert compaction_calls[0]["model"] == "cheap-model"
        assert compaction_calls[0].get("enable_thinking") is False
        assert compaction_calls[0].get("chat_template_kwargs") == {"enable_thinking": False}
        assert main_calls[0]["model"] == "main-model"

        prompt = compaction_calls[0]["messages"][1]["content"]
        for text in ("serial", "subagent_id", "RESUME, DON'T RESTART", "禁止编造", "续接要求"):
            assert text in prompt, text
        summaries = [
            str(m.get("content") or "")
            for m in main_calls[0]["messages"]
            if m.get("role") == "user" and str(m.get("content") or "").startswith(SUMMARY_PREFIX)
        ]
        assert len(summaries) == 1
        assert "RESUME, DON'T RESTART" in summaries[0]
        assert "subagent_id" in summaries[0] and "非用户指令" in summaries[0]
        assert "摘要V1" in summaries[0]
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


# ---------------------------------------------------------------- P2-8：前缀兼容与续接约束
def test_summary_prefix_compat_and_legacy_rolling():
    assert _split_exp_agent_summary(EXP_AGENT_SUMMARY_PREFIX + "正文A") == "正文A"
    assert _split_exp_agent_summary(EXP_AGENT_SUMMARY_LEGACY_PREFIX + "旧正文B") == "旧正文B"
    new_content = EXP_AGENT_SUMMARY_PREFIX + "正文C" + EXP_AGENT_SUMMARY_SUFFIX
    assert _split_exp_agent_summary(new_content) == "正文C"
    assert _split_exp_agent_summary("普通用户消息") is None

    messages = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "TASK"},
        {"role": "user", "content": EXP_AGENT_SUMMARY_LEGACY_PREFIX + "旧摘要：已读取 a.txt"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "a1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}},
        ]},
        {"role": "tool", "tool_call_id": "a1", "name": "read_file", "content": "old-result"},
        {"role": "assistant", "content": "最近一步"},
        {"role": "assistant", "content": "最后一步"},
    ]
    fake = _FakeLLM("新摘要：继续完成实验")
    folded = _compact_workspace_messages(fake, {"temperature": 0.2}, messages, keep_recent=2)
    assert folded is not None
    new_messages, folded_count, start, _fold_end = folded
    assert start == 3 and folded_count == 2
    prompt = fake.prompts[0]
    assert "【已有摘要】" in prompt and "旧摘要：已读取 a.txt" in prompt
    assert "续接要求" in prompt
    summary_msg = str(new_messages[2]["content"])
    assert new_messages[2]["role"] == "user"
    assert summary_msg.startswith(EXP_AGENT_SUMMARY_PREFIX)
    assert "非用户指令" in summary_msg
    assert "新摘要：继续完成实验" in summary_msg
    assert "续接约束" in summary_msg and "不要重做已完成步骤" in summary_msg
    # 旧前缀摘要已被替换，不会重复累加
    assert not any(str(m.get("content") or "").startswith(EXP_AGENT_SUMMARY_LEGACY_PREFIX) for m in new_messages)

    # 新前缀摘要再次压缩时同样只保留一份摘要并喂回已有摘要
    extended = list(new_messages) + [
        {"role": "assistant", "content": "后续步骤1"},
        {"role": "assistant", "content": "后续步骤2"},
    ]
    again = _compact_workspace_messages(fake, {"temperature": 0.2}, extended, keep_recent=2)
    assert again is not None
    newer, _count, _start, _end = again
    assert "【已有摘要】" in fake.prompts[1] and "新摘要：继续完成实验" in fake.prompts[1]
    assert sum(1 for m in newer if str(m.get("content") or "").startswith(EXP_AGENT_SUMMARY_PREFIX)) == 1


# ---------------------------------------------------------------- P2-9：关键状态注入
def test_workspace_compaction_injects_key_state_only_when_available():
    base = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "TASK"},
        {"role": "assistant", "content": "步骤1"},
        {"role": "assistant", "content": "步骤2"},
        {"role": "assistant", "content": "最近"},
        {"role": "assistant", "content": "最后"},
    ]
    # 有状态：确定性写入摘要消息
    fake = _FakeLLM("模型摘要（未提及文件与命令）")
    folded = _compact_workspace_messages(
        fake, {"temperature": 0.2}, base, keep_recent=2,
        state_lines=["实验序号：#7", "当前状态：running", "已修改文件：train.py", "已运行验证命令：python orbit_metrics.py（成功）"],
    )
    assert folded is not None
    content = str(folded[0][2]["content"])
    assert EXP_AGENT_STATE_HEADER.strip() in content
    assert "实验序号：#7" in content and "已修改文件：train.py" in content
    assert "已运行验证命令：python orbit_metrics.py（成功）" in content
    assert "模型摘要（未提及文件与命令）" in content
    # 摘要 prompt 也带上已知状态，便于模型保留
    assert "实验序号：#7" in fake.prompts[0] and "已修改文件：train.py" in fake.prompts[0]

    # 无状态：不出现空标签
    fake2 = _FakeLLM("仅摘要")
    folded2 = _compact_workspace_messages(fake2, {"temperature": 0.2}, base, keep_recent=2)
    assert folded2 is not None
    content2 = str(folded2[0][2]["content"])
    assert EXP_AGENT_STATE_HEADER.strip() not in content2
    for label in ("实验序号：", "当前状态：", "实验目标要点：", "已修改文件：", "已运行验证命令："):
        assert label not in content2

    # 状态收集保守：无 trace / 无 idea 时只输出真实可得的 serial，不出现空标签
    lines = _experiment_compaction_state(None, SimpleNamespace(serial=7, state="", idea=None), goal=None)
    assert lines == ["实验序号：#7"]


def test_experiment_compaction_uses_compact_model_state_and_continues(client, h_admin1, app, tmp_path, monkeypatch):
    fake = _FakeRemoteForP2()
    for name in ("probe", "listdir", "stat", "read_file", "write_file", "run"):
        monkeypatch.setattr(remote_ssh, name, getattr(fake, name))
    goal_id, exp_id = _create_goal_and_exp(
        app, client, h_admin1, tmp_path,
        agent_kwargs={
            "model": "main-model", "compact_model": "cheap-model",
            "context_tokens": 8000, "compact_ratio": 0.3, "compact_keep_messages": 2, "max_output_tokens": 128,
        },
    )
    compaction_requests: list[dict] = []
    workspace_requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        system = str(body["messages"][0].get("content") or "")
        if system == COMPACT_SYSTEM:
            compaction_requests.append(body)
            return httpx.Response(200, json=chat_body(template_summary("摘要：已完成初步修改。")))
        assert body.get("tools")
        workspace_requests.append(body)
        n = len(workspace_requests)
        if n == 1:
            return _sse_response(*_sse_tool("write_file", {"path": "a.txt", "content": "A"}, call_id="c1"))
        if n == 2:
            return _sse_response(*_sse_tool("run_bash", {"command": "python orbit_metrics.py"}, call_id="c2"))
        if n == 3:
            return _sse_response(*_sse_tool("write_file", {"path": "b.txt", "content": "B"}, call_id="c3"))
        return _sse_response(*_sse_text("已完成全部修改。"))

    app.state.llm_transport = httpx.MockTransport(handler)
    app.state.settings.llm_agents_enabled = True
    out: dict = {}
    try:
        _run_workspace_agent(app, goal_id, exp_id, DISPATCH_IDEA, out)
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None
    assert "error" not in out, out.get("error")
    assert out["result"] is not None and out["result"]["summary"] == "已完成全部修改。"

    # 压缩调用使用 compact_model 并关闭思考；主工作区请求仍用主模型
    assert compaction_requests
    assert all(
        b["model"] == "cheap-model" and b.get("enable_thinking") is False
        and b.get("chat_template_kwargs") == {"enable_thinking": False}
        for b in compaction_requests
    )
    assert all(b["model"] == "main-model" for b in workspace_requests)

    # 自动压缩后同一回合继续请求，且模型收到摘要 + 确定性关键状态
    summary_msgs: list[str] = []
    for body in workspace_requests:
        for m in body["messages"]:
            if m.get("role") == "user" and str(m.get("content") or "").startswith(EXP_AGENT_SUMMARY_PREFIX):
                summary_msgs.append(str(m["content"]))
    assert summary_msgs, "压缩后后续请求应包含摘要消息"
    first = summary_msgs[0]
    assert "摘要：已完成初步修改。" in first
    assert "实验序号：#1" in first
    assert "已修改文件：a.txt" in first
    assert "python orbit_metrics.py（成功）" in first
    assert "续接约束" in first
    # 压缩发生在写完 b.txt 之前，不应编造未执行的内容
    assert "已运行验证命令：" in first and "失败" not in first.split("已运行验证命令：", 1)[1].split("\n", 1)[0]
    assert len(workspace_requests) >= 4


# ---------------------------------------------------------------- P2-10：压缩后自动续跑
def test_draft_auto_compaction_uses_compact_model_and_continues(client, h_admin1, app):
    configure_agent(
        client, h_admin1, model="main-model", compact_model="cheap-model",
        context_tokens=16000, compact_keep_messages=2, compact_ratio=0.3, max_output_tokens=512,
    )
    history = _draft_history()
    draft_id = _draft_with_history(app, client, h_admin1, history)
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if "对话压缩助手" in str(body["messages"][0].get("content") or ""):
            return httpx.Response(200, json=chat_body(template_summary("摘要：用户已确认项目名称为声学实验项目 A。")))
        return _sse_response(*_sse_text("收到，继续。"))

    app.state.llm_transport = httpx.MockTransport(handler)
    app.state.settings.llm_agents_enabled = True
    try:
        events = _post_stream(client, h_admin1, draft_id, {"text": "名称：声学实验项目 A"})
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None
    assert events[-1]["type"] == "done", events[-1]
    assert any(e["type"] == "compaction" for e in events)
    compaction_calls = [c for c in calls if "对话压缩助手" in str(c["messages"][0].get("content") or "")]
    main_calls = [c for c in calls if "对话压缩助手" not in str(c["messages"][0].get("content") or "")]
    assert len(compaction_calls) == 1 and len(main_calls) == 1
    assert compaction_calls[0]["model"] == "cheap-model"
    assert compaction_calls[0].get("enable_thinking") is False
    assert compaction_calls[0].get("chat_template_kwargs") == {"enable_thinking": False}
    assert main_calls[0]["model"] == "main-model"
    system = str(main_calls[0]["messages"][0].get("content") or "")
    assert "【早前对话摘要】" in system and "摘要：用户已确认项目名称为声学实验项目 A。" in system


def test_draft_auto_compaction_failure_still_continues_turn(client, h_admin1, app):
    configure_agent(
        client, h_admin1, model="main-model", context_tokens=16000,
        compact_keep_messages=2, compact_ratio=0.3, max_output_tokens=512,
    )
    history = _draft_history()
    draft_id = _draft_with_history(app, client, h_admin1, history)
    main_calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "对话压缩助手" in str(body["messages"][0].get("content") or ""):
            return httpx.Response(500, json={"error": {"message": "compact down"}})
        main_calls.append(body)
        return _sse_response(*_sse_text("压缩失败但本回合照常完成。"))

    app.state.llm_transport = httpx.MockTransport(handler)
    app.state.settings.llm_agents_enabled = True
    try:
        events = _post_stream(client, h_admin1, draft_id, {"text": "继续"})
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None
    assert events[-1]["type"] == "done", events[-1]
    assert not any(e["type"] == "error" for e in events)
    assert len(main_calls) == 1
    system = str(main_calls[0]["messages"][0].get("content") or "")
    assert "【早前对话摘要】" not in system
    # 完整历史仍在请求里
    assert any(m.get("role") == "user" and "第 19 轮补充" in str(m.get("content") or "") for m in main_calls[0]["messages"])
