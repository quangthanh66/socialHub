"""Kênh giả lập để chạy thử tool khi chưa có tài khoản thật.

Dùng: trong accounts.yaml đặt `demo: true` cho một kênh bất kỳ (facebook, tiktok...) -> số liệu giả.
"""
import hashlib
import random
from datetime import date, timedelta

from ..db import kv_get, kv_set, save_stat
from .base import Adapter

# Chỉ số giả theo nền tảng: tên -> (giá trị đầu, biên độ dao động mỗi ngày)
PROFILE = {
    "facebook": {"followers": (8000, 40), "reach": (12000, 3000), "likes": (900, 250), "comments": (120, 40), "shares": (60, 25)},
    "instagram": {"followers": (5000, 35), "reach": (9000, 2500), "likes": (1200, 300), "comments": (90, 30)},
    "youtube": {"followers": (3000, 15), "views": (6000, 2000), "likes": (400, 120), "comments": (50, 20)},
    "tiktok": {"followers": (12000, 120), "views": (40000, 15000), "likes": (5000, 1800), "comments": (300, 100), "shares": (200, 80)},
}
DEFAULT = {"followers": (1000, 20), "reach": (2500, 600)}


class DemoAdapter(Adapter):
    platform = "demo"

    def __init__(self, brand, cfg, platform=None):
        if platform:
            self.platform = platform
        super().__init__(brand, cfg)
        # Mỗi kênh một hạt giống riêng để số liệu các kênh khác nhau nhưng ổn định giữa các lần chạy
        self._rng = random.Random(int(hashlib.md5(self.account_key.encode()).hexdigest()[:8], 16))

    @property
    def uses_api(self):
        return True

    def info(self):
        i = super().info()
        i["demo"] = True
        return i

    def _profile(self):
        return PROFILE.get(self.platform, DEFAULT)

    def _step(self, s, rng):
        for m, (_, amp) in self._profile().items():
            if m == "followers":
                s[m] += rng.randint(-amp // 4, amp)
            else:
                s[m] = max(0, s[m] + rng.randint(-amp, amp) // 3)

    def fetch_stats(self):
        key = f"demo_stats:{self.account_key}"
        s = kv_get(key)
        if s is None:
            s = self._backfill()
        self._step(s, random)
        kv_set(key, s)
        return dict(s)

    def _backfill(self):
        """Tạo dữ liệu 90 ngày giả để biểu đồ có hình ngay khi chạy thử."""
        scale = self._rng.uniform(0.4, 1.8)
        s = {m: int(v0 * scale) for m, (v0, _) in self._profile().items()}
        for i in range(90, 0, -1):
            day = (date.today() - timedelta(days=i)).isoformat()
            self._step(s, self._rng)
            for m, v in s.items():
                save_stat(self.account_key, day, m, v, "demo")
        return s

    # (format, hệ số lượt xem, xu hướng 30 ngày gần đây) — có format lên, có format xuống để thử bảng so sánh
    POST_MIX = {
        "facebook": [("video_ngan", 1.6, 1.35), ("anh", 0.7, 0.75), ("carousel", 1.0, 0.95), ("link", 0.35, 0.8)],
        "instagram": [("video_ngan", 2.2, 1.3), ("carousel", 1.3, 0.6), ("anh", 0.6, 0.9), ("story", 0.4, 1.0)],
        "tiktok": [("video_ngan", 1.0, 1.1), ("carousel", 0.7, 1.5), ("live", 0.5, 0.8)],
        "youtube": [("video_ngan", 1.4, 1.2), ("video", 0.8, 0.85), ("live", 0.5, 1.0)],
    }
    TITLES = ["Mẹo nhỏ mỗi ngày", "Hậu trường", "Khách hàng nói gì", "Sản phẩm mới", "Hỏi đáp nhanh",
              "Câu chuyện thương hiệu", "Ưu đãi cuối tuần", "Top 3 lựa chọn", "Trước & sau", "Một ngày làm việc"]

    def fetch_posts(self, since):
        """Bài giả 60 ngày (ổn định giữa các lần chạy) để thử bảng hiệu quả theo format."""
        mix = self.POST_MIX.get(self.platform)
        if not mix:
            return []
        base = {"facebook": 3000, "instagram": 2500, "tiktok": 12000, "youtube": 2000}[self.platform]
        out, today = [], date.today()
        for d in range((today - since).days, 0, -1):          # tới hôm qua, không tạo bài ở tương lai
            day = today - timedelta(days=d)
            for slot in range(2):
                rng = random.Random(f"{self.account_key}:{day}:{slot}")
                if rng.random() > 0.45:
                    continue
                fmt, mult, trend = rng.choice(mix)
                if d <= 30:
                    mult *= trend
                views = int(base * mult * rng.uniform(0.5, 1.6) * (0.6 if d < 2 else 1))
                er = rng.uniform(0.03, 0.09) * (1.2 if fmt in ("video_ngan", "carousel") else 1)
                out.append({"ext_id": f"demo-{day}-{slot}", "url": f"https://example.com/{self.account_key}/{day}/{slot}",
                            "published_at": f"{day}T{rng.choice(['08', '11', '19', '20', '21'])}:00",
                            "title": f"{rng.choice(self.TITLES)} (dữ liệu giả)", "format": fmt,
                            "views": views, "reach": int(views * 0.8), "likes": int(views * er * 0.7),
                            "comments": int(views * er * 0.1), "shares": int(views * er * 0.1),
                            "saves": int(views * er * 0.1)})
        return out
