"""平台内置 Wiki（/wiki 接入文档）纯本地检索 REST 接口（/wiki/*）。

只读 ``backend/app/wiki_docs/*.md``，不发起网络请求、不依赖联网搜索 provider；均需登录。
"""

from fastapi import APIRouter, Depends, HTTPException

from app.core.deps import get_current_user
from app.models import User
from app.services import wiki as wiki_svc

router = APIRouter()


# ---------- 平台内置 Wiki（纯本地检索） ----------
@router.get("/wiki/search")
def wiki_search_api(
    q: str = "", limit: int = wiki_svc.LIMIT_DEFAULT, section: str | None = None,
    user: User = Depends(get_current_user),
):
    """检索平台自带 /wiki 接入文档；只读本地 Markdown，不依赖联网搜索 provider。"""
    try:
        return wiki_svc.search(q, limit=limit, section=section)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/wiki/sections")
def wiki_sections_api(user: User = Depends(get_current_user)):
    """返回平台 Wiki 章节清单，供前端筛选下拉使用。"""
    return {"sections": wiki_svc.sections()}


@router.get("/wiki/docs/{doc_id}")
def wiki_doc_api(doc_id: str, user: User = Depends(get_current_user)):
    """返回一篇平台 Wiki 文档的 Markdown 原文与标题索引。"""
    doc = wiki_svc.get_doc(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Wiki 文档不存在")
    return {
        "id": doc["id"],
        "title": doc["title"],
        "section": doc["section"],
        "summary": doc["summary"],
        "markdown": doc["text"],
        "headings": doc["headings"],
    }
