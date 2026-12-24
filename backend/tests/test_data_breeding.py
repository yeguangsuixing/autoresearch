"""数据繁衍（data breeding）功能测试：配置、启动、轮询自动登记、失败/超时/取消、隔离清理与工具。

所有远端访问都通过 FakeRemote 模拟 remote_ssh，不发起真实 SSH 连接。
"""

import copy
import json
import re
import shlex
from datetime import timedelta

import pytest
from sqlalchemy import inspect, select, text

from app.db.base import utcnow
from app.models import AuditLog, ConversationDraft, DataBreedingTask, Project, ProjectConfigVersion, User
from app.services import coordinator_tools, data_breeding, remote_ssh
from tests.conftest import DEFAULT_ROWS, create_goal, create_project

ENV_PAYLOAD = {
    "kind": "breeding",
    "name": "繁衍训练机",
    "host": "10.0.0.5",
    "port": 2222,
    "username": "trainer",
    "auth_type": "password",
    "password": "s3cret-pw",
    "remote_root": "/data/orbit",
    "reference_dir": "/data/ref-project",
    "activate_cmd": "source /opt/conda/etc/profile.d/conda.sh && conda activate train",
    "max_parallel": 2,
    "note": "内网机",
}
COMMAND = (
    "python breed.py --input {input} --output {output} --config {config} "
    "--blacklist {blacklist} --quarantine {quarantine} --work {work_dir}"
)


def _create_env(client, headers, **overrides):
    payload = dict(ENV_PAYLOAD)
    payload.update(overrides)
    r = client.post("/api/v1/training-envs", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return r.json()


def _bind_env(client, headers, pid, env_id):
    """绑定项目繁衍环境（支持单个 env id 或 id 列表，走 PUT /projects/{id}/breeding-envs）。"""
    env_ids = [env_id] if isinstance(env_id, int) else list(env_id)
    r = client.put(f"/api/v1/projects/{pid}/breeding-envs", headers=headers, json={"env_ids": env_ids})
    assert r.status_code == 200, r.text
    return r.json()


def _put_config(client, headers, pid, **overrides):
    payload = {
        "command": COMMAND,
        "command_cwd": "/opt/breed",
        "blacklist": {"entries": [" bad1 ", "bad2", ""], "paths": ["/remote/bl"]},
        "quarantine_retention_days": 7,
        "timeout_seconds": 3600,
    }
    payload.update(overrides)
    r = client.put(f"/api/v1/projects/{pid}/breeding/config", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return r.json()["config"]


def _ready_project(client, headers, *, name="繁衍项目", config=True):
    project = create_project(client, headers, name=name)
    pid = project["id"]
    env = _create_env(client, headers)
    _bind_env(client, headers, pid, env["id"])
    if config:
        _put_config(client, headers, pid)
    return project, env


def _work_dir(pid, tid, env_id):
    return f"/data/orbit/p{pid}/breed/{tid}/env-{env_id}"


class FakeRemote:
    """基于内存文件表的 remote_ssh 替身，按命令特征模拟启动 / 轮询 / kill / 清理。"""

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.calls: list[tuple[str, str]] = []
        self.status: dict[str, dict] = {}
        self.removed: list[str] = []
        self.kill_commands: list[str] = []
        self.launch_exit = 0
        self.launch_stdout = "launched\n"
        self.launch_error: Exception | None = None
        self.launch_fail_hosts: set[str] = set()
        self.write_error: Exception | None = None

    # -- helpers -------------------------------------------------------------
    @staticmethod
    def _work_dir_of(command: str) -> str:
        m = re.search(r"^d=(.+)$", command, re.M)
        if m:
            return shlex.split(m.group(1))[0]
        m = re.search(r"cd\s+(\S+)\s+&&", command)
        if m:
            return shlex.split(m.group(1))[0]
        return ""

    def ensure(self, work_dir: str) -> dict:
        return self.status.setdefault(work_dir, {"exit": None, "pid": 111, "alive": True})

    def set_status(self, work_dir: str, **updates):
        st = self.ensure(work_dir)
        st.update(updates)

    def put_file(self, path: str, content):
        data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
        self.files[path] = data

    # -- remote_ssh API ------------------------------------------------------
    def write_file(self, target, path, data):
        self.calls.append(("write_file", path))
        if self.write_error is not None:
            raise self.write_error
        if isinstance(data, str):
            data = data.encode("utf-8")
        self.files[path] = bytes(data)

    def read_file(self, target, path, *, max_bytes=256 * 1024):
        self.calls.append(("read_file", path))
        if path not in self.files:
            raise remote_ssh.RemoteError(f"远端文件不存在：{path}")
        return self.files[path][:max_bytes]

    def read_range(self, target, path, *, offset=0, max_bytes=64 * 1024):
        self.calls.append(("read_range", path))
        data = self.files.get(path, b"")
        return data[offset: offset + max_bytes]

    def run(self, target, command, *, timeout=20.0, max_output=200_000):
        self.calls.append(("run", command))
        if "launched" in command:
            if self.launch_error is not None:
                raise self.launch_error
            work_dir = self._work_dir_of(command)
            if getattr(target, "host", None) in self.launch_fail_hosts:
                return remote_ssh.RemoteResult(1, "", "host unreachable")
            self.ensure(work_dir)
            return remote_ssh.RemoteResult(self.launch_exit, self.launch_stdout, "")
        if "kill -TERM" in command:
            self.kill_commands.append(command)
            work_dir = self._work_dir_of(command)
            if work_dir:
                self.set_status(work_dir, alive=False)
            return remote_ssh.RemoteResult(0, "", "")
        if "rm -rf --" in command:
            m = re.search(r"rm -rf -- (.+?); fi", command)
            path = shlex.split(m.group(1))[0] if m else ""
            if path:
                self.removed.append(path)
                for key in [k for k in self.files if k == path or k.startswith(path + "/")]:
                    self.files.pop(key, None)
            return remote_ssh.RemoteResult(0, "", "")
        if "@@BREED" in command:
            m = re.search(r"@@BREED (\d+)", command)
            task_id = int(m.group(1)) if m else 0
            work_dir = self._work_dir_of(command)
            st = self.status.get(work_dir, {"exit": None, "pid": None, "alive": False})
            logsize = len(self.files.get(f"{work_dir}/breed.log", b""))
            out_prefix = f"{work_dir}/output/"
            out_count = sum(1 for p in self.files if p.startswith(out_prefix))
            result_flag = 1 if f"{out_prefix}result.json" in self.files else 0
            pid = st.get("pid")
            lines = [
                f"@@BREED {task_id}",
                f"exit={st.get('exit') if st.get('exit') is not None else 'missing'}",
                f"pid={pid}" if pid else "pid=missing",
                f"alive={'1' if st.get('alive') else '0'}",
                f"logsize={logsize}",
                f"outcount={out_count}",
                f"result={result_flag}",
            ]
            return remote_ssh.RemoteResult(0, "\n".join(lines) + "\n", "")
        return remote_ssh.RemoteResult(0, "", "")


@pytest.fixture
def fake(monkeypatch):
    remote = FakeRemote()
    for name in ("write_file", "read_file", "read_range", "run"):
        monkeypatch.setattr(remote_ssh, name, getattr(remote, name))
    return remote


def _poll(app):
    with app.state.session_factory() as db:
        return data_breeding.poll_tasks(db, app.state.settings)


def _task(app, tid):
    with app.state.session_factory() as db:
        task = db.get(DataBreedingTask, tid)
        assert task is not None
        return {
            "status": task.status,
            "summary": task.summary,
            "error": task.error,
            "log_tail": task.log_tail,
            "exit_code": task.exit_code,
            "is_registered": task.is_registered,
            "dataset_version": task.dataset_version,
            "registered_at": task.registered_at,
            "finished_at": task.finished_at,
            "started_at": task.started_at,
            "quarantine_pruned_at": task.quarantine_pruned_at,
            "remote_pid": task.remote_pid,
        }


def _start(client, headers, pid, **body):
    body.setdefault("source_path", "/data/train")
    r = client.post(f"/api/v1/projects/{pid}/breeding/tasks", headers=headers, json=body)
    return r


def _audit_actions(app):
    with app.state.session_factory() as db:
        return [a.action for a in db.scalars(select(AuditLog).order_by(AuditLog.id)).all()]


# ---------------------------------------------------------------- 配置
def test_config_defaults_and_read_write(client, app, h_admin1):
    project = create_project(client, h_admin1, name="配置项目")
    pid = project["id"]
    r = client.get(f"/api/v1/projects/{pid}/breeding", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["config"] == {
        "command": "",
        "command_cwd": "",
        "blacklist": {"entries": [], "paths": []},
        "quarantine_retention_days": 7,
        "timeout_seconds": 86400,
    }
    assert body["tasks"] == [] and body["can_manage"] is True
    assert body["env_bound"] is False and body["env"] is None and body["envs"] == []

    cfg = _put_config(client, h_admin1, pid)
    assert cfg["command"] == COMMAND
    assert cfg["command_cwd"] == "/opt/breed"
    assert cfg["blacklist"] == {"entries": ["bad1", "bad2"], "paths": ["/remote/bl"]}
    assert cfg["quarantine_retention_days"] == 7 and cfg["timeout_seconds"] == 3600
    r = client.get(f"/api/v1/projects/{pid}/breeding", headers=h_admin1)
    assert r.json()["config"] == cfg
    assert "project.breeding_config" in _audit_actions(app)
    # 凭据不出现在响应中
    assert "s3cret-pw" not in r.text and "password" not in json.dumps(cfg)

    # 部分更新保留未提交字段
    r = client.put(f"/api/v1/projects/{pid}/breeding/config", headers=h_admin1, json={"quarantine_retention_days": 0})
    assert r.status_code == 200
    cfg2 = r.json()["config"]
    assert cfg2["quarantine_retention_days"] == 0 and cfg2["command"] == COMMAND
    assert cfg2["blacklist"]["entries"] == ["bad1", "bad2"]


def test_config_validation(client, h_admin1):
    project = create_project(client, h_admin1, name="校验项目")
    pid = project["id"]
    url = f"/api/v1/projects/{pid}/breeding/config"
    cases = [
        {"quarantine_retention_days": 366},
        {"quarantine_retention_days": -1},
        {"timeout_seconds": 59},
        {"timeout_seconds": 604801},
        {"blacklist": {"entries": "bad"}},
        {"blacklist": {"entries": [123]}},
        {"blacklist": ["bad1"]},
        {"command": 123},
        {"command": "x" * 9000},
    ]
    for payload in cases:
        r = client.put(url, headers=h_admin1, json=payload)
        assert r.status_code == 422, (payload, r.text)
    # 保存命令允许为空（未配置）
    r = client.put(url, headers=h_admin1, json={"command": ""})
    assert r.status_code == 200 and r.json()["config"]["command"] == ""


def test_config_non_owner_and_env_privacy(client, h_admin1, h_member1):
    project, env = _ready_project(client, h_admin1, name="共享繁衍项目")
    pid = project["id"]
    client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})

    r = client.put(f"/api/v1/projects/{pid}/breeding/config", headers=h_member1, json={"command": "x"})
    assert r.status_code == 403

    r = client.get(f"/api/v1/projects/{pid}/breeding", headers=h_member1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["can_manage"] is False
    assert body["config"]["command"] == "" and body["config"]["blacklist"] == {"entries": [], "paths": []}
    assert body["env_bound"] is True
    assert body["env"] is None and body["envs"] == []
    assert "10.0.0.5" not in r.text and "trainer" not in r.text

    owner_view = client.get(f"/api/v1/projects/{pid}/breeding", headers=h_admin1).json()
    assert len(owner_view["envs"]) == 1
    owner_env = owner_view["envs"][0]
    assert owner_env["id"] == env["id"] and owner_env["name"] == "繁衍训练机"
    assert owner_env["host"] == "10.0.0.5" and owner_env["username"] == "trainer"
    assert owner_env["port"] == 2222 and owner_env["remote_root"] == "/data/orbit"
    assert owner_env["running"] == 0
    assert owner_view["env"] == owner_env
    assert owner_view["config"]["command"] == COMMAND
    owner_text = json.dumps(owner_view, ensure_ascii=False)
    assert "s3cret-pw" not in owner_text and "activate" not in json.dumps(owner_env)


# ---------------------------------------------------------------- 启动
def test_start_requires_env_and_command(client, h_admin1):
    project = create_project(client, h_admin1, name="未绑定项目")
    pid = project["id"]
    r = _start(client, h_admin1, pid)
    assert r.status_code == 409 and "繁衍环境" in r.json()["detail"] and "绑定" in r.json()["detail"]

    # 只绑定训练环境（未绑定繁衍环境）：仍不能启动数据繁衍，提示绑定繁衍环境而不是训练环境
    train_env = _create_env(client, h_admin1, name="仅训练机", kind="training")
    r = client.put(f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": train_env["id"]})
    assert r.status_code == 200, r.text
    r = _start(client, h_admin1, pid)
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert "繁衍环境" in detail and "绑定" in detail and "训练环境" not in detail

    env = _create_env(client, h_admin1)
    _bind_env(client, h_admin1, pid, env["id"])
    r = _start(client, h_admin1, pid)
    assert r.status_code == 409 and "请先在项目页配置数据繁衍命令" in r.json()["detail"]

    _put_config(client, h_admin1, pid)
    r = _start(client, h_admin1, pid, source_path="/data/test")
    assert r.status_code == 422 and "测试集" in r.json()["detail"]
    r = _start(client, h_admin1, pid, source_path="  ")
    assert r.status_code == 422
    r = _start(client, h_admin1, pid, weight=-1)
    assert r.status_code == 422
    r = _start(client, h_admin1, pid, params="bad")
    assert r.status_code == 422


def test_start_task_writes_remote_files(client, app, fake, h_admin1):
    project, env = _ready_project(client, h_admin1, name="启动项目")
    pid = project["id"]
    r = _start(client, h_admin1, pid, weight=2.5, params={"noise": "white", "seed": 7})
    assert r.status_code == 201, r.text
    task = r.json()
    tid = task["id"]
    work = _work_dir(pid, tid, env["id"])
    assert task["status"] == "running"
    assert task["name"] == "繁衍-train"
    assert task["category"] == "图形"
    assert task["weight"] == 2.5
    assert task["params"] == {"noise": "white", "seed": 7}
    assert task["source_path"] == "/data/train"
    assert task["work_dir"] == work
    assert task["output_dir"] == f"{work}/output"
    assert task["env_id"] == env["id"]
    assert task["env_name"] == "繁衍训练机"
    assert task["env_ids"] == [env["id"]] and task["env_names"] == ["繁衍训练机"]
    assert len(task["runs"]) == 1 and task["runs"][0]["env_id"] == env["id"]
    assert task["runs"][0]["work_dir"] == work and task["runs"][0]["status"] == "running"
    assert task["output_dirs"] == []
    assert task["is_registered"] is False and task["dataset_version"] is None
    assert task["started_at"] and task["finished_at"] is None
    for key in ("output_dir", "work_dir", "env_id", "env_name", "env_ids", "env_names", "runs", "output_dirs",
                "category", "weight", "params", "summary", "error", "log_tail", "exit_code", "created_at"):
        assert key in task

    # config.json
    config = json.loads(fake.files[f"{work}/config.json"].decode())
    assert config["task_id"] == tid and config["project_id"] == pid
    assert config["env_id"] == env["id"] and config["env_name"] == "繁衍训练机"
    assert config["input_dir"] == "/data/train" and config["source_path"] == "/data/train"
    assert config["output_dir"] == f"{work}/output"
    assert config["quarantine_dir"] == f"{work}/quarantine"
    assert config["blacklist"] == {"entries": ["bad1", "bad2"], "paths": ["/remote/bl"]}
    assert config["blacklist_file"] == f"{work}/blacklist.txt"
    assert config["params"] == {"noise": "white", "seed": 7}
    assert config["weight"] == 2.5 and config["task_name"] == "繁衍-train"
    assert config["quarantine_dir"] == f"{work}/quarantine"
    assert "password" not in json.dumps(config) and "s3cret-pw" not in json.dumps(config)

    # blacklist.json / blacklist.txt
    bl = json.loads(fake.files[f"{work}/blacklist.json"].decode())
    assert bl == {"entries": ["bad1", "bad2"], "paths": ["/remote/bl"]}
    assert fake.files[f"{work}/blacklist.txt"].decode() == "bad1\nbad2\n/remote/bl\n"

    # run.sh
    run_sh = fake.files[f"{work}/run.sh"].decode()
    for placeholder in ("{input}", "{output}", "{work_dir}", "{config}", "{blacklist}", "{quarantine}"):
        assert placeholder not in run_sh
    assert "source /opt/conda/etc/profile.d/conda.sh && conda activate train" in run_sh
    assert "cd /opt/breed" in run_sh
    assert "--input /data/train" in run_sh
    assert f"--output {work}/output" in run_sh
    assert f"--config {work}/config.json" in run_sh
    assert f"--blacklist {work}/blacklist.txt" in run_sh
    assert f"--quarantine {work}/quarantine" in run_sh
    assert '> "$WORKDIR/breed.log" 2>&1' in run_sh
    assert 'echo "$code" > "$WORKDIR/orbit.exit"' in run_sh
    assert "orbit.pid" in run_sh and "trap " in run_sh
    assert fake.status[work]["alive"] is True

    # manifest.json
    manifest = json.loads(fake.files[f"{work}/manifest.json"].decode())
    assert manifest["task_id"] == tid and manifest["command"] == COMMAND
    assert manifest["env_id"] == env["id"] and manifest["env_name"] == "繁衍训练机"
    assert manifest["blacklist"]["entries_count"] == 2 and manifest["blacklist"]["paths_count"] == 1
    assert manifest["input_dir"] == "/data/train" and manifest["output_dir"] == f"{work}/output"

    # 审计日志与列表
    assert "project.breeding.start" in _audit_actions(app)
    with app.state.session_factory() as db:
        log = db.scalars(
            select(AuditLog).where(AuditLog.action == "project.breeding.start").order_by(AuditLog.id.desc())
        ).first()
        assert log.detail["env_ids"] == [env["id"]] and log.detail["run_count"] == 1
    listing = client.get(f"/api/v1/projects/{pid}/breeding", headers=h_admin1).json()
    assert listing["tasks"][0]["id"] == tid and len(listing["tasks"][0]["runs"]) == 1
    got = client.get(f"/api/v1/projects/{pid}/breeding/tasks/{tid}", headers=h_admin1).json()
    assert got["id"] == tid and got["status"] == "running"


def test_start_defaults_and_name_truncation(client, fake, h_admin1):
    project, _env = _ready_project(client, h_admin1, name="默认值项目")
    pid = project["id"]
    r = _start(client, h_admin1, pid, source_path="/data/unknown-dir/", name="  长" * 100)
    assert r.status_code == 201, r.text
    task = r.json()
    assert len(task["name"]) <= 120
    assert task["category"] == "音频"  # 未匹配数据源
    assert task["weight"] == 1.0 and task["params"] == {}
    r = _start(client, h_admin1, pid, source_path="/data/unknown-dir/")
    assert r.status_code == 201 and r.json()["name"] == "繁衍-unknown-dir"


def test_render_command_quotes_values():
    rendered = data_breeding.render_command(
        "tool --in {input} --out {output} --cfg {config} --bl {blacklist} --q {quarantine} --w {work_dir}",
        {
            "input": "/data/a b; rm -rf /", "output": "/out/$(whoami)", "config": "/w/config.json",
            "blacklist": "/w/blacklist.txt", "quarantine": "/w/q", "work_dir": "/w",
        },
    )
    assert "rm -rf /" not in rendered.replace(shlex.quote("/data/a b; rm -rf /"), "")
    assert shlex.quote("/data/a b; rm -rf /") in rendered
    assert shlex.quote("/out/$(whoami)") in rendered
    assert "{input}" not in rendered


# ---------------------------------------------------------------- 轮询成功 + 自动登记
def test_poll_success_registers_dataset_and_is_idempotent(client, app, fake, h_admin1):
    project, _env = _ready_project(client, h_admin1, name="成功项目")
    pid = project["id"]
    task = _start(client, h_admin1, pid, weight=2.0, params={"mode": "addnoise"}).json()
    tid = task["id"]
    work, out = task["work_dir"], task["output_dir"]
    fake.set_status(work, exit=0, alive=False)
    fake.put_file(f"{out}/s1.wav", b"RIFF1")
    fake.put_file(f"{out}/s2.wav", b"RIFF2")
    fake.put_file(
        f"{out}/result.json",
        json.dumps({"kept": 2, "rejected": 1, "total": 3, "quarantine_dir": f"{work}/quarantine",
                    "stats": {"noise": "white", "dup": 1}}),
    )
    fake.put_file(f"{work}/breed.log", "start\nprocessed 2 kept 1 rejected\n".encode())

    _poll(app)
    row = _task(app, tid)
    assert row["status"] == "succeeded", row
    assert row["exit_code"] == 0 and row["finished_at"] is not None
    assert row["summary"]["kept"] == 2 and row["summary"]["rejected"] == 1
    assert row["summary"]["total"] == 3
    assert row["summary"]["stats"] == {"noise": "white", "dup": 1}
    assert row["summary"]["quarantine_dir"] == f"{work}/quarantine"
    assert "kept 1" in row["log_tail"]
    assert row["is_registered"] is True and row["dataset_version"] == 2 and row["registered_at"] is not None

    # 项目数据版本 D2，追加了正确格式的数据行
    dto = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert dto["dataset_version"] == 2
    rows = dto["dataset"]["rows"]
    assert len(rows) == 3
    new_row = rows[-1]
    assert new_row[0] == "繁衍-train" and new_row[1] == "图形"
    assert new_row[2] == out and new_row[3] == 2.0 and new_row[4] == 1
    assert "繁衍生成" in new_row[5] and f"#{tid}" in new_row[5] and "/data/train" in new_row[5]

    # manifest 回写包含结果与统计
    manifest = json.loads(fake.files[f"{work}/manifest.json"].decode())
    assert manifest["status"] == "succeeded" and manifest["result"]["kept"] == 2
    assert manifest["is_registered"] is True and manifest["dataset_version"] == 2

    actions = _audit_actions(app)
    assert "project.breeding.register" in actions

    # 重复轮询不重复追加（任务已成功不再扫描）
    _poll(app)
    with app.state.session_factory() as db:
        p = db.get(Project, pid)
        ver = db.get(ProjectConfigVersion, p.current_version_id)
        assert len(ver.dataset["rows"]) == 3
        # 直接重复登记也幂等
        t = db.get(DataBreedingTask, tid)
        assert data_breeding._register_output(db, t, p) == "existing"
        db.commit()
        ver2 = db.get(ProjectConfigVersion, p.current_version_id)
        assert len(ver2.dataset["rows"]) == 3 and ver2.id == ver.id

    # 同名任务登记时自动加后缀
    task2 = _start(client, h_admin1, pid, name="繁衍-train", source_path="/data/aug").json()
    t2id = task2["id"]
    fake.set_status(task2["work_dir"], exit=0, alive=False)
    fake.put_file(f"{task2['output_dir']}/x.wav", b"x")
    _poll(app)
    assert _task(app, t2id)["dataset_version"] == 3
    rows2 = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()["dataset"]["rows"]
    assert rows2[-1][0] == f"繁衍-train #{t2id}"
    assert rows2[-1][1] == "合成"  # 匹配 /data/aug 的类别


def test_poll_success_without_result_json_uses_file_count(client, app, fake, h_admin1):
    project, _env = _ready_project(client, h_admin1, name="无结果文件项目")
    pid = project["id"]
    task = _start(client, h_admin1, pid).json()
    work, out = task["work_dir"], task["output_dir"]
    fake.set_status(work, exit=0, alive=False)
    fake.put_file(f"{out}/a.wav", b"1")
    fake.put_file(f"{out}/b.wav", b"2")
    _poll(app)
    row = _task(app, task["id"])
    assert row["status"] == "succeeded"
    assert row["summary"]["kept"] == 2 and row["summary"]["rejected"] == 0
    assert row["summary"]["total"] == 2 and row["summary"]["stats"] == {}
    assert row["is_registered"] is True


# ---------------------------------------------------------------- 失败
def test_poll_failure_nonzero_and_empty_output(client, app, fake, h_admin1):
    project, _env = _ready_project(client, h_admin1, name="失败项目")
    pid = project["id"]
    task = _start(client, h_admin1, pid).json()
    tid, work = task["id"], task["work_dir"]
    fake.set_status(work, exit=2, alive=False)
    fake.put_file(f"{work}/breed.log", b"line one\nfatal boom\n")
    _poll(app)
    row = _task(app, tid)
    assert row["status"] == "failed" and row["exit_code"] == 2
    assert "退出码 2" in row["error"] and "fatal boom" in row["error"]
    assert row["finished_at"] is not None and row["is_registered"] is False
    assert "fatal boom" in row["log_tail"]
    dto = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert dto["dataset_version"] == 1 and len(dto["dataset"]["rows"]) == 2

    # 退出码 0 但输出目录为空
    task2 = _start(client, h_admin1, pid).json()
    fake.set_status(task2["work_dir"], exit=0, alive=False)
    _poll(app)
    row2 = _task(app, task2["id"])
    assert row2["status"] == "failed" and "输出目录为空" in row2["error"]
    assert client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()["dataset_version"] == 1


def test_poll_failure_process_vanished(client, app, fake, h_admin1):
    project, _env = _ready_project(client, h_admin1, name="消失项目")
    pid = project["id"]
    task = _start(client, h_admin1, pid).json()
    tid, work = task["id"], task["work_dir"]
    fake.set_status(work, exit=None, alive=False)
    fake.put_file(f"{work}/breed.log", b"last line before crash\n")
    with app.state.session_factory() as db:
        t = db.get(DataBreedingTask, tid)
        t.started_at = utcnow() - timedelta(seconds=120)
        db.commit()
    _poll(app)
    row = _task(app, tid)
    assert row["status"] == "failed" and "orbit.exit" in row["error"]
    assert "last line before crash" in row["error"]
    assert row["exit_code"] is None
    assert client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()["dataset_version"] == 1


def test_poll_timeout_kills_process(client, app, fake, h_admin1):
    project, _env = _ready_project(client, h_admin1, name="超时项目")
    pid = project["id"]
    _put_config(client, h_admin1, pid, timeout_seconds=60)
    task = _start(client, h_admin1, pid).json()
    tid, work = task["id"], task["work_dir"]
    fake.set_status(work, exit=None, alive=True, pid=4321)
    with app.state.session_factory() as db:
        t = db.get(DataBreedingTask, tid)
        t.started_at = utcnow() - timedelta(seconds=120)
        db.commit()
    _poll(app)
    row = _task(app, tid)
    assert row["status"] == "failed" and row["error"] == "繁衍任务超时"
    assert row["finished_at"] is not None
    assert any("orbit.timeout" in c for c in fake.kill_commands)
    assert client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()["dataset_version"] == 1


def test_poll_keeps_running_when_alive_and_updates_pid(client, app, fake, h_admin1):
    project, _env = _ready_project(client, h_admin1, name="运行中项目")
    pid = project["id"]
    task = _start(client, h_admin1, pid).json()
    tid, work = task["id"], task["work_dir"]
    fake.set_status(work, exit=None, alive=True, pid=9876)
    _poll(app)
    row = _task(app, tid)
    assert row["status"] == "running" and row["remote_pid"] == 9876


def test_launch_failure_marks_failed(client, app, fake, h_admin1):
    project, _env = _ready_project(client, h_admin1, name="启动失败项目")
    pid = project["id"]
    fake.launch_exit = 1
    fake.launch_stdout = ""
    r = _start(client, h_admin1, pid)
    assert r.status_code == 201
    task = r.json()
    assert task["status"] == "failed" and "启动远端繁衍任务失败" in task["error"]
    assert _task(app, task["id"])["finished_at"] is not None

    fake.launch_exit = 0
    fake.launch_stdout = "launched\n"
    fake.write_error = remote_ssh.RemoteError("disk full")
    r2 = _start(client, h_admin1, pid)
    assert r2.status_code == 201
    assert r2.json()["status"] == "failed" and "disk full" in r2.json()["error"]
    fake.write_error = None


# ---------------------------------------------------------------- 取消
def test_cancel_running_task(client, app, fake, h_admin1, h_member1):
    project, _env = _ready_project(client, h_admin1, name="取消项目")
    pid = project["id"]
    client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True})
    task = _start(client, h_admin1, pid).json()
    tid, work = task["id"], task["work_dir"]
    fake.set_status(work, exit=None, alive=True, pid=555)

    r = client.post(f"/api/v1/projects/{pid}/breeding/tasks/{tid}/cancel", headers=h_member1)
    assert r.status_code == 403
    r = client.post(f"/api/v1/projects/{pid}/breeding/tasks/{tid}/cancel", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "cancelled" and body["finished_at"] is not None
    assert any("orbit.cancelled" in c and "kill -TERM" in c for c in fake.kill_commands)
    assert _task(app, tid)["status"] == "cancelled"
    # 已结束再取消 -> 409
    r = client.post(f"/api/v1/projects/{pid}/breeding/tasks/{tid}/cancel", headers=h_admin1)
    assert r.status_code == 409
    # 已取消任务不会被轮询改回
    _poll(app)
    assert _task(app, tid)["status"] == "cancelled"
    # 其他项目不可访问
    other = create_project(client, h_admin1, name="别的项目")
    r = client.get(f"/api/v1/projects/{other['id']}/breeding/tasks/{tid}", headers=h_admin1)
    assert r.status_code == 404


# ---------------------------------------------------------------- 隔离清理
def _make_finished_task(app, pid, *, work_dir, quarantine_dir, finished_days_ago, env_id):
    with app.state.session_factory() as db:
        project = db.get(Project, pid)
        t = DataBreedingTask(
            firm_id=project.firm_id, project_id=pid, user_id=project.owner_id, env_id=env_id,
            name="清理任务", status="succeeded", source_path="/data/train",
            work_dir=work_dir, output_dir=f"{work_dir}/output", quarantine_dir=quarantine_dir,
            finished_at=utcnow() - timedelta(days=finished_days_ago),
        )
        db.add(t)
        db.commit()
        return t.id


def test_prune_quarantine_only_within_work_dir(client, app, fake, h_admin1):
    project, env = _ready_project(client, h_admin1, name="清理项目")
    pid = project["id"]
    work = "/data/orbit/p99/breed/1"
    qdir = f"{work}/quarantine"
    fake.put_file(f"{qdir}/bad.wav", b"bad")
    fake.put_file(f"{work}/output/keep.wav", b"keep")
    fake.put_file(f"{work}/manifest.json", b"{}")
    tid = _make_finished_task(app, pid, work_dir=work, quarantine_dir=qdir, finished_days_ago=10, env_id=env["id"])

    # 安全保护：不在 work_dir 下的 quarantine 绝不删除
    outside_work, outside_q = "/data/orbit/p99/breed/2", "/etc/quarantine"
    fake.put_file(f"{outside_q}/x", b"x")
    tid_out = _make_finished_task(
        app, pid, work_dir=outside_work, quarantine_dir=outside_q, finished_days_ago=30, env_id=env["id"],
    )

    _poll(app)
    assert _task(app, tid)["quarantine_pruned_at"] is not None
    assert _task(app, tid_out)["quarantine_pruned_at"] is None
    assert fake.removed == [qdir]
    assert f"{qdir}/bad.wav" not in fake.files
    assert f"{work}/output/keep.wav" in fake.files and f"{work}/manifest.json" in fake.files
    assert f"{outside_q}/x" in fake.files
    # 再次轮询不重复删除
    fake.removed.clear()
    _poll(app)
    assert fake.removed == []


def test_prune_quarantine_retention_zero_keeps_forever(client, app, fake, h_admin1):
    project, env = _ready_project(client, h_admin1, name="永久保留项目")
    pid = project["id"]
    _put_config(client, h_admin1, pid, quarantine_retention_days=0)
    work = "/data/orbit/p98/breed/1"
    qdir = f"{work}/quarantine"
    fake.put_file(f"{qdir}/a.wav", b"a")
    tid = _make_finished_task(app, pid, work_dir=work, quarantine_dir=qdir, finished_days_ago=100, env_id=env["id"])
    assert data_breeding.prune_quarantines  # 入口存在
    with app.state.session_factory() as db:
        assert data_breeding.prune_quarantines(db, app.state.settings) == 0
    assert _task(app, tid)["quarantine_pruned_at"] is None
    assert fake.removed == [] and f"{qdir}/a.wav" in fake.files

    # 未到期（保留 7 天，完成仅 3 天）也不清理
    _put_config(client, h_admin1, pid, quarantine_retention_days=7)
    fake.put_file(f"{qdir}/b.wav", b"b")
    with app.state.session_factory() as db:
        t = db.get(DataBreedingTask, tid)
        t.finished_at = utcnow() - timedelta(days=3)
        db.commit()
    with app.state.session_factory() as db:
        assert data_breeding.prune_quarantines(db, app.state.settings) == 0
    assert _task(app, tid)["quarantine_pruned_at"] is None


# ---------------------------------------------------------------- 调度节流与旧库迁移
def test_scheduler_poll_throttle(app, monkeypatch):
    from app.main import BREEDING_POLL_INTERVAL_SECONDS, _breeding_poll_once

    assert BREEDING_POLL_INTERVAL_SECONDS > 0
    calls = []
    monkeypatch.setattr(data_breeding, "poll_tasks", lambda db, settings=None: calls.append(1) or False)
    app.state.breeding_last_poll = 0.0
    _breeding_poll_once(app)
    _breeding_poll_once(app)
    assert len(calls) == 1
    app.state.breeding_last_poll = 0.0
    _breeding_poll_once(app)
    assert len(calls) == 2


def test_old_db_gets_breeding_config_column(tmp_path):
    from sqlalchemy import create_engine

    from app.db.session import init_schema

    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}", future=True)
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE projects (id INTEGER PRIMARY KEY, firm_id INTEGER NOT NULL, owner_id INTEGER NOT NULL, "
            "name VARCHAR(200) NOT NULL, domain INTEGER NOT NULL, share BOOLEAN, info JSON, metric_keys JSON, "
            "base_metrics JSON, current_version_id INTEGER, created_at DATETIME, updated_at DATETIME)"
        ))
    init_schema(engine)
    cols = {c["name"] for c in inspect(engine).get_columns("projects")}
    assert "breeding_config" in cols
    assert "breed_env_ids" in cols
    tables = set(inspect(engine).get_table_names())
    assert "data_breeding_tasks" in tables
    assert "data_breeding_runs" in tables
    task_cols = {c["name"] for c in inspect(engine).get_columns("data_breeding_tasks")}
    assert "env_ids" in task_cols
    assert "breed_env_ids" in {c.name for c in Project.__table__.columns}
    assert "breed_env_ids" in {c.name for c in ConversationDraft.__table__.columns}


# ---------------------------------------------------------------- 协调者工具
def _me_id(client, headers):
    return client.get("/api/v1/auth/me", headers=headers).json()["id"]


def test_coordinator_breeding_tools(client, app, fake, h_admin1, h_admin2):
    project = create_project(client, h_admin1, name="工具繁衍项目")
    pid = project["id"]
    goal = create_goal(client, h_admin1, pid)
    gid = goal["id"]

    with app.state.session_factory() as db:
        assert any(t["function"]["name"] == "list_data_breeding" for t in coordinator_tools.TOOLS)
        assert any(t["function"]["name"] == "start_data_breeding" for t in coordinator_tools.TOOLS)
        assert any(t["function"]["name"] == "cancel_data_breeding" for t in coordinator_tools.TOOLS)

        user = db.get(User, _me_id(client, h_admin1))
        other = db.get(User, _me_id(client, h_admin2))

        ok, _summary, body = coordinator_tools.execute(db, user, gid, "list_data_breeding", {})
        assert ok
        data = json.loads(body)
        assert data["configured"] is False and data["env_bound"] is False and data["tasks"] == []

        # 未绑定环境 / 未配置命令：明确报错
        ok, summary, _ = coordinator_tools.execute(
            db, user, gid, "start_data_breeding", {"source_path": "/data/train"},
        )
        assert not ok and "绑定" in summary

        env = _create_env(client, h_admin1)
        _bind_env(client, h_admin1, pid, env["id"])
        ok, summary, _ = coordinator_tools.execute(
            db, user, gid, "start_data_breeding", {"source_path": "/data/train"},
        )
        assert not ok and "请先在项目页配置数据繁衍命令" in summary

        _put_config(client, h_admin1, pid)
        ok, summary, body = coordinator_tools.execute(
            db, user, gid, "start_data_breeding",
            {"source_path": "/data/train", "name": "工具繁衍", "weight": 1.5, "params": {"k": "v"}},
            settings=app.state.settings,
        )
        assert ok and "已启动" in summary, (ok, summary)
        task = json.loads(body)
        assert task["status"] == "running" and task["name"] == "工具繁衍" and task["weight"] == 1.5
        tid = task["id"]

        ok, _summary, body = coordinator_tools.execute(db, user, gid, "list_data_breeding", {})
        assert ok
        data = json.loads(body)
        assert data["configured"] is True and data["env_bound"] is True
        assert data["envs"] == [{"id": env["id"], "name": env["name"]}]
        assert data["blacklist_entries"] == 2 and data["blacklist_paths"] == 1
        assert data["tasks"][0]["id"] == tid
        assert data["tasks"][0]["env_id"] == env["id"]

        start_fn = next(t["function"] for t in coordinator_tools.TOOLS if t["function"]["name"] == "start_data_breeding")
        assert "繁衍环境" in start_fn["description"]
        assert start_fn["parameters"]["properties"]["env_id"]["type"] == "integer"

        # 非 owner 不能使用
        ok, _summary, _ = coordinator_tools.execute(db, other, gid, "list_data_breeding", {})
        assert not ok

        ok, summary, body = coordinator_tools.execute(
            db, user, gid, "cancel_data_breeding", {"task_id": tid}, settings=app.state.settings,
        )
        assert ok and "已取消" in summary
        assert json.loads(body)["status"] == "cancelled"


# ---------------------------------------------------------------- 多繁衍环境
MULTI_ROOTS = ["/data/orbit-a", "/data/orbit-b", "/data/orbit-c"]


def _create_multi_envs(client, headers, count=3):
    envs = []
    for i in range(count):
        envs.append(_create_env(
            client, headers,
            name=f"繁衍机 {i + 1}", host=f"10.0.1.{i + 1}", username=f"breeder{i + 1}",
            remote_root=MULTI_ROOTS[i],
        ))
    return envs


def _draft_new(client, headers):
    r = client.post("/api/v1/projects/chat-drafts", headers=headers, json={"kind": "new"})
    assert r.status_code == 200, r.text
    return r.json()


def _fill_draft(client, headers, draft_id, name="繁衍草稿项目"):
    rows = copy.deepcopy(DEFAULT_ROWS)
    assert client.put(
        f"/api/v1/projects/chat-drafts/{draft_id}/rows", headers=headers, json={"rows": rows},
    ).status_code == 200
    for msg in (f"名称：{name}", "任务：CNN 图像分类", "环境：CPU", "数据：自动", "指标：准确率、F1、延迟", "约束：仅训练"):
        assert client.post(
            f"/api/v1/projects/chat-drafts/{draft_id}/messages", headers=headers, json={"text": msg},
        ).status_code == 200
    r = client.post(
        f"/api/v1/projects/chat-drafts/{draft_id}/tests", headers=headers,
        json={"name": "验收集", "path": "/data/test_accept"},
    )
    assert r.status_code == 200, r.text


def test_multiple_breeding_envs_auto_balance(client, app, fake, h_admin1):
    project = create_project(client, h_admin1, name="多环境繁衍项目")
    pid = project["id"]
    envs = _create_multi_envs(client, h_admin1)
    ids = [e["id"] for e in envs]
    r = client.put(f"/api/v1/projects/{pid}/breeding-envs", headers=h_admin1, json={"env_ids": ids})
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "breed_env_ids": ids}
    _put_config(client, h_admin1, pid)

    # 连续 4 个任务：前 3 个分别落到 3 台繁衍环境，第 4 个回到第一台（并列按绑定顺序；同环境允许多任务）
    tasks = []
    for i in range(4):
        r = _start(client, h_admin1, pid, name=f"均衡-{i + 1}")
        assert r.status_code == 201, r.text
        tasks.append(r.json())
    assert [t["env_id"] for t in tasks] == [ids[0], ids[1], ids[2], ids[0]]
    assert [t["env_name"] for t in tasks] == ["繁衍机 1", "繁衍机 2", "繁衍机 3", "繁衍机 1"]
    for t, env in zip(tasks, [envs[0], envs[1], envs[2], envs[0]]):
        work = f"{env['remote_root']}/p{pid}/breed/{t['id']}/env-{env['id']}"
        assert t["work_dir"] == work and t["output_dir"] == f"{work}/output"
        assert f"{work}/config.json" in fake.files and f"{work}/run.sh" in fake.files
        assert t["env_ids"] == [env["id"]] and len(t["runs"]) == 1

    view = client.get(f"/api/v1/projects/{pid}/breeding", headers=h_admin1).json()
    assert view["env_bound"] is True
    assert [e["id"] for e in view["envs"]] == ids
    assert [e["remote_root"] for e in view["envs"]] == MULTI_ROOTS
    assert [e["running"] for e in view["envs"]] == [2, 1, 1]
    assert view["env"]["id"] == ids[0]  # 兼容旧字段 = 第一台繁衍环境
    with app.state.session_factory() as db:
        rows = db.scalars(select(DataBreedingTask).order_by(DataBreedingTask.id)).all()
        assert [t.env_id for t in rows] == [ids[0], ids[1], ids[2], ids[0]]


def test_start_with_explicit_env_id_and_invalid(client, app, fake, h_admin1, h_admin2):
    project = create_project(client, h_admin1, name="指定繁衍环境项目")
    pid = project["id"]
    envs = _create_multi_envs(client, h_admin1)
    extra = _create_env(client, h_admin1, name="未绑定繁衍机", host="10.0.9.1", remote_root="/data/orbit-x")
    foreign = _create_env(client, h_admin2, name="他人繁衍机", host="10.0.9.2", remote_root="/data/orbit-y")
    _bind_env(client, h_admin1, pid, [e["id"] for e in envs])
    _put_config(client, h_admin1, pid)

    r = _start(client, h_admin1, pid, env_id=envs[2]["id"])
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["env_id"] == envs[2]["id"] and task["env_name"] == "繁衍机 3"
    assert task["env_ids"] == [envs[2]["id"]] and len(task["runs"]) == 1
    assert task["work_dir"] == f"/data/orbit-c/p{pid}/breed/{task['id']}/env-{envs[2]['id']}"
    assert f"{task['work_dir']}/config.json" in fake.files

    baseline = len(fake.files)
    for bad in (extra["id"], foreign["id"], 999999):
        r = _start(client, h_admin1, pid, env_id=bad)
        assert r.status_code == 422, r.text
        assert "繁衍环境" in r.json()["detail"]
    for bad in (True, "1", 1.5, [envs[0]["id"]]):
        r = _start(client, h_admin1, pid, env_id=bad)
        assert r.status_code == 422, (bad, r.text)
    assert len(fake.files) == baseline  # 失败请求不写任何远端文件
    with app.state.session_factory() as db:
        assert db.scalars(select(DataBreedingTask)).all().__len__() == 1


def test_project_breeding_envs_bind_api(client, app, h_admin1, h_admin2, h_member1):
    envs = _create_multi_envs(client, h_admin1)
    foreign = _create_env(client, h_admin2, name="他人繁衍机", host="10.0.9.9", remote_root="/data/foreign")
    project = create_project(client, h_admin1, name="绑定繁衍环境项目")
    pid = project["id"]

    body = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert body["breed_env_ids"] == [] and body["breed_envs"] == []

    # 去重并保持提交顺序
    r = client.put(
        f"/api/v1/projects/{pid}/breeding-envs", headers=h_admin1,
        json={"env_ids": [envs[1]["id"], envs[0]["id"], envs[1]["id"]]},
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "breed_env_ids": [envs[1]["id"], envs[0]["id"]]}
    with app.state.session_factory() as db:
        assert db.get(Project, pid).breed_env_ids == [envs[1]["id"], envs[0]["id"]]
        log = db.scalars(
            select(AuditLog).where(AuditLog.action == "project.breeding_envs").order_by(AuditLog.id.desc())
        ).first()
        assert log is not None
        assert log.detail["project_id"] == pid and log.detail["env_ids"] == [envs[1]["id"], envs[0]["id"]]

    # 属主 DTO：id 列表与摘要按绑定顺序返回
    r = client.get(f"/api/v1/projects/{pid}", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["breed_env_ids"] == [envs[1]["id"], envs[0]["id"]]
    assert [e["id"] for e in body["breed_envs"]] == [envs[1]["id"], envs[0]["id"]]
    assert body["breed_envs"][0]["name"] == "繁衍机 2"
    assert body["breed_envs"][0]["host"] == "10.0.1.2"
    assert body["breed_envs"][0]["remote_root"] == MULTI_ROOTS[1]
    assert "s3cret-pw" not in r.text and "activate" not in json.dumps(body["breed_envs"])
    # 繁衍环境独立于训练 / 测试环境
    assert body["env_id"] is None and body["test_env_id"] is None
    listed = next(p for p in client.get("/api/v1/projects", headers=h_admin1).json()["projects"] if p["id"] == pid)
    assert listed["breed_env_ids"] == [envs[1]["id"], envs[0]["id"]]
    assert [e["id"] for e in listed["breed_envs"]] == [envs[1]["id"], envs[0]["id"]]

    # 他人 / 不存在环境 -> 404，原绑定不变；类型非法 / 缺字段 -> 422
    for bad in (foreign["id"], 999999):
        r = client.put(
            f"/api/v1/projects/{pid}/breeding-envs", headers=h_admin1,
            json={"env_ids": [envs[0]["id"], bad]},
        )
        assert r.status_code == 404, r.text
    for payload in ({"env_ids": ["x"]}, {"env_ids": [True]}, {"env_ids": "1"}, {}):
        r = client.put(f"/api/v1/projects/{pid}/breeding-envs", headers=h_admin1, json=payload)
        assert r.status_code == 422, (payload, r.text)
    with app.state.session_factory() as db:
        assert db.get(Project, pid).breed_env_ids == [envs[1]["id"], envs[0]["id"]]

    # 权限：跨企业 404；共享成员 403；共享成员能看到 id 列表但看不到摘要
    assert client.put(
        f"/api/v1/projects/{pid}/breeding-envs", headers=h_admin2, json={"env_ids": []},
    ).status_code == 404
    assert client.patch(f"/api/v1/projects/{pid}/share", headers=h_admin1, json={"share": True}).status_code == 200
    assert client.put(
        f"/api/v1/projects/{pid}/breeding-envs", headers=h_member1, json={"env_ids": [envs[0]["id"]]},
    ).status_code == 403
    r = client.get(f"/api/v1/projects/{pid}", headers=h_member1)
    assert r.status_code == 200, r.text
    member = r.json()
    assert member["breed_env_ids"] == [envs[1]["id"], envs[0]["id"]]
    assert member["breed_envs"] == []
    assert "10.0.1.2" not in r.text and "breeder2" not in r.text

    # 空列表解绑全部
    r = client.put(f"/api/v1/projects/{pid}/breeding-envs", headers=h_admin1, json={"env_ids": []})
    assert r.status_code == 200 and r.json() == {"ok": True, "breed_env_ids": []}
    body = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert body["breed_env_ids"] == [] and body["breed_envs"] == []


def test_draft_breeding_envs_bind_inherit_confirm_and_delete(client, app, h_admin1, h_admin2):
    e1 = _create_env(client, h_admin1, name="繁衍一", host="10.0.3.1", remote_root="/data/orbit-1")
    e2 = _create_env(client, h_admin1, name="繁衍二", host="10.0.3.2", remote_root="/data/orbit-2")
    e3 = _create_env(client, h_admin1, name="繁衍三", host="10.0.3.3", remote_root="/data/orbit-3")
    foreign = _create_env(client, h_admin2, name="他人繁衍", host="10.0.3.9", remote_root="/data/orbit-9")

    # new 草稿默认 []
    d = _draft_new(client, h_admin1)
    assert d["breed_env_ids"] == [] and d["breed_envs"] == []

    # 草稿绑定多个繁衍环境：去重保持顺序，返回完整 DTO
    r = client.put(
        f"/api/v1/projects/chat-drafts/{d['id']}/breeding-envs", headers=h_admin1,
        json={"env_ids": [e2["id"], e1["id"], e2["id"]]},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == d["id"] and body["breed_env_ids"] == [e2["id"], e1["id"]]
    assert [x["id"] for x in body["breed_envs"]] == [e2["id"], e1["id"]]
    assert body["breed_envs"][0]["name"] == "繁衍二"
    assert body["env_id"] is None and body["env"] is None and body["test_env_id"] is None
    detail = client.get(f"/api/v1/projects/chat-drafts/{d['id']}", headers=h_admin1).json()
    assert detail["breed_env_ids"] == [e2["id"], e1["id"]]

    # 草稿绑定校验与权限
    for payload in ({"env_ids": [foreign["id"]]}, {"env_ids": [999999]}):
        assert client.put(
            f"/api/v1/projects/chat-drafts/{d['id']}/breeding-envs", headers=h_admin1, json=payload,
        ).status_code == 404
    assert client.put(
        f"/api/v1/projects/chat-drafts/{d['id']}/breeding-envs", headers=h_admin1, json={"env_ids": ["x"]},
    ).status_code == 422
    assert client.put(
        f"/api/v1/projects/chat-drafts/{d['id']}/breeding-envs", headers=h_admin2,
        json={"env_ids": [e1["id"]]},
    ).status_code == 404
    with app.state.session_factory() as db:
        assert db.get(ConversationDraft, d["id"]).breed_env_ids == [e2["id"], e1["id"]]

    # new 草稿确认：写入新项目
    _fill_draft(client, h_admin1, d["id"], name="带繁衍环境的新项目")
    r = client.post(f"/api/v1/projects/chat-drafts/{d['id']}/confirm", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    created = r.json()
    assert created["breed_env_ids"] == [e2["id"], e1["id"]]
    assert [x["id"] for x in created["breed_envs"]] == [e2["id"], e1["id"]]
    new_pid = created["id"]

    # modify 草稿创建时复制项目当前 breed_env_ids，未改动时 changed=False
    r = client.post(f"/api/v1/projects/{new_pid}/modify-drafts", headers=h_admin1)
    assert r.status_code == 200, r.text
    md = r.json()
    assert md["breed_env_ids"] == [e2["id"], e1["id"]] and md["changed"] is False
    with app.state.session_factory() as db:
        assert db.get(ConversationDraft, md["id"]).breed_env_ids == [e2["id"], e1["id"]]

    # 修改草稿繁衍环境 -> changed=True，确认后写回项目
    r = client.put(
        f"/api/v1/projects/chat-drafts/{md['id']}/breeding-envs", headers=h_admin1,
        json={"env_ids": [e3["id"], e1["id"]]},
    )
    assert r.status_code == 200 and r.json()["changed"] is True
    r = client.post(f"/api/v1/projects/chat-drafts/{md['id']}/confirm", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    assert r.json()["breed_env_ids"] == [e3["id"], e1["id"]]
    with app.state.session_factory() as db:
        assert db.get(Project, new_pid).breed_env_ids == [e3["id"], e1["id"]]

    # modify 草稿 breed_env_ids 为 None：DTO 回退项目当前绑定，确认时不覆盖项目原值
    r = client.post(f"/api/v1/projects/{new_pid}/modify-drafts", headers=h_admin1)
    md2 = r.json()
    with app.state.session_factory() as db:
        row = db.get(ConversationDraft, md2["id"])
        row.breed_env_ids = None
        row.test_changed = True  # 提供其它可确认变更
        db.commit()
    detail = client.get(f"/api/v1/projects/chat-drafts/{md2['id']}", headers=h_admin1).json()
    assert detail["breed_env_ids"] == [e3["id"], e1["id"]] and detail["changed"] is True
    r = client.post(f"/api/v1/projects/chat-drafts/{md2['id']}/confirm", headers=h_admin1, json={})
    assert r.status_code == 200, r.text
    assert r.json()["breed_env_ids"] == [e3["id"], e1["id"]]

    # 删除环境：清理项目与草稿 breed_env_ids 中的引用并保留其余顺序
    r = client.put(
        f"/api/v1/projects/{new_pid}/breeding-envs", headers=h_admin1,
        json={"env_ids": [e1["id"], e2["id"], e3["id"]]},
    )
    assert r.status_code == 200
    d2 = _draft_new(client, h_admin1)
    r = client.put(
        f"/api/v1/projects/chat-drafts/{d2['id']}/breeding-envs", headers=h_admin1,
        json={"env_ids": [e3["id"], e2["id"], e1["id"]]},
    )
    assert r.status_code == 200
    assert client.delete(f"/api/v1/training-envs/{e2['id']}", headers=h_admin1).status_code == 200
    with app.state.session_factory() as db:
        assert db.get(Project, new_pid).breed_env_ids == [e1["id"], e3["id"]]
        assert db.get(ConversationDraft, d2["id"]).breed_env_ids == [e3["id"], e1["id"]]
    body = client.get(f"/api/v1/projects/{new_pid}", headers=h_admin1).json()
    assert body["breed_env_ids"] == [e1["id"], e3["id"]]
    assert [x["id"] for x in body["breed_envs"]] == [e1["id"], e3["id"]]
    detail = client.get(f"/api/v1/projects/chat-drafts/{d2['id']}", headers=h_admin1).json()
    assert detail["breed_env_ids"] == [e3["id"], e1["id"]]

    # 项目 JSON 中混入他人 / 不存在 id：DTO 过滤，仅保留属主有效环境
    with app.state.session_factory() as db:
        db.get(Project, new_pid).breed_env_ids = [foreign["id"], e1["id"], 999999, e3["id"]]
        db.commit()
    r = client.get(f"/api/v1/projects/{new_pid}", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["breed_env_ids"] == [e1["id"], e3["id"]]
    assert [x["id"] for x in body["breed_envs"]] == [e1["id"], e3["id"]]
    assert "10.0.3.9" not in r.text and "他人繁衍" not in r.text


def test_coordinator_breeding_tools_breeding_envs(client, app, fake, h_admin1):
    project = create_project(client, h_admin1, name="工具多繁衍环境")
    pid = project["id"]
    goal = create_goal(client, h_admin1, pid)
    gid = goal["id"]

    # 仅绑定训练环境 + 已配置繁衍命令：list 显示未绑定繁衍环境，start 提示绑定繁衍环境
    train = _create_env(client, h_admin1, name="仅训练机", kind="training")
    assert client.put(
        f"/api/v1/projects/{pid}/training-env", headers=h_admin1, json={"env_id": train["id"]},
    ).status_code == 200
    _put_config(client, h_admin1, pid)
    with app.state.session_factory() as db:
        user = db.get(User, _me_id(client, h_admin1))
        ok, _summary, body = coordinator_tools.execute(db, user, gid, "list_data_breeding", {})
        assert ok
        data = json.loads(body)
        assert data["configured"] is True
        assert data["env_bound"] is False and data["envs"] == []
        ok, summary, _ = coordinator_tools.execute(
            db, user, gid, "start_data_breeding", {"source_path": "/data/train"},
            settings=app.state.settings,
        )
        assert not ok and "繁衍环境" in summary and "绑定" in summary

    envs = _create_multi_envs(client, h_admin1)
    _bind_env(client, h_admin1, pid, [e["id"] for e in envs])
    with app.state.session_factory() as db:
        user = db.get(User, _me_id(client, h_admin1))
        ok, _summary, body = coordinator_tools.execute(db, user, gid, "list_data_breeding", {})
        assert ok
        data = json.loads(body)
        assert data["env_bound"] is True
        assert data["envs"] == [{"id": e["id"], "name": e["name"]} for e in envs]

        # 指定 env_id：落到指定繁衍环境，汇总中体现繁衍环境
        ok, summary, body = coordinator_tools.execute(
            db, user, gid, "start_data_breeding",
            {"source_path": "/data/train", "name": "指定环境", "env_id": envs[2]["id"]},
            settings=app.state.settings,
        )
        assert ok, summary
        task = json.loads(body)
        assert task["env_id"] == envs[2]["id"] and task["env_name"] == "繁衍机 3"
        assert "繁衍环境" in summary and "繁衍机 3" in summary

        # 未指定 env_id：自动选择当前 running/pending 任务最少的一台（envs[2] 已有 1 个 -> 选 envs[0]）
        ok, summary, body = coordinator_tools.execute(
            db, user, gid, "start_data_breeding", {"source_path": "/data/train"},
            settings=app.state.settings,
        )
        assert ok, summary
        assert json.loads(body)["env_id"] == envs[0]["id"]

        # 指定未绑定的 env_id：失败并提示繁衍环境
        ok, summary, _ = coordinator_tools.execute(
            db, user, gid, "start_data_breeding",
            {"source_path": "/data/train", "env_id": 999999},
            settings=app.state.settings,
        )
        assert not ok and "繁衍环境" in summary


def test_shared_breeding_env_across_projects(client, app, fake, h_admin1):
    """同一繁衍环境被多个项目共用：全局活跃任务计数参与自动选择与运行数展示，解绑/删除清理范围正确。"""
    env_a = _create_env(client, h_admin1, name="共用繁衍机 A", host="10.0.5.1", remote_root="/data/orbit-a")
    env_b = _create_env(client, h_admin1, name="共用繁衍机 B", host="10.0.5.2", remote_root="/data/orbit-b")
    p1 = create_project(client, h_admin1, name="共用项目 P1")
    p2 = create_project(client, h_admin1, name="共用项目 P2")
    pid1, pid2 = p1["id"], p2["id"]
    _bind_env(client, h_admin1, pid1, [env_a["id"], env_b["id"]])
    _bind_env(client, h_admin1, pid2, [env_a["id"], env_b["id"]])
    _put_config(client, h_admin1, pid1)
    _put_config(client, h_admin1, pid2)

    # P1 启动任务：并列按绑定顺序 -> envA，并保持 running
    r = _start(client, h_admin1, pid1, name="P1 独占占用的任务")
    assert r.status_code == 201, r.text
    t1 = r.json()
    assert t1["env_id"] == env_a["id"] and t1["status"] == "running"
    assert t1["work_dir"] == f"/data/orbit-a/p{pid1}/breed/{t1['id']}/env-{env_a['id']}"
    assert t1["env_ids"] == [env_a["id"]] and len(t1["runs"]) == 1

    # P2 视角：envA.running 计入 P1 的全局活跃任务，envB.running=0；不返回/泄露 P1 任务
    r2 = client.get(f"/api/v1/projects/{pid2}/breeding", headers=h_admin1)
    assert r2.status_code == 200, r2.text
    view2 = r2.json()
    assert [e["id"] for e in view2["envs"]] == [env_a["id"], env_b["id"]]
    assert view2["envs"][0]["running"] == 1 and view2["envs"][1]["running"] == 0
    assert view2["tasks"] == []
    assert "P1 独占占用的任务" not in r2.text

    # P2 启动任务（不指定 env_id）：envA 全局活跃=1、envB=0 -> 自动选择 envB
    r = _start(client, h_admin1, pid2, name="P2 自动选 B 的任务")
    assert r.status_code == 201, r.text
    t2 = r.json()
    assert t2["env_id"] == env_b["id"] and t2["env_name"] == "共用繁衍机 B"
    assert t2["env_ids"] == [env_b["id"]] and len(t2["runs"]) == 1
    assert t2["work_dir"] == f"/data/orbit-b/p{pid2}/breed/{t2['id']}/env-{env_b['id']}"
    view2 = client.get(f"/api/v1/projects/{pid2}/breeding", headers=h_admin1).json()
    assert [e["running"] for e in view2["envs"]] == [1, 1]
    assert [t["id"] for t in view2["tasks"]] == [t2["id"]]
    assert "P1 独占占用的任务" not in json.dumps(view2, ensure_ascii=False)

    # P1 解绑 envA：不影响 P2 仍绑定 envA
    r = client.put(f"/api/v1/projects/{pid1}/breeding-envs", headers=h_admin1, json={"env_ids": [env_b["id"]]})
    assert r.status_code == 200 and r.json()["breed_env_ids"] == [env_b["id"]]
    with app.state.session_factory() as db:
        assert db.get(Project, pid1).breed_env_ids == [env_b["id"]]
        assert db.get(Project, pid2).breed_env_ids == [env_a["id"], env_b["id"]]
    p2_body = client.get(f"/api/v1/projects/{pid2}", headers=h_admin1).json()
    assert p2_body["breed_env_ids"] == [env_a["id"], env_b["id"]]

    # P1 重新引用 envA 后删除 envA：同时清理 P1、P2 的 breed_env_ids 引用并保留其它绑定顺序
    _bind_env(client, h_admin1, pid1, [env_b["id"], env_a["id"]])
    assert client.delete(f"/api/v1/training-envs/{env_a['id']}", headers=h_admin1).status_code == 200
    with app.state.session_factory() as db:
        assert db.get(Project, pid1).breed_env_ids == [env_b["id"]]
        assert db.get(Project, pid2).breed_env_ids == [env_b["id"]]
    for pid in (pid1, pid2):
        body = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
        assert body["breed_env_ids"] == [env_b["id"]]
        assert [e["id"] for e in body["breed_envs"]] == [env_b["id"]]


# ---------------------------------------------------------------- 多环境并行（多 run 模型）
def _multi_project(client, headers, *, name="多环境任务项目", count=3):
    project = create_project(client, headers, name=name)
    pid = project["id"]
    envs = _create_multi_envs(client, headers, count=count)
    _bind_env(client, headers, pid, [e["id"] for e in envs])
    _put_config(client, headers, pid)
    return project, envs


def test_start_multi_env_task_creates_independent_runs(client, app, fake, h_admin1):
    project, envs = _multi_project(client, h_admin1, name="多环境启动项目", count=3)
    pid = project["id"]
    order = [envs[2]["id"], envs[0]["id"]]  # 提交顺序与项目绑定顺序不同
    r = _start(client, h_admin1, pid, env_ids=order, name="多机任务", weight=1.2, params={"k": 1})
    assert r.status_code == 201, r.text
    task = r.json()
    tid = task["id"]
    assert task["status"] == "running"
    assert task["env_ids"] == order
    assert task["env_names"] == ["繁衍机 3", "繁衍机 1"]
    assert task["env_name"] == "繁衍机 3、繁衍机 1"
    assert task["env_id"] == order[0]
    assert len(task["runs"]) == 2
    assert [run["env_id"] for run in task["runs"]] == order
    assert [run["env_name"] for run in task["runs"]] == ["繁衍机 3", "繁衍机 1"]
    assert all(run["status"] == "running" and run["started_at"] for run in task["runs"])
    assert task["output_dirs"] == []
    env_by_id = {e["id"]: e for e in envs}
    works = []
    for run, env in zip(task["runs"], [env_by_id[i] for i in order]):
        work = f"{env['remote_root']}/p{pid}/breed/{tid}/env-{env['id']}"
        works.append(work)
        assert run["work_dir"] == work
        assert run["output_dir"] == f"{work}/output"
        assert run["quarantine_dir"] == f"{work}/quarantine"
        assert fake.status[work]["alive"] is True
        for fname in ("config.json", "blacklist.json", "blacklist.txt", "manifest.json", "run.sh"):
            assert f"{work}/{fname}" in fake.files
        cfg = json.loads(fake.files[f"{work}/config.json"].decode())
        assert cfg["env_id"] == env["id"] and cfg["env_name"] == env["name"]
        assert cfg["output_dir"] == run["output_dir"] and cfg["params"] == {"k": 1}
        assert cfg["task_id"] == tid and cfg["run_id"] == run["id"]
        script = fake.files[f"{work}/run.sh"].decode()
        assert f"--output {work}/output" in script and f"--quarantine {work}/quarantine" in script
        manifest = json.loads(fake.files[f"{work}/manifest.json"].decode())
        assert manifest["env_id"] == env["id"] and manifest["run_id"] == run["id"]
    assert len(set(works)) == 2  # 每个环境独立工作目录
    assert task["work_dir"] == works[0] and task["output_dir"] == f"{works[0]}/output"

    # GET /breeding：每台环境 running 各计 1（跨任务按 run 聚合）
    view = client.get(f"/api/v1/projects/{pid}/breeding", headers=h_admin1).json()
    assert [e["running"] for e in view["envs"]] == [1, 0, 1]
    assert view["tasks"][0]["id"] == tid and len(view["tasks"][0]["runs"]) == 2
    got = client.get(f"/api/v1/projects/{pid}/breeding/tasks/{tid}", headers=h_admin1).json()
    assert got["env_ids"] == order and len(got["runs"]) == 2
    with app.state.session_factory() as db:
        log = db.scalars(
            select(AuditLog).where(AuditLog.action == "project.breeding.start").order_by(AuditLog.id.desc())
        ).first()
        assert log.detail["env_ids"] == order and log.detail["run_count"] == 2


def test_multi_env_task_success_registers_all_outputs_once(client, app, fake, h_admin1):
    project, envs = _multi_project(client, h_admin1, name="多环境成功项目", count=3)
    pid = project["id"]
    order = [envs[0]["id"], envs[1]["id"], envs[2]["id"]]
    task = _start(client, h_admin1, pid, env_ids=order, name="多机繁衍", category="语音", weight=2.0).json()
    tid = task["id"]
    for i, run in enumerate(task["runs"]):
        work, out = run["work_dir"], run["output_dir"]
        fake.set_status(work, exit=0, alive=False)
        fake.put_file(f"{out}/s{i}.wav", f"RIFF{i}".encode())
        fake.put_file(
            f"{out}/result.json",
            json.dumps({"kept": 1, "rejected": i, "total": 1 + i, "stats": {"env": i}}),
        )
        fake.put_file(f"{work}/breed.log", f"done {i}\n".encode())
    _poll(app)

    row = _task(app, tid)
    assert row["status"] == "succeeded", row
    assert row["summary"]["kept"] == 3 and row["summary"]["rejected"] == 3 and row["summary"]["total"] == 6
    assert row["summary"]["output_files"] == 6  # 每个目录 1 wav + 1 result.json = 2 个文件，共 3 台
    assert row["is_registered"] is True and row["dataset_version"] == 2

    detail = client.get(f"/api/v1/projects/{pid}/breeding/tasks/{tid}", headers=h_admin1).json()
    assert detail["status"] == "succeeded"
    assert detail["output_dirs"] == [r["output_dir"] for r in detail["runs"]]
    assert all(r["status"] == "succeeded" for r in detail["runs"])
    assert all(r["is_registered"] is True and r["dataset_version"] == 2 for r in detail["runs"])
    expected_dirs = [
        {"env_id": r["env_id"], "env_name": r["env_name"], "output_dir": r["output_dir"], "summary": r["summary"]}
        for r in detail["runs"]
    ]
    assert detail["summary"]["dirs"] == expected_dirs
    assert detail["summary"]["outputs"] == expected_dirs
    assert [x["env_id"] for x in detail["summary"]["dirs"]] == order

    # 只生成一个新的数据版本 D2，每个成功输出各追加一行
    dto = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert dto["dataset_version"] == 2
    rows = dto["dataset"]["rows"]
    assert len(rows) == 2 + 3
    new_rows = rows[-3:]
    assert [r[2] for r in new_rows] == [r["output_dir"] for r in detail["runs"]]
    assert len({r[0] for r in new_rows}) == 3  # 名称唯一
    for r, run in zip(new_rows, detail["runs"]):
        assert r[0] == f"多机繁衍 · {run['env_name']}"
        assert r[1] == "语音" and r[3] == 2.0 and r[4] == 1
        assert "繁衍生成" in r[5] and f"#{tid}" in r[5] and run["env_name"] in r[5] and "/data/train" in r[5]
    with app.state.session_factory() as db:
        versions = db.scalars(
            select(ProjectConfigVersion).where(ProjectConfigVersion.project_id == pid).order_by(ProjectConfigVersion.version)
        ).all()
        assert [v.version for v in versions] == [1, 2]
        assert len(versions[-1].dataset["rows"]) == 5
    for run in detail["runs"]:
        manifest = json.loads(fake.files[f"{run['work_dir']}/manifest.json"].decode())
        assert manifest["status"] == "succeeded" and manifest["is_registered"] is True
        assert manifest["dataset_version"] == 2

    # 重复轮询 / 重复登记幂等：不追加行、不生成新版本
    _poll(app)
    assert client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()["dataset_version"] == 2
    with app.state.session_factory() as db:
        t = db.get(DataBreedingTask, tid)
        p = db.get(Project, pid)
        assert data_breeding._register_output(db, t, p) == "existing"
        db.commit()
        ver = db.get(ProjectConfigVersion, p.current_version_id)
        assert ver.version == 2 and len(ver.dataset["rows"]) == 5


def test_multi_env_partial_and_all_failed(client, app, fake, h_admin1):
    project, envs = _multi_project(client, h_admin1, name="多环境部分失败项目", count=2)
    pid = project["id"]
    order = [e["id"] for e in envs]
    task = _start(client, h_admin1, pid, env_ids=order, name="部分任务").json()
    tid = task["id"]
    ok_run, bad_run = task["runs"]
    fake.set_status(ok_run["work_dir"], exit=0, alive=False)
    fake.put_file(f"{ok_run['output_dir']}/ok.wav", b"ok")
    fake.set_status(bad_run["work_dir"], exit=3, alive=False)
    fake.put_file(f"{bad_run['work_dir']}/breed.log", b"boom failure\n")
    _poll(app)

    detail = client.get(f"/api/v1/projects/{pid}/breeding/tasks/{tid}", headers=h_admin1).json()
    assert detail["status"] == "partial" and detail["finished_at"] is not None
    assert detail["is_registered"] is True and detail["dataset_version"] == 2
    ok_dto, bad_dto = detail["runs"]
    assert ok_dto["status"] == "succeeded" and ok_dto["is_registered"] is True and ok_dto["dataset_version"] == 2
    assert bad_dto["status"] == "failed" and bad_dto["is_registered"] is False and bad_dto["dataset_version"] is None
    assert bad_dto["exit_code"] == 3
    assert "退出码 3" in bad_dto["error"] and "boom failure" in bad_dto["error"]
    assert "boom failure" in bad_dto["log_tail"]
    assert "繁衍机 2" in detail["error"] and "退出码 3" in detail["error"]
    assert detail["output_dirs"] == [ok_run["output_dir"]]
    dto = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert dto["dataset_version"] == 2 and len(dto["dataset"]["rows"]) == 3
    assert dto["dataset"]["rows"][-1][2] == ok_run["output_dir"]
    assert bad_run["output_dir"] not in json.dumps(dto["dataset"]["rows"])

    # 全部失败 -> failed，不生成新 D 版本
    task2 = _start(client, h_admin1, pid, env_ids=order, name="全败任务").json()
    tid2 = task2["id"]
    for run in task2["runs"]:
        fake.set_status(run["work_dir"], exit=1, alive=False)
        fake.put_file(f"{run['work_dir']}/breed.log", b"all fail\n")
    _poll(app)
    d2 = client.get(f"/api/v1/projects/{pid}/breeding/tasks/{tid2}", headers=h_admin1).json()
    assert d2["status"] == "failed"
    assert d2["is_registered"] is False and d2["dataset_version"] is None
    assert all(r["status"] == "failed" and not r["is_registered"] for r in d2["runs"])
    assert "繁衍机 1" in d2["error"] and "繁衍机 2" in d2["error"]
    dto2 = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert dto2["dataset_version"] == 2 and len(dto2["dataset"]["rows"]) == 3


def test_cancel_multi_env_partial_and_all_cancelled(client, app, fake, h_admin1):
    project, envs = _multi_project(client, h_admin1, name="多环境取消项目", count=2)
    pid = project["id"]
    order = [e["id"] for e in envs]

    # 先成功一台，另一台仍在跑：不提前登记；取消后 -> partial 并登记成功输出
    task = _start(client, h_admin1, pid, env_ids=order, name="取消部分").json()
    tid = task["id"]
    ok_run, run_run = task["runs"]
    fake.set_status(ok_run["work_dir"], exit=0, alive=False)
    fake.put_file(f"{ok_run['output_dir']}/x.wav", b"x")
    _poll(app)
    mid = client.get(f"/api/v1/projects/{pid}/breeding/tasks/{tid}", headers=h_admin1).json()
    assert mid["status"] == "running" and mid["is_registered"] is False
    assert client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()["dataset_version"] == 1
    fake.set_status(run_run["work_dir"], alive=True, pid=777)

    r = client.post(f"/api/v1/projects/{pid}/breeding/tasks/{tid}/cancel", headers=h_admin1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "partial"
    assert body["runs"][0]["status"] == "succeeded" and body["runs"][0]["is_registered"] is True
    assert body["runs"][1]["status"] == "cancelled" and body["runs"][1]["is_registered"] is False
    assert body["is_registered"] is True and body["dataset_version"] == 2
    assert len(fake.kill_commands) == 1
    assert "orbit.cancelled" in fake.kill_commands[0] and "kill -TERM" in fake.kill_commands[0]
    dto = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert dto["dataset_version"] == 2 and len(dto["dataset"]["rows"]) == 3
    assert dto["dataset"]["rows"][-1][2] == ok_run["output_dir"]
    assert client.post(f"/api/v1/projects/{pid}/breeding/tasks/{tid}/cancel", headers=h_admin1).status_code == 409

    # 全部 running 取消 -> cancelled，不登记
    task2 = _start(client, h_admin1, pid, env_ids=order, name="全取消").json()
    tid2 = task2["id"]
    for run in task2["runs"]:
        fake.set_status(run["work_dir"], alive=True, pid=888)
    before_kills = len(fake.kill_commands)
    r2 = client.post(f"/api/v1/projects/{pid}/breeding/tasks/{tid2}/cancel", headers=h_admin1)
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    assert b2["status"] == "cancelled"
    assert all(run["status"] == "cancelled" for run in b2["runs"])
    assert b2["is_registered"] is False and b2["dataset_version"] is None
    assert len(fake.kill_commands) - before_kills == 2
    dto2 = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert dto2["dataset_version"] == 2 and len(dto2["dataset"]["rows"]) == 3
    assert client.post(f"/api/v1/projects/{pid}/breeding/tasks/{tid2}/cancel", headers=h_admin1).status_code == 409


def test_start_env_ids_validation_and_precedence(client, app, fake, h_admin1, h_admin2):
    project = create_project(client, h_admin1, name="多环境校验项目")
    pid = project["id"]
    envs = _create_multi_envs(client, h_admin1)
    extra = _create_env(client, h_admin1, name="未绑定繁衍机", host="10.0.9.1", remote_root="/data/orbit-x")
    foreign = _create_env(client, h_admin2, name="他人繁衍机", host="10.0.9.2", remote_root="/data/orbit-y")
    _bind_env(client, h_admin1, pid, [e["id"] for e in envs])
    _put_config(client, h_admin1, pid)
    baseline_files = len(fake.files)

    bad_payloads = [
        [], True, 1, "1", {"a": 1}, [True], ["1"], [1.5], [0], [-1],
        [envs[0]["id"], extra["id"]], [envs[0]["id"], foreign["id"]], [envs[0]["id"], 999999],
    ]
    for bad in bad_payloads:
        r = _start(client, h_admin1, pid, env_ids=bad)
        assert r.status_code == 422, (bad, r.text)
    r = _start(client, h_admin1, pid, env_ids=[])
    assert "请至少选择一个繁衍环境" in r.json()["detail"]
    assert len(fake.files) == baseline_files  # 失败请求不写远端文件
    with app.state.session_factory() as db:
        assert db.scalars(select(DataBreedingTask)).all() == []

    # env_id 与 env_ids 同时传：以 env_ids 为准；去重保持提交顺序
    r = _start(
        client, h_admin1, pid, env_id=envs[0]["id"],
        env_ids=[envs[1]["id"], envs[1]["id"], envs[2]["id"]],
    )
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["env_ids"] == [envs[1]["id"], envs[2]["id"]]
    assert [run["env_id"] for run in task["runs"]] == [envs[1]["id"], envs[2]["id"]]
    assert task["env_id"] == envs[1]["id"]  # 兼容字段 = 第一条 run

    # env_ids 为 null / 不传时仍按全局活跃 run 最少自动选一台
    # 当前 active 计数：e1=1, e2=1, e0=0 -> 自动选 e0
    r = _start(client, h_admin1, pid, name="自动选一", env_ids=None)
    assert r.status_code == 201, r.text
    assert r.json()["env_ids"] == [envs[0]["id"]]
    # 此时三台各 1 -> 并列按绑定顺序选 e0
    r = _start(client, h_admin1, pid, name="自动选二")
    assert r.status_code == 201, r.text
    assert r.json()["env_ids"] == [envs[0]["id"]]
    view = client.get(f"/api/v1/projects/{pid}/breeding", headers=h_admin1).json()
    assert [e["running"] for e in view["envs"]] == [2, 1, 1]


def test_prune_quarantine_per_run_multi_env(client, app, fake, h_admin1):
    project, envs = _multi_project(client, h_admin1, name="多环境清理项目", count=3)
    pid = project["id"]
    _put_config(client, h_admin1, pid, quarantine_retention_days=0)
    task = _start(client, h_admin1, pid, env_ids=[e["id"] for e in envs], name="多机清理").json()
    tid = task["id"]
    for i, run in enumerate(task["runs"]):
        fake.put_file(f"{run['quarantine_dir']}/bad{i}.wav", b"bad")
        fake.put_file(f"{run['output_dir']}/keep{i}.wav", b"keep")
    outside = "/etc/quarantine"
    fake.put_file(f"{outside}/x", b"x")
    with app.state.session_factory() as db:
        t = db.get(DataBreedingTask, tid)
        old = utcnow() - timedelta(days=10)
        t.status = "succeeded"
        t.finished_at = old
        for i, r in enumerate(t.runs):
            r.status = "succeeded"
            r.finished_at = old
            if i == 2:
                r.quarantine_dir = outside
        db.commit()

    # 0 天永久保留
    with app.state.session_factory() as db:
        assert data_breeding.prune_quarantines(db, app.state.settings) == 0
    assert fake.removed == [] and f"{outside}/x" in fake.files

    # 7 天到期：按 run 清理，仅删除 work_dir 下的 quarantine；越界路径不删
    _put_config(client, h_admin1, pid, quarantine_retention_days=7)
    with app.state.session_factory() as db:
        assert data_breeding.prune_quarantines(db, app.state.settings) == 2
    assert sorted(fake.removed) == sorted([task["runs"][0]["quarantine_dir"], task["runs"][1]["quarantine_dir"]])
    for i, run in enumerate(task["runs"]):
        assert f"{run['output_dir']}/keep{i}.wav" in fake.files
        if i < 2:
            assert f"{run['quarantine_dir']}/bad{i}.wav" not in fake.files
    assert f"{outside}/x" in fake.files
    with app.state.session_factory() as db:
        t = db.get(DataBreedingTask, tid)
        assert t.runs[0].quarantine_pruned_at is not None and t.runs[1].quarantine_pruned_at is not None
        assert t.runs[2].quarantine_pruned_at is None
        assert t.quarantine_pruned_at is not None
    # 再次清理不重复删除
    fake.removed.clear()
    with app.state.session_factory() as db:
        assert data_breeding.prune_quarantines(db, app.state.settings) == 0
    assert fake.removed == []


def test_coordinator_breeding_tools_multi_env_ids(client, app, fake, h_admin1):
    project = create_project(client, h_admin1, name="工具多机繁衍项目")
    pid = project["id"]
    goal = create_goal(client, h_admin1, pid)
    gid = goal["id"]
    envs = _create_multi_envs(client, h_admin1)
    _bind_env(client, h_admin1, pid, [e["id"] for e in envs])
    _put_config(client, h_admin1, pid)

    with app.state.session_factory() as db:
        user = db.get(User, _me_id(client, h_admin1))
        start_fn = next(
            t["function"] for t in coordinator_tools.TOOLS if t["function"]["name"] == "start_data_breeding"
        )
        props = start_fn["parameters"]["properties"]
        assert props["env_id"]["type"] == "integer"
        assert props["env_ids"]["type"] == "array" and props["env_ids"]["items"]["type"] == "integer"
        assert "多个" in start_fn["description"] and "自动登记" in start_fn["description"]

        order = [envs[2]["id"], envs[0]["id"]]
        ok, summary, body = coordinator_tools.execute(
            db, user, gid, "start_data_breeding",
            {"source_path": "/data/train", "name": "工具多机", "env_ids": order},
            settings=app.state.settings,
        )
        assert ok, summary
        assert "2 台繁衍环境" in summary and "2 个输出目录" in summary
        task = json.loads(body)
        assert task["env_ids"] == order and [r["env_id"] for r in task["runs"]] == order

        ok, _summary, body = coordinator_tools.execute(db, user, gid, "list_data_breeding", {})
        assert ok
        data = json.loads(body)
        item = data["tasks"][0]
        assert item["id"] == task["id"]
        assert item["env_ids"] == order and item["env_names"] == ["繁衍机 3", "繁衍机 1"]
        assert len(item["runs"]) == 2 and [r["env_id"] for r in item["runs"]] == order
        assert item["output_dirs"] == []
        assert "dataset_version" in item and "summary" in item


def test_multi_env_partial_launch_failure_continues_others(client, app, fake, h_admin1):
    project, envs = _multi_project(client, h_admin1, name="部分启动失败项目", count=2)
    pid = project["id"]
    order = [envs[0]["id"], envs[1]["id"]]
    fake.launch_fail_hosts.add(envs[0]["host"])
    r = _start(client, h_admin1, pid, env_ids=order, name="部分启动")
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["status"] == "running"  # 一台启动失败，其余仍继续启动
    assert task["runs"][0]["status"] == "failed"
    assert "启动远端繁衍任务失败" in task["runs"][0]["error"]
    assert task["runs"][1]["status"] == "running"
    assert task["env_ids"] == order
    assert "繁衍机 1" in task["error"] and "启动" in task["error"]
    assert task["is_registered"] is False
    ok = task["runs"][1]
    fake.set_status(ok["work_dir"], exit=0, alive=False)
    fake.put_file(f"{ok['output_dir']}/good.wav", b"g")
    _poll(app)
    detail = client.get(f"/api/v1/projects/{pid}/breeding/tasks/{task['id']}", headers=h_admin1).json()
    assert detail["status"] == "partial"
    assert detail["runs"][0]["status"] == "failed" and detail["runs"][0]["is_registered"] is False
    assert detail["runs"][1]["status"] == "succeeded" and detail["runs"][1]["is_registered"] is True
    assert detail["output_dirs"] == [ok["output_dir"]]
    dto = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()
    assert dto["dataset_version"] == 2 and len(dto["dataset"]["rows"]) == 3
    assert dto["dataset"]["rows"][-1][2] == ok["output_dir"]


def test_legacy_task_without_runs_dto_and_poll(client, app, fake, h_admin1):
    project, env = _ready_project(client, h_admin1, name="旧任务兼容项目")
    pid = project["id"]
    work = f"/data/orbit/p{pid}/breed/99"
    out = f"{work}/output"
    with app.state.session_factory() as db:
        p = db.get(Project, pid)
        now = utcnow()
        t = DataBreedingTask(
            firm_id=p.firm_id, project_id=pid, user_id=p.owner_id, env_id=env["id"],
            name="旧任务", status="running", source_path="/data/train",
            category="图形", weight=1.0, params={},
            work_dir=work, output_dir=out, quarantine_dir=f"{work}/quarantine",
            created_at=now, started_at=now, error="", log_tail="",
        )
        db.add(t)
        db.commit()
        tid = t.id

    # DTO 合成 run（不写库）
    got = client.get(f"/api/v1/projects/{pid}/breeding/tasks/{tid}", headers=h_admin1).json()
    assert got["status"] == "running" and got["env_ids"] == [env["id"]]
    assert got["env_names"] == ["繁衍训练机"] and len(got["runs"]) == 1
    r0 = got["runs"][0]
    assert r0["id"] == 0 and r0["env_id"] == env["id"] and r0["work_dir"] == work and r0["output_dir"] == out
    view = client.get(f"/api/v1/projects/{pid}/breeding", headers=h_admin1).json()
    assert len(view["tasks"][0]["runs"]) == 1
    with app.state.session_factory() as db:
        assert db.get(DataBreedingTask, tid).runs == []

    # 轮询补建 run 并按旧工作目录完成自动登记
    fake.set_status(work, exit=0, alive=False)
    fake.put_file(f"{out}/legacy.wav", b"L")
    fake.put_file(f"{out}/result.json", json.dumps({"kept": 1, "total": 1}))
    _poll(app)
    row = _task(app, tid)
    assert row["status"] == "succeeded" and row["is_registered"] is True and row["dataset_version"] == 2
    got2 = client.get(f"/api/v1/projects/{pid}/breeding/tasks/{tid}", headers=h_admin1).json()
    assert len(got2["runs"]) == 1 and got2["runs"][0]["id"] > 0 and got2["runs"][0]["status"] == "succeeded"
    rows = client.get(f"/api/v1/projects/{pid}", headers=h_admin1).json()["dataset"]["rows"]
    assert len(rows) == 3 and rows[-1][0] == "旧任务" and rows[-1][2] == out
