"""登入兩步驟驗證（TOTP，RFC 6238）：密碼對了之後，還要驗證器 App 的 6 位數或一次性復原碼。

金鑰用 AXIS_JWT_SECRET 衍生的鑰匙加密。換掉 AXIS_JWT_SECRET 後驗證碼會失效（不會變成免驗證），
這時用復原碼登入，或在主機上執行：python -m app.twofactor reset <帳號>
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import time

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.config import JWT_SECRET
from app.database import SessionLocal, TwoFactor

STEP = 30


def _box() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(HKDF(SHA256(), 32, None, b"axis-login-totp").derive(JWT_SECRET.encode())))


def seal(secret: str) -> str:
    return _box().encrypt(secret.encode()).decode()


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def code_at(secret: str, step: int) -> str:
    d = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    o = d[-1] & 15
    return f"{(struct.unpack('>I', d[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def match(secret: str, code: str, now: float = None) -> int:
    """回傳符合的時間格，沒有是 0。前後各容許一格（30 秒）時鐘誤差。"""
    step = int((now or time.time()) // STEP)
    return next((s for s in (step, step - 1, step + 1) if hmac.compare_digest(code_at(secret, s), code)), 0)


def clean(code: str) -> str:
    return "".join(c for c in (code or "").upper() if c.isascii() and c.isalnum())


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()       # 復原碼是隨機 80 位元，不需要慢雜湊


def enabled(username: str) -> bool:
    db = SessionLocal()
    try:
        return db.query(TwoFactor.id).filter(TwoFactor.username == username).first() is not None
    finally:
        db.close()


def recovery_left(username: str) -> int:
    db = SessionLocal()
    try:
        row = db.query(TwoFactor).filter(TwoFactor.username == username).first()
        return len(json.loads(row.recovery)) if row else 0
    finally:
        db.close()


def enable(username: str, secret: str, step: int) -> list:
    codes = [base64.b32encode(secrets.token_bytes(10)).decode() for _ in range(8)]
    db = SessionLocal()
    try:
        db.add(TwoFactor(username=username, secret=seal(secret), last_step=step, recovery=json.dumps([_hash(c) for c in codes])))
        db.commit()
    finally:
        db.close()
    return ["-".join(c[i:i + 4] for i in range(0, 16, 4)) for c in codes]


def remove(username: str) -> bool:
    db = SessionLocal()
    try:
        n = db.query(TwoFactor).filter(TwoFactor.username == username).delete()
        db.commit()
        return bool(n)
    finally:
        db.close()


def verify(username: str, code: str) -> str:
    """回傳 "totp"／"recovery"，不正確是空字串。每個驗證碼與復原碼只能用一次（更新時帶條件，同時送兩次也只有一個成功）。"""
    code = clean(code)
    db = SessionLocal()
    try:
        row = db.query(TwoFactor).filter(TwoFactor.username == username).first()
        if not row or not code:
            return ""
        q = db.query(TwoFactor).filter(TwoFactor.id == row.id)
        if len(code) == 6 and code.isdigit():
            try:
                step = match(_box().decrypt(row.secret.encode()).decode(), code)
            except InvalidToken:
                return ""
            ok = step and q.filter(TwoFactor.last_step < step).update({"last_step": step}, synchronize_session=False)
            db.commit()
            return "totp" if ok else ""
        old, h = row.recovery, _hash(code)
        left = json.loads(old)
        if h not in left:
            return ""
        left.remove(h)
        ok = q.filter(TwoFactor.recovery == old).update({"recovery": json.dumps(left)}, synchronize_session=False)
        db.commit()
        return "recovery" if ok else ""
    finally:
        db.close()


def can_enable() -> bool:
    """沒設定固定密鑰時，重新啟動就會換鑰匙，開了會把人鎖在外面。"""
    return bool(os.getenv("AXIS_JWT_SECRET"))


if __name__ == "__main__":
    import sys
    if len(sys.argv) != 3 or sys.argv[1] != "reset":
        sys.exit("用法：python -m app.twofactor reset <帳號>")
    print("已關閉兩步驟驗證" if remove(sys.argv[2]) else "這個帳號沒有開啟兩步驟驗證")
