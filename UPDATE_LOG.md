### [V68] - 2026-12-22 更新日誌

#### 櫻花晝夜主題（只改前端）
- **[新增] `static/css/axis-theme.css`、`static/assets/axis-bg-*.webp`**：夜版（星空櫻花，深色）與晝版（日出櫻花，淺色）的色票、玻璃面板與背景，桌機 1920×1080、手機 1080×1920 各一張。以 `html[data-theme="night"|"day"]` 切換；圖載入前先顯示同色調漸層，只下載目前用得到的那一張。
- **[修改] 主題切換**：第一次開啟跟隨系統深淺色，之後記住使用者的選擇（沿用 `axis-bg-mode`，舊設定不變）。圖表會跟著換色。
- **[修改] 全站配色**：按鈕、連結、選取狀態統一用薄荷綠（夜）／深青（晝），櫻花粉與領巾黃點綴；預設強調色「系統藍」改為「薄荷」，其他自選強調色保留。面板改用毛玻璃，文字對比依背景圖實測調整。
- **[修改] 登入頁**：背景圖完整呈現，卡片在橫式靠左、直式靠下，不壓到人物的臉。
- **[修改] 導覽圖示**：側邊欄 14 個與手機分頁列全部重畫成同一套雙色圖示。

### [V67] - 2026-12-22 更新日誌

#### 全站版面更新：夜空舞台（只改前端版面與互動，不動認證、API、資料邏輯）
- **[新增] `static/css/stage.css`、`static/js/stage.js`**：疊在 `index.css` 之上的視覺層。固定的極光／星空／行星弧光背景，每頁依導覽圖示色轉場；總覽主卡天空依時段變化；標題改用 Noto Serif TC。
- **[新增] `static/vendor/motion/`**：Motion 15.0.3（MIT，官方檔案未修改，自行託管），負責換頁、卡片與彈窗進場。
- **[修改] 14 個檢視、8 個彈窗、2 個選單**：移除大量 inline 樣式與 emoji；手機的帳號表格改成逐筆卡片。登入頁沿用原本玻璃卡，換新背景。
- **[新增] 載入／空白／錯誤狀態**：骨架畫面、`axisState()`（錯誤附「再試一次」）；即時資料中斷時保留最後數字並顯示橫幅，相同錯誤訊息不再重複跳出。
- **[無障礙]** 側欄可用鍵盤操作；彈窗有對話框語意、Esc 關閉、焦點圈住並歸還；按鈕與文字對比調整。遵守 `prefers-reduced-motion`，另在「系統設定 › 主題與外觀」新增「動態效果」開關（存在瀏覽器）。

### [V66] - 2026-12-16 更新日誌

#### 接案中樞：只有管理員可以拒絕案件
- **[修改] `POST /api/gigs/{id}/reject`**（`app/routers/gigs.py`）：只限管理員，一般會員回 403；前端（`static/js/gigs.js`）一般會員看不到「拒絕承接」按鈕。規格見 `docs/specs/gig-notify.md` §3。
- **[測試] `tests/test_gigs_notify.py`**：新增 2 項。

### [V65] - 2026-12-11 更新日誌

#### 接案中樞：成交與不成交都通知單主
- **[新增] 站內通知**（`app/gig_notify.py`、`app/routers/gigs.py`、新資料表 `gig_notifications`）：案件被承接、被拒絕、由別人標記完成時，替單主建立一則通知；登入單主在接案中樞「我的通知」查看並標為已讀（`GET /api/gigs/notifications`、`POST /api/gigs/notifications/{id}/read`，只看得到自己的）。通知失敗不影響原本的操作。規格見 `docs/specs/gig-notify.md`。
- **[修改] 不成交保留**：`POST /api/gigs/{id}/reject` 不再刪除案件，改成狀態「已拒絕」並保存理由（理由不可空白）；前端「已完成」分頁改名「已結束」，同時列出已完成與已拒絕。
- **[修改] 訪客發案要填 Email**：只用來通知案件結果，不出現在公開列表與 log；原本的聯絡欄改為選填「其他聯絡」。舊庫自動新增 `gigs.contact_email` 欄位。
- **[新增] 訪客待寄預覽** `GET /api/gigs/notifications/outbox`（僅管理員）。對外寄送開關 `GIG_NOTIFY_EXTERNAL` 預設關閉，目前也沒有外部通道，不會寄出任何信。
- **[測試] `tests/test_gigs_notify.py`**（18 項）。

### [V64] - 2026-12-04 更新日誌

#### 合併到 main 後自動部署
- **[新增] `scripts/auto_deploy.py`**：主機 systemd timer 每 5 分鐘檢查 `origin/main`；有新 commit 時先在乾淨工作樹（不含 `.env`）建映像跑全套測試，**通過才** `git merge --ff-only` 並 `docker compose up -d --build axis-server`；重啟或健康檢查失敗就 `git reset --keep` 回到舊 commit 重啟舊版。伺服器有未提交修改、版本分岔、連不到 GitHub 時只留紀錄不動作；同一個失敗的 commit 不重試。規格見 `docs/specs/auto-deploy.md`。
- **[新增] `deploy/`**：`axis-auto-deploy.service`／`.timer` 與啟用步驟 `deploy/README.md`（需老闆在伺服器上安裝）。
- **[新增] `GET /api/admin/deploy-status`**（`app/routers/deploy.py`，僅管理員）與「帳號管理」頁上方的最後部署 commit／時間。紀錄在伺服器本機 `.deploy/`（已加入 `.gitignore`）。
- **[新增] `requirements-dev.txt`**：測試用相依（pytest、httpx），測試閘門使用；正式映像不變。

### [V63] - 2026-12-04 更新日誌

#### 密碼雜湊改直接用 bcrypt，移除 passlib
- **[修正] `app/utils.py`**：`get_password_hash`／`verify_password` 改直接呼叫 `bcrypt`，不再經過 passlib 1.7.4（passlib 已停止維護，與 bcrypt 4.1 以上不相容）。密碼以 UTF-8 bytes 截到 72 bytes（與舊行為相同），既有 `$2b$` 雜湊不用重設即可登入；雜湊格式錯誤時回傳密碼錯誤，不回 500。
- **[相依] `requirements.txt`**：移除 `passlib[bcrypt]`，`bcrypt==3.2.0` 不變。
- **[測試] `tests/test_password_hash.py`**：雜湊往返、超過 72 bytes 的中文密碼、舊雜湊相容、格式錯誤的雜湊。

### [V62] - 2026-12-01 更新日誌

#### 接案中樞：老闆任務直接寫進專案目標並同步 Notion
- **[新增] 老闆任務**（`app/boss_hub.py`、`app/routers/gigs.py`）：發佈案件時「預算」等於伺服器設定的暗號，就不建立委託案件，改在背景把「需求」寫進專案本週的每週目標（`created_by: boss`、`source: boss-hub`）。回應與一般發佈相同，公開列表看不到；暗號只從 `.env` 讀（建議存 SHA-256），常數時間比較，預算值不存、不記 log。規格見 `docs/specs/boss-hub-tasks.md`。
- **[新增] 自動歸類**：「名稱」先用正規化後的完全／部分／模糊比對對應專案，比對不出來才問本機 Ollama（只能回清單中的專案 ID）；信心不足或對不上就放進「待歸類」，不猜、不建立新專案；同時像好幾個專案時（例如只打「Dream」），原因列出候選專案，選單把候選排在最前面。
- **[新增] 專案目標頁「待歸類任務」**：管理員選專案後加入本週目標；老闆任務顯示「老闆」標籤，Notion 沒同步的顯示「Notion 未同步」（可按一下重試）。
- **[新增] Notion 同步**：用官方 API 把目標追加到「📁 專案」資料庫對應卡片的「本週重點」（不覆蓋；欄位整段只有「本週不排工作」這類占位文字時才直接取代，可用 `NOTION_PLACEHOLDER_TEXTS` 設定）；沒設定或失敗不影響伺服器寫入。
- **[重構] `goals.append_weekly_goals`**：weekly-import 的寫入邏輯抽成共用函式，行為不變。
- **[設定] 新環境變數**：`BOSS_TASK_CODE_SHA256`／`BOSS_TASK_CODE`、`BOSS_HUB_AI_*`、`NOTION_TOKEN`、`NOTION_PROJECTS_DB_ID`、`NOTION_GOAL_PROPERTY`、`NOTION_PLACEHOLDER_TEXTS`、`NOTION_PROJECT_MAP`／`NOTION_PROJECT_MAP_FILE`；已加入 `docker-compose.yml` 與 `.env.example`（只有空欄位）。

### [V61] - 2026-11-29 更新日誌

#### 專案目標：排程 token 可匯入每週目標
- **[新增] `POST /api/goals/weekly-import`**（`app/routers/goals.py`）：排程 token（`X-Goals-Token`）或管理員可匯入每週目標。只新增、不刪除／修改／勾選完成；同專案同週文字相同者略過（可重複執行）；每專案每次最多 20 項（超過整筆拒絕）；找不到的專案回報在 `not_found`、不自動建立；新目標記錄 `created_by` 與 `source`。規格見 `docs/specs/goals-weekly-import.md`。
- **[新增] `scripts/goals_sync.py weekly <json檔>`**：用專案名稱對應 project_id 後送出，沿用既有設定檔與 User-Agent。

### [V60] - 2026-11-28 更新日誌

#### 核心助手啟用：本機 Ollama 雙模型分工
- **[新增] 核心助手（`/axai`）**：原本的「尚未開放」頁換成對話介面（`static/components/views/assistant.html`、`static/js/assistant.js`），僅管理員可見。
- **[新增] 後端 `app/routers/assistant.py`（`/api/assistant/status`、`/api/assistant/ask`）**：依關鍵字分流——伺服器狀態（CPU、記憶體、磁碟、開機時間、Minecraft）交給 `qwen2.5:0.5b`；公司營運（接案、反饋、會員）與專案進度（專案目標）交給 `qwen2.5:7b`。小模型只拿得到伺服器資料，不會看到營運資料；模型只回答、不執行任何操作。
- **[設定] 新環境變數**：`AXIS_OLLAMA_URL`（預設 `http://127.0.0.1:11434`）、`AXIS_AI_FAST_MODEL`、`AXIS_AI_DEEP_MODEL`；已加入 `docker-compose.yml`。Ollama 若不在 axis-server 同一台主機，需在 `.env` 設定 `AXIS_OLLAMA_URL`。

### [V59] - 2026-07-11 更新日誌

#### Minecraft 伺服器 Watchdog 死鎖修復（P0）
- **[修復] 停用 Minecraft 內建 Watchdog 監視器**：為徹底解決 DeceasedCraft 等大型模組包因啟動載入時間過長（超過 60 秒）觸發 Minecraft 內建 Watchdog 機制強制終止 JVM，導致 Linux 核心釋放 12 GB 記憶體時引發跨 CPU TLB shootdown 中斷（IPI）互鎖之 hard lockup 當機問題。我們在 PVE 宿主機開機時成功以自動腳本連入，將 `/root/minecraft/server.properties` 中的 `max-tick-time` 參數修改為 `-1` 並重新啟動 LXC 102 容器。此修改將完全停用內建 Watchdog，允許伺服器有充足時間完成重載與世界生成，並從源頭避免了系統記憶體回收造成的死鎖。
- **[優化] 後端自動注入 max-tick-time=-1 機制**：修改 `app/routers/minecraft.py` 中的 `_deploy_pack_to_lxc` 部署邏輯。當管理員點擊「切換部署」或上傳新模組包時，系統在解壓並生成 `server.properties` 後，會自動且強制將 `max-tick-time` 改為 `-1`，確保未來切換至任何新模組包（如 DeceasedCraft）均能自動套用此設定，徹底預防設定被覆蓋導致的死鎖復發。
- **[修復] 解決解壓縮（unzip）Paramiko 緩衝區卡死與驗證機制**：修正 `_deploy_pack_to_lxc` 中執行 `unzip` 時，由於輸出解壓路徑過多導致 Paramiko 輸出緩衝區填滿，造成進程永久卡死的 Bug。將 `unzip` 輸出重導向至 `/dev/null`，並加入對 `recv_exit_status()` 的狀態驗證（若 exit code 非 0 則拋出異常），大幅提升部署腳本的健全度。
- **[優化] 調整宿主機 Watchdog 超時閾值解決 JVM 退場死鎖**：針對雙路 Xeon 處理器在 JVM 退場釋放大量記憶體（12 GB）時，因核心 lazy vmap 回收與跨 CPU TLB shootdown 產生極為密集的 IPI 廣播導致的 watchdog 誤判定死鎖問題，我們已將 PVE 宿主機的 `kernel.watchdog_thresh` 調大至 `40` 秒，並寫入 `/etc/sysctl.conf` 以永久生效。
- **[修復] 實現 Forge 與 NeoForge 版本動態探測**：重構 `app/routers/minecraft.py` 中的 `run.sh` 生成邏輯。由原本寫死 Forge 與 NeoForge 的版本路徑（如 `1.20.1-47.4.0`）改為動態列出並讀取 `/root/minecraft/libraries` 底下實際存在的核心版本目錄，徹底排除因版本號不符導致 Java 無法開啟 `unix_args.txt`進而引發啟動無限重試失敗的 Bug。
- **[修復] 修正 python 一行式語法錯誤改採 Here Document 寫入與狀態檢查**：修正 `run_sh_cmd` 在 Python 一行式（`-c` 參數）下使用分號串接 `if/else` 縮排結構導致的 `SyntaxError`。改以 Here Document 將生成指令寫入臨時檔案 `/tmp/gen_run.py` 執行，並加入 exit status 檢查，防範錯誤被靜默忽略。

### [V58] - 2026-06-26 更新日誌

#### Minecraft 伺服器多版本核心動態切換與修復（P0）
- **[修復] 多版本核心動態切換（DeceasedCraft 1.20.1 / 你好新蒸程 1.21.1）**：解決當使用者在網頁切換至不同 Minecraft 版本的模組包時，底層啟動腳本與 libraries 未自動更換導致的反覆崩潰。後端 `_deploy_pack_to_lxc()` 在解壓重整完畢後，加入「動態探測模組版本並生成 `run.sh`」機制，自動偵測模組版本並產生對應的核心啟動引導檔，實現真正的跨版本無縫切換。我們已手動於 LXC 容器內安裝 DeceasedCraft 所需的 1.20.1 Forge 核心並順利啟動伺服器。

### [V57] - 2026-06-19 更新日誌

#### Minecraft 伺服器世界獨立化與磁碟掛載（P0）
- **[新增] 6TB HDD 實體磁碟掛載**：停止 Minecraft 伺服器與 Proxmox LXC 102 容器，將 6TB 機械硬碟（`sdb1`）對應的 `NAS-Data` 儲存區，透過 Bind Mount 掛載點直接掛載至容器內的 `/root/minecraft/simplebackups`（備份目錄）與 `/root/minecraft_worlds`（世界存檔目錄），提供 6TB 的世界存檔與備份空間。
- **[新增] 每個模組包獨立世界資料夾**：重構後端 `app/routers/minecraft.py`，取消原本在模組包部署與切換時透過物理移動地圖資料夾的高風險邏輯，改為動態修改 `/root/minecraft/server.properties` 中的 `level-name` 為 `world_{slug}`，使每個模組包均有專屬世界資料夾（如 `world_香草紀元`）。
- **[新增] 歷史存檔安全遷移與相容**：在 API 中加入過渡機制。切換模組包時，若偵測到舊備份路徑（`/root/minecraft_worlds/{slug}`）有世界存檔，自動搬移過渡至新專屬資料夾；且若根目錄有殘留之 `/root/minecraft/world` 亦能安全重命名為當前模組包的世界資料夾，確保存檔永不遺失。
- **[修復] 中文世界資料夾與 Java 崩潰防範**：修正舊版本使用中文模組包檔名（如「你好新旅程」）進行 slug 轉換時包含中文字元，導致 Java (nio) 在載入世界路徑時丟出 `InvalidPathException` 而重啟死循環的 bug。透過 `_pack_slug()` 重構過濾規則，移除非 ASCII 字元，僅保留英數字、點與減號，並附加 MD5 唯一特徵值確保無損唯一性，並手動完成存檔遷移。

### [V56] - 2026-06-18 更新日誌

#### Minecraft 模組包獨立世界系統（P0）
- **[新增] 每包獨立世界存檔**：在 LXC 容器上建立 `/root/minecraft_worlds/{pack_slug}/` 目錄存放各模組包的地圖存檔（包含 `world`、`world_nether`、`world_the_end`、`DIM-1`、`DIM1`）。切換模組包時，系統將自動保存目前包的地圖，並還原目標包的地圖，若無舊存檔則自動生成全新地圖。
- **[新增] 切換重置地圖與二次確認**：前端切換模組包改為兩步確認，先確認是否切換（包含說明會自動備份/還原世界），若目標包已有存檔地圖，再詢問是否要刪除存檔並重置地圖。
- **[新增] 函式庫地圖狀態標籤**：前端選單清單中，動態顯示每個模組包的存檔狀態，顯示「🗺 有地圖存檔」或「✨ 全新地圖」徽章，提供直覺的管理視野。
- **[修復] 模組包目錄多層嵌套與中文檔名解壓亂碼問題**：為解決 ZIP 解壓後因為中文檔名變成 Unicode 十六進位編碼名稱（如 `#U4f60#U597d...`）或多層嵌套，導致 `mods` 及 `config` 未能處於正確位置的問題，於部署解壓後加入「自動重整目錄結構」機制。藉由 awk 依路徑深度尋找最淺層的 `mods` 資料夾並將其所有內容搬移至根目錄下，同時清理臨時資料夾，保證伺服器能順利讀取模組順利開機。

#### Minecraft 大型伺服器包上傳修復（P0）
- **[修復] uvicorn HTTP body size 限制**：修改 `run.py`，加入 `h11_max_incomplete_event_size=2GB` 參數，解決 877MB+ 模組包上傳因預設 1MB body 限制被截斷的根本原因。同時設定 `timeout_keep_alive=600` 確保大檔案傳輸期間連線不中斷。
- **[新增] 上傳即時進度條**：重構 `static/js/multiverse.js` 的 `handleFileSelected` 函數，以 `XMLHttpRequest` 取代原有的 `fetch` 方式，接入 `xhr.upload.onprogress` 事件，實作全螢幕進度覆蓋層（Overlay），即時顯示上傳百分比、目前速度（MB/s）與預估剩餘時間，大型模組包上傳過程中不再有 UI 凍結感。

#### Minecraft 模組包函式庫（P0）
- **[修復] MC 重啟時序 Bug**：重構 `app/routers/minecraft.py`，將部署流程抽離為 `_deploy_pack_to_lxc()` 共用函數。原先 `systemctl stop` 與 `systemctl start` 未等待完成，現在全部加入 `recv_exit_status()` 確保每個步驟確實執行完畢後才進行下一步，避免清模組時 MC 仍在運行導致檔案鎖死。
- **[新增] 模組包函式庫**：上傳的 ZIP 不再是臨時檔，永久保存於 `scratch/minecraft_packs/` 目錄，供日後隨時切換部署使用。新增三支 API：`GET /api/minecraft/packs`（列舉所有已保存包）、`POST /api/minecraft/switch-pack`（一鍵切換部署）、`DELETE /api/minecraft/packs/{name}`（刪除函式庫中的包，不可刪除啟用中的包）。
- **[新增] 前端模組包選單**：Multiverse 頁面新增「📚 模組包函式庫」Card（管理員限定）。清單顯示每個已保存的模組包名稱、檔案大小、啟用狀態，並提供「⚡ 切換部署」與「🗑️ 刪除」按鈕。切換時顯示全螢幕進度覆蓋層，完成後自動刷新頁面資料。

### [V55] - 2026-06-05 更新日誌

#### 介紹頁公有通道打通與主控制台路由同步（P0）
- **[修復] 主控制台舊介紹頁路由清理**：連線至 `axis-main` 虛擬主機 (VM 100)，執行 Git 同步拉取最新的 `origin/main` 分支程式碼，並重啟 `axis-server` 容器，徹底移除了舊主專案的 `/introduce` 路由對應，訪問時將正確回傳 404。
- **[修復] 獨立介紹頁網站公網 Funnel 通道開通與自啟動配置**：
  - 於 Proxmox 宿主機 (PVE) 啟動先前處於停止狀態之獨立介紹頁容器 `axis-intro-lxc` (VMID 103) 並設定開機自動啟動（`onboot: 1`）。
  - 登入該容器並呼叫最新版 Tailscale CLI 指令 `tailscale funnel --bg http://127.0.0.1:8080`，成功開通公網 HTTPS 存取通道，免開 VPN 即可連上獨立介紹網頁 `https://axis-intro-lxc-1.tail9f124e.ts.net/`。

#### 側邊欄模組化功能控制設定（P0）
- **[新增] 側邊欄功能可自訂勾選隱藏**：於「系統設定」介面新增「模組化功能控制」選項。使用者可個別勾選「接案功能」、「開源專案分享」與「Minecraft 伺服器」是否於側邊欄顯示。
- **[新增] 前端路由與路徑存取防禦**：當特定功能未勾選時，不僅側邊欄對應項目會自動隱藏，即便在網址列直接輸入該功能之 URL 路徑（如 `/gigs`、`/code-share`、`/multiverse`）進行存取，系統亦會強制攔截引導回首頁（`/main`）並自動修復瀏覽器歷史紀錄。

#### 多重宇宙 Minecraft 模組包管理與簡介展示（P0）
- **[新增] 模組包上傳與部署系統**：後端實作 `/api/minecraft/upload-server`、`/api/minecraft/upload-client` 與 `/api/minecraft/uninstall-server` 等端點。管理員可於前端直接上傳伺服器端包與客戶端包，系統會自動藉由 SFTP 傳輸至 Minecraft 容器並安全解壓部署（解壓時僅清除 mods、config 等目錄，完整保留 world 世界存檔）。
- **[新增] 模組包簡介編輯與展示區塊**：前端新增「模組包簡介」與「下載/管理」雙區塊。一般使用者可即時查閱簡介並一鍵下載客戶端模組包；管理員則可即時點擊編輯儲存簡介，簡介內容以 JSON 形式持久化於主機。

#### 接案中樞管理員接案管理功能（P0）
- **[新增] 管理員強制刪除/管理案件功能**：修改 `static/js/gigs.js`。當使用者以管理員身分登入時，在所有案件狀態（開放承接、進行中、已完成）下皆會額外呈現「刪除案件」按鈕，使管理員可一鍵物理刪除並稽核任何有爭議或違規之委託案件，全面提昇平台治理能力。

#### 開源專案分享平台管理員專案管理功能（P0）
- **[新增] 開源專案本地快取與管理 API**：後端 `github_repos.py` 引入 `github-repos.json` 本地快取機制以緩解 GitHub API 頻率限制。同時新增 `POST /api/github/repos` 與 `DELETE /api/github/repos/{name}` API，供管理員增刪自訂專案。
- **[新增] 前端專案新增與刪除操作介面**：修改 `opensource.html` 與 `opensource.js`。管理員登入後，頂部會顯示「新增專案」按鈕以彈出新增彈窗；同時每個專案卡片底部會額外顯示紅色「刪除專案」按鈕，實作完整的專案管治能力。

#### 開源專案透過連結直接新增與解析優化（P0）
- **[新增] 後端 GitHub URL 解析端點**：於 `github_repos.py` 新增 `/api/github/parse-url` API。當傳入 GitHub 連結時，系統會自動拆解 owner/repo 並調用 GitHub API 來解析獲取專案的名稱、完整名稱、連結、語言、描述等 metadata，僅限管理員調用。
- **[優化] 前端一鍵匯入與解析自動填入**：於 `opensource.html` 新增專案彈窗中整合「GitHub 連結直接匯入」區塊。管理者貼上 URL 後點擊「解析」，系統將自動填滿所有表單欄位。同時優化提交邏輯，若僅貼上匯入連結便直接點擊「確認新增專案」，系統會自動在背景先執行解析再提交，實現極速新增體驗。
- **[新增] 管理員自訂開源作者資訊設定**：於「系統設定 -> 模組化功能控制」中，新增管理員專屬的「開源專案平台資訊設定」區塊。管理員可隨時自訂「開發者 GitHub 帳號名稱」與「開發者 GitHub 主頁連結」，設定值會持久化儲存於後端 JSON 檔案中。
- **[新增] 動態作者資訊渲染與快取自動重建**：開源專案分享頁面會動態載入此設定進行渲染，使副標題與「造訪開發者 GitHub」連結按鈕隨設定而變。若管理員變更作者帳號名稱，後端亦會自動清除專案快取，下次載入時自動拉取新作者帳號的全部公開專案。
- **[新增] 管理員自訂 GitHub 存取權杖 (GITHUB_TOKEN) 排除 403 限制**：為了解決匿名請求 GitHub API 導致的 403 Rate Limit 錯誤，於「開源專案平台資訊設定」中新增「GitHub 個人存取權杖」密碼輸入框。設定值將以遮罩 `••••••••••••••••` 顯示，儲存後系統將自動優先套用此 Token 發送 API 請求，大幅提高頻率限制。

#### 問題反饋功能佈局優化（P0）
- **[優化] 移動意見反饋至網站底部左下角**：移除側邊欄選單中間的「意見反饋」選項。在左側側邊欄最底部的頁尾區塊新增「💬 問題反饋」長駐按鈕，不論選單如何捲動，該按鈕皆固定在底部左下角。同時配合 CSS 過渡效果與 JavaScript `switchView` 整合，實現滑順的 hover 動態效果與當前頁面高亮回饋，極大提昇頁面整潔度與使用者體驗。

#### 首頁終端機分頁公告看板（P0）
- **[新增] 終端機卡片分頁導覽**：重構首頁線上動作日誌（Terminal Card），新增「🖥️ 系統動作紀錄」與「📢 系統公告看板」分頁切換 Tabs，並配合彈性佈局（Flexbox）確保分頁在高度上完美自適應。
- **[新增] 後端公告持久化與發佈 API**：新增 `GET /api/system/announcements` 與 `POST /api/system/announcements` API。公告內容以 JSON 形式持久化儲存於後端，發佈 API 限定管理員權限調用。
- **[優化] 公告極客終端渲染與管理發佈區塊**：公告面板採用一貫的黑客代碼風格進行排版，當管理員帳號登入時，公告分頁底部將自動解鎖「公告發佈輸入框」，支援一鍵發佈與列表自動重載，給予極佳的維護體驗。






### [V54] - 2026-06-04 更新日誌


#### 專案重構與介紹頁分離（P0）
- **[新增] 獨立介紹頁網站專案**：於 `e:/Absolute-Axis-Intro` 建立全新的獨立介紹頁專案，並搭配極簡 FastAPI Web 伺服器與 Mock 登入/註冊 API，以供其他虛擬機獨立部署使用。
- **[優化] 獨立介紹頁導覽與按鈕精簡**：移除獨立介紹頁中的「服務定價」與「接案中樞」連結，並徹底刪除登入後的「打開控制台」按鈕，僅保留登入功能與登入狀態展示。
- **[優化] 主控制台專案去介紹頁化**：
  - 徹底移除主專案中的 `intro.html` 與 `pricing.html` 視圖元件與 `/introduce`、`/price` 路由對應，並移除了 `gigs.html` 中未登入的頂部導覽列。
  - 將側邊欄 Logo 點擊跳轉行為修改為回到後台首頁 (`/main`)。
  - 實作更嚴格的後台 Route Guard 路由防禦。當未登入使用者造訪系統時，強制重導向至 `/login` 並彈出不可關閉、無法透過點擊背景或關閉按鈕繞過的登入遮罩，落實純後台控制台專案的安全控制。
- **[新增] 獨立介紹頁 Tailscale 獨立節點與專屬免連接埠通道**：在介紹頁 LXC 103 容器內安裝並啟用 Tailscale，使其加入網路獲得獨立域名 `https://axis-intro-lxc.tail9f124e.ts.net/`。同時在容器內配置 `tailscale serve`，將對外 HTTPS 流量代理至本地 8080 端口，實現主控台與介紹頁在網路、域名、連接埠與代碼上的 100% 物理與邏輯隔離。
- **[新增] 獨立介紹頁用戶資料庫持久化與文字優化**：於介紹頁專案內實作 SQLite 資料庫 `users.db` 與 `users` 用戶資料表，對註冊密碼進行 SHA-256 安全加鹽雜湊（Salted Hashing）防禦，落實註冊用戶持久化儲存與安全驗證；同時將全站「登入系統」字樣全數更名為「登入」。

#### 系統日誌與個資保護（P0）
- **[修復] 系統日誌訪客個資免遮蔽**：修改 `app/routers/system.py` 中的 `mask_name` 函數，針對以 `Guest` 開頭的帳號新增例外規則。使普通會員在首頁的系統日誌列表中，可以直接讀取訪客發案時留下的聯絡資訊（例如：`Guest (聯絡資訊)`），避免其被遮蔽為 `G*******************`，確保接案聯絡管道暢通。
- **[優化] 系統日誌終端機卡片視覺與高度對齊**：重構 `dashboard.html` 與 `index.css`，將 System Logs 終端機卡片改為與全站風格一致之毛玻璃擬態面板，移除內部區域的原生純黑及深灰底色，並將輸入欄與篩選框優化為全站統一的 `.t-input` 樣式。同時將卡片高度限制為 `480px`，使其與右側前三個區塊（儲存配額、多元宇宙伺服器、基礎核心服務）完美水平對齊，並啟用內部滾動，徹底消除原有堆疊感與過度拉伸的空白。
- **[修復] 麥塊外部連線 IP 複製功能**：修改 `app/routers/minecraft.py` 與 `multiverse.js`，允許普通會員在多重宇宙面板點擊「複製」動態外網 IP 時，能成功複製真實的連線地址（例如：`1.168.22.44:25565`），但在畫面上依然保持遮蔽（`1.168.**.***:25565`）。如此兼顧螢幕/截圖之個資保護，同時不影響一般使用者之正常連線複製。




### [V53] - 2026-06-03 更新日誌


#### 首頁標題與選單項目優化（P2）
- **[優化] 動作紀錄初始化文字變更**：修改 `dashboard.html`，將 System Logs 動作紀錄中的初始化訊息由「[SYSTEM] 初始化戰情中心介面...」更換為「[SYSTEM] 初始化終端機介面...」。
- **[優化] 多元宇宙伺服器名稱變更**：修改 `dashboard.html`，將原本「遊戲伺服器 (Minecraft)」卡片標題更名為「💥多元宇宙伺服器」。
- **[優化] 側邊欄首頁選單項目更名**：修改 `index.html`，將原本側邊選單「🏘️ 戰情總覽」更名為「🏘️ 首頁」，以提升直覺性。

#### 接案中樞訪客發案與聯絡功能擴展（P0）
- **[新增] 訪客免登入發佈委託**：放寬 `POST /api/gigs` 必須登入的權限限制，改為可選認證，允許未登入訪客直接發佈委託案件。
- **[新增] 聯絡資訊欄位與強制校驗**：
  - 資料庫與 API 模型中新增 `contact` 欄位，且於 `main.py` 啟動階段自動為舊 SQLite 資料庫進行 `contact` 欄位之 Schema 遷移。
  - 後端 API 校驗若為未登入訪客提交案件，則強制作為必填項。
- **[新增] 前端聯絡表單與動態顯隱**：修改 `gigs.html` 與 `gigs.js`，若檢測到未登入狀態，即動態顯示「聯絡方式」輸入框，並要求訪客必須留下聯絡管道方得發佈。
- **[新增] 訪客聯絡資訊公開展示**：若發案人為 `Guest`，於接案中樞列表卡片發佈人欄位中自動展現其聯絡資訊（例如：`Guest (聯絡方式: xxx)`），以利接案人接洽。
- **[優化] 訪客承接按鈕隱藏**：修改 `gigs.js`，訪客狀態下，接案中樞列表不再顯示「承接委託」與「拒絕承接」按鈕，改為「登入以承接案件」引導按鈕，落實只有登入者可以承接案件之邏輯。
- **[新增] 案件清單分頁篩選（進行中 / 已完成）**：修改 `gigs.html` 與 `gigs.js`，於案件列表頂部複用定價頁頁籤樣式，實作「進行中 / 開放中」與「已完成委託」雙頁籤。搭配全域 cache 實作無延遲前端過濾渲染。
- **[修復] 拒絕案件直接刪除與隱藏**：修改後端 `gigs.py` 的 `/api/gigs/{id}/reject` 端點，將原先拒絕案件時變更狀態為 `Rejected` 的邏輯改為直接從資料庫物理刪除（`db.delete(gig)`）；同時修改前端 `gigs.js`，將 `Rejected` 狀態從進行中清單中過濾隱藏，避免歷史殘留的已拒絕舊資料干擾呈現。

#### 戰情總覽日誌樣式修復與系統廣播權限放寬（P1）
- **[修復] 動作紀錄空白與高度對齊**：修改 `dashboard.html`，為 System Logs 卡片設定 `height: 100%`，並為 `#terminal-logs` 日誌盒設定 `height: 0; min-height: 220px;`。使日誌卡片完美對齊右側 GitHub 卡片之底部邊界，並確保溢出內容正確啟用滾動條而不撐開佈局，徹底解決底部不對齊或空白的問題。
- **[優化] 廣播權限放寬**：
  - 修改 `system.py` 之 `/api/system/message` POST 端點，移除僅限管理員發送的權限檢查。
  - 修改 `dashboard.js`，將系統廣播輸入與發送區塊之顯隱判斷移除，使一般 Member 登入後亦可進行廣播。

#### 公司介紹頁面聯絡資訊與標題更新（P2）
- **[優化] 介紹頁聯絡資訊更新**：修改 `intro.html`，更新聯絡我們區塊的電子郵件為 `tony951130@gmail.com`，技術研發總部地址更新為 `台灣 桃園市 國防理工技術研究園區`。
- **[優化] 標題簡化**：將主視覺 Hero 區塊的主標題由「絕對軸心科技」簡化為「絕對軸心」。

#### 方案定價頁面 UI 修復（P2）
- **[修復] 年計費卡片「最受歡迎」徽章遮擋異常**：修改 `index.css`，將 `.plan-card` 樣式覆寫中的 `overflow: hidden` 改為 `overflow: visible`，徹底解決年計費卡片上方「最受歡迎」徽章被容器裁切的問題；同時為 `.plan-card::before` 漸變彩虹頂線注入繼承圓角 `border-radius: inherit`，保證移除 overflow 限制後頂部邊緣邊角依然平滑。

#### 系統帳號管理模組（P0）
- **[新增] 管理員刪除用戶帳號**：於 `admin.py` 新增 `DELETE /api/admin/users/{username}` API 端點。管理員可於帳號管理面板直接對非當前登入之用戶執行刪除操作。
- **[新增] 關聯資料與檔案清理**：刪除用戶時，系統會自動在資料庫中清除其 `FileStar` 與 `FileShare` 之所有記錄，並在 NAS 實體硬碟中遞迴移除該用戶的個人 NAS 資料夾與垃圾桶目錄，以維持系統乾淨並釋放硬碟空間。
- **[新增] 刪除操作防護與二次確認**：前端 `admin.js` 新增 `deleteUser` 函數，實作刪除前的二次警告確認，且限制無法對當前管理員自身帳號進行刪除。

#### 側邊欄 Logo 導航優化（P1）
- **[優化] 側邊欄 Logo 導航跳轉**：修改 `index.html`，點擊側邊欄最上方的 Logo 與系統標題「ABSOLUTE AXIS」時，自動呼叫單頁路由機制跳轉回 `/introduce` 服務介紹頁面，並加入點擊手勢與防選取樣式以提升點選體驗。

#### 自助註冊與管理員審核系統（P0）
- **[新增] 使用者自助註冊系統**：於 `/api/auth/register` 端點開放新帳號註冊，新註冊帳號預設為「等待中 (Pending)」狀態。
- **[新增] 登入安全審核驗證**：於 `/api/auth/login` 端點加入狀態篩選。若狀態非 `Approved`，登入將回傳 403 並顯示適當的繁體中文提示訊息，防止未核准用戶登入。
- **[新增] 資料庫 Schema 自動遷移與相容性**：修改 `database.py` 在 `User` 模型中追加 `status` 欄位（預設為 `Approved`），並在 `main.py` 的啟動程序中實作 SQLite 自動欄位遷移。保證不影響或重置原有 `admin` 等帳號。
- **[重構] 前端登入/註冊切換與 API 串接**：重構 `index.html` 登入彈窗，使其支援在「登入系統」與「申請註冊」頁籤間切換，並於 `api.js` 中實現 `toggleAuthMode`、`handleAuthSubmit` 及 `doRegister` 註冊提交與相應提示；在 `ui.js` 的 `showLoginOverlay` 中加入重置邏輯，每次點擊開啟登入彈窗時，自動將頁籤重設回「登入」狀態。
- **[新增] 管理員審核與狀態過濾控制台**：
  - 修改 `admin.html` 與 `admin.js` 新增「所有成員」、「等待中」、「已拒絕」、「已核准」的狀態篩選標籤列。
  - 於 `admin.js` 中引入 `window.allUsersCache` 作為快取，實作 `filterUsers` 與 `renderUsers` 進行前端過濾展示。
  - 實作 `approveUser` 與 `rejectUser` 快捷 API 呼叫，管理員可在列表內點擊綠色「核准」或紅色「拒絕」按鈕一鍵更新帳號狀態，並重新載入列表與顯示 Toast 通知。
- **[新增] 日光模式高畫質背景與慢速浮光**：使用 AI 生成工具設計了專屬日光模式的極簡幾何科技背景 `tech_light_bg.png`，並於 `index.css` 引入作為 Light Mode 背景；同時優化了 Ambient Floating Glow 漂浮光暈，使其在 Light Mode 下呈現為更加柔和細緻的淡藍與淡紫光圈，兼顧視覺高級感與文字易讀性。

### [V52] - 2026-06-02 更新日誌


#### 登入狀態下導覽列視覺優化（P1）
- **[優化] 獨立宣傳頁面與接案中樞導覽列**：在 `intro.html`、`pricing.html` 與 `gigs.html` 中引入登入狀態切換容器（`intro-logged-out-actions` 與 `intro-logged-in-actions`）。
- **[新增] 登入狀態顯示與控制台跳轉**：於已登入狀態下，將「登入控制台」與「立即體驗」等按鈕，替換為「使用者頭像」與「打開控制台」按鈕。
- **[新增] 登入頭像同步與面板操作**：於 `app.js` 的 `boot()` 函數中動態設定頭像 URL，並連結全域的 Popover 選單，支援直接在宣傳頁面一鍵點擊頭像展開設定選單，或點擊「打開控制台」直接跳轉至後台 `/main` 儀表板。

#### 路由與權限驗證邏輯 Bug 修復（P0）
- **[修復] 未登入使用者存取對外公開頁面遭攔截異常**：修改 `app.js` 的 `boot()` 函數中的路由守衛邏輯，擴展免驗證白名單以包含 `intro`、`pricing`、`gigs` 與 `login` 視圖，排除接案中樞頁面重定向與彈窗的異常。
- **[修復] 直接訪問根路徑 `/` 與網址列重定向**：修復直接訪問 `/` 時的 URL 處理邏輯，使其僅重導向至 `/introduce` 且不會錯誤觸發登入彈窗。
- **[修復] 單頁導航時導覽列登入狀態未同步更新**：將導覽列狀態的顯隱邏輯封裝至獨立函數 `updateNavActionsState()`，並在 `switchView` 視圖切換函數尾端調用，確保透過 SPA 單頁導航切換回首頁或定價頁時，導覽列能即時同步正確的已登入/未登入樣式。

### [V51] - 2026-05-31 更新日誌

#### 系統修復與資源擴充（P0）
- **[修復] Tailscale Funnel 連線失效問題**：排查發現 PVE 宿主機上的 socat 連接埠轉發進程未運行，導致外部存取中斷。已重新啟動 socat 背景轉發進程並重啟 Funnel，恢復存取。
- **[修復] 靜態 JavaScript 快取導致介面未更新問題**：於後端 `main.py` 新增專屬 `/static/js/gigs.js` 的無快取路由並注入 `Cache-Control: no-cache, no-store, must-revalidate` 標頭，強制瀏覽器載入最新版接案中樞邏輯，徹底解決客戶端載入舊版快取而未顯示「拒絕承接」紅鈕的異常。
- **[新增] 伺服器 RAM 記憶體擴充**：將 Docker 虛擬機（VM 100）的分配記憶體從 8 GB 擴充至 16 GB，並完成硬重啟以套用配置，解決硬體資源不足問題。
- **[新增] Minecraft DDNS 自動更新**：後端實作背景更新線程，定時偵測公網 WAN IP。當 IP 變更時，自動向 Dynu DNS API 發送同步請求以更新網域記錄。

#### 虛擬化中心升級與 VM 用戶管理（P1）
- **[重構] 取消虛擬機快速部署**：移除 virtual.html 原有的快速部署 Win11/Ubuntu 等卡片。
- **[新增] 虛擬機專屬帳號管理**：在資料庫建立 VMAccount 模型，支援新增與刪除 VM 登入帳號。
- **[新增] 主控台連線與 credentials 選擇**：當用戶欲開啟某台 VM 時，系統會彈出 Modal 供其選擇登入帳號，選擇後自動於新分頁以 PVE noVNC URL 開啟 VM 控制介面。

#### 新增發案平台、開源平台與意見反饋平台（P1）
- **[新增] 發案接案委託平台**：實作 Gig 資料庫模型與對應 API。接案平台已成功移至介紹頁，建構為獨立的對外公開介面，未登入訪客亦可直接瀏覽委託案件，並實作寫入操作時的登入攔截引導。
- **[新增] 拒絕承接案件與填寫理由**：後端實作 `POST /api/gigs/{id}/reject` 端點，並在 `Gig` 模型中加入 `reject_reason` 欄位，支援自動在啟動時執行 SQLite 結構遷移。前端串接此接口，為非發案人提供「拒絕承接」紅鈕，點擊以 `prompt` 彈窗供接案人填寫拒絕理由，提交後案件狀態變更為 `Rejected`（已拒絕），且發佈者在登入後能直接在卡片上看見拒絕原因。
- **[新增] 開源代碼同步展示**：串接 GitHub API 自動同步 deven951130 的公開倉庫，於前端展示並提供一鍵複製 clone 指令的功能。
- **[新增] 意見反饋服務**：實作 Feedback 提送與處置 API，支援用戶提交反饋、管理員回覆並處置，並依 Pending/Resolved 顯示彩色狀態。

#### 視覺與 UI 體驗高級化（P2）
- **[新增] 深色科技背景圖片與動態環境浮光**：生成高畫質幾何科技深色背景 `tech_bg.png`，並於 `index.css` 引入作為 Dark Mode 背景；設計 `::before` / `::after` 環境雙色慢速漂浮光暈（Radial-gradient 與 floatGlow 動畫），營造沉浸式科技質感，並於 Light Mode 自動重置/隱藏以維持可讀性。
- **[新增] 階梯瀑布式淡入與選單微動效**：實作 `fadeInUp` 關鍵影格與階梯式延遲動畫（Staggered Delay），使各功能頁面的卡片與統計圖表在切換時呈現自然流暢的瀑布進場效果；同時為側邊欄導覽項目（`nav-item`）新增 Hover 右滑與發光微動效。
- **[修復] 深色背景圖片遭不透明容器遮擋**：修復 `.main-content` 及介紹/定價頁子區塊（如 `.pricing-reviews`、`.intro-features` 等）因帶有不透明背景色而遮蔽底層 `body` 背景圖的問題。已於 `index.css` 追加覆寫，在深色模式下將此類容器背景設為 `transparent !important`，使背景圖案與浮光順利顯現。
- **[新增] 高級科技美感升級與細節精緻化**：引入 Google Fonts 高級字型 `Outfit` 與 `Plus Jakarta Sans` 提升全站現代感；定價切換 Tab 重構為無縫膠囊軌道；為主要按鈕新增 Hover 流光白影特效（Shimmer）；方案卡片導入彩虹漸變頂線與選取發光；評語區分隔光柱與對照表（Compare Table）圓角化，並對年計費方案實作直行淡藍微光高亮。
- **[優化] 公司介紹頁面框架**：重構 intro.html，將 Landing Page 擴充為結構完整的公司介紹框架，拔除所有 Emoji 以符合排版規範。
- **[優化] 視覺設計高級化**：於 index.css 全局追加毛玻璃玻璃擬態（glassmorphism）樣式，優化按鈕縮放與輸入框聚焦外發光等微動畫，提升系統的視覺質感。

### [V50] - 2026-05-28 更新日誌

#### 登入狀態下產品介紹頁面空白修復（P0）
- **[修復] /introduce 頁面全黑異常**：為 `app.js` 中的 `loadComponent` 版本號解析機制加上 `try-catch` 保護並傳入 `window.location.origin` 作為 `base` URL，防止瀏覽器在處理相對路徑時拋出 `TypeError: Invalid URL` 錯誤導致應用程式加載中斷、`App.boot()` 無法執行而卡在全黑遮罩狀態。

### [V49] - 2026-05-28 更新日誌

#### 瀏覽器快取控制防禦與 SPA 版本同步（P0）
- **[修復] 登入後白屏與快取未更新 Bug**：解決使用者於登入後或更新部署後需手動刷新快取才能正常顯示頁面的問題。
- **[新增] 全功能 HTTP 快取控制標頭**：於後端 `main.py` 之 `home()` 回傳 `index.html` 時，注入 `Cache-Control: no-cache, no-store, must-revalidate`、`Pragma: no-cache`、`Expires: 0` 標頭，強制瀏覽器每次均請求最新的 HTML 範本，自動使舊版 JS/CSS 快取失效。

### [V48] - 2026-05-28 更新日誌

#### Proxmox 連線修復與 Docker 環境變數對位（P0）
- **[修復] Proxmox Host 連線失敗**：解決進入「虛擬化中心」時出現 `Could not connect to Proxmox host` 的 Bug。原因為 VM 的 `.env` 檔案缺失了 PVE、Blynk IoT 及 JWT Secret 等變數的宣告，且 `docker-compose.yml` 亦缺少將這些變數從宿主機轉入容器內部的 environment 對應。
- **[新增] Docker Compose 環境變數轉送**：於 `docker-compose.yml` 中補齊 PVE、Blynk、JWT、ADMIN 等變數的環境傳遞配置，透過 `docker compose --force-recreate` 重新載入，徹底解決容器因缺少密鑰導致外部連線中斷之問題。

### [V47] - 2026-05-28 更新日誌

#### 實體硬碟溫度隱藏與系統空間數據修正（P0）
- **[修復] 實體硬碟卡片溫度移除**：隱藏實體硬碟健康報告卡片中的「溫度」顯示（解決因虛擬機 QEMU 無法取得真實物理硬碟溫度而顯示 0°C 的問題）。
- **[修復] 系統儲存空間配額數據異常**：
  - **系統 SSD 擴展**：對 VM 根目錄 `/` 所在的 LVM 卷進行在線擴容，將容量由 `49G` 安全擴充至真正物理限制 `98G`，使 Dashboard 的「SSD 系統硬碟」顯示正確的容量。
  - **雲端 HDD 掛載與持久化**：重新掛載掉線的 5.5T HDD 實體分割區 `/dev/sdb1` 至專案的 `nas` 資料夾，並寫入 `/etc/fstab` 持久化，修正雲端資料碟在 Dashboard 上錯誤顯示為 `48G` 的問題。

### [V46] - 2026-05-28 更新日誌

#### 路由映射修補與獨立產品頁面優化（P0）
- **[修復] 核心助手重新整理 Bug**：將 `/axai` 路由正確映射至 `ai` 虛擬視圖，修復重新整理時無法觸發標題/圖示替換且左側選單錯誤高亮至「智慧宅控」的缺陷。
- **[新增] 登入介面專屬路徑（/login）**：前後端新增 `/login` 路由映射。未登入狀態下訪問 `/login` 將於 `/introduce` 底層上疊加登入彈窗；已登入狀態下訪問則自動重定向至 `/main`。
- **[優化] 登入彈窗關閉與跳轉機制**：關閉登入彈窗時，若當前網址為 `/login`，網址將自動退回 `/introduce`；已登入使用者在介紹頁點擊登入相關按鈕時，將直接重導向至後台主頁，避免重複登入。
- **[優化] 獨立產品介紹與定價頁面**：新增 `.full-screen-view` 全螢幕樣式，當切換至 `/introduce` 或 `/price` 時，無論登入狀態如何，皆會強制隱藏側邊欄與頂部 Header，使其呈現為完全獨立的宣傳網頁。

### [V45] - 2026-05-28 更新日誌

#### 巢狀網頁路徑路由與 History API 整合（P0）
- **[新增] HTML5 History API 巢狀路徑路由**：捨棄傳統的本機純狀態視圖切換，將全站改為標準路徑路由。支援路徑如下：
  - 未登入：`/introduce`（介紹頁）、`/price`（定價頁）。
  - 已登入：`/main`（主頁）、`/virtal`（虛擬化中心）、`/iot`（智慧）、`/axcloud`（私有雲）、`/nas`（NAS 管理中樞）、`/axai`（核心助手）、`/livedata`（實時數據）、`/system`（系統設定）、`/multiverse`（多重宇宙）。
  - 管理員：`/idmanage`（帳號管理）。
- **[新增] 後端多路徑重定向映射**：於 `app/main.py` 將上述所有前端 SPA 視圖路徑全部映射至同一個 `home()` 端點，回傳 `index.html` 模版，確保使用者在各子路徑下重新整理網頁時（Refresh）不發生 HTTP 404 錯誤。
- **[新增] 瀏覽器歷史歷程同步（popstate）**：於 `static/js/ui.js` 實作網址與視圖同步機制。點擊選單切換時利用 `history.pushState` 自動修改瀏覽器網址列；監聽 `popstate` 事件，使瀏覽器的「上一頁」與「下一頁」前進後退能無縫切換對應視圖。
- **[安全] 後台路由存取防禦（Route Guard）**：重構 `app.js` 的 `boot()` 啟動程序，未登入狀態下若直接存取後台路徑（如 `/main` 或 `/nas`），將會自動重寫至 `/introduce` 並彈出登入框；已登入的普通使用者若嘗試越權存取 `/idmanage`，系統亦會強制引導回 `/main` 視圖，確保系統安全性。

### [V44] - 2026-05-28 更新日誌

#### 安全性與隱私修補（P0）
- **[安全] 系統日誌敏感資訊遮罩**：於 `app/routers/system.py` 中實作日誌遮罩功能，非 `Administrator` 角色檢視日誌時，將自動對使用者姓名、個資及詳細檔名進行遮罩，避免個資洩漏。
- **[安全] Minecraft IP 遮蔽**：修改 `app/routers/system.py` 與 `app/routers/minecraft.py` 的 API 端點。非 `Administrator` 角色在戰情總覽與多重宇宙面板上將看到遮蔽後的外部 IP 地址（如 `1.168.**.***`）。
- **[安全] 系統廣播權限限制**：後端 `/api/system/message` 新增管理員角色驗證，非 `Administrator` 無法成功發送廣播（回傳 403）；前端亦對非管理員使用者隱藏廣播輸入區塊，防止越權呼叫。
- **[安全] 前端路由守衛（Route Guard）強化**：於 `static/js/ui.js` 實作更嚴格的未登入驗證阻攔，若 `localStorage` 內無有效 Token 且欲切換至後台視圖，系統將強制阻斷並導向 `intro` 介紹頁並彈出登入 Overlay，杜絕透過 F12 繞過蓋板檢視敏感數據。

#### 功能與 UI/UX 優化（P1）
- **[優化] 磁碟容量計算修正**：將 HDD 雲端資料碟（NAS）的空間使用量，由原先計算整塊分割區磁碟使用量（導致與 SSD 系統碟數據完全重複）改為計算 `NAS_ROOT` 目錄下所有使用者實際檔案大小的總和，實現真實的私有雲儲存佔用統計。
- **[優化] 系統日誌關鍵字篩選與分類樣式**：於 System Logs 面板新增實時「關鍵字篩選」輸入框。日誌區塊內依據事件類型（如安全警報、廣播、MC 指令、私有雲、系統等）顯示自訂底色標籤與彩色標示，提升資訊易讀性。
- **[優化] 廣播發送防呆機制**：前端廣播按鈕點擊後新增二次確認彈窗，防止管理員誤觸發送。

#### 行動端響應式設計（RWD）（P2）
- **[新增] 行動端漢堡選單（Hamburger Menu）**：針對 `768px` 以下的行動裝置與平板，頂部 Header 新增「☰」選單按鈕，點擊可滑入側邊導覽列抽屜；點擊導覽項目或側邊欄外部時，抽屜將自動收合。
- **[優化] 佈局自適應**：在 `static/css/index.css` 中加入行動端覆寫規則，將側邊欄改為懸浮滑入式抽屜，主內容區邊距歸零，戰情卡片網格與日誌/硬碟卡片在小螢幕下改為雙欄或垂直單欄堆疊，徹底解決行動裝置畫面擠壓與破版問題。

### [V43] - 2026-05-27 更新日誌
- **[新增] 定價頁面（Pricing Page）**：新增 `static/components/views/pricing.html` 作為公開對外的方案定價展示頁，整合於未登入的前台路由系統中。
- **[新增] 三種計費模式選擇**：頁面頂部設計計費切換 Tab，支援「月計費（NT$299/月）」、「年計費（NT$199/月，省 33%）」、「終身授權（NT$5,990，一次付清）」三種方案，點擊 Tab 自動捲動並選取對應方案卡片。
- **[新增] 互動式方案卡片**：三張方案卡片均帶有 Radio Button 選取指示、功能清單對比（月計費 6 項、年計費 8 項、終身 10 項）、最受歡迎 Badge（年計費），支援點擊選取與懸停動畫。
- **[新增] 顧客評語列**：頁面頂部展示三條 5 星顧客評語，呼應參考圖設計。
- **[新增] 功能對照表**：頁面底部新增完整的三方案 10 項功能對照表，年計費欄位以主題色高亮顯示。
- **[新增] 定價頁 CSS 樣式**：`index.css` 新增 `.plan-card`、`.pricing-tab`、`.compare-table`、`.review-item` 等完整定價系統樣式，支援深/淺色主題與 RWD 響應式佈局。
- **[更新] intro.html 導覽列**：在介紹頁導覽列新增「定價」連結，點擊後切換至定價頁面視圖。
- **[更新] app.js**：將 `pricing` 加入 views 動態載入列表。
- **[更新] ui.js**：新增 `pricing: '方案定價'` 頁面標題對應；同步補齊 `smart: '智慧宅控'` 遺漏的標題對應。

### [V42] - 2026-05-27 更新日誌

#### 安全性修補（P0）
- **[安全] 移除所有明碼 Secret**：`config.py` 全面移除 `JWT_SECRET`、`PVE_PASS` 的 hardcode 預設值，改為強制讀取環境變數；`AXIS_JWT_SECRET` 若未設定則服務直接中止，防止以不安全狀態啟動。
- **[安全] 移除 Blynk IoT Token 明碼**：將 `system.py` 中的明碼 Token 移至 `config.py` 集中管理，並改由環境變數 `BLYNK_TOKEN` 提供。
- **[安全] 移除管理員初始密碼明碼**：`utils.py` 的 `init_db_user()` 改由環境變數 `AXIS_ADMIN_PASS` 控制，若未設定則跳過並提示警告。
- **[安全] CORS 收緊**：`allow_origins` 改由環境變數 `ALLOWED_ORIGINS` 控制，生產環境可限定為 `https://absoluteaxis.dpdns.org`，移除 `allow_origins=["*"]` 全開放設定。
- **[安全] 統一管理員角色字串**：前端 `app.js` 中的角色判斷移除不一致的 `role === 'admin'` 分支，統一為 `role === 'Administrator'`，與後端保持一致。
- **[安全] 移除開發機硬編碼路徑**：`config.py` 移除 `/home/sparkle/aiot-master` 路徑偵測邏輯，改為純環境變數 `AXIS_BASE_PATH` 控制。
- **[配置] 更新 `.env.example`**：補齊所有必要環境變數範本（JWT、管理員密碼、PVE、Blynk、CORS、GitHub、Cloudflare 共 10 個）。

#### 架構優化（P1）
- **[架構] 拆分 `/api/system_status` 端點**：將原本合併呼叫 4 個外部 API 的重量級端點，拆分為三個獨立端點：`/api/system/metrics`（每 5 秒）、`/api/system/sensors`（每 30 秒）、`/api/system/github`（每 120 秒）；保留原路由作為向下相容 alias。
- **[架構] 前端輪詢獨立拆分**：`dashboard.js` 的 `startPolling()` 拆分為 `pollMetrics()`、`pollSensors()`、`pollGithub()`、`pollServices()` 四個獨立 setTimeout 鏈，互不阻塞。
- **[架構] 修正 Docker 啟動流程**：`docker-compose.yml` 移除啟動時執行 `pip install` 的問題，依賴安裝在 Dockerfile build 階段完成，容器重啟速度大幅提升。
- **[效能] NAS 上傳改為非同步**：`nas.py` 上傳端點改用 `aiofiles` 非同步串流寫入（每次 1MB 分塊），避免大檔案上傳阻塞 FastAPI event loop。
- **[功能] NAS 分享重複防護**：`/api/nas/share` 加入重複分享判斷，同一 owner/path/target 組合重複分享時回傳 `already_shared` 而非建立重複記錄。

#### 可維護性修補（P2）
- **[維護] 動態版本號注入**：後端 `main.py` 讀取 `APP_VERSION` 環境變數（預設為啟動時間戳），動態替換 `index.html` 中所有靜態資源的 `?v=AXIS_VER` 佔位符，不再需要手動維護版本號。
- **[UI] 統一錯誤處理（Toast 通知系統）**：`api.js` 新增全域 `showToast()` 函式，`authFetch` 統一攔截 403（權限不足）、5xx（伺服器錯誤）、網路斷線並以右下角 Toast 通知呈現。
- **[UI] Toast 元件樣式**：`index.css` 新增 `.toast` / `#toast-container` 樣式，支援 success / error / warning / info 四種類型，含進場動畫與深/淺色主題切換。
- **[依賴] 鎖定 requirements.txt 版本**：鎖定 `paramiko==3.5.1`、`speedtest-cli==2.1.3`，新增 `aiofiles==23.2.1`。

### [V41] - 2026-05-20 更新日誌
- **[新增] 介紹首頁（Landing Page）**：新增 `static/components/views/intro.html` 作為系統的公開對外介紹頁面。頁面採用滿版深色科技風格設計，包含玻璃擬態導覽列、Hero 區塊、五大核心功能模組說明卡片、伺服器安全狀態資訊及頁尾，整體視覺品質大幅提升。
- **[新增] 右上角登入按鈕**：於介紹首頁導覽列右上角新增「系統登入」按鈕，點擊後以 Modal Overlay 形式彈出原有登入框。
- **[新增] 登入框關閉機制**：在原有登入 Overlay 右上角新增關閉按鈕（`×`），並支援點擊背景遮罩關閉，使登入流程更直覺。
- **[重構] 未登入路由分流邏輯**：重構 `app.js` 的 `boot()` 方法，未登入狀態下自動導向介紹首頁（`view-intro`）；已登入狀態則跳過介紹頁，直接進入上次停留的控制台頁面。
- **[新增] 視圖隔離（not-logged-in 模式）**：於 `index.css` 新增 `body.not-logged-in` 樣式覆寫規則，確保介紹首頁顯示時側邊欄與頂部 Header 完全隱藏，實現獨立的全版面佈局。
- **[前端] 新增 `showLoginOverlay()` / `hideLoginOverlay()` 全域方法**：於 `ui.js` 新增登入 Overlay 的控制方法，供介紹首頁的登入按鈕與關閉按鈕呼叫。
- **[前端] 新增 intro 視圖標題對應**：於 `ui.js` 的 `switchView()` 函式新增 `'intro': '服務介紹'` 對應，確保視圖切換標題邏輯完整。
- **[CSS] 介紹首頁響應式樣式**：新增完整的介紹首頁樣式組，包含 `.intro-navbar`、`.intro-hero`、`.intro-features-grid`、`.intro-feature-card`、`.status-box` 等，並支援深色/淺色主題切換與行動裝置 RWD 響應。

### [V40] - 2026-05-17 更新日誌
- **[新增] 🏡 智慧宅控模組**：正式啟用左側導覽列之「🏡 智慧宅控」頁面，作為實體 IoT 與模擬智慧家電的中樞監管平台，全面解除原先的 Placeholder 限制。
- **[新增] 🌡️ {中樞主機環境數據} 專屬區塊**：於智慧宅控頁面劃分專屬環境數據面板，透過 API 介接，動態展現 ESP32 開發板（DHT 感測器）藉由 Blynk IoT 雲端回傳的即時溫度與濕度。
- **[新增] 🧠 環境舒適度與體感指標運算**：實作標準氣象學體感溫度（Feels Like）計算公式，並結合實時溫濕度動態評估環境舒適度（舒適宜人、偏冷、潮濕、偏熱），提供智慧連動之數據基礎。
- **[新增] 💻 實體電腦開機電源控制**：依據實體 ESP32 繼電器點接主機板 PWR 接腳之硬體配置，於前端設計「點擊發送開機脈衝」按鈕，實作物理點接脈衝倒數計時與互動音頻/動畫回饋，防範重複觸發。
- **[新增] 💡 智慧照明與排風控制模擬**：實作「客廳主燈」、「氛圍燈」之模擬照明切換，以及基於環境濕度預警之「低速/強力排風」自動化輔助控制面板。
- **[前端] 模組化組件封裝**：新增獨立視圖元件 `static/components/views/smart.html` 與獨立控制模組 `static/js/smart.js`，並於 `app.js`、`ui.js` 及 `index.html` 完成路由分發註冊與腳本加載，保障程式碼可讀性與維護性。

### [V39] - 2026-05-17 更新日誌
- **[修復] 排除 `system.py` 語法錯誤以解決 502 Bad Gateway**：修復了 `app/routers/system.py` 第 164 行結尾多餘的 `d` 字元，該語法錯誤（SyntaxError）導致 FastAPI 服務啟動失敗與 Web 伺服器 502 閘道器錯誤。

### [V38] - 2026-05-17 更新日誌
- **[修復] FastAPI 啟動崩潰 502 Bad Gateway 排除**：修復了引進多重宇宙後端模組 `minecraft.py` 時，因缺少 `paramiko` 相依套件導致 Docker 容器啟動失敗的 ModuleNotFoundError。
- **[相依性] 更新 `requirements.txt`**：在 `requirements.txt` 中新增 `paramiko` 依賴，確保 Docker 容器在啟動指令引導時自動透過 pip 安裝。
- **[工具] 更新 `pull_and_restart.py`**：將部署指令碼中的容器重啟等待時間從 8 秒延長至 15 秒，以利容器有充足時間自動下載並完成 `paramiko` 安裝，確保 uvicorn 順利就緒。

### [V37] - 2026-05-17 更新日誌
- **[新增] 多重宇宙（Multiverse）Minecraft 管理中樞**：於左側導覽列新增「🌌 多重宇宙」頁面，作為 Minecraft 遊戲伺服器的專屬管理入口，包含伺服器基本資訊、即時線上狀態、連線 IP 資訊與硬體規格顯示。
- **[新增] 管理員 MC 指令控制台**：管理員限定的終端機風格控制台，支援全指令放行模式，透過 SSH + screen stuff 將指令注入 Minecraft 伺服器，並在前端即時顯示指令送出狀態（含稽核日誌記錄）。
- **[新增] 快速指令面板**：管理員快速執行常用 MC 指令（設定時間、天氣、難度、玩家列表）的一鍵按鈕列。
- **[後端] 新增 `app/routers/minecraft.py`**：實作 `GET /api/minecraft/status` 與 `POST /api/minecraft/command` 兩支 API，前者提供詳細 MC 伺服器規格與連線資訊，後者執行 SSH 指令注入並強制管理員身分驗證。
- **[後端] 更新 `app/models.py`**：新增 `MCCommandRequest` Pydantic 模型。
- **[後端] 更新 `app/main.py`**：注冊 `minecraft` router 至主應用程式。
- **[前端] 新增 `static/components/views/multiverse.html`**：多重宇宙頁面視圖元件。
- **[前端] 新增 `static/js/multiverse.js`**：Multiverse 模組邏輯，負責 API 呼叫、DOM 渲染、指令送出與脈搏動畫。
- **[前端] 更新 `index.html`、`app.js`、`ui.js`**：完成側邊欄導覽、動態載入、頁面標題與路由觸發的完整整合。

### [V36] - 2026-05-17 更新日誌
- **[診斷] 外部網路連線中斷排除**：針對 Minecraft 伺服器進行全鏈路網路連線診斷，產出完整外部網路（WAN）連線排除方案與風險評估報告。
- **[工具] 新增網路診斷腳本**：於 `scratch/` 目錄新增 `diag_mc_network.py`，支援自動化透過 SSH 檢測 LXC 容器之埠監聽狀態、閘道器路由、UFW/iptables 防火牆配置與遊戲設定檔參數。
- **[網路] 遷移 Minecraft 內網 IP 服務**：配合使用者外部埠轉發設定，將 Minecraft LXC 容器（ID 102）之內網 IP 自 `192.168.0.108` 變更至 `192.168.0.130`。
- **[工具] 新增 IP 變更自動化指令碼**：於 `scratch/` 新增 `change_mc_ip.py`，支援自動透過 SSH 連結 PVE（`192.168.0.138`）執行 `pct set` 修改容器網路，並調用 `pct reboot` 自動安全重啟。
- **[重構] 更新後端伺服器監測目標**：同步更新 `app/routers/system.py` 之遊戲伺服器連線狀態監控目標 IP 至 `192.168.0.130`。
- **[自動化] 實現 Minecraft 虛擬化雙層自動啟動機制**：配置 Proxmox VE 宿主機開機自動引導 LXC 容器（ID 102），並於容器內部建置 `minecraft.service` 系統守護服務，實現容器開機自動執行背景 screen 與 Java 處理序。
- **[強固] 引入服務防崩潰與安全關檔機制**：systemd 服務模組配置 `Restart=always` 確保崩潰自啟，且支援關機時自動發送 `"stop"` 指令 safe 封存世界存檔，防止地圖資料毀損。
- **[工具] 新增自啟動一鍵配置腳本**：於 `scratch/` 新增 `configure_mc_autostart.py` 自動化 SSH 部署工具。
- **[工具] 新增網路即時狀態監測腳本**：於 `scratch/` 新增 `check_current_lxc_net.py`，支援一鍵分析 PVE 容器網路配置、運行狀態與 Java 連接埠監聽，協助定位外部連線逾時根因。

### [V35] - 2026-05-16 更新日誌
- **[整合] IoT 溫濕度聯動**：介接 Blynk API，將 Absolute-Axis 儀表板首頁的溫度數據，無縫替換為 ESP32 (`power.ino`) DHT 感測器即時回傳的實體房間溫濕度。
- **[新增] 基礎設施自動化引導**：針對 Proxmox PVE (192.168.0.138) 實作自動化啟動配置。
- **[配置] 虛擬機自動啟動 (Autostart)**：將核心虛擬機 `axis-main` (VM ID 100) 設為開機自動啟動 (`onboot: 1`)，確保硬體重啟後服務能秒速回歸。
- **[維護] 服務狀態巡檢**：遠端觸發 VM 100 啟動並確認 Docker 容器 (`axis-server`, `axis-cloudflared`) 具備 `restart: always` 策略，達成全鏈路開機自啟。

### [V34] - 2026-05-02 更新日誌
- **[新增] Proxmox PVE 深度整合**：實作 Proxmox API 介接，現在可在「虛擬化中心」同步讀取宿主機節點狀態（CPU/RAM）以及實體虛擬機（VM/LXC）清單。
- **[優化] 模組化佈局更新**：重構虛擬化中心介面，區分「PVE 實體虛擬機」與「Docker 容器虛擬機」，提供更清晰的基礎設施概覽。
- **[強固] 快取控制機制**：導入全局版本號控制 (V25)，確保組件更新能即時在瀏覽器生效，解決舊版 HTML/JS 殘留問題。

### [V33] - 2026-05-02 更新日誌
- **[修復] 戰情數據精確化**：初始化並掛載 5.5TB 實體硬碟至 NAS 目錄，修正磁碟容量計算異常問題。
- **[優化] 系統監測邏輯**：重構頻寬差值計算公式，提升流量監測之實時性與穩定性。
- **[強化] 狀態反饋機制**：優化 GitHub 監控器之錯誤提示，當 token 缺失時提供引導式訊息而非空白顯示。

### [V32] - 2026-05-02 更新日誌
- **[新增] 硬碟自動識別系統**：重構硬體監測邏輯，移除硬編碼設備路徑，改採 `lsblk` 動態掃描全機磁碟。
- **[強化] 硬體存取權限**：調整 Docker 配置，啟用 `privileged` 模式並掛載 `/dev`，實現容器內對實體硬碟 SMART 狀態與溫度的直接讀取。
- **[優化] 前後端相容性**：修正 API 回傳格式，確保「NAS 管理中樞」之儲存佔用細節能正確呈現動態掃描數據。

### [V31] - 2026-05-02 更新日誌
- **[修復] Cloudflare Tunnel 連線恢復**：修復了 VM 內部 `docker-compose.yml` 遺失 `cloudflared` 服務的問題，並將 Tunnel 管理模式從「本地管理」遷移至「儀表板管理」，成功恢復 `https://absoluteaxis.dpdns.org/` 存取。
- **[部署] Docker 環境強固化**：新增 `Dockerfile` 並修正 `docker-compose.yml` 的網路配置，移除不存在的 `tailscale_mesh` 網路定義，改採穩定的 `host` 模式。
- **[修復] 環境變數對位**：同步 VM 內部的 `.env` 檔案，補齊缺失的 `CLOUDFLARE_TUNNEL_TOKEN`，確保內網穿透服務正常啟動。

### [V30] - 2026-05-02 更新日誌
- **[部署] Cloudflare Tunnel 整合**：將零信任網路通道 (cloudflared) 模組化整合至 `docker-compose.yml`，並統一由 `.env` 檔案管理 Tunnel Token，實現內網穿透一鍵啟動與基礎設施即代碼 (IaC)。

### [V29] - 2026-05-02 更新日誌
- **[部署] IP 權責釐清**：明確標註 PVE 宿主機 (100.124.203.61) 與 VM 虛擬機之連線對象差異，避免開發者連錯主機導致權限問題。

### [V28] - 2026-05-02 更新日誌
- **[修復] 遠端連線逾時診斷**：確認因網路隔離導致無法存取內部 IP `192.168.0.159`，需透過虛擬網格隧道接通。
- **[部署] 網路隧道對接**：引導使用者於 VM 內部完成 Tailscale 部署，實現真正的全域跨網域 SSH 存取。

### [V27] - 2026-05-02 更新日誌
- **[部署] 遠端存取啟用**：完成 Proxmox VM (axis-main) 的 SSH 遠端連線配置指引，確保開發者可從筆電端直接管控。
- **[環境] 階段三初始化**：確立區域網路 (192.168.0.159) 與 Tailscale 虛擬網格雙軌連線方案，解決跨網域存取需求。

### [V26] - 2026-04-30 更新日誌
- **[架構] Proxmox 遷移準備**：完成 Docker Compose 綁定 IP 動態化，將寫死的 Tailscale IP 改為由 `.env` 動態讀取 (`HOST_IP`)，以支援在全新 Proxmox Ubuntu VM 上的自動化部署。
- **[配置] 環境變數分離**：新增 `.env.example` 檔案，確保新主機部署時具備明確的配置參考。

### [V25] - 2026-04-08 更新日誌
- **[架構] 系統遷移準備**：確認採用 Proxmox 虛擬機器 (VM) 方案進行軟體層部署規劃，以獲得最佳 Docker 執行環境。
- **[功能] 模組精簡**：徹底移除全系統之散熱中心與風扇控制模組（包含前端設定面板、前端邏輯 `thermal.js` 以及後端路由 `thermal.py`）。

### [V24] - 2026-04-06 更新日誌
- **[功能] NAS 配額自定義管理**：管理員現在可以針對每個使用者設定不同的 NAS 儲存空間配額（以 GB 為單位），取代原有的全系統 1GB 統一限制。
- **[介面] 管理員面板優化**：在「帳號管理」的建立與編輯視窗新增「儲存空間配額」輸入項，並在列表中即時顯示各成員配額。
- **[架構] 資料庫模型升級**：`User` 模型新增 `quota_bytes` 欄位，實現資料驅動的儲存限制檢查。
- **[基礎整合] Docker 設施橋接 (Phase 2)**：完成 `docker-compose.yml` 模板化建構，並重構後端 `config.py` 以支援環境變數自動化路徑偵測，實現 100% 容器化部署能力。
- **[功能] 私人網路基礎建設 (Phase 1)**：成功部署 Tailscale 網狀網路，建立 NAS (100.83.64.84) 與本地設備 (100.105.220.99) 的加密安全隧道，支援跨網域高速資料傳輸。
- **[修復] 私有雲 (NAS) 服務恢復**：修復了伺服器磁碟 Read-only 引起的 500 錯誤，並加入後端強固化錯誤處理。
- **[優化] 導航持久化 (Persistence)**：現在系統會記憶使用者最後停留的「頁面視圖」與「雲端路徑」，重新整理後不再跳位。
- **[效能] 空間計算優化**：引入目錄大小快取與 `os.scandir` 遞迴，大幅減少 IO 負擔。
- **[功能] 錯誤回報機制**：前端 NAS 列表現在能直接顯示後端具體報錯資訊，提升調試效率。
- **[功能] 上傳後重啟服務**：在雲端選單中新增「上傳並重啟」選項。
- **遞迴優化**：改用 `os.scandir` 取代 `os.walk` 進行目錄掃描，大幅提升深層目錄的大小計算速度。
- **上傳後重啟服務**：在「建立/上傳」選單新增「上傳並重啟服務」選項，支援上傳完成後自動觸發後端重啟。
- **系統重啟 API**：於 `system.py` 新增 `/api/action/restart` 接口，支援安全終止進程以觸發服務管理器自動重啟。
- **UI 同步強化**：上傳監控器現在會在重啟過程中提供明確的進度回饋。

### [V21] - 2026-04-03
#### 【底層重建模擬：絕對佈局解鎖】
- **不再受限**：徹底移除 `display: flex` 容器限制，回歸最具相容性的文件流佈局。
- **固定定位**：將側邊欄固定於 `position: fixed`，主內容區通過 `margin-left` 絕對避讓。
- **捲軸強制啟動**：在 `body` 顯式開啟 `overflow-y: scroll`，將 Windows 與 Chrome 瀏覽器原生的捲動體驗 100% 還原給使用者。
- **UI 操作強化**：捲軸寬度加大至 12px，確保在高解析度屏幕下也能輕鬆點擊。
- **高度適應**：主內容區 (`.main-content`) 自適應內容高度，保證底部的「系統儲存配額」與「發送廣播」在任何情況下都能排隊呈現。
- **空間優化**：增加底部 padding 至 10rem，確保卡片內容在捲動到底時不再被底部邊界視覺壓迫。
- **全域快取更新**：升級至 V21。

### [V20] - 2026-04-03
#### 【核心佈局重構：全局滾動全解鎖】
- **解鎖 Body**：移除視窗高度限制，恢復瀏覽器原生全局滾動，徹底解決窄屏下卡片被切掉的問題。
- **黏性導覽列**：將側邊欄改為 `position: sticky`，確保長頁面滾動時導覽功能始終在左側待命。
- **捲軸回歸**：主捲軸回到視窗最右側，並維持 10px 的主題色自定義顯化樣式。
- **高度適應**：主內容區 (`.main-content`) 自適應內容高度，保證底部的「系統儲存配額」與「發送廣播」在任何情況下都能排隊呈現。
- **空間優化**：增加底部 padding 至 10rem，確保卡片內容在捲動到底時不再被底部邊界視覺壓迫。
- **全域快取更新**：升級至 V20。

### [V19] - 2026-04-03
#### 【視覺強化：主區域滾動條顯現化】
- **UI 同步**：主內容區 (`.main-content`) 自定義 8px 主題色捲軸，與側邊欄風格統一。
- **空間優化**：增加底部 padding 至 10rem，確保卡片內容在捲動到底時不再被底部邊界視覺壓迫。
- **全域快取更新**：升級至 V19。

### [V18] - 2026-04-03
#### 【佈局重構：側邊選單捲軸定案修復】
- **結構手術**：解耦 Logo 區與導覽區，建立 `.sidebar-nav-container` 獨立滾動容器。
- **Flexbox 硬化**：強制讓 Logo 區不縮放 (`flex-shrink: 0`)，徹底消除空間爭奪。
- **捲軸顯化**：將 8px 主題色捲軸精確掛載至內層容器。
- **全域同步**：全面升級 CSS/JS 快取版本號至 V18。

## [2026-04-03] - 系統全資產遷移準備
### **遷移設施 (Migration Infrastructure)**
- **金級鏡像封裝 (Golden Image Packing)**：完成全機代碼、SQLite 資料庫與 NAS 存儲目錄的 1:1 密封打包。
- **自解壓復原腳本 (Bootstrap Script)**：注入 `restore.sh` 以支援全新 Ubuntu 的一鍵依賴安裝與 Tunnel 註冊。
- **跨平台計畫對接**：完成遷移路徑規劃，確保資料零位移與連線無縫。

## [2026-04-02] - 遠端存取前路強固與 UI 機能優化
### **存取配置修正 (Remote Access Optimization)**
- **隧道拓點清洗**：移除所有實驗性子網域 (`app-axis`)，回歸單一主域 `absoluteaxis.dpdns.org`。
- **Ingress 全路徑重置**：精確校準 `cloudflared` 守護行程，移除路徑過濾規則 (`^/blog`)。
- **雙路徑兼容 (Dual-Path Logic)**：同時開啟 Root 與 WWW 子網域映射，修復因習慣輸入 `www` 導致的連線問題。
- **三維稽核診斷**：完成從伺服器內部到外部 TLS 握手的完整診斷，確認隧道聯網能力 100% 正常。

### **UI 與視覺系統優化 (UI & Aesthetics)**
- **頭像同步機制重構**：實作 `app.js` 之中的同步邏輯，確保「導覽列頭像」與「使用者彈窗頭像」即時聯動。
- **CSS 語義化變數標準化**：於 `index.css` 定義並引用 `--success-color`（成功綠）與 `--danger-color`（危險紅），統一全局狀態色值。
- **彈窗 specificity 修復**：修正 `.user-popover` 之 CSS 優先權衝突，確保 `.active` 狀態能正確觸發顯示。
- **組件結構補完**：於 `popover.html` 補齊頭像顯示元素，增強使用者識別度。

### 2026-04-03 實體化接管與 GitHub 監控增強錄
1. **GitHub 即時監控實裝**：
   - 串接 /api/system_status 回傳 /repos/deven951130/Absolute-Axis 即時數據。
   - 前端 5s 輪詢機制與 Pulse 脈搏動畫同步。
2. **NAS 管理中樞實體化 (Bare-Metal Realization)**：
   - 移除 Crucial/WD RED 模擬 Occupants，改為 ST6000DM003 (6TB) 實體數據。
   - 新增 /api/system/hardware 實體硬件掃描接口，整合 smartctl 報告。
   - 重構 RAID 區域為實體儲存池 (Physical Storage Pool)，支援 JBOD 邏輯監控。
3. **系統架構優化**：
   - 建立 axis.service 自動化啟動守護進程，確保後端穩定。
   - 完成 sudoers 特權配置，支援非 root 調用硬體 S.M.A.R.T 指令。

## [2026-04-01] - 實體數據接軌與架構優化
### **核心更新 (Major Architecture Refactor)**
- **實體硬體監控對接 (Hardware Integrity)**：
    - 移除 `system.py` 中所有的 `random` 模擬隨機值。
    - **頻寬真實化**：實作 `NET_STATE` 緩存機制，精確計算物理網卡 MB/s 流量差值。
    - **溫度實例化**：對接 Linux `coretemp` 接口，提供實體與擬合雙重熱能採集。
    - **OS/GPU 動態識別**：基於系統核心路徑，自動回傳真實的伺服器發行版資訊。
- **前端模組化架構精簡**：
    - 完成 `index.html` 徹底拆解，轉向併發式 `app.js` 動態組件加載。

### **機能修正 (Fixes & Aesthetics)**
- **彈窗視覺修復**：修正模組化加載後的視控疊加問題。
- **NAS 選單解鎖**：開通資料夾層級的「直接下載」與「共用」功能，確保權限對位。
- **配色精確命名**：更新品牌配色名為「火花」與「花火」聯名系列。
