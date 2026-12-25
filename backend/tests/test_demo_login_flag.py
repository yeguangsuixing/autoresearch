from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import hash_password
from app.main import create_app
from app.models import Firm, User


def _settings(tmp_path, **overrides) -> Settings:
    base = dict(
        database_url=f"sqlite:///{tmp_path / 'demo-login.db'}",
        sim_autostart=False,
        seed_demo=False,
        jwt_secret="test-secret-key-for-jwt-signing-0123456789",
        fernet_secret="test-fernet-secret-0123456789",
        frontend_dist=str(tmp_path / "no-dist"),
        workspace_dir=str(tmp_path / "workspaces"),
        llm_agents_enabled=False,
    )
    base.update(overrides)
    return Settings(**base)


def _seed_demo_users(app) -> tuple[int, int]:
    with app.state.session_factory() as db:
        firm = Firm(name="星河智能")
        db.add(firm)
        db.flush()
        ok = User(firm_id=firm.id, name="林澈", email="lin@xinghe.example",
                  password_hash=hash_password("orbit123"), role="firm_admin")
        changed = User(firm_id=firm.id, name="宋宁", email="song@xinghe.example",
                       password_hash=hash_password("another-pw"), role="member")
        db.add_all([ok, changed])
        db.commit()
        return ok.id, changed.id


def test_demo_login_flag_returns_only_whitelisted_default_password(tmp_path):
    app = create_app(_settings(tmp_path, demo_login_enabled=True))
    ok_id, changed_id = _seed_demo_users(app)
    client = TestClient(app)
    accounts = client.get("/api/v1/auth/demo-accounts").json()
    assert [a["id"] for a in accounts] == [ok_id]
    assert accounts[0]["email"] == "lin@xinghe.example"
    assert accounts[0]["demo_password"] == "orbit123"
    assert changed_id not in {a["id"] for a in accounts}


def test_demo_login_flag_off_by_default(tmp_path):
    app = create_app(_settings(tmp_path))
    _seed_demo_users(app)
    client = TestClient(app)
    assert client.get("/api/v1/auth/demo-accounts").json() == []
