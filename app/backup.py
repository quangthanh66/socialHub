"""Sao lưu tự động: DB (sqlite backup API, an toàn khi đang chạy) + thư mục knowledge/. Giữ BACKUP_KEEP bản.
BACKUP_EXTRA_DIR (tùy chọn): chép thêm một bản sang thư mục khác, vd thư mục Google Drive trên máy.
Không chép config/accounts.yaml vì có thể chứa token."""
import os
import shutil
import sqlite3
import zipfile
from datetime import datetime, timedelta, timezone

from .config import BASE_DIR, DATA_DIR
from .db import _lock, conn, log

BACKUP_DIR = DATA_DIR / "backups"
KEEP = int(os.getenv("BACKUP_KEEP", "14"))
EXTRA = os.getenv("BACKUP_EXTRA_DIR", "").strip()


def _now_vn():
    return datetime.now(timezone(timedelta(hours=7)))


def run_backup(label="auto"):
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
    path = (BACKUP_DIR / name).resolve()
    if path.parent != BACKUP_DIR.resolve() or not path.exists():
        raise FileNotFoundError(name)
    run_backup("truoc-khoi-phuc")
    tmp_db = BACKUP_DIR / "_restore.db"
    with zipfile.ZipFile(path) as z:
        with z.open("socialhub.db") as src, open(tmp_db, "wb") as out:
            shutil.copyfileobj(src, out)
    with _lock:
        src = sqlite3.connect(tmp_db)
        src.backup(conn())
        src.close()
    tmp_db.unlink(missing_ok=True)
    log("INFO", f"Đã khôi phục dữ liệu từ {name}")
