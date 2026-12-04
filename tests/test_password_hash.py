"""密碼雜湊（app/utils.py get_password_hash / verify_password）。

不依賴 passlib；bcrypt 3.2.0 與 4.x／5.x 都要能通過。
執行：在 repo 根目錄 `python -m pytest tests`
"""
import os
import tempfile

os.environ.setdefault("AXIS_BASE_PATH", tempfile.mkdtemp(prefix="axis-test-"))
os.environ.setdefault("AXIS_JWT_SECRET", "t" * 64)

import importlib.util  # noqa: E402
from pathlib import Path  # noqa: E402

import bcrypt  # noqa: E402
import pytest  # noqa: E402

# 有些測試檔（例如 test_devicehub_module.py）會把 sys.modules["app.utils"] 換成假模組且不還原，
# 這裡直接從檔案載入真正的 app/utils.py，不受收集順序影響。
_spec = importlib.util.spec_from_file_location(
    "axis_real_utils_for_password_test", Path(__file__).resolve().parents[1] / "app" / "utils.py")
_real_utils = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_real_utils)
get_password_hash = _real_utils.get_password_hash
verify_password = _real_utils.verify_password


def test_roundtrip():
    h = get_password_hash("initial-pass-123")
    assert h.startswith("$2b$")
    assert verify_password("initial-pass-123", h)
    assert not verify_password("wrong-pass", h)


def test_long_unicode_password_over_72_bytes():
    # 30 個中文字 = 90 bytes；bcrypt 5 直接傳會丟 ValueError，這裡不能丟錯
    pw = "密" * 30
    h = get_password_hash(pw)
    assert verify_password(pw, h)
    # bcrypt 只看前 72 bytes：前 72 bytes 相同的密碼視為相同（與舊 passlib 行為一致）
    assert verify_password(pw + "後面不同", h)


def test_existing_hash_from_old_passlib_format_still_verifies():
    # 舊版用 passlib 產生的雜湊就是標準 $2b$ bcrypt 字串（密碼先截到 72 bytes）
    old = bcrypt.hashpw("sparkle-old-pass".encode(), bcrypt.gensalt(rounds=4)).decode()
    assert verify_password("sparkle-old-pass", old)


def test_existing_hash_of_long_password_still_verifies():
    pw = "あ" * 40  # 120 bytes
    old = bcrypt.hashpw(pw.encode()[:72], bcrypt.gensalt(rounds=4)).decode()
    assert verify_password(pw, old)


@pytest.mark.parametrize("bad", ["x", "", "not-a-bcrypt-hash", None])
def test_malformed_hash_is_false_not_error(bad):
    assert verify_password("anything", bad) is False
