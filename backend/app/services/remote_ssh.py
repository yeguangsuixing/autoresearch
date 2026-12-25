"""SSH 远端训练环境的传输层（同步 API，基于 paramiko）。

约定：
- 上层只通过本模块的 run / read_file / read_range / write_file / stat / listdir / probe /
  fetch_host_fingerprint 访问远端，测试与上层均可 monkeypatch 这些函数。
- 连接缓存：模块级 dict 按 cache_key（默认 ``user@host:port``，调用方可传 ``cache_key``，
  训练环境服务传 ``env:<id>``）键控；每个缓存项有独立的 threading.Lock，同一连接上的操作
  串行执行，复用前检查 ``transport.is_active()``，失效自动重连。
- 不依赖本机 ``~/.ssh`` 与 ssh-agent（``look_for_keys=False, allow_agent=False``）。
- 主机指纹格式：``SHA256:<base64(sha256(key.asbytes()))>``（去掉 base64 的 ``=`` 填充）。
  首次连接（target.host_key_fp 为空）接受并返回指纹；之后指纹不一致则拒绝连接并抛
  ``RemoteHostKeyError``。
"""

from __future__ import annotations

import base64
import errno
import hashlib
import posixpath
import shlex
import socket
import stat as stat_mod
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from io import StringIO

import paramiko

from app.core.config import get_settings


@dataclass
class RemoteTarget:
    """远端连接目标（不依赖 ORM，测试可直接构造）。"""

    host: str
    port: int = 22
    username: str = ""
    auth_type: str = "password"  # password | key
    password: str | None = None
    private_key: str | None = None
    passphrase: str | None = None
    host_key_fp: str | None = None  # 已保存的远端主机指纹；为空表示首次连接
    cache_key: str | None = None  # 可选：连接缓存键；为空时按 user@host:port


@dataclass
class RemoteResult:
    exit_code: int
    stdout: str
    stderr: str
    fingerprint: str = ""  # 本次连接对应的远端主机指纹
    truncated: bool = False  # stdout+stderr 合计是否超过 max_output 被截断


class RemoteError(Exception):
    """远端操作通用错误。"""


class RemoteAuthError(RemoteError):
    """SSH 认证失败（密码/私钥错误、私钥无法解析等）。"""


class RemoteHostKeyError(RemoteError):
    """远端主机指纹与已保存的不一致。"""


class RemoteTimeoutError(RemoteError):
    """连接或远端命令执行超时。"""


# ---------------------------------------------------------------- 指纹工具
def _key_fingerprint(key: paramiko.PKey) -> str:
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def normalize_fingerprint(value: str | None) -> str:
    """规范化指纹文本：去空白；缺少 ``SHA256:`` 前缀时补上。"""
    text = (value or "").strip()
    if not text:
        return ""
    if ":" not in text:
        return "SHA256:" + text
    return text


def fingerprints_match(expected: str | None, actual: str | None) -> bool:
    exp = normalize_fingerprint(expected)
    if not exp:
        return True
    return exp == normalize_fingerprint(actual)


# ---------------------------------------------------------------- 连接管理
class _AcceptHostKey(paramiko.MissingHostKeyPolicy):
    """接受任意主机密钥并记录（仅用于握手后由本模块严格比对指纹；不写 ~/.ssh）。"""

    def __init__(self) -> None:
        self.key: paramiko.PKey | None = None

    def missing_host_key(self, client, hostname, key):  # noqa: ARG002
        self.key = key


class _Entry:
    __slots__ = ("lock", "client", "fingerprint")

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.client: paramiko.SSHClient | None = None
        self.fingerprint: str = ""


_entries: dict[str, _Entry] = {}
_registry_lock = threading.Lock()


def _timeouts() -> dict[str, float]:
    settings = get_settings()
    return {
        "connect": float(getattr(settings, "ssh_connect_timeout_seconds", 8.0) or 8.0),
        "banner": float(getattr(settings, "ssh_banner_timeout_seconds", 10.0) or 10.0),
        "auth": float(getattr(settings, "ssh_auth_timeout_seconds", 12.0) or 12.0),
        "command": float(getattr(settings, "ssh_command_timeout_seconds", 20.0) or 20.0),
    }


def _cache_key(target: RemoteTarget) -> str:
    if target.cache_key:
        return str(target.cache_key)
    return f"{target.username}@{target.host}:{int(target.port or 22)}"


def _entry_for(key: str) -> _Entry:
    with _registry_lock:
        entry = _entries.get(key)
        if entry is None:
            entry = _Entry()
            _entries[key] = entry
        return entry


def _close_entry_client(entry: _Entry) -> None:
    client = entry.client
    entry.client = None
    if client is not None:
        try:
            client.close()
        except Exception:
            pass


def close(env_id_or_key) -> None:
    """关闭并移除指定缓存连接（key 可为 cache_key 或训练环境 id，自动尝试 ``env:<id>``）。"""
    raw = str(env_id_or_key).strip()
    if not raw:
        return
    keys = [raw]
    if not raw.startswith("env:"):
        keys.append(f"env:{raw}")
    for key in keys:
        with _registry_lock:
            entry = _entries.pop(key, None)
        if entry is not None:
            with entry.lock:
                _close_entry_client(entry)


def close_all() -> None:
    """关闭所有缓存的 SSH 连接。"""
    with _registry_lock:
        entries = list(_entries.values())
        _entries.clear()
    for entry in entries:
        with entry.lock:
            _close_entry_client(entry)


def _preview(text: str, limit: int = 120) -> str:
    one_line = " ".join(str(text).split())
    return one_line if len(one_line) <= limit else one_line[: limit - 1] + "…"


def _map_connect_error(exc: Exception) -> RemoteError:
    text = str(exc) or exc.__class__.__name__
    lower = text.lower()
    if isinstance(exc, (TimeoutError, socket.timeout)) or "timed out" in lower or "timeout" in lower:
        return RemoteTimeoutError(f"连接远端超时：{text}")
    if isinstance(exc, socket.gaierror) or "getaddrinfo" in lower or "name or service not known" in lower:
        return RemoteError(f"无法解析远端主机地址：{text}")
    if isinstance(exc, ConnectionRefusedError) or "refused" in lower:
        return RemoteError(f"远端拒绝连接（请检查主机、端口与 sshd 服务）：{text}")
    if "banner" in lower:
        return RemoteTimeoutError(f"等待远端 SSH 握手超时：{text}")
    return RemoteError(f"SSH 连接失败：{text}")


def _map_op_error(exc: Exception) -> RemoteError:
    if isinstance(exc, RemoteError):
        return exc
    text = str(exc) or exc.__class__.__name__
    lower = text.lower()
    if isinstance(exc, (TimeoutError, socket.timeout)) or "timed out" in lower:
        return RemoteTimeoutError(f"远端操作超时：{text}")
    return RemoteError(f"SSH 操作失败：{text}")


def _stdin_error(exc: Exception, stdin_text: str) -> RemoteError:
    """把写 stdin 的异常转为 RemoteError，并确保错误信息不包含 stdin 内容（可能含密码）。"""
    mapped = _map_op_error(exc)
    text = str(mapped)
    pieces = [stdin_text] if stdin_text else []
    pieces += stdin_text.splitlines() if stdin_text else []
    for piece in pieces:
        if piece:
            text = text.replace(piece, "***")
    return type(mapped)(text)


def _is_missing_error(exc: Exception) -> bool:
    if isinstance(exc, FileNotFoundError):
        return True
    if getattr(exc, "errno", None) == errno.ENOENT:
        return True
    return "no such file" in str(exc).lower()


def _load_private_key(target: RemoteTarget) -> paramiko.PKey:
    if not target.private_key or not target.private_key.strip():
        raise RemoteAuthError("未提供 SSH 私钥")
    text = target.private_key.strip() + "\n"
    passphrase = target.passphrase or None
    last_error: Exception | None = None
    for cls in (paramiko.RSAKey, paramiko.Ed25519Key, paramiko.ECDSAKey):
        try:
            return cls.from_private_key(StringIO(text), password=passphrase)
        except Exception as exc:  # 类型不匹配继续尝试下一个类型
            last_error = exc
    if isinstance(last_error, paramiko.PasswordRequiredException):
        raise RemoteAuthError("SSH 私钥需要口令（passphrase）或口令不正确") from last_error
    detail = str(last_error) if last_error else "未知错误"
    raise RemoteAuthError(f"SSH 私钥解析失败：{detail}") from last_error


def _open_connection(target: RemoteTarget) -> tuple[paramiko.SSHClient, str]:
    host = (target.host or "").strip()
    if not host:
        raise RemoteError("未配置远端主机地址")
    username = (target.username or "").strip()
    if not username:
        raise RemoteAuthError("未配置 SSH 用户名")
    auth_type = (target.auth_type or "password").strip().lower()
    if auth_type not in ("password", "key"):
        raise RemoteAuthError(f"不支持的认证方式：{target.auth_type}")
    if auth_type == "password" and target.password is None:
        raise RemoteAuthError("未提供 SSH 密码")
    pkey = _load_private_key(target) if auth_type == "key" else None

    timeouts = _timeouts()
    policy = _AcceptHostKey()
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(policy)
    kwargs: dict = {
        "hostname": host,
        "port": int(target.port or 22),
        "username": username,
        "timeout": timeouts["connect"],
        "banner_timeout": timeouts["banner"],
        "auth_timeout": timeouts["auth"],
        "channel_timeout": timeouts["auth"],
        "look_for_keys": False,
        "allow_agent": False,
    }
    if auth_type == "key":
        kwargs["pkey"] = pkey
    else:
        kwargs["password"] = target.password
    try:
        client.connect(**kwargs)
    except paramiko.AuthenticationException as exc:
        client.close()
        kind = "私钥" if auth_type == "key" else "密码"
        raise RemoteAuthError(f"SSH 认证失败，请检查用户名和{kind}") from exc
    except Exception as exc:
        client.close()
        raise _map_connect_error(exc) from exc
    transport = client.get_transport()
    if transport is None or not transport.is_active():
        client.close()
        raise RemoteError("SSH 连接建立失败：传输通道不可用")
    try:
        server_key = policy.key or transport.get_remote_server_key()
        fingerprint = _key_fingerprint(server_key)
    except Exception as exc:
        client.close()
        raise RemoteError(f"无法读取远端主机密钥：{exc}") from exc
    if target.host_key_fp and not fingerprints_match(target.host_key_fp, fingerprint):
        client.close()
        raise RemoteHostKeyError(
            f"远端主机指纹已变化：期望 {normalize_fingerprint(target.host_key_fp)}，实际 {fingerprint}。"
            "如确认远端主机已重装或更换密钥，请清空已保存的主机指纹后重新测试连接。"
        )
    return client, fingerprint


def _ensure_connected(target: RemoteTarget, entry: _Entry) -> paramiko.SSHClient:
    if entry.client is not None:
        transport = entry.client.get_transport()
        if transport is not None and transport.is_active():
            return entry.client
        _close_entry_client(entry)
    client, fingerprint = _open_connection(target)
    entry.client = client
    entry.fingerprint = fingerprint
    return client


@contextmanager
def _session(target: RemoteTarget) -> Iterator[tuple[paramiko.SSHClient, str]]:
    """按 cache_key 串行化使用缓存连接；操作遇到传输层错误时丢弃连接以便下次重连。"""
    entry = _entry_for(_cache_key(target))
    entry.lock.acquire()
    try:
        client = _ensure_connected(target, entry)
        try:
            yield client, entry.fingerprint
        except (paramiko.SSHException, EOFError) as exc:
            _close_entry_client(entry)
            raise _map_op_error(exc) from exc
    finally:
        entry.lock.release()


@contextmanager
def _sftp(target: RemoteTarget) -> Iterator[paramiko.SFTPClient]:
    with _session(target) as (client, _fp):
        try:
            sftp = client.open_sftp()
        except Exception as exc:
            raise _map_op_error(exc) from exc
        try:
            yield sftp
        finally:
            try:
                sftp.close()
            except Exception:
                pass


def fetch_host_fingerprint(target: RemoteTarget) -> str:
    """建立一次性连接并返回远端主机指纹（不写入缓存）。"""
    plain = replace(target, cache_key=None)
    client, fingerprint = _open_connection(plain)
    try:
        return fingerprint
    finally:
        try:
            client.close()
        except Exception:
            pass


# ---------------------------------------------------------------- 命令执行
def run(
    target: RemoteTarget,
    command: str,
    *,
    timeout: float = 20.0,
    max_output: int = 200_000,
    stdin_text: str | None = None,
) -> RemoteResult:
    """在远端以 ``bash -c <command>`` 执行命令。

    - 命令需自带 ``cd`` 等工作目录处理（由调用方负责）。
    - stdout / stderr 分别收集，两者合计最多保留头部 ``max_output`` 字节，超出部分丢弃并置
      ``truncated=True``（仍会继续读完通道，避免远端进程因输出阻塞）。
    - 超过 ``timeout`` 秒未结束则关闭通道并抛 ``RemoteTimeoutError``。
    - ``stdin_text`` 非 None 时，在 exec 后写入远端命令的 stdin 并关闭写通道（供
      ``sudo -S`` 等场景使用）；内容不会进入命令行、错误信息或日志。
    """
    timeout = float(timeout) if timeout and timeout > 0 else _timeouts()["command"]
    max_output = max(0, int(max_output))
    with _session(target) as (client, fingerprint):
        transport = client.get_transport()
        if transport is None or not transport.is_active():
            raise RemoteError("SSH 连接已失效")
        try:
            channel = transport.open_session(timeout=timeout)
            channel.exec_command("bash -c " + shlex.quote(command))
        except Exception as exc:
            raise _map_op_error(exc) from exc
        if stdin_text is not None:
            try:
                channel.sendall(stdin_text.encode("utf-8"))
                channel.shutdown_write()
            except Exception as exc:
                raise _stdin_error(exc, stdin_text) from exc
        stdout_buf = bytearray()
        stderr_buf = bytearray()
        truncated = False

        def _take(buf: bytearray, data: bytes) -> None:
            nonlocal truncated
            room = max_output - len(stdout_buf) - len(stderr_buf)
            if room <= 0:
                truncated = True
                return
            if len(data) > room:
                buf.extend(data[:room])
                truncated = True
            else:
                buf.extend(data)

        deadline = time.monotonic() + timeout
        exit_code = -1
        try:
            while True:
                progressed = False
                while channel.recv_ready():
                    if time.monotonic() >= deadline:
                        raise RemoteTimeoutError(f"远端命令执行超时（{timeout:g} 秒）：{_preview(command)}")
                    data = channel.recv(65536)
                    if not data:
                        break
                    _take(stdout_buf, data)
                    progressed = True
                while channel.recv_stderr_ready():
                    if time.monotonic() >= deadline:
                        raise RemoteTimeoutError(f"远端命令执行超时（{timeout:g} 秒）：{_preview(command)}")
                    data = channel.recv_stderr(65536)
                    if not data:
                        break
                    _take(stderr_buf, data)
                    progressed = True
                if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():
                    break
                if channel.closed:
                    break
                if time.monotonic() >= deadline:
                    raise RemoteTimeoutError(f"远端命令执行超时（{timeout:g} 秒）：{_preview(command)}")
                if not progressed:
                    time.sleep(0.02)
            try:
                exit_code = channel.recv_exit_status()
            except Exception:
                exit_code = -1
        finally:
            try:
                channel.close()
            except Exception:
                pass
        return RemoteResult(
            exit_code=int(exit_code),
            stdout=stdout_buf.decode("utf-8", errors="replace"),
            stderr=stderr_buf.decode("utf-8", errors="replace"),
            fingerprint=fingerprint,
            truncated=truncated,
        )


# ---------------------------------------------------------------- SFTP 文件操作
def read_file(target: RemoteTarget, path: str, *, max_bytes: int = 256 * 1024) -> bytes:
    """读取远端文件开头最多 ``max_bytes`` 字节；文件不存在抛 ``RemoteError``。"""
    max_bytes = max(0, int(max_bytes))
    if max_bytes == 0:
        return b""
    with _sftp(target) as sftp:
        try:
            remote = sftp.open(path, "rb")
        except Exception as exc:
            if _is_missing_error(exc):
                raise RemoteError(f"远端文件不存在：{path}") from exc
            raise _map_op_error(exc) from exc
        try:
            try:
                data = remote.read(max_bytes)
            except Exception as exc:
                raise _map_op_error(exc) from exc
            if isinstance(data, str):
                data = data.encode("utf-8", errors="replace")
            return data or b""
        finally:
            try:
                remote.close()
            except Exception:
                pass


def read_range(target: RemoteTarget, path: str, *, offset: int = 0, max_bytes: int = 64 * 1024) -> bytes:
    """从远端文件的 ``offset`` 处读取最多 ``max_bytes`` 字节；文件不存在返回 ``b""``。"""
    offset = max(0, int(offset))
    max_bytes = max(0, int(max_bytes))
    if max_bytes == 0:
        return b""
    with _sftp(target) as sftp:
        try:
            remote = sftp.open(path, "rb")
        except Exception as exc:
            if _is_missing_error(exc):
                return b""
            raise _map_op_error(exc) from exc
        try:
            try:
                if offset:
                    remote.seek(offset)
                data = remote.read(max_bytes)
            except Exception as exc:
                if _is_missing_error(exc):
                    return b""
                raise _map_op_error(exc) from exc
            if isinstance(data, str):
                data = data.encode("utf-8", errors="replace")
            return data or b""
        finally:
            try:
                remote.close()
            except Exception:
                pass


def write_file(target: RemoteTarget, path: str, data: bytes | str) -> None:
    """写入远端文件（覆盖）；父目录不存在时先用 ``run`` 执行 ``mkdir -p``。"""
    payload = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    parent = posixpath.dirname(path)
    if parent and parent not in (".", "/"):
        info = stat(target, parent)
        if not info or not info.get("is_dir"):
            res = run(target, "mkdir -p " + shlex.quote(parent))
            if res.exit_code != 0:
                detail = (res.stderr or res.stdout).strip()
                raise RemoteError(f"无法创建远端目录 {parent}：{detail or ('退出码 ' + str(res.exit_code))}")
    with _sftp(target) as sftp:
        try:
            with sftp.open(path, "wb") as remote:
                remote.write(payload)
        except Exception as exc:
            raise _map_op_error(exc) from exc


def stat(target: RemoteTarget, path: str) -> dict | None:
    """返回 ``{"is_dir", "size", "mtime"}``；不存在返回 None。"""
    with _sftp(target) as sftp:
        attrs = None
        try:
            attrs = sftp.stat(path)
        except Exception as exc:
            if _is_missing_error(exc):
                return None
            try:
                attrs = sftp.lstat(path)
            except Exception as exc2:
                if _is_missing_error(exc2):
                    return None
                raise _map_op_error(exc2) from exc2
    return {
        "is_dir": stat_mod.S_ISDIR(attrs.st_mode or 0),
        "size": int(attrs.st_size or 0),
        "mtime": float(attrs.st_mtime or 0.0),
    }


def listdir(target: RemoteTarget, path: str) -> list[dict]:
    """列出远端目录内容，返回按名称排序的 ``[{"name", "is_dir", "size"}]``；目录不存在抛 ``RemoteError``。"""
    with _sftp(target) as sftp:
        try:
            attrs = sftp.listdir_attr(path)
        except Exception as exc:
            if _is_missing_error(exc):
                raise RemoteError(f"远端目录不存在：{path}") from exc
            raise _map_op_error(exc) from exc
    items = [
        {
            "name": getattr(a, "filename", ""),
            "is_dir": stat_mod.S_ISDIR(getattr(a, "st_mode", 0) or 0),
            "size": int(getattr(a, "st_size", 0) or 0),
        }
        for a in attrs
    ]
    items.sort(key=lambda item: item["name"])
    return items


# ---------------------------------------------------------------- 环境探测
def _first_line(text: str) -> str:
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def _tail(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return "…" + text[-limit:]


# 探测 GPU：优先使用 PATH 中的 nvidia-smi；WSL 等非交互 SSH 会话的 PATH 可能不含
# /usr/lib/wsl/lib，因此兜底检查常见安装路径（仅当目标存在且可执行时才采用）。
# 命令必须兼容 POSIX sh（不使用 bash 专属语法），stdout 每行一条 nvidia-smi -L 文本。
_GPU_PROBE_CANDIDATES = ("/usr/lib/wsl/lib/nvidia-smi", "/usr/local/nvidia/bin/nvidia-smi")
_GPU_PROBE_COMMAND = (
    "SMI=$(command -v nvidia-smi 2>/dev/null || true); "
    'if [ -z "$SMI" ]; then '
    "for p in " + " ".join(_GPU_PROBE_CANDIDATES) + "; do "
    '[ -x "$p" ] && SMI="$p" && break; '
    "done; fi; "
    'if [ -n "$SMI" ]; then "$SMI" -L 2>/dev/null || true; fi'
)


def probe(target: RemoteTarget, *, remote_root: str, reference_dir: str, activate_cmd: str | None = None) -> dict:
    """探测远端训练环境，返回结构化结果（首次连接时 fingerprint 为实际主机指纹）。

    返回字段：fingerprint, hostname, os, python, cpu_count, gpus, disk_free, remote_root_writable,
    reference_dir_exists, activate_ok, activate_error。
    连接/认证/指纹错误直接向上抛出 RemoteError 子类；单条探测命令失败则对应字段留空/0/False。
    """
    info: dict = {
        "fingerprint": normalize_fingerprint(target.host_key_fp) if target.host_key_fp else "",
        "hostname": "",
        "os": "",
        "python": "",
        "cpu_count": 0,
        "gpus": [],
        "disk_free": "",
        "remote_root_writable": False,
        "reference_dir_exists": False,
        "activate_ok": True,
        "activate_error": "",
    }

    def _run(command: str, timeout: float = 15.0) -> RemoteResult:
        res = run(target, command, timeout=timeout)
        if res.fingerprint and not info["fingerprint"]:
            info["fingerprint"] = normalize_fingerprint(res.fingerprint)
        return res

    res = _run("uname -srm")
    if res.exit_code == 0:
        info["os"] = _first_line(res.stdout)

    res = _run("hostname 2>/dev/null || uname -n")
    if res.exit_code == 0:
        info["hostname"] = _first_line(res.stdout)

    res = _run(
        "(command -v python3 >/dev/null 2>&1 && python3 --version 2>&1) "
        "|| (command -v python >/dev/null 2>&1 && python --version 2>&1) "
        "|| echo 'python not found'"
    )
    py_text = _first_line(res.stdout) or _first_line(res.stderr)
    info["python"] = "" if "not found" in py_text.lower() else py_text

    res = _run("nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || grep -c ^processor /proc/cpuinfo 2>/dev/null || true")
    cpu_line = _first_line(res.stdout)
    try:
        info["cpu_count"] = max(0, int(cpu_line)) if cpu_line else 0
    except ValueError:
        info["cpu_count"] = 0

    res = _run(_GPU_PROBE_COMMAND)
    info["gpus"] = [line.strip() for line in (res.stdout or "").splitlines() if line.strip()]

    root = (remote_root or "").strip()
    if root:
        quoted_root = shlex.quote(root)
        res = _run(f"mkdir -p {quoted_root} && test -w {quoted_root}")
        info["remote_root_writable"] = res.exit_code == 0

    df_target = root or "/"
    res = _run(f"df -hP {shlex.quote(df_target)} 2>/dev/null | awk 'NR==2 {{print $4}}'")
    if res.exit_code == 0:
        info["disk_free"] = _first_line(res.stdout)

    ref = (reference_dir or "").strip()
    if ref:
        res = _run(f"test -d {shlex.quote(ref)}")
        info["reference_dir_exists"] = res.exit_code == 0

    cmd_text = (activate_cmd or "").strip()
    if cmd_text:
        res = _run(f"{cmd_text} && python --version", timeout=30.0)
        if res.exit_code == 0:
            info["activate_ok"] = True
            info["activate_error"] = ""
        else:
            info["activate_ok"] = False
            detail = _tail((res.stderr or "").strip() or (res.stdout or "").strip(), 400)
            info["activate_error"] = detail or f"激活命令返回退出码 {res.exit_code}"
    else:
        info["activate_ok"] = True
        info["activate_error"] = ""

    return info
