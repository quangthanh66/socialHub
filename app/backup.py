"""Sao lưu tự động: DB (sqlite backup API, an toàn khi đang chạy) + thư mục knowledge/. Giữ BACKUP_KEEP bản.
BACKUP_EXTRA_DIR (tùy chọn): chép thêm một bản sang thư mục khác, vd thư mục Google Drive trên máy.
Không chép config/accounts.yaml vì có thể chứa token."""
import os
import re
import shutil
import sqlite3
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

from .config import BASE_DIR, DATA_DIR
from .db import _lock, conn, kv_get, kv_set, log, remigrate

BACKUP_DIR = DATA_DIR / "backups"
KEEP = int(os.getenv("BACKUP_KEEP", "14"))
EXTRA = os.getenv("BACKUP_EXTRA_DIR", "").strip()


def _now_vn():
    return datetime.now(timezone(timedelta(hours=7)))


def run_backup(label="auto", protect=None):
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    name = f"socialhub-{_now_vn():%Y%m%d-%H%M%S}-{label}.zip"
    tmp_db = BACKUP_DIR / "_tmp.db"
    with _lock:
        dst = sqlite3.connect(tmp_db)
        conn().backup(dst)
        dst.close()
    path = BACKUP_DIR / name
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(tmp_db, "socialhub.db")
        for f in (BASE_DIR / "knowledge").glob("*.md"):
            z.write(f, f"knowledge/{f.name}")
    tmp_db.unlink(missing_ok=True)
    if EXTRA:
        try:
            os.makedirs(EXTRA, exist_ok=True)
            shutil.copy2(path, os.path.join(EXTRA, name))
        except Exception as e:
            log("ERROR", f"Không chép được bản sao lưu sang {EXTRA}: {e}")
    for old in list_backups()[KEEP:]:
        if old["name"] == protect:
            continue
        (BACKUP_DIR / old["name"]).unlink(missing_ok=True)
    log("INFO", f"Đã sao lưu: {name}")
    return {"name": name, "size": path.stat().st_size}


def list_backups():
    if not BACKUP_DIR.exists():
        return []
    files = sorted(BACKUP_DIR.glob("socialhub-*.zip"), key=lambda p: p.name, reverse=True)
    return [{"name": p.name, "size": p.stat().st_size,
             "time": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat()} for p in files]


def restore(name):
    """Khôi phục DB từ một bản sao lưu (tự sao lưu bản hiện tại trước). Không ghi đè file knowledge."""
    if not re.fullmatch(r"socialhub-[\w.\-]+\.zip", name or ""):
        raise FileNotFoundError(name)
    path = (BACKUP_DIR / name).resolve()
    if path.parent != BACKUP_DIR.resolve() or not path.is_file():
        raise FileNotFoundError(name)
    tmp_db = BACKUP_DIR / f"_restore_{uuid.uuid4().hex[:8]}.db"
    src = None
    try:
        # kiểm tra bản sao lưu đọc được TRƯỚC khi đụng vào dữ liệu đang dùng
        try:
            with zipfile.ZipFile(path) as z, z.open("socialhub.db") as f, open(tmp_db, "wb") as out:
                shutil.copyfileobj(f, out)
            src = sqlite3.connect(tmp_db)
            if src.execute("PRAGMA quick_check").fetchone()[0] != "ok" or \
                    not src.execute("SELECT 1 FROM sqlite_master WHERE name='kv'").fetchone():
                raise ValueError("Bản sao lưu bị hỏng, dữ liệu hiện tại giữ nguyên")
        except (zipfile.BadZipFile, KeyError, sqlite3.DatabaseError):
            raise ValueError("Bản sao lưu bị hỏng, dữ liệu hiện tại giữ nguyên")
        run_backup("truoc-khoi-phuc", protect=name)
        token = kv_get("api_token")
        with _lock:
            src.backup(conn())
        remigrate()
        if token:                         # mã kết nối Claude đã đổi thì mã cũ không sống lại theo bản sao lưu
            kv_set("api_token", token)
    finally:
        if src:
            src.close()
        tmp_db.unlink(missing_ok=True)
    log("INFO", f"Đã khôi phục dữ liệu từ {name}")
