"""把電腦備份程式發到 Onei Hub（規格：docs/specs/pc-backup.md 第 7 節）。

    python tools/hub/publish.py --title "1.0.1 版：…" --notes "這版改了什麼"        只檢查，不會改線上
    python tools/hub/publish.py --title "…" --notes "…" --go                       正式發佈
先改 static/agent/axis_backup.pyw 的 VERSION。連線設定預設用 ~/.ssh/axis_main.cfg 的 axis-main。
"""
import argparse
import hashlib
import json
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

import build

HERE = Path(__file__).resolve().parent
AXIS = "https://absoluteaxis.dpdns.org/api/pc-backup/agent/login"
HUB = "https://oneihub.absoluteaxis.dpdns.org"


def entry(package: Path, title: str, notes: str) -> dict:
    """軟體目錄裡的一筆。release 與 news 由這裡產生，其餘在 catalog-entry.json。"""
    e = json.loads((HERE / "catalog-entry.json").read_text(encoding="utf-8"))
    today = date.today().isoformat()
    e["release"] = {"version": build.version(), "date": today, "notes": notes, "package": {
        "url": f"{HUB}/downloads/{package.name}", "size": package.stat().st_size,
        "sha256": hashlib.sha256(package.read_bytes()).hexdigest(), "format": "zip"}}
    e["news"] = [{"title": title, "date": today, "kind": "資訊"}]
    return e


def stage(folder: Path, package: Path, e: dict) -> None:
    shutil.copyfile(package, folder / package.name)
    (folder / "entry.json").write_text(json.dumps(e, ensure_ascii=False), encoding="utf-8")
    shutil.copytree(HERE / "assets", folder / "assets")


def fetch(url: str) -> tuple:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "AxisBackupRelease"})
        with urllib.request.urlopen(req, timeout=60, context=ssl.create_default_context()) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as err:
        return err.code, b""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--title", required=True, help="Hub 公告標題")
    ap.add_argument("--notes", required=True, help="更新說明")
    ap.add_argument("--go", action="store_true", help="真的發佈；不加只檢查")
    ap.add_argument("--host", default="axis-main")
    ap.add_argument("--ssh-config", default=str(Path.home() / ".ssh" / "axis_main.cfg"))
    ap.add_argument("--root", default="~/oneihub")
    a = ap.parse_args()

    status, _ = fetch(AXIS)     # 只接受 POST，所以應該回 405；404 表示網站還沒有備份登入功能，裝了也不能用
    ready = status == 405
    print("Axis 網站的備份登入功能：" + ("已上線" if ready else f"還沒上線（回應 {status}）"))
    if a.go and not ready:
        sys.exit("先讓 Axis 網站上線再發佈，不然裝了也不能用")

    package = build.build()
    e = entry(package, a.title, a.notes)
    print(f"{package.name}  {e['release']['package']['size'] / 2**20:.1f} MB")
    ssh = ["ssh", "-F", a.ssh_config, "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", a.host]
    inbox = subprocess.run([*ssh, "mktemp -d /tmp/axis-backup-release.XXXXXX"], check=True, capture_output=True, text=True).stdout.strip()
    if not inbox.startswith("/tmp/axis-backup-release."):
        sys.exit("無法在伺服器建立暫存資料夾")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            stage(Path(tmp), package, e)
            subprocess.run(["scp", "-q", "-r", "-F", a.ssh_config, *map(str, Path(tmp).iterdir()), f"{a.host}:{inbox}/"], check=True)
        code = subprocess.run([*ssh, f"PYTHONIOENCODING=utf-8 python3 - {a.root} {inbox}{' --go' if a.go else ''}"],
                              input=(HERE / "server_step.py").read_bytes()).returncode
    finally:
        subprocess.run([*ssh, f"rm -r {inbox}"])
    if code:
        sys.exit(code)
    if not a.go:
        print("\n這次只是檢查，線上沒有改。確認沒問題後加上 --go 發佈。")
        return

    _, raw = fetch(f"{HUB}/catalog.json")
    live = next((x for x in json.loads(raw)["apps"] if x["id"] == e["id"]), {}).get("release", {})
    if live.get("version") != build.version():
        sys.exit("伺服器已寫入，但公開網址還看不到新版，請檢查")
    for part in (live["package"], live["delta"]):
        if hashlib.sha256(fetch(part["url"])[1]).hexdigest() != part["sha256"]:
            sys.exit(f"公開下載核對不符：{part['url']}")
    print("公開網址的安裝檔與增量更新資料都核對正確。打開 Onei Hub 就會看到新版。")


if __name__ == "__main__":
    main()
