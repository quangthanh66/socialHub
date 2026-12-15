"""SocialHub: quản lý công việc marketing đa dự án + Claude. Chạy: python -m app.main

Tool KHÔNG đăng bài, KHÔNG trả lời comment/tin nhắn. Claude làm việc qua MCP (mcp_server.py) và claude_runner.
"""
import csv
import io
import json
import os
import re
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Optional

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel

from . import auth, backup, claude_runner, jobs, updater, vault
from . import posts as posts_mod
from . import projfiles
from . import browser_collect
from .auth import actor, check_brand, is_claude, require_manager, user
from .config import (BASE_DIR, DB_PATH, EDITABLE_PLATFORMS, HOST, PORT, STALE_STATS_DAYS, get_brand, load_brands,
                     read_accounts_raw, slug, write_accounts_raw)
from .db import execute, kv_get, kv_set, log, now_iso, one, query, save_stat
from .platforms import all_adapters

VERSION = "2.3.0"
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
    _seed_defaults()
    _seed_demo()
    auth.api_token()
    jobs.start()
    jobs.scheduler.add_job(run_due_schedules, "interval", minutes=1, id="schedules")
    jobs.scheduler.add_job(lambda: backup.run_backup("auto"), "cron", hour=20, minute=0, id="backup")   # 03:00 giờ VN
    jobs.scheduler.add_job(purge_old_trash, "cron", hour=20, minute=30, id="trash")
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

PUBLIC = {"/", "/api/me", "/api/login", "/api/logout", "/api/gate"}


@app.middleware("http")
async def guard(request: Request, call_next):
    """Xác định người gọi + chống CSRF: mọi lệnh ghi phải có header X-SocialHub (form web khác không gửi được)."""
    path = request.url.path
    if path.startswith("/static/") or path == "/":
        return await call_next(request)
    u = auth.resolve(request)
    if u is None and path not in PUBLIC:
        return JSONResponse({"detail": "Cần đăng nhập" if auth.gate_ok(request) else "Cần mật khẩu"}, status_code=401)
    request.state.user = u
    if path == "/mcp":     # chỉ nhận mã kết nối Claude (header), không nhận cookie trình duyệt => không cần chống CSRF
        if not u or u.get("kind") != "claude":
            return JSONResponse({"detail": "Cần header X-SocialHub-Token (mã kết nối ở Cài đặt)"}, status_code=401)
        return await call_next(request)
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-socialhub") != "1":
        return JSONResponse({"detail": "Thiếu header X-SocialHub"}, status_code=403)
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


# =====================================================================
# Đăng nhập
# =====================================================================

class LoginIn(BaseModel):
    name: str
    password: str


@app.get("/api/me")
def me(request: Request):
    u = getattr(request.state, "user", None)
    return {"login_required": auth.login_required(), "user": u and {k: u[k] for k in ("name", "role", "brands", "kind")},
            "gate": not auth.gate_ok(request), "gate_enabled": auth.gate_enabled(), "version": VERSION}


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


@app.post("/api/login")
def login(body: LoginIn):
    m = one("SELECT * FROM members WHERE name=? AND active=1", (body.name.strip(),))
    if not m or not m["password_hash"] or not auth.check_password(body.password, m["password_hash"]):
        raise HTTPException(401, "Sai tên hoặc mật khẩu")
    r = JSONResponse({"ok": True, "name": m["name"], "role": m["role"]})
    r.set_cookie(auth.SESSION_COOKIE, auth.create_session(m["id"]), max_age=auth.SESSION_DAYS * 86400,
                 httponly=True, samesite="strict")
    log("INFO", f"{m['name']} đăng nhập")
    return r


@app.post("/api/logout")
def logout(request: Request):
    auth.drop_session(request.cookies.get(auth.SESSION_COOKIE))
    r = JSONResponse({"ok": True})
    r.delete_cookie(auth.SESSION_COOKIE)
    r.delete_cookie(auth.GATE_COOKIE)
    return r


# =====================================================================
# Tiện ích
# =====================================================================

def _check_date(s, field):
    if s in (None, ""):
        return None
    try:
        date.fromisoformat(s[:10])
    except ValueError:
        raise HTTPException(400, f"{field} phải có dạng YYYY-MM-DD")
    return s[:10]


def _check_dt(s):
    if s in (None, ""):
        return None
    try:
        return datetime.fromisoformat(s).strftime("%Y-%m-%dT%H:%M")
    except ValueError:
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
    params.append(brand_id + ":%")
    return f" AND {col} LIKE ?"


def _scope(request, brand_id, col, params):
    """Lọc theo dự án: brand_id cụ thể (kiểm tra quyền) hoặc các dự án người này được xem."""
    if brand_id:
        check_brand(request, brand_id)
        params.append(brand_id)
        return f" AND {col}=?"
    allowed = auth.allowed_brands(request)
    if allowed is None:
        return ""
    params.extend(sorted(allowed))
    return f" AND {col} IN ({','.join('?' * len(allowed)) or 'NULL'})"


def _today():
    return jobs.today_vn()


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
    require_manager(request)
    return [_proj_out(b) for b in read_accounts_raw()["brands"]]


def _new_brand(name, chans, knowledge=None):
    """Thêm dự án vào accounts.yaml + tạo file thông tin. Gọi khi đã giữ _proj_lock."""
    data = read_accounts_raw()
    if any((b.get("name") or "").strip().lower() == name.lower() for b in data["brands"]):
        raise HTTPException(400, "Đã có dự án tên này")
    ids = {b["id"] for b in data["brands"]}
    bid, i = slug(name), 2
    while bid in ids:
        bid, i = f"{slug(name)}_{i}", i + 1
    data["brands"].append({"id": bid, "name": name, "language": "vi",
                           "accounts": {p: ({"handle": h} if h else {}) for p, h in chans.items()}})
    write_accounts_raw(data)
    kf = BASE_DIR / "knowledge" / f"{bid}.md"
    kf.parent.mkdir(exist_ok=True)
    if knowledge is not None:
        if kf.exists() and kf.read_text(encoding="utf-8").strip() not in ("", knowledge.strip()):
            execute("INSERT INTO knowledge_versions(brand_id, content, saved_by, saved_at) VALUES (?,?,?,?)",
                    (bid, kf.read_text(encoding="utf-8"), "Tự động", now_iso()))
        kf.write_text(knowledge, encoding="utf-8")
    elif not kf.exists() or "dữ liệu giả" in kf.read_text(encoding="utf-8")[:200]:
        kf.write_text(f"# {name}\n\n## Giới thiệu\n- (mô tả ngắn về dự án)\n\n## Giọng văn\n- \n\n## Không được\n- \n",
                      encoding="utf-8")
    return bid


@app.post("/api/projects")
def create_project(request: Request, body: ProjectIn):
    require_manager(request)
    name = (body.name or "").strip()[:80]
    if not name:
        raise HTTPException(400, "Nhập tên dự án")
    chans = _clean_channels(body.channels)
    with _proj_lock:
        bid = _new_brand(name, chans)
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
    upload_id: Optional[str] = None      # import bằng .zip: tài nguyên đi kèm


def _find_by_name(data, name):
    return next((x for x in data["brands"] if (x.get("name") or "").strip().lower() == name.strip().lower()), None)


@app.post("/api/projects/parse")
async def parse_project_file(request: Request, file: UploadFile = File(...)):
    """Bước 1: đọc file .md hoặc .zip (md + tài nguyên), CHƯA lưu gì. Trả về tên, kênh, nội dung để kiểm tra/sửa."""
    if is_claude(request):
        raise HTTPException(403, "Claude không thêm dự án")
    if (file.filename or "").lower().endswith(".zip"):
        try:
            uid = await run_in_threadpool(projfiles.save_upload, file.file, file.filename)
            z = await run_in_threadpool(projfiles.inspect, uid)
        except projfiles.ZipError as e:
            raise HTTPException(400, str(e))
        text = z.pop("md_text") or ""
        base = re.sub(r"\.zip$", "", file.filename, flags=re.I)
        out = _project_preview(text, z["md_name"] or base, z["md_name"] or "")
        if not out["name"]:
            out["name"] = base.replace("_", " ").replace("-", " ").strip()
            out["existing"] = _existing_brief(out["name"])
        out["zip"] = {"upload_id": uid, **z}
        return out
    raw = await file.read(300_001)
    if len(raw) > 300_000:
        raise HTTPException(400, "File quá lớn (tối đa 300 KB)")
    if not (file.filename or "").lower().endswith((".md", ".txt", ".markdown")):
        raise HTTPException(400, "Chỉ nhận file .md")
    try:
        text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise HTTPException(400, "File phải lưu dạng UTF-8")
    return _project_preview(text, file.filename)


def _existing_brief(name):
    b = _find_by_name(read_accounts_raw(), name) if name else None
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


def _project_preview(text, filename, md_name=None):
    name, chans = parse_project_md(text, filename) if text else ("", {})
    if name.lower() in ("tên dự án", "ten du an"):
        name = ""
    b = _find_by_name(read_accounts_raw(), name) if name else None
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
    who = actor(request)
    with _proj_lock:
        data = read_accounts_raw()
        b = _find_by_name(data, name)
        if not b:
            bid = _new_brand(name, chans, text or None)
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
        path.write_text(text, encoding="utf-8")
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
        b = next((x for x in data["brands"] if x["id"] == bid), None)
        if not b:
            raise HTTPException(404, "Không có dự án này")
        if body.name is not None:
            name = body.name.strip()[:80]
            if not name:
                raise HTTPException(400, "Nhập tên dự án")
            if any(x is not b and (x.get("name") or "").strip().lower() == name.lower() for x in data["brands"]):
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
    path.write_text(body.knowledge, encoding="utf-8")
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
    check_brand(request, body.brand_id)
    if not (body.label or "").strip() or not (body.value or "").strip():
        raise HTTPException(400, "Nhập tên và nội dung")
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
    rows = auth.members(brand_id, active_only=not include_inactive)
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
def create_member(request: Request, body: MemberIn):
    require_manager(request)
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(400, "Nhập tên")
    if one("SELECT id FROM members WHERE name=?", (name,)):
        raise HTTPException(400, "Tên này đã có")
    data = _member_data(body, request)
    if data.get("password_hash") and data.get("role", "staff") != "manager" and not auth.login_required():
        raise HTTPException(400, "Người đầu tiên đặt mật khẩu phải là quản lý (để không bị khóa ngoài)")
    mid = execute("INSERT INTO members(name, skills, brands, role, password_hash, created_at) VALUES (?,?,?,?,?,?)",
                  (name, data.get("skills"), data.get("brands", "*"), data.get("role", "staff"),
                   data.get("password_hash"), now_iso()))
    log("INFO", f"{actor(request)} thêm thành viên {name}")
    return one("SELECT id, name, skills, brands, role, active FROM members WHERE id=?", (mid,))


@app.patch("/api/members/{mid}")
def update_member(request: Request, mid: int, body: MemberIn):
    require_manager(request)
    m = one("SELECT * FROM members WHERE id=?", (mid,))
    if not m:
        raise HTTPException(404)
    data = _member_data(body, request)
    data.pop("name", None)
    if data.get("password_hash") and m["role"] != "manager" and data.get("role") != "manager" \
            and not auth.login_required():
        raise HTTPException(400, "Người đầu tiên đặt mật khẩu phải là quản lý (để không bị khóa ngoài)")
    losing_login = ("password_hash" in data and not data["password_hash"]) or data.get("active") == 0 \
        or data.get("role") == "staff"
    if losing_login and m["role"] == "manager" and m["password_hash"]:
        others_mgr = one("SELECT id FROM members WHERE id!=? AND active=1 AND role='manager' AND password_hash IS NOT NULL "
                         "AND password_hash!=''", (mid,))
        others_pw = one("SELECT id FROM members WHERE id!=? AND active=1 AND password_hash IS NOT NULL AND password_hash!=''",
                        (mid,))
        if others_pw and not others_mgr:
            raise HTTPException(400, "Đây là quản lý cuối cùng có mật khẩu. Gỡ mật khẩu của các thành viên khác trước "
                                     "(hoặc thêm quản lý khác), nếu không sẽ không ai đăng nhập quản lý được.")
    for k, v in data.items():
        execute(f"UPDATE members SET {k}=? WHERE id=?", (v, mid))
    if "password_hash" in data or data.get("active") == 0:
        execute("DELETE FROM sessions WHERE member_id=?", (mid,))
    return one("SELECT id, name, skills, brands, role, active FROM members WHERE id=?", (mid,))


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
            out.append({"metric": k["metric"], "target": float(k.get("target") or 0)})
        except (TypeError, ValueError):
            raise HTTPException(400, "KPI target phải là số")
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
    check_brand(request, body.brand_id)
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
    for k, v in data.items():
        execute(f"UPDATE campaigns SET {k}=? WHERE id=?", (v, cid))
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
    return query(sql + " ORDER BY t.due_date IS NULL, t.due_date, t.priority='high' DESC, t.id", params)


@app.get("/api/tasks/{tid}")
def get_task(request: Request, tid: int):
    _get("tasks", tid, request)
    return one(TASK_SELECT + " AND t.id=?", (tid,))


@app.post("/api/tasks")
def create_task(request: Request, body: TaskIn):
    if not (body.title or "").strip():
        raise HTTPException(400, "Thiếu tên công việc")
    bid = body.brand_id or _brand_of(body.account_key)
    check_brand(request, bid)
    who = actor(request)
    tid = execute(
        "INSERT INTO tasks(title, description, campaign_id, brand_id, account_key, assignee, due_date, priority, "
        "status, created_by, request_id, content_id, result, link, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (body.title.strip(), body.description, body.campaign_id, bid, body.account_key, body.assignee,
         _check_date(body.due_date, "due_date"), _check_enum(body.priority, PRIORITY, "priority") or "normal",
         _check_enum(body.status, TASK_STATUS, "status") or "todo",
         "claude" if is_claude(request) else (body.created_by or who),
         _claude_request_id(request, body.request_id), body.content_id, body.result, body.link, now_iso(), now_iso()))
    record("task", tid, bid, who, "create", body.title.strip())
    return one("SELECT * FROM tasks WHERE id=?", (tid,))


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
    if data.get("account_key"):
        check_brand(request, _brand_of(data["account_key"]))
    for k, v in data.items():
        execute(f"UPDATE tasks SET {k}=?, updated_at=? WHERE id=?", (v, now_iso(), tid))
    _log_changes("task", old, data, actor(request))
    if data.get("status") == "done" and old["status"] != "done":
        _sync_content_from_tasks(old.get("content_id") if "content_id" not in data else data["content_id"])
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
    return _with_warn(query(sql + " ORDER BY x.planned_at IS NULL, x.planned_at, x.id LIMIT 1000", params))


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
    bid = body.brand_id or _brand_of(body.account_key)
    check_brand(request, bid)
    xid = execute(
        "INSERT INTO contents(title, brief, caption, brand_id, account_key, campaign_id, assignee, planned_at, status, "
        "post_url, link, checklist, format, request_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (body.title.strip(), body.brief, body.caption, bid, body.account_key, body.campaign_id, body.assignee,
         _check_dt(body.planned_at), status, body.post_url, body.link, _check_checklist(body.checklist), _fmt(body.format),
         _claude_request_id(request, body.request_id), now_iso(), now_iso()))
    record("content", xid, bid, actor(request), "create", body.title.strip())
    return get_content(request, xid)


@app.patch("/api/contents/{xid}")
def update_content(request: Request, xid: int, body: ContentIn):
    old = _get("contents", xid, request)
    data = body.model_dump(exclude_unset=True)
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
            if PLACEHOLDER.search(merged.get("caption") or ""):
                raise HTTPException(400, "Caption còn chỗ trống [ ]. Điền thông tin đã chốt trước khi duyệt")
            cl = json.loads(merged.get("checklist") or "[]")
            if cl and not all(i.get("done") for i in cl):
                raise HTTPException(400, "Checklist chưa xong")
            data["approved_by"], data["approved_at"] = who, now_iso()
        if st == "posted":
            if not merged.get("post_url"):
                raise HTTPException(400, "Dán link bài đã đăng trước khi chọn 'Đã đăng'")
            if not old.get("approved_at"):
                if user(request)["role"] != "manager":
                    raise HTTPException(400, "Bài chưa được duyệt")
                data["approved_by"], data["approved_at"] = who, now_iso()
            data["posted_at"] = now_iso()
    # sửa caption sau khi đã duyệt -> phải duyệt lại
    if old["status"] == "ready" and "caption" in data and data["caption"] != old.get("caption") and st in (None, "ready"):
        data["status"], data["approved_by"], data["approved_at"] = "review", None, None
        record("content", xid, old["brand_id"], who, "change", "Caption bị sửa sau khi duyệt → quay lại Chờ duyệt")
    if data.get("account_key"):
        check_brand(request, _brand_of(data["account_key"]))
    for k, v in data.items():
        execute(f"UPDATE contents SET {k}=?, updated_at=? WHERE id=?", (v, now_iso(), xid))
    _log_changes("content", old, data, who)
    if "format" in data and data["format"] != old.get("format"):
        posts_mod.set_format("content", xid, data["format"])
    if data.get("status") == "posted" and old["status"] != "posted":
        _sync_tasks_from_content(old, who)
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
    for k, v in body.metrics.items():
        k = _norm_metric(k)
        if k in POST_METRICS:
            vals[k] = v
    if not vals:
        raise HTTPException(400, f"Chỉ số nhận: {', '.join(POST_METRICS)}")
    src = _check_enum(body.source, ["manual", "browser", "csv", "api"], "source")
    for k, v in vals.items():
        execute(f"UPDATE contents SET {k}=? WHERE id=?", (v, xid))
    execute("UPDATE contents SET stats_at=?, stats_source=? WHERE id=?", (now_iso(), src, xid))
    record("content", xid, old["brand_id"], actor(request), "change",
           "Cập nhật số liệu bài: " + ", ".join(f"{k}={int(v)}" for k, v in vals.items()))
    return get_content(request, xid)


@app.get("/api/posts/performance")
def post_performance(request: Request, brand_id: Optional[str] = None, days: int = 30):
    """Bài đã đăng trong N ngày kèm số liệu & tỉ lệ tương tác, xếp theo tương tác."""
    since = (date.today() - timedelta(days=days)).isoformat()
    p = [since]
    rows = query(f"SELECT id, title, account_key, campaign_id, planned_at, post_url, format, views, reach, likes, comments, "
                 f"shares, saves, stats_at, stats_source FROM contents WHERE {ND} AND status='posted' "
                 f"AND substr(planned_at,1,10) >= ?" + _scope(request, brand_id, "brand_id", p), p)
    for r in rows:
        eng = sum((r[k] or 0) for k in ("likes", "comments", "shares", "saves"))
        r["engagement"] = eng
        r["engagement_rate"] = eng / r["views"] if r["views"] else None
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
    return auth.allowed_brands(request)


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
    since = (datetime.now(timezone(timedelta(hours=7))) - timedelta(days=max(1, min(days, 365)))).strftime("%Y-%m-%dT00:00")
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
    saved = 0
    for p in body.posts:
        url = (p.url or "").strip()
        if not re.match(r"https?://", url):
            continue
        d = p.model_dump()
        d["url"] = url
        d["ext_id"] = posts_mod._norm_url(url) or url
        d["published_at"] = posts_mod._date(p.published_at) if p.published_at else None
        d["format"] = posts_mod.check_format(p.format) if p.format else None
        for m in posts_mod.METRICS:
            if d.get(m) is not None and d[m] < 0:
                d[m] = None
        if posts_mod.upsert(body.account_key, a.brand["id"], a.platform, d, src):
            saved += 1
    if body.followers is not None and body.followers >= 0:
        save_stat(body.account_key, _today(), "followers", body.followers, src)
    log("INFO", f"{actor(request)} ghi số liệu {saved} bài kênh {body.account_key} (nguồn: {src})")
    return {"ok": True, "saved": saved, "followers": body.followers}


# ---- Claude đọc số liệu bằng trình duyệt ----

def _bc_view(bid):
    st = browser_collect.status(bid)
    return {"brand_id": bid, "channels": browser_collect.channels(bid), "busy": browser_collect.is_busy(bid), **st}


@app.get("/api/browser-collect")
def browser_collect_info(request: Request, brand_id: str = ""):
    brands = [b["id"] for b in load_brands() if not brand_id or b["id"] == brand_id]
    allowed = auth.allowed_brands(request)
    brands = [b for b in brands if allowed is None or b in allowed]
    return {"settings": browser_collect.settings(), "missing": browser_collect.ready(),
            "brands": [_bc_view(b) for b in brands]}


class BrowserCollectSettingsIn(BaseModel):
    enabled: Optional[bool] = None
    start: Optional[int] = None
    end: Optional[int] = None
    browser: Optional[str] = None
    profile: Optional[str] = None
    token: Optional[str] = None


@app.put("/api/browser-collect")
def browser_collect_settings(request: Request, body: BrowserCollectSettingsIn):
    if is_claude(request):
        raise HTTPException(403)
    # Chọn trình duyệt/hồ sơ/token: ai bấm "Cập nhật số liệu" cũng làm được. Lịch tự động: chỉ quản lý.
    if body.enabled is not None or body.start is not None or body.end is not None:
        require_manager(request)
    if body.token is not None and len(body.token) > 500:
        raise HTTPException(400, "Mã token không hợp lệ")
    try:
        s = browser_collect.save_settings(body.enabled, body.start, body.end, body.browser, body.profile, body.token)
    except ValueError as e:
        raise HTTPException(400, str(e))
    log("INFO", f"{actor(request)} đổi cài đặt Claude đọc số liệu: {'bật' if s['enabled'] else 'tắt'} {s['start']}h-{s['end']}h, "
                f"trình duyệt {s['browser'] or '(chưa chọn)'} / {s['profile']}")
    return s


class BrowserCollectRunIn(BaseModel):
    brand_id: str = ""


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
    added = browser_collect.enqueue(bids, actor(request))
    if not added:
        if any(browser_collect.is_busy(b) for b in bids):
            raise HTTPException(409, "Claude đang cập nhật số liệu, đợi lượt này xong")
        raise HTTPException(400, "Không có kênh nào cần đọc bằng trình duyệt")
    return {"ok": True, "brands": added}


@app.get("/api/browser-collect/browsers")
def browser_collect_browsers(request: Request):
    """Trình duyệt trên máy chủ + hồ sơ + đã cài tiện ích Playwright chưa (để chọn trong popup)."""
    return {"browsers": browser_collect.browsers(), "extension_url": browser_collect.EXT_URL,
            "settings": browser_collect.settings(), "missing": browser_collect.ready()}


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
        execute("UPDATE schedules SET enabled=?, text=? WHERE id=?", (on, FORMAT_REPORT_TEXT, s["id"]))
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

REQUEST_STATUS = ["pending", "processing", "need_info", "done", "error"]
REQUEST_KINDS = ["plan", "item", "followup", "report", "free"]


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
        text = text or "Làm việc này theo brief."
    if not text:
        raise HTTPException(400, "Nhập nội dung yêu cầu")
    if not get_brand(body.brand_id or ""):
        raise HTTPException(400, "Chọn dự án")
    check_brand(request, body.brand_id)
    if parent and one("SELECT id FROM requests WHERE (id=? OR parent_id=?) AND status IN ('pending','processing')",
                      (parent["id"], parent["id"])):
        raise HTTPException(400, "Yêu cầu này đang được xử lý, đợi xong rồi gửi góp ý tiếp")
    if parent and one("SELECT id FROM requests WHERE (id=? OR parent_id=?) AND status='need_info'", (parent["id"], parent["id"])):
        raise HTTPException(400, "Claude đang chờ bạn bổ sung thông tin cho yêu cầu này; trả lời câu hỏi trước")
    rid = new_request(body.brand_id, text, kind, actor(request), body.target_type, body.target_id,
                      parent and parent["id"], bool(body.preview))
    return get_request(request, rid)


@app.patch("/api/requests/{rid}")
def update_request(request: Request, rid: int, body: RequestIn):
    """Claude gọi (qua finish_request) để ghi kết quả."""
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
    for k, v in data.items():
        execute(f"UPDATE requests SET {k}=?, updated_at=? WHERE id=?", (v, now_iso(), rid))
    return get_request(request, rid)


class AnswerIn(BaseModel):
    text: str


@app.post("/api/requests/{rid}/answer")
def answer_request(request: Request, rid: int, body: AnswerIn):
    """Người yêu cầu trả lời câu hỏi bổ sung của Claude → Claude làm tiếp."""
    if is_claude(request):
        raise HTTPException(403)
    r = one("SELECT * FROM requests WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404)
    check_brand(request, r["brand_id"])
    if r["status"] != "need_info":
        raise HTTPException(400, "Yêu cầu này không chờ bổ sung")
    text = (body.text or "").strip()
    if not text:
        raise HTTPException(400, "Nhập thông tin bổ sung")
    qa = json.loads(r.get("qa") or "[]")
    qa.append({"q": r["result"] or "", "a": text[:3000], "by": actor(request), "at": now_iso()})
    execute("UPDATE requests SET qa=?, status='pending', result=NULL, updated_at=? WHERE id=?",
            (json.dumps(qa, ensure_ascii=False), now_iso(), rid))
    log("INFO", f"Yêu cầu #{rid}: {actor(request)} đã bổ sung thông tin")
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
    new_request(r["brand_id"], "Áp dụng đúng kế hoạch đã đề xuất ở trên: tạo các chiến dịch/việc/bài như đề xuất.",
                "followup", actor(request), parent_id=rid)
    execute("UPDATE requests SET preview=2 WHERE id=?", (rid,))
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
    if "kind" in d:
        _check_enum(d["kind"], REQUEST_KINDS, "kind")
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
    check_brand(request, body.brand_id)
    d = _check_schedule(body.model_dump(exclude_unset=True))
    if not (d.get("title") or "").strip() or not (d.get("text") or "").strip():
        raise HTTPException(400, "Nhập tên và nội dung yêu cầu")
    sid = execute("INSERT INTO schedules(brand_id, title, text, kind, freq, weekday, monthday, time, enabled, created_at) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (body.brand_id, d["title"].strip(), d["text"].strip(), d.get("kind", "plan"), d.get("freq", "weekly"),
                   d.get("weekday", 0), d.get("monthday", 1), d.get("time", "08:00"), d.get("enabled", 1), now_iso()))
    return one("SELECT * FROM schedules WHERE id=?", (sid,))


@app.patch("/api/schedules/{sid}")
def update_schedule(request: Request, sid: int, body: ScheduleIn):
    s = one("SELECT * FROM schedules WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404)
    check_brand(request, s["brand_id"])
    d = _check_schedule(body.model_dump(exclude_unset=True))
    d.pop("brand_id", None)
    for k, v in d.items():
        execute(f"UPDATE schedules SET {k}=? WHERE id=?", (v, sid))
    return one("SELECT * FROM schedules WHERE id=?", (sid,))


@app.delete("/api/schedules/{sid}")
def delete_schedule(request: Request, sid: int):
    s = one("SELECT * FROM schedules WHERE id=?", (sid,))
    if s:
        check_brand(request, s["brand_id"])
        execute("DELETE FROM schedules WHERE id=?", (sid,))
    return {"ok": True}


def run_due_schedules():
    """Gọi mỗi phút: tạo yêu cầu cho các lịch đến giờ (giờ Việt Nam)."""
    now = datetime.now(timezone(timedelta(hours=7)))
    today, hm = now.date().isoformat(), now.strftime("%H:%M")
    for s in query("SELECT * FROM schedules WHERE enabled=1"):
        if s["last_run"] == today or hm < s["time"]:
            continue
        if s["freq"] == "weekly" and now.weekday() != (s["weekday"] or 0):
            continue
        if s["freq"] == "monthly" and now.day != (s["monthday"] or 1):
            continue
        execute("UPDATE schedules SET last_run=? WHERE id=?", (today, s["id"]))
        if get_brand(s["brand_id"]):
            new_request(s["brand_id"], s["text"], s["kind"], f"Lịch tự động: {s['title']}", schedule_id=s["id"])


# =====================================================================
# Số liệu kênh
# =====================================================================

CUMULATIVE = {"followers", "media_count", "views_total"}     # còn lại là chỉ số theo ngày


def _norm_metric(name):
    """'Video Views' -> 'video_views'; một số tên quen thuộc đổi về tên chuẩn."""
    m = re.sub(r"[^0-9a-z]+", "_", (name or "").strip().lower()).strip("_")
    return {"follower": "followers", "followers_count": "followers", "subscribers": "followers",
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
    day = _check_date(body.day, "day") or _today()
    src = _check_enum(body.source, ["manual", "browser", "csv"], "source")
    for m, v in body.metrics.items():
        save_stat(body.account_key, day, _norm_metric(m), v, src)
    log("INFO", f"{actor(request)} ghi {len(body.metrics)} chỉ số cho {body.account_key} ngày {day} (nguồn: {src})")
    return {"ok": True, "account_key": body.account_key, "day": day, "saved": len(body.metrics)}


@app.delete("/api/stats")
def delete_stat(request: Request, account_key: str, day: str, metric: str):
    require_manager(request)
    execute("DELETE FROM stats WHERE account_key=? AND day=? AND metric=?", (account_key, _check_date(day, "day"), metric))
    log("INFO", f"{actor(request)} xóa số liệu {account_key} {day} {metric}")
    return {"ok": True}


def _parse_day(s):
    s = (s or "").strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def _num(s):
    s = (s or "").strip().replace(" ", "")
    if not s:
        return None
    s = s.replace(",", "") if re.fullmatch(r"-?[\d,]+(\.\d+)?", s) else s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


@app.post("/api/stats/import")
async def import_stats(request: Request, account_key: str = Form(...), file: UploadFile = File(...)):
    """CSV: một cột ngày (date/day/ngày) + mỗi chỉ số một cột. Ví dụ file tải từ TikTok Studio."""
    if account_key not in all_adapters():
        raise HTTPException(400, f"Tài khoản không tồn tại: {account_key}")
    check_brand(request, _brand_of(account_key))
    raw = await file.read()
    text = raw.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:2000], delimiters=",;\t")
    except csv.Error:
        dialect = "excel"
    rows = list(csv.reader(io.StringIO(text), dialect=dialect))
    if len(rows) < 2:
        raise HTTPException(400, "File trống hoặc không có dòng dữ liệu")
    header = [h.strip() for h in rows[0]]
    day_col = next((i for i, h in enumerate(header) if _norm_metric(h) in ("date", "day", "ngay", "time")), None)
    if day_col is None:
        raise HTTPException(400, f"Không thấy cột ngày (date/day/ngày). Các cột: {', '.join(header)}")
    saved, bad = 0, 0
    for r in rows[1:]:
        if len(r) <= day_col:
            continue
        day = _parse_day(r[day_col])
        if not day:
            bad += 1
            continue
        for i, h in enumerate(header):
            if i == day_col or i >= len(r):
                continue
            v = _num(r[i])
            if v is not None:
                save_stat(account_key, day, _norm_metric(h), v, "csv")
                saved += 1
    log("INFO", f"Import CSV cho {account_key}: {saved} giá trị, {bad} dòng ngày không đọc được")
    return {"ok": True, "saved": saved, "bad_rows": bad}


@app.get("/api/stats")
def stats(request: Request, days: int = 30, metric: Optional[str] = None, account_key: Optional[str] = None,
          brand_id: Optional[str] = None):
    since = (date.today() - timedelta(days=days)).isoformat()
    sql = "SELECT * FROM stats WHERE day >= ?"
    params = [since]
    if metric:
        sql += " AND metric=?"
        params.append(metric)
    if account_key:
        check_brand(request, _brand_of(account_key))
        sql += " AND account_key=?"
        params.append(account_key)
    if brand_id:
        check_brand(request, brand_id)
    sql += _acc_filter("account_key", brand_id, params)
    return query(sql + " ORDER BY day", params)


def _period(rows):
    """rows sắp theo ngày của 1 kênh + 1 chỉ số trong một kỳ."""
    if not rows:
        return None
    vals = [r["value"] or 0 for r in rows]
    return {"first": vals[0], "last": vals[-1], "total": sum(vals), "avg": sum(vals) / len(vals), "n": len(vals),
            "last_day": rows[-1]["day"], "source": rows[-1]["source"]}


def _anomalies(brand_id):
    """Giá trị bất thường trong 14 ngày gần đây: chỉ số theo ngày > 3 lần trung bình, follower giảm > 5%/ngày."""
    since = (date.today() - timedelta(days=28)).isoformat()
    p = [since]
    series = {}
    for r in query("SELECT * FROM stats WHERE day >= ?" + _acc_filter("account_key", brand_id, p) + " ORDER BY day", p):
        series.setdefault((r["account_key"], r["metric"]), []).append(r)
    out, recent = [], (date.today() - timedelta(days=14)).isoformat()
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
    t = date.today()
    since = (t - timedelta(days=days)).isoformat()
    prev_since = (t - timedelta(days=2 * days)).isoformat()
    p = [prev_since]
    cur, prev = {}, {}
    for r in query("SELECT * FROM stats WHERE day >= ?" + _acc_filter("account_key", brand_id, p) + " ORDER BY day", p):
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
    posted = query(f"SELECT account_key, COUNT(*) n FROM contents WHERE {ND} AND status='posted' AND substr(planned_at,1,10) >= ?"
                   + _acc_filter("account_key", brand_id, p) + " GROUP BY account_key", p)
    p = [since] + ([brand_id] if brand_id else [])
    tasks_done = one(f"SELECT COUNT(*) n FROM tasks WHERE {ND} AND status='done' AND updated_at >= ?"
                     + (" AND brand_id=?" if brand_id else ""), p)["n"]
    return {"days": days, "since": since, "metrics": sorted(metrics, key=lambda x: (x["account_key"], x["metric"])),
            "posted": posted, "tasks_done": tasks_done, "anomalies": _anomalies(brand_id)}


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
    need_post_stats = query(f"SELECT id, title, account_key, planned_at FROM contents WHERE {ND} AND status='posted' "
                            f"AND stats_at IS NULL AND planned_at < ? AND planned_at >= ?" + bf + " ORDER BY planned_at",
                            [(t - timedelta(days=1)).isoformat(), (t - timedelta(days=14)).isoformat()] + bp)
    p = []
    af = _acc_filter("account_key", brand_id, p)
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
                             f"AND planned_at >= ? AND planned_at < ?", [ws.isoformat(), we.isoformat()]),
            "requests_open": g("SELECT COUNT(*) n FROM requests WHERE brand_id=? AND status IN ('pending','processing')"),
            "stale_channels": sum(1 for k, a in adapters.items() if a.brand["id"] == bid and not a.uses_api
                                  and (last.get(k) or "") < stale_before),
            "behind_kpis": sum(1 for c in query(f"SELECT * FROM campaigns WHERE brand_id=? AND {ND} AND status='active'", (bid,))
                               for k in _kpi_progress(c) if k["behind"]),
        })
    names = [m["name"] for m in auth.members()]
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
    p = [who, (date.today() + timedelta(days=7)).isoformat()]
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
    return query("SELECT * FROM logs ORDER BY id DESC LIMIT ?", (limit,))


@app.post("/api/jobs/{name}/run")
def run_job(request: Request, name: str):
    require_manager(request)
    if name not in jobs.JOBS:
        raise HTTPException(404)
    return jobs.JOBS[name]()


@app.get("/api/backups")
def backups(request: Request):
    require_manager(request)
    return {"backups": backup.list_backups(), "keep": backup.KEEP, "extra_dir": backup.EXTRA or None}


@app.post("/api/backups")
def backup_now(request: Request):
    require_manager(request)
    return backup.run_backup("tay")


class RestoreIn(BaseModel):
    name: str


@app.post("/api/backups/restore")
def backup_restore(request: Request, body: RestoreIn):
    require_manager(request)
    try:
        backup.restore(body.name)
    except FileNotFoundError:
        raise HTTPException(404, "Không có bản sao lưu này")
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
    need = query("SELECT r.id, r.parent_id, r.brand_id, r.requested_by FROM requests r WHERE r.status='need_info'" + sc, params)
    busy = one("SELECT COUNT(*) n FROM requests WHERE status IN ('pending','processing')")["n"]
    return {"stamp": stamp, "need_info": need, "busy": busy}


# ---------- Cập nhật phần mềm từ GitHub ----------
class UpdateIn(BaseModel):
    sha: str


@app.get("/api/update")
def update_status(request: Request, check: bool = False):
    require_manager(request)
    st = updater.status()
    if check:
        try:
            st["latest"] = updater.latest()
        except Exception as e:
            st["check_error"] = str(e)
    return st


@app.post("/api/update")
def update_run(request: Request, body: UpdateIn):
    require_manager(request)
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
    require_manager(request)
    return {"token": auth.api_token(), "url": f"http://127.0.0.1:{PORT}",
            "public_url": str(request.base_url).rstrip("/")}


@app.post("/api/settings/token/rotate")
def rotate_token(request: Request):
    require_manager(request)
    kv_set("api_token", None)
    execute("DELETE FROM kv WHERE key='api_token'")
    return {"token": auth.api_token()}


def run():
    print(f"SocialHub {VERSION} đang chạy: http://{'localhost' if HOST in ('127.0.0.1', '0.0.0.0') else HOST}:{PORT}")
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")


if __name__ == "__main__":
    run()
