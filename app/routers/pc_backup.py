"""電腦備份 API（docs/specs/pc-backup.md）。

每個會員備份自己的電腦，和私有雲共用個人配額。備份程式用帳號密碼登入一次，換到這台電腦專用的金鑰；
之後只用金鑰，而且只能上傳到自己那一台的備份區。
"""
import base64
import hashlib
import json
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

import jwt
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from app import pc_backup as store
from app.config import ALGORITHM, JWT_SECRET
from app.database import PcBackupDevice, User, get_db
from app.models import LoginRequest
from app.routers import auth
from app.timefmt import local_iso
from app.utils import get_current_user_obj, get_dir_size, log_event, safe_path

router = APIRouter(prefix="/api/pc-backup", tags=["pc-backup"])

KEY_PREFIX = "axb_"
MAX_CHUNK = 16 * 1024 * 1024
STALE = timedelta(minutes=10)     # 進行中但這麼久沒動靜＝中斷


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


# ----------------- 網頁（登入的會員，只看得到自己的） -----------------
def _user_id(db: Session, user: dict) -> int:
    return db.query(User).filter(User.username == user["username"]).one().id


def _mine(db: Session, user: dict, device_id: int) -> PcBackupDevice:
    d = db.get(PcBackupDevice, device_id)
    if not d or d.user_id != _user_id(db, user):
        raise HTTPException(status_code=404, detail="找不到這台電腦")
    return d


def _view(d: PcBackupDevice) -> dict:
    t = lambda v: local_iso(v) if v else None
    status = d.status
    if status == "running" and d.last_seen and datetime.utcnow() - d.last_seen > STALE:
        status = "interrupted"
    return {"id": d.id, "name": d.name, "enabled": bool(d.key_hash), "status": status, "message": d.message,
            "last_seen": t(d.last_seen), "last_ok": t(d.last_ok), "files": d.files, "bytes": d.bytes, "used": store.usage(d.folder)}


@router.get("")
def overview(user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    uid = _user_id(db, user)
    rows = db.query(PcBackupDevice).filter(PcBackupDevice.user_id == uid).order_by(PcBackupDevice.id).all()
    return {"devices": [_view(d) for d in rows], "quota_total": user["quota_bytes"],
            "quota_used": get_dir_size(safe_path("", user["username"])) + store.backups_used(db, uid)}


@router.post("/devices/{device_id}/disable")
def disable_device(device_id: int, user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    d = _mine(db, user, device_id)
    d.key_hash = None
    db.commit()
    log_event(user["username"], f"PC-BACKUP: Disabled computer {d.name}")
    return {"status": "ok"}


@router.delete("/devices/{device_id}")
def remove_device(device_id: int, user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    """移除電腦並永久刪除它的備份。先停用金鑰，刪除途中備份程式才不會又傳上來。"""
    d = _mine(db, user, device_id)
    d.key_hash = None
    db.commit()
    store.delete(d.folder, "")
    log_event(user["username"], f"PC-BACKUP: Removed computer {d.name} and its backup")
    db.delete(d)
    db.commit()
    return {"status": "ok"}


@router.delete("/devices/{device_id}/files")
def delete_files(device_id: int, path: str = Query(min_length=1), user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    d = _mine(db, user, device_id)
    store.delete(d.folder, path)
    log_event(user["username"], f"PC-BACKUP: Deleted {os.path.basename(path)} from backup of {d.name}")
    return {"status": "ok"}


@router.get("/devices/{device_id}/files")
def list_files(device_id: int, path: str = "", user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    items = store.listing(_mine(db, user, device_id).folder, path)
    for i in items:
        i["modified"] = datetime.fromtimestamp(i.pop("mtime")).strftime("%Y-%m-%d %H:%M")
    return {"files": items}


class TicketRequest(BaseModel):
    path: str


@router.post("/devices/{device_id}/ticket")
def ticket(device_id: int, req: TicketRequest, user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    d = _mine(db, user, device_id)
    if not os.path.isfile(store.locate(d.folder, req.path)):
        raise HTTPException(status_code=404, detail="找不到檔案")
    log_event(user["username"], f"PC-BACKUP: Downloaded {os.path.basename(req.path)} from {d.name}")
    # 沒有 sub：不能拿來當登入 token
    claims = {"pur": "pc-backup", "d": d.folder, "p": req.path, "exp": datetime.now(timezone.utc) + timedelta(minutes=10)}
    return {"url": f"/api/pc-backup/download?t={jwt.encode(claims, JWT_SECRET, algorithm=ALGORITHM)}"}


@router.get("/download")
def download(t: str, db: Session = Depends(get_db)):
    try:
        claims = jwt.decode(t, JWT_SECRET, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        claims = {}
    d = db.query(PcBackupDevice).filter(PcBackupDevice.folder == claims.get("d")).first() if claims.get("pur") == "pc-backup" else None
    if not d:
        raise HTTPException(status_code=401, detail="下載時間已過，請重新按下載")
    p = store.locate(d.folder, claims["p"])
    if not os.path.isfile(p):
        raise HTTPException(status_code=404, detail="找不到檔案")
    return FileResponse(p, filename=os.path.basename(p), media_type="application/octet-stream")


# ----------------- 電腦上的備份程式 -----------------
class AgentLogin(LoginRequest):
    computer: str = Field(min_length=1, max_length=40)
    machine: str = Field(pattern=r"^[0-9a-f]{32}$")
    otp: str = Field(default="", max_length=64)     # 兩步驟驗證碼；由 auth.login 檢查


@router.post("/agent/login")
def agent_login(req: AgentLogin, request: Request, db: Session = Depends(get_db)):
    """用帳號密碼換這台電腦專用的金鑰。同一台電腦（machine 相同）沿用原本的備份，舊金鑰失效。"""
    username = auth.login(req, request, db)["username"]     # 密碼、鎖定、審核狀態都用網站登入的規則
    name = req.computer.strip()
    if not name:
        raise HTTPException(status_code=400, detail="沒有電腦名稱")
    uid = _user_id(db, {"username": username})
    d = db.query(PcBackupDevice).filter(PcBackupDevice.user_id == uid, PcBackupDevice.machine == req.machine).first()
    if d:
        name = d.name
    else:
        taken = {n for n, in db.query(PcBackupDevice.name).filter(PcBackupDevice.user_id == uid)}
        base, i = name, 2
        while name in taken:        # 兩台電腦同名：加上編號，在網頁上才分得出來
            name, i = f"{base}（{i}）", i + 1
        d = PcBackupDevice(user_id=uid, name=name, machine=req.machine, folder=uuid.uuid4().hex)
        db.add(d)
    key = KEY_PREFIX + secrets.token_urlsafe(32)
    d.key_hash = _hash(key)
    db.commit()
    log_event(username, f"PC-BACKUP: Signed in on computer {name}")
    return {"id": d.id, "name": name, "key": key}


def _device(authorization: str = Header(None), db: Session = Depends(get_db)) -> PcBackupDevice:
    key = (authorization or "").removeprefix("Bearer ")
    d = db.query(PcBackupDevice).filter(PcBackupDevice.key_hash == _hash(key)).first() if key.startswith(KEY_PREFIX) else None
    owner = db.get(User, d.user_id) if d else None
    if not owner or owner.status != "Approved":
        raise HTTPException(status_code=401, detail="登入已失效")
    now = datetime.utcnow()
    if not d.last_seen or now - d.last_seen > timedelta(minutes=1):
        d.last_seen = now
        db.commit()
    return d


@router.get("/agent/me")
def agent_me(d: PcBackupDevice = Depends(_device), db: Session = Depends(get_db)):
    owner = db.get(User, d.user_id)
    return {"name": d.name, "username": owner.username, "quota_total": owner.quota_bytes, "quota_left": max(0, store.quota_left(db, owner))}


@router.post("/agent/logout")
def agent_logout(d: PcBackupDevice = Depends(_device), db: Session = Depends(get_db)):
    d.key_hash = None
    db.commit()
    return {"status": "ok"}


class FileMeta(BaseModel):
    path: str
    size: int = Field(ge=0)
    mtime_ns: int


class CheckRequest(BaseModel):
    files: list[FileMeta] = Field(max_length=500)


@router.post("/agent/check")
def agent_check(req: CheckRequest, d: PcBackupDevice = Depends(_device), db: Session = Depends(get_db)):
    """回傳要上傳的檔案：i＝清單裡的第幾個，offset＝從哪裡續傳；error＝這個路徑不能備份。"""
    need, left = [], store.quota_left(db, db.get(User, d.user_id))
    for i, f in enumerate(req.files):
        try:
            offset = store.resume_offset(d.folder, f.path, f.size, f.mtime_ns)
            if offset is None:
                continue
            grow = store.growth(d.folder, f.path, f.size, offset)
            if grow > max(0, left):     # 先說放不下，備份程式就不會白傳；後面比較小的檔案仍然可以備份
                need.append({"i": i, "error": store.QUOTA_FULL})
                continue
            left -= grow
            need.append({"i": i, "offset": offset})
        except HTTPException as e:
            need.append({"i": i, "error": e.detail})
    return {"need": need}


class ChunkMeta(FileMeta):
    offset: int = Field(ge=0)
    sha256: str


@router.post("/agent/upload")
async def agent_upload(request: Request, x_axis_meta: str = Header(), d: PcBackupDevice = Depends(_device), db: Session = Depends(get_db)):
    """X-Axis-Meta＝base64(JSON)：檔名可能有中文，不能直接放標頭，也不放網址（會留在連線紀錄）。"""
    try:
        meta = ChunkMeta(**json.loads(base64.b64decode(x_axis_meta)))
    except (ValueError, TypeError, ValidationError):
        raise HTTPException(status_code=400, detail="檔案資訊格式不正確")
    folder, owner, data = d.folder, db.get(User, d.user_id), bytearray()
    async for piece in request.stream():
        data += piece
        if len(data) > MAX_CHUNK:
            raise HTTPException(status_code=413, detail="一次傳太多資料")
    left = await run_in_threadpool(store.quota_left, db, owner)
    done = await run_in_threadpool(store.write_chunk, folder, meta.path, meta.size, meta.mtime_ns, meta.offset, meta.sha256, bytes(data), left)
    return {"done": done}


class ReportRequest(BaseModel):
    status: Literal["running", "ok", "partial", "error"]
    message: Optional[str] = Field(default=None, max_length=2000)
    files: int = Field(default=0, ge=0)
    bytes: int = Field(default=0, ge=0)


@router.post("/agent/report")
def agent_report(req: ReportRequest, d: PcBackupDevice = Depends(_device), db: Session = Depends(get_db)):
    now = datetime.utcnow()
    d.status, d.message, d.last_seen = req.status, req.message, now
    if req.status in ("ok", "partial"):
        d.files, d.bytes = req.files, req.bytes
        store.clean_parts(d.folder)
    if req.status == "ok":
        d.last_ok = now
    db.commit()
    return {"status": "ok"}
