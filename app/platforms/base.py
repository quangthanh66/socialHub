"""Giao diện chung cho mọi nền tảng. SocialHub chỉ ĐỌC số liệu, không đăng bài, không tương tác."""


class PlatformError(Exception):
    code = None          # mã lỗi của nền tảng (nếu có)


class Adapter:
    platform = "base"

    def __init__(self, brand, cfg):
        self.brand = brand
        self.cfg = cfg
        self.account_key = f"{brand['id']}:{self.platform}"

    @property
    def uses_api(self):
        """True nếu tài khoản có cấu hình API để tool tự lấy số liệu.
        False = số liệu nhập tay, import CSV hoặc do Claude đọc qua trình duyệt rồi ghi vào."""
        return False

    def fetch_stats(self):
        """dict metric -> số. Chỉ gọi khi uses_api = True."""
        return {}

    def info(self):
        return {
            "account_key": self.account_key,
            "brand_id": self.brand["id"],
            "brand_name": self.brand["name"],
            "platform": self.platform,
            "handle": self.cfg.get("handle", ""),
            "url": self.cfg.get("url", ""),
            "stats_source": "api" if self.uses_api else "manual",
        }


class ManualAdapter(Adapter):
    """Nền tảng không lấy số liệu qua API (ví dụ TikTok)."""

    def __init__(self, brand, cfg, platform):
        self.platform = platform
        super().__init__(brand, cfg)
