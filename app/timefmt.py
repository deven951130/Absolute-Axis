"""資料庫的時間存 UTC、不帶時區；顯示前轉成伺服器所在時區（容器的 TZ）。"""
from datetime import datetime, timezone


def to_local(utc_naive: datetime) -> datetime:
    return utc_naive.replace(tzinfo=timezone.utc).astimezone()


def local_iso(utc_naive: datetime) -> str:
    """例：2026-12-22T21:05:09+08:00"""
    return to_local(utc_naive).isoformat(timespec="seconds")
