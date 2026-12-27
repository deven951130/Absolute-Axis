"""整站測試：直接執行 `AXIS_FULLAPP=1 python -m pytest tests/fullapp`；一般的 `pytest tests` 由 test_fullapp.py 在子行程跑。"""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
collect_ignore_glob = [] if os.getenv("AXIS_FULLAPP") else ["test_*.py"]
