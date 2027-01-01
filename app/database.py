from sqlalchemy import create_engine, Column, Integer, String, DateTime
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

class PcBackupDevice(Base):
    """要備份到 Axis 的電腦（docs/specs/pc-backup.md）。"""
    __tablename__ = "pc_backup_devices"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, index=True, nullable=False)   # 用編號不用名稱：改名後備份仍是同一個人的
    name = Column(String, nullable=False)
    machine = Column(String, nullable=True)                 # 備份程式隨機產生的代碼，用來分辨同名的電腦
    folder = Column(String, unique=True, nullable=False)    # NAS_ROOT/.pc-backup/<folder>
    key_hash = Column(String, unique=True, nullable=True)   # 這台電腦專用金鑰的 SHA-256；None＝已登出或停用
    status = Column(String, nullable=True)                  # running / ok / partial / error；None＝還沒備份過
    message = Column(String, nullable=True)
    files = Column(Integer, default=0)
    bytes = Column(Integer, default=0)
    last_seen = Column(DateTime, nullable=True)
    last_ok = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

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
