"""把站內通知推到手機：ntfy 或 Discord webhook。網址只放 .env；沒有設定就完全不外送。

注意：通知標題與內容會離開這台主機（磁碟名稱、容器名稱、告警數值），所以預設只送「嚴重」。
"""
import os

import requests

from app import notify as center
from app.features import get_setting

NTFY_URL = os.getenv("AXIS_NTFY_URL", "").strip()          # 例如 https://ntfy.sh/<很難猜的主題>
NTFY_TOKEN = os.getenv("AXIS_NTFY_TOKEN", "").strip()
DISCORD_URL = os.getenv("AXIS_DISCORD_WEBHOOK", "").strip()
ORDER = {"info": 0, "warn": 1, "critical": 2}
TAG = {"info": "ℹ️", "warn": "⚠️", "critical": "🚨"}
last = {}     # 管道 → 最近一次結果


def channels() -> list:
    return [n for n, v in (("ntfy", NTFY_URL), ("discord", DISCORD_URL)) if v]


def level() -> str:
    return get_setting("push_level", "critical")


def _post(name: str, lv: str, title: str, body: str):
    if name == "ntfy":
        base, _, topic = NTFY_URL.rstrip("/").rpartition("/")
        # 用 JSON 格式：中文標題放不進 HTTP 標頭
        r = requests.post(base, json={"topic": topic, "title": title, "message": body or title, "priority": {"info": 2, "warn": 4, "critical": 5}[lv]},
                          headers={"Authorization": f"Bearer {NTFY_TOKEN}"} if NTFY_TOKEN else {}, timeout=10, allow_redirects=False)
    else:
        r = requests.post(DISCORD_URL, json={"content": f"{TAG[lv]} **{title}**\n{body}"[:1900], "allowed_mentions": {"parse": []}}, timeout=10, allow_redirects=False)
    return r.status_code


def send(lv: str, title: str, body: str, force: bool = False) -> dict:
    out = {}
    if not force and ORDER[lv] < ORDER[level()]:
        return out
    for name in channels():
        try:
            code = _post(name, lv, title, body)
            out[name] = "ok" if 200 <= code < 300 else f"對方回應 {code}"
        except requests.RequestException as e:
            out[name] = "連線失敗"
            print(f"[PUSH] {name} {type(e).__name__}")     # 例外訊息含網址（等於密鑰），不印
        last[name] = out[name]
    return out


if channels():
    center.SENDERS.append(send)
