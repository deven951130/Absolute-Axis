"""共用資料夾權限與配額、檔名索引、WebDAV、SMB／NFS 設定。"""
import base64
import os
from urllib.parse import quote
from xml.etree import ElementTree

import pytest
from axkit import client, new_user, put

from app import fileindex, snapshots, storage, utils

NAME, ADMIN = new_user("Administrator", quota=50 * 1024 * 1024)
EDIT_NAME, EDIT = new_user(quota=20 * 1024 * 1024)
VIEW_NAME, VIEW = new_user(quota=20 * 1024 * 1024)
OUT_NAME, OUT = new_user(quota=20 * 1024 * 1024)
_n = 0


def folder(quota_gb=0.01, **access):
    global _n
    _n += 1
    r = client.post("/api/shared/folders", json={"name": f"家庭{_n}", "quota_gb": quota_gb, "access": access or {EDIT_NAME: "edit", VIEW_NAME: "view"}}, headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()["id"], f"u:@{r.json()['id']}", f"家庭{_n}"


def upload(head, space, name, data=b"hi", path=""):
    s = client.post("/api/cloud/uploads", json={"name": name, "size": len(data), "path": path, "space": space, "conflict": "replace"}, headers=head)
    if s.status_code != 200:
        return s
    i = s.json()["id"]
    client.put(f"/api/cloud/uploads/{i}?offset=0", content=data, headers=head)
    return client.post(f"/api/cloud/uploads/{i}/finish", headers=head)


def ls(head, space, path=""):
    r = client.get("/api/nas/list", params={"path": path, "space": space}, headers=head)
    return {f["name"] for f in r.json()["files"]} if r.status_code == 200 else r.status_code


def test_admin_only():
    for m, url in (("get", "folders"), ("post", "folders"), ("put", "folders/1"), ("delete", "folders/1"), ("get", "quotas"), ("post", "quotas"), ("get", "webdav"), ("post", "webdav"), ("post", "webdav/passwords"),
                   ("post", "export"), ("get", "index"), ("post", "index"), ("delete", "thumbs")):
        assert getattr(client, m)(f"/api/shared/{url}", headers=OUT).status_code == 403, url
        assert getattr(client, m)(f"/api/shared/{url}").status_code == 401, url


def test_acl_everywhere():
    fid, sp, _ = folder()
    r = upload(EDIT, sp, "a.txt")
    assert r.status_code == 200, r.text
    assert ls(EDIT, sp) == ls(VIEW, sp) == {"a.txt"} and ls(OUT, sp) == 403 and ls(ADMIN, sp) == 403     # 管理員沒被加進名單也看不到內容
    body = {"path": "a.txt", "paths": ["a.txt"], "name": "b.txt", "space": sp, "dest": "", "dest_space": ""}
    for head, codes in ((VIEW, {403}), (OUT, {403})):
        assert upload(head, sp, "x.txt").status_code in codes
        assert client.post("/api/cloud/rename", json=body, headers=head).status_code in codes
        assert client.post("/api/nas/mkdir", json={"path": "", "name": "d", "space": sp}, headers=head).status_code in codes
    for url, kw in (("/api/nas/ticket", {"json": {"path": "a.txt", "space": sp}}), ("/api/cloud/zip", {"json": {"paths": ["a.txt"], "space": sp}})):
        assert client.post(url, headers=OUT, **kw).status_code == 403 and client.post(url, headers=VIEW, **kw).status_code == 200
    for bad in ("u:@", "u:@999", "u:@1/../x", "u:@-1", "u:@１"):
        assert ls(EDIT, bad) == 403
    for path in ("../" + EDIT_NAME, "/../../x"):
        assert client.get("/api/nas/list", params={"path": path, "space": sp}, headers=EDIT).status_code == 403
    client.put(f"/api/shared/folders/{fid}", json={"name": f"改名{fid}", "quota_gb": 0.01, "access": {VIEW_NAME: "view"}}, headers=ADMIN)       # 收回權限立刻生效
    assert ls(EDIT, sp) == 403 and ls(VIEW, sp) == {"a.txt"}


def test_group_quota_trash_and_delete():
    fid, sp, name = folder(quota_gb=0.001)
    assert upload(EDIT, sp, "big.bin", b"0" * 1_200_000).status_code == 413
    assert upload(EDIT, sp, "s.txt").status_code == 200
    q = {r["owner"]: r for r in client.get("/api/shared/quotas", headers=ADMIN).json()["rows"]}
    assert q[f"@{fid}"]["name"] == name and NAME in q
    assert client.post("/api/shared/quotas", json={"owner": f"@{fid}", "quota_gb": 0.01}, headers=ADMIN).status_code == 200
    assert upload(EDIT, sp, "big.bin", b"0" * 1_200_000).status_code == 200
    assert client.delete(f"/api/shared/folders/{fid}", headers=ADMIN).status_code == 409                    # 還有檔案不能刪
    for f in ("s.txt", "big.bin"):
        r = client.post("/api/cloud/trash", json={"paths": [f], "space": sp}, headers=EDIT)
        assert r.status_code == 200, r.text
    assert ls(EDIT, sp) == set() and client.get(f"/api/shared/folders/{fid}/trash", headers=VIEW).status_code == 403
    assert {t["stored"] for t in client.get(f"/api/shared/folders/{fid}/trash", headers=EDIT).json()} == {"s.txt", "big.bin"}
    client.post(f"/api/shared/folders/{fid}/trash", json={"stored": "s.txt"}, headers=EDIT)
    assert ls(EDIT, sp) == {"s.txt"}
    assert client.post(f"/api/shared/folders/{fid}/trash", json={"stored": "../../axis.db", "forever": True}, headers=EDIT).status_code == 404
    client.post("/api/cloud/trash", json={"paths": ["s.txt"], "space": sp}, headers=EDIT)
    for f in ("s.txt", "big.bin"):
        client.post(f"/api/shared/folders/{fid}/trash", json={"stored": f, "forever": True}, headers=EDIT)
    assert client.delete(f"/api/shared/folders/{fid}", headers=ADMIN).status_code == 200
    assert folder()[0] > fid                                                                               # 編號不重複使用


def test_group_snapshot_restore():
    _fid, sp, _ = folder()
    upload(EDIT, sp, "帳本.txt", b"v1")
    snapshots.create()
    s = snapshots.names()[0]
    client.post("/api/features/snapshots", json={"access": "member"}, headers=ADMIN)
    url = f"/api/nas-admin/snapshots/{s}"
    assert client.get(url + "/files", params={"space": sp}, headers=VIEW).json()[0]["name"] == "帳本.txt"
    assert client.get(url + "/files", params={"space": sp}, headers=OUT).status_code == 403 and client.get(url + "/files", params={"space": f"u:{NAME}"}, headers=OUT).status_code == 400
    assert client.post(url + "/restore", json={"path": "帳本.txt", "space": sp}, headers=OUT).status_code == 403
    r = client.post(url + "/restore", json={"path": "帳本.txt", "space": sp}, headers=VIEW).json()["folder"]
    assert open(os.path.join(utils.NAS_ROOT, VIEW_NAME, r, "帳本.txt"), "rb").read() == b"v1"
    client.post("/api/features/snapshots", json={"access": "admin"}, headers=ADMIN)


# ---------- 索引 ----------
def test_index_search_is_fresh_and_private():
    _fid, sp, name = folder()
    find = lambda head, q: {f["path"] for f in client.get("/api/shared/search", params={"q": q}, headers=head).json()["files"]}
    put(OUT_NAME, "合約/報價單.pdf", b"x")
    fileindex.touch(OUT_NAME)
    assert find(OUT, "報價") == {"合約/報價單.pdf"} and find(VIEW, "報價") == set()
    upload(EDIT, sp, "報價100%.txt")
    got = client.get("/api/shared/search", params={"q": "報價"}, headers=VIEW).json()["files"]
    assert got[0]["place"] == name and got[0]["owner"] == sp[2:] and find(OUT, "報價") == {"合約/報價單.pdf"}
    assert find(VIEW, "100%") == {"報價100%.txt"} and find(OUT, "%") == set()
    client.post("/api/cloud/rename", json={"path": "報價100%.txt", "name": "新名字.txt", "space": sp}, headers=EDIT)
    assert find(VIEW, "報價") == set() and find(VIEW, "新名字") == {"新名字.txt"}
    client.post("/api/cloud/trash", json={"paths": ["新名字.txt"], "space": sp}, headers=EDIT)
    assert find(VIEW, "新名字") == set()


# ---------- WebDAV ----------
@pytest.fixture()
def dav():
    client.post("/api/features/webdav", json={"access": "member"}, headers=ADMIN)
    client.post("/api/shared/webdav", json={"on": True}, headers=ADMIN)

    def make(name, head, read_only=False):
        token = client.post("/api/shared/webdav/passwords", json={"name": "筆電", "read_only": read_only, "password": "test-pass-1"}, headers=head).json()["password"]
        auth = {"Authorization": "Basic " + base64.b64encode(f"{name}:{token}".encode()).decode()}
        return lambda m, path="", data=None, **h: client.request(m, "/dav/" + quote(path), content=data, headers={**auth, **{k.replace("_", "-"): v for k, v in h.items()}})
    yield make
    client.post("/api/shared/webdav", json={"on": False}, headers=ADMIN)
    client.post("/api/features/webdav", json={"access": "admin"}, headers=ADMIN)


def names(r):
    assert r.status_code == 207, r.text
    return [e.text for e in ElementTree.fromstring(r.content).iter("{DAV:}displayname")]


def test_webdav_off_and_auth(dav):
    go = dav(EDIT_NAME, EDIT)
    assert go("PROPFIND", Depth="0").status_code == 207
    r = client.request("PROPFIND", "/dav/")
    assert r.status_code == 401 and "Basic" in r.headers["WWW-Authenticate"]
    assert client.request("PROPFIND", "/dav/", headers=EDIT).status_code == 401              # 網站登入憑證不能用
    for bad in ("Basic !!!", "Basic " + base64.b64encode(f"{EDIT_NAME}:".encode()).decode(), "Basic " + base64.b64encode(f"{EDIT_NAME}:x".encode()).decode()):
        assert client.request("PROPFIND", "/dav/", headers={"Authorization": bad}).status_code == 401
    pid = client.get("/api/shared/webdav", headers=EDIT).json()["passwords"][-1]
    assert pid["used"]
    assert client.delete(f"/api/shared/webdav/passwords/{pid['id']}", headers=OUT).status_code == 200 and go("PROPFIND").status_code == 207    # 刪不到別人的
    client.post("/api/features/webdav", json={"access": "admin"}, headers=ADMIN)
    assert go("PROPFIND").status_code == 401
    client.post("/api/features/webdav", json={"access": "member"}, headers=ADMIN)
    client.delete(f"/api/shared/webdav/passwords/{pid['id']}", headers=EDIT)
    assert go("PROPFIND").status_code == 401
    client.post("/api/shared/webdav", json={"on": False}, headers=ADMIN)
    assert client.request("PROPFIND", "/dav/").status_code == 404


def test_webdav_file_operations(dav):
    _fid, sp, group = folder()
    go, H = dav(EDIT_NAME, EDIT), "我的檔案/"
    assert go("OPTIONS").headers["DAV"] == "1, 2" and set(names(go("PROPFIND", Depth="1"))) >= {"Absolute Axis", "我的檔案", group}
    assert go("PROPFIND", Depth="infinity").status_code == 403
    assert go("MKCOL", H + "文件").status_code == 201 and go("MKCOL", H + "文件").status_code == 405 and go("MKCOL", H + "沒有/x").status_code == 409
    assert go("PUT", H + "文件/a & b.html", b"<script>1</script>").status_code == 201 and go("PUT", H + "文件/a & b.html", b"v2").status_code == 204
    r = go("GET", H + "文件/a & b.html")
    assert r.content == b"v2" and r.headers["content-type"] == "application/octet-stream" and "attachment" in r.headers["content-disposition"] and r.headers["content-security-policy"] == "sandbox"
    assert go("HEAD", H + "文件/a & b.html").headers["content-length"] == "2" and "a & b.html" in names(go("PROPFIND", H + "文件", Depth="1"))
    vs = client.get("/api/cloud/versions", params={"path": "文件/a & b.html"}, headers=EDIT)
    assert vs.status_code == 200 and "v2" not in vs.text and len(vs.json() if isinstance(vs.json(), list) else vs.json()["versions"]) == 1     # 覆蓋有留舊版
    to = lambda p: "http://testserver/dav/" + quote(p)
    assert go("COPY", H + "文件/a & b.html", Destination=to(f"{group}/共用.html")).status_code == 201 and ls(EDIT, sp) == {"共用.html"}
    assert go("MOVE", H + "文件", Destination=to(H + "新文件")).status_code == 201 and go("GET", H + "新文件/a & b.html").content == b"v2"
    assert go("MOVE", H + "新文件", Destination=to(H + "新文件/裡面")).status_code == 403
    assert go("MOVE", H + "新文件/a & b.html", Destination="http://evil.test/dav/x").status_code == 502
    go("PUT", H + "c.txt", b"c")
    assert go("COPY", H + "c.txt", Destination=to(f"{group}/共用.html"), Overwrite="F").status_code == 412
    assert go("COPY", H + "c.txt", Destination=to(f"{group}/共用.html")).status_code == 204
    assert "共用.html" in storage.trash_meta(sp[2:])                                         # 被蓋掉的進最近刪除
    assert go("DELETE", H + "c.txt").status_code == 204 and "c.txt" in storage.trash_meta(EDIT_NAME)
    assert go("LOCK", H + "c.txt").headers["Lock-Token"].startswith("<opaque") and go("UNLOCK", H + "c.txt").status_code == 204


def test_webdav_limits(dav):
    _fid, sp, group = folder()
    view, ro = dav(VIEW_NAME, VIEW), dav(EDIT_NAME, EDIT, True)
    assert view("PUT", group + "/x.txt", b"x").status_code == 403 and view("PUT", "我的檔案/x.txt", b"x").status_code == 201
    for m in ("PUT", "DELETE", "MKCOL", "MOVE", "LOCK", "PROPPATCH"):
        assert ro(m, "我的檔案/x.txt", b"").status_code == 403, m
    assert dav(OUT_NAME, OUT)("PROPFIND", group).status_code == 404                           # 沒權限的共用資料夾像不存在
    go = dav(EDIT_NAME, EDIT)
    for p in ("我的檔案/../" + OUT_NAME, "../x", ".trash", "我的檔案/.uploads/x"):
        assert go("PUT", p, b"x").status_code in (403, 404, 405)
    for p in ("", "我的檔案", group):
        assert go("DELETE", p).status_code == 403
    assert go("PUT", "我的檔案/huge.bin", b"0" * 21 * 1024 * 1024).status_code == 413
    assert not [f for f in os.listdir(os.path.join(utils.NAS_ROOT, ".uploads")) if f.startswith("dav-")]


# ---------- SMB／NFS ----------
def test_webdav_password_needs_reconfirm_and_dies_with_password_change(dav):
    """品管 12-25 #64 中：只有登入憑證換不到 WebDAV 權限；改密碼後舊的連線密碼全部失效。"""
    from app.routers.auth import _login_failures
    name, head = new_user()
    url = "/api/shared/webdav/passwords"
    assert client.post(url, json={"name": "a"}, headers=head).status_code == 400
    assert client.post(url, json={"name": "a", "password": "wrong-pass"}, headers=head).status_code == 400
    _login_failures.clear()
    assert client.get("/api/shared/webdav", headers=head).json()["passwords"] == []
    go = dav(name, head)
    assert go("PROPFIND", Depth="0").status_code == 207
    assert client.post("/api/user/update_profile", json={"new_pass": "test-pass-2"}, headers=head).status_code == 200
    assert go("PROPFIND", Depth="0").status_code == 401 and client.get("/api/shared/webdav", headers=head).json()["passwords"] == []
    go2 = client.post(url, json={"name": "b", "password": "test-pass-2"}, headers=head)
    assert go2.status_code == 200
    assert client.post("/api/admin/update_user", json={"target_user": name, "new_pass": "test-pass-3"}, headers=ADMIN).status_code == 200
    assert client.get("/api/shared/webdav", headers=head).json()["passwords"] == []


def test_reconfirm_asks_code_when_2fa_on(monkeypatch):
    from app import twofactor
    name, head = new_user()
    client.post("/api/features/webdav", json={"access": "member"}, headers=ADMIN)
    monkeypatch.setattr(twofactor, "enabled", lambda u: True)
    r = client.post("/api/shared/webdav/passwords", json={"name": "a", "password": "test-pass-1"}, headers=head)
    assert r.status_code == 400 and "驗證碼" in r.json()["detail"]
    client.post("/api/features/webdav", json={"access": "admin"}, headers=ADMIN)


def test_deleted_account_snapshots_not_inherited():
    """品管 12-25 #63 中：刪除帳號後同名新帳號看不到舊快照；改名時快照跟著走。"""
    from app.database import SessionLocal, User
    gone, _ = new_user()
    moved, _ = new_user()
    put(gone, "文件/秘密.txt", b"old")
    put(moved, "文件/a.txt", b"mine")
    snapshots.create()
    snap = snapshots.names()[0]
    storage.delete_owner(gone)
    with pytest.raises(snapshots.SnapshotError):
        snapshots.inside(snap, gone, "文件/秘密.txt")
    parked = [n for n in os.listdir(os.path.join(snapshots.folder(), snap)) if n.startswith(f".deleted-{gone}-")]
    assert len(parked) == 1     # 沒有直接刪：勒索鎖期間快照要保留，輪替時才清
    with pytest.raises(snapshots.SnapshotError):
        snapshots.inside(snap, parked[0], "")
    new = "u" + moved[1:] + "x"
    storage.rename_owner(moved, new)
    assert open(snapshots.inside(snap, new, "文件/a.txt"), "rb").read() == b"mine"
    with pytest.raises(snapshots.SnapshotError):
        snapshots.inside(snap, moved, "文件/a.txt")
    snapshots.remove(snap)


def test_export_config_text():
    fid, _sp, _ = folder()
    post = lambda **k: client.post("/api/shared/export", json={"folder_id": fid, "host_path": "/opt/axis/nas", "protocol": "smb", "users": "tom amy", **k}, headers=ADMIN)
    t = post().json()["text"]
    assert f"path = /opt/axis/nas/@{fid}" in t and "read only = yes" in t and "guest ok = no" in t and "smb encrypt = required" in t and "valid users = tom amy" in t
    assert "(ro,sync" in post(protocol="nfs").json()["text"] and "root_squash" in post(protocol="nfs", write=True).json()["text"]
    for bad in ({"network": "0.0.0.0/0"}, {"network": "8.8.8.0/24"}, {"network": "x"}, {"users": ""}, {"host_path": "/a/../etc"}):
        assert post(**bad).status_code == 400, bad
    for bad in ({"users": "a\n[evil]"}, {"host_path": "/a b\nx"}, {"users": "$(reboot)"}):
        assert post(**bad).status_code == 422, bad
