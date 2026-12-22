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


def test_failed_speedtest_waits_before_retrying():
    run("""
S.get_dir_size = lambda p: 0
S.shutil = SimpleNamespace(disk_usage=lambda p: SimpleNamespace(total=100, used=10))
tries = []
def boom():
    tries.append(clock[0]); raise RuntimeError("403")
S.speedtest = SimpleNamespace(Speedtest=boom)
class Now:                                # 立刻在原地執行，不開背景執行緒
    def __init__(self, target, daemon=None): self.target = target
    def start(self): self.target()
S.threading = SimpleNamespace(Thread=Now)
for _ in range(60):                       # 5 分鐘內每 5 秒一次
    m = S.get_metrics({}); clock[0] += 5
assert len(tries) == 1, tries
assert m["bandwidth"]["down"] == "測速中...", m   # 沒有成功過就不顯示 0.00
clock[0] += 5
S.get_metrics({})
assert len(tries) == 2, tries
assert S.SPEEDTEST_STATE["running"] is False
""")
