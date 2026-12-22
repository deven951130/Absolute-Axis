from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session
from datetime import datetime
from typing import List

from app.database import get_db, Gig, GigNotification
from app.models import GigCreate, GigReject
from app.timefmt import local_iso
from app.utils import get_current_user_obj, get_current_user_obj_optional, require_admin, log_event
from app import boss_hub, gig_notify

router = APIRouter(prefix="/api/gigs", tags=["gigs"])

@router.get("")
def list_gigs(user: dict = Depends(get_current_user_obj_optional), db: Session = Depends(get_db)):
    gigs = db.query(Gig).order_by(Gig.id.desc()).all()
    res = []
    for g in gigs:
        res.append({
            "id": g.id,
            "title": g.title,
            "description": g.description,
            "budget": g.budget,
            "creator": g.creator,
            "worker": g.worker,
            "status": g.status,
            "reject_reason": g.reject_reason,
            "contact": g.contact if user else None,  # 只給登入者看（docs/specs/gig-notify.md §4）
            "created_at": local_iso(g.created_at)
        })
    return res

@router.post("")
def create_gig(req: GigCreate, background_tasks: BackgroundTasks,
               user: dict = Depends(get_current_user_obj_optional), db: Session = Depends(get_db)):
    creator_name = "Guest"
    if user:
        creator_name = user["username"]
    else:
        # 訪客必須留 Email（只用來通知案件結果，不公開；docs/specs/gig-notify.md §4）。
        # 驗證放在老闆暗號判斷之前，兩種發佈被擋的回應相同（boss-hub-tasks.md §2.1）。
        email = (req.contact_email or "").strip()
        if not gig_notify.valid_email(email):
            raise HTTPException(status_code=400, detail="未登入訪客必須提供有效的 Email（只用來通知案件結果）")

    # 老闆任務（docs/specs/boss-hub-tasks.md）：預算等於伺服器設定的暗號 → 不建立委託案件，
    # 在背景把需求寫成專案本週目標。回應與一般發佈相同；預算值不存、不記 log。
    if boss_hub.is_boss_code(req.budget):
        background_tasks.add_task(boss_hub.process_boss_task, req.title, req.description)
        next_id = (db.query(func.max(Gig.id)).scalar() or 0) + 1
        return {"status": "ok", "id": next_id}

    new_gig = Gig(
        title=req.title,
        description=req.description,
        budget=req.budget,
        creator=creator_name,
        contact=((req.contact or "").strip()[:100] or None) if not user else None,
        contact_email=(req.contact_email or "").strip() if not user else None,
        status="Open"
    )
    db.add(new_gig)
    db.commit()
    db.refresh(new_gig)
    
    log_name = user["username"] if user else "Guest"
    log_event(log_name, f"GIG: Published a new gig [{req.title}] with budget {req.budget}")
    return {"status": "ok", "id": new_gig.id}

@router.post("/{id}/accept")
def accept_gig(id: int, user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    gig = db.query(Gig).filter(Gig.id == id).first()
    if not gig:
        raise HTTPException(status_code=404, detail="找不到該案件")
    
    if gig.status != "Open":
        raise HTTPException(status_code=400, detail="該案件已被承接或已完成")
        
    if gig.creator == user["username"]:
        raise HTTPException(status_code=400, detail="發案人無法承接自己發佈的案件")
        
    gig.worker = user["username"]
    gig.status = "Assigned"
    db.commit()
    
    log_event(user["username"], f"GIG: Accepted gig [{gig.title}] published by {gig.creator}")
    gig_notify.notify_creator(db, gig, "accepted")
    return {"status": "ok"}

@router.post("/{id}/complete")
def complete_gig(id: int, user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    gig = db.query(Gig).filter(Gig.id == id).first()
    if not gig:
        raise HTTPException(status_code=404, detail="找不到該案件")
        
    if gig.status != "Assigned":
        raise HTTPException(status_code=400, detail="該案件目前未被承接")
        
    # 發案人或接案人都可以標記完成
    if user["username"] != gig.creator and user["username"] != gig.worker and user.get("role") not in ("admin", "Administrator"):
        raise HTTPException(status_code=403, detail="權限不足，僅發案人、接案人或管理員可標記完成")
        
    gig.status = "Completed"
    db.commit()
    
    log_event(user["username"], f"GIG: Completed gig [{gig.title}]")
    if user["username"] != gig.creator:
        gig_notify.notify_creator(db, gig, "completed")
    return {"status": "ok"}

@router.delete("/{id}")
def delete_gig(id: int, user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    gig = db.query(Gig).filter(Gig.id == id).first()
    if not gig:
        raise HTTPException(status_code=404, detail="找不到該案件")
        
    if gig.creator != user["username"] and user.get("role") not in ("admin", "Administrator"):
        raise HTTPException(status_code=403, detail="僅發案人或管理員可以刪除案件")
        
    db.delete(gig)
    db.commit()
    
    log_event(user["username"], f"GIG: Deleted gig [{gig.title}]")
    return {"status": "ok"}

@router.post("/{id}/reject")
def reject_gig(id: int, req: GigReject, user: dict = Depends(require_admin), db: Session = Depends(get_db)):
    gig = db.query(Gig).filter(Gig.id == id).first()
    if not gig:
        raise HTTPException(status_code=404, detail="找不到該案件")
    
    if gig.status != "Open":
        raise HTTPException(status_code=400, detail="只能拒絕開放承接的案件")
        
    if gig.creator == user["username"]:
        raise HTTPException(status_code=400, detail="發案人無法拒絕自己發佈的案件")
        
    reason = (req.reason or "").strip()
    if not reason:
        raise HTTPException(status_code=400, detail="拒絕原因不能是空的")

    # 老闆 2026-12-10 Q2 A：不成交的案件保留為「已拒絕」並顯示理由（不再刪除）
    gig.status = "Rejected"
    gig.reject_reason = reason[:500]
    db.commit()
    
    log_event(user["username"], f"GIG: Rejected gig [{gig.title}] published by {gig.creator} for reason: {gig.reject_reason}")
    gig_notify.notify_creator(db, gig, "rejected", gig.reject_reason)
    return {"status": "ok"}


# ---- 通知（docs/specs/gig-notify.md §5）----

def _notification_dict(n: GigNotification, with_email: bool = False) -> dict:
    d = {
        "id": n.id,
        "gig_id": n.gig_id,
        "kind": n.kind,
        "message": n.message,
        "read": bool(n.read),
        "created_at": local_iso(n.created_at) if n.created_at else None,
    }
    if with_email:
        d["recipient_email"] = n.recipient_email
        d["external_status"] = n.external_status
    return d


@router.get("/notifications")
def my_notifications(user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    rows = (db.query(GigNotification)
            .filter(GigNotification.recipient == user["username"])
            .order_by(GigNotification.id.desc()).limit(100).all())
    return [_notification_dict(n) for n in rows]


@router.post("/notifications/{nid}/read")
def mark_notification_read(nid: int, user: dict = Depends(get_current_user_obj), db: Session = Depends(get_db)):
    n = db.query(GigNotification).filter(GigNotification.id == nid,
                                         GigNotification.recipient == user["username"]).first()
    if not n:
        raise HTTPException(status_code=404, detail="找不到這則通知")
    n.read = 1
    db.commit()
    return {"status": "ok"}


@router.get("/notifications/outbox")
def guest_outbox(user: dict = Depends(require_admin), db: Session = Depends(get_db)):
    """訪客單主的待寄通知（管理員預覽）。對外寄送開關預設關閉，這裡只是預覽，不會寄出。"""
    rows = (db.query(GigNotification)
            .filter(GigNotification.recipient.is_(None))
            .order_by(GigNotification.id.desc()).limit(100).all())
    return {"external_enabled": gig_notify.external_enabled(),
            "items": [_notification_dict(n, with_email=True) for n in rows]}
