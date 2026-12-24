"""登入兩步驟驗證與勒索鎖。"""
import os
import time

import pytest
from axkit import client, new_user, put

from app import snapshots, storage, twofactor, utils, writeguard
from app.database import Notice, SessionLocal, TwoFactor
from app.routers import auth

_, ADMIN = new_user("Administrator")
PW = "test-pass-1"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setenv("AXIS_JWT_SECRET", "x" * 40)
    auth._login_failures.clear()
    yield
    auth._login_failures.clear()
    for n in list(writeguard.locks()):
        writeguard.unlock(n)
    client.post("/api/security/guard", json={"enabled": True, "limit": 300}, headers=ADMIN)


def login(name, otp="", pw=PW):
    return client.post("/api/auth/login", json={"username": name, "password": pw, "otp": otp})


def enroll():
    name, head = new_user("Administrator")
    s = client.post("/api/security/2fa/setup", json={"password": PW}, headers=head).json()
    now = int(time.time() // 30)
    r = client.post("/api/security/2fa/enable", json={"sealed": s["sealed"], "code": twofactor.code_at(s["secret"], now - 1)}, headers=head)
    assert r.status_code == 200, r.text
    return name, head, s["secret"], r.json()["recovery"]


def test_rfc6238_vectors():
    import base64
    k = base64.b32encode(b"12345678901234567890").decode()
    assert [twofactor.code_at(k, t // 30) for t in (59, 1111111109, 1234567890, 20000000000)] == ["287082", "081804", "005924", "353130"]


def test_permissions():
    _, member = new_user()
    for m, u in (("get", "overview"), ("post", "guard"), ("post", "read-only"), ("post", "unlock"), ("post", "2fa/reset"), ("post", "2fa/setup"), ("post", "2fa/enable")):
        assert getattr(client, m)(f"/api/security/{u}", headers=member).status_code == 403, u
        assert getattr(client, m)(f"/api/security/{u}").status_code == 401, u


def test_login_needs_code_once_enabled():
    name, head, secret, _ = enroll()
    assert login(name).json()["detail"] == "OTP_REQUIRED" and "token" not in login(name).json()
    assert login(name, pw="wrong").json()["detail"] == "Unauthorized"                 # 密碼錯時不透露有沒有開啟
    assert login(name, "000000").json()["detail"] == "OTP_INVALID"
    code = twofactor.code_at(secret, int(time.time() // 30))
    assert login(name, code[:3] + " " + code[3:]).status_code == 200
    assert login(name, code).json()["detail"] == "OTP_INVALID"                        # 不能重複使用
    other, _ = new_user()
    assert login(other).status_code == 200                                            # 沒開的人不受影響
    client.post("/api/features/twofactor", json={"access": "admin"}, headers=ADMIN)
    assert login(name).status_code == 401


def test_recovery_codes_once_and_brute_force_lock():
    name, head, _s, rec = enroll()
    assert len(set(rec)) == 8 and login(name, rec[0].lower()).status_code == 200 and login(name, rec[0]).status_code == 401
    assert client.get("/api/security/2fa", headers=head).json()["recovery_left"] == 7
    auth._login_failures.clear()
    for _ in range(5):
        assert login(name, "000000").status_code == 401
    assert login(name, rec[1]).status_code == 429
    db = SessionLocal()
    row = db.query(TwoFactor).filter(TwoFactor.username == name).first()
    db.close()
    assert rec[1].replace("-", "") not in row.recovery and _s not in row.secret


def test_setup_and_disable_need_password():
    name, head = new_user("Administrator")
    assert client.post("/api/security/2fa/setup", json={"password": "nope"}, headers=head).status_code == 400
    s = client.post("/api/security/2fa/setup", json={"password": PW}, headers=head).json()
    assert s["qr"].startswith("data:image/svg+xml") and login(name).status_code == 200      # 還沒確認前不生效
    assert client.post("/api/security/2fa/enable", json={"sealed": s["sealed"], "code": "000000"}, headers=head).status_code == 400
    _, other = new_user("Administrator")
    code = twofactor.code_at(s["secret"], int(time.time() // 30))
    assert client.post("/api/security/2fa/enable", json={"sealed": s["sealed"], "code": code}, headers=other).status_code == 400   # 不能拿別人的設定
    n2, h2, _s, rec = enroll()
    assert client.post("/api/security/2fa/disable", json={"password": PW, "code": "1"}, headers=h2).status_code == 400
    assert client.post("/api/security/2fa/disable", json={"password": "x", "code": rec[0]}, headers=h2).status_code == 400
    assert client.post("/api/security/2fa/reset", json={"username": n2}, headers=h2).status_code == 400
    assert client.post("/api/security/2fa/disable", json={"password": PW, "code": rec[0]}, headers=h2).status_code == 200 and login(n2).status_code == 200


def test_secret_change_never_opens_the_door(monkeypatch):
    name, _h, secret, rec = enroll()
    monkeypatch.setattr(twofactor, "JWT_SECRET", "another-secret-" * 4)
    assert login(name).status_code == 401 and login(name, twofactor.code_at(secret, int(time.time() // 30))).status_code == 401
    assert login(name, rec[0]).status_code == 200
    assert client.post("/api/security/2fa/reset", json={"username": name}, headers=ADMIN).status_code == 200 and login(name).status_code == 200
    monkeypatch.delenv("AXIS_JWT_SECRET")
    assert client.post("/api/security/2fa/setup", json={"password": PW}, headers=ADMIN).status_code == 409


def test_rename_and_delete_account_keep_state():
    name, head, _s, _r = enroll()
    new = name + "x"
    assert client.post("/api/user/update_profile", json={"new_name": new}, headers=head).status_code == 200
    assert login(new).json()["detail"] == "OTP_REQUIRED" and not twofactor.enabled(name)
    storage.delete_owner(new)
    assert not twofactor.enabled(new)


# ---------- 勒索鎖 ----------
def test_mass_encrypt_rename_locks_only_that_user():
    bad, hb = new_user()
    ok, ho = new_user()
    for i in range(25):
        put(bad, f"d{i}.docx", b"PK")
    codes = [client.post("/api/cloud/rename", json={"path": f"d{i}.docx", "name": f"d{i}.docx.locked"}, headers=hb).status_code for i in range(25)]
    assert codes == [200] * 20 + [423] * 5
    assert client.post("/api/nas/mkdir", json={"path": "", "name": "x"}, headers=hb).status_code == 423 and client.post("/api/nas/mkdir", json={"path": "", "name": "x"}, headers=ho).status_code == 200
    assert client.get("/api/nas/list", params={"path": ""}, headers=hb).status_code == 200                                      # 還能看、能下載
    assert client.post("/api/nas/delete", json={"path": "d0.docx.locked"}, headers=hb).status_code == 423 and client.post("/api/cloud/trash/purge", json={"paths": ["x"]}, headers=hb).status_code == 423
    db = SessionLocal()
    assert db.query(Notice).filter(Notice.title.contains(bad), Notice.level == "critical").count() == 1
    db.close()
    assert client.get("/api/security/overview", headers=ADMIN).json()["locks"][0]["username"] == bad
    assert client.post("/api/security/unlock", json={"username": bad}, headers=ADMIN).status_code == 200 and client.post("/api/nas/mkdir", json={"path": "", "name": "x"}, headers=hb).status_code == 200


def test_encrypted_overwrite_detected_but_normal_edit_not(tmp_path):
    name, _ = new_user()
    user = {"username": name, "role": "Member"}
    for i in range(20):
        put(name, f"p{i}.jpg", b"\xff\xd8good")
        tmp = tmp_path / "t"
        tmp.write_bytes(b"\xff\xd8edited" if i % 2 else os.urandom(8).replace(b"\xff\xd8", b"00"))
        storage.place(user, str(tmp), storage.resolve(user, f"p{i}.jpg", need="edit"), "replace")
    q = writeguard._events[name]
    assert sum(1 for _, s in q if s) == 10 and len(q) == 20 and name not in writeguard.locks()
    assert not writeguard.odd_rename("a.jpeg", "a.jpg") and not writeguard.odd_rename("資料夾", "新.資料夾") and writeguard.odd_rename("a.pdf", "a.pdf.xyz")


def test_mass_delete_limit_and_switch():
    name, head = new_user()
    for i in range(45):
        put(name, f"f{i}.txt")
    client.post("/api/security/guard", json={"enabled": False, "limit": 20}, headers=ADMIN)
    r = client.post("/api/cloud/trash", json={"paths": [f"f{i}.txt" for i in range(22)]}, headers=head).json()
    assert len(r["done"]) == 22
    client.post("/api/security/guard", json={"enabled": True, "limit": 20}, headers=ADMIN)
    r = client.post("/api/cloud/trash", json={"paths": [f"f{i}.txt" for i in range(22, 45)]}, headers=head).json()
    assert len(r["done"]) == 20 and name in writeguard.locks()


def test_read_only_mode_and_paused_cleanup(monkeypatch):
    name, head = new_user()
    put(name, "a.txt")
    client.post("/api/security/read-only", json={"on": True}, headers=ADMIN)
    for h in (head, ADMIN):
        assert client.post("/api/nas/mkdir", json={"path": "", "name": "n"}, headers=h).status_code == 423
    before = len(snapshots.names())
    snapshots.create()
    snapshots.prune(1)
    assert len(snapshots.names()) == before + 1
    client.post("/api/security/read-only", json={"on": False}, headers=ADMIN)
    assert client.post("/api/nas/mkdir", json={"path": "", "name": "n"}, headers=head).status_code == 200
