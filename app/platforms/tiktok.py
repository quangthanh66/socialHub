"""TikTok Content Posting API + Display API.

Lưu ý: API công khai của TikTok KHÔNG cho đọc/trả lời comment hay tin nhắn,
nên tool chỉ đăng bài và lấy số liệu cho TikTok.
App chưa qua audit của TikTok thì video chỉ đăng được ở chế độ riêng tư (SELF_ONLY).
Scopes cần: user.info.basic, user.info.stats, video.publish (hoặc video.upload), video.list
"""
import math
import time
from pathlib import Path

import httpx

from ..db import kv_get, kv_set
from .base import Adapter, PlatformError

API = "https://open.tiktokapis.com/v2"
CHUNK = 10 * 1024 * 1024


class TikTokAdapter(Adapter):
    platform = "tiktok"

    def __init__(self, brand, cfg):
        super().__init__(brand, cfg)
        self.http = httpx.Client(timeout=300)
        self.kv_key = f"tiktok_token:{brand['id']}"

    # ---- token ----
    def _token(self):
        st = kv_get(self.kv_key) or {
            "access_token": self.cfg.get("access_token"),
            "refresh_token": self.cfg.get("refresh_token"),
            "expires_at": 0,
        }
        if st.get("expires_at", 0) < time.time() + 300 and st.get("refresh_token"):
            r = self.http.post(f"{API}/oauth/token/", data={
                "client_key": self.cfg["client_key"], "client_secret": self.cfg["client_secret"],
                "grant_type": "refresh_token", "refresh_token": st["refresh_token"],
            }, headers={"Content-Type": "application/x-www-form-urlencoded"})
            d = r.json()
            if "access_token" not in d:
                raise PlatformError(f"TikTok refresh token lỗi: {d}")
            st = {"access_token": d["access_token"], "refresh_token": d.get("refresh_token", st["refresh_token"]),
                  "expires_at": time.time() + int(d.get("expires_in", 86400))}
            kv_set(self.kv_key, st)
        if not st.get("access_token"):
            raise PlatformError("TikTok chưa có access_token")
        return st["access_token"]

    def _call(self, method, path, **kw):
        headers = {"Authorization": f"Bearer {self._token()}", "Content-Type": "application/json; charset=UTF-8"}
        r = self.http.request(method, f"{API}{path}", headers=headers, **kw)
        d = r.json()
        err = d.get("error") or {}
        if err.get("code") not in (None, "ok"):
            raise PlatformError(f"TikTok: {err.get('code')} - {err.get('message')}")
        return d.get("data", {})

    # ---- đăng bài ----
    def publish(self, post):
        info = self._call("POST", "/post/publish/creator_info/query/")
        options = info.get("privacy_level_options", [])
        privacy = self.cfg.get("privacy_level", "PUBLIC_TO_EVERYONE")
        if options and privacy not in options:
            privacy = options[0]
        post_info = {"title": post["caption"][:2200], "privacy_level": privacy,
                     "disable_comment": False, "disable_duet": False, "disable_stitch": False}
        path, url = post.get("media_path"), post.get("media_url")
        if path:
            p = Path(path)
            size = p.stat().st_size
            if size <= 64 * 1024 * 1024:
                chunk, count = size, 1
            else:
                chunk, count = CHUNK, math.floor(size / CHUNK)
            d = self._call("POST", "/post/publish/video/init/", json={
                "post_info": post_info,
                "source_info": {"source": "FILE_UPLOAD", "video_size": size,
                                "chunk_size": chunk, "total_chunk_count": count}})
            upload_url = d["upload_url"]
            with open(p, "rb") as f:
                for i in range(count):
                    start = i * chunk
                    end = size - 1 if i == count - 1 else start + chunk - 1
                    f.seek(start)
                    body = f.read(end - start + 1)
                    r = self.http.put(upload_url, content=body, headers={
                        "Content-Type": "video/mp4", "Content-Length": str(len(body)),
                        "Content-Range": f"bytes {start}-{end}/{size}"})
                    if r.status_code >= 400:
                        raise PlatformError(f"TikTok upload lỗi {r.status_code}: {r.text[:200]}")
        elif url:
            # PULL_FROM_URL yêu cầu domain đã xác minh trong TikTok developer portal
            d = self._call("POST", "/post/publish/video/init/", json={
                "post_info": post_info, "source_info": {"source": "PULL_FROM_URL", "video_url": url}})
        else:
            raise PlatformError("TikTok cần video (media_path hoặc media_url)")
        publish_id = d["publish_id"]
        for _ in range(30):
            s = self._call("POST", "/post/publish/status/fetch/", json={"publish_id": publish_id})
            status = s.get("status")
            if status == "PUBLISH_COMPLETE":
                ids = s.get("publicaly_available_post_id") or s.get("publicly_available_post_id") or []
                return str(ids[0]) if ids else publish_id
            if status == "FAILED":
                raise PlatformError(f"TikTok đăng lỗi: {s.get('fail_reason')}")
            time.sleep(10)
        return publish_id  # vẫn đang xử lý; TikTok sẽ tự hoàn tất

    def fetch_stats(self):
        d = self._call("GET", "/user/info/", params={"fields": "follower_count,likes_count,video_count"})
        u = d.get("user", {})
        return {"followers": u.get("follower_count", 0), "likes_total": u.get("likes_count", 0),
                "media_count": u.get("video_count", 0)}
