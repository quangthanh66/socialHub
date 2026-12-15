"""YouTube Data API v3: CHỈ ĐỌC số liệu kênh (quyền youtube.readonly).
Chạy `windows\\youtube_login.bat` (python -m app.auth_youtube <brand_id>) một lần để đăng nhập.
Lưu ý: app Google ở chế độ Testing thì token hết hạn sau 7 ngày, phải đăng nhập lại."""
from ..config import BASE_DIR
from .base import Adapter, PlatformError

SCOPES = ["https://www.googleapis.com/auth/youtube.readonly"]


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
        try:
            creds.refresh(Request())
            tp.write_text(creds.to_json(), encoding="utf-8")
        except Exception:
            creds = None
    if not creds or not creds.valid:
        if not interactive:
            raise PlatformError(f"YouTube chưa đăng nhập hoặc token hết hạn. Chạy windows\\youtube_login.bat "
                                f"với brand {brand_id}")
        from google_auth_oauthlib.flow import InstalledAppFlow
        secret = BASE_DIR / cfg.get("client_secret_file", "config/youtube_client_secret.json")
        flow = InstalledAppFlow.from_client_secrets_file(str(secret), SCOPES)
        creds = flow.run_local_server(port=0)
        tp.write_text(creds.to_json(), encoding="utf-8")
    return creds


class YouTubeAdapter(Adapter):
    platform = "youtube"

    @property
    def uses_api(self):
        return bool(self.cfg.get("client_secret_file"))

    def fetch_stats(self):
        from googleapiclient.discovery import build
        yt = build("youtube", "v3", credentials=get_credentials(self.brand["id"], self.cfg), cache_discovery=False)
        s = yt.channels().list(part="statistics", mine=True).execute()["items"][0]["statistics"]
        return {"followers": int(s.get("subscriberCount", 0)), "views_total": int(s.get("viewCount", 0)),
                "media_count": int(s.get("videoCount", 0))}

    def fetch_posts(self, since):
        """Video đăng từ ngày since: lượt xem, thích, bình luận. Shorts (<= 3 phút) = video_ngan."""
        import re
        from googleapiclient.discovery import build
        from .. import posts as P
        yt = build("youtube", "v3", credentials=get_credentials(self.brand["id"], self.cfg), cache_discovery=False)
        ch = yt.channels().list(part="contentDetails", mine=True).execute()["items"][0]
        uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
        ids, token = [], None
        for _ in range(6):
            r = yt.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=50, pageToken=token).execute()
            items = r.get("items", [])
            ids += [i["contentDetails"]["videoId"] for i in items
                    if (i["contentDetails"].get("videoPublishedAt") or "9")[:10] >= since.isoformat()]
            token = r.get("nextPageToken")
            if not token or not items or (items[-1]["contentDetails"].get("videoPublishedAt") or "9")[:10] < since.isoformat():
                break
        out = []
        for i in range(0, len(ids), 50):
            vs = yt.videos().list(part="snippet,statistics,contentDetails,liveStreamingDetails",
                                  id=",".join(ids[i:i + 50])).execute().get("items", [])
            for v in vs:
                m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", v["contentDetails"].get("duration", ""))
                secs = sum(int(x or 0) * k for x, k in zip(m.groups(), (86400, 3600, 60, 1))) if m else 0
                fmt = "live" if v.get("liveStreamingDetails") else ("video_ngan" if 0 < secs <= 180 else "video")
                s = v.get("statistics", {})
                out.append({"ext_id": v["id"], "published_at": P.to_vn(v["snippet"].get("publishedAt")),
                            "url": (f"https://www.youtube.com/shorts/{v['id']}" if fmt == "video_ngan"
                                    else f"https://www.youtube.com/watch?v={v['id']}"),
                            "title": v["snippet"].get("title"), "format": fmt,
                            "views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)),
                            "comments": int(s.get("commentCount", 0))})
        return out
