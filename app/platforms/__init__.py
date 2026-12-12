from ..config import load_brands
from ..db import log
from .demo import DemoAdapter
from .meta import FacebookAdapter, InstagramAdapter
from .tiktok import TikTokAdapter
from .youtube import YouTubeAdapter

ADAPTERS = {
    "facebook": FacebookAdapter,
    "instagram": InstagramAdapter,
    "youtube": YouTubeAdapter,
    "tiktok": TikTokAdapter,
    "demo": DemoAdapter,
}


def all_adapters():
    """Tạo adapter cho mọi tài khoản trong accounts.yaml (đọc lại mỗi lần để nhận thay đổi cấu hình)."""
    out = {}
    for brand in load_brands():
        for platform, cfg in brand["accounts"].items():
            try:
                a = ADAPTERS[platform](brand, cfg)
                out[a.account_key] = a
            except Exception as e:
                log("ERROR", f"Cấu hình {brand['id']}:{platform} lỗi: {e}")
    return out


def get_adapter(account_key):
    return all_adapters().get(account_key)
