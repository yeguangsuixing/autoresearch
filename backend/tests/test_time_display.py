from datetime import datetime

from app.db.base import DISPLAY_TZ, local_str, to_local
from app.services.experiment_ops import _iso


def test_local_str_converts_naive_utc_to_utc8():
    # 库里存的是 naive UTC，展示统一为东八区
    assert local_str(datetime(2026, 12, 23, 2, 3, 19)) == "2026-12-23 10:03:19"
    assert local_str(None) is None


def test_to_local_crosses_day_boundary():
    dt = to_local(datetime(2026, 1, 1, 15, 30))
    assert dt is not None
    assert dt.hour == 23 and dt.minute == 30
    assert dt.utcoffset() is not None and dt.utcoffset().total_seconds() == 8 * 3600


def test_display_tz_is_utc8():
    assert DISPLAY_TZ.utcoffset(None).total_seconds() == 8 * 3600


def test_ops_iso_uses_utc8():
    assert _iso(datetime(2026, 12, 23, 2, 3, 19)) == "2026-12-23 10:03:19"
    assert _iso(None) is None
