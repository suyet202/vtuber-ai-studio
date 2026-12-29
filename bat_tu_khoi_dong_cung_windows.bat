@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "STARTUP_DIR=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "SHORTCUT=%STARTUP_DIR%\VTuberAIStudio.lnk"
set "TARGET=%~dp0start.bat"

powershell -NoProfile -Command "$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut('%SHORTCUT%'); $s.TargetPath = '%TARGET%'; $s.Arguments = '--no-browser'; $s.WorkingDirectory = '%~dp0'; $s.WindowStyle = 7; $s.Description = 'VTuber AI Studio 24/7 Auto Editor'; $s.Save()"

echo [OK] Da bat tu khoi dong VTuber AI Studio cung Windows (chay thu nho 24/7)!
if not "%~1"=="--silent" pause
