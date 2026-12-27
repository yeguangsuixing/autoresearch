"""远端真实训练执行引擎（SSH 远端裸机，平台直连，无调度器）。

真实模式的实验生命周期：
1. 派发时由 ``workspace.create_experiment_workspace`` 在远端创建独立工作目录并从参考工程复制代码；
2. 执行者 Agent 修改代码并写 ``orbit_metrics.py`` 后，本模块 ``submit_remote_job`` 生成 ``run.sh``
   并通过 ``setsid nohup bash run.sh`` 提交后台训练（run.sh 写 ``orbit.pid`` / ``orbit.exit`` /
   ``train.log``）；
3. ``tick_goal`` 每轮调用 ``poll_goal``：一条批量 bash 命令轮询该环境下全部活跃实验的退出码、
   进程存活、日志大小与 ``orbit_metrics.py`` 是否存在；按需拉取 ``train.log`` 增量并执行
   ``python orbit_metrics.py`` 采集指标；
4. 退出后由 ``sim.finish_experiment(..., real=True)`` 按真实指标走完成逻辑；
5. 取消 / 终止时 ``kill_remote_experiment`` 在远端 kill 进程组。

约束：
- 所有远端访问都走 ``remote_ssh`` 的 run / read_file / read_range / write_file / stat / listdir，
  便于测试 monkeypatch；
- 任何 SSH 异常都在本模块内捕获并记录，不向调度线程抛出；
- 轮询间隔、失败退避与指标采集节奏用模块级 dict + threading.Lock 保护（tick 可能被后台线程
  与 /sim/tick 并发调用）。
"""

from __future__ import annotations

import json
import logging
import math
import shlex
import threading
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import local_str, utcnow
from app.models import Checkpoint, Experiment, Goal, Project, TrainingEnv
from app.services import remote_ssh
from app.services import training_env as training_env_svc

log = logging.getLogger("orbit")

REMOTE_LOG_LIMIT = 32 * 1024  # exp.remote_log 保留的文本尾部上限（字符）
REMOTE_LOG_CHUNK = 64 * 1024  # 每次 read_range 拉取日志增量上限（字节）
METRIC_POINTS_LIMIT = 5000  # remote_metrics.points 最多保留的指标点数
METRICS_TIMEOUT_SECONDS = 15.0  # 执行 orbit_metrics.py 的超时

CHECKPOINT_GLOB = "epoch-*.pt"
# 训练中 checkpoint 评估支持的命名模式：epoch 型 / step 型 / 通用 checkpoint 前缀
EVAL_CHECKPOINT_GLOBS = (
    "epoch-*.pt", "step-*.pt", "checkpoint-*.pt", "ckpt-*.pt",
    "epoch-*.pth", "step-*.pth", "checkpoint-*.pth", "ckpt-*.pth",
)
CHECKPOINT_EVAL_SCRIPT = "orbit_eval.py"
CHECKPOINT_EVAL_TIMEOUT_SECONDS = 600.0
CHECKPOINT_SCAN_INTERVAL_SECONDS = 15.0
CHECKPOINT_MAX_EVAL = 12
TEST_EVAL_MAX_BYTES = 200 * 1024 * 1024  # 传给测试环境的 checkpoint 上限
TEST_EVAL_TIMEOUT_SECONDS = 600.0
_ckpt_scan_at: dict[tuple[int, int], float] = {}
_ckpt_tried: dict[tuple[int, int], set[str]] = {}
_ckpt_attempts: dict[tuple[int, int], dict[str, int]] = {}
METRICS_FORCE_INTERVAL_SECONDS = 20.0  # 距上次指标采集超过该秒数时强制再采集
VANISH_GRACE_SECONDS = 30.0  # 提交后多少秒内未发现进程仍视为启动中
POLL_BACKOFF_SECONDS = 5.0  # SSH 轮询失败后的最短退避时间

_poll_lock = threading.Lock()
_last_poll: dict[tuple[int, int], float] = {}  # (env_id, goal_id) -> 上次轮询 monotonic
_backoff: dict[tuple[int, int], float] = {}  # (env_id, goal_id) -> 退避截止 monotonic
_metrics_rhythm: dict[tuple[int, int], dict] = {}  # (goal_id, exp_serial) -> {"at", "polls"}


# ---------------------------------------------------------------- 通用工具
def _effective_settings(settings):
    return settings if settings is not None else get_settings()


def _secret_of(settings) -> str | None:
    if settings is None:
        return None
    return getattr(settings, "fernet_secret", None) or None


def _command_timeout(settings) -> float:
    raw = getattr(settings, "ssh_command_timeout_seconds", 20.0) if settings is not None else 20.0
    try:
        value = float(raw) if raw is not None else 20.0
    except (TypeError, ValueError):
        value = 20.0
    return value if value > 0 else 20.0


def _launch_timeout(settings) -> float:
    """远端实验多久仍无 pid / 日志 / 退出码就判「未启动」。"""
    return max(60.0, float(getattr(settings, "remote_launch_timeout_seconds", 600.0) or 600.0))


def _poll_interval(settings) -> float:
    raw = getattr(settings, "ssh_poll_interval_seconds", 5.0) if settings is not None else 5.0
    try:
        return float(raw) if raw is not None else 5.0
    except (TypeError, ValueError):
        return 5.0


def reset_poll_state() -> None:
    """清空模块级轮询缓存（测试 / 冒烟脚本用）。"""
    with _poll_lock:
        _last_poll.clear()
        _backoff.clear()
        _metrics_rhythm.clear()


def project_remote_dir(env: TrainingEnv, project_id: int) -> str:
    """同项目在远端的工作根目录：``<remote_root>/p<project>``（其下是本项目各目标与实验目录）。"""
    root = str(getattr(env, "remote_root", "") or "").strip() or "/tmp/orbit"
    return f"{root.rstrip('/')}/p{int(project_id)}"


def experiment_remote_dir(env: TrainingEnv, project_id: int, goal_id: int, serial: int) -> str:
    """实验远端工作目录：``<remote_root>/p<project>/g<goal>/exp-<序号>``。"""
    return f"{project_remote_dir(env, project_id)}/g{int(goal_id)}/exp-{int(serial):06d}"


def _goal_log(goal: Goal, line: str, *, dedupe: bool = False) -> bool:
    """向 goal.log 头部插入一行；dedupe=True 且与当前首行相同时不重复插入。返回是否插入。"""
    log_lines = list(goal.log or [])
    if dedupe and log_lines and log_lines[0] == line:
        return False
    log_lines.insert(0, line)
    goal.log = log_lines
    return True


def _last_log_line(text: str | None, limit: int = 200) -> str:
    for line in reversed((text or "").splitlines()):
        stripped = line.strip()
        if stripped:
            return stripped if len(stripped) <= limit else stripped[: limit - 1] + "…"
    return ""


def _finite_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _metric_names(project_or_goal) -> list[str]:
    from app.services.sim import metric_names

    return metric_names(project_or_goal)


def _metric_keys(project_or_goal) -> list[str]:
    """orbit_metrics.py 输出的指标键：唤醒 / 识别项目使用 schema 键名，其余沿用指标名（目标按其版本快照）。"""
    from app.services.metric_schema import (
        goal_metric_defs,
        goal_task_type,
        is_custom_metric_task,
        project_metric_defs,
        project_task_type,
    )

    if hasattr(project_or_goal, "config_version_id"):
        tt = goal_task_type(project_or_goal)
        defs = goal_metric_defs(project_or_goal)
    else:
        tt = project_task_type(project_or_goal)
        defs = project_metric_defs(project_or_goal)
    if is_custom_metric_task(tt):
        return [d.get("test_metric") or d["name"] for d in defs]
    return _metric_names(project_or_goal)


# ---------------------------------------------------------------- 提交远端任务
def _exp_gpu_devices(exp: Experiment) -> list[str]:
    raw = getattr(exp, "devices", None)
    if isinstance(raw, list):
        vals = [str(x).strip() for x in raw if str(x or "").strip()]
        if vals:
            return vals
    device = str(getattr(exp, "device", None) or "").strip()
    return [device] if device else []


def _exp_gpu_ids(exp: Experiment) -> list[str]:
    ids: list[str] = []
    for label in _exp_gpu_devices(exp):
        parts = label.split()
        if len(parts) >= 2 and parts[0].upper() == "GPU" and parts[1].isdigit() and parts[1] not in ids:
            ids.append(parts[1])
    return ids


def _gpu_env_exports(exp: Experiment | None) -> list[str]:
    if exp is None:
        return []
    ids = _exp_gpu_ids(exp)
    if not ids:
        return []
    joined = ",".join(ids)
    return [
        f"export CUDA_VISIBLE_DEVICES={joined}",
        f"export ORBIT_GPU_IDS={joined}",
        f"export ORBIT_GPU_COUNT={len(ids)}",
    ]


def build_run_command(project: Project, exp: Experiment) -> str:
    """训练启动命令：优先项目默认命令模板（支持占位符），否则平台默认模板。"""
    script = "train_enhance.py" if int(project.domain or 0) == 1 else "train.py"
    gpu_labels = _exp_gpu_devices(exp)
    gpu_ids = _exp_gpu_ids(exp)
    is_gpu = any(str(x).upper().startswith("GPU") for x in gpu_labels)
    device = "gpu" if is_gpu else "cpu"
    seed = 42 + int(exp.serial) % 500
    template = str(getattr(project, "run_command", None) or "").strip()
    if template:
        command = template
        replacements = {
            "{seed}": str(seed),
            "{device}": device,
            "{script}": script,
            "{serial}": str(getattr(exp, "serial", 0) or 0),
            "{config}": "config.yaml",
            "{gpu_count}": str(len(gpu_ids) if gpu_ids else (1 if is_gpu else 0)),
            "{gpu_ids}": ",".join(gpu_ids),
            "{devices}": ",".join(gpu_labels) if gpu_labels else device,
            "{cuda_visible_devices}": ",".join(gpu_ids),
        }
        for key, value in replacements.items():
            command = command.replace(key, value)
        return command
    return (
        f"python {script} --config config.yaml --seed {seed} "
        f"--device {device} --threads 8"
    )


def build_run_script(env: TrainingEnv, command: str, exp: Experiment | None = None) -> str:
    """生成远端 ``run.sh`` 内容（LF 换行）；包含本实验 GPU 可见性环境变量。"""
    lines = [
        "#!/usr/bin/env bash",
        'cd "$(dirname "$0")" || exit 1',
        "echo $$ > orbit.pid",
    ]
    activate = (getattr(env, "activate_cmd", None) or "").strip()
    if activate:
        lines.append(activate)
    lines.extend(_gpu_env_exports(exp))
    lines.extend([
        f"{command} > train.log 2>&1",
        "code=$?",
        'echo "$code" > orbit.exit',
        'exit "$code"',
    ])
    return "\n".join(lines) + "\n"


def build_launch_command(env, remote_dir: str, exp: Experiment | None = None) -> str:
    """生成远端启动命令：激活命令与 GPU 可见性环境变量作用于启动 shell 本身。"""
    activate = (getattr(env, "activate_cmd", None) or "").strip()
    prefix = f"{activate} ; " if activate else ""
    exports = _gpu_env_exports(exp)
    launch_env = ("; ".join(exports) + "; ") if exports else ""
    return (
        f"{prefix}{launch_env}cd {shlex.quote(remote_dir)} && rm -f orbit.exit train.log && "
        "( if command -v setsid >/dev/null 2>&1; "
        "then setsid nohup bash run.sh </dev/null >/dev/null 2>&1 & "
        "else nohup bash run.sh </dev/null >/dev/null 2>&1 & fi ) ; echo launched"
    )


CHECKPOINT_GLOBS = ("*.pt", "*.pth", "*.ckpt", "*.safetensors", "*.bin")
CHECKPOINT_MAX_FILES = 50
CHECKPOINT_MAX_BYTES = 2 * 1024 ** 3
CHECKPOINT_TIMEOUT = 8.0


def parse_checkpoint_listing(stdout: str) -> list[tuple[str, int]]:
    """解析远端 ``字节数\t路径`` 输出；非法行忽略。"""
    out: list[tuple[str, int]] = []
    for raw in (stdout or "").splitlines():
        size_text, sep, path = raw.strip().partition("\t")
        if not sep:
            continue
        size_text, path = size_text.strip(), path.strip()
        if not size_text.isdigit() or not path:
            continue
        out.append((path, int(size_text)))
    return out


def _checkpoint_scan_command(remote_dir: str, limit: int = CHECKPOINT_MAX_FILES) -> str:
    q = shlex.quote(remote_dir)
    names = " -o ".join(f"-name '{g}'" for g in CHECKPOINT_GLOBS)
    return (
        f"find {q} -type f \\( {names} \\) -size -{CHECKPOINT_MAX_BYTES}c "
        "-exec sh -c 'for f do printf \"%s\\t%s\\n\" \"$(wc -c < \"$f\")\" \"$f\"; done' sh {} + "
        f"2>/dev/null | head -n {int(limit)}"
    )


def register_checkpoints(session: Session, goal: Goal, exp: Experiment, target, remote_dir: str) -> int:
    """扫描远端实验目录并登记权重文件（幂等）。返回新增条数。"""
    try:
        res = remote_ssh.run(target, _checkpoint_scan_command(remote_dir), timeout=CHECKPOINT_TIMEOUT, max_output=20000)
    except Exception as exc:  # noqa: BLE001 采集失败不影响实验判定
        log.warning("登记 checkpoint 失败 #%s：%s", exp.serial, exc)
        return 0
    entries = parse_checkpoint_listing(getattr(res, "stdout", "") or "")[:CHECKPOINT_MAX_FILES]
    if not entries:
        return 0
    rows = list(session.scalars(select(Checkpoint).where(Checkpoint.experiment_id == exp.id)).all())
    existing = {str(c.path) for c in rows}
    has_evaluated = any(isinstance(c.metrics, dict) and c.metrics for c in rows)
    added = 0
    for path, size in entries:
        base = path.rsplit("/", 1)[-1]
        if path in existing:
            continue
        if has_evaluated and base in ("best.pt", "loss-best.pt"):
            continue  # 评估后的别名副本，不单独登记
        session.add(Checkpoint(
            firm_id=goal.firm_id, experiment_id=exp.id, path=path,
            size_mb=round(size / 1024 ** 2, 3), protected=True,
        ))
        existing.add(path)
        added += 1
    if added:
        _goal_log(goal, "#%s 已登记 %s 个权重文件" % (exp.serial, added), dedupe=True)
    return added


def submit_remote_job(db: Session, settings, project: Project, goal: Goal, exp: Experiment, env: TrainingEnv) -> bool:
    """在远端目录写入 run.sh 并以 setsid/nohup 后台启动训练；失败时置 remote_status='error' 并返回 False。

    若远端实验目录已存在工作区 Agent 创建的 run.sh，则保留原文件、不覆盖，直接 ``bash run.sh`` 启动；
    只有不存在（或为空文件）时才生成平台默认 run.sh。
    """
    if env is None:
        exp.remote_status = "error"
        return False
    remote_dir = exp.remote_dir or experiment_remote_dir(env, project.id, goal.id, exp.serial)
    try:
        target = training_env_svc.target_for(env, secret=_secret_of(settings))
    except Exception as exc:  # noqa: BLE001 凭据解密 / 目标构造失败
        log.warning("提交远端任务失败 #%s：%s", exp.serial, exc)
        exp.remote_status = "error"
        return False
    run_sh_path = f"{remote_dir}/run.sh"
    custom_run_sh = False
    try:
        info = remote_ssh.stat(target, run_sh_path)
        if info and not info.get("is_dir"):
            size = info.get("size")
            custom_run_sh = size is None or int(size) > 0
    except Exception as exc:  # noqa: BLE001 检查已有脚本失败时按不存在处理，后续写入/启动会给出真实错误
        log.warning("提交远端任务前检查已有 run.sh 失败 #%s：%s", exp.serial, exc)
        custom_run_sh = False
    gpu_count = len(_exp_gpu_ids(exp)) or (1 if any(str(x).upper().startswith("GPU") for x in _exp_gpu_devices(exp)) else 0)
    if custom_run_sh:
        command = "bash run.sh"
        script = ""
        log.info("提交远端任务 #%s：检测到工作区已有 run.sh，保留不覆盖并直接使用", exp.serial)
    else:
        if gpu_count > 1 and not str(getattr(project, "run_command", None) or "").strip():
            raise ValueError(
                "多 GPU 实验需要先在项目配置「默认训练启动命令」（支持 {gpu_count}/{gpu_ids}/{devices}/{cuda_visible_devices} 占位符），"
                "或由执行者 Agent 在实验目录提供 run.sh"
            )
        command = build_run_command(project, exp)
        script = build_run_script(env, command, exp)
    try:
        if not custom_run_sh:
            remote_ssh.write_file(target, run_sh_path, script)
        # 优先用 setsid 让训练脱离会话（Linux 上 kill -TERM -- -$pid 可按进程组终止）；没有 setsid 的环境
        # （如 Git Bash / 精简容器）退回 nohup 后台启动，命令本身仍返回 launched。
        launch = build_launch_command(env, remote_dir, exp)
        result = remote_ssh.run(target, launch, timeout=_command_timeout(settings))
    except Exception as exc:  # noqa: BLE001 远端写入 / 执行失败
        log.warning("提交远端任务失败 #%s：%s", exp.serial, exc)
        exp.remote_status = "error"
        return False
    if result.exit_code != 0 or "launched" not in (result.stdout or ""):
        detail = (result.stderr or result.stdout or "").strip()[:200]
        log.warning("提交远端任务失败 #%s（退出码 %s）：%s", exp.serial, result.exit_code, detail)
        exp.remote_status = "error"
        return False
    exp.env_id = env.id
    exp.remote_dir = remote_dir
    exp.remote_status = "submitted"
    exp.launch_state = "submitted"
    exp.remote_started_at = utcnow()
    exp.remote_command = f"cd {remote_dir}\n{command}"
    exp.remote_pid = None
    exp.remote_exit = None
    exp.remote_finished_at = None
    exp.remote_log = None
    exp.remote_log_bytes = None
    exp.remote_metrics = None
    exp.remote_check_at = None
    exp.workspace = remote_dir
    return True


# ---------------------------------------------------------------- 批量轮询远端状态
def _build_poll_script(entries: list[tuple[int, str]]) -> str:
    """生成一条批量 bash 命令：输出每个实验目录的 exit / pid / alive / logsize / metrics。

    输出格式（每个实验一段，行标记便于解析）::

        @@EXP 1
        exit=0            # 或 missing
        pid=12345         # 或 missing
        alive=1           # kill -0 存活为 1，否则 0
        logsize=2048      # train.log 字节数（不存在为 0）
        metrics=1         # orbit_metrics.py 是否存在
    """
    lines: list[str] = []
    for serial, remote_dir in entries:
        q = shlex.quote(remote_dir)
        lines.extend([
            f"d={q}",
            f"printf '@@EXP {int(serial)}\\n'",
            "if [ -f \"$d/orbit.exit\" ]; then printf 'exit=%s\\n' \"$(tr -d '[:space:]' < \"$d/orbit.exit\" 2>/dev/null)\"; "
            "else printf 'exit=missing\\n'; fi",
            "if [ -f \"$d/orbit.pid\" ]; then p=$(tr -dc '0-9' < \"$d/orbit.pid\" 2>/dev/null); "
            "if [ -n \"$p\" ]; then printf 'pid=%s\\n' \"$p\"; "
            "if kill -0 \"$p\" 2>/dev/null; then printf 'alive=1\\n'; else printf 'alive=0\\n'; fi; "
            "else printf 'pid=missing\\nalive=0\\n'; fi; else printf 'pid=missing\\nalive=0\\n'; fi",
            "if [ -f \"$d/train.log\" ]; then printf 'logsize=%s\\n' "
            "\"$(wc -c < \"$d/train.log\" 2>/dev/null | tr -d '[:space:]')\"; "
            "else printf 'logsize=0\\n'; fi",
            "if [ -f \"$d/orbit_metrics.py\" ]; then printf 'metrics=1\\n'; else printf 'metrics=0\\n'; fi",
            "if [ -f \"$d/orbit_eval.py\" ]; then printf 'eval=1\\n'; else printf 'eval=0\\n'; fi",
        ])
    return "\n".join(lines) + "\n"


def _parse_poll_output(stdout: str) -> dict[int, dict]:
    parsed: dict[int, dict] = {}
    current: dict | None = None
    for raw in (stdout or "").splitlines():
        line = raw.strip()
        if line.startswith("@@EXP "):
            try:
                serial = int(line[6:].strip())
            except ValueError:
                current = None
                continue
            current = {"exit": None, "pid": None, "alive": False, "logsize": 0, "metrics": False, "eval": False}
            parsed[serial] = current
            continue
        if current is None or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key == "exit":
            if value and value != "missing":
                try:
                    current["exit"] = int(value)
                except ValueError:
                    current["exit"] = -1
        elif key == "pid":
            if value and value != "missing":
                try:
                    current["pid"] = int(value)
                except ValueError:
                    current["pid"] = None
        elif key == "alive":
            current["alive"] = value == "1"
        elif key == "logsize":
            try:
                current["logsize"] = max(0, int(value))
            except ValueError:
                current["logsize"] = 0
        elif key == "metrics":
            current["metrics"] = value == "1"
        elif key == "eval":
            current["eval"] = value == "1"
    return parsed


# ---------------------------------------------------------------- 指标采集与解析
def parse_metric_lines(stdout: str) -> list[dict]:
    """解析 orbit_metrics.py 的 stdout：每行一个 JSON 指标点，解析失败的行忽略。"""
    points: list[dict] = []
    for raw in (stdout or "").splitlines():
        line = raw.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except Exception:  # noqa: BLE001 非法 JSON 行忽略
            continue
        if not isinstance(obj, dict):
            continue
        name = obj.get("name")
        value = obj.get("value")
        if not isinstance(name, str) or not name.strip():
            continue
        if not _finite_number(value):
            continue
        point: dict = {"name": name.strip(), "value": float(value)}
        test_name = obj.get("test")
        if isinstance(test_name, str) and test_name.strip():
            point["test"] = test_name.strip()
        for key in ("step", "epoch", "total_epochs", "total_steps"):
            raw_num = obj.get(key)
            if not _finite_number(raw_num):
                continue
            if key in ("epoch", "total_epochs", "total_steps") or float(raw_num).is_integer():
                point[key] = int(raw_num)
            else:
                point[key] = float(raw_num)
        raw_unit = obj.get("unit")
        if isinstance(raw_unit, str) and raw_unit.strip().lower() in ("epoch", "step"):
            point["unit"] = raw_unit.strip().lower()
        points.append(point)
    return points


def _point_key(point: dict):
    name = point.get("name")
    test = point.get("test") or ""
    step = point.get("step")
    epoch = point.get("epoch")
    if step is None and epoch is None:
        return None
    return (name, test, step, epoch)


def _metrics_key(goal: Goal, exp: Experiment) -> tuple[int, int]:
    return (int(goal.id or 0), int(exp.serial or 0))


def _apply_metrics(exp: Experiment, new_points: list[dict], now) -> None:
    current = exp.remote_metrics if isinstance(exp.remote_metrics, dict) else {}
    points = [dict(p) for p in (current.get("points") or []) if isinstance(p, dict)]
    latest: dict = dict(current.get("latest") or {}) if isinstance(current.get("latest"), dict) else {}
    raw_test_latest = current.get("test_latest")
    test_latest: dict = {
        str(k): dict(v) for k, v in raw_test_latest.items() if isinstance(v, dict)
    } if isinstance(raw_test_latest, dict) else {}
    index: dict = {}
    for i, point in enumerate(points):
        key = _point_key(point)
        if key is not None:
            index[key] = i
    for point in new_points:
        key = _point_key(point)
        if key is not None and key in index:
            points[index[key]] = dict(point)
        else:
            if key is not None:
                index[key] = len(points)
            points.append(dict(point))
        test_name = point.get("test")
        if isinstance(test_name, str) and test_name.strip():
            bucket = test_latest.setdefault(test_name.strip(), {})
            bucket[point["name"]] = point["value"]
        else:
            latest[point["name"]] = point["value"]
    if len(points) > METRIC_POINTS_LIMIT:
        points = points[-METRIC_POINTS_LIMIT:]
    series: dict[str, list] = {}
    for point in points:
        item = {k: point[k] for k in
                ("step", "epoch", "total_epochs", "total_steps", "value", "test", "unit") if k in point}
        item["name"] = point.get("name")
        series.setdefault(str(point.get("name")), []).append(item)
    exp.remote_metrics = {
        "points": points,
        "latest": latest,
        "test_latest": test_latest,
        "series": series,
        "updated_at": local_str(now) or str(now),
    }
    _update_progress(exp, new_points, points)


def _checkpoint_scan_script(remote_dir: str) -> str:
    q = shlex.quote(remote_dir)
    patterns = " ".join(EVAL_CHECKPOINT_GLOBS)
    return (
        f"cd {q} || exit 0\n"
        f"for f in {patterns}; do\n"
        "  [ -f \"$f\" ] || continue\n"
        "  printf '%s %s\\n' \"$f\" \"$(wc -c < \"$f\" 2>/dev/null | tr -d '[:space:]')\"\n"
        "done | sort -u | head -" + str(CHECKPOINT_MAX_EVAL) + "\n"
    )


def _list_checkpoints(target, remote_dir: str) -> list[tuple[str, int]]:
    try:
        res = remote_ssh.run(target, _checkpoint_scan_script(remote_dir), timeout=_command_timeout(get_settings()))
    except Exception as exc:  # noqa: BLE001
        log.warning("扫描 checkpoint 失败 %s：%s", remote_dir, exc)
        return []
    out: list[tuple[str, int]] = []
    for raw in (res.stdout or "").splitlines():
        parts = raw.strip().split()
        if len(parts) != 2 or not parts[0].endswith((".pt", ".pth", ".ckpt")):
            continue
        try:
            out.append((parts[0], max(0, int(parts[1]))))
        except ValueError:
            continue
    return out


def _parse_eval_output(stdout: str) -> tuple[dict, int | None, float | None, int | None]:
    metrics: dict[str, float] = {}
    epoch = None
    step = None
    loss = None
    for raw in (stdout or "").splitlines():
        line = raw.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        if epoch is None and isinstance(obj.get("epoch"), int) and not isinstance(obj.get("epoch"), bool):
            epoch = obj["epoch"]
        if step is None and isinstance(obj.get("step"), int) and not isinstance(obj.get("step"), bool):
            step = obj["step"]
        if loss is None and isinstance(obj.get("loss"), (int, float)) and not isinstance(obj.get("loss"), bool):
            loss = float(obj["loss"])
        name = str(obj.get("name") or "").strip()
        value = obj.get("value")
        if name and isinstance(value, (int, float)) and not isinstance(value, bool):
            metrics[name] = float(value)
    return metrics, epoch, loss, step


def _eval_checkpoint(
    target, env: TrainingEnv, remote_dir: str, name: str,
) -> tuple[dict, int | None, float | None, int | None, bool]:
    activate = (getattr(env, "activate_cmd", None) or "").strip()
    prefix = f"{activate} && " if activate else ""
    command = (
        f"cd {shlex.quote(remote_dir)} && {prefix}"
        f"python {CHECKPOINT_EVAL_SCRIPT} --checkpoint {shlex.quote(name)} --split dev"
    )
    try:
        res = remote_ssh.run(target, command, timeout=CHECKPOINT_EVAL_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001
        log.warning("评估 checkpoint 失败 %s/%s：%s", remote_dir, name, exc)
        return {}, None, None, None, False
    metrics, epoch, loss, step = _parse_eval_output(res.stdout)
    if res.exit_code != 0 or not metrics:
        detail = (res.stderr or res.stdout or "").strip()[:200]
        log.warning("评估 checkpoint 失败 %s/%s（退出码 %s）：%s", remote_dir, name, res.exit_code, detail)
        return metrics, epoch, loss, step, False
    return metrics, epoch, loss, step, True


def _test_env_of(session: Session, project: Project) -> TrainingEnv | None:
    test_id = getattr(project, "test_env_id", None)
    if not test_id:
        return None
    return session.get(TrainingEnv, test_id)


def _test_workspace_dir(test_env: TrainingEnv, project: Project, goal: Goal, exp: Experiment) -> str:
    root = str(getattr(test_env, "remote_root", "") or "/tmp/orbit").rstrip("/")
    return f"{root}/p{int(project.id)}/g{int(goal.id)}/exp-{int(exp.serial):06d}"


def _ensure_test_workspace(target, test_env: TrainingEnv, project: Project, goal: Goal,
                           exp: Experiment) -> tuple[str, str]:
    """测试环境上的镜像实验目录：checkpoint 由用户保证存在；缺评估脚本时从测试环境参考工程补代码（不复制权重）。"""
    mirror = _test_workspace_dir(test_env, project, goal, exp)
    try:
        info = remote_ssh.stat(target, mirror.rstrip("/") + "/" + CHECKPOINT_EVAL_SCRIPT)
    except Exception:  # noqa: BLE001
        info = None
    if info and not info.get("is_dir"):
        return mirror, ""
    base = (getattr(test_env, "reference_dir", "") or "").strip().rstrip("/")
    if not base:
        return mirror, ""
    from app.services import workspace as workspace_svc

    seed = remote_ssh.run(target, workspace_svc.remote_seed_script(mirror, base, []), timeout=60.0)
    if seed.exit_code != 0:
        detail = (seed.stderr or seed.stdout or "").strip()[:200]
        return mirror, f"测试环境评估脚本初始化失败：{detail}"
    return mirror, ""


def _training_checkpoint_meta(target, remote_dir: str) -> dict[str, dict]:
    """读取训练机 checkpoints.jsonl，作为测试环境评估结果里 epoch/step/loss 的兜底。"""
    try:
        raw = remote_ssh.read_file(target, remote_dir.rstrip("/") + "/checkpoints.jsonl", max_bytes=512 * 1024)
    except Exception:  # noqa: BLE001
        return {}
    meta: dict[str, dict] = {}
    for line in (raw or b"").decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        name = str(obj.get("file") or "").rsplit("/", 1)[-1]
        if not name:
            continue
        epoch = obj.get("epoch")
        step = obj.get("step")
        loss = obj.get("loss")
        meta[name] = {
            "epoch": int(epoch) if isinstance(epoch, int) and not isinstance(epoch, bool) else None,
            "step": int(step) if isinstance(step, int) and not isinstance(step, bool) else None,
            "loss": float(loss) if isinstance(loss, (int, float)) and not isinstance(loss, bool) else None,
        }
    return meta


def _sync_checkpoints(session: Session, goal: Goal, exp: Experiment, target, env: TrainingEnv,
                      remote_dir: str, *, limit: int = 1) -> bool:
    """扫描训练机上的新 checkpoint，在项目测试环境的镜像目录里评估（checkpoint 由用户保证已同步）。"""
    project = goal.project
    test_env = _test_env_of(session, project)
    if test_env is None or int(test_env.id) == int(env.id):
        return False
    secret = getattr(get_settings(), "fernet_secret", None)
    try:
        test_target = training_env_svc.target_for(test_env, secret=secret)
    except Exception as exc:  # noqa: BLE001
        log.warning("测试环境连接配置失败 %s：%s", test_env.id, exc)
        return False
    mirror, ws_error = _ensure_test_workspace(test_target, test_env, project, goal, exp)
    if ws_error:
        log.warning("测试环境评估目录准备失败 %s：%s", mirror, ws_error)
        return False

    files = _list_checkpoints(target, remote_dir)
    if not files:
        return False
    key = _metrics_key(goal, exp)
    tried = _ckpt_tried.setdefault(key, set())
    attempts = _ckpt_attempts.setdefault(key, {})
    existing = set(session.scalars(
        select(Checkpoint.path).where(Checkpoint.experiment_id == exp.id)
    ).all())
    meta = _training_checkpoint_meta(target, remote_dir)
    created = 0
    for name, size in files:
        path = remote_dir.rstrip("/") + "/" + name
        if path in existing or name in tried:
            continue
        try:
            info = remote_ssh.stat(test_target, mirror.rstrip("/") + "/" + name)
        except Exception:  # noqa: BLE001
            info = None
        if not info or info.get("is_dir"):
            attempts[name] = attempts.get(name, 0) + 1
            if attempts[name] >= 3:
                tried.add(name)
                log.warning("checkpoint 未同步到测试环境 %s/%s，跳过评估", mirror, name)
            continue
        metrics, epoch, loss, step, ok = _eval_checkpoint(test_target, test_env, mirror, name)
        meta_info = meta.get(name) if isinstance(meta.get(name), dict) else {}
        if epoch is None:
            epoch = meta_info.get("epoch")
        if step is None:
            step = meta_info.get("step")
        if loss is None:
            loss = meta_info.get("loss")
        tried.add(name)
        if not ok:
            continue
        session.add(Checkpoint(
            firm_id=goal.firm_id, experiment_id=exp.id, path=path,
            size_mb=round(size / (1024 * 1024), 3), protected=False,
            epoch=epoch, step=step, loss=loss, metrics=metrics, role="other", evaluated_at=utcnow(),
        ))
        created += 1
        if created >= limit:
            break
    return created > 0


def _evaluate_on_test_env(session: Session, goal: Goal, exp: Experiment, project: Project,
                          checkpoint_name: str | None, settings) -> dict | None:
    """在项目绑定的测试环境镜像目录里，对 metric-best checkpoint 跑 orbit_eval --split test。"""
    test_env = _test_env_of(session, project)
    if test_env is None:
        return None
    secret = getattr(settings, "fernet_secret", None) if settings is not None else None
    try:
        target = training_env_svc.target_for(test_env, secret=secret)
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "error": f"测试环境连接配置失败：{exc}"}
    mirror, ws_error = _ensure_test_workspace(target, test_env, project, goal, exp)
    if ws_error:
        return {"status": "error", "error": ws_error}
    name = checkpoint_name or "best.pt"
    try:
        info = remote_ssh.stat(target, mirror.rstrip("/") + "/" + name)
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "error": f"读取测试环境 checkpoint 失败：{exc}"}
    if not info or info.get("is_dir"):
        return {"status": "missing", "error": f"测试环境未找到 {name}（需用户保证 checkpoint 已同步）"}
    activate = (getattr(test_env, "activate_cmd", None) or "").strip()
    prefix = f"{activate} && " if activate else ""
    command = (
        f"cd {shlex.quote(mirror)} && {prefix}"
        f"python {CHECKPOINT_EVAL_SCRIPT} --checkpoint {shlex.quote(name)} --split test"
    )
    try:
        res = remote_ssh.run(target, command, timeout=TEST_EVAL_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "error": f"测试环境评估异常：{exc}"}
    metrics, _epoch, _loss, _step = _parse_eval_output(res.stdout)
    if res.exit_code != 0 or not metrics:
        detail = (res.stderr or res.stdout or "").strip()[:200]
        return {"status": "error", "error": f"测试环境评估失败：{detail}"}
    return {
        "status": "ok",
        "metrics": metrics,
        "env": test_env.name,
        "eval_dir": mirror,
        "checkpoint": name,
        "checkpoint_bytes": int(info.get("size") or 0),
        "at": local_str(utcnow()),
    }


def _safe_checkpoint_name(name) -> str:
    """校验 checkpoint 文件名：仅接受实验目录内的 .pt/.pth/.ckpt 文件名，拒绝路径穿越。"""
    import fnmatch

    raw = str(name or "").strip()
    if not raw:
        return ""
    base = raw.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not base or base in (".", "..") or ".." in base:
        return ""
    if len(base) > 200:
        return ""
    if not any(fnmatch.fnmatch(base, pat) for pat in EVAL_CHECKPOINT_GLOBS):
        return ""
    return base


def _ensure_checkpoint_evaluated(session: Session, goal: Goal, exp: Experiment, target, env: TrainingEnv,
                                 remote_dir: str, name: str):
    """校验执行者指定的 checkpoint 并确保有 dev 评估记录：存在未评估时由平台补评一次并落库 Checkpoint。

    返回 Checkpoint 行；文件不存在或评估失败返回 None（调用方回退平台默认选优）。
    """
    safe = _safe_checkpoint_name(name)
    if not safe or not remote_dir:
        return None
    path = remote_dir.rstrip("/") + "/" + safe
    existing = session.scalar(
        select(Checkpoint).where(Checkpoint.experiment_id == exp.id, Checkpoint.path == path)
    )
    if existing is not None and isinstance(existing.metrics, dict) and existing.metrics:
        return existing
    try:
        info = remote_ssh.stat(target, path)
    except Exception as exc:  # noqa: BLE001
        log.warning("校验执行者指定 checkpoint 失败 %s：%s", path, exc)
        return None
    if not info or info.get("is_dir"):
        return None
    metrics, epoch, loss, step, ok = _eval_checkpoint(target, env, remote_dir, safe)
    if not ok:
        return None
    meta = _training_checkpoint_meta(target, remote_dir)
    meta_info = meta.get(safe) if isinstance(meta.get(safe), dict) else {}
    if epoch is None:
        epoch = meta_info.get("epoch")
    if step is None:
        step = meta_info.get("step")
    if loss is None:
        loss = meta_info.get("loss")
    if existing is not None:
        existing.metrics = metrics
        existing.epoch = epoch
        existing.step = step
        existing.loss = loss
        existing.evaluated_at = utcnow()
        return existing
    row = Checkpoint(
        firm_id=goal.firm_id, experiment_id=exp.id, path=path,
        size_mb=round(int(info.get("size") or 0) / (1024 * 1024), 3), protected=False,
        epoch=epoch, step=step, loss=loss, metrics=metrics, role="other", evaluated_at=utcnow(),
    )
    session.add(row)
    session.flush()
    return row


def _select_best_checkpoint(session: Session, goal: Goal, exp: Experiment, target, remote_dir: str,
                            *, preferred: str | None = None):
    """按目标主指标选 best（方向感知），并把指标最优/loss 最低复制成训练机上的 best.pt / loss-best.pt。

    ``preferred`` 为执行者监督模式指定的 checkpoint 路径：校验有主指标数值时优先采用（不再按指标自动选优），
    否则回退按指标自动选优。
    """
    from app.services import sim as sim_svc

    session.flush()  # 确保本轮刚评估出的 checkpoint 参与选优（会话 autoflush 关闭）
    rows = list(session.scalars(select(Checkpoint).where(Checkpoint.experiment_id == exp.id)).all())
    if not rows:
        return None
    names = sim_svc.metric_names(goal)
    if not names:
        return None
    primary = names[0]

    def metric_value(row: Checkpoint):
        data = row.metrics if isinstance(row.metrics, dict) else {}
        value = data.get(primary)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    candidates = [r for r in rows if metric_value(r) is not None]
    if not candidates:
        return None
    direction = sim_svc.metric_direction(goal, 0)
    preferred_row = None
    if preferred:
        preferred_row = next((r for r in candidates if str(r.path or "") == str(preferred)), None)
    best = preferred_row if preferred_row is not None else (max if direction == "ge" else min)(candidates, key=metric_value)
    loss_rows = [r for r in candidates if isinstance(r.loss, (int, float))]
    loss_best = min(loss_rows, key=lambda r: float(r.loss)) if loss_rows else None

    try:
        q = shlex.quote
        remote_ssh.run(
            target,
            f"cp -f {q(best.path)} {q(remote_dir.rstrip('/') + '/best.pt')}"
            + (f" && cp -f {q(loss_best.path)} {q(remote_dir.rstrip('/') + '/loss-best.pt')}" if loss_best else ""),
            timeout=_command_timeout(get_settings()),
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("复制最佳 checkpoint 失败 %s：%s", remote_dir, exc)
        return None

    for row in rows:
        if row is best:
            row.role = "metric_best"
            row.protected = True
        elif loss_best is not None and row is loss_best:
            row.role = "loss_best"
            row.protected = True
        else:
            row.role = row.role if row.role in ("metric_best", "loss_best") else "other"
            row.protected = row.role in ("metric_best", "loss_best")
    values = []
    missing = []
    data = best.metrics if isinstance(best.metrics, dict) else {}
    for name in names:
        value = data.get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            values.append(float(value))
        else:
            values.append(None)
            missing.append(name)
    return values, missing, best

def _exit_metrics(project: Project, goal: Goal, exp: Experiment) -> tuple[list[float], list[str], dict | None]:
    """退出码 0 时构造项目指标与按测试集指标：唤醒 / 识别项目优先用 test_latest 聚合，缺失项回退 latest。"""
    from app.services.metric_schema import (
        goal_metric_defs,
        goal_task_type,
        is_custom_metric_task,
        overall_from_test_metrics,
    )
    from app.services.test_sets import test_kind, test_parts

    names = _metric_names(goal)
    project_names = _metric_names(project)
    tt = goal_task_type(goal)
    metrics_data = exp.remote_metrics if isinstance(exp.remote_metrics, dict) else {}
    latest = metrics_data.get("latest") if isinstance(metrics_data.get("latest"), dict) else {}
    raw_test_latest = metrics_data.get("test_latest") if isinstance(metrics_data.get("test_latest"), dict) else {}
    keys = _metric_keys(goal)
    tm: dict | None = None
    overall = None
    if is_custom_metric_task(tt) and raw_test_latest:
        defs = goal_metric_defs(goal)
        kind_by_name = {test_parts(t)[0]: test_kind(t) for t in (goal.tests or [])}
        built: dict = {}
        for tname, bucket in raw_test_latest.items():
            if not isinstance(bucket, dict):
                continue
            if tt == "wake_word":
                # 唤醒 / 误唤醒测试集只取对应指标（唤醒率 / 误唤醒次数）
                allowed = [
                    d.get("test_metric") or d["name"] for d in defs
                    if d.get("test_kind") == kind_by_name.get(str(tname), "")
                ]
            else:
                allowed = keys
            entry = {k: float(bucket[k]) for k in allowed if _finite_number(bucket.get(k))}
            if entry:
                built[str(tname)] = entry
        tm = built or None
        if tm:
            overall = overall_from_test_metrics(tt, tm, goal.tests)
    values: list[float] = []
    missing: list[str] = []
    for i, name in enumerate(names):
        value = None
        if overall is not None and i < len(overall) and _finite_number(overall[i]):
            value = overall[i]
        elif is_custom_metric_task(tt):
            # 回退：优先 latest 中与指标键同名的值，再尝试显示名
            for candidate in (keys[i] if i < len(keys) else None, name):
                if candidate and _finite_number(latest.get(candidate)):
                    value = latest.get(candidate)
                    break
        else:
            value = latest.get(name)
            if not _finite_number(value) and i < len(project_names):
                # 兼容工作区清单按项目当前指标名输出的历史情况
                value = latest.get(project_names[i])
        if not _finite_number(value):
            missing.append(name)
        else:
            values.append(float(value))
    return values, missing, tm


def _update_progress(exp: Experiment, new_points: list[dict], all_points: list[dict]) -> None:
    """按 epoch/total_epochs 或 step/total_steps 更新归一化进度（0-100）及原始单位进度。"""
    for source in (list(reversed(new_points or [])), list(reversed(all_points or []))):
        for point in source:
            point_unit = str(point.get("unit") or "").strip().lower()
            candidates: list[tuple[str, object, object]] = []
            if point_unit == "step":
                candidates.append(("step", point.get("step"), point.get("total_steps")))
            elif point_unit == "epoch":
                candidates.append(("epoch", point.get("epoch"), point.get("total_epochs")))
            else:
                candidates.append(("epoch", point.get("epoch"), point.get("total_epochs")))
                candidates.append(("step", point.get("step"), point.get("total_steps")))
            for unit, current, total in candidates:
                if not _finite_number(current) or not _finite_number(total):
                    continue
                if float(total) <= 0 or float(current) < 0:
                    continue
                pct = int(round(100.0 * float(current) / float(total)))
                exp.length = 100
                exp.t = max(1, min(99, pct))
                metrics = exp.remote_metrics if isinstance(exp.remote_metrics, dict) else {}
                metrics["progress"] = {
                    "unit": unit,
                    "value": int(current) if float(current).is_integer() else float(current),
                    "total": int(total) if float(total).is_integer() else float(total),
                    "percent": pct,
                }
                exp.remote_metrics = metrics
                return


def _collect_metrics(target, env: TrainingEnv, remote_dir: str) -> tuple[list[dict], bool]:
    activate = (getattr(env, "activate_cmd", None) or "").strip()
    prefix = f"{activate} && " if activate else ""
    command = f"cd {shlex.quote(remote_dir)} && {prefix}python orbit_metrics.py"
    try:
        result = remote_ssh.run(target, command, timeout=METRICS_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001
        log.warning("采集远端指标失败（%s）：%s", remote_dir, exc)
        return [], False
    points = parse_metric_lines(result.stdout)
    if result.exit_code != 0:
        detail = (result.stderr or result.stdout or "").strip()[:200]
        log.warning("orbit_metrics.py 退出码 %s（%s）：%s", result.exit_code, remote_dir, detail)
        return points, bool(points)
    return points, True


def _should_collect_metrics(goal: Goal, exp: Experiment, *, exited: bool, log_changed: bool, now_mono: float) -> bool:
    if exited:
        return True
    key = _metrics_key(goal, exp)
    with _poll_lock:
        state = _metrics_rhythm.get(key)
    last_at = float(state.get("at") or 0.0) if state else 0.0
    polls = int(state.get("polls") or 0) if state else 0
    has_data = isinstance(exp.remote_metrics, dict) and bool(exp.remote_metrics)
    if not has_data:
        # 首次采集；若刚尝试过但失败，至少间隔 20 秒再重试
        return last_at <= 0.0 or (now_mono - last_at) > METRICS_FORCE_INTERVAL_SECONDS
    if last_at <= 0.0 or (now_mono - last_at) > METRICS_FORCE_INTERVAL_SECONDS:
        return True
    if log_changed and polls >= 2:
        return True
    return False


def _bump_metrics_poll(goal: Goal, exp: Experiment) -> None:
    key = _metrics_key(goal, exp)
    with _poll_lock:
        state = _metrics_rhythm.setdefault(key, {"at": 0.0, "polls": 0})
        state["polls"] = int(state.get("polls") or 0) + 1


def _mark_metrics_collected(goal: Goal, exp: Experiment) -> None:
    key = _metrics_key(goal, exp)
    with _poll_lock:
        _metrics_rhythm[key] = {"at": time.monotonic(), "polls": 0}


def _drop_metrics_rhythm(goal: Goal, exp: Experiment) -> None:
    key = _metrics_key(goal, exp)
    _ckpt_scan_at.pop(key, None)
    _ckpt_tried.pop(key, None)
    _ckpt_attempts.pop(key, None)
    with _poll_lock:
        _metrics_rhythm.pop(key, None)


# ---------------------------------------------------------------- 轮询失败处理
def _note_poll_failure(goal: Goal, key: tuple[int, int], exc: Exception, interval: float) -> bool:
    with _poll_lock:
        _backoff[key] = time.monotonic() + max(POLL_BACKOFF_SECONDS, interval)
    message = str(exc).strip() or exc.__class__.__name__
    log.warning("goal %s 远端状态轮询失败：%s", getattr(goal, "id", None), message)
    try:
        from sqlalchemy.orm import object_session

        from app.services import ops_notifications

        db = object_session(goal)
        if db is not None:
            ops_notifications.note_env_failure_by_id(db, int(key[0] or 0), message)
    except Exception:  # noqa: BLE001 通知失败不影响轮询
        pass
    return _goal_log(goal, f"远端状态轮询失败：{message[:200]}", dedupe=True)


# ---------------------------------------------------------------- 轮询主流程
def poll_goal(session: Session, settings, goal: Goal, exps: list[Experiment], project: Project,
              env: TrainingEnv, *, transport=None) -> bool:
    """轮询该训练环境下目标内全部活跃真实实验；返回是否有状态变化（完成 / 日志 / 指标 / 状态）。"""
    if env is None:
        return False
    env_id = env.id
    active = [
        e for e in exps
        if e.state == "running" and e.env_id
        and (env_id is None or int(e.env_id) == int(env_id))
        # 准备中的实验还没提交远端训练，远端目录尚未就绪，不参与轮询
        and (e.launch_state or "") != "preparing"
    ]
    if not active:
        return False
    eff_settings = _effective_settings(settings)
    interval = _poll_interval(eff_settings)
    key = (int(env_id or 0), int(goal.id or 0))
    now_mono = time.monotonic()
    with _poll_lock:
        if now_mono < _backoff.get(key, 0.0):
            return False
        if interval > 0:
            last = _last_poll.get(key)
            if last is not None and (now_mono - last) < interval:
                return False
        _last_poll[key] = now_mono
    try:
        target = training_env_svc.target_for(env, secret=_secret_of(settings))
    except Exception as exc:  # noqa: BLE001 凭据解密 / 目标构造失败
        return _note_poll_failure(goal, key, exc, interval)
    entries = [
        (exp, exp.remote_dir or experiment_remote_dir(env, project.id, goal.id, exp.serial))
        for exp in active
    ]
    script = _build_poll_script([(exp.serial, rdir) for exp, rdir in entries])
    try:
        result = remote_ssh.run(target, script, timeout=_command_timeout(eff_settings))
    except Exception as exc:  # noqa: BLE001 远端执行 / 连接失败
        return _note_poll_failure(goal, key, exc, interval)
    # 远端轮询在 goal_lock 外执行：SSH 返回后结束旧事务并刷新状态，避免把用户刚停止/终止的
    # 实验按过期快照继续应用结果。
    try:
        session.commit()
        session.expire_all()
        if goal.state in ("已终止", "已修订", "已达成"):
            return False
    except Exception:  # noqa: BLE001 目标/实验已被删除或会话失效：放弃本轮应用
        return False
    try:
        from sqlalchemy.orm import object_session

        from app.services import ops_notifications

        db = object_session(goal)
        if db is not None:
            ops_notifications.note_env_success(db, env)
    except Exception:  # noqa: BLE001 通知失败不影响轮询
        pass
    status = _parse_poll_output(result.stdout)
    if result.exit_code != 0 and not status:
        detail = (result.stderr or result.stdout or "").strip()[:200] or f"退出码 {result.exit_code}"
        return _note_poll_failure(goal, key, RuntimeError(detail), interval)

    from app.services.sim import finish_experiment

    changed = False
    now = utcnow()
    for exp, remote_dir in entries:
        if exp.state != "running":
            continue
        info = status.get(exp.serial)
        exp.remote_check_at = now
        if info is None:
            continue
        log_changed = False
        logsize = int(info.get("logsize") or 0)
        prev_bytes = int(exp.remote_log_bytes or 0)
        if logsize > prev_bytes:
            offset = prev_bytes if (logsize - prev_bytes) <= REMOTE_LOG_CHUNK else logsize - REMOTE_LOG_CHUNK
            try:
                data = remote_ssh.read_range(
                    target, f"{remote_dir}/train.log", offset=offset, max_bytes=REMOTE_LOG_CHUNK
                )
            except Exception as exc:  # noqa: BLE001 单个实验日志读取失败不影响其它实验
                log.warning("读取远端日志失败 #%s：%s", exp.serial, exc)
                data = None
            if data is not None:
                text = (data or b"").decode("utf-8", errors="replace")
                if text:
                    combined = (exp.remote_log or "") + text
                    if len(combined) > REMOTE_LOG_LIMIT:
                        combined = combined[-REMOTE_LOG_LIMIT:]
                    exp.remote_log = combined
                    log_changed = True
                    changed = True
                exp.remote_log_bytes = logsize

        exited = info.get("exit") is not None
        has_metrics_file = bool(info.get("metrics"))
        if has_metrics_file:
            _bump_metrics_poll(goal, exp)
            if _should_collect_metrics(goal, exp, exited=exited, log_changed=log_changed, now_mono=now_mono):
                points, ok = _collect_metrics(target, env, remote_dir)
                _mark_metrics_collected(goal, exp)
                if ok:
                    _apply_metrics(exp, points, now)
                    changed = True

        if info.get("eval") and str(getattr(exp, "execution_mode", "") or "") != "executor":
            # 执行者监督模式：由执行者在评估阶段用 run_eval 决定评估哪些 checkpoint（平台只提供扫描/评估工具）
            key = _metrics_key(goal, exp)
            if now_mono - _ckpt_scan_at.get(key, 0.0) >= CHECKPOINT_SCAN_INTERVAL_SECONDS:
                _ckpt_scan_at[key] = now_mono
                if _sync_checkpoints(session, goal, exp, target, env, remote_dir, limit=1):
                    changed = True

        exit_code = info.get("exit")
        pid = info.get("pid")
        if pid is not None and exp.remote_pid != pid:
            exp.remote_pid = pid
            changed = True

        if exit_code is not None:
            exp.remote_exit = int(exit_code)
            if exp.remote_finished_at is None:
                exp.remote_finished_at = now
            exp.remote_status = "exited"
            if _supervision_active(exp):
                # 执行者监督接管结束阶段：由监督会话检查状态 / 评估 checkpoint 并调用收口；
                # 监督线程结束/崩溃后本函数会走默认收口兜底
                changed = True
                continue
            finalize_remote_experiment(
                session, settings, goal, exp, project, env,
                transport=transport, target=target,
            )
            changed = True
            _drop_metrics_rhythm(goal, exp)
            continue

        if info.get("alive"):
            if exp.remote_status != "running":
                exp.remote_status = "running"
                changed = True
            continue

        started = exp.remote_started_at or exp.created_at
        elapsed = (now - started).total_seconds() if started is not None else 0.0
        if not exp.remote_status or exp.remote_status == "preparing":
            if elapsed > _launch_timeout(eff_settings):
                from app.services.sim import mark_experiment_unstarted

                mark_experiment_unstarted(
                    session, goal, exp,
                    "服务重启后未发现远端训练进程，本次实验未启动；可在实验报告里重派",
                )
                _drop_metrics_rhythm(goal, exp)
                changed = True
                continue
        if elapsed <= VANISH_GRACE_SECONDS:
            # 提交初期尚未生成 orbit.pid 属正常，继续等待
            continue
        if exp.remote_status == "vanished":
            if exp.remote_finished_at is None:
                exp.remote_finished_at = now
            if _supervision_active(exp):
                changed = True
                continue
            finalize_remote_experiment(
                session, settings, goal, exp, project, env,
                transport=transport, vanished=True, target=target,
            )
            _drop_metrics_rhythm(goal, exp)
            changed = True
        else:
            exp.remote_status = "vanished"
            changed = True
    return changed


def _supervision_active(exp: Experiment) -> bool:
    """执行者监督模式且本进程有活跃监督线程：训练结束阶段交给执行者 Agent，平台不抢先收口。"""
    if str(getattr(exp, "execution_mode", "") or "") != "executor":
        return False
    if exp.id is None:
        return False
    try:
        from app.services import executor_supervisor

        return executor_supervisor.is_active(int(exp.id))
    except Exception:  # noqa: BLE001 监督模块不可用时退回平台默认收口
        return False


def finalize_remote_experiment(session: Session, settings, goal: Goal, exp: Experiment, project: Project,
                               env: TrainingEnv | None, *, transport=None, note: str = "",
                               vanished: bool = False, target=None, chosen_checkpoint: str | None = None,
                               report_payload: dict | None = None) -> bool:
    """收口一个远端已结束（退出或消失）的真实实验：评估 checkpoint、选优、测试集评估并落库。

    平台轮询（poll_goal）与执行者监督（executor_supervisor）共用：调用前应已写入 remote_exit /
    remote_status / remote_log / remote_metrics；``note`` 为执行者监督补充说明，会拼进实验备注。

    执行者监督模式（execution_mode=executor）：
    - 平台不自动扫描评估 checkpoint，由执行者在训练/评估阶段用 run_eval 决定评估哪些；
      收口时 ``chosen_checkpoint`` 为执行者选定采用的 checkpoint（校验存在，未评估则由平台补评 dev 后落库）；
      若执行者既未指定也未评估任何 checkpoint，平台回退自动扫描评估（兜底）。
    - ``report_payload``（report/lesson/next_step）为执行者写出的实验回报，平台校验并落库为实验回报；
      缺省时回退平台默认回报 Agent。
    返回是否已收口（实验不是 running 或缺少退出信息时不处理）。
    """
    from app.services.sim import finish_experiment

    if exp.state != "running":
        return False
    supervised = str(getattr(exp, "execution_mode", "") or "") == "executor"
    report_arg = report_payload if isinstance(report_payload, dict) and (
        str(report_payload.get("report") or "").strip() or str(report_payload.get("lesson") or "").strip()
    ) else None
    extra = f"；执行者监督备注：{note[:300]}" if note else ""
    exps = session.scalars(
        select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)
    ).all()
    remote_dir = exp.remote_dir or ""
    if vanished:
        tail = _last_log_line(exp.remote_log)
        text = "远端训练进程已消失（无 orbit.exit，连续两次轮询未发现运行中的进程）"
        if tail:
            text += f"；日志末尾：{tail}"
        if exp.remote_finished_at is None:
            exp.remote_finished_at = utcnow()
        finish_experiment(
            session, goal, exp, exps, settings=settings, transport=transport,
            metrics=None, real=True, note=text + extra, executor_report=report_arg,
        )
        return True
    exit_code = exp.remote_exit
    if exit_code is None:
        return False
    if target is None and env is not None:
        try:
            target = training_env_svc.target_for(env, secret=_secret_of(settings))
        except Exception as exc:  # noqa: BLE001 凭据不可用时仍可按已有指标收口
            log.warning("收口远端实验 #%s 时读取运行环境失败：%s", getattr(exp, "serial", None), exc)
            target = None
    if int(exit_code) == 0:
        chosen_row = None
        if supervised:
            chosen_name = _safe_checkpoint_name(chosen_checkpoint or "")
            if target is not None and chosen_name:
                chosen_row = _ensure_checkpoint_evaluated(
                    session, goal, exp, target, env, remote_dir, chosen_name,
                )
                if chosen_row is None:
                    log.warning(
                        "执行者选定的 checkpoint %s 无法校验或评估，回退平台默认选优 #%s",
                        chosen_name, getattr(exp, "serial", None),
                    )
            if target is not None and chosen_row is None:
                existing_ckpt = session.scalar(
                    select(Checkpoint.id).where(Checkpoint.experiment_id == exp.id).limit(1)
                )
                if existing_ckpt is None:
                    # 执行者既未指定也未评估任何 checkpoint：平台兜底扫描评估
                    for _ in range(5):
                        if not _sync_checkpoints(session, goal, exp, target, env, remote_dir, limit=1):
                            break
        elif target is not None:
            for _ in range(5):
                if not _sync_checkpoints(session, goal, exp, target, env, remote_dir, limit=1):
                    break
        values, missing, tm = _exit_metrics(project, goal, exp)
        best = (
            _select_best_checkpoint(
                session, goal, exp, target, remote_dir,
                preferred=(chosen_row.path if chosen_row is not None else None),
            )
            if target is not None else None
        )
        best_name = None
        if best is not None:
            best_values, _best_missing, best_row = best
            best_name = str(best_row.path or "").rsplit("/", 1)[-1] or None
            if all(v is not None for v in best_values):
                values, missing = [float(v) for v in best_values], []
        # _select_best_checkpoint 可能 flush 过 checkpoint 候选；进入较慢的测试环境评估前先提交并释放写事务
        session.commit()
        test_eval = _evaluate_on_test_env(session, goal, exp, project, best_name, settings)
        if test_eval is not None:
            merged = dict(exp.remote_metrics or {})
            merged["test_env"] = test_eval
            exp.remote_metrics = merged
        if supervised:
            merged = dict(exp.remote_metrics or {})
            sup_info = dict(merged.get("supervision")) if isinstance(merged.get("supervision"), dict) else {}
            sup_info.update({
                "checkpoint": best_name,
                "chosen_by_executor": bool(chosen_row is not None),
                "report_by_executor": bool(report_arg is not None),
            })
            merged["supervision"] = sup_info
            exp.remote_metrics = merged
        if not missing:
            if target is not None:
                register_checkpoints(session, goal, exp, target, remote_dir)
            finish_experiment(
                session, goal, exp, exps, settings=settings, transport=transport,
                metrics=values, test_metrics=tm, real=True, executor_report=report_arg,
            )
        else:
            tail = _last_log_line(exp.remote_log)
            text = f"远端训练退出码 0，但缺少指标：{'、'.join(missing)}"
            if tail:
                text += f"；日志末尾：{tail}"
            finish_experiment(
                session, goal, exp, exps, settings=settings, transport=transport,
                metrics=None, real=True, note=text + extra, executor_report=report_arg,
            )
    else:
        tail = _last_log_line(exp.remote_log)
        text = f"远端训练失败，退出码 {int(exit_code)}"
        if tail:
            text += f"；日志末尾：{tail}"
        finish_experiment(
            session, goal, exp, exps, settings=settings, transport=transport,
            metrics=None, real=True, note=text + extra, executor_report=report_arg,
        )
    if extra and exp.state == "completed" and exp.note and extra not in str(exp.note):
        exp.note = f"{exp.note}{extra}"
    return True


# ---------------------------------------------------------------- 取消 / 终止
def kill_remote_experiment(exp: Experiment | None, env: TrainingEnv | None, settings=None) -> bool:
    """终止远端真实实验：kill 进程组（TERM → 1 秒后 KILL）并写 orbit.cancelled 标记。"""
    if exp is None or env is None:
        return False
    if not getattr(exp, "env_id", None) and not getattr(exp, "remote_dir", None):
        return False
    remote_dir = exp.remote_dir or (exp.workspace if getattr(exp, "env_id", None) else None)
    if not remote_dir:
        return False
    settings = _effective_settings(settings)
    try:
        target = training_env_svc.target_for(env, secret=_secret_of(settings))
        script = (
            f"cd {shlex.quote(remote_dir)} && "
            "{ if [ -f orbit.pid ]; then pid=$(cat orbit.pid 2>/dev/null | tr -dc '0-9'); "
            "if [ -n \"$pid\" ]; then kill -TERM -- -$pid 2>/dev/null || kill -TERM $pid 2>/dev/null || true; "
            "sleep 1; kill -KILL -- -$pid 2>/dev/null || kill -KILL $pid 2>/dev/null || true; fi; fi; "
            "touch orbit.cancelled; }"
        )
        timeout = max(_command_timeout(settings), 10.0)
        result = remote_ssh.run(target, script, timeout=timeout)
        if result.exit_code != 0:
            detail = (result.stderr or result.stdout or "").strip()[:200]
            log.warning("取消远端实验 #%s 返回退出码 %s：%s", exp.serial, result.exit_code, detail)
            return False
        exp.remote_status = "cancelled"
        return True
    except Exception as exc:  # noqa: BLE001 取消失败不影响调用方流程
        log.warning("取消远端实验 #%s 失败：%s", getattr(exp, "serial", None), exc)
        return False
