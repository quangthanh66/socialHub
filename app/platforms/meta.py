"""Facebook Page + Instagram (Business): CHỈ ĐỌC số liệu qua Meta Graph API.

Quyền cần (đều là quyền đọc; dùng cho Page của chính bạn thì quyền mức Standard là đủ):
  pages_show_list, pages_read_engagement, read_insights,
  instagram_basic, instagram_manage_insights
Không khai báo page_token => tài khoản chuyển sang nhập số liệu tay / qua Claude.
"""
import httpx

from ..config import META_GRAPH_VERSION
from .base import Adapter, PlatformError

GRAPH = f"https://graph.facebook.com/{META_GRAPH_VERSION}"


class _Graph:
    def __init__(self, token):
        self.token = token
        self.http = httpx.Client(timeout=60)

    def get(self, path, **params):
        params["access_token"] = self.token
        r = self.http.get(f"{GRAPH}/{path}", params=params)
        try:
            data = r.json()
        except Exception:
            raise PlatformError(f"Graph API {r.status_code}: {r.text[:300]}")
        if r.status_code >= 400 or "error" in data:
            err = data.get("error", {})
            e = PlatformError(f"Graph API: {err.get('message', r.text[:300])} (code {err.get('code')})")
            e.code = err.get("code")
            raise e
        return data


class FacebookAdapter(Adapter):
    platform = "facebook"

    @property
    def uses_api(self):
        return bool(self.cfg.get("page_token") and self.cfg.get("page_id"))

    def fetch_stats(self):
        g, page_id = _Graph(self.cfg["page_token"]), str(self.cfg["page_id"])
        d = g.get(page_id, fields="followers_count,fan_count")
        stats = {"followers": d.get("followers_count") or d.get("fan_count") or 0}
        # Meta hay đổi/khai tử metric Insights, nên lỗi thì bỏ qua
        for metric in self.cfg.get("insight_metrics", ["page_post_engagements", "page_views_total"]):
            try:
                vals = g.get(f"{page_id}/insights", metric=metric, period="day")["data"][0]["values"]
                if vals:
                    stats[metric] = vals[-1]["value"]
            except Exception:
                pass
        return stats


class InstagramAdapter(Adapter):
    platform = "instagram"

    @property
    def uses_api(self):
        return bool(self.cfg.get("page_token") and self.cfg.get("ig_user_id"))

    def fetch_stats(self):
        g, ig_id = _Graph(self.cfg["page_token"]), str(self.cfg["ig_user_id"])
        d = g.get(ig_id, fields="followers_count,media_count")
        stats = {"followers": d.get("followers_count", 0), "media_count": d.get("media_count", 0)}
        try:
            vals = g.get(f"{ig_id}/insights", metric="reach", period="day")["data"][0].get("values", [])
            if vals:
                stats["reach"] = vals[-1]["value"]
        except Exception:
            pass
        return stats


# ---------------------------------------------------------------- số liệu từng bài (chỉ đọc)
# Meta hay đổi tên chỉ số insights => thử lần lượt, nhớ chỉ số nào dùng được cho từng kênh.

def _insight_values(g, obj_id, candidates, memo_key):
    """candidates: {tên chỉ số của hub: [tên chỉ số Meta, ...]}. Trả {views: 123, ...}."""
    from ..db import kv_get, kv_set
    memo = kv_get(memo_key) or {}
    out, unsure = {}, False
    for field, names in candidates.items():
        for name in ([memo[field]] if memo.get(field) else []) + [n for n in names if n != memo.get(field)]:
            if name == "-":
                break
            try:
                data = g.get(f"{obj_id}/insights", metric=name).get("data") or []
                v = data[0]["values"][0]["value"] if data and data[0].get("values") else (data[0].get("total_value", {}).get("value") if data else None)
                if isinstance(v, (int, float)):
                    out[field] = v
                    if memo.get(field) != name:
                        memo[field] = name
                        kv_set(memo_key, memo)
                    break
            except PlatformError as e:
                if e.code != 100:          # 100 = chỉ số không tồn tại; còn lại (giới hạn lượt gọi, token...) là lỗi tạm
                    unsure = True
                continue
            except httpx.HTTPError:
                unsure = True
                continue
        else:
            if field not in memo and not unsure:          # không chỉ số nào dùng được: thôi không thử nữa
                memo[field] = "-"
                kv_set(memo_key, memo)
    return out


def _pages(g, path, since_iso, ts_field, max_pages=6, **params):
    d = g.get(path, **params)
    for _ in range(max_pages):
        items = d.get("data") or []
        for it in items:
            yield it
        nxt = (d.get("paging") or {}).get("next")
        if not nxt or not items or (it.get(ts_field) or "")[:10] < since_iso:
            return
        r = g.http.get(nxt)
        d = r.json()
        if "error" in d:
            return


def _fresh(post_ts, days=14):
    from datetime import datetime, timedelta, timezone
    try:
        s = post_ts.replace("Z", "+00:00")
        s = s[:-2] + ":" + s[-2:] if s[-5] in "+-" and ":" not in s[-5:] else s
        return datetime.fromisoformat(s) > datetime.now(timezone.utc) - timedelta(days=days)
    except Exception:
        return True


def _need_insights(account_key, ext_id, ts):
    """Bài mới (< 14 ngày) cập nhật lại; bài cũ chỉ lấy insights 1 lần."""
    from ..db import one
    if _fresh(ts):
        return True
    r = one("SELECT views, reach FROM posts WHERE account_key=? AND ext_id=?", (account_key, ext_id))
    return not r or (r["views"] is None and r["reach"] is None)


def _fb_format(it):
    url = it.get("permalink_url") or ""
    att = ((it.get("attachments") or {}).get("data") or [{}])[0]
    mt, tp = (att.get("media_type") or "").lower(), (att.get("type") or "").lower()
    if "/reel/" in url or "reel" in tp:
        return "video_ngan"
    if "live" in tp or (it.get("status_type") or "") == "added_live_video":
        return "live"
    if mt == "album" or "album" in tp:
        return "carousel"
    if mt == "video" or "video" in tp:
        return "video"
    if mt == "photo" or "photo" in tp:
        return "anh"
    if mt == "link" or tp in ("share", "link"):
        return "link"
    return "chu" if not att else "khac"


def _fb_fetch_posts(self, since):
    from .. import posts as P
    g, page_id = _Graph(self.cfg["page_token"]), str(self.cfg["page_id"])
    fields = ("id,message,created_time,permalink_url,status_type,attachments{media_type,type},shares,"
              "reactions.summary(total_count).limit(0),comments.summary(total_count).limit(0)")
    out = []
    for it in _pages(g, f"{page_id}/posts", since.isoformat(), "created_time", fields=fields, limit=50,
                     since=since.isoformat()):
        if (it.get("created_time") or "")[:10] < since.isoformat():
            break
        p = {"ext_id": it["id"], "url": it.get("permalink_url"), "published_at": P.to_vn(it.get("created_time")),
             "title": (it.get("message") or "")[:200], "format": _fb_format(it),
             "likes": ((it.get("reactions") or {}).get("summary") or {}).get("total_count"),
             "comments": ((it.get("comments") or {}).get("summary") or {}).get("total_count"),
             "shares": (it.get("shares") or {}).get("count", 0)}
        if _need_insights(self.account_key, it["id"], it.get("created_time") or ""):
            p.update(_insight_values(g, it["id"], {
                "views": ["post_media_view", "post_video_views", "post_impressions"],
                "reach": ["post_total_media_view_unique", "post_impressions_unique"]},
                f"meta_post_metrics:{self.account_key}"))
        out.append(p)
    return out


def _ig_format(it):
    mt, pt = it.get("media_type", ""), it.get("media_product_type", "")
    if pt == "REELS":
        return "video_ngan"
    if pt == "STORY":
        return "story"
    return {"CAROUSEL_ALBUM": "carousel", "IMAGE": "anh", "VIDEO": "video"}.get(mt, "khac")


def _ig_fetch_posts(self, since):
    from .. import posts as P
    g, ig_id = _Graph(self.cfg["page_token"]), str(self.cfg["ig_user_id"])
    out = []
    for it in _pages(g, f"{ig_id}/media", since.isoformat(), "timestamp", limit=50,
                     fields="id,caption,media_type,media_product_type,timestamp,permalink,like_count,comments_count"):
        if (it.get("timestamp") or "")[:10] < since.isoformat():
            break
        p = {"ext_id": it["id"], "url": it.get("permalink"), "published_at": P.to_vn(it.get("timestamp")),
             "title": (it.get("caption") or "")[:200], "format": _ig_format(it),
             "likes": it.get("like_count"), "comments": it.get("comments_count")}
        if _need_insights(self.account_key, it["id"], it.get("timestamp") or ""):
            p.update(_insight_values(g, it["id"], {"views": ["views", "plays", "impressions"], "reach": ["reach"],
                                                   "saves": ["saved"], "shares": ["shares"]},
                                     f"meta_post_metrics:{self.account_key}"))
        out.append(p)
    return out


FacebookAdapter.fetch_posts = _fb_fetch_posts
InstagramAdapter.fetch_posts = _ig_fetch_posts
