"""Theo dõi bài đã đăng & Tự học (rút kinh nghiệm cho lịch tuần sau và viết nội dung AI).

- Tổng hợp hiệu quả bài đã đăng 30 ngày gần nhất (theo định dạng, khung giờ đăng, nền tảng, top/bottom bài).
- Rút kinh nghiệm tự động: chạy được ngay từ số liệu thật (không cần API key), và phân tích sâu hơn bằng Claude API nếu có.
- Người dùng có thể sửa tay hoặc bật/tắt quy tắc đã học.
- Tự động nạp quy tắc đang bật vào prompt khi AI lập lịch tuần sau (_plan_context) và viết kịch bản/caption (_work_context).
"""
import json
import re
from datetime import datetime, timedelta, timezone

from . import ai
from . import posts as posts_mod
from .db import execute, log, now_iso, one, query, tx

VN = timezone(timedelta(hours=7))

SCHEMA = """
CREATE TABLE IF NOT EXISTS brand_learnings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER,
    brand_id TEXT NOT NULL,
    period_days INTEGER NOT NULL DEFAULT 30,
    posts_analyzed INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'stats',    -- stats|ai
    metrics_json TEXT NOT NULL DEFAULT '{}',
    lessons_json TEXT NOT NULL DEFAULT '{}',
    pinned_rules TEXT NOT NULL DEFAULT '[]', -- quy tắc đang áp dụng (người dùng sửa được)
    active INTEGER NOT NULL DEFAULT 1,
    created_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_learnings_brand ON brand_learnings(brand_id, id);
"""

_schema_done = False


def ensure_schema():
    global _schema_done
    if _schema_done:
        return
    with tx() as c:
        c.executescript(SCHEMA)
    _schema_done = True


def _time_slot(published_at):
    m = re.search(r"T(\d{2}):", str(published_at or ""))
    if not m or str(published_at).endswith("T00:00"):       # chỉ có ngày, không biết giờ
        return "khac"
    h = int(m.group(1))
    if 6 <= h < 11:
        return "sang"
    if 11 <= h < 14:
        return "trua"
    if 14 <= h < 18:
        return "chieu"
    if 18 <= h < 23:
        return "toi"
    return "khuya"


SLOT_VI = {
    "sang": "Sáng (06:00–11:00)",
    "trua": "Trưa (11:00–14:00)",
    "chieu": "Chiều (14:00–18:00)",
    "toi": "Tối (18:00–23:00)",
    "khuya": "Khuya (23:00–06:00)",
    "khac": "Chưa rõ giờ",
}


def _score(r):
    """Điểm tổng hợp để xếp hạng bài (ưu tiên views/reach + tương tác)."""
    v = r.get("views") if r.get("views") is not None else (r.get("reach") or 0)
    eng = r.get("engagement") or 0
    return float(v) + float(eng) * 10.0


def tracking_summary(brand_id, days=30):
    """Tổng hợp toàn bộ bài đã đăng trong `days` ngày gần nhất của dự án."""
    days = max(7, min(180, int(days or 30)))
    since = (datetime.now(VN) - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    items = posts_mod.rows([brand_id], since)
    # Bổ sung các bài trong contents đã đánh dấu posted nhưng chưa có stats_at (để đếm đủ số bài đã đăng)
    linked_cids = {r["content_id"] for r in items if r.get("content_id")}
    extra = query(
        "SELECT id, account_key, brand_id, post_url, planned_at, posted_at, title, format "
        "FROM contents WHERE deleted_at IS NULL AND brand_id=? AND status='posted' "
        "AND COALESCE(posted_at, planned_at, updated_at) >= ?",
        (brand_id, since),
    )
    untracked = []
    for c in extra:
        if c["id"] not in linked_cids:
            untracked.append({
                "kind": "content", "id": c["id"], "account_key": c["account_key"], "brand_id": c["brand_id"],
                "url": c["post_url"], "published_at": c["posted_at"] or c["planned_at"], "title": c["title"],
                "format": c["format"], "views": None, "reach": None, "likes": None, "comments": None,
                "shares": None, "saves": None, "source": "manual", "content_id": c["id"],
                "engagement": 0, "engagement_rate": None,
            })

    all_posts = items + untracked
    with_stats = [r for r in items if (r.get("views") is not None or r.get("reach") is not None or r.get("engagement"))]

    total_views = sum((r["views"] if r["views"] is not None else (r["reach"] or 0)) for r in with_stats)
    total_eng = sum(r["engagement"] for r in with_stats)
    ers = [r["engagement_rate"] for r in with_stats if r.get("engagement_rate") is not None]
    avg_er = round(sum(ers) / len(ers) * 100, 2) if ers else None

    def _group(key_fn, label_map=None):
        buckets = {}
        for r in with_stats:
            k = key_fn(r)
            buckets.setdefault(k, []).append(r)
        out = []
        for k, arr in buckets.items():
            vs = [v for v in ((x["views"] if x["views"] is not None else x["reach"]) for x in arr) if v is not None]
            es = [x["engagement"] for x in arr]
            out.append({
                "key": k,
                "label": (label_map or {}).get(k, k),
                "count": len(arr),
                "avg_views": round(sum(vs) / len(vs), 1) if vs else 0,
                "avg_engagement": round(sum(es) / len(es), 1),
                "avg_score": round(sum(_score(x) for x in arr) / len(arr), 1),
            })
        out.sort(key=lambda x: x["avg_score"], reverse=True)
        return out

    by_format = _group(lambda r: r.get("format") or "khac", posts_mod.FORMATS)
    by_slot = _group(lambda r: _time_slot(r.get("published_at")), SLOT_VI)
    by_platform = _group(lambda r: (r.get("account_key") or ":").split(":")[-1] or "khac")

    ranked = sorted(with_stats, key=_score, reverse=True)
    def _brief(r):
        return {
            "id": r["id"], "kind": r["kind"], "title": (r.get("title") or "(không tiêu đề)")[:120],
            "platform": (r.get("account_key") or ":").split(":")[-1],
            "format": r.get("format") or "khac",
            "format_label": posts_mod.FORMATS.get(r.get("format") or "khac", "Khác"),
            "published_at": r.get("published_at"), "url": r.get("url"),
            "views": r.get("views"), "reach": r.get("reach"), "engagement": r.get("engagement"),
        }

    top_posts = [_brief(r) for r in ranked[:5]]
    low_posts = [_brief(r) for r in reversed(ranked[-5:])] if len(ranked) >= 2 else []

    return {
        "brand_id": brand_id,
        "days": days,
        "total_posted": len(all_posts),
        "with_stats": len(with_stats),
        "without_stats": len(untracked),
        "total_views": int(round(total_views)),
        "total_engagement": int(round(total_eng)),
        "avg_engagement_rate": avg_er,
        "by_format": by_format,
        "by_slot": by_slot,
        "by_platform": by_platform,
        "top_posts": top_posts,
        "low_posts": low_posts,
    }


def _stats_lessons(summary):
    """Rút kinh nghiệm định lượng trực tiếp từ số liệu (không cần Claude API)."""
    worked, failed, rules = [], [], []
    bf = summary["by_format"]
    bs = [x for x in summary["by_slot"] if x["key"] != "khac"]

    if bf:
        best = bf[0]
        worked.append(f"Định dạng hiệu quả nhất: {best['label']} ({best['count']} bài, TB {int(best['avg_views'])} lượt xem, {int(best['avg_engagement'])} tương tác).")
        rules.append(f"Ưu tiên tăng tỷ trọng định dạng {best['label']} trong lịch tuần tới.")
        if len(bf) >= 2 and bf[-1]["avg_score"] < best["avg_score"] * 0.6:
            worst = bf[-1]
            failed.append(f"Định dạng kém hiệu quả hơn: {worst['label']} (TB {int(worst['avg_views'])} lượt xem, {int(worst['avg_engagement'])} tương tác).")
            rules.append(f"Giảm tần suất hoặc đổi cách thể hiện cho định dạng {worst['label']}.")

    if bs:
        best_s = bs[0]
        worked.append(f"Khung giờ đăng tốt nhất: {best_s['label']} (TB {int(best_s['avg_views'])} lượt xem).")
        rules.append(f"Ưu tiên xếp bài quan trọng vào khung giờ {best_s['label']}.")

    if summary["top_posts"]:
        t0 = summary["top_posts"][0]
        worked.append(f"Bài nổi bật nhất: “{t0['title']}” ({t0['format_label']}, {int(t0['views'] or t0['reach'] or 0)} lượt xem).")
        rules.append(f"Nhân bản chủ đề / góc tiếp cận tương tự bài “{t0['title'][:60]}”.")

    if summary["low_posts"]:
        l0 = summary["low_posts"][0]
        failed.append(f"Bài tương tác thấp: “{l0['title']}” ({l0['format_label']}, {int(l0['views'] or l0['reach'] or 0)} lượt xem).")

    if not worked:
        summary_txt = "Chưa đủ số liệu bài đã đăng để rút kinh nghiệm. Hãy kết nối OAuth hoặc dán link bài đã đăng và cập nhật số liệu."
    else:
        summary_txt = f"Phân tích {summary['with_stats']} bài có số liệu trong {summary['days']} ngày (tổng {summary['total_views']:,} lượt xem, {summary['total_engagement']:,} tương tác)."

    return {
        "summary": summary_txt,
        "what_worked": worked,
        "what_failed": failed,
        "best_formats": [x["label"] for x in bf[:2]],
        "best_hours": [x["label"] for x in bs[:2]],
        "rules_for_next_week": rules[:6],
    }


LEARNING_SYSTEM = """Bạn là chuyên gia tối ưu nội dung mạng xã hội cho thương hiệu Việt Nam.
Từ số liệu bài đã đăng trong 30 ngày gần đây, hãy rút kinh nghiệm thực tế để lịch tuần sau hiệu quả hơn:
- summary: tóm tắt 2-3 câu về hiệu suất vừa qua.
- what_worked: 2-4 điểm đang làm tốt (dựa trên số liệu thật: định dạng, chủ đề, khung giờ, bài nổi bật).
- what_failed: 1-3 điểm chưa hiệu quả hoặc cần điều chỉnh.
- best_formats: 1-2 định dạng nên ưu tiên.
- best_hours: 1-2 khung giờ nên đăng.
- rules_for_next_week: 3-6 quy tắc hành động CỤ THỂ, NGẮN GỌN để AI áp dụng khi lập lịch tuần sau và viết kịch bản/caption.
Chỉ dựa vào số liệu được đưa, không bịa con số. Viết tiếng Việt rõ ràng cho người không chuyên."""

LEARNING_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "what_worked": {"type": "array", "items": {"type": "string"}},
        "what_failed": {"type": "array", "items": {"type": "string"}},
        "best_formats": {"type": "array", "items": {"type": "string"}},
        "best_hours": {"type": "array", "items": {"type": "string"}},
        "rules_for_next_week": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "what_worked", "what_failed", "best_formats", "best_hours", "rules_for_next_week"],
    "additionalProperties": False,
}


def run_learning(wid, uid, brand_id, days=30, use_ai=True, who=""):
    """Phân tích bài đã đăng, rút kinh nghiệm và lưu vào brand_learnings."""
    ensure_schema()
    summary = tracking_summary(brand_id, days=days)
    lessons = _stats_lessons(summary)
    source = "stats"

    if use_ai and ai.enabled() and summary["with_stats"] >= 2:
        try:
            prompt = "Dữ liệu tổng hợp bài đã đăng:\n" + json.dumps(summary, ensure_ascii=False)
            ai_res = ai.run(wid, uid, "learning", LEARNING_SYSTEM, [{"type": "text", "text": prompt}], LEARNING_SCHEMA, effort="medium")
            if isinstance(ai_res, dict) and ai_res.get("rules_for_next_week"):
                lessons = {
                    "summary": str(ai_res.get("summary") or lessons["summary"])[:1000],
                    "what_worked": [str(x)[:300] for x in (ai_res.get("what_worked") or [])][:6],
                    "what_failed": [str(x)[:300] for x in (ai_res.get("what_failed") or [])][:6],
                    "best_formats": [str(x)[:100] for x in (ai_res.get("best_formats") or [])][:3],
                    "best_hours": [str(x)[:100] for x in (ai_res.get("best_hours") or [])][:3],
                    "rules_for_next_week": [str(x)[:300] for x in (ai_res.get("rules_for_next_week") or [])][:8],
                }
                source = "ai"
        except Exception as e:  # noqa: BLE001
            log("WARNING", f"Learning AI fallback sang thống kê cho {brand_id}: {e}")

    now = now_iso()
    with tx() as c:
        c.execute("UPDATE brand_learnings SET active=0 WHERE brand_id=?", (brand_id,))
        cur = c.execute(
            "INSERT INTO brand_learnings(workspace_id, brand_id, period_days, posts_analyzed, source, "
            "metrics_json, lessons_json, pinned_rules, active, created_by, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,1,?,?,?)",
            (wid, brand_id, summary["days"], summary["with_stats"], source,
             json.dumps(summary, ensure_ascii=False), json.dumps(lessons, ensure_ascii=False),
             json.dumps(lessons.get("rules_for_next_week") or [], ensure_ascii=False), who, now, now),
        )
        lid = cur.lastrowid
    return learning_out(one("SELECT * FROM brand_learnings WHERE id=?", (lid,)))


def learning_out(r):
    if not r:
        return None
    return {
        "id": r["id"],
        "brand_id": r["brand_id"],
        "period_days": r["period_days"],
        "posts_analyzed": r["posts_analyzed"],
        "source": r["source"],
        "metrics": json.loads(r["metrics_json"] or "{}"),
        "lessons": json.loads(r["lessons_json"] or "{}"),
        "pinned_rules": json.loads(r["pinned_rules"] or "[]"),
        "active": bool(r["active"]),
        "created_by": r["created_by"],
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    }


def latest_learning(brand_id):
    ensure_schema()
    return learning_out(one("SELECT * FROM brand_learnings WHERE brand_id=? ORDER BY id DESC LIMIT 1", (brand_id,)))


def active_learning(brand_id):
    ensure_schema()
    return learning_out(one("SELECT * FROM brand_learnings WHERE brand_id=? AND active=1 ORDER BY id DESC LIMIT 1", (brand_id,)))


def update_learning(lid, brand_id, pinned_rules=None, active=None):
    ensure_schema()
    r = one("SELECT * FROM brand_learnings WHERE id=? AND brand_id=?", (lid, brand_id))
    if not r:
        return None
    sets, args = ["updated_at=?"], [now_iso()]
    if pinned_rules is not None:
        clean = [str(x).strip()[:300] for x in pinned_rules if str(x).strip()][:12]
        sets.append("pinned_rules=?")
        args.append(json.dumps(clean, ensure_ascii=False))
    if active is not None:
        if active:
            execute("UPDATE brand_learnings SET active=0 WHERE brand_id=? AND id<>?", (brand_id, lid))
        sets.append("active=?")
        args.append(1 if active else 0)
    execute(f"UPDATE brand_learnings SET {', '.join(sets)} WHERE id=?", args + [lid])
    return learning_out(one("SELECT * FROM brand_learnings WHERE id=?", (lid,)))


def prompt_block(brand_id):
    """Trả về khối kinh nghiệm đang bật để nạp vào prompt AI lập lịch tuần sau / viết bài."""
    lr = active_learning(brand_id)
    if not lr:
        return ""
    rules = lr.get("pinned_rules") or (lr.get("lessons") or {}).get("rules_for_next_week") or []
    worked = (lr.get("lessons") or {}).get("what_worked") or []
    failed = (lr.get("lessons") or {}).get("what_failed") or []
    if not rules and not worked:
        return ""
    lines = [f"# Kinh nghiệm đã rút ra từ bài đã đăng (cập nhật {lr['created_at'][:10]}) — ÁP DỤNG CHO TUẦN SAU"]
    if worked:
        lines.append("Điểm đang hiệu quả:")
        lines += [f"- {x}" for x in worked[:4]]
    if failed:
        lines.append("Điểm cần tránh / điều chỉnh:")
        lines += [f"- {x}" for x in failed[:3]]
    if rules:
        lines.append("Quy tắc ưu tiên:")
        lines += [f"- {x}" for x in rules[:8]]
    return "\n".join(lines)


def default_posted_at(c):
    """Người dùng bấm "Đã đăng" mà không ghi giờ: nếu bài lên lịch trong 24 giờ qua thì lấy giờ đã lên lịch
    (thường bấm muộn hơn lúc đăng), còn lại lấy giờ hiện tại. Có số liệu thật từ kênh thì dùng giờ thật."""
    now = datetime.now(VN)
    lo, hi = ((now - timedelta(days=d)).strftime("%Y-%m-%dT%H:%M") for d in (1, 0))
    plan = (c.get("planned_at") or "")[:16]
    return plan if len(plan) == 16 and lo <= plan <= hi else hi


def mark_content_posted(content_id, post_url, posted_at=None, who=""):
    """Đánh dấu bài trong Lịch là Đã đăng, lưu link bài và tự khớp số liệu nếu đã có trong bảng posts."""
    c = one("SELECT * FROM contents WHERE id=? AND deleted_at IS NULL", (content_id,))
    if not c:
        return None
    url = (post_url or "").strip()[:1000]
    # đã đăng từ trước, giờ chỉ cập nhật link: giữ giờ đăng cũ
    ts = (posted_at or "").strip() or (c["status"] == "posted" and c["posted_at"]) or default_posted_at(c)
    execute(
        "UPDATE contents SET status='posted', post_url=COALESCE(NULLIF(?, ''), post_url), posted_at=?, "
        "approved_by=COALESCE(approved_by, ?), approved_at=COALESCE(approved_at, ?), updated_at=? WHERE id=?",
        (url, ts, who or None, now_iso(), now_iso(), content_id),
    )
    # Thử khớp ngay với bài đã sync từ OAuth/API/CSV trong bảng posts
    linked_post = None
    if url:
        cand = query("SELECT id, ext_id, url FROM posts WHERE brand_id=?", (c["brand_id"],))
        for p in cand:
            if posts_mod.same_post(p["url"], url, p["ext_id"]):
                execute("UPDATE posts SET content_id=? WHERE id=?", (content_id, p["id"]))
                posts_mod._link_content(p["id"])
                linked_post = p["id"]
                break
    return {"content": one("SELECT * FROM contents WHERE id=?", (content_id,)), "linked_post_id": linked_post}
