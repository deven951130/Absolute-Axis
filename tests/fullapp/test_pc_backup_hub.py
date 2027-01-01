"""電腦備份的 Onei Hub 安裝版：背景程式跟著更新、以及發版步驟（docs/specs/pc-backup.md 第 7 節）。"""
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "static" / "agent" / "axis_backup.pyw"
SERVER_STEP = ROOT / "tools" / "hub" / "server_step.py"


def load(path):
    loader = SourceFileLoader("axis_backup_pkg", str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(mod)
    return mod


def make_package(root: Path, version: str):
    """和 build.py 一樣的結構，只是 python/ 裡是假檔案。"""
    if root.exists():
        shutil.rmtree(root)
    files = {"app/axis_backup.pyw": SCRIPT.read_bytes(), "python/pythonw.exe": version.encode(), "python/_tkinter.pyd": b"gui", "python/tcl/a": b"gui"}
    for n, d in files.items():
        (root / n).parent.mkdir(parents=True, exist_ok=True)
        (root / n).write_bytes(d)
    (root / "package.json").write_text(json.dumps({"version": version, "files": {n: hashlib.sha256(d).hexdigest() for n, d in files.items()}}))


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """Hub 裝好 1.0.0，並且已經設定好排程。tasks＝目前的排程（不碰真的工作排程器）。"""
    if os.name != "nt":
        pytest.skip("Windows 排程")
    class H:
        inst = tmp_path / "apps" / "axis-backup"
        home = tmp_path / "home"
        tasks = {}
        registered = []

        def open(self, root):
            a = load(root / "app" / "axis_backup.pyw")
            monkeypatch.setattr(a, "HOME", self.home)
            monkeypatch.setattr(a, "register", lambda target, task, start: (self.tasks.__setitem__(task, target), self.registered.append(task)))
            monkeypatch.setattr(a, "_schtasks", lambda op, tn, task, *r: (0 if task in self.tasks else 1) if op == "/Query" else (self.tasks.pop(task), 0)[1])
            return a

        def background(self):
            return self.open(self.tasks["Axis PC Backup"])
    h = H()
    h.tasks, h.registered = {}, []
    make_package(h.inst, "1.0.0")
    a = h.open(h.inst)
    a.save_config({"code": "x", "folders": ["D:\\a"], "hours": 24, "installed": str(h.inst)})
    a.set_schedule(24)
    return h


def test_schedule_never_runs_from_the_install_folder(hub):
    target = hub.tasks["Axis PC Backup"]
    assert hub.inst not in target.parents and hub.home in target.parents
    assert (target / "python" / "pythonw.exe").is_file() and not (target / "python" / "_tkinter.pyd").exists()
    a = hub.background()
    assert a.follow_hub(a.load_config()) is None


def test_background_switches_to_the_updated_version(hub):
    old = hub.tasks["Axis PC Backup"]
    a = hub.background()
    make_package(hub.inst, "1.0.1")
    new = a.follow_hub(a.load_config())
    assert new.name.startswith("1.0.1-") and hub.tasks["Axis PC Backup"] == new
    b = hub.background()
    assert b.follow_hub(b.load_config()) is None and not old.exists()


def test_schedule_made_by_an_older_version_is_replaced(hub):
    """1.0.0 換版時會用自己的舊設定（每 24 小時）註冊排程，新版第一次執行要改成每小時。"""
    a = hub.background()
    for expected in (1, 0):
        hub.registered.clear()
        assert a.follow_hub(a.load_config()) is None and len(hub.registered) == expected


def test_half_finished_update_keeps_the_old_version(hub):
    old = hub.tasks["Axis PC Backup"]
    a = hub.background()
    make_package(hub.inst, "1.0.1")
    (hub.inst / "python" / "pythonw.exe").write_bytes(b"half")
    assert a.follow_hub(a.load_config()) is None
    assert hub.tasks["Axis PC Backup"] == old and [d.name for d in (hub.home / "agent").iterdir()] == [old.name]


def test_uninstall_turns_schedule_off_after_a_day(hub):
    a = hub.background()
    shutil.rmtree(hub.inst)
    assert a.follow_hub(a.load_config()) is None and hub.tasks      # 可能只是正在更新
    make_package(hub.inst, "1.0.0")
    a.follow_hub(a.load_config())
    assert "missing_since" not in a.load_config()
    shutil.rmtree(hub.inst)
    a.save_config({**a.load_config(), "missing_since": time.time() - 90000})
    with pytest.raises(a.Stop):
        a.follow_hub(a.load_config())
    assert not hub.tasks
    make_package(hub.inst, "1.0.2")     # 重新安裝後打開視窗就恢復
    a = hub.open(hub.inst)
    a.adopt_install(a.load_config())
    assert hub.tasks["Axis PC Backup"].name.startswith("1.0.2-") and "missing_since" not in a.load_config()


def test_standalone_script_is_not_affected(tmp_path):
    a = load(SCRIPT)
    assert a.package_root() is None and a.follow_hub({"installed": str(tmp_path)}) is None


# ----------------- 發版 -----------------
FAKE_DELTA = """import sys, json, hashlib, pathlib
a = sys.argv; out = pathlib.Path(a[a.index('--out') + 1]); out.mkdir(exist_ok=True)
name = a[a.index('--app') + 1] + '-' + a[a.index('--version') + 1] + '.json'
(out / name).write_bytes(b'{}')
print(json.dumps({'manifest': name, 'sha256': hashlib.sha256(b'{}').hexdigest(), 'new_bytes': 1}))
"""


@pytest.fixture
def release(tmp_path):
    root = tmp_path / "oneihub"
    (root / "html" / "downloads").mkdir(parents=True)
    (root / "tools").mkdir()
    (root / "tools" / "make_delta.py").write_text(FAKE_DELTA)
    other = {"id": "別的軟體", "release": {"version": "0.4t11"}, "news": []}
    catalog = root / "html" / "catalog.json"
    catalog.write_text(json.dumps({"schema": 1, "apps": [other]}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def run(version, go=True, data=None, name="備份"):
        data = data or version.encode()
        inbox = tmp_path / "inbox"
        shutil.rmtree(inbox, ignore_errors=True)
        (inbox / "assets").mkdir(parents=True)
        (inbox / "assets" / "icon.png").write_bytes(b"png")
        zip_name = f"axis-backup-v{version}-win-x64.zip"
        (inbox / zip_name).write_bytes(data)
        entry = {"id": "axis-backup", "name": name, "news": [{"title": version}], "release": {"version": version, "package": {
            "url": f"https://hub.test/downloads/{zip_name}", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}}}
        (inbox / "entry.json").write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
        r = subprocess.run([sys.executable, "-X", "utf8", "-", str(root), str(inbox), *(["--go"] if go else [])], input=SERVER_STEP.read_bytes(), capture_output=True)
        return r.returncode, json.loads(catalog.read_text(encoding="utf-8"))["apps"]
    run.html, run.other = root / "html", other
    return run


def test_release_then_update_only_touches_this_app(release):
    before = (release.html / "catalog.json").read_bytes()
    assert release("1.0.0", go=False)[0] == 0
    assert (release.html / "catalog.json").read_bytes() == before and not list((release.html / "downloads").iterdir())
    code, apps = release("1.0.0")
    assert code == 0 and apps[0] == release.other and apps[1]["release"]["delta"]["url"].endswith("/downloads/delta/axis-backup-1.0.0.json")
    code, apps = release("1.0.1", name="不會覆蓋線上的名稱")
    assert code == 0 and apps[0] == release.other and apps[1]["name"] == "備份"
    assert apps[1]["release"]["version"] == "1.0.1" and [n["title"] for n in apps[1]["news"]] == ["1.0.1", "1.0.0"]
    assert len((release.html / "downloads" / "sha256sums.txt").read_text().splitlines()) == 2


def test_release_refuses_old_or_changed_versions(release):
    assert release("1.0.10")[0] == 0
    for version in ("1.0.10", "1.0.9", "1.0.10-beta"):
        code, apps = release(version, data=b"other")
        assert code != 0 and apps[1]["release"]["version"] == "1.0.10"
    (release.html / "downloads" / "axis-backup-v1.0.11-win-x64.zip").write_bytes(b"already published")
    assert release("1.0.11")[0] != 0
