"""Người dùng & quyền.

- Chưa ai có mật khẩu: không cần đăng nhập; mỗi người chọn "Tôi là..." trên trình duyệt (gửi header X-Actor).
- Có ít nhất 1 thành viên đặt mật khẩu: bắt đăng nhập (cookie phiên). Vai trò: manager (quản lý) | staff (nhân viên).
- Claude gọi API bằng token (header X-SocialHub-Token):
    * token chung (api_token, xem ở Cài đặt) cho Claude Desktop/Code;
    * token tạm cho mỗi lần chạy yêu cầu, bị khóa vào đúng dự án + yêu cầu đó.
"""
import hashlib
import hmac
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote

from fastapi import HTTPException, Request

from .config import SITE_PASSWORD
from .db import execute, kv_get, kv_set, one, query

SESSION_COOKIE = "sh_session"
SESSION_DAYS = 30
_run_tokens = {}            # token -> {"brand_id", "request_id"}
_rt_lock = threading.Lock()


# ---------- mật khẩu ----------

def hash_password(pw):
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()
    return f"pbkdf2${salt}${h}"


def check_password(pw, stored):
    try:
        _, salt, h = (stored or "").split("$")
    except ValueError:
        return False
    return secrets.compare_digest(hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex(), h)


def login_required():
    return bool(one("SELECT id FROM members WHERE active=1 AND password_hash IS NOT NULL AND password_hash!=''"))


# ---------- mật khẩu chung (SITE_PASSWORD) ----------

GATE_COOKIE = "sh_gate"
GATE_DAYS = 90
_fails = {}                 # ip -> [thời điểm nhập sai]
_f_lock = threading.Lock()


def gate_enabled():
    return bool(SITE_PASSWORD)


def gate_value():
    """Giá trị cookie: đổi mật khẩu chung => mọi máy phải nhập lại."""
    s = kv_get("gate_secret")
    if not s:
        s = secrets.token_hex(32)
        kv_set("gate_secret", s)
    return hmac.new(s.encode(), SITE_PASSWORD.encode(), "sha256").hexdigest()


def gate_ok(request: Request):
    return not gate_enabled() or secrets.compare_digest(request.cookies.get(GATE_COOKIE, "") or "", gate_value())


def check_site_password(pw):
    return gate_enabled() and secrets.compare_digest((pw or "").encode(), SITE_PASSWORD.encode())


def client_key(request: Request):
    fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    return fwd or (request.client.host if request.client else "?")


def gate_blocked(key, limit=10, window=900):
    now = time.time()
    with _f_lock:
        lst = [x for x in _fails.get(key, []) if now - x < window]
        _fails[key] = lst
        return len(lst) >= limit


def gate_fail(key):
    with _f_lock:
        _fails.setdefault(key, []).append(time.time())


# ---------- token ----------

def api_token():
    t = kv_get("api_token")
    if not t:
        t = secrets.token_urlsafe(24)
        kv_set("api_token", t)
    return t


def new_run_token(brand_id, request_id):
    t = secrets.token_urlsafe(24)
    with _rt_lock:
        _run_tokens[t] = {"brand_id": brand_id, "request_id": request_id}
    return t


def drop_run_token(t):
    with _rt_lock:
        _run_tokens.pop(t, None)


# ---------- phiên ----------

def create_session(member_id):
    t = secrets.token_urlsafe(32)
    exp = (datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)).isoformat()
    execute("INSERT INTO sessions(token, member_id, expires_at) VALUES (?,?,?)", (t, member_id, exp))
    execute("DELETE FROM sessions WHERE expires_at < ?", (datetime.now(timezone.utc).isoformat(),))
    return t


def drop_session(t):
    execute("DELETE FROM sessions WHERE token=?", (t,))


def _member_by_session(t):
    if not t:
        return None
    return one("SELECT m.* FROM sessions s JOIN members m ON m.id=s.member_id "
               "WHERE s.token=? AND s.expires_at > ? AND m.active=1", (t, datetime.now(timezone.utc).isoformat()))


# ---------- xác định người gọi ----------

def resolve(request: Request):
    """Gắn request.state.user = {name, role, brands, kind, run}. Trả None nếu cần đăng nhập mà chưa đăng nhập."""
    tok = request.headers.get("x-socialhub-token")
    actor_hdr = unquote(request.headers.get("x-actor", "") or "").strip()[:60]
    if tok:
        with _rt_lock:
            run = _run_tokens.get(tok)
        if run:
            return {"name": actor_hdr or f"Claude (YC #{run['request_id']})", "role": "claude", "brands": "*",
                    "kind": "claude", "run": run}
        if secrets.compare_digest(tok, api_token()):
            return {"name": actor_hdr or "Claude", "role": "claude", "brands": "*", "kind": "claude", "run": None}
        return None
    if not gate_ok(request):
        return None
    if login_required():
        m = _member_by_session(request.cookies.get(SESSION_COOKIE))
        if not m:
            return None
        return {"name": m["name"], "role": m["role"], "brands": m["brands"] or "*", "kind": "member",
                "id": m["id"], "run": None}
    # chế độ không đăng nhập: ai cũng là quản lý, tên lấy từ "Tôi là..."
    return {"name": actor_hdr or "Ẩn danh", "role": "manager", "brands": "*", "kind": "open", "run": None}


def user(request: Request):
    return getattr(request.state, "user", None) or {"name": "?", "role": "staff", "brands": "*", "run": None}


def actor(request: Request):
    return user(request)["name"]


def is_claude(request: Request):
    return user(request)["role"] == "claude"


def require_manager(request: Request):
    if user(request)["role"] != "manager":
        raise HTTPException(403, "Chỉ quản lý mới làm được việc này")


def allowed_brands(request: Request):
    """None = mọi dự án, hoặc set các brand_id được phép."""
    u = user(request)
    if u.get("run"):
        return {u["run"]["brand_id"]}
    b = (u.get("brands") or "*").strip()
    return None if b == "*" else {x.strip() for x in b.split(",") if x.strip()}


def check_brand(request: Request, brand_id):
    """Chặn thao tác ngoài các dự án được phép (Claude chạy theo yêu cầu bị khóa vào 1 dự án)."""
    allowed = allowed_brands(request)
    if allowed is not None and brand_id not in allowed:
        raise HTTPException(403, f"Không có quyền với dự án {brand_id or '(không rõ)'}")


def run_request_id(request: Request):
    run = user(request).get("run")
    return run["request_id"] if run else None


def members(brand_id=None, active_only=True):
    rows = query("SELECT id, name, skills, brands, role, active, (password_hash IS NOT NULL AND password_hash!='') "
                 "has_password FROM members" + (" WHERE active=1" if active_only else "") + " ORDER BY name")
    if brand_id:
        rows = [m for m in rows if (m["brands"] or "*") == "*" or brand_id in [x.strip() for x in m["brands"].split(",")]]
    return rows
