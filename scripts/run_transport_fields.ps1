$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$env:PYTHONUTF8 = '1'
$env:PYTHONUNBUFFERED = '1'

$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectRoot '.venv\Scripts\python.exe'
$observer = Join-Path $PSScriptRoot 'observe_transport_fields.py'
$fingerprints = Join-Path $projectRoot 'logs\observations\fingerprints.json'
$masterReport = Join-Path $projectRoot 'logs\observations\master_state_confirmation_latest.json'
$output = Join-Path $projectRoot 'logs\observations\transport_fields_latest.json'
$logFile = Join-Path $projectRoot 'logs\observations\run_transport_fields.log'

$rekordbox = Get-Process -Name rekordbox -ErrorAction SilentlyContinue
if (-not $rekordbox -or $rekordbox.Id -ne 19404) {
    throw "rekordbox PID 19404 is gone (found: $($rekordbox.Id)). The observed addresses are void; re-run the discovery chain first."
}

Set-Location -LiteralPath $projectRoot
"=== run_transport_fields $(Get-Date -Format o) ===" | Out-File -FilePath $logFile -Encoding utf8

Write-Host "操作は不要です。数秒で終わります。"
Write-Host ""

& $pythonExe $observer `
    --fingerprints $fingerprints `
    --master-report $masterReport `
    --whole-heap `
    --output $output 2>&1 | Tee-Object -FilePath $logFile -Append
$exitCode = $LASTEXITCODE

"=== exit code: $exitCode ===" | Out-File -FilePath $logFile -Encoding utf8 -Append
if ($exitCode -ne 0) {
    throw "transport field scan failed with exit code $exitCode (log: $logFile)"
}

Write-Host "観測結果を保存しました: $output"
