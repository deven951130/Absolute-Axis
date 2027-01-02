"""自動化：觸發條件 → 白名單動作。不提供任意指令；要新增動作就在這裡或功能模組用 register_action() 登記。

觸發格式：{"type":"every","minutes":30}｜{"type":"daily","time":"03:00"}｜{"type":"weekly","day":0-6（週一＝0）,"time":"03:00"}｜{"type":"alert","metric":"disk_nas"}
"""
import json
import re
import threading
import time
from datetime import datetime, timedelta

from app import backup, monitor
from app.database import Automation, AutomationRun, SessionLocal
from app.notify import notify

KEEP_RUNS = 500
ACTIONS = {}   # key → {"label", "run"(param)->訊息, "param": 參數名稱或 None, "check"(param)}
_running = set()
_lock = threading.Lock()


class AutomationError(Exception):
    pass


def register_action(key, label, run, param=None, check=None):
    ACTIONS[key] = {"label": label, "run": run, "param": param, "check": check}


def check_trigger(t: dict) -> dict:
    kind = t.get("type")
    if kind == "every" and isinstance(t.get("minutes"), int) and 5 <= t["minutes"] <= 10080:
        return {"type": "every", "minutes": t["minutes"]}
    if kind in ("daily", "weekly") and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(t.get("time") or "")):
        if kind == "daily":
            return {"type": "daily", "time": t["time"]}
        if t.get("day") in range(7):
            return {"type": "weekly", "day": t["day"], "time": t["time"]}
    if kind == "alert" and t.get("metric") in monitor.METRICS:
        return {"type": "alert", "metric": t["metric"]}
    raise AutomationError("觸發條件不正確（間隔至少 5 分鐘）")


def next_run(t: dict, after: datetime):
    """下一次執行的本地時間；告警觸發沒有固定時間，回傳 None。"""
    if t["type"] == "alert":
        return None
    if t["type"] == "every":
        return after + timedelta(minutes=t["minutes"])
    hh, mm = map(int, t["time"].split(":"))
    at = after.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if t["type"] == "weekly":
        at += timedelta(days=(t["day"] - at.weekday()) % 7)
    if at <= after:
        at += timedelta(days=7 if t["type"] == "weekly" else 1)
    return at


def schedule(row: Automation):
    n = next_run(json.loads(row.trigger), datetime.now()) if row.enabled else None
    row.next_run = n.timestamp() if n else None


def execute(automation_id: int, why: str) -> dict:
    """執行一次並留紀錄；同一條規則還在跑時不重複執行。"""
    with _lock:
        if automation_id in _running:
            return {"ok": False, "message": "上一次還沒跑完"}
        _running.add(automation_id)
    db = SessionLocal()
    try:
        rule = db.get(Automation, automation_id)
        if not rule:
            return {"ok": False, "message": "規則已被刪除"}
        run = AutomationRun(automation_id=rule.id, trigger=why)
        db.add(run)
        db.commit()
        try:
            action = ACTIONS.get(rule.action)
            if not action:
                raise AutomationError("這個動作已不存在")
            ok, msg = True, str(action["run"](rule.param) or "完成")
        except Exception as e:
            known = isinstance(e, (AutomationError, backup.BackupError))
            ok, msg = False, str(e) if known else f"發生錯誤（{type(e).__name__}）"
            print(f"[AUTOMATION] #{automation_id} failed: {e!r}")
            notify("warn", f"自動化「{rule.name}」失敗", msg, "automation")
        run.ok, run.message, run.finished_at = int(ok), msg[:500], datetime.utcnow()
        db.commit()
        old = db.query(AutomationRun.id).order_by(AutomationRun.id.desc()).offset(KEEP_RUNS).limit(1).scalar()
        if old:
            db.query(AutomationRun).filter(AutomationRun.id <= old).delete()
            db.commit()
        return {"ok": ok, "message": msg}
    finally:
        db.close()
        _running.discard(automation_id)


def tick():
    """到時間的規則各自開執行緒跑。先排好下一次再執行：服務中斷錯過的，回來後只補跑一次。"""
    db = SessionLocal()
    try:
        due = db.query(Automation).filter(Automation.enabled == 1, Automation.next_run.isnot(None), Automation.next_run <= time.time()).all()
        ids = [r.id for r in due]
        for r in due:
            schedule(r)
        db.commit()
    finally:
        db.close()
    for i in ids:
        threading.Thread(target=execute, args=(i, "schedule"), daemon=True).start()


def on_alert(metric: str):
    db = SessionLocal()
    try:
        ids = [r.id for r in db.query(Automation).filter(Automation.enabled == 1).all()
               if json.loads(r.trigger) == {"type": "alert", "metric": metric}]
    finally:
        db.close()
    for i in ids:
        threading.Thread(target=execute, args=(i, "alert"), daemon=True).start()


# ---------- 內建動作 ----------
def _do_backup(_):
    return f"已備份：{backup.run_backup('automation')}"


def _do_restart(name):
    from app.routers import docker as d
    if not d.client:
        raise AutomationError("連不上 Docker")
    d.client.containers.get(name).restart()
    return f"已重新啟動 {name}"


def _check_container(name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name or ""):
        raise AutomationError("請填容器名稱")
    if name == "axis-server":
        raise AutomationError("不能重新啟動 Axis 自己：執行到一半會中斷")


def _do_notify(text):
    notify("info", text, "", "automation")
    return "已通知"


def _check_text(text):
    if not (text or "").strip() or len(text) > 200:
        raise AutomationError("請填通知內容（200 字以內）")


def _do_trash(_):
    from app import storage
    from app.database import TrashItem
    db = SessionLocal()
    try:
        owners = [o for (o,) in db.query(TrashItem.owner).distinct()]
    finally:
        db.close()
    return f"清掉 {sum(storage.purge_expired(o) for o in owners)} 個超過保留天數的項目"


register_action("backup", "做一份備份", _do_backup)
register_action("restart_container", "重新啟動容器", _do_restart, "容器名稱", _check_container)
register_action("purge_trash", "清理過期的「最近刪除」", _do_trash)
register_action("notify", "發一則通知", _do_notify, "通知內容", _check_text)
