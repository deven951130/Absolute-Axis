"""接案中樞的老闆任務（app/boss_hub.py、app/routers/gigs.py、goals.py 的待歸類）測試。

規格：docs/specs/boss-hub-tasks.md
- 不連真的 Ollama／Notion：ask_model 與 requests 都換成假的。
- 暗號在每次測試執行時隨機產生，不寫在檔案裡。
執行：在 repo 根目錄 `python -m pytest tests`
"""
import hashlib
import json
import secrets
import sys
import types

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

USERS = {
    "Bearer admin": {"username": "sparkle", "role": "Administrator"},
    "Bearer member": {"username": "friend", "role": "Member"},
}


def fake_optional(authorization: str = Header(None)):
    return USERS.get(authorization)


def fake_required(authorization: str = Header(None)):
    user = USERS.get(authorization)
    if user is None:
        raise HTTPException(401)
    return user


def fake_require_admin(authorization: str = Header(None)):
    user = fake_required(authorization)
    if user["role"] not in ("admin", "Administrator"):
        raise HTTPException(403)
    return user


_saved_utils = sys.modules.get("app.utils")
_utils = types.ModuleType("app.utils")
_utils.require_admin = fake_require_admin
_utils.get_current_user_obj_optional = fake_optional
_utils.get_current_user_obj = fake_required
_utils.log_event = lambda *a, **k: None
sys.modules["app.utils"] = _utils
try:
    from app import boss_hub  # noqa: E402
    from app.database import Base, Gig, get_db  # noqa: E402
    from app.routers import gigs, goals  # noqa: E402
finally:
    if _saved_utils is not None:
        sys.modules["app.utils"] = _saved_utils
    else:
        sys.modules.pop("app.utils", None)

ADMIN = {"Authorization": "Bearer admin"}
MEMBER = {"Authorization": "Bearer member"}


def _random_code() -> int:
    return secrets.randbelow(9 * 10 ** 9) + 10 ** 9  # 10 位數


class Env:
    """測試環境：暗號、日誌、模型、Notion 呼叫都在這裡記錄。"""

    def __init__(self):
        self.code = _random_code()
        self.logs = []
        self.model_reply = (None, 0.0)
        self.model_calls = []


@pytest.fixture
def env(tmp_path, monkeypatch):
    e = Env()
    monkeypatch.setattr(goals, "GOALS_FILE", str(tmp_path / "project-goals.json"))
    for k in ("BOSS_TASK_CODE", "BOSS_TASK_CODE_SHA256", "NOTION_TOKEN", "NOTION_PROJECTS_DB_ID",
              "NOTION_PROJECT_MAP", "NOTION_PROJECT_MAP_FILE", "NOTION_GOAL_PROPERTY", "NOTION_PLACEHOLDER_TEXTS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(boss_hub, "DEFAULT_MAP_FILE", str(tmp_path / "no-map.json"))
    monkeypatch.setenv("BOSS_TASK_CODE", str(e.code))
    log = lambda user, action: e.logs.append(f"{user} {action}")  # noqa: E731
    monkeypatch.setattr(goals, "log_event", log)
    monkeypatch.setattr(gigs, "log_event", log)

    def fake_model(name, text, projects):
        e.model_calls.append(name)
        return e.model_reply
    monkeypatch.setattr(boss_hub, "ask_model", fake_model)

    # Notion：預設任何 HTTP 呼叫都失敗（測試不能連外）
    def no_network(*a, **k):
        raise AssertionError("測試不應連到外部網路")
    for m in ("get", "post", "patch"):
        monkeypatch.setattr(boss_hub.requests, m, no_network)

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    def db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app = FastAPI()
    app.include_router(gigs.router)
    app.include_router(goals.router)
    app.dependency_overrides[get_db] = db
    e.client = TestClient(app)
    e.Session = Session
    e.tmp = tmp_path
    return e


def _project(env, name, description=""):
    r = env.client.post("/api/goals/projects", json={"name": name, "description": description}, headers=ADMIN)
    assert r.status_code == 200
    return r.json()


def _post(env, title, description, budget, headers=MEMBER, contact=None):
    body = {"title": title, "description": description, "budget": budget}
    if contact is not None:
        body["contact"] = contact
    return env.client.post("/api/gigs", json=body, headers=headers)


def _data(env):
    return env.client.get("/api/goals", headers=ADMIN).json()


def _week_goals(env, pid):
    p = next(p for p in _data(env)["projects"] if p["id"] == pid)
    return p.get("weekly_goals", {}).get(boss_hub.week_key(), [])


def _no_secret_anywhere(env, capsys):
    """暗號（預算值）不能出現在 log、stdout、目標檔、資料庫。"""
    code = str(env.code)
    out = capsys.readouterr()
    assert code not in out.out and code not in out.err
    assert all(code not in line for line in env.logs)
    f = env.tmp / "project-goals.json"
    if f.exists():
        assert code not in f.read_text(encoding="utf-8")
    s = env.Session()
    try:
        assert all(g.budget != env.code for g in s.query(Gig).all())
    finally:
        s.close()


# ----------------- 暗號 -----------------
def test_code_matches_plain_and_hash(monkeypatch):
    code = _random_code()
    monkeypatch.delenv("BOSS_TASK_CODE_SHA256", raising=False)
    monkeypatch.setenv("BOSS_TASK_CODE", f" 0{code} ")  # 前導 0 與空白不影響
    assert boss_hub.is_boss_code(code) and not boss_hub.is_boss_code(code + 1)
    monkeypatch.delenv("BOSS_TASK_CODE")
    monkeypatch.setenv("BOSS_TASK_CODE_SHA256", hashlib.sha256(str(code).encode()).hexdigest().upper())
    assert boss_hub.is_boss_code(code) and not boss_hub.is_boss_code(code - 1)


def test_code_unset_or_malformed_disables(monkeypatch):
    monkeypatch.delenv("BOSS_TASK_CODE", raising=False)
    monkeypatch.delenv("BOSS_TASK_CODE_SHA256", raising=False)
    assert not boss_hub.enabled() and not boss_hub.is_boss_code(0)
    monkeypatch.setenv("BOSS_TASK_CODE", "   ")
    assert not boss_hub.enabled()
    monkeypatch.setenv("BOSS_TASK_CODE_SHA256", "not-a-hash")
    monkeypatch.setenv("BOSS_TASK_CODE", "123")
    assert not boss_hub.is_boss_code(123)  # 雜湊格式錯誤 → 停用，不退回明碼


def test_uses_constant_time_compare(monkeypatch):
    calls = []
    real = boss_hub.hmac.compare_digest
    monkeypatch.setattr(boss_hub.hmac, "compare_digest", lambda a, b: calls.append(1) or real(a, b))
    monkeypatch.setenv("BOSS_TASK_CODE", "42")
    monkeypatch.delenv("BOSS_TASK_CODE_SHA256", raising=False)
    assert boss_hub.is_boss_code(42) and calls


# ----------------- 發佈：暗號對／錯／未設定 -----------------
def test_correct_code_becomes_boss_task_and_is_hidden(env, capsys):
    p = _project(env, "Absolute-Axis")
    r = _post(env, "absolute axis", "接案中樞加上老闆任務", env.code)
    assert r.status_code == 200
    assert set(r.json()) == {"status", "id"} and r.json()["status"] == "ok"
    assert env.client.get("/api/gigs").json() == []  # 公開列表看不到
    goals_now = _week_goals(env, p["id"])
    assert len(goals_now) == 1
    g = goals_now[0]
    assert g["text"] == "接案中樞加上老闆任務" and g["done"] is False
    assert g["created_by"] == "boss" and g["source"] == "boss-hub"
    assert g["matched_by"] == "exact" and g["notion_sync"] == "failed"  # Notion 未設定
    assert "budget" not in json.dumps(g)
    _no_secret_anywhere(env, capsys)


def test_boss_response_looks_like_normal_post(env):
    _project(env, "DeviceHub")
    normal = _post(env, "做網站", "需求", 5000)
    boss = _post(env, "DeviceHub", "需求", env.code)
    assert normal.status_code == boss.status_code == 200
    assert set(normal.json()) == set(boss.json())
    assert type(normal.json()["id"]) is type(boss.json()["id"])
    # 訪客沒留聯絡方式：兩種都同樣被擋
    a = _post(env, "x", "y", 100, headers={})
    b = _post(env, "DeviceHub", "y", env.code, headers={})
    assert a.status_code == b.status_code == 400 and a.json() == b.json()


def test_wrong_code_is_normal_gig(env, capsys):
    p = _project(env, "DeviceHub")
    r = _post(env, "DeviceHub", "一般委託", env.code + 1)
    assert r.status_code == 200
    gigs_list = env.client.get("/api/gigs").json()
    assert len(gigs_list) == 1 and gigs_list[0]["budget"] == env.code + 1
    assert _week_goals(env, p["id"]) == []
    _no_secret_anywhere(env, capsys)


def test_code_unset_means_normal_gig(env, monkeypatch):
    monkeypatch.delenv("BOSS_TASK_CODE")
    p = _project(env, "DeviceHub")
    _post(env, "DeviceHub", "一般委託", env.code)
    assert len(env.client.get("/api/gigs").json()) == 1
    assert _week_goals(env, p["id"]) == []


# ----------------- 自動歸類 -----------------
def test_deterministic_matching():
    projects = [{"id": "a", "name": "Absolute-Axis"}, {"id": "d", "name": "DeviceHub"},
                {"id": "g", "name": "GlimmerCorner"}, {"id": "o", "name": "OneiHub"}]
    m = boss_hub.match_deterministic
    assert m("ABSOLUTE AXIS", projects) == (projects[0], "exact")
    assert m("ｄｅｖｉｃｅｈｕｂ", projects) == (projects[1], "exact")   # 全形
    assert m("glimmer", projects) == (projects[2], "partial")           # 只打一部分
    assert m("DeviceHbu", projects) == (projects[1], "fuzzy")           # 打錯字
    assert m("Hub", projects) == (None, "")                              # 對到兩個 → 不猜
    assert m("完全無關的名字", projects) == (None, "")
    assert m("", projects) == (None, "")


def test_fuzzy_title_goes_to_project(env):
    p = _project(env, "GlimmerCorner")
    _project(env, "OneiHub")
    _post(env, "glimercorner", "首頁改版", env.code)
    assert [g["text"] for g in _week_goals(env, p["id"])] == ["首頁改版"]
    assert env.model_calls == []  # 確定性比對成功就不問模型


def test_model_used_only_when_deterministic_fails(env):
    p = _project(env, "Absolute-Axis", "居家伺服器")
    _project(env, "DeviceHub")
    env.model_reply = (p["id"], 0.9)
    _post(env, "家裡那台伺服器", "加上備份排程", env.code)
    assert env.model_calls == ["家裡那台伺服器"]
    g = _week_goals(env, p["id"])[0]
    assert g["matched_by"] == "ai:0.90"


def test_low_confidence_goes_to_inbox(env):
    p = _project(env, "Absolute-Axis")
    _project(env, "DeviceHub")
    env.model_reply = (p["id"], 0.4)
    _post(env, "某個東西", "模糊的任務", env.code)
    assert _week_goals(env, p["id"]) == []
    inbox = _data(env)["boss_inbox"]
    assert len(inbox) == 1 and inbox[0]["text"] == "模糊的任務" and "信心不足" in inbox[0]["reason"]
    assert inbox[0]["source"] == "boss-hub" and inbox[0]["created_by"] == "boss"
    assert len(_data(env)["projects"]) == 2  # 不建立新專案
    assert env.client.get("/api/gigs").json() == []


def test_no_match_goes_to_inbox(env, capsys):
    _project(env, "DeviceHub")
    env.model_reply = (None, 0.0)
    _post(env, "新專案", "做一個新東西", env.code)
    d = _data(env)
    assert [p["name"] for p in d["projects"]] == ["DeviceHub"]
    assert d["boss_inbox"][0]["reason"] == "對不上任何專案"
    _no_secret_anywhere(env, capsys)


def test_ambiguous_name_lists_candidates(env):
    _project(env, "Dream-Hammer")
    _project(env, "Dream-Frontline")
    _project(env, "OneiHub")
    _post(env, "Dream", "角色優化繼續", env.code)
    item = _data(env)["boss_inbox"][0]
    assert item["reason"] == "對到多個專案（Dream-Hammer、Dream-Frontline）"
    assert item["candidates"] == ["Dream-Hammer", "Dream-Frontline"]
    # 模型信心不足時，原因也附上候選
    env.model_reply = (_data(env)["projects"][0]["id"], 0.3)
    _post(env, "Dream", "另一個任務", env.code)
    item = _data(env)["boss_inbox"][1]
    assert item["reason"] == "AI 信心不足（0.30）；對到多個專案（Dream-Hammer、Dream-Frontline）"


def test_ambiguous_candidates_helper():
    projects = [{"id": "h", "name": "Dream-Hammer"}, {"id": "f", "name": "Dream-Frontline"},
                {"id": "o", "name": "OneiHub"}]
    assert boss_hub.ambiguous_candidates("dream", projects) == ["Dream-Hammer", "Dream-Frontline"]
    assert boss_hub.ambiguous_candidates("完全無關", projects) == []
    assert boss_hub.ambiguous_candidates("Dream-Frontline", projects) == []
    # 相似、但歸類會成功的名稱：對應到 Dream-Frontline，不是 Dream-Hammer
    assert boss_hub.match_deterministic("Dream-Frontlin", projects)[0]["id"] == "f"
    assert boss_hub.match_deterministic("dream frontline", projects)[0]["id"] == "f"


def test_model_cannot_pick_unknown_id(monkeypatch):
    class R:
        status_code = 200

        @staticmethod
        def json():
            return {"message": {"content": json.dumps({"project_id": "not-in-list", "confidence": 1})}}
    monkeypatch.setattr(boss_hub.requests, "post", lambda *a, **k: R())
    assert boss_hub.ask_model("x", "y", [{"id": "a", "name": "A"}]) == (None, 0.0)


def test_model_offline_goes_to_inbox(monkeypatch):
    def boom(*a, **k):
        raise boss_hub.requests.ConnectionError("down")
    monkeypatch.setattr(boss_hub.requests, "post", boom)
    assert boss_hub.ask_model("x", "y", [{"id": "a", "name": "A"}]) == (None, 0.0)


def test_inbox_assign_and_dismiss(env):
    p = _project(env, "DeviceHub")
    _post(env, "???", "任務一", env.code)
    _post(env, "???", "任務二", env.code)
    inbox = _data(env)["boss_inbox"]
    assert env.client.post(f"/api/goals/boss-inbox/{inbox[0]['id']}/assign",
                           json={"project_id": p["id"]}, headers=MEMBER).status_code == 403
    r = env.client.post(f"/api/goals/boss-inbox/{inbox[0]['id']}/assign", json={"project_id": p["id"]}, headers=ADMIN)
    assert r.status_code == 200
    g = _week_goals(env, p["id"])[0]
    assert g["text"] == "任務一" and g["matched_by"] == "manual:sparkle" and g["source"] == "boss-hub"
    assert env.client.delete(f"/api/goals/boss-inbox/{inbox[1]['id']}", headers=ADMIN).status_code == 200
    assert "boss_inbox" not in _data(env)
    assert env.client.delete(f"/api/goals/boss-inbox/{inbox[1]['id']}", headers=ADMIN).status_code == 404


def test_same_text_same_week_is_skipped_and_cap_goes_to_inbox(env):
    p = _project(env, "DeviceHub")
    _post(env, "DeviceHub", "同一個任務", env.code)
    _post(env, "DeviceHub", "同一個任務", env.code)
    assert len(_week_goals(env, p["id"])) == 1
    assert "boss_inbox" not in _data(env)
    for i in range(boss_hub.MAX_WEEK_GOALS - 1):
        _post(env, "DeviceHub", f"任務 {i}", env.code)
    assert len(_week_goals(env, p["id"])) == boss_hub.MAX_WEEK_GOALS
    _post(env, "DeviceHub", "第 21 項", env.code)
    assert len(_week_goals(env, p["id"])) == boss_hub.MAX_WEEK_GOALS
    assert "上限" in _data(env)["boss_inbox"][0]["reason"]


def test_long_description_is_truncated_with_detail(env):
    p = _project(env, "DeviceHub")
    _post(env, "DeviceHub", "長" * 500, env.code)
    g = _week_goals(env, p["id"])[0]
    assert len(g["text"]) == 300 and g["text"].endswith("…") and g["detail"] == "長" * 500


# ----------------- Notion -----------------
class FakeNotion:
    def __init__(self, existing="原本的重點", fail_patch=False):
        self.prop = [{"type": "text", "text": {"content": existing, "link": None}, "plain_text": existing,
                      "annotations": {"bold": True}, "href": None}] if existing else []
        self.fail_patch = fail_patch
        self.calls = []

    def _resp(self, code, body):
        r = types.SimpleNamespace(status_code=code)
        r.json = lambda: body
        return r

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append(("POST", url, headers))
        return self._resp(200, {"results": [
            {"id": "page-axis", "properties": {"專案": {"type": "title", "title": [{"plain_text": "Absolute-Axis"}]}}},
            {"id": "page-dh", "properties": {"專案": {"type": "title", "title": [{"plain_text": "DeviceHub"}]}}},
        ]})

    def get(self, url, headers=None, timeout=None):
        self.calls.append(("GET", url, headers))
        return self._resp(200, {"properties": {"本週重點": {"type": "rich_text", "rich_text": self.prop}}})

    def patch(self, url, headers=None, json=None, timeout=None):
        self.calls.append(("PATCH", url, headers))
        if self.fail_patch:
            return self._resp(502, {})
        self.prop = json["properties"]["本週重點"]["rich_text"]
        self.patched_url = url
        return self._resp(200, {})


@pytest.fixture
def notion(env, monkeypatch):
    fake = FakeNotion()
    monkeypatch.setenv("NOTION_TOKEN", "secret_test_token")
    monkeypatch.setenv("NOTION_PROJECTS_DB_ID", "0" * 32)
    for m in ("get", "post", "patch"):
        monkeypatch.setattr(boss_hub.requests, m, getattr(fake, m))
    return fake


def test_notion_appends_without_overwriting(env, notion, capsys):
    p = _project(env, "Absolute-Axis")
    _post(env, "Absolute Axis", "新任務", env.code)
    assert notion.patched_url.endswith("/pages/page-axis")
    assert notion.prop[0]["text"]["content"] == "原本的重點" and notion.prop[0]["annotations"] == {"bold": True}
    assert notion.prop[1]["text"]["content"].startswith("\n【W") and notion.prop[1]["text"]["content"].endswith("｜老闆】新任務")
    assert _week_goals(env, p["id"])[0]["notion_sync"] == "synced"
    out = capsys.readouterr()
    assert "secret_test_token" not in out.out + out.err
    assert all("secret_test_token" not in line for line in env.logs)


def test_notion_placeholder_is_replaced(env, notion):
    notion.prop = [{"type": "text", "text": {"content": " 本週不排工作 "}, "plain_text": " 本週不排工作 ", "annotations": {}}]
    _project(env, "Absolute-Axis")
    _post(env, "Absolute-Axis", "角色優化繼續", env.code)
    assert len(notion.prop) == 1
    assert notion.prop[0]["text"]["content"].startswith("【W") and notion.prop[0]["text"]["content"].endswith("｜老闆】角色優化繼續")
    # 已經有任務了，再加一筆就是追加
    _post(env, "Absolute-Axis", "第二個任務", env.code)
    assert len(notion.prop) == 2 and notion.prop[1]["text"]["content"].startswith("\n【W")


def test_notion_placeholder_only_when_whole_field(env, notion, monkeypatch):
    text = "本週不排工作；下週再說"
    notion.prop = [{"type": "text", "text": {"content": text}, "plain_text": text, "annotations": {}}]
    _project(env, "Absolute-Axis")
    _post(env, "Absolute-Axis", "任務", env.code)
    assert notion.prop[0]["text"]["content"] == text and len(notion.prop) == 2  # 只是其中一部分 → 追加
    monkeypatch.setenv("NOTION_PLACEHOLDER_TEXTS", "暫停|無")
    notion.prop = [{"type": "text", "text": {"content": "暫停"}, "plain_text": "暫停", "annotations": {}}]
    _post(env, "Absolute-Axis", "任務二", env.code)
    assert len(notion.prop) == 1 and notion.prop[0]["text"]["content"].endswith("任務二")


def test_notion_mapping_config_wins(env, notion, monkeypatch):
    p = _project(env, "Absolute-Axis")
    monkeypatch.setenv("NOTION_PROJECT_MAP", json.dumps({"Absolute-Axis": "page-from-config"}))
    _post(env, "Absolute-Axis", "任務", env.code)
    assert notion.patched_url.endswith("/pages/page-from-config")
    assert not any(c[0] == "POST" for c in notion.calls)  # 有對應就不查資料庫
    assert _week_goals(env, p["id"])[0]["notion_sync"] == "synced"


def test_notion_failure_does_not_block_write(env, notion, capsys):
    notion.fail_patch = True
    p = _project(env, "Absolute-Axis")
    r = _post(env, "Absolute-Axis", "任務", env.code)
    assert r.status_code == 200
    g = _week_goals(env, p["id"])[0]
    assert g["text"] == "任務" and g["notion_sync"] == "failed" and "HTTP 502" in g["notion_error"]
    _no_secret_anywhere(env, capsys)
    # 修好之後可以手動重試
    notion.fail_patch = False
    r = env.client.post(f"/api/goals/projects/{p['id']}/goals/{g['id']}/notion-sync", headers=ADMIN)
    assert r.json()["notion_sync"] == "synced"
    assert _week_goals(env, p["id"])[0]["notion_sync"] == "synced"


def test_notion_network_error_does_not_block_write(env, monkeypatch):
    monkeypatch.setenv("NOTION_TOKEN", "t")
    monkeypatch.setenv("NOTION_PROJECTS_DB_ID", "d")

    def boom(*a, **k):
        raise boss_hub.requests.ConnectionError("down")
    for m in ("get", "post", "patch"):
        monkeypatch.setattr(boss_hub.requests, m, boom)
    p = _project(env, "DeviceHub")
    assert _post(env, "DeviceHub", "任務", env.code).status_code == 200
    g = _week_goals(env, p["id"])[0]
    assert g["notion_sync"] == "failed" and "連不到 Notion" in g["notion_error"]


def test_notion_retry_only_for_boss_goals(env):
    p = _project(env, "DeviceHub")
    g = env.client.post(f"/api/goals/projects/{p['id']}/goals",
                        json={"kind": "weekly", "key": boss_hub.week_key(), "text": "一般目標"}, headers=ADMIN).json()
    r = env.client.post(f"/api/goals/projects/{p['id']}/goals/{g['id']}/notion-sync", headers=ADMIN)
    assert r.status_code == 400


def test_secret_not_in_repo_files():
    """repo 裡不能出現看起來像暗號設定值的東西（.env.example 只留空欄位）。"""
    import os
    root = os.path.join(os.path.dirname(__file__), "..")
    with open(os.path.join(root, ".env.example"), encoding="utf-8") as f:
        lines = [x.strip() for x in f if x.startswith(("BOSS_TASK_CODE", "NOTION_TOKEN", "NOTION_PROJECTS_DB_ID"))]
    assert lines and all(x.endswith("=") for x in lines)
