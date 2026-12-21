"""Hỏi đáp lúc cài đặt (bộ cài gọi): danh sách dự án, mật khẩu chung, tên thành viên.

Chạy tay: .venv\\Scripts\\python.exe -m app.setup_cli
"""
import getpass
import re

from . import auth
from .config import BASE_DIR, read_accounts_raw, slug, write_accounts_raw
from .db import execute, now_iso, one

CHANNELS = ["facebook", "instagram", "tiktok", "youtube"]


def ask(prompt, default=""):
    s = input(f"{prompt}{f' [{default}]' if default else ''}: ").strip()
    return s or default


def yes(prompt, default=False):
    s = input(f"{prompt} ({'Y/n' if default else 'y/N'}): ").strip().lower()
    return default if not s else s in ("y", "yes", "c", "co", "có")


def setup_projects():
    if read_accounts_raw()["brands"]:
        print("Đã có danh sách dự án — giữ nguyên.")
        return
    print("\n--- DỰ ÁN ---")
    if yes("Dùng dữ liệu DEMO để chạy thử? (dùng thật thì chọn N)", False):
        import yaml
        demo = yaml.safe_load((BASE_DIR / "config" / "accounts.demo.yaml").read_text(encoding="utf-8")) or {}
        write_accounts_raw({"brands": demo.get("brands") or []})
        print("Đã bật dữ liệu demo.")
        return
    names = [x.strip() for x in ask("Tên các dự án, cách nhau dấu phẩy (bỏ trống = thêm sau trên web)").split(",")
             if x.strip()]
    brands, used = [], set()
    for n in names:
        bid, i = slug(n), 2
        while bid in used:
            bid, i = f"{slug(n)}_{i}", i + 1
        used.add(bid)
        chans = ask(f"Kênh của '{n}' ({', '.join(CHANNELS)})", "facebook, tiktok")
        accounts = {}
        for c in [x.strip().lower() for x in chans.split(",")]:
            if c in CHANNELS and c not in accounts:
                h = ask(f"   Link/tên kênh {c} của '{n}' (bỏ trống được)")
                accounts[c] = {"handle": h} if h else {}
        brands.append({"id": bid, "name": n, "language": "vi", "accounts": accounts})
        kf = BASE_DIR / "knowledge" / f"{bid}.md"
        if not kf.exists() or "dữ liệu giả" in kf.read_text(encoding="utf-8")[:200]:
            kf.parent.mkdir(exist_ok=True)
            kf.write_text(f"# {n}\n\n## Giới thiệu\n- (mô tả ngắn về dự án)\n\n## Giọng văn\n- \n\n## Không được\n- \n",
                          encoding="utf-8")
    write_accounts_raw({"brands": brands})
    print(f"Đã tạo {len(brands)} dự án. Thêm/sửa sau trên web: Cài đặt → Dự án & kênh.")


def setup_password():
    """Mật khẩu chung để vào tool, ghi vào .env (SITE_PASSWORD)."""
    env = BASE_DIR / ".env"
    txt = env.read_text(encoding="utf-8") if env.exists() else ""
    m = re.search(r"(?m)^SITE_PASSWORD=(.*)$", txt)
    if m and m.group(1).strip():
        print("Đã có mật khẩu chung — giữ nguyên (đổi: sửa SITE_PASSWORD trong .env).")
        return
    print("\n--- MẬT KHẨU CHUNG ---")
    print("Nhân viên mở link, nhập mật khẩu này là vào được.")
    pw = ""
    while len(pw) < 4:
        pw = ask("Mật khẩu chung (ít nhất 4 ký tự)")
    line = f"SITE_PASSWORD={pw}"
    if re.search(r"(?m)^#?\s*SITE_PASSWORD=", txt):
        txt = re.sub(r"(?m)^#?\s*SITE_PASSWORD=.*$", lambda _: line, txt)
    else:
        txt = txt.rstrip("\n") + f"\n\n# Mật khẩu chung để vào tool\n{line}\n"
    env.write_text(txt, encoding="utf-8")
    print("Đã đặt mật khẩu chung.")


def setup_update_token():
    """Mã GitHub (chỉ quyền đọc) để nút "Cập nhật phần mềm" tải bản mới. Bỏ trống được."""
    env = BASE_DIR / ".env"
    txt = env.read_text(encoding="utf-8") if env.exists() else ""
    m = re.search(r"(?m)^GITHUB_TOKEN=(.*)$", txt)
    if m and m.group(1).strip():
        print("Đã có mã GitHub để cập nhật — giữ nguyên.")
        return
    print("\n--- CẬP NHẬT TỪ GITHUB ---")
    print("Dán mã GitHub (chỉ quyền đọc) để sau này bấm nút Cập nhật trong tool. Chưa có thì Enter bỏ qua.")
    tok = ask("Mã GitHub", "").strip()
    if not tok:
        return
    line = f"GITHUB_TOKEN={tok}"
    if re.search(r"(?m)^#?\s*GITHUB_TOKEN=", txt):
        txt = re.sub(r"(?m)^#?\s*GITHUB_TOKEN=.*$", lambda _: line, txt)
    else:
        txt = txt.rstrip("\n") + f"\n\n# Mã GitHub (chỉ đọc) cho nút Cập nhật phần mềm\n{line}\n"
    env.write_text(txt, encoding="utf-8")
    print("Đã lưu.")


def setup_team():
    """Tên nhân viên để chọn ở ô "Tôi là..." (không cần mật khẩu riêng)."""
    if one("SELECT id FROM members LIMIT 1"):
        print("Đã có danh sách thành viên — giữ nguyên.")
        return
    print("\n--- THÀNH VIÊN ---")
    names = [x.strip() for x in ask("Tên mọi người trong team, cách nhau dấu phẩy (vd: Thanh, An, Bình)").split(",")
             if x.strip()]
    for n in names:
        execute("INSERT OR IGNORE INTO members(name, brands, role, created_at) VALUES (?,?,?,?)",
                (n[:60], "*", "manager", now_iso()))
    print(f"Đã thêm {len(names)} người. Thêm/bớt sau ở Cài đặt → Thành viên.")


def setup_manager():
    """(Tùy chọn) Tài khoản đăng nhập riêng từng người — chỉ dùng khi cần phân quyền."""
    if one("SELECT id FROM members WHERE role='manager' AND active=1 AND password_hash IS NOT NULL AND password_hash!=''"):
        print("Đã có tài khoản quản lý — giữ nguyên.")
        return
    print("\n--- TÀI KHOẢN QUẢN LÝ ---")
    print("Từ giờ phải đăng nhập mới vào được. Nhân viên thêm sau ở Cài đặt → Thành viên.")
    name = ""
    while not name:
        name = ask("Tên đăng nhập của quản lý (vd: Thanh)")
    while True:
        pw = getpass.getpass("Mật khẩu (ít nhất 6 ký tự, gõ sẽ không hiện): ")
        if len(pw) < 6:
            print("Ngắn quá, nhập lại.")
            continue
        if getpass.getpass("Nhập lại mật khẩu: ") != pw:
            print("Không khớp, nhập lại.")
            continue
        break
    h = auth.hash_password(pw)
    m = one("SELECT id FROM members WHERE name=?", (name,))
    if m:
        execute("UPDATE members SET role='manager', active=1, brands='*', password_hash=? WHERE id=?", (h, m["id"]))
    else:
        execute("INSERT INTO members(name, brands, role, password_hash, created_at) VALUES (?,?,?,?,?)",
                (name, "*", "manager", h, now_iso()))
    print(f"Đã tạo quản lý: {name}")


if __name__ == "__main__":
    setup_projects()
    setup_password()
    setup_update_token()
    print("\nTài khoản: mở hub trên trình duyệt và bấm Đăng ký. Tài khoản đầu tiên là quản trị hệ thống.")
