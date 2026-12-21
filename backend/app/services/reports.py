from app.models import Experiment, Goal
from app.services.dirs_data import DIRS
from app.services.sim import IDEAS, fmt_val, warm


def build_graph(goal: Goal, exps: list[Experiment], mode: str) -> dict:
    a = goal.project.domain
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
        nodes.append({
            "key": "base", "type": "base", "serial": 0, "label": "基线",
            "status": "base", "status_text": "基线", "kind_name": "项目基线",
            "primary_value": fmt_val(a, 0, goal.project.base_metrics[0]),
            "title": f"项目基线 · {fmt_val(a, 0, goal.project.base_metrics[0])}",
        })
    for sid in sorted(ghosts):
        g = ghosts[sid]
        nodes.append({
            "key": f"ghost-{sid}", "type": "ghost", "serial": sid, "label": f"#{sid}",
            "exp_id": g.id, "status": "ghost", "status_text": "历史来源", "kind_name": IDEAS[a][g.kind],
            "primary_value": fmt_val(a, 0, g.metrics[0]) if g.metrics else "无有效指标",
            "title": f"窗口外历史实验 EXP-{sid} · {IDEAS[a][g.kind]} · 点击查看报告",
        })
    for e in sorted(selected, key=lambda x: x.serial):
        is_live = e.state == "running"
        if is_live:
            pct = min(100, round(100 * e.t / e.length))
            stage = "准备" if e.t < 3 else ("总结中" if e.t >= e.length - 2 else ("评估中" if e.t > e.length * 0.8 else "训练中"))
            cls, st = "live", f"{stage} {pct}%"
            primary = f"{stage} {pct}%"
            title = f"EXP-{e.serial} · 运行中 {pct}% · {IDEAS[a][e.kind]}"
        elif e.result == "刷新最佳":
            cls = "top" if e.serial == goal.top else "best"
            st = "刷新最佳"
            primary = fmt_val(a, 0, e.metrics[0])
            title = f"EXP-{e.serial} · 刷新最佳 · {IDEAS[a][e.kind]} · {primary}"
        elif e.result in ("失败", "中断"):
            cls, st = "fail", e.result
            primary = "无有效指标"
            title = f"EXP-{e.serial} · {e.result} · {IDEAS[a][e.kind]}"
        else:
            cls, st = "same", e.result or e.state
            primary = fmt_val(a, 0, e.metrics[0]) if e.metrics else "无有效指标"
            title = f"EXP-{e.serial} · {e.result or e.state} · {IDEAS[a][e.kind]} · {primary}"
        nodes.append({
            "key": f"exp-{e.serial}", "type": "exp", "serial": e.serial, "label": str(e.serial),
            "exp_id": e.id, "status": cls, "status_text": st, "kind_name": IDEAS[a][e.kind],
            "primary_value": primary, "progress": pct if is_live else 100, "parent_serial": e.parent,
            "warm": warm(goal, e, by_serial), "title": title,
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
    }


def _parse_actual(goal: Goal, exp: Experiment) -> list[dict]:
    lines = DIRS[goal.project.domain][exp.kind]["diff"]
    files = []
    cur = None
    for line in lines:
        if line.startswith("# "):
            cur = {"path": line[2:].strip(), "lines": []}
            files.append(cur)
        else:
            if cur is None:
                cur = {"path": "configs/experiment.yaml", "lines": []}
                files.append(cur)
            cur["lines"].append(line)
    return files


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


def build_review(goal: Goal, exp: Experiment, scope: str = "actual", q: str = "", file: int = 0, page: int = 1, page_size: int = 20) -> dict:
    if scope not in ("actual", "demo"):
        scope = "actual"
    raw_files = _demo_files() if scope == "demo" else _parse_actual(goal, exp)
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
        "note": "按片段编号，不代表源码行号",
    }
