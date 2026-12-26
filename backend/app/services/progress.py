"""实验进度统一展示：真实远端优先使用原始 epoch/step 进度，旧真实实验回退百分比，模拟实验回退 epoch。"""
from __future__ import annotations


def _num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _fmt(value) -> str:
    if not _num(value):
        return "—"
    f = float(value)
    if abs(f - round(f)) < 1e-9:
        return str(int(round(f)))
    return f"{f:.4g}"


def progress_info(exp) -> dict:
    data = getattr(exp, "remote_metrics", None)
    data = data if isinstance(data, dict) else {}
    prog = data.get("progress") if isinstance(data.get("progress"), dict) else {}
    unit = str(prog.get("unit") or "").strip().lower()
    value, total = prog.get("value"), prog.get("total")
    if unit not in ("epoch", "step"):
        points = [p for p in (data.get("points") or []) if isinstance(p, dict)]
        explicit = next(
            (str(p.get("unit")).strip().lower() for p in points
             if str(p.get("unit") or "").strip().lower() in ("epoch", "step")),
            "",
        )
        if explicit:
            unit = explicit
        elif any(_num(p.get("epoch")) for p in points):
            unit = "epoch"
        elif any(_num(p.get("step")) for p in points):
            unit = "step"
    if unit in ("epoch", "step") and _num(value) and _num(total) and float(total) > 0:
        raw_pct = prog.get("percent")
        if not _num(raw_pct):
            raw_pct = int(round(100.0 * float(value) / float(total)))
        pct = int(raw_pct) if abs(float(raw_pct) - round(float(raw_pct))) < 1e-9 else round(float(raw_pct), 1)
        short = f"{unit} {_fmt(value)}/{_fmt(total)}"
        return {"unit": unit, "value": value, "total": total, "percent": pct,
                "short_label": short, "label": f"{short}（{pct}%）"}

    t = int(getattr(exp, "t", 0) or 0)
    length = int(getattr(exp, "length", 0) or 0)
    pct = min(100, int(round(100.0 * t / length))) if length > 0 else 0
    if getattr(exp, "env_id", None):
        # 旧真实实验只保存了归一化进度，无法还原原始 epoch/step 数值
        return {"unit": "percent", "value": pct, "total": 100, "percent": pct,
                "short_label": f"{pct}%", "label": f"{pct}%"}
    return {"unit": "epoch", "value": t, "total": length, "percent": pct,
            "short_label": f"epoch {t}/{length}", "label": f"epoch {t}/{length}（{pct}%）"}


def progress_label(exp) -> str:
    return str(progress_info(exp).get("label") or "")
