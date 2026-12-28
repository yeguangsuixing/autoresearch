"""子 Agent 详情 DTO：可用工具清单（按 writable 区分）与上下文结构（context_info 持久化、按轮次更新）。"""

from __future__ import annotations

import json

from tests.conftest import configure_agent
from tests.test_agent_llm import _sse_response, _sse_text, _sse_tool
from tests.test_coordinator_subagents import (
    SUMMARY_TEXT,
    _install_llm,
    _run_execute,
    _setup,
    _wait_hub_idle,
)

READONLY_TOOLS = {
    "read_project_config", "list_hypotheses", "list_files", "read_file", "search_files",
    "get_experiments", "get_agent_messages", "read_strategy", "read_plan",
    "list_data_breeding", "wiki_search", "wiki_read",
}
WRITE_TOOLS = {"write_file", "edit_file", "run_bash"}
PROMPT_TOKENS = 321


def _usage_chunk(prompt_tokens: int = PROMPT_TOKENS) -> dict:
    return {
        "id": "s", "object": "chat.completion.chunk", "model": "orbit-demo", "choices": [],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": 12, "total_tokens": prompt_tokens + 12},
    }


def _is_subagent_request(body: dict) -> bool:
    system_text = str((body.get("messages") or [{}])[0].get("content") or "")
    return "研究助手（子 Agent）" in system_text


def _detail(client, headers, gid, sid):
    r = client.get(f"/api/v1/goals/{gid}/subagents/{sid}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _assert_context_shape(ctx: dict):
    assert isinstance(ctx, dict)
    assert ctx["tokens"] > 0 and ctx["limit"] > 0 and ctx["window"] > 0
    assert ctx["percent"] == round(ctx["tokens"] / ctx["limit"] * 100, 1)
    assert isinstance(ctx["parts"], list) and ctx["parts"]
    keys = [p["key"] for p in ctx["parts"]]
    assert keys == ["system", "tools", "context", "task", "history"]
    labels = [p["label"] for p in ctx["parts"]]
    assert labels == ["系统提示词", "工具定义", "上下文", "任务指令", "历史消息 / 工具交互"]
    for p in ctx["parts"]:
        assert isinstance(p["tokens"], int) and p["tokens"] >= 0
        assert 0 <= p["percent"] <= 1000
    assert sum(p["tokens"] for p in ctx["parts"]) == ctx["tokens"]
    assert ctx["messages"] >= 1 and ctx["rounds"] >= 1
    assert ctx["used_tokens"] == PROMPT_TOKENS
    assert ctx["updated_at"]


def test_readonly_subagent_detail_tools_and_context(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _setup(client, h_admin1, "子Agent详情只读")
    gid = g["id"]
    calls: list[dict] = []

    def handler(request):
        body = json.loads(request.content)
        if _is_subagent_request(body):
            calls.append(body)
            if len(calls) == 1:
                chunks = _sse_tool("list_hypotheses", {"purpose": "查看假设账本"}, call_id="h1")
                return _sse_response(*chunks, _usage_chunk())
            return _sse_response(*_sse_text(SUMMARY_TEXT), _usage_chunk())
        return _sse_response(*_sse_text("coord"))

    _install_llm(app, handler)
    try:
        ok, msg, body = _run_execute(
            app, client, h_admin1, gid, "spawn_subagent",
            {"purpose": "只读调研", "objective": "查看假设", "mode": "wait"},
        )
        assert ok is True and "已完成" in msg, body
        payload = json.loads(body)
        sid = payload["subagent_id"]
        assert payload["status"] == "done"
        _wait_hub_idle()
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None

    # 子 Agent 实际收到的工具与 DTO 的 tools 清单一致
    sent_names = {t["function"]["name"] for t in calls[0].get("tools", [])}
    assert READONLY_TOOLS <= sent_names and not (WRITE_TOOLS & sent_names)

    detail = _detail(client, h_admin1, gid, sid)
    tools = detail["tools"]
    names = {t["name"] for t in tools}
    assert names == sent_names
    assert READONLY_TOOLS <= names and not (WRITE_TOOLS & names)
    for t in tools:
        assert isinstance(t["name"], str) and t["name"]
        assert isinstance(t["description"], str) and 0 < len(t["description"]) <= 81
        assert "只读" in t["description"] or t["description"]
    assert detail["writable"] is False
    assert detail["context_used_tokens"] == PROMPT_TOKENS

    ctx = detail["context"]
    _assert_context_shape(ctx)
    parts = {p["key"]: p["tokens"] for p in ctx["parts"]}
    assert parts["system"] > 0 and parts["tools"] > 0 and parts["task"] > 0
    # 存在目标上下文快照与工具调用往返（第二轮 messages 增加）
    assert parts["context"] > 0
    assert parts["history"] > 0
    assert ctx["rounds"] == 2 and ctx["messages"] >= 4

    # 列表接口同样带 tools / context
    listed = client.get(f"/api/v1/goals/{gid}/subagents", headers=h_admin1).json()["items"]
    item = next(x for x in listed if x["id"] == sid)
    assert {t["name"] for t in item["tools"]} == names
    assert item["context"]["tokens"] == ctx["tokens"]


def test_writable_subagent_detail_includes_write_tools(client, h_admin1, app):
    configure_agent(client, h_admin1)
    _, g = _setup(client, h_admin1, "子Agent详情可写")
    gid = g["id"]

    def handler(request):
        body = json.loads(request.content)
        if _is_subagent_request(body):
            return _sse_response(*_sse_text(SUMMARY_TEXT), _usage_chunk(456))
        return _sse_response(*_sse_text("coord"))

    _install_llm(app, handler)
    try:
        ok, msg, body = _run_execute(
            app, client, h_admin1, gid, "spawn_subagent",
            {"purpose": "可写调研", "objective": "写文件", "mode": "wait", "writable": True},
        )
        assert ok is True and "已完成" in msg, body
        payload = json.loads(body)
        sid = payload["subagent_id"]
        _wait_hub_idle()
    finally:
        app.state.settings.llm_agents_enabled = False
        app.state.llm_transport = None

    detail = _detail(client, h_admin1, gid, sid)
    names = {t["name"] for t in detail["tools"]}
    assert WRITE_TOOLS <= names
    assert READONLY_TOOLS <= names
    ctx = detail["context"]
    assert ctx["tokens"] > 0 and ctx["limit"] > 0
    assert ctx["rounds"] == 1 and ctx["used_tokens"] == 456
    assert [p["key"] for p in ctx["parts"]] == ["system", "tools", "context", "task", "history"]


def test_never_run_subagent_has_tools_and_null_context(client, h_admin1, app):
    """从未执行过的子 Agent（如模型配置缺失直接失败）tools 仍可见，context 为 None。"""
    from app.models import SubagentSession

    configure_agent(client, h_admin1)
    _, g = _setup(client, h_admin1, "子Agent未运行")
    gid = g["id"]
    with app.state.session_factory() as db:
        sess = SubagentSession(
            goal_id=gid, title="未运行", objective="调研", mode="wait", status="failed", writable=False,
        )
        db.add(sess)
        db.commit()
        sid = int(sess.id)
    detail = _detail(client, h_admin1, gid, sid)
    assert detail["context"] is None and detail["context_used_tokens"] is None
    assert "read_project_config" in {t["name"] for t in detail["tools"]}
    assert not (WRITE_TOOLS & {t["name"] for t in detail["tools"]})

    # 权限不变：同企业未共享 404（其他用户不可见）
    r = client.get(f"/api/v1/goals/{gid}/subagents/{sid}", headers=h_admin1)
    assert r.status_code == 200

def test_context_info_column_added_to_old_db(tmp_path):
    """旧库 subagent_sessions 没有 context_info 列：_add_missing_columns 自动补可空列。"""
    from sqlalchemy import create_engine, inspect, text

    from app.db.session import _add_missing_columns

    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE subagent_sessions (id INTEGER PRIMARY KEY, goal_id INTEGER NOT NULL, "
            "title VARCHAR(200) NOT NULL, objective TEXT NOT NULL, mode VARCHAR(20) NOT NULL, "
            "writable BOOLEAN NOT NULL DEFAULT 0, status VARCHAR(20) NOT NULL)"
        ))
        conn.execute(text(
            "INSERT INTO subagent_sessions (id, goal_id, title, objective, mode, status) "
            "VALUES (1, 1, 't', 'o', 'wait', 'done')"
        ))
    _add_missing_columns(engine)
    cols = {c["name"] for c in inspect(engine).get_columns("subagent_sessions")}
    assert "context_info" in cols
    with engine.connect() as conn:
        assert conn.execute(text("SELECT context_info FROM subagent_sessions")).scalar() is None
