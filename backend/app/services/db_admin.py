"""数据库运维：空间组成分析、增长趋势、保留策略清理与空间回收。

面向「单目标长跑也能把库跑爆」的现实问题（实测 5 万级实验行把 SQLite 推到数百 MB）：
- ``table_stats``：按表统计行数与页占用（SQLite 用 ``dbstat`` 虚拟表；PostgreSQL 用系统目录估算），
  并按业务域分组（实验明细 / 知识与通知 / 运维事件 / 系统配置 …）供饼图与柱状图展示；
- ``growth_trend``：按天统计核心大表的行数增长（近 N 天），供增长趋势图；
- ``cleanup``：按保留策略删除可安全清理的历史数据（已完成实验明细、已读旧通知、
  已处理旧运维事件、旧存储采样），返回各表删除行数；不碰任何运行中 / 受保护数据；
- ``vacuum``：SQLite 执行 ``VACUUM`` 回收空闲页（需注意写锁，运维操作时执行）。

安全边界：清理只删「终态 + 按保留窗口」的数据；实验保留 goal.top（当前最佳）与被父本引用的行；
所有操作仅管理员可执行，并写审计。
"""

from __future__ import annotations

import logging
import os
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import delete, func, inspect, select, text
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import (
    AuditLog,
    Checkpoint,
    Experiment,
    Goal,
    KnowledgeEntry,
    OpsEvent,
    StorageSample,
    User,
    UserNotification,
)

log = logging.getLogger("orbit")

MB = 1024 * 1024

# 表 -> 业务域分组（用于饼图/柱状图聚合展示；未列出的表归入「其他」）
TABLE_GROUPS: dict[str, str] = {
    "experiments": "实验明细",
    "checkpoints": "实验明细",
    "knowledge_entries": "知识与经验",
    "coordinator_notices": "通知",
    "user_notifications": "通知",
    "ops_events": "运维事件",
    "storage_samples": "运维事件",
    "audit_logs": "审计日志",
    "goals": "研究目标",
    "goal_history_summaries": "研究目标",
    "goal_chat_sessions": "研究目标",
    "goal_chat_messages": "研究目标",
    "agent_runs": "Agent 运行",
    "chat_turns": "Agent 运行",
    "chat_turn_events": "Agent 运行",
    "llm_request_logs": "Agent 运行",
    "agent_configs": "配置",
    "prompt_templates": "配置",
    "system_settings": "配置",
    "projects": "配置",
    "project_config_versions": "配置",
    "conversation_drafts": "配置",
    "project_messages": "配置",
    "training_envs": "配置",
    "firms": "配置",
    "users": "配置",
    "storage_accounts": "配置",
}


def _dialect(db: Session) -> str:
    return db.get_bind().dialect.name


def _db_file_path(db: Session) -> str | None:
    """SQLite 数据库文件的绝对路径（内存库 / PostgreSQL 返回 None）。"""
    try:
        url = str(db.get_bind().engine.url)
        if url.startswith("sqlite:///"):
            path = url[len("sqlite:///"):]
            return path if os.path.exists(path) else None
    except Exception:  # noqa: BLE001
        return None
    return None


def _sqlite_object_stats(db: Session) -> dict[str, int]:
    """SQLite：dbstat 虚拟表按对象聚合页占用（字节）。"""
    try:
        rows = db.execute(text(
            "SELECT name, SUM(pgsize) AS bytes FROM dbstat GROUP BY name"
        )).fetchall()
        return {str(r[0]): int(r[1] or 0) for r in rows}
    except Exception:  # noqa: BLE001 dbstat 未编译进 SQLite 时降级为空
        log.warning("dbstat unavailable; falling back to table-count-only stats")
        return {}


def _postgres_table_stats(db: Session) -> dict[str, int]:
    """PostgreSQL：pg_total_relation_size（含索引）按表聚合。"""
    rows = db.execute(text(
        "SELECT relname, pg_total_relation_size(c.oid) AS bytes "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind = 'r'"
    )).fetchall()
    return {str(r[0]): int(r[1] or 0) for r in rows}


def table_stats(db: Session) -> dict:
    """数据库空间组成：总体大小 + 每表行数/占用 + 业务域聚合。"""
    dialect = _dialect(db)
    tables = sorted(inspect(db.get_bind()).get_table_names())

    counts: dict[str, int] = {}
    for t in tables:
        try:
            counts[t] = int(db.execute(text(f'SELECT COUNT(*) FROM "{t}"')).scalar() or 0)
        except Exception:  # noqa: BLE001 单表统计失败不影响整体
            counts[t] = 0

    obj = _sqlite_object_stats(db) if dialect == "sqlite" else _postgres_table_stats(db)
    bytes_by_name: dict[str, int] = {}
    index_bytes_total = 0
    for name, b in obj.items():
        if name.startswith("sqlite_autoindex_"):
            # sqlite_autoindex_<table>_<n> → 归回所属表
            base = name[len("sqlite_autoindex_"):].rsplit("_", 1)[0]
            bytes_by_name[base] = bytes_by_name.get(base, 0) + b
        elif name.startswith(("ix_", "pg_")) and name not in counts:
            index_bytes_total += b
        else:
            bytes_by_name[name] = bytes_by_name.get(name, 0) + b

    file_path = _db_file_path(db)
    file_size = os.path.getsize(file_path) if file_path else None

    rows_out: list[dict] = []
    groups: dict[str, dict] = {}
    for t in tables:
        tb = bytes_by_name.get(t, 0)
        row = {"table": t, "rows": counts.get(t, 0), "bytes": tb, "group": TABLE_GROUPS.get(t, "其他")}
        rows_out.append(row)
        g = groups.setdefault(row["group"], {"group": row["group"], "bytes": 0, "rows": 0, "tables": 0})
        g["bytes"] += tb
        g["rows"] += row["rows"]
        g["tables"] += 1
    if index_bytes_total:
        g = groups.setdefault("索引", {"group": "索引", "bytes": 0, "rows": 0, "tables": 0})
        g["bytes"] += index_bytes_total

    rows_out.sort(key=lambda r: r["bytes"], reverse=True)
    group_list = sorted(groups.values(), key=lambda g: g["bytes"], reverse=True)
    return {
        "dialect": dialect,
        "database": os.path.basename(file_path) if file_path else None,
        "file_size": file_size,
        "file_size_mb": round(file_size / MB, 2) if file_size else None,
        "table_count": len(tables),
        "index_bytes": index_bytes_total,
        "tables": rows_out[:30],           # Top 30（按占用）
        "groups": group_list,
        "total_table_bytes": sum(r["bytes"] for r in rows_out),
    }


def growth_trend(db: Session, days: int = 14) -> dict:
    """核心大表按天的行数增长（近 N 天），供趋势图。"""
    days = max(1, min(90, int(days or 14)))
    cutoff = utcnow() - timedelta(days=days)
    series: dict[str, dict[str, int]] = {}
    for label, col in (
        ("experiments", Experiment.finished_at),
        ("ops_events", OpsEvent.created_at),
        ("user_notifications", UserNotification.created_at),
        ("coordinator_notices", None),
    ):
        if col is None:
            continue
        try:
            rows = db.execute(
                select(func.date(col).label("day"), func.count())
                .where(col.isnot(None), col >= cutoff)
                .group_by(text("day"))
                .order_by(text("day"))
            ).fetchall()
        except Exception:  # noqa: BLE001 个别表失败不影响其它序列
            rows = []
        series[label] = {str(day): int(cnt) for day, cnt in rows}
    return {"days": days, "series": series}


def cleanup(db: Session, user: User, *, days: int = 30, dry_run: bool = False) -> dict:
    """按保留策略清理历史数据：仅删终态数据，保留当前最佳与父本引用。

    - experiments：删除「终态且 finished_at 早于保留窗口」的行；排除每个目标的 top（当前最佳）
      与被父本 parent 引用到的行；连带删除其 knowledge_entries 与 checkpoints（仅数据库行，不动远端文件）；
    - user_notifications：超窗且已读/已处理；
    - ops_events / storage_samples：超窗即清（audit_logs 不在此清理范围内）。
    dry_run=True 仅统计将删除数量，不写库。
    """
    days = max(1, min(3650, int(days or 30)))
    cutoff = utcnow() - timedelta(days=days)
    results: dict[str, int] = {}

    # ---- 实验：先选出候选，再剔除受保护行 ----
    candidates = db.execute(
        select(Experiment.id, Experiment.goal_id, Experiment.serial, Experiment.parent).where(
            Experiment.finished_at.isnot(None),
            Experiment.finished_at < cutoff,
            Experiment.state != "running",
        )
    ).all()
    top_pairs = set(db.execute(select(Goal.id, Goal.top).where(Goal.top.isnot(None))).all())
    candidate_ids = {row.id for row in candidates}
    # 被候选行引用的 parent（不在候选中的 serial 也保护；parent 是 serial 值，跨 goal）
    protected_parents = {row.parent for row in candidates if row.parent}
    victim_ids = [
        row.id for row in candidates
        if (row.goal_id, row.serial) not in top_pairs and not (
            row.serial in protected_parents and row.serial not in {r.serial for r in candidates}
        )
    ]
    # 简化：serial 在候选集合中且被引用 → 仍可能保护；保守做法：凡被任何剩余行引用的 serial 都保护
    referenced = set(db.execute(
        select(Experiment.parent).where(Experiment.parent.in_(list(candidate_ids)))
    ).scalars().all()) if candidate_ids else set()
    victim_ids = [
        row.id for row in candidates
        if (row.goal_id, row.serial) not in top_pairs and row.serial not in referenced
    ]
    results["experiments"] = len(victim_ids)
    if not dry_run and victim_ids:
        # 批量删除连带表（分批 IN 避免 SQLite 变量上限）
        for chunk in _chunks(victim_ids, 500):
            db.execute(delete(KnowledgeEntry).where(KnowledgeEntry.experiment_id.in_(chunk)))
            db.execute(delete(Checkpoint).where(Checkpoint.experiment_id.in_(chunk)))
        db.execute(delete(Experiment).where(Experiment.id.in_(victim_ids)))

    # ---- 通知：超窗已读/已处理 ----
    notif_q = select(func.count()).select_from(UserNotification).where(
        UserNotification.created_at < cutoff,
        UserNotification.state.in_(("read", "dismissed")),
    )
    results["user_notifications"] = int(db.scalar(notif_q) or 0)
    if not dry_run and results["user_notifications"]:
        db.execute(delete(UserNotification).where(
            UserNotification.created_at < cutoff,
            UserNotification.state.in_(("read", "dismissed")),
        ))

    # ---- 运维事件 / 存储采样 ----
    results["ops_events"] = int(db.scalar(
        select(func.count()).select_from(OpsEvent).where(OpsEvent.created_at < cutoff)
    ) or 0)
    if not dry_run and results["ops_events"]:
        db.execute(delete(OpsEvent).where(OpsEvent.created_at < cutoff))

    results["storage_samples"] = int(db.scalar(
        select(func.count()).select_from(StorageSample).where(StorageSample.sampled_at < cutoff)
    ) or 0)
    if not dry_run and results["storage_samples"]:
        db.execute(delete(StorageSample).where(StorageSample.sampled_at < cutoff))

    if not dry_run:
        db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="ops.db_cleanup",
                        detail={"days": days, "results": results}))
        db.commit()

    return {
        "dry_run": bool(dry_run),
        "days": days,
        "results": results,
        "note": "清理后执行 VACUUM 才能实际回收磁盘空间",
    }


def _chunks(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def vacuum(db: Session, user: User) -> dict:
    """SQLite VACUUM：回收空闲页。执行前后对比文件大小。仅平台管理员。"""
    if user.role != "platform_admin":
        raise HTTPException(status_code=403, detail="仅平台管理员可执行 VACUUM")
    if _dialect(db) != "sqlite":
        raise HTTPException(status_code=422, detail="仅 SQLite 支持 VACUUM；PostgreSQL 请使用 VACUUM ANALYZE")
    path = _db_file_path(db)
    before = os.path.getsize(path) if path else None
    try:
        db.commit()  # 先提交挂起事务，VACUUM 需要独占
        db.execute(text("VACUUM"))
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        raise HTTPException(status_code=500, detail=f"VACUUM 失败：{exc}") from exc
    after = os.path.getsize(path) if path else None
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="ops.db_vacuum",
                    detail={"before": before, "after": after}))
    db.commit()
    return {
        "ok": True,
        "before_mb": round(before / MB, 2) if before else None,
        "after_mb": round(after / MB, 2) if after else None,
        "freed_mb": round((before - after) / MB, 2) if before and after else None,
    }
