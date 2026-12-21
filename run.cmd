@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul
title SocialHub
cd /d "%~dp0"

echo ==================================================
echo   SocialHub - Tu dong cai dat ^& Khoi dong
echo ==================================================

:: 1. Kiem tra Python (tu cai qua winget neu chua co)
where python >nul 2>nul
if errorlevel 1 (
    echo [!] Chua thay Python. Dang thu cai Python 3.12 qua winget...
    where winget >nul 2>nul
    if not errorlevel 1 (
        winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
        echo [!] Da cai Python. Hay DONG cua so CMD nay va chay lai run.cmd!
        pause
        exit /b 0
    ) else (
        echo [Loi] Chua co Python. Tai Python 3.11+ tai https://www.python.org/downloads/ - nho tick "Add python.exe to PATH".
        pause
        exit /b 1
    )
)

:: 2. Kiem tra ffmpeg (de ghep video - tu cai qua winget neu chua co)
where ffmpeg >nul 2>nul
if errorlevel 1 (
    where winget >nul 2>nul
    if not errorlevel 1 (
        echo [+] Chua thay ffmpeg, dang cai qua winget...
        winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements >nul 2>nul
    )
)

:: 3. Tao moi truong ao .venv neu chua co
if not exist ".venv\Scripts\python.exe" (
    echo [+] Dang tao moi truong Python .venv ...
    python -m venv .venv
    if errorlevel 1 (
        echo [Loi] Khong tao duoc .venv
        pause
        exit /b 1
    )
)

:: 4. Cai / cap nhat thu vien (chi chay lan dau hoac khi requirements.txt thay doi)
for /f "skip=1 delims=" %%H in ('certutil -hashfile requirements.txt SHA256 ^| findstr /v "CertUtil"') do (
    set "REQ_HASH=%%H"
    goto :got_hash
)
:got_hash
set "OLD_HASH="
if exist ".venv\.req_hash" set /p OLD_HASH=<".venv\.req_hash"
if not "!REQ_HASH!"=="!OLD_HASH!" (
    echo [+] Dang cai thu vien Python tu requirements.txt...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip -q
    ".venv\Scripts\pip.exe" install -r requirements.txt
    if errorlevel 1 (
        echo [Loi] Cai thu vien that bai.
        pause
        exit /b 1
    )
    echo !REQ_HASH!>".venv\.req_hash"
)

:: 5. Tao file .env mac dinh neu chua co
if not exist ".env" (
    copy ".env.example" ".env" >nul
    echo [+] Da tao file .env tu .env.example - dien API key vao .env khi can dung AI that.
)

if "%~1"=="--setup-only" (
    echo [OK] Da chuan bi xong moi truong.
    exit /b 0
)

echo.
echo [OK] Dang mo SocialHub tai: http://localhost:8800
echo      Nhan Ctrl+C de dung server.
echo.
set SOCIALHUB_SUPERVISED=1
:loop
".venv\Scripts\python.exe" -m app.main
echo [%date% %time%] SocialHub dung lai, tu khoi dong lai sau 5 giay...
timeout /t 5 /nobreak >nul
goto loop
