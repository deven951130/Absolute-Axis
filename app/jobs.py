"""背景排程：每個工作各跑各的執行緒，前一次還沒跑完就不重複啟動；一個工作出錯不影響其他工作。

AXIS_SCHEDULER=0 可整個關掉（測試用）。
"""
import os
import threading
import time
import traceback

_jobs = {}
_started = False


def every(seconds: int, name: str, fn, delay: int = 20):
    """登記一個每 seconds 秒跑一次的工作；第一次在啟動 delay 秒後，避免拖慢開機。"""
    _jobs[name] = {"fn": fn, "seconds": seconds, "next": time.time() + delay, "running": False}


def _run(job, name):
    try:
        job["fn"]()
    except Exception:
        print(f"[JOB] {name} failed:\n{traceback.format_exc()}")
    finally:
        job["running"] = False


def _loop():
    while True:
        now = time.time()
        for name, job in list(_jobs.items()):
            if now >= job["next"] and not job["running"]:
                job["running"], job["next"] = True, now + job["seconds"]
                threading.Thread(target=_run, args=(job, name), daemon=True, name=f"job-{name}").start()
        time.sleep(2)


def start():
    global _started
    if _started or os.getenv("AXIS_SCHEDULER", "1") == "0":
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="axis-jobs").start()
