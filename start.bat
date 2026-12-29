@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [CHUA CAI DAT] Dang tu dong chuyen sang 1_CAI_DAT_TU_DONG.bat...
    call "%~dp0install.bat"
    exit /b %errorlevel%
)

:: Them .venv\Scripts, Ollama va thu vien CUDA 12 / cuDNN 9 cho GTX 1660 vao PATH
set "CUDA_BINS=%~dp0.venv\Lib\site-packages\nvidia\cublas\bin;%~dp0.venv\Lib\site-packages\nvidia\cudnn\bin"
set "PATH=%~dp0.venv\Scripts;%CUDA_BINS%;%LocalAppData%\Programs\Ollama;%PATH%"

where ollama >nul 2>&1
if not errorlevel 1 (
    start "" /B ollama serve >nul 2>&1
)

set "FIRST_RUN=1"

:LOOP
echo ======================================================================
echo   [%date% %time%] Dang chay VTuber AI Studio v1.2 che do 24/7...
echo   (Du 5 video chua dang AI se tu tam nghi cho ban duyet)
echo ======================================================================
if "%FIRST_RUN%"=="1" (
    set "FIRST_RUN=0"
    ".venv\Scripts\python.exe" run.py %*
) else (
    ".venv\Scripts\python.exe" run.py --no-browser
)

echo.
echo [WATCHDOG] Phat hien chuong trinh vua ngat (%date% %time%). Tu dong khoi dong lai sau 5 giay...
timeout /t 5 /nobreak >nul
goto LOOP
