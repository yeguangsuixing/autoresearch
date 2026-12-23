import json

from app.models import Goal, User
from app.services import coordinator
from app.services.coordinator_tools import execute
from tests.conftest import configure_agent
from tests.test_coordinator_stop import _goal, _me


def test_goal_tools(app, client, h_admin1, h_admin2):
    configure_agent(client, h_admin1)
    _, g = _goal(client, h_admin1, "工具验证")
    gid = g["id"]
    with app.state.session_factory() as db:
        user = db.get(User, _me(client, h_admin1)["id"])
        other = db.get(User, _me(client, h_admin2)["id"])
        assert not execute(db, other, gid, "read_plan", {})[0]
        assert not execute(db, other, gid, "write_guidance", {"guide": "bad"})[0]
        assert not execute(db, user, gid, "get_experiments", {"goal_id": gid + 1})[0]
        assert execute(db, user, gid, "write_guidance", {"guide": "check"})[0]
        assert db.get(Goal, gid).guide == "check"
        assert execute(db, user, gid, "write_plan", {"ideas": [{"title": "A", "change": "B"}]})[0]
        assert not execute(db, user, gid, "write_plan", {"ideas": []})[0]
        assert json.loads(execute(db, user, gid, "read_plan", {})[2])["plan"]["ideas"][0]["title"] == "A"
        assert json.loads(execute(db, user, gid, "get_experiments", {})[2])[0]["serial"] == 1
        assert not execute(db, user, gid, "get_agent_messages", {"serial": 999})[0]
        coordinator.developer_feedback(db, user, gid, "review")
        assert coordinator.list_messages(db, user, gid)["messages"][-1]["role"] == "developer"


def test_compact():
    history = [{"role": "user", "content": str(i)} for i in range(40)]
    output = coordinator.compact_history(history, 500)
    assert len(output) < len(history) and output[-1] == history[-1]
