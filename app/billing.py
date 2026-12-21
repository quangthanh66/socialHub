"""Gói (Free / VIP), credit và thanh toán.

- Bảng giá (gói, gói credit lẻ, credit dùng thử, giới hạn theo gói) lưu ở kv "billing_config", quản trị sửa trên web.
- Credit chia thành từng "lô" (credit_lots) có hạn dùng: credit của gói hết hạn cuối kỳ, credit mua lẻ giữ
  PACK_DAYS ngày. Trừ lô sắp hết hạn trước (credit gói trước, credit lẻ sau).
- Dùng credit theo 2 bước: hold (giữ tạm khi người dùng đồng ý) -> capture (xong việc, trừ thật) hoặc release
  (lỗi -> hoàn lại đúng các lô đã giữ). Mọi thay đổi ghi vào sổ credit_ledger.
- Gói & credit gắn với WORKSPACE. Workspace chính (của chủ tool) không giới hạn.
"""
import json
import secrets
from datetime import datetime, timedelta, timezone

from .db import execute, kv_get, kv_set, log, now_iso, one, query, tx

SCHEMA = """
CREATE TABLE IF NOT EXISTS credit_lots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL,
    source TEXT NOT NULL,                 -- plan|pack|trial|admin|refund
    amount INTEGER NOT NULL,
    remaining INTEGER NOT NULL,
    expires_at TEXT,                      -- NULL = không hết hạn
    ref TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lots_ws ON credit_lots(workspace_id, expires_at);
CREATE TABLE IF NOT EXISTS credit_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL,
    delta INTEGER NOT NULL,               -- + cộng, - trừ
    kind TEXT NOT NULL,                   -- grant|hold|capture|release|expire|admin
    note TEXT,
    ref TEXT,
    actor TEXT,
    balance_after INTEGER,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ledger_ws ON credit_ledger(workspace_id, id);
CREATE TABLE IF NOT EXISTS credit_holds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL,
    amount INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'held',  -- held|captured|released
    alloc TEXT NOT NULL,                  -- JSON [[lot_id, n], ...]
    ref TEXT,
    note TEXT,
    created_at TEXT NOT NULL,
    closed_at TEXT
);
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_code INTEGER NOT NULL UNIQUE,
    workspace_id INTEGER NOT NULL,
    user_id INTEGER,
    kind TEXT NOT NULL,                   -- plan|pack
    item_id TEXT NOT NULL,
    item_name TEXT,
    amount INTEGER NOT NULL,              -- VND
    credits INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',   -- pending|paid|cancelled|expired
    provider TEXT NOT NULL DEFAULT 'payos',
    checkout_url TEXT,
    provider_ref TEXT,
    raw TEXT,
    created_at TEXT NOT NULL,
    paid_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_pay_ws ON payments(workspace_id, id);
"""

PLAN_PERIOD = 30          # credit của gói cộng mỗi 30 ngày (gói năm cũng cộng theo tháng)

DEFAULT_CONFIG = {
    "currency": "VND",
    "trial_credits": 10,              # credit dùng thử cho workspace đầu tiên của tài khoản mới
    "trial_days": 30,
    "pack_days": 365,                 # credit mua lẻ giữ bao lâu
    "limits": {                       # giới hạn theo gói (0 = không giới hạn)
        "free": {"projects": 1, "members": 2, "ai_daily": 30},     # ai_daily: lượt gọi Claude API / ngày
        "vip": {"projects": 10, "members": 20, "ai_daily": 300},
    },
    "plans": [
        {"id": "vip_month", "name": "VIP 1 tháng", "tier": "vip", "price": 499000, "days": 30, "monthly_credits": 300,
         "active": True},
        {"id": "vip_year", "name": "VIP 12 tháng", "tier": "vip", "price": 4990000, "days": 365, "monthly_credits": 300,
         "active": True},
    ],
    "packs": [
        {"id": "pack_100", "name": "100 credit", "credits": 100, "price": 199000, "active": True},
        {"id": "pack_500", "name": "500 credit", "credits": 500, "price": 899000, "active": True},
    ],
    "media_pricing": {                # bảng giá credit cho giọng đọc & video (quản trị sửa được)
        "voice_per_sec": 0.2,         # credit / giây giọng đọc (làm tròn lên, tối thiểu 1)
        "video_standard_per_sec": 1.0,  # credit / giây video Tiêu chuẩn (Veo + giọng + ghép)
        "video_high_per_sec": 2.0,    # credit / giây video Cao (Veo chất lượng cao + giọng + ghép)
        "free_redo": 1,               # số lần làm lại miễn phí khi giữ nguyên độ dài & chất lượng
        "asset_days": 90,             # tự xóa file video/giọng sau bao nhiêu ngày
    },
}

_ready = False


def ensure_schema():
    global _ready
    if _ready:
        return
    with tx() as c:
        c.executescript(SCHEMA)
        have = [r[1] for r in c.execute("PRAGMA table_info(workspaces)")]
        for col in ("plan_expires_at TEXT", "plan_id TEXT", "credits_next_at TEXT", "trial_given INTEGER DEFAULT 0"):
            if col.split()[0] not in have:
                c.execute(f"ALTER TABLE workspaces ADD COLUMN {col}")
    _ready = True


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso(d):
    return d.replace(microsecond=0).isoformat()


# ---------- bảng giá ----------

def config():
    c = kv_get("billing_config")
    if not isinstance(c, dict):
        return json.loads(json.dumps(DEFAULT_CONFIG))
    out = json.loads(json.dumps(DEFAULT_CONFIG))
    lim = out["limits"]
    mp = out["media_pricing"]
    out.update(c)
    for tier, d in lim.items():                 # khóa giới hạn mới chưa có trong cấu hình đã lưu -> lấy mặc định
        out["limits"].setdefault(tier, {})
        for k, v in d.items():
            out["limits"][tier].setdefault(k, v)
    out.setdefault("media_pricing", {})
    for k, v in mp.items():
        out["media_pricing"].setdefault(k, v)
    return out


def save_config(c):
    """Kiểm tra rồi lưu bảng giá (quản trị sửa)."""
    if not isinstance(c, dict):
        raise ValueError("Bảng giá không hợp lệ")
    out = config()
    for k in ("trial_credits", "trial_days", "pack_days"):
        if k in c:
            v = int(c[k])
            if v < 0 or v > 100000:
                raise ValueError(f"{k} không hợp lệ")
            out[k] = v
    if "limits" in c:
        lim = {}
        for tier in ("free", "vip"):
            t = (c["limits"] or {}).get(tier) or {}
            lim[tier] = {k: max(0, int(t.get(k, 0) or 0)) for k in ("projects", "members", "ai_daily")}
        out["limits"] = lim
    if "media_pricing" in c:
        mp_in = c["media_pricing"] or {}
        mp = dict(out["media_pricing"])
        for k in ("voice_per_sec", "video_standard_per_sec", "video_high_per_sec"):
            if k in mp_in:
                v = float(mp_in[k])
                if v < 0 or v > 1000:
                    raise ValueError(f"{k} không hợp lệ")
                mp[k] = round(v, 3)
        for k, hi in (("free_redo", 10), ("asset_days", 3650)):
            if k in mp_in:
                v = int(mp_in[k])
                if v < 0 or v > hi:
                    raise ValueError(f"{k} không hợp lệ")
                mp[k] = v
        out["media_pricing"] = mp
    ids = set()
    for key, fields in (("plans", ("days", "monthly_credits")), ("packs", ("credits",))):
        if key not in c:
            continue
        items = []
        for it in c[key] or []:
            iid = str(it.get("id") or "").strip()[:40]
            if not iid or iid in ids or not iid.replace("_", "").isalnum():
                raise ValueError(f"Mã không hợp lệ hoặc bị trùng: {iid or '(trống)'}")
            ids.add(iid)
            price = int(it.get("price") or 0)
            if price < 2000 or price > 500_000_000:
                raise ValueError(f"Giá của {iid} phải từ 2.000đ")
            x = {"id": iid, "name": str(it.get("name") or iid)[:60], "price": price, "active": bool(it.get("active", True))}
            for f in fields:
                v = int(it.get(f) or 0)
                if v <= 0:
                    raise ValueError(f"{f} của {iid} phải lớn hơn 0")
                x[f] = v
            if key == "plans":
                x["tier"] = "vip"
            items.append(x)
        out[key] = items
    kv_set("billing_config", out)
    return out


def find_item(kind, iid):
    c = config()
    for it in c["plans" if kind == "plan" else "packs"]:
        if it["id"] == iid:
            return it
    return None


# ---------- gói của workspace ----------

def _internal(wid):
    from .config import INTERNAL_MODE
    if INTERNAL_MODE:
        return True
    return bool(wid) and wid == kv_get("legacy_workspace_id")


def ws_plan(wid):
    """-> {tier: free|vip|internal, plan_id, expires_at, limits}"""
    ensure_schema()
    w = one("SELECT plan, plan_id, plan_expires_at, credits_next_at FROM workspaces WHERE id=?", (wid,)) or {}
    if _internal(wid):
        return {"tier": "internal", "name": "Nội bộ (không giới hạn)", "plan_id": None, "expires_at": None,
                "limits": {"projects": 0, "members": 0}}
    c = config()
    exp = w.get("plan_expires_at")
    vip = bool(exp) and exp > _iso(_now())
    item = find_item("plan", w.get("plan_id")) if vip else None
    return {"tier": "vip" if vip else "free", "name": (item or {}).get("name") or ("VIP" if vip else "Miễn phí"),
            "plan_id": w.get("plan_id") if vip else None, "expires_at": exp if vip else None,
            "credits_next_at": w.get("credits_next_at") if vip else None,
            "limits": c["limits"]["vip" if vip else "free"]}


def limit(wid, what):
    """Giới hạn (0 = không giới hạn) của workspace."""
    return int(ws_plan(wid)["limits"].get(what) or 0)


# ---------- credit ----------

def balance(wid):
    ensure_schema()
    r = one("SELECT COALESCE(SUM(remaining),0) n FROM credit_lots WHERE workspace_id=? AND remaining>0 "
            "AND (expires_at IS NULL OR expires_at > ?)", (wid, _iso(_now())))
    return int(r["n"])


def _ledger(c, wid, delta, kind, note, ref=None, actor=None):
    bal = c.execute("SELECT COALESCE(SUM(remaining),0) FROM credit_lots WHERE workspace_id=? AND remaining>0 "
                    "AND (expires_at IS NULL OR expires_at > ?)", (wid, _iso(_now()))).fetchone()[0]
    c.execute("INSERT INTO credit_ledger(workspace_id, delta, kind, note, ref, actor, balance_after, created_at) "
              "VALUES (?,?,?,?,?,?,?,?)", (wid, delta, kind, note, ref, actor, int(bal), now_iso()))


def grant(wid, amount, source, note, expires_at=None, ref=None, actor=None, c=None):
    """Cộng credit (1 lô mới)."""
    ensure_schema()
    amount = int(amount)
    if amount <= 0:
        return
    def _do(c):
        c.execute("INSERT INTO credit_lots(workspace_id, source, amount, remaining, expires_at, ref, created_at) "
                  "VALUES (?,?,?,?,?,?,?)", (wid, source, amount, amount, expires_at, ref, now_iso()))
        _ledger(c, wid, amount, "grant" if source != "admin" else "admin", note, ref, actor)
    if c is not None:
        _do(c)
    else:
        with tx() as c2:
            _do(c2)


class NotEnoughCredit(Exception):
    pass


def hold(wid, amount, ref, note, actor=None):
    """Giữ tạm credit (trừ khỏi các lô, ghi lại để hoàn đúng). -> hold_id. Thiếu credit -> NotEnoughCredit."""
    ensure_schema()
    amount = int(amount)
    if amount <= 0:
        raise ValueError("Số credit không hợp lệ")
    if _internal(wid):
        return execute("INSERT INTO credit_holds(workspace_id, amount, status, alloc, ref, note, created_at) "
                       "VALUES (?,?,?,?,?,?,?)", (wid, amount, "held", "[]", ref, note + " (nội bộ, không trừ)", now_iso()))
    with tx() as c:
        lots = c.execute("SELECT id, remaining, source FROM credit_lots WHERE workspace_id=? AND remaining>0 "
                         "AND (expires_at IS NULL OR expires_at > ?) "
                         "ORDER BY CASE source WHEN 'plan' THEN 0 WHEN 'trial' THEN 1 ELSE 2 END, "
                         "COALESCE(expires_at, '9999'), id", (wid, _iso(_now()))).fetchall()
        if sum(l[1] for l in lots) < amount:
            raise NotEnoughCredit(f"Không đủ credit (cần {amount})")
        need, alloc = amount, []
        for lid, rem, _ in lots:
            if need <= 0:
                break
            n = min(rem, need)
            c.execute("UPDATE credit_lots SET remaining=remaining-? WHERE id=?", (n, lid))
            alloc.append([lid, n])
            need -= n
        cur = c.execute("INSERT INTO credit_holds(workspace_id, amount, status, alloc, ref, note, created_at) "
                        "VALUES (?,?,?,?,?,?,?)", (wid, amount, "held", json.dumps(alloc), ref, note, now_iso()))
        _ledger(c, wid, -amount, "hold", note, ref, actor)
        return cur.lastrowid


def capture(hold_id):
    """Việc xong: trừ thật (credit đã trừ lúc giữ, chỉ đánh dấu)."""
    ensure_schema()
    with tx() as c:
        h = c.execute("SELECT status, workspace_id, amount, ref, note FROM credit_holds WHERE id=?", (hold_id,)).fetchone()
        if not h or h[0] != "held":
            return False
        c.execute("UPDATE credit_holds SET status='captured', closed_at=? WHERE id=?", (now_iso(), hold_id))
        c.execute("INSERT INTO credit_ledger(workspace_id, delta, kind, note, ref, balance_after, created_at) "
                  "VALUES (?,?,?,?,?,NULL,?)", (h[1], 0, "capture", f"Đã dùng {h[2]} credit: {h[4] or ''}", h[3], now_iso()))
    if not _internal(h[1]):
        try:
            from . import mailer
            mailer.notify_low_credit(h[1], balance(h[1]))
        except Exception:
            pass
    return True


def release(hold_id, reason="Hoàn credit"):
    """Lỗi / hủy: hoàn đúng các lô đã giữ (kể cả lô đã quá hạn -> cộng lô hoàn mới 30 ngày)."""
    ensure_schema()
    with tx() as c:
        h = c.execute("SELECT status, workspace_id, amount, alloc, ref FROM credit_holds WHERE id=?", (hold_id,)).fetchone()
        if not h or h[0] != "held":
            return False
        wid, amount, alloc, ref = h[1], h[2], json.loads(h[3] or "[]"), h[4]
        now = _iso(_now())
        expired = 0
        for lid, n in alloc:
            lot = c.execute("SELECT expires_at FROM credit_lots WHERE id=?", (lid,)).fetchone()
            if lot and (lot[0] is None or lot[0] > now):
                c.execute("UPDATE credit_lots SET remaining=remaining+? WHERE id=?", (n, lid))
            else:
                expired += n
        if expired:
            c.execute("INSERT INTO credit_lots(workspace_id, source, amount, remaining, expires_at, ref, created_at) "
                      "VALUES (?,?,?,?,?,?,?)", (wid, "refund", expired, expired, _iso(_now() + timedelta(days=30)), ref, now))
        c.execute("UPDATE credit_holds SET status='released', closed_at=? WHERE id=?", (now, hold_id))
        if alloc:
            _ledger(c, wid, amount, "release", reason, ref)
    return True


def admin_adjust(wid, delta, note, actor):
    """Quản trị cộng/trừ tay (xử lý khiếu nại)."""
    delta = int(delta)
    if delta > 0:
        grant(wid, delta, "admin", note or "Quản trị cộng credit", ref="admin", actor=actor)
    elif delta < 0:
        try:
            hid = hold(wid, -delta, "admin", note or "Quản trị trừ credit", actor)
        except NotEnoughCredit:
            raise ValueError("Workspace không đủ credit để trừ")
        capture(hid)


def ledger(wid, limit_n=100):
    return query("SELECT delta, kind, note, actor, balance_after, created_at FROM credit_ledger WHERE workspace_id=? "
                 "ORDER BY id DESC LIMIT ?", (wid, limit_n))


def give_trial(wid):
    """Credit dùng thử: 1 lần cho workspace đầu tiên của tài khoản mới."""
    ensure_schema()
    c = config()
    if not c["trial_credits"] or _internal(wid):
        return
    w = one("SELECT trial_given FROM workspaces WHERE id=?", (wid,))
    if not w or w["trial_given"]:
        return
    execute("UPDATE workspaces SET trial_given=1 WHERE id=?", (wid,))
    grant(wid, c["trial_credits"], "trial", "Credit dùng thử", _iso(_now() + timedelta(days=c["trial_days"])))


# ---------- thanh toán ----------

def new_order_code():
    while True:
        code = int(datetime.now().strftime("%y%m%d")) * 1000000 + secrets.randbelow(1000000)   # 12 chữ số
        if not one("SELECT id FROM payments WHERE order_code=?", (code,)):
            return code


def create_payment(wid, uid, kind, iid):
    ensure_schema()
    it = find_item(kind, iid)
    if not it or not it.get("active"):
        raise ValueError("Gói không tồn tại hoặc đã ngừng bán")
    code = new_order_code()
    credits = it.get("credits") or 0
    execute("INSERT INTO payments(order_code, workspace_id, user_id, kind, item_id, item_name, amount, credits, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)", (code, wid, uid, kind, iid, it["name"], it["price"], credits, now_iso()))
    return one("SELECT * FROM payments WHERE order_code=?", (code,))


def fulfill(order_code, amount=None, provider_ref=None, raw=None, actor="Thanh toán"):
    """Đã nhận tiền: kích hoạt gói / cộng credit. Gọi nhiều lần vẫn chỉ cộng 1 lần. -> payment hoặc None."""
    ensure_schema()
    with tx() as c:
        p = c.execute("SELECT * FROM payments WHERE order_code=?", (order_code,)).fetchone()
        if not p:
            return None
        p = dict(p)
        if p["status"] == "paid":
            return p
        if amount is not None and int(amount) < int(p["amount"]):
            log("ERROR", f"Thanh toán #{order_code}: số tiền {amount} < giá {p['amount']}, không kích hoạt")
            return None
        now = _now()
        c.execute("UPDATE payments SET status='paid', paid_at=?, provider_ref=?, raw=? WHERE order_code=?",
                  (_iso(now), provider_ref, json.dumps(raw, ensure_ascii=False)[:4000] if raw else None, order_code))
        wid = p["workspace_id"]
        note = f"Mua {p['item_name']} (đơn {order_code})"
        if p["kind"] == "pack":
            exp = _iso(now + timedelta(days=config()["pack_days"]))
            grant(wid, p["credits"], "pack", note, exp, ref=str(order_code), actor=actor, c=c)
        else:
            it = find_item("plan", p["item_id"]) or {"days": 30, "monthly_credits": 0}
            w = c.execute("SELECT plan_expires_at FROM workspaces WHERE id=?", (wid,)).fetchone()
            start = now
            if w and w[0] and w[0] > _iso(now):
                start = datetime.fromisoformat(w[0])          # gia hạn nối tiếp
            new_exp = start + timedelta(days=int(it["days"]))
            c.execute("UPDATE workspaces SET plan='vip', plan_id=?, plan_expires_at=? WHERE id=?",
                      (p["item_id"], _iso(new_exp), wid))
            if start == now:          # bắt đầu kỳ mới: cộng credit tháng đầu ngay
                nxt = now + timedelta(days=PLAN_PERIOD)
                grant(wid, it["monthly_credits"], "plan", f"Credit gói {it.get('name', '')} tháng đầu",
                      _iso(min(nxt, new_exp)), ref=str(order_code), actor=actor, c=c)
                c.execute("UPDATE workspaces SET credits_next_at=? WHERE id=?", (_iso(nxt) if nxt < new_exp else None, wid))
            else:
                w2 = c.execute("SELECT credits_next_at FROM workspaces WHERE id=?", (wid,)).fetchone()
                if not w2[0]:                       # đang ở tháng cuối của kỳ cũ -> tháng sau tiếp tục được cộng
                    c.execute("UPDATE workspaces SET credits_next_at=? WHERE id=?", (_iso(start), wid))
            c.execute("INSERT INTO credit_ledger(workspace_id, delta, kind, note, ref, actor, created_at) "
                      "VALUES (?,?,?,?,?,?,?)", (wid, 0, "plan", f"Kích hoạt {p['item_name']} đến {new_exp:%d/%m/%Y}",
                                                 str(order_code), actor, now_iso()))
    log("INFO", f"Thanh toán #{order_code} thành công: {p['item_name']} cho workspace #{wid}")
    return one("SELECT * FROM payments WHERE order_code=?", (order_code,))


def daily_job():
    """Mỗi ngày: cộng credit tháng cho workspace VIP tới kỳ; ghi sổ các lô credit hết hạn."""
    ensure_schema()
    now = _iso(_now())
    for w in query("SELECT id, plan_id, plan_expires_at, credits_next_at FROM workspaces WHERE credits_next_at IS NOT NULL "
                   "AND credits_next_at <= ?", (now,)):
        it = find_item("plan", w["plan_id"]) or {"monthly_credits": 0, "name": "VIP"}
        nxt = datetime.fromisoformat(w["credits_next_at"])
        exp = datetime.fromisoformat(w["plan_expires_at"]) if w["plan_expires_at"] else nxt
        if nxt >= exp:
            execute("UPDATE workspaces SET credits_next_at=NULL WHERE id=?", (w["id"],))
            continue
        end = min(nxt + timedelta(days=PLAN_PERIOD), exp)
        grant(w["id"], it["monthly_credits"], "plan", f"Credit gói {it['name']} tháng mới", _iso(end), ref="monthly")
        execute("UPDATE workspaces SET credits_next_at=? WHERE id=?",
                (_iso(end) if end < exp else None, w["id"]))
    for l in query("SELECT id, workspace_id, remaining, source FROM credit_lots WHERE remaining>0 AND expires_at IS NOT NULL "
                   "AND expires_at <= ?", (now,)):
        with tx() as c:
            c.execute("UPDATE credit_lots SET remaining=0 WHERE id=?", (l["id"],))
            _ledger(c, l["workspace_id"], -l["remaining"], "expire",
                    {"plan": "Credit gói hết kỳ", "pack": "Credit mua lẻ hết hạn", "trial": "Credit dùng thử hết hạn"}
                    .get(l["source"], "Credit hết hạn"))
    execute("UPDATE payments SET status='expired' WHERE status='pending' AND created_at < ?",
            (_iso(_now() - timedelta(days=1)),))
