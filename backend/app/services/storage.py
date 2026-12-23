import time

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, Checkpoint, Experiment, Firm, Goal, Project, StorageAccount, User

# 说明：当前未接入真实磁盘容量/占用采集，因此 used_gb / capacity_gb / reclaimable_gb 返回 null，
# 不再使用 872 / 1000 / 690 等模拟数字。受保护量仅从数据库中的真实 Checkpoint 统计
# （对应实验 env_id 非空，排除模拟实验产生的假 Checkpoint）。
NO_DISK_COLLECTION_NOTE = (
    "未接入真实磁盘采集：used_gb / capacity_gb / reclaimable_gb 暂无真实数据（返回 null）；"
    "protected_gb 与 protected_checkpoints 来自数据库真实 Checkpoint"
    "（仅统计 env_id 非空的真实实验，已排除模拟实验）。"
)


def _account(db: Session, firm_id: int) -> StorageAccount:
    acc = db.get(StorageAccount, firm_id)
    if acc is None:
        acc = StorageAccount(firm_id=firm_id, used_gb=0.0, auto=False, locked=False, events=[])
        db.add(acc)
        db.flush()
    return acc


def _now() -> str:
    return time.strftime("%H:%M:%S")


def _append(acc: StorageAccount, text: str) -> None:
    events = list(acc.events or [])
    events.insert(0, f"{_now()} {text}")
    acc.events = events[:100]


def _real_protection(db: Session, firm_id: int) -> dict:
    """统计企业真实 Checkpoint 保护量：仅统计 env_id 非空的实验，排除模拟实验。"""
    goals = db.scalars(select(Goal).where(Goal.firm_id == firm_id)).all()
    protection = []
    total_ck = 0
    total_gb = 0.0
    total_sources = 0
    total_reuse = 0
    for g in goals:
        ck_rows = db.execute(
            select(Checkpoint, Experiment)
            .join(Experiment, Checkpoint.experiment_id == Experiment.id)
            .where(
                Experiment.goal_id == g.id,
                Experiment.env_id.isnot(None),
                Checkpoint.protected.is_(True),
            )
        ).all()
        real_warm = db.scalars(
            select(Experiment).where(
                Experiment.goal_id == g.id,
                Experiment.env_id.isnot(None),
                Experiment.warm.is_(True),
            )
        ).all()
        if not ck_rows and not real_warm:
            continue
        ck_count = len(ck_rows)
        ck_gb = sum(float(cp.size_mb or 0) for cp, _exp in ck_rows) / 1024.0
        sources = len({exp.id for _cp, exp in ck_rows})
        total_ck += ck_count
        total_gb += ck_gb
        total_sources += sources
        total_reuse += len(real_warm)
        protection.append({
            "goal_id": g.id, "goal_name": g.name,
            "project_name": g.project.name if g.project else "",
            "protected_sources": sources, "reuse_count": len(real_warm),
            "protected_checkpoints": ck_count, "protected_gb": round(ck_gb, 3),
        })
    return {
        "protected_checkpoints": total_ck,
        "protected_gb": round(total_gb, 3),
        "protected_sources": total_sources,
        "reuse_count": total_reuse,
        "protection": protection,
    }


def storage_view(db: Session, user: User) -> dict:
    if user.firm_id is None:
        raise HTTPException(status_code=403, detail="平台管理员无企业存储")
    acc = _account(db, user.firm_id)
    stats = _real_protection(db, user.firm_id)
    return {
        "firm_id": user.firm_id,
        "capacity_gb": None,
        "used_gb": None,
        "reclaimable_gb": None,
        "protected_gb": stats["protected_gb"],
        "auto": bool(acc.auto), "locked": bool(acc.locked), "events": list(acc.events or []),
        "can_manage": user.role == "firm_admin",
        "protected_checkpoints": stats["protected_checkpoints"],
        "protected_sources": stats["protected_sources"],
        "reuse_count": stats["reuse_count"],
        "protection": stats["protection"],
        "policy": {"trigger_percent": 85, "target_percent": 70, "capacity_gb": None},
        "simulated": False,
        "note": NO_DISK_COLLECTION_NOTE,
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
    elif action in ("grow", "cleanup"):
        raise HTTPException(status_code=501, detail="未接入真实存储管理，无法执行扩容/清理操作")
    else:
        raise HTTPException(status_code=422, detail="未知存储操作")
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action=f"storage.{action}", detail={"auto": acc.auto, "locked": acc.locked}))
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
        stats = _real_protection(db, f.id)
        admin = next((u for u in users if u.role == "firm_admin"), None)
        out.append({
            "id": f.id, "name": f.name, "member_count": len(users), "project_count": len(projects),
            "admin_name": admin.name if admin else "", "admin_email": admin.email if admin else "",
            "used_gb": None, "capacity_gb": None,
            "protected_gb": stats["protected_gb"], "protected_checkpoints": stats["protected_checkpoints"],
            "auto": acc.auto, "locked": acc.locked,
            "simulated": False, "note": NO_DISK_COLLECTION_NOTE,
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
    db.add(StorageAccount(firm_id=firm.id, used_gb=0.0, auto=False, locked=False, events=[]))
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
