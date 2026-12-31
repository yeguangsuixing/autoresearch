"""独立测试集条目的读写辅助：存储格式 [name, path, description, kind, meta]，
兼容旧格式 [name, path] / [name, path, description] / [name, path, description, kind]。

- kind 取值：""（普通测试集）、"wake"（唤醒测试集）、"false_wake"（误唤醒测试集）；
- meta 为可选 dict（仅唤醒 / ASR 测试集使用），用于承载样本量、时长、词数等统计元信息：
  {"positive_count": 正样本数, "duration_hours": 总时长(小时), "word_count": 词数, "char_count": 字数,
   "noise": 噪声条件, "speaker": 说话人/场景说明}
- 旧数据（3 / 4 元组）读取时按无 meta 处理；meta 为空时仍存 3 / 4 元素，避免历史数据被意外改写。
"""

from app.services.metric_schema import normalize_test_kind

META_INT_KEYS = ("positive_count", "word_count", "char_count")
META_FLOAT_KEYS = ("duration_hours",)
META_STR_KEYS = ("noise", "speaker")


def test_parts(item) -> tuple[str, str, str]:
    if isinstance(item, (list, tuple)):
        name = str(item[0]).strip() if len(item) > 0 and item[0] is not None else ""
        path = str(item[1]).strip() if len(item) > 1 and item[1] is not None else ""
        desc = str(item[2]).strip() if len(item) > 2 and item[2] is not None else ""
        return name, path, desc
    return "", "", ""


def test_kind(item) -> str:
    """读取测试集类型；未知/缺省值按普通测试集（""）处理。"""
    if isinstance(item, (list, tuple)) and len(item) > 3 and item[3] is not None:
        try:
            return normalize_test_kind(item[3])
        except ValueError:
            return ""
    if isinstance(item, dict):
        raw = item.get("kind") if item.get("kind") is not None else item.get("类型")
        try:
            return normalize_test_kind(raw)
        except ValueError:
            return ""
    return ""


def normalize_test_meta(meta) -> dict | None:
    """归一化测试集元信息（仅保留认识的键）；无有效字段时返回 None。"""
    if not isinstance(meta, dict):
        return None
    out: dict = {}
    for key in META_INT_KEYS:
        raw = meta.get(key)
        if raw is None or raw == "":
            continue
        try:
            value = int(float(raw))
        except (TypeError, ValueError):
            continue
        if value >= 0:
            out[key] = value
    for key in META_FLOAT_KEYS:
        raw = meta.get(key)
        if raw is None or raw == "":
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value > 0:
            out[key] = round(value, 4)
    for key in META_STR_KEYS:
        raw = meta.get(key)
        text = str(raw or "").strip()[:200]
        if text:
            out[key] = text
    return out or None


def test_meta(item) -> dict | None:
    """读取测试集元信息；旧 3 / 4 元组返回 None。"""
    if isinstance(item, (list, tuple)) and len(item) > 4:
        return normalize_test_meta(item[4])
    if isinstance(item, dict):
        raw = item.get("meta") if item.get("meta") is not None else item.get("元信息")
        return normalize_test_meta(raw)
    return None


def make_test(name, path, description="", kind="", meta=None) -> list:
    k = normalize_test_kind(kind)
    base = [str(name or "").strip(), str(path or "").strip(), str(description or "").strip()[:300]]
    norm_meta = normalize_test_meta(meta)
    if norm_meta:
        return base + [k, norm_meta]
    return base + [k] if k else base
