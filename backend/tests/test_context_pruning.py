"""动态上下文裁剪（context_pruning）：去重工具调用、覆盖写入参数、清理较早失败输出。"""

from __future__ import annotations

import copy
import json

import httpx
from sqlalchemy import select

from app.models import ChatHistorySummary, Goal, GoalChatMessage, User
from app.services import agent, chat_runtime, context_pruning, coordinator
from tests.conftest import configure_agent, create_goal, create_project, template_summary


def _assistant_call(call_id: str, name: str, args: dict) -> dict:
    return {
        "role": "assistant", "content": "",
        "tool_calls": [{
            "id": call_id, "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
        }],
    }


def _tool(call_id: str, content: str, name: str = "read_file") -> dict:
    return {"role": "tool", "tool_call_id": call_id, "name": name, "content": content}


def _turn(n: int, call_id: str, name: str, args: dict, content: str) -> list[dict]:
    return [
        {"role": "user", "content": f"第{n}轮指令"},
        _assistant_call(call_id, name, args),
        _tool(call_id, content, name),
    ]


def _pad_turn(n: int) -> list[dict]:
    """只含 user/assistant 的占位轮次，用来把 last_turn 推高（让旧轮次超出保护范围）。"""
    return [{"role": "user", "content": f"第{n}轮指令"}, {"role": "assistant", "content": f"第{n}轮回复"}]


def test_prune_duplicate_tool_results_and_keep_recent():
    messages = []
    messages += _turn(1, "c1", "read_file", {"path": "a.py"}, "a.py 内容" * 40)
    messages += _turn(2, "c2", "read_file", {"path": "b.py"}, "OLD_BIG_B" * 200)
    messages += _turn(3, "c3", "read_file", {"path": "b.py"}, "FRESH_B" * 10)  # 与第 2 轮同参数
    messages += _pad_turn(4)
    messages += _pad_turn(5)
    messages += _pad_turn(6)

    out, stats = context_pruning.prune_tool_context(messages, keep_turns=3)
    # 第 2 轮（turn=2）的重复调用结果被清理；第 3 轮同参数调用与最近轮次保持原样
    by_id = {m["tool_call_id"]: m for m in out if m.get("role") == "tool"}
    assert by_id["c2"]["content"] == context_pruning.TOOL_PRUNED_DUPLICATE
    assert by_id["c3"]["content"] == "FRESH_B" * 10
    assert by_id["c1"]["content"] == "a.py 内容" * 40
    assert stats["deduped"] == 1
    # 消息数、tool_call 配对不变
    assert len(out) == len(messages)
    assert [m["tool_call_id"] for m in out if m.get("role") == "tool"] == ["c1", "c2", "c3"]


def test_prune_protects_recent_turns():
    messages = []
    messages += _turn(1, "c1", "read_file", {"path": "x.py"}, "LONG_1" * 100)
    messages += _turn(2, "c2", "read_file", {"path": "x.py"}, "LONG_2" * 100)
    messages += _pad_turn(3)
    # last_turn=3, keep_turns=3 → protected_from=1，1、2 轮都在保护范围内
    out, stats = context_pruning.prune_tool_context(messages, keep_turns=3)
    assert all(m["content"] != context_pruning.TOOL_PRUNED_DUPLICATE for m in out if m.get("role") == "tool")
    assert stats == {"deduped": 0, "superseded_writes": 0, "purged_errors": 0}


def test_prune_superseded_write_inputs():
    big = "X" * 500
    messages = []
    messages += _turn(1, "w1", "write_file", {"path": "train.py", "content": big, "purpose": "写训练脚本"},
                      '{"ok": true}')
    messages += _turn(2, "e1", "edit_file",
                      {"path": "cfg.yaml", "old_string": "old" * 100, "new_string": "new" * 100},
                      '{"ok": true}')
    messages += _turn(3, "r1", "read_file", {"path": "train.py"}, "train.py 最新内容")
    messages += _turn(4, "r2", "read_file", {"path": "cfg.yaml"}, "cfg.yaml 最新内容")
    messages += _turn(5, "w2", "write_file", {"path": "keep.py", "content": "KEEP" * 100}, '{"ok": true}')
    messages += _pad_turn(7)

    out, stats = context_pruning.prune_tool_context(messages, keep_turns=3)
    calls = {}
    for m in out:
        if m.get("role") == "assistant":
            for tc in m.get("tool_calls") or []:
                calls[tc["id"]] = json.loads(tc["function"]["arguments"])
    # 被后续读取覆盖的写入：内容参数被省略，path/purpose 保留
    assert calls["w1"]["content"] == context_pruning.WRITE_CONTENT_OMITTED
    assert calls["w1"]["path"] == "train.py" and calls["w1"]["purpose"] == "写训练脚本"
    assert calls["e1"]["old_string"] == context_pruning.WRITE_CONTENT_OMITTED
    assert calls["e1"]["new_string"] == context_pruning.WRITE_CONTENT_OMITTED
    assert calls["e1"]["path"] == "cfg.yaml"
    # 没有被后续读取/写入覆盖的写入保持原样
    assert calls["w2"]["content"] == "KEEP" * 100
    assert stats["superseded_writes"] == 2


def test_prune_error_outputs_after_n_turns():
    messages = []
    messages += _turn(1, "e1", "run_bash", {"command": "ls"}, '{"ok": false, "error": "目录不存在"}')
    messages += _turn(2, "e2", "read_file", {"path": "a.py"}, "Error: permission denied")
    messages += _turn(3, "ok1", "read_file", {"path": "b.py"}, '{"ok": true, "rows": 3}')
    messages += _turn(4, "e3", "run_bash", {"command": "cat x"}, "失败：文件不存在")
    messages += _pad_turn(5)
    messages += _pad_turn(6)

    out, stats = context_pruning.prune_tool_context(messages, keep_turns=3, purge_error_turns=5)
    by_id = {m["tool_call_id"]: m for m in out if m.get("role") == "tool"}
    # 超过 5 轮的失败输出被清理（turn 1 → 6-1=5）；turn 2 的失败距离 4 轮 < 5 不清理；成功输出不清理
    assert by_id["e1"]["content"] == context_pruning.TOOL_PRUNED_ERROR
    assert by_id["e2"]["content"] == "Error: permission denied"
    assert by_id["ok1"]["content"] == '{"ok": true, "rows": 3}'
    # turn 4 在最近 3 轮保护范围内：保留原样
    assert by_id["e3"]["content"] == "失败：文件不存在"
    assert stats["purged_errors"] == 1

    # purge_error_turns 更大时不清洗
    out2, stats2 = context_pruning.prune_tool_context(messages, keep_turns=3, purge_error_turns=10)
    assert stats2["purged_errors"] == 0
    assert {m["tool_call_id"]: m for m in out2 if m.get("role") == "tool"}["e1"]["content"] == '{"ok": false, "error": "目录不存在"}'

    # purge_error_turns 调小到 4：turn 2 的失败（距离 4）也会被清理，成功输出仍保留
    out3, stats3 = context_pruning.prune_tool_context(messages, keep_turns=3, purge_error_turns=4)
    by_id3 = {m["tool_call_id"]: m for m in out3 if m.get("role") == "tool"}
    assert by_id3["e1"]["content"] == context_pruning.TOOL_PRUNED_ERROR
    assert by_id3["e2"]["content"] == context_pruning.TOOL_PRUNED_ERROR
    assert by_id3["ok1"]["content"] == '{"ok": true, "rows": 3}'
    assert stats3["purged_errors"] == 2


def test_prune_does_not_mutate_input():
    messages = _turn(1, "w1", "write_file", {"path": "a.py", "content": "DATA" * 50}, '{"ok": true}')
    messages += _turn(2, "r1", "read_file", {"path": "a.py"}, "a.py 内容")
    messages += _pad_turn(5)
    snapshot = copy.deepcopy(messages)
    out, _stats = context_pruning.prune_tool_context(messages)
    assert messages == snapshot  # 入参不被修改
    assert out is not messages


# ---------------------------------------------------------------- 后台预生成摘要（后台预生成 / 复用）
def test_coordinator_precompute_persists_and_is_reused(app, client, h_admin1):
    """后台预生成摘要写入持久化；之后自动压缩直接复用（mode=reused），不重复调用模型。"""

    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="后台预生成项目")
    g = create_goal(client, h_admin1, p["id"], name="后台预生成目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        for i in range(40):
            db.add(GoalChatMessage(
                firm_id=goal.firm_id, goal_id=gid, user_id=goal.project.owner_id,
                role="user" if i % 2 == 0 else "assistant",
                content=f"旧背景{i}：" + "甲乙丙丁" * 20,
            ))
        db.commit()

    calls: list[dict] = []

    def chat_body(content: str) -> dict:
        return {
            "id": "chatcmpl-test", "object": "chat.completion", "model": "mock-model",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
        }

    def sse_text(text: str) -> httpx.Response:
        obj = {"choices": [{"delta": {"role": "assistant", "content": text}, "finish_reason": "stop"}]}
        raw = "data: " + json.dumps(obj, ensure_ascii=False) + "\n\ndata: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=raw.encode("utf-8"))

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if str((body.get("messages") or [{}])[0].get("content") or "") == "你是对话压缩助手，只输出摘要正文。":
            calls.append(body)
            return httpx.Response(200, json=chat_body(template_summary("预生成摘要：第1批")))
        return sse_text("好的。")

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        with app.state.session_factory() as db:
            goal = db.get(Goal, gid)
            user = db.get(User, goal.project.owner_id)
            history = coordinator.conversation_history(db, goal)
            older = history[:-8]
            info = coordinator.compact_chat(
                db, user, gid, app.state.settings, app.state.llm_transport,
                from_hub=True, precompute_older=older,
            )
        assert info["compacted"] is True
        assert len(calls) == 1
        assert "预生成摘要" in info["summary"]
        # 预生成写入持久化摘要
        with app.state.session_factory() as db:
            row = db.scalar(select(ChatHistorySummary).where(
                ChatHistorySummary.scope_type == "coordinator", ChatHistorySummary.scope_id == gid,
            ))
        assert row is not None and "预生成摘要：第1批" in row.summary
        assert row.covered_id == older[-1]["id"]

        # 之后自动压缩同口径：直接复用预生成摘要，不重复调用模型
        with app.state.session_factory() as db:
            goal = db.get(Goal, gid)
            history = coordinator.conversation_history(db, goal)
            found = agent.require_agent_client(
                db, goal.project.owner_id, app.state.settings, app.state.llm_transport,
            )
            client_tuple, cfg, opts = found
            _msgs, reused = coordinator.compact_history_info(
                history, 5000, scope_type="coordinator", scope_id=gid, db=db, firm_id=goal.firm_id,
                client=client_tuple, cfg=cfg, opts=opts, allow_llm=True, status_hint="coordinator",
            )
        assert len(calls) == 1  # 没有新的模型调用
        assert reused["mode"] in ("reused", "llm")
        assert "预生成摘要" in reused["summary"]
        # 预生成去重标记由 coordinator_precompute 的调用方维护
        assert hasattr(chat_runtime, "_coordinator_precompute_try")
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


def test_coordinator_turn_schedules_background_precompute(app, client, h_admin1):
    """接近压缩阈值的普通协调者回合会自动启动后台预生成摘要（不阻塞本轮，写库后下次复用）。"""
    import time

    from app.services import chat_runtime

    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="自动预生成项目")
    g = create_goal(client, h_admin1, p["id"], name="自动预生成目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        for i in range(32):
            db.add(GoalChatMessage(
                firm_id=goal.firm_id, goal_id=gid, user_id=goal.project.owner_id,
                role="user" if i % 2 == 0 else "assistant",
                content=f"旧背景{i}：" + "甲乙丙丁" * 20,
            ))
        db.commit()

    calls: list[dict] = []

    def chat_body(content: str) -> dict:
        return {
            "id": "chatcmpl-test", "object": "chat.completion", "model": "mock-model",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                         "finish_reason": "stop"}],
        }

    def sse(text: str) -> httpx.Response:
        obj = {"choices": [{"delta": {"role": "assistant", "content": text}, "finish_reason": "stop"}]}
        raw = "data: " + json.dumps(obj, ensure_ascii=False) + "\n\ndata: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=raw.encode("utf-8"))

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if str((body.get("messages") or [{}])[0].get("content") or "") == "你是对话压缩助手，只输出摘要正文。":
            calls.append(body)
            return httpx.Response(200, json=chat_body(template_summary("自动预生成摘要")))
        return sse("好的。")

    app.state.settings.llm_agents_enabled = True
    app.state.settings.compact_precompute = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        r = client.post(
            f"/api/v1/goals/{gid}/coordinator/messages/stream", headers=h_admin1, json={"text": "请继续"},
        )
        assert r.status_code == 200, r.text
        deadline = time.time() + 8.0
        row = None
        while time.time() < deadline:
            with app.state.session_factory() as db:
                row = db.scalar(select(ChatHistorySummary).where(
                    ChatHistorySummary.scope_type == "coordinator", ChatHistorySummary.scope_id == gid,
                ))
            if row is not None:
                break
            time.sleep(0.05)
        assert row is not None and "自动预生成摘要" in row.summary
        assert len(calls) == 1
        deadline = time.time() + 5.0
        while time.time() < deadline:
            with chat_runtime._precompute_lock:
                if f"precompute:coordinator:{gid}" not in chat_runtime._precompute_running:
                    break
            time.sleep(0.02)
        with chat_runtime._precompute_lock:
            assert f"precompute:coordinator:{gid}" not in chat_runtime._precompute_running
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.settings.compact_precompute = False
        app.state.llm_transport = None


def test_coordinator_precompute_thread_persists_without_events(app, client, h_admin1):
    """coordinator_precompute 独立线程：不占用对话 hub、写入持久化摘要、并发去重。"""
    import time

    from app.services import chat_runtime

    configure_agent(client, h_admin1, context_tokens=32000, max_output_tokens=512)
    p = create_project(client, h_admin1, name="后台线程项目")
    g = create_goal(client, h_admin1, p["id"], name="后台线程目标", target=[99.9, None, None], concurrency=1)
    gid = g["id"]
    with app.state.session_factory() as db:
        goal = db.get(Goal, gid)
        sid = coordinator.ensure_default_session(db, gid, goal.firm_id).id
        for i in range(40):
            db.add(GoalChatMessage(
                firm_id=goal.firm_id, goal_id=gid, user_id=goal.project.owner_id,
                role="user" if i % 2 == 0 else "assistant",
                content=f"旧背景{i}：" + "甲乙丙丁" * 20,
            ))
        db.commit()

    calls: list[dict] = []

    def chat_body(content: str) -> dict:
        return {
            "id": "chatcmpl-test", "object": "chat.completion", "model": "mock-model",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                         "finish_reason": "stop"}],
        }

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if str((body.get("messages") or [{}])[0].get("content") or "") == "你是对话压缩助手，只输出摘要正文。":
            calls.append(body)
            return httpx.Response(200, json=chat_body(template_summary("后台线程摘要")))
        return httpx.Response(200, json=chat_body("不应调用主对话"))

    app.state.settings.llm_agents_enabled = True
    app.state.llm_transport = httpx.MockTransport(handler)
    try:
        with app.state.session_factory() as db:
            goal = db.get(Goal, gid)
            user = db.get(User, goal.project.owner_id)
            ctx = {
                "app_state": app.state, "user_id": user.id, "goal_id": gid,
                "settings": app.state.settings, "transport": app.state.llm_transport,
            }
        assert chat_runtime.coordinator_precompute(app.state, gid, ctx) is True
        # 并发去重：同一目标正在预生成时再次启动返回 False
        assert chat_runtime.coordinator_precompute(app.state, gid, ctx) is False
        # 不占用正常对话 hub
        assert chat_runtime.hub.is_active(("coordinator", gid, sid)) is False
        deadline = time.time() + 8.0
        row = None
        while time.time() < deadline:
            with app.state.session_factory() as db:
                row = db.scalar(select(ChatHistorySummary).where(
                    ChatHistorySummary.scope_type == "coordinator", ChatHistorySummary.scope_id == gid,
                ))
            if row is not None:
                break
            time.sleep(0.05)
        assert row is not None and "后台线程摘要" in row.summary
        assert len(calls) == 1
        # 等线程收尾释放去重标记（可再次启动）
        deadline = time.time() + 5.0
        while time.time() < deadline:
            with chat_runtime._precompute_lock:
                if f"precompute:coordinator:{gid}" not in chat_runtime._precompute_running:
                    break
            time.sleep(0.02)
        with chat_runtime._precompute_lock:
            assert f"precompute:coordinator:{gid}" not in chat_runtime._precompute_running
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None


# ---------------------------------------------------------------- 会话序列自恢复
def test_sanitize_removes_empty_assistant():
    messages = [
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": ""},
        {"role": "assistant", "reasoning": "   ", "content": "", "tool_calls": []},
        {"role": "assistant", "content": "回答"},
    ]
    out, stats = context_pruning.sanitize_messages(messages)
    roles = [m["role"] for m in out]
    assert roles == ["user", "assistant"]
    assert out[-1]["content"] == "回答"
    assert stats["removed_empty_assistant"] == 2


def test_sanitize_fills_missing_tool_results():
    messages = [
        {"role": "user", "content": "读文件"},
        _assistant_call("c1", "read_file", {"path": "a.py"}),
        # c1 的 tool 结果缺失；直接出现下一个 user 消息
        {"role": "user", "content": "后续问题"},
    ]
    out, stats = context_pruning.sanitize_messages(messages)
    contents = [(m.get("role"), m.get("content")) for m in out]
    assert contents == [
        ("user", "读文件"),
        ("assistant", ""),
        ("tool", context_pruning.MISSING_TOOL_RESULT_PLACEHOLDER),
        ("user", "后续问题"),
    ]
    assert stats["filled_missing_tool_results"] == 1
    # 多个 tool_calls 中只有一个缺失时，只补缺失的那个
    multi = [
        {"role": "user", "content": "q"},
        {
            "role": "assistant", "content": "",
            "tool_calls": [
                {"id": "m1", "type": "function",
                 "function": {"name": "read_file", "arguments": '{"path":"a"}'}},
                {"id": "m2", "type": "function",
                 "function": {"name": "read_file", "arguments": '{"path":"b"}'}},
            ],
        },
        {"role": "tool", "tool_call_id": "m1", "content": "结果1"},
    ]
    out2, stats2 = context_pruning.sanitize_messages(multi)
    assert [m["tool_call_id"] for m in out2 if m.get("role") == "tool"] == ["m1", "m2"]
    assert stats2["filled_missing_tool_results"] == 1


def test_sanitize_removes_orphan_tool_result():
    messages = [
        {"role": "user", "content": "hi"},
        _tool("ghost", "孤儿结果"),
        {"role": "assistant", "content": "回复"},
    ]
    out, stats = context_pruning.sanitize_messages(messages)
    assert [m.get("role") for m in out] == ["user", "assistant"]
    assert stats["removed_orphan_tool"] == 1


def test_sanitize_fixes_reasoning_field():
    messages = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "答", "reasoning": ["不是字符串"]},
    ]
    out, stats = context_pruning.sanitize_messages(messages)
    assert out[-1]["reasoning"] == ""
    assert stats["fixed_reasoning"] == 1
    # 正常 reasoning 不动
    ok = [{"role": "assistant", "content": "答", "reasoning": "思考内容"}]
    out2, stats2 = context_pruning.sanitize_messages(ok)
    assert out2[-1]["reasoning"] == "思考内容"
    assert stats2["fixed_reasoning"] == 0


# ---------------------------------------------------------------- 白名单
def test_prune_respects_protected_tools():
    messages = []
    messages += _turn(1, "c1", "ask_user", {"questions": [1]}, '{"ok": true}')
    messages += _turn(2, "c2", "ask_user", {"questions": [1]}, '{"ok": true}')
    messages += _pad_turn(10)
    messages += _pad_turn(11)
    messages += _pad_turn(12)
    messages += _pad_turn(13)
    out, stats = context_pruning.prune_tool_context(messages)
    contents = [m["content"] for m in out if m.get("role") == "tool"]
    assert all(c != context_pruning.TOOL_PRUNED_DUPLICATE for c in contents)
    assert stats["deduped"] == 0
    # 白名单外的同参数调用仍会被去重
    messages2 = []
    messages2 += _turn(1, "d1", "run_bash", {"command": "x"}, "out1" * 50)
    messages2 += _turn(2, "d2", "run_bash", {"command": "x"}, "out2" * 50)
    messages2 += _pad_turn(10)
    messages2 += _pad_turn(11)
    messages2 += _pad_turn(12)
    messages2 += _pad_turn(13)
    out2, stats2 = context_pruning.prune_tool_context(messages2)
    assert stats2["deduped"] == 1


def test_prune_protects_ask_user_from_error_purge():
    messages = [
        {"role": "user", "content": "问题"},
        _assistant_call("a1", "ask_user", {"questions": []}),
        _tool("a1", context_pruning.MISSING_TOOL_RESULT_PLACEHOLDER, name="ask_user"),
        _pad_turn(20),
        _pad_turn(21),
        _pad_turn(22),
        _pad_turn(23),
    ]
    out, stats = context_pruning.prune_tool_context(messages, purge_error_turns=1)
    tool_msgs = [m for m in out if isinstance(m, dict) and m.get("role") == "tool"]
    by_id = {m["tool_call_id"]: m for m in tool_msgs}
    assert by_id["a1"]["content"] != context_pruning.TOOL_PRUNED_ERROR
    assert stats["purged_errors"] == 0
