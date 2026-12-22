"""室溫離線判斷與系統紀錄時區。

在子行程執行：test_devicehub_module.py 會用假的 app.utils 取代真的，同行程載入 app 會互相影響；
時區也要在行程啟動前用 TZ 設定。
執行：在 repo 根目錄 `python -m pytest tests`
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SETUP = """
from datetime import datetime
from types import SimpleNamespace as N
from app.routers import system as S
S.BLYNK_TOKEN = "secret-token"
asked = []
def blynk(**answers):
    def get(url, timeout):
        key = "v1" if "&v1" in url else "v2" if "&v2" in url else "hw"
        asked.append(key)
        a = answers[key]
        if isinstance(a, Exception): raise a
        return N(status_code=a[0], text=a[1])
    S.requests = N(get=get)
"""


def run(body, tz="UTC0"):
    env = {**os.environ, "AXIS_BASE_PATH": tempfile.mkdtemp(prefix="axis-test-"), "TZ": tz,
           "AXIS_JWT_SECRET": "t" * 64, "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, "-c", SETUP + body], cwd=ROOT, env=env,
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def test_room_sensor_states():
    out = run("""
none = {"temp": None, "humid": None}
blynk(hw=(200, "true"), v1=(200, "26.1"), v2=(200, '["70.2"]'))
assert S.read_blynk() == {"temp": 26.1, "humid": 70.2, "status": "ok"}
asked.clear()
blynk(hw=(200, "false"), v1=(200, "26.1"), v2=(200, "70.2"))      # 離線：雲端仍回最後的舊值
assert S.read_blynk() == {**none, "status": "offline"} and asked == ["hw"], asked
blynk(hw=(200, "true"), v1=(500, "x"), v2=(200, "70.2"))
assert S.read_blynk() == {**none, "status": "error"}
blynk(hw=(200, "true"), v1=(200, ""), v2=(200, "70.2"))
assert S.read_blynk() == {**none, "status": "error"}
blynk(hw=OSError("https://blynk.cloud/x?token=secret-token"))
assert S.read_blynk() == {**none, "status": "error"}
""")
    assert "secret-token" not in out


def test_logs_show_local_time():
    run("""
row = N(timestamp=datetime(2026, 12, 22, 13, 5, 9), username="demo", action="SYSTEM: x")
class Q:
    def order_by(self, *a): return self
    def limit(self, n): return self
    def all(self): return [row]
db = N(query=lambda m: Q())
assert S.get_logs(user={"role": "Administrator"}, db=db) == ["[21:05:09] [demo] SYSTEM: x"]
""", tz="CST-8")
