import logging

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base

log = logging.getLogger("orbit")


def make_engine(database_url: str):
    # SQLite：模型调用期间其他请求的写操作最多等待 30 秒而不是 5 秒后报 database is locked
    connect_args = {"check_same_thread": False, "timeout": 30} if database_url.startswith("sqlite") else {}
    engine = create_engine(database_url, connect_args=connect_args, future=True)
    if database_url.startswith("sqlite"):
        from sqlalchemy import event

        @event.listens_for(engine, "connect")
        def _set_pragma(dbapi_conn, _):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

    return engine


def make_session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def init_schema(engine):
    import app.models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _add_missing_columns(engine)
    _add_missing_indexes(engine)
    _backfill_version_metric_names(engine)


def _add_missing_indexes(engine) -> None:
    """create_all 不会给已有表补索引；这里补上报告查询依赖的索引（SQLite / PostgreSQL 通用）。

    大库首次建索引可能耗时，失败只记录日志，不阻断启动。
    """
    from sqlalchemy import text

    try:
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_agent_runs_goal_kind_id "
                "ON agent_runs (goal_id, kind, id)"
            ))
    except Exception:  # noqa: BLE001  旧库无表或建索引失败时忽略，启动不应失败
        log.warning("ensure index ix_agent_runs_goal_kind_id failed", exc_info=True)


def _add_missing_columns(engine):
    """create_all 不会给已有表加列；这里为旧库补上后来新增的可空列（SQLite / PostgreSQL 通用）。"""
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if table.name not in existing_tables:
                continue
            present = {c["name"] for c in inspector.get_columns(table.name)}
            for col in table.columns:
                if col.name in present or col.primary_key:
                    continue
                if col.default is not None and not col.default.is_scalar:
                    continue
                col_type = col.type.compile(engine.dialect)
                if not col.nullable:
                    # 非空列必须带常量默认值才能给已有表补列（如 reasoning TEXT NOT NULL DEFAULT ''）
                    if col.default is None or callable(col.default.arg):
                        continue
                    default = col.default.arg
                    if isinstance(default, bool):
                        literal = "TRUE" if default else "FALSE"
                    elif isinstance(default, (int, float)):
                        literal = str(default)
                    elif isinstance(default, str):
                        literal = "'" + default.replace("'", "''") + "'"
                    else:
                        continue
                    conn.execute(text(
                        f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col_type} DEFAULT {literal} NOT NULL'
                    ))
                    continue
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col_type}'))


def _backfill_version_metric_names(engine) -> None:
    """旧库补列后，用项目当前指标名与任务类型回填历史版本，避免目标指标继续跟着项目漂移。

    项目上为 NULL 的历史数据保持 NULL，运行时再按任务文本 / 领域推导。
    """
    from sqlalchemy import text

    try:
        with engine.begin() as conn:
            conn.execute(text(
                "UPDATE project_config_versions SET metric_names = ("
                "SELECT projects.metric_names FROM projects "
                "WHERE projects.id = project_config_versions.project_id) "
                "WHERE metric_names IS NULL"
            ))
            conn.execute(text(
                "UPDATE project_config_versions SET task_type = ("
                "SELECT projects.task_type FROM projects "
                "WHERE projects.id = project_config_versions.project_id) "
                "WHERE task_type IS NULL"
            ))
    except Exception:  # noqa: BLE001  旧库/无表时忽略，启动不应失败
        pass
