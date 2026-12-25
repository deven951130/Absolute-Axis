"""相簿與影音庫：讀自己私有雲裡的照片與影片，不搬動、不改動檔案。"""
import hashlib
import os
import re
import shutil
import subprocess
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field

from app import storage, utils
from app.database import Album, AlbumItem, MediaMeta, SessionLocal, WatchProgress
from app.features import require_feature

router = APIRouter(prefix="/api/media", tags=["media"])

EXIF_PER_REQUEST = 400      # 第一次打開時分批讀拍攝時間，不讓一次請求跑很久
MAX_ITEMS = 5000
PLAYABLE = {".mp4", ".m4v", ".mov", ".webm", ".ogv"}   # 瀏覽器通常能直接播；其他多半要下載


def _walk(user: dict, kind: str):
    """自己空間裡某一類的檔案：(相對路徑, stat)。不跟著符號連結走，也不看系統資料夾。"""
    base = storage.resolve(user).abs
    exts = storage.KINDS[kind]
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if not d.startswith(".") and not os.path.islink(os.path.join(root, d))]
        for f in files:
            p = os.path.join(root, f)
            if os.path.splitext(f)[1].lower() in exts and not f.startswith(".") and not os.path.islink(p):
                try:
                    yield os.path.relpath(p, base).replace(os.sep, "/"), p, os.stat(p)
                except OSError:
                    continue


def read_exif(p: str) -> dict:
    """拍攝時間（EXIF DateTimeOriginal，退而求其次用 DateTime）與尺寸；不支援的格式回傳空值。"""
    from PIL import Image
    try:
        with Image.open(p, formats=["JPEG", "PNG", "WEBP", "GIF"]) as im:
            ex = im.getexif()
            raw = str((ex.get_ifd(0x8769) or {}).get(0x9003) or ex.get(0x0132) or "")
            w, h = im.size
            if ex.get(0x0112) in (5, 6, 7, 8):   # 直拍：顯示時會轉 90 度
                w, h = h, w
    except Exception:   # Pillow 對壞檔會丟各種例外
        return {}
    try:
        taken = datetime.strptime(raw[:19], "%Y:%m:%d %H:%M:%S")
        taken = taken.isoformat() if taken.year >= 1970 else None
    except ValueError:
        taken = None
    return {"taken": taken, "width": w, "height": h}


@router.get("/photos")
def photos(album: int = 0, user: dict = Depends(require_feature("photos"))):
    me = user["username"]
    db = SessionLocal()
    try:
        only = {i.path for i in _album(db, me, album)[1]} if album else None
        meta = {m.path: m for m in db.query(MediaMeta).filter(MediaMeta.username == me).all()}
        out, budget, pending, seen = [], EXIF_PER_REQUEST, 0, set()
        for rel, p, st in _walk(user, "image"):
            seen.add(rel)
            if only is not None and rel not in only:
                continue
            stamp, m = f"{st.st_mtime_ns}-{st.st_size}", meta.get(rel)
            if not m or m.stamp != stamp:
                if budget > 0:
                    budget -= 1
                    if not m:
                        m = MediaMeta(username=me, path=rel)
                        db.add(m)
                    ex = read_exif(p)
                    m.stamp, m.taken, m.width, m.height = stamp, ex.get("taken"), ex.get("width"), ex.get("height")
                else:
                    pending += 1
                    m = None
            taken = m.taken if m else None
            out.append({"path": rel, "ext": os.path.splitext(rel)[1].lower(), "stamp": st.st_mtime_ns // 10 ** 9, "date": taken or datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                        "exif": bool(taken), "w": m.width if m else None, "h": m.height if m else None})
        if only is None:
            for path, m in meta.items():      # 檔案已經不在的快取
                if path not in seen:
                    db.delete(m)
        db.commit()
        out.sort(key=lambda x: (x["date"], x["path"]), reverse=True)
        return {"photos": out[:MAX_ITEMS], "total": len(out), "pending": pending}
    finally:
        db.close()


# ---------- 相簿 ----------
def _album(db, me: str, album_id: int):
    row = db.query(Album).filter(Album.id == album_id, Album.username == me).first()
    if not row:
        raise HTTPException(status_code=404, detail="找不到這本相簿")
    return row, db.query(AlbumItem).filter(AlbumItem.album_id == album_id).order_by(AlbumItem.id).all()


@router.get("/albums")
def albums(user: dict = Depends(require_feature("photos"))):
    me, base = user["username"], storage.resolve(user).abs
    db = SessionLocal()
    try:
        out = []
        for a in db.query(Album).filter(Album.username == me).order_by(Album.id.desc()).all():
            alive = [i.path for i in _album(db, me, a.id)[1] if os.path.isfile(os.path.join(base, *i.path.split("/")))]
            out.append({"id": a.id, "name": a.name, "count": len(alive), "cover": alive[0] if alive else None})
        return out
    finally:
        db.close()


class AlbumRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    paths: list[str] = Field(default=[], max_length=500)


class ItemsRequest(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=500)


def _add_items(db, user: dict, album_id: int, paths: list) -> int:
    have = {i.path for i in db.query(AlbumItem).filter(AlbumItem.album_id == album_id).all()}
    n = 0
    for p in paths:
        loc = storage.resolve(user, p)
        if storage.kind_of(loc.rel) == "image" and loc.rel not in have:
            have.add(loc.rel)
            db.add(AlbumItem(album_id=album_id, username=user["username"], path=loc.rel))
            n += 1
    return n


@router.post("/albums")
def create_album(req: AlbumRequest, user: dict = Depends(require_feature("photos"))):
    db = SessionLocal()
    try:
        row = Album(username=user["username"], name=req.name.strip())
        db.add(row)
        db.flush()
        n = _add_items(db, user, row.id, req.paths)
        db.commit()
        return {"id": row.id, "added": n}
    finally:
        db.close()


@router.post("/albums/{album_id}/add")
def add_to_album(album_id: int, req: ItemsRequest, user: dict = Depends(require_feature("photos"))):
    db = SessionLocal()
    try:
        _album(db, user["username"], album_id)
        n = _add_items(db, user, album_id, req.paths)
        db.commit()
        return {"added": n}
    finally:
        db.close()


@router.post("/albums/{album_id}/remove")
def remove_from_album(album_id: int, req: ItemsRequest, user: dict = Depends(require_feature("photos"))):
    db = SessionLocal()
    try:
        _album(db, user["username"], album_id)
        n = db.query(AlbumItem).filter(AlbumItem.album_id == album_id, AlbumItem.path.in_(req.paths)).delete()
        db.commit()
        return {"removed": n}
    finally:
        db.close()


@router.post("/albums/{album_id}/rename")
def rename_album(album_id: int, req: AlbumRequest, user: dict = Depends(require_feature("photos"))):
    db = SessionLocal()
    try:
        _album(db, user["username"], album_id)[0].name = req.name.strip()
        db.commit()
        return {"status": "ok"}
    finally:
        db.close()


@router.delete("/albums/{album_id}")
def delete_album(album_id: int, user: dict = Depends(require_feature("photos"))):
    """只刪相簿，照片還在原本的資料夾。"""
    db = SessionLocal()
    try:
        row, items = _album(db, user["username"], album_id)
        for i in items:
            db.delete(i)
        db.delete(row)
        db.commit()
        return {"status": "ok"}
    finally:
        db.close()


# ---------- 影音 ----------
@router.get("/videos")
def videos(user: dict = Depends(require_feature("videos"))):
    db = SessionLocal()
    try:
        prog = {w.path: w for w in db.query(WatchProgress).filter(WatchProgress.username == user["username"]).all()}
    finally:
        db.close()
    out = []
    for kind in ("video", "audio"):
        for rel, p, st in _walk(user, kind):
            w, ext = prog.get(rel), os.path.splitext(rel)[1].lower()
            out.append({"path": rel, "ext": ext, "kind": kind, "size": st.st_size, "mtime": int(st.st_mtime), "playable": kind == "audio" or ext in PLAYABLE,
                        "position": w.position if w else 0, "duration": w.duration if w else 0, "watched_at": w.updated_at.isoformat() + "Z" if w else None,
                        "subtitles": [s for s in (".vtt", ".srt") if os.path.isfile(os.path.splitext(p)[0] + s)]})
    out.sort(key=lambda x: -x["mtime"])
    return {"items": out[:MAX_ITEMS], "posters": bool(shutil.which("ffmpeg"))}


class ProgressRequest(BaseModel):
    path: str
    position: float = Field(ge=0, le=1e6)
    duration: float = Field(ge=0, le=1e6)


@router.post("/progress")
def save_progress(req: ProgressRequest, user: dict = Depends(require_feature("videos"))):
    loc = storage.resolve(user, req.path)
    db = SessionLocal()
    try:
        row = db.query(WatchProgress).filter(WatchProgress.username == user["username"], WatchProgress.path == loc.rel).first()
        if not row:
            row = WatchProgress(username=user["username"], path=loc.rel)
            db.add(row)
        row.position, row.duration, row.updated_at = req.position, req.duration, datetime.utcnow()
        db.commit()
    finally:
        db.close()
    return {"status": "ok"}


def srt_to_vtt(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "WEBVTT\n\n" + re.sub(r"(\d{1,2}:\d{2}:\d{2}),(\d{3})", r"\1.\2", text)


@router.get("/subtitle")
def subtitle(path: str, user: dict = Depends(require_feature("videos"))):
    """和影片同名的 .vtt／.srt；自動判斷 UTF-8 與 Big5。"""
    stem = os.path.splitext(storage.resolve(user, path).abs)[0]
    for ext in (".vtt", ".srt"):
        p = stem + ext
        if os.path.isfile(p) and not os.path.islink(p) and os.path.getsize(p) < 5 * 1024 * 1024:
            raw = open(p, "rb").read()
            for enc in ("utf-8-sig", "utf-16", "big5", "gb18030"):
                if enc == "utf-16" and raw[:2] not in (b"\xff\xfe", b"\xfe\xff"):
                    continue
                try:
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            else:
                text = raw.decode("utf-8", "replace")
            return PlainTextResponse(text if ext == ".vtt" else srt_to_vtt(text), media_type="text/vtt")
    raise HTTPException(status_code=404, detail="沒有字幕檔")


@router.get("/poster")
def poster(path: str, user: dict = Depends(require_feature("videos"))):
    """影片封面；伺服器有裝 ffmpeg 才有。"""
    p = storage.resolve(user, path).abs
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or storage.kind_of(p) != "video":
        raise HTTPException(status_code=404, detail="沒有封面")
    st = os.stat(p)
    key = hashlib.sha256(f"poster|{p}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()
    folder = os.path.join(utils.NAS_ROOT, ".thumbs", key[:2])
    out = os.path.join(folder, key + ".jpg")
    if not os.path.exists(out):
        os.makedirs(folder, mode=0o700, exist_ok=True)
        tmp = out + ".tmp.jpg"
        for at in ("5", "0"):      # 影片不到 5 秒就取第一格；file: 前綴讓檔名不會被當成其他協定
            try:
                subprocess.run([ffmpeg, "-nostdin", "-y", "-ss", at, "-protocol_whitelist", "file", "-i", "file:" + p, "-frames:v", "1", "-vf", "scale=480:-2", tmp], capture_output=True, timeout=20)
            except subprocess.TimeoutExpired:
                pass
            if os.path.exists(tmp) and os.path.getsize(tmp):
                os.replace(tmp, out)
                break
        else:
            raise HTTPException(status_code=404, detail="沒有封面")
    return FileResponse(out, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
