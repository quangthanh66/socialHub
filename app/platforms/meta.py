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
            raise PlatformError(f"Graph API: {err.get('message', r.text[:300])} (code {err.get('code')})")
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
