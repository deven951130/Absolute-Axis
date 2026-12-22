"""安全性修正：API 文件頁不公開、回應帶基本安全標頭。

其他測試會在 sys.modules 換掉 app.* 模組，所以這裡在獨立的子行程載入 app.main。
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CHECK = r'''
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)
for path in ("/docs", "/redoc", "/openapi.json"):
    assert client.get(path).status_code == 404, path
r = client.get("/docs")
assert r.headers["X-Content-Type-Options"] == "nosniff"
assert r.headers["X-Frame-Options"] == "SAMEORIGIN"
assert r.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
print("ok")
'''


def test_docs_hidden_and_security_headers(tmp_path):
    (tmp_path / "static").mkdir()
    env = {**os.environ, "AXIS_BASE_PATH": str(tmp_path)}
    r = subprocess.run([sys.executable, "-c", CHECK], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    assert r.stdout.strip().endswith("ok")
