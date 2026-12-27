"""个人 MCP 服务器配置（/me/mcp-servers*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from typing import Any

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


class MCPServerBody(BaseModel):
    # 校验放在服务层（mcp.validate_*），这里放宽类型以便统一返回可读的 422 提示
    name: str | None = None
    url: str | None = None
    transport: str | None = "http"
    headers: list[MCPHeaderBody] | None = None
    command: str | None = None
    args: list[Any] | None = None
    env: list[MCPHeaderBody] | None = None
    enabled: bool | None = True
    timeout_seconds: float | None = None


class MCPServerUpdateBody(BaseModel):
    name: str | None = None
    url: str | None = None
    transport: str | None = None
    # None / 省略 = 保留原值；[] = 清空；新数组 = 替换
    headers: list[MCPHeaderBody] | None = None
    command: str | None = None
    args: list[Any] | None = None
    # env 契约同 headers：None / 省略 = 保留原值；[] = 清空；新数组 = 替换（同名空值保留旧值）
    env: list[MCPHeaderBody] | None = None
    enabled: bool | None = None
    timeout_seconds: float | None = None


class MCPProbeBody(BaseModel):
    name: str | None = None
    url: str | None = None
    transport: str | None = "http"
    headers: list[MCPHeaderBody] | None = None
    command: str | None = None
    args: list[Any] | None = None
    env: list[MCPHeaderBody] | None = None
    timeout_seconds: float | None = None


def _mcp_headers(raw) -> list[dict] | None:
    if raw is None:
        return None
    return [{"name": h.name, "value": h.value or ""} for h in raw]


def _mcp_env(raw) -> list[dict] | None:
    if raw is None:
        return None
    return [{"name": e.name, "value": "" if e.value is None else e.value} for e in raw]


def _mcp_get_or_404(db: Session, user: User, server_id: int):
    from app.models import MCPServer

    server = db.get(MCPServer, server_id)
    if server is None or server.user_id != user.id:
        raise HTTPException(status_code=404, detail="MCP 服务器不存在")
    return server


# ---------- personal MCP servers（个人 Agent 设置 → MCP 接入） ----------


@router.get("/me/mcp-servers")
def list_mcp_servers(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """列出当前用户的 MCP 服务器（不返回任何 header / env 值，只返回 header_names 与 env_names）。"""
    from app.models import MCPServer
    from app.services import mcp as mcp_svc

    secret = request.app.state.settings.fernet_secret
    rows = db.scalars(select(MCPServer).where(MCPServer.user_id == user.id).order_by(MCPServer.id)).all()
    return {"servers": [mcp_svc.server_dto(row, secret) for row in rows]}


@router.post("/me/mcp-servers")
def create_mcp_server(body: MCPServerBody, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.models import MCPServer
    from app.services import mcp as mcp_svc

    settings = request.app.state.settings
    try:
        name = mcp_svc.validate_name(body.name)
        config = mcp_svc.validate_server_config(
            body.transport, body.url, _mcp_headers(body.headers), body.command, body.args, _mcp_env(body.env),
        )
        timeout_seconds = mcp_svc.validate_timeout(body.timeout_seconds)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    transport = config["transport"]
    server = MCPServer(
        user_id=user.id, name=name, transport=transport, url=config["url"],
        headers_enc=mcp_svc.encrypt_headers(config["headers"], settings.fernet_secret),
        command=config["command"],
        args=config["args"] if transport == "stdio" else None,
        env_enc=mcp_svc.encrypt_env(config["env"], settings.fernet_secret),
        enabled=bool(body.enabled) if body.enabled is not None else True,
        timeout_seconds=timeout_seconds,
    )
    db.add(server)
    db.flush()
    # 审计只记录名称 / transport / URL / command / 凭据名称，不记录 args 与 env / header 值
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="mcp.server.create",
                    detail={"server_id": server.id, "name": name, "transport": transport,
                            "url": config["url"], "command": config["command"],
                            "header_names": [h["name"] for h in config["headers"]],
                            "env_names": [e["name"] for e in config["env"]]}))
    db.commit()
    mcp_svc.invalidate(server_id=server.id)
    return mcp_svc.server_dto(server, settings.fernet_secret)


@router.put("/me/mcp-servers/{server_id}")
def update_mcp_server(server_id: int, body: MCPServerUpdateBody, request: Request,
                      user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import mcp as mcp_svc

    settings = request.app.state.settings
    server = _mcp_get_or_404(db, user, server_id)
    try:
        if body.name is not None:
            server.name = mcp_svc.validate_name(body.name)
        if body.timeout_seconds is not None:
            server.timeout_seconds = mcp_svc.validate_timeout(body.timeout_seconds)
        old_transport = server.transport or "http"
        new_transport = mcp_svc.validate_transport(body.transport) if body.transport is not None else old_transport
        # 切换传输类型时清空另一类传输的凭据与配置：
        #   http/sse → stdio：清空 headers_enc、url 置空；stdio → http/sse：清空 env_enc / command / args。
        switched = new_transport != old_transport
        if new_transport == "stdio":
            # headers 在 stdio 下始终清空（切换时直接丢弃旧值）
            merged_headers = None
            merged_url = ""
            # stdio 字段：None/省略 保留原值；新值替换
            merged_command = body.command if body.command is not None else (None if switched else server.command)
            incoming_args = None if switched else list(server.args or [])
            merged_args = body.args if body.args is not None else incoming_args
            existing_env = [] if switched else mcp_svc.decrypt_env(server.env_enc, settings.fernet_secret)
            if body.env is not None:
                merged_env_src = _mcp_merge_secret_items(
                    _mcp_env(body.env) or [], existing_env, case_insensitive_names=False,
                )
            else:
                merged_env_src = existing_env
        else:
            # http / sse：必须有 URL；从 stdio 切过来时旧 url 是空串，本次必须提供 url
            merged_url = body.url if body.url is not None else ("" if switched else server.url)
            # http ↔ sse 共用 headers，切换时保留；仅从 stdio 切回来时清空
            existing_headers = (
                [] if old_transport == "stdio"
                else mcp_svc.decrypt_headers(server.headers_enc, settings.fernet_secret)
            )
            if body.headers is not None:
                merged_headers = _mcp_merge_secret_items(
                    _mcp_headers(body.headers) or [], existing_headers, case_insensitive_names=True,
                )
            else:
                merged_headers = existing_headers
            merged_command = None
            merged_args = []
            merged_env_src = []
        config = mcp_svc.validate_server_config(
            new_transport, merged_url, merged_headers, merged_command, merged_args, merged_env_src,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc))
    server.transport = config["transport"]
    server.url = config["url"]
    server.headers_enc = mcp_svc.encrypt_headers(config["headers"], settings.fernet_secret)
    server.command = config["command"]
    server.args = config["args"] if config["transport"] == "stdio" else None
    server.env_enc = mcp_svc.encrypt_env(config["env"], settings.fernet_secret)
    if body.enabled is not None:
        server.enabled = bool(body.enabled)
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="mcp.server.update",
                    detail={"server_id": server.id, "name": server.name, "enabled": bool(server.enabled),
                            "transport": server.transport, "url": server.url, "command": server.command,
                            "header_names": mcp_svc.header_names_of(server, settings.fernet_secret),
                            "env_names": mcp_svc.env_names_of(server, settings.fernet_secret)}))
    db.commit()
    mcp_svc.invalidate(server_id=server.id)
    return mcp_svc.server_dto(server, settings.fernet_secret)


@router.delete("/me/mcp-servers/{server_id}")
def delete_mcp_server(server_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from app.services import mcp as mcp_svc

    server = _mcp_get_or_404(db, user, server_id)
    sid = server.id
    db.delete(server)
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="mcp.server.delete",
                    detail={"server_id": sid, "name": server.name}))
    db.commit()
    mcp_svc.invalidate(server_id=sid)
    return {"ok": True}


@router.post("/me/mcp-servers/{server_id}/test")
def test_mcp_server(server_id: int, request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """用已保存配置（按 transport 选择 http / sse / stdio 客户端）执行 initialize + tools/list；
    连接失败也返回 200 + ok=False，方便前端展示。"""
    from app.services import mcp as mcp_svc

    server = _mcp_get_or_404(db, user, server_id)
    result = mcp_svc.test_server(
        server, request.app.state.settings.fernet_secret,
        transport=getattr(request.app.state, "mcp_transport", None),
    )
    mcp_svc.invalidate(server_id=server.id)
    return result


@router.post("/me/mcp-servers/probe")
def probe_mcp_server(body: MCPProbeBody, request: Request, user: User = Depends(get_current_user)):
    """用临时（未保存）配置测试连接：按 transport（默认 http）校验并执行 initialize + tools/list。"""
    from app.services import mcp as mcp_svc

    return mcp_svc.probe(
        body.name or "probe", body.url or "", headers=_mcp_headers(body.headers),
        timeout_seconds=body.timeout_seconds, secret=request.app.state.settings.fernet_secret,
        transport=body.transport or "http", command=body.command, args=body.args, env=_mcp_env(body.env),
    )
