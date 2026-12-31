"""实验报告导出为 Markdown。

内容完全来自 GET /experiments/{exp_id}/report 的同一份报告 DTO（build_report_payload），
只渲染报告中已有的字段，不补充、不推断任何未出现的数据；前端由 ReportDrawer.vue
格式化的展示文本在此按相同口径渲染为纯文本 / Markdown 表格。
"""

from __future__ import annotations

import math
import re
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.base import to_local, utcnow
from app.models import Experiment, Goal
from app.services.sim import build_report, report_experiments

SUPPORTED_FORMATS = ("markdown",)
METRICS_TABLE_COLUMNS = 6

AUTHOR_LABELS = {
    "coordinator": "协调者 Agent",
    "executor": "执行者 Agent",
    "verifier": "协调者复核",
}

UNSTARTED_NOTE = "本次实验未启动（服务重启时尚未提交训练），没有训练过程与指标；可以重派一个实验继续研究。"
NO_DOWNSTREAM_NOTE = "暂无后续实验引用本实验（实验刚完成或结果未被采纳）。"
DOMAIN_NOTE = "领域样本预览（合成音频 / 几何示意）未包含在 Markdown 导出中。"


def _check_format(export_format: str | None) -> str:
    value = (export_format or "markdown").strip().lower()
    if value not in SUPPORTED_FORMATS:
        raise HTTPException(status_code=422, detail=f"暂不支持导出格式：{export_format}（仅支持 markdown）")
    return value


def build_report_payload(db: Session, goal: Goal, exp: Experiment) -> dict:
    """组装实验报告完整 DTO（GET /experiments/{exp_id}/report 与 Markdown 导出共用）。"""
    from app.services import agent as agent_svc

    report = build_report(goal, exp, report_experiments(db, goal.id), db=db)
    agent_report = agent_svc.latest_experiment_report(db, goal.id, exp.serial)
    report["agent_report"] = agent_report
    if agent_report:
        if not isinstance(report.get("sections"), list):
            report["sections"] = []
        sections = report["sections"]
        summary = next((sec for sec in sections if isinstance(sec, dict) and sec.get("key") == "summary"), None)
        block = {
            "type": "agent_report",
            "title": "执行者 Agent 回报（模型生成）",
            "text": agent_report["report"],
            "lesson": agent_report["lesson"],
            "next_step": agent_report["next_step"],
            "model": agent_report["model"],
            "latency_ms": agent_report["latency_ms"],
            "created_at": agent_report["created_at"],
        }
        if summary is not None:
            # 合并进第七章（复核结论与经验沉淀），不再单列额外章节避免重复叙述
            blocks = summary.setdefault("blocks", [])
            if isinstance(blocks, list):
                blocks.append(block)
        else:
            sections.append({
                "key": "summary", "title": "七、复核结论与经验沉淀", "author": "verifier",
                "blocks": [block],
            })
    return report


# ---------------------------------------------------------------- 通用文本 / 表格工具

def _one_line(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _cell(value: Any) -> str:
    if value is None:
        return "—"
    text = re.sub(r"\r\n|\r|\n", " ", str(value))
    return text.replace("|", "\\|").strip()


def _code_fence(text: str) -> str:
    longest = max((len(m.group(0)) for m in re.finditer(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def _fenced(text: Any, lang: str = "") -> str:
    body = _text(text).rstrip("\n")
    if not body.strip():
        return ""
    fence = _code_fence(body)
    return f"{fence}{lang}\n{body}\n{fence}"


def _md_table(headers: list[Any], rows: list[Any], *, max_cols: int | None = None) -> str:
    head = [_cell(h) for h in headers or []]
    if max_cols is not None:
        head = head[:max_cols]
    if not head:
        return ""
    cols = len(head)
    body: list[list[str]] = []
    for row in rows or []:
        if isinstance(row, dict):
            raw_cells = [row.get(h) for h in headers[:cols]]
        elif isinstance(row, (list, tuple)):
            raw_cells = list(row)
        else:
            raw_cells = [row]
        cells = [_cell(c) for c in raw_cells[:cols]]
        cells.extend([""] * (cols - len(cells)))
        body.append(cells)
    if not body:
        return ""
    lines = ["| " + " | ".join(head) + " |", "| " + " | ".join(["---"] * cols) + " |"]
    lines.extend("| " + " | ".join(cells) + " |" for cells in body)
    return "\n".join(lines)


# ---------------------------------------------------------------- 指标 / 条件格式化（与 metricFormat.ts 同口径）

def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _num_text(num: float, digits: int = 4) -> str:
    if float(num).is_integer():
        return str(int(num))
    return f"{num:.{digits}f}".rstrip("0").rstrip(".")


def _value_text(value: Any) -> str:
    num = _number(value)
    return _num_text(num) if num is not None else _text(value)


def _metric_defs(report: dict) -> list[dict]:
    raw = report.get("metric_defs")
    return [d for d in raw if isinstance(d, dict)] if isinstance(raw, list) else []


def _def_by_key(defs: list[dict], key: Any) -> dict | None:
    if not key:
        return None
    for item in defs:
        if item.get("key") == key:
            return item
    return None


def _decimals(metric_def: dict | None) -> int:
    raw = metric_def.get("decimals") if metric_def else None
    if raw is None:
        return 2
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 2


def _fmt_metric_value(metric_def: dict | None, value: Any) -> str:
    num = _number(value)
    if num is None:
        return "—"
    if not metric_def or not metric_def.get("format"):
        return _num_text(num)
    decimals = _decimals(metric_def)
    fmt = metric_def.get("format")
    if fmt == "percent":
        return f"{num:.{decimals}f}%"
    if fmt == "integer":
        return str(int(round(num)))
    if fmt == "ms":
        return f"{num:.{decimals}f} ms"
    return f"{num:.{decimals}f}"


def _fmt_metric_delta(metric_def: dict | None, cur: Any, prev: Any) -> str:
    current = _number(cur)
    previous = _number(prev)
    if current is None or previous is None:
        return "—"
    delta = current - previous
    if metric_def and metric_def.get("format"):
        decimals = _decimals(metric_def)
        fmt = metric_def.get("format")
        sign = "+" if delta > 0 else ""
        if fmt == "percent":
            return f"{sign}{delta:.{decimals}f} pp"
        if fmt == "integer":
            rounded = int(round(delta))
            return ("+" if rounded > 0 else "") + str(rounded)
        if fmt == "ms":
            return f"{sign}{delta:.{decimals}f} ms"
        return f"{sign}{delta:.{decimals}f}"
    return ("+" if delta > 0 else "") + _num_text(delta)


def _condition_name(row: dict, defs: list[dict]) -> str:
    metric_def = _def_by_key(defs, row.get("metric")) or {}
    label = row.get("metric_label") or metric_def.get("label") or metric_def.get("name") or row.get("metric") or ""
    tests = [str(t) for t in (row.get("tests") or []) if t]
    scope = {"avg": "平均", "sum": "总"}.get(row.get("scope"), "")
    name = str(label)
    if scope and not name.startswith(scope):
        name = f"{scope}{name}"
    prefix = "、".join(tests)
    return f"{prefix} {name}".strip() if prefix else name.strip()


def _condition_requirement(row: dict, defs: list[dict]) -> str:
    if row.get("text"):
        return str(row.get("text"))
    metric_def = _def_by_key(defs, row.get("metric"))
    op = row.get("op")
    if op == "le":
        op_text = "≤"
    elif op == "ge":
        op_text = "≥"
    elif metric_def and metric_def.get("direction"):
        op_text = "≤" if metric_def.get("direction") == "le" else "≥"
    else:
        op_text = "≥"
    value = row.get("value")
    if value is None:
        val = "—"
    elif metric_def:
        val = _fmt_metric_value(metric_def, value)
    else:
        unit = str(row.get("unit") or "")
        if unit == "%":
            val = f"{value}%"
        elif unit:
            val = f"{value} {unit}"
        else:
            val = str(value)
    return f"{op_text} {val}"


def _condition_actual(row: dict, defs: list[dict]) -> str:
    raw = row.get("actual")
    if raw is None:
        return "—"
    metric_def = _def_by_key(defs, row.get("metric"))
    if metric_def:
        return _fmt_metric_value(metric_def, raw)
    num = _number(raw)
    if num is None:
        text = str(raw)
    else:
        rounded = math.floor(num * 1000 + 0.5) / 1000 if num >= 0 else -math.floor(-num * 1000 + 0.5) / 1000
        text = _num_text(rounded, 3)
    unit = str(row.get("unit") or "")
    if unit == "%":
        return f"{text}%"
    return f"{text} {unit}" if unit else text


def _condition_state(row: dict) -> str:
    if row.get("missing") or _number(row.get("actual")) is None:
        return "— 无数据"
    return "✓ 满足" if row.get("satisfied") else "✗ 未满足"


def _condition_results(report: dict) -> list:
    for container in (report, report.get("experiment"), report.get("header")):
        if isinstance(container, dict):
            raw = container.get("condition_results")
            if raw is not None:
                return raw if isinstance(raw, list) else []
    return []


def _test_metrics(report: dict) -> dict:
    experiment = report.get("experiment") if isinstance(report.get("experiment"), dict) else {}
    header = report.get("header") if isinstance(report.get("header"), dict) else {}
    for raw in (
        report.get("test_metrics"),
        report.get("best_test_metrics"),
        experiment.get("test_metrics"),
        header.get("test_metrics"),
    ):
        if raw is not None:
            return raw if isinstance(raw, dict) else {}
    return {}


def _test_columns(defs: list[dict], test_metrics: dict) -> list[dict]:
    with_tm = [d for d in defs if d.get("test_metric")]
    cols = list(with_tm) if with_tm else list(defs)
    covered = {c.get("key") for c in cols}
    for values in test_metrics.values():
        if not isinstance(values, dict):
            continue
        for key in values:
            if key in covered:
                continue
            existing = _def_by_key(defs, key)
            cols.append(existing or {"key": key, "label": key, "name": key, "format": "number", "decimals": 2})
            covered.add(key)
    return cols

# ---------------------------------------------------------------- 区块渲染

def _render_refs(block: dict) -> str:
    parts: list[str] = []
    for item in block.get("items") or []:
        if not isinstance(item, dict):
            continue
        name = _text(item.get("name")).strip() or "—"
        lines = [f"### {name}", ""]
        tags: list[str] = []
        if item.get("status"):
            tags.append(f"状态：{_text(item.get('status')).strip()}")
        if item.get("kind"):
            tags.append(f"类型：{_text(item.get('kind')).strip()}")
        if item.get("is_parent") and item.get("serial"):
            tags.append("主继承")
        if tags:
            lines.extend([" · ".join(tags), ""])
        metrics_text = _text(item.get("metrics_text")).strip()
        if metrics_text:
            lines.extend([metrics_text, ""])
        borrow = _text(item.get("borrow")).strip()
        if borrow:
            label = "直接继承" if item.get("is_parent") else "借鉴成果"
            lines.append(f"**{label}：**{borrow}")
        rendered = "\n".join(lines).rstrip()
        if rendered:
            parts.append(rendered)
    return "\n\n".join(parts)


def _render_kv(block: dict) -> str:
    rows: list[Any] = []
    for row in block.get("rows") or []:
        if isinstance(row, dict):
            rows.append([row.get("key", ""), row.get("value", "")])
        else:
            rows.append(row)
    table = _md_table(["项目", "内容"], rows)
    if not table:
        return ""
    title = _text(block.get("title")).strip()
    return f"### {title}\n\n{table}" if title else table


def _render_table(block: dict) -> str:
    table = _md_table(block.get("headers") or [], block.get("rows") or [])
    if not table:
        return ""
    title = _text(block.get("title")).strip()
    return f"### {title}\n\n{table}" if title else table


def _render_code(block: dict) -> str:
    body = _fenced(block.get("text"))
    if not body:
        return ""
    title = _text(block.get("title")).strip()
    return f"### {title}\n\n{body}" if title else body


def _render_metrics_table(block: dict) -> str:
    headers = list(block.get("headers") or [])[:METRICS_TABLE_COLUMNS]
    rows = [row for row in (block.get("rows") or []) if isinstance(row, (list, tuple, dict))]
    return _md_table(headers, rows, max_cols=METRICS_TABLE_COLUMNS)


def _render_curve(block: dict) -> str:
    metric = _text(block.get("metric")).strip() or "指标"
    parts = [f"曲线：{metric}"]
    target = block.get("target")
    if target is not None:
        parts.append(f"目标：{_value_text(target)}")
    points = block.get("points")
    if not isinstance(points, list):
        points = []
    parts.append(f"数据点：{len(points)}")
    if points:
        last = points[-1]
        last_value = last.get("val") if isinstance(last, dict) else last
        last_num = _number(last_value)
        if last_num is not None:
            parts.append(f"末点：{_num_text(last_num)}")
    return " · ".join(parts)


def _render_progress(block: dict) -> str:
    stage = _text(block.get("stage")).strip() or "进度"
    value = block.get("value")
    value_text = _value_text(value) if value is not None else "—"
    return f"{stage}：{value_text}%"


def _render_failure(block: dict) -> str:
    parts: list[str] = []
    title = _text(block.get("title")).strip()
    if title:
        parts.append(f"### {title}")
    stage = _text(block.get("stage")).strip() or "—"
    parts.append(f"失败阶段：{stage}")
    body = _fenced(block.get("text"))
    if body:
        parts.append(body)
    return "\n\n".join(parts)


def _render_log(block: dict) -> str:
    lines = block.get("lines")
    if isinstance(lines, str):
        text = lines
    elif isinstance(lines, list):
        text = "\n".join(_text(line) for line in lines)
    else:
        text = ""
    body = _fenced(text)
    title = _text(block.get("title")).strip()
    if not body:
        return f"### {title}" if title else ""
    return f"### {title}\n\n{body}" if title else body

def _render_downstream(block: dict) -> str:
    lines: list[str] = []
    for item in block.get("items") or []:
        if not isinstance(item, dict):
            continue
        kind = _text(item.get("kind")).strip()
        serial = item.get("serial")
        text = f"EXP-{serial} · {kind}" if serial is not None else kind
        if item.get("live"):
            text += "（运行中）"
        lines.append(f"- {text.rstrip()}")
    total = block.get("total")
    if total:
        lines.extend(["", f"共 {total} 个后续实验直接继承或引用了本实验。"])
    elif total == 0 or "total" in block:
        lines.extend(["", NO_DOWNSTREAM_NOTE])
    return "\n".join(lines).strip()


def _render_agent_report(block: dict) -> str:
    model = _text(block.get("model")).strip() or "—"
    latency = block.get("latency_ms")
    latency_text = f"{latency} ms" if latency is not None else "—"
    created_at = _text(block.get("created_at")).strip() or "—"
    title = _text(block.get("title")).strip()
    lines = ([f"### {title}", ""] if title else []) + [f"模型 {model} · {latency_text} · {created_at}", ""]
    body = _text(block.get("text")).strip()
    if body:
        lines.extend([body, ""])
    lesson = _text(block.get("lesson")).strip()
    if lesson:
        lines.extend([f"**写入知识库的经验：**{lesson}", ""])
    next_step = _text(block.get("next_step")).strip()
    if next_step:
        lines.extend([f"**下一步建议：**{next_step}", ""])
    return "\n".join(lines).strip()


def _render_prompt(block: dict) -> str:
    body = _text(block.get("text"))
    if not body.strip():
        return ""
    title = _text(block.get("title")).strip() or "Prompt 快照"
    safe_title = title.replace("</summary", "&lt;/summary").replace("</details", "&lt;/details")
    safe_body = body.replace("</details", "&lt;/details").replace("</summary", "&lt;/summary")
    fenced = _fenced(safe_body)
    return f"<details>\n<summary>{safe_title}</summary>\n\n{fenced}\n\n</details>"


def _render_block(block: dict, defs: list[dict]) -> str:
    kind = _text(block.get("type")).strip()
    if kind == "p":
        return _text(block.get("text")).strip()
    if kind == "list":
        lines = [f"- {_text(item).strip()}" for item in (block.get("items") or []) if _text(item).strip()]
        return "\n".join(lines)
    if kind == "refs":
        return _render_refs(block)
    if kind == "diff":
        lines = block.get("lines")
        text = lines if isinstance(lines, str) else "\n".join(_text(line) for line in (lines or []))
        return _fenced(text, "diff")
    if kind == "review":
        return _text(block.get("text")).strip()
    if kind == "md":
        title = _text(block.get("title")).strip()
        body = _text(block.get("text")).strip()
        parts = []
        if title:
            parts.append(f"### {title}")
        if body:
            parts.append(body)
        return "\n\n".join(parts)
    if kind == "kv":
        return _render_kv(block)
    if kind == "table":
        return _render_table(block)
    if kind == "code":
        return _render_code(block)
    if kind == "metrics_table":
        return _render_metrics_table(block)
    if kind == "curve":
        return _render_curve(block)
    if kind == "progress":
        return _render_progress(block)
    if kind == "failure":
        return _render_failure(block)
    if kind == "log":
        return _render_log(block)
    if kind == "downstream":
        return _render_downstream(block)
    if kind == "agent_report":
        return _render_agent_report(block)
    if kind == "prompt":
        return _render_prompt(block)
    if kind == "domain":
        if block.get("domain") is None and not block.get("has_metrics"):
            return ""
        return DOMAIN_NOTE
    # 未知区块类型静默跳过
    return ""

# ---------------------------------------------------------------- 文档渲染

def _mode(report: dict) -> tuple[bool, bool]:
    experiment = report.get("experiment") if isinstance(report.get("experiment"), dict) else {}
    mode = report.get("mode")
    exp_mode = experiment.get("mode")
    is_real = mode == "real" or exp_mode == "real"
    is_sim = not is_real and (mode == "sim" or exp_mode == "sim")
    return is_real, is_sim


def _render_header(report: dict, is_real: bool, is_sim: bool) -> str:
    header = report.get("header") if isinstance(report.get("header"), dict) else {}
    experiment = report.get("experiment") if isinstance(report.get("experiment"), dict) else {}
    live = bool(header.get("live"))
    status = "运行中" if live else (_text(header.get("status")).strip() or "未知")
    meta = [f"状态：{status}"]
    if is_real:
        meta.append("模式：真实训练")
    elif is_sim:
        meta.append("模式：模拟模式")
    meta.append(f"时间：{_one_line(header.get('time')) or '—'}")
    meta.append(f"耗时：{_one_line(header.get('duration')) or '—'}")
    kind_name = _text(experiment.get("kind_name")).strip()
    if kind_name:
        meta.append(f"类别：{kind_name}")
    parent_label = _one_line(header.get("parent_label"))
    if parent_label:
        meta.append(f"来源：{parent_label}")
    benchmark = _one_line(header.get("benchmark"))
    if benchmark:
        meta.append(f"基准：{benchmark}")
    return " · ".join(meta)


def _render_key_metrics(report: dict, defs: list[dict]) -> str:
    header = report.get("header") if isinstance(report.get("header"), dict) else {}
    metrics = header.get("metrics")
    if not isinstance(metrics, list) or not metrics:
        return ""
    names = report.get("metric_names") if isinstance(report.get("metric_names"), list) else []
    prev = header.get("prev") if isinstance(header.get("prev"), list) else []
    rows: list[list[str]] = []
    for i, value in enumerate(metrics):
        metric_def = defs[i] if i < len(defs) else None
        raw_name = _text(names[i]).strip() if i < len(names) else ""
        if raw_name:
            name = raw_name.split(" ")[0]
        else:
            name = _text((metric_def or {}).get("label") or (metric_def or {}).get("name")).strip() or f"指标 {i + 1}"
        prev_value = prev[i] if i < len(prev) else None
        rows.append([
            name,
            _fmt_metric_value(metric_def, value),
            _fmt_metric_value(metric_def, prev_value),
            _fmt_metric_delta(metric_def, value, prev_value),
        ])
    table = _md_table(["指标", "当前值", "来源值", "变化"], rows)
    return f"## 关键指标\n\n{table}" if table else ""


def _render_conditions(report: dict, defs: list[dict]) -> str:
    rows = []
    for row in _condition_results(report):
        if not isinstance(row, dict):
            continue
        rows.append([
            _condition_name(row, defs),
            _condition_requirement(row, defs),
            _condition_actual(row, defs),
            _condition_state(row),
        ])
    if not rows:
        return ""
    table = _md_table(["条件", "要求", "最佳实测", "结果"], rows)
    return f"## 目标条件核对\n\n{table}" if table else ""


def _render_test_metrics(report: dict, defs: list[dict]) -> str:
    test_metrics = _test_metrics(report)
    if not test_metrics:
        return ""
    cols = _test_columns(defs, test_metrics)
    headers = ["测试集"] + [
        _text(c.get("label") or c.get("name") or c.get("key")).strip() or "指标" for c in cols
    ]
    tests_raw = report.get("tests") if isinstance(report.get("tests"), list) else []
    kind_by_name: dict[str, str] = {}
    for item in tests_raw:
        if isinstance(item, (list, tuple)) and item and item[0]:
            name = str(item[0]).strip()
            kind = str(item[3]).strip() if len(item) > 3 and item[3] is not None else ""
            kind_by_name[name] = kind
        elif isinstance(item, dict):
            name = str(item.get("name") or "").strip()
            if name:
                kind_by_name[name] = str(item.get("kind") or "").strip()
    kind_labels = {"wake": "唤醒测试集", "false_wake": "误唤醒测试集", "": "普通测试集"}
    rows: list[list[Any]] = []
    for test_name, values in test_metrics.items():
        entry = values if isinstance(values, dict) else {}
        kind = kind_by_name.get(str(test_name), "")
        label = f"{test_name}（{kind_labels.get(kind, '普通测试集')}）" if kind else str(test_name)
        rows.append([label] + [_fmt_metric_value(c, entry.get(c.get("key"))) for c in cols])
    table = _md_table(headers, rows)
    return f"## 按测试集指标\n\n{table}" if table else ""


def _render_section(sec: dict, defs: list[dict]) -> str:
    title = _text(sec.get("title")).strip() or _text(sec.get("key")).strip()
    if not title:
        return ""
    author = _text(sec.get("author")).strip()
    heading = f"## {title}（{AUTHOR_LABELS.get(author, author)}）" if author else f"## {title}"
    rendered_blocks: list[str] = []
    for block in sec.get("blocks") or []:
        if not isinstance(block, dict):
            continue
        rendered = _render_block(block, defs)
        if rendered:
            rendered_blocks.append(rendered)
    if not rendered_blocks:
        return heading
    return f"{heading}\n\n" + "\n\n".join(rendered_blocks)


def _render_conclusion(report: dict) -> str:
    """顶部结论速览：Markdown 导出与网页报告保持同一份结论卡内容。"""
    conclusion = report.get("conclusion")
    if not isinstance(conclusion, dict):
        return ""
    title = _text(conclusion.get("title")).strip() or "结论速览"
    parts = [f"## {title}"]
    one_line = _text(conclusion.get("one_line")).strip()
    if one_line:
        parts.append(f"> {one_line}")
    cards = conclusion.get("cards") if isinstance(conclusion.get("cards"), list) else []
    rows = []
    cf = conclusion.get("constraint_first")
    if isinstance(cf, dict):
        rows.append(["约束优先判定", _text(cf.get("verdict")).strip()])
        rows.append(["误唤醒约束核对", _text(cf.get("summary")).strip()])
    for item in cards:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            rows.append([_text(item[0]).strip(), _text(item[1]).strip()])
        elif isinstance(item, dict):
            rows.append([_text(item.get("label")).strip(), _text(item.get("value")).strip()])
    adopt = _text(conclusion.get("adopt")).strip()
    if adopt:
        rows.append(["采纳结论", adopt])
    table = _md_table(["项目", "结论"], rows)
    if table:
        parts.append(table)
    return "\n\n".join(parts)


def render_report_markdown(report: dict) -> str:
    """把实验报告 DTO 渲染为 Markdown 文档。"""
    header = report.get("header") if isinstance(report.get("header"), dict) else {}
    experiment = report.get("experiment") if isinstance(report.get("experiment"), dict) else {}
    defs = _metric_defs(report)
    is_real, is_sim = _mode(report)

    serial = header.get("serial")
    if serial is None:
        serial = experiment.get("serial", "?")
    project_name = _one_line(report.get("project_name")) or "—"
    goal_name = _one_line(report.get("goal_name")) or "—"

    chunks: list[str] = [f"# 实验报告 · EXP-{serial} · {project_name} / {goal_name}"]
    chunks.append(_render_header(report, is_real, is_sim))
    if header.get("unstarted"):
        chunks.append(f"> {UNSTARTED_NOTE}")
    conclusion_md = _render_conclusion(report)
    if conclusion_md:
        chunks.append(conclusion_md)
    for renderer in (_render_key_metrics, _render_conditions, _render_test_metrics):
        chunk = renderer(report, defs)
        if chunk:
            chunks.append(chunk)
    sections = report.get("sections") if isinstance(report.get("sections"), list) else []
    for sec in sections:
        if not isinstance(sec, dict):
            continue
        rendered = _render_section(sec, defs)
        if rendered:
            chunks.append(rendered)
    return "\n\n".join(chunks).rstrip() + "\n"


def export_experiment_report(
    db: Session, goal: Goal, exp: Experiment, settings=None, *,
    export_format: str | None = "markdown",
) -> dict:
    """导出实验报告为 Markdown；权限由调用方校验。"""
    fmt = _check_format(export_format)
    report = build_report_payload(db, goal, exp)
    sections = report.get("sections") if isinstance(report.get("sections"), list) else []
    content = render_report_markdown(report)
    now = to_local(utcnow())
    stamp = now.strftime("%Y%m%d-%H%M")
    filename = f"goal-{goal.id}-exp-{exp.serial}-report-{stamp}.md"
    return {
        "filename": filename,
        "content": content,
        "format": fmt,
        "section_count": len(sections),
    }