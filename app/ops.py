"""Vận hành production trên VPS: giám sát sức khỏe, giới hạn tần suất (rate limit), security headers & trang pháp lý."""
import os
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import ai, backup, mailer, media, oauth, payos
from .config import DATA_DIR, DB_PATH
from .db import one, query

# ---------- giới hạn tần suất (rate limiting) theo IP ----------

_rl_lock = threading.Lock()
_rl_hits = {}  # (bucket, ip) -> [timestamps]


def check_rate_limit(bucket, key, limit, window_sec):
    """Trả về True nếu được phép, False nếu vượt ngưỡng (chống spam/brute-force)."""
    now = time.time()
    k = (bucket, key)
    with _rl_lock:
        arr = [t for t in _rl_hits.get(k, []) if now - t < window_sec]
        if len(arr) >= limit:
            _rl_hits[k] = arr
            return False
        arr.append(now)
        _rl_hits[k] = arr
        if len(_rl_hits) > 5000:
            # Dọn bớt bucket cũ
            cutoff = now - 900
            for dk in [x for x, v in _rl_hits.items() if not v or v[-1] < cutoff]:
                _rl_hits.pop(dk, None)
        return True


def reset_rate_limits():
    with _rl_lock:
        _rl_hits.clear()


# ---------- HTTPS & security headers ----------

def is_https(request):
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "").split(",")[0].strip().lower()
    return proto == "https"


def apply_security_headers(request, response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if is_https(request):
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


# ---------- sức khỏe & giám sát ----------

def _dir_size_bytes(p: Path):
    if not p.exists():
        return 0
    total = 0
    for f in p.rglob("*"):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return total


def health_status(version, started_at):
    db_ok = True
    try:
        one("SELECT 1 ok")
    except Exception:
        db_ok = False
    try:
        du = shutil.disk_usage(DATA_DIR)
        free_mb = round(du.free / (1024 * 1024), 1)
    except OSError:
        free_mb = -1
    return {
        "status": "ok" if db_ok else "degraded",
        "version": version,
        "uptime_sec": int(max(0, time.time() - started_at)),
        "db_ok": db_ok,
        "disk_free_mb": free_mb,
    }


def system_report(version, started_at, request):
    h = health_status(version, started_at)
    pub = mailer.public_url(request)
    https_ready = pub.startswith("https://") or is_https(request)
    du = shutil.disk_usage(DATA_DIR)
    since_24h = (datetime.now(timezone.utc) - timedelta(hours=24)).replace(microsecond=0).isoformat()
    recent_errors = query(
        "SELECT ts, level, message FROM logs WHERE level='ERROR' AND ts >= ? ORDER BY id DESC LIMIT 30",
        (since_24h,),
    )
    bks = backup.list_backups()
    users_n = (one("SELECT COUNT(*) n FROM users") or {}).get("n", 0)
    ws_n = (one("SELECT COUNT(*) n FROM workspaces") or {}).get("n", 0)
    oauth_n = (one("SELECT COUNT(*) n FROM oauth_connections WHERE status='connected'") or {}).get("n", 0)
    media_n = (one("SELECT COUNT(*) n FROM media_assets") or {}).get("n", 0)

    checklist = [
        {"key": "https", "label": "Tên miền & HTTPS (PUBLIC_URL)", "ok": https_ready, "detail": pub},
        {"key": "smtp", "label": "Gửi email SMTP (xác minh, quên mật khẩu)", "ok": mailer.enabled(), "detail": os.getenv("SMTP_HOST", "") or "chưa cấu hình"},
        {"key": "payos", "label": "Cổng thanh toán PayOS", "ok": payos.enabled(), "detail": "đã bật" if payos.enabled() else "chưa cấu hình"},
        {"key": "claude", "label": "Claude API (phỏng vấn, lịch, kịch bản)", "ok": ai.enabled(), "detail": ai.MODEL if ai.enabled() else "chưa có ANTHROPIC_API_KEY"},
        {"key": "elevenlabs", "label": "ElevenLabs API (giọng đọc)", "ok": media.elevenlabs_enabled(), "detail": media.ELEVENLABS_MODEL if media.elevenlabs_enabled() else "chưa có ELEVENLABS_API_KEY"},
        {"key": "veo", "label": "Veo API (tạo video)", "ok": media.veo_enabled(), "detail": media.VEO_MODEL_STANDARD if media.veo_enabled() else "chưa có GEMINI_API_KEY"},
        {"key": "ffmpeg", "label": "ffmpeg (ghép video)", "ok": bool(media.ffmpeg_path()), "detail": media.ffmpeg_path() or "chưa cài"},
        {"key": "backup", "label": "Sao lưu tự động hằng ngày", "ok": len(bks) > 0, "detail": f"{len(bks)} bản" + (f" · mới nhất {bks[0]['name']}" if bks else " · chưa có bản nào")},
        {"key": "oauth", "label": "OAuth kết nối kênh (Meta/YouTube/TikTok)", "ok": any(oauth.providers_status().values()),
         "detail": ", ".join(k for k, v in oauth.providers_status().items() if v) or "chưa cấu hình app"},
    ]

    return {
        **h,
        "public_url": pub,
        "https_ready": https_ready,
        "counts": {"users": users_n, "workspaces": ws_n, "oauth_connections": oauth_n, "media_assets": media_n},
        "storage": {
            "db_mb": round(DB_PATH.stat().st_size / (1024 * 1024), 2) if DB_PATH.exists() else 0,
            "media_mb": round(_dir_size_bytes(media.MEDIA_DIR) / (1024 * 1024), 2),
            "backups_mb": round(_dir_size_bytes(backup.BACKUP_DIR) / (1024 * 1024), 2),
            "disk_free_gb": round(du.free / (1024 ** 3), 2),
            "disk_total_gb": round(du.total / (1024 ** 3), 2),
        },
        "backups_count": len(bks),
        "last_backup": bks[0] if bks else None,
        "errors_24h": len(recent_errors),
        "recent_errors": recent_errors,
        "checklist": checklist,
        "ready_score": f"{sum(1 for x in checklist if x['ok'])}/{len(checklist)}",
    }


# ---------- trang pháp lý (Điều khoản sử dụng & Chính sách bảo mật Nghị định 13/2023) ----------

_LEGAL_CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:780px;margin:32px auto;padding:0 18px;line-height:1.65;color:#1e293b;background:#f8fafc}
main{background:#fff;padding:28px 32px;border-radius:12px;box-shadow:0 1px 4px rgba(0,0,0,.06)}
h1{margin-top:0;font-size:24px}h2{font-size:17px;margin-top:22px}a{color:#2563eb}
.meta{color:#64748b;font-size:13px;margin-bottom:16px}
"""


def terms_html():
    return f"""<!doctype html><html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Điều khoản sử dụng — SocialHub</title><style>{_LEGAL_CSS}</style></head><body><main>
<h1>Điều khoản sử dụng dịch vụ SocialHub</h1>
<div class="meta">Cập nhật: 17/12/2026 · <a href="/">← Quay lại ứng dụng</a> · <a href="/legal/privacy">Chính sách bảo mật</a></div>
<h2>1. Phạm vi dịch vụ</h2>
<p>SocialHub là công cụ hỗ trợ lập kế hoạch, viết kịch bản, tạo giọng đọc/video bằng AI và theo dõi hiệu quả kênh mạng xã hội.
SocialHub <b>không tự động đăng bài</b> và <b>không tự trả lời khách hàng</b> thay chủ kênh; người dùng tự kiểm duyệt, tải về và đăng tải nội dung.</p>
<h2>2. Quyền & trách nhiệm của người dùng</h2>
<ul>
<li>Không sử dụng hệ thống để tạo nội dung giả mạo người thật (deepfake), xâm phạm bản quyền/thương hiệu bên thứ ba, lừa đảo hoặc vi phạm pháp luật Việt Nam.</li>
<li>Chịu trách nhiệm cuối cùng về mọi nội dung đã chốt và đăng lên các nền tảng mạng xã hội.</li>
<li>Bảo mật tài khoản đăng nhập và phân quyền thành viên trong workspace của mình.</li>
</ul>
<h2>3. Gói dịch vụ, Credit & Hoàn credit</h2>
<ul>
<li>Mọi tác vụ tạo giọng đọc/video đều hiển thị <b>báo giá credit trước</b> khi thực hiện.</li>
<li>Khi hệ thống lỗi kỹ thuật hoặc quá thời gian xử lý, credit đã giữ tạm sẽ được <b>hoàn 100% tự động</b> vào sổ credit của workspace.</li>
<li>Chính sách làm lại: lần làm lại đầu tiên miễn phí khi giữ nguyên độ dài và chất lượng; đổi cấu hình hoặc từ lần thứ 3 tính phí theo bảng giá hiện hành.</li>
<li>File giọng đọc/video được lưu trữ trên máy chủ tối đa theo thời hạn cấu hình (mặc định 90 ngày); người dùng cần tải về để lưu trữ lâu dài.</li>
</ul>
<h2>4. Chấm dứt & giới hạn trách nhiệm</h2>
<p>Ban quản trị có quyền tạm khóa tài khoản vi phạm điều khoản an toàn hoặc có hành vi lạm dụng hệ thống. Mọi thắc mắc hoặc khiếu nại vui lòng liên hệ quản trị viên hệ thống.</p>
</main></body></html>"""


def privacy_html():
    return f"""<!doctype html><html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Chính sách bảo mật — SocialHub</title><style>{_LEGAL_CSS}</style></head><body><main>
<h1>Chính sách bảo mật & Bảo vệ dữ liệu cá nhân</h1>
<div class="meta">Tuân thủ Nghị định 13/2023/NĐ-CP về bảo vệ dữ liệu cá nhân · <a href="/">← Quay lại ứng dụng</a> · <a href="/legal/terms">Điều khoản sử dụng</a></div>
<h2>1. Dữ liệu chúng tôi thu thập</h2>
<ul>
<li>Thông tin tài khoản: họ tên, địa chỉ email, mật khẩu (lưu dạng hàm băm PBKDF2-SHA256, không lưu bản rõ).</li>
<li>Dữ liệu dự án & nội dung do người dùng chủ động tạo trong workspace (hồ sơ thương hiệu, lịch bài, kịch bản, file media).</li>
<li>Token OAuth chỉ đọc (nếu người dùng chủ động bấm "Kết nối kênh"): được mã hóa đối xứng Fernet/AES trước khi lưu trữ. <b>Chúng tôi không bao giờ yêu cầu hay lưu mật khẩu mạng xã hội của bạn.</b></li>
</ul>
<h2>2. Mục đích sử dụng & tách bạch dữ liệu</h2>
<ul>
<li>Dữ liệu được tách bạch hoàn toàn theo từng workspace; người ngoài workspace không thể xem hay truy cập.</li>
<li>Khi người dùng sử dụng tính năng AI (viết kịch bản, tạo giọng đọc, tạo video), nội dung yêu cầu được gửi qua API chính thức của các nhà cung cấp (Anthropic, ElevenLabs, Google Veo) chỉ để xử lý tác vụ đó.</li>
</ul>
<h2>3. Quyền của chủ thể dữ liệu (Nghị định 13/2023/NĐ-CP)</h2>
<ul>
<li>Quyền được biết, truy cập, chỉnh sửa dữ liệu cá nhân trong mục Tài khoản.</li>
<li>Quyền rút lại sự đồng ý và ngắt kết nối OAuth bất kỳ lúc nào (token bị xóa ngay lập tức khỏi cơ sở dữ liệu).</li>
<li>Quyền yêu cầu xóa tài khoản và dữ liệu liên quan.</li>
</ul>
<h2>4. Bảo mật & sao lưu</h2>
<p>Hệ thống áp dụng kết nối mã hóa HTTPS, sao lưu cơ sở dữ liệu tự động hằng ngày và lưu nhật ký kiểm toán truy cập.</p>
</main></body></html>"""
