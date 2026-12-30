"""get_current_user_obj_optional 只認 Approved 帳號（零拓 T-20261225-09，品管 12-24 #54）。

被拒絕、停用、審核中的帳號，token 沒過期也當作沒登入，看不到接案中樞訪客的聯絡方式。
在子行程執行：test_devicehub_module.py、test_gigs_notify.py 會換掉 app.utils。
執行：在 repo 根目錄 `python -m pytest tests`
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

BODY = """
import jwt
from app.config import JWT_SECRET, ALGORITHM
from app.database import Base, engine, SessionLocal, User
from app.utils import get_current_user_obj_optional, is_active_account
Base.metadata.create_all(bind=engine)
db = SessionLocal()
for name, status in (("ok", "Approved"), ("rejected", "Rejected"), ("disabled", "Disabled"), ("pending", "Pending")):
    db.add(User(username=name, password_hash="x", role="Member", status=status))
db.commit()
def who(name):
    token = jwt.encode({"sub": name}, JWT_SECRET, algorithm=ALGORITHM)
    got = get_current_user_obj_optional(f"Bearer {token}", db)
    return got and got["username"]
assert who("ok") == "ok"
for name in ("rejected", "disabled", "pending"):
    assert who(name) is None, name
assert who("nobody") is None
assert get_current_user_obj_optional(None, db) is None
assert get_current_user_obj_optional("Bearer not-a-token", db) is None
assert is_active_account(User(username="x", password_hash="x", status="Approved"))
assert not is_active_account(User(username="y", password_hash="x", status="Rejected"))
print("OK")
"""


def test_only_approved_accounts_count_as_logged_in():
    env = {**os.environ, "AXIS_BASE_PATH": tempfile.mkdtemp(prefix="axis-test-"),
           "AXIS_JWT_SECRET": "t" * 64, "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, "-c", BODY], cwd=ROOT, env=env,
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0 and "OK" in r.stdout, r.stdout + r.stderr
