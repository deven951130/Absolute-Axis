"""共用資料夾：多人共用的空間，由管理員建立並指定誰能看、誰能改。

實作上是一個虛擬帳號「@編號」（真正的帳號名稱不能以 @ 開頭，不會撞名），
所以垃圾桶、版本、配額、活動紀錄、快照都和個人空間走同一套程式。space 是 "u:@編號"。
"""
from app.database import SessionLocal, SharedAccess, SharedFolder


def is_group(owner: str) -> bool:
    return owner.startswith("@")


def folder_id(owner: str):
    return int(owner[1:]) if is_group(owner) and owner[1:].isascii() and owner[1:].isdigit() else None


def access(username: str, owner: str):
    """回傳 "view"／"edit"，沒有權限是 None。管理員也要被加進名單才看得到內容。"""
    fid = folder_id(owner)
    db = SessionLocal()
    try:
        if fid is None or not db.get(SharedFolder, fid):
            return None
        row = db.query(SharedAccess).filter(SharedAccess.folder_id == fid, SharedAccess.username == username).first()
        return row.permission if row else None
    finally:
        db.close()


def mine(username: str) -> list:
    db = SessionLocal()
    try:
        rows = db.query(SharedFolder, SharedAccess).join(SharedAccess, SharedAccess.folder_id == SharedFolder.id).filter(SharedAccess.username == username).order_by(SharedFolder.name).all()
        return [{"id": f.id, "name": f.name, "owner": f"@{f.id}", "space": f"u:@{f.id}", "permission": a.permission} for f, a in rows]
    finally:
        db.close()


def quota(owner: str) -> int:
    db = SessionLocal()
    try:
        f = db.get(SharedFolder, folder_id(owner) or 0)
        return f.quota_bytes if f else 0
    finally:
        db.close()
