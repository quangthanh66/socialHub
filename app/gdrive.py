"""Kết nối Google Drive của khách làm kho dự án (chỉ dùng scope `drive.file` — KHÔNG cần kiểm định CASA).

Luồng:
1. Khách bấm Kết nối Google Drive -> OAuth Google cấp quyền `drive.file` (chỉ truy cập thư mục/file được phép).
2. Nếu đã có thư mục dự án trong phạm vi quyền -> tự trỏ vào (hoặc khách chọn/dán link thư mục).
3. Nếu chưa có -> trạng thái `need_folder` -> giao diện hiện popup xin phép khách tạo thư mục chuẩn
   `SocialHub / <Tên dự án>` (gồm 5 thư mục con: 01_Ho_so, 02_Tai_nguyen, 03_Kich_ban, 04_Video, 05_So_lieu_CSV).
4. Đồng bộ danh sách file & trích text (Google Docs, .md, .txt, .csv) làm context cho AI lập lịch & viết bài.
5. Hỗ trợ đẩy kịch bản (.md) và video/giọng đọc (.mp4/.mp3) trực tiếp lên thư mục Drive của khách.
"""
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx

from . import vault
from .db import execute, log, now_iso, one, query, tx

SCOPES = "https://www.googleapis.com/auth/drive.file https://www.googleapis.com/auth/userinfo.email"
DRIVE_API = "https://www.googleapis.com/drive/v3"
UPLOAD_API = "https://www.googleapis.com/upload/drive/v3"
FOLDER_MIME = "application/vnd.google-apps.folder"
GDOC_MIME = "application/vnd.google-apps.document"
GSHEET_MIME = "application/vnd.google-apps.spreadsheet"

SUBFOLDERS = [
    ("ho_so", "01_Ho_so_thuong_hieu"),
    ("tai_nguyen", "02_Tai_nguyen_anh_video"),
    ("kich_ban", "03_Kich_ban_da_chot"),
    ("video", "04_Video_da_tao"),
    ("so_lieu", "05_So_lieu_CSV"),
]

TEXT_EXTS = (".md", ".markdown", ".txt", ".csv", ".json")
MAX_FILE_TEXT = 20000
MAX_CONTEXT_CHARS = 40000

SCHEMA = """
CREATE TABLE IF NOT EXISTS gdrive_connections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL,
    brand_id TEXT NOT NULL UNIQUE,
    google_email TEXT,
    access_token_enc TEXT NOT NULL,
    refresh_token_enc TEXT,
    expires_at TEXT,
    folder_id TEXT,
    folder_name TEXT,
    folder_url TEXT,
    subfolders_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'need_folder',  -- need_folder|connected|error
    last_sync_at TEXT,
    last_error TEXT,
    connected_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_gdrive_ws ON gdrive_connections(workspace_id, brand_id);
CREATE TABLE IF NOT EXISTS gdrive_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    brand_id TEXT NOT NULL,
    file_id TEXT NOT NULL,
    name TEXT NOT NULL,
    mime_type TEXT,
    folder_role TEXT NOT NULL DEFAULT 'other',
    web_view_link TEXT,
    size_bytes INTEGER DEFAULT 0,
    modified_time TEXT,
    text_excerpt TEXT,
    synced_at TEXT NOT NULL,
    UNIQUE(brand_id, file_id)
);
CREATE INDEX IF NOT EXISTS idx_gdrive_files_brand ON gdrive_files(brand_id, folder_role);
"""

_schema_done = False
_states = {}  # state -> {workspace_id, brand_id, project_name, actor, redirect_uri, exp}


def ensure_schema():
    global _schema_done
    if _schema_done:
        return
    with tx() as c:
        c.executescript(SCHEMA)
    _schema_done = True


class DriveError(Exception):
    pass


# ---------- cấu hình OAuth ----------

def _cfg():
    cid = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    sec = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
    return cid, sec


def enabled():
    cid, sec = _cfg()
    return bool(cid and sec)


def picker_api_key():
    return os.getenv("GOOGLE_PICKER_API_KEY", "").strip()


def _clean_states():
    now = time.time()
    for k in [k for k, v in _states.items() if v["exp"] < now]:
        _states.pop(k, None)


def create_state(workspace_id, brand_id, project_name, actor, redirect_uri):
    _clean_states()
    st = secrets.token_urlsafe(24)
    _states[st] = {
        "workspace_id": workspace_id,
        "brand_id": brand_id,
        "project_name": project_name,
        "actor": actor,
        "redirect_uri": redirect_uri,
        "exp": time.time() + 900,
    }
    return st


def pop_state(state):
    _clean_states()
    info = _states.pop(state or "", None)
    if not info or info["exp"] < time.time():
        raise DriveError("Phiên kết nối Google Drive đã hết hạn. Vui lòng bấm Kết nối lại.")
    return info


def build_auth_url(state, redirect_uri):
    if not enabled():
        raise DriveError("Máy chủ chưa cấu hình GOOGLE_OAUTH_CLIENT_ID và GOOGLE_OAUTH_CLIENT_SECRET trong .env.")
    cid, _ = _cfg()
    qs = urlencode({
        "client_id": cid,
        "redirect_uri": redirect_uri,
        "state": state,
        "scope": SCOPES,
        "response_type": "code",
        "access_type": "offline",
        "prompt": "consent",
    })
    return f"https://accounts.google.com/o/oauth2/v2/auth?{qs}"


def _iso_after(seconds):
    if not seconds:
        return None
    return (datetime.now(timezone.utc) + timedelta(seconds=int(seconds))).replace(microsecond=0).isoformat()


def exchange_code(code, redirect_uri):
    """Đổi code lấy (email, access_token, refresh_token, expires_in)."""
    cid, sec = _cfg()
    r = httpx.post("https://oauth2.googleapis.com/token", data={
        "client_id": cid, "client_secret": sec, "code": code,
        "redirect_uri": redirect_uri, "grant_type": "authorization_code",
    }, timeout=30)
    if r.status_code >= 400:
        raise DriveError(f"Google từ chối mã ủy quyền: {r.text[:200]}")
    d = r.json()
    tok, rtok, exp_in = d.get("access_token"), d.get("refresh_token"), d.get("expires_in", 3600)
    email = ""
    try:
        u = httpx.get("https://www.googleapis.com/oauth2/v2/userinfo",
                      headers={"Authorization": f"Bearer {tok}"}, timeout=15).json()
        email = u.get("email") or ""
    except Exception:
        pass
    return email, tok, rtok, exp_in


def _get_token(conn_row):
    tok = vault.decrypt(conn_row["access_token_enc"])
    if not tok:
        raise DriveError("Không giải mã được token Google Drive. Vui lòng kết nối lại.")
    exp = conn_row.get("expires_at")
    if not exp or exp > (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat():
        return tok
    rt = vault.decrypt(conn_row["refresh_token_enc"]) if conn_row.get("refresh_token_enc") else None
    if not rt:
        return tok
    cid, sec = _cfg()
    r = httpx.post("https://oauth2.googleapis.com/token", data={
        "client_id": cid, "client_secret": sec, "refresh_token": rt, "grant_type": "refresh_token",
    }, timeout=30)
    if r.status_code == 200 and r.json().get("access_token"):
        d = r.json()
        new_tok = d["access_token"]
        execute("UPDATE gdrive_connections SET access_token_enc=?, expires_at=?, updated_at=? WHERE id=?",
                (vault.encrypt(new_tok), _iso_after(d.get("expires_in", 3600)), now_iso(), conn_row["id"]))
        return new_tok
    raise DriveError("Token Google Drive đã hết hạn hoặc bị thu hồi. Vui lòng kết nối lại.")


# ---------- thao tác Google Drive REST API ----------

def _api_list(tok, q, fields="files(id,name,mimeType,webViewLink,size,modifiedTime)", page_size=100):
    r = httpx.get(f"{DRIVE_API}/files",
                  params={"q": q, "fields": fields, "pageSize": page_size, "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"},
                  headers={"Authorization": f"Bearer {tok}"}, timeout=30)
    if r.status_code == 401:
        raise DriveError("Token Google Drive không hợp lệ (401). Vui lòng kết nối lại.")
    if r.status_code >= 400:
        raise DriveError(f"Google Drive API lỗi ({r.status_code}): {r.text[:200]}")
    return r.json().get("files") or []


def _api_get_meta(tok, file_id):
    r = httpx.get(f"{DRIVE_API}/files/{file_id}",
                  params={"fields": "id,name,mimeType,webViewLink", "supportsAllDrives": "true"},
                  headers={"Authorization": f"Bearer {tok}"}, timeout=20)
    if r.status_code == 404:
        raise DriveError("Không tìm thấy thư mục này trên Google Drive (hoặc app chưa được cấp quyền truy cập).")
    if r.status_code >= 400:
        raise DriveError(f"Không đọc được thư mục Drive ({r.status_code}): {r.text[:200]}")
    return r.json()


def _api_create_folder(tok, name, parent_id=None):
    meta = {"name": name, "mimeType": FOLDER_MIME}
    if parent_id:
        meta["parents"] = [parent_id]
    r = httpx.post(f"{DRIVE_API}/files", params={"fields": "id,name,webViewLink"},
                   headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                   json=meta, timeout=30)
    if r.status_code >= 400:
        raise DriveError(f"Không tạo được thư mục '{name}' trên Google Drive: {r.text[:200]}")
    return r.json()


def _api_read_text(tok, file_id, mime_type):
    h = {"Authorization": f"Bearer {tok}"}
    if mime_type == GDOC_MIME:
        r = httpx.get(f"{DRIVE_API}/files/{file_id}/export", params={"mimeType": "text/plain"}, headers=h, timeout=30)
    elif mime_type == GSHEET_MIME:
        r = httpx.get(f"{DRIVE_API}/files/{file_id}/export", params={"mimeType": "text/csv"}, headers=h, timeout=30)
    else:
        r = httpx.get(f"{DRIVE_API}/files/{file_id}", params={"alt": "media"}, headers=h, timeout=30)
    if r.status_code >= 400:
        return ""
    return r.content.decode("utf-8", errors="ignore")[:MAX_FILE_TEXT]


def _api_upload(tok, filename, data_bytes, mime_type, parent_id):
    boundary = "sh_" + secrets.token_hex(8)
    meta = json.dumps({"name": filename, "parents": [parent_id]}, ensure_ascii=False).encode("utf-8")
    body = (
        f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode("utf-8")
        + meta
        + f"\r\n--{boundary}\r\nContent-Type: {mime_type}\r\n\r\n".encode("utf-8")
        + data_bytes
        + f"\r\n--{boundary}--\r\n".encode("utf-8")
    )
    r = httpx.post(
        f"{UPLOAD_API}/files",
        params={"uploadType": "multipart", "fields": "id,name,webViewLink"},
        headers={"Authorization": f"Bearer {tok}", "Content-Type": f"multipart/related; boundary={boundary}"},
        content=body,
        timeout=120,
    )
    if r.status_code >= 400:
        raise DriveError(f"Tải file '{filename}' lên Google Drive lỗi ({r.status_code}): {r.text[:200]}")
    return r.json()


# ---------- luồng kết nối & gắn thư mục ----------

def _escape_q(s):
    return (s or "").replace("\\", "\\\\").replace("'", "\\'")


def handle_callback(code, state):
    """Nhận callback OAuth -> lưu token mã hóa -> kiểm tra xem đã có thư mục dự án chưa."""
    ensure_schema()
    info = pop_state(state)
    email, tok, rtok, exp_in = exchange_code(code, info["redirect_uri"])
    now = now_iso()
    at_enc = vault.encrypt(tok)
    rt_enc = vault.encrypt(rtok) if rtok else None
    exp = _iso_after(exp_in)

    old = one("SELECT * FROM gdrive_connections WHERE brand_id=?", (info["brand_id"],))
    if old:
        execute(
            "UPDATE gdrive_connections SET workspace_id=?, google_email=?, access_token_enc=?, "
            "refresh_token_enc=COALESCE(?, refresh_token_enc), expires_at=?, last_error=NULL, "
            "connected_by=?, updated_at=? WHERE id=?",
            (info["workspace_id"], email, at_enc, rt_enc, exp, info["actor"], now, old["id"]),
        )
    else:
        execute(
            "INSERT INTO gdrive_connections(workspace_id, brand_id, google_email, access_token_enc, refresh_token_enc, "
            "expires_at, status, connected_by, created_at, updated_at) VALUES (?,?,?,?,?,?,'need_folder',?,?,?)",
            (info["workspace_id"], info["brand_id"], email, at_enc, rt_enc, exp, info["actor"], now, now),
        )

    # Tự tìm thư mục dự án đã tồn tại trong phạm vi quyền drive.file (nếu có)
    conn_row = one("SELECT * FROM gdrive_connections WHERE brand_id=?", (info["brand_id"],))
    if not conn_row.get("folder_id"):
        try:
            pname = info.get("project_name") or info["brand_id"]
            found = _api_list(tok, f"mimeType='{FOLDER_MIME}' and trashed=false and name='{_escape_q(pname)}'")
            if found:
                link_folder(info["brand_id"], found[0]["id"])
                return one("SELECT * FROM gdrive_connections WHERE brand_id=?", (info["brand_id"],))
        except Exception as e:  # noqa: BLE001
            log("WARNING", f"Google Drive tìm thư mục sẵn cho {info['brand_id']}: {e}")
    return one("SELECT * FROM gdrive_connections WHERE brand_id=?", (info["brand_id"],))


def parse_folder_id(val):
    s = (val or "").strip()
    m = re.search(r"/folders/([A-Za-z0-9_-]{10,})", s)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{10,100}", s):
        return s
    raise DriveError("Link hoặc mã thư mục Google Drive không hợp lệ.")


def link_folder(brand_id, folder_ref):
    """Trỏ dự án vào 1 thư mục đã có trên Google Drive của khách."""
    ensure_schema()
    c = one("SELECT * FROM gdrive_connections WHERE brand_id=?", (brand_id,))
    if not c:
        raise DriveError("Dự án chưa kết nối Google Drive.")
    fid = parse_folder_id(folder_ref)
    tok = _get_token(c)
    meta = _api_get_meta(tok, fid)
    if meta.get("mimeType") != FOLDER_MIME:
        raise DriveError("Đối tượng đã chọn không phải là thư mục Google Drive.")
    # Phát hiện các thư mục con chuẩn (nếu có)
    subs = {}
    children = _api_list(tok, f"'{fid}' in parents and mimeType='{FOLDER_MIME}' and trashed=false")
    by_name = {x["name"].lower(): x["id"] for x in children}
    for role, sname in SUBFOLDERS:
        if sname.lower() in by_name:
            subs[role] = by_name[sname.lower()]
    url = meta.get("webViewLink") or f"https://drive.google.com/drive/folders/{fid}"
    execute(
        "UPDATE gdrive_connections SET folder_id=?, folder_name=?, folder_url=?, subfolders_json=?, "
        "status='connected', last_error=NULL, updated_at=? WHERE id=?",
        (fid, meta.get("name") or fid, url, json.dumps(subs, ensure_ascii=False), now_iso(), c["id"]),
    )
    log("INFO", f"Gắn thư mục Google Drive '{meta.get('name')}' cho dự án {brand_id}")
    return sync_brand(brand_id)


def create_project_folder(brand_id, project_name):
    """Khách đồng ý trên popup -> tạo thư mục SocialHub / <Tên dự án> + 5 thư mục con trên Drive của khách."""
    ensure_schema()
    c = one("SELECT * FROM gdrive_connections WHERE brand_id=?", (brand_id,))
    if not c:
        raise DriveError("Dự án chưa kết nối Google Drive.")
    tok = _get_token(c)
    # Tìm hoặc tạo thư mục gốc "SocialHub"
    roots = _api_list(tok, f"mimeType='{FOLDER_MIME}' and trashed=false and name='SocialHub'")
    root_id = roots[0]["id"] if roots else _api_create_folder(tok, "SocialHub")["id"]
    proj_dir = _api_create_folder(tok, (project_name or brand_id).strip()[:80], parent_id=root_id)
    pid = proj_dir["id"]
    subs = {}
    for role, sname in SUBFOLDERS:
        sub = _api_create_folder(tok, sname, parent_id=pid)
        subs[role] = sub["id"]
    url = proj_dir.get("webViewLink") or f"https://drive.google.com/drive/folders/{pid}"
    execute(
        "UPDATE gdrive_connections SET folder_id=?, folder_name=?, folder_url=?, subfolders_json=?, "
        "status='connected', last_error=NULL, updated_at=? WHERE id=?",
        (pid, proj_dir.get("name") or project_name, url, json.dumps(subs, ensure_ascii=False), now_iso(), c["id"]),
    )
    log("INFO", f"Đã tạo thư mục Google Drive 'SocialHub/{project_name}' cho dự án {brand_id}")
    return status_out(brand_id)


# ---------- đồng bộ & trích xuất context cho AI ----------

def _is_readable_text(name, mime_type):
    if mime_type in (GDOC_MIME, GSHEET_MIME):
        return True
    if (mime_type or "").startswith("text/"):
        return True
    return (name or "").lower().endswith(TEXT_EXTS)


def sync_brand(brand_id):
    """Đồng bộ danh sách file & chỉ đọc lại nội dung các file mới hoặc vừa sửa (modifiedTime)."""
    ensure_schema()
    c = one("SELECT * FROM gdrive_connections WHERE brand_id=?", (brand_id,))
    if not c or not c.get("folder_id"):
        raise DriveError("Dự án chưa gắn thư mục Google Drive.")
    try:
        tok = _get_token(c)
        subs = json.loads(c["subfolders_json"] or "{}")
        folders_to_scan = [("other", c["folder_id"])] + [(role, fid) for role, fid in subs.items() if fid]
        seen = set()
        old_map = {r["file_id"]: r for r in query("SELECT file_id, modified_time, text_excerpt FROM gdrive_files WHERE brand_id=?", (brand_id,))}
        now = now_iso()
        read_count = 0

        for role, fid in folders_to_scan:
            items = _api_list(tok, f"'{fid}' in parents and mimeType!='{FOLDER_MIME}' and trashed=false")
            for it in items:
                file_id = it["id"]
                if file_id in seen:
                    continue
                seen.add(file_id)
                name = it.get("name") or file_id
                mime = it.get("mimeType") or ""
                mod = it.get("modifiedTime") or ""
                prev = old_map.get(file_id)
                if prev and prev["modified_time"] == mod and prev["text_excerpt"] is not None:
                    excerpt = prev["text_excerpt"]
                elif _is_readable_text(name, mime) and role in ("ho_so", "other", "so_lieu", "kich_ban"):
                    excerpt = _api_read_text(tok, file_id, mime)
                    read_count += 1
                else:
                    excerpt = ""
                execute(
                    "INSERT INTO gdrive_files(brand_id, file_id, name, mime_type, folder_role, web_view_link, size_bytes, modified_time, text_excerpt, synced_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(brand_id, file_id) DO UPDATE SET name=excluded.name, mime_type=excluded.mime_type, "
                    "folder_role=excluded.folder_role, web_view_link=excluded.web_view_link, size_bytes=excluded.size_bytes, "
                    "modified_time=excluded.modified_time, text_excerpt=excluded.text_excerpt, synced_at=excluded.synced_at",
                    (brand_id, file_id, name, mime, role, it.get("webViewLink") or "", int(it.get("size") or 0), mod, excerpt, now),
                )
        # Xóa file không còn trong thư mục
        for fid in set(old_map.keys()) - seen:
            execute("DELETE FROM gdrive_files WHERE brand_id=? AND file_id=?", (brand_id, fid))
        execute("UPDATE gdrive_connections SET status='connected', last_sync_at=?, last_error=NULL, updated_at=? WHERE id=?",
                (now, now, c["id"]))
        return {"synced_files": len(seen), "text_read": read_count, "connection": status_out(brand_id)}
    except Exception as e:  # noqa: BLE001
        err = str(e)[:300]
        execute("UPDATE gdrive_connections SET status='error', last_error=?, updated_at=? WHERE id=?", (err, now_iso(), c["id"]))
        raise DriveError(err)


def context_block(brand_id):
    """Tạo khối context gọn từ Google Drive của dự án để nạp vào prompt AI lập lịch & viết bài."""
    ensure_schema()
    c = one("SELECT folder_name, status FROM gdrive_connections WHERE brand_id=?", (brand_id,))
    if not c or c["status"] != "connected":
        return ""
    files = query(
        "SELECT name, folder_role, web_view_link, text_excerpt FROM gdrive_files WHERE brand_id=? "
        "ORDER BY CASE folder_role WHEN 'ho_so' THEN 0 WHEN 'other' THEN 1 WHEN 'so_lieu' THEN 2 ELSE 3 END, id",
        (brand_id,),
    )
    if not files:
        return ""
    lines = [f"# Tài liệu dự án từ Google Drive ({c['folder_name']})"]
    used = 0
    assets = []
    for f in files:
        txt = (f.get("text_excerpt") or "").strip()
        if txt and used < MAX_CONTEXT_CHARS:
            chunk = txt[:min(12000, MAX_CONTEXT_CHARS - used)]
            lines += [f"## File: {f['name']}", chunk, ""]
            used += len(chunk)
        elif f["folder_role"] in ("tai_nguyen", "video"):
            assets.append(f"- {f['name']}")
    if assets:
        lines += ["## Danh sách ảnh/video tài nguyên đang có trên Drive"] + assets[:30]
    return "\n".join(lines) if len(lines) > 1 else ""


def export_to_drive(brand_id, role, filename, data_bytes, mime_type):
    """Đẩy kịch bản (.md) hoặc video/giọng (.mp4/.mp3) lên đúng thư mục con trên Drive của khách."""
    ensure_schema()
    c = one("SELECT * FROM gdrive_connections WHERE brand_id=?", (brand_id,))
    if not c or not c.get("folder_id"):
        raise DriveError("Dự án chưa gắn thư mục Google Drive.")
    tok = _get_token(c)
    subs = json.loads(c["subfolders_json"] or "{}")
    parent_id = subs.get(role) or c["folder_id"]
    res = _api_upload(tok, filename, data_bytes, mime_type, parent_id)
    return {"file_id": res.get("id"), "name": res.get("name"), "web_view_link": res.get("webViewLink") or f"https://drive.google.com/file/d/{res.get('id')}/view"}


def status_out(brand_id):
    ensure_schema()
    c = one(
        "SELECT id, workspace_id, brand_id, google_email, folder_id, folder_name, folder_url, "
        "subfolders_json, status, last_sync_at, last_error, connected_by, created_at, updated_at "
        "FROM gdrive_connections WHERE brand_id=?",
        (brand_id,),
    )
    files = query(
        "SELECT file_id, name, mime_type, folder_role, web_view_link, size_bytes, modified_time, length(COALESCE(text_excerpt,'')) text_len "
        "FROM gdrive_files WHERE brand_id=? ORDER BY folder_role, name",
        (brand_id,),
    ) if c else []
    return {
        "configured": enabled(),
        "picker_api_key": picker_api_key(),
        "client_id": _cfg()[0] if enabled() else "",
        "connection": ({**c, "subfolders": json.loads(c["subfolders_json"] or "{}")} if c else None),
        "files": files,
    }


def disconnect(brand_id):
    ensure_schema()
    execute("DELETE FROM gdrive_files WHERE brand_id=?", (brand_id,))
    execute("DELETE FROM gdrive_connections WHERE brand_id=?", (brand_id,))
    log("INFO", f"Đã ngắt kết nối Google Drive của dự án {brand_id}")
