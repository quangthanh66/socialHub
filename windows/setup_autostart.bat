@echo off
chcp 65001 >nul
REM Chay file nay bang quyen Administrator (chuot phai > Run as administrator)
cd /d "%~dp0"
schtasks /create /tn "SocialHub" /tr "wscript.exe \"%~dp0start_hidden.vbs\"" /sc onlogon /f
REM Khong cho may ngu / tat o cung khi cam dien
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /change disk-timeout-ac 0
echo.
echo Da cai: SocialHub tu chay an moi khi dang nhap Windows, may khong tu ngu.
echo Nen bat tu dong dang nhap Windows de may khoi dong lai (mat dien, update) van tu chay.
pause
