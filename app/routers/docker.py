import urllib3
import docker
import socket
from concurrent.futures import ThreadPoolExecutor
from fastapi import APIRouter, Depends, HTTPException
from app.models import DockerControlRequest, DeployVMRequest
from app.utils import require_admin, get_current_user_obj, log_event

# Hide SSL warnings if Docker connects over unverified HTTPS sometimes
urllib3.disable_warnings()

try:
    client = docker.from_env()
except Exception:
    client = None

router = APIRouter(prefix="/api/docker", tags=["docker"])

@router.get("/containers")
def list_containers(user: dict = Depends(get_current_user_obj)):
    if not client: return []
    try:
        res = []
        for c in client.containers.list(all=True):
            # parse ports to mimic original format for UI
            ports_str = ""
            vnc_port = None
            if c.ports:
                for int_p, ext_ps in c.ports.items():
                    if ext_ps:
                        host_p = ext_ps[0].get('HostPort', '')
                        ports_str += f"{host_p}->{int_p.split('/')[0]} "
                        if "8006" in int_p or "3000" in int_p or "6080" in int_p:
                            vnc_port = host_p
                            
            res.append({
                "ID": c.short_id,
                "Names": c.name,
                "Image": c.image.tags[0] if c.image.tags else c.image.id[:12],
                "State": c.status,
                "Status": c.status.upper(),
                "Ports": ports_str.strip(),
                "vnc_port": vnc_port
            })
        return res
    except Exception as e:
        print(f"Docker SDK error: {e}")
        return []

@router.post("/control")
def control_docker(req: DockerControlRequest, user: dict = Depends(require_admin)):
    if not client: raise HTTPException(status_code=500, detail="Docker SDK not connected.")
    try:
        container = client.containers.get(req.container_id)
        if req.action == "start": container.start()
        elif req.action == "stop": container.stop()
        elif req.action == "restart": container.restart()
        elif req.action == "rm": container.remove(force=True)
        else:
            raise HTTPException(status_code=400, detail="Unknown action")
            
        log_event(user["username"], f"Virtual Center: {req.action.upper()} (SDK) container {req.container_id[:8]}")
        return {"status": "ok"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ---------- 容器細節、用量、映像（只限管理員：環境變數、掛載路徑與紀錄都可能含敏感資訊） ----------
def _docker():
    if not client:
        raise HTTPException(status_code=503, detail="連不上 Docker")
    return client


def _container(cid: str):
    try:
        return _docker().containers.get(cid)
    except docker.errors.NotFound:
        raise HTTPException(status_code=404, detail="找不到這個容器")


@router.get("/containers/{cid}/logs")
def container_logs(cid: str, tail: int = 200, user: dict = Depends(require_admin)):
    raw = _container(cid).logs(tail=max(1, min(tail, 2000)), timestamps=True)
    return {"text": raw[-400_000:].decode("utf-8", "replace")}


def parse_stats(s: dict) -> dict:
    """docker stats 的算法：CPU 用兩次取樣的差；記憶體扣掉可回收的檔案快取。"""
    cpu, pre = s.get("cpu_stats") or {}, s.get("precpu_stats") or {}
    used = (cpu.get("cpu_usage") or {}).get("total_usage", 0) - (pre.get("cpu_usage") or {}).get("total_usage", 0)
    system = cpu.get("system_cpu_usage", 0) - pre.get("system_cpu_usage", 0)
    mem = s.get("memory_stats") or {}
    cache = (mem.get("stats") or {}).get("inactive_file", 0)
    nets = (s.get("networks") or {}).values()
    return {"cpu": round(used / system * (cpu.get("online_cpus") or 1) * 100, 1) if system > 0 and used >= 0 else None,
            "mem": max(0, mem["usage"] - cache) if "usage" in mem else None, "mem_limit": mem.get("limit"),
            "rx": sum(n.get("rx_bytes", 0) for n in nets), "tx": sum(n.get("tx_bytes", 0) for n in nets)}


@router.get("/stats")
def all_stats(user: dict = Depends(require_admin)):
    """執行中容器的用量。每個約要 1 秒取樣，所以平行讀。"""
    running = _docker().containers.list()

    def one(c):
        try:
            return {"id": c.short_id, **parse_stats(c.stats(stream=False))}
        except Exception:
            return {"id": c.short_id}
    with ThreadPoolExecutor(max_workers=8) as ex:
        return list(ex.map(one, running))


@router.get("/containers/{cid}/inspect")
def container_inspect(cid: str, user: dict = Depends(require_admin)):
    c = _container(cid)
    a, cfg, host = c.attrs, c.attrs.get("Config") or {}, c.attrs.get("HostConfig") or {}
    state = a.get("State") or {}
    return {
        "name": c.name, "image": cfg.get("Image"), "created": a.get("Created"), "started": state.get("StartedAt"), "status": state.get("Status"),
        "exit_code": state.get("ExitCode"), "health": (state.get("Health") or {}).get("Status"), "restarts": a.get("RestartCount"),
        "restart_policy": (host.get("RestartPolicy") or {}).get("Name") or "no", "network": host.get("NetworkMode"),
        "mounts": [{"from": m.get("Source") or m.get("Name"), "to": m.get("Destination"), "rw": m.get("RW")} for m in a.get("Mounts") or []],
        "env": sorted(e.split("=", 1)[0] for e in cfg.get("Env") or []),   # 只給名稱：值可能是密碼或 token
    }


@router.get("/images")
def list_images(user: dict = Depends(require_admin)):
    d = _docker()
    used = {}
    for c in d.containers.list(all=True):
        used.setdefault(c.attrs.get("Image"), []).append(c.name)
    return sorted(({"id": i.id, "tags": i.tags, "size": i.attrs.get("Size") or 0, "created": i.attrs.get("Created"), "used_by": used.get(i.id, [])}
                   for i in d.images.list()), key=lambda x: -x["size"])


@router.delete("/images/{image_id}")
def remove_image(image_id: str, user: dict = Depends(require_admin)):
    d = _docker()
    if any(c.attrs.get("Image") == image_id for c in d.containers.list(all=True)):
        raise HTTPException(status_code=409, detail="還有容器在用這個映像，不能刪除")
    try:
        d.images.remove(image_id)   # 不加 force：Docker 自己再擋一次
    except docker.errors.NotFound:
        raise HTTPException(status_code=404, detail="找不到這個映像")
    except docker.errors.APIError as e:
        raise HTTPException(status_code=409, detail=f"Docker 拒絕刪除：{e.explanation or '使用中'}"[:200])
    log_event(user["username"], f"Virtual Center: Removed image {image_id[:19]}")
    return {"status": "ok"}


def get_free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(('localhost', 0))
    port = s.getsockname()[1]
    s.close()
    return port

@router.post("/deploy")
def deploy_vm(req: DeployVMRequest, user: dict = Depends(require_admin)):
    if not client: raise HTTPException(status_code=500, detail="Docker SDK not connected.")
    
    os_map = {
        "win11": {"type": "dockurr", "image": "dockurr/windows", "env_ver": "win11", "internal_port": 8006},
        "win10": {"type": "dockurr", "image": "dockurr/windows", "env_ver": "win10", "internal_port": 8006},
        "win-server": {"type": "dockurr", "image": "dockurr/windows", "env_ver": "win2022", "internal_port": 8006},
        "ubuntu": {"type": "webtop", "image": "lscr.io/linuxserver/webtop:ubuntu-kde", "internal_port": 3000},
        "debian": {"type": "webtop", "image": "lscr.io/linuxserver/webtop:debian-kde", "internal_port": 3000},
        "arch": {"type": "webtop", "image": "lscr.io/linuxserver/webtop:arch-kde", "internal_port": 3000},
        "kali": {"type": "webtop", "image": "lscr.io/linuxserver/webtop:kali-kde", "internal_port": 3000},
        "macos": {"type": "sickcodes", "image": "sickcodes/docker-osx:auto", "internal_port": 6080},
        "android": {"type": "android", "image": "budtmo/docker-android:emulator_11.0", "internal_port": 6080}
    }

    if req.os_internal_name not in os_map:
        return {"status": "error", "message": "Unknown OS"}

    cfg = os_map[req.os_internal_name]
    vps_port = str(get_free_port())
    name = req.container_name.replace(" ", "_").lower()
    
    env_vars = {}
    ports_map = {}
    
    if cfg["type"] == "dockurr":
        env_vars = {"VERSION": cfg['env_ver'], "CPU_CORES": str(req.cpu_cores), "RAM_SIZE": f"{req.ram_gb}G"}
        ports_map = {"8006/tcp": vps_port, "3389/tcp": str(get_free_port()), "3389/udp": str(get_free_port())}
    elif cfg["type"] == "webtop":
        env_vars = {"PUID": "1000", "PGID": "1000", "TZ": "Asia/Taipei"}
        ports_map = {"3000/tcp": vps_port}
    elif cfg["type"] == "android":
        env_vars = {"EMULATOR_DEVICE": "Samsung Galaxy S10", "WEB_VNC": "true"}
        ports_map = {"6080/tcp": vps_port}
    elif cfg["type"] == "sickcodes":
        env_vars = {"RAM": str(req.ram_gb), "CORES": str(req.cpu_cores), "GENERATE_UNIQUE": "true"}
        ports_map = {"50922/tcp": str(get_free_port()), "10022/tcp": str(get_free_port())}
        
    try:
        client.containers.run(
            cfg["image"],
            detach=True,
            name=name,
            cap_add=["NET_ADMIN"],
            devices=["/dev/kvm:/dev/kvm"],
            privileged=True,
            environment=env_vars,
            ports=ports_map,
            shm_size=f"{req.ram_gb}G" if cfg["type"] == "webtop" else None
        )
        log_event(user["username"], f"Deployed robust OS Instance: {req.container_name} ({req.os_internal_name.upper()}) on port {vps_port} via SDK")
        return {"status": "ok", "message": "Deployment initiated via SDK! It may take some time to download and boot."}
    except Exception as e:
        log_event(user["username"], f"Deployment Error: {str(e)[:50]}")
        raise HTTPException(status_code=500, detail=str(e))
