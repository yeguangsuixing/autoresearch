"""自进化补丁验证（RSI Phase 3）。

把「提案 → 隔离改代码 → 跑测试 → 留分支」固化下来，但**绝不自动 push / merge**：
- 在 ``settings.evolution_repo_root`` 指向的仓库上创建 git worktree（独立分支 ``rsi/proposal-<id>``）；
- 把提案里的统一 diff 应用到 worktree（先 ``git apply --check``）；
- 若配置了 ``settings.evolution_test_command``，在 worktree 内执行测试；
- 通过后提交一个 commit，记录 commit sha，等待人工审查合并。

未配置仓库根目录时拒绝执行（返回 409），避免在未知目录做 git 操作。
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import local_str, utcnow
from app.models import ImprovementProposal, SelfImproveJob
from app.services import improvement as improvement_svc

log = logging.getLogger("orbit")

DEFAULT_TIMEOUT = 600
_GIT_BIN: str | None = None


def git_bin() -> str:
    """解析可用的 git 可执行文件。

    优先 ORBIT_GIT_BIN；其次 PATH 中的 git（确认 `git --version` 可用）；再回退常见安装路径。
    用于规避 macOS 上 xcode-select 指向缺失 Xcode 时 /usr/bin/git 包装脚本不可用的问题。
    """
    global _GIT_BIN
    if _GIT_BIN:
        return _GIT_BIN
    candidates: list[str] = []
    env_bin = str(os.environ.get("ORBIT_GIT_BIN") or "").strip()
    if env_bin:
        candidates.append(env_bin)
    which = shutil.which("git")
    if which:
        candidates.append(which)
    candidates += [
        "/Library/Developer/CommandLineTools/usr/bin/git",
        "/opt/homebrew/bin/git",
        "/usr/local/bin/git",
        r"C:\Program Files\Git\cmd\git.exe",
    ]
    for cand in candidates:
        try:
            proc = subprocess.run([cand, "--version"], capture_output=True, text=True, timeout=10)
            if proc.returncode == 0:
                _GIT_BIN = cand
                return cand
        except Exception:  # noqa: BLE001
            continue
    _GIT_BIN = "git"
    return _GIT_BIN


def _run_cmd(args: list[str], cwd: str | None = None, timeout: int = DEFAULT_TIMEOUT) -> tuple[int, str]:
    """执行外部命令并合并 stdout/stderr；失败不抛异常，返回 (returncode, output)。"""
    if args and args[0] == "git":
        args = [git_bin(), *args[1:]]
    try:
        proc = subprocess.run(
            args, cwd=cwd, capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace",
        )
        return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()
    except FileNotFoundError as exc:
        return 127, f"命令不存在：{exc}"
    except subprocess.TimeoutExpired:
        return 124, f"命令超时（{timeout}s）"
    except Exception as exc:  # noqa: BLE001
        return 1, f"命令执行失败：{exc}"


def _looks_like_patch(text: str) -> bool:
    s = str(text or "")
    if "diff --git " in s:
        return True
    return ("--- " in s) and ("+++ " in s) and ("@@" in s)


def job_dto(row: SelfImproveJob) -> dict:
    return {
        "id": row.id,
        "proposal_id": row.proposal_id,
        "status": row.status,
        "branch": row.branch or "",
        "worktree": row.worktree or "",
        "commit_sha": row.commit_sha or "",
        "test_output": row.test_output or "",
        "error": row.error or "",
        "created_at": local_str(row.created_at) or "",
        "finished_at": local_str(row.finished_at) or "",
    }


def list_jobs(db: Session, user, *, limit: int = 50) -> dict:
    conds = []
    if getattr(user, "role", None) != "platform_admin":
        firm_id = getattr(user, "firm_id", None)
        if firm_id is not None:
            conds.append(SelfImproveJob.firm_id == firm_id)
    rows = db.scalars(
        select(SelfImproveJob).where(*conds).order_by(SelfImproveJob.id.desc()).limit(max(1, min(200, int(limit or 50))))
    ).all()
    return {"items": [job_dto(r) for r in rows]}


def run_self_improve(
    db: Session, user, proposal_id: int, settings, *,
    repo_root: str | None = None, test_command: str | None = None,
    workdir_root: str | None = None, timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """在隔离 worktree 中验证一个提案的补丁；返回 SelfImproveJob DTO。"""
    proposal = improvement_svc.get_proposal(db, user, proposal_id)
    patch = str(proposal.patch or "")
    if not _looks_like_patch(patch):
        raise HTTPException(status_code=422, detail="提案内容不是可应用的统一 diff 补丁")
    root = str(repo_root if repo_root is not None else getattr(settings, "evolution_repo_root", "") or "").strip()
    if not root:
        raise HTTPException(status_code=409, detail="未配置自改进仓库（ORBIT_EVOLUTION_REPO_ROOT）")
    root_path = Path(root)
    if not (root_path / ".git").exists():
        raise HTTPException(status_code=409, detail="自改进仓库无效：缺少 .git 目录")
    cmd_tests = (test_command if test_command is not None
                 else str(getattr(settings, "evolution_test_command", "") or "")).strip()

    firm_id = getattr(user, "firm_id", None)
    branch = f"rsi/proposal-{proposal.id}"
    work_root = Path(workdir_root or (Path(getattr(settings, "workspace_dir", "./workspaces") or "./workspaces") / "self-improve"))
    work_root.mkdir(parents=True, exist_ok=True)
    worktree = work_root / f"proposal-{proposal.id}"
    patch_file = work_root / f"proposal-{proposal.id}.patch"

    job = SelfImproveJob(
        firm_id=firm_id, user_id=user.id, proposal_id=proposal.id,
        status="pending", branch=branch, worktree=str(worktree),
    )
    db.add(job)
    db.flush()

    steps: list[str] = []

    def fail(status: str, error: str) -> dict:
        job.status = status
        job.error = error[:4000]
        job.test_output = "\n".join(steps)[:8000]
        job.finished_at = utcnow()
        db.commit()
        return job_dto(job)

    try:
        # 1) 创建 worktree（独立分支）
        rc, out = _run_cmd(["git", "-C", str(root_path), "worktree", "add", "-b", branch, str(worktree), "HEAD"], timeout=timeout)
        steps.append(f"$ git worktree add -b {branch} ...\n{out}")
        if rc != 0:
            return fail("error", f"创建 worktree 失败：{out[:1000]}")

        # 2) 应用补丁
        patch_file.write_text(patch, encoding="utf-8")
        rc, out = _run_cmd(["git", "-C", str(worktree), "apply", "--check", str(patch_file)], timeout=timeout)
        steps.append(f"$ git apply --check\n{out}")
        if rc != 0:
            return fail("failed", f"补丁无法通过检查：{out[:1000]}")
        rc, out = _run_cmd(["git", "-C", str(worktree), "apply", str(patch_file)], timeout=timeout)
        steps.append(f"$ git apply\n{out}")
        if rc != 0:
            return fail("failed", f"补丁应用失败：{out[:1000]}")

        # 3) 跑测试（可选）
        if cmd_tests:
            argv = ["cmd", "/c", cmd_tests] if os.name == "nt" else ["sh", "-c", cmd_tests]
            rc, out = _run_cmd(argv, cwd=str(worktree), timeout=timeout)
            steps.append(f"$ {cmd_tests}\n{out}")
            if rc != 0:
                return fail("failed", f"测试未通过（exit {rc}）：{out[:1000]}")

        # 4) 提交到分支（不 push、不 merge）
        _run_cmd(["git", "-C", str(worktree), "add", "-A"], timeout=timeout)
        rc, out = _run_cmd([
            "git", "-C", str(worktree),
            "-c", "user.name=Orbit RSI", "-c", "user.email=rsi@orbit.local",
            "commit", "-m", f"rsi: proposal #{proposal.id} {proposal.title}"[:120],
        ], timeout=timeout)
        steps.append(f"$ git commit\n{out}")
        if rc != 0:
            return fail("failed", f"提交失败：{out[:1000]}")
        rc, sha = _run_cmd(["git", "-C", str(worktree), "rev-parse", "HEAD"], timeout=timeout)
        job.commit_sha = sha.strip()[:60] if rc == 0 else ""
        job.status = "passed"
        job.test_output = "\n".join(steps)[:8000]
        job.finished_at = utcnow()
        db.commit()
        return job_dto(job)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 任何意外都落库便于排查
        log.warning("self improve job failed", exc_info=True)
        return fail("error", f"自改进任务异常：{exc}")
