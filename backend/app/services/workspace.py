"""每个实验独立的工作目录：路径计算、初始化（从训练工程目录复制轻量代码/配置）、实验清单。

设计：
- 用户的「训练工程目录」（AgentConfig.workspace_root）只作为只读参考；
- 每次派发实验时，平台在 <workspace_dir>/p<项目>/g<目标>/exp-<序号>/ 创建该实验自己的工作目录，
  并把训练工程目录里的文本/代码文件（跳过数据、权重、日志、依赖缓存与大型二进制）复制进去；
- 执行者 Agent 只在这个工作目录内修改代码或配置。
- 项目绑定 SSH 训练环境（project.env_id 非空）时进入「真实训练模式」：远端工作目录为
  <remote_root>/p<项目>/g<目标>/exp-<序号>，按环境配置的 workspace_mode 准备文件：
  auto（默认）优先 overlay（零复制，参考工程只读），overlay 不可用时回退 copy（复制参考工程当前工作树
  的轻量文本/代码文件）；只有环境显式配置 workspace_mode="worktree" 时才使用 git worktree。
  参考目录为 env.reference_dir，并在远端写 EXPERIMENT.md。
"""

from __future__ import annotations

import os
import shlex
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import AgentConfig, Experiment, Goal, Project, TrainingEnv
from app.services import remote_exec, remote_ssh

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
REMOTE_SEED_MIN_TIMEOUT = 30.0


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


def _test_contract_lines(project: Project, goal: Goal) -> list[str]:
    """唤醒 / 识别项目的测试集类型与 orbit_metrics.py 按测试集输出指标契约。"""
    from app.services.metric_schema import is_custom_metric_task, project_task_type, test_kind_label
    from app.services.test_sets import test_kind, test_parts

    tt = project_task_type(project)
    if not is_custom_metric_task(tt):
        return []
    tests = goal.tests if isinstance(goal.tests, list) else []
    listed = " / ".join(f"{test_parts(t)[0]}（{test_kind_label(test_kind(t))}）" for t in tests) or "（无）"
    if tt == "wake_word":
        return [
            f"- 目标测试集：{listed}",
            "- 按测试集输出指标：每行一个 JSON，`test` 为测试集名称；唤醒测试集输出唤醒率，误唤醒测试集输出误唤醒次数：",
            '  - `{"name": "wake_rate", "test": "<唤醒测试集名>", "value": 95.2}`（唤醒测试集，百分比数值）',
            '  - `{"name": "false_wake_count", "test": "<误唤醒测试集名>", "value": 3}`（误唤醒测试集，整数次数）',
        ]
    return [
        f"- 目标测试集：{listed}",
        "- 按测试集输出指标：每行一个 JSON，`test` 为测试集名称，输出 WER / CER（百分比数值）：",
        '  - `{"name": "wer", "test": "<测试集名>", "value": 5.2}`',
        '  - `{"name": "cer", "test": "<测试集名>", "value": 2.1}`',
    ]


def write_manifest(workspace: Path, *, project: Project, goal: Goal, exp: Experiment, idea: dict | None,
                   seed: dict, source: Path | None) -> None:
    from app.services.sim import IDEAS, experiment_device_text, experiment_devices, metric_names

    domain = int(project.domain or 0)
    direction = IDEAS[domain][exp.kind] if 0 <= exp.kind < len(IDEAS[domain]) else ""
    idea = idea if isinstance(idea, dict) else {}
    devices = experiment_devices(exp)
    gpu_ids = [d.split()[1] for d in devices if len(d.split()) >= 2 and d.split()[0].upper() == "GPU" and d.split()[1].isdigit()]
    gpu_lines = (
        [f"- GPU 分配：{'、'.join(devices)}（CUDA_VISIBLE_DEVICES={','.join(gpu_ids)}，共 {len(gpu_ids)} 张 GPU）"]
        if gpu_ids else []
    )
    lines = [
        f"# 实验工作目录 · EXP-{exp.serial:06d}",
        "",
        f"- 项目：{project.name}",
        f"- 研究目标：{goal.name}",
        f"- 实验：EXP-{exp.serial:06d}（执行者 Agent-{exp.slot} · 设备 {experiment_device_text(exp)}）",
        *gpu_lines,
        f"- 方向：{direction}",
        f"- 唯一改动：{idea.get('change') or '（未指定，见任务书）'}",
        f"- 假设：{idea.get('hypothesis') or '—'}",
        f"- 风险与回退：{idea.get('risk') or '—'}",
        f"- 项目指标：{' / '.join(metric_names(project))}",
        *_test_contract_lines(project, goal),
        f"- 训练工程目录（只读参考）：{source or '未配置'}",
        f"- 创建时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        "## 说明",
        "- 本目录是该实验独立的工作目录；执行者 Agent 只在本目录内修改代码或配置，不会改动训练工程目录。",
        f"- 初始化时从训练工程目录复制了 {seed['copied']} 个文本/代码文件（{seed['bytes'] / 1024:.1f} KB）；训练数据、权重、日志与大型文件不会复制。",
    ]
    if seed.get("truncated"):
        lines.append(
            f"- 达到复制上限（{MAX_SEED_FILES} 个文件 / {MAX_SEED_TOTAL_BYTES // (1024 * 1024)} MB），其余文件未复制；需要时请从训练工程目录只读查看。"
        )
    if seed.get("skipped_big"):
        lines.append(f"- 跳过了 {seed['skipped_big']} 个超过 {MAX_SEED_FILE_BYTES // 1024} KB 的文件。")
    (workspace / "EXPERIMENT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- 远端（真实训练模式）工作目录
def _remote_seed_timeout(settings: Settings | None) -> float:
    raw = getattr(settings, "ssh_command_timeout_seconds", REMOTE_SEED_MIN_TIMEOUT) if settings is not None else None
    try:
        value = float(raw) if raw is not None else REMOTE_SEED_MIN_TIMEOUT
    except (TypeError, ValueError):
        value = REMOTE_SEED_MIN_TIMEOUT
    return max(value, REMOTE_SEED_MIN_TIMEOUT)


def remote_seed_script(remote_dir: str, source_dir: str, allowlist: list[str] | None = None) -> str:
    """一条 bash 命令：在远端创建目录，按本地相同的跳过/大小/数量上限规则复制文本/代码文件。

    输出 ORBIT_SEED_COPIED / ORBIT_SEED_BYTES / ORBIT_SEED_SKIPPED_BIG / ORBIT_SEED_TRUNCATED；
    参考目录不存在时输出 ORBIT_SEED_ERROR=reference dir missing 并以退出码 4 结束。
    """
    allow = [str(x).strip() for x in (allowlist or []) if str(x).strip()]
    patterns_line = ("patterns=(" + " ".join(shlex.quote(x) for x in allow) + ")\n") if allow else "patterns=()\n"
    dir_patterns = " -o ".join(f"-name {shlex.quote(name)}" for name in sorted(SEED_SKIP_DIRS))
    suffix_patterns = "|".join(f"*.{s.lstrip('.')}" for s in sorted(SEED_SKIP_SUFFIXES) if s.startswith("."))
    name_patterns = "|".join(sorted(SEED_SKIP_NAMES))
    find_expr = (
        "find . -mindepth 1 \\( -type d \\( -name '.*' -o " + dir_patterns + " \\) -prune \\) "
        "-o \\( -type f -print0 \\)"
    )
    return (
        "set -u\n"
        f"src={shlex.quote(source_dir)}\n"
        f"dst={shlex.quote(remote_dir)}\n"
        "mkdir -p \"$dst\" || exit 3\n"
        "if [ ! -d \"$src\" ]; then echo 'ORBIT_SEED_ERROR=reference dir missing'; exit 4; fi\n"
        "count=0\nbytes=0\nskipped_big=0\ntruncated=0\n"
        + patterns_line
        + "cd \"$src\" || exit 4\n"
        "while IFS= read -r -d '' f; do\n"
        "  base=${f##*/}\n"
        f"  case \"$base\" in .*|{name_patterns}) continue ;; esac\n"
        "  low=$(printf '%s' \"$base\" | tr 'A-Z' 'a-z')\n"
        f"  case \"$low\" in {suffix_patterns}) continue ;; esac\n"
        "  [ -L \"$f\" ] && continue\n"
        "  [ -f \"$f\" ] || continue\n"
        "  size=$(wc -c < \"$f\" 2>/dev/null | tr -d '[:space:]')\n"
        "  [ -n \"$size\" ] || continue\n"
        f"  if [ \"$size\" -gt {MAX_SEED_FILE_BYTES} ]; then skipped_big=$((skipped_big + 1)); continue; fi\n"
        f"  if [ \"$count\" -ge {MAX_SEED_FILES} ] || [ $((bytes + size)) -gt {MAX_SEED_TOTAL_BYTES} ]; then truncated=1; break; fi\n"
        "  n0=$(head -c 4096 \"$f\" | wc -c)\n"
        "  n1=$(head -c 4096 \"$f\" | tr -d '\\000' | wc -c)\n"
        "  [ \"$n0\" -eq \"$n1\" ] || continue\n"
        "  dir=$(dirname \"$f\")\n"
        "  mkdir -p \"$dst/$dir\" || continue\n"
        "  cp -- \"$f\" \"$dst/$f\" || continue\n"
        "  count=$((count + 1))\n"
        "  bytes=$((bytes + size))\n"
        f"done < <({find_expr})\n"
        "whitelist=0\n"
        "if [ ${#patterns[@]} -gt 0 ]; then\n"
        "  shopt -s nullglob globstar\n"
        "  for pat in \"${patterns[@]}\"; do\n"
        "    for f in \"$src\"/$pat; do\n"
        "      [ -f \"$f\" ] || continue\n"
        "      rel=${f#$src/}\n"
        "      mkdir -p \"$dst/$(dirname \"$rel\")\" || continue\n"
        "      cp -- \"$f\" \"$dst/$rel\" || continue\n"
        "      whitelist=$((whitelist + 1))\n"
        "    done\n"
        "  done\n"
        "  shopt -u nullglob globstar\n"
        "fi\n"
        "echo \"ORBIT_SEED_WHITELIST=$whitelist\"\n"
        "echo \"ORBIT_SEED_COPIED=$count\"\n"
        "echo \"ORBIT_SEED_BYTES=$bytes\"\n"
        "echo \"ORBIT_SEED_SKIPPED_BIG=$skipped_big\"\n"
        "echo \"ORBIT_SEED_TRUNCATED=$truncated\"\n"
        "exit 0\n"
    )


def _parse_seed_output(stdout: str) -> dict:
    stats: dict = {}
    for raw in (stdout or "").splitlines():
        line = raw.strip()
        if not line.startswith("ORBIT_SEED_"):
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if key == "ORBIT_SEED_COPIED":
            try:
                stats["copied"] = max(0, int(value))
            except ValueError:
                pass
        elif key == "ORBIT_SEED_BYTES":
            try:
                stats["bytes"] = max(0, int(value))
            except ValueError:
                pass
        elif key == "ORBIT_SEED_SKIPPED_BIG":
            try:
                stats["skipped_big"] = max(0, int(value))
            except ValueError:
                pass
        elif key == "ORBIT_SEED_TRUNCATED":
            stats["truncated"] = value == "1"
        elif key == "ORBIT_SEED_WHITELIST":
            try:
                stats["whitelist"] = max(0, int(value))
            except ValueError:
                pass
    return stats


def remote_manifest_text(*, project: Project, goal: Goal, exp: Experiment, idea: dict | None, seed: dict,
                         source: str, env: TrainingEnv, remote_dir: str) -> str:
    from app.services.sim import IDEAS, experiment_device_text, experiment_devices, metric_names

    domain = int(project.domain or 0)
    direction = IDEAS[domain][exp.kind] if 0 <= exp.kind < len(IDEAS[domain]) else ""
    idea = idea if isinstance(idea, dict) else {}
    devices = experiment_devices(exp)
    gpu_ids = [d.split()[1] for d in devices if len(d.split()) >= 2 and d.split()[0].upper() == "GPU" and d.split()[1].isdigit()]
    gpu_lines = (
        [f"- GPU 分配：{'、'.join(devices)}（CUDA_VISIBLE_DEVICES={','.join(gpu_ids)}，共 {len(gpu_ids)} 张 GPU）"]
        if gpu_ids else []
    )
    lines = [
        f"# 实验工作目录 · EXP-{exp.serial:06d}（远端训练环境）",
        "",
        f"- 项目：{project.name}",
        f"- 研究目标：{goal.name}",
        f"- 实验：EXP-{exp.serial:06d}（执行者 Agent-{exp.slot} · 设备 {experiment_device_text(exp)}）",
        *gpu_lines,
        f"- 方向：{direction}",
        f"- 唯一改动：{idea.get('change') or '（未指定，见任务书）'}",
        f"- 假设：{idea.get('hypothesis') or '—'}",
        f"- 风险与回退：{idea.get('risk') or '—'}",
        f"- 项目指标：{' / '.join(metric_names(project))}",
        *_test_contract_lines(project, goal),
        f"- 远端训练环境：{env.name} · {env.username}@{env.host}:{int(env.port or 22)}",
        f"- 远端工作目录：{remote_dir}",
        f"- 参考训练工程目录（只读）：{source or '未配置'}",
        f"- 创建时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        "## 说明",
        "- 本目录位于远端训练主机上，是本次实验独立的工作目录；执行者 Agent 只在本目录内修改代码或配置，不会改动参考训练工程目录。",
        f"- 初始化时从参考训练工程目录复制了 {seed['copied']} 个文本/代码文件（{seed['bytes'] / 1024:.1f} KB）；训练数据、权重、日志与大型文件不会复制。",
    ]
    mode = str(seed.get("mode") or "copy")
    mode_label = {
        "overlay": "overlay（参考工程只读，改动与训练产物写入 upper/）",
        "worktree": "git worktree（代码基线 HEAD" + (f" {seed.get('base_commit')}" if seed.get("base_commit") else "") + "；参考工程未提交改动不会带入）",
        "copy": "复制轻量文本/代码（有文件数与体积上限；包含参考工程当前工作树文件，未提交改动也会带入）",
    }.get(mode, mode)
    lines.append(f"- 工作目录模式：{mode_label}")
    requested_mode = str(getattr(env, "workspace_mode", "") or "auto").strip().lower() or "auto"
    if requested_mode not in WS_MODES:
        requested_mode = "auto"
    if requested_mode == "auto":
        lines.append("- 工作目录模式 auto：按 overlay → copy 自动选择（仅在环境显式配置 workspace_mode=worktree 时才使用 git worktree）。")
    allowlist = list(seed.get("allowlist") or [])
    if allowlist:
        lines.append(f"- 复制白名单（强制复制，可能包含大文件）：{'、'.join(allowlist)}")
    if seed.get("whitelist"):
        lines.append(f"- 已按白名单强制复制 {seed['whitelist']} 个文件。")
    if mode == "overlay":
        lines.append("- 参考工程以只读 lowerdir 挂载；本实验的修改只写入本目录的 upper/，不会改动参考工程。")
    if seed.get("truncated"):
        lines.append(
            f"- 达到复制上限（{MAX_SEED_FILES} 个文件 / {MAX_SEED_TOTAL_BYTES // (1024 * 1024)} MB），其余文件未复制；需要时请从参考训练工程目录只读查看。"
        )
    if seed.get("skipped_big"):
        lines.append(f"- 跳过了 {seed['skipped_big']} 个超过 {MAX_SEED_FILE_BYTES // 1024} KB 的文件。")
    from app.services.metric_schema import is_custom_metric_task, project_task_type

    gpu_training_lines = []
    if gpu_ids:
        gpu_training_lines = [
            f"- 本实验分配 {len(gpu_ids)} 张 GPU（{ '、'.join(devices) }）；平台启动前会注入 `CUDA_VISIBLE_DEVICES={','.join(gpu_ids)}`、"
            f"`ORBIT_GPU_IDS={','.join(gpu_ids)}`、`ORBIT_GPU_COUNT={len(gpu_ids)}`。",
            "- 多卡训练请按项目支持的方式启动（如 `torchrun --nproc_per_node=" + str(len(gpu_ids)) + " ...`）；"
            "平台默认训练启动命令未覆盖多卡时，请编写 `run.sh` 或由项目配置「默认训练启动命令」模板。",
        ]
    lines.extend([
        "",
        "## 训练与指标采集",
        "- 平台提交后台训练时：若本目录根下已存在 `run.sh`（例如你为本实验编写的启动脚本），平台会保留并直接 `bash run.sh` 启动，不会覆盖；否则平台才生成默认 `run.sh`。",
        "- 若自定义 `run.sh`：必须在脚本中写入 `orbit.pid`（当前 shell 进程 PID）、正常/异常退出时写入 `orbit.exit`（退出码），并将训练输出重定向到 `train.log`；同时自行保证所需的运行环境激活。",
        *gpu_training_lines,
    ])
    if is_custom_metric_task(project_task_type(project)):
        lines.append("- 实验结束后平台执行 `python orbit_metrics.py` 采集指标：按测试集逐行输出 JSON 对象（见上文指标契约）。")
    else:
        lines.append(
            "- 实验结束后平台执行 `python orbit_metrics.py` 采集指标：每行输出一个 JSON 对象；"
            "epoch 型项目输出 `epoch/total_epochs`（如 `{\"name\": \"准确率 %\", \"value\": 92.1, \"epoch\": 3, \"total_epochs\": 10}`），"
            "step 型项目输出 `step/total_steps`（如 `{\"name\": \"准确率 %\", \"value\": 92.1, \"step\": 500, \"total_steps\": 5000}`），按项目实际训练节奏输出，不要硬套 epoch。"
        )
    return "\n".join(lines) + "\n"


WS_MODES = ("auto", "overlay", "worktree", "copy")


def workspace_mode_candidates(mode) -> list[str]:
    """返回尝试顺序：auto/空/非法 → overlay → copy（不自动回退 git worktree）；显式配置时只用该模式。"""
    requested = str(mode or "auto").strip().lower()
    if requested not in WS_MODES:
        requested = "auto"
    return ["overlay", "copy"] if requested == "auto" else [requested]


def remote_overlay_script(remote_dir: str, source_dir: str) -> str:
    """在远端用 overlay（fuse-overlayfs / root mount）挂一个参考工程只读、实验目录可写的合并视图。"""
    src = shlex.quote(source_dir)
    dst = shlex.quote(remote_dir)
    return (
        "set -u\n"
        f"src={src}\n"
        f"dst={dst}\n"
        "if [ ! -d \"$src\" ]; then echo ORBIT_WS_ERROR=reference dir missing; exit 4; fi\n"
        "mkdir -p \"$dst/upper\" \"$dst/work\" \"$dst/merged\" || { echo ORBIT_WS_ERROR=mkdir failed; exit 3; }\n"
        "opts=\"lowerdir=$src,upperdir=$dst/upper,workdir=$dst/work\"\n"
        "if command -v fuse-overlayfs >/dev/null 2>&1; then\n"
        "  if fuse-overlayfs -o \"$opts\" \"$dst/merged\"; then echo ORBIT_WS_MODE=overlay; exit 0; fi\n"
        "fi\n"
        "if [ \"$(id -u)\" = \"0\" ] && mount -t overlay overlay -o \"$opts\" \"$dst/merged\"; then echo ORBIT_WS_MODE=overlay; exit 0; fi\n"
        "if command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null && sudo mount -t overlay overlay -o \"$opts\" \"$dst/merged\"; then echo ORBIT_WS_MODE=overlay; exit 0; fi\n"
        "umount \"$dst/merged\" 2>/dev/null || true\n"
        "echo ORBIT_WS_ERROR=overlay unavailable; exit 5\n"
    )


def remote_worktree_script(remote_dir: str, source_dir: str) -> str:
    """在参考工程（git 仓库）上创建一个 detach worktree 作为实验目录。"""
    src = shlex.quote(source_dir)
    dst = shlex.quote(remote_dir)
    return (
        "set -u\n"
        f"src={src}\n"
        f"dst={dst}\n"
        "if [ ! -d \"$src\" ]; then echo ORBIT_WS_ERROR=reference dir missing; exit 4; fi\n"
        "if ! git -C \"$src\" rev-parse --git-dir >/dev/null 2>&1; then echo ORBIT_WS_ERROR=not a git repo; exit 6; fi\n"
        "if ! git -C \"$src\" worktree add --detach \"$dst\" HEAD >/dev/null 2>&1; then echo ORBIT_WS_ERROR=worktree add failed; exit 7; fi\n"
        "echo ORBIT_WS_MODE=worktree\n"
        "base=$(git -C \"$dst\" rev-parse --short HEAD 2>/dev/null || true)\n"
        "echo \"ORBIT_WS_BASE=$base\"\n"
        "exit 0\n"
    )


def _parse_ws_output(stdout: str) -> dict:
    stats: dict = {}
    for raw in (stdout or "").splitlines():
        line = raw.strip()
        if line.startswith("ORBIT_WS_MODE="):
            stats["mode"] = line.split("=", 1)[1].strip()
        elif line.startswith("ORBIT_WS_BASE="):
            stats["base_commit"] = line.split("=", 1)[1].strip()
        elif line.startswith("ORBIT_WS_ERROR="):
            stats["ws_error"] = line.split("=", 1)[1].strip()
    return stats


def _create_remote_workspace(db: Session, settings: Settings | None, *, project: Project, goal: Goal,
                             exp: Experiment, idea: dict | None, env: TrainingEnv) -> tuple[str, dict]:
    from app.services import training_env as training_env_svc

    remote_dir = remote_exec.experiment_remote_dir(env, project.id, goal.id, exp.serial)
    secret = getattr(settings, "fernet_secret", None) if settings is not None else None
    target = training_env_svc.target_for(env, secret=secret)
    timeout = _remote_seed_timeout(settings)
    source = (getattr(env, "reference_dir", "") or "").strip().rstrip("/")
    requested = str(getattr(env, "workspace_mode", "") or "auto").strip().lower()
    candidates = workspace_mode_candidates(requested)
    parent = os.path.dirname(remote_dir.rstrip("/")) or "/tmp"

    workspace = remote_dir
    stats: dict = {"source": source, "mode": "copy", "copied": 0, "bytes": 0, "skipped_big": 0, "truncated": False}
    last_error = ""
    chosen = False
    for mode in candidates:
        reset = (
            f"umount {shlex.quote(remote_dir + '/merged')} 2>/dev/null || true; "
            f"rm -rf {shlex.quote(remote_dir)}; mkdir -p {shlex.quote(parent)}"
        )
        remote_ssh.run(target, reset, timeout=timeout)
        if mode == "overlay":
            script = remote_overlay_script(remote_dir, source) if source else "echo ORBIT_WS_ERROR=reference dir missing; exit 4\n"
            res = remote_ssh.run(target, script, timeout=timeout)
            info = _parse_ws_output(res.stdout)
            if res.exit_code == 0 and info.get("mode") == "overlay":
                workspace = remote_dir.rstrip("/") + "/merged"
                stats.update(mode="overlay", copied=0, bytes=0, base_commit="")
                chosen = True
                break
            last_error = info.get("ws_error") or (res.stderr or res.stdout or "").strip()[:200] or f"exit {res.exit_code}"
            continue
        if mode == "worktree":
            script = remote_worktree_script(remote_dir, source) if source else "echo ORBIT_WS_ERROR=reference dir missing; exit 4\n"
            res = remote_ssh.run(target, script, timeout=timeout)
            info = _parse_ws_output(res.stdout)
            if res.exit_code == 0 and info.get("mode") == "worktree":
                workspace = remote_dir
                stats.update(mode="worktree", copied=0, bytes=0, base_commit=info.get("base_commit") or "")
                chosen = True
                break
            last_error = info.get("ws_error") or (res.stderr or res.stdout or "").strip()[:200] or f"exit {res.exit_code}"
            continue
        # copy（auto 兜底 / 显式 copy）：复制参考工程当前工作树文件，包含未提交改动
        if source:
            allowlist = list(getattr(env, "seed_allowlist", None) or [])
            res = remote_ssh.run(target, remote_seed_script(remote_dir, source, allowlist), timeout=timeout)
            if res.exit_code != 0 or "ORBIT_SEED_ERROR=reference dir missing" in (res.stdout or ""):
                detail = (res.stderr or res.stdout or "").strip()[:300] or f"退出码 {res.exit_code}"
                last_error = f"参考目录复制失败：{detail}"
                continue
            stats.update(_parse_seed_output(res.stdout))
            stats["mode"] = "copy"
            stats["allowlist"] = allowlist
            workspace = remote_dir
            chosen = True
            break
        res = remote_ssh.run(target, "mkdir -p " + shlex.quote(remote_dir), timeout=timeout)
        if res.exit_code != 0:
            last_error = "无法创建远端工作目录"
            continue
        stats["mode"] = "copy"
        workspace = remote_dir
        chosen = True
        break

    if not chosen:
        raise remote_ssh.RemoteError(f"实验工作目录初始化失败（workspace_mode={requested}）：{last_error or '未知原因'}")

    manifest = remote_manifest_text(
        project=project, goal=goal, exp=exp, idea=idea, seed=stats, source=source, env=env, remote_dir=workspace
    )
    remote_ssh.write_file(target, f"{workspace.rstrip('/')}/EXPERIMENT.md", manifest)
    exp.workspace = workspace
    exp.remote_dir = workspace
    if exp.env_id is None:
        exp.env_id = env.id
    stats["requested"] = requested
    return workspace, stats

def create_experiment_workspace(db: Session, settings: Settings | None, *, project: Project, goal: Goal,
                                exp: Experiment, idea: dict | None = None,
                                env: TrainingEnv | None = None) -> tuple[Path | str, dict]:
    """创建并初始化实验工作目录，把绝对路径写回 exp.workspace。

    - 项目未绑定训练环境：本地工作目录（原模拟模式行为，返回值首项为 Path）；
    - 项目绑定训练环境（project.env_id 非空且 env 存在）：远端工作目录（返回值首项为 str，
      如 ``/tmp/orbit/p1/g2/exp-000001``），清单一并写到远端 EXPERIMENT.md。
    """
    resolved_env = env
    if resolved_env is None and project.env_id:
        resolved_env = db.get(TrainingEnv, project.env_id)
    if project.env_id and resolved_env is not None:
        return _create_remote_workspace(db, settings, project=project, goal=goal, exp=exp, idea=idea, env=resolved_env)
    ws = experiment_workspace_dir(settings, project.id, goal.id, exp.serial)
    ws.mkdir(parents=True, exist_ok=True)
    source = training_dir_for(db, project.owner_id)
    seed = seed_from_source(ws, source)
    seed["mode"] = "local"
    seed["requested"] = "sim"
    write_manifest(ws, project=project, goal=goal, exp=exp, idea=idea, seed=seed, source=source)
    exp.workspace = str(ws)
    return ws, seed
