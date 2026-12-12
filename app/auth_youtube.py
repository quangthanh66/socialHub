"""Đăng nhập YouTube cho một brand: python -m app.auth_youtube <brand_id>"""
import sys

from .config import get_brand
from .platforms.youtube import get_credentials, token_path

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Cách dùng: python -m app.auth_youtube <brand_id>")
        sys.exit(1)
    b = get_brand(sys.argv[1])
    if not b or "youtube" not in b["accounts"]:
        print("Không thấy brand hoặc brand chưa khai báo youtube trong config/accounts.yaml")
        sys.exit(1)
    get_credentials(b["id"], b["accounts"]["youtube"], interactive=True)
    print("Đã lưu token:", token_path(b["id"], b["accounts"]["youtube"]))
