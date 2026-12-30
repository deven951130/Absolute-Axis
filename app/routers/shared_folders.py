"""NAS：共用資料夾與權限、配額總覽、連線密碼（WebDAV）、SMB／NFS 設定產生器、索引與快取。"""
import hashlib
import ipaddress
import os
import re
import secrets
import shutil
import threading

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app import fileindex, shared, storage, utils, writeguard
from app.database import AppPassword, FileShare, SessionLocal, SharedAccess, SharedFolder, User
from app.features import get_setting, require_feature, set_setting
from app.timefmt import local_iso
from app.utils import get_current_user_obj, log_event, require_admin

router = APIRouter(prefix="/api/shared", tags=["shared"])
GB = 1024 ** 3


# ---------- 共用資料夾 ----------
@router.get("/mine")
def my_folders(user: dict = Depends(get_current_user_obj)):
    return shared.mine(user["username"])


@router.get("/folders")
def folders(user: dict = Depends(require_admin)):
    db = SessionLocal()
    try:
        return {"users": [u.username for u in db.query(User).filter(User.status == "Approved").order_by(User.username).all()],
                "folders": [{"id": f.id, "name": f.name, "quota_gb": round(f.quota_bytes / GB, 1), "used": utils.get_dir_size(os.path.join(utils.NAS_ROOT, f"@{f.id}")),
                             "access": {a.username: a.permission for a in db.query(SharedAccess).filter(SharedAccess.folder_id == f.id).all()}} for f in db.query(SharedFolder).order_by(SharedFolder.name).all()]}
    finally:
        db.close()


class FolderRequest(BaseModel):
    name: str
    quota_gb: float = Field(gt=0, le=1_000_000)
    access: dict[str, str] = {}


def _save(db, row: SharedFolder, req: FolderRequest):
    name = storage.check_name(req.name)
    if name == "我的檔案" or db.query(SharedFolder).filter(SharedFolder.name == name, SharedFolder.id != (row.id or 0)).first():
        raise HTTPException(status_code=409, detail="已經有同名的共用資料夾")
    known = {u.username for u in db.query(User).all()}
    if any(u not in known or p not in ("view", "edit") for u, p in req.access.items()):
        raise HTTPException(status_code=400, detail="權限設定不正確")
    row.name, row.quota_bytes = name, int(req.quota_gb * GB)
    db.add(row)
    db.flush()
    db.query(SharedAccess).filter(SharedAccess.folder_id == row.id).delete()
    for u, p in req.access.items():
        db.add(SharedAccess(folder_id=row.id, username=u, permission=p))
    db.commit()


@router.post("/folders")
def create_folder(req: FolderRequest, user: dict = Depends(require_admin)):
    db = SessionLocal()
    try:
        row = SharedFolder()
        _save(db, row, req)
        os.makedirs(os.path.join(utils.NAS_ROOT, f"@{row.id}"), exist_ok=True)
        log_event(user["username"], f"NAS: Created shared folder #{row.id}")
        return {"id": row.id}
    finally:
        db.close()


@router.put("/folders/{fid}")
def update_folder(fid: int, req: FolderRequest, user: dict = Depends(require_admin)):
    db = SessionLocal()
    try:
        row = db.get(SharedFolder, fid)
        if not row:
            raise HTTPException(status_code=404, detail="找不到共用資料夾")
        _save(db, row, req)
        log_event(user["username"], f"NAS: Updated shared folder #{fid}")
        return {"status": "ok"}
    finally:
        db.close()


@router.delete("/folders/{fid}")
def delete_folder(fid: int, user: dict = Depends(require_admin)):
    """只能刪空的：避免一個按鈕清掉大家的檔案。"""
    owner = f"@{fid}"
    db = SessionLocal()
    try:
        row = db.get(SharedFolder, fid)
        if not row:
            raise HTTPException(status_code=404, detail="找不到共用資料夾")
        base = os.path.join(utils.NAS_ROOT, owner)
        if (os.path.isdir(base) and os.listdir(base)) or os.listdir(storage.trash_dir(owner)):
            raise HTTPException(status_code=409, detail="資料夾或它的最近刪除還有檔案，請先移走或清空")
        db.query(SharedAccess).filter(SharedAccess.folder_id == fid).delete()
        db.delete(row)
        db.commit()
    finally:
        db.close()
    for p in (base, storage.trash_dir(owner)):
        if os.path.isdir(p):
            os.rmdir(p)
    storage.delete_owner(owner)
    log_event(user["username"], f"NAS: Deleted shared folder #{fid}")
    return {"status": "ok"}


def _editor(fid: int, user: dict) -> str:
    if shared.access(user["username"], f"@{fid}") != "edit":
        raise HTTPException(status_code=403, detail="需要這個共用資料夾的編輯權限")
    return f"@{fid}"


@router.get("/folders/{fid}/trash")
def folder_trash(fid: int, user: dict = Depends(get_current_user_obj)):
    owner = _editor(fid, user)
    meta = storage.trash_meta(owner)
    return [{"stored": e.name, "path": meta[e.name].path if e.name in meta else e.name, "at": local_iso(meta[e.name].deleted_at) if e.name in meta else None} for e in os.scandir(storage.trash_dir(owner))]


class TrashRequest(BaseModel):
    stored: str
    forever: bool = False


@router.post("/folders/{fid}/trash")
def folder_trash_action(fid: int, req: TrashRequest, user: dict = Depends(get_current_user_obj)):
    owner = _editor(fid, user)
    names = {e.name: e.path for e in os.scandir(storage.trash_dir(owner))}
    if req.stored not in names:
        raise HTTPException(status_code=404, detail="項目已經不在了")
    if req.forever:
        writeguard.check(user["username"])
        storage.purge(owner, req.stored)
        log_event(user["username"], f"NAS: Permanently deleted an item from shared folder #{fid}")
        return {"status": "ok"}
    return {"path": storage.restore({"username": owner}, names[req.stored])}


# ---------- 配額總覽 ----------
@router.get("/quotas")
def quotas(user: dict = Depends(require_admin)):
    db = SessionLocal()
    try:
        rows = [(u.username, u.username, "帳號", u.quota_bytes or 0) for u in db.query(User).order_by(User.username).all()] + [(f"@{f.id}", f.name, "共用資料夾", f.quota_bytes) for f in db.query(SharedFolder).order_by(SharedFolder.name).all()]
    finally:
        db.close()
    out = [{"owner": o, "name": n, "kind": k, "quota": q, "used": utils.get_dir_size(os.path.join(utils.NAS_ROOT, o))} for o, n, k, q in rows]
    disk = shutil.disk_usage(utils.NAS_ROOT)
    return {"rows": out, "promised": sum(r["quota"] for r in out), "disk_total": disk.total, "disk_free": disk.free}


class QuotaRequest(BaseModel):
    owner: str
    quota_gb: float = Field(gt=0, le=1_000_000)


@router.post("/quotas")
def set_quota(req: QuotaRequest, user: dict = Depends(require_admin)):
    db = SessionLocal()
    try:
        row = db.get(SharedFolder, shared.folder_id(req.owner) or 0) if shared.is_group(req.owner) else db.query(User).filter(User.username == req.owner).first()
        if not row:
            raise HTTPException(status_code=404, detail="找不到這個帳號或資料夾")
        row.quota_bytes = int(req.quota_gb * GB)
        db.commit()
    finally:
        db.close()
    log_event(user["username"], f"NAS: Set quota of {req.owner} to {req.quota_gb:g} GB")
    return {"status": "ok"}


# ---------- 連線密碼 ----------
def digest(token: str) -> str:
    """連線密碼是隨機 160 位元，不怕字典攻擊，用 SHA-256 就夠，也不拖慢每個 WebDAV 請求。"""
    return hashlib.sha256(token.encode()).hexdigest()


@router.get("/webdav")
def webdav_status(user: dict = Depends(require_feature("webdav"))):
    db = SessionLocal()
    try:
        return {"enabled": bool(get_setting("webdav_enabled", False)), "passwords": [{"id": p.id, "name": p.name, "read_only": bool(p.read_only), "created": local_iso(p.created_at), "used": local_iso(p.used_at) if p.used_at else None}
                for p in db.query(AppPassword).filter(AppPassword.username == user["username"]).order_by(AppPassword.id).all()]}
    finally:
        db.close()


class Switch(BaseModel):
    on: bool


@router.post("/webdav")
def webdav_switch(req: Switch, user: dict = Depends(require_admin)):
    set_setting("webdav_enabled", req.on)
    log_event(user["username"], f"SECURITY: WebDAV {'enabled' if req.on else 'disabled'}")
    return {"status": "ok"}


class PasswordRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    read_only: bool = True
    password: str = Field("", max_length=1000)
    code: str = Field("", max_length=40)


@router.post("/webdav/passwords")
def create_password(req: PasswordRequest, request: Request, user: dict = Depends(require_feature("webdav"))):
    """連線密碼不會過期、不用兩步驟驗證，所以建立前要再確認網站密碼（開了兩步驟驗證再加驗證碼），
    只偷到登入憑證的人換不到長期的 WebDAV 權限。"""
    from app.routers.security import reconfirm
    reconfirm(user, req.password, req.code, request)
    token = secrets.token_urlsafe(20)
    db = SessionLocal()
    try:
        if db.query(AppPassword).filter(AppPassword.username == user["username"]).count() >= 20:
            raise HTTPException(status_code=409, detail="連線密碼太多了，請先刪除不用的")
        db.add(AppPassword(username=user["username"], name=req.name.strip(), read_only=req.read_only, digest=digest(token)))
        db.commit()
    finally:
        db.close()
    log_event(user["username"], "SECURITY: Created app password")
    return {"password": token}       # 只在這裡出現一次


@router.delete("/webdav/passwords/{pid}")
def delete_password(pid: int, user: dict = Depends(get_current_user_obj)):
    db = SessionLocal()
    try:
        db.query(AppPassword).filter(AppPassword.id == pid, AppPassword.username == user["username"]).delete()
        db.commit()
    finally:
        db.close()
    log_event(user["username"], "SECURITY: Deleted app password")
    return {"status": "ok"}


# ---------- SMB／NFS（只產生設定文字） ----------
class ExportRequest(BaseModel):
    folder_id: int
    host_path: str = Field(pattern=r"^/[A-Za-z0-9._/@-]{1,300}$")     # 主機上 nas 資料夾的完整路徑
    protocol: str = Field(pattern="^(smb|nfs)$")
    write: bool = False
    network: str = "192.168.1.0/24"
    users: str = Field(default="", pattern=r"^[a-z0-9_ -]{0,200}$")    # 主機上的系統帳號


@router.post("/export")
def export(req: ExportRequest, user: dict = Depends(require_admin)):
    db = SessionLocal()
    try:
        f = db.get(SharedFolder, req.folder_id)
    finally:
        db.close()
    if not f:
        raise HTTPException(status_code=404, detail="找不到共用資料夾")
    try:
        net = ipaddress.ip_network(req.network, strict=False)
    except ValueError:
        raise HTTPException(status_code=400, detail="網段格式不正確，例如 192.168.1.0/24")
    if not net.is_private or net.prefixlen < (8 if net.version == 4 else 32) or ".." in req.host_path:
        raise HTTPException(status_code=400, detail="只能開放給內部網段")
    path = f"{req.host_path.rstrip('/')}/@{f.id}"
    if req.protocol == "nfs":
        return {"text": f"# 加到主機的 /etc/exports\n\"{path}\" {net}({'rw' if req.write else 'ro'},sync,no_subtree_check,root_squash)\n\n# 套用\nsudo exportfs -ra"}
    if not req.users.split():
        raise HTTPException(status_code=400, detail="請填至少一個主機上的系統帳號")
    label = re.sub(r"[\[\]%\r\n]", "_", f.name)
    lines = [f"# 加到主機的 /etc/samba/smb.conf", f"[{label}]", f"   path = {path}", f"   valid users = {' '.join(req.users.split())}", f"   read only = {'no' if req.write else 'yes'}", "   guest ok = no", "   smb encrypt = required",
             f"   hosts allow = {net} 127.0.0.1", "   hosts deny = ALL", "   veto files = /.*/", "   follow symlinks = no", "", "# 每個帳號設定一次 SMB 密碼", *[f"sudo smbpasswd -a {u}" for u in req.users.split()], "", "# 檢查設定後套用", "testparm -s && sudo systemctl reload smbd"]
    return {"text": "\n".join(lines)}


# ---------- 索引與快取 ----------
@router.get("/index")
def index_status(user: dict = Depends(require_admin)):
    thumbs = os.path.join(utils.NAS_ROOT, ".thumbs")
    s = list(fileindex.state.values())
    return {"files": sum(x["files"] for x in s), "at": min((x["at"] for x in s), default=None), "seconds": round(sum(x["seconds"] for x in s), 1), "waiting": len(fileindex.dirty), "thumbs": storage.tree_size(thumbs) if os.path.isdir(thumbs) else 0}


@router.post("/index")
def index_rebuild(user: dict = Depends(require_admin)):
    threading.Thread(target=fileindex.rebuild_all, daemon=True).start()
    return {"status": "started"}


@router.delete("/thumbs")
def clear_thumbs(user: dict = Depends(require_admin)):
    """縮圖都能重新產生。"""
    shutil.rmtree(os.path.join(utils.NAS_ROOT, ".thumbs"), ignore_errors=True)
    return {"status": "ok"}


@router.get("/search")
def search_all(q: str, limit: int = 300, user: dict = Depends(get_current_user_obj)):
    """自己的檔案＋有權限的共用資料夾。別人單獨共用給我的檔案不在索引裡，要到「與我共用」找。"""
    words = [w for w in q.lower().split() if w]
    if not words:
        return {"files": [], "more": False}
    groups = {g["owner"]: g["name"] for g in shared.mine(user["username"])}
    me = user["username"]
    from datetime import datetime
    rows, more = fileindex.search([me, *groups], words, max(1, min(limit, 1000)))
    return {"more": more, "files": [{"name": r.path.rpartition("/")[2], "is_dir": bool(r.is_dir), "size": r.size, "mtime": r.mtime, "modified": datetime.fromtimestamp(r.mtime).strftime("%Y-%m-%d %H:%M"),
                                     "ext": "folder" if r.is_dir else os.path.splitext(r.path)[1].lower(), "path": r.path, **({"owner": r.owner, "place": groups[r.owner]} if r.owner != me else {})} for r in rows]}
