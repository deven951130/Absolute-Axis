"""頁面網址：/virtual 可直接開；拼錯的舊網址 /virtal 轉址過去；選單連結都指到存在的頁面。

其他測試會在 sys.modules 換掉 app.* 模組，所以這裡在獨立的子行程載入 app.main。
"""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = (ROOT / "static" / "index.html").read_text(encoding="utf-8")

CHECK = r'''
import sys
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)
r = client.get("/virtal", follow_redirects=False)
assert (r.status_code, r.headers["location"]) == (301, "/virtual"), r.status_code
for path in sys.argv[1:]:
    r = client.get(path, follow_redirects=False)
    assert r.status_code == 200 and "main-content" in r.text, path
print("ok")
'''


def test_nav_links_open_directly_and_old_virtual_url_redirects(tmp_path):
    hrefs = sorted(set(re.findall(r'<a class="(?:nav-row|tab|brand)" href="([^"]+)"', INDEX)))
    assert len(hrefs) == 16 and "/virtual" in hrefs
    (tmp_path / "static").mkdir()
    (tmp_path / "static" / "index.html").write_text(INDEX, encoding="utf-8")
    env = {**os.environ, "AXIS_BASE_PATH": str(tmp_path)}
    r = subprocess.run([sys.executable, "-c", CHECK, *hrefs], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stderr
