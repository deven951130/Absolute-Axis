import os
import uuid
import aiofiles
import jwt
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, HTTPException, Depends, UploadFile, File, Form
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.timefmt import local_iso
from app.models import ItemRequest, ShareRequest, ToggleRequest
from app import storage, writeguard
from app.utils import get_current_user_obj, safe_path, get_dir_size, log_event
from app.config import ALGORITHM, JWT_SECRET, NAS_ROOT
from app.database import get_db, User, FileStar, FileShare

router = APIRouter(prefix="/api/nas", tags=["nas"])

@router.get("/list")
def list_nas_files(path: str = "", mode: str = "drive", space: str = "", user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    try:
        u = user["username"]
        items = []
        user_root = safe_path("", u)
        
        if mode == "drive":
            here = storage.resolve(user, path, space)
            t, path = here.abs, here.rel
            if not os.path.isdir(t):
                raise HTTPException(status_code=400, detail="這不是資料夾")
            
            mine = here.root == f"u:{u}"  # 別人的空間裡同名的檔案，不能套用自己的星號與共用標記
            starred_paths = {s.path for s in db.query(FileStar).filter(FileStar.username == u).all()} if mine else set()
            shared_paths = {s.path for s in db.query(FileShare).filter(FileShare.owner == u).all()} if mine else set()

            for e in os.scandir(t):
                try:
                    if e.name.startswith("."): continue
                    s = e.stat()
                    full_rel = (path.strip("/") + "/" + e.name).strip("/")
                    items.append({
                        "name": e.name, 
                        "is_dir": e.is_dir(), 
                        "size": s.st_size,
                        "modified": datetime.fromtimestamp(s.st_mtime).strftime("%Y-%m-%d %H:%M"), "mtime": int(s.st_mtime),
                        "path": full_rel,
                        "ext": os.path.splitext(e.name)[1].lower() if not e.is_dir() else "folder",
                        "starred": full_rel in starred_paths,
                        "shared": full_rel in shared_paths
                    })
                except Exception as ex:
                    print(f"Error scanning entry {e.name}: {ex}")
                    continue
                
        elif mode == "starred":
            stars = db.query(FileStar).filter(FileStar.username == u).all()
            for s in stars:
                try:
                    p = safe_path(s.path, u)
                    if os.path.exists(p):
                        stat = os.stat(p)
                        items.append({
                            "name": os.path.basename(p), "is_dir": os.path.isdir(p), 
                            "size": stat.st_size, "modified": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"), 
                            "ext": os.path.splitext(p)[1].lower(), "path": s.path, "starred": True, "mtime": int(stat.st_mtime)
                        })
                except: continue
                        
        elif mode == "shared":
            shares = db.query(FileShare).filter(FileShare.target == u).all()
            for sh in shares:
                if not storage.active(sh.expires_at):
                    continue
                try:
                    p = safe_path(sh.path, sh.owner)
                    if os.path.exists(p):
                        stat = os.stat(p)
                        items.append({
                            "name": os.path.basename(p), "is_dir": os.path.isdir(p), 
                            "size": stat.st_size, "modified": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"), 
                            "ext": os.path.splitext(p)[1].lower(), "path": sh.path, "owner": sh.owner, "share_id": sh.id,
                            "permission": sh.permission or "view", "mtime": int(stat.st_mtime)
                        })
                except: continue
                        
        elif mode == "trash":
            trash_dir = os.path.join(NAS_ROOT, ".trash", u)
            storage.purge_expired(u)
            meta, days = storage.trash_meta(u), storage.retention()["trash_days"]
            if os.path.exists(trash_dir):
                for e in os.scandir(trash_dir):
                    try:
                        s = e.stat()
                        t = meta.get(e.name)
                        items.append({
                            "path": e.name, "mtime": int(s.st_mtime),
                            "original": t.path if t else None,
                            "deleted_at": local_iso(t.deleted_at) if t else None,
                            "days_left": max(0, days - (datetime.utcnow() - t.deleted_at).days) if t and days else None,
                            "name": e.name, "is_dir": e.is_dir(), "size": s.st_size,
                            "modified": datetime.fromtimestamp(s.st_mtime).strftime("%Y-%m-%d %H:%M"), 
                            "ext": os.path.splitext(e.name)[1].lower()
                        })
                    except: continue
                    
        elif mode == "recent":
            all_files = []
            for r, d, f_names in os.walk(user_root):
                d[:] = [x for x in d if not x.startswith(".")]
                for f in f_names:
                    try:
                        if f.startswith("."): continue
                        p = os.path.join(r, f)
                        s = os.stat(p)
                        all_files.append({
                            "name": f, "is_dir": False, "size": s.st_size, 
                            "mtime": s.st_mtime, "path": os.path.relpath(p, user_root).replace(os.sep, "/")
                        })
                    except: continue
            all_files.sort(key=lambda x: x["mtime"], reverse=True)
            items = [{
                "name": x["name"], "is_dir": x["is_dir"], "size": x["size"], 
                "modified": datetime.fromtimestamp(x["mtime"]).strftime("%Y-%m-%d %H:%M"), 
                "ext": os.path.splitext(x["name"])[1].lower(), "path": x["path"], "mtime": int(x["mtime"])
            } for x in all_files[:20]]

        return {
            "files": items if mode == "recent" else sorted(items, key=lambda x: (not x["is_dir"], x["name"].lower())),
            "quota_used": get_dir_size(user_root), 
            "quota_total": user["quota_bytes"],
            "permission": here.perm if mode == "drive" else None,
        }
    except HTTPException:
        raise
    except Exception as overall_ex:
        print(f"Overall NAS List Error: {overall_ex}")
        raise HTTPException(status_code=500, detail=f"Server internal error: {str(overall_ex)}")


@router.post("/toggle_star")
def toggle_star(req: ToggleRequest, user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    u = user["username"]
    rel = storage.resolve(user, req.path).rel
    existing = db.query(FileStar).filter(FileStar.username == u, FileStar.path == rel).first()
    if existing:
        db.delete(existing)
    else:
        db.add(FileStar(username=u, path=rel))
    db.commit()
    return {"status": "ok"}


@router.get("/users")
def list_share_users(user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    users = db.query(User).filter(User.username != user["username"]).all()
    return [{"username": u.username, "avatar": u.avatar} for u in users]


@router.post("/share")
def share_file(req: ShareRequest, user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    u = user["username"]
    rel = storage.resolve(user, req.path).rel
    # 重複分享防護：避免對同一目標重複建立記錄
    existing = db.query(FileShare).filter(
        FileShare.owner == u,
        FileShare.path == rel,
        FileShare.target == req.target_user
    ).first()
    if existing:
        return {"status": "already_shared"}
    db.add(FileShare(owner=u, path=rel, target=req.target_user))
    db.commit()
    return {"status": "ok"}


def _trash_item(username: str, path: str) -> str:
    """垃圾桶裡的項目（只取最後一段名稱）。

    名稱是 "" / "." / ".." 時會指到垃圾桶本身或上一層（所有人的垃圾桶），一律拒絕。
    """
    name = os.path.basename(path)
    if name in ("", ".", ".."):
        raise HTTPException(status_code=400, detail="名稱不正確")
    return os.path.join(NAS_ROOT, ".trash", username, name)


def _not_drive_root(p: str, username: str) -> str:
    """不能把整個雲端硬碟丟進垃圾桶或刪除。"""
    if p == safe_path("", username):
        raise HTTPException(status_code=400, detail="不能對整個雲端硬碟執行這個操作")
    return p


def _own(username: str, path: str, exists: bool = True) -> storage.Loc:
    return storage.resolve({"username": username}, path, "", need="edit", exists=exists)


@router.post("/trash")
def move_to_trash(req: ToggleRequest, user: dict = Depends(get_current_user_obj)):
    storage.trash(user, _own(user["username"], req.path))
    return {"status": "ok"}


@router.post("/restore")
def restore_from_trash(req: ToggleRequest, user: dict = Depends(get_current_user_obj)):
    src = _trash_item(user["username"], req.path)
    if os.path.exists(src):
        storage.restore(user, src)
    return {"status": "ok"}


class MkdirRequest(ItemRequest):
    space: str = ""


@router.post("/mkdir")
def make_dir(req: MkdirRequest, user: dict = Depends(get_current_user_obj)):
    loc = storage.resolve(user, req.path, req.space, need="edit").child(storage.check_name(req.name))
    if os.path.exists(loc.abs):
        raise HTTPException(status_code=409, detail=f"這裡已經有「{req.name}」")
    os.makedirs(loc.abs)
    storage.record(user, loc, "mkdir")
    log_event(user["username"], f"Cloud storage: Created folder {req.name}")
    return {"status": "ok"}


@router.post("/upload")
async def upload_nas(path: str = Form(""), file: UploadFile = File(...), user: dict = Depends(get_current_user_obj)):
    """單次上傳（舊介面，給腳本用）；網頁改用 /api/cloud/uploads 分段上傳。同名時舊檔收成版本。"""
    u = user["username"]
    loc = _own(u, path).child(storage.check_name(os.path.basename(file.filename or "")))
    storage.check_quota(loc, file.size or 0)
    tmp = os.path.join(storage.versions_root(), uuid.uuid4().hex + ".tmp")
    # 使用 aiofiles 非同步寫入，避免阻塞 FastAPI event loop
    async with aiofiles.open(tmp, "wb") as b:
        while chunk := await file.read(1024 * 1024):  # 每次讀取 1MB
            await b.write(chunk)
    loc = storage.place(user, tmp, loc, "replace")
    storage.record(user, loc, "upload")
    log_event(u, f"Cloud storage: Uploaded {file.filename}")
    return {"status": "ok"}


def _file(user: dict, path: str, space: str) -> storage.Loc:
    loc = storage.resolve(user, path, space)
    if not os.path.isfile(loc.abs):
        raise HTTPException(status_code=404, detail="找不到檔案，可能已被移動或刪除")
    return loc


@router.get("/download")
def download_nas(path: str, owner: Optional[str] = None, space: str = "", user: dict = Depends(get_current_user_obj)):
    loc = _file(user, path, space or (f"u:{owner}" if owner else ""))
    name = os.path.basename(loc.abs)
    log_event(user["username"], f"Cloud storage: Downloaded {name}")
    return FileResponse(loc.abs, filename=name)


# ----------------- 預覽與下載用的短效網址 -----------------
# <img>／<video>／<iframe> 不能帶 Authorization 標頭。改用只能讀「這一個檔案」的短效票證，
# 瀏覽器就能邊下載邊播（Range），不必先把整個檔案讀進記憶體。
# 票證沒有 sub：不能拿來當登入 token（get_current_user_obj 會拒絕）。
TICKET_MINUTES = 240
# 只有這些類型會在瀏覽器裡直接顯示；其他（含 html、svg，可夾帶程式碼）一律當附件下載
INLINE_TYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp",
    ".avif": "image/avif", ".bmp": "image/bmp",
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/mp4", ".webm": "video/webm", ".ogv": "video/ogg", ".mkv": "video/x-matroska",
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".wav": "audio/wav", ".flac": "audio/flac", ".ogg": "audio/ogg", ".opus": "audio/ogg",
    ".pdf": "application/pdf",
}


class TicketRequest(BaseModel):
    path: str
    space: str = ""


@router.post("/ticket")
def create_ticket(req: TicketRequest, user: dict = Depends(get_current_user_obj)):
    p = _file(user, req.path, req.space).abs
    claims = {"pur": "file", "u": user["username"], "s": req.space, "p": req.path,
              "exp": datetime.now(timezone.utc) + timedelta(minutes=TICKET_MINUTES)}
    return {
        "url": f"/api/nas/stream?t={jwt.encode(claims, JWT_SECRET, algorithm=ALGORITHM)}",
        "mime": INLINE_TYPES.get(os.path.splitext(p)[1].lower()),
        "size": os.path.getsize(p),
    }


@router.get("/stream")
def stream_file(t: str, dl: int = 0, db: Session = Depends(get_db)):
    try:
        claims = jwt.decode(t, JWT_SECRET, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="連結已過期，請重新開啟檔案")
    if claims.get("pur") != "file" or not claims.get("u"):
        raise HTTPException(status_code=401, detail="連結不正確")
    # 每次都重查：帳號被刪或共用被取消後，還沒過期的票證也不能用
    row = db.query(User).filter(User.username == claims["u"]).first()
    if not row:
        raise HTTPException(status_code=401, detail="連結不正確")
    p = _file({"username": row.username, "role": row.role}, claims["p"], claims.get("s") or "").abs
    name = os.path.basename(p)
    mime = INLINE_TYPES.get(os.path.splitext(p)[1].lower())
    headers = {"Cache-Control": "private, max-age=3600"}
    if dl or not mime:
        if dl:
            log_event(claims["u"], f"Cloud storage: Downloaded {name}")
        return FileResponse(p, filename=name, media_type="application/octet-stream", headers=headers)
    return FileResponse(p, filename=name, media_type=mime, content_disposition_type="inline", headers=headers)


@router.post("/delete")
def delete_nas(req: ToggleRequest, user: dict = Depends(get_current_user_obj)):
    u = user["username"]
    trash_path = _trash_item(u, req.path)
    writeguard.check(u)
    if os.path.exists(trash_path):
        storage.purge(u, os.path.basename(trash_path))
    else:
        loc = _own(u, req.path, exists=False)
        _not_drive_root(loc.abs, u)
        if not os.path.exists(loc.abs):
            return {"status": "ok"}
        # 沒有經過垃圾桶的直接刪除：先丟進垃圾桶再清掉，共用、連結與紀錄一起處理
        storage.purge(u, storage.trash(user, loc))
    log_event(u, f"Cloud storage: Permanently deleted {os.path.basename(req.path)}")
    return {"status": "ok"}
