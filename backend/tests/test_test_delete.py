"""删除独立测试集：仅属主可操作；被目标引用时拒绝；删除生成新配置版本并写审计日志。"""

from sqlalchemy import select

from app.db.base import utcnow
from app.models import AuditLog, Goal, Project, ProjectConfigVersion
from tests.conftest import create_goal, create_project


def _versions(app, project_id):
    with app.state.session_factory() as db:
        return db.scalars(
            select(ProjectConfigVersion)
            .where(ProjectConfigVersion.project_id == project_id)
            .order_by(ProjectConfigVersion.version)
        ).all()


def test_delete_test_creates_new_version_and_audit_log(client, h_admin1, app):
    project = create_project(client, h_admin1, name="删除测试集项目")
    pid = project["id"]
    r = client.post(
        f"/api/v1/projects/{pid}/tests", headers=h_admin1,
        json={"name": "噪声测试", "path": "/data/test_noise", "description": "噪声场景"},
    )
    assert r.status_code == 200, r.text
    assert [t[0] for t in r.json()["tests"]] == ["基准测试集", "噪声测试"]
    version_before = r.json()["version"]

    r = client.request("DELETE", f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "噪声测试"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == pid and body["mine"] is True
    assert body["tests"] == [["基准测试集", "/data/test", ""]]
    assert body["version"] == version_before + 1
    # 其余字段沿用上一版
    assert body["info"] == project["info"]
    assert body["metric_names"] == project["metric_names"]
    assert body["base_metrics"] == project["base_metrics"]
    assert body["dataset"] == project["dataset"]
    assert body["brief"] == project["brief"]

    with app.state.session_factory() as db:
        versions = db.scalars(
            select(ProjectConfigVersion)
            .where(ProjectConfigVersion.project_id == pid)
            .order_by(ProjectConfigVersion.version)
        ).all()
        assert versions[-1].version == version_before + 1
        assert [t[0] for t in versions[-1].tests] == ["基准测试集"]
        # 历史版本是只读快照：仍保留被删掉的测试集
        old = next(v for v in versions if v.version == version_before)
        assert [t[0] for t in old.tests] == ["基准测试集", "噪声测试"]
        log = db.scalar(select(AuditLog).where(AuditLog.action == "project.test_delete").order_by(AuditLog.id.desc()))
        assert log is not None
        assert log.detail["project_id"] == pid
        assert log.detail["name"] == "噪声测试"


def test_delete_test_by_name_and_optional_path(client, h_admin1):
    project = create_project(client, h_admin1, name="按路径删除项目")
    pid = project["id"]
    r = client.post(
        f"/api/v1/projects/{pid}/tests", headers=h_admin1,
        json={"name": "噪声测试", "path": "/data/test_noise"},
    )
    assert r.status_code == 200, r.text

    # 名称对上、路径不匹配 -> 视为不存在
    r = client.request(
        "DELETE", f"/api/v1/projects/{pid}/tests", headers=h_admin1,
        json={"name": "噪声测试", "path": "/data/other"},
    )
    assert r.status_code == 404 and "测试集不存在" in r.json()["detail"]

    # 名称 + 路径精确匹配（路径末尾斜杠被忽略）
    r = client.request(
        "DELETE", f"/api/v1/projects/{pid}/tests", headers=h_admin1,
        json={"name": "噪声测试", "path": "/data/test_noise/"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["tests"] == [["基准测试集", "/data/test", ""]]


def test_delete_test_referenced_by_goal_returns_409(client, h_admin1, app):
    project = create_project(client, h_admin1, name="引用测试集项目")
    pid = project["id"]
    r = client.post(
        f"/api/v1/projects/{pid}/tests", headers=h_admin1,
        json={"name": "噪声测试", "path": "/data/test_noise"},
    )
    assert r.status_code == 200, r.text
    goal = create_goal(client, h_admin1, pid, name="引用目标", tests=[["噪声测试", "/data/test_noise"]])
    assert [t[0] for t in goal["tests"]] == ["噪声测试"]

    before = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    r = client.request("DELETE", f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "噪声测试"})
    assert r.status_code == 409, r.text
    assert "该测试集已被目标引用，不能删除" in r.json()["detail"]
    # 拒绝时不产生新版本
    after = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert after["version"] == before["version"] and after["tests"] == before["tests"]

    # 已归档的目标仍持有快照引用，同样阻止删除
    with app.state.session_factory() as db:
        row = db.get(Goal, goal["id"])
        row.archived_at = utcnow()
        db.commit()
    r = client.request("DELETE", f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "噪声测试"})
    assert r.status_code == 409, r.text

    # 未被引用的测试集仍可删除
    r = client.request("DELETE", f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "基准测试集"})
    assert r.status_code == 200, r.text
    assert [t[0] for t in r.json()["tests"]] == ["噪声测试"]


def test_delete_missing_test_returns_404(client, h_admin1):
    project = create_project(client, h_admin1, name="缺测试集项目")
    pid = project["id"]
    r = client.request("DELETE", f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "不存在"})
    assert r.status_code == 404 and "测试集不存在" in r.json()["detail"]
    detail = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert detail["version"] == project["version"]
    assert detail["tests"] == [["基准测试集", "/data/test", ""]]


def test_delete_test_permissions(client, h_admin1, h_member1, h_admin2):
    project = create_project(client, h_admin1, name="删除权限项目")
    pid = project["id"]
    payload = {"name": "基准测试集"}
    # 非属主的同企业成员：项目未共享时不可见 -> 404
    assert client.request("DELETE", f"/api/v1/projects/{pid}/tests", headers=h_member1, json=payload).status_code == 404
    # 其他企业用户 -> 404
    assert client.request("DELETE", f"/api/v1/projects/{pid}/tests", headers=h_admin2, json=payload).status_code == 404
    # 项目共享后成员可见但非属主 -> 403
    assert client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True}).status_code == 200
    assert client.request("DELETE", f"/api/v1/projects/{pid}/tests", headers=h_member1, json=payload).status_code == 403
    # 项目不存在 -> 404
    assert client.request("DELETE", "/api/v1/projects/999999/tests", headers=h_admin1, json=payload).status_code == 404
    # 以上拒绝均未改动项目
    detail = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert detail["tests"] == [["基准测试集", "/data/test", ""]]


def test_delete_legacy_two_element_test(client, h_admin1, app):
    project = create_project(client, h_admin1, name="旧格式删除项目")
    pid = project["id"]
    with app.state.session_factory() as db:
        row = db.get(Project, pid)
        ver = db.get(ProjectConfigVersion, row.current_version_id)
        ver.tests = [["基准测试集", "/data/test"], ["旧集", "/data/old"]]
        db.commit()

    r = client.request("DELETE", f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "旧集"})
    assert r.status_code == 200, r.text
    assert r.json()["tests"] == [["基准测试集", "/data/test"]]
