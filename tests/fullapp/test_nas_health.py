"""硬碟健康、儲存池計畫、快照、推播。"""
import json
import os
import time

import pytest
from axkit import client, new_user, put

from app import automation, diskhealth, monitor, push, snapshots, utils
from app.database import DiskSample, SessionLocal
from app.routers import system

NAME, ADMIN = new_user("Administrator", quota=50 * 1024 * 1024)
MEMBER_NAME, MEMBER = new_user()
TB = 10 ** 12


def disk(name, size=4 * TB, **kw):
    return {"name": name, "size": size, "type": "disk", "rota": True, "model": f"Model {name}", "vendor": "Test", "serial": f"SN-{name}", **kw}


@pytest.fixture()
def box(monkeypatch):
    """假主機：sda 使用中，sdb～sde 空的，sdf 較小；記錄所有執行過的指令。"""
    st = {"devices": [disk("sda", children=[{"name": "sda1", "type": "part", "fstype": "ext4", "size": 4 * TB}]), *[disk(f"sd{c}") for c in "bcde"], disk("sdf", 2 * TB), disk("vda", model="QEMU HARDDISK", vendor="QEMU")],
          "bad": {}, "cmds": []}

    def run(argv, timeout=0):
        st["cmds"].append(argv)
        if argv[0] != "smartctl":
            return None
        if "-t" in argv:
            return 0, "{}"
        if "selftest" in argv:
            return 0, json.dumps({"ata_smart_self_test_log": {"standard": {"table": [{"type": {"string": "Short offline"}, "status": {"string": "Completed without error", "passed": True}, "lifetime_hours": 100}]}}})
        r = st["bad"].get(argv[-1], 0)
        return 0, json.dumps({"smart_status": {"passed": True}, "temperature": {"current": 35 + r}, "power_on_time": {"hours": 8760},
                              "ata_smart_attributes": {"table": [{"id": 5, "raw": {"value": r}}, {"id": 197, "raw": {"value": 0}}]}})
    monkeypatch.setattr(system, "_lsblk_devices", lambda: st["devices"])
    monkeypatch.setattr(system, "_run_cmd", run)
    monkeypatch.setattr(system, "detect_pools", lambda d: [{"kind": "mdadm", "name": "md0", "level": "raid1", "status": st.get("pool", "ONLINE"), "devices": [], "note": None}])
    monkeypatch.setitem(diskhealth.latest, "at", None)
    return st


def test_admin_only():
    for m, url in (("get", "disks"), ("post", "disks/sample"), ("post", "disks/test"), ("get", "disks/test?device=/dev/sda"), ("get", "plan"), ("post", "plan"), ("get", "snapshots"), ("post", "snapshots"), ("post", "snapshots/settings"),
                   ("post", "snapshots/offsite"), ("delete", "snapshots/20260101-000000"), ("get", "snapshots/20260101-000000/files"), ("post", "snapshots/20260101-000000/restore"), ("get", "push"), ("post", "push"), ("post", "push/test")):
        assert getattr(client, m)(f"/api/nas-admin/{url}", headers=MEMBER).status_code == 403, url
        assert getattr(client, m)(f"/api/nas-admin/{url}").status_code == 401, url


# ---------- 硬碟 ----------
def test_disk_health_history_trend_alert(box, monkeypatch):
    d = {x["device"]: x for x in client.get("/api/nas-admin/disks", headers=ADMIN).json()["disks"]}
    assert d["/dev/sda"]["status"] == "OK" and d["/dev/sda"]["history"][0]["temp"] == 35 and d["/dev/vda"]["history"] == []
    assert diskhealth._bad_disks()[0] == 0
    db = SessionLocal()
    db.query(DiskSample).filter(DiskSample.disk == "SN-sda").update({"day": time.strftime("%Y-%m-%d", time.localtime(time.time() - 5 * 86400))})
    db.commit()
    db.close()
    box["bad"]["/dev/sda"], box["pool"] = 8, "DEGRADED"
    client.post("/api/nas-admin/disks/sample", headers=ADMIN)
    d = {x["device"]: x for x in client.get("/api/nas-admin/disks", headers=ADMIN).json()["disks"]}
    assert d["/dev/sda"]["status"] == "WARNING" and "多了 8 個" in d["/dev/sda"]["trend"]
    monkeypatch.setattr(monitor, "_state", {})
    sent = []
    monkeypatch.setattr(monitor, "notify", lambda lv, title, *a: sent.append((lv, title)))
    values = {"disk_health": diskhealth._bad_disks()[0], "pool_health": diskhealth._bad_pools()[0]}
    assert set(monitor.evaluate(values, {}, time.time())) == {"disk_health", "pool_health"} and all(s[0] == "critical" for s in sent)


def test_self_test_only_real_disks(box):
    assert client.post("/api/nas-admin/disks/test", json={"device": "/dev/sda"}, headers=ADMIN).status_code == 200
    assert client.get("/api/nas-admin/disks/test?device=/dev/sda", headers=ADMIN).json()[0]["ok"] is True
    n = len(box["cmds"])
    for bad in ("/dev/sdz", "/dev/vda", "/etc/passwd", "--all", "/dev/sda; reboot", "../dev/sda"):
        assert client.post("/api/nas-admin/disks/test", json={"device": bad}, headers=ADMIN).status_code == 400
    assert client.post("/api/nas-admin/disks/test", json={"device": "/dev/sda", "kind": "offline"}, headers=ADMIN).status_code == 400
    assert len(box["cmds"]) == n and "開始短測試" in automation.ACTIONS["smart_short"]["run"](None)


# ---------- 儲存池 ----------
@pytest.mark.parametrize("level,n,usable,lose", [("raid1", 2, 4, 1), ("raid5", 3, 8, 1), ("raid6", 4, 8, 2), ("raid10", 4, 8, 1)])
def test_plan_capacity(box, level, n, usable, lose):
    disks = [f"/dev/sd{c}" for c in "bcde"[:n]]
    for tool in ("mdadm", "zfs"):
        p = client.post("/api/nas-admin/plan", json={"level": level, "tool": tool, "disks": disks}, headers=ADMIN).json()
        assert p["usable"] == usable * TB and p["can_lose"] == lose and all(x in p["commands"] for x in disks)
    assert not any(c[0] in ("mdadm", "zpool", "mkfs.ext4") for c in box["cmds"])      # 只給文字，不執行


def test_plan_refuses_used_or_unknown(box):
    post = lambda disks, level="raid1": client.post("/api/nas-admin/plan", json={"level": level, "disks": disks}, headers=ADMIN)
    for disks in (["/dev/sda", "/dev/sdb"], ["/dev/sdb"], ["/dev/sdb", "/dev/sdb"], ["/dev/sdb", "/dev/x; rm -rf /"]):
        assert post(disks).status_code == 400
    assert post(["/dev/sdb", "/dev/sdf"]).json()["wasted"] == 2 * TB
    box["devices"] = [disk("sdb"), disk("sdc")]              # 完全讀不到檔案系統：不能當成空硬碟
    assert "無法確認" in post(["/dev/sdb", "/dev/sdc"]).json()["detail"]


# ---------- 快照 ----------
def snap():
    time.sleep(1.05)            # 名稱精確到秒
    snapshots.create()
    return snapshots.names()[0]


def test_snapshots_link_restore_isolate():
    client.post("/api/features/snapshots", json={"access": "member"}, headers=ADMIN)
    put(NAME, "文件/a.txt", b"one")
    put(NAME, "文件/b.txt", b"same")
    put(MEMBER_NAME, "私人.txt", b"secret")
    first = snap()
    live = os.path.join(utils.NAS_ROOT, NAME, "文件", "a.txt")
    with open(live, "r+b") as f:                              # 原地改寫線上檔案，快照不能跟著變
        f.write(b"TWO")
    os.utime(live, (time.time() + 5, time.time() + 5))
    second = snap()
    at = lambda s, f: os.path.join(utils.NAS_ROOT, ".snapshots", s, NAME, "文件", f)
    assert open(at(first, "a.txt"), "rb").read() == b"one" and open(at(second, "a.txt"), "rb").read() == b"TWO"
    assert os.path.samefile(at(first, "b.txt"), at(second, "b.txt")) and not os.path.samefile(at(first, "a.txt"), at(second, "a.txt"))
    assert not os.path.samefile(at(first, "b.txt"), os.path.join(utils.NAS_ROOT, NAME, "文件", "b.txt"))

    url = f"/api/nas-admin/snapshots/{first}"
    assert [i["name"] for i in client.get(url + "/files", headers=MEMBER).json()] == ["私人.txt"]
    for path in (f"../{NAME}", f"../../{second}/{NAME}", "/etc", "..\\.."):
        assert client.get(url + "/files", params={"path": path}, headers=MEMBER).status_code == 400
        assert client.post(url + "/restore", json={"path": path}, headers=MEMBER).status_code == 400
    r = client.post(url + "/restore", json={"path": "文件/a.txt"}, headers=ADMIN).json()
    assert open(os.path.join(utils.NAS_ROOT, NAME, r["folder"], "a.txt"), "rb").read() == b"one" and open(live, "rb").read() == b"TWO"
    assert client.post(url + "/restore", json={}, headers=ADMIN).json()["folder"] != r["folder"]

    assert client.post("/api/nas-admin/snapshots/settings", json={"keep": 1}, headers=ADMIN).status_code == 200
    third = snap()
    assert snapshots.names() == [third] and open(at(third, "b.txt"), "rb").read() == b"same"
    assert client.delete("/api/nas-admin/snapshots/..", headers=ADMIN).status_code in (404, 405, 400)
    assert client.delete(f"/api/nas-admin/snapshots/{third}", headers=ADMIN).status_code == 200 and snapshots.names() == []
    client.post("/api/features/snapshots", json={"access": "admin"}, headers=ADMIN)


def test_snapshot_stops_when_disk_full(monkeypatch):
    put(NAME, "x.bin", b"1" * 100)
    monkeypatch.setattr(snapshots, "MIN_FREE", 10 ** 18)
    with pytest.raises(snapshots.SnapshotError, match="空間不足"):
        snapshots.create()
    assert snapshots.names() == [] and not [n for n in os.listdir(snapshots.folder()) if n.startswith(".partial")] and not snapshots.progress["running"]


def test_321(monkeypatch):
    assert not any(r["ok"] for r in snapshots.three_two_one()[:2])
    client.post("/api/nas-admin/snapshots/offsite", headers=ADMIN)
    assert client.get("/api/nas-admin/snapshots", headers=ADMIN).json()["rule321"][2]["ok"]


# ---------- 推播 ----------
def test_push(monkeypatch, capsys):
    assert push.channels() == [] and client.post("/api/nas-admin/push/test", headers=ADMIN).status_code == 400
    calls = []

    class R:
        status_code = 204

    def post(url, **kw):
        calls.append((url, kw["json"]))
        if "discord" in url:
            raise push.requests.ConnectionError(f"failed {url}")
        return R
    monkeypatch.setattr(push, "NTFY_URL", "https://ntfy.test/secret-topic")
    monkeypatch.setattr(push, "DISCORD_URL", "https://discord.test/hook-secret")
    monkeypatch.setattr(push.requests, "post", post)
    assert push.send("warn", "a", "b") == {}                                    # 預設只送嚴重
    assert push.send("critical", "硬碟壞了", "sda") == {"ntfy": "ok", "discord": "連線失敗"}
    assert calls[0] == ("https://ntfy.test", {"topic": "secret-topic", "title": "硬碟壞了", "message": "sda", "priority": 5}) and calls[1][1]["allowed_mentions"] == {"parse": []}
    got = client.get("/api/nas-admin/push", headers=ADMIN).text
    assert "secret" not in got and "secret" not in capsys.readouterr().out
    client.post("/api/nas-admin/push", json={"level": "warn"}, headers=ADMIN)
    assert push.send("warn", "a", "b")
