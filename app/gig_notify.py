"""接案中樞：案件狀態改變時通知單主（規格 docs/specs/gig-notify.md）。

- 登入單主：寫一筆站內通知，單主在接案中樞「我的通知」看到。
- 訪客單主：只留一筆「待寄」紀錄（含訪客留的信箱），管理員可預覽；
  對外寄送開關 GIG_NOTIFY_EXTERNAL 預設關閉，而且目前沒有任何外部通道（寄信要老闆另外核准）。
- 通知失敗不得影響原本的 API 結果：呼叫端只會拿到 True／False，例外在這裡吞掉並記 log。
"""
import os
import re

from sqlalchemy.orm import Session

from app.database import Gig, GigNotification

KINDS = ("accepted", "rejected", "completed")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
EMAIL_MAX = 254


def valid_email(value) -> bool:
    return isinstance(value, str) and len(value) <= EMAIL_MAX and bool(EMAIL_RE.match(value))


def external_enabled() -> bool:
    """對外寄送開關。預設關閉；開啟前要老闆核准通道與通知文字（A 級）。"""
    return os.environ.get("GIG_NOTIFY_EXTERNAL", "").strip().lower() in ("1", "true", "yes", "on")


def build_message(gig: Gig, kind: str, detail: str = "") -> str:
    title = gig.title
    if kind == "accepted":
        return f"你的案件「{title}」已由 {gig.worker} 承接。"
    if kind == "rejected":
        return f"你的案件「{title}」未被承接。原因：{detail or '未提供理由'}"
    if kind == "completed":
        return f"你的案件「{title}」已標記為完成。"
    raise ValueError(f"unknown kind: {kind}")


def notify_creator(db: Session, gig: Gig, kind: str, detail: str = "") -> bool:
    """為單主建立一筆通知。成功回 True；任何錯誤都 rollback 並回 False，不往外丟。"""
    try:
        message = build_message(gig, kind, detail)
        is_guest = gig.creator == "Guest"
        if is_guest and not gig.contact_email:
            # 舊資料：訪客案件沒有信箱（只有自由文字聯絡），通知送不到，只記 log。
            _log(f"GIG_NOTIFY: gig {gig.id} guest creator has no email, notification skipped ({kind})")
            return False
        n = GigNotification(
            gig_id=gig.id,
            recipient=None if is_guest else gig.creator,
            recipient_email=gig.contact_email if is_guest else None,
            kind=kind,
            message=message,
            read=0,
            external_status="held" if is_guest else "none",
        )
        db.add(n)
        db.commit()
        if is_guest and external_enabled():
            # 目前沒有外部通道（Q1 只核准站內通知）。開關開了也只記 log，不寄任何東西。
            _log(f"GIG_NOTIFY: external delivery enabled but no channel configured; notification {n.id} held")
        return True
    except Exception as e:  # noqa: BLE001 — 通知失敗不影響主流程
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        _log(f"GIG_NOTIFY: failed to create notification for gig {getattr(gig, 'id', '?')}: {type(e).__name__}")
        return False


def _log(msg: str) -> None:
    print(f"[GIG_NOTIFY] {msg}")
