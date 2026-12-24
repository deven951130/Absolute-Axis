"""備份：把資料庫、設定檔與（可選）私有雲檔案打包成一個 zip，附每個檔案的 SHA-256，可驗證、可還原到測試資料夾。

- 存放位置只能由 .env 決定（AXIS_BACKUP_DIR、AXIS_BACKUP_DIR_2），網頁不能指定路徑。
- 不含 .env：密鑰要另外保管。還原只寫到新的測試資料夾，永遠不覆蓋線上資料。
"""
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile
from datetime import datetime

from app.config import BASE_PATH, NAS_ROOT
from app.database import BackupRun, SessionLocal
from app.features import get_setting
from app.notify import notify

BACKUP_DIR = os.path.abspath(os.getenv("AXIS_BACKUP_DIR") or os.path.join(BASE_PATH, "backups"))
SECOND_DIR = os.path.abspath(os.environ["AXIS_BACKUP_DIR_2"]) if os.getenv("AXIS_BACKUP_DIR_2") else None
DB_FILE = os.path.join(BASE_PATH, "axis.db")
# github-config.json 裡有 token，不放進備份
CONFIG_FILES = ("announcements.json", "project-goals.json", "github-repos.json", "notion-project-map.json", "minecraft-info.json")
SKIP_DIRS = {".uploads", ".thumbs", ".snapshots"}   # 可以重新產生的暫存；快照本身已是另一種備份
MIN_FREE = 512 * 1024 * 1024                        # 備份完至少要剩這麼多空間
DEFAULTS = {"include_nas": False, "keep": 7}

_lock = threading.Lock()
progress = {"running": False, "done": 0, "total": 0, "stage": ""}


class BackupError(Exception):
    pass


def settings() -> dict:
    return {**DEFAULTS, **(get_setting("backup", {}) or {})}


def _sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _snapshot_db(dst: str):
    """用 SQLite 的線上備份 API：服務不用停，也不會抓到寫一半的資料庫。"""
    src, out = sqlite3.connect(DB_FILE), sqlite3.connect(dst)
    try:
        src.backup(out)
    finally:
        out.close()
        src.close()


def _nas_files():
    for root, dirs, files in os.walk(NAS_ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not os.path.islink(os.path.join(root, d))
                   and os.path.abspath(os.path.join(root, d)) not in (BACKUP_DIR, SECOND_DIR)]
        for name in files:
            p = os.path.join(root, name)
            if os.path.isfile(p) and not os.path.islink(p):
                yield p, "nas/" + os.path.relpath(p, NAS_ROOT).replace(os.sep, "/")


def _write_zip(part: str, include_nas: bool) -> tuple[int, int]:
    manifest, skipped = {}, 0
    with tempfile.TemporaryDirectory(dir=BACKUP_DIR, prefix=".tmp-") as tmp:
        db_copy = os.path.join(tmp, "axis.db")
        progress["stage"] = "資料庫"
        _snapshot_db(db_copy)
        items = [(db_copy, "axis.db")]
        items += [(p, f"config/{n}") for n in CONFIG_FILES if os.path.isfile(p := os.path.join(BASE_PATH, "app", n))]
        if include_nas:
            items += list(_nas_files())
        need = sum(os.path.getsize(p) for p, _ in items if os.path.exists(p))
        free = shutil.disk_usage(BACKUP_DIR).free
        if free - need < MIN_FREE:
            raise BackupError(f"備份磁碟空間不足：需要約 {need // 2**20} MB，只剩 {free // 2**20} MB")
        progress.update(total=need, done=0, stage="打包")
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, allowZip64=True, compresslevel=1) as z:
            for path, arc in items:
                try:
                    f = open(path, "rb")
                except OSError:      # 打包途中被刪掉或讀不到：記下來，不讓整份備份失敗
                    skipped += 1
                    continue
                h = hashlib.sha256()
                info = zipfile.ZipInfo.from_file(path, arc, strict_timestamps=False)
                info.compress_type = zipfile.ZIP_DEFLATED
                with f, z.open(info, "w", force_zip64=True) as out:
                    while chunk := f.read(1 << 20):
                        h.update(chunk)
                        out.write(chunk)
                        progress["done"] += len(chunk)
                manifest[arc] = h.hexdigest()
            z.writestr("manifest.json", json.dumps({"created": datetime.now().astimezone().isoformat(), "include_nas": include_nas,
                                                    "files": manifest}, ensure_ascii=False))
    return len(manifest), skipped


def verify_file(path: str) -> int:
    """逐檔核對 SHA-256，並檢查裡面的資料庫；有問題丟 BackupError，正常回傳檔案數。"""
    try:
        with zipfile.ZipFile(path) as z:
            files = json.loads(z.read("manifest.json"))["files"]
            for arc, want in files.items():
                h = hashlib.sha256()
                with z.open(arc) as f:
                    while chunk := f.read(1 << 20):
                        h.update(chunk)
                if h.hexdigest() != want:
                    raise BackupError(f"檔案內容不符：{arc}")
            with tempfile.TemporaryDirectory(dir=os.path.dirname(path), prefix=".tmp-") as tmp:
                _check_db(z.extract("axis.db", tmp))
            return len(files)
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as e:
        raise BackupError(f"備份檔損壞：{type(e).__name__}")


def _check_db(path: str):
    con = sqlite3.connect(path)
    try:
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or not con.execute("SELECT count(*) FROM users").fetchone():
            raise BackupError("備份裡的資料庫檢查不通過")
    except sqlite3.DatabaseError:
        raise BackupError("備份裡的資料庫打不開")
    finally:
        con.close()


def _update(run_id: int, **values):
    db = SessionLocal()
    try:
        db.query(BackupRun).filter(BackupRun.id == run_id).update(values)
        db.commit()
    finally:
        db.close()


def run_backup(by: str = "system", include_nas: bool = None) -> str:
    """做一份備份、驗證、複製第二份、清掉超過保留數的舊檔；回傳檔名，失敗丟 BackupError。"""
    if not _lock.acquire(blocking=False):
        raise BackupError("已經有一份備份在進行中")
    cfg = settings()
    include_nas = cfg["include_nas"] if include_nas is None else include_nas
    progress.update(running=True, done=0, total=0, stage="準備")
    db = SessionLocal()
    row = BackupRun(created_by=by, include_nas=int(include_nas))
    db.add(row)
    db.commit()
    run_id = row.id
    db.close()
    part = None
    try:
        os.makedirs(BACKUP_DIR, mode=0o700, exist_ok=True)
        name = f"axis-{datetime.now():%Y%m%d-%H%M%S}-{run_id}.zip"
        final, part = os.path.join(BACKUP_DIR, name), os.path.join(BACKUP_DIR, name + ".part")
        count, skipped = _write_zip(part, include_nas)
        os.chmod(part, 0o600)   # 裡面有帳號雜湊，只有服務自己讀得到
        progress["stage"] = "驗證"
        verify_file(part)
        os.replace(part, final)
        second = _copy_second(final, name)
        now = datetime.utcnow()
        _update(run_id, status="ok", finished_at=now, file=name, size=os.path.getsize(final), files=count, sha256=_sha(final),
                second_ok=second, verified_at=now, verify_ok=1, message=f"略過 {skipped} 個讀不到的檔案" if skipped else None)
        _prune(cfg["keep"])
        if second == 0:
            notify("warn", "第二份備份沒有寫成功", "主要備份正常，請檢查第二個備份位置。", "backup")
        return name
    except Exception as e:
        msg = str(e) if isinstance(e, BackupError) else f"{type(e).__name__}"
        print(f"[BACKUP] failed: {e!r}")
        _update(run_id, status="failed", finished_at=datetime.utcnow(), message=msg)
        notify("critical", "備份失敗", msg, "backup")
        raise BackupError(msg)
    finally:
        if part and os.path.exists(part):
            os.remove(part)
        progress.update(running=False, stage="")
        _lock.release()


def _copy_second(src: str, name: str):
    if not SECOND_DIR:
        return None
    progress["stage"] = "寫第二份"
    dst = os.path.join(SECOND_DIR, name)
    try:
        # 資料夾不存在＝硬碟沒掛上：不自動建立，否則會寫到系統碟裡假裝成功
        shutil.copyfile(src, dst + ".part")
        os.chmod(dst + ".part", 0o600)
        if _sha(dst + ".part") != _sha(src):
            raise OSError("copy mismatch")
        os.replace(dst + ".part", dst)
        return 1
    except OSError as e:
        print(f"[BACKUP] second copy failed: {type(e).__name__}")
        return 0


def path_of(row: BackupRun):
    """備份檔路徑；檔案不在時回傳 None。檔名是程式自己產生的，不接受使用者輸入。"""
    p = os.path.join(BACKUP_DIR, os.path.basename(row.file)) if row.file else None
    return p if p and os.path.isfile(p) else None


def _prune(keep: int):
    """只清自己產生而且有紀錄的備份檔；同一個資料夾裡的其他檔案不動。"""
    db = SessionLocal()
    try:
        rows = db.query(BackupRun).filter(BackupRun.status == "ok", BackupRun.file.isnot(None)).order_by(BackupRun.id.desc()).all()
        for row in [r for r in rows if path_of(r)][keep:]:
            remove(row)
    finally:
        db.close()


def remove(row: BackupRun):
    for base in filter(None, (BACKUP_DIR, SECOND_DIR)):
        p = os.path.join(base, os.path.basename(row.file))
        if os.path.isfile(p):
            os.remove(p)


def restore_test(path: str) -> dict:
    """把備份解到新的測試資料夾並檢查資料庫；線上資料完全不動。"""
    verify_file(path)
    out = os.path.join(BACKUP_DIR, f"restore-{datetime.now():%Y%m%d-%H%M%S}-{int(time.time() * 1000) % 1000:03d}")
    base = os.path.abspath(out)
    with zipfile.ZipFile(path) as z:
        need = sum(i.file_size for i in z.infolist())
        if shutil.disk_usage(BACKUP_DIR).free - need < MIN_FREE:
            raise BackupError("磁碟空間不足，無法解開備份")
        for i in z.infolist():
            if os.path.commonpath([base, os.path.abspath(os.path.join(base, i.filename))]) != base:
                raise BackupError("備份裡有不正常的路徑")
        os.makedirs(out, mode=0o700)
        z.extractall(out)
    con = sqlite3.connect(os.path.join(out, "axis.db"))
    try:
        users = con.execute("SELECT count(*) FROM users").fetchone()[0]
    finally:
        con.close()
    return {"folder": os.path.basename(out), "users": users, "files": sum(len(f) for _, _, f in os.walk(out)) - 1}


def age_hours():
    """距離上一份成功備份幾小時；從來沒有就回傳 None。"""
    db = SessionLocal()
    try:
        row = db.query(BackupRun).filter(BackupRun.status == "ok").order_by(BackupRun.id.desc()).first()
        return (datetime.utcnow() - row.finished_at).total_seconds() / 3600 if row else None
    finally:
        db.close()


def recover_interrupted():
    """服務重啟時：上次跑到一半的備份標成失敗，並清掉它的半成品。"""
    db = SessionLocal()
    try:
        if db.query(BackupRun).filter(BackupRun.status == "running").update(
                {"status": "failed", "finished_at": datetime.utcnow(), "message": "服務重新啟動，備份中斷"}):
            db.commit()
            for n in os.listdir(BACKUP_DIR) if os.path.isdir(BACKUP_DIR) else []:
                if n.startswith("axis-") and n.endswith(".zip.part"):
                    os.remove(os.path.join(BACKUP_DIR, n))
    finally:
        db.close()
