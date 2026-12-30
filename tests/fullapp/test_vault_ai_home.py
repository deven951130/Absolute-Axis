"""密碼庫（只存密文）、AI 文件（模擬 Ollama）、家用儀表板。"""
import base64
import io
import time
import zipfile

import pytest
from app.routers.auth import _login_failures
from axkit import client, new_user, put

from app.database import SessionLocal, VaultBlob
from app.routers import ai_docs, assistant

NAME, ADMIN = new_user("Administrator", quota=50 * 1024 * 1024)
MEMBER_NAME, MEMBER = new_user()


def b64(n):
    return base64.b64encode(b"x" * n).decode()


def blob(base, **kw):
    return {"base_version": base, "iterations": 600000, "salt": b64(16), "iv": b64(12), "ct": b64(64), **kw}


@pytest.fixture()
def opened():
    keys = ("vault", "ai_docs", "home_board")
    for k in keys:
        assert client.post(f"/api/features/{k}", json={"access": "member"}, headers=ADMIN).status_code == 200
    yield
    for k in keys:
        client.post(f"/api/features/{k}", json={"access": "admin"}, headers=ADMIN)


def test_default_admin_only():
    for m, url, body in (("get", "/api/vault", None), ("put", "/api/vault", blob(0)), ("post", "/api/vault/reset", {"confirm": "x"}), ("get", "/api/home", None), ("post", "/api/home/items", {"kind": "shop", "text": "a"}),
                         ("delete", "/api/home/items/1", None), ("post", "/api/ai-docs", {"path": "a.txt", "action": "summary"}), ("get", "/api/ai-docs/x", None)):
        kw = {"json": body} if body else {}
        assert getattr(client, m)(url, headers=MEMBER, **kw).status_code == 403, url
        assert getattr(client, m)(url, **kw).status_code == 401, url


# ---------- 密碼庫 ----------
def test_vault_versions_conflict_and_rekey(opened):
    assert client.get("/api/vault", headers=ADMIN).json() == {"version": 0}
    for i in range(12):
        assert client.put("/api/vault", json=blob(i), headers=ADMIN).json()["version"] == i + 1
    assert client.put("/api/vault", json=blob(3), headers=ADMIN).status_code == 409
    db = SessionLocal()
    count = lambda: db.query(VaultBlob).filter(VaultBlob.username == NAME).count()
    assert count() == 10
    assert client.get("/api/vault", headers=MEMBER).json() == {"version": 0}     # 看不到別人的
    client.put("/api/vault", json=blob(12, rekey=True), headers=ADMIN)
    db.expire_all()
    assert count() == 1
    assert client.post("/api/vault/reset", json={"confirm": "好", "password": "test-pass-1"}, headers=ADMIN).status_code == 400
    # 只有登入憑證、沒有網站密碼的人清不掉（品管 12-25 #62 中）
    assert client.post("/api/vault/reset", json={"confirm": "清空密碼庫"}, headers=ADMIN).status_code == 400
    assert client.post("/api/vault/reset", json={"confirm": "清空密碼庫", "password": "wrong-pass"}, headers=ADMIN).status_code == 400
    _login_failures.clear()
    db.expire_all()
    assert count() == 1
    assert client.post("/api/vault/reset", json={"confirm": "清空密碼庫", "password": "test-pass-1"}, headers=ADMIN).status_code == 200
    db.expire_all()
    assert count() == 0
    db.close()


@pytest.mark.parametrize("bad", [{"iterations": 1000}, {"salt": "短"}, {"iv": b64(3)}, {"ct": "<script>alert(1)</script>xxxxxxxxxx"}])
def test_vault_rejects_weak_or_malformed(bad):
    assert client.put("/api/vault", json=blob(0, **bad), headers=ADMIN).status_code == 422


# ---------- 家用儀表板 ----------
def test_home_board(opened):
    got = client.get("/api/home", headers=ADMIN).json()
    assert "alerts" in got and "backup_hours" in got and got["room"] is None
    assert "alerts" not in client.get("/api/home", headers=MEMBER).json()        # 主機狀態只給管理員
    shop = client.post("/api/home/items", json={"kind": "shop", "text": " 牛奶 "}, headers=ADMIN).json()["id"]
    note = client.post("/api/home/items", json={"kind": "note", "text": "晚點回家"}, headers=ADMIN).json()["id"]
    assert client.post("/api/home/items", json={"kind": "note", "text": "  "}, headers=ADMIN).status_code == 400
    assert client.post(f"/api/home/items/{shop}", json={"done": True}, headers=MEMBER).status_code == 200
    board = client.get("/api/home", headers=MEMBER).json()
    assert board["shop"][0]["text"] == "牛奶" and board["shop"][0]["done"] and not board["notes"][0]["mine"]
    assert client.delete(f"/api/home/items/{note}", headers=MEMBER).status_code == 403
    assert client.delete(f"/api/home/items/{shop}", headers=MEMBER).status_code == 200
    assert client.delete(f"/api/home/items/{note}", headers=ADMIN).status_code == 200


# ---------- AI 文件 ----------
def docx(*paras, head=""):
    b = io.BytesIO()
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("word/document.xml", f'<?xml version="1.0"?>{head}<w:document xmlns:w="{ns}"><w:body>' + "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paras) + "</w:body></w:document>")
    return b.getvalue()


def pdf(text):
    s = f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode()
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>", b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
            b"<</Length %d>>stream\n%s\nendstream" % (len(s), s), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, at = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        at.append(len(out))
        out += b"%d 0 obj%s\nendobj\n" % (i, o)
    x = len(out)
    return out + b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % a for a in at) + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % x


@pytest.fixture()
def model(monkeypatch):
    calls = []

    def fake(_model, messages, _timeout, tools=None):
        assert tools is None                                       # 文件內容不能觸發任何工具
        calls.append(messages)
        return {"content": f"回答{len(calls)}"}
    monkeypatch.setattr(assistant, "ask_ollama", fake)
    monkeypatch.setattr(assistant, "RATE_PER_MIN", 0)
    return calls


def run(body, head=ADMIN):
    r = client.post("/api/ai-docs", json=body, headers=head)
    assert r.status_code == 200, r.text
    for _ in range(100):
        job = client.get(f"/api/ai-docs/{r.json()['id']}", headers=head).json()
        if job["status"] not in ("wait", "run"):
            return dict(job, id=r.json()["id"])
        time.sleep(0.03)
    raise AssertionError(job)


def test_ai_reads_formats(model):
    for name, data, word in (("a.docx", docx("第一段", "合約金額"), "合約金額"), ("b.pdf", pdf("Hello invoice"), "Hello invoice"), ("c.txt", "繁體內容".encode("big5"), "繁體內容")):
        put(NAME, name, data)
        job = run({"path": name, "action": "summary"})
        assert job["status"] == "done" and word in model[-1][1]["content"], name
    for name, data, why in (("bad.pdf", b"xx", "讀不出"), ("bomb.docx", docx("a", head="<!DOCTYPE x [<!ENTITY a 'b'>]>"), "格式不正確"), ("blank.txt", b" ", "沒有文字")):
        put(NAME, name, data)
        job = run({"path": name, "action": "summary"})
        assert job["status"] == "failed" and why in job["message"]
    put(NAME, "x.exe", b"0")
    assert client.post("/api/ai-docs", json={"path": "x.exe", "action": "summary"}, headers=ADMIN).status_code == 400
    assert client.post("/api/ai-docs", json={"path": "../x", "action": "summary"}, headers=ADMIN).status_code in (403, 404)


def test_ai_long_summary_translate_ask(model, opened):
    put(NAME, "long.txt", ("無關的內容。" * 240 + "\n") * 14 + "倉庫密碼鎖的電池每年三月更換。\n" + "其他事項。" * 300)
    job = run({"path": "long.txt", "action": "summary"})
    assert job["cut"] and job["total"] == ai_docs.MAX_CHUNKS + 1 == len(model)
    model.clear()
    job = run({"path": "long.txt", "action": "translate", "lang": "en"})
    assert "英文" in model[0][0]["content"] and job["answer"].count("回答") == ai_docs.MAX_CHUNKS
    model.clear()
    job = run({"path": "long.txt", "action": "ask", "question": "倉庫的電池什麼時候更換？"})
    assert len(model) == 1 and "每年三月更換" in model[0][1]["content"] and job["sources"] and not job["cut"]
    assert client.get(f"/api/ai-docs/{job['id']}", headers=MEMBER).status_code == 404      # 別人的結果看不到
    assert client.post("/api/ai-docs", json={"path": "long.txt", "action": "ask"}, headers=ADMIN).status_code == 400


def test_ai_one_job_at_a_time_and_cancel(monkeypatch, model):
    def slow(*a, **k):
        time.sleep(0.3)
        return {"content": "x"}
    monkeypatch.setattr(assistant, "ask_ollama", slow)
    put(NAME, "s.txt", "內容。" * 2000)
    jid = client.post("/api/ai-docs", json={"path": "s.txt", "action": "summary"}, headers=ADMIN).json()["id"]
    assert client.post("/api/ai-docs", json={"path": "s.txt", "action": "summary"}, headers=ADMIN).status_code == 409
    client.post(f"/api/ai-docs/{jid}/cancel", headers=ADMIN)
    time.sleep(0.8)
    assert client.get(f"/api/ai-docs/{jid}", headers=ADMIN).json()["status"] == "cancelled"
