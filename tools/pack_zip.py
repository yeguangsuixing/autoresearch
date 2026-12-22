#!/usr/bin/env python3
"""把 autoresearch 仓库打成一个可分发的 zip 包。

打包内容：
  * git HEAD 中的全部受控文件（使用仓库里保存的 LF 换行）
  * .git 目录（解压后即可直接 git log / git status）
  * frontend/dist（已构建的前端，存在则带上，后端可直接托管）
  * e2e/visual（界面截图页，存在则带上）

不包含：node_modules、.venv、数据库文件、缓存、日志与测试产物。

用法（在任意目录执行均可）：
  python tools/pack_zip.py
  python tools/pack_zip.py --out D:/dist/autoresearch.zip
  python tools/pack_zip.py --allow-dirty   # 工作区有未提交改动时仍只打包 HEAD
"""
from __future__ import annotations

import argparse
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile

GIT = ["git", "-c", "core.autocrlf=false", "-c", "safe.directory=*"]
EXTRAS = ("frontend/dist", "e2e/visual")  # 被 .gitignore 忽略但需要随包带上的产物
EMPTY_DIRS = ("reference",)


def git(args, cwd, check=True):
    # 固定 UTF-8 解码：Windows 上默认用 GBK 解码中文提交信息会失败，导致 stdout 为 None
    return subprocess.run(GIT + args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=check)


def rmtree(path):
    """shutil.rmtree 的加强版：Windows 下 .git 里的对象文件是只读的。"""
    if not os.path.exists(path):
        return

    def unlock(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=unlock)
    else:
        shutil.rmtree(path, onerror=lambda func, p, exc: unlock(func, p, exc[1]))


def zip_dir(stage, out_path):
    """把 stage 目录写成 zip：正斜杠路径、Unix 权限位、最高压缩。返回文件数。"""
    count = 0
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for dirpath, dirnames, filenames in os.walk(stage):
            dirnames.sort()
            filenames.sort()
            rel_dir = os.path.relpath(dirpath, stage).replace(os.sep, "/")
            if rel_dir != ".":
                zi = zipfile.ZipInfo(rel_dir + "/", time.localtime(os.path.getmtime(dirpath))[:6])
                zi.external_attr = (0o40755 << 16) | 0x10
                z.writestr(zi, b"")
            for fn in filenames:
                full = os.path.join(dirpath, fn)
                arc = rel_dir + "/" + fn if rel_dir != "." else fn
                zi = zipfile.ZipInfo(arc, time.localtime(os.path.getmtime(full))[:6])
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.external_attr = 0o100644 << 16
                with open(full, "rb") as fh:
                    z.writestr(zi, fh.read())
                count += 1
    return count


def warn_if_dist_stale(repo):
    dist_index = os.path.join(repo, "frontend", "dist", "index.html")
    src_dir = os.path.join(repo, "frontend", "src")
    if not (os.path.isfile(dist_index) and os.path.isdir(src_dir)):
        return
    newest = 0.0
    for dirpath, _dirnames, filenames in os.walk(src_dir):
        for fn in filenames:
            newest = max(newest, os.path.getmtime(os.path.join(dirpath, fn)))
    for extra in ("frontend/index.html", "frontend/package.json", "frontend/vite.config.ts"):
        p = os.path.join(repo, *extra.split("/"))
        if os.path.isfile(p):
            newest = max(newest, os.path.getmtime(p))
    if newest > os.path.getmtime(dist_index):
        print("提示：frontend/src 比 frontend/dist 新，包的将是旧的构建产物；"
              "建议先在 frontend 目录执行 npm run build。", file=sys.stderr)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    default_repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ap = argparse.ArgumentParser(description="把 autoresearch 仓库打包为可分发的 zip")
    ap.add_argument("--repo", default=default_repo, help="仓库目录（默认：本脚本所在仓库）")
    ap.add_argument("--out", default=None, help="输出 zip 路径（默认：仓库同级的 <仓库名>.zip）")
    ap.add_argument("--allow-dirty", action="store_true",
                    help="工作区有未提交改动时仍然继续（zip 只打包 HEAD）")
    args = ap.parse_args(argv)

    repo = os.path.abspath(args.repo)
    if not os.path.isdir(os.path.join(repo, ".git")):
        ap.error(f"{repo} 不是 git 仓库")

    name = os.path.basename(repo.rstrip("\\/"))
    out = os.path.abspath(args.out) if args.out else os.path.join(os.path.dirname(repo), name + ".zip")

    head_res = git(["log", "--oneline", "-1"], repo, check=False)
    if head_res.returncode != 0:
        print("仓库还没有任何提交，无法打包。", file=sys.stderr)
        return 1
    head = head_res.stdout.strip()

    dirty = git(["status", "--porcelain"], repo).stdout.strip()
    if dirty and not args.allow_dirty:
        print("工作区有未提交的改动（zip 只打包 HEAD，不会包含它们）：", file=sys.stderr)
        for line in dirty.splitlines()[:10]:
            print("  " + line, file=sys.stderr)
        print("请先提交，或加 --allow-dirty 忽略这些改动继续打包。", file=sys.stderr)
        return 1

    warn_if_dist_stale(repo)

    stage = tempfile.mkdtemp(prefix="pack-zip-")
    try:
        root = os.path.join(stage, name)

        # 1. HEAD 的受控文件（原始 LF 内容，zip 内路径形如 <name>/...）
        src_zip = os.path.join(stage, "_src.zip")
        git(["archive", "--format=zip", f"--prefix={name}/", "-o", src_zip, "HEAD"], repo)
        with zipfile.ZipFile(src_zip) as z:
            z.extractall(stage)
        os.remove(src_zip)

        # 2. .git 与需要随包分发的未跟踪产物
        shutil.copytree(os.path.join(repo, ".git"), os.path.join(root, ".git"))
        for rel in EXTRAS:
            src = os.path.join(repo, *rel.split("/"))
            if os.path.isdir(src):
                shutil.copytree(src, os.path.join(root, *rel.split("/")), dirs_exist_ok=True)
        for rel in EMPTY_DIRS:
            os.makedirs(os.path.join(root, *rel.split("/")), exist_ok=True)

        # 3. 刷新复制出来的索引，保证解压后 git status 干净、内容与 HEAD 完全一致
        git(["add", "-A"], root)
        status = git(["status", "--short"], root).stdout.strip()
        cached = git(["diff", "--cached", "--name-status"], root).stdout.strip()
        tree = git(["write-tree"], root).stdout.strip()
        head_tree = git(["rev-parse", "HEAD^{tree}"], repo).stdout.strip()
        if status or cached or tree != head_tree:
            print("打包中止：暂存内容与 HEAD 不一致", file=sys.stderr)
            for label, value in (("status", status), ("cached", cached), ("tree", tree), ("HEAD tree", head_tree)):
                if value:
                    print(f"  {label}: {value}", file=sys.stderr)
            return 1

        # 4. 写临时文件后原子替换，避免失败时留下半个 zip
        out_dir = os.path.dirname(out) or "."
        os.makedirs(out_dir, exist_ok=True)
        tmp_out = os.path.join(out_dir, f".{os.path.basename(out)}.{os.getpid()}.tmp")
        try:
            count = zip_dir(stage, tmp_out)
            os.replace(tmp_out, out)
        except BaseException:
            if os.path.exists(tmp_out):
                os.remove(tmp_out)
            raise
    finally:
        rmtree(stage)

    size_mb = os.path.getsize(out) / 1048576
    print(f"已生成：{out}")
    print(f"HEAD：{head}")
    print(f"文件：{count} 个，{size_mb:.2f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
