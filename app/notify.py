"""通知：站內通知一定會存；外部推播由 SENDERS 登記（沒有設定就只留在站內）。"""
import threading
from datetime import datetime, timedelta

from app.database import Notice, SessionLocal

LEVELS = ("info", "warn", "critical")
KEEP_DAYS = 90
SENDERS = []   # fn(level, title, body)；失敗自己處理，不能丟例外


def notify(level: str, title: str, body: str = "", source: str = "system", key: str = None, cooldown_min: int = 0) -> bool:
    """key＋cooldown_min：同一件事在這段時間內只通知一次。回傳有沒有真的發出。"""
    assert level in LEVELS, level
    now = datetime.utcnow()
    db = SessionLocal()
    try:
        if key and cooldown_min and db.query(Notice.id).filter(
                Notice.key == key, Notice.created_at > now - timedelta(minutes=cooldown_min)).first():
            return False
        db.add(Notice(level=level, title=title[:200], body=body[:2000], source=source, key=key, created_at=now))
        db.query(Notice).filter(Notice.created_at < now - timedelta(days=KEEP_DAYS)).delete()
        db.commit()
    finally:
        db.close()
    if SENDERS:  # 外部服務可能很慢，不擋住呼叫的人
        threading.Thread(target=lambda: [s(level, title, body) for s in SENDERS], daemon=True).start()
    return True
