# Hướng dẫn bung & chạy SocialHub trên máy chủ nội bộ

Tài liệu này dùng cho **máy chủ nội bộ** (máy có đăng nhập sẵn tài khoản Claude Code, Google Flow, Voice GPU local).
Có thể làm tay bằng 3 lệnh bên dưới, **hoặc mở Claude Code trên máy chủ và bảo: *"Đọc file DEPLOY_NOI_BO.md và chạy giúp tôi"*.**

---

## 1. Kéo code mới nhất từ GitHub
- **Nếu lần đầu tải về máy chủ:**
  ```cmd
  git clone https://github.com/quangthanh66/socialHub.git
  cd socialHub
  ```
- **Nếu đã có sẵn thư mục `socialHub` trên máy chủ:**
  ```cmd
  cd socialHub
  git pull origin main
  ```

## 2. Bung dự án & chạy ngay (1 lệnh duy nhất)
- **Chạy cho máy chủ & mạng nội bộ (`http://localhost:8800`):**
  ```cmd
  run.cmd
  ```
- **Chạy + tự mở link HTTPS công khai miễn phí (Cloudflare Tunnel, không cần thẻ Visa) để mọi nhân viên từ xa / điện thoại đều vào được:**
  ```cmd
  run_public.cmd
  ```

`run.cmd` tự động làm hết các bước sau:
1. Kiểm tra & tự cài **Python 3.12** và **ffmpeg** (qua `winget`) nếu máy chưa có.
2. Tạo môi trường ảo `.venv` và cài đầy đủ thư viện trong `requirements.txt`.
3. Tạo file `.env` mặc định với **`INTERNAL_MODE=1`** (ẩn thanh toán/credit/workspace, mọi nhân viên đăng nhập đều xem & xử lý được toàn bộ dự án/kênh).
4. Tự khởi động SocialHub tại `http://localhost:8800` (tự bật lại nếu crash).

## 3. Tận dụng Claude + Voice GPU local có sẵn trên máy chủ (KHÔNG cần API key)
- **Claude Core tự động xử lý trọn gói:** chỉ cần máy chủ đã đăng nhập sẵn lệnh `claude` (Claude Code). Ở chế độ nội bộ (`INTERNAL_MODE=1`), Claude Core tự động được phép dùng các công cụ/script/MCP đã cài sẵn trên máy chủ (Voice GPU, Google Flow, ffmpeg…) để tự làm trọn gói khi nhân viên ra lệnh từ tab **💬 Yêu cầu & Chat AI**, tự gắn video/audio thành phẩm (`attach_media`) và báo cáo ngay trên giao diện — **không cần `ANTHROPIC_API_KEY`**.
- **Voice GPU local (tùy chọn cho nút Tạo giọng trên UI):** mở file `.env`, bỏ dấu `#` và điền địa chỉ server TTS local trên máy, ví dụ:
  ```env
  LOCAL_VOICE_URL=http://127.0.0.1:8001/v1/audio/speech
  ```
- **Google Flow local (tùy chọn):** nếu có bridge local tạo video, điền `GOOGLE_FLOW_URL=...` trong `.env`.
- **Google Drive dự án (tùy chọn):** nếu muốn gắn Google Drive (`drive.file`), điền `GOOGLE_OAUTH_CLIENT_ID` và `GOOGLE_OAUTH_CLIENT_SECRET` vào `.env`.
- Sau khi sửa `.env`, đóng cửa sổ `run.cmd` và mở lại để áp dụng.

## 4. Vào sử dụng
1. Khi chạy `run.cmd`, màn hình sẽ in sẵn cả 2 link:
   - Trên máy chủ: `http://localhost:8800`
   - Cho nhân viên trong cùng Wi-Fi/LAN: `http://<IP-máy-chủ>:8800` (mặc định đã bật sẵn `HOST=0.0.0.0`)
   - Nếu có nhân viên làm từ xa: chạy `run_public.cmd` để lấy link `https://*.trycloudflare.com` miễn phí.
2. **Tài khoản đầu tiên đăng ký** sẽ tự động là **Quản trị hệ thống**.
3. Các nhân viên khác tự bấm **Đăng ký** là vào làm chung toàn bộ dự án/kênh ngay, không cần mời workspace.
4. Vào tab **💬 Yêu cầu & Chat AI** ngay trên menu chính để chat trực tiếp với Claude Core (hỏi đáp, thêm/sửa task, lên lịch, viết kịch bản — kết quả văn bản & video đã tạo xong hiện trực tiếp trên màn hình).

## 5. Cập nhật khi có tính năng mới từ GitHub
```cmd
git pull origin main
run.cmd
```
*(Toàn bộ dữ liệu trong `data/` và cấu hình `.env` luôn được giữ nguyên, không bị ghi đè khi `git pull`.)*
