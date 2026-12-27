"""測試共用：載入完整的 app，建立測試帳號並取得登入標頭。

只在 tests/fullapp 用：其他測試會換掉 app.* 模組或在匯入前設環境變數，不能和整個 app 放在同一個行程。
"""
import os
import secrets
import tempfile

os.environ.setdefault("AXIS_BASE_PATH", tempfile.mkdtemp(prefix="axis-test-"))
os.environ.setdefault("AXIS_JWT_SECRET", "t" * 64)
os.makedirs(os.path.join(os.environ["AXIS_BASE_PATH"], "static"), exist_ok=True)

from fastapi.testclient import TestClient  # noqa: E402

from app import utils  # noqa: E402
from app.database import SessionLocal, User  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


def new_user(role="Member", quota=10 * 1024 * 1024):
    """隨機帳號，測試之間互不影響；回傳 (名稱, 登入標頭)。"""
    name = "u" + secrets.token_hex(5)
    db = SessionLocal()
    db.add(User(username=name, password_hash=utils.get_password_hash("test-pass-1"), role=role, quota_bytes=quota, status="Approved"))
    db.commit()
    db.close()
    return name, {"Authorization": f"Bearer {utils.create_access_token({'sub': name})}"}


def put(name, rel, data=b"x"):
    p = os.path.join(utils.NAS_ROOT, name, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode())
    return p
