"""GET /system/database 契约测试（SQLite，不依赖 PostgreSQL）。"""

URL = "/api/v1/system/database"


def test_system_database_requires_login(client):
    response = client.get(URL)
    assert response.status_code == 401


def test_system_database_sqlite(client, h_admin1):
    response = client.get(URL, headers=h_admin1)
    assert response.status_code == 200
    data = response.json()
    assert data["dialect"] == "sqlite"
    assert data["driver"] == "pysqlite"
    assert data["database"] == "test.db"
    assert data["version"]
    assert data["version"].startswith("3.")