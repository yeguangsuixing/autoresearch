"""Loop Guard 单元测试：签名归一化、连续/窗口/周期/同结果检测与流式重复检测。"""

from __future__ import annotations

from app.services import agent_loop_guard as lg


def test_signature_ignores_purpose_and_key_order():
    a = lg.tool_call_signature("read_file", {"path": "/a.py", "start_line": 1, "purpose": "第一次"})
    b = lg.tool_call_signature("read_file", {"purpose": "第二次", "start_line": 1, "path": "/a.py/"})
    assert a == b
    assert "purpose" not in a


def test_consecutive_warn_block_stop_ladder():
    guard = lg.LoopGuard(surface="test")
    args = {"path": "/data/train"}
    assert guard.observe_tool_call("list_files", args).action == "allow"
    assert guard.observe_tool_call("list_files", args).action == "warn"
    third = guard.observe_tool_call("list_files", {"path": "/data/train", "purpose": "换个说法"})
    assert third.action == "block"
    assert "Loop Guard" in third.message and "list_files" in third.message
    assert guard.observe_tool_call("list_files", args).action == "block"
    stop = guard.observe_tool_call("list_files", args)
    assert stop.action == "stop"
    assert "已中止本轮" in stop.message


def test_alternating_cycle_detected():
    guard = lg.LoopGuard(surface="test")
    a = {"path": "/data/a"}
    b = {"path": "/data/b"}
    actions = [
        guard.observe_tool_call("read_file", a).action,
        guard.observe_tool_call("read_file", b).action,
        guard.observe_tool_call("read_file", a).action,
        guard.observe_tool_call("read_file", b).action,
    ]
    assert actions == ["allow", "allow", "allow", "warn"]
    # A-B-A-B-A-B → 3 个完整周期，应进入 block
    guard.observe_tool_call("read_file", a)
    decision = guard.observe_tool_call("read_file", b)
    assert decision.action == "block"
    assert "周期 2" in decision.pattern


def test_repeated_result_streak_and_warning():
    guard = lg.LoopGuard(
        surface="test", warn_threshold=99, block_threshold=99, stop_threshold=99,
        window_warn=99, window_block=99, window_stop=99,
        cycle_warn=99, cycle_block=99, cycle_stop=99,
    )
    args = {"command": "ls", "cwd": "/data"}
    sig = guard.observe_tool_call("run_bash", args).signature
    assert guard.record_tool_result(sig, True, "same output") == ""
    assert "连续 2 次返回相同结果" in guard.record_tool_result(sig, True, "same output")
    assert "连续 3 次返回相同结果" in guard.record_tool_result(sig, True, "same output")
    d = guard.observe_tool_call("run_bash", args)
    assert d.action == "block"
    assert "相同结果" in d.pattern


def test_stream_repetition_guard_detects_repeated_tail():
    guard = lg.StreamRepetitionGuard()
    unit = "Let me check the config file once more. "
    found = None
    for _ in range(100):
        info = guard.feed("text", unit)
        if info:
            found = info
            break
    assert found is not None and found["period"] == len(unit)
    decision = lg.stream_stop_decision("text", found)
    assert decision.action == "stop" and "输出内容重复" in decision.message
    # 正常文本不误报
    normal = lg.StreamRepetitionGuard()
    for i in range(200):
        assert normal.feed("text", f"line-{i}: value={i}\n") is None
    assert normal.finish("text") is None
