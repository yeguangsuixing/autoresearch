"""登录安全：登录失败锁定与密码复杂度策略。

- 登录失败锁定：同一账号连续失败 ``MAX_FAILED_LOGINS`` 次后锁定 ``LOCKOUT_SECONDS`` 秒；
  锁定期内直接拒绝（不校验密码，避免继续消耗哈希计算与被试探）；
  成功登录或锁定过期后计数清零。计数与截止时间持久化在 ``users`` 表，
  服务重启不丢失；demo 快捷登录同样计入。
- 密码复杂度：长度 8–64，至少包含字母与数字（默认策略，常量集中在此便于以后做成系统设置）。
"""

from __future__ import annotations

from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models import AuditLog, User

# 连续失败 5 次锁定 15 分钟（对单人暴力试探足够慢，对真实用户误输足够宽容）
MAX_FAILED_LOGINS = 5
LOCKOUT_SECONDS = 15 * 60


def _locked_until(user: User):
    """读取锁定截止时间；列缺失（旧库补列前）按未锁定处理。"""
    return getattr(user, "locked_until", None)


def ensure_not_locked(user: User) -> None:
    """登录前检查锁定状态；锁定期内抛 423。锁定已过期时顺手清零计数。"""
    until = _locked_until(user)
    if until is None:
        return
    if utcnow() < until:
        remaining = int((until - utcnow()).total_seconds() // 60) + 1
        raise HTTPException(status_code=423, detail=f"失败次数过多，账号已临时锁定，请约 {remaining} 分钟后再试")
    # 锁定过期：清零（持久化由调用方事务提交）
    user.failed_login_count = 0
    user.locked_until = None


def record_failed_login(db: Session, user: User) -> None:
    """记录一次登录失败；达到阈值时设置锁定截止时间并写审计。"""
    count = int(getattr(user, "failed_login_count", 0) or 0) + 1
    user.failed_login_count = count
    if count >= MAX_FAILED_LOGINS:
        user.locked_until = utcnow() + timedelta(seconds=LOCKOUT_SECONDS)
        db.add(AuditLog(
            firm_id=user.firm_id, user_id=user.id, action="user.login_locked",
            detail={"user_id": user.id, "failed_count": count, "lockout_seconds": LOCKOUT_SECONDS},
        ))
    db.commit()


def record_successful_login(db: Session, user: User) -> None:
    """成功登录：清零失败计数、解除锁定并记录最后登录时间。"""
    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = utcnow()
    db.commit()


# ---------------------------------------------------------------- 密码复杂度
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 64


def password_policy_error(password: str) -> str:
    """密码复杂度校验；返回错误文本，空串表示通过。

    要求：长度 8–64，且同时包含字母与数字。旧策略仅限长度 6–64；
    历史密码不强制升级，仅在设置/修改/重置时校验新密码。
    """
    text = str(password or "")
    if len(text) < PASSWORD_MIN_LENGTH:
        return f"密码至少 {PASSWORD_MIN_LENGTH} 位"
    if len(text) > PASSWORD_MAX_LENGTH:
        return f"密码不能超过 {PASSWORD_MAX_LENGTH} 位"
    has_letter = any(c.isalpha() for c in text)
    has_digit = any(c.isdigit() for c in text)
    if not has_letter or not has_digit:
        return "密码需同时包含字母和数字"
    return ""


def generate_temp_password() -> str:
    """生成一次性临时密码：保证符合复杂度策略（字母 + 数字，12 位）。"""
    import secrets
    import string

    alphabet = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(12))
        if any(c.isalpha() for c in pw) and any(c.isdigit() for c in pw):
            return pw
