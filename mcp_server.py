"""MCP server: cho Claude (Claude Desktop / Claude Code / tab "Yêu cầu cho Claude") làm việc marketing trên SocialHub.

Biến môi trường:
- SOCIALHUB_URL   : mặc định http://127.0.0.1:8800
- SOCIALHUB_TOKEN : mã kết nối (xem tab Cài đặt của SocialHub). Bắt buộc khi SocialHub bật đăng nhập.
- SOCIALHUB_ACTOR : tên hiển thị trong lịch sử (mặc định "Claude")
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
    "Hỏi người dùng xác nhận trước khi bỏ mục hoặc tạo hàng loạt (hơn 10 mục), trừ khi đang xử lý một YÊU CẦU "
    "(list_requests) người dùng gửi từ SocialHub: khi đó cứ làm theo yêu cầu, truyền request_id vào mọi mục và kết "
    "thúc bằng finish_request."))


def _req(method, path, **kw):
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
                request_id: int = 0) -> dict:
    """Tạo công việc. due_date YYYY-MM-DD. priority: low, normal, high. content_id = bài mà việc này chuẩn bị cho.
    assignee phải là thành viên có trong list_members."""
    return _req("POST", "/api/tasks", json=_clean({
        "title": title, "description": description, "brand_id": brand_id, "account_key": account_key,
        "assignee": assignee, "due_date": due_date, "priority": priority, "campaign_id": campaign_id,
        "content_id": content_id, "request_id": request_id}))


@mcp.tool()
def update_task(task_id: int, status: str = "", title: str = "", description: str = "", assignee: str = "",
                due_date: str = "", priority: str = "", result: str = "", link: str = "") -> dict:
    """Cập nhật công việc. Chỉ truyền trường cần đổi. status: todo, doing, review (không được 'done').
    result = sản phẩm bạn làm ra (caption, kịch bản, brief...)."""
    return _req("PATCH", f"/api/tasks/{task_id}", json=_clean({
        "status": status, "title": title, "description": description, "assignee": assignee,
        "due_date": due_date, "priority": priority, "result": result, "link": link}))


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
                   checklist: list = None, request_id: int = 0) -> dict:
    """Thêm bài vào lịch. planned_at 'YYYY-MM-DDTHH:MM' (giờ VN). status: idea, drafting, review.
    checklist ví dụ ["Ảnh thật tại quán", "Nhạc từ thư viện nền tảng"]."""
    body = _clean({"title": title, "account_key": account_key, "planned_at": planned_at, "brief": brief,
                   "caption": caption, "assignee": assignee, "status": status, "brand_id": brand_id,
                   "campaign_id": campaign_id, "request_id": request_id})
    if checklist:
        body["checklist"] = checklist
    return _req("POST", "/api/contents", json=body)


@mcp.tool()
def update_content(content_id: int, title: str = "", planned_at: str = "", brief: str = "", caption: str = "",
                   assignee: str = "", status: str = "", account_key: str = "", checklist: list = None) -> dict:
    """Cập nhật bài. Chỉ truyền trường cần đổi. status: idea, drafting, review, changes (không được ready/posted)."""
    body = _clean({"title": title, "planned_at": planned_at, "brief": brief, "caption": caption,
                   "assignee": assignee, "status": status, "account_key": account_key})
    if checklist is not None:
        body["checklist"] = checklist
    return _req("PATCH", f"/api/contents/{content_id}", json=body)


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
def refresh_api_stats() -> dict:
    """Bảo tool lấy ngay số liệu cho các kênh có cấu hình API (cần quyền quản lý)."""
    return _req("POST", "/api/jobs/stats/run")


if __name__ == "__main__":
    mcp.run()
