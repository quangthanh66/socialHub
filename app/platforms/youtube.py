"""YouTube Data API v3 (OAuth). Chạy `python -m app.auth_youtube <brand_id>` một lần để đăng nhập."""
from pathlib import Path

from ..config import BASE_DIR
from .base import Adapter, PlatformError, is_video

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]


def token_path(brand_id, cfg):
    return BASE_DIR / cfg.get("token_file", f"data/youtube_{brand_id}.json")


def get_credentials(brand_id, cfg, interactive=False):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    tp = token_path(brand_id, cfg)
    creds = None
    if tp.exists():
        creds = Credentials.from_authorized_user_file(str(tp), SCOPES)
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        tp.write_text(creds.to_json(), encoding="utf-8")
    if not creds or not creds.valid:
        if not interactive:
            raise PlatformError(f"YouTube chưa đăng nhập. Chạy: python -m app.auth_youtube {brand_id}")
        from google_auth_oauthlib.flow import InstalledAppFlow
        secret = BASE_DIR / cfg.get("client_secret_file", "config/youtube_client_secret.json")
        flow = InstalledAppFlow.from_client_secrets_file(str(secret), SCOPES)
        creds = flow.run_local_server(port=0)
        tp.write_text(creds.to_json(), encoding="utf-8")
    return creds


class YouTubeAdapter(Adapter):
    platform = "youtube"
    can_comments = True

    def __init__(self, brand, cfg):
        super().__init__(brand, cfg)
        self._yt = None
        self._channel_id = None

    @property
    def yt(self):
        if self._yt is None:
            from googleapiclient.discovery import build
            self._yt = build("youtube", "v3", credentials=get_credentials(self.brand["id"], self.cfg),
                             cache_discovery=False)
        return self._yt

    @property
    def channel_id(self):
        if self._channel_id is None:
            r = self.yt.channels().list(part="id", mine=True).execute()
            self._channel_id = r["items"][0]["id"]
        return self._channel_id

    def publish(self, post):
        from googleapiclient.http import MediaFileUpload
        path = post.get("media_path")
        if not path or not is_video(post):
            raise PlatformError("YouTube cần file video trên máy (media_path)")
        title = (post.get("title") or post["caption"].split("\n")[0])[:100]
        body = {
            "snippet": {"title": title, "description": post["caption"][:5000]},
            "status": {"privacyStatus": self.cfg.get("privacy", "public"),
                       "selfDeclaredMadeForKids": False},
        }
        media = MediaFileUpload(str(Path(path)), chunksize=8 * 1024 * 1024, resumable=True)
        req = self.yt.videos().insert(part="snippet,status", body=body, media_body=media)
        resp = None
        while resp is None:
            _, resp = req.next_chunk()
        return resp["id"]

    def fetch_comments(self):
        r = self.yt.commentThreads().list(part="snippet", allThreadsRelatedToChannelId=self.channel_id,
                                          maxResults=30, order="time", textFormat="plainText").execute()
        items = []
        for t in r.get("items", []):
            top = t["snippet"]["topLevelComment"]["snippet"]
            author_ch = (top.get("authorChannelId") or {}).get("value")
            if author_ch == self.channel_id:
                continue
            items.append({
                "external_id": t["id"], "thread_id": t["id"],
                "author": top.get("authorDisplayName", ""), "author_id": author_ch,
                "text": top.get("textDisplay", ""), "created_at": top.get("publishedAt"),
            })
        return items

    def reply_comment(self, item, text):
        self.yt.comments().insert(part="snippet", body={
            "snippet": {"parentId": item["thread_id"], "textOriginal": text}}).execute()

    def fetch_stats(self):
        r = self.yt.channels().list(part="statistics", mine=True).execute()
        s = r["items"][0]["statistics"]
        return {"followers": int(s.get("subscriberCount", 0)), "views_total": int(s.get("viewCount", 0)),
                "media_count": int(s.get("videoCount", 0))}
