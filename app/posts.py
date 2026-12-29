"""Số liệu TỪNG BÀI + định dạng (format) bài, để so sánh format nào hiệu quả.

Nguồn bài:
- API (Facebook, Instagram, YouTube): tool tự lấy định kỳ, chỉ ĐỌC.
- File CSV/Excel tải từ TikTok Studio (hoặc nền tảng khác): import tay.
- Bài trong lịch của hub có nhập số liệu tay (bảng contents): cũng được tính.
"""
import csv
import hashlib
import io
import math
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


_YT_ID = re.compile(r"(?:youtube\.com/(?:watch\?(?:[^#]*&)?v=|shorts/|live/|embed/|v/)|youtu\.be/)([A-Za-z0-9_-]{5,20})", re.I)


def _norm_url(u):
    """Link bài ở dạng chuẩn để so trùng. Mã bài nằm trong tham số (?v=, ?story_fbid=, ?fbid=) phải giữ lại,
    nếu không các video/bài khác nhau bị gộp làm một."""
    u = re.sub(r"^https?://", "", (u or "").strip(), flags=re.I).split("#")[0]
    m = _YT_ID.search(u)
    if m:
        return "youtube.com/watch?v=" + m.group(1)
    path, _, qs = u.partition("?")
    host, _, rest = path.partition("/")
    host = re.sub(r"^(www|m|web|vt|vm)\.", "", host.lower())
    rest = rest.rstrip("/")
    if host in ("facebook.com", "fb.com", "fb.watch"):
        q = dict(x.split("=", 1) for x in qs.split("&") if "=" in x)
        keep = [f"{k}={q[k]}" for k in ("v", "story_fbid", "fbid") if q.get(k)]
        if q.get("story_fbid") and q.get("id"):
            keep.append("id=" + q["id"])
        if host != "fb.watch" and "pfbid" not in rest:
            rest = rest.lower()
        return f"{host}/{rest}".rstrip("/") + ("?" + "&".join(keep) if keep else "")
    if host == "tiktok.com" and ("/video/" in rest or "/photo/" in rest):
        rest = rest.lower()
    return f"{host}/{rest}".rstrip("/")


def _id_tail(ext_id):
    """Phần mã bài để dò trong link; chỉ dùng cho mã thật của nền tảng, không dùng khi ext_id là link."""
    ext_id = str(ext_id or "")
    if "/" in ext_id or ext_id.startswith("f:"):
        return ""
    tail = ext_id.split("_")[-1] if re.fullmatch(r"\d+(_\d+)+", ext_id) else ext_id
    return tail if len(tail) >= 6 else ""


def same_post(url_a, url_b, ext_id=""):
    a, b, tail = _norm_url(url_a), _norm_url(url_b), _id_tail(ext_id)
    return bool(b and (a == b or (tail and re.search(rf"(?<![A-Za-z0-9]){re.escape(tail)}(?![A-Za-z0-9])", b))))


def _find_existing(account_key, ext, url):
    old = one("SELECT * FROM posts WHERE account_key=? AND ext_id=?", (account_key, ext))
    if old or not url:
        return old
    nu = _norm_url(url)          # cùng link nhưng nguồn khác (đọc trình duyệt rồi import file) => vẫn là 1 bài
    last = re.split(r"[/=]", nu)[-1]
    if len(last) < 4:
        return None
    for r in query("SELECT * FROM posts WHERE account_key=? AND url IS NOT NULL AND instr(lower(url), ?) > 0",
                   (account_key, last.lower())):
        if _norm_url(r["url"]) == nu:
            return r
    return None


def _fin(v):
    """Số hợp lệ (hữu hạn, không âm) hoặc None."""
    if v is None:
        return None
    v = float(v)
    return v if math.isfinite(v) and v >= 0 else None


# ---------------------------------------------------------------- lưu bài

def upsert(account_key, brand_id, platform, p, source):
    """p: {ext_id, url, published_at (giờ VN), title, format, views, reach, likes, comments, shares, saves}.
    Số liệu None = giữ số cũ."""
    ext = str(p.get("ext_id") or p.get("url") or "").strip()
    if not ext:
        return None
    old = _find_existing(account_key, ext, p.get("url"))
    vals = {m: _fin(p.get(m)) for m in METRICS}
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
        for c in query("SELECT id, post_url FROM contents WHERE deleted_at IS NULL AND account_key=? AND post_url IS NOT NULL "
                       "AND post_url != ''", (p["account_key"],)):
            if same_post(p["url"], c["post_url"], p["ext_id"]):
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
    posted = "COALESCE(posted_at, planned_at)"          # bài đăng trễ: tính theo ngày đăng thật, không theo lịch
    sub = flt("brand_id", p2).replace("published_at", posted)
    b = query(f"SELECT 'content' kind, id, account_key, brand_id, post_url url, {posted} published_at, title, format, "
              "views, reach, likes, comments, shares, saves, stats_source source, id content_id FROM contents "
              f"WHERE deleted_at IS NULL AND status='posted' AND stats_at IS NOT NULL AND {posted} >= ?" + sub +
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
    seen = [(r["views"] if r["views"] is not None else r["reach"], r["engagement"]) for r in items]
    seen = [x for x in seen if x[0] is not None]
    views = [v for v, _ in seen]
    eng = sum(r["engagement"] for r in items)
    return {"n": n, "avg_views": sum(views) / len(views) if views else None, "avg_engagement": eng / n,
            "engagement_rate": sum(e for _, e in seen) / sum(views) if views and sum(views) else None}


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
    # kỳ này = đúng `days` ngày gồm cả hôm nay; kỳ trước = `days` ngày liền trước
    since = (t - timedelta(days=days - 1)).strftime("%Y-%m-%dT00:00")
    prev_since = (t - timedelta(days=2 * days - 1)).strftime("%Y-%m-%dT00:00")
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
    "views": ["views", "video_views", "total_views", "plays", "luot_xem", "tong_luot_xem", "video_view", "so_luot_xem"],
    "reach": ["reach", "tiep_can", "luot_tiep_can", "unique_viewers", "nguoi_xem"],
    "likes": ["likes", "total_likes", "luot_thich", "thich", "so_luot_thich", "tong_luot_thich", "reactions", "like"],
    "comments": ["comments", "total_comments", "binh_luan", "luot_binh_luan", "comment"],
    "shares": ["shares", "total_shares", "chia_se", "luot_chia_se", "share"],
    "saves": ["saves", "saved", "favorites", "add_to_favorites", "total_favorites", "luu", "luot_luu", "yeu_thich"],
    "format": ["format", "dinh_dang", "loai", "loai_bai", "type", "post_type"],
}
METRIC_VI = {"likes": "thích", "comments": "bình luận", "shares": "chia sẻ", "saves": "lưu"}
_FORMAT_WORDS = {"video_ngan": ["reel", "reels", "short", "video_ngan", "tiktok"], "carousel": ["carousel", "album", "photo_mode", "anh_cuon"],
                 "live": ["live"], "story": ["story", "stories"], "anh": ["anh", "photo", "image"], "video": ["video"],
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
    if k == "tin":
        return "story"
    for f, words in _FORMAT_WORDS.items():
        if any((w in k.split("_")) if len(w) <= 4 else (w in k) for w in words):
            return f
    return None


def _num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return _fin(v)
    s = str(v).strip().replace(" ", "").replace(" ", "")
    if not s or s in ("-", "--"):
        return None
    m = re.fullmatch(r"([\d.,]+)\s*(k|n|nghìn|ngàn|m|tr|triệu|b|tỷ)?", s.lower())
    if not m:
        return None
    n, mul = m.group(1), {"k": 1e3, "n": 1e3, "nghìn": 1e3, "ngàn": 1e3, "m": 1e6, "tr": 1e6, "triệu": 1e6, "b": 1e9, "tỷ": 1e9}.get(m.group(2) or "", 1)
    if mul == 1 and not n.startswith("0") and re.fullmatch(r"\d{1,3}([.,]\d{3})+", n):     # 12.345 / 12,345 = hàng nghìn
        n = re.sub(r"[.,]", "", n)
    elif re.fullmatch(r"\d{1,3}(,\d{3})+\.\d+", n):      # 1,234.5
        n = n.replace(",", "")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+,\d+", n):      # 1.234,5
        n = n.replace(".", "").replace(",", ".")
    else:
        n = n.replace(",", ".")
    try:
        return float(n) * mul
    except ValueError:
        return None


def day_first(values):
    """Ngày dạng a/b/2026 trong CẢ cột: có số > 12 ở vị trí nào thì biết đó là ngày. Không rõ => kiểu Việt Nam."""
    for v in values:
        m = re.match(r"\s*(\d{1,2})[/-](\d{1,2})[/-]\d{4}", str(v or ""))
        if m and int(m.group(2)) > 12:
            return False
        if m and int(m.group(1)) > 12:
            return True
    return True


def _date(v, dayfirst=True):
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%dT%H:%M")
    if isinstance(v, date):
        return v.isoformat() + "T00:00"
    s = str(v).strip()
    vn = ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y", "%d-%m-%Y")
    us = ("%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y", "%m-%d-%Y")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", *((*vn, *us) if dayfirst else (*us, *vn)),
                "%Y/%m/%d", "%b %d, %Y", "%d %b %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%dT%H:%M")
        except ValueError:
            pass
    m = re.fullmatch(r"(\d{1,2}) (?:tháng|thg) (\d{1,2})(?:,? (?:năm )?(\d{4}))?", s, re.I)
    d = (int(m.group(1)), int(m.group(2)), m.group(3)) if m else None
    if not d:                                       # "Dec 25" / "December 25" (TikTok Studio không ghi năm)
        for fmt in ("%b %d %Y", "%B %d %Y"):
            try:
                x = datetime.strptime(s + " 2024", fmt)
                d = (x.day, x.month, None)
                break
            except ValueError:
                pass
    if d:
        today = datetime.now(VN).date()
        try:
            r = date(int(d[2] or today.year), d[1], d[0])
            if not d[2] and r > today:
                r = r.replace(year=today.year - 1)
            return r.isoformat() + "T00:00"
        except ValueError:
            return None
    return to_vn(s)


def decode_text(raw):
    """Bytes của file CSV -> chữ. Nhận UTF-8 và UTF-16 (Excel "Unicode Text"), có hoặc không có dấu BOM."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    head = raw[:2000]
    if head.count(0) > len(head) // 5:              # không có BOM: chữ Latin trong UTF-16 cứ 2 byte có 1 byte 0
        return raw.decode("utf-16-be" if head[0::2].count(0) > head[1::2].count(0) else "utf-16-le", errors="replace")
    return raw.decode("utf-8-sig", errors="replace")


def over_views(p):
    """Các chỉ số lớn hơn lượt xem (vô lý, thường do nhầm cột hoặc đọc nhầm bài)."""
    v = p.get("views")
    return [m for m in ("likes", "comments", "shares", "saves") if v and p.get(m) is not None and p[m] > v]


def csv_rows(text):
    """Chỉ đoán dấu phân cách từ dòng tiêu đề (Sniffer hay đoán sai luật dấu nháy, làm lệch cột)."""
    head = next((ln for ln in text.splitlines() if ln.strip()), "")
    head = re.sub(r'"[^"]*"', "", head)
    delim = max(",;\t", key=head.count)
    return [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any(c.strip() for c in r)]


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
        try:
            data = csv_rows(decode_text(raw))
        except csv.Error as e:
            raise ValueError(f"File không phải CSV hợp lệ: {e}")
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
    saved, skipped, no_date, odd = 0, 0, 0, []
    dayfirst = day_first(r[col["published_at"]] for r in data if "published_at" in col and col["published_at"] < len(r))
    limit = (datetime.now(VN) + timedelta(days=1)).strftime("%Y-%m-%d")
    for r in data:
        get = lambda f: r[col[f]] if f in col and col[f] < len(r) else None
        p = {m: _num(get(m)) for m in METRICS}
        if all(v is None for v in p.values()):
            skipped += 1
            continue
        p["url"] = str(get("url") or "").strip() or None
        p["title"] = str(get("title") or "").strip() or None
        p["published_at"] = _date(get("published_at"), dayfirst)
        if p["published_at"] and p["published_at"] >= limit:      # ngày ở tương lai = đọc sai
            p["published_at"] = None
        p["format"] = _guess_format(get("format")) or default_format
        p["ext_id"] = str(get("ext_id") or "").strip() or _norm_url(p["url"]) or \
            "f:" + hashlib.md5(f"{p['published_at']}|{p['title']}".encode()).hexdigest()[:16]
        bad = over_views(p)
        if bad:                         # giống lúc đọc bằng trình duyệt: bỏ số vô lý, báo lại cho người nhập
            odd.append(f"{(p['title'] or p['url'] or p['ext_id'])[:60]}: " +
                       ", ".join(f"{METRIC_VI[m]} {p[m]:g}" for m in bad) + f" > lượt xem {p['views']:g}")
            for m in bad:
                p[m] = None
        pid = upsert(account_key, brand_id, platform, p, "csv")
        if pid:
            saved += 1
            if not p["published_at"] and not (one("SELECT published_at FROM posts WHERE id=?", (pid,)) or {}).get("published_at"):
                no_date += 1
    used = {f: header[i] for f, i in col.items()}
    ignored = [h for i, h in enumerate(header) if i not in col.values() and h]
    warns = []
    if no_date:
        warns.append(f"{no_date} bài không đọc được ngày đăng nên chưa hiện trong bảng (kiểm tra cột ngày)")
    if odd:
        warns.append(f"{len(odd)} bài có số lớn hơn lượt xem nên đã bỏ các số đó, kiểm tra lại file: " + "; ".join(odd[:5])
                     + (f"; và {len(odd) - 5} bài khác" if len(odd) > 5 else ""))
    log("INFO", f"Import số liệu từng bài cho {account_key}: {saved} bài, bỏ qua {skipped} dòng")
    return {"saved": saved, "skipped": skipped, "columns": used, "ignored": ignored, "no_date": no_date,
            "rejected": odd, "warning": ". ".join(warns) or None}
