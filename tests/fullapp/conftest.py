"""整站測試：直接執行 `AXIS_FULLAPP=1 python -m pytest tests/fullapp`；一般的 `pytest tests` 由 test_fullapp.py 在子行程跑。"""
import os
import sys
import tempfile

# 要在任何測試匯入 app 之前設好：資料庫與檔案都寫到暫存資料夾
if os.getenv("AXIS_FULLAPP"):
    if os.getenv("PYTEST_XDIST_WORKER") or not os.getenv("AXIS_BASE_PATH"):  # 平行執行時每個 worker 各用一個資料庫
        os.environ["AXIS_BASE_PATH"] = tempfile.mkdtemp(prefix="axis-test-")
    os.environ["AXIS_SCHEDULER"] = "0"  # 背景排程由測試自己呼叫
    os.environ.setdefault("AXIS_JWT_SECRET", "t" * 64)
    os.makedirs(os.path.join(os.environ["AXIS_BASE_PATH"], "static"), exist_ok=True)

sys.path.insert(0, os.path.dirname(__file__))
collect_ignore_glob = [] if os.getenv("AXIS_FULLAPP") else ["test_*.py"]
