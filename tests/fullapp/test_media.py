"""相簿、影音庫、下載中心。"""
import io
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import urllib3
from axkit import client, new_user, put
from PIL import Image

from app.routers import downloads as dl
from app.routers import media

NAME, ADMIN = new_user("Administrator", quota=50 * 1024 * 1024)
MEMBER = new_user()[1]


def jpeg(date=None, size=(40, 30), orient=None):
    im, b, ex = Image.new("RGB", size, "red"), io.BytesIO(), Image.Exif()
    if date:
        ex[0x0132] = date
    if orient:
        ex[0x0112] = orient
    im.save(b, "JPEG", exif=ex)
    return b.getvalue()


def test_default_admin_only_and_openable():
    for url in ("/api/media/photos", "/api/media/albums", "/api/media/videos", "/api/downloads"):
        assert client.get(url, headers=MEMBER).status_code == 403 and client.get(url).status_code == 401
    assert client.post("/api/features/photos", json={"access": "member"}, headers=ADMIN).status_code == 200
    try:
        assert client.get("/api/media/photos", headers=MEMBER).json()["photos"] == []   # 看不到別人的照片
    finally:
        client.post("/api/features/photos", json={"access": "admin"}, headers=ADMIN)
    assert client.post("/api/features/downloads", json={"access": "member"}, headers=ADMIN).status_code == 400


def test_photo_timeline_and_albums():
    put(NAME, "相片/a.jpg", jpeg("2026:05:01 08:00:00"))
    put(NAME, "相片/b.jpg", jpeg("2026:11:02 09:30:00", orient=6))
    put(NAME, "壞掉.jpg", b"not an image")
    put(NAME, ".隱藏.jpg", jpeg())
    got = client.get("/api/media/photos", headers=ADMIN).json()
    by = {p["path"]: p for p in got["photos"]}
    assert set(by) == {"相片/a.jpg", "相片/b.jpg", "壞掉.jpg"} and got["pending"] == 0
    assert by["相片/a.jpg"]["date"] == "2026-05-01T08:00:00" and by["相片/a.jpg"]["exif"] and not by["壞掉.jpg"]["exif"]
    assert (by["相片/b.jpg"]["w"], by["相片/b.jpg"]["h"]) == (30, 40)

    aid = client.post("/api/media/albums", json={"name": "旅行", "paths": ["相片/a.jpg", "相片/a.jpg"]}, headers=ADMIN).json()["id"]
    assert client.post(f"/api/media/albums/{aid}/add", json={"paths": ["相片/b.jpg"]}, headers=ADMIN).json()["added"] == 1
    client.post("/api/cloud/rename", json={"path": "相片", "name": "照片", "space": ""}, headers=ADMIN)   # 改名後相簿跟著走
    assert {p["path"] for p in client.get(f"/api/media/photos?album={aid}", headers=ADMIN).json()["photos"]} == {"照片/a.jpg", "照片/b.jpg"}
    assert client.get("/api/media/albums", headers=ADMIN).json()[0]["count"] == 2
    other = new_user("Administrator")[1]
    assert client.get(f"/api/media/photos?album={aid}", headers=other).status_code == 404
    assert client.delete(f"/api/media/albums/{aid}", headers=other).status_code == 404
    assert client.delete(f"/api/media/albums/{aid}", headers=ADMIN).status_code == 200
    assert "照片/a.jpg" in {p["path"] for p in client.get("/api/media/photos", headers=ADMIN).json()["photos"]}


def test_exif_is_read_in_batches(monkeypatch):
    monkeypatch.setattr(media, "EXIF_PER_REQUEST", 2)
    name, head = new_user("Administrator")
    for i in range(3):
        put(name, f"{i}.jpg", jpeg("2026:01:01 00:00:00"))
    assert client.get("/api/media/photos", headers=head).json()["pending"] == 1
    assert client.get("/api/media/photos", headers=head).json()["pending"] == 0


def test_videos_progress_subtitles():
    put(NAME, "影片/片.mp4", b"0")
    put(NAME, "影片/片.srt", "1\r\n00:00:01,500 --> 00:00:03,000\r\n哈囉\r\n".encode("big5"))
    put(NAME, "影片/舊.avi", b"0")
    assert client.post("/api/media/progress", json={"path": "影片/片.mp4", "position": 65.5, "duration": 120}, headers=ADMIN).status_code == 200
    by = {v["path"]: v for v in client.get("/api/media/videos", headers=ADMIN).json()["items"]}
    assert by["影片/片.mp4"]["position"] == 65.5 and by["影片/片.mp4"]["subtitles"] == [".srt"] and by["影片/片.mp4"]["playable"] and not by["影片/舊.avi"]["playable"]
    r = client.get("/api/media/subtitle", params={"path": "影片/片.mp4"}, headers=ADMIN)
    assert r.text.startswith("WEBVTT") and "00:00:01.500 --> 00:00:03.000" in r.text and "哈囉" in r.text
    assert client.get("/api/media/subtitle", params={"path": "影片/舊.avi"}, headers=ADMIN).status_code == 404


# ---------- 下載中心 ----------
@pytest.mark.parametrize("ip,ok", [("8.8.8.8", True), ("2606:4700:4700::1111", True), ("127.0.0.1", False), ("10.0.0.5", False), ("192.168.1.1", False), ("172.16.0.1", False),
                                   ("169.254.169.254", False), ("100.64.0.1", False), ("0.0.0.0", False), ("::1", False), ("fe80::1", False), ("fd00::1", False),
                                   ("::ffff:127.0.0.1", False), ("64:ff9b::7f00:1", False), ("224.0.0.1", False)])
def test_public_ip(ip, ok):
    assert dl.public_ip(ip) is ok


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.com/x", "http://127.0.0.1/", "http://localhost/", "http://[::1]/", "http://169.254.169.254/latest", "http://2130706433/",
                                 "http://user:pw@example.com/", "http://127.0.0.1:22/", "https:///x", "http://exa mple.com/"])
def test_bad_urls_rejected(url):
    assert client.post("/api/downloads", json={"url": url}, headers=ADMIN).status_code in (400, 422)


def test_any_private_address_blocks_host(monkeypatch):
    monkeypatch.setattr(dl.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("8.8.8.8", 80)), (0, 0, 0, "", ("10.0.0.1", 80))])
    with pytest.raises(dl.DownloadError, match="內部網路"):
        dl.check_url("http://example.com/")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/go":
            self.send_response(302)
            self.send_header("Location", "/f/%E6%AA%94.bin?sig=secret")
            self.end_headers()
        elif self.path == "/evil":
            self.send_response(302)
            self.send_header("Location", "http://internal.test/")
            self.end_headers()
        elif self.path == "/slow":
            self.send_response(200)
            self.end_headers()
            try:
                for _ in range(200):
                    self.wfile.write(b"x" * 300000)
                    time.sleep(0.02)
            except OSError:
                pass
        else:
            body = b"d" * 100000
            self.send_response(200)
            self.send_header("Content-Length", str(len(body) * (2 if self.path == "/cut" else 1)))
            if self.path == "/name":
                self.send_header("Content-Disposition", 'attachment; filename="../../etc/pw.txt"')
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture()
def site(monkeypatch):
    """本機假網站；只把 example.test 當成公開位址放行，其他位址照原本的規則。"""
    srv = HTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    real = dl.check_url

    def check(url):
        if "://example.test/" in url:
            return "http", "example.test", port, "127.0.0.1", url.split("example.test", 1)[1]
        return real(url)
    monkeypatch.setattr(dl, "check_url", check)
    yield "http://example.test"
    srv.shutdown()


def fetch(url, head=ADMIN, until=("done", "failed", "cancelled")):
    jid = client.post("/api/downloads", json={"url": url}, headers=head).json()["id"]
    for _ in range(100):
        job = next(j for j in client.get("/api/downloads", headers=head).json() if j["id"] == jid)
        if job["status"] in until:
            return job
        time.sleep(0.05)
    raise AssertionError(job)


def test_download_flow(site):
    base = os.path.join(dl.utils.NAS_ROOT, NAME)
    job = fetch(site + "/go")
    assert (job["status"], job["name"], job["received"]) == ("done", "檔.bin", 100000) and os.path.getsize(os.path.join(base, "檔.bin")) == 100000
    assert "secret" not in str(job)
    job = fetch(site + "/name")
    assert job["status"] == "done" and "/" not in job["name"] and os.path.exists(os.path.join(base, job["name"]))
    assert fetch(site + "/evil")["message"] in ("找不到這個網站", "不能下載內部網路的位址")
    assert fetch(site + "/cut")["status"] == "failed"
    poor = new_user("Administrator", quota=50000)[1]
    assert "空間不足" in fetch(site + "/f/x.bin", poor)["message"]
    assert "超過空間上限" in fetch(site + "/slow", poor)["message"]
    job = fetch(site + "/slow", until=("run",))
    assert client.delete(f"/api/downloads/{job['id']}", headers=ADMIN).status_code == 409
    client.post(f"/api/downloads/{job['id']}/cancel", headers=ADMIN)
    for _ in range(60):
        now = next(j for j in client.get("/api/downloads", headers=ADMIN).json() if j["id"] == job["id"])["status"]
        if now == "cancelled":
            break
        time.sleep(0.05)
    assert now == "cancelled"
    assert not [f for f in os.listdir(os.path.join(dl.utils.NAS_ROOT, ".uploads")) if f.startswith("dl-")]
