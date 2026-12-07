"""scripts/auto_deploy.py 的測試（docs/specs/auto-deploy.md 第 4、5、8 節）。

不真的執行 git／docker：用假的 run() 模擬伺服器儲存庫狀態，並記錄呼叫了哪些指令。
執行：在 repo 根目錄 `python -m pytest tests/test_auto_deploy.py`
"""
import importlib.util
import json
import os

import pytest

_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "auto_deploy.py")
_spec = importlib.util.spec_from_file_location("auto_deploy_under_test", _PATH)
ad = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ad)

OLD = "a" * 40
NEW = "b" * 40


class FakeServer:
    """模擬伺服器上的儲存庫與 docker。"""

    def __init__(self, head=OLD, remote=NEW):
        self.head = head
        self.remote = remote
        self.fetch_ok = True
        self.ancestor = True
        self.dirty = ""
        self.tests_ok = True
        self.merge_ok = True
        self.reset_ok = True
        self.compose_results = []  # 依序回傳；用完預設成功
        self.calls = []

    def run(self, cmd, cwd=None, timeout=600):
        self.calls.append(cmd)
        if cmd[0] == "git":
            sub = cmd[1]
            if sub == "fetch":
                if not self.fetch_ok:
                    raise ad.CommandError(cmd, 128, "could not resolve host")
                return ""
            if sub == "rev-parse":
                return (self.head if cmd[2] == "HEAD" else self.remote) + "\n"
            if sub == "log":
                return "新功能 <b>x</b>\n"
            if sub == "merge-base":
                if not self.ancestor:
                    raise ad.CommandError(cmd, 1, "")
                return ""
            if sub == "status":
                return self.dirty
            if sub == "worktree":
                return ""
            if sub == "merge":
                if not self.merge_ok:
                    raise ad.CommandError(cmd, 128, "not possible to fast-forward")
                self.head = cmd[-1]
                return ""
            if sub == "reset":
                if not self.reset_ok:
                    raise ad.CommandError(cmd, 128, "local changes")
                self.head = cmd[-1]
                return ""
        if cmd[0] == "docker":
            if cmd[1] == "build":
                return "built"
            if cmd[1] == "run":
                if not self.tests_ok:
                    raise ad.CommandError(cmd, 1, "\n".join(f"line {i}" for i in range(100)) + "\n1 failed")
                return "290 passed"
            if cmd[1] == "image":
                return ""
            if cmd[1] == "compose":
                ok = self.compose_results.pop(0) if self.compose_results else True
                if not ok:
                    raise ad.CommandError(cmd, 1, "compose error")
                return ""
        raise AssertionError(f"沒預期的指令 {cmd}")

    def ran(self, *prefix):
        return [c for c in self.calls if c[:len(prefix)] == list(prefix)]


def make(tmp_path, server, health=(True,)):
    seq = list(health)
    return ad.Deployer(str(tmp_path), run=server.run,
                       health=lambda url, timeout: seq.pop(0) if seq else True,
                       now=lambda: "2026-12-04T14:30:00+08:00", out=lambda *a: None)


def status(tmp_path):
    with open(tmp_path / ".deploy" / "status.json", encoding="utf-8") as f:
        return json.load(f)


def log_lines(tmp_path):
    p = tmp_path / ".deploy" / "deploy-log.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_no_new_commit_does_nothing(tmp_path):
    s = FakeServer(head=NEW, remote=NEW)
    assert make(tmp_path, s).deploy() == "noop"
    assert not s.ran("docker")
    assert not (tmp_path / ".deploy" / "status.json").exists()


def test_tests_pass_then_update_and_restart(tmp_path):
    s = FakeServer()
    assert make(tmp_path, s).deploy() == "deployed"
    assert s.head == NEW
    # 先測試，才更新、才重啟
    order = [c[:2] for c in s.calls]
    assert order.index(["docker", "run"]) < order.index(["git", "merge"]) < order.index(["docker", "compose"])
    assert s.ran("docker", "compose", "up", "-d", "--build", "axis-server")
    st = status(tmp_path)
    assert st["last_deployed_commit"] == NEW
    assert st["last_deployed_at"] == "2026-12-04T14:30:00+08:00"
    assert st["last_deployed_subject"] == "新功能 <b>x</b>"
    assert st["last_failed_commit"] is None
    assert log_lines(tmp_path)[-1]["result"] == "deployed"


def test_test_image_built_from_clean_worktree_and_cleaned_up(tmp_path):
    s = FakeServer()
    make(tmp_path, s).deploy()
    add = s.ran("git", "worktree", "add")[0]
    workdir = add[4]
    assert add[-1] == NEW
    assert workdir != str(tmp_path)  # 不在正式工作樹建映像（沒有 .env）
    assert s.ran("docker", "build", "-t", ad.TEST_IMAGE, workdir)
    assert s.ran("git", "worktree", "remove", "--force", workdir)
    assert s.ran("docker", "image", "rm", ad.TEST_IMAGE)


def test_tests_fail_keeps_old_version_and_is_not_retried(tmp_path):
    s = FakeServer()
    s.tests_ok = False
    d = make(tmp_path, s)
    assert d.deploy() == "tests_failed"
    assert s.head == OLD
    assert not s.ran("git", "merge")
    assert not s.ran("docker", "compose")
    st = status(tmp_path)
    assert st["last_failed_commit"] == NEW
    assert "1 failed" in st["last_attempt"]["message"]
    assert len(st["last_attempt"]["message"]) <= ad.MESSAGE_MAX
    assert s.ran("git", "worktree", "remove")  # 失敗也要清掉暫存工作樹

    s.calls.clear()
    assert d.deploy() == "skipped_failed"
    assert not s.ran("docker")
    assert len(log_lines(tmp_path)) == 1


def test_newer_commit_after_failure_is_tried(tmp_path):
    s = FakeServer()
    s.tests_ok = False
    d = make(tmp_path, s)
    d.deploy()
    s.tests_ok = True
    s.remote = "c" * 40
    assert d.deploy() == "deployed"
    assert status(tmp_path)["last_failed_commit"] is None


def test_restart_failure_rolls_back(tmp_path):
    s = FakeServer()
    s.compose_results = [False, True]
    assert make(tmp_path, s).deploy() == "deploy_failed_rolled_back"
    assert s.head == OLD
    assert s.ran("git", "reset", "--keep", OLD)
    assert len(s.ran("docker", "compose")) == 2
    st = status(tmp_path)
    assert st["last_failed_commit"] == NEW
    assert st.get("last_deployed_commit") is None


def test_health_check_failure_rolls_back(tmp_path):
    s = FakeServer()
    assert make(tmp_path, s, health=(False, True)).deploy() == "deploy_failed_rolled_back"
    assert s.head == OLD


def test_rollback_restart_failure_is_reported(tmp_path):
    s = FakeServer()
    assert make(tmp_path, s, health=(False, False)).deploy() == "rollback_failed"
    assert s.head == OLD
    assert status(tmp_path)["last_failed_commit"] == NEW


def test_rollback_reset_refused(tmp_path):
    s = FakeServer()
    s.compose_results = [False]
    s.reset_ok = False
    assert make(tmp_path, s).deploy() == "rollback_failed"
    assert len(s.ran("docker", "compose")) == 1


def test_dirty_worktree_stops_before_tests(tmp_path):
    s = FakeServer()
    s.dirty = " M app/main.py\n"
    assert make(tmp_path, s).deploy() == "dirty_worktree"
    assert not s.ran("docker")
    assert s.head == OLD


def test_not_fast_forward_stops(tmp_path):
    s = FakeServer()
    s.ancestor = False
    assert make(tmp_path, s).deploy() == "not_fast_forward"
    assert not s.ran("docker")


def test_fetch_failure_recorded(tmp_path):
    s = FakeServer()
    s.fetch_ok = False
    assert make(tmp_path, s).deploy() == "fetch_failed"
    assert status(tmp_path)["last_attempt"]["result"] == "fetch_failed"


def test_merge_failure_does_not_restart(tmp_path):
    s = FakeServer()
    s.merge_ok = False
    assert make(tmp_path, s).deploy() == "update_failed"
    assert not s.ran("docker", "compose")


def test_dry_run_changes_nothing(tmp_path):
    s = FakeServer()
    assert make(tmp_path, s).deploy(dry_run=True) == "dry_run"
    assert not s.ran("docker")
    assert s.head == OLD
    assert not (tmp_path / ".deploy" / "status.json").exists()


def test_log_keeps_last_200_lines(tmp_path):
    d = make(tmp_path, FakeServer())
    for i in range(ad.LOG_KEEP + 5):
        d.append_log({"n": i})
    lines = log_lines(tmp_path)
    assert len(lines) == ad.LOG_KEEP
    assert lines[0]["n"] == 5


def test_exit_codes():
    assert {"noop", "deployed", "skipped_failed", "dry_run"} <= ad.OK_RESULTS
    assert not ({"tests_failed", "rollback_failed", "deploy_failed_rolled_back"} & ad.OK_RESULTS)
