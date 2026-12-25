"""下載中心（永遠只限管理員）：伺服器幫忙把網址的檔案抓進自己的私有雲。

伺服器代抓網址＝可能被拿來探測內網（SSRF），所以：
- 只接受 http／https 與常用埠；解析出來的每個位址都必須是公開位址；
- 連線直接連到「檢查過的那個 IP」，不會檢查完又重新解析成別的位址；
- 每次轉址都重新檢查，https 不能轉成 http。
"""
import ipaddress
import os
import re
import socket
import threading
import time
from urllib.parse import unquote, urljoin, urlsplit

import certifi
import urllib3
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import storage, utils
from app.database import Download, SessionLocal, User
from app.features import require_feature
from app.timefmt import local_iso

router = APIRouter(prefix="/api/downloads", tags=["downloads"])

PORTS = {80, 443, 8080, 8443}
MAX_BYTES = 50 * 1024 ** 3
MAX_REDIRECTS = 5
WORKERS = 2
_slots = threading.Semaphore(WORKERS)
_cancel = set()
_BLOCKED = [ipaddress.ip_network(n) for n in ("64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32")]   # 會轉回 IPv4 的 IPv6，可能藏內網位址


class DownloadError(Exception):
    pass


def public_ip(addr: str) -> bool:
    ip = ipaddress.ip_address(addr.split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast and not any(ip.version == n.version and ip in n for n in _BLOCKED)


def check_url(url: str) -> tuple:
    """回傳 (協定, 主機, 埠, 檢查過的 IP, 路徑)。"""
    if any(ord(c) <= 32 for c in url):
        raise DownloadError("網址不正確")
    try:
        u = urlsplit(url)
        port = u.port or (443 if u.scheme == "https" else 80)
        host = (u.hostname or "").encode("idna").decode() if not re.fullmatch(r"[0-9a-fA-F:.]+", u.hostname or "") else u.hostname
    except (ValueError, UnicodeError):
        raise DownloadError("網址不正確")
    if u.scheme not in ("http", "https") or not host:
        raise DownloadError("只支援 http 與 https 網址")
    if u.username or u.password:
        raise DownloadError("網址不能包含帳號密碼")
    if port not in PORTS:
        raise DownloadError("不支援這個連接埠")
    try:
        addrs = {i[4][0] for i in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    except OSError:
        raise DownloadError("找不到這個網站")
    if not addrs or not all(public_ip(a) for a in addrs):
        raise DownloadError("不能下載內部網路的位址")
    ip = sorted(addrs, key=lambda a: ":" in a)[0]   # 有 IPv4 先用
    return u.scheme, host, port, ip, (u.path or "/") + (f"?{u.query}" if u.query else "")


def open_url(url: str):
    """跟著轉址走到最後，回傳還沒讀內容的回應。"""
    for _ in range(MAX_REDIRECTS + 1):
        scheme, host, port, ip, target = check_url(url)
        timeout = urllib3.Timeout(connect=10, read=60)
        if scheme == "https":
            pool = urllib3.HTTPSConnectionPool(ip, port, timeout=timeout, retries=False, cert_reqs="CERT_REQUIRED", ca_certs=certifi.where(), server_hostname=host, assert_hostname=host)
        else:
            pool = urllib3.HTTPConnectionPool(ip, port, timeout=timeout, retries=False)
        name = f"[{host}]" if ":" in host else host
        r = pool.request("GET", target, headers={"Host": name if port in (80, 443) else f"{name}:{port}", "User-Agent": "AbsoluteAxis-Downloader", "Accept-Encoding": "identity"},
                         preload_content=False, redirect=False)
        if r.status in (301, 302, 303, 307, 308) and r.headers.get("Location"):
            nxt = urljoin(url, r.headers["Location"])
            r.close()
            if scheme == "https" and not nxt.lower().startswith("https:"):
                raise DownloadError("網站把加密連線轉成不加密，已停止")
            url = nxt
            continue
        if r.status != 200:
            r.close()
            raise DownloadError(f"網站回應 {r.status}")
        return r, url
    raise DownloadError("轉址太多次")


def file_name(headers, url: str) -> str:
    cd = headers.get("Content-Disposition") or ""
    m = re.search(r"filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)", cd) or re.search(r'filename\s*=\s*"?([^";]+)', cd)
    name = unquote(m.group(1)) if m else unquote(urlsplit(url).path.rsplit("/", 1)[-1])
    name = re.sub(r'[/\\:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    stem, ext = os.path.splitext(name)
    return (stem.encode()[:200].decode("utf-8", "ignore") + ext[:20]) or "下載的檔案"


def _set(job_id: int, **values):
    db = SessionLocal()
    try:
        db.query(Download).filter(Download.id == job_id).update(values)
        db.commit()
    finally:
        db.close()


def _part(job_id: int) -> str:
    d = os.path.join(utils.NAS_ROOT, ".uploads")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return os.path.join(d, f"dl-{job_id}.part")


def work(job_id: int):
    with _slots:
        db = SessionLocal()
        try:
            job = db.get(Download, job_id)
            row = db.query(User).filter(User.username == job.username).first() if job else None
            if not row or job.status != "wait":
                return
            user, url, folder = {"username": row.username, "role": row.role}, job.url, job.folder
        finally:
            db.close()
        part = _part(job_id)
        try:
            _set(job_id, status="run")
            where = storage.resolve(user, folder, need="edit")
            r, final = open_url(url)
            try:
                name = storage.check_name(file_name(r.headers, final))
                length = r.headers.get("Content-Length") or ""
                size = int(length) if length.isdigit() else None
                quota = storage.quota_of(user["username"])
                room = min(MAX_BYTES, quota - storage.tree_size(where.base))
                storage.check_quota(where, size or 0)
                _set(job_id, name=name, size=size)
                got, told = 0, time.time()
                with open(part, "wb") as f:
                    for chunk in r.stream(1 << 18):
                        got += len(chunk)
                        if job_id in _cancel:
                            raise DownloadError("cancelled")
                        if got > room:
                            raise DownloadError("超過空間上限，已停止")
                        f.write(chunk)
                        if time.time() - told > 1:
                            told = time.time()
                            _set(job_id, received=got)
                if size is not None and got != size:
                    raise DownloadError("下載不完整，連線中斷")
            finally:
                r.close()
            where = storage.resolve(user, folder, need="edit")   # 下載很久之後資料夾可能已被移走
            loc = storage.place(user, part, where.child(name), "rename")
            storage.record(user, loc, "upload", "下載中心")
            _set(job_id, status="done", received=got, name=os.path.basename(loc.abs), message=None)
        except Exception as e:
            if job_id in _cancel:
                _set(job_id, status="cancelled", message=None)
            else:
                msg = str(e) if isinstance(e, DownloadError) else str(e.detail) if isinstance(e, HTTPException) else "連線失敗或中斷"
                print(f"[DOWNLOAD] #{job_id} {type(e).__name__}")   # 例外訊息可能含完整網址，不印
                _set(job_id, status="failed", message=msg[:200])
        finally:
            _cancel.discard(job_id)
            storage._remove_quiet(part)


def recover_interrupted():
    db = SessionLocal()
    try:
        for job in db.query(Download).filter(Download.status.in_(("wait", "run"))).all():
            job.status, job.message = "failed", "服務重新啟動，下載中斷"
            storage._remove_quiet(_part(job.id))
        db.commit()
    finally:
        db.close()


class DownloadRequest(BaseModel):
    url: str = Field(min_length=8, max_length=4000)
    folder: str = ""


@router.get("")
def list_downloads(user: dict = Depends(require_feature("downloads"))):
    db = SessionLocal()
    try:
        out = []
        for d in db.query(Download).filter(Download.username == user["username"]).order_by(Download.id.desc()).limit(100).all():
            u = urlsplit(d.url)
            # 不顯示問號後面的內容：常有簽章或 token
            out.append({"id": d.id, "source": f"{u.hostname}{u.path}"[:200], "folder": d.folder, "name": d.name, "size": d.size, "received": d.received,
                        "status": d.status, "message": d.message, "at": local_iso(d.created_at)})
        return out
    finally:
        db.close()


@router.post("")
def add(req: DownloadRequest, user: dict = Depends(require_feature("downloads"))):
    try:
        check_url(req.url.strip())
    except DownloadError as e:
        raise HTTPException(status_code=400, detail=str(e))
    loc = storage.resolve(user, req.folder, need="edit")
    if not os.path.isdir(loc.abs):
        raise HTTPException(status_code=400, detail="這不是資料夾")
    db = SessionLocal()
    try:
        if db.query(Download).filter(Download.status.in_(("wait", "run"))).count() >= 50:
            raise HTTPException(status_code=429, detail="排隊中的下載太多，請等一部分完成")
        job = Download(username=user["username"], url=req.url.strip(), folder=loc.rel)
        db.add(job)
        db.commit()
        job_id = job.id
    finally:
        db.close()
    utils.log_event(user["username"], f"DOWNLOAD: Started #{job_id} from {urlsplit(req.url).hostname}")
    threading.Thread(target=work, args=(job_id,), daemon=True).start()
    return {"id": job_id}


def _mine(db, job_id: int, user: dict) -> Download:
    job = db.query(Download).filter(Download.id == job_id, Download.username == user["username"]).first()
    if not job:
        raise HTTPException(status_code=404, detail="找不到這筆下載")
    return job


@router.post("/{job_id}/cancel")
def cancel(job_id: int, user: dict = Depends(require_feature("downloads"))):
    db = SessionLocal()
    try:
        job = _mine(db, job_id, user)
        if job.status == "run":
            _cancel.add(job_id)
        elif job.status == "wait":
            job.status = "cancelled"
            db.commit()
        return {"status": "ok"}
    finally:
        db.close()


@router.delete("/{job_id}")
def remove(job_id: int, user: dict = Depends(require_feature("downloads"))):
    """只清紀錄，已下載的檔案還在。"""
    db = SessionLocal()
    try:
        job = _mine(db, job_id, user)
        if job.status in ("wait", "run"):
            raise HTTPException(status_code=409, detail="請先取消下載")
        db.delete(job)
        db.commit()
        return {"status": "ok"}
    finally:
        db.close()
