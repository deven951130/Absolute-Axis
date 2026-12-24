"""勒索鎖：短時間內大量刪除、覆蓋或改副檔名時，鎖住那個帳號的寫入並告警；管理員確認後解除。

看得到的只有經過網站與 WebDAV 的變更；SMB、NFS 直接寫硬碟的看不到，那邊靠快照。
"""
import os
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException

from app.features import get_setting, set_setting
from app.notify import notify
from app.utils import log_event

WINDOW = 300                      # 5 分鐘
SUSPICIOUS = 20                   # 20 個可疑變更就到上限
EVERYONE = "*"
MAGIC = {".jpg": b"\xff\xd8", ".jpeg": b"\xff\xd8", ".png": b"\x89PNG", ".gif": b"GIF8", ".pdf": b"%PDF", ".zip": b"PK", ".docx": b"PK", ".xlsx": b"PK", ".pptx": b"PK"}
_events = defaultdict(deque)
_lock = threading.Lock()


def config() -> dict:
    return {"enabled": True, "limit": 300, **(get_setting("write_guard", {}) or {})}


def locks() -> dict:
    return get_setting("write_locks", {}) or {}


def check(username: str) -> None:
    held = locks()
    if EVERYONE in held:
        raise HTTPException(status_code=423, detail="私有雲目前是唯讀模式，請聯絡管理員")
    if username in held:
        raise HTTPException(status_code=423, detail="偵測到大量檔案變更，這個帳號的寫入已暫停，請聯絡管理員確認")


def lock(username: str, reason: str) -> None:
    with _lock:
        held = locks()
        if username in held:
            return
        held[username] = {"at": time.time(), "reason": reason}
        set_setting("write_locks", held)
    log_event(username if username != EVERYONE else "system", "SECURITY: Cloud writes locked")
    notify("critical", "私有雲已改成唯讀" if username == EVERYONE else f"已暫停「{username}」的寫入", reason, "security")


def unlock(username: str) -> bool:
    with _lock:
        held = locks()
        found = held.pop(username, None)
        set_setting("write_locks", held)
        _events.pop(username, None)
    return bool(found)


def rename_user(old: str, new: str = None) -> None:
    with _lock:
        held = locks()
        if old in held:
            entry = held.pop(old)
            if new:
                held[new] = entry
            set_setting("write_locks", held)


def broken(old: str, new: str, name: str) -> bool:
    """原本是正常的圖片或文件，換上來的內容卻不是：加密後的檔案就是這樣。"""
    want = MAGIC.get(os.path.splitext(name)[1].lower())
    if not want:
        return False
    try:
        with open(old, "rb") as a, open(new, "rb") as b:
            return a.read(len(want)) == want and b.read(len(want)) != want
    except OSError:
        return False


def odd_rename(old: str, new: str) -> bool:
    """改成不認得的副檔名（報告.docx → 報告.docx.locked）。"""
    from app import storage
    a, b = os.path.splitext(old)[1].lower(), os.path.splitext(new)[1].lower()
    return a != b and bool(a) and storage.kind_of(old) != "other" and storage.kind_of(new) == "other"


def note(username: str, suspicious: bool = False) -> None:
    """記一次會讓原內容消失的變更。"""
    cfg = config()
    if not cfg["enabled"]:
        return
    now = time.time()
    with _lock:
        q = _events[username]
        q.append((now, suspicious))
        while q and q[0][0] < now - WINDOW:
            q.popleft()
        total, odd = len(q), sum(1 for _, s in q if s)
    if odd >= SUSPICIOUS or total >= cfg["limit"]:
        lock(username, f"5 分鐘內有 {total} 個檔案被刪除、覆蓋或改名" + (f"，其中 {odd} 個疑似被加密" if odd else "") + "。請先確認那台電腦是否中毒，再到 NAS 管理的「安全」解除。")
