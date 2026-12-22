"""私有雲預覽：短效票證只能讀指定的那一個檔案。"""
import pytest

from axkit import client, new_user, put


def _ticket(headers, path, owner=None):
    return client.post("/api/nas/ticket", json={"path": path, "space": f"u:{owner}" if owner else ""}, headers=headers)


def test_ticket_streams_ranges_without_login_header():
    name, hd = new_user()
    put(name, "影片/a.mp4", bytes(range(200)))
    t = _ticket(hd, "影片/a.mp4").json()
    assert (t["mime"], t["size"]) == ("video/mp4", 200)
    r = client.get(t["url"], headers={"Range": "bytes=10-19"})
    assert r.status_code == 206 and r.content == bytes(range(10, 20))
    assert r.headers["content-disposition"].startswith("inline")


@pytest.mark.parametrize("name", ["x.html", "x.svg", "x.js", "x"])
def test_active_content_is_never_served_inline(name):
    u, hd = new_user()
    put(u, name, "<script>alert(1)</script>")
    r = client.get(_ticket(hd, name).json()["url"])
    assert r.headers["content-disposition"].startswith("attachment")
    assert r.headers["content-type"] == "application/octet-stream"


def test_ticket_is_not_a_login_token_and_login_token_is_not_a_ticket():
    u, hd = new_user()
    put(u, "a.png")
    token = _ticket(hd, "a.png").json()["url"].split("t=")[1]
    assert client.get("/api/nas/list", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert client.get("/api/nas/stream", params={"t": hd["Authorization"][7:]}).status_code == 401
    assert client.get("/api/nas/stream", params={"t": "bad"}).status_code == 401


def test_ticket_respects_sharing_and_stops_when_share_is_gone():
    a, ha = new_user()
    b, hb = new_user()
    put(a, "s.png", b"img")
    assert _ticket(hb, "s.png", a).status_code == 403
    client.post("/api/nas/share", json={"path": "s.png", "target_user": b}, headers=ha)
    url = _ticket(hb, "s.png", a).json()["url"]
    assert client.get(url).content == b"img"
    from app.database import FileShare, SessionLocal
    db = SessionLocal()
    db.query(FileShare).filter(FileShare.owner == a).delete()
    db.commit()
    db.close()
    assert client.get(url).status_code == 403


def test_missing_file_folder_and_escape():
    u, hd = new_user()
    put(u, "d/a.txt")
    assert _ticket(hd, "none.txt").status_code == 404
    assert _ticket(hd, "d").status_code == 404
    assert _ticket(hd, "../other/a.txt").status_code == 403
    assert client.post("/api/nas/ticket", json={"path": "d/a.txt"}).status_code == 401


def test_recent_paths_use_forward_slashes():
    u, hd = new_user()
    put(u, "p/q/a.txt")
    assert client.get("/api/nas/list?mode=recent", headers=hd).json()["files"][0]["path"] == "p/q/a.txt"
