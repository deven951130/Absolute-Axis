"""備份中心、監控告警、Docker 管理、自動化。"""
import json
import os
import time
import zipfile
from datetime import datetime

import pytest
from axkit import client, new_user, put

from app import automation, backup, monitor
from app.database import Automation, BackupRun, Notice, SessionLocal
from app.routers import docker as docker_api

ADMIN = new_user("Administrator")[1]
MEMBER = new_user()[1]


def last_run():
    db = SessionLocal()
    r = db.query(BackupRun).order_by(BackupRun.id.desc()).first()
    db.close()
    return r


def notices(source):
    db = SessionLocal()
    r = [(n.level, n.title) for n in db.query(Notice).filter(Notice.source == source).order_by(Notice.id).all()]
    db.close()
    return r


@pytest.mark.parametrize("method,url", [
    ("get", "/api/backup"), ("post", "/api/backup/run"), ("post", "/api/backup/1/ticket"), ("post", "/api/backup/1/restore-test"), ("delete", "/api/backup/1"),
    ("get", "/api/monitor"), ("get", "/api/monitor/notices"), ("get", "/api/monitor/history"), ("post", "/api/monitor/notices/read"),
    ("get", "/api/automation"), ("post", "/api/automation/1/run"), ("delete", "/api/automation/1"),
    ("get", "/api/docker/images"), ("get", "/api/docker/stats"), ("get", "/api/docker/containers/x/logs"), ("get", "/api/docker/containers/x/inspect")])
def test_only_admin(method, url):
    assert getattr(client, method)(url, headers=MEMBER).status_code == 403
    assert getattr(client, method)(url).status_code == 401


# ---------- 備份 ----------
def test_backup_verify_restore_download_delete(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "SECOND_DIR", str(tmp_path))
    owner, _ = new_user()
    live = put(owner, "照片/一.txt", "內容一")
    put(owner, "../.thumbs/x.webp", "cache")
    name = backup.run_backup("t", include_nas=True)
    row = last_run()
    assert (row.status, row.verify_ok, row.second_ok) == ("ok", 1, 1) and (tmp_path / name).exists()
    with zipfile.ZipFile(backup.path_of(row)) as z:
        names = z.namelist()
        assert f"nas/{owner}/照片/一.txt" in names and "axis.db" in names
        assert not any(".thumbs" in n or ".env" in n or "github-config" in n for n in names)

    r = client.post(f"/api/backup/{row.id}/restore-test", headers=ADMIN).json()
    assert r["users"] >= 3 and open(os.path.join(backup.BACKUP_DIR, r["folder"], "nas", owner, "照片", "一.txt"), encoding="utf-8").read() == "內容一"
    assert open(live, encoding="utf-8").read() == "內容一"

    url = client.post(f"/api/backup/{row.id}/ticket", headers=ADMIN).json()["url"]
    assert client.get(url).content[:2] == b"PK"
    assert client.get(url.replace(f"/{row.id}/", "/999/")).status_code == 401
    t = url.split("t=")[1]
    assert client.get("/api/backup", headers={"Authorization": f"Bearer {t}"}).status_code == 401  # 下載票證不能當登入

    assert client.delete(f"/api/backup/{row.id}", headers=ADMIN).status_code == 200
    assert not (tmp_path / name).exists() and client.post(f"/api/backup/{row.id}/verify", headers=ADMIN).status_code == 404


def test_damaged_backup_is_reported():
    backup.run_backup("t", include_nas=False)
    row = last_run()
    p = backup.path_of(row)
    data = bytearray(open(p, "rb").read())
    data[len(data) // 2] ^= 0xFF
    os.chmod(p, 0o600)
    open(p, "wb").write(data)
    r = client.post(f"/api/backup/{row.id}/verify", headers=ADMIN).json()
    assert r["ok"] is False and ("損壞" in r["message"] or "不符" in r["message"])
    assert client.post(f"/api/backup/{row.id}/restore-test", headers=ADMIN).status_code == 400


def test_missing_second_disk_is_not_created_and_warns(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "SECOND_DIR", str(tmp_path / "unplugged"))
    backup.run_backup("t", include_nas=False)
    assert last_run().second_ok == 0 and not (tmp_path / "unplugged").exists()
    assert ("warn", "第二份備份沒有寫成功") in notices("backup")


def test_retention_only_removes_own_files(monkeypatch):
    os.makedirs(backup.BACKUP_DIR, exist_ok=True)
    other = os.path.join(backup.BACKUP_DIR, "axis-手動放的.zip")
    open(other, "w").close()
    client.post("/api/backup/settings", json={"include_nas": False, "keep": 2}, headers=ADMIN)
    for _ in range(3):
        backup.run_backup("t")
    db = SessionLocal()
    alive = [r for r in db.query(BackupRun).all() if backup.path_of(r)]
    db.close()
    assert len(alive) == 2 and os.path.exists(other)


def test_failure_is_recorded(monkeypatch):
    monkeypatch.setattr(backup, "MIN_FREE", 10 ** 18)
    with pytest.raises(backup.BackupError, match="空間不足"):
        backup.run_backup("t", include_nas=False)
    assert last_run().status == "failed" and not backup.progress["running"]
    assert not [n for n in os.listdir(backup.BACKUP_DIR) if n.endswith(".part") or n.startswith(".tmp-")]
    assert ("critical", "備份失敗") in notices("backup")


# ---------- 監控 ----------
def test_alert_needs_duration_fires_once_and_recovers():
    monitor._state.clear()
    rules = [{"metric": "disk_nas", "threshold": 80, "minutes": 5, "level": "critical", "enabled": True}]
    assert client.post("/api/monitor/rules", json=rules, headers=ADMIN).status_code == 200
    assert monitor.evaluate({"disk_nas": 85}, {}, 1000) == []
    assert monitor.evaluate({"disk_nas": None}, {}, 1200) == []           # 讀不到：不重置也不觸發
    assert monitor.evaluate({"disk_nas": 86}, {}, 1301) == ["disk_nas"]
    assert monitor.evaluate({"disk_nas": 87}, {}, 1400) == []
    monitor.evaluate({"disk_nas": 10}, {}, 1500)
    assert notices("monitor")[-2:] == [("critical", "NAS 磁碟使用率 86%"), ("info", "NAS 磁碟使用率 已恢復")]


def test_monitor_tick_and_notices():
    monitor.tick()
    d = client.get("/api/monitor", headers=ADMIN).json()
    assert {r["metric"] for r in d["rules"]} == set(monitor.METRICS)
    assert client.get("/api/monitor/history?hours=1", headers=ADMIN).json()[-1]["ram"] > 0
    client.post("/api/monitor/notices/read", headers=ADMIN)
    assert client.get("/api/monitor/notices", headers=ADMIN).json()["unread"] == 0
    assert client.post("/api/monitor/rules", json=[{**d["rules"][0], "metric": "x"}], headers=ADMIN).status_code == 400


# ---------- 自動化 ----------
@pytest.mark.parametrize("trigger,after,want", [
    ({"type": "daily", "time": "03:00"}, "2026-12-23 02:59", "2026-12-23 03:00"),
    ({"type": "daily", "time": "03:00"}, "2026-12-31 03:00", "2027-01-01 03:00"),
    ({"type": "weekly", "day": 6, "time": "04:30"}, "2026-12-23 10:00", "2026-12-27 04:30"),
    ({"type": "weekly", "day": 2, "time": "04:30"}, "2026-12-23 10:00", "2026-12-30 04:30"),
    ({"type": "every", "minutes": 30}, "2026-12-23 23:45", "2026-12-24 00:15")])
def test_next_run(trigger, after, want):
    assert automation.next_run(trigger, datetime.fromisoformat(after)) == datetime.fromisoformat(want)


def rule(**kw):
    return {"name": "測試", "trigger": {"type": "daily", "time": "03:00"}, "action": "notify", "param": "哈囉", "enabled": True, **kw}


@pytest.mark.parametrize("bad", [
    {"trigger": {"type": "every", "minutes": 1}}, {"trigger": {"type": "daily", "time": "25:00"}}, {"trigger": {"type": "shell"}},
    {"action": "shell"}, {"action": "restart_container", "param": "axis-server"}, {"action": "restart_container", "param": "a; rm -rf /"}, {"param": " "}])
def test_bad_rules_rejected(bad):
    assert client.post("/api/automation", json=rule(**bad), headers=ADMIN).status_code == 400


def test_automation_runs_on_schedule_alert_and_manual():
    rid = client.post("/api/automation", json=rule(name="整點"), headers=ADMIN).json()["id"]
    aid = client.post("/api/automation", json=rule(name="警示", trigger={"type": "alert", "metric": "temp"}), headers=ADMIN).json()["id"]
    assert client.post(f"/api/automation/{rid}/run", headers=ADMIN).json() == {"ok": True, "message": "已通知"}
    db = SessionLocal()
    db.query(Automation).filter(Automation.id == rid).update({"next_run": time.time() - 5})
    db.commit()
    db.close()
    automation.tick()
    automation.tick()             # 已經排到下一次，不會重複跑
    automation.on_alert("temp")
    automation.on_alert("cpu")
    for _ in range(50):
        rules = {r["id"]: r for r in client.get("/api/automation", headers=ADMIN).json()["rules"]}
        if len(rules[rid]["runs"]) == 2 and rules[aid]["runs"] and all(x["ok"] is not None for x in rules[rid]["runs"] + rules[aid]["runs"]):
            break
        time.sleep(0.1)
    assert [x["trigger"] for x in rules[rid]["runs"]] == ["schedule", "manual"] and [x["trigger"] for x in rules[aid]["runs"]] == ["alert"]
    assert rules[aid]["next_run"] is None and rules[rid]["next_run"]
    client.put(f"/api/automation/{rid}", json=rule(enabled=False), headers=ADMIN)
    assert not [r for r in client.get("/api/automation", headers=ADMIN).json()["rules"] if r["id"] == rid][0]["next_run"]


# ---------- Docker ----------
class FakeContainer:
    short_id, name, status = "abc", "web", "running"
    attrs = {"Image": "sha256:1", "Config": {"Image": "web:1", "Env": ["PASSWORD=hunter2", "TZ=Asia/Taipei"]}, "HostConfig": {"RestartPolicy": {"Name": "always"}},
             "State": {"Status": "running"}, "Mounts": []}

    def logs(self, **kw):
        return b"line\xff"

    def stats(self, stream):
        return {"cpu_stats": {"cpu_usage": {"total_usage": 300}, "system_cpu_usage": 2000, "online_cpus": 4}, "precpu_stats": {"cpu_usage": {"total_usage": 100}, "system_cpu_usage": 1000},
                "memory_stats": {"usage": 500, "limit": 1000, "stats": {"inactive_file": 100}}, "networks": {"eth0": {"rx_bytes": 7, "tx_bytes": 9}}}


class FakeDocker:
    def __init__(self):
        self.removed = []
        self.containers = self.images = self

    def get(self, cid):
        return FakeContainer()

    def list(self, **kw):
        return [FakeContainer()]

    def remove(self, i):
        self.removed.append(i)


def test_docker_details_hide_env_values(monkeypatch):
    fake = FakeDocker()
    monkeypatch.setattr(docker_api, "client", fake)
    r = client.get("/api/docker/containers/abc/inspect", headers=ADMIN)
    assert r.json()["env"] == ["PASSWORD", "TZ"] and "hunter2" not in r.text
    assert client.get("/api/docker/stats", headers=ADMIN).json() == [{"id": "abc", "cpu": 80.0, "mem": 400, "mem_limit": 1000, "rx": 7, "tx": 9}]
    assert client.get("/api/docker/containers/abc/logs", headers=ADMIN).json()["text"].startswith("line")
    assert client.delete("/api/docker/images/sha256:1", headers=ADMIN).status_code == 409 and not fake.removed
    assert client.delete("/api/docker/images/sha256:2", headers=ADMIN).status_code == 200 and fake.removed == ["sha256:2"]


def test_docker_offline_is_explained(monkeypatch):
    monkeypatch.setattr(docker_api, "client", None)
    assert client.get("/api/docker/images", headers=ADMIN).status_code == 503
    assert monitor.stopped_containers() is None


def test_purge_trash_action_covers_every_owner():
    from datetime import timedelta
    from app import storage
    from app.database import TrashItem
    names = []
    for _ in range(2):
        name, head = new_user()
        put(name, "舊.txt")
        assert client.post("/api/cloud/trash", json={"paths": ["舊.txt"], "space": ""}, headers=head).status_code == 200
        names.append(name)
    db = SessionLocal()
    db.query(TrashItem).filter(TrashItem.owner.in_(names)).update({"deleted_at": datetime.utcnow() - timedelta(days=40)})
    db.commit()
    db.close()
    run = automation.ACTIONS["purge_trash"]["run"]
    assert run(None).startswith("清掉 0 個")          # 預設不自動清
    client.post("/api/cloud/retention", json={"trash_days": 30, "versions_keep": 10}, headers=ADMIN)
    try:
        assert run(None).startswith("清掉 2 個") and not any(storage.trash_meta(n) for n in names)
    finally:
        client.post("/api/cloud/retention", json={"trash_days": 0, "versions_keep": 10}, headers=ADMIN)
