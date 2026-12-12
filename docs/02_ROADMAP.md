# Roadmap, việc còn lại và rủi ro

## Ưu tiên 1: Đưa vào chạy thật
- [x] Chép mã nguồn sang máy Windows, xác nhận có Python (3.14.3), 11/12/2026
- [ ] Chạy thử trên Windows thật (install.bat, start.bat, autostart)
- [ ] Điền `knowledge/brand.md` bằng thông tin thật (giới thiệu, giá, FAQ, thanh toán)
- [ ] Kiểm tra Claude API thật với file kiến thức thật; tinh chỉnh prompt `RULES` trong `claude_agent.py` theo câu hỏi thực tế của khách
- [ ] Kết nối Facebook Page → sửa adapter nếu field/quyền lệch → rồi đến Instagram, YouTube, TikTok
- [ ] Hướng dẫn hoặc viết script lấy token Meta dài hạn và chạy OAuth TikTok (hiện người dùng phải tự làm)

## Ưu tiên 2: Tính năng nên có
- [ ] Lịch dạng calendar (xem theo tuần/tháng), kéo thả để đổi giờ
- [ ] Tự upload media lên kho công khai để có `media_url` cho Instagram (ví dụ Cloudflare R2/S3)
- [ ] Số liệu theo từng bài (view/like/comment mỗi bài), báo cáo tuần xuất PDF/gửi email
- [ ] Gắn nhãn cho khách và lưu lịch sử hội thoại để Claude có ngữ cảnh khi trả lời tin nhắn nhiều lượt (hiện mỗi tin nhắn xử lý độc lập)
- [ ] Thông báo khi có mục `escalated` (Telegram/Zalo/email)
- [ ] Quét comment ở bài cũ hơn 10 bài gần nhất; phân trang

## Rủi ro và giới hạn đã biết
- Meta App Review, Business Verification và chính sách 24 giờ của Messenger
- Meta hay khai tử metric Insights → các metric này được làm dạng tùy chọn và bỏ qua khi lỗi
- YouTube quota 10.000 đơn vị/ngày (mỗi upload khoảng 1.600)
- TikTok: chưa audit thì chỉ đăng chế độ riêng tư; không có API comment/tin nhắn; PULL_FROM_URL cần domain đã xác minh
- Polling (không dùng webhook): trễ tối đa bằng `POLL_INTERVAL_MINUTES`; nhiều kênh thì cần để ý rate limit
- Token lưu dạng text trong `config/accounts.yaml` và `data/`, máy chạy cần được bảo vệ
- Chi phí Claude tăng theo lượng comment/tin nhắn; spam cũng tốn 1 lần gọi API
