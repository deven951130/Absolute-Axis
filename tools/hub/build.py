"""把電腦備份程式打包成 Onei Hub 的安裝檔（規格：docs/specs/pc-backup.md 第 7 節）。

    python tools/hub/build.py
結果：dist/hub/axis-backup-v<版本>-win-x64.zip，內容：
    python/         Python 本體（取自執行這支腳本的官方 Python）與標準函式庫
    app/            axis_backup.pyw、授權
    package.json    版本與每個檔案的 SHA-256（程式更新自己的背景版本時用來核對）

不用 PyInstaller：沒有簽章的 exe 會被部分防毒軟體刪掉；官方的 pythonw.exe 有簽章。
內容固定就會產出一樣的 zip，所以只改程式時，Hub 的增量更新只要下載幾十 KB。
"""
import hashlib
import importlib.util
import json
import marshal
import platform
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "static" / "agent" / "axis_backup.pyw"
OUT = ROOT / "dist" / "hub"
APP_ID = "axis-backup"
SKIP_LIB = {"site-packages", "test", "tests", "idlelib", "turtledemo", "ensurepip", "lib2to3", "__pycache__", "venv", "pydoc_data", "distutils", "idle_test"}
SKIP_TCL = {"demos", "tzdata", "nmake", "tix8.4.3", "dde1.4", "reg1.3"}
DATE = (2026, 1, 1, 0, 0, 0)


def version() -> str:
    v = re.search(r'^VERSION = "([^"]+)"$', SCRIPT.read_text(encoding="utf-8"), re.M).group(1)
    if not re.fullmatch(r"\d+\.\d+\.\d+(-[0-9A-Za-z.]+)?", v):
        raise SystemExit(f"版本號要像 1.0.1：{v}")
    return v


def add(zf: zipfile.ZipFile, name: str, data: bytes, method=zipfile.ZIP_DEFLATED) -> None:
    info = zipfile.ZipInfo(name, DATE)
    info.compress_type = method
    info.external_attr = 0o644 << 16
    zf.writestr(info, data)


def stdlib(lib: Path) -> bytes:
    """標準函式庫編譯後放進一個 zip。自己編譯：現成的 .pyc 裡有這台電腦的路徑（含使用者名稱）。"""
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for p in sorted(lib.rglob("*.py")):
            rel = p.relative_to(lib)
            if SKIP_LIB.intersection(rel.parts):
                continue
            src = p.read_bytes()
            # marshal 用第 2 版格式：新格式會受執行當下的狀態影響，每次打包結果不一定相同
            code = compile(src, rel.as_posix(), "exec", dont_inherit=True, optimize=0)
            head = importlib.util.MAGIC_NUMBER + (1).to_bytes(4, "little") + importlib.util.source_hash(src)
            add(zf, rel.with_suffix(".pyc").as_posix(), head + marshal.dumps(code, 2), zipfile.ZIP_STORED)
    return buf.getvalue()


def collect() -> dict:
    base = Path(sys.base_prefix)
    tag = f"python{sys.version_info[0]}{sys.version_info[1]}"
    if sys.platform != "win32" or platform.machine() != "AMD64" or not (base / f"{tag}.dll").is_file():
        raise SystemExit("要用 python.org 的 64 位元 Windows Python 執行")
    files = {}
    for name in ("python.exe", "pythonw.exe", "python3.dll", f"{tag}.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        files[f"python/{name}"] = (base / name).read_bytes()
    for p in sorted((base / "DLLs").iterdir()):
        if p.suffix in (".pyd", ".dll") and "test" not in p.name and p.name != "_msi.pyd":
            files[f"python/{p.name}"] = p.read_bytes()
    for p in sorted((base / "tcl").rglob("*")):
        rel = p.relative_to(base / "tcl")
        if p.is_file() and len(rel.parts) > 1 and not SKIP_TCL.intersection(rel.parts):
            files[f"python/tcl/{rel.as_posix()}"] = p.read_bytes()
    files[f"python/{tag}.zip"] = stdlib(base / "Lib")
    files[f"python/{tag}._pth"] = f"{tag}.zip\n.\n".encode()     # 只用自己帶的函式庫，不受電腦上其他 Python 影響
    files["python/LICENSE.txt"] = (base / "LICENSE.txt").read_bytes()
    files["app/axis_backup.pyw"] = SCRIPT.read_bytes().replace(b"\r\n", b"\n")
    return files


def build(out: Path = OUT) -> Path:
    v = version()
    files = collect()
    user = Path.home().name.encode()
    leaked = [n for n, d in files.items() if b"Users\\" + user in d or b"Users/" + user in d]
    if leaked:
        raise SystemExit(f"這些檔案含有這台電腦的使用者路徑：{leaked}")
    info = {"id": APP_ID, "version": v, "python": platform.python_version(),
            "files": {n: hashlib.sha256(d).hexdigest() for n, d in sorted(files.items())}}
    files["package.json"] = json.dumps(info, indent=1).encode()
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{APP_ID}-v{v}-win-x64.zip"
    with zipfile.ZipFile(path, "w", compresslevel=9) as zf:
        for name in sorted(files):
            add(zf, name, files[name])
    return path


if __name__ == "__main__":
    p = build()
    print(f"{p}\n{p.stat().st_size} bytes\nsha256 {hashlib.sha256(p.read_bytes()).hexdigest()}")
