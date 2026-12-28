"""SQLite: chiến dịch, công việc, lịch nội dung, số liệu, yêu cầu Claude, thành viên, lịch sử, nhật ký."""
import json
import math
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import DB_PATH

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS campaigns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    brand_id TEXT,
    goal TEXT,
    start_date TEXT,               -- YYYY-MM-DD
    end_date TEXT,
    status TEXT NOT NULL DEFAULT 'active',   -- active|paused|done
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT,
    campaign_id INTEGER REFERENCES campaigns(id) ON DELETE SET NULL,
    brand_id TEXT,
    account_key TEXT,              -- brand:platform, không bắt buộc
    assignee TEXT,
    due_date TEXT,                 -- YYYY-MM-DD
    priority TEXT NOT NULL DEFAULT 'normal', -- low|normal|high
    status TEXT NOT NULL DEFAULT 'todo',     -- todo|doing|review|done
    created_by TEXT,               -- tên người hoặc 'claude'
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    brief TEXT,                    -- ý tưởng / yêu cầu
    caption TEXT,                  -- nội dung dự kiến
    brand_id TEXT,                 -- dự án
    account_key TEXT,              -- kênh sẽ đăng
    campaign_id INTEGER REFERENCES campaigns(id) ON DELETE SET NULL,
    assignee TEXT,
    planned_at TEXT,               -- giờ Việt Nam, dạng YYYY-MM-DDTHH:MM
    status TEXT NOT NULL DEFAULT 'idea',     -- idea|drafting|ready|posted|cancelled
    post_url TEXT,                 -- link bài sau khi người đăng tay
    posted_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS stats (
    account_key TEXT NOT NULL,
    day TEXT NOT NULL,
    metric TEXT NOT NULL,
    value REAL,
    source TEXT,                   -- api|manual|browser|csv|demo
    PRIMARY KEY (account_key, day, metric)
);
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    brand_id TEXT,
    text TEXT NOT NULL,            -- yêu cầu người dùng gõ
    status TEXT NOT NULL DEFAULT 'pending',  -- pending|processing|done|error
    result TEXT,                   -- tóm tắt Claude trả về / lỗi
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    skills TEXT,                   -- vd "thiết kế, quay dựng"
    brands TEXT NOT NULL DEFAULT '*',        -- '*' = mọi dự án, hoặc "a,b"
    role TEXT NOT NULL DEFAULT 'staff',      -- manager|staff
    password_hash TEXT,            -- có mật khẩu ở bất kỳ ai => bật đăng nhập
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    member_id INTEGER NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_type TEXT NOT NULL,       -- task|content|campaign|request
    item_id INTEGER NOT NULL,
    brand_id TEXT,
    actor TEXT,
    kind TEXT NOT NULL,            -- comment|change|create|delete|restore
    text TEXT,
    link TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_activity_item ON activity(item_type, item_id);
CREATE TABLE IF NOT EXISTS templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    brand_id TEXT,                 -- NULL = dùng chung
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'plan',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    brand_id TEXT NOT NULL,
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'plan',
    freq TEXT NOT NULL DEFAULT 'weekly',     -- daily|weekly|monthly
    weekday INTEGER,               -- 0=Thứ Hai
    monthday INTEGER,
    time TEXT NOT NULL DEFAULT '08:00',      -- giờ VN
    enabled INTEGER NOT NULL DEFAULT 1,
    last_run TEXT,                 -- YYYY-MM-DD (giờ VN)
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    brand_id TEXT NOT NULL,
    label TEXT NOT NULL,           -- vd "Ưu đãi Noel"
    value TEXT NOT NULL,           -- vd "Mua 2 tặng 1 latte, cả 2 chi nhánh"
    valid_from TEXT,
    valid_to TEXT,
    confirmed_by TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS knowledge_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    brand_id TEXT NOT NULL,
    content TEXT NOT NULL,
    saved_by TEXT,
    saved_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS credentials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    brand_id TEXT NOT NULL,
    account_key TEXT NOT NULL UNIQUE,
    username TEXT,
    password_enc TEXT,
    note TEXT,
    updated_by TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    level TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_key TEXT NOT NULL,     -- brand:platform
    brand_id TEXT NOT NULL,
    platform TEXT,
    ext_id TEXT NOT NULL,          -- mã bài trên nền tảng (hoặc link) để cập nhật lại không bị trùng
    url TEXT,
    published_at TEXT,             -- giờ Việt Nam, dạng YYYY-MM-DDTHH:MM
    title TEXT,
    format TEXT,                   -- video_ngan|video|carousel|anh|chu|link|live|story|khac
    format_manual INTEGER NOT NULL DEFAULT 0,   -- 1 = người sửa tay, tool không tự đổi nữa
    views REAL, reach REAL, likes REAL, comments REAL, shares REAL, saves REAL,
    content_id INTEGER,            -- bài trong lịch của hub (nếu khớp link)
    source TEXT,                   -- api|csv|demo
    fetched_at TEXT,
    UNIQUE(account_key, ext_id)
);
CREATE INDEX IF NOT EXISTS idx_posts_pub ON posts(brand_id, published_at);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_contents_planned ON contents(planned_at);
CREATE TABLE IF NOT EXISTS claude_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER,
    started_at TEXT NOT NULL
);
"""


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _connect():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


_conn = None


NEW_COLUMNS = {
    "contents": ["brand_id TEXT", "request_id INTEGER", "link TEXT", "approved_by TEXT", "approved_at TEXT",
                 "checklist TEXT", "deleted_at TEXT", "deleted_by TEXT",
                 "views REAL", "reach REAL", "likes REAL", "comments REAL", "shares REAL", "saves REAL",
                 "stats_at TEXT", "stats_source TEXT", "format TEXT"],
    "tasks": ["request_id INTEGER", "content_id INTEGER", "result TEXT", "link TEXT",
              "deleted_at TEXT", "deleted_by TEXT", "executor TEXT DEFAULT 'human'"],
    "campaigns": ["request_id INTEGER", "kpis TEXT", "deleted_at TEXT", "deleted_by TEXT"],
    "requests": ["qa TEXT DEFAULT '[]'", "kind TEXT DEFAULT 'plan'", "target_type TEXT", "target_id INTEGER", "parent_id INTEGER",
                 "requested_by TEXT", "preview INTEGER DEFAULT 0", "schedule_id INTEGER",
                 "cost_usd REAL", "duration_ms INTEGER"],
    "schedules": ["armed_at TEXT"],
}


def _migrate(c):
    """Thêm cột mới cho DB tạo từ bản cũ."""
    for t, defs in NEW_COLUMNS.items():
        have = [r[1] for r in c.execute(f"PRAGMA table_info({t})")]
        for d in defs:
            if d.split()[0] not in have:
                c.execute(f"ALTER TABLE {t} ADD COLUMN {d}")
                if t == "contents" and d.startswith("brand_id"):
                    c.execute("UPDATE contents SET brand_id = substr(account_key, 1, instr(account_key, ':') - 1) "
                              "WHERE account_key LIKE '%:%'")
    c.commit()


def conn():
    global _conn
    if _conn is None:
        _conn = _connect()
        _conn.executescript(SCHEMA)
        _migrate(_conn)
    return _conn


@contextmanager
def tx():
    with _lock:
        c = conn()
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise


def query(sql, params=()):
    with _lock:
        return [dict(r) for r in conn().execute(sql, params).fetchall()]


def one(sql, params=()):
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(sql, params=()):
    with tx() as c:
        cur = c.execute(sql, params)
        return cur.lastrowid


def execute_count(sql, params=()):
    """Như execute nhưng trả số dòng bị đổi (dùng để giành quyền xử lý, tránh bấm 2 lần chạy 2 lượt)."""
    with tx() as c:
        return c.execute(sql, params).rowcount


def remigrate():
    """Sau khi khôi phục bản sao lưu cũ: bổ sung bảng/cột mới cho khớp phiên bản đang chạy."""
    with _lock:
        c = conn()
        c.executescript(SCHEMA)
        _migrate(c)


def log(level, message):
    print(f"[{level}] {message}", flush=True)
    try:
        execute("INSERT INTO logs(ts, level, message) VALUES (?,?,?)", (now_iso(), level, str(message)[:2000]))
        execute("DELETE FROM logs WHERE id < (SELECT MAX(id) - 5000 FROM logs)")
    except Exception:
        pass


def kv_get(key, default=None):
    r = one("SELECT value FROM kv WHERE key=?", (key,))
    if not r:
        return default
    try:
        return json.loads(r["value"])
    except Exception:
        return r["value"]


def kv_set(key, value):
    execute("INSERT INTO kv(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)))


def save_stat(account_key, day, metric, value, source):
    value = float(value)
    if not math.isfinite(value):          # inf/nan làm hỏng JSON của cả trang số liệu
        raise ValueError(f"Số liệu {metric} không hợp lệ")
    execute("INSERT INTO stats(account_key, day, metric, value, source) VALUES(?,?,?,?,?) "
            "ON CONFLICT(account_key, day, metric) DO UPDATE SET value=excluded.value, source=excluded.source",
            (account_key, day, metric, float(value), source))
