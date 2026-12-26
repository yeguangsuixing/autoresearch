"""评测集与基准管理。

- 评测集（EvalSet）：一组可复用的评测用例（输入 / 期望输出 / 备注），按用户隔离；
  用例支持简单的逐行文本格式（每行「输入 | 期望输出」）或结构化 JSON 列表导入。
- 基准（Benchmark）：挂在评测集上的指标基线与目标值（如 accuracy ≥ 0.9），用于判断模型版本
  是否达标；同一评测集可挂多个基准。
"""

from __future__ import annotations

import json
import logging

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import local_str, utcnow
from app.models import Benchmark, EvalSet

log = logging.getLogger("orbit")

EVAL_SET_KINDS = {
    "custom": "自定义",
    "qa": "问答",
    "classification": "分类",
    "generation": "生成",
    "regression": "回归",
}
MAX_ITEMS = 5000
MAX_ITEM_TEXT = 4000
MAX_TAGS = 20
MAX_BENCHMARKS_PER_SET = 20


def _clean_text(value, *, limit: int = 200) -> str:
    return str(value or "").strip()[:limit]


def normalize_items(raw) -> list[dict]:
    """把评测用例归一化为 [{input, expected, note}]。

    支持：
    - 字符串：每行一条「输入 | 期望输出」（也接受中文竖线「｜」与制表符分隔）；
    - 列表：元素可为字符串（同上按单行解析）或 {"input"/"question"/"prompt", "expected"/"answer"/"label", "note"} 字典；
    - JSON 字符串：先尝试按 JSON 列表解析，失败则按逐行文本解析。
    """
    if raw is None:
        return []
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except Exception:  # noqa: BLE001 不是合法 JSON 时按逐行文本处理
                parsed = None
            if isinstance(parsed, list):
                return normalize_items(parsed)
        lines = [ln for ln in text.splitlines() if ln.strip()]
        return normalize_items(lines)
    if not isinstance(raw, (list, tuple)):
        raise HTTPException(status_code=422, detail="评测用例需为列表或逐行文本")
    out: list[dict] = []
    for entry in raw:
        if len(out) >= MAX_ITEMS:
            break
        if isinstance(entry, str):
            line = entry.strip()
            if not line:
                continue
            for sep in ("｜", "\t", "|"):
                if sep in line:
                    left, right = line.split(sep, 1)
                    item = {"input": left.strip(), "expected": right.strip(), "note": ""}
                    break
            else:
                item = {"input": line, "expected": "", "note": ""}
        elif isinstance(entry, dict):
            inp = entry.get("input", entry.get("question", entry.get("prompt", "")))
            exp = entry.get("expected", entry.get("answer", entry.get("label", "")))
            note = entry.get("note", entry.get("remark", ""))
            item = {"input": str(inp or "").strip(), "expected": str(exp or "").strip(), "note": str(note or "").strip()}
        else:
            raise HTTPException(status_code=422, detail="评测用例格式错误：每条需为字符串或对象")
        if not item["input"]:
            continue
        item["input"] = item["input"][:MAX_ITEM_TEXT]
        item["expected"] = item["expected"][:MAX_ITEM_TEXT]
        item["note"] = item["note"][:1000]
        out.append(item)
    return out


def normalize_tags(raw) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        parts = raw.replace("，", ",").split(",")
    elif isinstance(raw, (list, tuple)):
        parts = [str(x or "") for x in raw]
    else:
        raise HTTPException(status_code=422, detail="标签需为字符串列表或逗号分隔文本")
    out: list[str] = []
    for part in parts:
        tag = part.strip()[:40]
        if tag and tag not in out:
            out.append(tag)
        if len(out) >= MAX_TAGS:
            break
    return out


def normalize_kind(value) -> str:
    kind = str(value or "custom").strip().lower() or "custom"
    if kind not in EVAL_SET_KINDS:
        raise HTTPException(status_code=422, detail="评测集类型仅支持：" + " / ".join(EVAL_SET_KINDS))
    return kind


def _check_name(value) -> str:
    name = _clean_text(value, limit=200)
    if not name:
        raise HTTPException(status_code=422, detail="评测集名称不能为空")
    return name


def _check_benchmark_name(value) -> str:
    name = _clean_text(value, limit=200)
    if not name:
        raise HTTPException(status_code=422, detail="基准名称不能为空")
    return name


def _owned_eval_set(db: Session, user, eval_set_id: int) -> EvalSet:
    row = db.scalar(select(EvalSet).where(EvalSet.id == eval_set_id, EvalSet.owner_id == user.id))
    if row is None:
        raise HTTPException(status_code=404, detail="评测集不存在")
    return row


def _owned_benchmark(db: Session, user, benchmark_id: int) -> Benchmark:
    row = db.scalar(select(Benchmark).where(Benchmark.id == benchmark_id, Benchmark.owner_id == user.id))
    if row is None:
        raise HTTPException(status_code=404, detail="基准不存在")
    return row


def _num(value, label: str, *, allow_none: bool = True):
    if value is None or value == "":
        if allow_none:
            return None
        raise HTTPException(status_code=422, detail=f"{label}不能为空")
    try:
        num = float(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail=f"{label}必须是数字")
    if num != num or num in (float("inf"), float("-inf")):
        raise HTTPException(status_code=422, detail=f"{label}必须是有限数字")
    return num


def benchmark_dto(row: Benchmark) -> dict:
    return {
        "id": row.id,
        "eval_set_id": row.eval_set_id,
        "name": row.name,
        "description": row.description or "",
        "metric": row.metric or "",
        "baseline_value": row.baseline_value,
        "target_value": row.target_value,
        "higher_is_better": bool(row.higher_is_better),
        "notes": row.notes or "",
        "created_at": local_str(row.created_at),
        "updated_at": local_str(row.updated_at),
    }


def eval_set_dto(db: Session, row: EvalSet, *, detail: bool = False) -> dict:
    items = row.items if isinstance(row.items, list) else []
    bench_count = len(db.scalars(select(Benchmark.id).where(Benchmark.eval_set_id == row.id)).all())
    out = {
        "id": row.id,
        "name": row.name,
        "description": row.description or "",
        "kind": row.kind or "custom",
        "kind_label": EVAL_SET_KINDS.get(row.kind or "custom", "自定义"),
        "tags": row.tags if isinstance(row.tags, list) else [],
        "item_count": len(items),
        "benchmark_count": bench_count,
        "created_at": local_str(row.created_at),
        "updated_at": local_str(row.updated_at),
    }
    if detail:
        out["items"] = items
        out["benchmarks"] = [benchmark_dto(b) for b in list_benchmarks(db, row.owner_id, eval_set_id=row.id)]
    return out


def list_eval_sets(db: Session, user, *, q: str | None = None) -> list[dict]:
    stmt = select(EvalSet).where(EvalSet.owner_id == user.id).order_by(EvalSet.updated_at.desc(), EvalSet.id.desc())
    rows = list(db.scalars(stmt).all())
    if q:
        ql = str(q).strip().lower()
        rows = [
            r for r in rows
            if ql in (r.name or "").lower() or ql in (r.description or "").lower()
            or any(ql in str(t).lower() for t in (r.tags or []))
        ]
    return [eval_set_dto(db, r) for r in rows]


def create_eval_set(db: Session, user, payload: dict) -> EvalSet:
    name = _check_name(payload.get("name"))
    kind = normalize_kind(payload.get("kind"))
    items = normalize_items(payload.get("items"))
    tags = normalize_tags(payload.get("tags"))
    row = EvalSet(
        firm_id=getattr(user, "firm_id", None), owner_id=user.id, name=name,
        description=_clean_text(payload.get("description"), limit=2000), kind=kind,
        items=items, tags=tags,
    )
    db.add(row)
    db.flush()
    return row


def update_eval_set(db: Session, user, eval_set_id: int, payload: dict) -> EvalSet:
    row = _owned_eval_set(db, user, eval_set_id)
    if "name" in payload and payload["name"] is not None:
        row.name = _check_name(payload["name"])
    if "description" in payload and payload["description"] is not None:
        row.description = _clean_text(payload["description"], limit=2000)
    if "kind" in payload and payload["kind"] is not None:
        row.kind = normalize_kind(payload["kind"])
    if "tags" in payload and payload["tags"] is not None:
        row.tags = normalize_tags(payload["tags"])
    if "items" in payload and payload["items"] is not None:
        row.items = normalize_items(payload["items"])
    row.updated_at = utcnow()
    return row


def delete_eval_set(db: Session, user, eval_set_id: int) -> None:
    row = _owned_eval_set(db, user, eval_set_id)
    db.query(Benchmark).filter(Benchmark.eval_set_id == row.id).delete()
    db.delete(row)


def list_benchmarks(db: Session, user_id: int, *, eval_set_id: int | None = None) -> list[Benchmark]:
    stmt = select(Benchmark).where(Benchmark.owner_id == user_id)
    if eval_set_id is not None:
        stmt = stmt.where(Benchmark.eval_set_id == eval_set_id)
    return list(db.scalars(stmt.order_by(Benchmark.id)).all())


def create_benchmark(db: Session, user, payload: dict) -> Benchmark:
    eval_set_id = payload.get("eval_set_id")
    if not eval_set_id:
        raise HTTPException(status_code=422, detail="请选择所属评测集")
    try:
        eval_set_id = int(eval_set_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="所属评测集无效")
    eval_set = _owned_eval_set(db, user, eval_set_id)
    existing = list_benchmarks(db, user.id, eval_set_id=eval_set.id)
    if len(existing) >= MAX_BENCHMARKS_PER_SET:
        raise HTTPException(status_code=422, detail=f"每个评测集最多 {MAX_BENCHMARKS_PER_SET} 个基准")
    row = Benchmark(
        firm_id=getattr(user, "firm_id", None), owner_id=user.id, eval_set_id=eval_set.id,
        name=_check_benchmark_name(payload.get("name")),
        description=_clean_text(payload.get("description"), limit=2000),
        metric=_clean_text(payload.get("metric"), limit=100) or "accuracy",
        baseline_value=_num(payload.get("baseline_value"), "基线值"),
        target_value=_num(payload.get("target_value"), "目标值"),
        higher_is_better=bool(payload.get("higher_is_better", True)),
        notes=_clean_text(payload.get("notes"), limit=2000),
    )
    db.add(row)
    db.flush()
    return row


def update_benchmark(db: Session, user, benchmark_id: int, payload: dict) -> Benchmark:
    row = _owned_benchmark(db, user, benchmark_id)
    if "name" in payload and payload["name"] is not None:
        row.name = _check_benchmark_name(payload["name"])
    if "description" in payload and payload["description"] is not None:
        row.description = _clean_text(payload["description"], limit=2000)
    if "metric" in payload and payload["metric"] is not None:
        row.metric = _clean_text(payload["metric"], limit=100) or "accuracy"
    if "baseline_value" in payload:
        row.baseline_value = _num(payload["baseline_value"], "基线值")
    if "target_value" in payload:
        row.target_value = _num(payload["target_value"], "目标值")
    if "higher_is_better" in payload and payload["higher_is_better"] is not None:
        row.higher_is_better = bool(payload["higher_is_better"])
    if "notes" in payload and payload["notes"] is not None:
        row.notes = _clean_text(payload["notes"], limit=2000)
    if "eval_set_id" in payload and payload["eval_set_id"] is not None:
        try:
            new_set_id = int(payload["eval_set_id"])
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="所属评测集无效")
        _owned_eval_set(db, user, new_set_id)
        row.eval_set_id = new_set_id
    row.updated_at = utcnow()
    return row


def delete_benchmark(db: Session, user, benchmark_id: int) -> None:
    row = _owned_benchmark(db, user, benchmark_id)
    db.delete(row)
