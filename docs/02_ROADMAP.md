# Roadmap, việc còn lại và rủi ro

## Đã xong
- [x] v1: đăng bài + tự trả lời khách (đã bỏ ngày 12/12/2026, xem lý do ở `00_HANDOFF.md` mục 3)
- [x] Chép mã nguồn sang máy Windows, cài được trên Python 3.14.3, sửa lỗi in tiếng Việt, 11–12/12/2026
- [x] Đưa code lên GitHub (repo private `socialHub`)
- [x] v2: quản lý công việc, chiến dịch, lịch nội dung, số liệu (API + nhập tay + CSV + Claude qua trình duyệt), MCP 16 tool, 12/12/2026

## Ưu tiên 1: Đưa vào dùng thật
- [ ] Người dùng khai báo brand/kênh thật, điền `knowledge/brand.md`
- [ ] Kết nối MCP vào Claude Desktop/Claude Code và thử các luồng chính
- [ ] Thử import CSV thật từ TikTok Studio; chỉnh `import_stats` theo tên cột/định dạng ngày thật
- [ ] Thử luồng Claude in Chrome đọc trang thống kê thật (`03_CLAUDE_BROWSER_STATS.md`)
- [ ] (Tùy chọn) Kết nối API Facebook/Instagram/YouTube, kiểm tra tab Nhật ký
- [ ] Chạy `setup_autostart.bat`

## Ưu tiên 2: Tính năng nên có
- [ ] Kéo thả thẻ trên kanban và lịch nội dung
- [ ] Bình luận/ghi chú trong từng công việc; lịch sử thay đổi
- [ ] Danh sách thành viên (thay cho ô nhập tên tự do), lọc "việc của tôi"
- [ ] Số liệu theo từng bài (nhập link bài → lượt xem/tương tác)
- [ ] Báo cáo tuần xuất PDF/gửi email; thông báo việc quá hạn (Telegram/Zalo/email)
- [ ] Import lịch nội dung từ CSV/Google Sheet
- [ ] Mẫu checklist cho từng loại chiến dịch

## Rủi ro và giới hạn đã biết
- Đọc số liệu qua trình duyệt: vi phạm điều khoản nếu lạm dụng; dễ hỏng khi nền tảng đổi giao diện; cần máy bật và Chrome còn đăng nhập
- YouTube app ở chế độ Testing: token hết hạn sau 7 ngày, phải đăng nhập lại (muốn bỏ thì xin Google xác minh app)
- Meta hay khai tử metric Insights → các metric này được làm dạng tùy chọn và bỏ qua khi lỗi
- Token lưu dạng text trong `config/accounts.yaml` và `data/`, máy chạy cần được bảo vệ
- Không có phân quyền người dùng: ai mở được dashboard là sửa được mọi thứ (chỉ có một mật khẩu chung tùy chọn)
