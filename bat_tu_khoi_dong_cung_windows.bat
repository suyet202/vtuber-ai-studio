@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "STARTUP_DIR=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "SHORTCUT=%STARTUP_DIR%\VTuberAIStudio.lnk"
set "TARGET=%~dp0start.bat"
set "WORKDIR=%~dp0"
if "%WORKDIR:~-1%"=="\" set "WORKDIR=%WORKDIR:~0,-1%"

:: 1. Tao Startup Shortcut (du phong khi dang nhap Desktop)
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut('%SHORTCUT%'); $s.TargetPath = '%TARGET%'; $s.Arguments = '--no-browser'; $s.WorkingDirectory = '%WORKDIR%'; $s.WindowStyle = 7; $s.Description = 'VTuber AI Studio 24/7 Auto Editor'; $s.Save()"

:: 2. Dang ky Windows Task Scheduler (tu chay sau mat dien, khong gioi han 72h, tu bat lai neu ngat)
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $act = New-ScheduledTaskAction -Execute '%TARGET%' -Argument '--no-browser' -WorkingDirectory '%WORKDIR%'; $tLogon = New-ScheduledTaskTrigger -AtLogOn; $tBoot = New-ScheduledTaskTrigger -AtStartup; $tBoot.Delay = 'PT20S'; $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew; Register-ScheduledTask -TaskName 'VTuberAIStudio_24_7' -Action $act -Trigger @($tLogon, $tBoot) -Settings $set -Description 'Tu dong khoi chay va phuc hoi VTuber AI Studio 24/7 sau mat dien' -Force | Out-Null; Write-Host '[OK] Da dang ky Task Scheduler VTuberAIStudio_24_7 (chong mat dien, khong gioi han 72h)!' -ForegroundColor Green } catch { Write-Host '[CANH BAO] Khong dang ky duoc Task Scheduler (da co Startup Shortcut du phong).' -ForegroundColor Yellow }"

echo [OK] Da bat che do tu khoi dong VTuber AI Studio 24/7 cung Windows!
if /i not "%~1"=="--silent" pause
exit /b 0
