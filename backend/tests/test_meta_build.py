from __future__ import annotations

import hashlib

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services import build_info


def _settings(tmp_path, **overrides) -> Settings:
    base = dict(
        database_url=f"sqlite:///{tmp_path / 'meta-build.db'}",
        sim_autostart=False,
        seed_demo=False,
        jwt_secret="test-secret-key-for-jwt-signing-0123456789",
        fernet_secret="test-fernet-secret-0123456789",
        frontend_dist=str(tmp_path / "dist"),
        workspace_dir=str(tmp_path / "workspaces"),
        llm_agents_enabled=False,
    )
    base.update(overrides)
    return Settings(**base)


def _write_dist(tmp_path, html: str = "<html><body>orbit</body></html>") -> str:
    dist = tmp_path / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text(html, encoding="utf-8")
    return str(dist)


def test_meta_build_returns_ui_build_and_desktop_policy(tmp_path):
    dist = _write_dist(tmp_path)
    expected = hashlib.sha256((tmp_path / "dist" / "index.html").read_bytes()).hexdigest()[:12]
    app = create_app(_settings(
        tmp_path,
        frontend_dist=dist,
        desktop_latest_version="0.4.0",
        desktop_min_version="0.2.0",
        desktop_download_url="https://orbit.example.com/desktop/Orbit-Setup-0.4.0.exe",
        desktop_update_url="https://orbit.example.com/desktop",
    ))
    client = TestClient(app)
    res = client.get("/api/v1/meta/build")
    assert res.status_code == 200
    data = res.json()
    assert data["build"] == expected
    assert data["generated_at"]
    assert data["api_version"] == "1"
    assert data["desktop"] == {
        "latest_version": "0.4.0",
        "min_version": "0.2.0",
        "download_url": "https://orbit.example.com/desktop/Orbit-Setup-0.4.0.exe",
        "update_url": "https://orbit.example.com/desktop/",
        "remote_ui": True,
    }


def test_meta_build_update_url_derived_from_download_url(tmp_path):
    _write_dist(tmp_path)
    app = create_app(_settings(
        tmp_path,
        desktop_download_url="https://orbit.example.com/desktop/Orbit-Setup-0.4.0.exe",
    ))
    desktop = TestClient(app).get("/api/v1/meta/build").json()["desktop"]
    assert desktop["update_url"] == "https://orbit.example.com/desktop/"


def test_meta_build_update_url_derived_from_hosted_update_dir(tmp_path):
    _write_dist(tmp_path)
    updates = tmp_path / "updates"
    updates.mkdir()
    (updates / "latest.yml").write_text("version: 0.4.0\n", encoding="utf-8")
    app = create_app(_settings(tmp_path, desktop_update_dir=str(updates)))
    client = TestClient(app)
    desktop = client.get("/api/v1/meta/build").json()["desktop"]
    assert desktop["update_url"] == "http://testserver/desktop-updates/"
    res = client.get("/desktop-updates/latest.yml")
    assert res.status_code == 200
    assert "version: 0.4.0" in res.text


def test_meta_build_hosted_update_dir_derives_download_and_update_urls(tmp_path):
    _write_dist(tmp_path)
    updates = tmp_path / "updates"
    updates.mkdir()
    (updates / "latest.yml").write_text("version: 0.4.0\n", encoding="utf-8")
    (updates / "Orbit Setup 0.4.0.exe").write_bytes(b"exe")
    app = create_app(_settings(tmp_path, desktop_update_dir=str(updates)))
    desktop = TestClient(app).get("/api/v1/meta/build").json()["desktop"]
    assert desktop["download_url"] == "http://testserver/desktop-updates/Orbit%20Setup%200.4.0.exe"
    assert desktop["update_url"] == "http://testserver/desktop-updates/"
    assert desktop["latest_version"] == "0.4.0"


def test_meta_build_latest_version_prefers_feed_over_env(tmp_path):
    _write_dist(tmp_path)
    updates = tmp_path / "updates"
    updates.mkdir()
    (updates / "latest.yml").write_text(
        "version: 0.6.0\nfiles:\n  - url: 'Orbit%20Setup%200.6.0.exe'\n    sha512: 'abc'\n    size: 3\n",
        encoding="utf-8",
    )
    (updates / "Orbit Setup 0.6.0.exe").write_bytes(b"exe")
    app = create_app(_settings(tmp_path, desktop_update_dir=str(updates), desktop_latest_version="0.5.0"))
    desktop = TestClient(app).get("/api/v1/meta/build").json()["desktop"]
    assert desktop["latest_version"] == "0.6.0"
    assert desktop["download_url"] == "http://testserver/desktop-updates/Orbit%20Setup%200.6.0.exe"


def test_meta_build_desktop_policy_defaults_empty(tmp_path):
    _write_dist(tmp_path)
    app = create_app(_settings(tmp_path))
    data = TestClient(app).get("/api/v1/meta/build").json()
    assert data["desktop"]["latest_version"] == ""
    assert data["desktop"]["min_version"] == ""
    assert data["desktop"]["download_url"] == ""
    assert data["desktop"]["update_url"] == ""
    assert data["desktop"]["remote_ui"] is True


def test_meta_build_unknown_when_dist_missing(tmp_path):
    app = create_app(_settings(tmp_path))
    data = TestClient(app).get("/api/v1/meta/build").json()
    assert data["build"] == "unknown"
    assert data["generated_at"] is None
    assert data["api_version"] == "1"


def test_frontend_build_hash_changes_when_index_rebuilt(tmp_path):
    dist = _write_dist(tmp_path, "<html>v1</html>")
    first = build_info.frontend_build(dist)["build"]
    (tmp_path / "dist" / "index.html").write_text("<html>v2-longer</html>", encoding="utf-8")
    second = build_info.frontend_build(dist)["build"]
    assert first != second
