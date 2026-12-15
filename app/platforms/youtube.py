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
