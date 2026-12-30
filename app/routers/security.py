"""登入兩步驟驗證與勒索鎖的 API。"""
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app import twofactor, writeguard
from app.database import SessionLocal, TwoFactor, User
from app.features import can_use, require_feature, set_setting
from app.notify import notify
from app.routers.auth import _login_failures, _login_keys, _login_locked
from app.utils import get_current_user_obj, log_event, require_admin, verify_password

router = APIRouter(prefix="/api/security", tags=["security"])


def confirm(user: dict, password: str, request: Request, code: str = None) -> None:
    """重新確認本人；和登入共用失敗次數，偷到登入憑證的人不能在這裡慢慢猜。
    用 400 而不是 401：前端遇到 401 會直接登出。"""
    keys, now = _login_keys(user["username"], request), time.time()
    if _login_locked(keys, now):
        raise HTTPException(status_code=429, detail="失敗次數過多，請 5 分鐘後再試")
    db = SessionLocal()
    try:
        row = db.query(User).filter(User.username == user["username"]).first()
        ok = bool(row) and verify_password(password, row.password_hash)
    finally:
        db.close()
    if not ok or (code is not None and not twofactor.verify(user["username"], code)):
        for k in keys:
            _login_failures[k].append(now)
        raise HTTPException(status_code=400, detail="密碼不正確" if code is None else "密碼或驗證碼不正確")


def reconfirm(user: dict, password: str, code: str, request: Request) -> None:
    """做無法復原或會發出長期憑證的事之前再確認一次：網站密碼，開了兩步驟驗證就再加驗證碼。"""
    if not password:
        raise HTTPException(status_code=400, detail="請輸入網站密碼")
    if twofactor.enabled(user["username"]):
        if not code:
            raise HTTPException(status_code=400, detail="你開了兩步驟驗證，請一併輸入驗證碼")
        confirm(user, password, request, code)
    else:
        confirm(user, password, request)


@router.get("/2fa")
def status(user: dict = Depends(get_current_user_obj)):
    on = twofactor.enabled(user["username"])
    return {"enabled": on, "allowed": can_use(user, "twofactor"), "ready": twofactor.can_enable(), "recovery_left": twofactor.recovery_left(user["username"]) if on else 0}


class PasswordOnly(BaseModel):
    password: str = Field(max_length=1000)


@router.post("/2fa/setup")
def setup(req: PasswordOnly, request: Request, user: dict = Depends(require_feature("twofactor"))):
    """產生金鑰但還不生效；金鑰以加密後的形式交給前端帶回來，伺服器不留半成品。"""
    if not twofactor.can_enable():
        raise HTTPException(status_code=409, detail="伺服器沒有設定固定的 AXIS_JWT_SECRET，重新啟動後驗證碼會失效，所以不能開啟")
    if twofactor.enabled(user["username"]):
        raise HTTPException(status_code=409, detail="已經開啟了")
    confirm(user, req.password, request)
    import segno
    from urllib.parse import quote
    secret = twofactor.new_secret()
    uri = f"otpauth://totp/{quote('Absolute Axis:' + user['username'])}?secret={secret}&issuer={quote('Absolute Axis')}"
    return {"secret": secret, "uri": uri, "qr": segno.make(uri).svg_data_uri(scale=5, border=3, light="#fff"), "sealed": twofactor.seal(f"{user['username']}\n{int(time.time())}\n{secret}")}


class EnableRequest(BaseModel):
    sealed: str = Field(max_length=2000)
    code: str = Field(max_length=20)


@router.post("/2fa/enable")
def enable(req: EnableRequest, user: dict = Depends(require_feature("twofactor"))):
    try:
        name, at, secret = twofactor._box().decrypt(req.sealed.encode()).decode().split("\n")
    except Exception:
        raise HTTPException(status_code=400, detail="設定資料不正確，請重新開始")
    if name != user["username"] or time.time() - int(at) > 900:
        raise HTTPException(status_code=400, detail="設定已過期，請重新開始")
    if twofactor.enabled(name):
        raise HTTPException(status_code=409, detail="已經開啟了")
    step = twofactor.match(secret, twofactor.clean(req.code))
    if not step:
        raise HTTPException(status_code=400, detail="驗證碼不正確。請確認手機時間是自動設定")
    codes = twofactor.enable(name, secret, step)
    log_event(name, "SECURITY: Two-step login enabled")
    return {"recovery": codes}


class DisableRequest(PasswordOnly):
    code: str = Field(max_length=40)


@router.post("/2fa/disable")
def disable(req: DisableRequest, request: Request, user: dict = Depends(get_current_user_obj)):
    confirm(user, req.password, request, req.code)
    twofactor.remove(user["username"])
    log_event(user["username"], "SECURITY: Two-step login disabled")
    notify("warn", f"「{user['username']}」關閉了兩步驟驗證", "", "security")
    return {"status": "ok"}


# ---------- 管理員 ----------
@router.get("/overview")
def overview(user: dict = Depends(require_admin)):
    db = SessionLocal()
    try:
        on = {t.username for t in db.query(TwoFactor).all()}
        users = [{"username": u.username, "role": u.role, "twofactor": u.username in on} for u in db.query(User).order_by(User.username).all()]
    finally:
        db.close()
    held = writeguard.locks()
    return {"users": users, "guard": writeguard.config(), "read_only": writeguard.EVERYONE in held, "locks": [{"username": n, **v} for n, v in held.items() if n != writeguard.EVERYONE]}


class NameRequest(BaseModel):
    username: str


@router.post("/2fa/reset")
def reset(req: NameRequest, user: dict = Depends(require_admin)):
    if req.username == user["username"]:
        raise HTTPException(status_code=400, detail="自己的要到「設定 → 兩步驟驗證」用密碼與驗證碼關閉")
    if not twofactor.remove(req.username):
        raise HTTPException(status_code=404, detail="這個帳號沒有開啟兩步驟驗證")
    log_event(user["username"], f"SECURITY: Reset two-step login of {req.username}")
    notify("warn", f"「{req.username}」的兩步驟驗證被管理員重設", f"操作者：{user['username']}", "security")
    return {"status": "ok"}


class GuardRequest(BaseModel):
    enabled: bool
    limit: int = Field(ge=20, le=100_000)


@router.post("/guard")
def guard(req: GuardRequest, user: dict = Depends(require_admin)):
    set_setting("write_guard", req.model_dump())
    log_event(user["username"], f"SECURITY: Ransomware guard {'on' if req.enabled else 'off'}, limit {req.limit}")
    return {"status": "ok"}


class SwitchRequest(BaseModel):
    on: bool


@router.post("/read-only")
def read_only(req: SwitchRequest, user: dict = Depends(require_admin)):
    if req.on:
        writeguard.lock(writeguard.EVERYONE, f"由 {user['username']} 手動開啟")
    else:
        writeguard.unlock(writeguard.EVERYONE)
    log_event(user["username"], f"SECURITY: Cloud read-only {'on' if req.on else 'off'}")
    return {"status": "ok"}


@router.post("/unlock")
def unlock(req: NameRequest, user: dict = Depends(require_admin)):
    if req.username == writeguard.EVERYONE or not writeguard.unlock(req.username):
        raise HTTPException(status_code=404, detail="這個帳號沒有被鎖")
    log_event(user["username"], f"SECURITY: Unlocked cloud writes of {req.username}")
    return {"status": "ok"}
