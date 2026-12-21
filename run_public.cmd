@echo off
setlocal
chcp 65001 >nul
title SocialHub Public HTTPS
cd /d "%~dp0"

:: 1. Chuan bi moi truong: Python, ffmpeg, .venv, requirements, .env
call "%~dp0run.cmd" --setup-only
if errorlevel 1 exit /b 1

:: 2. Kiem tra cloudflared - tu cai qua winget neu chua co (mien phi, khong can the Visa)
where cloudflared >nul 2>nul
if errorlevel 1 (
    echo [+] Chua co cloudflared. Dang cai Cloudflare Tunnel qua winget...
    where winget >nul 2>nul
    if errorlevel 1 (
        echo [Loi] Khong co winget. Tai cloudflared tai https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
        pause
        exit /b 1
    )
    winget install -e --id Cloudflare.cloudflared --accept-package-agreements --accept-source-agreements
    set "PATH=%PATH%;%ProgramFiles(x86)%\cloudflared;%ProgramFiles%\cloudflared;%LOCALAPPDATA%\Microsoft\WinGet\Links"
    where cloudflared >nul 2>nul
    if errorlevel 1 (
        echo [!] Da cai cloudflared. Hay DONG cua so CMD nay va chay lai run_public.cmd!
        pause
        exit /b 0
    )
)

:: 3. Khoi dong SocialHub o cua so rieng va mo duong ham HTTPS cong khai
echo.
echo [+] Dang khoi dong SocialHub tai http://127.0.0.1:8800 ...
start "SocialHub Server" /min cmd /c "cd /d "%~dp0" && .venv\Scripts\python.exe -m app.main"
timeout /t 3 /nobreak >nul

echo [+] Dang tao link HTTPS cong khai - doi 3-5 giay roi copy link https://*.trycloudflare.com gui cho team.
echo     Giu cua so nay mo trong luc test. Nhan Ctrl+C de tat.
echo.
cloudflared tunnel --url http://127.0.0.1:8800
