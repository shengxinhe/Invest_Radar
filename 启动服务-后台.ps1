# 投资雷达 - 后台启动（无窗口，关闭窗口不影响）
# 项目根 = 本脚本所在目录，不硬编码个人路径；可用 -Root 参数覆盖
param([string]$Root = $PSScriptRoot)
$ErrorActionPreference = "SilentlyContinue"
Set-Location $Root

$conn = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($conn) {
    # 只清理自己之前启动的投资雷达进程，绝不误杀占用 8000 的其它程序
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$($conn.OwningProcess)" -ErrorAction SilentlyContinue
    if ($proc -and $proc.CommandLine -match 'uvicorn' -and $proc.CommandLine -match 'server\.main') {
        Stop-Process -Id $conn.OwningProcess -Force -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 2
    } else {
        Write-Host "[ERROR] Port 8000 is used by PID $($conn.OwningProcess) ($($proc.Name)), not Invest Radar. Close it manually, then retry."
        exit 1
    }
}

New-Item -ItemType Directory -Force -Path "$Root\out" | Out-Null

Start-Process -FilePath "python" `
    -ArgumentList "-m", "uvicorn", "server.main:app", "--host", "127.0.0.1", "--port", "8000" `
    -WorkingDirectory $Root `
    -RedirectStandardOutput "$Root\out\server.out.log" `
    -RedirectStandardError "$Root\out\server.err.log" `
    -WindowStyle Hidden

Write-Host "Invest Radar starting in background, ready in ~15-20s"
Write-Host "  Local:  http://127.0.0.1:8000"
