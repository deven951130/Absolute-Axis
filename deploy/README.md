# 自動部署：伺服器啟用步驟

規格：`docs/specs/auto-deploy.md`。以下在伺服器上、以擁有儲存庫且能執行 `docker` 的帳號操作。
`<REPO>` 換成伺服器上儲存庫的實際路徑（就是平常執行 `docker compose up -d --build` 的目錄）。

## 1. 先手動部署這個版本一次

```bash
cd <REPO>
git status            # 確認沒有未提交的修改（有的話先處理，否則自動部署會停在 dirty_worktree）
git pull --ff-only
docker compose up -d --build
```

## 2. 試跑（不改任何東西）

```bash
python3 scripts/auto_deploy.py --repo <REPO> --dry-run
echo $?               # 0＝正常
```

沒有新 commit 時不會印任何東西；有新 commit 時印出「dry-run：會部署 …」。

## 3. 安裝 systemd timer

```bash
sudo cp deploy/axis-auto-deploy.service deploy/axis-auto-deploy.timer /etc/systemd/system/
sudo nano /etc/systemd/system/axis-auto-deploy.service   # 把 REPLACE_WITH_USER 和 3 個路徑改成實際值
sudo systemctl daemon-reload
sudo systemctl enable --now axis-auto-deploy.timer
systemctl list-timers axis-auto-deploy.timer             # 確認下次執行時間
```

## 4. 確認

- 手動觸發一次：`sudo systemctl start axis-auto-deploy.service`，再看 `systemctl status axis-auto-deploy.service`。
- 紀錄：`cat <REPO>/.deploy/status.json`、`tail <REPO>/.deploy/deploy-log.jsonl`；執行輸出：`journalctl -u axis-auto-deploy.service -n 50`。
- 管理頁「帳號管理」上方會顯示最後部署的 commit 與時間（第一次部署成功之後才有）。

## 暫停／停用

- 暫停（例如要手動部署需要資料庫遷移的版本）：`sudo systemctl stop axis-auto-deploy.timer`，完成後 `sudo systemctl start axis-auto-deploy.timer`。
- 停用：`sudo systemctl disable --now axis-auto-deploy.timer`。

## 失敗時

| 結果 | 代表 | 處理 |
| --- | --- | --- |
| `tests_failed` | 新 commit 測試沒過，正式服務沒動 | 修好後合併新的 commit，會自動再試 |
| `deploy_failed_rolled_back` | 新版啟動或健康檢查失敗，已回到舊版 | 看 `message` 與 `docker compose logs axis-server` |
| `rollback_failed` | 回到舊版後也起不來 | **需要人處理**：`docker compose logs axis-server` |
| `dirty_worktree`／`not_fast_forward` | 伺服器上有人改了檔案或 commit | 處理掉本機修改後自動恢復 |
| `fetch_failed` | 連不到 GitHub | 網路恢復後自動恢復 |

同一個失敗的 commit 不會重試；合併更新的 commit 才會再試。
