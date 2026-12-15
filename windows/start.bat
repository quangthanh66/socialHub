@echo off
chcp 65001 >nul
title SocialHub
cd /d "%~dp0.."
set SOCIALHUB_SUPERVISED=1
:loop
echo [%date% %time%] Khoi dong SocialHub...
.venv\Scripts\python.exe -m app.main
echo [%date% %time%] SocialHub dung lai, tu khoi dong lai sau 10 giay... >> data\restart.log
timeout /t 10 /nobreak >nul
goto loop
