"""自動部署狀態（規格：docs/specs/auto-deploy.md 第 6 節）。

紀錄由主機上的 scripts/auto_deploy.py 寫在 <repo>/.deploy/，容器透過 .:/app 掛載讀取。這裡只讀、不執行部署。
"""
import json
import os

from fastapi import APIRouter, Depends

from app.config import BASE_PATH
from app.utils import require_admin

router = APIRouter(prefix="/api/admin", tags=["admin"])

DEPLOY_DIR = os.path.join(BASE_PATH, ".deploy")
RECENT_LIMIT = 10


def _read_status():
    try:
        with open(os.path.join(DEPLOY_DIR, "status.json"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _read_recent():
    try:
        with open(os.path.join(DEPLOY_DIR, "deploy-log.jsonl"), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    out = []
    for line in reversed(lines):
        if len(out) >= RECENT_LIMIT:
            break
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            out.append(item)
    return out


@router.get("/deploy-status")
def deploy_status(user: dict = Depends(require_admin)):
    status = _read_status()
    if status is None:
        return {"enabled": False, "last_deployed_commit": None, "last_deployed_subject": None,
                "last_deployed_at": None, "last_failed_commit": None, "last_attempt": None, "recent": []}
    return {
        "enabled": True,
        "last_deployed_commit": status.get("last_deployed_commit"),
        "last_deployed_subject": status.get("last_deployed_subject"),
        "last_deployed_at": status.get("last_deployed_at"),
        "last_failed_commit": status.get("last_failed_commit"),
        "last_attempt": status.get("last_attempt"),
        "recent": _read_recent(),
    }
