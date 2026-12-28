"""Xử lý "yêu cầu" bằng Claude Code chạy nền (lệnh `claude -p`), dùng gói Claude của người dùng, không cần API key.

Loại yêu cầu (requests.kind):
- plan     : lập kế hoạch -> tạo chiến dịch/việc/bài (preview=1: chỉ đề xuất, chưa tạo)
- item     : làm một việc/bài cụ thể (viết caption, kịch bản, brief...) và ghi kết quả vào chính mục đó
- followup : góp ý tiếp cho một yêu cầu đã xong -> sửa/dời/bỏ các mục yêu cầu đó đã tạo
- report   : báo cáo & phân tích -> viết báo cáo, không tạo mục
- free     : việc lẻ / hỏi đáp

An toàn: Claude chỉ có các công cụ MCP socialhub (--tools "" tắt Bash/Edit...), mỗi lần chạy dùng một token tạm
bị khóa vào đúng dự án + yêu cầu (server từ chối ghi sang dự án khác), không có công cụ xóa vĩnh viễn.
"""
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone

from . import auth, proc
from .config import BASE_DIR, DATA_DIR, INTERNAL_MODE, PORT, get_brand
from .db import execute, log, now_iso, one, query

CLAUDE_CMD = os.getenv("CLAUDE_CMD", "claude")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "")            # bỏ trống = model mặc định của Claude Code
CLAUDE_TIMEOUT = int(os.getenv("CLAUDE_TIMEOUT_SECONDS", "900"))
MAX_ITEMS = int(os.getenv("CLAUDE_MAX_ITEMS", "40"))
DAILY_LIMIT = int(os.getenv("CLAUDE_DAILY_LIMIT", "60"))  # số lần chạy tối đa mỗi ngày (0 = không giới hạn)
# Ở chế độ nội bộ (INTERNAL_MODE=1): mặc định cho phép Claude Core dùng tool/script trên máy chủ
# (Voice GPU, Google Flow, ffmpeg, MCP khác...) để xử lý trọn gói khi nhân viên ra lệnh từ UI.
# Đặt CLAUDE_ALLOW_LOCAL_TOOLS=0 trong .env để khóa chỉ dùng MCP SocialHub.
_allow_local_env = os.getenv("CLAUDE_ALLOW_LOCAL_TOOLS", "").strip().lower()
CLAUDE_ALLOW_LOCAL_TOOLS = (
    INTERNAL_MODE if _allow_local_env == ""
    else _allow_local_env not in ("0", "false", "no", "off")
)

_q = queue.Queue()
_started = False
WEEKDAYS = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]


def claude_path():
    return shutil.which(CLAUDE_CMD)


def daily_status():
    since = datetime.now(timezone(timedelta(hours=7))).replace(hour=0, minute=0, second=0).astimezone(timezone.utc)
    # đếm từng LẦN CHẠY (thử lại, góp ý, xóa yêu cầu đều không làm mất lượt đã dùng)
    n = one("SELECT COUNT(*) n FROM claude_runs WHERE started_at >= ?", (since.replace(microsecond=0).isoformat(),))["n"]
    return {"used": n, "limit": DAILY_LIMIT}


def _mcp_config():
    # Không ghi token/mật khẩu vào file: MCP server con nhận qua biến môi trường kế thừa từ tiến trình claude.
    cfg = {"mcpServers": {"socialhub": {"command": sys.executable, "args": [str(BASE_DIR / "mcp_server.py")]}}}
    p = DATA_DIR / "claude_runner_mcp.json"
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def _now_line():
    now = datetime.now(timezone(timedelta(hours=7)))
    return f"Bây giờ là {now:%H:%M} {WEEKDAYS[now.weekday()]} ngày {now:%Y-%m-%d} (giờ Việt Nam)."


COMMON = """Bạn là trưởng nhóm marketing, làm việc trong SocialHub qua các công cụ MCP "socialhub".
{now}
Dự án: "{name}" (brand_id="{bid}"). Chỉ làm việc trong dự án này.
Luôn đọc trước: get_brand_knowledge("{bid}") — gồm quy tắc thương hiệu, "thông tin đã chốt" (facts: giá, ưu đãi,
lịch... còn hiệu lực) và danh sách thành viên kèm kỹ năng.
- Giá, ưu đãi, điều kiện, ngày giờ sự kiện: CHỈ lấy từ facts hoặc từ câu trả lời trong "Trao đổi bổ sung" của người
  yêu cầu (khi dùng số từ câu trả lời, nhắc trong summary: "quản lý nên thêm vào Thông tin đã chốt"). Không có thì để
  chỗ trống dạng [cần chốt: ...].
- Nếu phần quy tắc thương hiệu còn trống: chỉ viết brief/khung caption, đánh dấu [cần thông tin thương hiệu].
- Giao việc (assignee) CHỈ cho thành viên có trong danh sách, theo kỹ năng, cân khối lượng việc (list_members).
  Khi tạo task, BẮT BUỘC phân loại rõ executor="ai" (việc AI làm: viết kịch bản, tạo ảnh/video, nghiên cứu
  trend, chạy đề xuất cải tiến) hoặc executor="human" (việc nhân sự làm: quay chụp, duyệt nội dung, đăng tay).
- QUY CHUẨN DỰNG VIDEO (mặc định thời lượng 24 giây / video):
  1) Chất liệu: lấy ảnh nhân vật đại diện của kênh (đọc qua get_channel_profile) làm ảnh gốc → tạo ảnh tự nhiên
     qua Higgfields hoặc tạo ảnh biến thể từ ảnh gốc qua ChatGPT; kịch bản 24s phân tích bằng Claude hoặc AI FB Reel
     (qua điều khiển trình duyệt máy chủ).
  2) Luôn gửi Phiếu đề xuất để nhân sự chốt kịch bản & chọn giọng đọc (Microsoft Edge miễn phí) trước khi dựng.
  3) Dựng video: ghép ảnh (Google Flow) + kịch bản 24s + giọng đọc đã chọn + ffmpeg → gắn video thành phẩm qua
     attach_media để nhân sự kiểm duyệt và xuất đầy đủ bảng thông tin (Caption, Hashtag, Cmt, CTA, Credit).
- QUY TẮC NGHIỆP VỤ QUAN TRỌNG: Tab "Yêu cầu" trên UI CHỈ dùng để nhân viên gửi lệnh, KHÔNG hiển thị danh sách kết quả
  ở đó. Nhân viên sẽ xem TẤT CẢ task, kịch bản, đề xuất và video thành phẩm tại tab "2. Phân tích & Lịch".
  Vì vậy, với MỌI yêu cầu tạo nội dung/video/việc từ tab Yêu cầu:
  + BẮT BUỘC tạo hoặc cập nhật bài trong lịch (`create_content` / `update_content` với `planned_at` mặc định là hôm nay
    nếu không chỉ định ngày khác, điền đầy đủ `hook`, `script`, `caption`, `hashtags`, `cta`, `request_id={root}`).
  + Nếu có file video/audio thành phẩm, gắn thẳng vào `content_id` của bài đó qua `attach_media(..., content_id=...,
    request_id={root})` để nhân viên bấm xem, duyệt và xuất thông tin ngay trong tab "2. Phân tích & Lịch".
  + Với yêu cầu tạo/edit video: BƯỚC 1 hãy tạo bài ở trạng thái `drafting` kèm kịch bản 24s, giọng đọc đề xuất và ghi chú
    ước tính credit/đánh giá video nguồn trong `brief`/`caption` để nhân viên mở popup **Nội dung** tại tab "2. Phân tích
    & Lịch" chọn giọng Microsoft Edge, chỉnh sửa và bấm xác nhận xuất video.
- {exec_rule}
- Không dùng từ ngữ tuyệt đối/khó chứng minh theo luật quảng cáo (nhất, số 1, duy nhất, 100%, cam kết...).
- SocialHub không đăng bài. Bạn không được đặt bài sang "ready"/"posted" hay việc sang "done" (người duyệt làm).
- Mọi mục tạo/sửa phải truyền request_id={root}.
- Khi tạo hoặc viết nội dung cho bài (create_content / update_content): ngoài caption và brief, hãy điền luôn hook,
  script (kịch bản video), hashtags, cta nếu phù hợp để tự đồng bộ thẳng vào 2 nút "Nội dung" & "Đăng" trên giao diện.
- Nếu đã có file video (.mp4) hoặc giọng đọc (.mp3) tạo xong trên máy chủ cho yêu cầu/bài/việc này, gọi
  attach_media(brand_id="{bid}", local_path=..., content_id=..., task_id=..., request_id={root}) để hiện khung xem
  trực tiếp trên màn hình cho nhân viên (CHỈ gắn khi file đã tạo xong thật).
- QUY TRÌNH BẮT BUỘC 2 BƯỚC CHO YÊU CẦU TẠO / EDIT VIDEO (kể cả khi gửi ở mục Chat/Việc lẻ):
  + BƯỚC 1 (CHƯA CÓ "[ĐÃ XÁC NHẬN SẢN XUẤT]" trong Trao đổi bổ sung): TUYỆT ĐỐI KHÔNG chạy tạo/render video hay
    gọi tool tốn tài nguyên ngay! Hãy gọi estimate_media_cost(...) để lấy đúng mức tiêu hao credit; nếu có video nguồn
    có sẵn để edit thì gọi inspect_video(local_path) để kiểm tra độ phân giải, tỷ lệ, FPS, âm thanh xem đã đạt chuẩn
    chưa. Sau đó soạn PHIẾU ĐỀ XUẤT SẢN XUẤT (markdown) gồm đủ 5 mục:
      1) Kịch bản & thông tin chính (Hook, các cảnh, lời đọc, CTA)
      2) Giọng đọc (Voice) đề xuất (tên/tông giọng, nhịp độ)
      3) Kiểu đồ họa & phong cách (tỷ lệ khung hình, phong cách, phụ đề, nhạc nền, thời lượng)
      4) Ước tính mức tiêu hao credit / tài nguyên
      5) Đánh giá video nguồn có sẵn (nếu edit: Đạt chuẩn / Chưa đạt ở điểm nào & hướng xử lý)
    Rồi gọi submit_video_proposal(request_id={rid}, proposal=...) và DỪNG NGAY (không gọi finish_request).
    Nếu nhân viên gửi góp ý chỉnh sửa phương án (chưa xác nhận), hãy cập nhật lại Phiếu đề xuất và gọi lại
    submit_video_proposal để chờ xác nhận.
  + BƯỚC 2 (ĐÃ CÓ "[ĐÃ XÁC NHẬN SẢN XUẤT]" trong Trao đổi bổ sung): Lúc này mới tiến hành sản xuất thật theo đúng
    phương án đã chốt, đồng bộ nội dung vào bài (create_content/update_content), gắn file .mp4/.mp3 thành phẩm qua
    attach_media(...) và báo cáo hoàn tất qua finish_request(request_id={rid}, summary=...).
- HỎI BỔ SUNG khi cần: sau khi đọc thông tin dự án, nếu yêu cầu thiếu dữ kiện QUAN TRỌNG mà giả định sai sẽ phải làm lại
  nhiều (vd: không rõ làm cho sản phẩm/chương trình/sự kiện nào; chương trình khuyến mãi mà facts chưa có mức ưu đãi,
  thời gian, điều kiện; không rõ khoảng thời gian hay kênh khi điều đó thay đổi hẳn kế hoạch; yêu cầu mơ hồ kiểu
  "làm gì đó cho Tết"), thì KHÔNG tạo/sửa mục nào, gọi ask_clarification(request_id={rid}, questions=...):
  1-4 câu hỏi ngắn, đánh số, mỗi câu có gợi ý lựa chọn hoặc giá trị mặc định (vd "Mặc định: 2 tuần từ thứ Hai tới").
  Sau đó DỪNG, không gọi finish_request. Chi tiết nhỏ (giờ đăng, số bài/kênh, người phụ trách...) thì tự giả định hợp
  lý và ghi rõ trong summary, không hỏi. Đã có phần "Trao đổi bổ sung" thì dùng câu trả lời đó và làm tiếp; chỉ hỏi
  lại nếu câu trả lời vẫn thiếu điều cốt lõi.
- Xong việc thì BẮT BUỘC gọi finish_request(request_id={rid}, summary=...) — tóm tắt tiếng Việt ngắn gọn, dễ hiểu."""

KIND_PROMPTS = {
    "plan": """YÊU CẦU #{rid} (lập kế hoạch):
<yeu_cau>
{text}
</yeu_cau>
Cách làm:
1. Đọc hiện trạng: list_accounts (kênh của dự án), list_campaigns, list_tasks, list_content_plan (từ hôm nay),
   get_post_performance (bài nào/giờ nào hiệu quả 30 ngày qua), get_format_performance (format nào đang lên/xuống
   từng kênh) để học từ kết quả cũ, tránh trùng lịch.
2. Tự phân tích: mục tiêu, khoảng thời gian, kênh, khối lượng, người phụ trách. Thiếu điều cốt lõi thì hỏi bổ sung
   (xem quy tắc HỎI BỔ SUNG); thiếu chi tiết nhỏ thì giả định hợp lý và ghi rõ.
{preview_rule}""",
    "plan_create": """3. Đợt có thời hạn thì tạo 1 chiến dịch (create_campaign) kèm KPI đo được nếu yêu cầu có mục tiêu
   (kpis: followers_gain / posts / post_views / post_engagement).
4. Mỗi bài = create_content: planned_at 'YYYY-MM-DDTHH:MM', account_key đúng kênh, format (video_ngan, video,
   carousel, anh, chu, link, live, story; ưu tiên format đang hiệu quả theo get_format_performance), brief (ý tưởng), caption gợi ý,
   status "drafting", checklist các việc cần xác nhận theo quy tắc dự án (vd "Ảnh thật tại quán").
   Việc chuẩn bị = create_task với content_id của bài đó, due_date trước ngày đăng 1-3 ngày, assignee theo kỹ năng.
   Rải đều, tối đa 2 bài/kênh/ngày, không xếp vào quá khứ. Tối đa {max_items} mục. Không xóa gì.
5. Summary: hiểu yêu cầu thế nào, đã tạo gì (số chiến dịch/việc/bài, khoảng ngày), giả định, gợi ý.""",
    "plan_preview": """3. CHẾ ĐỘ XEM TRƯỚC: KHÔNG tạo/sửa mục nào. Viết kế hoạch đề xuất vào summary dạng danh sách:
   chiến dịch (nếu có, kèm KPI), từng bài (ngày giờ, kênh, ý tưởng), từng việc (người, hạn), giả định.
   Người dùng sẽ bấm "Áp dụng" để bạn tạo đúng như đề xuất ở lượt sau.""",
    "item": """YÊU CẦU #{rid}: làm {target_label} #{target_id}.
Ghi chú thêm của người nhờ: <ghi_chu>{text}</ghi_chu>
Cách làm:
1. Đọc mục: {get_tool}({target_id}) (kèm lịch sử/bình luận), và bài/việc liên quan nếu có.
2. Làm đúng việc được giao (viết caption, kịch bản video, brief thiết kế, 2-3 phương án tiêu đề...), theo giọng
   thương hiệu và thông tin đã chốt.
3. Ghi kết quả vào CHÍNH mục đó: {write_rule}
   Thêm 1 bình luận ngắn (add_comment) nói đã làm gì / còn thiếu gì.
4. Tự kiểm tra theo quy tắc dự án trước khi chuyển "review"; nêu chỗ chưa chắc trong summary.
5. Không tạo mục mới (trừ khi thật cần, tối đa 3).""",
    "followup": """YÊU CẦU GỐC #{root}: <yeu_cau_goc>{root_text}</yeu_cau_goc>
Kết quả lần trước: <ket_qua>{root_result}</ket_qua>
GÓP Ý MỚI (#{rid}) từ {who}: <gop_y>{text}</gop_y>
Cách làm:
1. Xem các mục yêu cầu gốc đã tạo: list_tasks(request_id={root}), list_content_plan(request_id={root}), list_campaigns.
2. Làm theo góp ý: SỬA/dời các mục đó (update_task/update_content/update_campaign); bỏ mục không cần bằng
   remove_item (vào thùng rác, khôi phục được). Chỉ tạo mới khi góp ý yêu cầu thêm. Không tạo bản trùng.
3. Nếu góp ý là "Áp dụng kế hoạch đã đề xuất": tạo đúng các mục như kết quả lần trước (create_campaign/content/task,
   content_id cho việc chuẩn bị, tối đa {max_items} mục).
4. Summary: đã sửa/bỏ/thêm gì.""",
    "report": """YÊU CẦU #{rid} (báo cáo & phân tích):
<yeu_cau>
{text}
</yeu_cau>
Cách làm: dùng get_report(days, brand_id) (chỉ số theo kỳ, có so với kỳ trước; follower là cộng dồn, các chỉ số khác
là tổng theo ngày), get_post_performance, get_format_performance (hiệu quả theo định dạng bài), list_campaigns (KPI), list_tasks (việc trễ theo người), list_content_plan.
KHÔNG tạo/sửa mục nào. Viết báo cáo vào summary bằng markdown ngắn gọn: tóm tắt 3 dòng, số liệu chính từng kênh
(tăng/giảm, % so kỳ trước), bài tốt nhất/kém nhất và vì sao có thể, tiến độ KPI, việc trễ theo người, 3 đề xuất cụ thể.
Số nào không có dữ liệu thì nói rõ, không bịa.""",
    "free": """YÊU CẦU #{rid}:
<yeu_cau>
{text}
</yeu_cau>
Làm đúng và gọn theo yêu cầu (vd thêm 1 việc, trả lời câu hỏi về dự án, gợi ý ý tưởng). Nếu đây là yêu cầu tạo/edit
video, BẮT BUỘC tuân thủ QUY TRÌNH 2 BƯỚC (đề xuất qua submit_video_proposal trước → chỉ sản xuất sau khi có xác nhận).
Chỉ tạo mục khi yêu cầu nói rõ (tối đa 10). Trả lời/ghi kết quả trong summary.""",
    "video": """YÊU CẦU #{rid} (Tạo / Edit video):
<yeu_cau>
{text}
</yeu_cau>
BẮT BUỘC tuân thủ QUY TRÌNH 2 BƯỚC:
- Nếu CHƯA có "[ĐÃ XÁC NHẬN SẢN XUẤT]" trong Trao đổi bổ sung: chỉ đọc kiến thức dự án, gọi inspect_video nếu có video
  nguồn có sẵn, gọi estimate_media_cost để ước tính credit, soạn đầy đủ 5 mục Phiếu đề xuất sản xuất rồi gọi
  submit_video_proposal(request_id={rid}, proposal=...) và DỪNG NGAY.
- Nếu ĐÃ có "[ĐÃ XÁC NHẬN SẢN XUẤT]": tiến hành sản xuất thật theo đúng phương án đã chốt, lưu nội dung vào bài
  (create_content/update_content với hook, script, caption, hashtags, cta), gắn video thành phẩm qua attach_media(...,
  request_id={root}) và gọi finish_request(request_id={rid}, summary=...).""",
}


def build_prompt(req, brand):
    rid, root = req["id"], (req["parent_id"] or req["id"])
    kind = req["kind"] or "plan"
    exec_rule = (
        "Bạn đang chạy trên MÁY CHỦ NỘI BỘ và được phép chạy công cụ/script trên máy (Voice GPU, Google Flow, ffmpeg, "
        "tài nguyên dự án, MCP đã cài sẵn...). Khi nhân viên ra lệnh sản xuất nội dung/giọng đọc/video hoặc chạy quy "
        "trình trên máy chủ, hãy TỰ CHỦ ĐỘNG xử lý trọn gói, sau đó gọi attach_media(brand_id=\"{bid}\", "
        "local_path=..., content_id=..., task_id=..., request_id={root}) để gắn file kết quả (.mp4/.mp3) lên UI cho "
        "nhân viên xem trực tiếp, rồi báo cáo rõ ràng qua finish_request."
    ).format(bid=req["brand_id"], root=root) if CLAUDE_ALLOW_LOCAL_TOOLS else (
        "Dự án có thể có tài nguyên (list_project_files, read_project_file): đọc file hướng dẫn trong đó (vd mục "
        "\"Cách sản xuất nội dung\") để giao việc đúng người, đúng công cụ. Bạn đang chạy trên máy chủ: KHÔNG sản "
        "xuất/chạy code; việc sản xuất giao cho nhân viên (ghi rõ cách làm, file nào trong tài nguyên vào mô tả việc)."
    )
    f = dict(now=_now_line(), name=brand["name"], bid=req["brand_id"], rid=rid, root=root, text=req["text"],
             max_items=MAX_ITEMS, who=req["requested_by"] or "người dùng", exec_rule=exec_rule)
    head = COMMON.format(**f)
    if kind == "plan":
        body = KIND_PROMPTS["plan"].format(**f, preview_rule=(KIND_PROMPTS["plan_preview"] if req["preview"]
                                                              else KIND_PROMPTS["plan_create"].format(**f)))
    elif kind == "item":
        is_task = req["target_type"] == "task"
        body = KIND_PROMPTS["item"].format(
            **f, target_label="công việc" if is_task else "bài đăng", target_id=req["target_id"],
            get_tool="get_task" if is_task else "get_content",
            write_rule=("update_task(task_id, result=<sản phẩm đầy đủ>, status='review')." if is_task else
                        "update_content(content_id, caption=..., brief=... nếu cần, checklist nếu cần, status='review')."))
    elif kind == "followup":
        r0 = one("SELECT * FROM requests WHERE id=?", (root,)) or {}
        body = KIND_PROMPTS["followup"].format(**f, root_text=r0.get("text", ""), root_result=(r0.get("result") or "")[:6000])
    else:
        body = KIND_PROMPTS.get(kind, KIND_PROMPTS["free"]).format(**f)
    if kind != "followup":
        have = _created_items(root)
        if have:
            body += ("\n\nLƯU Ý: lần chạy trước bị dừng giữa chừng và đã tạo các mục sau cho yêu cầu này. KHÔNG tạo trùng, "
                     "hãy kiểm tra rồi cập nhật/bổ sung phần còn thiếu:\n" + "\n".join(have))
    qa = json.loads(req.get("qa") or "[]")
    if qa:
        body += "\n\nTRAO ĐỔI BỔ SUNG với người yêu cầu (đã trả lời câu hỏi của bạn):\n" + "\n".join(
            f"<hoi>{x['q']}</hoi>\n<dap nguoi=\"{x.get('by', '')}\">{x['a']}</dap>" for x in qa)
    try:
        from . import workflow
        wctx = workflow.channel_context_text(req["brand_id"])
        if wctx:
            body += "\n\nBỘ NHỚ CONTEXT DỰ ÁN & CẤU HÌNH TỪNG KÊNH:\n" + wctx[:6000]
    except Exception:
        pass
    return head + "\n\n" + body


def _created_items(root, since=None):
    out = []
    for t, name, label in (("campaigns", "name", "Chiến dịch"), ("contents", "title", "Bài"), ("tasks", "title", "Việc")):
        for r in query(f"SELECT id, {name} title FROM {t} WHERE request_id=? AND deleted_at IS NULL"
                       + (" AND created_at >= ?" if since else "") + " ORDER BY id LIMIT 40", (root, since) if since else (root,)):
            out.append(f"- {label} #{r['id']}: {r['title']}")
    return out


def _fail(rid, message, **extra):
    """Ghi lỗi, nhưng không đè lên kết quả Claude đã kịp ghi (done / hỏi lại / chờ xác nhận)."""
    cur = one("SELECT status FROM requests WHERE id=?", (rid,))
    if cur and cur["status"] in ("processing", "pending"):
        _set(rid, "error", message, **extra)
        return True
    return False


def _set(rid, status, result=None, **extra):
    sets, vals = ["status=?", "updated_at=?"], [status, now_iso()]
    if result is not None:
        sets.append("result=?")
        vals.append(result)
    for k, v in extra.items():
        sets.append(f"{k}=?")
        vals.append(v)
    execute(f"UPDATE requests SET {', '.join(sets)} WHERE id=?", vals + [rid])


def process(rid):
    req = one("SELECT * FROM requests WHERE id=?", (rid,))
    if not req or req["status"] not in ("pending", "processing"):
        return
    brand = get_brand(req["brand_id"])
    if not brand:
        return _set(rid, "error", f"Không tìm thấy dự án {req['brand_id']}")
    exe = claude_path()
    if not exe:
        return _set(rid, "pending", "Máy chưa có Claude Code nên yêu cầu đang chờ. Mở Claude Desktop (đã nối MCP "
                                    "SocialHub) và nói: \"xử lý các yêu cầu đang chờ trong SocialHub\".")
    ds = daily_status()
    if DAILY_LIMIT and ds["used"] >= DAILY_LIMIT:
        return _set(rid, "error", f"Đã dùng hết hạn mức {DAILY_LIMIT} lần chạy Claude hôm nay "
                                  f"(CLAUDE_DAILY_LIMIT trong .env). Bấm 'Thử lại' vào ngày mai.")
    _set(rid, "processing", "")
    execute("INSERT INTO claude_runs(request_id, started_at) VALUES (?,?)", (rid, now_iso()))
    log("INFO", f"Claude bắt đầu xử lý yêu cầu #{rid} ({req['kind']})")
    root = req["parent_id"] or req["id"]
    token = auth.new_run_token(req["brand_id"], root)
    env = {**os.environ, "SOCIALHUB_URL": f"http://127.0.0.1:{PORT}", "SOCIALHUB_TOKEN": token,
           "SOCIALHUB_ACTOR": f"Claude (YC #{root})", "PYTHONIOENCODING": "utf-8"}
    if not CLAUDE_ALLOW_LOCAL_TOOLS:
        env["SOCIALHUB_ON_SERVER"] = "1"
    if CLAUDE_ALLOW_LOCAL_TOOLS:
        # Chế độ nội bộ: cho phép Claude Core dùng đầy đủ công cụ local (Bash, Read/Write, MCP khác trên máy chủ)
        # kết hợp MCP SocialHub để tự động xử lý trọn gói & gắn video/báo cáo về UI.
        cmd = [exe, "-p", "--output-format", "json", "--no-session-persistence",
               "--mcp-config", str(_mcp_config()), "--dangerously-skip-permissions"]
        run_cwd = str(BASE_DIR)
    else:
        cmd = [exe, "-p", "--output-format", "json", "--no-session-persistence",
               "--strict-mcp-config", "--mcp-config", str(_mcp_config()),
               "--tools", "", "--allowedTools", "mcp__socialhub", "--permission-mode", "dontAsk"]
        run_cwd = str(DATA_DIR)
    if CLAUDE_MODEL:
        cmd += ["--model", CLAUDE_MODEL]
    try:
        p = proc.run(cmd, build_prompt(req, brand), timeout=CLAUDE_TIMEOUT, env=env, cwd=run_cwd)
        try:
            out = json.loads(p.stdout or "{}")
        except ValueError:
            out = {}
        if not isinstance(out, dict):
            out = {}
        answer = out.get("result") if isinstance(out.get("result"), str) else ""
        cost = {"cost_usd": out.get("total_cost_usd") or 0, "duration_ms": out.get("duration_ms")}
        cur = one("SELECT status FROM requests WHERE id=?", (rid,))
        if cur and cur["status"] == "processing":          # Claude chưa gọi finish_request
            if p.returncode == 0 and not out.get("is_error") and answer.strip():
                _set(rid, "done", answer.strip(), **cost)
            else:
                err = answer or (p.stderr or p.stdout or "").strip()[-1500:] or (
                    "Claude không trả về nội dung nào. Bấm Thử lại." if p.returncode == 0 else f"mã lỗi {p.returncode}")
                _set(rid, "error", f"Claude Code báo lỗi: {err}", **cost)
        else:
            execute("UPDATE requests SET cost_usd=?, duration_ms=? WHERE id=?", (cost["cost_usd"], cost["duration_ms"], rid))
        n = {t: one(f"SELECT COUNT(*) n FROM {t} WHERE request_id=? AND deleted_at IS NULL", (root,))["n"]
             for t in ("tasks", "contents", "campaigns")}
        # Quy tắc nghiệp vụ: mọi kết quả từ tab Yêu cầu (không phải report/followup) phải hiện ở tab 2. Phân tích & Lịch.
        # Nếu Claude trả kết quả xong mà chưa tạo content/task nào, hệ thống tự tạo 1 bài trên lịch hôm nay để không bao giờ mất kết quả.
        cur_after = one("SELECT status, result, kind, requested_by FROM requests WHERE id=?", (rid,))
        if (cur_after and cur_after["status"] == "done" and cur_after["kind"] in ("free", "video", "plan") and not req["preview"]
                and n["contents"] == 0 and n["tasks"] == 0 and (cur_after["result"] or "").strip()):
            _auto_publish_result_to_calendar(req, root, cur_after["result"])
            n["contents"] = 1
        log("INFO", f"Yêu cầu #{rid} xong: {n['tasks']} việc, {n['contents']} bài, {n['campaigns']} chiến dịch "
                    f"(~${cost['cost_usd']:.3f})")
    except subprocess.TimeoutExpired:
        _fail(rid, f"Quá {CLAUDE_TIMEOUT // 60} phút chưa xong, đã dừng. Các mục đã tạo vẫn được giữ.", cost_usd=0)
        log("ERROR", f"Yêu cầu #{rid}: quá thời gian")
    except Exception as e:
        _fail(rid, f"Không chạy được Claude Code: {e}")
        log("ERROR", f"Yêu cầu #{rid}: {e}")
    finally:
        auth.drop_run_token(token)


def _auto_publish_result_to_calendar(req, root, result_text):
    """Đảm bảo 100% kết quả từ tab Yêu cầu đều có mục hiển thị tại tab 2. Phân tích & Lịch (kèm ai_works & media)."""
    from . import accounts, ai, media
    ai.ensure_schema()
    media.ensure_schema()
    bid = req["brand_id"]
    b = get_brand(bid) or {"accounts": {}}
    first_plat = next(iter((b.get("accounts") or {}).keys()), "")
    acc_key = f"{bid}:{first_plat}" if first_plat else ""
    now_vn = datetime.now(timezone(timedelta(hours=7)))
    planned = f"{now_vn:%Y-%m-%d}T19:30"
    title = (req.get("text") or "Yêu cầu phát sinh").strip().splitlines()[0][:100]
    fmt = "video_ngan" if req.get("kind") == "video" else "khac"
    now = now_iso()
    cid = execute(
        "INSERT INTO contents(title, brief, caption, brand_id, account_key, assignee, planned_at, status, format, request_id, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (title, req.get("text") or "", result_text[:5000], bid, acc_key, req.get("requested_by") or "",
         planned, "review", fmt, root, now, now),
    )
    ws = accounts.project_workspace(bid) or 1
    kind = "video" if fmt == "video_ngan" else "caption"
    data = ai.clean_work({"title": title, "caption": result_text[:5000], "notes": req.get("text") or ""}, kind)
    wid_ = execute(
        "INSERT INTO ai_works(workspace_id, brand_id, content_id, kind, length, title, request, status, versions, created_by, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (ws, bid, cid, kind, "short", title[:120], (req.get("text") or "")[:4000], "review",
         json.dumps([{"n": 1, "data": data, "feedback": "", "created_at": now, "created_by": "Claude Core"}], ensure_ascii=False),
         "Claude Core", now, now),
    )
    # Gắn lại các media_jobs thuộc request_id này vào content_id & work_id vừa tạo
    execute(
        "UPDATE media_jobs SET content_id=COALESCE(content_id, ?), work_id=COALESCE(work_id, ?), updated_at=? WHERE request_id=?",
        (cid, wid_, now, root),
    )
    log("INFO", f"Tự động đưa kết quả yêu cầu #{root} lên tab 2. Phân tích & Lịch (content #{cid})")


def _worker():
    while True:
        rid = _q.get()
        try:
            process(rid)
        except Exception as e:
            log("ERROR", f"Worker yêu cầu #{rid}: {e}")


def enqueue(rid):
    _q.put(rid)


def start():
    """Gọi khi server khởi động: chạy worker và đưa lại các yêu cầu dở dang vào hàng đợi."""
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_worker, daemon=True, name="claude-runner").start()
    for r in query("SELECT id, parent_id, updated_at FROM requests WHERE status='processing'"):
        made = _created_items(r["parent_id"] or r["id"], since=r["updated_at"])
        if made:      # đã tạo mục dở dang: chạy lại từ đầu sẽ tạo trùng -> để người dùng quyết định
            _set(r["id"], "error", f"Máy chủ khởi động lại khi Claude đang làm; đã tạo {len(made)} mục (vẫn giữ). "
                                   "Kiểm tra rồi bấm Thử lại để làm tiếp phần còn thiếu.")
        else:
            _set(r["id"], "pending")
    if claude_path():
        for r in query("SELECT id FROM requests WHERE status='pending' ORDER BY id"):
            enqueue(r["id"])
