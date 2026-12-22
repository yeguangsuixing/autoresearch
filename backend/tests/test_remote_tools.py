"""``app.services.remote_tools`` 的单元测试与 FakeSSH 端到端测试。

- 单元测试用 monkeypatch 替换 ``remote_ssh.listdir/read_file/write_file/stat/run``（内存假远端），
  不依赖本机 bash，快速稳定；
- 端到端测试用 ``tests.fake_ssh.FakeSSHServer`` 走真实 SSH/SFTP + Git Bash，本机无 bash 时自动 skip。
"""

from __future__ import annotations

import posixpath

import pytest

from app.services import remote_ssh, remote_tools
from app.services.remote_tools import RemoteScope
from tests.fake_ssh import FakeSSHServer, find_bash


@pytest.fixture(autouse=True)
def _reset_connection_cache():
    remote_ssh.close_all()
    yield
    remote_ssh.close_all()


def _target(**overrides) -> remote_ssh.RemoteTarget:
    params = {
        "host": "10.0.0.5",
        "port": 22,
        "username": "trainer",
        "auth_type": "password",
        "password": "pw",
        "cache_key": "remote-tools-test",
    }
    params.update(overrides)
    return remote_ssh.RemoteTarget(**params)


class _FakeRemote:
    """内存假远端：记录所有调用，模拟文件/目录/命令结果。"""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.dirs: set[str] = {"/data/work", "/data/ref", "/data/ref/sub"}
        self.calls: list[tuple] = []
        self.run_result = remote_ssh.RemoteResult(0, "", "")
        self.run_error: Exception | None = None

    # -- 工具方法 --
    def _seed_parent(self, path: str) -> None:
        parent = posixpath.dirname(path)
        while parent and parent not in ("/", "."):
            self.dirs.add(parent)
            parent = posixpath.dirname(parent)

    def put_file(self, path: str, data: bytes | str) -> None:
        payload = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        self.files[path] = payload
        self._seed_parent(path)

    def put_dir(self, path: str) -> None:
        self.dirs.add(path)
        parent = posixpath.dirname(path)
        while parent and parent not in ("/", "."):
            self.dirs.add(parent)
            parent = posixpath.dirname(parent)

    def kinds(self, kind: str) -> list[tuple]:
        return [c for c in self.calls if c[0] == kind]

    # -- 被 monkeypatch 的 remote_ssh 接口 --
    def listdir(self, target, path):
        self.calls.append(("listdir", path))
        if path in self.files:
            raise remote_ssh.RemoteError(f"Not a directory: {path}")
        if path not in self.dirs:
            raise remote_ssh.RemoteError(f"远端目录不存在：{path}")
        items = []
        for d in self.dirs:
            if d != path and posixpath.dirname(d) == path:
                items.append({"name": posixpath.basename(d), "is_dir": True, "size": 0})
        for f, data in self.files.items():
            if posixpath.dirname(f) == path:
                items.append({"name": posixpath.basename(f), "is_dir": False, "size": len(data)})
        return items

    def read_file(self, target, path, *, max_bytes=256 * 1024):
        self.calls.append(("read_file", path, max_bytes))
        if path not in self.files:
            raise remote_ssh.RemoteError(f"远端文件不存在：{path}")
        return self.files[path][:max_bytes]

    def write_file(self, target, path, data):
        payload = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        self.calls.append(("write_file", path, len(payload)))
        self._seed_parent(path)
        self.files[path] = payload

    def stat(self, target, path):
        self.calls.append(("stat", path))
        if path in self.dirs:
            return {"is_dir": True, "size": 0, "mtime": 1.0}
        if path in self.files:
            return {"is_dir": False, "size": len(self.files[path]), "mtime": 1.0}
        return None

    def run(self, target, command, *, timeout=20.0, max_output=200_000):
        self.calls.append(("run", command, timeout, max_output))
        if self.run_error is not None:
            raise self.run_error
        return self.run_result


@pytest.fixture
def fake_remote(monkeypatch):
    fake = _FakeRemote()
    for name in ("listdir", "read_file", "write_file", "stat", "run"):
        monkeypatch.setattr(remote_ssh, name, getattr(fake, name))
    return fake


@pytest.fixture
def scope(fake_remote):
    return RemoteScope(
        _target(),
        read_roots=["/data/ref", "/data/work"],
        write_roots=["/data/work"],
        base="/data/work",
        activate_cmd="source /opt/venv/bin/activate",
    )


# ---------------------------------------------------------------- list_files
def test_list_files_sorts_and_filters(fake_remote, scope):
    fake_remote.put_dir("/data/work/.git")
    fake_remote.put_dir("/data/work/sub")
    fake_remote.put_file("/data/work/b.py", b"print(1)\n")
    fake_remote.put_file("/data/work/a.txt", b"hello\n")
    fake_remote.put_file("/data/work/sub/c.txt", b"x")
    fake_remote.put_file("/data/ref/train.py", b"def main():\n    pass\n")

    ok, summary, body = remote_tools.list_files(scope, {})
    assert ok is True
    assert summary == "列出 .：3 项"
    lines = body.splitlines()
    # 目录排在前面，跳过 .git 等忽略目录，文件带大小
    assert lines == ["sub/", "a.txt (6 bytes)", "b.py (9 bytes)"]

    # 模式过滤只作用于文件，目录仍保留
    ok, summary, body = remote_tools.list_files(scope, {"pattern": "*.py"})
    assert ok is True and summary == "列出 .：2 项"
    assert body.splitlines() == ["sub/", "b.py (9 bytes)"]

    # 指定子目录
    ok, summary, body = remote_tools.list_files(scope, {"path": "sub"})
    assert ok is True and body == "c.txt (1 bytes)"

    # 参考训练工程目录只读可列
    ok, summary, body = remote_tools.list_files(scope, {"path": "/data/ref"})
    assert ok is True and "train.py" in body

    # 空目录
    fake_remote.put_dir("/data/work/empty")
    ok, summary, body = remote_tools.list_files(scope, {"path": "empty"})
    assert ok is True and summary.startswith("目录为空") and body == "（空目录）"

    # 不存在的目录 / 不是目录
    ok, summary, body = remote_tools.list_files(scope, {"path": "nope"})
    assert ok is False and "目录不存在" in summary and body == ""
    ok, summary, body = remote_tools.list_files(scope, {"path": "a.txt"})
    assert ok is False and "不是目录" in summary


def test_list_files_item_limit(fake_remote, scope):
    for i in range(205):
        fake_remote.put_file(f"/data/work/f{i:03d}.txt", b"x")
    ok, summary, body = remote_tools.list_files(scope, {})
    assert ok is True
    lines = body.splitlines()
    assert lines[-1] == "…（仅显示前 200 项）"
    assert len(lines) == 201
    assert "201 项" in summary


# ---------------------------------------------------------------- read_file
def test_read_file_line_numbers_window_and_limits(fake_remote, scope):
    fake_remote.put_file("/data/work/code.py", "alpha\nbeta\ngamma\ndelta\n")
    ok, summary, body = remote_tools.read_file(scope, {"path": "code.py"})
    assert ok is True
    assert summary == "读取 code.py 第 1-4 行（共 4 行）"
    assert body == "1: alpha\n2: beta\n3: gamma\n4: delta"

    ok, summary, body = remote_tools.read_file(scope, {"path": "code.py", "start_line": 2, "end_line": 3})
    assert ok is True
    assert "第 2-3 行（共 4 行）" in summary
    assert body == "2: beta\n3: gamma"

    # start_line 超出总行数：返回空文件提示而不是报错
    ok, summary, body = remote_tools.read_file(scope, {"path": "code.py", "start_line": 10})
    assert ok is True and body == "（空文件）"

    # 单次最多读取 200 行
    fake_remote.put_file("/data/work/many.txt", "".join(f"line-{i}\n" for i in range(1, 251)))
    ok, summary, body = remote_tools.read_file(scope, {"path": "many.txt"})
    assert ok is True
    assert "第 1-200 行（共 250 行）" in summary
    lines = body.splitlines()
    assert len(lines) == 200 and lines[0] == "1: line-1" and lines[-1] == "200: line-200"

    # 缺少路径 / 文件不存在
    ok, summary, _ = remote_tools.read_file(scope, {})
    assert ok is False and "缺少文件路径" in summary
    ok, summary, _ = remote_tools.read_file(scope, {"path": "missing.py"})
    assert ok is False and "文件不存在：missing.py" in summary


def test_read_file_binary_and_size_truncation(fake_remote, scope):
    fake_remote.put_file("/data/work/bin.dat", b"abc\x00def\x00")
    ok, summary, body = remote_tools.read_file(scope, {"path": "bin.dat"})
    assert ok is False and "二进制文件" in summary and body == ""

    # 超过 512KB：只读前 512KB，并说明文件较大；输出再按 16000 截断
    big = (b"x" * 99 + b"\n") * 5300  # ~530KB
    fake_remote.put_file("/data/work/big.txt", big)
    ok, summary, body = remote_tools.read_file(scope, {"path": "big.txt"})
    assert ok is True
    assert "文件较大仅读取前 512KB" in summary
    assert body.startswith("1: x")
    assert body.endswith("…（内容过长，已截断）")
    assert len(body) <= remote_tools.MAX_TOOL_OUTPUT + 20


# ---------------------------------------------------------------- write_file / edit_file
def test_write_file_creates_updates_and_limits(fake_remote, scope):
    ok, summary, body = remote_tools.write_file(scope, {"path": "notes/plan.md", "content": "第一行\n第二行\n"})
    assert ok is True and body == ""
    assert summary == "新建 notes/plan.md（2 行）"
    assert fake_remote.files["/data/work/notes/plan.md"] == "第一行\n第二行\n".encode()

    ok, summary, _ = remote_tools.write_file(scope, {"path": "notes/plan.md", "content": "v2"})
    assert ok is True and summary == "更新 notes/plan.md（1 行）"
    assert fake_remote.files["/data/work/notes/plan.md"] == b"v2"

    # 目标是目录
    fake_remote.put_dir("/data/work/sub")
    ok, summary, _ = remote_tools.write_file(scope, {"path": "sub", "content": "x"})
    assert ok is False and "目标是目录：sub" in summary

    # 超过 256KB 拒绝，且没有发生远端写入
    before = len(fake_remote.kinds("write_file"))
    ok, summary, _ = remote_tools.write_file(scope, {"path": "huge.txt", "content": "x" * (256 * 1024 + 1)})
    assert ok is False and "上限 256 KB" in summary
    assert len(fake_remote.kinds("write_file")) == before
    assert "/data/work/huge.txt" not in fake_remote.files

    # 缺少参数
    ok, summary, _ = remote_tools.write_file(scope, {"content": "x"})
    assert ok is False and "缺少文件路径" in summary
    ok, summary, _ = remote_tools.write_file(scope, {"path": "a.txt"})
    assert ok is False and "缺少文件内容" in summary


def test_edit_file_unique_multiple_and_replace_all(fake_remote, scope):
    fake_remote.put_file("/data/work/app.py", "lr = 0.1\nwd = 0.01\nlr = 0.1\n")

    # 多匹配且未设置 replace_all -> 拒绝，文件不变
    ok, summary, _ = remote_tools.edit_file(scope, {"path": "app.py", "old_string": "lr = 0.1", "new_string": "lr = 0.2"})
    assert ok is False
    assert "2 处匹配" in summary and "replace_all" in summary
    assert fake_remote.files["/data/work/app.py"] == b"lr = 0.1\nwd = 0.01\nlr = 0.1\n"

    # replace_all=true -> 全部替换
    ok, summary, _ = remote_tools.edit_file(
        scope, {"path": "app.py", "old_string": "lr = 0.1", "new_string": "lr = 0.2", "replace_all": True},
    )
    assert ok is True and summary == "修改 app.py：替换 2 处"
    assert fake_remote.files["/data/work/app.py"] == b"lr = 0.2\nwd = 0.01\nlr = 0.2\n"

    # 唯一匹配
    ok, summary, _ = remote_tools.edit_file(scope, {"path": "app.py", "old_string": "wd = 0.01", "new_string": "wd = 0.02"})
    assert ok is True and summary == "修改 app.py：替换 1 处"
    assert b"wd = 0.02" in fake_remote.files["/data/work/app.py"]

    # 未找到 / 新旧相同 / 缺少参数
    ok, summary, _ = remote_tools.edit_file(scope, {"path": "app.py", "old_string": "nope", "new_string": "x"})
    assert ok is False and "未找到要替换的文本" in summary
    ok, summary, _ = remote_tools.edit_file(scope, {"path": "app.py", "old_string": "same", "new_string": "same"})
    assert ok is False and "相同" in summary
    ok, summary, _ = remote_tools.edit_file(scope, {"path": "app.py", "old_string": "wd", "new_string": None})
    assert ok is False and "new_string" in summary
    ok, summary, _ = remote_tools.edit_file(scope, {"path": "missing.py", "old_string": "a", "new_string": "b"})
    assert ok is False and "文件不存在：missing.py" in summary

    # 二进制 / 过大文件
    fake_remote.put_file("/data/work/bin.dat", b"a\x00b")
    ok, summary, _ = remote_tools.edit_file(scope, {"path": "bin.dat", "old_string": "a", "new_string": "c"})
    assert ok is False and "二进制文件" in summary
    fake_remote.put_file("/data/work/huge.txt", b"a" * (remote_tools.MAX_FILE_BYTES + 1))
    ok, summary, _ = remote_tools.edit_file(scope, {"path": "huge.txt", "old_string": "a", "new_string": "b"})
    assert ok is False and "文件过大" in summary


# ---------------------------------------------------------------- search_files
def test_search_files_parses_and_formats(fake_remote, scope):
    fake_remote.run_result = remote_ssh.RemoteResult(
        0, "./train.py:3:def main(): accuracy\n./sub/a.py:1:def main(): x\n", "",
    )
    ok, summary, body = remote_tools.search_files(scope, {"query": "def main", "path": "/data/ref"})
    assert ok is True and summary == "找到 2 处匹配"
    assert body == "train.py:3: def main(): accuracy\nsub/a.py:1: def main(): x"
    run_call = fake_remote.kinds("run")[-1]
    script, timeout, max_output = run_call[1], run_call[2], run_call[3]
    assert timeout == 30.0 and max_output == 200_000
    assert "'def main'" in script and "/data/ref" in script
    assert "find ." in script and "grep -HInIiF" in script
    assert "-iname" not in script

    # 带文件模式过滤
    fake_remote.run_result = remote_ssh.RemoteResult(0, "", "")
    ok, summary, body = remote_tools.search_files(scope, {"query": "x", "path": "/data/ref", "pattern": "*.py"})
    assert ok is True and "未找到包含「x」的内容" in summary and body == ""
    assert "-iname '*.py'" in fake_remote.kinds("run")[-1][1]

    # 单文件目标：grep 直接作用于文件，输出绝对路径归一化为相对参考根
    fake_remote.run_result = remote_ssh.RemoteResult(0, "/data/ref/train.py:2:print('hello')\n", "")
    ok, summary, body = remote_tools.search_files(scope, {"query": "hello", "path": "/data/ref/train.py"})
    assert ok is True and body == "train.py:2: print('hello')"

    # 路径不存在（脚本输出哨兵标记）
    fake_remote.run_result = remote_ssh.RemoteResult(0, "__ORBIT_PATH_MISSING__\n", "")
    ok, summary, _ = remote_tools.search_files(scope, {"query": "x", "path": "/data/ref/nope"})
    assert ok is False and "路径不存在：/data/ref/nope" in summary

    # 结果最多 50 条
    many = "".join(f"./f.py:{i}:hit\n" for i in range(1, 61))
    fake_remote.run_result = remote_ssh.RemoteResult(0, many, "")
    ok, summary, body = remote_tools.search_files(scope, {"query": "hit", "path": "/data/ref"})
    assert ok is True and summary == "找到 50 处匹配"
    assert len(body.splitlines()) == 50

    # 缺少关键词 / 越界路径 / 远端异常
    ok, summary, _ = remote_tools.search_files(scope, {"query": "  "})
    assert ok is False and "缺少搜索关键词" in summary
    ok, summary, _ = remote_tools.search_files(scope, {"query": "x", "path": "../outside"})
    assert ok is False and "路径超出允许范围" in summary
    fake_remote.run_error = remote_ssh.RemoteError("ssh down")
    ok, summary, _ = remote_tools.search_files(scope, {"query": "x", "path": "/data/ref"})
    assert ok is False and "搜索失败：ssh down" in summary


# ---------------------------------------------------------------- run_bash
def test_run_bash_script_activation_and_results(fake_remote, scope):
    fake_remote.run_result = remote_ssh.RemoteResult(0, "ok\n", "warn\n")
    ok, summary, body = remote_tools.run_bash(scope, {"command": "python train.py"})
    assert ok is True
    assert "退出码 0" in summary and "目录 /data/work" in summary
    assert body == "ok\n[stderr]\nwarn"

    script, timeout, max_output = fake_remote.kinds("run")[-1][1:4]
    assert script.splitlines() == [
        "source /opt/venv/bin/activate",
        "cd /data/work || exit 97",
        "export PYTHONIOENCODING=utf-8 PYTHONUTF8=1",
        "python train.py",
    ]
    assert timeout == 30.0 and max_output == 200_000

    # 非零退出码 -> ok False，仍返回摘要与输出（只有 stderr 时不加 [stderr] 前缀）
    fake_remote.run_result = remote_ssh.RemoteResult(2, "", "boom\n")
    ok, summary, body = remote_tools.run_bash(scope, {"command": "false"})
    assert ok is False and "退出码 2" in summary and body == "boom"

    # 超时参数上下限：999 -> 120s，0 -> 1s，非法值 -> 30s
    for raw, expected in ((999, 120.0), (0, 1.0), ("bad", 30.0), (5, 5.0)):
        fake_remote.run_result = remote_ssh.RemoteResult(0, "", "")
        ok, _, body = remote_tools.run_bash(scope, {"command": "echo hi", "timeout_seconds": raw})
        assert ok is True and body == "（无输出）"
        assert fake_remote.kinds("run")[-1][2] == expected

    # 远端超时异常 / 一般失败 / 目录不存在（退出码 97）
    fake_remote.run_error = remote_ssh.RemoteTimeoutError("远端命令执行超时")
    ok, summary, _ = remote_tools.run_bash(scope, {"command": "sleep 9", "timeout_seconds": 5})
    assert ok is False and "超时（5 秒），已中止" in summary
    fake_remote.run_error = remote_ssh.RemoteError("ssh broken")
    ok, summary, _ = remote_tools.run_bash(scope, {"command": "echo hi"})
    assert ok is False and "命令执行失败：ssh broken" in summary
    fake_remote.run_error = None
    fake_remote.run_result = remote_ssh.RemoteResult(97, "", "")
    ok, summary, _ = remote_tools.run_bash(scope, {"command": "echo hi"})
    assert ok is False and "工作目录不存在：/data/work" in summary

    # 缺少命令
    ok, summary, _ = remote_tools.run_bash(scope, {})
    assert ok is False and "缺少命令" in summary


def test_run_bash_cwd_and_output_clipping(fake_remote, scope):
    fake_remote.run_result = remote_ssh.RemoteResult(0, "", "")
    ok, _, _ = remote_tools.run_bash(scope, {"command": "ls", "cwd": "sub"})
    assert ok is True and "cd /data/work/sub || exit 97" in fake_remote.kinds("run")[-1][1]

    # cwd 越界 / 写只读参考目录 / 含 ~
    for bad in ("../ref", "/data/ref", "/etc", "~/x"):
        ok, summary, _ = remote_tools.run_bash(scope, {"command": "ls", "cwd": bad})
        assert ok is False and "工作目录无效" in summary, bad

    # 只读 scope（无写根）：cwd 走读根校验，默认目录为 base
    read_scope = RemoteScope(_target(), read_roots=["/data/ref"], base="/data/ref")
    ok, _, _ = remote_tools.run_bash(read_scope, {"command": "cat train.py", "cwd": "sub"})
    assert ok is True and "cd /data/ref/sub || exit 97" in fake_remote.kinds("run")[-1][1]
    ok, _, _ = remote_tools.run_bash(read_scope, {"command": "cat train.py"})
    assert ok is True and "cd /data/ref || exit 97" in fake_remote.kinds("run")[-1][1]

    # 完全没有根的 scope：未配置工作目录
    empty_scope = RemoteScope(_target())
    ok, summary, _ = remote_tools.run_bash(empty_scope, {"command": "echo hi"})
    assert ok is False and "未配置工作目录" in summary

    # 输出截断到 16000
    fake_remote.run_result = remote_ssh.RemoteResult(0, "a" * 30_000, "")
    ok, summary, body = remote_tools.run_bash(scope, {"command": "cat big"})
    assert ok is True
    assert "输出过长，中间已截断" in body
    assert body.startswith("a" * 100) and body.endswith("a" * 100)
    assert len(body) <= remote_tools.MAX_TOOL_OUTPUT + 40


# ---------------------------------------------------------------- 路径安全
def test_path_security_rules(fake_remote, scope):
    fake_remote.put_file("/data/ref/train.py", "print('ref')\n")
    fake_remote.put_file("/data/work/ok.py", "print('work')\n")

    # 读：参考目录、工作目录（相对与绝对）都允许
    ok, _, body = remote_tools.read_file(scope, {"path": "/data/ref/train.py"})
    assert ok is True and "print('ref')" in body
    ok, _, body = remote_tools.read_file(scope, {"path": "ok.py"})
    assert ok is True and "print('work')" in body
    ok, summary, body = remote_tools.read_file(scope, {"path": "sub\\c.txt"})
    assert ok is False and "文件不存在" in summary  # 反斜杠被归一化为 /，路径解析通过但文件不存在

    # 读越界：../、绝对路径、~；../ 归一化后仍落在读根内时允许
    ok, summary, body = remote_tools.read_file(scope, {"path": "../ref/train.py"})
    assert ok is True and "print('ref')" in body
    ok, summary, _ = remote_tools.read_file(scope, {"path": "../../etc/passwd"})
    assert ok is False and "路径超出允许范围" in summary
    ok, summary, _ = remote_tools.read_file(scope, {"path": "/etc/passwd"})
    assert ok is False and "路径超出允许范围" in summary
    ok, summary, _ = remote_tools.read_file(scope, {"path": "~/.ssh/id_rsa"})
    assert ok is False and "不支持 ~" in summary
    ok, summary, _ = remote_tools.read_file(scope, {"path": "/data/ref/../work/ok.py"})
    assert ok is True

    # 写参考目录：拒绝并提示只读
    for tool, args in (
        (remote_tools.write_file, {"path": "/data/ref/train.py", "content": "hack"}),
        (remote_tools.edit_file, {"path": "/data/ref/train.py", "old_string": "ref", "new_string": "hack"}),
        (remote_tools.write_file, {"path": "/data/ref/new.txt", "content": "x"}),
    ):
        ok, summary, _ = tool(scope, args)
        assert ok is False and "只读参考" in summary, (tool.__name__, args)
    assert fake_remote.kinds("write_file") == []
    assert fake_remote.files["/data/ref/train.py"] == b"print('ref')\n"

    # 写越界
    ok, summary, _ = remote_tools.write_file(scope, {"path": "../evil.txt", "content": "x"})
    assert ok is False and "只能修改实验工作目录内的文件" in summary
    ok, summary, _ = remote_tools.write_file(scope, {"path": "/etc/evil.txt", "content": "x"})
    assert ok is False and "只能修改实验工作目录内的文件" in summary
    ok, summary, _ = remote_tools.write_file(scope, {"path": "~/evil.txt", "content": "x"})
    assert ok is False and "不支持 ~" in summary
    ok, summary, _ = remote_tools.list_files(scope, {"path": "~"})
    assert ok is False and "不支持 ~" in summary

    # 未配置任何根目录
    empty_scope = RemoteScope(_target())
    ok, summary, _ = remote_tools.list_files(empty_scope, {"path": "."})
    assert ok is False and "未配置训练工程目录" in summary
    ok, summary, _ = remote_tools.read_file(empty_scope, {"path": "a.txt"})
    assert ok is False and "未配置训练工程目录" in summary
    ok, summary, _ = remote_tools.read_file(empty_scope, {"path": "/data/ref/train.py"})
    assert ok is False and "路径超出允许范围" in summary


# ---------------------------------------------------------------- FakeSSH 端到端
@pytest.fixture(scope="module")
def bash_path():
    path = find_bash()
    if not path:
        pytest.skip("本机无可用 bash")
    return path


@pytest.fixture
def ssh_server(tmp_path, bash_path):
    root = tmp_path / "remote"
    root.mkdir()
    server = FakeSSHServer(root, bash=bash_path).start()
    try:
        yield server
    finally:
        remote_ssh.close_all()
        server.stop()


def test_fake_ssh_e2e_tools(ssh_server):
    ref = ssh_server.remote_path("ref")
    work = ssh_server.remote_path("work")
    (ssh_server.root / "ref").mkdir()
    (ssh_server.root / "work").mkdir()
    (ssh_server.root / "ref" / "train.py").write_text("lr = 0.001\nprint('hello world')\n", encoding="utf-8")
    # 目录里放第二个文件：xargs 一次传多个文件给 grep，grep 才会输出文件名前缀
    (ssh_server.root / "ref" / "other.txt").write_text("nothing here\n", encoding="utf-8")

    target = remote_ssh.RemoteTarget(
        host=ssh_server.host,
        port=ssh_server.port,
        username=ssh_server.username,
        auth_type="password",
        password=ssh_server.password,
        cache_key="remote-tools-e2e",
    )
    scope = RemoteScope(
        target,
        read_roots=[ref, work],
        write_roots=[work],
        base=work,
        activate_cmd="export ORBIT_TOOLS_FLAG=active",
    )

    # FakeSSH 在 Windows 上的远端路径形如 C:/...（不以前导 / 开头），统一用相对 base 的路径访问参考目录
    ref_rel = "../ref"
    ok, summary, body = remote_tools.list_files(scope, {"path": ref_rel})
    assert ok is True and "train.py" in body

    ok, summary, body = remote_tools.read_file(scope, {"path": f"{ref_rel}/train.py"})
    assert ok is True and "1: lr = 0.001" in body and "2: print('hello world')" in body

    ok, summary, _ = remote_tools.write_file(scope, {"path": "cfg.yaml", "content": "lr: 0.002\n"})
    assert ok is True and "新建" in summary
    assert (ssh_server.root / "work" / "cfg.yaml").read_text(encoding="utf-8") == "lr: 0.002\n"

    ok, summary, _ = remote_tools.edit_file(scope, {"path": "cfg.yaml", "old_string": "0.002", "new_string": "0.003"})
    assert ok is True and "替换 1 处" in summary
    assert (ssh_server.root / "work" / "cfg.yaml").read_text(encoding="utf-8") == "lr: 0.003\n"

    ok, summary, body = remote_tools.read_file(scope, {"path": "cfg.yaml"})
    assert ok is True and body == "1: lr: 0.003"

    # 真实 grep
    ok, summary, body = remote_tools.search_files(scope, {"query": "hello world", "path": ref_rel})
    assert ok is True, summary
    assert summary == "找到 1 处匹配"
    assert "train.py:2:" in body

    # 写参考目录被拒绝
    ok, summary, _ = remote_tools.write_file(scope, {"path": f"{ref_rel}/train.py", "content": "hack"})
    assert ok is False and "只读参考" in summary
    assert (ssh_server.root / "ref" / "train.py").read_text(encoding="utf-8").startswith("lr = 0.001")

    # 激活命令前缀真实生效
    ok, summary, body = remote_tools.run_bash(scope, {"command": "echo $ORBIT_TOOLS_FLAG"})
    assert ok is True and body.strip() == "active"

    ok, summary, body = remote_tools.run_bash(scope, {"command": "echo oops >&2; exit 3"})
    assert ok is False and "退出码 3" in summary and "oops" in body

    ok, summary, _ = remote_tools.run_bash(scope, {"command": "sleep 3", "timeout_seconds": 1})
    assert ok is False and "超时（1 秒）" in summary


def test_fake_ssh_search_single_file_should_keep_matches(ssh_server):
    ref = ssh_server.remote_path("ref")
    work = ssh_server.remote_path("work")
    (ssh_server.root / "ref").mkdir()
    (ssh_server.root / "work").mkdir()
    (ssh_server.root / "ref" / "only.py").write_text("print('unique-token')\n", encoding="utf-8")
    target = remote_ssh.RemoteTarget(
        host=ssh_server.host,
        port=ssh_server.port,
        username=ssh_server.username,
        auth_type="password",
        password=ssh_server.password,
        cache_key="remote-tools-e2e-single",
    )
    scope = RemoteScope(target, read_roots=[ref, work], write_roots=[work], base=work)

    # 目录内只有一个文件
    ok, summary, body = remote_tools.search_files(scope, {"query": "unique-token", "path": "../ref"})
    assert ok is True and summary == "找到 1 处匹配" and "only.py:1:" in body
    # 显式搜索单个文件
    ok, summary, body = remote_tools.search_files(scope, {"query": "unique-token", "path": "../ref/only.py"})
    assert ok is True and summary == "找到 1 处匹配" and "only.py:1:" in body
