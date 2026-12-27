"""平台 SSE 事件流（/events/stream）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

import asyncio
import json

from fastapi import APIRouter, HTTPException, Request

from app.core.deps import user_from_token
from app.core.events import bus

router = APIRouter()


# ---------- SSE ----------


@router.get("/events/stream")
async def events_stream(request: Request, token: str):
    user = user_from_token(request, token)
    if not user:
        raise HTTPException(status_code=401, detail="SSE 需要有效的登录令牌")
    if user.firm_id is None:
        raise HTTPException(status_code=403, detail="平台管理员不订阅企业事件流")
    firm_id = user.firm_id
    q = bus.subscribe(firm_id)

    async def gen():
        try:
            yield {"event": "connected", "data": json.dumps({"ok": True, "firm_id": firm_id})}
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                    yield {"event": "message", "data": json.dumps(ev, ensure_ascii=False)}
                except asyncio.TimeoutError:
                    yield {"comment": "ping"}
        finally:
            bus.unsubscribe(firm_id, q)

    from sse_starlette.sse import EventSourceResponse

    return EventSourceResponse(gen(), ping=15)
