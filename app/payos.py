"""Cổng thanh toán PayOS (payos.vn) — gọi thẳng API, không dùng SDK.

.env: PAYOS_CLIENT_ID, PAYOS_API_KEY, PAYOS_CHECKSUM_KEY (my.payos.vn → Kênh thanh toán).
PayOS không có môi trường thử riêng: thử bằng số tiền nhỏ thật.

An toàn: hub CHỈ kích hoạt gói / cộng credit sau khi tự hỏi lại PayOS (GET /v2/payment-requests/{orderCode})
và thấy đơn đã trả đủ tiền. Tin báo (webhook) chỉ là tín hiệu để hỏi lại, kể cả khi chữ ký đúng.
"""
import hashlib
import hmac
import json
import os
import time

import httpx

BASE = "https://api-merchant.payos.vn"


def _keys():
    return (os.getenv("PAYOS_CLIENT_ID", "").strip(), os.getenv("PAYOS_API_KEY", "").strip(),
            os.getenv("PAYOS_CHECKSUM_KEY", "").strip())


def enabled():
    return all(_keys())


def _headers():
    cid, key, _ = _keys()
    return {"x-client-id": cid, "x-api-key": key, "Content-Type": "application/json"}


def _hmac(text):
    return hmac.new(_keys()[2].encode(), text.encode(), hashlib.sha256).hexdigest()


class PayOSError(Exception):
    pass


def create_link(order_code, amount, description, return_url, cancel_url, item_name="", expire_minutes=30):
    """-> {checkoutUrl, qrCode, paymentLinkId, ...}"""
    if not enabled():
        raise PayOSError("Chưa cấu hình PayOS (PAYOS_CLIENT_ID, PAYOS_API_KEY, PAYOS_CHECKSUM_KEY trong .env)")
    sig = _hmac(f"amount={amount}&cancelUrl={cancel_url}&description={description}&orderCode={order_code}"
                f"&returnUrl={return_url}")
    body = {"orderCode": order_code, "amount": amount, "description": description, "cancelUrl": cancel_url,
            "returnUrl": return_url, "signature": sig, "expiredAt": int(time.time()) + expire_minutes * 60,
            "items": [{"name": (item_name or description)[:50], "quantity": 1, "price": amount}]}
    try:
        r = httpx.post(BASE + "/v2/payment-requests", headers=_headers(), json=body, timeout=20)
        d = r.json()
    except Exception as e:
        raise PayOSError(f"Không kết nối được PayOS: {e}")
    if r.status_code != 200 or d.get("code") != "00" or not d.get("data"):
        raise PayOSError(f"PayOS từ chối tạo link: {d.get('desc') or r.status_code}")
    return d["data"]


def get_info(order_code):
    """-> data: {orderCode, amount, amountPaid, amountRemaining, status, transactions...}"""
    r = httpx.get(f"{BASE}/v2/payment-requests/{int(order_code)}", headers=_headers(), timeout=20)
    d = r.json()
    if r.status_code != 200 or d.get("code") != "00" or not d.get("data"):
        raise PayOSError(f"Không đọc được đơn {order_code}: {d.get('desc') or r.status_code}")
    return d["data"]


def is_paid(info, amount):
    """Đã trả đủ tiền? (status PAID và số tiền đã trả >= giá)."""
    paid = int(info.get("amountPaid") or 0)
    return str(info.get("status") or "").upper() == "PAID" and paid >= int(amount)


def cancel(order_code, reason="Hủy"):
    try:
        httpx.post(f"{BASE}/v2/payment-requests/{int(order_code)}/cancel", headers=_headers(),
                   json={"cancellationReason": reason}, timeout=20)
    except Exception:
        pass


def _val(v):
    if v is None or v in ("null", "NULL"):
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, list):
        return json.dumps([dict(sorted(x.items())) if isinstance(x, dict) else x for x in v],
                          separators=(",", ":"), ensure_ascii=False)
    return str(v)


def verify_webhook(payload):
    """Kiểm tra chữ ký tin báo: HMAC-SHA256(checksum key, các cặp key=value của data, key sắp xếp, nối bằng &)."""
    if not enabled():
        return False
    data, sig = payload.get("data"), payload.get("signature")
    if not isinstance(data, dict) or not isinstance(sig, str):
        return False
    text = "&".join(f"{k}={_val(data[k])}" for k in sorted(data))
    return hmac.compare_digest(_hmac(text), sig)


def confirm_webhook(url):
    r = httpx.post(BASE + "/confirm-webhook", headers=_headers(), json={"webhookUrl": url}, timeout=30)
    d = r.json() if r.content else {}
    if r.status_code != 200 or d.get("code") != "00":
        raise PayOSError(f"PayOS chưa nhận địa chỉ tin báo: {d.get('desc') or r.status_code}")
    return d.get("data")
