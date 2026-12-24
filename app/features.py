"""功能的開放對象。新功能預設只有管理員能用，管理員可以逐項開放給會員。

- 前端隱藏按鈕不算保護：每支 API 都用 require_feature("…") 在後端檢查。
- locked＝會影響整台主機或對外公開，永遠只限管理員，不能開放。
"""
import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.database import AppSetting, SessionLocal
from app.utils import get_current_user_obj, log_event, require_admin

router = APIRouter(prefix="/api/features", tags=["features"])

# key → (名稱, 永遠只限管理員)
FEATURES = {
    "share_links": ("私有雲分享連結", False),
    "photos": ("相簿", False),
    "videos": ("影音庫", False),
    "vault": ("密碼庫", False),
    "ai_docs": ("AI 文件（摘要、翻譯、問答）", False),
    "home_board": ("家用儀表板", False),
    "snapshots": ("還原自己檔案的快照", False),
    "twofactor": ("登入兩步驟驗證", False),
    "webdav": ("WebDAV 網路磁碟", False),
    "downloads": ("下載中心", True),
}


def get_setting(key: str, default=None):
    db = SessionLocal()
    try:
        row = db.get(AppSetting, key)
        return json.loads(row.value) if row else default
    finally:
        db.close()


def set_setting(key: str, value) -> None:
    db = SessionLocal()
    try:
        db.merge(AppSetting(key=key, value=json.dumps(value, ensure_ascii=False)))
        db.commit()
    finally:
        db.close()


def is_admin(user: dict) -> bool:
    return user.get("role") in ("admin", "Administrator")


def can_use(user: dict, key: str) -> bool:
    _label, locked = FEATURES[key]
    if is_admin(user):
        return True
    return not locked and (get_setting("feature_access", {}) or {}).get(key) == "member"


def require_feature(key: str):
    assert key in FEATURES, key

    def check(user: dict = Depends(get_current_user_obj)):
        if not can_use(user, key):
            raise HTTPException(status_code=403, detail=f"「{FEATURES[key][0]}」目前只開放給管理員")
        return user
    return check


@router.get("")
def list_features(user: dict = Depends(get_current_user_obj)):
    access = get_setting("feature_access", {}) or {}
    return {
        "admin": is_admin(user),
        "features": [{"key": k, "label": label, "locked": locked, "allowed": can_use(user, k),
                      "access": "admin" if locked else access.get(k, "admin")}
                     for k, (label, locked) in FEATURES.items() if is_admin(user) or can_use(user, k)],
    }


class AccessRequest(BaseModel):
    access: str


@router.post("/{key}")
def set_access(key: str, req: AccessRequest, user: dict = Depends(require_admin)):
    if key not in FEATURES or req.access not in ("admin", "member"):
        raise HTTPException(status_code=400, detail="設定不正確")
    if FEATURES[key][1] and req.access != "admin":
        raise HTTPException(status_code=400, detail="這項功能只能由管理員使用，不能開放給會員")
    access = get_setting("feature_access", {}) or {}
    access[key] = req.access
    set_setting("feature_access", access)
    log_event(user["username"], f"SECURITY: Feature '{key}' access set to {req.access}")
    return {"status": "ok"}
