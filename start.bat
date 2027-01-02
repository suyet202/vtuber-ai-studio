@echo off
chcp 65001 >nul
setlocal
title VTuber AI Studio v1.3 - Chay Tu Dong 24/7
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [CHUA CAI DAT] Dang tu dong chuyen sang 1_CAI_DAT_TU_DONG.bat...
    call "%~dp01_CAI_DAT_TU_DONG.bat"
    exit /b %ERRORLEVEL%
)

:: Them tools (FFmpeg, Deno), .venv\Scripts, Ollama, Tailscale va CUDA 12 / cuDNN 9 DLL cho GTX 1660 vao PATH
set "CUDA_BINS=%~dp0.venv\Lib\site-packages\nvidia\cublas\bin;%~dp0.venv\Lib\site-packages\nvidia\cudnn\bin"
set "PATH=%~dp0tools;%~dp0.venv\Scripts;%CUDA_BINS%;%LocalAppData%\Programs\Ollama;C:\Program Files\Tailscale;%PATH%"

where ollama >nul 2>&1
if not errorlevel 1 (
    start "" /B ollama serve >nul 2>&1
)

set "FIRST_RUN=1"

:LOOP
echo ======================================================================
echo   [%date% %time%] Dang chay VTuber AI Studio v1.3 che do 24/7...
echo   - Tu phuc hoi video cat do sau mat dien
echo   - Tu cho Router co mang & tu nghi khi du 5 video cho duyet
echo ======================================================================
if "%FIRST_RUN%"=="1" (
    set "FIRST_RUN=0"
    ".venv\Scripts\python.exe" run.py %*
) else (
    ".venv\Scripts\python.exe" run.py --no-browser
)

echo.
echo [WATCHDOG] Phat hien chuong trinh vua ngat (%date% %time%). Tu dong khoi dong lai sau 8 giay...
timeout /t 8 /nobreak >nul
goto LOOP
