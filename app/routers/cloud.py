"""私有雲進階功能（/api/cloud）：搜尋、改名、移動、複製、批次、打包、共用權限、用量、續傳、版本、活動、縮圖。

基本的列表、下載、垃圾桶在 nas.py；路徑與權限規則在 app/storage.py。規格：docs/specs/axcloud.md。
"""
import os
import re
import secrets
import shutil
import time
import uuid
import zipfile
from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from app import storage, utils, writeguard
from app.database import (FileActivity, FileShare, FileStar, FileVersion, SessionLocal, ShareLink, UploadSession, User)
from app.features import set_setting
from app.timefmt import local_iso
from app.utils import get_current_user_obj, log_event, require_admin

router = APIRouter(prefix="/api/cloud", tags=["cloud"])

MAX_BATCH = 500
CHUNK_LIMIT = 32 * 1024 * 1024     # 一段最多 32 MB（前端用 8 MB；低於 Cloudflare 的 100 MB 上限）
UPLOAD_KEEP_HOURS = 48             # 沒傳完的暫存檔保留多久


class Paths(BaseModel):
    paths: List[str] = Field(min_length=1, max_length=MAX_BATCH)
    space: str = ""


def _each(user, req: Paths, action):
    """逐項執行；一項失敗不影響其他項，回報每一項的結果。"""
    done, failed = [], []
    for p in req.paths:
        try:
            done.append(action(p))
        except HTTPException as e:
            failed.append({"path": p, "error": str(e.detail)})
        except OSError:
            failed.append({"path": p, "error": "檔案正在使用中，或沒有存取權限"})
    if failed and not done:
        raise HTTPException(status_code=409 if len(failed) > 1 else 400, detail=failed[0]["error"])
    return {"status": "ok", "done": done, "failed": failed}


# ==================== 搜尋 ====================
@router.get("/search")
def search(q: str = "", kind: str = "", since_days: int = 0, min_mb: float = 0, path: str = "", space: str = "",
           limit: int = 300, user: dict = Depends(get_current_user_obj)):
    """從目前資料夾往下找。多個關鍵字用空白分隔，全部符合才算。"""
    root = storage.resolve(user, path, space)
    words = [w for w in q.lower().split() if w]
    after = time.time() - since_days * 86400 if since_days > 0 else 0
    limit = max(1, min(limit, 1000))
    found, more = [], False
    for r, dirs, files in os.walk(root.abs):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name, is_dir in [(d, True) for d in dirs] + [(f, False) for f in sorted(files)]:
            if name.startswith(".") or not all(w in name.lower() for w in words):
                continue
            if is_dir and (kind not in ("", "folder") or min_mb > 0):
                continue
            if not is_dir and kind and storage.kind_of(name) != kind:
                continue
            full = os.path.join(r, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            if st.st_mtime < after or (not is_dir and st.st_size < min_mb * 1048576):
                continue
            if len(found) >= limit:
                more = True
                break
            found.append({"name": name, "is_dir": is_dir, "size": 0 if is_dir else st.st_size, "mtime": int(st.st_mtime),
                          "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                          "ext": "folder" if is_dir else os.path.splitext(name)[1].lower(),
                          "path": os.path.relpath(full, root.base).replace(os.sep, "/")})
        if more:
            break
    return {"files": found, "more": more}


# ==================== 改名、移動、複製、批次 ====================
class RenameRequest(BaseModel):
    path: str
    name: str
    space: str = ""


@router.post("/rename")
def rename(req: RenameRequest, user: dict = Depends(get_current_user_obj)):
    loc = storage.resolve(user, req.path, req.space, need="edit")
    storage.protect_top(loc)
    name = storage.check_name(req.name)
    old = os.path.basename(loc.abs)
    if name == old:
        return {"status": "ok", "path": loc.rel}
    dst = os.path.join(os.path.dirname(loc.abs), name)
    # 只改大小寫時，Windows 上「目的地已存在」其實是同一個檔案
    if os.path.exists(dst) and not os.path.samefile(dst, loc.abs):
        raise HTTPException(status_code=409, detail=f"這裡已經有「{name}」")
    os.rename(loc.abs, dst)
    new_rel = f"{loc.rel.rpartition('/')[0]}/{name}".strip("/")
    storage.move_records(loc.root, loc.rel, loc.root, new_rel)
    loc.rel = new_rel
    storage.record(user, loc, "rename", f"原名：{old}")
    writeguard.note(user["username"], writeguard.odd_rename(old, name))
    return {"status": "ok", "path": new_rel}


class MoveRequest(Paths):
    dest: str = ""
    dest_space: str = ""


def _target(user, req: MoveRequest) -> storage.Loc:
    dest = storage.resolve(user, req.dest, req.dest_space, need="edit")
    if not os.path.isdir(dest.abs):
        raise HTTPException(status_code=400, detail="目的地不是資料夾")
    return dest


def _not_into_self(src: storage.Loc, dest: storage.Loc) -> None:
    if os.path.isdir(src.abs) and storage._within(src.abs, dest.abs):
        raise HTTPException(status_code=400, detail="不能放進自己裡面")


@router.post("/move")
def move(req: MoveRequest, user: dict = Depends(get_current_user_obj)):
    dest = _target(user, req)

    def one(p):
        src = storage.resolve(user, p, req.space, need="edit")
        storage.protect_top(src)
        _not_into_self(src, dest)
        if os.path.dirname(src.abs) == dest.abs:
            return src.rel
        if src.owner != dest.owner:
            storage.check_quota(dest, storage.tree_size(src.abs))
        new = dest.child(storage.free_name(dest.abs, os.path.basename(src.abs)))
        shutil.move(src.abs, new.abs)
        storage.move_records(src.root, src.rel, new.root, new.rel)
        storage.record(user, new, "move", f"原位置：{src.rel}")
        return new.rel
    return _each(user, req, one)


@router.post("/copy")
def copy(req: MoveRequest, user: dict = Depends(get_current_user_obj)):
    dest = _target(user, req)

    def one(p):
        src = storage.resolve(user, p, req.space)
        if not src.rel:
            raise HTTPException(status_code=400, detail="不能複製整個雲端硬碟")
        _not_into_self(src, dest)
        storage.check_quota(dest, storage.tree_size(src.abs))
        new = dest.child(storage.free_name(dest.abs, os.path.basename(src.abs)))
        if os.path.isdir(src.abs):
            shutil.copytree(src.abs, new.abs, symlinks=True)
        else:
            shutil.copy2(src.abs, new.abs)
        storage.record(user, new, "copy", f"來源：{src.rel}")
        return new.rel
    return _each(user, req, one)


@router.post("/trash")
def batch_trash(req: Paths, user: dict = Depends(get_current_user_obj)):
    return _each(user, req, lambda p: storage.trash(user, storage.resolve(user, p, req.space, need="edit")))


@router.post("/star")
def batch_star(req: Paths, on: bool = True, user: dict = Depends(get_current_user_obj)):
    if req.space:
        raise HTTPException(status_code=400, detail="別人共用的檔案不能加星號")
    me = user["username"]

    def one(p):
        rel = storage.resolve(user, p).rel
        db = SessionLocal()
        try:
            db.query(FileStar).filter(FileStar.username == me, FileStar.path == rel).delete()
            if on:
                db.add(FileStar(username=me, path=rel))
            db.commit()
        finally:
            db.close()
        return rel
    return _each(user, req, one)


def _trash_path(user, name: str) -> str:
    if name in ("", ".", "..") or os.path.basename(name) != name:
        raise HTTPException(status_code=400, detail="名稱不正確")
    p = os.path.join(storage.trash_dir(user["username"]), name)
    if not os.path.lexists(p):
        raise HTTPException(status_code=404, detail="找不到這個項目，可能已經清除")
    return p


@router.post("/trash/restore")
def batch_restore(req: Paths, user: dict = Depends(get_current_user_obj)):
    return _each(user, req, lambda n: storage.restore(user, _trash_path(user, n)))


@router.post("/trash/purge")
def batch_purge(req: Paths, user: dict = Depends(get_current_user_obj)):
    writeguard.check(user["username"])

    def one(n):
        _trash_path(user, n)
        storage.purge(user["username"], n)
        return n
    res = _each(user, req, one)
    log_event(user["username"], f"Cloud storage: Permanently deleted {len(res['done'])} items")
    return res


# ==================== 打包下載 ====================
_ZIPS: dict = {}      # 一次性代碼 → (使用者, 位置清單, 期限)；網址只放代碼，不放檔名
ZIP_TTL = 600


@router.post("/zip")
def prepare_zip(req: Paths, user: dict = Depends(get_current_user_obj)):
    for p in req.paths:
        storage.resolve(user, p, req.space)
    now = time.time()
    for k in [k for k, v in _ZIPS.items() if v[3] < now]:
        _ZIPS.pop(k, None)
    code = secrets.token_urlsafe(24)
    _ZIPS[code] = (user, req.paths, req.space, now + ZIP_TTL)
    return {"url": f"/api/cloud/zip/{code}"}


class _Pipe:
    """zipfile 寫進來、產生器拿出去；不需要暫存檔，也不會把整包放進記憶體。"""

    def __init__(self):
        self.buf = bytearray()
        self.pos = 0

    def write(self, data):
        self.buf += data
        self.pos += len(data)
        return len(data)

    def tell(self):
        return self.pos

    def flush(self):
        pass

    def take(self):
        out, self.buf = bytes(self.buf), bytearray()
        return out


def zip_stream(entries):
    """entries：[(實際路徑, 壓縮檔裡的名稱)]。影音與壓縮檔不再壓一次。"""
    pipe = _Pipe()
    with zipfile.ZipFile(pipe, "w", allowZip64=True) as z:
        for full, name in entries:
            if os.path.isdir(full):
                z.writestr(zipfile.ZipInfo(name + "/", time.localtime()[:6]), b"")
                continue
            try:
                info = zipfile.ZipInfo.from_file(full, name, strict_timestamps=False)
                src = open(full, "rb")
            except OSError:  # 打包途中被刪掉
                continue
            packed = storage.kind_of(name) in ("image", "video", "audio", "archive")
            info.compress_type = zipfile.ZIP_STORED if packed else zipfile.ZIP_DEFLATED
            with src, z.open(info, "w", force_zip64=info.file_size > 2 ** 31 - 1) as out:
                while chunk := src.read(1024 * 1024):
                    out.write(chunk)
                    yield pipe.take()
    yield pipe.take()


def zip_entries(locs):
    used = set()
    for loc in locs:
        top = os.path.basename(loc.abs) or "我的雲端硬碟"
        stem, ext = os.path.splitext(top)
        n = 2
        while top in used:
            top, n = f"{stem} ({n}){ext}", n + 1
        used.add(top)
        if os.path.isfile(loc.abs):
            yield loc.abs, top
            continue
        for r, dirs, files in os.walk(loc.abs):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            rel = os.path.relpath(r, loc.abs).replace(os.sep, "/")
            here = top if rel == "." else f"{top}/{rel}"
            if not dirs and not files:
                yield r, here
            for f in sorted(files):
                full = os.path.join(r, f)
                if not f.startswith(".") and not os.path.islink(full):
                    yield full, f"{here}/{f}"


@router.get("/zip/{code}")
def download_zip(code: str):
    item = _ZIPS.pop(code, None)
    if not item or item[3] < time.time():
        raise HTTPException(status_code=404, detail="下載連結已過期，請重新打包")
    user, paths, space, _ = item
    locs = [storage.resolve(user, p, space) for p in paths]
    log_event(user["username"], f"Cloud storage: Downloaded zip ({len(paths)} items)")
    name = f"axis-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip"
    return StreamingResponse(zip_stream(zip_entries(locs)), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ==================== 詳細資訊、用量 ====================
@router.get("/info")
def info(path: str, space: str = "", user: dict = Depends(get_current_user_obj)):
    loc = storage.resolve(user, path, space)
    st = os.stat(loc.abs)
    is_dir = os.path.isdir(loc.abs)
    out = {"name": os.path.basename(loc.abs) if loc.rel else "我的雲端硬碟", "path": loc.rel, "is_dir": is_dir, "owner": loc.owner, "permission": loc.perm,
           "kind": "folder" if is_dir else storage.kind_of(loc.abs), "size": storage.tree_size(loc.abs),
           "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"), "files": None, "folders": None, "image": None}
    if is_dir:
        out["files"] = out["folders"] = 0
        for _r, d, f in os.walk(loc.abs):
            out["folders"] += len(d)
            out["files"] += len(f)
    elif os.path.splitext(loc.abs)[1].lower() in storage.THUMB_EXT:
        out["image"] = _image_info(loc.abs)
    db = SessionLocal()
    try:
        out["versions"] = db.query(FileVersion).filter(FileVersion.root == loc.root, FileVersion.path == loc.rel).count()
    finally:
        db.close()
    return out


def _image_info(p):
    from PIL import Image
    try:
        with Image.open(p, formats=["JPEG", "PNG", "WEBP", "GIF"]) as im:
            ex = im.getexif()
            # 不回傳 GPS：檔案共用出去時不洩漏拍攝地點
            taken = (ex.get_ifd(0x8769) or {}).get(0x9003) or ex.get(0x0132)
            return {"width": im.width, "height": im.height, "camera": str(ex.get(0x0110) or "").strip("\x00 ") or None, "taken": str(taken)[:10].replace(":", "-") + str(taken)[10:] if taken else None}
    except Exception:
        return None


@router.get("/usage")
def usage(user: dict = Depends(get_current_user_obj)):
    me = user["username"]
    base = utils.safe_path("", me)
    kinds, big, files = {}, [], 0
    for r, _d, names in os.walk(base):
        for n in names:
            full = os.path.join(r, n)
            try:
                size = os.lstat(full).st_size
            except OSError:
                continue
            files += 1
            k = storage.kind_of(n)
            kinds[k] = kinds.get(k, 0) + size
            big.append((size, os.path.relpath(full, base).replace(os.sep, "/")))
    big.sort(reverse=True)
    db = SessionLocal()
    try:
        versions = sum(v.size or 0 for v in db.query(FileVersion).filter(FileVersion.root == f"u:{me}").all())
    finally:
        db.close()
    return {"quota": user["quota_bytes"], "used": sum(kinds.values()), "files": files,
            "kinds": [{"kind": k, "size": s} for k, s in sorted(kinds.items(), key=lambda x: -x[1])],
            "largest": [{"path": p, "size": s} for s, p in big[:10]],
            "trash": storage.tree_size(storage.trash_dir(me)), "versions": versions, "retention": storage.retention()}


class RetentionRequest(BaseModel):
    trash_days: int = Field(ge=0, le=3650)
    versions_keep: int = Field(ge=1, le=100)


@router.post("/retention")
def set_retention(req: RetentionRequest, user: dict = Depends(require_admin)):
    set_setting("cloud_retention", req.model_dump())
    log_event(user["username"], f"Cloud storage: Retention set (trash {req.trash_days} days, {req.versions_keep} versions)")
    return {"status": "ok"}


# ==================== 共用給其他帳號 ====================
class ShareCreate(BaseModel):
    path: str
    target: str
    permission: str = "view"
    days: Optional[int] = Field(default=None, ge=1, le=3650)


def _share_row(s: FileShare):
    return {"id": s.id, "path": s.path, "target": s.target, "permission": s.permission or "view",
            "expires_at": local_iso(s.expires_at) if s.expires_at else None, "expired": not storage.active(s.expires_at)}


@router.get("/shares")
def list_shares(path: str = "", user: dict = Depends(get_current_user_obj)):
    db = SessionLocal()
    try:
        q = db.query(FileShare).filter(FileShare.owner == user["username"])
        if path:
            q = q.filter(FileShare.path == storage.resolve(user, path).rel)
        return [_share_row(s) for s in q.order_by(FileShare.id.desc()).all()]
    finally:
        db.close()


@router.post("/shares")
def create_share(req: ShareCreate, user: dict = Depends(get_current_user_obj)):
    if req.permission not in ("view", "edit"):
        raise HTTPException(status_code=400, detail="權限只能是檢視或編輯")
    loc = storage.resolve(user, req.path)
    if not loc.rel:
        raise HTTPException(status_code=400, detail="不能共用整個雲端硬碟，請選檔案或資料夾")
    db = SessionLocal()
    try:
        if req.target == user["username"] or not db.query(User).filter(User.username == req.target).first():
            raise HTTPException(status_code=400, detail="找不到這個帳號")
        row = db.query(FileShare).filter(FileShare.owner == loc.owner, FileShare.path == loc.rel, FileShare.target == req.target).first()
        if not row:
            row = FileShare(owner=loc.owner, path=loc.rel, target=req.target)
            db.add(row)
        row.permission = req.permission
        row.expires_at = datetime.utcnow() + timedelta(days=req.days) if req.days else None
        db.commit()
        out = _share_row(row)
    finally:
        db.close()
    storage.record(user, loc, "share", f"{req.target}（{'可編輯' if req.permission == 'edit' else '可檢視'}）")
    return out


@router.delete("/shares/{share_id}")
def revoke_share(share_id: int, user: dict = Depends(get_current_user_obj)):
    """擁有者可以取消；被共用的人也可以自己移除。"""
    me = user["username"]
    db = SessionLocal()
    try:
        row = db.get(FileShare, share_id)
        if not row or me not in (row.owner, row.target):
            raise HTTPException(status_code=404, detail="找不到這筆共用")
        db.add(FileActivity(root=f"u:{row.owner}", path=row.path, username=me, action="unshare", detail=row.target))
        db.delete(row)
        db.commit()
    finally:
        db.close()
    return {"status": "ok"}


# ==================== 分段上傳、續傳、衝突 ====================
def _part(session_id: str) -> str:
    d = os.path.join(utils.NAS_ROOT, ".uploads")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return os.path.join(d, session_id + ".part")


def _received(session_id: str) -> int:
    p = _part(session_id)
    return os.path.getsize(p) if os.path.exists(p) else 0


def _clean_uploads(db) -> None:
    limit = datetime.utcnow() - timedelta(hours=UPLOAD_KEEP_HOURS)
    for row in db.query(UploadSession).filter(UploadSession.created_at < limit).all():
        storage._remove_quiet(_part(row.id))
        db.delete(row)
    db.commit()


class UploadStart(BaseModel):
    name: str
    size: int = Field(ge=0)
    path: str = ""                   # 目的資料夾
    subdir: str = ""                 # 上傳整個資料夾時的相對路徑
    space: str = ""
    conflict: str = "ask"            # ask / rename / replace / skip


@router.post("/uploads")
def start_upload(req: UploadStart, user: dict = Depends(get_current_user_obj)):
    if req.conflict not in ("ask", "rename", "replace", "skip"):
        raise HTTPException(status_code=400, detail="衝突處理方式不正確")
    folder = storage.resolve(user, req.path, req.space, need="edit")
    if not os.path.isdir(folder.abs):
        raise HTTPException(status_code=400, detail="目的地不是資料夾")
    for part in [p for p in req.subdir.split("/") if p][:20]:
        folder = folder.child(storage.check_name(part))
        if os.path.isfile(folder.abs):
            raise HTTPException(status_code=409, detail=f"「{part}」已經是檔案，不能當資料夾")
    dest = folder.child(storage.check_name(req.name))
    if os.path.exists(dest.abs) and req.conflict == "ask":
        st = os.stat(dest.abs)
        return {"status": "conflict", "name": req.name, "is_dir": os.path.isdir(dest.abs), "size": st.st_size,
                "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")}
    if os.path.exists(dest.abs) and req.conflict == "skip":
        return {"status": "skipped"}
    db = SessionLocal()
    try:
        _clean_uploads(db)
        # 其他還沒傳完的也先算進去，不能同時開很多個來超過配額
        pending = sum(max(0, s.size) for s in db.query(UploadSession).filter(UploadSession.root == dest.root).all())
        storage.check_quota(dest, req.size + pending)
        row = UploadSession(id=uuid.uuid4().hex, username=user["username"], root=dest.root, path=dest.rel, size=req.size,
                            conflict="rename" if req.conflict == "ask" else req.conflict)
        db.add(row)
        db.commit()
        open(_part(row.id), "wb").close()
        return {"status": "ready", "id": row.id, "received": 0}
    finally:
        db.close()


def _session(session_id: str, user: dict) -> UploadSession:
    db = SessionLocal()
    try:
        row = db.get(UploadSession, session_id) if re.fullmatch(r"[0-9a-f]{32}", session_id) else None
        if not row or row.username != user["username"]:
            raise HTTPException(status_code=404, detail="找不到這個上傳，請重新開始")
        db.expunge(row)
        return row
    finally:
        db.close()


@router.get("/uploads/{session_id}")
def upload_state(session_id: str, user: dict = Depends(get_current_user_obj)):
    row = _session(session_id, user)
    return {"id": row.id, "size": row.size, "received": _received(row.id)}


@router.put("/uploads/{session_id}")
async def upload_chunk(session_id: str, offset: int, request: Request, user: dict = Depends(get_current_user_obj)):
    row = _session(session_id, user)
    have = _received(row.id)
    if offset != have:  # 前一段其實已經收到，或中間漏了：告訴前端從哪裡接著傳
        raise HTTPException(status_code=409, detail={"received": have})
    got = 0
    with open(_part(row.id), "r+b") as f:
        f.seek(offset)
        try:
            async for chunk in request.stream():
                got += len(chunk)
                if got > CHUNK_LIMIT or offset + got > row.size:
                    raise HTTPException(status_code=413, detail="這一段太大，或超過宣告的檔案大小")
                f.write(chunk)
        except HTTPException:
            f.truncate(offset)
            raise
    return {"received": offset + got}


@router.post("/uploads/{session_id}/finish")
def finish_upload(session_id: str, user: dict = Depends(get_current_user_obj)):
    row = _session(session_id, user)
    if _received(row.id) != row.size:
        raise HTTPException(status_code=409, detail={"received": _received(row.id)})
    # 權限可能在上傳途中被收回，所以重新檢查一次
    parent, _, name = row.path.rpartition("/")
    top = storage.resolve(user, _existing_parent(user, row, parent), row.root, need="edit")
    folder = top
    for part in [p for p in parent[len(top.rel):].split("/") if p]:
        folder = folder.child(part)
    os.makedirs(folder.abs, exist_ok=True)
    existed = os.path.exists(os.path.join(folder.abs, name))
    loc = storage.place(user, _part(row.id), folder.child(name), row.conflict)
    _drop_session(row.id)
    storage.record(user, loc, "replace" if existed and row.conflict == "replace" else "upload")
    log_event(user["username"], f"Cloud storage: Uploaded {os.path.basename(loc.abs)}")
    return {"status": "ok", "path": loc.rel, "name": os.path.basename(loc.abs)}


def _existing_parent(user, row, parent: str) -> str:
    """上傳整個資料夾時，中間的資料夾可能還沒建立：往上找到第一個存在的。"""
    base = utils.safe_path("", row.root[2:]) if row.root.startswith("u:") else None
    while base and parent and not os.path.isdir(os.path.join(base, *parent.split("/"))):
        parent = parent.rpartition("/")[0]
    return parent


def _drop_session(session_id: str) -> None:
    db = SessionLocal()
    try:
        db.query(UploadSession).filter(UploadSession.id == session_id).delete()
        db.commit()
    finally:
        db.close()


@router.delete("/uploads/{session_id}")
def cancel_upload(session_id: str, user: dict = Depends(get_current_user_obj)):
    row = _session(session_id, user)
    storage._remove_quiet(_part(row.id))
    _drop_session(row.id)
    return {"status": "ok"}


# ==================== 版本 ====================
@router.get("/versions")
def list_versions(path: str, space: str = "", user: dict = Depends(get_current_user_obj)):
    loc = storage.resolve(user, path, space)
    db = SessionLocal()
    try:
        rows = db.query(FileVersion).filter(FileVersion.root == loc.root, FileVersion.path == loc.rel).order_by(FileVersion.id.desc()).all()
        return [{"id": v.id, "size": v.size, "modified": local_iso(v.modified) if v.modified else None,
                 "replaced_at": local_iso(v.created_at), "by": v.created_by} for v in rows]
    finally:
        db.close()


def _version(version_id: int, space: str, user: dict, need: str):
    db = SessionLocal()
    try:
        v = db.get(FileVersion, version_id)
        if v:
            db.expunge(v)
    finally:
        db.close()
    if not v:
        raise HTTPException(status_code=404, detail="找不到這個版本")
    loc = storage.resolve(user, v.path, v.root, need=need, exists=False)
    src = os.path.join(storage.versions_root(), v.stored)
    if not os.path.exists(src):
        raise HTTPException(status_code=404, detail="這個版本的檔案已經不在")
    return v, loc, src


@router.get("/versions/{version_id}/download")
def download_version(version_id: int, space: str = "", user: dict = Depends(get_current_user_obj)):
    v, loc, src = _version(version_id, space, user, "view")
    stem, ext = os.path.splitext(os.path.basename(loc.rel))
    return FileResponse(src, filename=f"{stem}（舊版 {v.id}）{ext}", media_type="application/octet-stream")


@router.post("/versions/{version_id}/restore")
def restore_version(version_id: int, space: str = "", user: dict = Depends(get_current_user_obj)):
    """把舊版本變回目前的內容；目前的內容也會收成一個版本，所以可以再換回來。"""
    v, loc, src = _version(version_id, space, user, "edit")
    tmp = _part(uuid.uuid4().hex)
    shutil.copy2(src, tmp)
    os.makedirs(os.path.dirname(loc.abs), exist_ok=True)
    storage.place(user, tmp, loc, "replace")
    storage.record(user, loc, "restore_version", f"還原到 {local_iso(v.modified)[:16].replace('T', ' ')} 的內容" if v.modified else "")
    return {"status": "ok"}


# ==================== 活動紀錄 ====================
@router.get("/activity")
def activity(path: str = "", space: str = "", limit: int = 50, user: dict = Depends(get_current_user_obj)):
    """檔案的紀錄；不給 path＝自己空間裡的全部，加上自己在別人空間做的事。"""
    db = SessionLocal()
    try:
        q = db.query(FileActivity)
        if path or space:
            loc = storage.resolve(user, path, space)
            q = q.filter(FileActivity.root == loc.root)
            if loc.rel:
                q = q.filter((FileActivity.path == loc.rel) | FileActivity.path.startswith(loc.rel + "/", autoescape=True))
        else:
            q = q.filter((FileActivity.root == f"u:{user['username']}") | (FileActivity.username == user["username"]))
        rows = q.order_by(FileActivity.id.desc()).limit(max(1, min(limit, 200))).all()
        return [{"time": local_iso(r.timestamp), "user": r.username, "action": r.action, "path": r.path, "detail": r.detail} for r in rows]
    finally:
        db.close()


# ==================== 縮圖 ====================
@router.get("/thumb")
def thumb(path: str, space: str = "", size: int = 320, user: dict = Depends(get_current_user_obj)):
    out = storage.thumbnail(storage.resolve(user, path, space).abs, size)
    if not out:
        raise HTTPException(status_code=404, detail="這個檔案沒有縮圖")
    return FileResponse(out, media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})
