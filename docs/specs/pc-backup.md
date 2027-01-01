# 電腦備份規格（/pc-backup，只限管理員）

把自己電腦上指定的資料夾，自動備份到 Axis。

程式：`app/pc_backup.py`（路徑、存放）、`app/routers/pc_backup.py`（API）、`static/js/pc-backup.js`（網頁）、`static/agent/axis_backup.pyw`（Windows 備份程式）、`tools/hub/`（打包與發佈到 Onei Hub）。
測試：`tests/fullapp/test_pc_backup.py`、`tests/fullapp/test_pc_backup_hub.py`。

## 1. 範圍
- 網頁讀不到使用者的硬碟，所以由電腦上的備份程式負責選資料夾、定時執行與上傳。
- 第一版是**單向**：電腦 → Axis。**不含**：舊版本、在網頁刪除備份、整個資料夾一次還原、多人使用。

## 2. 存放位置（和私有雲分開）
- `NAS_ROOT/.pc-backup/<電腦代碼>/<磁碟機代號>/<原本的路徑>`，例：`…/C/Users/me/文件/a.docx`。
- 不會出現在私有雲的檔案清單，也不算進私有雲的個人容量。檔案保持原樣，不打包、不加密。
- 伺服器硬碟至少保留 10 GB；不夠時回 507，備份程式停下並回報失敗。

## 3. 備份行為
- 用「大小＋修改時間」判斷有沒有變，只傳有變的檔案。
- 檔案變了：新內容收完、核對無誤後才取代舊的。傳到一半中斷不會弄壞已有的備份，下次從中斷處續傳。
- **電腦上刪掉的檔案，備份會留著。**
- 每段 8 MB（伺服器上限 16 MB），每段核對 SHA-256。所以經 Cloudflare 也能傳超過 100 MB 的檔案。
- 不備份：捷徑型資料夾（symlink／junction）、資源回收筒、系統分頁檔、備份程式自己的設定；只在線上的 OneDrive 檔案會略過並計數（讀取會觸發下載）。

## 4. 連線碼
- 管理員在網頁新增電腦時產生，格式 `<網址>#axb_…`，只顯示一次；伺服器只存 SHA-256。
- 只能用來上傳到那一台電腦的備份區：不能登入網站、不能讀取、不能刪除。
- 停用後立刻失效，已備份的檔案保留。擁有者被停權或不再是管理員時也會失效。
- 刪除帳號時，該帳號的電腦備份會和私有雲檔案一起刪除（與現有刪除帳號的行為一致）。
- 備份程式只接受 https；http 只允許本機、內網與 Tailscale 位址。

## 5. API
| 方法與路徑 | 身分 | 用途 |
| --- | --- | --- |
| `GET /api/pc-backup` | 管理員 | 自己的電腦、上次備份結果、剩餘空間 |
| `POST /api/pc-backup/devices` | 管理員 | 新增電腦，回傳一次性的金鑰 |
| `POST /api/pc-backup/devices/{id}/disable` | 管理員 | 停用金鑰 |
| `GET /api/pc-backup/devices/{id}/files?path=` | 管理員 | 瀏覽備份 |
| `POST /api/pc-backup/devices/{id}/ticket` | 管理員 | 取得 10 分鐘內有效、只能下載該檔的網址 |
| `GET /api/pc-backup/download?t=` | 票證 | 下載（一律當附件） |
| `GET /api/pc-backup/agent/me` | 連線碼 | 測試連線 |
| `POST /api/pc-backup/agent/check` | 連線碼 | 送出最多 500 個檔案的大小與時間，回傳要傳哪些、從哪裡續傳 |
| `POST /api/pc-backup/agent/upload` | 連線碼 | 傳一段；位置不對回 409 與目前收到的長度 |
| `POST /api/pc-backup/agent/report` | 連線碼 | 回報開始與結果 |

## 6. 狀態
- `ok` 全部成功、`partial` 有檔案或資料夾沒備份到、`error` 中途停止、`running` 進行中。
- 進行中但超過 10 分鐘沒有動靜，顯示為「中斷」。
- 「上次完整成功」只在 `ok` 時更新。

## 7. Onei Hub 安裝版
備份程式有兩種取得方式，用的是同一支 `axis_backup.pyw`：從網頁單獨下載（要自備 Python，不會自動更新），或從 Onei Hub 安裝（內附 Python，由 Hub 更新）。

### 安裝與更新
- 設定、連線碼、紀錄都在 `~/.axis-backup`，不在安裝資料夾，所以更新或重裝不會遺失。
- Hub 更新時會刪掉整個安裝資料夾，因此**排程不能直接執行安裝資料夾裡的程式**。程式會複製一份到 `~/.axis-backup/agent/<版本>/`，排程執行那一份。
- 每次排程執行時先比對安裝資料夾：Hub 已更新就核對 SHA-256、換成新版並由新版接著備份。核對不符或換版失敗時，繼續用舊版備份，下次再試。
- 從 Hub 開啟視窗時也會檢查；重裝或換安裝位置後，排程會自動恢復。
- 安裝資料夾不見超過一天才當成解除安裝，並移除排程。`~/.axis-backup` 會留著。
- 新版由使用者在 Hub 按「更新」安裝；備份程式本身不會從網路下載程式來執行。

### 發佈（在 Windows、python.org 的 64 位元 Python）
1. 改 `axis_backup.pyw` 的 `VERSION`（`1.0.1` 這種格式，只能往上加）。
2. `python tools/hub/publish.py --title "公告標題" --notes "更新說明"`：打包，上傳到伺服器暫存資料夾檢查，印出會改什麼後刪掉暫存；線上不變。
3. 同一個指令加 `--go` 才會發佈。
- 第一次會新增軟體（`tools/hub/catalog-entry.json` 與 `assets/`）；之後只改這個軟體的 `release` 與 `news`，其他軟體不動。
- 順序：安裝檔 → 增量更新資料 → `sha256sums.txt` → 備份並替換 `catalog.json`。目錄最後才換，中途失敗時使用者看到的還是舊版。
- 拒絕發佈：Axis 網站還沒有電腦備份功能、版本沒有變大、同檔名的安裝檔內容不同、目錄在過程中被別人改過。
- 換封面、簡介要照 Onei Hub 的維護手冊改線上目錄；圖片要用新檔名。
