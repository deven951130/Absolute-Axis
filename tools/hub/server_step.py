"""在 Onei Hub 伺服器上執行的發版步驟（由 publish.py 傳過去跑，不要手動執行）。只用標準函式庫。

    python3 - <oneihub 資料夾> <暫存資料夾> [--go]  < server_step.py
不加 --go 只檢查並印出會改什麼。軟體目錄最後才換，前面任何一步失敗，使用者看到的都還是舊版。
"""
import difflib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

root, inbox, go = Path(sys.argv[1]).expanduser(), Path(sys.argv[2]).expanduser(), "--go" in sys.argv
new = json.loads((inbox / "entry.json").read_text(encoding="utf-8"))
html = root / "html"
app, ver, pkg = new["id"], new["release"]["version"], new["release"]["package"]
name = pkg["url"].rsplit("/", 1)[1]
stamp = time.strftime("%Y%m%d-%H%M%S")


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def dump(d):
    return json.dumps(d, ensure_ascii=False, indent=2) + "\n"


def key(v):
    """1.0.1 → (1, 0, 1)；測試版（1.0.1-beta）比正式版舊。"""
    main, _, pre = v.partition("-")
    return [int(x) for x in main.split(".")], not pre, pre


def merged():
    """讀線上目錄，只改這個軟體。回傳 (原文, 新內容, 是不是第一次上架)。"""
    raw = (html / "catalog.json").read_text(encoding="utf-8")
    cat = json.loads(raw)
    old = next((a for a in cat["apps"] if a["id"] == app), None)
    if old is None:
        cat["apps"].append(new)
    else:
        if old.get("release") and key(ver) <= key(old["release"]["version"]):
            sys.exit(f"線上已經是 {old['release']['version']}，要發更新請先把 VERSION 改大")
        old["release"] = new["release"]
        old["news"] = new["news"] + old.get("news", [])
    return raw, cat, old is None


if sha(inbox / name) != pkg["sha256"] or (inbox / name).stat().st_size != pkg["size"]:
    sys.exit("安裝檔上傳後核對不符")
target = html / "downloads" / name
if target.exists() and sha(target) != pkg["sha256"]:
    sys.exit(f"{name} 已經存在而且內容不同。發過的檔案不能換內容，請把 VERSION 改大")
raw, cat, first = merged()
assets = sorted((inbox / "assets").iterdir()) if first else []
for a in assets:
    t = html / "assets" / "apps" / app / a.name
    if t.exists() and sha(t) != sha(a):
        sys.exit(f"圖片 {a.name} 已經存在而且內容不同，請換檔名")
print("第一次上架" if first else "更新既有軟體", app, ver)

if go:
    target.parent.mkdir(exist_ok=True)
    for src, dst in [(inbox / name, target), *((a, html / "assets" / "apps" / app / a.name) for a in assets)]:
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            part = dst.with_name(dst.name + ".part")
            shutil.copyfile(src, part)
            os.chmod(part, 0o644)
            os.replace(part, dst)
    base = pkg["url"].rsplit("/", 1)[0]
    r = subprocess.run([sys.executable, str(root / "tools" / "make_delta.py"), str(target), "--app", app, "--version", ver,
                        "--out", str(html / "downloads" / "delta"), "--blocks-url", f"{base}/delta/blocks/"], stdout=subprocess.PIPE)
    if r.returncode:
        sys.exit("產生增量更新資料失敗，軟體目錄沒有改")
    delta = json.loads(r.stdout)
    if sha(html / "downloads" / "delta" / delta["manifest"]) != delta["sha256"]:
        sys.exit("增量更新資料核對不符，軟體目錄沒有改")
    new["release"]["delta"] = {"url": f"{base}/delta/{delta['manifest']}", "sha256": delta["sha256"]}
    print("DELTA", json.dumps(delta))

    sums = html / "downloads" / "sha256sums.txt"
    lines = sums.read_text(encoding="utf-8") if sums.exists() else ""
    if name not in lines:
        if lines:
            shutil.copy2(sums, sums.with_name(f"{sums.name}.bak-{stamp}-{app}-{ver}"))
        if lines and not lines.endswith("\n"):
            lines += "\n"
        part = sums.with_name(sums.name + ".part")
        part.write_text(f"{lines}{pkg['sha256']}  {name}\n", encoding="utf-8")
        os.replace(part, sums)
    raw, cat, first = merged()      # 重讀一次：前面那段時間別的軟體可能也發了版

text = dump(cat)
sys.stdout.writelines(difflib.unified_diff(raw.splitlines(True), text.splitlines(True), "線上目錄", "新目錄", n=1))
if go:
    live = html / "catalog.json"
    shutil.copy2(live, live.with_name(f"catalog.json.bak-{stamp}-{app}-{ver}"))
    part = live.with_name("catalog.json.part")
    part.write_text(text, encoding="utf-8")
    json.loads(part.read_text(encoding="utf-8"))
    os.chmod(part, 0o644)
    if live.read_text(encoding="utf-8") != raw:
        sys.exit("軟體目錄剛剛被別人改過，這次沒有寫入，請再跑一次")
    os.replace(part, live)
    print("\nPUBLISHED", app, ver)
