"""平台内置 Wiki 本地检索测试（backend/app/services/wiki.py + /api/v1/wiki/*）。

覆盖：文档加载、纯本地全文检索（大小写不敏感 / 多关键词 AND / section 过滤 / 排序 / 锚点）、
参数校验、Agent 工具定义与分发（wiki_search / wiki_read）、四类 Agent 与子 Agent 工具注入、
REST 端点（未登录 401、sections / search / docs、404 与 422）。

全部纯本地：只读 ``backend/app/wiki_docs/*.md``，不联网、不依赖 LLM 或搜索 provider。
"""

from __future__ import annotations

import json

import pytest

from app.services import agent as agent_svc
from app.services import coordinator, research_director_chat, subagents, wiki


@pytest.fixture(autouse=True)
def _fresh_wiki_cache():
    wiki.clear_cache()
    yield
    wiki.clear_cache()


def _names(tools: list[dict]) -> set[str]:
    return {str((t.get("function") or {}).get("name") or "") for t in tools}


# ---------------------------------------------------------------- 文档加载
def test_load_docs_returns_all_wiki_docs():
    docs = wiki.load_docs()
    assert len(docs) >= 5
    ids = {d["id"] for d in docs}
    assert {"overview", "webhook", "notifications-api", "evolution", "database", "upgrade"} <= ids
    for doc in docs:
        for key in ("id", "title", "section", "text", "headings"):
            assert key in doc
        assert doc["id"] and doc["title"] and doc["section"] and doc["text"]
        assert isinstance(doc["headings"], list) and doc["headings"]
        for heading in doc["headings"]:
            assert heading["level"] >= 1 and heading["text"]
            # 锚点一律不带 # 前缀（前端用 document.getElementById(anchor) 定位）
            assert heading["anchor"] and not heading["anchor"].startswith("#")

    # 围栏代码块里的 # 注释行不应被当作标题
    webhook = wiki.get_doc("webhook")
    assert webhook is not None
    heading_texts = {h["text"] for h in webhook["headings"]}
    assert "receiver.py" not in heading_texts
    assert any("FastAPI（Python）" in text for text in heading_texts)

    # 按文档 id 查找（大小写不敏感），不存在返回 None
    assert wiki.get_doc("WEBHOOK")["id"] == "webhook"
    assert wiki.get_doc("no-such-doc") is None


def test_sections_lists_all_sections():
    sections = wiki.sections()
    ids = [s["id"] for s in sections]
    assert ids[:2] == ["overview", "webhook"]
    assert {"overview", "webhook", "notifications-api", "evolution", "database", "upgrade"} <= set(ids)
    for section in sections:
        assert section["doc_count"] >= 1 and section["title"]


# ---------------------------------------------------------------- 检索
def test_search_webhook_hits_and_case_insensitive():
    lower = wiki.search("webhook")
    upper = wiki.search("WEBHOOK")
    mixed = wiki.search("Webhook")
    assert lower["total"] >= 1
    assert [r["id"] for r in lower["results"]] == [r["id"] for r in upper["results"]]
    assert [r["id"] for r in lower["results"]] == [r["id"] for r in mixed["results"]]
    assert mixed["query"] == "Webhook"
    assert mixed["results"][0]["id"] == "webhook"
    for hit in mixed["results"]:
        assert not str(hit["anchor"]).startswith("#")


def test_search_multi_keyword_and_semantics():
    single = wiki.search("Webhook")
    both = wiki.search("Webhook 幂等")
    assert both["total"] <= single["total"]
    assert both["total"] >= 1
    assert {r["id"] for r in both["results"]} <= {r["id"] for r in single["results"]}
    # 「Webhook」命中标题(100)，「幂等」命中 summary(40)，多关键词分数累加
    first = both["results"][0]
    assert first["id"] == "webhook" and first["score"] == 140.0
    assert first["matched_in"] == ["title", "summary"]


def test_search_section_filter_and_limit():
    filtered = wiki.search("Webhook", section="webhook")
    assert filtered["total"] == 1
    assert [r["id"] for r in filtered["results"]] == ["webhook"]
    assert wiki.search("Webhook", section="database")["total"] == 0
    # limit 截断：total 为截断前命中文档总数
    full = wiki.search("通知")
    assert full["total"] > 1
    limited = wiki.search("通知", limit=1)
    assert limited["total"] == full["total"]
    assert len(limited["results"]) == 1


def test_search_results_sorted_by_score_desc():
    result = wiki.search("数据库 PostgreSQL")
    scores = [r["score"] for r in result["results"]]
    assert scores == sorted(scores, reverse=True)
    assert result["results"][0]["id"] == "database" and scores[0] == 200.0


def test_heading_match_anchor_is_slug_without_hash():
    result = wiki.search("FastAPI")
    assert result["total"] == 1
    hit = result["results"][0]
    assert hit["id"] == "webhook"
    assert "heading" in hit["matched_in"]
    assert hit["anchor"] == "fastapi-python"
    assert not hit["anchor"].startswith("#")


@pytest.mark.parametrize("kwargs", [
    {"query": ""},
    {"query": "   "},
    {"query": "x", "limit": 0},
    {"query": "x", "limit": 21},
    {"query": "x", "limit": -1},
    {"query": "x", "limit": "abc"},
    {"query": "x" * (wiki.QUERY_MAX_CHARS + 1)},
])
def test_search_validation_errors(kwargs):
    params = dict(kwargs)
    query = params.pop("query")
    with pytest.raises(ValueError):
        wiki.search(query, **params)


# ---------------------------------------------------------------- Agent 工具
def test_tool_definitions_and_dispatch():
    defs = {d["function"]["name"]: d["function"] for d in wiki.tool_definitions()}
    assert set(defs) == {wiki.WIKI_SEARCH_TOOL, wiki.WIKI_READ_TOOL}
    for fn in defs.values():
        assert "purpose" in fn["parameters"]["required"]
        assert fn["parameters"]["additionalProperties"] is False
    assert "query" in defs["wiki_search"]["parameters"]["required"]
    assert "doc_id" in defs["wiki_read"]["parameters"]["required"]

    ok, summary, body = wiki.run_wiki_tool(
        "wiki_search", {"purpose": "查文档", "query": "Webhook", "limit": 2},
    )
    assert ok is True
    assert "命中" in summary and "Webhook" in summary
    items = json.loads(body)
    assert isinstance(items, list) and 1 <= len(items) <= 2
    for item in items:
        assert {"id", "title", "section", "anchor", "snippet"} <= set(item)
        assert item["anchor"] and not item["anchor"].startswith("#")

    ok, summary, body = wiki.run_wiki_tool("wiki_read", {"purpose": "读文档", "doc_id": "webhook"})
    assert ok is True
    assert "Webhook" in summary
    assert "# Webhook 接入" in body

    ok, summary, _ = wiki.run_wiki_tool("wiki_read", {"purpose": "读文档", "doc_id": "no-such-doc"})
    assert ok is False and "no-such-doc" in summary

    ok, _, _ = wiki.run_wiki_tool("wiki_search", {"purpose": "查文档", "query": "  "})
    assert ok is False
    ok, _, _ = wiki.run_wiki_tool("unknown_tool", {"purpose": "x"})
    assert ok is False

    assert wiki.is_wiki_tool("wiki_search") and wiki.is_wiki_tool("wiki_read")
    assert not wiki.is_wiki_tool("web_search")
    assert wiki.tool_label("wiki_read") == "平台 Wiki 阅读"


def test_wiki_tools_injected_into_agent_tool_lists():
    for fn in (
        agent_svc._draft_tools_for,
        agent_svc._workspace_tools_for,
        coordinator._chat_tools_for,
        research_director_chat._director_tools,
    ):
        got = _names(fn(None, 1))
        assert {"wiki_search", "wiki_read"} <= got, fn.__name__
    for writable in (False, True):
        assert {"wiki_search", "wiki_read"} <= _names(subagents.subagent_tools(writable=writable))
    assert {"wiki_search", "wiki_read"} <= set(subagents.READONLY_COORDINATOR_TOOLS)

    # 子 Agent 工具分派：wiki 工具无需数据库即可执行
    ok, summary, _ = subagents._run_subagent_tool(
        None, 1, 1, "wiki_search", {"purpose": "查文档", "query": "Webhook"},
    )
    assert ok is True and "命中" in summary

    # 协调者 / 训练专家的提示词规则里有 wiki 说明
    assert "wiki_search" in coordinator.COORDINATOR_TOOL_RULE
    assert "wiki_search" in research_director_chat.DIRECTOR_CHAT_ROLE_RULE


# ---------------------------------------------------------------- REST
def test_wiki_rest_requires_login(client):
    for path in (
        "/api/v1/wiki/sections",
        "/api/v1/wiki/search?q=Webhook",
        "/api/v1/wiki/docs/webhook",
    ):
        assert client.get(path).status_code == 401


def test_wiki_rest_sections_and_search(client, h_admin1):
    r = client.get("/api/v1/wiki/sections", headers=h_admin1)
    assert r.status_code == 200, r.text
    sections = r.json()["sections"]
    assert any(s["id"] == "webhook" for s in sections)

    r = client.get("/api/v1/wiki/search", headers=h_admin1, params={"q": "Webhook"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["query"] == "Webhook"
    assert data["total"] >= 1 and data["results"]
    first = data["results"][0]
    assert first["id"] == "webhook"
    assert {"id", "title", "section", "anchor", "snippet", "score", "matched_in"} <= set(first)
    assert isinstance(first["matched_in"], list)
    assert first["anchor"] and not first["anchor"].startswith("#")

    r = client.get(
        "/api/v1/wiki/search", headers=h_admin1,
        params={"q": "Webhook", "section": "database"},
    )
    assert r.status_code == 200 and r.json()["total"] == 0

    # 空查询 / limit 越界 → 422
    assert client.get("/api/v1/wiki/search", headers=h_admin1, params={"q": ""}).status_code == 422
    assert client.get(
        "/api/v1/wiki/search", headers=h_admin1, params={"q": "Webhook", "limit": 999},
    ).status_code == 422


def test_wiki_rest_doc_and_404(client, h_admin1):
    r = client.get("/api/v1/wiki/docs/webhook", headers=h_admin1)
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["id"] == "webhook" and doc["section"] == "webhook"
    assert "Webhook" in doc["markdown"] and doc["headings"]
    for heading in doc["headings"]:
        assert heading["anchor"] and not heading["anchor"].startswith("#")

    assert client.get("/api/v1/wiki/docs/no-such-doc", headers=h_admin1).status_code == 404
