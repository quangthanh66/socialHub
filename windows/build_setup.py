"""Đóng gói SocialHub thành 1 file cài đặt: dist/SocialHub-Setup.cmd

Chạy: .venv\\Scripts\\python.exe windows\\build_setup.py
Chỉ gói file mã nguồn (theo git, bỏ qua file trong .gitignore) => KHÔNG có .env, accounts.yaml, data/.
"""
import base64
import io
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "dist" / "SocialHub-Setup.cmd"
SKIP_PREFIX = ("dist/", "data/", ".venv/", ".claude/")
SECRETS = {".env", "config/accounts.yaml"}

LAUNCHER = r"""@echo off
chcp 65001 >nul
title Cai dat SocialHub
net session >nul 2>&1
if errorlevel 1 (
  echo Dang xin quyen Administrator...
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
set "SH_SELF=%~f0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$t=[IO.File]::ReadAllText($env:SH_SELF); $i=$t.LastIndexOf('::PAYLOAD::'); $b=[Convert]::FromBase64String($t.Substring($i+11)); $d=Join-Path $env:TEMP ('socialhub_setup_'+[guid]::NewGuid().ToString('N')); New-Item -ItemType Directory $d | Out-Null; $z=Join-Path $d 'p.zip'; [IO.File]::WriteAllBytes($z,$b); Expand-Archive $z (Join-Path $d 'src'); & (Join-Path $d 'src\windows\setup.ps1') -Source (Join-Path $d 'src'); Remove-Item -Recurse -Force $d -ErrorAction SilentlyContinue"
echo.
pause
exit /b
"""


def files():
    out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True,
                         check=True).stdout.splitlines()
    tracked = set(subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True,
                                 check=True).stdout.splitlines())
    for f in sorted(set(out)):
        if f.startswith(SKIP_PREFIX) or f in SECRETS or not (ROOT / f).is_file():
            continue
        if f.startswith("knowledge/") and f not in tracked:     # thông tin dự án thật (chưa commit) không vào bộ cài
            continue
        yield f


def main():
    buf = io.BytesIO()
    n = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in files():
            z.write(ROOT / f, f)
            n += 1
        # phiên bản đang đóng gói, để nút "Cập nhật" trên máy chủ biết đang chạy bản nào
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
        if sha:
            z.writestr("BUILD_SHA", sha)
    names = zipfile.ZipFile(buf).namelist()
    assert "windows/setup.ps1" in names and "app/main.py" in names, "thiếu file chính"
    bad = [x for x in names if x in SECRETS or x.startswith("data/") and x != "data/.gitkeep"]
    assert not bad, f"Lộ file bí mật: {bad}"
    b64 = base64.b64encode(buf.getvalue()).decode()
    lines = [b64[i:i + 120] for i in range(0, len(b64), 120)]
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_bytes((LAUNCHER + "::PAYLOAD::\n" + "\n".join(lines) + "\n").replace("\n", "\r\n").encode("ascii"))
    print(f"Đã tạo {OUT} ({n} file, {OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
