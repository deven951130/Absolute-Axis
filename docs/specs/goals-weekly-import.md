# 規格：每週目標匯入 API（`POST /api/goals/weekly-import`）

- 任務：零拓工程 T-20261128-15
- 狀態：草案（隨 PR 送審）
- 相關程式：`app/routers/goals.py`、`scripts/goals_sync.py`
- 相關測試：`tests/test_goals.py`、`tests/test_goals_sync.py`

## 1. 目的

文書每週五起草下週的週目標，老闆核准後，由排程任務用 `X-Goals-Token` 把週目標寫進專案目標頁。
現有 API 中，新增目標（`POST /api/goals/projects/{pid}/goals`）只允許管理員，排程 token 只能讀取與推送進度。
本規格新增一個**只能新增、不能修改**的匯入端點，讓排程 token 可以安全地寫入每週目標。

## 2. 驗證

- 沿用 `require_actor`：`X-Goals-Token` 與伺服器 `AXIS_GOALS_TOKEN` 相同，或管理員 JWT。
- 有帶 `X-Goals-Token` 但不正確 → `401`；伺服器沒設定 `AXIS_GOALS_TOKEN` 時任何 token 都 `401`。
- 未登入或非管理員 → `401`。
- 操作者名稱（`actor`）：token 為 `claude-sync`，管理員為其使用者名稱。

## 3. 請求

```json
{
  "week": "2026-W50",
  "source": "zeroneer goals/2026-W50.md",
  "projects": [
    {"name": "DeviceHub", "goals": ["Worker 上線", "補測試"]},
    {"project_id": "a1b2c3d4e5", "goals": ["文件更新"]}
  ]
}
```

| 欄位 | 規則 |
| --- | --- |
| `week` | 必填，ISO 週 `YYYY-Www`，週數 01–53（與既有 `_WEEK_RE` 相同）。格式錯誤 → `400`。 |
| `source` | 必填，1–200 字元（去頭尾空白後不可為空），記錄目標來源。 |
| `projects` | 必填，1–50 個專案項目。 |
| `projects[].project_id` | 選填。有填時優先用 id 對應。 |
| `projects[].name` | 選填。沒有 `project_id` 時用名稱對應（去頭尾空白、不分大小寫，與建立專案的同名判斷一致）。 |
| `projects[].goals` | 必填，1–20 項文字；每項 1–300 字元（去頭尾空白後不可為空，與 `GoalIn.text` 一致）。 |

- `project_id` 與 `name` 至少要有一個，否則 `422`。
- 任一專案超過 20 項 → `422`，**整個請求不寫入**（避免部分寫入）。
- 任何驗證錯誤（`400`／`422`）都不會寫入資料。

## 4. 寫入規則

1. **只新增**每週目標（寫入 `weekly_goals[week]`）。不刪除、不修改任何既有目標，也不能把目標標為完成（新目標一律 `done: false`）。
2. **略過重複**：同一專案、同一週，若已有文字相同的目標（去頭尾空白後完全相同），略過不新增。同一次請求內重複的文字也只新增一次。因此同一份資料重複執行結果相同（冪等）。
3. **找不到的專案**不自動建立，列在回應的 `not_found` 裡；其他專案照常寫入，HTTP 仍回 `200`。
4. 新增的目標欄位與既有目標相同（`id`、`text`、`done`、`done_at`、`done_by`、`note`、`created_at`），另外加上：
   - `created_by`：操作者（`actor`）
   - `source`：請求的 `source`
5. 不更新 `last_sync`（那是每日進度同步用的）。寫入事件記錄到系統日誌（`log_event`）。

## 5. 回應（200）

```json
{
  "status": "ok",
  "week": "2026-W50",
  "added": 3,
  "skipped": 1,
  "not_found": [{"name": "不存在的專案", "project_id": null}],
  "results": [
    {"project_id": "a1b2c3d4e5", "name": "DeviceHub", "added": 2, "skipped": 1}
  ]
}
```

- `added`／`skipped`：全部專案的新增與略過總數。
- `results`：每個有對應到的專案各一筆。

## 6. 命令列工具：`scripts/goals_sync.py weekly <json檔>`

- JSON 檔格式與第 3 節的請求相同；`projects` 項目通常只寫 `name`。
- 工具先 `GET /api/goals` 取得專案清單，用名稱（去頭尾空白、不分大小寫）對應出 `project_id` 後再送出；對應不到的保留 `name` 原樣送出，由伺服器列入 `not_found`。
- 只用 Python 標準函式庫；設定檔讀法與 User-Agent（`AbsoluteAxis-goals-sync/1.0`）沿用既有 `load_config()`／`api()`。
- 印出伺服器回應；若有 `not_found`，額外在 stderr 提醒。

## 7. 驗證項目（測試）

1. 錯誤 token → `401`；未授權 → `401`；正確 token 與管理員都可寫入。
2. 同一份資料送兩次，第二次全部略過；同一請求內重複文字只新增一次。
3. 單一專案超過 20 項 → `422` 且不寫入。
4. 找不到的專案列在 `not_found`，不會被建立。
5. 週 key 格式錯誤（例如 `2026-11-26`、`2026-W60`）→ `400`／`422`。
6. 新目標有 `created_by`、`source`，且 `done` 為 `false`；既有目標（含已勾選完成者）不被改動。
7. `goals_sync.py` 名稱對應：不分大小寫、對應不到時保留名稱。
