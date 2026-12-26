"""项目训练契约：校验参考训练工程是否满足 Orbit 的训练 / 评估约定，并写入契约文件。

契约（与草稿 Agent 提示词共用同一份定义）：
- ``orbit_metrics.py``：在实验目录执行 ``python orbit_metrics.py`` 时，stdout 每行输出一个实验级指标 JSON
  （epoch 型输出 ``epoch/total_epochs``，step 型输出 ``step/total_steps``）；
- ``orbit_eval.py``：支持 ``python orbit_eval.py --checkpoint <file> --split dev|test``，
  每个 checkpoint 输出一行包含 ``checkpoint/(epoch|step)/loss/name/value`` 的 JSON；
- 训练入口脚本（``train.py`` / ``train_enhance.py`` 等）按项目节奏（每个 epoch 或按 step 间隔）保存
  checkpoint（如 ``epoch-XXXX.pt`` 或 ``step-XXXXXX.pt``），并向 ``checkpoints.jsonl`` 追加一行
  ``{"file", "epoch" 或 "step", "loss"}``。

校验一律通过 ``remote_ssh`` 的 stat / read_file / listdir 访问训练环境，测试可 monkeypatch 这些函数。
"""

from __future__ import annotations

import posixpath
import re
from typing import Any

from sqlalchemy.orm import Session

from app.db.base import local_str, utcnow
from app.models import Project, TrainingEnv
from app.services import remote_ssh, training_env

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

CONTRACT_RULE = """训练契约（项目创建 / 修改完成前必须满足）：
- 参考训练工程根目录必须有 orbit_metrics.py：平台会执行 `python orbit_metrics.py`，stdout 每行输出一个实验级指标 JSON，name 必须与项目指标名一致；按项目训练节奏提供 epoch/total_epochs（epoch 型）或 step/total_steps（step 型）。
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


def validate_contract(*, env: TrainingEnv | None, test_env: TrainingEnv | None = None, settings) -> dict[str, Any]:
    """校验训练环境（以及可选测试环境）的参考工程是否满足训练契约，返回结构化结果。"""
    result: dict[str, Any] = {
        "ok": False,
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

    _, metrics_error = _check_file(checks, "orbit_metrics", "orbit_metrics.py", target, posixpath.join(reference_dir, METRICS_FILE))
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
    result = validate_contract(env=env, test_env=test_env, settings=settings)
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
