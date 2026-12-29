"""Tài khoản người dùng & workspace (bản SaaS).

- Người dùng đăng ký bằng email + mật khẩu. Người đăng ký ĐẦU TIÊN là quản trị hệ thống (is_admin) và nhận
  workspace cũ chứa các dự án có sẵn (từ config/accounts.yaml).
- Mỗi người có ít nhất 1 workspace. Mời người khác bằng email -> cùng thấy mọi dự án/kênh của workspace.
- Vai trò trong workspace: owner (chủ: thanh toán, mời/xóa người) | member (làm việc) | viewer (chỉ xem).
- Dự án (brand) thuộc đúng 1 workspace: bảng projects (thay accounts.yaml).
"""
import json
import re
import secrets
import unicodedata
from datetime import datetime, timedelta, timezone

from .db import conn, execute, kv_get, kv_set, now_iso, one, query, tx

ROLES = ("owner", "member", "viewer")
ROLE_VI = {"owner": "Chủ", "member": "Thành viên", "viewer": "Chỉ xem"}
SESSION_DAYS = 30
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    password_hash TEXT,
    email_verified INTEGER NOT NULL DEFAULT 0,
    is_admin INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',      -- active|disabled
    created_at TEXT NOT NULL,
    last_login TEXT
);
CREATE TABLE IF NOT EXISTS workspaces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    owner_id INTEGER,
    plan TEXT NOT NULL DEFAULT 'free',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workspace_members (
    workspace_id INTEGER NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'member',
    created_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, user_id)
);
CREATE TABLE IF NOT EXISTS invites (
    token TEXT PRIMARY KEY,
    workspace_id INTEGER NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'member',
    invited_by INTEGER,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    accepted_at TEXT
);
CREATE TABLE IF NOT EXISTS user_sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workspace_id INTEGER,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS email_tokens (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,                         -- verify|reset
    expires_at TEXT NOT NULL,
    used_at TEXT
);
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,                        -- brand_id (duy nhất toàn hệ thống)
    workspace_id INTEGER REFERENCES workspaces(id),
    data TEXT NOT NULL,                         -- JSON: name, language, accounts, knowledge_file...
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_projects_ws ON projects(workspace_id);
CREATE INDEX IF NOT EXISTS idx_wm_user ON workspace_members(user_id);
"""

_ready = False


def ensure_schema():
    global _ready
    if not _ready:
        with tx() as c:
            c.executescript(SCHEMA)
        _ready = True


def _utc(days=0, hours=0):
    return (datetime.now(timezone.utc) + timedelta(days=days, hours=hours)).replace(microsecond=0).isoformat()


def norm_email(e):
    e = (e or "").strip().lower()
    if not EMAIL_RE.match(e):
        raise ValueError("Email không hợp lệ")
    return e


# ---------- dự án (thay accounts.yaml) ----------

def legacy_workspace():
    """Workspace chứa các dự án có từ trước (bản nội bộ). Tạo nếu chưa có."""
    ensure_schema()
    wid = kv_get("legacy_workspace_id")
    if wid and one("SELECT id FROM workspaces WHERE id=?", (wid,)):
        return wid
    wid = execute("INSERT INTO workspaces(name, owner_id, created_at) VALUES (?,?,?)",
                  ("Workspace chính", None, now_iso()))
    kv_set("legacy_workspace_id", wid)
    return wid


def read_projects():
    ensure_schema()
    out = []
    for r in query("SELECT id, workspace_id, data FROM projects ORDER BY created_at, id"):
        d = json.loads(r["data"] or "{}")
        d["id"] = r["id"]
        d["workspace_id"] = r["workspace_id"]
        out.append(d)
    return out


def write_projects(brands):
    """Ghi lại toàn bộ danh sách (giữ cách dùng cũ của accounts.yaml): thêm/sửa theo id, dự án không còn trong danh
    sách thì xóa khỏi bảng (dữ liệu việc/bài/số liệu vẫn giữ)."""
    ensure_schema()
    ts = now_iso()
    with tx() as c:
        have = {r[0] for r in c.execute("SELECT id FROM projects")}
        keep = set()
        for b in brands:
            bid = b["id"]
            keep.add(bid)
            ws = b.get("workspace_id")
            data = {k: v for k, v in b.items() if k not in ("id", "workspace_id", "knowledge", "knowledge_path")}
            if bid in have:
                c.execute("UPDATE projects SET data=?, workspace_id=COALESCE(?, workspace_id), updated_at=? WHERE id=?",
                          (json.dumps(data, ensure_ascii=False), ws, ts, bid))
            else:
                c.execute("INSERT INTO projects(id, workspace_id, data, created_at, updated_at) VALUES (?,?,?,?,?)",
                          (bid, ws, json.dumps(data, ensure_ascii=False), ts, ts))
        for bid in have - keep:
            c.execute("DELETE FROM projects WHERE id=?", (bid,))


def migrate_yaml(read_yaml):
    """Lần đầu: chuyển dự án từ accounts.yaml vào database, gắn vào workspace chính."""
    ensure_schema()
    if kv_get("projects_migrated"):
        return 0
    n = 0
    if not one("SELECT id FROM projects LIMIT 1"):
        brands = read_yaml()
        if brands:
            wid = legacy_workspace()
            for b in brands:
                b["workspace_id"] = wid
            write_projects(brands)
            n = len(brands)
    kv_set("projects_migrated", True)
    return n


def fix_orphan_projects():
    wid = None
    if one("SELECT id FROM projects WHERE workspace_id IS NULL LIMIT 1"):
        wid = legacy_workspace()
        execute("UPDATE projects SET workspace_id=? WHERE workspace_id IS NULL", (wid,))


def is_internal(wid):
    """Workspace chính (của chủ tool). Ở chế độ INTERNAL_MODE=1 mọi dự án đều là nội bộ."""
    from .config import INTERNAL_MODE
    if INTERNAL_MODE:
        return True
    return bool(wid) and wid == kv_get("legacy_workspace_id")


def internal_brand_ids():
    from .config import INTERNAL_MODE
    if INTERNAL_MODE:
        return {r["id"] for r in query("SELECT id FROM projects")}
    wid = kv_get("legacy_workspace_id")
    return set(workspace_brand_ids(wid)) if wid else set()


def workspace_brand_ids(wid):
    return [r["id"] for r in query("SELECT id FROM projects WHERE workspace_id=?", (wid,))]


def project_exists(bid):
    return bool(one("SELECT 1 x FROM projects WHERE id=?", (bid,)))


def project_workspace(bid):
    r = one("SELECT workspace_id FROM projects WHERE id=?", (bid,))
    return r and r["workspace_id"]


# ---------- người dùng ----------

def user_count():
    ensure_schema()
    return one("SELECT COUNT(*) n FROM users")["n"]


def get_user(uid):
    return one("SELECT id, email, name, email_verified, is_admin, status, created_at, last_login FROM users WHERE id=?",
               (uid,))


def user_by_email(email):
    return one("SELECT * FROM users WHERE email=?", (email,))


def _name_key(name):
    return " ".join(unicodedata.normalize("NFC", name or "").split()).casefold()


def name_taken(name, uid=None):
    """Nội bộ: việc được giao theo tên nên hai người không được trùng tên (không phân biệt hoa thường)."""
    from .config import INTERNAL_MODE
    k = _name_key(name)
    return INTERNAL_MODE and any(_name_key(u["name"]) == k for u in query("SELECT id, name FROM users") if u["id"] != uid)


def rename_user(uid, name):
    """Đổi tên và chuyển luôn việc, bài, yêu cầu đang đứng tên cũ sang tên mới."""
    from .config import INTERNAL_MODE
    if name_taken(name, uid):
        raise ValueError(f"Đã có người tên “{name}”. Thêm họ hoặc biệt danh để không lẫn việc của nhau.")
    old = get_user(uid)["name"]
    move = INTERNAL_MODE and old != name and not one("SELECT id FROM users WHERE name=? AND id!=?", (old, uid))
    with tx() as c:
        c.execute("UPDATE users SET name=? WHERE id=?", (name, uid))
        if move:
            c.execute("UPDATE tasks SET assignee=? WHERE assignee=?", (name, old))
            c.execute("UPDATE contents SET assignee=? WHERE assignee=?", (name, old))
            c.execute("UPDATE requests SET requested_by=? WHERE requested_by=?", (name, old))


def create_user(email, name, password_hash, verified=False):
    """Tạo tài khoản + workspace riêng. Người đầu tiên: quản trị hệ thống, nhận luôn workspace chính."""
    ensure_schema()
    email = norm_email(email)
    given = (name or "").strip()[:60]
    name = given or email.split("@")[0]
    if user_by_email(email):
        raise ValueError("Email này đã có tài khoản")
    if given and name_taken(given):
        raise ValueError(f"Đã có người tên “{given}”. Thêm họ hoặc biệt danh để không lẫn việc của nhau.")
    base, i = name, 2
    while name_taken(name):             # không nhập tên: tự thêm số cho khỏi trùng
        name, i = f"{base} {i}", i + 1
    first = user_count() == 0
    uid = execute("INSERT INTO users(email, name, password_hash, email_verified, is_admin, created_at) VALUES (?,?,?,?,?,?)",
                  (email, name, password_hash, 1 if verified else 0, 1 if first else 0, now_iso()))
    if first:
        wid = legacy_workspace()
        execute("UPDATE workspaces SET owner_id=? WHERE id=?", (uid, wid))
        add_member(wid, uid, "owner")
    else:
        wid = create_workspace(uid, f"Workspace của {name}")
        from . import billing
        billing.give_trial(wid)          # credit dùng thử: chỉ workspace đầu tiên của tài khoản mới
    return uid


def create_workspace(uid, name):
    name = (name or "").strip()[:80] or "Workspace mới"
    wid = execute("INSERT INTO workspaces(name, owner_id, created_at) VALUES (?,?,?)", (name, uid, now_iso()))
    add_member(wid, uid, "owner")
    return wid


def add_member(wid, uid, role):
    if role not in ROLES:
        raise ValueError("Vai trò không hợp lệ")
    execute("INSERT INTO workspace_members(workspace_id, user_id, role, created_at) VALUES (?,?,?,?) "
            "ON CONFLICT(workspace_id, user_id) DO UPDATE SET role=excluded.role", (wid, uid, role, now_iso()))


def user_workspaces(uid):
    return query("SELECT w.id, w.name, w.plan, m.role, (SELECT COUNT(*) FROM projects p WHERE p.workspace_id=w.id) projects, "
                 "(SELECT COUNT(*) FROM workspace_members x WHERE x.workspace_id=w.id) members "
                 "FROM workspace_members m JOIN workspaces w ON w.id=m.workspace_id WHERE m.user_id=? ORDER BY w.id", (uid,))


def member_role(wid, uid):
    r = one("SELECT role FROM workspace_members WHERE workspace_id=? AND user_id=?", (wid, uid))
    return r and r["role"]


def workspace_members(wid):
    return query("SELECT u.id, u.email, u.name, u.status, m.role, m.created_at FROM workspace_members m "
                 "JOIN users u ON u.id=m.user_id WHERE m.workspace_id=? ORDER BY m.role='owner' DESC, u.name", (wid,))


def owners(wid):
    return [m for m in workspace_members(wid) if m["role"] == "owner"]


# ---------- phiên ----------

def create_session(uid, wid=None):
    t = secrets.token_urlsafe(32)
    if wid is None or not member_role(wid, uid):
        ws = user_workspaces(uid)
        wid = ws[0]["id"] if ws else None
    execute("INSERT INTO user_sessions(token, user_id, workspace_id, created_at, expires_at) VALUES (?,?,?,?,?)",
            (t, uid, wid, now_iso(), _utc(days=SESSION_DAYS)))
    execute("DELETE FROM user_sessions WHERE expires_at < ?", (_utc(),))
    execute("UPDATE users SET last_login=? WHERE id=?", (now_iso(), uid))
    return t


def drop_session(t):
    if t:
        execute("DELETE FROM user_sessions WHERE token=?", (t,))


def drop_user_sessions(uid, keep=None):
    execute("DELETE FROM user_sessions WHERE user_id=? AND token!=?", (uid, keep or ""))


def session(t):
    """-> {user..., workspace_id, ws_role} hoặc None."""
    if not t:
        return None
    ensure_schema()
    s = one("SELECT s.token, s.workspace_id, u.id, u.email, u.name, u.is_admin, u.email_verified, u.status "
            "FROM user_sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires_at > ?", (t, _utc()))
    if not s or s["status"] != "active":
        return None
    role = member_role(s["workspace_id"], s["id"]) if s["workspace_id"] else None
    if not role:                                    # bị gỡ khỏi workspace đang mở -> chuyển sang workspace khác
        ws = user_workspaces(s["id"])
        s["workspace_id"] = ws[0]["id"] if ws else None
        role = ws[0]["role"] if ws else None
        execute("UPDATE user_sessions SET workspace_id=? WHERE token=?", (s["workspace_id"], t))
    s["ws_role"] = role
    return s


def switch_workspace(t, uid, wid):
    if not member_role(wid, uid):
        raise PermissionError("Bạn không ở workspace này")
    execute("UPDATE user_sessions SET workspace_id=? WHERE token=?", (wid, t))


# ---------- mã email (xác minh, quên mật khẩu) ----------

def new_email_token(uid, kind, hours):
    t = secrets.token_urlsafe(32)
    execute("INSERT INTO email_tokens(token, user_id, kind, expires_at) VALUES (?,?,?,?)", (t, uid, kind, _utc(hours=hours)))
    return t


def drop_email_tokens(uid, kind):
    """Đổi mật khẩu rồi thì mọi link đặt lại mật khẩu cũ hết tác dụng."""
    execute("DELETE FROM email_tokens WHERE user_id=? AND kind=? AND used_at IS NULL", (uid, kind))


def use_email_token(t, kind):
    r = one("SELECT * FROM email_tokens WHERE token=? AND kind=? AND used_at IS NULL AND expires_at > ?",
            (t or "", kind, _utc()))
    if not r:
        return None
    execute("UPDATE email_tokens SET used_at=? WHERE token=?", (now_iso(), t))
    return r["user_id"]


# ---------- lời mời ----------

def create_invite(wid, email, role, by_uid):
    email = norm_email(email)
    if role not in ("member", "viewer", "owner"):
        raise ValueError("Vai trò không hợp lệ")
    u = user_by_email(email)
    if u and member_role(wid, u["id"]):
        raise ValueError("Người này đã ở trong workspace")
    execute("DELETE FROM invites WHERE workspace_id=? AND email=? AND accepted_at IS NULL", (wid, email))
    t = secrets.token_urlsafe(24)
    execute("INSERT INTO invites(token, workspace_id, email, role, invited_by, created_at, expires_at) VALUES (?,?,?,?,?,?,?)",
            (t, wid, email, role, by_uid, now_iso(), _utc(days=7)))
    return t


def invite_info(t):
    r = one("SELECT i.*, w.name workspace_name, u.name inviter FROM invites i JOIN workspaces w ON w.id=i.workspace_id "
            "LEFT JOIN users u ON u.id=i.invited_by WHERE i.token=?", (t or "",))
    if not r or r["accepted_at"] or r["expires_at"] < _utc():
        return None
    return r


def accept_invite(t, uid, email):
    r = invite_info(t)
    if not r:
        raise ValueError("Lời mời không còn hiệu lực")
    if r["email"] != email:
        raise PermissionError(f"Lời mời này gửi cho {r['email']}. Đăng nhập đúng email đó để nhận.")
    add_member(r["workspace_id"], uid, r["role"])
    execute("UPDATE invites SET accepted_at=? WHERE token=?", (now_iso(), t))
    return r["workspace_id"]


def pending_invites(wid):
    return query("SELECT token, email, role, created_at, expires_at FROM invites WHERE workspace_id=? AND accepted_at IS NULL "
                 "AND expires_at > ? ORDER BY created_at DESC", (wid, _utc()))


def invites_for_email(email):
    return query("SELECT i.token, i.role, w.name workspace_name FROM invites i JOIN workspaces w ON w.id=i.workspace_id "
                 "WHERE i.email=? AND i.accepted_at IS NULL AND i.expires_at > ?", (email, _utc()))
