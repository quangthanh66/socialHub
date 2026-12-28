"""Quy trình B1 -> B14:
- B1 & B2 : Đặc tả dự án có cấu trúc + AI điền từng ô trống + nạp bộ nhớ context dự án
- B3      : Cấu hình chuyên sâu từng kênh (B3.1 Link trend & từ khóa, B3.2 Phân tích đối tượng + confirm, B3.3 Ảnh nhân vật đại diện)
- B13-B14 : Đề xuất cải tiến kênh (FB share/tham gia group cùng chủ đề, tận dụng AI nền tảng) -> Chốt & yêu cầu tool làm bán tự động
"""
import json
import os
import re
import time
from pathlib import Path

from . import ai
from .config import DATA_DIR, get_brand, write_text_safe
from .db import execute, log, now_iso, one, query, tx

AVATAR_DIR = DATA_DIR / "media" / "avatars"
AVATAR_DIR.mkdir(parents=True, exist_ok=True)
AVATAR_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
MAX_AVATAR_BYTES = 15 * 1024 * 1024

SPEC_FIELDS = [
    ("industry", "Ngành hàng / Lĩnh vực", True),
    ("target_customers", "Khách hàng mục tiêu", True),
    ("products", "Sản phẩm / Dịch vụ kinh doanh", True),
    ("usp", "Điểm khác biệt (USP) & Ưu điểm", False),
    ("brand_voice", "Giọng điệu thương hiệu & Quy tắc nội dung", False),
    ("extra_notes", "Mô tả thêm / Yêu cầu đặc tả tự do", False),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_specs (
    brand_id TEXT PRIMARY KEY,
    industry TEXT NOT NULL DEFAULT '',
    target_customers TEXT NOT NULL DEFAULT '',
    products TEXT NOT NULL DEFAULT '',
    usp TEXT NOT NULL DEFAULT '',
    brand_voice TEXT NOT NULL DEFAULT '',
    extra_notes TEXT NOT NULL DEFAULT '',
    updated_by TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS channel_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    brand_id TEXT NOT NULL,
    account_key TEXT NOT NULL UNIQUE,
    trend_links_json TEXT NOT NULL DEFAULT '[]',
    trend_keywords_json TEXT NOT NULL DEFAULT '[]',
    audience_json TEXT NOT NULL DEFAULT '{}',
    audience_confirmed INTEGER NOT NULL DEFAULT 0,
    audience_confirmed_by TEXT,
    audience_confirmed_at TEXT,
    avatars_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chprof_brand ON channel_profiles(brand_id);
CREATE TABLE IF NOT EXISTS improvements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    brand_id TEXT NOT NULL,
    account_key TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'channel_optimize', -- fb_group_share|fb_group_join|platform_ai_script|channel_optimize
    title TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    daily_limit INTEGER NOT NULL DEFAULT 3,
    status TEXT NOT NULL DEFAULT 'proposed',           -- proposed|approved|running|done|rejected
    request_id INTEGER,
    created_by TEXT,
    approved_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_imp_brand ON improvements(brand_id, id);
"""

_schema_done = False


def ensure_schema():
    global _schema_done
    if _schema_done:
        return
    with tx() as c:
        c.executescript(SCHEMA)
    _schema_done = True


# =====================================================================
# B1 & B2: Đặc tả dự án + kiểm tra trường thiếu + AI fill + nạp context
# =====================================================================

def empty_spec(brand_id=""):
    return {
        "brand_id": brand_id,
        "industry": "",
        "target_customers": "",
        "products": "",
        "usp": "",
        "brand_voice": "",
        "extra_notes": "",
        "updated_by": "",
        "updated_at": "",
    }


def get_spec(brand_id):
    ensure_schema()
    r = one("SELECT * FROM project_specs WHERE brand_id=?", (brand_id,))
    if not r:
        return empty_spec(brand_id)
    return dict(r)


def missing_spec_fields(spec, accounts=None):
    """Trả về danh sách các trường bắt buộc còn thiếu để UI bôi đỏ."""
    miss = []
    for key, label, req in SPEC_FIELDS:
        if req and not str(spec.get(key) or "").strip():
            miss.append({"field": key, "label": label})
    # kênh có trong danh sách là có, trừ khi ghi rõ {"on": False} (bảng kiểm tra lúc import liệt kê cả kênh chưa chọn)
    has = any(a.get("on", True) if isinstance(a, dict) else True for a in (accounts or {}).values())
    if accounts is not None and not has:
        miss.append({"field": "accounts", "label": "Hệ thống kênh mạng xã hội (ít nhất 1 kênh)"})
    return miss


def parse_spec_from_markdown(text):
    """Tách các trường đặc tả từ file .md/.txt khi import .zip/.rar."""
    spec = empty_spec()
    if not text:
        return spec

    def _find_sec(patterns):
        for pat in patterns:
            m = re.search(rf"(?mi)^#{{1,3}}\s*(?:{pat})[^\n]*\n([\s\S]*?)(?=^#{{1,3}}\s|\Z)", text)
            if m and m.group(1).strip():
                return m.group(1).strip()[:2000]
            m2 = re.search(rf"(?mi)^[-*]?\s*\**(?:{pat})\**\s*[:：]\s*(.+)$", text)
            if m2 and m2.group(1).strip():
                return m2.group(1).strip()[:1000]
        return ""

    spec["industry"] = _find_sec([r"ngành\s*(?:hàng|nghề)", r"lĩnh\s*vực", r"industry"])
    spec["target_customers"] = _find_sec([r"khách\s*hàng\s*mục\s*tiêu", r"đối\s*tượng\s*khách\s*hàng", r"khách\s*hàng", r"target"])
    spec["products"] = _find_sec([r"sản\s*phẩm(?:\s*/\s*dịch\s*vụ)?", r"dịch\s*vụ\s*kinh\s*doanh", r"products?"])
    spec["usp"] = _find_sec([r"điểm\s*khác\s*biệt", r"usp", r"lợi\s*thế", r"ưu\s*điểm"])
    spec["brand_voice"] = _find_sec([r"giọng\s*(?:văn|điệu)", r"quy\s*tắc", r"phong\s*cách", r"tone"])
    spec["extra_notes"] = text.strip()[:2500] if not any(spec[k] for k in ("industry", "target_customers", "products")) else ""
    return spec


def save_spec(brand_id, data, who=""):
    ensure_schema()
    cur = get_spec(brand_id)
    merged = {
        "industry": str(data.get("industry", cur["industry"]) or "").strip()[:500],
        "target_customers": str(data.get("target_customers", cur["target_customers"]) or "").strip()[:2000],
        "products": str(data.get("products", cur["products"]) or "").strip()[:3000],
        "usp": str(data.get("usp", cur["usp"]) or "").strip()[:2000],
        "brand_voice": str(data.get("brand_voice", cur["brand_voice"]) or "").strip()[:2000],
        "extra_notes": str(data.get("extra_notes", cur["extra_notes"]) or "").strip()[:4000],
    }
    now = now_iso()
    execute(
        "INSERT INTO project_specs(brand_id, industry, target_customers, products, usp, brand_voice, extra_notes, updated_by, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(brand_id) DO UPDATE SET industry=excluded.industry, target_customers=excluded.target_customers, "
        "products=excluded.products, usp=excluded.usp, brand_voice=excluded.brand_voice, extra_notes=excluded.extra_notes, "
        "updated_by=excluded.updated_by, updated_at=excluded.updated_at",
        (brand_id, merged["industry"], merged["target_customers"], merged["products"],
         merged["usp"], merged["brand_voice"], merged["extra_notes"], who, now),
    )
    sync_spec_to_knowledge(brand_id)
    return get_spec(brand_id)


def sync_spec_to_knowledge(brand_id):
    """B2: Tự động nạp đặc tả B1 vào bộ nhớ context dự án (knowledge/<brand_id>.md)."""
    b = get_brand(brand_id)
    if not b:
        return
    sp = get_spec(brand_id)
    kp = b["knowledge_path"]
    kp.parent.mkdir(parents=True, exist_ok=True)
    cur_txt = kp.read_text(encoding="utf-8") if kp.exists() else f"# {b['name']}\n"
    lines = ["<!-- DAC_TA_BAT_DAU -->", "## Đặc tả dự án"]
    for key, label, _ in SPEC_FIELDS:
        val = (sp.get(key) or "").strip()
        if val:
            lines.append(f"- **{label}:** {val}")
    lines.append("<!-- DAC_TA_KET_THUC -->")
    block = "\n".join(lines)
    old_block = r"<!-- (?:B1_SPEC_START|DAC_TA_BAT_DAU) -->[\s\S]*?<!-- (?:B1_SPEC_END|DAC_TA_KET_THUC) -->"
    if re.search(old_block, cur_txt):
        new_txt = re.sub(old_block, lambda _: block, cur_txt, count=1)
    else:
        new_txt = cur_txt.rstrip() + "\n\n" + block + "\n"
    write_text_safe(kp, new_txt)


def ai_fill_spec_fields(ws, uid, brand_name, current_spec, fields=None):
    """B1: AI dựa trên các thông tin đã nhập để tự điền 1 hoặc nhiều trường còn trống."""
    targets = fields or [k for k, _, _ in SPEC_FIELDS if not str(current_spec.get(k) or "").strip()]
    targets = [k for k in targets if k in {x[0] for x in SPEC_FIELDS}]
    if not targets:
        return {}
    known = [f"- Tên dự án: {brand_name or '(chưa đặt tên)'}"]
    for k, lbl, _ in SPEC_FIELDS:
        v = str(current_spec.get(k) or "").strip()
        if v:
            known.append(f"- {lbl} ({k}): {v}")
    want = [f"- {k} ({dict((x[0], x[1]) for x in SPEC_FIELDS)[k]})" for k in targets]
    prompt = (
        "Bạn là chuyên gia marketing tại Việt Nam. Dựa vào các thông tin dự án đã có dưới đây, hãy đề xuất nội dung "
        "ngắn gọn, thực tế, dễ áp dụng bằng tiếng Việt cho các trường còn trống.\n\n"
        "THÔNG TIN ĐÃ CÓ:\n" + "\n".join(known) + "\n\n"
        "CÁC TRƯỜNG CẦN ĐIỀN:\n" + "\n".join(want) + "\n\n"
        "Trả về DUY NHẤT JSON object có đúng các key trong danh sách cần điền (mỗi giá trị là chuỗi 1-4 câu súc tích)."
    )
    data = ai.call_json(ws, uid, "spec_fill", [{"role": "user", "content": prompt}], max_tokens=1200)
    return {k: str(data.get(k) or "").strip()[:2000] for k in targets if str(data.get(k) or "").strip()}


# =====================================================================
# B3: Cấu hình chuyên sâu từng kênh (B3.1 Trend, B3.2 Đối tượng, B3.3 Avatar)
# =====================================================================

def _ch_out(r, brand_id, account_key):
    if not r:
        return {
            "brand_id": brand_id,
            "account_key": account_key,
            "trend_links": [],
            "trend_keywords": [],
            "audience": {},
            "audience_confirmed": False,
            "audience_confirmed_by": "",
            "audience_confirmed_at": "",
            "avatars": [],
            "updated_at": "",
        }
    return {
        "brand_id": r["brand_id"],
        "account_key": r["account_key"],
        "trend_links": json.loads(r["trend_links_json"] or "[]"),
        "trend_keywords": json.loads(r["trend_keywords_json"] or "[]"),
        "audience": json.loads(r["audience_json"] or "{}"),
        "audience_confirmed": bool(r["audience_confirmed"]),
        "audience_confirmed_by": r["audience_confirmed_by"] or "",
        "audience_confirmed_at": r["audience_confirmed_at"] or "",
        "avatars": json.loads(r["avatars_json"] or "[]"),
        "updated_at": r["updated_at"] or "",
    }


def get_channel_profile(brand_id, account_key):
    ensure_schema()
    r = one("SELECT * FROM channel_profiles WHERE account_key=?", (account_key,))
    return _ch_out(r, brand_id, account_key)


def list_channel_profiles(brand_id):
    ensure_schema()
    rows = query("SELECT * FROM channel_profiles WHERE brand_id=? ORDER BY account_key", (brand_id,))
    return [_ch_out(r, brand_id, r["account_key"]) for r in rows]


def _upsert_channel(brand_id, account_key, **cols):
    ensure_schema()
    cur = one("SELECT * FROM channel_profiles WHERE account_key=?", (account_key,))
    now = now_iso()
    if not cur:
        execute(
            "INSERT INTO channel_profiles(brand_id, account_key, updated_at) VALUES (?,?,?)",
            (brand_id, account_key, now),
        )
    if cols:
        sets = ", ".join(f"{k}=?" for k in cols)
        execute(f"UPDATE channel_profiles SET {sets}, updated_at=? WHERE account_key=?",
                list(cols.values()) + [now, account_key])
    return get_channel_profile(brand_id, account_key)


def save_channel_trends(brand_id, account_key, trend_links, trend_keywords=None):
    links_clean = []
    for x in (trend_links or [])[:30]:
        if isinstance(x, str):
            u = x.strip()
            if u:
                links_clean.append({"url": u[:500], "note": ""})
        elif isinstance(x, dict) and str(x.get("url") or "").strip():
            links_clean.append({"url": str(x["url"]).strip()[:500], "note": str(x.get("note") or "").strip()[:300]})
    upd = {"trend_links_json": json.dumps(links_clean, ensure_ascii=False)}
    if trend_keywords is not None:
        kws = [str(k).strip()[:120] for k in trend_keywords if str(k).strip()][:30]
        upd["trend_keywords_json"] = json.dumps(kws, ensure_ascii=False)
    return _upsert_channel(brand_id, account_key, **upd)


def ai_suggest_channel_trends(ws, uid, brand_id, account_key):
    """B3.1: AI gợi ý từ khóa & ý tưởng video đang lên xu hướng, nhiều view gần đây cho kênh."""
    b = get_brand(brand_id) or {"name": brand_id, "knowledge": ""}
    sp = get_spec(brand_id)
    prof = get_channel_profile(brand_id, account_key)
    plat = account_key.split(":", 1)[1] if ":" in account_key else account_key
    links_txt = "\n".join(f"- {x['url']} ({x.get('note','')})" for x in prof["trend_links"]) or "(chưa có)"
    prompt = (
        f"Bạn là chuyên gia xây kênh {plat.upper()} tại Việt Nam.\n"
        f"Dự án: {b['name']}\nNgành hàng: {sp['industry']}\nSản phẩm: {sp['products']}\n"
        f"Khách hàng mục tiêu: {sp['target_customers']}\n"
        f"Link tham khảo nhân sự đã nhập:\n{links_txt}\n\n"
        "Hãy gợi ý:\n"
        "1. 10 từ khóa tìm kiếm đang lên xu hướng (TikTok / Facebook) để săn video nhiều view gần đây.\n"
        "2. 6 ý tưởng video ngắn 24 giây đang dễ viral cho kênh này.\n"
        'Trả về DUY NHẤT JSON: {"keywords": ["..."], "ideas": [{"title": "...", "hook": "...", "why_viral": "..."}]}'
    )
    data = ai.call_json(ws, uid, "channel_trends", [{"role": "user", "content": prompt}], max_tokens=1500)
    kws = [str(x).strip() for x in (data.get("keywords") or []) if str(x).strip()][:20]
    ideas = data.get("ideas") or []
    merged_kw = kws + [f"💡 {i.get('title','')}: {i.get('hook','')}" for i in ideas[:6] if isinstance(i, dict) and i.get("title")]
    out = _upsert_channel(brand_id, account_key, trend_keywords_json=json.dumps(merged_kw, ensure_ascii=False))
    out["ideas"] = ideas
    return out


def ai_analyze_channel_audience(ws, uid, brand_id, account_key):
    """B3.2: AI phân tích đối tượng thu hút (độ tuổi, ngành nghề, sở thích) để nhân sự kiểm tra & confirm."""
    b = get_brand(brand_id) or {"name": brand_id}
    sp = get_spec(brand_id)
    prof = get_channel_profile(brand_id, account_key)
    plat = account_key.split(":", 1)[1] if ":" in account_key else account_key
    prompt = (
        f"Bạn là chuyên gia phân tích chân dung khán giả kênh {plat.upper()} tại Việt Nam.\n"
        f"Dự án: {b['name']}\nNgành hàng: {sp['industry']}\nSản phẩm: {sp['products']}\n"
        f"Khách hàng mục tiêu chung: {sp['target_customers']}\n"
        f"Từ khóa/trend kênh: {', '.join(prof['trend_keywords'][:10])}\n\n"
        "Phân tích đối tượng thu hút riêng cho kênh này. Trả về DUY NHẤT JSON:\n"
        '{"age_range": "vd 22-35 tuổi", "gender": "vd Nữ 70% / Nam 30%", '
        '"occupations": ["nghề 1", "nghề 2"], "interests": ["sở thích 1", "sở thích 2"], '
        '"pain_points": ["nỗi đau 1", "nỗi đau 2"], "content_angles": ["góc tiếp cận 1", "góc tiếp cận 2"], '
        '"summary": "tóm tắt 2 câu ngắn gọn"}'
    )
    data = ai.call_json(ws, uid, "channel_audience", [{"role": "user", "content": prompt}], max_tokens=1200)
    return _upsert_channel(
        brand_id, account_key,
        audience_json=json.dumps(data, ensure_ascii=False),
        audience_confirmed=0,
    )


def confirm_channel_audience(brand_id, account_key, audience, who):
    """B3.2: Nhân sự chỉnh sửa (nếu cần) và bấm Confirm đối tượng thu hút của kênh."""
    return _upsert_channel(
        brand_id, account_key,
        audience_json=json.dumps(audience or {}, ensure_ascii=False),
        audience_confirmed=1,
        audience_confirmed_by=who,
        audience_confirmed_at=now_iso(),
    )


def add_channel_avatar(brand_id, account_key, data_bytes, filename, note="", who=""):
    """B3.3: Upload ảnh nhân vật đại diện cho kênh làm nguyên liệu dựng video (Higgfields/ChatGPT/Flow)."""
    if not data_bytes:
        raise ValueError("File ảnh rỗng")
    if len(data_bytes) > MAX_AVATAR_BYTES:
        raise ValueError("Ảnh vượt quá 15 MB")
    ext = Path(filename or "").suffix.lower()
    if ext not in AVATAR_EXTS:
        raise ValueError("Chỉ hỗ trợ ảnh .png, .jpg, .jpeg, .webp")
    plat = re.sub(r"[^a-z0-9_-]", "_", account_key.split(":", 1)[-1].lower())
    bdir = AVATAR_DIR / re.sub(r"[^a-z0-9_-]", "_", brand_id.lower()) / plat
    bdir.mkdir(parents=True, exist_ok=True)
    aid = f"av_{int(time.time() * 1000)}"
    fname = f"{aid}{ext}"
    full = bdir / fname
    full.write_bytes(data_bytes)
    rel = f"{re.sub(r'[^a-z0-9_-]', '_', brand_id.lower())}/{plat}/{fname}"
    prof = get_channel_profile(brand_id, account_key)
    avs = list(prof["avatars"])
    avs.append({
        "id": aid,
        "filename": Path(filename).name[:120],
        "rel_path": rel,
        "local_path": str(full.resolve()),
        "url": f"/api/channels/avatar/{rel}",
        "note": (note or "").strip()[:200],
        "uploaded_by": who,
        "uploaded_at": now_iso(),
    })
    return _upsert_channel(brand_id, account_key, avatars_json=json.dumps(avs, ensure_ascii=False))


def delete_channel_avatar(brand_id, account_key, avatar_id):
    prof = get_channel_profile(brand_id, account_key)
    kept = []
    for a in prof["avatars"]:
        if a.get("id") == avatar_id:
            p = (AVATAR_DIR / a["rel_path"]).resolve()
            if str(p).startswith(str(AVATAR_DIR.resolve())) and p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
        else:
            kept.append(a)
    return _upsert_channel(brand_id, account_key, avatars_json=json.dumps(kept, ensure_ascii=False))


def avatar_path(rel_path):
    p = (AVATAR_DIR / rel_path).resolve()
    if not str(p).startswith(str(AVATAR_DIR.resolve())) or not p.is_file():
        return None
    return p


def _aslist(v):
    return v if isinstance(v, list) else ([v] if v else [])


def channel_context_text(brand_id, account_key=None):
    """Tạo đoạn ngữ cảnh đầy đủ từ B1 + B3 (gồm đường dẫn ảnh nhân vật trên máy chủ) để nạp cho Claude Core."""
    ensure_schema()
    parts = []
    sp = get_spec(brand_id)
    spec_lines = [f"- {lbl}: {sp[k]}" for k, lbl, _ in SPEC_FIELDS if (sp.get(k) or "").strip()]
    if spec_lines:
        parts.append("## Đặc tả dự án\n" + "\n".join(spec_lines))
    profs = [get_channel_profile(brand_id, account_key)] if account_key else list_channel_profiles(brand_id)
    for pr in profs:
        if not (pr["trend_links"] or pr["trend_keywords"] or pr["audience"] or pr["avatars"]):
            continue
        lines = [f"### Kênh {pr['account_key']}"]
        if pr["trend_links"]:
            lines.append("- Link trend/tham khảo: " + "; ".join(f"{x['url']}" + (f" ({x['note']})" if x.get("note") else "") for x in pr["trend_links"][:10]))
        if pr["trend_keywords"]:
            lines.append("- Từ khóa / ý tưởng trend: " + ", ".join(pr["trend_keywords"][:12]))
        if pr["audience"]:
            aud = pr["audience"]
            st = "ĐÃ XÁC NHẬN" if pr["audience_confirmed"] else "chưa xác nhận"
            lines.append(f"- Đối tượng thu hút ({st}): độ tuổi {aud.get('age_range','')}, ngành nghề {', '.join(map(str, _aslist(aud.get('occupations'))))}, sở thích {', '.join(map(str, _aslist(aud.get('interests'))))}. {aud.get('summary','')}")
        if pr["avatars"]:
            lines.append("- Ảnh nhân vật đại diện kênh (dùng làm ảnh gốc cho Higgfields/ChatGPT/Flow):")
            for av in pr["avatars"][:10]:
                lines.append(f"  + {av['filename']} -> local_path: {av.get('local_path','')} ({av.get('note','')})")
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


# =====================================================================
# B13 - B14: Đề xuất cải tiến & Chốt cho tool làm bán tự động
# =====================================================================

IMP_CATS = {
    "fb_group_share": "Share vào Group FB cùng chủ đề",
    "fb_group_join": "Tham gia Group FB cùng chủ đề",
    "platform_ai_script": "Tận dụng AI nền tảng (FB Reel AI / TikTok) dựng kịch bản",
    "channel_optimize": "Tối ưu nội dung / khung giờ / định dạng kênh",
}


def list_improvements(brand_id):
    ensure_schema()
    rows = query("SELECT * FROM improvements WHERE brand_id=? ORDER BY id DESC LIMIT 50", (brand_id,))
    for r in rows:
        r["category_label"] = IMP_CATS.get(r["category"], r["category"])
    return rows


def create_improvement(brand_id, title, detail="", category="channel_optimize", account_key="", daily_limit=3, who=""):
    ensure_schema()
    if category not in IMP_CATS:
        category = "channel_optimize"
    now = now_iso()
    iid = execute(
        "INSERT INTO improvements(brand_id, account_key, category, title, detail, daily_limit, status, created_by, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (brand_id, account_key, category, title.strip()[:200], detail.strip()[:3000], max(1, min(10, int(daily_limit or 3))),
         "proposed", who, now, now),
    )
    r = one("SELECT * FROM improvements WHERE id=?", (iid,))
    r["category_label"] = IMP_CATS.get(r["category"], r["category"])
    return r


def ai_propose_improvements(ws, uid, brand_id, who="AI"):
    """B13: AI đề xuất các hành động cải tiến kênh (FB share/tham gia group, dùng AI nền tảng build kịch bản, tối ưu kênh)."""
    b = get_brand(brand_id) or {"name": brand_id, "accounts": {}}
    ctx = channel_context_text(brand_id)
    chans = ", ".join(f"{brand_id}:{p}" for p in (b.get("accounts") or {}).keys()) or "(chưa có kênh)"
    prompt = (
        f"Bạn là chuyên gia tăng trưởng kênh mạng xã hội tại Việt Nam cho dự án: {b['name']}.\n"
        f"Các kênh hiện có: {chans}\n\n{ctx}\n\n"
        "Hãy đề xuất 4-6 hành động CẢI TIẾN CỤ THỂ để nhân sự duyệt rồi giao tool thực hiện bán tự động:\n"
        "- Bắt buộc có ít nhất 1 đề xuất 'fb_group_join' (tìm & tham gia các group Facebook cùng chủ đề, giới hạn an toàn 2-3 group/ngày)\n"
        "- Bắt buộc có ít nhất 1 đề xuất 'fb_group_share' (share bài/video vào các group FB phù hợp kèm mẫu caption mềm không spam, giới hạn 2-3 lượt/ngày)\n"
        "- Bắt buộc có ít nhất 1 đề xuất 'platform_ai_script' (tận dụng AI của nền tảng FB Reel AI / TikTok kết hợp Claude để xây kịch bản 24s bắt trend)\n"
        "- Thêm 1-2 đề xuất 'channel_optimize' (tối ưu giờ đăng, hook 3 giây đầu, CTA).\n\n"
        'Trả về DUY NHẤT JSON: {"items": [{"category": "fb_group_join|fb_group_share|platform_ai_script|channel_optimize", '
        '"account_key": "brand:platform hoặc rỗng", "title": "...", "detail": "mô tả chi tiết cách làm, từ khóa tìm group hoặc mẫu nội dung", "daily_limit": 3}]}'
    )
    data = ai.call_json(ws, uid, "improvements_b13", [{"role": "user", "content": prompt}], max_tokens=1800)
    created = []
    for it in (data.get("items") or [])[:8]:
        if not isinstance(it, dict) or not (it.get("title") or "").strip():
            continue
        created.append(create_improvement(
            brand_id,
            title=str(it["title"]),
            detail=str(it.get("detail") or ""),
            category=str(it.get("category") or "channel_optimize"),
            account_key=str(it.get("account_key") or ""),
            daily_limit=int(it.get("daily_limit") or 3),
            who=who,
        ))
    return created
