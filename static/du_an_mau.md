# Tên dự án

## Kênh
- Facebook: https://facebook.com/ten-trang
- Instagram: @ten_tai_khoan
- TikTok: @ten_tai_khoan
- YouTube: https://youtube.com/@ten-kenh
(Xoá dòng kênh dự án không có.)

## Giới thiệu
- Dự án/thương hiệu làm gì, ở đâu.

## Ngành hàng
- Vd: Đồ uống, quán cà phê.

## Khách hàng mục tiêu
- Độ tuổi, nghề nghiệp, sở thích, nơi ở.

## Sản phẩm / Dịch vụ
- Sản phẩm/dịch vụ chủ lực.

## Điểm khác biệt
- Vì sao khách chọn mình thay vì nơi khác.

## Kênh & tuyến nội dung
- Mỗi kênh đăng gì, bao nhiêu bài/tuần.

## Giọng văn
- Xưng hô (vd: xưng "mình", gọi khách là "bạn").
- Phong cách: vui vẻ / chuyên nghiệp / ấm áp... Số emoji tối đa mỗi bài.

## Quy tắc nội dung
- Giờ đăng ưu tiên.
- Hashtag cố định.
- Điều bắt buộc trong mỗi bài (vd: ghi rõ thời gian khuyến mãi).

## Mục tiêu hiện tại
- Vd: +1.000 follower TikTok trong tháng này.

## Cách sản xuất nội dung
(Mỗi loại nội dung một mục. Ghi đủ để người khác hoặc Claude ở máy khác làm tiếp được.)
- Loại nội dung: vd Video ngắn TikTok/Reels
  - Người phụ trách: vd Lan
  - Công cụ: vd Remotion (code trong thư mục `video/`), CapCut, Canva, Python, ElevenLabs...
  - Cần cài trên máy: vd Node.js 20, ffmpeg. Lệnh cài: `npm install` trong thư mục `video/`
  - Cách làm: vd sửa `video/data/tap.json`, chạy `npm run render`, file ra ở `video/out/`
  - Tài khoản/khóa cần có: vd ELEVENLABS_API_KEY (mỗi máy tự giữ trong file .env, KHÔNG để trong gói)
  - Đầu ra: định dạng, kích thước (vd MP4 1080x1920, 30-60 giây)
- Loại nội dung: vd Ảnh carousel Instagram
  - Người phụ trách / Công cụ / Cách làm / Đầu ra: ...

## Tài nguyên trong gói
(Khi import bằng file .zip: mô tả các thư mục chính.)
- `video/`: code tạo video
- `assets/`: logo, font, nhạc nền
- `scripts/`: kịch bản đã làm

## Điều cần tránh
- Không tự đưa giá, mã giảm giá khi chưa được duyệt.
- Không so sánh, chê đối thủ.
