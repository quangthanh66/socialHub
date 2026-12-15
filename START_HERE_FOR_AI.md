# Dành cho AI tiếp nhận dự án

Bạn đang tiếp nhận dự án **SocialHub**: tool tự build, chạy 24/7 trên một máy Windows, để **quản lý công việc marketing** cho nhiều kênh Facebook Page, Instagram, YouTube và TikTok, có **Claude hỗ trợ qua MCP**. Tool không đăng bài và không trả lời khách.

Đọc theo thứ tự:
1. `docs/00_HANDOFF.md`: bối cảnh, yêu cầu, quyết định, trạng thái, **ràng buộc bắt buộc**
2. `docs/01_ARCHITECTURE.md`: kiến trúc, schema, API, tool MCP
3. `docs/02_ROADMAP.md`: việc còn lại và rủi ro
4. `docs/03_CLAUDE_BROWSER_STATS.md`: quy tắc khi Claude đọc số liệu qua trình duyệt
5. `README.md`: hướng dẫn cài đặt cho người dùng (tiếng Việt)

Quy ước:
- Trả lời người dùng bằng **tiếng Việt**, ngắn gọn, dễ làm theo (người dùng không phải lập trình viên chuyên nghiệp).
- Không thêm chức năng đăng bài hay tương tác trên mạng xã hội khi người dùng chưa yêu cầu rõ.
- Đọc số liệu qua trình duyệt chỉ trong phạm vi `docs/03_CLAUDE_BROWSER_STATS.md`.
- Không tự ý dùng dữ liệu khách hàng.
- Giữ cấu trúc code hiện có; thêm nguồn số liệu mới bằng một adapter kế thừa `app/platforms/base.py`.
