# SocialHub SaaS: kế hoạch nâng cấp thành tool kinh doanh

Đã chốt (2026-12-17): dùng **API chính thức** (Claude API, ElevenLabs API, Veo API), chạy trên **cloud/VPS** có tên miền + HTTPS,
**nâng cấp thẳng repo SocialHub**, **cổng thanh toán tự động** ngay từ đầu.

Nguyên tắc giữ nguyên: tool **không tự đăng bài**, không trả lời khách thay chủ kênh; người dùng tải về và tự đăng.
Tool **không bao giờ nhận mật khẩu mạng xã hội** (chỉ link công khai, hoặc nút "Kết nối kênh" đăng nhập trên trang của nền tảng).

---

## 1. Luồng người dùng

1. **Đăng ký / đăng nhập**: email + mật khẩu (xác minh email, quên mật khẩu) hoặc "Đăng nhập bằng Google".
2. **Workspace**: tạo tài khoản là có 1 workspace riêng. Mời người khác bằng email → cùng thấy mọi dự án/kênh của workspace.
   Một người có thể ở nhiều workspace, đổi qua lại ở góc trên.
3. **Gói**: Free (dùng thử) → nâng VIP trong trang Thanh toán (cổng tự động). Credit & gói gắn với **workspace**.
4. **Tạo dự án**: tool phỏng vấn, **mỗi lần 1 câu** (chữ, chọn 1, chọn nhiều, link web, tải ảnh/logo).
   Có Quay lại, tự lưu nháp. Có link website → tool đọc trước và điền sẵn đáp án. Kết thúc: **Hồ sơ thương hiệu** để xác nhận/sửa.
5. **Kênh**: đã có → dán link (tool kiểm tra link, đọc số công khai). Chưa có → tool gợi ý tên/bio/avatar để tự tạo.
   Tùy chọn **Kết nối kênh** (OAuth) để có insight sâu (reach, theo ngày, độ tuổi).
6. **Phân tích + lịch việc**: báo cáo hiện trạng + lịch việc 2–4 tuần (gợi ý), hiện trên bảng lịch.
7. **Làm việc**: bấm "Giao cho tool" → xem kết quả → "Làm lại kèm góp ý" hoặc **Chốt**.
8. **Việc đã chốt**: tải video/ảnh, nút copy caption, hashtag, bình luận ghim. Đăng xong dán link bài → **Đã đăng**.
9. **Theo dõi**: tool đọc số bài đã đăng, rút kinh nghiệm cho lịch tuần sau.

### Trạng thái việc
`Gợi ý` → `Đang làm` (tool đang tạo) → `Chờ duyệt` → (`Yêu cầu sửa` → `Đang làm` …) → `Đã chốt` → `Đã đăng`.
Video có thêm bước: `Chờ báo giá` → `Chờ đồng ý` → `Đang tạo video` → `Chờ duyệt`. Lỗi → `Lỗi (đã hoàn credit)`.

## 2. Quyền trong workspace

| Vai trò | Được làm |
|---|---|
| Chủ | Mọi thứ + thanh toán, đổi gói, mời/xóa người, xóa workspace |
| Thành viên | Tạo dự án, giao việc cho tool, dùng credit, chốt việc |
| Chỉ xem | Xem, tải file đã chốt, copy caption |

Tách bạch: người ngoài workspace **không thấy gì** của workspace (mọi truy vấn lọc theo workspace_id).

## 3. Credit

- **Báo giá trước**: kịch bản xong → hiện "Video này tốn X credit". Đồng ý → **giữ tạm** X credit → tạo.
  Xong: trừ thật. Lỗi hệ thống / quá thời gian: **hoàn 100% tự động**.
- **Làm lại**: lần 1 tính phí, **lần 2 miễn phí**, từ lần 3 tính phí. Miễn phí khi giữ nguyên độ dài + chất lượng
  (chỉ góp ý nội dung). Đổi độ dài/chất lượng = video mới.
- Kịch bản, caption, phân tích: miễn phí trong gói, giới hạn số lần/ngày. Tốn credit: **giọng đọc, video**, (sau này: ảnh).
- Credit gói tháng hết hạn cuối kỳ; credit mua lẻ giữ 12 tháng. Trừ credit gói trước, credit lẻ sau.
- Sổ credit (ledger) ghi mọi lần cộng/giữ/trừ/hoàn, khách xem được lịch sử.
- Bảng giá credit cấu hình ở trang quản trị (giá theo giây video theo chất lượng, theo giây giọng đọc), không viết cứng.

## 4. Cấu hình video (cho người không chuyên)

Từng bước, mỗi mục có "Để tool chọn" và credit cập nhật ngay:
mục đích (bán hàng / giới thiệu / kể chuyện / hướng dẫn) → nền tảng (tự chọn khổ 9:16, 1:1, 16:9) → độ dài (15/30/60s)
→ phong cách (ô có video mẫu) → giọng đọc (nghe thử, nam/nữ, vùng miền) → nhạc nền → phụ đề → logo + lời kêu gọi cuối video
→ chất lượng (Tiêu chuẩn / Cao).

## 5. Kiến trúc

- **Web + API**: FastAPI hiện tại, nâng cấp đa người dùng. Một trang web (giữ cách làm 1 file HTML) + các trang đăng nhập/thanh toán.
- **Database**: SQLite giai đoạn đầu (đủ cho vài trăm khách), thiết kế để chuyển PostgreSQL khi lớn.
- **Hàng đợi việc**: tiến trình chạy nền xử lý việc AI (song song nhiều việc, có giới hạn), thử lại khi lỗi mạng.
- **AI**: Claude API (phỏng vấn, phân tích, kịch bản, caption) · ElevenLabs API (giọng) · Veo API (video) ·
  ghép video (ffmpeg: giọng + nhạc + phụ đề + logo).
- **File**: lưu trên ổ VPS (sau chuyển kho lưu trữ đám mây), link tải có hạn, tự xóa sau 90 ngày.
- **Đọc kênh**: số công khai (đọc từ link, giới hạn tần suất), insight sâu qua OAuth (Meta Graph API, YouTube API, TikTok API).
- **Thanh toán**: PayOS / VNPay / MoMo, nhận kết quả qua webhook (kiểm tra chữ ký), cộng gói/credit tự động, gửi hóa đơn.
- **Gửi email**: xác minh, quên mật khẩu, video xong, sắp hết credit.

### Dữ liệu chính (mới)
`users` · `workspaces` · `workspace_members(role)` · `invites` · `plans` · `subscriptions` · `payments` ·
`credit_ledger` · `projects` (thay accounts.yaml) · `channels` · `interviews` (câu hỏi/đáp án) · `jobs` (việc AI, chi phí thật) ·
`assets` (video/giọng/ảnh) · dùng lại `tasks`, `contents`, `posts`, `stats`, gắn thêm `workspace_id`.

## 6. Trang quản trị (cho chủ tool)

Khách & workspace, doanh thu, **chi phí AI thật so với credit đã bán** (lãi/lỗ từng loại việc), bảng giá credit,
cộng/hoàn credit thủ công khi khiếu nại, khóa tài khoản vi phạm, nhật ký lỗi.

## 7. An toàn & pháp lý

Kiểm duyệt yêu cầu tạo nội dung (không giả mạo người thật, không dùng thương hiệu người khác, không nội dung cấm),
điều khoản sử dụng + chính sách bảo mật (Nghị định 13/2023), giới hạn chống lạm dụng, mã hóa token OAuth,
sao lưu hằng ngày, HTTPS bắt buộc.

## 8. Giai đoạn

| GĐ | Nội dung | Kết quả |
|---|---|---|
| 1 ✅ | Tài khoản, workspace, mời người; dự án + kênh vào database; trang quản trị cơ bản | Nhiều khách dùng tách biệt (xong 2026-12-17, bản 3.0.0) |
| 2 ✅ | Gói, credit, cổng thanh toán (webhook), sổ credit | Thu tiền tự động (xong 2026-12-17, bản 3.1.0, PayOS) |
| 3 ✅ | Phỏng vấn dự án (Claude API), dán link đọc số công khai, phân tích + lịch việc gợi ý | Khách tạo dự án tự phục vụ (xong 2026-12-17, bản 3.2.0; chờ ANTHROPIC_API_KEY để chạy thật) |
| 4 ✅ | Giao việc cho tool: kịch bản/caption, duyệt/làm lại/chốt, copy, tải | Vòng làm việc đầy đủ (xong 2026-12-17, bản 3.3.0; việc viết chữ dùng lượt AI/ngày, chưa trừ credit) |
| 5 ✅ | Giọng (ElevenLabs) + video (Veo) + ghép, báo giá, giữ/hoàn credit, làm lại miễn phí 1 lần | Bán được video (xong 2026-12-17, bản 3.4.0; chờ ELEVENLABS_API_KEY & GEMINI_API_KEY để chạy thật) |
| 6 ✅ | Kết nối kênh OAuth, theo dõi bài đã đăng, tự học | Giữ chân khách (xong 2026-12-17, bản 3.5.0; chờ cấu hình app OAuth Meta/Google/TikTok để kết nối thật) |
| 7 ✅ | Lên VPS: tên miền, HTTPS, sao lưu, giám sát | Mở bán (xong 2026-12-17, bản 3.6.0: /api/health, giám sát quản trị, rate limit, security headers, trang pháp lý Nghị định 13/2023, bộ deploy VPS Caddy + systemd + script 1 chạm) |

## 9. Việc cần chủ tool chuẩn bị (tool không tự làm được)

- Thuê VPS + mua tên miền.
- Tài khoản API: Anthropic (Claude API), ElevenLabs (gói có quyền thương mại), Google Cloud (Veo).
- Đăng ký cổng thanh toán (PayOS/VNPay/MoMo cần hồ sơ doanh nghiệp hoặc hộ kinh doanh).
- Ứng dụng Meta / Google / TikTok developer cho nút "Kết nối kênh" (phải qua duyệt của nền tảng).
- Quyết giá: giá gói VIP, số credit mỗi gói, giá credit lẻ.
- Nội dung điều khoản sử dụng / chính sách bảo mật (nên nhờ luật sư xem).
