# HANDOFF: Dự án SocialHub (Tool MKT Auto)

> Đọc file này trước. Đây là bản tóm tắt để một AI/dev khác tiếp tục dự án.
> Tài liệu kèm theo: `01_ARCHITECTURE.md` (kỹ thuật), `02_ROADMAP.md` (việc còn lại, rủi ro), `../README.md` (hướng dẫn cài đặt cho người dùng).
> Ngày bàn giao: 11/12/2026. Ngôn ngữ người dùng: **tiếng Việt**.

## 1. Bối cảnh

- SocialHub là tool độc lập, **không gắn với thương hiệu hay website cụ thể nào**. Thông tin từng thương hiệu (brand) do người dùng tự khai báo trong `config/accounts.yaml` và file kiến thức trong `knowledge/`.
- Người dùng cần quản lý nhiều kênh **TikTok, Facebook Fanpage, Instagram, YouTube** và dùng Claude để chăm sóc khách hàng (trả lời comment, tin nhắn).

## 2. Yêu cầu của người dùng (đã chốt)

Build **từ đầu** một tool chạy 24/7 trên **một máy Windows** với các chức năng:
1. Quản lý nhiều kênh trên **Facebook Page, Instagram, TikTok, YouTube**
2. Quản lý lịch đăng bài (lên lịch, tự đăng)
3. Dashboard tiến độ
4. Báo cáo traffic
5. Tự trả lời comment
6. Tự trả lời tin nhắn
7. Kết nối với Claude để làm các việc tương tác với khách hàng

Chế độ trả lời tự động đã chọn: **Claude tự trả lời câu dễ, chuyển câu khó cho người** (kèm bản nháp).

## 3. Nguyên tắc kỹ thuật

Nguyên tắc kỹ thuật cốt lõi: **chỉ dùng API chính thức + polling** (không tự động hóa trình duyệt, không dùng webhook). Vì vậy máy ở nhà/văn phòng không cần IP công khai hay tunnel. Không tự động hóa trình duyệt vì dễ bị checkpoint/khóa tài khoản và vi phạm điều khoản nền tảng.

## 4. Trạng thái hiện tại (v1)

Đã build xong và chạy được ở **chế độ demo**. Mã nguồn nằm trong thư mục `socialhub/`.

**Đã kiểm tra (trong môi trường Linux, dữ liệu demo):**
- Server khởi động; scheduler chạy 3 việc nền (đăng bài, quét hộp thư, thu số liệu)
- Tạo bài: đăng ngay, hẹn giờ (giờ VN được đổi sang UTC), lưu nháp, đăng → trạng thái published
- Quét hộp thư: lần đầu chỉ ghi nhận (`seen_initial`), từ lần sau thì xử lý; nhân viên trả lời thủ công; bỏ qua
- Luồng Claude `decide()` với client giả lập (phân tích kết quả tool_use)
- Các API tổng quan / báo cáo / nhật ký; giao diện dashboard (đã chụp màn hình 3 tab, không có lỗi JS)
- MCP server liệt kê đủ 10 tool và gọi API thành công

**CHƯA kiểm tra:**
- Chưa chạy trên Windows thật (các file .bat)
- Chưa gọi Claude API thật (môi trường build không có API key)
- **Chưa kết nối tài khoản thật nào** (Meta, YouTube, TikTok). Code adapter viết theo tài liệu API, có thể cần sửa field/quyền khi chạy thật

**Người dùng chưa làm:** điền `knowledge/brand.md`, tạo app Meta, Google Cloud project, app TikTok, và điền `config/accounts.yaml`.

### Cập nhật 11/12/2026 (kiểm tra trên máy Windows của người dùng)
- ✅ Mã nguồn đã chép sang máy Windows (`Downloads\socialhub`), Windows 10 Pro
- ✅ Máy đã có Python **3.14.3** (đạt yêu cầu 3.11+). Lưu ý: bản rất mới, một số thư viện có thể chưa có bản cài sẵn → nếu `install.bat` lỗi khi cài thư viện thì cài thêm Python 3.12 và dùng bản đó
- ⏳ Chưa chạy `install.bat`: chưa có `.venv`, chưa có `.env`, thư mục `data/` còn trống (chưa khởi động server lần nào)
- ⏳ `knowledge/brand.md` vẫn là mẫu, chưa điền thông tin thật
- ⏳ `config/accounts.yaml` vẫn chỉ có brand demo, chưa có tài khoản thật

## 5. Ràng buộc quan trọng (phải tuân thủ)

- Không tự ý dùng dữ liệu khách hàng ngoài những gì tool cần để trả lời.
- Claude không được hứa giảm giá hay khuyến mãi khi trả lời khách, chỉ dùng thông tin có trong file kiến thức.
- TikTok: API công khai **không** cho đọc/trả lời comment hay tin nhắn. Đừng hứa với người dùng chức năng này qua API chính thức.
- Messenger chỉ cho trả lời trong 24 giờ kể từ tin nhắn cuối của khách. Instagram bắt buộc có `media_url` công khai.
- Không tự động hóa trình duyệt hoặc scrape mạng xã hội (lý do ở mục 3).

## 6. Bước tiếp theo đề xuất

1. Người dùng cài trên Windows, chạy thử bản demo
2. Điền file kiến thức thật (giá, FAQ, chính sách) → thêm `ANTHROPIC_API_KEY` → kiểm tra Claude trả lời với brand demo
3. Kết nối **Facebook Page trước** (dễ nhất), xem tab Nhật ký, sửa lỗi adapter nếu có
4. Sau đó Instagram → YouTube → TikTok (TikTok cần gửi app đi audit)
5. Xem thêm backlog trong `02_ROADMAP.md`
