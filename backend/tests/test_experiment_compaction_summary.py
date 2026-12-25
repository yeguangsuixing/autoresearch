"""上下文自动压缩事件携带摘要正文：helper 提取、trace 暴露与 Markdown 导出。"""

from __future__ import annotations

from app.services.agent import (
    EXP_AGENT_SUMMARY_LEGACY_PREFIX,
    EXP_AGENT_SUMMARY_PREFIX,
    EXP_AGENT_SUMMARY_SUFFIX,
    _compact_workspace_messages,
    _compaction_event_summary,
)
from app.services.chat_export import _render_agent_event
from tests.test_experiment_agent_export import _create_exp, _seed_events


class _FakeLLM:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.prompts: list[str] = []

    def chat(self, messages, **_kwargs):
        self.prompts.append(str(messages[1]["content"]))
        return {"content": self.reply}


def _msg(content: str) -> list[dict]:
    return [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "TASK"},
        {"role": "user", "content": content},
    ]


def test_compaction_event_summary_extracts_current_and_legacy_prefix():
    current = EXP_AGENT_SUMMARY_PREFIX + "当前摘要正文" + EXP_AGENT_SUMMARY_SUFFIX
    assert _compaction_event_summary(_msg(current)) == "当前摘要正文"
    legacy = EXP_AGENT_SUMMARY_LEGACY_PREFIX + "旧摘要正文"
    assert _compaction_event_summary(_msg(legacy)) == "旧摘要正文"


def test_compaction_event_summary_returns_empty_for_non_summary_or_short_list():
    assert _compaction_event_summary(_msg("普通用户消息")) == ""
    assert _compaction_event_summary([{"role": "system", "content": "SYS"}]) == ""
    assert _compaction_event_summary([]) == ""
    assert _compaction_event_summary(_msg(EXP_AGENT_SUMMARY_PREFIX)) == ""
    assert _compaction_event_summary([None, None, "not-a-dict"]) == ""


def test_compaction_event_summary_clips_to_4000():
    body = "甲" * 5000
    clipped = _compaction_event_summary(_msg(EXP_AGENT_SUMMARY_PREFIX + body + EXP_AGENT_SUMMARY_SUFFIX))
    assert len(clipped) == 4000
    assert clipped == body[:4000]


def test_compaction_event_summary_from_compact_workspace_messages():
    messages = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "TASK"},
        {"role": "assistant", "content": "步骤1"},
        {"role": "assistant", "content": "步骤2"},
        {"role": "assistant", "content": "最近"},
        {"role": "assistant", "content": "最后"},
    ]
    fake = _FakeLLM("模型生成的压缩摘要正文")
    folded = _compact_workspace_messages(fake, {"temperature": 0.2}, messages, keep_recent=2)
    assert folded is not None
    new_messages, _count, _start, _end = folded
    body = _compaction_event_summary(new_messages)
    assert body == "模型生成的压缩摘要正文"
    assert EXP_AGENT_SUMMARY_PREFIX not in body
    assert "续接约束" not in body


def test_trace_dto_exposes_compaction_summary(app, client, h_admin1):
    _, _, exp_id = _create_exp(app, client, h_admin1, name="摘要追踪项目", goal_name="摘要追踪目标", serial=1)
    _seed_events(app, exp_id, [
        {
            "type": "compaction",
            "content": "上下文已自动压缩：约 30000 → 12000 tokens，保留最近 6 条",
            "meta": {
                "before_tokens": 30000, "after_tokens": 12000, "kept": 6, "folded": 4,
                "summary": "摘要：已读取 train.py 并运行验证。",
            },
        },
    ])
    r = client.get(f"/api/v1/experiments/{exp_id}/agent-trace", headers=h_admin1)
    assert r.status_code == 200, r.text
    events = r.json()["events"]
    assert len(events) == 1
    ev = events[0]
    assert ev["type"] == "compaction"
    assert ev["meta"]["summary"] == "摘要：已读取 train.py 并运行验证。"
    assert ev["meta"]["before_tokens"] == 30000


def test_export_includes_compaction_summary_block(app, client, h_admin1):
    _, _, exp_id = _create_exp(app, client, h_admin1, name="摘要导出项目", goal_name="摘要导出目标", serial=1)
    _seed_events(app, exp_id, [
        {
            "type": "compaction",
            "content": "上下文已自动压缩：约 30000 → 12000 tokens，保留最近 6 条",
            "meta": {
                "before_tokens": 30000, "after_tokens": 12000, "kept": 6,
                "summary": "摘要：已读取 train.py 并运行验证。",
            },
        },
    ])
    r = client.get(f"/api/v1/experiments/{exp_id}/agent-export", headers=h_admin1)
    assert r.status_code == 200, r.text
    content = r.json()["content"]
    assert "> 上下文压缩" in content
    assert "<details>\n<summary>压缩摘要</summary>" in content
    assert "摘要：已读取 train.py 并运行验证。" in content
    assert "</details>" in content


def test_export_omits_summary_block_when_absent_or_empty(app, client, h_admin1):
    _, _, exp_id = _create_exp(app, client, h_admin1, name="无摘要项目", goal_name="无摘要目标", serial=1)
    _seed_events(app, exp_id, [
        {
            "type": "compaction",
            "content": "上下文已自动压缩：约 30000 → 12000 tokens，保留最近 6 条",
            "meta": {"before_tokens": 30000, "after_tokens": 12000, "kept": 6},
        },
        {
            "type": "compaction",
            "content": "上下文已自动压缩：约 20000 → 9000 tokens，保留最近 4 条",
            "meta": {"before_tokens": 20000, "after_tokens": 9000, "kept": 4, "summary": "   "},
        },
    ])
    r = client.get(f"/api/v1/experiments/{exp_id}/agent-export", headers=h_admin1)
    assert r.status_code == 200, r.text
    content = r.json()["content"]
    assert content.count("> 上下文压缩") == 2
    assert "压缩摘要" not in content
    assert content.count("<details>") == 0

    # 直接渲染：空/缺失 summary 与旧版渲染一致
    meta_only = _render_agent_event({
        "type": "compaction",
        "content": "上下文已自动压缩：约 30000 → 12000 tokens，保留最近 6 条",
        "meta": {"before_tokens": 30000, "after_tokens": 12000, "kept": 6},
    })
    assert "<details>" not in meta_only
    assert meta_only == _render_agent_event({
        "type": "compaction",
        "content": "上下文已自动压缩：约 30000 → 12000 tokens，保留最近 6 条",
        "meta": {"before_tokens": 30000, "after_tokens": 12000, "kept": 6, "summary": ""},
    })
