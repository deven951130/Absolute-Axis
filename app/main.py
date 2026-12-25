from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, FileResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
import os
from sqlalchemy import text

# Config mapping & Routers
from app.config import BASE_PATH, ALLOWED_ORIGINS
from app.database import engine, Base, ensure_columns
from app.utils import init_db_user
from app.routers import auth, admin, user, system, docker, nas, proxmox, minecraft, smart_home, vm_user, gigs, feedback, github_repos, devicehub, goals, assistant, deploy, cloud, share_links, backup as backup_api, monitor as monitor_api, automation as automation_api, media, downloads, vault, ai_docs, home, nas_health, security, shared_folders, webdav
from app import automation, backup, diskhealth, features, fileindex, jobs, monitor, snapshots

# 不對外提供 API 文件頁與 openapi.json（安全性修正：不公開完整 API 清單）
app = FastAPI(title="Absolute Axis Server", docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def security_headers(request, call_next):
    """基本安全標頭：禁止 MIME 嗅探、只允許同源嵌入、不外傳完整來源網址。"""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response

# Initialize Database Tables
Base.metadata.create_all(bind=engine)

# 自動升級資料庫欄位 (為 gigs 資料表在舊庫中新增 reject_reason 欄位)
try:
    with engine.begin() as conn:
        res = conn.execute(text("PRAGMA table_info(gigs);")).fetchall()
        cols = [r[1] for r in res]
        if "reject_reason" not in cols:
            conn.execute(text("ALTER TABLE gigs ADD COLUMN reject_reason VARCHAR;"))
            print("[DB_UPGRADE] Column 'reject_reason' added to table 'gigs' successfully.")
except Exception as e:
    print(f"[DB_UPGRADE] Warning: failed to auto-upgrade gigs table schema: {e}")

# 自動升級資料庫欄位 (為 gigs 資料表在舊庫中新增 contact 欄位)
try:
    with engine.begin() as conn:
        res = conn.execute(text("PRAGMA table_info(gigs);")).fetchall()
        cols = [r[1] for r in res]
        if "contact" not in cols:
            conn.execute(text("ALTER TABLE gigs ADD COLUMN contact VARCHAR;"))
            print("[DB_UPGRADE] Column 'contact' added to table 'gigs' successfully.")
except Exception as e:
    print(f"[DB_UPGRADE] Warning: failed to auto-upgrade gigs table schema for contact: {e}")

# 自動升級資料庫欄位 (為 gigs 資料表在舊庫中新增 contact_email 欄位，docs/specs/gig-notify.md)
try:
    with engine.begin() as conn:
        res = conn.execute(text("PRAGMA table_info(gigs);")).fetchall()
        cols = [r[1] for r in res]
        if "contact_email" not in cols:
            conn.execute(text("ALTER TABLE gigs ADD COLUMN contact_email VARCHAR;"))
            print("[DB_UPGRADE] Column 'contact_email' added to table 'gigs' successfully.")
except Exception as e:
    print(f"[DB_UPGRADE] Warning: failed to auto-upgrade gigs table schema for contact_email: {e}")

# 自動升級資料庫欄位 (為 users 資料表在舊庫中新增 status 欄位)
try:
    with engine.begin() as conn:
        res = conn.execute(text("PRAGMA table_info(users);")).fetchall()
        cols = [r[1] for r in res]
        if "status" not in cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN status VARCHAR DEFAULT 'Approved';"))
            print("[DB_UPGRADE] Column 'status' added to table 'users' successfully.")
except Exception as e:
    print(f"[DB_UPGRADE] Warning: failed to auto-upgrade users table schema: {e}")

ensure_columns("file_shares", {"permission": "VARCHAR DEFAULT 'view'", "expires_at": "DATETIME"})

init_db_user()

# Minecraft 省電成效：容器模式時每分鐘記錄一次狀態（DeviceHub spec/power-saving.md §6.3）
if minecraft.MC_CONTAINER:
    minecraft.start_power_logger()
    # D-21：DeviceHub 的伺服器排程關機進入預告時，有玩家就在遊戲內廣播一次（power-saving §10.10 (30)）
    minecraft.start_shutdown_notifier(devicehub.power_rules_for_notice)



# 背景排程：監控取樣、自動化規則（AXIS_SCHEDULER=0 關閉）
backup.recover_interrupted()
downloads.recover_interrupted()
monitor.LISTENERS.append(automation.on_alert)
jobs.every(60, "monitor", monitor.tick)
jobs.every(3600, "disk-health", diskhealth.sample, delay=40)
jobs.every(1800, "file-index", fileindex.rebuild_all, delay=90)
automation.register_action("reindex", "重建檔名索引", fileindex.rebuild_all)
jobs.every(20, "automation", automation.tick)
jobs.start()

# CORS - 讀取環境變數 ALLOWED_ORIGINS，預設值為 * 向下相容
# 需要跨來源時在 .env 設定 ALLOWED_ORIGINS=https://你的網域（多個用逗號分隔）
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ----------------- 路由掛載 (Router Inclusion) -----------------
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(user.router)
app.include_router(system.router)
app.include_router(docker.router)
app.include_router(nas.router)
app.include_router(proxmox.router)
app.include_router(minecraft.router)
app.include_router(smart_home.router)
app.include_router(vm_user.router)
app.include_router(gigs.router)
app.include_router(feedback.router)
app.include_router(github_repos.router)
app.include_router(devicehub.router)
app.include_router(goals.router)
app.include_router(assistant.router)
app.include_router(deploy.router)
app.include_router(features.router)
app.include_router(cloud.router)
app.include_router(share_links.router)
app.include_router(backup_api.router)
app.include_router(monitor_api.router)
app.include_router(automation_api.router)
app.include_router(media.router)
app.include_router(downloads.router)
app.include_router(vault.router)
app.include_router(ai_docs.router)
app.include_router(home.router)
app.include_router(nas_health.router)
app.include_router(shared_folders.router)
app.include_router(webdav.router)
app.include_router(security.router)


# ----------------- 靜態與首頁路由 -----------------
# 注意：這行必須放在所有 API 路由之後，以免遮蔽 API
app.mount("/static", StaticFiles(directory=os.path.join(BASE_PATH, "static")), name="static")

# 擺放首頁入口之動態注入與路由映射
import time as _time

@app.get("/")
@app.get("/main")
@app.get("/virtual")
@app.get("/iot")
@app.get("/axcloud")
@app.get("/nas")
@app.get("/axai")
@app.get("/livedata")
@app.get("/system")
@app.get("/idmanage")
@app.get("/multiverse")
@app.get("/login")
@app.get("/gigs")
@app.get("/code-share")
@app.get("/feedback-hub")
@app.get("/goals")
@app.get("/ops")
@app.get("/media")
@app.get("/vault")
@app.get("/home")
def home():
    index_path = os.path.join(BASE_PATH, "static", "index.html")
    if os.path.exists(index_path):
        with open(index_path, "r", encoding="utf-8") as f:
            html = f.read()
        # 注入版本號，使用即時時間戳確保每次請求均破除瀏覽器快取
        html = html.replace("?v=AXIS_VER", f"?v={int(_time.time())}")
        headers = {
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0"
        }
        return HTMLResponse(content=html, headers=headers)
    return HTMLResponse(content="<h1>Index.html not found in static/</h1>", status_code=404)



# 舊網址拼錯（/virtal）：書籤與舊連結轉到正確的頁面
@app.get("/virtal")
def old_virtual_url():
    return RedirectResponse("/virtual", status_code=301)


@app.get("/logo.jpg")
def logo():
    logo_path = os.path.join(BASE_PATH, "static", "logo.jpg")
    if os.path.exists(logo_path):
        return FileResponse(logo_path)
    return HTMLResponse(status_code=404)
