"""WebDAV（/dav/）：把私有雲掛成網路磁碟。預設關閉，要管理員打開；用「連線密碼」登入，不收網站密碼。

所有動作都走 storage.resolve()，權限、配額、垃圾桶、版本和網站上一樣。
請求內容的 XML 一律不解析（PROPFIND 固定回傳同一組屬性），沒有 XML 攻擊面。
"""
import base64
import binascii
import mimetypes
import os
import uuid
from datetime import datetime, timezone
from email.utils import format_datetime
from urllib.parse import quote, unquote, urlsplit
from xml.sax.saxutils import escape

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from starlette.concurrency import run_in_threadpool

from app import shared, storage, utils, writeguard
from app.database import AppPassword, SessionLocal, User
from app.features import can_use, get_setting
from app.routers.shared_folders import digest

router = APIRouter(tags=["webdav"])
METHODS = ["OPTIONS", "GET", "HEAD", "PUT", "DELETE", "MKCOL", "MOVE", "COPY", "PROPFIND", "PROPPATCH", "LOCK", "UNLOCK"]
HOME = "我的檔案"
SAFE = {"OPTIONS", "GET", "HEAD", "PROPFIND"}


def login(request: Request) -> dict:
    head = request.headers.get("Authorization", "")
    if head[:6].lower() == "basic ":
        try:
            name, _, token = base64.b64decode(head[6:], validate=True).decode().partition(":")
        except (binascii.Error, UnicodeDecodeError):
            name = token = ""
        db = SessionLocal()
        try:
            p = db.query(AppPassword).filter(AppPassword.digest == digest(token), AppPassword.username == name).first() if token else None
            u = db.query(User).filter(User.username == name).first() if p else None
            if u and (u.status or "Approved") == "Approved":
                user = {"username": u.username, "role": u.role, "quota_bytes": u.quota_bytes, "read_only": bool(p.read_only)}
                if can_use(user, "webdav"):
                    now = datetime.utcnow()
                    if not p.used_at or (now - p.used_at).total_seconds() > 60:
                        p.used_at = now
                        db.commit()
                    return user
        finally:
            db.close()
    raise HTTPException(status_code=401, detail="需要連線密碼", headers={"WWW-Authenticate": 'Basic realm="Absolute Axis", charset="UTF-8"'})


def split(user: dict, path: str) -> tuple:
    """/dav 底下的路徑 → (空間, 相對路徑)；最上層回傳 (None, "")。"""
    parts = [p for p in path.split("/") if p]
    if not parts:
        return None, ""
    if any(p.startswith(".") for p in parts):       # 系統資料夾與 .. 都不給
        raise HTTPException(status_code=403)
    if parts[0] == HOME:
        return "", "/".join(parts[1:])
    for g in shared.mine(user["username"]):
        if g["name"] == parts[0]:
            return g["space"], "/".join(parts[1:])
    raise HTTPException(status_code=404)


def find(user, path, need="view", exists=True) -> storage.Loc:
    space, rel = split(user, path)
    if space is None or (need == "edit" and not rel):
        raise HTTPException(status_code=403, detail="最上層不能修改")
    return storage.resolve(user, rel, space, need, exists)


def _entry(href: str, name: str, st=None, is_dir=True) -> str:
    mtime = format_datetime(datetime.fromtimestamp(st.st_mtime if st else 0, timezone.utc), usegmt=True)
    kind = "<D:resourcetype><D:collection/></D:resourcetype>" if is_dir else (f"<D:resourcetype/><D:getcontentlength>{st.st_size}</D:getcontentlength><D:getcontenttype>{escape(mimetypes.guess_type(name)[0] or 'application/octet-stream')}</D:getcontenttype>"
                                                                              f'<D:getetag>"{st.st_mtime_ns:x}-{st.st_size:x}"</D:getetag>')
    lock = "<D:supportedlock><D:lockentry><D:lockscope><D:exclusive/></D:lockscope><D:locktype><D:write/></D:locktype></D:lockentry></D:supportedlock>"
    return f"<D:response><D:href>{escape(quote(href + ('/' if is_dir and not href.endswith('/') else '')))}</D:href><D:propstat><D:prop><D:displayname>{escape(name)}</D:displayname><D:getlastmodified>{mtime}</D:getlastmodified>{kind}{lock}</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"


def _multi(body: str) -> Response:
    return Response(f'<?xml version="1.0" encoding="utf-8"?><D:multistatus xmlns:D="DAV:">{body}</D:multistatus>', status_code=207, media_type="application/xml; charset=utf-8")


def propfind(user, path, depth) -> Response:
    space, rel = split(user, path)
    if depth not in ("0", "1"):       # 不允許一次列出整棵樹
        raise HTTPException(status_code=403, detail="Depth 只支援 0 或 1")
    if space is None:
        out = _entry("/dav", "Absolute Axis")
        if depth == "1":
            out += "".join(_entry(f"/dav/{n}", n) for n in [HOME, *[g["name"] for g in shared.mine(user["username"])]])
        return _multi(out)
    loc, href = storage.resolve(user, rel, space), "/dav/" + path.strip("/")
    is_dir = os.path.isdir(loc.abs)
    out = [_entry(href, path.strip("/").rpartition("/")[2], os.stat(loc.abs), is_dir)]
    if is_dir and depth == "1":
        for e in os.scandir(loc.abs):
            if not e.name.startswith(".") and not e.is_symlink():
                try:
                    out.append(_entry(f"{href}/{e.name}", e.name, e.stat(), e.is_dir()))
                except OSError:
                    continue
    return _multi("".join(out))


def _parent(loc: storage.Loc):
    if not os.path.isdir(os.path.dirname(loc.abs)):
        raise HTTPException(status_code=409, detail="上層資料夾不存在")
    storage.check_name(os.path.basename(loc.abs))


async def put(request, user, path) -> Response:
    loc = await run_in_threadpool(find, user, path, "edit", False)
    _parent(loc)
    if os.path.isdir(loc.abs):
        raise HTTPException(status_code=405)
    length = request.headers.get("Content-Length", "")
    size = int(length) if length.isdigit() else 0
    await run_in_threadpool(storage.check_quota, loc, size)
    room = storage.quota_of(loc.owner) - await run_in_threadpool(storage.tree_size, loc.base)
    folder = os.path.join(utils.NAS_ROOT, ".uploads")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    tmp, got = os.path.join(folder, f"dav-{uuid.uuid4().hex}.part"), 0
    try:
        with open(tmp, "wb") as f:
            async for chunk in request.stream():
                got += len(chunk)
                if got > room:
                    raise HTTPException(status_code=507, detail="空間不足")
                await run_in_threadpool(f.write, chunk)
        if length.isdigit() and got != size:
            raise HTTPException(status_code=400, detail="上傳不完整")
        existed = os.path.exists(loc.abs)
        done = await run_in_threadpool(storage.place, user, tmp, loc, "replace")
        await run_in_threadpool(storage.record, user, done, "replace" if existed else "upload", "WebDAV")
    finally:
        storage._remove_quiet(tmp)
    return Response(status_code=204 if existed else 201)


def transfer(request, user, path, how) -> Response:
    import shutil
    dest = urlsplit(request.headers.get("Destination", ""))
    if not dest.path.startswith("/dav/") or (dest.netloc and dest.netloc != request.headers.get("Host")):
        raise HTTPException(status_code=502, detail="目的地不正確")
    src = find(user, path, "edit" if how == "MOVE" else "view")
    dst = find(user, unquote(dest.path[5:]), "edit", False)
    _parent(dst)
    if not src.rel or src.abs == dst.abs or storage._within(src.abs, dst.abs):
        raise HTTPException(status_code=403)
    existed = os.path.exists(dst.abs)
    # 只改大小寫：同一個檔案，不能先丟進垃圾桶
    same = existed and os.path.samefile(src.abs, dst.abs)
    if existed and not same and request.headers.get("Overwrite", "T").upper() == "F":
        raise HTTPException(status_code=412)
    if how == "COPY" or src.owner != dst.owner:
        storage.check_quota(dst, storage.tree_size(src.abs))
    if existed and not same:
        storage.trash(user, dst)          # 被蓋掉的進最近刪除，拿得回來
    if how == "MOVE":
        shutil.move(src.abs, dst.abs)
        storage.move_records(src.root, src.rel, dst.root, dst.rel)
        storage.touch(src.owner)
        old, new = os.path.basename(src.abs), os.path.basename(dst.abs)
        if old != new:
            writeguard.note(user["username"], writeguard.odd_rename(old, new))
    elif os.path.isdir(src.abs):
        shutil.copytree(src.abs, dst.abs)
    else:
        shutil.copy2(src.abs, dst.abs)
    storage.record(user, dst, how.lower(), "WebDAV")
    return Response(status_code=204 if existed else 201)


def handle(request, user, path) -> Response:
    m = request.method
    if m in ("GET", "HEAD"):
        loc = find(user, path)
        if not os.path.isfile(loc.abs):
            raise HTTPException(status_code=405, detail="這是資料夾，請用 WebDAV 程式連線")
        # 一律當附件：使用者上傳的 HTML 不能在網站的網域裡執行
        return FileResponse(loc.abs, filename=os.path.basename(loc.abs), media_type="application/octet-stream", headers={"Content-Security-Policy": "sandbox"})
    if m == "PROPFIND":
        return propfind(user, path, request.headers.get("Depth", "1"))
    if m == "MKCOL":
        loc = find(user, path, "edit", False)
        _parent(loc)
        if os.path.exists(loc.abs):
            raise HTTPException(status_code=405)
        os.mkdir(loc.abs)
        storage.record(user, loc, "mkdir", "WebDAV")
        return Response(status_code=201)
    if m == "DELETE":
        storage.trash(user, find(user, path, "edit"))
        return Response(status_code=204)
    if m in ("MOVE", "COPY"):
        return transfer(request, user, path, m)
    if m == "PROPPATCH":                  # Windows 會設定檔案時間；接受但不改
        find(user, path, "edit")
        return _multi(f"<D:response><D:href>{escape(quote('/dav/' + path))}</D:href><D:propstat><D:prop/><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>")
    if m == "LOCK":                       # 只為了讓 Windows、macOS 願意寫入；不真的鎖住
        find(user, path, "edit", False)
        token = f"opaquelocktoken:{uuid.uuid4()}"
        return Response(f'<?xml version="1.0" encoding="utf-8"?><D:prop xmlns:D="DAV:"><D:lockdiscovery><D:activelock><D:locktype><D:write/></D:locktype><D:lockscope><D:exclusive/></D:lockscope><D:depth>0</D:depth><D:timeout>Second-600</D:timeout>'
                        f"<D:locktoken><D:href>{token}</D:href></D:locktoken></D:activelock></D:lockdiscovery></D:prop>", media_type="application/xml; charset=utf-8", headers={"Lock-Token": f"<{token}>"})
    return Response(status_code=204)      # UNLOCK


@router.api_route("/dav", methods=METHODS, include_in_schema=False)
@router.api_route("/dav/{path:path}", methods=METHODS, include_in_schema=False)
async def dav(request: Request, path: str = ""):
    if not get_setting("webdav_enabled", False):
        raise HTTPException(status_code=404)
    user = await run_in_threadpool(login, request)
    if request.method == "OPTIONS":
        return Response(headers={"DAV": "1, 2", "Allow": ", ".join(METHODS), "MS-Author-Via": "DAV"})
    if user["read_only"] and request.method not in SAFE:
        raise HTTPException(status_code=403, detail="這組連線密碼只能讀取")
    if request.method == "PUT":
        return await put(request, user, path)
    return await run_in_threadpool(handle, request, user, path)
