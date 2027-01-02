"""家用儀表板：室溫、容量、備份、告警，加上家人共用的購物清單與留言。"""
import shutil

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import backup, monitor, utils
from app.database import HomeItem, SessionLocal
from app.features import require_feature
from app.routers import system
from app.timefmt import local_iso

router = APIRouter(prefix="/api/home", tags=["home"])
MAX_ITEMS = 200


@router.get("")
def board(user: dict = Depends(require_feature("home_board"))):
    admin = user["role"] == "Administrator"
    room = {**system.read_blynk(), "source": "blynk"} if system.BLYNK_TOKEN else None
    disk = shutil.disk_usage(utils.NAS_ROOT)
    db = SessionLocal()
    try:
        items = [{"id": i.id, "kind": i.kind, "text": i.text, "done": bool(i.done), "by": i.username, "at": local_iso(i.created_at), "mine": admin or i.username == user["username"]}
                 for i in db.query(HomeItem).order_by(HomeItem.id.desc()).limit(MAX_ITEMS).all()]
    finally:
        db.close()
    out = {"room": room, "disk": {"percent": round(disk.used / disk.total * 100), "free": disk.free}, "shop": [i for i in items if i["kind"] == "shop"], "notes": [i for i in items if i["kind"] == "note"]}
    if admin:   # 主機狀態只給管理員
        labels = {k: v[0] for k, v in monitor.METRICS.items()}
        out["alerts"] = [labels.get(k, k) for k in monitor.active()]
        out["backup_hours"] = backup.age_hours()
    return out


class ItemRequest(BaseModel):
    kind: str = Field(pattern="^(shop|note)$")
    text: str = Field(min_length=1, max_length=300)


@router.post("/items")
def add_item(req: ItemRequest, user: dict = Depends(require_feature("home_board"))):
    text = req.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="請輸入內容")
    db = SessionLocal()
    try:
        if db.query(HomeItem).count() >= MAX_ITEMS:
            raise HTTPException(status_code=409, detail="項目太多了，請先清掉一些")
        row = HomeItem(kind=req.kind, text=text, username=user["username"])
        db.add(row)
        db.commit()
        return {"id": row.id}
    finally:
        db.close()


class DoneRequest(BaseModel):
    done: bool


@router.post("/items/{item_id}")
def set_done(item_id: int, req: DoneRequest, user: dict = Depends(require_feature("home_board"))):
    db = SessionLocal()
    try:
        row = db.query(HomeItem).filter(HomeItem.id == item_id, HomeItem.kind == "shop").first()
        if not row:
            raise HTTPException(status_code=404, detail="這個項目已經不在了")
        row.done = req.done
        db.commit()
        return {"status": "ok"}
    finally:
        db.close()


@router.delete("/items/{item_id}")
def delete_item(item_id: int, user: dict = Depends(require_feature("home_board"))):
    """購物清單誰都能清；留言只有本人或管理員能刪。"""
    db = SessionLocal()
    try:
        row = db.get(HomeItem, item_id)
        if row and row.kind == "note" and row.username != user["username"] and user["role"] != "Administrator":
            raise HTTPException(status_code=403, detail="只能刪除自己的留言")
        if row:
            db.delete(row)
            db.commit()
        return {"status": "ok"}
    finally:
        db.close()
