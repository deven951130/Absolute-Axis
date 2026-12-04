#!/usr/bin/env python3
"""合併到 main 後自動部署（規格：docs/specs/auto-deploy.md）。

由主機的 systemd timer 每 5 分鐘執行：
    python3 scripts/auto_deploy.py --repo /path/to/Absolute-Axis

流程：fetch → 有新 commit 才繼續 → 在乾淨工作樹建映像並跑測試 → 通過才快轉更新並重建 axis-server
→ 健康檢查失敗就回到舊 commit 重啟舊版。紀錄寫在 <repo>/.deploy/。
只用標準函式庫；不讀取 .env。
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

STATE_DIR = ".deploy"
STATUS_FILE = "status.json"
LOG_FILE = "deploy-log.jsonl"
LOCK_FILE = "lock"
LOG_KEEP = 200
MESSAGE_MAX = 2000
OUTPUT_TAIL_LINES = 40
TEST_IMAGE = "axis-server:autodeploy-test"
TEST_COMMAND = "pip install -q -r requirements-dev.txt && python -m pytest tests -q"

OK_RESULTS = {"noop", "deployed", "locked", "skipped_failed", "dry_run"}


class CommandError(Exception):
    def __init__(self, cmd, code, output):
        super().__init__(f"{' '.join(cmd)} 結束碼 {code}")
        self.cmd = cmd
        self.code = code
        self.output = output or ""


def default_run(cmd, cwd=None, timeout=600):
    """執行指令，回傳合併後的 stdout/stderr；失敗丟 CommandError。"""
    try:
        proc = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as e:
        out = e.output if isinstance(e.output, str) else (e.output or b"").decode("utf-8", "replace")
        raise CommandError(cmd, "timeout", out)
    except FileNotFoundError as e:
        raise CommandError(cmd, "not-found", str(e))
    if proc.returncode != 0:
        raise CommandError(cmd, proc.returncode, proc.stdout)
    return proc.stdout


def default_health(url, timeout):
    """在 timeout 秒內，網址回應 HTTP < 500 就算正常。"""
    deadline = time.monotonic() + timeout
    while True:
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                if resp.status < 500:
                    return True
        except urllib.error.HTTPError as e:
            if e.code < 500:
                return True
        except Exception:
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(3)


def _now():
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _tail(text, lines=OUTPUT_TAIL_LINES):
    return "\n".join((text or "").strip().splitlines()[-lines:])


class Deployer:
    def __init__(self, repo, branch="main", service="axis-server", health_url="http://127.0.0.1:8000/",
                 health_timeout=90, test_timeout=1200, run=default_run, health=default_health,
                 now=_now, out=print):
        self.repo = os.path.abspath(repo)
        self.branch = branch
        self.service = service
        self.health_url = health_url
        self.health_timeout = health_timeout
        self.test_timeout = test_timeout
        self._run = run
        self._health = health
        self._now = now
        self._out = out
        self.state_dir = os.path.join(self.repo, STATE_DIR)

    # ---------- 小工具 ----------
    def git(self, *args, timeout=120):
        return self._run(["git", *args], cwd=self.repo, timeout=timeout)

    def rev(self, ref):
        return self.git("rev-parse", ref).strip()

    def subject(self, ref):
        try:
            return self.git("log", "-1", "--format=%s", ref).strip()
        except CommandError:
            return ""

    def load_status(self):
        try:
            with open(os.path.join(self.state_dir, STATUS_FILE), encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_status(self, status):
        os.makedirs(self.state_dir, exist_ok=True)
        path = os.path.join(self.state_dir, STATUS_FILE)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(status, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)

    def append_log(self, entry):
        os.makedirs(self.state_dir, exist_ok=True)
        path = os.path.join(self.state_dir, LOG_FILE)
        lines = []
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                lines = [ln for ln in f.read().splitlines() if ln.strip()]
        lines.append(json.dumps(entry, ensure_ascii=False))
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines[-LOG_KEEP:]) + "\n")

    def record(self, status, commit, subject, result, message="", failed=False, deployed=False):
        entry = {"at": self._now(), "commit": commit, "subject": subject, "result": result,
                 "message": (message or "")[:MESSAGE_MAX]}
        status["last_attempt"] = entry
        if deployed:
            status["last_deployed_commit"] = commit
            status["last_deployed_subject"] = subject
            status["last_deployed_at"] = entry["at"]
            status["last_failed_commit"] = None
        elif failed:
            status["last_failed_commit"] = commit
        self.save_status(status)
        self.append_log(entry)
        self._out(f"[auto-deploy] {result} {commit[:7] if commit else ''} {message[:200] if message else ''}".rstrip())
        return result

    # ---------- 主要流程 ----------
    def run_tests(self, commit):
        """在只含追蹤檔的暫存工作樹建映像跑測試。回傳 (通過?, 輸出)。"""
        workdir = tempfile.mkdtemp(prefix="axis-autodeploy-")
        os.rmdir(workdir)  # git worktree add 需要不存在的目錄
        added = False
        try:
            self.git("worktree", "add", "--detach", workdir, commit)
            added = True
            self._run(["docker", "build", "-t", TEST_IMAGE, workdir], cwd=self.repo, timeout=self.test_timeout)
            out = self._run(["docker", "run", "--rm", TEST_IMAGE, "sh", "-c", TEST_COMMAND],
                            cwd=self.repo, timeout=self.test_timeout)
            return True, out
        except CommandError as e:
            return False, f"{e}\n{_tail(e.output)}"
        finally:
            if added:
                try:
                    self.git("worktree", "remove", "--force", workdir)
                except CommandError:
                    shutil.rmtree(workdir, ignore_errors=True)
                    try:
                        self.git("worktree", "prune")
                    except CommandError:
                        pass
            try:
                self._run(["docker", "image", "rm", TEST_IMAGE], cwd=self.repo, timeout=120)
            except CommandError:
                pass

    def restart(self):
        try:
            self._run(["docker", "compose", "up", "-d", "--build", self.service], cwd=self.repo, timeout=1800)
        except CommandError as e:
            return False, f"{e}\n{_tail(e.output)}"
        if not self._health(self.health_url, self.health_timeout):
            return False, f"健康檢查 {self.health_url} 在 {self.health_timeout} 秒內沒有正常回應"
        return True, ""

    def deploy(self, dry_run=False):
        status = self.load_status()
        remote = f"origin/{self.branch}"
        try:
            self.git("fetch", "origin", self.branch, timeout=300)
        except CommandError as e:
            return self.record(status, "", "", "fetch_failed", f"{e}\n{_tail(e.output)}")

        head = self.rev("HEAD")
        target = self.rev(remote)
        if head == target:
            return "noop"
        if status.get("last_failed_commit") == target:
            return "skipped_failed"
        subj = self.subject(target)

        try:
            self.git("merge-base", "--is-ancestor", head, target)
        except CommandError:
            return self.record(status, target, subj, "not_fast_forward",
                               f"伺服器 HEAD {head[:7]} 不是 {remote} 的祖先，請人工處理")
        if self.git("status", "--porcelain", "--untracked-files=no").strip():
            return self.record(status, target, subj, "dirty_worktree", "伺服器上有未提交的修改，請人工處理")

        if dry_run:
            self._out(f"[auto-deploy] dry-run：會部署 {head[:7]} → {target[:7]} {subj}")
            return "dry_run"

        ok, output = self.run_tests(target)
        if not ok:
            return self.record(status, target, subj, "tests_failed", output, failed=True)

        try:
            self.git("merge", "--ff-only", target)
        except CommandError as e:
            return self.record(status, target, subj, "update_failed", f"{e}\n{_tail(e.output)}", failed=True)

        ok, msg = self.restart()
        if ok:
            return self.record(status, target, subj, "deployed", f"{head[:7]} → {target[:7]}", deployed=True)

        # 回退：只回到舊 commit 並重啟舊版
        try:
            self.git("reset", "--keep", head)
        except CommandError as e:
            return self.record(status, target, subj, "rollback_failed",
                               f"重啟失敗：{msg}\n回退失敗：{e}\n{_tail(e.output)}", failed=True)
        ok2, msg2 = self.restart()
        if ok2:
            return self.record(status, target, subj, "deploy_failed_rolled_back",
                               f"重啟失敗：{msg}\n已回到 {head[:7]} 並重啟舊版", failed=True)
        return self.record(status, target, subj, "rollback_failed",
                           f"重啟失敗：{msg}\n回到 {head[:7]} 後重啟仍失敗：{msg2}", failed=True)


def _acquire_lock(state_dir):
    """拿到鎖回傳檔案物件；別人正在跑回傳 None。沒有 fcntl（Windows）時不鎖。"""
    os.makedirs(state_dir, exist_ok=True)
    try:
        import fcntl
    except ImportError:
        return open(os.path.join(state_dir, LOCK_FILE), "a")
    fh = open(os.path.join(state_dir, LOCK_FILE), "a")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def main(argv=None):
    p = argparse.ArgumentParser(description="Absolute-Axis 自動部署（docs/specs/auto-deploy.md）")
    p.add_argument("--repo", default=os.getcwd())
    p.add_argument("--branch", default="main")
    p.add_argument("--service", default="axis-server")
    p.add_argument("--health-url", default="http://127.0.0.1:8000/")
    p.add_argument("--health-timeout", type=int, default=90)
    p.add_argument("--test-timeout", type=int, default=1200)
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)

    d = Deployer(a.repo, branch=a.branch, service=a.service, health_url=a.health_url,
                 health_timeout=a.health_timeout, test_timeout=a.test_timeout)
    lock = _acquire_lock(d.state_dir)
    if lock is None:
        print("[auto-deploy] 另一個部署正在執行，略過")
        return 0
    try:
        result = d.deploy(dry_run=a.dry_run)
    finally:
        lock.close()
    return 0 if result in OK_RESULTS else 1


if __name__ == "__main__":
    sys.exit(main())
