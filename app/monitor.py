"""監控告警：每分鐘取樣一次，超過門檻並持續一段時間才通知；恢復時再通知一次。讀不到的數值是 None，不判斷也不用估的。"""
import shutil
import time
from datetime import datetime, timedelta

import psutil

from app import backup
from app.config import NAS_ROOT, SYS_ROOT
from app.database import MetricSample, SessionLocal
from app.features import get_setting
from app.notify import notify

KEEP_DAYS = 14
# 指標 → (名稱, 單位, 比較方向)
METRICS = {
    "cpu": ("CPU 使用率", "%", ">="),
    "ram": ("記憶體使用率", "%", ">="),
    "disk_sys": ("系統磁碟使用率", "%", ">="),
    "disk_nas": ("NAS 磁碟使用率", "%", ">="),
    "temp": ("CPU 溫度", "°C", ">="),
    "containers": ("該執行卻停止的容器", "個", ">="),
    "backup_age": ("距離上次成功備份", "小時", ">="),
}
DEFAULT_RULES = [
    {"metric": "cpu", "threshold": 95, "minutes": 10, "level": "warn", "enabled": True},
    {"metric": "ram", "threshold": 92, "minutes": 10, "level": "warn", "enabled": True},
    {"metric": "disk_sys", "threshold": 90, "minutes": 5, "level": "critical", "enabled": True},
    {"metric": "disk_nas", "threshold": 90, "minutes": 5, "level": "critical", "enabled": True},
    {"metric": "temp", "threshold": 85, "minutes": 5, "level": "critical", "enabled": True},
    {"metric": "containers", "threshold": 1, "minutes": 3, "level": "warn", "enabled": True},
    # 還沒設定自動備份前就開，會一直提醒「沒有備份」；設定好之後由管理員打開
    {"metric": "backup_age", "threshold": 48, "minutes": 1, "level": "warn", "enabled": False},
]
latest = {"at": None, "values": {}, "detail": {}}
_state = {}      # metric → {"since": 超過門檻的開始時間, "active": 已經通知過}
LISTENERS = []   # fn(metric)：告警觸發時呼叫（自動化用）


EXTRA = {}       # 其他模組登記的指標：key → fn() 回傳 (數值或 None, 說明)


def add_metric(key: str, label: str, unit: str, read, rule: dict):
    METRICS[key] = (label, unit, ">=")
    EXTRA[key] = read
    if not any(r["metric"] == key for r in DEFAULT_RULES):
        DEFAULT_RULES.append({"metric": key, **rule})


def rules() -> list:
    """已存的設定蓋過預設；之後新增的指標會自動帶預設值出現。"""
    saved = {r["metric"]: r for r in get_setting("alert_rules", []) or [] if r.get("metric") in METRICS}
    out = [{**d, **saved.get(d["metric"], {})} for d in DEFAULT_RULES]
    return out


def _cpu_temp():
    try:
        temps = psutil.sensors_temperatures()
    except AttributeError:   # Windows 沒有這個函式
        return None
    for name in ("coretemp", "k10temp", "zenpower", "cpu_thermal"):
        if temps.get(name):
            return max(t.current for t in temps[name])
    return None


def stopped_containers():
    """設定成會自動重啟（always／unless-stopped）卻沒在跑的容器；連不上 Docker 回傳 None。"""
    from app.routers import docker as d
    if not d.client:
        return None
    try:
        out = []
        for c in d.client.containers.list(all=True):
            policy = ((c.attrs.get("HostConfig") or {}).get("RestartPolicy") or {}).get("Name")
            if policy in ("always", "unless-stopped") and c.status not in ("running", "restarting", "paused"):
                out.append(c.name)
        return out
    except Exception as e:
        print(f"[MONITOR] docker: {type(e).__name__}")
        return None


def read_values() -> tuple[dict, dict]:
    from app.routers.system import read_cpu_percent
    down = stopped_containers()
    age = backup.age_hours()
    values = {"cpu": read_cpu_percent(), "ram": psutil.virtual_memory().percent, "temp": _cpu_temp(),
              "containers": None if down is None else len(down), "backup_age": None if age is None else round(age, 1)}
    for key, path in (("disk_sys", SYS_ROOT), ("disk_nas", NAS_ROOT)):
        try:
            u = shutil.disk_usage(path)
            values[key] = round(u.used / u.total * 100, 1)
        except OSError:
            values[key] = None
    detail = {"containers": "、".join(down or [])}
    for key, fn in EXTRA.items():
        values[key], detail[key] = fn()
    return values, detail


def evaluate(values: dict, detail: dict, now: float) -> list:
    """回傳這次新觸發的指標。"""
    fired = []
    for r in rules():
        key, value = r["metric"], values.get(r["metric"])
        name, unit, _ = METRICS[key]
        st = _state.setdefault(key, {"since": None, "active": False})
        if not r["enabled"]:
            _state[key] = {"since": None, "active": False}
            continue
        if value is None:   # 這次讀不到：維持原狀，不誤報也不誤判恢復
            continue
        if value >= r["threshold"]:
            st["since"] = st["since"] or now
            if not st["active"] and now - st["since"] >= r["minutes"] * 60:
                st["active"] = True
                extra = f"（{detail[key]}）" if detail.get(key) else ""
                notify(r["level"], f"{name} {value:g}{unit}", f"已達到門檻 {r['threshold']:g}{unit} 並持續 {r['minutes']} 分鐘{extra}", "monitor")
                fired.append(key)
        else:
            if st["active"]:
                notify("info", f"{name} 已恢復", f"目前 {value:g}{unit}", "monitor")
            _state[key] = {"since": None, "active": False}
    return fired


def tick():
    values, detail = read_values()
    latest.update(at=time.time(), values=values, detail=detail)
    db = SessionLocal()
    try:
        db.add(MetricSample(**{k: values.get(k) for k in ("cpu", "ram", "disk_sys", "disk_nas", "temp")}))
        db.query(MetricSample).filter(MetricSample.timestamp < datetime.utcnow() - timedelta(days=KEEP_DAYS)).delete()
        db.commit()
    finally:
        db.close()
    for metric in evaluate(values, detail, time.time()):
        for fn in LISTENERS:
            fn(metric)


def active() -> list:
    return [k for k, s in _state.items() if s["active"]]


def history(hours: int, points: int = 120) -> list:
    """每段取平均，最多 points 個點。"""
    db = SessionLocal()
    try:
        since = datetime.utcnow() - timedelta(hours=hours)
        rows = db.query(MetricSample).filter(MetricSample.timestamp > since).order_by(MetricSample.id).all()
    finally:
        db.close()
    step = max(1, -(-len(rows) // points))
    out = []
    for i in range(0, len(rows), step):
        part = rows[i:i + step]
        item = {"t": part[-1].timestamp.isoformat() + "Z"}
        for k in ("cpu", "ram", "disk_sys", "disk_nas", "temp"):
            vals = [getattr(r, k) for r in part if getattr(r, k) is not None]
            item[k] = round(sum(vals) / len(vals), 1) if vals else None
        out.append(item)
    return out
