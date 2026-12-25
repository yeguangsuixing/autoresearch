"""PostgreSQL 冒烟测试：仅当 ORBIT_TEST_PG_URL 存在时运行。

覆盖 init_schema 补列、JSON 读写、UserNotification 与 ChatTurnEvent 的 seq 唯一/重试路径。
测试会在目标 PostgreSQL 实例上创建并在结束后删除一个临时数据库，不会改动已有库。
"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.db.session import init_schema, make_engine, make_session_factory
from app.models import ChatTurn, ChatTurnEvent, Firm, Project, User, UserNotification
from app.services import chat_turns, user_notifications

PG_URL = os.environ.get("ORBIT_TEST_PG_URL", "").strip()

pytestmark = pytest.mark.skipif(not PG_URL, reason="未设置 ORBIT_TEST_PG_URL，跳过 PostgreSQL 冒烟测试")


@pytest.fixture(scope="module")
def pg_admin():
    url = make_url(PG_URL)
    admin = create_engine(
        url.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
        pool_pre_ping=True,
        future=True,
    )
    try:
        with admin.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"无法连接 PostgreSQL: {exc}")
    yield admin
    admin.dispose()


@pytest.fixture
def pg_url(pg_admin):
    url = make_url(PG_URL)
    name = "orbit_smoke_" + uuid.uuid4().hex[:10]
    with pg_admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        yield url.set(database=name)
    finally:
        with pg_admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture
def pg_engine(pg_url):
    engine = make_engine(pg_url.render_as_string(hide_password=False))
    try:
        yield engine
    finally:
        engine.dispose()


def _seed_owner(engine):
    factory = make_session_factory(engine)
    with factory() as db:
        firm = Firm(name="PG 测试公司")
        db.add(firm)
        db.flush()
        user = User(
            firm_id=firm.id,
            name="PG 测试用户",
            email=f"pg-{uuid.uuid4().hex[:8]}@test.local",
            password_hash="x",
            role="firm_admin",
        )
        db.add(user)
        db.commit()
        return firm.id, user.id


def test_init_schema_adds_missing_columns(pg_engine):
    # 模拟旧 SQLite 迁移过来的 PG 旧表：缺少后来新增的列
    with pg_engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE training_envs ("
            "id SERIAL PRIMARY KEY, owner_id INTEGER NOT NULL, name VARCHAR(120) NOT NULL, "
            "host VARCHAR(255) NOT NULL, username VARCHAR(120) NOT NULL)"
        ))
        conn.execute(text(
            "CREATE TABLE data_breeding_runs ("
            "id SERIAL PRIMARY KEY, task_id INTEGER NOT NULL, project_id INTEGER NOT NULL)"
        ))
        # 旧表缺少报告查询索引，由 _add_missing_indexes 补建
        conn.execute(text(
            "CREATE TABLE agent_runs (id SERIAL PRIMARY KEY, goal_id INTEGER NOT NULL, kind VARCHAR(20) NOT NULL)"
        ))

    init_schema(pg_engine)

    index_names = {idx["name"] for idx in inspect(pg_engine).get_indexes("agent_runs")}
    assert "ix_agent_runs_goal_kind_id" in index_names

    cols = {c["name"]: c for c in inspect(pg_engine).get_columns("training_envs")}
    assert {"port", "auth_type", "remote_root", "reference_dir", "kind", "seed_allowlist", "overlay"} <= set(cols)
    assert "JSON" in str(cols["seed_allowlist"]["type"]).upper()

    with pg_engine.begin() as conn:
        row = conn.execute(text(
            "INSERT INTO training_envs (owner_id, name, host, username) "
            "VALUES (1, 'env', '127.0.0.1', 'root') "
            "RETURNING port, auth_type, remote_root, reference_dir"
        )).one()
        assert row.port == 22
        assert row.auth_type == "password"
        assert row.remote_root == "/tmp/orbit"
        assert row.reference_dir == ""
        # 非空布尔列补列：DEFAULT FALSE NOT NULL
        flag = conn.execute(text(
            "INSERT INTO data_breeding_runs (task_id, project_id) VALUES (1, 1) RETURNING is_registered"
        )).scalar_one()
        assert flag is False


def test_json_columns_roundtrip(pg_engine):
    init_schema(pg_engine)
    firm_id, user_id = _seed_owner(pg_engine)
    factory = make_session_factory(pg_engine)
    with factory() as db:
        project = Project(
            firm_id=firm_id,
            owner_id=user_id,
            name="JSON 项目",
            info=[{"name": "主训练集", "rows": 3}],
            metric_keys=[0, 1, 2],
            base_metrics=[],
            breed_env_ids=[3, 4],
            contract={"ok": True, "checks": [{"name": "data", "ok": True}]},
        )
        db.add(project)
        db.commit()
        project_id = project.id

    with factory() as db:
        row = db.get(Project, project_id)
        assert row.info == [{"name": "主训练集", "rows": 3}]
        assert row.metric_keys == [0, 1, 2]
        assert row.breed_env_ids == [3, 4]
        assert row.contract == {"ok": True, "checks": [{"name": "data", "ok": True}]}


def test_user_notification_emit_and_query(pg_engine):
    init_schema(pg_engine)
    firm_id, user_id = _seed_owner(pg_engine)
    factory = make_session_factory(pg_engine)
    with factory() as db:
        notification_id = user_notifications.emit(
            db,
            firm_id=firm_id,
            user_id=user_id,
            kind="smoke",
            title="PG 通知",
            body="通知正文",
            severity="warning",
            target_type="goal",
            target_id=42,
            link_path="/goals/42",
        )
        db.commit()
    assert notification_id

    with factory() as db:
        row = db.get(UserNotification, notification_id)
        assert row is not None
        assert row.title == "PG 通知"
        assert row.body == "通知正文"
        assert row.severity == "warning"
        assert row.target_type == "goal"
        assert row.target_id == 42
        assert user_notifications.unread_count(db, db.get(User, user_id)) == 1


def test_chat_turn_event_seq_unique_and_retry(pg_engine):
    init_schema(pg_engine)
    factory = make_session_factory(pg_engine)
    with factory() as db:
        turn = ChatTurn(firm_id=1, kind="draft", target_id=1, user_id=1, status="running", user_text="hi")
        db.add(turn)
        db.commit()
        turn_id = turn.id

    assert chat_turns.append_event(factory, turn_id, {"type": "text", "text": "a"}) == 1
    assert chat_turns.append_event(factory, turn_id, {"type": "text", "text": "b"}) == 2

    events = chat_turns.load_events(factory, turn_id)
    assert [event["seq"] for event in events] == [1, 2]
    assert events[1]["data"]["text"] == "b"

    # 唯一约束在 PG 下同样生效
    with factory() as db:
        db.add(ChatTurnEvent(turn_id=turn_id, seq=2, type="text", data={}))
        with pytest.raises(IntegrityError):
            db.commit()

    # 模拟一次唯一冲突后重试成功（PostgreSQL 23505 / SQLite UNIQUE 均识别为可重试冲突）
    calls = {"count": 0}

    def flaky():
        calls["count"] += 1
        if calls["count"] == 1:
            raise IntegrityError("stmt", {}, Exception("duplicate key value violates unique constraint"))
        return 7

    assert chat_turns._with_retry(flaky) == 7
    assert calls["count"] == 2
