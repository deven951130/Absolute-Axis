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


def fake_optional(authorization: str = Header(None)):
    return USERS.get(authorization)


# 和 tests/test_goals.py 的替身行為一致：goals 模組只會被匯入一次，誰先匯入都不能影響另一邊的測試
_utils.get_current_user_obj_optional = fake_optional
_utils.log_event = lambda *a, **k: None
sys.modules["app.utils"] = _utils
try:
    from app.routers import assistant  # noqa: E402
    from app.routers import goals  # noqa: E402  （execute 會呼叫 goals 的函式）
finally:
    if _saved_utils is not None:
        sys.modules["app.utils"] = _saved_utils
    else:
        sys.modules.pop("app.utils", None)

ADMIN = {"Authorization": "Bearer admin"}


@pytest.fixture
def client(monkeypatch):
    calls = []

    def fake_ask(model, messages, timeout, tools=None):
        calls.append({"model": model, "messages": messages, "tools": tools})
        return c.reply if c.reply is not None else {"content": f"answer from {model}"}

    monkeypatch.setattr(assistant, "ask_ollama", fake_ask)
    monkeypatch.setattr(assistant, "server_context", lambda: "CPU 使用率：12%")
    monkeypatch.setattr(assistant, "company_context", lambda db: "接案：共 3 件")
    monkeypatch.setattr(assistant, "projects_context", lambda: "專案「DeviceHub」")
    app = FastAPI()
    app.include_router(assistant.router)
    app.dependency_overrides[assistant.get_db] = lambda: None
    c = TestClient(app)
    c.calls = calls
    c.reply = None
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
    assert assistant.ask_ollama("qwen2.5:7b", [], timeout=5)["content"] == "ok"
    assert sent["keep_alive"] == assistant.KEEP_ALIVE


# ----------------- 目標操作：提議 → 確認 → 執行 -----------------
@pytest.fixture
def goals_file(tmp_path, monkeypatch):
    import json
    from datetime import date
    y, w, _ = date.today().isocalendar()
    data = {"projects": [
        {"id": "p1", "name": "DeviceHub", "status": "active",
         "weekly_goals": {f"{y}-W{w:02d}": [{"id": "g1", "text": "ESP32 韌體 OTA", "done": False}]},
         "daily_goals": {}, "progress_log": []},
        {"id": "p2", "name": "finance-app", "status": "active", "weekly_goals": {}, "daily_goals": {}, "progress_log": []},
    ], "last_sync": None}
    f = tmp_path / "goals.json"
    f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(goals, "GOALS_FILE", str(f))
    return f


def _tool(name, **args):
    return {"function": {"name": name, "arguments": args}}


def test_deep_lane_offers_tools_fast_lane_does_not(client, goals_file):
    client.post("/api/assistant/ask", json={"question": "CPU?"}, headers=ADMIN)
    client.post("/api/assistant/ask", json={"question": "專案進度？"}, headers=ADMIN)
    assert client.calls[0]["tools"] is None
    assert {t["function"]["name"] for t in client.calls[1]["tools"]} == {"add_goal", "set_goal_done"}


def test_tool_call_becomes_proposal_without_writing(client, goals_file):
    before = goals_file.read_text(encoding="utf-8")
    client.reply = {"content": "", "tool_calls": [_tool("add_goal", project="devicehub", kind="weekly", text="寫 OTA 測試")]}
    d = client.post("/api/assistant/ask", json={"question": "幫 DeviceHub 加本週目標：寫 OTA 測試"}, headers=ADMIN).json()
    assert len(d["actions"]) == 1
    a = d["actions"][0]
    assert a["type"] == "add_goal" and a["project_id"] == "p1" and a["text"] == "寫 OTA 測試"
    assert "確認執行" in d["answer"]
    assert goals_file.read_text(encoding="utf-8") == before  # 只是提議，還沒寫入


def test_unknown_project_is_reported(client, goals_file):
    client.reply = {"content": "", "tool_calls": [_tool("add_goal", project="不存在", kind="weekly", text="x")]}
    d = client.post("/api/assistant/ask", json={"question": "加目標"}, headers=ADMIN).json()
    assert d["actions"] == [] and "找不到專案" in d["answer"]


def test_set_goal_done_resolves_goal_id(client, goals_file):
    client.reply = {"content": "", "tool_calls": [_tool("set_goal_done", project="DeviceHub", goal="OTA")]}
    d = client.post("/api/assistant/ask", json={"question": "OTA 目標完成了"}, headers=ADMIN).json()
    assert d["actions"][0]["goal_id"] == "g1" and d["actions"][0]["done"] is True


def test_false_claim_gets_warning(client, goals_file):
    client.reply = {"content": "好的，已經貼上本週目標。"}
    d = client.post("/api/assistant/ask", json={"question": "幫我貼上週目標"}, headers=ADMIN).json()
    assert d["actions"] == [] and assistant.CLAIM_NOTICE.strip() in d["answer"]


def test_execute_writes_goals(client, goals_file):
    import json
    r = client.post("/api/assistant/execute", headers=ADMIN, json={"actions": [
        {"type": "add_goal", "project_id": "p2", "kind": "weekly", "key": "2026-W49", "text": "記帳匯出 CSV"},
        {"type": "set_goal_done", "project_id": "p1", "goal_id": "g1", "done": True},
    ]})
    assert r.status_code == 200
    assert all(x["ok"] for x in r.json()["results"])
    data = json.loads(goals_file.read_text(encoding="utf-8"))
    p1, p2 = data["projects"]
    assert p2["weekly_goals"]["2026-W49"][0]["text"] == "記帳匯出 CSV"
    assert next(iter(p1["weekly_goals"].values()))[0]["done"] is True


def test_execute_reports_bad_key_and_requires_admin(client, goals_file):
    r = client.post("/api/assistant/execute", headers=ADMIN, json={"actions": [
        {"type": "add_goal", "project_id": "p2", "kind": "weekly", "key": "bad", "text": "x"}]})
    assert r.json()["results"][0]["ok"] is False
    assert client.post("/api/assistant/execute", json={"actions": [
        {"type": "add_goal", "project_id": "p2", "kind": "weekly", "key": "2026-W49", "text": "x"}]},
        headers={"Authorization": "Bearer member"}).status_code == 403


def test_when_is_resolved_by_server():
    from datetime import date, timedelta
    today = date.today()
    wk = lambda d: f"{d.isocalendar()[0]}-W{d.isocalendar()[1]:02d}"
    assert assistant._resolve_when("weekly", "") == wk(today)
    assert assistant._resolve_when("weekly", "this_week") == wk(today)
    assert assistant._resolve_when("weekly", "next_week") == wk(today + timedelta(days=7))
    assert assistant._resolve_when("weekly", "last_week") == wk(today - timedelta(days=7))
    assert assistant._resolve_when("daily", "today") == today.isoformat()
    assert assistant._resolve_when("daily", "tomorrow") == (today + timedelta(days=1)).isoformat()


def test_model_supplied_week_key_is_ignored(client, goals_file):
    from datetime import date
    y, w, _ = date.today().isocalendar()
    client.reply = {"content": "", "tool_calls": [_tool("add_goal", project="DeviceHub", kind="weekly", text="x", key="2099-W01")]}
    d = client.post("/api/assistant/ask", json={"question": "加本週目標 x"}, headers=ADMIN).json()
    assert d["actions"][0]["key"] == f"{y}-W{w:02d}"


# ----------------- T-20261128-13 補缺口：分流、改問大模型、限流、資料中心 -----------------
@pytest.fixture(autouse=True)
def _reset_rate(monkeypatch):
    monkeypatch.setattr(assistant, "_RATE_LOG", {})


@pytest.mark.parametrize("q,lane", [
    ("你好", "deep"),                      # 判斷不了 → 主模型
    ("幫我想一句標語", "deep"),
    ("伺服器開機多久了", "fast"),
    ("收件匣還有幾項待決？", "deep"),
    ("本週週目標是什麼", "deep"),
])
def test_classify_unknown_goes_deep(q, lane):
    assert assistant.classify(q) == lane


@pytest.mark.parametrize("ans,unsure", [
    ("", True), ("我不知道。", True), ("資料中沒有提供這項資訊", True), ("I don't know", True),
    ("CPU 使用率 12%", False),
])
def test_fast_answer_unsure(ans, unsure):
    assert assistant.fast_answer_unsure(ans) is unsure


def test_fast_unsure_escalates_to_deep(client, monkeypatch):
    replies = iter([{"content": "我不知道"}, {"content": "大模型的答案"}])

    def fake_ask(model, messages, timeout, tools=None):
        client.calls.append({"model": model, "messages": messages, "tools": tools})
        return next(replies)

    monkeypatch.setattr(assistant, "ask_ollama", fake_ask)
    d = client.post("/api/assistant/ask", json={"question": "CPU 溫度幾度？"}, headers=ADMIN).json()
    assert [c["model"] for c in client.calls] == [assistant.FAST_MODEL, assistant.DEEP_MODEL]
    assert d["escalated"] is True and d["lane"] == "deep" and d["model"] == assistant.DEEP_MODEL
    assert d["answer"] == "大模型的答案"
    assert "接案：共 3 件" in client.calls[1]["messages"][0]["content"]


def test_fast_confident_answer_is_not_escalated(client):
    d = client.post("/api/assistant/ask", json={"question": "CPU 使用率？"}, headers=ADMIN).json()
    assert d["escalated"] is False and len(client.calls) == 1


def test_rate_limit_per_user(client, monkeypatch):
    monkeypatch.setattr(assistant, "RATE_PER_MIN", 2)
    for _ in range(2):
        assert client.post("/api/assistant/ask", json={"question": "CPU?"}, headers=ADMIN).status_code == 200
    r = client.post("/api/assistant/ask", json={"question": "CPU?"}, headers=ADMIN)
    assert r.status_code == 429 and "Retry-After" in r.headers
    assert len(client.calls) == 2  # 被擋下的那次沒有呼叫模型


def test_rate_limit_window_slides(monkeypatch):
    monkeypatch.setattr(assistant, "RATE_PER_MIN", 1)
    assistant.check_rate("a", now=1000.0)
    with pytest.raises(HTTPException) as e:
        assistant.check_rate("a", now=1030.0)
    assert e.value.status_code == 429
    assistant.check_rate("b", now=1030.0)  # 每位使用者分開計算
    assistant.check_rate("a", now=1060.0)  # 60 秒後恢復


def test_rate_limit_zero_disables(monkeypatch):
    monkeypatch.setattr(assistant, "RATE_PER_MIN", 0)
    for _ in range(50):
        assistant.check_rate("a", now=1000.0)


@pytest.fixture
def datacenter(tmp_path, monkeypatch):
    from datetime import date
    today = date(2026, 12, 9)
    (tmp_path / "方向.md").write_text("# 公司方向\n主力是測試專案", encoding="utf-8")
    (tmp_path / "goals").mkdir()
    (tmp_path / "goals" / "2026-W50.md").write_text("W50 目標：寫規格", encoding="utf-8")
    (tmp_path / "reports" / "daily").mkdir(parents=True)
    (tmp_path / "reports" / "daily" / "2026-12-08.md").write_text("舊簡報", encoding="utf-8")
    (tmp_path / "reports" / "daily" / "2026-12-09.md").write_text("新簡報內容", encoding="utf-8")
    (tmp_path / "decisions").mkdir()
    (tmp_path / "decisions" / "inbox.md").write_text("### [1] 待決項目\n" + "長" * 5000, encoding="utf-8")
    (tmp_path / "tasks").mkdir()
    (tmp_path / "tasks" / "工程.md").write_text("- [ ] a\n- [x] b\n- [ ] c\n", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=xyz", encoding="utf-8")
    monkeypatch.setattr(assistant, "DATACENTER_DIR", str(tmp_path))
    monkeypatch.setattr(assistant, "DC_MAX_CHARS", 200)
    return today


def test_datacenter_context_reads_whitelist_only(datacenter):
    text = assistant.datacenter_context(datacenter)
    assert "主力是測試專案" in text and "W50 目標：寫規格" in text
    assert "新簡報內容" in text and "舊簡報" not in text
    assert "待決項目" in text and "（以下省略）" in text and "長" * 300 not in text
    assert "工程 2 項" in text
    assert "SECRET" not in text


def test_datacenter_disabled_when_unset(monkeypatch):
    monkeypatch.setattr(assistant, "DATACENTER_DIR", "")
    assert assistant.datacenter_context() == ""


def test_datacenter_only_attached_when_asked(client, datacenter, monkeypatch):
    monkeypatch.setattr(assistant, "datacenter_context", lambda today=None: "DC-CONTENT")
    client.post("/api/assistant/ask", json={"question": "專案進度？"}, headers=ADMIN)
    client.post("/api/assistant/ask", json={"question": "收件匣有什麼待決？"}, headers=ADMIN)
    assert "DC-CONTENT" not in client.calls[0]["messages"][0]["content"]
    system = client.calls[1]["messages"][0]["content"]
    assert "DC-CONTENT" in system and assistant.DATACENTER_PROMPT in system


def test_datacenter_missing_says_not_found(client, monkeypatch):
    monkeypatch.setattr(assistant, "DATACENTER_DIR", "")
    client.post("/api/assistant/ask", json={"question": "今天的簡報說什麼？"}, headers=ADMIN)
    assert "查不到" in client.calls[0]["messages"][0]["content"]


def test_datacenter_skips_symlink_escape(tmp_path, monkeypatch):
    import os
    outside = tmp_path / "outside.md"
    outside.write_text("外面的秘密", encoding="utf-8")
    root = tmp_path / "dc"
    root.mkdir()
    try:
        os.symlink(outside, root / "方向.md")
    except (OSError, NotImplementedError):
        pytest.skip("這台機器不能建立符號連結")
    monkeypatch.setattr(assistant, "DATACENTER_DIR", str(root))
    assert "外面的秘密" not in assistant.datacenter_context()
