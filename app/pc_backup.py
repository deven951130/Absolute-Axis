"""電腦備份的存放（docs/specs/pc-backup.md）：NAS_ROOT/.pc-backup/<電腦代碼>/<磁碟機>/<路徑>，和私有雲檔案分開。"""
import hashlib
import json
import os
import re
import shutil
import threading
import time

from fastapi import HTTPException

from app.config import NAS_ROOT
from app.utils import get_dir_size, safe_path

ROOT = os.path.join(NAS_ROOT, ".pc-backup")
RESERVE = 10 * 1024 ** 3          # 伺服器硬碟至少留這麼多，備份不能把系統塞滿
QUOTA_FULL = "超過你的雲端容量"
PARTS = ".parts"                  # 還沒收完的檔案；最上層只允許磁碟機代號，所以不會和備份內容撞名
PART_DAYS = 7
MTIME_TOLERANCE_NS = 2_000_000    # 不同檔案系統的時間精度不同
_TOP = re.compile(r"[A-Z]|root")  # Windows 磁碟機代號；root＝其他系統


# 每台電腦的備份用量。檔案可能有幾十萬個，不能每傳一段就重數一次：寫入時累加，每隔一段時間才重數
USAGE_TTL = 600
_usage = {}         # folder → [bytes, 上次重數的時間]
_cloud = {}         # 帳號 → (私有雲用量, 時間)
_usage_lock = threading.Lock()


def _count(d: str) -> int:
    total = 0
    for base, _, names in os.walk(d):
        for n in names:
            try:
                total += os.lstat(os.path.join(base, n)).st_size
            except OSError:
                pass
    return total


def usage(folder: str) -> int:
    with _usage_lock:
        u = _usage.get(folder)
        if not u or time.time() - u[1] > USAGE_TTL:
            u = _usage[folder] = [_count(os.path.join(ROOT, folder)), time.time()]
        return max(0, u[0])


def _add_usage(folder: str, n: int) -> None:
    with _usage_lock:
        if folder in _usage:
            _usage[folder][0] += n


def backups_used(db, user_id: int) -> int:
    from app.database import PcBackupDevice
    return sum(usage(f) for f, in db.query(PcBackupDevice.folder).filter(PcBackupDevice.user_id == user_id))


def quota_left(db, owner) -> int:
    """個人雲端配額還剩多少（私有雲檔案＋所有電腦備份一起算）。私有雲用量最多晚一分鐘更新。"""
    size, at = _cloud.get(owner.username, (0, 0))
    if time.time() - at > 60:
        size = get_dir_size(safe_path("", owner.username))
        _cloud[owner.username] = (size, time.time())
    return owner.quota_bytes - size - backups_used(db, owner.id)


def growth(folder: str, path: str, size: int, offset: int) -> int:
    """這個檔案傳完之後會多占多少：還沒傳的部分，扣掉會被取代的舊檔。"""
    return size - offset - _size(locate(folder, path))


def split_path(path: str) -> list[str]:
    """檢查備份路徑並拆開；不合規則一律 400。"""
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        raise HTTPException(status_code=400, detail="檔名有無法辨識的字元")
    parts = path.split("/")
    if (not _TOP.fullmatch(parts[0]) or len(path) > 4000
            or any(p in ("", ".", "..") or "\\" in p or "\0" in p for p in parts)):
        raise HTTPException(status_code=400, detail="備份路徑不正確")
    return parts


def locate(folder: str, path: str) -> str:
    """備份檔在伺服器上的實際位置。folder 是程式產生的代碼，不接受使用者輸入。"""
    base = os.path.realpath(os.path.join(ROOT, folder))
    p = os.path.realpath(os.path.join(base, *split_path(path)))
    try:
        inside = os.path.commonpath([base, p]) == base
    except ValueError:
        inside = False
    if not inside:
        raise HTTPException(status_code=400, detail="備份路徑不正確")
    return p


def _part(folder: str, path: str, size: int, mtime_ns: int) -> str:
    """同一個檔案的同一個內容（路徑＋大小＋時間）對應同一份半成品，所以可以續傳。"""
    key = hashlib.sha256(json.dumps([path, size, mtime_ns]).encode()).hexdigest()
    return os.path.join(ROOT, folder, PARTS, key)


def _size(p: str) -> int:
    try:
        return os.path.getsize(p)
    except OSError:      # 還沒有，或名稱太長（存檔時會回報原因）
        return 0


def resume_offset(folder: str, path: str, size: int, mtime_ns: int):
    """要從哪裡開始傳；已經備份過、沒有變更時回傳 None。"""
    try:
        st = os.stat(locate(folder, path))
        if st.st_size == size and abs(st.st_mtime_ns - mtime_ns) <= MTIME_TOLERANCE_NS:
            return None
    except OSError:      # 還沒有這個檔案，或名稱太長（上傳時會回報原因）
        pass
    part = _part(folder, path, size, mtime_ns)
    have = _size(part)
    if have >= size > 0:     # 收滿了卻沒換成正式檔（剛好在那一刻斷電）：重傳
        os.remove(part)
        return 0
    return have


def write_chunk(folder: str, path: str, size: int, mtime_ns: int, offset: int, sha256: str, data: bytes, left: int) -> bool:
    """接一段資料；收滿後才取代正式的備份檔。回傳這個檔案是否已完成。left＝配額還剩多少。"""
    target = locate(folder, path)
    part = _part(folder, path, size, mtime_ns)
    if offset + len(data) > size or (size and not data):
        raise HTTPException(status_code=400, detail="資料長度不正確")
    if hashlib.sha256(data).hexdigest() != sha256:
        raise HTTPException(status_code=422, detail="資料在傳送途中損壞")
    have = _size(part)
    if have != offset:
        raise HTTPException(status_code=409, detail={"offset": have})
    if growth(folder, path, size, offset) > max(0, left):
        raise HTTPException(status_code=400, detail=QUOTA_FULL)
    os.makedirs(os.path.dirname(part), mode=0o700, exist_ok=True)
    if shutil.disk_usage(ROOT).free < size - offset + RESERVE:
        raise HTTPException(status_code=507, detail="伺服器硬碟空間不足，備份已停止")
    try:
        with open(part, "ab") as f:
            f.write(data)
    except OSError:
        # 只寫進一部分時退回原本長度，下次才能從正確的位置接續
        if os.path.exists(part):
            os.truncate(part, offset)
        raise HTTPException(status_code=507, detail="伺服器寫入失敗，備份已停止")
    _add_usage(folder, len(data))
    if offset + len(data) < size:
        return False
    replaced = _size(target)
    try:
        os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
        os.utime(part, ns=(mtime_ns, mtime_ns))
        os.replace(part, target)
    except (OSError, OverflowError) as e:
        if os.path.exists(part):
            os.remove(part)
        _add_usage(folder, -size)
        raise HTTPException(status_code=400, detail=f"無法存成這個檔名或路徑（{type(e).__name__}）")
    _add_usage(folder, -replaced)
    return True


def listing(folder: str, path: str) -> list[dict]:
    p = locate(folder, path) if path else os.path.join(ROOT, folder)
    if not os.path.isdir(p):
        if not path:
            return []    # 還沒備份過
        raise HTTPException(status_code=404, detail="找不到這個資料夾")
    items = []
    with os.scandir(p) as it:
        for e in it:
            if not path and e.name == PARTS:
                continue
            st = e.stat(follow_symlinks=False)
            is_dir = e.is_dir(follow_symlinks=False)
            items.append({"name": e.name, "is_dir": is_dir, "size": 0 if is_dir else st.st_size, "mtime": st.st_mtime})
    return sorted(items, key=lambda x: (not x["is_dir"], x["name"].lower()))


def clean_parts(folder: str) -> None:
    """清掉放太久的半成品（檔案後來又改過，不會再續傳）。"""
    d = os.path.join(ROOT, folder, PARTS)
    limit = time.time() - PART_DAYS * 86400
    for name in os.listdir(d) if os.path.isdir(d) else []:
        p = os.path.join(d, name)
        if os.path.getmtime(p) < limit:
            os.remove(p)
            _usage.pop(folder, None)


def delete(folder: str, path: str) -> None:
    """永久刪除備份裡的一個檔案或資料夾；path 空白＝整台電腦。"""
    p = locate(folder, path) if path else os.path.join(ROOT, folder)
    if path and not os.path.lexists(p):
        raise HTTPException(status_code=404, detail="找不到檔案")
    try:
        if os.path.isdir(p):
            shutil.rmtree(p)
        elif os.path.exists(p):
            os.remove(p)
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"沒有完全刪除（{type(e).__name__}），請再試一次")
    finally:
        _usage.pop(folder, None)


def sign_out_all(db, user_id: int) -> None:
    """改密碼時呼叫（通常是懷疑外洩）：所有電腦的金鑰作廢，要用新密碼重新登入。由呼叫的人 commit。"""
    from app.database import PcBackupDevice
    db.query(PcBackupDevice).filter(PcBackupDevice.user_id == user_id).update({"key_hash": None})


def delete_user_devices(db, user_id: int) -> None:
    """刪除帳號時一起清掉：資料庫編號可能被新帳號重複使用，不能讓新帳號接手舊備份。"""
    from app.database import PcBackupDevice
    rows = db.query(PcBackupDevice).filter(PcBackupDevice.user_id == user_id).all()
    folders = [r.folder for r in rows]
    for r in rows:
        db.delete(r)
    db.commit()
    for folder in folders:
        _usage.pop(folder, None)
        shutil.rmtree(os.path.join(ROOT, folder), ignore_errors=True)
