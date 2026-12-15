# HANDOFF: Dự án SocialHub

> Đọc file này trước. Đây là bản tóm tắt để một AI/dev khác tiếp tục dự án.
> Tài liệu kèm theo: `01_ARCHITECTURE.md` (kỹ thuật), `02_ROADMAP.md` (việc còn lại, rủi ro),
> `03_CLAUDE_BROWSER_STATS.md` (Claude đọc số liệu qua trình duyệt), `../README.md` (hướng dẫn cho người dùng).
> Ngôn ngữ người dùng: **tiếng Việt**.

## 1. Bối cảnh

- SocialHub là tool độc lập, **không gắn với thương hiệu hay website cụ thể nào**. Thông tin từng thương hiệu do người dùng khai báo trong `config/accounts.yaml` và `knowledge/`.
- Người dùng quản lý nhiều kênh **Facebook Page, Instagram, YouTube, TikTok** và muốn dùng Claude hỗ trợ công việc marketing.
- Repo: GitHub `socialHub` (private) của người dùng.

## 2. Yêu cầu (chốt ngày 12/12/2026)

Tool chạy 24/7 trên **một máy Windows**, mở bằng trình duyệt (`localhost:8800`), với các chức năng:
1. **Quản lý công việc marketing**: chiến dịch, công việc (kanban), người phụ trách, hạn chót
2. **Lịch nội dung** cho từng kênh (chỉ là kế hoạch; người tự đăng rồi đánh dấu đã đăng)
3. **Dashboard và báo cáo số liệu** từng kênh
4. **Kết nối Claude** để xử lý công việc marketing (qua MCP)

**Không làm:** tự đăng bài, tự trả lời comment, tự trả lời tin nhắn.

## 3. Các quyết định và lý do

| Quyết định | Lý do |
|---|---|
| Bỏ đăng bài + tự trả lời khách (trước đây v1 có) | Cần Meta App Review (Advanced Access) và TikTok audit. TikTok ghi rõ không chấp nhận app "upload nội dung lên tài khoản do bạn/team quản lý"; API công khai TikTok không có comment/tin nhắn. Bỏ đi thì không còn phụ thuộc duyệt app |
| Số liệu: kết hợp API + trình duyệt + CSV | Meta/YouTube đọc số liệu bằng quyền đọc, dùng cho kênh của chính mình thường không cần App Review → tự chạy 24/7. TikTok không có đường API dễ → CSV hoặc Claude đọc qua trình duyệt |
| Claude kết nối qua MCP, không gọi Claude API trong tool | Claude Desktop/Claude Code làm việc trực tiếp trên dữ liệu của tool; không cần API key trong tool |
| Polling theo lịch, không webhook | Máy ở nhà/văn phòng không cần IP công khai hay tunnel |

## 4. Trạng thái hiện tại (v2.3, 14/12/2026)

**Cập nhật 2026-12-14: luồng chính "yêu cầu → hỏi bổ sung → phân bổ → tự đồng bộ".**
- Trạng thái yêu cầu `need_info`: Claude gọi MCP `ask_clarification` (không tạo gì, tối đa 3 lượt hỏi); người dùng trả lời
  qua `POST /api/requests/{id}/answer` → lưu vào cột `requests.qa` (JSON) → chạy lại cùng yêu cầu, prompt kèm phần
  "Trao đổi bổ sung". Số liệu ưu đãi từ câu trả lời được dùng, Claude nhắc quản lý thêm vào facts.
- Đồng bộ: task done → nếu mọi việc của bài xong và bài có caption → bài sang review; bài posted → việc chuẩn bị còn mở
  thành done (activity ghi "Tự động"). `/api/sync` trả stamp thay đổi + danh sách need_info; UI hỏi mỗi 4–12 giây và tự
  tải lại tab (không mất chữ đang gõ, hoãn khi đang mở bảng chi tiết). Thẻ yêu cầu có các bước + tiến độ.
- Đã chạy thật: "Làm chương trình khuyến mãi cho dịp Tết" → Claude hỏi 4 câu → trả lời → 1 chiến dịch, 10 bài, 10 việc.

**Cập nhật 2026-12-14: v2.3 (theo đánh giá của 10 chuyên gia).**
- *Claude:* loại yêu cầu `plan|item|followup|report|free`; `item` = "Nhờ Claude làm" trên 1 việc/bài (ghi vào `tasks.result`
  hoặc caption, chuyển review); `followup` (parent_id) thay nút Chạy lại; `preview` (xem trước rồi `/apply`); `/undo` chuyển
  vào thùng rác các mục chưa ai bắt đầu; mẫu yêu cầu (`templates`); yêu cầu định kỳ (`schedules`, job mỗi phút); lưu cost_usd,
  duration_ms; giới hạn `CLAUDE_DAILY_LIMIT`. Mỗi lượt chạy có token riêng khóa vào brand + yêu cầu gốc (Claude chỉ sửa/xóa
  được dự án đó, chỉ xóa mục do yêu cầu đó tạo, không đặt ready/posted/done). File MCP json KHÔNG chứa bí mật (token qua env).
- *Người & quyền:* bảng `members` (kỹ năng, dự án được thấy, role manager|staff, mật khẩu pbkdf2). Chưa ai có mật khẩu =
  chế độ mở (header `X-Actor` từ "Tôi là…"). Có mật khẩu = bắt đăng nhập (cookie `sh_session`). Đã bỏ DASHBOARD_PASSWORD.
  Mọi request ghi phải có header `X-SocialHub: 1` (chống CSRF). Claude Desktop dùng `SOCIALHUB_TOKEN` (Cài đặt, đổi được).
- *Duyệt bài:* idea → drafting → review → changes → ready (quản lý duyệt, không còn [ ], checklist xong) → posted (bắt buộc
  post_url). Sửa caption sau duyệt → về review. Cảnh báo: chỗ trống, từ ngữ quảng cáo rủi ro, checklist, thiếu link.
- *Theo dõi:* bảng `activity` (bình luận + lịch sử thay đổi + link) cho task/content; task có `result`, `link`, `content_id`.
- *Số liệu:* số liệu từng bài (views, reach, likes, comments, shares, saves trên contents), `/api/posts/performance`;
  báo cáo phân biệt chỉ số tích lũy (followers, media_count, views_total: đầu/cuối/tăng) và theo ngày (tổng, % so kỳ trước),
  phát hiện số bất thường. KPI chiến dịch (`campaigns.kpis` JSON) có tiến độ & "đang chậm".
- *An toàn dữ liệu:* xóa mềm (`deleted_at`), thùng rác 30 ngày; sao lưu zip (DB + knowledge) 3:00 sáng, giữ 14 bản,
  khôi phục trên web (tự sao lưu trước khi khôi phục); lịch sử phiên bản file quy tắc; bảng `facts` (thông tin đã chốt có hạn).
- *UI:* thêm Việc của tôi, Tất cả dự án, Cài đặt (gồm Nhật ký); bảng chi tiết bên phải cho việc/bài; thêm nhanh việc 1 dòng.
- *Đã kiểm tra:* 19 endpoint GET; script kiểm thử luật ghi (CSRF, duyệt bài, quyền token Claude, xóa mềm/khôi phục,
  sao lưu/khôi phục, đăng nhập, nhân viên bị giới hạn dự án); chạy thật 1 "Nhờ Claude làm" + 1 góp ý (Claude viết 3 caption,
  dùng đúng ưu đãi đã chốt, chuyển Chờ duyệt, ghi lịch sử); chụp màn hình mọi tab. Chưa test nhiều người dùng đồng thời.
- *Chưa làm:* đối chiếu bài đã đăng thật trên nền tảng; HTTPS/Tailscale chỉ có hướng dẫn.

**Cập nhật 2026-12-14: tab Thông tin dự án.** Kênh (từ accounts.yaml, chỉ xem), thông tin & quy tắc thương hiệu
(file `knowledge/<brand_id>.md` mặc định, sửa trên web qua `PUT /api/brands/{id}/knowledge`, chỉ ghi .md trong knowledge/),
thành viên (suy ra từ assignee), chiến dịch, quy tắc chung. Tab Công việc bỏ form tạo mới (việc mới do Claude tạo), giữ sửa.

**Cập nhật 2026-12-14: yêu cầu cho Claude.** Bảng `requests` (pending|processing|done|error). `app/claude_runner.py`:
1 worker thread gọi `claude -p` (Claude Code CLI, gói của người dùng) với `--strict-mcp-config` (chỉ MCP socialhub,
config ghi ra data/claude_runner_mcp.json), `--tools ""` (không có Bash/Edit), `--allowedTools mcp__socialhub`,
`--permission-mode dontAsk`. Claude tạo campaign/task/content kèm `request_id` rồi gọi MCP `finish_request`. Đã chạy
thật: 1 yêu cầu → 1 chiến dịch, 13 việc, 6 bài trong ~1 phút. Tab Lịch hiện cả bài (planned_at) và việc (due_date).

**Cập nhật 2026-12-14: nhiều dự án.** Mỗi brand trong accounts.yaml = một "dự án". UI: header chọn dự án (lưu localStorage),
sidebar chọn tab. Mọi API danh sách/báo cáo nhận `brand_id` (campaigns, tasks, contents, stats, report, overview); bảng
`contents` có thêm cột `brand_id` (tự migrate DB cũ). Kênh có `demo: true` dùng `DemoAdapter` cho đúng nền tảng (số liệu giả
90 ngày); dữ liệu công việc/nội dung giả seed từ `DEMO_PLAN` trong app/main.py. Nhật ký vẫn chung cho mọi dự án.

**Đã kiểm tra trên máy Windows của người dùng (Python 3.14.3, dữ liệu demo):**
- Cài thư viện bằng `.venv` thành công; server khởi động; scheduler lấy số liệu chạy
- API: chiến dịch, công việc, lịch nội dung (CRUD, kiểm tra định dạng ngày), ghi số liệu tay, import CSV (cột ngày + cột chỉ số, số có dấu phẩy), báo cáo, tổng quan (việc quá hạn, kênh lâu chưa cập nhật số liệu)
- MCP server: 16 tool, đã gọi thử `record_stats` và `list_tasks` qua stdio
- Giao diện: chụp màn hình bằng Edge headless 4 tab (Tổng quan, Công việc, Lịch nội dung, Số liệu), JS không lỗi cú pháp
- Sửa lỗi in tiếng Việt trên console Windows (`app/__init__.py` ép UTF-8)

**CHƯA kiểm tra:**
- Chưa kết nối tài khoản thật (Meta, YouTube). Code đọc số liệu viết theo tài liệu API
- Chưa thử luồng Claude in Chrome đọc trang thống kê thật
- Chưa thử import CSV thật tải từ TikTok Studio (tên cột/định dạng ngày có thể khác)
- Chưa chạy `setup_autostart.bat`

**Người dùng chưa làm:** khai báo brand/kênh thật trong `config/accounts.yaml`, điền thông tin dự án trên web, thêm thành viên thật, kết nối MCP vào Claude Desktop/Claude Code (nếu cần).

## 5. Ràng buộc quan trọng (phải tuân thủ)

- Tool **không** đăng bài, **không** tương tác (thích, bình luận, nhắn tin) trên mạng xã hội.
- Đọc số liệu qua trình duyệt (Claude in Chrome): **chỉ đọc trang thống kê của chính các kênh đã khai báo**, tối đa 1 lượt/kênh/ngày, không nhập mật khẩu, không đọc trang người khác. Chi tiết ở `03_CLAUDE_BROWSER_STATS.md`. Ưu tiên API và CSV khi có thể.
- Claude không tự đưa giá, mã giảm giá hay khuyến mãi vào nội dung khi chưa có trong file kiến thức.
- Không tự ý dùng dữ liệu khách hàng.
- Token lưu trong `config/accounts.yaml` và `data/` (đã nằm trong `.gitignore`), không đưa lên GitHub.

## 6. Bước tiếp theo đề xuất

1. Người dùng khai báo brand/kênh thật, điền file kiến thức
2. Kết nối MCP vào Claude Desktop hoặc Claude Code, thử: tạo chiến dịch, giao việc, lập lịch nội dung tuần
3. Import thử một file CSV thật từ TikTok Studio, sửa `import_stats` nếu tên cột/ngày khác
4. (Tùy chọn) Cấu hình API Facebook/Instagram/YouTube để số liệu tự chạy
5. Xem backlog trong `02_ROADMAP.md`
