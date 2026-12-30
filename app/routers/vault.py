"""密碼庫：加密與解密都在瀏覽器，伺服器只存密文，也收不到主密碼。"""
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import IntegrityError

from app.database import SessionLocal, VaultBlob
from app.features import require_feature
from app.utils import log_event

router = APIRouter(prefix="/api/vault", tags=["vault"])
KEEP = 10                     # 保留最近幾版，存錯時管理員可以從資料庫救回
MAX_CT = 6 * 1024 * 1024
MIN_ITERATIONS = 600_000


def _latest(db, me: str):
    return db.query(VaultBlob).filter(VaultBlob.username == me).order_by(VaultBlob.version.desc()).first()


@router.get("")
def read(user: dict = Depends(require_feature("vault"))):
    db = SessionLocal()
    try:
        row = _latest(db, user["username"])
        return {"version": row.version, "iterations": row.iterations, "salt": row.salt, "iv": row.iv, "ct": row.ct} if row else {"version": 0}
    finally:
        db.close()


class VaultSave(BaseModel):
    base_version: int = Field(ge=0)
    iterations: int = Field(ge=MIN_ITERATIONS, le=10_000_000)
    salt: str = Field(min_length=22, max_length=64)
    iv: str = Field(min_length=16, max_length=16)
    ct: str = Field(min_length=24, max_length=MAX_CT)
    rekey: bool = False       # 換了主密碼：舊版本用舊密碼加密，一起清掉

    @field_validator("salt", "iv", "ct")
    @classmethod
    def b64(cls, v):
        if not re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", v):
            raise ValueError("格式不正確")
        return v


@router.put("")
def save(req: VaultSave, user: dict = Depends(require_feature("vault"))):
    me = user["username"]
    db = SessionLocal()
    try:
        row = _latest(db, me)
        now = row.version if row else 0
        if req.base_version != now:
            raise HTTPException(status_code=409, detail="密碼庫已在別的地方更新，請重新解鎖後再改")
        db.add(VaultBlob(username=me, version=now + 1, iterations=req.iterations, salt=req.salt, iv=req.iv, ct=req.ct))
        try:
            db.flush()
        except IntegrityError:    # 兩台裝置同一瞬間儲存
            db.rollback()
            raise HTTPException(status_code=409, detail="密碼庫已在別的地方更新，請重新解鎖後再改")
        old = db.query(VaultBlob).filter(VaultBlob.username == me, VaultBlob.version <= (now if req.rekey else now + 1 - KEEP))
        old.delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()
    if req.rekey or not now:
        log_event(me, "VAULT: " + ("Changed master password" if req.rekey else "Created"))
    return {"version": now + 1}


class ResetRequest(BaseModel):
    confirm: str
    password: str = Field("", max_length=1000)
    code: str = Field("", max_length=40)


@router.post("/reset")
def reset(req: ResetRequest, request: Request, user: dict = Depends(require_feature("vault"))):
    """忘記主密碼時整個清空。內容無法復原，所以要輸入固定文字，再確認一次網站密碼（開了兩步驟驗證再加驗證碼）：
    只偷到登入憑證的人不能把密碼庫毀掉。"""
    if req.confirm != "清空密碼庫":
        raise HTTPException(status_code=400, detail="請輸入「清空密碼庫」確認")
    from app.routers.security import reconfirm
    reconfirm(user, req.password, req.code, request)
    db = SessionLocal()
    try:
        db.query(VaultBlob).filter(VaultBlob.username == user["username"]).delete()
        db.commit()
    finally:
        db.close()
    log_event(user["username"], "VAULT: Reset")
    return {"status": "ok"}
