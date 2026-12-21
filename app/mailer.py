"""Gửi email (xác minh, quên mật khẩu, lời mời) qua SMTP.

Cấu hình trong .env: SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_PASSWORD, MAIL_FROM, PUBLIC_URL (vd https://app.tenmien.vn).
Chưa cấu hình SMTP: không gửi, chỉ ghi nhật ký; giao diện hiện link để người dùng tự gửi/mở.
"""
import os
import smtplib
import threading
from email.message import EmailMessage

from .db import log


def enabled():
    return bool(os.getenv("SMTP_HOST", "").strip())


def public_url(request=None):
    u = os.getenv("PUBLIC_URL", "").strip().rstrip("/")
    if u:
        return u
    return str(request.base_url).rstrip("/") if request is not None else ""


def _send(to, subject, text):
    host = os.getenv("SMTP_HOST", "").strip()
    port = int(os.getenv("SMTP_PORT", "587"))
    user, pw = os.getenv("SMTP_USER", ""), os.getenv("SMTP_PASSWORD", "")
    msg = EmailMessage()
    msg["From"] = os.getenv("MAIL_FROM", user)
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    try:
        if port == 465:
            s = smtplib.SMTP_SSL(host, port, timeout=20)
        else:
            s = smtplib.SMTP(host, port, timeout=20)
            s.starttls()
        with s:
            if user:
                s.login(user, pw)
            s.send_message(msg)
        log("INFO", f"Đã gửi email '{subject}'")
    except Exception as e:
        log("ERROR", f"Gửi email '{subject}' lỗi: {e}")


def send(to, subject, text):
    """Gửi nền. Trả về True nếu có SMTP (đã đưa vào hàng gửi)."""
    if not enabled():
        log("INFO", f"Chưa cấu hình SMTP: không gửi email '{subject}'")
        return False
    threading.Thread(target=_send, args=(to, subject, text), daemon=True).start()
    return True


def notify_media_ready(user_id, title, kind, version):
    """Gửi email báo giọng đọc / video đã tạo xong (nếu SMTP bật và người dùng có email)."""
    if not user_id or not enabled():
        return False
    from .db import one
    u = one("SELECT email, name FROM users WHERE id=?", (user_id,))
    if not u or not u.get("email"):
        return False
    label = "Giọng đọc" if kind == "voice" else "Video"
    url = public_url() or "SocialHub"
    body = (
        f"Chào {u.get('name') or 'bạn'},\n\n"
        f"{label} \"{title}\" (bản {version}) đã được tạo xong và đang chờ bạn duyệt.\n"
        f"Mở SocialHub để nghe/xem, góp ý làm lại hoặc chốt tải về: {url}\n"
    )
    return send(u["email"], f"[SocialHub] {label} đã tạo xong: {title}", body)


def notify_low_credit(workspace_id, balance, threshold=10):
    """Cảnh báo chủ workspace khi sắp hết credit (tối đa 1 lần / 24 giờ để không spam)."""
    if not enabled() or balance > threshold:
        return False
    import time
    from .db import kv_get, kv_set, one
    key = f"low_credit_notified_{workspace_id}"
    last = float(kv_get(key) or 0)
    if time.time() - last < 86400:
        return False
    w = one(
        "SELECT w.name, u.email, u.name owner_name FROM workspaces w "
        "JOIN workspace_members m ON m.workspace_id=w.id AND m.role='owner' "
        "JOIN users u ON u.id=m.user_id WHERE w.id=? LIMIT 1",
        (workspace_id,),
    )
    if not w or not w.get("email"):
        return False
    kv_set(key, time.time())
    url = public_url() or "SocialHub"
    body = (
        f"Chào {w.get('owner_name') or 'bạn'},\n\n"
        f"Workspace \"{w['name']}\" hiện chỉ còn {balance} credit.\n"
        f"Nạp thêm credit tại mục Cài đặt → Gói & credit để không bị gián đoạn tạo giọng đọc và video: {url}\n"
    )
    return send(w["email"], f"[SocialHub] Workspace sắp hết credit (còn {balance})", body)
