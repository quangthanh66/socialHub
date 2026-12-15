Hãy đóng gói dự án đang mở thành 1 file .zip để import vào SocialHub (công cụ quản lý nội dung của team).
SocialHub đọc tự động file `du_an.md` trong gói, nên phải làm ĐÚNG MẪU dưới đây. Làm lần lượt các bước, không bỏ bước nào.

## BƯỚC 1: Đọc dự án
Đọc hết tài liệu trong thư mục dự án (README, CLAUDE.md, AGENTS.md, các file .md khác, package.json, script...) để nắm:
tên kênh/dự án, các kênh mạng xã hội THẬT của dự án, nội dung, cách sản xuất, công cụ, ai làm gì.
Chỉ ghi điều có thật trong tài liệu hoặc người dùng xác nhận. Chỗ nào không biết thì ghi đúng chữ `[cần bổ sung]`, không đoán, không bịa.
Không biết chắc kênh nào đang có hoặc link/@handle của kênh: HỎI người dùng trước khi viết.

## BƯỚC 2: Tạo file `du_an.md` ở thư mục gốc của dự án, đúng khung sau
(Giữ nguyên các dòng tiêu đề `#`, `##`. Thay phần trong < > bằng nội dung thật. Viết tiếng Việt, ngắn gọn, dạng gạch đầu dòng.)

```
# <Tên kênh/dự án, ngắn, đúng tên hiển thị. KHÔNG viết "Hướng dẫn...", "Dự án:", không ngoặc kép>

## Kênh
- Facebook: <link trang, vd https://facebook.com/ten-trang>
- Instagram: @<tên tài khoản>
- TikTok: @<tên tài khoản>
- YouTube: <link kênh, vd https://youtube.com/@ten-kenh>

## Giới thiệu
- <Dự án làm gì, sản phẩm/chủ đề chính>
- <Khách hàng/người xem mục tiêu>
- <Link web, email công khai nếu có>

## Kênh & tuyến nội dung
- <Mỗi kênh đăng gì, định dạng gì (video ngắn, carousel...), bao nhiêu bài/tuần>

## Giọng văn
- <Xưng hô, phong cách, emoji>

## Quy tắc nội dung
- <Giờ đăng, hashtag, độ dài video, điều bắt buộc trong mỗi bài, ai phải duyệt trước khi đăng>

## Mục tiêu hiện tại
- <Mục tiêu đo được, vd +1.000 follower TikTok tháng này>

## Cách sản xuất nội dung
- Loại nội dung: <vd Video ngắn TikTok/Reels>
  - Người phụ trách: <tên>
  - Công cụ: <code trong thư mục nào / CapCut / Canva / ...>
  - Cần cài trên máy: <phần mềm + phiên bản, lệnh cài đặt>
  - Cách làm: <từng bước: sửa file nào, chạy lệnh gì, file ra ở đâu>
  - Tài khoản/khóa cần có: <CHỈ tên biến, vd ELEVENLABS_API_KEY. Không ghi giá trị>
  - Đầu ra: <định dạng, kích thước, độ dài>
- Loại nội dung: <loại khác, làm tương tự>

## Tài nguyên trong gói
- `<thư mục>/`: <chứa gì, dùng làm gì>

## Điều cần tránh
- <...>
```

QUY TẮC BẮT BUỘC cho mục `## Kênh` (SocialHub đọc kênh từ đây):
1. Chỉ ghi kênh CỦA DỰ ÁN NÀY. Kênh không có thì XÓA dòng đó. Không để lại giá trị mẫu như `ten-trang`, `ten_tai_khoan`.
2. Mỗi kênh 1 dòng, đúng dạng `- Tên nền tảng: giá trị`. Tên nền tảng viết đúng: Facebook, Instagram, TikTok, YouTube.
   Giá trị là link đầy đủ hoặc `@handle`. Không dùng bảng, không viết câu mô tả trên dòng này.
3. Dùng chung 1 handle cho mọi nền tảng thì vẫn viết đủ từng dòng riêng (vd `- TikTok: @abc` và `- Instagram: @abc`).
4. KHÔNG đặt link kênh của người khác (kênh tham khảo, đối thủ, kênh mẫu) trong mục Kênh.
   Nếu cần nhắc ở chỗ khác trong file, ghi rõ chữ "tham khảo" hoặc "đối thủ" trên cùng dòng đó.

Mục `## Cách sản xuất nội dung` là QUAN TRỌNG NHẤT: người khác hoặc Claude ở máy khác đọc xong phải làm tiếp được ngay,
không cần hỏi lại. Mỗi người/mỗi loại nội dung có cách làm khác nhau thì ghi riêng từng mục.

## BƯỚC 3: Tự kiểm tra `du_an.md`
- Nếu bạn có công cụ MCP `check_project_md` (của SocialHub): gọi nó với TOÀN BỘ nội dung du_an.md.
  Sửa cho tới khi `ok = true`, `name` đúng tên dự án, và `channels` có đủ, đúng các kênh thật. Đọc cả `warnings` và sửa nếu được.
- Nếu không có công cụ đó, tự kiểm tra từng ý:
  [ ] Dòng đầu tiên là `# Tên dự án` (tên thật, không phải "Tên dự án")
  [ ] Có đủ các mục: `## Kênh`, `## Giới thiệu`, `## Cách sản xuất nội dung` (và nên có các mục còn lại của khung)
  [ ] Mỗi kênh thật có 1 dòng `- Nền tảng: link hoặc @handle`, không còn giá trị mẫu, không có kênh người khác
  [ ] Không có mật khẩu, khóa API, token thật trong file
  [ ] Lưu file mã UTF-8

## BƯỚC 4: Nén thành 1 file .zip
- Tên file: tên dự án không dấu, nối bằng gạch ngang, vd `sep-nhat-noi-gi.zip`. Đặt ở thư mục CHA của dự án (không đặt bên trong dự án).
- Trong zip, `du_an.md` phải nằm ở gốc (hoặc ngay trong 1 thư mục dự án duy nhất).
- ĐƯA VÀO: `du_an.md` + mọi thứ cần để sản xuất tiếp: code, script, template, ảnh, font, nhạc, kịch bản, tài liệu .md.
- KHÔNG ĐƯA VÀO:
  - File chứa bí mật: `.env`, `.env.*` (trừ `.env.example`), `*.pem`, `*.key`, `credentials*.json`, `token*.json`, `client_secret*.json`.
    Cần thì tạo `.env.example` chỉ có tên biến.
  - Thư mục cài lại được: `node_modules`, `.venv`, `venv`, `__pycache__`, `.git`, `.next`, `dist`, `build`, `.cache`.
  - File đầu ra nặng tạo lại được (vd thư mục `out/`, video đã render), trừ khi người dùng muốn giữ.
- Nên nén bằng script (Python, Node hoặc PowerShell) có bộ lọc rõ ràng thay vì nén cả thư mục.
  Xong thì LIỆT KÊ lại nội dung file zip để chắc chắn: có `du_an.md`, không có các mục bị cấm ở trên. Dung lượng nên dưới 500 MB.

## BƯỚC 5: Báo lại cho người dùng (ngắn gọn)
- Đường dẫn file .zip và dung lượng.
- Tên dự án và danh sách kênh đã ghi trong `du_an.md`.
- Các chỗ còn `[cần bổ sung]` (để người dùng điền sau trong SocialHub).
- Nhắc: vào SocialHub, bấm "Import dự án (.md / .zip)", chọn file zip, kiểm tra bảng thông tin rồi bấm Xác nhận.
