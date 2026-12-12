"""Cấu hình chung: đọc .env và config/accounts.yaml."""
import os
from pathlib import Path

import yaml
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = BASE_DIR / "data"
MEDIA_DIR = DATA_DIR / "media"
DATA_DIR.mkdir(exist_ok=True)
MEDIA_DIR.mkdir(exist_ok=True)
DB_PATH = DATA_DIR / "socialhub.db"
ACCOUNTS_FILE = BASE_DIR / "config" / "accounts.yaml"


def _bool(name, default):
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8800"))
DASHBOARD_USER = os.getenv("DASHBOARD_USER", "")
DASHBOARD_PASSWORD = os.getenv("DASHBOARD_PASSWORD", "")

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-haiku-5-5")

META_GRAPH_VERSION = os.getenv("META_GRAPH_VERSION", "v23.0")
POLL_INTERVAL_MINUTES = int(os.getenv("POLL_INTERVAL_MINUTES", "5"))
STATS_INTERVAL_MINUTES = int(os.getenv("STATS_INTERVAL_MINUTES", "60"))
AUTO_REPLY_ENABLED = _bool("AUTO_REPLY_ENABLED", True)
# Lần quét đầu tiên của mỗi tài khoản: chỉ ghi nhận comment/tin nhắn cũ, KHÔNG trả lời
SKIP_EXISTING_ON_FIRST_POLL = _bool("SKIP_EXISTING_ON_FIRST_POLL", True)

PLATFORMS = ["facebook", "instagram", "youtube", "tiktok", "demo"]


def load_brands():
    """Trả về danh sách brand từ accounts.yaml."""
    if not ACCOUNTS_FILE.exists():
        return []
    with open(ACCOUNTS_FILE, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    brands = []
    for b in data.get("brands", []) or []:
        b.setdefault("name", b["id"])
        b.setdefault("language", "vi")
        b["accounts"] = {k: (v or {}) for k, v in (b.get("accounts") or {}).items() if k in PLATFORMS}
        kf = b.get("knowledge_file")
        b["knowledge"] = ""
        if kf and (BASE_DIR / kf).exists():
            b["knowledge"] = (BASE_DIR / kf).read_text(encoding="utf-8")
        brands.append(b)
    return brands


def get_brand(brand_id):
    for b in load_brands():
        if b["id"] == brand_id:
            return b
    return None
