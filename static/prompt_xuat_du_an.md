Hãy đóng gói dự án này để import vào SocialHub (công cụ quản lý nội dung của team). Làm đúng các bước:

1. Tạo file `du_an.md` ở thư mục gốc của gói, theo đúng mẫu dưới đây. Viết tiếng Việt, ngắn gọn, chỉ ghi điều có thật; chỗ nào chưa biết thì ghi `[cần bổ sung]`, không bịa.
   - Dòng đầu: `# <Tên dự án>`
   - `## Kênh`: mỗi kênh 1 dòng đúng dạng `- Facebook: <link>`, `- Instagram: @<tên>`, `- TikTok: @<tên>`, `- YouTube: <link>`. Kênh không có thì bỏ dòng.
   - `## Giới thiệu`: dự án làm gì, sản phẩm chủ lực, khách hàng mục tiêu.
   - `## Kênh & tuyến nội dung`: mỗi kênh đăng gì, bao nhiêu bài/tuần.
   - `## Giọng văn`: xưng hô, phong cách, emoji.
   - `## Quy tắc nội dung`: giờ đăng, hashtag cố định, điều bắt buộc.
   - `## Mục tiêu hiện tại`.
   - `## Cách sản xuất nội dung`: QUAN TRỌNG NHẤT. Với MỖI loại nội dung (video ngắn, video dài, carousel, ảnh...) ghi rõ:
     người phụ trách; công cụ (code trong thư mục nào, hay CapCut/Canva/...); phần mềm cần cài trên máy (kèm phiên bản và lệnh cài);
     cách làm từng bước (sửa file nào, chạy lệnh gì, file ra ở đâu); tài khoản/khóa API cần có (CHỈ ghi tên biến, không ghi giá trị);
     định dạng đầu ra (kích thước, độ dài). Mục tiêu: người khác hoặc Claude ở máy khác đọc xong làm tiếp được ngay.
   - `## Tài nguyên trong gói`: mô tả các thư mục chính trong gói.
   - `## Điều cần tránh`.
2. Gom vào 1 file `.zip`: file `du_an.md` + mọi thứ cần để sản xuất tiếp (code tạo video, template, ảnh, font, nhạc, kịch bản mẫu...).
3. KHÔNG đưa vào gói: file `.env` hay bất kỳ file chứa mật khẩu/khóa API/token (thay bằng `.env.example` chỉ có tên biến),
   thư mục `node_modules`, `.venv`, `.git`, file video/ảnh đầu ra quá lớn không cần dùng lại.
4. Báo lại cho tôi: đường dẫn file .zip, dung lượng, và danh sách chỗ còn `[cần bổ sung]`.
