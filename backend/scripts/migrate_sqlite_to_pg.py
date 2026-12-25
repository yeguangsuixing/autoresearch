"""把 SQLite 库中的数据迁移到 PostgreSQL。

在 ``backend`` 目录下运行::

    python -m scripts.migrate_sqlite_to_pg \
        --sqlite ./orbit.db \
        --pg postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit

常用参数：

- ``--sqlite``：源 SQLite 文件或 URL；省略时读取 ``ORBIT_DATABASE_URL``（仅当其指向 SQLite），
  否则使用 ``./orbit.db``。
- ``--pg``：目标 PostgreSQL URL；省略时读取 ``ORBIT_PG_URL``。
- ``--truncate``：迁移前清空目标库中本次要迁移的表（RESTART IDENTITY CASCADE）。
- ``--dry-run``：只统计源库行数，不写目标库。
- ``--batch``：每批写入行数，默认 500。

目标表结构应已由应用启动时的 ``init_schema``（或 Alembic）创建；脚本只复制两边都存在的列，
按 ``Base.metadata.sorted_tables`` 的外键依赖顺序写入。遇到目标库已存在的主键会跳过并计数。
每张表使用独立事务：失败时回滚当前表并给出表名，已成功的表保留。迁移完成后重置所有含自增
``id`` 列的 PostgreSQL 序列，避免后续插入主键冲突。
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Iterable

from sqlalchemy import Integer, create_engine, func, inspect, select, text, tuple_
from sqlalchemy.engine import Engine
from sqlalchemy.schema import Table

import app.models  # noqa: F401  注册全部模型
from app.db.base import Base
from app.db.session import normalize_database_url


def _default_sqlite_url() -> str:
    env_url = str(os.environ.get("ORBIT_DATABASE_URL", "") or "")
    if env_url.startswith("sqlite"):
        return env_url
    return "sqlite:///./orbit.db"


def _as_sqlite_url(value: str) -> str:
    """接受文件路径或 SQLite URL。"""
    if "://" in value:
        return value
    return "sqlite:///" + value.replace("\\", "/")


def _quote_table(engine: Engine, name: str) -> str:
    return engine.dialect.identifier_preparer.quote(name)


def _source_count(engine: Engine, table: Table) -> int:
    with engine.connect() as conn:
        return int(conn.scalar(select(func.count()).select_from(table)) or 0)


def _target_count(engine: Engine, table: Table) -> int:
    with engine.connect() as conn:
        return int(conn.scalar(select(func.count()).select_from(table)) or 0)


def _common_columns(source: Engine, target: Engine, table: Table) -> list[str]:
    source_cols = {c["name"] for c in inspect(source).get_columns(table.name)}
    target_cols = {c["name"] for c in inspect(target).get_columns(table.name)}
    return [c.name for c in table.columns if c.name in source_cols and c.name in target_cols]


def _primary_key(table: Table) -> list[str]:
    return [c.name for c in table.primary_key.columns]


def _existing_keys(conn, table: Table, pk_cols: list[str], keys: list[tuple]) -> set[tuple]:
    """查询目标表中本批已存在的主键。"""
    if not keys:
        return set()
    if len(pk_cols) == 1:
        col = table.c[pk_cols[0]]
        values = [k[0] for k in keys]
        return {(v,) for v in conn.execute(select(col).where(col.in_(values))).scalars()}
    cols = [table.c[name] for name in pk_cols]
    rows = conn.execute(select(*cols).where(tuple_(*cols).in_(keys))).all()
    return {tuple(row) for row in rows}


def _truncate(target: Engine, tables: Iterable[Table]) -> None:
    names = [t.name for t in tables]
    if not names:
        return
    quoted = ", ".join(_quote_table(target, name) for name in names)
    with target.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {quoted} RESTART IDENTITY CASCADE"))


def _reset_sequences(target: Engine, tables: Iterable[Table]) -> None:
    """导入后把 PostgreSQL 自增序列推进到当前最大 id。"""
    with target.begin() as conn:
        for table in tables:
            if "id" not in table.c or not isinstance(table.c["id"].type, Integer):
                continue
            seq = conn.scalar(
                text("SELECT pg_get_serial_sequence(:table_name, 'id')"),
                {"table_name": table.name},
            )
            if not seq:
                continue
            quoted = _quote_table(target, table.name)
            max_id = conn.scalar(text(f"SELECT MAX(id) FROM {quoted}"))
            if max_id is None:
                conn.execute(text("SELECT setval(:seq, 1, false)"), {"seq": seq})
            else:
                conn.execute(
                    text("SELECT setval(:seq, :value, true)"),
                    {"seq": seq, "value": int(max_id)},
                )


def _migrate_table(
    source: Engine,
    target: Engine,
    table: Table,
    *,
    batch_size: int,
) -> tuple[int, int, int]:
    """复制一张表，返回 (源行数, 写入行数, 跳过行数)。"""
    columns = _common_columns(source, target, table)
    if not columns:
        return 0, 0, 0
    pk_cols = _primary_key(table)
    inserted = 0
    skipped = 0
    seen = 0
    selected = [table.c[name] for name in columns]

    with source.connect() as sconn, target.begin() as tconn:
        result = sconn.execution_options(stream_results=True).execute(select(*selected))
        batch: list[dict] = []
        for row in result:
            seen += 1
            batch.append(dict(row._mapping))
            if len(batch) < batch_size:
                continue
            inserted, skipped = _write_batch(tconn, table, pk_cols, batch, inserted, skipped)
            batch = []
        if batch:
            inserted, skipped = _write_batch(tconn, table, pk_cols, batch, inserted, skipped)

    return seen, inserted, skipped


def _write_batch(conn, table: Table, pk_cols: list[str], batch: list[dict],
                 inserted: int, skipped: int) -> tuple[int, int]:
    rows = batch
    if pk_cols:
        keys = [tuple(row[name] for name in pk_cols) for row in rows]
        existing = _existing_keys(conn, table, pk_cols, keys)
        if existing:
            rows = [row for row in rows if tuple(row[name] for name in pk_cols) not in existing]
            skipped += len(batch) - len(rows)
    if rows:
        conn.execute(table.insert(), rows)
        inserted += len(rows)
    return inserted, skipped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把 SQLite 数据迁移到 PostgreSQL")
    parser.add_argument("--sqlite", default=_default_sqlite_url(),
                        help="源 SQLite 文件路径或 URL（默认 ORBIT_DATABASE_URL 或 ./orbit.db）")
    parser.add_argument("--pg", default=os.environ.get("ORBIT_PG_URL", ""),
                        help="目标 PostgreSQL URL（默认 ORBIT_PG_URL）")
    parser.add_argument("--truncate", action="store_true", help="迁移前清空目标表")
    parser.add_argument("--dry-run", action="store_true", help="只统计源库行数，不写目标库")
    parser.add_argument("--batch", type=int, default=500, help="每批写入行数（默认 500）")
    args = parser.parse_args(argv)

    if args.batch < 1:
        parser.error("--batch 必须为正整数")
    if not args.pg:
        parser.error("必须通过 --pg 或 ORBIT_PG_URL 指定目标 PostgreSQL URL")
    if args.pg.startswith("postgresql") or args.pg.startswith("postgres://"):
        pg_url = normalize_database_url(args.pg)
    else:
        pg_url = args.pg
    if not pg_url.startswith("postgresql"):
        parser.error(f"目标不是 PostgreSQL URL: {args.pg}")

    sqlite_url = _as_sqlite_url(args.sqlite)
    source = create_engine(sqlite_url, future=True)
    target = create_engine(pg_url, future=True, pool_pre_ping=True)

    try:
        source_tables = set(inspect(source).get_table_names())
        target_tables = set(inspect(target).get_table_names())
        tables = [
            table for table in Base.metadata.sorted_tables
            if table.name in source_tables and table.name in target_tables
        ]
        missing_target = sorted(
            table.name for table in Base.metadata.sorted_tables
            if table.name in source_tables and table.name not in target_tables
        )
        if missing_target:
            print("[WARN] 目标库缺少表，已跳过：" + ", ".join(missing_target), file=sys.stderr)
        if not tables:
            print("[ERROR] 没有可迁移的表：请确认源库与目标库都已初始化", file=sys.stderr)
            return 1

        if args.dry_run:
            total = 0
            print("[DRY-RUN] 源库行数：")
            for table in tables:
                count = _source_count(source, table)
                total += count
                print(f"  {table.name:<36} {count:>8}")
            print(f"[DRY-RUN] 合计 {total} 行，未写入目标库")
            return 0

        if args.truncate:
            print("[INFO] 清空目标表 ...", flush=True)
            _truncate(target, tables)

        total_source = 0
        total_inserted = 0
        total_skipped = 0
        print(f"{'表名':<36} {'源行数':>8} {'写入':>8} {'跳过':>6} {'目标行数':>8}")
        for table in tables:
            try:
                source_count, inserted, skipped = _migrate_table(
                    source, target, table, batch_size=args.batch
                )
            except Exception as exc:  # noqa: BLE001  当前表事务已回滚
                print(f"[FAIL] 表 {table.name} 迁移失败，已回滚该表：{exc}", file=sys.stderr)
                return 1
            target_count = _target_count(target, table)
            total_source += source_count
            total_inserted += inserted
            total_skipped += skipped
            print(
                f"{table.name:<36} {source_count:>8} {inserted:>8} "
                f"{skipped:>6} {target_count:>8}",
                flush=True,
            )

        _reset_sequences(target, tables)
        print(
            f"[DONE] 源 {total_source} 行，写入 {total_inserted} 行，"
            f"跳过 {total_skipped} 行（目标已存在），序列已重置"
        )
        return 0
    finally:
        source.dispose()
        target.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
