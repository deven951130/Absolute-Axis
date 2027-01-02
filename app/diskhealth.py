"""硬碟健康：每小時取樣（休眠的硬碟不讀，不把它叫醒），每顆每天留一筆，看得出趨勢；可手動做自我測試。

也負責 RAID 計畫：只算容量、產生指令文字給管理員自己執行，這裡永遠不會動硬碟。
"""
import json
import re
import time
from datetime import datetime, timedelta

from app import automation, monitor
from app.database import DiskSample, SessionLocal

KEEP_DAYS = 730
BAD = ("WARNING", "FAILING")
latest = {"at": None, "disks": [], "pools": []}
_DEV = re.compile(r"^/dev/[a-z0-9]{2,20}$")


def scan() -> dict:
    from app.routers import system   # 晚一點載入，避免互相引用
    devices = system._lsblk_devices() or []
    return {"devices": devices, "disks": system.scan_disks(devices, system._in_container(), system._has_fs_info(devices)), "pools": system.detect_pools(devices)}


def _key(devices: list, disk: dict) -> str:
    """認硬碟用序號（換插槽後 /dev/sdX 會變）；沒有序號才用裝置名稱。"""
    dev = next((d for d in devices if f"/dev/{d.get('name')}" == disk["device"]), {})
    return str(dev.get("serial") or dev.get("wwn") or f"{disk['name']} {disk['device']}")[:120]


def sample():
    got = scan()
    today = datetime.now().strftime("%Y-%m-%d")
    db = SessionLocal()
    try:
        for d in got["disks"]:
            d["key"] = _key(got["devices"], d)
            s = d["smart"]
            if not s:
                continue
            row = db.query(DiskSample).filter(DiskSample.disk == d["key"], DiskSample.day == today).first()
            if not row:
                row = DiskSample(disk=d["key"], day=today)
                db.add(row)
            row.name, row.status = d["name"], d["status"]
            row.reallocated, row.pending, row.hours, row.life_left = s["reallocated"], s["pending"], s["power_on_hours"], s["life_left"]
            if s["temp"] is not None:
                row.temp = max(row.temp or 0, s["temp"])      # 當天最高溫
        db.query(DiskSample).filter(DiskSample.day < (datetime.now() - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")).delete()
        db.commit()
    finally:
        db.close()
    latest.update(at=time.time(), disks=got["disks"], pools=got["pools"])


def history(disk: str, days: int = 365) -> list:
    db = SessionLocal()
    try:
        since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        return [{"day": r.day, "status": r.status, "temp": r.temp, "reallocated": r.reallocated, "pending": r.pending, "hours": r.hours, "life_left": r.life_left}
                for r in db.query(DiskSample).filter(DiskSample.disk == disk, DiskSample.day >= since).order_by(DiskSample.day).all()]
    finally:
        db.close()


def trend(disk: str) -> str:
    """跟 30 天前比，壞軌有沒有變多（比單一數字更早看出問題）。"""
    rows = [r for r in history(disk, 30) if r["reallocated"] is not None]
    if len(rows) < 2:
        return ""
    more = (rows[-1]["reallocated"] + (rows[-1]["pending"] or 0)) - (rows[0]["reallocated"] + (rows[0]["pending"] or 0))
    return f"30 天內多了 {more} 個異常磁區，請盡快備份並準備更換" if more > 0 else ""


def _bad_disks():
    if latest["at"] is None:
        return None, ""
    bad = [d["name"] for d in latest["disks"] if d["status"] in BAD]
    return len(bad), "、".join(bad)


def _bad_pools():
    if latest["at"] is None:
        return None, ""
    bad = [p["name"] for p in latest["pools"] if p["status"] not in ("ONLINE", "UNKNOWN")]
    return len(bad), "、".join(bad)


# ---------- 自我測試 ----------
class DiskError(Exception):
    pass


def _known(device: str) -> dict:
    """只接受目前真的存在的實體硬碟，不讓外面傳任意路徑給 smartctl。"""
    from app.routers import system
    if _DEV.match(device or ""):
        for d in system._lsblk_devices() or []:
            if d.get("type") == "disk" and f"/dev/{d.get('name')}" == device:
                if system._is_virtual(d):
                    raise DiskError("虛擬硬碟不能做自我測試")
                return d
    raise DiskError("找不到這顆硬碟")


def self_test(device: str, kind: str):
    from app.routers import system
    if kind not in ("short", "long"):
        raise DiskError("測試種類不正確")
    _known(device)
    out = system._run_cmd(["smartctl", "-t", kind, "--json", device])
    if out is None:
        raise DiskError("沒有 smartctl 指令")
    if out[0] & 7:      # 低 3 位元＝指令本身失敗
        raise DiskError("這顆硬碟不支援自我測試，或已有測試在進行")


def self_test_log(device: str) -> list:
    from app.routers import system
    _known(device)
    out = system._run_cmd(["smartctl", "-n", "standby", "-l", "selftest", "--json", device])
    try:
        j = json.loads(out[1]) if out else {}
    except ValueError:
        j = {}
    table = ((j.get("ata_smart_self_test_log") or {}).get("standard") or {}).get("table") or []
    rows = [{"kind": (t.get("type") or {}).get("string"), "result": (t.get("status") or {}).get("string"), "ok": (t.get("status") or {}).get("passed"), "hours": t.get("lifetime_hours")} for t in table]
    for t in (j.get("nvme_self_test_log") or {}).get("table") or []:
        code = (t.get("self_test_result") or {})
        rows.append({"kind": (t.get("self_test_code") or {}).get("string"), "result": code.get("string"), "ok": code.get("value") == 0, "hours": t.get("power_on_hours")})
    return rows[:10]


def test_all(_param=None) -> str:
    ok, bad = 0, []
    for d in scan()["disks"]:
        if d["status"] == "VIRTUAL":
            continue
        try:
            self_test(d["device"], "short")
            ok += 1
        except DiskError:
            bad.append(d["name"])
    if not ok:
        raise automation.AutomationError("沒有可以測試的實體硬碟")
    return f"{ok} 顆開始短測試（約 2 分鐘）" + (f"；{'、'.join(bad)} 不支援" if bad else "")


# ---------- RAID 計畫（只產生文字） ----------
LEVELS = {   # 等級 → (最少幾顆, 可壞幾顆, 可用容量(顆數, 最小那顆))
    "raid1": (2, lambda n: n - 1, lambda n, s: s),
    "raid5": (3, lambda n: 1, lambda n, s: (n - 1) * s),
    "raid6": (4, lambda n: 2, lambda n, s: (n - 2) * s),
    "raid10": (4, lambda n: 1, lambda n, s: n // 2 * s),
}


def free_disks(devices: list) -> list:
    """完全沒有分割區、檔案系統與掛載點的實體硬碟，才列為可用。"""
    out = []
    for d in devices:
        name = d.get("name") or ""
        if d.get("type") != "disk" or name.startswith(("zram", "ram", "loop", "sr")) or not int(d.get("size") or 0):
            continue
        used = bool(d.get("children") or d.get("fstype") or d.get("mountpoint") or [m for m in d.get("mountpoints") or [] if m])
        out.append({"device": f"/dev/{name}", "name": f"{d.get('vendor') or ''} {d.get('model') or ''}".strip() or name, "serial": d.get("serial"), "size": int(d["size"]), "free": not used})
    return out


def plan(level: str, tool: str, picked: list) -> dict:
    from app.routers import system
    if level not in LEVELS or tool not in ("mdadm", "zfs"):
        raise DiskError("等級或工具不正確")
    devices = system._lsblk_devices() or []
    if not system._has_fs_info(devices):     # 看不到檔案系統就分不出硬碟有沒有資料
        raise DiskError("讀不到檔案系統資訊，無法確認哪些硬碟是空的，先不產生計畫")
    by = {d["device"]: d for d in free_disks(devices)}
    disks = [by.get(p) for p in dict.fromkeys(picked)]
    if None in disks or not all(d["free"] for d in disks):
        raise DiskError("只能選沒有分割區也沒有資料的硬碟")
    need, lose, size = LEVELS[level]
    n = len(disks)
    if n < need or (level == "raid10" and n % 2):
        raise DiskError(f"{level.upper()} 至少要 {need} 顆" + ("，而且要偶數" if level == "raid10" else ""))
    smallest = min(d["size"] for d in disks)
    names = " ".join(d["device"] for d in disks)
    check = ["# 1. 先核對型號與序號；下面的指令會清掉這些硬碟的所有資料", "lsblk -o NAME,SIZE,MODEL,SERIAL,FSTYPE,MOUNTPOINT " + names]
    if tool == "zfs":
        layout = " ".join(f"mirror {disks[i]['device']} {disks[i + 1]['device']}" for i in range(0, n, 2)) if level == "raid10" else {"raid1": "mirror", "raid5": "raidz1", "raid6": "raidz2"}[level] + " " + names
        steps = ["# 2. 建立儲存池", f"sudo zpool create -o ashift=12 -O compression=lz4 -O atime=off axispool {layout}", "# 3. 確認狀態", "zpool status axispool"]
    else:
        steps = ["# 2. 建立陣列", f"sudo mdadm --create /dev/md0 --level={level[4:]} --raid-devices={n} {names}", "# 3. 建立檔案系統", "sudo mkfs.ext4 -L axisnas /dev/md0", "# 4. 記住設定，重開機後會自動組回來",
                 "sudo mdadm --detail --scan | sudo tee -a /etc/mdadm/mdadm.conf", "sudo update-initramfs -u", "# 5. 看重建進度", "cat /proc/mdstat"]
    return {"usable": size(n, smallest), "raw": sum(d["size"] for d in disks), "wasted": sum(d["size"] - smallest for d in disks), "can_lose": lose(n), "commands": "\n".join(check + steps),
            "disks": disks, "note": "RAID 不是備份：誤刪、勒索軟體、火災時會一起損失。"}


monitor.add_metric("disk_health", "健康異常的硬碟", "顆", _bad_disks, {"threshold": 1, "minutes": 0, "level": "critical", "enabled": True})
monitor.add_metric("pool_health", "異常的儲存池", "個", _bad_pools, {"threshold": 1, "minutes": 0, "level": "critical", "enabled": True})
automation.register_action("smart_short", "硬碟短測試（全部）", test_all)
