"""SQLite: lưu bài đăng, hộp thư, số liệu, nhật ký."""
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import DB_PATH

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    caption TEXT NOT NULL,
    title TEXT,
    media_url TEXT,
    media_path TEXT,
    scheduled_at TEXT,            -- ISO UTC
    status TEXT NOT NULL DEFAULT 'scheduled',  -- draft|scheduled|published|partial|failed|cancelled
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS post_targets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    account_key TEXT NOT NULL,     -- brand_id:platform
    status TEXT NOT NULL DEFAULT 'scheduled',  -- draft|scheduled|publishing|published|failed|cancelled
    external_id TEXT,
    error TEXT,
    published_at TEXT
);
CREATE TABLE IF NOT EXISTS interactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_key TEXT NOT NULL,
    kind TEXT NOT NULL,            -- comment|message
    external_id TEXT NOT NULL,
    thread_id TEXT,                -- id bài viết / hội thoại / comment cha
    author TEXT,
    author_id TEXT,
    text TEXT,
    created_at TEXT,
    status TEXT NOT NULL DEFAULT 'new', -- new|auto_replied|escalated|ignored|replied|seen_initial|error
    ai_reply TEXT,
    ai_reason TEXT,
    final_reply TEXT,
    replied_at TEXT,
    fetched_at TEXT NOT NULL,
    UNIQUE(account_key, external_id)
);
CREATE TABLE IF NOT EXISTS stats (
    account_key TEXT NOT NULL,
    day TEXT NOT NULL,
    metric TEXT NOT NULL,
    value REAL,
    PRIMARY KEY (account_key, day, metric)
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
CREATE INDEX IF NOT EXISTS idx_targets_status ON post_targets(status);
CREATE INDEX IF NOT EXISTS idx_inter_status ON interactions(status);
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


def conn():
    global _conn
    if _conn is None:
        _conn = _connect()
        _conn.executescript(SCHEMA)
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


def log(level, message):
    print(f"[{level}] {message}", flush=True)
    try:
        execute("INSERT INTO logs(ts, level, message) VALUES (?,?,?)", (now_iso(), level, str(message)[:2000]))
        # giữ tối đa 5000 dòng log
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
