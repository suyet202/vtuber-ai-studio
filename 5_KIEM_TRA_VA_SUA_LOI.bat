@echo off
chcp 65001 >nul
setlocal
title Kiem Tra & Sua Loi Nhanh - VTuber AI Studio v1.3
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [THONG BAO] Chua thay moi truong Python .venv. Dang chay lai bo cai tu dong...
    call "%~dp01_CAI_DAT_TU_DONG.bat"
    exit /b %ERRORLEVEL%
)

set "CUDA_BINS=%~dp0.venv\Lib\site-packages\nvidia\cublas\bin;%~dp0.venv\Lib\site-packages\nvidia\cudnn\bin"
set "PATH=%~dp0tools;%~dp0.venv\Scripts;%CUDA_BINS%;%LocalAppData%\Programs\Ollama;C:\Program Files\Tailscale;%PATH%"

echo ============================================================================
echo   KIEM TRA HE THONG & TU SUA LOI NHANH - VTUBER AI STUDIO v1.3
echo ============================================================================
echo.
".venv\Scripts\python.exe" scripts\smoke_test.py --verbose
echo.
echo [MUC KIEM TRA DICH VU TU XA]
sc query Tailscale 2>nul | findstr /i "STATE" || echo - Tailscale: Chua cai hoac chua dang nhap
sc query RustDesk 2>nul | findstr /i "STATE" || echo - RustDesk: Chua cai hoac chua bat Service
where nvidia-smi >nul 2>&1 && (nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader) || echo - NVIDIA GPU: Chua phat hien nvidia-smi
echo.
echo Neu muon cai lai hoac cap nhat cac ung dung thieu, hay chay lai 1_CAI_DAT_TU_DONG.bat.
pause
exit /b 0
