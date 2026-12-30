"""快照：私有雲檔案在某個時間點的樣子，放在 NAS_ROOT/.snapshots/<時間>/<帳號>/…。

- 沒有變動的檔案（大小與修改時間相同）用硬連結接到「上一份快照」，不另外佔空間。
- 第一份會完整複製：不直接連到線上檔案，因為線上檔案若被原地改寫，快照會跟著變。
- 快照和原始檔在同一顆硬碟，防誤刪與改壞，不防硬碟壞掉；所以另外檢查 3-2-1。
"""
import os
import re
import shutil
import threading
import time
from datetime import datetime

from app import automation, backup, storage, utils, writeguard
from app.features import get_setting

NAME = re.compile(r"^\d{8}-\d{6}$")
MIN_FREE = 1024 ** 3
DEFAULTS = {"keep": 14}
_lock = threading.Lock()
progress = {"running": False, "files": 0}


class SnapshotError(backup.BackupError):
    pass


def folder() -> str:
    return os.path.join(utils.NAS_ROOT, ".snapshots")


def settings() -> dict:
    return {**DEFAULTS, **(get_setting("snapshots", {}) or {})}


def names() -> list:
    d = folder()
    return sorted((n for n in os.listdir(d) if NAME.match(n) and os.path.isdir(os.path.join(d, n))), reverse=True) if os.path.isdir(d) else []


def _same(a: os.stat_result, p: str) -> bool:
    try:
        b = os.lstat(p)
    except OSError:
        return False
    return b.st_size == a.st_size and b.st_mtime_ns == a.st_mtime_ns


def _files(base: str):
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        yield os.path.relpath(root, base), files


def create(_param=None) -> str:
    if not _lock.acquire(blocking=False):
        raise SnapshotError("已經有快照在進行")
    top, stamp = folder(), datetime.now().strftime("%Y%m%d-%H%M%S")
    work = os.path.join(top, f".partial-{stamp}")
    progress.update(running=True, files=0)
    try:
        os.makedirs(top, mode=0o700, exist_ok=True)
        for n in os.listdir(top):                      # 上次中斷留下的半成品
            if n.startswith(".partial-"):
                shutil.rmtree(os.path.join(top, n), ignore_errors=True)
        prev = next(iter(names()), None)
        users = [e.name for e in os.scandir(utils.NAS_ROOT) if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")]
        copied = linked = skipped = 0
        for u in users:
            base = os.path.join(utils.NAS_ROOT, u)
            for rel, files in _files(base):
                out = os.path.normpath(os.path.join(work, u, rel))
                os.makedirs(out, exist_ok=True)
                for f in files:
                    src, dst = os.path.join(base, rel, f), os.path.join(out, f)
                    try:
                        st = os.lstat(src)
                        if not os.path.isfile(src) or os.path.islink(src):
                            continue
                        old = os.path.normpath(os.path.join(top, prev, u, rel, f)) if prev else None
                        if old and _same(st, old):
                            try:
                                os.link(old, dst)
                                linked += st.st_size
                                progress["files"] += 1
                                continue
                            except OSError:             # 檔案系統不支援硬連結，或連結數滿了
                                pass
                        if shutil.disk_usage(top).free < st.st_size + MIN_FREE:
                            raise SnapshotError("硬碟空間不足，快照沒有完成")
                        shutil.copy2(src, dst)
                        copied += st.st_size
                        progress["files"] += 1
                    except FileNotFoundError:           # 剛好被刪掉或移走
                        skipped += 1
        os.makedirs(work, exist_ok=True)
        os.rename(work, os.path.join(top, stamp))
        prune(settings()["keep"])
        return f"快照完成：{progress['files']} 個檔案，新增 {copied / 1048576:.1f} MB" + (f"，{skipped} 個檔案在過程中消失" if skipped else "")
    finally:
        if os.path.isdir(work):
            shutil.rmtree(work, ignore_errors=True)
        progress["running"] = False
        _lock.release()


def prune(keep: int):
    if writeguard.locks():       # 勒索鎖啟動時保留所有快照
        return
    for n in names()[max(1, keep):]:
        remove(n)


def remove(name: str):
    if not NAME.match(name) or name not in names():
        raise SnapshotError("找不到這份快照")
    shutil.rmtree(os.path.join(folder(), name))


def _park(src: str):
    """把快照裡某個帳號的資料夾改成點開頭的名字：沒有帳號能再進去，快照輪替時一起刪。"""
    dst = os.path.join(os.path.dirname(src), f".deleted-{os.path.basename(src)}-{time.time_ns()}")
    os.rename(src, dst)


def forget_owner(name: str) -> None:
    """帳號刪除後，各份快照裡它的資料夾不能讓同名新帳號看到或還原。
    不直接刪：勒索鎖期間快照要全部保留；改名後等快照輪替時一起清掉。"""
    for n in names():
        p = os.path.join(folder(), n, name)
        if name and not name.startswith(".") and os.path.isdir(p):
            _park(p)


def rename_owner(old: str, new: str) -> None:
    """帳號改名時，快照裡的資料夾跟著改；新名字已經有資料夾（不該發生）就先移開舊的。"""
    for n in names():
        src, dst = os.path.join(folder(), n, old), os.path.join(folder(), n, new)
        if not old or old.startswith(".") or not os.path.isdir(src):
            continue
        if os.path.exists(dst):
            _park(dst)
        os.rename(src, dst)


def inside(name: str, owner: str, path: str) -> str:
    """快照裡某個帳號的路徑；不能跳到別的帳號或快照外面。"""
    if not NAME.match(name) or name not in names():
        raise SnapshotError("找不到這份快照")
    if not owner or owner.startswith("."):
        raise SnapshotError("帳號不正確")
    base = os.path.join(folder(), name, owner)
    if os.path.dirname(os.path.abspath(base)) != os.path.abspath(os.path.join(folder(), name)):
        raise SnapshotError("帳號不正確")
    p = os.path.abspath(os.path.join(base, (path or "").lstrip("/\\")))
    if not storage._within(base, p):
        raise SnapshotError("路徑不正確")
    if not os.path.exists(p):
        raise SnapshotError("這份快照裡沒有這個項目")
    return p


def listing(name: str, owner: str, path: str) -> list:
    p = inside(name, owner, path)
    if not os.path.isdir(p):
        raise SnapshotError("這不是資料夾")
    out = [{"name": e.name, "is_dir": e.is_dir(), "size": 0 if e.is_dir() else e.stat().st_size, "modified": datetime.fromtimestamp(e.stat().st_mtime).strftime("%Y-%m-%d %H:%M")} for e in os.scandir(p)]
    return sorted(out, key=lambda x: (not x["is_dir"], x["name"]))


def restore(user: dict, name: str, path: str, owner: str = "") -> str:
    """複製到自己雲端硬碟的新資料夾，不覆蓋現有檔案。"""
    src = inside(name, owner or user["username"], path)
    home = storage.resolve(user, "", need="edit")
    storage.check_quota(home, storage.tree_size(src))
    label = f"還原 {name[:4]}-{name[4:6]}-{name[6:8]} {name[9:11]}{name[11:13]}"
    dst = home.child(storage.free_name(home.abs, label))
    if os.path.isdir(src):
        shutil.copytree(src, dst.abs)
    else:
        os.makedirs(dst.abs)
        shutil.copy2(src, os.path.join(dst.abs, os.path.basename(src)))
    storage.record(user, dst, "restore", f"快照 {name}")
    return dst.rel


def three_two_one() -> list:
    """3-2-1：三份資料、兩個不同的儲存裝置、一份在別的地方。異地那份程式看不到，由管理員記錄日期。"""
    age, second = backup.age_hours(), backup.SECOND_DIR
    b = backup.settings()
    fresh = age is not None and age < 24 * 8
    dev = lambda p: os.stat(p).st_dev if p and os.path.isdir(p) else None
    live = dev(utils.NAS_ROOT)
    ready = bool(fresh and b["include_nas"])
    other = ready and any(d is not None and d != live for d in (dev(backup.BACKUP_DIR), dev(second)))
    at = get_setting("offsite_at")
    days = int((time.time() - at) / 86400) if at else None
    why = "一週內沒有成功的備份" if not fresh else "備份沒有包含私有雲檔案" if not b["include_nas"] else ""
    return [
        {"key": "copies", "label": "3 份資料", "ok": bool(ready and dev(second)), "note": why or ("" if dev(second) else "還沒設定第二份備份（.env 的 AXIS_BACKUP_DIR_2）") or "線上、備份、第二份備份"},
        {"key": "media", "label": "2 個不同的儲存裝置", "ok": bool(other), "note": why or ("備份在另一個檔案系統" if other else "備份和原始檔在同一個檔案系統，硬碟壞掉會一起不見")},
        {"key": "offsite", "label": "1 份在別的地方", "ok": days is not None and days <= 31, "note": "還沒有紀錄" if days is None else f"上次記錄：{days} 天前"},
    ]


automation.register_action("snapshot", "做一份快照", create)
