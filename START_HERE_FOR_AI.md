# Dành cho AI tiếp nhận dự án

Bạn đang tiếp nhận dự án **SocialHub**: tool tự build, chạy 24/7 trên một máy Windows, để quản lý các kênh Facebook Page, Instagram, YouTube và TikTok của người dùng, có Claude tự trả lời khách.

Đọc theo thứ tự:
1. `docs/00_HANDOFF.md`: bối cảnh, yêu cầu, quyết định, trạng thái, **ràng buộc bắt buộc**
2. `docs/01_ARCHITECTURE.md`: kiến trúc, schema, API
3. `docs/02_ROADMAP.md`: việc còn lại và rủi ro
4. `README.md`: hướng dẫn cài đặt cho người dùng (tiếng Việt)

Quy ước:
- Trả lời người dùng bằng **tiếng Việt**, ngắn gọn, dễ làm theo (người dùng không phải lập trình viên chuyên nghiệp).
- Chỉ dùng API chính thức của nền tảng; không tự động hóa trình duyệt hay scrape mạng xã hội.
- Giữ cấu trúc code hiện có; thêm nền tảng mới bằng cách tạo một adapter kế thừa `app/platforms/base.py`.
