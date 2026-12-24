"""MCP server: cho Claude (Claude Desktop / Claude Code / tab "Yêu cầu cho Claude") làm việc marketing trên SocialHub.

Biến môi trường:
- SOCIALHUB_URL   : mặc định http://127.0.0.1:8800
- SOCIALHUB_TOKEN : mã kết nối (xem tab Cài đặt của SocialHub). Bắt buộc khi SocialHub bật đăng nhập.
- SOCIALHUB_ACTOR : tên hiển thị trong lịch sử (mặc định "Claude")

Hai cách chạy:
- Chạy riêng (stdio) trên máy có Claude: python mcp_server.py
- Chạy sẵn trong hub ở địa chỉ http://<máy chủ>:8800/mcp (máy nhân viên không cần cài gì, chỉ cần Claude Code):
  claude mcp add --transport http socialhub http://<máy chủ>:8800/mcp --header "X-SocialHub-Token: <mã>"
"""
import os
from urllib.parse import quote

import httpx
from mcp.server import MCPServer

BASE = os.getenv("SOCIALHUB_URL", "http://127.0.0.1:8800")
HEADERS = {"X-SocialHub": "1", "X-Actor": quote(os.getenv("SOCIALHUB_ACTOR", "Claude"))}
if os.getenv("SOCIALHUB_TOKEN"):
    HEADERS["X-SocialHub-Token"] = os.getenv("SOCIALHUB_TOKEN")

http = httpx.Client(base_url=BASE, timeout=120, headers=HEADERS)
mcp = MCPServer("socialhub", instructions=(
    "SocialHub là công cụ quản lý công việc marketing cho nhiều dự án (brand_id), mỗi dự án nhiều kênh Facebook, "
    "Instagram, YouTube, TikTok. Tool KHÔNG đăng bài và KHÔNG trả lời khách; người trong team tự làm việc đó trên app.\n"
    "Bạn giúp: lập kế hoạch, tạo/giao/cập nhật công việc, viết brief/caption/kịch bản vào đúng việc/bài, phân tích số "
    "liệu và báo cáo. Đọc get_brand_knowledge trước khi viết nội dung: quy tắc thương hiệu, thông tin đã chốt (facts) "
    "và thành viên. Giá/ưu đãi/ngày giờ chỉ lấy từ facts, không bịa. Chỉ giao việc cho thành viên có thật.\n"
    "Bạn không được đặt bài sang 'ready'/'posted' hay việc sang 'done': hãy chuyển 'review' để người duyệt.\n"
    "Khi ghi số liệu đọc từ trình duyệt (source='browser'): chỉ đọc trang thống kê của chính các kênh trong "
    "list_accounts, không bấm đăng/thích/bình luận/nhắn tin. Số nào không chắc thì bỏ qua.\n"
    "Dự án có thể có TÀI NGUYÊN (list_project_files: code tạo video, ảnh, template...). Việc sản xuất chạy trên máy "
    "của người đang dùng Claude (download_project_files), không chạy trên máy chủ; làm xong thì ghi kết quả, link file "
    "và chuyển trạng thái việc để hub ghi nhận tiến độ.\n"
    "Hỏi người dùng xác nhận trước khi bỏ mục hoặc tạo hàng loạt (hơn 10 mục), trừ khi đang xử lý một YÊU CẦU "
    "(list_requests) người dùng gửi từ SocialHub: khi đó cứ làm theo yêu cầu, truyền request_id vào mọi mục và kết "
    "thúc bằng finish_request."))


INPROCESS = False          # True khi chạy trong hub (đường /mcp)
_inproc_token = None       # hàm trả mã kết nối hiện tại (hub đặt khi gắn /mcp)


def _caller_headers():
    h = {"X-Actor": quote("Claude (máy nhân viên)")}
    if _inproc_token:
        h["X-SocialHub-Token"] = _inproc_token()
    return h


def _req(method, path, **kw):
    if INPROCESS:
        kw["headers"] = {**kw.get("headers", {}), **_caller_headers()}
    r = http.request(method, path, **kw)
    if r.status_code >= 400:
        return {"error": r.status_code, "detail": r.text[:500]}
    return r.json()


def _clean(d):
    return {k: v for k, v in d.items() if v not in (None, "", 0)}


# ---- Dự án ----

@mcp.tool()
def list_accounts() -> dict:
    """Danh sách dự án và kênh (account_key dạng brand:platform). stats_source = api (tool tự lấy số liệu)
    hoặc manual (nhập tay / Claude đọc qua trình duyệt). last_stats_day = ngày gần nhất có số liệu."""
    return _req("GET", "/api/brands")


@mcp.tool()
def get_brand_knowledge(brand_id: str) -> dict:
    """Thông tin & quy tắc thương hiệu, thông tin đã chốt (facts: giá, ưu đãi... kèm hạn hiệu lực; expired=True là
    hết hạn, không dùng) và danh sách thành viên. Đọc trước khi lập kế hoạch hay viết nội dung."""
    return _req("GET", f"/api/brands/{brand_id}/knowledge")


@mcp.tool()
def list_members(brand_id: str) -> list:
    """Thành viên của dự án: tên, kỹ năng, số việc đang mở/quá hạn. Dùng để giao việc đúng người, cân khối lượng."""
    return _req("GET", "/api/members", params={"brand_id": brand_id})


@mcp.tool()
def get_overview(brand_id: str = "") -> dict:
    """Tổng quan một dự án: việc theo trạng thái, quá hạn, sắp đến hạn, bài chờ duyệt, bài cần số liệu, nội dung tuần
    này, follower, kênh lâu chưa cập nhật số liệu."""
    return _req("GET", "/api/overview", params=_clean({"brand_id": brand_id}))


# ---- Chiến dịch ----

@mcp.tool()
def list_campaigns(status: str = "", brand_id: str = "") -> list:
    """Chiến dịch (status: active, paused, done) kèm tiến độ việc/bài và tiến độ KPI (kpi_progress)."""
    return _req("GET", "/api/campaigns", params=_clean({"status": status, "brand_id": brand_id}))


@mcp.tool()
def create_campaign(name: str, brand_id: str, goal: str = "", start_date: str = "", end_date: str = "",
                    kpis: list = None, request_id: int = 0) -> dict:
    """Tạo chiến dịch. Ngày YYYY-MM-DD. kpis ví dụ [{"metric": "posts", "target": 20}];
    metric: followers_gain, posts, post_views, post_engagement."""
    body = _clean({"name": name, "brand_id": brand_id, "goal": goal, "start_date": start_date, "end_date": end_date,
                   "request_id": request_id})
    if kpis:
        body["kpis"] = kpis
    return _req("POST", "/api/campaigns", json=body)


@mcp.tool()
def update_campaign(campaign_id: int, name: str = "", goal: str = "", start_date: str = "", end_date: str = "",
                    status: str = "", kpis: list = None) -> dict:
    """Sửa chiến dịch. Chỉ truyền trường cần đổi. status: active, paused, done."""
    body = _clean({"name": name, "goal": goal, "start_date": start_date, "end_date": end_date, "status": status})
    if kpis is not None:
        body["kpis"] = kpis
    return _req("PATCH", f"/api/campaigns/{campaign_id}", json=body)


# ---- Công việc ----

@mcp.tool()
def list_tasks(brand_id: str = "", status: str = "", campaign_id: int = 0, assignee: str = "",
               overdue: bool = False, request_id: int = 0, content_id: int = 0) -> list:
    """Danh sách công việc. status: todo, doing, review, done. overdue=True chỉ lấy việc quá hạn."""
    p = _clean({"status": status, "assignee": assignee, "brand_id": brand_id, "campaign_id": campaign_id,
                "request_id": request_id, "content_id": content_id})
    if overdue:
        p["overdue"] = "true"
    return _req("GET", "/api/tasks", params=p)


@mcp.tool()
def get_task(task_id: int) -> dict:
    """Chi tiết một việc kèm lịch sử và bình luận."""
    t = _req("GET", f"/api/tasks/{task_id}")
    if isinstance(t, dict) and "error" not in t:
        t["activity"] = _req("GET", "/api/activity", params={"item_type": "task", "item_id": task_id})
    return t


@mcp.tool()
def create_task(title: str, brand_id: str, description: str = "", campaign_id: int = 0, account_key: str = "",
                assignee: str = "", due_date: str = "", priority: str = "normal", content_id: int = 0,
                request_id: int = 0, executor: str = "human") -> dict:
    """Tạo công việc. due_date YYYY-MM-DD. priority: low, normal, high. content_id = bài mà việc này chuẩn bị cho.
    executor: 'ai' (việc AI tự làm: viết kịch bản, tạo ảnh/video, nghiên cứu trend) hoặc 'human' (nhân sự làm).
    assignee phải là thành viên có trong list_members."""
    return _req("POST", "/api/tasks", json=_clean({
        "title": title, "description": description, "brand_id": brand_id, "account_key": account_key,
        "assignee": assignee, "due_date": due_date, "priority": priority, "campaign_id": campaign_id,
        "content_id": content_id, "request_id": request_id, "executor": executor}))


@mcp.tool()
def update_task(task_id: int, status: str = "", title: str = "", description: str = "", assignee: str = "",
                due_date: str = "", priority: str = "", result: str = "", link: str = "", executor: str = "") -> dict:
    """Cập nhật công việc. Chỉ truyền trường cần đổi. status: todo, doing, review (không được 'done').
    executor: 'ai' hoặc 'human'. result = sản phẩm bạn làm ra (caption, kịch bản, brief...)."""
    return _req("PATCH", f"/api/tasks/{task_id}", json=_clean({
        "status": status, "title": title, "description": description, "assignee": assignee,
        "due_date": due_date, "priority": priority, "result": result, "link": link, "executor": executor}))


# ---- Lịch nội dung ----

@mcp.tool()
def list_content_plan(brand_id: str = "", date_from: str = "", date_to: str = "", status: str = "",
                      account_key: str = "", request_id: int = 0) -> list:
    """Lịch nội dung. Ngày YYYY-MM-DD. status: idea, drafting, review (chờ duyệt), changes (cần sửa), ready (đã duyệt),
    posted, cancelled. Mỗi bài có warnings (chỗ trống [ ], từ ngữ cần kiểm tra, checklist chưa xong)."""
    return _req("GET", "/api/contents", params=_clean({
        "date_from": date_from, "date_to": date_to, "status": status, "account_key": account_key,
        "brand_id": brand_id, "request_id": request_id}))


@mcp.tool()
def get_content(content_id: int) -> dict:
    """Chi tiết một bài: brief, caption, checklist, việc liên quan, cảnh báo, lịch sử và góp ý của người duyệt."""
    x = _req("GET", f"/api/contents/{content_id}")
    if isinstance(x, dict) and "error" not in x:
        x["activity"] = _req("GET", "/api/activity", params={"item_type": "content", "item_id": content_id})
    return x


@mcp.tool()
def create_content(title: str, brand_id: str, account_key: str = "", planned_at: str = "", brief: str = "",
                   caption: str = "", campaign_id: int = 0, assignee: str = "", status: str = "idea",
                   checklist: list = None, request_id: int = 0, format: str = "",
                   hook: str = "", script: str = "", hashtags: list = None, cta: str = "") -> dict:
    """Thêm bài vào lịch. planned_at 'YYYY-MM-DDTHH:MM' (giờ VN). status: idea, drafting, review.
    format (định dạng bài, nên luôn điền để sau này so sánh hiệu quả): video_ngan (Reels/Shorts/TikTok), video, carousel, anh, chu, link, live, story, khac.
    hook, script, hashtags, cta: tự đồng bộ vào 2 nút Nội dung / Đăng trên giao diện.
    checklist ví dụ ["Ảnh thật tại quán", "Nhạc từ thư viện nền tảng"]."""
    body = _clean({"title": title, "account_key": account_key, "planned_at": planned_at, "brief": brief,
                   "caption": caption, "assignee": assignee, "status": status, "brand_id": brand_id,
                   "campaign_id": campaign_id, "request_id": request_id, "format": format,
                   "hook": hook, "script": script, "cta": cta})
    if checklist:
        body["checklist"] = checklist
    if hashtags:
        body["hashtags"] = hashtags
    return _req("POST", "/api/contents", json=body)


@mcp.tool()
def update_content(content_id: int, title: str = "", planned_at: str = "", brief: str = "", caption: str = "",
                   assignee: str = "", status: str = "", account_key: str = "", checklist: list = None,
                   format: str = "", hook: str = "", script: str = "", hashtags: list = None, cta: str = "") -> dict:
    """Cập nhật bài. Chỉ truyền trường cần đổi. status: idea, drafting, review, changes (không được ready/posted).
    hook, script, hashtags, cta: tự đồng bộ vào 2 nút Nội dung / Đăng trên giao diện.
    format: video_ngan (Reels/Shorts/TikTok), video, carousel, anh, chu, link, live, story, khac."""
    body = _clean({"title": title, "planned_at": planned_at, "brief": brief, "caption": caption,
                   "assignee": assignee, "status": status, "account_key": account_key, "format": format,
                   "hook": hook, "script": script, "cta": cta})
    if checklist is not None:
        body["checklist"] = checklist
    if hashtags is not None:
        body["hashtags"] = hashtags
    return _req("PATCH", f"/api/contents/{content_id}", json=body)


@mcp.tool()
def attach_media(brand_id: str, local_path: str, kind: str = "", title: str = "",
                 content_id: int = 0, task_id: int = 0, request_id: int = 0) -> dict:
    """Gắn file video (.mp4/.mov/.webm) hoặc giọng đọc (.mp3/.wav/.m4a) đã tạo xong trên máy chủ vào bài/việc/yêu cầu
    để nhân viên xem trực tiếp trên trình duyệt (chỉ gọi khi file video/audio đã tạo xong thật trên ổ đĩa)."""
    return _req("POST", "/api/media/attach", json=_clean({
        "brand_id": brand_id, "local_path": local_path, "kind": kind, "title": title,
        "content_id": content_id, "task_id": task_id, "request_id": request_id}))


@mcp.tool()
def remove_item(item_type: str, item_id: int) -> dict:
    """Bỏ một việc/bài/chiến dịch DO CHÍNH YÊU CẦU NÀY TẠO (vào thùng rác, người dùng khôi phục được).
    item_type: task, content, campaign."""
    path = {"task": "tasks", "content": "contents", "campaign": "campaigns"}.get(item_type)
    if not path:
        return {"error": "item_type: task, content, campaign"}
    return _req("DELETE", f"/api/{path}/{item_id}")


@mcp.tool()
def add_comment(item_type: str, item_id: int, text: str, link: str = "") -> dict:
    """Thêm bình luận vào việc/bài (item_type: task, content, campaign) — vd nói đã làm gì, còn thiếu gì."""
    return _req("POST", "/api/activity", json=_clean({"item_type": item_type, "item_id": item_id, "text": text,
                                                       "link": link}))


# ---- Yêu cầu người dùng gửi từ SocialHub ----

@mcp.tool()
def list_requests(status: str = "pending", brand_id: str = "") -> dict:
    """Các yêu cầu người dùng gõ trên SocialHub. status: pending, processing, done, error, hoặc "" = tất cả.
    Xử lý theo kind: plan (lập kế hoạch), item (làm 1 việc/bài: target_type/target_id), followup (góp ý cho
    parent_id), report (báo cáo), free. Truyền request_id (gốc) vào mọi mục và kết thúc bằng finish_request."""
    return _req("GET", "/api/requests", params=_clean({"status": status, "brand_id": brand_id,
                                                        "include_children": "true"}))


@mcp.tool()
def finish_request(request_id: int, summary: str, status: str = "done") -> dict:
    """Kết thúc một yêu cầu: summary = kết quả/tóm tắt tiếng Việt cho người dùng (markdown được). status: done | error."""
    return _req("PATCH", f"/api/requests/{request_id}", json={"status": status, "result": summary})


@mcp.tool()
def ask_clarification(request_id: int, questions: str) -> dict:
    """Hỏi người yêu cầu bổ sung khi yêu cầu thiếu dữ kiện cốt lõi (không tạo/sửa mục nào trước đó).
    questions: 1-4 câu hỏi đánh số, mỗi câu có gợi ý lựa chọn/giá trị mặc định (markdown). Gọi xong thì dừng,
    KHÔNG gọi finish_request; khi người dùng trả lời, bạn sẽ được chạy lại kèm câu trả lời."""
    return _req("PATCH", f"/api/requests/{request_id}", json={"status": "need_info", "result": questions})


@mcp.tool()
def submit_video_proposal(request_id: int, proposal: str) -> dict:
    """Gửi PHIẾU ĐỀ XUẤT SẢN XUẤT VIDEO cho nhân viên kiểm duyệt & xác nhận TRƯỚC KHI chạy tạo/edit video.
    proposal (markdown) phải có đủ: (1) Kịch bản & thông tin chính, (2) Giọng đọc (Voice) đề xuất,
    (3) Kiểu đồ họa/phong cách/tỷ lệ/thời lượng, (4) Ước tính mức tiêu hao credit/tài nguyên,
    (5) Đánh giá video nguồn có sẵn đã đạt chuẩn chưa (nếu edit từ video có sẵn).
    Gọi xong thì DỪNG NGAY, KHÔNG chạy tạo video và KHÔNG gọi finish_request — chờ nhân viên bấm Xác nhận."""
    return _req("PATCH", f"/api/requests/{request_id}", json={"status": "awaiting_confirm", "result": proposal})


@mcp.tool()
def inspect_video(local_path: str) -> dict:
    """Kiểm tra thông số kỹ thuật video có sẵn (độ phân giải, tỷ lệ khung hình, FPS, âm thanh, thời lượng)
    và đánh giá xem video đã đạt chuẩn để edit/đăng chưa."""
    return _req("POST", "/api/media/inspect", json={"local_path": local_path})


@mcp.tool()
def estimate_media_cost(kind: str = "video", duration: int = 30, quality: str = "standard",
                        include_voice: bool = True, script_text: str = "") -> dict:
    """Tính ước tính mức tiêu hao credit/tài nguyên cho video hoặc giọng đọc theo bảng định mức hệ thống."""
    return _req("POST", "/api/media/quote", json={
        "kind": kind,
        "config": {"duration": duration, "quality": quality, "include_voice": include_voice},
        "script_text": script_text,
    })


# ---- Số liệu & báo cáo ----

@mcp.tool()
def record_stats(account_key: str, metrics: dict, day: str = "", source: str = "browser") -> dict:
    """Ghi số liệu một KÊNH cho một ngày. metrics ví dụ {"followers": 1520, "views": 8300, "likes": 640}.
    followers là số cộng dồn; views/reach/likes/comments/shares là số trong ngày. day YYYY-MM-DD (trống = hôm nay)."""
    return _req("POST", "/api/stats", json=_clean({"account_key": account_key, "metrics": metrics, "day": day,
                                                    "source": source}))


@mcp.tool()
def record_post_stats(content_id: int, metrics: dict, source: str = "browser") -> dict:
    """Ghi số liệu của MỘT BÀI đã đăng: {"views":..., "reach":..., "likes":..., "comments":..., "shares":..., "saves":...}."""
    return _req("PUT", f"/api/contents/{content_id}/stats", json={"metrics": metrics, "source": source})


@mcp.tool()
def save_channel_posts(account_key: str, posts: list[dict], followers: int = -1, source: str = "browser") -> dict:
    """Ghi số liệu NHIỀU BÀI của 1 kênh đọc được từ trình duyệt (cùng link = cập nhật số mới).
    posts: [{"url": link riêng của bài (bắt buộc), "published_at": "YYYY-MM-DD" hoặc "YYYY-MM-DDTHH:MM",
    "title": dòng đầu caption, "format": video_ngan|video|carousel|anh|chu|link|live|story,
    "views", "likes", "comments", "shares", "saves"}]. Số không chắc thì bỏ trống. followers: tổng follower hiện tại
    (-1 = không đọc được)."""
    body = {"account_key": account_key, "posts": posts, "source": source}
    if followers is not None and followers >= 0:
        body["followers"] = followers
    return _req("POST", "/api/posts/record", json=body)


@mcp.tool()
def save_daily_stats(account_key: str, rows: list[dict], source: str = "browser") -> dict:
    """Ghi số liệu KÊNH theo NHIỀU NGÀY (đọc từ TikTok Studio / Meta Business Suite...).
    rows: [{"day": "YYYY-MM-DD", "metrics": {"views": .., "reach": .., "likes": .., "comments": .., "shares": ..,
    "profile_views": .., "engagements": .., "follows": ..}}]. Số TRONG NGÀY (không cộng dồn). Không ghi hôm nay."""
    return _req("POST", "/api/stats/daily", json={"account_key": account_key, "rows": rows, "source": source})


@mcp.tool()
def get_stats(days: int = 30, metric: str = "", account_key: str = "", brand_id: str = "") -> list:
    """Số liệu kênh theo ngày (để phân tích xu hướng)."""
    return _req("GET", "/api/stats", params=_clean({"days": days, "metric": metric, "account_key": account_key,
                                                     "brand_id": brand_id}))


@mcp.tool()
def get_report(days: int = 7, brand_id: str = "") -> dict:
    """Báo cáo N ngày so với N ngày trước đó. type=cumulative (follower): first/last/change; type=daily (lượt xem,
    thích...): total/avg/change_pct. Kèm số bài đã đăng, số việc xong, và số liệu bất thường (anomalies)."""
    return _req("GET", "/api/report", params=_clean({"days": days, "brand_id": brand_id}))


@mcp.tool()
def get_post_performance(brand_id: str, days: int = 30) -> dict:
    """Hiệu quả từng bài đã đăng (lượt xem, tương tác, tỉ lệ, giờ đăng), xếp từ tốt đến kém; missing_stats = bài
    chưa có số liệu. Dùng để học giờ/định dạng hiệu quả khi lập kế hoạch."""
    return _req("GET", "/api/posts/performance", params={"brand_id": brand_id, "days": days})


@mcp.tool()
def get_format_performance(brand_id: str, days: int = 30) -> dict:
    """Hiệu quả theo ĐỊNH DẠNG bài (video ngắn, carousel, ảnh...) trong N ngày, so với N ngày trước đó:
    by_format (toàn dự án) và by_account (từng kênh): cur/prev = {n: số bài, avg_views, avg_engagement,
    engagement_rate}, trend = % thay đổi lượt xem TB; best_by_account; top/bottom = bài tốt/kém nhất; untagged = số
    bài chưa gắn format. Gồm bài lấy từ API, file import và bài trong lịch có số liệu."""
    return _req("GET", "/api/formats", params={"brand_id": brand_id, "days": days})


@mcp.tool()
def check_project_md(text: str) -> dict:
    """Kiểm tra nội dung file du_an.md TRƯỚC KHI nén zip để import vào SocialHub (không lưu gì).
    Trả về tên dự án và các kênh mà hub đọc được, errors (bắt buộc sửa), warnings (nên sửa).
    Sửa đến khi ok = true và tên + kênh đúng như thực tế rồi mới nén zip."""
    return _req("POST", "/api/projects/check", json={"text": text})


@mcp.tool()
def list_project_files(brand_id: str) -> dict:
    """Tài nguyên của dự án (import từ file zip: code tạo video, ảnh, font, template, kịch bản...).
    Đọc file .md hướng dẫn trong đó (read_project_file) để biết cách sản xuất của dự án.
    SẢN XUẤT (chạy code, dựng video...) LÀM TRÊN MÁY CỦA BẠN, không làm trên máy chủ hub:
    dùng download_project_files để tải gói về máy."""
    return _req("GET", f"/api/brands/{brand_id}/files")


@mcp.tool()
def read_project_file(brand_id: str, path: str) -> dict:
    """Đọc nội dung chữ một file trong tài nguyên dự án (path lấy từ list_project_files). Tối đa ~200KB;
    file ảnh/video/font báo binary: tải cả gói về máy để dùng."""
    return _req("GET", f"/api/brands/{brand_id}/file", params={"path": path, "text": 1})


@mcp.tool()
def download_project_files(brand_id: str, folder: str = "") -> dict:
    """Tải TOÀN BỘ tài nguyên dự án về máy đang chạy Claude để sản xuất nội dung.
    folder: thư mục đích (mặc định ~/SocialHub/<brand_id>). Tải lại sẽ ghi đè file cùng tên, không xóa file
    bạn tạo thêm (vd thư mục output). Sản xuất xong: ghi tiến độ/kết quả/link file vào việc tương ứng
    (update_task result, link) để hub ghi nhận."""
    path = f"/api/brands/{brand_id}/files.zip"
    if os.getenv("SOCIALHUB_ON_SERVER") == "1":
        return {"error": "Đang chạy trên máy chủ hub: không tải/sản xuất ở đây. Đọc file bằng read_project_file; "
                         "việc sản xuất giao cho nhân viên làm trên máy của họ."}
    if INPROCESS:
        return {"how": "Bạn đang nối với hub qua mạng nên hub không ghi file vào máy bạn được. Tải gói bằng lệnh:",
                "command": f'curl -L -H "X-SocialHub-Token: <mã kết nối trong cấu hình MCP>" "<địa chỉ hub>{path}" '
                           f'-o {brand_id}.zip  rồi giải nén vào thư mục làm việc',
                "path": path, "auth_header": "X-SocialHub-Token"}
    import io
    import zipfile
    from pathlib import Path
    dest = Path(folder).expanduser() if folder else Path.home() / "SocialHub" / brand_id
    r = http.get(path, timeout=600)
    if r.status_code >= 400:
        return {"error": r.status_code, "detail": r.text[:300]}
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    n = 0
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        for i in z.infolist():
            target = (root / i.filename).resolve()
            if root not in target.parents or i.is_dir():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(i))
            n += 1
    return {"ok": True, "folder": str(root), "files": n}


@mcp.tool()
def get_channel_profile(brand_id: str, account_key: str) -> dict:
    """Đọc cấu hình chuyên sâu của 1 kênh (B3): link trend & từ khóa (B3.1), đối tượng thu hút đã xác nhận (B3.2),
    và đường dẫn local_path các ảnh nhân vật đại diện kênh trên máy chủ (B3.3) để dựng ảnh/video."""
    return _req("GET", f"/api/brands/{brand_id}/channels/{account_key}/profile")


@mcp.tool()
def list_improvements(brand_id: str) -> list:
    """Danh sách đề xuất cải tiến kênh (B13-B14): share/tham gia group FB cùng chủ đề, tối ưu kịch bản bằng AI nền tảng."""
    return _req("GET", f"/api/brands/{brand_id}/improvements")


@mcp.tool()
def refresh_api_stats() -> dict:
    """Bảo tool lấy ngay số liệu cho các kênh có cấu hình API (cần quyền quản lý)."""
    return _req("POST", "/api/jobs/stats/run")


if __name__ == "__main__":
    mcp.run()
