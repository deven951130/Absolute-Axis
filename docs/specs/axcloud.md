# 私有雲（axcloud）規格

程式：`app/storage.py`（路徑、權限、刪除、版本、縮圖）、`app/routers/{nas,cloud,share_links}.py`、`static/js/{nas,cloud-panel,cloud-upload,cloud-preview}.js`、`static/share.html`。

## 1. 路徑與權限
- `space=""` 是自己的空間；`space="u:<帳號>"` 是別人共用給你的檔案。每次請求都重新查共用權限與到期時間，取消後立即失效。
- 權限只有 `view`（看、下載）與 `edit`（另可上傳、改名、移動、刪除）。別人共用的最上層項目不能改名、移動或刪除。
- 以 `.` 開頭的名稱保留給系統（`.trash`、`.versions`、`.uploads`、`.thumbs`），使用者不能建立也看不到。

## 2. 分享連結
- 只有管理員能建立；要開放給會員時由管理員呼叫 `POST /api/features/share_links {"access":"member"}`。
- 預設要登入 Axis、7 天到期（1～90 天），可加密碼（至少 6 字）與下載次數上限，可隨時撤銷。
- 資料庫只存連結代碼的 SHA-256 與密碼雜湊，完整網址只在建立當下顯示一次。密碼試錯有次數限制。
- 下載用 10 分鐘內有效的通行證；它不能當登入憑證，也不能用在別的連結。

## 3. 上傳
1. `POST /api/cloud/uploads`（檔名、大小、位置、`conflict`）→ `ready`／`conflict`／`skipped`
2. `PUT /api/cloud/uploads/{id}?offset=N` 逐段送；網頁每段 8 MB，伺服器上限 32 MB。位置不對時回 409 與目前收到的長度。
3. `POST /api/cloud/uploads/{id}/finish` 核對大小後才放進目的地。沒傳完的暫存 48 小時後清除。

同名時：`ask`（預設）、`replace`（舊檔留成版本）、`rename`、`skip`。

## 4. 保留
- 「最近刪除」預設**不會**自動清除；管理員可在「空間用量」設定天數。會記得原位置，還原時放回去。
- 每個檔案預設留 10 個舊版本，超過就刪最舊的。
- 「最近刪除」與舊版本不算進個人上限，但會佔用磁碟。

## 5. 限制
- 縮圖支援 jpg、png、gif、webp、bmp、avif、tif；HEIC 只顯示圖示。
- 打包下載是邊壓邊送，瀏覽器不會顯示總大小。
- 活動紀錄從 V75 開始記，之前的操作沒有。
