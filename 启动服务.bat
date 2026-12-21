@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ================================================
echo   投资雷达 · 启动服务
echo ================================================
echo.
echo   本机访问:  http://127.0.0.1:8000
echo.
echo   手机访问: 用自己的 Tailscale（tailscale serve --bg 8000）
echo   服务免登录，只监听 127.0.0.1，不要暴露到局域网/公网。
echo.

REM 端口占用检查：只提示，绝不自动杀进程（避免误杀其它程序）
netstat -ano | findstr ":8000" | findstr "LISTENING" >nul
if not errorlevel 1 (
    echo [ERROR] 端口 8000 已被占用。可能是投资雷达已在运行，
    echo         或其它程序占用了该端口。请先确认并手动关闭，再重新启动。
    pause
    exit /b 1
)

python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
pause
