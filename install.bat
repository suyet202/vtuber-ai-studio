@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
call "%~dp01_CAI_DAT_TU_DONG.bat" %*
exit /b %ERRORLEVEL%
