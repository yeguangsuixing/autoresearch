"""独立测试集条目的读写辅助：存储格式 [name, path, description, kind]，兼容旧格式 [name, path] / [name, path, description]。

- kind 取值：""（普通测试集）、"wake"（唤醒测试集）、"false_wake"（误唤醒测试集）；
- kind 为空时仍存 3 元素，非空时存 4 元素；test_parts 始终返回 3 元组，test_kind 单独读取。
"""

from app.services.metric_schema import normalize_test_kind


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


def make_test(name, path, description="", kind="") -> list:
    k = normalize_test_kind(kind)
    base = [str(name or "").strip(), str(path or "").strip(), str(description or "").strip()[:300]]
    return base + [k] if k else base
