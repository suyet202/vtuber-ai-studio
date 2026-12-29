@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [LOI] Hay chay install.bat truoc!
    pause
    exit /b 1
)

echo Dang mo trinh duyet de dang nhap YouTube API (chi can lam 1 lan duy nhat)...
".venv\Scripts\python.exe" -m app.uploaders.youtube
pause
