"""Số liệu TỪNG BÀI + định dạng (format) bài, để so sánh format nào hiệu quả.

Nguồn bài:
- API (Facebook, Instagram, YouTube): tool tự lấy định kỳ, chỉ ĐỌC.
- File CSV/Excel tải từ TikTok Studio (hoặc nền tảng khác): import tay.
- Bài trong lịch của hub có nhập số liệu tay (bảng contents): cũng được tính.
"""
import csv
import hashlib
import io
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone

from .db import execute, log, now_iso, one, query

FORMATS = {
    "video_ngan": "Video ngắn (Reels/Shorts/TikTok)",
    "video": "Video dài / thường",
    "carousel": "Carousel / album",
    "anh": "Ảnh đơn",
    "chu": "Chỉ chữ",
    "link": "Chia sẻ link",
    "live": "Livestream",
    "story": "Story",
    "khac": "Khác",
}
METRICS = ["views", "reach", "likes", "comments", "shares", "saves"]
VN = timezone(timedelta(hours=7))


def check_format(f):
    f = (f or "").strip()
    if f and f not in FORMATS:
        raise ValueError(f"format phải là một trong: {', '.join(FORMATS)}")
    return f or None


def to_vn(ts):
    """Chuỗi thời gian ISO (có múi giờ) hoặc unix -> 'YYYY-MM-DDTHH:MM' giờ VN."""
    if ts is None or ts == "":
        return None
    try:
        if isinstance(ts, (int, float)):
            d = datetime.fromtimestamp(ts, timezone.utc)
        else:
            s = str(ts).strip().replace("Z", "+00:00")
            if re.fullmatch(r".*[+-]\d{4}$", s):            # +0000 -> +00:00 (Facebook)
                s = s[:-2] + ":" + s[-2:]
            d = datetime.fromisoformat(s)
            if d.tzinfo is None:
                return d.strftime("%Y-%m-%dT%H:%M")       # đã là giờ địa phương
        return d.astimezone(VN).strftime("%Y-%m-%dT%H:%M")
    except (ValueError, OSError, OverflowError):
        return None


def _norm_url(u):
    u = (u or "").strip().lower()
    u = re.sub(r"^https?://", "", u)
    u = re.sub(r"^(www|m|web|vt|vm)\.", "", u)
    return u.split("?")[0].split("#")[0].rstrip("/")


# ---------------------------------------------------------------- lưu bài

def upsert(account_key, brand_id, platform, p, source):
    """p: {ext_id, url, published_at (giờ VN), title, format, views, reach, likes, comments, shares, saves}.
    Số liệu None = giữ số cũ."""
    ext = str(p.get("ext_id") or p.get("url") or "").strip()
    if not ext:
        return None
    old = one("SELECT * FROM posts WHERE account_key=? AND ext_id=?", (account_key, ext))
    vals = {m: p.get(m) for m in METRICS}
    title = (p.get("title") or "").strip().replace("\n", " ")[:300] or None
    fmt = p.get("format") if p.get("format") in FORMATS else None
    if old:
        sets, args = ["fetched_at=?", "source=?"], [now_iso(), source]
        for k in ("url", "published_at"):
            if k == "published_at" and str(p.get(k) or "").endswith("T00:00") and old["published_at"]:
                continue                     # chỉ có ngày, không có giờ: giữ giờ đăng chính xác đã có
            if p.get(k):
                sets.append(f"{k}=?")
                args.append(p[k])
        if title:
            sets.append("title=?")
            args.append(title)
        if fmt and not old["format_manual"]:
            sets.append("format=?")
            args.append(fmt)
        for m, v in vals.items():
            if v is not None:
                sets.append(f"{m}=?")
                args.append(float(v))
        execute(f"UPDATE posts SET {', '.join(sets)} WHERE id=?", args + [old["id"]])
        pid = old["id"]
    else:
        pid = execute(
            "INSERT INTO posts(account_key, brand_id, platform, ext_id, url, published_at, title, format, views, reach, "
            "likes, comments, shares, saves, source, fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (account_key, brand_id, platform, ext, p.get("url"), p.get("published_at"), title, fmt,
             *[None if vals[m] is None else float(vals[m]) for m in METRICS], source, now_iso()))
    _link_content(pid)
    return pid


def _link_content(pid):
    """Bài trên nền tảng trùng link với bài trong lịch của hub -> nối lại, chép số liệu sang lịch,
    lấy format người lập kế hoạch đã chọn."""
    p = one("SELECT * FROM posts WHERE id=?", (pid,))
    cid = p["content_id"]
    if not cid and p["url"]:
        nu, tail = _norm_url(p["url"]), p["ext_id"].split("_")[-1]
        for c in query("SELECT id, post_url FROM contents WHERE deleted_at IS NULL AND account_key=? AND post_url IS NOT NULL "
                       "AND post_url != ''", (p["account_key"],)):
            cu = _norm_url(c["post_url"])
            if cu == nu or (len(tail) >= 6 and tail in cu):
                cid = c["id"]
                execute("UPDATE posts SET content_id=? WHERE id=?", (cid, pid))
                break
    if not cid:
        return
    c = one("SELECT format FROM contents WHERE id=?", (cid,))
    if c and c["format"] and not p["format_manual"] and c["format"] != p["format"]:
        execute("UPDATE posts SET format=? WHERE id=?", (c["format"], pid))
    have = {m: p[m] for m in METRICS if p[m] is not None}
    if have:
        execute(f"UPDATE contents SET {', '.join(f'{m}=?' for m in have)}, stats_at=?, stats_source=? WHERE id=?",
                [*have.values(), now_iso(), p["source"] if p["source"] in ("api", "csv", "demo") else "api", cid])


def set_format(kind, item_id, fmt):
    fmt = check_format(fmt)
    if kind == "post":
        execute("UPDATE posts SET format=?, format_manual=1 WHERE id=?", (fmt, item_id))
        p = one("SELECT content_id FROM posts WHERE id=?", (item_id,))
        if p and p["content_id"]:
            execute("UPDATE contents SET format=? WHERE id=?", (fmt, p["content_id"]))
    else:
        execute("UPDATE contents SET format=? WHERE id=?", (fmt, item_id))
        execute("UPDATE posts SET format=?, format_manual=1 WHERE content_id=?", (fmt, item_id))


# ---------------------------------------------------------------- tự lấy từ API

def collect(adapters):
    n, errors = 0, []
    since = date.today() - timedelta(days=62)
    for key, a in adapters.items():
        if not a.uses_api or not hasattr(a, "fetch_posts"):
            continue
        try:
            for p in a.fetch_posts(since) or []:
                if upsert(key, a.brand["id"], a.platform, p, "demo" if a.cfg.get("demo") else "api"):
                    n += 1
        except Exception as e:
            errors.append(key)
            log("ERROR", f"Lấy số liệu từng bài {key} lỗi: {e}")
    return {"posts": n, "errors": errors}


# ---------------------------------------------------------------- đọc & so sánh

def rows(brand_ids, since, until=None, account_key=None):
    """Bài từ nền tảng + bài trong lịch có số liệu nhập tay (chưa nối với bài nền tảng).
    brand_ids: None = mọi dự án, list = chỉ các dự án đó."""
    def flt(col, params):
        s = ""
        if brand_ids is not None:
            s += f" AND {col} IN ({','.join('?' * len(brand_ids)) or 'NULL'})"
            params += list(brand_ids)
        if account_key:
            s += " AND account_key=?"
            params.append(account_key)
        if until:
            s += " AND published_at < ?"
            params.append(until)
        return s
    p1 = [since]
    a = query("SELECT 'post' kind, id, account_key, brand_id, url, published_at, title, format, views, reach, likes, "
              "comments, shares, saves, source, content_id FROM posts WHERE published_at >= ?" + flt("brand_id", p1), p1)
    p2 = [since]
    sub = flt("brand_id", p2).replace("published_at", "planned_at")
    b = query("SELECT 'content' kind, id, account_key, brand_id, post_url url, planned_at published_at, title, format, "
              "views, reach, likes, comments, shares, saves, stats_source source, id content_id FROM contents "
              "WHERE deleted_at IS NULL AND status='posted' AND stats_at IS NOT NULL AND planned_at >= ?" + sub +
              " AND id NOT IN (SELECT content_id FROM posts WHERE content_id IS NOT NULL)", p2)
    out = a + b
    for r in out:
        r["engagement"] = sum((r[k] or 0) for k in ("likes", "comments", "shares", "saves"))
        base = r["views"] or r["reach"]
        r["engagement_rate"] = r["engagement"] / base if base else None
    return sorted(out, key=lambda r: r["published_at"] or "", reverse=True)


def _agg(items):
    n = len(items)
    if not n:
        return None
    views = [r["views"] if r["views"] is not None else r["reach"] for r in items]
    views = [v for v in views if v is not None]
    eng = sum(r["engagement"] for r in items)
    return {"n": n, "avg_views": sum(views) / len(views) if views else None, "avg_engagement": eng / n,
            "engagement_rate": eng / sum(views) if views and sum(views) else None}


def _trend(cur, prev):
    """% thay đổi lượt xem TB (hoặc tương tác TB nếu thiếu lượt xem) so với kỳ trước."""
    if not cur or not prev:
        return None
    for k in ("avg_views", "avg_engagement"):
        if cur.get(k) is not None and prev.get(k):
            return (cur[k] - prev[k]) / prev[k]
    return None


def summary(brand_ids, days=30):
    t = datetime.now(VN)
    since = (t - timedelta(days=days)).strftime("%Y-%m-%dT00:00")
    prev_since = (t - timedelta(days=2 * days)).strftime("%Y-%m-%dT00:00")
    allr = rows(brand_ids, prev_since)
    cur = [r for r in allr if r["published_at"] >= since]
    prev = [r for r in allr if r["published_at"] < since]

    def group(items, keyf):
        g = {}
        for r in items:
            g.setdefault(keyf(r), []).append(r)
        return g

    def table(keyf):
        gc, gp = group(cur, keyf), group(prev, keyf)
        out = []
        for k in sorted(set(gc) | set(gp), key=lambda x: tuple(str(i) for i in (x if isinstance(x, tuple) else (x,)))):
            c, p = _agg(gc.get(k, [])), _agg(gp.get(k, []))
            out.append({"key": k, "cur": c, "prev": p, "trend": _trend(c, p)})
        return out

    fm = lambda r: r["format"] or ""
    by_format = [{"format": x["key"], **x} for x in table(fm)]
    by_account = [{"account_key": x["key"][0], "format": x["key"][1], **x}
                  for x in table(lambda r: (r["account_key"], fm(r)))]
    for x in by_format + by_account:
        x.pop("key", None)
    # format tốt nhất mỗi kênh (cần >= 2 bài trong kỳ)
    best = {}
    for x in by_account:
        c = x["cur"]
        if c and c["n"] >= 2 and x["format"]:
            b = best.get(x["account_key"])
            if not b or c["avg_engagement"] > b["avg_engagement"]:
                best[x["account_key"]] = {"format": x["format"], "avg_engagement": c["avg_engagement"]}
    ranked = sorted(cur, key=lambda r: r["engagement"], reverse=True)
    slim = lambda r: {k: r[k] for k in ("kind", "id", "account_key", "title", "format", "published_at", "views",
                                        "engagement", "engagement_rate", "url")}
    return {"days": days, "since": since[:10], "labels": FORMATS, "posts_cur": len(cur), "posts_prev": len(prev),
            "untagged": sum(1 for r in cur if not r["format"]), "by_format": by_format, "by_account": by_account,
            "best_by_account": best, "top": [slim(r) for r in ranked[:5]],
            "bottom": [slim(r) for r in ranked[-5:][::-1]] if len(ranked) > 5 else []}


# ---------------------------------------------------------------- import file từng bài

ALIASES = {
    "ext_id": ["video_id", "post_id", "id", "ma_video", "ma_bai"],
    "url": ["link", "url", "video_link", "post_link", "permalink", "lien_ket", "duong_dan", "link_video", "link_bai"],
    "title": ["title", "video_title", "caption", "description", "tieu_de", "noi_dung", "mo_ta", "ten_video", "ten_bai"],
    "published_at": ["date", "post_time", "posted_on", "publish_time", "published", "create_time", "video_create_time",
                     "time", "ngay_dang", "thoi_gian_dang", "ngay", "thoi_gian", "date_posted", "posted_date"],
    "views": ["views", "video_views", "total_views", "plays", "luot_xem", "tong_luot_xem", "video_view"],
    "reach": ["reach", "tiep_can", "luot_tiep_can", "unique_viewers", "nguoi_xem"],
    "likes": ["likes", "total_likes", "luot_thich", "tong_luot_thich", "reactions", "like"],
    "comments": ["comments", "total_comments", "binh_luan", "luot_binh_luan", "comment"],
    "shares": ["shares", "total_shares", "chia_se", "luot_chia_se", "share"],
    "saves": ["saves", "saved", "favorites", "add_to_favorites", "total_favorites", "luu", "luot_luu", "yeu_thich"],
    "format": ["format", "dinh_dang", "loai", "loai_bai", "type", "post_type"],
}
_FORMAT_WORDS = {"video_ngan": ["reel", "short", "video_ngan", "tiktok"], "carousel": ["carousel", "album", "photo_mode", "anh_cuon"],
                 "live": ["live"], "story": ["story", "tin"], "anh": ["anh", "photo", "image"], "video": ["video"],
                 "chu": ["chu", "text", "status"], "link": ["link"]}


def _key(s):
    s = (s or "").replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^0-9a-z]+", "_", s).strip("_")


def _guess_format(v):
    k = _key(str(v or ""))
    if not k:
        return None
    if k in FORMATS:
        return k
    for f, words in _FORMAT_WORDS.items():
        if any(w in k for w in words):
            return f
    return None


def _num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(" ", "").replace(" ", "")
    if not s or s in ("-", "--"):
        return None
    m = re.fullmatch(r"([\d.,]+)\s*([kKmM]?)", s)
    if not m:
        return None
    n, mul = m.group(1), {"k": 1e3, "m": 1e6}.get(m.group(2).lower(), 1)
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", n):          # 12.345 / 12,345 = hàng nghìn
        n = re.sub(r"[.,]", "", n)
    else:
        n = n.replace(",", ".")
    try:
        return float(n) * mul
    except ValueError:
        return None


def _date(v):
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%dT%H:%M")
    if isinstance(v, date):
        return v.isoformat() + "T00:00"
    s = str(v).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y %H:%M", "%d/%m/%Y", "%d-%m-%Y",
                "%m/%d/%Y %H:%M", "%m/%d/%Y", "%Y/%m/%d", "%b %d, %Y", "%d %b %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%dT%H:%M")
        except ValueError:
            pass
    return to_vn(s)


def read_table(raw, filename):
    """CSV hoặc Excel -> (header, rows)."""
    if filename.lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        data = [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
        # bỏ các dòng tiêu đề phụ phía trên: lấy dòng đầu tiên có >= 3 ô chữ làm header
        start = next((i for i, r in enumerate(data[:15]) if sum(1 for c in r if isinstance(c, str) and c.strip()) >= 3), 0)
        data = data[start:]
    else:
        text = raw.decode("utf-8-sig", errors="replace")
        try:
            dialect = csv.Sniffer().sniff(text[:2000], delimiters=",;\t")
        except csv.Error:
            dialect = "excel"
        data = list(csv.reader(io.StringIO(text), dialect=dialect))
    if len(data) < 2:
        raise ValueError("File trống hoặc không có dòng dữ liệu")
    header = [str(h or "").strip() for h in data[0]]
    return header, data[1:]


def import_file(raw, filename, account_key, brand_id, platform, default_format=None):
    header, data = read_table(raw, filename)
    keys = [_key(h) for h in header]
    col = {}
    for field, names in ALIASES.items():
        for i, k in enumerate(keys):
            if i not in col.values() and (k in names or any(k.startswith(n + "_") for n in names if len(n) > 3)):
                col[field] = i
                break
    if not any(f in col for f in ("views", "likes", "reach")):
        raise ValueError("Không thấy cột lượt xem / lượt thích. Các cột trong file: " + ", ".join(header))
    if not any(f in col for f in ("url", "ext_id", "title")):
        raise ValueError("Cần ít nhất một cột link, mã video hoặc tiêu đề để phân biệt các bài. Các cột: " + ", ".join(header))
    saved, skipped = 0, 0
    for r in data:
        get = lambda f: r[col[f]] if f in col and col[f] < len(r) else None
        p = {m: _num(get(m)) for m in METRICS}
        if all(v is None for v in p.values()):
            skipped += 1
            continue
        p["url"] = str(get("url") or "").strip() or None
        p["title"] = str(get("title") or "").strip() or None
        p["published_at"] = _date(get("published_at"))
        p["format"] = _guess_format(get("format")) or default_format
        p["ext_id"] = str(get("ext_id") or "").strip() or p["url"] or \
            "f:" + hashlib.md5(f"{p['published_at']}|{p['title']}".encode()).hexdigest()[:16]
        if upsert(account_key, brand_id, platform, p, "csv"):
            saved += 1
    used = {f: header[i] for f, i in col.items()}
    ignored = [h for i, h in enumerate(header) if i not in col.values() and h]
    log("INFO", f"Import số liệu từng bài cho {account_key}: {saved} bài, bỏ qua {skipped} dòng")
    return {"saved": saved, "skipped": skipped, "columns": used, "ignored": ignored}
