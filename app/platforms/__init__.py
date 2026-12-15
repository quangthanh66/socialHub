from ..config import load_brands
from ..db import log
from .base import ManualAdapter
from .demo import DemoAdapter
from .meta import FacebookAdapter, InstagramAdapter
from .youtube import YouTubeAdapter

ADAPTERS = {
    "facebook": FacebookAdapter,
    "instagram": InstagramAdapter,
    "youtube": YouTubeAdapter,
    "demo": DemoAdapter,
}


def all_adapters():
    """Tạo adapter cho mọi tài khoản trong accounts.yaml (đọc lại mỗi lần để nhận thay đổi cấu hình).
    Nền tảng không có adapter API (TikTok) dùng ManualAdapter: số liệu nhập tay / CSV / Claude."""
    out = {}
    for brand in load_brands():
        for platform, cfg in brand["accounts"].items():
            try:
                cls = ADAPTERS.get(platform)
                if cfg.get("demo"):
                    a = DemoAdapter(brand, cfg, platform)
                else:
                    a = cls(brand, cfg) if cls else ManualAdapter(brand, cfg, platform)
                out[a.account_key] = a
            except Exception as e:
                log("ERROR", f"Cấu hình {brand['id']}:{platform} lỗi: {e}")
    return out
