"""SocialHub: web dashboard + API. Chạy: python -m app.main"""
import base64
import secrets
import shutil
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import uvicorn
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from . import jobs
from .config import (ANTHROPIC_API_KEY, AUTO_REPLY_ENABLED, BASE_DIR, DASHBOARD_PASSWORD, DASHBOARD_USER, HOST,
                     MEDIA_DIR, PORT, load_brands)
from .db import execute, log, now_iso, one, query
from .platforms import all_adapters


@asynccontextmanager
async def lifespan(app):
    # bài đang đăng dở khi máy tắt đột ngột -> đánh dấu lỗi để người kiểm tra, tránh đăng trùng
    execute("UPDATE post_targets SET status='failed', error='Bị gián đoạn (máy/tool khởi động lại). "
            "Kiểm tra trên nền tảng rồi bấm Đăng lại nếu cần.' WHERE status='publishing'")
    jobs.start()
    yield
    jobs.stop()


app = FastAPI(title="SocialHub", lifespan=lifespan)


@app.middleware("http")
async def basic_auth(request: Request, call_next):
    if DASHBOARD_PASSWORD:
        h = request.headers.get("authorization", "")
        ok = False
        if h.lower().startswith("basic "):
            try:
                user, _, pw = base64.b64decode(h[6:]).decode().partition(":")
                ok = secrets.compare_digest(user, DASHBOARD_USER or "admin") and \
                    secrets.compare_digest(pw, DASHBOARD_PASSWORD)
            except Exception:
                ok = False
        if not ok:
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="SocialHub"'})
    return await call_next(request)


@app.get("/")
def index():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/static/{name}")
def static_file(name: str):
    p = (BASE_DIR / "static" / name).resolve()
    if p.parent != (BASE_DIR / "static").resolve() or not p.exists():
        raise HTTPException(404)
    return FileResponse(p)


# ---------------- Tài khoản ----------------

@app.get("/api/brands")
def brands():
    adapters = all_adapters()
    out = []
    for b in load_brands():
        out.append({"id": b["id"], "name": b["name"], "language": b["language"],
                    "has_knowledge": bool(b["knowledge"]),
                    "accounts": [a.info() for k, a in adapters.items() if a.brand["id"] == b["id"]]})
    return {"brands": out, "auto_reply": AUTO_REPLY_ENABLED, "claude_ready": bool(ANTHROPIC_API_KEY)}


# ---------------- Bài đăng ----------------

class PostIn(BaseModel):
    caption: str
    title: Optional[str] = None
    account_keys: list[str]
    media_url: Optional[str] = None
    media_path: Optional[str] = None
    scheduled_at: Optional[str] = None   # ISO; bỏ trống + draft=False => đăng ngay
    draft: bool = False


def _post_with_targets(post_id):
    p = one("SELECT * FROM posts WHERE id=?", (post_id,))
    if p:
        p["targets"] = query("SELECT * FROM post_targets WHERE post_id=? ORDER BY id", (post_id,))
    return p


def _norm_time(s):
    if not s:
        return None
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone(timedelta(hours=7)))  # mặc định giờ Việt Nam
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


@app.get("/api/posts")
def list_posts(status: Optional[str] = None, days_back: int = 30, days_ahead: int = 60):
    since = (datetime.now(timezone.utc) - timedelta(days=days_back)).isoformat()
    until = (datetime.now(timezone.utc) + timedelta(days=days_ahead)).isoformat()
    sql = ("SELECT * FROM posts WHERE (scheduled_at IS NULL OR (scheduled_at >= ? AND scheduled_at <= ?))")
    params = [since, until]
    if status:
        sql += " AND status=?"
        params.append(status)
    sql += " ORDER BY COALESCE(scheduled_at, created_at) DESC LIMIT 500"
    posts = query(sql, params)
    for p in posts:
        p["targets"] = query("SELECT * FROM post_targets WHERE post_id=? ORDER BY id", (p["id"],))
    return posts


@app.post("/api/posts")
def create_post(body: PostIn):
    if not body.account_keys:
        raise HTTPException(400, "Chọn ít nhất 1 tài khoản")
    valid = all_adapters()
    for k in body.account_keys:
        if k not in valid:
            raise HTTPException(400, f"Tài khoản không tồn tại: {k}")
    if body.media_path and not Path(body.media_path).exists():
        raise HTTPException(400, f"Không thấy file: {body.media_path}")
    when = _norm_time(body.scheduled_at) if body.scheduled_at else (None if body.draft else now_iso())
    status = "draft" if body.draft else "scheduled"
    pid = execute("INSERT INTO posts(caption, title, media_url, media_path, scheduled_at, status, created_at) "
                  "VALUES (?,?,?,?,?,?,?)",
                  (body.caption, body.title, body.media_url, body.media_path, when, status, now_iso()))
    for k in body.account_keys:
        execute("INSERT INTO post_targets(post_id, account_key, status) VALUES (?,?,?)", (pid, k, status))
    log("INFO", f"Tạo bài #{pid} ({status}) cho {', '.join(body.account_keys)} lúc {when}")
    return _post_with_targets(pid)


class PostPatch(BaseModel):
    caption: Optional[str] = None
    title: Optional[str] = None
    scheduled_at: Optional[str] = None
    action: Optional[str] = None  # schedule | cancel | retry


@app.patch("/api/posts/{post_id}")
def update_post(post_id: int, body: PostPatch):
    p = one("SELECT * FROM posts WHERE id=?", (post_id,))
    if not p:
        raise HTTPException(404)
    if body.caption is not None:
        execute("UPDATE posts SET caption=? WHERE id=?", (body.caption, post_id))
    if body.title is not None:
        execute("UPDATE posts SET title=? WHERE id=?", (body.title, post_id))
    if body.scheduled_at is not None:
        execute("UPDATE posts SET scheduled_at=? WHERE id=?", (_norm_time(body.scheduled_at), post_id))
    if body.action == "cancel":
        execute("UPDATE post_targets SET status='cancelled' WHERE post_id=? AND status IN ('scheduled','draft')",
                (post_id,))
    elif body.action == "schedule":
        if not one("SELECT scheduled_at FROM posts WHERE id=?", (post_id,))["scheduled_at"]:
            execute("UPDATE posts SET scheduled_at=? WHERE id=?", (now_iso(), post_id))
        execute("UPDATE post_targets SET status='scheduled' WHERE post_id=? AND status IN ('draft','cancelled')",
                (post_id,))
    elif body.action == "retry":
        execute("UPDATE posts SET scheduled_at=? WHERE id=?", (now_iso(), post_id))
        execute("UPDATE post_targets SET status='scheduled', error=NULL WHERE post_id=? AND status='failed'",
                (post_id,))
    jobs.refresh_post_status(post_id)
    return _post_with_targets(post_id)


@app.delete("/api/posts/{post_id}")
def delete_post(post_id: int):
    execute("DELETE FROM post_targets WHERE post_id=?", (post_id,))
    execute("DELETE FROM posts WHERE id=?", (post_id,))
    return {"ok": True}


@app.post("/api/media")
def upload_media(file: UploadFile = File(...)):
    ext = Path(file.filename or "").suffix.lower()[:8]
    dest = MEDIA_DIR / f"{datetime.now():%Y%m%d}_{uuid.uuid4().hex[:8]}{ext}"
    with open(dest, "wb") as f:
        shutil.copyfileobj(file.file, f)
    return {"media_path": str(dest), "name": file.filename}


# ---------------- Hộp thư ----------------

@app.get("/api/inbox")
def inbox(status: Optional[str] = None, account_key: Optional[str] = None, limit: int = 200):
    sql = "SELECT * FROM interactions WHERE status != 'seen_initial'"
    params = []
    if status:
        sql += " AND status=?"
        params.append(status)
    if account_key:
        sql += " AND account_key=?"
        params.append(account_key)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    return query(sql, params)


class ReplyIn(BaseModel):
    text: str


@app.post("/api/inbox/{item_id}/reply")
def reply_item(item_id: int, body: ReplyIn):
    row = one("SELECT * FROM interactions WHERE id=?", (item_id,))
    if not row:
        raise HTTPException(404)
    try:
        jobs.send_reply(row, body.text)
    except Exception as e:
        raise HTTPException(502, f"Gửi lỗi: {e}")
    execute("UPDATE interactions SET status='replied', final_reply=?, replied_at=? WHERE id=?",
            (body.text, now_iso(), item_id))
    return one("SELECT * FROM interactions WHERE id=?", (item_id,))


@app.post("/api/inbox/{item_id}/ignore")
def ignore_item(item_id: int):
    execute("UPDATE interactions SET status='ignored' WHERE id=?", (item_id,))
    return {"ok": True}


# ---------------- Tổng quan & báo cáo ----------------

@app.get("/api/overview")
def overview():
    now = datetime.now(timezone.utc)
    week_start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    week_end = week_start + timedelta(days=7)
    posts_week = query("SELECT t.status, COUNT(*) n FROM post_targets t JOIN posts p ON p.id=t.post_id "
                       "WHERE p.scheduled_at >= ? AND p.scheduled_at < ? GROUP BY t.status",
                       (week_start.isoformat(), week_end.isoformat()))
    inbox_7d = query("SELECT status, COUNT(*) n FROM interactions WHERE fetched_at >= ? AND status!='seen_initial' "
                     "GROUP BY status", ((now - timedelta(days=7)).isoformat(),))
    upcoming = query("SELECT * FROM posts WHERE status='scheduled' AND scheduled_at >= ? "
                     "ORDER BY scheduled_at LIMIT 8", (now.isoformat(),))
    for p in upcoming:
        p["targets"] = query("SELECT account_key, status FROM post_targets WHERE post_id=?", (p["id"],))
    by_account = query(
        "SELECT t.account_key, "
        "SUM(t.status='published') published, SUM(t.status='scheduled') scheduled, SUM(t.status='failed') failed "
        "FROM post_targets t JOIN posts p ON p.id=t.post_id WHERE p.scheduled_at >= ? AND p.scheduled_at < ? "
        "GROUP BY t.account_key", (week_start.isoformat(), week_end.isoformat()))
    followers = query("SELECT s.account_key, s.value, s.day FROM stats s JOIN "
                      "(SELECT account_key, MAX(day) d FROM stats WHERE metric='followers' GROUP BY account_key) m "
                      "ON s.account_key=m.account_key AND s.day=m.d WHERE s.metric='followers'")
    escalated_open = one("SELECT COUNT(*) n FROM interactions WHERE status='escalated'")["n"]
    return {"posts_week": {r["status"]: r["n"] for r in posts_week},
            "inbox_7d": {r["status"]: r["n"] for r in inbox_7d},
            "escalated_open": escalated_open, "upcoming": upcoming, "by_account": by_account,
            "followers": followers, "week_start": week_start.isoformat()}


@app.get("/api/stats")
def stats(days: int = 30, metric: Optional[str] = None, account_key: Optional[str] = None):
    since = (datetime.now(timezone.utc).date() - timedelta(days=days)).isoformat()
    sql = "SELECT * FROM stats WHERE day >= ?"
    params = [since]
    if metric:
        sql += " AND metric=?"
        params.append(metric)
    if account_key:
        sql += " AND account_key=?"
        params.append(account_key)
    return query(sql + " ORDER BY day", params)


@app.get("/api/report")
def report(days: int = 7):
    """Bảng so sánh: giá trị đầu kỳ, cuối kỳ, chênh lệch cho từng tài khoản & metric."""
    since = (datetime.now(timezone.utc).date() - timedelta(days=days)).isoformat()
    rows = query("SELECT * FROM stats WHERE day >= ? ORDER BY day", (since,))
    agg = {}
    for r in rows:
        k = (r["account_key"], r["metric"])
        a = agg.setdefault(k, {"account_key": r["account_key"], "metric": r["metric"],
                               "first": r["value"], "last": r["value"], "sum": 0, "days": 0})
        a["last"] = r["value"]
        a["sum"] += r["value"] or 0
        a["days"] += 1
    out = []
    for a in agg.values():
        a["change"] = (a["last"] or 0) - (a["first"] or 0)
        out.append(a)
    posts = query("SELECT account_key, COUNT(*) n FROM post_targets WHERE status='published' AND published_at >= ? "
                  "GROUP BY account_key", (since,))
    inter = query("SELECT account_key, status, COUNT(*) n FROM interactions WHERE fetched_at >= ? "
                  "AND status!='seen_initial' GROUP BY account_key, status", (since,))
    return {"days": days, "metrics": sorted(out, key=lambda x: (x["account_key"], x["metric"])),
            "published": posts, "interactions": inter}


@app.get("/api/logs")
def logs(limit: int = 200):
    return query("SELECT * FROM logs ORDER BY id DESC LIMIT ?", (limit,))


@app.post("/api/jobs/{name}/run")
def run_job(name: str):
    if name not in jobs.JOBS:
        raise HTTPException(404)
    return jobs.JOBS[name]()


def run():
    print(f"SocialHub đang chạy: http://{'localhost' if HOST in ('127.0.0.1', '0.0.0.0') else HOST}:{PORT}")
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")


if __name__ == "__main__":
    run()
