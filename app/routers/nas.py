import os
import shutil
import aiofiles
import jwt
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, HTTPException, Depends, UploadFile, File, Form
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.models import ItemRequest, ShareRequest, ToggleRequest
from app.utils import get_current_user_obj, safe_path, get_dir_size, log_event
from app.config import ALGORITHM, JWT_SECRET, NAS_ROOT
from app.pc_backup import backups_used
from app.database import get_db, User, FileStar, FileShare

router = APIRouter(prefix="/api/nas", tags=["nas"])


def _quota_used(db: Session, username: str) -> int:
    """私有雲檔案＋電腦備份，兩者共用個人配額（docs/specs/pc-backup.md）。"""
    uid = db.query(User.id).filter(User.username == username).scalar()
    return get_dir_size(safe_path("", username)) + backups_used(db, uid)


@router.get("/list")
def list_nas_files(path: str = "", mode: str = "drive", user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    try:
        u = user["username"]
        items = []
        user_root = safe_path("", u)
        
        if mode == "drive":
            t = safe_path(path, u)
            if not os.path.exists(t): 
                return {"files": [], "quota_used": _quota_used(db, u), "quota_total": user["quota_bytes"]}
            
            starred_paths = [s.path for s in db.query(FileStar).filter(FileStar.username == u).all()]
            shared_paths = [s.path for s in db.query(FileShare).filter(FileShare.owner == u).all()]

            for e in os.scandir(t):
                try:
                    if e.name.startswith("."): continue
                    s = e.stat()
                    full_rel = (path.strip("/") + "/" + e.name).strip("/")
                    items.append({
                        "name": e.name, 
                        "is_dir": e.is_dir(), 
                        "size": s.st_size,
                        "modified": datetime.fromtimestamp(s.st_mtime).strftime("%Y-%m-%d %H:%M"),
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
                            "ext": os.path.splitext(p)[1].lower(), "path": s.path, "starred": True
                        })
                except: continue
                        
        elif mode == "shared":
            shares = db.query(FileShare).filter(FileShare.target == u).all()
            for sh in shares:
                try:
                    p = safe_path(sh.path, sh.owner)
                    if os.path.exists(p):
                        stat = os.stat(p)
                        items.append({
                            "name": os.path.basename(p), "is_dir": os.path.isdir(p), 
                            "size": stat.st_size, "modified": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"), 
                            "ext": os.path.splitext(p)[1].lower(), "path": sh.path, "owner": sh.owner
                        })
                except: continue
                        
        elif mode == "trash":
            trash_dir = os.path.join(NAS_ROOT, ".trash", u)
            if os.path.exists(trash_dir):
                for e in os.scandir(trash_dir):
                    try:
                        s = e.stat()
                        items.append({
                            "name": e.name, "is_dir": e.is_dir(), "size": s.st_size, 
                            "modified": datetime.fromtimestamp(s.st_mtime).strftime("%Y-%m-%d %H:%M"), 
                            "ext": os.path.splitext(e.name)[1].lower()
                        })
                    except: continue
                    
        elif mode == "recent":
            all_files = []
            for r, d, f_names in os.walk(user_root):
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
                "ext": os.path.splitext(x["name"])[1].lower(), "path": x["path"]
            } for x in all_files[:20]]

        return {
            "files": items if mode == "recent" else sorted(items, key=lambda x: (not x["is_dir"], x["name"].lower())),
            "quota_used": _quota_used(db, u),
            "quota_total": user["quota_bytes"]
        }
    except Exception as overall_ex:
        print(f"Overall NAS List Error: {overall_ex}")
        raise HTTPException(status_code=500, detail=f"Server internal error: {str(overall_ex)}")


@router.post("/toggle_star")
def toggle_star(req: ToggleRequest, user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    u = user["username"]
    existing = db.query(FileStar).filter(FileStar.username == u, FileStar.path == req.path).first()
    if existing:
        db.delete(existing)
    else:
        db.add(FileStar(username=u, path=req.path))
    db.commit()
    return {"status": "ok"}


@router.get("/users")
def list_share_users(user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    users = db.query(User).filter(User.username != user["username"]).all()
    return [{"username": u.username, "avatar": u.avatar} for u in users]


@router.post("/share")
def share_file(req: ShareRequest, user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    u = user["username"]
    # 重複分享防護：避免對同一目標重複建立記錄
    existing = db.query(FileShare).filter(
        FileShare.owner == u,
        FileShare.path == req.path,
        FileShare.target == req.target_user
    ).first()
    if existing:
        return {"status": "already_shared"}
    db.add(FileShare(owner=u, path=req.path, target=req.target_user))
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


@router.post("/trash")
def move_to_trash(req: ToggleRequest, user: dict = Depends(get_current_user_obj)):
    u = user["username"]
    src = _not_drive_root(safe_path(req.path, u), u)
    dst_dir = os.path.join(NAS_ROOT, ".trash", u)
    if not os.path.exists(dst_dir): 
        os.makedirs(dst_dir, mode=0o700)
    base = os.path.basename(src)
    dst = os.path.join(dst_dir, base)
    if os.path.exists(dst): 
        dst = os.path.join(dst_dir, f"{datetime.now().strftime('%m%d%H%M')}_{base}")
    if os.path.exists(src): 
        shutil.move(src, dst)
    return {"status": "ok"}


@router.post("/restore")
def restore_from_trash(req: ToggleRequest, user: dict = Depends(get_current_user_obj)):
    u = user["username"]
    trash_src = _trash_item(u, req.path)
    name = os.path.basename(trash_src)
    user_root = safe_path("", u)
    dst = os.path.join(user_root, name)
    if os.path.exists(trash_src):
        if os.path.exists(dst):
            dst = os.path.join(user_root, f"restored_{name}")
        shutil.move(trash_src, dst)
    return {"status": "ok"}


@router.post("/mkdir")
def make_dir(req: ItemRequest, user: dict = Depends(get_current_user_obj)):
    p = safe_path(os.path.join(req.path, req.name), user["username"])
    if not os.path.exists(p): os.makedirs(p)
    log_event(user["username"], f"Cloud storage: Created folder {req.name}")
    return {"status": "ok"}


@router.post("/upload")
async def upload_nas(path: str = Form(""), file: UploadFile = File(...), user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    u = user["username"]
    if _quota_used(db, u) + file.size > user["quota_bytes"]:
        limit_gb = round(user["quota_bytes"] / 1073741824, 1)
        raise HTTPException(status_code=400, detail=f"Quota Exceeded (Limit {limit_gb}GB)")
    t = safe_path(os.path.join(path, file.filename), u)
    # 使用 aiofiles 非同步寫入，避免阻塞 FastAPI event loop
    async with aiofiles.open(t, "wb") as b:
        while chunk := await file.read(1024 * 1024):  # 每次讀取 1MB
            await b.write(chunk)
    log_event(u, f"Cloud storage: Uploaded {file.filename}")
    return {"status": "ok"}


def _readable_path(path: str, owner: Optional[str], username: str, db: Session) -> str:
    """自己的檔案，或別人共用給我的檔案；回傳實際路徑。"""
    target_owner = owner or username
    if target_owner != username:
        shared = db.query(FileShare).filter(FileShare.owner == target_owner, FileShare.path == path, FileShare.target == username).first()
        if not shared:
            raise HTTPException(status_code=403, detail="Access Denied")
    p = safe_path(path, target_owner)
    if not os.path.isfile(p):
        raise HTTPException(status_code=404, detail="找不到檔案，可能已被移動或刪除")
    return p


@router.get("/download")
def download_nas(path: str, owner: Optional[str] = None, user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    u = user["username"]
    p = _readable_path(path, owner, u, db)
    log_event(u, f"Cloud storage: Downloaded {os.path.basename(path)}")
    return FileResponse(p, filename=os.path.basename(path))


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
    owner: Optional[str] = None


@router.post("/ticket")
def create_ticket(req: TicketRequest, user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    p = _readable_path(req.path, req.owner, user["username"], db)
    claims = {"pur": "file", "u": user["username"], "o": req.owner or None, "p": req.path,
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
    if not db.query(User).filter(User.username == claims["u"]).first():
        raise HTTPException(status_code=401, detail="連結不正確")
    p = _readable_path(claims["p"], claims.get("o"), claims["u"], db)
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
    p = trash_path if os.path.exists(trash_path) else _not_drive_root(safe_path(req.path, u), u)
    if os.path.exists(p):
        if os.path.isdir(p): shutil.rmtree(p)
        else: os.remove(p)
        log_event(u, f"Cloud storage: Permanently deleted {os.path.basename(p)}")
    return {"status": "ok"}
