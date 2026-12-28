"""Claude API (chạy trên máy chủ): phỏng vấn dự án, đọc website / kênh công khai, phân tích + gợi ý lịch.

Cần ANTHROPIC_API_KEY trong .env. Mọi lần gọi được ghi vào bảng ai_usage (token + chi phí USD) theo workspace.
"""
import json
import os
import re
import shutil
import subprocess
import threading
from datetime import datetime, timedelta, timezone

from . import proc
from .config import INTERNAL_MODE
from .db import execute, now_iso, one, query

MODEL = os.getenv("AI_MODEL", "claude-opus-5-5")

# Giá USD / 1 triệu token: (input, output, cache read). Ghi cache = 1.25 × input.
PRICES = {"claude-opus-5-5": (4.0, 20.0, 0.20), "claude-opus-5": (5.0, 25.0, 0.50), "claude-opus-4-8": (5.0, 25.0, 0.50),
          "claude-sonnet-5-5": (2.0, 10.0, 0.10), "claude-sonnet-5": (2.0, 10.0, 0.20),
          "claude-haiku-5-5": (0.10, 0.50, 0.01)}
WEB_SEARCH_USD = 0.01            # 10 USD / 1000 lượt tìm
VN = timezone(timedelta(hours=7))

SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER,
    user_id INTEGER,
    purpose TEXT,
    model TEXT,
    input_tokens INTEGER, output_tokens INTEGER, cache_read INTEGER, cache_write INTEGER, web_searches INTEGER,
    cost_usd REAL,
    ok INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ai_usage_ws ON ai_usage(workspace_id, created_at);
CREATE TABLE IF NOT EXISTS interviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL,
    user_id INTEGER,
    status TEXT NOT NULL DEFAULT 'draft',    -- draft|review|done|cancelled
    qa TEXT NOT NULL DEFAULT '[]',           -- [{q:{...}, a:...}]
    current TEXT,                            -- câu hỏi đang chờ trả lời
    website TEXT,                            -- tóm tắt website (JSON)
    profile TEXT,                            -- hồ sơ AI đề xuất (JSON)
    brand_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER,
    brand_id TEXT NOT NULL,
    kind TEXT NOT NULL,                      -- channels|plan
    status TEXT NOT NULL DEFAULT 'running',  -- running|done|error
    data TEXT,
    error TEXT,
    created_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ai_reports_brand ON ai_reports(brand_id, kind, id);
CREATE TABLE IF NOT EXISTS ai_works (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER,
    brand_id TEXT NOT NULL,
    content_id INTEGER,
    kind TEXT NOT NULL,                      -- video|carousel|caption
    length TEXT NOT NULL DEFAULT 'medium',
    title TEXT NOT NULL,
    request TEXT,                            -- yêu cầu người dùng
    status TEXT NOT NULL DEFAULT 'running',  -- running|review|approved|error
    versions TEXT NOT NULL DEFAULT '[]',     -- [{n, data, feedback, created_at, created_by}]
    approved_version INTEGER,
    approved_by TEXT, approved_at TEXT,
    error TEXT,
    created_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ai_works_brand ON ai_works(brand_id, id);
"""

_schema_done = False


def ensure_schema():
    global _schema_done
    if _schema_done:
        return
    from .db import tx
    with tx() as c:
        c.executescript(SCHEMA)
        cols = [r[1] for r in c.execute("PRAGMA table_info(ai_works)")]
        if "task_id" not in cols:
            c.execute("ALTER TABLE ai_works ADD COLUMN task_id INTEGER")
    _schema_done = True


class AIError(Exception):
    pass


def claude_cli():
    cmd = os.getenv("CLAUDE_CMD", "claude").strip() or "claude"
    return shutil.which(cmd) or ""


def enabled():
    return bool(os.getenv("ANTHROPIC_API_KEY")) or (INTERNAL_MODE and bool(claude_cli()))


_client = None
_client_lock = threading.Lock()


def client():
    global _client
    with _client_lock:
        if _client is None:
            import anthropic
            _client = anthropic.Anthropic(max_retries=2, timeout=300)
        return _client


def cost_usd(model, inp, out, cread, cwrite, searches=0):
    pin, pout, pread = PRICES.get(model, PRICES["claude-opus-5-5"])
    return round((inp * pin + out * pout + cread * pread + cwrite * pin * 1.25) / 1e6 + searches * WEB_SEARCH_USD, 6)


def _vn_today():
    return datetime.now(VN).strftime("%Y-%m-%d")


def used_today(wid):
    start = datetime.now(VN).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    return one("SELECT COUNT(*) n FROM ai_usage WHERE workspace_id=? AND created_at >= ?",
               (wid, start.strftime("%Y-%m-%dT%H:%M:%S")))["n"]


def check_quota(wid):
    from . import billing
    lim = billing.limit(wid, "ai_daily")
    if lim and used_today(wid) >= lim:
        raise AIError(f"Hôm nay workspace đã dùng hết {lim} lượt AI của gói. Mai dùng tiếp, hoặc nâng cấp VIP.")


def _record(wid, uid, purpose, model, usage, ok=True):
    g = lambda o, k: int(getattr(o, k, 0) or 0) if o is not None else 0
    stu = getattr(usage, "server_tool_use", None)
    inp, out = g(usage, "input_tokens"), g(usage, "output_tokens")
    cr, cw, ws = g(usage, "cache_read_input_tokens"), g(usage, "cache_creation_input_tokens"), g(stu, "web_search_requests")
    execute("INSERT INTO ai_usage(workspace_id, user_id, purpose, model, input_tokens, output_tokens, cache_read, cache_write, "
            "web_searches, cost_usd, ok, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (wid, uid, purpose, model, inp, out, cr, cw, ws, cost_usd(model, inp, out, cr, cw, ws), 1 if ok else 0, now_iso()))


def _parse_json(text):
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text or "", re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    raise AIError("AI trả kết quả không đọc được, thử lại.")


def _run_via_cli(wid, uid, purpose, system, content, schema):
    """Chế độ nội bộ: dùng tài khoản Claude đăng nhập sẵn trên máy (lệnh `claude`) khi chưa có ANTHROPIC_API_KEY."""
    cli = claude_cli()
    if not cli:
        raise AIError("Máy chủ chưa có ANTHROPIC_API_KEY và chưa cài lệnh `claude` (Claude Code).")
    parts = [system, "", "--- DỮ LIỆU & YÊU CẦU ---"]
    if isinstance(content, list):
        for blk in content:
            if isinstance(blk, dict) and blk.get("type") == "text":
                parts.append(blk.get("text") or "")
    else:
        parts.append(str(content or ""))
    parts += [
        "",
        "--- YÊU CẦU ĐỊNH DẠNG ĐẦU RA ---",
        "CHỈ trả về DUY NHẤT 1 đối tượng JSON hợp lệ (không giải thích thêm, không bọc markdown) tuân thủ đúng JSON Schema sau:",
        json.dumps(schema, ensure_ascii=False),
    ]
    prompt = "\n".join(parts)
    cmd = [cli, "-p", "--output-format", "text"]
    m = os.getenv("CLAUDE_MODEL", "").strip()
    if m:
        cmd += ["--model", m]
    try:
        r = proc.run(cmd, prompt, timeout=300)
    except subprocess.TimeoutExpired:
        raise AIError("Claude trên máy chạy quá thời gian (5 phút), thử lại.")
    except OSError as e:
        raise AIError(f"Không gọi được lệnh claude trên máy: {e}")
    if r.returncode != 0:
        err = (r.stderr or r.stdout or "").strip()[:250]
        raise AIError(f"Claude trên máy báo lỗi: {err or 'mã thoát ' + str(r.returncode)}")
    out = _parse_json(r.stdout)
    execute(
        "INSERT INTO ai_usage(workspace_id, user_id, purpose, model, input_tokens, output_tokens, cache_read, cache_write, "
        "web_searches, cost_usd, ok, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (wid, uid, purpose, "claude-cli-local", 0, 0, 0, 0, 0, 0.0, 1, now_iso()),
    )
    return out


def run(wid, uid, purpose, system, content, schema, effort="medium", web=False, max_tokens=16000):
    """1 lần hỏi Claude, trả về dict đúng schema. Ưu tiên ANTHROPIC_API_KEY; nội bộ tự fallback sang Claude CLI trên máy."""
    if not os.getenv("ANTHROPIC_API_KEY"):
        if INTERNAL_MODE and claude_cli():
            return _run_via_cli(wid, uid, purpose, system, content, schema)
        raise AIError("Máy chủ chưa có ANTHROPIC_API_KEY (Claude API). Quản trị viên thêm vào file .env rồi khởi động lại.")
    check_quota(wid)
    import anthropic
    kw = dict(model=MODEL, max_tokens=max_tokens, system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
              thinking={"type": "adaptive"},
              output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
              betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    if web:
        kw["tools"] = [{"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": 4},
                       {"type": "web_search_20260318", "name": "web_search", "max_uses": 4}]
    messages = [{"role": "user", "content": content}]
    resp = None
    try:
        for _ in range(4):                                 # pause_turn: công cụ web chạy lâu -> gửi lại để Claude làm tiếp
            resp = client().beta.messages.create(messages=messages, **kw)
            _record(wid, uid, purpose, resp.model, resp.usage)
            if resp.stop_reason != "pause_turn":
                break
            messages = messages + [{"role": "assistant", "content": resp.content}]
    except anthropic.AuthenticationError:
        raise AIError("ANTHROPIC_API_KEY không đúng hoặc đã bị thu hồi.")
    except anthropic.PermissionDeniedError:
        raise AIError("Tài khoản Claude API không có quyền dùng model này.")
    except anthropic.RateLimitError:
        raise AIError("Claude API đang quá tải / hết hạn mức. Thử lại sau ít phút.")
    except anthropic.BadRequestError as e:
        msg = str(getattr(e, "message", e))
        if "credit" in msg.lower() or "balance" in msg.lower():
            raise AIError("Tài khoản Claude API hết tiền. Quản trị viên nạp thêm ở console.anthropic.com.")
        raise AIError(f"Claude API từ chối yêu cầu: {msg[:300]}")
    except anthropic.APIStatusError as e:
        raise AIError(f"Claude API lỗi ({e.status_code}). Thử lại sau.")
    except anthropic.APIConnectionError:
        raise AIError("Máy chủ không kết nối được Claude API (mạng).")
    if resp.stop_reason == "refusal":
        raise AIError("AI từ chối nội dung này. Sửa lại thông tin rồi thử lại.")
    if resp.stop_reason == "max_tokens":
        raise AIError("Kết quả quá dài, AI bị cắt giữa chừng. Thử lại với ít tuần hơn.")
    texts = [b.text for b in resp.content if getattr(b, "type", "") == "text"]
    if not texts:
        raise AIError("AI không trả kết quả, thử lại.")
    return _parse_json(texts[-1])


# ---------------------------------------------------------------- phỏng vấn dự án

MAX_QUESTIONS = 14
PLATFORMS = ["facebook", "instagram", "tiktok", "youtube"]
FORMATS = ["video_ngan", "video", "carousel", "anh", "chu", "link", "live", "story", "khac"]

INTERVIEW_SYSTEM = """Bạn là chuyên viên tư vấn social media, đang phỏng vấn chủ một dự án/thương hiệu bằng tiếng Việt để lập hồ sơ thương hiệu cho công cụ quản lý mạng xã hội.

Cách hỏi:
- Mỗi lượt chỉ hỏi ĐÚNG 1 câu, ngắn, dễ hiểu với người không chuyên. Không hỏi lại điều đã có trong câu trả lời trước hoặc trong tóm tắt website.
- Ưu tiên câu có lựa chọn sẵn (type single hoặc multi, 3-7 lựa chọn sát với ngành của họ) để người dùng bấm nhanh; dùng text khi cần họ tự viết.
- type url khi xin link (website, kênh). type image khi xin logo/ảnh sản phẩm (chỉ hỏi 1 lần, cho phép bỏ qua).
- Thứ tự gợi ý: ngành & sản phẩm chính, khách hàng mục tiêu, mục tiêu trên mạng xã hội, các kênh đang có (xin link từng kênh trong 1 câu text, mỗi link 1 dòng), giọng văn, điều cấm kỵ / không được nói, đối thủ hoặc kênh tham khảo, tần suất đăng mong muốn, logo.
- allow_skip = true với câu không bắt buộc. hint: 1 câu ví dụ ngắn để họ dễ trả lời (có thể rỗng).
- key: mã ngắn tiếng Anh không dấu cho ý đang hỏi (vd industry, audience, goals, channels, tone, taboo, competitors, frequency, logo).

Khi đã đủ thông tin (thường 8-12 câu) hoặc khi được yêu cầu kết thúc: done = true, question rỗng, và điền profile:
- name: tên dự án.
- channels: các kênh của CHÍNH dự án (không lấy kênh đối thủ/tham khảo), platform thuộc facebook|instagram|tiktok|youtube, handle là link hoặc @tên đúng như người dùng đưa.
- profile_md: hồ sơ thương hiệu dạng markdown tiếng Việt, bắt đầu bằng "# <tên>", các mục: ## Giới thiệu, ## Sản phẩm / dịch vụ, ## Khách hàng mục tiêu, ## Mục tiêu trên mạng xã hội, ## Kênh, ## Giọng văn, ## Không được, ## Đối thủ / tham khảo, ## Tần suất đăng. Chỉ ghi điều người dùng đã nói hoặc có trên website; mục nào chưa có thì ghi "- (chưa có)". Không bịa số liệu, giá, ưu đãi.
Khi done = false thì profile để trống (name "", channels [], profile_md "")."""

INTERVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "done": {"type": "boolean"},
        "key": {"type": "string"},
        "question": {"type": "string"},
        "type": {"type": "string", "enum": ["text", "single", "multi", "url", "image"]},
        "options": {"type": "array", "items": {"type": "string"}},
        "hint": {"type": "string"},
        "allow_skip": {"type": "boolean"},
        "profile": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "channels": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"platform": {"type": "string", "enum": PLATFORMS}, "handle": {"type": "string"}},
                    "required": ["platform", "handle"], "additionalProperties": False}},
                "profile_md": {"type": "string"},
            },
            "required": ["name", "channels", "profile_md"], "additionalProperties": False,
        },
    },
    "required": ["done", "key", "question", "type", "options", "hint", "allow_skip", "profile"],
    "additionalProperties": False,
}

FIRST_QUESTION = {"key": "name", "question": "Dự án / thương hiệu của bạn tên là gì?", "type": "text", "options": [],
                  "hint": "vd: Cà phê Mộc", "allow_skip": False}
WEBSITE_QUESTION = {"key": "website", "question": "Dự án có website hoặc trang giới thiệu không? Dán link để mình đọc trước, đỡ phải hỏi nhiều.",
                    "type": "url", "options": [], "hint": "vd: https://camoc.vn — không có thì bấm Bỏ qua", "allow_skip": True}


def _answer_text(q, a):
    if a is None or a == "":
        return "(bỏ qua)"
    if isinstance(a, list):
        return ", ".join(str(x) for x in a)
    if isinstance(a, dict) and a.get("file"):
        return "(đã tải ảnh lên)"
    return str(a)


def interview_content(iv, finish=False, images=None):
    qa = json.loads(iv["qa"] or "[]")
    lines = [f"Hôm nay: {_vn_today()}.", "", "Các câu đã hỏi và trả lời:"]
    for i, x in enumerate(qa, 1):
        lines.append(f"{i}. [{x['q'].get('key')}] {x['q'].get('question')}\n   → {_answer_text(x['q'], x.get('a'))}")
    web = json.loads(iv["website"]) if iv.get("website") else None
    if web:
        lines += ["", "Tóm tắt website của dự án (AI đọc tự động):", json.dumps(web, ensure_ascii=False)]
    n = len(qa)
    if finish or n >= MAX_QUESTIONS:
        lines += ["", "Hãy KẾT THÚC ngay: done = true và điền profile từ thông tin đang có."]
    else:
        lines += ["", f"Đã hỏi {n} câu (tối đa {MAX_QUESTIONS}). Hỏi câu tiếp theo, hoặc kết thúc nếu đã đủ."]
    content = [{"type": "text", "text": "\n".join(lines)}]
    for img in images or []:
        content.insert(0, {"type": "image", "source": {"type": "base64", "media_type": img[0], "data": img[1]}})
    return content


def clean_question(q):
    t = q.get("type") if q.get("type") in ("text", "single", "multi", "url", "image") else "text"
    opts = [str(o)[:120] for o in (q.get("options") or []) if str(o).strip()][:10]
    if t in ("single", "multi") and len(opts) < 2:
        t = "text"
    return {"key": str(q.get("key") or "")[:40], "question": str(q.get("question") or "")[:500], "type": t,
            "options": opts if t in ("single", "multi") else [], "hint": str(q.get("hint") or "")[:200],
            "allow_skip": bool(q.get("allow_skip"))}


WEBSITE_SYSTEM = """Bạn đọc website của một doanh nghiệp/dự án để lập hồ sơ thương hiệu. Dùng web_fetch đọc link được đưa (và tối đa 2 trang con liên quan như Giới thiệu, Sản phẩm). Trả lời bằng tiếng Việt, chỉ ghi điều thấy trên trang, không bịa. Nếu không đọc được trang thì found = false."""
WEBSITE_SCHEMA = {
    "type": "object",
    "properties": {
        "found": {"type": "boolean"},
        "name": {"type": "string"},
        "summary": {"type": "string"},
        "products": {"type": "array", "items": {"type": "string"}},
        "audience": {"type": "string"},
        "tone": {"type": "string"},
        "social_links": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["found", "name", "summary", "products", "audience", "tone", "social_links"],
    "additionalProperties": False,
}


# ---------------------------------------------------------------- đọc kênh công khai

CHANNELS_SYSTEM = """Bạn đọc số liệu CÔNG KHAI của các kênh mạng xã hội (không đăng nhập) bằng web_fetch / web_search.
Với mỗi kênh: mở link kênh (hoặc tìm theo tên/handle), lấy số người theo dõi, tổng lượt thích (nếu nền tảng hiển thị), số bài/video, lượt xem trung bình vài bài gần nhất, ngày bài mới nhất, các chủ đề gần đây.
Chỉ ghi con số thực sự nhìn thấy; không thấy thì để null. Không đoán. Ghi chú ngắn bằng tiếng Việt (vd "trang yêu cầu đăng nhập, chỉ thấy số follower")."""
_NUM = {"anyOf": [{"type": "integer"}, {"type": "null"}]}
CHANNELS_SCHEMA = {
    "type": "object",
    "properties": {
        "channels": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "platform": {"type": "string", "enum": PLATFORMS},
                "url": {"type": "string"},
                "found": {"type": "boolean"},
                "followers": _NUM, "total_likes": _NUM, "posts_count": _NUM, "recent_avg_views": _NUM,
                "last_post_date": {"type": "string"},
                "recent_topics": {"type": "array", "items": {"type": "string"}},
                "notes": {"type": "string"},
            },
            "required": ["platform", "url", "found", "followers", "total_likes", "posts_count", "recent_avg_views",
                         "last_post_date", "recent_topics", "notes"],
            "additionalProperties": False}},
    },
    "required": ["channels"], "additionalProperties": False,
}

PROFILE_URL = {"facebook": "https://www.facebook.com/{}", "instagram": "https://www.instagram.com/{}/",
               "tiktok": "https://www.tiktok.com/@{}", "youtube": "https://www.youtube.com/@{}"}


def channel_url(platform, handle):
    h = (handle or "").strip()
    if not h:
        return ""
    if re.match(r"^(https?://)?([a-z0-9-]+\.)*(facebook|fb|instagram|tiktok|youtube|youtu)\.(com|be)/", h, re.I):
        return h if h.lower().startswith("http") else "https://" + h
    h = h.lstrip("@").strip()
    return PROFILE_URL[platform].format(h) if platform in PROFILE_URL and re.match(r"^[A-Za-z0-9_.\-]{2,60}$", h) else h


# ---------------------------------------------------------------- phân tích + lịch gợi ý

PLAN_SYSTEM = """Bạn là chiến lược gia social media cho thị trường Việt Nam. Từ hồ sơ thương hiệu, số liệu kênh và lịch đã có, hãy:
1) Phân tích ngắn gọn, cụ thể (điểm mạnh, điểm yếu, cơ hội), dựa trên số liệu thật được đưa; thiếu số liệu thì nói rõ là thiếu, không bịa.
2) Lập lịch nội dung gợi ý cho số tuần được yêu cầu, bắt đầu từ ngày mai: chỉ cho các kênh dự án đang có; tần suất vừa sức (theo mong muốn trong hồ sơ, nếu không có thì 3-5 bài/tuần/kênh); giờ đăng hợp lý cho người Việt; xen kẽ nhiều dạng nội dung; không trùng ngày giờ với lịch đã có.
Mỗi bài: title ngắn, format (video_ngan = video ngắn/reels, video = video dài, carousel, anh = ảnh đơn, chu = bài chữ, live = livestream, story), brief (ý tưởng + cách làm, 2-4 câu), caption_idea (1-2 câu mở đầu), goal (mục tiêu bài).
Tuyệt đối không bịa giá, khuyến mãi, sự kiện chưa có trong "thông tin đã chốt". Viết tiếng Việt."""
PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "strengths": {"type": "array", "items": {"type": "string"}},
        "weaknesses": {"type": "array", "items": {"type": "string"}},
        "opportunities": {"type": "array", "items": {"type": "string"}},
        "kpis": {"type": "array", "items": {"type": "string"}},
        "items": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "date": {"type": "string"}, "time": {"type": "string"},
                "platform": {"type": "string", "enum": PLATFORMS},
                "format": {"type": "string", "enum": FORMATS}, "title": {"type": "string"}, "brief": {"type": "string"},
                "caption_idea": {"type": "string"}, "goal": {"type": "string"},
            },
            "required": ["date", "time", "platform", "format", "title", "brief", "caption_idea", "goal"],
            "additionalProperties": False}},
    },
    "required": ["summary", "strengths", "weaknesses", "opportunities", "kpis", "items"],
    "additionalProperties": False,
}


def clean_plan_items(items, platforms):
    out, today = [], _vn_today()
    for it in items or []:
        if not isinstance(it, dict):
            continue
        d, t = str(it.get("date") or ""), str(it.get("time") or "")
        try:
            d = datetime.strptime(d, "%Y-%m-%d").strftime("%Y-%m-%d")      # bỏ ngày không có thật (2026-99-99)
        except ValueError:
            continue
        if d <= today or it.get("platform") not in platforms:
            continue
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
            t = "19:00"
        out.append({"date": d, "time": t, "platform": it["platform"], "format": it.get("format") if it.get("format") in FORMATS else "khac",
                    "title": str(it.get("title") or "")[:200], "brief": str(it.get("brief") or "")[:2000],
                    "caption_idea": str(it.get("caption_idea") or "")[:600], "goal": str(it.get("goal") or "")[:200]})
    out.sort(key=lambda x: (x["date"], x["time"]))
    return out[:120]


def start_report(wid, brand_id, kind, who):
    if one("SELECT id FROM ai_reports WHERE brand_id=? AND kind=? AND status='running' AND updated_at > ?",
           (brand_id, kind, (datetime.now(timezone.utc) - timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%S"))):
        raise AIError("Đang chạy rồi, chờ xong rồi xem kết quả.")
    return execute("INSERT INTO ai_reports(workspace_id, brand_id, kind, status, created_by, created_at, updated_at) "
                   "VALUES (?,?,?,?,?,?,?)", (wid, brand_id, kind, "running", who, now_iso(), now_iso()))


def finish_report(rid, data=None, error=None):
    execute("UPDATE ai_reports SET status=?, data=?, error=?, updated_at=? WHERE id=?",
            ("error" if error else "done", json.dumps(data, ensure_ascii=False) if data is not None else None,
             error, now_iso(), rid))


def report_out(r):
    if not r:
        return None
    return {"id": r["id"], "kind": r["kind"], "status": r["status"], "error": r["error"], "created_by": r["created_by"],
            "created_at": r["created_at"], "data": json.loads(r["data"]) if r["data"] else None}


def latest_report(brand_id, kind):
    return report_out(one("SELECT * FROM ai_reports WHERE brand_id=? AND kind=? ORDER BY id DESC LIMIT 1", (brand_id, kind)))


def recover_stale():
    """Khi máy chủ khởi động lại: gỡ các việc AI đang bị kẹt 'running' giữa chừng."""
    ensure_schema()
    msg = "Máy chủ khởi động lại giữa chừng, vui lòng thử lại."
    n = 0
    for r in query("SELECT id FROM ai_reports WHERE status='running'"):
        execute("UPDATE ai_reports SET status='error', error=?, updated_at=? WHERE id=?", (msg, now_iso(), r["id"]))
        n += 1
    for w in query("SELECT id, versions FROM ai_works WHERE status='running'"):
        vs = json.loads(w["versions"] or "[]")
        execute("UPDATE ai_works SET status=?, error=?, updated_at=? WHERE id=?",
                ("review" if vs else "error", msg, now_iso(), w["id"]))
        n += 1
    return n


def usage_by_workspace(days=30):
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    return query("SELECT u.workspace_id, w.name, COUNT(*) calls, ROUND(SUM(u.cost_usd),4) cost_usd, "
                 "SUM(u.input_tokens) input_tokens, SUM(u.output_tokens) output_tokens "
                 "FROM ai_usage u LEFT JOIN workspaces w ON w.id=u.workspace_id WHERE u.created_at >= ? "
                 "GROUP BY u.workspace_id ORDER BY cost_usd DESC", (since,))


def usage_by_type(days=30):
    """Chi phí AI thật 30 ngày tách theo loại: Claude viết/phân tích, ElevenLabs giọng đọc, Veo video."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    rows = query(
        "SELECT CASE purpose WHEN 'elevenlabs_tts' THEN 'elevenlabs' WHEN 'veo_video' THEN 'veo' ELSE 'claude' END svc, "
        "COUNT(*) calls, ROUND(SUM(cost_usd), 4) cost_usd "
        "FROM ai_usage WHERE created_at >= ? GROUP BY svc ORDER BY cost_usd DESC",
        (since,),
    )
    labels = {"claude": "Claude (phỏng vấn, lịch, kịch bản)", "elevenlabs": "ElevenLabs (giọng đọc)", "veo": "Google Veo (video)"}
    for r in rows:
        r["label"] = labels.get(r["svc"], r["svc"])
    return rows


# ---------------------------------------------------------------- giao việc viết: kịch bản / carousel / caption

WORK_KINDS = {"video": "Kịch bản video ngắn + caption", "carousel": "Carousel / ảnh + caption", "caption": "Caption + bình luận"}
WORK_LENGTHS = {"short": "ngắn", "medium": "vừa", "long": "dài"}
MAX_VERSIONS = 10

WORK_SYSTEM = """Bạn là người viết nội dung mạng xã hội cho thương hiệu Việt Nam. Viết bằng tiếng Việt tự nhiên, đúng giọng văn trong hồ sơ thương hiệu, hợp nền tảng đăng.
Quy tắc:
- Tuân thủ mục "Không được" trong hồ sơ. Giá, khuyến mãi, sự kiện, con số: CHỈ dùng điều có trong "Thông tin đã chốt"; không có thì không nhắc.
- hook: câu mở đầu giữ chân người xem trong 1-3 giây đầu.
- kind video: script là các cảnh theo thứ tự (seconds = độ dài cảnh, visual = quay/hiển thị gì, voiceover = lời đọc, on_screen_text = chữ trên màn hình); tổng thời lượng theo độ dài yêu cầu (ngắn ~15-20s, vừa ~30-45s, dài ~60-90s). slides để trống.
- kind carousel: slides là các trang (heading, text, visual = gợi ý hình); ngắn 3-4 trang, vừa 5-7, dài 8-10. script để trống.
- kind caption: script và slides để trống.
- caption: sẵn sàng đăng (không kèm hashtag, hashtag để riêng), độ dài theo yêu cầu. hashtags: 3-8 thẻ liên quan, có dấu #. comments: 2-3 bình luận để chủ kênh tự ghim/mồi thảo luận. cta: lời kêu gọi hành động.
- notes: lưu ý ngắn cho người sản xuất (đạo cụ, nhạc nền gợi ý...), có thể rỗng.
- Khi có góp ý cho bản trước: sửa đúng theo góp ý, giữ lại phần người dùng không chê."""

WORK_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "hook": {"type": "string"},
        "script": {"type": "array", "items": {
            "type": "object",
            "properties": {"seconds": {"type": "integer"}, "visual": {"type": "string"}, "voiceover": {"type": "string"},
                           "on_screen_text": {"type": "string"}},
            "required": ["seconds", "visual", "voiceover", "on_screen_text"], "additionalProperties": False}},
        "slides": {"type": "array", "items": {
            "type": "object",
            "properties": {"heading": {"type": "string"}, "text": {"type": "string"}, "visual": {"type": "string"}},
            "required": ["heading", "text", "visual"], "additionalProperties": False}},
        "caption": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
        "comments": {"type": "array", "items": {"type": "string"}},
        "cta": {"type": "string"},
        "notes": {"type": "string"},
    },
    "required": ["title", "hook", "script", "slides", "caption", "hashtags", "comments", "cta", "notes"],
    "additionalProperties": False,
}


def _sec(v):
    try:
        return max(1, min(120, int(float(v or 3))))
    except (TypeError, ValueError, OverflowError):
        return 3


def _strs(v, sep=None):
    """AI/người dùng đôi khi gửi chuỗi thay vì danh sách."""
    if isinstance(v, str):
        return v.split(sep) if sep else v.split()
    return v if isinstance(v, list) else []


def clean_work(d, kind):
    d = d if isinstance(d, dict) else {}
    s = lambda v, n=4000: str(v or "").strip()[:n]
    dicts = lambda v: [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []
    out = {"title": s(d.get("title"), 200), "hook": s(d.get("hook"), 500), "caption": s(d.get("caption"), 5000),
           "cta": s(d.get("cta"), 500), "notes": s(d.get("notes"), 2000),
           "voice_id": s(d.get("voice_id"), 100),
           "hashtags": [("#" + s(h, 60).lstrip("#")).replace(" ", "") for h in _strs(d.get("hashtags")) if s(h)][:15],
           "comments": [s(c, 1000) for c in _strs(d.get("comments"), "\n") if s(c)][:5],
           "script": [], "slides": []}
    if kind == "video":
        out["script"] = [{"seconds": _sec(x.get("seconds")), "visual": s(x.get("visual"), 1000),
                          "voiceover": s(x.get("voiceover"), 1500), "on_screen_text": s(x.get("on_screen_text"), 300)}
                         for x in dicts(d.get("script"))][:30]
    if kind == "carousel":
        out["slides"] = [{"heading": s(x.get("heading"), 200), "text": s(x.get("text"), 1500), "visual": s(x.get("visual"), 600)}
                         for x in dicts(d.get("slides"))][:15]
    return out


def work_markdown(w, v):
    d = v["data"]
    L = [f"# {d.get('title') or w['title']}", "", f"Loại: {WORK_KINDS.get(w['kind'], w['kind'])} · Bản {v['n']}", ""]
    if d.get("hook"):
        L += ["## Câu mở đầu", d["hook"], ""]
    if d.get("script"):
        L += ["## Kịch bản", ""]
        t = 0
        for i, x in enumerate(d["script"], 1):
            L += [f"**Cảnh {i}** ({t}s–{t + x['seconds']}s)", f"- Hình: {x['visual']}", f"- Lời đọc: {x['voiceover']}"]
            if x["on_screen_text"]:
                L.append(f"- Chữ trên màn hình: {x['on_screen_text']}")
            L.append("")
            t += x["seconds"]
    if d.get("slides"):
        L += ["## Các trang", ""]
        for i, x in enumerate(d["slides"], 1):
            L += [f"**Trang {i}: {x['heading']}**", x["text"], f"_Hình gợi ý: {x['visual']}_", ""]
    L += ["## Caption", d.get("caption", ""), ""]
    if d.get("hashtags"):
        L += [" ".join(d["hashtags"]), ""]
    if d.get("cta"):
        L += ["## Kêu gọi hành động", d["cta"], ""]
    if d.get("comments"):
        L += ["## Bình luận ghim / mồi"] + [f"- {c}" for c in d["comments"]] + [""]
    if d.get("notes"):
        L += ["## Lưu ý sản xuất", d["notes"], ""]
    return "\n".join(L)


FIELD_LABELS = {
    "hook": "Câu mở đầu (hook)",
    "script": "Kịch bản từng cảnh",
    "slides": "Các trang carousel",
    "caption": "Caption đăng bài",
    "hashtags": "Hashtag",
    "comments": "Bình luận ghim / mồi",
    "cta": "Lời kêu gọi hành động (CTA)",
    "notes": "Lưu ý sản xuất / thông tin thêm",
}


def regen_field(wid, uid, context_blocks, current_data, kind, field, instruction=""):
    """Tạo lại 1 trường cụ thể trong nội dung (giữ nguyên các trường khác)."""
    if field == "all":
        res = run(wid, uid, "work_" + kind, WORK_SYSTEM, context_blocks, WORK_SCHEMA, effort="medium")
        return clean_work(res, kind)
    if field not in FIELD_LABELS:
        raise AIError(f"Không hỗ trợ tạo lại trường: {field}")
    prop = WORK_SCHEMA["properties"][field]
    schema = {"type": "object", "properties": {field: prop}, "required": [field], "additionalProperties": False}
    sys_prompt = (
        WORK_SYSTEM
        + f"\n\nLẦN NÀY CHỈ VIẾT LẠI ĐÚNG 1 MỤC: `{field}` ({FIELD_LABELS[field]}). "
        + "Đọc toàn bộ nội dung hiện tại để giữ sự mạch lạc, rồi đề xuất phiên bản mới hay hơn cho mục này."
    )
    req_line = (
        f"Yêu cầu sửa riêng cho mục `{field}`: {instruction.strip()}"
        if (instruction or "").strip()
        else f"Hãy tự động viết lại mục `{field}` ({FIELD_LABELS[field]}) theo phương án mới cuốn hút hơn, khác bản hiện tại."
    )
    blocks = list(context_blocks) + [{
        "type": "text",
        "text": "\n".join([
            "# Nội dung hiện tại",
            json.dumps(current_data or {}, ensure_ascii=False),
            "",
            req_line,
        ]),
    }]
    res = run(wid, uid, "work_regen_" + field, sys_prompt, blocks, schema, effort="low", max_tokens=6000)
    merged = {**(current_data or {}), field: res.get(field)}
    return clean_work(merged, kind)
