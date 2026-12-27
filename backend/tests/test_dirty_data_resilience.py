"""脏数据防御：旧库/手工改库写入的非规范 JSON 字段不应让只读接口 500。"""
import pytest

from app.models import Goal
from tests.conftest import configure_agent, create_goal, create_project


@pytest.fixture
def ctx(client, app, h_admin1):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="脏数据项目")
    goal = create_goal(client, h_admin1, project["id"], name="脏数据目标", target=[99.9, None, None], concurrency=1)
    return project, goal


@pytest.mark.parametrize("field,value", [
    ("conditions", [1, "x", {"metric": 1}]),
    ("conditions", {"a": 1}),
    ("conditions", "bad"),
    ("dataset", "bad"),
    ("dataset", 123),
])
def test_corrupt_goal_json_reads_without_500(client, app, h_admin1, ctx, field, value):
    project, goal = ctx
    gid, pid = goal["id"], project["id"]
    with app.state.session_factory() as db:
        setattr(db.get(Goal, gid), field, value)
        db.commit()
    for url in (f"/api/v1/goals/{gid}", f"/api/v1/goals/{gid}/graph?mode=focus",
                f"/api/v1/goals/{gid}/experiments", f"/api/v1/goals/{gid}/experience",
                f"/api/v1/goals/{gid}/plans", f"/api/v1/projects/{pid}"):
        r = client.get(url, headers=h_admin1)
        assert r.status_code < 500, f"{field}={value!r} -> {url} {r.status_code} {r.text[:160]}"


@pytest.mark.parametrize("field,value", [
    ("slots", "bad"),
    ("tests", {"a": 1}),
    ("held", "bad"),
    ("log", "bad"),
    ("best", ["x", None, "y"]),
    ("target", {"a": 1}),
])
def test_corrupt_goal_scalar_fields_read_without_500(client, app, h_admin1, ctx, field, value):
    project, goal = ctx
    gid = goal["id"]
    with app.state.session_factory() as db:
        setattr(db.get(Goal, gid), field, value)
        db.commit()
    r = client.get(f"/api/v1/goals/{gid}", headers=h_admin1)
    assert r.status_code < 500, f"{field}={value!r} -> {r.status_code} {r.text[:160]}"
