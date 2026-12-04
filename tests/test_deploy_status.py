"""GET /api/admin/deploy-status（app/routers/deploy.py，docs/specs/auto-deploy.md 第 6 節）的測試。

app.utils 會連資料庫與 JWT，所以用假的 require_admin 取代（匯入後還原，不影響其他測試檔）。
"""
import json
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
sys.modules["app.utils"] = _utils
try:
    sys.modules.pop("app.routers.deploy", None)
    from app.routers import deploy  # noqa: E402
finally:
    if _saved_utils is not None:
        sys.modules["app.utils"] = _saved_utils
    else:
        sys.modules.pop("app.utils", None)

ADMIN = {"Authorization": "Bearer admin"}
MEMBER = {"Authorization": "Bearer member"}


@pytest.fixture
def ddir(tmp_path, monkeypatch):
    d = tmp_path / ".deploy"
    monkeypatch.setattr(deploy, "DEPLOY_DIR", str(d))
    return d


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(deploy.router)
    return TestClient(app)


def test_requires_admin(client, ddir):
    assert client.get("/api/admin/deploy-status").status_code == 401
    assert client.get("/api/admin/deploy-status", headers=MEMBER).status_code == 403


def test_not_enabled_when_no_status_file(client, ddir):
    r = client.get("/api/admin/deploy-status", headers=ADMIN)
    assert r.status_code == 200
    body = r.json()
    assert body["enabled"] is False
    assert body["last_deployed_commit"] is None
    assert body["recent"] == []


def test_returns_status_and_recent_newest_first(client, ddir):
    ddir.mkdir()
    (ddir / "status.json").write_text(json.dumps({
        "last_deployed_commit": "b" * 40, "last_deployed_subject": "新功能",
        "last_deployed_at": "2026-12-04T14:30:00+08:00", "last_failed_commit": None,
        "last_attempt": {"result": "deployed", "commit": "b" * 40},
    }), encoding="utf-8")
    lines = [json.dumps({"n": i, "result": "deployed"}) for i in range(15)]
    (ddir / "deploy-log.jsonl").write_text("\n".join(lines) + "\nnot json\n", encoding="utf-8")
    body = client.get("/api/admin/deploy-status", headers=ADMIN).json()
    assert body["enabled"] is True
    assert body["last_deployed_commit"] == "b" * 40
    assert body["last_deployed_subject"] == "新功能"
    assert body["last_attempt"]["result"] == "deployed"
    assert [x["n"] for x in body["recent"]] == list(range(14, 4, -1))


def test_broken_status_file_is_treated_as_no_data(client, ddir):
    ddir.mkdir()
    (ddir / "status.json").write_text("{broken", encoding="utf-8")
    r = client.get("/api/admin/deploy-status", headers=ADMIN)
    assert r.status_code == 200
    assert r.json()["enabled"] is False
