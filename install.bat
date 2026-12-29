@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"

echo ============================================================================
echo   VTuber AI Studio v1.2 - CAI DAT 1-CLICK TU DONG A-Z (KHONG CAN BIET CODE)
echo   Toi uu cho: i5-9400F / 16GB RAM / GTX 1660 6GB / SSD 256GB (C:) + HDD 1TB (D:)
echo ============================================================================
echo.

:: ============================================================================
:: 1. TU DONG KIEM TRA & CAI PYTHON 3.11
:: ============================================================================
set "PY_CMD="
call :find_python
if not defined PY_CMD (
    echo [1/7] Chua co Python 3.11. Dang tu dong cai dat Python 3.11...
    where winget >nul 2>&1
    if !errorlevel! equ 0 (
        winget install --id Python.Python.3.11 -e --silent --accept-source-agreements --accept-package-agreements
    )
    call :find_python
    if not defined PY_CMD (
        echo Dang tai bo cai Python 3.11.9 chinh chu tu python.org...
        powershell -NoProfile -Command "Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe' -OutFile '%TEMP%\python-3.11.9.exe'"
        echo Dang cai dat Python 3.11.9 (vui long cho 1-2 phut)...
        "%TEMP%\python-3.11.9.exe" /quiet InstallAllUsers=0 PrependPath=1 Include_test=0
        del /f /q "%TEMP%\python-3.11.9.exe" >nul 2>&1
        call :find_python
    )
)

if not defined PY_CMD (
    echo [LOI] Khong the tu dong cai Python. Hay kiem tra ket noi mang va chay lai!
    pause
    exit /b 1
)
echo [OK] Python: %PY_CMD%

:: ============================================================================
:: 2. TU DONG KIEM TRA & CAI FFMPEG
:: ============================================================================
where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo [2/7] Chua co FFmpeg. Dang tu dong cai FFmpeg...
    where winget >nul 2>&1
    if !errorlevel! equ 0 (
        winget install --id Gyan.FFmpeg -e --silent --accept-source-agreements --accept-package-agreements
        call :refresh_path
    ) else (
        echo [CANH BAO] May khong co winget. Dang tai FFmpeg portable vao thu muc du an...
        powershell -NoProfile -Command "Invoke-WebRequest -Uri 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip' -OutFile '%TEMP%\ffmpeg.zip'; Expand-Archive -Path '%TEMP%\ffmpeg.zip' -DestinationPath '%TEMP%\ffmpeg_ext' -Force; $bin = Get-ChildItem '%TEMP%\ffmpeg_ext' -Recurse -Filter 'ffmpeg.exe' | Select-Object -First 1; New-Item -ItemType Directory -Force -Path '.venv\Scripts' | Out-Null; Copy-Item (Join-Path $bin.DirectoryName '*.exe') -Destination '.venv\Scripts\' -Force -ErrorAction SilentlyContinue; Remove-Item '%TEMP%\ffmpeg.zip','%TEMP%\ffmpeg_ext' -Recurse -Force -ErrorAction SilentlyContinue"
    )
) else (
    echo [OK] Da co FFmpeg.
)

:: ============================================================================
:: 3. TAO MOI TRUONG AO (.venv) GON NHE + CUDA 12 DLL CHO GTX 1660 (TIET KIEM 7.5GB SSD!)
:: ============================================================================
if not exist ".venv\Scripts\python.exe" (
    echo [3/7] Dang tao moi truong ao Python (.venv) tren o SSD...
    "%PY_CMD%" -m venv .venv
)

set "VENV_PY=.venv\Scripts\python.exe"
if not exist "%VENV_PY%" (
    echo [LOI] Khong tao duoc .venv. Hay chay lai 1_CAI_DAT_TU_DONG.bat!
    pause
    exit /b 1
)

where ffmpeg >nul 2>&1
if errorlevel 1 (
    for /f "delims=" %%F in ('powershell -NoProfile -Command "(Get-ChildItem \"$env:LOCALAPPDATA\Microsoft\WinGet\Packages\" -Recurse -Filter ffmpeg.exe -ErrorAction SilentlyContinue | Select-Object -First 1).DirectoryName"') do (
        if exist "%%F\ffmpeg.exe" (
            copy /Y "%%F\ffmpeg.exe" ".venv\Scripts\" >nul 2>&1
            copy /Y "%%F\ffprobe.exe" ".venv\Scripts\" >nul 2>&1
        )
    )
)

echo [4/7] Dang cai thu vien AI + CUDA 12 gon nhe cho GTX 1660 (khong ton dung luong SSD)...
"%VENV_PY%" -m pip install --upgrade pip --no-cache-dir
"%VENV_PY%" -m pip install --no-cache-dir -r requirements.txt

:: ============================================================================
:: 4. TACH O SSD (C:) + O HDD 1TB (D:) TU DONG & TAI MODEL NHAN DIEN MAT ANIME
:: ============================================================================
if not exist "config.yaml" (
    copy /Y "config.example.yaml" "config.yaml" >nul
    echo [OK] Da tao cau hinh tu dong tach o SSD C: va HDD D:!
)

if not exist "data_ssd\models" mkdir "data_ssd\models"
if not exist "data_ssd\models\lbpcascade_animeface.xml" (
    echo [5/7] Dang tai bo nhan dien mat Anime nhe (0 VRAM) cho VTuber...
    powershell -NoProfile -Command "Invoke-WebRequest -Uri 'https://raw.githubusercontent.com/nagadomi/lbpcascade_animeface/master/lbpcascade_animeface.xml' -OutFile 'data_ssd\models\lbpcascade_animeface.xml'"
)

if exist "D:\" (
    echo [OK] Phat hien o HDD D:! Dang tao san thu muc luu Video & Meme tren o D:\VTuberAIStudio_Data...
    if not exist "D:\VTuberAIStudio_Data\downloads" mkdir "D:\VTuberAIStudio_Data\downloads"
    if not exist "D:\VTuberAIStudio_Data\temp" mkdir "D:\VTuberAIStudio_Data\temp"
    if not exist "D:\VTuberAIStudio_Data\clips\vertical" mkdir "D:\VTuberAIStudio_Data\clips\vertical"
    if not exist "D:\VTuberAIStudio_Data\clips\horizontal" mkdir "D:\VTuberAIStudio_Data\clips\horizontal"
    if not exist "D:\VTuberAIStudio_Data\sources_local" mkdir "D:\VTuberAIStudio_Data\sources_local"
    if not exist "D:\VTuberAIStudio_Data\assets\memes\funny" mkdir "D:\VTuberAIStudio_Data\assets\memes\funny"
    if not exist "D:\VTuberAIStudio_Data\assets\sfx\funny" mkdir "D:\VTuberAIStudio_Data\assets\sfx\funny"
)

:: ============================================================================
:: 5. TU DONG CAI OLLAMA & TAI MODEL QWEN2.5 VUA KHIT 6GB VRAM GTX 1660
:: ============================================================================
set "OLLAMA_CMD="
call :find_ollama
if not defined OLLAMA_CMD (
    echo [6/7] Chua co Ollama. Dang tu dong cai dat Ollama cho Windows...
    where winget >nul 2>&1
    if !errorlevel! equ 0 (
        winget install --id Ollama.Ollama -e --silent --accept-source-agreements --accept-package-agreements
    )
    call :find_ollama
    if not defined OLLAMA_CMD (
        echo Dang tai OllamaSetup.exe chinh chu tu ollama.com...
        powershell -NoProfile -Command "Invoke-WebRequest -Uri 'https://ollama.com/download/OllamaSetup.exe' -OutFile '%TEMP%\OllamaSetup.exe'"
        echo Dang cai dat Ollama (vui long cho)...
        "%TEMP%\OllamaSetup.exe" /VERYSILENT /NORESTART
        del /f /q "%TEMP%\OllamaSetup.exe" >nul 2>&1
        timeout /t 5 /nobreak >nul
        call :find_ollama
    )
)

if defined OLLAMA_CMD (
    echo [OK] Ollama: %OLLAMA_CMD%
    echo Dang khoi dong Ollama va tai model qwen2.5:7b-instruct-q3_K_M (~3.8GB, vua khit 100%% trong 6GB VRAM GTX 1660)...
    start "" /B "%OLLAMA_CMD%" serve >nul 2>&1
    timeout /t 5 /nobreak >nul
    "%OLLAMA_CMD%" pull qwen2.5:7b-instruct-q3_K_M
) else (
    echo [CANH BAO] Khong tim thay ollama.exe sau khi cai. Hay khoi dong lai may roi chay lai 1_CAI_DAT_TU_DONG.bat!
)

:: ============================================================================
:: 6. BAT TU DONG KHOI DONG CUNG WINDOWS 24/7
:: ============================================================================
echo [7/7] Dang bat che do tu khoi dong ngam 24/7 cung Windows...
call "%~dp0bat_tu_khoi_dong_cung_windows.bat" --silent

echo.
echo ============================================================================
echo   CAI DAT HOAN TAT 100%%!
echo   Bay gio trinh duyet se TU MO man hinh "Cai Dat Nhanh 1-Click" de ban:
echo   - Bam 1 nut lay ma AI Gemini (day nguoc AI Local)
echo   - Bam 1 nut tao Bot & tu mo kenh Discord tren dien thoai!
echo ============================================================================
if /i not "%~1"=="--no-launch" (
    start "" "%~dp0start.bat" --setup
)
exit /b 0

:: ---------------- Helper Functions ----------------
:find_python
set "PY_CMD="
if exist "%LocalAppData%\Programs\Python\Python311\python.exe" (
    set "PY_CMD=%LocalAppData%\Programs\Python\Python311\python.exe"
    exit /b 0
)
if exist "C:\Program Files\Python311\python.exe" (
    set "PY_CMD=C:\Program Files\Python311\python.exe"
    exit /b 0
)
for /f "delims=" %%P in ('where python 2^>nul') do (
    echo %%P | findstr /i "WindowsApps" >nul
    if errorlevel 1 (
        set "PY_CMD=%%P"
        exit /b 0
    )
)
exit /b 0

:find_ollama
set "OLLAMA_CMD="
if exist "%LocalAppData%\Programs\Ollama\ollama.exe" (
    set "OLLAMA_CMD=%LocalAppData%\Programs\Ollama\ollama.exe"
    exit /b 0
)
for /f "delims=" %%O in ('where ollama 2^>nul') do (
    set "OLLAMA_CMD=%%O"
    exit /b 0
)
exit /b 0

:refresh_path
for /f "delims=" %%P in ('powershell -NoProfile -Command "[System.Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [System.Environment]::GetEnvironmentVariable('Path','User')"') do set "PATH=%%P"
exit /b 0
