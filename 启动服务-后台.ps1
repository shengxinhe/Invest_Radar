# 投资雷达 - 后台启动（无窗口，关闭窗口不影响）
$ErrorActionPreference = "SilentlyContinue"
$ROOT = "C:\Users\32333\Desktop\project\money"
Set-Location $ROOT

$conn = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($conn) {
    Stop-Process -Id $conn.OwningProcess -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
}

New-Item -ItemType Directory -Force -Path "$ROOT\out" | Out-Null

Start-Process -FilePath "python" `
    -ArgumentList "-m", "uvicorn", "server.main:app", "--host", "127.0.0.1", "--port", "8000" `
    -WorkingDirectory $ROOT `
    -RedirectStandardOutput "$ROOT\out\server.out.log" `
    -RedirectStandardError "$ROOT\out\server.err.log" `
    -WindowStyle Hidden

Write-Host "Invest Radar starting in background, ready in ~15-20s"
Write-Host "  Local:  http://127.0.0.1:8000"
