# Bộ cài SocialHub cho máy chủ nội bộ (Windows 10/11). Cài mới hoặc cập nhật đều dùng file này.
# Thường được gọi từ SocialHub-Setup.cmd (đã tự xin quyền Administrator).
# Giữ nguyên khi cập nhật: data\ (dữ liệu, khóa mật khẩu), .env, config\accounts.yaml, knowledge\ đã sửa.
param(
    [string]$Source = (Split-Path -Parent $PSScriptRoot),
    [string]$Target = 'C:\SocialHub'
)
# Continue: lệnh ngoài ghi stderr không làm dừng bộ cài; tự kiểm tra mã lỗi
$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8; [Console]::InputEncoding = [Text.Encoding]::UTF8 } catch {}
$env:PYTHONIOENCODING = 'utf-8'
$Utf8 = New-Object Text.UTF8Encoding $false

function Step($m) { Write-Host "`n==> $m" -ForegroundColor Cyan }
function Ok($m)   { Write-Host "    $m" -ForegroundColor Green }
function Warn($m) { Write-Host "    $m" -ForegroundColor Yellow }
function Fail($m) { Write-Host "`n[LỖI] $m" -ForegroundColor Red; exit 1 }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}
function Download($url, $out) {
    try { Invoke-WebRequest -Uri $url -OutFile $out -UseBasicParsing -ErrorAction Stop }
    catch { Fail "Tải $url lỗi: $_ (kiểm tra mạng rồi chạy lại)" }
}
function Ask-Yes($q, $def = $true) {
    $s = (Read-Host "$q $(if ($def) {'(Y/n)'} else {'(y/N)'})").Trim().ToLower()
    if (-not $s) { return $def }
    return $s -in @('y', 'yes', 'c', 'co')
}

Write-Host '==============================================' -ForegroundColor Magenta
Write-Host '   CÀI ĐẶT SOCIALHUB (máy chủ nội bộ)' -ForegroundColor Magenta
Write-Host "   Thư mục cài: $Target" -ForegroundColor Magenta
Write-Host '==============================================' -ForegroundColor Magenta
$isUpdate = Test-Path (Join-Path $Target 'app\main.py')
if ($isUpdate) { Ok 'Đã có SocialHub ở máy này -> CẬP NHẬT (giữ nguyên dữ liệu).' }

# ---------- 1. Dừng bản đang chạy ----------
Step 'Dừng SocialHub đang chạy (nếu có)'
$procs = Get-CimInstance Win32_Process | Where-Object {
    $_.CommandLine -and ($_.CommandLine -like "*$Target\windows\start.bat*" -or $_.CommandLine -like "*$Target\.venv\*")
}
foreach ($p in $procs) { & taskkill.exe /PID $p.ProcessId /T /F 2>$null | Out-Null }
Ok "Đã dừng $(@($procs).Count) tiến trình."

# ---------- 2. Chép mã nguồn ----------
Step 'Chép mã nguồn'
New-Item -ItemType Directory -Force $Target, (Join-Path $Target 'data'), (Join-Path $Target 'knowledge') | Out-Null
$src = (Resolve-Path $Source).Path.TrimEnd('\')
if ($src -ne $Target.TrimEnd('\')) {
    & robocopy.exe $src $Target /E /XD "$src\data" "$src\.venv" "$src\knowledge" "$src\.git" "$src\dist" /XF .env accounts.yaml run.log /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { Fail 'Chép file lỗi.' }
    # knowledge: chỉ thêm file mới, không ghi đè file đã sửa
    & robocopy.exe "$src\knowledge" "$Target\knowledge" /E /XC /XN /XO /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { Fail 'Chép knowledge lỗi.' }
}
Ok "Xong: $Target"
Set-Location $Target

# ---------- 3. Python ----------
Step 'Kiểm tra Python (cần 3.10 trở lên)'
function Find-Python {
    $cands = New-Object System.Collections.ArrayList
    foreach ($c in @('py', 'python')) {
        $cmd = Get-Command $c -ErrorAction SilentlyContinue
        if ($cmd) { [void]$cands.Add($cmd.Source) }
    }
    Get-ChildItem 'C:\Program Files\Python3*\python.exe', "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe" -ErrorAction SilentlyContinue |
        ForEach-Object { [void]$cands.Add($_.FullName) }
    foreach ($c in $cands) {
        $pa = @(); if ($c -like '*\py.exe') { $pa = @('-3') }
        $exe = & $c @pa -c "import sys;print(sys.executable if sys.version_info>=(3,10) else '')" 2>$null
        if ($LASTEXITCODE -eq 0 -and $exe -and (Test-Path "$exe".Trim())) { return "$exe".Trim() }
    }
    return $null
}
$py = Find-Python
if (-not $py) {
    Warn 'Chưa có Python -> đang tải và cài Python 3.12 (vài phút)...'
    $inst = Join-Path $env:TEMP 'python-3.12.10-amd64.exe'
    Download 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe' $inst
    $p = Start-Process $inst -ArgumentList '/quiet InstallAllUsers=1 PrependPath=1 Include_launcher=1 Include_test=0' -Wait -PassThru
    if ($p.ExitCode -ne 0) { Fail "Cài Python lỗi (mã $($p.ExitCode))." }
    Refresh-Path
    $py = Find-Python
    if (-not $py) { Fail 'Cài Python xong nhưng không tìm thấy. Khởi động lại máy rồi chạy lại bộ cài.' }
}
Ok "Python: $py"

# ---------- 4. Thư viện ----------
Step 'Cài thư viện (lần đầu mất vài phút)'
$vpy = Join-Path $Target '.venv\Scripts\python.exe'
$venvOk = $false
if (Test-Path $vpy) { & $vpy -c "import sys" 2>$null; $venvOk = ($LASTEXITCODE -eq 0) }
if (-not $venvOk) {
    if (Test-Path (Join-Path $Target '.venv')) { Remove-Item -Recurse -Force (Join-Path $Target '.venv') }
    & $py -m venv (Join-Path $Target '.venv')
    if ($LASTEXITCODE -ne 0) { Fail 'Tạo môi trường Python lỗi.' }
}
& $vpy -m pip install --upgrade pip -q --disable-pip-version-check
& $vpy -m pip install -r (Join-Path $Target 'requirements.txt') -q --disable-pip-version-check
if ($LASTEXITCODE -ne 0) { Fail 'Cài thư viện lỗi (kiểm tra mạng rồi chạy lại).' }
Ok 'Xong.'

# ---------- 5. Git for Windows (Claude Code cần) ----------
Step 'Kiểm tra Git for Windows (Claude Code cần)'
Refresh-Path
if (-not (Get-Command git -ErrorAction SilentlyContinue) -and -not (Test-Path 'C:\Program Files\Git\bin\bash.exe')) {
    Warn 'Chưa có -> đang tải và cài Git...'
    $rel = $null
    try { $rel = Invoke-RestMethod 'https://api.github.com/repos/git-for-windows/git/releases/latest' -UseBasicParsing -ErrorAction Stop } catch {}
    $asset = $null; if ($rel) { $asset = $rel.assets | Where-Object { $_.name -match '^Git-.*-64-bit\.exe$' } | Select-Object -First 1 }
    if (-not $asset) { Fail 'Không tìm thấy bản cài Git. Tự cài tại https://git-scm.com rồi chạy lại.' }
    $inst = Join-Path $env:TEMP $asset.name
    Download $asset.browser_download_url $inst
    Start-Process $inst -ArgumentList '/VERYSILENT /NORESTART /SUPPRESSMSGBOXES' -Wait | Out-Null
    Refresh-Path
}
Ok 'Có Git.'

# ---------- 6. Claude Code ----------
Step 'Kiểm tra Claude Code'
function Find-Claude {
    $c = Get-Command claude -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    foreach ($p in @("$env:USERPROFILE\.local\bin\claude.exe", "$env:APPDATA\npm\claude.cmd")) { if (Test-Path $p) { return $p } }
    return $null
}
$claude = Find-Claude
if (-not $claude) {
    Warn 'Chưa có -> đang cài Claude Code (bản chính thức)...'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "irm https://claude.ai/install.ps1 | iex"
    Refresh-Path
    $claude = Find-Claude
}
if ($claude) { Ok "Claude Code: $claude" } else { Warn 'Chưa cài được Claude Code. Phần "Yêu cầu" sẽ chưa chạy; xem https://docs.claude.com/claude-code để cài tay.' }

# ---------- 7. File cấu hình .env ----------
Step 'Cấu hình'
$envFile = Join-Path $Target '.env'
if (-not (Test-Path $envFile)) { Copy-Item (Join-Path $Target '.env.example') $envFile }
$envTxt = [IO.File]::ReadAllText($envFile)
# Mở cho máy khác (qua Tailscale) vào được; tường lửa bên dưới chỉ cho mạng Tailscale
$envTxt = [regex]::Replace($envTxt, '(?m)^HOST=.*$', 'HOST=0.0.0.0')
if ($envTxt -notmatch '(?m)^HOST=') { $envTxt += "`r`nHOST=0.0.0.0`r`n" }
if ($claude -and -not (Get-Command claude -ErrorAction SilentlyContinue)) {
    $line = "CLAUDE_CMD=$claude"
    if ($envTxt -match '(?m)^#?\s*CLAUDE_CMD=.*$') { $envTxt = [regex]::Replace($envTxt, '(?m)^#?\s*CLAUDE_CMD=.*$', $line.Replace('$', '$$')) }
    else { $envTxt += "`r`n$line`r`n" }
}
[IO.File]::WriteAllText($envFile, $envTxt, $Utf8)
$port = 8800
if ($envTxt -match '(?m)^PORT=(\d+)') { $port = [int]$Matches[1] }
Ok ".env xong (HOST=0.0.0.0, PORT=$port)."

# ---------- 8. Dự án + mật khẩu chung + thành viên ----------
Step 'Thiết lập dự án, mật khẩu chung, thành viên'
& $vpy -m app.setup_cli
if ($LASTEXITCODE -ne 0) { Fail 'Thiết lập lỗi.' }

# ---------- 9. Link Internet (Tailscale Funnel): nhân viên chỉ cần mở link, không cài gì ----------
$tsIp = $null; $pubUrl = $null
$ts = 'C:\Program Files\Tailscale\tailscale.exe'
Step 'Link truy cập từ bất cứ đâu (qua Internet)'
Write-Host '    Trong văn phòng (cùng wifi/mạng) thì luôn vào được. Phần này tạo thêm link https dùng ở nhà/ngoài đường.' -ForegroundColor Gray
$wantPublic = Ask-Yes 'Tạo link Internet cho nhân viên làm ở ngoài văn phòng?' $true
if ($wantPublic -and -not (Test-Path $ts)) {
    & { # cài Tailscale
        Warn 'Đang tải và cài Tailscale...'
        $msi = Join-Path $env:TEMP 'tailscale-setup.msi'
        Download 'https://pkgs.tailscale.com/stable/tailscale-setup-latest-amd64.msi' $msi
        Start-Process msiexec.exe -ArgumentList "/i `"$msi`" /quiet /norestart" -Wait | Out-Null
        Start-Sleep -Seconds 5
    }
}
if ($wantPublic -and (Test-Path $ts)) {
    $tsIp = (& $ts ip -4 2>$null | Select-Object -First 1)
    if (-not $tsIp) {
        Write-Host '    ĐĂNG NHẬP Tailscale (chỉ máy chủ cần, nhân viên không cần):' -ForegroundColor Yellow
        Write-Host '    nếu trình duyệt không tự mở, copy link hiện bên dưới dán vào trình duyệt, đăng nhập bằng Google/Microsoft.' -ForegroundColor Yellow
        & $ts up --unattended
        $tsIp = (& $ts ip -4 2>$null | Select-Object -First 1)
    }
    if ($tsIp) {
        Write-Host '    Bật link Internet. Nếu hiện link "enable Funnel", mở link đó, bấm Enable rồi quay lại đây.' -ForegroundColor Yellow
        & $ts funnel --bg $port
        $fnOk = ($LASTEXITCODE -eq 0)
        try { $dns = ((& $ts status --json | Out-String | ConvertFrom-Json).Self.DNSName).TrimEnd('.') } catch { $dns = $null }
        if ($dns -and $fnOk) { $pubUrl = "https://$dns"; Ok "Link Internet: $pubUrl" }
        else { Warn 'Chưa bật được link Internet. Chạy lại bộ cài sau khi bật Funnel.' }
    } else { Warn 'Chưa đăng nhập Tailscale, bỏ qua link Internet.' }
} elseif (-not $wantPublic) {
    if (Test-Path $ts) { & $ts funnel reset 2>$null | Out-Null }
    Ok 'Chỉ dùng trong văn phòng.'
}

# ---------- 10. Tường lửa: chỉ cho mạng nội bộ (+ Tailscale) ----------
Step 'Tường lửa (cho máy cùng mạng văn phòng)'
$basePy = (& $vpy -c "import sys;print(getattr(sys,'_base_executable',sys.executable))").Trim()
foreach ($prog in @($vpy, $basePy) | Select-Object -Unique) {
    try {
        Get-NetFirewallApplicationFilter -Program $prog -ErrorAction SilentlyContinue | Get-NetFirewallRule |
            Where-Object { $_.Direction -eq 'Inbound' -and $_.Action -eq 'Block' } | Remove-NetFirewallRule
    } catch {}
}
& netsh.exe advfirewall firewall delete rule name=SocialHub 2>$null | Out-Null
foreach ($prog in @($vpy, $basePy) | Select-Object -Unique) {
    & netsh.exe advfirewall firewall add rule name=SocialHub dir=in action=allow protocol=TCP localport=$port remoteip=localsubnet,100.64.0.0/10 program="$prog" profile=any | Out-Null
}
Ok "Mở cổng $port cho máy cùng mạng văn phòng."
$lanIp = $null
try { $lanIp = (Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq 'Up' } |
        Select-Object -First 1).IPv4Address.IPAddress } catch {}

# ---------- 11. Tự khởi động + không ngủ ----------
Step 'Tự khởi động cùng Windows, không cho máy ngủ'
$vbs = Join-Path $Target 'windows\start_hidden.vbs'
& schtasks.exe /create /tn SocialHub /tr "wscript.exe `"$vbs`"" /sc onlogon /f | Out-Null
if ($LASTEXITCODE -ne 0) { Warn 'Tạo tác vụ tự khởi động lỗi.' } else { Ok 'Tự chạy mỗi khi đăng nhập Windows.' }
foreach ($a in @('standby-timeout-ac', 'hibernate-timeout-ac', 'disk-timeout-ac')) { & powercfg.exe /change $a 0 | Out-Null }
Ok 'Máy không tự ngủ khi cắm điện.'

# Lối tắt trên Desktop
$desk = [Environment]::GetFolderPath('Desktop')
[IO.File]::WriteAllText((Join-Path $desk 'SocialHub.url'), "[InternetShortcut]`r`nURL=http://localhost:$port/`r`n", $Utf8)

# ---------- 12. Chạy ----------
Step 'Khởi động SocialHub'
& schtasks.exe /run /tn SocialHub | Out-Null
$up = $false
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Seconds 1
    try { Invoke-WebRequest "http://127.0.0.1:$port/" -UseBasicParsing -TimeoutSec 2 | Out-Null; $up = $true; break } catch {}
}
if ($up) { Ok 'Đang chạy.'; Start-Process "http://localhost:$port/" } else { Warn "Chưa thấy chạy. Xem lỗi: bấm đúp $Target\windows\start.bat" }

# ---------- 13. Claude đăng nhập ----------
if ($claude -and -not (Test-Path "$env:USERPROFILE\.claude\.credentials.json")) {
    Step 'Đăng nhập Claude'
    Write-Host '    Sắp mở cửa sổ Claude Code: làm theo hướng dẫn để đăng nhập tài khoản Claude,' -ForegroundColor Yellow
    Write-Host '    xong gõ /exit để đóng. (Bỏ qua thì phần "Yêu cầu" chưa chạy.)' -ForegroundColor Yellow
    Start-Process $claude -WorkingDirectory $Target
}

Write-Host "`n==============================================" -ForegroundColor Green
Write-Host '   CÀI XONG!' -ForegroundColor Green
Write-Host "   Trên máy này:        http://localhost:$port" -ForegroundColor Green
if ($lanIp) { Write-Host "   Trong văn phòng:     http://$($lanIp):$port" -ForegroundColor Green }
if ($pubUrl) { Write-Host "   Ở bất cứ đâu:        $pubUrl" -ForegroundColor Green }
Write-Host '   Nhân viên mở link, nhập mật khẩu chung là vào.' -ForegroundColor Green
Write-Host '==============================================' -ForegroundColor Green
$links = "SocialHub`r`nTrong van phong: http://$($lanIp):$port`r`n" + $(if ($pubUrl) { "O bat cu dau: $pubUrl`r`n" } else { '' })
[IO.File]::WriteAllText((Join-Path $desk 'SocialHub - link cho nhan vien.txt'), $links, $Utf8)
Write-Host 'Lưu ý:'
Write-Host ' - Link đã lưu ra Desktop: "SocialHub - link cho nhan vien.txt".'
if ($lanIp) { Write-Host " - Link văn phòng dùng IP $($lanIp): nên đặt IP cố định cho máy này trên router (để link không đổi)." }
if ($pubUrl) { Write-Host ' - Link Internet ai cũng mở được: nên dùng mật khẩu chung dài, khó đoán.' }
Write-Host " - CẤT RIÊNG 1 bản file $Target\data\vault.key (mất file này = không xem lại được mật khẩu kênh)."
Write-Host ' - Bật tự đăng nhập Windows để mất điện/khởi động lại máy vẫn tự chạy.'
Write-Host " - Cập nhật bản mới: chạy lại file SocialHub-Setup.cmd mới, dữ liệu giữ nguyên."
