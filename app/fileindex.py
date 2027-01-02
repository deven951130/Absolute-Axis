"""檔名索引：在最上層搜尋時一次找遍自己的檔案與所有共用資料夾，不必每次掃硬碟。

經過網站或 WebDAV 的變更會標記「要更新」，下次搜尋前先補；直接改硬碟（SMB、NFS）的變更靠每 30 分鐘重掃。
"""
import os
import threading
import time

from app import utils
from app.database import FileIndex, SessionLocal

dirty = set()
state = {}       # owner → {"at", "files", "seconds"}
_locks = {}
_guard = threading.Lock()


def touch(owner: str):
    dirty.add(owner)


def rebuild(owner: str):
    with _guard:
        lock = _locks.setdefault(owner, threading.Lock())
    with lock:
        dirty.discard(owner)          # 先清標記：掃描途中的變更會再標一次
        start, base, rows = time.time(), os.path.join(utils.NAS_ROOT, owner), {}
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if not d.startswith(".") and not os.path.islink(os.path.join(root, d))]
            for name, is_dir in [(d, 1) for d in dirs] + [(f, 0) for f in files if not f.startswith(".")]:
                p = os.path.join(root, name)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                rows[os.path.relpath(p, base).replace(os.sep, "/")] = (is_dir, 0 if is_dir else st.st_size, int(st.st_mtime))
        db = SessionLocal()
        try:
            have = {r.path: r for r in db.query(FileIndex).filter(FileIndex.owner == owner).all()}
            for path, r in have.items():
                if path not in rows:
                    db.delete(r)
                elif (r.is_dir, r.size, r.mtime) != rows[path]:
                    r.is_dir, r.size, r.mtime = rows[path]
            db.bulk_insert_mappings(FileIndex, [{"owner": owner, "path": p, "name": p.rpartition("/")[2].lower(), "is_dir": v[0], "size": v[1], "mtime": v[2]} for p, v in rows.items() if p not in have])
            db.commit()
        finally:
            db.close()
        state[owner] = {"at": time.time(), "files": len(rows), "seconds": round(time.time() - start, 2)}


def owners() -> list:
    return [e.name for e in os.scandir(utils.NAS_ROOT) if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")] if os.path.isdir(utils.NAS_ROOT) else []


def rebuild_all(_param=None) -> str:
    for o in owners():
        rebuild(o)
    return f"索引完成：{sum(s['files'] for s in state.values())} 個項目"


def forget(owner: str):
    db = SessionLocal()
    try:
        db.query(FileIndex).filter(FileIndex.owner == owner).delete()
        db.commit()
    finally:
        db.close()
    state.pop(owner, None)
    dirty.discard(owner)


def search(where: list, words: list, limit: int) -> tuple:
    """where：這個人看得到的空間。回傳 (結果, 是否還有更多)。"""
    for o in where:
        if o in dirty or o not in state:
            rebuild(o)
    db = SessionLocal()
    try:
        q = db.query(FileIndex).filter(FileIndex.owner.in_(where))
        for w in words:
            q = q.filter(FileIndex.name.contains(w, autoescape=True))
        rows = q.order_by(FileIndex.is_dir.desc(), FileIndex.name).limit(limit + 1).all()
        return rows[:limit], len(rows) > limit
    finally:
        db.close()
