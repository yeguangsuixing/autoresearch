from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import DeclarativeBase

# 展示用固定时区：东八区。中国不实行夏令时，固定 +08:00 即可，无需 tzdata。
DISPLAY_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_local(value):
    """库里的 naive UTC 时间 -> 东八区 aware 时间（仅用于展示）。"""
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(DISPLAY_TZ)


def local_str(value):
    """naive UTC -> 'YYYY-MM-DD HH:MM:SS'（东八区）；None 原样返回。"""
    local = to_local(value)
    return local.strftime("%Y-%m-%d %H:%M:%S") if local is not None else None


class Base(DeclarativeBase):
    pass
