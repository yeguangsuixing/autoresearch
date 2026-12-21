import time

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditLog, Checkpoint, Experiment, Firm, Goal, Project, StorageAccount, User
from app.services.sim import warm

BASE_PROTECTED_GB = 690.0
CAPACITY_GB = 1000.0


def _account(db: Session, firm_id: int) -> StorageAccount:
    acc = db.get(StorageAccount, firm_id)
    if acc is None:
        acc = StorageAccount(firm_id=firm_id, used_gb=872.0, auto=False, locked=False, events=[])
        db.add(acc)
        db.flush()
    return acc


def _now() -> str:
    return time.strftime("%H:%M:%S")


def _append(acc: StorageAccount, text: str) -> None:
    events = list(acc.events or [])
    events.insert(0, f"{_now()} {text}")
    acc.events = events[:100]


def _maybe_cleanup(acc: StorageAccount) -> None:
    if acc.auto and acc.used_gb >= 850:
        if acc.locked:
            _append(acc, "已锁定，跳过自动回收")
        else:
            freed = acc.used_gb - 700
            acc.used_gb = 700.0
            _append(acc, f"已自动回收 {freed:g} GB（水位 85% → 目标 70%）")


def storage_view(db: Session, user: User) -> dict:
    if user.firm_id is None:
        raise HTTPException(status_code=403, detail="平台管理员无企业存储")
    acc = _account(db, user.firm_id)
    goals = db.scalars(select(Goal).where(Goal.firm_id == user.firm_id)).all()
    protected_sources = 0
    reuse_used = 0
    protection = []
    for g in goals:
        exps = db.scalars(select(Experiment).where(Experiment.goal_id == g.id)).all()
        by_serial = {e.serial: e for e in exps}
        used = [e for e in exps if warm(g, e, by_serial)]
        reuse_used += len(used)
        sources = sorted({e.parent for e in used})
        protected_sources += len(sources)
        if used:
            protection.append({
                "goal_id": g.id, "goal_name": g.name, "project_name": g.project.name,
                "protected_sources": len(sources), "reuse_count": len(used),
            })
    protected_ck = db.scalar(select(func.count(Checkpoint.id)).join(Experiment, Checkpoint.experiment_id == Experiment.id).join(Goal, Experiment.goal_id == Goal.id).where(Goal.firm_id == user.firm_id, Checkpoint.protected.is_(True))) or 0
    reclaimable = max(0.0, acc.used_gb - BASE_PROTECTED_GB)
    return {
        "firm_id": user.firm_id, "capacity_gb": CAPACITY_GB, "used_gb": round(acc.used_gb, 1),
        "reclaimable_gb": round(reclaimable, 1), "protected_gb": min(BASE_PROTECTED_GB, acc.used_gb),
        "auto": bool(acc.auto), "locked": bool(acc.locked), "events": list(acc.events or []),
        "can_manage": user.role == "firm_admin",
        "protected_checkpoints": protected_ck, "protected_sources": protected_sources, "reuse_count": reuse_used,
        "protection": protection,
        "policy": {"trigger_percent": 85, "target_percent": 70, "capacity_gb": CAPACITY_GB},
    }


def perform_action(db: Session, user: User, action: str) -> dict:
    if user.firm_id is None or user.role != "firm_admin":
        raise HTTPException(status_code=403, detail="需要企业管理员权限")
    acc = _account(db, user.firm_id)
    if action == "toggle_lock":
        acc.locked = not acc.locked
        _append(acc, "已锁定中间文件" if acc.locked else "已解除中间文件锁定")
    elif action == "toggle_auto":
        acc.auto = not acc.auto
        _append(acc, "启用自动清理" if acc.auto else "关闭自动清理")
        _maybe_cleanup(acc)
    elif action == "grow":
        acc.used_gb = min(CAPACITY_GB, acc.used_gb + 80)
        _append(acc, "模拟新增 80 GB 数据")
        _maybe_cleanup(acc)
    elif action == "cleanup":
        if acc.locked:
            _append(acc, "手动清理跳过：中间文件已锁定")
        elif acc.used_gb > 700:
            freed = acc.used_gb - 700
            acc.used_gb = 700.0
            _append(acc, f"手动回收 {freed:g} GB（保留受保护成果）")
        else:
            _append(acc, "当前无需回收")
    else:
        raise HTTPException(status_code=422, detail="未知存储操作")
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action=f"storage.{action}", detail={"used_gb": acc.used_gb, "auto": acc.auto, "locked": acc.locked}))
    db.commit()
    db.refresh(acc)
    return storage_view(db, user)


def list_firms(db: Session, user: User) -> list[dict]:
    if user.role != "platform_admin":
        raise HTTPException(status_code=403, detail="需要平台管理员权限")
    firms = db.scalars(select(Firm).order_by(Firm.id)).all()
    out = []
    for f in firms:
        users = db.scalars(select(User).where(User.firm_id == f.id)).all()
        projects = db.scalars(select(Project).where(Project.firm_id == f.id)).all()
        acc = _account(db, f.id)
        admin = next((u for u in users if u.role == "firm_admin"), None)
        out.append({
            "id": f.id, "name": f.name, "member_count": len(users), "project_count": len(projects),
            "admin_name": admin.name if admin else "", "admin_email": admin.email if admin else "",
            "used_gb": acc.used_gb, "auto": acc.auto, "locked": acc.locked,
        })
    return out


def create_firm(db: Session, user: User, payload: dict) -> dict:
    if user.role != "platform_admin":
        raise HTTPException(status_code=403, detail="需要平台管理员权限")
    name = str(payload.get("name", "")).strip()
    admin_name = str(payload.get("admin_name", "")).strip()
    admin_email = str(payload.get("admin_email", "")).strip().lower()
    password = str(payload.get("password", "orbit123"))
    if not name or not admin_name or not admin_email:
        raise HTTPException(status_code=422, detail="企业名称、管理员姓名和邮箱不能为空")
    if db.scalar(select(User).where(User.email == admin_email)):
        raise HTTPException(status_code=409, detail="管理员邮箱已存在")
    from app.core.security import hash_password

    firm = Firm(name=name)
    db.add(firm)
    db.flush()
    admin = User(firm_id=firm.id, name=admin_name, email=admin_email, password_hash=hash_password(password), role="firm_admin")
    db.add(admin)
    db.add(StorageAccount(firm_id=firm.id, used_gb=0, auto=False, locked=False, events=[]))
    db.add(AuditLog(firm_id=None, user_id=user.id, action="firm.create", detail={"firm_id": firm.id, "name": name}))
    db.commit()
    return {"id": firm.id, "name": firm.name, "admin_name": admin.name, "admin_email": admin.email}


def list_users(db: Session, user: User) -> list[dict]:
    if user.role == "platform_admin":
        users = db.scalars(select(User).order_by(User.id)).all()
    elif user.role == "firm_admin":
        users = db.scalars(select(User).where(User.firm_id == user.firm_id).order_by(User.id)).all()
    else:
        raise HTTPException(status_code=403, detail="需要管理员权限")
    firms = {f.id: f.name for f in db.scalars(select(Firm)).all()}
    return [{
        "id": u.id, "name": u.name, "email": u.email, "role": u.role,
        "firm_id": u.firm_id, "firm_name": firms.get(u.firm_id, "平台"),
        "is_active": u.is_active, "is_admin": u.role in ("firm_admin", "platform_admin"),
    } for u in users]


def create_user(db: Session, user: User, payload: dict) -> dict:
    if user.role not in ("platform_admin", "firm_admin"):
        raise HTTPException(status_code=403, detail="需要管理员权限")
    name = str(payload.get("name", "")).strip()
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", "orbit123"))
    if not name or not email:
        raise HTTPException(status_code=422, detail="姓名和邮箱不能为空")
    if "@" not in email:
        raise HTTPException(status_code=422, detail="邮箱格式错误")
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=409, detail="邮箱已存在")
    if user.role == "platform_admin":
        firm_id = payload.get("firm_id")
        if firm_id is None:
            raise HTTPException(status_code=422, detail="请选择所属企业")
        if not db.get(Firm, int(firm_id)):
            raise HTTPException(status_code=404, detail="企业不存在")
        role = payload.get("role", "member")
        if role not in ("member", "firm_admin"):
            raise HTTPException(status_code=422, detail="角色不合法")
    else:
        firm_id = user.firm_id
        role = "member"
    from app.core.security import hash_password

    new_user = User(firm_id=int(firm_id), name=name, email=email, password_hash=hash_password(password), role=role)
    db.add(new_user)
    db.flush()
    db.add(AuditLog(firm_id=int(firm_id), user_id=user.id, action="user.create", detail={"user_id": new_user.id, "role": role}))
    db.commit()
    return {"id": new_user.id, "name": new_user.name, "email": new_user.email, "role": new_user.role, "firm_id": new_user.firm_id}
