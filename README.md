# SocialHub: quản lý công việc marketing đa kênh, có Claude hỗ trợ

Tool chạy trên một máy Windows, mở bằng trình duyệt tại `http://localhost:8800`.

**Tool KHÔNG đăng bài và KHÔNG trả lời comment/tin nhắn.** Người trong team tự làm việc đó trên app. SocialHub giúp quản lý công việc, lịch nội dung và theo dõi số liệu; Claude hỗ trợ lên kế hoạch, viết nội dung, phân tích.

| Chức năng | Mô tả |
|---|---|
| Yêu cầu cho Claude | Gõ yêu cầu (lập kế hoạch, báo cáo, việc lẻ), Claude tự tạo chiến dịch, việc, bài lên lịch. Có mẫu yêu cầu, xem trước trước khi tạo, góp ý để Claude sửa, hoàn tác, yêu cầu định kỳ (vd báo cáo tuần tự chạy sáng thứ Hai) |
| Nhờ Claude làm | Trên từng việc/bài: bấm "Nhờ Claude" để viết caption, kịch bản, brief… Kết quả ghi thẳng vào việc/bài và chuyển sang Chờ duyệt |
| Việc của tôi | Mỗi người thấy việc của mình (quá hạn, hôm nay, sắp tới), bài mình phụ trách, bài chờ mình duyệt |
| Công việc | Kanban (Cần làm → Đang làm → Chờ duyệt → Xong), thêm nhanh 1 dòng, bình luận, link sản phẩm, lịch sử thay đổi |
| Lịch | Bài và hạn chót việc theo tuần. Bài đi qua Ý tưởng → Đang soạn → Chờ duyệt → Đã duyệt → Đã đăng, có checklist và cảnh báo (chỗ trống [ ], từ dễ vi phạm quảng cáo) |
| Chiến dịch & KPI | Mục tiêu đo được (follower tăng, số bài, lượt xem, tương tác) với thanh tiến độ, báo "đang chậm" |
| Số liệu | Theo kênh, so với kỳ trước, cảnh báo số bất thường, hiệu quả từng bài |
| Thông tin dự án | Kênh, quy tắc thương hiệu (có lịch sử phiên bản), "thông tin đã chốt" (giá/ưu đãi có hạn dùng, Claude chỉ được dùng số ở đây), thành viên |
| Cài đặt | Tình trạng hệ thống, chi phí Claude, thành viên & đăng nhập, sao lưu/khôi phục, thùng rác 30 ngày, mã kết nối Claude Desktop, nhật ký |

**Số liệu lấy từ đâu:**

| Kênh | Cách lấy |
|---|---|
| Facebook Page, Instagram | Tự động qua API (chỉ quyền đọc), hoặc nhập tay / Claude đọc qua trình duyệt |
| YouTube | Tự động qua API (chỉ quyền đọc), hoặc nhập tay / Claude |
| TikTok | Import file CSV tải từ TikTok Studio, nhập tay, hoặc Claude đọc qua trình duyệt |

---

## 0. Cài lên máy chủ nội bộ bằng 1 file (khuyên dùng)

1. Trên máy dev: `.venv\Scripts\python.exe windows\build_setup.py` → tạo `dist\SocialHub-Setup.cmd` (chỉ chứa mã nguồn, không có `.env`, `accounts.yaml`, `data/`).
2. Chép file đó sang máy chủ (máy văn phòng bật 24/7), bấm đúp, bấm **Yes** khi Windows hỏi quyền.
3. Bộ cài tự làm: cài Python, thư viện, Git, Claude Code → hỏi tên các dự án, **mật khẩu chung** (lưu ở `SITE_PASSWORD` trong `.env`), tên các thành viên → mở tường lửa cho mạng văn phòng → (tuỳ chọn) cài Tailscale trên **máy chủ** và bật **Funnel** để có link `https://<tên-máy>.<tailnet>.ts.net` dùng từ bất cứ đâu → tự chạy cùng Windows, không cho máy ngủ.
4. Đăng nhập Claude Code khi cửa sổ Claude hiện ra (gõ `/exit` khi xong).
5. **Nhân viên không cần cài gì:** mở link (trong văn phòng `http://<IP máy chủ>:8800`, ở ngoài dùng link https), nhập mật khẩu chung, chọn "Tôi là…". Link được lưu ra Desktop máy chủ. Nhập sai 10 lần/15 phút thì máy đó bị khoá 15 phút. Ai có mật khẩu chung đều có quyền quản lý (kể cả xem mật khẩu kênh), nên dùng mật khẩu dài nếu mở link Internet.
6. **Cập nhật bản mới (1 nút):** sửa code ở máy khác → `git push` lên GitHub → trên máy chủ vào **Cài đặt → Cập nhật phần mềm** → **Kiểm tra bản mới** → **Cập nhật ngay**. Tool tải bản mới, chạy thử, sao lưu, chép đè rồi tự khởi động lại (cần chạy bằng `start.bat`/tự khởi động). Repo riêng tư nên máy chủ cần `GITHUB_TOKEN` trong `.env` (GitHub → Settings → Developer settings → Fine-grained tokens → chỉ repo này → Contents: Read-only). Cách cũ vẫn dùng được: đóng gói lại rồi chạy file cài mới.
   Dù cập nhật cách nào, dữ liệu (`data/`), `.env`, `config/accounts.yaml`, file thông tin dự án đã sửa đều giữ nguyên.

Cài ở `C:\SocialHub`. Nên chạy bộ cài bằng chính tài khoản Windows sẽ dùng máy (Claude đăng nhập theo tài khoản Windows), và bật tự đăng nhập Windows để mất điện vẫn tự chạy lại.

## 1. Cài đặt thủ công (khoảng 10 phút)

1. Cài **Python 3.11 trở lên** từ python.org. Khi cài, nhớ tick **"Add Python to PATH"**.
2. Giải nén thư mục `socialhub` vào ví dụ `C:\socialhub`.
3. Bấm đúp `windows\install.bat`.
4. Bấm đúp `windows\start.bat` → mở `http://localhost:8800`.

Lúc đầu tool chạy với **3 dự án giả** (Cà phê Mộc, Lam Fashion, Anh ngữ Sao Mai), mỗi dự án vài kênh có dữ liệu giả để bạn xem giao diện. Header trên cùng để chọn dự án, sidebar bên trái để chọn chức năng. Kênh có `demo: true` trong `config/accounts.yaml` dùng số liệu giả; xóa dòng đó và điền thông tin thật khi dùng thật. Muốn tạo lại dữ liệu giả từ đầu: tắt tool, xóa `data/socialhub.db*`, chạy lại.

**Yêu cầu cho Claude:** ở tab "Yêu cầu cho Claude", gõ việc cần làm (vd. "lên kế hoạch Noel 2 tuần, mỗi kênh 3 bài/tuần")
rồi bấm Gửi. Tool gọi Claude Code chạy nền (cần cài Claude Code và đăng nhập trên máy, dùng gói Claude của bạn, không
cần API key). Claude tự đọc thông tin dự án và lịch hiện có, rồi tạo chiến dịch, công việc (theo hạn chót) và bài đăng
lên tab Lịch, kèm bản tóm tắt. Thường mất 1–5 phút. Máy không có Claude Code thì yêu cầu nằm chờ; mở Claude Desktop
(đã nối MCP) và nói "xử lý các yêu cầu đang chờ trong SocialHub".

## 2. Chạy 24/7

- Chuột phải `windows\setup_autostart.bat` → **Run as administrator** (chỉ để tạo lịch; tool vẫn chạy bằng quyền thường). Tool sẽ tự chạy mỗi khi đăng nhập Windows, và máy không tự ngủ.
- Tự sao lưu 3:00 sáng mỗi ngày vào `data/backups` (giữ 14 bản). Muốn chép thêm sang thư mục Google Drive: đặt `BACKUP_EXTRA_DIR` trong `.env`.
- `start.bat` tự khởi động lại tool nếu bị lỗi dừng.

**Đăng nhập & phân quyền:** mặc định không cần đăng nhập, mỗi người chọn "Tôi là…" ở góc phải (dùng một mình hoặc team nhỏ tin nhau). Vào **Cài đặt → Thành viên**, đặt mật khẩu cho một **quản lý** là bật đăng nhập cho cả team. Quản lý: duyệt bài, sửa quy tắc, cài đặt. Nhân viên: chỉ thấy dự án được giao.

Muốn máy khác trong mạng LAN mở: bật đăng nhập như trên, trong `.env` đặt `HOST=0.0.0.0`, rồi mở `http://<IP-máy-chạy>:8800`. Mở ra Internet thì nên dùng Tailscale (mạng riêng), không mở cổng trực tiếp.

## 3. Khai báo thương hiệu và kênh

**Cách dễ nhất (ai cũng làm được):** bấm **+ Dự án** trên thanh dự án (hoặc Cài đặt → Dự án & kênh → Import), chọn 1 file `.md` (mẫu: `static/du_an_mau.md`, có nút Tải file mẫu). Tool đọc tên dự án (dòng `# ...`), các kênh (dòng `- Facebook: link`, `- TikTok: @tên`…) và nội dung thông tin dự án, rồi hiện bảng để kiểm tra/sửa; bấm **Xác nhận** mới lưu. Import file trùng tên dự án = cập nhật (bản cũ được lưu). Quản lý còn có nút Sửa / Ẩn dự án, từ máy nào cũng được (ẩn dự án vẫn giữ dữ liệu; thêm lại cùng tên là hiện lại). Tool ghi vào `config/accounts.yaml`, bản cũ lưu ở `data/accounts.yaml.bak`.

Kết nối API số liệu (token) thì sửa tay file `config/accounts.yaml` trên máy chủ theo mẫu `config/accounts.example.yaml`. Mỗi brand khai báo những kênh nó có.
Kênh nào chưa có API thì để `{}` hoặc chỉ ghi `handle` → số liệu nhập tay / CSV / Claude.
Không cần khởi động lại tool: tool đọc lại file này mỗi lần dùng.

Viết **thông tin & quy tắc thương hiệu** ở tab **Thông tin dự án → Sửa** (lưu vào `knowledge/<mã dự án>.md`). Giá, ưu đãi, lịch sự kiện đã duyệt thì thêm vào **Thông tin đã chốt** (có ngày hết hạn). Claude đọc cả hai trước khi viết.

### Facebook + Instagram qua API (không bắt buộc)
1. Vào developers.facebook.com → **Create App** (loại Business).
2. Instagram phải là tài khoản **Business/Creator** và **đã liên kết với Facebook Page**.
3. Dùng **Graph API Explorer** lấy User token với các quyền **chỉ đọc**:
   `pages_show_list, pages_read_engagement, read_insights, instagram_basic, instagram_manage_insights`
4. Đổi sang token dài hạn, gọi `GET /me/accounts` để lấy **Page access token** và `page_id`.
5. Lấy `ig_user_id`: gọi `GET /{page_id}?fields=instagram_business_account`.

Dùng cho Page của chính bạn (bạn là admin app và admin Page) thì quyền mức Standard là đủ, thường **không cần App Review**.

### YouTube qua API (không bắt buộc)
1. Vào console.cloud.google.com → tạo project → bật **YouTube Data API v3**.
2. **OAuth consent screen** → External → thêm email của bạn vào Test users.
3. **Credentials** → Create OAuth client ID → loại **Desktop app** → tải file JSON, đặt tại `config/youtube_client_secret.json`.
4. Khai báo `youtube:` cho brand trong accounts.yaml, rồi bấm đúp `windows\youtube_login.bat` và đăng nhập đúng kênh.
5. App ở chế độ Testing thì **7 ngày phải đăng nhập lại một lần** (Tổng quan và Cài đặt → Nhật ký sẽ báo lỗi khi hết hạn).

### TikTok
Không dùng API. Mỗi tuần vào TikTok Studio → Phân tích → tải dữ liệu, rồi vào tab **Số liệu → Import file số liệu**:
- **Số liệu từng bài** (mỗi dòng 1 video, file .csv hoặc .xlsx): dùng cho bảng hiệu quả theo định dạng. Tool tự nhận cột tiếng Anh/tiếng Việt (link, tiêu đề, ngày đăng, lượt xem, thích, bình luận, chia sẻ, lưu). Import lại cùng bài sẽ cập nhật số mới.
- **Số liệu kênh theo ngày** (.csv, mỗi dòng 1 ngày).
Hoặc nhờ Claude đọc qua trình duyệt (mục 6).

### Claude tự đọc số liệu bằng trình duyệt (kênh không có API)
Nút **🔄 Cập nhật số liệu** trên đầu trang: chọn trình duyệt của máy chủ đang đăng nhập các kênh (Chrome hoặc Edge; Safari không hỗ trợ) → Claude Code điều khiển chính trình duyệt đó, đọc follower + số liệu từng bài 14 ngày gần đây (xem, thích, bình luận, chia sẻ) rồi ghi vào hub.
- Cần trên máy chủ: Claude Code (`claude`), Node.js (`npx`), Chrome hoặc Edge đã đăng nhập Facebook/Instagram/TikTok.
- Cài 1 lần: tiện ích **Playwright Extension** (Chrome Web Store) vào đúng hồ sơ trình duyệt, sao chép mã token của tiện ích dán vào popup. Có token thì chạy tự động không cần bấm "Cho phép".
- Tự chạy mỗi giờ trong khung giờ cài đặt (mặc định 7h–17h, chỉnh ở tab **Số liệu**); bấm nút để chạy 1 lần bất kỳ lúc nào.
- Claude chỉ làm trong nhóm tab riêng (xong tự đóng), chỉ đọc, không bấm thích/bình luận/đăng; chỉ có công cụ trình duyệt + công cụ ghi số liệu, khóa vào đúng dự án. Gặp trang đăng nhập/xác minh thì bỏ qua kênh đó và báo lại.
- Mỗi lượt dùng hạn mức Claude của tài khoản đăng nhập trên máy chủ. Kênh đã nối API thì Claude bỏ qua.

### Hiệu quả theo định dạng (format)
Tab **Số liệu** có bảng so sánh định dạng (video ngắn, carousel, ảnh, livestream…): số bài, lượt xem TB, tương tác TB, tỉ lệ tương tác, % so với kỳ trước, theo cả dự án và từng kênh.
- Facebook/Instagram/YouTube: tool tự lấy số liệu từng bài 60 ngày gần đây, mỗi 3 giờ (`POSTS_INTERVAL_MINUTES`), chỉ đọc, dùng đúng quyền ở trên. Định dạng tự nhận (Reels/Shorts = video ngắn…).
- Bài trong lịch có thể chọn **Định dạng**; Claude tự điền khi lập kế hoạch. Bài trên nền tảng trùng link với bài trong lịch sẽ tự nối và chép số liệu sang.
- Sai định dạng thì sửa ở bảng **Từng bài**.
- **Claude phân tích format**: bấm *Viết báo cáo ngay*, hoặc bật *Tự viết mỗi thứ Hai 8:00*. Claude chỉ ra format nào lên/xuống ở từng kênh và đề xuất tuần tới.

### Import dự án bằng file .zip (kèm tài nguyên)
Khi dự án có code tạo video, ảnh, font, template…: gói thành 1 file `.zip` gồm `du_an.md` (theo mẫu, có mục **Cách sản xuất nội dung**) và các thư mục tài nguyên. Nút **Prompt cho AI** (Cài đặt → Dự án & kênh) sao chép câu lệnh để AI đang làm dự án tự đóng gói đúng mẫu.
- Hub đọc `du_an.md` → bảng kiểm tra như import .md → Xác nhận. Tài nguyên lưu ở `data/projects/<mã dự án>/` (+ bản .zip gọn để tải), giữ 1 bản cũ trong `data/projects/_old/`.
- Hub **chỉ lưu**, không bao giờ chạy file nào trong gói. Tự bỏ `node_modules`, `.git`, `.venv` và file khóa bí mật (`.env`, `*.pem`, `credentials*.json`…).
- Xem/tải ở tab **Thông tin dự án → Tài nguyên dự án**. Import lại gói cùng tên dự án = cập nhật.
- Tài nguyên không nằm trong bản sao lưu tự động (có thể rất lớn): giữ file .zip gốc ở nơi khác.

### Claude ở máy nhân viên
Sản xuất nội dung (chạy code, dựng video…) làm trên máy nhân viên, hub chỉ ghi nhận tiến độ. Claude ở máy nhân viên nối thẳng vào hub, không cần cài gì thêm:
- **Claude Code**: Cài đặt → Kết nối Claude → sao chép lệnh `claude mcp add --transport http socialhub http://<máy chủ>:8800/mcp --header "X-SocialHub-Token: <mã>"` và chạy 1 lần (mở hub bằng địa chỉ LAN/Tailscale để lệnh có đúng địa chỉ).
- **Claude Desktop**: dán cấu hình `mcp-remote` ở cùng chỗ (cần Node.js).
- Claude dùng `list_project_files` / `read_project_file` để đọc, `download_project_files` để tải gói về máy, làm xong ghi kết quả + link vào việc trên hub.

## 4. Dùng hằng ngày

- **Sáng:** mở **Việc của tôi** xem việc quá hạn/hôm nay. Quản lý xem **Tổng quan** (cảnh báo, bài chờ duyệt) hoặc "Tất cả dự án".
- **Luồng chính:** nhân viên gửi yêu cầu ở tab **Yêu cầu cho Claude** → nếu thiếu thông tin cốt lõi (ưu đãi gì, thời gian, kênh…), Claude hỏi lại ngay trên thẻ yêu cầu (chấm đỏ ở menu) → trả lời xong Claude tự phân bổ việc và bài sang tab Công việc, Lịch, Việc của tôi → các tab tự cập nhật khi ai đổi trạng thái. Việc chuẩn bị xong hết thì bài tự sang Chờ duyệt; bài "Đã đăng" thì việc chuẩn bị tự Xong. Thẻ yêu cầu có thanh tiến độ.
- **Giao việc lớn:** tab **Yêu cầu cho Claude**, chọn mẫu hoặc gõ yêu cầu. Muốn xem trước thì tick "Xem trước", ưng thì bấm "Áp dụng". Chưa đúng thì gõ góp ý dưới yêu cầu, Claude sửa lại. Sai hẳn thì "Hoàn tác".
- **Việc lẻ:** tab **Công việc**, ô "Thêm nhanh".
- **Làm một việc/bài:** bấm vào thẻ → sửa, bình luận, dán link, hoặc "Nhờ Claude".
- **Duyệt bài:** người soạn bấm "Gửi duyệt", quản lý bấm "Duyệt" hoặc "Yêu cầu sửa". Đăng tay trên app xong thì dán link, bấm "Đã đăng", vài ngày sau nhập số liệu bài.
- **Số liệu:** biểu đồ, so với kỳ trước, nhập tay, import CSV.
- **Tài khoản đăng nhập kênh:** tab Thông tin dự án → nút "🔑 Tài khoản" ở từng kênh. Mật khẩu ẩn, bấm con mắt mới hiện (tự ẩn sau 30 giây). Quản lý mới lưu/sửa được. Mật khẩu được mã hóa; Claude không đọc được; mỗi lần xem ghi vào Nhật ký. Khóa giải mã là file `data/vault.key`: **không** nằm trong bản sao lưu tự động, hãy tự chép file này ra chỗ an toàn (mất file = phải nhập lại mật khẩu).
- Xóa nhầm: **Cài đặt → Thùng rác**. Lỗi: **Cài đặt → Nhật ký**.
- Có thể mở thẳng một tab bằng địa chỉ, ví dụ `http://localhost:8800/#tasks`.

## 5. Kết nối Claude (MCP)

Sau khi kết nối, bạn có thể nói với Claude: *"Lập kế hoạch nội dung tuần sau cho 3 kênh và tạo task giao cho An"*, *"Việc nào đang quá hạn?"*, *"Phân tích số liệu 30 ngày và đề xuất cải thiện"*, *"Viết caption cho các nội dung đang ở trạng thái Ý tưởng"*.

**Claude Desktop:** Settings → Developer → Edit Config, thêm:

```json
{
  "mcpServers": {
    "socialhub": {
      "command": "C:\\socialhub\\.venv\\Scripts\\python.exe",
      "args": ["C:\\socialhub\\mcp_server.py"],
      "env": { "SOCIALHUB_URL": "http://127.0.0.1:8800", "SOCIALHUB_TOKEN": "<mã ở Cài đặt>" }
    }
  }
}
```

**Claude Code:** `claude mcp add socialhub -e SOCIALHUB_TOKEN=<mã> -- C:\socialhub\.venv\Scripts\python.exe C:\socialhub\mcp_server.py`

Mã `SOCIALHUB_TOKEN` lấy ở **Cài đặt → Kết nối Claude Desktop** (có sẵn đoạn cấu hình để sao chép). Giữ mã bí mật; lộ thì bấm "Đổi mã". SocialHub phải đang chạy thì Claude mới dùng được. (Tab "Yêu cầu cho Claude" tự lo phần này, không cần cấu hình.)

## 6. Claude đọc số liệu qua trình duyệt

Với phiên Claude có **Claude in Chrome**, Claude có thể mở trang thống kê (TikTok Studio, Meta Business Suite, YouTube Studio) trong Chrome đã đăng nhập sẵn, đọc số rồi ghi vào SocialHub. Xem hướng dẫn, câu lệnh mẫu và quy tắc an toàn tại `docs/03_CLAUDE_BROWSER_STATS.md`.

## 7. Cấu trúc thư mục

```
app/main.py           web + API
app/jobs.py           việc nền: tự lấy số liệu API (mỗi 60 phút)
app/claude_runner.py  chạy Claude Code nền cho tab Yêu cầu
app/auth.py           thành viên, đăng nhập, mã cho Claude
app/backup.py         sao lưu / khôi phục
app/platforms/        đọc số liệu từng nền tảng (chỉ đọc)
static/index.html     giao diện dashboard
mcp_server.py         kết nối Claude
config/accounts.yaml  thương hiệu, kênh, token
knowledge/            kiến thức thương hiệu cho Claude
data/                 database, log
```

Sao lưu: tự động (xem mục 2). Bản sao lưu gồm database và `knowledge/`; riêng `config/accounts.yaml` (chứa token) tự chép tay.

## 8. Giới hạn cần biết

- Tool chưa được thử với tài khoản Facebook/Instagram/YouTube thật. Khi kết nối API, xem **Cài đặt → Nhật ký** để kiểm tra lỗi.
- Meta thường đổi hoặc khai tử các chỉ số Insights. Chỉ số nào lỗi sẽ được bỏ qua, chỉ số follower vẫn chạy.
- Mỗi lượt Claude tốn hạn mức gói Claude của bạn; giới hạn mặc định 60 lượt/ngày (`CLAUDE_DAILY_LIMIT`).
- Tool không tự kiểm tra bài đã thật sự đăng trên app hay chưa; dựa vào link người đăng dán vào.
- Đọc số liệu qua trình duyệt phụ thuộc giao diện từng nền tảng; khi họ đổi giao diện, Claude có thể đọc thiếu.
