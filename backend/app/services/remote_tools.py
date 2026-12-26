"""远端（SSH 训练机）文件与命令工具：供执行者 Agent 与草稿对话在真实模式下调用。

与 ``agent.py`` 中的本地文件工具保持相同的输入参数约定与 ``(ok, summary, body)`` 返回格式，
但所有路径校验与读写都通过 ``remote_ssh`` 在远端执行，不对远端路径调用本地 ``Path`` 方法。

约定：
- ``RemoteScope.target`` 是 ``remote_ssh.RemoteTarget``；
- ``read_roots`` / ``write_roots`` 是远端绝对路径根列表，路径经 ``posixpath.normpath`` 规范化后
  必须落在对应根内，拒绝 ``..`` 越界；
- 所有函数捕获远端异常并转成 ``(False, 中文说明, "")``，不向上抛异常中断 Agent 对话。
"""

from __future__ import annotations

import fnmatch
import posixpath
import re
import shlex
import time

from app.services import remote_ssh
from app.services.context import TOOL_OUTPUT_SUPPRESSED

WORKSPACE_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".idea", ".vscode"}
MAX_FILE_BYTES = 512 * 1024
MAX_READ_LINES = 200
MAX_TOOL_OUTPUT = 16000
MAX_WRITE_BYTES = 256 * 1024
MAX_LIST_ITEMS = 200
MAX_SEARCH_MATCHES = 50
MAX_SEARCH_LINES = 80
BASH_DEFAULT_TIMEOUT = 30
BASH_MAX_TIMEOUT = 120

_MISSING_MARK = "__ORBIT_PATH_MISSING__"


def _err_text(exc: Exception) -> str:
    return str(exc).strip() or exc.__class__.__name__


def _norm_root(value) -> str:
    text = str(value or "").strip().replace("\\", "/")
    if not text:
        return ""
    return posixpath.normpath(text)


def _within(path: str, root: str) -> bool:
    if not root:
        return False
    if root == "/":
        return path.startswith("/")
    return path == root or path.startswith(root + "/")


class RemoteScope:
    """远端文件工具可访问的范围：读根目录、写根目录、相对路径基准目录与环境激活命令。"""

    def __init__(
        self,
        target: remote_ssh.RemoteTarget,
        read_roots: list[str] | None = None,
        write_roots: list[str] | None = None,
        base: str | None = None,
        activate_cmd: str | None = None,
    ):
        self.target = target
        self.read_roots: list[str] = []
        for root in read_roots or []:
            norm = _norm_root(root)
            if norm and norm not in self.read_roots:
                self.read_roots.append(norm)
        self.write_roots: list[str] = []
        for root in write_roots or []:
            norm = _norm_root(root)
            if norm and norm not in self.write_roots:
                self.write_roots.append(norm)
        base_norm = _norm_root(base) if base else ""
        if not base_norm:
            base_norm = self.write_roots[0] if self.write_roots else (self.read_roots[0] if self.read_roots else "")
        self.base = base_norm
        self.activate_cmd = (activate_cmd or "").strip() or None


def _resolve_path(scope: RemoteScope, rel: str, *, write: bool = False) -> str:
    """把相对 base 的路径或绝对路径解析为规范化远端路径，并校验是否在允许的根内。"""
    roots = scope.write_roots if write else scope.read_roots
    raw = str(rel or "").strip().replace("\\", "/")
    if not raw or raw in (".", "./"):
        if scope.base:
            target = scope.base
        elif roots:
            target = roots[0]
        else:
            raise ValueError("未创建实验工作目录" if write else "未配置训练工程目录")
    else:
        if raw.startswith("~"):
            raise ValueError("路径无效：不支持 ~ 路径，请使用完整路径")
        if raw.startswith("/"):
            target = raw
        else:
            if not scope.base:
                raise ValueError(
                    "未创建实验工作目录" if write else "未配置训练工程目录，请使用完整路径"
                )
            target = posixpath.join(scope.base, raw)
        target = posixpath.normpath(target)
    for root in roots:
        if _within(target, root):
            return target
    if write:
        for root in scope.read_roots:
            if _within(target, root):
                raise ValueError("该目录是只读参考（训练工程目录或其他实验工作目录），不能修改；请写入本实验工作目录")
        raise ValueError("只能修改实验工作目录内的文件")
    raise ValueError("路径超出允许范围：只能访问参考训练工程目录或实验工作目录内的路径")


def _clip_output(text: str, limit: int = MAX_TOOL_OUTPUT) -> str:
    """按字符上限截断工具输出；limit<=0 表示上下文剩余窗口已耗尽，直接抑制输出。"""
    limit = MAX_TOOL_OUTPUT if limit is None else int(limit)
    if limit <= 0:
        return TOOL_OUTPUT_SUPPRESSED
    if len(text) <= limit:
        return text
    head = limit // 2
    tail = max(0, limit - head - 40)
    return text[:head] + "\n…（输出过长，中间已截断）…\n" + (text[-tail:] if tail else "")


def _combine_output(out: str, err: str) -> str:
    parts: list[str] = []
    if (out or "").strip():
        parts.append(out.rstrip())
    if (err or "").strip():
        parts.append(("[stderr]\n" if parts else "") + err.rstrip())
    return "\n".join(parts)


# ---------------------------------------------------------------- 文件工具
def list_files(scope: RemoteScope, args: dict) -> tuple[bool, str, str]:
    rel = str(args.get("path") or ".")
    pattern = str(args.get("pattern") or "").strip().lower()
    try:
        target = _resolve_path(scope, rel)
    except ValueError as exc:
        return False, f"列出目录失败：{exc}", ""
    try:
        items = remote_ssh.listdir(scope.target, target)
    except remote_ssh.RemoteError as exc:
        msg = _err_text(exc)
        if "不存在" in msg:
            return False, f"目录不存在：{rel}", ""
        if "not a directory" in msg.lower():
            return False, f"不是目录：{rel}", ""
        return False, f"读取目录失败：{msg}", ""
    except Exception as exc:  # noqa: BLE001
        return False, f"读取目录失败：{_err_text(exc)}", ""
    entries: list[str] = []
    try:
        children = sorted(
            items or [],
            key=lambda it: (not bool(it.get("is_dir")), str(it.get("name") or "").lower()),
        )
    except Exception as exc:  # noqa: BLE001
        return False, f"读取目录失败：{_err_text(exc)}", ""
    for item in children:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if not name or name in WORKSPACE_SKIP_DIRS:
            continue
        if item.get("is_dir"):
            entries.append(name + "/")
        else:
            if pattern and not fnmatch.fnmatch(name.lower(), pattern):
                continue
            entries.append(f"{name} ({int(item.get('size') or 0)} bytes)")
        if len(entries) >= MAX_LIST_ITEMS:
            entries.append(f"…（仅显示前 {MAX_LIST_ITEMS} 项）")
            break
    shown = "." if rel in ("", ".", "./") else rel
    if not entries:
        return True, f"目录为空：{shown}", "（空目录）"
    return True, f"列出 {shown}：{len(entries)} 项", "\n".join(entries)


def read_file(scope: RemoteScope, args: dict, *, limit: int = MAX_TOOL_OUTPUT) -> tuple[bool, str, str]:
    rel = str(args.get("path") or "").strip()
    if not rel:
        return False, "缺少文件路径", ""
    try:
        target = _resolve_path(scope, rel)
    except ValueError as exc:
        return False, f"读取失败：{exc}", ""
    try:
        data = remote_ssh.read_file(scope.target, target, max_bytes=MAX_FILE_BYTES + 1)
    except remote_ssh.RemoteError as exc:
        msg = _err_text(exc)
        if "不存在" in msg or "is a directory" in msg.lower():
            return False, f"文件不存在：{rel}", ""
        return False, f"读取失败：{msg}", ""
    except Exception as exc:  # noqa: BLE001
        return False, f"读取失败：{_err_text(exc)}", ""
    if b"\x00" in data[:4096]:
        return False, f"{rel} 是二进制文件，无法读取", ""
    truncated = len(data) > MAX_FILE_BYTES
    lines = data[:MAX_FILE_BYTES].decode("utf-8", errors="replace").splitlines()
    total = len(lines)
    try:
        start = max(1, int(args.get("start_line"))) if args.get("start_line") is not None else 1
    except Exception:  # noqa: BLE001
        start = 1
    try:
        end = int(args.get("end_line")) if args.get("end_line") is not None else start + MAX_READ_LINES - 1
    except Exception:  # noqa: BLE001
        end = start + MAX_READ_LINES - 1
    end = max(start, min(total, end, start + MAX_READ_LINES - 1))
    selected = lines[start - 1:end]
    body = "\n".join(f"{start + i}: {line}" for i, line in enumerate(selected))
    limit = MAX_TOOL_OUTPUT if limit is None else int(limit)
    if limit <= 0:
        body = TOOL_OUTPUT_SUPPRESSED
    elif len(body) > limit:
        body = body[:limit] + "\n…（内容过长，已截断）"
    note = f"读取 {rel} 第 {start}-{end} 行（共 {total} 行" + ("，文件较大仅读取前 512KB" if truncated else "") + "）"
    return True, note, body or "（空文件）"


def search_files(scope: RemoteScope, args: dict, *, limit: int = MAX_TOOL_OUTPUT) -> tuple[bool, str, str]:
    query = str(args.get("query") or "").strip()
    if not query:
        return False, "缺少搜索关键词", ""
    rel = str(args.get("path") or ".")
    pattern = str(args.get("pattern") or "").strip()
    try:
        target = _resolve_path(scope, rel)
    except ValueError as exc:
        return False, f"搜索失败：{exc}", ""
    prune_names = " -o ".join(f"-name {shlex.quote(name)}" for name in sorted(WORKSPACE_SKIP_DIRS))
    name_filter = f" -iname {shlex.quote(pattern)}" if pattern else ""
    find_expr = (
        f"find . \\( -type d \\( {prune_names} \\) -prune \\) -o "
        f"\\( -type f{name_filter} -size -513k -print0 \\)"
    )
    q_query = shlex.quote(query)
    grep_pipe = f"xargs -0 -r grep -HInIiF -- {q_query} 2>/dev/null | head -n {MAX_SEARCH_LINES}"
    q_target = shlex.quote(target)
    script = "\n".join([
        f"if [ ! -e {q_target} ]; then echo {shlex.quote(_MISSING_MARK)}; exit 0; fi",
        f"if [ -d {q_target} ]; then cd {q_target} && {find_expr} | {grep_pipe}; "
        f"else grep -HInIiF -- {q_query} {q_target} 2>/dev/null | head -n {MAX_SEARCH_LINES}; fi",
    ])
    try:
        res = remote_ssh.run(scope.target, script, timeout=30.0, max_output=200_000)
    except remote_ssh.RemoteError as exc:
        return False, f"搜索失败：{_err_text(exc)}", ""
    except Exception as exc:  # noqa: BLE001
        return False, f"搜索失败：{_err_text(exc)}", ""
    stdout = res.stdout or ""
    if _MISSING_MARK in stdout:
        return False, f"路径不存在：{rel}", ""
    results: list[str] = []
    for line in stdout.splitlines():
        match = re.match(r"^(.*?):(\d+):(.*)$", line)
        if not match:
            continue
        raw_path, lineno, text = match.group(1), match.group(2), match.group(3)
        if raw_path.startswith("./"):
            abs_path = posixpath.normpath(posixpath.join(target, raw_path[2:]))
        elif raw_path.startswith("/"):
            abs_path = posixpath.normpath(raw_path)
        else:
            abs_path = posixpath.normpath(posixpath.join(target, raw_path))
        shown = abs_path
        for root in scope.read_roots:
            if _within(abs_path, root):
                shown = posixpath.relpath(abs_path, root)
                break
        results.append(f"{shown}:{lineno}: {text.strip()[:200]}")
        if len(results) >= MAX_SEARCH_MATCHES:
            break
    if not results:
        return True, f"未找到包含「{query}」的内容", ""
    body = "\n".join(results)
    limit = MAX_TOOL_OUTPUT if limit is None else int(limit)
    if limit <= 0:
        body = TOOL_OUTPUT_SUPPRESSED
    elif len(body) > limit:
        body = body[:limit] + "\n…（内容过长，已截断）…"
    return True, f"找到 {len(results)} 处匹配", body


def write_file(scope: RemoteScope, args: dict) -> tuple[bool, str, str]:
    rel = str(args.get("path") or "").strip()
    if not rel:
        return False, "缺少文件路径", ""
    content = args.get("content")
    if content is None:
        return False, "缺少文件内容 content", ""
    content = str(content)
    if len(content.encode("utf-8")) > MAX_WRITE_BYTES:
        return False, f"文件内容过大（上限 {MAX_WRITE_BYTES // 1024} KB）", ""
    try:
        target = _resolve_path(scope, rel, write=True)
    except ValueError as exc:
        return False, f"写入失败：{exc}", ""
    existed = False
    try:
        info = remote_ssh.stat(scope.target, target)
        if info:
            if info.get("is_dir"):
                return False, f"目标是目录：{rel}", ""
            existed = True
    except Exception:  # noqa: BLE001
        existed = False
    try:
        remote_ssh.write_file(scope.target, target, content)
    except remote_ssh.RemoteError as exc:
        return False, f"写入失败：{_err_text(exc)}", ""
    except Exception as exc:  # noqa: BLE001
        return False, f"写入失败：{_err_text(exc)}", ""
    return True, f"{'更新' if existed else '新建'} {rel}（{len(content.splitlines())} 行）", ""


def edit_file(scope: RemoteScope, args: dict) -> tuple[bool, str, str]:
    rel = str(args.get("path") or "").strip()
    old = args.get("old_string")
    new = args.get("new_string")
    if not rel:
        return False, "缺少文件路径", ""
    if not isinstance(old, str) or not old:
        return False, "缺少要替换的原文本 old_string", ""
    if not isinstance(new, str):
        return False, "缺少替换后的新文本 new_string", ""
    if old == new:
        return False, "old_string 与 new_string 相同，无需修改", ""
    try:
        target = _resolve_path(scope, rel, write=True)
    except ValueError as exc:
        return False, f"修改失败：{exc}", ""
    try:
        data = remote_ssh.read_file(scope.target, target, max_bytes=MAX_FILE_BYTES + 1)
    except remote_ssh.RemoteError as exc:
        msg = _err_text(exc)
        if "不存在" in msg or "is a directory" in msg.lower():
            return False, f"文件不存在：{rel}", ""
        return False, f"读取失败：{msg}", ""
    except Exception as exc:  # noqa: BLE001
        return False, f"读取失败：{_err_text(exc)}", ""
    if len(data) > MAX_FILE_BYTES:
        return False, f"文件过大（超过 {MAX_FILE_BYTES // 1024} KB），无法用 edit_file 修改，请改用 write_file", ""
    if b"\x00" in data[:4096]:
        return False, f"{rel} 是二进制文件，无法修改", ""
    text = data.decode("utf-8", errors="replace")
    count = text.count(old)
    if count == 0:
        return False, f"在 {rel} 中未找到要替换的文本（请确认内容与缩进完全一致）", ""
    replace_all = bool(args.get("replace_all"))
    if count > 1 and not replace_all:
        return False, f"在 {rel} 中找到 {count} 处匹配，请提供更长的上下文使其唯一，或设置 replace_all=true", ""
    updated = text.replace(old, new) if replace_all else text.replace(old, new, 1)
    try:
        remote_ssh.write_file(scope.target, target, updated)
    except remote_ssh.RemoteError as exc:
        return False, f"写入失败：{_err_text(exc)}", ""
    except Exception as exc:  # noqa: BLE001
        return False, f"写入失败：{_err_text(exc)}", ""
    return True, f"修改 {rel}：替换 {count if replace_all else 1} 处", ""


def run_bash(scope: RemoteScope, args: dict, *, limit: int = MAX_TOOL_OUTPUT) -> tuple[bool, str, str]:
    """在远端训练机执行 shell 命令（bash -c，前置环境激活命令）；默认工作目录为 base。"""
    command = str(args.get("command") or "").strip()
    if not command:
        return False, "缺少命令 command", ""
    timeout = BASH_DEFAULT_TIMEOUT
    if args.get("timeout_seconds") is not None:
        try:
            timeout = int(args["timeout_seconds"])
        except Exception:  # noqa: BLE001
            timeout = BASH_DEFAULT_TIMEOUT
    timeout = max(1, min(BASH_MAX_TIMEOUT, timeout))
    raw_cwd = str(args.get("cwd") or "").strip()
    try:
        if raw_cwd:
            cwd = _resolve_path(scope, raw_cwd, write=bool(scope.write_roots))
        else:
            if not scope.base:
                return False, "未配置工作目录", ""
            cwd = scope.base
            roots = scope.write_roots or scope.read_roots
            if roots and not any(_within(cwd, root) for root in roots):
                return False, "工作目录超出允许范围：只能修改实验工作目录内的文件", ""
    except ValueError as exc:
        return False, f"工作目录无效：{exc}", ""
    lines: list[str] = []
    if scope.activate_cmd:
        lines.append(scope.activate_cmd)
    lines.append(f"cd {shlex.quote(cwd)} || exit 97")
    lines.append("export PYTHONIOENCODING=utf-8 PYTHONUTF8=1")
    lines.append(command)
    script = "\n".join(lines)
    started = time.perf_counter()
    try:
        res = remote_ssh.run(scope.target, script, timeout=float(timeout), max_output=200_000)
    except remote_ssh.RemoteTimeoutError:
        return False, f"命令执行超时（{timeout} 秒），已中止", ""
    except remote_ssh.RemoteError as exc:
        return False, f"命令执行失败：{_err_text(exc)}", ""
    except Exception as exc:  # noqa: BLE001
        return False, f"命令执行失败：{_err_text(exc)}", ""
    elapsed = time.perf_counter() - started
    if res.exit_code == 97:
        return False, f"工作目录不存在：{raw_cwd or cwd}", ""
    body = _combine_output(res.stdout or "", res.stderr or "")
    ok = res.exit_code == 0
    summary = f"退出码 {res.exit_code}（{elapsed:.1f}s，目录 {cwd}）"
    if not body.strip():
        return ok, summary, "（无输出）"
    return ok, summary, _clip_output(body, limit)
