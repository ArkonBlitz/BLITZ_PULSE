$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
$env:PYTHONUTF8 = '1'
$env:PYTHONUNBUFFERED = '1'

$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonExe = Join-Path $projectRoot '.venv\Scripts\python.exe'
$observer = Join-Path $PSScriptRoot 'observe_referrer_spread.py'
$previous = Join-Path $projectRoot 'logs\observations\startup_master_latest.json'
$output = Join-Path $projectRoot 'logs\observations\referrer_spread_latest.json'
$logFile = Join-Path $projectRoot 'logs\observations\run_referrer_spread.log'

# The known answer comes from the three-pass run, so this must be that process.
$rekordbox = Get-Process -Name rekordbox -ErrorAction SilentlyContinue
if (-not $rekordbox -or $rekordbox.Id -ne 11120) {
    throw "rekordbox PID 11120 is gone (found: $($rekordbox.Id)). Re-run run_startup_master.ps1 first to establish the answer in the new process."
}

Set-Location -LiteralPath $projectRoot
"=== run_referrer_spread $(Get-Date -Format o) ===" | Out-File -FilePath $logFile -Encoding utf8

Write-Host "操作は不要です。1分程度で終わります。"
Write-Host "このウィンドウは閉じないでください。"
Write-Host ""

& $pythonExe $observer `
    --previous $previous `
    --output $output 2>&1 | Tee-Object -FilePath $logFile -Append
$exitCode = $LASTEXITCODE

"=== exit code: $exitCode ===" | Out-File -FilePath $logFile -Encoding utf8 -Append
if ($exitCode -ne 0) {
    throw "referrer spread scan failed with exit code $exitCode (log: $logFile)"
}

Write-Host "観測結果を保存しました: $output"
