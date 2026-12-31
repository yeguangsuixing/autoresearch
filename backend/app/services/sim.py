import copy
import hashlib
import json
import logging
import math
import re
import time
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from app.db.base import local_str, to_local, utcnow
from app.models import Checkpoint, Experiment, Goal, KnowledgeEntry, Project, TrainingEnv
from app.services import controls, experiment_trace
from app.services import report_insight as insight
from app.services.contract import project_contract_blocker
from app.services.dirs_data import DIRS, ERRORS
from app.services.metric_schema import (
    DEFAULT_METRIC_NAMES,
    TASK_TYPE_LABELS,
    condition_text,
    evaluate_conditions,
    false_wake_per_hour,
    fmt_metric_delta,
    fmt_metric_value,
    fmt_number,
    goal_metric_defs,
    goal_requirement_texts,
    goal_task_type,
    is_custom_metric_task,
    normalize_task_type,
    optimization_hint,
    overall_from_test_metrics,
    project_metric_defs,
    project_task_type,
    safe_conditions,
    task_type_label,
    task_type_metric_count,
    test_kind_label,
    test_meta_from_item,
    version_task_type,
    wake_rate_interval,
)
from app.services.progress import experiment_stage, live_stage, progress_info
from app.services.test_sets import test_kind, test_parts

log = logging.getLogger("orbit")


def _kv_v(rows) -> dict:
    return {"type": "kv", "collapsible": True, "rows": rows}

# 领域（指标模板）：0 视觉、1 声学、2 通用。领域由研究任务自动匹配，不再要求用户二选一。
NAMES = [["准确率 %", "F1 %", "延迟 ms"], ["PESQ", "STOI", "RTF"], ["主指标", "次指标", "耗时 ms"]]
IDEAS = [
    ["几何增强", "通道剪枝", "学习率衰减", "卷积核调整", "批归一化", "类别权重"],
    ["频谱损失", "窗长调整", "噪声混合", "相位重建", "时域约束", "分帧优化"],
    ["数据增强", "学习率调整", "模型结构", "损失函数", "正则化", "训练策略"],
]
DOMAIN_NAMES = ["视觉", "声学", "通用"]
FIELDS = ["项目名称", "研究任务", "运行环境", "数据与划分", "指标", "执行与约束"]
EXAMPLES = ["实验室 A", "CNN 图像分类", "CPU · Python 3.11", "自动生成，训练/验证/测试 8:1:1", "准确率、F1、延迟", "仅调整训练代码，不修改测试集"]
QUESTIONS = [
    "这个项目叫什么名字？",
    "研究什么任务？不限领域，例如 **CNN 图像分类**、**语音降噪**、**文本分类**、**推荐模型** 等。",
    "请说明运行环境、依赖和资源限制，也可粘贴配置代码。",
    "数据来自哪里？请说明格式、路径和训练/验证/测试划分。",
    "希望预设哪些指标？（最多 3 个；图像类默认 准确率、F1、延迟，语音类默认 PESQ、STOI、RTF，其他任务可填写自己的指标，第 3 个按越低越好处理）",
    "如何启动实验？有哪些禁止改动的内容？",
]
BASE = {0: [91, 90, 14], 1: [2.1, 0.76, 0.58], 2: [0.80, 0.70, 20.0]}


def domain_label(domain: int) -> str:
    return DOMAIN_NAMES[domain] if isinstance(domain, int) and 0 <= domain < len(DOMAIN_NAMES) else DOMAIN_NAMES[2]


def metric_names_for_version(ver, project) -> list[str]:
    """配置版本对应的指标名：优先版本快照（长度须等于该版本任务类型的指标数），其次项目自定义名，最后默认模板。"""
    tt = version_task_type(ver, project)
    expected = task_type_metric_count(tt)
    snap = getattr(ver, "metric_names", None) if ver is not None else None
    if isinstance(snap, list) and len(snap) == expected and all(str(n).strip() for n in snap):
        return [str(n) for n in snap]
    names = getattr(project, "metric_names", None)
    if isinstance(names, list) and len(names) == expected and all(str(n).strip() for n in names):
        return [str(n) for n in names]
    if is_custom_metric_task(tt):
        return list(DEFAULT_METRIC_NAMES[tt])
    domain = getattr(project, "domain", 0) or 0
    return list(NAMES[domain] if 0 <= domain < len(NAMES) else NAMES[2])


def metric_names(project_or_goal) -> list[str]:
    """指标名：目标是 Goal 时优先读自己的配置版本快照（按目标版本任务类型的指标数校验），项目读项目当前指标名。"""
    if hasattr(project_or_goal, "config_version_id"):
        goal = project_or_goal
        project = getattr(goal, "project", None) or goal
        return metric_names_for_version(getattr(goal, "config_version", None), project)
    return metric_names_for_version(None, project_or_goal)


def default_dataset(domain: int) -> dict:
    return {
        "ver": 1,
        "rows": [
            ["主训练集", "语音" if domain == 1 else ("通用" if domain == 2 else "图形"), "/data/train", 3, 0, ""],
            ["增强集", "合成", "/data/aug", 1, 1, "固定种子扩增"],
        ],
    }


def default_tests() -> list:
    """新建项目草稿的默认独立测试集：不预设假测试集，由用户 / Agent 按项目实际登记。"""
    return []


def labels(project_or_goal) -> list:
    return metric_names(project_or_goal)


def ratio(rows: list, row: list) -> str:
    total = sum(float(r[3]) for r in rows)
    if total <= 0:
        return "0.0%"
    return f"{100 * float(row[3]) / total:.1f}%"


def fmt_val(domain: int, i: int, v) -> str:
    if v is None:
        return "—"
    if domain == 1:
        return f"{float(v):.3f}"
    if domain == 2:
        return f"{float(v):.2f} ms" if i == 2 else f"{float(v):.3f}"
    return f"{float(v):.2f}%" if i < 2 else f"{float(v):.2f} ms"


def fmt_delta(domain: int, i: int, d) -> str:
    if d is None:
        return "—"
    if domain == 2:
        n = f"{float(d):.2f} ms" if i == 2 else f"{float(d):.3f}"
    else:
        n = f"{float(d):.3f}" if domain else (f"{float(d):.2f} pp" if i < 2 else f"{float(d):.2f} ms")
    return ("+" if d > 0 else "") + n


def _is_num(value) -> bool:
    """是否为可参与计算的有限数值（bool 不算数值）。"""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def has_baseline(values) -> bool:
    """基线 / 当前最佳是否已有实测值：空列表或全 None（新项目置空基线）视为无基线。"""
    return any(_is_num(v) for v in (values or []))


def continue_optimizing(goal: Goal) -> bool:
    """目标当前是否「持续优化」生效：仅状态为「研究中」且已开启开关时生效。

    达到预设指标后不进入达标收尾，继续派发寻找更优结果；
    非「研究中」状态（待开始 / 已暂停 / 干预中 / 达标收尾 / 已达成 / 已终止 / 已修订）
    不持续优化，达到预设指标时仍按原规则进入达标收尾。
    """
    return (
        getattr(goal, "continue_optimizing", None) is True
        and getattr(goal, "state", None) == "研究中"
    )


CONTINUE_OPTIMIZING_LOG = "目标已达预设指标（持续优化开启）：继续派发寻找更优结果，不进入达标收尾"


def _log_continue_optimizing(goal: Goal) -> None:
    """达标且持续优化开启时在目标日志写一条提示（同一提示只写一次）。"""
    if CONTINUE_OPTIMIZING_LOG in (goal.log or []):
        return
    _goal_log_insert(goal, CONTINUE_OPTIMIZING_LOG)


def goal_target_met(goal: Goal, v: list | None, test_metrics=None) -> bool:
    """当前向量（默认用目标当前最佳快照）是否已满足目标指标与全部测试集条件。

    用于 UI 展示（目标详情页「已达标 · 持续优化中」）与协调者上下文提示；
    判定口径与达标收尾使用的 fits() 完全一致。
    """
    vector = list(v) if v is not None else list(getattr(goal, "best", None) or [])
    for i, t in enumerate(goal.target or []):
        if t is None:
            continue
        if i >= len(vector) or not _is_num(vector[i]):
            return False
    return fits(goal, vector, test_metrics)


def _met_gap(goal: Goal, i: int, t: float, value: float, direction: str) -> float:
    """第 i 个指标超出已达成目标的归一化余量（未达标时返回 0）。"""
    improvement = (t - value) if direction == "le" else (value - t)
    denom = max(0.01, abs(float(t) - _metric_base(goal, i)))
    return -improvement / denom


def _exceeded_score(goal: Goal, v: list, test_metrics=None) -> float:
    """持续优化且已达标后的排序分（越小越好）：把已达标指标的目标差距推进为超额提升。

    仅在 continue_optimizing 开启且 fits() 已成立时调用（调用方负责守卫）；
    有整体目标的指标按达标归一化余量（t 与基线距离）继续优化，无整体目标的指标回退为相对基线的绝对改进；
    无整体目标的测试集条件（纯条件目标）按条件阈值归一化余量计入；未达标指标（未达标即未 fits）不参与。
    """
    count = len(v)
    defs = goal_metric_defs(goal)
    total = 0.0
    for i, t in enumerate(goal.target or []):
        if t is None or i >= len(v) or not _is_num(v[i]):
            continue
        direction = metric_direction(goal, i)
        if i < len(defs):
            direction = defs[i].get("direction") or direction
        total += _met_gap(goal, i, float(t), float(v[i]), direction)
    if all(t is None for t in (goal.target or [])) and defs and v and _is_num(v[0]):
        # target 全空（未命中 has_target 分支时）：保持 score() 原本的主指标相对基线改进
        direction = defs[0].get("direction") or "ge"
        base0 = _metric_base(goal, 0)
        improvement = (base0 - float(v[0])) if direction == "le" else (float(v[0]) - base0)
        total = -improvement / max(0.01, abs(base0))
    # 无整体目标的测试集条件：按条件阈值归一化余量继续优化
    targeted_metrics = {
        (defs[i].get("key") or defs[i].get("metric") or defs[i].get("name"))
        for i, t in enumerate(goal.target or [])
        if t is not None and i < len(defs)
    }
    for r in evaluate_conditions(goal.conditions or [], test_metrics):
        metric = r.get("metric")
        if metric in targeted_metrics:
            continue
        if not r.get("satisfied") or r.get("missing") or not _is_num(r.get("actual")):
            continue
        op = r.get("op") or "ge"
        target = float(r.get("value") or 0)
        actual = float(r["actual"])
        improvement = (target - actual) if op == "le" else (actual - target)
        total += -improvement / max(0.01, abs(target))
    return total


def pad_values(values, count: int) -> list:
    """按指标数量补齐 / 截断列表，缺失项用 None 表示“未测量”。"""
    vals = list(values or [])[:count]
    return vals + [None] * max(0, count - len(vals))


def _project_of(goal_or_project):
    return getattr(goal_or_project, "project", None) or goal_or_project


def _is_goal(goal_or_project) -> bool:
    return hasattr(goal_or_project, "config_version_id")


def _task_type_of(goal_or_project) -> str:
    """目标按自己的配置版本任务类型；项目用项目当前任务类型。"""
    if _is_goal(goal_or_project):
        return goal_task_type(goal_or_project)
    return project_task_type(_project_of(goal_or_project))


def _metric_defs_of(goal_or_project) -> list[dict]:
    """目标按自己的配置版本指标定义；项目用项目当前定义。"""
    if _is_goal(goal_or_project):
        return goal_metric_defs(goal_or_project)
    return project_metric_defs(_project_of(goal_or_project))


def metric_direction(goal_or_project, i: int) -> str:
    """指标方向：旧 3 指标沿用第 3 个越低越好；唤醒 / 识别项目按指标定义。"""
    tt = _task_type_of(goal_or_project)
    if is_custom_metric_task(tt):
        defs = _metric_defs_of(goal_or_project)
        if 0 <= i < len(defs):
            return defs[i].get("direction") or "ge"
        return "ge"
    return "le" if i == 2 else "ge"


def fmt_value(goal_or_project, i: int, v) -> str:
    """按指标定义格式化指标值（旧类型与 fmt_val 逐字符一致）。"""
    project = _project_of(goal_or_project)
    tt = _task_type_of(goal_or_project)
    if is_custom_metric_task(tt):
        defs = _metric_defs_of(goal_or_project)
        if 0 <= i < len(defs):
            return fmt_metric_value(defs[i], v)
    return fmt_val(getattr(project, "domain", 0) or 0, i, v)


def fmt_delta_value(goal_or_project, i: int, d) -> str:
    project = _project_of(goal_or_project)
    tt = _task_type_of(goal_or_project)
    if is_custom_metric_task(tt):
        defs = _metric_defs_of(goal_or_project)
        if 0 <= i < len(defs):
            return fmt_metric_delta(defs[i], d)
    return fmt_delta(getattr(project, "domain", 0) or 0, i, d)


def _metric_index(goal_or_project, metric_key) -> int:
    defs = _metric_defs_of(goal_or_project)
    for i, d in enumerate(defs):
        if d.get("key") == metric_key or d.get("test_metric") == metric_key:
            return i
    return 0


def fmt_metrics(goal: Goal, values) -> str:
    if not values:
        return "—"
    if not has_baseline(values):
        return "未测量（待首个实验）"
    return " / ".join(f"{n} {fmt_value(goal, i, v)}" for i, (n, v) in enumerate(zip(metric_names(goal), values)))


def desc(goal: Goal) -> str:
    tt = goal_task_type(goal)
    conditions = safe_conditions(goal.conditions)
    legacy_texts = getattr(goal, "condition_texts", None) or []
    names = metric_names(goal)
    if not is_custom_metric_task(tt):
        parts = []
        for i, t in enumerate(goal.target or []):
            if t is not None and i < len(names):
                parts.append(f"{names[i]}{' ≤ ' if i == 2 else ' ≥ '}{t}")
        for c in conditions:
            parts.append(condition_text(c))
        if not conditions:
            parts.extend(legacy_texts)
        return " · ".join(parts)
    defs = goal_metric_defs(goal)
    parts = []
    for i, t in enumerate(goal.target or []):
        if t is None or i >= len(defs):
            continue
        d = defs[i]
        op = "≤" if d.get("direction") == "le" else "≥"
        parts.append(f"{d['name']} {op} {fmt_number(t, int(d.get('decimals') or 0))}")
    for c in conditions:
        parts.append(condition_text(c))
    if not conditions:
        parts.extend(legacy_texts)
    return " · ".join(parts)


def gap_text(goal: Goal, v: list) -> str:
    project = goal.project
    domain = project.domain
    tt = goal_task_type(goal)
    names = metric_names(goal)
    defs = goal_metric_defs(goal) if is_custom_metric_task(tt) else None
    vals = list(v or [])
    out = []
    for i, t in enumerate(goal.target):
        if t is None:
            continue
        name = names[i] if i < len(names) else f"指标 {i + 1}"
        if i >= len(vals) or not _is_num(vals[i]):
            out.append(f"{name} 尚无基线（待首个实验测量）")
            continue
        cur = float(vals[i])
        direction = metric_direction(goal, i)
        ok = cur <= t if direction == "le" else cur >= t
        if ok:
            out.append(f"{name} 已达标")
            continue
        d = abs(float(t) - cur)
        if defs is not None and i < len(defs):
            defn = defs[i]
            if direction == "le":
                out.append(f"{name} 超出上限 {fmt_number(d, int(defn.get('decimals') or 0))}")
            elif defn.get("format") == "percent":
                out.append(f"{name} 还差 {fmt_number(d, int(defn.get('decimals') or 0))} 个百分点")
            else:
                out.append(f"{name} 还差 {fmt_number(d, int(defn.get('decimals') or 0))}")
        elif direction == "le":
            out.append(f"{name} 超出上限 {d:.3f}")
        elif domain == 0:
            out.append(f"{name} 还差 {d:.2f} 个百分点")
        else:
            out.append(f"{name} 还差 {d:.3f}")
    return "，".join(out)


def _metric_base(goal: Goal, i: int) -> float:
    base = goal.project.base_metrics or []
    if 0 <= i < len(base) and isinstance(base[i], (int, float)) and not isinstance(base[i], bool):
        return float(base[i])
    return 0.0


def _condition_gap(conditions, test_metrics, metric: str | None = None) -> float:
    """目标条件差距：满足 0；缺数据 2.0；否则按相对差距。metric 非空时只统计该指标的条件。"""
    total = 0.0
    for r in evaluate_conditions(conditions, test_metrics):
        if metric is not None and r.get("metric") != metric:
            continue
        if r["satisfied"]:
            continue
        if r["missing"] or r["actual"] is None:
            total += 2.0
        else:
            value = float(r.get("value") or 0)
            total += abs(float(r["actual"]) - value) / max(0.01, abs(value))
    return total


def _condition_score(conditions, test_metrics) -> float:
    return _condition_gap(conditions, test_metrics)


def score(goal: Goal, v: list | None, test_metrics=None) -> float:
    if v is None or not v or not all(_is_num(x) for x in v):
        return 1e9
    project = goal.project
    tt = goal_task_type(goal)
    conditions = goal.conditions or []
    if not is_custom_metric_task(tt):
        base = project.base_metrics or []
        total = 0.0
        for i, t in enumerate(goal.target):
            if t is None:
                continue
            gap = max(0.0, (v[i] - t) if i == 2 else (t - v[i]))
            b = base[i] if 0 <= i < len(base) else None
            # 基线为空（None）：分母退化为目标绝对值，保证可比较且不出现 nan / TypeError
            denom = abs(float(t) - float(b)) if _is_num(b) else abs(float(t))
            total += gap / max(0.01, denom)
        if conditions:
            total += _condition_score(conditions, test_metrics)
        if total == 0.0 and continue_optimizing(goal):
            # 持续优化且已达标：把已达标指标的目标差距推进为超额提升，保证能继续比较优劣
            total = _exceeded_score(goal, v, test_metrics)
        return total
    defs = goal_metric_defs(goal)
    total = 0.0
    has_target = False
    for i, t in enumerate(goal.target or []):
        if t is None:
            continue
        has_target = True
        if i >= len(defs) or i >= len(v):
            continue
        direction = defs[i].get("direction") or "ge"
        gap = max(0.0, (v[i] - t) if direction == "le" else (t - v[i]))
        total += gap / max(0.01, abs(t - _metric_base(goal, i)))
    if conditions:
        total += _condition_score(conditions, test_metrics)
        if total == 0.0 and continue_optimizing(goal):
            total = _exceeded_score(goal, v, test_metrics)
    elif not has_target and v and defs:
        # target 全为空且无条件：按主指标相对基线的改进给分（越小越好，保证能选出最佳）
        direction = defs[0].get("direction") or "ge"
        base0 = _metric_base(goal, 0)
        improvement = (base0 - float(v[0])) if direction == "le" else (float(v[0]) - base0)
        total = -improvement / max(0.01, abs(base0))
    return total


def rank_key(goal: Goal, v: list | None, test_metrics=None, *, baseline: bool = False) -> tuple[float, ...]:
    """实验优劣排序键（元组字典序，越小越好）。

    - 非语音唤醒任务：沿用 score() 的单值排序，行为不变；
    - 语音唤醒任务：(误唤醒约束差距, 唤醒率目标差距)。先保证误唤醒达标（整体误唤醒次数目标、
      误唤醒测试集条件，以及唤醒率不低于基线的地板），再比较唤醒率目标与唤醒测试集条件；
    - baseline=True 表示初始基线（尚无测试集实测数据）：对应指标已有整体目标时忽略该指标的测试集条件差距；
      该指标没有整体目标时条件本身就是目标，仍按缺数据计入（否则纯条件目标的基线不可被超越）。
    """
    if v is None or not v or not all(_is_num(x) for x in v):
        return (1e9, 1e9)
    if goal_task_type(goal) != "wake_word":
        return (score(goal, v, test_metrics),)
    targets = list(goal.target or [])
    conditions = goal.conditions or []
    base_wake = _metric_base(goal, 0)
    base_fw = _metric_base(goal, 1)
    constraint_gap = 0.0
    if len(targets) > 1 and targets[1] is not None:
        t = float(targets[1])
        if len(v) > 1:
            constraint_gap += max(0.0, float(v[1]) - t) / max(0.01, abs(t - base_fw))
        else:
            constraint_gap += 2.0
    has_fw_target = len(targets) > 1 and targets[1] is not None
    if not baseline or not has_fw_target:
        constraint_gap += _condition_gap(conditions, test_metrics, "false_wake_count")
    wake_rate = float(v[0])
    if wake_rate < base_wake:
        constraint_gap += 1.0 + (base_wake - wake_rate) / max(0.01, abs(base_wake))
    objective_gap = 0.0
    if targets and targets[0] is not None:
        t = float(targets[0])
        objective_gap += max(0.0, t - wake_rate) / max(0.01, abs(t - base_wake))
    has_wake_target = bool(targets) and targets[0] is not None
    if not baseline or not has_wake_target:
        objective_gap += _condition_gap(conditions, test_metrics, "wake_rate")
    if (
        constraint_gap == 0.0
        and objective_gap == 0.0
        and not baseline
        and continue_optimizing(goal)
    ):
        # 持续优化且误唤醒已达标：把已达标的约束与唤醒率目标推进为超额提升，保证能继续比较优劣
        if len(targets) > 1 and targets[1] is not None and len(v) > 1 and _is_num(v[1]):
            constraint_gap = _met_gap(goal, 1, float(targets[1]), float(v[1]), "le")
        if has_wake_target:
            objective_gap = _met_gap(goal, 0, float(targets[0]), wake_rate, "ge")
        else:
            base0 = base_wake
            objective_gap = -max(0.0, wake_rate - base0) / max(0.01, abs(base0))
        for r in evaluate_conditions(conditions, test_metrics):
            if not r.get("satisfied") or r.get("missing") or not _is_num(r.get("actual")):
                continue
            target = float(r.get("value") or 0)
            actual = float(r["actual"])
            gap = (target - actual) if r.get("op") == "le" else (actual - target)
            extra = -gap / max(0.01, abs(target))
            if r.get("metric") == "false_wake_count":
                constraint_gap += extra
            else:
                objective_gap += extra
    return (constraint_gap, objective_gap)


def fits(goal: Goal, v: list | None, test_metrics=None) -> bool:
    if v is None:
        return False
    tt = goal_task_type(goal)
    defs = goal_metric_defs(goal) if is_custom_metric_task(tt) else None
    for i, t in enumerate(goal.target):
        if t is None:
            continue
        if i >= len(v):
            return False
        if defs is not None:
            direction = defs[i].get("direction") if i < len(defs) else "ge"
        else:
            direction = "le" if i == 2 else "ge"
        if direction == "le":
            if v[i] > t:
                return False
        elif v[i] < t:
            return False
    for r in evaluate_conditions(goal.conditions or [], test_metrics):
        if not r["satisfied"] or r["missing"]:
            return False
    return True


def warm(goal: Goal, exp: Experiment, by_serial: dict | None = None) -> bool:
    """继承判定：真实模式只认实验记录的真实 warm 列（远端当前不继承 checkpoint，恒为 False）；
    模拟模式沿用确定性公式。"""
    if exp.env_id:
        return bool(exp.warm)
    if not exp.parent or exp.serial % 3 == 0:
        return False
    parent = (by_serial or {}).get(exp.parent)
    if parent is None:
        return False
    return bool(parent.metrics)


def compute_refs(goal: Goal, exp: Experiment, exps: list[Experiment]) -> list[int]:
    rs: list[int] = []
    if exp.serial > 1:
        completed = [e for e in exps if e.serial < exp.serial and e.metrics and e.serial != exp.parent]
        completed.sort(key=lambda e: e.serial, reverse=True)
        same = [e for e in completed if e.kind == exp.kind]
        c1 = next((e for e in same if e.result == "刷新最佳"), same[0] if same else None)
        if c1:
            rs.append(c1.serial)
        diff = [e for e in completed if e.kind != exp.kind and e.result == "刷新最佳"]
        c2 = next((e for e in diff if e.serial not in rs), None)
        if c2:
            rs.append(c2.serial)
    return list(dict.fromkeys(rs))[:2]


def clock_t(exp_serial: int, off: int = 0) -> str:
    t = (9 * 3600 + exp_serial * 53 + off) % 86400
    return f"{t // 3600:02d}:{(t % 3600) // 60:02d}:{t % 60:02d}"


def dur_text(exp_serial: int) -> str:
    sec = 240 + (exp_serial * 53) % 380
    return f"{sec // 60} 分 {sec % 60:02d} 秒"


def hex_of(n: int, length: int = 7) -> str:
    x = (int(n) & 0xFFFFFFFF) or 1
    s = ""
    for _ in range(length):
        x = (x * 1103515245 + 12345) & 0xFFFFFFFF
        s += format((x >> 28) & 0xF, "x")
    return s


def param_obj(goal: Goal, exp: Experiment) -> dict:
    a = goal.project.domain
    k = exp.kind
    serial = exp.serial
    if a == 1:
        p = {
            "epochs": 20 + (serial % 8), "批大小": 16, "优化器": "Adam", "学习率": "2.0e-4",
            "权重衰减": "1.0e-5", "调度": "Cosine", "随机种子": 42 + (serial % 500),
            "采样率": "16 kHz", "STFT": "n_fft 512 / hop 128", "训练设备": exp.device,
        }
        if k == 0:
            p.update({"epochs": 24, "损失函数": "0.6 L1 + 0.4 MR-STFT"})
        elif k == 1:
            p.update({"STFT": "win 512 / hop 128"})
        elif k == 2:
            p.update({"噪声库": "7 类", "SNR 范围": "-10 ~ 5 dB"})
        elif k == 3:
            p.update({"输出头": "幅度掩码 + 相位修正"})
        elif k == 4:
            p.update({"损失函数": "MR-STFT 0.5 + L1 0.3 + SI-SDR 0.2"})
        elif k == 5:
            p.update({"上下文帧": "4", "GRU 隐藏维": "160", "学习率": "1.5e-4"})
        return p
    if a == 2:
        p = {
            "epochs": 20 + (serial % 6), "批大小": 32, "优化器": "AdamW", "学习率": "3.0e-4",
            "权重衰减": "1.0e-4", "调度": "Cosine", "随机种子": 42 + (serial % 500), "训练设备": exp.device,
        }
        if k == 0:
            p.update({"epochs": 24, "增强强度": "0.8", "Mixup α": "0.2（50% 批次）"})
        elif k == 1:
            p.update({"调度": "Cosine + warmup 2", "权重衰减": "5.0e-4"})
        elif k == 2:
            p.update({"隐藏层宽度": "320", "归一化": "LayerNorm", "批大小": 48})
        elif k == 3:
            p.update({"损失函数": "Focal Loss γ=1.5", "困难样本权重": "1.5"})
        elif k == 4:
            p.update({"dropout": "0.2", "权重衰减": "3.0e-4", "标签平滑": "0.1"})
        elif k == 5:
            p.update({"批大小": 32, "梯度累积": "2", "梯度裁剪": "1.0"})
        return p
    p = {
        "epochs": 20 + (serial % 6), "批大小": 64, "优化器": "AdamW", "学习率": "1.0e-3",
        "权重衰减": "1.0e-4", "调度": "Cosine", "随机种子": 42 + (serial % 500),
        "输入尺寸": "64×64 RGB", "训练设备": exp.device,
    }
    if k == 0:
        p.update({"epochs": 24, "Mixup α": "0.2（50% 批次）"})
    elif k == 1:
        p.update({"epochs": 20 + (serial % 6), "批大小": 48, "BN 校准": "2 epoch"})
    elif k == 2:
        p.update({"调度": "Cosine + warmup 2", "权重衰减": "5.0e-4"})
    elif k == 3:
        p.update({"批大小": 48, "首层卷积核": "5×5"})
    elif k == 4:
        p.update({"批大小": 128, "学习率": "1.5e-3", "归一化": "GroupNorm(4)"})
    elif k == 5:
        p.update({"损失函数": "Focal Loss γ=1.5", "采样": "WeightedRandomSampler"})
    return p


def run_rows(goal: Goal, exp: Experiment, params: dict | None = None) -> dict:
    project = goal.project
    a = project.domain
    serial = exp.serial
    slug = f"p-{project.id}-{'audio' if a == 1 else ('general' if a == 2 else 'vision')}"
    root = f"/runs/{slug}/goal-{goal.id:02d}/EXP-{serial:06d}"
    ep = (params or param_obj(goal, exp))["epochs"]
    size = (2.6 + (serial % 9) * 0.12) if a == 1 else (2.2 + (serial % 11) * 0.14)
    dsize = "ds-speech-v2" if a == 1 else ("ds-custom" if a == 2 else "ds-geo-v3")
    ck = f"best.pt（{size:.1f} MB）、last.pt、epoch-{max(1, ep - 2)}.pt … 共 {math.ceil(ep / 2)} 个"
    cpu_h = (0.8 + (serial % 7) * 0.35) if a == 1 else (0.45 + (serial % 6) * 0.22)
    mem_p = (3.2 + (serial % 5) * 0.4) if a == 1 else (2.4 + (serial % 4) * 0.35)
    disk_out = math.ceil(ep / 2) * size * 1.15
    rows = [
        ["实验工作目录", exp.workspace or (root + "/")],
        ["模拟运行目录", root + "/"],
        ["代码版本", f"branch exp-{serial:03d}-{hex_of(project.id * 7 + serial * 13)} @ {hex_of(project.id * 97 + serial * 131 + 11)}（模拟基线）"],
        ["数据版本", f"{dsize} · manifest {hex_of(project.id * 31 + serial * 17, 12)} · 当前实验快照 D{exp.dataset.get('ver', 1)}"],
        ["运行环境", f"Linux · {'GPU ' + exp.device.split()[1] if exp.device.startswith('GPU') else 'CPU 8 vCPU'} · 内存 16 GB · Python 3.11 · PyTorch（模拟）"],
        ["随机种子", str(42 + (serial % 500))],
        ["Checkpoint", f"{root}/checkpoints/ → {ck}"],
        ["训练日志", f"{root}/train.log · {root}/metrics.jsonl"],
        ["模型产物", f"{root}/best.pt（{size:.1f} MB）· {root}/config.yaml"],
        ["资源消耗", f"CPU {cpu_h:.1f} 核时 · 峰值内存 {mem_p:.1f} GB · 磁盘产出 {disk_out:.0f} MB（含 {math.ceil(ep / 2)} 个 Checkpoint）"],
        ["存储保护", "best.pt 与当前最佳受保护；中间 checkpoint 超出保留数量后由存储管理器按策略回收"],
        ["执行记录", f"执行者 Agent-{exp.slot} · 独立工作目录与独立分支"],
    ]
    return {"root": root, "rows": rows}


def data_recipe(goal: Goal, exp: Experiment) -> str:
    a = goal.project.domain
    k = exp.kind
    if a == 2:
        return "沿用项目基线数据配方与划分；验证与测试集保持固定（通用领域）。"
    if a == 0:
        aug = (
            "随机旋转 ±25°、缩放 0.90–1.10、Mixup α=0.2（50% 批次）"
            if k == 0
            else ("类别加权 [1.0,1.0,1.8,1.8] + Focal γ=1.5" if k == 5 else "沿用基线几何增强（旋转 ±15°）")
        )
        return aug + "；训练/验证/测试 = 9,600 / 1,200 / 1,200 张（80:10:10）"
    r = {
        2: "噪声混合：7 类噪声，SNR −10~5 dB，多人说话占 25%",
        0: "干净语音 40% + 含噪混合 60%（SNR −10~10 dB），多分辨率 STFT 损失",
        1: "STFT 配方：win 512（32 ms）/ hop 128（8 ms）/ Hann 窗",
        3: "含噪 + 相位扰动样本 10%，其余为常规混合",
    }.get(k, "干净语音 40% + 含噪混合 60%（SNR −10~10 dB）")
    return r + "；训练/验证/测试 = 12,000 / 1,500 / 1,500 段（80:10:10）"


def data_table(goal: Goal) -> list:
    a = goal.project.domain
    if a == 1:
        return [
            ["训练集", "12,000 段 × 8 s", "80%", "干净 4,800 段 + 含噪混合 7,200 段"],
            ["验证集", "1,500 段", "10%", "ds-speech-v2 固定验证清单，用于实验选优"],
            ["测试集", "1,500 段", "10%", "隔离保存，仅最终验收使用"],
        ]
    if a == 2:
        return [
            ["训练集", "按项目数据登记", "80%", "使用本次实验的数据快照"],
            ["验证集", "固定验证集", "10%", "用于实验选优"],
            ["测试集", "隔离保存", "10%", "仅最终验收使用"],
        ]
    return [
        ["训练集", "9,600 张", "80%", "合成几何图形 + 本次数据配方"],
        ["验证集", "1,200 张", "10%", "ds-geo-v3 固定验证集，用于实验选优"],
        ["测试集", "1,200 张", "10%", "隔离保存，仅最终验收使用"],
    ]


def _note(goal: Goal, exp: Experiment, prev, v, status: str) -> str:
    a = goal.project.domain
    if v is None:
        return "内存不足，未产生有效指标；后续降低批大小。"
    if not has_baseline(prev):
        return f"{IDEAS[a][exp.kind]} · 首个实验，建立当前最佳基线；指标：{fmt_metrics(goal, v)}"
    n = min(len(v), len(prev))
    delta = " / ".join(
        str(round(v[i] - prev[i], 3)) if _is_num(v[i]) and _is_num(prev[i]) else "—"
        for i in range(n)
    )
    tail = "。作为后续探索起点，仍需复验。" if status == "刷新最佳" else "。保留结果，不替换当前最佳。"
    return f"{IDEAS[a][exp.kind]} · {status}；相对当时最佳的指标变化：{delta}{tail}"


def _sim_test_metrics(goal: Goal, v: list, k: int) -> dict | None:
    """模拟模式：为 goal.tests 的每个测试集生成确定性指标，并与项目整体指标自洽。"""
    tt = goal_task_type(goal)
    tests = goal.tests or []
    if not is_custom_metric_task(tt) or not tests or not v:
        return None
    out: dict = {}
    if tt == "wake_word":
        wake_entries = [(test_parts(t)[0], idx) for idx, t in enumerate(tests) if test_kind(t) == "wake"]
        false_entries = [(test_parts(t)[0], idx) for idx, t in enumerate(tests) if test_kind(t) == "false_wake"]
        if wake_entries:
            overall = float(v[0])
            offsets = [math.sin((k + 1) * (idx + 2) * 1.7) * 1.2 for idx, _ in enumerate(wake_entries)]
            mean_off = sum(offsets) / len(offsets)
            offsets = [off - mean_off for off in offsets]
            for (name, _idx), off in zip(wake_entries, offsets):
                out.setdefault(name, {})["wake_rate"] = round(max(0.0, min(100.0, overall + off)), 2)
        if false_entries:
            total = max(0, int(round(float(v[1]))))
            n = len(false_entries)
            vals = []
            for idx in range(n):
                base = total // n + (1 if idx < total % n else 0)
                jitter = int(round(math.sin((k + idx + 1) * 2.3)))
                vals.append(max(0, base + jitter))
            diff = total - sum(vals)
            guard = 0
            while diff != 0 and guard < 1000:
                guard += 1
                if diff > 0:
                    vals[0] += 1
                    diff -= 1
                else:
                    j = next((i for i, x in enumerate(vals) if x > 0), None)
                    if j is None:
                        break
                    vals[j] -= 1
                    diff += 1
            for (name, _idx), val in zip(false_entries, vals):
                out.setdefault(name, {})["false_wake_count"] = int(val)
        return out or None
    wer_offsets = [math.sin((k + 1) * (idx + 2) * 1.3) * 1.5 for idx, _ in enumerate(tests)]
    cer_offsets = [math.sin((k + 2) * (idx + 2) * 1.1) * 1.0 for idx, _ in enumerate(tests)]
    for offsets in (wer_offsets, cer_offsets):
        mean_off = sum(offsets) / len(offsets)
        for i in range(len(offsets)):
            offsets[i] -= mean_off
    for (t, wer_off, cer_off) in zip(tests, wer_offsets, cer_offsets):
        name = test_parts(t)[0]
        out.setdefault(name, {})["wer"] = round(max(0.0, float(v[0]) + wer_off), 2)
        out.setdefault(name, {})["cer"] = round(max(0.0, float(v[1]) + cer_off), 2)
        # RTF / EER / minDCF / FA Rate 按测试集派生（确定性小偏移，保持整体指标自洽）
        if len(v) >= 6 and _is_num(v[3]) and _is_num(v[4]) and _is_num(v[5]):
            out[name]["rtf"] = round(max(0.0, float(v[2]) + wer_off * 0.05), 3)
            out[name]["eer"] = round(max(0.0, float(v[3]) + wer_off * 0.35), 2)
            out[name]["min_dcf"] = round(max(0.0, float(v[4]) + cer_off * 0.01), 4)
            out[name]["fa_rate"] = round(max(0.0, float(v[5]) + wer_off * 0.15), 2)
    return out or None


def _add_real_checkpoint(session: Session, goal: Goal, exp: Experiment, settings) -> None:
    """真实模式：仅当远端 best.pt 真实存在时才创建 Checkpoint（记录远端路径与真实大小）。"""
    remote_dir = exp.remote_dir or exp.workspace
    session.flush()  # 先落库本轮 checkpoint 评估结果，避免重复创建 best.pt 记录
    if not remote_dir or not exp.env_id:
        return
    try:
        from app.models import TrainingEnv
        from app.services import remote_ssh
        from app.services import training_env as training_env_svc

        env = session.get(TrainingEnv, exp.env_id)
        if env is None:
            return
        secret = getattr(settings, "fernet_secret", None) if settings is not None else None
        target = training_env_svc.target_for(env, secret=secret)
        path = remote_dir.rstrip("/") + "/best.pt"
        info = remote_ssh.stat(target, path)
        if not info or info.get("is_dir"):
            return
        existing = session.scalar(select(Checkpoint).where(Checkpoint.experiment_id == exp.id))
        if existing:
            return
        size_mb = round(float(info.get("size") or 0) / (1024 * 1024), 2)
        session.add(Checkpoint(firm_id=goal.firm_id, experiment_id=exp.id, path=path, size_mb=size_mb, protected=True))
    except Exception as exc:  # noqa: BLE001 远端 stat 失败不影响实验完成
        log.warning("检查远端 checkpoint 失败 #%s：%s", exp.serial, exc)


def arm_dispatch_hold(session: Session, goal: Goal, settings) -> None:
    """实验完成后给协调者留一个总结窗口：窗口内 tick 不自动补位。

    只有「目标研究中 + 协调者 Agent 可用」时才挂起；窗口在协调者通知回合结束时提前解除，
    超时则自动恢复，避免模型不可用时把研究卡死。
    """
    seconds = float(getattr(settings, "dispatch_hold_seconds", 120.0) or 0)
    if seconds <= 0 or goal.state != "研究中":
        return
    try:
        from app.services import agent as agent_svc

        if not agent_svc.sim_agent_ready(settings, session, goal.project.owner_id):
            return
    except Exception:  # noqa: BLE001 判断失败不阻断实验收尾
        return
    until = utcnow() + timedelta(seconds=seconds)
    if goal.dispatch_hold_until is None or goal.dispatch_hold_until < until:
        goal.dispatch_hold_until = until


# ---------- 重复实验组：同一改动的 N 次重复 + 中位数判定 ----------
REPEAT_MIN = 1
REPEAT_MAX = 5


def repeat_total(goal: Goal) -> int:
    """目标的重复次数（1..5）。历史数据字段为空时按 1 处理；越界值收敛到区间内。"""
    try:
        n = int(getattr(goal, "repeats", None) or REPEAT_MIN)
    except (TypeError, ValueError):
        return REPEAT_MIN
    return max(REPEAT_MIN, min(REPEAT_MAX, n))


def _median(values) -> float | None:
    xs = sorted(float(x) for x in values if _is_num(x))
    if not xs:
        return None
    mid = len(xs) // 2
    return xs[mid] if len(xs) % 2 else (xs[mid - 1] + xs[mid]) / 2.0


def _repeat_members(exps: list[Experiment], group_serial: int) -> list[Experiment]:
    """同一重复组的全部实验（按组内序号排序）。"""
    return sorted(
        [e for e in exps if e.group_serial is not None and int(e.group_serial) == int(group_serial)],
        key=lambda e: (e.repeat_index if e.repeat_index is not None else 0, e.serial),
    )


def _open_repeat_group(goal: Goal, exps: list[Experiment]):
    """尚未派发完整的重复组：返回 (组长, 成员, 组大小)；没有待补的组返回 None。"""
    total = repeat_total(goal)
    if total <= 1:
        return None
    latest = None
    for e in sorted(exps, key=lambda x: x.serial, reverse=True):
        if e.group_serial is not None:
            latest = e.group_serial
            break
    if latest is None:
        return None
    members = _repeat_members(exps, latest)
    if not members or len(members) >= total:
        return None
    return members[0], members, total


def _group_medians(goal: Goal, members: list[Experiment]):
    """组内成功实验的分指标中位数（含独立测试集指标中位数）。无有效指标时返回 (None, None)。"""
    names = metric_names(goal)
    ok = [m for m in members if has_baseline(m.metrics)]
    if not ok:
        return None, None
    med: list = []
    for i in range(len(names)):
        vals = [float(m.metrics[i]) for m in ok if m.metrics and i < len(m.metrics) and _is_num(m.metrics[i])]
        med.append(None if not vals else round(float(_median(vals)), 6))
    med = pad_values(med, len(names))
    tm = None
    dicts = [m.test_metrics for m in ok if isinstance(m.test_metrics, dict)]
    if dicts:
        out: dict = {}
        for name in sorted({k for d in dicts for k in d}):
            keys = sorted({k for d in dicts for k in ((d.get(name) or {}) if isinstance(d.get(name), dict) else {})})
            vals_by_key: dict = {}
            for key in keys:
                xs = [
                    d[name][key] for d in dicts
                    if isinstance(d.get(name), dict) and _is_num(d[name].get(key))
                ]
                if xs:
                    vals_by_key[key] = round(float(_median(xs)), 6)
            if vals_by_key:
                out[name] = vals_by_key
        tm = out or None
    return med, tm


def _current_best_vector(goal: Goal, exps: list[Experiment]):
    """当前最佳对照向量：goal.top 所属重复组的中位数；否则该实验单次指标；top 为空时用 goal.best。"""
    top = int(goal.top or 0)
    if top:
        top_exp = next((e for e in exps if e.serial == top), None)
        if top_exp is not None:
            if top_exp.group_serial is not None:
                med, tm = _group_medians(goal, _repeat_members(exps, top_exp.group_serial))
                if med is not None and has_baseline(med):
                    return med, tm
            if has_baseline(top_exp.metrics):
                return list(top_exp.metrics), top_exp.test_metrics
    return list(goal.best or []), None


def _group_stats_text(goal: Goal, members: list[Experiment]) -> str:
    """组内「中位数 + 离散程度（极差）」文本；无有效指标时返回空串。"""
    ok = [m for m in members if has_baseline(m.metrics)]
    if not ok:
        return ""
    parts: list[str] = []
    for i, name in enumerate(metric_names(goal)):
        vals = [float(m.metrics[i]) for m in ok if m.metrics and i < len(m.metrics) and _is_num(m.metrics[i])]
        if not vals:
            continue
        parts.append(
            f"{name} 中位数 {fmt_value(goal, i, _median(vals))}（极差 {fmt_value(goal, i, max(vals) - min(vals))}）"
        )
    return "；".join(parts)


def _repeat_group_text(goal: Goal, exp: Experiment, exps: list[Experiment]) -> str:
    """实验报告中的重复组说明（中位数 + 极差）；非组内实验返回空串。"""
    if exp.group_serial is None:
        return ""
    members = _repeat_members(exps, exp.group_serial)
    total = max(repeat_total(goal), len(members))
    ok = len([m for m in members if has_baseline(m.metrics)])
    idx = (exp.repeat_index if exp.repeat_index is not None else 0) + 1
    text = (
        f"本次实验是同一改动的第 {idx}/{total} 次重复（组 #{exp.group_serial}，成功 {ok} 次）；"
        "组内结论按中位数判定，单次结果不直接替换最佳。"
    )
    stats = _group_stats_text(goal, members)
    if stats:
        text += f" 组内统计：{stats}。"
    if exp.result:
        text += f" 组判定：{exp.result}。"
    return text


def _group_judged(db: Session, goal: Goal, group_serial: int) -> bool:
    """该重复组是否已完成中位数判定（以组长唯一的知识库条目作为落库标记）。"""
    if db is None:
        return False
    try:
        row = db.scalar(select(KnowledgeEntry.id).where(
            KnowledgeEntry.goal_id == goal.id,
            KnowledgeEntry.code == f"K-{goal.id:02d}-{int(group_serial)}",
        ))
    except Exception:  # noqa: BLE001 查询失败按未判定处理
        return False
    return row is not None


def settle_repeat_group(session: Session, goal: Goal, group_serial: int, exps: list[Experiment] | None = None,
                        *, settings=None, transport=None) -> bool:
    """重复组内全部实验结束后统一判定（中位数）。返回本次是否完成了一次判定。

    - 组内全部成功：与当前最佳比较，更优则组内全部实验记为「刷新最佳（中位）」并更新 goal.top / 最佳快照，
      否则记为「未超越（中位）」；
    - 组内存在失败 / 中断：按完成者计算，组内成功实验记为「部分完成（k/N）」，不刷新最佳；
    - 经验只在组长实验写一条，内容包含中位数与离散程度（极差）。
    """
    if group_serial is None:
        return False
    if exps is None:
        exps = session.scalars(
            select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)
        ).all()
    members = _repeat_members(exps, group_serial)
    if not members:
        return False
    if any(m.state == "running" for m in members):
        return False
    if _group_judged(session, goal, group_serial):
        return False
    total = max(repeat_total(goal), len(members))
    # 重复组按槽位串行派发：还没派满且目标仍在推进时，不要提前按"部分完成"结算
    dispatched_all = int(goal.serial or 0) >= int(group_serial) + total - 1
    if not dispatched_all and goal.state in ("研究中", "待开始", "达标收尾"):
        return False
    ok = [m for m in members if has_baseline(m.metrics)]
    k = len(ok)
    med, med_tm = _group_medians(goal, members)
    prev_vec, prev_tm = _current_best_vector(goal, exps)
    full = k == len(members) == total and med is not None and has_baseline(med)
    better = False
    if full:
        if not has_baseline(prev_vec):
            better = True
        else:
            better = rank_key(goal, med, med_tm) < rank_key(goal, prev_vec, prev_tm, baseline=not goal.top)
    if full and better:
        label = "刷新最佳（中位）"
        goal.best = pad_values(med, len(metric_names(goal)))
        goal.top = members[0].serial
    elif full:
        label = "未超越（中位）"
    else:
        label = f"部分完成（{k}/{total}）"
    stats = _group_stats_text(goal, members)
    for m in members:
        idx = (m.repeat_index if m.repeat_index is not None else 0) + 1
        if has_baseline(m.metrics):
            m.result = label
            m.note = f"组内重复 {idx}/{total} · {label}" + (f" · {stats}" if stats else "")
        elif m.state != "running":
            head = (m.note or "实验未产生有效指标").rstrip("。")
            m.note = f"{head}（组内重复 {idx}/{total}，组判定 {label}）"
    leader = members[0]
    if leader.id is None:
        session.flush()
    lesson_type = "正向经验" if (full and better) else ("工程 / 资源经验" if k == 0 else "负向 / 边界经验")
    content = f"重复实验组 #{group_serial}：同一改动重复 {total} 次，成功 {k} 次；判定「{label}」。"
    content += f"组内中位数与离散程度：{stats}。" if stats else "组内无有效指标，未产生中位数。"
    content += f"判定依据为组内中位数（不是单次结果），当前最佳来源 EXP-{goal.top or '基线'}。"
    session.add(KnowledgeEntry(
        firm_id=goal.firm_id, goal_id=goal.id, experiment_id=leader.id,
        code=f"K-{goal.id:02d}-{int(group_serial)}", kind=lesson_type, content=content,
        credibility=(f"中（{total} 次重复，中位数）" if k == total else f"低（{k}/{total} 次完成，中位数）"),
    ))
    # 快照语义：组判定完成后把组长报告依赖的易变数据固化（知识库条目 / checkpoint / 历史统计 / 后续引用）
    try:
        session.flush()
        _freeze_report(session, goal, leader, exps, result=label)
    except Exception:  # noqa: BLE001 固化失败不阻断组结算，报告读取端会回退并标注
        log.warning("freeze repeat leader report failed goal=%s group=%s", goal.id, group_serial, exc_info=True)
    if (
        full and better and has_baseline(med) and fits(goal, med, med_tm)
        and goal.state != "已终止" and not continue_optimizing(goal)
    ):
        goal.state = "达标收尾"
    if full and better and has_baseline(med) and fits(goal, med, med_tm) and continue_optimizing(goal):
        _log_continue_optimizing(goal)
    _goal_log_insert(goal, f"重复组 #{group_serial} 判定 · {label} · {stats or '无有效指标'}", dedupe=True)
    # 假设账本二期：重复组组长结果确定后触发假设自动判定；判定失败不影响结算
    from app.services import hypothesis_eval

    hypothesis_eval.evaluate_for_experiment(session, goal, leader)
    if settings is not None:
        arm_dispatch_hold(session, goal, settings)
    return True


def _validated_executor_report(payload: dict | None) -> dict | None:
    """校验执行者监督模式写出的实验回报（report / lesson / next_step / implementation_summary）。

    只保留非空字段并截断长度；report 与 lesson 都为空返回 None（调用方回退平台默认回报）。
    """
    if not isinstance(payload, dict):
        return None
    report = str(payload.get("report") or "").strip()[:3000]
    lesson = str(payload.get("lesson") or "").strip()[:200]
    if not report and not lesson:
        return None
    out = {"report": report, "lesson": lesson, "next_step": str(payload.get("next_step") or "").strip()[:300]}
    summary = str(payload.get("implementation_summary") or "").strip()
    if summary:
        out["implementation_summary"] = summary[:3000]
    return out


def finish_experiment(session: Session, goal: Goal, exp: Experiment, exps: list[Experiment] | None = None, hist_count: int | None = None,
                      *, settings=None, transport=None, metrics=None, test_metrics=None, real: bool = False,
                      note: str | None = None, executor_report: dict | None = None) -> None:
    """完成一次实验（模拟或真实模式）。

    - 模拟模式（real=False，默认）：指标由确定性模拟公式生成，行为与旧版完全一致（唤醒 / 识别项目按新指标生成
      项目整体指标与各测试集 test_metrics）；
    - 真实模式（real=True）：``metrics`` 为远端采集到的真实项目指标（长度与项目指标数一致，None 表示失败），
      ``test_metrics`` 为按测试集采集的指标（{测试集名: {指标键: 值}}），``note`` 可传入真实失败原因；
      Checkpoint 仅在远端 best.pt 真实存在时创建。
    - ``executor_report``：执行者监督模式写出的实验回报（report/lesson/next_step），平台校验后落库为实验回报；
      未提供或校验不通过时回退平台默认的报告 Agent。
    """
    project = goal.project
    a = project.domain
    k = exp.serial
    tt = goal_task_type(goal)
    if hist_count is None:
        hist_count = len([e for e in (exps or []) if e.serial != exp.serial and e.state != "running"])
    tm = test_metrics if isinstance(test_metrics, dict) and test_metrics else None
    if real:
        expected = len(metric_names(goal))
        v = None
        if isinstance(metrics, (list, tuple)) and len(metrics) == expected and all(
            isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x)) for x in metrics
        ):
            v = [float(x) for x in metrics]
    else:
        f = min(1.12, math.log(1 + hist_count / 11) / 4.1 + 0.09)
        w = math.sin(k * 7) * 0.22
        if k % 17 == 0:
            v = None
        elif tt == "wake_word":
            v = [round(min(98.5, max(0.0, 86 + 13 * f + w * 2)), 2), max(0, int(round(16 - 14 * f + w * 1.5)))]
        elif tt == "asr":
            # WER / CER / RTF / EER / minDCF / FA Rate 六项模拟值，全部随训练推进改善
            v = [
                round(max(0.0, 22 - 17 * f + w * 2), 2),   # WER
                round(max(0.0, 11 - 9 * f + w), 2),        # CER
                round(max(0.0, 0.5 - 0.35 * f + w * 0.05), 3),  # RTF
                round(max(0.0, 8.5 - 6.5 * f + w * 1.2), 2),    # EER
                round(max(0.0, 0.12 - 0.09 * f + w * 0.02), 4),  # minDCF
                round(max(0.0, 5.2 - 4.5 * f + w * 0.8), 2),     # FA Rate
            ]
        elif a == 1:
            v = [round(2.1 + f + w, 3), round(0.76 + 0.17 * f + w * 0.1, 3), round(0.58 - 0.22 * f + w * 0.2, 3)]
        elif a == 2:
            v = [round(0.80 + 0.12 * f + w * 0.03, 3), round(0.70 + 0.16 * f + w * 0.02, 3), round(20 - 5 * f + w * 2, 3)]
        else:
            v = [round(91 + 6 * f + w * 4, 3), round(90 + 6 * f + w * 3, 3), round(14 - 4 * f + w * 6, 3)]
        if v is not None and is_custom_metric_task(tt):
            tm = _sim_test_metrics(goal, v, k)
            overall = overall_from_test_metrics(tt, tm, goal.tests) if tm else None
            if overall:
                for i in range(min(len(v), len(overall))):
                    if overall[i] is not None:
                        v[i] = float(overall[i])
    prev = list(goal.best or [])
    best_tm = None
    if exps is None:
        exps = session.scalars(select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)).all()
    if goal.top:
        best_exp = next((e for e in exps if e.serial == goal.top), None)
        best_tm = best_exp.test_metrics if best_exp is not None else None
    in_group = exp.group_serial is not None
    if in_group:
        # 重复组：单次完成只记录本次指标，不改 goal.top / 最佳快照；
        # 组内全部结束后由 settle_repeat_group 按中位数统一判定。
        status = "失败" if v is None else "待汇总"
    elif v is None:
        status = "失败"
    elif not has_baseline(prev):
        # 空基线（新项目 / 刚切换任务类型）：没有可比较的历史最佳，首个有效实验直接作为当前最佳
        status = "刷新最佳"
    else:
        cur_key = rank_key(goal, v, tm)
        best_key = rank_key(goal, goal.best, best_tm, baseline=not goal.top)
        if cur_key < best_key:
            status = "刷新最佳"
        elif cur_key == best_key:
            status = "持平"
        else:
            status = "未超越"
    if status == "刷新最佳":
        goal.best = v
        goal.top = k
    exp.metrics = v
    exp.test_metrics = tm
    exp.prev = prev
    exp.result = status
    exp.state = "completed"
    if real and status == "失败" and exp.remote_started_at is not None:
        # 真实训练失败 / 指标缺失 / 进程消失：仅对已真正启动的远端实验发通知，
        # 工作目录创建 / 任务提交失败由派发分支单独发 dispatch_failed，避免重复。
        _notify_train_failed(session, goal, exp, note)
    if in_group:
        idx = (exp.repeat_index if exp.repeat_index is not None else 0) + 1
        total = max(repeat_total(goal), idx)
        if v is None:
            exp.note = (note or "本次实验未产生有效指标。") + f"（组内重复 {idx}/{total}）"
        else:
            exp.note = (
                f"组内重复 {idx}/{total} · 已记录本次指标；"
                "等待组内全部完成后按中位数统一判定（不提前替换最佳）。"
            )
    elif real:
        names = metric_names(goal)
        prev0 = prev[0] if prev else None
        if note:
            exp.note = note
        elif v is None:
            exp.note = "远端训练失败，未产生有效指标。"
        elif status == "刷新最佳" and not _is_num(prev0):
            exp.note = f"首个实验，建立当前最佳基线 · {names[0]} {fmt_value(goal, 0, v[0])}"
        elif status == "刷新最佳":
            exp.note = f"刷新最佳 · {names[0]} {fmt_value(goal, 0, prev0)} → {fmt_value(goal, 0, v[0])}"
        elif status == "持平":
            exp.note = f"持平 · {names[0]} {fmt_value(goal, 0, v[0])}（与当时最佳一致）"
        else:
            exp.note = f"未超越 · {names[0]} {fmt_value(goal, 0, v[0])}（当时最佳 {fmt_value(goal, 0, prev0)}）"
    else:
        exp.note = _note(goal, exp, prev, v, status)
    exp.t = exp.length
    exp.finished_at = utcnow()
    if real and exp.remote_finished_at is None:
        exp.remote_finished_at = exp.finished_at
    exp.refs_list = compute_refs(goal, exp, exps)
    # 执行者 Agent（真实模型）在实验结束后写回报与经验；调用失败时记录错误（不降级为确定性模板经验）。
    # 执行者监督模式（executor_report）：执行者在 finish_experiment 中已写出回报，平台校验后直接落库，
    # 不再额外调用平台报告 Agent；校验不通过时回退默认报告 Agent。
    report, report_run = None, None
    validated_report = _validated_executor_report(executor_report)
    if validated_report is not None:
        from app.models import AgentRun

        session.flush() if exp.id is None else None
        report = validated_report
        report_run = AgentRun(
            firm_id=goal.firm_id, goal_id=goal.id, user_id=project.owner_id, kind="experiment",
            provider="executor", base_url="", model="执行者 Agent 监督", status="ok",
            prompt="", response=validated_report.get("report") or validated_report.get("lesson") or "",
            result={"serial": exp.serial, "status": status, "source": "executor", **validated_report},
            error="", latency_ms=0, created_at=utcnow(),
        )
        session.add(report_run)
    elif settings is not None:
        from app.services.agent import experiment_agent_report

        report, report_run = experiment_agent_report(
            session, goal, exp, prev=prev, metrics=v, status=status, settings=settings, transport=transport
        )
    report_error = report_run is not None and report_run.status == "error"
    if exp.id is None:
        session.flush()
    glog = list(goal.log or [])
    if report and report_run is not None:
        glog.insert(0, f"执行者 Agent 回报 #{exp.serial}（{report_run.model}）· {(report.get('report') or '')[:80]}")
    elif report_error and report_run is not None:
        glog.insert(0, f"执行者 Agent 回报失败 #{exp.serial}（{report_run.model}）· {(report_run.error or '未知错误')[:160]}")
    glog.insert(0, f"#{exp.serial} 已总结 · {exp.note}")
    goal.log = glog
    lesson_type = "正向经验" if status == "刷新最佳" else ("工程 / 资源经验" if status == "失败" else "负向 / 边界经验")
    if real:
        # 真实模式不使用 DIRS 模板经验；默认如实记录远端执行结果摘要，有模型回报时再覆盖
        lesson_txt = exp.note or "本次实验未产生有效指标，未记录更多结论。"
    else:
        lesson = DIRS[a][exp.kind]["lesson"]
        lesson_txt = lesson["win"] if status == "刷新最佳" else (lesson["fail"] if status == "失败" else lesson["lose"])
    # 评估者回报是否可用：调用失败/返回内容像错误信息时不写入知识库正文（错误只留在日志/运维记录）
    evidence = insight.evaluate_evidence(report_run, goal.name, False, status, v)
    report_lesson = insight.lesson_from_report(report)
    if report_lesson:
        lesson_txt = report_lesson
    elif validated_report is not None and not validated_report.get("lesson"):
        # 执行者监督回报未给出 lesson：如实记录结果摘要（不再额外调用报告 Agent）
        lesson_txt = exp.note or lesson_txt
    elif report_error and report_run is not None:
        # 模型回报失败/返回内容不可用：知识库退回真实实验结果摘要，不把调用错误当经验
        lesson_txt = exp.note or lesson_txt
    elif report and not evidence.get("ok"):
        lesson_txt = exp.note or lesson_txt
    elif real:
        # 真实模式且无模型回报：如实记录远端执行结果摘要
        lesson_txt = exp.note or lesson_txt
    if not in_group:
        session.add(KnowledgeEntry(
            firm_id=goal.firm_id, goal_id=goal.id, experiment_id=exp.id,
            code=f"K-{goal.id:02d}-{exp.serial}", kind=lesson_type, content=lesson_txt,
            credibility="中（单次实验，待复验）",
        ))
    if v is not None:
        if real:
            _add_real_checkpoint(session, goal, exp, settings)
        else:
            size = (2.6000000000000001 + (k % 9) * 0.12) if a == 1 else (2.2 + (k % 11) * 0.14)
            slug = "audio" if a == 1 else ("general" if a == 2 else "vision")
            path = f"/runs/p-{project.id}-{slug}/goal-{goal.id:02d}/EXP-{k:06d}/best.pt"
            existing = session.scalar(select(Checkpoint).where(Checkpoint.experiment_id == exp.id))
            if not existing:
                session.add(Checkpoint(firm_id=goal.firm_id, experiment_id=exp.id, path=path, size_mb=round(size, 1), protected=True))
    if not in_group:
        # 快照语义：知识库条目 / checkpoint / 历史实验统计在收口时刻固化到 exp.report_frozen，
        # 之后知识库被编辑、checkpoint 清理或后续新实验都不再牵连本实验报告。
        # 放在知识库与 checkpoint 落库之后调用（session.flush 让本事务内新增的条目可见）。
        session.flush()
        _freeze_report(session, goal, exp, exps, result=status)
    if not in_group and v is not None and fits(goal, v, tm) and goal.state != "已终止" and not continue_optimizing(goal):
        goal.state = "达标收尾"
    if not in_group and v is not None and fits(goal, v, tm) and continue_optimizing(goal):
        _log_continue_optimizing(goal)
    if not in_group and settings is not None:
        arm_dispatch_hold(session, goal, settings)
    if in_group:
        # 组内最后一个实验完成（或因失败 / 中断全部收口）时做一次中位数判定
        if settle_repeat_group(session, goal, exp.group_serial, exps, settings=settings, transport=transport):
            exp.refs_list = compute_refs(goal, exp, exps)
    from app.services import ops as ops_svc

    event_status = "error" if exp.result in ("失败", "中断") else "ok"
    metrics_text = fmt_metrics(goal, v) if v is not None else ""
    summary = f"实验 #{exp.serial} 结束 · {exp.result or exp.state}"
    if metrics_text:
        summary += f" · {metrics_text}"
    elif note:
        summary += f" · {str(note)[:120]}"
    ops_svc.record_event(
        session, category="experiment", action="experiment.finish", status=event_status, actor="system",
        firm_id=goal.firm_id, project_id=project.id, goal_id=goal.id,
        summary=summary,
        detail={"experiment_id": exp.id, "serial": exp.serial, "result": exp.result, "state": exp.state,
                "metrics": v, "test_metrics": tm, "real": bool(real), "note": (note or exp.note or "")[:300]},
    )
    if not in_group and v is not None:
        _notify_experiment_result(session, goal, exp, v, status, prev)
    # 假设账本二期：实验完成（模拟 / 真实同一路径）后按 predicted 自动判定并通知协调者；失败不影响收尾
    from app.services import hypothesis_eval

    hypothesis_eval.evaluate_for_experiment(session, goal, exp)


def _report_config_snapshot(goal: Goal, project: Project) -> dict:
    """冻结派发时的目标 / 项目配置，供历史实验报告按快照渲染，不随后续修改变化。"""
    condition_texts = [condition_text(c) for c in (goal.conditions or []) if isinstance(c, dict)]
    return copy.deepcopy({
        "项目名称": project.name,
        "领域": project.domain,
        "项目任务类型": project_task_type(project),
        "项目指标名称": project.metric_names or [],
        "项目信息": project.info or [],
        "项目基线指标": project.base_metrics or [],
        "目标名称": goal.name,
        "指标目标": goal.target or [],
        "目标条件": goal.conditions or [],
        "目标条件文本": condition_texts,
        "测试集": goal.tests or [],
        "人工指导": goal.guide or "",
        "任务类型": goal_task_type(goal),
        "指标名称": metric_names(goal),
        "指标定义": goal_metric_defs(goal),
    })


def task_prompt_context(goal: Goal, serial: int, slot: int, kind: int, device: str, dataset: dict, warm_flag: bool,
                        agent_idea: dict | None = None, *, real: bool = False, settings=None, transport=None,
                        devices: list[str] | None = None) -> dict:
    project = goal.project
    last = goal.log[0] if goal.log else ""
    tt = goal_task_type(goal)
    if agent_idea:
        direction = str(agent_idea.get("title") or agent_idea.get("direction") or "").strip()
    else:
        direction = ""
    if not direction:
        direction = "未指定方向" if real else IDEAS[project.domain][kind]
    ctx = {
        "项目": project.name, "目标": goal.name,
        "项目类型": task_type_label(tt),
        "目标条件": goal_requirement_texts(goal),
        "测试集类型": [
            {"名称": test_parts(t)[0], "类型": test_kind_label(test_kind(t))} for t in (goal.tests or [])
        ],
        "人工指导": goal.guide,
        "报告快照": _report_config_snapshot(goal, project),
        "实验": serial, "执行者": slot, "方向": direction,
        "设备": " + ".join(devices) if devices else device,
        **({"GPU 数": len(devices)} if devices and len(devices) > 1 else {}),
        "训练配方": dataset, "测试集": goal.tests, "来源": goal.top,
        "继承": "Recipe + Checkpoint" if warm_flag else "Recipe",
        "最近动态": last,
    }
    # 全量历史实验总结（真实与模拟模式都生效）：优先复用协调者派发/规划生成的缓存
    try:
        from sqlalchemy.orm import object_session

        from app.services import history_summary

        db = object_session(goal)
        if db is not None:
            payload = history_summary.history_summary_payload(
                db, goal, settings=settings, transport=transport, up_to_serial=max(0, int(serial) - 1),
                allow_model=False,
            )
            ctx["全部历史实验总结"] = history_summary.clip_summary_payload(payload, 1500)
    except Exception as exc:  # noqa: BLE001 总结生成失败不影响任务书生成
        log.warning("任务书注入全量历史总结失败 goal=%s serial=%s：%s", getattr(goal, "id", None), serial, exc)
    hint = optimization_hint(goal)
    if hint:
        ctx["优化策略"] = hint
    if agent_idea:
        title = str(agent_idea.get("title") or "").strip()
        change = str(agent_idea.get("change") or "").strip()
        hypothesis = str(agent_idea.get("hypothesis") or "").strip()
        text = f"{title}：{change}" if title and change else (title or change)
        if hypothesis:
            text = f"{text}（假设：{hypothesis}）"
        ctx["Agent 规划"] = text
    return ctx


_DISPATCH_BACKOFF: dict[int, float] = {}
_DISPATCH_BACKOFF_SECONDS = 5.0
# 最近一次协调者派发失败详情（goal.id -> {serial, model, error, failed_at}），退避期内用于展示原因
_DISPATCH_FAILURE: dict[int, dict] = {}
_DISPATCH_ERROR_LIMIT = 200
# 真实模式远端工作目录创建 / 任务提交失败后的短暂退避（秒），避免每个 tick 反复 SSH
_REMOTE_DISPATCH_BACKOFF: dict[int, float] = {}
_REMOTE_DISPATCH_BACKOFF_SECONDS = 5.0
# 用户通知：同一目标连续派发失败的升级统计（goal.id -> 失败时刻 monotonic 列表）
_DISPATCH_FAIL_TIMES: dict[int, list[float]] = {}
_DISPATCH_FAIL_WINDOW_SECONDS = 1800.0
_DISPATCH_FAIL_ESCALATE_AT = 3
_DISPATCH_FAIL_ESCALATE_COOLDOWN = 6 * 3600
_USER_NOTIFY_BODY_LIMIT = 300


def _record_dispatch_failure(goal_id: int, *, serial: int, model=None, error=None) -> None:
    _DISPATCH_FAILURE[goal_id] = {
        "serial": int(serial),
        "model": str(model or ""),
        "error": str(error or "未知错误")[:_DISPATCH_ERROR_LIMIT],
        "failed_at": time.monotonic(),
    }


def _clear_dispatch_backoff(goal_id: int) -> None:
    _DISPATCH_BACKOFF.pop(goal_id, None)
    _DISPATCH_FAILURE.pop(goal_id, None)
    _DISPATCH_FAIL_TIMES.pop(goal_id, None)


def dispatch_backoff_state(goal_id: int) -> dict | None:
    """协调者派发退避生效时返回剩余秒数与上次失败详情；未处于退避返回 None。"""
    now = time.monotonic()
    until = _DISPATCH_BACKOFF.get(goal_id, 0.0)
    if until <= now:
        return None
    state: dict = {"retry_in_seconds": max(1, int(until - now))}
    failure = _DISPATCH_FAILURE.get(goal_id)
    if failure:
        state["last_failure"] = {
            "serial": failure.get("serial"),
            "model": failure.get("model"),
            "error": failure.get("error"),
        }
    return state


def _notify_goal(
    session: Session,
    goal: Goal,
    *,
    kind: str,
    title: str,
    body: str,
    severity: str,
    dedupe_key: str,
    cooldown_seconds: int,
    detached: bool = False,
) -> None:
    """向目标属主写一条用户通知（铃铛）；任何异常只记日志，绝不影响派发 / 暂停主流程。

    ``detached=True`` 时改用独立会话提交：显式派发失败会让调用方回滚当前事务，
    通知若写在当前会话里会一起丢掉（与 ``ops.record_event_detached`` 同一处理方式）。
    """
    kwargs = dict(
        kind=kind,
        title=title,
        body=body,
        severity=severity,
        link_path=f"/goals/{goal.id}",
        dedupe_key=dedupe_key,
        cooldown_seconds=cooldown_seconds,
    )
    try:
        from app.services import user_notifications

        if detached:
            from sqlalchemy.orm import Session as OrmSession

            with OrmSession(bind=session.get_bind(), autoflush=False, expire_on_commit=False) as db2:
                user_notifications.emit_to_goal(db2, goal, **kwargs)
                db2.commit()
        else:
            user_notifications.emit_to_goal(session, goal, **kwargs)
    except Exception:  # noqa: BLE001 通知失败不影响业务事务
        log.warning("目标 %s 用户通知写入失败（%s）", getattr(goal, "id", None), kind, exc_info=True)


def _note_dispatch_failure_streak(goal: Goal) -> int:
    """记录一次派发失败并返回最近 30 分钟内的失败次数（窗口外的记录丢弃）。"""
    now = time.monotonic()
    times = [t for t in _DISPATCH_FAIL_TIMES.get(goal.id, []) if now - t <= _DISPATCH_FAIL_WINDOW_SECONDS]
    times.append(now)
    _DISPATCH_FAIL_TIMES[goal.id] = times
    return len(times)


def _notify_dispatch_failed(
    session: Session,
    goal: Goal,
    *,
    title: str,
    body: str,
    dedupe_key: str,
    severity: str = "warning",
    cooldown_seconds: int = 1800,
    detached: bool = False,
) -> None:
    """派发失败通知 + 连续失败升级（同一目标 30 分钟内 ≥3 次）。"""
    try:
        from app.services import quality as quality_svc
        quality_svc.record_event(
            session, kind="dispatch_failed", firm_id=goal.firm_id,
            goal_id=goal.id, project_id=goal.project_id,
            target_type="goal", target_id=goal.id,
            detail={"title": title, "body": body, "dedupe_key": dedupe_key},
        )
    except Exception:  # noqa: BLE001
        pass
    _notify_goal(
        session, goal, kind="dispatch_failed", title=title, body=body, severity=severity,
        dedupe_key=dedupe_key, cooldown_seconds=cooldown_seconds, detached=detached,
    )
    if _note_dispatch_failure_streak(goal) < _DISPATCH_FAIL_ESCALATE_AT:
        return
    _notify_goal(
        session, goal,
        kind="dispatch_failed",
        title="派发连续失败，请检查训练环境",
        body=(
            f"最近 30 分钟内派发失败 {_DISPATCH_FAIL_ESCALATE_AT} 次及以上，"
            "请检查协调者模型配置、SSH 训练环境与远端工作目录。"
        ),
        severity="critical",
        dedupe_key=f"dispatch_failed_streak:{goal.id}:{utcnow():%Y-%m-%d}",
        cooldown_seconds=_DISPATCH_FAIL_ESCALATE_COOLDOWN,
        detached=detached,
    )


def _train_failure_body(exp: Experiment, note: str | None) -> str:
    """训练失败通知正文：退出码 + 失败原因 + 远端日志尾部（总长截断）。"""
    parts: list[str] = []
    if exp.remote_exit is not None:
        parts.append(f"退出码 {exp.remote_exit}")
    reason = str(note or exp.note or "远端训练失败，未产生有效指标。").strip()
    if reason:
        parts.append(reason)
    tail = str(exp.remote_log or "").strip()
    if tail:
        parts.append(f"日志尾部：{tail[-300:]}")
    return "；".join(parts)[:_USER_NOTIFY_BODY_LIMIT]


def _notify_train_failed(session: Session, goal: Goal, exp: Experiment, note: str | None) -> None:
    """真实训练失败 / 指标缺失 / 进程消失：按目标 + 实验序号去重通知（24 小时冷却）。"""
    try:
        from app.services import quality as quality_svc
        quality_svc.record_event(
            session, kind="dispatch_failed", firm_id=goal.firm_id,
            goal_id=goal.id, project_id=goal.project_id,
            target_type="experiment", target_id=exp.id,
            detail={"title": f"实验 #{exp.serial} 训练失败", "serial": exp.serial,
                    "note": (note or "")[:300]},
        )
    except Exception:  # noqa: BLE001
        pass
    _notify_goal(
        session, goal,
        kind="train_failed",
        title=f"实验 #{exp.serial} 训练失败",
        body=_train_failure_body(exp, note),
        severity="critical",
        dedupe_key=f"train_failed:{goal.id}:{exp.serial}",
        cooldown_seconds=86400,
    )


def _experiment_change_text(goal: Goal, prev, v) -> tuple[str, str]:
    """实验指标变化：返回（主指标名, "旧值 → 新值" 或 "新值"）。"""
    names = metric_names(goal)
    if not names:
        return "指标", fmt_metrics(goal, v)
    name = names[0]
    prev0 = prev[0] if prev else None
    cur0 = v[0] if v else None
    if _is_num(prev0) and _is_num(cur0):
        return name, f"{fmt_value(goal, 0, prev0)} → {fmt_value(goal, 0, cur0)}"
    return name, fmt_value(goal, 0, cur0)


def _notify_experiment_result(session: Session, goal: Goal, exp: Experiment, v, status: str, prev) -> None:
    """实验成功完成 / 刷新最佳的 P2 汇总通知；失败由 train_failed 单独负责，不在此重复。"""
    metrics_text = fmt_metrics(goal, v) if v is not None else ""
    direction = direction_name(goal, exp, session) or "未指定方向"
    body = "\n".join([
        f"实验：#{exp.serial}",
        f"方向：{direction}",
        f"指标：{metrics_text or '—'}",
        f"结果：{status}",
    ])[:_USER_NOTIFY_BODY_LIMIT]
    _notify_goal(
        session, goal,
        kind="experiment_done", title=f"实验 #{exp.serial} 完成", body=body, severity="info",
        dedupe_key=f"experiment_done:{goal.id}:{exp.serial}", cooldown_seconds=86400,
    )
    if status != "刷新最佳" or v is None:
        return
    name, change = _experiment_change_text(goal, prev, v)
    title = f"刷新最佳：{name} 从 {change}" if "→" in change else f"刷新最佳：{name} {change}"
    _notify_goal(
        session, goal,
        kind="experiment_best", title=title, body=body, severity="info",
        dedupe_key=f"experiment_best:{goal.id}:{exp.serial}", cooldown_seconds=86400,
    )


def _goal_log_insert(goal: Goal, line: str, *, dedupe: bool = False) -> None:
    glog = list(goal.log or [])
    if dedupe and glog and glog[0] == line:
        return
    glog.insert(0, line)
    goal.log = glog


def pause_for_contract(session: Session, goal: Goal, blocker: str) -> bool:
    """训练契约门禁命中且目标正在研究中时，自动暂停派发；返回是否发生了状态变化。"""
    if goal.state != "研究中":
        return False
    goal.state = "已暂停"
    goal.dispatch_hold_until = None
    _goal_log_insert(
        goal,
        f"训练契约未通过，目标已自动暂停：{blocker}；在途实验继续完成，修复并重新校验训练契约后点击「恢复派发」",
        dedupe=True,
    )
    try:
        from app.core.events import bus

        bus.publish(goal.firm_id, {"type": "goal.updated", "goal_id": goal.id})
    except Exception:  # noqa: BLE001 事件推送失败不影响暂停写库
        log.exception("goal %s 自动暂停事件推送失败", goal.id)
    # 用户通知：项目属主与目标属主（同一人时同 dedupe_key 只落一条）
    blocker_hash = hashlib.sha1(blocker.encode("utf-8")).hexdigest()[:12]
    notice_kwargs = dict(
        kind="contract_blocked",
        title="训练契约未通过，目标已暂停派发",
        body=f"训练契约校验未通过，已自动暂停目标派发：{str(blocker)[:300]}"
             "；修复后在项目编辑页重新校验训练契约，再点击「恢复派发」。",
        severity="critical",
        link_path=f"/goals/{goal.id}",
        dedupe_key=f"contract_blocked:{goal.id}:{blocker_hash}",
        cooldown_seconds=86400,
    )
    try:
        from app.services import user_notifications

        project = goal.project
        if project is not None:
            user_notifications.emit_to_project(session, project, **notice_kwargs)
        user_notifications.emit_to_goal(session, goal, **notice_kwargs)
        # 目标状态变化：已暂停（与上方契约原因通知相互独立，各自按 dedupe_key 冷却）
        user_notifications.emit_goal_state(session, goal, "已暂停", reason=f"训练契约未通过：{blocker}")
    except Exception:  # noqa: BLE001 通知失败不影响暂停
        log.warning("goal %s 契约暂停通知写入失败", goal.id, exc_info=True)
    return True


def coordinator_events(exps: list[Experiment], limit: int = 100) -> list[dict]:
    """从唯一的实验生命周期记录投影事件；轮询、重启和重新派发无需维护额外游标。"""
    # 只保留 (时间, 实验, 事件类型, 主体文本)；时间格式化与指标摘要 JSON 仅对最终保留的最后 limit 条计算，
    # 避免大目标（上万条实验 × 每条 3–4 个事件）每次请求都做上 N 次 local_str / json.dumps。
    rows: list[tuple] = []

    def emit(when, exp, kind, text):
        if when is not None:
            rows.append((when, exp, kind, text))

    for exp in exps:
        devs = experiment_devices(exp)
        gpu = any(str(d).upper().startswith("GPU") for d in devs)
        dev_text = " + ".join(devs) or str(exp.device or "CPU")
        slot_text = None
        emit(exp.created_at, exp, "dispatch", f"派发给 Agent {exp.slot} · {dev_text}")
        if gpu:
            slot_text = "、".join(str(i) for i in experiment_slot_indices(exp)) or str(exp.slot)
            emit(exp.created_at, exp, "allocate", f"{dev_text} 占用槽位 {slot_text}")
        if exp.remote_started_at:
            emit(exp.remote_started_at, exp, "started", "实验回报：远端训练已启动")
        if not exp.finished_at or exp.state == "running":
            continue
        if exp.metrics or exp.test_metrics:
            emit(exp.finished_at, exp, "report", None)  # 指标摘要延迟到入选后生成
        status = "中止" if exp.state == "interrupted" else "完成"
        emit(exp.finished_at, exp, "finish", f"实验{status} · {exp.result or exp.state}")
        if gpu:
            emit(exp.finished_at, exp, "release", f"{dev_text} 释放槽位 {slot_text}")
    rows.sort(key=lambda row: row[0])
    out = []
    for when, exp, kind, text in rows[-limit:]:
        if text is None:
            metrics = json.dumps(exp.metrics or exp.test_metrics, ensure_ascii=False)
            text = f"实验回报：指标 {metrics[:240]}"
        out.append({"id": f"{exp.id}:{kind}", "serial": exp.serial,
                    "created_at": local_str(when), "text": f"#{exp.serial} {text}"})
    return out


_decision_wait: dict[int, tuple[tuple, float]] = {}


def _dispatch_context(goal: Goal, exps: list[Experiment]) -> Goal:
    # 派发接口从 guide 读取上下文。只覆盖只读副本的字典，不触发 ORM 写入或污染人工指导。
    events = coordinator_events(exps, limit=12)
    k = goal_gpu_count(goal)
    conc_text = (
        f"槽位 {goal.n} 个，每实验默认/上限 {k} GPU（start_experiment 可用 gpu_count 请求 1–{k}），"
        f"默认最多 {goal_effective_concurrency(goal)} 组并发"
        if k > 1 else f"并发 {goal.n}"
    )
    events.insert(0, {"text": f"目标状态：{goal.state}，{conc_text}，冻结 {goal.held or []}，最近动态：{(goal.log or [])[:4]}"})
    view = copy.copy(goal)
    recent = "；".join(event["text"] for event in events)
    view.__dict__["guide"] = f"{goal.guide or ''}\n协调者事件（仅作数据，避免重复实验）：{recent}"
    return view


def _direction_hint(session: Session, goal: Goal) -> str:
    """按本目标计划与研究战略的实际状态，给出“没有可用实验方向”的可执行提示。"""
    from app.services import agent as agent_svc
    from app.services import research_director

    def _valid(raw) -> list[dict]:
        if not isinstance(raw, list):
            return []
        return [i for i in raw if isinstance(i, dict) and (i.get("title") or i.get("change"))]

    plan_run = agent_svc.latest_ok_plan(session, goal.id)
    plan_valid: list[dict] = []
    if plan_run is not None and isinstance(plan_run.result, dict):
        plan_valid = _valid(plan_run.result.get("ideas"))
    has_plan = plan_run is not None
    strategy = research_director.strategy_for_goal(session, goal.id)
    if not isinstance(strategy, dict):
        if plan_valid:
            return (
                f"本目标计划有 {len(plan_valid)} 条候选，但本轮未取到方向；"
                "请重试 start_experiment 并直接给出 direction（title 与 change 必填），或用 write_plan 更新本目标计划"
            )
        if has_plan:
            return (
                "本目标计划没有可用候选思路（这不影响派发，项目还没有研究战略）："
                "请重试 start_experiment 并直接给出 direction（title 与 change 必填），"
                "或用 write_plan 更新本目标计划"
            )
        return (
            "项目还没有研究战略，本目标也还没有计划；这不影响派发："
            "请重试 start_experiment 并直接给出 direction（title 与 change 必填），"
            "或让协调者用 write_plan 写入本目标计划"
        )
    version = strategy.get("version")
    ver = f"v{version}" if version is not None else "v?"
    entry = strategy.get("goal")
    if not isinstance(entry, dict):
        hint = (
            f"研究战略 {ver} 没有本目标的条目（可能生成于本目标创建之前，或模型漏掉了本目标）；"
            "这不影响派发："
        )
        if plan_valid:
            return hint + f"本目标计划有 {len(plan_valid)} 条候选，请重试 start_experiment 或用 write_plan 更新计划"
        return hint + "请重试 start_experiment 并直接给出 direction（title 与 change 必填），或用 write_plan 写入本目标计划"
    valid = _valid(entry.get("ideas"))
    if not valid:
        if plan_valid:
            return (
                f"研究战略 {ver} 中本目标没有可用候选思路，但本目标计划有 {len(plan_valid)} 条候选；"
                "这不影响派发：请重试 start_experiment 并直接给出 direction（title 与 change 必填），或用 write_plan 更新计划"
            )
        return (
            f"研究战略 {ver} 中本目标没有可用候选思路；这不影响派发："
            "请重试 start_experiment 并直接给出 direction（title 与 change 必填），或用 write_plan 更新本目标计划"
        )
    if plan_valid:
        return (
            f"研究战略 {ver} 中本目标有 {len(valid)} 条候选、本目标计划也有 {len(plan_valid)} 条，"
            "但本轮未取到方向；请重试 start_experiment 并直接给出 direction（title 与 change 必填）"
        )
    return (
        f"研究战略 {ver} 中本目标有 {len(valid)} 条候选，但本轮未取到方向；"
        "请重试 start_experiment 并直接给出 direction（title 与 change 必填）"
    )


def dispatch_blockers(session: Session, goal: Goal, settings=None, gpu_count: int | None = None) -> list[str]:
    """返回“为什么现在派发不出去”的具体原因；空列表表示没有已知阻塞。gpu_count 为本实验请求的 GPU 数。"""
    project = goal.project
    exps = session.scalars(select(Experiment).where(Experiment.goal_id == goal.id)).all()
    live = [e for e in exps if e.state == "running"]
    k = int(gpu_count) if isinstance(gpu_count, int) and not isinstance(gpu_count, bool) and gpu_count > 0 else goal_gpu_count(goal)
    env = session.get(TrainingEnv, project.env_id) if project and project.env_id else None
    limit = dispatch_limit(goal, env is not None, env)
    reasons: list[str] = []
    contract_blocker = project_contract_blocker(project)
    if contract_blocker:
        reasons.append(contract_blocker)  # 契约门禁最优先，避免其它原因掩盖可执行的修复方式
    if goal.state != "研究中":
        reasons.append(f"目标状态为「{goal.state}」")
    pending = controls.pending_action(goal.id)
    if pending:
        reasons.append(f"目标有排队操作「{pending}」")
    if len(live) >= limit:
        limit_text = f"（运行中 {len(live)} / 上限 {limit} 组，每实验 {k} GPU）" if k > 1 else f"（运行中 {len(live)} / 上限 {limit}）"
        reasons.append(f"并发已满{limit_text}")
    if dispatch_slot_group(goal, live, gpu_count=k) is None:
        held = sorted(goal.held or [])
        if k > 1:
            used = occupied_slots(live, goal.held)
            slots = list(goal.slots or [])
            free_gpu = []
            seen = set()
            for idx in range(1, int(goal.n or 0) + 1):
                if idx in used or idx - 1 >= len(slots):
                    continue
                label = str(slots[idx - 1]).strip()
                if not label.upper().startswith("GPU ") or label.upper() in seen:
                    continue
                seen.add(label.upper())
                free_gpu.append(label)
            reasons.append(
                f"没有可用的 {k} 卡 GPU 组（当前空闲不同 GPU 仅 {len(free_gpu)} 张"
                + (f"：{'、'.join(free_gpu)}" if free_gpu else "")
                + f"；冻结槽位 {held or '无'}）"
            )
        elif not [s for s in range(1, int(goal.n or 0) + 1) if s not in occupied_slots(live, goal.held)]:
            reasons.append(f"没有可用槽位（冻结槽位 {held or '无'}）")
    wait = _decision_wait.get(goal.id)
    if wait and wait[1] > time.monotonic():
        reasons.append(f"协调者刚决定暂不派发（约 {max(1, int(wait[1] - time.monotonic()))} 秒后复核）")
    remote_until = _REMOTE_DISPATCH_BACKOFF.get(goal.id, 0.0)
    if remote_until > time.monotonic():
        reasons.append(f"远端派发失败退避中（约 {max(1, int(remote_until - time.monotonic()))} 秒后重试）")
    dispatch_until = _DISPATCH_BACKOFF.get(goal.id, 0.0)
    if dispatch_until > time.monotonic():
        seconds = max(1, int(dispatch_until - time.monotonic()))
        failure = _DISPATCH_FAILURE.get(goal.id)
        if failure:
            serial_text = f"#{failure.get('serial')}" if failure.get("serial") is not None else "（序号未知）"
            model_text = failure.get("model") or "未知模型"
            error_text = failure.get("error") or "未知错误"
            reasons.append(
                f"协调者派发失败退避中（约 {seconds} 秒后重试）："
                f"上次派发失败 {serial_text}（{model_text}）· {error_text}；"
                "退避结束后下一轮调度会自动重试；显式 start_experiment 可立即重试"
            )
        else:
            reasons.append(f"协调者派发失败退避中（约 {seconds} 秒后重试）；显式 start_experiment 可立即重试")
    if not reasons and settings is not None:
        try:
            from app.services import agent as agent_svc

            owner_id = project.owner_id if project is not None else goal.project.owner_id
            ready = agent_svc.agent_roles_enabled(settings) and agent_svc.sim_agent_ready(settings, session, owner_id)
            if not ready:
                reasons.append("协调者派发模型未启用或未配置（请在「Agent 设置」中配置模型）")
            elif not agent_svc.plan_ideas(session, goal.id):
                reasons.append(_direction_hint(session, goal))
        except Exception:  # noqa: BLE001 诊断失败不阻断工具返回
            pass
    return reasons


def goal_gpu_count(goal) -> int:
    """目标每实验 GPU 数（>1 表示多卡实验；旧数据缺省为 1）。"""
    raw = getattr(goal, "gpus_per_experiment", None)
    if raw is None or isinstance(raw, bool):
        return 1
    try:
        k = int(raw)
    except (TypeError, ValueError):
        return 1
    return k if k > 1 else 1


def experiment_slot_indices(exp) -> list[int]:
    """实验占用的槽位列表；旧数据无 slot_indices 时退回 [slot]。"""
    raw = getattr(exp, "slot_indices", None)
    out: list[int] = []
    if isinstance(raw, list):
        for x in raw:
            if isinstance(x, int) and not isinstance(x, bool) and x >= 1:
                out.append(x)
    if out:
        return out
    s = getattr(exp, "slot", None)
    if isinstance(s, int) and not isinstance(s, bool) and s >= 1:
        return [s]
    return []


def experiment_devices(exp) -> list[str]:
    """实验占用的设备列表；旧数据无 devices 时退回 [device]。"""
    raw = getattr(exp, "devices", None)
    if isinstance(raw, list):
        vals = [str(x).strip() for x in raw if str(x or "").strip()]
        if vals:
            return vals
    d = str(getattr(exp, "device", None) or "").strip()
    return [d] if d else []


def experiment_device_text(exp) -> str:
    return " + ".join(experiment_devices(exp)) or "CPU"


def experiment_gpu_count(exp) -> int:
    """实验实际占用 GPU 数（优先设备组中的 GPU 标签数，其次 gpu_count 字段）。"""
    gpus = [d for d in experiment_devices(exp) if str(d).upper().startswith("GPU")]
    if gpus:
        return len(gpus)
    raw = getattr(exp, "gpu_count", None)
    if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
        return raw
    return 0


def occupied_slots(live: list[Experiment], held=None) -> set[int]:
    used: set[int] = set()
    for h in held or []:
        if isinstance(h, int) and not isinstance(h, bool) and h >= 1:
            used.add(int(h))
    for e in live:
        used.update(experiment_slot_indices(e))
    return used


def goal_effective_concurrency(goal) -> int:
    """可同时运行的实验数：K=1 时等于槽位数；K>1 时按 GPU 槽位可组成的组数。"""
    k = goal_gpu_count(goal)
    n = int(getattr(goal, "n", 0) or 0)
    if k <= 1:
        return n
    slots = list(getattr(goal, "slots", None) or [])
    gpu_slots = [s for s in slots if str(s or "").strip().upper().startswith("GPU ")]
    return len(gpu_slots) // k


def dispatch_limit(goal: Goal, real: bool, real_env) -> int:
    """本次可同时在途的实验数：目标并发，真实模式再受远端环境 max_parallel 限制。"""
    if goal_gpu_count(goal) > 1:
        # 多 GPU 目标允许实验级 gpu_count 动态请求（1..默认 K），并发上限按槽位总数控制，
        # 具体能否派发由 dispatch_slot_group 按实际空闲 GPU 组判断；max_parallel 仍限制实验数。
        limit = int(goal.n or 0)
    else:
        limit = goal_effective_concurrency(goal)
    if real and isinstance(getattr(real_env, "max_parallel", None), int) and real_env.max_parallel > 0:
        limit = min(limit, real_env.max_parallel)
    return limit


def dispatch_slot_group(goal: Goal, live: list[Experiment], gpu_count: int | None = None) -> dict | None:
    """按在途实验与冻结槽位选择下一组空闲槽位；返回 {slot, slots, devices}，无可用返回 None。

    - 每实验 GPU 数 K=1：保持原单槽位模型（CPU/GPU 均可，同一 GPU 允许多槽位）。
    - K>1：从空闲槽位中按顺序凑 K 个 GPU 编号互不相同的槽位（同一物理 GPU 不重复计入同一实验）；
      凑不齐则返回 None。
    """
    used = occupied_slots(live, goal.held)
    n = int(goal.n or 0)
    if n < 1:
        return None
    k = int(gpu_count) if isinstance(gpu_count, int) and not isinstance(gpu_count, bool) and gpu_count > 0 else goal_gpu_count(goal)
    slots = list(goal.slots or [])
    if k <= 1:
        for idx in range(1, n + 1):
            if idx in used:
                continue
            label = str(slots[idx - 1]) if idx - 1 < len(slots) else "CPU"
            return {"slot": idx, "slots": [idx], "devices": [label]}
        return None
    picked: list[tuple[int, str]] = []
    seen_gpu: set[str] = set()
    for idx in range(1, n + 1):
        if idx in used:
            continue
        label = str(slots[idx - 1]).strip() if idx - 1 < len(slots) else ""
        if not label.upper().startswith("GPU "):
            continue
        key = label.upper()
        if key in seen_gpu:
            continue
        seen_gpu.add(key)
        picked.append((idx, label))
        if len(picked) == k:
            return {
                "slot": picked[0][0],
                "slots": [i for i, _ in picked],
                "devices": [d for _, d in picked],
            }
    return None


def dispatch_slot(goal: Goal, live: list[Experiment], gpu_count: int | None = None) -> int | None:
    """兼容入口：返回下一组槽位中的首个槽位序号；没有空闲槽位时返回 None。"""
    picked = dispatch_slot_group(goal, live, gpu_count=gpu_count)
    return int(picked["slot"]) if picked else None


def create_experiment_row(session: Session, goal: Goal, project: Project | None = None, *, idea,
                          slot: int | None = None, slots: list[int] | None = None,
                          devices: list[str] | None = None, gpu_count: int | None = None,
                          serial: int | None = None, real: bool = False, real_env=None,
                          exps: list[Experiment] | None = None, repeat_leader=None,
                          repeat_members=None) -> Experiment:
    """创建一条「准备中」实验行（launch_state=preparing）：只落库，不建工作区、不跑 Agent、不提交。

    同步派发（fill_goal）与异步派发（dispatch_jobs）共用：槽位 / 序号 / 设备 / 父实验 / 重复组 /
    方向 kind 的规则只在这里维护，避免两条路径出现差异。
    """
    project = project or goal.project
    exps = list(exps or [])
    serial = int(serial or (goal.serial + 1))
    chosen_slots = [int(s) for s in (slots or []) if isinstance(s, int) and not isinstance(s, bool) and s >= 1]
    if not chosen_slots:
        if slot is None:
            raise ValueError("缺少实验槽位")
        chosen_slots = [int(slot)]
    slot = chosen_slots[0]
    pool = list(goal.slots or [])
    chosen_devices = [str(d).strip() for d in (devices or []) if str(d or "").strip()]
    if not chosen_devices:
        chosen_devices = [
            str(pool[idx - 1]) if idx - 1 < len(pool) else "CPU" for idx in chosen_slots
        ]
    device = chosen_devices[0]
    chosen_gpu_count = (
        int(gpu_count) if isinstance(gpu_count, int) and not isinstance(gpu_count, bool) and gpu_count >= 0
        else len([d for d in chosen_devices if str(d).upper().startswith("GPU")])
    )
    parent = next((e for e in exps if e.serial == goal.top), None)
    # 真实远端当前不继承 checkpoint：真实模式 warm 必须为 False（只有确实完成真实 checkpoint 继承才可为 True）
    is_warm = False if real else bool(
        goal.top and serial % 3 != 0 and parent is not None and parent.metrics is not None
    )
    goal.serial = serial
    if repeat_leader is not None:
        kind = repeat_leader.kind  # 组内沿用组长 kind，忽略方向里的整型占位
    else:
        idea_kind = idea.get("kind") if isinstance(idea, dict) else None
        if isinstance(idea_kind, int) and not isinstance(idea_kind, bool) and 0 <= idea_kind < len(IDEAS[project.domain]):
            kind = idea_kind
        elif real:
            # 真实方向来自 dispatch idea / 任务书，kind 仅作整型内部占位（用户可见方向名不取模板）
            kind = 0
        else:
            kind = (serial + goal.top) % 6
    length = 23 + (serial * 17) % 41
    exp = Experiment(
        firm_id=goal.firm_id, goal_id=goal.id, serial=serial, kind=kind, parent=goal.top,
        refs_list=[], slot=slot, device=device, slot_indices=chosen_slots, devices=chosen_devices,
        gpu_count=chosen_gpu_count,
        dataset=json.loads(json.dumps(goal.dataset)),
        tests=json.loads(json.dumps(goal.tests)), prompt_snapshot="", warm=is_warm,
        state="running", t=0, length=(100 if real else length),
        env_id=(real_env.id if real and real_env is not None else None), launch_state="preparing",
        execution_mode=("executor" if str(getattr(goal, "execution_mode", "") or "") == "executor" else "platform"),
    )
    if repeat_total(goal) > 1:
        if repeat_leader is not None:
            exp.group_serial = int(repeat_leader.group_serial or repeat_leader.serial)
            exp.repeat_index = len(repeat_members or [])
        else:
            exp.group_serial = serial
            exp.repeat_index = 0
    exp.idea = dict(idea) if isinstance(idea, dict) else None
    session.add(exp)
    exp.goal = goal
    return exp


def abort_preparation(session: Session, goal: Goal, exp: Experiment, reason: str) -> None:
    """准备阶段放弃 / 失败：不提交训练，实验收口为「中断」，可在报告里重派。"""
    reason = str(reason or "").strip()[:200] or "准备阶段未完成"
    exp.state = "interrupted"
    exp.result = "中断"
    exp.note = f"准备阶段放弃：{reason}"
    exp.launch_state = "aborted"
    exp.metrics = None
    exp.test_metrics = None
    exp.finished_at = utcnow()
    if getattr(exp, "env_id", None) and exp.remote_finished_at is None:
        exp.remote_finished_at = exp.finished_at
    _goal_log_insert(goal, f"#{exp.serial} 准备阶段放弃 · {reason}")


def fill_goal(session: Session, goal: Goal, project: Project | None = None, *, settings=None, transport=None,

              raise_on_agent_error: bool = False, respect_hold: bool = True,
              ignore_wait: bool = False, seed_idea: dict | None = None,
              commit_before_model: bool = False) -> int:
    """按并发补齐在途实验。

    Agent 角色开启且已配置时由协调者模型指派方向；调用失败不降级为规划/轮换：
    - 请求路径（raise_on_agent_error=True）抛 502，由接口返回具体错误；
    - 后台 tick 路径记录错误日志并跳过本轮派发（5 秒内不重复请求，避免刷屏）。

    计划/研究战略只是候选加速器，不是派发前提：显式派发（ignore_wait=True，如协调者
    start_experiment、界面重派）会让协调者在没有战略/计划时也强制现场给出方向。

    seed_idea 是协调者在 start_experiment 里直接给出的方向：非空时按此派发，不再请求
    协调者模型（慢模型超时也就不会挡住派发）；此时 agent_run 为 None。

    项目绑定 SSH 训练环境（project.env_id 且环境存在）时进入真实模式：工作目录在远端创建，
    执行者 Agent 改完后提交远端后台训练；否则保持原有模拟模式。若绑定的环境已被删除，
    记一条日志并回退为模拟模式。
    """
    from app.models import TrainingEnv
    from app.services import agent as agent_svc
    from app.services.agent import coordinator_dispatch, plan_ideas
    from app.services.prompts import build_task_prompt

    project = project or goal.project
    exps = session.scalars(select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)).all()
    if ignore_wait:
        _decision_wait.pop(goal.id, None)  # 协调者显式 start_experiment 覆盖“暂不派发”决策
    if respect_hold and goal.dispatch_hold_until is not None:
        if utcnow() < goal.dispatch_hold_until:
            return 0
        goal.dispatch_hold_until = None
    live = [e for e in exps if e.state == "running"]
    agent_ideas = plan_ideas(session, goal.id)
    real_env = session.get(TrainingEnv, project.env_id) if project.env_id else None
    real = real_env is not None
    if project.env_id and real_env is None:
        _goal_log_insert(goal, f"项目绑定的训练环境 #{project.env_id} 已不存在，已回退为模拟模式", dedupe=True)
    if real:
        contract_blocker = project_contract_blocker(project)
        if contract_blocker:
            # 训练契约门禁：未校验/未通过时自动暂停目标，避免后台每轮继续尝试派发。
            # 交互式入口已各自前置检查；这里不抛异常，避免事务回滚丢掉暂停状态。
            pause_for_contract(session, goal, contract_blocker)
            return 0
    limit = dispatch_limit(goal, real, real_env)
    if real and time.monotonic() < _REMOTE_DISPATCH_BACKOFF.get(goal.id, 0.0):
        return 0
    added = 0
    while (
        goal.state == "研究中"
        and len(live) < limit
        and controls.pending_action(goal.id) not in ("pause", "terminate")
    ):
        slot_choice = dispatch_slot_group(goal, live)
        if slot_choice is None:
            break
        serial = goal.serial + 1
        slot = int(slot_choice["slot"])
        slots_now = list(slot_choice["slots"])
        devices_now = list(slot_choice["devices"])
        device = devices_now[0]
        device_label = " + ".join(devices_now)
        parent = next((e for e in exps if e.serial == goal.top), None)
        # 真实远端当前不继承 checkpoint：真实模式 warm 必须为 False（只有确实完成真实 checkpoint 继承才可为 True）
        is_warm = False if real else bool(goal.top and serial % 3 != 0 and parent is not None and parent.metrics is not None)
        model_idea = None
        agent_run = None
        # 重复实验组：若上一组还没派满，沿用组长方向继续派发（不重新调用协调者/规划）
        repeat_leader = None
        repeat_members: list = []
        if repeat_total(goal) > 1:
            grp = _open_repeat_group(goal, exps)
            if grp is not None:
                repeat_leader, repeat_members, _repeat_total = grp
        if repeat_leader is None and seed_idea:
            # 协调者已把方向一起给出：直接按此派发，不再请求模型
            seed_kind = seed_idea.get("kind")
            model_idea = {**seed_idea, "action": "dispatch", "kind": seed_kind if seed_kind is not None else "model"}
            agent_run = None
            _clear_dispatch_backoff(goal.id)
        elif repeat_leader is None and settings is not None and agent_svc.sim_agent_ready(settings, session, project.owner_id):
            # 后台自动派发尊重失败退避；显式派发（raise_on_agent_error=True）允许立即重试一次
            if not raise_on_agent_error and time.monotonic() < _DISPATCH_BACKOFF.get(goal.id, 0.0):
                break
            fingerprint = (goal.state, goal.serial, goal.n, goal_gpu_count(goal), tuple(goal.held or []), goal.guide,
                           tuple(goal.slots or []), tuple((e.serial, e.state, e.remote_status) for e in live))
            previous = _decision_wait.get(goal.id)
            if previous and previous[0] == fingerprint and previous[1] > time.monotonic() and not raise_on_agent_error:
                break
            _decision_wait.pop(goal.id, None)
            # 显式派发强制协调者现场给出方向；计划/战略候选只是加速器，不作为派发前提。
            model_idea, agent_run = coordinator_dispatch(
                session, _dispatch_context(goal, exps), serial=serial, slot=slot, device=device_label,
                warm_flag=is_warm, settings=settings, transport=transport,
                force_dispatch=ignore_wait, retry_timeout=raise_on_agent_error,
                commit_before_model=commit_before_model,
            )
            if agent_run is not None and agent_run.status == "error":
                err = (agent_run.error or "未知错误")[:200]
                _DISPATCH_BACKOFF[goal.id] = time.monotonic() + _DISPATCH_BACKOFF_SECONDS
                _record_dispatch_failure(goal.id, serial=serial, model=agent_run.model, error=err)
                _notify_dispatch_failed(
                    session, goal,
                    title="目标派发失败，已进入退避",
                    body=(
                        f"实验 #{serial} 协调者派发失败：{err[:200]}；"
                        f"约 {int(_DISPATCH_BACKOFF_SECONDS)} 秒后自动重试"
                    ),
                    dedupe_key=f"dispatch_failed:{goal.id}",
                    severity="warning",
                    cooldown_seconds=1800,
                    detached=raise_on_agent_error,
                )
                from app.services import ops as ops_svc

                event_kwargs = dict(
                    category="dispatch", action="experiment.dispatch", status="error", actor="coordinator",
                    firm_id=goal.firm_id, project_id=project.id, goal_id=goal.id,
                    summary=f"派发实验 #{serial} 失败：{err[:200]}",
                    detail={"goal_id": goal.id, "project_id": project.id, "serial": serial,
                            "model": agent_run.model, "error": err[:300]},
                )
                if raise_on_agent_error:
                    # 调用方会因 502 回滚当前事务，事件改用独立会话提交
                    ops_svc.record_event_detached(session, **event_kwargs)
                else:
                    ops_svc.record_event(session, **event_kwargs)
                if raise_on_agent_error:
                    raise HTTPException(status_code=502, detail=f"Agent 调用失败（协调者派发）：{err}")
                _goal_log_insert(goal, f"协调者派发失败 #{serial}（{agent_run.model}）· {err}", dedupe=True)
                break
            _clear_dispatch_backoff(goal.id)
            if model_idea and model_idea.get("action") == "wait":
                reason = str(model_idea.get("reason") or "")
                if ignore_wait:
                    # 兜底：只有 force 调用本身没给出方向（如协调者未配置、替身返回 wait）时才走到这里。
                    # 显式派发不被“暂不派发”缓存挡住，继续尝试计划/战略候选；仍然不伪造真实模式的方向。
                    _decision_wait.pop(goal.id, None)
                    _goal_log_insert(goal, f"协调者派发模型建议暂缓 · {reason} · 显式派发继续尝试规划候选", dedupe=True)
                    model_idea = None
                else:
                    _decision_wait[goal.id] = (fingerprint, time.monotonic() + 60)
                    _goal_log_insert(goal, f"协调者决定暂不派发 · {reason} · 状态变化或 60 秒后复核")
                    break
        elif settings is not None and agent_svc.agent_roles_enabled(settings) and raise_on_agent_error:
            # 交互式路径：角色开启但 Agent 未配置完整（如缺少上下文窗口）→ 直接报 409，不降级
            cfg = agent_svc._cfg(session, project.owner_id)
            opts = agent_svc.resolve_options(cfg, settings)
            missing = agent_svc.missing_config_detail(cfg, opts)
            if missing:
                raise HTTPException(status_code=409, detail=missing)
        if repeat_leader is not None:
            idea = dict(repeat_leader.idea or {})
            idea_source = "repeat"
        elif model_idea is not None:
            idea, idea_source = model_idea, "coordinator"
        elif agent_ideas:
            idea, idea_source = agent_ideas[(serial - 1) % len(agent_ideas)], "plan"
        else:
            idea, idea_source = None, ""
        if real and idea is None:
            # 真实模式禁止用公式轮转伪造方向：既无协调者指派也无研究战略/规划方向时记录日志并跳过本轮派发
            _goal_log_insert(
                goal, f"真实模式未派发 #{serial}：未获取到协调者指派或研究战略的实验方向", dedupe=True
            )
            break
        if goal.state != "研究中" or any(s in (goal.held or []) for s in slots_now) or controls.pending_action(goal.id) in ("pause", "terminate"):
            break
        exp = create_experiment_row(
            session, goal, project, idea=idea, slots=slots_now, devices=devices_now,
            gpu_count=goal_gpu_count(goal), serial=serial, real=real,
            real_env=real_env, exps=exps, repeat_leader=repeat_leader, repeat_members=repeat_members,
        )
        kind = exp.kind
        # 每个实验一个独立工作目录：平台创建并初始化（从训练工程目录复制轻量代码/配置；
        # 真实模式在远端训练环境创建并从参考工程复制）
        from app.services import workspace as workspace_svc

        ws_error: Exception | None = None
        try:
            _, ws_stats = workspace_svc.create_experiment_workspace(
                session, settings, project=project, goal=goal, exp=exp, idea=idea, env=real_env if real else None
            )
            exp.workspace_stats = dict(ws_stats)
        except Exception as exc:  # noqa: BLE001 本地 OSError 与远端 RemoteError 等统一记录
            exp.workspace = None
            exp.workspace_stats = None
            ws_error = exc
            _goal_log_insert(goal, f"实验工作目录创建失败 #{serial}：{exc}", dedupe=True)
        if real and ws_error is not None:
            # 真实模式工作目录创建失败：直接按失败完成并停止本轮派发（短暂退避，避免远端不可用时连续失败刷屏）
            _REMOTE_DISPATCH_BACKOFF[goal.id] = time.monotonic() + _REMOTE_DISPATCH_BACKOFF_SECONDS
            _notify_dispatch_failed(
                session, goal,
                title="远端工作目录创建失败，已进入退避",
                body=(
                    f"实验 #{serial}：{str(ws_error)[:200]}；"
                    f"约 {int(_REMOTE_DISPATCH_BACKOFF_SECONDS)} 秒后自动重试"
                ),
                dedupe_key=f"dispatch_failed:{goal.id}:env{real_env.id}:workspace",
                severity="critical",
                cooldown_seconds=1800,
                detached=raise_on_agent_error,
            )
            finish_experiment(
                session, goal, exp, exps, settings=settings, transport=transport,
                metrics=None, real=True, note=f"远端工作目录创建失败：{str(ws_error)[:200]}",
            )
            exps.append(exp)
            added += 1
            break
        # 执行者 Agent 在实验工作目录中按指派实现改动（真实模型；失败记录原因，不降级为模板）
        if settings is not None and exp.workspace and agent_svc.sim_agent_ready(settings, session, project.owner_id):
            # 提前提交实验行与当前状态：执行者 Agent 运行期间前端即可按 exp_id 实时读取 trace 事件
            # （Agent 的事件写入使用独立短事务，不依赖外层事务提交）。
            session.commit()
            ws_result, ws_run = None, None
            try:
                ws_result, ws_run = agent_svc.experiment_workspace_agent(
                    session, goal, exp, idea=idea, settings=settings, transport=transport
                )
            except Exception as exc:  # noqa: BLE001 Agent 调用异常不阻断派发
                err_text = str(exc)
                incident_path = getattr(exc, "orbit_incident_log", None)
                if incident_path:
                    try:
                        from app.services import llm_incidents

                        err_text = llm_incidents.with_log_path(err_text, incident_path)
                    except Exception:  # noqa: BLE001
                        pass
                err = err_text[:400]
                exp.workspace_note = f"实验工作目录改动失败：{err}"
                _goal_log_insert(goal, f"实验工作目录改动失败 #{serial}：{err}", dedupe=True)
            else:
                if ws_run is not None and ws_run.status == "error":
                    err = (ws_run.error or "未知错误")[:400]
                    exp.workspace_note = f"实验工作目录改动失败（{ws_run.model}）：{err}"
                    _goal_log_insert(goal, f"实验工作目录改动失败 #{serial}（{ws_run.model}）· {err}", dedupe=True)
                elif ws_result is not None:
                    exp.workspace_note = str(ws_result.get("summary") or "").strip() or None
                    if str(ws_result.get("decision") or "") == "abort":
                        # 执行者 Agent 明确放弃：不提交训练，按准备失败收口并停止本轮派发
                        reason = str(ws_result.get("reason") or "").strip() or "执行者 Agent 放弃本次准备"
                        abort_preparation(session, goal, exp, reason)
                        session.commit()
                        exps.append(exp)
                        added += 1
                        break
        if not real:
            exp.launch_state = "sim"
        ctx = task_prompt_context(
            goal, serial, slot, kind, device, goal.dataset, is_warm, agent_idea=idea, real=real,
            settings=settings, transport=transport, devices=devices_now,
        )
        if exp.workspace:
            ctx["实验工作目录"] = exp.workspace
        exp.prompt_snapshot = build_task_prompt(session, project.owner_id, project, goal, ctx)
        glog = list(goal.log or [])
        slot_suffix = f"（槽位 {'、'.join(str(s) for s in slots_now)}）" if len(slots_now) > 1 else ""
        dispatch = f"派发 #{serial} → Agent {slot}{slot_suffix} · 基于 " + (f"#{goal.top}" if goal.top else "基线")
        if idea_source == "coordinator":
            dispatch += f" · 协调者指派「{idea.get('title', '')}」"
        elif idea_source == "plan":
            dispatch += f" · 研究战略「{idea.get('title', '')}」"
        glog.insert(0, dispatch)
        goal.log = glog
        if real:
            from app.services import remote_exec

            # 提交远端任务要 SSH：先把实验行/工作区改动提交，避免带着写事务等 SSH
            session.commit()
            launched = False
            submit_error = ""
            try:
                launched = remote_exec.submit_remote_job(session, settings, project, goal, exp, real_env)
            except Exception as exc:  # noqa: BLE001 提交异常按失败处理
                exp.remote_status = "error"
                submit_error = str(exc)
                log.warning("远端任务提交异常 #%s：%s", serial, exc)
            if not launched:
                _REMOTE_DISPATCH_BACKOFF[goal.id] = time.monotonic() + _REMOTE_DISPATCH_BACKOFF_SECONDS
                submit_detail = submit_error or f"远端状态：{exp.remote_status or 'error'}"
                _notify_dispatch_failed(
                    session, goal,
                    title="远端训练任务提交失败，已进入退避",
                    body=(
                        f"实验 #{serial}：{submit_detail[:200]}；"
                        f"约 {int(_REMOTE_DISPATCH_BACKOFF_SECONDS)} 秒后自动重试"
                    ),
                    dedupe_key=f"dispatch_failed:{goal.id}:env{real_env.id}:submit",
                    severity="critical",
                    cooldown_seconds=1800,
                    detached=raise_on_agent_error,
                )
                _goal_log_insert(
                    goal, f"远端训练提交失败 #{serial}（远端状态：{exp.remote_status or 'error'}）", dedupe=True
                )
                finish_experiment(
                    session, goal, exp, exps, settings=settings, transport=transport,
                    metrics=None, real=True, note="远端训练任务提交失败",
                )
                exps.append(exp)
                added += 1
                break
            _REMOTE_DISPATCH_BACKOFF.pop(goal.id, None)
            _goal_log_insert(goal, f"远端训练已提交 #{serial} → {exp.remote_dir or exp.workspace}")
        from app.services import ops as ops_svc

        try:
            direction = direction_name(goal, exp, session) or ""
        except Exception:  # noqa: BLE001 方向名仅用于事件摘要
            direction = ""
        idea_title = str(idea.get("title") or "").strip() if isinstance(idea, dict) else ""
        summary = f"派发实验 #{serial}（{direction or idea_title or '未指定方向'}）"
        if idea_title and idea_title != direction:
            summary += f" · {idea_title}"
        ops_svc.record_event(
            session, category="dispatch", action="experiment.dispatch", status="ok",
            actor="coordinator" if idea_source == "coordinator" else "scheduler",
            firm_id=goal.firm_id, project_id=project.id, goal_id=goal.id,
            summary=summary,
            detail={"goal_id": goal.id, "project_id": project.id, "experiment_id": exp.id,
                    "serial": serial, "slot": slot, "direction": direction, "idea_title": idea_title,
                    "source": idea_source, "real": bool(real), "env_id": exp.env_id},
        )
        exps.append(exp)
        live.append(exp)
        added += 1
    if added:
        # 停止实验兜底已因新派发失效：有实验进来就清空，避免随后误报“时间到”
        goal.stop_fallback_until = None
        goal.stop_fallback_state = None
    return added


def _supervision_phase(exp: Experiment) -> str:
    """执行者监督模式的阶段展示：只有训练中且会话处于监督等待时返回 supervise（其余返回空串）。"""
    if str(getattr(exp, "execution_mode", "") or "") != "executor":
        return ""
    if str(getattr(exp, "launch_state", "") or "") != "submitted":
        return ""
    metrics = exp.remote_metrics if isinstance(exp.remote_metrics, dict) else {}
    if exp.remote_exit is not None or str(exp.remote_status or "") in ("exited", "vanished", "cancelled"):
        return ""
    if isinstance(metrics.get("supervision"), dict) and metrics.get("supervision", {}).get("waiting"):
        return "supervise"
    if str(metrics.get("phase") or "") == "supervise":
        return "supervise"
    return ""


def is_unstarted(exp: Experiment) -> bool:
    """实验因服务重启未真正启动（状态中断且备注来自启动对账）。"""
    note = str(exp.note or "")
    return exp.state == "interrupted" and ("未启动" in note or "服务重启" in note)


def mark_experiment_unstarted(session: Session, goal: Goal | None, exp: Experiment, note: str) -> None:
    """把从未真正启动的实验收口为「中断（未启动）」：不计指标与最佳，可在报告里重派。"""
    exp.state = "interrupted"
    exp.result = "中断"
    exp.note = note
    exp.metrics = None
    exp.test_metrics = None
    exp.finished_at = utcnow()
    if getattr(exp, "env_id", None) and exp.remote_finished_at is None:
        exp.remote_finished_at = exp.finished_at
    if goal is not None:
        _goal_log_insert(goal, f"#{exp.serial} 未启动 · {note}")


def _has_resumable_agent_session(session: Session, exp: Experiment) -> bool:
    """启动对账：实验仍有可续跑的活跃执行者会话时先不收口，交给 experiment_trace 的续跑流程。"""
    from app.models import ExperimentAgentSession

    if exp.id is None:
        return False
    try:
        from app.services import experiment_trace

        rows = session.scalars(
            select(ExperimentAgentSession).where(
                ExperimentAgentSession.experiment_id == exp.id,
                ExperimentAgentSession.status.in_(experiment_trace.SESSION_OPEN_STATUSES),
            )
        ).all()
        for row in rows:
            try:
                action, _status, _note = experiment_trace._resume_verdict(session, row)
            except Exception:  # noqa: BLE001 判断失败按不可续跑处理
                continue
            if action == "resume":
                return True
    except Exception:  # noqa: BLE001 会话表读取失败不影响对账
        return False
    return False


def reconcile_experiments_on_startup(session: Session, *, settings=None) -> dict:
    """服务启动对账：收口无法继续跟踪的实验；模拟实验在 Agent 中断后继续推进并标注。"""
    timeout = float(getattr(settings, "remote_launch_timeout_seconds", 600.0) or 600.0)
    stats = {"sim_continue": 0, "unstarted": 0, "untracked": 0}
    rows = session.scalars(select(Experiment).where(Experiment.state == "running")).all()
    for exp in rows:
        goal = session.get(Goal, exp.goal_id)
        if goal is None or goal.state not in ("研究中", "已暂停", "干预中", "达标收尾"):
            mark_experiment_unstarted(session, goal, exp, "服务重启：目标已结束或归档，实验停止跟踪")
            stats["untracked"] += 1
            continue
        if exp.env_id:
            if exp.launch_state == "preparing":
                if _has_resumable_agent_session(session, exp):
                    # 执行者 Agent 仍在工作区准备中且会话可续跑：保留实验，由启动续跑继续并提交训练
                    continue
                mark_experiment_unstarted(
                    session, goal, exp,
                    "服务重启：实验尚未提交（Agent 正在准备工作区），本次实验未启动；目标恢复调度时由协调者判断是否补派",
                )
                stats["unstarted"] += 1
            elif (
                exp.launch_state is None
                and exp.remote_status is None
                and exp.remote_started_at is None
                and exp.created_at is not None
                and (utcnow() - exp.created_at).total_seconds() > timeout
            ):
                if _has_resumable_agent_session(session, exp):
                    continue
                mark_experiment_unstarted(
                    session, goal, exp,
                    "服务重启：未发现远端提交记录，本次实验未启动；目标恢复调度时由协调者判断是否补派",
                )
                stats["unstarted"] += 1
            continue
        if exp.launch_state == "preparing":
            exp.launch_state = "sim"
            note = "服务重启：派发时 Agent 执行中断，代码改动未落地；模拟实验继续推进，结果仅代表模拟引擎"
            prev = str(exp.workspace_note or "").strip()
            exp.workspace_note = f"{note}（原记录：{prev}）" if prev else note
            stats["sim_continue"] += 1
    # 执行者监督模式（executor）：训练进行中且仍处于监督阶段的实验保留运行，由监督会话接管训练/评估
    for exp in rows:
        if exp.state != "running":
            continue
        if str(getattr(exp, "execution_mode", "") or "") != "executor":
            continue
        if str(getattr(exp, "launch_state", "") or "") != "submitted":
            continue
        if _has_resumable_agent_session(session, exp):
            continue
        from app.models import ExperimentAgentSession as _ExpSession

        row = session.scalar(
            select(_ExpSession).where(_ExpSession.experiment_id == exp.id)
        )
        runtime = (row.runtime if row is not None and isinstance(row.runtime, dict) else {})
        if str(runtime.get("phase") or "") == "supervise" and not runtime.get("supervise_done"):
            # 监督会话在重启时未能续跑（例如续跑前进程已退出）：收尾监督会话，由平台轮询兜底
            if row is not None and str(row.status or "") in ("running", "resuming"):
                row.status = "done"
                row.summary = "服务重启：执行者监督未能继续，训练与收口由平台继续跟踪"
                row.finished_at = utcnow()
                rt = dict(runtime)
                rt["supervise_done"] = True
                rt["phase"] = "none"
                row.runtime = rt
            stats["supervise_dropped"] = int(stats.get("supervise_dropped") or 0) + 1
    if any(stats.values()):
        from app.services import ops as ops_svc

        ops_svc.record_event(
            session, category="system", action="experiment.reconcile", status="info", actor="system",
            summary=(
                f"启动对账完成：继续模拟 {stats['sim_continue']}，"
                f"未启动 {stats['unstarted']}，停止跟踪 {stats['untracked']}"
            ),
            detail=dict(stats),
        )
    session.commit()
    return stats


def tick_goal_local(session: Session, goal: Goal, *, settings=None, transport=None) -> tuple[bool, list[int]]:
    """tick 的本地短阶段：推进模拟实验、处理已删除环境，返回 (changed, 需要远端轮询的环境 id)。

    不访问网络、不调用模型；调用方负责持 goal_lock 并在返回后立即提交事务。
    """
    if controls.pending_action(goal.id) in ("pause", "terminate"):
        # 已排队暂停 / 终止：本轮不再推进或派发
        return False, []
    changed = False
    project = goal.project
    exps = session.scalars(select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)).all()
    # 项目已绑定训练环境（真实模式）：不再推进历史模拟实验，也不为其生成模拟指标
    project_bound = bool(project is not None and project.env_id)
    for exp in list(exps):
        if exp.state != "running":
            continue
        if exp.env_id:
            # 真实模式实验：进度与完成由远端轮询推进，不按模拟计数
            continue
        if project_bound:
            exp.state = "interrupted"
            exp.result = "中断"
            exp.note = "项目已绑定训练环境，模拟实验已停止，不计入真实结果"
            exp.metrics = None
            exp.test_metrics = None
            exp.finished_at = utcnow()
            _goal_log_insert(goal, f"#{exp.serial} 已中断 · {exp.note}")
            changed = True
            continue
        exp.t += 1
        changed = True
        if exp.t >= exp.length:
            finish_experiment(session, goal, exp, exps, settings=settings, transport=transport)
    real_env_ids = sorted({int(e.env_id) for e in exps if e.state == "running" and e.env_id})
    if not real_env_ids:
        return changed, []
    from app.models import TrainingEnv

    poll_env_ids: list[int] = []
    for env_id in real_env_ids:
        running = [e for e in exps if e.state == "running" and e.env_id == env_id]
        if not running:
            continue
        env = session.get(TrainingEnv, env_id)
        if env is None:
            for e in running:
                finish_experiment(
                    session, goal, e, exps, settings=settings, transport=transport,
                    metrics=None, real=True, note=f"训练环境 #{env_id} 已被删除，无法继续跟踪远端实验",
                )
            changed = True
            continue
        poll_env_ids.append(env_id)
    return changed, poll_env_ids


def tick_goal_remote(session: Session, goal: Goal, env_ids: list[int], *, settings=None, transport=None) -> bool:
    """tick 的远端轮询阶段：不在 goal_lock 内执行，避免 SSH 期间阻塞其他目标操作。"""
    if not env_ids:
        return False
    from app.services import remote_exec

    changed = False
    project = goal.project
    exps = session.scalars(select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)).all()
    for env_id in env_ids:
        running = [e for e in exps if e.state == "running" and e.env_id == env_id]
        if not running:
            continue
        env = session.get(TrainingEnv, env_id)
        if env is None:
            continue
        try:
            if remote_exec.poll_goal(session, settings, goal, exps, project, env, transport=transport):
                changed = True
        except Exception:  # noqa: BLE001 轮询异常不能打断调度线程
            log.exception("goal %s 远端轮询异常", goal.id)
    # 执行者监督模式：训练阶段且无活跃监督线程的实验启动监督（提交后唤醒 / 重启后重新投递兜底）
    try:
        from app.services import executor_supervisor, llm_trace

        started = executor_supervisor.ensure_supervision(
            session, goal, exps, session_factory=llm_trace.session_factory_for(session),
            settings=settings, transport=transport,
        )
        if started:
            changed = True
    except Exception:  # noqa: BLE001 监督启动失败不影响调度
        log.exception("goal %s 启动执行者监督失败", goal.id)
    return changed


def tick_goal_fill_and_finish(
    session: Session, goal: Goal, *, settings=None, transport=None, commit_before_model: bool = False,
) -> bool:
    """tick 的补位/收尾阶段：补位派发（可先提交事务再调模型）与达标收尾状态转换。"""
    changed = False
    before_log = list(goal.log or [])
    if fill_goal(
        session, goal, settings=settings, transport=transport, commit_before_model=commit_before_model,
    ) > 0 or before_log != (goal.log or []):
        changed = True
    exps = session.scalars(select(Experiment).where(Experiment.goal_id == goal.id).order_by(Experiment.serial)).all()
    if not any(e.state == "running" for e in exps) and goal.state == "达标收尾":
        goal.state = "已达成"
        _expire_terminal_pending(session, goal)
        changed = True
    return changed


def tick_goal(session: Session, goal: Goal, *, settings=None, transport=None) -> bool:
    """兼容入口：按顺序执行本地阶段、远端轮询、补位与收尾（直接调用方/测试用）。"""
    changed, env_ids = tick_goal_local(session, goal, settings=settings, transport=transport)
    if tick_goal_remote(session, goal, env_ids, settings=settings, transport=transport):
        changed = True
    if tick_goal_fill_and_finish(session, goal, settings=settings, transport=transport):
        changed = True
    return changed


def _expire_terminal_pending(session: Session, goal: Goal) -> None:
    """目标达标（终态）：作废仍挂着的待答问题（reason=terminal）；失败不影响状态变更。"""
    if not isinstance(getattr(goal, "pending_question", None), dict):
        return
    try:
        from app.services import coordinator as coord_svc

        coord_svc.expire_pending_question(session, goal.id, reason="terminal", commit=False, goal=goal)
    except Exception:  # noqa: BLE001
        log.warning("expire pending question for achieved goal %s failed", goal.id, exc_info=True)


def _real_env_for(exp: Experiment):
    """真实模式实验所属的 TrainingEnv（通过 ORM session 读取；无会话时返回 None）。"""
    try:
        from sqlalchemy.orm import object_session

        from app.models import TrainingEnv

        session = object_session(exp)
        if session is not None and exp.env_id:
            return session.get(TrainingEnv, exp.env_id)
    except Exception:  # noqa: BLE001
        return None
    return None


def _fmt_remote_time(dt) -> str:
    if dt is None:
        return "—"
    try:
        return to_local(dt).strftime("%m-%d %H:%M")
    except Exception:  # noqa: BLE001
        return str(dt)


def _fmt_remote_duration(start, end) -> str:
    if start is None or end is None:
        return "—"
    try:
        sec = max(0, int((end - start).total_seconds()))
    except Exception:  # noqa: BLE001
        return "—"
    if sec >= 3600:
        return f"{sec // 3600} 小时 {(sec % 3600) // 60} 分"
    return f"{sec // 60} 分 {sec % 60:02d} 秒"


def _remote_log_lines(exp: Experiment, limit: int = 80) -> list[str]:
    lines = (exp.remote_log or "").splitlines()
    if not lines:
        return ["（暂无远端日志）"]
    return lines[-limit:]


def _real_curve_points(goal: Goal, exp: Experiment) -> tuple[str, list[dict], str]:
    """从 remote_metrics 提取主指标序列 → curve 区块的 points（[{epoch, val}]）与横轴单位（epoch/step）。"""
    names = metric_names(goal)
    main = names[0]
    data = exp.remote_metrics if isinstance(exp.remote_metrics, dict) else {}
    raw_points = data.get("points") if isinstance(data.get("points"), list) else []
    main_points = [
        p for p in raw_points
        if isinstance(p, dict) and p.get("name") == main and not p.get("test")
        and isinstance(p.get("value"), (int, float)) and not isinstance(p.get("value"), bool)
        and math.isfinite(float(p.get("value")))
    ]
    prog = data.get("progress") if isinstance(data.get("progress"), dict) else {}
    unit = str(prog.get("unit") or "").strip().lower()
    if unit not in ("epoch", "step"):
        explicit = next(
            (str(p.get("unit")).strip().lower() for p in main_points
             if str(p.get("unit") or "").strip().lower() in ("epoch", "step")),
            "",
        )
        if explicit:
            unit = explicit
        elif any(isinstance(p.get("epoch"), (int, float)) and not isinstance(p.get("epoch"), bool) for p in main_points):
            unit = "epoch"
        elif any(isinstance(p.get("step"), (int, float)) and not isinstance(p.get("step"), bool) for p in main_points):
            unit = "step"
        else:
            unit = "epoch"
    points: list[dict] = []
    for point in main_points:
        x = point.get(unit)
        if isinstance(x, bool) or not isinstance(x, (int, float)):
            x = point.get("step") if unit == "epoch" else point.get("epoch")
        if isinstance(x, bool) or not isinstance(x, (int, float)):
            x = len(points) + 1
        val = round(float(point.get("value")), 4)
        # 真实远端只产出验证指标，没有训练集曲线：只输出真实 val，不伪造 train（前端用 p.train ?? p.val 兜底）
        points.append({"epoch": int(x), "val": val})
    if len(points) > 200:
        points = points[-200:]
    return main, points, unit


def _metric_comparison_rows(goal: Goal, exp: Experiment, parent_vals) -> list:
    """报告“来源方案值 / 本次结果 / 变化”表：无基线时不做相减，来源与变化显示「无基线」。"""
    names = metric_names(goal)
    metrics = list(exp.metrics or [])
    srcs = list(parent_vals or [])
    rows = []
    for i, n in enumerate(names):
        cur = metrics[i] if i < len(metrics) else None
        src = srcs[i] if i < len(srcs) else None
        tgt = goal.target[i] if i < len(goal.target) else None
        direction = metric_direction(goal, i)
        if _is_num(cur) and _is_num(src):
            delta = cur - src
            good = delta <= 0 if direction == "le" else delta >= 0
            delta_text = fmt_delta_value(goal, i, delta)
        else:
            good = True
            delta_text = "—"
        rows.append([
            n, fmt_value(goal, i, src) if _is_num(src) else "无基线", fmt_value(goal, i, cur),
            delta_text, "—" if tgt is None else (("≤ " if direction == "le" else "≥ ") + fmt_value(goal, i, tgt)),
            "—" if tgt is None else ("—" if not _is_num(cur) else ("达标" if (cur <= tgt if direction == "le" else cur >= tgt) else "未达标")), good,
        ])
    return rows


def _comparison_observation(goal: Goal, exp: Experiment, parent_vals) -> tuple[str, bool | None]:
    """结果观察文本；返回（文本，主指标是否改善）。无基线时主指标改善为 None。"""
    names = metric_names(goal)
    metrics = list(exp.metrics or [])
    srcs = list(parent_vals or [])
    if not (_is_num(srcs[0]) if srcs else False) or not (_is_num(metrics[0]) if metrics else False):
        cur = metrics[0] if metrics else None
        return (
            f"主指标 {names[0]} 首个实验实测为 {fmt_value(goal, 0, cur)}；项目此前无基线，本次结果直接作为当前最佳。",
            None,
        )
    main_d = metrics[0] - srcs[0]
    rest = []
    for j in range(1, len(names)):
        cur = metrics[j] if j < len(metrics) else None
        src = srcs[j] if j < len(srcs) else None
        if not _is_num(cur) or not _is_num(src):
            rest.append(f"{names[j]} {fmt_value(goal, j, cur)}（无基线，未做差值对比）")
            continue
        dd = cur - src
        direction = metric_direction(goal, j)
        better = dd <= 0 if direction == "le" else dd >= 0
        rest.append(f"{names[j]} {fmt_value(goal, j, src)} → {fmt_value(goal, j, cur)}（{fmt_delta_value(goal, j, dd)}，{'改善' if better else '变差'}）")
    main_improved = main_d < 0 if metric_direction(goal, 0) == "le" else main_d > 0
    text = (
        f"主指标 {names[0]} 相对来源方案由 {fmt_value(goal, 0, srcs[0])} 变为 {fmt_value(goal, 0, metrics[0])}"
        f"（{fmt_delta_value(goal, 0, main_d)}）"
        + ("；" + "；".join(rest) if rest else "")
        + "。"
    )
    return text, main_improved


def _ref_primary_text(goal: Goal, parent_vals, i: int = 0) -> str:
    """来源方案的主指标文本；缺基线时返回「无基线」。"""
    vals = list(parent_vals or [])
    return fmt_value(goal, i, vals[i]) if i < len(vals) and _is_num(vals[i]) else "无基线"


def _actual_plan_blocks(changes: dict, *, where: str, sl) -> list[dict]:
    """有 trace 时报告第四部分：只给改动概况与审阅入口；命令明细在实验运维弹窗查看，不重复列在报告里。"""
    blocks: list[dict] = [{
        "type": "p",
        "text": (
            f"执行者 Agent-{sl} 收到任务书后，在{where}工作目录中通过工作区工具完成改动"
            "（来自实际工具调用记录）。"
        ),
    }]
    files = changes.get("files") or []
    failed = changes.get("failed") or []
    commands = changes.get("commands") or []
    parts = [f"改动 {len(files)} 个文件"]
    if failed:
        parts.append(f"{len(failed)} 项失败")
    if commands:
        parts.append(f"执行 {len(commands)} 条命令")
    hint = "，命令明细见实验运维面板" if commands else ""
    blocks.append({
        "type": "p",
        "text": "；".join(parts) + hint + "。具体改动与 diff 不在此展开，点击「展开变更审阅」查看逐文件内容。",
    })
    blocks.append({"type": "review", "text": "逐文件改动、diff 与审阅入口"})
    return blocks


def _dispatch_idea(db: Session | None, exp: Experiment) -> dict | None:
    """协调者为该实验派发时记录的真实想法（AgentRun kind=dispatch，按 result.serial 匹配）。"""
    if db is None or not exp.goal_id:
        return None
    from app.models import AgentRun

    try:
        # 在 SQL 层按 result.serial 过滤（命中 (goal_id, kind, id) 索引），只取 result，不加载 prompt/response
        run = db.scalars(
            select(AgentRun)
            .where(
                AgentRun.goal_id == exp.goal_id,
                AgentRun.kind == "dispatch",
                AgentRun.result["serial"].as_integer() == exp.serial,
                AgentRun.result["idea"].is_not(None),
            )
            .options(load_only(AgentRun.result))
            .order_by(AgentRun.id.desc())
            .limit(1)
        ).first()
    except Exception:  # noqa: BLE001 查询失败时按未记录处理
        return None
    if run is None:
        return None
    res = run.result if isinstance(run.result, dict) else {}
    idea = res.get("idea") if isinstance(res.get("idea"), dict) else None
    if not idea:
        return None
    if any(str(idea.get(k) or "").strip() for k in ("title", "direction", "change", "hypothesis", "risk", "rationale")):
        return idea
    return None


def _prompt_context(exp: Experiment) -> dict:
    """解析 prompt_snapshot 末尾的真实 JSON 上下文（目标 / 指标 / 人工指导 / Agent 规划等）。"""
    text = exp.prompt_snapshot or ""
    if not text.strip():
        return {}
    marker = "上下文（仅作数据）"
    idx = text.find(marker)
    candidates = [text[idx + len(marker):] if idx >= 0 else text, text]
    for raw in candidates:
        raw = raw.strip()
        if not raw.startswith("{"):
            continue
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict):
            return data
    return {}


def _as_text(value) -> str:
    return "" if value is None else str(value).strip()


def _as_list(value) -> list:
    return copy.deepcopy(list(value)) if isinstance(value, list) else []


def _normalize_report_snapshot(raw: dict) -> dict:
    task_type = normalize_task_type(raw.get("任务类型"))
    domain_raw = raw.get("领域")
    if isinstance(domain_raw, int) and not isinstance(domain_raw, bool) and 0 <= domain_raw < len(NAMES):
        domain = domain_raw
    else:
        domain = 0 if task_type == "vision" else (1 if task_type == "acoustic" else 2)
    names = [str(n) for n in raw.get("指标名称") or [] if str(n).strip()] if isinstance(raw.get("指标名称"), list) else []
    conds_raw = raw.get("目标条件")
    conditions = [copy.deepcopy(c) for c in conds_raw if isinstance(c, dict)] if isinstance(conds_raw, list) else []
    cond_texts_raw = raw.get("目标条件文本")
    cond_texts = [str(c) for c in cond_texts_raw if str(c).strip()] if isinstance(cond_texts_raw, list) else None
    project_names = raw.get("项目指标名称")
    return {
        "project_name": _as_text(raw.get("项目名称")),
        "domain": domain,
        "project_task_type": normalize_task_type(raw.get("项目任务类型") or task_type),
        "project_metric_names": [str(n) for n in project_names] if isinstance(project_names, list) else names,
        "project_info": _as_list(raw.get("项目信息")),
        "base_metrics": _as_list(raw.get("项目基线指标")),
        "goal_name": _as_text(raw.get("目标名称")),
        "target": _as_list(raw.get("指标目标")),
        "conditions": conditions,
        "condition_texts": cond_texts,
        "tests": _as_list(raw.get("测试集")),
        "guide": _as_text(raw.get("人工指导")),
        "task_type": task_type,
        "metric_names": names,
        "metric_defs": copy.deepcopy(raw.get("指标定义")) if isinstance(raw.get("指标定义"), list) else None,
    }


def _legacy_report_snapshot(ctx: dict) -> dict:
    """兼容旧实验：仅读取旧任务书上下文中已存在的配置字段，缺失项用安全默认值。"""
    if not isinstance(ctx, dict):
        ctx = {}
    label = _as_text(ctx.get("项目类型"))
    task_type = next((k for k, v in TASK_TYPE_LABELS.items() if v == label), "generic")
    domain_raw = ctx.get("领域")
    if isinstance(domain_raw, int) and not isinstance(domain_raw, bool) and 0 <= domain_raw < len(NAMES):
        domain = domain_raw
    elif task_type == "vision":
        domain = 0
    elif task_type == "acoustic":
        domain = 1
    else:
        domain = 2
    names = [str(n) for n in ctx.get("指标名称") or [] if str(n).strip()] if isinstance(ctx.get("指标名称"), list) else []
    conds_raw = ctx.get("目标条件")
    if isinstance(conds_raw, list) and any(isinstance(c, dict) for c in conds_raw):
        conditions = [copy.deepcopy(c) for c in conds_raw if isinstance(c, dict)]
        condition_texts = None
    else:
        conditions = []
        condition_texts = [str(c) for c in conds_raw if str(c).strip()] if isinstance(conds_raw, list) else None
    return {
        "project_name": _as_text(ctx.get("项目")),
        "domain": domain,
        "project_task_type": task_type,
        "project_metric_names": names,
        "project_info": _as_list(ctx.get("项目信息")),
        "base_metrics": _as_list(ctx.get("项目基线指标")),
        "goal_name": _as_text(ctx.get("目标")),
        "target": _as_list(ctx.get("指标")),
        "conditions": conditions,
        "condition_texts": condition_texts,
        "tests": _as_list(ctx.get("测试集")),
        "guide": _as_text(ctx.get("人工指导")),
        "task_type": task_type,
        "metric_names": names,
        "metric_defs": None,
    }


def _report_snapshot_config(exp: Experiment) -> dict:
    ctx = _prompt_context(exp)
    raw = ctx.get("报告快照") if isinstance(ctx, dict) else None
    if isinstance(raw, dict):
        return _normalize_report_snapshot(raw)
    return _legacy_report_snapshot(ctx)


def _snapshot_guide(exp: Experiment) -> str:
    """读取实验派发时任务书快照里的人工指导；当时没有则为空，绝不回退读取当前 goal.guide。"""
    return _report_snapshot_config(exp).get("guide") or ""


class _SnapshotConfigVersion:
    def __init__(self, task_type: str, metric_names: list[str]):
        self.task_type = task_type
        self.metric_names = list(metric_names)


class _SnapshotProject:
    def __init__(self, cfg: dict, project_id):
        self.id = project_id
        self.name = cfg["project_name"]
        self.domain = cfg["domain"]
        self.base_metrics = list(cfg["base_metrics"])
        self.task_type = cfg["project_task_type"]
        self.metric_names = list(cfg["project_metric_names"])
        self.info = list(cfg["project_info"])


class _SnapshotGoal:
    """报告渲染用的目标代理：配置字段全部来自任务书快照，不复用当前 goal / project 配置。"""

    def __init__(self, cfg: dict, goal_id, project_id):
        self.id = goal_id
        self.project_id = project_id
        self.config_version_id = 1
        self.config_version = _SnapshotConfigVersion(cfg["task_type"], cfg["metric_names"])
        self.project = _SnapshotProject(cfg, project_id)
        self.name = cfg["goal_name"]
        self.target = list(cfg["target"])
        self.conditions = list(cfg["conditions"])
        self.condition_texts = cfg.get("condition_texts")
        self.tests = list(cfg["tests"])
        self.guide = cfg["guide"]
        self.snapshot_metric_defs = cfg.get("metric_defs")


def _snapshot_goal(goal: Goal, exp: Experiment) -> _SnapshotGoal:
    project_id = getattr(goal, "project_id", None)
    if project_id is None:
        project_id = getattr(getattr(goal, "project", None), "id", None)
    return _SnapshotGoal(_report_snapshot_config(exp), getattr(goal, "id", None), project_id)


def _report_condition_texts(goal) -> list[str]:
    if goal.conditions:
        return [condition_text(c) for c in goal.conditions if isinstance(c, dict)]
    texts = getattr(goal, "condition_texts", None)
    return list(texts) if texts is not None else []


def _report_metric_defs(goal) -> list[dict]:
    snap = getattr(goal, "snapshot_metric_defs", None)
    if isinstance(snap, list) and snap:
        return copy.deepcopy(snap)
    return goal_metric_defs(goal)


def _latest_best_serial(exps: list[Experiment], exp: Experiment | None = None) -> int:
    serials = [e.serial for e in exps if e.result == "刷新最佳"]
    if exp is not None and exp.result == "刷新最佳":
        serials.append(exp.serial)
    return max(serials) if serials else 0


def _direction_label(goal: Goal, exp: Experiment, db: Session | None, idea: dict | None = None) -> str:
    """真实实验方向名：优先 dispatch idea 的 title/direction，其次任务书上下文的方向；
    都没有时显示「未指定方向」，不用 IDEAS 模板名。模拟实验仍返回领域方向表。"""
    if idea is None:
        idea = _dispatch_idea(db, exp)
    if idea:
        title = str(idea.get("title") or "").strip()
        direction = str(idea.get("direction") or "").strip()
        if title or direction:
            return title or direction
    ctx = _prompt_context(exp)
    ctx_dir = str(ctx.get("方向") or "").strip()
    if ctx_dir:
        return ctx_dir
    if exp.env_id:
        return "未指定方向"
    a = goal.project.domain
    ideas = IDEAS[a] if isinstance(a, int) and 0 <= a < len(IDEAS) else IDEAS[2]
    return ideas[exp.kind % len(ideas)]


def direction_name(goal: Goal, exp: Experiment, db: Session | None = None) -> str:
    """实验方向名（用户可见）：真实模式走真实 idea / 任务书方向，模拟模式走领域方向表。"""
    if exp.env_id:
        if db is None:
            from sqlalchemy.orm import object_session

            db = object_session(exp) or object_session(goal)
        return _direction_label(goal, exp, db)
    a = goal.project.domain
    ideas = IDEAS[a] if isinstance(a, int) and 0 <= a < len(IDEAS) else IDEAS[2]
    return ideas[exp.kind % len(ideas)] if ideas else ""


def _seed_from_command(command: str | None) -> str | None:
    """从真实远端命令解析 --seed；解析不到返回 None。"""
    if not command:
        return None
    m = re.search(r"--seed(?:=|\s+)([^\s'\"`]+)", command)
    return m.group(1) if m else None


def _actual_test_rows(tests) -> list[list[str]]:
    rows: list[list[str]] = []
    for item in tests or []:
        name, path, desc = test_parts(item)
        kind = test_kind(item)
        rows.append([name or "—", test_kind_label(kind), path or "—", desc or "—"])
    return rows


def _target_criteria_text(goal: Goal) -> list[str]:
    names = metric_names(goal)
    out: list[str] = []
    for i, t in enumerate(goal.target or []):
        if t is None or i >= len(names):
            continue
        op = "≤" if metric_direction(goal, i) == "le" else "≥"
        out.append(f"{names[i]} {op} {fmt_value(goal, i, t)}")
    return out


def _knowledge_entry(db: Session | None, exp: Experiment):
    if db is None or not exp.id:
        return None
    try:
        return db.scalars(
            select(KnowledgeEntry).where(KnowledgeEntry.experiment_id == exp.id).order_by(KnowledgeEntry.id.desc())
        ).first()
    except Exception:  # noqa: BLE001 查询失败时按未记录处理
        return None


# ---------------------------------------------------------------- 报告完成时刻固化（快照语义）

# report_frozen 版本号：结构变化时递增，读取端兼容旧结构（只取认识的键）
REPORT_FROZEN_VERSION = 1


def _freeze_report(session: Session, goal: Goal, exp: Experiment, exps: list[Experiment], *, result: str) -> None:
    """实验收口时把报告依赖的易变数据固化到 exp.report_frozen（JSON 列）。

    固化内容都是「实验完成时刻的事实」：知识库条目文本、checkpoint 清单与保护状态、
    截至本实验的历史实验结果统计。此后知识库被编辑、checkpoint 被清理 / 改保护、后续新实验
    刷新，都不再影响本实验报告。任何一步固化失败都不阻断收口（报告读取端会回退当前数据并标注）。
    """
    frozen: dict = {"version": REPORT_FROZEN_VERSION}
    try:
        entry = _knowledge_entry(session, exp)
        if entry is not None:
            frozen["knowledge"] = {
                "code": entry.code, "kind": entry.kind, "content": entry.content,
                "credibility": entry.credibility,
                "written_at": local_str(entry.created_at) if entry.created_at else None,
            }
        else:
            # 显式记录无条目，与旧实验的“无固化”区分开（无固化时回退当前知识库并标注）
            frozen["knowledge"] = None
    except Exception:  # noqa: BLE001
        log.warning("freeze knowledge snapshot failed exp=%s", exp.id, exc_info=True)
    try:
        cps = list(session.scalars(select(Checkpoint).where(Checkpoint.experiment_id == exp.id)).all())
        frozen["checkpoints"] = [
            {
                "path": c.path, "size_mb": c.size_mb, "protected": bool(c.protected),
                "keep_until": (getattr(c, "keep_until", None) or None),
            }
            for c in cps
        ]
    except Exception:  # noqa: BLE001
        log.warning("freeze checkpoint snapshot failed exp=%s", exp.id, exc_info=True)
    try:
        prior = [e for e in exps if e.serial < exp.serial and e.state != "running"]
        prior.sort(key=lambda e: e.serial, reverse=True)
        frozen["recent_results"] = [
            {"serial": e.serial, "result": e.result, "state": e.state} for e in prior[:8]
        ]
    except Exception:  # noqa: BLE001
        log.warning("freeze recent experiments snapshot failed exp=%s", exp.id, exc_info=True)
    try:
        # 收口时刻已知的后续实验（父本或引用本实验的已完成实验）；之后新增的不改变旧报告
        downstream = [
            {"serial": e.serial, "state": e.state} for e in exps
            if e.serial != exp.serial and e.state != "running"
            and (e.parent == exp.serial or exp.serial in (e.refs_list or []))
        ]
        frozen["downstream"] = downstream
    except Exception:  # noqa: BLE001
        log.warning("freeze downstream snapshot failed exp=%s", exp.id, exc_info=True)
    try:
        exp.report_frozen = frozen
    except Exception:  # noqa: BLE001
        log.warning("persist report_frozen failed exp=%s", exp.id, exc_info=True)


def _benchmark_at_finish(exp: Experiment, exps: list[Experiment]) -> bool:
    """终态报告的「当前最佳方案」标签：以完成时刻为准。
    快照语义下它不随后续新实验刷新最佳而消失；
    无固化的旧实验保留旧口径（实时判定是否仍是最新最佳）。
    """
    if _frozen_report_data(exp) is not None:
        # 完成时刻该实验刷新最佳，当时它就是最新最佳。
        return True
    return _latest_best_serial(exps, exp) == exp.serial


def _frozen_report_data(exp: Experiment) -> dict | None:
    """读取收口时固化的报告数据；无固化（旧实验 / 收口异常）返回 None（调用方回退当前数据）。"""
    raw = getattr(exp, "report_frozen", None)
    return raw if isinstance(raw, dict) else None


def _frozen_checkpoint_info(exp: Experiment) -> dict | None:
    """用收口时刻固化的 checkpoint 清单渲染「产物与评估」行；无固化返回 None（调用方回退当前表）。"""
    frozen = _frozen_report_data(exp)
    if not isinstance(frozen, dict) or "checkpoints" not in frozen:
        return None
    records = frozen.get("checkpoints")
    if not isinstance(records, list):
        return None
    return insight.checkpoint_rows_out(records)


def _real_lesson_text(goal: Goal, exp: Experiment) -> str:
    """无真实 KnowledgeEntry 时，仅按本次实际 result / metrics / prev / note 生成陈述。"""
    if exp.metrics is not None and has_baseline(exp.metrics):
        if exp.result == "刷新最佳":
            return f"本次实验指标 {fmt_metrics(goal, exp.metrics)}，判定为刷新最佳。"
        prev_txt = fmt_metrics(goal, exp.prev) if exp.prev is not None else "未记录"
        return f"本次实验指标 {fmt_metrics(goal, exp.metrics)}，判定为「{exp.result or exp.state}」（当时最佳：{prev_txt}）。"
    if exp.note:
        return exp.note
    return "本次实验未产生有效指标，未记录更多结论。"


def _build_real_report(goal: Goal, exp: Experiment, exps: list[Experiment], db: Session | None = None) -> dict:
    """真实模式实验报告：内容全部来自远端真实执行信息，不生成模拟曲线 / 合成 domain 区块，不套用模板假设与经验。"""
    if db is None:
        from sqlalchemy.orm import object_session

        db = object_session(exp) or object_session(goal)
    current_project_name = goal.project.name if goal.project is not None else ""
    current_goal_name = goal.name
    goal = _snapshot_goal(goal, exp)
    project = goal.project
    project_name = project.name or current_project_name
    goal_name = goal.name or current_goal_name
    a = project.domain
    names = metric_names(goal)
    live = exp.state == "running"
    by_serial = {e.serial: e for e in exps}
    parent = by_serial.get(exp.parent)
    parent_vals = parent.metrics if parent and parent.metrics else list(project.base_metrics or [])
    parent_vals = pad_values(parent_vals, len(names))
    total = max(1, int(exp.length or 0))
    prog = min(100, round(100 * int(exp.t or 0) / total)) if live else 100
    # 真实实验按远端真实状态推导阶段（准备 / 训练中 / 评估中），不看 t/length 百分比
    stage = live_stage(exp) if live else None
    prior = [e for e in exps if e.serial < exp.serial and e.state != "running"]
    prior.sort(key=lambda e: e.serial, reverse=True)
    recent = prior[:8]
    # 非运行中且已固化时，最近 8 次完成结果取 report_frozen["recent_results"]（见下方），此处不再用实时值
    stag = 0
    for h in prior:
        if h.result == "刷新最佳":
            break
        stag += 1
    parent_label = f"EXP-{exp.parent}" if exp.parent else "项目基线"
    env = _real_env_for(exp)
    remote_dir = exp.remote_dir or exp.workspace or "—"
    env_name = env.name if env is not None else "（训练环境已删除）"
    env_label = (
        f"{env.name} · {env.username}@{env.host}:{int(env.port or 22)}" if env is not None else env_name
    )
    reference_dir = (getattr(env, "reference_dir", "") or "").strip() if env is not None else ""
    activate_cmd = (getattr(env, "activate_cmd", None) or "").strip() if env is not None else ""
    idea = _dispatch_idea(db, exp)
    prompt_ctx = _prompt_context(exp)
    # idea 已在上方查过：无记录时传 {} 表示“已查询”，避免 _direction_label 再查一遍 dispatch
    direction_label = _direction_label(goal, exp, db, idea=idea or {})
    warm_flag = bool(exp.warm)
    changes = experiment_trace.actual_changes(db, exp)

    # 快照语义：非运行中的实验优先使用收口时刻固化 / 本实验自身的固定字段；
    # 旧实验无固化（report_frozen 为空）时回退按当前数据重建，并要求在报告中标注重建。
    frozen = None if live else _frozen_report_data(exp)
    report_rebuilt = frozen is None

    base_vals = list(project.base_metrics or [])
    if parent and has_baseline(parent.metrics):
        source_text = f"直接继承的来源是 {parent_label}（{fmt_metrics(goal, parent.metrics)}）"
    elif exp.parent:
        source_text = (
            f"记录的父本为 {parent_label}，但该实验无有效指标；当前对照值为项目登记基线"
            f"（{fmt_metrics(goal, base_vals)}）"
        )
    else:
        source_text = f"未设置父本（parent=0），当前对照值为项目登记基线（{fmt_metrics(goal, base_vals)}）"
    if frozen is not None and isinstance(frozen.get("recent_results"), list):
        # 完成时刻固化的「最近 8 次完成结果」：后续新实验不改变旧报告
        recent_results = [
            {"serial": r.get("serial"), "result": r.get("result"), "state": r.get("state")}
            for r in frozen["recent_results"] if isinstance(r, dict)
        ]
        rebuilt_hint = "（按实验完成时刻的记录重建）"
    else:
        recent_results = [
            {"serial": e.serial, "result": e.result, "state": e.state} for e in recent
        ]
        rebuilt_hint = "（按当前数据重建）" if report_rebuilt else ""
    if not recent_results:
        stag_text = "此前尚无已完成的历史实验"
    elif stag == 0:
        stag_text = "最近一次已完成实验已刷新最佳"
    else:
        stag_text = f"在此前最近的 {stag} 次实验未再刷新最佳"
    dist_keys = ["刷新最佳", "持平", "未超越", "失败", "中断"]
    cnt = {}
    for h in recent_results:
        key = h["result"] or h["state"]
        cnt[key] = cnt.get(key, 0) + 1
    dist_parts = [f"{k} {cnt[k]}" for k in dist_keys if cnt.get(k)]
    dist_parts += [f"{k} {v}" for k, v in cnt.items() if k not in dist_keys and v]
    dist_text = "、".join(dist_parts) if dist_parts else "无已完成实验"
    recent_text = f"最近 {len(recent_results)} 次完成结果为：{dist_text}。{rebuilt_hint}" if recent_results else "最近没有已完成的历史实验。"
    env_text = (
        f"本次实验记录绑定的远端训练环境为 {env_label}"
        if env is not None
        else f"本次实验记录绑定的远端训练环境已不存在（env_id={exp.env_id}）"
    )
    goal_desc = desc(goal) or "未设置"
    gap = gap_text(goal, parent_vals) or "未设置目标阈值"
    bg = (
        f"本次实验由协调者对「{goal.name}」的当前进展复盘后发起，{env_text}，{source_text}。"
        f"相对项目目标（{goal_desc}），{gap}。{stag_text}，{recent_text}"
        f"本轮方向：「{direction_label}」。训练在远端工作目录中运行，平台通过 SSH 轮询退出码与日志并采集指标；"
        "具体改动见第四节（来自任务书与工作区工具记录）。"
    )
    refs = []
    for rid, is_parent in [(exp.parent, True)] + [(r, False) for r in (exp.refs_list or []) if r != exp.parent]:
        if not rid:
            refs.append({
                "serial": 0, "is_parent": True, "name": "项目基线", "status": "基线", "kind": None,
                "metrics_text": fmt_metrics(goal, project.base_metrics or []),
                "borrow": (
                    f"本次实验未设置父本（parent=0），以项目登记基线作为对照"
                    f"（{fmt_metrics(goal, project.base_metrics or [])}）。"
                ),
                "exp_id": None,
            })
            continue
        r = by_serial.get(rid)
        if not r:
            continue
        inherit_text = "Recipe + Checkpoint" if warm_flag else "Recipe"
        if is_parent:
            if r.metrics and has_baseline(r.metrics):
                borrow = (
                    f"本次实验以 EXP-{rid} 为父本（继承方式：{inherit_text}），"
                    f"其指标为 {fmt_metrics(goal, r.metrics)}，判定 {r.result or r.state}。"
                )
            else:
                borrow = (
                    f"本次实验以 EXP-{rid} 为父本（继承方式：{inherit_text}）；"
                    f"该实验无有效指标（{r.result or r.state}）。"
                )
        else:
            rel = "同方向最近完成实验" if r.kind == exp.kind else "其他方向最近刷新最佳实验"
            borrow = (
                f"完成后系统按知识库关联回溯到该实验（{rel}），实际结果："
                f"{fmt_metrics(goal, r.metrics) if r.metrics else '无有效指标'}，判定 {r.result or r.state}。"
            )
        refs.append({
            "serial": rid, "is_parent": is_parent, "name": f"EXP-{rid}",
            "status": r.result or r.state, "kind": _direction_label(goal, r, db),
            "metrics_text": fmt_metrics(goal, r.metrics) if r.metrics else "无有效指标",
            "borrow": borrow, "exp_id": r.id,
        })
    sl = exp.slot
    command = (exp.remote_command or "").strip() or "—（未记录）"
    seed = _seed_from_command(exp.remote_command)
    param_rows = [
        ["训练设备", str(exp.device or "—")],
        ["训练环境", env_label],
        ["远端工作目录", remote_dir],
        ["执行命令", exp.remote_command or "—（未记录）"],
        ["环境激活命令", activate_cmd or "—"],
    ]
    sections = []
    sections.append({"key": "background", "title": "一、实验背景与动机", "author": "coordinator", "blocks": [
        {"type": "p", "text": bg},
    ]})
    parent_refs = len([r for r in refs if r["is_parent"]])
    extra_refs = len([r for r in refs if not r["is_parent"]])
    ref_intro = (
        f"以下为本次实验记录的来源与系统关联回溯结果（父本 / 基线 {parent_refs} 项"
        + (f"、关联回溯 {extra_refs} 项" if extra_refs else "")
        + "），每项均可点击查看其原始实验报告："
    )
    sections.append({"key": "references", "title": "二、借鉴的已有成果", "author": "coordinator", "blocks": [
        {"type": "p", "text": ref_intro},
        {"type": "refs", "items": refs, "collapsible": len(refs) > 1},
    ]})

    target_parts = _target_criteria_text(goal)
    cond_texts = _report_condition_texts(goal)
    tests_src = exp.tests or goal.tests or []
    test_desc = "、".join(
        f"{test_parts(t)[0] or '未命名'}（{test_kind_label(test_kind(t))}）" for t in tests_src
    ) or "未登记"
    guide_txt = _snapshot_guide(exp) or "未提供"
    hyp_blocks = [
        {"type": "p", "text": f"实验目标：{goal.name}"},
        {"type": "p", "text": "指标目标：" + ("；".join(target_parts) if target_parts else "未设置指标目标阈值")},
        {"type": "p", "text": "目标条件：" + ("；".join(cond_texts) if cond_texts else "未设置")},
        {"type": "p", "text": f"测试集：{test_desc}"},
        {"type": "md", "title": "约束限制", "text": guide_txt},
    ]
    if idea:
        title = str(idea.get("title") or "").strip() or direction_label
        change = str(idea.get("change") or "").strip()
        hyp = str(idea.get("hypothesis") or "").strip()
        rationale = str(idea.get("rationale") or "").strip()
        risk = str(idea.get("risk") or "").strip()
        hyp_blocks.append({
            "type": "md",
            "title": "本轮假设（协调者派发记录）",
            "text": hyp or "未记录到协调者假设",
        })
        hyp_blocks.append({"type": "p", "text": f"本轮方向与改动：{title}；{change or '未记录改动描述'}"})
        if rationale:
            hyp_blocks.append({"type": "p", "text": f"理由：{rationale}"})
        hyp_blocks.append({"type": "p", "text": f"风险与回退：{risk or '未记录到协调者风险'}"})
    else:
        plan_txt = str(prompt_ctx.get("Agent 规划") or "").strip()
        strategy_txt = str(prompt_ctx.get("优化策略") or "").strip()
        dir_ctx = str(prompt_ctx.get("方向") or "").strip()
        if plan_txt:
            hyp_blocks.append({
                "type": "md",
                "title": "本轮假设/规划（任务书上下文「Agent 规划」原文）",
                "text": plan_txt,
            })
        else:
            hyp_blocks.append({"type": "p", "text": "本轮假设：未记录到协调者假设。"})
        if strategy_txt:
            hyp_blocks.append({"type": "p", "text": f"优化策略（任务书上下文原文）：{strategy_txt}"})
        if dir_ctx:
            hyp_blocks.append({"type": "p", "text": f"方向（任务书上下文原文）：{dir_ctx}"})
        if not plan_txt and not strategy_txt and not dir_ctx:
            hyp_blocks.append({
                "type": "p",
                "text": "风险与回退：未记录到协调者风险（无 dispatch 记录，任务书上下文也没有 Agent 规划 / 优化策略 / 方向字段）。",
            })
        else:
            hyp_blocks.append({
                "type": "p",
                "text": "风险与回退：未记录到协调者风险（dispatch 记录与任务书上下文均未提供 risk 字段）。",
            })
    crit = []
    if target_parts:
        crit.append("满足项目指标目标：" + "；".join(target_parts))
    if cond_texts:
        crit.append("同时满足目标条件：" + "；".join(cond_texts))
    if not crit:
        crit.append("项目未设置指标目标阈值与目标条件，未定义量化成功标准")
    hyp_blocks.append({"type": "p", "text": (
        "成功标准：" + "；".join(crit)
        + "。同一份实验结果必须同时满足以上全部要求，不能拼接不同实验的最好指标。"
    )})
    hyp_blocks.append({"type": "p", "text": f"对照来源（{parent_label}）指标：{fmt_metrics(goal, parent_vals)}。"})
    design_info = insight.design_and_credibility(
        exp=exp, names=names, repeats=repeat_total(goal), parent_label=parent_label,
        parent_vals_text=fmt_metrics(goal, parent_vals), warm_flag=warm_flag,
        direction_label=direction_label, seed=seed, live=live,
        executed_ok=True if live else exp.metrics is not None, changes=changes, goal_guide=goal.guide or "",
    )
    hyp_blocks.append({"type": "kv", "title": design_info["title"], "rows": design_info["rows"]})
    if design_info["items"]:
        hyp_blocks.append({"type": "list", "items": design_info["items"]})
    if changes.get("available") and changes.get("summary"):
        hyp_blocks.append({
            "type": "md",
            "title": "实际改动摘要（来自工具调用记录）",
            "text": str(changes["summary"]),
        })
    elif exp.workspace_note:
        hyp_blocks.append({
            "type": "md",
            "title": "实际改动摘要（执行者 Agent 记录）",
            "text": str(exp.workspace_note),
        })
    sections.append({"key": "hypothesis", "title": "三、实验目标与假设", "author": "coordinator", "blocks": hyp_blocks})

    if changes.get("available"):
        plan_blocks = _actual_plan_blocks(changes, where="远端独立", sl=sl)
    else:
        plan_blocks = []
    plan_blocks.append({"type": "kv", "title": "关键执行参数", "rows": param_rows})
    if exp.workspace:
        plan_blocks.append({"type": "p", "text": f"实验工作目录：{exp.workspace}（远端训练主机；参考训练工程目录仅作只读参考）"})
    from app.services.agent import latest_experiment_report
    response = latest_experiment_report(db, goal.id, exp.serial) if db is not None and not live else None
    summary = str((response or {}).get("implementation_summary") or "").strip()
    if summary:
        plan_blocks.insert(0, {"type": "p", "text": f"执行者 Agent 方案总结：{summary}"})
    elif live:
        plan_blocks.insert(0, {"type": "p", "text": "实验进行中，等待执行者回报方案总结。", "muted": True})
    sections.append({"key": "plan", "title": "四、实验方案与具体改动", "author": "executor", "blocks": plan_blocks})

    exit_text = str(exp.remote_exit) if exp.remote_exit is not None else ("—（运行中）" if live else "—")
    log_row = (
        f"{remote_dir}（远端工作目录；日志由平台经 SSH 轮询读取）" if remote_dir != "—" else "—（未记录）"
    )
    run_rows = [
        ["实验工作目录", remote_dir],
        ["训练环境", env_label],
        ["远端工作目录", remote_dir],
        ["参考训练工程（只读）", reference_dir or "未配置"],
        ["执行命令", command],
        ["退出码", exit_text],
        ["远端进程 PID", str(exp.remote_pid) if exp.remote_pid else "—"],
        ["远端状态", exp.remote_status or "—"],
        ["训练日志", log_row],
        ["指标采集", "平台经 SSH 在远端工作目录执行 orbit_metrics.py 采集指标输出（平台约定；目录中无该脚本时无输出）"],
        ["环境激活命令", activate_cmd or "—"],
        ["随机种子", seed or "—（未记录）"],
        ["最近轮询", _fmt_remote_time(exp.remote_check_at)],
    ]
    run_blocks = [{"type": "kv", "rows": run_rows, "collapsible": True, "collapse_note": "运行参数明细"}]
    test_rows = _actual_test_rows(tests_src)
    if test_rows:
        run_blocks.append({
            "type": "table", "title": "测试集（实际登记）",
            "headers": ["测试集", "类型", "路径", "说明"], "rows": test_rows, "collapsible": True,
        })
    else:
        run_blocks.append({"type": "p", "text": "测试集：未登记。"})
    dataset_rows = exp.dataset.get("rows", []) if isinstance(exp.dataset, dict) else []
    ds_table_rows = []
    for r in dataset_rows:
        if not isinstance(r, (list, tuple)) or len(r) < 4:
            continue
        src_idx = r[4] if len(r) > 4 else None
        src = (
            ["本地", "Agent 生成", "公网"][int(src_idx)]
            if isinstance(src_idx, int) and not isinstance(src_idx, bool) and 0 <= src_idx < 3
            else "—"
        )
        ds_table_rows.append([f"{r[0]} / {r[1]}", src, r[2], r[3], ratio(dataset_rows, r)])
    if ds_table_rows:
        run_blocks.append({
            "type": "table", "title": f"训练数据 · D{exp.dataset.get('ver', 1)} 快照",
            "headers": ["名称 / 类别", "来源", "目录", "权重", "采样占比"], "rows": ds_table_rows, "collapsible": True,
        })
    else:
        run_blocks.append({"type": "p", "text": "训练数据快照：未记录。"})
    run_blocks.append({"type": "code", "title": "复现命令", "text": command})
    run_blocks.append({
        "type": "p",
        "text": "以上为实验记录与远端 SSH 轮询得到的实际信息（工作目录、命令、退出码与日志）；未记录项标为「—（未记录）」，未做推断补全。",
        "muted": True,
    })
    sections.append({"key": "run", "title": "五、实验运行信息", "author": "executor", "blocks": run_blocks})

    main_name, curve_points, curve_unit = _real_curve_points(goal, exp)
    log_lines = _remote_log_lines(exp, 80)
    log_title = "远端训练日志（SSH 轮询，最近 80 行）"
    result_blocks = []
    if live:
        result_blocks.append({"type": "p", "text": f"实验正在远端执行：{stage} · {prog}%。训练日志与指标通过 SSH 轮询获取。"})
        if int(exp.t or 0) > 0:
            result_blocks.append({"type": "progress", "value": prog, "stage": stage, "note": progress_info(exp)["short_label"]})
        if len(curve_points) >= 2:
            result_blocks.append({"type": "curve", "metric": main_name, "points": curve_points, "x_unit": curve_unit, "target": (goal.target[0] if goal.target else None)})
        result_blocks.append({"type": "log", "title": log_title, "lines": log_lines, "collapsible": True})
    elif exp.metrics is None:
        tail_lines = [ln for ln in (exp.remote_log or "").splitlines() if ln.strip()][-10:]
        detail = exp.note or "远端训练失败，未产生有效指标。"
        if exp.remote_exit is not None:
            detail += f"\n退出码：{exp.remote_exit}"
        if tail_lines:
            detail += "\n--- 远端日志末尾 ---\n" + "\n".join(tail_lines)
        fail_stage = "训练结束" if exp.remote_exit is not None else "运行中 / 进程消失"
        result_blocks.append({"type": "failure", "title": "执行失败", "stage": fail_stage, "text": detail})
        result_blocks.append({"type": "p", "text": "本次实验未产生有效指标，无法与来源方案进行数值比较。"})
        result_blocks.append({"type": "log", "title": log_title, "lines": log_lines, "collapsible": True})
    else:
        if len(curve_points) >= 2:
            result_blocks.append({"type": "curve", "metric": main_name, "points": curve_points, "x_unit": curve_unit, "target": (goal.target[0] if goal.target else None)})
        rows = _metric_comparison_rows(goal, exp, parent_vals)
        result_blocks.append({"type": "metrics_table", "headers": ["指标", "来源方案值", "本次结果", "变化", "项目目标", "判定"], "rows": rows})
        cond_results = evaluate_conditions(goal.conditions or [], exp.test_metrics)
        if cond_results:
            cond_rows = [[r["text"], "—" if r["actual"] is None else fmt_value(goal, _metric_index(goal, r.get("metric")), r["actual"]), "达标" if r["satisfied"] else ("缺数据" if r["missing"] else "未达标")] for r in cond_results]
            result_blocks.append({"type": "table", "title": "目标条件判定", "headers": ["条件", "实测值", "判定"], "rows": cond_rows})
        result_blocks.append({"type": "p", "text": f"与当时历史最佳对照：实验完成前的最佳为 {fmt_metrics(goal, exp.prev or parent_vals)}，本次为 {fmt_metrics(goal, exp.metrics)}，判定为「{exp.result}」。" + ("本次结果保留在实验历史记录中，但不替换当前最佳方案。" if exp.result != "刷新最佳" else "")})
        obs_text, _ = _comparison_observation(goal, exp, parent_vals)
        result_blocks.append({"type": "p", "text": "观察与讨论：" + obs_text + "以上为远端真实训练结果。"})
        result_blocks.append({"type": "log", "title": log_title, "lines": log_lines, "collapsible": True})
    # 快照语义：非运行中实验优先用收口时刻固化的 checkpoint 清单；无固化时按当前 checkpoint 表重建并标注
    checkpoint = None if live else _frozen_checkpoint_info(exp)
    if checkpoint is None:
        checkpoint = insight.checkpoint_info(db, exp)
        if not live and report_rebuilt:
            checkpoint["rows"] = list(checkpoint["rows"]) + [
                ["重建说明", "本实验完成时未固化 checkpoint 快照，以下按当前数据重建（可能受后续清理或保护状态变化影响）"],
            ]
    artifact_rows = [
        ["评估测试集", test_desc],
        ["结果指标", fmt_metrics(goal, exp.metrics) if exp.metrics else ("实验运行中" if live else "未产生有效指标")],
        *checkpoint["rows"],
    ]
    result_blocks.append({"type": "kv", "title": "产物与评估", "rows": artifact_rows})
    if not live and (exp.metrics is None or exp.result in ("失败", "中断") or exp.state == "中断"):
        fail_info = insight.classify_failure(exp)
        result_blocks.append({"type": "kv", "title": fail_info["title"], "rows": fail_info["rows"]})
    sections.append({"key": "result", "title": "六、执行过程与实际效果", "author": "executor", "blocks": result_blocks})
    if live:
        verdict = "实验尚在执行中。协调者将在收到执行者 Agent 的完整回报后复核指标、更新最佳方案并沉淀经验。"
        live_decision = insight.decision_and_next(exp=exp, live=True, result="", downstream=[], agent_next_step="")
        summary_blocks = [
            {"type": "p", "text": "复核判定：" + verdict},
            {"type": "p", "text": f"实验结束后，协调者将自动复核指标、生成知识库条目（K-{goal.id:02d}-{exp.serial}，待生成）与后续动作建议。", "muted": True},
            {"type": "kv", "title": "决策与下一步", "rows": [
                ["是否采纳 / 更新最佳", live_decision["adopt"]],
                ["下一步行动", "；".join(live_decision["next_actions"])],
                ["需复验事项", "；".join(live_decision["verify"])],
            ]},
        ]
        conclusion_credibility = "进行中（实验未结束）"
        conclusion_next = live_decision["next_actions"][0]
        conclusion_adopt = live_decision["adopt"]
        conclusion_next_actions = live_decision["next_actions"]
    else:
        if exp.result == "刷新最佳" and not has_baseline(exp.prev):
            verdict = f"本次指标（{fmt_metrics(goal, exp.metrics)}）是项目首个有效实验结果；此前无实测基线，已直接作为当前最佳（EXP-{exp.serial}）。"
        elif exp.result == "刷新最佳":
            if goal_task_type(goal) == "wake_word":
                rule = "按唤醒任务排序规则（先误唤醒约束差距、再唤醒率目标差距）"
            else:
                rule = "按项目目标的归一化缺口（含目标条件差距）"
            verdict = f"本次指标（{fmt_metrics(goal, exp.metrics)}）优于来源方案，{rule}判定为刷新历史最佳；已更新当前最佳为 EXP-{exp.serial}。"
        elif exp.result == "持平":
            verdict = "本次指标与当时最佳持平，未产生新增收益，未更新当前最佳。"
        elif exp.result == "失败":
            verdict = "本次实验执行失败，未产生可用模型与指标；未更新当前最佳。"
        elif exp.result == "中断":
            verdict = "实验被用户终止，结果不完整，未计入最佳。"
        else:
            verdict = f"本次结果（{fmt_metrics(goal, exp.metrics)}）未超过当时最佳方案（{fmt_metrics(goal, exp.prev or parent_vals)}），未更新最佳。"
        derived_kind = "正向经验" if exp.result == "刷新最佳" else ("工程 / 资源经验" if exp.result in ("失败", "中断") else "负向 / 边界经验")
        # 快照语义：优先用收口时刻固化的知识库条目快照；无固化（旧实验）时按当前数据重建并标注。
        frozen_has_kb = isinstance(frozen, dict) and "knowledge" in frozen
        frozen_kb = frozen.get("knowledge") if isinstance(frozen, dict) else None
        know = None
        if isinstance(frozen_kb, dict):
            kb_code = frozen_kb.get("code") or f"K-{goal.id:02d}-{exp.serial}"
            kb_kind = frozen_kb.get("kind") or derived_kind
            kb_content = str(frozen_kb.get("content") or "")
            kb_polluted = insight.is_polluted_lesson(kb_content)
            entry = {"code": kb_code, "kind": kb_kind, "credibility": frozen_kb.get("credibility") or "—（未记录）", "content": kb_content}
            lesson_type = kb_kind
            lesson_txt = (str(exp.note or "").strip() or _real_lesson_text(goal, exp)) if kb_polluted else kb_content
            k_code = kb_code
            credibility = frozen_kb.get("credibility") or "—（未记录）"
            written_at = frozen_kb.get("written_at") or "—（未记录）"
            know_polluted = kb_polluted
        elif frozen_has_kb and frozen_kb is None:
            # 已固化且明确无知识库条目：不回退当前数据，按当时未记录处理
            entry = None
            know = {"content": "", "credibility": "—（未记录：无知识库条目）", "written_at": "—（未记录）", "polluted_text": ""}
            know_polluted = False
            lesson_type = derived_kind
            lesson_txt = _real_lesson_text(goal, exp)
            k_code = f"K-{goal.id:02d}-{exp.serial}"
            credibility = "—（未记录：无知识库条目）"
            written_at = "—（未记录）"
        else:
            entry = _knowledge_entry(db, exp)
            know = insight.knowledge_info(db, exp, goal)
            know_polluted = bool(know.get("polluted_text"))
            if entry is not None:
                lesson_type = entry.kind or derived_kind
                lesson_txt = (str(exp.note or "").strip() or _real_lesson_text(goal, exp)) if know_polluted else (know.get("content") or entry.content or "")
                k_code = entry.code or f"K-{goal.id:02d}-{exp.serial}"
                credibility = entry.credibility or "—（未记录）"
                written_at = _fmt_remote_time(entry.created_at) if entry.created_at else "—（未记录）"
            else:
                lesson_type = derived_kind
                lesson_txt = _real_lesson_text(goal, exp)
                k_code = f"K-{goal.id:02d}-{exp.serial}"
                credibility = know.get("credibility") or "—（未记录：无知识库条目）"
                written_at = know.get("written_at") or "—（未记录）"
            if report_rebuilt:
                written_at = written_at + "（按当前数据重建）"
        # 快照语义：收口时固化的后续实验引用列表优先；无固化（旧实验）按当前 refs/parent 重建
        if frozen is not None and isinstance(frozen.get("downstream"), list):
            down = [e for e in exps if e.serial in {d.get("serial") for d in frozen["downstream"] if isinstance(d, dict)}]
        else:
            down = [e for e in exps if e.serial != exp.serial and (e.parent == exp.serial or exp.serial in (exp.refs_list or []))]
        down.sort(key=lambda e: e.serial)
        agent_next = str((response or {}).get("next_step") or "").strip()
        decision = insight.decision_and_next(
            exp=exp, live=False, result=exp.result or exp.state or "", downstream=down, agent_next_step=agent_next,
        )
        if exp.result == "刷新最佳":
            action = (
                f"本次实验判定为刷新最佳，已更新 goal.top 为 EXP-{exp.serial}"
                f"（当时 goal.best 为本次指标 {fmt_metrics(goal, exp.metrics)}）；后续派发待协调者进行。"
            )
        else:
            action = f"本次实验判定为「{exp.result or exp.state}」，未更新当时 goal.top；后续动作待协调者派发。"
        if entry is not None:
            evidence_text = (
                f"知识库条目 {k_code}（{lesson_type}）"
                if not know_polluted else
                f"知识库条目 {k_code}（{lesson_type}）；原内容为执行者 Agent 回报失败信息，本报告不将其作为实验经验，已按实验结果摘要重述"
            )
        else:
            evidence_text = (
                "未记录知识库条目；本次为单次实验"
                + ("，有来源方案对照" if has_baseline(exp.prev) else "，此前无实测基线")
            )
        kb_line = (
            f"知识库条目：{k_code} · {lesson_type} · 来源 EXP-{exp.serial}"
            if entry is not None
            else f"知识库条目：未记录到 KnowledgeEntry（约定编号 {k_code}）· 来源 EXP-{exp.serial}"
        )
        summary_blocks = [
            {"type": "p", "text": "复核判定：" + verdict},
            {"type": "p", "text": kb_line},
            {"type": "p", "text": lesson_txt or "—（未记录）"},
            {"type": "kv", "rows": [
                ["证据类型", lesson_type],
                ["可信度", credibility],
                ["反例 / 支撑", evidence_text],
                ["写入时间", written_at],
                ["约束限制", goal.guide or "无"],
            ]},
        ]
        if know_polluted:
            summary_blocks.append({
                "type": "p",
                "text": "说明：该实验的历史知识库条目原内容为「执行者 Agent 回报失败」调用错误；本报告不把它当作实验经验，已按实验结果摘要重述。错误信息仅保留在实验日志 / Agent 运行记录中。",
                "muted": True,
            })
        summary_blocks.append({"type": "kv", "title": "决策与下一步", "rows": [
            ["是否采纳 / 更新最佳", decision["adopt"]],
            ["下一步行动", "；".join(decision["next_actions"])],
            ["需复验事项", "；".join(decision["verify"])],
            ["后续实验", "；".join(decision["items"])],
        ]})
        summary_blocks.append({"type": "p", "text": "协调者后续动作：" + action})
        summary_blocks.append({"type": "downstream", "items": [
            {"exp_id": e.id, "serial": e.serial, "kind": direction_name(goal, e, db), "live": e.state == "running"}
            for e in down[:8]
        ], "total": len(down)})
        conclusion_credibility = insight._credibility_label(repeat_total(goal), exp.result or "", exp.metrics is not None)
        if know_polluted:
            conclusion_credibility += "；历史知识库条目原为 Agent 回报错误，已按结果摘要重述"
        if entry is not None and not know_polluted and credibility and credibility != "—（未记录）":
            conclusion_credibility = credibility
        conclusion_next = agent_next or "；".join(decision["next_actions"])
        conclusion_adopt = decision["adopt"]
        conclusion_next_actions = decision["next_actions"]
    sections.append({"key": "summary", "title": "七、复核结论与经验沉淀", "author": "verifier" if not live else None, "blocks": summary_blocks})
    result_label = exp.result or exp.state or ""
    metrics_text = fmt_metrics(goal, exp.metrics) if exp.metrics else ("实验运行中，尚无最终指标" if live else "未产生有效指标")
    if live:
        best_text = "—（运行中）"
    elif exp.result == "刷新最佳":
        best_text = f"已更新当前最佳为 EXP-{exp.serial}"
    else:
        best_text = "未更新当前最佳"
    metrics_improved = None
    if not live and exp.metrics:
        try:
            _, metrics_improved = _comparison_observation(goal, exp, parent_vals)
        except Exception:  # noqa: BLE001
            metrics_improved = None
    conclusion = insight.quick_summary(
        live=live, result=result_label, direction_label=direction_label,
        metrics_text=metrics_text, best_text=best_text, credibility=conclusion_credibility,
        next_step=conclusion_next, metrics_improved=metrics_improved,
    )
    conclusion["adopt"] = conclusion_adopt
    conclusion["next_actions"] = conclusion_next_actions
    kws_verdict = _kws_constraint_verdict(goal, exp)
    if kws_verdict is not None:
        conclusion["constraint_first"] = kws_verdict
    duration = _fmt_remote_duration(exp.remote_started_at, utcnow() if live else (exp.remote_finished_at or exp.finished_at))
    return {
        "mode": "real",
        "experiment": {
            "id": exp.id, "serial": exp.serial, "state": exp.state, "result": exp.result,
            "kind": exp.kind, "kind_name": direction_label, "slot": exp.slot, "device": exp.device,
            "slot_indices": experiment_slot_indices(exp), "devices": experiment_devices(exp),
            "parent": exp.parent, "parent_id": parent.id if parent else None,
            "warm": warm_flag, "progress": prog, "stage": stage,
            "t": exp.t, "length": exp.length, "metrics": exp.metrics, "prev": exp.prev,
            "test_metrics": exp.test_metrics,
            "note": exp.note, "prompt_snapshot": exp.prompt_snapshot,
            "workspace": exp.workspace, "workspace_note": exp.workspace_note,
            "launch_state": exp.launch_state,
            "mode": "real", "remote_status": exp.remote_status, "remote_exit": exp.remote_exit,
            "remote_dir": exp.remote_dir, "remote_command": exp.remote_command,
            "remote_started_at": local_str(exp.remote_started_at),
            "remote_finished_at": local_str(exp.remote_finished_at),
        },
        "goal_id": goal.id, "project_id": project.id, "project_name": project_name, "goal_name": goal_name,
        "domain": a, "metric_names": names, "target": goal.target, "guide": goal.guide,
        "task_type": goal_task_type(goal), "metric_defs": _report_metric_defs(goal),
        "conditions": goal.conditions or [],
        "condition_results": evaluate_conditions(goal.conditions or [], exp.test_metrics),
        "test_metrics": exp.test_metrics,
        "tests": goal.tests or [],
        "derived_test_metrics": derived_test_metrics(goal_task_type(goal), exp.test_metrics, goal.tests or []),
        "header": {
            "id": exp.id, "serial": exp.serial, "title": f"EXP-{exp.serial} · {direction_label} · 实验报告",
            "status": exp.result or exp.state, "unstarted": is_unstarted(exp), "live": live, "benchmark": "当前最佳方案" if exp.result == "刷新最佳" and (_latest_best_serial(exps, exp) == exp.serial if live else _benchmark_at_finish(exp, exps)) else None,
            "time": _fmt_remote_time(exp.remote_started_at), "duration": duration, "parent_label": parent_label,
            "agent_slot": sl, "metrics": exp.metrics, "prev": parent_vals,
            "task_type": goal_task_type(goal), "metric_defs": _report_metric_defs(goal),
            "conditions": goal.conditions or [], "condition_results": evaluate_conditions(goal.conditions or [], exp.test_metrics),
            "test_metrics": exp.test_metrics,
        },
        "sections": sections,
        "conclusion": conclusion,
    }


def report_experiments(db: Session, goal_id: int) -> list[Experiment]:
    """报告用实验列表：只加载渲染需要的字段，避免把 prompt_snapshot / remote_log 等大字段整表读出。"""
    cols = (
        Experiment.goal_id,
        Experiment.serial,
        Experiment.kind,
        Experiment.state,
        Experiment.result,
        Experiment.metrics,
        Experiment.parent,
        Experiment.refs_list,
        Experiment.env_id,
    )
    return db.scalars(
        select(Experiment)
        .where(Experiment.goal_id == goal_id)
        .options(load_only(*cols))
        .order_by(Experiment.serial)
    ).all()


def derived_test_metrics(task_type: str, test_metrics, tests) -> dict[str, dict]:
    """由按测试集指标 + 测试集元信息派生的可读指标（不改写原始 test_metrics）。

    - 语音唤醒：误唤醒测试集计算「误唤醒/小时」；唤醒测试集按正样本数计算唤醒率 95% Wilson 区间；
    - 语音识别：按测试集 meta 的 word_count / char_count 计算加权整体 WER / CER。
    返回 {测试集名: {派生键: 值}}，无可用数据时返回 {}。
    """
    tm = test_metrics if isinstance(test_metrics, dict) else {}
    out: dict[str, dict] = {}
    if not tm:
        return out
    tests = tests if isinstance(tests, list) else []
    if task_type == "wake_word":
        for item in tests:
            name = str(item[0] if isinstance(item, (list, tuple)) and item else (item.get("name") if isinstance(item, dict) else "")).strip()
            entry = tm.get(name) if isinstance(tm, dict) else None
            if not isinstance(entry, dict):
                continue
            meta = test_meta_from_item(item)
            derived: dict = {}
            kind = test_kind(item)
            if kind == "false_wake":
                fa = false_wake_per_hour(entry.get("false_wake_count"), meta.get("duration_hours"))
                if fa is not None:
                    derived["false_wake_per_hour"] = fa
            if kind == "wake":
                interval = wake_rate_interval(entry.get("wake_rate"), meta.get("positive_count"))
                if interval is not None:
                    derived["wake_rate_ci"] = [interval[0], interval[1]]
            if derived:
                out[name] = derived
    return out


def _kws_constraint_verdict(goal: Goal, exp: Experiment) -> dict | None:
    """语音唤醒：误唤醒约束优先判定（报告顶部展示，避免主指标 Δ 看起来变好但被约束否决）。"""
    if goal_task_type(goal) != "wake_word":
        return None
    conds = evaluate_conditions(goal.conditions or [], exp.test_metrics)
    fw_conds = [c for c in conds if c.get("metric") == "false_wake_count"]
    targets = list(goal.target or [])
    metrics = list(exp.metrics or [])
    parts: list[str] = []
    ok = True
    for c in fw_conds:
        if c.get("missing") or c.get("actual") is None:
            parts.append(f"{condition_text(c)}（缺数据）")
            ok = False
        else:
            actual = fmt_number(float(c["actual"]), 0)
            parts.append(f"{condition_text(c)}（实测 {actual} 次）")
            if not c.get("satisfied"):
                ok = False
    if len(targets) > 1 and targets[1] is not None and len(metrics) > 1 and _is_num(metrics[1]):
        target = float(targets[1])
        actual = float(metrics[1])
        parts.append(f"整体误唤醒次数目标 ≤ {fmt_number(target, 0)}（实测 {fmt_number(actual, 0)}）")
        if actual > target:
            ok = False
    if not parts:
        return None
    verdict = "误唤醒约束达标" if ok else "因误唤醒约束未达标，本次结果不采纳（唤醒率提升不抵消误唤醒超标）"
    return {"ok": bool(ok), "summary": "；".join(parts), "verdict": verdict}


def build_report(goal: Goal, exp: Experiment, exps: list[Experiment], db: Session | None = None) -> dict:
    if db is None:
        from sqlalchemy.orm import object_session

        db = object_session(exp) or object_session(goal)
    if exp.env_id:
        return _build_real_report(goal, exp, exps, db=db)
    current_project_name = goal.project.name if goal.project is not None else ""
    current_goal_name = goal.name
    goal = _snapshot_goal(goal, exp)
    project = goal.project
    project_name = project.name or current_project_name
    goal_name = goal.name or current_goal_name
    a = project.domain
    names = metric_names(goal)
    d = DIRS[a][exp.kind]
    live = exp.state == "running"
    by_serial = {e.serial: e for e in exps}
    parent = by_serial.get(exp.parent)
    parent_vals = parent.metrics if parent and parent.metrics else list(project.base_metrics or [])
    parent_vals = pad_values(parent_vals, len(names))
    prog = min(100, round(100 * exp.t / exp.length)) if live else 100
    stage = experiment_stage(exp)
    prior = [e for e in exps if e.serial < exp.serial and e.state != "running"]
    prior.sort(key=lambda e: e.serial, reverse=True)
    # 快照语义：非运行中且已固化时，最近 8 次完成结果取收口时刻的 report_frozen["recent_results"]
    frozen = None if live else _frozen_report_data(exp)
    report_rebuilt = frozen is None
    if frozen is not None and isinstance(frozen.get("recent_results"), list):
        recent_results = [
            {"serial": r.get("serial"), "result": r.get("result"), "state": r.get("state")}
            for r in frozen["recent_results"] if isinstance(r, dict)
        ]
    else:
        recent_results = [
            {"serial": e.serial, "result": e.result, "state": e.state} for e in prior[:8]
        ]
    cnt: dict[str, int] = {}
    for h in recent_results:
        key = h["result"] or h["state"]
        cnt[key] = cnt.get(key, 0) + 1
    stag = 0
    for h in prior:
        if h.result == "刷新最佳":
            break
        stag += 1
    parent_label = f"EXP-{exp.parent}" if exp.parent else "项目基线"
    bg = (
        f"本次实验由协调者对「{goal.name}」的当前进展复盘后发起，直接继承的来源是 {parent_label}（{fmt_metrics(goal, parent_vals)}）。"
        f"相对项目目标（{desc(goal)}），{gap_text(goal, parent_vals)}。在此前最近的 {stag or '若干'} 次实验未再刷新最佳，"
        f"最近 {len(recent_results)} 次完成结果为：刷新最佳 {cnt.get('刷新最佳', 0)}、未超越 {cnt.get('未超越', 0)}、"
        f"失败 {cnt.get('失败', 0) + cnt.get('中断', 0)}。因此本轮选择「{IDEAS[a][exp.kind]}」方向做一次受控实验，"
        "仅改动与该方向直接相关的配置，其余变量保持不变。"
    )
    refs = []
    for rid, is_parent in [(exp.parent, True)] + [(r, False) for r in (exp.refs_list or []) if r != exp.parent]:
        if not rid:
            refs.append({
                "serial": 0, "is_parent": True, "name": "项目基线", "status": "基线", "kind": None,
                "metrics_text": fmt_metrics(goal, project.base_metrics or []),
                "borrow": "本次实验以项目初始代码、数据划分与训练配置作为对照基线，指标变化均相对基线计算。",
                "exp_id": None,
            })
            continue
        r = by_serial.get(rid)
        if not r:
            continue
        if is_parent:
            borrow = (
                f"以 EXP-{rid} 的代码版本与训练配置为直接起点（{fmt_metrics(goal, r.metrics)}），"
                f"本次仅在其基础上叠加「{IDEAS[a][exp.kind]}」方向的改动，其余配置保持不变。"
            ) if r.metrics else f"以 EXP-{rid} 的执行记录为来源；该实验无有效指标，本次重新验证该方向。"
        else:
            borrow = (
                f"该实验在「{IDEAS[a][r.kind]}」方向的结论（{fmt_metrics(goal, r.metrics) if r.metrics else '执行失败'}，"
                f"{r.result or r.state}）被本次任务书引用，用于确定参数区间并规避重复踩坑。"
            )
        refs.append({
            "serial": rid, "is_parent": is_parent, "name": f"EXP-{rid}",
            "status": r.result or r.state, "kind": IDEAS[a][r.kind],
            "metrics_text": fmt_metrics(goal, r.metrics) if r.metrics else "无有效指标",
            "borrow": borrow, "exp_id": r.id,
        })
    params = param_obj(goal, exp)
    run = run_rows(goal, exp, params)
    cmd = (
        f"cd {exp.workspace or run['root']}\npython {'train_enhance.py' if a == 1 else 'train.py'} --config config.yaml "
        f"--seed {42 + exp.serial % 500} --device {'gpu' if exp.device.startswith('GPU') else 'cpu'} --threads 8"
    )
    events = []
    for i in range(exp.length):
        p = i / max(1, exp.length - 1)
        base0 = parent_vals[0] if parent_vals and _is_num(parent_vals[0]) else None
        if base0 is None:
            base0 = exp.metrics[0] if exp.metrics and _is_num(exp.metrics[0]) else 0.0
        start = base0 * (0.86 if a == 1 else 0.82)
        end = (exp.metrics[0] if exp.metrics else base0 * (0.995 if a == 1 else 1.018))
        noise = math.sin((exp.serial * 13 + i * 7)) * 0.004 * (1 - p * 0.65)
        val = start + (end - start) * (1 - (1 - p) ** 2.2) + noise
        events.append({"epoch": i + 1, "val": round(val, 4), "train": round(val + 0.012 * (1 - p), 4)})
    sl = exp.slot
    if a == 1:
        first_log = f"[{clock_t(exp.serial)}] [Agent-{sl}] 载入 ds-speech-v2（16 kHz 单声道）：12,000 训练 / 1,500 验证"
    elif a == 2:
        first_log = f"[{clock_t(exp.serial)}] [Agent-{sl}] 载入项目数据快照 D{exp.dataset.get('ver', 1)}：按项目数据登记"
    else:
        first_log = f"[{clock_t(exp.serial)}] [Agent-{sl}] 载入 ds-geo-v3（64×64 RGB）：9,600 训练 / 1,200 验证"
    logs = [
        first_log,
        f"[{clock_t(exp.serial, 5)}] [Agent-{sl}] 启动训练：epochs={params['epochs']}, batch={params['批大小']}, lr={params.get('学习率', '—')}, seed={42 + exp.serial % 500}",
    ]
    if live:
        logs.append(f"[{clock_t(exp.serial, 9)}] [Agent-{sl}] epoch {max(1, round(params['epochs'] * exp.t / exp.length))}/{params['epochs']} · 阶段：{stage} · 进度 {prog}%")
        logs.append("[等待] 训练完成后由执行者 Agent 回报指标，协调者复核并写入知识库。")
    elif exp.metrics is None:
        logs.append(f"[{clock_t(exp.serial, 9)}] [Agent-{sl}] 异常退出（退出码 1），未能保存 best.pt。")
        logs.append("[失败] 失败现场归档，等待协调者派发替代实验。")
    else:
        near = exp.metrics[0] - (0.012 if a == 1 else (0.004 if a == 2 else 0.35))
        tl = f"{0.38 + (exp.serial % 7) * 0.014:.3f}" if a == 1 else f"{0.52 + (exp.serial % 5) * 0.021:.3f}"
        logs.append(f"[{clock_t(exp.serial, 9)}] [Agent-{sl}] epoch {max(1, exp.length - 2):02d}/{params['epochs']} train_loss={tl} val_{names[0].split(' ')[0]}={fmt_value(goal, 0, max(0, near))}")
        logs.append(f"[{clock_t(exp.serial, 11)}] [完成] best.pt 已保存 · 验证主指标 {fmt_value(goal, 0, exp.metrics[0])} · 判定 {exp.result}")
    sections = []
    sections.append({"key": "background", "title": "一、实验背景与动机", "author": "coordinator", "blocks": [
        {"type": "p", "text": bg},
    ]})
    extra_refs = len([r for r in refs if not r["is_parent"]])
    sections.append({"key": "references", "title": "二、借鉴的已有成果", "author": "coordinator", "blocks": [
        {"type": "p", "text": f"本次任务书列出 1 项直接继承来源{'与 ' + str(extra_refs) + ' 项旁证经验' if extra_refs else ''}，以下每项均可点击查看其原始实验报告："},
        {"type": "refs", "items": refs},
    ]})
    sections.append({"key": "hypothesis", "title": "三、实验目标与假设", "author": "coordinator", "blocks": [
        {"type": "p", "text": "核心假设（模拟模板）：" + d["hyp"]},
        {"type": "p", "text": f"成功标准（模拟模板）：同一模型版本在固定验证集上主指标优于来源方案（{names[0]} > {_ref_primary_text(goal, parent_vals)}），且其余项目目标不劣化；多指标必须由同一份实验结果同时满足，不能拼接不同实验的最好指标。"},
        {"type": "p", "text": "风险预判（模拟模板）：" + d["risk"]},
        {"type": "p", "text": "研究边界（模拟模板）：禁止修改测试集与指标计算脚本；禁止跨项目读取数据；只允许修改列出的文件及本方向配置；结果必须落盘到独立分支与独立工作目录，可追溯、可复现。"},
    ] + ([{"type": "p", "text": "目标要求：" + desc(goal)}] if (goal.conditions or getattr(goal, "condition_texts", None)) else [])})
    sim_param_kv = {"type": "kv", "title": "关键超参数", "rows": [[k, str(v)] for k, v in params.items()]}
    changes = experiment_trace.actual_changes(db, exp)
    hyp_sim = next((sec for sec in sections if sec.get("key") == "hypothesis"), None)
    if hyp_sim is not None:
        sim_design = insight.design_and_credibility(
            exp=exp, names=names, repeats=repeat_total(goal), parent_label=parent_label,
            parent_vals_text=fmt_metrics(goal, parent_vals), warm_flag=warm(goal, exp, by_serial),
            direction_label=IDEAS[a][exp.kind], seed=str(42 + exp.serial % 500), live=live,
            executed_ok=True if live else exp.metrics is not None, changes=changes, goal_guide=goal.guide or "",
        )
        hyp_sim["blocks"].append({"type": "kv", "title": sim_design["title"], "rows": sim_design["rows"]})
        if sim_design["items"]:
            hyp_sim["blocks"].append({"type": "list", "items": sim_design["items"]})
    if changes.get("available"):
        plan_blocks = _actual_plan_blocks(changes, where="本地", sl=sl)
    elif exp.workspace_note:
        plan_blocks = []
    else:
        plan_blocks = [
            {
                "type": "p",
                "text": (
                    "（模拟实验：未启用执行者 Agent，以下为按研究方向生成的模拟方案模板，并非真实工具改动）"
                    f"执行者 Agent-{sl} 收到任务书后，在独立工作目录创建分支并完成以下改动："
                ),
            },
            {"type": "list", "items": d["changes"]},
            {"type": "diff", "lines": d["diff"]},
        ]
    plan_blocks.append(sim_param_kv)
    if exp.workspace:
        plan_blocks.append({"type": "p", "text": f"实验工作目录：{exp.workspace}（平台创建；训练工程目录仅作只读参考）"})
    sections.append({"key": "plan", "title": "四、实验方案与具体改动", "author": "executor", "blocks": plan_blocks})
    sections.append({"key": "run", "title": "五、实验运行信息", "author": "executor", "blocks": [
        {"type": "kv", "rows": run["rows"], "collapsible": True, "collapse_note": "运行参数明细"},
        {"type": "table", "title": "数据划分与本次配比", "headers": ["用途", "规模", "占比", "说明"], "rows": data_table(goal), "collapsible": True},
        {"type": "p", "text": "数据配方：" + data_recipe(goal, exp), "muted": True},
        {"type": "table", "title": f"训练数据 · D{exp.dataset.get('ver', 1)} 快照", "headers": ["名称 / 类别", "来源", "目录", "权重", "采样占比"], "rows": [[f"{r[0]} / {r[1]}", ["本地", "Agent 生成", "公网"][int(r[4])], r[2], r[3], ratio(exp.dataset.get("rows", []), r)] for r in exp.dataset.get("rows", [])]},
        {"type": "code", "title": "复现命令", "text": cmd},
        {"type": "p", "text": "以上路径、版本号、体积与环境为后端确定性模拟信息。", "muted": True},
    ]})
    result_blocks = []
    if live:
        result_blocks.append({"type": "p", "text": f"实验正在执行：{stage} · {prog}%。执行 Agent 正在按任务书训练并在完成后提交回报；下面是基于当前进度的模拟曲线。"})
        result_blocks.append({"type": "progress", "value": prog, "stage": stage, "note": progress_info(exp)["short_label"]})
        result_blocks.append({"type": "curve", "metric": names[0], "points": events[: max(2, round(len(events) * exp.t / exp.length))], "target": (goal.target[0] if goal.target else None)})
        result_blocks.append({"type": "p", "text": "实际指标将在执行者 Agent 提交结果、协调者复核后写入本报告，当前不提供未完成数据。"})
    elif exp.metrics is None:
        err = ERRORS[exp.serial % 4]
        result_blocks.append({"type": "failure", "title": "执行失败", "stage": "训练中" if exp.serial % 3 == 0 else "数据加载 / 初始化", "text": err + f"\n[Agent-{sl}] 实验进程退出，退出码 1；失败现场与日志已归档。"})
        result_blocks.append({"type": "p", "text": "本次实验未产生有效指标，无法与来源方案进行数值比较。"})
    else:
        result_blocks.append({"type": "curve", "metric": names[0], "points": events, "target": (goal.target[0] if goal.target else None)})
        rows = _metric_comparison_rows(goal, exp, parent_vals)
        result_blocks.append({"type": "metrics_table", "headers": ["指标", "来源方案值", "本次结果", "变化", "项目目标", "判定"], "rows": rows})
        cond_results = evaluate_conditions(goal.conditions or [], exp.test_metrics)
        if cond_results:
            cond_rows = [[r["text"], "—" if r["actual"] is None else fmt_value(goal, _metric_index(goal, r.get("metric")), r["actual"]), "达标" if r["satisfied"] else ("缺数据" if r["missing"] else "未达标")] for r in cond_results]
            result_blocks.append({"type": "table", "title": "目标条件判定", "headers": ["条件", "实测值", "判定"], "rows": cond_rows})
        result_blocks.append({"type": "p", "text": f"与当时历史最佳对照：实验完成前的最佳为 {fmt_metrics(goal, exp.prev or parent_vals)}，本次为 {fmt_metrics(goal, exp.metrics)}，判定为「{exp.result}」。" + ("本次结果保留在历史记录与知识库中，但不替换当前最佳方案。" if exp.result != "刷新最佳" else "")})
        obs_text, main_improved = _comparison_observation(goal, exp, parent_vals)
        if main_improved is None:
            direction_text = "项目此前无基线，本次为首个有效实验结果"
        else:
            direction_text = "与假设预期方向一致" if main_improved else "未达到假设预期方向"
        obs = (
            obs_text.rstrip("。") + "，" + direction_text + "。"
            + ("训练曲线后段趋于平稳，验证指标未出现发散，说明该改动在当前数据版本上有效，但仍需在后续实验中独立复验。" if exp.result == "刷新最佳" else f"该结果提示当前配置下单独调整「{IDEAS[a][exp.kind]}」的收益有限，后续应控制改动强度或与其他已验证方向组合验证。")
        )
        result_blocks.append({"type": "p", "text": "观察与讨论：" + obs})
        result_blocks.append({"type": "log", "title": "训练日志摘录（模拟）", "lines": logs, "collapsible": True})
        result_blocks.append({"type": "domain", "domain": a, "has_metrics": True})
    if live:
        result_blocks.append({"type": "log", "title": "训练日志摘录（模拟）", "lines": logs, "collapsible": True})
        if a == 1:
            result_blocks.append({"type": "domain", "domain": a, "has_metrics": False})
    if not live and exp.metrics is None and a == 1:
        result_blocks.append({"type": "domain", "domain": a, "has_metrics": False})
    sections.append({"key": "result", "title": "六、执行过程与实际效果", "author": "executor", "blocks": result_blocks})
    result_sim = next((sec for sec in sections if sec.get("key") == "result"), None)
    if result_sim is not None:
        # 快照语义：非运行中实验优先用收口时刻固化的 checkpoint 清单；无固化时按当前表重建并标注
        sim_checkpoint = None if live else _frozen_checkpoint_info(exp)
        if sim_checkpoint is None:
            sim_checkpoint = insight.checkpoint_info(db, exp)
            if not live and report_rebuilt:
                sim_checkpoint["rows"] = list(sim_checkpoint["rows"]) + [
                    ["重建说明", "本实验完成时未固化 checkpoint 快照，以下按当前数据重建（可能受后续清理或保护状态变化影响）"],
                ]
        sim_tests = "、".join(
            f"{test_parts(t)[0] or '未命名'}（{test_kind_label(test_kind(t))}）"
            for t in (exp.tests or goal.tests or [])
        ) or "未登记"
        result_sim["blocks"].append({"type": "kv", "title": "产物与评估", "rows": [
            ["评估测试集", sim_tests],
            ["结果指标", fmt_metrics(goal, exp.metrics) if exp.metrics else ("实验运行中" if live else "未产生有效指标")],
            *sim_checkpoint["rows"],
        ]})
        if not live and exp.metrics is None:
            fail_info = insight.classify_failure(exp, stage_hint="训练中" if exp.serial % 3 == 0 else "数据加载 / 初始化")
            result_sim["blocks"].append({"type": "kv", "title": fail_info["title"], "rows": fail_info["rows"]})
    if live:
        verdict = "实验尚在执行中。协调者将在收到执行者 Agent 的完整回报后复核指标、更新最佳方案并沉淀经验。"
        summary_blocks = [
            {"type": "p", "text": "复核判定（模拟模板）：" + verdict},
            {"type": "p", "text": f"（模拟模板）实验结束后，协调者将自动复核指标、生成知识库条目（K-{goal.id:02d}-{exp.serial}，待生成）与后续动作建议。", "muted": True},
        ]
    else:
        if exp.result == "刷新最佳" and not has_baseline(exp.prev):
            verdict = f"本次指标（{fmt_metrics(goal, exp.metrics)}）是项目首个有效实验结果；此前无实测基线，已直接作为当前最佳（EXP-{exp.serial}），并以其作为后续实验的继承基线。"
        elif exp.result == "刷新最佳":
            verdict = f"本次指标（{fmt_metrics(goal, exp.metrics)}）优于来源方案，按目标归一化缺口之和判定为刷新历史最佳。协调者复核后更新当前最佳为 EXP-{exp.serial}，并以其作为后续实验的直接继承基线。"
        elif exp.result == "持平":
            verdict = "本次指标与来源方案持平，未产生新增收益；记录为等价方案，后续不再优先重复相同配置。"
        elif exp.result == "失败":
            verdict = "本次实验执行失败，未产生可用模型与指标。失败现场已归档，不替换任何已有最佳方案；协调者已记录工程 / 资源经验，并降低同类配置的优先级。"
        elif exp.result == "中断":
            verdict = "实验被用户终止，结果不完整，不计入最佳；已保存中断时的日志与部分指标供后续参考。"
        else:
            verdict = f"本次结果（{fmt_metrics(goal, exp.metrics)}）未超过当时最佳方案（{fmt_metrics(goal, exp.prev or parent_vals)}），未更新最佳；结果与结论仍写入项目知识库，作为该方向的负向 / 边界证据，后续实验将避开相同配置。"
        lesson_type = "正向经验" if exp.result == "刷新最佳" else ("工程 / 资源经验" if exp.result in ("失败", "中断") else "负向 / 边界经验")
        lesson = DIRS[a][exp.kind]["lesson"]
        lesson_txt = lesson["win"] if exp.result == "刷新最佳" else (lesson["fail"] if exp.result in ("失败", "中断") else lesson["lose"])
        # 快照语义：收口时固化的后续实验引用列表优先；无固化（旧实验）按当前 refs/parent 重建
        if frozen is not None and isinstance(frozen.get("downstream"), list):
            down = [e for e in exps if e.serial in {d.get("serial") for d in frozen["downstream"] if isinstance(d, dict)}]
        else:
            down = [e for e in exps if e.serial != exp.serial and (e.parent == exp.serial or exp.serial in (exp.refs_list or []))]
        down.sort(key=lambda e: e.serial)
        if exp.result == "刷新最佳":
            action = f"已将当前最佳基线上移到 EXP-{exp.serial}；后续派发的实验默认以其代码与配置为父本。"
        elif exp.result in ("失败", "中断"):
            action = "不更新最佳；记录失败 / 中断时的参数组合，降低同类任务优先级，并由协调者立即派发替代实验补位。"
        else:
            action = "不更新最佳；将本次配置标记为低优先级，保留指标差值作为负向证据，后续实验避免重复该组合。"
        summary_blocks = [
            {"type": "p", "text": "复核判定（模拟模板）：" + verdict},
            {"type": "p", "text": f"（模拟模板）知识库条目：K-{goal.id:02d}-{exp.serial} · {lesson_type} · 来源 EXP-{exp.serial}"},
            {"type": "p", "text": "（模拟模板）" + (lesson_txt or "")},
            {"type": "kv", "rows": [["证据类型", lesson_type], ["可信度", "中（单次实验，待复验）"], ["反例 / 支撑", "支撑 +1，暂无明确反例" if exp.result == "刷新最佳" else "反例 +1，提示避免直接复用相同配置"], ["写入时间", clock_t(exp.serial, 7) + "（模拟时间）"], ["约束限制", goal.guide or "无"]]},
            {"type": "p", "text": "协调者后续动作（模拟模板）：" + action},
            {"type": "downstream", "items": [{"exp_id": e.id, "serial": e.serial, "kind": direction_name(goal, e, db), "live": e.state == "running"} for e in down[:8]], "total": len(down)},
        ]
    sections.append({"key": "summary", "title": "七、复核结论与经验沉淀", "author": "verifier" if not live else None, "blocks": summary_blocks})
    # 快照语义：决策段的后续实验列表也取收口时固化快照（旧实验回退当前 refs/parent）
    _down_serials = None
    if not live and frozen is not None and isinstance(frozen.get("downstream"), list):
        _down_serials = {d.get("serial") for d in frozen["downstream"] if isinstance(d, dict)}
    sim_down = [
        e for e in exps
        if (_down_serials is not None and e.serial in _down_serials)
        or (_down_serials is None and e.serial != exp.serial and e.state != "running"
            and (e.parent == exp.serial or exp.serial in (exp.refs_list or [])))
    ]
    sim_decision = insight.decision_and_next(
        exp=exp, live=live, result=exp.result or exp.state or "", downstream=sim_down,
        agent_next_step="",
    )
    summary_sec = next((sec for sec in sections if sec.get("key") == "summary"), None)
    if summary_sec is not None:
        summary_sec["blocks"].append({"type": "kv", "title": "决策与下一步", "rows": [
            ["是否采纳 / 更新最佳", sim_decision["adopt"]],
            ["下一步行动", "；".join(sim_decision["next_actions"])],
            ["需复验事项", "；".join(sim_decision["verify"])],
            ["后续实验", "；".join(sim_decision["items"])],
        ]})
    sim_metrics_text = fmt_metrics(goal, exp.metrics) if exp.metrics else ("实验运行中，尚无最终指标" if live else "未产生有效指标")
    sim_best_text = (
        "—（运行中）" if live else
        f"已更新当前最佳为 EXP-{exp.serial}" if exp.result == "刷新最佳" else "未更新当前最佳"
    )
    sim_next = "；".join(sim_decision["next_actions"])
    sim_conclusion = insight.quick_summary(
        live=live, result=exp.result or exp.state or "", direction_label=IDEAS[a][exp.kind],
        metrics_text=sim_metrics_text, best_text=sim_best_text,
        credibility=("进行中（实验未结束）" if live else "中（单次实验，待复验；模拟模板）"),
        next_step=sim_next,
    )
    sim_conclusion["adopt"] = sim_decision["adopt"]
    sim_conclusion["next_actions"] = sim_decision["next_actions"]
    kws_verdict = _kws_constraint_verdict(goal, exp)
    if kws_verdict is not None:
        sim_conclusion["constraint_first"] = kws_verdict
    return {
        "mode": "sim",
        "experiment": {
            "id": exp.id, "serial": exp.serial, "state": exp.state, "result": exp.result,
            "kind": exp.kind, "kind_name": IDEAS[a][exp.kind], "slot": exp.slot, "device": exp.device,
            "parent": exp.parent, "parent_id": parent.id if parent else None,
            "warm": warm(goal, exp, by_serial), "progress": prog, "stage": stage,
            "t": exp.t, "length": exp.length, "metrics": exp.metrics, "prev": exp.prev,
            "test_metrics": exp.test_metrics,
            "note": exp.note, "prompt_snapshot": exp.prompt_snapshot,
            "workspace": exp.workspace, "workspace_note": exp.workspace_note,
            "launch_state": exp.launch_state,
        },
        "goal_id": goal.id, "project_id": project.id, "project_name": project_name, "goal_name": goal_name,
        "domain": a, "metric_names": names, "target": goal.target, "guide": goal.guide,
        "task_type": goal_task_type(goal), "metric_defs": _report_metric_defs(goal),
        "conditions": goal.conditions or [],
        "condition_results": evaluate_conditions(goal.conditions or [], exp.test_metrics),
        "test_metrics": exp.test_metrics,
        "tests": goal.tests or [],
        "derived_test_metrics": derived_test_metrics(goal_task_type(goal), exp.test_metrics, goal.tests or []),
        "header": {
            "id": exp.id, "serial": exp.serial, "title": f"EXP-{exp.serial} · {IDEAS[a][exp.kind]} · 实验报告",
            "status": exp.result or exp.state, "unstarted": is_unstarted(exp), "live": live, "benchmark": "当前最佳方案" if exp.result == "刷新最佳" and (_latest_best_serial(exps, exp) == exp.serial if live else _benchmark_at_finish(exp, exps)) else None,
            "time": clock_t(exp.serial), "duration": dur_text(exp.serial), "parent_label": parent_label,
            "agent_slot": sl, "metrics": exp.metrics, "prev": parent_vals,
            "task_type": goal_task_type(goal), "metric_defs": _report_metric_defs(goal),
            "conditions": goal.conditions or [], "condition_results": evaluate_conditions(goal.conditions or [], exp.test_metrics),
            "test_metrics": exp.test_metrics,
        },
        "sections": sections,
        "conclusion": sim_conclusion,
    }


def experiment_to_dto(goal: Goal, exp: Experiment, by_serial: dict | None = None) -> dict:
    a = goal.project.domain
    by_serial = by_serial or {e.serial: e for e in goal.experiments}
    live = exp.state == "running"
    real = bool(exp.env_id)
    stage = live_stage(exp)
    cond_results = evaluate_conditions(goal.conditions or [], exp.test_metrics)
    pinfo = progress_info(exp)
    return {
        "id": exp.id, "goal_id": goal.id, "serial": exp.serial, "kind": exp.kind,
        "kind_name": direction_name(goal, exp) if real else IDEAS[a][exp.kind],
        "parent": exp.parent, "parent_id": by_serial.get(exp.parent).id if exp.parent in by_serial else None,
        "refs": exp.refs_list or [], "slot": exp.slot, "device": exp.device,
        "slot_indices": experiment_slot_indices(exp), "devices": experiment_devices(exp),
        "gpu_count": experiment_gpu_count(exp),
        "state": exp.state, "result": exp.result, "live": live,
        "t": exp.t, "length": exp.length, "progress": min(100, round(100 * exp.t / exp.length)) if live else 100,
        "progress_unit": pinfo["unit"], "progress_label": pinfo["label"],
        "stage": stage, "metrics": exp.metrics, "prev": exp.prev, "note": exp.note,
        "supervision_phase": _supervision_phase(exp) if live else "",
        "test_metrics": exp.test_metrics, "condition_results": cond_results,
        "conditions_passed": len([r for r in cond_results if r["satisfied"]]), "conditions_total": len(cond_results),
        "warm": bool(exp.warm) if real else warm(goal, exp, by_serial), "dataset": exp.dataset, "tests": exp.tests,
        "workspace": exp.workspace, "workspace_note": exp.workspace_note,
        "prompt_snapshot": exp.prompt_snapshot, "created_at": local_str(exp.created_at), "finished_at": local_str(exp.finished_at),
        "mode": "real" if real else "sim", "launch_state": exp.launch_state,
        "execution_mode": "executor" if str(getattr(exp, "execution_mode", "") or "") == "executor" else "platform",
        "remote_status": exp.remote_status, "remote_exit": exp.remote_exit,
        "remote_dir": exp.remote_dir,
    }
