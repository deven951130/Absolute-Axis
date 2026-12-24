"""自動化規則（只限管理員）。"""
import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import automation as au
from app import monitor
from app.database import Automation, AutomationRun, SessionLocal
from app.timefmt import local_iso
from app.utils import log_event, require_admin

router = APIRouter(prefix="/api/automation", tags=["automation"])


class RuleRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    trigger: dict
    action: str
    param: str | None = Field(default=None, max_length=200)
    enabled: bool = True


@router.get("")
def overview(user: dict = Depends(require_admin)):
    db = SessionLocal()
    try:
        last = {}
        for r in db.query(AutomationRun).order_by(AutomationRun.id.desc()).limit(200).all():
            last.setdefault(r.automation_id, []).append(r)
        run = lambda r: {"id": r.id, "at": local_iso(r.started_at), "ok": None if r.ok is None else bool(r.ok), "message": r.message, "trigger": r.trigger}
        return {
            "actions": [{"key": k, "label": a["label"], "param": a["param"]} for k, a in au.ACTIONS.items()],
            "metrics": [{"key": k, "label": v[0]} for k, v in monitor.METRICS.items()],
            "rules": [{"id": r.id, "name": r.name, "trigger": json.loads(r.trigger), "action": r.action, "param": r.param, "enabled": bool(r.enabled),
                       "next_run": datetime.fromtimestamp(r.next_run).astimezone().isoformat(timespec="seconds") if r.next_run else None,
                       "runs": [run(x) for x in last.get(r.id, [])[:5]]} for r in db.query(Automation).order_by(Automation.id).all()],
        }
    finally:
        db.close()


def _apply(row: Automation, req: RuleRequest):
    action = au.ACTIONS.get(req.action)
    if not action:
        raise HTTPException(status_code=400, detail="不認得的動作")
    try:
        trigger = au.check_trigger(req.trigger)
        param = (req.param or "").strip() if action["param"] else None
        if action["check"]:
            action["check"](param)
    except au.AutomationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    row.name, row.trigger, row.action, row.param, row.enabled = req.name.strip(), json.dumps(trigger), req.action, param, int(req.enabled)
    au.schedule(row)


@router.post("")
def create(req: RuleRequest, user: dict = Depends(require_admin)):
    db = SessionLocal()
    try:
        if db.query(Automation).count() >= 50:
            raise HTTPException(status_code=400, detail="最多 50 條規則")
        row = Automation(created_by=user["username"])
        _apply(row, req)
        db.add(row)
        db.commit()
        log_event(user["username"], f"AUTOMATION: Created #{row.id} ({row.action})")
        return {"id": row.id}
    finally:
        db.close()


@router.put("/{rule_id}")
def update(rule_id: int, req: RuleRequest, user: dict = Depends(require_admin)):
    db = SessionLocal()
    try:
        row = db.get(Automation, rule_id)
        if not row:
            raise HTTPException(status_code=404, detail="找不到這條規則")
        _apply(row, req)
        db.commit()
        log_event(user["username"], f"AUTOMATION: Updated #{rule_id} (enabled={req.enabled})")
        return {"status": "ok"}
    finally:
        db.close()


@router.delete("/{rule_id}")
def delete(rule_id: int, user: dict = Depends(require_admin)):
    db = SessionLocal()
    try:
        if not db.query(Automation).filter(Automation.id == rule_id).delete():
            raise HTTPException(status_code=404, detail="找不到這條規則")
        db.query(AutomationRun).filter(AutomationRun.automation_id == rule_id).delete()
        db.commit()
        log_event(user["username"], f"AUTOMATION: Deleted #{rule_id}")
        return {"status": "ok"}
    finally:
        db.close()


@router.post("/{rule_id}/run")
def run_now(rule_id: int, user: dict = Depends(require_admin)):
    log_event(user["username"], f"AUTOMATION: Ran #{rule_id} manually")
    return au.execute(rule_id, "manual")
