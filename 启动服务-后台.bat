@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ================================================
echo   Invest Radar - Background Start
echo ================================================
echo.
echo   Local: http://127.0.0.1:8000
echo.
echo   Runs in background. Closing this window is OK.
echo   Wait 15-20 seconds, then open the address above.
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0启动服务-后台.ps1"

echo.
timeout /t 20 /nobreak >nul
start "" http://127.0.0.1:8000
