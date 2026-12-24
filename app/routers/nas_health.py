"""NAS：硬碟健康、儲存池計畫、快照、推播。整台主機的功能只限管理員；快照瀏覽與還原只看得到自己的檔案。"""
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import diskhealth, push, snapshots, storage
from app.features import require_feature, set_setting
from app.utils import log_event, require_admin

router = APIRouter(prefix="/api/nas-admin", tags=["nas-admin"])


def _try(fn, *a):
    try:
        return fn(*a)
    except (diskhealth.DiskError, snapshots.SnapshotError) as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---------- 硬碟 ----------
@router.get("/disks")
def disks(user: dict = Depends(require_admin)):
    if diskhealth.latest["at"] is None:
        diskhealth.sample()
    return {"at": diskhealth.latest["at"], "disks": [{**d, "trend": diskhealth.trend(d["key"]), "history": diskhealth.history(d["key"])} for d in diskhealth.latest["disks"]], "pools": diskhealth.latest["pools"]}


@router.post("/disks/sample")
def sample_now(user: dict = Depends(require_admin)):
    diskhealth.sample()
    return {"status": "ok"}


class TestRequest(BaseModel):
    device: str
    kind: str = "short"


@router.post("/disks/test")
def start_test(req: TestRequest, user: dict = Depends(require_admin)):
    _try(diskhealth.self_test, req.device, req.kind)
    log_event(user["username"], f"NAS: Started {req.kind} self-test on {req.device}")
    return {"status": "ok"}


@router.get("/disks/test")
def test_log(device: str, user: dict = Depends(require_admin)):
    return _try(diskhealth.self_test_log, device)


# ---------- 儲存池計畫 ----------
@router.get("/plan")
def plan_disks(user: dict = Depends(require_admin)):
    from app.routers import system
    return diskhealth.free_disks(system._lsblk_devices() or [])


class PlanRequest(BaseModel):
    level: str
    tool: str = "mdadm"
    disks: list[str] = Field(max_length=32)


@router.post("/plan")
def make_plan(req: PlanRequest, user: dict = Depends(require_admin)):
    """只回傳文字，不執行。"""
    return _try(diskhealth.plan, req.level, req.tool, req.disks)


# ---------- 快照 ----------
@router.get("/snapshots")
def snapshot_list(user: dict = Depends(require_feature("snapshots"))):
    out = {"snapshots": snapshots.names(), "running": snapshots.progress["running"], "files": snapshots.progress["files"]}
    if user["role"] == "Administrator":
        out.update(settings=snapshots.settings(), rule321=snapshots.three_two_one())
    return out


def _background():
    try:
        print(f"[SNAPSHOT] {snapshots.create()}")
    except Exception as e:
        from app.notify import notify
        notify("warn", "快照失敗", str(e) if isinstance(e, snapshots.SnapshotError) else type(e).__name__, "snapshot")


@router.post("/snapshots")
def snapshot_create(user: dict = Depends(require_admin)):
    if snapshots.progress["running"]:
        raise HTTPException(status_code=409, detail="已經有快照在進行")
    log_event(user["username"], "NAS: Started snapshot")
    threading.Thread(target=_background, daemon=True).start()
    return {"status": "started"}


class SnapSettings(BaseModel):
    keep: int = Field(ge=1, le=365)


@router.post("/snapshots/settings")
def snapshot_settings(req: SnapSettings, user: dict = Depends(require_admin)):
    set_setting("snapshots", req.model_dump())     # 下次做快照時才清舊的
    return {"status": "ok"}


@router.post("/snapshots/offsite")
def offsite(user: dict = Depends(require_admin)):
    set_setting("offsite_at", time.time())
    return {"status": "ok"}


@router.delete("/snapshots/{name}")
def snapshot_delete(name: str, user: dict = Depends(require_admin)):
    _try(snapshots.remove, name)
    log_event(user["username"], f"NAS: Deleted snapshot {name}")
    return {"status": "ok"}


def _owner(user: dict, space: str) -> str:
    """自己的檔案，或有權限的共用資料夾。"""
    if space and not space.startswith("u:@"):
        raise HTTPException(status_code=400, detail="位置不正確")
    return storage.resolve(user, "", space).owner


@router.get("/snapshots/{name}/files")
def snapshot_files(name: str, path: str = "", space: str = "", user: dict = Depends(require_feature("snapshots"))):
    return _try(snapshots.listing, name, _owner(user, space), path)


class RestoreRequest(BaseModel):
    path: str = ""
    space: str = ""


@router.post("/snapshots/{name}/restore")
def snapshot_restore(name: str, req: RestoreRequest, user: dict = Depends(require_feature("snapshots"))):
    return {"folder": _try(snapshots.restore, user, name, req.path, _owner(user, req.space))}


# ---------- 推播 ----------
@router.get("/push")
def push_status(user: dict = Depends(require_admin)):
    return {"channels": push.channels(), "level": push.level(), "last": push.last}


class PushSettings(BaseModel):
    level: str = Field(pattern="^(info|warn|critical)$")


@router.post("/push")
def push_settings(req: PushSettings, user: dict = Depends(require_admin)):
    set_setting("push_level", req.level)
    return {"status": "ok"}


@router.post("/push/test")
def push_test(user: dict = Depends(require_admin)):
    if not push.channels():
        raise HTTPException(status_code=400, detail="還沒有設定推播網址")
    return push.send("info", "Axis 測試通知", "看到這則訊息代表推播設定成功。", force=True)
