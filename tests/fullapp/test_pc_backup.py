"""電腦備份（docs/specs/pc-backup.md）：用真的備份程式對真的伺服器跑，再檢查伺服器上的檔案。"""
import base64
import hashlib
import importlib.util
import json
import os
import socket
import threading
import time
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest
import uvicorn

from axkit import app, client, new_user, put
from app import pc_backup as store
from app.database import PcBackupDevice, SessionLocal, User

SCRIPT = Path(__file__).resolve().parents[2] / "static" / "agent" / "axis_backup.pyw"


def _load():
    loader = SourceFileLoader("axis_backup", str(SCRIPT))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("axis_backup", loader))
    loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def base_url():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    t = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    t.start()
    while not server.started:
        time.sleep(0.02)
    yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    server.should_exit = True
    t.join(10)


@pytest.fixture(autouse=True)
def no_reserve(monkeypatch):
    monkeypatch.setattr(store, "RESERVE", 0)


@pytest.fixture
def pc(base_url, tmp_path, monkeypatch):
    """一台已配對的電腦：agent＝備份程式，src＝要備份的資料夾。"""
    agent = _load()
    monkeypatch.setattr(agent, "HOME", tmp_path / "home")
    monkeypatch.setattr(agent, "RETRY_WAIT", ())
    name, hd = new_user("Administrator")
    dev = client.post("/api/pc-backup/devices", json={"name": "書房桌機"}, headers=hd).json()
    src = tmp_path / "src"
    src.mkdir()

    class PC:
        pass
    o = PC()
    o.agent, o.src, o.hd, o.user, o.dev, o.key = agent, src, hd, name, dev, dev["key"]
    o.cfg = {"code": f"{base_url}#{dev['key']}", "folders": [str(src)], "hours": 24}
    o.run = lambda: agent.backup(o.cfg)
    o.remote = lambda rel="": agent.remote_path(str(src / rel) if rel else str(src))
    db = SessionLocal()
    o.folder = db.get(PcBackupDevice, dev["id"]).folder
    db.close()
    o.stored = lambda rel: Path(store.locate(o.folder, o.remote(rel)))
    o.status = lambda: client.get("/api/pc-backup", headers=hd).json()["devices"][0]
    return o


def _send(key, path, data, size=None, mtime=10 ** 18, offset=0, sha=None):
    meta = {"path": path, "size": len(data) if size is None else size, "mtime_ns": mtime, "offset": offset,
            "sha256": sha or hashlib.sha256(data).hexdigest()}
    return client.post("/api/pc-backup/agent/upload", content=data, headers={
        "Authorization": f"Bearer {key}", "X-Axis-Meta": base64.b64encode(json.dumps(meta).encode()).decode()})


def test_backup_copies_everything_and_second_run_sends_nothing(pc):
    (pc.src / "文件" / "深").mkdir(parents=True)
    (pc.src / "文件" / "深" / "報告 #1.txt").write_bytes("內容".encode())
    (pc.src / "empty.bin").write_bytes(b"")
    (pc.src / ".hidden").write_bytes(b"h")
    r = pc.run()
    assert (r["status"], r["files"], r["uploaded"], r["failed"]) == ("ok", 3, 3, 0)
    for rel in ("文件/深/報告 #1.txt", "empty.bin", ".hidden"):
        a, b = pc.src / rel, pc.stored(rel)
        assert a.read_bytes() == b.read_bytes()
        assert abs(a.stat().st_mtime_ns - b.stat().st_mtime_ns) <= store.MTIME_TOLERANCE_NS
    assert pc.run()["uploaded"] == 0
    s = pc.status()
    assert (s["status"], s["files"]) == ("ok", 3) and s["last_ok"]


def test_changed_file_is_replaced_and_deleted_file_stays(pc):
    a, b = pc.src / "a.txt", pc.src / "b.txt"
    a.write_bytes(b"old")
    b.write_bytes(b"keep me")
    pc.run()
    a.write_bytes(b"new content")
    b.unlink()
    assert pc.run()["uploaded"] == 1
    assert pc.stored("a.txt").read_bytes() == b"new content"
    assert pc.stored("b.txt").read_bytes() == b"keep me"


def test_large_file_resumes_after_disconnect(pc, monkeypatch):
    monkeypatch.setattr(pc.agent, "CHUNK", 1000)
    data = os.urandom(4500)
    (pc.src / "big.bin").write_bytes(data)
    real, sent = pc.agent.Server.call, []

    def flaky(self, method, path, body=b"", headers=None):
        if path == "upload":
            if len(sent) == 2:
                raise pc.agent.Stop("斷線")
            sent.append(len(body))
        return real(self, method, path, body, headers)
    monkeypatch.setattr(pc.agent.Server, "call", flaky)
    with pytest.raises(pc.agent.Stop):
        pc.run()
    assert not pc.stored("big.bin").exists() and pc.status()["status"] == "error"
    monkeypatch.setattr(pc.agent.Server, "call", real)
    r = pc.run()
    assert r["sent"] == 2500 and r["status"] == "ok"
    assert pc.stored("big.bin").read_bytes() == data


def test_missing_folder_is_reported_not_silently_ok(pc):
    (pc.src / "a").write_bytes(b"1")
    pc.cfg["folders"].append(str(pc.src.parent / "unplugged"))
    assert pc.run()["status"] == "partial"
    s = pc.status()
    assert s["status"] == "partial" and "unplugged" in s["message"] and s["last_ok"] is None


def test_file_changed_while_reading_is_not_stored(pc):
    f = pc.src / "a.txt"
    f.write_bytes(b"12345")
    st = f.stat()
    with pytest.raises(pc.agent.FileProblem):
        pc.agent.upload(pc.agent.Server(pc.cfg["code"]), str(f), st.st_size, st.st_mtime_ns - 1, 0)
    assert not pc.stored("a.txt").exists()


def test_backup_is_separate_from_private_cloud(pc):
    put(pc.user, "cloud.txt")
    (pc.src / "pc.txt").write_bytes(b"x" * 500)
    pc.run()
    r = client.get("/api/nas/list", headers=pc.hd).json()
    assert [f["name"] for f in r["files"]] == ["cloud.txt"] and r["quota_used"] == 1
    assert client.get("/api/nas/list?path=../.pc-backup", headers=pc.hd).status_code >= 400


def test_browse_and_download(pc):
    (pc.src / "頁.html").write_bytes(b"<script>1</script>")
    pc.run()
    url = f"/api/pc-backup/devices/{pc.dev['id']}"
    top = client.get(f"{url}/files", headers=pc.hd).json()["files"]
    assert [f["name"] for f in top] == [pc.remote().split("/")[0]]   # 看不到 .parts
    files = client.get(f"{url}/files", params={"path": pc.remote()}, headers=pc.hd).json()["files"]
    assert [(f["name"], f["size"]) for f in files] == [("頁.html", 18)]
    link = client.post(f"{url}/ticket", json={"path": pc.remote("頁.html")}, headers=pc.hd).json()["url"]
    r = client.get(link)
    assert r.content == b"<script>1</script>" and r.headers["content-disposition"].startswith("attachment")
    token = link.split("t=")[1]
    assert client.get("/api/nas/list", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert client.get("/api/nas/stream", params={"t": token}).status_code == 401
    assert client.get("/api/pc-backup/download", params={"t": pc.hd["Authorization"][7:]}).status_code == 401


def test_key_only_works_for_upload_and_login_token_is_not_a_key(pc):
    key = {"Authorization": f"Bearer {pc.key}"}
    for path in ("/api/pc-backup", f"/api/pc-backup/devices/{pc.dev['id']}/files", "/api/nas/list", "/api/admin/users"):
        assert client.get(path, headers=key).status_code == 401
    assert client.get("/api/pc-backup/agent/me", headers=pc.hd).status_code == 401
    assert client.get("/api/pc-backup/agent/me").status_code == 401
    assert client.get("/api/pc-backup/agent/me", headers=key).json() == {"name": "書房桌機"}
    db = SessionLocal()
    assert pc.key not in str(vars(db.get(PcBackupDevice, pc.dev["id"])))
    db.close()


def test_members_and_other_admins_cannot_see_it(pc):
    _, member = new_user()
    _, other = new_user("Administrator")
    assert client.get("/api/pc-backup", headers=member).status_code == 403
    assert client.post("/api/pc-backup/devices", json={"name": "x"}, headers=member).status_code == 403
    assert client.get("/api/pc-backup", headers=other).json()["devices"] == []
    assert client.get(f"/api/pc-backup/devices/{pc.dev['id']}/files", headers=other).status_code == 404
    assert client.post(f"/api/pc-backup/devices/{pc.dev['id']}/disable", headers=other).status_code == 404


def test_disable_stops_uploads_but_keeps_files(pc):
    (pc.src / "a").write_bytes(b"1")
    pc.run()
    client.post(f"/api/pc-backup/devices/{pc.dev['id']}/disable", headers=pc.hd)
    with pytest.raises(pc.agent.Stop, match="停用"):
        pc.run()
    assert pc.stored("a").exists() and pc.status()["enabled"] is False


@pytest.mark.parametrize("change", [{"role": "Member"}, {"status": "Rejected"}])
def test_key_dies_when_owner_loses_access(pc, change):
    db = SessionLocal()
    db.query(User).filter(User.username == pc.user).update(change)
    db.commit()
    db.close()
    assert _send(pc.key, "C/a", b"1").status_code == 401


@pytest.mark.parametrize("path", ["", "a", "c/x", "C/../x", "C/../../x", "../x", "C//x", "C/./x", "/etc/passwd", ".parts/x", "C/a\\..\\..\\b", "C/a\0b", "CC/x"])
def test_bad_paths_are_refused(pc, path):
    assert _send(pc.key, path, b"1").status_code == 400
    r = client.post("/api/pc-backup/agent/check", json={"files": [{"path": path, "size": 1, "mtime_ns": 1}]},
                    headers={"Authorization": f"Bearer {pc.key}"})
    assert r.status_code == 200 and "error" in r.json()["need"][0]


def test_bad_chunks_do_not_touch_the_existing_backup(pc, monkeypatch):
    assert _send(pc.key, "C/a", b"good").json() == {"done": True}
    saved = Path(store.locate(pc.folder, "C/a"))
    assert _send(pc.key, "C/a", b"evil", mtime=5, sha="0" * 64).status_code == 422
    assert _send(pc.key, "C/a", b"12", size=1, mtime=5).status_code == 400
    assert _send(pc.key, "C/a", b"", size=4, mtime=5).status_code == 400
    r = _send(pc.key, "C/a", b"zz", size=4, mtime=5, offset=2)
    assert r.status_code == 409 and r.json()["detail"] == {"offset": 0}
    assert _send(pc.key, "C/a", b"zz", size=4, mtime=5).json() == {"done": False}
    monkeypatch.setattr(store, "RESERVE", 10 ** 18)
    assert _send(pc.key, "C/a", b"zz", size=4, mtime=5, offset=2).status_code == 507
    assert saved.read_bytes() == b"good"


def test_deleting_account_removes_its_backups(pc):
    (pc.src / "a").write_bytes(b"1")
    pc.run()
    _, boss = new_user("Administrator")
    assert client.delete(f"/api/admin/users/{pc.user}", headers=boss).status_code == 200
    assert not os.path.exists(os.path.join(store.ROOT, pc.folder))
    assert _send(pc.key, "C/a", b"1").status_code == 401


def test_agent_skips_links_own_settings_and_nested_folders(pc):
    (pc.src / "sub").mkdir()
    (pc.src / "sub" / "a").write_bytes(b"1")
    assert pc.agent.top_folders([str(pc.src / "sub"), str(pc.src), str(pc.src)]) == [str(pc.src)]
    pc.agent.HOME = pc.src / "home"
    pc.agent.save_config(pc.cfg)
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(pc.src), str(pc.src / "loop"))
    else:
        os.symlink(pc.src, pc.src / "loop")
    r = pc.run()
    assert (r["files"], r["failed"]) == (1, 0)


def test_connection_code_requires_encryption_outside_private_network():
    a = _load()
    for ok in ("https://axis.example.com#axb_x", "http://192.168.1.5:8000#axb_x", "http://100.100.1.2:8000#axb_x", "http://localhost:8000#axb_x"):
        assert a.parse_code(ok)[3] == "axb_x"
    for bad in ("http://axis.example.com#axb_x", "http://8.8.8.8#axb_x", "https://axis.example.com", "axb_x", "", "https://axis.example.com#other", "http://[bad#axb_x"):
        with pytest.raises(a.Stop):
            a.parse_code(bad)


@pytest.mark.skipif(os.name != "nt", reason="Windows 排程")
def test_windows_schedule_is_accepted(pc):
    from datetime import datetime
    import subprocess
    task = f"Axis PC Backup test {os.getpid()}"   # 開始時間在很久以後，不會真的執行
    try:
        pc.agent.set_schedule(6, task, datetime(2099, 1, 1))
        xml = subprocess.run(["schtasks", "/Query", "/TN", task, "/XML"], capture_output=True).stdout
        assert b"PT1H" in xml and b"--run" in xml and b"StartWhenAvailable" in xml
        assert (pc.agent.HOME / "axis_backup.pyw").read_bytes() == SCRIPT.read_bytes()
    finally:
        pc.agent.set_schedule(0, task)
    assert pc.agent._schtasks("/Query", "/TN", task) != 0


def test_offline_server_is_retried_every_hour_until_it_works(pc, monkeypatch):
    """選「每天」時伺服器剛好關機：下一個小時要再試，成功後才等到隔天。"""
    a = pc.agent
    (pc.src / "a.txt").write_text("1")
    monkeypatch.setattr(a.sys, "argv", ["axis_backup.pyw", "--run"])
    code = f"http://127.0.0.1:{_free_port()}#axb_x"
    a.save_config({"code": code, "folders": [str(pc.src)], "hours": 24})
    assert a.main() == 2 and a.is_due(24)
    a.save_config({**a.load_config(), "code": pc.cfg["code"]})
    assert a.main() == 0 and not a.is_due(24) and a.is_due(1)
    runs = (a.HOME / "backup.log").read_text(encoding="utf-8").count(" OK ")
    assert a.main() == 0
    assert (a.HOME / "backup.log").read_text(encoding="utf-8").count(" OK ") == runs
    for hours_ago, due in ((23, False), (23.9, True), (30, True), (-5, True)):     # 最後一個：電腦時間被往回調
        (a.HOME / "last_done").write_text(str(time.time() - hours_ago * 3600))
        assert a.is_due(24) is due


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
