"""備份中心（只限管理員）。"""
import os
import threading
from datetime import datetime, timedelta

import jwt
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app import backup
from app.config import ALGORITHM, JWT_SECRET
from app.database import BackupRun, SessionLocal
from app.features import set_setting
from app.timefmt import local_iso
from app.utils import create_access_token, log_event, require_admin

router = APIRouter(prefix="/api/backup", tags=["backup"])


def _row(run_id: int) -> tuple[BackupRun, str]:
    db = SessionLocal()
    try:
        row = db.get(BackupRun, run_id)
    finally:
        db.close()
    p = backup.path_of(row) if row else None
    if not p:
        raise HTTPException(status_code=404, detail="找不到這份備份檔")
    return row, p


@router.get("")
def overview(user: dict = Depends(require_admin)):
    db = SessionLocal()
    try:
        rows = db.query(BackupRun).order_by(BackupRun.id.desc()).limit(50).all()
        t = lambda v: local_iso(v) if v else None
        return {
            "settings": backup.settings(), "progress": backup.progress, "age_hours": backup.age_hours(),
            "folder": backup.BACKUP_DIR, "second": bool(backup.SECOND_DIR),
            "second_ready": bool(backup.SECOND_DIR and os.path.isdir(backup.SECOND_DIR)),
            "runs": [{"id": r.id, "status": r.status, "created_at": t(r.created_at), "finished_at": t(r.finished_at), "size": r.size, "files": r.files,
                      "include_nas": bool(r.include_nas), "second_ok": r.second_ok, "verified_at": t(r.verified_at), "verify_ok": r.verify_ok,
                      "message": r.message, "by": r.created_by, "available": bool(backup.path_of(r))} for r in rows],
        }
    finally:
        db.close()


class SettingsRequest(BaseModel):
    include_nas: bool
    keep: int = Field(ge=1, le=60)


@router.post("/settings")
def save_settings(req: SettingsRequest, user: dict = Depends(require_admin)):
    set_setting("backup", req.model_dump())
    log_event(user["username"], f"BACKUP: Settings changed (nas={req.include_nas}, keep={req.keep})")
    return {"status": "ok"}


@router.post("/run")
def run_now(user: dict = Depends(require_admin)):
    if backup.progress["running"]:
        raise HTTPException(status_code=409, detail="已經有一份備份在進行中")

    def work():
        try:
            backup.run_backup(user["username"])
        except backup.BackupError:
            pass  # 已經寫進紀錄並發出通知
    threading.Thread(target=work, daemon=True).start()
    log_event(user["username"], "BACKUP: Started")
    return {"status": "started"}


@router.post("/{run_id}/verify")
def verify(run_id: int, user: dict = Depends(require_admin)):
    _, p = _row(run_id)
    try:
        n = backup.verify_file(p)
        backup._update(run_id, verified_at=datetime.utcnow(), verify_ok=1)
        return {"ok": True, "files": n}
    except backup.BackupError as e:
        backup._update(run_id, verified_at=datetime.utcnow(), verify_ok=0)
        return {"ok": False, "message": str(e)}


@router.post("/{run_id}/restore-test")
def restore_test(run_id: int, user: dict = Depends(require_admin)):
    _, p = _row(run_id)
    try:
        r = backup.restore_test(p)
    except backup.BackupError as e:
        raise HTTPException(status_code=400, detail=str(e))
    log_event(user["username"], f"BACKUP: Restore test of #{run_id}")
    return r


@router.post("/{run_id}/ticket")
def download_ticket(run_id: int, user: dict = Depends(require_admin)):
    _row(run_id)
    log_event(user["username"], f"BACKUP: Downloaded #{run_id}")
    t = create_access_token({"pur": "backup", "id": run_id}, timedelta(minutes=10))
    return {"url": f"/api/backup/{run_id}/download?t={t}"}


@router.get("/{run_id}/download")
def download(run_id: int, t: str):
    try:
        claims = jwt.decode(t, JWT_SECRET, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        claims = {}
    if claims.get("pur") != "backup" or claims.get("id") != run_id:
        raise HTTPException(status_code=401, detail="下載時間已過，請重新按下載")
    row, p = _row(run_id)
    return FileResponse(p, filename=row.file, media_type="application/zip")


@router.delete("/{run_id}")
def delete(run_id: int, user: dict = Depends(require_admin)):
    row, _ = _row(run_id)
    backup.remove(row)
    log_event(user["username"], f"BACKUP: Deleted #{run_id}")
    return {"status": "ok"}
