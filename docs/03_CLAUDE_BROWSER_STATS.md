# Claude đọc số liệu qua trình duyệt rồi ghi vào SocialHub

Dùng cho kênh **không lấy số liệu qua API** (mặc định là TikTok; Facebook/Instagram/YouTube nếu chưa cấu hình API).

## Cần có
1. SocialHub đang chạy (`windows\start.bat`).
2. Một phiên Claude có **Claude in Chrome** (extension trình duyệt) **và** đã kết nối MCP `socialhub` (README mục 5).
3. Chrome đã đăng nhập sẵn các tài khoản (Meta Business Suite, YouTube Studio, TikTok Studio). Claude **không** nhập mật khẩu.

## Quy tắc (bắt buộc)
- Chỉ mở trang **thống kê của chính các kênh** có trong `list_accounts`. Không đọc trang của người khác.
- Chỉ đọc. **Không** bấm đăng, thích, bình luận, nhắn tin, theo dõi hay sửa cài đặt.
- Mỗi ngày tối đa 1 lượt cho mỗi kênh, thao tác chậm như người thật.
- Số nào không chắc thì bỏ qua, không đoán. Bị đăng xuất hoặc gặp captcha thì dừng và báo người dùng.
- Mở tab mới, xong thì đóng; không đụng tab người dùng đang dùng.

## Câu lệnh mẫu (dán cho Claude)

```
Dùng công cụ socialhub: gọi get_overview để xem kênh nào cần cập nhật số liệu (stale_stats),
và list_accounts để lấy handle của từng kênh.
Với mỗi kênh đó, mở trang thống kê bằng Chrome (tab mới), CHỈ ĐỌC:
- TikTok: tiktok.com/tiktokstudio → Analytics → Overview (7 ngày gần nhất)
- Facebook/Instagram: business.facebook.com → Insights
- YouTube: studio.youtube.com → Analytics
Lấy: followers, views, likes, comments, shares, profile_views (có số nào lấy số đó).
Gọi record_stats(account_key, metrics, source="browser") cho từng kênh, ngày là hôm nay.
Tuân thủ quy tắc trong docs/03_CLAUDE_BROWSER_STATS.md. Xong thì đóng tab và báo tóm tắt.
```

Muốn chạy mỗi ngày: đặt lịch trong Claude (scheduled task) với câu lệnh trên. Máy phải bật, Chrome còn phiên đăng nhập.

## Cách khác ít rủi ro hơn: CSV
TikTok Studio → Analytics → nút tải dữ liệu (Download data) → được file CSV.
Vào SocialHub → tab **Số liệu** → **Import file CSV**, chọn kênh, chọn file. File cần một cột ngày (Date/Ngày) và mỗi chỉ số một cột.
Nếu định dạng ngày trong file lạ, có thể nhờ Claude đọc file rồi ghi bằng `record_stats(..., source="csv")`.

## Lưu ý về điều khoản
Meta và TikTok không cho phép thu thập dữ liệu tự động trên trang của họ. Đọc trang thống kê của chính mình, ít lần, chậm như người dùng thì rủi ro thấp nhưng không bằng 0. Không dùng cách này cho nhiều tài khoản cùng lúc hoặc tần suất cao. Ưu tiên API (Facebook/Instagram/YouTube) và CSV khi có thể.
