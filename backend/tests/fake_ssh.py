"""本地假 SSH/SFTP 服务器（基于 paramiko 服务端模式），用于 ``remote_ssh`` 真实传输层集成测试。

用法::

    from tests.fake_ssh import FakeSSHServer

    with FakeSSHServer(tmp_path / "remote") as srv:
        # srv.host == "127.0.0.1"，srv.port 为每次启动随机分配的临时端口
        # srv.username == "orbit"，srv.password == "orbit-test-pass"
        # 远端路径 = 本地 root 目录的 POSIX 形式绝对路径（Windows 下形如 C:/Users/.../remote/x）
        remote_file = srv.remote_path("sub", "a.txt")
        srv.add_user("orbit-key", pubkey=paramiko.RSAKey.generate(2048))
        fingerprint = srv.fingerprint  # "SHA256:..."

约定与行为：
- ``exec_request``：把命令交给本机 POSIX bash 执行 ``bash -c <command>``，cwd 为服务器独占临时目录，
  stdout / stderr 分别回传，结束后回传 exit status；客户端断开（通道关闭）或服务器 stop 时终止进程树。
- SFTP 子系统：远端路径映射到 ``root_dir`` 下的本地真实路径，拒绝任何逃出根目录的路径；
  支持 open/stat/lstat/list_folder/mkdir/remove/rename/rmdir/chattr 的最小集，读写按偏移随机访问。
- 所有后台线程均为 daemon；``stop()`` 关闭监听 socket、传输与子进程并 join 线程，避免测试挂起。
- 本机没有可用 bash 时（例如 Windows 上只有无法启动发行版的 WSL 存根），``find_bash()`` 返回 None；
  ``FakeSSHServer`` 仍可构造与启动（exec 请求会立即返回 127），测试 fixture 应据此 ``pytest.skip``。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from functools import lru_cache
from pathlib import Path

import paramiko
from paramiko.sftp import SFTP_FAILURE, SFTP_OK, SFTP_OP_UNSUPPORTED, SFTP_PERMISSION_DENIED

DEFAULT_USERNAME = "orbit"
DEFAULT_PASSWORD = "orbit-test-pass"


@lru_cache(maxsize=1)
def find_bash() -> str | None:
    """返回本机能实际执行 ``bash -c "exit 0"`` 的 POSIX bash 路径；找不到返回 None。

    Windows 上优先 Git for Windows 自带的 bash；``C:\\Windows\\System32\\bash.exe`` 是 WSL 存根，
    未安装发行版时会直接失败，因此候选路径都必须经过实际执行验证。
    """
    candidates: list[str] = []
    override = os.environ.get("ORBIT_TEST_BASH")
    if override:
        candidates.append(override)
    if os.name == "nt":
        candidates += [
            r"C:\Program Files\Git\bin\bash.exe",
            r"C:\Program Files\Git\usr\bin\bash.exe",
            r"C:\Program Files (x86)\Git\bin\bash.exe",
            r"C:\Program Files (x86)\Git\usr\bin\bash.exe",
        ]
    which = shutil.which("bash")
    if which:
        candidates.append(which)
    if os.name != "nt":
        candidates += ["/bin/bash", "/usr/bin/bash", "/usr/local/bin/bash"]
    seen: set[str] = set()
    for candidate in candidates:
        if not candidate or not os.path.isfile(candidate):
            continue
        key = os.path.normcase(os.path.abspath(candidate))
        if key in seen:
            continue
        seen.add(key)
        try:
            result = subprocess.run(
                [candidate, "-c", "exit 0"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode == 0:
            return candidate
    return None


def bash_available() -> bool:
    return find_bash() is not None


def _sftp_err(exc: OSError) -> int:
    err = getattr(exc, "errno", None)
    if not err:
        return SFTP_FAILURE
    return paramiko.SFTPServer.convert_errno(err)


def _to_posix(path: str | os.PathLike[str]) -> str:
    return str(path).replace("\\", "/")


def _public_key_bytes(item) -> bytes | None:
    """把 paramiko.PKey / OpenSSH 公钥行 / 公钥 base64 统一成 ``key.asbytes()`` 形式。"""
    if isinstance(item, paramiko.PKey):
        try:
            return item.asbytes()
        except Exception:
            return None
    if isinstance(item, bytes):
        text = item.decode("utf-8", errors="replace")
    elif isinstance(item, str):
        text = item
    else:
        return None
    parts = text.strip().split()
    if not parts:
        return None
    blob = parts[1] if len(parts) >= 2 else parts[0]
    try:
        return base64.b64decode(blob, validate=True)
    except Exception:
        return None


def _key_fingerprint(key: paramiko.PKey) -> str:
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


class _FakeSFTPHandle(paramiko.SFTPHandle):
    def stat(self):
        fobj = getattr(self, "readfile", None) or getattr(self, "writefile", None)
        if fobj is None:
            return SFTP_OP_UNSUPPORTED
        try:
            return paramiko.SFTPAttributes.from_stat(os.fstat(fobj.fileno()))
        except OSError as exc:
            return _sftp_err(exc)


class _FakeSFTPInterface(paramiko.SFTPServerInterface):
    """把 SFTP 请求映射到 ``server.root_dir`` 下的本地文件系统（禁止逃出根目录）。"""

    def __init__(self, server, *args, **kwargs):
        super().__init__(server, *args, **kwargs)
        self.root = Path(server.root_dir).resolve()

    # -- 路径映射 ---------------------------------------------------------------
    def _local(self, path: str) -> Path | None:
        raw = str(path or "")
        if raw in ("", "."):
            return self.root
        candidate = raw.replace("/", os.sep)
        if not os.path.isabs(candidate):
            candidate = os.path.join(str(self.root), candidate)
        try:
            real = os.path.realpath(candidate)
            root_real = os.path.realpath(str(self.root))
            real_n = os.path.normcase(real)
            root_n = os.path.normcase(root_real)
            if real_n != root_n and not real_n.startswith(root_n + os.sep):
                return None
        except (OSError, ValueError):
            return None
        return Path(real)

    def canonicalize(self, path):
        local = self._local(path)
        return _to_posix(local if local is not None else self.root)

    # -- SFTPServerInterface 最小集 ---------------------------------------------
    def session_started(self):
        pass

    def session_ended(self):
        pass

    def stat(self, path):
        local = self._local(path)
        if local is None:
            return SFTP_PERMISSION_DENIED
        try:
            st = os.stat(local)
        except OSError as exc:
            return _sftp_err(exc)
        return paramiko.SFTPAttributes.from_stat(st)

    def lstat(self, path):
        local = self._local(path)
        if local is None:
            return SFTP_PERMISSION_DENIED
        try:
            st = os.lstat(local)
        except OSError as exc:
            return _sftp_err(exc)
        return paramiko.SFTPAttributes.from_stat(st)

    def list_folder(self, path):
        local = self._local(path)
        if local is None:
            return SFTP_PERMISSION_DENIED
        try:
            names = os.listdir(local)
        except OSError as exc:
            return _sftp_err(exc)
        entries = []
        for name in names:
            try:
                st = os.lstat(local / name)
            except OSError:
                continue
            entries.append(paramiko.SFTPAttributes.from_stat(st, filename=name))
        return entries

    def open(self, path, flags, attr):
        local = self._local(path)
        if local is None:
            return SFTP_PERMISSION_DENIED
        try:
            fd = os.open(str(local), flags, 0o666)
        except OSError as exc:
            return _sftp_err(exc)
        writable = bool(flags & (os.O_WRONLY | os.O_RDWR))
        try:
            fobj = os.fdopen(fd, "r+b" if writable else "rb", buffering=0)
        except OSError as exc:
            try:
                os.close(fd)
            except OSError:
                pass
            return _sftp_err(exc)
        handle = _FakeSFTPHandle(flags)
        handle.readfile = fobj
        if writable:
            handle.writefile = fobj
        return handle

    def remove(self, path):
        local = self._local(path)
        if local is None:
            return SFTP_PERMISSION_DENIED
        try:
            os.remove(local)
        except OSError as exc:
            return _sftp_err(exc)
        return SFTP_OK

    def rename(self, oldpath, newpath):
        old_local = self._local(oldpath)
        new_local = self._local(newpath)
        if old_local is None or new_local is None:
            return SFTP_PERMISSION_DENIED
        if os.path.exists(new_local):
            return SFTP_FAILURE
        try:
            os.rename(old_local, new_local)
        except OSError as exc:
            return _sftp_err(exc)
        return SFTP_OK

    def posix_rename(self, oldpath, newpath):
        old_local = self._local(oldpath)
        new_local = self._local(newpath)
        if old_local is None or new_local is None:
            return SFTP_PERMISSION_DENIED
        try:
            os.replace(old_local, new_local)
        except OSError as exc:
            return _sftp_err(exc)
        return SFTP_OK

    def mkdir(self, path, attr):
        local = self._local(path)
        if local is None:
            return SFTP_PERMISSION_DENIED
        mode = int(getattr(attr, "st_mode", 0) or 0) | 0o700
        try:
            os.mkdir(local, mode)
        except OSError as exc:
            return _sftp_err(exc)
        return SFTP_OK

    def rmdir(self, path):
        local = self._local(path)
        if local is None:
            return SFTP_PERMISSION_DENIED
        try:
            os.rmdir(local)
        except OSError as exc:
            return _sftp_err(exc)
        return SFTP_OK

    def chattr(self, path, attr):
        local = self._local(path)
        if local is None:
            return SFTP_PERMISSION_DENIED
        try:
            paramiko.SFTPServer.set_file_attr(str(local), attr)
        except OSError as exc:
            return _sftp_err(exc)
        return SFTP_OK

    def readlink(self, path):
        return SFTP_OP_UNSUPPORTED

    def symlink(self, target_path, path):
        return SFTP_OP_UNSUPPORTED


class _FakeServerInterface(paramiko.ServerInterface):
    """SSH 认证 + 会话通道请求；exec 交给控制器在独立线程中运行本机 bash。"""

    def __init__(self, controller: "FakeSSHServer"):
        self.controller = controller

    @property
    def root_dir(self) -> str:
        return str(self.controller.root)

    def check_channel_request(self, kind, chanid):
        if kind == "session":
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def get_allowed_auths(self, username):
        user = self.controller._get_user(username)
        methods: list[str] = []
        if user is not None:
            if user.get("password") is not None:
                methods.append("password")
            if user.get("pubkeys"):
                methods.append("publickey")
        return ",".join(methods) if methods else "password"

    def check_auth_password(self, username, password):
        user = self.controller._get_user(username)
        if user is None or user.get("password") is None:
            return paramiko.AUTH_FAILED
        if hmac.compare_digest(str(password or ""), str(user["password"])):
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def check_auth_publickey(self, username, key):
        user = self.controller._get_user(username)
        if user is None or not user.get("pubkeys"):
            return paramiko.AUTH_FAILED
        try:
            presented = key.asbytes()
        except Exception:
            return paramiko.AUTH_FAILED
        for accepted in user["pubkeys"]:
            if hmac.compare_digest(accepted, presented):
                return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def check_channel_exec_request(self, channel, command):
        if isinstance(command, bytes):
            command = command.decode("utf-8", errors="replace")
        self.controller._start_exec(channel, str(command))
        return True

    def check_channel_pty_request(self, channel, term, width, height, pixelwidth, pixelheight, modes):
        return False

    def check_channel_shell_request(self, channel):
        return False


class FakeSSHServer:
    """本地 127.0.0.1 临时端口的假 SSH/SFTP 服务器，支持上下文管理器。"""

    def __init__(
        self,
        root_dir: str | os.PathLike[str],
        *,
        host: str = "127.0.0.1",
        username: str = DEFAULT_USERNAME,
        password: str = DEFAULT_PASSWORD,
        bash: str | None = None,
        cwd: str | os.PathLike[str] | None = None,
        host_key: paramiko.PKey | None = None,
    ) -> None:
        self.root = Path(root_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.host = host
        self.port = 0
        self.username = username
        self.password = password
        self.bash = bash if bash is not None else find_bash()
        self._own_cwd = cwd is None
        if cwd is None:
            self.work_dir = Path(tempfile.mkdtemp(prefix="fake-ssh-cwd-")).resolve()
        else:
            self.work_dir = Path(cwd).resolve()
            self.work_dir.mkdir(parents=True, exist_ok=True)
        self._host_key: paramiko.PKey = host_key or paramiko.RSAKey.generate(2048)
        self._users: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._sock: socket.socket | None = None
        self._accept_thread: threading.Thread | None = None
        self._transports: list[paramiko.Transport] = []
        self._channels: list[paramiko.Channel] = []
        self._threads: list[threading.Thread] = []
        self._active_procs: set[subprocess.Popen] = set()
        self._started = False
        self.add_user(username, password=password)

    # -- 属性与用户管理 ---------------------------------------------------------
    @property
    def fingerprint(self) -> str:
        return _key_fingerprint(self._host_key)

    def remote_path(self, *parts: str) -> str:
        """把 root 下的相对片段拼成远端 POSIX 绝对路径（如 ``C:/.../remote/sub/a.txt``）。"""
        base = _to_posix(self.root).rstrip("/")
        if base.endswith(":"):
            base += "/"
        cleaned = [str(part).strip("/\\") for part in parts if str(part).strip("/\\")]
        if not cleaned:
            return base
        return base + "/" + "/".join(cleaned)

    def add_user(self, username: str, *, password: str | None = None, pubkey=None) -> None:
        """新增/更新用户。``pubkey`` 可为 paramiko.PKey、OpenSSH 公钥行、公钥 base64 或其列表。"""
        items = list(pubkey) if isinstance(pubkey, (list, tuple, set)) else ([pubkey] if pubkey is not None else [])
        keys: list[bytes] = []
        for item in items:
            blob = _public_key_bytes(item)
            if blob is None:
                raise ValueError(f"无法识别的公钥：{item!r}")
            keys.append(blob)
        with self._lock:
            self._users[username] = {"password": password, "pubkeys": keys}

    def _get_user(self, username: str) -> dict | None:
        with self._lock:
            user = self._users.get(username)
            if user is None:
                return None
            return {"password": user.get("password"), "pubkeys": list(user.get("pubkeys") or [])}

    def active_process_count(self) -> int:
        with self._lock:
            return len(self._active_procs)

    # -- 生命周期 ---------------------------------------------------------------
    def start(self) -> "FakeSSHServer":
        if self._started:
            return self
        self._stop_event.clear()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, 0))
        sock.listen(16)
        sock.settimeout(0.2)
        self._sock = sock
        self.port = int(sock.getsockname()[1])
        self._accept_thread = threading.Thread(target=self._serve, name="fake-ssh-accept", daemon=True)
        self._accept_thread.start()
        self._started = True
        return self

    def stop(self) -> None:
        self._stop_event.set()
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        with self._lock:
            transports = list(self._transports)
            channels = list(self._channels)
            procs = list(self._active_procs)
            threads = list(self._threads)
            accept_thread = self._accept_thread
        if accept_thread is not None:
            threads.append(accept_thread)
        for channel in channels:
            try:
                channel.close()
            except Exception:
                pass
        for transport in transports:
            try:
                transport.close()
            except Exception:
                pass
        for proc in procs:
            self._terminate_proc(proc)
        current = threading.current_thread()
        for thread in threads:
            if thread is not current and thread.is_alive():
                thread.join(timeout=5.0)
        if self._own_cwd:
            shutil.rmtree(self.work_dir, ignore_errors=True)
        self._started = False
        self.port = 0

    def __enter__(self) -> "FakeSSHServer":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()

    # -- 线程调度 ---------------------------------------------------------------
    def _register_thread(self, thread: threading.Thread) -> None:
        with self._lock:
            self._threads = [t for t in self._threads if t.is_alive()]
            self._threads.append(thread)

    def _serve(self) -> None:
        while not self._stop_event.is_set():
            sock = self._sock
            if sock is None:
                break
            try:
                conn, _addr = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            thread = threading.Thread(target=self._handle_client, args=(conn,), name="fake-ssh-client", daemon=True)
            self._register_thread(thread)
            thread.start()

    def _handle_client(self, conn: socket.socket) -> None:
        transport: paramiko.Transport | None = None
        try:
            transport = paramiko.Transport(conn)
            transport.add_server_key(self._host_key)
            transport.set_subsystem_handler("sftp", paramiko.SFTPServer, _FakeSFTPInterface)
            server = _FakeServerInterface(self)
            try:
                transport.start_server(server=server)
            except (paramiko.SSHException, EOFError, OSError):
                return
            with self._lock:
                self._transports.append(transport)
            while not self._stop_event.is_set() and transport.is_active():
                try:
                    channel = transport.accept(0.2)
                except Exception:
                    break
                if channel is not None:
                    with self._lock:
                        self._channels.append(channel)
        finally:
            if transport is not None:
                try:
                    transport.close()
                except Exception:
                    pass
                with self._lock:
                    if transport in self._transports:
                        self._transports.remove(transport)
            try:
                conn.close()
            except OSError:
                pass

    # -- exec 请求 --------------------------------------------------------------
    def _start_exec(self, channel: paramiko.Channel, command: str) -> None:
        with self._lock:
            self._channels.append(channel)
        thread = threading.Thread(
            target=self._handle_exec, args=(channel, command), name="fake-ssh-exec", daemon=True
        )
        self._register_thread(thread)
        thread.start()

    def _bash_env(self) -> dict[str, str]:
        env = os.environ.copy()
        path_entries: list[str] = []
        if self.bash:
            bash_dir = os.path.dirname(os.path.abspath(self.bash))
            path_entries.append(bash_dir)
            usr_bin = os.path.join(os.path.dirname(bash_dir), "usr", "bin")
            if os.path.isdir(usr_bin):
                path_entries.append(usr_bin)
        current = env.get("PATH", "")
        if current:
            path_entries.append(current)
        env["PATH"] = os.pathsep.join(path_entries)
        return env

    def _handle_exec(self, channel: paramiko.Channel, command: str) -> None:
        proc: subprocess.Popen | None = None
        readers: list[threading.Thread] = []
        rc = 1
        try:
            if not self.bash:
                self._channel_write(channel, "fake_ssh: 本机没有可用的 bash\n".encode(), stderr=True)
                rc = 127
                return
            popen_kwargs: dict = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "cwd": str(self.work_dir),
                "env": self._bash_env(),
            }
            if os.name == "nt":
                popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            else:
                popen_kwargs["start_new_session"] = True
            try:
                proc = subprocess.Popen([self.bash, "-c", command], **popen_kwargs)
            except OSError as exc:
                self._channel_write(channel, f"fake_ssh: 无法启动 bash：{exc}\n".encode("utf-8"), stderr=True)
                rc = 127
                return
            with self._lock:
                self._active_procs.add(proc)
            readers = [
                threading.Thread(target=self._pump_stream, args=(proc.stdout, channel, False), daemon=True),
                threading.Thread(target=self._pump_stream, args=(proc.stderr, channel, True), daemon=True),
            ]
            for reader in readers:
                reader.start()
            while proc.poll() is None:
                if self._stop_event.is_set() or self._channel_gone(channel):
                    self._terminate_proc(proc)
                    break
                time.sleep(0.02)
            try:
                rc = int(proc.wait(timeout=5.0))
            except subprocess.TimeoutExpired:
                self._terminate_proc(proc)
                try:
                    rc = int(proc.wait(timeout=5.0))
                except Exception:
                    rc = -1
            for reader in readers:
                reader.join(timeout=5.0)
        finally:
            if proc is not None:
                if proc.poll() is None:
                    self._terminate_proc(proc)
                with self._lock:
                    self._active_procs.discard(proc)
                for stream in (proc.stdout, proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass
            try:
                if not getattr(channel, "closed", False):
                    channel.send_exit_status(rc if rc >= 0 else 1)
            except Exception:
                pass
            try:
                channel.close()
            except Exception:
                pass

    @staticmethod
    def _pump_stream(stream, channel: paramiko.Channel, stderr: bool) -> None:
        if stream is None:
            return
        try:
            while True:
                try:
                    data = stream.read(32768)
                except (OSError, ValueError):
                    break
                if not data:
                    break
                if not FakeSSHServer._channel_write(channel, data, stderr=stderr):
                    break
        finally:
            try:
                stream.close()
            except Exception:
                pass

    @staticmethod
    def _channel_write(channel: paramiko.Channel, data: bytes, *, stderr: bool = False) -> bool:
        pos = 0
        total = len(data)
        while pos < total:
            if getattr(channel, "closed", False):
                return False
            chunk = data[pos : pos + 32768]
            try:
                sent = channel.send_stderr(chunk) if stderr else channel.send(chunk)
            except Exception:
                return False
            if sent <= 0:
                return False
            pos += sent
        return True

    @staticmethod
    def _channel_gone(channel) -> bool:
        if getattr(channel, "closed", False):
            return True
        transport = channel.get_transport()
        return transport is None or not transport.is_active()

    @staticmethod
    def _terminate_proc(proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass
            if proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except (OSError, ProcessLookupError):
                try:
                    proc.terminate()
                except OSError:
                    pass
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass


__all__ = [
    "DEFAULT_PASSWORD",
    "DEFAULT_USERNAME",
    "FakeSSHServer",
    "bash_available",
    "find_bash",
]
