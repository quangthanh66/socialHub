"""SocialHub: quản lý công việc marketing đa dự án + Claude. Chạy: python -m app.main

Tool KHÔNG đăng bài, KHÔNG trả lời comment/tin nhắn. Claude làm việc qua MCP (mcp_server.py) và claude_runner.
"""
import csv
import json
import math
import os
import re
import socket
import sqlite3
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from html import escape
from typing import Optional

import httpx
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel

from . import accounts, ai, auth, backup, billing, claude_runner, gdrive, jobs, learning, mailer, media, oauth, ops, payos, updater, vault, workflow
from . import posts as posts_mod
from . import projfiles
from . import browser_collect
from .auth import actor, check_brand, is_claude, require_admin, require_manager, require_owner, user
from .config import (BASE_DIR, DATA_DIR, DB_PATH, EDITABLE_PLATFORMS, HOST, INTERNAL_MODE, PORT, STALE_STATS_DAYS, _yaml_brands, get_brand,
                     load_brands, read_accounts_raw, slug, write_accounts_raw, write_text_safe)
from .db import execute, execute_count, kv_get, kv_set, log, now_iso, one, query, save_stat
from .platforms import all_adapters

VERSION = "3.8.0"
_STARTED_AT = time.time()
VN = timezone(timedelta(hours=7))
ND = "deleted_at IS NULL"          # chưa bị xóa (xóa mềm -> thùng rác)
TRASH_DAYS = 30


# =====================================================================
# Dữ liệu giả để chạy thử
# =====================================================================

DEMO_PLAN = {
    "caphe_moc": {
        "people": [("An", "chụp ảnh, quay dựng"), ("Bình", "viết caption, kịch bản"), ("Chi", "thiết kế")],
        "campaigns": [("Ra mắt menu mùa đông", "+1.000 follower, 25 bài", -10, 20, "active",
                       [{"metric": "followers_gain", "target": 1000}, {"metric": "posts", "target": 25}]),
                      ("Noel ấm áp", "Tăng khách tại quán dịp lễ", -2, 14, "active",
                       [{"metric": "post_views", "target": 50000}]),
                      ("Khai trương chi nhánh 2", "Đã xong", -60, -30, "done", [])],
        "tasks": ["Chụp ảnh menu đồ uống mới", "Viết caption series 'Một ngày ở Mộc'", "Quay video pha chế latte",
                  "Thiết kế poster Noel", "Lên lịch đăng tuần sau", "Tổng hợp góp ý khách để cải thiện menu",
                  "Tổng hợp số liệu tháng", "Book KOL review quán"],
        "contents": ["Menu mùa đông chính thức", "Behind the scene: rang cà phê", "Video pha latte art",
                     "Minigame đoán tên món", "Góc check-in mới", "Ưu đãi Noel", "Playlist cuối tuần"],
        "facts": [("Giờ mở cửa", "7:00–22:00 mỗi ngày, cả 2 chi nhánh", None, None),
                  ("Ưu đãi Noel", "Giảm 20% đồ uống nóng sau 18h, áp dụng chi nhánh 1", 0, 12)],
    },
    "lam_fashion": {
        "people": [("Dung", "quản lý nội dung"), ("Hải", "chụp ảnh, quay dựng"), ("Khoa", "livestream"),
                   ("Linh", "viết caption, thiết kế")],
        "campaigns": [("BST Thu Đông 2026", "Doanh thu online +30%", -15, 25, "active",
                       [{"metric": "posts", "target": 30}, {"metric": "post_engagement", "target": 20000}]),
                      ("Black Friday", "Đã xong", -40, -15, "done", []),
                      ("Tết 2027", "Chuẩn bị nội dung Tết", 5, 45, "paused", [])],
        "tasks": ["Lookbook BST Thu Đông", "Livestream thử đồ thứ 6", "Kịch bản 5 video TikTok outfit",
                  "Chọn ảnh cho Instagram carousel", "Brief cho mẫu ảnh", "Đặt quảng cáo FB (tay)",
                  "Báo cáo hiệu quả BST tuần 1", "Vlog hậu trường chụp ảnh", "Duyệt caption chương trình sale"],
        "contents": ["Teaser BST Thu Đông", "Outfit đi làm 5 ngày", "Livestream thử đồ", "Carousel phối áo khoác",
                     "Video unbox đơn hàng", "Mix & match váy len", "Hậu trường chụp lookbook", "Q&A size áo"],
        "facts": [("Chính sách đổi trả", "Đổi size trong 7 ngày, giữ nguyên tem mác", None, None)],
    },
    "saomai_english": {
        "people": [("Minh", "giáo viên, quay video"), ("Ngọc", "viết bài, thiết kế")],
        "campaigns": [("Tuyển sinh khóa IELTS tháng 1", "200 lượt đăng ký học thử", -5, 30, "active",
                       [{"metric": "followers_gain", "target": 800}])],
        "tasks": ["Video mẹo IELTS Speaking", "Đăng lịch khai giảng", "Phỏng vấn học viên đạt 7.5",
                  "Viết bài 10 từ vựng chủ đề Tết", "Thiết kế banner học thử miễn phí", "Kiểm tra số liệu TikTok"],
        "contents": ["5 lỗi phát âm hay gặp", "Học viên chia sẻ kinh nghiệm", "Lịch khai giảng tháng 1",
                     "Mini test 3 phút", "Từ vựng chủ đề Giáng sinh", "Live chữa đề Writing"],
        "facts": [("Lịch khai giảng", "IELTS 6.5+: 06/01/2027, tối 2-4-6", None, 30)],
    },
}

DEFAULT_TEMPLATES = [
    ("Kế hoạch tuần", "plan", "Lên kế hoạch nội dung tuần tới cho tất cả kênh, mỗi kênh [số] bài. Ưu tiên [mục tiêu]. "
                              "Giao việc theo kỹ năng của thành viên."),
    ("Chiến dịch khuyến mãi", "plan", "Lên chiến dịch cho chương trình [tên chương trình] từ [ngày] đến [ngày], "
                                      "kênh [kênh]. Thông tin ưu đãi xem mục 'Thông tin đã chốt'."),
    ("Báo cáo tuần", "report", "Viết báo cáo tuần qua: số liệu từng kênh so với tuần trước, bài hiệu quả nhất/kém nhất, "
                               "việc trễ hạn theo người, tiến độ KPI chiến dịch, 3 đề xuất cho tuần tới."),
    ("Thêm việc lẻ", "free", "Thêm việc: [tên việc], giao [người], hạn [ngày]."),
]


def _seed_defaults():
    if not one("SELECT id FROM templates LIMIT 1"):
        for title, kind, text in DEFAULT_TEMPLATES:
            execute("INSERT INTO templates(brand_id, title, text, kind, created_at) VALUES (NULL,?,?,?,?)",
                    (title, text, kind, now_iso()))


def _seed_demo():
    """Lần đầu chạy với dữ liệu demo: tạo thành viên/chiến dịch/việc/nội dung giả cho từng dự án."""
    if kv_get("demo_seeded_v4") or one("SELECT id FROM tasks LIMIT 1"):
        return
    import random
    rng = random.Random(7)
    t = date.today()
    d = lambda n: (t + timedelta(days=n)).isoformat()
    adapters = all_adapters()
    for brand in load_brands():
        plan = DEMO_PLAN.get(brand["id"])
        # chỉ dự án demo (kênh có `demo: true`) mới nhận dữ liệu giả, dự án thật trùng id thì bỏ qua
        if not plan or not any((a or {}).get("demo") for a in brand["accounts"].values()):
            continue
        bid = brand["id"]
        people = [p for p, _ in plan["people"]]
        for name, skills in plan["people"]:
            execute("INSERT OR IGNORE INTO members(name, skills, brands, role, created_at) VALUES (?,?,?,?,?)",
                    (name, skills, bid, "staff", now_iso()))
        for label, value, f0, f1 in plan["facts"]:
            execute("INSERT INTO facts(brand_id, label, value, valid_from, valid_to, confirmed_by, created_at) "
                    "VALUES (?,?,?,?,?,?,?)", (bid, label, value, d(f0) if f0 is not None else None,
                                               d(f1) if f1 is not None else None, people[0], now_iso()))
        keys = [k for k, a in adapters.items() if a.brand["id"] == bid]
        camp_ids = []
        for name, goal, s0, s1, st, kpis in plan["campaigns"]:
            camp_ids.append(execute(
                "INSERT INTO campaigns(name, brand_id, goal, start_date, end_date, status, kpis, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)", (name, bid, goal, d(s0), d(s1), st, json.dumps(kpis), now_iso())))
        active = [c for c, x in zip(camp_ids, plan["campaigns"]) if x[4] == "active"] or camp_ids
        content_ids = []
        for i, title in enumerate(plan["contents"]):
            n = rng.randint(-6, 10)
            st = "posted" if n < 0 else rng.choice(["idea", "drafting", "review", "ready"])
            when = None if i == len(plan["contents"]) - 1 else f"{d(n)}T{rng.choice(['08', '12', '19', '20'])}:00"
            st = "idea" if not when else st
            xid = execute(
                "INSERT INTO contents(title, brief, caption, brand_id, account_key, campaign_id, assignee, planned_at, "
                "status, post_url, approved_by, approved_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (title, "Ý tưởng mẫu (dữ liệu giả)", "Caption mẫu (dữ liệu giả)" if st in ("review", "ready", "posted") else None,
                 bid, rng.choice(keys), rng.choice(active), rng.choice(people), when, st,
                 f"https://example.com/post/{bid}/{i}" if st == "posted" else None,
                 people[0] if st in ("ready", "posted") else None, now_iso() if st in ("ready", "posted") else None,
                 now_iso(), now_iso()))
            content_ids.append(xid)
            if st == "posted" and i % 2 == 0:    # một nửa bài đã đăng có số liệu
                v = rng.randint(800, 20000)
                execute("UPDATE contents SET views=?, likes=?, comments=?, shares=?, saves=?, stats_at=?, "
                        "stats_source='demo' WHERE id=?",
                        (v, int(v * rng.uniform(.03, .12)), int(v * rng.uniform(.002, .02)),
                         int(v * rng.uniform(.001, .01)), int(v * rng.uniform(.002, .015)), now_iso(), xid))
        for i, title in enumerate(plan["tasks"]):
            st = ["done", "doing", "todo", "review", "todo", "doing", "done", "todo", "review"][i % 9]
            execute("INSERT INTO tasks(title, campaign_id, brand_id, account_key, assignee, due_date, priority, status, "
                    "content_id, created_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (title, rng.choice(active), bid, rng.choice(keys + [None]), rng.choice(people),
                     d(rng.randint(-3, 8)), rng.choice(["normal", "normal", "high", "low"]), st,
                     content_ids[i] if i < len(content_ids) and i % 3 == 0 else None,
                     "claude" if i % 4 == 3 else "demo", now_iso(), now_iso()))
    jobs.collect_stats()   # tạo số liệu giả 90 ngày cho các kênh demo
    kv_set("demo_seeded_v4", True)


@asynccontextmanager
async def lifespan(app):
    accounts.ensure_schema()
    n = accounts.migrate_yaml(_yaml_brands)
    if n:
        log("INFO", f"Đã chuyển {n} dự án từ config/accounts.yaml vào database (workspace chính)")
    accounts.fix_orphan_projects()
    billing.ensure_schema()
    ai.ensure_schema()
    media.ensure_schema()
    oauth.ensure_schema()
    learning.ensure_schema()
    gdrive.ensure_schema()
    ai.recover_stale()
    media.recover_stale()
    _seed_defaults()
    _seed_demo()
    auth.api_token()
    jobs.start()
    jobs.scheduler.add_job(run_due_schedules, "interval", minutes=1, id="schedules")
    jobs.scheduler.add_job(lambda: backup.run_backup("auto"), "cron", hour=20, minute=0, id="backup")   # 03:00 giờ VN
    jobs.scheduler.add_job(purge_old_trash, "cron", hour=20, minute=30, id="trash")
    jobs.scheduler.add_job(billing.daily_job, "cron", hour=17, minute=5, id="billing_daily")       # 00:05 giờ VN
    jobs.scheduler.add_job(media.cleanup_expired, "cron", hour=20, minute=45, id="media_cleanup")  # 03:45 giờ VN
    jobs.scheduler.add_job(oauth.sync_all, "interval", hours=6, id="oauth_sync")
    jobs.scheduler.add_job(check_pending_payments, "interval", minutes=2, id="payments")
    jobs.JOBS["backup"] = lambda: backup.run_backup("tay")
    claude_runner.start()
    browser_collect.reset_stale()
    jobs.scheduler.add_job(browser_collect.tick, "cron", minute=0, id="browser_collect")
    async with _mcp_srv.mcp.session_manager.run():
        yield
    jobs.stop()


app = FastAPI(title="SocialHub", lifespan=lifespan)

# Claude ở máy nhân viên nối thẳng vào hub qua HTTP: http://<máy chủ>:PORT/mcp (header X-SocialHub-Token).
# Các công cụ MCP gọi lại API của hub ở 127.0.0.1 bằng mã kết nối hiện tại.
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
import mcp_server as _mcp_srv  # noqa: E402
from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402

_mcp_srv.INPROCESS = True
_mcp_srv._inproc_token = auth.api_token
_mcp_srv.http.base_url = f"http://127.0.0.1:{PORT}"
_mcp_http = _mcp_srv.mcp.streamable_http_app(
    streamable_http_path="/mcp", stateless_http=True, json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
app.router.routes.extend(r for r in _mcp_http.routes if getattr(r, "path", "") == "/mcp")

PUBLIC = {"/", "/api/me", "/healthz", "/legal/terms", "/legal/privacy",
          "/api/auth/login", "/api/auth/register", "/api/auth/forgot", "/api/auth/reset",
          "/api/auth/verify", "/api/logout", "/api/gate", "/api/browser-collect/ping", "/api/billing/payos/webhook"}
# người "chỉ xem" vẫn được làm các việc này (tài khoản của chính mình, đổi workspace, nhận lời mời)
VIEWER_WRITE_OK = ("/api/logout", "/api/auth/", "/api/account", "/api/workspaces")


@app.middleware("http")
async def guard(request: Request, call_next):
    """Xác định người gọi + chống CSRF: mọi lệnh ghi phải có header X-SocialHub (form web khác không gửi được)."""
    path = request.url.path
    if path.startswith("/static/") or path == "/":
        return ops.apply_security_headers(request, await call_next(request))
    if path in ("/api/auth/login", "/api/auth/register", "/api/auth/forgot") and request.method == "POST":
        lim = {"/api/auth/login": (30, 300), "/api/auth/register": (15, 900), "/api/auth/forgot": (8, 900)}[path]
        if not ops.check_rate_limit(path, auth.client_key(request), lim[0], lim[1]):
            return ops.apply_security_headers(request, JSONResponse({"detail": "Gửi yêu cầu quá nhanh, vui lòng thử lại sau ít phút."}, status_code=429))
    u = await run_in_threadpool(auth.resolve, request)      # có đọc database: không chặn các yêu cầu khác
    is_oauth_cb = ((path.startswith("/api/oauth/") or path == "/api/gdrive/callback") and path.endswith("/callback") and request.method == "GET")
    if u is None and path not in PUBLIC and not is_oauth_cb and not (path.startswith("/api/invites/") and request.method == "GET"):
        return ops.apply_security_headers(request, JSONResponse({"detail": "Cần đăng nhập" if auth.gate_ok(request) else "Cần mật khẩu"}, status_code=401))
    request.state.user = u
    if path == "/mcp":     # chỉ nhận mã kết nối Claude (header), không nhận cookie trình duyệt => không cần chống CSRF
        if not u or u.get("kind") != "claude":
            return ops.apply_security_headers(request, JSONResponse({"detail": "Cần header X-SocialHub-Token (mã kết nối ở Cài đặt)"}, status_code=401))
        return ops.apply_security_headers(request, await call_next(request))
    if path == "/api/billing/payos/webhook":       # PayOS gọi vào (không có cookie/header của web), tự kiểm tra chữ ký
        return ops.apply_security_headers(request, await call_next(request))
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-socialhub") != "1":
        return ops.apply_security_headers(request, JSONResponse({"detail": "Thiếu header X-SocialHub"}, status_code=403))
    if u and u.get("kind") == "user" and u["role"] == "viewer" and request.method not in ("GET", "HEAD", "OPTIONS") \
            and not path.startswith(VIEWER_WRITE_OK) and not path.startswith("/api/invites/"):
        return ops.apply_security_headers(request, JSONResponse({"detail": "Bạn chỉ có quyền xem trong workspace này"}, status_code=403))
    return ops.apply_security_headers(request, await call_next(request))


def _bad_input(request, exc):
    log("WARN", f"Dữ liệu gửi lên không hợp lệ ở {request.url.path}: {exc!r}"[:300])
    return JSONResponse({"detail": "Dữ liệu không hợp lệ, kiểm tra lại các ô vừa nhập"}, status_code=400)


for _exc in (sqlite3.IntegrityError, OverflowError, UnicodeEncodeError):
    app.add_exception_handler(_exc, _bad_input)


@app.get("/")
def index():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/static/{name}")
def static_file(name: str):
    p = (BASE_DIR / "static" / name).resolve()
    if p.parent != (BASE_DIR / "static").resolve() or not p.is_file():
        raise HTTPException(404)
    return FileResponse(p)


# =====================================================================
# Đăng nhập
# =====================================================================

def _me(request):
    u = getattr(request.state, "user", None)
    out = {"login_required": True, "gate": not auth.gate_ok(request), "gate_enabled": auth.gate_enabled(),
           "internal_mode": INTERNAL_MODE, "version": VERSION, "has_users": accounts.user_count() > 0, "mail": mailer.enabled(), "user": None}
    if not u:
        return out
    if u.get("kind") != "user":
        out["user"] = {"name": u["name"], "role": u["role"], "kind": u["kind"]}
        return out
    ws = accounts.user_workspaces(u["id"])
    cur = next((w for w in ws if w["id"] == u["ws"]), None)
    out["user"] = {"id": u["id"], "name": u["name"], "email": u["email"], "role": u["role"], "kind": "user",
                   "ws_role": u["ws_role"], "is_admin": u["is_admin"], "verified": u["verified"]}
    out["workspace"] = cur
    out["workspaces"] = ws
    out["invites"] = accounts.invites_for_email(u["email"])
    return out


@app.get("/api/me")
def me(request: Request):
    return _me(request)


class GateIn(BaseModel):
    password: str


@app.post("/api/gate")
def gate(request: Request, body: GateIn):
    """Nhập mật khẩu chung. Sai 10 lần trong 15 phút thì khóa máy đó 15 phút."""
    key = auth.client_key(request)
    if auth.gate_blocked(key):
        raise HTTPException(429, "Nhập sai quá nhiều lần, thử lại sau 15 phút")
    if not auth.check_site_password(body.password):
        auth.gate_fail(key)
        time.sleep(1)
        log("WARN", f"Nhập sai mật khẩu chung từ {key}")
        raise HTTPException(401, "Sai mật khẩu")
    r = JSONResponse({"ok": True})
    r.set_cookie(auth.GATE_COOKIE, auth.gate_value(), max_age=auth.GATE_DAYS * 86400, httponly=True, samesite="lax")
    return r


def _secure(request):
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


def _login_response(request, uid, payload=None, wid=None):
    r = JSONResponse(payload or {"ok": True})
    r.set_cookie(auth.SESSION_COOKIE, accounts.create_session(uid, wid), max_age=accounts.SESSION_DAYS * 86400,
                 httponly=True, samesite="lax", secure=_secure(request))
    return r


def _check_pw(pw):
    if len(pw or "") < 8:
        raise HTTPException(400, "Mật khẩu tối thiểu 8 ký tự")
    if len(pw) > 200:
        raise HTTPException(400, "Mật khẩu quá dài")


def _limit(request, what, limit=10, window=900):
    key = f"{what}:{auth.client_key(request)}"
    if auth.gate_blocked(key, limit, window):
        raise HTTPException(429, "Thử quá nhiều lần, đợi 15 phút rồi thử lại")
    return key


def _send_verify(request, uid, email):
    t = accounts.new_email_token(uid, "verify", 72)
    link = f"{mailer.public_url(request)}/?verify={t}"
    mailer.send(email, "Xác minh email SocialHub", f"Chào bạn,\n\nBấm link sau để xác minh email:\n{link}\n\n"
                "Link có hiệu lực 72 giờ. Nếu bạn không đăng ký SocialHub, hãy bỏ qua email này.")
    return link


class RegisterIn(BaseModel):
    email: str
    name: str = ""
    password: str
    invite: Optional[str] = None


@app.post("/api/auth/register")
def register(request: Request, body: RegisterIn):
    key = _limit(request, "register", 10, 3600)
    _check_pw(body.password)
    inv = accounts.invite_info(body.invite) if body.invite else None
    try:
        uid = accounts.create_user(body.email, body.name, auth.hash_password(body.password),
                                   verified=bool(inv and inv["email"] == accounts.norm_email(body.email)))
    except ValueError as e:
        auth.gate_fail(key)
        raise HTTPException(400, str(e))
    u = accounts.get_user(uid)
    wid = None
    if inv:
        try:
            wid = accounts.accept_invite(body.invite, uid, u["email"])
        except (ValueError, PermissionError):
            wid = None
    if not u["email_verified"]:
        _send_verify(request, uid, u["email"])
    log("INFO", f"Tài khoản mới: {u['name']}" + (" (quản trị hệ thống)" if u["is_admin"] else ""))
    return _login_response(request, uid, {"ok": True, "is_admin": bool(u["is_admin"])}, wid)


class LoginIn(BaseModel):
    email: str
    password: str


@app.post("/api/auth/login")
def login(request: Request, body: LoginIn):
    key = _limit(request, "login")
    try:
        email = accounts.norm_email(body.email)
    except ValueError:
        email = ""
    u = accounts.user_by_email(email) if email else None
    if not u or not u["password_hash"] or not auth.check_password(body.password, u["password_hash"]):
        auth.gate_fail(key)
        time.sleep(0.5)
        raise HTTPException(401, "Sai email hoặc mật khẩu")
    if u["status"] != "active":
        raise HTTPException(403, "Tài khoản đang bị khóa. Liên hệ quản trị.")
    log("INFO", f"{u['name']} đăng nhập")
    return _login_response(request, u["id"])


@app.post("/api/logout")
def logout(request: Request):
    auth.drop_session(request.cookies.get(auth.SESSION_COOKIE))
    r = JSONResponse({"ok": True})
    r.delete_cookie(auth.SESSION_COOKIE)
    r.delete_cookie(auth.GATE_COOKIE)
    return r


class EmailIn(BaseModel):
    email: str


@app.post("/api/auth/forgot")
def forgot(request: Request, body: EmailIn):
    """Gửi link đặt lại mật khẩu. Luôn trả cùng 1 câu (không để lộ email nào có tài khoản)."""
    _limit(request, "forgot", 5, 3600)
    auth.gate_fail(f"forgot:{auth.client_key(request)}")
    try:
        u = accounts.user_by_email(accounts.norm_email(body.email))
    except ValueError:
        u = None
    if u and u["status"] == "active":
        t = accounts.new_email_token(u["id"], "reset", 2)
        link = f"{mailer.public_url(request)}/?reset={t}"
        if not mailer.send(u["email"], "Đặt lại mật khẩu SocialHub",
                           f"Bấm link sau để đặt mật khẩu mới (hiệu lực 2 giờ):\n{link}\n\n"
                           "Nếu bạn không yêu cầu, hãy bỏ qua email này."):
            log("WARN", f"Chưa cấu hình gửi email: {u['name']} cần đặt lại mật khẩu, quản trị cấp mật khẩu tạm ở trang Quản trị")
    return {"ok": True, "mail": mailer.enabled()}


class ResetIn(BaseModel):
    token: str
    password: str


@app.post("/api/auth/reset")
def reset_password(request: Request, body: ResetIn):
    _check_pw(body.password)
    uid = accounts.use_email_token(body.token, "reset")
    if not uid:
        raise HTTPException(400, "Link đặt lại mật khẩu đã hết hạn hoặc đã dùng")
    execute("UPDATE users SET password_hash=?, email_verified=1 WHERE id=?", (auth.hash_password(body.password), uid))
    accounts.drop_user_sessions(uid)
    accounts.drop_email_tokens(uid, "reset")
    return _login_response(request, uid)


class TokenIn(BaseModel):
    token: str


@app.post("/api/auth/verify")
def verify_email(body: TokenIn):
    uid = accounts.use_email_token(body.token, "verify")
    if not uid:
        raise HTTPException(400, "Link xác minh đã hết hạn hoặc đã dùng")
    execute("UPDATE users SET email_verified=1 WHERE id=?", (uid,))
    return {"ok": True}


@app.post("/api/auth/resend-verify")
def resend_verify(request: Request):
    u = user(request)
    if u.get("kind") != "user":
        raise HTTPException(403)
    _limit(request, "verify", 5, 3600)
    auth.gate_fail(f"verify:{auth.client_key(request)}")
    _send_verify(request, u["id"], u["email"])
    return {"ok": True, "mail": mailer.enabled()}


class AccountIn(BaseModel):
    name: Optional[str] = None
    old_password: Optional[str] = None
    password: Optional[str] = None


@app.patch("/api/account")
def update_account(request: Request, body: AccountIn):
    u = user(request)
    if u.get("kind") != "user":
        raise HTTPException(403)
    if body.name is not None:
        n = body.name.strip()[:60]
        if not n:
            raise HTTPException(400, "Nhập tên")
        try:
            accounts.rename_user(u["id"], n)
        except ValueError as e:
            raise HTTPException(400, str(e))
    if body.password is not None:
        _check_pw(body.password)
        row = one("SELECT password_hash FROM users WHERE id=?", (u["id"],))
        if not auth.check_password(body.old_password or "", row["password_hash"]):
            raise HTTPException(400, "Mật khẩu hiện tại không đúng")
        execute("UPDATE users SET password_hash=? WHERE id=?", (auth.hash_password(body.password), u["id"]))
        accounts.drop_user_sessions(u["id"], keep=u["token"])
        accounts.drop_email_tokens(u["id"], "reset")
    return {"ok": True}


# ---------- workspace ----------

def _uid(request):
    u = user(request)
    if u.get("kind") != "user":
        raise HTTPException(403, "Cần đăng nhập bằng tài khoản")
    return u["id"]


class WorkspaceIn(BaseModel):
    name: str


@app.post("/api/workspaces")
def create_ws(request: Request, body: WorkspaceIn):
    uid = _uid(request)
    if len(accounts.user_workspaces(uid)) >= 20:
        raise HTTPException(400, "Tối đa 20 workspace mỗi tài khoản")
    wid = accounts.create_workspace(uid, body.name)
    accounts.switch_workspace(user(request)["token"], uid, wid)
    return {"id": wid}


class SwitchIn(BaseModel):
    workspace_id: int


@app.post("/api/workspaces/switch")
def switch_ws(request: Request, body: SwitchIn):
    uid = _uid(request)
    try:
        accounts.switch_workspace(user(request)["token"], uid, body.workspace_id)
    except PermissionError as e:
        raise HTTPException(403, str(e))
    return {"ok": True}


@app.patch("/api/workspace")
def rename_ws(request: Request, body: WorkspaceIn):
    require_owner(request)
    n = body.name.strip()[:80]
    if not n:
        raise HTTPException(400, "Nhập tên workspace")
    execute("UPDATE workspaces SET name=? WHERE id=?", (n, auth.current_ws(request)))
    return {"ok": True}


@app.get("/api/workspace/members")
def ws_members(request: Request):
    _uid(request)
    wid = auth.current_ws(request)
    out = {"members": accounts.workspace_members(wid), "invites": [], "roles": accounts.ROLE_VI}
    if user(request).get("ws_role") == "owner":
        base = mailer.public_url(request)
        out["invites"] = [{**i, "link": f"{base}/?invite={i['token']}"} for i in accounts.pending_invites(wid)]
    for i in out["invites"]:
        i.pop("token", None)
    return out


class InviteIn(BaseModel):
    email: str
    role: str = "member"


@app.post("/api/workspace/invites")
def invite(request: Request, body: InviteIn):
    require_owner(request)
    _limit(request, "invite", 50, 3600)
    auth.gate_fail(f"invite:{auth.client_key(request)}")
    wid = auth.current_ws(request)
    n = len(accounts.workspace_members(wid)) + len(accounts.pending_invites(wid))
    lim = billing.limit(wid, "members")
    if n >= 50 or (lim and n >= lim):
        raise HTTPException(402, f"Gói hiện tại tối đa {lim or 50} người mỗi workspace (tính cả lời mời đang chờ)."
                                 + (" Nâng cấp VIP ở Cài đặt → Gói & credit." if lim and lim < 50 else ""))
    try:
        t = accounts.create_invite(wid, body.email, body.role, user(request)["id"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    link = f"{mailer.public_url(request)}/?invite={t}"
    w = one("SELECT name FROM workspaces WHERE id=?", (wid,))
    sent = mailer.send(accounts.norm_email(body.email), f"{actor(request)} mời bạn vào workspace {w['name']} trên SocialHub",
                       f"{actor(request)} mời bạn cùng làm việc trong workspace \"{w['name']}\" "
                       f"({accounts.ROLE_VI[body.role]}).\n\nBấm link để nhận lời mời (hiệu lực 7 ngày):\n{link}")
    log("INFO", f"{actor(request)} mời 1 người vào workspace #{wid}")
    return {"ok": True, "link": link, "sent": sent}


class InviteDelIn(BaseModel):
    email: str


@app.post("/api/workspace/invites/cancel")
def cancel_invite(request: Request, body: InviteDelIn):
    require_owner(request)
    execute("DELETE FROM invites WHERE workspace_id=? AND email=? AND accepted_at IS NULL",
            (auth.current_ws(request), (body.email or "").strip().lower()))
    return {"ok": True}


@app.get("/api/invites/{token}")
def invite_get(token: str):
    r = accounts.invite_info(token)
    if not r:
        raise HTTPException(404, "Lời mời không còn hiệu lực (đã dùng hoặc quá 7 ngày)")
    return {"workspace": r["workspace_name"], "inviter": r["inviter"], "email": r["email"],
            "role": accounts.ROLE_VI.get(r["role"], r["role"]),
            "has_account": bool(accounts.user_by_email(r["email"]))}


@app.post("/api/invites/{token}/accept")
def invite_accept(request: Request, token: str):
    uid = _uid(request)
    try:
        wid = accounts.accept_invite(token, uid, user(request)["email"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    except PermissionError as e:
        raise HTTPException(403, str(e))
    accounts.switch_workspace(user(request)["token"], uid, wid)
    return {"ok": True, "workspace_id": wid}


class MemberRoleIn(BaseModel):
    role: str


@app.patch("/api/workspace/members/{uid}")
def set_member_role(request: Request, uid: int, body: MemberRoleIn):
    require_owner(request)
    wid = auth.current_ws(request)
    if body.role not in accounts.ROLES:
        raise HTTPException(400, "Vai trò không hợp lệ")
    if not accounts.member_role(wid, uid):
        raise HTTPException(404, "Người này không ở trong workspace")
    if body.role != "owner" and accounts.member_role(wid, uid) == "owner" and len(accounts.owners(wid)) <= 1:
        raise HTTPException(400, "Workspace phải còn ít nhất 1 chủ")
    accounts.add_member(wid, uid, body.role)
    return {"ok": True}


@app.delete("/api/workspace/members/{uid}")
def remove_member(request: Request, uid: int):
    """Chủ gỡ người khỏi workspace, hoặc tự rời workspace (uid = chính mình)."""
    me_id = _uid(request)
    wid = auth.current_ws(request)
    if uid != me_id:
        require_owner(request)
    role = accounts.member_role(wid, uid)
    if not role:
        raise HTTPException(404, "Người này không ở trong workspace")
    if role == "owner" and len(accounts.owners(wid)) <= 1:
        raise HTTPException(400, "Bạn là chủ duy nhất: chuyển quyền chủ cho người khác trước khi rời")
    if uid == me_id and len(accounts.user_workspaces(me_id)) <= 1:
        raise HTTPException(400, "Đây là workspace duy nhất của bạn")
    execute("DELETE FROM workspace_members WHERE workspace_id=? AND user_id=?", (wid, uid))
    log("INFO", f"{actor(request)} gỡ 1 người khỏi workspace #{wid}")
    return {"ok": True}


# ---------- gói, credit, thanh toán ----------

def _ws_or_403(request):
    _uid(request)
    wid = auth.current_ws(request)
    if not wid:
        raise HTTPException(400, "Chưa chọn workspace")
    return wid


@app.get("/api/billing")
def billing_info(request: Request):
    wid = _ws_or_403(request)
    c = billing.config()
    return {"plan": billing.ws_plan(wid), "balance": billing.balance(wid), "payos": payos.enabled(),
            "plans": [p for p in c["plans"] if p.get("active")], "packs": [p for p in c["packs"] if p.get("active")],
            "limits": c["limits"], "pack_days": c["pack_days"], "can_buy": user(request).get("ws_role") == "owner",
            "usage": {"projects": len(accounts.workspace_brand_ids(wid)), "members": len(accounts.workspace_members(wid))},
            "ledger": billing.ledger(wid, 60),
            "payments": query("SELECT order_code, item_name, amount, credits, status, provider, created_at, paid_at FROM payments "
                              "WHERE workspace_id=? ORDER BY id DESC LIMIT 30", (wid,))}


@app.get("/api/billing/balance")
def billing_balance(request: Request):
    wid = _ws_or_403(request)
    p = billing.ws_plan(wid)
    return {"balance": billing.balance(wid), "tier": p["tier"], "expires_at": p["expires_at"]}


class CheckoutIn(BaseModel):
    kind: str
    id: str


@app.post("/api/billing/checkout")
def billing_checkout(request: Request, body: CheckoutIn):
    """Chủ workspace mua gói / credit: tạo đơn + link thanh toán PayOS (quét QR chuyển khoản)."""
    require_owner(request)
    wid = auth.current_ws(request)
    _check_enum(body.kind, ["plan", "pack"], "kind")
    if accounts.is_internal(wid):
        raise HTTPException(400, "Workspace chính không cần mua gói")
    if not payos.enabled():
        raise HTTPException(503, "Cổng thanh toán chưa được bật. Liên hệ quản trị để thanh toán chuyển khoản.")
    if one("SELECT COUNT(*) n FROM payments WHERE workspace_id=? AND status='pending' AND created_at > ?",
           (wid, (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()))["n"] >= 10:
        raise HTTPException(429, "Tạo quá nhiều đơn chưa thanh toán, thử lại sau")
    try:
        p = billing.create_payment(wid, user(request)["id"], body.kind, body.id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    base = mailer.public_url(request)
    code = p["order_code"]
    try:
        link = payos.create_link(code, p["amount"], f"SH{code % 10_000_000:07d}",
                                 f"{base}/?pay=return&order={code}#settings", f"{base}/?pay=cancel&order={code}#settings",
                                 p["item_name"])
    except payos.PayOSError as e:
        execute("UPDATE payments SET status='cancelled' WHERE order_code=?", (code,))
        raise HTTPException(502, str(e))
    execute("UPDATE payments SET checkout_url=?, provider_ref=? WHERE order_code=?",
            (link.get("checkoutUrl"), link.get("paymentLinkId"), code))
    log("INFO", f"{actor(request)} tạo đơn #{code}: {p['item_name']} {p['amount']:,}đ")
    return {"order_code": code, "checkout_url": link.get("checkoutUrl"), "qr": link.get("qrCode")}


def _check_payment(code):
    """Hỏi PayOS trạng thái đơn; đã trả đủ -> kích hoạt (1 lần). -> trạng thái trong hub."""
    p = one("SELECT * FROM payments WHERE order_code=?", (code,))
    if not p:
        return None
    if p["status"] != "pending" or p["provider"] != "payos" or not payos.enabled():
        return p["status"]
    try:
        info = payos.get_info(code)
    except Exception as e:
        log("WARN", f"Kiểm tra đơn #{code} lỗi: {e}")
        return p["status"]
    if payos.is_paid(info, p["amount"]):
        billing.fulfill(code, int(info.get("amountPaid") or 0), provider_ref=info.get("id"), raw=info)
        return "paid"
    st = str(info.get("status") or "").upper()
    if st in ("CANCELLED", "EXPIRED"):
        execute("UPDATE payments SET status=? WHERE order_code=? AND status='pending'", (st.lower(), code))
        return st.lower()
    return "pending"


def check_pending_payments():
    """Mỗi 2 phút: đơn đang chờ (trong 1 ngày) -> hỏi PayOS (phòng khi tin báo không tới được máy chủ)."""
    if not payos.enabled():
        return
    since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    for p in query("SELECT order_code FROM payments WHERE status='pending' AND provider='payos' AND created_at > ?", (since,)):
        _check_payment(p["order_code"])


@app.post("/api/billing/payments/{code}/check")
def billing_check(request: Request, code: int):
    wid = _ws_or_403(request)
    p = one("SELECT workspace_id FROM payments WHERE order_code=?", (code,))
    if not p or p["workspace_id"] != wid:
        raise HTTPException(404, "Không có đơn này")
    return {"status": _check_payment(code), "balance": billing.balance(wid), "plan": billing.ws_plan(wid)}


@app.post("/api/billing/payos/webhook")
async def payos_webhook(request: Request):
    """PayOS báo có giao dịch. Chữ ký đúng -> tự hỏi lại PayOS rồi mới kích hoạt (không tin số liệu trong tin báo)."""
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse({"success": False}, status_code=400)
    if not payos.verify_webhook(payload):
        log("WARN", "Tin báo PayOS sai chữ ký, bỏ qua")
        return JSONResponse({"success": False}, status_code=400)
    code = (payload.get("data") or {}).get("orderCode")
    if isinstance(code, int) and one("SELECT id FROM payments WHERE order_code=?", (code,)):
        await run_in_threadpool(_check_payment, code)
    return {"success": True}


# ---------- quản trị: bảng giá, doanh thu, cộng/trừ credit ----------

@app.get("/api/admin/billing")
def admin_billing(request: Request):
    require_admin(request)
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    return {"config": billing.config(), "payos": payos.enabled(),
            "webhook_url": f"{mailer.public_url(request)}/api/billing/payos/webhook",
            "revenue_month": one("SELECT COALESCE(SUM(amount),0) n FROM payments WHERE status='paid' AND paid_at LIKE ?",
                                 (month + "%",))["n"],
            "revenue_total": one("SELECT COALESCE(SUM(amount),0) n FROM payments WHERE status='paid'")["n"],
            "payments": query("SELECT p.order_code, p.item_name, p.amount, p.status, p.provider, p.created_at, p.paid_at, "
                              "w.name workspace, w.id workspace_id FROM payments p LEFT JOIN workspaces w ON w.id=p.workspace_id "
                              "ORDER BY p.id DESC LIMIT 100"),
            "workspaces": query("SELECT id, name FROM workspaces ORDER BY id"),
            "ai_enabled": ai.enabled(), "ai_usage": ai.usage_by_workspace(30),
            "ai_by_type": ai.usage_by_type(30),
            "media_caps": {"elevenlabs": media.elevenlabs_enabled(), "veo": media.veo_enabled(), "ffmpeg": bool(media.ffmpeg_path())},
            "credits_used_30d": one(
                "SELECT COALESCE(SUM(amount),0) n FROM credit_holds WHERE status='captured' AND closed_at >= ?",
                ((datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%S"),),
            )["n"]}


@app.put("/api/admin/billing/config")
def admin_billing_config(request: Request, body: dict):
    require_admin(request)
    try:
        c = billing.save_config(body)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    log("INFO", f"{actor(request)} (quản trị) sửa bảng giá")
    return c


class AdjustIn(BaseModel):
    workspace_id: int
    delta: int
    note: str = ""


@app.post("/api/admin/billing/adjust")
def admin_adjust(request: Request, body: AdjustIn):
    require_admin(request)
    if not one("SELECT id FROM workspaces WHERE id=?", (body.workspace_id,)) or not body.delta:
        raise HTTPException(400, "Workspace hoặc số credit không hợp lệ")
    if abs(body.delta) > 1_000_000:
        raise HTTPException(400, "Số credit quá lớn")
    try:
        billing.admin_adjust(body.workspace_id, body.delta, (body.note or "").strip()[:200], actor(request))
    except ValueError as e:
        raise HTTPException(400, str(e))
    log("INFO", f"{actor(request)} (quản trị) {'cộng' if body.delta > 0 else 'trừ'} {abs(body.delta)} credit workspace #{body.workspace_id}")
    return {"balance": billing.balance(body.workspace_id)}


class ManualPayIn(BaseModel):
    workspace_id: int
    kind: str
    id: str
    note: str = ""


@app.post("/api/admin/billing/manual")
def admin_manual_payment(request: Request, body: ManualPayIn):
    """Khách chuyển khoản tay: quản trị ghi nhận đơn đã thu tiền -> kích hoạt gói / cộng credit như thanh toán thật."""
    require_admin(request)
    _check_enum(body.kind, ["plan", "pack"], "kind")
    if not one("SELECT id FROM workspaces WHERE id=?", (body.workspace_id,)):
        raise HTTPException(404, "Không có workspace này")
    try:
        p = billing.create_payment(body.workspace_id, user(request)["id"], body.kind, body.id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    execute("UPDATE payments SET provider='manual' WHERE order_code=?", (p["order_code"],))
    billing.fulfill(p["order_code"], p["amount"], provider_ref=f"manual: {(body.note or '').strip()[:100]}",
                    actor=f"{actor(request)} (chuyển khoản tay)")
    log("INFO", f"{actor(request)} (quản trị) ghi nhận chuyển khoản tay #{p['order_code']} cho workspace #{body.workspace_id}")
    return {"order_code": p["order_code"], "balance": billing.balance(body.workspace_id)}


@app.post("/api/admin/billing/payos-webhook")
def admin_payos_webhook(request: Request):
    """Đăng ký địa chỉ nhận tin báo với PayOS (cần tên miền https công khai)."""
    require_admin(request)
    url = f"{mailer.public_url(request)}/api/billing/payos/webhook"
    if not url.startswith("https://"):
        raise HTTPException(400, f"PayOS cần địa chỉ https công khai (hiện là {url}). Đặt PUBLIC_URL trong .env.")
    try:
        return {"ok": True, "data": payos.confirm_webhook(url)}
    except Exception as e:
        raise HTTPException(400, str(e))


# ---------- quản trị hệ thống ----------

@app.get("/api/admin/overview")
def admin_overview(request: Request):
    require_admin(request)
    users = query("SELECT u.id, u.email, u.name, u.is_admin, u.status, u.email_verified, u.created_at, u.last_login, "
                  "(SELECT COUNT(*) FROM workspace_members m WHERE m.user_id=u.id) workspaces FROM users u ORDER BY u.id DESC")
    wss = query("SELECT w.id, w.name, w.plan, w.created_at, u.email owner_email, "
                "(SELECT COUNT(*) FROM workspace_members m WHERE m.workspace_id=w.id) members, "
                "(SELECT COUNT(*) FROM projects p WHERE p.workspace_id=w.id) projects "
                "FROM workspaces w LEFT JOIN users u ON u.id=w.owner_id ORDER BY w.id DESC")
    return {"users": users, "workspaces": wss}


class AdminUserIn(BaseModel):
    status: Optional[str] = None
    is_admin: Optional[bool] = None
    password: Optional[str] = None


@app.patch("/api/admin/users/{uid}")
def admin_user(request: Request, uid: int, body: AdminUserIn):
    require_admin(request)
    u = accounts.get_user(uid)
    if not u:
        raise HTTPException(404)
    if uid == user(request)["id"] and (body.status == "disabled" or body.is_admin is False):
        raise HTTPException(400, "Không tự khóa / tự bỏ quyền quản trị của chính mình")
    if body.status is not None:
        _check_enum(body.status, ["active", "disabled"], "status")
        execute("UPDATE users SET status=? WHERE id=?", (body.status, uid))
        if body.status == "disabled":
            accounts.drop_user_sessions(uid)
    if body.is_admin is not None:
        execute("UPDATE users SET is_admin=? WHERE id=?", (1 if body.is_admin else 0, uid))
    if body.password:
        _check_pw(body.password)
        execute("UPDATE users SET password_hash=? WHERE id=?", (auth.hash_password(body.password), uid))
        accounts.drop_user_sessions(uid)
    log("INFO", f"{actor(request)} (quản trị) sửa tài khoản #{uid}")
    return {"ok": True}


# =====================================================================
# Tiện ích
# =====================================================================

def _check_date(s, field):
    if s in (None, ""):
        return None
    try:
        return date.fromisoformat(s[:10]).isoformat()
    except ValueError:
        raise HTTPException(400, f"{field} phải có dạng YYYY-MM-DD")


def _check_dt(s):
    if s in (None, ""):
        return None
    try:
        d = datetime.fromisoformat(s)
        return (d.astimezone(VN) if d.tzinfo else d).strftime("%Y-%m-%dT%H:%M")
    except (ValueError, OverflowError):
        raise HTTPException(400, "planned_at phải có dạng YYYY-MM-DDTHH:MM (giờ Việt Nam)")


def _check_enum(v, allowed, field):
    if v is not None and v not in allowed:
        raise HTTPException(400, f"{field} chỉ nhận: {', '.join(allowed)}")
    return v


def _brand_of(account_key):
    return account_key.split(":", 1)[0] if account_key and ":" in account_key else None


def _acc_filter(col, brand_id, params):
    """Điều kiện SQL: kênh (account_key) thuộc dự án brand_id."""
    if not brand_id:
        return ""
    params.append(brand_id)     # so khớp chính xác phần trước dấu ":" (LIKE coi "_" là ký tự đại diện)
    return f" AND substr({col}, 1, instr({col}, ':') - 1) = ?"


def _scope(request, brand_id, col, params):
    """Lọc theo dự án: brand_id cụ thể (kiểm tra quyền) hoặc các dự án người này được xem."""
    if brand_id:
        check_brand(request, brand_id)
        params.append(brand_id)
        return f" AND {col}=?"
    allowed = auth.allowed_brands(request)
    if allowed is None:                     # nội bộ: mọi dự án đang có (không lẫn dữ liệu của dự án đã ẩn)
        return f" AND ({col} IS NULL OR {col} IN (SELECT id FROM projects))"
    params.extend(sorted(allowed))
    return f" AND {col} IN ({','.join('?' * len(allowed)) or 'NULL'})"


def _today():
    return jobs.today_vn()


def _now_vn():
    return datetime.now(VN).strftime("%Y-%m-%dT%H:%M")


def _acc_scope(request, brand_id, col, params):
    """Như _scope nhưng cho cột kênh (brand:platform)."""
    return _scope(request, brand_id, f"substr({col}, 1, instr({col}, ':') - 1)", params)


def _days(d, hi=365):
    return max(1, min(int(d or 1), hi))


def _need_brand(request, bid):
    if not bid:
        raise HTTPException(400, "Chọn dự án trước")
    check_brand(request, bid)
    return bid


def _infer_brand(request, body):
    """Dự án của mục mới: ghi rõ, hoặc suy từ kênh / bài / chiến dịch / yêu cầu Claude đang chạy."""
    bid = body.brand_id or _brand_of(body.account_key)
    for table, i in (("contents", getattr(body, "content_id", None)), ("campaigns", body.campaign_id),
                     ("requests", auth.run_request_id(request))):
        if not bid and i:
            bid = (one(f"SELECT brand_id FROM {table} WHERE id=?", (i,)) or {}).get("brand_id")
    return _need_brand(request, bid)


def _check_refs(data, bid, old=None):
    """Kênh, chiến dịch, bài gắn vào phải có thật và cùng dự án. Giá trị không đổi thì bỏ qua."""
    old = old or {}
    for k in ("account_key", "campaign_id", "content_id"):
        if k not in data:
            continue
        data[k] = data[k] or None
        v = data[k]
        if v is None or v == old.get(k):
            continue
        if k == "account_key":
            if _brand_of(v) != bid or v not in all_adapters():
                raise HTTPException(400, f"Kênh không thuộc dự án này: {v}")
        else:
            r = one(f"SELECT brand_id FROM {'campaigns' if k == 'campaign_id' else 'contents'} WHERE id=? AND {ND}", (v,))
            if not r or r["brand_id"] != bid:
                raise HTTPException(400, f"{FIELD_VI[k]} #{v} không có trong dự án này")
    return data


def _required(data, *fields):
    """Khi sửa: không cho xóa trắng các ô bắt buộc."""
    for k in fields:
        if k in data and not str(data[k] or "").strip():
            raise HTTPException(400, f"{FIELD_VI.get(k, k)} không được để trống")


def _check_range(d0, d1):
    if d0 and d1 and d0 > d1:
        raise HTTPException(400, "Ngày kết thúc phải sau ngày bắt đầu")


def _numbers(metrics):
    """Số liệu phải hữu hạn và không âm (inf/nan làm hỏng cả danh sách)."""
    for k, v in metrics.items():
        if v is None or not math.isfinite(v) or v < 0:
            raise HTTPException(400, f"Số liệu '{k}' không hợp lệ (phải là số từ 0 trở lên)")
    return metrics


def _check_url(url):
    """Link bài đã đăng: tự thêm https://, chặn chữ linh tinh."""
    url = (url or "").strip()[:1000]
    if url and not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    if url and not re.fullmatch(r"https?://[^\s/]+\.[^\s]{2,}", url, re.I):
        raise HTTPException(400, "Link bài không hợp lệ (vd https://www.facebook.com/...)")
    return url


def _update(table, item_id, data, stamp=True):
    """Ghi mọi ô trong 1 câu lệnh: hoặc lưu hết, hoặc không lưu gì."""
    if stamp and data:
        data = {**data, "updated_at": now_iso()}
    if data:
        execute(f"UPDATE {table} SET {', '.join(k + '=?' for k in data)} WHERE id=?", (*data.values(), item_id))


OPEN_REQ = "status IN ('pending','processing','need_info','awaiting_confirm')"


def _no_open_request(kind, item_id):
    r = one(f"SELECT id FROM requests WHERE target_type=? AND target_id=? AND {OPEN_REQ} ORDER BY id DESC LIMIT 1", (kind, item_id))
    if r:
        raise HTTPException(409, f"Claude đang làm mục này rồi (yêu cầu #{r['id']}), đợi xong rồi giao tiếp")


def _check_publishable(caption, checklist, has_body=False, others=()):
    """Điều kiện duyệt bài, dùng chung cho mọi nút duyệt."""
    if not (caption or "").strip() and not has_body:
        raise HTTPException(400, "Bài chưa có nội dung (caption trống), chưa duyệt được")
    if any(PLACEHOLDER.search(t or "") for t in (caption, *others)):
        raise HTTPException(400, "Nội dung còn chỗ trống [ ]. Điền thông tin đã chốt trước khi duyệt")
    cl = json.loads(checklist or "[]")
    if cl and not all(i.get("done") for i in cl):
        raise HTTPException(400, "Checklist chưa xong")


def record(item_type, item_id, brand_id, who, kind, text="", link=None):
    execute("INSERT INTO activity(item_type, item_id, brand_id, actor, kind, text, link, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)", (item_type, item_id, brand_id, who, kind, text, link, now_iso()))


FIELD_VI = {"title": "Tiêu đề", "description": "Mô tả", "assignee": "Người phụ trách", "due_date": "Hạn chót",
            "priority": "Ưu tiên", "status": "Trạng thái", "campaign_id": "Chiến dịch", "account_key": "Kênh",
            "planned_at": "Thời gian đăng", "brief": "Brief", "caption": "Caption", "post_url": "Link bài",
            "result": "Kết quả", "link": "Link sản phẩm", "content_id": "Thuộc bài", "name": "Tên", "goal": "Mục tiêu",
            "start_date": "Bắt đầu", "end_date": "Kết thúc", "kpis": "KPI", "checklist": "Checklist"}
LONG_FIELDS = {"description", "brief", "caption", "result", "kpis", "checklist"}


def _log_changes(item_type, old, new, who):
    parts = []
    for k, v in new.items():
        if k in FIELD_VI and old.get(k) != v:
            if k in LONG_FIELDS:
                parts.append(f"{FIELD_VI[k]}: đã sửa")
            else:
                parts.append(f"{FIELD_VI[k]}: {old.get(k) or '—'} → {v or '—'}")
    if parts:
        record(item_type, old["id"], old.get("brand_id"), who, "change", "; ".join(parts))


def _get(table, item_id, request=None, include_deleted=False):
    r = one(f"SELECT * FROM {table} WHERE id=?" + ("" if include_deleted else f" AND {ND}"), (item_id,))
    if not r:
        raise HTTPException(404, "Không tìm thấy (có thể đã bị xóa)")
    if request is not None:
        check_brand(request, r.get("brand_id"))
    return r


def _claude_request_id(request, given):
    """Claude chạy theo yêu cầu: luôn gắn đúng request gốc của lần chạy."""
    rid = auth.run_request_id(request)
    return rid or given


# =====================================================================
# Dự án, thông tin, thông tin đã chốt
# =====================================================================

@app.get("/api/brands")
def brands(request: Request):
    adapters = all_adapters()
    last = {r["account_key"]: r["d"] for r in query("SELECT account_key, MAX(day) d FROM stats GROUP BY account_key")}
    today = _today()
    cnt = {r["brand_id"]: r for r in query(
        f"SELECT brand_id, SUM(status!='done') open_tasks, SUM(status!='done' AND due_date < ?) overdue "
        f"FROM tasks WHERE {ND} GROUP BY brand_id", (today,))}
    allowed = auth.allowed_brands(request)
    out = []
    for b in load_brands():
        if allowed is not None and b["id"] not in allowed:
            continue
        accs = []
        for a in adapters.values():
            if a.brand["id"] == b["id"]:
                i = a.info()
                i["last_stats_day"] = last.get(a.account_key)
                accs.append(i)
        out.append({"id": b["id"], "name": b["name"], "language": b["language"],
                    "has_knowledge": bool(b["knowledge"].strip()), "accounts": accs,
                    "open_tasks": (cnt.get(b["id"]) or {}).get("open_tasks") or 0,
                    "overdue": (cnt.get(b["id"]) or {}).get("overdue") or 0})
    return {"brands": out}


# ---------- Quản lý dự án & kênh từ web (ghi vào config/accounts.yaml) ----------
_proj_lock = threading.Lock()
_API_KEYS = ("page_token", "page_id", "ig_user_id", "client_secret_file", "token_file", "channel_id")


class ChannelIn(BaseModel):
    platform: str
    handle: Optional[str] = ""


class ProjectIn(BaseModel):
    name: Optional[str] = None
    channels: Optional[list[ChannelIn]] = None


def _clean_channels(chs):
    out = {}
    for c in chs or []:
        p = (c.platform or "").strip().lower()
        if p not in EDITABLE_PLATFORMS:
            raise HTTPException(400, f"Kênh không hỗ trợ: {p}")
        out.setdefault(p, (c.handle or "").strip()[:200])
    return out


def _proj_out(b):
    accs = b.get("accounts") or {}
    return {"id": b["id"], "name": b.get("name") or b["id"],
            "channels": [{"platform": p, "handle": (c or {}).get("handle", ""), "demo": bool((c or {}).get("demo")),
                          "api": any((c or {}).get(k) for k in _API_KEYS)} for p, c in accs.items()]}


@app.get("/api/projects")
def list_projects(request: Request):
    allowed = auth.allowed_brands(request)
    return [_proj_out(b) for b in read_accounts_raw()["brands"] if allowed is None or b["id"] in allowed]


def _new_brand(name, chans, knowledge=None, ws=None):
    """Thêm dự án vào workspace ws + tạo file thông tin. Gọi khi đã giữ _proj_lock."""
    if not ws:
        raise HTTPException(400, "Chưa chọn workspace")
    data = read_accounts_raw()
    if any((INTERNAL_MODE or b.get("workspace_id") == ws) and (b.get("name") or "").strip().lower() == name.lower() for b in data["brands"]):
        raise HTTPException(400, "Đã có dự án tên này")
    lim = billing.limit(ws, "projects")
    if lim and sum(1 for b in data["brands"] if b.get("workspace_id") == ws) >= lim:
        raise HTTPException(402, f"Gói hiện tại tối đa {lim} dự án. Nâng cấp VIP ở Cài đặt → Gói & credit để thêm.")
    ids = {b["id"] for b in data["brands"]}
    bid, i = slug(name), 2
    while bid in ids:
        bid, i = f"{slug(name)}_{i}", i + 1
    data["brands"].append({"id": bid, "name": name, "language": "vi", "workspace_id": ws,
                           "accounts": {p: ({"handle": h} if h else {}) for p, h in chans.items()}})
    write_accounts_raw(data)
    kf = BASE_DIR / "knowledge" / f"{bid}.md"
    kf.parent.mkdir(exist_ok=True)
    if knowledge is not None:
        if kf.exists() and kf.read_text(encoding="utf-8", errors="replace").strip() not in ("", knowledge.strip()):
            execute("INSERT INTO knowledge_versions(brand_id, content, saved_by, saved_at) VALUES (?,?,?,?)",
                    (bid, kf.read_text(encoding="utf-8", errors="replace"), "Tự động", now_iso()))
        write_text_safe(kf, knowledge)
    elif not kf.exists() or "dữ liệu giả" in kf.read_text(encoding="utf-8", errors="replace")[:200]:
        write_text_safe(kf, f"# {name}\n\n## Giới thiệu\n- (mô tả ngắn về dự án)\n\n## Giọng văn\n- \n\n## Không được\n- \n")
    return bid


@app.post("/api/projects")
def create_project(request: Request, body: ProjectIn):
    require_manager(request)
    name = (body.name or "").strip()[:80]
    if not name:
        raise HTTPException(400, "Nhập tên dự án")
    chans = _clean_channels(body.channels)
    with _proj_lock:
        bid = _new_brand(name, chans, ws=auth.current_ws(request))
    log("INFO", f"{actor(request)} thêm dự án {name}")
    return {"id": bid}


# --- Import dự án từ 1 file .md: tên = dòng "# ...", kênh = dòng "- Facebook: link/@tên", nội dung = thông tin dự án ---
_PL_ALIASES = {"facebook": "facebook", "fb": "facebook", "fanpage": "facebook", "instagram": "instagram", "ig": "instagram",
               "insta": "instagram", "tiktok": "tiktok", "tik tok": "tiktok", "youtube": "youtube", "yt": "youtube"}
_PL_URL = [("facebook", r"(?:https?://)?(?:www\.|m\.|web\.)?(?:facebook|fb)\.com/[^\s)\]>,]+"),
           ("instagram", r"(?:https?://)?(?:www\.)?instagram\.com/[^\s)\]>,]+"),
           ("tiktok", r"(?:https?://)?(?:www\.)?tiktok\.com/@[^\s)\]>,]+"),
           ("youtube", r"(?:https?://)?(?:www\.|m\.)?(?:youtube\.com/[^\s)\]>,]+|youtu\.be/[^\s)\]>,]+)")]


# dòng nói về kênh NGƯỜI KHÁC (tham khảo, đối thủ...) => không lấy link/tên kênh ở dòng đó
_REF_LINE = re.compile(r"(học\s|tham khảo|đối thủ|sao chép|lấy cảm hứng|giống kênh|như kênh|ví dụ|\bvd\b|inspired|"
                       r"reference|competitor|benchmark)", re.I)
# "Handle mọi nền tảng: `abc`" / "Username chung cho cả 3 nền tảng: abc"
_SHARED_HANDLE = re.compile(r"(?:handle|username|tên người dùng)[^:\n]{0,50}?(?:mọi|tất cả|cả\s*\d|chung|all)[^:\n]*[:：]"
                            r"\s*`?@?([A-Za-z0-9_.\-]{2,40})`?", re.I)
_PL_NAME = re.compile(r"\b(facebook|fanpage|instagram|tik ?tok|youtube)\b", re.I)


def _title_name(title):
    """'Hướng dẫn cho AI: kênh "Sếp Nhật Nói Gì?"' -> 'Sếp Nhật Nói Gì?'"""
    s = re.sub(r"[*_`\[\]]", "", title).strip()
    q = re.search(r"[\"“«「『]([^\"”»」』]{2,60})[\"”»」』]", s)
    if q:
        return q.group(1).strip()
    prev = None
    while prev != s:
        prev = s
        s = re.sub(r"^(hướng dẫn(\s+cho\s+(ai|claude))?|thông tin|giới thiệu|dự án|project|kênh)\s*[:：\-–]?\s*", "", s,
                   flags=re.I).strip()
    return s or title.strip()


def parse_project_md(text, filename=""):
    name = ""
    for line in text.splitlines():
        m = re.match(r"^\s*#\s+(.+?)\s*#*\s*$", line)
        if m:
            name = _title_name(m.group(1))
            break
    if not name:
        name = re.sub(r"[_\-]+", " ", (filename or "").rsplit(".", 1)[0]).strip()
    lines = [ln for ln in text.splitlines() if not _REF_LINE.search(ln)]
    chans = {}
    # dòng có nhãn: "- Facebook: https://..." / "TikTok: @abc"
    for line in lines:
        m = re.match(r"^\s*(?:[-*+]\s*)?\**\s*(facebook|fb|fanpage|instagram|insta|ig|tik ?tok|youtube|yt)\s*\**\s*[:：]\s*(.*)$",
                     line, re.I)
        if not m:
            continue
        p = _PL_ALIASES[re.sub(r"\s+", " ", m.group(1).lower())]
        val = m.group(2).strip().strip("`")
        url = next((u.group(0) for k, rx in _PL_URL if k == p for u in [re.search(rx, val, re.I)] if u), None)
        at = re.match(r"^@[\w.\-]+$", val.split()[0].strip("`")) if val else None
        # tên trang ngắn ("Trà sữa Mây Official") cũng nhận; câu mô tả dài ("đăng menu, 3 bài/tuần") thì bỏ
        plain = val if (val and len(val) <= 40 and "," not in val and not val.endswith(".")
                        and not re.search(r"\d+\s*(bài|video|post|lần)", val, re.I)) else ""
        h = url or (at.group(0) if at else plain)
        if p not in chans or (h and not chans[p]):
            chans[p] = h
    # link kênh nằm bất kỳ đâu trong file (trừ dòng nói về kênh khác)
    body = "\n".join(lines)
    for p, rx in _PL_URL:
        u = re.search(rx, body, re.I)
        if u and not chans.get(p):
            chans[p] = u.group(0)
    # một handle dùng chung cho mọi nền tảng
    sh = _SHARED_HANDLE.search(body)
    if sh:
        named = {_PL_ALIASES[re.sub(r"\s+", " ", x.lower())] for x in _PL_NAME.findall(body)}
        for p in (named or EDITABLE_PLATFORMS):
            if not chans.get(p):
                chans[p] = "@" + sh.group(1)
    return name[:80], {p: h[:200] for p, h in chans.items()}


class ImportConfirmIn(BaseModel):
    name: str
    channels: list[ChannelIn] = []
    knowledge: str = ""
    upload_id: Optional[str] = None      # import bằng .zip/.rar: tài nguyên đi kèm
    spec: Optional[dict] = None          # đặc tả B1 (bắt buộc đủ các trường yêu cầu)


def _find_by_name(data, name, ws):
    return next((x for x in data["brands"] if (INTERNAL_MODE or x.get("workspace_id") == ws)
                 and (x.get("name") or "").strip().lower() == name.strip().lower()), None)


@app.post("/api/projects/parse")
async def parse_project_file(request: Request, file: UploadFile = File(...)):
    """Bước 1: đọc file .md, .zip hoặc .rar (md + tài nguyên), CHƯA lưu gì. Trả về tên, kênh, đặc tả B1 & các ô thiếu."""
    if is_claude(request):
        raise HTTPException(403, "Claude không thêm dự án")
    fname = (file.filename or "").lower()
    if fname.endswith((".zip", ".rar")):
        try:
            uid = await run_in_threadpool(projfiles.save_upload, file.file, file.filename)
            z = await run_in_threadpool(projfiles.inspect, uid)
        except projfiles.ZipError as e:
            raise HTTPException(400, str(e))
        text = z.pop("md_text") or ""
        base = re.sub(r"\.(zip|rar)$", "", file.filename, flags=re.I)
        out = _project_preview(text, z["md_name"] or base, z["md_name"] or "", ws=auth.current_ws(request))
        if not out["name"]:
            out["name"] = base.replace("_", " ").replace("-", " ").strip()
            out["existing"] = _existing_brief(out["name"], auth.current_ws(request))
        out["zip"] = {"upload_id": uid, **z}
        spec = workflow.parse_spec_from_markdown(text)
        out["spec"] = spec
        out["missing_fields"] = workflow.missing_spec_fields(spec, {c["platform"]: c for c in (out.get("channels") or [])})
        return out
    raw = await file.read(300_001)
    if len(raw) > 300_000:
        raise HTTPException(400, "File quá lớn (tối đa 300 KB)")
    if not fname.endswith((".md", ".txt", ".markdown")):
        raise HTTPException(400, "Chỉ nhận file .zip, .rar, .md hoặc .txt")
    try:
        text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise HTTPException(400, "File phải lưu dạng UTF-8")
    out = _project_preview(text, file.filename, ws=auth.current_ws(request))
    spec = workflow.parse_spec_from_markdown(text)
    out["spec"] = spec
    out["missing_fields"] = workflow.missing_spec_fields(spec, {c["platform"]: c for c in (out.get("channels") or [])})
    return out


def _existing_brief(name, ws):
    b = _find_by_name(read_accounts_raw(), name, ws) if name else None
    return {"id": b["id"], "name": b.get("name")} if b else None


# mục bắt buộc / nên có trong du_an.md (theo static/du_an_mau.md)
_MD_REQUIRED = [("Kênh", r"k[êe]nh"), ("Giới thiệu", r"gi[ớo]i thi[ệe]u"), ("Cách sản xuất nội dung", r"c[áa]ch s[ảa]n xu[ấa]t")]
_MD_RECOMMENDED = [("Giọng văn", r"gi[ọo]ng v[ăa]n"), ("Quy tắc nội dung", r"quy t[ắa]c"),
                   ("Tài nguyên trong gói", r"t[àa]i nguy[êe]n"), ("Điều cần tránh", r"c[ầa]n tr[áa]nh")]


def project_md_issues(text, name, chans, md_name=None):
    """Danh sách lỗi (errors: phải sửa) và lưu ý (warnings) của file du_an.md, để người/Claude sửa trước khi import."""
    errors, warnings = [], []
    if not (text or "").strip():
        return {"errors": ["Không có file du_an.md (thông tin dự án). Đặt file du_an.md ở thư mục gốc của gói."], "warnings": []}
    heads = [h.strip().lower() for h in re.findall(r"(?m)^\s*#{2,3}\s+(.+?)\s*$", text)]
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    if not re.match(r"^\s*#\s+\S", first):
        errors.append("Dòng đầu tiên phải là tên dự án dạng: # Tên dự án")
    if not name:
        errors.append("Chưa có tên dự án (dòng đầu dạng # Tên dự án, không để chữ 'Tên dự án' của mẫu).")
    elif re.search(r"hướng dẫn|cho ai|claude|readme", name, re.I):
        warnings.append(f"Tên dự án đọc được là \"{name}\": có vẻ là tiêu đề tài liệu, không phải tên kênh/dự án.")
    for label, rx in _MD_REQUIRED:
        if not any(re.search(rx, h, re.I) for h in heads):
            errors.append(f"Thiếu mục ## {label}")
    for label, rx in _MD_RECOMMENDED:
        if not any(re.search(rx, h, re.I) for h in heads):
            warnings.append(f"Nên có mục ## {label}")
    if not chans:
        errors.append("Không đọc được kênh nào. Trong mục ## Kênh, mỗi kênh 1 dòng đúng dạng: - TikTok: @ten  /  "
                      "- Facebook: https://facebook.com/ten-trang")
    else:
        for p, h in chans.items():
            if not h:
                warnings.append(f"{PL_NAMES.get(p, p)}: có tên kênh nhưng thiếu link/@handle.")
            elif re.search(r"ten[_-](tai[_-]khoan|trang|kenh)", h):
                errors.append(f"{PL_NAMES.get(p, p)}: còn để giá trị mẫu ({h}). Điền link/@handle thật, kênh không có thì xóa dòng.")
    n_todo = len(re.findall(r"\[cần bổ sung[^\]]*\]", text, re.I))
    if n_todo:
        warnings.append(f"Còn {n_todo} chỗ [cần bổ sung]: điền sau trong tab Thông tin dự án.")
    if re.search(r"(?i)(api[_ -]?key|token|password|mật khẩu)\s*[:=]\s*[A-Za-z0-9_\-]{16,}", text):
        errors.append("Có vẻ file chứa khóa API/mật khẩu thật. Xóa giá trị, chỉ ghi tên biến.")
    if md_name and md_name.lower() != "du_an.md":
        warnings.append(f"Thông tin dự án đang lấy từ {md_name}. Nên đặt file đúng mẫu tên du_an.md ở thư mục gốc.")
    return {"errors": errors, "warnings": warnings}


PL_NAMES = {"facebook": "Facebook", "instagram": "Instagram", "tiktok": "TikTok", "youtube": "YouTube"}


class MdCheckIn(BaseModel):
    text: str


@app.post("/api/projects/check")
def check_project_md(request: Request, body: MdCheckIn):
    """Đọc thử nội dung du_an.md (KHÔNG lưu gì): tên, kênh hub đọc được, lỗi cần sửa. Cho Claude tự kiểm tra trước khi nén zip."""
    if len(body.text) > 300_000:
        raise HTTPException(400, "Nội dung quá dài (tối đa 300 KB)")
    name, chans = parse_project_md(body.text.replace("\r\n", "\n"), "du_an.md")
    if name.lower() in ("tên dự án", "ten du an"):
        name = ""
    iss = project_md_issues(body.text, name, chans)
    return {"ok": not iss["errors"], "name": name, "channels": chans, **iss}


def _project_preview(text, filename, md_name=None, ws=None):
    name, chans = parse_project_md(text, filename) if text else ("", {})
    if name.lower() in ("tên dự án", "ten du an"):
        name = ""
    b = _find_by_name(read_accounts_raw(), name, ws) if name else None
    found = dict(chans)
    if b:   # dự án đã có: hiện cả kênh cũ để người import thấy đủ
        for p, c in (b.get("accounts") or {}).items():
            if p in EDITABLE_PLATFORMS and p not in chans:
                chans[p] = (c or {}).get("handle", "")
            elif p in chans and not chans[p]:
                chans[p] = (c or {}).get("handle", "")
    iss = project_md_issues(text, name, found, md_name)
    return {"name": name, "knowledge": text, "filename": filename, "issues": iss,
            "channels": [{"platform": p, "handle": chans.get(p, ""), "on": p in chans, "from_file": p in found}
                         for p in EDITABLE_PLATFORMS],
            "existing": {"id": b["id"], "name": b.get("name")} if b else None}


@app.post("/api/projects/import")
def import_project(request: Request, body: ImportConfirmIn):
    """Bước 2: người import đã kiểm tra & sửa xong, bấm Xác nhận. Trùng tên => cập nhật dự án đó (lưu bản cũ)."""
    if is_claude(request):
        raise HTTPException(403, "Claude không thêm dự án")
    name = body.name.strip()[:80]
    if not name:
        raise HTTPException(400, "Nhập tên dự án")
    if len(body.knowledge) > 300_000:
        raise HTTPException(400, "Nội dung quá dài")
    text = body.knowledge.replace("\r\n", "\n")
    chans = _clean_channels(body.channels)
    if body.spec is not None:
        miss = workflow.missing_spec_fields(body.spec, chans)
        if miss:
            raise HTTPException(400, "Còn thiếu thông tin bắt buộc: " + ", ".join(m["label"] for m in miss))
    who = actor(request)
    with _proj_lock:
        data = read_accounts_raw()
        ws = auth.current_ws(request)
        b = _find_by_name(data, name, ws)
        if not b:
            require_manager(request)
            bid = _new_brand(name, chans, text or None, ws=ws)
            if body.spec is not None:
                workflow.save_spec(bid, body.spec, who)
            log("INFO", f"{who} thêm dự án {name} (import file)")
            return {"id": bid, "name": name, "created": True, "files": _install_files(body.upload_id, bid, who)}
        bid = b["id"]
        check_brand(request, bid)
        old = b.get("accounts") or {}
        new = {p: c for p, c in old.items() if p not in EDITABLE_PLATFORMS}   # giữ kênh demo/khác
        for p, h in chans.items():
            cfg = dict(old.get(p) or {})        # giữ token API đã có
            if h:
                cfg["handle"] = h
            else:
                cfg.pop("handle", None)
            new[p] = cfg
        b["accounts"] = new
        write_accounts_raw(data)
    if text.strip():
        brand = get_brand(bid)
        path = brand["knowledge_path"].resolve()
        if (BASE_DIR / "knowledge").resolve() not in path.parents or path.suffix != ".md":
            raise HTTPException(400, "Đường dẫn thông tin dự án không hợp lệ")
        if brand["knowledge"] and brand["knowledge"] != text:
            execute("INSERT INTO knowledge_versions(brand_id, content, saved_by, saved_at) VALUES (?,?,?,?)",
                    (bid, brand["knowledge"], who, now_iso()))
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text_safe(path, text)
    if body.spec is not None:
        workflow.save_spec(bid, body.spec, who)
    log("INFO", f"{who} cập nhật dự án {name} (import file)")
    return {"id": bid, "name": name, "created": False, "files": _install_files(body.upload_id, bid, who)}


def _install_files(uid, bid, who):
    if not uid:
        return None
    try:
        return projfiles.install(uid, bid, who)
    except projfiles.ZipError as e:
        raise HTTPException(400, f"Đã lưu thông tin dự án nhưng chưa lưu được tài nguyên: {e}")


# ---------- tài nguyên dự án (từ file zip). Hub chỉ lưu & cho tải, không chạy file nào ----------

@app.get("/api/brands/{bid}/files")
def project_files(request: Request, bid: str):
    check_brand(request, bid)
    files = projfiles.list_files(bid)
    return {"info": projfiles.info(bid), "files": files[:5000], "total": len(files),
            "zip": f"/api/brands/{bid}/files.zip" if projfiles.zip_path(bid) else None}


@app.get("/api/brands/{bid}/files.zip")
def project_files_zip(request: Request, bid: str):
    check_brand(request, bid)
    p = projfiles.zip_path(bid)
    if not p:
        raise HTTPException(404, "Dự án chưa có tài nguyên")
    return FileResponse(p, filename=f"{bid}.zip", media_type="application/zip")


@app.get("/api/brands/{bid}/file")
def project_file(request: Request, bid: str, path: str, text: bool = False):
    """Tải 1 file; text=1: trả nội dung chữ (cho Claude đọc), file nhị phân thì báo cần tải."""
    check_brand(request, bid)
    try:
        if text:
            content, size = projfiles.read_text(bid, path)
            if content is None:
                return {"path": path, "size": size, "binary": True,
                        "note": "File nhị phân (ảnh/video/font...): tải cả gói tài nguyên về máy để dùng."}
            return {"path": path, "size": size, "content": content, "truncated": size > len(content.encode("utf-8"))}
        return FileResponse(projfiles.safe_file(bid, path), filename=path.split("/")[-1])
    except FileNotFoundError:
        raise HTTPException(404, "Không có file này")


@app.patch("/api/projects/{bid}")
def update_project(request: Request, bid: str, body: ProjectIn):
    require_manager(request)
    with _proj_lock:
        data = read_accounts_raw()
        check_brand(request, bid)
        b = next((x for x in data["brands"] if x["id"] == bid), None)
        if not b:
            raise HTTPException(404, "Không có dự án này")
        if body.name is not None:
            name = body.name.strip()[:80]
            if not name:
                raise HTTPException(400, "Nhập tên dự án")
            if any(x is not b and (INTERNAL_MODE or x.get("workspace_id") == b.get("workspace_id"))
                   and (x.get("name") or "").strip().lower() == name.lower() for x in data["brands"]):
                raise HTTPException(400, "Đã có dự án tên này")
            b["name"] = name
        if body.channels is not None:
            old = b.get("accounts") or {}
            new = {}
            for p, h in _clean_channels(body.channels).items():
                cfg = dict(old.get(p) or {})       # giữ token API, demo... đã có
                if h:
                    cfg["handle"] = h
                else:
                    cfg.pop("handle", None)
                new[p] = cfg
            b["accounts"] = new
        write_accounts_raw(data)
    log("INFO", f"{actor(request)} sửa dự án {b['name']}")
    return _proj_out(b)


@app.delete("/api/projects/{bid}")
def hide_project(request: Request, bid: str):
    """Ẩn dự án khỏi danh sách. Dữ liệu (việc, bài, số liệu) vẫn giữ; thêm lại dự án cùng tên là hiện lại."""
    require_manager(request)
    check_brand(request, bid)
    with _proj_lock:
        data = read_accounts_raw()
        b = next((x for x in data["brands"] if x["id"] == bid), None)
        if not b:
            raise HTTPException(404, "Không có dự án này")
        data["brands"].remove(b)
        write_accounts_raw(data)
    log("INFO", f"{actor(request)} ẩn dự án {b.get('name') or bid}")
    return {"ok": True}


def _facts(brand_id, active_only=False):
    rows = query("SELECT * FROM facts WHERE brand_id=? ORDER BY label", (brand_id,))
    today = _today()
    for f in rows:
        f["expired"] = bool(f["valid_to"] and f["valid_to"] < today)
        f["not_started"] = bool(f["valid_from"] and f["valid_from"] > today)
    return [f for f in rows if not f["expired"] and not f["not_started"]] if active_only else rows


@app.get("/api/brands/{brand_id}/knowledge")
def brand_knowledge(request: Request, brand_id: str):
    b = get_brand(brand_id)
    if not b:
        raise HTTPException(404, "Không có dự án này")
    check_brand(request, brand_id)
    return {"brand_id": brand_id, "name": b["name"], "language": b["language"], "knowledge": b["knowledge"],
            "knowledge_file": str(b["knowledge_path"].relative_to(BASE_DIR)).replace("\\", "/"),
            "facts": _facts(brand_id), "members": auth.members(brand_id)}


class KnowledgeIn(BaseModel):
    knowledge: str


@app.put("/api/brands/{brand_id}/knowledge")
def save_knowledge(request: Request, brand_id: str, body: KnowledgeIn):
    """Lưu thông tin & quy tắc dự án (file markdown trong knowledge/). Chỉ quản lý; lưu phiên bản cũ để khôi phục."""
    require_manager(request)
    check_brand(request, brand_id)
    b = get_brand(brand_id)
    if not b:
        raise HTTPException(404, "Không có dự án này")
    path = b["knowledge_path"].resolve()
    if (BASE_DIR / "knowledge").resolve() not in path.parents or path.suffix != ".md":
        raise HTTPException(400, "Chỉ lưu được file .md trong thư mục knowledge/")
    if b["knowledge"] and b["knowledge"] != body.knowledge:
        execute("INSERT INTO knowledge_versions(brand_id, content, saved_by, saved_at) VALUES (?,?,?,?)",
                (brand_id, b["knowledge"], actor(request), now_iso()))
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_safe(path, body.knowledge)
    log("INFO", f"{actor(request)} cập nhật thông tin dự án {brand_id}")
    return brand_knowledge(request, brand_id)


@app.get("/api/brands/{brand_id}/knowledge/versions")
def knowledge_versions(request: Request, brand_id: str):
    check_brand(request, brand_id)
    return query("SELECT id, saved_by, saved_at, length(content) size FROM knowledge_versions WHERE brand_id=? "
                 "ORDER BY id DESC LIMIT 30", (brand_id,))


@app.get("/api/knowledge_versions/{vid}")
def knowledge_version(request: Request, vid: int):
    v = one("SELECT * FROM knowledge_versions WHERE id=?", (vid,))
    if not v:
        raise HTTPException(404)
    check_brand(request, v["brand_id"])
    return v


class FactIn(BaseModel):
    brand_id: Optional[str] = None
    label: Optional[str] = None
    value: Optional[str] = None
    valid_from: Optional[str] = None
    valid_to: Optional[str] = None


@app.post("/api/facts")
def create_fact(request: Request, body: FactIn):
    if is_claude(request):
        raise HTTPException(403, "Claude không được tự chốt thông tin")
    _need_brand(request, body.brand_id)
    if not (body.label or "").strip() or not (body.value or "").strip():
        raise HTTPException(400, "Nhập tên và nội dung")
    _check_range(_check_date(body.valid_from, "valid_from"), _check_date(body.valid_to, "valid_to"))
    fid = execute("INSERT INTO facts(brand_id, label, value, valid_from, valid_to, confirmed_by, created_at) "
                  "VALUES (?,?,?,?,?,?,?)", (body.brand_id, body.label.strip(), body.value.strip(),
                                             _check_date(body.valid_from, "valid_from"),
                                             _check_date(body.valid_to, "valid_to"), actor(request), now_iso()))
    return one("SELECT * FROM facts WHERE id=?", (fid,))


@app.delete("/api/facts/{fid}")
def delete_fact(request: Request, fid: int):
    f = one("SELECT * FROM facts WHERE id=?", (fid,))
    if not f:
        raise HTTPException(404)
    if is_claude(request):
        raise HTTPException(403)
    check_brand(request, f["brand_id"])
    execute("DELETE FROM facts WHERE id=?", (fid,))
    return {"ok": True}


# =====================================================================
# Thành viên
# =====================================================================

class MemberIn(BaseModel):
    name: Optional[str] = None
    skills: Optional[str] = None
    brands: Optional[str] = None
    role: Optional[str] = None
    password: Optional[str] = None
    active: Optional[bool] = None


def _workload(names, brand_id=None):
    today = _today()
    p = [today]
    bf = ""
    if brand_id:
        bf = " AND brand_id=?"
        p.append(brand_id)
    rows = query(f"SELECT assignee, SUM(status!='done') open, SUM(status!='done' AND due_date < ?) late, "
                 f"SUM(status='done') done FROM tasks WHERE {ND}{bf} AND assignee IS NOT NULL GROUP BY assignee", p)
    w = {r["assignee"]: r for r in rows}
    return {n: {"open": (w.get(n) or {}).get("open") or 0, "late": (w.get(n) or {}).get("late") or 0,
                "done": (w.get(n) or {}).get("done") or 0} for n in names}


@app.get("/api/members")
def list_members(request: Request, brand_id: Optional[str] = None, include_inactive: bool = False):
    if brand_id:
        check_brand(request, brand_id)
    rows = auth.members(brand_id, active_only=not include_inactive, wid=None if brand_id else auth.current_ws(request))
    wl = _workload([m["name"] for m in rows], brand_id)
    for m in rows:
        m.update(wl[m["name"]])
    return rows


def _member_data(body, request):
    data = body.model_dump(exclude_unset=True)
    if "role" in data:
        _check_enum(data["role"], ["manager", "staff"], "role")
    if "brands" in data:
        data["brands"] = (data["brands"] or "*").strip() or "*"
    pw = data.pop("password", None)
    if pw is not None:
        if pw and len(pw) < 6:
            raise HTTPException(400, "Mật khẩu tối thiểu 6 ký tự")
        data["password_hash"] = auth.hash_password(pw) if pw else None
    if "active" in data:
        data["active"] = 1 if data["active"] else 0
    return data


@app.post("/api/members")
def create_member(request: Request):
    raise HTTPException(410, "Mời người vào workspace ở Cài đặt → Workspace & thành viên")


# =====================================================================
# Chiến dịch (+ KPI)
# =====================================================================

CAMPAIGN_STATUS = ["active", "paused", "done"]
KPI_METRICS = {"followers_gain": "Follower tăng", "posts": "Số bài đã đăng", "post_views": "Lượt xem các bài",
               "post_engagement": "Tương tác các bài"}


class CampaignIn(BaseModel):
    name: Optional[str] = None
    brand_id: Optional[str] = None
    goal: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    status: Optional[str] = None
    request_id: Optional[int] = None
    kpis: Optional[list] = None        # [{"metric": "posts", "target": 20}]


def _check_kpis(kpis):
    if kpis is None:
        return None
    out = []
    for k in kpis:
        if not isinstance(k, dict) or k.get("metric") not in KPI_METRICS:
            raise HTTPException(400, f"KPI metric chỉ nhận: {', '.join(KPI_METRICS)}")
        try:
            v = float(k.get("target") or 0)
            if not math.isfinite(v) or v < 0:
                raise ValueError
            out.append({"metric": k["metric"], "target": v})
        except (TypeError, ValueError):
            raise HTTPException(400, "KPI target phải là số từ 0 trở lên")
    return json.dumps(out)


def _kpi_progress(c):
    kpis = json.loads(c.get("kpis") or "[]")
    if not kpis:
        return []
    start, end = c.get("start_date"), c.get("end_date")
    today = _today()
    pace = None
    if start and end and end > start:
        total = (date.fromisoformat(end) - date.fromisoformat(start)).days or 1
        pace = max(0.0, min(1.0, (date.fromisoformat(min(today, end)) - date.fromisoformat(start)).days / total))
    posts = query(f"SELECT views, likes, comments, shares, saves FROM contents WHERE campaign_id=? AND {ND} "
                  f"AND status='posted'", (c["id"],))
    out = []
    for k in kpis:
        m, actual = k["metric"], 0.0
        if m == "posts":
            actual = len(posts)
        elif m == "post_views":
            actual = sum(p["views"] or 0 for p in posts)
        elif m == "post_engagement":
            actual = sum((p["likes"] or 0) + (p["comments"] or 0) + (p["shares"] or 0) + (p["saves"] or 0) for p in posts)
        elif m == "followers_gain" and start:
            p = []
            for r in query("SELECT account_key, MIN(day) d0, MAX(day) d1 FROM stats WHERE metric='followers' AND day >= ?"
                           + _acc_filter("account_key", c["brand_id"], p) + " GROUP BY account_key", [start] + p):
                v0 = one("SELECT value FROM stats WHERE account_key=? AND metric='followers' AND day=?", (r["account_key"], r["d0"]))
                v1 = one("SELECT value FROM stats WHERE account_key=? AND metric='followers' AND day=?", (r["account_key"], r["d1"]))
                actual += (v1["value"] or 0) - (v0["value"] or 0)
        pct = actual / k["target"] if k["target"] else 0
        out.append({"metric": m, "label": KPI_METRICS[m], "target": k["target"], "actual": actual,
                    "pct": pct, "pace": pace, "behind": pace is not None and c.get("status") == "active" and pct < pace - 0.1})
    return out


@app.get("/api/campaigns")
def list_campaigns(request: Request, status: Optional[str] = None, brand_id: Optional[str] = None):
    sql = (f"SELECT c.*, (SELECT COUNT(*) FROM tasks t WHERE t.campaign_id=c.id AND t.{ND}) tasks_total, "
           f"(SELECT COUNT(*) FROM tasks t WHERE t.campaign_id=c.id AND t.status='done' AND t.{ND}) tasks_done, "
           f"(SELECT COUNT(*) FROM contents x WHERE x.campaign_id=c.id AND x.status!='cancelled' AND x.{ND}) contents_total, "
           f"(SELECT COUNT(*) FROM contents x WHERE x.campaign_id=c.id AND x.status='posted' AND x.{ND}) contents_posted "
           f"FROM campaigns c WHERE c.{ND}")
    params = []
    if status:
        sql += " AND c.status=?"
        params.append(status)
    sql += _scope(request, brand_id, "c.brand_id", params)
    rows = query(sql + " ORDER BY c.status='done', c.start_date DESC, c.id DESC", params)
    for c in rows:
        c["kpi_progress"] = _kpi_progress(c)
    return rows


@app.post("/api/campaigns")
def create_campaign(request: Request, body: CampaignIn):
    if not (body.name or "").strip():
        raise HTTPException(400, "Thiếu tên chiến dịch")
    body.brand_id = _need_brand(request, body.brand_id or (one("SELECT brand_id FROM requests WHERE id=?", (
        auth.run_request_id(request),)) or {}).get("brand_id"))
    _check_range(_check_date(body.start_date, "start_date"), _check_date(body.end_date, "end_date"))
    cid = execute("INSERT INTO campaigns(name, brand_id, goal, start_date, end_date, status, request_id, kpis, created_at) "
                  "VALUES (?,?,?,?,?,?,?,?,?)",
                  (body.name.strip(), body.brand_id, body.goal, _check_date(body.start_date, "start_date"),
                   _check_date(body.end_date, "end_date"),
                   _check_enum(body.status, CAMPAIGN_STATUS, "status") or "active",
                   _claude_request_id(request, body.request_id), _check_kpis(body.kpis), now_iso()))
    record("campaign", cid, body.brand_id, actor(request), "create", body.name.strip())
    return one("SELECT * FROM campaigns WHERE id=?", (cid,))


@app.patch("/api/campaigns/{cid}")
def update_campaign(request: Request, cid: int, body: CampaignIn):
    old = _get("campaigns", cid, request)
    data = body.model_dump(exclude_unset=True)
    data.pop("brand_id", None)
    data.pop("request_id", None)
    if "start_date" in data:
        data["start_date"] = _check_date(data["start_date"], "start_date")
    if "end_date" in data:
        data["end_date"] = _check_date(data["end_date"], "end_date")
    if "kpis" in data:
        data["kpis"] = _check_kpis(data["kpis"])
    _check_enum(data.get("status"), CAMPAIGN_STATUS, "status")
    _required(data, "name", "status")
    if "start_date" in data or "end_date" in data:
        _check_range(data.get("start_date", old["start_date"]), data.get("end_date", old["end_date"]))
    _update("campaigns", cid, data, stamp=False)
    _log_changes("campaign", old, data, actor(request))
    return one("SELECT * FROM campaigns WHERE id=?", (cid,))


# =====================================================================
# Công việc
# =====================================================================

TASK_STATUS = ["todo", "doing", "review", "done"]
PRIORITY = ["low", "normal", "high"]


class TaskIn(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    campaign_id: Optional[int] = None
    brand_id: Optional[str] = None
    account_key: Optional[str] = None
    assignee: Optional[str] = None
    due_date: Optional[str] = None
    priority: Optional[str] = None
    status: Optional[str] = None
    created_by: Optional[str] = None
    request_id: Optional[int] = None
    content_id: Optional[int] = None
    result: Optional[str] = None
    link: Optional[str] = None
    executor: Optional[str] = None       # ai | human


TASK_SELECT = (f"SELECT t.*, c.name campaign_name, x.title content_title, "
               f"(SELECT COUNT(*) FROM activity a WHERE a.item_type='task' AND a.item_id=t.id AND a.kind='comment') comments_count "
               f"FROM tasks t LEFT JOIN campaigns c ON c.id=t.campaign_id LEFT JOIN contents x ON x.id=t.content_id "
               f"WHERE t.{ND}")


@app.get("/api/tasks")
def list_tasks(request: Request, status: Optional[str] = None, campaign_id: Optional[int] = None,
               assignee: Optional[str] = None, brand_id: Optional[str] = None, overdue: bool = False,
               request_id: Optional[int] = None, content_id: Optional[int] = None,
               due_from: Optional[str] = None, due_to: Optional[str] = None):
    sql, params = TASK_SELECT, []
    for col, v in (("t.status", status), ("t.campaign_id", campaign_id), ("t.assignee", assignee),
                   ("t.request_id", request_id), ("t.content_id", content_id)):
        if v not in (None, ""):
            sql += f" AND {col}=?"
            params.append(v)
    sql += _scope(request, brand_id, "t.brand_id", params)
    if overdue:
        sql += " AND t.status!='done' AND t.due_date < ?"
        params.append(_today())
    if due_from:
        sql += " AND t.due_date >= ?"
        params.append(_check_date(due_from, "due_from"))
    if due_to:
        sql += " AND t.due_date <= ?"
        params.append(_check_date(due_to, "due_to"))
    return _attach_task_steps(query(sql + " ORDER BY t.due_date IS NULL, t.due_date, t.priority='high' DESC, t.id", params))


@app.get("/api/tasks/{tid}")
def get_task(request: Request, tid: int):
    _get("tasks", tid, request)
    return one(TASK_SELECT + " AND t.id=?", (tid,))


@app.post("/api/tasks")
def create_task(request: Request, body: TaskIn):
    if not (body.title or "").strip():
        raise HTTPException(400, "Thiếu tên công việc")
    bid = _infer_brand(request, body)
    ref = _check_refs({"account_key": body.account_key, "campaign_id": body.campaign_id, "content_id": body.content_id}, bid)
    who = actor(request)
    ex = body.executor if body.executor in ("ai", "human") else "human"
    tid = execute(
        "INSERT INTO tasks(title, description, campaign_id, brand_id, account_key, assignee, due_date, priority, "
        "status, created_by, request_id, content_id, result, link, executor, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (body.title.strip(), body.description, ref["campaign_id"], bid, ref["account_key"], body.assignee,
         _check_date(body.due_date, "due_date"), _check_enum(body.priority, PRIORITY, "priority") or "normal",
         _check_enum(body.status, TASK_STATUS, "status") or "todo",
         "claude" if is_claude(request) else (body.created_by or who),
         _claude_request_id(request, body.request_id), ref["content_id"], body.result, body.link, ex, now_iso(), now_iso()))
    record("task", tid, bid, who, "create", body.title.strip())
    return one("SELECT * FROM tasks WHERE id=?", (tid,))


@app.post("/api/tasks/{tid}/run-ai")
def run_ai_task(request: Request, tid: int):
    """Kích hoạt Claude Core tự xử lý task được phân loại executor='ai'."""
    require_manager(request)
    t = _get("tasks", tid, request)
    _no_open_request("task", tid)
    rid = new_request(t["brand_id"], f"Tự động xử lý công việc AI #{tid}: {t['title']}. {t.get('description') or ''}",
                      "item", actor(request), target_type="task", target_id=tid)
    execute("UPDATE tasks SET status=CASE WHEN status='todo' THEN 'doing' ELSE status END, executor='ai', updated_at=? WHERE id=?",
            (now_iso(), tid))
    return {"ok": True, "request_id": rid}


@app.patch("/api/tasks/{tid}")
def update_task(request: Request, tid: int, body: TaskIn):
    old = _get("tasks", tid, request)
    data = body.model_dump(exclude_unset=True)
    for k in ("created_by", "request_id", "brand_id"):
        data.pop(k, None)
    if "due_date" in data:
        data["due_date"] = _check_date(data["due_date"], "due_date")
    _check_enum(data.get("status"), TASK_STATUS, "status")
    _check_enum(data.get("priority"), PRIORITY, "priority")
    if data.get("status") == "done" and is_claude(request):
        raise HTTPException(403, "Claude không tự đánh dấu Xong; hãy chuyển sang 'review' để người duyệt")
    _required(data, "title", "status", "priority")
    _check_refs(data, old["brand_id"], old)
    _update("tasks", tid, data)
    _log_changes("task", old, data, actor(request))
    if data.get("status") == "done" and old["status"] != "done":
        _sync_content_from_tasks(old.get("content_id") if "content_id" not in data else data["content_id"])
    if data.get("result"):
        _sync_flow_work_from_item(
            request, "task", tid, old["brand_id"], data.get("title") or old["title"],
            caption=data.get("result"), notes=data.get("description") or old.get("description") or "",
            content_id=data["content_id"] if "content_id" in data else old.get("content_id"), who=actor(request),
        )
    return get_task(request, tid)


def _sync_content_from_tasks(cid):
    """Mọi việc chuẩn bị của bài đã xong + bài đã có caption → bài tự sang Chờ duyệt."""
    if not cid:
        return
    x = one(f"SELECT * FROM contents WHERE id=? AND {ND}", (cid,))
    if not x or x["status"] not in ("idea", "drafting"):
        return
    if one(f"SELECT id FROM tasks WHERE content_id=? AND {ND} AND status!='done'", (cid,)):
        return
    if (x.get("caption") or "").strip():
        execute("UPDATE contents SET status='review', updated_at=? WHERE id=?", (now_iso(), cid))
        record("content", cid, x["brand_id"], "Tự động", "change", "Các việc chuẩn bị đã xong → bài chuyển sang Chờ duyệt")
    else:
        record("content", cid, x["brand_id"], "Tự động", "change", "Các việc chuẩn bị đã xong, bài còn thiếu caption")


def _sync_tasks_from_content(x, who):
    """Bài đã đăng → các việc chuẩn bị còn mở tự đánh dấu Xong."""
    for t in query(f"SELECT id, status FROM tasks WHERE content_id=? AND {ND} AND status!='done'", (x["id"],)):
        execute("UPDATE tasks SET status='done', updated_at=? WHERE id=?", (now_iso(), t["id"]))
        record("task", t["id"], x["brand_id"], "Tự động", "change", f"Trạng thái: {t['status']} → done (bài đã được {who} đăng)")


# =====================================================================
# Lịch nội dung (+ duyệt, checklist, số liệu từng bài)
# =====================================================================

CONTENT_STATUS = ["idea", "drafting", "review", "changes", "ready", "posted", "cancelled"]
PLACEHOLDER = re.compile(r"\[[^\]\n]{0,60}\]")
RISKY_WORDS = ["nhất", "số 1", "số một", "duy nhất", "100%", "cam kết", "đảm bảo", "chữa khỏi", "tốt hơn mọi",
               "rẻ nhất", "miễn phí 100%"]


class ContentIn(BaseModel):
    title: Optional[str] = None
    brief: Optional[str] = None
    caption: Optional[str] = None
    account_key: Optional[str] = None
    campaign_id: Optional[int] = None
    assignee: Optional[str] = None
    planned_at: Optional[str] = None
    status: Optional[str] = None
    brand_id: Optional[str] = None
    request_id: Optional[int] = None
    post_url: Optional[str] = None
    link: Optional[str] = None
    checklist: Optional[list] = None     # [{"text": "...", "done": false}]
    format: Optional[str] = None         # định dạng bài: video_ngan, carousel, anh... (xem posts.FORMATS)
    hook: Optional[str] = None           # tự đồng bộ vào 2 nút Nội dung / Đăng
    script: Optional[str] = None         # kịch bản video (tự đồng bộ vào nút Nội dung)
    hashtags: Optional[list[str]] = None
    cta: Optional[str] = None


def _warnings(x):
    w = []
    text = (x.get("caption") or "")
    if PLACEHOLDER.search(text):
        w.append("Caption còn chỗ trống [ ] cần điền")
    low = text.lower()
    hits = [k for k in RISKY_WORDS if re.search(r"(?<!\w)" + re.escape(k) + r"(?!\w)", low)]
    if hits:
        w.append("Từ cần kiểm tra theo luật quảng cáo: " + ", ".join(hits))
    cl = json.loads(x.get("checklist") or "[]")
    if cl and not all(i.get("done") for i in cl):
        w.append(f"Checklist chưa xong ({sum(1 for i in cl if i.get('done'))}/{len(cl)})")
    if x.get("status") == "posted" and not x.get("post_url"):
        w.append("Đã đăng nhưng chưa có link bài")
    return w


CONTENT_SELECT = (f"SELECT x.*, c.name campaign_name, "
                  f"(SELECT COUNT(*) FROM tasks t WHERE t.content_id=x.id AND t.{ND}) tasks_total, "
                  f"(SELECT COUNT(*) FROM tasks t WHERE t.content_id=x.id AND t.status='done' AND t.{ND}) tasks_done, "
                  f"(SELECT COUNT(*) FROM activity a WHERE a.item_type='content' AND a.item_id=x.id AND a.kind='comment') comments_count "
                  f"FROM contents x LEFT JOIN campaigns c ON c.id=x.campaign_id WHERE x.{ND}")


def _with_warn(rows):
    for r in rows:
        r["warnings"] = _warnings(r)
    return rows


@app.get("/api/contents")
def list_contents(request: Request, date_from: Optional[str] = None, date_to: Optional[str] = None,
                  status: Optional[str] = None, account_key: Optional[str] = None, campaign_id: Optional[int] = None,
                  brand_id: Optional[str] = None, request_id: Optional[int] = None, assignee: Optional[str] = None):
    sql, params = CONTENT_SELECT, []
    if date_from:
        sql += " AND x.planned_at >= ?"
        params.append(_check_date(date_from, "date_from"))
    if date_to:
        sql += " AND x.planned_at < ?"
        params.append((date.fromisoformat(_check_date(date_to, "date_to")) + timedelta(days=1)).isoformat())
    for col, v in (("x.status", status), ("x.account_key", account_key), ("x.campaign_id", campaign_id),
                   ("x.request_id", request_id), ("x.assignee", assignee)):
        if v not in (None, ""):
            sql += f" AND {col}=?"
            params.append(v)
    sql += _scope(request, brand_id, "x.brand_id", params)
    return _attach_content_steps(_with_warn(query(sql + " ORDER BY x.planned_at IS NULL, x.planned_at, x.id LIMIT 1000", params)))


@app.get("/api/contents/{xid}")
def get_content(request: Request, xid: int):
    _get("contents", xid, request)
    x = _with_warn([one(CONTENT_SELECT + " AND x.id=?", (xid,))])[0]
    x["tasks"] = query(f"SELECT id, title, status, assignee, due_date FROM tasks WHERE content_id=? AND {ND} ORDER BY due_date",
                       (xid,))
    return x


def _check_checklist(cl):
    if cl is None:
        return None
    out = []
    for i in cl:
        if isinstance(i, str):
            i = {"text": i, "done": False}
        if not isinstance(i, dict) or not str(i.get("text", "")).strip():
            raise HTTPException(400, "checklist: mỗi mục cần text")
        out.append({"text": str(i["text"]).strip()[:200], "done": bool(i.get("done"))})
    return json.dumps(out, ensure_ascii=False)


def _fmt(f):
    try:
        return posts_mod.check_format(f)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/contents")
def create_content(request: Request, body: ContentIn):
    if not (body.title or "").strip():
        raise HTTPException(400, "Thiếu tiêu đề nội dung")
    status = _check_enum(body.status, CONTENT_STATUS, "status") or "idea"
    if status in ("ready", "posted"):
        raise HTTPException(400, "Bài mới tạo phải qua bước duyệt trước khi 'Đã duyệt' / 'Đã đăng'")
    bid = _infer_brand(request, body)
    ref = _check_refs({"account_key": body.account_key, "campaign_id": body.campaign_id}, bid)
    xid = execute(
        "INSERT INTO contents(title, brief, caption, brand_id, account_key, campaign_id, assignee, planned_at, status, "
        "post_url, link, checklist, format, request_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (body.title.strip(), body.brief, body.caption, bid, ref["account_key"], ref["campaign_id"], body.assignee,
         _check_dt(body.planned_at), status, body.post_url, body.link, _check_checklist(body.checklist), _fmt(body.format),
         _claude_request_id(request, body.request_id), now_iso(), now_iso()))
    record("content", xid, bid, actor(request), "create", body.title.strip())
    if any(v for v in (body.caption, body.hook, body.script, body.hashtags, body.cta)):
        _sync_flow_work_from_item(
            request, "content", xid, bid, body.title.strip(),
            caption=body.caption, brief=body.brief, hook=body.hook, script=body.script,
            hashtags=body.hashtags, cta=body.cta, fmt=body.format, who=actor(request),
        )
    return get_content(request, xid)


@app.patch("/api/contents/{xid}")
def update_content(request: Request, xid: int, body: ContentIn):
    old = _get("contents", xid, request)
    data = body.model_dump(exclude_unset=True)
    flow_extra = {k: data.pop(k) for k in ("hook", "script", "hashtags", "cta") if k in data}
    for k in ("request_id", "brand_id"):
        data.pop(k, None)
    if "planned_at" in data:
        data["planned_at"] = _check_dt(data["planned_at"])
    if "checklist" in data:
        data["checklist"] = _check_checklist(data["checklist"])
    if "format" in data:
        data["format"] = _fmt(data["format"])
    st = _check_enum(data.get("status"), CONTENT_STATUS, "status")
    who = actor(request)
    merged = {**old, **data}
    if st in ("ready", "posted") and st != old["status"]:
        if is_claude(request):
            raise HTTPException(403, "Claude chỉ được đưa bài tới 'Chờ duyệt'; người duyệt mới chuyển 'Đã duyệt'/'Đã đăng'")
        if st == "ready":
            require_manager(request)
            _check_publishable(merged.get("caption"), merged.get("checklist"), _has_body(_find_flow_work("content", xid)))
            data["approved_by"], data["approved_at"] = who, now_iso()
        if st == "posted":
            if not (merged.get("post_url") or "").strip():
                raise HTTPException(400, "Dán link bài đã đăng trước khi chọn 'Đã đăng'")
            if "caption" in data and PLACEHOLDER.search(data["caption"] or ""):
                raise HTTPException(400, "Caption còn chỗ trống [ ]")
            if not old.get("approved_at"):
                if user(request)["role"] != "manager":
                    raise HTTPException(400, "Bài chưa được duyệt")
                data["approved_by"], data["approved_at"] = who, now_iso()
            data["posted_at"] = learning.default_posted_at(merged)
    # sửa caption sau khi đã duyệt -> phải duyệt lại
    reopened = False
    if old["status"] == "ready" and "caption" in data and (data["caption"] or "") != (old.get("caption") or "") and st in (None, "ready"):
        reopened = True
        data["status"], data["approved_by"], data["approved_at"] = "review", None, None
        record("content", xid, old["brand_id"], who, "change", "Caption bị sửa sau khi duyệt → quay lại Chờ duyệt")
    _required(data, "title", "status")
    if data.get("post_url"):
        data["post_url"] = _check_url(data["post_url"])
    _check_refs(data, old["brand_id"], old)
    _update("contents", xid, data)
    _log_changes("content", old, data, who)
    if "format" in data and data["format"] != old.get("format"):
        posts_mod.set_format("content", xid, data["format"])
    if data.get("status") == "posted" and old["status"] != "posted":
        _sync_tasks_from_content(old, who)
    if flow_extra or ("caption" in data and data.get("caption") is not None) or ("brief" in data and data.get("brief") is not None):
        _sync_flow_work_from_item(
            request, "content", xid, old["brand_id"], data.get("title") or old["title"],
            caption=data.get("caption"), brief=data.get("brief"),
            hook=flow_extra.get("hook"), script=flow_extra.get("script"),
            hashtags=flow_extra.get("hashtags"), cta=flow_extra.get("cta"),
            fmt=data.get("format") or old.get("format"), who=who,
        )
    if reopened or (old["status"] == "ready" and data.get("status") in ("idea", "drafting", "review", "changes")):
        _reopen_work(_find_flow_work("content", xid))
    return get_content(request, xid)


class PostStatsIn(BaseModel):
    metrics: dict[str, float]
    source: str = "manual"


POST_METRICS = ["views", "reach", "likes", "comments", "shares", "saves"]


@app.put("/api/contents/{xid}/stats")
def save_post_stats(request: Request, xid: int, body: PostStatsIn):
    """Số liệu của một bài đã đăng (lượt xem, tương tác...)."""
    old = _get("contents", xid, request)
    vals = {}
    for k, v in _numbers(body.metrics).items():
        k = _norm_metric(k)
        if k in POST_METRICS:
            vals[k] = v
    if not vals:
        raise HTTPException(400, f"Chỉ số nhận: {', '.join(POST_METRICS)}")
    src = _check_enum(body.source, ["manual", "browser", "csv", "api"], "source")
    _update("contents", xid, {**vals, "stats_at": now_iso(), "stats_source": src}, stamp=False)
    # bài đã nối với bài đọc từ kênh: bảng hiệu quả lấy số ở đó, phải sửa cả hai
    execute(f"UPDATE posts SET {', '.join(k + '=?' for k in vals)} WHERE content_id=?", (*vals.values(), xid))
    record("content", xid, old["brand_id"], actor(request), "change",
           "Cập nhật số liệu bài: " + ", ".join(f"{k}={int(v)}" for k, v in vals.items()))
    return get_content(request, xid)


@app.get("/api/posts/performance")
def post_performance(request: Request, brand_id: Optional[str] = None, days: int = 30):
    """Bài đã đăng trong N ngày kèm số liệu & tỉ lệ tương tác, xếp theo tương tác."""
    days = _days(days)
    since = (date.fromisoformat(_today()) - timedelta(days=days - 1)).isoformat()
    p = [since]
    rows = query(f"SELECT id, title, account_key, campaign_id, COALESCE(posted_at, planned_at) planned_at, post_url, format, views, reach, likes, comments, "
                 f"shares, saves, stats_at, stats_source FROM contents WHERE {ND} AND status='posted' "
                 f"AND substr(COALESCE(posted_at, planned_at),1,10) >= ?" + _scope(request, brand_id, "brand_id", p), p)
    for r in rows:
        eng = sum((r[k] or 0) for k in ("likes", "comments", "shares", "saves"))
        r["engagement"] = eng
        base = r["views"] if r["views"] is not None else r["reach"]
        r["engagement_rate"] = eng / base if base else None
        r["hour"] = (r["planned_at"] or "")[11:13]
    with_stats = sorted([r for r in rows if r["stats_at"]], key=lambda r: r["engagement"], reverse=True)
    return {"days": days, "posts": with_stats, "missing_stats": [r for r in rows if not r["stats_at"]]}


# =====================================================================
# Số liệu từng bài & hiệu quả theo định dạng (format)
# =====================================================================

FORMAT_REPORT_TITLE = "Báo cáo format hằng tuần"
FORMAT_REPORT_MARK = "[Báo cáo format]"
FORMAT_REPORT_TEXT = FORMAT_REPORT_MARK + """ Phân tích hiệu quả theo ĐỊNH DẠNG bài của dự án, 7 ngày và 30 ngày qua.
Dùng get_format_performance(days=7) và get_format_performance(days=30) (mỗi format: số bài, lượt xem TB, tương tác TB,
tỉ lệ tương tác, % so kỳ trước; theo từng kênh; bài tốt nhất/kém nhất), thêm get_report(7) để xem follower.
Viết báo cáo markdown NGẮN, dễ đọc cho người không chuyên:
1. Tóm tắt 3 dòng: format nào đang hiệu quả, format nào đang đi xuống.
2. Bảng theo từng kênh: format tốt nhất, format kém nhất, xu hướng (tăng/giảm %).
3. Bài nổi bật và bài kém nhất: vì sao có thể như vậy (giờ đăng, chủ đề, định dạng).
4. ĐỀ XUẤT CỤ THỂ cho tuần tới theo từng kênh: tăng/giảm/giữ format nào, mỗi tuần bao nhiêu bài mỗi format.
Format nào ít hơn 3 bài thì ghi "ít bài, chưa đủ để kết luận". Bài chưa gắn format thì nhắc gắn. Không bịa số.
KHÔNG tạo hay sửa mục nào."""


def _brand_ids(request, brand_id):
    if brand_id:
        check_brand(request, brand_id)
        return [brand_id]
    allowed = auth.allowed_brands(request)
    return [b["id"] for b in load_brands()] if allowed is None else allowed


@app.get("/api/formats")
def format_performance(request: Request, brand_id: Optional[str] = None, days: int = 30):
    """Hiệu quả theo format: tổng hợp + theo từng kênh + so kỳ trước; kèm báo cáo tuần gần nhất của Claude."""
    days = max(1, min(days, 365))
    out = posts_mod.summary(_brand_ids(request, brand_id), days)
    if brand_id:
        s = one("SELECT id, enabled, weekday, time FROM schedules WHERE brand_id=? AND title=?", (brand_id, FORMAT_REPORT_TITLE))
        out["weekly"] = bool(s and s["enabled"])
        out["last_report"] = one("SELECT id, status, result, created_at, updated_at FROM requests WHERE brand_id=? "
                                 "AND kind='report' AND text LIKE ? ORDER BY id DESC LIMIT 1",
                                 (brand_id, FORMAT_REPORT_MARK + "%"))
    return out


@app.get("/api/posts")
def list_posts(request: Request, brand_id: Optional[str] = None, days: int = 30, account_key: Optional[str] = None,
               format: Optional[str] = None):
    """Từng bài đã đăng (từ API, file import, hoặc bài trong lịch có số liệu), mới nhất trước."""
    since = (datetime.now(timezone(timedelta(hours=7))) - timedelta(days=_days(days) - 1)).strftime("%Y-%m-%dT00:00")
    if account_key:
        check_brand(request, _brand_of(account_key))
    rows = posts_mod.rows(_brand_ids(request, brand_id), since, account_key=account_key)
    if format is not None:
        rows = [r for r in rows if (r["format"] or "") == format]
    return rows[:500]


class FormatIn(BaseModel):
    format: Optional[str] = None


@app.patch("/api/posts/{kind}/{item_id}/format")
def set_post_format(request: Request, kind: str, item_id: int, body: FormatIn):
    """Sửa format của một bài (kind = post: bài lấy từ nền tảng/file; content: bài trong lịch)."""
    if kind == "post":
        p = one("SELECT brand_id FROM posts WHERE id=?", (item_id,))
        if not p:
            raise HTTPException(404, "Không có bài này")
        check_brand(request, p["brand_id"])
    elif kind == "content":
        _get("contents", item_id, request)
    else:
        raise HTTPException(400, "kind = post hoặc content")
    try:
        posts_mod.set_format(kind, item_id, body.format)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/posts/import")
async def import_posts(request: Request, account_key: str = Form(...), file: UploadFile = File(...),
                       format: str = Form("")):
    """File CSV/Excel số liệu TỪNG BÀI (vd tải từ TikTok Studio): mỗi dòng 1 bài, có cột link/tiêu đề, ngày đăng,
    lượt xem, thích, bình luận, chia sẻ... Import lại cùng bài sẽ cập nhật số mới."""
    adapters = all_adapters()
    if account_key not in adapters:
        raise HTTPException(400, f"Tài khoản không tồn tại: {account_key}")
    a = adapters[account_key]
    check_brand(request, a.brand["id"])
    name = file.filename or ""
    if not name.lower().endswith((".csv", ".xlsx", ".xlsm", ".txt")):
        raise HTTPException(400, "Chỉ nhận file .csv hoặc .xlsx")
    raw = await file.read()
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(400, "File quá lớn (tối đa 10MB)")
    try:
        fmt = posts_mod.check_format(format) or ("video_ngan" if a.platform == "tiktok" else None)
        r = posts_mod.import_file(raw, name, account_key, a.brand["id"], a.platform, fmt)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(400, f"Không đọc được file: {e}")
    log("INFO", f"{actor(request)} import số liệu từng bài {account_key}: {r['saved']} bài")
    return {"ok": True, **r}


class ChannelPostIn(BaseModel):
    url: str
    published_at: Optional[str] = None
    title: Optional[str] = None
    format: Optional[str] = None
    views: Optional[float] = None
    reach: Optional[float] = None
    likes: Optional[float] = None
    comments: Optional[float] = None
    shares: Optional[float] = None
    saves: Optional[float] = None


class ChannelPostsIn(BaseModel):
    account_key: str
    posts: list[ChannelPostIn] = []
    followers: Optional[float] = None
    source: str = "browser"


@app.post("/api/posts/record")
def record_channel_posts(request: Request, body: ChannelPostsIn):
    """Ghi số liệu nhiều bài của 1 kênh (Claude đọc qua trình duyệt). Cùng link = cập nhật số mới."""
    adapters = all_adapters()
    if body.account_key not in adapters:
        raise HTTPException(400, f"Tài khoản không tồn tại: {body.account_key}")
    a = adapters[body.account_key]
    check_brand(request, a.brand["id"])
    src = _check_enum(body.source, ["manual", "browser", "csv"], "source")
    if len(body.posts) > 60:
        raise HTTPException(400, "Tối đa 60 bài mỗi lần")
    for p in body.posts:            # kiểm tra hết trước, không lưu một nửa rồi mới báo lỗi
        try:
            posts_mod.check_format(p.format)
        except ValueError as e:
            raise HTTPException(400, str(e))
    saved, rejected, notes = 0, [], []
    for p in body.posts:
        url = (p.url or "").strip()
        if not re.match(r"https?://", url):
            notes.append(f"Bỏ 1 bài vì link không bắt đầu bằng http(s): {url[:80] or '(trống)'}")
            continue
        d = p.model_dump()
        for m in posts_mod.METRICS:
            d[m] = posts_mod._fin(d.get(m))
        d["url"] = url
        d["ext_id"] = posts_mod._norm_url(url) or url
        d["published_at"] = posts_mod._date(p.published_at) if p.published_at else None
        d["format"] = posts_mod.check_format(p.format)
        if d["published_at"] and d["published_at"][:10] > _today():
            notes.append(f"{url}: ngày đăng ở tương lai nên đã bỏ ngày")
            d["published_at"] = None
        # Chốt chặn số vô lý: thích/bình luận/chia sẻ/lưu không thể lớn hơn lượt xem -> bỏ (thường do đọc nhầm số
        # của bài khác trên trang, vd Facebook tải sẵn reel kế tiếp).
        for m in posts_mod.over_views(d):
            rejected.append(f"{url}: {m}={d[m]:g} > views={d['views']:g}")
            d[m] = None
        if posts_mod.upsert(body.account_key, a.brand["id"], a.platform, d, src):
            saved += 1
            if not (one("SELECT published_at p FROM posts WHERE account_key=? AND (ext_id=? OR url=?) ORDER BY id DESC",
                        (body.account_key, d["ext_id"], url)) or {}).get("p"):
                notes.append(f"{url}: chưa có ngày đăng nên chưa hiện trong bảng, gửi lại kèm published_at")
    if posts_mod._fin(body.followers) is not None:
        save_stat(body.account_key, _today(), "followers", body.followers, src)
    # Ảnh chụp theo ngày cho biểu đồ: tổng lượt xem các bài của kênh (số cộng dồn)
    tv = one("SELECT SUM(views) v, COUNT(views) n FROM posts WHERE account_key=?", (body.account_key,))
    if tv and tv["n"]:
        save_stat(body.account_key, _today(), "views_total", tv["v"] or 0, src)
    if src == "browser":
        browser_collect.mark_saved(a.brand["id"], body.account_key)
    log("INFO", f"{actor(request)} ghi số liệu {saved} bài kênh {body.account_key} (nguồn: {src})")
    if rejected:
        log("WARN", f"Bỏ số vô lý khi ghi {body.account_key}: " + "; ".join(rejected)[:500])
    return {"ok": True, "saved": saved, "followers": body.followers,
            "rejected": ["Số lớn hơn lượt xem nên đã bỏ (có thể đọc nhầm số của bài khác), kiểm tra lại: "
                                      + x for x in rejected] + notes}


# ---- Claude đọc số liệu bằng trình duyệt ----

def _bc_view(bid):
    st = browser_collect.status(bid)
    return {"brand_id": bid, "channels": browser_collect.channels(bid), "busy": browser_collect.is_busy(bid),
**st}


@app.get("/api/browser-collect")
def browser_collect_info(request: Request, brand_id: str = ""):
    brands = [b["id"] for b in load_brands() if not brand_id or b["id"] == brand_id]
    allowed = auth.allowed_brands(request)
    brands = [b for b in brands if allowed is None or b in allowed]
    return {"settings": browser_collect.settings(), "missing": browser_collect.ready(), "busy_detect": browser_collect._pick_lock.locked(),
            "brands": [_bc_view(b) for b in brands]}


class BrowserCollectSettingsIn(BaseModel):
    enabled: Optional[bool] = None
    start: Optional[int] = None
    end: Optional[int] = None


@app.put("/api/browser-collect")
def browser_collect_settings(request: Request, body: BrowserCollectSettingsIn):
    if is_claude(request):
        raise HTTPException(403)
    require_admin(request)
    try:
        s = browser_collect.save_settings(body.enabled, body.start, body.end)
    except ValueError as e:
        raise HTTPException(400, str(e))
    log("INFO", f"{actor(request)} đổi cài đặt Claude đọc số liệu: {'bật' if s['enabled'] else 'tắt'} {s['start']}h-{s['end']}h, "
                f"trình duyệt {s['device_name'] or s['device_id'] or '(chưa chọn)'}")
    return s


class BrowserCollectRunIn(BaseModel):
    brand_id: str = ""
    history_days: int = 0        # >0: lấy thêm số theo ngày N ngày trước (chậm hơn, làm 1 lần)


@app.post("/api/browser-collect/run")
def browser_collect_run(request: Request, body: BrowserCollectRunIn):
    if is_claude(request):
        raise HTTPException(403, "Claude không tự chạy lượt cập nhật")
    miss = browser_collect.ready()
    if miss:
        raise HTTPException(400, "Chưa chạy được: " + "; ".join(miss))
    if body.brand_id:
        check_brand(request, body.brand_id)
        bids = [body.brand_id]
    else:
        allowed = auth.allowed_brands(request)
        bids = [b["id"] for b in load_brands() if allowed is None or b["id"] in allowed]
    hd = max(0, min(365, body.history_days or 0))
    if not bids:
        raise HTTPException(400, "Chưa có dự án nào")
    bids = [b for b in bids if b in accounts.internal_brand_ids()]
    if not bids:
        raise HTTPException(403, "Đồng bộ số liệu tự động đang được nâng cấp, sắp mở cho workspace của bạn")
    added = browser_collect.enqueue(bids, actor(request), hd or None)
    if not added:
        if any(browser_collect.is_busy(b) for b in bids):
            raise HTTPException(409, "Claude đang cập nhật số liệu, đợi lượt này xong")
        raise HTTPException(400, "Không có kênh nào cần đọc bằng trình duyệt")
    return {"ok": True, "brands": added}


@app.get("/api/browser-collect/ping")
def browser_collect_ping(request: Request, n: str = ""):
    """Chrome mở địa chỉ này khi hub dò xem Chrome nào là của máy chủ (không cần đăng nhập)."""
    r = browser_collect.ping(n[:40], request.client.host if request.client else "")
    return HTMLResponse(f"<!doctype html><title>SocialHub</title><p>SOCIALHUB_{r or 'UNKNOWN'}</p>")


@app.post("/api/browser-collect/detect")
def browser_collect_detect(request: Request):
    """Nhận diện lại Chrome của máy chủ (khi đổi máy/cài lại Chrome). Thường hub tự làm, không cần bấm."""
    if is_claude(request):
        raise HTTPException(403)
    require_admin(request)
    try:
        r = browser_collect.detect_local()
    except Exception as e:
        raise HTTPException(400, str(e))
    if r["found"]:
        log("INFO", f"{actor(request)} nhận diện Chrome máy chủ: {r['found']['name']}")
    return {"found": r["found"], "settings": browser_collect.settings()}


class BrandOnlyIn(BaseModel):
    brand_id: str
    enabled: Optional[bool] = None


@app.post("/api/formats/report")
def format_report_now(request: Request, body: BrandOnlyIn):
    if is_claude(request):
        raise HTTPException(403, "Claude không tự tạo yêu cầu")
    check_brand(request, body.brand_id)
    if one("SELECT id FROM requests WHERE brand_id=? AND kind='report' AND text LIKE ? AND status IN ('pending','processing')",
           (body.brand_id, FORMAT_REPORT_MARK + "%")):
        raise HTTPException(409, "Claude đang viết báo cáo format cho dự án này")
    rid = new_request(body.brand_id, FORMAT_REPORT_TEXT, "report", actor(request))
    return {"ok": True, "request_id": rid}


@app.put("/api/formats/weekly")
def format_report_weekly(request: Request, body: BrandOnlyIn):
    """Bật/tắt: Claude tự viết báo cáo format mỗi thứ Hai 08:00."""
    if is_claude(request):
        raise HTTPException(403)
    check_brand(request, body.brand_id)
    s = one("SELECT id FROM schedules WHERE brand_id=? AND title=?", (body.brand_id, FORMAT_REPORT_TITLE))
    on = 1 if body.enabled else 0
    if s:
        execute("UPDATE schedules SET enabled=?, text=?, armed_at=? WHERE id=?", (on, FORMAT_REPORT_TEXT, now_iso(), s["id"]))
    elif on:
        execute("INSERT INTO schedules(brand_id, title, text, kind, freq, weekday, time, enabled, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)", (body.brand_id, FORMAT_REPORT_TITLE, FORMAT_REPORT_TEXT, "report",
                                               "weekly", 0, "08:00", 1, now_iso()))
    log("INFO", f"{actor(request)} {'bật' if on else 'tắt'} báo cáo format hằng tuần cho {body.brand_id}")
    return {"ok": True, "weekly": bool(on)}


# =====================================================================
# Bình luận & lịch sử
# =====================================================================

class CommentIn(BaseModel):
    item_type: str
    item_id: int
    text: Optional[str] = ""
    link: Optional[str] = None


ITEM_TABLE = {"task": "tasks", "content": "contents", "campaign": "campaigns"}


@app.get("/api/activity")
def list_activity(request: Request, item_type: str, item_id: int):
    if item_type in ITEM_TABLE:
        _get(ITEM_TABLE[item_type], item_id, request, include_deleted=True)
    elif item_type == "work":
        _work_get(request, item_id)
    elif item_type == "request":
        r = one("SELECT brand_id FROM requests WHERE id=?", (item_id,))
        if not r:
            raise HTTPException(404)
        check_brand(request, r["brand_id"])
    else:
        raise HTTPException(400, "item_type không hợp lệ")
    return query("SELECT * FROM activity WHERE item_type=? AND item_id=? ORDER BY id", (item_type, item_id))


@app.post("/api/activity")
def add_comment(request: Request, body: CommentIn):
    if body.item_type not in ITEM_TABLE:
        raise HTTPException(400, "item_type: task, content, campaign")
    it = _get(ITEM_TABLE[body.item_type], body.item_id, request)
    if not (body.text or "").strip() and not body.link:
        raise HTTPException(400, "Nhập nội dung hoặc link")
    record(body.item_type, body.item_id, it.get("brand_id"), actor(request), "comment",
           (body.text or "").strip()[:4000], (body.link or "").strip() or None)
    if body.link and body.item_type == "task" and not it.get("link"):
        execute("UPDATE tasks SET link=? WHERE id=?", (body.link.strip(), body.item_id))
    return list_activity(request, body.item_type, body.item_id)


# =====================================================================
# Xóa mềm & thùng rác
# =====================================================================

def _soft_delete(request, kind, item_id):
    table = ITEM_TABLE[kind]
    it = _get(table, item_id, request)
    if is_claude(request):
        rid = auth.run_request_id(request)
        if not it.get("request_id") or (rid and it["request_id"] != rid):
            raise HTTPException(403, "Claude chỉ được bỏ các mục do chính yêu cầu này tạo")
    execute(f"UPDATE {table} SET deleted_at=?, deleted_by=? WHERE id=?", (now_iso(), actor(request), item_id))
    record(kind, item_id, it.get("brand_id"), actor(request), "delete", "Chuyển vào thùng rác")
    return {"ok": True, "trash": True}


@app.delete("/api/tasks/{tid}")
def delete_task(request: Request, tid: int):
    return _soft_delete(request, "task", tid)


@app.delete("/api/contents/{xid}")
def delete_content(request: Request, xid: int):
    return _soft_delete(request, "content", xid)


@app.delete("/api/campaigns/{cid}")
def delete_campaign(request: Request, cid: int):
    return _soft_delete(request, "campaign", cid)


@app.get("/api/trash")
def trash(request: Request, brand_id: Optional[str] = None):
    out = []
    for kind, table, title in (("task", "tasks", "title"), ("content", "contents", "title"), ("campaign", "campaigns", "name")):
        p = []
        for r in query(f"SELECT id, {title} title, brand_id, deleted_at, deleted_by FROM {table} WHERE deleted_at IS NOT NULL"
                       + _scope(request, brand_id, "brand_id", p) + " ORDER BY deleted_at DESC", p):
            r["kind"] = kind
            out.append(r)
    return sorted(out, key=lambda r: r["deleted_at"], reverse=True)


@app.post("/api/trash/{kind}/{item_id}/restore")
def restore_item(request: Request, kind: str, item_id: int):
    if kind not in ITEM_TABLE:
        raise HTTPException(404)
    it = _get(ITEM_TABLE[kind], item_id, request, include_deleted=True)
    execute(f"UPDATE {ITEM_TABLE[kind]} SET deleted_at=NULL, deleted_by=NULL WHERE id=?", (item_id,))
    record(kind, item_id, it.get("brand_id"), actor(request), "restore", "Khôi phục từ thùng rác")
    return {"ok": True}


@app.delete("/api/trash/{kind}/{item_id}")
def purge_item(request: Request, kind: str, item_id: int):
    require_manager(request)
    if kind not in ITEM_TABLE:
        raise HTTPException(404)
    _get(ITEM_TABLE[kind], item_id, request, include_deleted=True)
    execute(f"DELETE FROM {ITEM_TABLE[kind]} WHERE id=? AND deleted_at IS NOT NULL", (item_id,))
    return {"ok": True}


def purge_old_trash():
    before = (datetime.now(timezone.utc) - timedelta(days=TRASH_DAYS)).isoformat()
    n = 0
    for table in ITEM_TABLE.values():
        n += len(query(f"SELECT id FROM {table} WHERE deleted_at IS NOT NULL AND deleted_at < ?", (before,)))
        execute(f"DELETE FROM {table} WHERE deleted_at IS NOT NULL AND deleted_at < ?", (before,))
    if n:
        log("INFO", f"Dọn thùng rác: xóa hẳn {n} mục quá {TRASH_DAYS} ngày")


# =====================================================================
# Yêu cầu cho Claude
# =====================================================================

REQUEST_STATUS = ["pending", "processing", "need_info", "awaiting_confirm", "done", "error"]
REQUEST_KINDS = ["plan", "item", "followup", "report", "free", "video"]


class RequestIn(BaseModel):
    brand_id: Optional[str] = None
    text: Optional[str] = None
    kind: Optional[str] = None
    target_type: Optional[str] = None
    target_id: Optional[int] = None
    parent_id: Optional[int] = None
    preview: Optional[bool] = None
    status: Optional[str] = None
    result: Optional[str] = None


def _req_media(root, target_type=None, target_id=None):
    """Lấy danh sách video/giọng đọc ĐÃ TẠO XONG gắn với yêu cầu (hoặc bài/việc thuộc yêu cầu)."""
    media.ensure_schema()
    cids = [x["id"] for x in query(f"SELECT id FROM contents WHERE request_id=? AND {ND}", (root,))]
    tids = [x["id"] for x in query(f"SELECT id FROM tasks WHERE request_id=? AND {ND}", (root,))]
    if target_type == "content" and target_id and target_id not in cids:
        cids.append(target_id)
    if target_type == "task" and target_id and target_id not in tids:
        tids.append(target_id)
    conds, params = ["request_id=?"], [root]
    if cids:
        conds.append(f"content_id IN ({','.join('?' * len(cids))})")
        params.extend(cids)
    if tids:
        conds.append(f"task_id IN ({','.join('?' * len(tids))})")
        params.extend(tids)
    jobs = query(f"SELECT id, kind, title, content_id, task_id, versions FROM media_jobs WHERE {' OR '.join(conds)} ORDER BY id DESC LIMIT 20", params)
    out, seen = [], set()
    for j in jobs:
        vs = json.loads(j["versions"] or "[]")
        if not vs:
            continue
        last = vs[-1]
        aid = last.get("asset_id")
        if not aid or aid in seen:
            continue
        a = one("SELECT * FROM media_assets WHERE id=?", (aid,))
        if not a:
            continue
        p = media.asset_path(a)
        if not p or not p.exists():
            continue
        seen.add(aid)
        out.append({
            "asset_id": aid,
            "job_id": j["id"],
            "kind": j["kind"],
            "title": j["title"],
            "filename": a["filename"],
            "mime": a["mime"],
            "content_id": j["content_id"],
            "task_id": j["task_id"],
            "url": f"/api/media/assets/{aid}",
            "download_url": f"/api/media/assets/{aid}?download=1",
            "created_at": last.get("created_at") or a["created_at"],
        })
    return out


def _req_counts(rows):
    for r in rows:
        root = r["id"]
        for t in ("tasks", "contents", "campaigns"):
            r[t + "_count"] = one(f"SELECT COUNT(*) n FROM {t} WHERE request_id=? AND {ND}", (root,))["n"]
        r["first_planned"] = (one(f"SELECT MIN(d) d FROM (SELECT MIN(planned_at) d FROM contents WHERE request_id=? AND {ND} "
                                  f"UNION SELECT MIN(due_date) FROM tasks WHERE request_id=? AND {ND})",
                                  (root, root)) or {}).get("d")
        g = lambda sql: one(sql, (root,))["n"]
        r["tasks_done"] = g(f"SELECT COUNT(*) n FROM tasks WHERE request_id=? AND {ND} AND status='done'")
        r["contents_done"] = g(f"SELECT COUNT(*) n FROM contents WHERE request_id=? AND {ND} AND status IN ('posted','cancelled')")
        r["contents_ready"] = g(f"SELECT COUNT(*) n FROM contents WHERE request_id=? AND {ND} AND status IN ('ready','posted','cancelled')")
        total = r["tasks_count"] + r["contents_count"]
        r["progress"] = round((r["tasks_done"] + r["contents_done"]) / total, 2) if total else None
        r["followups"] = query("SELECT id, text, status, result, requested_by, created_at, cost_usd, qa FROM requests "
                               "WHERE parent_id=? ORDER BY id", (root,))
        if r.get("target_type") and r.get("target_id"):
            table = ITEM_TABLE.get(r["target_type"])
            t = table and one(f"SELECT * FROM {table} WHERE id=?", (r["target_id"],))
            r["target_title"] = t and (t.get("title") or t.get("name"))
        r["media"] = _req_media(root, r.get("target_type"), r.get("target_id"))
        created = []
        for c in query(f"SELECT id, title, status, planned_at FROM contents WHERE request_id=? AND {ND} ORDER BY id DESC LIMIT 10", (root,)):
            created.append({"type": "content", **c})
        for t in query(f"SELECT id, title, status, due_date FROM tasks WHERE request_id=? AND {ND} ORDER BY id DESC LIMIT 10", (root,)):
            created.append({"type": "task", **t})
        r["created_items"] = created[:12]
    return rows


@app.get("/api/requests")
def list_requests(request: Request, brand_id: Optional[str] = None, status: Optional[str] = None,
                  kind: Optional[str] = None, limit: int = 50, include_children: bool = False):
    sql, params = "SELECT * FROM requests WHERE 1=1", []
    if not include_children:
        sql += " AND parent_id IS NULL"
    for col, v in (("status", status), ("kind", kind)):
        if v:
            sql += f" AND {col}=?"
            params.append(v)
    sql += _scope(request, brand_id, "brand_id", params)
    return {"claude_ready": bool(claude_runner.claude_path()), "limit_today": claude_runner.daily_status(),
            "requests": _req_counts(query(sql + " ORDER BY id DESC LIMIT ?", params + [limit]))}


@app.get("/api/requests/{rid}")
def get_request(request: Request, rid: int):
    r = one("SELECT * FROM requests WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404)
    check_brand(request, r["brand_id"])
    return _req_counts([r])[0]


def new_request(brand_id, text, kind="plan", who="?", target_type=None, target_id=None, parent_id=None,
                preview=False, schedule_id=None):
    rid = execute("INSERT INTO requests(brand_id, text, status, kind, target_type, target_id, parent_id, requested_by, "
                  "preview, schedule_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                  (brand_id, text[:5000], "pending", kind, target_type, target_id, parent_id, who,
                   1 if preview else 0, schedule_id, now_iso(), now_iso()))
    log("INFO", f"Yêu cầu mới #{rid} ({brand_id}, {kind}) từ {who}: {text[:80]}")
    claude_runner.enqueue(rid)
    return rid


@app.post("/api/requests")
def create_request(request: Request, body: RequestIn):
    if is_claude(request):
        raise HTTPException(403, "Claude không tự tạo yêu cầu")
    text = (body.text or "").strip()
    kind = _check_enum(body.kind or "plan", REQUEST_KINDS, "kind")
    parent = None
    if body.parent_id:
        parent = one("SELECT * FROM requests WHERE id=?", (body.parent_id,))
        if not parent:
            raise HTTPException(404, "Không có yêu cầu gốc")
        while parent["parent_id"]:
            parent = one("SELECT * FROM requests WHERE id=?", (parent["parent_id"],))
        kind = "followup"
        body.brand_id = parent["brand_id"]
    if kind == "item":
        if body.target_type not in ("task", "content") or not body.target_id:
            raise HTTPException(400, "Thiếu việc/bài cần Claude làm")
        it = _get(ITEM_TABLE[body.target_type], body.target_id, request)
        body.brand_id = it["brand_id"]
        _no_open_request(body.target_type, body.target_id)
        text = text or "Làm việc này theo brief."
    if not text:
        raise HTTPException(400, "Nhập nội dung yêu cầu")
    if not get_brand(body.brand_id or ""):
        raise HTTPException(400, "Chọn dự án")
    check_brand(request, body.brand_id)
    if body.brand_id not in accounts.internal_brand_ids():
        raise HTTPException(403, "Tính năng giao việc cho Claude đang được nâng cấp, sắp mở cho workspace của bạn")
    if parent and one("SELECT id FROM requests WHERE (id=? OR parent_id=?) AND status IN ('pending','processing')",
                      (parent["id"], parent["id"])):
        raise HTTPException(400, "Yêu cầu này đang được xử lý, đợi xong rồi gửi góp ý tiếp")
    if parent and one("SELECT id FROM requests WHERE (id=? OR parent_id=?) AND status IN ('need_info','awaiting_confirm')", (parent["id"], parent["id"])):
        raise HTTPException(400, "Claude đang chờ bạn bổ sung thông tin hoặc xác nhận phương án cho yêu cầu này trước")
    rid = new_request(body.brand_id, text, kind, actor(request), body.target_type, body.target_id,
                      parent and parent["id"], bool(body.preview))
    return get_request(request, rid)


@app.patch("/api/requests/{rid}")
def update_request(request: Request, rid: int, body: RequestIn):
    """Claude gọi (qua finish_request) để ghi kết quả."""
    if not is_claude(request):
        raise HTTPException(403, "Chỉ Claude ghi kết quả yêu cầu")
    r = one("SELECT * FROM requests WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404)
    check_brand(request, r["brand_id"])
    run_root = auth.run_request_id(request)
    if run_root and run_root not in (r["id"], r["parent_id"]):
        raise HTTPException(403, "Claude chỉ cập nhật yêu cầu đang xử lý")
    data = {k: v for k, v in body.model_dump(exclude_unset=True).items() if k in ("status", "result")}
    _check_enum(data.get("status"), REQUEST_STATUS, "status")
    if data.get("status") == "need_info":
        if not (data.get("result") or "").strip():
            raise HTTPException(400, "Ghi rõ câu hỏi cần người yêu cầu bổ sung")
        if len(json.loads(r.get("qa") or "[]")) >= 3:
            raise HTTPException(400, "Đã hỏi bổ sung 3 lần; hãy tự giả định hợp lý, ghi rõ giả định và làm tiếp")
        log("INFO", f"Yêu cầu #{rid}: Claude cần {r['requested_by'] or 'người yêu cầu'} bổ sung thông tin")
    elif data.get("status") == "awaiting_confirm":
        if not (data.get("result") or "").strip():
            raise HTTPException(400, "Ghi rõ phiếu đề xuất sản xuất để nhân viên xác nhận")
        log("INFO", f"Yêu cầu #{rid}: Claude đã gửi phiếu đề xuất sản xuất, chờ {r['requested_by'] or 'nhân viên'} xác nhận")
    _required(data, "status")
    if data.get("status") == "done" and not (data.get("result") or r["result"] or "").strip():
        raise HTTPException(400, "Ghi tóm tắt kết quả (result) trước khi báo xong")
    _update("requests", rid, data)
    return get_request(request, rid)


class AnswerIn(BaseModel):
    text: str


class ConfirmIn(BaseModel):
    note: str = ""
    voice_id: str = ""
    voice_label: str = ""


@app.post("/api/requests/upload-source")
async def upload_request_source_video(request: Request, file: UploadFile = File(...)):
    """Nhân viên đính kèm video có sẵn cần edit; tự soi chuẩn kỹ thuật (ffprobe) trả về ngay."""
    require_manager(request)
    data = await file.read()
    try:
        info = media.save_source_video(data, file.filename or "source.mp4")
    except media.MediaError as e:
        raise HTTPException(400, str(e))
    log("INFO", f"{actor(request)} đính kèm video nguồn '{info['filename']}' ({info['standards']['summary']})")
    return info


class InspectVideoIn(BaseModel):
    local_path: str


@app.post("/api/media/inspect")
def inspect_local_video(request: Request, body: InspectVideoIn):
    """MCP inspect_video: kiểm tra độ phân giải, tỷ lệ, FPS, âm thanh, thời lượng của video nguồn."""
    if not is_claude(request):          # nhận đường dẫn file trên máy chủ: chỉ Claude dùng, nhân viên thì tải file lên
        raise HTTPException(403, "Chỉ Claude trên máy chủ dùng được")
    try:
        return media.inspect_video_file(body.local_path)
    except media.MediaError as e:
        raise HTTPException(400, str(e))


@app.post("/api/requests/{rid}/confirm")
def confirm_request_proposal(request: Request, rid: int, body: ConfirmIn):
    """Nhân viên bấm Xác nhận phiếu đề xuất sản xuất -> Claude tiến hành chạy tạo/edit video thật."""
    if is_claude(request):
        raise HTTPException(403)
    r = one("SELECT * FROM requests WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404)
    check_brand(request, r["brand_id"])
    if r["status"] != "awaiting_confirm":
        raise HTTPException(400, "Yêu cầu này không ở trạng thái chờ xác nhận sản xuất")
    note = (body.note or "").strip()[:2000]
    voice_str = (body.voice_label or body.voice_id or "").strip()
    qa = json.loads(r.get("qa") or "[]")
    parts = ["[ĐÃ XÁC NHẬN SẢN XUẤT]"]
    if voice_str:
        parts.append(f"Giọng đọc đã chọn: {voice_str} (voice_id={body.voice_id})")
    parts.append(f"Ghi chú thêm: {note}" if note else "Tiến hành sản xuất theo đúng phương án đề xuất ở trên.")
    ans = " — ".join(parts)
    qa.append({"q": r["result"] or "", "a": ans, "by": actor(request), "at": now_iso(), "confirmed": True})
    execute("UPDATE requests SET qa=?, status='pending', result=NULL, updated_at=? WHERE id=?",
            (json.dumps(qa, ensure_ascii=False), now_iso(), rid))
    log("INFO", f"Yêu cầu #{rid}: {actor(request)} đã xác nhận phương án sản xuất -> bắt đầu chạy")
    claude_runner.enqueue(rid)
    return get_request(request, r["parent_id"] or rid)


@app.post("/api/requests/{rid}/answer")
def answer_request(request: Request, rid: int, body: AnswerIn):
    """Người yêu cầu trả lời câu hỏi bổ sung (need_info) hoặc góp ý chỉnh sửa phương án (awaiting_confirm) → Claude làm tiếp."""
    if is_claude(request):
        raise HTTPException(403)
    r = one("SELECT * FROM requests WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404)
    check_brand(request, r["brand_id"])
    if r["status"] not in ("need_info", "awaiting_confirm"):
        raise HTTPException(400, "Yêu cầu này không chờ bổ sung hoặc chỉnh sửa phương án")
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(400, "Nhập nội dung phản hồi")
    qa = json.loads(r.get("qa") or "[]")
    prefix = "[CHỈNH SỬA PHƯƠNG ÁN — CHƯA XÁC NHẬN] " if r["status"] == "awaiting_confirm" else ""
    qa.append({"q": r["result"] or "", "a": (prefix + text)[:3000], "by": actor(request), "at": now_iso(), "confirmed": False})
    execute("UPDATE requests SET qa=?, status='pending', result=NULL, updated_at=? WHERE id=?",
            (json.dumps(qa, ensure_ascii=False), now_iso(), rid))
    log("INFO", f"Yêu cầu #{rid}: {actor(request)} đã gửi {'chỉnh sửa phương án' if prefix else 'thông tin bổ sung'}")
    claude_runner.enqueue(rid)
    return get_request(request, r["parent_id"] or rid)


@app.post("/api/requests/{rid}/retry")
def retry_request(request: Request, rid: int):
    r = one("SELECT * FROM requests WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404)
    check_brand(request, r["brand_id"])
    if r["status"] not in ("error", "pending"):
        raise HTTPException(400, "Chỉ thử lại yêu cầu bị lỗi/đang chờ. Muốn sửa kết quả, hãy gửi góp ý.")
    execute("UPDATE requests SET status='pending', result=NULL, updated_at=? WHERE id=?", (now_iso(), rid))
    claude_runner.enqueue(rid)
    return get_request(request, rid)


@app.post("/api/requests/{rid}/apply")
def apply_preview(request: Request, rid: int):
    """Áp dụng kế hoạch Claude đã đề xuất ở chế độ xem trước."""
    r = one("SELECT * FROM requests WHERE id=?", (rid,))
    if not r or not r["preview"] or r["status"] != "done":
        raise HTTPException(400, "Chỉ áp dụng được kế hoạch xem trước đã xong")
    check_brand(request, r["brand_id"])
    if not execute_count("UPDATE requests SET preview=2, updated_at=? WHERE id=? AND preview=1", (now_iso(), rid)):
        raise HTTPException(409, "Kế hoạch này đã được áp dụng rồi")
    new_request(r["brand_id"], "Áp dụng đúng kế hoạch đã đề xuất ở trên: tạo các chiến dịch/việc/bài như đề xuất.",
                "followup", actor(request), parent_id=rid)
    return get_request(request, rid)


@app.post("/api/requests/{rid}/undo")
def undo_request(request: Request, rid: int):
    """Hoàn tác: chuyển vào thùng rác mọi mục yêu cầu này tạo mà chưa ai bắt đầu làm."""
    r = one("SELECT * FROM requests WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404)
    check_brand(request, r["brand_id"])
    if one("SELECT id FROM requests WHERE (id=? OR parent_id=?) AND status='processing'", (rid, rid)):
        raise HTTPException(400, "Claude đang xử lý, đợi xong rồi hoàn tác")
    who, now, n, kept = actor(request), now_iso(), 0, 0
    for kind, table, open_states in (("task", "tasks", ("todo",)), ("content", "contents", ("idea", "drafting", "review", "changes"))):
        for it in query(f"SELECT id, status, brand_id FROM {table} WHERE request_id=? AND {ND}", (rid,)):
            if it["status"] in open_states:
                execute(f"UPDATE {table} SET deleted_at=?, deleted_by=? WHERE id=?", (now, who, it["id"]))
                record(kind, it["id"], it["brand_id"], who, "delete", f"Hoàn tác yêu cầu #{rid}")
                n += 1
            else:
                kept += 1
    for c in query(f"SELECT id FROM campaigns WHERE request_id=? AND {ND}", (rid,)):
        if not one(f"SELECT id FROM tasks WHERE campaign_id=? AND {ND} UNION SELECT id FROM contents WHERE campaign_id=? AND {ND}",
                   (c["id"], c["id"])):
            execute("UPDATE campaigns SET deleted_at=?, deleted_by=? WHERE id=?", (now, who, c["id"]))
            n += 1
    log("INFO", f"{who} hoàn tác yêu cầu #{rid}: {n} mục vào thùng rác, giữ {kept} mục đã bắt đầu")
    return {"ok": True, "trashed": n, "kept": kept}


@app.delete("/api/requests/{rid}")
def delete_request(request: Request, rid: int):
    r = one("SELECT * FROM requests WHERE id=?", (rid,))
    if not r:
        return {"ok": True}
    check_brand(request, r["brand_id"])
    if one("SELECT id FROM requests WHERE (id=? OR parent_id=?) AND status='processing'", (rid, rid)):
        raise HTTPException(400, "Claude đang xử lý, đợi xong rồi xóa")
    for t in ("tasks", "contents", "campaigns"):
        execute(f"UPDATE {t} SET request_id=NULL WHERE request_id=?", (rid,))
    execute("DELETE FROM requests WHERE id=? OR parent_id=?", (rid, rid))
    return {"ok": True}


# ---- mẫu yêu cầu ----

class TemplateIn(BaseModel):
    brand_id: Optional[str] = None
    title: str
    text: str
    kind: str = "plan"


@app.get("/api/templates")
def list_templates(request: Request, brand_id: Optional[str] = None):
    if brand_id:
        check_brand(request, brand_id)
    return query("SELECT * FROM templates WHERE brand_id IS NULL OR brand_id=? ORDER BY brand_id IS NOT NULL, id",
                 (brand_id,))


@app.post("/api/templates")
def create_template(request: Request, body: TemplateIn):
    if is_claude(request):
        raise HTTPException(403)
    if body.brand_id:
        check_brand(request, body.brand_id)
    else:
        require_manager(request)
    _check_enum(body.kind, REQUEST_KINDS, "kind")
    if not body.title.strip() or not body.text.strip():
        raise HTTPException(400, "Nhập tên mẫu và nội dung")
    tid = execute("INSERT INTO templates(brand_id, title, text, kind, created_at) VALUES (?,?,?,?,?)",
                  (body.brand_id, body.title.strip(), body.text.strip(), body.kind, now_iso()))
    return one("SELECT * FROM templates WHERE id=?", (tid,))


@app.delete("/api/templates/{tid}")
def delete_template(request: Request, tid: int):
    t = one("SELECT * FROM templates WHERE id=?", (tid,))
    if not t:
        return {"ok": True}
    if t["brand_id"]:
        check_brand(request, t["brand_id"])
    else:
        require_manager(request)
    execute("DELETE FROM templates WHERE id=?", (tid,))
    return {"ok": True}


# ---- yêu cầu định kỳ ----

class ScheduleIn(BaseModel):
    brand_id: Optional[str] = None
    title: Optional[str] = None
    text: Optional[str] = None
    kind: Optional[str] = None
    freq: Optional[str] = None
    weekday: Optional[int] = None
    monthday: Optional[int] = None
    time: Optional[str] = None
    enabled: Optional[bool] = None


def _check_schedule(d):
    for k in [k for k, v in d.items() if v is None]:
        d.pop(k)
    if "kind" in d:
        _check_enum(d["kind"], ["plan", "report", "free", "video"], "kind")
    if "freq" in d:
        _check_enum(d["freq"], ["daily", "weekly", "monthly"], "freq")
    if d.get("time") and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", d["time"]):
        raise HTTPException(400, "time dạng HH:MM")
    if d.get("weekday") is not None and not 0 <= d["weekday"] <= 6:
        raise HTTPException(400, "weekday 0 (Thứ Hai) – 6 (Chủ Nhật)")
    if d.get("monthday") is not None and not 1 <= d["monthday"] <= 28:
        raise HTTPException(400, "monthday 1–28")
    if "enabled" in d:
        d["enabled"] = 1 if d["enabled"] else 0
    return d


@app.get("/api/schedules")
def list_schedules(request: Request, brand_id: Optional[str] = None):
    p = []
    return query("SELECT * FROM schedules WHERE 1=1" + _scope(request, brand_id, "brand_id", p) + " ORDER BY id", p)


@app.post("/api/schedules")
def create_schedule(request: Request, body: ScheduleIn):
    if is_claude(request):
        raise HTTPException(403)
    _need_brand(request, body.brand_id)
    d = _check_schedule(body.model_dump(exclude_unset=True))
    if not (d.get("title") or "").strip() or not (d.get("text") or "").strip():
        raise HTTPException(400, "Nhập tên và nội dung yêu cầu")
    sid = execute("INSERT INTO schedules(brand_id, title, text, kind, freq, weekday, monthday, time, enabled, created_at, armed_at) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (body.brand_id, d["title"].strip(), d["text"].strip(), d.get("kind", "plan"), d.get("freq", "weekly"),
                   d.get("weekday", 0), d.get("monthday", 1), d.get("time", "08:00"), d.get("enabled", 1), now_iso(), now_iso()))
    return one("SELECT * FROM schedules WHERE id=?", (sid,))


@app.patch("/api/schedules/{sid}")
def update_schedule(request: Request, sid: int, body: ScheduleIn):
    s = one("SELECT * FROM schedules WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404)
    check_brand(request, s["brand_id"])
    d = _check_schedule(body.model_dump(exclude_unset=True))
    d.pop("brand_id", None)
    _required(d, "title", "text")
    if (d.get("enabled") and not s["enabled"]) or any(k in d and d[k] != s[k] for k in ("freq", "weekday", "monthday", "time")):
        d["armed_at"] = now_iso()        # vừa bật/đổi giờ: chỉ tính các lượt từ bây giờ, không chạy bù lượt cũ
    _update("schedules", sid, d, stamp=False)
    return one("SELECT * FROM schedules WHERE id=?", (sid,))


@app.delete("/api/schedules/{sid}")
def delete_schedule(request: Request, sid: int):
    s = one("SELECT * FROM schedules WHERE id=?", (sid,))
    if s:
        check_brand(request, s["brand_id"])
        execute("DELETE FROM schedules WHERE id=?", (sid,))
    return {"ok": True}


SCHEDULE_CATCHUP_DAYS = 7      # máy tắt/ngủ đúng giờ: mở lại trong vòng 7 ngày thì chạy bù lượt gần nhất


def _last_due(s, now):
    """Lượt gần nhất đáng lẽ đã chạy (giờ Việt Nam)."""
    hh, mm = map(int, s["time"].split(":"))
    for back in range(SCHEDULE_CATCHUP_DAYS + 1):
        d = (now - timedelta(days=back)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if d > now or (s["freq"] == "weekly" and d.weekday() != (s["weekday"] or 0)) \
                or (s["freq"] == "monthly" and d.day != (s["monthday"] or 1)):
            continue
        return d
    return None


def run_due_schedules(now=None):
    """Gọi mỗi phút: tạo yêu cầu cho các lịch đến giờ (giờ Việt Nam), kể cả lượt bị lỡ do máy tắt."""
    now = now or datetime.now(VN)
    for s in query("SELECT * FROM schedules WHERE enabled=1"):
        try:
            due = _last_due(s, now)
            if not due or due.date().isoformat() <= (s["last_run"] or ""):
                continue
            armed = datetime.fromisoformat(s["armed_at"] or s["created_at"])
            if due < (armed if armed.tzinfo else armed.replace(tzinfo=timezone.utc)):
                continue
            if get_brand(s["brand_id"]) and s["brand_id"] in accounts.internal_brand_ids():
                new_request(s["brand_id"], s["text"], s["kind"], f"Lịch tự động: {s['title']}", schedule_id=s["id"])
                execute("UPDATE schedules SET last_run=? WHERE id=?", (due.date().isoformat(), s["id"]))
        except Exception as e:  # noqa: BLE001 — một lịch hỏng không được chặn các lịch khác
            log("ERROR", f"Lịch định kỳ #{s['id']} lỗi: {e!r}")


# =====================================================================
# Số liệu kênh
# =====================================================================

CUMULATIVE = {"followers", "media_count", "views_total", "likes_total"}     # còn lại là chỉ số theo ngày


def _norm_metric(name):
    """'Video Views' -> 'video_views'; một số tên quen thuộc đổi về tên chuẩn."""
    m = posts_mod._key(name)
    return {"tong_nguoi_theo_doi": "followers", "so_nguoi_theo_doi": "followers", "total_followers": "followers",
            "so_luot_xem": "views", "luot_xem_video": "views", "thich": "likes", "so_luot_thich": "likes",
            "luot_binh_luan": "comments", "luot_chia_se": "shares", "luot_luu": "saves", "luot_tiep_can": "reach",
            "follower": "followers", "followers_count": "followers", "subscribers": "followers",
            "nguoi_theo_doi": "followers", "luot_xem": "views", "video_views": "views",
            "page_post_engagements": "engagements", "luot_thich": "likes", "binh_luan": "comments",
            "chia_se": "shares", "luu": "saves", "tiep_can": "reach"}.get(m, m)


class StatsIn(BaseModel):
    account_key: str
    metrics: dict[str, float]
    day: Optional[str] = None          # YYYY-MM-DD, mặc định hôm nay
    source: str = "manual"             # manual | browser | csv


@app.post("/api/stats")
def record_stats(request: Request, body: StatsIn):
    if body.account_key not in all_adapters():
        raise HTTPException(400, f"Tài khoản không tồn tại: {body.account_key}")
    check_brand(request, _brand_of(body.account_key))
    if not body.metrics:
        raise HTTPException(400, "Chưa có số liệu nào")
    _numbers(body.metrics)
    day = _check_date(body.day, "day") or _today()
    if day > _today():
        raise HTTPException(400, "Ngày số liệu không được ở tương lai")
    src = _check_enum(body.source, ["manual", "browser", "csv"], "source")
    for m, v in body.metrics.items():
        save_stat(body.account_key, day, _norm_metric(m), v, src)
    log("INFO", f"{actor(request)} ghi {len(body.metrics)} chỉ số cho {body.account_key} ngày {day} (nguồn: {src})")
    return {"ok": True, "account_key": body.account_key, "day": day, "saved": len(body.metrics)}


class DailyRowIn(BaseModel):
    day: str
    metrics: dict[str, float]


class DailyStatsIn(BaseModel):
    account_key: str
    rows: list[DailyRowIn]
    source: str = "browser"


@app.post("/api/stats/daily")
def record_daily_stats(request: Request, body: DailyStatsIn):
    """Ghi số liệu kênh theo NHIỀU ngày (vd Claude đọc từ TikTok Studio / Meta Business Suite)."""
    if body.account_key not in all_adapters():
        raise HTTPException(400, f"Tài khoản không tồn tại: {body.account_key}")
    check_brand(request, _brand_of(body.account_key))
    if len(body.rows) > 400:
        raise HTTPException(400, "Tối đa 400 ngày mỗi lần")
    src = _check_enum(body.source, ["manual", "browser", "csv"], "source")
    today, saved, skipped = _today(), 0, []
    for r in body.rows:
        day = _parse_day(r.day)
        if not day or day >= today:
            skipped.append(r.day)
            continue
        for m, v in r.metrics.items():
            if posts_mod._fin(v) is None:
                continue
            save_stat(body.account_key, day, _norm_metric(m), v, src)
            saved += 1
    log("INFO", f"{actor(request)} ghi {saved} số theo ngày cho {body.account_key} ({len(body.rows)} ngày, nguồn: {src})")
    return {"ok": True, "saved": saved, "skipped_days": skipped[:20]}


@app.delete("/api/stats")
def delete_stat(request: Request, account_key: str, day: str, metric: str):
    require_manager(request)
    check_brand(request, _brand_of(account_key))
    execute("DELETE FROM stats WHERE account_key=? AND day=? AND metric=?", (account_key, _check_date(day, "day"), metric))
    log("INFO", f"{actor(request)} xóa số liệu {account_key} {day} {metric}")
    return {"ok": True}


def _parse_day(s, dayfirst=True):
    d = posts_mod._date(s, dayfirst)
    return d[:10] if d else None


@app.post("/api/stats/import")
async def import_stats(request: Request, account_key: str = Form(...), file: UploadFile = File(...)):
    """CSV: một cột ngày (date/day/ngày) + mỗi chỉ số một cột. Ví dụ file tải từ TikTok Studio."""
    if account_key not in all_adapters():
        raise HTTPException(400, f"Tài khoản không tồn tại: {account_key}")
    check_brand(request, _brand_of(account_key))
    raw = await file.read()
    try:
        rows = posts_mod.csv_rows(posts_mod.decode_text(raw))
    except csv.Error as e:
        raise HTTPException(400, f"File không phải CSV hợp lệ: {e}")
    if len(rows) < 2:
        raise HTTPException(400, "File trống hoặc không có dòng dữ liệu")
    header = [h.strip() for h in rows[0]]
    day_col = next((i for i, h in enumerate(header) if _norm_metric(h) in ("date", "day", "ngay", "time", "thoi_gian")), None)
    if day_col is None:
        raise HTTPException(400, f"Không thấy cột ngày (date/day/ngày). Các cột: {', '.join(header)}")
    dayfirst = posts_mod.day_first(r[day_col] for r in rows[1:] if len(r) > day_col)
    saved, bad, odd, today = 0, 0, [], _today()
    for r in rows[1:]:
        if len(r) <= day_col:
            continue
        day = _parse_day(r[day_col], dayfirst)
        if not day or day > today:
            bad += 1
            continue
        row = {_norm_metric(h): posts_mod._num(r[i]) for i, h in enumerate(header) if i != day_col and i < len(r)}
        if posts_mod.over_views(row):
            odd.append(day)
        for i, h in enumerate(header):
            if i == day_col or i >= len(r) or not _norm_metric(h):
                continue
            v = posts_mod._num(r[i])
            if v is not None:
                save_stat(account_key, day, _norm_metric(h), v, "csv")
                saved += 1
    log("INFO", f"Import CSV cho {account_key}: {saved} giá trị, {bad} dòng ngày không đọc được")
    return {"ok": True, "saved": saved, "bad_rows": bad,
            "warning": f"{len(odd)} ngày có lượt thích/bình luận/chia sẻ lớn hơn lượt xem, kiểm tra lại file: "
                       + ", ".join(odd[:5]) + ("…" if len(odd) > 5 else "") if odd else None}


@app.get("/api/stats")
def stats(request: Request, days: int = 30, metric: Optional[str] = None, account_key: Optional[str] = None,
          brand_id: Optional[str] = None):
    since = (date.fromisoformat(_today()) - timedelta(days=_days(days, 3650) - 1)).isoformat()
    sql = "SELECT * FROM stats WHERE day >= ?"
    params = [since]
    if metric:
        sql += " AND metric=?"
        params.append(metric)
    if account_key:
        check_brand(request, _brand_of(account_key))
        sql += " AND account_key=?"
        params.append(account_key)
    sql += _acc_scope(request, brand_id, "account_key", params)
    return query(sql + " ORDER BY day", params)


def _period(rows):
    """rows sắp theo ngày của 1 kênh + 1 chỉ số trong một kỳ."""
    if not rows:
        return None
    vals = [r["value"] or 0 for r in rows]
    return {"first": vals[0], "last": vals[-1], "total": sum(vals), "avg": sum(vals) / len(vals), "n": len(vals),
            "last_day": rows[-1]["day"], "source": rows[-1]["source"]}


def _anomalies(request, brand_id):
    """Giá trị bất thường trong 14 ngày gần đây: chỉ số theo ngày > 3 lần trung bình, follower giảm > 5%/ngày."""
    t = date.fromisoformat(_today())
    since = (t - timedelta(days=28)).isoformat()
    p = [since]
    series = {}
    for r in query("SELECT * FROM stats WHERE day >= ?" + _acc_scope(request, brand_id, "account_key", p) + " ORDER BY day", p):
        series.setdefault((r["account_key"], r["metric"]), []).append(r)
    out, recent = [], (t - timedelta(days=14)).isoformat()
    for (k, m), rows in series.items():
        for i, r in enumerate(rows):
            if r["day"] < recent or i == 0:
                continue
            prev = [x["value"] or 0 for x in rows[max(0, i - 14):i]]
            avg = sum(prev) / len(prev) if prev else 0
            v = r["value"] or 0
            if m in CUMULATIVE:
                p0 = rows[i - 1]["value"] or 0
                if p0 and v < p0 * 0.95:
                    out.append({**r, "reason": f"giảm {int(p0 - v)} so với hôm trước"})
            elif avg > 0 and v > 3 * avg and v - avg > 50:
                out.append({**r, "reason": f"gấp {v / avg:.1f} lần trung bình"})
    return out[-30:]


@app.get("/api/report")
def report(request: Request, days: int = 7, brand_id: Optional[str] = None):
    """Mỗi kênh & chỉ số, so với kỳ trước liền kề.
    Chỉ số cộng dồn (follower...): đầu kỳ, cuối kỳ, mức tăng. Chỉ số theo ngày (lượt xem, thích...): tổng & trung bình/ngày."""
    if brand_id:
        check_brand(request, brand_id)
    days = _days(days)
    t = date.fromisoformat(_today())
    since = (t - timedelta(days=days - 1)).isoformat()                 # đúng `days` ngày gồm hôm nay
    prev_since = (t - timedelta(days=2 * days - 1)).isoformat()        # `days` ngày liền trước đó
    p = [prev_since]
    cur, prev = {}, {}
    for r in query("SELECT * FROM stats WHERE day >= ?" + _acc_scope(request, brand_id, "account_key", p) + " ORDER BY day", p):
        (cur if r["day"] >= since else prev).setdefault((r["account_key"], r["metric"]), []).append(r)
    metrics = []
    for key, rows in cur.items():
        c, pr = _period(rows), _period(prev.get(key, []))
        cum = key[1] in CUMULATIVE
        item = {"account_key": key[0], "metric": key[1], "type": "cumulative" if cum else "daily",
                "last": c["last"], "last_day": c["last_day"], "source": c["source"]}
        if cum:
            base = pr["last"] if pr else c["first"]
            item.update(first=base, change=c["last"] - base,
                        prev_change=(pr["last"] - pr["first"]) if pr else None)
        else:
            item.update(total=c["total"], avg=c["avg"], prev_total=pr["total"] if pr else None,
                        change_pct=((c["total"] - pr["total"]) / pr["total"]) if pr and pr["total"] else None)
        metrics.append(item)
    p = [since]
    posted = query(f"SELECT account_key, COUNT(*) n FROM contents WHERE {ND} AND status='posted' "
                   "AND substr(COALESCE(posted_at, planned_at),1,10) >= ?" + _scope(request, brand_id, "brand_id", p) + " GROUP BY account_key", p)
    p = [datetime.fromisoformat(since).replace(tzinfo=VN).astimezone(timezone.utc).isoformat()]
    tasks_done = one(f"SELECT COUNT(*) n FROM tasks WHERE {ND} AND status='done' AND updated_at >= ?"
                     + _scope(request, brand_id, "brand_id", p), p)["n"]
    return {"days": days, "since": since, "metrics": sorted(metrics, key=lambda x: (x["account_key"], x["metric"])),
            "posted": posted, "tasks_done": tasks_done, "anomalies": _anomalies(request, brand_id)}


# =====================================================================
# Tổng quan, toàn agency, việc của tôi
# =====================================================================

@app.get("/api/overview")
def overview(request: Request, brand_id: Optional[str] = None):
    t = date.fromisoformat(_today())
    week_start = t - timedelta(days=t.weekday())
    week_end = week_start + timedelta(days=7)
    bp = []
    bf = _scope(request, brand_id, "brand_id", bp)
    tasks_by_status = {r["status"]: r["n"] for r in query(
        f"SELECT status, COUNT(*) n FROM tasks WHERE {ND}" + bf + " GROUP BY status", bp)}
    overdue = query(f"SELECT * FROM tasks WHERE {ND} AND status!='done' AND due_date < ?" + bf + " ORDER BY due_date",
                    [t.isoformat()] + bp)
    due_soon = query(f"SELECT * FROM tasks WHERE {ND} AND status!='done' AND due_date >= ? AND due_date <= ?" + bf +
                     " ORDER BY due_date", [t.isoformat(), (t + timedelta(days=3)).isoformat()] + bp)
    contents_week = {r["status"]: r["n"] for r in query(
        f"SELECT status, COUNT(*) n FROM contents WHERE {ND} AND planned_at >= ? AND planned_at < ?" + bf + " GROUP BY status",
        [week_start.isoformat(), week_end.isoformat()] + bp)}
    upcoming = query(f"SELECT * FROM contents WHERE {ND} AND status NOT IN ('posted','cancelled') AND planned_at >= ?" + bf +
                     " ORDER BY planned_at LIMIT 8", [t.isoformat()] + bp)
    to_review = query(f"SELECT * FROM contents WHERE {ND} AND status='review'" + bf + " ORDER BY planned_at", bp)
    need_post_stats = query(f"SELECT id, title, account_key, COALESCE(posted_at, planned_at) planned_at FROM contents WHERE {ND} AND status='posted' "
                            f"AND stats_at IS NULL AND COALESCE(posted_at, planned_at) < ? AND COALESCE(posted_at, planned_at) >= ?" + bf + " ORDER BY planned_at",
                            [(t - timedelta(days=1)).isoformat(), (t - timedelta(days=14)).isoformat()] + bp)
    p = []
    af = _acc_scope(request, brand_id, "account_key", p)
    followers = query("SELECT s.account_key, s.value, s.day FROM stats s JOIN "
                      "(SELECT account_key, MAX(day) d FROM stats WHERE metric='followers'" + af +
                      " GROUP BY account_key) m ON s.account_key=m.account_key AND s.day=m.d WHERE s.metric='followers'", p)
    last = {r["account_key"]: r["d"] for r in query("SELECT account_key, MAX(day) d FROM stats GROUP BY account_key")}
    stale_before = (t - timedelta(days=STALE_STATS_DAYS)).isoformat()
    stale = [{"account_key": k, "last_day": last.get(k)} for k, a in all_adapters().items()
             if not a.uses_api and (last.get(k) or "") < stale_before and (not brand_id or a.brand["id"] == brand_id)]
    facts_alert = []
    if brand_id:
        soon = (t + timedelta(days=3)).isoformat()
        facts_alert = [f for f in _facts(brand_id) if f["valid_to"] and f["valid_to"] <= soon]
    failed = query("SELECT id, text, result FROM requests WHERE status='error' AND updated_at >= ?" + bf + " ORDER BY id DESC LIMIT 5",
                   [(datetime.now(timezone.utc) - timedelta(days=2)).isoformat()] + bp)
    stats_errors = query("SELECT ts, message FROM logs WHERE level='ERROR' AND message LIKE 'Lấy số liệu%' AND ts >= ? "
                         "ORDER BY id DESC LIMIT 5", ((datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),))
    if brand_id:
        stats_errors = [e for e in stats_errors if f" {brand_id}:" in e["message"]]
    return {"tasks_by_status": tasks_by_status, "overdue": overdue, "due_soon": due_soon,
            "contents_week": contents_week, "upcoming": upcoming, "followers": followers, "to_review": to_review,
            "need_post_stats": need_post_stats, "stale_stats": stale, "facts_alert": facts_alert,
            "failed_requests": failed, "stats_errors": stats_errors, "week_start": week_start.isoformat()}


@app.get("/api/agency")
def agency(request: Request):
    """Tổng hợp mọi dự án: mỗi dự án một dòng + khối lượng việc từng người."""
    t = date.fromisoformat(_today())
    ws = t - timedelta(days=t.weekday())
    we = ws + timedelta(days=7)
    rows = []
    allowed = auth.allowed_brands(request)
    last = {r["account_key"]: r["d"] for r in query("SELECT account_key, MAX(day) d FROM stats GROUP BY account_key")}
    stale_before = (t - timedelta(days=STALE_STATS_DAYS)).isoformat()
    adapters = all_adapters()
    for b in load_brands():
        bid = b["id"]
        if allowed is not None and bid not in allowed:
            continue
        g = lambda sql, p=(): one(sql, (bid,) + tuple(p))["n"]
        rows.append({
            "id": bid, "name": b["name"],
            "open_tasks": g(f"SELECT COUNT(*) n FROM tasks WHERE brand_id=? AND {ND} AND status!='done'"),
            "overdue": g(f"SELECT COUNT(*) n FROM tasks WHERE brand_id=? AND {ND} AND status!='done' AND due_date < ?", [t.isoformat()]),
            "to_review": g(f"SELECT COUNT(*) n FROM contents WHERE brand_id=? AND {ND} AND status='review'"),
            "week_planned": g(f"SELECT COUNT(*) n FROM contents WHERE brand_id=? AND {ND} AND status!='cancelled' "
                              f"AND planned_at >= ? AND planned_at < ?", [ws.isoformat(), we.isoformat()]),
            "week_posted": g(f"SELECT COUNT(*) n FROM contents WHERE brand_id=? AND {ND} AND status='posted' "
                             f"AND COALESCE(posted_at, planned_at) >= ? AND COALESCE(posted_at, planned_at) < ?", [ws.isoformat(), we.isoformat()]),
            "requests_open": g("SELECT COUNT(*) n FROM requests WHERE brand_id=? AND status IN ('pending','processing')"),
            "stale_channels": sum(1 for k, a in adapters.items() if a.brand["id"] == bid and not a.uses_api
                                  and (last.get(k) or "") < stale_before),
            "behind_kpis": sum(1 for c in query(f"SELECT * FROM campaigns WHERE brand_id=? AND {ND} AND status='active'", (bid,))
                               for k in _kpi_progress(c) if k["behind"]),
        })
    names = [m["name"] for m in auth.members(wid=auth.current_ws(request))]
    wl = _workload(names)
    return {"projects": rows, "people": [{"name": n, **wl[n]} for n in names]}


@app.get("/api/my")
def my_work(request: Request, name: Optional[str] = None):
    """Việc của tôi trên mọi dự án được phép xem."""
    who = name or actor(request)
    p = [who]
    sc = _scope(request, None, "t.brand_id", p)
    tasks = query(TASK_SELECT + " AND t.assignee=? AND t.status!='done'" + sc +
                  " ORDER BY t.due_date IS NULL, t.due_date", p)
    p = [who, (date.fromisoformat(_today()) + timedelta(days=8)).isoformat()]
    sc = _scope(request, None, "x.brand_id", p)
    contents = _with_warn(query(CONTENT_SELECT + " AND x.assignee=? AND x.status NOT IN ('posted','cancelled') "
                                "AND (x.planned_at IS NULL OR x.planned_at < ?)" + sc + " ORDER BY x.planned_at", p))
    to_review = []
    if user(request)["role"] == "manager":
        p = []
        to_review = _with_warn(query(CONTENT_SELECT + " AND x.status='review'" + _scope(request, None, "x.brand_id", p) +
                                     " ORDER BY x.planned_at", p))
    p = [who]
    reqs = query("SELECT id, brand_id, text, status, kind, created_at FROM requests WHERE requested_by=?"
                 + _scope(request, None, "brand_id", p) + " ORDER BY id DESC LIMIT 10", p)
    return {"name": who, "tasks": tasks, "contents": contents, "to_review": to_review, "requests": reqs}


# =====================================================================
# Hệ thống: nhật ký, job, sao lưu, tình trạng, chi phí
# =====================================================================

@app.get("/api/logs")
def logs(request: Request, limit: int = 200):
    require_admin(request)
    return query("SELECT * FROM logs ORDER BY id DESC LIMIT ?", (limit,))


@app.post("/api/jobs/{name}/run")
def run_job(request: Request, name: str):
    if not (is_claude(request) and name in ("stats", "posts")):      # Claude được nhờ lấy số liệu API
        require_admin(request)
    if name not in jobs.JOBS:
        raise HTTPException(404)
    return jobs.JOBS[name]()


@app.get("/api/backups")
def backups(request: Request):
    require_admin(request)
    return {"backups": backup.list_backups(), "keep": backup.KEEP, "extra_dir": backup.EXTRA or None}


@app.post("/api/backups")
def backup_now(request: Request):
    require_admin(request)
    return backup.run_backup("tay")


class RestoreIn(BaseModel):
    name: str


@app.post("/api/backups/restore")
def backup_restore(request: Request, body: RestoreIn):
    require_admin(request)
    try:
        backup.restore(body.name)
    except FileNotFoundError:
        raise HTTPException(404, "Không có bản sao lưu này")
    except ValueError as e:
        raise HTTPException(400, str(e))
    accounts.ensure_schema()
    billing.ensure_schema()
    for m in (ai, media, oauth, learning, gdrive, workflow):      # bản cũ có thể thiếu bảng/cột mới
        m._schema_done = False
        m.ensure_schema()
    return {"ok": True}


# =====================================================================
# Tài khoản đăng nhập mạng xã hội (két mật khẩu)
# =====================================================================

class CredentialIn(BaseModel):
    username: Optional[str] = None
    password: Optional[str] = None      # None = giữ nguyên, "" = xóa
    note: Optional[str] = None


def _cred_account(request, account_key):
    if is_claude(request):
        raise HTTPException(403, "Claude không được xem hay sửa mật khẩu tài khoản")
    bid = _brand_of(account_key)
    if not bid or account_key not in all_adapters():
        raise HTTPException(404, "Không có kênh này")
    check_brand(request, bid)
    return bid


@app.get("/api/brands/{bid}/credentials")
def list_credentials(request: Request, bid: str):
    if is_claude(request):
        raise HTTPException(403, "Claude không được xem tài khoản đăng nhập")
    check_brand(request, bid)
    return query("SELECT account_key, username, note, updated_by, updated_at, "
                 "(password_enc IS NOT NULL AND password_enc!='') has_password FROM credentials WHERE brand_id=?", (bid,))


@app.post("/api/credentials/{account_key}/reveal")
def reveal_credential(request: Request, account_key: str):
    bid = _cred_account(request, account_key)
    c = one("SELECT * FROM credentials WHERE account_key=?", (account_key,))
    if not c or not c["password_enc"]:
        raise HTTPException(404, "Chưa lưu mật khẩu cho kênh này")
    pw = vault.decrypt(c["password_enc"])
    if pw is None:
        raise HTTPException(500, "Không giải mã được (file data/vault.key bị đổi hoặc mất). Hãy nhập lại mật khẩu")
    log("INFO", f"{actor(request)} xem mật khẩu kênh {account_key}")
    return {"password": pw}


@app.put("/api/credentials/{account_key}")
def save_credential(request: Request, account_key: str, body: CredentialIn):
    bid = _cred_account(request, account_key)
    require_manager(request)
    data = body.model_dump(exclude_unset=True)
    old = one("SELECT * FROM credentials WHERE account_key=?", (account_key,))
    if not old:
        execute("INSERT INTO credentials(brand_id, account_key) VALUES (?,?)", (bid, account_key))
    if "username" in data:
        execute("UPDATE credentials SET username=? WHERE account_key=?", ((data["username"] or "").strip()[:200], account_key))
    if "note" in data:
        execute("UPDATE credentials SET note=? WHERE account_key=?", ((data["note"] or "")[:1000], account_key))
    if data.get("password") is not None:
        pw = data["password"]
        execute("UPDATE credentials SET password_enc=? WHERE account_key=?", (vault.encrypt(pw) if pw else None, account_key))
    execute("UPDATE credentials SET updated_by=?, updated_at=? WHERE account_key=?", (actor(request), now_iso(), account_key))
    log("INFO", f"{actor(request)} cập nhật tài khoản đăng nhập kênh {account_key}")
    return {"ok": True}


@app.get("/api/sync")
def sync_state(request: Request, brand_id: Optional[str] = None):
    """Dấu thời gian thay đổi để giao diện tự tải lại khi có cập nhật (vd Claude vừa tạo việc, ai đó đổi trạng thái)."""
    g = lambda sql: (one(sql) or {}).get("v")
    stamp = "|".join(str(g(s)) for s in (
        "SELECT MAX(id) v FROM activity", "SELECT MAX(updated_at) v FROM requests", "SELECT MAX(updated_at) v FROM tasks",
        "SELECT MAX(updated_at) v FROM contents", "SELECT COUNT(*) v FROM requests",
        "SELECT COUNT(*) v FROM tasks WHERE deleted_at IS NULL", "SELECT COUNT(*) v FROM contents WHERE deleted_at IS NULL",
        "SELECT COUNT(*) v FROM campaigns WHERE deleted_at IS NULL", "SELECT MAX(id) v FROM facts", "SELECT MAX(day) v FROM stats"))
    params = []
    sc = _scope(request, brand_id, "r.brand_id", params)
    need = query("SELECT r.id, r.parent_id, r.brand_id, r.requested_by, r.status FROM requests r WHERE r.status IN ('need_info','awaiting_confirm')" + sc, params)
    busy = one("SELECT COUNT(*) n FROM requests WHERE status IN ('pending','processing')")["n"]
    return {"stamp": stamp, "need_info": need, "busy": busy}


# ---------- Cập nhật phần mềm từ GitHub ----------
class UpdateIn(BaseModel):
    sha: str


@app.get("/api/update")
def update_status(request: Request, check: bool = False):
    require_admin(request)
    st = updater.status()
    if check:
        try:
            st["latest"] = updater.latest()
        except Exception as e:
            st["check_error"] = str(e)
    return st


@app.post("/api/update")
def update_run(request: Request, body: UpdateIn):
    require_admin(request)
    if is_claude(request):
        raise HTTPException(403, "Claude không được cập nhật phần mềm")
    if updater.is_dev_checkout():
        raise HTTPException(400, "Máy này là bản dev (có thư mục .git): dùng git pull, không dùng nút cập nhật.")
    if not re.fullmatch(r"[0-9a-f]{40}", body.sha or ""):
        raise HTTPException(400, "Mã phiên bản không hợp lệ")
    if not updater.start(body.sha):
        raise HTTPException(409, "Đang cập nhật rồi")
    log("INFO", f"{actor(request)} bấm cập nhật lên bản {body.sha[:7]}")
    return updater.status()


@app.get("/api/health")
def health(request: Request):
    require_admin(request)
    last_ok = one("SELECT updated_at FROM requests WHERE status='done' ORDER BY id DESC LIMIT 1")
    last_err = one("SELECT updated_at, result FROM requests WHERE status='error' ORDER BY id DESC LIMIT 1")
    b = backup.list_backups()
    return {
        "version": VERSION,
        "claude_path": claude_runner.claude_path(),
        "claude_last_ok": last_ok and last_ok["updated_at"],
        "claude_last_error": last_err,
        "requests_waiting": one("SELECT COUNT(*) n FROM requests WHERE status IN ('pending','processing')")["n"],
        "limit_today": claude_runner.daily_status(),
        "last_backup": b[0] if b else None,
        "errors_24h": one("SELECT COUNT(*) n FROM logs WHERE level='ERROR' AND ts >= ?",
                          ((datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),))["n"],
        "db_size": os.path.getsize(DB_PATH) if DB_PATH.exists() else 0,
        "login_required": auth.login_required(),
    }


@app.get("/api/claude/usage")
def claude_usage(request: Request, days: int = 30):
    require_admin(request)
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    p = [since]
    sc = _scope(request, None, "brand_id", p)
    by_day = query("SELECT substr(created_at,1,10) day, COUNT(*) n, SUM(COALESCE(cost_usd,0)) cost, "
                   "SUM(COALESCE(duration_ms,0)) ms FROM requests WHERE created_at >= ?" + sc + " GROUP BY day ORDER BY day", p)
    p = [since]
    by_brand = query("SELECT brand_id, COUNT(*) n, SUM(COALESCE(cost_usd,0)) cost FROM requests WHERE created_at >= ?"
                     + _scope(request, None, "brand_id", p) + " GROUP BY brand_id", p)
    p = [since]
    by_person = query("SELECT requested_by, COUNT(*) n, SUM(COALESCE(cost_usd,0)) cost FROM requests WHERE created_at >= ?"
                      + _scope(request, None, "brand_id", p) + " GROUP BY requested_by ORDER BY n DESC", p)
    return {"days": days, "by_day": by_day, "by_brand": by_brand, "by_person": by_person,
            "limit_today": claude_runner.daily_status(),
            "note": "Chi phí là con số Claude Code ước tính theo giá API; nếu dùng gói Claude (Pro/Max) thì không trả thêm "
                    "mà trừ vào hạn mức sử dụng của gói."}


@app.get("/api/settings/token")
def settings_token(request: Request):
    require_admin(request)
    return {"token": auth.api_token(), "url": f"http://127.0.0.1:{PORT}",
            "public_url": str(request.base_url).rstrip("/")}


@app.post("/api/settings/token/rotate")
def rotate_token(request: Request):
    require_admin(request)
    kv_set("api_token", None)
    execute("DELETE FROM kv WHERE key='api_token'")
    return {"token": auth.api_token()}


# ================================================================ AI (Claude API): phỏng vấn, đọc kênh, phân tích + lịch
from typing import Any  # noqa: E402

_IMG_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}


def _ai_err(e):
    raise HTTPException(400, str(e))


def _iv_get(request, iid):
    iv = one("SELECT * FROM interviews WHERE id=?", (iid,))
    if not iv or iv["workspace_id"] != auth.current_ws(request) or iv["user_id"] != _uid(request):
        raise HTTPException(404, "Không có phiên phỏng vấn này")
    return iv


def _iv_out(iv):
    if not iv:
        return None
    qa = json.loads(iv["qa"] or "[]")
    return {"id": iv["id"], "status": iv["status"], "current": json.loads(iv["current"]) if iv["current"] else None,
            "answered": [{"question": x["q"]["question"], "answer": ai._answer_text(x["q"], x.get("a"))} for x in qa],
            "count": len(qa), "max": ai.MAX_QUESTIONS, "website": json.loads(iv["website"]) if iv["website"] else None,
            "profile": json.loads(iv["profile"]) if iv["profile"] else None, "brand_id": iv["brand_id"]}


def _iv_save(iid, **f):
    f["updated_at"] = now_iso()
    execute(f"UPDATE interviews SET {', '.join(k + '=?' for k in f)} WHERE id=?", (*f.values(), iid))
    return one("SELECT * FROM interviews WHERE id=?", (iid,))


def _iv_dir(iid):
    return DATA_DIR / "uploads" / f"iv{int(iid)}"


def _iv_images(iv):
    import base64
    out = []
    for x in json.loads(iv["qa"] or "[]"):
        a = x.get("a")
        if isinstance(a, dict) and a.get("file"):
            p = _iv_dir(iv["id"]) / a["file"]
            mt = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}.get(p.suffix)
            if p.exists() and mt:
                out.append((mt, base64.standard_b64encode(p.read_bytes()).decode()))
    return out[-2:]


def _iv_next(request, iv, finish=False, save=None):
    """Hỏi AI câu tiếp theo (hoặc hồ sơ cuối cùng). save: câu trả lời vừa nhập, chỉ ghi khi AI chạy được
    (AI lỗi thì người dùng bấm lại, không bị ghi trùng câu)."""
    try:
        r = ai.run(iv["workspace_id"], iv["user_id"], "interview", ai.INTERVIEW_SYSTEM,
                   ai.interview_content(iv, finish=finish, images=_iv_images(iv)), ai.INTERVIEW_SCHEMA, effort="low",
                   max_tokens=8000)
    except ai.AIError as e:
        _ai_err(e)
    if r.get("done") or not (r.get("question") or "").strip():
        p = r.get("profile") or {}
        prof = {"name": (p.get("name") or "").strip()[:80], "profile_md": p.get("profile_md") or "",
                "channels": [{"platform": c["platform"], "handle": (c.get("handle") or "").strip()[:200]}
                             for c in p.get("channels") or [] if c.get("platform") in EDITABLE_PLATFORMS]}
        if not prof["name"]:
            prof["name"] = next((str(x.get("a")) for x in json.loads(iv["qa"]) if x["q"].get("key") == "name"), "")[:80]
        if not prof["profile_md"].strip():
            if finish:
                raise HTTPException(400, "AI chưa lập được hồ sơ, bấm Kết thúc lần nữa.")
            return _iv_next(request, iv, finish=True, save=save)
        return _iv_save(iv["id"], status="review", current=None, profile=json.dumps(prof, ensure_ascii=False), **(save or {}))
    q = ai.clean_question(r)
    return _iv_save(iv["id"], status="draft", current=json.dumps(q, ensure_ascii=False), profile=None, **(save or {}))


@app.get("/api/interview")
def interview_current(request: Request):
    ai.ensure_schema()
    iv = one("SELECT * FROM interviews WHERE workspace_id=? AND user_id=? AND status IN ('draft','review') "
             "ORDER BY id DESC LIMIT 1", (auth.current_ws(request), _uid(request)))
    return {"enabled": ai.enabled(), "interview": _iv_out(iv)}


@app.post("/api/interview")
def interview_start(request: Request):
    require_manager(request)
    ai.ensure_schema()
    ws, uid = auth.current_ws(request), _uid(request)
    if not ai.enabled():
        raise HTTPException(400, "Máy chủ chưa bật Claude API (thiếu ANTHROPIC_API_KEY). Dùng tạm cách thêm dự án thủ công.")
    lim = billing.limit(ws, "projects")
    if lim and sum(1 for b in read_accounts_raw()["brands"] if b.get("workspace_id") == ws) >= lim:
        raise HTTPException(402, f"Gói hiện tại tối đa {lim} dự án. Nâng cấp VIP ở Cài đặt → Gói & credit để thêm.")
    execute("UPDATE interviews SET status='cancelled', updated_at=? WHERE workspace_id=? AND user_id=? "
            "AND status IN ('draft','review')", (now_iso(), ws, uid))
    iid = execute("INSERT INTO interviews(workspace_id, user_id, status, qa, current, created_at, updated_at) "
                  "VALUES (?,?,?,?,?,?,?)", (ws, uid, "draft", "[]", json.dumps(ai.FIRST_QUESTION, ensure_ascii=False),
                                             now_iso(), now_iso()))
    return _iv_out(one("SELECT * FROM interviews WHERE id=?", (iid,)))


class IvAnswerIn(BaseModel):
    answer: Any = None
    skip: bool = False


def _check_answer(q, a, skip):
    if skip or a in (None, "", []):
        if not q.get("allow_skip"):
            raise HTTPException(400, "Câu này cần trả lời")
        return None
    t = q["type"]
    if t == "multi":
        if not isinstance(a, list) or not all(isinstance(x, str) for x in a):
            raise HTTPException(400, "Chọn ít nhất 1 ý")
        return [x.strip()[:300] for x in a if x.strip()][:15] or None
    if t == "image":
        if not (isinstance(a, dict) and isinstance(a.get("file"), str) and re.fullmatch(r"[a-f0-9]{16}\.(png|jpg|webp)", a["file"])):
            raise HTTPException(400, "Tải ảnh lên trước")
        return {"file": a["file"]}
    if not isinstance(a, str):
        raise HTTPException(400, "Câu trả lời không hợp lệ")
    a = a.strip()[:3000]
    if t == "url" and q.get("key") == "website" and a:
        if not re.match(r"^https?://", a, re.I):
            a = "https://" + a
        if not re.match(r"^https?://[a-z0-9.-]+\.[a-z]{2,}(?::\d+)?(/\S*)?$", a, re.I):
            raise HTTPException(400, "Link website không hợp lệ (vd https://tenmien.vn)")
    return a or None


@app.post("/api/interview/{iid}/answer")
def interview_answer(request: Request, iid: int, body: IvAnswerIn):
    require_manager(request)
    iv = _iv_get(request, iid)
    if iv["status"] != "draft" or not iv["current"]:
        raise HTTPException(400, "Phiên phỏng vấn đã xong")
    q = json.loads(iv["current"])
    a = _check_answer(q, body.answer, body.skip)
    qa = json.loads(iv["qa"]) + [{"q": q, "a": a}]
    fields = {"qa": json.dumps(qa, ensure_ascii=False)}
    if q.get("key") == "website" and a:
        try:
            web = ai.run(iv["workspace_id"], iv["user_id"], "website", ai.WEBSITE_SYSTEM,
                         [{"type": "text", "text": f"Website: {a}"}], ai.WEBSITE_SCHEMA, effort="low", web=True, max_tokens=8000)
            fields["website"] = json.dumps(web, ensure_ascii=False) if web.get("found") else None
        except ai.AIError as e:
            if "hết" in str(e) or "ANTHROPIC" in str(e):
                _ai_err(e)
    if q.get("key") == "name":                                   # câu 2 cố định: website (không tốn lượt AI)
        return _iv_out(_iv_save(iid, current=json.dumps(ai.WEBSITE_QUESTION, ensure_ascii=False), **fields))
    return _iv_out(_iv_next(request, {**iv, **fields}, finish=len(qa) >= ai.MAX_QUESTIONS, save=fields))


@app.post("/api/interview/{iid}/back")
def interview_back(request: Request, iid: int):
    require_manager(request)
    iv = _iv_get(request, iid)
    qa = json.loads(iv["qa"])
    if not qa:
        raise HTTPException(400, "Đang ở câu đầu tiên")
    last = qa.pop()
    f = {"qa": json.dumps(qa, ensure_ascii=False), "current": json.dumps(last["q"], ensure_ascii=False),
         "status": "draft", "profile": None}
    if last["q"].get("key") == "website":
        f["website"] = None
    return _iv_out(_iv_save(iid, **f))


@app.post("/api/interview/{iid}/finish")
def interview_finish(request: Request, iid: int):
    require_manager(request)
    iv = _iv_get(request, iid)
    if iv["status"] != "draft" or len(json.loads(iv["qa"])) < 2:
        raise HTTPException(400, "Trả lời thêm vài câu rồi hãy kết thúc")
    return _iv_out(_iv_next(request, iv, finish=True))


@app.post("/api/interview/{iid}/upload")
async def interview_upload(request: Request, iid: int, file: UploadFile = File(...)):
    require_manager(request)
    iv = _iv_get(request, iid)
    ext = _IMG_TYPES.get((file.content_type or "").lower())
    if not ext:
        raise HTTPException(400, "Chỉ nhận ảnh PNG, JPG hoặc WEBP")
    data = await file.read(5 * 1024 * 1024 + 1)
    if len(data) > 5 * 1024 * 1024:
        raise HTTPException(400, "Ảnh tối đa 5MB")
    sig = {".png": b"\x89PNG", ".jpg": b"\xff\xd8", ".webp": b"RIFF"}[ext]
    if not data.startswith(sig):
        raise HTTPException(400, "File không phải ảnh hợp lệ")
    import secrets as _sec
    name = _sec.token_hex(8) + ext
    d = _iv_dir(iv["id"])
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_bytes(data)
    return {"file": name}


@app.get("/api/interview/{iid}/file/{name}")
def interview_file(request: Request, iid: int, name: str):
    _iv_get(request, iid)
    if not re.fullmatch(r"[a-f0-9]{16}\.(png|jpg|webp)", name):
        raise HTTPException(404, "Không có file")
    p = _iv_dir(iid) / name
    if not p.exists():
        raise HTTPException(404, "Không có file")
    return FileResponse(p)


class IvConfirmIn(BaseModel):
    name: str
    knowledge: str
    channels: list[ChannelIn] = []


@app.post("/api/interview/{iid}/confirm")
def interview_confirm(request: Request, iid: int, body: IvConfirmIn):
    require_manager(request)
    iv = _iv_get(request, iid)
    if iv["status"] != "review":
        raise HTTPException(400, "Chưa có hồ sơ để lưu")
    name = (body.name or "").strip()[:80]
    if not name:
        raise HTTPException(400, "Nhập tên dự án")
    knowledge = (body.knowledge or "").strip()[:200000]
    if not knowledge:
        raise HTTPException(400, "Hồ sơ trống")
    chans = _clean_channels(body.channels)
    with _proj_lock:
        bid = _new_brand(name, chans, knowledge + "\n", ws=iv["workspace_id"])
    _iv_save(iid, status="done", brand_id=bid)
    log("INFO", f"{actor(request)} tạo dự án {name} bằng phỏng vấn AI")
    return {"id": bid, "name": name}


@app.post("/api/interview/{iid}/cancel")
def interview_cancel(request: Request, iid: int):
    _iv_get(request, iid)
    _iv_save(iid, status="cancelled")
    return {"ok": True}


# ---------- đọc kênh công khai + phân tích & lịch gợi ý ----------

def _raw_brand(bid):
    b = next((x for x in read_accounts_raw()["brands"] if x["id"] == bid), None)
    if not b:
        raise HTTPException(404, "Không có dự án này")
    return b


def _ai_brand(request, bid):
    require_manager(request)
    check_brand(request, bid)
    ai.ensure_schema()
    b = _raw_brand(bid)
    if not ai.enabled():
        raise HTTPException(400, "Máy chủ chưa bật Claude API (thiếu ANTHROPIC_API_KEY).")
    return b, accounts.project_workspace(bid) or auth.current_ws(request)


@app.get("/api/brands/{bid}/ai")
def brand_ai(request: Request, bid: str):
    check_brand(request, bid)
    ai.ensure_schema()
    ws = accounts.project_workspace(bid) or auth.current_ws(request)
    return {"enabled": ai.enabled(), "used_today": ai.used_today(ws), "limit": billing.limit(ws, "ai_daily"),
            "channels": ai.latest_report(bid, "channels"), "plan": ai.latest_report(bid, "plan")}


def _bg(fn, rid):
    def go():
        try:
            fn()
        except ai.AIError as e:
            ai.finish_report(rid, error=str(e))
        except Exception as e:  # noqa: BLE001
            log("ERROR", f"AI report {rid}: {e!r}")
            ai.finish_report(rid, error="Lỗi không mong muốn, thử lại sau.")
    threading.Thread(target=go, daemon=True).start()


@app.post("/api/brands/{bid}/ai/channels")
def brand_ai_channels(request: Request, bid: str):
    b, ws = _ai_brand(request, bid)
    chans = [{"platform": p, "url": ai.channel_url(p, (c or {}).get("handle"))} for p, c in (b.get("accounts") or {}).items()
             if p in EDITABLE_PLATFORMS and (c or {}).get("handle")]
    if not chans:
        raise HTTPException(400, "Dự án chưa có link kênh. Thêm link ở Cài đặt → Dự án & kênh.")
    try:
        ai.check_quota(ws)
        rid = ai.start_report(ws, bid, "channels", actor(request))
    except ai.AIError as e:
        _ai_err(e)
    uid = user(request).get("id")

    def work():
        text = "Đọc số liệu công khai các kênh sau (dự án: " + (b.get("name") or bid) + "):\n" + \
               "\n".join(f"- {c['platform']}: {c['url']}" for c in chans)
        r = ai.run(ws, uid, "channels", ai.CHANNELS_SYSTEM, [{"type": "text", "text": text}], ai.CHANNELS_SCHEMA,
                   effort="medium", web=True)
        day = ai._vn_today()
        for c in r.get("channels") or []:
            if not c.get("found") or c.get("platform") not in b.get("accounts", {}):
                continue
            key = f"{bid}:{c['platform']}"
            for m, k in (("followers", "followers"), ("media_count", "posts_count")):
                if isinstance(c.get(k), int) and c[k] >= 0:
                    save_stat(key, day, m, c[k], "public")
        ai.finish_report(rid, r)
    _bg(work, rid)
    return {"id": rid, "status": "running"}


class PlanIn(BaseModel):
    weeks: int = 2
    note: str = ""


def _plan_context(bid, b, weeks, note):
    br = get_brand(bid) or {}
    since = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%d")
    stats_lines = []
    for p in b.get("accounts") or {}:
        key = f"{bid}:{p}"
        rows = query("SELECT day, metric, value FROM stats WHERE account_key=? AND day>=? ORDER BY day", (key, since))
        if not rows:
            stats_lines.append(f"- {p}: chưa có số liệu")
            continue
        last, total = {}, {}
        for r in rows:
            if r["metric"] in CUMULATIVE:
                last[r["metric"]] = r["value"]
            else:
                total[r["metric"]] = total.get(r["metric"], 0) + (r["value"] or 0)
        stats_lines.append(f"- {p}: mới nhất {json.dumps(last, ensure_ascii=False)}; cộng 30 ngày {json.dumps(total, ensure_ascii=False)}")
    posted = query("SELECT published_at, platform, format, title, views, reach, likes, comments, shares, saves FROM posts "
                   "WHERE brand_id=? ORDER BY published_at DESC LIMIT 25", (bid,))
    planned = query("SELECT title, planned_at, account_key, status FROM contents WHERE brand_id=? AND deleted_at IS NULL "
                    "AND planned_at >= ? AND status NOT IN ('cancelled') ORDER BY planned_at LIMIT 80", (bid, _today()))
    ch_rep = ai.latest_report(bid, "channels")
    facts = [f"- {f['label']}: {f['value']}" for f in _facts(bid, active_only=True)]
    parts = [f"Hôm nay: {ai._vn_today()}. Lập lịch cho {weeks} tuần, bắt đầu từ ngày mai.",
             f"Kênh dự án đang có: {', '.join(b.get('accounts') or {}) or '(chưa có)'}",
             "", "# Hồ sơ thương hiệu", (br.get("knowledge") or "(chưa có)")[:60000],
             "", "# Thông tin đã chốt (chỉ dùng số liệu ở đây)", "\n".join(facts) or "(không có)",
             "", "# Số liệu kênh 30 ngày (tool đang lưu)", "\n".join(stats_lines) or "(không có)"]
    if ch_rep and ch_rep["status"] == "done":
        parts += ["", f"# Số liệu công khai đọc ngày {ch_rep['created_at'][:10]}", json.dumps(ch_rep["data"], ensure_ascii=False)]
    if posted:
        parts += ["", "# Bài đã đăng gần đây (+ số liệu)", "\n".join(
            f"- {x['published_at'] or ''} {x['platform'] or ''} [{x['format'] or ''}] {(x['title'] or '')[:80]} | " +
            ", ".join(f"{m}={int(x[m])}" for m in ('views', 'reach', 'likes', 'comments', 'shares', 'saves') if x[m] is not None)
            for x in posted)]
    parts += ["", "# Lịch đã có (đừng trùng)", "\n".join(f"- {x['planned_at']} {x['account_key'] or ''} {x['title']} ({x['status']})"
                                                        for x in planned) or "(trống)"]
    lr_block = learning.prompt_block(bid)
    if lr_block:
        parts += ["", lr_block]
    gd_block = gdrive.context_block(bid)
    if gd_block:
        parts += ["", gd_block]
    if note.strip():
        parts += ["", "# Yêu cầu thêm của người dùng", note.strip()[:2000]]
    return "\n".join(parts)


@app.post("/api/brands/{bid}/ai/plan")
def brand_ai_plan(request: Request, bid: str, body: PlanIn):
    b, ws = _ai_brand(request, bid)
    weeks = max(1, min(4, int(body.weeks or 2)))
    if not b.get("accounts"):
        raise HTTPException(400, "Dự án chưa có kênh nào.")
    try:
        ai.check_quota(ws)
        rid = ai.start_report(ws, bid, "plan", actor(request))
    except ai.AIError as e:
        _ai_err(e)
    uid = user(request).get("id")
    text = _plan_context(bid, b, weeks, body.note or "")

    def work():
        r = ai.run(ws, uid, "plan", ai.PLAN_SYSTEM, [{"type": "text", "text": text}], ai.PLAN_SCHEMA, effort="high",
                   max_tokens=32000)
        r["items"] = ai.clean_plan_items(r.get("items"), list(b.get("accounts") or {}))
        r["weeks"] = weeks
        ai.finish_report(rid, r)
    _bg(work, rid)
    return {"id": rid, "status": "running"}


class PlanAcceptIn(BaseModel):
    indexes: list[int]


@app.post("/api/brands/{bid}/ai/plan/{rid}/accept")
def brand_ai_plan_accept(request: Request, bid: str, rid: int, body: PlanAcceptIn):
    require_manager(request)
    check_brand(request, bid)
    r = one("SELECT * FROM ai_reports WHERE id=? AND brand_id=? AND kind='plan' AND status='done'", (rid, bid))
    if not r:
        raise HTTPException(404, "Không có bản kế hoạch này")
    data = json.loads(r["data"])
    items = data.get("items") or []
    accepted = set(data.get("accepted") or [])
    accs = _raw_brand(bid).get("accounts") or {}
    made = []
    for i in sorted(set(body.indexes)):
        if i < 0 or i >= len(items) or i in accepted:
            continue
        it = items[i]
        brief = it["brief"] + (f"\n\nGợi ý mở đầu caption: {it['caption_idea']}" if it.get("caption_idea") else "") + \
            (f"\nMục tiêu: {it['goal']}" if it.get("goal") else "")
        xid = execute(
            "INSERT INTO contents(title, brief, brand_id, account_key, planned_at, status, format, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (it["title"], brief, bid, f"{bid}:{it['platform']}" if it["platform"] in accs else None,
             f"{it['date']}T{it['time']}", "idea", it.get("format") if it.get("format") in posts_mod.FORMATS else None, now_iso(), now_iso()))
        record("content", xid, bid, actor(request), "create", it["title"] + " (từ lịch AI gợi ý)")
        accepted.add(i)
        made.append(xid)
    data["accepted"] = sorted(accepted)
    execute("UPDATE ai_reports SET data=?, updated_at=? WHERE id=?", (json.dumps(data, ensure_ascii=False), now_iso(), rid))
    return {"created": len(made), "ids": made}



# ---------- giao việc viết cho AI: kịch bản / carousel / caption -> duyệt / làm lại / chốt ----------
WORK_STATUS_VI = {"running": "AI đang viết", "review": "Chờ duyệt", "approved": "Đã chốt", "error": "Lỗi"}
_FMT_KIND = {"video_ngan": "video", "video": "video", "live": "video", "story": "video", "carousel": "carousel", "anh": "carousel"}


def _work_get(request, wid_):
    w = one("SELECT * FROM ai_works WHERE id=?", (wid_,))
    if not w:
        raise HTTPException(404, "Không có việc này")
    check_brand(request, w["brand_id"])
    return w


def _cur_version(w, vs):
    """Bản đang hiển thị: bản đã chốt, không có thì bản cuối."""
    return next((v for v in vs if v["n"] == w["approved_version"]), None) or (vs[-1] if vs else None)


def _has_body(w):
    d = (_cur_version(w, json.loads(w["versions"] or "[]")) or {}).get("data") or {} if w else {}
    return bool(d.get("script") or d.get("slides"))


def _full_caption(d):
    return d["caption"] + ("\n\n" + " ".join(d["hashtags"]) if d["hashtags"] else "")


def _reopen_work(w):
    """Bỏ chốt: bản đã chốt vẫn phải là bản đang hiển thị (đưa lên cuối nếu có bản mới hơn)."""
    if not w or w["status"] != "approved":
        return
    vs = json.loads(w["versions"] or "[]")
    v = _cur_version(w, vs)
    if v and v is not vs[-1]:
        vs.append({**v, "n": vs[-1]["n"] + 1})
    execute("UPDATE ai_works SET status='review', versions=?, approved_version=NULL, approved_by=NULL, approved_at=NULL, updated_at=? "
            "WHERE id=?", (json.dumps(vs, ensure_ascii=False), now_iso(), w["id"]))


def _work_not_running(w):
    if w and w["status"] == "running":
        raise HTTPException(409, "AI đang viết bài này, đợi xong rồi sửa")


def _work_out(w, full=True):
    vs = json.loads(w["versions"] or "[]")
    o = {k: w[k] for k in ("id", "brand_id", "content_id", "kind", "length", "title", "request", "status", "approved_version",
                           "approved_by", "approved_at", "error", "created_by", "created_at", "updated_at")}
    o["kind_name"] = ai.WORK_KINDS.get(w["kind"], w["kind"])
    o["status_name"] = WORK_STATUS_VI.get(w["status"], w["status"])
    o["version_count"] = len(vs)
    o["redo_left"] = max(0, ai.MAX_VERSIONS - len(vs))
    if full:
        o["versions"] = vs
    else:
        cur = vs[-1]["data"] if vs and vs[-1].get("data") else {}
        o["preview"] = (cur.get("hook") or cur.get("caption") or "")[:160]
    return o


def _work_context(w, vs, feedback):
    br = get_brand(w["brand_id"]) or {}
    facts = [f"- {f['label']}: {f['value']}" for f in _facts(w["brand_id"], active_only=True)]
    blocks = [{"type": "text", "cache_control": {"type": "ephemeral"},
               "text": "\n".join(["# Hồ sơ thương hiệu", (br.get("knowledge") or "(chưa có)")[:60000], "",
                                  "# Thông tin đã chốt (chỉ dùng số liệu ở đây)", "\n".join(facts) or "(không có)"]
                                 + (["", gdrive.context_block(w["brand_id"])] if gdrive.context_block(w["brand_id"]) else []))}]
    L = [f"Hôm nay: {ai._vn_today()}.", f"Loại việc: {w['kind']} ({ai.WORK_KINDS.get(w['kind'])}). Độ dài: {ai.WORK_LENGTHS.get(w['length'], 'vừa')}."]
    if w["content_id"]:
        c = one("SELECT * FROM contents WHERE id=?", (w["content_id"],))
        if c:
            L += ["", "# Bài trong lịch", f"Tiêu đề: {c['title']}", f"Kênh: {(c['account_key'] or '').split(':')[-1] or 'chưa chọn'}",
                  f"Định dạng: {c['format'] or 'chưa chọn'}", f"Ngày đăng: {c['planned_at'] or 'chưa có'}", f"Brief: {c['brief'] or ''}"]
    L += ["", "# Yêu cầu", w["request"] or w["title"]]
    ok_caps = query("SELECT versions, approved_version FROM ai_works WHERE brand_id=? AND status='approved' AND id<>? "
                    "ORDER BY approved_at DESC LIMIT 3", (w["brand_id"], w["id"]))
    ex = []
    for r in ok_caps:
        v = next((x for x in json.loads(r["versions"]) if x["n"] == r["approved_version"]), None)
        if v and v.get("data", {}).get("caption"):
            ex.append("- " + v["data"]["caption"][:600].replace("\n", " "))
    if ex:
        L += ["", "# Caption đã được chốt trước đây (tham khảo giọng văn, không lặp ý)"] + ex
    lr_block = learning.prompt_block(w["brand_id"])
    if lr_block:
        L += ["", lr_block]
    if vs:
        last = vs[-1]
        L += ["", f"# Bản trước (bản {last['n']})", json.dumps(last.get("data") or {}, ensure_ascii=False),
              "", "# Góp ý của người dùng cho bản trước — viết lại theo góp ý", feedback or "(viết phương án khác)"]
    blocks.append({"type": "text", "text": "\n".join(L)})
    return blocks


def _work_generate(w, feedback, who, uid):
    vs = json.loads(w["versions"] or "[]")
    ws = w["workspace_id"]
    content = _work_context(w, vs, feedback)

    def go():
        try:
            d = ai.run(ws, uid, "work_" + w["kind"], ai.WORK_SYSTEM, content, ai.WORK_SCHEMA, effort="medium")
            row = one("SELECT versions FROM ai_works WHERE id=? AND status='running'", (w["id"],))
            if not row:                      # việc đã bị xóa trong lúc AI viết
                return
            cur = json.loads(row["versions"])
            cur.append({"n": len(cur) + 1, "data": ai.clean_work(d, w["kind"]), "feedback": feedback or "",
                        "created_at": now_iso(), "created_by": who})
            execute("UPDATE ai_works SET status='review', versions=?, error=NULL, updated_at=? WHERE id=? AND status='running'",
                    (json.dumps(cur, ensure_ascii=False), now_iso(), w["id"]))
            record("work", w["id"], w["brand_id"], "AI", "comment", f"AI viết xong bản {len(cur)}")
        except ai.AIError as e:
            execute("UPDATE ai_works SET status=?, error=?, updated_at=? WHERE id=? AND status='running'",
                    ("review" if vs else "error", str(e), now_iso(), w["id"]))
        except Exception as e:  # noqa: BLE001
            log("ERROR", f"AI work {w['id']}: {e!r}")
            execute("UPDATE ai_works SET status=?, error=?, updated_at=? WHERE id=? AND status='running'",
                    ("review" if vs else "error", "Lỗi không mong muốn, thử lại sau.", now_iso(), w["id"]))
    threading.Thread(target=go, daemon=True).start()


class WorkIn(BaseModel):
    brand_id: Optional[str] = None
    content_id: Optional[int] = None
    task_id: Optional[int] = None
    kind: Optional[str] = None
    length: str = "medium"
    request: str = ""


@app.post("/api/works")
def create_work(request: Request, body: WorkIn):
    require_manager(request)
    ai.ensure_schema()
    c = None
    if body.content_id:
        c = _get("contents", body.content_id, request)
        bid = c["brand_id"]
    else:
        bid = body.brand_id
    if not bid:
        raise HTTPException(400, "Chọn dự án")
    check_brand(request, bid)
    _raw_brand(bid)
    if body.task_id and _get("tasks", body.task_id, request)["brand_id"] != bid:
        raise HTTPException(400, "Việc này thuộc dự án khác")
    if not ai.enabled():
        raise HTTPException(400, "Máy chủ chưa bật Claude API (thiếu ANTHROPIC_API_KEY).")
    kind = body.kind or (_FMT_KIND.get(c["format"], "caption") if c else "caption")
    if kind not in ai.WORK_KINDS:
        raise HTTPException(400, f"Loại việc chỉ nhận: {', '.join(ai.WORK_KINDS)}")
    length = body.length if body.length in ai.WORK_LENGTHS else "medium"
    req = (body.request or "").strip()[:4000]
    if not req and not c:
        raise HTTPException(400, "Ghi yêu cầu (vd: video giới thiệu món mới, vui vẻ)")
    title = (c["title"] if c else req.split("\n")[0])[:120]
    ws = accounts.project_workspace(bid) or auth.current_ws(request)
    try:
        ai.check_quota(ws)
    except ai.AIError as e:
        _ai_err(e)
    wid_ = execute("INSERT INTO ai_works(workspace_id, brand_id, content_id, task_id, kind, length, title, request, status, created_by, "
                   "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (ws, bid, c["id"] if c else None, body.task_id, kind, length, title, req, "running", actor(request), now_iso(), now_iso()))
    record("work", wid_, bid, actor(request), "create", title)
    if c:
        record("content", c["id"], bid, actor(request), "comment", f"Giao AI viết ({ai.WORK_KINDS[kind]}) — việc AI #{wid_}")
    _work_generate(one("SELECT * FROM ai_works WHERE id=?", (wid_,)), "", "AI", user(request).get("id"))
    return _work_out(one("SELECT * FROM ai_works WHERE id=?", (wid_,)))


@app.get("/api/works")
def list_works(request: Request, brand_id: Optional[str] = None, content_id: Optional[int] = None, status: Optional[str] = None):
    ai.ensure_schema()
    params = []
    sql = "SELECT * FROM ai_works WHERE 1=1" + _scope(request, brand_id, "brand_id", params)
    if content_id:
        sql += " AND content_id=?"
        params.append(content_id)
    if status:
        sql += " AND status=?"
        params.append(status)
    return [_work_out(w, full=False) for w in query(sql + " ORDER BY id DESC LIMIT 200", params)]


@app.get("/api/works/{wid_}")
def get_work(request: Request, wid_: int):
    return _work_out(_work_get(request, wid_))


class RedoIn(BaseModel):
    feedback: str = ""


@app.post("/api/works/{wid_}/redo")
def redo_work(request: Request, wid_: int, body: RedoIn):
    require_manager(request)
    w = _work_get(request, wid_)
    if w["status"] == "running":
        raise HTTPException(400, "AI đang viết, chờ xong đã")
    if w["status"] == "approved":
        raise HTTPException(400, "Việc đã chốt. Bỏ chốt trước nếu muốn làm lại.")
    vs = json.loads(w["versions"] or "[]")
    if len(vs) >= ai.MAX_VERSIONS:
        raise HTTPException(400, f"Đã làm lại tối đa {ai.MAX_VERSIONS} bản. Tạo việc mới nếu cần.")
    fb = (body.feedback or "").strip()[:3000]
    try:
        ai.check_quota(w["workspace_id"])
    except ai.AIError as e:
        _ai_err(e)
    if not execute_count("UPDATE ai_works SET status='running', error=NULL, updated_at=? WHERE id=? AND status=?", (now_iso(), wid_, w["status"])):
        raise HTTPException(409, "AI đang viết, chờ xong đã")
    record("work", wid_, w["brand_id"], actor(request), "comment", "Yêu cầu làm lại" + (f": {fb}" if fb else ""))
    _work_generate(one("SELECT * FROM ai_works WHERE id=?", (wid_,)), fb, actor(request), user(request).get("id"))
    return _work_out(one("SELECT * FROM ai_works WHERE id=?", (wid_,)))


class ApproveIn(BaseModel):
    version: Optional[int] = None
    data: Optional[dict] = None          # người dùng sửa tay trước khi chốt (caption, hashtags, comments...)


@app.post("/api/works/{wid_}/approve")
def approve_work(request: Request, wid_: int, body: ApproveIn):
    require_manager(request)
    w = _work_get(request, wid_)
    if w["status"] != "review":
        raise HTTPException(400, "Chỉ chốt được việc đang chờ duyệt")
    vs = json.loads(w["versions"])
    n = body.version or len(vs)
    v = next((x for x in vs if x["n"] == n), None)
    if not v:
        raise HTTPException(400, "Không có bản này")
    if body.data:
        v["data"] = ai.clean_work({**v["data"], **body.data}, w["kind"])
        v["edited_by"] = actor(request)
    who = actor(request)
    c = one("SELECT * FROM contents WHERE id=? AND deleted_at IS NULL", (w["content_id"],)) if w["content_id"] else None
    d = v["data"]
    _check_publishable(d.get("caption"), c and c["status"] not in ("posted", "cancelled") and c["checklist"],
                       bool(d.get("script") or d.get("slides")), (d.get("hook"), d.get("cta")))
    execute("UPDATE ai_works SET status='approved', versions=?, approved_version=?, approved_by=?, approved_at=?, updated_at=? "
            "WHERE id=?", (json.dumps(vs, ensure_ascii=False), n, who, now_iso(), now_iso(), wid_))
    record("work", wid_, w["brand_id"], who, "comment", f"Đã chốt bản {n}")
    if c:
        if c["status"] not in ("posted", "cancelled"):
            execute("UPDATE contents SET caption=?, status='ready', approved_by=?, approved_at=?, updated_at=? WHERE id=?",
                    (_full_caption(d), who, now_iso(), now_iso(), c["id"]))
            record("content", c["id"], c["brand_id"], who, "comment", f"Chốt nội dung AI (việc #{wid_}, bản {n}) → caption + Đã duyệt")
    return _work_out(one("SELECT * FROM ai_works WHERE id=?", (wid_,)))


@app.post("/api/works/{wid_}/unapprove")
def unapprove_work(request: Request, wid_: int):
    require_manager(request)
    w = _work_get(request, wid_)
    if w["status"] != "approved":
        raise HTTPException(400, "Việc chưa chốt")
    _reopen_work(w)
    if w["content_id"] and execute_count("UPDATE contents SET status='review', approved_by=NULL, approved_at=NULL, updated_at=? "
                                         "WHERE id=? AND status='ready' AND deleted_at IS NULL", (now_iso(), w["content_id"])):
        record("content", w["content_id"], w["brand_id"], actor(request), "change", "Bỏ chốt nội dung → bài quay lại Chờ duyệt")
    record("work", wid_, w["brand_id"], actor(request), "comment", "Bỏ chốt")
    return _work_out(one("SELECT * FROM ai_works WHERE id=?", (wid_,)))


@app.delete("/api/works/{wid_}")
def delete_work(request: Request, wid_: int):
    require_manager(request)
    w = _work_get(request, wid_)
    execute("DELETE FROM ai_works WHERE id=?", (wid_,))
    log("INFO", f"{actor(request)} xóa việc AI #{wid_} ({w['title']})")
    return {"ok": True}


@app.get("/api/works/{wid_}/download")
def download_work(request: Request, wid_: int):
    w = _work_get(request, wid_)
    if w["status"] != "approved":
        raise HTTPException(400, "Chốt xong mới tải về được")
    v = next(x for x in json.loads(w["versions"]) if x["n"] == w["approved_version"])
    name = (slug(w["title"]) or "noi_dung")[:60] + f"_{wid_}.md"
    from fastapi.responses import Response
    return Response(ai.work_markdown(w, v).encode("utf-8"), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------------------------------------------------------------- giai đoạn 5: giọng đọc (ElevenLabs) & video (Veo) + ghép

def _media_get(request, jid):
    media.ensure_schema()
    j = one("SELECT * FROM media_jobs WHERE id=?", (jid,))
    if not j:
        raise HTTPException(404, "Không có việc giọng/video này")
    check_brand(request, j["brand_id"])
    return j


def _media_out(j, full=True):
    vs = json.loads(j["versions"] or "[]")
    cfg = json.loads(j["config_json"] or "{}")
    o = {k: j[k] for k in ("id", "workspace_id", "brand_id", "work_id", "content_id", "kind", "title", "status",
                           "progress", "quote_credits", "is_free_redo", "paid_runs", "free_redo_used",
                           "approved_version", "approved_by", "approved_at", "error", "created_by", "created_at", "updated_at")}
    o["status_name"] = media.STATUS_VI.get(j["status"], j["status"])
    o["config"] = cfg
    o["version_count"] = len(vs)
    o["redo_left"] = max(0, media.MAX_MEDIA_VERSIONS - len(vs))
    o["balance"] = billing.balance(j["workspace_id"])
    o["free_redo_available"] = (
        j["paid_runs"] >= 1 and j["free_redo_used"] < int(billing.config()["media_pricing"].get("free_redo", 1))
    )
    if full:
        o["script_text"] = j["script_text"]
        o["scenes"] = json.loads(j["scenes_json"] or "[]")
        o["versions"] = vs
        o["pending_feedback"] = j["pending_feedback"] or ""
        if j["paid_runs"] >= 1:
            o["next_redo_quote"] = media.redo_quote(j)
    else:
        o["latest_asset_id"] = vs[-1]["asset_id"] if vs else None
    return o


def _check_media_providers(kind, cfg):
    if kind == "voice":
        if not media.elevenlabs_enabled():
            raise HTTPException(400, "Máy chủ chưa bật ElevenLabs API (thiếu ELEVENLABS_API_KEY trong .env).")
    else:
        if not media.veo_enabled():
            raise HTTPException(400, "Máy chủ chưa bật Veo API (thiếu GEMINI_API_KEY hoặc VEO_API_KEY trong .env).")
        if cfg.get("include_voice") and not media.elevenlabs_enabled():
            raise HTTPException(400, "Video có bật giọng đọc nhưng máy chủ chưa có ELEVENLABS_API_KEY. Thêm key hoặc tắt tùy chọn giọng đọc.")
        if not media.ffmpeg_path():
            raise HTTPException(400, "Máy chủ chưa cài ffmpeg để ghép video.")


@app.get("/api/media/capabilities")
def media_capabilities(request: Request):
    media.ensure_schema()
    c = media.capabilities()
    c["voices"] = media.list_voices()
    ws = auth.current_ws(request)
    c["balance"] = billing.balance(ws) if ws else 0
    return c


@app.get("/api/media/voices")
def media_voices(request: Request):
    return media.list_voices()


class VoicePreviewIn(BaseModel):
    voice_id: str = "edge:vi-VN-HoaiMyNeural:+0%"
    text: str = ""


@app.post("/api/media/voice-preview")
def media_voice_preview(request: Request, body: VoicePreviewIn):
    """Nghe thử giọng đọc Microsoft Edge miễn phí (trả thẳng file MP3 để phát trên trình duyệt)."""
    from fastapi.responses import Response
    try:
        mp3 = media.preview_voice(body.voice_id, body.text)
    except media.MediaError as e:
        raise HTTPException(400, str(e))
    return Response(content=mp3, media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=3600"})


class MediaQuoteIn(BaseModel):
    kind: str = "video"
    config: dict = {}
    script_text: str = ""
    job_id: Optional[int] = None


@app.post("/api/media/quote")
def media_quote_api(request: Request, body: MediaQuoteIn):
    media.ensure_schema()
    try:
        if body.job_id:
            j = _media_get(request, body.job_id)
            q = media.redo_quote(j, body.config)
            ws = j["workspace_id"]
        else:
            q = media.quote(body.kind, body.config, text=body.script_text)
            ws = auth.current_ws(request)
    except media.MediaError as e:
        raise HTTPException(400, str(e))
    q["balance"] = billing.balance(ws) if ws else 0
    q["enough_credit"] = billing._internal(ws) or (q["balance"] >= q["total_credits"])
    return q


class MediaJobIn(BaseModel):
    brand_id: Optional[str] = None
    work_id: Optional[int] = None
    content_id: Optional[int] = None
    kind: str = "video"
    title: str = ""
    script_text: str = ""
    scenes: Optional[list] = None
    config: dict = {}


@app.post("/api/media/jobs")
def create_media_job(request: Request, body: MediaJobIn):
    require_manager(request)
    media.ensure_schema()
    if body.kind not in ("voice", "video"):
        raise HTTPException(400, "Loại chỉ nhận: voice hoặc video")
    bid = body.brand_id
    cid = body.content_id
    title = (body.title or "").strip()[:140]
    script_text = (body.script_text or "").strip()[:6000]
    scenes = [x for x in body.scenes or [] if isinstance(x, dict)]
    cfg_in = dict(body.config or {})

    if body.work_id:
        w = _work_get(request, body.work_id)
        bid = w["brand_id"]
        cid = cid or w["content_id"]
        vs = json.loads(w["versions"] or "[]")
        v = next((x for x in vs if x["n"] == (w["approved_version"] or (vs[-1]["n"] if vs else 0))), None)
        d = (v or {}).get("data") or {}
        if not title:
            title = (d.get("title") or w["title"])[:140]
        if not scenes and d.get("script"):
            scenes = d["script"]
        if not script_text:
            if scenes:
                script_text = "\n".join((sc.get("voiceover") or "").strip() for sc in scenes if (sc.get("voiceover") or "").strip())
            else:
                script_text = (d.get("hook") or "") + ("\n" + d.get("caption", "") if d.get("caption") else "")
            script_text = script_text.strip()[:6000]
        if d.get("cta") and not cfg_in.get("cta_text"):
            cfg_in["cta_text"] = d["cta"][:140]
        if scenes and "duration" not in cfg_in and body.kind == "video":
            tot = sum(media._int(sc.get("seconds")) or 4 for sc in scenes)
            cfg_in["duration"] = min(media.DURATIONS, key=lambda x: abs(x - tot))

    if not bid:
        raise HTTPException(400, "Chọn dự án")
    check_brand(request, bid)
    _raw_brand(bid)
    cid = _check_refs({"content_id": cid}, bid)["content_id"]
    if not title:
        title = ("Giọng đọc" if body.kind == "voice" else "Video") + " mới"
    if body.kind == "voice" and not script_text:
        raise HTTPException(400, "Nhập lời đọc để tạo giọng đọc")
    try:
        media.check_safety(title + "\n" + script_text + "\n" + json.dumps(scenes, ensure_ascii=False))
        q = media.quote(body.kind, cfg_in, text=script_text)
    except media.MediaError as e:
        raise HTTPException(400, str(e))

    ws = accounts.project_workspace(bid) or auth.current_ws(request)
    jid = execute(
        "INSERT INTO media_jobs(workspace_id, brand_id, work_id, content_id, kind, title, script_text, scenes_json, "
        "config_json, status, quote_credits, is_free_redo, base_duration, base_quality, base_include_voice, "
        "created_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (ws, bid, body.work_id, cid, body.kind, title, script_text, json.dumps(scenes, ensure_ascii=False),
         json.dumps(q["config"], ensure_ascii=False), "quoted", q["total_credits"], 0,
         q["duration"], q["quality"], 1 if q["config"]["include_voice"] else 0,
         actor(request), now_iso(), now_iso()),
    )
    record("media", jid, bid, actor(request), "create", f"Báo giá {body.kind}: {q['total_credits']} credit")
    out = _media_out(one("SELECT * FROM media_jobs WHERE id=?", (jid,)))
    out["quote"] = q
    return out


@app.get("/api/media/jobs")
def list_media_jobs(request: Request, brand_id: Optional[str] = None, work_id: Optional[int] = None,
                    content_id: Optional[int] = None, kind: Optional[str] = None, status: Optional[str] = None):
    media.ensure_schema()
    params = []
    sql = "SELECT * FROM media_jobs WHERE 1=1" + _scope(request, brand_id, "brand_id", params)
    if work_id:
        sql += " AND work_id=?"
        params.append(work_id)
    if content_id:
        sql += " AND content_id=?"
        params.append(content_id)
    if kind:
        sql += " AND kind=?"
        params.append(kind)
    if status:
        sql += " AND status=?"
        params.append(status)
    return [_media_out(j, full=False) for j in query(sql + " ORDER BY id DESC LIMIT 200", params)]


@app.get("/api/media/jobs/{jid}")
def get_media_job(request: Request, jid: int):
    return _media_out(_media_get(request, jid), full=True)


class MediaPatchIn(BaseModel):
    title: Optional[str] = None
    script_text: Optional[str] = None
    config: Optional[dict] = None


@app.patch("/api/media/jobs/{jid}")
def patch_media_job(request: Request, jid: int, body: MediaPatchIn):
    require_manager(request)
    j = _media_get(request, jid)
    if j["status"] not in ("quoted", "error", "cancelled"):
        raise HTTPException(400, "Chỉ sửa được khi đang chờ đồng ý báo giá, lỗi hoặc đã hủy")
    title = (body.title.strip()[:140] if body.title is not None else j["title"])
    txt = (body.script_text.strip()[:6000] if body.script_text is not None else j["script_text"])
    cfg = {**json.loads(j["config_json"] or "{}"), **(body.config or {})}
    try:
        media.check_safety(title + "\n" + txt)
        q = media.redo_quote(j, cfg) if j["paid_runs"] >= 1 else media.quote(j["kind"], cfg, text=txt)
    except media.MediaError as e:
        raise HTTPException(400, str(e))
    execute(
        "UPDATE media_jobs SET title=?, script_text=?, config_json=?, quote_credits=?, is_free_redo=?, status='quoted', error=NULL, updated_at=? WHERE id=?",
        (title, txt, json.dumps(q["config"], ensure_ascii=False), q["total_credits"], 1 if q["is_free_redo"] else 0, now_iso(), jid),
    )
    out = _media_out(one("SELECT * FROM media_jobs WHERE id=?", (jid,)))
    out["quote"] = q
    return out


def _start_media_run(request, j, q, feedback):
    cfg = q["config"]
    _check_media_providers(j["kind"], cfg)
    try:
        media.check_safety((j["title"] or "") + "\n" + (j["script_text"] or "") + "\n" + (feedback or ""))
        media.check_concurrency(j["workspace_id"])
    except media.MediaError as e:
        raise HTTPException(400, str(e))
    credits_needed = int(q["total_credits"])
    hold_id = None
    # giành quyền chạy trước: bấm 2 lần liền nhau chỉ 1 lượt được chạy
    if not execute_count("UPDATE media_jobs SET status='running', progress='Đang khởi chạy…', updated_at=? WHERE id=? AND status=?",
                         (now_iso(), j["id"], j["status"])):
        raise HTTPException(409, "Việc này đang chạy rồi")
    if credits_needed > 0:
        ver_next = len(json.loads(j["versions"] or "[]")) + 1
        note = f"Tạo {'giọng đọc' if j['kind'] == 'voice' else 'video'} #{j['id']} (bản {ver_next}, {cfg['duration']}s)"
        try:
            hold_id = billing.hold(j["workspace_id"], credits_needed, ref=f"media:{j['id']}:v{ver_next}", note=note, actor=actor(request))
        except billing.NotEnoughCredit:
            execute("UPDATE media_jobs SET status=?, progress=? WHERE id=?", (j["status"], j["progress"], j["id"]))
            bal = billing.balance(j["workspace_id"])
            raise HTTPException(402, f"Không đủ credit (cần {credits_needed}, hiện có {bal}). Mua thêm credit ở mục Thanh toán.")
    execute(
        "UPDATE media_jobs SET status='running', progress='Đang khởi chạy…', config_json=?, quote_credits=?, is_free_redo=?, "
        "hold_id=?, pending_feedback=?, error=NULL, updated_at=? WHERE id=?",
        (json.dumps(cfg, ensure_ascii=False), credits_needed, 1 if q["is_free_redo"] else 0,
         hold_id, feedback or "", now_iso(), j["id"]),
    )
    record("media", j["id"], j["brand_id"], actor(request), "comment",
           f"Bắt đầu tạo ({'miễn phí làm lại' if q['is_free_redo'] else f'giữ tạm {credits_needed} credit'})")
    media.run_job_async(j["id"], cfg, feedback or "", actor(request), user(request).get("id"),
                        hold_id, credits_needed, bool(q["is_free_redo"]))
    return _media_out(one("SELECT * FROM media_jobs WHERE id=?", (j["id"],)))


@app.post("/api/media/jobs/{jid}/confirm")
def confirm_media_job(request: Request, jid: int):
    require_manager(request)
    j = _media_get(request, jid)
    if j["status"] not in ("quoted", "error", "cancelled"):
        raise HTTPException(400, "Việc này không ở trạng thái chờ đồng ý báo giá, lỗi hoặc đã hủy")
    cfg = json.loads(j["config_json"] or "{}")
    q = media.redo_quote(j, cfg) if j["paid_runs"] >= 1 else media.quote(j["kind"], cfg, text=j["script_text"])
    return _start_media_run(request, j, q, j["pending_feedback"] or "")


class MediaRedoIn(BaseModel):
    feedback: str = ""
    config: Optional[dict] = None
    confirm: bool = False


@app.post("/api/media/jobs/{jid}/redo")
def redo_media_job(request: Request, jid: int, body: MediaRedoIn):
    require_manager(request)
    j = _media_get(request, jid)
    if j["status"] == "running":
        raise HTTPException(400, "Đang tạo, chờ xong đã")
    if j["status"] == "approved":
        raise HTTPException(400, "Đã chốt. Bỏ chốt trước nếu muốn làm lại.")
    vs = json.loads(j["versions"] or "[]")
    if len(vs) >= media.MAX_MEDIA_VERSIONS:
        raise HTTPException(400, f"Đã làm lại tối đa {media.MAX_MEDIA_VERSIONS} bản.")
    fb = (body.feedback or "").strip()[:2000]
    try:
        q = media.redo_quote(j, body.config)
    except media.MediaError as e:
        raise HTTPException(400, str(e))
    if body.confirm or q["total_credits"] == 0:
        return _start_media_run(request, j, q, fb)
    execute(
        "UPDATE media_jobs SET status='quoted', config_json=?, quote_credits=?, is_free_redo=?, pending_feedback=?, error=NULL, updated_at=? WHERE id=?",
        (json.dumps(q["config"], ensure_ascii=False), q["total_credits"], 1 if q["is_free_redo"] else 0, fb, now_iso(), jid),
    )
    out = _media_out(one("SELECT * FROM media_jobs WHERE id=?", (jid,)))
    out["quote"] = q
    return out


class MediaApproveIn(BaseModel):
    version: Optional[int] = None


@app.post("/api/media/jobs/{jid}/approve")
def approve_media_job(request: Request, jid: int, body: MediaApproveIn):
    require_manager(request)
    j = _media_get(request, jid)
    if j["status"] != "review":
        raise HTTPException(400, "Chỉ chốt được việc đang chờ duyệt")
    vs = json.loads(j["versions"] or "[]")
    n = body.version or (vs[-1]["n"] if vs else 0)
    v = next((x for x in vs if x["n"] == n), None)
    if not v:
        raise HTTPException(400, "Không có bản này")
    who = actor(request)
    execute(
        "UPDATE media_jobs SET status='approved', approved_version=?, approved_by=?, approved_at=?, updated_at=? WHERE id=?",
        (n, who, now_iso(), now_iso(), jid),
    )
    record("media", jid, j["brand_id"], who, "comment", f"Đã chốt bản {n}")
    if j["content_id"]:
        record("content", j["content_id"], j["brand_id"], who, "comment",
               f"Đã chốt {'giọng đọc' if j['kind'] == 'voice' else 'video'} (việc media #{jid}, bản {n})")
    return _media_out(one("SELECT * FROM media_jobs WHERE id=?", (jid,)))


@app.post("/api/media/jobs/{jid}/unapprove")
def unapprove_media_job(request: Request, jid: int):
    require_manager(request)
    j = _media_get(request, jid)
    if j["status"] != "approved":
        raise HTTPException(400, "Việc chưa chốt")
    execute(
        "UPDATE media_jobs SET status='review', approved_version=NULL, approved_by=NULL, approved_at=NULL, updated_at=? WHERE id=?",
        (now_iso(), jid),
    )
    record("media", jid, j["brand_id"], actor(request), "comment", "Bỏ chốt")
    return _media_out(one("SELECT * FROM media_jobs WHERE id=?", (jid,)))


@app.post("/api/media/jobs/{jid}/cancel")
def cancel_media_job(request: Request, jid: int):
    require_manager(request)
    j = _media_get(request, jid)
    if j["status"] != "quoted":
        raise HTTPException(400, "Chỉ hủy được việc đang chờ đồng ý báo giá")
    if j["hold_id"]:
        billing.release(j["hold_id"], reason=f"Hủy việc media #{jid}")
    vs = json.loads(j["versions"] or "[]")
    cfg = vs[-1].get("config") if vs else None          # hủy lần làm lại: trả cấu hình về đúng bản gần nhất
    cfg = json.dumps(cfg, ensure_ascii=False) if cfg and cfg.get("duration") else j["config_json"]
    execute("UPDATE media_jobs SET status=?, hold_id=NULL, pending_feedback=NULL, config_json=?, updated_at=? WHERE id=?",
            ("review" if vs else "cancelled", cfg, now_iso(), jid))
    return _media_out(one("SELECT * FROM media_jobs WHERE id=?", (jid,)))


@app.delete("/api/media/jobs/{jid}")
def delete_media_job(request: Request, jid: int):
    require_manager(request)
    j = _media_get(request, jid)
    if j["status"] == "running":
        raise HTTPException(400, "Đang tạo, không xóa được lúc này")
    if j["hold_id"]:
        billing.release(j["hold_id"], reason=f"Xóa việc media #{jid}")
    for a in query("SELECT * FROM media_assets WHERE job_id=?", (jid,)):
        p = media.asset_path(a)
        if p and p.exists():
            try:
                p.unlink()
            except OSError:
                pass
    execute("DELETE FROM media_assets WHERE job_id=?", (jid,))
    execute("DELETE FROM media_jobs WHERE id=?", (jid,))
    return {"ok": True}


@app.get("/api/media/assets/{aid}")
def get_media_asset(request: Request, aid: int, download: int = 0):
    media.ensure_schema()
    a = one("SELECT * FROM media_assets WHERE id=?", (aid,))
    if not a:
        raise HTTPException(404, "Không có file media này")
    check_brand(request, a["brand_id"])
    p = media.asset_path(a)
    if not p or not p.exists():
        raise HTTPException(404, "File media không còn trên máy chủ (có thể đã quá hạn 90 ngày)")
    headers = {}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="{a["filename"]}"'
    return FileResponse(p, media_type=a["mime"], headers=headers)


# ---------------------------------------------------------------- giai đoạn 6: OAuth kết nối kênh, theo dõi bài đã đăng & tự học

@app.get("/api/brands/{bid}/oauth")
def brand_oauth_list(request: Request, bid: str):
    check_brand(request, bid)
    oauth.ensure_schema()
    return {
        "providers": oauth.providers_status(),
        "connections": oauth.list_connections(bid),
    }


@app.post("/api/brands/{bid}/oauth/{platform}/start")
def brand_oauth_start(request: Request, bid: str, platform: str):
    require_manager(request)
    check_brand(request, bid)
    _raw_brand(bid)
    oauth.ensure_schema()
    ws = accounts.project_workspace(bid) or auth.current_ws(request)
    redirect_uri = f"{mailer.public_url(request)}/api/oauth/{platform}/callback"
    st = oauth.create_state(ws, bid, platform, user(request).get("id"), actor(request), redirect_uri)
    try:
        auth_url = oauth.build_auth_url(platform, st, redirect_uri)
    except oauth.OAuthError as e:
        raise HTTPException(400, str(e))
    return {"auth_url": auth_url, "redirect_uri": redirect_uri}


@app.get("/api/oauth/{platform}/callback")
def oauth_callback(platform: str, code: Optional[str] = None, state: Optional[str] = None, error: Optional[str] = None):
    from fastapi.responses import HTMLResponse, RedirectResponse
    if error:
        return HTMLResponse(f"<h3>Không kết nối được {escape(platform)}</h3><p>{escape(error)}</p><a href='/'>Quay lại SocialHub</a>", status_code=400)
    if not code or not state:
        return HTMLResponse("<h3>Thiếu mã ủy quyền (code/state)</h3><a href='/'>Quay lại SocialHub</a>", status_code=400)
    try:
        conn_row = oauth.handle_callback(platform, code, state)
        try:
            oauth.sync_connection(conn_row["brand_id"], platform)
        except Exception:
            pass
    except (oauth.OAuthError, httpx.HTTPError) as e:
        return HTMLResponse(f"<h3>Lỗi kết nối {escape(platform)}</h3><p>{escape(str(e))}</p><a href='/'>Quay lại SocialHub</a>", status_code=400)
    return RedirectResponse(url=f"/?oauth=ok&platform={platform}&brand={conn_row['brand_id']}", status_code=302)


@app.post("/api/brands/{bid}/oauth/{platform}/sync")
def brand_oauth_sync(request: Request, bid: str, platform: str):
    require_manager(request)
    check_brand(request, bid)
    try:
        res = oauth.sync_connection(bid, platform)
    except (oauth.OAuthError, httpx.HTTPError) as e:
        raise HTTPException(400, str(e))
    record("brand", 0, bid, actor(request), "comment", f"Đồng bộ OAuth {platform}: {res['posts_synced']} bài")
    return res


@app.delete("/api/brands/{bid}/oauth/{platform}")
def brand_oauth_disconnect(request: Request, bid: str, platform: str):
    require_manager(request)
    check_brand(request, bid)
    oauth.disconnect(bid, platform)
    record("brand", 0, bid, actor(request), "comment", f"Ngắt kết nối OAuth {platform}")
    return {"ok": True}


class MarkPostedIn(BaseModel):
    post_url: str = ""
    posted_at: Optional[str] = None


@app.post("/api/contents/{cid}/mark-posted")
def mark_content_posted_api(request: Request, cid: int, body: MarkPostedIn):
    require_manager(request)
    c = _get("contents", cid, request)
    if c["status"] == "cancelled":
        raise HTTPException(400, "Bài đã hủy, mở lại bài trước khi đánh dấu Đã đăng")
    url = _check_url(body.post_url)
    if not url and not c.get("post_url"):
        raise HTTPException(400, "Dán link bài đã đăng")
    when = _check_dt(body.posted_at)
    if when and when > _now_vn():
        raise HTTPException(400, "Giờ đăng không được ở tương lai")
    res = learning.mark_content_posted(cid, url, when, actor(request))
    _sync_tasks_from_content(c, actor(request))
    record("content", cid, c["brand_id"], actor(request), "change",
           "Đánh dấu Đã đăng" + (f" ({url})" if url else "") + (f" · khớp bài #{res['linked_post_id']}" if res["linked_post_id"] else ""))
    return res


@app.get("/api/brands/{bid}/tracking")
def brand_tracking(request: Request, bid: str, days: int = 30):
    check_brand(request, bid)
    learning.ensure_schema()
    return {
        "summary": learning.tracking_summary(bid, days=days),
        "learning": learning.latest_learning(bid),
    }


class LearningRunIn(BaseModel):
    days: int = 30
    use_ai: bool = True


@app.post("/api/brands/{bid}/learning/run")
def brand_learning_run(request: Request, bid: str, body: LearningRunIn):
    require_manager(request)
    check_brand(request, bid)
    ws = accounts.project_workspace(bid) or auth.current_ws(request)
    lr = learning.run_learning(ws, user(request).get("id"), bid, days=body.days, use_ai=body.use_ai, who=actor(request))
    record("brand", 0, bid, actor(request), "comment", f"Rút kinh nghiệm từ {lr['posts_analyzed']} bài đã đăng ({lr['source']})")
    return lr


class LearningPatchIn(BaseModel):
    pinned_rules: Optional[list[str]] = None
    active: Optional[bool] = None


@app.patch("/api/brands/{bid}/learning/{lid}")
def brand_learning_patch(request: Request, bid: str, lid: int, body: LearningPatchIn):
    require_manager(request)
    check_brand(request, bid)
    lr = learning.update_learning(lid, bid, pinned_rules=body.pinned_rules, active=body.active)
    if not lr:
        raise HTTPException(404, "Không có bản kinh nghiệm này")
    return lr


# ---------------------------------------------------------------- giai đoạn 7: giám sát sức khỏe, pháp lý & vận hành VPS

@app.get("/healthz")
def healthz():
    return ops.health_status(VERSION, _STARTED_AT)


@app.get("/legal/terms")
def legal_terms():
    from fastapi.responses import HTMLResponse
    return HTMLResponse(ops.terms_html())


@app.get("/legal/privacy")
def legal_privacy():
    from fastapi.responses import HTMLResponse
    return HTMLResponse(ops.privacy_html())


@app.get("/api/admin/system")
def admin_system(request: Request):
    require_admin(request)
    return ops.system_report(VERSION, _STARTED_AT, request)


# ---------------------------------------------------------------- luồng 3 bước cho task / bài: Tạo nội dung -> Duyệt -> Đăng

def _find_flow_work(item_type, item_id, content_id=None):
    ai.ensure_schema()
    if item_type == "task":
        w = one("SELECT * FROM ai_works WHERE task_id=? ORDER BY id DESC LIMIT 1", (item_id,))
        if not w and content_id:
            w = one("SELECT * FROM ai_works WHERE content_id=? ORDER BY id DESC LIMIT 1", (content_id,))
        return w
    return one("SELECT * FROM ai_works WHERE content_id=? ORDER BY id DESC LIMIT 1", (item_id,))


def _attach_task_steps(rows):
    if not rows:
        return rows
    ai.ensure_schema()
    tids = [r["id"] for r in rows]
    cids = [r["content_id"] for r in rows if r.get("content_id")]
    w_by_t, w_by_c, c_by_id = {}, {}, {}
    for w in query(f"SELECT id, task_id, content_id, status, versions FROM ai_works WHERE task_id IN ({','.join('?'*len(tids))}) ORDER BY id", tids):
        w_by_t[w["task_id"]] = w
    if cids:
        for w in query(f"SELECT id, task_id, content_id, status, versions FROM ai_works WHERE content_id IN ({','.join('?'*len(cids))}) ORDER BY id", cids):
            w_by_c[w["content_id"]] = w
        for c in query(f"SELECT id, status, caption, post_url FROM contents WHERE id IN ({','.join('?'*len(cids))})", cids):
            c_by_id[c["id"]] = c
    for r in rows:
        w = w_by_t.get(r["id"]) or (w_by_c.get(r["content_id"]) if r.get("content_id") else None)
        c = c_by_id.get(r["content_id"]) if r.get("content_id") else None
        has_ver = bool(w and json.loads(w["versions"] or "[]"))
        posted = bool((c and c["status"] == "posted") or r["status"] == "done")
        approved = bool(posted or (w and w["status"] == "approved") or (c and c["status"] in ("ready", "posted")))
        created = bool(approved or has_ver or (r.get("result") or "").strip() or (c and (c.get("caption") or "").strip()))
        r["step_created"] = created
        r["step_approved"] = approved
        r["step_posted"] = posted
    return rows


def _attach_content_steps(rows):
    if not rows:
        return rows
    ai.ensure_schema()
    cids = [r["id"] for r in rows]
    w_by_c = {}
    for w in query(f"SELECT id, content_id, status, versions FROM ai_works WHERE content_id IN ({','.join('?'*len(cids))}) ORDER BY id", cids):
        w_by_c[w["content_id"]] = w
    for r in rows:
        w = w_by_c.get(r["id"])
        has_ver = bool(w and json.loads(w["versions"] or "[]"))
        posted = r["status"] == "posted"
        approved = bool(posted or r["status"] == "ready" or (w and w["status"] == "approved"))
        created = bool(approved or has_ver or (r.get("caption") or "").strip())
        r["step_created"] = created
        r["step_approved"] = approved
        r["step_posted"] = posted
    return rows


def _flow_load(request, item_type, item_id):
    if item_type not in ("task", "content"):
        raise HTTPException(400, "item_type phải là task hoặc content")
    ai.ensure_schema()
    media.ensure_schema()
    if item_type == "task":
        item = _get("tasks", item_id, request)
        c = one("SELECT * FROM contents WHERE id=? AND deleted_at IS NULL", (item["content_id"],)) if item.get("content_id") else None
    else:
        item = _get("contents", item_id, request)
        c = item
    w = _find_flow_work(item_type, item_id, c["id"] if c else None)
    vs = json.loads(w["versions"] or "[]") if w else []
    cur_v = _cur_version(w, vs) if w else None
    data = (cur_v or {}).get("data") or {
        "title": item["title"],
        "hook": "",
        "script": [],
        "slides": [],
        "caption": (c["caption"] if c and c.get("caption") else (item.get("result") or "")),
        "hashtags": [],
        "comments": [],
        "cta": "",
        "notes": item.get("description") or item.get("brief") or "",
    }
    posted = bool((c and c["status"] == "posted") or (item_type == "task" and item["status"] == "done"))
    approved = bool(posted or (w and w["status"] == "approved") or (c and c["status"] in ("ready", "posted")))
    created = bool(approved or vs or (data.get("caption") or "").strip() or (data.get("hook") or "").strip() or data.get("script") or data.get("slides"))
    m_conds, m_params = [], []
    if w:
        m_conds.append("work_id=?")
        m_params.append(w["id"])
    if c:
        m_conds.append("content_id=?")
        m_params.append(c["id"])
    if item_type == "task":
        m_conds.append("task_id=?")
        m_params.append(item_id)
    mjs = [_media_out(m, full=True) for m in query(f"SELECT * FROM media_jobs WHERE {' OR '.join(m_conds)} ORDER BY id DESC LIMIT 20", m_params)] if m_conds else []
    txt_hint = ((item["title"] or "") + " " + (item.get("description") or item.get("brief") or "")).lower()
    fmt = (c.get("format") if c else "") or ""
    kind = (w["kind"] if w else (_FMT_KIND.get(fmt) or ("video" if re.search(r"video|kịch bản|reel|tiktok|short", txt_hint) else ("carousel" if re.search(r"carousel|slide|ảnh", txt_hint) else "caption"))))
    return {
        "item_type": item_type,
        "item_id": item_id,
        "brand_id": item["brand_id"],
        "title": item["title"],
        "kind": kind,
        "item": item,
        "content": c,
        "work": _work_out(w, full=True) if w else None,
        "data": data,
        "media_jobs": mjs,
        "steps": {"created": created, "approved": approved, "posted": posted},
        "ai_enabled": ai.enabled(),
        "gdrive_connected": bool((gdrive.status_out(item["brand_id"]).get("connection") or {}).get("folder_id")),
    }


def _reopen_flow(st, wid_, who):
    """Nội dung bị sửa sau khi duyệt: việc AI và bài quay lại Chờ duyệt (bài đã đăng thì giữ nguyên)."""
    c = st["content"]
    if c and c["status"] == "posted":
        return
    _reopen_work(one("SELECT * FROM ai_works WHERE id=?", (wid_,)))
    if c and execute_count("UPDATE contents SET status='review', approved_by=NULL, approved_at=NULL, updated_at=? WHERE id=? AND status='ready'",
                           (now_iso(), c["id"])):
        record("content", c["id"], c["brand_id"], who, "change", "Nội dung bị sửa sau khi duyệt → quay lại Chờ duyệt")


def _ensure_flow_work(request, st):
    _work_not_running(st["work"])
    if st["work"]:
        return one("SELECT * FROM ai_works WHERE id=?", (st["work"]["id"],))
    bid = st["brand_id"]
    ws = accounts.project_workspace(bid) or auth.current_ws(request)
    cid = st["content"]["id"] if st["content"] else None
    tid = st["item_id"] if st["item_type"] == "task" else None
    req = (st["item"].get("description") or st["item"].get("brief") or st["title"])[:4000]
    wid_ = execute(
        "INSERT INTO ai_works(workspace_id, brand_id, content_id, task_id, kind, length, title, request, status, versions, created_by, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (ws, bid, cid, tid, st["kind"], "medium", st["title"][:120], req, "review",
         json.dumps([{"n": 1, "data": ai.clean_work(st["data"], st["kind"]), "feedback": "", "created_at": now_iso(), "created_by": actor(request)}], ensure_ascii=False),
         actor(request), now_iso(), now_iso()),
    )
    return one("SELECT * FROM ai_works WHERE id=?", (wid_,))


@app.get("/api/flow/{item_type}/{item_id}")
def get_flow_item(request: Request, item_type: str, item_id: int):
    return _flow_load(request, item_type, item_id)


class FlowContentIn(BaseModel):
    data: dict
    kind: Optional[str] = None
    approve: bool = False


@app.put("/api/flow/{item_type}/{item_id}/content")
def save_flow_content(request: Request, item_type: str, item_id: int, body: FlowContentIn):
    require_manager(request)
    st = _flow_load(request, item_type, item_id)
    if body.kind in ai.WORK_KINDS:
        st["kind"] = body.kind
    w = _ensure_flow_work(request, st)
    vs = json.loads(w["versions"] or "[]")
    clean = ai.clean_work({**st["data"], **(body.data or {})}, st["kind"])
    who = actor(request)
    before = ai.clean_work(st["data"], st["kind"])
    changed = clean != before
    # caption trống: chỉ ghi đè khi người dùng vừa xóa chữ đang có (popup vốn trống thì giữ caption ở bài)
    cap_set = bool(clean["caption"].strip() or before["caption"].strip())
    cap = _full_caption(clean) if clean["caption"].strip() else ""
    if body.approve:
        x = st["content"] if st["content"] and st["content"]["status"] not in ("posted", "cancelled") else None
        _check_publishable(clean["caption"], x and x["checklist"], bool(clean["script"] or clean["slides"] or (not x and clean["hook"])),
                           (clean["hook"], clean["cta"]))
    v = _cur_version(w, vs)
    if v:
        v["data"] = clean
        v["edited_by"] = who
    else:
        v = {"n": 1, "data": clean, "feedback": "", "created_at": now_iso(), "created_by": who}
        vs.append(v)
    cur_n = v["n"]
    if body.approve:
        execute(
            "UPDATE ai_works SET kind=?, status='approved', versions=?, approved_version=?, approved_by=?, approved_at=?, updated_at=? WHERE id=?",
            (st["kind"], json.dumps(vs, ensure_ascii=False), cur_n, who, now_iso(), now_iso(), w["id"]),
        )
        if st["content"] and st["content"]["status"] not in ("posted", "cancelled"):
            execute("UPDATE contents SET caption=?, status='ready', approved_by=?, approved_at=?, updated_at=? WHERE id=?",
                    (cap if cap_set else st["content"].get("caption"), who, now_iso(), now_iso(), st["content"]["id"]))
        if item_type == "task":
            execute("UPDATE tasks SET result=?, status=CASE WHEN status='todo' THEN 'review' ELSE status END, updated_at=? WHERE id=?",
                    (clean["caption"] or clean["hook"], now_iso(), item_id))
        record(item_type, item_id, st["brand_id"], who, "change", "Đã duyệt nội dung")
    else:
        execute("UPDATE ai_works SET kind=?, versions=?, status=CASE WHEN status='approved' THEN 'approved' ELSE 'review' END, updated_at=? WHERE id=?",
                (st["kind"], json.dumps(vs, ensure_ascii=False), now_iso(), w["id"]))
        if st["content"] and cap_set:
            execute("UPDATE contents SET caption=?, updated_at=? WHERE id=?", (cap, now_iso(), st["content"]["id"]))
        if changed:                          # sửa sau khi đã duyệt → phải duyệt lại
            _reopen_flow(st, w["id"], who)
        if item_type == "task" and (cap_set or clean["hook"] or before["hook"]):
            execute("UPDATE tasks SET result=?, status=CASE WHEN status='todo' THEN 'doing' ELSE status END, updated_at=? WHERE id=?",
                    (clean["caption"] or clean["hook"], now_iso(), item_id))
    return _flow_load(request, item_type, item_id)


class RegenFieldIn(BaseModel):
    field: str
    instruction: str = ""
    current_data: Optional[dict] = None
    kind: Optional[str] = None


@app.post("/api/flow/{item_type}/{item_id}/regen-field")
def regen_flow_field(request: Request, item_type: str, item_id: int, body: RegenFieldIn):
    require_manager(request)
    if not ai.enabled():
        raise HTTPException(400, "Máy chủ chưa bật Claude API (thiếu ANTHROPIC_API_KEY trong .env).")
    st = _flow_load(request, item_type, item_id)
    if body.kind in ai.WORK_KINDS:
        st["kind"] = body.kind
    w = _ensure_flow_work(request, st)
    ws = w["workspace_id"]
    try:
        ai.check_quota(ws)
    except ai.AIError as e:
        _ai_err(e)
    cur_data = ai.clean_work({**st["data"], **(body.current_data or {})}, st["kind"])
    ctx_blocks = _work_context(w, [], body.instruction)
    try:
        new_data = ai.regen_field(ws, user(request).get("id"), ctx_blocks, cur_data, st["kind"], body.field, body.instruction)
    except ai.AIError as e:
        _ai_err(e)
    w = one("SELECT * FROM ai_works WHERE id=?", (w["id"],)) or w      # AI chạy lâu: lấy lại bản mới nhất
    vs = json.loads(w["versions"] or "[]")
    who = actor(request)
    v = _cur_version(w, vs)
    if v:
        v["data"] = new_data
        v["edited_by"] = who
    else:
        vs.append({"n": 1, "data": new_data, "feedback": body.instruction, "created_at": now_iso(), "created_by": who})
    execute("UPDATE ai_works SET kind=?, versions=?, updated_at=? WHERE id=?",
            (st["kind"], json.dumps(vs, ensure_ascii=False), now_iso(), w["id"]))
    _reopen_flow(st, w["id"], who)
    record(item_type, item_id, st["brand_id"], who, "comment", f"AI tạo lại mục {body.field}" + (f": {body.instruction}" if body.instruction else ""))
    return _flow_load(request, item_type, item_id)


class CompletePostIn(BaseModel):
    post_url: str = ""


def _sync_flow_work_from_item(request, item_type, item_id, brand_id, title, caption=None, brief=None,
                              hook=None, script=None, hashtags=None, cta=None, notes=None,
                              fmt=None, content_id=None, who="Claude"):
    """Đồng bộ nội dung Claude / API ghi vào contents hoặc tasks sang ai_works để 2 nút Nội dung / Đăng luôn đủ dữ liệu."""
    ai.ensure_schema()
    cid = item_id if item_type == "content" else content_id
    tid = item_id if item_type == "task" else None
    w = _find_flow_work(item_type, item_id, cid)
    # Nếu chưa có ai_works và không phải Claude cũng không truyền hook/script/hashtags/cta thì không tạo thừa
    has_struct = any(v for v in (hook, script, hashtags, cta))
    if not w and not is_claude(request) and not has_struct:
        return
    kind = (w["kind"] if w else (_FMT_KIND.get(fmt or "") or ("video" if script else "caption")))
    vs = json.loads(w["versions"] or "[]") if w else []
    v = _cur_version(w, vs) if w else None
    base = dict((v.get("data") if v else None) or {
        "title": title, "hook": "", "script": [], "slides": [],
        "caption": "", "hashtags": [], "comments": [], "cta": "", "notes": "",
    })
    if title:
        base["title"] = title
    if caption is not None:
        tags = " ".join(hashtags if hashtags is not None else base.get("hashtags") or [])
        caption = caption.rstrip()
        if tags and caption.endswith(tags):          # caption của bài đã gồm hashtag: tách ra để không bị lặp
            caption = caption[:-len(tags)].rstrip()
        base["caption"] = caption
    if hook is not None:
        base["hook"] = hook
    if script is not None:
        if isinstance(script, str):
            base["script"] = [{"seconds": 5, "visual": "", "voiceover": script.strip(), "on_screen_text": ""}] if script.strip() else []
        elif isinstance(script, list):
            base["script"] = script
    if hashtags is not None:
        base["hashtags"] = hashtags
    if cta is not None:
        base["cta"] = cta
    if notes is not None or brief is not None:
        base["notes"] = notes if notes is not None else brief
    clean = ai.clean_work(base, kind)
    now = now_iso()
    if w:
        if v:
            v["data"] = clean
            v["edited_by"] = who
        else:
            vs.append({"n": 1, "data": clean, "feedback": "", "created_at": now, "created_by": who})
        execute("UPDATE ai_works SET kind=?, title=?, versions=?, updated_at=? WHERE id=?",
                (kind, (title or w["title"])[:120], json.dumps(vs, ensure_ascii=False), now, w["id"]))
    else:
        ws = accounts.project_workspace(brand_id) or auth.current_ws(request)
        execute(
            "INSERT INTO ai_works(workspace_id, brand_id, content_id, task_id, kind, length, title, request, status, versions, created_by, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ws, brand_id, cid, tid, kind, "medium", (title or "Nội dung")[:120], (brief or notes or title or "")[:4000],
             "review", json.dumps([{"n": 1, "data": clean, "feedback": "", "created_at": now, "created_by": who}], ensure_ascii=False),
             who, now, now),
        )


class MediaAttachIn(BaseModel):
    brand_id: str
    local_path: str
    kind: str = ""
    title: str = ""
    content_id: Optional[int] = None
    task_id: Optional[int] = None
    work_id: Optional[int] = None
    request_id: Optional[int] = None


@app.post("/api/media/attach")
def attach_local_media(request: Request, body: MediaAttachIn):
    """Cầu nối cho Claude Core (MCP attach_media) gắn file video/giọng đọc đã tạo xong trên máy chủ vào UI."""
    if not is_claude(request):          # nhận đường dẫn file trên máy chủ: chỉ Claude dùng, nhân viên thì tải file lên
        raise HTTPException(403, "Chỉ Claude trên máy chủ dùng được")
    check_brand(request, body.brand_id)
    from pathlib import Path
    p = Path((body.local_path or "").strip()).expanduser()
    if not p.is_file():
        raise HTTPException(400, f"Không tìm thấy file trên máy chủ: {body.local_path}")
    if p.stat().st_size > media.MAX_ATTACH_BYTES:
        raise HTTPException(400, "File media quá lớn")
    ws = accounts.project_workspace(body.brand_id) or auth.current_ws(request)
    rid = _claude_request_id(request, body.request_id)
    cid = body.content_id or None
    tid = body.task_id or None
    wid_ = body.work_id or None
    if tid and not cid:
        t_row = one("SELECT content_id FROM tasks WHERE id=?", (tid,))
        if t_row and t_row.get("content_id"):
            cid = t_row["content_id"]
    if not wid_:
        w_row = _find_flow_work("content", cid, cid) if cid else (_find_flow_work("task", tid, None) if tid else None)
        if w_row:
            wid_ = w_row["id"]
    try:
        res = media.attach_file_bytes(
            ws, body.brand_id, p.read_bytes(), p.name, kind=body.kind, title=body.title,
            content_id=cid, task_id=tid, work_id=wid_, request_id=rid, who=actor(request), source="mcp_server",
        )
    except media.MediaError as e:
        raise HTTPException(400, str(e))
    target_type = "content" if cid else ("task" if tid else "brand")
    target_id = cid or tid or 0
    record(target_type, target_id, body.brand_id, actor(request), "comment", f"Đã gắn {res['kind']} ({p.name}) lên giao diện")
    return res


@app.post("/api/flow/{item_type}/{item_id}/upload-media")
async def upload_flow_media(request: Request, item_type: str, item_id: int,
                            file: UploadFile = File(...), kind: str = Form("")):
    """Nhân viên tải trực tiếp file video (.mp4) hoặc giọng đọc (.mp3) gắn vào Nội dung / Đăng."""
    require_manager(request)
    st = _flow_load(request, item_type, item_id)
    data = await file.read()
    ws = accounts.project_workspace(st["brand_id"]) or auth.current_ws(request)
    cid = st["content"]["id"] if st["content"] else None
    tid = item_id if item_type == "task" else None
    wid_ = st["work"]["id"] if st["work"] else None
    rid = (st["item"] or {}).get("request_id") or ((st["content"] or {}).get("request_id"))
    try:
        res = media.attach_file_bytes(
            ws, st["brand_id"], data, file.filename or "video.mp4", kind=kind, title=st["title"],
            content_id=cid, task_id=tid, work_id=wid_, request_id=rid, who=actor(request), source="upload",
        )
    except media.MediaError as e:
        raise HTTPException(400, str(e))
    record(item_type, item_id, st["brand_id"], actor(request), "comment", f"Đã tải lên {res['kind']}: {file.filename}")
    return _flow_load(request, item_type, item_id)


@app.post("/api/flow/{item_type}/{item_id}/complete-post")
def complete_flow_post(request: Request, item_type: str, item_id: int, body: CompletePostIn):
    require_manager(request)
    st = _flow_load(request, item_type, item_id)
    url = _check_url(body.post_url)
    who = actor(request)
    linked = None
    if st["content"]:
        if st["content"]["status"] == "cancelled":
            raise HTTPException(400, "Bài đã hủy, mở lại bài trước khi đánh dấu Đã đăng")
        res = learning.mark_content_posted(st["content"]["id"], url, None, who)
        _sync_tasks_from_content(st["content"], who)
        linked = res["linked_post_id"] if res else None
        execute("UPDATE tasks SET status='done', link=COALESCE(NULLIF(?, ''), link), updated_at=? WHERE content_id=? AND deleted_at IS NULL",
                (url, now_iso(), st["content"]["id"]))
    if item_type == "task":
        execute("UPDATE tasks SET status='done', link=COALESCE(NULLIF(?, ''), link), updated_at=? WHERE id=?",
                (url, now_iso(), item_id))
    record(item_type, item_id, st["brand_id"], who, "change", "Đã đăng nội dung — hoàn tất task" + (f" ({url})" if url else ""))
    out = _flow_load(request, item_type, item_id)
    out["linked_post_id"] = linked
    return out


# ---------------------------------------------------------------- Google Drive của khách (OAuth drive.file — không cần CASA)

@app.get("/api/brands/{bid}/gdrive")
def brand_gdrive_status(request: Request, bid: str):
    check_brand(request, bid)
    return gdrive.status_out(bid)


@app.post("/api/brands/{bid}/gdrive/start")
def brand_gdrive_start(request: Request, bid: str):
    require_manager(request)
    check_brand(request, bid)
    b = _raw_brand(bid)
    ws = accounts.project_workspace(bid) or auth.current_ws(request)
    redirect_uri = f"{mailer.public_url(request)}/api/gdrive/callback"
    st = gdrive.create_state(ws, bid, b.get("name") or bid, actor(request), redirect_uri)
    try:
        auth_url = gdrive.build_auth_url(st, redirect_uri)
    except gdrive.DriveError as e:
        raise HTTPException(400, str(e))
    return {"auth_url": auth_url, "redirect_uri": redirect_uri}


@app.get("/api/gdrive/callback")
def gdrive_callback(code: Optional[str] = None, state: Optional[str] = None, error: Optional[str] = None):
    from fastapi.responses import HTMLResponse, RedirectResponse
    if error:
        return HTMLResponse(f"<h3>Không kết nối được Google Drive</h3><p>{escape(error)}</p><a href='/'>Quay lại SocialHub</a>", status_code=400)
    if not code or not state:
        return HTMLResponse("<h3>Thiếu mã ủy quyền Google Drive</h3><a href='/'>Quay lại SocialHub</a>", status_code=400)
    try:
        conn_row = gdrive.handle_callback(code, state)
    except (gdrive.DriveError, httpx.HTTPError) as e:
        return HTMLResponse(f"<h3>Lỗi kết nối Google Drive</h3><p>{escape(str(e))}</p><a href='/'>Quay lại SocialHub</a>", status_code=400)
    flag = "ok" if conn_row.get("folder_id") else "need_folder"
    return RedirectResponse(url=f"/?gdrive={flag}&brand={conn_row['brand_id']}", status_code=302)


class GDriveLinkIn(BaseModel):
    folder_ref: str


@app.post("/api/brands/{bid}/gdrive/link-folder")
def brand_gdrive_link(request: Request, bid: str, body: GDriveLinkIn):
    require_manager(request)
    check_brand(request, bid)
    try:
        res = gdrive.link_folder(bid, body.folder_ref)
    except (gdrive.DriveError, httpx.HTTPError) as e:
        raise HTTPException(400, str(e))
    record("brand", 0, bid, actor(request), "comment", f"Gắn thư mục Google Drive ({res['synced_files']} file)")
    return res


@app.post("/api/brands/{bid}/gdrive/create-folder")
def brand_gdrive_create(request: Request, bid: str):
    require_manager(request)
    check_brand(request, bid)
    b = _raw_brand(bid)
    try:
        res = gdrive.create_project_folder(bid, b.get("name") or bid)
    except (gdrive.DriveError, httpx.HTTPError) as e:
        raise HTTPException(400, str(e))
    record("brand", 0, bid, actor(request), "comment", f"Tạo thư mục dự án trên Google Drive: SocialHub/{b.get('name') or bid}")
    return res


@app.post("/api/brands/{bid}/gdrive/sync")
def brand_gdrive_sync(request: Request, bid: str):
    require_manager(request)
    check_brand(request, bid)
    try:
        return gdrive.sync_brand(bid)
    except (gdrive.DriveError, httpx.HTTPError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/brands/{bid}/gdrive/export-work/{wid_}")
def brand_gdrive_export_work(request: Request, bid: str, wid_: int):
    require_manager(request)
    check_brand(request, bid)
    w = _work_get(request, wid_)
    if w["brand_id"] != bid:
        raise HTTPException(403, "Việc không thuộc dự án này")
    vs = json.loads(w["versions"] or "[]")
    if not vs:
        raise HTTPException(400, "Chưa có nội dung để lưu lên Drive")
    v = next((x for x in vs if x["n"] == (w["approved_version"] or vs[-1]["n"])), vs[-1])
    name = (slug(w["title"]) or "noi_dung")[:60] + f"_{wid_}.md"
    try:
        return gdrive.export_to_drive(bid, "kich_ban", name, ai.work_markdown(w, v).encode("utf-8"), "text/markdown")
    except gdrive.DriveError as e:
        raise HTTPException(400, str(e))


@app.post("/api/brands/{bid}/gdrive/export-media/{aid}")
def brand_gdrive_export_media(request: Request, bid: str, aid: int):
    require_manager(request)
    check_brand(request, bid)
    media.ensure_schema()
    a = one("SELECT * FROM media_assets WHERE id=?", (aid,))
    if not a or a["brand_id"] != bid:
        raise HTTPException(404, "Không có file media này")
    p = media.asset_path(a)
    if not p or not p.exists():
        raise HTTPException(404, "File media không còn trên máy chủ")
    try:
        return gdrive.export_to_drive(bid, "video", a["filename"], p.read_bytes(), a["mime"])
    except gdrive.DriveError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/brands/{bid}/gdrive")
def brand_gdrive_disconnect(request: Request, bid: str):
    require_manager(request)
    check_brand(request, bid)
    gdrive.disconnect(bid)
    record("brand", 0, bid, actor(request), "comment", "Ngắt kết nối Google Drive")
    return {"ok": True}


# ---------------------------------------------------------------- Đặc tả dự án, cấu hình kênh, cải tiến

class SpecIn(BaseModel):
    industry: Optional[str] = None
    target_customers: Optional[str] = None
    products: Optional[str] = None
    usp: Optional[str] = None
    brand_voice: Optional[str] = None
    extra_notes: Optional[str] = None


class SpecFillIn(BaseModel):
    brand_id: Optional[str] = None
    brand_name: str = ""
    current_spec: dict = {}
    fields: Optional[list[str]] = None


@app.get("/api/brands/{bid}/spec")
def get_brand_spec(request: Request, bid: str):
    check_brand(request, bid)
    b = get_brand(bid) or {"accounts": {}}
    sp = workflow.get_spec(bid)
    return {
        "spec": sp,
        "missing_fields": workflow.missing_spec_fields(sp, b.get("accounts") or {}),
        "fields_meta": [{"field": k, "label": lbl, "required": req} for k, lbl, req in workflow.SPEC_FIELDS],
    }


@app.put("/api/brands/{bid}/spec")
def put_brand_spec(request: Request, bid: str, body: SpecIn):
    require_manager(request)
    check_brand(request, bid)
    sp = workflow.save_spec(bid, body.model_dump(exclude_unset=True), who=actor(request))
    b = get_brand(bid) or {"accounts": {}}
    record("brand", 0, bid, actor(request), "change", "Cập nhật đặc tả dự án & nạp vào bộ nhớ dự án")
    return {"spec": sp, "missing_fields": workflow.missing_spec_fields(sp, b.get("accounts") or {})}


@app.post("/api/spec/ai-fill")
def spec_ai_fill(request: Request, body: SpecFillIn):
    """AI dựa trên các trường đã nhập để tự điền 1 hoặc tất cả các ô còn trống."""
    require_manager(request)
    if not ai.enabled():
        raise HTTPException(400, "Máy chủ chưa bật Claude AI.")
    ws = auth.current_ws(request) or 1
    bname = body.brand_name
    if body.brand_id:
        check_brand(request, body.brand_id)
        b = get_brand(body.brand_id)
        if b:
            bname = bname or b["name"]
            ws = accounts.project_workspace(body.brand_id) or ws
    try:
        filled = workflow.ai_fill_spec_fields(ws, user(request).get("id"), bname, body.current_spec or {}, body.fields)
    except ai.AIError as e:
        _ai_err(e)
    return {"filled": filled}


@app.get("/api/brands/{bid}/channels/{account_key:path}/profile")
def get_channel_profile_api(request: Request, bid: str, account_key: str):
    check_brand(request, bid)
    return workflow.get_channel_profile(bid, account_key)


class ChannelTrendsIn(BaseModel):
    trend_links: list = []
    trend_keywords: Optional[list[str]] = None


@app.put("/api/brands/{bid}/channels/{account_key:path}/trends")
def put_channel_trends(request: Request, bid: str, account_key: str, body: ChannelTrendsIn):
    require_manager(request)
    check_brand(request, bid)
    res = workflow.save_channel_trends(bid, account_key, body.trend_links, body.trend_keywords)
    record("brand", 0, bid, actor(request), "change", f"Cập nhật link trend & từ khóa cho kênh {account_key}")
    return res


@app.post("/api/brands/{bid}/channels/{account_key:path}/trends/suggest")
def suggest_channel_trends(request: Request, bid: str, account_key: str):
    require_manager(request)
    check_brand(request, bid)
    if not ai.enabled():
        raise HTTPException(400, "Máy chủ chưa bật Claude AI.")
    ws = accounts.project_workspace(bid) or auth.current_ws(request) or 1
    try:
        return workflow.ai_suggest_channel_trends(ws, user(request).get("id"), bid, account_key)
    except ai.AIError as e:
        _ai_err(e)


@app.post("/api/brands/{bid}/channels/{account_key:path}/audience/analyze")
def analyze_channel_audience(request: Request, bid: str, account_key: str):
    require_manager(request)
    check_brand(request, bid)
    if not ai.enabled():
        raise HTTPException(400, "Máy chủ chưa bật Claude AI.")
    ws = accounts.project_workspace(bid) or auth.current_ws(request) or 1
    try:
        return workflow.ai_analyze_channel_audience(ws, user(request).get("id"), bid, account_key)
    except ai.AIError as e:
        _ai_err(e)


class AudienceConfirmIn(BaseModel):
    audience: dict


@app.post("/api/brands/{bid}/channels/{account_key:path}/audience/confirm")
def confirm_channel_audience_api(request: Request, bid: str, account_key: str, body: AudienceConfirmIn):
    require_manager(request)
    check_brand(request, bid)
    res = workflow.confirm_channel_audience(bid, account_key, body.audience, actor(request))
    record("brand", 0, bid, actor(request), "change", f"Xác nhận đối tượng thu hút kênh {account_key}")
    return res


@app.post("/api/brands/{bid}/channels/{account_key:path}/avatars")
async def upload_channel_avatar(request: Request, bid: str, account_key: str,
                                file: UploadFile = File(...), note: str = Form("")):
    require_manager(request)
    check_brand(request, bid)
    data = await file.read()
    try:
        res = workflow.add_channel_avatar(bid, account_key, data, file.filename or "avatar.jpg", note, actor(request))
    except ValueError as e:
        raise HTTPException(400, str(e))
    record("brand", 0, bid, actor(request), "comment", f"Tải ảnh nhân vật đại diện cho kênh {account_key}")
    return res


@app.delete("/api/brands/{bid}/channels/{account_key:path}/avatars/{aid}")
def delete_channel_avatar_api(request: Request, bid: str, account_key: str, aid: str):
    require_manager(request)
    check_brand(request, bid)
    return workflow.delete_channel_avatar(bid, account_key, aid)


@app.get("/api/channels/avatar/{rel_path:path}")
def serve_channel_avatar(request: Request, rel_path: str):
    p = workflow.avatar_path(rel_path)
    if not p:
        raise HTTPException(404, "Không tìm thấy ảnh nhân vật")
    return FileResponse(p)


# ---- Đề xuất cải tiến & Chốt cho tool làm bán tự động ----

class ImprovementIn(BaseModel):
    title: str
    detail: str = ""
    category: str = "channel_optimize"
    account_key: str = ""
    daily_limit: int = 3


@app.get("/api/brands/{bid}/improvements")
def get_brand_improvements(request: Request, bid: str):
    check_brand(request, bid)
    return {"items": workflow.list_improvements(bid), "categories": workflow.IMP_CATS}


@app.post("/api/brands/{bid}/improvements/propose")
def propose_brand_improvements(request: Request, bid: str):
    require_manager(request)
    check_brand(request, bid)
    if not ai.enabled():
        raise HTTPException(400, "Máy chủ chưa bật Claude AI.")
    ws = accounts.project_workspace(bid) or auth.current_ws(request) or 1
    try:
        items = workflow.ai_propose_improvements(ws, user(request).get("id"), bid, who=actor(request))
    except ai.AIError as e:
        _ai_err(e)
    record("brand", 0, bid, actor(request), "comment", f"AI đề xuất {len(items)} cải tiến kênh")
    return {"created": items, "items": workflow.list_improvements(bid)}


@app.post("/api/brands/{bid}/improvements")
def add_brand_improvement(request: Request, bid: str, body: ImprovementIn):
    require_manager(request)
    check_brand(request, bid)
    if not (body.title or "").strip():
        raise HTTPException(400, "Nhập tiêu đề đề xuất cải tiến")
    it = workflow.create_improvement(bid, body.title, body.detail, body.category, body.account_key, body.daily_limit, actor(request))
    return it


class ImpApproveIn(BaseModel):
    note: str = ""
    daily_limit: Optional[int] = None


@app.post("/api/brands/{bid}/improvements/{iid}/approve")
def approve_brand_improvement(request: Request, bid: str, iid: int, body: ImpApproveIn):
    """Nhân sự chốt đề xuất cải tiến -> đẩy yêu cầu bán tự động cho Claude Core chạy an toàn có giới hạn/ngày."""
    require_manager(request)
    check_brand(request, bid)
    workflow.ensure_schema()
    it = one("SELECT * FROM improvements WHERE id=? AND brand_id=?", (iid, bid))
    if not it:
        raise HTTPException(404, "Không có đề xuất cải tiến này")
    if not execute_count("UPDATE improvements SET status='running', updated_at=? WHERE id=? AND status='proposed'", (now_iso(), iid)):
        raise HTTPException(409, "Đề xuất này đã được chốt hoặc bỏ qua rồi")
    lim = max(1, min(10, int(body.daily_limit or it["daily_limit"] or 3)))
    who = actor(request)
    cat_lbl = workflow.IMP_CATS.get(it["category"], it["category"])
    req_txt = (
        f"[ĐÃ CHỐT CẢI TIẾN BÁN TỰ ĐỘNG] Loại: {cat_lbl}\n"
        f"Kênh: {it['account_key'] or 'toàn dự án'}\n"
        f"Tiêu đề: {it['title']}\n"
        f"Chi tiết kế hoạch:\n{it['detail']}\n"
        + (f"Ghi chú thêm của {who}: {body.note.strip()}\n" if (body.note or "").strip() else "")
        + f"\nQUY TẮC AN TOÀN BẮT BUỘC: Thực hiện chậm rãi qua trình duyệt máy chủ, GIỚI HẠN TỐI ĐA {lim} hành động/ngày "
        "(không spam join/share group hàng loạt để tránh checkpoint/khóa tài khoản). "
        "Xong thì báo cáo chi tiết kết quả (link group đã tham gia / bài đã share / kịch bản cải tiến đã tạo) qua finish_request."
    )
    rid = new_request(bid, req_txt, "free", who)
    execute(
        "UPDATE improvements SET status='running', daily_limit=?, request_id=?, approved_by=?, updated_at=? WHERE id=?",
        (lim, rid, who, now_iso(), iid),
    )
    record("brand", 0, bid, who, "change", f"Chốt cải tiến '{it['title']}' -> giao Claude Core chạy (YC #{rid})")
    return {"ok": True, "request_id": rid, "item": one("SELECT * FROM improvements WHERE id=?", (iid,))}


@app.post("/api/brands/{bid}/improvements/{iid}/reject")
def reject_brand_improvement(request: Request, bid: str, iid: int):
    require_manager(request)
    check_brand(request, bid)
    workflow.ensure_schema()
    if not execute_count("UPDATE improvements SET status='rejected', updated_at=? WHERE id=? AND brand_id=? AND status='proposed'",
                         (now_iso(), iid, bid)):
        raise HTTPException(409, "Đề xuất này đã được chốt hoặc bỏ qua rồi")
    return {"ok": True}


@app.delete("/api/brands/{bid}/improvements/{iid}")
def delete_brand_improvement(request: Request, bid: str, iid: int):
    require_manager(request)
    check_brand(request, bid)
    workflow.ensure_schema()
    execute("DELETE FROM improvements WHERE id=? AND brand_id=?", (iid, bid))
    return {"ok": True}


def _bind():
    """Giữ cổng TRƯỚC khi khởi động: mở nhầm server lần 2 thì dừng ngay, không để 2 server cùng chạy lịch và Claude."""
    probe = "127.0.0.1" if HOST in ("0.0.0.0", "") else HOST
    try:
        socket.create_connection((probe, PORT), timeout=1).close()
        return None
    except OSError:
        pass
    s = socket.socket(socket.AF_INET6 if ":" in HOST else socket.AF_INET, socket.SOCK_STREAM)
    if os.name != "nt":                      # trên Windows, REUSEADDR cho phép 2 server cùng giữ 1 cổng
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind((HOST, PORT))
    except OSError as e:
        print(f"Không mở được cổng {PORT}: {e}")
        return None
    return s


def run():
    sock = _bind()
    if not sock:
        print(f"SocialHub đang chạy sẵn ở cổng {PORT} (hoặc cổng bị phần mềm khác giữ), không mở thêm.")
        sys.exit(1)
    print(f"SocialHub {VERSION} đang chạy: http://{'localhost' if HOST in ('127.0.0.1', '0.0.0.0') else HOST}:{PORT}")
    uvicorn.Server(uvicorn.Config(app, host=HOST, port=PORT, log_level="warning")).run(sockets=[sock])


if __name__ == "__main__":
    run()
