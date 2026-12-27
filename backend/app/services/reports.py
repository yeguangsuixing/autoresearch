from app.models import Experiment, Goal
from app.services.dirs_data import DIRS
from app.services.experiment_trace import actual_changes
from app.services.metric_schema import (
    condition_text,
    evaluate_conditions,
    goal_metric_defs,
    goal_task_type,
    safe_conditions,
)
from app.services.sim import IDEAS, fmt_value


def _condition_node_payload(results: list[dict]) -> list[dict]:
    return [
        {
            "id": r.get("id"), "text": r.get("text"), "metric": r.get("metric"), "satisfied": bool(r.get("satisfied")),
            "missing": bool(r.get("missing")), "actual": r.get("actual"), "value": r.get("value"),
            "op": r.get("op"), "unit": r.get("unit") or "",
        }
        for r in results
    ]


def _condition_overview(goal: Goal, exps: list[Experiment]) -> list[dict]:
    conds = safe_conditions(goal.conditions)
    if not conds:
        return []
    completed = [e for e in exps if e.state != "running" and e.result not in ("失败", "中断")]
    completed.sort(key=lambda e: e.serial)
    out = []
    for c in conds:
        op = c.get("op") or "ge"
        value = c.get("value")
        best_actual = None
        best_serial = None
        for e in completed:
            res = evaluate_conditions([c], e.test_metrics)
            if not res:
                continue
            r = res[0]
            if r["missing"] or r["actual"] is None:
                continue
            if best_actual is None or (r["actual"] > best_actual if op == "ge" else r["actual"] < best_actual):
                best_actual = r["actual"]
                best_serial = e.serial
        satisfied = False
        if best_actual is not None and isinstance(value, (int, float)):
            satisfied = best_actual >= value if op == "ge" else best_actual <= value
        out.append({
            "id": c.get("id"), "text": condition_text(c), "metric": c.get("metric"), "metric_label": c.get("metric_label"),
            "scope": c.get("scope"), "tests": c.get("tests") or [], "op": op, "value": value,
            "unit": c.get("unit") or "", "best_actual": best_actual, "best_serial": best_serial,
            "satisfied": bool(satisfied),
        })
    return out


def build_graph(goal: Goal, exps: list[Experiment], mode: str) -> dict:
    a = goal.project.domain
    conds = safe_conditions(goal.conditions)
    asc = sorted([e for e in exps if e.state != "running"], key=lambda e: e.serial)
    live = [e for e in exps if e.state == "running"]
    top_exp = next((e for e in exps if e.serial == goal.top), None)
    if mode == "best":
        selected = [e for e in asc if e.result == "刷新最佳"][-16:]
    elif mode == "recent":
        selected = asc[-70:]
    else:
        selected = asc[-34:]
    if top_exp and not any(e.serial == top_exp.serial for e in selected):
        selected.append(top_exp)
    for e in live:
        if not any(s.serial == e.serial for s in selected):
            selected.append(e)
    sel_ids = {e.serial for e in selected}
    by_serial = {e.serial: e for e in exps}
    ghosts = {}
    for e in selected:
        if e.parent and e.parent not in sel_ids and e.parent in by_serial:
            ghosts[e.parent] = by_serial[e.parent]
    has_base = any(not e.parent for e in selected)
    nodes = []
    if has_base:
        base_results = evaluate_conditions(conds, None)
        base_vals = list(goal.project.base_metrics or [])
        base_primary = fmt_value(goal, 0, base_vals[0] if base_vals else None)
        if not base_vals or base_vals[0] is None:
            base_primary = "未测量"
        nodes.append({
            "key": "base", "type": "base", "serial": 0, "label": "基线",
            "status": "base", "status_text": "基线", "kind_name": "项目基线",
            "primary_value": base_primary,
            "title": f"项目基线 · {base_primary}",
            "condition_passed": 0, "condition_total": len(base_results),
            "conditions": _condition_node_payload(base_results),
        })
    for sid in sorted(ghosts):
        g = ghosts[sid]
        g_results = evaluate_conditions(conds, g.test_metrics)
        g_passed = len([r for r in g_results if r["satisfied"]])
        g_primary = fmt_value(goal, 0, g.metrics[0]) if g.metrics else "无有效指标"
        g_title = f"窗口外历史实验 EXP-{sid} · {IDEAS[a][g.kind]} · 点击查看报告"
        if g_results:
            g_title += f" · 条件 {g_passed}/{len(g_results)}"
        nodes.append({
            "key": f"ghost-{sid}", "type": "ghost", "serial": sid, "label": f"#{sid}",
            "exp_id": g.id, "status": "ghost", "status_text": "历史来源", "kind_name": IDEAS[a][g.kind],
            "primary_value": g_primary,
            "title": g_title,
            "condition_passed": g_passed, "condition_total": len(g_results),
            "conditions": _condition_node_payload(g_results),
        })
    for e in sorted(selected, key=lambda x: x.serial):
        is_live = e.state == "running"
        results = evaluate_conditions(conds, e.test_metrics)
        passed = len([r for r in results if r["satisfied"]])
        cond_note = f" · 条件 {passed}/{len(results)}" if results else ""
        if is_live:
            pct = min(100, round(100 * e.t / e.length))
            stage = "准备" if e.t < 3 else ("总结中" if e.t >= e.length - 2 else ("评估中" if e.t > e.length * 0.8 else "训练中"))
            cls, st = "live", f"{stage} {pct}%"
            primary = f"{stage} {pct}%"
            title = f"EXP-{e.serial} · 运行中 {pct}% · {IDEAS[a][e.kind]}"
        elif e.result == "刷新最佳":
            cls = "top" if e.serial == goal.top else "best"
            st = "刷新最佳"
            primary = fmt_value(goal, 0, e.metrics[0])
            title = f"EXP-{e.serial} · 刷新最佳 · {IDEAS[a][e.kind]} · {primary}{cond_note}"
        elif e.result in ("失败", "中断"):
            cls, st = "fail", e.result
            primary = "无有效指标"
            title = f"EXP-{e.serial} · {e.result} · {IDEAS[a][e.kind]}"
        else:
            cls, st = "same", e.result or e.state
            primary = fmt_value(goal, 0, e.metrics[0]) if e.metrics else "无有效指标"
            title = f"EXP-{e.serial} · {e.result or e.state} · {IDEAS[a][e.kind]} · {primary}{cond_note}"
        nodes.append({
            "key": f"exp-{e.serial}", "type": "exp", "serial": e.serial, "label": str(e.serial),
            "exp_id": e.id, "status": cls, "status_text": st, "kind_name": IDEAS[a][e.kind],
            "primary_value": primary, "progress": pct if is_live else 100, "parent_serial": e.parent,
            "warm": bool(e.warm), "title": title,
            "condition_passed": passed, "condition_total": len(results),
            "conditions": _condition_node_payload(results),
        })
    node_keys = {n["key"] for n in nodes}
    edges = []
    for e in selected:
        if not e.parent:
            src = "base"
        elif e.parent in sel_ids:
            src = f"exp-{e.parent}"
        elif e.parent in ghosts:
            src = f"ghost-{e.parent}"
        else:
            continue
        if src not in node_keys:
            continue
        edges.append({"source": src, "target": f"exp-{e.serial}", "type": "inherit", "best": e.result == "刷新最佳"})
        refs = e.refs_list or []
        if refs:
            r = refs[0]
            if r != e.parent:
                rk = f"exp-{r}" if r in sel_ids else (f"ghost-{r}" if r in ghosts else None)
                if rk and rk in node_keys:
                    edges.append({"source": rk, "target": f"exp-{e.serial}", "type": "ref", "best": False})
    return {
        "goal_id": goal.id, "mode": mode, "nodes": nodes, "edges": edges,
        "hist_count": len(asc), "live_count": len(live), "ghost_count": len(ghosts),
        "node_count": len(nodes), "hidden_count": max(0, len(asc) - len(selected)),
        "task_type": goal_task_type(goal), "metric_defs": goal_metric_defs(goal),
        "conditions": conds, "condition_overview": _condition_overview(goal, exps),
    }


def _parse_diff_lines(lines: list[str], default_path: str = "（未标注路径）") -> list[dict]:
    files = []
    cur = None
    for line in lines:
        if line.startswith("# "):
            cur = {"path": line[2:].strip(), "lines": []}
            files.append(cur)
        else:
            if cur is None:
                cur = {"path": default_path, "lines": []}
                files.append(cur)
            cur["lines"].append(line)
    return files


def _parse_actual(goal: Goal, exp: Experiment, db=None) -> tuple[list[dict], str, bool, str]:
    """返回 (files, mode, simulated, note)。

    - 真实实验且有 Agent trace → real / 非模拟；
    - 真实实验（env_id 非空）但无 trace → 空列表，仍为 real（不回退 DIRS 模板）；
    - 模拟实验无 trace → DIRS 模板 diff，标注 sim / 模拟模板（非真实改动）。
    """
    changes = actual_changes(db, exp)
    if changes.get("available"):
        files = [{"path": f["path"], "lines": list(f["lines"])} for f in changes.get("files") or []]
        return files, "real", False, "来自执行者 Agent 实际工具调用记录；按片段编号，不代表源码行号"
    if exp.env_id:
        return [], "real", False, "真实实验未记录到执行者 Agent 的改动明细；按片段编号，不代表源码行号"
    files = _parse_diff_lines(DIRS[goal.project.domain][exp.kind]["diff"])
    return files, "sim", True, "模拟模板 diff（非真实改动）；按片段编号，不代表源码行号"


def _demo_files() -> list[dict]:
    files = []
    for i in range(40):
        lines = []
        for j in range(120):
            lines.append(f"- layer_{j}: {j + i}")
            lines.append(f"+ layer_{j}: {j + i + 1}")
        files.append({"path": f"demo/configs/stage_{i}.yaml", "lines": lines})
    return files


def _hunks(lines: list[str]) -> list[dict]:
    blocks: list[list[str]] = []
    for line in lines:
        if not blocks or (line.startswith("-") and any(t.startswith("+") for t in blocks[-1])):
            blocks.append([])
        blocks[-1].append(line)
    out = []
    for i, block in enumerate(blocks):
        items = []
        for line in block:
            kind = "add" if line.startswith("+") else ("del" if line.startswith("-") else "context")
            items.append({"kind": kind, "text": line})
        out.append({
            "index": i, "lines": items,
            "removed": [x["text"] for x in items if x["kind"] == "del"],
            "added": [x["text"] for x in items if x["kind"] == "add"],
        })
    return out


def build_review(goal: Goal, exp: Experiment, scope: str = "actual", q: str = "", file: int = 0, page: int = 1, page_size: int = 20, db=None) -> dict:
    if scope not in ("actual", "demo"):
        scope = "actual"
    if scope == "demo":
        raw_files = _demo_files()
        mode, simulated = "demo", True
        note = "演示样例数据（40 个虚构文件，非真实改动）；按片段编号，不代表源码行号"
        mode_label = "演示样例（非真实改动）"
    else:
        raw_files, mode, simulated, note = _parse_actual(goal, exp, db=db)
        mode_label = "模拟模板（非真实改动）" if simulated else "真实改动"
    parsed = []
    total_add = total_del = 0
    for f in raw_files:
        add = len([ln for ln in f["lines"] if ln.startswith("+")])
        dele = len([ln for ln in f["lines"] if ln.startswith("-")])
        hs = _hunks(f["lines"])
        total_add += add
        total_del += dele
        parsed.append({"path": f["path"], "additions": add, "deletions": dele, "hunks": hs})
    ql = (q or "").strip().lower()
    matched = []
    for idx, f in enumerate(parsed):
        if not ql:
            matched.append((idx, f))
            continue
        hay = f["path"].lower() + "\n" + "\n".join(h["text"] for hk in f["hunks"] for h in hk["lines"]).lower()
        if ql in hay:
            matched.append((idx, f))
    matched_add = sum(f["additions"] for _, f in matched)
    matched_del = sum(f["deletions"] for _, f in matched)
    page_size = max(1, min(100, int(page_size or 20)))
    file_idx = max(0, min(len(matched) - 1, int(file or 0)))
    selected = None
    if matched:
        _, f = matched[file_idx]
        total_hunks = len(f["hunks"])
        total_pages = max(1, (total_hunks + page_size - 1) // page_size)
        page = max(1, min(total_pages, int(page or 1)))
        start = (page - 1) * page_size
        selected = {
            "index": file_idx, "path": f["path"], "additions": f["additions"], "deletions": f["deletions"],
            "hunks_total": total_hunks, "page": page, "page_size": page_size, "total_pages": total_pages,
            "hunks": f["hunks"][start:start + page_size],
        }
    return {
        "scope": scope, "query": q or "",
        "experiment": {"id": exp.id, "serial": exp.serial, "kind_name": IDEAS[goal.project.domain][exp.kind]},
        "stats": {
            "files": len(matched), "additions": matched_add, "deletions": matched_del,
            "total_files": len(parsed), "total_additions": total_add, "total_deletions": total_del,
        },
        "files": [{
            "index": i, "path": f["path"], "additions": f["additions"], "deletions": f["deletions"],
            "hunks_total": len(f["hunks"]),
        } for i, (_, f) in enumerate(matched)],
        "selected": selected,
        "mode": mode, "mode_label": mode_label, "simulated": bool(simulated),
        "note": note,
    }
