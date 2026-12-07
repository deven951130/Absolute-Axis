# 規格：合併到 main 後自動部署

- 任務：零拓工程 T-20261202-02（來源：老闆 2026-12-02 對話）
- 狀態：草案（隨 PR 送審；公開儲存庫，合併與伺服器啟用都要老闆核准）
- 相關程式：`scripts/auto_deploy.py`、`deploy/axis-auto-deploy.service`、`deploy/axis-auto-deploy.timer`、`app/routers/deploy.py`、`static/js/admin.js`
- 相關測試：`tests/test_auto_deploy.py`、`tests/test_deploy_status.py`

## 1. 目的

目前每次合併到 `main` 都要老闆登入伺服器手動 `git pull` ＋ `docker compose up -d --build`。
公開儲存庫的合併本來就要老闆核准，所以「核准合併」就等於「核准上線」。
本規格讓伺服器自己定時檢查 `origin/main`，有新 commit 時先跑測試，**測試通過才更新並重啟服務**。

## 2. 範圍

- 只部署 `axis-server` 服務（`docker compose up -d --build axis-server`）。cloudflared、minecraft-server 不動。
- 只做快轉（fast-forward）更新；不合併、不 rebase、不強制覆蓋本機修改。
- 失敗時唯一的自動動作是**回到原本的 commit 並重啟舊版**；其他一律停下來留紀錄，等人處理。
- 不讀取、不輸出 `.env`；測試在不含 `.env` 的乾淨工作樹中執行。

## 3. 執行方式

- 由主機的 systemd timer 每 5 分鐘執行一次（開機後 2 分鐘第一次）：
  `python3 scripts/auto_deploy.py --repo <儲存庫路徑>`
- 只用 Python 標準函式庫，主機不需要額外安裝套件；需要 `git`、`docker`（含 compose 外掛）。
- 同一時間只能有一個在跑（`.deploy/lock`，`flock` 不阻塞；拿不到鎖就直接結束）。

| 參數 | 預設 | 說明 |
| --- | --- | --- |
| `--repo` | 目前目錄 | 伺服器上的儲存庫（就是 `docker compose` 所在目錄） |
| `--branch` | `main` | 追蹤的遠端分支 |
| `--service` | `axis-server` | 要重建的 compose 服務 |
| `--health-url` | `http://127.0.0.1:8000/` | 重啟後檢查的網址，回應 HTTP 狀態碼 < 500 算正常 |
| `--health-timeout` | `90` | 健康檢查最多等幾秒 |
| `--test-timeout` | `1200` | 測試最多跑幾秒，超過算失敗 |
| `--dry-run` | 否 | 只判斷要不要部署、印出原因，不跑測試、不改任何東西 |

## 4. 流程

1. `git fetch origin <branch>`。失敗 → 結果 `fetch_failed`，結束。
2. `HEAD` 等於 `origin/<branch>` → 沒有新 commit，**不寫紀錄**，結束。
3. `origin/<branch>` 等於 `status.json` 的 `last_failed_commit` → 這個 commit 已經失敗過，不重試，結束（有更新的 commit 才會再試）。
4. `HEAD` 不是 `origin/<branch>` 的祖先（伺服器上有人另外 commit 或切了分支）→ `not_fast_forward`，結束。
5. 已追蹤檔案有未提交的修改（`git status --porcelain --untracked-files=no` 不是空的）→ `dirty_worktree`，結束。
6. **測試閘門**：
   1. `git worktree add --detach <暫存目錄> <新 commit>`（不含 `.env`、資料庫等未追蹤檔）。
   2. `docker build -t axis-server:autodeploy-test <暫存目錄>`。
   3. `docker run --rm axis-server:autodeploy-test sh -c "pip install -r requirements-dev.txt && python -m pytest tests -q"`。
   4. 不論結果，移除暫存工作樹與測試映像。
   5. 建置或測試失敗、逾時 → `tests_failed`，記下 `last_failed_commit`，**正式服務完全沒動**，結束。
7. **更新**：`git merge --ff-only <新 commit>`。失敗 → `update_failed`，結束（工作樹沒動）。
8. **重啟**：`docker compose up -d --build <service>`，接著健康檢查。
9. 重啟或健康檢查失敗 → **回退**：`git reset --keep <舊 commit>`（有本機修改時 git 會拒絕，不會覆蓋），再 `docker compose up -d --build <service>` 與健康檢查。
   - 回退成功 → `deploy_failed_rolled_back`，記下 `last_failed_commit`。
   - 回退也失敗 → `rollback_failed`（服務可能停擺，需要人處理），記下 `last_failed_commit`。
10. 成功 → `deployed`，更新 `last_deployed_commit` 與時間，清除 `last_failed_commit`。

結束碼：沒事或部署成功 `0`；其他結果 `1`（systemd 會把 unit 標成 failed，方便 `systemctl status` 看到）。

## 5. 紀錄（伺服器本機）

都在儲存庫的 `.deploy/`（已加入 `.gitignore`，不會 commit）。容器透過 `.:/app` 掛載讀得到。

- `.deploy/status.json`：
  ```json
  {
    "last_deployed_commit": "abc1234…", "last_deployed_subject": "…", "last_deployed_at": "2026-12-04T14:30:00+08:00",
    "last_failed_commit": null,
    "last_attempt": {"at": "…", "commit": "…", "subject": "…", "result": "deployed", "message": "…"}
  }
  ```
- `.deploy/deploy-log.jsonl`：每次有動作（第 3 步以後）追加一行，格式同 `last_attempt`；只保留最後 200 行。
- `message` 最多 2000 字元（測試失敗時放輸出最後 40 行）。

## 6. 管理頁顯示

- `GET /api/admin/deploy-status`（僅管理員；非管理員 403）回傳：
  - `enabled`：`.deploy/status.json` 存在（代表伺服器已啟用自動部署）。
  - `last_deployed_commit`、`last_deployed_subject`、`last_deployed_at`、`last_failed_commit`、`last_attempt`。
  - `recent`：最近 10 筆紀錄，新的在前。
  - 檔案不存在 → `enabled: false`，其他欄位為 `null`／空陣列；檔案壞掉 → 一樣當作沒有資料，不回 500。
- 「帳號管理」頁上方顯示一行：最後部署的 commit（前 7 碼＋標題）與時間；最近一次嘗試不是 `deployed` 時，加一行結果與時間。沒啟用時顯示「自動部署未啟用」。commit 標題一律用 `textContent` 顯示。

## 7. 不做的事

- 不自動部署 `main` 以外的分支、不部署 PR。
- 不自動清除 Docker 映像或 volume（除了自己建的 `axis-server:autodeploy-test`）。
- 不發通知信（之後要做另開任務）。
- 不處理資料庫遷移；需要遷移的 PR 要在 PR 描述寫明，由老闆手動部署（先停用 timer）。

## 8. 驗收

1. 沒有新 commit：執行後沒有新紀錄、服務沒重啟。
2. 新 commit 測試通過：伺服器 `HEAD` 變成新 commit，`axis-server` 重建，管理頁顯示新 commit 與時間。
3. 新 commit 測試失敗：`HEAD` 不變、服務沒重啟，紀錄 `tests_failed`；之後每 5 分鐘不會重跑同一個 commit。
4. 重啟後健康檢查失敗：回到舊 commit、舊版重新啟動，紀錄 `deploy_failed_rolled_back`。
5. 伺服器有未提交修改：紀錄 `dirty_worktree`，什麼都不動。
6. 非管理員呼叫 `/api/admin/deploy-status` 得到 403。

## 9. 伺服器啟用步驟（老闆核准後執行）

見 `deploy/README.md`。
