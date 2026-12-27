import logging

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base

log = logging.getLogger("orbit")


def normalize_database_url(database_url: str) -> str:
    """规范化数据库 URL：PostgreSQL 统一使用 psycopg 3 驱动。

    Heroku 风格 ``postgres://`` 与 SQLAlchemy 旧写法 ``postgresql://`` 都会改写成
    ``postgresql+psycopg://``，避免 SQLAlchemy 默认寻找未安装的 psycopg2。其它 URL 原样返回。
    """
    url = str(database_url or "")
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def make_engine(database_url: str):
    """按数据库类型创建 Engine。

    - SQLite：保留 check_same_thread / timeout 与 WAL、外键 PRAGMA（测试与本地回退）。
    - PostgreSQL：启用 pool_pre_ping 与有界连接池，避免长连接被服务端断开后报错。
    - 其它方言：保持原有 create_engine 行为。
    """
    url = normalize_database_url(database_url)
    is_sqlite = url.startswith("sqlite")
    is_postgres = url.startswith("postgresql")
    # SQLite：模型调用期间其它请求的写操作最多等待 30 秒，而不是 5 秒后报 database is locked
    connect_args = {"check_same_thread": False, "timeout": 30} if is_sqlite else {}
    kwargs = {"connect_args": connect_args, "future": True}
    if is_postgres:
        # 生产库：连接失效自动探活；限制连接池并定期回收，防止长连接被中间件/数据库断开
        kwargs.update(pool_pre_ping=True, pool_size=10, max_overflow=20, pool_recycle=1800)
    engine = create_engine(url, **kwargs)
    if is_sqlite:
        from sqlalchemy import event

        @event.listens_for(engine, "connect")
        def _set_pragma(dbapi_conn, _):
            cur = dbapi_conn.cursor()
            mode = cur.execute("PRAGMA journal_mode=WAL").fetchone()
            cur.execute("PRAGMA busy_timeout=30000")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
            if mode and str(mode[0]).lower() != "wal":
                log.warning(
                    "SQLite journal_mode=%s（未能启用 WAL）：数据库文件可能位于网络盘/挂载卷，"
                    "并发写入容易 database is locked；请把数据库放到本机磁盘或改用 PostgreSQL",
                    mode[0],
                )

    return engine


_latest_session_factory = None


def get_latest_session_factory():
    """最近创建的 Session 工厂（进程内只有一个数据库；供少量无 db 会话的兼容路径使用）。"""
    return _latest_session_factory


def make_session_factory(engine):
    global _latest_session_factory
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    _latest_session_factory = factory
    return factory


def init_schema(engine):
    from sqlalchemy import inspect

    import app.models  # noqa: F401

    # 全新库：create_all 已建出当前完整结构，跳过一次逐表补齐列的反射检查
    # （测试每个用例都是新库，这一步在 1000+ 用例上累计可观）
    fresh = not inspect(engine).get_table_names()
    Base.metadata.create_all(bind=engine)
    if not fresh:
        _add_missing_columns(engine)
    _add_missing_indexes(engine)
    _backfill_version_metric_names(engine)
    _migrate_prompt_template_roles(engine)
    _backfill_plan_versions(engine)


def _backfill_plan_versions(engine) -> None:
    """旧库补列后，为历史成功计划（kind=plan, status=ok）按目标内 id 顺序回填计划版本号（1 起步）。

    已有 plan_version 的行保持不动；只补 NULL 行，按同目标同版本区间内排在前面的有效行数计数。
    """
    from sqlalchemy import inspect, text

    try:
        inspector = inspect(engine)
        if "agent_runs" not in set(inspector.get_table_names()):
            return
        cols = {c["name"] for c in inspector.get_columns("agent_runs")}
        if "plan_version" not in cols:
            return
        with engine.begin() as conn:
            conn.execute(text(
                "UPDATE agent_runs SET plan_version = ("
                "SELECT COUNT(*) FROM agent_runs r2 "
                "WHERE r2.goal_id = agent_runs.goal_id AND r2.kind = 'plan' "
                "AND r2.status = 'ok' AND r2.id <= agent_runs.id) "
                "WHERE kind = 'plan' AND status = 'ok' AND plan_version IS NULL"
            ))
    except Exception:  # noqa: BLE001  回填失败不影响启动
        log.warning("backfill agent_runs.plan_version failed", exc_info=True)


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
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_experiments_goal_state "
                "ON experiments (goal_id, state)"
            ))
    except Exception:  # noqa: BLE001  旧库无表或建索引失败时忽略，启动不应失败
        log.warning("ensure index ix_agent_runs_goal_kind_id failed", exc_info=True)


def _add_missing_columns(engine):
    """create_all 不会给已有表加列；这里为旧库补上后来新增的可空列（SQLite / PostgreSQL 通用）。"""
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    preparer = engine.dialect.identifier_preparer
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if table.name not in existing_tables:
                continue
            present = {c["name"] for c in inspector.get_columns(table.name)}
            for col in table.columns:
                if col.name in present or col.primary_key:
                    continue
                col_type = col.type.compile(engine.dialect)
                table_name = preparer.quote(table.name)
                column_name = preparer.quote(col.name)
                if not col.nullable:
                    # 非空列必须带常量默认值才能给已有表补列（如 reasoning TEXT NOT NULL DEFAULT ''）
                    if col.default is None or callable(col.default.arg):
                        continue
                    default = col.default.arg
                    if isinstance(default, bool):
                        # PostgreSQL 的布尔列不能写 0/1；TRUE/FALSE 在 SQLite 3.23+ 同样可用
                        literal = "TRUE" if default else "FALSE"
                    elif isinstance(default, (int, float)):
                        literal = str(default)
                    elif isinstance(default, str):
                        literal = "'" + default.replace("'", "''") + "'"
                    else:
                        continue
                    conn.execute(text(
                        f"ALTER TABLE {table_name} ADD COLUMN {column_name} {col_type} DEFAULT {literal} NOT NULL"
                    ))
                    continue
                conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {col_type}"))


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


def _migrate_prompt_template_roles(engine) -> None:
    """场景模板角色编号迁移：删掉从未被使用的「新建目标」后，旧编号
    0 新建项目 / 1 修改项目 / 2 新建目标 / 3 派发 / 4 协调者对话
    改为 0 新建项目 / 1 修改项目 / 2 派发 / 3 协调者对话（旧 2 号行删除）。
    仅当旧布局仍在（存在 role=4 行）时才迁移，避免二次启动把新 2 号（派发）误删。
    """
    from sqlalchemy import inspect, text

    try:
        if "prompt_templates" not in set(inspect(engine).get_table_names()):
            return
        with engine.begin() as conn:
            has_old_4 = conn.execute(
                text("SELECT COUNT(*) FROM prompt_templates WHERE role = 4")
            ).scalar()
            if not has_old_4:
                return  # 已是新布局（0/1/2/3，无 4 号行），无需迁移
            conn.execute(text("DELETE FROM prompt_templates WHERE role = 2"))
            conn.execute(text("UPDATE prompt_templates SET role = 9 WHERE role = 3"))
            conn.execute(text("UPDATE prompt_templates SET role = 3 WHERE role = 4"))
            conn.execute(text("UPDATE prompt_templates SET role = 2 WHERE role = 9"))
    except Exception:  # noqa: BLE001  旧库/无表时忽略，启动不应失败
        log.warning("migrate prompt_template roles failed", exc_info=True)
