"""CPU 使用率共用取樣，以及測速失敗後的重試間隔。

在子行程執行：test_devicehub_module.py 會用假的 app.utils 取代真的，同行程載入 app 會互相影響。
執行：在 repo 根目錄 `python -m pytest tests`
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SETUP = """
import shutil, threading, time
from collections import namedtuple
from types import SimpleNamespace
from app.routers import system as S

T = namedtuple("T", "user nice system idle iowait guest guest_nice")
clock = [1000.0]
cpu = [T(0, 0, 0, 0, 0, 0, 0)]
slept = []
def sleep(s):
    slept.append(s); clock[0] += s
S.time = SimpleNamespace(monotonic=lambda: clock[0], time=lambda: clock[0], sleep=sleep)
S.psutil = SimpleNamespace(cpu_times=lambda: cpu[0], sensors_temperatures=lambda: {},
                           virtual_memory=lambda: SimpleNamespace(percent=50.0))
S._cpu_state.update(at=clock[0], times=cpu[0], percent=None)
def step(seconds, **kw):
    clock[0] += seconds
    cpu[0] = cpu[0]._replace(**{k: getattr(cpu[0], k) + v for k, v in kw.items()})
"""


def run(body):
    env = {**os.environ, "AXIS_BASE_PATH": tempfile.mkdtemp(prefix="axis-test-"),
           "AXIS_JWT_SECRET": "t" * 64, "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, "-c", SETUP + body], cwd=ROOT, env=env,
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_cpu_is_average_since_last_sample_and_skips_guest_and_iowait():
    run("""
step(5, user=2, system=1, idle=6, iowait=1, guest=2)
assert S.read_cpu_percent() == 30.0, S._cpu_state
step(5, user=5, idle=5)
assert S.read_cpu_percent() == 50.0
assert slept == []
""")


def test_cpu_repeated_and_cross_thread_reads_share_one_sample():
    run("""
step(5, user=4, idle=6)
got = [S.read_cpu_percent()]
step(0.01, user=0.01)            # 緊接著再讀：舊寫法會得到 0 或 100
got.append(S.read_cpu_percent())
t = threading.Thread(target=lambda: got.append(S.read_cpu_percent())); t.start(); t.join()
assert got == [40.0, 40.0, 40.0], got
step(5, user=2, idle=8)          # 換一條新執行緒取樣，仍是真值
t = threading.Thread(target=lambda: got.append(S.read_cpu_percent())); t.start(); t.join()
assert 19 < got[-1] < 21, got
""")


def test_cpu_first_read_right_after_start_waits_for_a_real_window():
    run("""
clock[0] += 0.2
S.read_cpu_percent()
assert len(slept) == 1 and 0.7 < slept[0] < 0.9, slept
""")


def test_metrics_cpu_matches_estimated_temperature():
    run("""
S.get_dir_size = lambda p: 0
S.shutil = SimpleNamespace(disk_usage=lambda p: SimpleNamespace(total=100, used=10))
S.SPEEDTEST_STATE["running"] = True
step(5, user=5, idle=5)
m = S.get_metrics({})
assert m["cpu_percent"] == 50.0, m
assert m["sys_disk"]["temp"] == 48, m   # 30 + 50*0.4 - 2
""")


def test_overview_never_starts_a_speedtest_by_itself():
    """T-20261225-09：總覽每 5 秒讀一次，不再每 5 分鐘自動測速（每小時約 500 MB、連 speed.cloudflare.com）。"""
    run("""
S.get_dir_size = lambda p: 0
S.shutil = SimpleNamespace(disk_usage=lambda p: SimpleNamespace(total=100, used=10))
tries = []
S.measure_bandwidth = lambda: tries.append(clock[0]) or (1.0, 1.0)
class Now:                                # 立刻在原地執行，不開背景執行緒
    def __init__(self, target, daemon=None): self.target = target
    def start(self): self.target()
S.threading = SimpleNamespace(Thread=Now)
for _ in range(120):                      # 10 分鐘內每 5 秒一次
    m = S.get_metrics({}); clock[0] += 5
assert tries == [], tries
assert m["bandwidth"]["down"] == "尚未測速" and m["bandwidth"]["running"] is False, m
""")


def test_admin_speedtest_runs_once_per_minute_and_keeps_failures_quiet():
    run("""
tries = []
def boom():
    tries.append(clock[0]); raise RuntimeError("403")
S.measure_bandwidth = boom
class Now:
    def __init__(self, target, daemon=None): self.target = target
    def start(self): self.target()
S.threading = SimpleNamespace(Thread=Now)
r = S.start_speedtest({"role": "admin"})
assert r["started"] is True and len(tries) == 1, (r, tries)
assert r["bandwidth"]["down"] == "尚未測速", r   # 失敗不顯示 0.00
clock[0] += 30
assert S.start_speedtest({"role": "admin"})["started"] is False and len(tries) == 1   # 連按不重測
clock[0] += 31
S.measure_bandwidth = lambda: (300.0, 200.0)
r = S.start_speedtest({"role": "admin"})
assert r["started"] is True and r["bandwidth"]["down"] == "300.00 Mbps", r
assert S.SPEEDTEST_STATE["running"] is False
""")


def test_speedtest_endpoint_is_admin_only():
    run("""
from fastapi import HTTPException
from app.utils import require_admin
from app.routers.system import router
route = next(r for r in router.routes if getattr(r, "path", "") == "/api/system/speedtest")
assert "POST" in route.methods
assert any(d.call is require_admin for d in route.dependant.dependencies), "只有管理員能觸發測速"
try:
    require_admin({"role": "Member"})
    raise AssertionError("member allowed")
except HTTPException as e:
    assert e.status_code == 403
""")


HTTP = """
sent = []
S.time.perf_counter = lambda: clock[0]
class Resp:
    def __init__(self, size=0, status=200, short=False): self.size, self.status, self.short = size, status, short
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def raise_for_status(self):
        if self.status != 200: raise RuntimeError(self.status)
    def iter_content(self, n):
        clock[0] += self.size * 8 / (DOWN * 1e6)
        yield bytes(self.size - (1 if self.short else 0))
class Session:
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def get(self, url, params, stream, timeout):
        sent.append(("down", params["bytes"])); return Resp(params["bytes"], STATUS, SHORT)
    def post(self, url, data, timeout):
        sent.append(("up", len(data))); clock[0] += len(data) * 8 / (UP * 1e6); return Resp(status=UP_STATUS)
S.requests = SimpleNamespace(Session=Session)
DOWN, UP, STATUS, UP_STATUS, SHORT = 300, 200, 200, 200, False
"""


def test_speedtest_reports_mbps():
    run(HTTP + """
S.perform_speedtest()
assert (S.SPEEDTEST_STATE["down_mbps"], S.SPEEDTEST_STATE["up_mbps"]) == (300.0, 200.0), S.SPEEDTEST_STATE
assert S.SPEEDTEST_STATE["last_check"] > 0
assert sent == [("down", 1_000_000), ("down", 10_000_000), ("up", 1_000_000)] + [("up", 10_000_000)] * 3, sent
""")


def test_speedtest_on_slow_line_stops_after_small_transfer():
    run(HTTP + """
DOWN, UP = 4, 2
assert S.measure_bandwidth() == (4.0, 2.0)
assert sent == [("down", 1_000_000), ("up", 1_000_000)], sent
""")


def test_speedtest_failure_keeps_last_good_result():
    run(HTTP + """
S.perform_speedtest()
good = dict(S.SPEEDTEST_STATE)
for change in ({"STATUS": 403}, {"UP_STATUS": 429}, {"SHORT": True}):
    globals().update(DOWN=50, STATUS=200, UP_STATUS=200, SHORT=False); globals().update(change)
    S.perform_speedtest()
    now = S.SPEEDTEST_STATE
    assert [now[k] for k in ("down_mbps", "up_mbps", "last_check")] == [good[k] for k in ("down_mbps", "up_mbps", "last_check")], change
    assert now["running"] is False and now["last_try"] > good["last_try"]
""")
