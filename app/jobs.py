"""Việc chạy nền: tự lấy số liệu cho các tài khoản có cấu hình API."""
import threading
from datetime import datetime, timezone

from apscheduler.schedulers.background import BackgroundScheduler

from .config import STATS_INTERVAL_MINUTES
from .db import log, save_stat
from .platforms import all_adapters

_stats_lock = threading.Lock()


def today_vn():
    from datetime import timedelta
    return (datetime.now(timezone.utc) + timedelta(hours=7)).date().isoformat()


def collect_stats():
    if not _stats_lock.acquire(blocking=False):
        return {"skipped": "đang chạy"}
    try:
        day, n, errors = today_vn(), 0, []
        for key, a in all_adapters().items():
            if not a.uses_api:
                continue
            try:
                for metric, value in (a.fetch_stats() or {}).items():
                    save_stat(key, day, metric, value or 0, "demo" if a.platform == "demo" else "api")
                    n += 1
            except Exception as e:
                errors.append(key)
                log("ERROR", f"Lấy số liệu {key} lỗi: {e}")
        return {"metrics": n, "errors": errors}
    finally:
        _stats_lock.release()


JOBS = {"stats": collect_stats}

scheduler = BackgroundScheduler(timezone="UTC", job_defaults={"coalesce": True, "max_instances": 1,
                                                              "misfire_grace_time": 600})


def start():
    scheduler.add_job(collect_stats, "interval", minutes=STATS_INTERVAL_MINUTES, id="stats",
                      next_run_time=datetime.now(timezone.utc))
    scheduler.start()
    log("INFO", f"Scheduler chạy: lấy số liệu API mỗi {STATS_INTERVAL_MINUTES} phút")


def stop():
    if scheduler.running:
        scheduler.shutdown(wait=False)
