"""共用權限、到期、撤銷；分享連結的密碼、登入限制、次數。"""
from datetime import datetime, timedelta

import pytest

from app.database import FileShare, SessionLocal, ShareLink
from app.features import set_setting
from axkit import client, new_user, put

C = "/api/cloud"


@pytest.fixture
def pair():
    a, ha = new_user()
    b, hb = new_user()
    put(a, "共用/a.txt", b"A")
    put(a, "私人.txt", b"secret")
    return a, ha, b, hb


def share(hd, **kw):
    r = client.post(C + "/shares", json=kw, headers=hd)
    assert r.status_code == 200, r.text
    return r.json()


def test_view_share_can_read_folder_but_not_write(pair):
    a, ha, b, hb = pair
    share(ha, path="共用", target=b)
    sp = f"u:{a}"
    assert client.get("/api/nas/list", params={"path": "共用", "space": sp}, headers=hb).json()["permission"] == "view"
    assert client.get("/api/nas/download", params={"path": "共用/a.txt", "space": sp}, headers=hb).content == b"A"
    for path in ("私人.txt", "", "共用/../私人.txt", "共用2"):
        assert client.get("/api/nas/download", params={"path": path, "space": sp}, headers=hb).status_code in (403, 404), path
    assert client.get("/api/nas/list", params={"path": "", "space": sp}, headers=hb).status_code == 403
    for url, body in (("/rename", {"path": "共用/a.txt", "name": "x"}), ("/trash", {"paths": ["共用/a.txt"]}), ("/move", {"paths": ["共用/a.txt"], "dest": ""})):
        assert client.post(C + url, json={**body, "space": sp}, headers=hb).status_code in (400, 403), url
    assert client.post(C + "/uploads", json={"name": "x", "size": 1, "path": "共用", "space": sp}, headers=hb).status_code == 403


def test_edit_share_can_write_inside_but_not_touch_the_shared_item_itself(pair):
    a, ha, b, hb = pair
    share(ha, path="共用", target=b, permission="edit")
    sp = f"u:{a}"
    assert client.post(C + "/rename", json={"path": "共用/a.txt", "name": "b.txt", "space": sp}, headers=hb).status_code == 200
    assert client.post(C + "/rename", json={"path": "共用", "name": "x", "space": sp}, headers=hb).status_code == 403
    assert client.post(C + "/trash", json={"paths": ["共用"], "space": sp}, headers=hb).status_code == 400
    # 刪掉的東西進擁有者的垃圾桶，不是操作者的
    assert client.post(C + "/trash", json={"paths": ["共用/b.txt"], "space": sp}, headers=hb).status_code == 200
    assert [f["name"] for f in client.get("/api/nas/list?mode=trash", headers=ha).json()["files"]] == ["b.txt"]
    assert client.get("/api/nas/list?mode=trash", headers=hb).json()["files"] == []


def test_share_expiry_and_revoke(pair):
    a, ha, b, hb = pair
    s = share(ha, path="共用", target=b, days=1)
    q = {"path": "共用/a.txt", "space": f"u:{a}"}
    assert client.get("/api/nas/download", params=q, headers=hb).status_code == 200
    db = SessionLocal()
    db.query(FileShare).filter(FileShare.id == s["id"]).update({"expires_at": datetime.utcnow() - timedelta(minutes=1)})
    db.commit()
    db.close()
    assert client.get("/api/nas/download", params=q, headers=hb).status_code == 403
    assert client.get("/api/nas/list?mode=shared", headers=hb).json()["files"] == []
    s = share(ha, path="共用", target=b)
    _, hc = new_user()
    assert client.delete(f"{C}/shares/{s['id']}", headers=hc).status_code == 404
    assert client.delete(f"{C}/shares/{s['id']}", headers=ha).status_code == 200
    assert client.get("/api/nas/download", params=q, headers=hb).status_code == 403


def test_trashing_drops_access(pair):
    a, ha, b, hb = pair
    share(ha, path="共用", target=b)
    client.post(C + "/trash", json={"paths": ["共用"]}, headers=ha)
    client.post(C + "/trash/restore", json={"paths": ["共用"]}, headers=ha)
    assert client.get("/api/nas/list?mode=shared", headers=hb).json()["files"] == []


# ---------- 連結 ----------
@pytest.fixture
def admin():
    u, hd = new_user("Administrator")
    put(u, "報告/一.txt", b"1")
    put(u, "二.txt", b"22")
    return u, hd


def link(hd, **kw):
    return client.post(C + "/links", json=kw, headers=hd)


def test_only_admin_creates_links_until_opened_to_members(pair, admin):
    _, ha, _, _ = pair
    assert link(ha, path="私人.txt").status_code == 403
    try:
        assert client.post("/api/features/share_links", json={"access": "member"}, headers=ha).status_code == 403
        assert client.post("/api/features/share_links", json={"access": "member"}, headers=admin[1]).status_code == 200
        assert link(ha, path="私人.txt").status_code == 200
        assert link(ha, path="").status_code == 400
    finally:
        set_setting("feature_access", {})


def test_link_requires_login_by_default(pair, admin):
    r = link(admin[1], path="二.txt").json()
    token = r["url"].split("/")[-1]
    assert r["login_required"] is True
    assert client.post(f"/api/public/links/{token}", json={}).status_code == 401
    d = client.post(f"/api/public/links/{token}", json={}, headers=pair[1]).json()
    assert client.get(d["url"]).content == b"22"


def test_public_link_password_lockout_count_and_revoke(admin):
    r = link(admin[1], path="二.txt", login_required=False, password="open-sesame", max_downloads=1).json()
    token = r["url"].split("/")[-1]
    url = f"/api/public/links/{token}"
    assert client.post(url, json={}).json() == {"need_password": True}
    assert client.post(url, json={"password": "nope"}).status_code == 403
    d = client.post(url, json={"password": "open-sesame"}).json()
    assert client.get(d["url"].replace(token, "x" * 32)).status_code in (401, 404)
    assert client.get(d["url"]).content == b"22"
    assert client.get(d["url"]).status_code == 404      # 次數用完
    r = link(admin[1], path="二.txt", login_required=False, password="open-sesame").json()
    url = "/api/public/links/" + r["url"].split("/")[-1]
    d = client.post(url, json={"password": "open-sesame"}).json()
    for _ in range(5):
        assert client.post(url, json={"password": "bad"}).status_code == 403
    assert client.post(url, json={"password": "open-sesame"}).status_code == 429
    client.post(f"{C}/links/{r['id']}/revoke", headers=admin[1])
    assert client.get(d["url"]).status_code == 404      # 撤銷後已開好的下載也失效


def test_link_expiry_folder_zip_and_token_not_stored(admin):
    r = link(admin[1], path="報告", login_required=False).json()
    token = r["url"].split("/")[-1]
    d = client.post(f"/api/public/links/{token}", json={}).json()
    assert d["is_dir"] and client.get(d["url"]).content[:2] == b"PK"
    db = SessionLocal()
    row = db.get(ShareLink, r["id"])
    assert token not in (row.token_hash, row.path)
    row.expires_at = datetime.utcnow() - timedelta(seconds=1)
    db.commit()
    db.close()
    assert client.post(f"/api/public/links/{token}", json={}).status_code == 404
    assert link(admin[1], path="報告", days=365).status_code == 422
    assert link(admin[1], path="報告", password="123").status_code == 400
