@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$url='http://127.0.0.1:8765/?setup=1'; $browsers=@('C:\Program Files\Google\Chrome\Application\chrome.exe','C:\Program Files (x86)\Google\Chrome\Application\chrome.exe','C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe','C:\Program Files\Microsoft\Edge\Application\msedge.exe'); $br=$browsers | Where-Object { Test-Path $_ } | Select-Object -First 1; try { Invoke-WebRequest -Uri 'http://127.0.0.1:8765/api/auth/check' -UseBasicParsing -TimeoutSec 2 | Out-Null; if($br){ Start-Process $br $url } else { Start-Process $url } } catch { Start-Process -FilePath '%~dp0start.bat' -ArgumentList '--setup' }"
exit /b 0
