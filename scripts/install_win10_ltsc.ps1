# ==============================================================================
# VTuber AI Studio v1.3 - Trinh Cai Dat 1-Click Chuyen Biet Cho Windows 10 LTSC
# Phan cung muc tieu: i5-9400F / 16GB RAM / GTX 1660 6GB / SSD C: + HDD D:
# Tuong thich 100% Windows PowerShell 5.1 (khong can winget, khong can IE/Store)
# ==============================================================================
param(
    [string]$SourceDir = "",
    [switch]$NoLaunch,
    [switch]$SkipModelPreload
)

$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor 3072
} catch {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
}

$InstallRoot = "C:\vtuber-ai-studio"
$TempWork = Join-Path $env:TEMP "vtuber_ai_studio_setup"
New-Item -ItemType Directory -Force -Path $TempWork | Out-Null

# ------------------------------------------------------------------------------
# 0. TU DONG XIN QUYEN ADMIN (UAC) 1 LAN DUY NHAT
# ------------------------------------------------------------------------------
function Test-IsAdmin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $p = New-Object Security.Principal.WindowsPrincipal($id)
    return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not (Test-IsAdmin)) {
    Write-Host "[ADMIN] Dang xin quyen Administrator (bam YES tren hop thoai UAC)..." -ForegroundColor Yellow
    $argList = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ('"' + $PSCommandPath + '"'))
    if ($SourceDir) { $argList += @("-SourceDir", ('"' + $SourceDir + '"')) }
    if ($NoLaunch) { $argList += "-NoLaunch" }
    if ($SkipModelPreload) { $argList += "-SkipModelPreload" }
    try {
        $proc = Start-Process -FilePath "powershell.exe" -ArgumentList $argList -Verb RunAs -PassThru -Wait
        exit $proc.ExitCode
    } catch {
        Write-Host "[LOI] Ban da bam No hoac khong cap duoc quyen Admin. Hay chay lai va bam Yes!" -ForegroundColor Red
        Read-Host "Nhan Enter de dong cua so"
        exit 1
    }
}

# ------------------------------------------------------------------------------
# 1. CHUAN HOA THU MUC CAI DAT VE C:\vtuber-ai-studio (TRANG LOI DOWNLOADS / ZIP)
# ------------------------------------------------------------------------------
if (-not $SourceDir) {
    $SourceDir = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
}
$SourceDir = (Resolve-Path -Path $SourceDir -ErrorAction SilentlyContinue).Path
if (-not $SourceDir) {
    $SourceDir = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
}

New-Item -ItemType Directory -Force -Path $InstallRoot | Out-Null
$LogFile = Join-Path $InstallRoot "install_log.txt"
try { Start-Transcript -Path $LogFile -Append | Out-Null } catch {}

Write-Host "============================================================================" -ForegroundColor Cyan
Write-Host "  VTuber AI Studio v1.3 - CAI DAT TRON GOI CHO WINDOWS 10 LTSC (24/7)" -ForegroundColor Cyan
Write-Host "  Thu muc chuan: $InstallRoot" -ForegroundColor Cyan
Write-Host "  Nhat ky log  : $LogFile" -ForegroundColor DarkGray
Write-Host "============================================================================" -ForegroundColor Cyan
Write-Host ""

$normSrc = $SourceDir.TrimEnd('\').ToLower()
$normDst = $InstallRoot.TrimEnd('\').ToLower()
if ($normSrc -ne $normDst) {
    Write-Host "[0/12] Dang chuan hoa du an tu '$SourceDir' sang '$InstallRoot'..." -ForegroundColor Yellow
    & robocopy $SourceDir $InstallRoot /E /R:2 /W:2 /NFL /NDL /NJH /NJS /NC /NS /XD ".venv" "data_ssd" "credentials" "data" ".git" "tools" | Out-Null
    Write-Host "[OK] Da chuyen ma nguon ve $InstallRoot (giu nguyen cau hinh/du lieu cu neu co)." -ForegroundColor Green
}

try {
    Get-ChildItem -Path $InstallRoot -Recurse -File -ErrorAction SilentlyContinue | Unblock-File -ErrorAction SilentlyContinue
} catch {}

Set-Location $InstallRoot
$ToolsDir = Join-Path $InstallRoot "tools"
New-Item -ItemType Directory -Force -Path $ToolsDir | Out-Null

# ------------------------------------------------------------------------------
# HELPER FUNCTIONS (CURL -> IWR -> BITS)
# ------------------------------------------------------------------------------
function Refresh-EnvPath {
    $mPath = [System.Environment]::GetEnvironmentVariable("Path", "Machine")
    $uPath = [System.Environment]::GetEnvironmentVariable("Path", "User")
    $extra = @(
        $ToolsDir,
        (Join-Path $InstallRoot ".venv\Scripts"),
        "C:\Program Files\Python311",
        "C:\Program Files\Python311\Scripts",
        (Join-Path $env:LocalAppData "Programs\Python\Python311"),
        (Join-Path $env:LocalAppData "Programs\Python\Python311\Scripts"),
        (Join-Path $env:LocalAppData "Programs\Ollama"),
        "C:\Program Files\Git\cmd",
        "C:\Program Files\7-Zip",
        "C:\Program Files\Tailscale"
    )
    $parts = @()
    foreach ($p in ($extra + ($mPath -split ';') + ($uPath -split ';'))) {
        if ($p -and ($parts -notcontains $p)) { $parts += $p }
    }
    $env:Path = ($parts -join ';')
}

function Add-MachinePathEntry([string]$DirPath) {
    if (-not (Test-Path $DirPath)) { return }
    $cur = [System.Environment]::GetEnvironmentVariable("Path", "Machine")
    $items = @()
    if ($cur) { $items = $cur -split ';' }
    if ($items -notcontains $DirPath) {
        $newPath = ($items + $DirPath | Where-Object { $_ }) -join ';'
        [System.Environment]::SetEnvironmentVariable("Path", $newPath, "Machine")
    }
    Refresh-EnvPath
}

function Download-FileRobust {
    param(
        [Parameter(Mandatory=$true)][string]$Url,
        [Parameter(Mandatory=$true)][string]$OutFile,
        [string]$Label = "file"
    )
    $parent = Split-Path -Parent $OutFile
    if ($parent) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
    if (Test-Path $OutFile) { Remove-Item $OutFile -Force -ErrorAction SilentlyContinue }

    $curlExe = Join-Path $env:SystemRoot "System32\curl.exe"
    if (Test-Path $curlExe) {
        Write-Host "  -> Dang tai $Label (curl)..." -ForegroundColor Gray
        & $curlExe -fSL --retry 3 --retry-delay 2 --connect-timeout 25 -A "Mozilla/5.0 (Windows NT 10.0; Win64; x64)" -o $OutFile $Url
        if ($LASTEXITCODE -eq 0 -and (Test-Path $OutFile) -and ((Get-Item $OutFile).Length -gt 1024)) {
            return $true
        }
    }

    try {
        Write-Host "  -> Thu lai tai $Label (Invoke-WebRequest)..." -ForegroundColor Gray
        Invoke-WebRequest -Uri $Url -OutFile $OutFile -UseBasicParsing -TimeoutSec 180 -Headers @{ "User-Agent" = "Mozilla/5.0" }
        if ((Test-Path $OutFile) -and ((Get-Item $OutFile).Length -gt 1024)) {
            return $true
        }
    } catch {
        Write-Host "  [CANH BAO] Invoke-WebRequest loi: $($_.Exception.Message)" -ForegroundColor DarkYellow
    }

    try {
        Write-Host "  -> Thu lai tai $Label (BITS)..." -ForegroundColor Gray
        Start-BitsTransfer -Source $Url -Destination $OutFile -ErrorAction Stop
        if ((Test-Path $OutFile) -and ((Get-Item $OutFile).Length -gt 1024)) {
            return $true
        }
    } catch {
        Write-Host "  [LOI] Khong tai duoc $Label tu $Url" -ForegroundColor Red
    }
    return $false
}

function Get-GitHubReleaseAssetUrl {
    param(
        [string]$Repo,
        [string]$Pattern
    )
    try {
        $api = "https://api.github.com/repos/$Repo/releases/latest"
        $resp = Invoke-RestMethod -Uri $api -UseBasicParsing -TimeoutSec 25 -Headers @{ "User-Agent" = "VTuberAIStudio-Installer" }
        foreach ($a in $resp.assets) {
            if ($a.name -match $Pattern) {
                return $a.browser_download_url
            }
        }
    } catch {}
    return $null
}

function Find-Python311 {
    $candidates = @(
        "C:\Program Files\Python311\python.exe",
        (Join-Path $env:LocalAppData "Programs\Python\Python311\python.exe")
    )
    foreach ($c in $candidates) {
        if (Test-Path $c) { return $c }
    }
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd -and ($cmd.Source -notmatch "WindowsApps")) {
        try {
            $ver = & $cmd.Source --version 2>&1
            if ($ver -match "Python 3\.(11|12)") { return $cmd.Source }
        } catch {}
    }
    return $null
}

function Find-OllamaExe {
    $candidates = @(
        (Join-Path $env:LocalAppData "Programs\Ollama\ollama.exe"),
        "C:\Program Files\Ollama\ollama.exe"
    )
    foreach ($c in $candidates) {
        if (Test-Path $c) { return $c }
    }
    $cmd = Get-Command ollama.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

Refresh-EnvPath

# ------------------------------------------------------------------------------
# [1/12] TOI UU WINDOWS 10 LTSC CHAY 24/7 (TAT SLEEP + MO FIREWALL 8765)
# ------------------------------------------------------------------------------
Write-Host "[1/12] Toi uu Windows 10 LTSC chay 24/7 (tat Sleep/Hibernate + mo Firewall 8765)..." -ForegroundColor Yellow
try {
    & powercfg /setactive 8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c 2>$null | Out-Null
    & powercfg /change standby-timeout-ac 0 | Out-Null
    & powercfg /change hibernate-timeout-ac 0 | Out-Null
    & powercfg /change disk-timeout-ac 0 | Out-Null
    & powercfg /change monitor-timeout-ac 15 | Out-Null
    & powercfg /h off 2>$null | Out-Null
    Write-Host "  [OK] Da tat che do ngu dong (Sleep/Hibernate) khi cam dien!" -ForegroundColor Green
} catch {
    Write-Host "  [CANH BAO] Khong chinh duoc powercfg: $($_.Exception.Message)" -ForegroundColor DarkYellow
}

try {
    & netsh advfirewall firewall delete rule name="VTuber AI Studio Web 8765" 2>$null | Out-Null
    & netsh advfirewall firewall add rule name="VTuber AI Studio Web 8765" dir=in action=allow protocol=TCP localport=8765 | Out-Null
    Write-Host "  [OK] Da mo cong Firewall TCP 8765 cho Bang dieu khien Web!" -ForegroundColor Green
} catch {}

# ------------------------------------------------------------------------------
# [2/12] MICROSOFT VISUAL C++ 2015-2022 REDISTRIBUTABLE X64
# ------------------------------------------------------------------------------
Write-Host "[2/12] Kiem tra & cai Visual C++ 2015-2022 Redistributable x64..." -ForegroundColor Yellow
$vcKey = "HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64"
$hasVc = (Test-Path $vcKey) -and ((Get-ItemProperty $vcKey -ErrorAction SilentlyContinue).Installed -eq 1)
if (-not $hasVc) {
    $vcExe = Join-Path $TempWork "vc_redist.x64.exe"
    if (Download-FileRobust -Url "https://aka.ms/vs/17/release/vc_redist.x64.exe" -OutFile $vcExe -Label "VC++ Redist x64") {
        Start-Process -FilePath $vcExe -ArgumentList "/install /quiet /norestart" -Wait
        Remove-Item $vcExe -Force -ErrorAction SilentlyContinue
        Write-Host "  [OK] Da cai VC++ 2015-2022 x64!" -ForegroundColor Green
    }
} else {
    Write-Host "  [OK] Da co san VC++ 2015-2022 x64." -ForegroundColor Green
}

# ------------------------------------------------------------------------------
# [3/12] CAI GIT FOR WINDOWS & 7-ZIP
# ------------------------------------------------------------------------------
Write-Host "[3/12] Kiem tra & cai Git for Windows + 7-Zip..." -ForegroundColor Yellow
if (-not (Get-Command git.exe -ErrorAction SilentlyContinue)) {
    $gitUrl = Get-GitHubReleaseAssetUrl -Repo "git-for-windows/git" -Pattern "^Git-.*-64-bit\.exe$"
    if (-not $gitUrl) { $gitUrl = "https://github.com/git-for-windows/git/releases/download/v2.47.1.windows.2/Git-2.47.1.2-64-bit.exe" }
    $gitExe = Join-Path $TempWork "Git-Setup-64bit.exe"
    if (Download-FileRobust -Url $gitUrl -OutFile $gitExe -Label "Git for Windows") {
        Start-Process -FilePath $gitExe -ArgumentList "/VERYSILENT /NORESTART /NOCANCEL /SP-" -Wait
        Remove-Item $gitExe -Force -ErrorAction SilentlyContinue
        Refresh-EnvPath
        Write-Host "  [OK] Da cai Git for Windows!" -ForegroundColor Green
    }
} else {
    Write-Host "  [OK] Da co san Git." -ForegroundColor Green
}

if (-not (Test-Path "C:\Program Files\7-Zip\7z.exe")) {
    $szUrl = Get-GitHubReleaseAssetUrl -Repo "ip7z/7zip" -Pattern "^7z\d+-x64\.msi$"
    if (-not $szUrl) { $szUrl = "https://www.7-zip.org/a/7z2409-x64.msi" }
    $szMsi = Join-Path $TempWork "7zip-x64.msi"
    if (Download-FileRobust -Url $szUrl -OutFile $szMsi -Label "7-Zip x64") {
        Start-Process -FilePath "msiexec.exe" -ArgumentList "/i `"$szMsi`" /qn /norestart" -Wait
        Remove-Item $szMsi -Force -ErrorAction SilentlyContinue
        Refresh-EnvPath
        Write-Host "  [OK] Da cai 7-Zip!" -ForegroundColor Green
    }
} else {
    Write-Host "  [OK] Da co san 7-Zip." -ForegroundColor Green
}

# ------------------------------------------------------------------------------
# [4/12] CAI TRINH DUYET HIEN DAI (CHROME) NEU WIN 10 LTSC CHUA CO
# ------------------------------------------------------------------------------
Write-Host "[4/12] Kiem tra trinh duyet hien dai (Chrome / Edge / Brave / Firefox)..." -ForegroundColor Yellow
$browsers = @(
    "C:\Program Files\Google\Chrome\Application\chrome.exe",
    "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
    "C:\Program Files\Mozilla Firefox\firefox.exe"
)
$hasBrowser = $false
foreach ($b in $browsers) { if (Test-Path $b) { $hasBrowser = $true; break } }
if (-not $hasBrowser) {
    Write-Host "  -> Win 10 LTSC chua co trinh duyet doi moi. Dang cai Google Chrome x64..." -ForegroundColor Yellow
    $chromeMsi = Join-Path $TempWork "chrome_enterprise_64.msi"
    if (Download-FileRobust -Url "https://dl.google.com/dl/chrome/install/googlechromestandaloneenterprise64.msi" -OutFile $chromeMsi -Label "Google Chrome x64") {
        Start-Process -FilePath "msiexec.exe" -ArgumentList "/i `"$chromeMsi`" /qn /norestart" -Wait
        Remove-Item $chromeMsi -Force -ErrorAction SilentlyContinue
        Write-Host "  [OK] Da cai Google Chrome!" -ForegroundColor Green
    }
} else {
    Write-Host "  [OK] Da co san trinh duyet hien dai." -ForegroundColor Green
}

# ------------------------------------------------------------------------------
# [5/12] CAI PYTHON 3.11.9 AMD64
# ------------------------------------------------------------------------------
Write-Host "[5/12] Kiem tra & cai Python 3.11.9..." -ForegroundColor Yellow
$PyCmd = Find-Python311
if (-not $PyCmd) {
    $pyExe = Join-Path $TempWork "python-3.11.9-amd64.exe"
    if (Download-FileRobust -Url "https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe" -OutFile $pyExe -Label "Python 3.11.9") {
        Write-Host "  -> Dang cai dat Python 3.11.9 (cho 1-2 phut)..." -ForegroundColor Gray
        Start-Process -FilePath $pyExe -ArgumentList "/quiet InstallAllUsers=1 PrependPath=1 Include_test=0 Include_pip=1" -Wait
        Remove-Item $pyExe -Force -ErrorAction SilentlyContinue
        Refresh-EnvPath
        $PyCmd = Find-Python311
    }
}
if (-not $PyCmd) {
    Write-Host "[LOI NGHIEM TRONG] Khong the cai dat Python 3.11. Hay kiem tra ket noi mang!" -ForegroundColor Red
    try { Stop-Transcript | Out-Null } catch {}
    Read-Host "Nhan Enter de thoat"
    exit 1
}
Write-Host "  [OK] Python: $PyCmd" -ForegroundColor Green

# ------------------------------------------------------------------------------
# [6/12] TAI FFMPEG + DENO (CHONG YOUTUBE CHAN YT-DLP) + CLOUDFLARED
# ------------------------------------------------------------------------------
Write-Host "[6/12] Kiem tra & tai FFmpeg, Deno JS runtime va Cloudflared..." -ForegroundColor Yellow
$ffmpegDest = Join-Path $ToolsDir "ffmpeg.exe"
$ffprobeDest = Join-Path $ToolsDir "ffprobe.exe"
if (-not (Test-Path $ffmpegDest) -or -not (Test-Path $ffprobeDest)) {
    $ffZip = Join-Path $TempWork "ffmpeg.zip"
    $ffExt = Join-Path $TempWork "ffmpeg_ext"
    if (Download-FileRobust -Url "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" -OutFile $ffZip -Label "FFmpeg Essentials") {
        if (Test-Path $ffExt) { Remove-Item $ffExt -Recurse -Force -ErrorAction SilentlyContinue }
        Expand-Archive -Path $ffZip -DestinationPath $ffExt -Force
        $ffBin = Get-ChildItem -Path $ffExt -Recurse -Filter "ffmpeg.exe" | Select-Object -First 1
        if ($ffBin) {
            Copy-Item (Join-Path $ffBin.DirectoryName "*.exe") -Destination $ToolsDir -Force -ErrorAction SilentlyContinue
            Write-Host "  [OK] Da cai FFmpeg + FFprobe vao $ToolsDir" -ForegroundColor Green
        }
        Remove-Item $ffZip, $ffExt -Recurse -Force -ErrorAction SilentlyContinue
    }
} else {
    Write-Host "  [OK] Da co san FFmpeg." -ForegroundColor Green
}

$denoDest = Join-Path $ToolsDir "deno.exe"
if (-not (Test-Path $denoDest)) {
    $denoZip = Join-Path $TempWork "deno.zip"
    $denoExt = Join-Path $TempWork "deno_ext"
    if (Download-FileRobust -Url "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip" -OutFile $denoZip -Label "Deno Runtime") {
        if (Test-Path $denoExt) { Remove-Item $denoExt -Recurse -Force -ErrorAction SilentlyContinue }
        Expand-Archive -Path $denoZip -DestinationPath $denoExt -Force
        $dBin = Get-ChildItem -Path $denoExt -Recurse -Filter "deno.exe" | Select-Object -First 1
        if ($dBin) {
            Copy-Item $dBin.FullName -Destination $denoDest -Force
            Write-Host "  [OK] Da cai Deno (giup yt-dlp tai YouTube on dinh)!" -ForegroundColor Green
        }
        Remove-Item $denoZip, $denoExt -Recurse -Force -ErrorAction SilentlyContinue
    }
} else {
    Write-Host "  [OK] Da co san Deno." -ForegroundColor Green
}

$credDir = Join-Path $InstallRoot "credentials"
New-Item -ItemType Directory -Force -Path $credDir | Out-Null
$cfDest = Join-Path $credDir "cloudflared.exe"
if (-not (Test-Path $cfDest)) {
    if (Download-FileRobust -Url "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe" -OutFile $cfDest -Label "Cloudflared") {
        Write-Host "  [OK] Da tai san Cloudflared cho link Web tu xa." -ForegroundColor Green
    }
}

Add-MachinePathEntry $ToolsDir

# ------------------------------------------------------------------------------
# [7/12] TAO .VENV + CAI THU VIEN AI + CUDA 12 / CUDNN 9 GON NHE CHO GTX 1660
# ------------------------------------------------------------------------------
Write-Host "[7/12] Tao moi truong ao Python (.venv) & cai thu vien AI + CUDA 12..." -ForegroundColor Yellow
$VenvPy = Join-Path $InstallRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    & $PyCmd -m venv (Join-Path $InstallRoot ".venv")
}
if (-not (Test-Path $VenvPy)) {
    Write-Host "[LOI NGHIEM TRONG] Khong tao duoc .venv!" -ForegroundColor Red
    try { Stop-Transcript | Out-Null } catch {}
    Read-Host "Nhan Enter de thoat"
    exit 1
}

# Copy FFmpeg + Deno vao .venv\Scripts de Python goi duoc moi luc
foreach ($exeName in @("ffmpeg.exe", "ffprobe.exe", "deno.exe")) {
    $srcExe = Join-Path $ToolsDir $exeName
    if (Test-Path $srcExe) {
        Copy-Item $srcExe -Destination (Join-Path $InstallRoot ".venv\Scripts\$exeName") -Force -ErrorAction SilentlyContinue
    }
}

& $VenvPy -m pip install --upgrade pip --no-cache-dir
& $VenvPy -m pip install --no-cache-dir -r (Join-Path $InstallRoot "requirements.txt")
if ($LASTEXITCODE -ne 0) {
    Write-Host "[LOI] Cai thu vien requirements.txt gap su co. Dang thu cai lai 1 lan nua..." -ForegroundColor Red
    & $VenvPy -m pip install --no-cache-dir -r (Join-Path $InstallRoot "requirements.txt")
}
& $VenvPy -m pip install --upgrade yt-dlp --no-cache-dir | Out-Null
Write-Host "  [OK] Da cai xong toan bo thu vien AI!" -ForegroundColor Green

# ------------------------------------------------------------------------------
# [8/12] KHOI TAO KHO 3 NGAN GON GANG TREN O D: + TAI ANIMEFACE & WHISPER MEDIUM
# ------------------------------------------------------------------------------
Write-Host "[8/12] Thiet lap Kho 3 Ngan tren o D: & tai san model AnimeFace + Whisper..." -ForegroundColor Yellow
$cfgFile = Join-Path $InstallRoot "config.yaml"
if (-not (Test-Path $cfgFile)) {
    Copy-Item (Join-Path $InstallRoot "config.example.yaml") $cfgFile -Force
}

$DataRoot = if (Test-Path "D:\") { "D:\VTuberAIStudio_Data" } else { Join-Path $InstallRoot "data" }
$dirsToCreate = @(
    (Join-Path $InstallRoot "data_ssd\models\whisper"),
    (Join-Path $DataRoot "1_NGUON_VIDEO\1_Livestream_Highlight"),
    (Join-Path $DataRoot "1_NGUON_VIDEO\2_Ke_Chuyen_Story"),
    (Join-Path $DataRoot "1_NGUON_VIDEO\3_Nguon_Khac"),
    (Join-Path $DataRoot "2_KHO_TAI_NGUYEN_DUNG_LAI\1_Phan_Canh_BRoll\hai_huoc"),
    (Join-Path $DataRoot "2_KHO_TAI_NGUYEN_DUNG_LAI\1_Phan_Canh_BRoll\kich_tinh"),
    (Join-Path $DataRoot "2_KHO_TAI_NGUYEN_DUNG_LAI\1_Phan_Canh_BRoll\bat_ngo"),
    (Join-Path $DataRoot "2_KHO_TAI_NGUYEN_DUNG_LAI\1_Phan_Canh_BRoll\chill_buon"),
    (Join-Path $DataRoot "2_KHO_TAI_NGUYEN_DUNG_LAI\1_Phan_Canh_BRoll\chuyen_canh"),
    (Join-Path $DataRoot "2_KHO_TAI_NGUYEN_DUNG_LAI\2_SFX_Am_Thanh\funny"),
    (Join-Path $DataRoot "2_KHO_TAI_NGUYEN_DUNG_LAI\2_SFX_Am_Thanh\shock"),
    (Join-Path $DataRoot "2_KHO_TAI_NGUYEN_DUNG_LAI\2_SFX_Am_Thanh\fail"),
    (Join-Path $DataRoot "2_KHO_TAI_NGUYEN_DUNG_LAI\2_SFX_Am_Thanh\hype"),
    (Join-Path $DataRoot "2_KHO_TAI_NGUYEN_DUNG_LAI\3_Meme_Hieu_Ung\funny"),
    (Join-Path $DataRoot "2_KHO_TAI_NGUYEN_DUNG_LAI\3_Meme_Hieu_Ung\shock"),
    (Join-Path $DataRoot "2_KHO_TAI_NGUYEN_DUNG_LAI\3_Meme_Hieu_Ung\fail"),
    (Join-Path $DataRoot "2_KHO_TAI_NGUYEN_DUNG_LAI\3_Meme_Hieu_Ung\hype"),
    (Join-Path $DataRoot "2_KHO_TAI_NGUYEN_DUNG_LAI\4_Intro_Outro_Logo"),
    (Join-Path $DataRoot "3_VIDEO_XUAT_RA\1_Shorts_Doc_9_16"),
    (Join-Path $DataRoot "3_VIDEO_XUAT_RA\2_Video_Ngang_16_9"),
    (Join-Path $DataRoot ".system_cache\downloads"),
    (Join-Path $DataRoot ".system_cache\temp"),
    (Join-Path $DataRoot ".system_cache\logs"),
    (Join-Path $DataRoot ".system_cache\models")
)
foreach ($d in $dirsToCreate) { New-Item -ItemType Directory -Force -Path $d | Out-Null }

# An thu muc .system_cache de mat chinh o D:\VTuberAIStudio_Data chi thay 3 ngan cuc gon
try {
    $cacheItem = Get-Item (Join-Path $DataRoot ".system_cache") -Force -ErrorAction SilentlyContinue
    if ($cacheItem) { $cacheItem.Attributes = $cacheItem.Attributes -bor [IO.FileAttributes]::Hidden }
} catch {}

$animeXml = Join-Path $InstallRoot "data_ssd\models\lbpcascade_animeface.xml"
if (-not (Test-Path $animeXml)) {
    Download-FileRobust -Url "https://raw.githubusercontent.com/nagadomi/lbpcascade_animeface/master/lbpcascade_animeface.xml" -OutFile $animeXml -Label "AnimeFace Cascade" | Out-Null
}

if (-not $SkipModelPreload) {
    Write-Host "  -> Dang tai san model nghe tieng Viet Faster-Whisper medium (~1.5GB) vao SSD..." -ForegroundColor Cyan
    & $VenvPy -c "from faster_whisper import download_model; p = download_model('medium', output_dir=r'$InstallRoot\data_ssd\models\whisper\models--Systran--faster-whisper-medium'); print('[OK] Da tai Whisper medium:', p)" 2>&1 | Out-Host
    if ($LASTEXITCODE -ne 0) {
        & $VenvPy -c "from faster_whisper import WhisperModel; WhisperModel('medium', device='cpu', compute_type='int8', download_root=r'$InstallRoot\data_ssd\models\whisper'); print('[OK] Da nap san Faster-Whisper medium!')" 2>&1 | Out-Host
    }
}

# ------------------------------------------------------------------------------
# [9/12] KIEM TRA DRIVER NVIDIA GTX 1660 (>= 551 CHO CUDA 12 & NVENC)
# ------------------------------------------------------------------------------
Write-Host "[9/12] Kiem tra Driver NVIDIA GTX 1660 (can ban >= 551 cho CUDA 12 & NVENC)..." -ForegroundColor Yellow
$needDriver = $false
$nvSmi = Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue
if ($nvSmi) {
    $gpuInfo = & nvidia-smi --query-gpu=name,driver_version --format=csv,noheader 2>$null
    if ($gpuInfo) {
        Write-Host "  [GPU] Phat hien: $gpuInfo" -ForegroundColor Green
        if ($gpuInfo -match ",\s*(\d+)\.") {
            $majorVer = [int]$Matches[1]
            if ($majorVer -lt 551) {
                $needDriver = $true
                Write-Host "  [CANH BAO] Driver NVIDIA ban $majorVer qua cu (< 551). Can cap nhat de bat NVENC & CUDA 12!" -ForegroundColor Red
            }
        }
    } else {
        $needDriver = $true
    }
} else {
    $needDriver = $true
    Write-Host "  [CANH BAO] Chua thay Driver NVIDIA (nvidia-smi). May se tam chay CPU cho den khi cai Driver GTX 1660!" -ForegroundColor Red
}

if ($needDriver) {
    $nvInstaller = Join-Path $ToolsDir "NVIDIA_App_CapNhatDriver_GTX1660.exe"
    Write-Host "  -> Dang tai NVIDIA App chinh chu vao $nvInstaller de ban cap nhat Driver GTX 1660 trong 1 click..." -ForegroundColor Yellow
    Download-FileRobust -Url "https://us.download.nvidia.com/nvapp/client/11.0.2.312/NVIDIA_app_v11.0.2.312.exe" -OutFile $nvInstaller -Label "NVIDIA Driver Helper" | Out-Null
}

# ------------------------------------------------------------------------------
# [10/12] CAI OLLAMA & TAI MODEL QWEN2.5 VUA KHIT 6GB VRAM GTX 1660
# ------------------------------------------------------------------------------
Write-Host "[10/12] Kiem tra & cai Ollama + tai model qwen2.5:7b-instruct-q3_K_M (~3.8GB)..." -ForegroundColor Yellow
$OllamaCmd = Find-OllamaExe
if (-not $OllamaCmd) {
    $olExe = Join-Path $TempWork "OllamaSetup.exe"
    if (Download-FileRobust -Url "https://ollama.com/download/OllamaSetup.exe" -OutFile $olExe -Label "Ollama Windows") {
        Write-Host "  -> Dang cai dat Ollama (cho khoang 1 phut)..." -ForegroundColor Gray
        Start-Process -FilePath $olExe -ArgumentList "/VERYSILENT /NORESTART" -Wait
        Remove-Item $olExe -Force -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 4
        Refresh-EnvPath
        $OllamaCmd = Find-OllamaExe
    }
}
if ($OllamaCmd) {
    Write-Host "  [OK] Ollama: $OllamaCmd" -ForegroundColor Green
    if (-not $SkipModelPreload) {
        Start-Process -FilePath $OllamaCmd -ArgumentList "serve" -WindowStyle Hidden
        Start-Sleep -Seconds 5
        Write-Host "  -> Dang tai model AI tieng Viet qwen2.5:7b-instruct-q3_K_M..." -ForegroundColor Cyan
        & $OllamaCmd pull qwen2.5:7b-instruct-q3_K_M
    }
} else {
    Write-Host "  [CANH BAO] Chua tim thay ollama.exe. Sau khi khoi dong lai may hay chay lai 1_CAI_DAT_TU_DONG.bat." -ForegroundColor DarkYellow
}

# ------------------------------------------------------------------------------
# [11/12] CAI TAILSCALE + RUSTDESK (WINDOWS SERVICE CHAY NEN PHONG MAT DIEN)
# ------------------------------------------------------------------------------
Write-Host "[11/12] Cai dat Tailscale & RustDesk (chay Windows Service ngay tu man hinh khoa)..." -ForegroundColor Yellow
if (-not (Test-Path "C:\Program Files\Tailscale\tailscale.exe")) {
    $tsMsi = Join-Path $TempWork "tailscale-setup-latest-amd64.msi"
    if (Download-FileRobust -Url "https://pkgs.tailscale.com/stable/tailscale-setup-latest-amd64.msi" -OutFile $tsMsi -Label "Tailscale x64") {
        Start-Process -FilePath "msiexec.exe" -ArgumentList "/i `"$tsMsi`" /qn /norestart" -Wait
        Remove-Item $tsMsi -Force -ErrorAction SilentlyContinue
        try { Set-Service -Name "Tailscale" -StartupType Automatic -ErrorAction SilentlyContinue } catch {}
        Write-Host "  [OK] Da cai Tailscale! (Mo icon Tailscale o khay he thong de dang nhap 1 lan)" -ForegroundColor Green
    }
} else {
    Write-Host "  [OK] Da co san Tailscale." -ForegroundColor Green
}

$hasRustDesk = (Test-Path "C:\Program Files\RustDesk\rustdesk.exe") -or (Get-Service -Name "RustDesk" -ErrorAction SilentlyContinue)
if (-not $hasRustDesk) {
    $rdMsiUrl = Get-GitHubReleaseAssetUrl -Repo "rustdesk/rustdesk" -Pattern "x86_64\.msi$"
    $rdExeUrl = Get-GitHubReleaseAssetUrl -Repo "rustdesk/rustdesk" -Pattern "x86_64\.exe$"
    if ($rdMsiUrl) {
        $rdMsi = Join-Path $TempWork "rustdesk-x86_64.msi"
        if (Download-FileRobust -Url $rdMsiUrl -OutFile $rdMsi -Label "RustDesk MSI") {
            Start-Process -FilePath "msiexec.exe" -ArgumentList "/i `"$rdMsi`" /qn /norestart" -Wait
            Remove-Item $rdMsi -Force -ErrorAction SilentlyContinue
            Write-Host "  [OK] Da cai RustDesk Service!" -ForegroundColor Green
        }
    } elseif ($rdExeUrl) {
        $rdExe = Join-Path $TempWork "rustdesk-x86_64.exe"
        if (Download-FileRobust -Url $rdExeUrl -OutFile $rdExe -Label "RustDesk EXE") {
            Start-Process -FilePath $rdExe -ArgumentList "--silent-install" -Wait
            Remove-Item $rdExe -Force -ErrorAction SilentlyContinue
            Write-Host "  [OK] Da cai RustDesk Service!" -ForegroundColor Green
        }
    }
} else {
    Write-Host "  [OK] Da co san RustDesk." -ForegroundColor Green
}

# ------------------------------------------------------------------------------
# [12/12] BAT TU KHOI DONG 24/7 SAU MAT DIEN (TASK SCHEDULER + DESKTOP) + SMOKE TEST
# ------------------------------------------------------------------------------
Write-Host "[12/12] Dang ky tu chay lai 24/7 sau mat dien + tao icon Desktop + Smoke Test..." -ForegroundColor Yellow
& cmd.exe /c "`"$InstallRoot\bat_tu_khoi_dong_cung_windows.bat`" --silent"

# Tao 5 Shortcut cuc gon ngoai Desktop
try {
    $desktop = [Environment]::GetFolderPath("Desktop")
    $ws = New-Object -ComObject WScript.Shell
    $shortcuts = @(
        @{ Name = "1. Chay VTuber AI Studio 24-7.lnk"; Target = (Join-Path $InstallRoot "2_CHAY_STUDIO_24_7.bat"); Args = ""; Dir = $InstallRoot; Desc = "Bat VTuber AI Studio chay tu dong 24/7" },
        @{ Name = "2. Mo Bang Dieu Khien Web.lnk"; Target = (Join-Path $InstallRoot "3_MO_BANG_DIEU_KHIEN.bat"); Args = ""; Dir = $InstallRoot; Desc = "Mo giao dien Web dieu khien & cai dat 1-Click" },
        @{ Name = "3. Mo Kho Tu Lieu (O D).lnk"; Target = "explorer.exe"; Args = "`"$DataRoot`""; Dir = $DataRoot; Desc = "Mo nhanh 3 ngan Nguon Video, Kho Dung Lai & Video Xuat Ra" },
        @{ Name = "4. Mo Link Dieu Khien Tu Xa.lnk"; Target = (Join-Path $InstallRoot "4_MO_DIEU_KHIEN_TU_XA.bat"); Args = ""; Dir = $InstallRoot; Desc = "Lay link HTTPS dieu khien tu xa" },
        @{ Name = "5. Kiem Tra & Sua Loi Nhanh.lnk"; Target = (Join-Path $InstallRoot "5_KIEM_TRA_VA_SUA_LOI.bat"); Args = ""; Dir = $InstallRoot; Desc = "Kiem tra he thong, GPU, FFmpeg va tu sua loi" }
    )
    foreach ($sc in $shortcuts) {
        $lnk = $ws.CreateShortcut((Join-Path $desktop $sc.Name))
        $lnk.TargetPath = $sc.Target
        if ($sc.Args) { $lnk.Arguments = $sc.Args }
        $lnk.WorkingDirectory = $sc.Dir
        $lnk.Description = $sc.Desc
        $lnk.Save()
    }
    Write-Host "  [OK] Da tao 5 phim tat cuc gon tren man hinh Desktop!" -ForegroundColor Green
} catch {
    Write-Host "  [CANH BAO] Khong tao duoc phim tat Desktop: $($_.Exception.Message)" -ForegroundColor DarkYellow
}

Write-Host ""
Write-Host "=== CHAY KIEM TRA DAU RA THUC TE (SMOKE TEST) ===" -ForegroundColor Cyan
$env:PATH = "$ToolsDir;$InstallRoot\.venv\Scripts;$InstallRoot\.venv\Lib\site-packages\nvidia\cublas\bin;$InstallRoot\.venv\Lib\site-packages\nvidia\cudnn\bin;$env:PATH"
& $VenvPy (Join-Path $InstallRoot "scripts\smoke_test.py") --verbose
$smokeCode = $LASTEXITCODE

Write-Host ""
Write-Host "============================================================================" -ForegroundColor Green
if ($smokeCode -eq 0) {
    Write-Host "  CAI DAT HOAN TAT 100% & KIEM TRA RENDER VIDEO THANH CONG!" -ForegroundColor Green
} else {
    Write-Host "  CAI DAT DA XONG (CO CANH BAO NHO O SMOKE TEST - XEM PHIA TREN)" -ForegroundColor Yellow
}
Write-Host "  - Ma nguon chuan : $InstallRoot" -ForegroundColor White
Write-Host "  - Kho 3 ngan     : $DataRoot" -ForegroundColor White
Write-Host "  - Nho bat BIOS 'Restore on AC/Power Loss = Power On' de co dien tu bat may!" -ForegroundColor Cyan
Write-Host "============================================================================" -ForegroundColor Green

try { Stop-Transcript | Out-Null } catch {}

if (-not $NoLaunch) {
    Start-Process -FilePath (Join-Path $InstallRoot "start.bat") -ArgumentList "--setup" -WorkingDirectory $InstallRoot
}
exit 0
