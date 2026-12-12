# SocialHub: quản lý nhiều kênh mạng xã hội, chạy 24/7 trên Windows

Tool chạy trên một máy Windows, mở bằng trình duyệt tại `http://localhost:8800`.

| Chức năng | Facebook Page | Instagram | YouTube | TikTok |
|---|---|---|---|---|
| Lên lịch & tự đăng bài | ✅ | ✅ (cần link ảnh/video công khai) | ✅ (video) | ✅ (video) |
| Đọc + tự trả lời comment | ✅ | ✅ | ✅ | ❌ API TikTok không cho phép |
| Đọc + tự trả lời tin nhắn | ✅ Messenger | ✅ Direct | – | ❌ API TikTok không cho phép |
| Báo cáo follower/traffic | ✅ | ✅ | ✅ | ✅ |

Cách Claude xử lý comment/tin nhắn:
- **Tự trả lời**: lời cảm ơn, chào hỏi, câu hỏi có sẵn đáp án trong file kiến thức.
- **Chuyển cho người** (tab Hộp thư → "Cần người xử lý"): khiếu nại, hoàn tiền, lỗi thanh toán, câu khó. Claude viết sẵn bản nháp, nhân viên sửa rồi bấm Gửi.
- **Bỏ qua**: spam.
- Lần quét đầu tiên của mỗi tài khoản chỉ ghi nhận comment cũ, **không** trả lời, để tool không trả lời hàng loạt comment từ trước.

---

## 1. Cài đặt (khoảng 10 phút)

1. Cài **Python 3.11 trở lên** từ python.org. Khi cài, nhớ tick **"Add Python to PATH"**.
2. Giải nén thư mục `socialhub` vào ví dụ `C:\socialhub`.
3. Bấm đúp `windows\install.bat`.
4. Mở file `.env` bằng Notepad, điền `ANTHROPIC_API_KEY=` (lấy tại console.anthropic.com → API Keys).
5. Bấm đúp `windows\start.bat` → mở `http://localhost:8800`.

Lúc đầu tool chạy với **brand Demo**, dùng dữ liệu giả để bạn xem trước giao diện.

## 2. Chạy 24/7

- Chuột phải `windows\setup_autostart.bat` → **Run as administrator**. Tool sẽ tự chạy mỗi khi đăng nhập Windows, và máy không tự ngủ.
- `start.bat` tự khởi động lại tool nếu bị lỗi dừng.
- Nên bật tự động đăng nhập Windows (chạy `netplwiz`) để sau khi mất điện hoặc update, máy tự lên và tool tự chạy.
- Nên tắt tự khởi động lại khi Windows Update trong giờ làm việc (Settings → Windows Update → Active hours).

Muốn máy khác trong văn phòng mở dashboard: trong `.env` đặt `HOST=0.0.0.0`, **đặt `DASHBOARD_PASSWORD`**, rồi mở `http://<IP-máy-chạy>:8800`.

## 3. Viết kiến thức cho Claude

Sửa file `knowledge/brand.md`: giới thiệu, giá, FAQ, giọng văn, những trường hợp luôn chuyển cho người.
**Claude chỉ tự trả lời được những gì có trong file này.** Thông tin càng đầy đủ thì Claude tự xử lý được càng nhiều.
Mỗi brand có thể dùng một file riêng (ví dụ `knowledge/brand_en.md` cho kênh tiếng Anh).

## 4. Kết nối tài khoản thật

Sao chép mẫu từ `config/accounts.example.yaml` vào `config/accounts.yaml`. Mỗi brand khai báo những nền tảng nó có.
File này chứa token, **không gửi cho ai**. Không cần khởi động lại tool: tool đọc lại file này ở mỗi lượt chạy.

### Facebook + Instagram (một app Meta dùng chung)
1. Vào developers.facebook.com → **Create App** (loại Business).
2. Thêm sản phẩm: **Facebook Login for Business**, **Messenger**, **Instagram** (Instagram Graph API).
3. Instagram phải là tài khoản **Business/Creator** và **đã liên kết với Facebook Page**.
4. Dùng **Graph API Explorer** để lấy User token với các quyền:
   `pages_show_list, pages_manage_posts, pages_read_engagement, pages_manage_engagement, pages_messaging, read_insights, instagram_basic, instagram_content_publish, instagram_manage_comments, instagram_manage_messages, instagram_manage_insights`
5. Đổi sang token dài hạn, rồi gọi `GET /me/accounts` để lấy **Page access token** (token này không hết hạn) và `page_id`.
6. Lấy `ig_user_id`: gọi `GET /{page_id}?fields=instagram_business_account`.
7. Khi app còn ở chế độ Development, tool chạy được với Page do chính bạn quản lý. Muốn chạy lâu dài, nên hoàn tất **Business Verification** và **App Review** cho các quyền trên.

Lưu ý:
- Messenger chỉ cho trả lời trong vòng **24 giờ** kể từ tin nhắn cuối của khách.
- Instagram cần **link ảnh/video công khai**. Có thể upload lên website/kho lưu trữ công khai của bạn (ví dụ thư viện media của website, Cloudflare R2, S3) rồi copy link.

### YouTube
1. Vào console.cloud.google.com → tạo project → bật **YouTube Data API v3**.
2. Vào **OAuth consent screen** → External → thêm email của bạn vào Test users.
3. Vào **Credentials** → Create OAuth client ID → loại **Desktop app** → tải file JSON về, đặt tại `config/youtube_client_secret.json`.
4. Khai báo `youtube:` cho brand trong accounts.yaml, rồi bấm đúp `windows\youtube_login.bat` và đăng nhập đúng kênh.
5. Hạn mức mặc định là 10.000 đơn vị/ngày. Mỗi lần upload video tốn khoảng 1.600 đơn vị, nên được khoảng 6 video/ngày trên mỗi project. Cần nhiều hơn thì xin tăng quota.

### TikTok
1. Vào developers.tiktok.com → tạo app → thêm **Login Kit** và **Content Posting API** (bật Direct Post).
2. Các scope cần: `user.info.basic, user.info.stats, video.publish, video.list`.
3. Làm OAuth một lần để lấy `access_token` + `refresh_token`, rồi điền vào accounts.yaml. Tool tự gia hạn token sau đó.
4. **App chưa qua audit của TikTok thì video chỉ đăng ở chế độ riêng tư.** Phải gửi app đi audit mới đăng công khai được.

## 5. Kết nối Claude Desktop (MCP)

Kết nối này cho phép bạn nói với Claude Desktop những câu như *"Có tin nhắn nào cần xử lý không?"*, *"Trả lời khách Hoa là…"*, *"Lên lịch bài này lúc 8h tối mai cho kênh FB và IG"*, *"Báo cáo tuần này thế nào?"*.

Mở Claude Desktop → Settings → Developer → Edit Config, thêm:

```json
{
  "mcpServers": {
    "socialhub": {
      "command": "C:\\socialhub\\.venv\\Scripts\\python.exe",
      "args": ["C:\\socialhub\\mcp_server.py"],
      "env": { "SOCIALHUB_URL": "http://127.0.0.1:8800" }
    }
  }
}
```

Nếu dashboard có mật khẩu, thêm `"DASHBOARD_PASSWORD": "..."` vào `env`. Sau đó khởi động lại Claude Desktop.
SocialHub phải đang chạy thì Claude Desktop mới dùng được các công cụ này.

## 6. Cấu trúc thư mục

```
app/main.py           web + API
app/jobs.py           việc chạy nền: đăng bài (mỗi 1 phút), quét hộp thư (5 phút), số liệu (60 phút)
app/claude_agent.py   Claude phân loại & trả lời khách
app/platforms/        kết nối từng nền tảng
static/index.html     giao diện dashboard
mcp_server.py         kết nối Claude Desktop
config/accounts.yaml  tài khoản & token
knowledge/            kiến thức cho Claude
data/                 database, media upload, log
```

Sao lưu: copy thư mục `data/` và `config/` là đủ.

## 7. Giới hạn cần biết

- Tool chưa được thử với tài khoản thật của bạn. Khi kết nối từng nền tảng, xem tab **Nhật ký** để kiểm tra lỗi.
- Meta thường xuyên đổi hoặc khai tử các chỉ số Insights. Chỉ số nào lỗi sẽ được bỏ qua, chỉ số follower vẫn chạy.
- Tool đọc 10 bài gần nhất của mỗi kênh, mỗi bài 25 comment mới nhất. Comment ở bài cũ hơn sẽ không được quét.
- Chi phí Claude: mỗi comment/tin nhắn là 1 lần gọi API (model Haiku, rất rẻ). Theo dõi chi phí tại console.anthropic.com.
- Tắt tự trả lời bất cứ lúc nào: đặt `AUTO_REPLY_ENABLED=false` trong `.env` rồi khởi động lại. Khi đó mọi mục sẽ vào "Cần người xử lý".
