"""Tài nguyên dự án (import bằng file .zip): code tạo video, ảnh, font, template, kịch bản...

Máy chủ CHỈ LƯU để Claude/nhân viên ở các máy khác tải về sản xuất. Hub không bao giờ chạy file nào trong đây.
Lưu ở data/projects/<brand_id>/ (ngoài mã nguồn của hub, không bị nút Cập nhật đụng tới).
Bản gọn để tải về: data/projects/<brand_id>.zip. Bản trước đó: data/projects/_old/.
"""
import json
import os
import re
import secrets
import shutil
import time
import zipfile
from pathlib import Path, PurePosixPath

from .config import DATA_DIR
from .db import kv_get, kv_set, log, now_iso

PROJ_DIR = DATA_DIR / "projects"
UPLOAD_DIR = DATA_DIR / "uploads"
MAX_ZIP_MB = int(os.getenv("PROJECT_ZIP_MAX_MB", "500"))
MAX_TOTAL_MB = int(os.getenv("PROJECT_FILES_MAX_MB", "3000"))      # tổng dung lượng sau giải nén
MAX_FILES = 20000
# thư mục/tệp rác hoặc tự sinh lại được: không lưu
SKIP_PARTS = {"__MACOSX", ".git", "node_modules", ".venv", "venv", "__pycache__", ".next", ".cache", ".idea", ".vscode"}
SKIP_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}
MD_NAMES = ["du_an.md", "socialhub.md", "project.md", "readme.md"]
# file chứa khóa/mật khẩu: KHÔNG lưu lên hub (mỗi máy tự giữ)
SECRET_RE = re.compile(r"(^\.env(\..*)?$|\.pem$|\.key$|\.p12$|\.pfx$|^id_rsa|^credentials.*\.json$|^client_secret.*\.json$"
                       r"|^token.*\.json$|^service[-_]?account.*\.json$|\.keystore$)", re.I)
SECRET_OK = re.compile(r"\.(example|sample|template)$", re.I)


class ZipError(ValueError):
    pass


def _clean_name(n):
    """Đường dẫn trong zip -> đường dẫn an toàn (posix), hoặc None nếu bỏ qua."""
    n = n.replace("\\", "/")
    if n.endswith("/"):
        return None
    p = PurePosixPath(n)
    if p.is_absolute() or ".." in p.parts or re.match(r"^[A-Za-z]:", n):
        raise ZipError(f"File zip có đường dẫn không an toàn: {n}")
    if any(part in SKIP_PARTS for part in p.parts) or p.name in SKIP_NAMES:
        return None
    if SECRET_RE.search(p.name) and not SECRET_OK.search(p.name):
        return "SECRET:" + str(p)
    return str(p)


def _entries(z):
    """[(ZipInfo, đường dẫn đã bỏ thư mục gốc chung)]"""
    items, secrets_ = [], []
    for i in z.infolist():
        if (i.external_attr >> 16) & 0o170000 == 0o120000:      # symlink: bỏ
            continue
        n = _clean_name(i.filename)
        if n and n.startswith("SECRET:"):
            secrets_.append(n[7:])
        elif n:
            items.append((i, n))
    _entries.secrets = secrets_
    if not items:
        raise ZipError("File zip trống")
    tops = {n.split("/")[0] for _, n in items}
    if len(tops) == 1 and all("/" in n for _, n in items):          # zip của 1 thư mục: bỏ tầng ngoài
        cut = len(next(iter(tops))) + 1
        items = [(i, n[cut:]) for i, n in items]
    if len(items) > MAX_FILES:
        raise ZipError(f"Quá nhiều file ({len(items)}, tối đa {MAX_FILES})")
    total = sum(i.file_size for i, _ in items)
    if total > MAX_TOTAL_MB * 1024 * 1024:
        raise ZipError(f"Giải nén ra quá lớn ({total // 2**20} MB, tối đa {MAX_TOTAL_MB} MB)")
    return items


def _pick_md(z, items):
    """File .md chính: ưu tiên file có mục '## Kênh', rồi tên quen thuộc, rồi file .md nông nhất."""
    mds = [(i, n) for i, n in items if n.lower().endswith(".md") and i.file_size <= 300_000]
    if not mds:
        return None, None
    def read(i):
        try:
            return z.read(i).decode("utf-8-sig").replace("\r\n", "\n")
        except UnicodeDecodeError:
            return None
    mds.sort(key=lambda x: (x[1].count("/"), x[1].lower()))
    for i, n in mds:                         # 1) file đúng mẫu của hub ở thư mục gốc
        if n.lower() in ("du_an.md", "socialhub.md"):
            t = read(i)
            if t:
                return n, t
    for i, n in mds:
        if n.count("/") <= 1:
            t = read(i)
            if t and re.search(r"(?mi)^#{1,3}\s*k[êe]nh\b", t):
                return n, t
    for name in MD_NAMES:
        for i, n in mds:
            if n.lower().split("/")[-1] == name and n.count("/") <= 1:
                t = read(i)
                if t:
                    return n, t
    i, n = mds[0]
    return n, read(i)


def _convert_rar_to_zip(rar_path, zip_path):
    """Giải nén .rar bằng 7-Zip hoặc UnRAR/WinRAR có sẵn trên máy rồi đóng lại thành .zip chuẩn."""
    import subprocess
    import tempfile
    cands = [
        shutil.which("7z"),
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
        shutil.which("unrar"),
        r"C:\Program Files\WinRAR\UnRAR.exe",
        r"C:\Program Files (x86)\WinRAR\UnRAR.exe",
        r"C:\Program Files\WinRAR\WinRAR.exe",
    ]
    exe = next((p for p in cands if p and Path(p).is_file()), None)
    if not exe:
        raise ZipError("Máy chủ chưa có 7-Zip hoặc WinRAR để giải nén file .rar. Hãy cài 7-Zip (winget install 7zip.7zip) hoặc nén lại thành .zip.")
    with tempfile.TemporaryDirectory(prefix="sh_rar_") as td:
        if "7z" in Path(exe).name.lower():
            cmd = [exe, "x", "-y", f"-o{td}", str(rar_path)]
        else:
            cmd = [exe, "x", "-y", str(rar_path), str(td) + os.sep]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
        if r.returncode != 0:
            raise ZipError(f"Không giải nén được file .rar: {(r.stderr or r.stdout)[-200:]}")
        root = Path(td)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for fp in root.rglob("*"):
                if fp.is_file():
                    zf.write(fp, fp.relative_to(root).as_posix())


def save_upload(fileobj, filename):
    """Lưu file tải lên (.zip hoặc .rar) vào data/uploads. Trả upload_id."""
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    for old in UPLOAD_DIR.glob("*.zip"):                    # dọn file tạm quá 1 ngày
        if time.time() - old.stat().st_mtime > 86400:
            old.unlink(missing_ok=True)
    uid = secrets.token_hex(12)
    is_rar = (filename or "").lower().endswith(".rar")
    raw_path = UPLOAD_DIR / f"{uid}{'.rar' if is_rar else '.zip'}"
    zip_path = UPLOAD_DIR / f"{uid}.zip"
    size, limit = 0, MAX_ZIP_MB * 1024 * 1024
    with open(raw_path, "wb") as f:
        while True:
            chunk = fileobj.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                f.close()
                raw_path.unlink(missing_ok=True)
                raise ZipError(f"File quá lớn (tối đa {MAX_ZIP_MB} MB)")
            f.write(chunk)
    if is_rar:
        try:
            _convert_rar_to_zip(raw_path, zip_path)
        finally:
            raw_path.unlink(missing_ok=True)
    (UPLOAD_DIR / f"{uid}.json").write_text(json.dumps({"filename": filename}), encoding="utf-8")
    return uid


def upload_path(uid):
    if not re.fullmatch(r"[0-9a-f]{24}", uid or ""):
        raise ZipError("Mã file tải lên không hợp lệ")
    p = UPLOAD_DIR / f"{uid}.zip"
    if not p.exists():
        raise ZipError("File tải lên đã hết hạn, hãy chọn lại file")
    return p


def _zip_reason(e):
    if "password" in str(e).lower() or "encrypted" in str(e).lower():
        return "File zip có đặt mật khẩu. Nén lại không mật khẩu rồi tải lên."
    if isinstance(e, OSError):
        return f"Không ghi được file ra ổ đĩa: {e.strerror or e}"
    return "File zip hỏng hoặc dùng kiểu nén không hỗ trợ"


def inspect(uid):
    """Đọc zip đã tải lên: file .md chính + tóm tắt nội dung. Chưa giải nén."""
    try:
        with zipfile.ZipFile(upload_path(uid)) as z:
            items = _entries(z)
            md_name, md_text = _pick_md(z, items)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError) as e:
        raise ZipError(_zip_reason(e))
    folders = {}
    for i, n in items:
        top = n.split("/")[0] if "/" in n else "(thư mục gốc)"
        f = folders.setdefault(top, {"name": top, "files": 0, "size": 0})
        f["files"] += 1
        f["size"] += i.file_size
    return {"md_name": md_name, "md_text": md_text, "files": len(items),
            "size": sum(i.file_size for i, _ in items),
            "folders": sorted(folders.values(), key=lambda x: -x["size"])[:30], "skipped_secrets": _entries.secrets[:20]}


def install(uid, bid, who):
    """Giải nén vào data/projects/<bid>/ (thay bản cũ, bản cũ chuyển vào _old/), tạo bản zip gọn để tải về."""
    src = upload_path(uid)
    meta = json.loads((UPLOAD_DIR / f"{uid}.json").read_text(encoding="utf-8")) if (UPLOAD_DIR / f"{uid}.json").exists() else {}
    PROJ_DIR.mkdir(parents=True, exist_ok=True)
    tmp = PROJ_DIR / f"_tmp_{bid}_{uid[:6]}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    try:
        with zipfile.ZipFile(src) as z:
            items = _entries(z)
            for i, n in items:
                dst = (tmp / n).resolve()
                if tmp.resolve() not in dst.parents:
                    raise ZipError(f"Đường dẫn không an toàn: {n}")
                dst.parent.mkdir(parents=True, exist_ok=True)
                with z.open(i) as r, open(dst, "wb") as w:
                    shutil.copyfileobj(r, w, 1024 * 1024)
        clean_zip = PROJ_DIR / f"_tmp_{bid}.zip"
        with zipfile.ZipFile(clean_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for f in sorted(tmp.rglob("*")):
                if f.is_file():
                    z.write(f, f.relative_to(tmp).as_posix())
        dest = PROJ_DIR / bid
        if dest.exists():                                     # giữ 1 bản trước đó
            old_dir = PROJ_DIR / "_old"
            old_dir.mkdir(exist_ok=True)
            for o in old_dir.glob(f"{bid}-*"):
                shutil.rmtree(o, ignore_errors=True) if o.is_dir() else o.unlink(missing_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            shutil.move(str(dest), str(old_dir / f"{bid}-{stamp}"))
        shutil.move(str(tmp), str(dest))
        os.replace(clean_zip, PROJ_DIR / f"{bid}.zip")
    except Exception as e:
        shutil.rmtree(tmp, ignore_errors=True)
        (PROJ_DIR / f"_tmp_{bid}.zip").unlink(missing_ok=True)
        if isinstance(e, (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError)):
            raise ZipError(_zip_reason(e))
        raise
    src.unlink(missing_ok=True)
    (UPLOAD_DIR / f"{uid}.json").unlink(missing_ok=True)
    info = {"filename": meta.get("filename"), "imported_by": who, "imported_at": now_iso(),
            "files": len(items), "size": sum(i.file_size for i, _ in items)}
    kv_set(f"project_files:{bid}", info)
    log("INFO", f"{who} cập nhật tài nguyên dự án {bid}: {info['files']} file, {info['size'] // 1024} KB")
    return info


def root(bid):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", bid or ""):          # chặn "..": không đọc ra ngoài thư mục dự án
        raise FileNotFoundError(bid)
    return PROJ_DIR / bid


def info(bid):
    return kv_get(f"project_files:{bid}")


def list_files(bid):
    r = root(bid)
    if not r.exists():
        return []
    return [{"path": f.relative_to(r).as_posix(), "size": f.stat().st_size}
            for f in sorted(r.rglob("*")) if f.is_file()]


def safe_file(bid, rel):
    r = root(bid).resolve()
    p = (r / (rel or "")).resolve()
    if r not in p.parents or not p.is_file():
        raise FileNotFoundError(rel)
    return p


def zip_path(bid):
    root(bid)
    p = PROJ_DIR / f"{bid}.zip"
    return p if p.exists() else None


TEXT_EXT = {".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".py", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".cjs",
            ".html", ".css", ".srt", ".vtt", ".xml", ".toml", ".ini", ".sh", ".bat", ".ps1", ".sql", ".env.example"}


def read_text(bid, rel, limit=200_000):
    p = safe_file(bid, rel)
    if p.suffix.lower() not in TEXT_EXT and p.stat().st_size > 0:
        head = p.read_bytes()[:2048]
        if b"\x00" in head:
            return None, p.stat().st_size
    data = p.read_bytes()[:limit]
    return data.decode("utf-8", errors="replace"), p.stat().st_size
