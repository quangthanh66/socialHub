"""Nền tảng giả lập để chạy thử tool khi chưa có token thật."""
import random
import uuid

from ..db import now_iso, kv_get, kv_set
from .base import Adapter

SAMPLES = [
    ("Lan", "Khóa học này có phù hợp với người mới bắt đầu không ạ?"),
    ("Minh", "Cảm ơn ad, video hay quá!"),
    ("Hùng", "Mình thanh toán rồi mà chưa nhận được tài khoản, check giúp mình với"),
    ("Sarah", "Is there an English version of this course?"),
    ("田中", "このアプリは無料ですか？"),
    ("Tuấn", "Giá bao nhiêu vậy shop?"),
    ("spam_bot", "Kiếm 10 triệu/ngày tại nhà, inbox ngay!!!"),
    ("Hoa", "Mình muốn hoàn tiền, học không hiệu quả"),
    ("Kenji", "Great content, thanks!"),
]


class DemoAdapter(Adapter):
    platform = "demo"
    can_comments = True
    can_messages = True

    def publish(self, post):
        return f"demo_{uuid.uuid4().hex[:8]}"

    def _items(self, kind):
        n = random.randint(0, 2)
        out = []
        for _ in range(n):
            author, text = random.choice(SAMPLES)
            out.append({"external_id": f"{kind}_{uuid.uuid4().hex[:10]}", "thread_id": "demo_thread",
                        "author": author, "author_id": f"u_{author}", "text": text, "created_at": now_iso()})
        return out

    def fetch_comments(self):
        return self._items("c")

    def fetch_messages(self):
        return self._items("m")

    def reply_comment(self, item, text):
        pass

    def send_message(self, item, text):
        pass

    def fetch_stats(self):
        key = f"demo_stats:{self.brand['id']}"
        s = kv_get(key)
        if s is None:
            s = self._backfill()
        s["followers"] += random.randint(0, 25)
        s["reach"] = max(500, s["reach"] + random.randint(-400, 600))
        kv_set(key, s)
        return dict(s)

    def _backfill(self):
        """Tạo dữ liệu 30 ngày giả để biểu đồ có hình ngay khi chạy thử."""
        from datetime import date, timedelta
        from ..db import execute
        s = {"followers": 1000, "reach": 2500}
        for i in range(30, 0, -1):
            day = (date.today() - timedelta(days=i)).isoformat()
            s["followers"] += random.randint(0, 20)
            s["reach"] = max(500, s["reach"] + random.randint(-400, 600))
            for m, v in s.items():
                execute("INSERT OR REPLACE INTO stats(account_key, day, metric, value) VALUES (?,?,?,?)",
                        (self.account_key, day, m, v))
        return s
