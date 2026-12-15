"""Cấu hình chung: đọc .env và config/accounts.yaml."""
import os
from pathlib import Path

import yaml
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = DATA_DIR / "socialhub.db"
ACCOUNTS_FILE = BASE_DIR / "config" / "accounts.yaml"

HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8800"))

META_GRAPH_VERSION = os.getenv("META_GRAPH_VERSION", "v23.0")
STATS_INTERVAL_MINUTES = int(os.getenv("STATS_INTERVAL_MINUTES", "60"))
# Tài khoản nhập số liệu tay/qua Claude: quá số ngày này chưa cập nhật thì dashboard nhắc
STALE_STATS_DAYS = int(os.getenv("STALE_STATS_DAYS", "2"))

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
        # Thông tin & quy tắc dự án: mặc định knowledge/<id>.md
        kf = b.get("knowledge_file") or f"knowledge/{b['id']}.md"
        b["knowledge_path"] = BASE_DIR / kf
        b["knowledge"] = ""
        if b["knowledge_path"].exists():
            b["knowledge"] = b["knowledge_path"].read_text(encoding="utf-8")
        brands.append(b)
    return brands


def get_brand(brand_id):
    for b in load_brands():
        if b["id"] == brand_id:
            return b
    return None
