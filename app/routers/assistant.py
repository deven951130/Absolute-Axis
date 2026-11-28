"""
核心助手 (Core Assistant)：用本機 Ollama 兩個模型分工回答問題

- 簡單的伺服器狀態（CPU、記憶體、磁碟、開機時間、Minecraft）→ 小模型 AXIS_AI_FAST_MODEL（預設 qwen2.5:0.5b）
- 公司營運（接案、反饋、會員）與專案進度（專案目標）→ 大模型 AXIS_AI_DEEP_MODEL（預設 qwen2.5:7b）

分流用關鍵字判斷（不必多花一次模型推論）；只把該類別需要的資料放進 prompt，小模型不會拿到營運資料。
模型只負責「用資料回答」，不會執行任何操作。
僅 Administrator 可用（會讀到接案預算、客戶反饋與專案目標）。
Ollama 位址：AXIS_OLLAMA_URL（預設 http://127.0.0.1:11434）。
"""
import os
import time
import shutil
import socket
from collections import Counter
from datetime import date
from typing import List, Optional

import psutil
import requests
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import SYS_ROOT
from app.database import get_db, Gig, Feedback, User
from app.utils import require_admin

router = APIRouter(prefix="/api/assistant", tags=["assistant"])

OLLAMA_URL = os.getenv("AXIS_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
FAST_MODEL = os.getenv("AXIS_AI_FAST_MODEL", "qwen2.5:0.5b")
DEEP_MODEL = os.getenv("AXIS_AI_DEEP_MODEL", "qwen2.5:7b")
FAST_TIMEOUT = 120  # 冷啟動（Ollama 剛啟動、模型還沒載入）實測可達 40～60 秒
DEEP_TIMEOUT = 240  # 7b 第一次載入模型較久


def _keep_alive():
    """模型留在記憶體／顯示卡的時間（Ollama keep_alive）。預設 -1＝永久，避免閒置 5 分鐘後被卸載、下一題要重新載入。
    可填秒數（例如 1800）或 Ollama 的時間字串（例如 30m）。"""
    v = os.getenv("AXIS_AI_KEEP_ALIVE", "-1").strip()
    return int(v) if v.lstrip("-").isdigit() else v


KEEP_ALIVE = _keep_alive()
MAX_HISTORY = 6

# 出現任一關鍵字 → 營運／專案（大模型）；其餘一律當成伺服器狀態（小模型）
DEEP_KEYWORDS = (
    "公司", "營運", "營收", "收入", "預算", "接案", "案件", "案子", "客戶", "訂單", "業務",
    "反饋", "回饋", "意見", "會員", "使用者", "用戶",
    "專案", "項目", "進度", "目標", "里程碑", "計畫", "計劃", "本週", "這週", "今天做", "完成了",
    "commit", "goal", "project", "progress", "gig", "revenue", "business", "feedback",
)


def classify(question: str) -> str:
    q = question.lower()
    return "deep" if any(k in q for k in DEEP_KEYWORDS) else "fast"


# ----------------- 資料（只讀） -----------------
def _gb(n: float) -> str:
    return f"{n / (1024 ** 3):.1f} GB"


def server_context() -> str:
    vm = psutil.virtual_memory()
    disk = shutil.disk_usage(SYS_ROOT)
    up = time.time() - psutil.boot_time()
    # 數字都先算好、一行一個事實：0.5b 小模型不擅長自己做除法
    lines = [
        f"主機名稱：{socket.gethostname()}",
        f"CPU 使用率：{psutil.cpu_percent(interval=0.3):.0f}%",
        f"CPU 核心數：{psutil.cpu_count()}",
        f"記憶體使用率：{vm.percent:.0f}%",
        f"記憶體已用：{_gb(vm.used)}，總共：{_gb(vm.total)}",
        f"系統磁碟使用率：{disk.used / disk.total * 100 if disk.total else 0:.0f}%",
        f"系統磁碟剩餘空間：{_gb(disk.free)}",
        f"已開機時間：{int(up // 86400)} 天 {int(up % 86400 // 3600)} 小時 {int(up % 3600 // 60)} 分",
    ]
    try:
        from app.routers.minecraft import MC_LXC_IP, MC_LXC_PORT, mc_paused
        if MC_LXC_IP:
            if mc_paused():
                lines.append("Minecraft 伺服器：省電暫停中（有人連線會自動恢復）")
            else:
                with socket.socket() as s:
                    s.settimeout(0.2)
                    ok = s.connect_ex((MC_LXC_IP, MC_LXC_PORT)) == 0
                lines.append(f"Minecraft 伺服器：{'運作中' if ok else '離線'}")
    except Exception:
        pass
    return "\n".join(lines)


def company_context(db: Session) -> str:
    gigs = db.query(Gig).order_by(Gig.id.desc()).all()
    by_status = Counter(g.status for g in gigs)
    budget = Counter()
    for g in gigs:
        budget[g.status] += g.budget or 0
    lines = [f"接案：共 {len(gigs)} 件，" + "、".join(f"{s} {n} 件（預算合計 {budget[s]}）" for s, n in by_status.items())]
    for g in gigs[:8]:
        lines.append(f"  - #{g.id}「{g.title}」狀態 {g.status}，預算 {g.budget}，"
                     f"接案者 {g.worker or '無'}，建立於 {g.created_at:%Y-%m-%d}")
    fbs = db.query(Feedback).order_by(Feedback.id.desc()).all()
    fb_status = Counter(f.status for f in fbs)
    lines.append(f"意見反饋：共 {len(fbs)} 則，" + "、".join(f"{s} {n} 則" for s, n in fb_status.items()))
    for f in fbs[:5]:
        lines.append(f"  - 「{f.title}」({f.category}) 狀態 {f.status}")
    users = db.query(User).all()
    lines.append(f"會員：共 {len(users)} 位，其中待審核 {sum(1 for u in users if u.status == 'Pending')} 位")
    return "\n".join(lines)


def projects_context() -> str:
    from app.routers.goals import _load
    data = _load()
    today = date.today()
    y, w, _ = today.isocalendar()
    wk, dk = f"{y}-W{w:02d}", today.isoformat()
    lines = [f"今天 {dk}（{wk}）；上次同步 {data.get('last_sync') or '無'}"]
    for p in data.get("projects", []):
        weekly = p.get("weekly_goals", {}).get(wk, [])
        daily = p.get("daily_goals", {}).get(dk, [])
        lines.append(f"專案「{p['name']}」狀態 {p.get('status', 'active')}：本週目標完成 "
                     f"{sum(1 for g in weekly if g.get('done'))}/{len(weekly)}，今日目標完成 "
                     f"{sum(1 for g in daily if g.get('done'))}/{len(daily)}")
        for g in weekly:
            lines.append(f"  - 本週目標 [{'完成' if g.get('done') else '未完成'}] {g['text']}")
        for g in daily:
            lines.append(f"  - 今日目標 [{'完成' if g.get('done') else '未完成'}] {g['text']}")
        for e in p.get("progress_log", [])[-3:]:
            lines.append(f"  - 進度 {e.get('date')}：{str(e.get('summary', ''))[:200]}")
    return "\n".join(lines)


# ----------------- Ollama -----------------
SYSTEM_PROMPT = (
    "你是 Absolute Axis 的核心助手。只能根據下面提供的「即時資料」回答，資料沒有的就說不知道，不要編造數字。"
    "數字直接照資料引用，不要自己換算。用繁體中文，簡潔回答。你只能回答問題，不能執行任何操作。"
)


def ask_ollama(model: str, messages: list, timeout: int) -> str:
    try:
        r = requests.post(f"{OLLAMA_URL}/api/chat", json={
            "model": model, "messages": messages, "stream": False, "keep_alive": KEEP_ALIVE,
            "options": {"temperature": 0.3, "num_ctx": 4096},
        }, timeout=timeout)
    except requests.RequestException:
        raise HTTPException(status_code=503, detail=f"連不到 Ollama（{OLLAMA_URL}），請確認 Ollama 已啟動")
    if r.status_code == 404:
        raise HTTPException(status_code=503, detail=f"Ollama 沒有模型 {model}，請先執行 ollama pull {model}")
    if r.status_code != 200:
        raise HTTPException(status_code=502, detail=f"Ollama 回應錯誤 HTTP {r.status_code}")
    return (r.json().get("message") or {}).get("content", "").strip()


class ChatTurn(BaseModel):
    role: str = Field(..., pattern="^(user|assistant)$")
    content: str = Field(..., max_length=4000)


class AskIn(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    history: List[ChatTurn] = []


@router.get("/status")
def status(user: dict = Depends(require_admin)):
    """Ollama 是否在線、兩個模型是否已下載"""
    try:
        r = requests.get(f"{OLLAMA_URL}/api/tags", timeout=3)
        names = {m["name"] for m in r.json().get("models", [])}
        online = True
    except Exception:
        names, online = set(), False
    return {
        "online": online,
        "fast": {"model": FAST_MODEL, "installed": FAST_MODEL in names},
        "deep": {"model": DEEP_MODEL, "installed": DEEP_MODEL in names},
    }


@router.post("/ask")
def ask(req: AskIn, user: dict = Depends(require_admin), db: Session = Depends(get_db)):
    lane = classify(req.question)
    if lane == "deep":
        model, timeout = DEEP_MODEL, DEEP_TIMEOUT
        context = ("【公司營運】\n" + company_context(db) + "\n\n【專案進度】\n" + projects_context()
                   + "\n\n【伺服器】\n" + server_context())
    else:
        model, timeout = FAST_MODEL, FAST_TIMEOUT
        context = "【伺服器】\n" + server_context()
    messages = [{"role": "system", "content": f"{SYSTEM_PROMPT}\n\n即時資料：\n{context}"}]
    messages += [t.model_dump() for t in req.history[-MAX_HISTORY:]]
    messages.append({"role": "user", "content": req.question})
    t0 = time.time()
    answer = ask_ollama(model, messages, timeout)
    return {"answer": answer or "（模型沒有回應內容）", "lane": lane, "model": model,
            "elapsed": round(time.time() - t0, 1)}
