"""Người dùng & quyền.

- Bắt buộc đăng nhập bằng tài khoản (email + mật khẩu, xem accounts.py). Mỗi phiên đang mở 1 workspace:
  chỉ thấy các dự án của workspace đó. Vai trò trong workspace: owner/member (làm được mọi việc của workspace,
  tương đương "manager" cũ) | viewer (chỉ xem). Quản trị hệ thống (is_admin): cài đặt máy chủ, sao lưu, nhật ký.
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

from .config import INTERNAL_MODE, SITE_PASSWORD
from . import accounts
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
    return secrets.compare_digest(hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8", "replace"), bytes.fromhex(salt), 200_000).hex(), h)


def login_required():
    return True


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
    return not gate_enabled() or secrets.compare_digest((request.cookies.get(GATE_COOKIE, "") or "").encode("utf-8", "replace"), gate_value().encode())


def check_site_password(pw):
    return gate_enabled() and secrets.compare_digest((pw or "").encode("utf-8", "replace"), SITE_PASSWORD.encode())


def client_key(request: Request):
    host = request.client.host if request.client else "?"
    if host in ("127.0.0.1", "::1"):
        # Chỉ tin header khi đi qua proxy trên chính máy này (cloudflared/Caddy). Phần tử CUỐI do proxy ghi, các phần
        # tử trước do người gọi tự điền được nên không dùng để tính số lần thử sai.
        cf = (request.headers.get("cf-connecting-ip") or "").strip()
        fwd = (request.headers.get("x-forwarded-for") or "").split(",")[-1].strip()
        return cf or fwd or host
    return host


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

def create_session(uid, wid=None):
    return accounts.create_session(uid, wid)


def drop_session(t):
    accounts.drop_session(t)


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
        if secrets.compare_digest(tok.encode("utf-8", "replace"), api_token().encode()):
            return {"name": actor_hdr or "Claude", "role": "claude", "brands": "*", "kind": "claude", "run": None}
        return None
    if not gate_ok(request):
        return None
    sess = accounts.session(request.cookies.get(SESSION_COOKIE))
    if not sess:
        return None
    wid = sess["workspace_id"]
    role = sess["ws_role"]
    if INTERNAL_MODE:
        # Chế độ nội bộ: ai đăng nhập vào cũng xem & xử lý được toàn bộ dự án/kênh của hệ thống
        return {"name": sess["name"], "role": "manager", "kind": "user", "brands": "*",
                "id": sess["id"], "email": sess["email"], "ws": wid, "ws_role": "owner" if sess["is_admin"] else role, "is_admin": bool(sess["is_admin"]),
                "verified": True, "token": sess["token"], "run": None}
    return {"name": sess["name"], "role": "viewer" if role == "viewer" else "manager", "kind": "user",
            "id": sess["id"], "email": sess["email"], "ws": wid, "ws_role": role, "is_admin": bool(sess["is_admin"]),
            "verified": bool(sess["email_verified"]), "token": sess["token"],
            "allowed": accounts.workspace_brand_ids(wid) if wid else [], "run": None}


def user(request: Request):
    return getattr(request.state, "user", None) or {"name": "?", "role": "viewer", "allowed": [], "run": None}


def actor(request: Request):
    return user(request)["name"]


def is_claude(request: Request):
    return user(request)["role"] == "claude"


def require_manager(request: Request):
    """Làm việc trong workspace (chủ / thành viên). Người "chỉ xem" bị chặn."""
    if user(request)["role"] != "manager":
        raise HTTPException(403, "Bạn chỉ có quyền xem trong workspace này")


def require_admin(request: Request):
    """Việc của máy chủ (sao lưu, cập nhật, nhật ký, cài đặt hệ thống): chỉ quản trị hệ thống."""
    if not user(request).get("is_admin"):
        raise HTTPException(403, "Chỉ quản trị hệ thống mới làm được việc này")


def require_owner(request: Request):
    u = user(request)
    if u.get("ws_role") != "owner":
        raise HTTPException(403, "Chỉ chủ workspace mới làm được việc này")


def current_ws(request: Request):
    return user(request).get("ws")


def allowed_brands(request: Request):
    """None = mọi dự án, hoặc set các brand_id được phép."""
    u = user(request)
    if u.get("run"):
        return {u["run"]["brand_id"]}
    if "allowed" in u:
        return set(u["allowed"] or [])
    b = (u.get("brands") or "*").strip()
    return None if b == "*" else {x.strip() for x in b.split(",") if x.strip()}


def check_brand(request: Request, brand_id):
    """Chặn thao tác ngoài các dự án được phép (Claude chạy theo yêu cầu bị khóa vào 1 dự án)."""
    allowed = allowed_brands(request)
    if allowed is not None and brand_id not in allowed:
        raise HTTPException(403, f"Không có quyền với dự án {brand_id or '(không rõ)'}")
    if allowed is None and brand_id and not accounts.project_exists(brand_id):
        # Nội bộ: ai cũng vào được mọi dự án, nhưng phải là dự án có thật (mã dự án còn được ghép vào đường dẫn file)
        raise HTTPException(404, "Không có dự án này (có thể đã bị ẩn)")


def run_request_id(request: Request):
    run = user(request).get("run")
    return run["request_id"] if run else None


def members(brand_id=None, active_only=True, wid=None):
    """Người trong workspace (hoặc toàn bộ nhân viên công ty khi bật INTERNAL_MODE): tên dùng để giao việc."""
    if INTERNAL_MODE:
        rows = query("SELECT id, name, email, is_admin, status FROM users ORDER BY id")
        return [{"id": m["id"], "name": m["name"], "email": m["email"],
                 "role": "owner" if m["is_admin"] else "member", "skills": "", "brands": "*",
                 "active": 1 if m["status"] == "active" else 0}
                for m in rows if not active_only or m["status"] == "active"]
    if brand_id and not wid:
        wid = accounts.project_workspace(brand_id)
    if not wid:
        return []
    return [{"id": m["id"], "name": m["name"], "email": m["email"], "role": m["role"], "skills": "", "brands": "*",
             "active": 1 if m["status"] == "active" else 0}
            for m in accounts.workspace_members(wid) if not active_only or m["status"] == "active"]
