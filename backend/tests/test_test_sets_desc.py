"""独立测试集描述：条目格式 [name, path, description] 的读写、校验与旧 2 元格式兼容。"""

from types import SimpleNamespace

from app.models import ConversationDraft, Project, ProjectConfigVersion
from app.services import projects as proj_svc
from app.services.sim import default_tests
from app.services.test_sets import make_test
from app.services.test_sets import test_parts as parts
from tests.conftest import create_goal, create_project


def _draft(tests, rows=None):
    return SimpleNamespace(tests=tests, rows=rows or [], test_changed=False)


# ---------------------------------------------------------------- 共享小模块
def test_default_tests_has_empty_description():
    assert default_tests() == [["基准测试集", "/data/test", ""]]


def test_test_parts_and_make_test_compat():
    assert parts(["a", "/p"]) == ("a", "/p", "")
    assert parts([" a ", " /p ", " desc "]) == ("a", "/p", "desc")
    assert parts(("a", "/p", None)) == ("a", "/p", "")
    assert parts([None, None, None]) == ("", "", "")
    assert parts("bad") == ("", "", "")
    assert parts(None) == ("", "", "")
    assert make_test(" a ", " /p ", " d ") == ["a", "/p", "d"]
    assert make_test("a", "/p") == ["a", "/p", ""]
    assert make_test(None, None, None) == ["", "", ""]
    assert len(make_test("a", "/p", "x" * 400)[2]) == 300


# ---------------------------------------------------------------- Agent 更新解析
def test_apply_agent_test_updates_dict_and_list_with_description():
    d = _draft([["基准测试集", "/data/test", ""]])
    applied, rejected = proj_svc._apply_agent_test_updates(d, {"测试集": [
        {"名称": "噪声场景", "路径": "/data/test_noise", "描述": "  噪声场景，仅用于最终验收  "},
    ]})
    assert applied == ["测试集"] and rejected == []
    assert d.tests == [
        ["基准测试集", "/data/test", ""],
        ["噪声场景", "/data/test_noise", "噪声场景，仅用于最终验收"],
    ]
    assert d.test_changed is True

    # 英文键 name/path/description 与 list 三元组同样支持
    d2 = _draft([])
    applied, rejected = proj_svc._apply_agent_test_updates(d2, {"测试集": [
        {"name": "英文键", "path": "/data/en", "description": "英文描述"},
        ["列表项", "/data/list", "列表描述"],
    ]})
    assert applied == ["测试集"] and rejected == []
    assert d2.tests == [
        ["英文键", "/data/en", "英文描述"],
        ["列表项", "/data/list", "列表描述"],
    ]


def test_apply_agent_test_updates_without_description():
    d = _draft([["基准测试集", "/data/test", ""]])
    # 新增项未提供描述 -> ""
    applied, _ = proj_svc._apply_agent_test_updates(d, {"测试集": [{"名称": "新集", "路径": "/data/new"}]})
    assert applied == ["测试集"]
    assert d.tests[-1] == ["新集", "/data/new", ""]
    # 列表只有 2 项 -> 新增项描述 ""
    applied, _ = proj_svc._apply_agent_test_updates(d, {"测试集": [["新集2", "/data/new2"]]})
    assert d.tests[-1] == ["新集2", "/data/new2", ""]

    # 更新已有项（按名称）未提供描述 -> 保留原描述
    d3 = _draft([["噪声场景", "/data/test_noise", "旧描述"]])
    proj_svc._apply_agent_test_updates(d3, {"测试集": [{"名称": "噪声场景", "路径": "/data/test_noise_v2"}]})
    assert d3.tests == [["噪声场景", "/data/test_noise_v2", "旧描述"]]
    # 按路径更新且列表只有 2 项 -> 保留原描述
    proj_svc._apply_agent_test_updates(d3, {"测试集": [["改名后的噪声", "/data/test_noise_v2"]]})
    assert d3.tests == [["改名后的噪声", "/data/test_noise_v2", "旧描述"]]
    # 显式给出空描述 -> 清空
    proj_svc._apply_agent_test_updates(d3, {"测试集": [{"名称": "改名后的噪声", "路径": "/data/test_noise_v2", "描述": ""}]})
    assert d3.tests == [["改名后的噪声", "/data/test_noise_v2", ""]]
    # 更新时描述超长截断为 300
    proj_svc._apply_agent_test_updates(d3, {"测试集": [["改名后的噪声", "/data/test_noise_v2", "长" * 350]]})
    assert len(d3.tests[0][2]) == 300


def test_apply_agent_test_updates_legacy_two_element_data():
    # 旧数据 [name, path] 仍可被按名称/路径匹配更新，并升级为 3 元
    d = _draft([["基准测试集", "/data/test"], ["旧集", "/data/old"]])
    applied, rejected = proj_svc._apply_agent_test_updates(d, {"测试集": [{"名称": "旧集", "路径": "/data/old", "描述": "补描述"}]})
    assert applied == ["测试集"] and rejected == []
    assert d.tests == [["基准测试集", "/data/test"], ["旧集", "/data/old", "补描述"]]
    assert d.test_changed is True

    # 语义无变化（旧 2 元 vs 同内容 2 元输入）不标记 test_changed，但统一存为 3 元
    d2 = _draft([["旧集", "/data/old"]])
    proj_svc._apply_agent_test_updates(d2, {"测试集": [["旧集", "/data/old"]]})
    assert d2.tests == [["旧集", "/data/old", ""]]
    assert d2.test_changed is False


def test_apply_agent_test_updates_validation_unchanged():
    d = _draft([["基准测试集", "/data/test"]], rows=[["主训练集", "图形", "/data/train", 3, 0, ""]])
    _, rejected = proj_svc._apply_agent_test_updates(d, {"测试集": [{"名称": "冲突", "路径": "/data/train"}]})
    assert rejected and "与训练数据目录相同" in rejected[0]
    assert d.tests == [["基准测试集", "/data/test"]]
    _, rejected = proj_svc._apply_agent_test_updates(d, {"测试集": [{"名称": "", "路径": "/x"}]})
    assert rejected and "名称与路径不能为空" in rejected[0]
    d_multi = _draft([["基准测试集", "/data/test"], ["另一个", "/data/other"]])
    _, rejected = proj_svc._apply_agent_test_updates(d_multi, {"测试集": [{"名称": "基准测试集", "路径": "/data/other"}]})
    assert rejected and "分别已被不同测试集占用" in rejected[0]
    _, rejected = proj_svc._apply_agent_test_updates(d, {"测试集": ["bad"]})
    assert rejected and "每项需包含" in rejected[0]


# ---------------------------------------------------------------- API：草稿 / 项目
def test_draft_and_project_tests_description_api(client, h_admin1, app):
    r = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"})
    assert r.status_code == 200, r.text
    draft_id = r.json()["id"]
    assert r.json()["tests"] == [["基准测试集", "/data/test", ""]]

    r = client.post(
        f"/api/v1/projects/chat-drafts/{draft_id}/tests", headers=h_admin1,
        json={"name": "噪声场景", "path": "/data/test_noise", "description": "  噪声场景，仅用于最终验收  "},
    )
    assert r.status_code == 200, r.text
    assert r.json()["tests"][-1] == ["噪声场景", "/data/test_noise", "噪声场景，仅用于最终验收"]

    # 不传 description 时为 ""
    r = client.post(
        f"/api/v1/projects/chat-drafts/{draft_id}/tests", headers=h_admin1,
        json={"name": "无描述", "path": "/data/test_plain"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["tests"][-1] == ["无描述", "/data/test_plain", ""]

    # 描述超长截断 300
    r = client.post(
        f"/api/v1/projects/chat-drafts/{draft_id}/tests", headers=h_admin1,
        json={"name": "长描述", "path": "/data/test_long", "description": "长" * 400},
    )
    assert r.status_code == 200, r.text
    assert len(r.json()["tests"][-1][2]) == 300

    # 名称/路径冲突校验保持原样（含 3 元条目）
    r = client.post(
        f"/api/v1/projects/chat-drafts/{draft_id}/tests", headers=h_admin1,
        json={"name": "噪声场景", "path": "/data/other", "description": "x"},
    )
    assert r.status_code == 422 and "独立" in r.json()["detail"]

    with app.state.session_factory() as db:
        d = db.get(ConversationDraft, draft_id)
        assert d.tests[1] == ["噪声场景", "/data/test_noise", "噪声场景，仅用于最终验收"]
        d.status = "closed"  # 防止被其他流程使用；直接构造项目版本验证持久化格式
        db.commit()

    # 项目追加测试集带描述
    project = create_project(client, h_admin1, name="描述项目")
    pid = project["id"]
    assert project["tests"] == [["基准测试集", "/data/test", ""]]
    r = client.post(
        f"/api/v1/projects/{pid}/tests", headers=h_admin1,
        json={"name": "噪声测试", "path": "/data/test_noise", "description": " 噪声场景，仅用于最终验收 "},
    )
    assert r.status_code == 200, r.text
    assert r.json()["tests"] == [
        ["基准测试集", "/data/test", ""],
        ["噪声测试", "/data/test_noise", "噪声场景，仅用于最终验收"],
    ]
    # 不传 description -> ""
    r = client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "纯测试", "path": "/data/test_plain"})
    assert r.status_code == 200, r.text
    assert r.json()["tests"][-1] == ["纯测试", "/data/test_plain", ""]
    # 描述截断
    r = client.post(
        f"/api/v1/projects/{pid}/tests", headers=h_admin1,
        json={"name": "长描述", "path": "/data/test_long", "description": "长" * 400},
    )
    assert len(r.json()["tests"][-1][2]) == 300
    # 重复名称 / 路径（含 3 元条目）仍被拒绝
    r = client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "噪声测试", "path": "/data/other"})
    assert r.status_code == 422 and "独立" in r.json()["detail"]
    r = client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "别名", "path": "/data/test_noise"})
    assert r.status_code == 422
    # 项目详情返回 3 元条目
    detail = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert ["噪声测试", "/data/test_noise", "噪声场景，仅用于最终验收"] in detail["tests"]


def test_confirm_new_project_keeps_descriptions_and_goals_copy_full_item(client, h_admin1):
    project = create_project(client, h_admin1, name="确认描述项目")
    pid = project["id"]
    r = client.post(
        f"/api/v1/projects/{pid}/tests", headers=h_admin1,
        json={"name": "噪声测试", "path": "/data/test_noise", "description": "噪声场景，仅用于最终验收"},
    )
    assert r.status_code == 200, r.text

    # 新建草稿手动写入带描述的测试集并确认
    d = client.post("/api/v1/projects/chat-drafts", headers=h_admin1, json={"kind": "new"}).json()
    client.put(
        f"/api/v1/projects/chat-drafts/{d['id']}/rows", headers=h_admin1,
        json={"rows": [
            ["主训练集", "图形", "/data/train", 3, 0, ""],
            ["增强集", "合成", "/data/aug", 1, 1, "固定种子扩增"],
        ]},
    )
    for msg in ("名称：带描述新建", "任务：CNN 图像分类", "环境：CPU", "数据：自动", "指标：准确率、F1、延迟", "约束：仅训练"):
        client.post(f"/api/v1/projects/chat-drafts/{d['id']}/messages", headers=h_admin1, json={"text": msg})
    r = client.post(
        f"/api/v1/projects/chat-drafts/{d['id']}/tests", headers=h_admin1,
        json={"name": "验收集", "path": "/data/test_accept", "description": "仅最终验收"},
    )
    assert r.status_code == 200, r.text
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/confirm", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    created = r.json()
    assert ["基准测试集", "/data/test", ""] in created["tests"]
    assert ["验收集", "/data/test_accept", "仅最终验收"] in created["tests"]

    # 目标选择测试集（2 元 / 3 元请求均可）复制整条条目，自动带描述
    g = create_goal(
        client, h_admin1, pid, name="带描述目标",
        tests=[["噪声测试", "/data/test_noise"]],
    )
    assert g["tests"] == [["噪声测试", "/data/test_noise", "噪声场景，仅用于最终验收"]]
    g2 = create_goal(
        client, h_admin1, pid, name="带描述目标2",
        tests=[["基准测试集", "/data/test", ""], ["噪声测试", "/data/test_noise"]],
    )
    assert g2["tests"] == [
        ["基准测试集", "/data/test", ""],
        ["噪声测试", "/data/test_noise", "噪声场景，仅用于最终验收"],
    ]


def test_legacy_two_element_tests_are_still_readable(client, h_admin1, app):
    project = create_project(client, h_admin1, name="旧格式项目")
    pid = project["id"]
    # 直接把项目当前版本的 tests 写成旧 2 元格式
    with app.state.session_factory() as db:
        project_row = db.get(Project, pid)
        row = db.get(ProjectConfigVersion, project_row.current_version_id)
        row.tests = [["基准测试集", "/data/test"], ["旧集", "/data/old"]]
        db.commit()
    detail = client.get(f"/api/v1/projects/{pid}", headers=h_admin1)
    assert detail.status_code == 200, detail.text
    assert detail.json()["tests"] == [["基准测试集", "/data/test"], ["旧集", "/data/old"]]

    # 旧格式下名称/路径查重仍然有效
    r = client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "旧集", "path": "/data/other"})
    assert r.status_code == 422
    r = client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "新集", "path": "/data/old"})
    assert r.status_code == 422
    # 追加新测试集不影响旧条目
    r = client.post(f"/api/v1/projects/{pid}/tests", headers=h_admin1, json={"name": "新集", "path": "/data/new", "description": "新"})
    assert r.status_code == 200, r.text
    assert r.json()["tests"] == [["基准测试集", "/data/test"], ["旧集", "/data/old"], ["新集", "/data/new", "新"]]

    # 目标按名称匹配旧 2 元条目并复制
    g = create_goal(client, h_admin1, pid, name="旧格式目标", tests=[["旧集", "/data/old"]])
    assert g["tests"] == [["旧集", "/data/old"]]
