@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Dang bat Link Web Dieu Khien Tu Xa (HTTPS) va gui link vao Discord cua ban...
powershell -NoProfile -Command "try { $res = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8765/api/tunnel/start' -TimeoutSec 25; Write-Host ''; Write-Host '======================================================' -ForegroundColor Green; Write-Host ('LINK DIEU KHIEN TU XA CUA BAN: ' + $res.public_url) -ForegroundColor Cyan; Write-Host '(Da tu dong copy vao Clipboard & gui vao Discord!)' -ForegroundColor Yellow; Write-Host '======================================================' -ForegroundColor Green; Set-Clipboard -Value $res.public_url } catch { Write-Host 'Hay chay 2_CHAY_STUDIO_24_7.bat truoc (hoac mo bang dieu khien -> bam nut Mo Link Tu Xa)!' -ForegroundColor Red }"
pause
