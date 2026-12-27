"""个人内网站点配置（/me/intranet-sites*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    AuditLog,
    User,
)

from ._common import _mcp_merge_secret_items
from ._models import MCPHeaderBody

router = APIRouter()


class IntranetSiteBody(BaseModel):
    # 校验放在服务层（web_search.validate_*），这里放宽类型以便统一返回可读的 422 提示
    name: str | None = None
    base_url: str | None = None
    kind: str | None = "web"
    auth_type: str | None = "none"
    # 鉴权项 [{name, value}]：与 MCP headers 契约一致（None / 省略 = 保留原值；[] = 清空；新数组 = 替换，同名空值保留旧值）
    headers: list[MCPHeaderBody] | None = None
    enabled: bool | None = True


class IntranetSiteUpdateBody(BaseModel):
    name: str | None = None
    base_url: str | None = None
    kind: str | None = None
    auth_type: str | None = None
    headers: list[MCPHeaderBody] | None = None
    enabled: bool | None = None


class IntranetSiteProbeBody(BaseModel):
    # 可选 site_id：带上已保存的配置（headers 省略 / 空值沿用已保存凭据）做覆盖测试
    site_id: int | None = None
    name: str | None = None
    base_url: str | None = None
    kind: str | None = None
    auth_type: str | None = None
    headers: list[MCPHeaderBody] | None = None


def _intranet_headers(raw) -> list[dict] | None:
    if raw is None:
        return None
    return [{"name": h.name, "value": h.value if h.value is not None else ""} for h in raw]


def _intranet_site_get_or_404(db: Session, user: User, site_id: int):
    from app.models import IntranetSite

    site = db.get(IntranetSite, site_id)
    if site is None or site.user_id != user.id:
        raise HTTPException(status_code=404, detail="内网站点不存在")
    return site


# ---------- personal intranet sites（个人 Agent 设置 → 内网网页 / Wiki 搜索与抓取） ----------


@router.get("/me/intranet-sites")
def list_intranet_sites(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """列出当前用户的内网站点（只返回 header_names 与 auth_summary，永不返回凭据值）。"""
    from app.models import IntranetSite
    from app.services import web_search as web_search_svc

    secret = getattr(request.app.state.settings, "fernet_secret", None)
    rows = db.scalars(select(IntranetSite).where(IntranetSite.user_id == user.id).order_by(IntranetSite.id)).all()
    return {"sites": [web_search_svc.site_dto(row, secret) for row in rows]}


@router.post("/me/intranet-sites")
def create_intranet_site(body: IntranetSiteBody, request: Request,
                         user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.models import IntranetSite
    from app.services import web_search as web_search_svc

    settings = request.app.state.settings
    secret = getattr(settings, "fernet_secret", None)
    try:
        config = web_search_svc.validate_site_config(
            body.name, body.base_url, body.kind, body.auth_type, _intranet_headers(body.headers),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    site = IntranetSite(
        user_id=user.id, name=config["name"], base_url=config["base_url"],
        kind=config["kind"], auth_type=config["auth_type"],
        headers_enc=web_search_svc.encrypt_site_headers(config["headers"], secret),
        enabled=bool(body.enabled) if body.enabled is not None else True,
    )
    db.add(site)
    db.flush()
    # 审计只记录名称 / 地址 / 类型 / 鉴权类型 / 凭据名称，不记录凭据值
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="intranet_site.create",
                    detail={"site_id": site.id, "name": site.name, "base_url": site.base_url,
                            "kind": site.kind, "auth_type": site.auth_type,
                            "header_names": [h["name"] for h in config["headers"]]}))
    db.commit()
    return web_search_svc.site_dto(site, secret)


@router.put("/me/intranet-sites/{site_id}")
def update_intranet_site(site_id: int, body: IntranetSiteUpdateBody, request: Request,
                         user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import web_search as web_search_svc

    settings = request.app.state.settings
    secret = getattr(settings, "fernet_secret", None)
    site = _intranet_site_get_or_404(db, user, site_id)
    try:
        existing_headers = web_search_svc.decrypt_site_headers(site.headers_enc, secret)
        if body.headers is not None:
            # headers 契约同 MCP：省略 / None = 保留原值；[] = 清空；新数组 = 替换（同名空值保留旧值）
            merged_headers = _mcp_merge_secret_items(
                _intranet_headers(body.headers) or [], existing_headers, case_insensitive_names=True,
            )
        else:
            merged_headers = existing_headers
        config = web_search_svc.validate_site_config(
            body.name if body.name is not None else site.name,
            body.base_url if body.base_url is not None else site.base_url,
            body.kind if body.kind is not None else site.kind,
            body.auth_type if body.auth_type is not None else site.auth_type,
            merged_headers,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc))
    site.name = config["name"]
    site.base_url = config["base_url"]
    site.kind = config["kind"]
    site.auth_type = config["auth_type"]
    site.headers_enc = web_search_svc.encrypt_site_headers(config["headers"], secret)
    if body.enabled is not None:
        site.enabled = bool(body.enabled)
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="intranet_site.update",
                    detail={"site_id": site.id, "name": site.name, "base_url": site.base_url, "kind": site.kind,
                            "auth_type": site.auth_type, "enabled": bool(site.enabled),
                            "header_names": [h["name"] for h in config["headers"]]}))
    db.commit()
    return web_search_svc.site_dto(site, secret)


@router.delete("/me/intranet-sites/{site_id}")
def delete_intranet_site(site_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    site = _intranet_site_get_or_404(db, user, site_id)
    sid, name = site.id, site.name
    db.delete(site)
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="intranet_site.delete",
                    detail={"site_id": sid, "name": name}))
    db.commit()
    return {"ok": True}


@router.post("/me/intranet-sites/probe")
def probe_intranet_site(body: IntranetSiteProbeBody, request: Request,
                        user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """用临时（未保存）配置测试连接；传 site_id 时用已保存配置（headers 省略保留已保存凭据）。

    连接失败也返回 200 + ok=False，消息不含凭据值。
    """
    from app.models import IntranetSite
    from app.services import web_search as web_search_svc

    settings = request.app.state.settings
    secret = getattr(settings, "fernet_secret", None)
    saved = None
    if body.site_id is not None:
        saved = _intranet_site_get_or_404(db, user, body.site_id)
    existing = web_search_svc.decrypt_site_headers(saved.headers_enc, secret) if saved is not None else []
    incoming = _intranet_headers(body.headers)
    if saved is not None:
        # 带上已保存站点探测：只覆盖本次提交的凭据（同名空值保留已保存值）；headers 省略或 [] 时沿用已保存凭据
        # （前端对话框编辑时"测试连接"可能发 headers=[] 表示改回无需鉴权，探测不保存，不应因此丢掉已保存凭据）
        if incoming:
            merged = _mcp_merge_secret_items(incoming, existing, case_insensitive_names=True)
        else:
            merged = existing
    else:
        merged = incoming if incoming is not None else []
    try:
        config = web_search_svc.validate_site_config(
            body.name if body.name is not None else (saved.name if saved is not None else None),
            body.base_url if body.base_url is not None else (saved.base_url if saved is not None else None),
            body.kind if body.kind is not None else (saved.kind if saved is not None else "web"),
            body.auth_type if body.auth_type is not None else (saved.auth_type if saved is not None else "none"),
            merged,
        )
    except ValueError as exc:
        return {"ok": False, "message": f"配置不合法：{exc}"}
    tmp = IntranetSite(
        user_id=user.id, name=config["name"], base_url=config["base_url"], kind=config["kind"],
        auth_type=config["auth_type"], headers_enc=web_search_svc.encrypt_site_headers(config["headers"], secret),
        enabled=True,
    )
    return web_search_svc.test_site(tmp, settings, secret=secret, transport=getattr(request.app.state, "web_transport", None))


@router.post("/me/intranet-sites/{site_id}/test")
def test_intranet_site(site_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """用已保存配置测试连接（失败也返回 200 + ok=False，消息不含凭据值）。"""
    from app.services import web_search as web_search_svc

    settings = request.app.state.settings
    site = _intranet_site_get_or_404(db, user, site_id)
    return web_search_svc.test_site(
        site, settings, secret=getattr(settings, "fernet_secret", None),
        transport=getattr(request.app.state, "web_transport", None),
    )
