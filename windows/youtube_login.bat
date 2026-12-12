@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set /p BRAND=Nhap brand id (vi du mybrand_vi): 
.venv\Scripts\python.exe -m app.auth_youtube %BRAND%
pause
