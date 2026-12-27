"""待回答问题、站内通知与 Webhook 测试（/pending-questions、/notifications*、/notify-webhook*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db, require_firm_admin
from app.db.base import local_str, utcnow
from app.models import (
    User,
)

router = APIRouter()


# ---------- pending questions ----------


@router.get("/pending-questions")
def get_pending_questions(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """当前用户的待回答问题全局提醒：草稿待答 + 目标协调者待答，按提问时间倒序（最多 50 条）。"""
    from app.services import pending_questions as pending_svc

    return pending_svc.pending_questions(db, user)


class NotificationsReadBody(BaseModel):
    ids: list[int] | None = None
    all: bool = False


# ---------- user notifications ----------


@router.get("/notifications")
def list_notifications(
    limit: int = 50,
    before_id: int | None = None,
    unread_only: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """当前用户的站内通知：按 id 倒序，支持 before_id 翻页与只看未读。"""
    from app.services import user_notifications as notify_svc

    items = notify_svc.list_for_user(db, user, limit=limit, before_id=before_id, unread_only=unread_only)
    return {"items": items, "unread": notify_svc.unread_count(db, user)}


@router.get("/notifications/unread-count")
def get_notifications_unread_count(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """顶部铃铛角标：当前用户未读通知数。"""
    from app.services import user_notifications as notify_svc

    return {"unread": notify_svc.unread_count(db, user)}


@router.post("/notifications/read")
def mark_notifications_read(
    body: NotificationsReadBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """把指定 id（或全部）的本人未读通知标记为已读。"""
    from app.services import user_notifications as notify_svc

    updated = notify_svc.mark_read(db, user, ids=body.ids, all_=body.all)
    db.commit()
    return {"updated": updated}


@router.post("/notifications/{notification_id}/dismiss")
def dismiss_notification(
    notification_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """忽略本人的某条通知；不属于当前用户时返回 ok=False。"""
    from app.services import user_notifications as notify_svc

    ok = notify_svc.dismiss(db, user, notification_id)
    db.commit()
    return {"ok": ok}


# ---------- notify webhook（接入文档页） ----------


@router.get("/notify-webhook/status")
def notify_webhook_status(request: Request, user: User = Depends(get_current_user)):
    """Webhook 是否启用、阈值、脱敏 host 与进程内最近一次成功外发时间。"""
    from app.services import notification_webhook as webhook_svc

    return webhook_svc.status(getattr(request.app.state, "settings", None))


@router.post("/notify-webhook/test")
def notify_webhook_test(
    request: Request,
    user: User = Depends(require_firm_admin),
    db: Session = Depends(get_db),
):
    """企业管理员：写一条 webhook_test 站内通知并立即尝试外发，便于验证链路。"""
    from app.services import notification_webhook as webhook_svc
    from app.services import user_notifications as notify_svc

    stamp = local_str(utcnow())
    notify_svc.emit(
        db,
        firm_id=user.firm_id,
        user_id=user.id,
        kind="webhook_test",
        title="Webhook 测试通知",
        body=f"发起人：{user.name}（{user.email}）\n时间：{stamp}",
        severity="critical",
        target_type="system",
        link_path="",
    )
    # 先提交站内通知：即使外发失败也不回滚，用户仍可在铃铛里确认站内链路。
    db.commit()
    current = webhook_svc.status(getattr(request.app.state, "settings", None))
    if not current["enabled"]:
        return {"ok": False, "enabled": False, "sent": 0, "error": "未配置 ORBIT_NOTIFY_WEBHOOK_URL"}
    try:
        sent = webhook_svc.dispatch_pending(
            session_factory=request.app.state.session_factory,
            settings=getattr(request.app.state, "settings", None),
        )
    except Exception as exc:  # noqa: BLE001 测试接口只返回摘要，不向上抛出
        detail = str(exc).strip() or exc.__class__.__name__
        return {"ok": False, "enabled": True, "sent": 0, "error": detail[:300]}
    if sent <= 0:
        return {"ok": False, "enabled": True, "sent": 0, "error": "Webhook 请求失败，请检查地址、网络与接收端日志"}
    return {"ok": True, "enabled": True, "sent": sent, "error": ""}
