"""
接案中樞的老闆任務（規格：docs/specs/boss-hub-tasks.md）

- 發佈案件時「預算」等於伺服器設定的暗號 → 不建立委託案件，改把「需求」寫成專案的本週目標。
- 暗號只從環境變數讀（BOSS_TASK_CODE_SHA256 優先，其次 BOSS_TASK_CODE），沒設定＝功能停用。
  比對用 SHA-256 雜湊 + hmac.compare_digest（常數時間）。暗號與預算值不寫進資料庫、檔案或 log。
- 「名稱」→ 專案：先確定性比對（正規化後完全／包含／模糊），比對不出來才問本機 Ollama；
  模型只能回清單中的專案 ID，寫入由程式碼負責。信心不足或對不上 → 待歸類（boss_inbox）。
- 寫入走 goals.append_weekly_goals（與 weekly-import 相同：只新增、同週同文字略過），
  記錄 created_by=boss、source=boss-hub。
- 同步 Notion「📁 專案」資料庫：把目標追加到對應卡片的「本週重點」。失敗不影響伺服器寫入，
  只在目標上標記 notion_sync（營運長每天 07:46 會用 Notion 連接器補同步）。
"""
import difflib
import hashlib
import hmac
import json
import os
import re
import unicodedata
import uuid
from datetime import date, datetime
from typing import List, Optional, Tuple

import requests

BOSS_ACTOR = "boss"
BOSS_SOURCE = "boss-hub"
MAX_WEEK_GOALS = 20          # 每專案每週目標上限（與 weekly-import 的每專案 20 項一致）
MAX_INBOX = 200              # 待歸類最多保留筆數
GOAL_TEXT_MAX = 300          # 與 GoalIn.text 一致
DETAIL_MAX = 4000

# 專案 → Notion 卡片對應檔（不進 git；範本：app/notion-project-map.example.json）
DEFAULT_MAP_FILE = os.path.join(os.getenv("AXIS_BASE_PATH", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                                "app", "notion-project-map.json")

NOTION_API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
NOTION_TEXT_CHUNK = 2000     # Notion rich_text 每段上限
NOTION_RICH_TEXT_MAX = 100   # Notion rich_text 陣列上限

_HEX64 = re.compile(r"^[0-9a-f]{64}$")


# ----------------- 暗號 -----------------
def _canon(value) -> str:
    """預算是整數：'007'、' 7 ' 都視為 '7'；其他字串只去頭尾空白。"""
    s = str(value).strip()
    if re.fullmatch(r"[+-]?\d+", s):
        return str(int(s))
    return s


def _digest(value) -> str:
    return hashlib.sha256(_canon(value).encode("utf-8")).hexdigest()


def _expected_digest() -> Optional[str]:
    h = os.getenv("BOSS_TASK_CODE_SHA256", "").strip().lower()
    if h:
        if _HEX64.match(h):
            return h
        print("[BOSS_HUB] BOSS_TASK_CODE_SHA256 格式不正確（需 64 個十六進位字元），老闆任務停用")
        return None
    plain = os.getenv("BOSS_TASK_CODE", "")
    if plain.strip():
        return _digest(plain)
    return None


def enabled() -> bool:
    return _expected_digest() is not None


def is_boss_code(budget) -> bool:
    """預算是否等於暗號（常數時間比較）。沒設定暗號一律 False。"""
    expected = _expected_digest()
    if expected is None:
        return False
    return hmac.compare_digest(_digest(budget), expected)


# ----------------- 專案比對 -----------------
def normalize(s: str) -> str:
    """全形半形統一、不分大小寫、去掉空白與標點（中文字、英數字保留）。"""
    s = unicodedata.normalize("NFKC", s or "").casefold()
    return "".join(ch for ch in s if ch.isalnum())


FUZZY_MIN = 0.8      # 模糊比對最低相似度
FUZZY_MARGIN = 0.1   # 第一名要領先第二名多少才算確定


def match_deterministic(name: str, projects: List[dict]) -> Tuple[Optional[dict], str]:
    """回傳 (專案, 比對方式)；比對不出來回傳 (None, "")。"""
    n = normalize(name)
    if not n:
        return None, ""
    keyed = [(p, normalize(p.get("name", ""))) for p in projects]
    keyed = [(p, k) for p, k in keyed if k]
    exact = [p for p, k in keyed if k == n]
    if len(exact) == 1:
        return exact[0], "exact"
    if len(exact) > 1:
        return None, ""
    if len(n) >= 2:
        part = [p for p, k in keyed if n in k or (len(k) >= 2 and k in n)]
        if len(part) == 1:
            return part[0], "partial"
    scored = sorted(((difflib.SequenceMatcher(None, n, k).ratio(), p) for p, k in keyed),
                    key=lambda x: x[0], reverse=True)
    if scored and scored[0][0] >= FUZZY_MIN and (len(scored) == 1 or scored[0][0] - scored[1][0] >= FUZZY_MARGIN):
        return scored[0][1], "fuzzy"
    return None, ""


def ambiguous_candidates(name: str, projects: List[dict]) -> List[str]:
    """比對不出唯一專案時，列出「同時像好幾個」的專案名稱（給待歸類原因用）；不是模稜兩可就回空 list。"""
    n = normalize(name)
    if not n:
        return []
    keyed = [(p, normalize(p.get("name", ""))) for p in projects]
    keyed = [(p, k) for p, k in keyed if k]
    for hits in ([p for p, k in keyed if k == n],
                 [p for p, k in keyed if len(n) >= 2 and (n in k or (len(k) >= 2 and k in n))]):
        if len(hits) > 1:
            return [p["name"] for p in hits]
    scored = sorted(((difflib.SequenceMatcher(None, n, k).ratio(), p) for p, k in keyed),
                    key=lambda x: x[0], reverse=True)
    if scored and scored[0][0] >= FUZZY_MIN:
        close = [p["name"] for r, p in scored if r >= scored[0][0] - FUZZY_MARGIN]
        if len(close) > 1:
            return close
    return []


def _ollama_url() -> str:
    return os.getenv("AXIS_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")


def _model() -> str:
    return os.getenv("BOSS_HUB_AI_MODEL", "").strip() or os.getenv("AXIS_AI_DEEP_MODEL", "qwen2.5:7b")


def _min_confidence() -> float:
    try:
        return float(os.getenv("BOSS_HUB_AI_MIN_CONFIDENCE", "0.7"))
    except ValueError:
        return 0.7


def ask_model(name: str, text: str, projects: List[dict]) -> Tuple[Optional[str], float]:
    """
    問本機 Ollama 最符合的專案。回傳 (專案 ID 或 None, 信心 0–1)。
    用 JSON schema 限定輸出（project_id 只能是清單中的 ID 或 "none"）；任何錯誤都回 (None, 0)。
    """
    ids = [p["id"] for p in projects]
    if not ids:
        return None, 0.0
    catalog = "\n".join(f"- id={p['id']}：{p.get('name', '')}"
                        + (f"（{p.get('description', '')[:120]}）" if p.get("description") else "")
                        for p in projects)
    system = ("你負責把任務歸類到現有專案。只能從清單中挑一個專案 ID；看不出來或都不像就回 none，不要猜。"
              "confidence 是 0 到 1 的數字，代表你有多確定。只輸出 JSON。\n\n專案清單：\n" + catalog)
    user = f"使用者輸入的專案名稱：{name[:200]}\n任務內容：{text[:600]}"
    schema = {"type": "object", "required": ["project_id", "confidence"], "properties": {
        "project_id": {"type": "string", "enum": ids + ["none"]},
        "confidence": {"type": "number"},
    }}
    body = {"model": _model(), "stream": False, "format": schema,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": 0}}
    try:
        timeout = float(os.getenv("BOSS_HUB_AI_TIMEOUT", "120"))
        r = requests.post(f"{_ollama_url()}/api/chat", json=body, timeout=timeout)
        if r.status_code != 200:
            print(f"[BOSS_HUB] Ollama HTTP {r.status_code}，改放待歸類")
            return None, 0.0
        out = json.loads(((r.json().get("message") or {}).get("content")) or "{}")
        pid = str(out.get("project_id", ""))
        conf = float(out.get("confidence", 0))
    except Exception as e:  # 連不到、逾時、輸出不是 JSON
        print(f"[BOSS_HUB] Ollama 歸類失敗（{type(e).__name__}），改放待歸類")
        return None, 0.0
    if pid not in ids:  # 模型只能回清單裡的 ID
        return None, 0.0
    return pid, max(0.0, min(1.0, conf))


def classify(name: str, text: str, projects: List[dict]) -> Tuple[Optional[dict], str, Optional[str], List[str]]:
    """回傳 (專案, 比對方式, 待歸類原因, 候選專案名稱)。"""
    if not projects:
        return None, "", "目前沒有任何專案", []
    p, how = match_deterministic(name, projects)
    if p:
        return p, how, None, []
    pid, conf = ask_model(name, text, projects)
    if pid and conf >= _min_confidence():
        return next(x for x in projects if x["id"] == pid), f"ai:{conf:.2f}", None, []
    cands = ambiguous_candidates(name, projects)
    many = f"對到多個專案（{'、'.join(cands)}）" if cands else ""
    if pid:
        return None, "", f"AI 信心不足（{conf:.2f}）" + (f"；{many}" if many else ""), cands
    return None, "", many or "對不上任何專案", cands


# ----------------- Notion -----------------
def _notion_config() -> Optional[dict]:
    token = os.getenv("NOTION_TOKEN", "").strip()
    db = os.getenv("NOTION_PROJECTS_DB_ID", "").strip()
    if not token or not db:
        return None
    return {"token": token, "db": db.replace("-", ""),
            "prop": os.getenv("NOTION_GOAL_PROPERTY", "").strip() or "本週重點"}


DEFAULT_PLACEHOLDERS = "本週不排工作"


def _placeholders() -> List[str]:
    """欄位「整段」等於這些文字時視為空白，新任務直接取代（NOTION_PLACEHOLDER_TEXTS，用 | 分隔）。"""
    raw = os.getenv("NOTION_PLACEHOLDER_TEXTS", "").strip() or DEFAULT_PLACEHOLDERS
    return [normalize(x) for x in raw.split("|") if normalize(x)]


def _plain(items: list) -> str:
    return "".join(t.get("plain_text") or (t.get("text") or {}).get("content", "") for t in items)


def _project_map() -> dict:
    """專案 → Notion 卡片 page id：NOTION_PROJECT_MAP（JSON）或 NOTION_PROJECT_MAP_FILE（JSON 檔）。
    key 可以是 Axis 的專案 ID 或專案名稱。"""
    raw = os.getenv("NOTION_PROJECT_MAP", "").strip()
    path = os.getenv("NOTION_PROJECT_MAP_FILE", "").strip() or DEFAULT_MAP_FILE
    try:
        if not raw and path and os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                raw = f.read()
        data = json.loads(raw) if raw else {}
        return data if isinstance(data, dict) else {}
    except Exception:
        print("[BOSS_HUB] Notion 專案對應設定不是有效的 JSON，改用卡片標題比對")
        return {}


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json"}


class NotionError(Exception):
    pass


def _find_card(cfg: dict, project: dict) -> str:
    mapping = _project_map()
    for key in (project.get("id"), project.get("name")):
        if key and mapping.get(key):
            return str(mapping[key])
    # 沒有設定對應：在資料庫裡找標題（正規化後）相同的卡片，必須剛好一張
    r = requests.post(f"{NOTION_API}/databases/{cfg['db']}/query", headers=_headers(cfg["token"]),
                      json={"page_size": 100}, timeout=15)
    if r.status_code != 200:
        raise NotionError(f"查詢資料庫失敗 HTTP {r.status_code}")
    target = normalize(project.get("name", ""))
    hits = []
    for page in r.json().get("results", []):
        for prop in (page.get("properties") or {}).values():
            if prop.get("type") == "title":
                title = "".join(t.get("plain_text", "") for t in prop.get("title", []))
                if normalize(title) == target:
                    hits.append(page["id"])
    if len(hits) != 1:
        raise NotionError("找不到對應的專案卡片" if not hits else "有多張同名的專案卡片")
    return hits[0]


def _clean_rich_text(items: list) -> list:
    """把 GET 回來的 rich_text 轉回可寫入的格式（保留原內容與樣式）。"""
    out = []
    for t in items:
        kind = t.get("type")
        if kind not in ("text", "mention", "equation") or kind not in t:
            continue
        item = {"type": kind, kind: t[kind]}
        if t.get("annotations"):
            item["annotations"] = t["annotations"]
        out.append(item)
    return out


def notion_append(project: dict, line: str) -> None:
    """在專案卡片的目標欄位（預設「本週重點」）最後追加一行；不覆蓋原內容。
    例外：欄位整段只是占位文字（預設「本週不排工作」）時，直接以新任務取代。失敗丟 NotionError。"""
    cfg = _notion_config()
    if cfg is None:
        raise NotionError("Notion 未設定")
    try:
        page_id = _find_card(cfg, project)
        r = requests.get(f"{NOTION_API}/pages/{page_id}", headers=_headers(cfg["token"]), timeout=15)
        if r.status_code != 200:
            raise NotionError(f"讀取專案卡片失敗 HTTP {r.status_code}")
        prop = (r.json().get("properties") or {}).get(cfg["prop"])
        if not prop or prop.get("type") != "rich_text":
            raise NotionError(f"專案卡片沒有文字欄位「{cfg['prop']}」")
        existing = _clean_rich_text(prop.get("rich_text", []))
        if normalize(_plain(prop.get("rich_text", []))) in _placeholders():
            existing = []
        text = ("\n" if existing else "") + line
        chunks = [text[i:i + NOTION_TEXT_CHUNK] for i in range(0, len(text), NOTION_TEXT_CHUNK)]
        new = existing + [{"type": "text", "text": {"content": c}} for c in chunks]
        if len(new) > NOTION_RICH_TEXT_MAX:
            raise NotionError(f"「{cfg['prop']}」內容段落太多，無法再追加")
        r = requests.patch(f"{NOTION_API}/pages/{page_id}", headers=_headers(cfg["token"]),
                           json={"properties": {cfg["prop"]: {"rich_text": new}}}, timeout=15)
        if r.status_code != 200:
            raise NotionError(f"寫入專案卡片失敗 HTTP {r.status_code}")
    except requests.RequestException as e:
        raise NotionError(f"連不到 Notion（{type(e).__name__}）")


def sync_goal_to_notion(project: dict, goal: dict, week: str) -> dict:
    """回傳要寫回目標上的 Notion 狀態欄位。"""
    line = f"【{week.split('-')[-1]}｜老闆】{goal['text']}"
    try:
        notion_append(project, line)
        return {"notion_sync": "synced", "notion_error": None, "notion_synced_at": _now()}
    except NotionError as e:
        print(f"[BOSS_HUB] Notion 未同步：{e}")
        return {"notion_sync": "failed", "notion_error": str(e), "notion_synced_at": None}
    except Exception as e:  # 保險：Notion 任何錯誤都不能讓發佈失敗
        print(f"[BOSS_HUB] Notion 未同步（{type(e).__name__}）")
        return {"notion_sync": "failed", "notion_error": "Notion 同步發生錯誤", "notion_synced_at": None}


# ----------------- 寫入 -----------------
def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def week_key(d: Optional[date] = None) -> str:
    y, w, _ = (d or date.today()).isocalendar()
    return f"{y}-W{w:02d}"


def _goal_text(description: str) -> Tuple[str, Optional[str]]:
    full = (description or "").strip()
    if len(full) <= GOAL_TEXT_MAX:
        return full, None
    return full[:GOAL_TEXT_MAX - 1] + "…", full[:DETAIL_MAX]


def add_to_project(goals_mod, project_id: str, text: str, detail: Optional[str], hub_title: str,
                   matched_by: str, week: str) -> Tuple[Optional[dict], Optional[dict], Optional[str]]:
    """在專案的 week 加一個每週目標（呼叫端需持有 goals._LOCK；這裡自己載入與存檔）。
    回傳 (專案, 新目標或 None, 失敗原因)；同週同文字已存在時回傳 (專案, None, None)。"""
    data = goals_mod._load()
    p = next((x for x in data["projects"] if x["id"] == project_id), None)
    if p is None:
        return None, None, "專案已不存在"
    goals_mod._ensure_shape(p)
    if len(p["weekly_goals"].get(week, [])) >= MAX_WEEK_GOALS:
        return p, None, f"「{p['name']}」本週目標已達 {MAX_WEEK_GOALS} 項上限"
    extra = {"hub_title": hub_title, "matched_by": matched_by, "notion_sync": "pending"}
    if detail:
        extra["detail"] = detail
    new, skipped = goals_mod.append_weekly_goals(p, week, [text], BOSS_ACTOR, BOSS_SOURCE, extra)
    if new:
        goals_mod._save(data)
        return p, new[0], None
    # 同週同文字已存在：略過（冪等），不算失敗也不進待歸類
    return p, None, None


def _put_inbox(goals_mod, hub_title: str, text: str, detail: Optional[str], reason: str, week: str,
               candidates: Optional[List[str]] = None):
    data = goals_mod._load()
    inbox = data.setdefault("boss_inbox", [])
    inbox.append({
        "id": uuid.uuid4().hex[:10],
        "hub_title": hub_title[:200],
        "text": text,
        "detail": detail,
        "reason": reason,
        "candidates": candidates or [],
        "week": week,
        "created_at": _now(),
        "created_by": BOSS_ACTOR,
        "source": BOSS_SOURCE,
    })
    data["boss_inbox"] = inbox[-MAX_INBOX:]
    goals_mod._save(data)


def _set_goal_fields(goals_mod, project_id: str, goal_id: str, fields: dict):
    with goals_mod._LOCK:
        data = goals_mod._load()
        p = next((x for x in data["projects"] if x["id"] == project_id), None)
        if p is None:
            return
        for bucket in ("weekly_goals", "daily_goals"):
            for gs in p.get(bucket, {}).values():
                for g in gs:
                    if g["id"] == goal_id:
                        g.update(fields)
                        goals_mod._save(data)
                        return


def write_and_sync(goals_mod, project_id: str, text: str, detail: Optional[str], hub_title: str,
                   matched_by: str, week: str) -> Tuple[Optional[dict], Optional[str]]:
    """寫進專案本週目標，再同步 Notion。回傳 (新目標或 None, 失敗原因)。"""
    with goals_mod._LOCK:
        p, goal, err = add_to_project(goals_mod, project_id, text, detail, hub_title, matched_by, week)
    if goal is None:
        return None, err
    status = sync_goal_to_notion(p, goal, week)
    _set_goal_fields(goals_mod, p["id"], goal["id"], status)
    goal.update(status)
    goals_mod.log_event(BOSS_ACTOR, f"GOALS: Boss task added to [{p['name']}] {week} "
                                    f"matched_by={matched_by} notion={status['notion_sync']}")
    return goal, None


def process_boss_task(title: str, description: str) -> None:
    """
    背景執行（發佈的回應已經送出，看起來和一般發佈一樣）。
    只拿到名稱與需求；預算／暗號不會傳進來。
    """
    from app.routers import goals as goals_mod
    try:
        week = week_key()
        text, detail = _goal_text(description)
        hub_title = (title or "").strip()
        if not text:
            return
        projects = goals_mod._load().get("projects", [])
        p, how, reason, cands = classify(hub_title, text, projects)
        if p is not None:
            goal, err = write_and_sync(goals_mod, p["id"], text, detail, hub_title, how, week)
            if goal is not None or err is None:
                return
            reason = err
        with goals_mod._LOCK:
            _put_inbox(goals_mod, hub_title, text, detail, reason or "無法歸類", week, cands)
        goals_mod.log_event(BOSS_ACTOR, f"GOALS: Boss task waiting for manual assignment ({reason})")
    except Exception as e:
        # 不印出例外內容（可能帶有請求資料）
        print(f"[BOSS_HUB] 處理老闆任務失敗（{type(e).__name__}）")
