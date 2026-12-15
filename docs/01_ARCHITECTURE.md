# Kiến trúc kỹ thuật SocialHub (v2)

## Stack
- Python 3.11+ · FastAPI + Uvicorn · SQLite (WAL) · APScheduler (BackgroundScheduler) · httpx
- google-api-python-client (YouTube, chỉ đọc) · MCP Python SDK **v2** (`from mcp.server import MCPServer`; bản v1 dùng FastMCP, không tương thích)
- Frontend: một file `static/index.html` (vanilla JS, điều hướng tab bằng `#hash`), Chart.js 4.4.1 đóng gói sẵn tại `static/chart.umd.js`
- Không gọi Claude API trong tool; Claude làm việc qua MCP

## Sơ đồ

```
                 ┌──────────── Windows (24/7) ─────────────┐
Trình duyệt ────►│ FastAPI (app/main.py) :8800             │
Claude Desktop/ ►│  ▲ mcp_server.py (stdio → HTTP API)     │
Claude Code      │  │                                       │
 (+ Claude in    │ APScheduler: collect_stats mỗi 60 phút   │──► Graph API / YouTube API (chỉ đọc)
  Chrome đọc     │ SQLite data/socialhub.db                 │
  trang thống kê │                                          │
  → record_stats)└──────────────────────────────────────────┘
```

## Thư mục
| File | Vai trò |
|---|---|
| `app/__init__.py` | Ép stdout/stderr UTF-8 (console Windows cp1252) |
| `app/config.py` | Đọc `.env`, `config/accounts.yaml`, file kiến thức của brand |
| `app/db.py` | Schema SQLite, helper query/execute, `log()`, kv store, `save_stat()` |
| `app/jobs.py` | `collect_stats` cho tài khoản có API; `today_vn()` |
| `app/main.py` | REST API + phục vụ dashboard + Basic Auth tùy chọn + dữ liệu mẫu cho brand demo |
| `app/platforms/base.py` | `Adapter` (uses_api, fetch_stats, info) và `ManualAdapter` |
| `app/platforms/meta.py` | FacebookAdapter, InstagramAdapter (đọc số liệu; uses_api khi có page_token) |
| `app/platforms/youtube.py` | YouTubeAdapter (scope `youtube.readonly`; token ở `data/youtube_<brand>.json`) |
| `app/platforms/demo.py` | Số liệu giả lập để chạy thử |
| `app/auth_youtube.py` | CLI đăng nhập YouTube một lần |
| `mcp_server.py` | 16 tool MCP gọi REST API |
| `windows/*.bat` | install, start (vòng lặp tự khởi động lại), setup_autostart, youtube_login |

## Mô hình cấu hình
`config/accounts.yaml` → danh sách `brands`. Mỗi brand: `id, name, language, knowledge_file, accounts{facebook|instagram|youtube|tiktok|demo: {...}}`.
`account_key` = `"{brand_id}:{platform}"`. Nền tảng không có adapter API (tiktok) dùng `ManualAdapter`. Adapter tạo lại mỗi lần dùng nên sửa yaml không cần khởi động lại.
`stats_source` của tài khoản: `api` nếu có cấu hình API, ngược lại `manual`.

## Schema DB
- `campaigns(id, name, brand_id, goal, start_date, end_date, status active|paused|done, created_at)`
- `tasks(id, title, description, campaign_id, brand_id, account_key, assignee, due_date, priority low|normal|high, status todo|doing|review|done, created_by, created_at, updated_at)`
- `contents(id, title, brief, caption, account_key, campaign_id, assignee, planned_at 'YYYY-MM-DDTHH:MM' giờ VN, status idea|drafting|ready|posted|cancelled, post_url, posted_at, created_at, updated_at)`
- `stats(account_key, day, metric, value, source api|manual|browser|csv|demo)`, PK (account_key, day, metric), upsert
- `kv(key, value json)`, `logs(id, ts, level, message)` (giữ khoảng 5000 dòng)

Ngày dạng `YYYY-MM-DD`, theo giờ Việt Nam. `created_at/updated_at/posted_at` là UTC ISO.
Tên chỉ số được chuẩn hóa (`_norm_metric`): chữ thường, gạch dưới; `subscribers`/`follower` → `followers`, `video_views` → `views`.

## REST API
- `GET /api/brands` · `GET /api/brands/{id}/knowledge`
- `GET|POST /api/campaigns` · `PATCH|DELETE /api/campaigns/{id}`
- `GET /api/tasks?status&campaign_id&assignee&brand_id&overdue` · `POST /api/tasks` · `PATCH|DELETE /api/tasks/{id}`
- `GET /api/contents?date_from&date_to&status&account_key&campaign_id` · `POST /api/contents` · `PATCH|DELETE /api/contents/{id}`
- `POST /api/stats` (JSON: account_key, metrics{}, day, source) · `POST /api/stats/import` (multipart: account_key, file CSV) · `GET /api/stats?days&metric&account_key`
- `GET /api/report?days` · `GET /api/overview` · `GET /api/logs` · `POST /api/jobs/stats/run`

## Tool MCP
list_accounts, get_brand_knowledge, get_overview, list_campaigns, create_campaign, update_campaign, list_tasks, create_task, update_task, list_content_plan, create_content, update_content, record_stats, get_stats, get_report, refresh_api_stats

## Chạy thử nhanh
```
pip install -r requirements.txt
cp .env.example .env
cp config/accounts.demo.yaml config/accounts.yaml
python -m app.main     # http://localhost:8800 (brand demo, có dữ liệu mẫu)
```
