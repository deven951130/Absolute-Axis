"""分享連結：給沒有 Axis 帳號的人下載檔案。

安全預設：
- 只有管理員能建立（features.share_links 可開放給會員）。
- 預設要登入 Axis 才能開；要給外人時，建立的人必須自己關掉「需要登入」。
- 一定有到期日（最長 90 天），可加密碼、限制下載次數，隨時撤銷。
- 代碼只存 SHA-256；撤銷、過期、不存在一律回同一個訊息，不能用來試探。
"""
import hashlib
import os
import secrets
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import quote

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field

from app import storage
from app.config import ALGORITHM, BASE_PATH, JWT_SECRET
from app.database import SessionLocal, ShareLink, User
from app.features import can_use, is_admin, require_feature
from app.routers.auth import _client_ip
from app.routers.cloud import zip_entries, zip_stream
from app.timefmt import local_iso
from app.utils import get_current_user_obj, get_current_user_obj_optional, get_password_hash, log_event, verify_password

router = APIRouter(tags=["share-links"])
GONE = "這個連結不存在、已到期或已被撤銷"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class LinkCreate(BaseModel):
    path: str
    days: int = Field(default=7, ge=1, le=90)
    password: Optional[str] = Field(default=None, max_length=72)
    login_required: bool = True
    max_downloads: Optional[int] = Field(default=None, ge=1, le=100000)


def _row(r: ShareLink) -> dict:
    state = "revoked" if r.revoked_at else "expired" if not storage.active(r.expires_at) else \
        "used" if r.max_downloads and r.downloads >= r.max_downloads else "active"
    return {"id": r.id, "path": r.path, "state": state, "login_required": bool(r.login_required), "has_password": bool(r.password_hash),
            "expires_at": local_iso(r.expires_at), "downloads": r.downloads, "max_downloads": r.max_downloads, "created_by": r.created_by}


@router.get("/api/cloud/links")
def list_links(path: str = "", user: dict = Depends(get_current_user_obj)):
    db = SessionLocal()
    try:
        q = db.query(ShareLink).filter(ShareLink.root == f"u:{user['username']}")
        if path:
            q = q.filter(ShareLink.path == storage.resolve(user, path).rel)
        return {"can_create": can_use(user, "share_links"), "links": [_row(r) for r in q.order_by(ShareLink.id.desc()).limit(200).all()]}
    finally:
        db.close()


@router.post("/api/cloud/links")
def create_link(req: LinkCreate, user: dict = Depends(require_feature("share_links"))):
    loc = storage.resolve(user, req.path)
    if not loc.rel:
        raise HTTPException(status_code=400, detail="不能分享整個雲端硬碟，請選檔案或資料夾")
    if req.password is not None and len(req.password) < 6:
        raise HTTPException(status_code=400, detail="連結密碼至少 6 個字")
    token = secrets.token_urlsafe(24)
    db = SessionLocal()
    try:
        row = ShareLink(token_hash=_hash(token), root=loc.root, path=loc.rel, created_by=user["username"],
                        password_hash=get_password_hash(req.password) if req.password else None, login_required=int(req.login_required),
                        expires_at=datetime.utcnow() + timedelta(days=req.days), max_downloads=req.max_downloads)
        db.add(row)
        db.commit()
        out = _row(row)
    finally:
        db.close()
    storage.record(user, loc, "link", f"{req.days} 天、{'需要登入' if req.login_required else '任何人'}{'、有密碼' if req.password else ''}")
    log_event(user["username"], f"SECURITY: Share link #{out['id']} created")
    return {**out, "url": f"/s/{token}"}   # 完整網址只在這裡出現一次


@router.post("/api/cloud/links/{link_id}/revoke")
def revoke_link(link_id: int, user: dict = Depends(get_current_user_obj)):
    db = SessionLocal()
    try:
        row = db.get(ShareLink, link_id)
        if not row or not (row.root == f"u:{user['username']}" or is_admin(user)):
            raise HTTPException(status_code=404, detail="找不到這個連結")
        row.revoked_at = row.revoked_at or datetime.utcnow()
        db.commit()
    finally:
        db.close()
    log_event(user["username"], f"SECURITY: Share link #{link_id} revoked")
    return {"status": "ok"}


# ==================== 開啟連結的人 ====================
_fails = defaultdict(list)       # (連結, IP) → 密碼錯誤時間
FAIL_MAX, FAIL_WINDOW = 5, 600


def _open(token: str, user: Optional[dict]) -> ShareLink:
    db = SessionLocal()
    try:
        row = db.query(ShareLink).filter(ShareLink.token_hash == _hash(token)).first()
        if row:
            owner = db.query(User).filter(User.username == row.root[2:]).first()
            db.expunge(row)
    finally:
        db.close()
    if not row or not owner or _row(row)["state"] != "active":
        raise HTTPException(status_code=404, detail=GONE)
    if row.login_required and not user:
        raise HTTPException(status_code=401, detail="這個連結要先登入 Axis 才能開")
    return row


def _loc(row: ShareLink) -> storage.Loc:
    loc = storage._loc(row.root[2:], row.path, row.root, "view")
    if not os.path.exists(loc.abs):
        raise HTTPException(status_code=404, detail=GONE)
    return loc


class OpenRequest(BaseModel):
    password: str = ""


@router.post("/api/public/links/{token}")
def open_link(token: str, req: OpenRequest, request: Request, user: Optional[dict] = Depends(get_current_user_obj_optional)):
    row = _open(token, user)
    if row.password_hash:
        key, now = (row.id, _client_ip(request)), time.time()
        _fails[key] = [t for t in _fails[key] if now - t < FAIL_WINDOW]
        if len(_fails[key]) >= FAIL_MAX:
            raise HTTPException(status_code=429, detail="密碼錯誤次數過多，請 10 分鐘後再試")
        if not req.password:
            return {"need_password": True}
        if not verify_password(req.password, row.password_hash):
            _fails[key].append(now)
            raise HTTPException(status_code=403, detail="密碼不正確")
    loc = _loc(row)
    is_dir = os.path.isdir(loc.abs)
    pass_ = jwt.encode({"pur": "link", "id": row.id, "exp": datetime.now(timezone.utc) + timedelta(minutes=30)}, JWT_SECRET, algorithm=ALGORITHM)
    return {"need_password": False, "name": os.path.basename(loc.abs), "is_dir": is_dir, "size": storage.tree_size(loc.abs),
            "expires_at": local_iso(row.expires_at), "url": f"/api/public/links/{token}/download?t={pass_}"}


@router.get("/api/public/links/{token}/download")
def download_link(token: str, t: str):
    try:
        claims = jwt.decode(t, JWT_SECRET, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="下載時間已過，請重新開啟連結")
    row = _open_checked(token, claims)
    loc = _loc(row)
    db = SessionLocal()
    try:  # 先扣次數再送檔：同時點很多次也不會超過上限
        q = db.query(ShareLink).filter(ShareLink.id == row.id)
        if row.max_downloads:
            q = q.filter(ShareLink.downloads < ShareLink.max_downloads)
        if not q.update({ShareLink.downloads: ShareLink.downloads + 1}, synchronize_session=False):
            raise HTTPException(status_code=404, detail=GONE)
        db.commit()
    finally:
        db.close()
    log_event(row.created_by, f"Share link #{row.id} downloaded")
    name = os.path.basename(loc.abs)
    if os.path.isdir(loc.abs):
        return StreamingResponse(zip_stream(zip_entries([loc])), media_type="application/zip",
                                 headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name + '.zip')}"})
    return FileResponse(loc.abs, filename=name, media_type="application/octet-stream")


def _open_checked(token: str, claims: dict) -> ShareLink:
    """通行證是 open_link 檢查完登入與密碼後發的，而且只能用在同一個連結。"""
    row = _open(token, {"username": "(pass)"})
    if claims.get("pur") != "link" or claims.get("id") != row.id:
        raise HTTPException(status_code=401, detail="下載時間已過，請重新開啟連結")
    return row


@router.get("/s/{token}")
def link_page(token: str):
    p = os.path.join(BASE_PATH, "static", "share.html")
    if not os.path.exists(p):
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    with open(p, encoding="utf-8") as f:
        return HTMLResponse(f.read(), headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"})
