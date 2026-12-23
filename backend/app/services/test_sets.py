"""独立测试集条目的读写辅助：存储格式 [name, path, description]，兼容旧格式 [name, path]。"""


def test_parts(item) -> tuple[str, str, str]:
    if isinstance(item, (list, tuple)):
        name = str(item[0]).strip() if len(item) > 0 and item[0] is not None else ""
        path = str(item[1]).strip() if len(item) > 1 and item[1] is not None else ""
        desc = str(item[2]).strip() if len(item) > 2 and item[2] is not None else ""
        return name, path, desc
    return "", "", ""


def make_test(name, path, description="") -> list:
    return [str(name or "").strip(), str(path or "").strip(), str(description or "").strip()[:300]]
