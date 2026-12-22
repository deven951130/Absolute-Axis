"""私有雲：搜尋、改名、移動、複製、批次、打包、垃圾桶、版本、活動、縮圖、續傳。"""
import io
import os
import zipfile
from datetime import datetime, timedelta

import pytest

from app import storage, utils
from app.database import SessionLocal, TrashItem, UploadSession
from app.features import set_setting
from axkit import client, new_user, put

C = "/api/cloud"


@pytest.fixture
def me():
    return new_user()


def names(hd, path="", space=""):
    r = client.get("/api/nas/list", params={"path": path, "space": space}, headers=hd)
    assert r.status_code == 200, r.text
    return sorted(f["name"] for f in r.json()["files"])


def post(hd, url, **body):
    return client.post(C + url, json=body, headers=hd)


# ---------- 搜尋 ----------
def test_search_recurses_and_filters(me):
    u, hd = me
    put(u, "旅行/2026/海邊 日落.jpg", b"1" * 10)
    put(u, "旅行/筆記.txt")
    put(u, "大檔.mp4", b"0" * 2 * 1048576)
    q = lambda **p: sorted(f["path"] for f in client.get(C + "/search", params=p, headers=hd).json()["files"])
    assert q(q="日落 海邊") == ["旅行/2026/海邊 日落.jpg"]
    assert q(kind="doc") == ["旅行/筆記.txt"]
    assert q(min_mb=1) == ["大檔.mp4"]
    assert q(q="筆記", path="旅行/2026") == []
    assert q(q="2026") == ["旅行/2026"]
    os.utime(os.path.join(utils.NAS_ROOT, u, "大檔.mp4"), (1, 1))
    assert "大檔.mp4" not in q(since_days=7)


# ---------- 改名、移動、複製 ----------
def test_rename_keeps_star_share_and_rejects_bad_names(me):
    u, hd = me
    b, hb = new_user()
    put(u, "d/a.txt", b"hi")
    post(hd, "/star", paths=["d/a.txt"])
    post(hd, "/shares", path="d", target=b)
    assert post(hd, "/rename", path="d", name="新資料夾").json()["path"] == "新資料夾"
    assert client.get("/api/nas/list?mode=starred", headers=hd).json()["files"][0]["path"] == "新資料夾/a.txt"
    assert names(hb, "新資料夾", f"u:{u}") == ["a.txt"]
    put(u, "b.txt")
    put(u, "c.txt")
    assert post(hd, "/rename", path="b.txt", name="c.txt").status_code == 409
    for bad in ("", ".x", "a/b", "..", 'q"', "a\\b", "x" * 300, "尾巴."):
        assert post(hd, "/rename", path="b.txt", name=bad).status_code == 400, bad
    assert post(hd, "/rename", path="", name="x").status_code == 400


def test_move_and_copy_never_overwrite(me):
    u, hd = me
    put(u, "a.txt", b"new")
    put(u, "d/a.txt", b"old")
    assert post(hd, "/move", paths=["a.txt"], dest="d").json()["done"] == ["d/a (2).txt"]
    assert open(os.path.join(utils.NAS_ROOT, u, "d", "a.txt"), "rb").read() == b"old"
    assert post(hd, "/copy", paths=["d"], dest="").json()["done"] == ["d (2)"]
    assert names(hd, "d (2)") == ["a (2).txt", "a.txt"]
    assert post(hd, "/move", paths=["d"], dest="d").status_code == 400
    put(u, "d/sub/x")
    assert post(hd, "/copy", paths=["d"], dest="d/sub").status_code == 400
    assert post(hd, "/move", paths=["d"], dest="../other").status_code == 403


def test_batch_reports_partial_failure(me):
    u, hd = me
    put(u, "a.txt")
    r = post(hd, "/trash", paths=["a.txt", "none.txt"]).json()
    assert len(r["done"]) == 1 and r["failed"][0]["path"] == "none.txt"


def test_copy_respects_quota():
    u, hd = new_user(quota=1000)
    put(u, "a.bin", b"0" * 600)
    assert post(hd, "/copy", paths=["a.bin"], dest="").status_code == 400
    assert names(hd) == ["a.bin"]


# ---------- 打包 ----------
def test_zip_is_one_time_and_contains_tree(me):
    u, hd = me
    put(u, "d/中文.txt", b"hello" * 1000)
    put(u, "d/.hidden", b"no")
    os.makedirs(os.path.join(utils.NAS_ROOT, u, "d", "空的"))
    put(u, "x.jpg", b"jpg")
    url = post(hd, "/zip", paths=["d", "x.jpg"]).json()["url"]
    z = zipfile.ZipFile(io.BytesIO(client.get(url).content))
    assert z.testzip() is None
    assert sorted(z.namelist()) == ["d/中文.txt", "d/空的/", "x.jpg"]
    assert z.read("d/中文.txt") == b"hello" * 1000
    assert client.get(url).status_code == 404


# ---------- 垃圾桶與保留 ----------
def test_trash_restores_to_original_folder_without_overwriting(me):
    u, hd = me
    put(u, "d/e/a.txt", b"1")
    stored = post(hd, "/trash", paths=["d/e/a.txt"]).json()["done"][0]
    item = client.get("/api/nas/list?mode=trash", headers=hd).json()["files"][0]
    assert item["original"] == "d/e/a.txt" and item["days_left"] is None
    put(u, "d/e/a.txt", b"2")
    assert post(hd, "/trash/restore", paths=[stored]).json()["done"] == ["d/e/a (2).txt"]
    for bad in ("..", "", "x/../../y"):
        assert post(hd, "/trash/purge", paths=[bad]).status_code == 400


def test_retention_is_off_by_default_and_only_admin_can_change(me):
    u, hd = me
    _, ha = new_user("Administrator")
    put(u, "old.txt")
    put(u, "new.txt")
    post(hd, "/trash", paths=["old.txt", "new.txt"])
    db = SessionLocal()
    db.query(TrashItem).filter(TrashItem.owner == u, TrashItem.stored == "old.txt").update({"deleted_at": datetime.utcnow() - timedelta(days=40)})
    db.commit()
    db.close()
    trash = lambda: sorted(f["name"] for f in client.get("/api/nas/list?mode=trash", headers=hd).json()["files"])
    assert trash() == ["new.txt", "old.txt"]
    assert post(hd, "/retention", trash_days=30, versions_keep=5).status_code == 403
    try:
        assert post(ha, "/retention", trash_days=30, versions_keep=5).status_code == 200
        assert trash() == ["new.txt"]
    finally:
        set_setting("cloud_retention", {})


# ---------- 分段上傳 ----------
def upload(hd, name, data, chunk=4, **kw):
    r = post(hd, "/uploads", name=name, size=len(data), **kw).json()
    if r["status"] != "ready":
        return r
    for i in range(0, len(data), chunk):
        assert client.put(f"{C}/uploads/{r['id']}?offset={i}", content=data[i:i + chunk], headers=hd).status_code == 200
    return client.post(f"{C}/uploads/{r['id']}/finish", headers=hd).json()


def test_upload_resumes_after_interruption(me):
    u, hd = me
    sid = post(hd, "/uploads", name="a.bin", size=10).json()["id"]
    client.put(f"{C}/uploads/{sid}?offset=0", content=b"01234", headers=hd)
    r = client.put(f"{C}/uploads/{sid}?offset=0", content=b"01234", headers=hd)
    assert r.status_code == 409 and r.json()["detail"]["received"] == 5
    assert client.post(f"{C}/uploads/{sid}/finish", headers=hd).status_code == 409
    assert client.get(f"{C}/uploads/{sid}", headers=hd).json()["received"] == 5
    _, other = new_user()
    assert client.get(f"{C}/uploads/{sid}", headers=other).status_code == 404
    assert client.put(f"{C}/uploads/{sid}?offset=5", content=b"567890", headers=hd).status_code == 413
    assert client.put(f"{C}/uploads/{sid}?offset=5", content=b"56789", headers=hd).json()["received"] == 10
    assert client.post(f"{C}/uploads/{sid}/finish", headers=hd).json()["path"] == "a.bin"
    assert open(os.path.join(utils.NAS_ROOT, u, "a.bin"), "rb").read() == b"0123456789"


def test_upload_conflicts(me):
    u, hd = me
    put(u, "a.txt", b"v1")
    assert upload(hd, "a.txt", b"v2")["status"] == "conflict"
    assert upload(hd, "a.txt", b"v2", conflict="skip")["status"] == "skipped"
    assert upload(hd, "a.txt", b"v2", conflict="rename")["name"] == "a (2).txt"
    assert upload(hd, "a.txt", b"v2", conflict="replace")["name"] == "a.txt"
    v = client.get(C + "/versions?path=a.txt", headers=hd).json()
    assert len(v) == 1 and client.get(f"{C}/versions/{v[0]['id']}/download", headers=hd).content == b"v1"


def test_upload_quota_counts_pending_and_bad_names():
    u, hd = new_user(quota=1000)
    assert post(hd, "/uploads", name="a", size=600).status_code == 200
    assert post(hd, "/uploads", name="b", size=600).status_code == 413
    for bad in ("../x", ".env", "a/b"):
        assert post(hd, "/uploads", name=bad, size=1).status_code == 400
    assert post(hd, "/uploads", name="a", size=1, subdir="../..").status_code == 400


def test_upload_folder_and_cancel(me):
    u, hd = me
    assert upload(hd, "a.txt", b"x", subdir="相簿/2026")["path"] == "相簿/2026/a.txt"
    assert upload(hd, "empty.txt", b"")["path"] == "empty.txt"
    sid = post(hd, "/uploads", name="c.txt", size=5).json()["id"]
    assert client.delete(f"{C}/uploads/{sid}", headers=hd).status_code == 200
    assert not os.path.exists(os.path.join(utils.NAS_ROOT, ".uploads", sid + ".part"))
    db = SessionLocal()
    assert db.query(UploadSession).filter(UploadSession.username == u).count() == 0
    db.close()


# ---------- 版本 ----------
def test_versions_restore_is_reversible_and_follow_rename(me):
    u, hd = me
    for v in (b"1", b"2", b"3"):
        upload(hd, "a.txt", v, conflict="replace")
    post(hd, "/rename", path="a.txt", name="b.txt")
    vs = client.get(C + "/versions?path=b.txt", headers=hd).json()
    assert len(vs) == 2
    assert client.post(f"{C}/versions/{vs[-1]['id']}/restore", headers=hd).status_code == 200
    assert open(os.path.join(utils.NAS_ROOT, u, "b.txt"), "rb").read() == b"1"
    assert len(client.get(C + "/versions?path=b.txt", headers=hd).json()) == 3
    _, other = new_user()
    assert client.get(f"{C}/versions/{vs[0]['id']}/download", headers=other).status_code == 403


def test_versions_are_capped(me):
    _, hd = me
    for i in range(storage.VERSIONS_KEEP + 4):
        upload(hd, "a.txt", str(i).encode(), conflict="replace")
    assert len(client.get(C + "/versions?path=a.txt", headers=hd).json()) == storage.VERSIONS_KEEP


# ---------- 活動、用量、資訊 ----------
def test_activity_usage_info(me):
    u, hd = me
    upload(hd, "a.jpg", b"xx")
    post(hd, "/rename", path="a.jpg", name="b.jpg")
    acts = client.get(C + "/activity?path=b.jpg", headers=hd).json()
    assert acts[0]["action"] == "rename" and acts[0]["detail"] == "原名：a.jpg"
    _, other = new_user()
    assert client.get(C + "/activity", headers=other).json() == []
    put(u, "d/c.txt", b"123")
    g = client.get(C + "/usage", headers=hd).json()
    assert g["used"] == 5 and g["files"] == 2 and g["largest"][0]["path"] == "d/c.txt"
    i = client.get(C + "/info?path=d", headers=hd).json()
    assert (i["is_dir"], i["files"], i["size"]) == (True, 1, 3)


# ---------- 縮圖 ----------
def test_thumbnail_and_bad_images(me):
    from PIL import Image
    u, hd = me
    b = io.BytesIO()
    Image.new("RGB", (1200, 800), "red").save(b, "JPEG")
    put(u, "p.jpg", b.getvalue())
    put(u, "bad.jpg", b"not an image")
    put(u, "t.txt")
    r = client.get(C + "/thumb?path=p.jpg", headers=hd)
    assert r.headers["content-type"] == "image/webp"
    assert max(Image.open(io.BytesIO(r.content)).size) == 320
    for p in ("bad.jpg", "t.txt"):
        assert client.get(C + f"/thumb?path={p}", headers=hd).status_code == 404
    assert client.get(C + "/thumb?path=p.jpg&size=999", headers=hd).status_code == 404


def test_everything_needs_login():
    for m, url in (("GET", "/search"), ("GET", "/usage"), ("GET", "/activity"), ("GET", "/info?path=a"), ("GET", "/thumb?path=a"), ("GET", "/shares"), ("GET", "/links")):
        assert client.request(m, C + url).status_code == 401, url
    for url in ("/rename", "/move", "/copy", "/trash", "/zip", "/shares", "/links", "/uploads", "/retention"):
        assert client.post(C + url, json={}).status_code == 401, url
