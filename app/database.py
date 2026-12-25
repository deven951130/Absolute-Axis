from sqlalchemy import create_engine, Boolean, Column, Integer, String, DateTime, Float, Text, UniqueConstraint, text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from datetime import datetime
from app.config import SQLALCHEMY_DATABASE_URL

# SQLAlchemy Setup
engine = create_engine(
    SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False}
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

# ORM Models
class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True, nullable=False)
    password_hash = Column(String, nullable=False)
    role = Column(String, default="Member")
    avatar = Column(String, default="")
    quota_bytes = Column(Integer, default=1073741824) # Default 1GB
    status = Column(String, default="Approved")

class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, default=datetime.utcnow)
    username = Column(String, index=True)
    action = Column(String, nullable=False)

class MCPowerDaily(Base):
    """Minecraft 每天處於各狀態的分鐘數（省電成效；DeviceHub spec/power-saving.md §6.3）。"""
    __tablename__ = "mc_power_daily"
    day = Column(String, primary_key=True)        # YYYY-MM-DD（容器時區 Asia/Taipei）
    running_min = Column(Integer, default=0)
    paused_min = Column(Integer, default=0)
    stopped_min = Column(Integer, default=0)

class FileStar(Base):
    __tablename__ = "file_stars"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, index=True)
    path = Column(String, index=True)

class FileShare(Base):
    __tablename__ = "file_shares"
    id = Column(Integer, primary_key=True, index=True)
    owner = Column(String, index=True)
    target = Column(String, index=True)
    path = Column(String, index=True)
    permission = Column(String, default="view")            # view（檢視、下載）/ edit（可上傳、改名、刪除）
    expires_at = Column(DateTime, nullable=True)           # None＝不會到期

class ShareLink(Base):
    """分享連結。網址裡的代碼只存雜湊：資料庫外流也拼不出網址。"""
    __tablename__ = "share_links"
    id = Column(Integer, primary_key=True, index=True)
    token_hash = Column(String, unique=True, index=True, nullable=False)
    root = Column(String, index=True, nullable=False)      # 檔案屬於哪個空間，見 app/storage.py
    path = Column(String, nullable=False)
    created_by = Column(String, index=True, nullable=False)
    password_hash = Column(String, nullable=True)
    login_required = Column(Integer, default=1)            # 1＝要登入 Axis 才能開
    expires_at = Column(DateTime, nullable=False)
    max_downloads = Column(Integer, nullable=True)
    downloads = Column(Integer, default=0)
    revoked_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class FileActivity(Base):
    """檔案活動紀錄（誰在什麼時候對哪個檔案做了什麼）。"""
    __tablename__ = "file_activities"
    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, default=datetime.utcnow, index=True)
    root = Column(String, index=True, nullable=False)
    path = Column(String, index=True, nullable=False)
    username = Column(String, index=True, nullable=False)
    action = Column(String, nullable=False)
    detail = Column(String, nullable=True)

class TrashItem(Base):
    """垃圾桶項目的原位置與刪除時間；沒有這筆資料的是舊版丟進去的，還原到最上層。"""
    __tablename__ = "trash_items"
    id = Column(Integer, primary_key=True, index=True)
    owner = Column(String, index=True, nullable=False)     # 垃圾桶主人（NAS_ROOT/.trash/<owner>）
    stored = Column(String, nullable=False)                # 垃圾桶裡的檔名
    root = Column(String, nullable=False)
    path = Column(String, nullable=False)
    deleted_at = Column(DateTime, default=datetime.utcnow)

class FileVersion(Base):
    __tablename__ = "file_versions"
    id = Column(Integer, primary_key=True, index=True)
    root = Column(String, index=True, nullable=False)
    path = Column(String, index=True, nullable=False)
    stored = Column(String, nullable=False)                # NAS_ROOT/.versions/<stored>
    size = Column(Integer, default=0)
    modified = Column(DateTime, nullable=True)             # 這一版內容原本的修改時間
    created_at = Column(DateTime, default=datetime.utcnow)
    created_by = Column(String, nullable=True)

class UploadSession(Base):
    """分段上傳：斷線後用同一個 id 接著傳。"""
    __tablename__ = "upload_sessions"
    id = Column(String, primary_key=True)
    username = Column(String, index=True, nullable=False)
    root = Column(String, nullable=False)
    path = Column(String, nullable=False)                  # 目的檔案
    size = Column(Integer, nullable=False)
    conflict = Column(String, default="rename")
    created_at = Column(DateTime, default=datetime.utcnow)

class AppSetting(Base):
    """網頁上可改的設定（JSON 文字）。密碼與 token 不放這裡，只放 .env。"""
    __tablename__ = "app_settings"
    key = Column(String, primary_key=True)
    value = Column(Text, nullable=False)

class Notice(Base):
    """給管理員看的通知（告警、備份結果、自動化）。"""
    __tablename__ = "notices"
    id = Column(Integer, primary_key=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    level = Column(String, nullable=False)                 # info / warn / critical
    source = Column(String, index=True, nullable=False)
    title = Column(String, nullable=False)
    body = Column(Text, default="")
    key = Column(String, index=True, nullable=True)        # 同一件事的代號，用來避免重複通知
    read = Column(Integer, default=0)

class MetricSample(Base):
    __tablename__ = "metric_samples"
    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, default=datetime.utcnow, index=True)
    cpu = Column(Float, nullable=True)
    ram = Column(Float, nullable=True)
    disk_sys = Column(Float, nullable=True)
    disk_nas = Column(Float, nullable=True)
    temp = Column(Float, nullable=True)                    # 讀不到就是 None，不用估的

class BackupRun(Base):
    __tablename__ = "backup_runs"
    id = Column(Integer, primary_key=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    finished_at = Column(DateTime, nullable=True)
    status = Column(String, default="running")             # running / ok / failed
    file = Column(String, nullable=True)
    size = Column(Integer, default=0)
    files = Column(Integer, default=0)
    include_nas = Column(Integer, default=0)
    sha256 = Column(String, nullable=True)
    second_ok = Column(Integer, nullable=True)             # 第二份：None＝沒設定、1＝成功、0＝失敗
    verified_at = Column(DateTime, nullable=True)
    verify_ok = Column(Integer, nullable=True)
    message = Column(String, nullable=True)
    created_by = Column(String, nullable=True)

class Automation(Base):
    __tablename__ = "automations"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    trigger = Column(Text, nullable=False)                 # JSON，格式見 app/routers/automation.py
    action = Column(String, nullable=False)
    param = Column(String, nullable=True)
    enabled = Column(Integer, default=1)
    next_run = Column(Float, nullable=True)                # epoch 秒
    created_by = Column(String, nullable=True)

class AutomationRun(Base):
    __tablename__ = "automation_runs"
    id = Column(Integer, primary_key=True, index=True)
    automation_id = Column(Integer, index=True, nullable=False)
    started_at = Column(DateTime, default=datetime.utcnow)
    finished_at = Column(DateTime, nullable=True)
    ok = Column(Integer, nullable=True)
    message = Column(String, nullable=True)
    trigger = Column(String, nullable=True)                # schedule / alert / manual

class MediaMeta(Base):
    """照片拍攝時間的快取；檔案改過（mtime、大小不同）就重讀。"""
    __tablename__ = "media_meta"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, index=True, nullable=False)
    path = Column(String, index=True, nullable=False)
    stamp = Column(String, nullable=False)                 # "<mtime_ns>-<size>"
    taken = Column(String, nullable=True)                  # 本地時間 ISO，讀不到是 None
    width = Column(Integer, nullable=True)
    height = Column(Integer, nullable=True)

class Album(Base):
    __tablename__ = "albums"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, index=True, nullable=False)
    name = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

class AlbumItem(Base):
    __tablename__ = "album_items"
    id = Column(Integer, primary_key=True, index=True)
    album_id = Column(Integer, index=True, nullable=False)
    username = Column(String, index=True, nullable=False)
    path = Column(String, nullable=False)

class WatchProgress(Base):
    __tablename__ = "watch_progress"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, index=True, nullable=False)
    path = Column(String, index=True, nullable=False)
    position = Column(Float, default=0)
    duration = Column(Float, default=0)
    updated_at = Column(DateTime, default=datetime.utcnow)

class Download(Base):
    __tablename__ = "downloads"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, index=True, nullable=False)
    url = Column(Text, nullable=False)
    folder = Column(String, default="")
    name = Column(String, nullable=True)
    size = Column(Integer, nullable=True)                  # 伺服器沒說就是 None
    received = Column(Integer, default=0)
    status = Column(String, default="wait")                # wait / run / done / failed / cancelled
    message = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class VaultBlob(Base):
    """密碼庫：整庫密文，伺服器解不開。保留最近幾版，最大的 version 是目前的。"""
    __tablename__ = "vault_blobs"
    __table_args__ = (UniqueConstraint("username", "version", name="uq_vault_version"),)
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, index=True, nullable=False)
    version = Column(Integer, nullable=False)
    iterations = Column(Integer, nullable=False)
    salt = Column(String, nullable=False)
    iv = Column(String, nullable=False)
    ct = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

class TwoFactor(Base):
    """登入兩步驟驗證；金鑰加密存放，復原碼只存雜湊。"""
    __tablename__ = "two_factor"
    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, nullable=False)
    secret = Column(String, nullable=False)
    last_step = Column(Integer, default=0)                 # 用過的時間格，同一個驗證碼不能再用
    recovery = Column(String, default="[]")
    created_at = Column(DateTime, default=datetime.utcnow)

class HomeItem(Base):
    """家用儀表板的購物清單與留言，所有能用這個功能的人共用。"""
    __tablename__ = "home_items"
    id = Column(Integer, primary_key=True, index=True)
    kind = Column(String, index=True, nullable=False)      # shop / note
    text = Column(String, nullable=False)
    done = Column(Boolean, default=False)
    username = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

class DiskSample(Base):
    """每顆硬碟每天一筆 SMART 重點。"""
    __tablename__ = "disk_samples"
    id = Column(Integer, primary_key=True, index=True)
    disk = Column(String, index=True, nullable=False)      # 序號
    day = Column(String, index=True, nullable=False)       # YYYY-MM-DD
    name = Column(String, nullable=True)
    status = Column(String, nullable=True)
    temp = Column(Integer, nullable=True)
    reallocated = Column(Integer, nullable=True)
    pending = Column(Integer, nullable=True)
    hours = Column(Integer, nullable=True)
    life_left = Column(Integer, nullable=True)

class SharedFolder(Base):
    __tablename__ = "shared_folders"
    __table_args__ = {"sqlite_autoincrement": True}        # 編號不重複使用：舊備份、快照裡的 @編號 不會變成別的資料夾
    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True, nullable=False)
    quota_bytes = Column(Integer, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

class SharedAccess(Base):
    __tablename__ = "shared_access"
    id = Column(Integer, primary_key=True, index=True)
    folder_id = Column(Integer, index=True, nullable=False)
    username = Column(String, index=True, nullable=False)
    permission = Column(String, nullable=False)            # view / edit

class AppPassword(Base):
    """WebDAV 連線密碼，只存雜湊。"""
    __tablename__ = "app_passwords"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, index=True, nullable=False)
    name = Column(String, nullable=False)
    digest = Column(String, unique=True, nullable=False)
    read_only = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    used_at = Column(DateTime, nullable=True)

class FileIndex(Base):
    __tablename__ = "file_index"
    id = Column(Integer, primary_key=True)
    owner = Column(String, index=True, nullable=False)
    path = Column(String, nullable=False)
    name = Column(String, index=True, nullable=False)      # 小寫檔名
    is_dir = Column(Integer, default=0)
    size = Column(Integer, default=0)
    mtime = Column(Integer, default=0)

class VMAccount(Base):
    __tablename__ = "vm_accounts"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True, nullable=False)
    password = Column(String, nullable=False)
    vmid = Column(Integer, nullable=True)
    description = Column(String, nullable=True)

class Gig(Base):
    __tablename__ = "gigs"
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, nullable=False)
    description = Column(String, nullable=False)
    budget = Column(Integer, nullable=False)
    creator = Column(String, nullable=False)
    worker = Column(String, nullable=True)
    status = Column(String, default="Open")
    reject_reason = Column(String, nullable=True)
    contact = Column(String, nullable=True)
    contact_email = Column(String, nullable=True)  # 訪客單主的通知信箱（不公開，見 docs/specs/gig-notify.md）
    created_at = Column(DateTime, default=datetime.utcnow)

class GigNotification(Base):
    """接案中樞通知單主（docs/specs/gig-notify.md）。登入單主看站內通知；訪客單主只留待寄紀錄。"""
    __tablename__ = "gig_notifications"
    id = Column(Integer, primary_key=True, index=True)
    gig_id = Column(Integer, nullable=False, index=True)
    recipient = Column(String, nullable=True, index=True)   # 登入單主的帳號；訪客為 None
    recipient_email = Column(String, nullable=True)         # 訪客單主的信箱；登入單主為 None
    kind = Column(String, nullable=False)                   # accepted / rejected / completed
    message = Column(String, nullable=False)
    read = Column(Integer, default=0)
    external_status = Column(String, default="none")        # none（站內）/ held（外部寄送開關關閉，未寄）
    created_at = Column(DateTime, default=datetime.utcnow)

class Feedback(Base):
    __tablename__ = "feedbacks"
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, nullable=False)
    content = Column(String, nullable=False)
    creator = Column(String, nullable=False)
    category = Column(String, nullable=False)
    status = Column(String, default="Pending")
    response = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


# Dependency to get DB session
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_columns(table: str, columns: dict):
    """舊資料庫補欄位（create_all 只會建新表，不會改舊表）。columns＝{欄位: SQL 型別與預設值}"""
    with engine.begin() as conn:
        have = {r[1] for r in conn.execute(text(f"PRAGMA table_info({table});")).fetchall()}
        for name, ddl in columns.items():
            if have and name not in have:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl};"))
                print(f"[DB_UPGRADE] {table}.{name} added.")
