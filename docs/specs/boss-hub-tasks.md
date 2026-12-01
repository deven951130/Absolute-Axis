# 規格：接案中樞的老闆任務（發佈即寫入專案目標並同步 Notion）

- 任務：零拓工程（老闆直接指派，2026-12-01）
- 狀態：草案（隨 PR 送審）
- 相關程式：`app/boss_hub.py`、`app/routers/gigs.py`（`POST /api/gigs`）、`app/routers/goals.py`（待歸類、Notion 重試）、`static/js/goals.js`
- 相關測試：`tests/test_boss_hub.py`
- 依循：`docs/specs/goals-weekly-import.md` §4 的寫入規則（只新增、同週同文字略過、每專案 20 項上限、找不到專案不建立、記錄 `created_by`／`source`）

## 1. 目的

接案中樞的「發佈案件」表單（名稱、需求、預算）其他人也會用。老闆要能用同一個表單直接給專案派任務：
「預算」等於老闆與 AI 約定的暗號時，這筆不是委託案件，而是**老闆的任務**——寫進專案目標頁該專案的本週目標，
並同步到 Notion「📁 專案」資料庫的對應卡片。

## 2. 暗號

| 項目 | 規則 |
| --- | --- |
| 來源 | 只從伺服器環境變數讀：`BOSS_TASK_CODE_SHA256`（建議，SHA-256 十六進位）優先；沒有時用 `BOSS_TASK_CODE`（明碼）。 |
| 停用 | 兩者都沒設定（或只有空白）→ 功能停用，所有發佈都是一般委託。`BOSS_TASK_CODE_SHA256` 格式錯誤（不是 64 個十六進位字元）→ 停用，不退回明碼。 |
| 比對 | 預算與暗號都先正規化（整數字串去頭尾空白、去前導 0），取 SHA-256 後用 `hmac.compare_digest` 比較（常數時間）。 |
| 保密 | 暗號不得出現在程式碼、測試、文件、commit、log。`.env.example` 只留空欄位與說明。測試用的暗號在執行時隨機產生。 |
| 預算 | 老闆任務的預算值不寫進資料庫、目標檔或 log（背景工作只拿到名稱與需求）。 |

### 2.1 對其他使用者不可分辨

- 回應與一般發佈相同：HTTP 200，`{"status": "ok", "id": <整數>}`；`id` 為目前最大案件 id + 1。
- 驗證順序相同：訪客沒有聯絡方式時，不論預算為何都回同樣的 `400`。
- 歸類、寫入、Notion 同步都在回應送出後的背景工作（FastAPI `BackgroundTasks`）執行，回應時間不受模型或 Notion 影響。
- 已知限制：老闆任務不會出現在公開列表（需求本身），所以有心人可以「發佈 → 看列表」逐一猜。預算欄位只能是整數，
  **暗號請用 9 位數以上的隨機數字**；猜錯的每一次都會變成公開的一般委託，管理員看得到。

## 3. 自動歸類（名稱 → 專案）

1. **確定性比對**（正規化：NFKC 全形轉半形、不分大小寫、去空白與標點）：
   1. 完全相同且只有一個 → `matched_by: "exact"`
   2. 輸入是專案名稱的一部分（或反過來，長度 ≥ 2）且只有一個 → `"partial"`
   3. `difflib` 相似度 ≥ 0.8，且領先第二名 ≥ 0.1 → `"fuzzy"`
2. 比對不出來才問本機 Ollama（模型：`BOSS_HUB_AI_MODEL`，預設 `AXIS_AI_DEEP_MODEL`）：
   - 用 JSON schema 限定輸出：`project_id` 只能是現有專案 ID 或 `"none"`，另回 `confidence`（0–1）。
   - 回傳的 ID 不在清單、`confidence` 低於 `BOSS_HUB_AI_MIN_CONFIDENCE`（預設 0.7）、連不到、逾時、輸出不是 JSON → 不歸類。
   - 成功時 `matched_by: "ai:<信心>"`。模型只選 ID，寫入由程式碼負責。
3. 不歸類 → 放進「待歸類」（§5），**不猜、不建立新專案**。
   - 名稱同時像好幾個專案（完全相同或部分比對對到多個，或模糊比對前幾名差距小於 0.1）時，
     原因寫「對到多個專案（A、B）」，並把候選專案名稱記在 `candidates`；模型信心不足時原因後面也會附上候選。

## 4. 寫入專案目標

- 預設寫入該專案**本週**（伺服器時區的 ISO 週，例如 `2026-W49`）的**每週目標**，沿用 `goals.append_weekly_goals`
  （與 `POST /api/goals/weekly-import` 共用）。
  - 選每週目標的理由：表單沒有日期欄位；任務粒度通常是一週內完成；weekly-import 規格與 Notion「本週重點」都是週為單位。
- 目標文字 = 「需求」去頭尾空白。超過 300 字（`GoalIn.text` 上限）時截成 299 字加「…」，完整內容（最多 4000 字）放 `detail`。
- 新目標欄位：既有欄位（`id`、`text`、`done: false`、`done_at`、`done_by`、`note`、`created_at`）＋
  `created_by: "boss"`、`source: "boss-hub"`、`hub_title`（名稱欄原文）、`matched_by`、`notion_sync`、`notion_error`、`notion_synced_at`、（必要時）`detail`。
- 同專案同週已有相同文字 → 略過（冪等），不進待歸類。
- 該專案本週目標已有 20 項 → 不寫入，放進待歸類（原因註明「已達上限」）。
- 寫入後記一筆系統日誌（`log_event`，操作者 `boss`）：只含專案名稱、週次、比對方式與 Notion 狀態；不含暗號與預算。

## 5. 待歸類（`boss_inbox`）

- 存在 `project-goals.json` 的 `boss_inbox` 陣列（沒有項目時不存在這個 key），最多保留 200 筆。
  每筆：`id`、`hub_title`、`text`、`detail`、`reason`、`candidates`（候選專案名稱，可能是空的）、`week`、`created_at`、`created_by: "boss"`、`source: "boss-hub"`。
- `GET /api/goals` 會一併回傳（管理員或排程 token 可讀）。專案目標頁在頂端顯示「待歸類任務」區塊；有候選專案時，選單把候選排在最前面。
- `POST /api/goals/boss-inbox/{id}/assign`（僅管理員），body `{"project_id": "..."}`：
  寫進該專案**指定當下的本週**每週目標（`matched_by: "manual:<管理員>"`），同步 Notion，成功後移出待歸類。
  專案不存在 → `404`；達上限 → `400`（項目留在待歸類）。
- `DELETE /api/goals/boss-inbox/{id}`（僅管理員）：捨棄。找不到 → `404`。

## 6. 同步 Notion「📁 專案」

- 設定（都在伺服器環境變數，不進 repo）：

| 變數 | 說明 |
| --- | --- |
| `NOTION_TOKEN` | Notion internal integration token（integration 需分享給「📁 專案」資料庫） |
| `NOTION_PROJECTS_DB_ID` | 「📁 專案」資料庫 ID |
| `NOTION_GOAL_PROPERTY` | 要追加的文字欄位，預設 `本週重點`（欄位型別需為 rich_text） |
| `NOTION_PLACEHOLDER_TEXTS` | 占位文字，多個用 `|` 分隔，預設 `本週不排工作` |
| `NOTION_PROJECT_MAP` | JSON：專案名稱或專案 ID → Notion 卡片 page id |
| `NOTION_PROJECT_MAP_FILE` | 同上，改用 JSON 檔；預設 `app/notion-project-map.json`（不進 git，範本 `app/notion-project-map.example.json`） |

- 對應卡片：先查對應設定；沒有時查詢資料庫，找標題欄（type 為 title 的欄位）正規化後與專案名稱相同的卡片，必須剛好一張。
- **追加不覆蓋**：讀出欄位現有的 rich_text（保留樣式）→ 在最後加一段 `\n【W49｜老闆】<目標文字>` → 寫回。
  超過 Notion 的 100 段上限時不寫入、標記失敗。
- **占位文字例外**：欄位**整段**（正規化後）等於占位文字（預設「本週不排工作」）時，視為沒有內容，新任務直接取代，
  避免出現「本週不排工作」緊接著老闆任務的矛盾內容。欄位裡還有其他文字時一律追加，不刪任何字。
- 使用 Notion 官方 REST API（`Notion-Version: 2022-06-28`），每個請求逾時 15 秒。
- **失敗不影響發佈**：沒設定、找不到卡片、API 錯誤、連線失敗 → 伺服器目標照常寫入，目標標記
  `notion_sync: "failed"` 與 `notion_error`（不含 token）。專案目標頁顯示「Notion 未同步」，按一下可重試
  （`POST /api/goals/projects/{pid}/goals/{gid}/notion-sync`，僅管理員、只限 `source: "boss-hub"` 的每週目標）。
  營運長每天 07:46 會用 Notion 連接器篩出 `source: boss-hub` 且 `notion_sync != "synced"` 的目標補同步。

## 7. 驗證項目（測試）

1. 暗號：明碼與雜湊兩種設定都能比對；未設定、空白、雜湊格式錯誤 → 停用；比對使用 `hmac.compare_digest`。
2. 暗號正確 → 不建立委託、公開列表看不到、寫進本週目標（`created_by: boss`、`source: boss-hub`）；回應格式與一般發佈相同；訪客驗證錯誤相同。
3. 暗號錯誤或未設定 → 一般委託。
4. 歸類：完全／全形／部分／打錯字可比對；對到多個不猜，原因列出候選專案（例如 Dream → Dream-Hammer、Dream-Frontline）；確定性成功時不呼叫模型；模型信心足夠才採用；
   信心不足、對不上、模型回清單外 ID、模型離線 → 待歸類，且不建立新專案。
5. 待歸類：管理員指定後寫入並移出；可捨棄；非管理員 `403`。
6. 同週同文字略過；本週 20 項上限 → 待歸類；過長需求截斷並保留 `detail`。
7. Notion：追加不覆蓋（保留原內容與樣式）、整段只有占位文字時取代、占位文字只是其中一部分時仍追加、對應設定優先於標題比對；API 失敗或連線失敗時伺服器目標仍寫入並標記未同步；可重試；一般目標不能重試。
8. 暗號、預算、Notion token 不出現在 log、stdout、目標檔、資料庫；`.env.example` 的相關欄位都是空值。
