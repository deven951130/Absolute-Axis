"""接案中樞通知單主（app/gig_notify.py、app/routers/gigs.py）測試。

規格：docs/specs/gig-notify.md
- 不連外：沒有任何外部通道；GIG_NOTIFY_EXTERNAL 開或關都不會寄送。
- 測試信箱一律用保留網域 example.com（RFC 2606），不放真實信箱。
執行：在 repo 根目錄 `python -m pytest tests`
"""
import sys
import types

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

USERS = {
    "Bearer admin": {"username": "sparkle", "role": "Administrator"},
    "Bearer member": {"username": "friend", "role": "Member"},  # 與 test_boss_hub.py 相同，先跑本檔時它也能用
    "Bearer owner": {"username": "owner", "role": "Member"},
    "Bearer worker": {"username": "worker", "role": "Member"},
    "Bearer other": {"username": "other", "role": "Member"},
}


def fake_optional(authorization: str = Header(None)):
    return USERS.get(authorization)


def fake_required(authorization: str = Header(None)):
    user = USERS.get(authorization)
    if user is None:
        raise HTTPException(401)
    return user


def fake_require_admin(authorization: str = Header(None)):
    user = fake_required(authorization)
    if user["role"] not in ("admin", "Administrator"):
        raise HTTPException(403)
    return user


_saved_utils = sys.modules.get("app.utils")
_utils = types.ModuleType("app.utils")
_utils.require_admin = fake_require_admin
_utils.get_current_user_obj_optional = fake_optional
_utils.get_current_user_obj = fake_required
_utils.log_event = lambda *a, **k: None
sys.modules["app.utils"] = _utils
try:
    from app import gig_notify  # noqa: E402
    from app.database import Base, Gig, GigNotification, get_db  # noqa: E402
    from app.routers import gigs  # noqa: E402
finally:
    if _saved_utils is not None:
        sys.modules["app.utils"] = _saved_utils
    else:
        sys.modules.pop("app.utils", None)

ADMIN = {"Authorization": "Bearer admin"}
OWNER = {"Authorization": "Bearer owner"}
WORKER = {"Authorization": "Bearer worker"}
OTHER = {"Authorization": "Bearer other"}
GUEST_EMAIL = "guest@example.com"


@pytest.fixture
def env(monkeypatch):
    monkeypatch.delenv("GIG_NOTIFY_EXTERNAL", raising=False)
    for k in ("BOSS_TASK_CODE", "BOSS_TASK_CODE_SHA256"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(gigs, "log_event", lambda *a, **k: None)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    def db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app = FastAPI()
    app.include_router(gigs.router)
    app.dependency_overrides[get_db] = db
    # gigs 可能已被其他測試檔用不同的假 app.utils 匯入過：依 gigs 實際綁定的函式覆寫，避免互相干擾
    app.dependency_overrides[gigs.get_current_user_obj] = fake_required
    app.dependency_overrides[gigs.get_current_user_obj_optional] = fake_optional
    app.dependency_overrides[gigs.require_admin] = fake_require_admin
    e = types.SimpleNamespace(client=TestClient(app), Session=Session)
    return e


def _post(env, headers=OWNER, **extra):
    body = {"title": "做網站", "description": "需求", "budget": 5000, **extra}
    r = env.client.post("/api/gigs", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _notes(env, headers=OWNER):
    r = env.client.get("/api/gigs/notifications", headers=headers)
    assert r.status_code == 200
    return r.json()


def test_accept_notifies_creator(env):
    gid = _post(env)
    assert env.client.post(f"/api/gigs/{gid}/accept", headers=WORKER).status_code == 200
    notes = _notes(env)
    assert len(notes) == 1
    assert notes[0]["kind"] == "accepted" and notes[0]["gig_id"] == gid and notes[0]["read"] is False
    assert "worker" in notes[0]["message"]
    assert _notes(env, WORKER) == []  # 承接人自己不收這則


def test_reject_keeps_gig_with_reason_and_notifies(env):
    gid = _post(env)
    r = env.client.post(f"/api/gigs/{gid}/reject", json={"reason": "  預算太低  "}, headers=ADMIN)
    assert r.status_code == 200
    g = [x for x in env.client.get("/api/gigs").json() if x["id"] == gid][0]
    assert g["status"] == "Rejected" and g["reject_reason"] == "預算太低"
    notes = _notes(env)
    assert [n["kind"] for n in notes] == ["rejected"] and "預算太低" in notes[0]["message"]
    # 已拒絕的案件不能再承接或再拒絕
    assert env.client.post(f"/api/gigs/{gid}/accept", headers=OTHER).status_code == 400
    assert env.client.post(f"/api/gigs/{gid}/reject", json={"reason": "x"}, headers=ADMIN).status_code == 400


def test_reject_requires_reason(env):
    gid = _post(env)
    r = env.client.post(f"/api/gigs/{gid}/reject", json={"reason": "   "}, headers=ADMIN)
    assert r.status_code == 400
    assert env.client.get("/api/gigs").json()[0]["status"] == "Open"
    assert _notes(env) == []


def test_only_an_admin_can_reject(env):
    gid = _post(env)
    for headers, status in ((WORKER, 403), (OWNER, 403), ({}, 401)):
        r = env.client.post(f"/api/gigs/{gid}/reject", json={"reason": "不接"}, headers=headers)
        assert r.status_code == status
    g = env.client.get("/api/gigs").json()[0]
    assert g["status"] == "Open" and g["reject_reason"] is None
    assert _notes(env) == []
    assert env.client.post(f"/api/gigs/{gid}/reject", json={"reason": "不接"}, headers=ADMIN).status_code == 200


def test_an_admin_cannot_reject_their_own_gig(env):
    gid = _post(env, headers=ADMIN)
    assert env.client.post(f"/api/gigs/{gid}/reject", json={"reason": "x"}, headers=ADMIN).status_code == 400


def test_complete_notifies_creator_only_when_someone_else_completes(env):
    a = _post(env)
    env.client.post(f"/api/gigs/{a}/accept", headers=WORKER)
    env.client.post(f"/api/gigs/{a}/complete", headers=WORKER)
    b = _post(env)
    env.client.post(f"/api/gigs/{b}/accept", headers=WORKER)
    env.client.post(f"/api/gigs/{b}/complete", headers=OWNER)
    kinds = [(n["gig_id"], n["kind"]) for n in _notes(env)]
    assert (a, "completed") in kinds and (b, "completed") not in kinds


def test_notifications_are_private_and_mark_read(env):
    gid = _post(env)
    env.client.post(f"/api/gigs/{gid}/accept", headers=WORKER)
    nid = _notes(env)[0]["id"]
    assert _notes(env, OTHER) == []
    assert env.client.post(f"/api/gigs/notifications/{nid}/read", headers=OTHER).status_code == 404
    assert env.client.post(f"/api/gigs/notifications/{nid}/read", headers=OWNER).status_code == 200
    assert _notes(env)[0]["read"] is True
    assert env.client.get("/api/gigs/notifications").status_code == 401


def test_guest_must_give_valid_email(env):
    for bad in (None, "", "not-an-email", "a@b", "x" * 250 + "@example.com"):
        body = {"title": "t", "description": "d", "budget": 100, "contact": "Line: abc"}
        if bad is not None:
            body["contact_email"] = bad
        r = env.client.post("/api/gigs", json=body)
        assert r.status_code == 400, bad
    gid = _post(env, headers={}, contact_email=GUEST_EMAIL, contact="Line: abc")
    for headers in ({}, WORKER, ADMIN):
        g = env.client.get("/api/gigs", headers=headers).json()[0]
        assert g["id"] == gid and g["creator"] == "Guest"
        assert "contact_email" not in g and GUEST_EMAIL not in str(g)  # 信箱不出現在列表


def test_guest_contact_line_only_visible_after_login(env):
    _post(env, headers={}, contact_email=GUEST_EMAIL, contact="Line: abc")
    for headers in ({}, {"Authorization": "Bearer expired"}):
        r = env.client.get("/api/gigs", headers=headers)
        assert r.status_code == 200 and "Line: abc" not in r.text
        g = r.json()[0]
        assert g["contact"] is None and g["title"] == "做網站"  # 案件本身仍公開
    for headers in (WORKER, ADMIN):
        assert env.client.get("/api/gigs", headers=headers).json()[0]["contact"] == "Line: abc"


def test_guest_contact_line_is_optional(env):
    _post(env, headers={}, contact_email=GUEST_EMAIL)
    assert env.client.get("/api/gigs", headers=WORKER).json()[0]["contact"] is None


def test_guest_notification_is_held_not_sent(env, monkeypatch):
    monkeypatch.setenv("GIG_NOTIFY_EXTERNAL", "1")  # 開關開了也沒有外部通道，只留待寄紀錄
    gid = _post(env, headers={}, contact_email=GUEST_EMAIL)
    env.client.post(f"/api/gigs/{gid}/reject", json={"reason": "不接"}, headers=ADMIN)
    outbox = env.client.get("/api/gigs/notifications/outbox", headers=ADMIN).json()
    assert outbox["external_enabled"] is True
    assert len(outbox["items"]) == 1
    item = outbox["items"][0]
    assert item["recipient_email"] == GUEST_EMAIL and item["external_status"] == "held"
    assert item["kind"] == "rejected"


def test_outbox_admin_only_and_switch_default_off(env):
    assert env.client.get("/api/gigs/notifications/outbox", headers=OWNER).status_code == 403
    assert env.client.get("/api/gigs/notifications/outbox", headers=ADMIN).json()["external_enabled"] is False


def test_legacy_guest_gig_without_email_is_skipped(env):
    s = env.Session()
    s.add(Gig(title="舊案", description="d", budget=1, creator="Guest", contact="0900", status="Open"))
    s.commit()
    gid = s.query(Gig).first().id
    s.close()
    assert env.client.post(f"/api/gigs/{gid}/accept", headers=WORKER).status_code == 200
    s = env.Session()
    assert s.query(GigNotification).count() == 0
    s.close()


def test_notify_failure_does_not_break_api(env, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(gig_notify, "build_message", boom)
    gid = _post(env)
    r = env.client.post(f"/api/gigs/{gid}/accept", headers=WORKER)
    assert r.status_code == 200
    assert env.client.get("/api/gigs").json()[0]["status"] == "Assigned"
    assert _notes(env) == []


@pytest.mark.parametrize("value,ok", [
    ("a@example.com", True), ("a.b+c@sub.example.com", True),
    ("", False), ("a@b", False), ("a b@example.com", False), (None, False), (123, False),
])
def test_valid_email(value, ok):
    assert gig_notify.valid_email(value) is ok
