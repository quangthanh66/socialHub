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
