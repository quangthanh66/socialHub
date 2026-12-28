"""Cấu hình chung: đọc .env; danh sách dự án nằm trong database (bảng projects)."""
import os
import re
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

# Chế độ nội bộ (1 = mặc định để team công ty dùng chung toàn bộ dự án, ẩn thanh toán/credit/workspace;
# đặt INTERNAL_MODE=0 trong .env khi mở bán SaaS cho khách ngoài)
INTERNAL_MODE = os.getenv("INTERNAL_MODE", "1").strip().lower() not in ("0", "false", "no", "off")

HOST = os.getenv("HOST", "0.0.0.0" if INTERNAL_MODE else "127.0.0.1")
PORT = int(os.getenv("PORT", "8800"))
# Mật khẩu chung để vào tool (bỏ trống = không hỏi). Ai biết mật khẩu là vào được, rồi chọn "Tôi là..."
SITE_PASSWORD = os.getenv("SITE_PASSWORD", "").strip()

META_GRAPH_VERSION = os.getenv("META_GRAPH_VERSION", "v23.0")
STATS_INTERVAL_MINUTES = int(os.getenv("STATS_INTERVAL_MINUTES", "60"))
# Tài khoản nhập số liệu tay/qua Claude: quá số ngày này chưa cập nhật thì dashboard nhắc
STALE_STATS_DAYS = int(os.getenv("STALE_STATS_DAYS", "2"))

PLATFORMS = ["facebook", "instagram", "youtube", "tiktok", "demo"]


def _yaml_brands():
    """Dự án trong config/accounts.yaml (bản cũ). Chỉ dùng để chuyển 1 lần vào database."""
    if not ACCOUNTS_FILE.exists():
        return []
    with open(ACCOUNTS_FILE, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return data.get("brands", []) or []


def load_brands():
    """Danh sách dự án (từ database, bảng projects). Mỗi dự án có workspace_id."""
    from .accounts import read_projects
    brands = []
    for b in read_projects():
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

def slug(name):
    s = name.replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-zA-Z0-9]+", "_", s).strip("_").lower()[:40] or "du_an"
    # con, nul, com1... là tên thiết bị của Windows: mở file con.md sẽ treo cả server
    return f"du_an_{s}" if re.fullmatch(r"con|prn|aux|nul|com\d|lpt\d|conin|conout|clock", s) else s


def write_text_safe(path, text):
    """Ghi file chữ an toàn: lỗi giữa chừng không làm trắng file cũ; ký tự hỏng thay bằng '?'."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes((text or "").encode("utf-8", "replace"))
    os.replace(tmp, path)


def read_accounts_raw():
    """Mọi dự án (mọi workspace), dạng {"brands": [...]} như accounts.yaml cũ. Lọc theo workspace ở nơi gọi."""
    from .accounts import read_projects
    return {"brands": read_projects()}


def write_accounts_raw(data):
    """Ghi lại danh sách dự án vào database (dự án không còn trong danh sách = ẩn)."""
    from .accounts import write_projects
    write_projects(data.get("brands") or [])


def get_brand(brand_id):
    for b in load_brands():
        if b["id"] == brand_id:
            return b
    return None
