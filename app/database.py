from sqlalchemy import create_engine, Column, Integer, String, DateTime, Text, text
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
