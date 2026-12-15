"""Cập nhật SocialHub từ GitHub bằng 1 nút (Cài đặt → Cập nhật).

Luồng: hỏi GitHub bản mới nhất của nhánh -> tải file zip -> thử import trên bản tải về (lỗi thì dừng, không đụng gì)
-> sao lưu dữ liệu -> chép đè mã nguồn (GIỮ NGUYÊN data/, .env, config/accounts.yaml, file thông tin dự án đã có)
-> cài thêm thư viện nếu requirements.txt đổi -> tự thoát để start.bat khởi động lại bản mới.

Cấu hình trong .env:
  UPDATE_REPO=chu-repo/ten-repo   (mặc định quangthanh66/socialHub)
  UPDATE_BRANCH=main
  GITHUB_TOKEN=...                 (bắt buộc nếu repo riêng tư; chỉ cần quyền ĐỌC "Contents")
"""
import hashlib
import io
import os
import shutil
import subprocess
import sys
import threading
import time
import zipfile

import httpx

from .config import BASE_DIR, DATA_DIR
from .db import log

REPO = os.getenv("UPDATE_REPO", "quangthanh66/socialHub").strip()
BRANCH = os.getenv("UPDATE_BRANCH", "main").strip()
TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
SHA_FILE = BASE_DIR / "BUILD_SHA"
# start.bat đặt biến này: tool thoát thì được tự chạy lại
SUPERVISED = os.getenv("SOCIALHUB_SUPERVISED") == "1"

KEEP_FILES = {".env", "config/accounts.yaml", "BUILD_SHA"}
SKIP_DIRS = ("data/", ".venv/", ".git/", "dist/", ".claude/")

_state = {"running": False, "step": "", "error": "", "done_sha": ""}
_lock = threading.Lock()


def _headers():
    h = {"Accept": "application/vnd.github+json", "User-Agent": "SocialHub-updater"}
    if TOKEN:
        h["Authorization"] = f"Bearer {TOKEN}"
    return h


def is_dev_checkout():
    """Máy có thư mục .git = máy dev: không cho bấm cập nhật (sẽ ghi đè code đang sửa)."""
    return (BASE_DIR / ".git").exists()


def current_sha():
    if SHA_FILE.exists():
        return SHA_FILE.read_text(encoding="utf-8").strip()
    if is_dev_checkout():
        try:
            return subprocess.run(["git", "rev-parse", "HEAD"], cwd=BASE_DIR, capture_output=True, text=True,
                                  timeout=10).stdout.strip()
        except Exception:
            return ""
    return ""


def _gh_error(r):
    if r.status_code in (401, 403, 404):
        return ("Không đọc được repo trên GitHub. Repo riêng tư thì cần GITHUB_TOKEN (quyền đọc Contents) trong .env "
                f"trên máy chủ; kiểm tra cả UPDATE_REPO={REPO}.")
    return f"GitHub trả lỗi {r.status_code}"


def latest():
    """Thông tin commit mới nhất trên GitHub."""
    with httpx.Client(timeout=20, headers=_headers()) as c:
        r = c.get(f"https://api.github.com/repos/{REPO}/commits/{BRANCH}")
    if r.status_code != 200:
        raise RuntimeError(_gh_error(r))
    d = r.json()
    return {"sha": d["sha"], "message": (d["commit"]["message"] or "").split("\n")[0][:200],
            "date": d["commit"]["committer"]["date"], "author": d["commit"]["author"]["name"]}


def status():
    out = {"repo": REPO, "branch": BRANCH, "has_token": bool(TOKEN), "current": current_sha(),
           "dev": is_dev_checkout(), "supervised": SUPERVISED, **{k: v for k, v in _state.items()}}
    return out


def _set(**kw):
    with _lock:
        _state.update(kw)


def _req_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else ""


def _run(sha):
    work = DATA_DIR / "update"
    try:
        _set(step="Đang tải bản mới từ GitHub…", error="")
        with httpx.Client(timeout=120, headers=_headers(), follow_redirects=True) as c:
            r = c.get(f"https://api.github.com/repos/{REPO}/zipball/{sha}")
        if r.status_code != 200:
            raise RuntimeError(_gh_error(r))
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            z.extractall(work)
        src = next(p for p in work.iterdir() if p.is_dir())

        _set(step="Đang kiểm tra bản mới…")
        chk = subprocess.run([sys.executable, "-c", "import app.main"], cwd=src, capture_output=True, text=True,
                             timeout=180, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        if chk.returncode != 0:
            tail = (chk.stderr or chk.stdout).strip().splitlines()[-3:]
            raise RuntimeError("Bản mới bị lỗi khi chạy thử, đã dừng (chưa thay đổi gì): " + " | ".join(tail))

        _set(step="Đang sao lưu dữ liệu…")
        from . import backup
        backup.run_backup("truoc-cap-nhat")

        _set(step="Đang chép bản mới…")
        old_req = _req_hash(BASE_DIR / "requirements.txt")
        n = 0
        for f in src.rglob("*"):
            if not f.is_file():
                continue
            rel = f.relative_to(src).as_posix()
            if rel in KEEP_FILES or rel.startswith(SKIP_DIRS) or "__pycache__" in rel:
                continue
            dst = BASE_DIR / rel
            if rel.startswith("knowledge/") and dst.exists():
                continue          # thông tin dự án đã sửa trên máy chủ: giữ nguyên
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst)
            n += 1
        if _req_hash(BASE_DIR / "requirements.txt") != old_req:
            _set(step="Đang cài thêm thư viện…")
            p = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", str(BASE_DIR / "requirements.txt")],
                               capture_output=True, text=True, timeout=900)
            if p.returncode != 0:
                log("ERROR", "Cập nhật: cài thư viện lỗi: " + (p.stderr or "")[-500:])
        SHA_FILE.write_text(sha, encoding="utf-8")
        shutil.rmtree(work, ignore_errors=True)
        log("INFO", f"Đã cập nhật SocialHub lên bản {sha[:7]} ({n} file)")
        if SUPERVISED:
            _set(step="Xong. Đang khởi động lại…", done_sha=sha)
            time.sleep(1.5)
            os._exit(0)        # start.bat sẽ chạy lại bản mới sau vài giây
        _set(running=False, step="Xong. Hãy tắt và mở lại SocialHub để dùng bản mới.", done_sha=sha)
    except Exception as e:
        shutil.rmtree(work, ignore_errors=True)
        log("ERROR", f"Cập nhật lỗi: {e}")
        _set(running=False, step="", error=str(e))


def start(sha):
    with _lock:
        if _state["running"]:
            return False
        _state.update(running=True, step="Bắt đầu…", error="", done_sha="")
    threading.Thread(target=_run, args=(sha,), daemon=True, name="updater").start()
    return True
