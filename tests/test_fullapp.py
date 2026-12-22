"""在獨立的子行程跑 tests/fullapp（要載入整個 app 的測試）。"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_fullapp_suite(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "AXIS_"))}
    env.update(AXIS_FULLAPP="1", AXIS_BASE_PATH=str(tmp_path), PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/fullapp"],
                       cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=600)
    assert r.returncode == 0, r.stdout[-6000:] + r.stderr[-2000:]
