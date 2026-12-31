"""任务类型指标模板与目标条件评估。

- 不同项目任务类型使用不同指标：视觉 / 声学 / 通用沿用原 3 指标；语音唤醒 2 指标；语音识别 2 指标。
- 提供指标定义、测试集类型选项、目标条件文本与条件评估（供 goals / sim / reports / agent 共用，
  避免模块间循环 import）。
"""

from __future__ import annotations

import copy
import math
import re

TASK_TYPES = ("vision", "acoustic", "generic", "wake_word", "asr")
TASK_TYPE_LABELS = {
    "vision": "视觉",
    "acoustic": "声学",
    "generic": "通用",
    "wake_word": "语音唤醒",
    "asr": "语音识别",
}
DOMAIN_TASK_TYPES = {0: "vision", 1: "acoustic", 2: "generic"}
TEST_KINDS = ("", "wake", "false_wake")
TEST_KIND_LABELS = {"": "普通测试集", "wake": "唤醒测试集", "false_wake": "误唤醒测试集"}
TEST_KIND_ALIASES = {
    "": "", "normal": "", "普通": "", "普通测试集": "", "none": "",
    "wake": "wake", "唤醒": "wake", "唤醒测试集": "wake",
    "false_wake": "false_wake", "falsewake": "false_wake", "false-wake": "false_wake",
    "误唤醒": "false_wake", "误唤醒测试集": "false_wake",
}
CONDITION_SCOPES = ("single", "avg", "sum")
MAX_CONDITIONS = 20

DEFAULT_METRIC_NAMES = {
    "wake_word": ["唤醒率 %", "误唤醒次数"],
    "asr": ["WER %", "CER %", "RTF", "EER %", "最小检测代价", "FA 率（次/小时）"],
}


def _def(key, name, label, unit, direction, decimals, fmt, test_metric="", test_kind="", aggregate="avg", summable=False) -> dict:
    return {
        "key": key, "name": name, "label": label, "unit": unit, "direction": direction,
        "decimals": decimals, "format": fmt, "test_metric": test_metric, "test_kind": test_kind,
        "aggregate": aggregate, "summable": summable,
    }


_SCHEMAS: dict[str, list[dict]] = {
    "vision": [
        _def("accuracy", "准确率", "准确率 %", "%", "ge", 2, "percent"),
        _def("f1", "F1", "F1 %", "%", "ge", 2, "percent"),
        _def("latency", "延迟", "延迟 ms", "ms", "le", 2, "ms"),
    ],
    "acoustic": [
        _def("pesq", "PESQ", "PESQ", "", "ge", 3, "number"),
        _def("stoi", "STOI", "STOI", "", "ge", 3, "number"),
        _def("rtf", "RTF", "RTF", "", "le", 3, "number"),
    ],
    "generic": [
        _def("primary", "主指标", "主指标", "", "ge", 3, "number"),
        _def("secondary", "次指标", "次指标", "", "ge", 3, "number"),
        _def("latency", "耗时", "耗时 ms", "ms", "le", 2, "ms"),
    ],
    "wake_word": [
        _def("wake_rate", "唤醒率", "唤醒率 %", "%", "ge", 2, "percent", "wake_rate", "wake", "avg", False),
        _def("false_wake_count", "误唤醒次数", "误唤醒次数", "次", "le", 0, "integer", "false_wake_count", "false_wake", "sum", True),
    ],
    "asr": [
        _def("wer", "WER", "WER %", "%", "le", 2, "percent", "wer", "", "avg", False),
        _def("cer", "CER", "CER %", "%", "le", 2, "percent", "cer", "", "avg", False),
        # RTF（实时因子，推理耗时 ÷ 音频时长）：越低越好；流式/实时 ASR 的关键约束指标
        _def("rtf", "RTF", "RTF", "", "le", 3, "number", "rtf", "", "avg", False),
        # DET/EER 相关：EER（等错误率）、DCF（检测代价函数）、FA 率
        _def("eer", "EER", "EER %", "%", "le", 2, "percent", "eer", "", "avg", False),
        _def("min_dcf", "minDCF", "最小检测代价", "", "le", 4, "number", "min_dcf", "", "avg", False),
        _def("fa_rate", "FA Rate", "FA 率（次/小时）", "次/小时", "le", 2, "number", "fa_rate", "", "avg", False),
    ],
}

_WAKE_WORD_RE = re.compile(r"唤醒|wake[\s_-]?word|keyword.spott", re.I)
_ASR_RE = re.compile(r"\basr\b|语音识别|语音转写|(?<![A-Za-z])(?:wer|cer)(?![A-Za-z])|词错误率|字错误率", re.I)


def detect_task_type(task: str, domain: int) -> str:
    """按研究任务文本与领域推导任务类型键。"""
    text = task or ""
    if _WAKE_WORD_RE.search(text):
        return "wake_word"
    if _ASR_RE.search(text):
        return "asr"
    if domain == 0:
        return "vision"
    if domain == 1:
        return "acoustic"
    return "generic"


def task_type_label(task_type: str) -> str:
    return TASK_TYPE_LABELS.get(task_type or "", TASK_TYPE_LABELS["generic"])


def metric_defs(task_type: str) -> list[dict]:
    return copy.deepcopy(_SCHEMAS.get(task_type or "", _SCHEMAS["generic"]))


def normalize_task_type(task_type: str | None) -> str:
    return task_type if task_type in TASK_TYPES else "generic"


def project_task_type(project) -> str:
    """项目任务类型：优先 project.task_type；旧数据为空时按任务文本与领域推导。"""
    if project is None:
        return "generic"
    stored = getattr(project, "task_type", None)
    if stored in TASK_TYPES:
        return stored
    info = getattr(project, "info", None) or []
    task = info[1] if len(info) > 1 else ""
    domain = getattr(project, "domain", 2)
    return detect_task_type(task, domain if isinstance(domain, int) else 2)


def is_custom_metric_task(task_type: str) -> bool:
    return task_type in ("wake_word", "asr")


def task_type_metric_count(task_type: str) -> int:
    """该任务类型的指标个数：语音唤醒 2 个、语音识别 6 个（WER / CER / RTF / EER / minDCF / FA Rate），其余（legacy）3 个。"""
    if task_type == "wake_word":
        return 2
    if task_type == "asr":
        return 6
    return 3


def _apply_metric_names(defs: list[dict], names) -> list[dict]:
    """把自定义指标名写入 legacy 指标定义（长度不符或含空白时保持 schema 默认名）。"""
    if isinstance(names, list) and len(names) == len(defs) and all(str(n).strip() for n in names):
        for i, item in enumerate(defs):
            text = str(names[i]).strip()
            item["name"] = text
            item["label"] = text
    return defs


def project_metric_defs(project) -> list[dict]:
    """项目当前指标定义：唤醒 / 识别项目用固定模板；旧 3 指标项目把 name/label 换成项目实际指标名。"""
    tt = project_task_type(project)
    defs = metric_defs(tt)
    if not is_custom_metric_task(tt):
        _apply_metric_names(defs, getattr(project, "metric_names", None))
    return defs


def version_task_type(ver, project) -> str:
    """配置版本快照的任务类型：版本上的 task_type 优先（若在 TASK_TYPES 内），否则回退项目当前任务类型。"""
    stored = getattr(ver, "task_type", None) if ver is not None else None
    if stored in TASK_TYPES:
        return stored
    return project_task_type(project)


def version_metric_defs(ver, project) -> list[dict]:
    """配置版本的指标定义：唤醒 / 识别保持 schema 固定名；legacy 版本用版本快照的指标名替换显示名。"""
    tt = version_task_type(ver, project)
    defs = metric_defs(tt)
    if not is_custom_metric_task(tt):
        _apply_metric_names(defs, getattr(ver, "metric_names", None) if ver is not None else None)
    return defs


def goal_task_type(goal) -> str:
    """目标自己的任务类型：按目标配置版本快照，版本缺失时回退项目当前任务类型。"""
    return version_task_type(getattr(goal, "config_version", None), getattr(goal, "project", None))


WAKE_OPTIMIZATION_HINT = (
    "先保证误唤醒达标（整体误唤醒次数目标与误唤醒测试集条件全部满足），再尽量提高唤醒率；"
    "误唤醒未达标时优先降低误唤醒，且唤醒率不应低于基线。"
)


CONTINUE_OPTIMIZING_HINT = (
    "已开启「目标持续优化」：目标处于研究中时，达到预设指标后不会进入达标收尾，平台会继续派发实验追求比预设更好的结果；"
    "请围绕当前最佳继续探索可提升的改动，不要因已达标而建议停止。"
)


def optimization_hint(goal) -> str | None:
    """任务级优化优先级提示：语音唤醒任务返回固定说明；目标处于研究中且开启目标持续优化时追加持续优化说明。"""
    parts: list[str] = []
    if goal_task_type(goal) == "wake_word":
        parts.append(WAKE_OPTIMIZATION_HINT)
    if getattr(goal, "continue_optimizing", None) is True and getattr(goal, "state", None) == "研究中":
        parts.append(CONTINUE_OPTIMIZING_HINT)
    return "；".join(parts) or None


def goal_requirement_texts(goal) -> list[str]:
    """目标要求文本（唯一口径）：有按测试集条件时以条件为准；无条件时回退到非空的整体指标目标阈值。"""
    texts = [condition_text(c) for c in safe_conditions(getattr(goal, "conditions", None))]
    if texts:
        return texts
    defs = goal_metric_defs(goal)
    out: list[str] = []
    for i, value in enumerate(getattr(goal, "target", None) or []):
        if value is None or i >= len(defs):
            continue
        d = defs[i]
        op = "≤" if d.get("direction") == "le" else "≥"
        out.append(f"{d['name']} {op} {fmt_metric_value(d, value)}")
    return out


def goal_metric_defs(goal) -> list[dict]:
    """目标自己的指标定义：按目标配置版本冻结，不读项目当前定义。"""
    return version_metric_defs(getattr(goal, "config_version", None), getattr(goal, "project", None))


def defs_for_task(project, task_type: str) -> list[dict]:
    """草稿 / 未建项目场景：按推导的任务类型返回指标定义（旧类型不替换自定义名）。"""
    defs = metric_defs(task_type)
    if not is_custom_metric_task(task_type) and project is not None:
        _apply_metric_names(defs, getattr(project, "metric_names", None))
    return defs


def test_kind_options(task_type: str) -> list[dict]:
    if task_type == "wake_word":
        return [
            {"value": "wake", "label": "唤醒测试集"},
            {"value": "false_wake", "label": "误唤醒测试集"},
            {"value": "", "label": "普通测试集"},
        ]
    return [{"value": "", "label": "普通测试集"}]


def test_kind_label(kind: str | None) -> str:
    return TEST_KIND_LABELS.get(kind or "", TEST_KIND_LABELS[""])


def normalize_test_kind(kind) -> str:
    """归一化测试集类型；未知值抛 ValueError。"""
    if kind is None:
        return ""
    text = str(kind).strip()
    key = text.lower() if text.isascii() else text
    if key in TEST_KIND_ALIASES:
        return TEST_KIND_ALIASES[key]
    raise ValueError(f"未知测试集类型：{text}")


# ---------------------------------------------------------------- 格式化
def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def fmt_number(value, decimals: int = 2) -> str:
    """紧凑数字（去掉小数末尾 0），用于阈值与条件文本。"""
    if not _finite(value):
        return "—"
    d = max(0, int(decimals))
    text = f"{float(value):.{d}f}"
    if d > 0:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def fmt_metric_value(defn: dict, value) -> str:
    """指标值展示：唤醒率 / WER / CER 保留 2 位小数，误唤醒次数为整数。"""
    if not _finite(value):
        return "—"
    fmt = defn.get("format") or "number"
    decimals = int(defn.get("decimals") or 0)
    if fmt == "integer":
        return str(int(round(float(value))))
    text = f"{float(value):.{max(0, decimals)}f}"
    unit = defn.get("unit") or ""
    if unit == "%":
        return text + "%"
    if unit == "ms":
        return text + " ms"
    if unit == "次":
        return text + " 次"
    return text + ((" " + unit) if unit else "")


def fmt_metric_delta(defn: dict, delta) -> str:
    if not _finite(delta):
        return "—"
    sign = "+" if delta > 0 else ""
    fmt = defn.get("format") or "number"
    decimals = int(defn.get("decimals") or 0)
    if fmt == "integer":
        return sign + f"{float(delta):.0f}"
    if fmt == "percent":
        return sign + f"{float(delta):.{max(0, decimals)}f} pp"
    unit = defn.get("unit") or ""
    if unit == "ms":
        return sign + f"{float(delta):.{max(0, decimals)}f} ms"
    return sign + f"{float(delta):.{max(0, decimals)}f}"


def fmt_threshold(defn: dict, value) -> str:
    """目标阈值 / 条件阈值的文本（不带单位以外的修饰，百分号保留）。"""
    if not _finite(value):
        return "—"
    text = fmt_number(value, int(defn.get("decimals") or 0))
    unit = defn.get("unit") or ""
    if unit == "%":
        return text + "%"
    return text


# ---------------------------------------------------------------- 条件文本与评估
def safe_conditions(raw) -> list[dict]:
    """脏数据防御：只保留 dict 形式的目标条件（旧库/手工改库可能把 conditions 写成非数组或混入非对象项）。"""
    if not isinstance(raw, (list, tuple)):
        return []
    return [c for c in raw if isinstance(c, dict)]


def condition_text(cond: dict) -> str:
    if not isinstance(cond, dict):
        return ""
    tests = cond.get("tests") if isinstance(cond.get("tests"), list) else []
    names = "、".join(str(t) for t in tests)
    label = str(cond.get("metric_label") or cond.get("metric") or "")
    scope = cond.get("scope") or "single"
    op = "≤" if cond.get("op") == "le" else "≥"
    value = cond.get("value")
    decimals = 2
    if cond.get("format") == "integer":
        decimals = 0
    vs = fmt_number(value, decimals)
    if (cond.get("unit") or "") == "%":
        vs += "%"
    if scope == "avg":
        return f"{names} 平均{label} {op} {vs}"
    if scope == "sum":
        return f"{names} 总{label} {op} {vs}"
    return f"{names} {label} {op} {vs}"


def evaluate_conditions(conditions, test_metrics) -> list[dict]:
    """按测试集实测值评估目标条件；缺数据时 actual=None, missing=True, satisfied=False。"""
    out: list[dict] = []
    tm = test_metrics if isinstance(test_metrics, dict) else {}
    for cond in safe_conditions(conditions):
        if not isinstance(cond, dict):
            continue
        metric = cond.get("metric")
        tests = cond.get("tests") if isinstance(cond.get("tests"), list) else []
        scope = cond.get("scope") or "single"
        op = cond.get("op") or "ge"
        target = cond.get("value")
        values: list[float] = []
        missing = False
        for name in tests:
            entry = tm.get(name) if isinstance(tm, dict) else None
            raw = entry.get(metric) if isinstance(entry, dict) else None
            if not _finite(raw):
                missing = True
                break
            values.append(float(raw))
        if missing or not values:
            actual = None
            satisfied = False
            missing = True
        else:
            if scope == "avg":
                actual = sum(values) / len(values)
            elif scope == "sum":
                actual = sum(values)
            else:
                actual = values[0]
            satisfied = (actual >= float(target)) if op == "ge" else (actual <= float(target))
            actual = round(float(actual), 4)
            missing = False
        item = dict(cond)
        item.update({"actual": actual, "satisfied": bool(satisfied), "missing": bool(missing), "text": condition_text(cond)})
        out.append(item)
    return out


def _norm_meta(meta) -> dict:
    """轻量归一化测试集元信息（避免与 test_sets 循环 import）。"""
    if not isinstance(meta, dict):
        return {}
    out: dict = {}
    for key in ("positive_count", "word_count", "char_count"):
        try:
            v = int(float(meta.get(key)))
        except (TypeError, ValueError):
            continue
        if v >= 0:
            out[key] = v
    try:
        v = float(meta.get("duration_hours"))
        if v > 0:
            out["duration_hours"] = v
    except (TypeError, ValueError):
        pass
    return out


def test_meta_from_item(item) -> dict:
    """从测试集条目读取元信息（兼容 dict / 5 元组 / 3-4 元组）。"""
    if isinstance(item, dict):
        return _norm_meta(item.get("meta") if item.get("meta") is not None else item.get("元信息"))
    if isinstance(item, (list, tuple)) and len(item) > 4:
        return _norm_meta(item[4])
    return {}


def false_wake_per_hour(false_wake_count, duration_hours) -> float | None:
    """误唤醒次数 ÷ 测试时长（小时）；时长缺失/非正或次数缺失返回 None。"""
    if not _finite(false_wake_count) or not _finite(duration_hours):
        return None
    try:
        hours = float(duration_hours)
        count = float(false_wake_count)
    except (TypeError, ValueError):
        return None
    if hours <= 0:
        return None
    return round(count / hours, 4)


def wilson_interval(successes, total, z: float = 1.96) -> tuple[float, float] | None:
    """二项比例的 Wilson 置信区间（返回百分比数值）；样本量缺失/非正返回 None。"""
    if not _finite(successes) or not _finite(total):
        return None
    try:
        n = float(total)
        s = float(successes)
    except (TypeError, ValueError):
        return None
    if n <= 0 or s < 0 or s > n:
        return None
    p = s / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    margin = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n) / denom
    lo = max(0.0, center - margin)
    hi = min(1.0, center + margin)
    return round(lo * 100, 2), round(hi * 100, 2)


def wake_rate_interval(wake_rate, positive_count) -> tuple[float, float] | None:
    """已知唤醒率（%）与正样本数，返回 95% Wilson 区间 [lo, hi]（%）。"""
    if not _finite(wake_rate) or not _finite(positive_count):
        return None
    try:
        n = float(positive_count)
        rate = float(wake_rate)
    except (TypeError, ValueError):
        return None
    if n <= 0 or rate < 0 or rate > 100:
        return None
    successes = rate / 100.0 * n
    return wilson_interval(successes, n)


def weighted_error_rate(values: dict, tests: list) -> float | None:
    """按测试集词数/字数加权计算 WER 或 CER（%）。

    values 为 {测试集名: 错误率%}；各测试集 meta 中的 word_count / char_count 作为权重。
    仅当至少一个测试集提供了权重时使用加权；否则回退算术平均（保持旧行为）。
    """
    if not isinstance(values, dict) or not values:
        return None
    weights: list[tuple[float, float]] = []
    for item in tests or []:
        if isinstance(item, dict):
            name = str(item.get("name") or item.get("名称") or "").strip()
        elif isinstance(item, (list, tuple)) and item:
            name = str(item[0] or "").strip()
        else:
            name = ""
        if not name or name not in values or not _finite(values.get(name)):
            continue
        meta = test_meta_from_item(item)
        weight = meta.get("word_count") or meta.get("char_count")
        if weight and weight > 0:
            weights.append((float(values[name]), float(weight)))
    if weights:
        total_w = sum(w for _v, w in weights)
        return round(sum(v * w for v, w in weights) / total_w, 4) if total_w > 0 else None
    nums = [float(values[k]) for k in values if _finite(values.get(k))]
    return round(sum(nums) / len(nums), 4) if nums else None


def overall_from_test_metrics(task_type: str, test_metrics, tests) -> list | None:
    """由各测试集指标聚合项目整体指标。

    - 语音唤醒：唤醒率取平均、误唤醒次数取总和；
    - 语音识别：WER / CER 优先按各测试集词数/字数加权（需测试集 meta 提供 word_count/char_count），
      未提供权重时回退算术平均。
    返回与项目指标等长的列表（某项缺数据为 None）；legacy 类型或完全无数据返回 None。
    """
    if task_type not in ("wake_word", "asr"):
        return None
    tm = test_metrics if isinstance(test_metrics, dict) else {}
    if not tm or not isinstance(tests, list):
        return None

    def kind_of(item):
        if isinstance(item, dict):
            raw = item.get("kind")
        elif isinstance(item, (list, tuple)) and len(item) >= 4:
            raw = item[3]
        else:
            raw = ""
        try:
            return normalize_test_kind(raw)
        except ValueError:
            return ""

    def name_of(item):
        if isinstance(item, dict):
            return str(item.get("name") or item.get("名称") or "").strip()
        if isinstance(item, (list, tuple)) and item:
            return str(item[0] or "").strip()
        return ""

    entries = [(name_of(t), kind_of(t), t) for t in tests]
    if task_type == "wake_word":
        wake_vals = []
        false_total = 0.0
        false_seen = False
        for name, kind, item in entries:
            entry = tm.get(name) if isinstance(tm, dict) else None
            if not isinstance(entry, dict):
                continue
            if kind == "wake" and _finite(entry.get("wake_rate")):
                wake_vals.append(float(entry["wake_rate"]))
            if kind == "false_wake" and _finite(entry.get("false_wake_count")):
                false_total += float(entry["false_wake_count"])
                false_seen = True
        if not wake_vals and not false_seen:
            return None
        return [
            round(sum(wake_vals) / len(wake_vals), 4) if wake_vals else None,
            round(false_total, 4) if false_seen else None,
        ]
    wer_values = {}
    cer_values = {}
    rtf_values: list[float] = []
    eer_values: list[float] = []
    min_dcf_values: list[float] = []
    fa_rate_values: list[float] = []
    for name, _kind, _item in entries:
        entry = tm.get(name) if isinstance(tm, dict) else None
        if not isinstance(entry, dict):
            continue
        if _finite(entry.get("wer")):
            wer_values[name] = float(entry["wer"])
        if _finite(entry.get("cer")):
            cer_values[name] = float(entry["cer"])
        if _finite(entry.get("rtf")):
            rtf_values.append(float(entry["rtf"]))
        if _finite(entry.get("eer")):
            eer_values.append(float(entry["eer"]))
        if _finite(entry.get("min_dcf")):
            min_dcf_values.append(float(entry["min_dcf"]))
        if _finite(entry.get("fa_rate")):
            fa_rate_values.append(float(entry["fa_rate"]))
    if not wer_values and not cer_values and not rtf_values:
        return None
    return [
        weighted_error_rate(wer_values, tests) if wer_values else None,
        weighted_error_rate(cer_values, tests) if cer_values else None,
        round(sum(rtf_values) / len(rtf_values), 4) if rtf_values else None,
        round(sum(eer_values) / len(eer_values), 4) if eer_values else None,
        round(sum(min_dcf_values) / len(min_dcf_values), 4) if min_dcf_values else None,
        round(sum(fa_rate_values) / len(fa_rate_values), 4) if fa_rate_values else None,
    ]
