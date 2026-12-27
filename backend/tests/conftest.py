# ruff: noqa: E402 —— 环境变量必须在导入 app.main 之前设置
import copy
import os
import tempfile
import time

# app.main 在导入时会用默认配置执行一次 create_app()（初始化数据库并写入演示数据）。
# 必须在导入 app.main 之前把默认环境重定向到临时目录，否则测试进程（包括 pytest-xdist 的各 worker）
# 会打开 backend/orbit.db 或在当前目录生成 orbit.db / workspaces。测试用到的应用实例均由下面的
# settings fixture 显式传入配置，不依赖这些环境变量。
_IMPORT_TMP = tempfile.mkdtemp(prefix="orbit-test-import-")
os.environ["ORBIT_DATABASE_URL"] = "sqlite:///" + os.path.join(_IMPORT_TMP, "import.db").replace("\\", "/")
os.environ["ORBIT_SEED_DEMO"] = "false"
os.environ["ORBIT_SIM_AUTOSTART"] = "false"
os.environ["ORBIT_LLM_AGENTS_ENABLED"] = "false"
os.environ["ORBIT_WORKSPACE_DIR"] = os.path.join(_IMPORT_TMP, "workspaces")
os.environ["ORBIT_FRONTEND_DIST"] = os.path.join(_IMPORT_TMP, "no-dist")
# 测试里若意外走到真实 SSH：用极短超时快速失败（部分后台路径读全局 settings，而不是 app 传入的 settings）
os.environ["ORBIT_SSH_CONNECT_TIMEOUT_SECONDS"] = "0.2"
os.environ["ORBIT_SSH_BANNER_TIMEOUT_SECONDS"] = "0.2"
os.environ["ORBIT_SSH_AUTH_TIMEOUT_SECONDS"] = "0.2"
os.environ["ORBIT_SSH_COMMAND_TIMEOUT_SECONDS"] = "1.0"
os.environ["ORBIT_SSH_POLL_INTERVAL_SECONDS"] = "0.05"
os.environ["ORBIT_REMOTE_LAUNCH_TIMEOUT_SECONDS"] = "5"

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import hash_password
from app.main import create_app
from app.models import Firm, StorageAccount, User

PW = "orbit123"
DEFAULT_ROWS = [
    ["主训练集", "图形", "/data/train", 3, 0, ""],
    ["增强集", "合成", "/data/aug", 1, 1, "固定种子扩增"],
]


@pytest.fixture(autouse=True)
def _reset_sim_transient_state():
    """隔离模块级派发退避/失败记录字典，避免测试间因 goal id 复用相互污染。"""
    from app.services import projects, sim

    maps = (sim._DISPATCH_BACKOFF, sim._DISPATCH_FAILURE, sim._REMOTE_DISPATCH_BACKOFF, sim._decision_wait)
    for mapping in maps:
        mapping.clear()
    with projects._confirm_jobs_lock:
        projects._confirm_jobs.clear()
    yield
    for mapping in maps:
        mapping.clear()
    with projects._confirm_jobs_lock:
        projects._confirm_jobs.clear()


@pytest.fixture(scope="session")
def pw_hash():
    return hash_password(PW)


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        sim_autostart=False,
        seed_demo=False,
        jwt_secret="test-secret-key-for-jwt-signing-0123456789",
        fernet_secret="test-fernet-secret-0123456789",
        frontend_dist=str(tmp_path / "no-dist"),
        workspace_dir=str(tmp_path / "workspaces"),
        upload_dir=str(tmp_path / "uploads"),
        # 默认关闭四处真实 Agent 角色，测试不访问外网；test_agent_llm.py 里单独打开并用 MockTransport 模拟
        llm_agents_enabled=False,
        # 后台预生成摘要会起线程并额外调用压缩模型：默认关闭，避免测试断言受后台线程干扰
        compact_precompute=False,
        # 后台存储采样会与对话事件的高频写入争抢 SQLite 写锁，且断言不依赖采样：默认关闭
        storage_sampler_enabled=False,
        # 测试里若意外走到真实 SSH，用极短超时快速失败，避免每个用例白等 8-16 秒；
        # 需要模拟远端的用例统一使用 fake_remote / fake transport，不受影响
        ssh_connect_timeout_seconds=0.2,
        ssh_banner_timeout_seconds=0.2,
        ssh_auth_timeout_seconds=0.2,
        ssh_command_timeout_seconds=1.0,
        ssh_poll_interval_seconds=0.05,
        remote_launch_timeout_seconds=5.0,
    )


@pytest.fixture
def app(settings, pw_hash):
    application = create_app(settings)
    with application.state.session_factory() as db:
        f1 = Firm(name="星河智能")
        f2 = Firm(name="云川声学")
        db.add_all([f1, f2])
        db.flush()
        db.add_all([
            User(firm_id=f1.id, name="林澈", email="admin1@test.local", password_hash=pw_hash, role="firm_admin"),
            User(firm_id=f1.id, name="宋宁", email="member1@test.local", password_hash=pw_hash, role="member"),
            User(firm_id=f2.id, name="沈言", email="admin2@test.local", password_hash=pw_hash, role="firm_admin"),
            User(firm_id=None, name="平台管理员", email="platform@test.local", password_hash=pw_hash, role="platform_admin"),
            StorageAccount(firm_id=f1.id, used_gb=872.0, auto=False, locked=False, events=[]),
            StorageAccount(firm_id=f2.id, used_gb=500.0, auto=False, locked=False, events=[]),
        ])
        db.commit()
    return application


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


def login(client, email):
    r = client.post("/api/v1/auth/login", json={"email": email, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


@pytest.fixture
def h_admin1(client):
    return login(client, "admin1@test.local")


@pytest.fixture
def h_member1(client):
    return login(client, "member1@test.local")


@pytest.fixture
def h_admin2(client):
    return login(client, "admin2@test.local")


@pytest.fixture
def h_platform(client):
    return login(client, "platform@test.local")


def template_summary(body: str) -> str:
    """构造符合滚动摘要模板（6 个编号小节）的摘要文本，供测试 mock 压缩响应使用。"""
    return (
        "1. 未解决的用户请求：无\n"
        "2. 最终目标：见摘要正文\n"
        f"3. 已完成工作：{body}\n"
        "4. 剩余任务与阻塞：无\n"
        "5. 显式约束：无\n"
        "6. 关键状态：无"
    )


def configure_agent(client, headers, *, model="orbit-demo", prompt="你是测试公共规则。", templates=None, context_tokens=32000, **options):
    payload = {
        "base_url": "https://api.example.invalid/v1",
        "model": model,
        "api_key": "demo-only",
        "system_prompt": prompt,
        "context_tokens": context_tokens,
    }
    payload.update(options)
    r = client.put("/api/v1/me/agent-config", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    if templates is not None:
        r = client.put("/api/v1/me/prompts", headers=headers, json={"templates": templates})
        assert r.status_code == 200, r.text
    return r.json()


def mark_contract_ok(project, env=None, *, test_env=None):
    """把项目标记为「训练契约已校验通过」（供真实派发相关测试使用，不放宽门禁本身）。

    env / test_env 可传 TrainingEnv、环境 id 或省略（默认取项目当前绑定）。
    """
    env_id = getattr(env, "id", env) if env is not None else project.env_id
    test_env_id = getattr(test_env, "id", test_env) if test_env is not None else None
    project.contract = {
        "ok": True,
        "checked_at": "2026-01-01 00:00:00",
        "env_id": env_id,
        "env_name": "测试训练机",
        "test_env_id": test_env_id,
        "test_env_name": "",
        "checks": [],
        "error": "",
    }


def create_project(client, headers, *, name="测试项目", task="CNN 图像分类", rows=None, tests=None, constraints="仅调整训练代码，不修改测试集", metrics=None):
    r = client.post("/api/v1/projects/chat-drafts", headers=headers, json={"kind": "new"})
    assert r.status_code == 200, r.text
    draft_id = r.json()["id"]
    if rows is None:
        rows = copy.deepcopy(DEFAULT_ROWS)
        if "语音" in task or "降噪" in task:
            for row in rows:
                if row[2] == "/data/train":
                    row[1] = "语音"
    r = client.put(f"/api/v1/projects/chat-drafts/{draft_id}/rows", headers=headers, json={"rows": rows})
    assert r.status_code == 200, r.text
    if metrics is None:
        metrics = "PESQ、STOI、RTF" if ("语音" in task or "降噪" in task) else "准确率、F1、延迟"
    messages = [
        f"名称：{name}",
        f"任务：{task}",
        "环境：CPU · Python 3.11",
        "数据：自动生成，训练/验证/测试 8:1:1",
        "指标：" + metrics,
        f"约束：{constraints}",
    ]
    for msg in messages:
        r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/messages", headers=headers, json={"text": msg})
        assert r.status_code == 200, r.text
    # 草稿默认不预置测试集；测试辅助函数在未显式传 tests 时登记一个基准测试集，保持既有用例流程
    for t in (tests if tests else [("基准测试集", "/data/test")]):
        r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/tests", headers=headers, json={"name": t[0], "path": t[1]})
        assert r.status_code == 200, r.text
    return confirm_project(client, headers, draft_id)


def wait_draft_confirm(client, headers, draft_id, *, timeout=10.0):
    """轮询草稿直到后台确认完成（status=confirmed）或失败（confirm_error 非空）。返回草稿 DTO。"""
    deadline = time.time() + timeout
    while True:
        r = client.get(f"/api/v1/projects/chat-drafts/{draft_id}", headers=headers)
        assert r.status_code == 200, r.text
        dto = r.json()
        if dto.get("status") == "confirmed" or dto.get("confirm_error"):
            return dto
        assert time.time() < deadline, f"等待草稿确认超时：{dto}"
        time.sleep(0.05)


def confirm_project(client, headers, draft_id, *, body=None, timeout=10.0):
    """提交异步确认并等待成功，返回新建/修改后的项目 DTO。"""
    r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/confirm", headers=headers, json=body or {})
    assert r.status_code == 200, r.text
    assert r.json()["status"] in ("confirming", "confirmed"), r.text
    dto = wait_draft_confirm(client, headers, draft_id, timeout=timeout)
    assert dto.get("status") == "confirmed", dto
    assert dto.get("confirming") is False and dto.get("confirm_error") == "", dto
    pid = dto.get("confirm_project_id")
    assert pid, dto
    r = client.get(f"/api/v1/projects/{pid}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def confirm_expect_error(client, headers, draft_id, *, body=None, timeout=10.0):
    """提交异步确认并等待失败，断言草稿已解锁并返回带 confirm_error 的草稿 DTO。"""
    r = client.post(f"/api/v1/projects/chat-drafts/{draft_id}/confirm", headers=headers, json=body or {})
    assert r.status_code == 200, r.text
    assert r.json()["status"] in ("confirming", "confirmed"), r.text
    dto = wait_draft_confirm(client, headers, draft_id, timeout=timeout)
    assert dto.get("status") == "draft", dto
    assert dto.get("confirming") is False and dto.get("confirm_error"), dto
    assert dto.get("confirm_project_id") is None, dto
    return dto


# 兼容旧命名
confirm_draft_api = confirm_project
confirm_draft_expect_error = confirm_expect_error


def create_goal(client, headers, project_id, *, name="提升指标", target=None, tests=None, concurrency=2, slots=None, repeats=None):
    target = target if target is not None else [96, None, None]
    tests = tests if tests is not None else [["基准测试集", "/data/test"]]
    payload = {"project_id": project_id, "name": name, "target": target, "tests": tests, "concurrency": concurrency}
    if slots is not None:
        payload["slots"] = slots
    if repeats is not None:
        payload["repeats"] = repeats
    r = client.post("/api/v1/goals", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture(scope="module")
def demo_app(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("demo") / "demo.db"
    settings = Settings(
        database_url=f"sqlite:///{db_path}",
        sim_autostart=False,
        seed_demo=True,
        jwt_secret="test-secret-key-for-jwt-signing-0123456789",
        fernet_secret="test-fernet-secret-0123456789",
        frontend_dist=str(tmp_path_factory.mktemp("nodist")),
        llm_agents_enabled=False,
    )
    application = create_app(settings)
    with TestClient(application) as c:
        tokens = {email: login(c, email) for email in ["lin@xinghe.example", "song@xinghe.example", "shen@yunchuan.example", "admin@orbit.example"]}
        yield application, c, tokens
