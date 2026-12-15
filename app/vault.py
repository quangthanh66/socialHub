"""Két mật khẩu tài khoản mạng xã hội.

- Mật khẩu mã hóa (Fernet/AES) trước khi lưu DB. Khóa nằm ở data/vault.key, KHÔNG nằm trong bản sao lưu
  (bản sao lưu chỉ chứa mật khẩu đã mã hóa). Mất khóa = mất mật khẩu đã lưu, phải nhập lại.
- Claude (mọi loại token) không bao giờ đọc được; mỗi lần xem mật khẩu đều ghi nhật ký.
"""
from cryptography.fernet import Fernet, InvalidToken

from .config import DATA_DIR

KEY_FILE = DATA_DIR / "vault.key"
_fernet = None


def _f():
    global _fernet
    if _fernet is None:
        if not KEY_FILE.exists():
            KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
            KEY_FILE.write_bytes(Fernet.generate_key())
        _fernet = Fernet(KEY_FILE.read_bytes().strip())
    return _fernet


def encrypt(text: str) -> str:
    return _f().encrypt(text.encode("utf-8")).decode("ascii")


def decrypt(token: str):
    try:
        return _f().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None
