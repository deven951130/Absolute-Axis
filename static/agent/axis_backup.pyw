"""Axis 電腦備份：把指定的資料夾自動備份到自己的 Absolute Axis（規格：docs/specs/pc-backup.md）。

單獨下載這個檔案：需要 Windows 與 Python 3.9 以上，不用另外安裝套件。
從 Onei Hub 安裝：內附 Python（打包方式：tools/hub/build.py）。發新版前先改 VERSION。
  點兩下開啟設定視窗；排程會用 `--run` 在背景執行。
只會讀取與上傳，不會修改或刪除電腦上的任何檔案。
"""
import base64
import hashlib
import http.client
import ipaddress
import json
import os
import platform
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

VERSION = "1.1.0"
HOME = Path(os.environ.get("AXIS_BACKUP_HOME") or Path.home() / ".axis-backup")
SITE = "https://absoluteaxis.dpdns.org"
TASK = "Axis PC Backup"
CHUNK = 8 * 1024 * 1024
BATCH = 500
RETRY_WAIT = (2, 10, 30)
SKIP_DIRS = {"$recycle.bin", "system volume information"}
SKIP_FILES = {"pagefile.sys", "hiberfil.sys", "swapfile.sys"}
ONLINE_ONLY = 0x400000 | 0x40000 | 0x1000   # 只在雲端的檔案：一讀取就會觸發下載
JUNCTION = 0xA0000003


class Stop(Exception):
    """無法繼續，整次備份停止。"""


class FileProblem(Exception):
    """只有這個檔案備份不了，其他檔案繼續。"""


class NeedCode(Stop):
    """帳號開了兩步驟驗證，要再輸入驗證碼。"""


# ----------------- 設定 -----------------
def load_config() -> dict:
    cfg = {"code": "", "folders": [], "hours": 24}
    try:
        cfg.update(json.loads((HOME / "config.json").read_text(encoding="utf-8")))
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        raise Stop(f"設定檔讀不到：{type(e).__name__}")
    return cfg


def save_config(cfg: dict) -> None:
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = HOME / "config.json.tmp"
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, HOME / "config.json")


def log(text: str) -> None:
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    p = HOME / "backup.log"
    if p.exists() and p.stat().st_size > 1_000_000:
        os.replace(p, HOME / "backup.old.log")
    with open(p, "a", encoding="utf-8", errors="replace") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")


def parse_code(code: str):
    """登入後存在設定檔裡的是 <網址>#<這台電腦的金鑰>；回傳 (是否 https, 主機, 埠, 金鑰)。"""
    url, _, key = code.strip().partition("#")
    try:
        u = urlsplit(url)
        host, port = u.hostname, u.port
    except ValueError:
        host = None
    if not host or u.scheme not in ("http", "https") or not key.startswith("axb_"):
        raise Stop("還沒有登入，或 Axis 網址不正確")
    if u.scheme == "http" and not _private(host):
        raise Stop("這個網址沒有加密（http），不能用來登入。請改用 https 開頭的網址")
    return u.scheme == "https", host, port, key


def _private(host: str) -> bool:
    if host == "localhost" or host.endswith((".local", ".ts.net")):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or (ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10"))  # 後者是 Tailscale


# ----------------- 連線 -----------------
class Server:
    def __init__(self, code: str):
        self.https, self.host, self.port, self.key = parse_code(code)
        self.conn = None

    def _open(self):
        if self.https:
            return http.client.HTTPSConnection(self.host, self.port, timeout=120, context=ssl.create_default_context())
        return http.client.HTTPConnection(self.host, self.port, timeout=120)

    def call(self, method: str, path: str, body=b"", headers=None):
        """回傳 (狀態碼, JSON)。斷線與伺服器暫時錯誤會重試；登入失效或空間不足直接停止。"""
        # 一定要有自訂 User-Agent：Cloudflare 會擋 Python 預設的
        headers = {"Authorization": f"Bearer {self.key}", "User-Agent": f"AxisBackup/{VERSION}", **(headers or {})}
        why = ""
        for wait in (*RETRY_WAIT, None):
            try:
                if self.conn is None:
                    self.conn = self._open()
                self.conn.request(method, f"/api/pc-backup/agent/{path}", body, headers)
                r = self.conn.getresponse()
                raw = r.read()
                try:
                    data = json.loads(raw)
                except ValueError:
                    data = None
                if r.status < 500 and r.status != 429 and isinstance(data, dict):
                    if r.status == 401:
                        if data.get("detail") == "OTP_REQUIRED":
                            raise NeedCode("請輸入兩步驟驗證碼")
                        if data.get("detail") == "OTP_INVALID":
                            raise NeedCode("驗證碼不正確，請再試一次")
                        raise Stop("帳號或密碼不正確" if path == "login" else "登入已失效，請打開備份程式重新登入")
                    return r.status, data
                if r.status == 429 and path == "login":
                    raise Stop((data or {}).get("detail") or "登入失敗次數過多，請稍後再試")
                if r.status == 507:
                    raise Stop((data or {}).get("detail") or "伺服器硬碟空間不足")
                why = f"伺服器回應 {r.status}"
            except (OSError, http.client.HTTPException) as e:
                why = f"{type(e).__name__}"
                self.close()
            if wait is not None:
                time.sleep(wait)
        raise Stop(f"連不上 Axis（{why}）")

    def post(self, path: str, data: dict) -> dict:
        status, r = self.call("POST", path, json.dumps(data).encode(), {"Content-Type": "application/json"})
        if status != 200:
            raise Stop(f"伺服器不接受這個要求（{status}）")
        return r

    def close(self):
        if self.conn:
            self.conn.close()
        self.conn = None


def machine_id() -> str:
    """這台電腦的隨機代碼：兩台電腦同名時，伺服器靠它分辨。"""
    p = HOME / "machine"
    try:
        value = p.read_text().strip()
        if len(value) == 32:
            return value
    except OSError:
        pass
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    value = os.urandom(16).hex()
    p.write_text(value)
    return value


def login(site: str, username: str, password: str, otp: str = "") -> str:
    """用帳號密碼換這台電腦專用的金鑰，回傳要存進設定檔的 <網址>#<金鑰>。密碼用完就丟，不存檔。"""
    site = site.strip().rstrip("/")
    if "://" not in site:
        site = f"https://{site}"
    server = Server(f"{site}#axb_")     # 還沒有金鑰；借用同一套網址檢查，沒加密的網址在這裡就會被擋下
    try:
        body = {"username": username.strip(), "password": password, "computer": (platform.node() or "Windows 電腦")[:40],
                "machine": machine_id(), "otp": otp.strip()}
        status, r = server.call("POST", "login", json.dumps(body).encode(), {"Content-Type": "application/json"})
    finally:
        server.close()
    if status == 404:
        raise Stop("這個 Axis 還不支援登入備份，請先更新網站")
    if status != 200:
        raise Stop(r["detail"] if isinstance(r.get("detail"), str) else f"無法登入（{status}）")
    return f"{site}#{r['key']}"


# ----------------- 掃描 -----------------
def _long(p: str) -> str:
    """Windows 超過 260 字的路徑要加 \\\\?\\ 才打得開。"""
    return "\\\\?\\" + p if os.name == "nt" and not p.startswith("\\\\") else p


def remote_path(p: str) -> str:
    """C:\\Users\\me\\a.txt → C/Users/me/a.txt"""
    drive, rest = os.path.splitdrive(p)
    rest = rest.replace(os.sep, "/").strip("/")
    return f"{drive.rstrip(':').upper() or 'root'}/{rest}".rstrip("/")


def _norm(p: str) -> str:
    return os.path.normcase(os.path.abspath(p))


def inside(child: str, parent: str) -> bool:
    c, p = _norm(child), _norm(parent)
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


def top_folders(folders) -> list:
    """去掉重複、以及已經包含在別的資料夾裡的項目。"""
    out = []
    for f in sorted({_norm(f): os.path.abspath(f) for f in folders}.values(), key=lambda f: len(_norm(f))):
        if not any(inside(f, o) for o in out):
            out.append(f)
    return out


def scan(folder: str, result: dict):
    """逐一產生 (實際路徑, 大小, 修改時間)。讀不到的資料夾記成失敗，不會讓整次備份停掉。"""
    stack = [folder]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(_long(d)) as it:
                entries = list(it)
        except OSError as e:
            fail(result, d, type(e).__name__)
            continue
        for e in entries:
            p = os.path.join(d, e.name)
            try:
                st = e.stat(follow_symlinks=False)
            except OSError as ex:
                fail(result, p, type(ex).__name__)
                continue
            if stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) == JUNCTION:
                continue    # 捷徑型資料夾會指到別處，甚至繞回自己
            if stat.S_ISDIR(st.st_mode):
                if e.name.lower() not in SKIP_DIRS and not inside(p, str(HOME)):
                    stack.append(p)
            elif stat.S_ISREG(st.st_mode) and e.name.lower() not in SKIP_FILES:
                if getattr(st, "st_file_attributes", 0) & ONLINE_ONLY:
                    result["online_only"] += 1
                    continue
                try:
                    p.encode("utf-8")
                except UnicodeEncodeError:
                    fail(result, p, "檔名有無法辨識的字元")
                    continue
                yield p, st.st_size, st.st_mtime_ns


def fail(result: dict, path: str, why: str) -> None:
    result["failed"] += 1
    shown = path.encode("utf-8", "replace").decode()
    if len(result["problems"]) < 5:
        result["problems"].append(f"{shown}（{why}）")
    log(f"FAILED {shown}: {why}")


# ----------------- 備份 -----------------
def upload(server: Server, path: str, size: int, mtime_ns: int, offset: int, on_bytes=lambda n: None) -> None:
    try:
        f = open(_long(path), "rb")
    except OSError as e:
        raise FileProblem("檔案使用中或沒有權限" if isinstance(e, PermissionError) else type(e).__name__)
    with f:
        conflicts = 0
        while True:
            try:
                f.seek(offset)
                data = f.read(min(CHUNK, size - offset))
                st = os.fstat(f.fileno())
            except OSError as e:
                raise FileProblem(type(e).__name__)
            # 讀的途中被改過：不送出，避免存到前後不一致的內容
            if st.st_size != size or st.st_mtime_ns != mtime_ns or len(data) != min(CHUNK, size - offset):
                raise FileProblem("備份途中檔案有變動，下次再備份")
            meta = {"path": remote_path(path), "size": size, "mtime_ns": mtime_ns, "offset": offset, "sha256": hashlib.sha256(data).hexdigest()}
            status, r = server.call("POST", "upload", data, {
                "Content-Type": "application/octet-stream", "X-Axis-Meta": base64.b64encode(json.dumps(meta).encode()).decode()})
            detail = r.get("detail")
            if status == 200:
                on_bytes(len(data))
                offset += len(data)
                if r["done"]:
                    return
            elif status in (409, 422) and conflicts < 5:    # 位置不對（例如回應遺失後重送）或傳送中損壞：照伺服器的位置再送
                conflicts += 1
                if status == 409:
                    offset = detail["offset"]
                    if offset >= size:
                        raise FileProblem("續傳位置不正確，下次再備份")
            else:
                raise FileProblem(detail if isinstance(detail, str) else f"伺服器回應 {status}")


def summary(result: dict) -> str:
    text = f"檢查 {result['files']} 個檔案，上傳 {result['uploaded']} 個"
    if result["online_only"]:
        text += f"；略過 {result['online_only']} 個只在 OneDrive 線上的檔案"
    if result["failed"]:
        text += f"；{result['failed']} 個沒備份到：" + "、".join(result["problems"])
    return text[:1900]


def backup(cfg: dict, progress=lambda text: None) -> dict:
    """跑一次完整備份。回傳結果；無法繼續時丟 Stop（會先盡量回報給伺服器）。"""
    folders = top_folders(cfg["folders"])
    if not folders:
        raise Stop("還沒有選擇要備份的資料夾")
    server = Server(cfg["code"])
    result = {"files": 0, "bytes": 0, "uploaded": 0, "sent": 0, "failed": 0, "online_only": 0, "problems": []}

    def sent(n):
        result["sent"] += n
        show()

    def show():
        progress(f"已檢查 {result['files']} 個檔案，上傳 {result['uploaded']} 個（{result['sent'] / 2**20:.0f} MB）")

    def flush(batch):
        need = server.post("check", {"files": [{"path": remote_path(p), "size": s, "mtime_ns": m} for p, s, m in batch]})["need"]
        errors = {n["i"]: n for n in need}
        for i, item in enumerate(batch):
            n = errors.get(i)
            try:
                if n and "error" in n:
                    raise FileProblem(n["error"])
                if n:
                    upload(server, *item, n["offset"], sent)
                    result["uploaded"] += 1
                result["files"] += 1
                result["bytes"] += item[1]
            except FileProblem as e:
                fail(result, item[0], str(e))
        show()

    try:
        server.post("report", {"status": "running"})
        batch = []
        for folder in folders:
            if not os.path.isdir(folder):       # 外接硬碟沒接上之類：要讓人看得到，不能當成功
                fail(result, folder, "找不到資料夾")
                continue
            for item in scan(folder, result):
                batch.append(item)
                if len(batch) == BATCH:
                    flush(batch)
                    batch = []
        if batch:
            flush(batch)
        result["status"] = "partial" if result["failed"] else "ok"
        result["message"] = summary(result)
        server.post("report", {"status": result["status"], "message": result["message"], "files": result["files"], "bytes": result["bytes"]})
        log(f"{result['status'].upper()} {result['message']}")
        return result
    except Stop as e:
        log(f"STOPPED {e}")
        try:
            server.close()
            server.call("POST", "report", json.dumps({"status": "error", "message": f"{e}。{summary(result)}"[:1900]}).encode(),
                        {"Content-Type": "application/json"})
        except Stop:
            pass    # 連不上就無法回報；網頁會在 10 分鐘後顯示中斷
        raise
    finally:
        server.close()


class Lock:
    """同一時間只跑一份（排程與手動可能撞在一起）。程式結束時系統會自動解鎖。"""
    def __enter__(self):
        HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.f = open(HOME / "lock", "a+b")
        try:
            self.f.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.f.close()
            raise Stop("已經有一份備份在進行中")
        return self

    def __exit__(self, *_):
        self.f.close()


# ----------------- Windows 排程 -----------------
TICK = 1    # 排程設定的版本；和設定檔裡的不同時，更新後要重新註冊排程


def is_due(hours: int) -> bool:
    """排程固定每小時叫醒一次，這裡決定要不要備份。上次沒有完成（例如伺服器關機）就每小時再試，直到成功。"""
    try:
        passed = time.time() - float((HOME / "last_done").read_text())
    except (OSError, ValueError):
        return True
    return hours <= 1 or not 0 <= passed < hours * 3600 - 600    # 提早 10 分鐘內都算到期，才不會每天往後延一小時


def run_backup(cfg: dict, progress=lambda text: None) -> dict:
    """備份，跑完就記下開始時間給 is_due 用；中途停止不算。"""
    started = time.time()
    with Lock():
        result = backup(cfg, progress)
        (HOME / "last_done").write_text(str(started))
    return result


def task_xml(python: str, script: str, start: datetime) -> str:
    """用 XML 而不是 schtasks 參數：預設值在用電池時不執行、錯過不補跑，而且 72 小時會強制結束。"""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Axis 電腦備份</Description></RegistrationInfo>
  <Triggers><TimeTrigger><Repetition><Interval>PT1H</Interval></Repetition><StartBoundary>{start:%Y-%m-%dT%H:%M:%S}</StartBoundary></TimeTrigger></Triggers>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
  </Settings>
  <Actions><Exec><Command>{escape(python)}</Command><Arguments>"{escape(script)}" --run</Arguments></Exec></Actions>
</Task>"""


# ----------------- Onei Hub 安裝版 -----------------
# Hub 更新時會整個刪掉安裝資料夾重裝，所以排程不能直接用那裡的程式：背景正在備份的話檔案會被鎖住，更新會失敗。
# 做法：複製一份到 HOME/agent/<版本>/ 給排程用；每次排程執行時先看 Hub 有沒有裝了新版，有就換過去。
GUI_ONLY = ("python/tcl/", "python/tcl86t.dll", "python/tk86t.dll", "python/_tkinter.pyd")
FORGET_AFTER = 86400    # 安裝資料夾不見多久才當成解除安裝（更新中也會短暫不見）


def package_root():
    """打包版的最上層資料夾；單獨下載的 .pyw 回傳 None。"""
    root = Path(__file__).resolve().parents[1]
    return root if (root / "package.json").is_file() else None


def read_package(root: Path):
    """回傳 (資料夾名稱, 檔案清單)。名稱含內容雜湊，所以重新打包過的同一版也會換。"""
    raw = (root / "package.json").read_bytes()
    info = json.loads(raw)
    return f"{info['version']}-{hashlib.sha256(raw).hexdigest()[:8]}", info["files"]


def copy_package(src: Path) -> Path:
    """把打包版複製成背景用的一份。每個檔案都核對過才會啟用，Hub 更新到一半時不會拿到半套。"""
    name, files = read_package(src)
    dest = HOME / "agent" / name
    if (dest / "package.json").is_file():
        return dest
    tmp = HOME / "agent" / f".new-{os.getpid()}"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        for rel, digest in files.items():
            if rel.startswith(GUI_ONLY):
                continue
            data = (src / rel).read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise OSError(f"{rel} 內容不完整")
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
            (tmp / rel).write_bytes(data)
        shutil.copyfile(src / "package.json", tmp / "package.json")
        if dest.exists():       # 清理舊版時只刪到一半的殘骸
            shutil.rmtree(dest)
        os.replace(tmp, dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return dest


def clean_old_packages(keep: Path) -> None:
    """刪掉舊版的背景程式。還在執行的刪不掉，下次再刪。"""
    for d in (HOME / "agent").iterdir():
        if d != keep:
            (d / "package.json").unlink(missing_ok=True)    # 先刪這個：只剩一半時不會被當成可用
            shutil.rmtree(d, ignore_errors=True)


def follow_hub(cfg: dict, task: str = TASK):
    """排程執行時呼叫。Hub 已更新就換成新版並回傳新版的位置；已解除安裝就移除排程並丟 Stop；其他情況回傳 None。"""
    here = package_root()
    if not here or not cfg.get("installed"):
        return None
    installed = Path(cfg["installed"])
    if not (installed / "package.json").is_file():
        since = cfg.setdefault("missing_since", time.time())
        if 0 <= time.time() - since < FORGET_AFTER:
            save_config(cfg)
            return None
        set_schedule(0, task)
        raise Stop("Onei Hub 裡的電腦備份已解除安裝，自動備份已關閉")
    if cfg.pop("missing_since", None):
        save_config(cfg)
    try:
        new = copy_package(installed)
        if new == here:
            if cfg.get("tick") != TICK:     # 剛由舊版換過來，排程還是舊版的設定
                register(here, task, datetime.now() + timedelta(hours=1))
                save_config({**cfg, "tick": TICK})
            clean_old_packages(here)
            return None
        register(new, task, datetime.now() + timedelta(hours=1))
        log(f"UPDATED {here.name} -> {new.name}")
        return new
    except (OSError, ValueError, KeyError, Stop) as e:    # 更新失敗不能讓備份停掉：先用舊版跑，下次再試
        log(f"UPDATE FAILED {e}")
        return None


def adopt_install(cfg: dict, task: str = TASK) -> None:
    """從 Hub 打開視窗時呼叫：更新、重裝或換安裝位置之後，讓排程跟上，不用再按一次儲存。"""
    root = package_root()
    if not root or not cfg["code"] or not cfg["folders"] or not cfg["hours"]:
        return
    current = (HOME / "agent" / read_package(root)[0] / "package.json").is_file()
    if not current or cfg.get("installed") != str(root) or cfg.get("tick") != TICK or _schtasks("/Query", "/TN", task) != 0:
        set_schedule(cfg["hours"], task, datetime.now() + timedelta(hours=1))
        cfg.pop("missing_since", None)
        save_config({**cfg, "installed": str(root), "tick": TICK})


def _schtasks(*args):
    r = subprocess.run(["schtasks", *args], capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.returncode


def set_schedule(hours: int, task: str = TASK, start: datetime = None) -> None:
    """hours＝0 表示不自動備份。"""
    if os.name != "nt":
        raise Stop("自動排程只支援 Windows")
    if not hours:
        if _schtasks("/Query", "/TN", task) == 0 and _schtasks("/Delete", "/TN", task, "/F") != 0:
            raise Stop("無法移除 Windows 排程")
        return
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    root = package_root()
    if root:
        try:
            script = copy_package(root)
        except (OSError, ValueError, KeyError) as e:
            raise Stop(f"無法準備背景備份程式（{type(e).__name__}），請在 Onei Hub 修復後再試")
    else:   # 複製一份到設定資料夾：下載的原始檔被刪掉或搬走時，排程仍然能跑
        script = HOME / "axis_backup.pyw"
        if Path(__file__).resolve() != script.resolve():
            shutil.copyfile(__file__, script)
    register(script, task, start or datetime.now())


def command(target: Path):
    """target＝單一 .pyw，或打包版的資料夾。回傳 (python, 程式)。"""
    if target.suffix != ".pyw":
        return target / "python" / "pythonw.exe", target / "app" / "axis_backup.pyw"
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    return (pythonw if pythonw.exists() else Path(sys.executable)), target


def register(target: Path, task: str, start: datetime) -> None:
    python, script = command(target)
    fd, tmp = tempfile.mkstemp(suffix=".xml", dir=HOME)
    try:
        with os.fdopen(fd, "w", encoding="utf-16") as f:
            f.write(task_xml(str(python), str(script), start))
        if _schtasks("/Create", "/TN", task, "/XML", tmp, "/F") != 0:
            raise Stop("無法建立 Windows 排程")
    finally:
        os.remove(tmp)


# ----------------- 視窗 -----------------
SCHEDULES = {"每小時": 1, "每 6 小時": 6, "每天": 24, "關閉": 0}
# Axis 夜色主題（static/css/axis-theme.css）
BG, PANEL, FIELD, HOVER = "#0B1E3A", "#12283F", "#1C3750", "#274760"
TEXT, MUTED, MINT, MINT_HI, ON_MINT, DANGER = "#F3FBF8", "#A9C0C6", "#7FE3C0", "#A3F0D6", "#06281F", "#FF8F87"
FONT = "Microsoft JhengHei UI"


def _rounded(tk, radius: int, fill: str, back: str, icon=False):
    """圓角底圖：tkinter 沒有圓角，也不做反鋸齒，所以自己算邊緣的混色。icon＝標題旁的圖示。"""
    size = radius * 4 if icon else radius * 2 + 96     # 中段要夠大：ttk 用重複貼圖填滿，太小會慢到看得見
    rgb = lambda c: [int(c[i:i + 2], 16) for i in (1, 3, 5)]
    f, b, ink = rgb(fill), rgb(back), rgb(ON_MINT)
    grid = [(i + 0.5) / 4 for i in range(4)]

    def color(x, y):
        if not icon and (radius <= x < size - radius or radius <= y < size - radius):
            return fill
        total = [0, 0, 0]
        for dx in grid:
            for dy in grid:
                px, py = x + dx, y + dy
                ex = max(radius - px, px - (size - radius), 0)
                ey = max(radius - py, py - (size - radius), 0)
                c = f if ex * ex + ey * ey <= radius * radius else b
                if icon:    # 向上的箭頭
                    u, v = abs(px / size - 0.5), py / size
                    if (0.24 <= v <= 0.5 and u <= (v - 0.24) * 0.9) or (0.5 <= v <= 0.76 and u <= 0.075):
                        c = ink
                total = [t + n for t, n in zip(total, c)]
        return "#%02x%02x%02x" % tuple(t // 16 for t in total)
    img = tk.PhotoImage(width=size, height=size)
    img.put(" ".join("{" + " ".join(color(x, y) for x in range(size)) + "}" for y in range(size)))
    return img


def _theme(tk, ttk, root, px):
    """自訂 ttk 樣式；回傳底圖清單，呼叫的人要留著（被回收就會變空白）。"""
    style = ttk.Style(root)
    style.theme_use("clam")
    images = []

    def skin(name, normal, back, radius, **states):
        images.append(_rounded(tk, px(radius), normal, back))
        extra = []
        for state, fill in states.items():
            images.append(_rounded(tk, px(radius), fill, back))
            extra.append((state, images[-1]))
        style.element_create(f"{name}.bg", "image", images[-1 - len(states)], *extra, border=px(radius), padding=0,
                             width=px(radius) * 2, height=px(radius) * 2, sticky="nsew")

    def button(name, back, normal, fg, disabled_fg=MUTED, font=(FONT, 10), pad=(16, 9), **states):
        skin(name, normal, back, 10, **states)
        style.layout(name, [(f"{name}.bg", {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]})]})])
        style.configure(name, background=back, foreground=fg, font=font, padding=(px(pad[0]), px(pad[1])), anchor="center")
        style.map(name, foreground=[("disabled", disabled_fg), ("selected", ON_MINT)], background=[])

    skin("Panel", PANEL, BG, 16)
    style.layout("Panel.TFrame", [("Panel.bg", {"sticky": "nsew"})])
    style.configure("Panel.TFrame", background=BG)
    skin("Field", FIELD, PANEL, 10)
    style.layout("Field.TEntry", [("Field.bg", {"sticky": "nsew", "children": [
        ("Entry.padding", {"sticky": "nsew", "children": [("Entry.textarea", {"sticky": "nsew"})]})]})])
    style.configure("Field.TEntry", background=PANEL, foreground=TEXT, insertcolor=TEXT, padding=(px(12), px(9)),
                    selectbackground=MINT, selectforeground=ON_MINT)
    button("Primary.TButton", BG, MINT, ON_MINT, font=(FONT, 10, "bold"), pad=(20, 11), disabled=FIELD, active=MINT_HI, focus=MINT_HI)
    button("Ghost.TButton", BG, PANEL, TEXT, pad=(18, 11), disabled=PANEL, active=FIELD, focus=FIELD)
    button("Login.TButton", PANEL, MINT, ON_MINT, font=(FONT, 10, "bold"), pad=(16, 6), disabled=HOVER, active=MINT_HI, focus=MINT_HI)
    button("Add.TButton", PANEL, FIELD, MINT, pad=(14, 6), active=HOVER, focus=HOVER)
    button("Remove.TButton", PANEL, PANEL, MUTED, pad=(8, 4), active=HOVER, focus=HOVER)
    button("Seg.TRadiobutton", PANEL, FIELD, TEXT, pad=(8, 8), selected=MINT, active=HOVER, focus=HOVER)
    style.configure("Axis.Horizontal.TProgressbar", troughcolor=PANEL, background=MINT, bordercolor=BG, lightcolor=MINT, darkcolor=MINT, thickness=px(4))
    style.configure("Axis.Vertical.TScrollbar", troughcolor=PANEL, background=HOVER, bordercolor=PANEL, lightcolor=HOVER, darkcolor=HOVER, arrowcolor=MUTED)
    style.map("Axis.Vertical.TScrollbar", background=[("active", MUTED), ("disabled", PANEL)])
    return images


def gui() -> None:
    import queue
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    if os.name == "nt":
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)   # 高解析度螢幕不模糊
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    root.withdraw()     # 排好版再顯示，不會先閃一個小白框
    root.title("Axis 電腦備份")
    try:
        cfg = load_config()
    except Stop as e:
        messagebox.showerror("Axis 電腦備份", str(e))
        return
    scale = root.winfo_fpixels("1i") / 96
    px = lambda n: round(n * scale)
    root.configure(bg=BG)
    images = _theme(tk, ttk, root, px)
    icon = _rounded(tk, px(11), MINT, BG, icon=True)
    root.iconphoto(True, icon)

    def label(parent, text="", size=10, fg=TEXT, bold=False, **kw):
        return tk.Label(parent, text=text, bg=BG if parent in (root, box, head, foot) else PANEL, fg=fg, anchor="w", justify="left",
                        font=(FONT, size, "bold" if bold else "normal"), **kw)

    box = tk.Frame(root, bg=BG, padx=px(24), pady=px(22))
    box.pack(fill="both", expand=True)
    head, foot = tk.Frame(box, bg=BG), tk.Frame(box, bg=BG)
    head.pack(fill="x", pady=(0, px(18)))
    tk.Label(head, image=icon, bg=BG).pack(side="left", padx=(0, px(14)))
    label(head, f"v{VERSION}", 9, MUTED).pack(side="right", anchor="n")
    label(head, "電腦備份", 17, bold=True).pack(anchor="w")
    label(head, "把重要的資料夾，自動存到你的 Axis", 10, MUTED).pack(anchor="w")

    def panel(title, expand=False):
        outer = ttk.Frame(box, style="Panel.TFrame", padding=(px(18), px(14), px(18), px(16)))
        outer.pack(fill="both", expand=expand, pady=(0, px(12)))
        top = tk.Frame(outer, bg=PANEL)
        top.pack(fill="x", pady=(0, px(8)))
        label(top, title, 11, bold=True).pack(side="left")
        return outer, top

    p, top = panel("Axis 帳號")
    who = label(top, "", 9, MUTED)
    who.pack(side="right")
    form, signed = tk.Frame(p, bg=PANEL), tk.Frame(p, bg=PANEL)
    code = {"value": cfg["code"]}
    account, password, otp = tk.StringVar(), tk.StringVar(), tk.StringVar()
    site = tk.StringVar(value=cfg["code"].partition("#")[0] or SITE)

    def field(text, var, row, column, span=1, **kw):
        pad = (px(10) if column else 0, 0)
        title = label(form, text, 9, MUTED)
        title.grid(row=row, column=column, sticky="w", padx=pad, pady=(px(8) if row else 0, px(3)))
        e = ttk.Entry(form, textvariable=var, style="Field.TEntry", font=(FONT, 10), width=10, **kw)
        e.grid(row=row + 1, column=column, columnspan=span, sticky="ew", padx=pad)
        return title, e
    form.columnconfigure((0, 1), weight=1, uniform="field")
    _, first = field("帳號", account, 0, 0)
    field("密碼", password, 0, 1, show="•")[1].bind("<Return>", lambda e: sign_in())
    login_btn = ttk.Button(form, text="登入", style="Login.TButton", command=lambda: sign_in())
    login_btn.grid(row=1, column=2, sticky="ns", padx=(px(10), 0))
    site_row = field("Axis 網址", site, 2, 0, span=3)
    otp_row = field("兩步驟驗證碼", otp, 2, 0, span=3)
    otp_row[1].bind("<Return>", lambda e: sign_in())

    def ask_code(on):
        """要驗證碼時，用驗證碼欄位換掉網址欄位。"""
        for w in (site_row if on else otp_row):
            w.grid_remove()
        for w in (otp_row if on else site_row):
            w.grid()
        otp.set("")
    ask_code(False)
    logout_btn = ttk.Button(signed, text="登出", style="Remove.TButton", command=lambda: sign_out())
    logout_btn.pack(side="right")
    name = label(signed, "已登入", 11)
    name.pack(fill="x")
    usage = label(signed, "", 9, MUTED)
    usage.pack(fill="x")

    def show_account():
        on = bool(code["value"])
        (form if on else signed).pack_forget()
        (signed if on else form).pack(fill="x")
        canvas.configure(height=px(168 if on else 110))     # 登入欄位比較高，清單縮小才放得進小螢幕
        who.configure(text="" if on else "和 Axis 網站用同一組帳號")
        for b in (save_btn, run_btn):
            b.state(["!disabled" if on else "disabled"])
        if not on:
            first.focus_set()

    p, top = panel("要備份的資料夾", expand=True)
    ttk.Button(top, text="＋ 加入", style="Add.TButton", command=lambda: add()).pack(side="right")
    area = tk.Frame(p, bg=PANEL)
    area.pack(fill="both", expand=True)
    canvas = tk.Canvas(area, bg=PANEL, highlightthickness=0, height=px(140), width=px(520))
    bar = ttk.Scrollbar(area, style="Axis.Vertical.TScrollbar", command=canvas.yview)
    canvas.configure(yscrollcommand=bar.set)
    canvas.pack(side="left", fill="both", expand=True)
    rows = tk.Frame(canvas, bg=PANEL)
    inner = canvas.create_window(0, 0, window=rows, anchor="nw")
    folders = list(cfg["folders"])

    def fit(_=None):
        canvas.itemconfigure(inner, width=canvas.winfo_width())
        canvas.configure(scrollregion=(0, 0, 0, rows.winfo_reqheight()))
        if rows.winfo_reqheight() > canvas.winfo_height() > 1:
            bar.pack(side="right", fill="y")
        else:
            bar.pack_forget()
            canvas.yview_moveto(0)
    rows.bind("<Configure>", fit)
    canvas.bind("<Configure>", fit)
    root.bind("<MouseWheel>", lambda e: bar.winfo_ismapped() and canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"))

    def draw():
        for w in rows.winfo_children():
            w.destroy()
        if not folders:
            label(rows, "還沒有資料夾", 11).pack(pady=(px(24), px(2)))
            label(rows, "按「＋ 加入」選擇，裡面的子資料夾會一起備份。", 9, MUTED).pack()
        for i, f in enumerate(folders):
            if i:
                tk.Frame(rows, bg=FIELD, height=1).pack(fill="x")
            row = tk.Frame(rows, bg=PANEL)
            row.pack(fill="x", pady=px(7))
            ttk.Button(row, text="移除", style="Remove.TButton", command=lambda f=f: remove(f)).pack(side="right", padx=(px(8), px(4)))
            label(row, os.path.basename(f) or f, 11).pack(fill="x")
            label(row, f, 9, MUTED).pack(fill="x")

    def add():
        new = filedialog.askdirectory(parent=root, mustexist=True)
        if not new:
            return
        new = os.path.abspath(new)
        if not os.path.splitdrive(new)[0].endswith(":"):
            messagebox.showwarning("Axis 電腦備份", "只能選這台電腦上有磁碟機代號的資料夾。")
            return
        keep = top_folders([*folders, new])
        if new not in keep:
            messagebox.showinfo("Axis 電腦備份", "這個資料夾已經包含在清單裡了。")
        folders[:] = keep
        draw()

    def remove(f):
        folders.remove(f)
        draw()

    p, _ = panel("自動備份")
    hours = tk.IntVar(value=cfg["hours"] if cfg["hours"] in SCHEDULES.values() else 24)
    seg = tk.Frame(p, bg=PANEL)
    seg.pack(fill="x")
    for i, (text, value) in enumerate(SCHEDULES.items()):
        seg.columnconfigure(i, weight=1, uniform="seg")
        ttk.Radiobutton(seg, text=text, value=value, variable=hours, style="Seg.TRadiobutton").grid(row=0, column=i, sticky="ew", padx=(px(8) if i else 0, 0))

    busy = ttk.Progressbar(box, mode="indeterminate", style="Axis.Horizontal.TProgressbar")
    foot.pack(fill="x", side="bottom")
    run_btn = ttk.Button(foot, text="儲存並立即備份", style="Primary.TButton")
    run_btn.pack(side="right")
    save_btn = ttk.Button(foot, text="只儲存", style="Ghost.TButton")
    save_btn.pack(side="right", padx=px(10))
    status = label(foot, "電腦上刪掉的檔案，備份會留著。", 9, MUTED)
    status.pack(side="left", fill="x", expand=True)
    status.bind("<Configure>", lambda e: status.configure(wraplength=e.width))

    events = queue.Queue()      # tkinter 只能在主執行緒更新畫面

    def background(job):
        """在背景執行，結束時把錯誤顯示在視窗裡。"""
        def run():
            adopting.join()     # 兩邊都會改排程與設定，不能同時做
            try:
                job()
            except Stop as e:
                events.put(("error", str(e)))
            except Exception as e:      # 視窗沒有主控台，沒接住的錯誤會無聲消失
                log(f"ERROR {e!r}")
                events.put(("error", f"發生錯誤：{type(e).__name__}，詳細內容在 {HOME / 'backup.log'}"))
        for b in (save_btn, run_btn, login_btn, logout_btn):
            b.state(["disabled"])
        status.configure(text="連線中…", fg=MUTED)
        busy.pack(fill="x", side="bottom", pady=(0, px(12)))
        busy.start(12)
        threading.Thread(target=run, daemon=True).start()

    def check_account(value):
        _, me = Server(value).call("GET", "me")
        events.put(("me", me))
        return me

    def sign_in():
        if not account.get().strip() or not password.get():
            status.configure(text="請輸入帳號和密碼。", fg=DANGER)
            return
        args = site.get(), account.get(), password.get(), otp.get()

        def job():
            try:
                value = login(*args)
            except NeedCode as e:       # 密碼是對的：留著，只要再補驗證碼
                events.put(("otp", str(e)))
                return
            except Stop:
                events.put(("forget", ""))
                raise
            events.put(("forget", ""))
            save_config({**load_config(), "code": value})
            (HOME / "last_done").unlink(missing_ok=True)    # 可能換了帳號：要重新備份到新的地方
            events.put(("code", value))
            check_account(value)
            events.put(("ok", "已登入。選好資料夾後，按「儲存並立即備份」。"))
        background(job)

    def sign_out():
        if not messagebox.askokcancel("Axis 電腦備份", "登出後會停止自動備份。已經備份的檔案會保留。"):
            return
        old = code["value"]

        def job():
            set_schedule(0)
            save_config({**load_config(), "code": ""})
            events.put(("code", ""))
            try:
                Server(old).call("POST", "logout")
            except Stop as e:       # 伺服器沒開也要能登出；金鑰留在伺服器上，要請使用者到網頁停用
                if "失效" not in str(e):
                    raise Stop("這台電腦已登出，但連不上 Axis。請之後到網頁的「電腦備份」停用這台電腦")
            events.put(("ok", "已登出，自動備份已停止。"))
        background(job)

    def work(new: dict, start: bool):
        me = check_account(new["code"])
        save_config(new)
        set_schedule(new["hours"])
        if start:
            r = run_backup(new, lambda t: events.put(("text", t)))
            if r["status"] == "ok":
                events.put(("ok", f"備份完成。{r['message']}"))
            else:
                events.put(("warn", f"有 {r['failed']} 個項目沒備份到，詳細內容在 Axis 的「電腦備份」頁。"))
        else:
            (HOME / "last_done").unlink(missing_ok=True)    # 資料夾可能換了：下一個小時就備份，不等到隔天
            events.put(("ok", f"已儲存，這台電腦在 Axis 的名稱是「{me.get('name')}」。"))

    def start(run: bool):
        if not folders:
            messagebox.showwarning("Axis 電腦備份", "請先加入要備份的資料夾。")
            return
        new = {"code": code["value"], "folders": list(folders), "hours": hours.get(), "tick": TICK}
        if package_root():
            new["installed"] = str(package_root())
        background(lambda: work(new, run))

    def poll():
        while not events.empty():
            kind, text = events.get()
            if kind == "code":
                code["value"] = text
                continue
            if kind == "forget":
                password.set("")
                ask_code(False)
                continue
            if kind == "me":
                name.configure(text=f"{text['username']}（{text['name']}）")
                used, total = (n / 2**30 for n in (text["quota_total"] - text["quota_left"], text["quota_total"]))
                usage.configure(text=f"雲端容量已用 {used:.1f} GB，共 {total:.0f} GB")
                continue
            status.configure(text=text, fg={"text": MUTED, "ok": MINT, "warn": "#FFC86B", "otp": "#FFC86B", "error": DANGER}[kind])
            if kind != "text":
                busy.stop()
                busy.pack_forget()
                for b in (login_btn, logout_btn):
                    b.state(["!disabled"])
                show_account()
            if kind == "otp":
                ask_code(True)
                otp_row[1].focus_set()
        root.after(200, poll)

    save_btn.configure(command=lambda: start(False))
    run_btn.configure(command=lambda: start(True))

    def adopt():
        try:
            adopt_install(cfg)
        except Exception as e:
            log(f"ERROR {e!r}")
            events.put(("error", f"自動備份沒有更新到新版：{e}"))

    adopting = threading.Thread(target=adopt, daemon=True)
    adopting.start()

    def hello():
        try:
            check_account(cfg["code"])
        except Stop as e:
            if "失效" in str(e):    # 要重新登入；只是連不上就不打擾
                events.put(("code", ""))
                events.put(("error", str(e)))

    if cfg["code"]:
        threading.Thread(target=hello, daemon=True).start()
    show_account()
    draw()
    poll()
    root.update_idletasks()
    root.minsize(root.winfo_reqwidth(), root.winfo_reqheight())
    if os.name == "nt":
        try:    # 標題列也用深色（Windows 10 20H1 以上）
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(ctypes.c_int(1)), 4)
        except (AttributeError, OSError):
            pass
    root.deiconify()
    root.mainloop()
    del images


def main() -> int:
    if "--run" not in sys.argv[1:]:
        gui()
        return 0
    try:
        cfg = load_config()
        new = follow_hub(cfg)
        if new:     # 換新版接手；等它跑完，工作排程器才知道這次還在進行
            return subprocess.call([*map(str, command(new)), "--run"])
        if not is_due(cfg["hours"]):
            return 0
        return 0 if run_backup(cfg)["status"] == "ok" else 1
    except Stop as e:
        log(f"STOPPED {e}")
        return 2
    except Exception as e:
        log(f"ERROR {e!r}")
        return 3


if __name__ == "__main__":
    sys.exit(main())
