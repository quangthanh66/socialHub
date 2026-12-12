"""MCP server: cho Claude Desktop điều khiển SocialHub bằng lời nói.

Claude Desktop sẽ có các công cụ: xem hộp thư cần xử lý, trả lời khách, lên lịch bài, xem báo cáo...
Cấu hình xem README (mục "Kết nối Claude Desktop").
"""
import os

import httpx
from mcp.server import MCPServer

BASE = os.getenv("SOCIALHUB_URL", "http://127.0.0.1:8800")
AUTH = None
if os.getenv("DASHBOARD_PASSWORD"):
    AUTH = (os.getenv("DASHBOARD_USER", "admin"), os.getenv("DASHBOARD_PASSWORD"))

http = httpx.Client(base_url=BASE, timeout=120, auth=AUTH)
mcp = MCPServer("socialhub", instructions=(
    "Công cụ quản lý mạng xã hội SocialHub. Dùng để xem và trả lời comment/tin nhắn khách hàng, "
    "lên lịch đăng bài và xem báo cáo. Luôn hỏi người dùng xác nhận trước khi gửi trả lời cho khách "
    "hoặc lên lịch bài."))


def _req(method, path, **kw):
    r = http.request(method, path, **kw)
    if r.status_code >= 400:
        return {"error": r.status_code, "detail": r.text[:500]}
    return r.json()


@mcp.tool()
def list_accounts() -> dict:
    """Danh sách thương hiệu và tài khoản mạng xã hội (account_key dạng brand:platform)."""
    return _req("GET", "/api/brands")


@mcp.tool()
def list_inbox(status: str = "escalated", limit: int = 30) -> list:
    """Xem comment/tin nhắn. status: escalated (cần người xử lý), auto_replied, replied, ignored, new."""
    return _req("GET", "/api/inbox", params={"status": status, "limit": limit})


@mcp.tool()
def reply_to_customer(item_id: int, text: str) -> dict:
    """Gửi câu trả lời cho một comment/tin nhắn (item_id lấy từ list_inbox). Hỏi người dùng trước khi gửi."""
    return _req("POST", f"/api/inbox/{item_id}/reply", json={"text": text})


@mcp.tool()
def ignore_item(item_id: int) -> dict:
    """Đánh dấu bỏ qua một comment/tin nhắn."""
    return _req("POST", f"/api/inbox/{item_id}/ignore")


@mcp.tool()
def schedule_post(caption: str, account_keys: list[str], scheduled_at: str = "",
                  media_url: str = "", media_path: str = "", title: str = "", draft: bool = False) -> dict:
    """Tạo bài đăng. scheduled_at dạng '2026-12-20T19:00' (giờ Việt Nam) hoặc bỏ trống để đăng ngay.
    media_url: link ảnh/video công khai (Instagram bắt buộc). media_path: đường dẫn file trên máy chạy SocialHub
    (YouTube/TikTok cần video). draft=True để lưu nháp."""
    body = {"caption": caption, "account_keys": account_keys, "draft": draft,
            "scheduled_at": scheduled_at or None, "media_url": media_url or None,
            "media_path": media_path or None, "title": title or None}
    return _req("POST", "/api/posts", json=body)


@mcp.tool()
def list_posts(status: str = "") -> list:
    """Danh sách bài đăng (status: draft, scheduled, published, partial, failed, cancelled)."""
    return _req("GET", "/api/posts", params={"status": status} if status else {})


@mcp.tool()
def cancel_post(post_id: int) -> dict:
    """Hủy một bài đã lên lịch."""
    return _req("PATCH", f"/api/posts/{post_id}", json={"action": "cancel"})


@mcp.tool()
def get_overview() -> dict:
    """Tổng quan tuần: tiến độ đăng bài, hộp thư, follower."""
    return _req("GET", "/api/overview")


@mcp.tool()
def get_report(days: int = 7) -> dict:
    """Báo cáo traffic/follower trong N ngày gần nhất cho từng tài khoản."""
    return _req("GET", "/api/report", params={"days": days})


@mcp.tool()
def run_job(name: str) -> dict:
    """Chạy ngay một việc nền: publish (đăng bài đến giờ), inbox (quét hộp thư), stats (lấy số liệu)."""
    return _req("POST", f"/api/jobs/{name}/run")


if __name__ == "__main__":
    mcp.run()
