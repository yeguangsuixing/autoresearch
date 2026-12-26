"""回归测试：goal_summary 只做计数（不整行加载实验）；旧库补列支持 callable 默认值。"""

from sqlalchemy import create_engine, inspect, text

from app.db.session import _add_missing_columns
from tests.conftest import create_goal, create_project


def test_project_list_goal_summary_counts_experiments(client, h_admin1, app):
    from app.models import Experiment, User

    project = create_project(client, h_admin1)
    goal = create_goal(client, h_admin1, project["id"], name="计数目标")
    with app.state.session_factory() as db:
        uid = db.query(User).filter(User.email == "admin1@test.local").one().id
        rows = []
        for serial in range(1, 6):
            rows.append(Experiment(
                firm_id=1, goal_id=goal["id"], serial=serial, kind=0, parent=0, refs_list=[],
                slot=0, device="CPU", dataset={}, tests=[], prompt_snapshot="", state="completed",
                result="失败",
            ))
        rows.append(Experiment(
            firm_id=1, goal_id=goal["id"], serial=6, kind=0, parent=0, refs_list=[],
            slot=0, device="CPU", dataset={}, tests=[], prompt_snapshot="", state="running",
        ))
        db.add_all(rows)
        db.commit()
    r = client.get("/api/v1/projects", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    proj = next(p for p in body["projects"] if p["id"] == project["id"])
    g = next(x for x in proj["goals"] if x["id"] == goal["id"])
    assert g["live_count"] == 1
    assert g["hist_count"] == 5


def test_add_missing_columns_adds_nullable_callable_default_column(tmp_path):
    """旧库里缺 updated_at（default=utcnow 是 callable、可空）必须被补上。"""
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}", future=True)
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE mcp_servers (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, name VARCHAR(120) NOT NULL)"
        ))
    _add_missing_columns(engine)
    cols = {c["name"] for c in inspect(engine).get_columns("mcp_servers")}
    assert "updated_at" in cols
    assert "created_at" in cols
