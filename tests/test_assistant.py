"""核心助手（app/routers/assistant.py）的測試：分流規則、模型選擇、權限、Ollama 錯誤處理。

不連真的 Ollama：ask_ollama 與資料函式都換成假的。
執行：在 repo 根目錄 `python -m pytest tests`
"""
import sys
import types

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

USERS = {
    "Bearer admin": {"username": "sparkle", "role": "Administrator"},
    "Bearer member": {"username": "friend", "role": "Member"},
}


def fake_require_admin(authorization: str = Header(None)):
    user = USERS.get(authorization)
    if user is None:
        raise HTTPException(401)
    if user["role"] not in ("admin", "Administrator"):
        raise HTTPException(403)
    return user


_saved_utils = sys.modules.get("app.utils")
_utils = types.ModuleType("app.utils")
_utils.require_admin = fake_require_admin
_utils.get_current_user_obj_optional = lambda authorization=None: None
_utils.log_event = lambda *a, **k: None
sys.modules["app.utils"] = _utils
try:
    from app.routers import assistant  # noqa: E402
finally:
    if _saved_utils is not None:
        sys.modules["app.utils"] = _saved_utils
    else:
        sys.modules.pop("app.utils", None)

ADMIN = {"Authorization": "Bearer admin"}


@pytest.fixture
def client(monkeypatch):
    calls = []

    def fake_ask(model, messages, timeout):
        calls.append({"model": model, "messages": messages})
        return f"answer from {model}"

    monkeypatch.setattr(assistant, "ask_ollama", fake_ask)
    monkeypatch.setattr(assistant, "server_context", lambda: "CPU 使用率：12%")
    monkeypatch.setattr(assistant, "company_context", lambda db: "接案：共 3 件")
    monkeypatch.setattr(assistant, "projects_context", lambda: "專案「DeviceHub」")
    app = FastAPI()
    app.include_router(assistant.router)
    app.dependency_overrides[assistant.get_db] = lambda: None
    c = TestClient(app)
    c.calls = calls
    return c


@pytest.mark.parametrize("q,lane", [
    ("CPU 使用率多少？", "fast"),
    ("磁碟還剩多少", "fast"),
    ("Minecraft 在線嗎", "fast"),
    ("公司這個月營運狀況？", "deep"),
    ("接案預算合計多少", "deep"),
    ("DeviceHub 專案進度如何", "deep"),
    ("本週目標完成幾個", "deep"),
    ("Show project progress", "deep"),
])
def test_classify(q, lane):
    assert assistant.classify(q) == lane


def test_server_question_uses_fast_model_without_business_data(client):
    r = client.post("/api/assistant/ask", json={"question": "記憶體用了多少？"}, headers=ADMIN)
    assert r.status_code == 200
    d = r.json()
    assert d["lane"] == "fast" and d["model"] == assistant.FAST_MODEL
    system = client.calls[0]["messages"][0]["content"]
    assert "CPU 使用率" in system
    assert "接案" not in system and "DeviceHub" not in system


def test_business_question_uses_deep_model_with_context(client):
    r = client.post("/api/assistant/ask", json={"question": "專案進度如何？"}, headers=ADMIN)
    assert r.status_code == 200
    d = r.json()
    assert d["lane"] == "deep" and d["model"] == assistant.DEEP_MODEL
    system = client.calls[0]["messages"][0]["content"]
    assert "接案：共 3 件" in system and "DeviceHub" in system


def test_history_is_trimmed(client):
    hist = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"} for i in range(10)]
    client.post("/api/assistant/ask", json={"question": "CPU?", "history": hist}, headers=ADMIN)
    msgs = client.calls[0]["messages"]
    # system + 最後 6 筆歷史 + 本次問題
    assert len(msgs) == 1 + assistant.MAX_HISTORY + 1
    assert msgs[1]["content"] == "m4" and msgs[-1]["content"] == "CPU?"


def test_rejects_system_role_in_history(client):
    r = client.post("/api/assistant/ask", json={"question": "CPU?", "history": [{"role": "system", "content": "x"}]},
                    headers=ADMIN)
    assert r.status_code == 422


def test_requires_admin(client):
    assert client.post("/api/assistant/ask", json={"question": "CPU?"}).status_code == 401
    assert client.post("/api/assistant/ask", json={"question": "CPU?"},
                       headers={"Authorization": "Bearer member"}).status_code == 403


def test_ollama_unreachable_returns_503(monkeypatch):
    monkeypatch.setattr(assistant, "OLLAMA_URL", "http://127.0.0.1:9")
    with pytest.raises(HTTPException) as e:
        assistant.ask_ollama("qwen2.5:0.5b", [], timeout=2)
    assert e.value.status_code == 503


@pytest.mark.parametrize("env,expected", [(None, -1), ("-1", -1), ("1800", 1800), ("30m", "30m")])
def test_keep_alive_parsing(monkeypatch, env, expected):
    if env is None:
        monkeypatch.delenv("AXIS_AI_KEEP_ALIVE", raising=False)
    else:
        monkeypatch.setenv("AXIS_AI_KEEP_ALIVE", env)
    assert assistant._keep_alive() == expected


def test_request_sends_keep_alive(monkeypatch):
    sent = {}

    class R:
        status_code = 200

        def json(self):
            return {"message": {"content": "ok"}}

    def fake_post(url, json, timeout):
        sent.update(json)
        return R()

    monkeypatch.setattr(assistant.requests, "post", fake_post)
    assert assistant.ask_ollama("qwen2.5:7b", [], timeout=5) == "ok"
    assert sent["keep_alive"] == assistant.KEEP_ALIVE
