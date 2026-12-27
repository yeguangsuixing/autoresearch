"""边界输入回归：分页/筛选/非法 id/非法枚举等参数不应导致 5xx。"""
import pytest

from tests.conftest import configure_agent, create_goal, create_project


@pytest.fixture
def goal_ctx(client, app, h_admin1):
    configure_agent(client, h_admin1)
    project = create_project(client, h_admin1, name="边界输入项目")
    goal = create_goal(client, h_admin1, project["id"], name="边界输入目标", target=[99.9, None, None], concurrency=1)
    return project, goal


def test_strategy_invalid_goal_id_is_404_not_500(client, h_admin1, goal_ctx):
    _project, _goal = goal_ctx
    pid = _project["id"]
    for bad in ("0", "-1", "999999999", "abc"):
        r = client.get(f"/api/v1/projects/{pid}/strategy", params={"goal_id": bad}, headers=h_admin1)
        assert r.status_code in (404, 422), (bad, r.status_code, r.text[:200])


def test_query_param_edges_never_500(client, h_admin1, goal_ctx):
    project, goal = goal_ctx
    gid = goal["id"]
    cases = [
        (f"/api/v1/goals/{gid}/experiments", {"page": v}) for v in ("0", "-1", "abc", "999999999")
    ]
    cases += [
        (f"/api/v1/goals/{gid}/experiments", {"page_size": v}) for v in ("0", "-1", "abc", "999999999")
    ]
    cases += [
        (f"/api/v1/goals/{gid}/experiments", {"status": "不存在的状态"}),
        (f"/api/v1/goals/{gid}/graph", {"mode": "bogus"}),
        (f"/api/v1/goals/{gid}/hypotheses", {"status": "bogus"}),
        (f"/api/v1/goals/{gid}/agent-runs", {"limit": "-1"}),
        (f"/api/v1/goals/{gid}/plans", {"limit": "999999"}),
        (f"/api/v1/goals/{gid}/subagents", {"limit": "-5"}),
        (f"/api/v1/goals/{gid}/logs", {}),
        ("/api/v1/ops/events", {"limit": "0", "offset": "-1"}),
        ("/api/v1/ops/events", {"limit": "abc"}),
        ("/api/v1/ops/usage", {"range": "bogus", "group_by": "bogus"}),
        ("/api/v1/ops/gpu/hours", {"range": "bogus", "group_by": "bogus"}),
        ("/api/v1/me/usage", {"range": "bogus", "group_by": "bogus"}),
        ("/api/v1/notifications", {"limit": "-1", "before_id": "abc"}),
        ("/api/v1/overview", {"scope": "bogus"}),
        ("/api/v1/projects", {"scope": "bogus"}),
        ("/api/v1/wiki/search", {"q": "x" * 5000, "limit": "0"}),
        ("/api/v1/experiments/compare", {"ids": ""}),
        ("/api/v1/experiments/compare", {"ids": "abc,def"}),
    ]
    for url, params in cases:
        r = client.get(url, params=params, headers=h_admin1)
        assert r.status_code < 500, f"{url} {params} -> {r.status_code} {r.text[:200]}"


def test_invalid_path_ids_never_500(client, h_admin1, goal_ctx):
    for url in (
        "/api/v1/projects/0", "/api/v1/projects/-1", "/api/v1/projects/999999999",
        "/api/v1/goals/0", "/api/v1/goals/-1", "/api/v1/goals/999999999",
        "/api/v1/experiments/0", "/api/v1/experiments/999999999",
        "/api/v1/training-envs/0", "/api/v1/eval-sets/999999999",
        "/api/v1/uploads/999999999", "/api/v1/goals/999999999/plans",
    ):
        r = client.get(url, headers=h_admin1)
        assert r.status_code < 500, f"{url} -> {r.status_code} {r.text[:200]}"
