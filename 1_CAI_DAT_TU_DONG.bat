@echo off
chcp 65001 >nul
setlocal
title VTuber AI Studio v1.3 - Cai Dat 1-Click Windows 10 LTSC

set "SCRIPT_DIR=%~dp0"
if "%SCRIPT_DIR:~-1%"=="\" set "SCRIPT_DIR=%SCRIPT_DIR:~0,-1%"

echo ============================================================================
echo   VTuber AI Studio v1.3 - CAI DAT TU DONG 1-CLICK (WINDOWS 10 LTSC)
echo   Dang khoi dong trinh cai dat an toan... Vui long KHONG tat cua so nay!
echo ============================================================================
echo.

if exist "%SCRIPT_DIR%\scripts\install_win10_ltsc.ps1" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%\scripts\install_win10_ltsc.ps1" -SourceDir "%SCRIPT_DIR%" %*
    set "EXIT_CODE=%ERRORLEVEL%"
    goto :FINISH
)

echo [THONG BAO] Phat hien ban bam chay truc tiep trong file ZIP hoac thieu thu muc scripts.
echo Dang tu dong tim goi vtuber-ai-studio.zip trong Downloads de giai nen chuan ve C:\vtuber-ai-studio ...
echo.

powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $target='C:\vtuber-ai-studio'; $zips=@(); foreach($d in @((Join-Path $env:USERPROFILE 'Downloads'),(Join-Path $env:USERPROFILE 'Desktop'),$PWD.Path)){ if(Test-Path $d){ $zips += Get-ChildItem -Path $d -Filter '*vtuber-ai-studio*.zip' -ErrorAction SilentlyContinue } }; $zip = $zips | Sort-Object LastWriteTime -Descending | Select-Object -First 1; if(-not $zip){ throw 'Khong tim thay file vtuber-ai-studio.zip trong Downloads! Hay giai nen thu muc ra roi chay lai.' }; Write-Host ('Tim thay goi cai dat: ' + $zip.FullName); Unblock-File -Path $zip.FullName -ErrorAction SilentlyContinue; $tmp=Join-Path $env:TEMP ('vtuber_extract_' + [guid]::NewGuid().ToString('N')); Expand-Archive -Path $zip.FullName -DestinationPath $tmp -Force; $src = if(Test-Path (Join-Path $tmp 'vtuber-ai-studio\scripts\install_win10_ltsc.ps1')){ Join-Path $tmp 'vtuber-ai-studio' } elseif(Test-Path (Join-Path $tmp 'scripts\install_win10_ltsc.ps1')){ $tmp } else { (Get-ChildItem $tmp -Recurse -Filter 'install_win10_ltsc.ps1' | Select-Object -First 1).Directory.Parent.FullName }; if(-not $src){ throw 'Khong tim thay scripts\install_win10_ltsc.ps1 trong file ZIP!' }; New-Item -ItemType Directory -Force -Path $target | Out-Null; & robocopy $src $target /E /NFL /NDL /NJH /NJS /NC /NS /XD '.venv' 'data_ssd' 'credentials' 'data' | Out-Null; Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue; & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $target 'scripts\install_win10_ltsc.ps1') -SourceDir $target; exit $LASTEXITCODE"
set "EXIT_CODE=%ERRORLEVEL%"

:FINISH
echo.
if not "%EXIT_CODE%"=="0" (
    echo [CANH BAO] Trinh cai dat ket thuc voi ma loi %EXIT_CODE%.
    echo Xem chi tiet nhat ky tai: C:\vtuber-ai-studio\install_log.txt
    pause
)
exit /b %EXIT_CODE%
