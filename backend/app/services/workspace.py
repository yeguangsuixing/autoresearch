"""每个实验独立的工作目录：路径计算、初始化（从训练工程目录复制轻量代码/配置）、实验清单。

设计：
- 用户的「训练工程目录」（AgentConfig.workspace_root）只作为只读参考；
- 每次派发实验时，平台在 <workspace_dir>/p<项目>/g<目标>/exp-<序号>/ 创建该实验自己的工作目录，
  并把训练工程目录里的文本/代码文件（跳过数据、权重、日志、依赖缓存与大型二进制）复制进去；
- 实验 Agent 只在这个工作目录内修改代码或配置。
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import AgentConfig, Experiment, Goal, Project

SEED_SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "build", ".idea", ".vscode",
    ".next", "target", "tmp", "temp", "workspaces", "workspace", ".cache", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".ipynb_checkpoints", "data", "datasets", "dataset", "checkpoints", "checkpoint", "ckpt", "runs", "outputs", "output",
    "logs", "log", "wandb", "mlruns", "models", "weights", "pretrained",
}
SEED_SKIP_SUFFIXES = {
    ".pt", ".pth", ".ckpt", ".bin", ".safetensors", ".onnx", ".h5", ".hdf5", ".pkl", ".pickle", ".npy", ".npz",
    ".parquet", ".arrow", ".feather", ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar",
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tiff", ".ico", ".mp3", ".wav", ".flac", ".ogg", ".m4a",
    ".mp4", ".avi", ".mov", ".mkv", ".webm", ".pdf", ".so", ".dll", ".exe", ".dylib", ".o", ".a", ".lib",
    ".class", ".jar", ".pyc", ".pyo", ".db", ".sqlite", ".sqlite3", ".woff", ".woff2", ".ttf", ".otf", ".eot",
}
SEED_SKIP_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "Cargo.lock", "orbit.db"}
MAX_SEED_FILES = 300
MAX_SEED_FILE_BYTES = 128 * 1024
MAX_SEED_TOTAL_BYTES = 6 * 1024 * 1024


def workspace_base(settings: Settings | None) -> Path:
    raw = str(getattr(settings, "workspace_dir", "") or "./workspaces").strip() or "./workspaces"
    return Path(os.path.expanduser(raw)).resolve()


def experiment_workspace_dir(settings: Settings | None, project_id: int, goal_id: int, serial: int) -> Path:
    return workspace_base(settings) / f"p{project_id}" / f"g{goal_id}" / f"exp-{serial:06d}"


def training_dir_for(db: Session, user_id: int) -> Path | None:
    """用户配置的训练工程目录（只读参考）；未配置或不存在返回 None。"""
    cfg = db.scalar(select(AgentConfig).where(AgentConfig.user_id == user_id))
    raw = (cfg.workspace_root or "").strip() if cfg is not None else ""
    if not raw:
        return None
    try:
        path = Path(os.path.expanduser(raw)).resolve()
    except Exception:
        return None
    return path if path.is_dir() else None


def seed_from_source(workspace: Path, source: Path | None) -> dict:
    """把训练工程目录中的文本/代码文件复制到实验工作目录（有上限，跳过数据/权重/大型文件）。"""
    stats = {"source": str(source) if source else "", "copied": 0, "bytes": 0, "skipped_big": 0, "truncated": False}
    if source is None:
        return stats
    try:
        source = source.resolve()
    except Exception:
        return stats
    if not source.is_dir():
        return stats
    workspace = workspace.resolve()
    if source == workspace or workspace in source.parents:
        return stats
    for dirpath, dirnames, filenames in os.walk(source):
        # 不进入依赖/数据/缓存目录，也不进入工作目录自身
        kept: list[str] = []
        for d in sorted(dirnames):
            if d in SEED_SKIP_DIRS or d.startswith("."):
                continue
            child = (Path(dirpath) / d).resolve()
            if child == workspace or workspace in child.parents:
                continue
            kept.append(d)
        dirnames[:] = kept
        rel_dir = Path(dirpath).relative_to(source)
        for name in sorted(filenames):
            if name.startswith(".") or name in SEED_SKIP_NAMES:
                continue
            if Path(name).suffix.lower() in SEED_SKIP_SUFFIXES:
                continue
            src = Path(dirpath) / name
            try:
                if src.is_symlink() or not src.is_file():
                    continue
                size = src.stat().st_size
            except OSError:
                continue
            if size > MAX_SEED_FILE_BYTES:
                stats["skipped_big"] += 1
                continue
            if stats["copied"] >= MAX_SEED_FILES or stats["bytes"] + size > MAX_SEED_TOTAL_BYTES:
                stats["truncated"] = True
                return stats
            try:
                raw = src.read_bytes()
            except OSError:
                continue
            if b"\x00" in raw[:4096]:
                continue
            dst = workspace / rel_dir / name
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(raw)
            except OSError:
                continue
            stats["copied"] += 1
            stats["bytes"] += size
    return stats


def write_manifest(workspace: Path, *, project: Project, goal: Goal, exp: Experiment, idea: dict | None,
                   seed: dict, source: Path | None) -> None:
    from app.services.sim import IDEAS, metric_names

    domain = int(project.domain or 0)
    direction = IDEAS[domain][exp.kind] if 0 <= exp.kind < len(IDEAS[domain]) else ""
    idea = idea if isinstance(idea, dict) else {}
    lines = [
        f"# 实验工作目录 · EXP-{exp.serial:06d}",
        "",
        f"- 项目：{project.name}",
        f"- 研究目标：{goal.name}",
        f"- 实验：EXP-{exp.serial:06d}（执行者 Agent-{exp.slot} · 设备 {exp.device}）",
        f"- 方向：{direction}",
        f"- 唯一改动：{idea.get('change') or '（未指定，见任务书）'}",
        f"- 假设：{idea.get('hypothesis') or '—'}",
        f"- 风险与回退：{idea.get('risk') or '—'}",
        f"- 项目指标：{' / '.join(metric_names(project))}",
        f"- 训练工程目录（只读参考）：{source or '未配置'}",
        f"- 创建时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        "## 说明",
        "- 本目录是该实验独立的工作目录；实验 Agent 只在本目录内修改代码或配置，不会改动训练工程目录。",
        f"- 初始化时从训练工程目录复制了 {seed['copied']} 个文本/代码文件（{seed['bytes'] / 1024:.1f} KB）；训练数据、权重、日志与大型文件不会复制。",
    ]
    if seed.get("truncated"):
        lines.append(
            f"- 达到复制上限（{MAX_SEED_FILES} 个文件 / {MAX_SEED_TOTAL_BYTES // (1024 * 1024)} MB），其余文件未复制；需要时请从训练工程目录只读查看。"
        )
    if seed.get("skipped_big"):
        lines.append(f"- 跳过了 {seed['skipped_big']} 个超过 {MAX_SEED_FILE_BYTES // 1024} KB 的文件。")
    (workspace / "EXPERIMENT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def create_experiment_workspace(db: Session, settings: Settings | None, *, project: Project, goal: Goal,
                                exp: Experiment, idea: dict | None = None) -> tuple[Path, dict]:
    """创建并初始化实验工作目录，把绝对路径写回 exp.workspace。"""
    ws = experiment_workspace_dir(settings, project.id, goal.id, exp.serial)
    ws.mkdir(parents=True, exist_ok=True)
    source = training_dir_for(db, project.owner_id)
    seed = seed_from_source(ws, source)
    write_manifest(ws, project=project, goal=goal, exp=exp, idea=idea, seed=seed, source=source)
    exp.workspace = str(ws)
    return ws, seed
