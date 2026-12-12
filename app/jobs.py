"""Các việc chạy nền: đăng bài đến giờ, quét hộp thư + trả lời tự động, thu số liệu."""
import threading
from datetime import datetime, timezone

from apscheduler.schedulers.background import BackgroundScheduler

from . import claude_agent
from .config import (AUTO_REPLY_ENABLED, POLL_INTERVAL_MINUTES, SKIP_EXISTING_ON_FIRST_POLL,
                     STATS_INTERVAL_MINUTES, get_brand)
from .db import execute, kv_get, kv_set, log, now_iso, one, query
from .platforms import all_adapters

_job_locks = {name: threading.Lock() for name in ("publish", "inbox", "stats")}


def _guard(name):
    def deco(fn):
        def wrapper(*a, **kw):
            lock = _job_locks[name]
            if not lock.acquire(blocking=False):
                return {"skipped": "đang chạy"}
            try:
                return fn(*a, **kw)
            except Exception as e:
                log("ERROR", f"Job {name} lỗi: {e}")
                return {"error": str(e)}
            finally:
                lock.release()
        wrapper.__name__ = fn.__name__
        return wrapper
    return deco


# ---------------- Đăng bài ----------------

def refresh_post_status(post_id):
    rows = query("SELECT status FROM post_targets WHERE post_id=?", (post_id,))
    st = {r["status"] for r in rows}
    if not st:
        return
    if st <= {"published"}:
        new = "published"
    elif st <= {"cancelled"}:
        new = "cancelled"
    elif st <= {"draft"}:
        new = "draft"
    elif "scheduled" in st or "publishing" in st:
        new = "scheduled"
    elif "published" in st:
        new = "partial"
    else:
        new = "failed"
    execute("UPDATE posts SET status=? WHERE id=?", (new, post_id))


def publish_target(target_id, adapters=None):
    t = one("SELECT t.*, p.caption, p.title, p.media_url, p.media_path FROM post_targets t "
            "JOIN posts p ON p.id=t.post_id WHERE t.id=?", (target_id,))
    if not t:
        return
    adapters = adapters or all_adapters()
    a = adapters.get(t["account_key"])
    execute("UPDATE post_targets SET status='publishing', error=NULL WHERE id=?", (target_id,))
    try:
        if not a:
            raise RuntimeError(f"Không tìm thấy tài khoản {t['account_key']} trong accounts.yaml")
        ext = a.publish(t)
        execute("UPDATE post_targets SET status='published', external_id=?, published_at=? WHERE id=?",
                (str(ext), now_iso(), target_id))
        log("INFO", f"Đã đăng bài #{t['post_id']} lên {t['account_key']} (id {ext})")
    except Exception as e:
        execute("UPDATE post_targets SET status='failed', error=? WHERE id=?", (str(e)[:1000], target_id))
        log("ERROR", f"Đăng bài #{t['post_id']} lên {t['account_key']} lỗi: {e}")
    refresh_post_status(t["post_id"])


@_guard("publish")
def publish_due():
    now = datetime.now(timezone.utc).isoformat()
    due = query("SELECT t.id FROM post_targets t JOIN posts p ON p.id=t.post_id "
                "WHERE t.status='scheduled' AND p.scheduled_at IS NOT NULL AND p.scheduled_at <= ?", (now,))
    if not due:
        return {"published": 0}
    adapters = all_adapters()
    for r in due:
        publish_target(r["id"], adapters)
    return {"processed": len(due)}


# ---------------- Hộp thư ----------------

def send_reply(row, text, adapter=None):
    a = adapter or all_adapters().get(row["account_key"])
    if not a:
        raise RuntimeError(f"Không tìm thấy tài khoản {row['account_key']}")
    if row["kind"] == "comment":
        a.reply_comment(row, text)
    else:
        a.send_message(row, text)


def _handle_new(row, adapter, brand):
    if not AUTO_REPLY_ENABLED:
        execute("UPDATE interactions SET status='escalated', ai_reason='Tự động trả lời đang tắt' WHERE id=?",
                (row["id"],))
        return
    d = claude_agent.decide(brand, row)
    action, reply, reason = d.get("action"), d.get("reply", ""), d.get("reason", "")
    if action == "reply":
        try:
            send_reply(row, reply, adapter)
            execute("UPDATE interactions SET status='auto_replied', ai_reply=?, ai_reason=?, final_reply=?, "
                    "replied_at=? WHERE id=?", (reply, reason, reply, now_iso(), row["id"]))
        except Exception as e:
            execute("UPDATE interactions SET status='escalated', ai_reply=?, ai_reason=? WHERE id=?",
                    (reply, f"Gửi trả lời lỗi: {e}", row["id"]))
            log("ERROR", f"Gửi trả lời {row['account_key']} lỗi: {e}")
    elif action == "ignore":
        execute("UPDATE interactions SET status='ignored', ai_reason=? WHERE id=?", (reason, row["id"]))
    else:
        execute("UPDATE interactions SET status='escalated', ai_reply=?, ai_reason=? WHERE id=?",
                (reply, reason, row["id"]))


@_guard("inbox")
def poll_inbox():
    total_new = 0
    for key, a in all_adapters().items():
        brand = get_brand(a.brand["id"])
        first_key = f"first_poll_done:{key}"
        first = SKIP_EXISTING_ON_FIRST_POLL and not kv_get(first_key)
        for kind, enabled, fetch in (("comment", a.can_comments, a.fetch_comments),
                                     ("message", a.can_messages, a.fetch_messages)):
            if not enabled:
                continue
            try:
                items = fetch()
            except Exception as e:
                log("ERROR", f"Quét {kind} {key} lỗi: {e}")
                continue
            for it in items:
                exists = one("SELECT id FROM interactions WHERE account_key=? AND external_id=?",
                             (key, it["external_id"]))
                if exists:
                    continue
                status = "seen_initial" if first else "new"
                rid = execute(
                    "INSERT INTO interactions(account_key, kind, external_id, thread_id, author, author_id, text, "
                    "created_at, status, fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (key, kind, it["external_id"], it.get("thread_id"), it.get("author"), it.get("author_id"),
                     it.get("text"), it.get("created_at"), status, now_iso()))
                if not first:
                    total_new += 1
                    row = one("SELECT * FROM interactions WHERE id=?", (rid,))
                    _handle_new(row, a, brand)
        if first:
            kv_set(first_key, True)
            log("INFO", f"Lần quét đầu {key}: đã ghi nhận comment/tin nhắn cũ, không trả lời")
    if total_new:
        log("INFO", f"Hộp thư: {total_new} mục mới")
    return {"new": total_new}


# ---------------- Số liệu ----------------

@_guard("stats")
def collect_stats():
    day = datetime.now(timezone.utc).date().isoformat()
    n = 0
    for key, a in all_adapters().items():
        try:
            for metric, value in (a.fetch_stats() or {}).items():
                execute("INSERT INTO stats(account_key, day, metric, value) VALUES(?,?,?,?) "
                        "ON CONFLICT(account_key, day, metric) DO UPDATE SET value=excluded.value",
                        (key, day, metric, float(value or 0)))
                n += 1
        except Exception as e:
            log("ERROR", f"Lấy số liệu {key} lỗi: {e}")
    return {"metrics": n}


JOBS = {"publish": publish_due, "inbox": poll_inbox, "stats": collect_stats}

scheduler = BackgroundScheduler(timezone="UTC", job_defaults={"coalesce": True, "max_instances": 1,
                                                              "misfire_grace_time": 600})


def start():
    scheduler.add_job(publish_due, "interval", minutes=1, id="publish", next_run_time=datetime.now(timezone.utc))
    scheduler.add_job(poll_inbox, "interval", minutes=POLL_INTERVAL_MINUTES, id="inbox",
                      next_run_time=datetime.now(timezone.utc))
    scheduler.add_job(collect_stats, "interval", minutes=STATS_INTERVAL_MINUTES, id="stats",
                      next_run_time=datetime.now(timezone.utc))
    scheduler.start()
    log("INFO", f"Scheduler chạy: đăng bài mỗi 1 phút, hộp thư mỗi {POLL_INTERVAL_MINUTES} phút, "
                f"số liệu mỗi {STATS_INTERVAL_MINUTES} phút")


def stop():
    if scheduler.running:
        scheduler.shutdown(wait=False)
