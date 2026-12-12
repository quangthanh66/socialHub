"""Giao diện chung cho mọi nền tảng."""
from pathlib import Path

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".avi"}


def is_video(post):
    src = post.get("media_path") or post.get("media_url") or ""
    return Path(src.split("?")[0]).suffix.lower() in VIDEO_EXT


class PlatformError(Exception):
    pass


class Adapter:
    platform = "base"
    can_publish = True
    can_comments = False
    can_messages = False

    def __init__(self, brand, cfg):
        self.brand = brand
        self.cfg = cfg
        self.account_key = f"{brand['id']}:{self.platform}"

    # --- Đăng bài: trả về id bài trên nền tảng ---
    def publish(self, post):
        raise PlatformError(f"{self.platform} chưa hỗ trợ đăng bài")

    # --- Comment ---
    def fetch_comments(self):
        """Trả về list dict: external_id, thread_id, author, author_id, text, created_at"""
        return []

    def reply_comment(self, item, text):
        raise PlatformError(f"{self.platform} chưa hỗ trợ trả lời comment")

    # --- Tin nhắn ---
    def fetch_messages(self):
        return []

    def send_message(self, item, text):
        raise PlatformError(f"{self.platform} chưa hỗ trợ gửi tin nhắn")

    # --- Số liệu: dict metric -> số ---
    def fetch_stats(self):
        return {}

    def info(self):
        return {
            "account_key": self.account_key,
            "brand_id": self.brand["id"],
            "brand_name": self.brand["name"],
            "platform": self.platform,
            "can_publish": self.can_publish,
            "can_comments": self.can_comments,
            "can_messages": self.can_messages,
        }
