# 規格：接案中樞通知單主（成交與不成交都要通知）

- 任務：零拓工程 T-20261209-01（老闆指派：「我不管成接或不成接都要可以通知單主」）
- 狀態：草案（隨 PR 送審）
- 決定依據：專案負責人 2026-12-10 對三題的選擇——Q1 通知通道選「站內通知」、Q2 不成交的案件選「保留為已拒絕並顯示理由」、Q3 訪客選「發案時要填 Email」；另「匿名發案保留，表單多一行聯絡資訊」。專案負責人 2026-12-12：「只有管理者可以拒絕」（T-20261213-01）。
- 相關程式：`app/gig_notify.py`、`app/routers/gigs.py`、`app/database.py`（`Gig.contact_email`、`GigNotification`）、`app/main.py`（舊庫補欄位）、`static/js/gigs.js`、`static/components/views/gigs.html`
- 相關測試：`tests/test_gigs_notify.py`

## 1. 名詞

| 名詞 | 意思 |
| --- | --- |
| 單主 | 發案人 `Gig.creator`：登入使用者的帳號，或訪客（`Guest`） |
| 成交 | 有人承接：`Open → Assigned` |
| 不成交 | 管理員拒絕承接：`Open → Rejected` |

## 2. 哪些狀態改變要通知

| 事件 | 端點 | 通知種類 `kind` | 何時通知 |
| --- | --- | --- | --- |
| 成交 | `POST /api/gigs/{id}/accept` | `accepted` | 一定通知 |
| 不成交 | `POST /api/gigs/{id}/reject` | `rejected`（附理由） | 一定通知 |
| 完成 | `POST /api/gigs/{id}/complete` | `completed` | 標記完成的人不是單主時才通知（單主自己按的不通知自己） |
| 刪除 | `DELETE /api/gigs/{id}` | 不通知 | 只有單主或管理員能刪 |

老闆任務（預算等於暗號，`docs/specs/boss-hub-tasks.md`）不建立案件，不受本規格影響。

## 3. 不成交的案件

- **只有管理員能拒絕**（`require_admin`）：一般會員呼叫回 `403`，案件維持 `Open`、不產生通知；畫面上也不顯示「拒絕承接」按鈕。管理員自己發的案件不能拒絕（`400`），要撤回就用刪除。
- 拒絕時**不再刪除**案件：狀態改 `Rejected`，理由存進 `Gig.reject_reason`（去頭尾空白，最多 500 字）。
- 理由不可空白，空白回 `400`，案件維持 `Open`、不產生通知。
- `Rejected` 的案件不能再承接或再拒絕（現有「只能對 `Open` 操作」的檢查）。
- 前端：原本「已完成」分頁改名「已結束」，列出 `Completed` 與 `Rejected`；已拒絕的案件顯示「拒絕原因：…」，單主與管理員可以刪除。

## 4. 訪客單主

- 未登入發案必須填 `contact_email`，格式檢查：`^[^@\s]+@[^@\s]+\.[^@\s]+$`，最長 254 字元；不符回 `400`。
  檢查放在老闆暗號判斷之前，兩種發佈被擋時回應相同（維持 `boss-hub-tasks.md` §2.1）。
- 表單寫明用途：「只用來通知你案件被承接或未被承接的結果，不會公開。」
- `contact_email` **不出現**在公開列表 `GET /api/gigs`、也不寫進 log（發案 log 只記 `Guest`）。
- 原本的自由文字 `contact` 改為選填「其他聯絡」（手機、Line ID），顯示在案件上，但**只給登入者看**：未登入（或 token 無效）呼叫 `GET /api/gigs` 時 `contact` 一律是 `null`，案件其他欄位照常公開（老闆 2026-12-22 決定）。
- 舊庫：啟動時若 `gigs` 沒有 `contact_email` 欄位就自動新增（與 `reject_reason`、`contact` 同樣做法）。
- 舊的訪客案件沒有信箱：狀態照常改變，通知略過，只在伺服器輸出記一行。

## 5. 通知通道與資料

只做**站內通知**（不花錢、不對外寄送）。資料表 `gig_notifications`：

| 欄位 | 說明 |
| --- | --- |
| `gig_id` | 案件 id（案件刪除後通知仍保留，內文已含案件名稱） |
| `recipient` | 登入單主的帳號；訪客為空 |
| `recipient_email` | 訪客單主的 Email；登入單主為空 |
| `kind` | `accepted`／`rejected`／`completed` |
| `message` | 通知內文（見 §6） |
| `read` | 0／1 |
| `external_status` | 登入單主 `none`；訪客 `held`（待寄，未寄出） |
| `created_at` | 建立時間 |

API：

| 端點 | 權限 | 說明 |
| --- | --- | --- |
| `GET /api/gigs/notifications` | 登入 | 自己的通知，新到舊，最多 100 則 |
| `POST /api/gigs/notifications/{id}/read` | 登入 | 標為已讀；不是自己的回 `404` |
| `GET /api/gigs/notifications/outbox` | 管理員 | 訪客待寄通知預覽（含 Email 與 `external_status`）及開關狀態 |

前端：接案中樞列表下方「我的通知」（有通知才顯示），未讀可按「標為已讀」。

## 6. 通知內文

站內通知是站內文字，不是對外寄送：

- 成交：`你的案件「<名稱>」已由 <承接人> 承接。`
- 不成交：`你的案件「<名稱>」未被承接。原因：<理由>`
- 完成：`你的案件「<名稱>」已標記為完成。`

所有使用者輸入在前端一律用 `textContent` 顯示。

## 7. 對外寄送（預設關閉）

- 開關：環境變數 `GIG_NOTIFY_EXTERNAL`（`1/true/yes/on` 為開），**預設關閉**。
- 目前**沒有任何外部通道**（Email、Discord、LINE 都沒做）。開關打開也只在伺服器輸出記一行，紀錄維持 `held`，不寄出任何東西。
- 要真的寄給訪客單主，需要：選定通道（例如 Email 要 SMTP 帳號）、通知文字範本、寄件名義——都屬於對外溝通／可能花錢，**要專案負責人另外核准**後再開新任務實作。

## 8. 失敗處理

- 通知在狀態改變 `commit` 之後才建立；建立失敗會 rollback 通知本身並記一行，原本 API 照常回 `200`，案件狀態不受影響。

## 9. 驗證

`python -m pytest tests/test_gigs_notify.py`：成交通知、不成交保留＋理由＋通知、拒絕僅管理員（會員 403、未登入 401、發案人也不行）、理由空白擋下、完成只在別人標記時通知、通知只有本人看得到與標已讀、訪客 Email 必填與格式、Email 不在公開列表、其他聯絡只給登入者看、其他聯絡選填、訪客待寄不寄出（開關開也一樣）、待寄預覽僅管理員且開關預設關、舊訪客案件略過、通知失敗不影響 API、Email 格式表。

## 10. 未決

- 外部通道（§7）。
