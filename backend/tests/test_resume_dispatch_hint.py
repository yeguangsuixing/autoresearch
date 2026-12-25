"""重启续跑：派发类工具中断时注入「先核实再重试」文案。"""

from app.services import chat_turns

GENERIC = "（服务重启导致该工具执行中断，未得到结果；如仍需要请重新调用）"


def _call(call_id: str, name: str, arguments: dict | None = None) -> dict:
    return {
        "type": "tool_call",
        "data": {"id": call_id, "name": name, "arguments": arguments or {}, "created_at": "2026-12-25T00:00:00"},
    }


def _tool_message(payload: dict, name: str) -> dict:
    return next(m for m in payload["messages"] if m.get("role") == "tool" and m.get("name") == name)


def test_start_experiment_without_result_asks_to_verify_first():
    payload = chat_turns.build_resume([_call("c1", "start_experiment", {"purpose": "派发实验"})])
    tool = _tool_message(payload, "start_experiment")
    assert "服务重启导致该工具执行中断" in tool["content"]
    assert "请先调用 get_experiments 核实" in tool["content"]
    assert "不要盲目重复派发" in tool["content"]
    assert tool["content"] != GENERIC


def test_other_tools_without_result_keep_generic_hint():
    events = [_call("c1", "get_experiments"), _call("c2", "write_plan")]
    payload = chat_turns.build_resume(events)
    for name in ("get_experiments", "write_plan"):
        tool = _tool_message(payload, name)
        assert tool["content"] == GENERIC
        assert "请先调用 get_experiments 核实" not in tool["content"]


def test_start_experiment_with_result_keeps_result_output():
    events = [
        _call("c1", "start_experiment"),
        {
            "type": "tool_result",
            "data": {
                "id": "c1", "name": "start_experiment", "ok": True,
                "summary": "已派发实验", "output": "experiment_id=3",
            },
        },
    ]
    tool = _tool_message(chat_turns.build_resume(events), "start_experiment")
    assert "已派发实验" in tool["content"] and "experiment_id=3" in tool["content"]
    assert "核实" not in tool["content"]


def test_resume_hint_mentions_dispatch_verification():
    assert "服务重启导致上一轮中断" in chat_turns.RESUME_HINT
    assert "start_experiment" in chat_turns.RESUME_HINT
    assert "核实" in chat_turns.RESUME_HINT
    assert "不要盲目重复派发" in chat_turns.RESUME_HINT