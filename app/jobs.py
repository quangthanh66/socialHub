"""Việc chạy nền: tự lấy số liệu cho các tài khoản có cấu hình API."""
import threading
import os
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler

from .config import STATS_INTERVAL_MINUTES
from .db import log, save_stat
from .platforms import all_adapters

_stats_lock = threading.Lock()
POSTS_INTERVAL_MINUTES = int(os.getenv("POSTS_INTERVAL_MINUTES", "180"))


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


_posts_lock = threading.Lock()


def collect_posts():
    """Số liệu từng bài (60 ngày gần đây) cho các kênh có API."""
    from . import posts
    if not _posts_lock.acquire(blocking=False):
        return {"skipped": "đang chạy"}
    try:
        return posts.collect(all_adapters())
    finally:
        _posts_lock.release()


JOBS = {"stats": collect_stats, "posts": collect_posts}

scheduler = BackgroundScheduler(timezone="UTC", job_defaults={"coalesce": True, "max_instances": 1,
                                                              "misfire_grace_time": 600})


def start():
    scheduler.add_job(collect_stats, "interval", minutes=STATS_INTERVAL_MINUTES, id="stats",
                      next_run_time=datetime.now(timezone.utc))
    scheduler.add_job(collect_posts, "interval", minutes=POSTS_INTERVAL_MINUTES, id="posts",
                      next_run_time=datetime.now(timezone.utc) + timedelta(seconds=20))
    scheduler.start()
    log("INFO", f"Scheduler chạy: lấy số liệu API mỗi {STATS_INTERVAL_MINUTES} phút")


def stop():
    if scheduler.running:
        scheduler.shutdown(wait=False)
