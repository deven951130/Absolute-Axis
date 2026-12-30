"""私有雲的檔案核心：路徑解析與權限、垃圾桶、版本、活動紀錄、配額、縮圖。

空間（space）＝使用者看到的「從哪裡進去」：
  ""          自己的雲端硬碟
  "u:<帳號>"  別人共用給我的檔案或資料夾
  "u:@<編號>" 共用資料夾（app/shared.py）
root＝檔案實際屬於誰（資料庫用）："u:<擁有者>"。

所有檔案操作都要先經過 resolve()，它負責：不能跳出根目錄、不能經符號連結跑出去、權限夠不夠、共用有沒有過期。
"""
import hashlib
import os
import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import HTTPException

from app import fileindex, shared, utils, writeguard
from app.fileindex import touch
from app.database import (Album, AlbumItem, AppPassword, Download, FileActivity, FileShare, FileStar, FileVersion, SessionLocal, ShareLink, TrashItem, HomeItem, SharedAccess, TwoFactor, User, VaultBlob, WatchProgress)
from app.features import get_setting

KINDS = {
    "image": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".avif", ".bmp", ".svg", ".tif", ".tiff"},
    "video": {".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi", ".ogv", ".wmv", ".ts"},
    "audio": {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus"},
    "doc": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp", ".txt", ".md", ".csv", ".rtf", ".epub"},
    "archive": {".zip", ".rar", ".7z", ".tar", ".gz", ".xz", ".iso"},
}
VERSIONS_KEEP = 10       # 每個檔案保留幾個舊版本（設定可改）
BAD_NAME = set('/\\:*?"<>|')


def kind_of(name: str) -> str:
    ext = os.path.splitext(name)[1].lower()
    return next((k for k, exts in KINDS.items() if ext in exts), "other")


@dataclass
class Loc:
    abs: str          # 實際路徑
    base: str         # 根目錄的實際路徑
    root: str         # "u:<擁有者>"
    owner: str        # 配額與垃圾桶算誰的
    rel: str          # 相對根目錄，"/" 分隔，根目錄是 ""
    space: str
    perm: str         # view / edit / owner
    top: str = ""     # 共用進來的那個項目（不能改名或刪除它本身）

    def child(self, name: str) -> "Loc":
        rel = f"{self.rel}/{name}".strip("/")
        return Loc(os.path.join(self.abs, name), self.base, self.root, self.owner, rel, self.space, self.perm, self.top)


def active(expires_at) -> bool:
    return expires_at is None or expires_at > datetime.utcnow()


def _within(base: str, p: str) -> bool:
    try:
        return os.path.commonpath([os.path.realpath(base), os.path.realpath(p)]) == os.path.realpath(base)
    except ValueError:
        return False


def _loc(username: str, path: str, space: str, perm: str, top: str = "") -> Loc:
    base = utils.safe_path("", username)
    p = utils.safe_path(path or "", username)
    if not _within(base, p):  # 符號連結指到外面
        raise HTTPException(status_code=403, detail="不能存取這個位置")
    rel = os.path.relpath(p, base).replace(os.sep, "/")
    return Loc(p, base, f"u:{username}", username, "" if rel == "." else rel, space, perm, top)


def resolve(user: dict, path: str = "", space: str = "", need: str = "view", exists: bool = True) -> Loc:
    me = user["username"]
    if not space or space == f"u:{me}":
        loc = _loc(me, path, "", "owner")
    elif space.startswith("u:@"):
        perm = shared.access(me, space[2:])
        if not perm:
            raise HTTPException(status_code=403, detail="沒有這個共用資料夾的權限")
        loc = _loc(space[2:], path, space, perm)
    elif space.startswith("u:"):
        db = SessionLocal()
        try:
            shares = [s for s in db.query(FileShare).filter(FileShare.owner == space[2:], FileShare.target == me).all() if active(s.expires_at)]
        finally:
            db.close()
        if not shares:  # 先確認有共用才碰檔案系統（safe_path 會建立帳號資料夾）
            raise HTTPException(status_code=403, detail="沒有這個檔案的權限，或共用已到期")
        loc = _loc(space[2:], path, space, "view")
        # 共用資料夾＝裡面的東西也看得到；取最接近的那一筆
        hit = [s for s in shares if loc.rel == s.path or loc.rel.startswith(s.path.rstrip("/") + "/")]
        if not hit or not loc.rel:
            raise HTTPException(status_code=403, detail="沒有這個檔案的權限，或共用已到期")
        best = max(hit, key=lambda s: len(s.path))
        loc.perm = "edit" if best.permission == "edit" else "view"
        loc.top = best.path
    else:
        raise HTTPException(status_code=400, detail="位置不正確")
    if need == "edit":
        if loc.perm == "view":
            raise HTTPException(status_code=403, detail="你只有檢視權限")
        guard_write(user, loc)
    if exists and not os.path.exists(loc.abs):
        raise HTTPException(status_code=404, detail="找不到檔案，可能已被移動或刪除")
    return loc


def guard_write(user: dict, loc: Loc) -> None:
    """寫入前的檢查點：被勒索鎖鎖住的帳號不能寫。"""
    writeguard.check(user["username"])
    touch(loc.owner)


def check_name(name: str) -> str:
    """檔名規則：不能有路徑符號，不能以「.」開頭（系統資料夾），Windows 也開得了。"""
    name = (name or "").strip()
    if not name or name.startswith(".") or name.endswith(".") or any(c in BAD_NAME or ord(c) < 32 for c in name) or len(name.encode()) > 240:
        raise HTTPException(status_code=400, detail='名稱不能空白、不能以「.」開頭或結尾，也不能有 / \\ : * ? " < > |')
    return name


def free_name(folder: str, name: str) -> str:
    """同名時加 (2)、(3)…"""
    if not os.path.exists(os.path.join(folder, name)):
        return name
    stem, ext = os.path.splitext(name)
    n = 2
    while os.path.exists(os.path.join(folder, f"{stem} ({n}){ext}")):
        n += 1
    return f"{stem} ({n}){ext}"


# ----------------- 大小與配額 -----------------
def tree_size(p: str) -> int:
    if os.path.isfile(p):
        return os.path.getsize(p)
    total = 0
    for r, _d, files in os.walk(p):
        for f in files:
            try:
                total += os.lstat(os.path.join(r, f)).st_size
            except OSError:
                pass
    return total


def quota_of(owner: str) -> int:
    if shared.is_group(owner):
        return shared.quota(owner)
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.username == owner).first()
        return u.quota_bytes if u and u.quota_bytes else 0
    finally:
        db.close()


def check_quota(loc: Loc, extra: int) -> None:
    quota = quota_of(loc.owner)
    if tree_size(loc.base) + extra > quota:
        raise HTTPException(status_code=413, detail=f"空間不足：上限 {quota / 1073741824:.1f} GB")
    if shutil.disk_usage(loc.base).free < extra + 256 * 1024 * 1024:
        raise HTTPException(status_code=507, detail="伺服器硬碟空間不足")


# ----------------- 活動紀錄 -----------------
def record(user: dict, loc: Loc, action: str, detail: str = "") -> None:
    touch(loc.owner)
    db = SessionLocal()
    try:
        db.add(FileActivity(root=loc.root, path=loc.rel, username=user["username"], action=action, detail=detail or None))
        db.commit()
    finally:
        db.close()


def move_records(root: str, old: str, new_root: str, new: str) -> None:
    """改名或移動後，星號、共用、連結、版本跟著走（含資料夾底下的項目）。"""
    db = SessionLocal()
    try:
        def fix(rows, set_root):
            for row in rows:
                if row.path == old or row.path.startswith(old + "/"):
                    row.path = new + row.path[len(old):]
                    set_root(row)
        owner, new_owner = root[2:], new_root[2:]
        same = root == new_root
        fix(db.query(FileVersion).filter(FileVersion.root == root).all(), lambda r: setattr(r, "root", new_root))
        if same:
            fix(db.query(FileStar).filter(FileStar.username == owner).all(), lambda r: None)
            fix(db.query(FileShare).filter(FileShare.owner == owner).all(), lambda r: None)
            fix(db.query(ShareLink).filter(ShareLink.root == root).all(), lambda r: None)
            for model in (AlbumItem, WatchProgress):
                fix(db.query(model).filter(model.username == owner).all(), lambda r: None)
        else:  # 換了擁有者：原本的共用與連結不能跟著開放別人的空間
            _drop_access(db, root, old)
        db.commit()
    finally:
        db.close()


def _drop_access(db, root: str, path: str) -> None:
    under = lambda p: p == path or p.startswith(path + "/")
    for row in db.query(FileShare).filter(FileShare.owner == root[2:]).all() + db.query(FileStar).filter(FileStar.username == root[2:]).all():
        if under(row.path):
            db.delete(row)
    for row in db.query(ShareLink).filter(ShareLink.root == root, ShareLink.revoked_at.is_(None)).all():
        if under(row.path):
            row.revoked_at = datetime.utcnow()


# ----------------- 垃圾桶 -----------------
def trash_dir(owner: str) -> str:
    d = os.path.join(utils.NAS_ROOT, ".trash", owner)
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def protect_top(loc: Loc) -> None:
    if not loc.rel:
        raise HTTPException(status_code=400, detail="不能對整個雲端硬碟執行這個操作")
    if loc.top and loc.rel == loc.top:
        raise HTTPException(status_code=403, detail="這是別人共用給你的項目，不能移動、改名或刪除它本身")


def trash(user: dict, loc: Loc) -> str:
    """丟進擁有者的垃圾桶；共用與連結同時失效，還原後要重新共用。"""
    protect_top(loc)
    d = trash_dir(loc.owner)
    stored = os.path.basename(loc.abs)
    if os.path.exists(os.path.join(d, stored)):
        stored = free_name(d, f"{datetime.now().strftime('%m%d%H%M%S')}_{stored}")
    shutil.move(loc.abs, os.path.join(d, stored))
    db = SessionLocal()
    try:
        db.add(TrashItem(owner=loc.owner, stored=stored, root=loc.root, path=loc.rel))
        _drop_access(db, loc.root, loc.rel)
        db.commit()
    finally:
        db.close()
    record(user, loc, "trash")
    writeguard.note(user["username"])
    return stored


def trash_meta(owner: str) -> dict:
    db = SessionLocal()
    try:
        return {t.stored: t for t in db.query(TrashItem).filter(TrashItem.owner == owner).order_by(TrashItem.id).all()}
    finally:
        db.close()


def _forget_trash(owner: str, stored: str) -> None:
    db = SessionLocal()
    try:
        db.query(TrashItem).filter(TrashItem.owner == owner, TrashItem.stored == stored).delete()
        db.commit()
    finally:
        db.close()


def restore(user: dict, src: str) -> str:
    """還原到原本的資料夾；原位置有同名檔案時改名，不覆蓋。src＝垃圾桶裡的實際路徑。"""
    owner, stored = user["username"], os.path.basename(src)
    meta = trash_meta(owner).get(stored)
    base = utils.safe_path("", owner)
    want = meta.path if meta and meta.root == f"u:{owner}" else stored
    folder = os.path.dirname(utils.safe_path(want, owner))
    if os.path.isfile(folder):
        folder = base
    os.makedirs(folder, exist_ok=True)
    name = free_name(folder, os.path.basename(want))
    shutil.move(src, os.path.join(folder, name))
    _forget_trash(owner, stored)
    loc = _loc(owner, os.path.relpath(os.path.join(folder, name), base).replace(os.sep, "/"), "", "owner")
    record(user, loc, "restore")
    return loc.rel


def purge(owner: str, stored: str) -> None:
    """永久刪除垃圾桶裡的一個項目。"""
    p = os.path.join(trash_dir(owner), stored)
    if os.path.isdir(p) and not os.path.islink(p):
        shutil.rmtree(p)
    elif os.path.lexists(p):
        os.remove(p)
    _forget_trash(owner, stored)


def retention() -> dict:
    """trash_days＝0 表示不自動清除（預設）：升級後不會默默刪掉任何人的檔案。"""
    saved = get_setting("cloud_retention", {}) or {}
    return {"trash_days": int(saved.get("trash_days", 0)), "versions_keep": int(saved.get("versions_keep", VERSIONS_KEEP))}


def purge_expired(owner: str) -> int:
    """清掉超過保留天數的項目。沒有刪除時間的舊項目不動。"""
    days = retention()["trash_days"]
    if days <= 0 or writeguard.locks():        # 有人被鎖時先不清，可能要靠它救檔案
        return 0
    limit = datetime.utcnow() - timedelta(days=days)
    old = [s for s, t in trash_meta(owner).items() if t.deleted_at and t.deleted_at < limit]
    for stored in old:
        purge(owner, stored)
    if old:
        utils.log_event(owner, f"Cloud storage: Retention removed {len(old)} expired trash items")
    return len(old)


# ----------------- 版本 -----------------
def versions_root() -> str:
    d = os.path.join(utils.NAS_ROOT, ".versions")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def keep_version(user: dict, loc: Loc) -> None:
    """把現在的內容收成一個舊版本（檔案會被移走，呼叫的人接著寫入新內容）。"""
    st = os.stat(loc.abs)
    stored = uuid.uuid4().hex
    shutil.move(loc.abs, os.path.join(versions_root(), stored))
    db = SessionLocal()
    try:
        db.add(FileVersion(root=loc.root, path=loc.rel, stored=stored, size=st.st_size,
                           modified=datetime.utcfromtimestamp(st.st_mtime), created_by=user["username"]))
        db.commit()
        rows = db.query(FileVersion).filter(FileVersion.root == loc.root, FileVersion.path == loc.rel).order_by(FileVersion.id.desc()).all()
        for row in rows[max(1, retention()["versions_keep"]):]:
            _remove_quiet(os.path.join(versions_root(), row.stored))
            db.delete(row)
        db.commit()
    finally:
        db.close()


def _remove_quiet(p: str) -> None:
    try:
        os.remove(p)
    except FileNotFoundError:
        pass


def place(user: dict, tmp: str, loc: Loc, conflict: str) -> Loc:
    """把準備好的檔案放到目的地。conflict：rename（兩者都保留）/ replace（取代，舊的收成版本）/ skip。"""
    if os.path.exists(loc.abs):
        if conflict == "skip":
            _remove_quiet(tmp)
            return loc
        if conflict == "replace" and os.path.isfile(loc.abs):
            writeguard.note(user["username"], writeguard.broken(loc.abs, tmp, loc.abs))
            keep_version(user, loc)
        else:
            folder = os.path.dirname(loc.abs)
            name = free_name(folder, os.path.basename(loc.abs))
            parent = loc.rel.rpartition("/")[0]
            loc = Loc(os.path.join(folder, name), loc.base, loc.root, loc.owner, f"{parent}/{name}".strip("/"), loc.space, loc.perm, loc.top)
    shutil.move(tmp, loc.abs)
    return loc


# ----------------- 帳號改名、刪除 -----------------
def rename_owner(old: str, new: str) -> None:
    fileindex.forget(old)
    writeguard.rename_user(old, new)
    db = SessionLocal()
    try:
        r_old, r_new = f"u:{old}", f"u:{new}"
        for model, col in ((FileStar, "username"), (FileShare, "owner"), (FileShare, "target"), (TrashItem, "owner"), (ShareLink, "created_by"), (FileActivity, "username"),
                           (Album, "username"), (AlbumItem, "username"), (WatchProgress, "username"), (Download, "username"),
                           (VaultBlob, "username"), (HomeItem, "username"), (SharedAccess, "username"), (AppPassword, "username"), (TwoFactor, "username")):
            db.query(model).filter(getattr(model, col) == old).update({col: new})
        for model in (ShareLink, FileActivity, TrashItem, FileVersion):
            db.query(model).filter(model.root == r_old).update({"root": r_new})
        db.commit()
    finally:
        db.close()
    src, dst = os.path.join(utils.NAS_ROOT, ".trash", old), os.path.join(utils.NAS_ROOT, ".trash", new)
    if os.path.isdir(src) and not os.path.exists(dst):
        os.rename(src, dst)
    from app import snapshots      # snapshots 也 import storage，放這裡避免循環
    snapshots.rename_owner(old, new)


def delete_owner(name: str) -> None:
    """刪除帳號後清掉紀錄與舊版本，同名的新帳號不會繼承任何權限或檔案。"""
    fileindex.forget(name)
    writeguard.rename_user(name)
    db = SessionLocal()
    try:
        root = f"u:{name}"
        for v in db.query(FileVersion).filter(FileVersion.root == root).all():
            _remove_quiet(os.path.join(versions_root(), v.stored))
            db.delete(v)
        db.query(ShareLink).filter((ShareLink.root == root) | (ShareLink.created_by == name)).delete()
        db.query(TrashItem).filter(TrashItem.owner == name).delete()
        db.query(FileActivity).filter(FileActivity.root == root).delete()
        for model in (Album, AlbumItem, WatchProgress, Download, VaultBlob, SharedAccess, AppPassword, TwoFactor):
            db.query(model).filter(model.username == name).delete()
        db.commit()
    finally:
        db.close()
    from app import snapshots
    snapshots.forget_owner(name)


# ----------------- 縮圖 -----------------
THUMB_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".avif", ".tif", ".tiff"}
THUMB_SIZES = (320, 1600)
MAX_PIXELS = 80_000_000   # 超過就不解碼，避免用一張小檔案塞爆記憶體


def thumbnail(p: str, size: int):
    """回傳縮圖路徑（WebP，快取在 NAS_ROOT/.thumbs）；不支援或壞檔回傳 None。"""
    if os.path.splitext(p)[1].lower() not in THUMB_EXT or size not in THUMB_SIZES:
        return None
    st = os.stat(p)
    key = hashlib.sha256(f"{p}|{st.st_mtime_ns}|{st.st_size}|{size}".encode()).hexdigest()
    folder = os.path.join(utils.NAS_ROOT, ".thumbs", key[:2])
    out = os.path.join(folder, key + ".webp")
    if os.path.exists(out):
        return out
    from PIL import Image, ImageOps
    try:
        with Image.open(p, formats=["JPEG", "PNG", "WEBP", "GIF"]) as im:
            if im.width * im.height > MAX_PIXELS:
                return None
            im.draft("RGB", (size, size))
            im = ImageOps.exif_transpose(im)
            im.thumbnail((size, size))
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGBA" if "transparency" in im.info else "RGB")
            os.makedirs(folder, mode=0o700, exist_ok=True)
            tmp = f"{out}.{uuid.uuid4().hex}.tmp"
            im.save(tmp, "WEBP", quality=80)
            os.replace(tmp, out)
    except Exception as e:  # Pillow 對壞檔會丟各種例外
        print(f"[thumb] {type(e).__name__}")
        return None
    return out
