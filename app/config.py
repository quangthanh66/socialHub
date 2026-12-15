"""Cấu hình chung: đọc .env và config/accounts.yaml."""
import os
import re
import shutil
import unicodedata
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
# Mật khẩu chung để vào tool (bỏ trống = không hỏi). Ai biết mật khẩu là vào được, rồi chọn "Tôi là..."
SITE_PASSWORD = os.getenv("SITE_PASSWORD", "").strip()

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


# ---------- sửa danh sách dự án từ web ----------
EDITABLE_PLATFORMS = ["facebook", "instagram", "tiktok", "youtube"]
ACCOUNTS_HEADER = ("# Danh sách dự án & kênh. Sửa được trên web: Cài đặt → Dự án & kênh.\n"
                   "# File này có thể chứa token API, KHÔNG gửi cho ai. Mẫu API: config/accounts.example.yaml\n\n")


def slug(name):
    s = name.replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-zA-Z0-9]+", "_", s).strip("_").lower()[:40] or "du_an"


def read_accounts_raw():
    data = {}
    if ACCOUNTS_FILE.exists():
        with open(ACCOUNTS_FILE, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    data["brands"] = data.get("brands") or []
    return data


def write_accounts_raw(data):
    """Ghi an toàn: lưu bản cũ vào data/accounts.yaml.bak rồi thay file một lần."""
    ACCOUNTS_FILE.parent.mkdir(exist_ok=True)
    if ACCOUNTS_FILE.exists():
        shutil.copy(ACCOUNTS_FILE, DATA_DIR / "accounts.yaml.bak")
    tmp = ACCOUNTS_FILE.with_suffix(".tmp")
    tmp.write_text(ACCOUNTS_HEADER + yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    os.replace(tmp, ACCOUNTS_FILE)


def get_brand(brand_id):
    for b in load_brands():
        if b["id"] == brand_id:
            return b
    return None
