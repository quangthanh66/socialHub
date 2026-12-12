"""Facebook Page + Instagram (Business) qua Meta Graph API.

Cần: Page access token dài hạn với các quyền
  pages_manage_posts, pages_read_engagement, pages_manage_engagement,
  pages_messaging, read_insights,
  instagram_basic, instagram_content_publish, instagram_manage_comments,
  instagram_manage_messages, instagram_manage_insights
"""
import mimetypes
import time
from pathlib import Path

import httpx

from ..config import META_GRAPH_VERSION
from .base import Adapter, PlatformError, is_video

GRAPH = f"https://graph.facebook.com/{META_GRAPH_VERSION}"


class _Graph:
    def __init__(self, token):
        self.token = token
        self.http = httpx.Client(timeout=120)

    def _check(self, r):
        try:
            data = r.json()
        except Exception:
            raise PlatformError(f"Graph API {r.status_code}: {r.text[:300]}")
        if r.status_code >= 400 or "error" in data:
            err = data.get("error", {})
            raise PlatformError(f"Graph API: {err.get('message', r.text[:300])} (code {err.get('code')})")
        return data

    def get(self, path, **params):
        params["access_token"] = self.token
        return self._check(self.http.get(f"{GRAPH}/{path}", params=params))

    def post(self, path, data=None, json=None, files=None):
        params = {"access_token": self.token}
        return self._check(self.http.post(f"{GRAPH}/{path}", params=params, data=data, json=json, files=files))


def _page_conversations(graph, page_id, own_id, platform):
    """Tin nhắn mới nhất của mỗi hội thoại, nếu do khách gửi (tức chưa được trả lời)."""
    data = graph.get(f"{page_id}/conversations", platform=platform, limit=25,
                     fields="id,updated_time,messages.limit(1){id,message,from,created_time}")
    items = []
    for conv in data.get("data", []):
        msgs = (conv.get("messages") or {}).get("data", [])
        if not msgs:
            continue
        m = msgs[0]
        frm = m.get("from") or {}
        if str(frm.get("id")) == str(own_id) or not m.get("message"):
            continue
        items.append({
            "external_id": m["id"],
            "thread_id": conv["id"],
            "author": frm.get("name") or frm.get("username") or "",
            "author_id": frm.get("id"),
            "text": m.get("message", ""),
            "created_at": m.get("created_time"),
        })
    return items


def _send_page_message(graph, page_id, recipient_id, text):
    graph.post(f"{page_id}/messages", json={
        "recipient": {"id": recipient_id},
        "messaging_type": "RESPONSE",
        "message": {"text": text},
    })


class FacebookAdapter(Adapter):
    platform = "facebook"
    can_comments = True
    can_messages = True

    def __init__(self, brand, cfg):
        super().__init__(brand, cfg)
        self.page_id = str(cfg["page_id"])
        self.g = _Graph(cfg["page_token"])

    def publish(self, post):
        caption = post["caption"]
        path, url = post.get("media_path"), post.get("media_url")
        if path:
            p = Path(path)
            mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            with open(p, "rb") as f:
                if is_video(post):
                    d = self.g.post(f"{self.page_id}/videos", data={"description": caption},
                                    files={"source": (p.name, f, mime)})
                else:
                    d = self.g.post(f"{self.page_id}/photos", data={"caption": caption},
                                    files={"source": (p.name, f, mime)})
            return d.get("post_id") or d.get("id")
        if url:
            if is_video(post):
                d = self.g.post(f"{self.page_id}/videos", data={"file_url": url, "description": caption})
            else:
                d = self.g.post(f"{self.page_id}/photos", data={"url": url, "caption": caption})
            return d.get("post_id") or d.get("id")
        d = self.g.post(f"{self.page_id}/feed", data={"message": caption})
        return d.get("id")

    def fetch_comments(self):
        data = self.g.get(f"{self.page_id}/posts", limit=10,
                          fields="id,comments.limit(25).order(reverse_chronological){id,message,from,created_time}")
        items = []
        for post in data.get("data", []):
            for c in (post.get("comments") or {}).get("data", []):
                frm = c.get("from") or {}
                if str(frm.get("id")) == self.page_id or not c.get("message"):
                    continue
                items.append({
                    "external_id": c["id"], "thread_id": post["id"],
                    "author": frm.get("name", ""), "author_id": frm.get("id"),
                    "text": c["message"], "created_at": c.get("created_time"),
                })
        return items

    def reply_comment(self, item, text):
        self.g.post(f"{item['external_id']}/comments", data={"message": text})

    def fetch_messages(self):
        return _page_conversations(self.g, self.page_id, self.page_id, "messenger")

    def send_message(self, item, text):
        _send_page_message(self.g, self.page_id, item["author_id"], text)

    def fetch_stats(self):
        stats = {}
        d = self.g.get(self.page_id, fields="followers_count,fan_count")
        stats["followers"] = d.get("followers_count") or d.get("fan_count") or 0
        # Insights: Meta hay đổi/khai tử metric, nên lỗi thì bỏ qua
        for metric in self.cfg.get("insight_metrics", ["page_post_engagements", "page_views_total"]):
            try:
                ins = self.g.get(f"{self.page_id}/insights", metric=metric, period="day")
                vals = ins["data"][0]["values"]
                stats[metric] = vals[-1]["value"] if vals else 0
            except Exception:
                pass
        return stats


class InstagramAdapter(Adapter):
    platform = "instagram"
    can_comments = True
    can_messages = True

    def __init__(self, brand, cfg):
        super().__init__(brand, cfg)
        self.ig_id = str(cfg["ig_user_id"])
        self.page_id = str(cfg.get("page_id", ""))
        self.g = _Graph(cfg["page_token"])
        self._username = None

    @property
    def username(self):
        if self._username is None:
            self._username = self.g.get(self.ig_id, fields="username").get("username", "")
        return self._username

    def publish(self, post):
        url = post.get("media_url")
        if not url:
            raise PlatformError("Instagram cần media_url công khai (ảnh/video đã upload lên web, ví dụ thư viện media của website)")
        data = {"caption": post["caption"]}
        if is_video(post):
            data.update(media_type="REELS", video_url=url)
        else:
            data["image_url"] = url
        container = self.g.post(f"{self.ig_id}/media", data=data)["id"]
        for _ in range(60):  # chờ tối đa ~10 phút cho video xử lý
            st = self.g.get(container, fields="status_code").get("status_code")
            if st == "FINISHED":
                break
            if st in ("ERROR", "EXPIRED"):
                raise PlatformError(f"Instagram xử lý media lỗi: {st}")
            time.sleep(10)
        return self.g.post(f"{self.ig_id}/media_publish", data={"creation_id": container})["id"]

    def fetch_comments(self):
        data = self.g.get(f"{self.ig_id}/media", limit=10,
                          fields="id,comments.limit(25){id,text,username,timestamp,from}")
        items = []
        for media in data.get("data", []):
            for c in (media.get("comments") or {}).get("data", []):
                if c.get("username") == self.username:
                    continue
                items.append({
                    "external_id": c["id"], "thread_id": media["id"],
                    "author": c.get("username", ""), "author_id": (c.get("from") or {}).get("id"),
                    "text": c.get("text", ""), "created_at": c.get("timestamp"),
                })
        return items

    def reply_comment(self, item, text):
        self.g.post(f"{item['external_id']}/replies", data={"message": text})

    def fetch_messages(self):
        if not self.page_id:
            return []
        return _page_conversations(self.g, self.page_id, self.ig_id, "instagram")

    def send_message(self, item, text):
        _send_page_message(self.g, self.page_id, item["author_id"], text)

    def fetch_stats(self):
        d = self.g.get(self.ig_id, fields="followers_count,media_count")
        stats = {"followers": d.get("followers_count", 0), "media_count": d.get("media_count", 0)}
        try:
            ins = self.g.get(f"{self.ig_id}/insights", metric="reach", period="day")
            vals = ins["data"][0].get("values", [])
            if vals:
                stats["reach"] = vals[-1]["value"]
        except Exception:
            pass
        return stats
