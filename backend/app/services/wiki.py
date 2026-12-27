"""平台内置 Wiki 本地检索：内容源、纯本地全文检索、REST 查询与 Agent 工具。

与 ``web_search.py``（联网搜索 / 内网站点）完全独立：本服务只读取 ``backend/app/wiki_docs/`` 下的
Markdown 文档（由前端 ``/wiki`` 接入文档搬运而来），**不发起任何 HTTP 请求、不依赖任何搜索 provider 配置**，
因此 ``wiki_search`` / ``wiki_read`` 在任何部署环境下始终可用。

内容源结构：

- 每个 ``.md`` 文件首行是 HTML 注释元数据：``<!-- title: 标题 | section: 章节 | summary: 摘要 -->``；
- 主 section 锚点沿用前端 ``WikiView.vue`` 的 ``<section id="...">`` 规则（overview / webhook /
  notifications-api / database / upgrade）；
- 小标题锚点用 ``slug(标题文本)``（小写、非字母数字转 ``-``、压缩连续 ``-``、去掉首尾 ``-``）保持稳定。

检索算法（中文友好）：

- query 与文本都做**连续子串**匹配（中文不分词），大小写不敏感；
- 支持按空白 / 标点切分的多个关键词 **AND 语义**（全部命中才入选）；
- 打分：标题命中权重最高、summary 次之、小标题（headings）次之、正文再次；
- 排序按分数降序，同分按章节顺序（文件加载顺序）稳定排序；
- ``snippet`` 为首个命中位置前后各约 60 字的纯文本片段（去掉 Markdown 标记、压缩空白）。

Agent 工具（与 web_search 的 ``(ok, summary, body)`` 风格一致）：

- ``wiki_search``：``{"purpose", "query", "limit"?, "section"?}`` → summary 形如
  ``在平台 Wiki 中检索「xxx」：命中 N 条``，body 为 JSON 列表（title / section / anchor / snippet / id）；
- ``wiki_read``：``{"purpose", "doc_id"}`` → 返回该篇 Markdown（截断 8000 字）。
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

log = __import__("logging").getLogger("orbit.wiki")

WIKI_SEARCH_TOOL = "wiki_search"
WIKI_READ_TOOL = "wiki_read"
WIKI_TOOL_NAMES = (WIKI_SEARCH_TOOL, WIKI_READ_TOOL)
WIKI_TOOL_LABELS = {WIKI_SEARCH_TOOL: "平台 Wiki 检索", WIKI_READ_TOOL: "平台 Wiki 阅读"}

# 文档目录：backend/app/wiki_docs/
DOCS_DIR = Path(__file__).resolve().parent.parent / "wiki_docs"

QUERY_MAX_CHARS = 300
LIMIT_DEFAULT = 10
LIMIT_MAX = 20
LIMIT_MIN = 1
SNIPPET_CONTEXT_CHARS = 60
SNIPPET_MAX_CHARS = 240
READ_MAX_CHARS = 8000
RESULT_MAX_CHARS = 12000

# 主 section 顺序（与前端 WikiView 的目录顺序一致；不在该表中的 section 排在最后，按 id 排序）
SECTION_ORDER = ("overview", "webhook", "status", "troubleshooting", "notifications-api", "evolution", "database", "upgrade")

_META_RE = re.compile(r"^\s*<!--\s*(.*?)\s*-->\s*$", re.DOTALL)
_META_FIELD_RE = re.compile(r"(title|section|summary)\s*:\s*(.*?)(?=\s*\|\s*(?:title|section|summary)\s*:|$)", re.DOTALL)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$", re.MULTILINE)
_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```")
_INLINE_CODE_RE = re.compile(r"`([^`]*)`")
_MD_MARKUP_RE = re.compile(r"([*_]{1,3}|\[|\]\([^)]*\))")
_WS_RE = re.compile(r"\s+")


# ---------------------------------------------------------------- slug / anchors


def slugify(text: str) -> str:
    """把标题文本转成稳定锚点：小写、非字母数字（含中文按 Unicode 字母对待）转 ``-``、压缩连续 ``-``、去首尾 ``-``。"""
    raw = str(text or "").strip().lower()
    out: list[str] = []
    for ch in raw:
        if ch.isalnum():
            out.append(ch)
        else:
            out.append("-")
    slug = re.sub(r"-{2,}", "-", "".join(out)).strip("-")
    return slug


def _section_rank(section: str) -> tuple[int, str]:
    """章节排序键：已知章节按 SECTION_ORDER，未知排最后按字典序。"""
    value = str(section or "").strip().lower()
    try:
        return (SECTION_ORDER.index(value), value)
    except ValueError:
        return (len(SECTION_ORDER), value)


# ---------------------------------------------------------------- doc loading


class WikiDoc(dict):
    """一篇 Wiki 文档：{id, title, section, summary, text, plain, body, headings, code_blocks, order}。"""


_cache: dict[str, Any] = {"docs": [], "stamp": None}
_cache_lock = threading.Lock()


def clear_cache() -> None:
    """清空文档缓存（测试用）。"""
    with _cache_lock:
        _cache["docs"] = []
        _cache["stamp"] = None


def _parse_meta(first_line: str) -> dict:
    """解析首行 ``<!-- title: ... | section: ... | summary: ... -->`` 元数据。"""
    match = _META_RE.match(first_line or "")
    if match is None:
        return {}
    out: dict[str, str] = {}
    for field_match in _META_FIELD_RE.finditer(match.group(1)):
        key = field_match.group(1).strip().lower()
        value = _WS_RE.sub(" ", field_match.group(2) or "").strip()
        if key in ("title", "section", "summary"):
            out[key] = value
    return out


def _plain_text(markdown: str) -> str:
    """把 Markdown 转成纯文本（去掉代码块、行内代码、加粗 / 链接标记、压缩空白）。"""
    text = _CODE_BLOCK_RE.sub(" ", markdown)
    text = _INLINE_CODE_RE.sub(r"\1", text)
    text = _MD_MARKUP_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()


def _code_blocks(markdown: str) -> list[str]:
    return [match.group(0) for match in _CODE_BLOCK_RE.finditer(markdown)]


def _strip_fenced_blocks(markdown: str) -> str:
    """去掉围栏代码块（``` ... ```）内的内容，只保留代码块外的行（行数不变）。"""
    out: list[str] = []
    in_fence = False
    for line in markdown.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            out.append("")
            continue
        out.append("" if in_fence else line)
    return "\n".join(out)


def _headings(markdown: str, section: str) -> list[dict]:
    """解析 ``#{level} 标题`` 列表（忽略围栏代码块里的 ``#`` 注释行）。

    h2 等级的主标题锚点用 section（页面 ``<section id="...">``），其余小标题用 slug(标题文本)；
    ``anchor`` 均**不带** ``#`` 前缀（前端用 ``document.getElementById(anchor)`` 定位）。
    """
    out: list[dict] = []
    for match in _HEADING_RE.finditer(_strip_fenced_blocks(markdown)):
        level = len(match.group(1))
        text = _WS_RE.sub(" ", match.group(2) or "").strip()
        if not text:
            continue
        if level == 2:
            anchor = section
        else:
            anchor = slugify(text)
        out.append({"level": level, "text": text, "anchor": anchor})
    return out


def _load_one(path: Path, order: int) -> WikiDoc:
    raw = path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    meta = _parse_meta(lines[0]) if lines else {}
    section = str(meta.get("section") or "").strip()
    doc_id = path.stem
    title = str(meta.get("title") or "").strip() or doc_id
    summary = str(meta.get("summary") or "").strip()
    # 元数据首行不计入正文
    body = "\n".join(lines[1:]).strip() if lines else raw.strip()
    return WikiDoc(
        id=doc_id,
        title=title,
        section=section or doc_id,
        summary=summary,
        text=body,
        plain=_plain_text(body),
        body=body,
        headings=_headings(body, section or doc_id),
        code_blocks=_code_blocks(body),
        order=order,
    )


def _doc_stamp() -> tuple:
    """目录内全部 .md 的 (文件名, mtime) 戳，用于缓存失效判断。"""
    try:
        return tuple(
            (p.name, p.stat().st_mtime_ns)
            for p in sorted(DOCS_DIR.glob("*.md"))
        )
    except OSError:
        return ()


def load_docs() -> list[WikiDoc]:
    """读取 ``wiki_docs`` 目录下全部 ``.md`` 文档（按 section 顺序 + 文件名稳定排序）。

    进程内缓存：目录内文件的 mtime 戳未变时直接返回缓存；调用 ``clear_cache()`` 可强制重载。
    """
    stamp = _doc_stamp()
    with _cache_lock:
        if _cache["stamp"] == stamp and _cache["docs"]:
            return _cache["docs"]
    docs = []
    for order, path in enumerate(sorted(DOCS_DIR.glob("*.md"))):
        try:
            docs.append(_load_one(path, order))
        except OSError as exc:  # noqa: BLE001 单个文件读取失败不影响其余文档
            log.warning("读取 Wiki 文档 %s 失败：%s", path.name, exc.__class__.__name__)
    docs.sort(key=lambda d: (_section_rank(d["section"]), str(d["id"])))
    with _cache_lock:
        _cache["docs"] = docs
        _cache["stamp"] = stamp
    return docs


def get_doc(doc_id: str) -> WikiDoc | None:
    """按文档 id（文件名去扩展名）取整篇文档；不存在返回 None。"""
    key = str(doc_id or "").strip().lower()
    for doc in load_docs():
        if str(doc["id"]).lower() == key:
            return doc
    return None


def sections() -> list[dict]:
    """章节清单（供前端搜索框筛选下拉与测试）：``[{id, title, summary, doc_count}]``，按章节顺序。"""
    counts: dict[str, dict] = {}
    for doc in load_docs():
        section = str(doc["section"])
        entry = counts.setdefault(section, {"id": section, "title": "", "summary": "", "doc_count": 0})
        entry["doc_count"] += 1
        if not entry["title"]:
            entry["title"] = str(doc["title"])
            entry["summary"] = str(doc["summary"])
    out = [counts[key] for key in counts]
    out.sort(key=lambda s: _section_rank(s["id"]))
    return out


# ---------------------------------------------------------------- search


def _split_terms(query: str) -> list[str]:
    """把 query 按空白 / 标点切分成关键词（保留中文字符的连续子串；大小写不敏感）。"""
    raw = str(query or "").strip()
    if not raw:
        return []
    parts = re.split(r"[\s,，、;；/\\|!\?？。·~`@#$%^&*()_+=\"'\[\]{}<>:：]+", raw)
    return [p for p in parts if p.strip()]


# matched_in 字段展示顺序（未列出的字段排在最后，不会因未知值抛错）
_MATCH_FIELD_ORDER = {"title": 0, "summary": 1, "heading": 2, "body": 3}


def _score_doc(doc: WikiDoc, terms: list[str]) -> tuple[float, str] | None:
    """对单篇文档按全部关键词（AND 语义）打分。

    返回 ``(score, matched_in)``；任一关键词未命中返回 None。
    权重：标题 100、summary 40、小标题 20、正文 4（每个关键词取其最高命中档位，多关键词分数累加）。
    """
    score = 0.0
    matched_in: set[str] = set()
    positions: list[int] = []
    for term in terms:
        needle = term.lower()
        best = 0.0
        where = ""
        pos = -1
        title = doc["title"].lower()
        if needle in title:
            best, where, pos = 100.0, "title", title.find(needle)
        summary = doc["summary"].lower()
        if best == 0 and needle in summary:
            best, where, pos = 40.0, "summary", summary.find(needle)
        if best == 0:
            for heading in doc["headings"]:
                head_text = str(heading.get("text") or "").lower()
                if needle in head_text:
                    best, where = 20.0, "heading"
                    break
        plain = doc["plain"].lower()
        if best == 0 and needle in plain:
            best, where, pos = 4.0, "body", plain.find(needle)
        if best == 0:
            return None
        score += best
        if where:
            matched_in.add(where)
        if pos >= 0:
            positions.append(pos)
    ordered = sorted(matched_in, key=lambda key: _MATCH_FIELD_ORDER.get(key, len(_MATCH_FIELD_ORDER)))
    return score, "+".join(ordered)


def _snippet(plain: str, terms: list[str], context: int = SNIPPET_CONTEXT_CHARS) -> str:
    """首个命中位置前后各约 ``context`` 字的纯文本片段（已去 Markdown 标记、压缩空白）。"""
    lowered = plain.lower()
    pos = -1
    for term in terms:
        idx = lowered.find(term.lower())
        if idx >= 0 and (pos < 0 or idx < pos):
            pos = idx
    if pos < 0:
        return plain[:SNIPPET_MAX_CHARS]
    start = max(0, pos - context)
    end = min(len(plain), pos + len(terms[0]) + context)
    text = plain[start:end]
    if start > 0:
        text = "…" + text
    if end < len(plain):
        text = text + "…"
    return text[:SNIPPET_MAX_CHARS]


def search(query: str, *, limit: int = LIMIT_DEFAULT, section: str | None = None) -> dict:
    """纯本地全文检索平台 Wiki 文档；不发起任何网络请求。

    返回 ``{"query", "total", "results": [{id, title, section, anchor, snippet, score, matched_in}]}``。
    ``matched_in`` 为命中字段列表（按 title / summary / heading / body 顺序，如 ``["title", "body"]``）。
    ``total`` 为命中文档总数（截断前）；结果按分数降序、同分按章节顺序稳定排序。
    空查询抛 ``ValueError``；``limit`` 超出 1–20 抛 ``ValueError``。

    ``anchor`` 规则（**不带** ``#`` 前缀，前端用 ``document.getElementById(anchor)`` 定位）：
    标题 / summary 命中用该篇主 section 锚点（如 ``webhook``）；小标题命中用 ``slug(标题文本)``；
    正文命中给主 section 锚点（前端页面内定位到章节起点）。
    """
    raw_query = str(query or "").strip()
    if not raw_query:
        raise ValueError("搜索词不能为空")
    if len(raw_query) > QUERY_MAX_CHARS:
        raise ValueError(f"搜索词过长（最多 {QUERY_MAX_CHARS} 字）")
    try:
        limit = int(limit)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"limit 需在 {LIMIT_MIN}–{LIMIT_MAX} 之间") from exc
    if limit < LIMIT_MIN or limit > LIMIT_MAX:
        raise ValueError(f"limit 需在 {LIMIT_MIN}–{LIMIT_MAX} 之间")
    terms = _split_terms(raw_query)
    if not terms:
        raise ValueError("搜索词不能为空")
    section_filter = str(section or "").strip().lower() or None

    hits: list[dict] = []
    for doc in load_docs():
        if section_filter and str(doc["section"]).lower() != section_filter:
            continue
        scored = _score_doc(doc, terms)
        if scored is None:
            continue
        score, matched_in = scored
        matched_fields = [field for field in matched_in.split("+") if field]
        # 锚点（不带 # 前缀）：heading 命中给该小标题 slug，否则给主 section 锚点
        anchor = str(doc["section"])
        if "heading" in matched_fields:
            for heading in doc["headings"]:
                head_text = str(heading.get("text") or "").lower()
                if any(t.lower() in head_text for t in terms):
                    heading_anchor = str(heading.get("anchor") or "").strip().lstrip("#")
                    anchor = heading_anchor or anchor
                    break
        hits.append({
            "id": doc["id"],
            "title": doc["title"],
            "section": doc["section"],
            "anchor": anchor,
            "snippet": _snippet(doc["plain"], terms),
            "score": round(score, 1),
            "matched_in": matched_fields,
        })
    hits.sort(key=lambda h: (-float(h["score"]), _section_rank(h["section"]), str(h["id"])))
    return {"query": raw_query, "total": len(hits), "results": hits[:limit]}


# ---------------------------------------------------------------- agent tools


def _tool(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {"purpose": {"type": "string"}, **properties},
                "required": ["purpose", *required],
                "additionalProperties": False,
            },
        },
    }


def tool_definitions() -> list[dict]:
    """注入给 Agent 的 Wiki 工具定义（始终可用，不依赖任何搜索 provider 配置）。"""
    return [
        _tool(
            WIKI_SEARCH_TOOL,
            "平台 Wiki 检索：在 Orbit 平台内置的接入文档（/wiki 页面，含 Webhook 接入、站内通知 API、"
            "数据库切换与环境升级指南）中做本地全文检索，不联网。"
            "返回 JSON 列表（title / section / anchor / snippet / id；anchor 为不含 # 的锚点）；"
            "需要完整内容时用 wiki_read 按 id 阅读。",
            {
                "query": {
                    "type": "string",
                    "description": "搜索关键词（1–300 字；多个关键词为 AND 语义，全部命中才入选）",
                    "minLength": 1,
                    "maxLength": QUERY_MAX_CHARS,
                },
                "limit": {
                    "type": "integer",
                    "description": f"返回结果条数（{LIMIT_MIN}–{LIMIT_MAX}，默认 {LIMIT_DEFAULT}）",
                    "minimum": LIMIT_MIN,
                    "maximum": LIMIT_MAX,
                    "default": LIMIT_DEFAULT,
                },
                "section": {
                    "type": "string",
                    "description": "可选：只搜某章节（overview / webhook / notifications-api / database / upgrade）",
                    "maxLength": 40,
                },
            },
            ["query"],
        ),
        _tool(
            WIKI_READ_TOOL,
            "平台 Wiki 阅读：按文档 id 读取 Orbit 平台内置接入文档（/wiki）的完整 Markdown 原文（截断 8000 字）。"
            "可先用 wiki_search 检索拿到文档 id。",
            {
                "doc_id": {
                    "type": "string",
                    "description": "文档 id（如 overview / webhook / notifications-api / database / upgrade）",
                    "minLength": 1,
                    "maxLength": 100,
                },
            },
            ["doc_id"],
        ),
    ]


def is_wiki_tool(name: str | None) -> bool:
    return str(name or "").strip() in WIKI_TOOL_NAMES


def tool_label(name: str | None) -> str:
    """工具调用事件 / 轨迹里展示用的中文标签。"""
    return WIKI_TOOL_LABELS.get(str(name or "").strip(), "平台 Wiki")


def run_wiki_tool(name: str, args: dict | None) -> tuple[bool, str, str]:
    """执行 Wiki 工具调用，返回 ``(ok, summary, body)``，与 ``web_search.dispatch`` 风格一致（永不抛异常）。"""
    args = args if isinstance(args, dict) else {}
    name = str(name or "").strip()
    if name == WIKI_SEARCH_TOOL:
        query = str(args.get("query") or "").strip()
        if not query:
            return False, "搜索词不能为空", "参数 query 必填（1–300 字）"
        section = str(args.get("section") or "").strip() or None
        limit_raw = args.get("limit", LIMIT_DEFAULT)
        try:
            limit = int(limit_raw) if limit_raw is not None and limit_raw != "" else LIMIT_DEFAULT
        except (TypeError, ValueError):
            limit = LIMIT_DEFAULT
        limit = max(LIMIT_MIN, min(LIMIT_MAX, limit))
        try:
            result = search(query, limit=limit, section=section)
        except ValueError as exc:
            return False, str(exc), ""
        items = [
            {
                "id": r["id"], "title": r["title"], "section": r["section"],
                "anchor": r["anchor"], "snippet": r["snippet"],
            }
            for r in result["results"]
        ]
        body = json.dumps(items, ensure_ascii=False, indent=2)
        if len(body) > RESULT_MAX_CHARS:
            body = body[:RESULT_MAX_CHARS] + "\n…（内容过长，已截断）"
        summary = f"在平台 Wiki 中检索「{result['query']}」：命中 {result['total']} 条"
        if not items:
            return True, summary, "[]"
        return True, summary, body
    if name == WIKI_READ_TOOL:
        doc_id = str(args.get("doc_id") or "").strip()
        if not doc_id:
            return False, "文档 id 不能为空", "参数 doc_id 必填（可先用 wiki_search 检索拿到文档 id）"
        doc = get_doc(doc_id)
        if doc is None:
            return False, f"未找到文档：{doc_id[:60]}", (
                "可用文档 id：" + "、".join(str(d["id"]) for d in load_docs())
            )
        markdown = str(doc["text"])[:READ_MAX_CHARS]
        if len(str(doc["text"])) > READ_MAX_CHARS:
            markdown += "\n…（内容过长，已截断）"
        heading_text = "、".join(
            f"h{h['level']} {h['text']}" for h in doc["headings"]
        )
        body = (
            f"# {doc['title']}\n\n（章节：{doc['section']}；锚点 id：{doc['section']}）\n\n"
            f"{markdown}"
        )
        if heading_text:
            body += f"\n\n---\n小标题索引：{heading_text}"
        return True, f"读取平台 Wiki 文档「{doc['title']}」", body
    return False, f"未知工具：{name}", ""
