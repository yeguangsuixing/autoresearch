"""数据繁衍（data breeding）功能测试：配置、启动、轮询自动登记、失败/超时/取消、隔离清理与工具。

所有远端访问都通过 FakeRemote 模拟 remote_ssh，不发起真实 SSH 连接。
"""

import json
import re
import shlex
from datetime import timedelta

import pytest
from sqlalchemy import inspect, select, text

from app.db.base import utcnow
from app.models import AuditLog, DataBreedingTask, Project, ProjectConfigVersion, User
from app.services import coordinator_tools, data_breeding, remote_ssh
from tests.conftest import create_goal, create_project

ENV_PAYLOAD = {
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
    r = client.put(f"/api/v1/projects/{pid}/training-env", headers=headers, json={"env_id": env_id})
    assert r.status_code == 200, r.text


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


def _work_dir(pid, tid):
    return f"/data/orbit/p{pid}/breed/{tid}"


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
    assert body["env_bound"] is False and body["env"] is None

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
    assert body["env"] is None
    assert "10.0.0.5" not in r.text and "trainer" not in r.text

    owner_view = client.get(f"/api/v1/projects/{pid}/breeding", headers=h_admin1).json()
    assert owner_view["env"] == {
        "id": env["id"], "name": "繁衍训练机", "host": "10.0.0.5", "remote_root": "/data/orbit",
    }
    assert owner_view["config"]["command"] == COMMAND
    assert "s3cret-pw" not in json.dumps(owner_view) and "activate" not in json.dumps(owner_view["env"])


# ---------------------------------------------------------------- 启动
def test_start_requires_env_and_command(client, h_admin1):
    project = create_project(client, h_admin1, name="未绑定项目")
    pid = project["id"]
    r = _start(client, h_admin1, pid)
    assert r.status_code == 409 and "绑定" in r.json()["detail"]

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
    work = _work_dir(pid, tid)
    assert task["status"] == "running"
    assert task["name"] == "繁衍-train"
    assert task["category"] == "图形"
    assert task["weight"] == 2.5
    assert task["params"] == {"noise": "white", "seed": 7}
    assert task["source_path"] == "/data/train"
    assert task["work_dir"] == work
    assert task["output_dir"] == f"{work}/output"
    assert task["env_id"] == env["id"]
    assert task["is_registered"] is False and task["dataset_version"] is None
    assert task["started_at"] and task["finished_at"] is None
    for key in ("output_dir", "work_dir", "env_id", "category", "weight", "params", "summary",
                "error", "log_tail", "exit_code", "created_at"):
        assert key in task

    # config.json
    config = json.loads(fake.files[f"{work}/config.json"].decode())
    assert config["task_id"] == tid and config["project_id"] == pid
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
    assert manifest["blacklist"]["entries_count"] == 2 and manifest["blacklist"]["paths_count"] == 1
    assert manifest["input_dir"] == "/data/train" and manifest["output_dir"] == f"{work}/output"

    # 审计日志与列表
    assert "project.breeding.start" in _audit_actions(app)
    listing = client.get(f"/api/v1/projects/{pid}/breeding", headers=h_admin1).json()
    assert listing["tasks"][0]["id"] == tid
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
    tables = set(inspect(engine).get_table_names())
    assert "data_breeding_tasks" in tables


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
        assert data["blacklist_entries"] == 2 and data["blacklist_paths"] == 1
        assert data["tasks"][0]["id"] == tid

        # 非 owner 不能使用
        ok, _summary, _ = coordinator_tools.execute(db, other, gid, "list_data_breeding", {})
        assert not ok

        ok, summary, body = coordinator_tools.execute(
            db, user, gid, "cancel_data_breeding", {"task_id": tid}, settings=app.state.settings,
        )
        assert ok and "已取消" in summary
        assert json.loads(body)["status"] == "cancelled"
