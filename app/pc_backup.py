"""電腦備份的存放（docs/specs/pc-backup.md）：NAS_ROOT/.pc-backup/<電腦代碼>/<磁碟機>/<路徑>，和私有雲檔案分開。"""
import hashlib
import json
import os
import re
import shutil
import time

from fastapi import HTTPException

from app.config import NAS_ROOT

ROOT = os.path.join(NAS_ROOT, ".pc-backup")
RESERVE = 10 * 1024 ** 3          # 伺服器硬碟至少留這麼多，備份不能把系統塞滿
PARTS = ".parts"                  # 還沒收完的檔案；最上層只允許磁碟機代號，所以不會和備份內容撞名
PART_DAYS = 7
MTIME_TOLERANCE_NS = 2_000_000    # 不同檔案系統的時間精度不同
_TOP = re.compile(r"[A-Z]|root")  # Windows 磁碟機代號；root＝其他系統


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
    except FileNotFoundError:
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


def write_chunk(folder: str, path: str, size: int, mtime_ns: int, offset: int, sha256: str, data: bytes) -> bool:
    """接一段資料；收滿後才取代正式的備份檔。回傳這個檔案是否已完成。"""
    target = locate(folder, path)
    part = _part(folder, path, size, mtime_ns)
    if offset + len(data) > size or (size and not data):
        raise HTTPException(status_code=400, detail="資料長度不正確")
    if hashlib.sha256(data).hexdigest() != sha256:
        raise HTTPException(status_code=422, detail="資料在傳送途中損壞")
    have = _size(part)
    if have != offset:
        raise HTTPException(status_code=409, detail={"offset": have})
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
    if offset + len(data) < size:
        return False
    try:
        os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
        os.utime(part, ns=(mtime_ns, mtime_ns))
        os.replace(part, target)
    except (OSError, OverflowError) as e:
        if os.path.exists(part):
            os.remove(part)
        raise HTTPException(status_code=400, detail=f"無法存成這個檔名或路徑（{type(e).__name__}）")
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


def delete_user_devices(db, user_id: int) -> None:
    """刪除帳號時一起清掉：資料庫編號可能被新帳號重複使用，不能讓新帳號接手舊備份。"""
    from app.database import PcBackupDevice
    rows = db.query(PcBackupDevice).filter(PcBackupDevice.user_id == user_id).all()
    folders = [r.folder for r in rows]
    for r in rows:
        db.delete(r)
    db.commit()
    for folder in folders:
        shutil.rmtree(os.path.join(ROOT, folder), ignore_errors=True)
