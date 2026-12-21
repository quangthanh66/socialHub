# Hướng dẫn đưa SocialHub lên VPS & Mở bán

## 1. Cấu hình VPS tối thiểu khuyến nghị
- Hệ điều hành: **Ubuntu 22.04 LTS** hoặc **24.04 LTS**
- Cấu hình ban đầu (10–100 khách): **2 vCPU · 4 GB RAM · 60 GB SSD** (tăng ổ đĩa khi lượng video nhiều; file media tự xóa sau 90 ngày).
- Trỏ bản ghi DNS `A` của tên miền (vd `app.tenmien.vn`) về IP công khai của VPS trước khi cài để Caddy tự cấp SSL.

## 2. Cài đặt tự động (1 lệnh)
SSH vào VPS rồi clone repo và chạy script cài đặt:
```bash
git clone https://github.com/quangthanh66/socialHub.git /opt/socialhub
cd /opt/socialhub
sudo bash deploy/install_vps.sh app.tenmien.vn
```
Script tự động:
1. Cài Python 3, `ffmpeg`, Caddy (HTTPS Let's Encrypt tự động gia hạn), tường lửa UFW (chỉ mở cổng 22, 80, 443).
2. Cài thư viện trong `.venv`, tạo `.env` với `PUBLIC_URL=https://app.tenmien.vn`.
3. Tạo dịch vụ nền `systemd` (`socialhub.service`) tự chạy lại khi khởi động máy hoặc lỗi.
4. Kiểm tra `/healthz`.

## 3. Điền các khóa API & mở bán
Mở file cấu hình trên VPS:
```bash
sudo nano /opt/socialhub/.env
```
Điền các khóa thật (xem chú thích chi tiết trong `.env.example`):
- **Email (SMTP):** `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM`
- **Thanh toán PayOS:** `PAYOS_CLIENT_ID`, `PAYOS_API_KEY`, `PAYOS_CHECKSUM_KEY` (vào Cài đặt → Bảng giá → bấm **Đăng ký với PayOS**)
- **Claude API:** `ANTHROPIC_API_KEY` (tùy chọn `AI_MODEL=claude-sonnet-5-5` để tiết kiệm ~50%)
- **Giọng đọc & Video:** `ELEVENLABS_API_KEY`, `GEMINI_API_KEY`
- **OAuth kênh (tùy chọn):** `META_APP_ID`/`META_APP_SECRET`, `GOOGLE_OAUTH_CLIENT_ID`/`GOOGLE_OAUTH_CLIENT_SECRET`, `TIKTOK_CLIENT_KEY`/`TIKTOK_CLIENT_SECRET`

Khởi động lại sau khi sửa `.env`:
```bash
sudo systemctl restart socialhub
```

## 4. Giám sát & Sao lưu
- **Giám sát uptime miễn phí:** đăng ký UptimeRobot / Better Stack, trỏ HTTP check về `https://app.tenmien.vn/healthz` (kiểm tra mỗi 5 phút, báo email/Telegram nếu mất kết nối).
- **Trang giám sát nội bộ:** đăng nhập tài khoản quản trị đầu tiên → **Cài đặt → 🖥️ Giám sát VPS & Checklist sẵn sàng mở bán** để xem điểm sẵn sàng, dung lượng ổ đĩa/DB/media và lỗi 24 giờ gần nhất.
- **Sao lưu hằng ngày:** hệ thống tự sao lưu SQLite + `knowledge/` lúc 03:00 sáng giờ VN vào `/opt/socialhub/data/backups/`.
- **Sao lưu ngoài VPS (khuyến nghị):** cài `rclone` và gắn cron chạy `deploy/backup_offsite.sh` lúc 03:30 sáng.
- **Lưu ý bảo mật khóa mã hóa:** lưu riêng 1 bản dự phòng của file `/opt/socialhub/data/vault.key` ở nơi an toàn (khóa này không nằm trong file zip sao lưu).

## 5. Cập nhật phiên bản mới
```bash
sudo bash /opt/socialhub/deploy/update_vps.sh
```
Xem nhật ký chạy trực tiếp khi cần chẩn đoán:
```bash
sudo journalctl -u socialhub -f
```
