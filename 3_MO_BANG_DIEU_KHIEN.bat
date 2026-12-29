@echo off
chcp 65001 >nul
cd /d "%~dp0"
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8765/api/auth/check' -UseBasicParsing -TimeoutSec 2; Start-Process 'http://127.0.0.1:8765/?setup=1' } catch { Start-Process -FilePath '%~dp0start.bat' -ArgumentList '--setup' }"
