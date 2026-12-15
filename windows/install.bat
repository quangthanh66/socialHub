@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo === Cai dat SocialHub ===
where python >nul 2>nul || (echo Chua co Python. Tai Python 3.11+ tai python.org, nho tick "Add Python to PATH". & pause & exit /b 1)
if not exist .venv python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt || (echo Cai thu vien loi & pause & exit /b 1)
if not exist .env copy .env.example .env >nul
if not exist config\accounts.yaml copy config\accounts.demo.yaml config\accounts.yaml >nul
echo.
echo Xong! Chay windows\start.bat roi mo http://localhost:8800
pause
