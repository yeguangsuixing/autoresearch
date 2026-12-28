"""项目训练契约：校验参考训练工程是否满足 Orbit 的训练 / 评估约定，并写入契约文件。

契约（与草稿 Agent 提示词共用同一份定义）：
- ``orbit_metrics.py``：在实验目录执行 ``python orbit_metrics.py`` 时，stdout 每行输出一个实验级指标 JSON
  （epoch 型输出 ``epoch/total_epochs``，step 型输出 ``step/total_steps``）；
- ``orbit_eval.py``：支持 ``python orbit_eval.py --checkpoint <file> --split dev|test``，
  每个 checkpoint 输出一行包含 ``checkpoint/(epoch|step)/loss/name/value`` 的 JSON；
- 训练入口脚本（``train.py`` / ``train_enhance.py`` 等）按项目节奏（每个 epoch 或按 step 间隔）保存
  checkpoint（如 ``epoch-XXXX.pt`` 或 ``step-XXXXXX.pt``），并向 ``checkpoints.jsonl`` 追加一行
  ``{"file", "epoch" 或 "step", "loss"}``。

校验一律通过 ``remote_ssh`` 的 stat / read_file / listdir / run 访问训练环境，测试可 monkeypatch 这些函数。
``orbit_metrics.py`` 在校验时会真实执行 ``python orbit_metrics.py``（工作目录为参考工程目录，自动前置
``activate_cmd``），要求退出码为 0、stdout 每行是合法指标 JSON、非空输出必须带可推算训练期进度的字段
（epoch/total_epochs 或 step/total_steps）；输出为空（训练尚未开始 / 日志不存在）时退回静态检查脚本内容。
"""

from __future__ import annotations

import json
import math
import posixpath
import re
import shlex
from typing import Any

from sqlalchemy.orm import Session

from app.db.base import local_str, utcnow
from app.models import Project, TrainingEnv
from app.services import remote_ssh, training_env

# 契约校验规则版本：写入校验结果 result["version"]，用于界面提示「按旧版规则校验」。
# 1（旧静态规则，无 version 字段）；2 = 真实执行 orbit_metrics.py 并检查训练期进度字段。
# 注意：只用于展示提示，project_contract_blocker 不因版本不同而阻塞（既有通过的项目继续放行）。
CONTRACT_VERSION = 2

METRICS_FILE = "orbit_metrics.py"
EVAL_FILE = "orbit_eval.py"
# 训练入口必须出现：checkpoint 索引文件 + 至少一种 checkpoint 命名（epoch- / step- / checkpoint- / ckpt-）
CHECKPOINT_NAME_MARKERS = ("epoch-", "step-", "checkpoint-", "ckpt-")
ENTRY_MARKERS = ("checkpoints.jsonl",)
# 优先检查的常见训练入口，其余 .py 按名称排序后继续检查
ENTRY_PREFERRED = ("train.py", "train_enhance.py", "train_model.py")
# 写入契约文件的白名单后缀与大小上限
WRITE_SUFFIXES = (".py", ".md", ".yaml", ".yml", ".json")
WRITE_MAX_BYTES = 200 * 1024
WRITE_MAX_PATH = 300
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
# 与 remote_exec 执行 orbit_metrics.py 的超时保持一致
METRICS_EXEC_TIMEOUT_SECONDS = 15.0
# 输出为空时静态确认脚本包含的进度字段（训练期进度推算依赖）
PROGRESS_FIELD_NAMES = ("total_epochs", "total_steps")
# 静态判断脚本是否读取训练期产物（而非只读训练结束后的最终评估结果 / 最终 checkpoint）
_TRAINING_SOURCE_MARKERS = (
    "train.log", "metrics.jsonl", "checkpoints.jsonl", ".csv", ".jsonl", "log", "stdout", "progress",
)
_FINAL_ONLY_MARKERS = (
    "best.pt", "orbit_eval", "eval_result", "test_result", "final_metrics", "final.json", "results.json",
)

CONTRACT_RULE = """训练契约（项目创建 / 修改完成前必须满足）：
- 参考训练工程根目录必须有 orbit_metrics.py：平台会执行 `python orbit_metrics.py`，stdout 每行输出一个实验级指标 JSON，name 必须与项目指标名一致；按项目训练节奏提供 epoch/total_epochs（epoch 型）或 step/total_steps（step 型）。
- orbit_metrics.py 必须在训练进行中（日志 / checkpoint 持续产生时）即可输出指标与进度字段，不能只在训练结束、评估完成后才输出；校验会真实执行 `python orbit_metrics.py` 并要求退出码为 0、每行合法 JSON、非空输出带进度字段（epoch+total_epochs 或 step+total_steps）；训练尚未开始导致输出为空时，脚本也必须已包含进度字段并读取训练期日志 / checkpoints.jsonl 等，否则校验不通过。
- 参考训练工程根目录必须有 orbit_eval.py：支持 `python orbit_eval.py --checkpoint <file> --split dev|test`，每个 checkpoint 输出一行 JSON，含 checkpoint / (epoch 或 step) / loss / name / value。
- 训练入口脚本（train.py、train_enhance.py 等）必须按项目节奏（每个 epoch 或按 step 间隔）保存 checkpoint（如 epoch-XXXX.pt 或 step-XXXXXX.pt），并向 checkpoints.jsonl 追加一行 {"file", "epoch" 或 "step", "loss"}。
- 项目创建 / 修改完成前必须调用 validate_training_contract 校验并确保通过；缺少脚本时用 write_training_contract_file 生成或更新 orbit_metrics.py、orbit_eval.py、TRAINING_CONTRACT.md 或修正训练入口，然后再次调用 validate_training_contract 自检。
- 最终回复必须列出契约检查结果（每项名称、是否通过；未通过时说明原因）。
- 校验结果会显示在项目创建 / 编辑页右侧「训练契约」卡片，用户也可手动点击「校验契约」；生成或修改脚本后必须再次校验。"""


def _check(name: str, label: str, ok: bool, detail: str) -> dict[str, Any]:
    return {"name": name, "label": label, "ok": bool(ok), "detail": detail}


def _err(exc: Exception) -> str:
    return str(exc).strip() or exc.__class__.__name__


def _finish(result: dict[str, Any]) -> dict[str, Any]:
    checks = result.get("checks") or []
    result["ok"] = bool(checks) and all(c.get("ok") for c in checks) and not result.get("error")
    return result


def _env_target(env: TrainingEnv, settings):
    return training_env.target_for(env, secret=getattr(settings, "fernet_secret", None))


def _check_file(checks: list[dict], name: str, label: str, target, path: str) -> tuple[bool, str]:
    """检查远端文件存在且不是目录；返回 (ok, 错误文本)。"""
    try:
        info = remote_ssh.stat(target, path)
    except Exception as exc:  # noqa: BLE001 远端异常转为逐项失败
        message = f"远端检查失败：{_err(exc)}"
        checks.append(_check(name, label, False, message))
        return False, message
    if info is None:
        checks.append(_check(name, label, False, f"缺少文件：{path}"))
        return False, ""
    if info.get("is_dir"):
        checks.append(_check(name, label, False, f"同名路径是目录，不是文件：{path}"))
        return False, ""
    checks.append(_check(name, label, True, f"已找到：{path}"))
    return True, ""


def _finite_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _point_progress(point: dict) -> tuple[str, Any, Any] | None:
    """与 remote_exec._update_progress 同口径：返回可用于推算进度的 (单位, 当前, 总量)，否则 None。"""
    unit = str(point.get("unit") or "").strip().lower()
    candidates: list[tuple[str, object, object]] = []
    if unit == "step":
        candidates.append(("step", point.get("step"), point.get("total_steps")))
    elif unit == "epoch":
        candidates.append(("epoch", point.get("epoch"), point.get("total_epochs")))
    else:
        candidates.append(("epoch", point.get("epoch"), point.get("total_epochs")))
        candidates.append(("step", point.get("step"), point.get("total_steps")))
    for kind, current, total in candidates:
        if not _finite_number(current) or not _finite_number(total):
            continue
        if float(total) <= 0 or float(current) < 0:
            continue
        return kind, current, total
    return None


def _static_progress_problem(text: str) -> str:
    """静态检查 orbit_metrics.py 是否读取训练期产物并输出进度字段；返回问题描述，空串表示通过。"""
    if not (text or "").strip():
        return "脚本内容为空，无法验证训练期进度字段"
    if not any(name in text for name in PROGRESS_FIELD_NAMES):
        return (
            "脚本内容未包含进度字段 total_epochs 或 total_steps"
            "（epoch 型必须输出 epoch/total_epochs，step 型必须输出 step/total_steps）"
        )
    lower = text.lower()
    if any(marker in lower for marker in _FINAL_ONLY_MARKERS) and not any(
        marker in lower for marker in _TRAINING_SOURCE_MARKERS
    ):
        return (
            "脚本似乎只读取训练结束后的最终评估结果 / 最终 checkpoint，"
            "未读取训练期日志、checkpoint 索引等（如 train.log、checkpoints.jsonl、metrics.jsonl），训练期无法输出进度"
        )
    return ""


def _metrics_validation_hint() -> str:
    return (
        "示例：{\"name\": \"准确率 %\", \"value\": 0.92, \"epoch\": 3, \"total_epochs\": 10} 或 "
        "{\"name\": \"准确率 %\", \"value\": 0.92, \"step\": 500, \"total_steps\": 5000}；"
        "脚本应轻量只读现有日志 / checkpoints.jsonl，训练进行中即可运行，无数据时输出空并以 0 退出"
    )


def _check_orbit_metrics(
    checks: list[dict], env: TrainingEnv, target, reference_dir: str,
    metric_names: list[str] | None = None,
) -> tuple[bool, str]:
    """检查 orbit_metrics.py：存在性 + 真实执行 + 输出格式 / 进度字段 / 指标名校验。

    返回 (ok, 远端错误文本)；只有远端访问异常 / 文件缺失时错误文本非空（与旧 _check_file 语义一致）。
    """
    path = posixpath.join(reference_dir, METRICS_FILE)
    label = "orbit_metrics.py"
    try:
        info = remote_ssh.stat(target, path)
    except Exception as exc:  # noqa: BLE001
        message = f"远端检查失败：{_err(exc)}"
        checks.append(_check("orbit_metrics", label, False, message))
        return False, message
    if info is None:
        checks.append(_check("orbit_metrics", label, False, f"缺少文件：{path}"))
        return False, ""
    if info.get("is_dir"):
        checks.append(_check("orbit_metrics", label, False, f"同名路径是目录，不是文件：{path}"))
        return False, ""

    source = ""
    source_error = ""
    try:
        raw = remote_ssh.read_file(target, path, max_bytes=256 * 1024)
        source = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
    except Exception as exc:  # noqa: BLE001 静态检查失败不直接判失败，按输出情况决定
        source_error = _err(exc)

    activate = (getattr(env, "activate_cmd", None) or "").strip()
    prefix = f"{activate} && " if activate else ""
    command = f"cd {shlex.quote(reference_dir)} && {prefix}python orbit_metrics.py"
    try:
        result = remote_ssh.run(target, command, timeout=METRICS_EXEC_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001
        message = f"orbit_metrics.py 已存在，但执行 python orbit_metrics.py 失败：{_err(exc)}；{_metrics_validation_hint()}"
        checks.append(_check("orbit_metrics", label, False, message))
        return False, message

    if int(result.exit_code) != 0:
        detail = (result.stderr or result.stdout or "").strip()[:300]
        message = (
            f"执行 python orbit_metrics.py 退出码 {result.exit_code}"
            + (f"：{detail}" if detail else "")
            + f"；{_metrics_validation_hint()}"
        )
        checks.append(_check("orbit_metrics", label, False, message))
        return False, ""

    stdout = result.stdout or ""
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    for index, line in enumerate(lines, 1):
        try:
            obj = json.loads(line)
        except Exception:  # noqa: BLE001
            problem = "不是合法 JSON"
        else:
            if not isinstance(obj, dict):
                problem = "不是 JSON 对象"
            elif not isinstance(obj.get("name"), str) or not obj["name"].strip():
                problem = "缺少非空字符串字段 name"
            elif not _finite_number(obj.get("value")):
                problem = "缺少数字字段 value"
            else:
                problem = ""
        if problem:
            preview = line if len(line) <= 120 else line[:119] + "…"
            message = (
                f"orbit_metrics.py stdout 第 {index} 行{problem}：{preview}；"
                f"约定 stdout 每行一个指标 JSON，{_metrics_validation_hint()}"
            )
            checks.append(_check("orbit_metrics", label, False, message))
            return False, ""

    from app.services.remote_exec import parse_metric_lines

    points = parse_metric_lines(stdout)
    if not lines:
        if source_error:
            message = (
                f"当前输出为空（训练尚未开始或日志不存在），且无法读取脚本内容（{source_error}），"
                f"无法验证训练期进度字段；{_metrics_validation_hint()}"
            )
            checks.append(_check("orbit_metrics", label, False, message))
            return False, ""
        problem = _static_progress_problem(source)
        if problem:
            message = (
                f"当前输出为空（训练尚未开始或日志不存在），{problem}；{_metrics_validation_hint()}"
            )
            checks.append(_check("orbit_metrics", label, False, message))
            return False, ""
        detail = (
            "当前输出为空（训练尚未开始或日志不存在），无法实际验证训练期进度；"
            "已静态确认脚本包含进度字段（total_epochs/total_steps）并读取训练期产物，"
            "请确保训练进行中即可输出 epoch/total_epochs 或 step/total_steps"
        )
        checks.append(_check("orbit_metrics", label, True, detail))
        return True, ""

    if len(points) != len(lines):
        message = (
            f"orbit_metrics.py stdout 有 {len(lines)} 行但仅解析出 {len(points)} 条有效指标；"
            f"{_metrics_validation_hint()}"
        )
        checks.append(_check("orbit_metrics", label, False, message))
        return False, ""

    progress_points = [p for p in points if _point_progress(p) is not None]
    if not progress_points:
        message = (
            f"orbit_metrics.py 输出 {len(points)} 行指标但缺少可推算训练期进度的字段："
            "需提供 epoch 与 total_epochs（epoch 型）或 step 与 total_steps（step 型），且 total>0；"
            f"平台训练期进度依赖这些字段，不能只在训练结束后输出无进度的指标；{_metrics_validation_hint()}"
        )
        checks.append(_check("orbit_metrics", label, False, message))
        return False, ""

    if metric_names:
        allowed = [str(name).strip() for name in metric_names if str(name).strip()]
        allowed_set = set(allowed)
        unknown = sorted({p["name"] for p in points if p["name"] not in allowed_set})
        if unknown:
            message = (
                f"orbit_metrics.py 输出的指标名不在项目指标集合内：{'、'.join(unknown)}；"
                f"项目指标名为：{'、'.join(allowed)}；name 必须与项目指标名一致"
            )
            checks.append(_check("orbit_metrics", label, False, message))
            return False, ""

    kind, current, total = _point_progress(progress_points[-1])
    detail = (
        f"可执行校验通过：python orbit_metrics.py 退出码 0，输出 {len(points)} 行指标，"
        f"进度字段可用（{kind}={current}/{total}）"
    )
    checks.append(_check("orbit_metrics", label, True, detail))
    return True, ""


def _check_entry(checks: list[dict], target, reference_dir: str) -> tuple[bool, str]:
    """在参考工程根目录的 .py 文件中寻找包含 checkpoint 命名（epoch-/step-/checkpoint-）与 checkpoints.jsonl 的训练入口。"""
    try:
        entries = remote_ssh.listdir(target, reference_dir)
    except Exception as exc:  # noqa: BLE001
        message = f"远端检查失败：{_err(exc)}"
        checks.append(_check("train_entry", "训练入口（逐 checkpoint 保存）", False, message))
        return False, message
    names = [
        str(item.get("name") or "")
        for item in entries
        if item.get("name") and not item.get("is_dir") and str(item.get("name")).endswith(".py")
    ]
    names = [n for n in names if n not in (METRICS_FILE, EVAL_FILE)]
    ordered = [n for n in ENTRY_PREFERRED if n in names] + sorted(n for n in names if n not in ENTRY_PREFERRED)
    if not ordered:
        checks.append(_check("train_entry", "训练入口（逐 checkpoint 保存）", False, "参考工程根目录没有训练入口 .py 文件"))
        return False, ""
    tried: list[str] = []
    for name in ordered:
        path = posixpath.join(reference_dir, name)
        try:
            raw = remote_ssh.read_file(target, path, max_bytes=256 * 1024)
            text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
        except Exception as exc:  # noqa: BLE001 单个文件读取失败继续检查其它入口
            tried.append(f"{name}（读取失败：{_err(exc)}）")
            continue
        missing = [marker for marker in ENTRY_MARKERS if marker not in text]
        if not any(marker in text for marker in CHECKPOINT_NAME_MARKERS):
            missing.append("epoch-/step-/checkpoint- checkpoint 命名")
        if not missing:
            checks.append(_check("train_entry", "训练入口（逐 checkpoint 保存）", True, f"训练入口 {path} 已按训练节奏保存 checkpoint 并写入 checkpoints.jsonl"))
            return True, ""
        tried.append(f"{name} 缺少 {'、'.join(missing)}")
    detail = "未找到同时包含 checkpoint 命名（epoch-/step-/checkpoint-）与 checkpoints.jsonl 的训练入口脚本"
    if tried:
        detail += "；已检查：" + "；".join(tried[:6])
    checks.append(_check("train_entry", "训练入口（逐 checkpoint 保存）", False, detail))
    return False, ""


def validate_contract(
    *, env: TrainingEnv | None, test_env: TrainingEnv | None = None, settings,
    metric_names: list[str] | None = None,
) -> dict[str, Any]:
    """校验训练环境（以及可选测试环境）的参考工程是否满足训练契约，返回结构化结果。"""
    result: dict[str, Any] = {
        "ok": False,
        "version": CONTRACT_VERSION,
        "checked_at": local_str(utcnow()),
        "env_id": env.id if env is not None else None,
        "env_name": env.name if env is not None else "",
        "test_env_id": test_env.id if test_env is not None else None,
        "test_env_name": test_env.name if test_env is not None else "",
        "checks": [],
        "error": "",
    }
    checks: list[dict] = result["checks"]
    if env is None:
        checks.append(_check("training_env", "训练环境", False, "项目未绑定训练环境"))
        return _finish(result)
    checks.append(_check("training_env", "训练环境", True, f"已绑定训练环境：{env.name}"))
    reference_dir = (env.reference_dir or "").strip()
    if not reference_dir:
        checks.append(_check("reference_dir", "参考训练工程", False, "训练环境未配置参考训练工程目录 reference_dir"))
        return _finish(result)
    checks.append(_check("reference_dir", "参考训练工程", True, reference_dir))
    try:
        target = _env_target(env, settings)
    except Exception as exc:  # noqa: BLE001 凭据解密失败等按环境不可用处理
        result["error"] = _err(exc)
        checks.append(_check("connection", "远端连接", False, result["error"]))
        return _finish(result)

    _, metrics_error = _check_orbit_metrics(checks, env, target, reference_dir, metric_names=metric_names)
    if metrics_error and not result["error"]:
        result["error"] = metrics_error
    _, eval_error = _check_file(checks, "orbit_eval", "orbit_eval.py", target, posixpath.join(reference_dir, EVAL_FILE))
    if eval_error and not result["error"]:
        result["error"] = eval_error
    _, entry_error = _check_entry(checks, target, reference_dir)
    if entry_error and not result["error"]:
        result["error"] = entry_error

    if test_env is not None:
        test_reference = (test_env.reference_dir or "").strip()
        if not test_reference:
            checks.append(_check("test_env_reference_dir", "测试环境参考工程", False, "测试环境未配置参考训练工程目录 reference_dir"))
        else:
            try:
                test_target = _env_target(test_env, settings)
            except Exception as exc:  # noqa: BLE001
                message = f"测试环境不可用：{_err(exc)}"
                checks.append(_check("test_env_orbit_eval", "测试环境 orbit_eval.py", False, message))
                if not result["error"]:
                    result["error"] = message
            else:
                _, test_error = _check_file(
                    checks, "test_env_orbit_eval", "测试环境 orbit_eval.py", test_target,
                    posixpath.join(test_reference, EVAL_FILE),
                )
                if test_error and not result["error"]:
                    result["error"] = test_error
    return _finish(result)


def validate_project_contract(db: Session, project: Project, settings) -> dict[str, Any]:
    """按项目绑定的训练 / 测试环境校验训练契约，并把结果写入 ``project.contract``（由调用方提交）。"""
    env = db.get(TrainingEnv, project.env_id) if project.env_id else None
    test_env = db.get(TrainingEnv, project.test_env_id) if project.test_env_id else None
    metric_names: list[str] | None = None
    if project is not None:
        try:
            from app.services.remote_exec import _metric_keys

            metric_names = _metric_keys(project)
        except Exception:  # noqa: BLE001 指标名推导失败不阻塞校验
            metric_names = None
    result = validate_contract(env=env, test_env=test_env, settings=settings, metric_names=metric_names)
    if project.test_env_id and result.get("test_env_id") is None:
        result["checks"].append(_check("test_env", "测试环境", False, "项目绑定的测试环境不存在或无权访问"))
        _finish(result)
    project.contract = result
    return result


def normalize_contract_write(path: Any, content: Any) -> tuple[str, bytes]:
    """校验契约文件写入参数，返回 (相对路径, UTF-8 字节)；不合法抛 ValueError。"""
    rel = str(path or "").strip()
    if not rel:
        raise ValueError("缺少文件路径 path")
    if len(rel) > WRITE_MAX_PATH:
        raise ValueError(f"文件路径过长（上限 {WRITE_MAX_PATH} 字符）")
    if "\x00" in rel:
        raise ValueError("文件路径包含非法字符")
    if _DRIVE_RE.match(rel) or rel.startswith(("/", "\\", "~")):
        raise ValueError("path 必须是参考训练工程目录内的相对路径")
    rel = rel.replace("\\", "/")
    parts = rel.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("path 不能包含 ..、空目录或以 / 结尾")
    suffix = posixpath.splitext(parts[-1])[1].lower()
    if suffix not in WRITE_SUFFIXES:
        raise ValueError("只允许写入 .py / .md / .yaml / .yml / .json 文本文件")
    text = content if isinstance(content, str) else ("" if content is None else str(content))
    data = text.encode("utf-8")
    if len(data) > WRITE_MAX_BYTES:
        raise ValueError(f"文件内容过大（上限 {WRITE_MAX_BYTES // 1024} KB）")
    return rel, data


def write_contract_file(env: TrainingEnv | None, settings, path: Any, content: Any) -> dict[str, Any]:
    """把契约文件写入训练环境参考工程目录内的相对路径；参数不合法抛 ValueError。"""
    if env is None:
        raise ValueError("当前草稿未绑定训练环境，无法写入参考训练工程")
    reference_dir = (env.reference_dir or "").strip()
    if not reference_dir:
        raise ValueError("训练环境未配置参考训练工程目录 reference_dir")
    rel, data = normalize_contract_write(path, content)
    target = _env_target(env, settings)
    remote_path = posixpath.join(reference_dir.rstrip("/"), rel)
    remote_ssh.write_file(target, remote_path, data)
    return {
        "ok": True,
        "env_id": env.id,
        "env_name": env.name,
        "reference_dir": reference_dir,
        "path": rel,
        "remote_path": remote_path,
        "bytes": len(data),
    }


CONTRACT_MISSING_HINT = "项目训练契约尚未校验：请到项目编辑页补齐项目信息并校验训练契约后再启动实验"


def failed_contract_checks(contract: dict[str, Any] | None) -> list[dict[str, str]]:
    """从契约校验结果中提取未通过项（名称 / 展示名 / 原因 detail），供门禁文案与契约修复指令复用。"""
    out: list[dict[str, str]] = []
    if not isinstance(contract, dict):
        return out
    for item in contract.get("checks") or []:
        if not isinstance(item, dict) or item.get("ok"):
            continue
        name = str(item.get("name") or "").strip()
        label = str(item.get("label") or name or "").strip()
        out.append({"name": name, "label": label or "未命名检查", "detail": str(item.get("detail") or "").strip()})
    return out


def contract_fix_instruction(contract: dict[str, Any] | None) -> str:
    """生成「让项目草稿 Agent 自动修复训练契约」的初始用户指令：列出失败项详情与修复要求。"""
    lines = [
        "请帮我修复本项目的训练契约（契约修复任务）。",
        "要求：只修改训练契约相关脚本（优先 orbit_metrics.py、orbit_eval.py、TRAINING_CONTRACT.md），"
        "不要改动训练入口脚本的训练逻辑，也不要修改测试集、数据配置或项目档案。",
        "步骤：",
        "1. 在项目绑定训练环境的参考训练工程目录检查 orbit_metrics.py：平台会在参考工程目录真实执行 "
        "`python orbit_metrics.py`，要求退出码 0、stdout 每行是合法指标 JSON、非空输出必须带可推算训练期进度的字段"
        "（epoch/total_epochs 或 step/total_steps）且指标名与项目一致；训练未开始时脚本内容也必须包含进度字段并读取训练期产物。",
        "2. 需要修改时用 write_training_contract_file 写回参考工程（或先用 run_bash 查看参考工程文件再写回）。",
        "3. 修改后调用 validate_training_contract 自检，若仍有未通过项继续修复，直到全部通过。",
        "4. 最后汇报每项检查结果（名称、是否通过、未通过原因）与修改过的文件。",
    ]
    if not isinstance(contract, dict) or not contract:
        lines.append("")
        lines.append("项目当前尚未校验训练契约：请先调用 validate_training_contract 校验，并按未通过项修复。")
        return "\n".join(lines)
    failed = failed_contract_checks(contract)
    if failed:
        lines.append("")
        lines.append("当前契约校验未通过项：")
        for idx, item in enumerate(failed, 1):
            name = item["name"] or item["label"]
            detail = f"：{item['detail']}" if item["detail"] else ""
            lines.append(f"{idx}. {item['label']}（{name}）{detail}")
        error = str(contract.get("error") or "").strip()
        if error:
            lines.append(f"校验错误：{error}")
        return "\n".join(lines)
    if contract.get("ok"):
        version = contract.get("version")
        lines.append("")
        if isinstance(version, int) and version >= CONTRACT_VERSION:
            lines.append(
                "当前契约显示已通过最新规则校验；请调用 validate_training_contract 复核一次，"
                "若全部通过请直接说明无需修改。"
            )
        else:
            lines.append(
                "当前项目契约是按旧版规则校验通过的，尚未按最新规则（真实执行 orbit_metrics.py 并检查训练期进度字段）校验；"
                "请调用 validate_training_contract 按最新规则重新校验，并按结果修复未通过项。"
            )
        return "\n".join(lines)
    lines.append("")
    lines.append("项目当前尚未校验训练契约：请调用 validate_training_contract 校验，并按未通过项修复。")
    error = str(contract.get("error") or "").strip()
    if error:
        lines.append(f"校验错误：{error}")
    return "\n".join(lines)


def _failed_check_labels(contract: dict[str, Any]) -> list[str]:
    labels: list[str] = []
    for item in contract.get("checks") or []:
        if not isinstance(item, dict) or item.get("ok"):
            continue
        label = str(item.get("label") or item.get("name") or "").strip()
        if label:
            labels.append(label)
    return labels


def project_contract_blocker(project) -> str:
    """真实实验启动前的训练契约门禁；返回阻塞原因，空串表示通过或无需契约（模拟模式）。"""
    if project is None:
        return ""
    env_id = getattr(project, "env_id", None)
    if not env_id:
        return ""  # 未绑定训练环境 = 模拟模式，不需要训练契约
    contract = getattr(project, "contract", None)
    if not isinstance(contract, dict) or not contract:
        return CONTRACT_MISSING_HINT
    # 旧契约可能没有 env_id：None 不视为不一致，避免历史数据被误判
    contract_env_id = contract.get("env_id")
    if contract_env_id is not None and contract_env_id != env_id:
        env_name = str(contract.get("env_name") or "其他环境")
        return (
            f"项目训练契约是在环境「{env_name}」上校验的，与当前绑定的训练环境不一致："
            "请到项目编辑页重新校验训练契约后再启动实验"
        )
    test_env_id = getattr(project, "test_env_id", None)
    contract_test_env_id = contract.get("test_env_id")
    if test_env_id and contract_test_env_id is not None and contract_test_env_id != test_env_id:
        return "项目训练契约的测试环境与当前绑定不一致：请到项目编辑页重新校验训练契约后再启动实验"
    if not contract.get("ok"):
        detail = "、".join(_failed_check_labels(contract)[:5])
        if not detail:
            detail = str(contract.get("error") or "").strip()[:200] or "存在未通过项"
        return (
            f"项目训练契约未通过（{detail}）："
            "请到项目编辑页修改项目信息或契约脚本，重新校验后再启动实验"
        )
    return ""
