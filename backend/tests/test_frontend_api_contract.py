"""前后端契约对拍：前端 api 客户端里调用的每个「方法 + 路径」都必须能匹配后端 OpenAPI 路由。"""
import re
from pathlib import Path

FE_API = Path(__file__).resolve().parents[2] / "frontend" / "src" / "api"

_CALL = re.compile(r"api\.(get|post|put|patch|del)\s*(?:<[^>]*>)?\s*\(\s*([`'\"])")
_REQUEST = re.compile(r"request\s*(?:<[^>]*>)?\s*\(\s*['\"](\w+)['\"]\s*,\s*([`'\"])")


def _template_literal(text: str, pos: int, quote: str) -> str:
    end = text.find(quote, pos)
    return text[pos:end] if end != -1 else text[pos:]


def _normalize(path: str) -> str:
    # 去掉模板字符串里的查询串拼接（如 ${q ? '?...' : ''} / ${_usageQueryString(query)}）
    # 模板串末尾拼接的查询串函数（如 ${_usageQueryString(query)}）不影响路径本身
    path = re.sub(r"\$\{_[a-zA-Z]*[Qq]uery[^}]*\}$", "", path)
    path = re.sub(r"\$\{[^{}]*\?[^{}]*\}", "", path)
    path = re.sub(r"\$\{[^{}]*\}", "{}", path)
    return path.split("?")[0]


def _segments(path: str) -> list[str]:
    return [s if not (s.startswith("{") and s.endswith("}")) else "*" for s in path.strip("/").split("/")]


def _frontend_calls() -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []
    for f in sorted(FE_API.rglob("*.ts")):
        text = f.read_text(encoding="utf-8")
        for m in _CALL.finditer(text):
            quote = m.group(2)
            raw = _template_literal(text, m.end(), quote)
            method = {"del": "DELETE"}.get(m.group(1), m.group(1).upper())
            calls.append((method, raw))
        for m in _REQUEST.finditer(text):
            raw = _template_literal(text, m.end(), m.group(2))
            calls.append((m.group(1).upper(), raw))
    return calls


def test_frontend_client_paths_match_backend_routes(client):
    spec = client.app.openapi()
    backend = [(m.upper(), _segments(p)) for p, ops in spec["paths"].items() for m in ops]
    missing = []
    checked = 0
    for method, raw in _frontend_calls():
        path = _normalize(raw)
        if not path.startswith("/"):
            continue
        checked += 1
        segs = _segments("/api/v1" + path)
        if not any(bm == method and len(bs) == len(segs) and all(a == b or "*" in (a, b) for a, b in zip(segs, bs))
                   for bm, bs in backend):
            missing.append((method, raw[:120]))
    assert checked > 50, f"只解析到 {checked} 个前端 API 调用，契约检查可能失效"
    assert not missing, "前端调用了后端不存在的接口：\n" + "\n".join(f"{m} {p}" for m, p in missing)
