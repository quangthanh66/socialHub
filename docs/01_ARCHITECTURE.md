# Kiến trúc kỹ thuật SocialHub

## Stack
- Python 3.11+ · FastAPI + Uvicorn · SQLite (WAL) · APScheduler (BackgroundScheduler) · httpx
- Anthropic SDK (Claude, mặc định `claude-haiku-5-5`, đổi được qua env `CLAUDE_MODEL`)
- google-api-python-client (YouTube) · MCP Python SDK **v2** (`from mcp.server import MCPServer`; bản v1 dùng FastMCP, không tương thích)
- Frontend: một file `static/index.html` (vanilla JS), Chart.js 4.4.1 đóng gói sẵn tại `static/chart.umd.js` (chạy được khi offline)

## Sơ đồ

```
               ┌──────────── Windows (24/7) ────────────┐
Trình duyệt ──►│ FastAPI (app/main.py) :8800            │
Claude Desktop─►│  ▲ mcp_server.py (stdio → HTTP API)    │
               │  │                                      │
               │ APScheduler (app/jobs.py)               │
               │  ├ publish_due   mỗi 1 phút             │
               │  ├ poll_inbox    mỗi POLL_INTERVAL (5)  │──► Claude API (phân loại/trả lời)
               │  └ collect_stats mỗi STATS_INTERVAL (60)│
               │        │                                │
               │ app/platforms/* ──► Graph API / YouTube / TikTok API
               │ SQLite data/socialhub.db                │
               └─────────────────────────────────────────┘
```

## Thư mục
| File | Vai trò |
|---|---|
| `app/config.py` | Đọc `.env`, `config/accounts.yaml`, file kiến thức của brand |
| `app/db.py` | Schema SQLite, helper query/execute, `log()`, kv store |
| `app/jobs.py` | 3 việc nền + `send_reply`, `publish_target`, `refresh_post_status` |
| `app/claude_agent.py` | `decide(brand, item)` → {action: reply/escalate/ignore, reply, reason} (ép dùng tool) |
| `app/main.py` | REST API + phục vụ dashboard + Basic Auth tùy chọn |
| `app/platforms/base.py` | Lớp `Adapter`: publish, fetch_comments, reply_comment, fetch_messages, send_message, fetch_stats |
| `app/platforms/meta.py` | FacebookAdapter, InstagramAdapter (Graph API, page token) |
| `app/platforms/youtube.py` | YouTubeAdapter (OAuth desktop flow; token lưu ở `data/youtube_<brand>.json`) |
| `app/platforms/tiktok.py` | TikTokAdapter (chỉ đăng bài + số liệu; tự refresh token, lưu trong kv) |
| `app/platforms/demo.py` | Adapter giả lập dữ liệu để chạy thử |
| `app/auth_youtube.py` | CLI đăng nhập YouTube một lần |
| `mcp_server.py` | 10 tool MCP gọi REST API |
| `windows/*.bat` | install, start (vòng lặp tự khởi động lại), setup_autostart (schtasks khi đăng nhập + powercfg), youtube_login |

## Mô hình cấu hình
`config/accounts.yaml` → danh sách `brands`. Mỗi brand có: `id, name, language, knowledge_file, accounts{facebook|instagram|youtube|tiktok|demo: {...}}`.
`account_key` = `"{brand_id}:{platform}"`, dùng làm khóa ở mọi nơi. Adapter được tạo lại ở mỗi lượt chạy job, nên sửa yaml không cần khởi động lại.

## Schema DB
- `posts(id, caption, title, media_url, media_path, scheduled_at UTC ISO, status, created_at)`. Status: draft|scheduled|published|partial|failed|cancelled (tổng hợp từ các target)
- `post_targets(id, post_id, account_key, status, external_id, error, published_at)`. Status: draft|scheduled|publishing|published|failed|cancelled
- `interactions(id, account_key, kind comment|message, external_id, thread_id, author, author_id, text, created_at, status, ai_reply, ai_reason, final_reply, replied_at, fetched_at)`, UNIQUE(account_key, external_id). Status: new|auto_replied|escalated|ignored|replied|seen_initial
- `stats(account_key, day, metric, value)`, PK gồm 3 cột đầu (mỗi ngày một snapshot/upsert)
- `kv(key, value json)`: cờ first_poll_done, token TikTok, trạng thái demo
- `logs(id, ts, level, message)`: giữ tối đa khoảng 5000 dòng

## Quy tắc hành vi
- Lần quét đầu của mỗi tài khoản: ghi `seen_initial`, không trả lời (`SKIP_EXISTING_ON_FIRST_POLL`)
- Khi khởi động: target đang `publishing` → chuyển `failed` (tránh đăng trùng sau khi máy tắt đột ngột)
- Gửi trả lời lỗi → chuyển `escalated`, giữ bản nháp
- `AUTO_REPLY_ENABLED=false` → mọi mục mới vào `escalated`
- Không có API key → `decide` trả về escalate
- Prompt của Claude bọc nội dung khách trong `<customer_text>` để chống prompt injection, và chỉ dùng thông tin trong file kiến thức

## Lấy dữ liệu từ nền tảng
- FB comment: `GET /{page}/posts?fields=id,comments.limit(25).order(reverse_chronological){...}&limit=10`; trả lời `POST /{comment}/comments`
- FB/IG tin nhắn: `GET /{page}/conversations?platform=messenger|instagram&fields=messages.limit(1){...}`; chỉ lấy khi tin nhắn mới nhất là của khách; gửi `POST /{page}/messages` (messaging_type RESPONSE)
- IG đăng bài: `POST /{ig}/media` (image_url hoặc media_type=REELS + video_url) → đợi status_code FINISHED → `media_publish`
- IG comment: `GET /{ig}/media?fields=comments{...}`; trả lời `POST /{comment}/replies`
- YouTube: `videos.insert` (resumable), `commentThreads.list(allThreadsRelatedToChannelId)`, `comments.insert(parentId)`, `channels.list(statistics)`
- TikTok: `creator_info/query` → `video/init` (FILE_UPLOAD theo chunk, hoặc PULL_FROM_URL) → PUT các chunk → `status/fetch`; số liệu lấy từ `/v2/user/info/`
- Phiên bản Graph API cấu hình qua env `META_GRAPH_VERSION` (mặc định v23.0)

## REST API
`GET /api/brands` · `GET|POST /api/posts` · `PATCH /api/posts/{id}` (action: schedule|cancel|retry) · `DELETE /api/posts/{id}` · `POST /api/media` (upload) · `GET /api/inbox` · `POST /api/inbox/{id}/reply` · `POST /api/inbox/{id}/ignore` · `GET /api/overview` · `GET /api/stats` · `GET /api/report?days=` · `GET /api/logs` · `POST /api/jobs/{publish|inbox|stats}/run`

## Tool MCP
list_accounts, list_inbox, reply_to_customer, ignore_item, schedule_post, list_posts, cancel_post, get_overview, get_report, run_job

## Chạy thử nhanh (mọi hệ điều hành)
```
pip install -r requirements.txt
cp .env.example .env
python -m app.main     # http://localhost:8800 (brand demo)
```
