import sys

# Windows hay dùng bảng mã cp1252 cho màn hình/log → in tiếng Việt bị lỗi. Ép UTF-8.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
