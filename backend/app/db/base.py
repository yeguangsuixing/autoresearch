from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import DeclarativeBase

# 展示用固定时区：东八区。中国不实行夏令时，固定 +08:00 即可，无需 tzdata。
DISPLAY_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")
_DISPLAY_OFFSET = timedelta(hours=8)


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
    """naive UTC -> 'YYYY-MM-DD HH:MM:SS'（东八区）；None 原样返回。

    与 to_local(value).strftime(...) 结果一致，但直接用 f-string 格式化东八区时间：
    大列表（目标详情的 slot_history / 协调者事件每次上万次调用）下省去 strftime 的开销。
    """
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    local = value + _DISPLAY_OFFSET
    return (
        f"{local.year:04d}-{local.month:02d}-{local.day:02d} "
        f"{local.hour:02d}:{local.minute:02d}:{local.second:02d}"
    )


class Base(DeclarativeBase):
    pass
