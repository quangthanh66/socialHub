"""Kết nối kênh OAuth (chỉ đọc số liệu & insight sâu): Meta (Facebook/Instagram), YouTube, TikTok.

- Không bao giờ nhận mật khẩu mạng xã hội; người dùng đăng nhập trực tiếp trên trang của nền tảng.
- Access token & refresh token được mã hóa bằng app.vault (Fernet/AES) trước khi lưu SQLite.
- Đồng bộ số liệu kênh vào bảng `stats` và bài đã đăng gần đây vào bảng `posts` (tự nối với bài trong Lịch).
"""
import os
import re
import secrets
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx

from . import posts as posts_mod
from . import vault
from .config import META_GRAPH_VERSION
from .db import execute, log, now_iso, one, query, save_stat, tx

SUPPORTED = ("facebook", "instagram", "youtube", "tiktok")

SCHEMA = """
CREATE TABLE IF NOT EXISTS oauth_connections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL,
    brand_id TEXT NOT NULL,
    platform TEXT NOT NULL,                  -- facebook|instagram|youtube|tiktok
    account_name TEXT,
    external_id TEXT,
    access_token_enc TEXT NOT NULL,
    refresh_token_enc TEXT,
    scopes TEXT,
    expires_at TEXT,
    status TEXT NOT NULL DEFAULT 'connected', -- connected|expired|error
    last_sync_at TEXT,
    last_error TEXT,
    connected_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(brand_id, platform)
);
CREATE INDEX IF NOT EXISTS idx_oauth_ws ON oauth_connections(workspace_id, brand_id);
"""

_schema_done = False
_states = {}  # state -> {workspace_id, brand_id, platform, user_id, actor, redirect_uri, exp}


def ensure_schema():
    global _schema_done
    if _schema_done:
        return
    with tx() as c:
        c.executescript(SCHEMA)
    _schema_done = True


class OAuthError(Exception):
    pass


# ---------- cấu hình ứng dụng OAuth (.env) ----------

def _meta_cfg():
    return os.getenv("META_APP_ID", "").strip(), os.getenv("META_APP_SECRET", "").strip()


def _google_cfg():
    return os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip(), os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()


def _tiktok_cfg():
    return os.getenv("TIKTOK_CLIENT_KEY", "").strip(), os.getenv("TIKTOK_CLIENT_SECRET", "").strip()


def provider_configured(platform):
    if platform in ("facebook", "instagram"):
        cid, sec = _meta_cfg()
        return bool(cid and sec)
    if platform == "youtube":
        cid, sec = _google_cfg()
        return bool(cid and sec)
    if platform == "tiktok":
        cid, sec = _tiktok_cfg()
        return bool(cid and sec)
    return False


def providers_status():
    return {p: provider_configured(p) for p in SUPPORTED}


# ---------- state chống CSRF ----------

def _clean_states():
    now = time.time()
    for k in [k for k, v in _states.items() if v["exp"] < now]:
        _states.pop(k, None)


def create_state(workspace_id, brand_id, platform, user_id, actor, redirect_uri):
    _clean_states()
    st = secrets.token_urlsafe(24)
    _states[st] = {
        "workspace_id": workspace_id,
        "brand_id": brand_id,
        "platform": platform,
        "user_id": user_id,
        "actor": actor,
        "redirect_uri": redirect_uri,
        "exp": time.time() + 900,
    }
    return st


def pop_state(state):
    _clean_states()
    info = _states.pop(state or "", None)
    if not info or info["exp"] < time.time():
        raise OAuthError("Phiên kết nối đã hết hạn hoặc không hợp lệ. Vui lòng bấm Kết nối kênh lại.")
    return info


# ---------- URL ủy quyền ----------

def build_auth_url(platform, state, redirect_uri):
    if platform not in SUPPORTED:
        raise OAuthError(f"Nền tảng không hỗ trợ OAuth: {platform}")
    if not provider_configured(platform):
        env_hint = {
            "facebook": "META_APP_ID, META_APP_SECRET",
            "instagram": "META_APP_ID, META_APP_SECRET",
            "youtube": "GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET",
            "tiktok": "TIKTOK_CLIENT_KEY, TIKTOK_CLIENT_SECRET",
        }[platform]
        raise OAuthError(f"Máy chủ chưa cấu hình OAuth cho {platform} (thiếu {env_hint} trong .env).")

    if platform in ("facebook", "instagram"):
        cid, _ = _meta_cfg()
        scopes = "pages_show_list,pages_read_engagement,read_insights"
        if platform == "instagram":
            scopes += ",instagram_basic,instagram_manage_insights"
        qs = urlencode({"client_id": cid, "redirect_uri": redirect_uri, "state": state, "scope": scopes, "response_type": "code"})
        return f"https://www.facebook.com/{META_GRAPH_VERSION}/dialog/oauth?{qs}"

    if platform == "youtube":
        cid, _ = _google_cfg()
        scopes = "https://www.googleapis.com/auth/youtube.readonly https://www.googleapis.com/auth/yt-analytics.readonly"
        qs = urlencode({
            "client_id": cid, "redirect_uri": redirect_uri, "state": state, "scope": scopes,
            "response_type": "code", "access_type": "offline", "prompt": "consent",
        })
        return f"https://accounts.google.com/o/oauth2/v2/auth?{qs}"

    if platform == "tiktok":
        cid, _ = _tiktok_cfg()
        qs = urlencode({
            "client_key": cid, "redirect_uri": redirect_uri, "state": state,
            "scope": "user.info.basic,user.info.stats,video.list", "response_type": "code",
        })
        return f"https://www.tiktok.com/v2/auth/authorize/?{qs}"


# ---------- đổi code lấy token & lưu mã hóa ----------

def _iso_after(seconds):
    if not seconds:
        return None
    return (datetime.now(timezone.utc) + timedelta(seconds=int(seconds))).replace(microsecond=0).isoformat()


def save_connection(workspace_id, brand_id, platform, account_name, external_id, access_token,
                    refresh_token=None, scopes="", expires_in=None, connected_by=""):
    """Lưu kết nối OAuth với token đã mã hóa Fernet."""
    ensure_schema()
    now = now_iso()
    at_enc = vault.encrypt(access_token)
    rt_enc = vault.encrypt(refresh_token) if refresh_token else None
    exp = _iso_after(expires_in) if expires_in else None
    old = one("SELECT id FROM oauth_connections WHERE brand_id=? AND platform=?", (brand_id, platform))
    if old:
        execute(
            "UPDATE oauth_connections SET workspace_id=?, account_name=?, external_id=?, access_token_enc=?, "
            "refresh_token_enc=COALESCE(?, refresh_token_enc), scopes=?, expires_at=?, status='connected', "
            "last_error=NULL, connected_by=?, updated_at=? WHERE id=?",
            (workspace_id, account_name, external_id, at_enc, rt_enc, scopes, exp, connected_by, now, old["id"]),
        )
        cid = old["id"]
    else:
        cid = execute(
            "INSERT INTO oauth_connections(workspace_id, brand_id, platform, account_name, external_id, access_token_enc, "
            "refresh_token_enc, scopes, expires_at, status, connected_by, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,'connected',?,?,?)",
            (workspace_id, brand_id, platform, account_name, external_id, at_enc, rt_enc, scopes, exp, connected_by, now, now),
        )
    log("INFO", f"OAuth kết nối {platform} cho dự án {brand_id} ({account_name or external_id})")
    return one("SELECT * FROM oauth_connections WHERE id=?", (cid,))


def exchange_code(platform, code, redirect_uri):
    """Đổi authorization code lấy (account_name, external_id, access_token, refresh_token, scopes, expires_in)."""
    if platform in ("facebook", "instagram"):
        cid, sec = _meta_cfg()
        g = f"https://graph.facebook.com/{META_GRAPH_VERSION}"
        r = httpx.get(f"{g}/oauth/access_token", params={"client_id": cid, "client_secret": sec, "redirect_uri": redirect_uri, "code": code}, timeout=30)
        if r.status_code >= 400:
            raise OAuthError(f"Meta từ chối mã ủy quyền: {r.text[:200]}")
        tok = r.json().get("access_token")
        # Nâng lên long-lived token (~60 ngày)
        r2 = httpx.get(f"{g}/oauth/access_token", params={"grant_type": "fb_exchange_token", "client_id": cid, "client_secret": sec, "fb_exchange_token": tok}, timeout=30)
        if r2.status_code == 200 and r2.json().get("access_token"):
            tok = r2.json()["access_token"]
            exp_in = r2.json().get("expires_in", 5184000)
        else:
            exp_in = r.json().get("expires_in", 3600)
        pgs = httpx.get(f"{g}/me/accounts", params={"access_token": tok, "fields": "id,name,access_token,instagram_business_account{id,username}"}, timeout=30).json().get("data") or []
        if not pgs:
            raise OAuthError("Tài khoản Facebook này chưa quản lý Trang (Page) nào.")
        if platform == "instagram":
            for p in pgs:
                ig = p.get("instagram_business_account")
                if ig and ig.get("id"):
                    return ig.get("username") or p.get("name"), ig["id"], p.get("access_token") or tok, None, "instagram_basic,instagram_manage_insights", exp_in
            raise OAuthError("Không tìm thấy tài khoản Instagram Business gắn với Trang Facebook.")
        p0 = pgs[0]
        return p0.get("name") or p0["id"], p0["id"], p0.get("access_token") or tok, None, "pages_read_engagement,read_insights", exp_in

    if platform == "youtube":
        cid, sec = _google_cfg()
        r = httpx.post("https://oauth2.googleapis.com/token", data={
            "client_id": cid, "client_secret": sec, "code": code, "redirect_uri": redirect_uri, "grant_type": "authorization_code",
        }, timeout=30)
        if r.status_code >= 400:
            raise OAuthError(f"Google từ chối mã ủy quyền: {r.text[:200]}")
        d = r.json()
        tok, rtok, exp_in = d.get("access_token"), d.get("refresh_token"), d.get("expires_in", 3600)
        ch = httpx.get("https://www.googleapis.com/youtube/v3/channels",
                       params={"part": "snippet", "mine": "true"}, headers={"Authorization": f"Bearer {tok}"}, timeout=30).json()
        items = ch.get("items") or []
        if not items:
            raise OAuthError("Tài khoản Google này chưa có kênh YouTube.")
        return items[0]["snippet"].get("title", ""), items[0]["id"], tok, rtok, "youtube.readonly", exp_in

    if platform == "tiktok":
        cid, sec = _tiktok_cfg()
        r = httpx.post("https://open.tiktokapis.com/v2/oauth/token/", data={
            "client_key": cid, "client_secret": sec, "code": code, "grant_type": "authorization_code", "redirect_uri": redirect_uri,
        }, headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
        if r.status_code >= 400:
            raise OAuthError(f"TikTok từ chối mã ủy quyền: {r.text[:200]}")
        d = r.json()
        tok, rtok, exp_in = d.get("access_token"), d.get("refresh_token"), d.get("expires_in", 86400)
        oid = d.get("open_id") or ""
        name = oid
        try:
            u = httpx.get("https://open.tiktokapis.com/v2/user/info/", params={"fields": "display_name,username"},
                          headers={"Authorization": f"Bearer {tok}"}, timeout=20).json()
            ud = (u.get("data") or {}).get("user") or {}
            name = ud.get("display_name") or ud.get("username") or oid
        except Exception:
            pass
        return name, oid, tok, rtok, "user.info.stats,video.list", exp_in

    raise OAuthError(f"Nền tảng không hỗ trợ: {platform}")


def handle_callback(platform, code, state):
    info = pop_state(state)
    if info["platform"] != platform:
        raise OAuthError("Nền tảng callback không khớp.")
    name, ext_id, at, rt, scopes, exp_in = exchange_code(platform, code, info["redirect_uri"])
    return save_connection(info["workspace_id"], info["brand_id"], platform, name, ext_id, at, rt, scopes, exp_in, info["actor"])


def list_connections(brand_id):
    ensure_schema()
    rows = query(
        "SELECT id, workspace_id, brand_id, platform, account_name, external_id, scopes, expires_at, "
        "status, last_sync_at, last_error, connected_by, created_at, updated_at "
        "FROM oauth_connections WHERE brand_id=? ORDER BY platform",
        (brand_id,),
    )
    return rows


def disconnect(brand_id, platform):
    ensure_schema()
    execute("DELETE FROM oauth_connections WHERE brand_id=? AND platform=?", (brand_id, platform))
    log("INFO", f"Ngắt kết nối OAuth {platform} của dự án {brand_id}")


# ---------- tự làm mới token & đồng bộ số liệu ----------

def _refresh_if_needed(conn_row):
    tok = vault.decrypt(conn_row["access_token_enc"])
    if not tok:
        raise OAuthError("Không giải mã được token OAuth. Vui lòng kết nối lại kênh.")
    exp = conn_row.get("expires_at")
    if not exp or exp > (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat():
        return tok
    rt = vault.decrypt(conn_row["refresh_token_enc"]) if conn_row.get("refresh_token_enc") else None
    if not rt:
        return tok
    plat = conn_row["platform"]
    if plat == "youtube":
        cid, sec = _google_cfg()
        r = httpx.post("https://oauth2.googleapis.com/token", data={
            "client_id": cid, "client_secret": sec, "refresh_token": rt, "grant_type": "refresh_token",
        }, timeout=30)
        if r.status_code == 200 and r.json().get("access_token"):
            d = r.json()
            new_tok = d["access_token"]
            execute("UPDATE oauth_connections SET access_token_enc=?, expires_at=?, status='connected', updated_at=? WHERE id=?",
                    (vault.encrypt(new_tok), _iso_after(d.get("expires_in", 3600)), now_iso(), conn_row["id"]))
            return new_tok
    elif plat == "tiktok":
        cid, sec = _tiktok_cfg()
        r = httpx.post("https://open.tiktokapis.com/v2/oauth/token/", data={
            "client_key": cid, "client_secret": sec, "grant_type": "refresh_token", "refresh_token": rt,
        }, headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
        if r.status_code == 200 and r.json().get("access_token"):
            d = r.json()
            new_tok = d["access_token"]
            execute("UPDATE oauth_connections SET access_token_enc=?, refresh_token_enc=?, expires_at=?, status='connected', updated_at=? WHERE id=?",
                    (vault.encrypt(new_tok), vault.encrypt(d.get("refresh_token") or rt), _iso_after(d.get("expires_in", 86400)), now_iso(), conn_row["id"]))
            return new_tok
    return tok


def _api(resp, plat):
    """Đọc JSON và BÁO LỖI nếu nền tảng trả lỗi (token hết hạn...), không coi như kênh có 0 bài."""
    try:
        d = resp.json()
    except ValueError:
        raise OAuthError(f"{plat} trả về dữ liệu không đọc được (HTTP {resp.status_code})")
    err = d.get("error") if isinstance(d, dict) else None
    code = err.get("code") if isinstance(err, dict) else err
    if resp.status_code >= 400 or (err and code not in (0, "ok")):
        msg = (err.get("message") if isinstance(err, dict) else err) or f"HTTP {resp.status_code}"
        if resp.status_code == 401 or code in (190, 401, "access_token_invalid"):
            msg = f"401 token hết hạn, hãy kết nối lại kênh ({msg})"
        raise OAuthError(str(msg)[:250])
    return d


def _fetch_channel_data(plat, ext_id, tok):
    """Đọc số liệu kênh + bài gần đây từ API chính thức -> (stats_dict, posts_list)."""
    today = datetime.now(posts_mod.VN).date().isoformat()
    stats_out, posts_out = {}, []

    if plat == "facebook":
        g = f"https://graph.facebook.com/{META_GRAPH_VERSION}"
        pg = _api(httpx.get(f"{g}/{ext_id}", params={"fields": "followers_count,fan_count", "access_token": tok}, timeout=30), plat)
        if pg.get("followers_count") is not None:
            stats_out["followers"] = pg["followers_count"]
        elif pg.get("fan_count") is not None:
            stats_out["followers"] = pg["fan_count"]
        feed = _api(httpx.get(
            f"{g}/{ext_id}/posts",
            params={"fields": "id,message,created_time,permalink_url,shares,likes.summary(true),comments.summary(true)", "limit": 25, "access_token": tok},
            timeout=30,
        ), plat).get("data") or []
        for p in feed:
            posts_out.append({
                "ext_id": p["id"], "url": p.get("permalink_url"), "published_at": posts_mod.to_vn(p.get("created_time")),
                "title": (p.get("message") or "")[:200], "format": "chu",
                "likes": ((p.get("likes") or {}).get("summary") or {}).get("total_count"),
                "comments": ((p.get("comments") or {}).get("summary") or {}).get("total_count"),
                "shares": (p.get("shares") or {}).get("count"),
            })

    elif plat == "instagram":
        g = f"https://graph.facebook.com/{META_GRAPH_VERSION}"
        ig = _api(httpx.get(f"{g}/{ext_id}", params={"fields": "followers_count,media_count", "access_token": tok}, timeout=30), plat)
        if ig.get("followers_count") is not None:
            stats_out["followers"] = ig["followers_count"]
        if ig.get("media_count") is not None:
            stats_out["media_count"] = ig["media_count"]
        med = _api(httpx.get(
            f"{g}/{ext_id}/media",
            params={"fields": "id,caption,media_type,media_product_type,permalink,timestamp,like_count,comments_count", "limit": 25, "access_token": tok},
            timeout=30,
        ), plat).get("data") or []
        for m in med:
            mt = (m.get("media_type") or "").upper()
            fmt = "video_ngan" if m.get("media_product_type") == "REELS" else ("carousel" if mt == "CAROUSEL_ALBUM" else ("video" if mt == "VIDEO" else "anh"))
            posts_out.append({
                "ext_id": m["id"], "url": m.get("permalink"), "published_at": posts_mod.to_vn(m.get("timestamp")),
                "title": (m.get("caption") or "")[:200], "format": fmt,
                "likes": m.get("like_count"), "comments": m.get("comments_count"),
            })

    elif plat == "youtube":
        h = {"Authorization": f"Bearer {tok}"}
        ch = _api(httpx.get("https://www.googleapis.com/youtube/v3/channels",
                            params={"part": "statistics,contentDetails", "id": ext_id}, headers=h, timeout=30), plat)
        items = ch.get("items") or []
        if items:
            st = items[0].get("statistics") or {}
            if st.get("subscriberCount") is not None:
                stats_out["followers"] = int(st["subscriberCount"])
            if st.get("viewCount") is not None:
                stats_out["views_total"] = int(st["viewCount"])      # tổng trọn đời, KHÔNG phải lượt xem trong ngày
            if st.get("videoCount") is not None:
                stats_out["media_count"] = int(st["videoCount"])
            uploads = ((items[0].get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads")
            if uploads:
                pl = _api(httpx.get("https://www.googleapis.com/youtube/v3/playlistItems",
                                    params={"part": "contentDetails", "playlistId": uploads, "maxResults": 25}, headers=h, timeout=30), plat)
                vids = [x["contentDetails"]["videoId"] for x in (pl.get("items") or []) if (x.get("contentDetails") or {}).get("videoId")]
                if vids:
                    vr = _api(httpx.get("https://www.googleapis.com/youtube/v3/videos",
                                        params={"part": "snippet,statistics,contentDetails", "id": ",".join(vids)}, headers=h, timeout=30), plat)
                    for v in vr.get("items") or []:
                        sn, vst = v.get("snippet") or {}, v.get("statistics") or {}
                        dur = (v.get("contentDetails") or {}).get("duration") or ""
                        # ISO 8601 duration: nếu <= 60s coi là video_ngan (Shorts)
                        m = re.fullmatch(r"PT(?:(\d+)M)?(?:(\d+)S)?", dur)
                        secs = (int(m.group(1) or 0) * 60 + int(m.group(2) or 0)) if m else 999
                        posts_out.append({
                            "ext_id": v["id"], "url": f"https://www.youtube.com/watch?v={v['id']}",
                            "published_at": posts_mod.to_vn(sn.get("publishedAt")),
                            "title": (sn.get("title") or "")[:200], "format": "video_ngan" if secs <= 60 else "video",
                            "views": int(vst["viewCount"]) if vst.get("viewCount") is not None else None,
                            "likes": int(vst["likeCount"]) if vst.get("likeCount") is not None else None,
                            "comments": int(vst["commentCount"]) if vst.get("commentCount") is not None else None,
                        })

    elif plat == "tiktok":
        h = {"Authorization": f"Bearer {tok}"}
        u = _api(httpx.get("https://open.tiktokapis.com/v2/user/info/",
                           params={"fields": "follower_count,likes_count,video_count"}, headers=h, timeout=30), plat)
        ud = (u.get("data") or {}).get("user") or {}
        if ud.get("follower_count") is not None:
            stats_out["followers"] = ud["follower_count"]
        if ud.get("likes_count") is not None:
            stats_out["likes_total"] = ud["likes_count"]               # tổng trọn đời
        if ud.get("video_count") is not None:
            stats_out["media_count"] = ud["video_count"]
        vl = _api(httpx.post("https://open.tiktokapis.com/v2/video/list/",
                        params={"fields": "id,title,share_url,create_time,view_count,like_count,comment_count,share_count"},
                        json={"max_count": 20}, headers={**h, "Content-Type": "application/json"}, timeout=30), plat)
        for v in (vl.get("data") or {}).get("videos") or []:
            posts_out.append({
                "ext_id": str(v["id"]), "url": v.get("share_url"),
                "published_at": posts_mod.to_vn(v.get("create_time")),
                "title": (v.get("title") or "")[:200], "format": "video_ngan",
                "views": v.get("view_count"), "likes": v.get("like_count"),
                "comments": v.get("comment_count"), "shares": v.get("share_count"),
            })

    return today, stats_out, posts_out


def sync_connection(brand_id, platform):
    """Đồng bộ số liệu kênh & bài đã đăng từ 1 kết nối OAuth."""
    ensure_schema()
    c = one("SELECT * FROM oauth_connections WHERE brand_id=? AND platform=?", (brand_id, platform))
    if not c:
        raise OAuthError(f"Kênh {platform} chưa được kết nối OAuth.")
    try:
        tok = _refresh_if_needed(c)
        today, stats_out, posts_out = _fetch_channel_data(platform, c["external_id"], tok)
        key = f"{brand_id}:{platform}"
        for m, val in stats_out.items():
            if val is not None:
                save_stat(key, today, m, val, "api")
        n_posts = 0
        for p in posts_out:
            if posts_mod.upsert(key, brand_id, platform, p, "api"):
                n_posts += 1
        execute(
            "UPDATE oauth_connections SET status='connected', last_sync_at=?, last_error=NULL, updated_at=? WHERE id=?",
            (now_iso(), now_iso(), c["id"]),
        )
        return {"platform": platform, "stats": stats_out, "posts_synced": n_posts}
    except Exception as e:  # noqa: BLE001
        err = str(e)[:300]
        st = "expired" if ("401" in err or "expired" in err.lower() or "invalid" in err.lower()) else "error"
        execute("UPDATE oauth_connections SET status=?, last_error=?, updated_at=? WHERE id=?", (st, err, now_iso(), c["id"]))
        raise OAuthError(f"Đồng bộ {platform} lỗi: {err}")


def sync_all():
    """Chạy định kỳ: đồng bộ mọi kết nối OAuth đang hoạt động."""
    ensure_schema()
    ok, fail = 0, 0
    for c in query("SELECT brand_id, platform FROM oauth_connections WHERE status IN ('connected', 'error')"):    # 'error' = lỗi tạm (mạng...), thử lại
        try:
            sync_connection(c["brand_id"], c["platform"])
            ok += 1
        except Exception as e:  # noqa: BLE001
            fail += 1
            log("WARNING", f"OAuth sync_all {c['brand_id']}:{c['platform']}: {e}")
    return {"ok": ok, "fail": fail}
