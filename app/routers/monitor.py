"""監控告警與站內通知（只限管理員）。"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import monitor
from app.database import Notice, SessionLocal
from app.features import set_setting
from app.timefmt import local_iso
from app.utils import log_event, require_admin

router = APIRouter(prefix="/api/monitor", tags=["monitor"])


@router.get("")
def overview(user: dict = Depends(require_admin)):
    if not monitor.latest["at"]:   # 剛啟動、還沒取樣
        monitor.latest["values"], monitor.latest["detail"] = monitor.read_values()
    act = monitor.active()
    return {"at": monitor.latest["at"], "detail": monitor.latest["detail"],
            "rules": [{**r, "label": monitor.METRICS[r["metric"]][0], "unit": monitor.METRICS[r["metric"]][1],
                       "value": monitor.latest["values"].get(r["metric"]), "active": r["metric"] in act} for r in monitor.rules()]}


@router.get("/history")
def history(hours: int = 24, user: dict = Depends(require_admin)):
    return monitor.history(max(1, min(hours, 24 * monitor.KEEP_DAYS)))


class Rule(BaseModel):
    metric: str
    threshold: float = Field(ge=0, le=100000)
    minutes: int = Field(ge=0, le=1440)
    level: str = Field(pattern="^(info|warn|critical)$")
    enabled: bool


@router.post("/rules")
def save_rules(req: list[Rule], user: dict = Depends(require_admin)):
    if any(r.metric not in monitor.METRICS for r in req):
        raise HTTPException(status_code=400, detail="不認得的指標")
    set_setting("alert_rules", [r.model_dump() for r in req])
    log_event(user["username"], "MONITOR: Alert rules changed")
    return {"status": "ok"}


@router.get("/notices")
def notices(limit: int = 50, user: dict = Depends(require_admin)):
    db = SessionLocal()
    try:
        rows = db.query(Notice).order_by(Notice.id.desc()).limit(max(1, min(limit, 200))).all()
        return {"unread": db.query(Notice).filter(Notice.read == 0, Notice.level != "info").count(),
                "items": [{"id": n.id, "at": local_iso(n.created_at), "level": n.level, "source": n.source, "title": n.title,
                           "body": n.body, "read": bool(n.read)} for n in rows]}
    finally:
        db.close()


@router.post("/notices/read")
def mark_read(user: dict = Depends(require_admin)):
    db = SessionLocal()
    try:
        db.query(Notice).filter(Notice.read == 0).update({"read": 1})
        db.commit()
    finally:
        db.close()
    return {"status": "ok"}
